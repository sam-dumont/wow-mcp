"""The professions tool on the fake stores (tests/mcp/fakes.py): a Tailoring
60 character with no recipe list, no bag counts and no scan."""

import pytest

from tests.mcp import fakes
from wow_forever_coach import ahsource, crafting
from wow_forever_coach.mcp import geartools, tools
from wow_forever_coach.mcp.store import Store


@pytest.fixture(scope="module")
def ctx():
    f = fakes.FakeStores()
    yield tools.Ctx(store=Store(vl_url=f.url))
    f.close()


def test_the_skill_up_follows_polestars_guide_and_says_what_it_lacks(ctx):
    out = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "tailoring", "target": 100})
    (p,) = out["professions"]
    assert (p["profession"], p["skill"], p["target"]) == ("Tailoring", 60, 100)
    crafts = p["route"]["crafts"]
    # Polestar 0.4.4's route: the 55-80 bracket is levelled by making the Woolen Cloth bolts the capes take
    # later; no cape before 75, where it is learnt.
    assert crafts[0]["craft"] == "Bolt of Woolen Cloth" and crafts[0]["skill_to"] == 80
    assert all(c["skill_from"] >= 75 for c in crafts if c["craft"] == "Woolen Cape")
    assert [c["skill_from"] for c in crafts] == sorted(c["skill_from"] for c in crafts)
    assert crafts[-1]["skill_to"] == 100
    # Journeyman (cap 150) at 75, from the trainers data.
    assert [(t["rank"], t["copper"]) for t in p["route"]["train"]] == [(2, 500)]
    artisan = next(r for r in p["trainer_ranks"] if r["rank"] == 4)
    assert artisan["copper"] == 50000
    assert p["recipes_known"] is None and p["recipes_unlock"]
    assert out["inventory"]["counts_known"] is False and out["inventory"]["unlock"]
    assert out["auction_house"]["prices_known"] is False
    assert "Wool Cloth" in p["gold"]["unpriced"]
    assert p["gold"]["line"].startswith("Tailoring 60 → 100: ~")
    # The fake character has no purse moves with online time: hours said, the route weighs gold only.
    assert p["gold"]["craft_hours"] > 0 and p["gold"]["time_ignored"]
    assert "route by gold only" in p["gold"]["line"]
    assert "Bolt of Woolen Cloth (60 → 80)" in p["next_step"]


def test_one_item_craft_or_buy(ctx):
    out = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "Tailoring",
                                          "item": "Gloves of Meditation"})
    it = out["professions"][0]["item"]
    assert (it["item_id"], it["spell_id"], it["needs_skill"]) == (4318, 3852, 105)
    assert it["recipe"]["trainer_skill"] == 105
    assert it["recipe"]["selected"]["source"].endswith("/1.60.1.71091/trainers.json")
    assert it["bind_on_pickup"] is False


def test_a_bad_profession_is_refused(ctx):
    with pytest.raises(tools.ToolError, match="profession is one of"):
        tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "Basket weaving"})


def test_latest_keeps_an_old_price_with_its_day():
    rows = [{"item_key": "4306", "lo": 150, "scan_day": "2026-11-01", "t": "2026-11-01T10:00:00Z",
             "ruleset": "PvE", "faction": "Alliance"},
            {"item_key": "4306", "lo": 120, "scan_day": "2026-11-20", "t": "2026-11-20T10:00:00Z",
             "ruleset": "PvE", "faction": "Alliance"},
            {"item_key": "2592", "lo": 60, "scan_day": "2026-11-01", "t": "2026-11-01T10:00:00Z",
             "ruleset": "PvE", "faction": "Alliance"}]
    now = 1795435200.0  # 2026-11-23
    got = ahsource.latest(rows, "Alliance", now)
    assert got[4306]["price_copper"] == 120 and got[4306]["seen_day"] == "2026-11-20"
    assert got[2592]["days_ago"] >= 20  # gone from on_sale, still a price for a craft
    assert ahsource.latest(rows, "Horde", now) == {}


def test_resale_at_226_values_owned_bolts_and_compares_actual_bag_variants(ctx, monkeypatch):
    sheet = {"professions": [{"skill_id": 197, "rank": 226, "max_rank": 300, "max_rank_from": "sheet"}],
             "recipes": [{"profession": "Tailoring", "known": [12079, 3865]}], "faction": "Alliance"}
    prices = {i: {"price_copper": c, "median_copper": c, "seen_day": "2026-12-05", "days_ago": 0}
              for i, c in ((10051, 18700), (4339, 2786), (4338, 500), (14468, 4503),
                           (254074, 11300), (254073, 49500), (14048, 2783), (9210, 6467), (14227, 9696))}
    g = {"early": None, "sheet": sheet, "held": {"counts": {"bags": {4339: 3}, "bank": {}}},
         "market": {"scan": {"day": "2026-12-05", "faction": "Alliance", "ruleset": "PvE"},
                    "latest": prices, "items": prices}}
    monkeypatch.setattr(geartools, "_gear_inputs", lambda *args: g)

    def call(item):
        out = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "Tailoring", "target": 240,
                                              "compare_sales": True, "item": item})
        return out["professions"][0]

    red = call("10051")
    q = red["item"]["quote"]
    assert q["cash_for_materials_copper"] == 2 * 2786 + 4100
    # The bag sells at its median 1g 87s less the 5% cut (935c) and the 24 h deposit: its vendor price 25s
    # times 12 two-hour spans times 5% (1500c).
    vendor = crafting.vendor_sell(10051)  # the client's SellPrice, from the refreshed craft data
    proceeds = 18700 - 935 - vendor * 12 * 5 // 100
    assert (q["median_unit_copper"], q["deposit_copper"], q["vendor_unit_copper"]) == (
        18700, vendor * 12 * 5 // 100, vendor)
    assert (q["materials_copper"], q["after_cut_copper"], q["margin_after_cut_copper"]) == (
        18030, proceeds, proceeds - 18030)
    assert (q["materials_with_subcrafts_copper"], q["margin_with_subcrafts_after_cut_copper"]) == (
        16600, proceeds - 16600)
    assert q["ah_can_take"] == 0  # nothing says how many are listed: none to the auction house
    assert (q["yellow"], q["grey"], q["skill_up_pct_now"], q["expected_crafts"]) == (210, 240, 46.7, 98)
    assert red["sale_comparison"]["known"][0]["spell_id"] == 12079
    cord = red["sale_comparison"]["to_learn"][0]
    assert (cord["item"], cord["learning"]["copper"], cord["margin_after_cut_copper"],
            cord["expected_crafts"]) == ("Ghostweave Cord", 11300, 49500 - 2475 - crafting.deposit(254073)
                                         - cord["materials_copper"], 16)
    plain = call("Mageweave Bag")["item"]
    assert plain["item_id"] == 10050 and {m["item_id"] for m in plain["matches"]} >= {10050, 10051, 254035}
    assert "matches" in call("mageweave")["item"]
    search = {"char": fakes.CHAR, "profession": "Tailoring", "target": 240, "compare_sales": True,
              "item": "mage weave bags", "limit": 1}
    first = tools.call(ctx, "professions", search)["professions"][0]
    later = tools.call(ctx, "professions", {**search, "offset": 1})["professions"][0]
    assert first["item"]["next_offset"] == 1 and later["item"]["matches"] != first["item"]["matches"]
    assert first["sale_comparison"]["pages"]["to_learn"]["next_offset"] == 1
    assert first["sale_comparison"]["to_learn"] != later["sale_comparison"]["to_learn"]
    assert first["sale_comparison"]["counts"]["unverified_access"] > 0
    rune = call("Runecloth Bag")["item"]
    assert (rune["needs_skill"], rune["quote"]["yellow"], rune["quote"]["grey"]) == (215, 230, 260)
    assert rune["quote"]["margin_after_cut_copper"] is None
    pattern = call("Runecloth Reagent Bag")["item"]["recipe"]["selected"]
    assert (pattern["npc"], pattern["price"], pattern["kind"]) == (
        "Mivin Shadowweave", "60 Merchant's Favor", "currency_vendor")
    assert pattern["source"].startswith("https://foreverdb.net/")
    from wow_forever_coach.mcp import proftools

    monkeypatch.setattr(proftools, "_crafted_gear", lambda *args: [])
    route_args = {"char": fakes.CHAR, "profession": "Tailoring", "target": 240}
    route = tools.call(ctx, "professions", route_args)["professions"][0]
    assert route["route"]["crafts"] and route["sale_comparison"]["to_learn"][0]["item"] == "Ghostweave Cord"
    resume = route["sale_comparison"]["continue_with"]
    more = tools.call(ctx, "professions", resume)["professions"][0]["sale_comparison"]
    assert more["pages"]["to_learn"]["offset"] == len(route["sale_comparison"]["to_learn"])
    g["market"] = None
    outage = tools.call(ctx, "professions", {**route_args, "compare_sales": True})["auction_house"]
    assert outage["state"] == "unavailable" and "Retry" in outage["unlock"]


def test_quote_respects_yield_soulbinding_and_unknown_house():
    from wow_forever_coach import craftdata, crafting

    who = craftdata.Who(ranks={197: 200}, prices={10051: {"price_copper": 1000, "median_copper": 1000}},
                        auction_faction="Alliance")
    r = {"p": 197, "r": [[2604, 2]], "i": 10051, "n": 3, "y": 205, "g": 215}
    q = crafting.craft_quote(r, who, 240)
    assert q["gross_margin_copper"] == 2900 and q["after_cut_copper"] == 3 * (1000 - 50 - crafting.deposit(10051))
    assert q["skill_to"] == 215 and q["cash_for_materials_copper"] is None
    assert crafting.craft_quote(r, craftdata.Who(ranks={197: 200}, prices=who.prices), 240)["after_cut_copper"] is None
    who.prices[253981] = {"price_copper": 1500, "median_copper": 1500}
    assert crafting.craft_quote({**r, "i": 253981}, who, 240)["gross_margin_copper"] is None


def test_price_pages_reach_every_variant_and_exact_name_ranks_first(ctx, monkeypatch):
    from wow_forever_coach import ahshared

    def scan(name, item):
        return {"item_name": name, "item_id": item, "item_key": str(item), "scan_day": "2026-12-05",
                "ruleset": "PvE", "faction": "Alliance", "t": "2026-12-05T00:00:00Z", "price_copper": 100}

    rows = [scan("Mageweave Bag", 10050), scan("Red Mageweave Bag", 10051), scan("Mageweave Reagent Bag", 254035)]
    rows[1]["price_copper"] = 18700
    rows += [scan(f"Another Mageweave Bag {i}", 300000 + i) for i in range(35)]
    monkeypatch.setattr(ahshared, "scans", lambda *a, **kw: rows)
    args = {"ruleset": "PvE", "faction": "Alliance", "limit": 30, "item": "mageweave bag"}
    page = tools.call(ctx, "prices", args)
    assert page["total"] == 38 and page["items"][0]["item_id"] == 10050 and page["next_offset"] == 30
    rest = tools.call(ctx, "prices", {**args, "offset": page["next_offset"]})
    assert rest["next_offset"] is None and 10051 in [i["item_id"] for i in rest["items"]]
    assert len({i["item_id"] for i in page["items"] + rest["items"]}) == 38
    args.pop("limit")
    all_bags = tools.call(ctx, "prices", {**args, "item": "mage weave bags"})
    assert all_bags["returned"] == all_bags["total"] == 38 and all_bags["next_offset"] is None
    best = tools.call(ctx, "prices", {**args, "sort": "highest_price", "limit": 1})
    assert best["items"][0]["item_id"] == 10051 and best["next_offset"] == 1 and best["page_note"]


@pytest.mark.parametrize("asked", ["Herbalism", "Skinning", "Fishing"])
def test_a_gathering_profession_is_answered_not_refused(ctx, monkeypatch, asked):
    # The demo validation: professions with Herbalism errored "profession is one of ...". The nodes the skill
    # gathers come from the knowledge base's rule (read here, never pinned), priced at the house.
    from wow_forever_coach import gathering
    from wow_forever_coach.kb import rules as kbrules

    rule = kbrules.static_rule(gathering.NODE_RULES[gathering.HERBALISM])
    nodes = sorted(rule["value"].items(), key=lambda kv: kv[1])
    rank = nodes[len(nodes) // 2][1]  # a mid-table skill: something now, something next
    herb = next(n for n, need in nodes if need <= rank and gathering.colour(rank, need, rule["colour_offsets"])
                in ("orange", "yellow", "green") and gathering.item_id(n))
    prices = {gathering.item_id(herb): {"price_copper": 777, "seen_day": "2026-12-05", "days_ago": 0}}
    sheet = {"professions": [{"skill_id": 182, "name": "Herbalism", "rank": rank, "max_rank": 300},
                             {"name": "Skinning", "rank": 100, "max_rank": 150}], "faction": "Alliance"}
    g = {"early": None, "sheet": sheet, "held": None,
         "market": {"scan": {"day": "2026-12-05"}, "latest": prices, "items": prices}}
    monkeypatch.setattr(geartools, "_gear_inputs", lambda *args: g)
    (p,) = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": asked})["professions"]
    assert p["profession"] == asked and p["gathering"] and p["trainer_ranks"] and p["where"]
    if asked == "Herbalism":
        assert p["skill"] == rank and p["nodes"]["rule"] == gathering.NODE_RULES[gathering.HERBALISM]
        now = {x["node"]: x for x in p["nodes"]["now"]}
        assert now[herb]["price"]["unit_copper"] == 777
        assert all(x["skill"] > rank for x in p["nodes"]["next"])
    elif asked == "Skinning":
        top = p["creatures"]["skins_up_to_level"]
        assert gathering.skin_skill(top) <= 100 < gathering.skin_skill(top + 1)
    else:
        assert p["skill"] is None and p["why_no_rule"]


def test_each_trainer_rank_says_what_it_asks_first(ctx):
    """"train Journeyman at 75" read a rank row with only its cap (demo
    validation, 2026-12-07): each rank carries the skill and level the KB's
    profession.tiers says a trainer asks before teaching it."""
    from wow_forever_coach import profcaps

    tiers = {t["rank"]: t for t in profcaps.tiers()}
    out = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "tailoring", "target": 100})
    ranks = out["professions"][0]["trainer_ranks"]
    assert ranks
    for r in ranks:
        t = tiers[r["rank"]]
        assert r.get("need_skill") == t.get("need_skill") and r.get("need_level") == t.get("need_level"), r


def test_a_maxed_crafter_sees_crafts_up_to_60_and_when_they_are_worn(monkeypatch):
    """sam-dumont/wow-mcp#664: at skill 300 the professions view asks the advice for crafts up to level 60, not level + 3, and a
    craft past the window says the level it is worn at; below 300 the window stays the advice's."""
    from wow_forever_coach.mcp import proftools

    seen = []

    def advise(ref, sheet, **kw):
        seen.append(kw.get("craft_until"))
        return {"upgrades_all": [{"item_id": 1, "name": "Blackfury", "slot_name": "Main hand", "level": 60,
                                  "gain": 9, "late": True,
                                  "sources": [{"kind": "craft", "profession": "Blacksmithing", "skill": 300,
                                               "plan": {"line": "x", "action": "y"}}]}]}
    monkeypatch.setattr(proftools.gearadvice, "advise", advise)
    monkeypatch.setattr(proftools.gearrefdata, "reference", lambda: None)
    g = {"sheet": {}, "level": 53, "zone": None, "done": None, "weights": None, "held": None, "market": None}
    got = proftools._crafted_gear(None, "Hesta", g, 164, 300, 300)
    assert seen == [60] and got[0]["wear_at_level"] == 60
    proftools._crafted_gear(None, "Hesta", g, 164, 265, 300)
    assert seen[-1] is None


def test_several_items_craft_or_buy_in_one_call(ctx, monkeypatch):
    """sam-dumont/wow-mcp#713: one call for N items, names or ids; two Crimson Silk Robe recipes (spells 8802 and 439085) resolve
    to the one the character knows instead of a refusal, the other kept in matches."""
    sheet = {"professions": [{"skill_id": 197, "rank": 200, "max_rank": 225, "max_rank_from": "sheet"}],
             "recipes": [{"profession": "Tailoring", "known": [8802]}], "faction": "Alliance"}
    g = {"early": None, "sheet": sheet, "level": 30, "held": {"counts": {"bags": {4305: 7}, "bank": {}}},
         "market": None}
    monkeypatch.setattr(geartools, "_gear_inputs", lambda *args: g)
    out = tools.call(ctx, "professions", {"char": fakes.CHAR,
                                          "items": ["Crimson Silk Robe", 4318, "Copper Chain Belt", "silk"]})
    robe, gloves, belt, silk = out["items"]
    assert [r["asked"] for r in out["items"]] == ["Crimson Silk Robe", 4318, "Copper Chain Belt", "silk"]
    assert (robe["spell_id"], robe["item_id"], robe["resolved"]) == (8802, 7063, robe["resolved"])
    assert {m["spell_id"] for m in robe["matches"]} >= {8802, 439085}
    assert robe["recipe"]["state"] == "known" and robe["quote"] and "next_step" in robe
    silk_row = next(m for m in robe["item_mats"] if m["item_id"] == 4305)
    assert silk_row["in_bags"] == 7  # the held count rides on the row: no inventory call per material
    assert (gloves["item_id"], gloves["profession"]) == (4318, "Tailoring")
    assert belt["profession"] == "Blacksmithing" and belt["not_on_sheet"] and belt["quote"] is None
    assert silk["why"].startswith("Several recipes match") and silk["matches"]
    assert out["professions_on_sheet"] == ["Tailoring"] and out["say"]
    with pytest.raises(tools.ToolError, match="not both"):
        tools.call(ctx, "professions", {"char": fakes.CHAR, "item": "x", "items": ["y"]})
    farms = tools.call(ctx, "professions", {"char": fakes.CHAR, "farm": True})["farms"]
    assert [f["profession"] for f in farms] == ["Tailoring"] and len(farms[0]["zones"]) == 8
    g["market"] = {"scan": {"day": "2026-12-05"}, "latest": {}, "items": {}}
    cmp = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "Tailoring", "compare_sales": True,
                                          "limit": 60})["professions"][0]["sale_comparison"]
    # The schema's max of 100 holds: the code no longer cuts at 25.
    assert max(len(cmp[k]) for k in ("known", "to_learn", "unverified_access")) > 25


def test_the_artisan_enchanting_trainer_inside_uldaman_is_said_first_and_plainly(ctx, monkeypatch):
    """sam-dumont/wow-mcp#708, owner: "take into account difficult to reach trainers like enchanters in Uldaman". An Enchanter at the
    Expert cap needs Artisan, whose only trainer (Annora, the KB's rule) stands inside Uldaman: the answer says the
    instance, its levels against the character's and its way in, from the client's areas and Polestar's
    entrances, and the easy Expert trainer keeps its zone and spot."""
    sheet = {"professions": [{"skill_id": 333, "name": "Enchanting", "rank": 225, "max_rank": 225,
                              "max_rank_from": "sheet"}], "recipes": [{"profession": "Enchanting", "known": []}],
             "faction": "Alliance"}
    g = {"early": None, "sheet": sheet, "level": 38, "zone": "Stormwind City", "held": None, "market": None,
         "log": set(), "done": set(), "weights": None}
    monkeypatch.setattr(geartools, "_gear_inputs", lambda *args: g)
    (p,) = tools.call(ctx, "professions", {"char": fakes.CHAR, "profession": "Enchanting"})["professions"]
    tn = p["train_next"]
    assert (tn["rank"], tn["trainer"]["name"], tn["hard"]) == (4, "Annora", True)
    inside = tn["trainer"]["inside"]
    assert (inside["instance"], inside["levels"], inside["entrance"]["zone"]) == ("Uldaman", [41, 51], "Badlands")
    assert tn["say"].startswith("Only hard to reach: Annora is inside Uldaman (dungeon, level 41-51; you are 38)")
    expert = next(r for r in p["trainer_ranks"] if r["rank"] == 3)["trainers"][0]
    assert expert["zone"] and expert["x"] is not None and not expert["reach"]["hard"]


def test_the_page_card_carries_the_next_ranks_crafts_and_cost_from_the_stored_answer(ctx):
    """The professions card's "to the next rank" (ui.App.craft_next): the MCP professions answer the build
    stores, read back through App.mcp_answer, never worked out a second time."""
    from wow_forever_coach import missing, ui

    answer = tools.call(ctx, "professions", {"char": fakes.CHAR})
    asked = []
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off"})
    app.mcp_context = lambda: ctx
    app.mcp_answer = lambda tool, char: asked.append((tool, char)) or {"answer": answer}
    (c,) = app.craft_next(fakes.CHAR)
    p = next(x for x in answer["professions"] if x["profession"] == c["profession"])
    assert asked == [("professions", missing.norm(fakes.CHAR))]
    assert c["to"] == p["route"]["to"] and c["total_copper"] == p["gold"]["total_copper"]
    assert [x["craft"] for x in c["crafts"]] == [x["craft"] for x in p["route"]["crafts"]]
    assert set(c["crafts"][0]) <= {"craft", "count", "skill_from", "skill_to", "known", "materials_copper"}
    app.mcp_context = None
    assert app.craft_next(fakes.CHAR) is None


def test_at_the_asked_skill_it_still_says_what_to_learn_and_what_sells(ctx):
    """A profession at its cap or the asked skill answers what to learn next and what sells, never only
    "already there" (17 Dec: Cooking 300/300 with compare_sales listed nothing)."""
    args = {"char": fakes.CHAR, "profession": "Tailoring", "target": 50}
    (p,) = tools.call(ctx, "professions", args)["professions"]
    # The fake character has no recipe list: what is unknown can't be said, and the answer says why.
    assert "Altoholic" in p["to_learn"]["why"]
    (c,) = tools.call(ctx, "professions", {**args, "compare_sales": True})["professions"]
    sc = c["sale_comparison"]
    assert sc["at_cap"] and "why" not in sc and sc["counts"]["known"] + sc["counts"]["to_learn"] > 0
    assert "to_learn" in c
