"""
Phase 6c: which catalog every test uses, decided HERE and not by .env.

    default                    Agent A talks to a FAKE Agent B (evals/fake_discovery_agent.py, mode "ok"),
                               in-process. Agent B is the only catalog: this is how Agent A runs from now on.
                               The fixture `agent_b` is that fake; a test can switch it, e.g.
                               agent_b.mode = "rate_limited".
    @pytest.mark.legacy_catalog
                               the test exercises Agent A's OLD catalog components (the in-process Catalog
                               agent, servers/catalog_agent, catalog-mcp over HTTP). It runs with
                               DISCOVERY_AGENT_URL empty. These tests are deleted or rewritten in step 6d,
                               together with the components.

Running a test file directly (python tests/test_x.py) does not load this file: use pytest.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def pytest_configure(config):
    config.addinivalue_line("markers", "legacy_catalog: uses Agent A's old catalog components (removed in 6d)")


@pytest.fixture(autouse=True)
def agent_b(request):
    from common import config
    if request.node.get_closest_marker("legacy_catalog"):
        saved = config.DISCOVERY_AGENT_URL
        config.DISCOVERY_AGENT_URL = ""
        try:
            yield None
        finally:
            config.DISCOVERY_AGENT_URL = saved
        return
    import fake_discovery_agent as fakeb
    with fakeb.agent_b("ok") as fake:
        yield fake
