"""The session planner on real-shaped inputs: Testpriest (priest, Alliance,
level 32, two dungeon trips and gold), Testhunter (hunter, level 1, nothing
measured), a Horde character made from Testhunter's, and a max-level one. The
inputs are facts.extract's output on synthetic events
(tools/fixtures/generate.py; no Battle.net data in them)."""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pytest

from wow_forever_coach import route
from wow_forever_coach.analysis import kb, prep
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.plan import estimate as E
from wow_forever_coach.plan import facts, store, write

DATA = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture(scope="module")
def priest(derived):
    return derived("plan-inputs.json.gz")


@pytest.fixture(scope="module")
def hunter(derived):
    return derived("plan-inputs-level1.json.gz")


def numbers_from_facts(e):
    """The fallback text holds no number that isn't in a fact's value."""
    text = write.fallback(e)
    assert write.rendered_ok(text, e["facts"]) == [], text
    return text


# ---------------------------------------------------------------- Testpriest


@pytest.mark.parametrize("hours", [3, 4])
def test_priest_plan_fills_the_hours_from_his_pace(priest, hours):
    e = E.estimate(priest, hours)
    assert e["supported"] and e["context"] == "levelling"
    assert e["budget_s"] == hours * 3600 and e["play_s"] + e["stops_s"] == e["budget_s"]
    blocks = e["blocks"]
    assert blocks and blocks[0]["start_s"] == 0
    for a, b in zip(blocks, blocks[1:], strict=False):
        assert b["start_s"] == a["start_s"] + a["dur_s"]  # no gaps, no overlaps
        assert b["level_to"] >= a["level_to"]
    assert e["end"]["played_s"] <= e["play_s"]
    assert all(b["dur_s"] <= 60 * 60 for b in blocks)  # short focused blocks
    # The pace is his: per kind, with the sample size.
    assert e["pace"]["questing"]["n"] >= 5 and e["pace"]["questing"]["from"] == "your steps"
    assert e["start"]["position"]["anchor_step"] > e["start"]["position"]["shown_step"]  # Polestar fell back
    # The steps Polestar still shows behind him are offered as skips (on v0.4.5.2's route that was Dark Iron
    # War; the route moves with Polestar's releases, so the steps are read from his position).
    behind = priest["position"]["shown_behind"]
    assert behind and all(any(f"step {b['step']} ({b['title']})" == s["what"] for s in e["skip"]) for b in behind)
    numbers_from_facts(e)


def test_priest_more_hours_go_further(priest):
    a, b = E.estimate(priest, 3), E.estimate(priest, 4)
    assert b["end"]["level"] > a["end"]["level"]


def test_constraints_in_plain_words(priest):
    c = E.parse_constraints("only 2h, no dungeons, I want to level tailoring")
    assert c["hours"] == 2 and c["no_dungeons"] and c["profession"] == "Tailoring"
    e = E.estimate(priest, 4, "only 2h, no dungeons, I want to level tailoring")
    assert e["hours"] == 2 and e["branch"] is None
    assert e["blocks"][0]["kind"] == "profession"
    g = E.estimate(priest, 3, "group with friends")
    assert g["blocks"][0]["kind"] == "dungeon"


def test_dungeon_objectives_and_time_budget():
    def trip(name, minutes, priority, goals, drop_points=0, reward=0):
        return {"name": name, "fits_now": True, "priority": priority, "goals": goals,
                "trip": {"time_s": minutes * 60}, "known_gain_per_clear": drop_points,
                "quest_rewards": [{"now": True, "gain": reward}] if reward else []}

    xp = trip("Quest trip", 90, "high", ["xp", "quests"])
    gear = trip("Slow but good drops", 60, "high", ["gear"], drop_points=10)
    turnin = trip("Gear quest", 45, "high", ["quests", "gear"], reward=10)
    tag = trip("Join friends", 30, "some", ["group_only"])
    rows = [xp, gear, turnin, tag, {**xp, "fits_now": False}, {**gear, "trip": None}]
    for goal, expected in [("xp", [xp]), ("gear", [turnin, gear])]:
        cons = E.parse_constraints("group with friends for " + goal)
        assert cons["group"] and cons["dungeon_goal"] == goal
        assert E.session_trips(rows, 90 * 60, goal, group=True) == expected
    assert E.session_trips(rows, 30 * 60, None, group=False) == []
    assert E.session_trips(rows, 30 * 60, None, group=True) == [tag]
    assert E.session_trips(rows, 30 * 60 - 1, None, group=True) == []
    assert E.session_trips(rows, 90 * 60, None, group=False) == [xp, gear, turnin]


def test_mount_tiers_from_sourced_rules(priest):
    e = E.estimate(priest, 3)
    tiers = e["mount"]["tiers"]
    assert [t["level"] for t in tiers] == [40, 60]
    assert all(t["source"]["source_url"].startswith("https://") for t in tiers)
    cur = e["mount"]["current"]
    assert cur["level"] == 40 and cur["left_copper"] == cur["need_copper"] - priest["gold_copper"]
    # 30-odd silver an hour is far behind 100g by level 40: priced gold options appear.
    assert e["mount"]["behind"] and e["gold_options"]


def test_dungeons_ranked_with_gear_and_redo(priest):
    e = E.estimate(priest, 3)
    names = [d["name"] for d in e["dungeons"]]
    fits = [d for d in e["dungeons"] if d["fits_now"]]
    assert fits and fits[0]["priority"] == "high" and fits[0]["goals"]
    assert any(d["top_items"] and d["known_gain_per_clear"] > 0 for d in fits if d["known_gain_per_clear"])
    assert "The Stockade" in names and "Blackfathom Deeps" in names  # done: always shown with a verdict
    for d in e["dungeons"]:
        if d.get("redo"):
            assert d["redo"]["verdict"] == d["verdict"] and d["redo"]["why"] == d["why"]
            assert d["redo"]["instance_limit"].startswith("unknown")  # the recorded inputs predate the rule


def test_stockade_trip_inside_time_and_loot(priest):
    trip = next(t for t in priest["trips"] if "Stockade" in t["dungeon"])
    assert trip["inside_s"] == 1376.0 and trip["loot"]["items"] == 43
    e = E.estimate(priest, 3)
    st = next(d for d in e["dungeons"] if d["name"] == "The Stockade")
    loop = st["redo"]["loop"]
    assert loop["run_s"] == 1376 and loop["gold_copper_per_hour"] > 0 and loop["runs_for_mount"] > 0
    assert "reset" in loop["note"]  # the walk out and back in isn't measured: said so
    assert any("Stockade" in g["what"] for g in e["gold_options"])


def test_instance_limit_from_the_kb_caps_a_loop(priest):
    """instance.entries_per_hour: five entries an hour make a 12-minute
    floor under a loop's run, so a fast clear doesn't promise more."""
    limit = facts.instance_limit()
    assert (limit["per_hour"], limit["applies_to"]) == (5, "each dungeon")
    assert (limit["source"]["date"], limit["source"]["confidence"]) == ("2026-11-20", "high")
    assert limit["source"]["source_url"].endswith("/2403040/14")
    inp = {**priest, "instance_limit": {"per_hour": 2, "source": {}}}  # 30 minutes a run at best
    st = next(d for d in E.estimate(inp, 3)["dungeons"] if d["name"] == "The Stockade")
    assert st["redo"]["loop"]["run_s"] == 1800 and "at most 2 entries an hour" in st["redo"]["loop"]["note"]
    plain = next(d for d in E.estimate(priest, 3)["dungeons"] if d["name"] == "The Stockade")
    assert plain["redo"]["loop"]["gold_copper_per_hour"] > st["redo"]["loop"]["gold_copper_per_hour"]


def test_gear_options_carry_their_cost(priest):
    p = E.pace(priest)
    m = E.mounts(priest, p)
    slots = E.gear_options(priest, p, E.dungeons(priest, p, m), m)
    kinds = {o["kind"] for s in slots for o in s["options"]}
    assert {"quest", "dungeon"} <= kinds
    for s in slots:
        for o in s["options"]:
            assert o["cost"]
            if o["kind"] == "world drop":
                assert o["lucky_bonus"]


def test_unknown_rules_mean_no_numbers(priest):
    inp = copy.deepcopy(priest)
    inp["rules"] = {"quest_xp_share": None, "rested_accrual": None}
    inp["mount"] = {"tiers": [], "discount": None, "unknown": ["a riding tier: the KB has no sourced rule for it"],
                    "riding_skill": 0}
    e = E.estimate(inp, 3)
    assert e["mount"]["tiers"] == [] and e["mount"]["unknown"]
    assert e["logout"]["rested_per_8h"] is None and "logout.rested" not in e["facts"]
    assert all(a.get("share") is not None or "group" in a["why"] for a in e["abandon"])


# ---------------------------------------------------------------- any character


def test_level_one_hunter_uses_the_route_clock(hunter):
    assert hunter["who"]["class"] == "HUNTER" and hunter["level"] == 1
    e = E.estimate(hunter, 2)
    assert e["supported"] and e["end"]["route_clock"] and e["end"]["xp_gained"] is None
    assert e["pace"]["questing"]["factor"] == 1.0 and "route's own" in e["pace"]["questing"]["from"]
    assert 1 < e["end"]["level"] < 20
    assert e["start"]["position"]["anchor_step"] == e["start"]["position"]["shown_step"]  # nothing done yet
    assert "end.xp" not in e["facts"]
    numbers_from_facts(e)


def horde(hunter):
    ref = route.reference()
    inp = copy.deepcopy(hunter)
    inp["who"] = {"char": "Test-Horde", "class": "WARRIOR", "race": "Orc", "faction": "Horde"}
    seq = facts.guide_sequence(ref, "Horde", 1)
    g = seq[0]
    steps = facts.guide_steps(ref, g)
    kinds = facts.kinds_for(g, steps)
    inp["route_ahead"] = [{"guide": g, "guide_title": ref.guides[g].get("title"), "step": n, "planned_s": p,
                           "title": t, "kind": kinds[n]} for n, p, t in steps]
    inp["position"] = {"guide": g, "shown_step": 1, "furthest_step": 1, "anchor_step": 1, "passed_over": [],
                       "shown_behind": []}
    inp["route_levels"] = facts.route_levels(ref, {"faction": "Horde", "class": "WARRIOR"}, 1)
    inp["zone"], inp["bind"] = None, None
    return inp


def test_horde_character(hunter):
    inp = horde(hunter)
    assert inp["route_ahead"] and "horde" in inp["route_ahead"][0]["guide"]
    e = E.estimate(inp, 3)
    assert e["supported"] and e["blocks"] and e["end"]["level"] > 1
    assert all(c not in b["title"] for b in e["blocks"] for c in ("Stormwind", "Ironforge", "Darnassus"))
    numbers_from_facts(e)


def test_no_route_plans_by_level_and_max_level_says_so(hunter):
    # No route step known (the Recorder off): a plan by level on the route's
    # clock, said to be an estimate, with the line that unlocks the full one.
    inp = copy.deepcopy(hunter)
    inp["route_ahead"] = []
    e = E.estimate(inp, 3)
    assert e["supported"] and e["estimated"] and e["mode"] == "by_level"
    assert e["blocks"] and e["end"]["level"] > e["start"]["level"]
    assert "/psrec on" in e["unlock"] and e["unlock"] in numbers_from_facts(e)
    # Nothing to plan from at all (no level measured, no route clock): one
    # line on what to do, never an empty plan.
    inp["route_levels"] = {}
    e = E.estimate(inp, 3)
    assert not e["supported"] and "finish one level" in e["message"] and "/psrec on" in e["message"]
    top = copy.deepcopy(hunter)
    top["level"] = 60
    top["route_levels"] = {"58": 1, "59": 1}
    assert E.default_context(top) == "max-level-pve"
    for ctx in ("max-level-pve", "pvp"):
        out = E.estimate(hunter, 3, "", ctx)
        assert not out["supported"] and "isn't built yet" in out["message"]


# ---------------------------------------------------------------- the write-up check


def test_a_write_up_is_checked_against_the_facts():
    f = {"b1.dur": "45 min", "end.level": "33.0"}
    assert write.rendered_ok("level 33.0 in 45 min", f) == []
    assert write.rendered_ok("level 34.0", f) == ["numbers not in the facts: 34.0"]
    assert write.check("Play 45 min to 34.0", f) == {"ok": False, "problems": ["numbers not in the facts: 34.0"],
                                                     "constraints": []}


# ---------------------------------------------------------------- plans vs actual


def test_review_and_calibration(tmp_path, priest):
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    e = E.estimate(priest, 3)
    store.save(env, "Testpriest-Fixture", e)
    t0 = e["made_t"]
    cps = e["checkpoints"]
    stop = 1 - e["pace"]["stops"]["share"]
    # He took 1.5x the planned online time for every checkpoint.
    prog = [{"t": t0, "level": e["start"]["level"], "online_s": 0}]
    for c in cps:
        on = c["at_s"] / stop * 1.5
        prog.append({"t": t0 + on, "level": c["level"], "online_s": round(on)})
    r = store.reviews(env, "Testpriest-Fixture", prog)
    assert len(r) == 1 and abs(r[0]["ratio"] - 1.5) < 0.05
    cal = store.calibration(env, "Testpriest-Fixture", prog)
    assert cal["n"] == 1 and abs(cal["factor"] - 1.5) < 0.05
    inp = copy.deepcopy(priest)
    inp["calibration"] = cal
    slower = E.estimate(inp, 3)
    assert slower["end"]["level"] < e["end"]["level"]
    saved = json.loads((tmp_path / "plans.json").read_text())
    assert "market" not in json.dumps(saved)  # game-derived numbers only


def test_review_waits_for_the_first_checkpoint(tmp_path, priest):
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    e = E.estimate(priest, 3)
    store.save(env, "Testpriest-Fixture", e)
    prog = [{"t": e["made_t"], "level": 32.0, "online_s": 0}, {"t": e["made_t"] + 60, "level": 32.0, "online_s": 60}]
    assert store.reviews(env, "Testpriest-Fixture", prog) == []


# ---------------------------------------------------------------- extract on recorded events


def test_extract_on_recorded_events():
    with gzip.open(DATA / "analysis-events.jsonl.gz") as fh:
        rows = [json.loads(x) for x in fh]
    char = "Testpriest-Fixture"
    k = kb.build({"KB_GAME_TABLES": "off"})
    db = prep.build(rows, char, route.reference())
    inp = facts.extract(db, k, route.reference(), cards=False)
    for key in ("level", "xp", "position", "route_ahead", "step_history", "mount", "rules", "progress"):
        assert key in inp
    assert inp["rules"]["quest_xp_share"]["source_url"].startswith("https://")
    json.dumps(inp)  # JSON only
    e = E.estimate(inp, 2)
    assert e.get("supported") in (True, False)


# ---------------------------------------------------------------- the KB's rules


def test_rules_need_a_full_source():
    good = {"statement": "x", "value": 1, "source_url": "https://www.warcrafttavern.com/forever/guides/x/",
            "source_type": "t", "date": "2026-11-18", "confidence": "low", "scope": "forever",
            "last_verified": "2026-11-18"}
    doc = {"rules": {
        "a.good": good, "b.no_url": {**good, "source_url": ""}, "c.bad_scope": {**good, "scope": "retail"},
        "d.off_list": {**good, "source_url": "https://example.org/a"}, "e.unverified": {**good, "last_verified": ""},
        "f.too_sure": {**good, "source_url": "https://conquestcapped.com/x", "confidence": "high"}}}
    rules, bad = kbrules.load_rules([("rules.json", doc)])
    assert list(rules) == ["a.good"] and len(bad) == 5
    k = kb.build({"KB_GAME_TABLES": "off"})
    assert k.rule("riding.apprentice")["value"]["level"] == 40
    assert k.rule("no.such.rule") is None
    hit = k.search("riding apprentice")
    assert any(h["url"] and h["source_type"] for h in hit)


def test_a_level_not_played_yet_needs_the_clients_xp():
    """XP to the cap counts each level not played yet from the client's
    LevelExperience table, never a line through the last two (Hesta: 6,400
    XP short, demo validation 2026-12-07)."""
    from wow_forever_coach import forever

    inp = {"xp_table": {"13": 11400, "14": 5200}}
    assert E.xp_need(inp, 14) == (5200, False)  # read off the character's bar
    assert E.xp_need(inp, 40) == (forever.xp_to_next(40), False)
    assert E.xp_need(inp, 41)[0] > E.xp_need(inp, 40)[0]


def test_a_falling_xp_table_still_ends_a_gain(monkeypatch):
    """A level in play without its bar read gives its XP so far (5200 after
    11400): the line through them fell below 0 at the next level and
    add_xp never finished (the MCP fakes, 2026-11-22). The extrapolation
    (only without the client's table) stays at the last level's need at least."""
    from wow_forever_coach import forever

    monkeypatch.setattr(forever, "xp_to_next", lambda level: None)
    inp = {"xp_table": {"13": 11400, "14": 5200}}
    assert E.xp_need(inp, 15) == (5200, True)
    level, xp, guessed = E.add_xp(inp, 14, 0.0, 50000)
    assert level > 14 and guessed


def test_the_skip_section_says_to_look_before_skipping(priest):
    text = write.fallback(E.estimate(priest, 3))
    assert "### Look at, maybe skip" in text and "Skip or drop" not in text
    assert "skip it only if no later step needs it" in text


@pytest.mark.parametrize("pace_xph,minutes", [(None, None), (0, None), (2000, 30)])
def test_quest_comparison_needs_a_positive_pace(priest, pace_xph, minutes):
    quest = {"quest_id": 1, "name": "Group errand", "elite": True, "level": 32, "xp_full": 1000, "zone": "Elsewhere"}
    hist = [] if pace_xph is None else [{"kind": "questing", "planned_s": 3600, "actual_s": 3600, "xp": pace_xph}]
    # No finished level: no recent rate either (inp's xp_per_hour is the levels' rate).
    inp = {**priest, "route_levels": {}, "levels": [], "xp_per_hour": None, "step_history": hist,
           "open_quests": [quest]}
    plan = E.estimate(inp, 1)
    row = plan["abandon"][0]
    assert row["xp_now"] == 1000 and row["minutes_of_your_xp"] == minutes
    assert ("min of your XP rate" in plan["facts"]["abandon1"]) == (minutes is not None)


@pytest.mark.parametrize("gold", [0, None])
def test_mount_and_session_keep_the_recorded_balance(priest, gold):
    plan = E.estimate({**priest, "gold_copper": gold, "gold_rate": None}, 1)
    assert plan["mount"]["gold_copper"] == plan["start"]["gold_copper"] == gold
    # No gold rate: no projection of the purse at the end (never the start at a rate of 0), and it says why.
    assert plan["end"]["gold_copper"] is None and ("gold_why" in plan["end"]) == (gold is not None)
    target = plan["mount"]["current"]
    assert target["need_copper"] == 1_000_000
    assert target["left_copper"] == (1_000_000 if gold == 0 else None)
    assert target["eta_played_s"] is None


def test_too_little_play_leaves_the_session_gold_unprojected(priest):
    """A gold rate held back for too little play (spending.rate_why): the plan has no end purse, no mount time,
    and its facts and write-up say why."""
    why = "not enough play recorded to know your income: 5 min online across the purse moves, a rate needs 5 h"
    plan = E.estimate({**priest, "gold_copper": 4900, "gold_rate": {"n": 2, "copper_per_hour": None, "why": why,
                                                                    "all_time": {"net_copper_per_hour": None}}}, 8)
    assert plan["end"]["gold_copper"] is None and plan["end"]["gold_why"] == why
    assert plan["facts"]["gold.rate"] == "n/a" and plan["facts"]["gold.rate.why"] == why
    assert plan["mount"]["current"]["eta_played_s"] is None
    assert why in plan["mount"]["current"]["eta_why"]
    assert f"time unknown until more play is recorded ({why})" in write.fallback(plan)


def test_riding_eta_includes_unpaid_earlier_training(priest):
    inp = {**priest, "gold_copper": 0, "gold_rate": {"copper_per_hour": 10_000}}
    for rank, hours in ((0, 1100), (75, 1000)):
        m = E.mounts({**inp, "mount": {**inp["mount"], "riding_skill": rank}}, E.pace(inp))
        apprentice, epic = m["tiers"]
        assert apprentice["eta_played_s"] == (0 if rank else 100 * 3600)
        assert epic["eta_played_s"] == hours * 3600 and epic["target_copper"] == hours * 10_000


def test_plan_and_dungeon_drops_use_gears_values(priest, derived):
    from wow_forever_coach.plan import dungeonview

    gear = derived("gear-priest.json.gz")
    # Two dungeon drops in Gear's top list, read from both lists (which ones moves with the levelling
    # weights: Swinetusk Shank and Raptor's Gaze, weapon setups with an unowned mate, until 2026-12-15).
    views = dungeonview.build(priest)["dungeons"]
    in_dungeons = {d["name"] for b in views for d in b["drops"]}
    planned = {u["name"] for u in priest["upgrades"]}
    pair = set([u["name"] for u in gear["upgrades"] if u["name"] in planned and u["name"] in in_dungeons][:2])
    # Same candidates from Gear through facts.extract and the regular estimate.
    rows = [u for u in priest["upgrades"] if u["name"] in pair]
    originals = {u["name"]: u for u in gear["upgrades"] if u["name"] in pair}
    assert len(rows) == len(originals) == 2
    for u in rows:
        assert (u["gain"], u["value"], u["fit"]) == tuple(originals[u["name"]][k] for k in ("gain", "value", "fit"))
    e = E.estimate({**priest, "upgrades": rows}, 2)
    assert e["gear_mode"] == gear["mode"] and e["gear_spec"] == gear["spec"]["label"]
    # A weapon setup with an unowned mate stays a dungeon target, absent from immediate gear until the
    # character can make the swap.
    later = {u["name"] for u in rows if E.partner_to_get(u)}
    assert not later & {g.get("name") for g in e["gear_now"]}
    drops = [d for b in views for d in b["drops"] if d["name"] in pair]
    assert {d["name"] for d in drops} == pair
    assert all(d["value"] == originals[d["name"]]["value"] for d in drops)

def test_group_schedules_only_whole_trips(priest):
    inp = {**priest, "sessions": [], "rested_xp": 0}
    long = E.estimate(inp, 3, "group")
    trip = next(d for d in long["dungeons"] if d["name"] == long["blocks"][0]["dungeon"])["trip"]
    for delta in (-1, 1):
        plan = E.estimate(inp, (trip["time_s"] + delta) / 3600, "group")
        for b in plan["blocks"]:
            if b["kind"] == "dungeon":
                whole = next(d["trip"] for d in plan["dungeons"] if d["name"] == b["dungeon"])
                assert b["dur_s"] == whole["time_s"] and b["xp"] == whole["xp"]
        assert (plan["blocks"][0].get("dungeon") == long["blocks"][0]["dungeon"]) == (delta > 0)


def test_level_cap_with_empty_route_and_measured_history(priest):
    from wow_forever_coach.plan import dungeonview

    inp = {**priest, "level": 60, "xp": 0, "xp_max": 0, "route_levels": {}, "route_ahead": []}
    for context in (None, "levelling"):
        plan = E.estimate(inp, 3, context=context)
        assert plan["context"] == "max-level-pve" and not plan["supported"]
    panel = dungeonview.build(inp)
    assert panel["pace_xp_per_hour"] is None
    for block in panel["dungeons"]:
        gain = block["gain"]
        assert gain["xp"] == gain["xp_quests"] == gain["xp_kills"] == 0
        assert gain["level_pct"] is None and gain["vs_pace"] is None
    assert any(b["gain"]["run_s"] and b["quests"] for b in panel["dungeons"])
    assert any(h["xp_kills"] for b in panel["dungeons"] for h in b["history"])
    almost = {**inp, "level": 59, "xp": 15_000, "xp_max": 15_100, "xp_table": {"59": 15_100}}
    plan = E.estimate(almost, 3)
    assert plan["supported"] and plan["end"]["level"] == 60 and plan["end"]["xp_gained"] == 100
    gains = [b["gain"] for b in dungeonview.build(almost)["dungeons"]]
    assert max(g["xp"] or 0 for g in gains) == 100


def test_abandon_keeps_the_quests_the_dungeon_trip_counts(priest):
    base = {"zone": "Elsewhere", "level": 32, "xp_full": 100, "last_in_zone_t": 1}
    inp = {**priest, "open_quests": [{**base, "quest_id": 2864, "name": "Tran'rek"},
                                     {**base, "quest_id": 4129, "name": "The Knife Revealed"},
                                     {**base, "quest_id": 2941, "name": "The Borrower"},
                                     {**base, "quest_id": 999999, "name": "Other errand"}],
           "quests_done": []}
    trips = [{"fits_now": True, "gain": {"handins": [{"quest_id": 2864, "prerequisite": True}]}}]
    assert [a["quest_id"] for a in E.abandons(inp, E.pace(inp), trips)] == [999999]
    # The Knife Revealed -> Psychometric Reading, The Borrower -> The Super Snapper FX.
    inp["quests_done"] = [4130, 2944]
    assert {a["quest_id"] for a in E.abandons(inp, E.pace(inp), trips)} == {4129, 2941, 999999}


def test_a_quest_reward_row_keeps_the_quests_levels_apart_from_the_items():
    """Mythology of the Titans read as "handable at 35", the neck's wear
    level (demo validation, 2026-12-07): a quest-reward row carries the
    quest's own level and take-from level next to the item's `req_level`."""
    up = {"name": "A Neck", "item_id": 1, "gain": 3.0, "level": 35, "sources": [
        {"kind": "quest", "quest_id": 92489, "name": "Power Overwhelming", "zone": "Stormwind City",
         "dungeon": True, "level": 38, "req_level": 28}]}
    (d,) = E.dungeon_items({"upgrades": [up]}).values()
    q = d["quests"][0]
    assert (q["req_level"], q["quest_level"], q["quest_min_level"]) == (35, 38, 28)


def test_a_dungeon_item_line_says_the_wear_level_it_waits_for(priest):
    """A mail piece at 40 was offered as a fallback at 36 from the flat
    line (demo validation, 2026-12-07): an item not wearable now says its
    wear level on its dN.itemM line; one wearable now doesn't."""
    e = E.estimate(priest, 3)
    f = E.facts(e)
    seen = 0
    for n, d in enumerate(e["dungeons"], 1):
        for m, it in enumerate(d["top_items"][:3], 1):
            line = f.get(f"d{n}.item{m}")
            if line is None:
                continue
            seen += 1
            assert (f"wear at {it['req_level']}" in line) == (not it["now"] and bool(it["req_level"])), line
    assert seen


def test_no_worn_item_from_battlenet_is_one_cache_entry_with_none_asked(monkeypatch, tmp_path):
    """The pages pass Battle.net's worn ids ([] without it), the MCP None
    without its Battle.net: both are gathered once (sam-dumont/wow-mcp#752)."""
    from wow_forever_coach.plan import facts, planner

    calls = []
    monkeypatch.setattr(facts, "gather", lambda env, char, **k: calls.append(k["battlenet"]) or {"who": {}})
    planner._CACHE.clear()
    env = {"ANALYSIS_STATE_DIR": str(tmp_path), "DEFAULT_CHAR": "Someone-Madeup"}
    try:
        planner.inputs(env, "Someone-Madeup", battlenet=[], mode="leveling", pvp=False)
        planner.inputs(env, "Someone-Madeup", battlenet=None, mode="leveling", pvp=False)
        assert calls == [()]
        planner.inputs(env, "Someone-Madeup", battlenet=[19019], mode="leveling", pvp=False)
        assert calls == [(), (19019,)]
        # The doll's inputs read with Battle.net's profile and without it (its opt-out) are two entries; two
        # callers whose inputs read the same (Views.inputs_key) are one.
        for key in (("on",), ("off",), ("off",)):
            planner.inputs(env, "Someone-Madeup", battlenet=None, mode="leveling", pvp=False,
                           gear_inputs=dict, gear_key=key)
        assert calls == [(), (19019,), (), ()]
    finally:
        planner._CACHE.clear()

def test_saving_a_plan_refreshes_reviews_without_gathering_the_history_again(tmp_path, monkeypatch):
    from wow_forever_coach import answerdeps, plan
    from wow_forever_coach.plan import planner, store

    char = "Someone-Madeup"
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    calls = []
    monkeypatch.setattr(planner, "_CACHE", {})
    monkeypatch.setattr(plan.facts, "gather", lambda *a, **kw: calls.append(char) or {"who": {"char": char}})
    monkeypatch.setattr(store, "review", lambda p, _progress: p)
    with answerdeps.capturing() as deps:
        first = planner.inputs(env, char)
    assert first["plan_reviews"] == []
    store._save(env, {"schema": store.SCHEMA, "plans": {char: [{"made_t": 123}]}})
    assert not answerdeps.holds(deps)
    assert planner.inputs(env, char)["plan_reviews"] == [{"made_t": 123}]
    assert first["plan_reviews"] == [] and calls == [char]
