"""The Favor gear plan (wowstats.favorplan): picks per slot, the order under the standings, the ways to the Favor
and the standing, on made-up upgrades over the real offers (favor.json) and rules (favor-rules.json)."""
import json

from wowstats import crafting, favorplan

TAILORING, ENCHANTING = 197, 333
# Real Alliance offers: Netherpearl Shoulders (60 Favor, skill 195), Netherpearl Cuffs (60, 205), Black Sandals
# (90 Favor, Honored, 235), Radiant Staff (120 Favor, Friendly or Honored, 220).
SHOULDERS, CUFFS, SANDALS, STAFF = 1257453, 1257459, 1257482, 1249061
LINEN, WOOL, COPPER_TUBE = 2589, 2592, 4361


def who(**kw) -> crafting.Who:
    base = {"ranks": {TAILORING: 236, ENCHANTING: 225}, "caps": {}, "known": {TAILORING: set(), ENCHANTING: set()},
            "side": "Alliance", "held": {"bags": {}, "bank": {}}, "ids": set(), "reps": {}, "prices": {}}
    return crafting.Who(**{**base, **kw})


def up(item, slot, gain, spell, profession="Tailoring", **kw) -> dict:
    return {"item_id": item, "name": f"item {item}", "slot": slot, "slot_name": {3: "Shoulder", 8: "Feet", 9: "Wrist",
            16: "Main hand", 17: "Off hand"}[slot], "gain": gain, "now": True,
            "sources": [{"kind": "craft", "profession": profession, "spell": spell}], **kw}


UPS = [up(254055, 3, 17.0, SHOULDERS), up(254113, 8, 16.0, SANDALS), up(254067, 9, 11.2, CUFFS),
       up(249453, 16, 23.4, STAFF, "Enchanting")]


def test_one_pattern_a_slot_ordered_by_standing_then_gain_per_favor():
    p = favorplan.plan(UPS + [up(254061, 3, 9.0, 1257450)], who())
    assert [x["slot"] for x in p["picks"]] == ["Shoulder", "Weapons", "Wrist", "Feet"]  # 0.283, 0.195, 0.187 a Favor
    assert [x["standing"] for x in p["picks"]] == ["Friendly", "Friendly", "Friendly", "Honored"]
    assert p["picks"][1]["standing_words"] == "Friendly or Honored (the vendor shows which)"
    assert p["favor_total"] == 60 + 60 + 120 + 90 and p["standing_needed"] == "Honored"
    assert [m["standing"] for m in p["milestones"]] == ["Friendly", "Honored"]
    # From 0: Honored is 3,000 + 6,000; the first crate gives 2,000 of it, the writs the rest.
    assert p["rep_to_go"] == 9000 and p["first_crate"]["rep"] == 2000 and p["writs"]["rep"] == 7000
    assert p["writs"]["days_fast"] == 18 and p["writs"]["days_slow"] == 94


def test_a_pattern_above_the_skill_or_already_known_is_no_purchase():
    w = who(ranks={TAILORING: 200, ENCHANTING: 225}, known={TAILORING: {SHOULDERS}, ENCHANTING: set()})
    p = favorplan.plan(UPS, w)
    assert [x["slot"] for x in p["picks"]] == ["Weapons"]
    assert favorplan.plan(UPS[:1], w) is None


def test_main_hand_and_off_hand_are_one_setup():
    off = up(249453, 17, 30.0, STAFF, "Enchanting")
    p = favorplan.plan([UPS[3], {**off, "item_id": 1}], who())
    assert len(p["picks"]) == 1 and p["picks"][0]["gain"] == 30.0


def test_held_crates_fill_only_what_is_needed_then_the_house_within_its_listings():
    held = {"bags": {WOOL: 1000}, "bank": {}}
    p = favorplan.plan(UPS[:1], who(held=held, ids={WOOL}))
    # 60 Favor: the first crate's 50 (Wool, held), then one Journeyman Textiles crate (10) of the many held.
    assert p["first_crate"]["fill"]["held"] and p["held_crates"][0]["count"] == 1
    assert p["routes"]["gold"]["copper"] == 0 and p["routes"]["free"]["gather_favor"] == 0
    # No holdings, Linen listed for two crates only: the house's depth caps it, the vendor's tubes take the rest.
    prices = {LINEN: {"price_copper": 10, "listed": 80}}
    p = favorplan.plan(UPS[:1], who(prices=prices))
    linen = [f for f in p["routes"]["gold_only"]["fills"] if f["material_item"] == LINEN]
    assert sum(f["buy"] for f in linen) + (p["first_crate"]["fill"]["per_crate"]
                                           if p["first_crate"]["fill"]["material"] == "Linen Cloth" else 0) <= 80
    assert p["routes"]["gold_only"]["favor"] >= 10 and not p["routes"]["gold_only"]["short_favor"]
    assert any(s.startswith("Buy ") and "(vendor, " in s for s in p["steps"])


def test_the_tool_brief_stays_within_its_budget():
    """The block next_moves, plan_session and professions carry: every pick and every route, under 5,000
    characters (the demo's is about 3,000)."""
    b = favorplan.brief(favorplan.plan(UPS, who(prices={LINEN: {"price_copper": 10, "listed": 80}})))
    assert len(json.dumps(b)) < 5000
    assert b["steps"] and b["gold_only"]["buy"] and b["free_route"]["why"]


def test_the_days_are_one_figure_with_what_honored_would_add_and_missing_prices_are_named():
    """Owner, 2026-12-08: "≈3 days to Friendly · +N if the staff needs Honored", the writ amounts said to be the
    guides'; and "no price: A, B…" in place of a count."""
    p = favorplan.plan([UPS[0], UPS[3]], who())
    # From 0: Friendly is 3,000 (2,000 from the first crate, 1,000 from 400 a day of writs: 3 days); Honored
    # 9,000 (7,000 of writs: 18 days), so 15 more if the staff's 120-Favor tier asks Honored.
    assert p["days_text"].startswith("≈3 days to Friendly · +15 if item 249453 needs Honored (guide figures")
    assert favorplan.no_price(list("ABCDEF")) == "no price: A, B, C, D +2 more"
    assert favorplan.no_price(["A"]) == "no price: A"
    assert any("no price: " in s for s in p["steps"])
