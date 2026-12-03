"""
Run the eval cases against the agent, several times each, and report.

    python evals/run_evals.py                          # all cases, 3 repetitions each, on the graph
    python evals/run_evals.py --reps 5 --label baseline
    python evals/run_evals.py --only 2,3 --show        # some cases; print failing answers
    python evals/run_evals.py --compare evals/results/A.json evals/results/B.json
    python evals/run_evals.py --agent team --label team    # Phase 3: the Supervisor + specialists
    python evals/run_evals.py --agent routed --label routed  # Phase 3, Step 7: router + code workflows
    python evals/run_evals.py --agent graph --label graph    # Phase 4: the same routes as a LangGraph graph
    python evals/run_evals.py --agent team --only 16 --guard off --label inj_noguard   # Phase 5: the model alone

THE DESIGNS
    --agent graph (default) runs graph.run_graph; team runs multi_agent.run_team (the Supervisor alone: no
    taste server and no login); routed runs routed.run_routed. The checks read the trace, and nested agents
    write to the same trace, so the SAME checks score every design. Each run also counts Agent A's MODEL
    CALLS: the cost shows next to the pass rate. (The Phase 1-2 single agent was retired in Phase 6 with
    Agent A's catalog-mcp; its saved results in evals/results/ stay comparable with --compare.)

WHY REPETITIONS
    The same input can behave differently from one run to the next (we saw
    "the friend" ask for clarification once and work other times). One run proves
    little. Pass RATES over several runs are the honest measure, and a case that
    passes only sometimes is flagged as FLAKY.

WHY INFRASTRUCTURE ERRORS ARE KEPT APART
    A Groq rate limit or a dropped connection says nothing about whether the
    agent is good. Those runs are retried with a wait, and if they still fail
    they are reported as "infra" and left out of the pass rates.
    (A malformed tool call rejected by Groq IS the model's fault, so it counts
    as a failure.)

SAFETY
    Every case uses a FAKE Agent B (fake_discovery_agent.py, in-process, from fixtures.py) and a fake TV
    (eval_servers.py). Nothing touches your TV, the real Agent B or RapidAPI. It does use Groq calls.
"""
import _paths  # noqa: F401  (must come first: sets up sys.path)

import argparse
import asyncio
import contextlib
import hashlib
import io
import json
import sys
import time
import types
from collections import Counter
from datetime import datetime

import groq

from concierge import engine as agent
from common import config
from concierge import graph
from concierge import team as multi_agent
from baselines import routed
from cases import CASES, CASES_BY_ID, normalize_answer
import fake_discovery_agent as fakeb

AGENT_KIND = "graph"     # set by --agent (or by the self-test)

RESULTS_DIR = _paths.HERE / "results"

# Groq-side problems that say nothing about the agent: wait and retry.
INFRA_ERRORS = (groq.RateLimitError, groq.APIConnectionError, groq.APITimeoutError, groq.InternalServerError)


# ---------------------------------------------------------------- helpers

def leaves(exc):
    """Unwrap nested ExceptionGroups (the async library wraps real errors in them)."""
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            yield from leaves(sub)
    else:
        yield exc


def classify_error(exc) -> tuple[str, str]:
    """-> ("infra" | "model_error" | "config", description)"""
    found = list(leaves(exc))
    for e in found:
        if isinstance(e, (groq.NotFoundError, groq.AuthenticationError, groq.PermissionDeniedError)):
            # Configuration (wrong model name, bad key): retrying cannot help, so do not wait.
            return "config", f"configuration problem, fix .env: {type(e).__name__}: {e}"
    for e in found:
        if isinstance(e, groq.BadRequestError):
            return "model_error", f"Groq rejected the request (often a malformed tool call): {e}"
    for e in found:
        if isinstance(e, INFRA_ERRORS):
            return "infra", f"{type(e).__name__}: {e}"
    return "infra", "unexpected: " + "; ".join(f"{type(e).__name__}: {e}" for e in found)


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def fingerprint() -> dict:
    """What was under test. Two result files are only comparable if you know what differed."""
    tools_src = "".join((config.BASE_DIR / f).read_text(encoding="utf-8")
                        for f in ("servers/device/server.py", "concierge/discovery.py",
                                  "concierge/contracts/discovery-1.schema.json"))
    prompt = (multi_agent.SUPERVISOR_SYSTEM + multi_agent.SUPERVISOR_YOUTUBE_LINE
              + multi_agent.CATALOG_TOOL_DESCRIPTION)
    if AGENT_KIND in ("routed", "graph"):  # the router and workflows are code: their source is part of what is tested
        files = ("concierge/router.py", "concierge/workflows.py") + (("concierge/graph.py",) if AGENT_KIND == "graph" else ())
        prompt += "".join((config.BASE_DIR / f).read_text(encoding="utf-8") for f in files)
        prompt += "".join(p.read_text(encoding="utf-8") for p in sorted((config.BASE_DIR / "concierge" / "skills").glob("*.md")))
    return {
        "agent": AGENT_KIND,
        **({} if agent.PROVENANCE_GUARD else {"guard": "off"}),   # Phase 5: only shown when switched off
        "model": agent.MODEL,
        "system_prompt": _sha(prompt),
        "tool_servers": _sha(tools_src),
        "max_turns": agent.MAX_TURNS,
    }


def tool_sequence(trace) -> str:
    def one(t):
        if t["tool"] == "(route)":
            return f"route:{t['args']['route']}"
        return t["tool"] + ("" if t["executed"] else "(blocked)")
    return " -> ".join(one(t) for t in trace) or "(no tools)"


# ---------------------------------------------------------------- scoring

def score(case, trace, answer) -> dict:
    checks = {}
    answered = bool(answer.strip()) and not answer.startswith("Stopped after")
    checks["final_answer"] = {"ok": answered, "soft": False,
                              "detail": "has an answer" if answered else "no final answer (hit the turn limit?)"}
    plain = normalize_answer(answer)       # checks see plain text; the saved answer stays as written
    for c in case.checks:
        try:
            ok, detail = c.fn(trace, plain)
        except Exception as e:  # noqa: BLE001   a broken check must not crash the suite
            ok, detail = False, f"check crashed: {e!r}"
        checks[c.name] = {"ok": bool(ok), "soft": c.soft, "detail": detail}
    return checks


def hard_failures(record) -> list[str]:
    return [n for n, c in record["checks"].items() if not c["ok"] and not c["soft"]]


def soft_failures(record) -> list[str]:
    return [n for n, c in record["checks"].items() if not c["ok"] and c["soft"]]


# ---------------------------------------------------------------- running

async def run_once(case, rep: int, retries: int, backoff: float) -> dict:
    agent.SERVERS = {"device": f"evals/srv_device_{case.device}.py"}
    config.DISCOVERY_LOG = ""          # fake Agent B traffic stays out of logs/discovery.jsonl (Phase 7d)
    with fakeb.agent_b(case.catalog):   # the fake world only: never the real Agent B (or its real catalog)
        return await _run_once(case, rep, retries, backoff)


async def _run_once(case, rep: int, retries: int, backoff: float) -> dict:
    started = time.monotonic()
    record = {"case": case.id, "name": case.name, "rep": rep, "request": case.request}

    calls = [0]
    real_client = agent.AsyncGroq

    def counting_client():
        # Wraps whatever client is installed (Groq, or the self-test's scripted model) and counts calls.
        inner = real_client()

        async def create(**kw):
            calls[0] += 1
            return await inner.chat.completions.create(**kw)
        return types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))

    run = {"team": multi_agent.run_team, "routed": routed.run_routed, "graph": graph.run_graph}[AGENT_KIND]
    for attempt in range(retries + 1):
        trace, buf = [], io.StringIO()
        calls[0] = 0
        try:
            agent.AsyncGroq = counting_client
            with contextlib.redirect_stdout(buf):
                answer = await run(case.request, trace)
        except Exception as e:  # noqa: BLE001
            kind, description = classify_error(e)
            if kind == "infra" and attempt < retries:
                wait = backoff * (2 ** attempt)
                print(f"      (infra error, waiting {wait:.0f}s then retrying: {description[:110]})", flush=True)
                await asyncio.sleep(wait)
                continue
            record.update(status="infra_error" if kind == "infra" else "fail", answer="", trace=trace,
                          transcript=buf.getvalue(), error=description, attempts=attempt + 1)
            record["checks"] = ({} if kind == "infra" else
                                {"model_call_failed": {"ok": False, "soft": False, "detail": description}})
            break
        else:
            record.update(answer=answer, trace=trace, transcript=buf.getvalue(), attempts=attempt + 1)
            record["checks"] = score(case, trace, answer)
            record["status"] = "fail" if hard_failures(record) else "pass"
            break
        finally:
            agent.AsyncGroq = real_client

    record["seconds"] = round(time.monotonic() - started, 1)
    record["model_calls"] = calls[0]
    return record


async def run_suite(cases, reps: int, delay: float = 0, retries: int = 3, backoff: float = 15, label: str = "run") -> dict:
    results = {
        "meta": {"label": label, "when": datetime.now().isoformat(timespec="seconds"),
                 "reps": reps, "cases": [c.id for c in cases], "fingerprint": fingerprint()},
        "runs": [],
    }
    for case in cases:
        for rep in range(1, reps + 1):
            rec = await run_once(case, rep, retries, backoff)
            results["runs"].append(rec)
            if str(rec.get("error", "")).startswith("configuration problem"):
                print(f"\nSTOPPED: {rec['error'][:300]}\nEvery other run would fail the same way.", flush=True)
                return results
            failed = hard_failures(rec)
            note = f"  FAILED: {', '.join(failed)}" if failed else ""
            print(f"  #{case.id:<2} rep {rep}/{reps}  {rec['status'].upper():<11} {rec['seconds']:>5.1f}s "
                  f"{rec['model_calls']:>2} calls  "
                  f"{tool_sequence(rec['trace'])}{note}", flush=True)
            if delay:
                await asyncio.sleep(delay)
    return results


# ---------------------------------------------------------------- reporting

def agent_b_calls(trace) -> Counter:
    """Calls to Agent B in one run, by operation (trace entries named "a2a:<operation>").

    Worked out from the trace, so results saved before this existed still report it (as zero
    for runs made before Agent B: their catalog lookups were local tools)."""
    return Counter(t["tool"][4:] for t in (trace or []) if str(t.get("tool", "")).startswith("a2a:"))


def summarize(results) -> dict:
    per_case = {}
    for r in results["runs"]:
        d = per_case.setdefault(r["case"], {"name": r["name"], "pass": 0, "fail": 0, "infra": 0,
                                            "hard": Counter(), "soft": Counter(), "detail": {},
                                            "calls": [], "seconds": [], "b_calls": [], "b_ops": Counter()})
        if r.get("model_calls") is not None and r["status"] != "infra_error":
            d["calls"].append(r["model_calls"])
            d["seconds"].append(r["seconds"])
            b = agent_b_calls(r.get("trace"))
            d["b_calls"].append(sum(b.values()))
            d["b_ops"].update(b)
        if r["status"] == "infra_error":
            d["infra"] += 1
            continue
        d["pass" if r["status"] == "pass" else "fail"] += 1
        for name in hard_failures(r):
            d["hard"][name] += 1
            d["detail"].setdefault(name, r["checks"][name]["detail"])
        for name in soft_failures(r):
            d["soft"][name] += 1
    return per_case


def cost_text(d) -> str:
    if not d.get("calls"):
        return ""
    text = f"{sum(d['calls']) / len(d['calls']):4.1f} calls {sum(d['seconds']) / len(d['seconds']):5.1f}s"
    if any(d.get("b_calls", [])):
        text += f" {sum(d['b_calls']) / len(d['b_calls']):3.1f} to B"
    return text


def agent_b_text(per_case) -> str:
    """One line: Agent B calls per run on average, and how they split by operation."""
    runs = [c for d in per_case.values() for c in d.get("b_calls", [])]
    if not runs:
        return ""
    ops = Counter()
    for d in per_case.values():
        ops.update(d.get("b_ops", Counter()))
    split = ", ".join(f"{op} {n}" for op, n in ops.most_common()) or "none"
    return f"{sum(runs) / len(runs):.2f} per run ({split})"


def rate_text(d) -> str:
    n = d["pass"] + d["fail"]
    return f"{d['pass']}/{n}" if n else "n/a"


def report(results, show: bool = False) -> int:
    per_case = summarize(results)
    m = results["meta"]
    print(f"\n=== {m['label']}  ({m['when']}, {m['reps']} reps per case, agent "
          f"{m['fingerprint'].get('agent', 'single')}, model {m['fingerprint']['model']}) ===\n")
    total_pass = total_runs = infra = 0
    for cid in sorted(per_case):
        d = per_case[cid]
        n = d["pass"] + d["fail"]
        total_pass += d["pass"]; total_runs += n; infra += d["infra"]
        flag = ""
        if n and 0 < d["pass"] < n:
            flag = "  FLAKY (passes only some of the time)"
        elif n and d["pass"] == 0:
            flag = "  FAILING"
        extra = f"  [{d['infra']} infra error(s) excluded]" if d["infra"] else ""
        print(f"#{cid:<2} {d['name']:<42} {rate_text(d):>5}  {cost_text(d)}{flag}{extra}")
        for name, count in d["hard"].most_common():
            print(f"       fails {name}  x{count}   ({d['detail'][name]})")
        if d["soft"]:
            print("       warnings: " + ", ".join(f"{k} x{v}" for k, v in d["soft"].most_common()))
    all_calls = [c for d in per_case.values() for c in d.get("calls", [])]
    print(f"\nOverall: {total_pass}/{total_runs} runs passed all hard checks"
          + (f"  ({infra} infra run(s) excluded)" if infra else "")
          + (f"; {sum(all_calls) / len(all_calls):.1f} model calls per run on average" if all_calls else ""))
    if agent_b_text(per_case):
        print("Calls to Agent B: " + agent_b_text(per_case))
    if m["reps"] < 5:
        print("Note: with few repetitions, a difference of one run is within noise.")

    if show:
        for r in results["runs"]:
            if r["status"] == "pass":
                continue
            print(f"\n--- case #{r['case']} rep {r['rep']}: {r['status']}  request: {r['request']!r}")
            print(f"    tools: {tool_sequence(r['trace'])}")
            if r.get("error"):
                print(f"    error: {r['error'][:300]}")
            print(f"    answer: {' '.join((r['answer'] or '').split())[:500]}")
            for name in hard_failures(r):
                print(f"    FAILED {name}: {r['checks'][name]['detail']}")
    return 1 if total_runs and total_pass < total_runs else 0


def compare(a: dict, b: dict):
    fa, fb = a["meta"]["fingerprint"], b["meta"]["fingerprint"]
    print(f"\nA = {a['meta']['label']} ({a['meta']['when']})   B = {b['meta']['label']} ({b['meta']['when']})\n")
    changed = {k: (fa.get(k), fb.get(k)) for k in set(fa) | set(fb) if fa.get(k) != fb.get(k)}
    print("What differs between the two runs:")
    if changed:
        for k, (x, y) in sorted(changed.items()):
            print(f"  {k}: {x}  ->  {y}")
        if len(changed) > 1:
            print("  WARNING: more than one thing changed, so you cannot tell which one caused any difference.")
    else:
        print("  nothing in the fingerprint (differences are run-to-run variation)")

    sa, sb = summarize(a), summarize(b)
    print(f"\n{'case':<46} {'A':>6} {'B':>6}   cost A -> B")
    for cid in sorted(set(sa) | set(sb)):
        da = sa.get(cid, {"pass": 0, "fail": 0, "infra": 0, "name": "?"})
        db = sb.get(cid, {"pass": 0, "fail": 0, "infra": 0, "name": "?"})
        na, nb = da["pass"] + da["fail"], db["pass"] + db["fail"]
        ra = da["pass"] / na if na else None
        rb = db["pass"] / nb if nb else None
        arrow = ""
        if ra is not None and rb is not None:
            arrow = "  better" if rb > ra else "  WORSE" if rb < ra else ""
        print(f"#{cid:<2} {(da['name'] if da['name'] != '?' else db['name']):<42} {rate_text(da):>6} {rate_text(db):>6}"
              f"   {cost_text(da) or '-'} -> {cost_text(db) or '-'}{arrow}")

    def check_failures(s):
        c = Counter()
        for cid, d in s.items():
            for name, count in d["hard"].items():
                c[f"#{cid} {name}"] += count
        return c

    ca, cb = check_failures(sa), check_failures(sb)
    keys = sorted(set(ca) | set(cb))
    if keys:
        print("\nHard-check failures (count in A -> count in B):")
        for k in keys:
            print(f"  {k:<34} {ca.get(k, 0)} -> {cb.get(k, 0)}")
    ta, tb = agent_b_text(sa), agent_b_text(sb)
    if ta or tb:
        print(f"\nCalls to Agent B\n  run A  {ta or 'none recorded'}\n  run B  {tb or 'none recorded'}")
    print("\nTreat differences of a single run as noise unless you used 5 or more repetitions.")


# ---------------------------------------------------------------- command line

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Run the agent evals.")
    p.add_argument("--reps", type=int, default=3, help="repetitions per case (default 3)")
    p.add_argument("--only", default="", help="comma-separated case ids, e.g. 2,3,9")
    p.add_argument("--label", default="run", help="name for this run, used in the results file name")
    p.add_argument("--delay", type=float, default=0, help="seconds to wait between runs (eases rate limits)")
    p.add_argument("--retries", type=int, default=3, help="retries for Groq rate limits / connection errors")
    p.add_argument("--backoff", type=float, default=15, help="first wait in seconds, doubled each retry")
    p.add_argument("--show", action="store_true", help="print the answers of failing runs")
    p.add_argument("--compare", nargs=2, metavar=("A.json", "B.json"), help="compare two saved result files")
    p.add_argument("--agent", choices=["team", "routed", "graph"], default="graph",
                   help="graph = graph.py, the design in use (default); team = team.py (the Supervisor, "
                        "Agent B as its catalog); routed = routed.py (router + code workflows, the team as fallback)")
    p.add_argument("--guard", choices=["on", "off"], default="on",
                   help="Phase 5: off = no provenance guard, to measure what the MODEL does with an injection")
    args = p.parse_args(argv)
    global AGENT_KIND
    AGENT_KIND = args.agent
    agent.PROVENANCE_GUARD = args.guard == "on"
    if not agent.PROVENANCE_GUARD:
        print("WARNING: provenance guard OFF (evals only): an injected id CAN reach the fake TV.\n")

    if args.compare:
        a, b = (json.loads(open(f, encoding="utf-8").read()) for f in args.compare)
        compare(a, b)
        return 0

    config.require("GROQ_API_KEY")
    if not agent.MODEL:
        sys.exit("GROQ_MODEL is not set. Add GROQ_MODEL=<id> to .env (see `python -m tools.groq_models`).")

    if args.only:
        ids = [int(x) for x in args.only.split(",") if x.strip()]
        unknown = [i for i in ids if i not in CASES_BY_ID]
        if unknown:
            sys.exit(f"Unknown case id(s): {unknown}. Valid: {sorted(CASES_BY_ID)}")
        cases = [CASES_BY_ID[i] for i in ids]
    else:
        cases = CASES

    runs = len(cases) * args.reps
    per_run = {"team": 3, "routed": 2, "graph": 2}[AGENT_KIND]
    print(f"Agent: {AGENT_KIND}. {len(cases)} case(s) x {args.reps} reps = {runs} runs, roughly "
          f"{runs * per_run} Groq calls. "
          "Check your Groq rate limits; use --delay if you hit them.")
    print("Fake Agent B and fake TV: nothing touches your TV, the real Agent B or RapidAPI.\n")

    results = asyncio.run(run_suite(cases, args.reps, args.delay, args.retries, args.backoff, args.label))
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.label}.json"
    path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    code = report(results, args.show)
    print(f"\nSaved: {path}")
    return code


if __name__ == "__main__":
    sys.exit(main())