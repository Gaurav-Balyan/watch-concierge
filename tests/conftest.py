"""
Which catalog every test uses, decided HERE and not by .env.

    Agent A talks to a FAKE Agent B (evals/fake_discovery_agent.py, mode "ok"), in-process: Agent B is the
    only catalog Agent A has (Phase 6). The fixture `agent_b` is that fake; a test can switch it,
    e.g. agent_b.mode = "rate_limited", and read agent_b.requests.
    @pytest.mark.real_agent_b: no fake; the system tests (test_with_agent_b.py) start the REAL Agent B.

Running a test file directly (python tests/test_x.py) does not load this file: use pytest.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def pytest_configure(config):
    config.addinivalue_line("markers", "real_agent_b: a system test against the REAL Agent B process (no fake)")
    from common import config as app_config
    app_config.DISCOVERY_LOG = ""       # Phase 7d: tests never write to logs/discovery.jsonl (one test sets a temp file)
    # Phase 8e: test spans never go to Jaeger or Application Insights, here or in the servers the tests start
    # (they inherit this environment), whatever .env says.
    app_config.TRACING = []
    import os
    os.environ.update({"TRACING": "", "APPLICATIONINSIGHTS_CONNECTION_STRING": ""})


@pytest.fixture(autouse=True)
def agent_b(request):
    if request.node.get_closest_marker("real_agent_b"):
        yield None                     # tests/test_with_agent_b.py starts the real one itself
        return
    import fake_discovery_agent as fakeb
    with fakeb.agent_b("ok") as fake:
        yield fake
