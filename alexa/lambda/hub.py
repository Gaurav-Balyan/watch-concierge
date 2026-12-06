"""
Send a voice command to Agent A through the Azure Web PubSub hub (Phase 10). Standard library only, so the same file
runs in the Alexa-hosted skill (AWS Lambda, Python 3.8+) and on the PC (tools/voice_send.py).

    connected(conn)            -> True if Agent A (user "agent-a") has a WebSocket open to the hub right now
    send(conn, text, cid=None, reply_to=None) -> posts {"id","text","source":"alexa","ts"[,"reply_to"]} to Agent A
    client_url(conn, user)     -> a WebSocket address for a short-lived hub user (the skill waits there for an answer)

REST authentication (Web PubSub data plane): a JWT, HS256, signed with the hub's AccessKey, audience = the request
URL without its query. The key comes from the hub's connection string ("Endpoint=https://...;AccessKey=...").
"""
import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid

HUB = "concierge"
USER = "agent-a"
API_VERSION = "2024-01-01"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def token(key: str, audience: str, ttl_s: int = 300, now=None) -> str:
    now = int(now or time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"aud": audience, "iat": now, "exp": now + ttl_s}, separators=(",", ":")).encode())
    signature = hmac.new(key.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64(signature)}"


def parse(conn: str):
    parts = dict(p.split("=", 1) for p in conn.strip().strip(";").split(";") if "=" in p)
    endpoint, key = parts.get("Endpoint", "").rstrip("/"), parts.get("AccessKey", "")
    if not endpoint.startswith("https://") or not key:
        raise ValueError("the hub connection string needs Endpoint=https://... and AccessKey=...")
    return endpoint, key


def _request(conn: str, method: str, path: str, body=None, timeout: float = 4.0) -> int:
    endpoint, key = parse(conn)
    url = f"{endpoint}/api/hubs/{HUB}/{path}"
    req = urllib.request.Request(f"{url}?api-version={API_VERSION}", data=body, method=method, headers={
        "Authorization": f"Bearer {token(key, url)}", "Content-Type": "text/plain"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (https endpoint from config)
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def connected(conn: str) -> bool:
    """Web PubSub answers 200 if the user has a connection, 404 if not."""
    return _request(conn, "HEAD", f"users/{USER}") == 200


def client_url(conn: str, user: str, ttl_s: int = 60, now=None) -> str:
    """wss://<host>/client/hubs/concierge?access_token=<JWT aud=client url, sub=user>, signed with the key."""
    endpoint, key = parse(conn)
    aud = f"{endpoint}/client/hubs/{HUB}"
    now = int(now or time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"aud": aud, "sub": user, "iat": now, "exp": now + ttl_s}, separators=(",", ":")).encode())
    signature = hmac.new(key.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return "wss://" + aud.split("://", 1)[1] + f"?access_token={header}.{payload}.{_b64(signature)}"


def send(conn: str, text: str, cid=None, reply_to=None) -> int:
    msg = {"id": cid or f"alexa-{uuid.uuid4().hex[:16]}", "text": text, "source": "alexa", "ts": time.time()}
    if reply_to:
        msg["reply_to"] = reply_to
    return _request(conn, "POST", f"users/{USER}/:send", json.dumps(msg).encode("utf-8"))
