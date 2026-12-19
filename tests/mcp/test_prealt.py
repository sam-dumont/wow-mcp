"""A pre-alt (class_guide with `alt`): an account of two characters, its main a level-60 Gnome Priest with
gold, bags, a bank and the Alliance house's scans, asks how to level a Warrior, a Shaman and a Warlock it hasn't
made. Each plan has every section, prices from the account's house, what the main holds that fits in `send`,
and says what isn't known."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.mcp import fakes
from wowstats import alt, crafting, prealt
from wowstats.gear import sheets as gearsheets
from wowstats.mcp import tools
from wowstats.mcp.store import Store

NOW = datetime.now(UTC)
T = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
DAY = (NOW - timedelta(days=1)).date().isoformat()
BACKPACK, RUNECLOTH_BAG, RUNECLOTH, LINEN, LIGHT_LEATHER = 4500, 14046, 14047, 2589, 2318
MAGEWEAVE_BAG, MAGEWEAVE_BOLT, RUGGED_LEATHER, RUNECLOTH_BAG_PATTERN = 10050, 4339, 8170, 14468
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
          RUNECLOTH: 600, RUNECLOTH_BAG_PATTERN: 7_000}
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


SECTIONS = ("alt", "main", "auction_house", "race", "levelling", "speed", "send", "gold", "bags", "gear",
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
    assert "levelling.talent_order" not in (out.get("trimmed") or {}).get("cut", {})
    assert out["race"]["authority"] == "client data" and out["race"]["can_make"]
    assert out["speed"]["rank"].endswith("(1 = fastest)")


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
        listed = {r["item_id"]: r["copper"] for b in out["gear"]["by_bracket"] for r in b["items"]}
        assert listed and all(PRICES[i] == c for i, c in listed.items())
        sizes = {x["item_id"]: x["price"]["copper"] for x in out["bags"]["house_cheapest_by_size"]}
        assert sizes[BACKPACK] == PRICES[BACKPACK]
        # The gold to set aside: its parts and the sum, the bags priced at the house.
        g = out["gold"]
        assert g["total_copper"] == sum(g["parts_copper"].values()) and g["parts_copper"]["bags"] == 4 * PRICES[
            BACKPACK]
        # The riding tiers apart, each due at its level, and what is due by each level sums to the total.
        tiers = {t["level"]: t["copper"] for t in g["riding"]["tiers"]}
        assert list(tiers) == [40, 60]
        assert (g["parts_copper"]["riding_40"], g["parts_copper"]["riding_60"]) == (tiers[40], tiers[60])
        when = {w["by_level"]: w for w in g["when"]}
        assert when[40]["copper"] >= tiers[40] and when[60]["copper"] >= tiers[60]
        assert g["when"][-1]["so_far_copper"] == g["total_copper"]
        assert g["main_gold_copper"] == 12_345_678 and g["main_covers"] is (g["total_copper"] <= 12_345_678)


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
    # The gold to set aside takes the biggest size's cheaper way.
    assert sizes[16]["pick"] == "buy" and plans["Warlock"]["gold"]["parts_copper"]["bags"] == sizes[16]["copper"]


def test_class_mount_quests_teach_riding(plans):
    # Blizzard's Forever hotfixes (9 and 25 Nov 2026, KB rule riding.class_quests): the Warlock's mount quests teach
    # Apprentice and Journeyman riding, no trainer fee; the epic chain's own cost isn't in the data.
    tiers = {t["level"]: t for t in plans["Warlock"]["gold"]["riding"]["tiers"]}
    assert tiers[40]["copper"] == 0 and tiers[40]["class_quest"]["quest"] == "Summon Felsteed"
    assert tiers[60]["class_quest"]["quest"] == "Dreadsteed of Xoroth"
    assert {tiers[40]["authority"], tiers[60]["authority"]} == {"official"}
    assert tiers[60]["quest_cost"].startswith("unknown") and tiers[60]["trainer_copper"] > 0
    warrior = {t["level"]: t for t in plans["Warrior"]["gold"]["riding"]["tiers"]}
    assert warrior[40]["copper"] == tiers[40]["trainer_copper"] and "class_quest" not in warrior[40]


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
