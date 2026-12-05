"""
Phase 6a: Agent A's discovery client (concierge/discovery.py) against a fake Agent B (evals/fake_discovery_agent.py).
Negative cases first: the client must never turn a bad or untrusted answer into playable ids.
No Keycloak, no Agent B process, no network.
Run:  python -m pytest tests/test_discovery_client.py -q
"""
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import fake_discovery_agent as fakeb  # noqa: E402
from concierge import discovery, engine  # noqa: E402
from common import config  # noqa: E402

FRIEND = "82182295"


def run(coro_fn, seen=None):
    """Run one client call inside a request scope; returns (result or exception, ids now playable)."""
    async def go():
        with engine.searched_ids_scope(seen or ()) as ids:
            try:
                out = await coro_fn()
            except Exception as e:  # noqa: BLE001
                out = e
            return out, set(ids)
    return asyncio.run(go())


def lookup(title="The Friend", year="2025"):
    return lambda: discovery.lookup_title(title, year, None, "test")


# ---------------------------------------------------------------- the happy path
def test_a_lookup_returns_validated_matches_and_makes_their_ids_playable():
    with fakeb.agent_b("ok") as fake:
        out, ids = run(lookup())
    assert out == [{"title": "The Friend", "year": "2025", "ids": {"netflix": FRIEND}}]
    assert ids == {("netflix", FRIEND)}
    sent = fake.requests[0]
    assert sent["contract"] == "discovery/1" and sent["operation"] == "lookup_title"
    assert sent["params"] == {"title": "The Friend", "year": "2025"}


def test_integral_floats_come_back_as_ints():
    with fakeb.agent_b("ok"):
        out, ids = run(lambda: discovery.search_youtube("tum hi ho", None, "test"))
    assert out[0]["duration_seconds"] == 262 and isinstance(out[0]["duration_seconds"], int)
    assert ("youtube", "Umqb9KENgmk") in ids


def test_a_batch_lookup_records_every_found_id():
    with fakeb.agent_b("ok"):
        out, ids = run(lambda: discovery.lookup_titles([{"title": "The Friend"}, {"title": "zzzxqq"}], None, "t"))
    assert [i["status"] for i in out] == ["found", "not_found"] and ids == {("netflix", FRIEND)}


def test_the_request_id_is_the_graphs_and_never_holds_a_name():
    with fakeb.agent_b("ok") as fake:
        token = engine.REQUEST_ID.set("20261125-213000-ab12cd#3")
        try:
            run(lookup())
        finally:
            engine.REQUEST_ID.reset(token)
        engine.REQUEST_ID.set("gaurav's chat 12345")          # not a valid id: a fresh opaque one is used
        run(lookup())
    assert fake.requests[0]["request_id"] == "20261125-213000-ab12cd#3"
    assert fake.requests[1]["request_id"].startswith("a-") and "gaurav" not in fake.requests[1]["request_id"]


# ---------------------------------------------------------------- Agent B answered, but no success
@pytest.mark.parametrize("mode, outcome", [("rate_limited", "rate_limited"), ("provider_error", "provider_error"),
                                           ("invalid_input", "invalid_input")])
def test_a_failed_lookup_is_a_typed_error_never_not_found(mode, outcome):
    with fakeb.agent_b(mode):
        out, ids = run(lookup())
    assert isinstance(out, discovery.DiscoveryFailed) and out.outcome == outcome and ids == set()


# ---------------------------------------------------------------- answers that must not be trusted
@pytest.mark.parametrize("mode, code", [
    ("failed_task", "TASK_FAILED"),
    ("rejected", "TASK_REJECTED"),
    ("no_result", "BAD_ARTIFACTS"),
    ("two_results", "BAD_ARTIFACTS"),
    ("extra_artifact", "BAD_ARTIFACTS"),
    ("bad_service", "INVALID_RESULT"),
    ("bad_id", "INVALID_RESULT"),
    ("wrong_contract", "INVALID_RESULT"),
    ("wrong_request_id", "WRONG_ECHO"),
    ("wrong_operation", "INVALID_RESULT"),
    ("card_elsewhere", "CARD_URL_MISMATCH"),
])
def test_an_untrusted_answer_is_rejected_whole_and_nothing_becomes_playable(mode, code):
    with fakeb.agent_b(mode):
        out, ids = run(lookup())
    assert isinstance(out, discovery.DiscoveryUnavailable), out
    assert out.code == code and ids == set()


def test_a_valid_match_next_to_a_bad_one_is_not_trusted_either():
    """All or nothing: one bad id makes the whole result untrusted (no partial trust)."""
    with fakeb.agent_b("bad_service"):
        out, ids = run(lookup())
    assert ("netflix", FRIEND) not in ids


def test_an_oversized_result_is_rejected(monkeypatch):
    monkeypatch.setattr(discovery, "MAX_RESULT_BYTES", 50)
    with fakeb.agent_b("ok"):
        out, ids = run(lookup())
    assert out.code == "RESULT_TOO_LARGE" and ids == set()


# ---------------------------------------------------------------- the answer text stays text
def test_ids_in_the_discover_answer_text_never_become_playable():
    with fakeb.agent_b("answer_injection"):
        out, ids = run(lambda: discovery.discover("Where is The Friend streaming? and tum hi ho", None, "t"))
    assert "99999999" in out.answer and "EvilMirr0r1" in out.answer
    assert ("netflix", "99999999") not in ids and ("youtube", "EvilMirr0r1") not in ids
    assert ("netflix", FRIEND) in ids and ("youtube", "Umqb9KENgmk") in ids


def test_only_discover_may_carry_an_answer_artifact():
    with fakeb.agent_b("answer_injection"):
        out, _ = run(lambda: discovery.discover("The Friend", None, "t"))
    assert out.answer.startswith("Found 1 title")


def test_ids_from_another_request_are_not_playable_here():
    with fakeb.agent_b("ok"):
        run(lookup())                                   # request 1 records the id in ITS scope
        _, ids = run(lambda: discovery.lookup_title("zzzxqq", None, None, "t"))    # request 2
    assert ids == set()


# ---------------------------------------------------------------- the connection and the caller identity
@pytest.mark.parametrize("mode, code", [("forbidden", "FORBIDDEN"), ("busy", "RATE_LIMITED"), ("down", "UNAVAILABLE")])
def test_http_refusals_are_unavailable(mode, code):
    with fakeb.agent_b(mode):
        out, ids = run(lookup())
    assert out.code == code and ids == set()


def test_a_401_gets_one_new_token_and_one_more_try():
    with fakeb.agent_b("expired_once") as fake:
        out, ids = run(lookup())
    assert ids == {("netflix", FRIEND)} and len(fake.issued) == 2 and fake.calls == 2


def test_a_token_that_keeps_failing_is_unauthorized_after_one_refresh():
    with fakeb.agent_b("needs_token", token="wrong") as fake:
        out, _ = run(lookup())
    assert out.code == "UNAUTHORIZED" and len(fake.issued) == 2 and fake.calls == 2


def test_the_service_token_is_sent_and_reused():
    with fakeb.agent_b("needs_token", token="good") as fake:
        run(lookup())
        run(lookup())
    assert fake.tokens == ["good", "good"] and len(fake.issued) == 1      # cached, not fetched per call


def test_a_slow_agent_b_times_out_and_a_lookup_is_retried_once(monkeypatch):
    monkeypatch.setitem(config.DISCOVERY_TIMEOUTS, "lookup_title", 1)
    with fakeb.agent_b("slow") as fake:
        out, _ = run(lookup())
    assert out.code == "TIMEOUT" and len(fake.requests) == 2


def test_discover_is_never_retried(monkeypatch):
    monkeypatch.setitem(config.DISCOVERY_TIMEOUTS, "discover", 1)
    with fakeb.agent_b("slow") as fake:
        out, _ = run(lambda: discovery.discover("The Friend", None, "t"))
    assert out.code == "TIMEOUT" and len(fake.requests) == 1


def test_an_unfinished_task_is_never_trusted():
    """A task still SUBMITTED / WORKING when the answer arrives carries nothing usable."""
    from a2a.types import Task, TaskState, TaskStatus
    for state in (TaskState.TASK_STATE_SUBMITTED, TaskState.TASK_STATE_WORKING):
        with pytest.raises(discovery.DiscoveryUnavailable, match="TASK_"):
            discovery._validate(Task(id="t", context_id="c", status=TaskStatus(state=state)), "lookup_title", "r")


def test_an_unreachable_agent_b_is_unavailable(monkeypatch):
    import httpx
    with fakeb.agent_b("ok"):
        def refuse(headers, event_hooks):
            def handler(request):
                raise httpx.ConnectError("connection refused")
            return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=headers, event_hooks=event_hooks)
        monkeypatch.setattr(discovery, "http_client", refuse)
        out, _ = run(lookup())
    assert out.code == "UNREACHABLE"


def test_not_configured_is_unavailable():
    saved = config.DISCOVERY_AGENT_URL
    config.DISCOVERY_AGENT_URL = ""
    try:
        out, _ = run(lookup())
    finally:
        config.DISCOVERY_AGENT_URL = saved
    assert out.code == "NOT_CONFIGURED"


def test_no_client_secret_means_no_token(monkeypatch):
    monkeypatch.setattr(config, "DISCOVERY_CLIENT_SECRET", "")
    with pytest.raises(discovery.DiscoveryUnavailable, match="NO_SERVICE_TOKEN"):
        asyncio.run(discovery.fetch_service_token())


# ---------------------------------------------------------------- traces show a call to ANOTHER agent
def test_the_trace_names_the_a2a_operation():
    trace = []
    with fakeb.agent_b("ok"):
        run(lambda: discovery.lookup_title("The Friend", None, trace, "workflow:play"))
        run(lambda: discovery.lookup_title("The Friend", None, trace, "workflow:play"))
    assert [t["tool"] for t in trace] == ["a2a:lookup_title", "a2a:lookup_title"]
    assert trace[0]["agent"] == "workflow:play" and json.loads(trace[0]["result"])["matches"][0]["ids"] == {"netflix": FRIEND}


# ---------------------------------------------------------------- the contract copy has not drifted
def test_the_vendored_schema_matches_agent_bs():
    """Agent A keeps a copy of Agent B's schemas/discovery-1.schema.json. Compared as JSON (Windows git may
    change line endings). Skipped when Agent B's repository is not next to this one."""
    theirs = Path(__file__).resolve().parents[2] / "streaming-discovery-agent" / "schemas" / "discovery-1.schema.json"
    if not theirs.exists():
        pytest.skip(f"Agent B's repository not found at {theirs.parent.parent}")
    assert json.loads(discovery.SCHEMA_FILE.read_text(encoding="utf-8")) == json.loads(theirs.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- Phase 7: the time limits nest across both agents
def test_agent_bs_budgets_end_before_our_deadlines():
    """Agent B answers DEADLINE itself when an operation uses up its budget (its config/budgets.json). That
    only helps if its budget ends BEFORE we stop waiting: then the person hears a clean "try again later"
    from a result, and our one lookup retry is not spent on a request Agent B is still working on.
    Read from Agent B's repository, as files (no code imported). Skipped when it is not next to this one."""
    b_repo = Path(__file__).resolve().parents[2] / "streaming-discovery-agent"
    if not (b_repo / "config" / "budgets.json").exists():
        pytest.skip(f"Agent B's budgets not found in {b_repo}")
    theirs = json.loads((b_repo / "config" / "budgets.json").read_text(encoding="utf-8"))["operations"]
    tools = json.loads((b_repo / "config" / "mcp_tools.json").read_text(encoding="utf-8"))["tools"]
    assert set(theirs) == set(config.DISCOVERY_TIMEOUTS), (theirs, config.DISCOVERY_TIMEOUTS)
    for op, ours in config.DISCOVERY_TIMEOUTS.items():
        assert theirs[op] < ours, f"{op}: Agent B's budget {theirs[op]}s is not below our deadline {ours}s"
    longest_tool = max(t["timeout_s"] for t in tools.values())
    assert longest_tool < min(config.DISCOVERY_TIMEOUTS.values()), "a single tool call could outlast our deadline"


# ---------------------------------------------------------------- Phase 7c: the trace goes with the request
def test_the_current_trace_goes_to_agent_b_in_the_traceparent_header():
    from opentelemetry import context, trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
    ours = SpanContext(trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736, span_id=0x00F067AA0BA902B7,
                       is_remote=False, trace_flags=TraceFlags(TraceFlags.SAMPLED))
    token = context.attach(trace.set_span_in_context(NonRecordingSpan(ours)))
    try:
        with fakeb.agent_b("ok") as fake:
            out, _ = run(lookup())
    finally:
        context.detach(token)
    assert isinstance(out, list), out
    sent = [t for t in fake.traceparents if t]
    assert sent and all(t.startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-") for t in sent), fake.traceparents


# ---------------------------------------------------------------- Phase 7d: one JSON line per call
def test_each_call_to_agent_b_is_one_json_line(tmp_path):
    log = tmp_path / "discovery.jsonl"
    saved = config.DISCOVERY_LOG
    config.DISCOVERY_LOG = str(log)
    try:
        with fakeb.agent_b("ok"):
            run(lookup())
        with fakeb.agent_b("rate_limited"):
            run(lookup())
        with fakeb.agent_b("expired_once"):
            run(lookup())
    finally:
        config.DISCOVERY_LOG = saved
    ok, limited, refreshed = [json.loads(l) for l in log.read_text().splitlines()]
    assert ok["operation"] == "lookup_title" and ok["outcome"] == "ok" and ok["who"] == "test"
    assert ok["attempts"] == 1 and ok["token_refreshed"] is False and ok["duration_ms"] >= 0
    assert ok["request_id"].startswith("a-") and ok["ts"].endswith("Z")
    assert limited["outcome"] == "rate_limited" and limited["code"] == "RATE_LIMITED"
    assert refreshed["outcome"] == "ok" and refreshed["attempts"] == 2 and refreshed["token_refreshed"] is True
    assert "Friend" not in log.read_text()                       # never a title or a question


def test_the_report_reads_the_lines(tmp_path):
    from tools import latency_report as lr
    rows = [{"ts": f"2026-12-02T10:00:0{i}Z", "operation": "lookup_title", "outcome": "ok", "duration_ms": d,
             "attempts": 1 if i else 2, "token_refreshed": False} for i, d in enumerate([100, 200, 300, 4000])]
    rows.append({"ts": "2026-12-02T10:00:09Z", "operation": "discover", "outcome": "unavailable", "code": "TIMEOUT",
                 "duration_ms": 45000, "attempts": 1})
    path = tmp_path / "d.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    text = lr.report(lr.read(path, None))
    assert "lookup_title" in text and "4.0s" in text and "discover unavailable TIMEOUT: 1" in text
    assert lr.read(path, "2026-12-02T10:00:05") == rows[-1:]



# ---------------------------------------------------------------- Phase 8a: the token issuer may be Entra ID
ENTRA = "https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0"


def issuer_transport(issuer, seen, token_endpoint=None, names=None):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": names or issuer,
                                             "token_endpoint": token_endpoint or f"{issuer}/oauth2/v2.0/token"})
        return httpx.Response(200, json={"access_token": "t", "expires_in": 3599, "token_type": "Bearer"})
    return httpx.MockTransport(handle)


def use_issuer(monkeypatch, issuer, scope, transport):
    monkeypatch.setattr(config, "DISCOVERY_TOKEN_ISSUER", issuer)
    monkeypatch.setattr(config, "DISCOVERY_TOKEN_SCOPE", scope)
    monkeypatch.setattr(config, "DISCOVERY_CLIENT_SECRET", "s3cret")
    monkeypatch.setattr(discovery, "token_http", lambda: httpx.AsyncClient(transport=transport))
    discovery.reset()


def test_an_entra_token_asks_for_the_scope_at_the_discovered_endpoint(monkeypatch):
    seen = []
    use_issuer(monkeypatch, ENTRA, "api://discovery-agent/.default", issuer_transport(ENTRA, seen))
    token, expires = asyncio.run(discovery.fetch_service_token())
    asyncio.run(discovery.fetch_service_token())
    assert token == "t" and expires > time.time() + 3000
    paths = [r.url.path for r in seen]
    assert paths.count("/11111111-2222-3333-4444-555555555555/v2.0/.well-known/openid-configuration") == 1   # cached
    post = [r for r in seen if r.method == "POST"][0]
    form = dict(x.split("=", 1) for x in post.content.decode().split("&"))
    assert form["scope"] == "api%3A%2F%2Fdiscovery-agent%2F.default" and form["grant_type"] == "client_credentials"
    discovery.reset()


def test_keycloak_needs_no_scope(monkeypatch):
    seen, kc = [], "http://localhost:8080/realms/household"
    use_issuer(monkeypatch, kc, "", issuer_transport(kc, seen, token_endpoint=f"{kc}/protocol/openid-connect/token"))
    asyncio.run(discovery.fetch_service_token())
    post = [r for r in seen if r.method == "POST"][0]
    assert str(post.url) == f"{kc}/protocol/openid-connect/token" and b"scope" not in post.content
    discovery.reset()


def test_a_discovery_document_that_does_not_match_gives_no_token(monkeypatch):
    for kwargs in ({"names": "https://evil.example/v2.0"}, {"token_endpoint": "http://login.microsoftonline.com/t"}):
        use_issuer(monkeypatch, ENTRA, "x", issuer_transport(ENTRA, [], **kwargs))
        with pytest.raises(discovery.DiscoveryUnavailable, match="does not match"):
            asyncio.run(discovery.fetch_service_token())
    discovery.reset()


# ---------------------------------------------------------------- Phase 8f: wake an Agent B that scaled to zero
def test_a_quiet_agent_b_is_woken_first_then_not_again(monkeypatch):
    probes = []

    async def counted(url, timeout):
        probes.append((url, timeout))
    monkeypatch.setattr(discovery, "probe", counted)
    monkeypatch.setattr(config, "DISCOVERY_LOG", "")
    with fakeb.agent_b("ok"):
        run(lambda: discovery.lookup_title("The Friend", None, None, "test"))     # first call: never heard of B
        run(lambda: discovery.lookup_title("The Friend", None, None, "test"))     # it just answered: no wake
        assert len(probes) == 1 and probes[0][1] == config.DISCOVERY_WAKE_TIMEOUT
        discovery._last_answer["at"] -= config.DISCOVERY_WAKE_AFTER + 1           # quiet for longer than that
        run(lambda: discovery.lookup_title("The Friend", None, None, "test"))
        assert len(probes) == 2


def test_a_failed_wake_does_not_stop_the_call_and_the_log_shows_the_wake(monkeypatch, tmp_path):
    async def refused(url, timeout):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(discovery, "probe", refused)
    log = tmp_path / "discovery.jsonl"
    monkeypatch.setattr(config, "DISCOVERY_LOG", str(log))
    with fakeb.agent_b("ok"):
        out = run(lambda: discovery.lookup_title("The Friend", None, None, "test"))
    assert out                                                   # the real call still ran and worked
    line = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert "wake_ms" in line and line["outcome"] == "ok"


def test_wake_can_be_switched_off(monkeypatch):
    probes = []

    async def counted(url, timeout):
        probes.append(url)
    monkeypatch.setattr(discovery, "probe", counted)
    monkeypatch.setattr(config, "DISCOVERY_WAKE_AFTER", 0)
    with fakeb.agent_b("ok"):
        run(lambda: discovery.lookup_title("The Friend", None, None, "test"))
    assert probes == []


def test_an_agent_b_on_this_pc_is_never_woken(monkeypatch):
    probes = []

    async def counted(url, timeout):
        probes.append(url)
    monkeypatch.setattr(discovery, "probe", counted)
    for url in ("http://127.0.0.1:8010", "http://localhost:8010"):
        monkeypatch.setattr(config, "DISCOVERY_AGENT_URL", url)
        discovery.reset()
        asyncio.run(discovery.wake({}))
    assert probes == []
    discovery.reset()


def test_the_call_to_agent_b_is_an_outgoing_http_call_in_the_trace(monkeypatch):
    # Phase 8e: Application Insights draws CLIENT spans with peer attributes as dependencies on discovery-agent.
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import SpanKind
    from common import tracing as t
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    monkeypatch.setattr(t, "tracer", provider.get_tracer("test"))
    with fakeb.agent_b("ok"):
        run(lambda: discovery.lookup_title("The Friend", None, None, "test"))
    call = [s for s in memory.get_finished_spans() if s.name == "a2a discovery lookup_title"][0]
    assert call.kind == SpanKind.CLIENT
    assert call.attributes["peer.service"] == "discovery-agent" and call.attributes["http.request.method"] == "POST"
    assert call.attributes["server.address"] == "agent-b.test"


def test_a_pre_warm_and_the_call_share_one_wake(monkeypatch):
    """Phase 10: Alexa opening the skill starts the wake; the lookup a few seconds later waits for THAT wake."""
    probes = []

    async def slow(url, timeout):
        probes.append(url)
        await asyncio.sleep(0.2)
    monkeypatch.setattr(discovery, "probe", slow)
    monkeypatch.setattr(config, "DISCOVERY_LOG", "")
    with fakeb.agent_b("ok"):
        async def both():
            assert discovery.start_wake() is not None              # the skill opened
            await asyncio.sleep(0.05)
            return await discovery.lookup_title("The Friend", None, None, "test")   # the title, a moment later
        run(lambda: both())
    assert len(probes) == 1
    discovery.reset()
