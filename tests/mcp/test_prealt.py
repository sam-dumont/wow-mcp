"""A pre-alt (class_guide with `alt`): an account of two characters, its main a level-60 Gnome Priest with
gold, bags, a bank and the Alliance house's scans, asks how to level a Warrior, a Shaman and a Warlock it hasn't
made. Each plan has every section, prices from the account's house, what the main holds that fits in `send`,
and says what isn't known."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta

import pytest

from tests.mcp import fakes
from wowstats import alt, classguide, craftdata, crafting, prealt
from wowstats.gear import sheets as gearsheets
from wowstats.mcp import tools
from wowstats.mcp.store import Store

NOW = datetime.now(UTC)
T = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
DAY = (NOW - timedelta(days=1)).date().isoformat()
BACKPACK, RUNECLOTH_BAG, RUNECLOTH, LINEN, LIGHT_LEATHER = 4500, 14046, 14047, 2589, 2318
MAGEWEAVE_BAG, MAGEWEAVE_BOLT, RUGGED_LEATHER, RUNECLOTH_BAG_PATTERN = 10050, 4339, 8170, 14468
BOTTOMLESS_REAGENT_BAG, ICHOR_OF_UNDEATH, SOUL_POUCH = 254139, 7972, 21340  # a 20-slot reagent-only bag
IRONWEB_SILK, BOLT_OF_RUNECLOTH = 14227, 14048
# The main's Tailoring knows Mageweave Bag and the bolts, not Runecloth Bag (its pattern is at the house).
KNOWN = [{"profession": "Tailoring", "known": [12065, 3865, 18401]}, {"profession": "Enchanting", "known": []}]
OVERSEERS_CLOAK, DEFIAS_RING = 1190, 1077  # BoE, worn by any class from 15 and 21
FIRECALLER_CLOAK, SLUDGE_BAND, SWAMP_BAND = 284187, 286535, 285089  # BoE, listed at the house
SHEET = {"_time": T, "feed": "wow-gear", "class": "PRIEST", "race": "Gnome", "faction": "Alliance", "level": 60,
         "spec": "Shadow", "items": json.dumps([]),
         "professions": json.dumps([{"name": "Tailoring", "rank": 300}, {"name": "Enchanting", "rank": 280}]),
         "recipes": json.dumps(KNOWN)}
BAGS = {"_time": T, "feed": "wow-bags", "bags": json.dumps([BACKPACK, RUNECLOTH, OVERSEERS_CLOAK]),
        "bank": json.dumps([DEFIAS_RING, LINEN, RUNECLOTH_BAG, LIGHT_LEATHER]),
        "bags_n": json.dumps([[BACKPACK, 1], [RUNECLOTH, 60], [OVERSEERS_CLOAK, 1]]),
        "bank_n": json.dumps([[DEFIAS_RING, 1], [LINEN, 40], [RUNECLOTH_BAG, 2], [LIGHT_LEATHER, 50]])}
SNAP = {"_time": T, "feed": "wow-character", "level": 60, "money_copper": 12_345_678, "zone": "Ironforge"}
LEVEL = {"_time": T, "kind": "level", "level": 60}
PRICES = {BACKPACK: 90_000, RUNECLOTH_BAG: 29_400, FIRECALLER_CLOAK: 5_000, SLUDGE_BAND: 7_000,
          SWAMP_BAND: 9_000, LINEN: 20, MAGEWEAVE_BAG: 7_500, MAGEWEAVE_BOLT: 1_250, RUGGED_LEATHER: 1_000,
          RUNECLOTH: 600, RUNECLOTH_BAG_PATTERN: 7_000, BOTTOMLESS_REAGENT_BAG: 20_000, ICHOR_OF_UNDEATH: 300,
          IRONWEB_SILK: 800}
SCANS = [{"item_key": str(k), "scan_day": DAY, "realm": "Fixture", "faction": "Alliance", "lo": str(c), "hi": str(c),
          "av": "3", "t": (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")} for k, c in PRICES.items()]


@pytest.fixture(scope="module")
def ctx():
    f = fakes.FakeStores(raw=fakes.raw_but("wow-gear", "wow-bags", "wow-character", add=(SHEET, BAGS, SNAP)),
                         logs=[("stats by (item_key, scan_day, realm, faction", SCANS),
                               ('feed:="wow-bags"', [BAGS]), ('feed:="wow-gear"', [SHEET]),
                               ('feed:="wow-character"', [SNAP]), ("kind:in(xp, level) | fields", [LEVEL])]
                         + fakes.LOGS)
    yield tools.Ctx(store=Store(vl_url=f.url))
    f.close()


@pytest.fixture(scope="module")
def plans(ctx):
    return {c: tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": c}})
            for c in ("Warrior", "Shaman", "Warlock")}


SECTIONS = ("alt", "main", "auction_house", "race", "levelling", "speed", "class_quests", "send", "gold", "bags",
            "gear",
            "professions", "route", "rules_in_force", "unknown", "say")


@pytest.mark.parametrize("cls", ["Warrior", "Shaman", "Warlock"])
def test_each_plan_has_every_section_under_the_cap(plans, cls):
    out = plans[cls]
    assert set(SECTIONS) <= set(out)
    assert len(json.dumps(out, ensure_ascii=False)) <= tools.KB_CHARS
    assert out["alt"]["class"] == cls and out["alt"]["faction"] == "Alliance"
    assert out["main"]["level"] == 60 and out["main"]["bags_read"] is True
    # Every hour of the route is Polestar's, its sum said, and the talent order is whole.
    r = out["route"]
    assert r["hours_to_60"] > 0 and r["authority"] == "guide" and [b["levels"] for b in r["by_bracket"]][0] == [1, 9]
    assert out["levelling"]["talent_order"][0].startswith("10")
    assert out["race"]["authority"] == "client data" and out["race"]["can_make"]
    assert out["speed"]["rank"].endswith("(1 = fastest)")
    # The size cut takes the gear rows first and never the races, every class's hours, the main's professions,
    # the talent order, the route or the riding tiers.
    cut = (out.get("trimmed") or {}).get("cut", {})
    never = ("race.by_race", "race.races_on_side", "race.can_make", "speed.route_hours_by_class",
             "professions.main_has", "levelling.talent_order", "route.by_bracket", "gold.riding.tiers")
    assert not [k for k in cut if k in never or k.startswith("race.")]
    assert next(iter(cut), "gear").startswith("gear")
    race = out["race"]
    assert race["races_on_side"] == sorted(race["can_make"] + race["cannot_make"])
    assert [x["race"] for x in race["by_race"]] == race["can_make"] and all(x["racials"] for x in race["by_race"])
    assert len(out["speed"]["route_hours_by_class"]) >= 8
    assert [p["profession"] for p in out["professions"]["main_has"]] == ["Tailoring", "Enchanting"]
    assert len(out["levelling"]["talent_order"]) == len(prealt._runs(prealt.tree_first(cls.upper())))


def test_races_are_the_clients_pairs_for_the_side(plans):
    # The client's CharBaseInfo: on the Alliance only a Dwarf is a Shaman; a Gnome or a Human is a Warlock.
    assert plans["Shaman"]["race"]["can_make"] == ["Dwarf"]
    assert {"Gnome", "Human"} <= set(plans["Warlock"]["race"]["can_make"])
    assert "Dwarf" not in plans["Warlock"]["race"]["can_make"]
    racials = {x["name"] for r in plans["Warlock"]["race"]["by_race"] for x in r["racials"]}
    assert "Expansive Mind" in racials  # the Gnome's, its Warlock row


def test_prices_come_from_the_accounts_house(plans):
    for out in plans.values():
        assert out["auction_house"]["house"] == "Fixture Alliance" and out["auction_house"]["scan_day"] == DAY
        sizes = {x["item_id"]: x["price"]["copper"] for x in out["bags"]["house_cheapest_by_size"]}
        assert sizes[BACKPACK] == PRICES[BACKPACK]
        # The gold to set aside: its known parts and the sum, the bags priced at the house.
        g = out["gold"]
        known = {k: v for k, v in g["parts_copper"].items() if v is not None}
        assert g["total_copper"] == sum(known.values()) and g["parts_copper"]["bags"] == 4 * PRICES[BACKPACK]
        assert g["f"].endswith(f"= {g['total_copper']} copper") or "not in it" in g["f"]
        # The riding tiers apart, each due at its level, and what is due by each level sums to the total.
        tiers = {t["level"]: t["copper"] for t in g["riding"]["tiers"]}
        assert list(tiers) == [40, 60]
        assert (g["parts_copper"]["riding_40"], g["parts_copper"]["riding_60"]) == (tiers[40], tiers[60])
        assert g["when"][-1]["so_far_copper"] == g["total_copper"]
        assert g["main_gold_copper"] == 12_345_678 and g["main_covers"] is (g["total_copper"] <= 12_345_678)


def test_gear_is_quests_and_dungeons_first_and_buys_fit_the_gold(plans):
    # Each slot's quest reward or dungeon drop first; the house's BoE only where it scores above it, and the gold
    # takes the buys that fit the main's gold after the level-1 costs, never "every slot bought".
    for out in plans.values():
        g, gear = out["gold"], out["gear"]
        assert gear["by_bracket"][1]["free"] or "gear.by_bracket[].free" in out["trimmed"]["cut"]
        assert len(gear["by_bracket"]) == 6 and gear["by_bracket"][3]["free_slots"] >= 10
        assert all(" (quest " in x or ": " in x.split(" (", 1)[1] for b in gear["by_bracket"] for x in b["free"])
        for b in gear["by_bracket"]:
            for r in b["buy"]:
                assert r["gain"] > 0 and r["gain_per_gold"] == round(r["gain"] / max(r["copper"], 1) * 10000, 2)
        buys = g["gear"]
        assert buys["budget_copper"] == 12_345_678 - g["parts_copper"]["bags"] - g["parts_copper"]["profession_mats"]
        assert g["parts_copper"]["boe_gear"] == buys["now_copper"] <= buys["budget_copper"]
    # The pick itself: by gain per gold, while the running sum fits.
    gear = {"by_bracket": [{"levels": [10, 19], "buy": [
        {"item": "A", "item_id": 1, "slot": "Back", "copper": 50_000, "gain": 5.0, "gain_per_gold": 1.0},
        {"item": "B", "item_id": 2, "slot": "Chest", "copper": 10_000, "gain": 4.0, "gain_per_gold": 4.0},
        {"item": "C", "item_id": 3, "slot": "Head", "copper": 30_000, "gain": 6.0, "gain_per_gold": 2.0}]}]}
    got = prealt.gear_buys(gear, 45_000)
    assert [r["item"] for r in got["now"]] == ["B", "C"] and got["now_copper"] == 40_000
    assert [r["item"] for r in got["later"]] == ["A"]
    assert prealt.gear_buys(gear, None)["now"] == []


def test_what_the_main_holds_is_in_send(plans):
    for out in plans.values():
        send = out["send"]
        assert {b["item_id"] for b in send["bags"]} == {BACKPACK, RUNECLOTH_BAG}
        gear = {g["item_id"]: g["where"] for g in send["gear"]}
        assert gear.get(OVERSEERS_CLOAK) == "bags" and gear.get(DEFIAS_RING) == "bank"
    # The Shaman's meta pair (Leatherworking and Skinning) shares none of the main's: kept.
    assert plans["Shaman"]["professions"]["chosen"]["why"].startswith("the class meta's pair")


def test_a_meta_profession_making_bound_class_gear_stays(plans):
    # The Warlock's meta pair is the main's own (Tailoring and Enchanting). Tailoring makes Robe of the Void, bound
    # on pickup and Warlock only (client ItemSparse), which the main can't make for the alt: it stays. Enchanting
    # makes no such gear: its place goes to the gatherer the account's crafts take most, Skinning (Rugged Leather
    # for Runecloth Bags), Mining the runner-up.
    pro = plans["Warlock"]["professions"]
    assert pro["class_meta_pair"] == ["Tailoring", "Enchanting"]
    assert pro["planned"] == ["Tailoring", "Skinning"]
    ch = pro["chosen"]
    assert ch["meta_pair_duplicates_main"] == ["Tailoring", "Enchanting"]
    assert [x["item"] for x in ch["kept_for_bound_gear"]["Tailoring"]][0] == "Robe of the Void"
    assert ch["kept_for_bound_gear"]["Tailoring"][0]["classes"] == ["Warlock"]
    assert "Enchanting dropped" in ch["why"] and "Skinning feeds the account's Enchanting and Tailoring" in ch["why"]
    assert ch["runner_up"] == ["Tailoring", "Mining"] and ch["runner_up_why"]
    assert set(pro["routes"]) == {"Tailoring", "Skinning"}


def test_only_plain_bags_fill_the_four_slots(plans):
    # The house lists a Bottomless Reagent Bag (20 slots, 2g): a reagent-only bag (the client's container subclass
    # 11), never the bag pick; a Warlock's soul bag is its own row, made on the main (Pattern: Soul Pouch from a
    # vendor), and no other class gets one.
    kinds = {int(i): b["kind"] for i, b in prealt.reference()["bags"].items()}
    assert kinds[BOTTOMLESS_REAGENT_BAG] == "reagent" and kinds[SOUL_POUCH] == "soul" and kinds[BACKPACK] == "bag"
    for out in plans.values():
        bags = out["bags"]
        picked = [x["item_id"] for x in bags["four_by_size"]] + [bags["set_aside"]["item"]] + [
            x["item_id"] for x in bags["house_cheapest_by_size"]]
        assert BOTTOMLESS_REAGENT_BAG not in picked and "Bottomless Reagent Bag" not in picked
        assert bags["set_aside"]["slots"] == 16
    soul = [x for x in plans["Warlock"]["bags"]["craft_on_main"] if x.get("kind") == "soul"]
    assert soul and soul[0]["item"] == "Soul Pouch" and soul[0]["craft"]["learn"]["pattern"] == "Pattern: Soul Pouch"
    assert soul[0]["for"] == "Warlock: soul shards"
    for c in ("Warrior", "Shaman"):
        assert not [x for x in plans[c]["bags"]["craft_on_main"] if x.get("kind") == "soul"]
        assert all(x["kind"] != "soul" for x in plans[c]["bags"].get("special") or [])
    assert prealt.bag_for("reagent", "WARLOCK", ["Tailoring"]) and not prealt.bag_for("reagent", "WARRIOR", ["Mining"])


def test_bags_the_main_crafts_beside_the_house(plans):
    bags = plans["Warlock"]["bags"]
    made = {b["item_id"]: b for b in bags["craft_on_main"]}
    # Mageweave Bag, known: four from 16 bolts at the house and 8 Silken Thread at the vendor, cheaper than four
    # bought.
    mw = made[MAGEWEAVE_BAG]
    assert mw["craft"]["known"] is True and "learn" not in mw["craft"]
    assert mw["craft"]["copper"] == 16 * PRICES[MAGEWEAVE_BOLT] + 8 * 500
    assert mw["house_copper"] == 4 * PRICES[MAGEWEAVE_BAG] and mw["pick"] == "craft"
    # The scan listed 3 bolts: the 16 are priced at that price, and the depth is said.
    assert {m["item_id"]: m.get("house_listed") for m in mw["craft"]["mats"]}[MAGEWEAVE_BOLT] == 3
    # 14 slots: Red Mageweave Bag (trainer) is the main's cheapest, below Runecloth Bag.
    sizes = {b["slots"]: b for b in bags["four_by_size"]}
    assert sizes[14]["pick"] == "craft" and sizes[14]["item"] == "Red Mageweave Bag"
    assert made[10051]["craft"]["learn"]["kind"] == "trainer" and made[10051]["craft"]["mats"]
    # Runecloth Bag, not known: the pattern at the house, the bolts made from the main's 60 Runecloth and from 40
    # bought, Rune Thread at the vendor, Rugged Leather at the house.
    who = crafting.who_from(gearsheets.sheet(SHEET), {"bags": [RUNECLOTH], "bank": [], "counts": {
        "bags": {RUNECLOTH: 60}, "bank": {}}}, {"latest": {k: {"price_copper": c, "seen_day": DAY}
                                                        for k, c in PRICES.items()}})
    rc = prealt.craft_way(RUNECLOTH_BAG, 4, who)
    assert rc["learn"]["copper"] == PRICES[RUNECLOTH_BAG_PATTERN] and rc["learn"]["pattern_item_id"] == \
        RUNECLOTH_BAG_PATTERN
    assert rc["made_on_the_way"] == [{"recipe": "Bolt of Runecloth", "crafts": 20}]
    mats = {m["item_id"]: m for m in rc["mats"]}
    assert mats[RUNECLOTH]["held"] == 60 and mats[RUNECLOTH]["buy"] == 40
    assert rc["copper"] == 40 * PRICES[RUNECLOTH] + 8 * PRICES[RUGGED_LEATHER] + 4 * 5_000 + PRICES[
        RUNECLOTH_BAG_PATTERN] < 4 * PRICES[RUNECLOTH_BAG]
    # The gold to set aside takes the biggest size the main's gold covers, its cheaper way.
    assert sizes[16]["pick"] == "buy" and plans["Warlock"]["gold"]["parts_copper"]["bags"] == sizes[16]["copper"]
    assert prealt.bags_section(prealt.Main("x", gold_copper=100_000), {k: {"price_copper": c, "seen_day": DAY}
                                                                       for k, c in PRICES.items()})[
        "set_aside"]["slots"] == 12


def test_class_mount_quests_teach_riding(plans):
    # Blizzard's Forever hotfixes (9 and 25 Nov 2026, KB rule riding.class_quests): the Warlock's mount quests teach
    # Apprentice and Journeyman riding, no trainer fee; the epic chain's own cost isn't in the data, so the total
    # says it unknown with the trainer's price beside it, never 0.
    tiers = {t["level"]: t for t in plans["Warlock"]["gold"]["riding"]["tiers"]}
    assert tiers[40]["copper"] == 0 and tiers[40]["class_quest"]["quest"] == "Summon Felsteed"
    assert tiers[60]["class_quest"]["quest"] == "Dreadsteed of Xoroth"
    assert {tiers[40]["authority"], tiers[60]["authority"]} == {"official"}
    assert tiers[60]["copper"] is None and tiers[60]["quest_cost"].startswith("unknown")
    assert tiers[60]["trainer_copper"] == 10_000_000
    g = plans["Warlock"]["gold"]
    assert g["total"].endswith("riding_60 unknown (Dreadsteed of Xoroth: class quest chain), trainer alternative "
                               "1000g") and g["total_complete"] is False
    assert g["parts_copper"]["riding_60"] is None and "riding_60" not in g["f"].split(" = ")[0]
    warrior = {t["level"]: t for t in plans["Warrior"]["gold"]["riding"]["tiers"]}
    assert warrior[40]["copper"] == tiers[40]["trainer_copper"] and "class_quest" not in warrior[40]
    assert "total_complete" not in plans["Warrior"]["gold"]


def test_warrior_takes_the_meta_pair_mining_and_blacksmithing(plans):
    # The Warrior's newer class-meta statement has no title ("Pair Mining with Blacksmithing ..."), which emptied
    # the pair; the curated one's title names one ("Blacksmithing first"), its first sentence the other. Neither is
    # the main's (Tailoring, Enchanting): both kept.
    pro = plans["Warrior"]["professions"]
    assert set(pro["class_meta_pair"]) == {"Mining", "Blacksmithing"}
    assert set(pro["planned"]) == {"Mining", "Blacksmithing"} and pro["chosen"]["why"].startswith("the class meta's")
    assert prealt._named("Pair Mining with Blacksmithing while leveling") == ["Mining", "Blacksmithing"]


def test_a_route_counts_its_materials_from_the_recipes(ctx):
    # Tailoring 1-50 at the fixture's prices, by hand: Bolt of Linen Cloth (yellow 25, grey 50, 2 Linen a craft).
    # A point below yellow takes one craft; from 25, p(s) = (50 - s) / 25. Crafts = ceil(E + 0.5 SD).
    exp = 24 + sum(25 / (50 - s) for s in range(25, 50))
    sd = math.sqrt(sum((1 - (50 - s) / 25) / ((50 - s) / 25) ** 2 for s in range(25, 50)))
    crafts = math.ceil(exp + 0.5 * sd)
    assert (round(exp, 1), crafts) == (119.4, 135)
    main = prealt.Main("x", held={"bags": [], "bank": [], "counts": {"bags": {}, "bank": {}}})
    r = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main,
                                {k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}, None, to=50)
    assert r["steps"] == [f"1-50 Bolt of Linen Cloth x{crafts} (expected 119.4): 2 Linen Cloth a craft"]
    linen = {m["item_id"]: m for m in r["mats"]}[LINEN]
    assert linen["need"] == 2 * crafts and linen["f"] == f"{crafts} x 2 Bolt of Linen Cloth"
    assert r["mats_copper"] == 2 * crafts * PRICES[LINEN] and "ceil(E + 0.5 x SD)" in prealt.CRAFTS_F
    # A full route: every material's count is the sum of its terms.
    full = plans_route = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, {
        k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}, None)
    for m in full["mats"]:
        if m.get("f"):
            assert sum(int(t.split(" x ")[0]) * int(t.split(" x ")[1].split()[0]) - (
                int(t.split(" - ")[1].split()[0]) if " - " in t else 0) for t in m["f"].split(" + ")) == m["need"], m
    assert plans_route["complete"]
    # Polestar's last recipe from its own step (Runecloth Shoulders from 280, its pattern's price unknown: said, not
    # a reason to grind Runecloth Cuffs to grey), and the bolts made from Runecloth, none bought.
    assert any(x.startswith("280-300 Runecloth Shoulders") for x in full["steps"])
    assert BOLT_OF_RUNECLOTH not in {m["item_id"] for m in full["mats"]}
    assert all(int(x.split(" x")[1].split()[0]) < 60 for x in full["steps"] if "Runecloth" in x)


def test_talents_follow_one_build_tree_by_tree(plans):
    # The class path's points in one order: the spec's tree filled first, then the others; no Restoration or
    # Elemental point between Enhancement ones, every pick legal on Forever's trees, the guides' builds said.
    lv = plans["Shaman"]["levelling"]
    trees = [line.rsplit("(", 1)[1].rstrip(")") for line in lv["talent_order"]]
    assert trees[0] == "Enhancement" and trees == sorted(trees, key=trees.index)  # each tree in one block
    for cls in ("SHAMAN", "WARRIOR", "WARLOCK"):
        assert classguide.check_path(cls, {"picks": prealt.tree_first(cls)}) == []
        assert sorted(p["talent"] for p in prealt.tree_first(cls)) == sorted(p["talent"]
                                                                            for p in classguide.picks(cls))
    assert len(lv["guides_disagree"]["builds"]) >= 2 and lv["guides_disagree"]["split_on"]


def test_the_shaman_level_50_quest_is_horde_only_in_the_datamined_data(plans):
    # Da Voodoo (8413, from 50): forever-db's side and race masks say Horde only; the client's tables hold no
    # quest races, so it is labelled datamined, not client data.
    cq = plans["Shaman"]["class_quests"]
    assert any(x.startswith("Da Voodoo (quest 8413") for x in cq["other_side_only"])
    assert cq["authority"] == "datamined" and "forever-db" in cq["src"]
    assert not any(x.startswith("Da Voodoo") for x in prealt.class_quests("SHAMAN", "Horde")["other_side_only"])


def test_an_alt_sent_as_a_json_string_is_read(ctx, plans):
    # A client with an older tool list sends `alt` JSON-encoded: the same plan, and the same for the alt tools.
    again = tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": json.dumps({"class": "Warlock"})})
    assert again == plans["Warlock"]
    a = alt.parse(json.dumps({"class": "Warrior", "race": "Human", "level": 12}))
    assert (a.cls, a.level) == ("WARRIOR", 12)
    with pytest.raises(tools.ToolError, match="alt is an object"):
        tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": "a warlock"})


def test_unknowns_are_said(plans):
    out = plans["Warlock"]
    assert "pace_own" in out["unknown"] and "isn't known" in out["unknown"]["deaths"]
    assert out["gold"]["riding"]["discount"].endswith("unknown until it is played)")


def test_an_alt_the_side_cant_make_and_a_bad_class_are_said(ctx):
    out = tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": "Shaman", "race": "Gnome"}})
    assert "CharBaseInfo" in out["race"]["asked_not_allowed"]
    with pytest.raises(tools.ToolError, match="alt.class"):
        tools.call(ctx, "class_guide", {"alt": {"class": "Monk"}})


def test_the_answer_is_kept_until_the_data_changes(ctx, plans):
    again = tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": "Warlock"}})
    assert again is plans["Warlock"] or again == plans["Warlock"]


def test_the_race_table_covers_every_playable_race():
    races = prealt.reference()["races"]
    assert {r["faction"] for r in races.values()} == {"Alliance", "Horde"}
    assert all(r["classes"] and r["racials"] for r in races.values())
    assert prealt.reference()["bags"][str(BACKPACK)]["slots"] == 16
    assert {b["kind"] for b in prealt.reference()["bags"].values()} >= {"bag", "soul", "reagent", "herb"}
