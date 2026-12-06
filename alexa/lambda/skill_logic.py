"""
What the Alexa skill says and does (Phase 10e). Standard library only and free of the Alexa SDK, so it is tested on
the PC (tests/test_alexa_skill.py); lambda_function.py only wires these functions to Alexa's request types.

    play(query, user_id, conn, allowed, hub) -> (speech, end_session)
    reply(text, user_id, conn, allowed, hub) -> (speech, end_session): an ANSWER to Agent A's open question
                                               ("yes", "prime", "2", "cancel"), passed on as it is
    volume(intent, number, user_id, conn, allowed, hub) -> the TV's volume: louder, quieter, a level, mute
    warm(conn, hub)  -> on launch, ask Agent A to start waking the TV and Agent B while the title is being said
"""
import json
import time
import uuid
from xml.sax.saxutils import escape

MAX_QUERY = 150
WAIT_S = 4.5             # how long a quick command waits for Agent A's answer (Alexa allows ~8 s in all)
WARM = "__warm__"       # Agent A: concierge/prewarm.py WARM          # Agent A refuses commands over 200 characters; "play " + this stays well under

WELCOME = "Home cinema here. What should I play?"
HELP = ("Tell me what to watch, for example: play The Friend, or: play Panchayat on Prime. "
        "If the concierge asks a question in Telegram, you can answer here: say yes, no, Prime, or number two. "
        "For the volume, say louder, quieter, volume twenty, or mute. You can also say pause, or resume.")
ASK = "What should I play?"
OFFLINE = "Your home system isn't online right now, so I can't reach the TV. Is the concierge running on your PC?"
NOT_ALLOWED = "Sorry, this concierge only takes commands from its owner."
NOT_SET_UP = "This skill isn't set up yet: its config file has no hub connection string."
FAILED = "I couldn't pass that on to your home system. Please try again in a moment."
BYE = "Okay."
REPLY_HELP = "To answer the concierge, say yes, no, a service like Prime, or a number like number two."


def _deliver(text, user_id, conn, allowed, hub, done, open_ws=None):
    """The checks and the send shared by every command. `done` is spoken when the hub took it. With `open_ws`
    (quick commands), the skill also waits up to WAIT_S for Agent A's answer and speaks THAT instead."""
    if allowed and user_id not in allowed:
        print(f"[skill] refused user {user_id}", flush=True)
        return NOT_ALLOWED, True
    if not conn:
        return NOT_SET_UP, True
    try:
        if not hub.connected(conn):
            return OFFLINE, True
        if open_ws is not None:
            answer = ask_and_wait(conn, text, hub, open_ws)
            if answer is not None:
                return speakable(answer), True
            return done, True                      # sent, but no answer in time: it is still done at home
        status = hub.send(conn, text)
    except Exception as e:                       # noqa: BLE001 (the network; say so instead of a stack trace)
        print(f"[skill] hub error {type(e).__name__}: {e}", flush=True)
        return FAILED, True
    if status not in (200, 202):
        print(f"[skill] hub send answered HTTP {status}", flush=True)
        return FAILED, True
    return done, True


def ask_and_wait(conn, text, hub, open_ws, wait_s=WAIT_S, clock=time.monotonic):
    """Open a short-lived hub connection as user "alexa-<hex>", send the command with reply_to = that user, and
    wait for Agent A's answer (a message with the same id). None if no answer in time. Raises on a send failure."""
    cid = f"alexa-{uuid.uuid4().hex[:16]}"
    ws = open_ws(hub.client_url(conn, cid), wait_s)
    try:
        status = hub.send(conn, text, cid=cid, reply_to=cid)
        if status not in (200, 202):
            raise RuntimeError(f"hub send answered HTTP {status}")
        deadline = clock() + wait_s
        while clock() < deadline:
            try:
                raw = ws.recv(max(0.1, deadline - clock()))
            except Exception:                    # noqa: BLE001 (timeout or closed: no answer)
                return None
            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(msg, dict) and msg.get("id") == cid and isinstance(msg.get("text"), str):
                return msg["text"]
        return None
    finally:
        try:
            ws.close()
        except Exception:                        # noqa: BLE001
            pass


def speakable(answer: str) -> str:
    """Agent A's sentence, made safe and pleasant for speech: arrows read as "to", at most ~300 characters."""
    text = " ".join(answer.replace("→", " to ").split())[:300]
    return escape(text)


def play(query, user_id, conn, allowed, hub):
    """One 'play ...' command. hub is the hub module (connected/send), passed in so tests can fake it."""
    query = " ".join((query or "").split())[:MAX_QUERY]
    if not query:
        return ASK, False
    return _deliver(f"play {query}", user_id, conn, allowed, hub,
                    f"Okay, sending {escape(query)} to the TV. The details are in Telegram.")


ORDINAL_WORDS = {"1": "first", "2": "second", "3": "third", "4": "fourth",
                 "1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth"}


def answer_text(yes=False, no=False, service=None, number=None, ordinal=None):
    """What Agent A's pick_option understands: "yes", "cancel", a service, or an ordinal word."""
    if yes:
        return "yes"
    if no:
        return "cancel"
    if service:
        return " ".join(str(service).split())[:40]
    pick = str(ordinal or number or "").strip().casefold()
    if pick:
        return ORDINAL_WORDS.get(pick, pick)[:20]
    return ""


def reply(text, user_id, conn, allowed, hub):
    """An answer to the question Agent A asked in Telegram ("Netflix or Prime?", "Shall I play it there?")."""
    if not text:
        return REPLY_HELP, False
    return _deliver(text, user_id, conn, allowed, hub, f"Okay, I told the concierge: {escape(text)}.")


VOLUME_TEXT = {"VolumeUpIntent": "volume up", "VolumeDownIntent": "volume down", "MuteIntent": "mute",
               "UnmuteIntent": "unmute", "GetVolumeIntent": "what's the volume?"}
VOLUME_SAID = {"VolumeUpIntent": "Turning it up.", "VolumeDownIntent": "Turning it down.", "MuteIntent": "Muting the TV.",
               "UnmuteIntent": "Unmuting the TV.", "GetVolumeIntent": "Checking. The level is in Telegram."}


def volume_text(intent, number=None):
    """The words Agent A's volume rules understand (concierge/router.py: parse_volume)."""
    n = str(number or "").strip()
    n = n if n.isdigit() and len(n) <= 3 else ""
    if intent == "SetVolumeIntent":
        return f"volume {n}" if n else ""
    text = VOLUME_TEXT.get(intent, "")
    if n and intent in ("VolumeUpIntent", "VolumeDownIntent"):
        text += f" by {min(int(n), 20)}"
    return text


def volume(intent, number, user_id, conn, allowed, hub, open_ws=None):
    text = volume_text(intent, number)
    if not text:
        return "Say a level, for example: volume twenty.", False
    said = f"Setting the volume to {escape(text.split()[-1])}." if intent == "SetVolumeIntent" else VOLUME_SAID[intent]
    return _deliver(text, user_id, conn, allowed, hub, said, open_ws)


QUICK_TEXT = {"PauseTvIntent": "pause", "AMAZON.PauseIntent": "pause", "ResumeTvIntent": "resume",
              "AMAZON.ResumeIntent": "resume", "TvStatusIntent": "is the tv on?"}
QUICK_SAID = {"pause": "Pausing.", "resume": "Resuming.", "is the tv on?": "Checking. The answer is in Telegram."}


def quick(intent, user_id, conn, allowed, hub, open_ws=None):
    """Pause, resume, "is the TV on?": sent, and Agent A's answer spoken when it comes in time."""
    text = QUICK_TEXT[intent]
    return _deliver(text, user_id, conn, allowed, hub, QUICK_SAID[text], open_ws)


def warm(conn, hub) -> bool:
    """Best effort and quiet: the welcome is spoken whatever happens here."""
    if not conn:
        return False
    try:
        return hub.send(conn, WARM) in (200, 202)
    except Exception as e:                       # noqa: BLE001
        print(f"[skill] warm failed {type(e).__name__}: {e}", flush=True)
        return False
