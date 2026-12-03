"""Phase 7f: the eval report counts calls to Agent B, also in result files saved before it did."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import run_evals  # noqa: E402


def _run(case, trace, status="pass", calls=1):
    return {"case": case, "name": f"case {case}", "status": status, "model_calls": calls,
            "seconds": 2.0, "trace": trace, "checks": {}}


def test_counts_agent_b_calls_by_operation():
    trace = [{"tool": "a2a:lookup_title"}, {"tool": "launch_app"}, {"tool": "a2a:lookup_title"},
             {"tool": "a2a:discover"}]
    assert run_evals.agent_b_calls(trace) == {"lookup_title": 2, "discover": 1}
    assert run_evals.agent_b_calls(None) == {}


def test_summary_and_report_line():
    results = {"runs": [_run(1, [{"tool": "a2a:lookup_title"}]), _run(1, []),
                        _run(2, [{"tool": "a2a:discover"}, {"tool": "a2a:lookup_titles"}]),
                        _run(2, [{"tool": "a2a:discover"}], status="infra_error")]}
    per_case = run_evals.summarize(results)
    assert per_case[1]["b_calls"] == [1, 0]
    assert per_case[2]["b_calls"] == [2]          # the infra error is left out
    line = run_evals.agent_b_text(per_case)
    assert line.startswith("1.00 per run")
    assert "lookup_title 1" in line and "discover 1" in line and "lookup_titles 1" in line
    assert "to B" in run_evals.cost_text(per_case[2])


def test_old_results_without_agent_b():
    per_case = run_evals.summarize({"runs": [_run(1, [{"tool": "find_title"}])]})
    assert run_evals.agent_b_text(per_case).startswith("0.00 per run (none)")
    assert "to B" not in run_evals.cost_text(per_case[1])
