"""The options layer, its joins and the plan over days (wow_forever_coach.options,
docs/design/coaching.md step 3b). A fixture character on a fixture travel
reference; the cooldown recipe is read from the bundled craft data, never
named or pinned (sam-dumont/wow-mcp#547). Seconds, no store."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from wow_forever_coach import craftdata, crafting, options, travel
from wow_forever_coach.options import formula, horizon
from wow_forever_coach.plan import vsguide

TODAY = date(2026, 12, 6)
HOME, PORT, GLADE, SNOW = 1, 2, 9, 52


def cooldown_recipe() -> tuple[int, dict, int, int]:
    """A recipe with a cooldown of a day or more, taught by a pattern, with reagents: (spell, recipe,
    pattern item, the pattern's skill)."""
    ref = craftdata.reference()
    for sp, r in sorted(ref["recipes"].items(), key=lambda kv: (kv[1].get("p") != 197, kv[0])):
        if (r.get("cd") or 0) >= 24 * 3_600_000 and r.get("r") and r.get("i"):
            for p in ref["_teaches"].get(int(sp), []):
                skill = ref["patterns"][str(p)][1]
                if isinstance(skill, int):
                    return int(sp), r, p, skill
    pytest.skip("no cooldown recipe taught by a pattern in the craft data")


@pytest.fixture
def world(monkeypatch):
    spell, r, pattern, skill = cooldown_recipe()
    node = {"continent": 1, "side": "both"}
    ref = {"schema": 1,
           "taxi_nodes": {str(HOME): {**node, "name": "Home, Homeland", "zone": "Homeland", "map": 10, "x": 50, "y": 50},
                          str(PORT): {**node, "name": "Port, Coast", "zone": "Coast", "map": 11, "x": 50, "y": 50},
                          str(GLADE): {**node, "name": "Glade, Woodland", "zone": "Woodland", "map": 12, "x": 50,
                                       "y": 50},
                          str(SNOW): {**node, "name": "Snowtown, Snowland", "zone": "Snowland", "map": 13, "x": 60,
                                      "y": 40}},
           "taxi_paths": [[HOME, PORT, 100], [PORT, GLADE, 300], [GLADE, SNOW, 200]],
           "recipe_vendors": {str(pattern): {"name": "Pattern", "line": r["p"], "skill": skill,
                                             "vendors": [{"npc": 900, "copper": 20000, "recorded": True}]},
                              "1": {"name": "Rep pattern", "line": 999, "skill": 1, "vendors": [{"npc": 903}],
                                    "rep": {"faction": 77, "name": "Fixture Kin", "standing": 5}}},
           "npcs": {"900": {"name": "Snow Seller", "side": "both", "map": 13, "zone": "Snowland", "x": 61, "y": 37},
                    "903": {"name": "Kin Quartermaster", "side": "both", "map": 12, "zone": "Woodland", "x": 50,
                            "y": 51}}}
    monkeypatch.setattr(travel, "_ref", ref)
    profit_item = {"price_copper": 200000, "median_copper": 200000, "median_days": 5, "gone_per_day": 3,
                   "gone_pairs": 4, "gone_days": 5, "listed": 10}
    prices = {r["i"]: profit_item, **{i: {"price_copper": 100} for i, _n in r["r"]}}
    who = craftdata.Who(ranks={r["p"]: skill}, caps={r["p"]: 300}, known={r["p"]: set()}, side="Alliance",
                        prices=prices, money=30000, auction_faction="Alliance", flight_nodes={HOME, PORT},
                        flight_times={(HOME, PORT): {"median_s": 120, "n": 3}})
    raid = (TODAY + timedelta(days=10)).isoformat()
    block = {"as_of": TODAY.isoformat(), "for": {"faction": "Alliance"},
             "calendar": [{"date": raid, "in_days": 10, "events": [{"what": "raids open", "src": "https://x"}]}],
             "pace": {"level": 50, "xp_to_cap": 400000, "xp_per_hour": 40000, "hours_per_day": 3.0,
                      "hours_to_cap": 10.0, "cap_lands": (TODAY + timedelta(days=4)).isoformat()},
             "reputations": {"standings": [], "gates": [
                 {"rule": "dungeon.fixture.rep_requirement", "faction": "Fixture Kin", "standing": "Neutral",
                  "state": "not met", "points_to_go": 1200, "src": "https://y", "on": "2026-10-20"}]},
             "unlocks": {"flight_paths": {"nodes": [{"id": HOME}, {"id": PORT}]},
                         "dual_spec": {"bought": "unknown", "value": {"level": 40, "cost_g": 50}, "src": "https://z",
                                       "rule": "talents.dual_spec"}, "attunements": []},
             "professions": {"professions": [{"profession": craftdata.NAMES[r["p"]], "rank": skill, "cap": 300,
                                              "cooldowns": [{"spell_id": spell, "cooldown_h": r["cd"] / 3.6e6,
                                                             "learn_skill": skill, "last_craft": "none recorded"}]}]},
             "gold": {"purse_copper": 30000, "net_per_hour_copper": 1000}}
    inp = options.Inputs(block, TODAY, who, [], {"fixture kin": {"per_hour": 600.0}}, home=("Home",), level=50)
    return {"inp": inp, "spell": spell, "recipe": r, "pattern": pattern, "built": options.build(inp)}


def test_a_cooldown_recipe_one_trip_away_is_priced_in_full(world):
    o = next(o for o in world["built"]["options"] if o.get("spell_id") == world["spell"])
    assert o["kind"] == "recipe" and o["pattern"]["vendor"] == "Snow Seller" and o["zone"] == "Snowland"
    assert formula.val(o["cost"]["pattern_copper"]) == 20000
    assert formula.val(o["cooldown_h"]) == crafting.cooldown(world["spell"])["cooldown_h"]
    # The income: one craft a cooldown, the house's median less its cut, the materials at the house's price.
    per_day = formula.val(o["gain"]["crafts_per_day"])
    assert per_day == pytest.approx(24 / formula.val(o["cooldown_h"]), abs=1e-3)
    assert formula.val(o["gain"]["copper_per_day"]) == round(formula.val(o["gain"]["profit_per_craft_copper"])
                                                            * per_day)
    # The way: the vendor's flight path isn't known, so fly to the known one a direct flight links and ride on.
    t = o["travel"]
    assert t["node"] == SNOW and t["known"] is False and t["fly_to_id"] == PORT
    assert formula.val(t["fare_copper"]) == 100 and formula.val(t["flight_s"]) == 120
    assert "Glade" in t["then"] and "Snowtown" in t["then"]


def test_the_reputation_opens_its_gate_at_the_measured_pace(world):
    o = next(o for o in world["built"]["options"] if o["kind"] == "reputation")
    assert o["opens"][0]["rule"] == "dungeon.fixture.rep_requirement" and o["zone"] == "Woodland"
    assert formula.val(o["time"]["rep_h"]) == 2.0  # 1200 points at 600 an hour
    assert {"goal": "access", "opens": ["dungeon.fixture.rep_requirement"]} in o["serves"]


def test_the_trip_joins_the_recipe_the_reputation_and_the_flight_paths(world):
    """The Mooncloth join on a fixture: one trip past the woodland (reputation) to the snow vendor (pattern),
    the two flight paths learned on the way, the travel counted once, and the cooldown's crafts that pay the
    dual spec still short."""
    built = world["built"]
    by = {o["id"]: o for o in built["options"]}
    (j,) = built["joins"]
    kinds = sorted(by[m]["kind"] for m in j["members"])
    assert kinds == ["flight_path", "flight_path", "recipe", "reputation"]
    tr = j["travel"]
    assert formula.val(tr["alone_copper"]) == 200 and formula.val(tr["together_copper"]) == 100
    assert formula.val(tr["saved_copper"]) == 100
    # Hours: the reputation's 2 h and the flight in once (120 s); the rides aren't timed and say so.
    assert formula.val(j["time_h"]) == round(2.0 + 120 / 3600, 1)
    assert any(u.endswith(".h") for u in j["time_unknown"])
    rec = next(by[m] for m in j["members"] if by[m]["kind"] == "recipe")
    short = 500000 - 30000
    profit = formula.val(rec["gain"]["profit_per_craft_copper"])
    (pays,) = j["pays"]
    assert formula.val(pays["crafts"]) == math.ceil(short / profit)


def test_every_derived_number_recomputes(world):
    built = world["built"]
    built["horizon"] = horizon.spread(built, world["inp"].block, TODAY, TODAY + timedelta(days=13), 3.0, "said")
    nums = formula.derived(built)
    assert len(nums) > 20
    assert all(formula.recompute(n)["ok"] for n in nums), [formula.recompute(n) for n in nums
                                                           if not formula.recompute(n)["ok"]]


def test_the_days_carry_the_trip_the_cooldowns_and_the_purchase(world):
    built = world["built"]
    block = world["inp"].block
    h = horizon.spread(built, block, TODAY, TODAY + timedelta(days=13), 3.0, "the player's words")
    days = [d for d in h["days"] if "date" in d]
    first = days[0]
    assert first["date"] == TODAY.isoformat() and any(x["ref"] == built["joins"][0]["id"] for x in first["do"])
    cd = formula.val(next(o for o in built["options"] if o.get("spell_id") == world["spell"])["cooldown_h"])
    craft_days = [d["date"] for d in days for x in d["do"] if x["what"].startswith("craft ")]
    want = [(TODAY + timedelta(days=int(k * cd // 24))).isoformat() for k in range(math.ceil(14 * 24 / cd))
            if k * cd < 14 * 24]
    assert craft_days == want
    # Never spends what it hasn't got; the purchase lands on the first day the gold covers it.
    golds = [formula.val(d["gold_copper"]) for d in h["days"] if "gold_copper" in d]
    assert min(golds) >= 0
    bought = h["summary"]["dual_spec_bought"]
    assert bought == next(d["date"] for d in days if any(x["what"].startswith("Buy dual spec") for x in d["do"]))
    raid = block["calendar"][0]["date"]
    assert h["days"][[d.get("date") or d.get("from") for d in h["days"]].index(raid)].get("events") == ["raids open"]
    assert h["summary"]["dual_spec_before_raid"] == (bought <= raid)
    # Levelling takes the hours left: the trip's day levels less.
    assert first["levelling_h"] < 3.0 and formula.val(h["summary"]["levelling_h"]) < 14 * 3.0


def test_a_task_waits_for_the_gold(world):
    block = {**world["inp"].block, "gold": {"purse_copper": 0, "net_per_hour_copper": 0}}
    h = horizon.spread(world["built"], block, TODAY, TODAY + timedelta(days=2), 3.0, "said")
    assert any("short of gold" in u["why"] for u in h["unplaced"])


def test_the_horizon_is_the_date_asked():
    assert horizon.end_date(TODAY, None, "2026-12-09") == date(2026, 12, 9)
    assert horizon.end_date(TODAY, 30, None) == TODAY + timedelta(days=29)
    with pytest.raises(ValueError):
        horizon.end_date(TODAY, None, "2026-12-01")


def test_formulas_are_arithmetic_only():
    assert formula.evaluate("ceil(470000 / 53000) * 95 / 24") == math.ceil(470000 / 53000) * 95 / 24
    assert formula.evaluate("a * b", {"a": 2, "b": {"v": 3}}) == 6
    for bad in ("__import__('os')", "a.b", "2 ** 9999", "x", "[1]"):
        with pytest.raises(ValueError):
            formula.evaluate(bad)
    assert formula.close("106", 106.3) and not formula.close("106", 107)
    assert formula.close("8.9", 8.87) and not formula.close("8.9", 8.8)


def test_a_kb_range_says_its_own_label(monkeypatch):
    """sam-dumont/wow-mcp#578: a KB range a client table backs isn't called official."""
    from wow_forever_coach.kb import rules as kbrules

    rule = {"label": "official", "labels": {"Old Ruins": "client data", "New Keep": "official"}}
    monkeypatch.setattr(kbrules, "static_rule", lambda name: rule if name == vsguide.KB_RANGES else None)
    area = {"levels": [15, 22], "levels_from": "kb", "can_enter": 15}
    assert vsguide.levels({**area, "name": "Old Ruins"})["recommended"]["from"] == "group_finder"
    assert vsguide.levels({**area, "name": "Old Ruins"})["recommended"]["label"] == "client data"
    assert vsguide.levels({**area, "name": "New Keep"})["recommended"]["from"] == "official"
    monkeypatch.setattr(kbrules, "static_rule", lambda name: {"label": "3 guides agree"})
    assert vsguide.levels({**area, "name": "Old Ruins"})["recommended"]["from"] == "guide"


def _opt(oid, what, node, cost=None, serves=(), profession=None, kind="recipe", h=0.0):
    return {"id": oid, "what": what, "kind": kind, "profession": profession, "prereqs": [], "gain": {},
            "time": {"craft_h": formula.num(h, src="fixture")} if h else {},
            "cost": {k: formula.num(v, src="fixture") for k, v in (cost or {}).items()},
            "travel": {"node": node, "known": True}, "serves": [{"goal": g} for g in serves]}


def test_one_professions_skill_routes_count_once_and_a_pattern_no_goal_wants_rides_no_trip(world):
    # Exam q2: j1 summed two Tailoring routes from the same rank (41 g each) and a 207 g one into "308 g"; nine
    # grey Stormsewn patterns no goal wanted made a trip of their own.
    opts = [_opt("o1", "Learn A", SNOW, {"skill_copper": 400, "pattern_copper": 20}, ["skill:T"], "T"),
            _opt("o2", "Learn B", SNOW, {"skill_copper": 900}, ["skill:T"], "T"),
            _opt("o3", "Learn C", SNOW, {"skill_copper": 50}, ["skill:K"], "K"),
            _opt("o4", "Learn grey", SNOW, {"pattern_copper": 7}),
            _opt("o5", "Learn grey 2", GLADE, {"pattern_copper": 7})]
    (j,) = options.joins(opts, {})
    assert j["members"] == ["o1", "o2", "o3"]
    assert formula.val(j["gold_cost_copper"]) == 900 + 20 + 50
    assert formula.recompute(j["gold_cost_copper"])["ok"]


def test_a_trip_short_of_gold_places_the_options_the_purse_covers(world):
    cheap = _opt("o1", "Learn the cheap pattern", SNOW, {"skill_copper": 100, "pattern_copper": 200}, ["dual_spec"],
                 "T", h=1.0)
    dear = _opt("o2", "Learn the dear one", SNOW, {"skill_copper": 10**7}, ["skill:T"], "T", h=1.0)
    built = {"options": [cheap, dear], "goals": [], "joins": options.joins([cheap, dear], {})}
    block = {**world["inp"].block, "gold": {"purse_copper": 1000, "net_per_hour_copper": 0}}
    h = horizon.spread(built, block, TODAY, TODAY + timedelta(days=2), 3.0, "said")
    done = [x["ref"] for d in h["days"] if "date" in d for x in d["do"]]
    assert "o1" in done and "o2" not in done
    why = {u["ref"]: u["why"] for u in h["unplaced"]}
    assert why[built["joins"][0]["id"]].startswith("split") and "short of gold" in why["o2"]


def test_a_vendor_pattern_the_house_takes_none_of_is_no_option(world, monkeypatch):
    # The Stormsewn patterns of exam q2: a profit per craft, but the house took 0 a day.
    line = world["recipe"]["p"]
    ref = craftdata.reference()
    item, spell = next((int(p), t[0]) for p, t in sorted(ref["patterns"].items())
                       if (ref["recipes"].get(str(t[0])) or {}).get("p") == line and not crafting.cooldown(t[0])
                       and isinstance(t[1], int))
    travel._ref["recipe_vendors"][str(item)] = {"name": "Grey", "line": line, "skill": 1,
                                                "vendors": [{"npc": 900, "copper": 5, "recorded": True}]}

    def profit(takes):
        return lambda sp, who: {"profit_copper": formula.num(10, src="fixture"),
                                "house_takes_per_day": formula.num(takes, src="fixture")}

    monkeypatch.setattr(options, "_line_profit", profit(0))
    assert spell not in {o.get("spell_id") for o in options.recipes(world["inp"], {})}
    monkeypatch.setattr(options, "_line_profit", profit(2))
    assert spell in {o.get("spell_id") for o in options.recipes(world["inp"], {})}


def test_the_purse_buys_the_earner_before_patterns_that_only_add_skill(world):
    # Exam q2: the split trip's members went in after everything else, so day 1 spent the purse on patterns that
    # only add skill points and left the one dual-spec earner "short of gold".
    earner = _opt("o1", "Learn the earner", SNOW, {"skill_copper": 300, "pattern_copper": 200}, ["skill:T"], "T",
                  h=1.0)
    earner["serves"].append({"goal": "dual_spec", "copper_per_day": 5000})
    dear = _opt("o2", "Learn the dear one", SNOW, {"skill_copper": 10**7}, ["skill:T"], "T", h=1.0)
    filler = _opt("o3", "Learn a skill pattern", GLADE, {"pattern_copper": 800}, ["skill:K"], "K", h=1.0)
    goals = [{"id": "skill:K"}]
    built = {"options": [earner, dear, filler], "goals": goals, "joins": options.joins([earner, dear], {})}
    block = {**world["inp"].block, "gold": {"purse_copper": 1000, "net_per_hour_copper": 0}}
    h = horizon.spread(built, block, TODAY, TODAY + timedelta(days=2), 3.0, "said")
    done = {x["ref"]: x for d in h["days"] if "date" in d for x in d["do"]}
    assert "o1" in done and "o3" not in done
    # The pattern's own price is said apart from the skill points it waits on.
    assert done["o1"]["of"] == {"skill_copper": 300, "pattern_copper": 200}
    assert -done["o1"]["copper"] == sum(done["o1"]["of"].values())
