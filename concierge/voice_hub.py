"""
Phase 10: voice commands from Alexa reach Agent A at home through a FREE Azure Web PubSub hub (Free_F1).

    "Alexa, ask Watch Concierge to play The Friend"
      -> the Alexa skill (Alexa-hosted) POSTs {"id","text","source":"alexa","ts"} to the hub, addressed to user
         "agent-a" (REST API, a JWT signed with the hub's access key)
      -> the hub pushes it over the ONE WebSocket that Agent A keeps open (outbound only, like Telegram polling)
      -> the Telegram bot handles it as a message from the owner's chat (same conversation, same safety),
         and the answer appears there.

Nothing at home is exposed. Only holders of the hub's access key (this PC, the skill) can send to it. Commands are
also checked here: plain text up to 200 characters, a fresh timestamp (stale ones dropped), each id once.
The access key comes from VOICE_HUB_CONNECTION_STRING ("Endpoint=https://...;AccessKey=...;Version=1.0;").
"""
import asyncio
import json
import re
import time
from collections import deque

import jwt

MAX_TEXT = 200
MAX_AGE_S = 120                     # a command older than this (e.g. delivered after a reconnect) is not run
ID = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")


def parse_connection_string(conn: str) -> tuple[str, str]:
    """(endpoint, access key) from a Web PubSub connection string."""
    parts = dict(p.split("=", 1) for p in conn.strip().strip(";").split(";") if "=" in p)
    endpoint, key = parts.get("Endpoint", "").rstrip("/"), parts.get("AccessKey", "")
    if not endpoint.startswith("https://") or not key:
        raise ValueError("VOICE_HUB_CONNECTION_STRING needs Endpoint=https://... and AccessKey=...")
    return endpoint, key


def client_url(conn: str, hub: str, user: str, ttl_s: int = 3600, now: float | None = None) -> str:
    """The WebSocket address for Agent A, with a token for this hub and user (signed here: the key never leaves)."""
    endpoint, key = parse_connection_string(conn)
    aud = f"{endpoint}/client/hubs/{hub}"
    now = int(now or time.time())
    token = jwt.encode({"aud": aud, "sub": user, "iat": now, "exp": now + ttl_s}, key, algorithm="HS256")
    return "wss://" + aud.split("://", 1)[1] + f"?access_token={token}"


class Commands:
    """Turns raw hub messages into command texts: checked, fresh, each id once."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.seen: deque = deque(maxlen=200)

    def accept(self, raw) -> tuple[str, str] | None:
        """(id, text), or None (with the reason printed) for anything that is not a valid new command."""
        try:
            msg = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
            cid, text, ts = msg["id"], msg["text"], float(msg["ts"])
        except (ValueError, KeyError, TypeError, AttributeError):
            print("[voice] ignored a message that is not a command", flush=True)
            return None
        if not isinstance(cid, str) or not ID.match(cid) or not isinstance(text, str):
            print("[voice] ignored a command with a bad id or text", flush=True)
            return None
        text = " ".join(text.split())
        if not text or len(text) > MAX_TEXT:
            print("[voice] ignored an empty or too long command", flush=True)
            return None
        if abs(self.clock() - ts) > MAX_AGE_S:
            print(f"[voice] ignored a stale command ({self.clock() - ts:.0f} s old)", flush=True)
            return None
        if cid in self.seen:
            return None                                   # delivered twice: run once
        self.seen.append(cid)
        return cid, text


async def listen(conn: str, hub: str, user: str, on_command, connect=None, stop: asyncio.Event | None = None):
    """Keep one WebSocket to the hub open; call on_command(text) for each valid command. Reconnects with backoff."""
    if connect is None:
        import websockets
        connect = websockets.connect
    commands, failures = Commands(), 0
    while stop is None or not stop.is_set():
        try:
            async with connect(client_url(conn, hub, user), ping_interval=30, ping_timeout=30) as ws:
                if failures:
                    print("[voice] connected to the hub again", flush=True)
                else:
                    print(f"[voice] listening for Alexa commands (hub '{hub}', outbound WebSocket)", flush=True)
                failures = 0
                async for raw in ws:
                    accepted = commands.accept(raw)
                    if accepted:
                        await on_command(accepted[1])
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001   network blips, token expiry, hub restarts: reconnect
            failures += 1
            wait = min(60, 2 ** failures)
            print(f"[voice] hub connection lost ({type(e).__name__}); reconnecting in {wait}s", flush=True)
            await asyncio.sleep(wait)
