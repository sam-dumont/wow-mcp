"""Spell power the item table leaves out (tools/game_items/export.py,
2026-12-01): a caster weapon's, which Forever adds from the item's flags,
and an equip spell's (item -> ItemEffect -> SpellEffect aura). Each real
item below was checked against its Wowhead Forever tooltip and the Forever
Leveling BiS addon's item list that day."""

from __future__ import annotations

import importlib.util
import struct
from pathlib import Path

import pytest

from wow_forever_coach import itemdata
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import weights as gearweights

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("game_items_export", ROOT / "tools" / "game_items" / "export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)


@pytest.fixture(scope="module")
def items() -> dict:
    return itemdata.game_items()["items"]


@pytest.mark.parametrize("iid, sp, heal", [
    ("873", 60, 60),      # Staff of Jordan: caster two-hander
    ("274998", 52, 52),   # Shadowlight Athame: caster main hand
    ("273040", 36, 36),   # Spine of the Devourer
    ("7721", 31, 94),     # Hand of Righteousness: healing weapon, "healing 94 and damage 31"
    ("15443", 11, 33),    # Kris of Orgrimmar: "healing 33 and damage 11"
    ("2042", 16, 48),     # Staff of Westfall: "healing 48 and damage 16"
    ("270276", 8, 8),     # Cleansed Vilebranch Icon: equip spell; "tripled in Forest" is a second spell, not counted
    ("12930", 15, 15),    # Briarwood Reed: equip spell, "doubled in Marsh" left out likewise
    ("279863", 4, 11),    # Black Horn Necklace: equip spell, healing 11 and damage 4
])
def test_spell_power_on_real_items(items, iid, sp, heal):
    st = items[iid]["stats"]
    assert (st.get("sp"), st.get("heal")) == (sp, heal), items[iid]["name"]
    assert items[iid]["spell_power"] == {"sp": sp, "heal": heal}


def test_one_school_and_healing_only_from_equip_spells(items):
    """Single-school damage and healing-only equip spells (the Classic Era
    rows, where every spell line is an equip spell)."""
    assert items["18545"]["stats"]["spArcane"] == 36  # Leggings of Arcane Supremacy
    boots = items["16811"]["stats"]  # Boots of Prophecy: "+18 healing"
    assert boots["heal"] == 18 and "sp" not in boots and "dmgheal" not in boots


def test_shadow_priest_scores_match_the_addon(items):
    """The diagnosis' examples, ForeverDB Leveling Shadow weights: the
    Forever Leveling BiS addon shows 79.8 and 60.7, we showed 19.8 and 8.7."""
    ref = gearrefdata.reference()
    w = ref.spec_weights("PRIEST", "shadow")["lvl"]  # profile used for these recorded in-game scores
    assert gearweights.score_with(ref.item(873), w) == pytest.approx(79.8, abs=0.05)
    assert gearweights.score_with(ref.item(274998), w) == pytest.approx(60.7, abs=0.05)
    assert gearweights.score_with(ref.item(270276), w) == pytest.approx(11.5, abs=0.05)


def _client(effects: dict[str, list[tuple[int, int, float]]], item_spells: list[tuple[int, str]]):
    """A Client with just the equip tables: (slot, spell id) per effect."""
    t = {name: [] for name in ex.FILE_TABLES}
    t["ItemEffect"] = [{"ID": str(n), "LegacySlotIndex": str(slot), "TriggerType": "1", "SpellID": sid}
                       for n, (slot, sid) in enumerate(item_spells)]
    t["ItemXItemEffect"] = [{"ID": str(n), "ItemEffectID": str(n), "ItemID": "1"} for n in range(len(item_spells))]
    t["SpellEffect"] = [{"SpellID": sid, "Effect": "6", "EffectAura": str(a), "EffectMiscValue_0": str(m),
                         "EffectBasePointsF": str(v)} for sid, rows in effects.items() for a, m, v in rows]
    t["RandPropPoints"] = [{"ID": "40", "EpicF_0": "30", "SuperiorF_0": "9", "GoodF_0": "16"}]
    return ex.Client(t)


@pytest.mark.parametrize("auras, want", [
    ([(13, 126, 20), (135, 126, 20)], {"sp": 20, "heal": 20}),   # all schools, damage and healing
    ([(135, 126, 33)], {"heal": 33}),                              # healing only
    ([(13, 32, 12)], {"spShadow": 12}),                            # shadow
    ([(13, 4, 7)], {"spFire": 7}),
    ([(13, 16, 7)], {"spFrost": 7}),
    ([(13, 64, 7)], {"spArcane": 7}),
    ([(13, 8, 7)], {"spNature": 7}),
    ([(13, 2, 7)], {"spHoly": 7}),
    ([(13, 127, 5)], {"sp": 5}),                                   # all schools with physical
])
def test_each_class_of_equip_spell(auras, want):
    assert _client({"100": auras}, [(0, "100")]).equip_lines("1") == want


def test_second_spell_of_the_same_kind_is_not_added():
    """Forever's area bonus ("tripled in Forest and Grassland areas") is a
    second equip spell: the first one counts, like attack power."""
    cl = _client({"1": [(13, 126, 8), (135, 126, 8)], "2": [(13, 126, 16), (135, 126, 16)]},
                 [(1, "2"), (0, "1")])
    assert cl.equip_lines("1") == {"sp": 8, "heal": 8}


def test_a_line_with_no_key_is_left_out_and_counted():
    cl = _client({"1": [(13, 32 | 4, 9)]}, [(0, "1")])
    assert cl.equip_lines("1") == {}
    assert cl.not_scored == {"damage done, school mask 36": 1}


@pytest.mark.parametrize("flags, quality, want", [
    (0x300, 4, {"sp": 60, "heal": 60}),   # spell power: twice the budget (30)
    (0x500, 3, {"sp": 11, "heal": 33}),   # healing: 1.25 x 9 and 3.76 x 9, down (Kris of Orgrimmar: 33 and 11)
    (0x100, 4, {}),
])
def test_caster_weapon_rule(flags, quality, want):
    cl = _client({}, [])
    assert cl.caster_power({"Flags_4": str(flags), "ItemLevel": "40", "OverallQualityID": str(quality)}) == want


def test_hotfix_cache_equip_rows(tmp_path):
    """An item's equip spell and the spell's effect can arrive by hotfix."""
    def rec(table: int, rid: int, payload: bytes, status: int = 1, push: int = 5) -> bytes:
        return b"XFTH" + struct.pack("<iiIIIiB", 0, push, 0, table, rid, len(payload), status) + b"\0" * 3 + payload

    spell_effect = struct.pack("<hhiIfiiffiiifffifffffffii2i2I4i2hi", 13, 0, 0, 6, *[0] * 18, 25.0, 0, 0,
                               126, 0, 0, 0, 0, 0, 0, 0, 0, 0, 777)
    body = (rec(0x00CB674F, 1, struct.pack("<ii", 9, 873))
            + rec(0x4002A5B1, 9, struct.pack("<BBhiiHiHi", 0, 1, 0, -1, -1, 0, 777, 0, 0))
            + rec(0xF04238A5, 3, spell_effect)
            + rec(0xF04238A5, 4, b"", status=2))
    path = tmp_path / "DBCache.bin"
    path.write_bytes(b"XFTH" + struct.pack("<II", 9, 71139) + b"\0" * 32 + body)
    hot = ex.hotfix_effects(path)
    assert hot["ItemXItemEffect"]["1"]["ItemID"] == "873"
    assert hot["ItemEffect"]["9"]["SpellID"] == "777"
    assert hot["SpellEffect"]["3"]["EffectAura"] == "13" and float(hot["SpellEffect"]["3"]["EffectBasePointsF"]) == 25
    assert hot["SpellEffect"]["4"] is None
    merged = ex.with_hotfixes([{"ID": "4", "SpellID": "1"}, {"ID": "5", "SpellID": "2"}], hot["SpellEffect"])
    assert sorted(r["ID"] for r in merged) == ["3", "5"]


def test_a_condition_only_the_hotfix_cache_adds_is_known(tmp_path):
    """The conditional-effect rule reads the hotfix cache's casting
    requirements too: an equip spell whose area limit arrives by hotfix
    (Wisdom of Ursol's kind: mana per 5 "in Forest and Grassland areas")
    goes to the item's conditional lines, with its condition."""
    def rec(table: int, rid: int, payload: bytes) -> bytes:
        return b"XFTH" + struct.pack("<iiIIIiB", 0, 5, 0, table, rid, len(payload), 1) + b"\0" * 3 + payload

    body = rec(0x61025756, 50, struct.pack("<iiHiHBH", 777, 0, 0, 0, 9161, 0, 0))
    path = tmp_path / "DBCache.bin"
    path.write_bytes(b"XFTH" + struct.pack("<II", 9, 71139) + b"\0" * 32 + body)
    hot = ex.hotfix_effects(path)
    assert hot["SpellCastingRequirements"]["50"]["RequiredAreasID"] == "9161"
    plain = _client({"777": [(85, 0, 4)]}, [(0, "777")])
    assert plain.equip_lines("1") == {"mp5": 4}  # the file alone: no condition known
    t = {name: [] for name in ex.FILE_TABLES}
    t["ItemEffect"] = [{"ID": "0", "LegacySlotIndex": "0", "TriggerType": "1", "SpellID": "777"}]
    t["ItemXItemEffect"] = [{"ID": "0", "ItemEffectID": "0", "ItemID": "1"}]
    t["SpellEffect"] = [{"ID": "1", "SpellID": "777", "Effect": "6", "EffectAura": "85", "EffectMiscValue_0": "0",
                         "EffectBasePointsF": "4"}]
    t["RandPropPoints"] = []
    for name, rows in hot.items():
        t[name] = ex.with_hotfixes(t[name], rows)
    cl = ex.Client(t)
    assert cl.equip_lines("1") == {}
    assert cl.conditional["1"] == [("in some areas", {"mp5": 4})]  # no Spell text: the plain words


# ---------------------------------------------------------------- a caster weapon's damage, other equip lines

@pytest.mark.parametrize("iid, dmg, speed", [
    ("873", [88, 133], 3700),      # Staff of Jordan, two-hand caster (Flags_4 0x100): 0.7436 of the table's
    ("274998", [25, 48], 1800),    # Shadowlight Athame, one-hand caster: 2/3
    ("17705", [66, 124], 2700),    # Thrash Blade, a melee one-hander: the table's, untouched
    ("12784", [153, 256], 3800),   # Arcanite Reaper, a melee two-hander
    ("2099", [66, 124], 2900),     # Dwarven Hand Cannon, ranged
    ("9381", [42, 79], 1700),      # Earthen Rod, a wand
])
def test_weapon_damage_as_the_game_shows_it(items, iid, dmg, speed):
    """Wowhead Forever's tooltips, 2026-12-01 (and the addon's list)."""
    assert (items[iid]["dmg"], items[iid]["speed"]) == (dmg, speed), items[iid]["name"]


def test_caster_damage_rule():
    from wow_forever_coach import itemfacts

    assert itemfacts.caster_damage(0x100, 17) == itemfacts.CASTER_DAMAGE_TWO_HAND
    assert itemfacts.caster_damage(0x100 | 0x200, 21) == pytest.approx(2 / 3)
    assert itemfacts.caster_damage(0x200, 21) == itemfacts.caster_damage(0x100, 26) == 1.0


@pytest.mark.parametrize("iid, key, value", [
    ("271905", "mp5", 3),        # Enriched Seal: "Restores 3 mana per 5 sec." (its +6 in forests is conditional)
    ("21566", "spellPen", 2),    # Rune of Perfection: magical resistances lowered by 2
])
def test_other_equip_lines(items, iid, key, value):
    assert items[iid]["stats"][key] == value


@pytest.mark.parametrize("iid, key, value, scored, when", [
    ("279892", "mp5", 4, 2, "in Forest and Grassland areas"),  # Wisdom of Ursol: half
    ("18472", "mp5", 9, 9, "in Haunted areas"),                # Royal Seal of Eldre'Thalas: in full
    ("13209", "ap", 78, 0, "against Undead"),                  # Seal of the Dawn: nothing
])
def test_a_conditional_equip_effect_counts_as_the_addon_counts_it(items, iid, key, value, scored, when):
    """An effect that applies only under a condition the spell's own data
    states (SpellCastingRequirements' areas, an aura against one creature
    type) counts as the Forever Leveling BiS addon counts it (owner,
    2026-12-02; tools/game_items/export.py condition_share), and the item
    keeps the game's number and the condition for the page."""
    assert (items[iid]["stats"].get(key) or 0) == scored, items[iid]["name"]
    assert items[iid]["conditional"] == [{"stats": {key: value}, "scored": {key: scored} if scored else {},
                                          "when": when}]
    assert items["18537"]["stats"]["ap"] == 30  # Counterattack Lodestone: its plain attack power, not the extra
    assert items["271905"]["stats"]["mp5"] == 3 and "conditional" not in items["271905"]  # Enriched Seal's extra
    left = itemdata.game_items()["source"]["equip_not_scored"]["effects"]
    assert left["on top of an always-on line of the same kind"] >= 1
    assert "only in some areas" not in left  # counted by what it is now, never as a scored stat


def test_a_conditional_spell_on_a_made_up_item():
    """add_conditional: in full where the item has no line of that kind, counted where it has one."""
    import collections

    left: collections.Counter = collections.Counter()
    stats = {"mp5": 3, "sta": 7}
    got = ex.add_conditional(stats, [("in Marsh areas", {"mp5": 6, "ap": 20}), ("in some areas", {}),
                                     ("in Forest areas", {"heal": 9}), ("against Beasts", {"rap": 40})], left)
    assert stats == {"mp5": 3, "sta": 7, "ap": 20, "heal": 4.5}
    assert got == [{"stats": {"ap": 20}, "scored": {"ap": 20}, "when": "in Marsh areas"},
                   {"stats": {"heal": 9}, "scored": {"heal": 4.5}, "when": "in Forest areas"},
                   {"stats": {"rap": 40}, "scored": {}, "when": "against Beasts"}]
    assert left == {ex.ON_TOP: 1, "only in some areas, not a scored stat": 1, ex.HALF_SCORED: 1,
                    ex.NOT_SCORED_VERSUS: 1}
    assert ex.creature_types(32) == "Undead" and ex.creature_types(4 | 32) == "Demons and Undead"
    assert ex.area_words([{"ID": "5", "Description_lang": "Restores $s1 Mana per 5 sec in Forest and Grassland "
                                                         "areas."}]) == {"5": "in Forest and Grassland areas"}


@pytest.mark.parametrize("iid, value", [
    ("14551", 1),    # Edgemaster's Handguards: "+1 Weapon Damage" (item stat 83)
    ("13255", 1),    # Trueaim Gauntlets
    ("274614", 2),   # Knucklebone Ring
    ("280012", 2),   # Talon of Tor'Rel
])
def test_weapon_damage_is_an_item_stat(items, iid, value):
    assert items[iid]["stats"]["wpndmg"] == value, items[iid]["name"]
