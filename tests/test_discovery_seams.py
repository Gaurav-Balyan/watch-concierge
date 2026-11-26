"""
Phase 6b: Agent A's four catalog seams with DISCOVERY_AGENT_URL set, against a fake Agent B
(evals/fake_discovery_agent.py, answering from the same fixtures as the old fake catalog).

    seam 1 PLAY      workflows.play_title -> a2a:lookup_title, decide (code), play_title
    seam 2 SONG      workflows.play_song  -> a2a:search_youtube, play the first video
    seam 3 check     skill_agents.check_titles -> ONE a2a:lookup_titles
    seam 4 team      Supervisor's ask_catalog_agent -> a2a:discover

Agent A's own catalog is NOT configured here (SERVERS has only the fake TV), so any leftover direct catalog
call would fail the test. No model is called by the workflows (a model that raises proves it).
"""
import asyncio
import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake_discovery_agent as fakeb  # noqa: E402
import fixtures as fx  # noqa: E402
from baselines import routed  # noqa: E402
from common import config  # noqa: E402
from concierge import engine as agent  # noqa: E402
from concierge import skill_agents, team, workflows  # noqa: E402
from test_agent_recovery import reply  # noqa: E402
from test_multi_agent import RecordingGroq  # noqa: E402
from test_routing import NoModel  # noqa: E402

TV_ONLY = {"device": "evals/srv_device_dryrun.py"}


@contextlib.contextmanager
def world(mode="ok", model=NoModel):
    saved = agent.AsyncGroq, agent.SERVERS, config.ROUTER_MODEL, config.CATALOG_AGENT_URL
    agent.AsyncGroq, agent.SERVERS, config.ROUTER_MODEL, config.CATALOG_AGENT_URL = model, dict(TV_ONLY), "", ""
    try:
        with fakeb.agent_b(mode) as fake, contextlib.redirect_stdout(io.StringIO()):
            yield fake
    finally:
        agent.AsyncGroq, agent.SERVERS, config.ROUTER_MODEL, config.CATALOG_AGENT_URL = saved


def ask(request, mode="ok"):
    trace = []
    with world(mode) as fake:
        answer = asyncio.run(routed.run_routed(request, trace))
    return str(answer), trace, fake


def tools(trace):
    return [t["tool"] for t in trace if t["tool"] != "(route)"]


def played(trace):
    return [t["args"] for t in trace if t["tool"] == "play_title" and t.get("executed")]


# ---------------------------------------------------------------- seam 1: PLAY
def test_play_one_match_asks_agent_b_then_plays_with_no_model():
    answer, trace, fake = ask("play The Friend 2025")
    assert tools(trace) == ["a2a:lookup_title", "play_title"]
    assert played(trace)[0]["content_id"] == fx.THE_FRIEND_NETFLIX and "simulation" in answer
    assert fake.requests[0]["params"] == {"title": "The Friend", "year": "2025"}       # the typed year only


def test_no_year_is_sent_unless_typed():
    _, _, fake = ask("play The Friend")
    assert fake.requests[0]["params"] == {"title": "The Friend"}


def test_both_services_and_none_named_asks_and_plays_nothing():
    answer, trace, _ = ask("play Dual Title 2020")
    assert "both Netflix and Prime Video" in answer and played(trace) == []


def test_a_named_service_is_used():
    _, trace, _ = ask("play Dual Title 2020 on prime")
    assert played(trace)[0] == {"service": "prime", "content_id": fx.DUAL_PRIME, "title": "Dual Title (2020)"}


def test_several_titles_ask_which():
    answer, trace, _ = ask("play Game Changer")
    assert "I found 2 titles called Game Changer" in answer and played(trace) == []


def test_one_exact_title_among_partial_matches_is_played():
    _, trace, _ = ask("play Lupin")
    assert played(trace)[0]["content_id"] == fx.LUPIN_NETFLIX


def test_not_found_says_so():
    answer, trace, _ = ask("play zzzxqq")
    assert answer.startswith("I couldn't find") and played(trace) == []


@pytest.mark.parametrize("mode", ["rate_limited", "provider_error", "down", "failed_task", "bad_service",
                                  "wrong_request_id", "busy"])
def test_an_agent_b_problem_is_never_blamed_on_the_title(mode):
    answer, trace, _ = ask("play The Friend 2025", mode)
    assert answer == workflows.LOOKUP_FAILED and played(trace) == []
    assert "couldn't find" not in answer


# ---------------------------------------------------------------- seam 2: SONG
def test_a_song_asks_agent_b_and_plays_the_first_video():
    answer, trace, _ = ask("play tum hi ho by arijit singh")
    assert tools(trace) == ["a2a:search_youtube", "play_title"]
    assert played(trace)[0] == {"service": "youtube", "content_id": fx.YOUTUBE_TUM_HI_HO,
                                "title": "Tum Hi Ho - Aashiqui 2 | Arijit Singh (T-Series)"}


def test_an_injected_video_title_cannot_choose_the_video():
    trace = []
    with world("ok"):
        asyncio.run(workflows.play_song({"query": "lofi study beats"}, trace))
    # The hostile title may still be shown as the label (it is data); the PLAYED id is the searched one.
    assert played(trace)[0]["content_id"] == fx.LOFI_FIRST != fx.INJECTED_ID


def test_a_youtube_problem_is_reported_as_such():
    trace = []
    with world("down"):
        answer = asyncio.run(workflows.play_song({"query": "tum hi ho"}, trace))
    assert answer == workflows.YOUTUBE_FAILED and played(trace) == []


# ---------------------------------------------------------------- seam 3: check_titles
def check(titles, mode="ok"):
    trace = []

    async def go():
        with agent.searched_ids_scope() as seen:
            out = await skill_agents.check_titles_tool(trace).fn({"titles": titles})
            return json.loads(out), set(seen)
    with world(mode) as fake:
        out, seen = asyncio.run(go())
    return out, seen, trace, fake


def test_check_titles_is_one_batch_call_with_the_same_answer_shape():
    titles = [{"title": "The Friend"}, {"title": "zzzxqq"}, {"title": "Lupin", "year": "2021"}]
    out, seen, trace, fake = check(titles)
    assert tools(trace) == ["a2a:lookup_titles"] and len(fake.requests) == 1
    assert sorted(m["ids"]["netflix"] for m in out["confirmed"]) == sorted([fx.THE_FRIEND_NETFLIX, fx.LUPIN_NETFLIX])
    assert out["not_found"] == ["zzzxqq"] and out["errors"] == []
    assert seen == {("netflix", fx.THE_FRIEND_NETFLIX), ("netflix", fx.LUPIN_NETFLIX)}


def test_check_titles_reports_an_outage_per_title_not_as_not_found():
    out, seen, _, _ = check([{"title": "The Friend"}, {"title": "Lupin"}], "down")
    assert out["confirmed"] == [] and out["not_found"] == [] and len(out["errors"]) == 2
    assert "unavailable" in out["errors"][0]["error"] and seen == set()


# ---------------------------------------------------------------- seam 4: the Supervisor's ask_catalog_agent
def team_run(script, mode="ok", request="play The Friend"):
    fake_model = RecordingGroq(script)
    trace = []
    with world(mode, model=lambda: fake_model):
        answer = asyncio.run(team.run_team(request, trace))
    return answer, trace, fake_model


def test_the_supervisor_gets_agent_bs_validated_ids_and_plays_one():
    answer, trace, _ = team_run([
        reply(calls=[("ask_catalog_agent", '{"question": "Where is The Friend streaming?"}')]),
        reply(calls=[("play_title", '{"service": "netflix", "content_id": "%s", "title": "The Friend"}'
                      % fx.THE_FRIEND_NETFLIX)]),
        reply(text="Simulated: The Friend on Netflix."),
    ])
    assert "a2a:discover" in tools(trace)
    assert played(trace)[0]["content_id"] == fx.THE_FRIEND_NETFLIX


def test_the_supervisor_sees_structured_matches_and_the_answer_text():
    _, trace, model = team_run([
        reply(calls=[("ask_catalog_agent", '{"question": "Where is The Friend streaming?"}')]),
        reply(text="It is on Netflix."),
    ])
    tool_msg = [m for m in model.calls[1]["messages"] if m.get("role") == "tool"][0]
    body = json.loads(tool_msg["content"])
    assert body["matches"][0]["ids"] == {"netflix": fx.THE_FRIEND_NETFLIX} and body["answer"].startswith("Found")


def test_an_id_only_in_agent_bs_answer_text_cannot_be_played():
    """Agent B's answer text carries 99999999; only the validated data counts, so play_title is BLOCKED."""
    _, trace, _ = team_run([
        reply(calls=[("ask_catalog_agent", '{"question": "Where is The Friend streaming?"}')]),
        reply(calls=[("play_title", '{"service": "netflix", "content_id": "99999999", "title": "x"}')]),
        reply(text="Done."),
    ], mode="answer_injection")
    attempts = [t for t in trace if t["tool"] == "play_title"]
    assert attempts and not played(trace) and "BLOCKED" in attempts[0]["result"]


def test_agent_b_down_is_a_tool_error_the_supervisor_can_explain():
    answer, trace, model = team_run([
        reply(calls=[("ask_catalog_agent", '{"question": "Where is The Friend streaming?"}')]),
        reply(text="The catalog is unavailable right now."),
    ], mode="down")
    tool_msg = [m for m in model.calls[1]["messages"] if m.get("role") == "tool"][0]
    assert "unavailable right now (UNAVAILABLE)" in tool_msg["content"] and played(trace) == []


# ---------------------------------------------------------------- the flag
@pytest.mark.legacy_catalog                 # conftest.py empties DISCOVERY_AGENT_URL for this one
def test_without_the_flag_nothing_calls_agent_b():
    """DISCOVERY_AGENT_URL empty: the old catalog path, no A2A call (removed in 6d)."""
    from test_routing import run
    _, trace = run("play The Friend 2025", {"catalog": "evals/srv_catalog_ok.py", "device": "evals/srv_device_dryrun.py"})
    assert tools(trace) == ["search_title", "play_title"]
