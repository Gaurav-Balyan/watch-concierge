"""
Phase 10: send a voice command to Agent A through the hub, exactly as the Alexa skill does (alexa/lambda/hub.py).
Tests the hub and Agent A's listener without Alexa.

    python -m tools.voice_send "play The Friend 2025"
    python -m tools.voice_send --wait "what's the volume?"     # waits for Agent A's answer, as Alexa does

Needs VOICE_HUB_CONNECTION_STRING in .env, and the Telegram bot running (it listens to the hub). The answer appears
in your Telegram chat.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "alexa" / "lambda"))

from common import config  # noqa: E402
import hub  # noqa: E402


class _SyncWs:
    """skill_logic's open_ws, with the websockets package Agent A already has (no websocket-client needed)."""
    def __init__(self, url, timeout):
        from websockets.sync.client import connect
        self.ws = connect(url, open_timeout=timeout)

    def recv(self, wait):
        return self.ws.recv(timeout=wait)

    def close(self):
        self.ws.close()


def main() -> int:
    args = sys.argv[1:]
    wait = "--wait" in args
    text = " ".join(a for a in args if a != "--wait").strip()
    if not text:
        print(__doc__)
        return 2
    if not config.VOICE_HUB_CONNECTION_STRING:
        print("VOICE_HUB_CONNECTION_STRING is not set in .env (run azure\\setup-voice-hub.ps1).")
        return 2
    if not hub.connected(config.VOICE_HUB_CONNECTION_STRING):
        print("Agent A is not connected to the hub: is the Telegram bot running (and does it say [voice] listening)?")
        return 1
    if wait:
        import skill_logic
        answer = skill_logic.ask_and_wait(config.VOICE_HUB_CONNECTION_STRING, text, hub, _SyncWs)
        print(f"Agent A answered: {answer}" if answer is not None
              else f"sent, but no answer within {skill_logic.WAIT_S} s (it still runs; see Telegram)")
        return 0
    status = hub.send(config.VOICE_HUB_CONNECTION_STRING, text)
    print(f"sent (HTTP {status}): {text!r}. The answer goes to your Telegram chat." if status in (200, 202)
          else f"the hub refused it: HTTP {status}")
    return 0 if status in (200, 202) else 1


if __name__ == "__main__":
    sys.exit(main())
