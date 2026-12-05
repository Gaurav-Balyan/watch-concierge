"""
Phase 6: Agent A's client for Agent B (the Streaming Discovery Agent) over A2A, contract discovery/1.

This module is the ONE place Agent A talks to Agent B, and the ONE place Agent B's ids enter Agent A's
trusted set of playable ids (engine.SEARCHED_IDS; provenance requirement A8).

    send(operation, params) ->
      1. identity  a client-credentials token for audience discovery-agent (ADR-005). Never a person's token.
                   Cached until 30 s before expiry; on HTTP 401 a new one is fetched ONCE.
      2. endpoint  only config.DISCOVERY_AGENT_URL; the Agent Card must point at the same URL (A1).
      3. request   {"contract": "discovery/1", "operation", "request_id", "params"} as one A2A data part.
      4. checks    all or nothing (A2-A6): task COMPLETED; exactly one `result` data artifact (+ `answer` text
                   for discover only); size limit; JSON Schema (the vendored copy of Agent B's schema:
                   services, id formats, result limits); contract / operation / request_id echo the request.
      5. convert   integral floats back to int (A2A data parts are protobuf Structs: 268 arrives as 268.0).
      6. record    every (service, id) in the validated data -> engine.SEARCHED_IDS. The `answer` text is
                   never parsed (A7).
    Errors: DiscoveryFailed  Agent B answered rate_limited / provider_error / invalid_input
            DiscoveryUnavailable  timeout, cannot connect, HTTP 401/403/429/503, task FAILED/REJECTED,
                                  an artifact that fails any check. Callers say "try again later",
                                  never "not found".

The helpers lookup_title / lookup_titles / search_youtube / discover add a trace entry named
"a2a:<operation>" and a span, so the trace shows a call to ANOTHER AGENT, not a local tool.
"""
import asyncio
import contextlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_artifact_text, get_data_parts, get_message_text, new_data_part
from a2a.types import Message, Role, SendMessageRequest, TaskState
from jsonschema import Draft202012Validator
from opentelemetry import propagate
from opentelemetry.trace import SpanKind

from common import config
from common.tracing import failed, set_attrs, span
from concierge import engine

CONTRACT = "discovery/1"
SCHEMA_FILE = Path(__file__).resolve().parent / "contracts" / "discovery-1.schema.json"
SCHEMA = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
RESULT = Draft202012Validator({"$ref": "#/$defs/result", "$defs": SCHEMA["$defs"]})
MAX_RESULT_BYTES = 256_000
MAX_ANSWER_CHARS = 2000
REQUEST_ID = re.compile(r"^[A-Za-z0-9#:._-]{1,100}$")
LOOKUP_OPERATIONS = {"lookup_title", "lookup_titles", "search_youtube"}      # read-only: one retry is safe


class DiscoveryUnavailable(Exception):
    """Agent B could not give a trusted answer. Say "discovery is unavailable right now", never "not found"."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message = code, message


class DiscoveryFailed(Exception):
    """Agent B answered, but the lookup did not succeed (rate_limited / provider_error / invalid_input)."""

    def __init__(self, outcome: str, code: str, message: str):
        super().__init__(f"{outcome} ({code}): {message}")
        self.outcome, self.code, self.message = outcome, code, message


@dataclass
class Discovered:
    operation: str
    request_id: str
    task_id: str
    data: dict
    answer: str | None = None


# ---------------------------------------------------------------- seams the tests replace
def http_client(headers: dict, event_hooks: dict) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=max(config.DISCOVERY_TIMEOUTS.values()) + 5, headers=headers,
                             event_hooks=event_hooks)


def token_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10)


_token_endpoints: dict = {}


async def token_endpoint(h: httpx.AsyncClient) -> str:
    """Phase 8a: the issuer's token endpoint, from its OpenID Connect discovery document (Keycloak or Entra ID).
    The document must name the configured issuer; the endpoint must be https (or http on this PC)."""
    issuer = config.DISCOVERY_TOKEN_ISSUER
    if issuer not in _token_endpoints:
        r = await h.get(f"{issuer}/.well-known/openid-configuration")
        if r.status_code != 200:
            raise DiscoveryUnavailable("NO_SERVICE_TOKEN", f"token issuer's discovery document: {r.status_code}")
        doc = r.json()
        url = str(doc.get("token_endpoint", ""))
        local = issuer.startswith(("http://localhost", "http://127.0.0.1"))
        if str(doc.get("issuer", "")).rstrip("/") != issuer or not (url.startswith("https://") or
                                                                     (local and url.startswith("http://"))):
            raise DiscoveryUnavailable("NO_SERVICE_TOKEN", "the token issuer's discovery document does not match")
        _token_endpoints[issuer] = url
    return _token_endpoints[issuer]


async def fetch_service_token() -> tuple[str, float]:
    """(access token, expires at). Client credentials for Agent A's service identity (ADR-005), from
    Keycloak (default) or Microsoft Entra ID (Phase 8: DISCOVERY_TOKEN_ISSUER + DISCOVERY_TOKEN_SCOPE)."""
    if not config.DISCOVERY_CLIENT_SECRET:
        raise DiscoveryUnavailable("NO_SERVICE_TOKEN", "DISCOVERY_CLIENT_SECRET is not set")
    form = {"grant_type": "client_credentials", "client_id": config.DISCOVERY_CLIENT_ID,
            "client_secret": config.DISCOVERY_CLIENT_SECRET}
    if config.DISCOVERY_TOKEN_SCOPE:
        form["scope"] = config.DISCOVERY_TOKEN_SCOPE
    try:
        async with token_http() as h:
            r = await h.post(await token_endpoint(h), data=form)
    except httpx.HTTPError as e:
        raise DiscoveryUnavailable("NO_SERVICE_TOKEN", f"token issuer unreachable ({type(e).__name__})") from None
    if r.status_code != 200:
        why = ""
        try:                                        # the issuer's error code (Entra: AADSTS7000215 = invalid secret)
            body = r.json()
            code = re.search(r"AADSTS\d+", str(body.get("error_description", "")))
            why = f": {body.get('error', '')}{' ' + code.group(0) if code else ''}"
        except ValueError:
            pass
        raise DiscoveryUnavailable("NO_SERVICE_TOKEN", f"token issuer refused ({r.status_code}{why})")
    body = r.json()
    return body["access_token"], time.time() + float(body.get("expires_in", 60))


token_source = fetch_service_token
_token: dict = {"value": None, "expires_at": 0.0}
LOCAL_URLS = ("http://127.0.0.1", "http://localhost")


def peer(method: str) -> dict:
    """Phase 8e: who we call, as OpenTelemetry's standard attributes, so a trace backend (Application Insights)
    shows the call as an HTTP dependency on discovery-agent and links it to Agent B's request."""
    url = httpx.URL(config.DISCOVERY_AGENT_URL) if config.DISCOVERY_AGENT_URL else None
    return {"peer.service": "discovery-agent", "http.request.method": method,
            "server.address": url.host if url else None, "server.port": url.port if url and url.port else None,
            "url.full": config.DISCOVERY_AGENT_URL or None}
_last_answer: dict = {"at": None}          # monotonic time Agent B last answered (Phase 8f: wake it when idle)


async def probe(url: str, timeout: float) -> None:
    """GET <Agent B>/healthz: public, no token. Any HTTP answer means it is up; a connection error is left to the
    real call to report (UNREACHABLE)."""
    async with http_client({}, {}) as h:
        await h.get(f"{url}/healthz", timeout=timeout)


def _needs_wake() -> bool:
    last, after, url = _last_answer["at"], config.DISCOVERY_WAKE_AFTER, config.DISCOVERY_AGENT_URL
    if not after or not url or url.startswith(LOCAL_URLS):
        return False                                 # on this PC Agent B never scales to zero
    return last is None or time.monotonic() - last >= after


_waking: dict = {"task": None}                       # Phase 10: ONE wake at a time, shared by a pre-warm and a call


async def _probe_once() -> str | None:
    """None if Agent B answered (it is awake now), else the error's name."""
    try:
        await probe(config.DISCOVERY_AGENT_URL, config.DISCOVERY_WAKE_TIMEOUT)
    except httpx.HTTPError as e:
        return type(e).__name__
    _last_answer["at"] = time.monotonic()
    return None


def start_wake():
    """Phase 10: begin waking a quiet Agent B NOW, without waiting (e.g. as soon as Alexa opens the skill), so the
    real call finds it up. Returns the shared task, or None if no wake is needed."""
    if not _needs_wake():
        return None
    task = _waking["task"]
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = _waking["task"] = asyncio.ensure_future(_probe_once())
    return task


async def wake(stats: dict) -> None:
    """Phase 8f: if Agent B has been quiet longer than DISCOVERY_WAKE_AFTER, it has probably scaled to zero in
    Azure: let it start (up to DISCOVERY_WAKE_TIMEOUT) BEFORE the call that has a deadline. If a pre-warm already
    started that wake, wait for the same one."""
    task = start_wake()
    if task is None:
        return
    start = time.monotonic()
    with span("a2a wake", {"a2a.url": config.DISCOVERY_AGENT_URL, **peer("GET")}, kind=SpanKind.CLIENT) as s:
        error = await asyncio.shield(task)
        if error:
            set_attrs(s, {"a2a.wake_error": error})
        stats["wake_ms"] = round((time.monotonic() - start) * 1000)
        set_attrs(s, {"a2a.wake_ms": stats["wake_ms"]})


_cards: dict = {}


def reset():
    """Forget the cached token and Agent Card (tests; or after Agent B was redeployed)."""
    _token.update(value=None, expires_at=0.0)
    _last_answer["at"] = None
    _waking["task"] = None
    _cards.clear()
    _token_endpoints.clear()


async def service_token(force: bool = False) -> str:
    if force or not _token["value"] or time.time() > _token["expires_at"] - 30:
        _token["value"], _token["expires_at"] = await token_source()
    return _token["value"]


# ---------------------------------------------------------------- one A2A round trip
def _request_id() -> str:
    rid = engine.REQUEST_ID.get()
    return rid if rid and REQUEST_ID.match(rid) else f"a-{uuid.uuid4().hex[:16]}"


async def _carry_trace(request: httpx.Request) -> None:
    """Phase 7c: put the current trace in the request (W3C traceparent/tracestate), so Agent B's spans join
    this trace. Only ids and flags: nothing about the person or the request."""
    propagate.inject(request.headers)


async def _send_once(url: str, token: str, payload: dict, hook):
    async with http_client({"Authorization": f"Bearer {token}"}, {"request": [_carry_trace], "response": [hook]}) as h:
        card = _cards.get(url)
        if card is None:
            card = await A2ACardResolver(httpx_client=h, base_url=url).get_agent_card()
            card_url = card.supported_interfaces[0].url.rstrip("/") if card.supported_interfaces else ""
            if card_url != url:
                raise DiscoveryUnavailable("CARD_URL_MISMATCH", f"the Agent Card points at {card_url!r}, not {url!r}")
            _cards[url] = card
        client = await create_client(agent=card, client_config=ClientConfig(streaming=False, httpx_client=h))
        task = None
        try:
            msg = Message(role=Role.ROLE_USER, message_id=uuid.uuid4().hex,
                          parts=[new_data_part(payload, media_type="application/json")])
            async for chunk in client.send_message(SendMessageRequest(message=msg)):
                if chunk.HasField("task"):
                    task = chunk.task
        finally:
            await client.close()
        return task


HTTP_CODES = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 429: "RATE_LIMITED", 503: "UNAVAILABLE"}


async def send(operation: str, params: dict, stats: dict | None = None) -> Discovered:
    """stats (Phase 7d): filled in with request_id, attempts and token_refreshed for the call's log line."""
    stats = {} if stats is None else stats
    url = config.DISCOVERY_AGENT_URL
    if not url:
        raise DiscoveryUnavailable("NOT_CONFIGURED", "DISCOVERY_AGENT_URL is not set")
    rid = _request_id()
    stats.update(request_id=rid, attempts=0, token_refreshed=False)
    payload = {"contract": CONTRACT, "operation": operation, "request_id": rid, "params": params}
    timeout = config.DISCOVERY_TIMEOUTS[operation]
    refreshed = retried = False
    while True:
        status: dict = {}

        async def hook(response, status=status):
            status.setdefault("codes", []).append(response.status_code)

        stats["attempts"] += 1
        stats["token_refreshed"] = refreshed
        try:
            # Our own deadline: the a2a client swallows cancellation and returns the unfinished task, so
            # asyncio.wait_for alone would hand back a WORKING task instead of raising a timeout.
            job = asyncio.ensure_future(_send_once(url, await service_token(force=refreshed), payload, hook))
            done, _ = await asyncio.wait({job}, timeout=timeout)
            if not done:
                job.cancel()
                with contextlib.suppress(BaseException):
                    await job
                raise asyncio.TimeoutError
            task = job.result()
            break
        except DiscoveryUnavailable:
            raise
        except asyncio.TimeoutError:
            error = DiscoveryUnavailable("TIMEOUT", f"no answer within {timeout}s")
        except Exception as e:  # noqa: BLE001   transport / HTTP errors from httpx or the a2a client
            code = next((c for c in reversed(status.get("codes", [])) if c >= 400), None)
            if code == 401 and not refreshed:
                refreshed = True               # the token may have expired early: one new token, one more try
                continue
            error = DiscoveryUnavailable(HTTP_CODES.get(code, "UNREACHABLE"),
                                         f"HTTP {code}" if code else type(engine.first_cause(e)).__name__)
        if operation in LOOKUP_OPERATIONS and not retried and error.code in ("TIMEOUT", "UNREACHABLE"):
            retried = True                     # read-only lookup: one more try is safe (contract section 7)
            continue
        raise error
    return _validate(task, operation, rid)


# ---------------------------------------------------------------- the checks (all or nothing)
def _ints(value):
    """Integral floats back to int, recursively (protobuf Struct numbers are floats)."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _ints(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_ints(v) for v in value]
    return value


SERVICE_ORDER = ("netflix", "prime")     # how options are listed; the wire (a protobuf Struct) keeps no key order


def _ordered_ids(data: dict) -> dict:
    """Each match's ids in SERVICE_ORDER, so "1) ... on Netflix; 2) ... on Prime Video" never depends on the wire."""
    matches = list(data.get("matches") or [])
    for item in data.get("items") or []:
        matches += item.get("matches") or []
    for m in matches:
        m["ids"] = {s: m["ids"][s] for s in sorted(m["ids"], key=SERVICE_ORDER.index)}
    return data


def ids_in(data: dict) -> set[tuple[str, str]]:
    """(service, id) pairs in a VALIDATED discovery/1 data object. Only id FIELDS, never titles or text."""
    found = set()
    matches = list(data.get("matches") or [])
    for item in data.get("items") or []:
        matches += item.get("matches") or []
    for m in matches:
        found |= {(s, i) for s, i in m["ids"].items()}
    for v in data.get("videos") or []:
        found.add(("youtube", v["video_id"]))
    return found


def _validate(task, operation: str, rid: str) -> Discovered:
    if task is None:
        raise DiscoveryUnavailable("NO_TASK", "Agent B answered without a task")
    state = TaskState.Name(task.status.state)
    if task.status.state != TaskState.TASK_STATE_COMPLETED:
        why = get_message_text(task.status.message) if task.status.HasField("message") else ""
        raise DiscoveryUnavailable(f"TASK_{state.removeprefix('TASK_STATE_')}", why[:200])
    names = [a.name for a in task.artifacts]
    allowed = {"result", "answer"} if operation == "discover" else {"result"}
    if names.count("result") != 1 or set(names) - allowed or len(names) != len(set(names)):
        raise DiscoveryUnavailable("BAD_ARTIFACTS", f"unexpected artifacts {names}")
    by_name = {a.name: a for a in task.artifacts}
    parts = get_data_parts(by_name["result"].parts)
    if len(parts) != 1 or not isinstance(parts[0], dict):
        raise DiscoveryUnavailable("BAD_ARTIFACTS", "the result must be exactly one JSON object")
    result = _ints(parts[0])
    if len(json.dumps(result)) > MAX_RESULT_BYTES:
        raise DiscoveryUnavailable("RESULT_TOO_LARGE", f"over {MAX_RESULT_BYTES} bytes")
    problems = sorted(RESULT.iter_errors(result), key=lambda e: list(e.absolute_path))
    if problems:
        where = ".".join(str(p) for p in problems[0].absolute_path) or "(top level)"
        raise DiscoveryUnavailable("INVALID_RESULT", f"{where}: {problems[0].message}"[:200])
    if (result["contract"], result["operation"], result["request_id"]) != (CONTRACT, operation, rid):
        raise DiscoveryUnavailable("WRONG_ECHO", "the result is not the answer to this request")
    if result["outcome"] != "ok":
        err = result["error"]
        raise DiscoveryFailed(result["outcome"], err["code"], err["message"])
    data = _ordered_ids(result["data"])      # the schema already allows only these services
    seen = engine.SEARCHED_IDS.get()
    if seen is not None:
        seen.update(ids_in(data))          # the ONLY place Agent B ids become playable in Agent A
    answer = None
    if "answer" in by_name:
        answer = " ".join(get_artifact_text(by_name["answer"]).split())[:MAX_ANSWER_CHARS] or None
    return Discovered(operation, rid, task.id, data, answer)


# ---------------------------------------------------------------- Phase 7d: one JSON line per call
def log_call(stats: dict, started: float, operation: str, who: str, outcome: str, code: str | None,
             trace_id: str | None) -> dict:
    """Append one line to config.DISCOVERY_LOG (JSON Lines): ids, codes, counts and times only, never
    titles, questions or tokens. tools/latency_report.py reads it. Empty DISCOVERY_LOG = no file."""
    entry = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z",
             "request_id": stats.get("request_id"), "trace_id": trace_id, "operation": operation, "who": who,
             "outcome": outcome, "code": code, "duration_ms": round((time.monotonic() - started) * 1000),
             "attempts": stats.get("attempts", 0), "token_refreshed": stats.get("token_refreshed", False),
             "wake_ms": stats.get("wake_ms")}
    entry = {k: v for k, v in entry.items() if v is not None}
    if config.DISCOVERY_LOG:
        path = Path(config.DISCOVERY_LOG)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


# ---------------------------------------------------------------- traced helpers for the seams
async def call(operation: str, params: dict, trace: list | None, who: str) -> Discovered:
    stats, started = {}, time.monotonic()
    with span(f"a2a discovery {operation}", {**peer("POST"), "a2a.operation": operation, "gen_ai.agent.name": who,
                                             "a2a.url": config.DISCOVERY_AGENT_URL}, kind=SpanKind.CLIENT) as s:
        ctx = s.get_span_context()
        trace_id = f"{ctx.trace_id:032x}" if ctx.is_valid else None
        try:
            await wake(stats)
            found = await send(operation, params, stats)
        except (DiscoveryUnavailable, DiscoveryFailed) as e:
            if isinstance(e, DiscoveryFailed):
                _last_answer["at"] = time.monotonic()        # it answered (with an error): it is awake
            log_call(stats, started, operation, who, getattr(e, "outcome", "unavailable"), e.code, trace_id)
            failed(s, str(e))
            if trace is not None:
                trace.append({"tool": f"a2a:{operation}", "args": params, "result": str(e), "is_error": True,
                              "executed": True, "agent": who})
            raise
        _last_answer["at"] = time.monotonic()
        set_attrs(s, {"a2a.task_id": found.task_id, "a2a.request_id": found.request_id,
                      "a2a.attempts": stats.get("attempts")})
        log_call(stats, started, operation, who, "ok", None, trace_id)
    if trace is not None:
        trace.append({"tool": f"a2a:{operation}", "args": params, "result": json.dumps(found.data, ensure_ascii=False),
                      "is_error": False, "executed": True, "agent": who})
    return found


async def lookup_title(title: str, year: str | None, trace: list | None, who: str) -> list[dict]:
    params = {"title": title, **({"year": str(year)} if year else {})}
    return (await call("lookup_title", params, trace, who)).data["matches"]


async def lookup_titles(titles: list[dict], trace: list | None, who: str) -> list[dict]:
    return (await call("lookup_titles", {"titles": titles}, trace, who)).data["items"]


async def search_youtube(query: str, trace: list | None, who: str, limit: int = 3) -> list[dict]:
    return (await call("search_youtube", {"query": query, "limit": limit}, trace, who)).data["videos"]


async def discover(question: str, trace: list | None, who: str) -> Discovered:
    return await call("discover", {"question": question}, trace, who)
