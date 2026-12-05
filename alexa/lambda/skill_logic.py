"""
What the Alexa skill says and does (Phase 10e). Standard library only and free of the Alexa SDK, so it is tested on
the PC (tests/test_alexa_skill.py); lambda_function.py only wires these functions to Alexa's request types.

    play(query, user_id, conn, allowed, hub) -> (speech, end_session)
    warm(conn, hub)  -> on launch, ask Agent A to start waking the TV and Agent B while the title is being said
"""
from xml.sax.saxutils import escape

MAX_QUERY = 150
WARM = "__warm__"       # Agent A: concierge/prewarm.py WARM          # Agent A refuses commands over 200 characters; "play " + this stays well under

WELCOME = "Home cinema here. What should I play?"
HELP = ("Tell me what to watch, for example: play The Friend, or: play Panchayat on Prime. "
        "I send it to your home system, and the details arrive in Telegram.")
ASK = "What should I play?"
OFFLINE = "Your home system isn't online right now, so I can't reach the TV. Is the concierge running on your PC?"
NOT_ALLOWED = "Sorry, this concierge only takes commands from its owner."
NOT_SET_UP = "This skill isn't set up yet: its config file has no hub connection string."
FAILED = "I couldn't pass that on to your home system. Please try again in a moment."
BYE = "Okay."


def play(query, user_id, conn, allowed, hub):
    """One 'play ...' command. hub is the hub module (connected/send), passed in so tests can fake it."""
    query = " ".join((query or "").split())[:MAX_QUERY]
    if not query:
        return ASK, False
    if allowed and user_id not in allowed:
        print(f"[skill] refused user {user_id}", flush=True)
        return NOT_ALLOWED, True
    if not conn:
        return NOT_SET_UP, True
    try:
        if not hub.connected(conn):
            return OFFLINE, True
        status = hub.send(conn, f"play {query}")
    except Exception as e:                       # noqa: BLE001 (the network; say so instead of a stack trace)
        print(f"[skill] hub error {type(e).__name__}: {e}", flush=True)
        return FAILED, True
    if status not in (200, 202):
        print(f"[skill] hub send answered HTTP {status}", flush=True)
        return FAILED, True
    return f"Okay, sending {escape(query)} to the TV. The details are in Telegram.", True


def warm(conn, hub) -> bool:
    """Best effort and quiet: the welcome is spoken whatever happens here."""
    if not conn:
        return False
    try:
        return hub.send(conn, WARM) in (200, 202)
    except Exception as e:                       # noqa: BLE001
        print(f"[skill] warm failed {type(e).__name__}: {e}", flush=True)
        return False
