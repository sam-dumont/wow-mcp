"""The player's own fights from the combat log (owner, 2026-11-28: kill speed
is damage, and only the combat log has it): one wow-fight event per fight,
summed on the PC, never a line and nothing of another player (security
review H1). Made-up names, GUIDs and numbers only.
"""

import contextlib
import io
import json

import pytest

from wowstats import ingest, otherplayers

ME = 'Player-9999-0BBBBBBB,"Testchar Demo-Homerealm",0x511,0x0'
PET = 'Pet-0-1-2-3-416-00000000AA,"Fixtureimp",0x1111,0x0'
STRANGER = 'Player-9999-0CCCCCCC,"Strangerfoo Beta-Farrealm",0x548,0x0'
GROUPED = 'Player-9999-0AAAAAAA,"Othername Alpha-Fakerealm",0x512,0x0'
WOLF1 = 'Creature-0-1-2-3-299-0000000001,"Young Wolf",0x10a48,0x0'
WOLF2 = 'Creature-0-1-2-3-299-0000000002,"Young Wolf",0x10a48,0x0'
BEAR = 'Creature-0-1-2-3-1130-0000000003,"Fixture Bear",0x10a48,0x0'
WOLF3 = 'Creature-0-1-2-3-299-0000000004,"Young Wolf",0x10a48,0x0'
NEVER = ("Strangerfoo", "Othername", "Farrealm", "Fakerealm", "0AAAAAAA", "0CCCCCCC", "0BBBBBBB", "Player-",
         "Creature-", "Fixtureimp")
SUFFIX = "0,0,0,nil,nil,nil"


def at(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"11/17/2026 15:{int(m):02d}:{s:06.3f}+0  "


def spell(sec, src, dst, amount, overkill=0, event="SPELL_DAMAGE", spell_id=589):
    return f'{at(sec)}{event},{src},{dst},{spell_id},"Fixture Spell",0x20,{amount},{overkill},32,{SUFFIX}'


def swing(sec, src, dst, amount, overkill=0):
    return f"{at(sec)}SWING_DAMAGE,{src},{dst},{amount},{overkill},1,{SUFFIX}"


def died(sec, dst):
    return f"{at(sec)}UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{dst}"


HEAD = [f"{at(0)}COMBAT_LOG_VERSION,9,ADVANCED_LOG_ENABLED,0,BUILD_VERSION,1.15.8,PROJECT_ID,2",
        f'{at(0.5)}ZONE_CHANGE,1429,"Elwynn Forest",0']
# Fight 1, a chain pull: two wolves, the pet's swings, a DoT that ticks on
# for 10 s after the last cast and kills the second wolf, a grouped player's
# big hit on it (never counted).
CHAIN = [spell(10, ME, WOLF1, 100),
         swing(11.5, PET, WOLF1, 20),
         swing(12, WOLF1, ME, 15),
         spell(13, ME, WOLF1, 30, overkill=10, event="SPELL_PERIODIC_DAMAGE"),
         died(13, WOLF1),
         spell(15, ME, WOLF2, 200, spell_id=8092),
         spell(18, GROUPED, WOLF2, 500, spell_id=585),
         spell(19, ME, WOLF2, 25, event="SPELL_PERIODIC_DAMAGE"),
         spell(22, ME, WOLF2, 25, event="SPELL_PERIODIC_DAMAGE"),
         spell(25, ME, WOLF2, 25, overkill=5, event="SPELL_PERIODIC_DAMAGE"),
         died(25, WOLF2)]
# Fight 2, after a 25 s rest: a bear the player hits once and a stranger
# finishes (the player damaged it: a kill of the fight).
BEAR_FIGHT = [spell(50, ME, BEAR, 300),
              spell(51, STRANGER, BEAR, 900, spell_id=133),
              died(52, BEAR)]
# Another player's own fight: nothing of it leaves.
THEIRS = [spell(80, STRANGER, WOLF3, 50, spell_id=133), swing(81, WOLF3, STRANGER, 9), died(82, WOLF3),
          spell(83, GROUPED, STRANGER, 10)]
LOG = HEAD + CHAIN + BEAR_FIGHT + THEIRS


def run(shipper, state):
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo"}, None, state, out)
    return [e for e in map(json.loads, buf.getvalue().splitlines()) if e["feed"] == "wow-fight"]


@pytest.fixture
def logs(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "WOW", tmp_path)
    (tmp_path / "Logs").mkdir()
    return tmp_path / "Logs"


def write(path, lines, mode="w"):
    with path.open(mode) as f:
        f.write("".join(x + "\n" for x in lines))


def test_fights_sum_the_players_own_damage_and_kills(shipper, logs):
    write(logs / "WoWCombatLog.txt", LOG)
    chain, bear = run(shipper, {})
    t0 = 1794927610.0  # 2026-11-17 15:00:10 UTC
    assert chain["_time"] == "2026-11-17T15:00:10.000Z" and chain["end_time"] == "2026-11-17T15:00:25.000Z"
    assert chain["source_id"] == f"fight:Testchar-Demo:{round(t0 * 1000)}"
    assert chain["char"] == "Testchar-Demo" and chain["zone"] == "Elwynn Forest" and "level" not in chain
    # 100 + 20 (pet) + 30 - 10 overkill + 200 + 25 + 25 + 25 - 5: the grouped player's 500 is not ours.
    assert (chain["damage"], chain["damage_pet"], chain["overkill"], chain["damage_taken"]) == (410, 20, 15, 15)
    assert chain["hits"] == 7 and chain["kills"] == 2 and chain["kill_npcs"] == [[299, 2]]
    assert chain["duration_s"] == 15
    # Pauses between own hits: 1.5 1.5 2 3.5 (4, capped) 3 3.
    assert chain["active_s"] == 14.5
    assert chain["dps_active"] == round(410 / 14.5, 1) and chain["dps_fight"] == round(410 / 15, 1)
    assert bear["damage"] == 300 and bear["kills"] == 1 and bear["kill_npcs"] == [[1130, 1]]
    assert bear["duration_s"] == 1 and bear["active_s"] == 1  # one hit: at least a second


def test_nothing_of_another_player_leaves(shipper, logs):
    write(logs / "WoWCombatLog.txt", LOG)
    fights = run(shipper, {})
    assert len(fights) == 2  # the stranger's fight sends nothing
    for e in fights:
        assert set(e) <= otherplayers.EVENT_BASE | otherplayers.FIGHT_KEYS, e
        line = json.dumps(e)
        for s in NEVER:
            assert s not in line, (s, e)
        stored, bad = ingest.parse(line.encode(), ingest.datetime(2026, 11, 20, tzinfo=ingest.UTC))
        assert bad == 0 and json.loads(stored[0])["damage"] == e["damage"]
    # The screen keeps a fight's own fields only, whatever a sender adds.
    assert "dest_name" not in otherplayers.allowed({**fights[0], "dest_name": "Strangerfoo"})


def test_the_gap_rule(shipper, logs):
    """FIGHT_GAP_S without own damage dealt or taken ends a fight; exactly
    that much continues it."""
    gap = shipper.FIGHT_GAP_S
    write(logs / "WoWCombatLog.txt", HEAD + [spell(10, ME, WOLF1, 10), spell(10 + gap, ME, WOLF1, 10),
                                             spell(10 + 2 * gap + 0.001, ME, WOLF1, 10)])
    assert [f["damage"] for f in run(shipper, {})] == [20, 10]


def test_a_fight_open_at_the_end_of_a_run_goes_on_in_the_next(shipper, logs, monkeypatch):
    """The client still writing the fight: it stays open in the state until
    a later line or FIGHT_IDLE_S of the PC's clock closes it, so a run that
    reads half of it sends the same fight as one that reads it whole."""
    path = logs / "WoWCombatLog.txt"
    write(path, LOG)
    whole = run(shipper, {})
    path.unlink()
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 10 ** 10)
    state = {}
    write(path, HEAD + CHAIN[:6])
    assert run(shipper, state) == []
    state = json.loads(json.dumps(state))  # through state.json
    assert "Creature-0-1-2-3-299-0000000002" in json.dumps(state)  # creature GUIDs stay on the PC
    write(path, CHAIN[6:] + BEAR_FIGHT, "a")
    first = run(shipper, state)
    assert first == whole[:1]  # the bear's fight is still open
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 300)
    assert run(shipper, state) == whole[1:]  # nothing new, the clock closes it
    assert run(shipper, state) == []


def test_rotation_and_replay_give_the_same_ids(shipper, logs):
    """A rotated copy, a log read again from its start and a second shipper
    reading the same file give the same source_ids: the server keeps one."""
    path = logs / "WoWCombatLog.txt"
    write(path, LOG)
    state = {}
    first = run(shipper, state)
    path.rename(logs / "WoWCombatLog-111726_150000.txt")
    write(path, HEAD)
    again = run(shipper, state)
    assert again == first  # the renamed file is a new name: read from 0, the same fights
    assert run(shipper, {}) == first
    write(path, LOG)  # rewritten in place with other content: read from 0
    assert {e["source_id"] for e in run(shipper, state)} == {e["source_id"] for e in first}


def test_blocks_bound_the_memory(shipper, logs, monkeypatch):
    """A log is read CL_BLOCK bytes at a time, never whole: the same lines,
    the same fights, the same cursor."""
    write(logs / "WoWCombatLog.txt", LOG)
    whole = run(shipper, state := {})
    monkeypatch.setattr(shipper, "CL_BLOCK", 97)
    small = {}
    assert run(shipper, small) == whole
    assert small["cl"]["WoWCombatLog.txt"]["offset"] == state["cl"]["WoWCombatLog.txt"]["offset"]
    assert small["cl"]["WoWCombatLog.txt"]["prefix"] == state["cl"]["WoWCombatLog.txt"]["prefix"]
    fs = {}
    opened = shipper.cl_open(logs / "WoWCombatLog.txt", fs)
    blocks = list(shipper.cl_blocks(opened, fs))
    assert len(blocks) > 10 and all(b.endswith(b"\n") for b in blocks)


def test_advanced_logging_and_the_level(shipper, logs):
    """With advanced logging on, 17 parameters come before the amount; the
    last is the level of their unit, read when it is the player."""
    def adv(guid, level):
        return f"{guid},0000000000000000,900,1000,0,0,0,0,0,100,100,0,-9000.5,100.25,1429,1.5,{level}"
    write(logs / "WoWCombatLog.txt", [
        f"{at(0)}COMBAT_LOG_VERSION,9,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.15.8,PROJECT_ID,2",
        f'{at(10)}SPELL_DAMAGE,{ME},{WOLF1},589,"Fixture Spell",0x20,{adv("Player-9999-0BBBBBBB", 40)},'
        f"120,0,32,{SUFFIX}",
        f"{at(11)}SWING_DAMAGE,{WOLF1},{ME},{adv('Creature-0-1-2-3-299-0000000001', 38)},7,0,1,{SUFFIX}",
        f"{at(12)}SPELL_DAMAGE,{ME},{WOLF1},589,\"Fixture Spell\",0x20,not-a-number"])
    fight, = run(shipper, {})
    assert (fight["damage"], fight["damage_taken"], fight["level"], fight["unparsed"]) == (120, 7, 40, 1)
