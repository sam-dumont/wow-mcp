"""The gear score counts what the Forever Leveling BiS addon counts
(owner, 2026-12-02: "we need to have the same data so we score that too"):
"+X Weapon Damage", conditional equip effects with their condition said,
and the comparison with the addon itself, item by item and spec by spec
(tools/gear_addon_check.py), where the addon is installed."""

from __future__ import annotations

import pytest

from wowstats import itemcard, itemdata
from wowstats.gear import refdata as gearrefdata
from wowstats.gear import rows as gearrows
from wowstats.gear import weights as gearweights


def test_weapon_damage_is_worth_the_dps_weight_over_a_usual_speed():
    """The addon's rule (Weights.lua WeaponDamageWeight) on the weights we
    export to it (wowstats.gearexport: the off hand's DPS weight at half):
    each hand's DPS weight / 2.4 s, the ranged one / 2.8 s; a wand's never
    (magic damage)."""
    assert gearweights.weapon_damage_weight({"dps": 12.0}) == pytest.approx((12 + 6) / 2.4)
    assert gearweights.weapon_damage_weight({"rdps": 14.0, "dps": 0}) == pytest.approx(5.0)
    assert gearweights.weapon_damage_weight({"wand": 1.5}) == 0
    ring = {"inv": 11, "class": 4, "subclass": 0, "stats": {"wpndmg": 2, "sta": 7}}
    assert gearweights.score_with(ring, {"dps": 12.0, "sta": 0.5}) == pytest.approx(2 * 7.5 + 7 * 0.5)


def test_weapon_damage_on_a_known_weapon_is_its_own_hand_over_its_speed():
    """An enchant on a weapon: +1 damage per hit is 1/speed DPS on that weapon alone, at the DPS weight its hand
    gets in score_with. The addon's rule above assumes two weapons at 2.4 s: on a 3.6 s two-hander it counts
    (12 + 6) / 2.4 = 7.5 where the hits add 12 / 3.6 = 3.33."""
    w = {"dps": 12.0, "rdps": 0}
    two = {"inv": 17, "class": 2, "subclass": 1, "speed": 3600}
    assert gearweights.weapon_damage_weight(w, two) == pytest.approx(12 / 3.6)
    one = {"inv": 13, "class": 2, "subclass": 7, "speed": 2600}
    assert gearweights.weapon_damage_weight(w, one) == pytest.approx(12 / 2.6)
    assert gearweights.weapon_damage_weight({"dps": 12.0, "ohdps": 5.0}, one, as_offhand=True) == pytest.approx(5 / 2.6)
    assert gearweights.weapon_damage_weight({"rdps": 14.0}, {"inv": 15, "class": 2, "subclass": 2, "speed": 2800}) \
        == pytest.approx(5.0)
    assert gearweights.weapon_damage_weight({"dps": 12.0, "wand": 2.0},
                                            {"inv": 26, "class": 2, "subclass": 19, "speed": 1500}) == 0
    enchant = {"inv": 0, "stats": {"wpndmg": 9}}
    assert gearweights.score_with(enchant, w, standalone=False, weapon=two) == pytest.approx(9 * 12 / 3.6)
    assert gearweights.score_with(enchant, w, standalone=False) == pytest.approx(9 * 7.5)  # unknown weapon


def test_edgemasters_handguards_score_their_weapon_damage():
    ref = gearrefdata.reference()
    w, _ = gearweights.weights_for(ref, "WARRIOR", "fury", "lvl", None)
    item = ref.item(14551)
    assert item["stats"]["wpndmg"] == 1
    without = {**item, "stats": {k: v for k, v in item["stats"].items() if k != "wpndmg"}}
    assert gearweights.score_with(item, w) - gearweights.score_with(without, w) == pytest.approx((w["dps"] + w["ohdps"]) / 2.4)


def test_the_card_says_when_a_line_works():
    """Where the item is shown in detail, a conditional line says its condition."""
    # The game's number, whatever part the score counts.
    _, green = itemcard.stat_lines({}, [{"stats": {"ap": 78}, "scored": {}, "when": "against Undead"}])
    assert green == ["Equip: +78 Attack Power. Only against Undead."]
    _, green = itemcard.stat_lines({"mp5": 2, "wpndmg": 1},
                                   [{"stats": {"mp5": 4}, "scored": {"mp5": 2}, "when": "in Forest and Grassland areas"}])
    assert green == ["Equip: Restores 4 mana per 5 sec. Only in Forest and Grassland areas.",
                     "Equip: +1 Weapon Damage."]


def test_the_gear_answer_names_the_condition():
    ref = gearrefdata.reference()
    out = gearrows._item_out(ref, 13209, ref.item(13209))
    assert "ap" not in out["stats"]  # not scored, as the addon
    assert out["conditional"] == [{"stats": {"ap": 78}, "scored": {}, "when": "against Undead"}]
    assert "conditional" not in gearrows._item_out(ref, 14551, ref.item(14551))


# ---------------------------------------------------------------- against the installed addon (local only)

# What still differs from Forever Leveling BiS v1.9.0, each with its cause (tools/gear_addon_check.py).
EXPLAINED = {
    # Scored as the addon scores them (tools/game_items/export.py condition_share).
    "conditional effects": set(),
    # The game splits these weapons' damage into an elemental hit, or the addon shows a minimum of 2.
    "weapon DPS": {7682, 13952, 17780, 285275, 285276, 285277, 285278},
    # Darkwater Talwar: the addon's hand fix (+6 attack power) is its value of a chance-on-hit spell, a proc;
    # Pimgib's Collar: its mana per 5 is the Imp's; the rest: the addon keeps a percent rounded to one decimal
    # (9 dodge rating is 0.75%, the addon's 0.8%).
    "stats": {11121, 18354, 18411, 271768, 277236, 280085, 287031},
    "+X weapon damage": set(),
    "shield block": set(),
    "speed and dagger": set(),
}


def test_every_item_scores_as_the_addon_scores_it():
    """Every item of the addon's list, every spec we have weights for, term
    by term. Procs and on-use effects are the addon's own numbers against
    ours (data/item-effects.json, simulated and priced here): they differ
    only on items one side or the other gives an effect value."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("gear_addon_check", root / "tools" / "gear_addon_check.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    if not (check.ADDON / "Data" / "Items.lua").is_file():
        pytest.skip("Forever Leveling BiS is not installed here")
    if check.addon_version(check.ADDON) != "v1.9.0":
        pytest.skip("another version of Forever Leveling BiS: run tools/gear_addon_check.py and read it")
    r = check.compare(check.ADDON)
    assert r["items"] > 8000 and r["specs"] == 27
    by_term: dict[str, set] = {}
    for row in r["rows"]:
        by_term.setdefault(row["term"], set()).add(row["item"])
    for term, items in EXPLAINED.items():
        assert by_term.get(term, set()) == items, term
    effects = check.lua_table(check.ADDON / "Data" / "ItemEffects.lua", "ns.ItemEffects")
    ours = {int(k) for k, v in gearrefdata.reference().data["items"].items() if v.get("effect")}
    assert by_term["procs and on-use"] <= set(effects) | ours


def test_a_shield_carries_its_own_block_value():
    """Classic Era's shieldblockregular game table by item level and quality
    (tools/game_items/export.py): Skullflame Shield, item level 59, epic,
    "40 Block" in its tooltip and in WoWSims Forever's database."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("game_items_export", root / "tools" / "game_items" / "export.py")
    ex = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ex)
    items = itemdata.game_items()
    assert items["items"]["1168"]["stats"]["blockValue"] == 40
    src = items["source"]["shield_block"]
    assert src["file"] == ex.SHIELD_BLOCK_FILE and src["build"] == ex.ERA_BUILD and src["shields"] > 400
    table = ex.shield_block_table(b"Level\tPoor\tStandard\tGood\tSuperior\tEpic\tLegendary\tArtifact\n"
                                  b"59\t26\t31\t33\t37\t40\t40\t40\n")
    got = {"1": {"class": 4, "subclass": 6, "ilvl": 59, "quality": 4, "stats": {"blockValue": 5}},
           "2": {"class": 4, "subclass": 0, "ilvl": 59, "quality": 4, "stats": {}}}
    assert ex.add_shield_block(got, table) == 1 and got["1"]["stats"]["blockValue"] == 45  # plus its "+5 Block"
    assert ex.problems({**items, "items": {**items["items"], "1168": {**items["items"]["1168"], "stats": {}}}})
