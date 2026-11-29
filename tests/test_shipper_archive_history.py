"""What an upgrade owes, sent without anyone typing --backfill (2026-11-29).

A release that begins to read a file sends its state from then on. The
states it had before are in the archive's versions, and only `--backfill`
read those: ForeverDB's talent builds and worn gear from before the reader
arrived never went. The first run of the release reads the archive for that
one step (archive_history), once, a bounded slice a run, and sends nothing
this PC already sent. Made-up characters and files under tmp_path only."""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import os
import shutil

import pytest

from tests.test_foreverdb_armory import CHAR, NEW, OLD, T0, lua

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="no git")


@pytest.fixture
def pc(shipper, tmp_path, monkeypatch):
    """A PC whose archive holds three versions of ForeverDB's file (a build,
    the same build captured again, a respec) and a version that changed
    another file only. Returns the current WTF tree."""
    wow, arch = tmp_path / "wow", tmp_path / "arch"
    for name, value in (("WOW", wow), ("ARCHIVE", arch), ("REPO", arch / "wtf"), ("SENT", arch / "sent"),
                        ("SPOOL", arch / "spool"), ("LOG", tmp_path / "log")):
        monkeypatch.setattr(shipper, name, value)
    acct = wow / "WTF" / "Account" / "ACCT"
    own = acct / "Realm" / CHAR / "SavedVariables"
    own.mkdir(parents=True)
    (own / "Polestar_Recorder.lua").write_text('PolestarRecorderCharDB = {\n["id"] = "aaaa",\n}\n')
    (acct / "SavedVariables").mkdir()
    fdb, other = acct / "SavedVariables" / "ForeverDB.lua", acct / "SavedVariables" / "Questie.lua"
    for day, text in enumerate([lua(OLD, T0), lua(OLD, T0 + 900), None, lua(NEW, T0 + 7000)]):
        if text is None:
            other.write_text("QuestieConfig = {}\n")
        else:
            fdb.write_text(text, encoding="utf-8")
            os.utime(fdb, (T0 + 3600 * (day + 1), T0 + 3600 * (day + 1)))
        assert shipper.archive()
    return wow / "WTF"


def run(shipper, state, tree, budget) -> tuple[list[dict], int]:
    """One upgrade: the normal pass on the current files, then the archive's
    history, a run at a time until it is done. (its events, the runs it took)."""
    out = shipper.Out(dry=True)
    out.watch = shipper.ARCHIVE_HISTORY[2]
    buf = io.StringIO()
    runs = 0
    with contextlib.redirect_stdout(buf):
        shipper.extract_tree(tree, state, out)
        while shipper.archive_due(state):
            shipper.archive_history(state, out, budget)
            runs += 1
    evs = [json.loads(x) for x in buf.getvalue().splitlines()]
    return [e for e in evs if e["feed"] == "wow-foreverdb"], runs


@pytest.mark.parametrize("budget, runs", [(60.0, 1), (-1.0, 3)])
def test_the_upgrade_sends_the_archives_history_once(shipper, pc, budget, runs):
    """The normal pass sends today's build and gear. The history adds what
    the file held before: the first build and the gear as first seen, at
    ForeverDB's own times. The same build captured again is no event, the
    respec is today's and isn't sent twice, and the version that changed
    another file isn't read. With no time left it reads one version a run
    and ends with the same events."""
    state: dict = {}
    evs, took = run(shipper, state, pc, budget)
    assert [(e["kind"], e.get("talents"), e["_time"][:19]) for e in evs] == [
        ("talents", NEW, "2026-11-27T09:54:48"), ("gear", None, "2026-11-27T09:55:48"),  # the current files
        ("talents", OLD, "2026-11-27T07:58:08"), ("gear", None, "2026-11-27T07:59:08")]  # the archive's
    assert len({e["source_id"] for e in evs}) == 4 and {e["char"] for e in evs} == {CHAR}
    assert took == runs and state["archive_history"] == {"level": shipper.ARCHIVE_LEVEL, "read": 3, "sent": 2}
    live = dict(state["foreverdb_armory"])
    again, took = run(shipper, state, pc, budget)  # the next run: nothing owed, nothing read
    assert (again, took) == ([], 0) and state["foreverdb_armory"] == live


def test_what_this_pc_already_sent_is_not_sent_again(shipper, pc):
    """A PC that had the reader for a while: what it sent is in sent/, what
    it has yet to send in the spool. Neither goes again."""
    first, _ = run(shipper, {}, pc, 60.0)
    talents, gear = (json.dumps(e, separators=(",", ":")).encode() for e in first[2:])
    shipper.SENT.mkdir(parents=True)
    (shipper.SENT / "20261127T080000000000Z.ndjson.gz").write_bytes(gzip.compress(talents + b"\n"))
    state: dict = {}
    evs, _ = run(shipper, state, pc, 60.0)
    assert [e["source_id"] for e in evs[2:]] == [first[3]["source_id"]]
    shipper.SPOOL.mkdir(parents=True)
    (shipper.SPOOL / "20261127T090000000000Z.ndjson").write_bytes(gear + b"\n")
    state = {}
    evs, _ = run(shipper, state, pc, 60.0)
    assert len(evs) == 2 and state["archive_history"] == {"level": shipper.ARCHIVE_LEVEL, "read": 3, "sent": 0}


def test_without_an_archive_nothing_is_read_and_it_is_asked_again(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "REPO", tmp_path / "none")
    state: dict = {}
    shipper.archive_history(state, shipper.Out(dry=True))
    assert state == {} and shipper.archive_due(state)
