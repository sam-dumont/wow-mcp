"""The archive's history goes by itself (owner, 2026-11-29: "it has to be
automatic when files are detected for my friends and myself").

A reader sends a file's state from the day it first runs on a PC. The
states the file had before are in the archive's versions, and only
`--backfill` read those. Now each reader that can read them has a revision
(ARCHIVE_READERS), the state keeps the revision that last walked this PC's
archive, and a reader that is new here or whose revision rose gets its
history walked (archive_history): a bounded slice a run, nothing this PC
already sent, and a git that fails or hangs is never taken for "done".
Made-up characters and files under tmp_path only."""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import os
import shutil
import subprocess

import pytest

from tests.test_foreverdb_armory import CHAR, NEW, OLD, T0, lua
from wowstats.analysis import state as history

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="no git")
DAY = 86400.0
NOW = T0 + 30 * DAY


def a_pc(shipper, tmp_path, monkeypatch, versions):
    """A PC whose archive holds these versions of ForeverDB's file, one a
    run (None: a run that changed another file only). Its current WTF tree."""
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
    for day, text in enumerate(versions):
        if text is None:
            other.write_text("QuestieConfig = {}\n")
        else:
            fdb.write_text(text, encoding="utf-8")
            os.utime(fdb, (T0 + 3600 * (day + 1), T0 + 3600 * (day + 1)))
        assert shipper.archive()
    return wow / "WTF"


@pytest.fixture
def pc(shipper, tmp_path, monkeypatch):
    """Three versions of ForeverDB's file (a build, the same build captured
    again, a respec) and a version that changed another file only."""
    return a_pc(shipper, tmp_path, monkeypatch, [lua(OLD, T0), lua(OLD, T0 + 900), None, lua(NEW, T0 + 7000)])


class Runs:
    """The runs of one PC: the normal pass on the current files once, then
    the archive's history a run at a time, each at its own clock."""

    def __init__(self, shipper, tree, state=None):
        self.shipper, self.state, self.buf = shipper, {} if state is None else state, io.StringIO()
        self.out = shipper.Out(dry=True)
        self.out.watch = tuple(p for name in shipper.archive_due(self.state, NOW)
                               for p in shipper.ARCHIVE_READERS[name][2])
        with contextlib.redirect_stdout(self.buf):
            shipper.extract_tree(tree, self.state, self.out)
        self.live = self.events()

    def events(self) -> list[dict]:
        evs = [json.loads(x) for x in self.buf.getvalue().splitlines()]
        self.buf.seek(0)
        self.buf.truncate()
        return [e for e in evs if e["feed"] == "wow-foreverdb"]

    def history(self, budget=60.0, now=NOW) -> list[dict]:
        with contextlib.redirect_stdout(self.buf):
            self.shipper.archive_history(self.state, self.out, budget, now)
        return self.events()

    def until_done(self, budget=60.0) -> tuple[list[dict], int]:
        evs, runs = [], 0
        while self.shipper.archive_due(self.state, NOW):
            evs, runs = evs + self.history(budget), runs + 1
        return evs, runs


class Git:
    """The git calls made while it is there, each with the time it was
    given, and made to fail or hang when asked."""

    def __init__(self, monkeypatch):
        self.real, self.calls, self.log_fails, self.hangs_from = subprocess.run, [], False, None
        monkeypatch.setattr(subprocess, "run", self.run)

    def run(self, cmd, **kw):
        if cmd[0] != "git":
            return self.real(cmd, **kw)
        self.calls.append((cmd[3], kw.get("timeout")))
        if cmd[3] == "log" and self.log_fails:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: bad object HEAD")
        if self.hangs_from is not None and sum(verb == "ls-tree" for verb, _ in self.calls) >= self.hangs_from:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return self.real(cmd, **kw)


def seen(evs) -> list[tuple]:
    return [(e["kind"], e.get("talents"), e["_time"][:19]) for e in evs]


FIRST = [("talents", OLD, "2026-11-27T07:58:08"), ("gear", None, "2026-11-27T07:59:08")]
TODAY = [("talents", NEW, "2026-11-27T09:54:48"), ("gear", None, "2026-11-27T09:55:48")]


@pytest.mark.parametrize("budget, runs", [(60.0, 1), (-1.0, 3)])
def test_a_pc_that_never_walked_its_archive_gets_the_history_by_itself(shipper, pc, monkeypatch, budget, runs):
    """No mark: every reader is owed. The normal pass sends today's build
    and gear; the history adds what the file held before, at ForeverDB's own
    times. The same build captured again is no event, the respec is today's
    and isn't sent twice, and the version that changed another file isn't
    read. With no time left it reads one version a run and ends alike.
    Every git call of it has a time limit. Then nothing is owed."""
    pc_runs = Runs(shipper, pc)
    assert seen(pc_runs.live) == TODAY and set(shipper.archive_due({}, NOW)) == set(shipper.ARCHIVE_READERS)
    git = Git(monkeypatch)
    evs, took = pc_runs.until_done(budget)
    assert seen(evs) == FIRST and took == runs and {e["char"] for e in evs} == {CHAR}
    assert {verb for verb, _ in git.calls} == {"rev-parse", "log", "ls-tree", "show"}
    assert all(limit is not None and 0 < limit <= shipper.ARCHIVE_GIT_S for _, limit in git.calls)
    mark = pc_runs.state["archive_history"]
    assert mark == {"readers": {name: r[0] for name, r in shipper.ARCHIVE_READERS.items()},
                    "last": {"at": NOW, "read": 3, "sent": {"foreverdb-armory": 2}}}
    git.calls.clear()
    assert pc_runs.history() == [] and git.calls == [] and pc_runs.state["archive_history"] == mark


def test_what_this_pc_already_sent_is_not_sent_again(shipper, pc, monkeypatch):
    """What a PC sent is in sent/, what it has yet to send in the spool,
    and an older shipper may have named the kind otherwise: none of it goes
    again. A PC whose sent/ was emptied sends the same ids again, which the
    server keeps once."""
    first, _ = Runs(shipper, pc).until_done()
    again, _ = Runs(shipper, pc).until_done()
    assert [json.dumps(e, sort_keys=True) for e in again] == [json.dumps(e, sort_keys=True) for e in first]
    talents, gear = first
    shipper.SENT.mkdir(parents=True)
    (shipper.SENT / "20261127T080000000000Z.ndjson.gz").write_bytes(
        gzip.compress(json.dumps(talents, separators=(",", ":")).encode() + b"\n"))
    assert [e["source_id"] for e in Runs(shipper, pc).until_done()[0]] == [gear["source_id"]]
    rev, files, ids, _ = shipper.ARCHIVE_READERS["foreverdb-armory"]
    monkeypatch.setitem(shipper.ARCHIVE_READERS, "foreverdb-armory", (rev, files, ids, {"foreverdb:gear:": "fdb:worn:"}))
    shipper.SPOOL.mkdir(parents=True)
    then = {**gear, "source_id": gear["source_id"].replace("foreverdb:gear:", "fdb:worn:")}
    (shipper.SPOOL / "20261127T090000000000Z.ndjson").write_bytes(json.dumps(then, separators=(",", ":")).encode() + b"\n")
    pc_runs = Runs(shipper, pc)
    assert pc_runs.until_done()[0] == [] and pc_runs.state["archive_history"]["last"]["sent"] == {}


def test_a_git_read_that_fails_or_hangs_is_not_done_and_waits_a_day(shipper, pc, monkeypatch):
    """`git log` fails: nothing is marked done, the count and the error are
    in the mark and the summary, and for a day no run touches git. A day
    later git hangs on the second version: the call is cut, what the first
    version held is sent and kept. The day after, the cause is gone: the
    walk goes on from where it stopped and ends, nothing sent twice."""
    pc_runs, git = Runs(shipper, pc), Git(monkeypatch)
    git.log_fails = True
    assert pc_runs.history() == []
    mark = pc_runs.state["archive_history"]
    assert mark["readers"] == {} and mark["walk"]["read"] == 0
    assert mark["failed"] == {"n": 1, "error": mark["failed"]["error"], "at": NOW, "retry": NOW + DAY}
    assert "bad object" in mark["failed"]["error"]
    note = shipper.archive_note(pc_runs.state)
    assert "failed 1 times in a row" in note and "bad object" in note and "2026-12-28T07:58:08" in note
    git.calls.clear()
    assert shipper.archive_due(pc_runs.state, NOW + DAY - 60) == {}
    assert pc_runs.history(now=NOW + DAY - 60) == [] and git.calls == [] and pc_runs.state["archive_history"] == mark

    git.log_fails, git.hangs_from = False, 2
    assert seen(pc_runs.history(now=NOW + DAY)) == FIRST
    mark = pc_runs.state["archive_history"]
    assert (mark["failed"]["n"], mark["failed"]["retry"]) == (2, NOW + 2 * DAY) and "no answer in" in mark["failed"]["error"]
    assert mark["readers"] == {} and mark["walk"]["read"] == 1 and mark["walk"]["sent"] == {"foreverdb-armory": 2}

    git.hangs_from = None
    assert pc_runs.history(now=NOW + 2 * DAY) == []
    assert pc_runs.state["archive_history"] == {
        "readers": {name: r[0] for name, r in shipper.ARCHIVE_READERS.items()},
        "last": {"at": NOW + 2 * DAY, "read": 3, "sent": {"foreverdb-armory": 2}}}
    assert shipper.archive_note(pc_runs.state) == "" and shipper.archive_due(pc_runs.state, NOW + 2 * DAY) == {}


def test_a_new_reader_or_a_raised_revision_walks_its_own_history_alone(shipper, pc, monkeypatch):
    """A PC whose history is done. A release raises one reader's revision:
    that reader alone runs over the archive, and what the PC sent stays
    sent. A later release adds a reader of another file: only the versions
    of that file are read, by that reader alone."""
    first = Runs(shipper, pc)
    sent, _ = first.until_done()
    state = {"archive_history": first.state["archive_history"]}
    shipper.SENT.mkdir(parents=True)
    (shipper.SENT / "20261127T080000000000Z.ndjson.gz").write_bytes(
        gzip.compress("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in first.live + sent).encode()))
    steps, real = [], shipper.extract_tree
    monkeypatch.setattr(shipper, "extract_tree",
                        lambda *a, only=None, **kw: (steps.append(only), real(*a, only=only, **kw))[1])

    _, files, ids, old = shipper.ARCHIVE_READERS["foreverdb-armory"]
    monkeypatch.setitem(shipper.ARCHIVE_READERS, "foreverdb-armory", (2, files, ids, old))
    assert shipper.archive_due(state, NOW) == {"foreverdb-armory": 2}
    assert shipper.archive_history(state, shipper.Out(dry=True), 60.0, NOW) is None
    assert steps == [frozenset({"foreverdb-armory"})] * 3
    assert state["archive_history"]["readers"]["foreverdb-armory"] == 2
    assert state["archive_history"]["last"] == {"at": NOW, "read": 3, "sent": {}}

    steps.clear()
    monkeypatch.setitem(shipper.ARCHIVE_READERS, "quests", (1, ("Questie",), ("quests:",), {}))
    assert shipper.archive_due(state, NOW) == {"quests": 1}
    shipper.archive_history(state, shipper.Out(dry=True), 60.0, NOW)
    assert steps == [frozenset({"quests"})] and state["archive_history"]["last"]["read"] == 1
    assert shipper.archive_due(state, NOW) == {}


def test_the_state_the_history_and_the_normal_pass_both_saw_is_one_state_from_its_first_time(shipper, tmp_path,
                                                                                            monkeypatch):
    """The file's last content, captured twice: the normal pass sends it at
    its latest capture, the history at its first. Prep reads the two as one
    state that began at the first, with no change between them."""
    tree = a_pc(shipper, tmp_path, monkeypatch, [lua(OLD, T0), lua(OLD, T0 + 900)])
    pc_runs = Runs(shipper, tree)
    evs = pc_runs.live + pc_runs.until_done()[0]
    assert [(e["kind"], e["_time"][11:19]) for e in evs] == [
        ("talents", "08:13:08"), ("gear", "08:14:08"), ("talents", "07:58:08"), ("gear", "07:59:08")]
    assert len({e["source_id"] for e in evs}) == 4
    spans = history.spans(history.reads([{**e, "_t": history.prep.parse_t(e["_time"]).timestamp()} for e in evs]))
    assert {s["kind"] for s in spans} >= {"gear", "talent"}
    for s in spans:
        first = T0 + (60 if s["kind"] == "gear" else 0)
        assert (s["from_t"], s["to_after_t"], s["has_prev"], s["basis"]) == (first, first + 900, False, "open_start")


def test_without_an_archive_nothing_is_read_and_it_is_asked_again(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "REPO", tmp_path / "none")
    state: dict = {}
    shipper.archive_history(state, shipper.Out(dry=True))
    assert state == {} and shipper.archive_due(state)


def test_the_pvp_history_holds_a_partial_logout_snapshot_to_the_same_rule(shipper, tmp_path, monkeypatch):
    """The walk reads ForeverDB's pvp through the branch's own reader
    (extract_foreverdb), so a partial logout snapshot (no Legacy points or
    perks, 6c89367) sends no kill count and never its lowered level, as the
    normal pass does; a whole one sends the count. Hand-written versions:
    whole (2 kills), partial (0 kills, level 41, more honor), whole today."""
    from tests.test_foreverdb_pvp import WHOLE, logout

    texts = []
    for i, (at, hk, legacy, honor) in enumerate(((1795600000, 2, WHOLE, 12), (1795600900, 0, "", 20),
                                                 (1795601800, 3, WHOLE, 20))):
        acct = logout(tmp_path / f"v{i}", at, hk, 0, 42 if legacy else 41, legacy, honor=honor)
        texts.append((acct / "SavedVariables" / "ForeverDB.lua").read_text())
    pc_runs = Runs(shipper, a_pc(shipper, tmp_path, monkeypatch, texts))
    assert [(e["kind"], e.get("foreverdb_hk")) for e in pc_runs.live] == [("pvp", 3), ("gear", None)]
    evs, _ = pc_runs.until_done()
    assert [(e.get("foreverdb_hk"), e.get("partial"), e["honor_points"]) for e in evs if e["kind"] == "pvp"] == [
        (2, None, 12), (None, "logout", 20)]
    assert [e.get("level") for e in evs if e["kind"] == "gear"] == [42]
