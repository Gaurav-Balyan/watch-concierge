"""
Settings for the Household Watch Concierge.

Everything tunable lives here and can be overridden from .env, so the other
modules never read environment variables directly.
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent      # the project root: .env, .webos_key, .login.json, .state\
load_dotenv(BASE_DIR / ".env")


def require(name: str) -> str:
    """Read a required setting, with a clear message instead of a bare KeyError."""
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing setting {name}. Put it in .env (see .env.example) or set it in your shell.")
    return value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        return int(raw)
    except ValueError:
        sys.exit(f"Setting {name} must be a whole number, got {raw!r}.")


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


# ---------------------------------------------------------------- TV and APIs
# TV_IP / TV_MAC are read with require() at the moment they are needed (tv.py),
# so lookup-only commands still work without TV settings.
KEY_FILE = BASE_DIR / ".webos_key"   # pairing key so the TV doesn't ask every time

# ---------------------------------------------------------------- App IDs on this TV
# (from `python -m tools.cli apps`)
NETFLIX_APP = "netflix"
PRIME_APP = "amazon"
YOUTUBE_APP = "youtube.leanback.v4"

# ---------------------------------------------------------------- Delays (seconds)
# If a step fires too early, raise these first.
POST_WAKE_WAIT = _int("POST_WAKE_WAIT", 5)                  # settle time once the TV answers after wake

NETFLIX_PROFILE_WAIT = _int("NETFLIX_PROFILE_WAIT", 15)     # cold launch -> profile picker visible
NETFLIX_HOME_WAIT = _int("NETFLIX_HOME_WAIT", 8)            # profile chosen -> Netflix home
NETFLIX_TITLE_WAIT = _int("NETFLIX_TITLE_WAIT", 6)          # deep link sent -> title page

PRIME_PICKER_WAIT = _int("PRIME_PICKER_WAIT", 15)           # cold launch -> profile picker visible
# A single ENTER 6s after the link did NOT pick the profile; ENTER typed by hand
# later did. 15 is the safer default; lower it once it works reliably.
PRIME_LINK_TO_KEY_WAIT = _int("PRIME_LINK_TO_KEY_WAIT", 15)
PRIME_TITLE_WAIT = _int("PRIME_TITLE_WAIT", 8)              # profile chosen -> title page

# Whether `watch`/play_title also presses Play on Prime's title page. Off by default:
# the focused button could be rent/buy on some titles. Play was verified to work on
# subscription titles, and the catalog only returns subscription titles, so turning it
# on is reasonable. It is a setting in code, never a parameter the model can choose.
PRIME_PRESS_PLAY = _bool("PRIME_PRESS_PLAY", False)

# Keys that pick the Prime profile. Verified: the first ENTER picks the profile.
# Used only when the person is unknown (stdio, or not in PRIME_PROFILES below).
PRIME_PROFILE_KEYS = _list("PRIME_PROFILE_KEYS", "ENTER")


# ---------------------------------------------------------------- Per-person profiles (Phase 2, Step 9)
def _profiles(name: str, default: str) -> dict[str, int]:
    """'gaurav:3,mishika:4' -> {'gaurav': 3, 'mishika': 4}. Positions count from 1, left to right."""
    out = {}
    for pair in _list(name, default):
        user, _, pos = pair.partition(":")
        if not pos.strip().isdigit() or int(pos) < 1:
            sys.exit(f"Setting {name}: expected user:position pairs like gaurav:3, got {pair!r}.")
        out[user.strip().lower()] = int(pos)
    return out


# Position of each person's profile on each app's picker (logged-in username -> position).
NETFLIX_PROFILES = _profiles("NETFLIX_PROFILES", "gaurav:3,mishika:4,shubhakshi:2")
PRIME_PROFILES = _profiles("PRIME_PROFILES", "gaurav:1,mishika:3,shubhakshi:4")
# How each app's picker is laid out. Verified on this TV (2026-10-20): BOTH Netflix and Prime stack
# profiles in a COLUMN (UP/DOWN move between them). On Netflix, LEFT/RIGHT reach the edit pencil,
# so never press them on a picker.
NETFLIX_PICKER_LAYOUT = os.environ.get("NETFLIX_PICKER_LAYOUT", "column")
PRIME_PICKER_LAYOUT = os.environ.get("PRIME_PICKER_LAYOUT", "column")
# The picker highlights the LAST USED profile, so we first move to the first profile
# (UP or LEFT this many times), then DOWN/RIGHT (position - 1) times, then ENTER.
PROFILE_RESET_PRESSES = _int("PROFILE_RESET_PRESSES", 5)
# Measured: after a real close, Netflix took 22 s to show the picker (15 s was too short).
NETFLIX_PICKER_WAIT = _int("NETFLIX_PICKER_WAIT", 25)

# ---------------------------------------------------------------- Device server safety
# While True, device_mcp.py never touches the TV: play_title only reports what it
# WOULD do. Safe by default. Set DEVICE_DRY_RUN=0 in .env for real runs (Step 5).
DEVICE_DRY_RUN = _bool("DEVICE_DRY_RUN", True)

# ---------------------------------------------------------------- Identity (Phase 2)
# Who issues tokens. MCP servers accept only tokens signed by this issuer's keys.
OIDC_ISSUER = os.environ.get("OIDC_ISSUER", "http://localhost:8080/realms/household")

# Where each MCP server listens when run with --http (Phase 2). 127.0.0.1 = this PC only.
# (8001 was catalog-mcp until Phase 6: the catalog is Agent B now, port 8010.)
DEVICE_MCP_PORT = _int("DEVICE_MCP_PORT", 8002)
# Set to http://127.0.0.1:8002/mcp to make the agent use device-mcp over HTTP (needs python -m common.login).
DEVICE_MCP_URL = os.environ.get("DEVICE_MCP_URL", "")
TASTE_MCP_PORT = _int("TASTE_MCP_PORT", 8003)
# Set to http://127.0.0.1:8003/mcp to give the agent the taste tools (HTTP only: they need to know WHO asks).
TASTE_MCP_URL = os.environ.get("TASTE_MCP_URL", "")
# taste_mcp.py connects as the limited role taste_app (see db/01_init.sql), never as the superuser.
TASTE_DB_URL = os.environ.get("TASTE_DB_URL", "postgresql://taste_app:taste-dev-pass@127.0.0.1:5433/household")

# Phase 6: catalog discovery is Agent B (the Streaming Discovery Agent, its own app) over A2A, contract
# discovery/1. Agent A has no catalog of its own: empty = every search answers "catalog unavailable".
# Locally: http://127.0.0.1:8010 (python -m discovery_agent in the streaming-discovery-agent repo).
DISCOVERY_AGENT_URL = os.environ.get("DISCOVERY_AGENT_URL", "").rstrip("/")
# Agent A's SERVICE identity for Agent B (ADR-005): a client-credentials token for audience discovery-agent.
# Never a person's token. The secret is a dev value from keycloak/household-realm.json; Azure uses a secret store.
DISCOVERY_CLIENT_ID = os.environ.get("DISCOVERY_CLIENT_ID", "concierge-agent")
DISCOVERY_CLIENT_SECRET = os.environ.get("DISCOVERY_CLIENT_SECRET", "")
DISCOVERY_AUDIENCE = "discovery-agent"
# Phase 8a: the issuer of that service token, if not Keycloak: Microsoft Entra ID when Agent B runs in Azure
# (https://login.microsoftonline.com/<tenant id>/v2.0). Its token endpoint comes from its discovery document.
# DISCOVERY_TOKEN_SCOPE: what to ask for; Entra needs "api://discovery-agent/.default", Keycloak nothing.
DISCOVERY_TOKEN_ISSUER = os.environ.get("DISCOVERY_TOKEN_ISSUER", "").rstrip("/") or OIDC_ISSUER
DISCOVERY_TOKEN_SCOPE = os.environ.get("DISCOVERY_TOKEN_SCOPE", "")
# Phase 8f: Agent B in Azure scales to ZERO when idle; its cold start measured 27 s (Azure: place, pull, unpack),
# longer than our 15 s lookup deadline. So when Agent B has not answered for DISCOVERY_WAKE_AFTER seconds, we
# first call its public /healthz (no token) and wait up to DISCOVERY_WAKE_TIMEOUT for it, then make the real call
# with the normal deadline. Awake: ~0.3 s extra. 0 = never wake.
DISCOVERY_WAKE_AFTER = _int("DISCOVERY_WAKE_AFTER", 240)
DISCOVERY_WAKE_TIMEOUT = _int("DISCOVERY_WAKE_TIMEOUT", 90)   # 8e: a new revision of the bigger image took 46 s
# Phase 7d: one JSON line per Agent B call (concierge/discovery.py), read by tools/latency_report.py. Empty = none.
DISCOVERY_LOG = os.environ.get("DISCOVERY_LOG", str(BASE_DIR / "logs" / "discovery.jsonl"))
# Seconds Agent A waits for one Agent B task, per operation (contract section 7; measured again in Phase 7).
DISCOVERY_TIMEOUTS = {"lookup_title": _int("DISCOVERY_TIMEOUT_LOOKUP", 15),
                      "search_youtube": _int("DISCOVERY_TIMEOUT_LOOKUP", 15),
                      "lookup_titles": _int("DISCOVERY_TIMEOUT_BATCH", 30),
                      "discover": _int("DISCOVERY_TIMEOUT_DISCOVER", 45)}

# Telegram bot (python -m concierge.telegram_bot): a chat front end with text AND voice notes, no open port.
# TELEGRAM_BOT_TOKEN from @BotFather (a secret: keep it in .env only). TELEGRAM_ALLOWED_IDS: the numeric Telegram user
# ids that may use it, comma-separated; everyone else is IGNORED (the bot prints their id in its window, once).
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_ALLOWED_IDS = _list("TELEGRAM_ALLOWED_IDS", "")
# Phase 10: Alexa voice commands arrive through a free Azure Web PubSub hub (concierge/voice_hub.py). The Telegram bot
# listens when this is set; answers go to the first TELEGRAM_ALLOWED_IDS chat. Keep it out of git (an access key).
VOICE_HUB_CONNECTION_STRING = os.environ.get("VOICE_HUB_CONNECTION_STRING", "")
VOICE_HUB_NAME = os.environ.get("VOICE_HUB_NAME", "concierge")
VOICE_HUB_USER = os.environ.get("VOICE_HUB_USER", "agent-a")
TRANSCRIBE_MODEL = os.environ.get("TRANSCRIBE_MODEL", "whisper-large-v3-turbo")   # Groq speech-to-text for voice notes

# --- Phase 3, Step 4: OpenTelemetry tracing (see tracing.py) ---
# TRACING: empty = off (default). "print" = span tree printed after each run. "jaeger" = send to Jaeger.
# "print,jaeger" = both. "azure" (Phase 8e) = send to Azure Monitor Application Insights
# (APPLICATIONINSIGHTS_CONNECTION_STRING), e.g. "azure" or "jaeger,azure".
TRACING = _list("TRACING", "")
# Where Jaeger (or any OpenTelemetry collector) listens for OTLP over HTTP.
OTLP_ENDPOINT = os.environ.get("OTLP_ENDPOINT", "http://localhost:4318")
# 1 = also put tool RESULTS in spans (they can hold personal data, e.g. watch history). Args are always kept.
TRACE_CONTENT = _bool("TRACE_CONTENT", False)
# Phase 3, Step 7: a SMALL, fast Groq model for the router, used only when its rules are unsure.
# Empty = no model: unsure requests go straight to the full team (FALLBACK). See: python -m tools.groq_models
ROUTER_MODEL = os.environ.get("ROUTER_MODEL", "")
# ---------------------------------------------------------------- Phase 4: resilience
# Small SQLite files that must outlive one process: graph checkpoints and the TV's idempotency records
# (the catalog cache and circuit breaker moved to Agent B). In quick mode every request starts fresh stdio servers, so
# memory alone would forget them. Git-ignored. Tests and evals point it somewhere else.
STATE_DIR = Path(os.environ.get("STATE_DIR", str(BASE_DIR / ".state")))
# Groq: the SDK itself retries rate limits / 5xx / dropped connections with backoff. Retry at ONE layer only.
GROQ_MAX_RETRIES = _int("GROQ_MAX_RETRIES", 2)
# Fast TV check: after Wake-on-LAN, how long to wait for the TV to answer on the network at all.
# From standby it answers within seconds; from fully OFF it never will (WoL cannot wake it), so waiting
# the full connect loop (~40-90 s) was wasted. Raise this if a TV in standby is reported unreachable.
TV_WAKE_WINDOW = _int("TV_WAKE_WINDOW", 25)
# Volume (set_volume on device-mcp). VOLUME_MAX caps every change, so a misheard "volume one hundred" cannot blast the
# room; "louder" / "quieter" move by VOLUME_STEP. A level the TV is already above VOLUME_MAX (set with the remote)
# is never raised further, and "up" never lowers it.
VOLUME_MAX = _int("VOLUME_MAX", 90)
VOLUME_STEP = _int("VOLUME_STEP", 5)
# Failure drills ONLY (never set this in .env for normal use): crash the process at a graph node.
# "suggest" = crash as the node starts; "play:after" = crash after the node's work, before it is saved;
# "play:after_lookup" = after Agent B answered, before the TV is touched (Phase 7g). See concierge/chaos.py.
CHAOS_CRASH = os.environ.get("CHAOS_CRASH", "")
