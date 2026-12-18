"""Who you grouped with, from ForeverDB_Helper's journal (owner, 2026-11-24:
"seeing who I grouped with is kinda important").

tests/data/foreverdb/ForeverDB_Helper.lua: a made-up ForeverDBHelperDB in the
shape ForeverDB_Helper 1.7.4 to 1.9.0 write (schema 1; Journal.lua
captureGroup: one `player` entry per groupmate per day, the journal keyed by
first name and realm). Every name is invented; the guilds, realm and the
private note are there on purpose and must never leave the shipper: only
whether a groupmate was in the character's guild does.
"""

import contextlib
import io
import json
import shutil
from pathlib import Path

from wow_forever_coach import ingest, otherplayers

DATA = Path(__file__).parent / "data" / "foreverdb"
ROSTER = {"Testpriest-Fixture": {}, "Testhunter-Fixture": {}}


def account(tmp_path, bak=False) -> Path:
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    shutil.copy(DATA / "ForeverDB_Helper.lua", acct / "SavedVariables" / "ForeverDB_Helper.lua")
    if bak:
        shutil.copy(DATA / "ForeverDB_Helper.lua", acct / "SavedVariables" / "ForeverDB_Helper.lua.bak")
    return acct


def run(shipper, acct, state, roster=ROSTER) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_foreverdb_groups(acct, roster, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_groupmates_as_wow_player(shipper, tmp_path):
    sent = run(shipper, account(tmp_path, bak=True), {})
    assert [(e["player"], e["context"]) for e in sent] == [("Strangerfoo-Madeup", "grouped"),
                                                          ("Strangerbar-Madeup", "dungeon"),
                                                          ("Strangerlow-Madeup", "dungeon")]
    foo, bar, low = sent
    assert foo == {"_time": "2026-11-24T14:07:43.000Z", "feed": "wow-player", "char": "Testpriest-Fixture",
                   "source_id": "player:foreverdb-helper:Strangerfoo-Madeup:1795529263",
                   "_msg": "grouped Strangerfoo-Madeup in Stranglethorn Vale", "player": "Strangerfoo-Madeup",
                   "context": "grouped", "source": "foreverdb-helper", "zone": "Stranglethorn Vale", "level": 32,
                   "class": "Rogue", "race": "Human", "role": "damage", "guildmate": True}
    assert bar["dungeon"] == "The Deadmines" and bar["role"] == "healer" and bar["level"] == 19
    # No guild in the entry: the journal can't tell, so nothing is said.
    assert "guildmate" not in bar
    # Level 0 is a unit the game hadn't loaded: no level. Another guild: not a guildmate.
    assert "level" not in low and low["class"] == "Warrior" and low["guildmate"] is False
    for e in sent:
        assert set(e) <= shipper.EVENT_BASE | shipper.PLAYER_KEYS
    text = json.dumps(sent)
    # Never the realm, guild, map, group size, the journal's other entries or an own alt.
    for never in ("Made Up Guild", "Member", "Otherrealm", "1434", "groupSize", "Strangerqux", "Strangerzed", "Testhunter"):
        assert never not in text


def test_sent_once(shipper, tmp_path):
    acct, state = account(tmp_path), {}
    assert len(run(shipper, acct, state)) == 3
    assert run(shipper, acct, state) == []


def test_journal_of_an_ambiguous_first_name_is_skipped(shipper, tmp_path):
    roster = {"Testpriest-Fixture": {}, "Testpriest-Other": {}}
    assert run(shipper, account(tmp_path), {}, roster) == []


def test_ingest_keeps_what_was_sent(shipper, tmp_path):
    bar = run(shipper, account(tmp_path), {})[1]
    assert otherplayers.allowed({**bar, "guild": "Made Up Guild", "player_realm": "Otherrealm"}) == bar
    stored = ingest.screen(bar)
    assert stored["role"] == "healer" and stored["context"] == "dungeon"


def test_archived_and_optional(shipper, tmp_path):
    assert shipper.ARCHIVED_SOURCES.match("Account/ACCT/SavedVariables/ForeverDB_Helper.lua")
    assert shipper.ARCHIVED_SOURCES.match("Account/ACCT/SavedVariables/ForeverDB_Helper.lua.bak")
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    assert run(shipper, acct, {}) == []


def test_own_guild_as_the_journal_dates_it(shipper):
    """The character's guild at a groupmate's time: the journal's guild
    entries, else its snapshot; unknown before an oldest entry that is a change."""
    lay = shipper.FDBH_LAYOUTS[1]
    book = {"snap": {"guild": {"guild": "Guild B"}},
            "entries": {1: {"k": "guild", "t": 100, "what": "join", "guild": "Guild A"},
                        2: {"k": "guild", "t": 200, "what": "leave", "guild": "Guild A"},
                        3: {"k": "guild", "t": 300, "what": "join", "guild": "Guild B"}}}
    assert [shipper._own_guild(book, t, lay) for t in (50, 150, 250, 350)] == ["", "Guild A", "", "Guild B"]
    book["entries"] = {1: {"k": "guild", "t": 100, "what": "change", "guild": "Guild B"}}
    assert [shipper._own_guild(book, t, lay) for t in (50, 150)] == [None, "Guild B"]
    assert shipper._own_guild({"entries": {}}, 50, lay) is None  # no snapshot: unknown
    mate = {"guild": "Guild B"}
    assert shipper._guildmate(mate, book, 150, lay) is True and shipper._guildmate(mate, book, 50, lay) is None
    assert shipper._guildmate({}, book, 150, lay) is None
    # Out of a guild, as the journal says it a second at most logins: no answer.
    assert shipper._guildmate({"guild": "Guild A"}, {"entries": {}, "snap": {"guild": {"guild": ""}}}, 50, lay) is None


def logged(shipper, monkeypatch) -> list[str]:
    lines: list[str] = []
    monkeypatch.setattr(shipper, "log", lambda *a: lines.append(" ".join(map(str, a))))
    return lines


def test_known_layout_is_quiet(shipper, tmp_path, monkeypatch):
    lines = logged(shipper, monkeypatch)
    run(shipper, account(tmp_path, bak=True), {})
    assert lines == []


def test_a_layout_not_known_is_said_once(shipper, tmp_path, monkeypatch):
    """A helper that changes its schema, or stops writing a groupmate's
    class, reads for nothing new and says so in the log once a run."""
    lines = logged(shipper, monkeypatch)
    acct = account(tmp_path)
    sv = acct / "SavedVariables" / "ForeverDB_Helper.lua"
    sv.write_text(sv.read_text().replace('["schema"] = 1', '["schema"] = 2'))
    assert run(shipper, acct, {}) == []
    assert len(lines) == 1 and "layout not recognised (schema 2" in lines[0]
    lines.clear()
    text = (DATA / "ForeverDB_Helper.lua").read_text()
    sv.write_text(text.replace('["class"]', '["klass"]'))
    run(shipper, acct, {})
    assert lines == ["ForeverDB_Helper journal: 2 journals read, 5 groupmates, 5 without class: "
                     "layout not recognised (no groupmate has a class); update the shipper"]
