"""Phase 10: Alexa commands through the Web PubSub hub (concierge/voice_hub.py) into the Telegram conversation."""
import asyncio
import contextlib
import io
import json
import time
import sys
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from concierge import voice_hub  # noqa: E402
from test_telegram import ME, FakeTelegram, make_bot  # noqa: E402

KEY = "a-test-access-key-that-is-long-enough-0123456789"
CONN = f"Endpoint=https://wps-test.webpubsub.azure.com;AccessKey={KEY};Version=1.0;"


def command(cid="c-1", text="play The Friend 2025", ts=1000.0):
    return json.dumps({"id": cid, "text": text, "source": "alexa", "ts": ts})


def test_the_client_address_carries_a_token_for_this_hub_and_user():
    url = voice_hub.client_url(CONN, "concierge", "agent-a", ttl_s=600, now=1000)
    assert url.startswith("wss://wps-test.webpubsub.azure.com/client/hubs/concierge?access_token=")
    claims = jwt.decode(url.split("access_token=")[1], KEY, algorithms=["HS256"],
                        audience="https://wps-test.webpubsub.azure.com/client/hubs/concierge",
                        options={"verify_exp": False})
    assert claims["sub"] == "agent-a" and claims["exp"] == 1600


def test_a_bad_connection_string_is_refused():
    for bad in ("", "Endpoint=http://x;AccessKey=k", "Endpoint=https://x"):
        with pytest.raises(ValueError):
            voice_hub.parse_connection_string(bad)


def test_commands_are_checked_fresh_and_run_once():
    c = voice_hub.Commands(clock=lambda: 1000.0)
    with contextlib.redirect_stdout(io.StringIO()):
        assert c.accept(command()) == ("c-1", "play The Friend 2025")
        assert c.accept(command()) is None                                   # the same id again: once only
        assert c.accept(command("c-2", "  play   tum hi ho  ")) == ("c-2", "play tum hi ho")
        assert c.accept(command("c-3", ts=1000 - voice_hub.MAX_AGE_S - 1)) is None      # stale
        assert c.accept(command("c-4", text="x" * (voice_hub.MAX_TEXT + 1))) is None    # too long
        assert c.accept(command("c-5", text="   ")) is None                              # empty
        assert c.accept(command("bad id with spaces")) is None
        assert c.accept("not json") is None
        assert c.accept(json.dumps({"id": "c-6", "text": 5, "ts": 1000})) is None        # text not a string


class FakeSocket:
    def __init__(self, messages, then=None):
        self.messages, self.then = list(messages), then

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.messages:
            return self.messages.pop(0)
        raise self.then or StopAsyncIteration


def test_listen_runs_each_command_and_reconnects_after_a_drop(monkeypatch):
    now = __import__("time").time()
    sockets = [FakeSocket([command("a", "play one", now)], then=ConnectionError("dropped")),
               FakeSocket([command("a", "play one", now), command("b", "play two", now)])]
    got, stop = [], asyncio.Event()

    def connect(url, **kw):
        assert url.startswith("wss://wps-test.webpubsub.azure.com/client/hubs/concierge?access_token=")
        if not sockets:
            stop.set()
            raise ConnectionError("no more")
        return sockets.pop(0)

    async def on_command(text):
        got.append(text)

    async def no_wait(s):
        return None
    monkeypatch.setattr(voice_hub.asyncio, "sleep", no_wait)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        asyncio.run(voice_hub.listen(CONN, "concierge", "agent-a", on_command, connect=connect, stop=stop))
    assert got == ["play one", "play two"]                    # "a" redelivered after the reconnect: run once
    assert "reconnecting" in out.getvalue()


def test_an_alexa_command_is_answered_in_the_owners_telegram_chat():
    fake = FakeTelegram()
    bot = make_bot(fake)
    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(bot.from_alexa("play The Friend 2025"))
    assert fake.sent() == ["🔊 Alexa: play The Friend 2025", "answer to 'play The Friend 2025'"]
    sends = [b for m, b in fake.calls if m == "sendMessage"]
    assert all(b["chat_id"] == str(ME) for b in sends)
    assert bot.threads == {str(ME): "thread-A"}               # the same conversation as the owner's Telegram chat


# ---------------------------------------------------------------- the sender (the Alexa skill's alexa/lambda/hub.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "alexa" / "lambda"))
import hub  # noqa: E402


def test_the_senders_token_is_a_valid_hs256_jwt_for_the_request_url():
    aud = "https://wps-test.webpubsub.azure.com/api/hubs/concierge/users/agent-a/:send"
    claims = jwt.decode(hub.token(KEY, aud, ttl_s=300), KEY, algorithms=["HS256"], audience=aud)
    assert claims["exp"] - claims["iat"] == 300


def test_send_posts_a_command_the_listener_accepts(monkeypatch):
    seen = {}

    class Answer:
        status = 202

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen.update(url=req.full_url, method=req.get_method(), auth=req.headers["Authorization"], body=req.data)
        return Answer()
    monkeypatch.setattr(hub.urllib.request, "urlopen", fake_urlopen)
    assert hub.send(CONN, "play The Friend 2025", cid="c-9") == 202
    assert seen["method"] == "POST"
    assert seen["url"] == ("https://wps-test.webpubsub.azure.com/api/hubs/concierge/users/agent-a/:send"
                           "?api-version=2024-01-01")
    jwt.decode(seen["auth"].split(" ", 1)[1], KEY, algorithms=["HS256"],
               audience="https://wps-test.webpubsub.azure.com/api/hubs/concierge/users/agent-a/:send")
    c = voice_hub.Commands()                                   # what Agent A does with it
    with contextlib.redirect_stdout(io.StringIO()):
        assert c.accept(seen["body"]) == ("c-9", "play The Friend 2025")


def test_connected_is_true_only_for_200(monkeypatch):
    import urllib.error
    for status, expected in ((200, True), (404, False)):
        def fake_urlopen(req, timeout, status=status):
            if status != 200:
                raise urllib.error.HTTPError(req.full_url, status, "x", {}, None)

            class A:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False
            a = A()
            a.status = 200
            return a
        monkeypatch.setattr(hub.urllib.request, "urlopen", fake_urlopen)
        assert hub.connected(CONN) is expected


def test_the_skill_opening_warms_up_without_a_telegram_message(monkeypatch):
    from concierge import prewarm
    called = []
    monkeypatch.setattr(prewarm, "warm", lambda: called.append(1) or {"tv": True, "agent_b": True})
    fake = FakeTelegram()
    bot = make_bot(fake)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        asyncio.run(bot.from_alexa(prewarm.WARM))
    assert called == [1] and fake.sent() == [] and "warming up" in out.getvalue()


def test_tv_wake_is_never_sent_in_dry_run(monkeypatch):
    from common import config
    from concierge import prewarm
    monkeypatch.setattr(config, "DEVICE_DRY_RUN", True)
    assert prewarm.tv_wake() is False
    monkeypatch.setattr(config, "DEVICE_DRY_RUN", False)
    monkeypatch.delenv("TV_MAC", raising=False)
    assert prewarm.tv_wake() is False



# ---------------------------------------------------------------- quick commands: the answer goes back to Alexa
def test_reply_to_is_kept_only_for_the_skills_own_reply_users():
    c = voice_hub.Commands(clock=lambda: 1000)
    ok = json.dumps({"id": "r-1", "text": "louder", "ts": 1000, "reply_to": "alexa-0123456789abcdef"})
    assert c.accept_full(ok) == ("r-1", "louder", "alexa-0123456789abcdef")
    for bad in ("agent-a", "alexa-XYZ", "alexa-", 5):
        msg = json.dumps({"id": f"r-{bad}", "text": "louder", "ts": 1000, "reply_to": bad})
        assert c.accept_full(msg)[2] is None, bad


def test_the_answer_is_sent_back_when_a_reply_is_asked(monkeypatch):
    sent = []

    async def fake_reply(conn, hub, user, payload, post=None):
        sent.append((user, payload))
        return 202
    monkeypatch.setattr(voice_hub, "reply", fake_reply)
    msgs = [json.dumps({"id": "q-1", "text": "louder", "ts": time.time(), "reply_to": "alexa-00000000aaaa"}),
            json.dumps({"id": "q-2", "text": "play x", "ts": time.time()})]
    stop = asyncio.Event()

    class Ws:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def __aiter__(self): return self
        async def __anext__(self):
            if msgs:
                return msgs.pop(0)
            stop.set()
            raise StopAsyncIteration

    async def on_command(text):
        return f"answer to {text}"
    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(voice_hub.listen(CONN, "concierge", "agent-a", on_command, connect=lambda *a, **k: Ws(), stop=stop))
    assert sent == [("alexa-00000000aaaa", {"id": "q-1", "text": "answer to louder"})]     # q-2 asked for no reply


def test_the_rest_reply_is_signed_for_its_url():
    seen = {}

    async def post(url, body, headers):
        seen.update(url=url, body=body, headers=headers)
        return 202
    assert asyncio.run(voice_hub.reply(CONN, "concierge", "alexa-00000000aaaa", {"id": "q", "text": "Muted."},
                                       post=post)) == 202
    assert seen["url"].endswith("/api/hubs/concierge/users/alexa-00000000aaaa/:send?api-version=2024-01-01")
    token = seen["headers"]["Authorization"].split()[1]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["aud"] == seen["url"].split("?")[0]
