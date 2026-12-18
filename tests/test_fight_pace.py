"""Levelling pace per fight (owner, 30 Nov 2026: "the amount of chain pulls
we could do", "AOE insane kills for the mages", "we also need the
healing"): area damage and the healing split read by the shipper, chains,
pull bands and roles worked out by the prep. Constructed lines in the
owner's log's shapes (his priest's shield and heals; an area cast built from
the same damage line shape: his own character casts none)."""

from __future__ import annotations

import pytest

from tests.test_fight_context import STATE, cols, matched_fight
from tests.test_fight_detail import ALLY, CHAR, ME, WOLF, WOLF2, at, creature, died, fight, rec
from tests.test_fight_reader_context import PRIEST, blk, cast, g, hit, one
from wow_forever_coach import fightmix
from wow_forever_coach.analysis import playstyle, prep


@pytest.fixture
def logs(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "WOW", tmp_path)
    monkeypatch.setattr(shipper, "LOG", tmp_path / "wow-forever-coach.log")
    monkeypatch.setattr(shipper, "ARCHIVE", tmp_path / "archive")
    (tmp_path / "Logs").mkdir()
    return tmp_path / "Logs"


def heal(sec, src, dst, b, amount, over=0, sid=2061, name="Fixture Heal"):
    """A heal: the block is the target's."""
    return f'{at(sec)}SPELL_HEAL,{src},{dst},{sid},"{name}",0x2,{b},{amount},{amount},{over},0,nil'


def dmg(sec, dst, amount, sid, name, event="SPELL_DAMAGE", tag="ST", overkill=-1):
    """An own damage line in the log's shape, with the client's last column: ST or AOE."""
    return (f'{at(sec)}{event},{ME},{dst},{sid},"{name}",0x20,{blk(g(dst), 1500, 1814, "1")},{amount},{amount},'
            f"{overkill},32,0,0,0,nil,nil,nil,{tag}")


WOLF3 = 'Creature-0-1-2-3-299-0000000004,"Young Wolf",0x10a48,0x0'
CRITTERS = [f'Creature-0-1-2-3-299-00000001{i:02d},"Young Wolf",0x10a48,0x0' for i in range(8)]


def aoe_of(shipper, logs, lines) -> int:
    return one(shipper, logs, [*lines, hit(13, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1000, overkill=0),
                               died(13, WOLF)])["aoe_damage"]


def test_a_dot_on_two_creatures_at_one_instant_is_no_area_damage(shipper, logs):
    """Shadow Word: Pain ticking on two creatures in the same instant: the
    client tags each tick ST, one target."""
    assert aoe_of(shipper, logs, [dmg(10.0, WOLF, 100, 10892, "Fixture Pain", "SPELL_PERIODIC_DAMAGE"),
                                  dmg(10.0, WOLF2, 100, 10892, "Fixture Pain", "SPELL_PERIODIC_DAMAGE")]) == 0


def test_a_multi_shot_over_two_tenths_counts(shipper, logs):
    """A volley's hits land with the arrows' travel: 0.2 s from first to last."""
    assert aoe_of(shipper, logs, [dmg(10.00, WOLF, 200, 25294, "Fixture Volley Shot"),
                                  dmg(10.05, WOLF2, 210, 25294, "Fixture Volley Shot"),
                                  dmg(10.20, WOLF3, 190, 25294, "Fixture Volley Shot")]) == 600


def test_an_aoe_tagged_tick_on_eight_and_a_cleave_on_two_count(shipper, logs):
    ticks = [dmg(10.0, c, 50, 10202, "Fixture Explosion", "SPELL_PERIODIC_DAMAGE", "AOE") for c in CRITTERS]
    cleave = [dmg(12.0, WOLF, 300, 20569, "Fixture Cleave"), dmg(12.0, WOLF2, 300, 20569, "Fixture Cleave")]
    assert aoe_of(shipper, logs, [*ticks, *cleave]) == 400 + 600


def test_a_damage_shield_on_two_attackers_is_no_area_damage(shipper, logs):
    """Thorns hits each attacker at the same instant: a buff, not a cast (the
    owner's log: the only 'area' damage left once DoT ticks were out)."""
    assert aoe_of(shipper, logs, [dmg(10.0, WOLF, 30, 9910, "Fixture Thorns", "DAMAGE_SHIELD"),
                                  dmg(10.0, WOLF2, 30, 9910, "Fixture Thorns", "DAMAGE_SHIELD")]) == 0


def test_one_target_at_a_time_is_no_area_damage(shipper, logs):
    assert aoe_of(shipper, logs, [dmg(10.0, WOLF, 500, 8092, "Mind Blast"),
                                  dmg(12.0, WOLF2, 500, 8092, "Mind Blast")]) == 0


def test_the_healing_split_and_the_heals_between_fights(shipper, logs):
    """A heal cast on himself before the pull (its mana cost read from the
    cast), then in the fight a heal on himself, one on a groupmate, and his
    shield absorbing a hit: each apart, the shield never added to the heals."""
    me = ME.split(",")[0]
    f = one(shipper, logs, [
        cast(2, ME, ME, blk(PRIEST, 1800, 2368, "0", "900", "1000", "150"), 2061, "Fixture Heal"),
        heal(2.5, ME, ME, blk(PRIEST, 2100, 2368), 300, 50),
        hit(10, ME, WOLF, blk(g(WOLF), 1500, 1814, "1"), 314),
        heal(11, ME, ME, blk(PRIEST, 2300, 2368), 200, 20),
        heal(12, ME, ALLY, blk(ALLY.split(",")[0], 2000, 2400), 100),
        f'{at(12.5)}SPELL_ABSORBED,{WOLF},{ME},{me},"Testchar-Demo-Homerealm-EU",0x511,0x0,17,"Fixture Shield",'
        '0x2,62,78,nil',
        hit(13, ME, WOLF, blk(g(WOLF), 0, 1814, "1"), 1500, overkill=0),
        died(13, WOLF)])
    assert (f["heal_self"], f["overheal_self"], f["heal_pet"]) == (180, 20, 0)  # 200 less 20 overheal
    assert f["heal_done"] - f["heal_self"] == 100 and f["heal_spells"] == [2061]
    assert (f["absorb_own"], f["heal_before"], f["overheal_before"], f["heal_before_cost"]) == (62, 250, 50, 150)


def test_chains_and_why_each_ended():
    """Fights 10 s apart are one chain; 50 s is a stop. A chain that ended
    with health at what the level's chained pulls start with ended ready:
    the stop after it is a ready stop with its seconds."""
    full = {**STATE, "hp_end": 2368, "power_type": "mana", "power_start": 900, "power_start_max": 1000,
            "power_type_end": "mana", "power_end": 900, "power_end_max": 1000}
    rows = [rec(0, "session", 0, level=32),
            fight(100, [creature(501, 1000, level=32)], **STATE),
            fight(130, [creature(502, 1000, level=32)], **full),             # chained, ends ready
            fight(200, [creature(503, 1000, level=32)], **STATE),             # ends at 63% health
            fight(260, [creature(504, 1000, level=32), creature(505, 1000, level=32)], **full)]
    got = cols(prep.build(rows, CHAR, None), "fights")
    assert [(f["chain_pos"], f["chain_len"]) for f in got] == [(1, 2), (2, 2), (1, 1), (1, 1)]
    assert [f["chain_end_why"] for f in got] == [None, "ready", "low health", "end of the login span"]
    assert (got[1]["ready_stop"], got[1]["ready_stop_s"]) == (1, 50.0)
    assert [f["pull_band"] for f in got] == ["1", "1", "1", "2"]
    m = fightmix.mix(got)
    assert (m["in_chain"], m["chain_fights"], m["ready_stops"], m["ready_stop_s"]) == (0.5, 1.33, 1, 50)


def test_a_level_with_no_chained_pull_and_a_fight_with_no_span_read_unknown():
    """A player who stopped after every fight (60 s apart, each ending at 25%
    health): nothing to judge readiness against, so no chain end and no ready
    stop. A fight with no login span has no chain at all."""
    low = {**STATE, "hp_end": 592, "power_type": "mana", "power_start": 900, "power_start_max": 1000,
           "power_type_end": "mana", "power_end": 100, "power_end_max": 1000}
    rows = [rec(0, "session", 0, level=32),
            *(fight(100 + 80 * i, [creature(501 + i, 1000, level=32)], **low) for i in range(5))]
    got = cols(prep.build(rows, CHAR, None), "fights")
    assert [f["chain_end_why"] for f in got] == [None] * 5 and not any(f["ready_stop"] for f in got)
    assert got[0]["chain_why"] == "no chained pull at its level to judge readiness against"
    m = fightmix.mix(got)
    assert (m["in_chain"], m["ready_stops"], m["ready_stop_s"]) == (0.0, None, None)
    assert "ready stops" not in playstyle._mix_line(m)
    alone = cols(prep.build([fight(100, [creature(501, 1000)], **low), fight(130, [creature(502, 1000)], **low)],
                            CHAR, None), "fights")
    assert [(f["chain_id"], f["chain_end_why"], f["ready_stop"]) for f in alone] == [(None, None, None)] * 2
    assert alone[0]["chain_why"].startswith("no login span")
    assert fightmix.mix(alone)["in_chain"] is None and fightmix.mix(alone)["ready_stops"] is None


def test_pull_bands_keep_the_big_pulls_apart():
    assert [fightmix.pull_band(n) for n in (None, 0, 1, 2, 3, 4, 5, 9, 10, 14)] == [
        None, None, "1", "2", "3-4", "3-4", "5-9", "5-9", "10+", "10+"]


def test_a_healers_fights_stay_out_of_the_index_and_say_so():
    before = [matched_fight()] * 12
    after = [matched_fight(dur_s=12.0)] * 12 + [matched_fight(grouped=1, role="healer", dur_s=90.0)] * 3
    lfl = fightmix.like_for_like(before, after)
    assert lfl["index"] == 0.8 and lfl["fights"] == [12, 12]
    assert lfl["left_out"].startswith("0 and 3 fights played as a healer")
    assert fightmix.mix(after)["healer"] == 1.0  # the role is known on the grouped fights only
