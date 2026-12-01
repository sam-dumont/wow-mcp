"""The analysis lanes (wowstats.analysis.lanes): ten questions, their facts
measured in code, served one at a time, cited by id (owner, 2026-12-01:
"one smaller prompt for each lane and then aggregate them", and "why is it
stopping?").

On the demo (tests/degraded.py): a whole run through the tools in one chat,
each lane's brief at most 8 KB; a fact cited by id, its numbers and its
caveat filled by the server; a lane whose facts fail is one line and the
run goes on; the required addons alone still give every lane. And no text a
model reads tells it to stop or to go on in a new chat."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests import degraded as D
from wowstats import analysis
from wowstats.analysis import auto, drive, lanes, passes, prep
from wowstats.mcp import prompts, tools

ROOT = Path(__file__).resolve().parents[2]
LANE_MAX = 8000  # bytes of one lane's brief, as JSON (the acceptance bound)
RUN_MAX = 150_000  # bytes of every tool result of a whole run


class FakeStore:
    vl_url, vl_archive_url, logs_filter, hot_days, stream = "http://unused", "", "feed:wow-*", 89, "feed:wow-*"


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    """The analysis tools on a demo scenario's rows: call(name, args)."""
    def on(scenario: str = "full", short: bool = False):
        rows = D.rows_for(scenario, short)
        monkeypatch.setattr(prep, "query", lambda store, stream, char: [dict(r) for r in rows])
        monkeypatch.setattr(analysis, "other_players", lambda store, stream, char: set())
        drive._WS.clear()
        env = {"ANALYSIS_STATE_DIR": str(tmp_path / scenario), "KB_GAME_TABLES": "off", "VL_URL": "http://unused"}
        for k, v in env.items():
            monkeypatch.setenv(k, v)

        def call(name, args):
            return tools.call(tools.Ctx(store=FakeStore(), default_char=D.CHAR), name, {"char": D.CHAR, **args})
        return env, call
    return on


def size(x) -> int:
    return len(json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str))


def first_cell(f: dict) -> tuple[str, str]:
    """A placeholder on a fact's first column with a value, and its format."""
    row = dict(zip(f["columns"], f["rows"][0], strict=True))  # the brief's rows are lists under `columns`
    col = next(c for c in f["columns"] if row.get(c) is not None and c != "caveat")
    unit = f["units"].get(col)
    return col, ":dur" if unit == "seconds" else ""


def test_a_whole_run_on_the_demo_fits_one_chat(demo):
    """A scripted model: the brief, then per lane one query and one finding
    on each of its known facts, the hand-in, then the synthesis. Every lane's
    brief stays under LANE_MAX, every tool result together under RUN_MAX
    (54 calls and 344 KB were three lanes of the old passes, 2026-11-29)."""
    env, call = demo()
    calls, total, lane_sizes = 0, 0, {}

    def go(name, args):
        nonlocal calls, total
        out = call(name, args)
        calls += 1
        total += size(out)
        return out

    out = go("analysis_brief", {})
    assert [x.split(":")[0] for x in out["lanes"]] != list(lanes.LANE_IDS)  # ordered by the hours at stake
    assert sorted(x.split(":")[0] for x in out["lanes"]) == sorted(lanes.LANE_IDS)
    kept = []
    while out["next"]["pass"] == "lane":
        lane = out["lane"]
        lane_sizes[lane["lane"]] = size(lane)
        known = [f for f in lane["facts"] if "unknown" not in f]
        if known and known[0].get("query"):
            go("query_metric", json.loads(known[0]["query"]))
        keys = []
        for f in known:
            col, fmt = first_cell(f)
            got = go("propose_finding", {"finding": {
                "key": f["id"].replace(".", "-").replace("_", "-"), "title": f"{col} here",
                "claim": f"{col} is {{{col}{fmt}}} here.", "fact": f["id"], "relevance": 2, "action": None}})
            assert got["stored"], (f["id"], got)
            keys.append(got["finding"]["key"])
        kept += keys
        out = go("analysis_submit", {"pass": "lane", "answer": {"lane": lane["lane"], "read": "r", "findings": keys}})
        assert out["accepted"], out
    assert len(lane_sizes) == len(lanes.LANES) and max(lane_sizes.values()) <= LANE_MAX, lane_sizes
    agg = out["synthesis"]
    assert {x["lane"] for x in agg["lanes"]} == set(lanes.LANE_IDS) and not any("error" in x for x in agg["lanes"])
    done = go("analysis_submit", {"pass": "synthesis", "answer": {"keep": kept, "drop": [], "nudges": [],
                                                                  "patterns": [], "clashes": []}})
    assert done["accepted"] and set(done["kept"]) == set(kept) and done["next"]["pass"] == "done"
    assert total <= RUN_MAX, (calls, total)


def test_a_finding_cites_a_fact_and_the_server_fills_its_numbers_and_its_caveat(demo):
    """The model types no number: `expect` is the fact's, the claim says the
    row's caveat (a kill speed with its like-for-like index or why there is
    none, and its mix). An unknown id is refused with the ids to cite."""
    env, call = demo()
    call("analysis_brief", {})
    run = drive._load_run(env, D.CHAR)
    by = lanes.facts_of(run["pack"])
    f = by["kill_speed.by_level"]
    got = call("propose_finding", {"finding": {
        "key": "speed-now", "title": "Level {level}", "claim": "At level {level}: {s_per_kill} s a kill.",
        "fact": "kill_speed.by_level", "relevance": 2, "action": None}})
    assert got["stored"], got
    row = f["rows"][0]
    text = got["finding"]["text"]
    assert text.startswith(f"At level {row['level']}: ") and row["caveat"] in text
    assert "mix: " in text and ("like for like: index" in text or "no like-for-like index: " in text)
    kept = analysis.load_state(env, D.CHAR)["findings"]["speed-now"]
    assert kept["engine"] == "fact" and kept["sql"] == "fact:kill_speed.by_level"
    assert kept["expect"] == {"level": row["level"], "s_per_kill": row["s_per_kill"]}
    # An id no lane has: refused, with the ids the open lane has.
    bad = call("propose_finding", {"finding": {"key": "x", "title": "t", "claim": "{n}.", "fact": "speed.now",
                                               "relevance": 1, "action": None}})
    open_lane = drive.next_for(env, D.CHAR)["lane"]
    ids = [x["id"] for x in drive._pack_lane(run, open_lane)["facts"]]
    assert not bad["stored"] and bad["why"] == (
        f"no fact 'speed.now' in this run: cite one of {', '.join(ids)} (the ids in the lane's facts), or give "
        "metric_query or sql for what no fact holds")
    # A fact that is unknown has nothing to cite.
    unknown = next(k for k, x in by.items() if "unknown" in x)
    none = call("propose_finding", {"finding": {"key": "y", "title": "t", "claim": "{n}.", "fact": unknown,
                                                "relevance": 1, "action": None}})
    assert not none["stored"] and none["why"].startswith(f"fact {unknown} is unknown (")
    # A typed number is refused as anywhere else.
    typed = call("propose_finding", {"finding": {"key": "typed-speed", "title": "t", "claim": "You took 13 s a kill.",
                                                 "fact": "kill_speed.by_level", "relevance": 1, "action": None}})
    assert not typed["stored"] and "neither a placeholder" in typed["why"]


def test_a_fact_finding_is_rechecked_on_the_night_s_facts(demo):
    """The nightly recheck runs a fact finding on that night's facts
    (lanes.Runner over a pack of the night's build): it holds and is
    rendered again, its caveat with it."""
    env, call = demo()
    call("analysis_brief", {})
    assert call("propose_finding", {"finding": {
        "key": "dead-time", "title": "Dead time", "claim": "You spent {dead_s:dur} dead.",
        "fact": "deaths.summary", "relevance": 2, "action": None}})["stored"]
    out = analysis.run(env, D.CHAR, rows=D.rows_for("full"), players=set())  # the workspace's own KB
    night = out["runs"][-1]
    assert night["kind"] == "recheck" and night["still"] == 1 and night["faded"] == 0
    assert out["findings"]["dead-time"]["text"].startswith("You spent ")


def test_a_lane_that_fails_is_one_line_and_the_run_goes_on(demo, monkeypatch):
    env, call = demo()

    def broken(ask, ctx):
        raise RuntimeError("the gear advice is gone")

    monkeypatch.setitem(lanes.COMPUTE, "gear", broken)
    b = call("analysis_brief", {})
    assert b["failed_lanes"] == ["gear: its facts couldn't be computed: RuntimeError: the gear advice is gone"]
    assert "gear: Gear (handed in)" in b["lanes"]
    out = b
    while out["next"]["pass"] == "lane":
        assert out["lane"]["lane"] != "gear"
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                  "findings": []}})
    gear = next(x for x in out["synthesis"]["lanes"] if x["lane"] == "gear")
    assert gear == {"lane": "gear", "title": "Gear",
                    "error": "its facts couldn't be computed: RuntimeError: the gear advice is gone"}


def test_the_required_addons_alone_give_every_lane(demo):
    """Polestar and its Recorder alone (tests/degraded.py required-only): no
    lane fails, a fact whose source is missing says why, and the run ends."""
    env, call = demo("required-only")
    out = call("analysis_brief", {})
    assert "failed_lanes" not in out
    while out["next"]["pass"] == "lane":
        for f in out["lane"]["facts"]:
            assert "unknown" not in f or f["unknown"].strip(), f
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                  "findings": []}})
    assert not any("error" in x for x in out["synthesis"]["lanes"])
    done = call("analysis_submit", {"pass": "synthesis", "answer": {"keep": [], "drop": [], "nudges": [],
                                                                    "patterns": [], "clashes": []}})
    assert done["accepted"]


@pytest.mark.parametrize("scenario", sorted(D.SHORT_SCENARIOS))
def test_every_degraded_scenario_computes_every_lane(scenario):
    """The degraded scenarios on the short history (about a second each):
    every lane's facts compute, each fact known with its rows or unknown with
    why, and each lane's brief fits LANE_MAX."""
    db = prep.build(D.rows_for(scenario, short=True), D.CHAR, prep_reference())
    p = lanes.pack(db)
    assert [ln["id"] for ln in p["lanes"]] and {ln["id"] for ln in p["lanes"]} == set(lanes.LANE_IDS)
    for ln in p["lanes"]:
        assert "error" not in ln, (scenario, ln)
        assert size([lanes.compact(f) for f in ln["facts"]]) <= LANE_MAX
        for f in ln["facts"]:
            assert ("unknown" in f and f["unknown"]) or f["rows"], (scenario, f["id"])


def prep_reference():
    from wowstats.mcp import route

    return route.reference()


def test_lanes_go_by_the_hours_at_stake_and_the_others_keep_their_place():
    got = lanes.order([{"id": "a", "stake_s": 10}, {"id": "b"}, {"id": "c", "stake_s": 30}, {"id": "d", "stake_s": 20},
                       {"id": "e"}])
    assert [x["id"] for x in got] == ["c", "b", "d", "a", "e"]


def test_a_drop_s_odds_say_the_runs_and_the_chance_of_none():
    """1 / p rounded (gear.runs_for), and (1 - p) ** runs: worked by hand."""
    assert lanes._odds(36.36, 11) == {"drop_chance_pct": 36.36, "drop_kills_seen": 11, "runs_on_average": 3,
                                      "none_after_those_runs_pct": 25.8}
    assert lanes._odds(100, 4)["none_after_those_runs_pct"] is None
    assert lanes._odds(None, None)["runs_on_average"] is None


# A phrase that hands the model a way out of the run: "stop after a handed-in
# lane", "say continue works in a new chat", "if the chat runs long".
STOP = re.compile(r"new chat|\"continue\"|continue (works|in)|stop (after|when|here|and say)|chat runs long|"
                  r"step 4 doesn't apply", re.I)


def test_nothing_tells_the_model_to_stop_or_to_go_on_in_a_new_chat():
    texts = {"prompt": prompts.analyse_text(D.CHAR, "be quick"), "system": auto.SYSTEM,
             "unattended": auto.UNATTENDED, "intro": passes.INTRO, "procedure": passes.PROCEDURE,
             "rules": passes.FINDING_RULES, "lane": passes.LANE_TASK, "synthesis": passes.SYNTH_TASK}
    for p in (ROOT / "wowstats" / "mcp" / "skills").glob("*/SKILL.md"):
        texts[str(p.relative_to(ROOT))] = p.read_text(encoding="utf-8")
    for t in tools.TOOLS:
        texts[f"tool {t.name}"] = t.description + json.dumps(t.input_schema)
    said = {k: m.group(0) for k, v in texts.items() if (m := STOP.search(v))}
    assert said == {}


def test_a_finding_about_a_level_left_is_an_observation(demo):
    """Coordinator, 2026-12-01: a level 28 finding told a level 45 character
    "when a level drags...". A finding on route.levels rows of levels the
    character has left is kept as an observation, its action dropped, and
    the judge says so; the page reads it the same way at any later level."""
    env, call = demo()
    call("analysis_brief", {})
    run = drive._load_run(env, D.CHAR)
    now = run["pack"]["level"]
    row = lanes.facts_of(run["pack"])["route.levels"]["rows"][0]
    assert row["level"] < now
    got = call("propose_finding", {"finding": {
        "key": "slow-level", "title": "Level {level} ran over the route", "claim": "It took {played_s:dur}.",
        "fact": "route.levels", "relevance": 2,
        "action": {"do": "Follow the guide in order", "where": "your next zone", "blocked_by": "",
                   "next_step": "Open the guide"}}})
    assert got["stored"] and got["finding"]["action"] is None
    assert got["kept_as"].startswith(f"an observation: about level {row['level']}, which the character has left "
                                     f"(level {now} now)")
    # Read back: no to-do, and why.
    assert analysis.load_state(env, D.CHAR)["findings"]["slow-level"]["observation"]
    # One kept as a to-do on a level the character was at then, read once it has left it: an observation too.
    st = analysis.load_state(env, D.CHAR)
    st["findings"]["slow-level"]["action"] = {"do": "x", "where": "y", "blocked_by": "", "next_step": "z"}
    st["level"] = now
    analysis.save_state(env, D.CHAR, st)
    f = next(x for x in analysis.answer(env, D.CHAR)["findings"] if x["key"] == "slow-level")
    assert f["action"] is None and f["past"].startswith(f"about level {row['level']}")
    # A finding on the character's own level stays a to-do.
    assert lanes.past("route.levels", [{"level": now}], now) is None
    assert lanes.past("dungeons.vs_questing", [{"level": 3}], now) is None


def test_a_finding_to_revalidate_is_held_in_the_players_words(demo):
    """The page's and play_analysis' finding marked to revalidate: `held`
    says so in plain words; the version tags stay in revalidate.why."""
    env, call = demo()
    call("analysis_brief", {})
    assert call("propose_finding", {"finding": {
        "key": "dead-time", "title": "Dead time", "claim": "You spent {dead_s:dur} dead.",
        "fact": "deaths.summary", "relevance": 2, "action": None}})["stored"]
    st = analysis.load_state(env, D.CHAR)
    st["findings"]["dead-time"]["revalidate"] = {"since": "2026-11-20", "why": ["prep version 13 -> 33"]}
    analysis.save_state(env, D.CHAR, st)
    f = analysis.answer(env, D.CHAR)["findings"][0]
    assert f["held"] == analysis.HELD and "version" not in f["held"] and "->" not in f["held"]
    assert f["revalidate"]["why"] == ["prep version 13 -> 33"]
