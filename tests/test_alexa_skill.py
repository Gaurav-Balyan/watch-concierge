"""Phase 10e: what the Alexa skill says and sends (skill_logic.py; no Alexa SDK needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "alexa" / "lambda"))
import skill_logic  # noqa: E402

CONN = "Endpoint=https://x.webpubsub.azure.com;AccessKey=k;Version=1.0;"


class FakeHub:
    def __init__(self, online=True, status=202, boom=None):
        self.online, self.status, self.boom, self.sent = online, status, boom, []

    def connected(self, conn):
        if self.boom:
            raise self.boom
        return self.online

    def send(self, conn, text):
        self.sent.append(text)
        return self.status


def test_play_sends_and_confirms():
    hub = FakeHub()
    speech, end = skill_logic.play("  The   Friend 2025 ", "u1", CONN, set(), hub)
    assert hub.sent == ["play The Friend 2025"]
    assert "The Friend 2025" in speech and end


def test_empty_query_asks_again():
    hub = FakeHub()
    assert skill_logic.play("", "u1", CONN, set(), hub) == (skill_logic.ASK, False)
    assert hub.sent == []


def test_offline_home_says_so_and_sends_nothing():
    hub = FakeHub(online=False)
    assert skill_logic.play("x", "u1", CONN, set(), hub) == (skill_logic.OFFLINE, True)
    assert hub.sent == []


def test_allow_list():
    hub = FakeHub()
    assert skill_logic.play("x", "stranger", CONN, {"owner"}, hub)[0] == skill_logic.NOT_ALLOWED
    assert skill_logic.play("x", "owner", CONN, {"owner"}, hub)[1] is True and hub.sent == ["play x"]


def test_not_set_up_and_failures():
    assert skill_logic.play("x", "u", "", set(), FakeHub())[0] == skill_logic.NOT_SET_UP
    assert skill_logic.play("x", "u", CONN, set(), FakeHub(status=401))[0] == skill_logic.FAILED
    assert skill_logic.play("x", "u", CONN, set(), FakeHub(boom=TimeoutError("slow")))[0] == skill_logic.FAILED


def test_long_query_trimmed_and_speech_escaped():
    hub = FakeHub()
    speech, _ = skill_logic.play("Tom & Jerry " + "a" * 300, "u", CONN, set(), hub)
    assert len(hub.sent[0]) <= len("play ") + skill_logic.MAX_QUERY
    assert "Tom &amp; Jerry" in speech and "&amp;" in speech


def test_launch_warm_sends_the_warm_text_and_never_raises():
    hub = FakeHub()
    assert skill_logic.warm(CONN, hub) is True and hub.sent == [skill_logic.WARM]
    assert skill_logic.warm("", FakeHub()) is False

    class Broken(FakeHub):
        def send(self, conn, text):
            raise TimeoutError("slow")
    assert skill_logic.warm(CONN, Broken()) is False


def test_the_warm_text_matches_agent_a():
    from concierge import prewarm
    assert skill_logic.WARM == prewarm.WARM


def test_voice_answers_become_what_agent_a_understands():
    from concierge.workflows import pick_option
    t = skill_logic.answer_text
    assert t(yes=True) == "yes" and t(no=True) == "cancel"
    assert t(service="amazon prime") == "amazon prime" and t(number="2") == "second" and t(ordinal="2nd") == "second"
    assert t() == ""
    options = [{"label": "X (2021) on Netflix", "service": "netflix", "title": "X (2021)", "content_id": "1"},
               {"label": "X (2025) on Prime Video", "service": "prime", "title": "X (2025)", "content_id": "2"}]
    assert pick_option(t(number="2"), options) is options[1]
    assert pick_option(t(service="amazon prime"), options) is options[1]
    assert pick_option(t(no=True), options) == "cancel"
    assert pick_option(t(yes=True), options[:1]) is options[0]


def test_a_voice_answer_is_sent_as_it_is():
    hub = FakeHub()
    speech, end = skill_logic.reply("yes", "u", CONN, set(), hub)
    assert hub.sent == ["yes"] and "yes" in speech and end
    assert skill_logic.reply("", "u", CONN, set(), FakeHub()) == (skill_logic.REPLY_HELP, False)
    assert skill_logic.reply("yes", "u", CONN, set(), FakeHub(online=False))[0] == skill_logic.OFFLINE


def test_the_interaction_model_has_the_answer_intents():
    import json
    model = json.loads((Path(__file__).resolve().parent.parent / "alexa" / "models" / "interaction-model.json")
                       .read_text(encoding="utf-8"))["interactionModel"]["languageModel"]
    names = {i["name"] for i in model["intents"]}
    assert {"PlayIntent", "AnswerIntent", "AMAZON.YesIntent", "AMAZON.NoIntent"} <= names
    assert model["invocationName"] == "home cinema"


def test_volume_intents_become_words_agent_a_routes():
    from concierge import router
    cases = {("VolumeUpIntent", None): "up", ("VolumeUpIntent", "10"): "up", ("VolumeDownIntent", "3"): "down",
             ("SetVolumeIntent", "20"): "set", ("MuteIntent", None): "mute", ("UnmuteIntent", None): "unmute",
             ("GetVolumeIntent", None): "get"}
    for (intent, n), action in cases.items():
        text = skill_logic.volume_text(intent, n)
        r = router.by_rules(text)
        assert r is not None and r.kind == "VOLUME" and r.params["action"] == action, (intent, n, text, r)
    assert skill_logic.volume_text("VolumeUpIntent", "50") == "volume up by 20"     # steps capped at 20
    assert skill_logic.volume_text("SetVolumeIntent", None) == ""


def test_volume_is_sent_and_spoken():
    hub = FakeHub()
    speech, end = skill_logic.volume("SetVolumeIntent", "20", "u", CONN, set(), hub)
    assert hub.sent == ["volume 20"] and "20" in speech and end
    assert skill_logic.volume("SetVolumeIntent", None, "u", CONN, set(), FakeHub())[1] is False



class FakeWs:
    def __init__(self, replies):
        self.replies, self.closed = list(replies), False

    def recv(self, wait):
        if not self.replies:
            raise TimeoutError("no answer")
        r = self.replies.pop(0)
        return r(self) if callable(r) else r

    def close(self):
        self.closed = True


class RoundTripHub(FakeHub):
    """Answers like Agent A: the reply carries the command's id."""
    def __init__(self, answer, **kw):
        super().__init__(**kw)
        self.answer, self.ws, self.cids = answer, None, []

    def client_url(self, conn, user):
        return f"wss://x/{user}"

    def send(self, conn, text, cid=None, reply_to=None):
        self.sent.append(text)
        self.cids.append((cid, reply_to))
        import json as j
        if self.answer is not None:
            self.ws.replies = ['{"id": "someone-else", "text": "no"}', "not json", j.dumps({"id": cid, "text": self.answer})]
        return self.status


def test_a_quick_command_speaks_agent_as_answer():
    hub = RoundTripHub("Volume 30 → 35.")

    def open_ws(url, timeout):
        hub.ws = FakeWs([])
        return hub.ws
    speech, end = skill_logic.volume("VolumeUpIntent", None, "u", CONN, set(), hub, open_ws)
    assert speech == "Volume 30  to  35.".replace("  ", " ") and end
    cid, reply_to = hub.cids[0]
    assert cid == reply_to and cid.startswith("alexa-") and hub.ws.closed


def test_no_answer_in_time_still_confirms():
    hub = RoundTripHub(None)

    def open_ws(url, timeout):
        hub.ws = FakeWs([])
        return hub.ws
    speech, end = skill_logic.quick("PauseTvIntent", "u", CONN, set(), hub, open_ws)
    assert speech == "Pausing." and hub.sent == ["pause"] and hub.ws.closed


def test_quick_intents_become_words_agent_a_routes():
    from concierge import router
    expected = {"pause": "MEDIA", "resume": "MEDIA", "is the tv on?": "STATUS"}
    for intent, text in skill_logic.QUICK_TEXT.items():
        assert router.by_rules(text).kind == expected[text], intent


def test_speech_is_escaped():
    assert skill_logic.speakable("Tom & Jerry → 5") == "Tom &amp; Jerry to 5"
