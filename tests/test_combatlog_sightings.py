"""The combat log's sightings of other players (wow-player), on the shape of
the owner's log of 30 Nov 2026: a player fights nearby for minutes (flags
0x518, an outsider), is invited (0x512, in the party) and stays grouped.

Two things were lost. The shipper kept one sighting per player and 10
minutes whatever the context, so a groupmate first seen as a stranger in
those 10 minutes was never sent as grouped: 73 party-flagged lines of one
player, no grouped row. And a shipper up to 0.13.5 cut every name at its
first hyphen. A log an older reader read gives its sightings again by
itself, once (owner, 2026-11-29: "it has to be automatic when files are
detected for my friends and myself"): whole names, groupmates grouped."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import time_machine

from tests.test_fight_detail import CHAR, HEAD, T0, aura, logs, run, write  # noqa: F401  (logs: the fixture)

WHO = 'Player-9999-0AAAAAAA,"Helper-Alpha-Homerealm-EU"'
STRANGER, MATE = WHO + ",0x518,0x80000000", WHO + ",0x512,0x80000000"
ID = f"player:combatlog:{CHAR}:Helper-Alpha:"


@pytest.fixture(autouse=True)
def the_day_of_the_log():
    """The shipper forgets the ids of sightings older than two days: the
    log's own hour, as when it is read while it is written."""
    with time_machine.travel(datetime.fromtimestamp(T0 + 3600, UTC), tick=False):
        yield


def buff(sec, unit):
    return aura(sec, unit, unit, 139, "Fixture Renew")


# 15:00 to 15:10: nearby, then invited. 15:10 to 15:20: in the party, then out of it again.
LINES = [buff(60, STRANGER), buff(120, STRANGER), buff(200, MATE), buff(260, MATE), buff(660, MATE),
         buff(700, STRANGER)]
SEEN = [("combat", f"{ID}{int(T0)}"), ("grouped", f"{ID}{int(T0)}:grouped"), ("grouped", f"{ID}{int(T0) + 600}")]


def sightings(events):
    assert all(e["char"] == CHAR and e["player"] == "Helper-Alpha" for e in events if e["feed"] == "wow-player")
    return [(e["context"], e["source_id"]) for e in events if e["feed"] == "wow-player"]


def older(state, known=()):
    """The state as a shipper up to 0.13.7 left it: the log read, no word of
    the sightings reader; `known`: the ids it sent in the last two days."""
    state = json.loads(json.dumps(state))
    for fs in state["cl"].values():
        fs.pop("seen", None)
    state["cl_players"] = {i: int(T0) for i in known}  # a 0.13.5 shipper's were under the first name: none of these
    return state


def test_a_stranger_invited_inside_ten_minutes_is_sent_as_grouped(shipper, logs):  # noqa: F811
    write(logs / "WoWCombatLog.txt", HEAD + LINES[:2])
    state: dict = {}
    assert sightings(run(shipper, state)) == SEEN[:1]
    # The invitation comes in a later run, inside the same 10 minutes: a second event, the first one stands.
    write(logs / "WoWCombatLog.txt", LINES[2:], "a")
    assert sightings(run(shipper, state)) == SEEN[1:]
    # Read in one go: the same three, and nothing for leaving the party inside a bucket that says grouped.
    assert sightings(run(shipper, {})) == SEEN


def test_a_log_an_older_shipper_read_gives_its_sightings_again_by_itself_once(shipper, logs):  # noqa: F811
    path = logs / "WoWCombatLog.txt"
    write(path, HEAD + LINES)
    state: dict = {}
    run(shipper, state)
    # 0.13.5 sent "Helper" under "Testchar": none of its ids is this reader's, every sighting comes whole.
    cut = older(state)
    again = run(shipper, cut)
    assert {e["feed"] for e in again} == {"wow-player"} and sightings(again) == SEEN  # no fight, no word of the run
    assert cut["cl"][path.name]["seen"] == shipper.PLAYER_READER
    assert run(shipper, cut) == []
    # 0.13.7 sent the whole names and lost the groupmate: only what it never sent goes.
    lost = older(state, known=[SEEN[0][1], SEEN[2][1]])
    assert sightings(run(shipper, lost)) == SEEN[1:2]
    assert run(shipper, lost) == []


def test_a_log_gone_from_the_logs_folder_is_read_again_from_its_kept_copy(shipper, logs):  # noqa: F811
    path = logs / "WoWCombatLog.txt"
    write(path, HEAD + LINES)
    state: dict = {}
    run(shipper, state, keep=True)
    path.unlink()
    gone = older(state)
    assert sightings(run(shipper, gone)) == SEEN and gone["cl"][path.name]["seen"] == shipper.PLAYER_READER
    assert run(shipper, gone) == []
    # Neither the log nor a copy: nothing to read, and it is asked again when a copy is there.
    (logs.parent / "archive" / "combatlog" / "WoWCombatLog.txt.gz").unlink()
    nothing = older(state)
    assert run(shipper, nothing) == [] and "seen" not in nothing["cl"][path.name]
