"""
Phase 7b: SYSTEM tests. Agent A's real discovery client against the REAL Agent B, a separate process, over HTTP.

Agent B runs from its own repository (next to this one) with its own Python, in test mode: its FAKE catalog
(no RapidAPI, no YouTube) and no model key. Tokens are real: Agent A's service identity from Keycloak.
Everything else (the fake Agent B in conftest.py, 24 failure modes) tests Agent A alone; this file checks that
the two real programs agree, and that the time limits nest across them (Phase 7a).

    ok                 lookup_title, lookup_titles, search_youtube: checked results, ids playable
    not running        UNREACHABLE at once, never "not found"
    stuck too long     our deadline fires (we stop waiting; Agent B's late answer is never used)
    slow provider      Agent B's own tool timeout answers FIRST: a clean provider_error, before our deadline
    rate limited       rate_limited reaches us as an answer
    catalog-mcp dies   provider_error CATALOG_UNAVAILABLE, and the next request works again
    bad token          401, one new token, still 401: UNAUTHORIZED
    no model key       discover answers provider_error MISCONFIGURED (Agent B never calls a model here)

Skipped when Agent B's repository, its Python or Keycloak is not there.
Agent B's Python: AGENT_B_PYTHON, else the conda env "discovery-agent" next to this one's.
"""
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import config
from concierge import discovery, engine

B_REPO = Path(__file__).resolve().parents[2] / "streaming-discovery-agent"
FRIEND = "82182295"                 # Agent B's tests/fixtures.py
TUM_HI_HO = "Umqb9KENgmk"

pytestmark = pytest.mark.real_agent_b   # conftest.py: no fake Agent B for these tests


def agent_b_python() -> Path | None:
    if os.environ.get("AGENT_B_PYTHON"):
        return Path(os.environ["AGENT_B_PYTHON"])
    here = Path(sys.executable).resolve()
    env_dir = here.parent if here.parent.name != "bin" else here.parent.parent        # Windows / Linux conda
    candidate = env_dir.parent / "discovery-agent" / ("python.exe" if os.name == "nt" else "bin/python")
    return candidate if candidate.exists() else None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def need(condition: bool, why: str):
    if not condition:
        pytest.skip(why)


def keycloak_up() -> bool:
    try:
        urllib.request.urlopen(f"{config.OIDC_ISSUER}/.well-known/openid-configuration", timeout=3).close()
        return True
    except OSError:
        return False


@contextmanager
def agent_b(mode: str, **env):
    """Agent B as its own process, fake catalog in `mode`. Yields its URL; stops it after."""
    python = agent_b_python()
    need((B_REPO / "discovery_agent").exists(), f"Agent B's repository not found at {B_REPO}")
    need(python is not None and python.exists(), "Agent B's Python not found: set AGENT_B_PYTHON")
    port, state = free_port(), tempfile.mkdtemp(prefix="agent_b_state_")
    log_path = config.BASE_DIR / "logs" / f"test_with_agent_b_{mode}.log"
    log_path.parent.mkdir(exist_ok=True)
    proc_env = {**os.environ, "DISCOVERY_TEST_MODE": "1", "CATALOG_FAKE": mode, "DISCOVERY_PORT": str(port),
                "STATE_DIR": state, "GROQ_API_KEY": "", "RAPIDAPI_KEY": "not-used-fake-catalog",
                "OIDC_ISSUER": config.OIDC_ISSUER, "PYTHONIOENCODING": "utf-8", "TRACING": "",
                "REQUEST_LOG": "", **env}            # test traffic stays out of Agent B's request log
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen([str(python), "-m", "discovery_agent"], cwd=B_REPO, env=proc_env,
                                stdout=log, stderr=subprocess.STDOUT)
        url = f"http://127.0.0.1:{port}"
        try:
            for _ in range(300):                         # up to ~30 s: it checks its tools against catalog-mcp
                if proc.poll() is not None:
                    raise RuntimeError(f"Agent B exited early; see {log_path}")
                try:
                    urllib.request.urlopen(f"{url}/healthz", timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"Agent B did not start; see {log_path}")
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(state, ignore_errors=True)


@contextmanager
def pointed_at(url: str, token_source=None):
    """Agent A's real client, pointed at `url`, with its real service token (or a stand-in)."""
    saved = (config.DISCOVERY_AGENT_URL, config.DISCOVERY_CLIENT_SECRET, dict(config.DISCOVERY_TIMEOUTS),
             discovery.token_source)
    config.DISCOVERY_AGENT_URL = url
    config.DISCOVERY_CLIENT_SECRET = config.DISCOVERY_CLIENT_SECRET or "concierge-agent-dev-secret"   # the realm's dev value
    if token_source:
        discovery.token_source = token_source
    discovery.reset()
    try:
        yield
    finally:
        (config.DISCOVERY_AGENT_URL, config.DISCOVERY_CLIENT_SECRET, timeouts, discovery.token_source) = saved
        config.DISCOVERY_TIMEOUTS.clear()
        config.DISCOVERY_TIMEOUTS.update(timeouts)
        discovery.reset()


def run(coro):
    return asyncio.run(coro)


def fails_with(coro, kind, code=None):
    try:
        run(coro)
    except kind as e:
        if code:
            assert e.code == code, e
        return e
    raise AssertionError(f"expected {kind.__name__} {code or ''}")


# ----------------------------------------------------------------- tests
def test_the_three_lookups_work_end_to_end():
    need(keycloak_up(), "Keycloak not reachable: Agent A cannot get its service token")
    with agent_b("ok") as url, pointed_at(url), engine.searched_ids_scope() as seen:
        matches = run(discovery.lookup_title("The Friend", "2025", None, "test"))
        items = run(discovery.lookup_titles([{"title": "The Friend", "year": "2025"}, {"title": "zzzxqq"}], None, "test"))
        videos = run(discovery.search_youtube("tum hi ho arijit singh", None, "test"))
    assert matches == [{"title": "The Friend", "year": "2025", "ids": {"netflix": FRIEND}}], matches
    assert [i["status"] for i in items] == ["found", "not_found"], items
    assert videos[0]["video_id"] == TUM_HI_HO
    assert {("netflix", FRIEND), ("youtube", TUM_HI_HO)} <= seen          # validated ids, and only those, playable


def test_agent_b_not_running_is_unreachable_at_once():
    # No Keycloak needed: the connection is refused before any token would be checked.
    async def stand_in():
        return "not-a-real-token", time.time() + 300
    with pointed_at(f"http://127.0.0.1:{free_port()}", token_source=stand_in):
        start = time.monotonic()
        fails_with(discovery.lookup_title("The Friend", None, None, "test"), discovery.DiscoveryUnavailable, "UNREACHABLE")
    assert time.monotonic() - start < 5


def test_agent_b_stuck_past_our_deadline_is_a_timeout():
    need(keycloak_up(), "Keycloak not reachable")
    with agent_b("slow", SLOW_S="30") as url, pointed_at(url):
        config.DISCOVERY_TIMEOUTS["lookup_title"] = 2           # we give up long before Agent B's budget ends
        start = time.monotonic()
        fails_with(discovery.lookup_title("Slow Title", None, None, "test"), discovery.DiscoveryUnavailable, "TIMEOUT")
        took = time.monotonic() - start
    assert 3.5 < took < 8, took                                    # 2 s, one retry of 2 s, then give up


def test_a_slow_provider_is_answered_by_agent_b_before_our_deadline():
    # Phase 7a, the point of nesting: catalog-mcp hangs 30 s; Agent B's tool timeout (11 s) answers FIRST,
    # inside its 12 s budget, inside our 15 s deadline. So: a clean result, no TIMEOUT, no retry of ours.
    need(keycloak_up(), "Keycloak not reachable")
    with agent_b("slow", SLOW_S="30") as url, pointed_at(url):
        start = time.monotonic()
        e = fails_with(discovery.lookup_title("Slow Title", None, None, "test"), discovery.DiscoveryFailed)
        took = time.monotonic() - start
    assert e.outcome == "provider_error" and e.code in ("TOOL_TIMEOUT", "DEADLINE"), e
    assert took < config.DISCOVERY_TIMEOUTS["lookup_title"], took


def test_a_rate_limited_provider_reaches_us_as_an_answer():
    need(keycloak_up(), "Keycloak not reachable")
    with agent_b("rate_limited") as url, pointed_at(url):
        e = fails_with(discovery.lookup_title("The Friend", None, None, "test"), discovery.DiscoveryFailed)
    assert e.outcome == "rate_limited" and e.code == "RATE_LIMITED", e


def test_when_catalog_mcp_dies_the_next_request_works_again():
    need(keycloak_up(), "Keycloak not reachable")
    with agent_b("crash_second") as url, pointed_at(url):
        e = fails_with(discovery.lookup_title("The Friend", "2025", None, "test"), discovery.DiscoveryFailed)
        again = run(discovery.lookup_title("The Friend", "2025", None, "test"))
    assert e.outcome == "provider_error" and e.code == "CATALOG_UNAVAILABLE", e
    assert again[0]["ids"] == {"netflix": FRIEND}


def test_a_bad_token_is_refused_after_one_new_token():
    need(keycloak_up(), "Keycloak not reachable")
    issued = []

    async def bad():
        issued.append(1)
        return "not-a-real-token", time.time() + 300
    with agent_b("ok") as url, pointed_at(url, token_source=bad):
        fails_with(discovery.lookup_title("The Friend", None, None, "test"), discovery.DiscoveryUnavailable, "UNAUTHORIZED")
    assert len(issued) == 2                                         # the first, and ONE refresh


def test_discover_without_a_model_key_says_so():
    need(keycloak_up(), "Keycloak not reachable")
    with agent_b("ok") as url, pointed_at(url):
        e = fails_with(discovery.discover("Where is The Friend streaming?", None, "test"), discovery.DiscoveryFailed)
    assert e.outcome == "provider_error" and e.code == "MISCONFIGURED", e
