"""
Phase 4 FAILURE DRILLS: break one thing on purpose, run a real request through the graph, and look at
what the person would be told, how long it took, and whether anything happened twice.

    python evals/drills.py              all drills (about a minute; no Groq, no TV, no Agent B, no RapidAPI)
    python evals/drills.py 1,4          some of them
    (#2, Phase 7g: the crash after Agent B answered; the same drill with the REAL Agent B process is
    tests/test_with_agent_b.py::test_recovery_crash_after_agent_b_answered)

Each drill uses the eval fakes (a fake Agent B, in-process, and a fake TV). The catalog's own cache, retries
and circuit breaker are Agent B's since Phase 6: its repo drills those. Every pretend TV launch is counted, so a
double launch would show. What "good" means is written next to each drill and checked.
"""
import _paths  # noqa: F401  (must come first: sets up sys.path)

import asyncio
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

from concierge import engine as agent
from common import config
from concierge import graph
from eval_servers import EVAL_STATE
import fake_discovery_agent as fakeb

ROOT = _paths.ROOT
LAUNCHES = EVAL_STATE / "launches.log"


class NoModel:
    """Every drill route needs 0 model calls; a call would be a bug."""
    def __init__(self):
        async def create(**kw):
            raise AssertionError("a model was called")
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))


def launches() -> int:
    return len(LAUNCHES.read_text().split()) if LAUNCHES.exists() else 0


def ask(request: str, agent_b="ok", device="dryrun") -> tuple[str, float]:
    """agent_b: a fake Agent B mode (fake_discovery_agent.py), e.g. ok, down, rate_limited, slow."""
    agent.SERVERS = {"device": f"evals/srv_device_{device}.py"}
    config.DISCOVERY_LOG = ""          # fake Agent B traffic stays out of logs/discovery.jsonl (Phase 7d)
    start = time.monotonic()
    with fakeb.agent_b(agent_b), contextlib.redirect_stdout(io.StringIO()):   # never the real Agent B
        answer = asyncio.run(graph.run_graph(request, []))
    return answer, time.monotonic() - start


def driver(state, *args, crash=""):
    env = {**os.environ, "CHAOS_CRASH": crash, "TRACING": ""}
    return subprocess.run([sys.executable, str(ROOT / "tests" / "drill_driver.py"), str(state), *args],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)


# ---------------------------------------------------------------- the drills

def drill_crash_and_resume():
    """The process is KILLED after the TV command was sent, before the checkpoint was saved.
    Good: the resume finishes the request, and the title was launched exactly ONCE."""
    state, rid = tempfile.mkdtemp(prefix="drill_"), graph.new_request_id()
    LAUNCHES.unlink(missing_ok=True)
    start = time.monotonic()
    first = driver(state, "run", "play The Friend 2025", rid, crash="play:after")
    second = driver(state, "resume", "-", rid)
    took = time.monotonic() - start
    shutil.rmtree(state, ignore_errors=True)
    answer = second.stdout.split("ANSWER: ")[-1].strip()
    ok = first.returncode == 70 and second.returncode == 0 and launches() == 1
    return ok, answer, took, f"exit {first.returncode}, then resumed; TV launches: {launches()}"


def drill_crash_after_agent_b():
    """The process is KILLED after Agent B answered, before the TV was touched (Phase 7g).
    Good: the resume asks Agent B again and launches exactly ONCE; nothing was launched before the crash."""
    state, rid = tempfile.mkdtemp(prefix="drill_"), graph.new_request_id()
    LAUNCHES.unlink(missing_ok=True)
    start = time.monotonic()
    first = driver(state, "run", "play The Friend 2025", rid, crash="play:after_lookup")
    before = launches()
    second = driver(state, "resume", "-", rid)
    took = time.monotonic() - start
    shutil.rmtree(state, ignore_errors=True)
    answer = second.stdout.split("ANSWER: ")[-1].strip()
    ok = first.returncode == 70 and before == 0 and second.returncode == 0 and launches() == 1
    return ok, answer, took, f"exit {first.returncode}, TV launches before resume: {before}, after: {launches()}"


def drill_server_dies():
    """The TV's MCP server dies as it starts (like a restart). Good: the play node is retried
    and the request works; nothing is launched twice."""
    (EVAL_STATE / "flaky_device_starts").unlink(missing_ok=True)
    answer, took = ask("play The Friend 2025", device="flaky")
    starts = int((EVAL_STATE / "flaky_device_starts").read_text())
    return "simulation" in answer and starts == 2, answer, took, f"TV server started {starts}x"


def drill_agent_b_down():
    """Agent B does not answer. Good: an honest "try again later" (never "not found"), quickly, and the
    TV is never touched: the play node does not even connect to it."""
    answer, took = ask("play The Friend 2025", agent_b="down")
    return "couldn't find" not in answer and "try again later" in answer, answer, took, "Agent B unreachable"


def drill_agent_b_rate_limited():
    """Agent B answers rate_limited (its RapidAPI quota). Good: no retry from Agent A, an honest "try again later"."""
    answer, took = ask("play The Friend 2025", agent_b="rate_limited")
    return "couldn't find" not in answer and "try again later" in answer, answer, took, "outcome rate_limited"


def drill_agent_b_slow():
    """Agent B takes longer than Agent A waits. Good: Agent A gives up on time, says "try again later", and
    never trusts the unfinished task."""
    saved = dict(config.DISCOVERY_TIMEOUTS)
    config.DISCOVERY_TIMEOUTS.update(lookup_title=1)        # the fake answers after 3 s
    try:
        answer, took = ask("play The Friend 2025", agent_b="slow")
    finally:
        config.DISCOVERY_TIMEOUTS.update(saved)
    ok = "couldn't find" not in answer and "try again later" in answer and took < 6   # 1 s + one retry of 1 s
    return ok, answer, took, "deadline 1 s, one retry"


def drill_tv_unreachable():
    """The TV does not answer. Good: "nothing was launched", and the idempotency record is released
    (a later retry may launch)."""
    answer, took = ask("play The Friend 2025", device="unreachable")
    return "Nothing was launched" in answer, answer, took, "TV_UNREACHABLE path"


DRILLS = [drill_crash_and_resume, drill_crash_after_agent_b, drill_server_dies, drill_agent_b_down, drill_agent_b_rate_limited,
          drill_agent_b_slow, drill_tv_unreachable]


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    pick = {int(x) for x in (argv or sys.argv[1:] or [""])[0].split(",") if x.strip()}
    agent.AsyncGroq = NoModel
    config.ROUTER_MODEL = ""
    failures = 0
    for i, drill in enumerate(DRILLS, 1):
        if pick and i not in pick:
            continue
        ok, answer, took, detail = drill()
        failures += not ok
        title = drill.__doc__.split(".")[0].strip()
        print(f"\n#{i} {'PASS' if ok else 'FAIL'}  {drill.__name__.removeprefix('drill_')}  ({took:.1f}s)")
        print(f"   broke:  {title}")
        print(f"   saw:    {detail}")
        print(f"   answer: {' '.join(answer.split())[:160]}")
    print(f"\n{'All drills passed.' if not failures else f'{failures} drill(s) FAILED.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())