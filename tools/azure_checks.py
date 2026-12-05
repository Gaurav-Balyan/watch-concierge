"""
Phase 8g: checks against the DEPLOYED Agent B (DISCOVERY_AGENT_URL in .env), from home. Prints PASS/FAIL per check
and never prints a token or a secret.

    python -m tools.azure_checks              # refusals + Agent Card
    python -m tools.azure_checks --drill      # also the 7g recovery drill against the deployed Agent B

Refusals (each must be refused BEFORE any work):
    no token                         -> 401 NO_TOKEN
    a garbage token                  -> 401
    a REAL token from another issuer -> 401   (Agent A's Keycloak service token: valid, but not Entra's)
    a REAL Entra token, wrong audience (Microsoft Graph's) -> 401
The drill: Agent A killed after Agent B answered, then resumed: Agent B is asked again, the (fake) TV launches ONCE.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

from common import config
from concierge import discovery

ROOT = Path(__file__).resolve().parent.parent
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail else ""))


def a2a_post(url: str, token: str | None) -> httpx.Response:
    body = {"jsonrpc": "2.0", "id": "check", "method": "SendMessage", "params": {"message": {
        "messageId": "check-1", "role": "ROLE_USER", "parts": [{"text": "hello"}]}}}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.post(url + "/", json=body, headers=headers, timeout=90)


def keycloak_service_token() -> str | None:
    """A REAL token for Agent A's Keycloak identity (another issuer than the deployed Agent B trusts)."""
    try:
        r = httpx.post(f"{config.OIDC_ISSUER}/protocol/openid-connect/token", timeout=10, data={
            "grant_type": "client_credentials", "client_id": "concierge-agent",
            "client_secret": "concierge-agent-dev-secret"})
        return r.json().get("access_token") if r.status_code == 200 else None
    except httpx.HTTPError:
        return None


def entra_token(scope: str) -> str | None:
    async def go():
        async with discovery.token_http() as h:
            r = await h.post(await discovery.token_endpoint(h), data={
                "grant_type": "client_credentials", "client_id": config.DISCOVERY_CLIENT_ID,
                "client_secret": config.DISCOVERY_CLIENT_SECRET, "scope": scope})
        return r.json().get("access_token") if r.status_code == 200 else None
    return asyncio.run(go())


def refusals(url: str) -> None:
    card = httpx.get(f"{url}/.well-known/agent-card.json", timeout=90)
    card_url = (card.json().get("supportedInterfaces") or [{}])[0].get("url") or card.json().get("url")
    check("Agent Card is public and names this https address", card.status_code == 200 and str(card_url).rstrip("/")
          == url, f"card url {card_url}")
    r = a2a_post(url, None)
    check("no token -> 401", r.status_code == 401, f"HTTP {r.status_code} {r.json().get('error')}")
    r = a2a_post(url, "not.a.token")
    check("garbage token -> 401", r.status_code == 401, f"HTTP {r.status_code} {r.json().get('error')}")
    kc = keycloak_service_token()
    if kc:
        r = a2a_post(url, kc)
        check("real token from ANOTHER issuer (Keycloak) -> 401", r.status_code == 401,
              f"HTTP {r.status_code} {r.json().get('error')}")
    else:
        print("SKIP  token from another issuer: Keycloak is not running")
    graph = entra_token("https://graph.microsoft.com/.default")
    if graph:
        r = a2a_post(url, graph)
        check("real Entra token for ANOTHER audience (Microsoft Graph) -> 401", r.status_code == 401,
              f"HTTP {r.status_code} {r.json().get('error')}")
    else:
        print("SKIP  Entra token for another audience: Entra gave none")


def drill(url: str) -> None:
    from_evals = ROOT / "evals"
    sys.path.insert(0, str(from_evals))
    from eval_servers import EVAL_STATE
    launches = EVAL_STATE / "launches.log"
    launches.unlink(missing_ok=True)
    state = tempfile.mkdtemp(prefix="wc_drill8g_")
    rid = f"drill8g-{os.getpid()}-{os.urandom(3).hex()}"
    env = {**os.environ, "TRACING": "", "DRILL_AGENT_B_URL": url}
    run = lambda *args, crash="": subprocess.run(  # noqa: E731
        [sys.executable, str(ROOT / "tests" / "drill_driver.py"), state, *args], cwd=ROOT,
        env={**env, "CHAOS_CRASH": crash}, capture_output=True, text=True, timeout=300)
    first = run("run", "play The Friend 2025", rid, crash="play:after_lookup")
    before = launches.read_text().split() if launches.exists() else []
    second = run("resume", "-", rid)
    after = launches.read_text().split() if launches.exists() else []
    shutil.rmtree(state, ignore_errors=True)
    check("drill: killed after Agent B answered (exit 70), nothing launched yet",
          first.returncode == 70 and before == [], f"exit {first.returncode}, launches {before}")
    answer = second.stdout.split("ANSWER: ")[-1].strip()
    check("drill: resumed, asked Agent B again, launched exactly ONCE", second.returncode == 0 and len(after) == 1,
          f"launches {after}; answer: {answer[:90]}")
    print(f"      request id {rid}: Agent B's log should show lookup_title twice for it:")
    print(f"      az containerapp logs show -n discovery-agent -g rg-streamwise --tail 80 | Select-String {rid}")


def main() -> int:
    url = config.DISCOVERY_AGENT_URL
    if not url.startswith("https://"):
        print(f"DISCOVERY_AGENT_URL is {url!r}: point it at the deployed Agent B first.")
        return 2
    print(f"Agent B: {url}\n")
    refusals(url)
    if "--drill" in sys.argv:
        drill(url)
    print(f"\n{sum(results)}/{len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
