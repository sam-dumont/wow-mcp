"""A profession at its cap still answers what to learn and what sells, and an
Enchanter's own slots get the best enchant by the gear weights.

The export rows are the Forever client's own (wago.tools wowf 1.60.1.71427,
SpellEffect, SpellItemEnchantment, SpellEquippedItems), trimmed to the
columns read: Runn Tum Tuber Surprise's Nutritious Food passes 15 to Well
Fed's Intellect aura, Enchant Bracer - Greater Intellect's enchant 1883
casts 13825 (+7 Intellect) on a bracer."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from tools.craft_reference import export as craft  # noqa: E402
from wowstats import craftbuffs, craftdata  # noqa: E402


def effect(spell, effect_kind, aura, misc, points, trigger="0"):
    return {"SpellID": str(spell), "Effect": str(effect_kind), "EffectAura": str(aura),
            "EffectMiscValue_0": str(misc), "EffectBasePointsF": str(points), "EffectTriggerSpell": str(trigger),
            "DifficultyID": "0"}


# Runn Tum Tuber Surprise (item 18254): use spell 1248396, its rows 1251302, 1251303; Well Fed 1248421 (1251340).
FOOD = {"1248396": [effect(1248396, 64, 0, 0, 0, 1129), effect(1248396, 6, 227, 0, 15, 1248421)],
        "1248421": [effect(1248421, 6, 29, 3, 1)]}


def test_forever_food_takes_the_amount_from_its_own_aura_and_the_stat_from_well_fed():
    got = craft.food_buff(["1248396"], FOOD, {"1248421": "Well Fed"})
    assert got == {"spell": 1248421, "name": "Well Fed", "stats": {"int": 15.0}}


def test_classic_food_takes_both_from_the_triggered_spell():
    rows = {"1": [effect(1, 6, 23, 0, 0, 2)], "2": [effect(2, 6, 29, 2, 12), effect(2, 6, 29, 4, 12)]}
    assert craft.food_buff(["1"], rows, {"2": "Well Fed"})["stats"] == {"sta": 12.0, "spi": 12.0}


def test_an_enchant_reads_its_equip_spell_and_its_slot_rule():
    rows = {"13825": [effect(13825, 6, 29, 3, 7)]}
    ench = {"ID": "1883", "Name_lang": "Intellect +7", "Effect_0": "3", "EffectArg_0": "13825",
            "EffectPointsMin_0": "0", "Effect_1": "0", "Effect_2": "0"}
    assert craft.enchant_stats(ench, rows) == {"int": 7.0}
    # SpellEquippedItems 180251: armour (4), InventoryType mask 512 (bit 9: wrist).
    assert craft.enchant_slots({"EquippedItemClass": "4", "EquippedItemInvTypes": "512",
                                "EquippedItemSubclass": "30"}) == [9]
    assert craft.aura_stats(13, 126, 30) == {"sp": 30}
    assert craft.aura_stats(13, 32, 20) == {"spShadow": 20}
    assert craft.aura_stats(29, -1, 3) == {k: 3 for k in ("str", "agi", "sta", "int", "spi")}


def test_the_bundled_tables_carry_food_buffs_and_enchants():
    ref = craftdata.reference()
    assert ref["buffs"]["18254"]["stats"] == {"int": 15.0}
    assert ref["enchants"]["20008"]["slots"] == [9]
    assert ref["enchant_stats"][str(ref["enchants"]["20008"]["e"])]["stats"] == {"int": 7.0}
    # Formula: Enchant Bracer - Greater Intellect (16214) teaches it.
    assert ref["patterns"]["16214"][0] == 20008


def test_a_pattern_is_named_as_the_client_names_it():
    """Formula 16221 teaches Enchant Chest - Major Stamina (ItemXItemEffect): the client's ItemSparse calls it
    "Formula: Enchant Chest - Major Stamina", forever-db keeps Classic's "... Major Health". Every Enchanting
    formula the client names takes the client's name."""
    ref = craftdata.reference()
    assert ref["patterns"]["16221"][0] == 20026 and craftdata.recipe(20026)["name"] == "Enchant Chest - Major Stamina"
    assert craftdata.name(16221) == "Formula: Enchant Chest - Major Stamina"
    assert craftdata.name(16242) == "Formula: Enchant Chest - Major Intellect"
    for item, (spell, _skill) in ref["patterns"].items():
        if (craftdata.recipe(spell) or {}).get("p") == 333 and item in ref["pattern_names"]:
            assert craftdata.name(item) == ref["pattern_names"][item]


def test_an_enchanters_own_main_hand_scores_weapon_damage_at_its_speed():
    who = craftdata.Who(ranks={333: 300}, caps={333: 300}, known={333: {20030}}, side="Alliance",
                        held={"bags": {}, "bank": {}})
    sheet = {"items": [{"slot": 16, "item_id": 12784, "name": "Arcanite Reaper", "enchant_id": 0}]}
    reaper = {"inv": 17, "class": 2, "subclass": 1, "speed": 3800}
    out = craftbuffs.own_enchants(sheet, {16: reaper}, {"dps": 10.0}, who)
    best = {c["enchant"]: c for c in out["slots"][0]["better"]}
    assert best["Enchant 2H Weapon - Superior Impact"]["gain"] == round(9 * 10 / 3.8, 2)


def cook(known: set, prices: dict | None = None) -> craftdata.Who:
    return craftdata.Who(ranks={185: 300}, caps={185: 300}, known={185: known}, side="Alliance",
                         held={"bags": {}, "bank": {}}, prices=prices)


def test_at_the_cap_the_food_to_learn_comes_with_its_buff_and_reagents():
    out = craftbuffs.to_learn(185, cook(set()), {"int": 1.0}, 100)
    by = {r["recipe"]: r for r in out["recipes"]}
    runn = by["Runn Tum Tuber Surprise"]
    assert runn["buff"]["line"] == "+15 Intellect" and runn["buff_score"] == 15.0
    assert runn["learn"]["kind"] and runn["needs_skill"]
    assert {m["item"] for m in runn["reagents"]} and all("held" in m for m in runn["reagents"])
    # Intellect first with an Intellect weight: no other buff outranks a bigger Intellect one.
    scores = [r.get("buff_score") or 0 for r in out["recipes"]]
    assert scores == sorted(scores, reverse=True)
    known = cook({int(runn["spell_id"])})
    assert "Runn Tum Tuber Surprise" not in {r["recipe"] for r in craftbuffs.to_learn(185, known, None, 100)["recipes"]}
    assert "why" in craftbuffs.to_learn(185, craftdata.Who(ranks={185: 300}), None, 5)


def test_an_enchanters_own_wrist_gets_the_best_enchant_by_its_weights():
    who = craftdata.Who(ranks={333: 250}, caps={333: 300}, known={333: {13822}}, side="Alliance",
                        held={"bags": {}, "bank": {}})
    sheet = {"items": [{"slot": 9, "item_id": 14140, "name": "Some Bracers", "enchant_id": 0}]}
    out = craftbuffs.own_enchants(sheet, {9: {"inv": 9}}, {"int": 1.0, "_spec": "PRIEST/shadow", "_level": 58},
                                  who)
    (wrist,) = out["slots"]
    best = {c["enchant"]: c for c in wrist["better"]}
    assert best["Enchant Bracer - Greater Intellect"]["gain"] == 7.0
    assert best["Enchant Bracer - Intellect"]["known"] is True and best["Enchant Bracer - Intellect"]["you_can_make"]
    gi = best["Enchant Bracer - Greater Intellect"]
    assert gi["known"] is False and gi["learn"]
    # Already enchanted with +5 Intellect (enchant 905): +7 gains 2.
    sheet["items"][0]["enchant_id"] = 905
    again = craftbuffs.own_enchants(sheet, {9: {"inv": 9}}, {"int": 1.0}, who)["slots"][0]
    assert {c["enchant"]: c["gain"] for c in again["better"]}["Enchant Bracer - Greater Intellect"] == 2.0
    assert again["current"]["line"] == "+5 Intellect"
    low = craftdata.Who(ranks={333: 1}, known={333: set()}, held={"bags": {}, "bank": {}})
    row = {c["enchant"]: c for c in craftbuffs.own_enchants(sheet, {9: {"inv": 9}}, {"int": 1.0}, low)["slots"][0]
           ["better"]}["Enchant Bracer - Greater Intellect"]
    assert row["you_can_make"] is False and row["buy_from"].startswith("another enchanter")
