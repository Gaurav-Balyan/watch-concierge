"""
Helpers for the MCP-over-HTTP tests (test_device_http, test_taste_http): start a real server with --http,
knock on its door with a raw MCP 'initialize', and read WHY it refused from its own log.
(They lived in test_catalog_http.py until Phase 6 removed catalog-mcp from Agent A.)
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from test_auth import keycloak_token


@contextmanager
def http_server(module: str, port: int, log_path: Path, extra_env: dict | None = None):
    """Start `python -m <module> --http` on 127.0.0.1:<port>, wait until it listens, stop it after."""
    keycloak_token("gaurav", "openid")   # skips everything if Keycloak is down
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError(f"Port {port} is already in use. Stop the other {module} --http first.")
    log_path.parent.mkdir(exist_ok=True)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra_env or {})
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", module, "--http"],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):                      # wait up to ~10 s for the port to open
            if proc.poll() is not None:
                raise RuntimeError(f"{module} --http exited early; see {log_path}")
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"{module} --http did not start; see {log_path}")
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()


def post_initialize(token: str | None, url: str):
    """A raw MCP 'initialize' request. Returns (status, www-authenticate header)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "test", "version": "0"}}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=10) as r:
            return r.status, r.headers.get("WWW-Authenticate", "")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("WWW-Authenticate", "")


def last_auth_log_line(log_path: Path) -> str:
    time.sleep(0.2)
    lines = [l for l in log_path.read_text(encoding="utf-8").splitlines() if l.startswith("[auth]")]
    return lines[-1] if lines else ""
