"""A pre-alt (class_guide with `alt`): an account of two characters, its main a level-60 Gnome Priest with
gold, bags, a bank and the Alliance house's scans, asks how to level a Warrior, a Shaman and a Warlock it hasn't
made. Each plan has every section, prices from the account's house, what the main holds that fits in `send`,
and says what isn't known."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.mcp import fakes
from wowstats import prealt
from wowstats.mcp import tools
from wowstats.mcp.store import Store

NOW = datetime.now(UTC)
T = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
DAY = (NOW - timedelta(days=1)).date().isoformat()
BACKPACK, RUNECLOTH_BAG, RUNECLOTH, LINEN, LIGHT_LEATHER = 4500, 14046, 14047, 2589, 2318
OVERSEERS_CLOAK, DEFIAS_RING = 1190, 1077  # BoE, worn by any class from 15 and 21
FIRECALLER_CLOAK, SLUDGE_BAND, SWAMP_BAND = 284187, 286535, 285089  # BoE, listed at the house
SHEET = {"_time": T, "feed": "wow-gear", "class": "PRIEST", "race": "Gnome", "faction": "Alliance", "level": 60,
         "spec": "Shadow", "items": json.dumps([]),
         "professions": json.dumps([{"name": "Tailoring", "rank": 300}, {"name": "Enchanting", "rank": 280}])}
BAGS = {"_time": T, "feed": "wow-bags", "bags": json.dumps([BACKPACK, RUNECLOTH, OVERSEERS_CLOAK]),
        "bank": json.dumps([DEFIAS_RING, LINEN, RUNECLOTH_BAG, LIGHT_LEATHER]),
        "bags_n": json.dumps([[BACKPACK, 1], [RUNECLOTH, 60], [OVERSEERS_CLOAK, 1]]),
        "bank_n": json.dumps([[DEFIAS_RING, 1], [LINEN, 40], [RUNECLOTH_BAG, 2], [LIGHT_LEATHER, 50]])}
SNAP = {"_time": T, "feed": "wow-character", "level": 60, "money_copper": 12_345_678, "zone": "Ironforge"}
LEVEL = {"_time": T, "kind": "level", "level": 60}
PRICES = {BACKPACK: 90_000, RUNECLOTH_BAG: 120_000, FIRECALLER_CLOAK: 5_000, SLUDGE_BAND: 7_000,
          SWAMP_BAND: 9_000, LINEN: 20}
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
    # The Warlock's meta pair is the main's own (Tailoring and Enchanting): the alt gets a pair beside it, a
    # gatherer that feeds the main's crafts and a craft no one on the account has, and the main's leather goes.
    pro = plans["Warlock"]["professions"]
    assert pro["class_meta_pair"] == ["Tailoring", "Enchanting"]
    assert not set(pro["planned"]) & {"Tailoring", "Enchanting"} and pro["chosen"]["runner_up"]
    assert pro["chosen"]["meta_pair_duplicates_main"] == ["Tailoring", "Enchanting"]
    gatherer = next(p for p in pro["planned"] if p in prealt.GATHERERS)
    assert f"{gatherer} feeds the main's Enchanting and Tailoring" in pro["chosen"]["why"]
    assert set(pro["routes"]) == set(pro["planned"])
    sent = {m["item_id"]: m["count"] for m in plans["Warlock"]["send"]["mats"]}
    if "Leatherworking" in pro["planned"]:
        assert sent.get(LIGHT_LEATHER) == 50
    # The Shaman's meta pair (Leatherworking and Skinning) shares none of the main's: kept.
    assert plans["Shaman"]["professions"]["chosen"]["why"].startswith("the class meta's pair")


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
