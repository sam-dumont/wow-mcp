"""The analysis lanes (wow_forever_coach.analysis.lanes): ten questions, their facts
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
import warnings
from pathlib import Path

import pytest

from tests import degraded as D
from wow_forever_coach.analysis import drive, lanes, passes, prep, runner, served, statefiles
from wow_forever_coach.mcp import auto, prompts, tools

ROOT = Path(__file__).resolve().parents[2]
# Bytes of one lane's brief, as JSON: the text one lane sends a model. Owner's
# decision, 2026-12-02; 6,826 at most on the demo that day.
LANE_MAX = 8000
# Bytes of every tool result of a whole run: the text one analysis sends a
# model in all. Owner's decision, 2026-12-02: 150,000 (117,205 in 41 calls on
# the demo that day, against 344 KB for three lanes of the old passes).
# Raised by the owner on 2026-12-07, when the KB's facts went into the brief
# (138,799-149,267 on the demo): fail past 200,000, warn past 175,000.
RUN_MAX = 200_000
RUN_WARN = 175_000


class FakeStore:
    vl_url, vl_archive_url, logs_filter, hot_days, stream = "http://unused", "", "feed:wow-*", 89, "feed:wow-*"


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    """The analysis tools on a demo scenario's rows: call(name, args)."""
    def on(scenario: str = "full", short: bool = False):
        rows = D.rows_for(scenario, short)
        monkeypatch.setattr(prep, "query", lambda store, stream, char: [dict(r) for r in rows])
        monkeypatch.setattr(runner, "other_players", lambda store, stream, char: set())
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
    assert out["lanes"][0].startswith("kill_speed:")  # first, then by the hours at stake
    assert sorted(x.split(":")[0] for x in out["lanes"]) == sorted(lanes.LANE_IDS)
    # The research facts on the character's subjects, paged apart from the start: a model reads them all.
    for page in range(1, ((out.get("kb_facts") or {}).get("pages") or 0) + 1):
        go("analysis_brief", {"section": "kb_facts", "page": page})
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
    if total > RUN_WARN:
        # A GitHub Actions annotation (shown on the run and the PR) and a pytest warning locally.
        print(f"::warning title=Analysis run size::{total:,} bytes in {calls} calls, past the "
              f"{RUN_WARN:,} warning (fails past {RUN_MAX:,})")
        warnings.warn(f"analysis run is {total:,} bytes, past the {RUN_WARN:,} warning", stacklevel=1)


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
        "key": "speed-now", "title": "Level {level}",
        "claim": "At level {level}: {s_per_kill} s a kill, {rows[1].s_per_kill} s at {rows[1].level}.",
        "fact": "kill_speed.by_level", "relevance": 2, "action": None}})
    assert got["stored"], got
    row = f["rows"][0]
    text = got["finding"]["text"]
    # The caveat in the player's words, once though two rows are cited (a review): no internal mix line.
    assert text.startswith(f"At level {row['level']}: ") and text.count(row["caveat"]) == 1
    assert f["rows"][1]["caveat"] == row["caveat"] or f["rows"][1]["caveat"] not in text
    assert "mix: " not in text and ("like for like" in text or "no like-for-like comparison" in text)
    # The whole mix stays in the fact, for the model, without the fights its row says already.
    assert row["mix"] and not row["mix"].startswith(f"{row['fights']} fights")
    kept = statefiles.load_state(env, D.CHAR)["findings"]["speed-now"]
    assert kept["engine"] == "fact" and kept["sql"] == "fact:kill_speed.by_level"
    assert kept["expect"] == {"level": row["level"], "s_per_kill": row["s_per_kill"]}
    # An id no lane has: refused, with the ids the open lane has.
    bad = call("propose_finding", {"finding": {"key": "x", "title": "t", "claim": "{n}.", "fact": "speed.now",
                                               "relevance": 1, "action": None}})
    open_lane = drive.next_step(drive._load_run(env, D.CHAR))["lane"]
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
    out = runner.run(env, D.CHAR, rows=D.rows_for("full"), players=set())  # the workspace's own KB
    night = out["runs"][-1]
    assert night["kind"] == "recheck" and night["still"] == 1 and night["faded"] == 0
    assert out["findings"]["dead-time"]["text"].startswith("You spent ")


PACK_HASH = """
import json, os, sys
from tests import degraded as D
from wow_forever_coach.analysis import drive, lanes, prep, runner
rows = D.rows_for("full")
prep.query = lambda store, stream, char: [dict(r) for r in rows]
runner.other_players = lambda store, stream, char: set()
env = json.loads(os.environ["CHILD_ENV"])
w = drive.workspace(env, D.CHAR, None)
print(lanes.digest(lanes.pack(w.db, w.layer(), w.metrics)))
"""


def test_the_pack_hash_holds_across_a_restart_and_moves_with_a_fact(demo, tmp_path):
    """The hash that spares a run is over the pack's content in one form
    (sorted keys, no whitespace): another process, with another hash seed,
    gets the same; one fact's number moved, it changes."""
    import os
    import subprocess
    import sys

    env, call = demo()
    w = drive.workspace(env, D.CHAR, None)
    p = lanes.pack(w.db, w.layer(), w.metrics)
    here = lanes.digest(p)
    child = subprocess.run([sys.executable, "-c", PACK_HASH], cwd=ROOT, capture_output=True, text=True, timeout=300,
                           env={**os.environ, "PYTHONHASHSEED": "4242", "CHILD_ENV": json.dumps(
                               {**env, "ANALYSIS_STATE_DIR": str(tmp_path / "child")})}, check=False)
    assert child.returncode == 0, child.stderr[-2000:]
    assert child.stdout.strip().splitlines()[-1] == here
    # The same content in another key order: the same hash.
    assert lanes.digest(json.loads(json.dumps(p), object_pairs_hook=lambda kv: dict(reversed(kv)))) == here
    fact = next(f for ln in p["lanes"] for f in ln.get("facts") or [] if f.get("rows"))
    row = fact["rows"][0]
    col = next(k for k, v in row.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
    row[col] += 1
    assert lanes.digest(p) != here


def test_a_prep_version_bump_leaves_a_fact_finding_checked(demo, monkeypatch):
    """A finding on a lane's fact reads the fact by its id, measured by
    today's code on today's data: a prep or semantic bump changes nothing it
    cites, so the recheck renders it again instead of flagging it "to
    revalidate" until the next analysis. A finding on its own SQL still is
    (test_analysis: test_a_prep_version_or_reference_change_means_to_revalidate)."""
    env, call = demo()
    call("analysis_brief", {})
    assert call("propose_finding", {"finding": {
        "key": "dead-time", "title": "Dead time", "claim": "You spent {dead_s:dur} dead.",
        "fact": "deaths.summary", "relevance": 2, "action": None}})["stored"]
    monkeypatch.setattr(prep, "PREP_VERSION", prep.PREP_VERSION + 1)
    out = runner.run(env, D.CHAR, rows=D.rows_for("full"), players=set())
    night = out["runs"][-1]
    assert "revalidate" not in out["findings"]["dead-time"], out["findings"]["dead-time"].get("revalidate")
    assert out["findings"]["dead-time"]["text"].startswith("You spent ")
    assert night["still"] == 1 and night["revalidate"] == 0


def test_a_foreverdb_refresh_leaves_a_fact_finding_checked_and_its_moved_fact_rendered(demo, monkeypatch):
    """Owner, 2026-12-02: a ForeverDB.net data refresh (item sources, stat
    weights) marks no kept finding "to revalidate". The nightly recheck
    still reads the finding's own fact on that night's data: a number that
    moved is rendered again."""
    from wow_forever_coach import dataversions

    env, call = demo()
    call("analysis_brief", {})
    assert call("propose_finding", {"finding": {
        "key": "dead-time", "title": "Dead time", "claim": "You spent {dead_s:dur} dead.",
        "fact": "deaths.summary", "relevance": 2, "action": None}})["stored"]
    before = statefiles.load_state(env, D.CHAR)["findings"]["dead-time"]["text"]
    versions = dataversions.versions()
    refreshed = {**versions, "foreverdb": {**versions["foreverdb"], "data_version": "next",
                                           "weights_data_version": "next"}}
    monkeypatch.setattr(dataversions, "versions", lambda: refreshed)
    real = lanes.COMPUTE["deaths"]

    def an_hour_more_dead(ask, ctx):
        facts, stake, what = real(ask, ctx)
        for f in facts:
            if f["id"] == "deaths.summary":
                f["rows"][0]["dead_s"] += 3600
        return facts, stake, what

    monkeypatch.setitem(lanes.COMPUTE, "deaths", an_hour_more_dead)
    out = runner.run(env, D.CHAR, rows=D.rows_for("full"), players=set())
    night, f = out["runs"][-1], out["findings"]["dead-time"]
    assert "revalidate" not in f, f.get("revalidate")
    assert night["still"] == 1 and night["revalidate"] == 0
    assert f["text"] != before and f["text"].startswith("You spent ")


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


def test_a_fact_says_a_column_with_one_value_once():
    f = {"id": "x.y", "columns": ["level", "fights", "index", "caveat"],
         "units": {"fights": "fights", "index": "index", "level": "levels"},
         "rows": [{"level": 2, "fights": 5, "index": None, "caveat": "too few"},
                  {"level": 1, "fights": 7, "index": None, "caveat": "too few"}]}
    got = lanes.compact(f)
    assert got["columns"] == ["level", "fights"] and got["rows"] == [[2, 5], [1, 7]]
    assert got["every_row"] == {"index": None, "caveat": "too few"} and got["units"] == {"level": "levels"}
    one = lanes.compact({**f, "rows": f["rows"][:1]})  # one row: nothing to say once
    assert "every_row" not in one and one["columns"] == f["columns"]


def test_a_lane_of_its_own_fits_the_budget_with_the_rules_for_every_class(demo):
    """A lane in a conversation of its own (the server's runner, a client's
    subagent) carries the rules in force and those coming, in their short
    form: with the shipped balance changes at the demo's clock, every lane's
    brief stays under LANE_MAX for every class (kill_speed was 9,425 bytes
    for a priest, 10,541 for a druid on 6 Dec 2026; 8,049 for a hunter on
    11 Dec, with every boss's hotfix in it)."""
    from wow_forever_coach import balance, classguide

    with D.clock():
        env, call = demo()
        call("analysis_brief", {})
        run = drive._load_run(env, prep.norm(D.CHAR))
        level = run["pack"]["level"]
        sizes = {}
        for cls in classguide.CLASSES:
            rules = balance.block(cls, None, level)
            assert rules and (rules["rules"] or rules.get("coming"))
            one = {**run, "pack": {**run["pack"], "rules_in_force": rules}}
            for x in run["lanes"]:
                lane = drive.lane_brief(one, x["id"])
                assert lane["rules_in_force"]
                sizes[(cls, x["id"])] = size(lane)
    assert max(sizes.values()) <= LANE_MAX, sorted(sizes.items(), key=lambda kv: -kv[1])[:5]


def test_a_lane_carries_the_changes_on_its_own_mechanics():
    """A lane keeps the balance changes on the mechanics its question turns
    on and counts the others (the synthesis applies them): Alterac Valley's
    Honor is not the kill_speed lane's."""
    block = {"for": {"class": "DRUID"},
             "rules": [{"date": "2026-12-01", "effect": "Moonfire hits harder.", "mechanic": "damage"}],
             "coming": [{"date": "2026-12-09", "when": "in 2 days", "effect": "AV gives less Honor.",
                         "mechanic": "honor", "mode": "pvp"}]}
    assert drive.lane_rules(block, "kill_speed") == {
        "for": {"class": "DRUID"}, "rules": [{"date": "2026-12-01", "effects": ["Moonfire hits harder."]}],
        "not_here": {"honor": 1}}
    assert drive.lane_rules(block, "dungeons")["coming"] == [{"when": "in 2 days", "pvp_only": ["AV gives less Honor."]}]
    assert set(drive.LANE_MECHANICS) == set(lanes.LANE_IDS)
    # A change with no mechanic goes by its subject: a boss's hotfix is the dungeons lane's, not
    # kill_speed's (a hunter's kill_speed lane at 8,049 bytes on 11 Dec 2026); a talent's is kill_speed's.
    from wow_forever_coach import balance

    rec = {"date": "2026-12-11", "effect": "", "modes": ["pve"], "source_url": "s", "mechanic": "other"}
    boss = balance.row({**rec, "effect": "Drakkisath's guards respawn with him.", "subject": "game:realm_rules"})
    kit = balance.row({**rec, "effect": "Righteous Fury adds 80% threat.", "subject": "spell:25780"})
    other = {"rules": [boss, kit]}
    assert boss["world"] and "world" not in kit
    assert drive.lane_rules(other, "kill_speed") == {
        "rules": [{"date": "2026-12-11", "pve_only": ["Righteous Fury adds 80% threat."]}], "not_here": {"world": 1}}
    assert drive.lane_rules(other, "dungeons") == {
        "rules": [{"date": "2026-12-11", "pve_only": ["Drakkisath's guards respawn with him."]}], "not_here": {"other": 1}}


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
        assert size(drive.lane_brief({"pack": p, "lanes": p["lanes"]}, ln["id"])) <= LANE_MAX
        for f in ln["facts"]:
            assert ("unknown" in f and f["unknown"]) or f["rows"], (scenario, f["id"])


def prep_reference():
    from wow_forever_coach import route

    return route.reference()


def test_lanes_go_by_their_share_of_the_time_their_data_covers():
    """A lane read over a short window (the combat log on since last week)
    is ranked by its share of that window, not outranked by a lane over the
    whole history for its length alone; lanes with no time stake keep their
    place."""
    got = lanes.order([{"id": "a", "share": 0.1}, {"id": "b"}, {"id": "short", "share": 0.4},
                       {"id": "d", "share": 0.2}, {"id": "e"}])
    assert [x["id"] for x in got] == ["short", "b", "d", "a", "e"]


def test_kill_speed_goes_first_whatever_its_share():
    """Owner, 2026-12-02: kill speed is the first lane; the others keep the
    order their shares give them."""
    got = lanes.order([{"id": "a", "share": 0.1}, {"id": "b"}, {"id": "kill_speed", "share": 0.05},
                       {"id": "d", "share": 0.2}, {"id": "e"}])
    assert [x["id"] for x in got] == ["kill_speed", "d", "b", "a", "e"]
    assert [x["id"] for x in lanes.order([{"id": "a"}, {"id": "kill_speed"}])] == ["kill_speed", "a"]


def test_the_combat_log_lane_is_shared_over_its_own_window():
    """On the short history with the combat log from the switch day only:
    kill_speed's window is the online time since its first fight, shorter
    than the Recorder's, and its share is its stake over that window; the
    start brief says both."""
    db = prep.build(D.rows_for("combatlog-later", short=True), D.CHAR, prep_reference())
    p = lanes.pack(db)
    by = {ln["id"]: ln for ln in p["lanes"]}
    ks, pulls = by["kill_speed"], by["pulls"]
    assert ks["window"].startswith("online time since the combat log's first fight (2026-11-17")
    assert ks["window_s"] < pulls["window_s"] and pulls["window"] == "online time the Recorder saw"
    assert ks["share"] == round(ks["stake_s"] / ks["window_s"], 3)
    assert p["lanes"][0]["id"] == "kill_speed"  # first whatever its share; the others by theirs
    shares = [ln["share"] for ln in p["lanes"][1:] if ln.get("share") is not None]
    assert shares == sorted(shares, reverse=True)


def test_a_drop_s_odds_say_the_runs_and_the_chance_of_none():
    """1 / p rounded (gearsources.runs_for), and (1 - p) ** runs: worked by hand."""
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
             "lane prompt": auto.LANE_PROMPT, "synthesis prompt": auto.SYNTH_PROMPT, "intro": passes.INTRO, "procedure": passes.PROCEDURE,
             "rules": passes.FINDING_RULES, "lane": passes.LANE_TASK, "synthesis": passes.SYNTH_TASK}
    for p in (ROOT / "wow_forever_coach" / "mcp" / "skills").glob("*/SKILL.md"):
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
    assert got["stored"] and got["finding"].get("action") is None
    assert got["kept_as"].startswith(f"an observation: about level {row['level']}, which the character has left "
                                     f"(level {now} now)")
    # Read back: no to-do, and why.
    assert statefiles.load_state(env, D.CHAR)["findings"]["slow-level"]["observation"]
    # One kept as a to-do on a level the character was at then, read once it has left it: an observation too.
    st = statefiles.load_state(env, D.CHAR)
    st["findings"]["slow-level"]["action"] = {"do": "x", "where": "y", "blocked_by": "", "next_step": "z"}
    st["level"] = now
    statefiles.save_state(env, D.CHAR, st)
    f = next(x for x in served.answer(env, D.CHAR)["findings"] if x["key"] == "slow-level")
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
    st = statefiles.load_state(env, D.CHAR)
    st["findings"]["dead-time"]["revalidate"] = {"since": "2026-11-20", "why": ["prep version 13 -> 33"]}
    statefiles.save_state(env, D.CHAR, st)
    f = served.answer(env, D.CHAR)["findings"][0]
    assert f["held"] == served.HELD and "version" not in f["held"] and "->" not in f["held"]
    assert f["revalidate"]["why"] == ["prep version 13 -> 33"]


def test_a_run_of_the_old_passes_is_never_resumed_and_its_findings_retire(demo):
    """A review, the owner's live case: a 30 Nov run sat after 3 of its
    31 per-table lanes. A run file of the old passes is never resumed: the
    progress reads no run, the brief opens a new one, and the first lanes
    run retires the findings that run had kept."""
    env, call = demo()
    call("analysis_brief", {})
    assert call("propose_finding", {"finding": {
        "key": "old-dead-time", "title": "Dead time", "claim": "You spent {dead_s:dur} dead.",
        "fact": "deaths.summary", "relevance": 2, "action": None}})["stored"]
    path = drive._run_path(env, D.CHAR)
    run = json.loads(path.read_text())
    old = {**{k: v for k, v in run.items() if k not in ("pack",)}, "id": "20261130T190000Z",
           "questions": [{"question": "q?", "tables": ["levels"]}], "picks": [],
           "lanes": [{"id": f"L{i}", "questions": [0], "done": i < 3} for i in range(31)]}
    path.write_text(json.dumps(old))
    assert "lanes_run" not in statefiles.load_state(env, D.CHAR)
    progress = call("analysis_progress", {})
    assert "why" not in progress and progress["run"] is None and progress["next"]["pass"] == "lane"
    b = call("analysis_brief", {})
    assert b["run"]["id"] != "20261130T190000Z" and "resumed" not in b["run"]
    out = b
    while out["next"]["pass"] == "lane":
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                  "findings": []}})
    done = call("analysis_submit", {"pass": "synthesis", "answer": {"keep": [], "drop": [], "nudges": [],
                                                                    "patterns": [], "clashes": []}})
    assert done["accepted"] and done["retired"] == ["old-dead-time"]
    assert "old-dead-time" not in statefiles.load_state(env, D.CHAR)["findings"]


def test_a_kill_speed_read_outside_the_kill_speed_facts_is_refused(demo):
    """Review of: a metric query on fight_seconds_per_kill was kept with
    no mix and no index. A seconds-a-kill column read with metric_query or
    sql is refused, with the facts to cite instead."""
    env, call = demo()
    call("analysis_brief", {})
    for name in ("fight_seconds_per_kill", "kill_speed_combat_s"):
        got = call("propose_finding", {"finding": {
            "key": "ks-bare", "title": "Kill speed", "claim": f"At level {{level}} a kill takes {{{name}}} s.",
            "metric_query": {"metrics": [name], "group_by": ["level"], "order_by": ["-level"], "limit": 1},
            "relevance": 2, "action": None}})
        assert not got["stored"] and got["why"].startswith(f"{name} is a kill speed with no mix of fights")
        assert got["why"].endswith("cite kill_speed.by_level or kill_speed.changes (fact), whose caveat says both")
    # A review, B3b: the same speed under an alias, in SQL. And a metric queried but not cited.
    aliased = {"key": "ks-alias", "title": "Kill pace", "claim": "Each kill takes you {pace} seconds.",
               "sql": "SELECT level, round(sum(dur_s)/sum(kills),1) AS pace FROM fights WHERE kills>0 "
                      "GROUP BY level ORDER BY level DESC LIMIT 1", "relevance": 2, "action": None}
    got = call("propose_finding", {"finding": aliased})
    assert not got["stored"] and got["why"].startswith("time divided by kills is a kill speed"), got
    got = call("propose_finding", {"finding": {
        "key": "ks-uncited", "title": "Level", "claim": "At level {level} you fight.", "relevance": 2,
        "metric_query": {"metrics": ["fight_seconds_per_kill"], "group_by": ["level"], "order_by": ["-level"],
                         "limit": 1}, "action": None}})
    assert not got["stored"] and got["why"].startswith("fight_seconds_per_kill is a kill speed"), got
    # The pulls facts never give a speed without the level gap beside it.
    run = drive._load_run(env, D.CHAR)
    for f in lanes.facts_of(run["pack"]).values():
        if "fight_seconds_per_kill" in (f.get("columns") or []):
            assert "fight_level_gap" in f["columns"], f["id"]


def test_the_talents_lane_shows_talent_changes():
    """Review of: the lane asked for change kinds "talents", the layer
    names them "talent" and "talent_spec": only spells came through."""
    db = prep.build(D.rows_for("full", short=True), D.CHAR, prep_reference())
    ch = lanes.facts_of(lanes.pack(db))["talents.changes"]
    kinds = {r["change_kind"] for r in ch.get("rows") or []}
    from wow_forever_coach.analysis import semantic

    ask = lanes._Ask(*semantic.local(db))
    have = {r["change_kind"] for r in ask(metrics=["change_kills_before"], group_by=["change_id", "change_kind"])
            if str(r["change_kind"]).startswith("talent")}
    assert have and kinds & have, (kinds, have)
    assert not any("per_kill" in c for c in ch["columns"])  # a change's speed is kill_speed.changes'


def _to_synthesis(call):
    out = call("analysis_brief", {})
    while out["next"]["pass"] == "lane":
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                  "findings": []}})
    return out


def test_a_synthesis_finding_connects_facts_of_two_lanes(demo):
    """Owner via the coordinator, 2026-12-01: the connection between facts is
    the product. A synthesis finding cites facts of two lanes, the server
    fills both numbers and adds each fact's caveat once; one citing an id no
    lane has is refused with the fix."""
    env, call = demo()
    _to_synthesis(call)
    run = drive._load_run(env, D.CHAR)
    by = lanes.facts_of(run["pack"])
    gap, travel = by["gold.riding"]["rows"][0], by["zones.travel"]["rows"][0]
    joined = {"key": "riding-and-walking", "title": "Riding would pay back the walking",
              "claim": "You are {gold_riding__riding_gold_gap_copper:gold} short of riding, and "
                       "{zones_travel__unmounted_move_s:dur} went into moving on foot.",
              "fact": ["gold.riding", "zones.travel"], "relevance": 3,
              "action": {"do": "Save for riding before other buys", "where": "the riding trainer of your race",
                         "blocked_by": "{gold_riding__riding_gold_gap_copper:gold} of gold",
                         "next_step": "Sell this session's crafted goods at the auction house"}}
    bad = {**joined, "key": "riding-bad", "fact": ["gold.riding", "zones.speed"]}
    loose = {**joined, "key": "riding-loose", "claim": "You are {riding_gold_gap_copper:gold} short."}
    done = call("analysis_submit", {"pass": "synthesis", "answer": {
        "keep": ["riding-and-walking"], "drop": [], "nudges": [], "patterns": [], "clashes": [],
        "findings": [joined, bad, loose]}})
    assert done["accepted"] and "riding-and-walking" in done["kept"]
    kept = statefiles.load_state(env, D.CHAR)["findings"]["riding-and-walking"]
    from wow_forever_coach.analysis import verify

    assert kept["text"].startswith(f"You are {verify.fmt(gap['riding_gold_gap_copper'], 'gold', 'copper')} short of "
                                   f"riding, and {verify.fmt(travel['unmounted_move_s'], 'dur', 'seconds')} went "
                                   "into moving on foot.")
    assert kept["sql"] == "fact:gold.riding+zones.travel" and kept["action"]["blocked_by"].endswith(" of gold")
    refused = " ".join(done["refused"])
    assert "no fact 'zones.speed' in this run: cite one of " in refused and "the lanes' facts" in refused
    assert "riding_gold_gap_copper: a finding that cites several facts names each column under its fact's " \
           "alias, gold_riding__<column>" in refused
    # The nightly recheck renders it again from that night's facts.
    out = runner.run(env, D.CHAR, rows=D.rows_for("full"), players=set())
    assert out["findings"]["riding-and-walking"]["text"] == kept["text"]


def test_a_finding_handed_in_with_the_synthesis_can_cite_one_fact(demo):
    """A review, B5: a synthesis finding with `fact` was refused
    "empty query": it went to the judge without the fact path."""
    env, call = demo()
    _to_synthesis(call)
    done = call("analysis_submit", {"pass": "synthesis", "answer": {
        "keep": ["purse-rate"], "drop": [], "nudges": [], "patterns": [], "clashes": [],
        "findings": [{"key": "purse-rate", "title": "Quests filled the purse",
                      "claim": "Quests paid {gold_quest_copper:gold} of it.", "fact": "gold.purse",
                      "relevance": 2, "action": None}]}})
    assert done["accepted"] and "purse-rate" in done["kept"], done["refused"]


def test_a_pulls_fact_without_its_reading_says_so_not_that_no_fight_was_logged():
    """Demo run, 2026-12-01: fights were logged but none had a pull size, and
    pulls.by_size said "no fight logged". An unknown says the true why."""
    db = prep.build(D.rows_for("full", short=True), D.CHAR, prep_reference())
    by = lanes.facts_of(lanes.pack(db))
    from wow_forever_coach.analysis import semantic

    logged = lanes._Ask(*semantic.local(db))(metrics=["fights"])[0]["fights"]
    assert logged
    for fid in ("pulls.chain_ends", "pulls.by_size", "pulls.area"):
        f = by[fid]
        assert "unknown" not in f or f["unknown"].startswith(f"the {logged} logged fights carry no "), f


# ---------------------------------------------------------------- lanes at once, from a client's subagents


def _lane_findings(call, brief: dict, lane: str | None = None, run: str | None = None) -> list[str]:
    """One lane's work: a query, a finding on each known fact; the keys
    stored. With `lane` (and `run`), every call names them, as a subagent's."""
    scope = {"lane": lane, **({"run": run} if run else {})} if lane else {}
    assert "error" not in call("play_sql", {"query": "SELECT COUNT(*) AS n FROM levels", **scope})
    keys = []
    for f in (x for x in brief["facts"] if "unknown" not in x):
        col, fmt = first_cell(f)
        got = call("propose_finding", {"finding": {
            "key": f["id"].replace(".", "-").replace("_", "-"), "title": f"{col} here",
            "claim": f"{col} is {{{col}{fmt}}} here.", "fact": f["id"], "relevance": 2, "action": None}, **scope})
        assert got["stored"], (f["id"], got)
        keys.append(got["finding"]["key"])
    return keys


def _at_once(work: dict, starts: dict | None = None) -> dict:
    """Each lane's `work` in a thread of its own, started together (after
    its delay in `starts`, seconds): {lane: what it returned}."""
    import threading
    import time

    go, got, errors = threading.Barrier(len(work)), {}, []

    def one(lid):
        try:
            go.wait()
            time.sleep((starts or {}).get(lid, 0))
            got[lid] = work[lid]()
        except Exception as e:  # noqa: BLE001 - the test says which lane failed
            errors.append((lid, repr(e)))

    threads = [threading.Thread(target=one, args=(lid,)) for lid in work]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert not errors, errors
    return got


def test_two_lanes_handed_in_out_of_order_at_once(demo):
    """Analyst PR 3: a client with subagents works two lanes at once, the
    second lane before the first: each call names its lane, each lane counts
    its own queries and keeps its own findings, and the run waits for the
    rest. progress shows each lane's state."""
    env, call = demo()
    start = call("analysis_brief", {})
    order = [x.split(":")[0] for x in start["lanes"]]
    run = start["run"]["id"]
    a, b = order[1], order[0]

    def lane(lid):
        def work():
            brief = call("analysis_brief", {"lane": lid})
            assert brief["run"] == run and brief["lane"]["lane"] == lid and brief["finding_rules"]
            keys = _lane_findings(call, brief["lane"], lid, run)
            return call("analysis_submit", {"pass": "lane", "lane": lid, "run": run,
                                            "answer": {"lane": lid, "read": f"read {lid}", "findings": keys}})
        return work

    got = _at_once({a: lane(a), b: lane(b)}, {a: 0, b: 0.05})
    for lid in (a, b):
        assert got[lid]["accepted"] and got[lid]["handed_in"] == lid and "lane" not in got[lid], got[lid]
        assert got[lid]["next"]["handed_in"] and got[lid]["next"]["lane"] == lid
    each = {x["lane"]: x for x in call("analysis_progress", {})["run"]["lanes"]["each"]}
    assert [x for x in each if each[x]["state"] == "handed in"] == [b, a]  # the run's order, whatever came first
    assert each[a]["queries"] == each[b]["queries"] == 1 and each[a]["findings"] and each[b]["findings"]
    assert {each[x]["state"] for x in order[2:]} == {"open"}
    # A client that names no lane goes on as before: the first lane still open.
    assert call("analysis_brief", {})["next"]["lane"] == order[2]


def test_lanes_driven_as_the_skill_says_through_the_tool_schemas(demo):
    from jsonschema import Draft202012Validator

    _, invoke = demo()

    def call(name, args):
        Draft202012Validator(tools.BY_NAME[name].input_schema).validate({"char": D.CHAR, **args})
        return invoke(name, args)

    start = call("analysis_brief", {})
    run = start["run"]["id"]
    lids = [x.split(":")[0] for x in start["lanes"][:2]]

    def work(lid):
        scope = {"lane": lid, "run": run}
        brief = call("analysis_brief", {"section": "lane", **scope})["lane"]
        assert "result" in call("query_metric", {"metrics": ["deaths"], **scope})
        keys = _lane_findings(call, brief, lid, run)
        assert keys
        return call("analysis_submit", {"pass": "lane", "answer": {
            "lane": lid, "read": f"read {lid}", "findings": keys}, **scope})

    results = _at_once({lid: lambda lid=lid: work(lid) for lid in lids})
    assert all(results[lid]["accepted"] for lid in lids)
    each = call("analysis_progress", {})["run"]["lanes"]["each"]
    assert [row["lane"] for row in each if row["state"] == "handed in"] == lids


def test_a_lane_call_for_another_run_is_refused_and_names_both_runs(demo):
    _, call = demo()
    start = call("analysis_brief", {})
    scope = {"lane": start["next"]["lane"], "run": "20000101T000000Z"}
    before = call("analysis_progress", {})["run"]["lanes"]
    why = call("analysis_brief", {"section": "lane", **scope})["why"]
    assert scope["run"] in why and start["run"]["id"] in why
    assert call("analysis_brief", {"section": "schema", **scope})["why"] == why
    assert call("play_sql", {"query": "SELECT 1", **scope})["error"] == why
    assert call("query_metric", {"metrics": ["deaths"], **scope})["error"] == why
    assert call("analysis_progress", {})["run"]["lanes"] == before


def test_every_lane_at_once_leaves_the_bytes_of_the_run_lane_by_lane(demo, tmp_path, monkeypatch):
    """All ten lanes from threads, started and handed in shuffled, then the
    synthesis: the kept analysis and the run file are the bytes of the same
    work done lane by lane with no lane named (clock values aside; the run
    file also says `at_once`)."""
    import random

    from tests.analysis.test_auto import unclocked

    def files(env) -> dict:
        d = Path(env["ANALYSIS_STATE_DIR"]) / "chars"
        return {p.name: p.read_bytes() for p in sorted(d.rglob("*.json"))}

    def synthesis(call, keys):
        return call("analysis_submit", {"pass": "synthesis", "answer": {
            "keep": keys, "drop": [], "nudges": [], "patterns": [], "clashes": []}})

    env, call = demo()
    out, kept = call("analysis_brief", {}), []
    while out["next"]["pass"] == "lane":
        lid = out["lane"]["lane"]
        keys = _lane_findings(call, out["lane"])
        kept += keys
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": lid, "read": f"read {lid}", "findings": keys}})
    done = synthesis(call, kept)
    one_by_one = (files(env), done)

    env = {**env, "ANALYSIS_STATE_DIR": str(tmp_path / "at-once")}
    monkeypatch.setenv("ANALYSIS_STATE_DIR", env["ANALYSIS_STATE_DIR"])
    start = call("analysis_brief", {})
    order, run = [x.split(":")[0] for x in start["lanes"]], start["run"]["id"]
    shuffled = order[:]
    random.Random(4).shuffle(shuffled)
    arrived = []

    def lane(lid):
        def work():
            brief = call("analysis_brief", {"lane": lid})
            keys = _lane_findings(call, brief["lane"], lid, run)
            got = call("analysis_submit", {"pass": "lane", "lane": lid, "run": run,
                                           "answer": {"lane": lid, "read": f"read {lid}", "findings": keys}})
            arrived.append(lid)
            return got
        return work

    got = _at_once({lid: lane(lid) for lid in order}, {lid: 0.03 * i for i, lid in enumerate(shuffled)})
    assert all(g["accepted"] for g in got.values()) and arrived != order and sorted(arrived) == sorted(order)
    done = synthesis(call, kept)
    at_once = (files(env), done)
    assert at_once[1]["accepted"] and at_once[1] == one_by_one[1]
    run_file = json.loads(at_once[0]["drive.json"])
    assert run_file.pop("at_once") is True
    # The run file is one line: one key a line, to say where they differ.
    at_once[0]["drive.json"] = json.dumps(run_file, ensure_ascii=False, indent=0).encode()
    one_by_one[0]["drive.json"] = json.dumps(json.loads(one_by_one[0]["drive.json"]), ensure_ascii=False,
                                             indent=0).encode()
    import difflib

    for name in one_by_one[0]:
        d = list(difflib.unified_diff(unclocked(one_by_one[0][name]).decode().splitlines(),
                                      unclocked(at_once[0][name]).decode().splitlines(), lineterm="", n=1))
        assert not d, (name, "\n".join(d[:60]))


def test_a_lane_call_that_cannot_go_in_is_refused_and_names_the_lane(demo):
    """Lanes at once never overwrite each other in silence: a lane handed in
    twice, a call for a lane handed in or unknown, for another run or a
    character with no open run, a finding under another lane's key; and of
    two hand-ins of one lane racing, one is taken whole."""
    env, call = demo()
    start = call("analysis_brief", {})
    order, run = [x.split(":")[0] for x in start["lanes"]], start["run"]["id"]
    a, b, c = order[:3]
    brief = call("analysis_brief", {"lane": a})["lane"]
    keys = _lane_findings(call, brief, a, run)
    # Two hand-ins of lane a at once: one wins whole, the other changes nothing.
    got = _at_once({f"{a}-{n}": (lambda n=n: call("analysis_submit", {
        "pass": "lane", "lane": a, "answer": {"lane": a, "read": f"try {n}", "findings": keys[:n]}})) for n in (0, 1)})
    won = [k for k, g in got.items() if g["accepted"]]
    lost = [g for g in got.values() if not g["accepted"]]
    assert len(won) == 1 and len(lost) == 1 and f"lane {a} is handed in already" in lost[0]["why"]
    stored = next(x for x in drive.current(env, D.CHAR)["lanes"] if x["id"] == a)
    n = int(won[0].rsplit("-", 1)[1])
    assert (stored["read"], stored["findings"]) == (f"try {n}", keys[:n])
    # Lane a is in: every call for it is refused and names it.
    again = call("analysis_submit", {"pass": "lane", "lane": a, "answer": {"lane": a, "read": "x", "findings": []}})
    assert not again["accepted"] and again["lane"] == a and "handed in already" in again["why"]
    late = call("propose_finding", {"lane": a, "finding": {"key": "late", "title": "t", "claim": "c",
                                                           "relevance": 1, "action": None}})
    assert not late["stored"] and f"lane {a} is handed in already" in late["why"]
    assert f"lane {a} is handed in already" in call("play_sql", {"query": "SELECT 1 AS n", "lane": a})["error"]
    assert "no lane 'nope'" in call("analysis_brief", {"lane": "nope"})["why"]
    with pytest.raises(tools.ToolError, match="section lane"):
        call("analysis_brief", {"lane": b, "section": "start"})
    # Another run, another character with no run open: refused, nothing opened.
    other = call("analysis_submit", {"pass": "lane", "lane": b, "run": "20000101T000000Z",
                                     "answer": {"lane": b, "read": "x", "findings": []}})
    assert not other["accepted"] and "run 20000101T000000Z" in other["why"] and run in other["why"]
    stray = tools.call(tools.Ctx(store=FakeStore(), default_char=D.CHAR), "analysis_submit", {
        "char": "Otherchar-Fixture", "pass": "lane", "lane": b, "answer": {"lane": b, "read": "x", "findings": []}})
    assert not stray["accepted"] and "lane " + b in stray["why"] and "no open run" in stray["why"]
    assert drive._load_run(env, "Otherchar-Fixture") is None
    # Lane b can't store a finding under lane a's key.
    taken = call("propose_finding", {"lane": b, "finding": {"key": keys[0], "title": "t", "claim": "c",
                                                            "relevance": 1, "action": None}})
    assert not taken["stored"] and f"lane {a}'s finding" in taken["why"]
    # A lane's hand-in names its own lane; the synthesis is the run's.
    wrong = call("analysis_submit", {"pass": "lane", "lane": b, "answer": {"lane": c, "read": "x", "findings": []}})
    assert not wrong["accepted"] and f"lane {b!r}" in wrong["why"]
    assert not call("analysis_submit", {"pass": "synthesis", "lane": b, "answer": {}})["accepted"]
    each = {x["lane"]: x["state"] for x in call("analysis_progress", {})["run"]["lanes"]["each"]}
    assert each[a] == "handed in" and each[b] == each[c] == "open"


def test_a_lane_s_query_holds_no_other_lane_and_no_progress(demo):
    """Review of: the query ran under the run's lock, so ten lanes'
    queries went one after another and analysis_progress waited behind
    them. Now only the run file's count is under the lock: while one lane's
    query is still inside the store, another lane's query and progress
    answer, and both queries are counted, each in its lane."""
    import threading

    env, call = demo()
    start = call("analysis_brief", {})
    a, b = [x.split(":")[0] for x in start["lanes"]][:2]
    w = drive.workspace(env, D.CHAR, FakeStore())
    real, inside, release = w.ro.run, threading.Event(), threading.Event()

    def held(sql, *args, **kw):
        if "held" in sql:
            inside.set()
            assert release.wait(30)
        return real(sql, *args, **kw)

    w.ro.run = held
    try:
        slow = threading.Thread(target=lambda: call("play_sql", {"query": "SELECT 1 AS held", "lane": a}))
        slow.start()
        assert inside.wait(30)
        assert call("play_sql", {"query": "SELECT 2 AS n", "lane": b})["result"]  # while lane a's query is held
        assert call("analysis_progress", {})["run"]["queries"] == 1  # b's counted, a's not yet: it is inside
        assert slow.is_alive()
    finally:
        release.set()
        slow.join(30)
        w.ro.run = real
    each = {x["lane"]: x["queries"] for x in call("analysis_progress", {})["run"]["lanes"]["each"]}
    assert (each[a], each[b]) == (1, 1)


def test_a_client_lane_reported_missing_is_named_and_the_run_finishes(demo):
    """A subagent that couldn't do its lane: the lane is handed in missing
    with why, as the server's runner does (lane_failed). The synthesis is
    told, play_analysis names it, the run finishes. Missing names a lane;
    an empty hand-in stays "nothing to say"."""
    env, call = demo()
    start = call("analysis_brief", {})
    gone = start["next"]["lane"]
    bare = call("analysis_submit", {"pass": "lane", "missing": "x", "answer": {}})
    assert not bare["accepted"] and "lane=<its id>" in bare["why"]
    out = call("analysis_submit", {"pass": "lane", "lane": gone, "missing": "the subagent stopped"})
    assert out["accepted"] and "the subagent stopped" in out["missing"] and out["lanes_left"] == len(lanes.LANES) - 1
    each = {x["lane"]: x for x in call("analysis_progress", {})["run"]["lanes"]["each"]}
    assert each[gone]["state"] == "missing" and "the subagent stopped" in each[gone]["why"]
    out = call("analysis_brief", {})
    while out["next"]["pass"] == "lane":
        out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                  "findings": []}})
    told = {x["lane"]: x for x in out["synthesis"]["lanes"]}
    assert "the subagent stopped" in told[gone]["error"]
    done = call("analysis_submit", {"pass": "synthesis", "answer": {"keep": [], "drop": [], "nudges": [],
                                                                    "patterns": [], "clashes": []}})
    assert done["accepted"] and done["next"]["pass"] == "done"
    missing = call("play_analysis", {})["last_analysis"]["lanes"]["missing"]
    assert [x["id"] for x in missing] == [gone] and "the subagent stopped" in missing[0]["why"]


def test_every_client_lane_missing_stops_the_run_as_on_the_server(demo):
    """No lane finished: no synthesis on nothing, the run stops with every
    lane's why, the page keeps what it had, the next brief opens a new run."""
    env, call = demo()
    start = call("analysis_brief", {})
    ids = [x.split(":")[0] for x in start["lanes"]]
    for lid in ids:
        last = call("analysis_submit", {"pass": "lane", "lane": lid, "missing": f"{lid} broke"})
    assert last["accepted"] and last["next"]["pass"] == "done" and "no lane finished" in last["next"]["stopped"]
    pr = call("analysis_progress", {})
    assert pr["run"]["pass"] == "done" and "gold broke" in pr["run"]["stopped"] and pr["last_analysis"] is None
    again = call("analysis_brief", {})
    assert again["next"]["pass"] == "lane" and not drive.current(env, D.CHAR).get("stopped")


def test_a_finding_on_a_profession_cap_that_moved_is_kept_as_an_observation(tmp_path):
    """The eval of 2026-12-09: play_analysis served "Enchanting blocked until the next rank" (6 Dec, 225/225) a
    day after Artisan was trained (225/300 on the sheet): the professions tool and the analysis disagreed."""
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    row = {"profession": "Enchanting", "profession_rank": 225, "profession_max_rank": 225}
    finding = {"key": "ench-gate", "title": "Enchanting is capped", "text": "Enchanting 225/225: train Artisan.",
               "sql": lanes.PREFIX + lanes.PROFESSION_FACT, "row": row, "relevance": 3,
               "action": {"do": "Train Artisan", "where": "Uldaman", "blocked_by": "the next rank", "next_step": "go"}}
    statefiles.save_state(env, D.CHAR, {"schema": statefiles.SCHEMA, "char": D.CHAR, "level": 51,
                                        "findings": {"ench-gate": finding},
                                        "nudges": [{"text": "Train Artisan Enchanting.", "findings": ["ench-gate"]}]})
    same = served.answer(env, D.CHAR, professions={"Enchanting": (225, 225)})
    assert same["findings"][0]["action"] and [n["text"] for n in same["nudges"]] == ["Train Artisan Enchanting."]
    got = served.answer(env, D.CHAR, professions={"Enchanting": (225, 300)})
    f = got["findings"][0]
    assert f["action"] is None and f["observation"] and f["past"].startswith("Enchanting is at 225/300 now")
    assert got["nudges"] == [] and got["on_hold"][0]["reason"] == "facts moved"
    assert lanes.moved("gold.professions", [row], None) is None  # nothing read now: served as it was


def test_a_lane_over_budget_drops_its_oldest_rules_first_and_counts_them():
    """The rules list grows with every hotfix (12 Dec 2026: three raid-loot notes put a shaman's gear lane at
    8,027 bytes): past LANE_MAX the oldest effects leave, counted under not_here.older; the newest stay."""
    assert drive.LANE_MAX == LANE_MAX
    days = [{"date": f"2026-12-{d:02d}", "effects": [f"effect {d}-{i} " + "x" * 80 for i in range(5)]}
            for d in range(20, 0, -1)]
    brief = {"lane": "gear", "facts": [], "task": "t", "rules_in_force": {"rules": days, "not_here": {"honor": 2}}}
    assert size(brief) > 4000
    got = drive.fit_rules(brief, 4000)
    assert size(got) <= 4000
    kept = got["rules_in_force"]["rules"]
    assert kept[0] == days[0] and kept[-1]["date"] >= days[len(kept) - 1]["date"]
    n = sum(len(d["effects"]) for d in kept)
    assert got["rules_in_force"]["not_here"] == {"honor": 2, "older": 100 - n}
    assert drive.fit_rules(got, 4000) == got or size(drive.fit_rules(got, 4000)) <= 4000
    small = {**brief, "rules_in_force": {"rules": days[:1]}}
    assert drive.fit_rules(small) is small


def test_a_lane_over_budget_drops_the_furthest_coming_before_any_rule_in_force():
    """16 Dec 2026: the Paladin healing changes, still coming at the demo's clock, put a gold lane at 8,077 bytes,
    and only the rules in force could be cut. The furthest coming leave first, counted under not_here.later;
    the rules in force, which the lane judges the play under, stay."""
    coming = [{"when": f"in {d} days", "effects": [f"coming {d}-{i} " + "x" * 80 for i in range(5)]}
              for d in range(1, 21)]
    brief = {"lane": "gold", "facts": [], "task": "t",
             "rules_in_force": {"rules": [{"date": "2026-12-01", "effects": ["one"]}], "coming": coming}}
    got = drive.fit_rules(brief, 4000)
    r = got["rules_in_force"]
    assert size(got) <= 4000 and r["coming"][0] == coming[0] and r["rules"] == brief["rules_in_force"]["rules"]
    assert r["not_here"] == {"later": 100 - sum(len(d["effects"]) for d in r["coming"])}
    # The counts the cut adds are inside the budget (17 Dec 2026: a shaman's route lane fitted at 7,997 bytes
    # before its `later` count and went out at 8,007).
    over = [most for most in range(2000, 4000) if size(drive.fit_rules(brief, most)) > most]
    assert not over, over[:5]


def test_a_lane_past_its_budget_with_no_rule_left_cuts_its_last_facts_rows_first_and_counts_them():
    """A lane's facts grow with the data too: once no rule in force is left to cut, the last fact loses its
    last rows first, down to one, then the fact before it; each says rows_left_out, inside the budget."""
    def fact(i, n):
        return {"id": f"lane.f{i}", "columns": ["a", "b"], "rows": [[i, "x" * 60] for _ in range(n)],
                "query": "{}"}

    facts = [fact(1, 20), fact(2, 20), {"id": "lane.f3", "unknown": "none"}, fact(4, 30)]
    brief = {"lane": "gear", "task": "t", "facts": facts,
             "rules_in_force": {"rules": [{"date": "2026-12-01", "effects": ["one " * 50]}]}}
    got = drive.fit_rules(brief, 2300)
    f1, f2, f3, f4 = got["facts"]
    assert size(got) <= 2300 and got["rules_in_force"]["rules"] == [] and f3 == facts[2]
    assert len(f4["rows"]) == 1 and f4["rows_left_out"] == 29 and len(f2["rows"]) < 20
    assert f2["rows_left_out"] == 20 - len(f2["rows"]) and f1 == facts[0] and len(facts[3]["rows"]) == 30
    over = [most for most in range(1700, 4000, 7) if size(drive.fit_rules(brief, most)) > most]
    assert not over, over[:5]


def test_the_start_brief_fits_the_runners_cut_by_its_coming_rules_counted_as_any_client_counts():
    """18 Dec 2026: the official changes announced for later put the start brief at 40,748 characters, past the
    40,000 the server's runner passes on (drive.RESULT_CHARS). The start goes through fit_rules with the
    escaped count (json.dumps' default, the longest any client makes of it): the furthest coming leave first."""
    import json

    coming = [{"when": f"in {d} days", "effects": ["Héroïque " + "é" * 300 for _ in range(5)]} for d in range(1, 41)]
    brief = {"lane": {"facts": []}, "state": {"gold": "x" * 5000},
             "rules_in_force": {"rules": [{"date": "2026-12-01", "effects": ["one"]}], "coming": coming}}
    assert size(brief) < 2 * drive.RESULT_CHARS < len(json.dumps(brief))
    got = drive.fit_rules(brief, drive.RESULT_CHARS, drive._chars)
    r = got["rules_in_force"]
    assert len(json.dumps(got)) <= drive.RESULT_CHARS and got["state"] == brief["state"]
    assert r["coming"][0] == coming[0] and r["rules"] == brief["rules_in_force"]["rules"]
    assert r["not_here"] == {"later": 200 - sum(len(d["effects"]) for d in r["coming"])}


def test_an_item_worn_for_another_spec_gets_one_upgrade_row(demo):
    """The gear lane: an item worn for another spec yields exactly one row, its best upgrade, the runner-up
    in that row's line; a weak slot of the spec's own keeps up to two (owner, 2026-12-15)."""
    with D.clock():
        env, call = demo()
        call("analysis_brief", {})
        run = drive._load_run(env, prep.norm(D.CHAR))
        lane = drive.lane_brief(run, "gear")
    fact = next(f for f in lane["facts"] if f["id"] == "gear.weak_slots")
    cols = fact["columns"]
    rows = [dict(zip(cols, r, strict=False)) for r in fact["rows"]]
    off = {r["worn"] for r in rows if r["worn_built_for"] and r["upgrade"]}
    counts = {w: sum(r["worn"] == w for r in rows) for w in off}
    assert off and all(n == 1 for n in counts.values()), counts
    for r in rows:
        assert r["worn"] not in off or r["line"].count("runner-up") <= 1
