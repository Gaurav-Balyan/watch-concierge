"""
device-mcp: an MCP server that controls the living-room TV.

The catalog server only READS data. This one ACTS on the real world, so its
design is about safety and honesty:

  * DRY RUN by default. While config.DEVICE_DRY_RUN is True (the default), the
    server never touches the TV: play_title only reports what it would do.
  * VALIDATION. The model supplies the arguments, so we check every one before
    it gets anywhere near the TV code. A model can be wrong, or be fed hostile
    text by a tool result (prompt injection, Phase 5). Never trust arguments.
  * FEWER KNOBS. The model chooses WHAT to play, never HOW. Things like "press
    Play on Prime" stay in code (services/*.DEFAULT_PLAY), not in the tool schema.
  * HONEST RESULTS. We can send a link and press keys, but the TV cannot tell us
    the title is playing. Results say "requested" and verified=False, never
    "playing".
  * CLASSIFIED FAILURES. Each failure says whether retrying is sensible. This
    matters because a blind retry could launch a title twice.
  * ONE ACTION AT A TIME. A second call while one is running is rejected.
  * IDEMPOTENT (Phase 4). The client sends an idempotency_key per request (the model never sees it).
    The intent is recorded BEFORE the TV is touched and the result AFTER, in .state/device_actions.sqlite,
    so a retry or a resumed request with the same key gets the first result back ("duplicate": true)
    instead of launching the title again, even after a crash or a server restart.

stdout WARNING: this is a stdio server, and tv.py prints progress. The SDK
diverts stdout while serving, but that is best-effort, so every TV action also
runs with stdout redirected into the log file (logs/device_mcp.log), which is
also where you look when something fails.

HTTP (Phase 2, Step 7): `python -m servers.device.server --http` listens on 127.0.0.1:DEVICE_MCP_PORT
and accepts only Keycloak tokens issued FOR device-mcp. Any other token (another server's, or the service
token Agent A uses for Agent B, the catalog) is refused with 401 before any TV code runs: the catalog side
can never control the TV.
Every play_title logs WHO asked (the token's user), the start of an audit trail.
Step 9: that same user picks the TV profile (NETFLIX_PROFILES / PRIME_PROFILES in config).
The model cannot choose the profile: it is not a tool argument.

Run it on its own (it just waits for a client), or test with the probe:
    python -m tools.mcp_probe device
    python -m tools.mcp_probe device tv_status
    python -m tools.mcp_probe device play_title service=netflix content_id=82182295
"""
import asyncio
import contextlib
import os
import re
import sys
from typing import Literal

from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from common import config
from common import resilience
from common import tracing
from servers.device import tv
from common.auth import McpTokenVerifier, caller_name
from common.logsetup import LogStream, get_logger
from servers.device.services import PLAYABLE as SERVICES     # Netflix, Prime and (Phase 3) YouTube

AUDIENCE = "device-mcp"   # this server's name in Keycloak (a client scope in household-realm.json)

# The auth settings only take effect over HTTP; stdio ignores them.
mcp = MCPServer(
    "device",
    token_verifier=McpTokenVerifier(AUDIENCE),
    auth=AuthSettings(
        issuer_url=config.OIDC_ISSUER,
        resource_server_url=f"http://127.0.0.1:{config.DEVICE_MCP_PORT}/mcp",
        required_scopes=[AUDIENCE],                  # the token's scope must include device-mcp
        validate_token_resource=False,               # our verifier already checks the audience itself
    ),
)
log = get_logger("device_mcp")   # see logs/device_mcp.log

# Each person's profile position per app, chosen from the token's user (never from the model).
PROFILES = {"netflix": config.NETFLIX_PROFILES, "prime": config.PRIME_PROFILES, "youtube": {}}  # no picker

ACTION_TIMEOUT = 240          # seconds: wake + app launch + profile + link can take a while
_action_lock = asyncio.Lock()  # one TV action at a time

# Exactly the ids the catalog (Agent B, contract discovery/1) can return. Anything else is rejected.
ID_PATTERNS = {
    "netflix": re.compile(r"^\d{1,12}$"),
    "prime": re.compile(r"^amzn1\.dv\.gti\.[0-9a-fA-F-]{8,64}$"),
    "youtube": re.compile(r"^[A-Za-z0-9_-]{11}$"),
}
KEY_PATTERN = re.compile(r"^[A-Za-z0-9:_-]{8,100}$")
_actions: resilience.IdempotencyStore | None = None


def actions() -> resilience.IdempotencyStore:
    """Opened on first use, so the evals and tests can point config.STATE_DIR elsewhere first."""
    global _actions
    if _actions is None:
        _actions = resilience.IdempotencyStore(config.STATE_DIR / "device_actions.sqlite")
    return _actions


ID_HINTS = {
    "netflix": "digits only, e.g. 82182295",
    "prime": "an id like amzn1.dv.gti.<uuid> (not a link)",
    "youtube": "an 11-character video id like dQw4w9WgXcQ (not a link)",
}


@contextlib.contextmanager
def stdout_to_log():
    """Send any print() made by TV code into the log, keeping stdout for the protocol."""
    stream = LogStream(log)
    try:
        with contextlib.redirect_stdout(stream):
            yield
    finally:
        stream.flush()


# ---------------------------------------------------------------- Read-only tool

@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
async def tv_status() -> dict:
    """Check whether the TV is reachable and what it is doing. Read-only: this
    does NOT wake the TV or change anything.

    Returns reachable (bool), power_state, foreground_app and dry_run_mode.
    reachable=False means the TV did not answer (it may be off or in deep standby);
    that is normal information, not an error. Then `error` says what failed, and
    `network_answers` whether anything answers on the TV's ports at all.
    """
    with stdout_to_log():
        try:
            c = await asyncio.wait_for(tv.connect(), 8)
        except Exception as e:  # noqa: BLE001
            # Seen live (2026-10-23): "isn't answering" while the TV was ON; the PC was on another Wi-Fi.
            # Say WHAT failed, and whether anything answers on the network, so that shows up at once.
            ip = os.environ.get("TV_IP", "")
            answers = await tv.answers(ip, timeout=0.5) if ip else None
            return {
                "reachable": False,
                "dry_run_mode": config.DEVICE_DRY_RUN,
                "tv_ip": ip,
                "error": (f"{type(e).__name__}: {e}".rstrip(": "))[:160],
                "network_answers": answers,
                "note": ("Nothing answers at that address: the TV is off, or this PC is not on the TV's network. "
                         if answers is False else
                         "The TV answers on the network but refused the remote-control connection. "
                         if answers else "No answer from the TV. ") +
                        "play_title wakes it automatically from standby.",
            }
        try:
            power = await c.get_power_state()
            app = c.tv_state.current_app_id
        finally:
            with contextlib.suppress(Exception):
                await c.disconnect()
    state = power.get("state") if isinstance(power, dict) else str(power)
    return {"reachable": True, "power_state": state, "foreground_app": app,
            "dry_run_mode": config.DEVICE_DRY_RUN}


# ---------------------------------------------------------------- Volume (Phase 10)

VOLUME_TIMEOUT = 120          # seconds: it waits for a running play (the TV lock), then takes ~1 s


def volume_target(action: str, amount: int, current: int, maximum: int, step: int) -> tuple[int, bool]:
    """(new level, capped?) for up / down / set. Pure, so a test proves the safety rules:
    never above `maximum`, "up" never lowers a level that is already higher, "down" never goes below 0."""
    if action == "set":
        return (maximum, True) if amount > maximum else (max(0, amount), False)
    move = amount or step
    if action == "up":
        if current >= maximum:
            return current, True
        wanted = current + move
        return (maximum, True) if wanted > maximum else (wanted, False)
    return max(0, current - move), False                           # down


@mcp.tool(annotations=ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
async def set_volume(action: Literal["up", "down", "set", "mute", "unmute", "get"], amount: int = 0) -> dict:
    """Change or read the TV's volume. It never switches the TV on: if the TV is off, it says so.

    Args:
        action: up / down (by `amount`, default a few steps), set (to `amount`), mute, unmute, or get (read only).
        amount: Steps for up/down (1-20), or the level for set (0-100). Levels above the household maximum are
            lowered to that maximum.
    """
    if action in ("up", "down") and not 0 <= amount <= 20:
        raise ToolError("INVALID_INPUT: amount for up/down must be 1-20 steps. Retrying will fail again.")
    if action == "set" and not 0 <= amount <= 100:
        raise ToolError("INVALID_INPUT: a volume level is 0-100. Retrying will fail again.")
    who = caller_name()
    log.info("set_volume requested by %s: %s %s dry_run=%s", who, action, amount, config.DEVICE_DRY_RUN)
    if config.DEVICE_DRY_RUN:
        return {"status": "dry_run", "dry_run": True, "command_sent": False, "action": action, "amount": amount,
                "max": config.VOLUME_MAX, "message": "Dry-run mode: no command was sent to the TV."}
    try:
        return await asyncio.wait_for(_volume(action, amount), VOLUME_TIMEOUT)
    except tv.TVUnreachable as e:
        raise ToolError(f"TV_OFF: {e}. The volume was not changed (the TV is not switched on for this).") from e
    except (asyncio.TimeoutError, TimeoutError) as e:
        raise ToolError("TIMEOUT: the TV did not answer in time. The volume may not have changed.") from e


async def _volume(action: str, amount: int) -> dict:
    async with _action_lock:                         # after a running play, never in the middle of one
        with stdout_to_log():
            try:
                c = await asyncio.wait_for(tv.connect(), 8)
            except Exception as e:  # noqa: BLE001
                raise tv.TVUnreachable(f"the TV is not answering ({type(e).__name__})") from e
            try:
                state = tv.power_state(await c.get_power_state())
                if state not in tv.ON_STATES:
                    raise tv.TVUnreachable(f"the TV is in standby ({state})")
                current = int(await c.get_volume() or 0)
                muted = bool(await c.get_muted())
                result = {"status": "done", "action": action, "previous": current, "volume": current,
                          "muted": muted, "max": config.VOLUME_MAX, "capped": False}
                if action == "get":
                    log.info("set_volume get: volume %s (muted %s)", current, muted)
                    return result
                if action in ("mute", "unmute"):
                    await c.set_mute(action == "mute")
                    result["muted"] = action == "mute"
                else:
                    target, capped = volume_target(action, amount, current, config.VOLUME_MAX, config.VOLUME_STEP)
                    if target != current:
                        await c.set_volume(target)
                    if muted and action in ("up", "set") and target > 0:
                        await c.set_mute(False)              # "louder" while muted means: I want to hear it
                        result["muted"] = False
                    result.update(volume=target, capped=capped)
                log.info("set_volume done: %s -> %s (muted %s, capped %s)", current, result["volume"],
                         result["muted"], result["capped"])
                return result
            finally:
                with contextlib.suppress(Exception):
                    await c.disconnect()


@mcp.tool(annotations=ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True))
async def media_control(action: Literal["pause", "play"]) -> dict:
    """Pause or resume what is playing on the TV (the remote's pause / play key). Never switches the TV on.

    Args:
        action: pause, or play (resume what is paused). To START a title, use play_title instead.
    """
    who = caller_name()
    log.info("media_control requested by %s: %s dry_run=%s", who, action, config.DEVICE_DRY_RUN)
    if config.DEVICE_DRY_RUN:
        return {"status": "dry_run", "dry_run": True, "command_sent": False, "action": action,
                "message": "Dry-run mode: no command was sent to the TV."}
    try:
        return await asyncio.wait_for(_media(action), VOLUME_TIMEOUT)
    except tv.TVUnreachable as e:
        raise ToolError(f"TV_OFF: {e}. Nothing was sent (the TV is not switched on for this).") from e
    except (asyncio.TimeoutError, TimeoutError) as e:
        raise ToolError("TIMEOUT: the TV did not answer in time.") from e


async def _media(action: str) -> dict:
    async with _action_lock:
        with stdout_to_log():
            try:
                c = await asyncio.wait_for(tv.connect(), 8)
            except Exception as e:  # noqa: BLE001
                raise tv.TVUnreachable(f"the TV is not answering ({type(e).__name__})") from e
            try:
                state = tv.power_state(await c.get_power_state())
                if state not in tv.ON_STATES:
                    raise tv.TVUnreachable(f"the TV is in standby ({state})")
                await c.button("PAUSE" if action == "pause" else "PLAY")
                app = c.tv_state.current_app_id
                log.info("media_control done: %s in %s", action, app)
                return {"status": "sent", "verified": False, "action": action, "foreground_app": app}
            finally:
                with contextlib.suppress(Exception):
                    await c.disconnect()


# ---------------------------------------------------------------- Action tool

@mcp.tool(annotations=ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
async def play_title(service: Literal["netflix", "prime", "youtube"], content_id: str, title: str = "",
                     idempotency_key: str = "") -> dict:
    """Open a title on the living-room TV, waking the TV first if needed.

    Only call this with a service and content_id the catalog returned in this request (Netflix or
    Prime), or with service "youtube" and a video_id it returned.
    This changes what is on the TV, and a repeated call can launch the title
    again, so do not call it twice for the same request.

    The result never claims the title is playing, because the TV cannot confirm
    that. status "requested" means the commands were sent.

    Args:
        service: Which service to open the title on.
        content_id: The id for that service, exactly as the catalog returned it.
        title: The title name, for logging only.
    """
    # idempotency_key is deliberately NOT in the docstring (the model reads it): McpToolbox fills it in
    # from the request id and hides it from the model's schema. Empty = an old client: no protection.
    # 1. VALIDATE before anything else. Pydantic already enforced the service enum.
    content_id = content_id.strip()
    if idempotency_key and not KEY_PATTERN.match(idempotency_key):
        raise ToolError("INVALID_INPUT: idempotency_key has an unexpected format. Retrying will fail again.")
    if not ID_PATTERNS[service].match(content_id):
        raise ToolError(
            f"INVALID_INPUT: content_id {content_id!r} is not a valid {service} id "
            f"({ID_HINTS[service]}). Use an id the catalog returned. "
            "Retrying with the same input will fail again."
        )
    svc = SERVICES[service]
    who = caller_name()
    profile = PROFILES[service].get(who)        # None: unknown person -> highlighted profile
    profile_note = (f"{who}'s profile (position {profile})" if profile
                    else "the profile already highlighted (person unknown)")
    log.info("play_title requested by %s: service=%s content_id=%s title=%r profile=%s dry_run=%s",
             who, service, content_id, title, profile, config.DEVICE_DRY_RUN)
    tracing.set_attrs(tracing.trace.get_current_span(), {      # the SDK's own "tools/call" span
        "enduser.id": who, "tv.profile": profile, "tv.dry_run": config.DEVICE_DRY_RUN})

    # 2. DRY RUN: touch nothing.
    if config.DEVICE_DRY_RUN:
        return {
            "status": "dry_run",
            "dry_run": True,
            "command_sent": False,
            "service": service,
            "content_id": content_id,
            "title": title,
            "profile": profile_note,
            "message": "Dry-run mode: no command was sent to the TV.",
        }

    # 3. ONE ACTION AT A TIME.
    if _action_lock.locked():
        raise ToolError(
            "BUSY: another TV action is still running. Do not start a second one; "
            "wait for the first to finish."
        )

    # 4. IDEMPOTENCY: claim the key BEFORE touching the TV (Phase 4).
    what = {"service": service, "content_id": content_id}
    if idempotency_key:
        status, earlier, earlier_result = actions().begin(idempotency_key, what)
        if status != "new":
            log.warning("play_title REPEAT of key %s (%s, earlier %s): not launching again",
                        idempotency_key, status, earlier)
            tracing.set_attrs(tracing.trace.get_current_span(), {"tv.idempotent_repeat": status})
            if earlier != what:
                raise ToolError(
                    f"ALREADY_PLAYED: this request already asked for {earlier['service']} / "
                    f"{earlier['content_id']}. Only one title per request; nothing new was launched.")
            if status == "done":
                return {**earlier_result, "duplicate": True,
                        "message": "This request already sent these commands (an earlier attempt), so "
                                   "nothing was sent again. " + earlier_result.get("message", "")}
            raise ToolError(
                "UNKNOWN_STATE: an earlier attempt of this same request started opening this title and did not "
                "finish (crash or timeout). Not launching it again; ask the user to check the TV.")

    async with _action_lock:
        try:
            await asyncio.wait_for(_open(svc, content_id, profile), ACTION_TIMEOUT)
        except tv.TVUnreachable as e:
            log.error("play_title TV_UNREACHABLE: %s", e)
            if idempotency_key:
                actions().forget(idempotency_key)      # certainly nothing launched: a retry may try again
            raise ToolError(
                f"TV_UNREACHABLE: {e}. Nothing was launched. "
                "Retrying is reasonable once the TV is on and on the network."
            ) from e
        except (asyncio.TimeoutError, TimeoutError) as e:
            log.error("play_title TIMEOUT after %ss", ACTION_TIMEOUT)
            raise ToolError(
                f"TIMEOUT: the action did not finish within {ACTION_TIMEOUT}s. "
                "The TV state is UNKNOWN. Do not retry automatically; ask the user to check the TV."
            ) from e
        except Exception as e:  # noqa: BLE001
            log.exception("play_title crashed")
            raise ToolError(
                f"UNKNOWN_STATE: the action failed part-way ({type(e).__name__}). "
                "The TV state is UNKNOWN. Do not retry automatically; ask the user to check the TV."
            ) from e

    pressed_play = bool(svc.DEFAULT_PLAY)
    log.info("play_title requested OK: service=%s pressed_play=%s", service, pressed_play)
    result = {
        "status": "requested",
        "verified": False,
        "service": service,
        "content_id": content_id,
        "title": title,
        "profile": profile_note,
        "pressed_play": pressed_play,
        "message": (
            f"Commands were sent to open the title on {service}"
            + (" and press Play" if pressed_play
               else ". Play was NOT pressed, so nothing is playing yet: the title page should be "
                    "open and someone must press Play")
            + ". Playback was NOT verified: the TV does not report it."
        ),
    }
    if not pressed_play:
        # A model tends to compress a long message, so the thing the user must do
        # gets its own field instead of living in the middle of a sentence.
        result["next_step_for_user"] = (
            "The title page should be open on the TV, but Play was not pressed. "
            "The user needs to press Play with the remote."
        )
    if idempotency_key:
        actions().finish(idempotency_key, result)
    return result


async def _open(svc, content_id: str, profile: int | None = None):
    """Wake + connect + open the title, always disconnecting. All prints go to the log."""
    # The redirect must cover the WHOLE function, including the disconnect in
    # `finally`: a stray print there would also land on the protocol channel.
    with stdout_to_log():
        c = None
        try:
            with tracing.span("tv connect (wake if needed)"):
                c = await tv.connect_with_wake()
            # Pass profile only when known, so older open_title fakes (evals) keep working.
            extra = {"profile": profile} if profile else {}
            with tracing.span(f"tv open title ({getattr(svc, 'NAME', 'service')})",
                              {"tv.profile": profile, "tv.press_play": bool(svc.DEFAULT_PLAY),
                               "note": "includes the fixed waits (picker, title page)"}):
                await svc.open_title(c, content_id, press_play=svc.DEFAULT_PLAY, **extra)
        finally:
            if c is not None:
                with contextlib.suppress(Exception):
                    await c.disconnect()


if __name__ == "__main__":
    config.require("TV_IP")
    config.require("TV_MAC")
    mode = "DRY RUN (TV is never touched)" if config.DEVICE_DRY_RUN else "LIVE (will control the TV)"
    tracing.setup("device-mcp", allow_print=False)
    if "--http" in sys.argv:
        log.info("device-mcp starting on http://127.0.0.1:%s/mcp: %s (tokens from %s)",
                 config.DEVICE_MCP_PORT, mode, config.OIDC_ISSUER)
        mcp.run(transport="streamable-http", host="127.0.0.1", port=config.DEVICE_MCP_PORT)
    else:
        log.info("device-mcp starting on stdio: %s", mode)
        mcp.run()   # default transport: stdio