"""Coach round 2 on the profession advice (wow_forever_coach.crafting, wow_forever_coach.options, wow_forever_coach.state): a cooldown craft
seen to sell is worth one per cooldown, a skill-up route doesn't lean on a cooldown craft, each cooldown craft's
next ready time, every money pick with its cash up front, a route past the cap says where it stops, quest ranks,
the tools a recipe needs (an Enchanting rod) and the vendor of every vendor recipe. Recipes, tools and vendors
come from the bundled data, found by their shape, never named or pinned (sam-dumont/wow-mcp#547). Seconds, no store."""

from __future__ import annotations

import math

import pytest

from wow_forever_coach import craftdata, crafting, options, state, trainers, travel
from wow_forever_coach.options import formula

ENCHANTING = 333


def cooldown_spell() -> tuple[int, dict]:
    for sp, r in sorted(craftdata.reference()["recipes"].items()):
        if crafting.cooldown(sp) and r.get("i") and r.get("r"):
            return int(sp), r
    pytest.skip("no cooldown craft in the craft data")


@pytest.fixture
def cd_pick(monkeypatch):
    """A cooldown craft known and priced at a profit, whose demand the test sets."""
    spell, r = cooldown_spell()
    monkeypatch.setattr(crafting, "_makers", lambda line, who: {})
    monkeypatch.setattr(crafting, "_reagent_unit", lambda i, who, m: (100, None, 100))
    monkeypatch.setattr(crafting, "sale_value", lambda i, who: {"proceeds_copper": 50_000, "ah_room": 3,
                                                               "median_copper": 55_000, "deposit_copper": 40})

    def picks(price: dict, sales: dict | None = None):
        who = craftdata.Who(ranks={r["p"]: 300}, known={r["p"]: {spell}}, money=None, prices={r["i"]: price},
                            sales=sales or {})
        got = crafting.money_picks(r["p"], 300, who)
        return got, next((p for p in got["picks"] if p["spell"] == spell), None)

    return spell, r, picks


def test_a_cooldown_craft_seen_to_sell_is_one_per_cooldown_though_the_median_drop_is_0(cd_pick):
    spell, r, picks = cd_pick
    per_cd = round(24 / crafting.cooldown(spell)["cooldown_h"], 3)
    # Listings rose on most day pairs (median drop 0) but left the house on one: one craft per cooldown.
    got, p = picks({"gone_per_day": 0, "gone_pairs": 4, "gone_days": 5, "gone_any": 1})
    assert p["crafts_per_day"] == per_cd and "listings left the house on 1 of 4" in p["demand_from"]
    assert p["gold_per_day_copper"] == round(per_cd * p["profit_per_craft_copper"])
    # A sale in the mail ledger is evidence too, with no scan pair at all.
    _got, p = picks({}, sales={r["i"]: {"sales": 1, "qty": 1, "copper": 5900}})
    assert p["crafts_per_day"] == per_cd and "ForeverDB" in p["demand_from"]
    # No evidence of a sale: no invented demand.
    got, p = picks({"gone_per_day": 0, "gone_pairs": 4, "gone_days": 5, "gone_any": 0})
    assert p is None and got["dropped_no_demand"] >= 1


def test_every_money_pick_is_shown_with_its_cash_up_front(cd_pick):
    _spell, r, picks = cd_pick
    got, p = picks({"gone_per_day": 0, "gone_pairs": 4, "gone_days": 5, "gone_any": 2})
    assert "more" not in got  # no cut: the answer cuts its own lists last
    # What is out before the first sale: a day's crafts (at least one) of materials and deposits.
    per = r.get("n") or 1
    assert p["cash_up_front_copper"] == max(1, math.ceil(p["crafts_per_day"])) * (p["materials_copper"] + per * 40)


def test_the_options_value_a_cooldown_craft_seen_to_sell(monkeypatch):
    spell, r = cooldown_spell()
    who = craftdata.Who(ranks={r["p"]: 300}, caps={r["p"]: 300}, known={r["p"]: {spell}}, side="Alliance",
                        auction_faction="Alliance", money=10**7,
                        prices={r["i"]: {"price_copper": 10**6, "median_copper": 10**6, "median_days": 5,
                                         "gone_per_day": 0, "gone_pairs": 4, "gone_days": 5, "gone_any": 1,
                                         "listed": 10},
                                **{i: {"price_copper": 1} for i, _n in r["r"]}})
    inp = options.Inputs({}, None, who, [], {}, home=("Home",), level=60)
    p = {"profession": craftdata.NAMES[r["p"]], "rank": 300, "cap": 300}
    o = options._recipe_option(inp, p, r["p"], 300, {"cap": 300}, spell, {})
    per_day = formula.val(o["gain"]["crafts_per_day"])
    assert per_day == pytest.approx(24 / crafting.cooldown(spell)["cooldown_h"], abs=1e-3)
    assert formula.val(o["gain"]["copper_per_day"]) > 0 and "listings left" in o["gain"]["sells"]


def test_a_skill_up_route_leans_on_a_cooldown_craft_only_where_nothing_else_gives_the_point():
    spell, r = cooldown_spell()
    line = r["p"]
    prices = {i: {"price_copper": 1} for x in craftdata.reference()["recipes"].values() for i, _n in x.get("r") or []}
    who = craftdata.Who(ranks={line: r["y"]}, caps={line: 300}, known={line: {spell}}, prices=prices)
    cands = crafting._candidates(line, r["y"], who)
    assert all(c.last_resort for c in cands if crafting.cooldown(c.spell))
    # A route that does craft it says the days it takes: one craft per cooldown.
    out = {"steps": [{"spell": spell, "name": r["name"], "from": r["y"], "to": r["y"] + 4, "crafts": 5}],
           "learn": []}
    crafting.add_tools(out, line, who, crafting.Ledger(who))
    h = crafting.cooldown(spell)["cooldown_h"]
    assert out["steps"][0]["days_at_least"] == round(4 * h / 24, 1) == out["cooldown_days"]


def test_a_craft_whose_reagent_comes_from_a_cooldown_craft_is_a_last_resort_unless_the_reagent_is_bought():
    # The 292->300 Tailoring step made 55 Mooncloth for 11 Mooncloth Shoulders: ~5,228 h of cooldowns.
    recipes = sorted(craftdata.reference()["recipes"].items())
    pair = next(((int(sp), r, int(us), u) for sp, r in recipes if crafting.cooldown(sp) and r.get("i") and r.get("r")
                 for us, u in recipes if u.get("p") == r["p"] and u.get("r") and not crafting.cooldown(us)
                 and any(i == r["i"] for i, _n in u["r"])), None)
    if pair is None:
        pytest.skip("no recipe takes a cooldown craft's item")
    spell, r, uspell, u = pair
    line = r["p"]
    mats = {i: {"price_copper": 1} for i, _n in r["r"]} | {i: {"price_copper": 1} for i, _n in u["r"] if i != r["i"]}
    who = craftdata.Who(ranks={line: u["y"]}, caps={line: 300}, known={line: {spell, uspell}}, prices=mats)
    c = next(c for c in crafting._candidates(line, u["y"], who) if c.spell == uspell)
    assert c.makes.get(r["i"]) == spell and c.last_resort  # nobody sells it: made, one per cooldown
    # On the auction house, even dearer than its materials: bought, never made 55 times.
    who = craftdata.Who(ranks={line: u["y"]}, caps={line: 300}, known={line: {spell, uspell}},
                        prices=mats | {r["i"]: {"price_copper": 10_000}})
    c = next(c for c in crafting._candidates(line, u["y"], who) if c.spell == uspell)
    assert r["i"] not in c.makes and not c.last_resort


def test_each_cooldown_craft_says_when_it_is_ready_again():
    spell, r = cooldown_spell()
    last = 1_800_000_000.0

    def ask(**q):
        return [{"item_id": r["i"], "last_record_t": last}] if q.get("group_by") == ["item_id"] else []

    row = next(x for x in state.cooldowns(ask, r["p"], last + 60) if x["spell_id"] == spell)
    from datetime import UTC, datetime

    ready = datetime.fromtimestamp(last + r["cd"] / 1000, UTC).isoformat(timespec="minutes").replace("+00:00", "Z")
    assert row["ready"] == ready and row["cooldown_h"] == round(r["cd"] / 3_600_000, 1)
    assert next(x for x in state.cooldowns(ask, r["p"], last + r["cd"]) if x["spell_id"] == spell)["ready"] == "now"


def test_a_quest_rank_lifts_the_cap_where_the_guide_trains_none():
    for line in craftdata.NAMES:
        q = trainers.quest_rank(line, "Alliance")
        g = crafting.guide(line) or {}
        trained = {x.get("max") for s in g.get("steps") or [] for x in s.get("goals") or [] if x["t"] == "train"}
        if not q or q["max"] in trained:
            continue
        who = craftdata.Who(ranks={line: q["from"] - 5}, caps={line: q["from"]}, known={line: set()}, side="Alliance")
        rt = crafting.route(line, q["from"] - 5, q["max"], who)
        t = next(t for t in rt["train"] if t.get("quest"))
        assert (t["from"], t["max"], t["quest"]["quest"]) == (q["from"], q["max"], q["quest"])
        assert t["quest"]["needs_level"] and t["quest"]["source_url"]
        return
    pytest.skip("no quest rank the guides miss in the KB")


def test_a_route_past_a_cap_nothing_lifts_says_where_and_why_it_stops():
    out = {"train": [], "complete": True}
    crafting.capped(out, 225, 300)
    assert out["complete"] is False and out["reached"] == 225 and "225" in out["why"]
    out = {"train": [{"max": 300}], "complete": True}
    crafting.capped(out, 225, 300)
    assert out["complete"] is True


def test_a_tool_category_counts_its_better_items():
    """tools/craft_reference/export.py: a category's items are those of the same type whose mask covers it."""
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "tools")]
    # Load by path under its own name: another test may already hold a different `export` module.
    spec = importlib.util.spec_from_file_location("craft_reference_export", root / "tools" / "craft_reference" / "export.py")
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)

    cats = [{"ID": "1", "Name_lang": "Low Rod", "TotemCategoryType": "3", "TotemCategoryMask": "1"},
            {"ID": "2", "Name_lang": "High Rod", "TotemCategoryType": "3", "TotemCategoryMask": "3"},
            {"ID": "3", "Name_lang": "Hammer", "TotemCategoryType": "24", "TotemCategoryMask": "1"}]
    sparse = {"10": {"TotemCategoryID": "1"}, "20": {"TotemCategoryID": "2"}, "30": {"TotemCategoryID": "3"},
              "40": {"TotemCategoryID": "0"}}
    recipes = {"7": {"p": 333}, "8": {"p": 185}}
    totems = [{"SpellID": "7", "RequiredTotemCategoryID_0": "1", "RequiredTotemCategoryID_1": "0", "Totem_0": "0",
               "Totem_1": "0"},
              {"SpellID": "8", "RequiredTotemCategoryID_0": "0", "RequiredTotemCategoryID_1": "0", "Totem_0": "40",
               "Totem_1": "0"}]
    tools = export.tool_tables(totems, cats, sparse, recipes)
    assert tools == {"1": {"name": "Low Rod", "items": [10, 20]}}
    assert recipes["7"]["tc"] == [1] and recipes["8"]["ti"] == [40]


def rod_recipe() -> tuple[int, str, list[int]]:
    """An Enchanting recipe that needs a rod (a tool category), and the rod's items."""
    for sp, r in sorted(craftdata.reference()["recipes"].items(), key=lambda kv: kv[1]["y"]):
        if r.get("p") == ENCHANTING and r.get("tc"):
            key, items, _name = crafting.tools_of(sp)[0]
            return int(sp), key, items
    pytest.skip("no Enchanting recipe with a tool in the craft data")


def test_a_route_gets_the_tools_its_crafts_need_once_and_none_held():
    spell, key, items = rod_recipe()
    r = craftdata.recipe(spell)
    prices = {i: {"price_copper": 100} for x in craftdata.reference()["recipes"].values()
              for i, _n in x.get("r") or []}
    prices.update({i: {"price_copper": 100} for i in items})
    out = {"steps": [{"spell": spell, "name": r["name"], "from": r["y"], "to": r["y"] + 1, "crafts": 1},
                     {"spell": spell, "name": r["name"], "from": r["y"] + 1, "to": r["y"] + 2, "crafts": 1}],
           "learn": []}
    who = craftdata.Who(ranks={ENCHANTING: r["y"]}, known={ENCHANTING: {spell}}, prices=prices, side="Alliance")
    led = crafting.Ledger(who)
    crafting.add_tools(out, ENCHANTING, who, led)
    (t,) = [t for t in out["tools"] if t["key"] == key]
    assert t["copper"] is not None and t["via"] in ("craft", "vendor", "ah")
    assert led.need  # booked: its materials, or the tool itself
    held = craftdata.Who(ranks={ENCHANTING: r["y"]}, known={ENCHANTING: {spell}}, prices=prices, ids={items[-1]})
    out2 = {"steps": out["steps"], "learn": []}
    crafting.add_tools(out2, ENCHANTING, held, crafting.Ledger(held))
    assert next(t for t in out2["tools"] if t["key"] == key)["via"] == "held"


def test_every_vendor_recipe_on_a_route_names_its_vendor():
    rv = travel.reference().get("recipe_vendors") or {}
    for sp, r in sorted(craftdata.reference()["recipes"].items()):
        pats = [p for p in craftdata.reference()["_teaches"].get(int(sp), []) if str(p) in rv]
        if not pats or str(pats[0]) not in (craftdata.reference().get("pattern_vendor") or {}):
            continue
        who = craftdata.Who(ranks={r["p"]: 1}, known={r["p"]: set()}, side=None)
        e = crafting._pattern_entry(pats[0], who)
        if e["kind"] != "vendor":
            continue
        sellers = travel.pattern_vendors(pats[0], None)
        assert e["vendor"] in {s["npc"] for s in sellers}
        recorded = [s for s in sellers if s["seen"] == travel.RECORDED]
        if recorded:
            assert e["seen"] == travel.RECORDED  # Polestar's recordings first
        return
    pytest.skip("no vendor pattern in both the craft and travel data")


def test_a_reagent_beyond_what_the_house_lists_is_short_with_fishing_as_the_other_way():
    # Cooking 130->300 for 2g84s leaned on 102 Raw Rockscale Cod at 5c: one cheap stack is not a hundred.
    vendor = craftdata.reference().get("vendor") or {}
    raw = next(i for r in sorted(craftdata.reference()["recipes"].values(), key=lambda r: r.get("g") or 0)
               if r.get("p") == crafting.COOKING for i, _n in r.get("r") or () if str(i) not in vendor)
    other = next(i for r in craftdata.reference()["recipes"].values() if r.get("p") == ENCHANTING
                 for i, _n in r.get("r") or () if str(i) not in vendor)
    prices = {raw: {"price_copper": 5, "listed": 20}, other: {"price_copper": 5, "listed": 20}}
    who = craftdata.Who(prices=prices, held={"bags": {}, "bank": {}}, fishing=0)
    row = crafting.Ledger(who).row(raw, 100)
    assert (row["ah_listed"], row["beyond_listed"], row["cost_copper"]) == (20, 80, 5 * 20)
    assert row["other_way"]["fishing_skill"] == 0 and "not learned" in row["other_way"]["say"]
    summary = crafting.mats_summary([row], who)
    assert summary["cost_copper"] == 100 and any("beyond the 20 listed" in u for u in summary["unpriced"])
    # Within what is listed: priced in full, nothing short; not a Cooking reagent: no other way said.
    assert "beyond_listed" not in crafting.Ledger(who).row(raw, 20)
    assert "other_way" not in crafting.Ledger(who).row(other, 100)
    # The sheet's Fishing rank, 0 when the sheet lists professions without it, None with no sheet.
    assert crafting.who_from({"professions": [{"name": "Fishing", "skill_id": 356, "rank": 150}]}, None,
                             None).fishing == 150
    assert crafting.who_from({"professions": [{"name": "Cooking", "rank": 1}]}, None, None).fishing == 0
    assert crafting.who_from({}, None, None).fishing is None
