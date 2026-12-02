"""
Phase 7d: numbers from Agent A's log of its Agent B calls (logs/discovery.jsonl, one JSON line per call).

    python -m tools.latency_report                       # the whole log
    python -m tools.latency_report --since 2026-12-02    # lines from this date (UTC) on
    python -m tools.latency_report --file other.jsonl

Per operation: calls, error rate, outcomes/codes, p50 / p95 / max duration as Agent A waited for it, and how
often it needed a second attempt or a new token. Agent B's own side: scripts/latency_report.py in its repo
(same request_id and trace_id, so a slow call can be found in both logs and in Jaeger).
"""
import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (no interpolation: with few values, an observed value is more honest)."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def read(path: Path, since: str | None) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            print(f"(line {n} is not JSON: skipped)", file=sys.stderr)
            continue
        if since and row.get("ts", "") < since:
            continue
        rows.append(row)
    return rows


def ms(v) -> str:
    return "-" if v is None else (f"{v / 1000:.1f}s" if v >= 1000 else f"{v:.0f}ms")


def report(rows: list[dict]) -> str:
    out = [f"{len(rows)} call(s) to Agent B, {rows[0]['ts'] if rows else '-'} .. {rows[-1]['ts'] if rows else '-'}\n",
           f"{'operation':<16}{'n':>5}{'errors':>8}{'p50':>9}{'p95':>9}{'max':>9}{'retried':>9}{'new token':>11}"]
    by_op = defaultdict(list)
    for r in rows:
        by_op[r.get("operation") or "(none)"].append(r)
    for op, rs in sorted(by_op.items()):
        durations = [r["duration_ms"] for r in rs if "duration_ms" in r]
        errors = sum(r.get("outcome") != "ok" for r in rs)
        retried = sum(r.get("attempts", 1) > 1 for r in rs)
        refreshed = sum(bool(r.get("token_refreshed")) for r in rs)
        out.append(f"{op:<16}{len(rs):>5}{f'{errors / len(rs):.0%}':>8}{ms(percentile(durations, 50)):>9}"
                   f"{ms(percentile(durations, 95)):>9}{ms(max(durations, default=None)):>9}{retried:>9}{refreshed:>11}")
    codes = Counter((r.get("operation"), r.get("outcome"), r.get("code")) for r in rows if r.get("outcome") != "ok")
    if codes:
        out.append("\nnot ok (operation, outcome, code): count")
        for (op, outcome, code), n in codes.most_common():
            out.append(f"  {op} {outcome} {code or ''}: {n}")
    return "\n".join(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--file", type=Path, default=ROOT / "logs" / "discovery.jsonl")
    p.add_argument("--since", help="ISO date or time (UTC), e.g. 2026-12-02 or 2026-12-02T15:00")
    a = p.parse_args(argv)
    if not a.file.exists():
        print(f"No log at {a.file}: it is written as Agent A calls Agent B (DISCOVERY_LOG).")
        return 1
    rows = read(a.file, a.since)
    print(report(rows) if rows else "No calls in that range.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
