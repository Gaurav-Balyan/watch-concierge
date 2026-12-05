"""
Phase 8g smoke test: Agent A's REAL discovery client against the Agent B in DISCOVERY_AGENT_URL (Azure or local),
with Agent A's real service token (Keycloak or Entra ID, per .env). Calls each operation once, times it, and
prints only titles, services, counts and codes: never a token or a secret.

    python -m tools.discovery_smoke                 # the four operations
    python -m tools.discovery_smoke --cold          # first: how long Agent B takes from zero (if it scaled to zero)

The first call also fetches a token and the Agent Card, so it is the slowest; the others show the steady state.
"""
import asyncio
import sys
import time

from common import config
from common import tracing
from concierge import discovery

WHO = "tools:smoke"


async def timed(name, coro):
    start = time.monotonic()
    try:
        result = await coro
        status = "ok"
    except (discovery.DiscoveryUnavailable, discovery.DiscoveryFailed) as e:
        result, status = None, f"FAILED {type(e).__name__}: {e}"
    print(f"{name:<16} {time.monotonic() - start:6.1f} s  {status}")
    return result


async def main(cold: bool) -> int:
    config.DISCOVERY_LOG = ""                    # smoke traffic stays out of logs/discovery.jsonl
    print(f"Agent B: {config.DISCOVERY_AGENT_URL or '(DISCOVERY_AGENT_URL not set)'}")
    print(f"tokens:  {config.DISCOVERY_TOKEN_ISSUER}  scope {config.DISCOVERY_TOKEN_SCOPE or '(none)'}  "
          f"client {config.DISCOVERY_CLIENT_ID}\n")
    if cold:
        import httpx
        start = time.monotonic()
        async with httpx.AsyncClient(timeout=120) as h:
            r = await h.get(f"{config.DISCOVERY_AGENT_URL}/healthz")
        print(f"{'cold /healthz':<16} {time.monotonic() - start:6.1f} s  HTTP {r.status_code}")
    failures = 0
    m = await timed("lookup_title", discovery.lookup_title("The Friend", "2025", None, WHO))
    if m is not None:
        print("    " + "; ".join(f"{x['title']} ({x.get('year')}) {sorted(x['ids'])}" for x in m))
    failures += m is None
    items = await timed("lookup_titles", discovery.lookup_titles(
        [{"title": "Inception"}, {"title": "Dune"}, {"title": "zzzxqq"}], None, WHO))
    if items is not None:
        print("    " + "; ".join(f"{i['title']}: {i['status']}" for i in items))
    failures += items is None
    v = await timed("search_youtube", discovery.search_youtube("tum hi ho arijit singh", None, WHO))
    if v is not None:
        print("    " + "; ".join(f"{x['title'][:40]} ({x.get('channel')})" for x in v))
    failures += v is None
    d = await timed("discover", discovery.discover("Is Game Changer from 2025 on Prime?", None, WHO))
    if d is not None:
        print(f"    matches {len(d.data.get('matches') or [])}, answer: {(d.answer or '')[:120]}")
    failures += d is None
    print("\nRESULT: all four worked" if not failures else f"\nRESULT: {failures} of 4 failed")
    return 1 if failures else 0


def run() -> int:
    """Traces follow TRACING (.env): e.g. azure, so the smoke test shows up in Application Insights (Phase 8e)."""
    tracing.setup("watch-concierge")
    try:
        with tracing.span("smoke test"):
            return asyncio.run(main("--cold" in sys.argv))
    finally:
        tracing.finish()


if __name__ == "__main__":
    sys.exit(run())
