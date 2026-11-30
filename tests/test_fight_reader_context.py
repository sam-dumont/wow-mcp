"""What makes two fights comparable, read by the shipper (owner, 2026-11-30:
"keep per fight the important things: dps, buffs, debuffs, elite, grouped or
not, hp / mana of the mob, mana / hp of the player in and out of the fight,
the number of mobs"; then "warriors or rogues have different rules", "or
hunters with the pets", and the rogue's combo points).

The advanced block, as read on the owner's log (30 Nov 2026, build 1.60.1):
GUID, owner, health, max health, AP, SP, armor, two zeros, absorb, power
type, power, max power, the line's power cost, x, y, map, facing, level.
The lines below are real ones with every name, GUID and number made up.
The owner plays a priest: the rage, energy, combo point, druid and hunter pet
blocks here are constructed in that same shape, never seen on his own
character (other players' rogues on his log do write "3|4" and "35|4").
"""

from __future__ import annotations

import json

import pytest

from tests.test_fight_detail import HEAD, ME, OGRE, WOLF, ZERO, at, died, fights_of, run, write

PRIEST = "Player-9999-0BBBBBBB"
HUNTER_PET = 'Pet-0-1-2-3-3619-00000000AA,"Fixturecat",0x1111,0x0'


@pytest.fixture
def logs(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "WOW", tmp_path)
    monkeypatch.setattr(shipper, "LOG", tmp_path / "wow-stats.log")
    monkeypatch.setattr(shipper, "ARCHIVE", tmp_path / "archive")
    (tmp_path / "Logs").mkdir()
    return tmp_path / "Logs"


def blk(guid: str, hp: int, top: int, kind: str = "0", power: str = "0", most: str = "0", cost: str = "0",
        owner: str = ZERO, level: int = 30) -> str:
    return f"{guid},{owner},{hp},{top},132,0,1849,0,0,0,{kind},{power},{most},{cost},-8420.70,-4702.68,2548,4.38,{level}"


def g(unit: str) -> str:
    return unit.split(",")[0]


def cast(sec, src, dst, b, sid=8092, name="Mind Blast"):
    """A cast: the block is the caster's, its cost column what the cast spent."""
    return f'{at(sec)}SPELL_CAST_SUCCESS,{src},{dst},{sid},"{name}",0x20,{b}'


def hit(sec, src, dst, b, amount, overkill=-1, sid=8092, name="Mind Blast"):
    """A spell hit: the block is the dest's, written after the hit lands."""
    return (f'{at(sec)}SPELL_DAMAGE,{src},{dst},{sid},"{name}",0x20,{b},{amount},{amount},{overkill},'
            f"32,0,0,0,nil,nil,nil,ST")


def swing(sec, src, dst, b_src, b_dst, amount, overkill=-1):
    tail = f"{amount},{amount + 9},{overkill},1,0,0,0,nil,nil,nil"
    return [f"{at(sec)}SWING_DAMAGE,{src},{dst},{b_src},{tail}",
            f"{at(sec)}SWING_DAMAGE_LANDED,{src},{dst},{b_dst},{tail}"]


def one(shipper, logs, lines):
    write(logs / "WoWCombatLog.txt", HEAD + lines)
    f, = fights_of(run(shipper, {}))
    return f


def test_a_priest_at_the_pull_and_after_and_a_caster_creatures_mana(shipper, logs):
    """His cast 3 s before the first damage gives his state at the pull; the
    last line that describes him, his state after. The caster's first line:
    its health before his hit (the block is written after it) and its mana."""
    caster = 'Creature-0-1-2-3-261497-0000000001,"Fixture Firecaller",0xa48,0x0'
    f = one(shipper, logs, [
        cast(7, ME, caster, blk(PRIEST, 2300, 2443, "0", "2021", "2449", "300")),
        hit(10, ME, caster, blk(g(caster), 2273, 2473, "0", "3787", "3787", level=41), 200),
        cast(11, caster, ME, blk(g(caster), 2273, 2473, "0", "3700", "3787", "87", level=41), 19816, "Fixture Fireball"),
        hit(12, caster, ME, blk(PRIEST, 1853, 2443, "0", "1700", "2449"), 171, sid=19816, name="Fixture Fireball"),
        hit(14, ME, caster, blk(g(caster), 0, 2473, "0", "3700", "3787", level=41), 2273, overkill=0),
        died(14, caster),
        cast(15, ME, ME, blk(PRIEST, 2100, 2443, "0", "1400", "2449", "250"), 2054, "Fixture Heal")])
    assert (f["hp_start"], f["hp_start_max"], f["power_type"], f["power_start"], f["power_start_max"],
            f["start_s"]) == (2300, 2443, "mana", 2021, 2449, -3.0)
    assert (f["hp_end"], f["hp_end_max"], f["power_type_end"], f["power_end"], f["power_end_max"], f["end_s"]) == (
        2100, 2443, "mana", 1400, 2449, 5.0)
    assert (f["hp_low"], f["hp_low_max"]) == (1853, 2443)
    c, = f["creatures"]
    assert (c["hp_first"], c["hp_max"], c["power_type"], c["power_first"], c["power_max"]) == (
        2473, 2473, "mana", 3787, 3787)
    assert "pet_npc" not in f and "finishers" not in f and "power2_type" not in f


def test_a_creature_already_hurt_when_he_hits_it(shipper, logs):
    f = one(shipper, logs, [hit(10, ME, WOLF, blk(g(WOLF), 900, 1814, "1", level=38), 300),
                            hit(12, ME, WOLF, blk(g(WOLF), 0, 1814, "1", level=38), 900, overkill=0), died(12, WOLF)])
    c, = f["creatures"]
    assert (c["hp_first"], c["hp_max"], c["power_type"], c["power_first"], c["power_max"]) == (1200, 1814, "rage", 0, 0)


def test_a_warrior_carries_rage_never_mana(shipper, logs):
    warrior = 'Player-9999-0BBBBBBB,"Testchar-Demo-Homerealm-EU",0x511,0x0'
    f = one(shipper, logs, [
        *swing(10, warrior, WOLF, blk(PRIEST, 3000, 3046, "1", "0", "1000"), blk(g(WOLF), 1700, 1814, "1"), 114),
        *swing(11, WOLF, warrior, blk(g(WOLF), 1700, 1814, "1"), blk(PRIEST, 2950, 3046, "1", "113", "1000"), 50),
        hit(12, warrior, WOLF, blk(g(WOLF), 0, 1814, "1"), 1700, overkill=0, sid=11567, name="Fixture Strike"),
        died(12, WOLF)])
    assert (f["power_type"], f["power_start"], f["power_start_max"]) == ("rage", 0, 1000)
    assert (f["power_type_end"], f["power_end"]) == ("rage", 113)
    assert f["hp_start"] == 3000 and "finishers" not in f


def test_a_warriors_real_line_shapes_rage_at_the_pull_and_no_finishers(shipper, logs):
    """The shapes other players' warriors write on the owner's log: a health
    cost ("-2", the health as the power: Bloodrage) says nothing of the
    rage, and Overpower costs rage and one combo point ("1|4", "50|1"): no
    finisher, no combo points on a warrior. Rage is in tenths (1000 max)."""
    f = one(shipper, logs, [
        cast(5, ME, WOLF, blk(PRIEST, 1700, 1769, "1", "120", "1000", "100"), 6673, "Fixture Shout"),
        cast(8, ME, WOLF, blk(PRIEST, 1638, 1769, "-2", "1638", "1769", "130"), 2687, "Fixture Health Cost"),
        *swing(10, ME, WOLF, blk(PRIEST, 1638, 1769, "-2", "1638", "1769", "0"), blk(g(WOLF), 1700, 1814, "1"),
               114),
        cast(11, ME, WOLF, blk(PRIEST, 1600, 1769, "1|4", "353|1", "1050|5", "50|1"), 7384, "Fixture Overpower"),
        hit(12, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1700, overkill=0, sid=7384, name="Fixture Overpower"),
        died(12, WOLF)])
    assert (f["power_type"], f["power_start"], f["power_start_max"]) == ("rage", 120, 1000)
    assert (f["power_type_end"], f["power_end"], f["power_end_max"]) == ("rage", 353, 1050)
    assert "finishers" not in f and "power2_type" not in f
    assert not [s for s in f["spells"] if s.get("points")]


def test_a_cats_points_only_finisher_keeps_its_energy(shipper, logs):
    """A cat's finisher written with points alone ("4", "5|5": Rip costing no
    energy) is a finisher and leaves the energy as last read."""
    f = one(shipper, logs, [
        cast(9, ME, WOLF, blk(PRIEST, 2000, 2000, "3|4", "60|5", "100|5", "40|0"), 1082, "Fixture Claw"),
        hit(10, ME, WOLF, blk(g(WOLF), 1500, 1814, "1"), 314, sid=1082, name="Fixture Claw"),
        cast(11, ME, WOLF, blk(PRIEST, 2000, 2000, "4", "5", "5", "5"), 9493, "Fixture Rip"),
        hit(12, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1500, overkill=0, sid=1082, name="Fixture Claw"),
        died(12, WOLF)])
    assert (f["power_type_end"], f["power_end"], f["power2_end"]) == ("energy", 60, 5)
    assert (f["finishers"], f["finisher_points"]) == (1, 5)


def test_a_rogue_opens_from_stealth_and_spends_combo_points(shipper, logs):
    """Energy and combo points in one block ("3|4"); a finisher is a cast
    whose own cost column spends points ("35|4"), read from the log, no list
    of spell names. The stun cast before any damage is the opener."""
    me = PRIEST
    f = one(shipper, logs, [
        cast(9, ME, WOLF, blk(me, 1602, 1602, "3|4", "100|0", "100|5", "60|0"), 1833, "Fixture Stun"),
        hit(10, ME, WOLF, blk(g(WOLF), 1500, 1814, "1"), 314, sid=1752, name="Fixture Strike"),
        cast(10, ME, WOLF, blk(me, 1602, 1602, "3|4", "45|3", "100|5", "40|0"), 1752, "Fixture Strike"),
        cast(13, ME, WOLF, blk(me, 1602, 1602, "3|4", "80|0", "100|5", "35|4"), 2098, "Fixture Finisher"),
        hit(13, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1500, overkill=0, sid=2098, name="Fixture Finisher"),
        died(13, WOLF)])
    assert f["opener"] == {"id": 1833, "name": "Fixture Stun"}
    assert (f["power_type"], f["power_start"], f["power_start_max"]) == ("energy", 100, 100)
    assert (f["power2_type"], f["power2_start"], f["power2_end"], f["power2_max"]) == ("combo_points", 0, 0, 5)
    assert (f["finishers"], f["finisher_points"]) == (1, 4)
    assert {s["id"]: s.get("points") for s in f["spells"]} == {2098: 4, 1752: None, 1833: None}


def test_a_druid_who_shifts_says_both_powers(shipper, logs):
    f = one(shipper, logs, [
        cast(9, ME, WOLF, blk(PRIEST, 2000, 2000, "0", "1800", "2200", "400"), 768, "Fixture Cat Form"),
        hit(10, ME, WOLF, blk(g(WOLF), 1500, 1814, "1"), 314, sid=1082, name="Fixture Claw"),
        cast(10, ME, WOLF, blk(PRIEST, 2000, 2000, "3|4", "60|1", "100|5", "40|0"), 1082, "Fixture Claw"),
        hit(12, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1500, overkill=0, sid=1082, name="Fixture Claw"),
        died(12, WOLF)])
    assert (f["power_type"], f["power_type_end"], f["power_end"]) == ("mana", "energy", 60)


def test_a_hunters_pet_holds_the_creature_and_is_no_groupmate(shipper, logs):
    """The pet takes the hits: its part of the damage taken, its health at
    the pull, its lowest, its death. It is his: no other player, no other
    pet, no attacker of his, own_share 1."""
    pet_b = lambda hp, focus="100": blk(g(HUNTER_PET), hp, 1500, "2", focus, "100", owner=PRIEST)  # noqa: E731
    f = one(shipper, logs, [
        cast(8, HUNTER_PET, OGRE, pet_b(1500), 2649, "Fixture Growl"),
        hit(10, ME, OGRE, blk(g(OGRE), 5683, 6183, "1", level=41), 500, sid=75, name="Fixture Shot"),
        *swing(11, HUNTER_PET, OGRE, pet_b(1500, "80"), blk(g(OGRE), 5583, 6183, "1", level=41), 100),
        *swing(12, OGRE, HUNTER_PET, blk(g(OGRE), 5583, 6183, "1", level=41), pet_b(600), 900),
        *swing(14, OGRE, HUNTER_PET, blk(g(OGRE), 5583, 6183, "1", level=41), pet_b(0), 700, overkill=100),
        died(14, HUNTER_PET),
        hit(15, ME, OGRE, blk(g(OGRE), 0, 6183, "1", level=41), 5583, overkill=0, sid=75, name="Fixture Shot"),
        died(15, OGRE)])
    assert (f["pet_kind"], f["pet_npc"], f["pet_units"]) == ("pet", 3619, 1)
    assert (f["pet_hp_start"], f["pet_hp_start_max"], f["pet_hp_low"], f["pet_hp_end"], f["pet_died"]) == (
        1500, 1500, 0, 0, True)
    assert (f["pet_power_type"], f["pet_power_start"], f["pet_power_start_max"]) == ("focus", 100, 100)
    assert (f["pet_damage_taken"], f["damage_taken"], f["damage_pet"]) == (1500, 0, 100)
    assert (f["attackers"], f["others"], f["other_pets"], f["own_share"]) == (0, 0, 0, 1.0)
    assert "players" not in f and "Fixturecat" not in json.dumps(f)


def test_an_older_readers_open_fight_and_log_come_again_with_the_context(shipper, logs, monkeypatch):
    """A log FIGHT_READER 3 read, its last fight still open in the state:
    the upgrade reads the log again by itself and its fights carry the
    player's state at the pull; the open one closes as a newer reader's."""
    path = logs / "WoWCombatLog.txt"
    lines = [cast(7, ME, WOLF, blk(PRIEST, 2300, 2443, "0", "2021", "2449", "300")),
             hit(10, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1814, overkill=0), died(10, WOLF),
             hit(40, ME, OGRE, blk(g(OGRE), 5000, 6183, "1"), 1183)]
    write(path, HEAD + lines)
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 10 ** 10)
    state = {}
    run(shipper, state)
    fs = state["cl"][path.name]
    fs["reader"] = 3
    fs["fight"] = {k: v for k, v in fs["fight"].items() if k not in ("me0", "me1", "pets")}
    for c in fs["x"].get("casts") or []:
        del c[4:]
    again = fights_of(run(shipper, state))
    assert [e["hp_start"] for e in again] == [2300]  # the wolf's, from the log on disk
    assert again[0]["rev"] > 4_000_000 and state["cl"][path.name]["reader"] == shipper.FIGHT_READER
    write(path, [f"{at(70)}ZONE_CHANGE,1429,\"Fixture Vale\",0"], "a")
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 0)
    ogre, = fights_of(run(shipper, state))
    assert ogre["damage"] == 1183 and ogre["rev"] > 4_000_000
