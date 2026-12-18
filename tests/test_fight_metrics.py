"""Kill speed from the combat log, end to end (owner, 2026-11-28): a made-up
log read by the shipper, its wow-fight events through /ingest's screen into
the prep, then the semantic layer: dps, dps_fight, fight_seconds_per_kill, the
main kill speed (the fights where a span and level has them, else the
Recorder's combat time: kill_speed_basis) and the Recorder's fallback,
combat_seconds_per_kill. On Testchar (tests/testchar.py), whose last login
span (session 5, level 32) gets the fights.
"""

from __future__ import annotations

import contextlib
import io
import json
import warnings
from datetime import UTC, datetime

import pytest

from tests import testchar as tc
from tests.test_shipper_fights import BEAR, ME, PET, STRANGER, VERSION, WOLF1, WOLF2, adv
from wow_forever_coach import ingest, route
from wow_forever_coach.analysis import duck, prep, semantic
from wow_forever_coach.analysis.readable import TABLES

warnings.filterwarnings("ignore", module="boring_semantic_layer")
CHAR = "Testchar-Demo"
S5 = 1794937800  # session 5's first record


def at(t: float) -> str:
    d = datetime.fromtimestamp(t, UTC)
    return f"{d.month}/{d.day}/{d.year} {d:%H:%M:%S}.{int(t * 1000) % 1000:03d}+0  "


def lines(t0: float) -> list[str]:
    """Two fights: a chain pull of two wolves (pet and DoT damage) and, after
    a rest, a bear another player helps with."""
    def sp(t, src, dst, n, ok=-1, ev="SPELL_DAMAGE"):
        return (f'{at(t0 + t)}{ev},{src},{dst},589,"Fixture Spell",0x20,{adv(dst)},{n},{n},{ok},32,0,0,0,'
                "nil,nil,nil,ST")

    def died(t, dst):
        return f"{at(t0 + t)}UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{dst}"

    return [f"{at(t0)}{VERSION}",
            f'{at(t0 + 1)}ZONE_CHANGE,1429,"Elwynn Forest",0',
            sp(10, ME, WOLF1, 100), f"{at(t0 + 12)}SWING_DAMAGE,{PET},{WOLF1},{adv(PET)},20,25,-1,1,0,0,0,nil,nil,nil",
            sp(14, ME, WOLF1, 40, 10), died(14, WOLF1),
            sp(16, ME, WOLF2, 200), sp(19, ME, WOLF2, 40, -1, "SPELL_PERIODIC_DAMAGE"), died(19, WOLF2),
            sp(60, ME, BEAR, 300), sp(61, STRANGER, BEAR, 5000), sp(63, ME, BEAR, 90), died(63, BEAR)]


@pytest.fixture(scope="module")
def fights(tmp_path_factory):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "wow_stats_fights", Path(__file__).resolve().parents[1] / "shipper" / "wow_stats.py")
    shipper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shipper)
    wow = tmp_path_factory.mktemp("wow")
    (wow / "Logs").mkdir()
    (wow / "Logs" / "WoWCombatLog.txt").write_text("".join(x + "\n" for x in lines(S5 + 100)))
    shipper.WOW, shipper.LOG = wow, wow / "wow-forever-coach.log"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({CHAR}, None, {}, shipper.Out(dry=True))
    sent = [json.loads(x) for x in buf.getvalue().splitlines()]
    stored, bad = ingest.parse("\n".join(json.dumps(e) for e in sent if e["feed"] == "wow-fight").encode())
    assert bad == 0
    return [json.loads(x) for x in stored]


def layer(rows):
    db = prep.build(rows, CHAR, route.reference())
    con = duck.mirror(db, TABLES)
    semantic.prepare(con)
    return db, semantic.Layer(con), duck.ReadOnlyDuck(con)


def ask(lay, **q) -> list[dict]:
    got = semantic.run(lay[1], lay[2], q)
    return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]


def paid(rows):
    """Testchar's kill records with the XP line the Recorder matches to a solo
    kill: the fallback counts the kills that paid (paid_kills)."""
    return [{**r, "xp_reward": 120} if r.get("kind") == "kill" and r.get("feed") == "wow-recorder" else r
            for r in rows]


@pytest.fixture(scope="module")
def char(fights):
    rows = paid([r for r in tc.rows() if r.get("char") == CHAR])
    # A replay or a second shipper: the same fights again, counted once.
    return layer(rows + fights + [dict(f) for f in fights])


def test_the_fights_table(char, fights):
    assert len(fights) == 2
    got = char[0].execute("SELECT session_id, level, zone, dur_s, damage, damage_pet, kills, kill_npcs, target_level, "
                          "target_level_min, target_level_max, unparsed FROM fights ORDER BY t").fetchall()
    # The level is the Recorder's (the log has none of the player's); the wolves' 38 and 37 weighted by damage.
    assert got == [(5, 32, "Elwynn Forest", 9.0, 390, 20, 2, "[[299, 2]]", 37.4, 37, 38, 0),
                   (5, 32, "Elwynn Forest", 3.0, 390, 0, 1, "[[1130, 1]]", 39.0, 39, 39, 0)]


def test_the_most_complete_copy_of_a_fight_is_kept(fights):
    """A fight the shipper sent early (its idle clock) and again whole
    (the client wrote the rest late) is two copies of one source_id and
    start: the whole one, the higher rev, counts in whichever order they come."""
    part = {**fights[0], "rev": 1, "duration_s": 2.0, "end_time": fights[0]["_time"], "hits": 1, "damage": 100,
            "kills": 0, "kill_npcs": "[]"}
    base = [r for r in tc.rows() if r.get("char") == CHAR]
    for rows in (base + [part] + fights, base + fights + [part]):
        db = prep.build(rows, CHAR, route.reference())
        assert db.execute("SELECT COUNT(*), SUM(damage), SUM(kills) FROM fights").fetchone() == (2, 780, 3)


def test_a_fight_without_damage_is_left_out_of_dps(fights):
    """Lines that didn't read (unparsed): the fight counts its time and kills,
    never a damage of 0 in dps."""
    unread = {k: v for k, v in fights[1].items() if k not in ("damage", "damage_pet", "overkill", "damage_taken",
                                                                "dps_active", "dps_fight")} | {"unparsed": 3}
    lay = layer([r for r in tc.rows() if r.get("char") == CHAR] + [fights[0], unread])
    assert lay[0].execute("SELECT damage, unparsed FROM fights ORDER BY t").fetchall() == [(390, 0), (None, 3)]
    [row] = ask(lay, metrics=["fights", "fight_kills", "damage", "dps", "fight_seconds_per_kill"], group_by=["level"])
    assert row == {"level": 32, "fights": 2, "fight_kills": 3, "damage": 390, "dps": 43.33, "fight_seconds_per_kill": 4.0}


def test_by_mob_level(char):
    rows = ask(char, metrics=["dps", "target_level_low", "target_level_high"],
               group_by=["target_level", "target_level_vs_char"])
    assert rows == [{"target_level": 37, "target_level_vs_char": 5, "dps": 43.33, "target_level_low": 37,
                     "target_level_high": 38},
                    {"target_level": 39, "target_level_vs_char": 7, "dps": 130.0, "target_level_low": 39,
                     "target_level_high": 39}]


def test_damage_metrics(char):
    [row] = ask(char, metrics=["fights", "damage", "fight_s", "fight_active_s", "fight_kills", "dps", "dps_fight",
                               "fight_seconds_per_kill"], group_by=["level"])
    # Active: 2 + 2 + 2 + 3 (chain) and 3 (bear) seconds between own hits.
    assert row == {"level": 32, "fights": 2, "damage": 780, "fight_s": 12.0, "fight_active_s": 12.0,
                   "fight_kills": 3, "dps": 65.0, "dps_fight": 65.0, "fight_seconds_per_kill": 4.0}
    [z] = ask(char, metrics=["damage"], group_by=["zone"])
    assert z == {"zone": "Elwynn Forest", "damage": 780}


def test_kill_speed_says_its_basis(char):
    rows = {(r["session_id"], r["kill_speed_basis"]): r for r in ask(
        char, metrics=["kill_speed_fight_s", "kill_speed_combat_s"], group_by=["session_id", "kill_speed_basis"])}
    # the fights, never the Recorder's 2843 s of combat in that span
    assert rows[(5, "combatlog")] == {"session_id": 5, "kill_speed_basis": "combatlog", "kill_speed_fight_s": 4.0,
                                      "kill_speed_combat_s": None, "kill_speed_combat_s_evidence": 0}
    assert (5, "recorder") not in rows
    assert rows[(0, "recorder")]["kill_speed_combat_s"] == pytest.approx((5330 + 6253 + 4465) / (96 + 121 + 106),
                                                                         abs=0.0051)
    assert rows[(0, "recorder")]["kill_speed_fight_s"] is None
    # Over both bases at once each name keeps its own quantity: never one blended number.
    [both] = ask(char, metrics=["kill_speed_fight_s", "kill_speed_combat_s"])
    assert both["kill_speed_fight_s"] == pytest.approx(rows[(5, "combatlog")]["kill_speed_fight_s"])


def test_the_recorder_fallback(char):
    [r] = [r for r in ask(char, metrics=["combat_seconds_per_kill", "combat_s", "paid_kills"],
                          group_by=["session_id"]) if r["session_id"] == 5]
    assert r["combat_seconds_per_kill"] == pytest.approx(r["combat_s"] / r["paid_kills"], abs=0.0051)
    assert r["combat_seconds_per_kill"] > 4.0  # the combat clock reads slower than the fights


def test_no_fights_no_combatlog_basis():
    lay = layer([r for r in tc.rows() if r.get("char") == CHAR])
    assert {r["kill_speed_basis"] for r in ask(lay, metrics=["kill_speed_combat_s"],
                                                group_by=["kill_speed_basis"])} == {"recorder"}
    assert ask(lay, metrics=["dps"]) == [{"dps": None}]
