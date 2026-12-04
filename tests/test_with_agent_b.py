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
    Phase 7g, RECOVERY DRILLS (Agent A killed mid-request, then resumed; Agent B keeps running):
    crash after B      killed after Agent B answered, before the TV: the resume asks Agent B again, launches once
    crash after play   killed after the TV command, before the checkpoint: asks again, the repeat is recognised

Skipped when Agent B's repository, its Python or Keycloak is not there.
Agent B's Python: AGENT_B_PYTHON, else the conda env "discovery-agent" next to this one's.
"""
import asyncio
import json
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
                "REQUEST_LOG": "",                   # test traffic stays out of Agent B's request log
                # Phase 8: this local Agent B checks KEYCLOAK tokens, whatever its .env says for Azure (Entra).
                # Environment variables win over .env, so these pin it.
                "DISCOVERY_AUDIENCE": "discovery-agent", "ACCESS_FILE": "config/access.json",
                "OIDC_JWKS_URL": "", "DISCOVERY_PUBLIC_URL": "", "DISCOVERY_HOST": "127.0.0.1", **env}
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
             discovery.token_source, config.DISCOVERY_CLIENT_ID, config.DISCOVERY_TOKEN_ISSUER,
             config.DISCOVERY_TOKEN_SCOPE)
    config.DISCOVERY_AGENT_URL = url
    # The local Agent B checks KEYCLOAK tokens: always the realm's client and dev secret here, even when .env
    # points Agent A at the Azure Agent B with an Entra ID identity (Phase 8).
    config.DISCOVERY_CLIENT_ID, config.DISCOVERY_CLIENT_SECRET = "concierge-agent", "concierge-agent-dev-secret"
    config.DISCOVERY_TOKEN_ISSUER, config.DISCOVERY_TOKEN_SCOPE = config.OIDC_ISSUER, ""
    if token_source:
        discovery.token_source = token_source
    discovery.reset()
    try:
        yield
    finally:
        (config.DISCOVERY_AGENT_URL, config.DISCOVERY_CLIENT_SECRET, timeouts, discovery.token_source,
         config.DISCOVERY_CLIENT_ID, config.DISCOVERY_TOKEN_ISSUER, config.DISCOVERY_TOKEN_SCOPE) = saved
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


# ----------------------------------------------------------------- Phase 7g: recovery drills, two processes
ROOT = Path(__file__).resolve().parent.parent


def launches() -> list[str]:
    from eval_servers import EVAL_STATE                 # the fake LIVE TV writes every pretend launch here
    path = EVAL_STATE / "launches.log"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


def drill(url: str, state: str, command: str, request: str, request_id: str, crash: str = ""):
    """Agent A's graph in its own process (tests/drill_driver.py), against the real Agent B at `url`."""
    env = {**os.environ, "CHAOS_CRASH": crash, "TRACING": "", "DRILL_AGENT_B_URL": url,
           # the local Agent B checks Keycloak tokens (see pointed_at), whatever .env says
           "DISCOVERY_CLIENT_ID": "concierge-agent", "DISCOVERY_CLIENT_SECRET": "concierge-agent-dev-secret",
           "DISCOVERY_TOKEN_ISSUER": config.OIDC_ISSUER, "DISCOVERY_TOKEN_SCOPE": ""}
    return subprocess.run([sys.executable, str(ROOT / "tests" / "drill_driver.py"), state, command, request,
                           request_id], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)


def lookups(log: Path) -> list[dict]:
    """Agent B's own record of the lookup_title requests it answered (its request log, Phase 7d)."""
    if not log.exists():
        return []
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("operation") == "lookup_title"]


def recovery_drill(crash: str):
    need(keycloak_up(), "Keycloak not reachable")
    from eval_servers import EVAL_STATE
    (EVAL_STATE / "launches.log").unlink(missing_ok=True)
    state = tempfile.mkdtemp(prefix="wc_drill7g_")
    log = Path(tempfile.mkdtemp(prefix="agent_b_log_")) / "requests.jsonl"
    request_id = f"drill7g-{os.getpid()}-{os.urandom(3).hex()}"
    with agent_b("ok", REQUEST_LOG=str(log)) as url:
        first = drill(url, state, "run", "play The Friend 2025", request_id, crash=crash)
        after_crash = launches()
        resumed = drill(url, state, "resume", "-", request_id)
    shutil.rmtree(state, ignore_errors=True)
    assert first.returncode == 70, (first.returncode, first.stdout[-500:], first.stderr[-500:])
    assert "ANSWER" not in first.stdout
    assert resumed.returncode == 0, (resumed.stdout[-800:], resumed.stderr[-800:])
    assert "next: play" in resumed.stdout
    assert "Netflix" in resumed.stdout.split("ANSWER: ")[-1]
    return first, resumed, after_crash, launches(), lookups(log), request_id


def test_recovery_crash_after_agent_b_answered():
    first, resumed, after_crash, after, seen, request_id = recovery_drill("play:after_lookup")
    assert "killing the process after lookup" in first.stdout
    assert after_crash == []                                       # the TV was never touched before the crash
    assert after == [FRIEND]                                       # one launch, by the resumed run
    # Agent B answered twice, for the SAME request: once before the crash, once on resume (nothing of the
    # play node was saved, so it runs again from its first line). Agent B's answers are never cached in A.
    assert [r["request_id"] for r in seen] == [request_id, request_id], seen
    assert all(r["outcome"] == "ok" for r in seen), seen
    assert "not sent a second time" not in resumed.stdout


def test_recovery_crash_after_the_tv_command():
    first, resumed, after_crash, after, seen, request_id = recovery_drill("play:after")
    assert after_crash == [FRIEND]                                 # the TV command WAS sent before the crash
    assert after == [FRIEND]                                       # STILL one: the idempotency key was recognised
    assert [r["request_id"] for r in seen] == [request_id, request_id], seen
    assert "not sent a second time" in resumed.stdout, resumed.stdout[-500:]
