"""The Favor gear plan (wow_forever_coach.favorplan): picks per slot, the order under the standings, the ways to the Favor
and the standing, on made-up upgrades over the real offers (favor.json) and rules (favor-rules.json)."""
import json

import pytest

from wow_forever_coach import craftdata, crafting, favor, favorplan, writs
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import dungeons as geardungeons
from wow_forever_coach.gear import refdata as gearrefdata

TAILORING, ENCHANTING = 197, 333
# Real Alliance offers: Netherpearl Shoulders (60 Favor, skill 195), Netherpearl Cuffs (60, 205), Black Sandals
# (90 Favor, Honored, 235), Radiant Staff (120 Favor, Friendly or Honored, 220).
SHOULDERS, CUFFS, SANDALS, STAFF = 1257453, 1257459, 1257482, 1249061
LINEN, WOOL, COPPER_TUBE = 2589, 2592, 4361
# The empty Waylaid Crates (favor.json's crates): an item of their own, bought on the house or looted.
CRATES = [c["item"] for c in favor.doc()["crates"]["items"]]
CRATE_PRICES = {c: {"price_copper": 80, "listed": 50} for c in CRATES}


def who(**kw) -> craftdata.Who:
    base = {"ranks": {TAILORING: 236, ENCHANTING: 225}, "caps": {}, "known": {TAILORING: set(), ENCHANTING: set()},
            "side": "Alliance", "held": {"bags": {}, "bank": {}}, "ids": set(), "reps": {}, "prices": {}}
    return craftdata.Who(**{**base, **kw})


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
    # 7,000 rep of writs: 35 if all Artisan (200) to 94 if all Journeyman (75); no days (no daily cap).
    assert p["writs"]["count_min"] == 24 and p["writs"]["count"] == 40 and p["writs"]["daily_cap"] is None


def test_a_pattern_above_the_skill_or_already_known_is_no_purchase():
    w = who(ranks={TAILORING: 200, ENCHANTING: 225}, known={TAILORING: {SHOULDERS}, ENCHANTING: set()})
    p = favorplan.plan(UPS, w)
    assert [x["slot"] for x in p["picks"]] == ["Weapons"]
    assert favorplan.plan(UPS[:1], w) is None


def test_no_pattern_is_bought_for_a_slot_a_known_or_held_one_already_serves_as_well():
    """2026-12-10: Gilded Waistcord and Gilded Sandals planned while Black Waistcord and Black Sandals were known.
    A known recipe (or a pattern in the bags) that makes an upgrade at least as good keeps the slot out of the
    plan; a bigger gain from a Favor pattern is still worth its Favor."""
    black, gilded = up(254113, 8, 16.0, SANDALS), up(254111, 8, 15.0, 1257481)
    p = favorplan.plan([black, gilded, UPS[0]], who(known={TAILORING: {SANDALS}, ENCHANTING: set()}))
    assert [x["slot"] for x in p["picks"]] == ["Shoulder"]
    pattern = next(int(i) for i, (sp, _r) in craftdata.reference()["patterns"].items() if sp == SANDALS)
    p = favorplan.plan([black, gilded, UPS[0]], who(held={"bags": {pattern: 1}, "bank": {}}, ids={pattern}))
    assert [x["slot"] for x in p["picks"]] == ["Shoulder"]
    better = up(254111, 8, 20.0, 1257481)
    p = favorplan.plan([black, better], who(known={TAILORING: {SANDALS}, ENCHANTING: set()}))
    assert [x["item_id"] for x in p["picks"]] == [254111]


def test_main_hand_and_off_hand_are_one_setup():
    off = up(249453, 17, 30.0, STAFF, "Enchanting")
    p = favorplan.plan([UPS[3], {**off, "item_id": 1}], who())
    assert len(p["picks"]) == 1 and p["picks"][0]["gain"] == 30.0


def test_held_crates_fill_only_what_is_needed_then_the_house_within_its_listings():
    held = {"bags": {WOOL: 1000, **{c: 2 for c in CRATES}}, "bank": {}}
    p = favorplan.plan(UPS[:1], who(held=held, ids={WOOL, *CRATES}))
    # 60 Favor: the first crate's 50 (Wool, held), then one Journeyman Textiles crate (10) of the many held.
    assert p["first_crate"]["fill"]["held"] and p["held_crates"][0]["count"] == 1
    assert p["routes"]["gold"]["copper"] == 0 and p["routes"]["free"]["gather_favor"] == 0
    # The same Wool without the empty crates: each fill takes one bought at the house's price (80c here).
    p = favorplan.plan(UPS[:1], who(held={"bags": {WOOL: 1000}, "bank": {}}, ids={WOOL}, prices=CRATE_PRICES))
    # The first crate's 80c and the Journeyman Textiles crate's 80c.
    assert p["first_crate"]["fill"]["copper"] == 80 and p["routes"]["gold"]["copper"] == 160
    assert any("buy 1 empty crate, ~80c" in s for s in p["steps"])
    # No holdings, Linen listed for two crates only: the house's depth caps it, the vendor's tubes take the rest.
    prices = {LINEN: {"price_copper": 10, "listed": 80}, **CRATE_PRICES}
    p = favorplan.plan(UPS[:1], who(prices=prices))
    linen = [f for f in p["routes"]["gold_only"]["fills"] if f["material_item"] == LINEN]
    assert sum(f["buy"] for f in linen) + (p["first_crate"]["fill"]["per_crate"]
                                           if p["first_crate"]["fill"]["material"] == "Linen Cloth" else 0) <= 80
    assert p["routes"]["gold_only"]["favor"] >= 10 and not p["routes"]["gold_only"]["short_favor"]
    assert any(s.startswith("Buy ") and "(vendor, " in s for s in p["steps"])


def test_the_tool_brief_stays_within_its_budget():
    """The block next_moves, plan_session and professions carry: every pick and every route, under 5,000
    characters (the demo's is about 3,000)."""
    b = favorplan.brief(favorplan.plan(UPS, who(prices={LINEN: {"price_copper": 10, "listed": 80}, **CRATE_PRICES})))
    assert len(json.dumps(b)) < 5000
    assert b["steps"] and b["gold_only"]["buy"] and b["free_route"]["why"]


def test_the_writs_are_a_count_and_their_gold_never_days_and_missing_prices_are_named():
    """Since the 2026-12-08 hotfix each writ is a one-time quest (before: once every 12 hours), so
    the standing is a count of writs, their gold (writ + item on the house) and travel, never days. A writ's
    rank isn't in the data: the count is a range. And "no price: A, B…" in place of a count."""
    p = favorplan.plan([UPS[0], UPS[3]], who())
    # From 0: Friendly is 3,000 (2,000 from the first crate, 1,000 of writs: 4 Artisan to 6 Journeyman at
    # 300/175 since 2026-12-08); Honored 9,000 (7,000 of writs: 24 to 40), so 20-34 more if the staff asks Honored.
    assert p["writs_text"].startswith("4-6 writs to Friendly; item 249453 may need Honored: 20-34 more writs (175-300 rep "
                                      "each by rank; a writ's rank isn't in the data; no writ with its item priced")
    assert "day" not in p["writs_text"] and not any("a day" in s for s in p["steps"])
    assert favorplan.no_price(list("ABCDEF")) == "no price: A, B, C, D +2 more"
    assert favorplan.no_price(["A"]) == "no price: A"
    assert any("no price: " in s for s in p["steps"])


def test_the_writs_cost_the_cheapest_writs_and_their_items_on_the_house():
    """Two writs listed with their items priced: the plan's 6 writs take both, cheapest first, and say how many
    more aren't listed; a writ whose item has no price is left out."""
    (w1, i1), (w2, i2), (w3, _) = [(w["writ"], w["item"]) for w in writs.table().values()][:3]
    prices = {w1: {"price_copper": 500}, i1: {"price_copper": 1000}, w2: {"price_copper": 100},
              i2: {"price_copper": 200}, w3: {"price_copper": 1}}
    p = favorplan.plan([UPS[0]], who(prices=prices))
    ah = p["writs"]["ah"]
    assert ah["writs"] == 2 and ah["short"] == 4 and ah["copper"] == 1800
    assert [o["writ_item"] for o in ah["cheapest"]] == [w2, w1]
    assert "cheapest 2 on your auction house ~18s (writ + item), 4 more not listed" in p["writs_text"]


def test_the_one_time_quests_come_first_and_cut_the_writs_once_shipping_label_is_done():
    """2026-12-08 hotfix (blue post): You're Hired! (after Shipping Label, 3,000 rep, 25 Favor) and Special
    Deliveries (3 writs, 4,000 rep, 30 Favor; writs since the change count) come before any writ; a completed
    writ quest is gone (one-time) and counts toward Special Deliveries."""
    first_writ = next(iter(writs.table()))
    on_dec_8, on_dec_7 = 1796688000, 1796601600  # the Recorder's hand-in times (UTC midnight)
    p = favorplan.plan([UPS[0], UPS[3]], who(quests_done={98247, first_writ}, writ_turnins={first_writ: on_dec_8}))
    w = p["writs"]
    assert [q["quest"] for q in w["chain"]] == ["You're Hired!", "Special Deliveries"]
    # Shipping Label done is the first crate done: Friendly's 3,000 from the chain alone.
    assert not p["first_crate"]["rep"] and p["first_crate"]["why_done"] == "Shipping Label handed in"
    assert w["chain_rep"] == 3000 and w["writs_rep"] == 0
    assert w["chain"][1]["status"].startswith("1 of 3 writs done since 2026-12-08")
    assert any(s.startswith("You're Hired!: 3 more stocked Waylaid Crates, +3,000 rep, +25 Favor") for s in p["steps"])
    assert "cover it" in p["writs_text"]
    listed = {writs.table()[first_writ]["writ"]: {"price_copper": 100}}
    assert first_writ not in {r["quest_id"] for r in writs.rows(who(quests_done={first_writ}, prices=listed,
                                                                     writ_turnins={first_writ: on_dec_8}))}
    # Done on 2026-12-07, while writs were dailies (or with no dated hand-in): not counted, shown as maybe again.
    p = favorplan.plan([UPS[0], UPS[3]], who(quests_done={98247, first_writ}, writ_turnins={first_writ: on_dec_7}))
    assert p["writs"]["chain"][1]["status"].startswith("0 of 3 writs done since 2026-12-08")
    row = next(r for r in writs.rows(who(quests_done={first_writ}, prices=listed)) if r["quest_id"] == first_writ)
    assert "may be available again" in row["may_be_again"]
    p = favorplan.plan([UPS[0]], who(quests_done=set()))
    assert not p["writs"]["chain"][0]["qualifies"] and p["writs"]["writs_rep"] == 1000
    assert any(s.startswith("You're Hired! (+3,000 rep, +25 Favor, once): needs Shipping Label first")
               for s in p["steps"])


def test_the_favor_held_comes_off_the_plan_and_the_model_names_the_crate_first():
    """The eval of 2026-12-09: 195 Merchant's Favor held (currency 3402) but the plan said "Favor held isn't
    recorded: counted from 0", and its model said reputation was "paid with Craftsman's Writs" while its first
    step gave the first crate's 2,000."""
    none = favorplan.plan(UPS, who(prices=CRATE_PRICES))
    held = favorplan.plan(UPS, who(favor_held=195, prices=CRATE_PRICES))
    assert none["favor_held"] is None and "isn't recorded" in none["favor_held_why"]
    assert held["favor_held"] == 195 and held["favor_to_earn"] == held["favor_total"] - 195
    assert held["routes"]["gold_only"]["favor"] < none["routes"]["gold_only"]["favor"]
    b = favorplan.brief(held)
    assert "195 held" in b["model"] and b["favor_held"].startswith("you hold 195")
    assert b["model"].index("first Waylaid Crate") < b["model"].index("Craftsman's Writs")


def test_gear_and_professions_count_the_same_writs():
    """The eval of 2026-12-09: Special Deliveries "3 of 3" in the writs view, "0 of 3" in the Favor plan, because
    gearadvice.advise built its crafter with the quests done and no hand-in times (every writ counted as done before
    the one-time rule). One builder (crafting.crafter_of) for both, fed by the gear inputs' writ_turnins."""
    first_writ = next(iter(writs.table()))
    on_dec_8 = 1796688000
    gi = {"level": 53, "zone": None, "done": {98247, first_writ}, "weights": None, "held": None, "market": None,
          "writ_turnins": {first_writ: on_dec_8}}
    assert geardungeons.gear_args(gi)["writ_turnins"] == {first_writ: on_dec_8}
    seen = {}

    def keep(ups, who):
        seen["who"] = who

    with pytest.MonkeyPatch.context() as m:
        m.setattr(favorplan, "plan", keep)
        gearadvice.advise(gearrefdata.reference(), {"class": "PRIEST", "race": "Human", "faction": "Alliance"}, spec="holy",
                          **geardungeons.gear_args(gi))
    prof = crafting.crafter_of({}, None, None, done=gi["done"], writ_turnins=gi["writ_turnins"], level=53)
    for who_ in (seen["who"], prof):
        assert favor.writ_chain(who_)[1]["status"].startswith("1 of 3 writs done since 2026-12-08")


def test_the_first_crate_reads_the_shipping_label_and_youre_hired_is_said_unknown_once():
    """The eval of 2026-12-09: at 2,400 rep with Shipping Label handed in, the path still offered "your first
    Waylaid Crate once for 2,000 rep, if not handed in yet", and You're Hired! said "whether you took or handed it
    in isn't in our quest data yet". Shipping Label (98247/98248, what the stocked crate gives) is the first
    crate's quest; You're Hired!'s id is in neither the client's QuestV2 nor forever-db: unknown, said once."""
    done = favorplan.plan([UPS[0]], who(quests_done={98247}))
    assert done["first_crate"]["done"] and not any("first Waylaid" in s for s in done["steps"])
    hired = next(s for s in done["steps"] if s.startswith("You're Hired!"))
    assert hired.endswith("(once; open to you; unknown: hand-in not recorded)")
    assert sum("unknown: hand-in not recorded" in s for s in done["steps"]) == 1
    todo = favorplan.plan([UPS[0]], who(quests_done=set()))
    assert not todo["first_crate"]["done"] and todo["steps"][0].startswith("Fill your first Waylaid Crate")
    assert favor.first_crate_done(who()) is None  # no quest data: the standing decides, as before


def test_held_crates_leave_the_favor_held_and_the_slot_skip_alone():
    """Release run of 2026-12-10: the held-fills loop reused the name of the Favor held, so with Wool and empty
    crates in the bags but no Favor recorded the plan said "0 / 180" instead of "180 to earn"."""
    held = {"bags": {WOOL: 1000, **{c: 2 for c in CRATES}}, "bank": {}}
    black, gilded = up(254113, 8, 16.0, SANDALS), up(254111, 8, 15.0, 1257481)
    w = who(held=held, ids={WOOL, *CRATES}, known={TAILORING: {SANDALS}, ENCHANTING: set()})
    p = favorplan.plan([black, gilded, UPS[0]], w)
    assert p["held_crates"] and p["held_crates"][0]["crates_held"] == 1
    assert p["favor_held"] is None and p["favor_to_earn"] == p["favor_total"] == 60
    assert "isn't recorded" in p["favor_held_why"]
    # The known Black Sandals still keep the Feet slot out of the plan.
    assert [x["slot"] for x in p["picks"]] == ["Shoulder"]
    # Without the empty crates the held fill buys its crate: still no Favor held.
    p = favorplan.plan([black, gilded, UPS[0]], who(held={"bags": {WOOL: 1000}, "bank": {}}, ids={WOOL},
                                                     known={TAILORING: {SANDALS}, ENCHANTING: set()},
                                                     prices=CRATE_PRICES))
    assert p["held_crates"][0]["crates_to_buy"] == 1 and p["favor_held"] is None
    b = favorplan.brief(p)
    assert "held," not in b["model"] and b["favor_held"] == "Favor held isn't recorded: counted from 0"
    p = favorplan.plan([UPS[0]], who(held=held, ids={WOOL, *CRATES}, favor_held=20))
    assert p["favor_held"] == 20 and p["favor_to_earn"] == 40
