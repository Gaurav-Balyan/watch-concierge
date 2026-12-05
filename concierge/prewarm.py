"""
Phase 10: start the slow parts of a play EARLY, in parallel, instead of one after the other.

    tv_wake()  Wake-on-LAN packets to the TV now (no wait). A TV in standby boots while Agent B looks the title up;
               device-mcp's own wake then finds it on. Never in DEVICE_DRY_RUN, and only if TV_IP/TV_MAC are set.
    warm()     tv_wake() + begin waking Agent B in Azure (discovery.start_wake). Sent by the Alexa skill the moment
               it opens ("Alexa, open home cinema"), while the person is still saying the title.

Both are best effort: a failure here is printed and changes nothing (the play does its own wake as before).
"""
import os
import warnings

from common import config
from concierge import discovery

WARM = "__warm__"            # the text the Alexa skill sends on launch (alexa/lambda/skill_logic.py: WARM)


def tv_wake() -> bool:
    if config.DEVICE_DRY_RUN:
        return False
    ip, mac = os.environ.get("TV_IP", ""), os.environ.get("TV_MAC", "")
    if not ip or not mac:
        return False
    try:
        from wakeonlan import send_magic_packet
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            send_magic_packet(mac)
            send_magic_packet(mac, ip_address=ip.rsplit(".", 1)[0] + ".255")
        return True
    except Exception as e:  # noqa: BLE001   best effort
        print(f"[prewarm] TV wake packet failed: {type(e).__name__}: {e}", flush=True)
        return False


def warm() -> dict:
    """Must run inside the event loop (it starts Agent B's wake as a task)."""
    tv = tv_wake()
    try:
        agent_b = discovery.start_wake() is not None
    except Exception as e:  # noqa: BLE001
        print(f"[prewarm] Agent B wake failed to start: {type(e).__name__}: {e}", flush=True)
        agent_b = False
    return {"tv": tv, "agent_b": agent_b}
