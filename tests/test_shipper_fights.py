"""The player's own fights from the combat log (owner, 2026-11-28: kill speed
is damage, and only the combat log has it): one wow-fight event per fight,
summed on the PC, never a line and nothing of another player (security
review H1). Made-up names, GUIDs and numbers only.
"""

import contextlib
import csv
import io
import json

import pytest

from wowstats import ingest, otherplayers

ME = 'Player-9999-0BBBBBBB,"Testchar-Demo-Homerealm-EU",0x511,0x0'
PET = 'Pet-0-1-2-3-416-00000000AA,"Fixtureimp",0x1111,0x0'
STRANGER = 'Player-9999-0CCCCCCC,"Strangerfoo-Beta-Farrealm-EU",0x548,0x0'
GROUPED = 'Player-9999-0AAAAAAA,"Othername-Alpha-Fakerealm-EU",0x512,0x0'
WOLF1 = 'Creature-0-1-2-3-299-0000000001,"Young Wolf",0x10a48,0x0'
WOLF2 = 'Creature-0-1-2-3-299-0000000002,"Young Wolf",0x10a48,0x0'
BEAR = 'Creature-0-1-2-3-1130-0000000003,"Fixture Bear",0x10a48,0x0'
WOLF3 = 'Creature-0-1-2-3-299-0000000004,"Young Wolf",0x10a48,0x0'
NEVER = ("Strangerfoo", "Othername", "Farrealm", "Fakerealm", "0AAAAAAA", "0CCCCCCC", "0BBBBBBB", "Player-",
         "Creature-", "Fixtureimp")


# The real layout (a Forever 1.60.1 log, 2026-11-28, COMBAT_LOG_VERSION 22 with
# advanced logging; names and GUIDs made up): 19 advanced parameters, the
# unit's GUID first and its level last (an item level for a player: 32 on a
# level 42 character), then amount, base amount, overkill (-1 for none),
# school, resisted, blocked, absorbed, critical, glancing, crushing, and for
# a spell ST or AOE. 41 columns after the event, 37 for a swing.
VERSION = "COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.60.1,PROJECT_ID,18"
LEVEL = {"Creature-0-1-2-3-299-0000000001": 38, "Creature-0-1-2-3-299-0000000002": 37,
         "Creature-0-1-2-3-1130-0000000003": 39, "Creature-0-1-2-3-299-0000000004": 36}


def at(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"11/17/2026 15:{int(m):02d}:{s:06.3f}+0  "


def adv(unit: str) -> str:
    guid = unit.split(",")[0]
    return f"{guid},0000000000000000,1504,1897,132,0,1849,0,0,0,1,0,0,0,-8420.70,-4702.68,2548,4.3875,{LEVEL.get(guid, 32)}"


def spell(sec, src, dst, amount, overkill=-1, event="SPELL_DAMAGE", spell_id=589, scope="ST"):
    """A spell, range, DAMAGE_SHIELD or DAMAGE_SPLIT line: the dest's parameters."""
    return (f'{at(sec)}{event},{src},{dst},{spell_id},"Fixture Spell",0x20,{adv(dst)},{amount},{amount},{overkill},'
            f"32,0,0,0,nil,nil,nil,{scope}")


def swing(sec, src, dst, amount, overkill=-1, event="SWING_DAMAGE"):
    """SWING_DAMAGE carries the attacker's parameters, SWING_DAMAGE_LANDED the target's."""
    unit = src if event == "SWING_DAMAGE" else dst
    return f"{at(sec)}{event},{src},{dst},{adv(unit)},{amount},{amount + 9},{overkill},1,0,0,0,nil,nil,nil"


def both(sec, src, dst, amount, overkill=-1):
    """One swing as the client writes it: SWING_DAMAGE, then SWING_DAMAGE_LANDED."""
    return [swing(sec, src, dst, amount, overkill), swing(sec, src, dst, amount, overkill, "SWING_DAMAGE_LANDED")]


def died(sec, dst):
    return f"{at(sec)}UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{dst}"


HEAD = [f"{at(0)}{VERSION}",
        f'{at(0.5)}ZONE_CHANGE,1429,"Elwynn Forest",0']
# Fight 1, a chain pull: two wolves, the pet's swings, a DoT that ticks on
# for 10 s after the last cast and kills the second wolf, a grouped player's
# big hit on it (never counted), the warlock's Soul Link and an absorb.
CHAIN = [spell(10, ME, WOLF1, 100),
         *both(11.5, PET, WOLF1, 20),
         *both(12, WOLF1, ME, 15),
         spell(12.5, ME, PET, 5, event="DAMAGE_SPLIT", spell_id=25228, scope="AOE"),
         f"{at(12.6)}SPELL_ABSORBED,{WOLF1},{ME},{ME},17,\"Fixture Shield\",0x2,40,55,nil",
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
THEIRS = [spell(80, STRANGER, WOLF3, 50, spell_id=133), *both(81, WOLF3, STRANGER, 9), died(82, WOLF3),
          spell(83, GROUPED, STRANGER, 10)]
LOG = HEAD + CHAIN + BEAR_FIGHT + THEIRS
HALF = CHAIN.index(spell(15, ME, WOLF2, 200, spell_id=8092)) + 1  # the chain up to the second wolf's first hit


def run(shipper, state):
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo"}, None, state, out)
    return [e for e in map(json.loads, buf.getvalue().splitlines()) if e["feed"] == "wow-fight"]


@pytest.fixture
def logs(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "WOW", tmp_path)
    monkeypatch.setattr(shipper, "LOG", tmp_path / "wow-stats.log")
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
    # 100 + 20 (pet) + 30 - 10 overkill + 200 + 25 + 25 + 25 - 5: the grouped player's 500 is not ours, a
    # SWING_DAMAGE_LANDED is its SWING_DAMAGE again, Soul Link onto the own pet and the absorb are no damage.
    assert (chain["damage"], chain["damage_pet"], chain["overkill"], chain["damage_taken"]) == (410, 20, 15, 15)
    assert chain["hits"] == 7 and chain["kills"] == 2 and chain["kill_npcs"] == [[299, 2]]
    assert "unparsed" not in chain and "layout" not in chain
    # The wolves' levels, weighted by the damage each took: 38 for 100 + 20 (the pet's swing, its LANDED
    # line) + 20, 37 for 270; the player's own parameters (32, an item level) are never one.
    assert (chain["target_level"], chain["target_level_min"], chain["target_level_max"]) == (37.3, 37, 38)
    assert (bear["target_level"], bear["target_level_min"], bear["target_level_max"]) == (39, 39, 39)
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
    write(path, HEAD + CHAIN[:HALF])
    assert run(shipper, state) == []
    state = json.loads(json.dumps(state))  # through state.json
    assert "Creature-0-1-2-3-299-0000000002" in json.dumps(state)  # creature GUIDs stay on the PC
    write(path, CHAIN[HALF:] + BEAR_FIGHT, "a")
    first = run(shipper, state)
    assert first == whole[:1]  # the bear's fight is still open
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 300)
    assert run(shipper, state) == whole[1:]  # nothing new, the clock closes it
    assert run(shipper, state) == []


def test_lines_written_after_the_idle_clock_sent_the_fight(shipper, logs, monkeypatch):
    """The idle clock sent a fight, then the client wrote the rest of it (it
    writes the log late): the fight reopens and goes again, whole, under the
    same id, never as a second fight. A full read of the file later sends
    that same whole fight under that id: the server keeps one copy."""
    path = logs / "WoWCombatLog.txt"
    write(path, HEAD + CHAIN + BEAR_FIGHT)
    whole = run(shipper, {})
    monkeypatch.setattr(shipper, "FIGHT_IDLE_S", 0)  # every run's end is minutes after the last line
    path.unlink()
    state = {}
    write(path, HEAD + CHAIN[:HALF])
    part, = run(shipper, state)
    assert part["source_id"] == whole[0]["source_id"] and part["damage"] < whole[0]["damage"]
    assert part["rev"] < whole[0]["rev"]  # the server keeps the highest rev of an id
    assert run(shipper, state) == []  # sent once, kept for what may come
    write(path, CHAIN[HALF:] + BEAR_FIGHT, "a")
    assert run(shipper, state) == whole  # the chain again, whole; the bear's, closed by the clock
    assert run(shipper, {}) == whole  # a full read: the same ids, the same content


def test_a_pet_that_opens_the_fight_before_the_player_is_named(shipper, logs):
    """Several characters on the account: until a line flags the player, the
    log's character is unknown. A pet's first hit still opens the fight,
    which is the character's the next line names."""
    write(logs / "WoWCombatLog.txt", HEAD + [*both(10, PET, WOLF1, 20), spell(11, ME, WOLF1, 100), died(11, WOLF1)])
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo", "Otherchar-Demo"}, None, {}, out)
        fights = [e for e in map(json.loads, buf.getvalue().splitlines()) if e["feed"] == "wow-fight"]
    assert [(f["char"], f["damage"], f["damage_pet"], f["duration_s"], f["kills"]) for f in fights] == \
        [("Testchar-Demo", 120, 20, 1, 1)]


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


def test_the_layout_is_the_one_the_log_declares(shipper):
    """Only a layout seen in a real log is read: COMBAT_LOG_VERSION 22 with
    advanced logging on. A line short of its columns doesn't read."""
    def cols(line):
        return next(csv.reader([line.split("  ", 1)[1].partition(",")[2]]))

    assert shipper.cl_layout(cols(f"{at(0)}{VERSION}")) == 19
    off = f"{at(0)}COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,0,BUILD_VERSION,1.60.1,PROJECT_ID,18"
    classic = f"{at(0)}COMBAT_LOG_VERSION,9,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.15.8,PROJECT_ID,2"
    assert shipper.cl_layout(cols(off)) is None and shipper.cl_layout(cols(classic)) is None
    hit = cols(spell(10, ME, WOLF1, 393))
    assert len(hit) == 41 and shipper.cl_damage("SPELL_DAMAGE", hit, 19) == (393, 0, WOLF1.split(",")[0], 38)
    melee = cols(swing(10, WOLF1, ME, 46))
    assert len(melee) == 37 and shipper.cl_damage("SWING_DAMAGE", melee, 19) == (46, 0, WOLF1.split(",")[0], 38)
    assert shipper.cl_damage("SPELL_DAMAGE", hit[:-1], 19) is None
    assert shipper.cl_damage("SPELL_DAMAGE", hit, None) is None


def test_a_log_whose_damage_doesnt_read_says_so(shipper, logs):
    """A layout not known (here advanced logging off): the fight the player
    fought still goes, its time and kills, without damage numbers and with
    the count of lines that didn't read; the run's log says why."""
    old = [f"{at(0)}COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,0,BUILD_VERSION,1.60.1,PROJECT_ID,18",
           f'{at(10)}SPELL_DAMAGE,{ME},{WOLF1},589,"Fixture Spell",0x20,120,0,32,0,0,0,nil,nil,nil',
           f"{at(11)}SWING_DAMAGE,{WOLF1},{ME},7,0,1,0,0,0,nil,nil,nil", died(12, WOLF1)]
    write(logs / "WoWCombatLog.txt", old)
    fight, = run(shipper, {})
    assert (fight["hits"], fight["kills"], fight["unparsed"], fight["duration_s"]) == (1, 1, 2, 1)
    assert not {"damage", "damage_taken", "dps_active", "dps_fight", "target_level"} & set(fight)
    assert fight["layout"] == "22,ADVANCED_LOG_ENABLED,0"  # the server's coverage turns it into the fix
    said = (logs.parent / "wow-stats.log").read_text()
    assert "2 of the 2 damage lines" in said and "Advanced Combat Logging" in said


# The combat log writes a player as the character-folder key and the realm,
# every part joined by a hyphen ("First-Surname-Realm-Region" on Forever,
# 2026-11-28): cut at the first hyphen, the owner's fights went to the first
# name alone, a key no other feed has, and the character read 0 fights.
def test_every_combat_log_event_carries_the_folder_key(shipper, logs):
    neighbour = 'Player-9999-0DDDDDDD,"Nearby-Gamma-Homerealm-EU",0x548,0x0'
    write(logs / "WoWCombatLog.txt", [*LOG, spell(200, neighbour, WOLF3, 7)])
    out, buf = shipper.Out(dry=True), io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo", "Otherchar-Demo"}, None, {}, out)
    sent = [json.loads(x) for x in buf.getvalue().splitlines()]
    assert {e["feed"] for e in sent} >= {"wow-fight", "wow-combatlog", "wow-player"}
    # The lines before the owner's first one (the header, the zone) wait for
    # it and carry its key too (ledger A1b).
    assert {e.get("char") for e in sent} == {"Testchar-Demo"}
    # A player of the account's realm by name; one of another realm can't be
    # told from it, so never sent.
    assert {e["player"] for e in sent if e["feed"] == "wow-player"} == {"Nearby-Gamma"}


@pytest.mark.parametrize(("name", "realm", "key"), [
    ("Testchar-Demo-Homerealm-EU", None, ("Testchar-Demo", "Homerealm-EU")),  # a known key, the realm learned
    ("Testchar Demo-Homerealm", None, ("Testchar-Demo", "Homerealm")),  # the space form other clients write
    ("Strangerfoo Beta-Farrealm", None, ("Strangerfoo-Beta", "Farrealm")),
    ("Arrow", None, ("Arrow", None)),
    ("Testchar-Demo", None, ("Testchar-Demo", None)),
    ("Strangerfoo-Beta-Homerealm-EU", "Homerealm-EU", ("Strangerfoo-Beta", "Homerealm-EU")),  # the realm known
    # Never guessed: which hyphen ends the name is unknown, and a realm is never sent.
    ("Strangerfoo-Beta-Farrealm-EU", "Homerealm-EU", (None, None)),
    ("Strangerfoo-Beta-Homerealm-EU", None, (None, None)),
    ("Testchar-Demox-Homerealm-EU", None, (None, None)),  # a key's prefix is not that key
])
def test_a_combat_log_name_to_its_key(shipper, name, realm, key):
    assert shipper.cl_player(name, {"Testchar-Demo"}, realm) == key


def test_the_lines_before_the_owners_first_line_are_the_owners(shipper, logs):
    """Two characters on the account: a log segment's first lines (its
    header, the zone, a stranger's buff) come before any line flagged as the
    player's own. They are the owner's log all the same (ledger A1b: 215
    lines over 112 s of a login on the owner's data read as nobody's)."""
    buff = f'{at(5)}SPELL_AURA_APPLIED,{STRANGER},{STRANGER},1243,"Fixture Buff",0x2,BUFF'
    write(logs / "WoWCombatLog.txt", HEAD + [buff] + CHAIN)
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo", "Otheralt-Demo"}, None, {}, out)
    lines = [e for e in map(json.loads, buf.getvalue().splitlines()) if e["feed"] == "wow-combatlog"]
    assert len(lines) == len(HEAD) + 1 + len(CHAIN)
    assert {e.get("char") for e in lines} == {"Testchar-Demo"}
    times = [e["_time"] for e in lines]
    assert times == sorted(times)


def test_a_segment_with_no_line_of_the_owners_stays_nobodys(shipper, logs):
    write(logs / "WoWCombatLog.txt", HEAD + THEIRS)
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo", "Otheralt-Demo"}, None, {}, out)
    lines = [e for e in map(json.loads, buf.getvalue().splitlines()) if e["feed"] == "wow-combatlog"]
    assert len(lines) == len(HEAD) + len(THEIRS) and {e.get("char") for e in lines} == {None}
