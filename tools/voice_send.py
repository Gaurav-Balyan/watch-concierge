"""
Phase 10: send a voice command to Agent A through the hub, exactly as the Alexa skill does (alexa/lambda/hub.py).
Tests the hub and Agent A's listener without Alexa.

    python -m tools.voice_send "play The Friend 2025"

Needs VOICE_HUB_CONNECTION_STRING in .env, and the Telegram bot running (it listens to the hub). The answer appears
in your Telegram chat.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "alexa" / "lambda"))

from common import config  # noqa: E402
import hub  # noqa: E402


def main() -> int:
    text = " ".join(sys.argv[1:]).strip()
    if not text:
        print(__doc__)
        return 2
    if not config.VOICE_HUB_CONNECTION_STRING:
        print("VOICE_HUB_CONNECTION_STRING is not set in .env (run azure\\setup-voice-hub.ps1).")
        return 2
    if not hub.connected(config.VOICE_HUB_CONNECTION_STRING):
        print("Agent A is not connected to the hub: is the Telegram bot running (and does it say [voice] listening)?")
        return 1
    status = hub.send(config.VOICE_HUB_CONNECTION_STRING, text)
    print(f"sent (HTTP {status}): {text!r}. The answer goes to your Telegram chat." if status in (200, 202)
          else f"the hub refused it: HTTP {status}")
    return 0 if status in (200, 202) else 1


if __name__ == "__main__":
    sys.exit(main())
