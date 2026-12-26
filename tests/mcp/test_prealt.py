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
from wowstats.mcp import alttools, tools
from wowstats.mcp.store import Store

NOW = datetime.now(UTC)
T = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
DAY = (NOW - timedelta(days=1)).date().isoformat()
BACKPACK, RUNECLOTH_BAG, RUNECLOTH, LINEN, LIGHT_LEATHER = 4500, 14046, 14047, 2589, 2318
MAGEWEAVE_BAG, MAGEWEAVE_BOLT, RUGGED_LEATHER, RUNECLOTH_BAG_PATTERN = 10050, 4339, 8170, 14468
BOTTOMLESS_REAGENT_BAG, ICHOR_OF_UNDEATH, SOUL_POUCH = 254139, 7972, 21340  # a 20-slot reagent-only bag
IRONWEB_SILK, BOLT_OF_RUNECLOTH = 14227, 14048
LESSER_MAGIC_WAND = 11287  # BoE, an enchanter's wand from level 5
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
          IRONWEB_SILK: 800, LESSER_MAGIC_WAND: 155}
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
    """What one call answers: the plan's summary."""
    return {c: tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": c}})
            for c in ("Warrior", "Shaman", "Warlock")}


@pytest.fixture(scope="module")
def full(ctx, plans):
    """The whole plan the summary and the sections are sliced from (built once, kept)."""
    return {c: alttools.plan_of(ctx, {"char": fakes.CHAR, "alt": {"class": c}}) for c in plans}


def section(ctx, cls: str, name: str) -> tuple[dict, list[dict], list[dict]]:
    """A section read page by page: (its head, every row, the pages)."""
    pages, offset = [], 0
    while offset is not None:
        page = tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": cls}, "section": name,
                                               "offset": offset})
        pages.append(page)
        offset = page["next_offset"]
    return pages[0][name], [r for p in pages for r in p["rows"]], pages


SECTIONS = ("alt", "main", "auction_house", "race", "levelling", "speed", "class_quests", "send", "gold", "bags",
            "gear", "professions", "route", "rules_in_force", "unknown", "say", "sections")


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
    # The summary is built to fit: the size cut takes the rules in force first, then lists its sections hold in
    # full (class quests, bag sizes); never the gear, gold, race or route.
    cut = (out.get("trimmed") or {}).get("cut", {})
    assert not [k for k in cut if not k.startswith(("rules_in_force", "class_quests.", "bags."))], cut
    assert out["sections"]["names"] == [n for n in prealt.SECTIONS if n != "twink"]  # twink: with alt.twink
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


def test_prices_come_from_the_accounts_house(full):
    for out in full.values():
        assert out["auction_house"]["house"] == "Fixture Alliance" and out["auction_house"]["scan_day"] == DAY
        sizes = {x["item_id"]: x["price"]["copper"] for x in out["bags"]["house_cheapest_by_size"]}
        assert sizes[BACKPACK] == PRICES[BACKPACK]
        # The gold to set aside: its known parts and the sum, the bags priced at the house.
        g = out["gold"]
        known = {k: v for k, v in g["parts_copper"].items() if v is not None}
        assert g["total_copper"] == sum(known.values()) and g["parts_copper"]["bags"] == out["bags"]["set_aside"][
            "copper"]
        assert g["f"].endswith(f"= {g['total_copper']} copper") or "not in it" in g["f"]
        # The riding tiers apart, each due at its level, and what is due by each level sums to the total.
        tiers = {t["level"]: t["copper"] for t in g["riding"]["tiers"]}
        assert list(tiers) == [40, 60]
        assert (g["parts_copper"]["riding_40"], g["parts_copper"]["riding_60"]) == (tiers[40], tiers[60])
        assert g["when"][-1]["so_far_copper"] == g["total_copper"]
        assert g["main_gold_copper"] == 12_345_678 and g["main_covers"] is (g["total_copper"] <= 12_345_678)


def test_gear_is_quests_and_dungeons_first_and_buys_fit_the_gold(full):
    # Each slot's quest reward or dungeon drop first; the house's BoE only where it scores above it, and the gold
    # takes the buys that fit the main's gold after the level-1 costs, never "every slot bought".
    for out in full.values():
        g, gear = out["gold"], out["gear"]
        assert gear["by_bracket"][1]["free"]
        assert len(gear["by_bracket"]) == 6 and gear["by_bracket"][3]["free_slots"] >= 10
        assert all(" (quest " in x or ": " in x.split(" (", 1)[1] for b in gear["by_bracket"] for x in b["free"])
        for b in gear["by_bracket"]:
            for r in b["buy"]:
                assert r["gain"] > 0 and r["gain_per_gold"] == round(r["gain"] / max(r["copper"], 1) * 10000, 2)
        buys = g["gear"]
        assert g["parts_copper"]["boe_gear"] == buys["now_copper"] == sum(r["copper"] for r in buys["now"])
        assert g["when"][-1]["so_far_copper"] == g["total_copper"]
        values = [r["value"] for r in buys["ranked"]]
        assert values == sorted(values, reverse=True)
        assert all(r["counted"] is (buys["bag_bar"] is None or r["value"] >= buys["bag_bar"])
                   for r in buys["ranked"])


def test_a_buy_is_worth_its_levels_kept_against_the_bag_upgrade():
    # Owner, 2026-12-20: value = gain x levels kept / gold; "for 1 level, not good; for 10 levels at level 15,
    # great". The bar: the plan's bag upgrade by the same rule (4 x 2 slots x 59 levels / 87g 51s = 5.39 a gold).
    bags = {"set_aside": {"slots": 14, "item": "Runecloth Bag", "copper": 12_408},
            "upgrade": {"slots": 16, "item": "Traveler's Backpack", "extra_copper": 875_192}}
    bar, f = prealt.bag_bar(bags)
    assert bar == round(8 * 59 / 87.5192, 2) and "8 slots x 59 levels" in f
    one = {"item": "One-level gloves", "item_id": 1, "slot": "Hands", "wear_at": 9, "copper": 249_500, "gain": 1.0,
           "score": 1, "gain_per_gold": 0.04, "from_level": 9, "levels_kept": 1}
    ten = {"item": "Ten-level helm", "item_id": 2, "slot": "Head", "wear_at": 15, "copper": 10_000, "gain": 6.0,
           "score": 20, "gain_per_gold": 6.0, "from_level": 15, "levels_kept": 10}
    got = prealt.gear_buys({"by_bracket": [{"levels": [1, 9], "buy": [one]}, {"levels": [10, 19], "buy": [ten]}]},
                           bar)
    assert [r["item"] for r in got["ranked"]] == ["Ten-level helm", "One-level gloves"]
    assert [r["item"] for r in got["now"]] == ["Ten-level helm"] and got["now_copper"] == 10_000
    assert [r["running_copper"] for r in got["ranked"]] == [10_000, 259_500]
    assert got["ranked"][0]["value"] == 60.0 and got["ranked"][1]["value"] == 0.04


def test_materials_are_due_at_their_trainer_rank():
    # A step from skill 1 is Apprentice (level 1), from 75 Journeyman (10), from 150 Expert (20), from 225 Artisan
    # (35, the KB's profession.tiers); the total is split by each step's reagents x crafts x price, summing exactly.
    spell = 2963  # Bolt of Linen Cloth: 2 Linen Cloth (data/craft-reference.json)
    steps = [{"spell": spell, "from": 1, "crafts": 10}, {"spell": spell, "from": 80, "crafts": 10},
             {"spell": spell, "from": 230, "crafts": 20}]
    due = prealt.mats_due(steps, {LINEN: 20}, 1001)
    assert set(due) == {1, 10, 35} and sum(due.values()) == 1001 and due[35] > due[1]
    assert prealt.mats_due([], {}, 500) == {1: 500} and prealt.mats_due([], {}, 0) == {}


def test_what_the_main_holds_is_in_send(plans):
    for out in plans.values():
        send = out["send"]
        assert {b["item_id"] for b in send["bags"]} == {BACKPACK, RUNECLOTH_BAG}
        gear = {g["item_id"]: g["where"] for g in send["gear"]}
        assert gear.get(OVERSEERS_CLOAK) == "bags" and gear.get(DEFIAS_RING) == "bank"
    # The Shaman's meta pair (Leatherworking and Skinning) shares none of the main's: kept.
    assert plans["Shaman"]["professions"]["chosen"]["why"].startswith("the class meta's pair")


def test_a_meta_profession_making_bound_class_gear_stays(full):
    # The Warlock's meta pair is the main's own (Tailoring and Enchanting). Tailoring makes Robe of the Void, bound
    # on pickup and Warlock only (client ItemSparse), which the main can't make for the alt: it stays. Enchanting
    # makes no such gear: its place goes to the gatherer the account's crafts take most, Skinning (Rugged Leather
    # for Runecloth Bags), Mining the runner-up.
    pro = full["Warlock"]["professions"]
    assert pro["class_meta_pair"] == ["Tailoring", "Enchanting"]
    assert pro["planned"] == ["Tailoring", "Skinning"]
    ch = pro["chosen"]
    assert ch["meta_pair_duplicates_main"] == ["Tailoring", "Enchanting"]
    assert [x["item"] for x in ch["kept_for_bound_gear"]["Tailoring"]][0] == "Robe of the Void"
    assert ch["kept_for_bound_gear"]["Tailoring"][0]["classes"] == ["Warlock"]
    assert "Enchanting dropped" in ch["why"] and "Skinning feeds the account's Enchanting and Tailoring" in ch["why"]
    assert ch["runner_up"] == ["Tailoring", "Mining"] and ch["runner_up_why"]
    assert set(pro["routes"]) == {"Tailoring", "Skinning"}


def test_only_plain_bags_fill_the_four_slots(full):
    # The house lists a Bottomless Reagent Bag (20 slots, 2g): a reagent-only bag (the client's container subclass
    # 11), never the bag pick; a Warlock's soul bag is its own row, made on the main (Pattern: Soul Pouch from a
    # vendor), and no other class gets one.
    kinds = {int(i): b["kind"] for i, b in prealt.reference()["bags"].items()}
    assert kinds[BOTTOMLESS_REAGENT_BAG] == "reagent" and kinds[SOUL_POUCH] == "soul" and kinds[BACKPACK] == "bag"
    for out in full.values():
        bags = out["bags"]
        picked = [x["item_id"] for x in bags["four_by_size"]] + [bags["set_aside"]["item"]] + [
            x["item_id"] for x in bags["house_cheapest_by_size"]]
        assert BOTTOMLESS_REAGENT_BAG not in picked and "Bottomless Reagent Bag" not in picked
        # Four 14-slot bags made on the main (47900) before four Traveler's Backpacks (16 slots, 360000 at the
        # house): two more slots a bag at 39g 0s each; the backpacks are the upgrade, with their price.
        assert bags["set_aside"]["slots"] == 14 and bags["upgrade"]["slots"] == 16
        assert bags["upgrade"]["copper"] == 4 * PRICES[BACKPACK]
    soul = [x for x in full["Warlock"]["bags"]["craft_on_main"] if x.get("kind") == "soul"]
    assert soul and soul[0]["item"] == "Soul Pouch" and soul[0]["craft"]["learn"]["pattern"] == "Pattern: Soul Pouch"
    assert soul[0]["for"] == "Warlock: soul shards"
    for c in ("Warrior", "Shaman"):
        assert not [x for x in full[c]["bags"]["craft_on_main"] if x.get("kind") == "soul"]
        assert all(x["kind"] != "soul" for x in full[c]["bags"].get("special") or [])
    assert prealt.bag_for("reagent", "WARLOCK", ["Tailoring"]) and not prealt.bag_for("reagent", "WARRIOR", ["Mining"])


def test_bags_the_main_crafts_beside_the_house(full):
    bags = full["Warlock"]["bags"]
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
    # The gold to set aside takes the 14-slot size, its cheaper way (made); the backpacks bought are the upgrade.
    # Nothing made (no crafter) and 10g: four bought Runecloth Bags (117600) don't fit, the 12-slot ones do.
    assert sizes[16]["pick"] == "buy" and full["Warlock"]["gold"]["parts_copper"]["bags"] == sizes[14]["copper"]
    assert prealt.bags_section(prealt.Main("x", gold_copper=100_000), {k: {"price_copper": c, "seen_day": DAY}
                                                                       for k, c in PRICES.items()})[
        "set_aside"]["slots"] == 12


def test_bags_by_gold_per_slot_on_the_real_prices():
    # The house of 2026-12-18 (four of each, the cheaper of bought and made on the main): four Traveler's
    # Backpacks cost 88g 76s, more than half of a 159g 90s main, for 2 slots a bag over four Runecloth Bags at
    # 1g 24s. Gold per added slot: 14 over 12 is free (the Runecloth Bags undercut the Mageweave ones), 16 over 14
    # is (887600 - 12408) / 8 = 109399 copper, 1300 times the step before: the Runecloth Bags, the backpacks the
    # upgrade with their price.
    by_size = [{"slots": 20, "item": "Bottomless Bag", "copper": 23_200_000},
               {"slots": 18, "item": "Mooncloth Bag", "copper": 1_922_348},
               {"slots": 16, "item": "Traveler's Backpack", "copper": 887_600},
               {"slots": 14, "item": "Runecloth Bag", "copper": 12_408},
               {"slots": 12, "item": "Mageweave Bag", "copper": 18_000},
               {"slots": 10, "item": "Murloc Skin Bag", "copper": 8_160},
               {"slots": 8, "item": "Gnoll Hide Sack", "copper": 1_496},
               {"slots": 6, "item": "Linen Bag", "copper": 800}]
    pick, up = prealt.bag_pick([dict(x) for x in by_size], 1_599_000)
    assert pick["item"] == "Runecloth Bag" and pick["per_slot"] == round(12_408 / 56)
    # 875192 copper is 87g 51s 92c, said in gold beside the copper.
    assert up == {"slots": 16, "item": "Traveler's Backpack", "copper": 887_600, "four": "88g 76s",
                  "extra_copper": 875_192, "extra": "87g 51s", "copper_per_added_slot": 109_399, "fits_gold": True}
    # A main that can't pay for four Runecloth Bags gets the biggest it can; no gold read: the same rule, no cap.
    assert prealt.bag_pick([dict(x) for x in by_size], 10_000)[0]["item"] == "Murloc Skin Bag"
    assert prealt.bag_pick([dict(x) for x in by_size], None)[0]["item"] == "Runecloth Bag"


def test_class_mount_quests_teach_riding(full):
    # Blizzard's Forever hotfixes (9 and 25 Nov 2026, KB rule riding.class_quests): the Warlock's mount quests teach
    # Apprentice and Journeyman riding, no trainer fee; the epic chain's own cost isn't in the data, so the total
    # says it unknown with the trainer's price beside it, never 0.
    tiers = {t["level"]: t for t in full["Warlock"]["gold"]["riding"]["tiers"]}
    assert tiers[40]["copper"] == 0 and tiers[40]["class_quest"]["quest"] == "Summon Felsteed"
    assert tiers[60]["class_quest"]["quest"] == "Dreadsteed of Xoroth"
    assert {tiers[40]["authority"], tiers[60]["authority"]} == {"official"}
    assert tiers[60]["copper"] is None and tiers[60]["quest_cost"].startswith("unknown")
    assert tiers[60]["trainer_copper"] == 10_000_000
    g = full["Warlock"]["gold"]
    assert g["total"].endswith("riding_60 unknown (Dreadsteed of Xoroth: class quest chain), trainer alternative "
                               "1000g") and g["total_complete"] is False
    assert g["parts_copper"]["riding_60"] is None and "riding_60" not in g["f"].split(" = ")[0]
    warrior = {t["level"]: t for t in full["Warrior"]["gold"]["riding"]["tiers"]}
    assert warrior[40]["copper"] == tiers[40]["trainer_copper"] and "class_quest" not in warrior[40]
    assert "total_complete" not in full["Warrior"]["gold"]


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
    prices = {k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}
    r = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, prices, None, to=50)
    assert r["steps"] == [f"1-50 Bolt of Linen Cloth x{crafts} (expected 119.4): 2 Linen Cloth a craft; Polestar's "
                          f"guide step 4"]
    linen = {m["item_id"]: m for m in r["mats"]}[LINEN]
    assert linen["need"] == 2 * crafts and linen["f"] == f"{crafts} x 2 Bolt of Linen Cloth (1-50)"
    assert r["mats_copper"] == 2 * crafts * PRICES[LINEN] and "ceil(E + 0.5 x SD)" in prealt.CRAFTS_F
    # A full route: every material's count is the sum of its terms, less what earlier steps made.
    full = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, prices, None)

    def term(t: str) -> int:
        head, *minus = t.split(" - ")
        return int(head.split(" x ")[0]) * int(head.split(" x ")[1].split()[0]) - sum(int(m.split()[0])
                                                                                     for m in minus)

    for m in full["mats"]:
        if m.get("f"):
            assert sum(term(t) for t in m["f"].split(" + ")) == m["need"], m
    assert full["complete"]
    # Polestar's last recipe from its own step (Runecloth Shoulders from 280, its pattern's price unknown: said, not
    # a reason to grind Runecloth Cuffs to grey), and the bolts made from Runecloth, none bought.
    assert any(x.startswith("280-300 Runecloth Shoulders") for x in full["steps"])
    assert BOLT_OF_RUNECLOTH not in {m["item_id"] for m in full["mats"]}
    assert all(int(x.split(" x")[1].split()[0]) < 160 for x in full["steps"] if "Runecloth" in x)


def test_the_runecloth_count_by_hand(ctx):
    # The Runecloth of Tailoring's route, by hand from each step's skill-ups (crafting.crafts_to_buy), its recipe's
    # reagents (client SkillLineAbility via craft-reference: a Belt 3 bolts, Cuffs 5, Shoulders 7) and 5 Runecloth a
    # bolt. The 13 bolts of the 205-214 bolt step feed the Belts (they were bought or made again before), and each
    # step that makes its bolts on the way says so in its line, so no count comes from a hidden step.
    main = prealt.Main("x", held={"bags": [], "bank": [], "counts": {"bags": {}, "bank": {}}})
    prices = {k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}
    r = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, prices, None)
    rune = [x for x in r["steps"] if "Runecloth" in x.split(":")[0]]
    crafts = {}
    for line in rune:
        span, rest = line.split(" ", 1)
        a, b = (int(v) for v in span.split("-"))
        name = rest.split(" x")[0]
        sp = next(int(k) for k, v in craftdata.reference()["recipes"].items() if v.get("name") == name
                  and v.get("p") == craftdata.line_of("Tailoring"))
        rec = craftdata.recipe(sp)
        n = crafting.crafts_to_buy(a, b, rec["y"], rec["g"])
        assert f" x{n} " in line
        crafts[name] = (n, dict(rec["r"]))
    bolts_made_by_step = crafts["Bolt of Runecloth"][0]
    bolts_used = sum(n * r_.get(BOLT_OF_RUNECLOTH, 0) for n, r_ in crafts.values())
    made_on_the_way = bolts_used - bolts_made_by_step
    assert sum(int(x.split("makes ")[1].split()[0]) for x in rune if "makes " in x) == made_on_the_way
    bolt_step = next(x for x in rune if x.split(" ", 1)[1].startswith("Bolt of Runecloth "))
    after = rune[rune.index(bolt_step) + 1]
    assert f"takes {bolts_made_by_step} Bolt of Runecloth made at {bolt_step.split()[0]}" in after
    runecloth = {m["item_id"]: m for m in r["mats"]}[RUNECLOTH]
    assert runecloth["need"] == 5 * bolts_used == 5 * (bolts_made_by_step + made_on_the_way)
    assert f"made Bolt of Runecloth for {after.split()[0]}" in runecloth["f"]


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
    cq = prealt.class_quests("SHAMAN", "Alliance")
    assert any(x.startswith("Da Voodoo (level 52, from 50") and x.endswith("quest 8413)") for x in cq["other_side_only"])
    assert cq["authority"] == "datamined" and "forever-db" in cq["src"]
    assert not any(x.startswith("Da Voodoo") for x in prealt.class_quests("SHAMAN", "Horde")["other_side_only"])
    assert any(x.startswith("Da Voodoo (level 52") for x in plans["Shaman"]["class_quests"]["other_side_only"])


def test_a_dwarf_shaman_gets_the_alliance_totem_quests(plans):
    # The Dwarf Shaman's own chain (quest-places' side 1, forever-db): Call of Fire, Water and Air from their
    # Alliance givers, never the Horde's Call of Air (1531, 1532) or its Fire and Water Sapta.
    cq = prealt.class_quests("SHAMAN", "Alliance")
    mine = {x.split(" (")[0]: x for x in cq["this_side"]}
    assert {"Call of Earth", "Call of Fire", "Call of Water", "Call of Air", "Earth Sapta", "Fire Sapta",
            "Water Sapta"} <= set(mine)
    assert "quest 94789)" in mine["Call of Air"] and "1531" not in mine["Call of Air"]
    assert "94466" in mine["Call of Fire"] and "1525" not in mine["Call of Fire"]
    assert "Teo Hammerstorm (Dun Morogh)" in mine["Call of Fire"]
    assert "94616" in mine["Water Sapta"] and "972" not in mine["Water Sapta"]
    assert not [x for x in cq["other_side_only"] if x.startswith(("Call of", "Fire Sapta", "Water Sapta"))]
    horde = {x.split(" (")[0]: x for x in prealt.class_quests("SHAMAN", "Horde")["this_side"]}
    assert "1531" in horde["Call of Air"] and "94789" not in horde["Call of Air"]
    # The summary keeps the chains without their ids; the section has them.
    assert any(x.startswith("Call of Air (level 30") for x in plans["Shaman"]["class_quests"]["this_side"])


def test_an_alt_sent_as_a_json_string_is_read(ctx, plans):
    # A client with an older tool list sends `alt` JSON-encoded: the same plan, and the same for the alt tools.
    again = tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": json.dumps({"class": "Warlock"})})
    assert again == plans["Warlock"]
    a = alt.parse(json.dumps({"class": "Warrior", "race": "Human", "level": 12}))
    assert (a.cls, a.level) == ("WARRIOR", 12)
    with pytest.raises(tools.ToolError, match="alt is an object"):
        tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": "a warlock"})


def test_unknowns_are_said(full):
    out = full["Warlock"]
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


# ---------------------------------------------------------------- the summary, its sections, the size cut

MUST_KEEP = ("race.by_race", "race.can_make", "race.races_on_side", "speed.route_hours_by_class",
             "levelling.talent_order", "send.bags", "send.gear", "send.mats", "gold.riding", "gold.when",
             "gear.by_bracket", "professions.planned", "professions.class_meta_pair", "professions.chosen.pick",
             "professions.chosen.runner_up", "professions.main_has", "route.by_bracket")


@pytest.mark.parametrize("cls", ["Warrior", "Shaman", "Warlock"])
def test_the_summary_keeps_the_whole_plan_in_short(plans, full, cls):
    # The owner's review of 2026-12-20: the cut dropped send.mats, the planned professions, the runner-up, the
    # meta pair and every gear row. The summary fits with every one of them whole, beside the full plan's.
    out, whole = plans[cls], full[cls]
    cut = (out.get("trimmed") or {}).get("cut", {})
    assert not [k for k in cut if any(k == p or k.startswith((p + ".", p + "[")) for p in MUST_KEEP)], cut
    assert out["send"] == whole["send"]
    pro = out["professions"]
    assert pro["planned"] == whole["professions"]["planned"] and pro["class_meta_pair"] == whole["professions"][
        "class_meta_pair"]
    assert pro["chosen"]["runner_up"] == whole["professions"]["chosen"]["runner_up"]
    # Every free row, the summary's without the kills counted and with the reliable piece by its kind only.
    assert [b["free"] for b in out["gear"]["by_bracket"]] == [[prealt._short_row(x) for x in b["free"]]
                                                               for b in whole["gear"]["by_bracket"]]
    assert sum(len(b["free"]) for b in out["gear"]["by_bracket"]) >= 60  # real-sized: ~80 a class
    assert [t["level"] for t in out["gold"]["riding"]] == [40, 60] and out["gold"]["f"] == whole["gold"]["f"]
    assert out["levelling"]["talent_order"] == whole["levelling"]["talent_order"]
    assert out["route"] == whole["route"]


@pytest.mark.parametrize("cls,name", [("Warrior", "gear"), ("Warlock", "professions"), ("Shaman", "send"),
                                      ("Warrior", "race"), ("Warlock", "bags"), ("Shaman", "class_quests")])
def test_a_section_pages_every_row(ctx, full, cls, name):
    head, rows, pages = section(ctx, cls, name)
    want_head, want_rows = prealt.section_rows(name, full[cls][name])
    assert rows == want_rows and head == want_head
    assert all(len(json.dumps(p, ensure_ascii=False)) <= tools.KB_CHARS and "trimmed" not in p for p in pages)
    assert pages[-1]["next_offset"] is None and pages[0]["total"] == len(rows)
    if name == "gear":  # every bracket's quest, dungeon and house rows; a smaller cap pages them all
        assert sum(r["kind"] == "free" for r in rows) == sum(len(b["free"]) for b in full[cls]["gear"]["by_bracket"])
        got, offset = [], 0
        while offset is not None:
            page = alttools.section_page(full[cls], "gear", offset, 4_000)
            assert len(json.dumps(page, ensure_ascii=False)) <= 4_000
            got += page["rows"]
            offset = page["next_offset"]
        assert got == want_rows
    with pytest.raises(tools.ToolError, match="section is one of"):
        tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": cls}, "section": "everything"})


def test_never_keeps_the_lists_inside_a_path():
    out = {"send": {"mats": list(range(50)), "gear": list(range(50))}, "other": list(range(400))}
    got = tools.fit(out, 600, never=("send",))
    assert got["send"] == out["send"] and len(got["other"]) < 400
    assert not [k for k in got["trimmed"]["cut"] if k.startswith("send")]


# ---------------------------------------------------------------- one costing for the bags

MOONCLOTH_BAG, MOONCLOTH, FELCLOTH, RUNE_THREAD = 14155, 14342, 14256, 14341
FELCLOTH_BAG, ENCHANTED_LEATHER, DARK_RUNE = 21341, 12810, 20520
MOON_EXTRA = {249431: 10, 249430: 2, 249409: 4}  # Mooncloth Bag's Forever reagents, a bag


def _tailor(prices: dict, held: dict, known: list[int]) -> craftdata.Who:
    sheet = gearsheets.sheet({**SHEET, "recipes": json.dumps([{"profession": "Tailoring", "known": known}])})
    return crafting.who_from(sheet, {"bags": list(held), "bank": [], "counts": {"bags": held, "bank": {}}},
                             {"latest": {k: {"price_copper": c, "seen_day": DAY} for k, c in prices.items()}})


def test_mooncloth_bags_cost_the_same_in_both_tools_and_say_the_cooldown():
    # A Mooncloth Bag a craft: 4 Bolts of Runecloth, 1 Mooncloth, 1 Rune Thread and its Forever reagents. Mooncloth
    # comes from 2 Felcloth on a 95-hour cooldown (client SpellCooldowns). The house lists Mooncloth: it is bought
    # (the route's rule), in both the pre-alt's bag and the professions tool's item plan, and the cooldown way is
    # said beside it. The main's 60 Runecloth make the bolts.
    extra = {i: 1_000 * (k + 1) for k, i in enumerate(MOON_EXTRA)}
    prices = {MOONCLOTH: 300_000, RUNECLOTH: 600, **extra}
    who = _tailor(prices, {FELCLOTH: 19, RUNECLOTH: 60}, [18445, 18560, 18401])
    per_bag = 5_000 + sum(n * extra[i] for i, n in MOON_EXTRA.items())
    way = prealt.craft_way(MOONCLOTH_BAG, 1, who)
    assert way["mats_copper"] == 300_000 + per_bag
    plan = crafting.plan({"profession": "Tailoring", "spell_id": 18445}, MOONCLOTH_BAG, who)
    assert plan["craft_copper"] == plan["item_mats_summary"]["cost_copper"] == way["mats_copper"]
    cd = way["reagent_cooldowns"][0]
    assert plan["reagent_cooldowns"] == way["reagent_cooldowns"]
    assert (cd["item"], cd["cooldown_h"], cd["crafts"], cd["held_make"]) == ("Mooncloth", 95, 0, 9)
    assert cd["buy_instead"]["copper"] == 300_000 and "95-hour cooldown" in cd["say"]
    # Nobody lists Mooncloth: four bags make four from 8 of the 19 Felcloth, one per cooldown, (4 - 1) x 95 h
    # = 11.9 days at least; the bolts past the main's 12 are made from bought Runecloth.
    prices.pop(MOONCLOTH)
    who = _tailor(prices, {FELCLOTH: 19, RUNECLOTH: 60}, [18445, 18560, 18401])
    way = prealt.craft_way(MOONCLOTH_BAG, 4, who)
    cd = way["reagent_cooldowns"][0]
    assert (cd["crafts"], cd["days_at_least"], cd["buy_instead"]) == (4, 11.9, "not listed at the house")
    assert {m["item_id"]: m["need"] for m in way["mats"]}[FELCLOTH] == 8
    assert way["mats_copper"] == 20 * 600 + 4 * per_bag
    plan = crafting.plan({"profession": "Tailoring", "spell_id": 18445}, MOONCLOTH_BAG, who)
    assert plan["reagent_cooldowns"][0]["crafts"] == 1 and plan["craft_copper"] == prealt.craft_way(
        MOONCLOTH_BAG, 1, who)["mats_copper"]


def test_a_felcloth_bag_is_priced_on_the_main_against_the_house():
    # Felcloth Bag (32-slot soul bag): 12 Felcloth, 6 Enchanted Leather, 2 Dark Rune, 4 Ironweb Spider Silk. The main
    # holds 19 Felcloth and 13 Ironweb: 6 x 17,000 + 2 x 10,750 = 123,500 (12g 35s) against the house's 24g. No
    # source in the data teaches Pattern: Felcloth Bag: said unknown, the pick conditional on it.
    prices = {ENCHANTED_LEATHER: 17_000, DARK_RUNE: 10_750, FELCLOTH_BAG: 240_000}
    who = _tailor(prices, {FELCLOTH: 19, IRONWEB_SILK: 13}, [18401])
    way = prealt.craft_way(FELCLOTH_BAG, 1, who, codex=True, unknown_source=True)
    assert way["mats_copper"] == 123_500 and way["copper"] is None
    assert way["learn"]["pattern"] == "Pattern: Felcloth Bag" and way["learn"]["source"].startswith("unknown")
    main = prealt.Main("x", gold_copper=10_000_000, held={"bags": [FELCLOTH, IRONWEB_SILK], "bank": [], "counts": {
        "bags": {FELCLOTH: 19, IRONWEB_SILK: 13}, "bank": {}}})
    bags = prealt.bags_section(main, {k: {"price_copper": c, "seen_day": DAY} for k, c in prices.items()}, who,
                               "WARLOCK", ["Tailoring"])
    soul = next(x for x in bags["special"] if x["kind"] == "soul")["best"]
    assert (soul["item"], soul["house_copper"], soul["pick"]) == ("Felcloth Bag", 240_000, "craft")
    assert "Pattern: Felcloth Bag" in soul["pick_if"] and "12g 35s" in soul["pick_if"] and "24g" in soul["pick_if"]


def test_mortal_strike_comes_at_40():
    # Mortal Strike (Arms row 7: 30 points in Arms first). The Arms points from 10 make 30 by level 39, so the
    # one-rank talent goes at 40, ahead of the multi-rank points the path put before it.
    picks = prealt.tree_first("WARRIOR")
    ms = next(p for p in picks if p["talent"] == "Mortal Strike")
    arms_before = sum(p["tree"] == "Arms" for p in picks if p["level"] < ms["level"])
    assert ms["level"] == 40 and arms_before == 30
    assert classguide.check_path("WARRIOR", {"picks": picks}) == []


def test_free_gear_is_levelling_gear_the_side_can_reach(full):
    # Free = a quest reward the side takes or a 5-man dungeon drop it can enter. Never: a legendary (client quality
    # 5: Thunderfury, Atiesh), an item that needs a reputation (the Bronze Dragonflight's signet, Brood of
    # Nozdormu), a quest whose chain takes a raid (forever-db type Raid: Onyxia's head before Celebrating Good
    # Times), a dungeon entered in the other side's capital (Ragefire Chasm, Orgrimmar).
    def u(sources):
        return {"sources": sources}

    quest = {"kind": "quest", "quest_id": 7496, "name": "Celebrating Good Times", "zone": "Stormwind City"}
    rfc = {"kind": "drop", "dungeon": True, "zone": "Ragefire Chasm", "boss": "Jergosh the Invoker"}
    blue = {"quality": 3, "bind": "pickup"}
    assert prealt._raid_gated(7496) and not prealt._raid_gated(1740)
    assert prealt._free_source(u([quest]), blue, "Alliance") is None
    assert prealt._free_source(u([{**quest, "quest_id": 1740, "name": "The Orb of Soran'ruk"}]), blue, "Alliance")
    assert prealt._free_source(u([{**quest, "quest_id": 1740}]), {"quality": 5}, "Alliance") is None
    assert prealt._free_source(u([{**quest, "quest_id": 1740}]), {"quality": 4, "rep": [910, 3]}, "Alliance") is None
    assert prealt._free_source(u([rfc]), blue, "Alliance") is None
    assert prealt._free_source(u([rfc]), blue, "Horde") == \
        "Ragefire Chasm: Jergosh the Invoker; rare drop: chance unknown"
    assert prealt._free_source(u([{**rfc, "dungeon": False, "zone": "Molten Core"}]), blue, "Horde") is None
    names = {x.split(": ", 1)[1].split(" (")[0] for out in full.values() for b in out["gear"]["by_bracket"]
             for x in b["free"]}
    assert not names & {"Thunderfury, Blessed Blade of the Windseeker", "Atiesh, Greatstaff of the Guardian",
                        "Onyxia Tooth Pendant", "Signet Ring of the Bronze Dragonflight"}
    assert not [x for out in full.values() for b in out["gear"]["by_bracket"] for x in b["free"] if "Ragefire" in x]


def test_a_caster_starts_with_a_wand_and_rare_drops_say_their_odds(plans, full):
    # A Gnome Warlock's Dun Morogh quests give staves and daggers with melee DPS only, which a caster's levelling
    # weights count 0: the wand is its weapon, bought now for 1s 55c (Artisan materials no longer hold it back).
    b = plans["Warlock"]["gear"]["by_bracket"][0]
    assert b["levels"] == [1, 9] and "melee DPS 0" in b["weapons"]
    assert any(x.startswith("1-9 Ranged: Lesser Magic Wand 1s 55c") for x in plans["Warlock"]["gold"]["gear_now"])
    # Every drop says its chance; a rare one (under 8%, or no chance in the data) its runs and the slot's surest
    # piece.
    rows = [x for out in full.values() for g in out["gear"]["by_bracket"] for x in g["free"] if " (quest " not in x
            and "(made: " not in x]
    assert rows and all("drop " in x or "drop: chance unknown" in x for x in rows)
    assert all("expect " in x.split("; reliable")[0] for x in rows if "rare drop " in x)
    assert all("; reliable: " in x for x in rows if "rare drop" in x)
    destiny = next(x for x in full["Warrior"]["gear"]["by_bracket"][5]["free"] if x.startswith("Main hand: Destiny"))
    assert "rare drop: chance unknown" in destiny and "reliable: Warblade of Caer Darrow (quest " in destiny
    assert prealt._odds({"chance_pct": 1}) == "rare drop 1%: expect 100 runs"
    assert prealt._odds({"chance_pct": 14.2857, "kills": 14}) == "drop 14% (14 kills)"


def test_the_last_bracket_is_scored_with_the_levelling_weights(full):
    # At 60 the gear advice takes the raid weights (armour 0, hit at its raid value) and a cloth caster robe with
    # hit (Robes of Dark Summons) was the Enhancement Shaman's 50-60 chest; scored at 59 the chest is no cloth.
    from wowstats.gear import refdata

    ref = refdata.reference()
    ids = {v: int(k) for k, v in (ref.data.get("names") or {}).items()}
    chest = next(x for x in full["Shaman"]["gear"]["by_bracket"][5]["free"] if x.startswith("Chest: "))
    assert ref.item(ids[chest[7:].split(" (")[0]])["subclass"] != 1, chest
    assert full["Shaman"]["gear"]["weights"]["label"] == "Leveling weights"


def test_a_route_never_plans_past_the_house_listings():
    # The house lists 1566 Runecloth: the cheapest route by price needs more past that than Polestar's steps do,
    # and a unit past the listed ones has no price, so the route is Polestar's, said why, the rest said short.
    main = prealt.Main("x", held={"bags": [], "bank": [], "counts": {"bags": {}, "bank": {}}})
    prices = {k: {"price_copper": c, "seen_day": DAY, **({"listed": 1566} if k == RUNECLOTH else {})}
              for k, c in PRICES.items()}
    r = prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, prices, None)
    assert r["chosen_by"] == "guide" and "Runecloth past the house's listings, Polestar's" in r["why_guide"]
    assert all("Polestar's guide step" in x for x in r["steps"])
    rc = {m["item_id"]: m for m in r["mats"]}[RUNECLOTH]
    assert rc["house_listed"] == 1566 and rc["beyond_listed"] == rc["need"] - 1566 == r["beyond_listed"]["Runecloth"]
    # No depth in the scan: the cheapest by price, as before.
    free = {k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}
    assert prealt.profession_route(craftdata.line_of("Tailoring"), "Alliance", main, free, None)["chosen_by"] == "cost"


def test_mining_goes_past_smelting_on_polestars_veins():
    # Polestar's Mining guide smelts to 140, then names the veins and the skill each needs to 300: the route
    # carries those stretches (no zones in the data, said), whole from 1 to 300.
    main = prealt.Main("x", held={"bags": [], "bank": [], "counts": {"bags": {}, "bank": {}}})
    prices = {k: {"price_copper": c, "seen_day": DAY} for k, c in PRICES.items()}
    r = prealt.profession_route(craftdata.line_of("Mining"), "Alliance", main, prices, None)
    assert r["complete"] and "why_incomplete" not in r and "not in the data" in r["gather_from"]
    spans = [tuple(int(v) for v in x.split(" ", 1)[0].split("-")) for x in r["steps"]]
    assert spans[0][0] == 1 and spans[-1][1] == 300
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:], strict=False))
    assert r["steps"][-1].startswith("275-300 Mine Dark Iron, Truesilver, Small Thorium and Rich Thorium")


def test_warlock_quests_in_the_barrens_are_both_sides():
    # Doan Karhan's Orb of Soran'ruk and Menara Voidrender's robe and orbs: forever-db opens them to both sides
    # (quest-places side 0, race mask 211 with the Human and the Gnome), so the Alliance takes them, said.
    q = prealt.class_quests("WARLOCK", "Alliance")
    barrens = [x for x in q["this_side"] if "(The Barrens)" in x]
    assert barrens and all("; both sides; quest" in x for x in barrens)
    assert any(x.startswith("The Orb of Soran'ruk") for x in barrens)
    assert not any("both sides" in x for x in q["other_side_only"])


def test_weapons_follow_the_specs_style(full):
    # The style comes from the plan's own build and the class's data: Mortal Strike and Two-Handed Weapon
    # Specialization or a Windfury spec with no Dual Wield (the client's Shaman proficiency has none) hold a
    # two-hander only; Dual Wield Specialization two weapons; casters a two-hander against main hand + held item.
    from wowstats.gear import refdata

    assert prealt.weapon_style("WARRIOR")["style"] == "2h" and prealt.weapon_style("SHAMAN")["style"] == "2h"
    assert prealt.weapon_style("ROGUE")["style"] == "dw" and prealt.weapon_style("WARLOCK")["style"] == "any"
    assert not (refdata.reference().gear["PROFICIENCY"]["SHAMAN"]).get("dualWield")
    ref = refdata.reference()
    ids = {v: int(k) for k, v in (ref.data.get("names") or {}).items()}
    for cls, out in full.items():
        style = out["gear"]["hands"]["style"]
        for b in out["gear"]["by_bracket"]:
            slots = {x.split(": ", 1)[0]: x.split(": ", 1)[1].split(" (")[0] for x in b["free"]}
            offs = [ids[slots["Off hand"]]] if "Off hand" in slots else []
            offs += [r["item_id"] for r in b["buy"] if r["slot"] == "Off hand"]
            if style == "2h":
                assert not offs, (cls, b["levels"], slots)
            for i in offs:
                assert prealt.off_hand_fits(ref.item(i), style), (cls, b["levels"], i)
    assert prealt.off_hand_fits({"inv": 14}, "shield") and not prealt.off_hand_fits({"inv": 14}, "any")
    assert prealt.off_hand_fits({"inv": 13}, "dw") and not prealt.off_hand_fits({"inv": 13}, "2h")
    free = {prealt.TWO_HAND: ("Main hand: Big (x) 10", 10, "Big", False),
            "Main hand": ("Main hand: Small (x) 6", 6, "Small", False), "Off hand": ("Off hand: S (x) 7", 7, "S", False)}
    got = dict(free)
    assert prealt._weapon_set(got, {}, "2h") == "two-hander only: Big" and set(got) == {"Main hand"}
    got = dict(free)
    assert prealt._weapon_set(got, {}, "any").startswith("main hand + held item 13 >") and got["Off hand"][2] == "S"
    got = dict(free)
    assert prealt._weapon_set(got, {}, "dw") is None and prealt.TWO_HAND not in got and "Off hand" in got


def test_gear_a_fresh_alt_cant_get_by_levelling_isnt_free():
    # A turn-in of items nobody drops (a full Darkmoon deck, Cenarion badges), a summoned foe's quest (The
    # Darkreaver Menace) and a summoned boss's drop (Lord Valthalak: a quest carries the amulet to him).
    assert prealt._brings(7929) and prealt._brings(8573) and prealt._brings(8258)
    assert not prealt._brings(92880) and not prealt._brings(4974)  # Rend: no summon item
    assert 16042 in prealt._summoned() and 10429 not in prealt._summoned()
    drop = {"kind": "drop", "dungeon": True, "zone": "Blackrock Spire", "boss": "Lord Valthalak", "npc_id": 16042}
    assert prealt._free_source({"sources": [drop]}, {"quality": 3}, "Alliance") is None
    assert prealt._free_source({"sources": [{**drop, "npc_id": 10429}]}, {"quality": 3}, "Alliance")
    # A dungeon over the bracket: Blackrock Spire isn't a 1-9 drop.
    assert prealt._free_source({"sources": [{**drop, "npc_id": 10429, "levels": [55, 60]}]}, {"quality": 3},
                               "Alliance", top=9) is None


def test_a_free_source_is_a_place_the_bracket_reaches(full):
    # A quest set inside a dungeon that opens over the bracket (Abandoned Hope: Blackrock Depths, 52) isn't a
    # 40-49 reward; a drop names its boss even when no database names the creature (Polestar's recorded kills).
    quest = {"kind": "quest", "quest_id": 4134, "name": "Abandoned Hope", "zone": "Blackrock Depths"}
    assert prealt._free_source({"sources": [quest]}, {"quality": 2}, "Alliance", top=49) is None
    assert prealt._free_source({"sources": [quest]}, {"quality": 2}, "Alliance", top=60)
    rows = [x for out in full.values() for b in out["gear"]["by_bracket"] for x in b["free"]]
    assert not [x for x in rows if ": drop)" in x], rows


def test_the_start_zone_follows_the_race(full):
    # No race asked: the fastest Polestar route's race, said; its 1-9 quests come from its own start guides only
    # (a Gnome Warlock: Dun Morogh, no Zephras Isle, Teldrassil or Elwynn), and other races' start quests never.
    for out in full.values():  # every class, no race asked: the fastest route's race, its hours said
        lv, rows = out["race"]["levelling_as"], out["race"]["by_race"]
        assert lv["race"] == min(rows, key=lambda r: r["route_h_1_60"])["race"], lv
        assert lv["why"].startswith("not asked: the fastest Polestar route") and out["gear"]["levels_1_9_as"]
    lv = full["Warlock"]["race"]["levelling_as"]
    off, start = prealt.race_quests("Alliance", prealt.race_field(lv["race"], "Alliance"))
    assert 92880 in off and 92880 not in start  # Return to Valanaar: Zephras Isle, the Skyborne's
    first = full["Warlock"]["gear"]["by_bracket"][0]["free"]
    assert first and not [x for x in first if any(z in x for z in ("Zephras Isle", "Teldrassil", "Elwynn"))]
    assert prealt.race_field("High Order Skyborne", "Alliance") == "Skyborne"


def test_the_alts_own_bound_craft_takes_its_slot(full):
    # The Warlock keeps Tailoring for Robe of the Void (binds on pickup, Warlock only): its 50-60 chest.
    chest = next(x for x in full["Warlock"]["gear"]["by_bracket"][5]["free"] if x.startswith("Chest: "))
    assert chest.startswith("Chest: Robe of the Void (made: Tailoring 295, binds on pickup)")


def test_a_twink_gets_its_part_in_the_summary_and_a_section(ctx):
    # alt.twink: per bracket the gear and enchant picks, their gold, the XP lock line; the summary stays under the
    # cap, every pick pages in section twink, and the plan without the flag has no such part.
    ask = {"char": fakes.CHAR, "alt": {"class": "Warrior", "twink": True}}
    out = tools.call(ctx, "class_guide", ask)
    assert len(json.dumps(out, ensure_ascii=False)) <= tools.KB_CHARS
    tw = out["twink"]
    assert [b["levels"] for b in tw["by_bracket"]] == [list(b) for b in classguide.BRACKETS]
    assert tw["xp_lock"] and "twink" in out["sections"]["names"] and out["alt"]["twink"] is True
    whole = alttools.plan_of(ctx, ask)["twink"]
    assert whole["total_copper"] == sum(b["copper"] for b in whole["by_bracket"])
    assert all("_twink" not in b for b in alttools.plan_of(ctx, ask)["gear"]["by_bracket"])
    for b in whole["by_bracket"]:
        assert b["copper"] == sum(r["copper"] for r in b["gear"] + b["enchants"])
        for r in b["gear"] + b["enchants"]:
            assert r["counted"] and r["levels_kept"] > 0
            assert r["value"] is None if not r["copper"] else r["value"] == round(
                r["gain"] * r["levels_kept"] / (r["copper"] / 10000), 2)
    rows, offset = [], 0
    while offset is not None:
        page = tools.call(ctx, "class_guide", {**ask, "section": "twink", "offset": offset})
        rows += page["rows"]
        offset = page["next_offset"]
    assert len(rows) == sum(len(b["gear"]) + len(b["enchants"]) + len(b["runner_up"]) for b in whole["by_bracket"])
    assert "twink" not in tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": "Warrior"}})
    with pytest.raises(tools.ToolError, match="alt.twink"):
        tools.call(ctx, "class_guide", {"char": fakes.CHAR, "alt": {"class": "Warrior"}, "section": "twink"})
