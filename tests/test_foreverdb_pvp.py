"""The PvP rank from ForeverDB's armory snapshot (owner, 2026-11-24): rank
gear held is no longer a long shot.

tests/data/foreverdb/ForeverDB.lua: a made-up ForeverDB_DB in the shape the
Forever client wrote with ForeverDB 0.75.1 (a client without UnitPVPRank: no
`rank`, `renown` 0, `dk` -64), plus one character on a client that has the
rank. Every name is invented; the guild roster is filled on purpose and must
never leave the shipper.
"""

import contextlib
import io
import json
import shutil
from pathlib import Path

from wow_forever_coach import ingest
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables

DATA = Path(__file__).parent / "data" / "foreverdb"
ROSTER = {"Testpriest-Fixture": {}, "Testhunter-Fixture": {}}


def account(tmp_path) -> Path:
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    shutil.copy(DATA / "ForeverDB.lua", acct / "SavedVariables" / "ForeverDB.lua")
    return acct


def run(shipper, acct, state) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_foreverdb(acct, ROSTER, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_the_rank_and_the_forever_track(shipper, tmp_path):
    got = shipper.foreverdb_pvp(account(tmp_path))
    # No UnitPVPRank in the client: the rank is the Renown track; dk is no count.
    assert got["Testpriest-Fixture"] == {"pvp_rank": 0, "rank_from": "renown", "renown": 0, "foreverdb_hk": 0,
                                         "honor_points": 0, "at": 1795519161}
    assert got["Testhunter-Fixture"] == {"pvp_rank": 3, "rank_from": "rank", "renown": 2, "highest_rank": 3,
                                         "foreverdb_hk": 212, "honor_points": 4100, "at": 1795600000}


def test_events_roster_only_allowlisted_and_sent_once(shipper, tmp_path):
    acct, state = account(tmp_path), {}
    sent = run(shipper, acct, state)
    assert sorted(e["char"] for e in sent) == ["Testhunter-Fixture", "Testpriest-Fixture"]
    hunter = next(e for e in sent if e["char"] == "Testhunter-Fixture")
    assert hunter["feed"] == "wow-foreverdb" and hunter["kind"] == "pvp" and hunter["source"] == "foreverdb"
    assert hunter["pvp_rank"] == 3 and hunter["_time"] == "2026-11-25T09:46:40.000Z"
    assert set(hunter) <= shipper.EVENT_BASE | shipper.FDB_KEYS
    text = json.dumps(sent)
    for never in ("Made Up Guild", "Strangerfoo", "Strangerbar", "Sergeant", "Warsong", "dk"):
        assert never not in text
    assert run(shipper, acct, state) == []  # unchanged: nothing again
    # /ingest stores it as sent.
    stored = ingest.screen(hunter)
    assert stored["pvp_rank"] == 3 and stored["feed"] == "wow-foreverdb"


def test_foreverdb_is_archived(shipper):
    assert shipper.ARCHIVED_SOURCES.match("Account/ACCT/SavedVariables/ForeverDB.lua")


def test_no_file_no_event(shipper, tmp_path):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    assert shipper.foreverdb_pvp(acct) == {} and run(shipper, acct, {}) == []


def rows(rank=None, hk=None):
    out = []
    if hk is not None:
        out.append({"feed": "wow-altoholic", "kind": "stats", "_time": "2026-11-21T10:00:00Z", "honorable_kills": str(hk)})
    if rank is not None:
        out += [{"feed": "wow-foreverdb", "kind": "pvp", "_time": "2026-11-20T10:00:00Z", "pvp_rank": "1"},
                {"feed": "wow-foreverdb", "kind": "pvp", "_time": "2026-11-22T10:00:00Z", "pvp_rank": str(rank)}]
    return out


def test_standings_take_the_newest_foreverdb_rank():
    assert gearsheets.standings_of(rows(rank=3, hk=0))[1] == 3  # the game's number wins over the kill count
    assert gearsheets.standings_of(rows(hk=0))[1] == 0
    assert gearsheets.standings_of(rows(hk=12))[1] is None
    assert gearsheets.standings_of(rows(rank=0, hk=12))[1] == 0


def who(rank):
    # PvP rewards counted (the toggle on): off, a rank source is no source at all.
    return gearsources.Who(cls="PRIEST", level=33, side=2, race_id=8, professions={}, done=set(), zone=None, pvp_rank=rank,
                           pvp=True)


def test_rank_gear_held_is_some_effort_else_says_what_is_missing():
    ref = gearrefdata.reference()
    for rank, effort, words in (
            (3, geartables.SOME, "PvP: rank 3 reward (you hold rank 3)"),
            (1, geartables.LONG_SHOT, "PvP: rank 3 reward (rank 3 needed, you're rank 1)"),
            (0, geartables.LONG_SHOT, "PvP: rank 3 reward (rank 3 needed, you have no PvP rank)"),
            (None, geartables.LONG_SHOT, "PvP: rank 3 reward (your PvP rank isn't recorded yet)")):
        s = gearsources._source(ref, {"kind": "pvp", "rank": 3}, who(rank), {})
        assert gearsources.source_effort(s) == effort
        assert gearbis.source_text(s) == words
    assert gearsources._source(ref, {"kind": "pvp", "rank": 3}, gearsources.Who(cls="PRIEST", level=33, side=2, race_id=8,
                                                                                professions={}, done=set(), zone=None), {}) is None


def test_its_kill_count_is_never_called_the_lifetime_one(shipper, tmp_path):
    """ForeverDB's `hk` (GetPVPLifetimeStats at its snapshot) read 0 at a
    logout where Altoholic's lifetime count read 2, and went 0, 0, 0, 1, 0,
    2, 0, 2, 0 over 9 rows of one real archive: never sent under Altoholic's
    name, `honorable_kills`, the lifetime count (A12a)."""
    sent = run(shipper, account(tmp_path), {})
    hunter = next(e for e in sent if e["char"] == "Testhunter-Fixture")
    assert "honorable_kills" not in hunter and hunter["foreverdb_hk"] == 212
    assert "honorable_kills" not in shipper.FDB_KEYS


def logout(tmp_path, at: int, hk: int, dk: int, level: int, legacy: str, honor: int = 12) -> Path:
    """An account whose ForeverDB.lua holds one logout snapshot, written by hand."""
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(f'''ForeverDB_DB = {{
["armory"] = {{ ["Player-6945-00000009"] = {{
["name"] = "Testpriest", ["surname"] = "Fixture", ["level"] = {level}, ["reason"] = "logout", ["time"] = {at}, ["v"] = 1,
["gear"] = {{ [16] = {{ ["link"] = "|cff1eff00|Hitem:900016::::::::{level}:::::|h[Made Up Staff]|h|r", ["ilvl"] = 40 }} }},
["legacy"] = {{ ["track"] = {{ ["level"] = 3 }}, ["challenges"] = {{ 1, 2 }}, {legacy} }},
["pvp"] = {{ ["dk"] = {dk}, ["hk"] = {hk}, ["honorPoints"] = {honor}, ["renown"] = 0 }},
}} }} }}
''')
    return acct


WHOLE = '["points"] = { ["have"] = 2, ["spent"] = 2, ["max"] = 9 }, ["perks"] = { { 1, 1, 1 } }'


def test_a_partial_logout_snapshot_sends_no_kill_count_and_no_level(shipper, tmp_path):
    """At logout the game has often dropped part of the player's data before
    the addon reads it: the Legacy trees are gone (no `points`, no `perks`),
    GetPVPLifetimeStats answers 0 kills and the level can read one low. On
    one real archive 22 of 34 logout snapshots are such, and the stored kill
    count went 0, 0, 0, 1, 0, 2, 0, 2, 0, 2, 0. A whole snapshot sends the
    count; a partial one sends none (unknown, never 0) and is marked."""
    state, sent = {}, []
    for at, hk, dk, level, legacy in ((1795600000, 2, 0, 42, WHOLE), (1795600900, 0, 101, 41, ""),
                                      (1795601800, 2, 0, 42, WHOLE), (1795602700, 0, -29, 42, "")):
        acct = logout(tmp_path, at, hk, dk, level, legacy)
        got = shipper.foreverdb_pvp(acct)["Testpriest-Fixture"]
        assert (got.get("foreverdb_hk"), got.get("partial")) == ((None, "logout") if not legacy else (2, None))
        gear_part, why = shipper._fdb_gear(shipper.read_sv(acct / "SavedVariables" / "ForeverDB.lua")
                                           ["ForeverDB_DB"]["armory"]["Player-6945-00000009"])
        assert why is None and gear_part["items"] == [[16, 900016, None, 40, {"bonus_ids": [], "name": "Made Up Staff"}]]
        assert (gear_part["level"], gear_part.get("partial")) == ((None, "logout") if not legacy else (42, None))
        sent += run(shipper, acct, state)
    # One reading, the whole one's: a partial logout with the same rank and honor is no news.
    assert [(e["_time"], e.get("foreverdb_hk"), e.get("partial")) for e in sent] == [("2026-11-25T09:46:40.000Z", 2, None)]
    # Honor earned and seen first by a partial snapshot is news: sent without a count, and marked.
    sent = run(shipper, logout(tmp_path, 1795603600, 0, 7, 42, "", honor=20), state)
    assert [(e["honor_points"], e.get("foreverdb_hk"), e["partial"]) for e in sent] == [(20, None, "logout")]
    assert set(sent[0]) <= shipper.EVENT_BASE | shipper.FDB_KEYS
    sent = run(shipper, logout(tmp_path, 1795604500, 3, 0, 42, WHOLE, honor=20), state)
    assert [(e["foreverdb_hk"], e.get("partial")) for e in sent] == [(3, None)]
