"""Phase 10: TV volume. The rules that route it, the safety maths, the sentences, and that a volume command
never closes an open question. No TV: the device tool's maths is a pure function, the workflow is fed results."""
import asyncio

import pytest

from concierge import graph, router, workflows
from servers.device.server import volume_target

ROUTES = [
    ("louder", {"action": "up"}), ("volume up", {"action": "up"}), ("turn it up", {"action": "up"}),
    ("turn up the volume", {"action": "up"}), ("can you make it louder please", {"action": "up"}),
    ("volume up by 10", {"action": "up", "amount": 10}), ("increase the volume", {"action": "up"}),
    ("quieter", {"action": "down"}), ("volume down", {"action": "down"}), ("turn the volume down", {"action": "down"}),
    ("lower the volume", {"action": "down"}), ("make it softer", {"action": "down"}),
    ("volume down by 3", {"action": "down", "amount": 3}),
    ("volume 20", {"action": "set", "amount": 20}), ("set volume to 35", {"action": "set", "amount": 35}),
    ("set the volume to 15%", {"action": "set", "amount": 15}),
    ("mute", {"action": "mute"}), ("mute the tv", {"action": "mute"}), ("unmute", {"action": "unmute"}),
    ("un-mute", {"action": "unmute"}), ("what's the volume?", {"action": "get"}), ("how loud is it", {"action": "get"}),
]
NOT_VOLUME = ["play turn it up", "play louder by the weeknd", "is the tv on?", "play the friend 2025",
              "I love loud action films", "suggest something", "volume of a sphere"]


@pytest.mark.parametrize("line,params", ROUTES)
def test_volume_phrases_route_to_volume(line, params):
    r = router.by_rules(line)
    assert r is not None and r.kind == "VOLUME" and r.params == params, (line, r)


@pytest.mark.parametrize("line", NOT_VOLUME)
def test_other_requests_are_not_volume(line):
    r = router.by_rules(line)
    assert r is None or r.kind != "VOLUME", (line, r)


def test_volume_is_never_a_model_route():
    assert "VOLUME" not in router.ROUTES               # a model guess must never change the volume


def test_the_safety_maths():
    t = lambda a, n, cur: volume_target(a, n, cur, 60, 5)
    assert t("up", 0, 20) == (25, False) and t("up", 10, 20) == (30, False)
    assert t("up", 10, 55) == (60, True)                # capped at the maximum
    assert t("up", 0, 75) == (75, True)                 # already above (set with the remote): never raised, never lowered
    assert t("down", 0, 3) == (0, False) and t("down", 10, 40) == (30, False)
    assert t("set", 90, 20) == (60, True) and t("set", 15, 40) == (15, False)


def test_the_sentences():
    a = workflows.volume_answer
    assert a({"status": "done", "action": "up", "previous": 20, "volume": 25, "max": 60}) == "Volume 20 → 25."
    assert "most I allow (60)" in a({"status": "done", "action": "set", "previous": 20, "volume": 60, "max": 60,
                                     "capped": True})
    assert "already 75" in a({"status": "done", "action": "up", "previous": 75, "volume": 75, "max": 60, "capped": True})
    assert a({"status": "done", "action": "get", "volume": 12, "muted": True}) == "The volume is 12 (muted)."
    assert a({"status": "done", "action": "mute"}) == "Muted."
    assert "simulation" in a({"status": "dry_run", "action": "up", "amount": 0})


def test_tv_off_is_said_plainly(monkeypatch):
    async def fake_volume_call(box, tool, args, trace, who):
        return "TV_OFF: the TV is in standby (Active Standby).", True

    class Box:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
    monkeypatch.setattr(workflows.engine, "McpToolbox", Box)
    monkeypatch.setattr(workflows.engine, "call_traced", fake_volume_call)
    answer = asyncio.run(workflows.volume({"action": "up"}, None))
    assert "TV is off" in answer and "didn't change" in answer


def test_a_volume_command_keeps_the_open_question(monkeypatch):
    async def question(thread):
        return {"text": "Netflix or Prime?", "options": [{"label": "X on Netflix"}]}

    async def must_not_run(*a, **k):
        raise AssertionError("the graph must not run: the question stays open")

    async def fake_volume(params, trace):
        return f"volume {params['action']}"
    monkeypatch.setattr(graph, "open_question", question)
    monkeypatch.setattr(graph, "run_durable", must_not_run)
    monkeypatch.setattr(graph.workflows, "volume", fake_volume)
    assert asyncio.run(graph.chat_turn("louder", "thread-1")) == ("volume up", "thread-1")


# ---------------------------------------------------------------- pause / resume
MEDIA = [("pause", "pause"), ("pause the movie", "pause"), ("can you pause it please", "pause"), ("hold on", "pause"),
         ("resume", "play"), ("continue", "play"), ("unpause", "play"), ("play", "play"), ("keep playing", "play"),
         ("continue watching", "play")]


@pytest.mark.parametrize("line,action", MEDIA)
def test_pause_and_resume_route_to_media(line, action):
    r = router.by_rules(line)
    assert r is not None and r.kind == "MEDIA" and r.params == {"action": action}, (line, r)


def test_play_with_a_title_or_play_it_is_not_resume():
    assert router.by_rules("play the friend").kind == "PLAY"
    r = router.by_rules("play it")
    assert r is None or r.kind != "MEDIA"            # "play it" answers an open question ("yes, that one")
    assert "MEDIA" not in router.ROUTES


def test_media_sentences():
    assert workflows.media_answer({"status": "sent", "action": "pause"}) == "Paused."
    assert workflows.media_answer({"status": "sent", "action": "play"}) == "Resumed."
    assert "simulation" in workflows.media_answer({"status": "dry_run", "action": "pause"})
