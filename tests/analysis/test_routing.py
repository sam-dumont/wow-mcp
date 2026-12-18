"""The analyst routed by goal (docs/design/coaching.md, section 7, step 7):
a question names the lanes that answer it, a run can hold only them, every
lane of its own reads its share of the state block, and the synthesis'
plan gives computed numbers a prescription cites by id, never types.

Pure tests first (no data); then two runs on the demo (tests/degraded.py),
about 10 s each."""

from __future__ import annotations

import math

import pytest

from tests import degraded as D
from tests.analysis.test_lanes import demo  # noqa: F401 - the fixture
from wow_forever_coach.analysis import drive, routing, statefiles, synthesis, verify
from wow_forever_coach.mcp import tools


@pytest.mark.parametrize(("goal", "first", "plan"), [
    ("why do I die", ["deaths", "pulls"], False),
    ("how do I get gold for dual spec", ["gold", "talents"], True),  # two subjects: money and spec
    ("why am I so slow", ["kill_speed", "route"], False),
    ("a week to 60 before the raids", ["route", "dungeons"], True),
    ("where did my gold go", ["gold"], False),
    ("which gear upgrades", ["gear"], False),
])
def test_a_goal_routes_to_the_lanes_that_answer_it(goal, first, plan):
    got = routing.route(goal)
    assert got["lanes"] == first and got["plan"] is plan, got
    assert routing.route("") == {"lanes": [], "why": {}, "plan": False}


def test_the_goal_s_lanes_go_first_and_the_others_keep_their_order():
    pack = [{"id": i} for i in ("kill_speed", "pulls", "route", "deaths", "gold")]
    assert [x["id"] for x in routing.order(pack, "why do I die")] == ["deaths", "pulls", "kill_speed", "route",
                                                                       "gold"]
    assert routing.order(pack, "") == pack


def _pack(purse, price_g, rate, hours):
    return {"state": {"as_of": "2026-12-06", "pace": {"level": 48, "hours_per_day": hours,
                                                      "cap_lands": "2026-12-20", "hours_to_cap": 30.0},
                      "calendar": [{"date": "2026-12-09", "in_days": 3, "events": [{"what": "raids open"}]}],
                      "gold": {"purse_copper": purse, "net_per_hour_copper": rate},
                      "unlocks": {"dual_spec": {"rule": "talents.dual_spec", "value": {"level": 40,
                                                                                        "cost_g": price_g}}}},
            "lanes": []}


def test_every_derived_item_is_its_formula_over_its_inputs():
    """Each derived item says its formula and inputs; recomputed here from
    the inputs' values, it gives the item's value. An input unknown leaves
    the item out, never guessed."""
    purse, price_g, rate, hours = 228_011, 50, 1_064, 2.0
    by = {i["id"]: i for i in synthesis.items(_pack(purse, price_g, rate, hours))}
    v = {k: i["value"] for k, i in by.items()}
    gap = max(0, price_g * synthesis.COPPER_PER_GOLD - purse)
    assert v["dual_spec_gap"] == gap and by["dual_spec_gap"]["inputs"] == ["dual_spec_price", "purse"]
    assert v["dual_spec_hours"] == round(gap / rate, 1)
    assert v["dual_spec_days"] == math.ceil(v["dual_spec_hours"] / hours)
    assert v["hours_before_event_1"] == v["event_1_in_days"] * hours
    assert v["cap_after_event_1_days"] == 11  # 20 Dec against 9 Dec
    for i in by.values():
        assert ("from" in i) != ("formula" in i), i
        assert all(x in by for x in i.get("inputs") or []), i
    # No gold rate measured: no hours to earn it, the gap still there.
    none = {i["id"] for i in synthesis.items(_pack(purse, price_g, None, hours))}
    assert "dual_spec_gap" in none and "dual_spec_hours" not in none


def test_a_prescription_step_cites_items_and_a_typed_number_is_refused():
    items = synthesis.items(_pack(228_011, 50, 1_064, 2.0))
    gap = next(i["value"] for i in items if i["id"] == "dual_spec_gap")
    steps, refused = synthesis.check([
        {"do": "Sell the cloth at the auction house", "when": "{event_1}", "amount": "{dual_spec_gap}",
         "why": "dual spec before the raids open", "uses": ["dual_spec_gap", "kept-finding"]},
        {"do": "Farm 30 gold", "when": "this session", "why": "typed", "uses": []},
        {"do": "Farm {made_up}", "when": "now", "why": "no such item", "uses": []},
        {"do": "Train", "when": "now", "why": "x", "uses": ["no-such-key"]},
    ], items, {"kept-finding"})
    assert [s["step"] for s in steps] == [1]
    assert steps[0]["amount"] == verify.fmt(gap, "gold") and steps[0]["when"] == "2026-12-09"
    assert steps[0]["numbers"]["dual_spec_gap"]["formula"] == "max(0, dual_spec_price - purse)"
    assert [r.split(":")[0] for r in refused] == ["step 2", "step 3", "step 4"]
    assert "typed by hand" in refused[0] and "made_up" in refused[1] and "no-such-key" in refused[2]
    # Decision 3: a number of the model's own shows its formula; the server computes it from the items.
    cd = {"id": "per_day", "formula": "ceil(dual_spec_gap / 10000 / event_1_in_days)"}
    steps, refused = synthesis.check([
        {"do": "Save {per_day} gold a day", "when": "now", "why": "dual spec by the raids", "uses": [],
         "derived": [cd]},
        {"do": "Save {x}", "when": "now", "why": "w", "uses": [], "derived": [{"id": "x", "formula": "__import__"}]},
    ], items, set())
    want = math.ceil(gap / 10_000 / 3)
    assert steps[0]["do"] == f"Save {want} ({cd['formula']}) gold a day"
    assert steps[0]["numbers"]["per_day"] == {"value": want, "formula": cd["formula"]}
    assert refused == ["step 2: derived x: __import__ is no numeric plan item"]


def test_a_unit_the_step_already_names_is_said_once():
    """The real run's amount, "{xp_to_cap} XP, about {hours_to_cap} hours", read "379 557 XP XP, about 8.2
    hours hours": the item's unit is left off when the step's own words name it right after the number."""
    pack = _pack(228_011, 50, 1_064, 2.0)
    pack["state"]["pace"]["xp_to_cap"] = 379_557
    items = synthesis.items(pack)
    by = {i["id"]: i for i in items}
    assert (by["xp_to_cap"]["unit"], by["hours_to_cap"]["unit"]) == ("XP", "hours")
    steps, refused = synthesis.check([
        {"do": "Quest to the cap", "when": "{cap_lands}", "amount": "{xp_to_cap} XP, about {hours_to_cap} hours",
         "why": "the cap at the current pace", "uses": []},
        {"do": "Quest to the cap", "when": "{cap_lands}", "amount": "{xp_to_cap} in {hours_to_cap}",
         "why": "the cap at the current pace", "uses": []},
    ], items, set())
    assert refused == []
    xp, h = verify.fmt(379_557, None), verify.fmt(30.0, None)
    assert steps[0]["amount"] == f"{xp} XP, about {h} hours"
    assert steps[1]["amount"] == f"{xp} XP in {h} hours"


def test_goals_order_the_run_and_the_start_says_how_to_focus(demo):  # noqa: F811
    env, call = demo()
    out = call("analysis_brief", {"goals": "why do I die"})
    assert [x.split(":")[0] for x in out["lanes"]][:2] == ["deaths", "pulls"]
    assert out["next"]["lane"] == "deaths"
    assert out["routing"]["focused_run"]["arguments"]["lanes"] == ["deaths", "pulls"]
    # A lane of its own reads its share of the state block, the same values as the block.
    run = drive._load_run(env, D.CHAR)
    st = run["pack"]["state"]
    gold = drive.lane_brief(run, "gold")["state"]
    assert gold["gold"] == st["gold"] and gold["as_of"] == st["as_of"]
    assert drive.lane_brief(run, "kill_speed")["state"] == {"as_of": st["as_of"],
                                                            "pace": {"level": st["pace"]["level"]}}
    # Another lane set on the open run: refused, naming restart.
    with pytest.raises(tools.ToolError, match="restart=true"):
        call("analysis_brief", {"lanes": ["gold"]})


def test_a_focused_run_holds_its_lanes_keeps_the_others_findings_and_renders_the_prescription(demo):  # noqa: F811
    env, call = demo()

    def finish(lanes, findings=(), **answer):
        out = call("analysis_brief", {"lanes": lanes, "restart": True})
        assert out["focused_on"] == lanes and sorted(x.split(":")[0] for x in out["lanes"]) == sorted(lanes)
        for f in findings:
            assert call("propose_finding", {"finding": f})["stored"]
        while out["next"]["pass"] == "lane":
            out = call("analysis_submit", {"pass": "lane", "answer": {"lane": out["lane"]["lane"], "read": "r",
                                                                      "findings": []}})
        assert {x["lane"] for x in out["synthesis"]["lanes"]} == set(lanes)
        return out["synthesis"], call("analysis_submit", {"pass": "synthesis", "answer": {
            "keep": [f["key"] for f in findings], "drop": [], "nudges": [], "patterns": [], "clashes": [],
            **answer}})

    purse = {"key": "purse-in", "title": "Gold in", "claim": "Quests paid {gold_quest_copper:gold}.",
             "fact": "gold.purse", "relevance": 2, "action": None}
    _, done = finish(["gold"], [purse])
    assert done["accepted"] and "purse-in" in done["kept"]
    syn, done = finish(["deaths", "pulls"], prescription=[
        {"do": "Pull one at a time", "when": "this session", "amount": "", "why": "{deaths} on record",
         "uses": ["deaths"]},
        {"do": "Die 3 times less", "when": "now", "why": "typed", "uses": []}])
    assert done["accepted"] and done["retired"] == []
    state = statefiles.load_state(env, D.CHAR)
    assert "purse-in" in state["findings"] and "lanes_run" not in state  # a focused run isn't the first whole one
    deaths = next(i for i in syn["plan_items"] if i["id"] == "deaths")
    assert done["prescription"][0]["why"] == f"{verify.fmt(deaths['value'], None)} deaths on record"
    assert done["prescription_refused"][0].startswith("step 2: a number typed by hand")
    assert state["runs"][-1]["focused_on"] == ["deaths", "pulls"]
