"""Twink mode's buy rule and enchant picks (wowstats.twink) on hand-made brackets: value = gain x levels kept /
gold, counted at or above the bag bar (D-769), per slot the counted option with the highest gain."""

from __future__ import annotations

from wowstats import craftdata, prealt, twink

BAR = 5.39  # the plan's bag upgrade: 8 slots x 59 levels / 87g 51s


def opt(item: str, score: float, copper: int, at: int, how: str = "house", **kw) -> dict:
    return {"slot": kw.pop("slot", "Head"), "item": item, "item_id": abs(hash(item)) % 10**6, "score": score,
            "wear_at": at, "inv": kw.pop("inv", 1), "how": how, "copper": copper, **kw}


def test_a_pick_is_the_counted_option_with_the_highest_gain():
    # 10-19: the free helm scores 14. A 1g helm worn 15-22 (the 20-29 free helm scores 25 from 22): gain 6 x 7
    # levels / 1g = 42 >= 5.39, counted. A 50g helm scoring 30 is kept to 60 (nothing later beats it):
    # 16 x 45 / 50 = 14.4, counted too and the bigger gain, so it is the pick. A held helm costs nothing.
    b10 = {"levels": [10, 19], "base": {"Head": {"score": 14, "item": "Quest Helm", "at": 12}},
           "cands": {"Head": [opt("Cheap Helm", 20, 10_000, 15), opt("Dear Helm", 30, 500_000, 15)]}}
    b20 = {"levels": [20, 29], "base": {"Head": {"score": 25, "item": "Later Helm", "at": 22}}, "cands": {}}
    got = twink.gear_picks([b10, b20], BAR)
    pick = got[0]["gear"][0]
    assert pick["item"] == "Dear Helm" and pick["over"] == "Quest Helm"
    assert (pick["gain"], pick["from_level"], pick["kept_until"], pick["levels_kept"]) == (16.0, 15, 60, 45)
    assert pick["value"] == round(16 * 45 / 50, 2) and pick["counted"]
    cheap = got[0]["runner_up"][0]
    assert cheap["item"] == "Cheap Helm" and cheap["kept_until"] == 22 and cheap["value"] == round(6 * 7 / 1, 2)
    assert got[0]["worn"]["Head"]["item"] == "Dear Helm"
    # Nothing in 20-29 beats the free helm, which is worn from 22.
    assert got[1]["gear"] == [] and got[1]["worn"]["Head"]["from_level"] == 22


def test_an_option_under_the_bag_bar_is_never_picked_and_held_counts_without_gold():
    # One level kept for 25g: 1 x 1 / 25 = 0.04 < 5.39, not counted (owner: "for 1 level, not good").
    b = {"levels": [1, 9], "base": {"Hands": {"score": 3, "item": "Quest Gloves", "at": 4}},
         "cands": {"Hands": [opt("One-level Gloves", 4, 249_500, 9, slot="Hands")],
                   "Legs": [opt("Bank Legs", 7, 0, 5, how="held", by="Main", slot="Legs")]}}
    later = {"levels": [10, 19], "base": {"Hands": {"score": 9, "item": "Next Gloves", "at": 10}}, "cands": {}}
    got = twink.gear_picks([b, later], BAR)[0]
    assert [r["item"] for r in got["gear"]] == ["Bank Legs"]
    held = got["gear"][0]
    assert held["value"] is None and held["counted"] and held["price"] == "held: no gold"
    gloves = got["runner_up"][0]
    assert gloves["value"] == round(1 * 1 / 24.95, 2) and not gloves["counted"]
    assert twink.counted(None, 0, 0, BAR) is False  # held but outlevelled at once: no use


def _enchanter(rank: int = 300) -> craftdata.Who:
    spells = {int(sp) for sp in craftdata.reference().get("enchants") or {}}
    prices = {i: {"price_copper": 100, "seen_day": "2026-12-25"} for i in
              {i for sp in spells for i, _n in (craftdata.recipe(sp) or {}).get("r") or []}}
    return craftdata.Who(ranks={333: rank}, known={333: spells}, prices=prices, side="Alliance")


W = {"str": 1.0, "sta": 0.5, "dps": 1.2, "_spec": "WARRIOR/arms", "_level": 19}


def test_two_hand_enchants_go_on_two_handers_only():
    who = _enchanter()
    two = twink.enchant_options("Main hand", prealt.INV_TWO_HAND, W, who)
    one = twink.enchant_options("Main hand", 13, W, who)
    names = {r["enchant"] for r in two}
    assert any("2H Weapon" in n for n in names)
    assert not any("2H Weapon" in r["enchant"] for r in one)
    # A dual-wielder's off-hand weapon takes none (Enchanting's off hand is a shield or a held item).
    assert twink.enchant_options("Off hand", 13, W, who) == []
    # Every row's gain is its stats scored with the weights; the gold is its reagents at the house (the
    # professions tool's costing).
    for r in two:
        stats = (craftdata.reference()["enchant_stats"][str(craftdata.reference()["enchants"][str(r["spell_id"])]["e"])]
                 ["stats"])
        assert r["gain"] == round(twink.craftbuffs.score(stats, W), 2) and r["gain"] > 0
        assert r["reagents_copper"] == twink.craftbuffs._mats(craftdata.recipe(r["spell_id"]), who, where=False)[1]


def test_weapon_damage_enchants_count_at_the_picked_weapons_speed():
    """Enchant 2H Weapon - Superior Impact (+9 weapon damage) on Arcanite Reaper (3.8 s two-hander): 9 / 3.8 DPS
    at the main hand's DPS weight, not the two-weapon 2.4 s rule (9 x 1.8 / 2.4 = 6.75 with W, 2.4x more)."""
    from wowstats.gear import refdata as gearrefdata

    who = _enchanter()
    reaper = gearrefdata.reference().item(12784)
    assert reaper["speed"] == 3800 and reaper["inv"] == prealt.INV_TWO_HAND
    rows = {r["enchant"]: r for r in twink.enchant_options("Main hand", prealt.INV_TWO_HAND, W, who, weapon=reaper)}
    assert rows["Enchant 2H Weapon - Superior Impact"]["gain"] == round(9 * 1.2 / 3.8, 2)
    # enchant_picks looks the worn piece's weapon up by its item id, a free piece's too.
    gear = [{"levels": [10, 19], "worn": {"Main hand": {"item": "Arcanite Reaper", "item_id": 12784,
                                                        "inv": prealt.INV_TWO_HAND, "from_level": 10,
                                                        "kept_until": 20}}}]
    got = twink.enchant_picks(gear, "WARRIOR", "arms", who, None, weights=lambda lv: W)[0]
    for r in got["enchants"] + got["runner_up"]:
        assert r["gain"] == rows[r["enchant"]]["gain"]


def test_a_free_base_piece_carries_its_item_id_to_the_enchant():
    b = [{"levels": [1, 9], "cands": {}, "base": {"Main hand": {"score": 10, "item": "Arcanite Reaper",
                                                               "item_id": 12784, "at": 1,
                                                               "inv": prealt.INV_TWO_HAND}}}]
    assert twink.gear_picks(b, BAR)[0]["worn"]["Main hand"]["item_id"] == 12784
    free = {"Main hand": ("x", 10, "Arcanite Reaper", False, prealt.TWO_HAND, 1, 12784)}
    assert prealt.twink_base("Main hand", free, {}, "2h")["item_id"] == 12784


def test_the_enchant_pick_follows_its_piece_and_the_bar():
    who = _enchanter()
    wrist = twink.enchant_options("Wrist", 9, W, who)
    best = max(wrist, key=lambda r: r["gain"])
    # A bracer worn 10-19, then the same bracer 20-29: enchanted once, in the bracket it starts.
    gear = [{"levels": [10, 19], "worn": {"Wrist": {"item": "Bracers", "inv": 9, "from_level": 12,
                                                    "kept_until": 30}}},
            {"levels": [20, 29], "worn": {"Wrist": {"item": "Bracers", "inv": 9, "from_level": 12,
                                                    "kept_until": 30}}}]
    got = twink.enchant_picks(gear, "WARRIOR", "arms", who, BAR, weights=lambda lv: W)
    pick = got[0]["enchants"][0]
    assert pick["enchant"] == best["enchant"] and pick["levels_kept"] == 18
    assert pick["value"] == round(pick["gain"] * 18 / (pick["copper"] / 10000), 2) and pick["counted"]
    assert got[1]["enchants"] == []
    # Kept one level, an enchant costing more than gain / 5.39 gold isn't counted: the cheapest that is wins.
    short = [{"levels": [1, 9], "worn": {"Wrist": {"item": "Bracers", "inv": 9, "from_level": 9,
                                                   "kept_until": 10}}}]
    one = twink.enchant_picks(short, "WARRIOR", "arms", who, BAR, weights=lambda lv: W)[0]["enchants"]
    ok = [r for r in wrist if r["gain"] * 1 / (r["reagents_copper"] / 10000) >= BAR]
    assert [r["enchant"] for r in one] == ([max(ok, key=lambda r: (r["gain"], -r["reagents_copper"]))["enchant"]]
                                          if ok else [])


def test_a_recipe_is_paid_once():
    who = _enchanter()
    who.known = {333: set()}  # nothing known: each recipe has a price to learn
    gear = [{"levels": [10, 19], "worn": {"Wrist": {"item": "A", "inv": 9, "from_level": 10, "kept_until": 20}}},
            {"levels": [20, 29], "worn": {"Wrist": {"item": "B", "inv": 9, "from_level": 20, "kept_until": 30}}}]
    got = twink.enchant_picks(gear, "WARRIOR", "arms", who, None, weights=lambda lv: W)
    first, second = got[0]["enchants"][0], got[1]["enchants"][0]
    assert first["enchant"] == second["enchant"]
    assert "learn" in first and "learn" not in second and second["copper"] == second["reagents_copper"]


def test_the_xp_lock_says_the_kbs_rule_in_one_line(monkeypatch):
    rule = {"attribute": "available", "new": "false", "effect": "No option to disable experience gain (XP lock) "
            "has been announced for Forever", "source_type": "commercial", "date": "2026-11-18"}
    monkeypatch.setattr(twink.kbapi, "by_subject", lambda subjects, *a, **k: {"rows": [rule]})
    got = twink.xp_lock()
    assert got["available"] is False and got["say"].startswith("No XP lock:") and "2026-11-18" in got["say"]
    monkeypatch.setattr(twink.kbapi, "by_subject", lambda subjects, *a, **k: {"rows": []})
    assert twink.xp_lock()["available"] is None
