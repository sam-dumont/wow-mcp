"""Kill speed from the combat log, end to end (owner, 2026-11-28): a made-up
log read by the shipper, its wow-fight events through /ingest's screen into
the prep, then the semantic layer: dps, dps_fight, seconds_per_kill, the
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
from tests.test_shipper_fights import BEAR, ME, PET, STRANGER, SUFFIX, WOLF1, WOLF2
from wowstats import ingest
from wowstats.analysis import TABLES, duck, prep, semantic
from wowstats.mcp import route

warnings.filterwarnings("ignore", module="boring_semantic_layer")
CHAR = "Testchar-Demo"
S5 = 1794937800  # session 5's first record


def at(t: float) -> str:
    d = datetime.fromtimestamp(t, UTC)
    return f"{d.month}/{d.day}/{d.year} {d:%H:%M:%S}.{int(t * 1000) % 1000:03d}+0  "


def lines(t0: float) -> list[str]:
    """Two fights: a chain pull of two wolves (pet and DoT damage) and, after
    a rest, a bear another player helps with."""
    def sp(t, src, dst, n, ok=0, ev="SPELL_DAMAGE"):
        return f'{at(t0 + t)}{ev},{src},{dst},589,"Fixture Spell",0x20,{n},{ok},32,{SUFFIX}'

    def died(t, dst):
        return f"{at(t0 + t)}UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{dst}"

    return [f"{at(t0)}COMBAT_LOG_VERSION,9,ADVANCED_LOG_ENABLED,0,BUILD_VERSION,1.15.8,PROJECT_ID,2",
            f'{at(t0 + 1)}ZONE_CHANGE,1429,"Elwynn Forest",0',
            sp(10, ME, WOLF1, 100), f"{at(t0 + 12)}SWING_DAMAGE,{PET},{WOLF1},20,0,1,{SUFFIX}",
            sp(14, ME, WOLF1, 40, 10), died(14, WOLF1),
            sp(16, ME, WOLF2, 200), sp(19, ME, WOLF2, 40, 0, "SPELL_PERIODIC_DAMAGE"), died(19, WOLF2),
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
    shipper.WOW = wow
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


@pytest.fixture(scope="module")
def char(fights):
    rows = [r for r in tc.rows() if r.get("char") == CHAR]
    # A replay or a second shipper: the same fights again, counted once.
    return layer(rows + fights + [dict(f) for f in fights])


def test_the_fights_table(char, fights):
    assert len(fights) == 2
    got = char[0].execute("SELECT session_id, level, level_from, zone, dur_s, damage, damage_pet, kills, kill_npcs "
                          "FROM fights ORDER BY t").fetchall()
    assert got == [(5, 32, "recorder", "Elwynn Forest", 9.0, 390, 20, 2, "[[299, 2]]"),
                   (5, 32, "recorder", "Elwynn Forest", 3.0, 390, 0, 1, "[[1130, 1]]")]


def test_damage_metrics(char):
    [row] = ask(char, metrics=["fights", "damage", "fight_s", "fight_active_s", "fight_kills", "dps", "dps_fight",
                               "seconds_per_kill"], group_by=["level"])
    # Active: 2 + 2 + 2 + 3 (chain) and 3 (bear) seconds between own hits.
    assert row == {"level": 32, "fights": 2, "damage": 780, "fight_s": 12.0, "fight_active_s": 12.0,
                   "fight_kills": 3, "dps": 65.0, "dps_fight": 65.0, "seconds_per_kill": 4.0}
    [z] = ask(char, metrics=["damage"], group_by=["zone"])
    assert z == {"zone": "Elwynn Forest", "damage": 780}


def test_kill_speed_says_its_basis(char):
    rows = {(r["session_id"], r["kill_speed_basis"]): r["kill_speed_s"]
            for r in ask(char, metrics=["kill_speed_s"], group_by=["session_id", "kill_speed_basis"])}
    assert rows[(5, "combatlog")] == 4.0  # the fights, never the Recorder's 2843 s of combat in that span
    assert (5, "recorder") not in rows
    assert rows[(0, "recorder")] == pytest.approx((5330 + 6253 + 4465) / (96 + 121 + 106))


def test_the_recorder_fallback(char):
    [r] = [r for r in ask(char, metrics=["combat_seconds_per_kill", "combat_s", "kills"], group_by=["session_id"])
           if r["session_id"] == 5]
    assert r["combat_seconds_per_kill"] == pytest.approx(r["combat_s"] / r["kills"])
    assert r["combat_seconds_per_kill"] > 4.0  # the combat clock reads slower than the fights


def test_no_fights_no_combatlog_basis():
    lay = layer([r for r in tc.rows() if r.get("char") == CHAR])
    assert {r["kill_speed_basis"] for r in ask(lay, metrics=["kill_speed_s"], group_by=["kill_speed_basis"])} \
        == {"recorder"}
    assert ask(lay, metrics=["dps"]) == [{"dps": None}]
