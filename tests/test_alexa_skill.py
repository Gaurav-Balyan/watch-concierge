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
