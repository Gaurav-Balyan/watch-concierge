"""
Which catalog every test uses, decided HERE and not by .env.

    Agent A talks to a FAKE Agent B (evals/fake_discovery_agent.py, mode "ok"), in-process: Agent B is the
    only catalog Agent A has (Phase 6). The fixture `agent_b` is that fake; a test can switch it,
    e.g. agent_b.mode = "rate_limited", and read agent_b.requests.

Running a test file directly (python tests/test_x.py) does not load this file: use pytest.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def agent_b():
    import fake_discovery_agent as fakeb
    with fakeb.agent_b("ok") as fake:
        yield fake
