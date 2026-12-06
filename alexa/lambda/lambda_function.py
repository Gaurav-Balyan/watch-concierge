"""
Alexa-hosted skill "home cinema" (Phase 10e). Alexa turns speech into PlayIntent{query}; this posts
"play <query>" to Agent A through the free Azure Web PubSub hub (hub.py) and answers at once. The answer itself
(what is playing, or a question back) arrives in Telegram, from Agent A at home.

Files in the console's Code tab (folder lambda/): lambda_function.py, skill_logic.py, hub.py, config.py,
requirements.txt. config.py holds the hub connection string and is NOT in git (see alexa/README.md).
"""
import ask_sdk_core.utils as ask_utils
from ask_sdk_core.dispatch_components import AbstractExceptionHandler, AbstractRequestHandler
from ask_sdk_core.skill_builder import SkillBuilder

import hub
import skill_logic


def open_ws(url, timeout):
    """A WebSocket for waiting on Agent A's answer (quick commands). websocket-client: see requirements.txt."""
    import websocket                              # websocket-client
    ws = websocket.create_connection(url, timeout=timeout)

    class Conn:
        def recv(self, wait):
            ws.settimeout(wait)
            return ws.recv()

        def close(self):
            ws.close()
    return Conn()

try:
    import config
except ImportError:                              # not set up yet: the skill says so instead of crashing
    config = None

CONN = getattr(config, "HUB_CONNECTION_STRING", "") if config else ""
ALLOWED = set(getattr(config, "ALLOWED_USER_IDS", ()) or ()) if config else set()


def _say(handler_input, speech, end=True):
    rb = handler_input.response_builder.speak(speech)
    if not end:
        rb.ask(speech)
    return rb.set_should_end_session(end).response


class Launch(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return ask_utils.is_request_type("LaunchRequest")(handler_input)

    def handle(self, handler_input):
        skill_logic.warm(CONN, hub)              # the TV and Agent B start waking while you say the title
        return _say(handler_input, skill_logic.WELCOME, end=False)


class Play(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return ask_utils.is_intent_name("PlayIntent")(handler_input)

    def handle(self, handler_input):
        query = ask_utils.get_slot_value(handler_input, "query")
        user_id = handler_input.request_envelope.context.system.user.user_id
        speech, end = skill_logic.play(query, user_id, CONN, ALLOWED, hub)
        return _say(handler_input, speech, end)


class Reply(AbstractRequestHandler):
    """Answers to Agent A's open question: "yes", "no", "on Prime", "number two", "the second one"."""
    def can_handle(self, handler_input):
        return (ask_utils.is_intent_name("AMAZON.YesIntent")(handler_input)
                or ask_utils.is_intent_name("AMAZON.NoIntent")(handler_input)
                or ask_utils.is_intent_name("AnswerIntent")(handler_input))

    def handle(self, handler_input):
        slot = lambda name: (ask_utils.get_slot_value(handler_input, name)
                             if ask_utils.is_intent_name("AnswerIntent")(handler_input) else None)
        text = skill_logic.answer_text(yes=ask_utils.is_intent_name("AMAZON.YesIntent")(handler_input),
                                       no=ask_utils.is_intent_name("AMAZON.NoIntent")(handler_input),
                                       service=slot("service"), number=slot("number"), ordinal=slot("ordinal"))
        user_id = handler_input.request_envelope.context.system.user.user_id
        speech, end = skill_logic.reply(text, user_id, CONN, ALLOWED, hub)
        return _say(handler_input, speech, end)


class Volume(AbstractRequestHandler):
    """'louder', 'quieter', 'volume twenty', 'mute', 'unmute', 'what is the volume'."""
    def can_handle(self, handler_input):
        return any(ask_utils.is_intent_name(n)(handler_input) for n in (*skill_logic.VOLUME_TEXT, "SetVolumeIntent"))

    def handle(self, handler_input):
        intent = handler_input.request_envelope.request.intent.name
        number = ask_utils.get_slot_value(handler_input, "number") if intent in (
            "SetVolumeIntent", "VolumeUpIntent", "VolumeDownIntent") else None
        user_id = handler_input.request_envelope.context.system.user.user_id
        speech, end = skill_logic.volume(intent, number, user_id, CONN, ALLOWED, hub, open_ws)
        return _say(handler_input, speech, end)


class Quick(AbstractRequestHandler):
    """'pause', 'resume', 'is the tv on': Agent A's answer is spoken when it comes within a few seconds."""
    def can_handle(self, handler_input):
        return any(ask_utils.is_intent_name(n)(handler_input) for n in skill_logic.QUICK_TEXT)

    def handle(self, handler_input):
        intent = handler_input.request_envelope.request.intent.name
        user_id = handler_input.request_envelope.context.system.user.user_id
        speech, end = skill_logic.quick(intent, user_id, CONN, ALLOWED, hub, open_ws)
        return _say(handler_input, speech, end)


class Help(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return ask_utils.is_intent_name("AMAZON.HelpIntent")(handler_input)

    def handle(self, handler_input):
        return _say(handler_input, skill_logic.HELP, end=False)


class Fallback(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return ask_utils.is_intent_name("AMAZON.FallbackIntent")(handler_input)

    def handle(self, handler_input):
        return _say(handler_input, "Say play, and then a title. " + skill_logic.ASK, end=False)


class Stop(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return (ask_utils.is_intent_name("AMAZON.CancelIntent")(handler_input)
                or ask_utils.is_intent_name("AMAZON.StopIntent")(handler_input)
                or ask_utils.is_intent_name("AMAZON.NavigateHomeIntent")(handler_input))

    def handle(self, handler_input):
        return _say(handler_input, skill_logic.BYE)


class SessionEnded(AbstractRequestHandler):
    def can_handle(self, handler_input):
        return ask_utils.is_request_type("SessionEndedRequest")(handler_input)

    def handle(self, handler_input):
        return handler_input.response_builder.response


class Errors(AbstractExceptionHandler):
    def can_handle(self, handler_input, exception):
        return True

    def handle(self, handler_input, exception):
        print(f"[skill] error {type(exception).__name__}: {exception}", flush=True)
        return _say(handler_input, skill_logic.FAILED)


sb = SkillBuilder()
for h in (Launch(), Play(), Reply(), Volume(), Quick(), Help(), Fallback(), Stop(), SessionEnded()):
    sb.add_request_handler(h)
sb.add_exception_handler(Errors())
lambda_handler = sb.lambda_handler()
