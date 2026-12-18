"""ForeverDB's talents and worn gear, optional (owner, 2026-11-29:
"Foreverdb in the shipper okay if optional"): the shipper reads them for the
player's own characters by their shape, never their version number
(extract_foreverdb_armory), and the state history takes them as one more
source with its own freshness. ForeverDB absent, or in a shape the reader
doesn't know, changes nothing beyond coverage's own line.

Everything here is made up: invented names, made-up GUIDs, no real realm.
"""

from __future__ import annotations

import contextlib
import io
import json
import os

import pytest
import time_machine

from tests import degraded as D
from wow_forever_coach import coverage
from wow_forever_coach.analysis import drive
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore

GUID, OTHER = "Player-0000-00000001", "Player-0000-00000002"
CHAR = "Testpriest-Fixture"
OLD = "02500420103--00502"  # Discipline 17, Shadow 7
NEW = "--10542001251202051"  # Shadow 31 (a respec)
T0 = 1795766288
FORBIDDEN = ("guildRoster", "peerRoutes", "relay", "botDays", "botCounts", "knowers", "outbox")
MARK = "NEVERREADTHIS"


def _l(v) -> str:
    if isinstance(v, dict):
        return "{" + ", ".join(f"[{json.dumps(k) if isinstance(k, str) else k}] = {_l(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "{" + ", ".join(f"[{i}] = {_l(x)}" for i, x in enumerate(v, 1)) + "}"
    if isinstance(v, bool):
        return "true" if v else "false"
    return json.dumps(v)


def _nodes(build: str) -> list[list[int]]:
    digits = [int(c) for c in build.replace("-", "") if c != "0"]
    return [[100 + i, 200 + i, d, 5] for i, d in enumerate(digits)]


def _trees(build: str, names=("Discipline", "Holy", "Shadow Magic")) -> list[dict]:
    segs = build.split("-") + [""] * 3
    groups = [{"id": i, "name": n, **({"spent": s} if (s := sum(int(c) for c in segs[i])) else {})}
              for i, n in enumerate(names)]
    return [{"spent": sum(g.get("spent", 0) for g in groups), "max": 51, "groups": groups, "id": 1}]


def snap(name: str, build: str, at: float, gear: dict | None = None, **over) -> dict:
    tal = {"kind": "traits", "code": f"1a2b3c.{build}", "nodes": _nodes(build), "trees": _trees(build),
           "config": 1, "group": 1, "import": "x"}
    s = {"name": name, "surname": "Fixture", "time": int(at), "level": 40, "classFile": "PRIEST", "v": 1,
         "reason": "logout", "talents": tal, "realm": f"Realm{MARK}", "guild": f"Guild{MARK}",
         "guildRoster": {1: f"Member{MARK}"}, "pets": {1: MARK},
         "gear": gear if gear is not None else {1: {"ilvl": 30, "link": "|cnIQ3:|Hitem:253981::::::::42:1487::::|h[Hat]|h|r"},
                                                14: False,
                                                16: {"ilvl": 28, "link": "|cnIQ3:|Hitem:2549:1900:::::::42::::|h[Staff]|h|r"}}}
    s.update(over)
    return s


def lua(build: str = OLD, seen: float = T0, armory: dict | None = None, caps: dict | None = None, **top) -> str:
    db = {"addonVersion": "0.77.3",
          "armory": armory if armory is not None else {GUID: snap("Testpriest", build, seen + 60),
                                                         OTHER: snap("Stranger", build, seen + 60)},
          "talents": caps if caps is not None else {GUID: {"seen": int(seen), "class": "PRIEST", "level": 40,
                                                           "build": f"1a2b3c.{build}"},
                                                    OTHER: {"seen": int(seen), "class": "PRIEST", "level": 40,
                                                            "build": f"1a2b3c.{build}"}},
          "peerRoutes": {1: MARK}, "relay": {1: MARK}, "relayData": {1: MARK}, "botDays": {1: MARK},
          "botCounts": {1: MARK}, "knowers": {"guild": {1: MARK}},
          "outbox": {1: {"c": MARK, "R": MARK, "b": MARK}}, **top}
    return f"ForeverDB_DB = {_l(db)}\n"


def account(tmp_path, text: str):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    f = acct / "SavedVariables" / "ForeverDB.lua"
    f.write_text(text, encoding="utf-8")
    os.utime(f, (T0 + 3600, T0 + 3600))
    return acct


def run(shipper, acct, state, chars=None) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_foreverdb_armory(acct, {CHAR: {}} if chars is None else chars, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def kinds(evs):
    return [(e["kind"], e.get("source")) for e in evs]


# ------------------------------------------------------------------ shipper

def test_own_characters_talents_and_gear_and_nothing_else(shipper, tmp_path):
    acct = account(tmp_path, lua())
    files = {p: (p.read_bytes(), p.stat().st_mtime) for p in acct.rglob("*") if p.is_file()}
    evs = run(shipper, acct, {})
    assert kinds(evs) == [("talents", "foreverdb"), ("gear", "foreverdb")]
    assert {e["char"] for e in evs} == {CHAR}  # the stranger's record is never read
    tal, gear = evs
    assert (tal["talents"], tal["layout"], tal["class"], tal["level"]) == (OLD, "1a2b3c", "PRIEST", 40)
    assert tal["_time"].startswith("2026-11-27T07:58:08")  # the capture's own time
    assert gear["items"] == [[1, 253981, None, 30, {"bonus_ids": [], "name": "Hat"}],
                             [16, 2549, 1900, 28, {"bonus_ids": [], "name": "Staff"}]]  # slot 14 empty
    body = json.dumps(evs)
    assert MARK not in body and not any(k in body for k in FORBIDDEN)
    # Read only: the addon's folder as it was, no file added (no ack file).
    assert {p: (p.read_bytes(), p.stat().st_mtime) for p in acct.rglob("*") if p.is_file()} == files


def test_the_same_state_is_never_sent_twice(shipper, tmp_path):
    state = {}
    assert len(run(shipper, account(tmp_path, lua()), state)) == 2
    assert run(shipper, account(tmp_path, lua(seen=T0 + 900)), state) == []  # a new capture, the same build
    evs = run(shipper, account(tmp_path, lua(NEW, seen=T0 + 7000)), state)
    assert kinds(evs) == [("talents", "foreverdb")] and evs[0]["talents"] == NEW


@pytest.mark.parametrize("why, text", [
    ("nodes", lambda: lua(armory={GUID: {**snap("Testpriest", OLD, T0 + 60),
                                         "talents": {**snap("Testpriest", OLD, T0)["talents"], "nodes": [[1, 2, 9, 5]]}}})),
    ("trees", lambda: lua(armory={GUID: {**snap("Testpriest", OLD, T0 + 60),
                                         "talents": {**snap("Testpriest", OLD, T0)["talents"],
                                                     "trees": _trees(NEW)}}})),
    ("capture", lambda: lua(caps={GUID: {"seen": T0, "class": "PRIEST", "level": 40, "build": "talents:v2:abc"}})),
])
def test_a_shape_it_doesnt_know_sends_one_note_and_no_build(shipper, tmp_path, why, text):
    state = {}
    evs = run(shipper, account(tmp_path, text()), state)
    assert kinds(evs) == [("talents_format", "unread"), ("gear", "foreverdb")]
    assert evs[0]["why"] == why and "talents" not in evs[0]
    assert run(shipper, account(tmp_path, text()), state) == []  # said once
    back = run(shipper, account(tmp_path, lua()), state)
    assert kinds(back) == [("talents_format", "ok"), ("talents", "foreverdb")]


def test_the_shape_decides_never_the_version(shipper, tmp_path):
    evs = run(shipper, account(tmp_path, lua(addonVersion="9.9.9", armory={GUID: snap("Testpriest", OLD, T0, v=999)})), {})
    assert kinds(evs) == [("talents", "foreverdb"), ("gear", "foreverdb")] and evs[0]["fdb_v"] == 999
    bad = {GUID: snap("Testpriest", OLD, T0, gear={1: {"link": "item:253981", "ilvl": "high"}})}
    assert kinds(run(shipper, account(tmp_path, lua(armory=bad)), {})) == [("talents", "foreverdb"),
                                                                          ("gear_format", "unread")]


def test_without_foreverdb_nothing(shipper, tmp_path):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    assert run(shipper, acct, {}) == []
    assert run(shipper, account(tmp_path, "ForeverDB_DB = {}\n"), {}) == []


# ------------------------------------------------------------------- server

def call(sc: str, tmp_path, monkeypatch, *tools: str, frozen: bool = False, short: bool = False) -> list[dict]:
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for(sc, short=short))
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
    drive._WS.clear()
    T._MISSING.clear()
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        # Frozen for a byte-equal comparison: an answer carries its own run's start time.
        with time_machine.travel(D.now(), tick=False) if frozen else D.clock():
            return [T.call(ctx, t, {"char": D.CHAR}) for t in tools]
    finally:
        vl.close()
        drive._WS.clear()
        T._MISSING.clear()


def test_foreverdb_is_one_more_talent_source(tmp_path, monkeypatch):
    (a,) = call("foreverdb", tmp_path, monkeypatch, "talent_changes")
    src = {s["source"]: s for s in a["sources"]}
    assert src["foreverdb"]["status"] in ("current", "outpaced") and src["foreverdb"]["last_read"]
    assert "capture" in src["foreverdb"]["shows"] and src["wowsims"]["status"] == "no_events"
    mine = [c for c in a["changes"] if c["source"] == "foreverdb"]
    assert mine and all(c["basis"] in ("reads", "first_seen") and c["after"] for c in mine)
    assert a["disagree"] == []  # one build source: nothing to compare


def test_two_build_sources_that_differ_say_so_with_both(tmp_path, monkeypatch):
    rows = D.rows_for("full", short=True)
    last = max((r for r in rows if r["feed"] == "wow-talents"), key=lambda r: r["_time"])
    later = D.parse_t(last["_time"]).timestamp() + 3600
    # ForeverDB captured every build WoWSims saved, then a respec WoWSims never saved.
    fdb = [e for e in D._foreverdb_events(rows) if e["kind"] == "talents"]
    rows = rows + fdb + [{**fdb[-1], "talents": NEW, "_time": D._iso(later), "source_id": "foreverdb:talents:x:1"}]
    monkeypatch.setitem(D.SCENARIOS, "respec", lambda _rows: rows)
    (a,) = call("respec", tmp_path, monkeypatch, "talent_changes")
    src = {s["source"]: s for s in a["sources"]}
    # Each source keeps its own standing (the demo's other addons record on
    # after both, so both read outpaced); ForeverDB's read is the newer one.
    assert src["foreverdb"]["last_read"] > src["wowsims"]["last_read"]
    assert {c["source"] for c in a["changes"]} >= {"wowsims", "foreverdb"}
    trees = [d for d in a["disagree"] if d["kind"] == "talent_tree"]
    assert trees and all({v["source"] for v in d["values"]} == {"wowsims", "foreverdb"} for d in trees)
    shadow = next(d for d in trees if "Shadow" in d["what"])
    assert {v["source"]: v["value"] for v in shadow["values"]}["foreverdb"] == 31


def test_an_unreadable_format_is_said_in_coverage_with_its_fix():
    mine = {"foreverdb:talents_format:unread": "2026-11-28T10:00:00Z"}
    (gap,) = coverage.foreverdb_unread(mine)
    assert gap["line"] == "ForeverDB's talents could not be read: its format changed."
    assert coverage.foreverdb_unread({**mine, "foreverdb:talents_format:ok": "2026-11-28T11:00:00Z"}) == []
    snap = {"per": {}, "acct": [], "setup": None, "last": {"Testpriest-Fixture": mine}, "foreverdb_obs": {}}
    cov = coverage.build(snap, "Testpriest-Fixture")
    e = cov["foreverdb_armory"]
    assert e["state"] == "partial" and e["gaps"] == [gap] and e["fix"] == coverage.FOREVERDB_FORMAT_FIX
    assert cov["foreverdb"]["state"] == "unavailable"  # the kill and drop records: none came


def _strip_coverage(v):
    if isinstance(v, dict):
        return {k: _strip_coverage(x) for k, x in v.items() if k != "coverage"}
    if isinstance(v, list):
        return [_strip_coverage(x) for x in v]
    return v


SKIP = {"propose_finding", "analysis_submit", "check_plan", "kb_get", "kb_lookup", "kb_rule", "kb_topics",
        "kb_search", "route_reference", "play_sql", "query_metric", "plan_session", "price_options"}


def test_an_unreadable_foreverdb_changes_no_answer_but_coverage(tmp_path, monkeypatch):
    """Every MCP tool on the required addons, without ForeverDB and with a
    ForeverDB the shipper couldn't read: byte-equal once coverage is set
    aside, and coverage differs only by ForeverDB's format line."""
    names = [t.name for t in T.TOOLS if t.name not in SKIP and "char" in t.input_schema["properties"]]
    base = call("required-only", tmp_path / "a", monkeypatch, *names, frozen=True, short=True)
    unread = call("foreverdb-unread", tmp_path / "b", monkeypatch, *names, frozen=True, short=True)
    for name, x, y in zip(names, base, unread, strict=True):
        assert json.dumps(_strip_coverage(x), sort_keys=True, default=str) == \
            json.dumps(_strip_coverage(y), sort_keys=True, default=str), name
        cx, cy = x.get("coverage"), y.get("coverage")
        if cx is not None:
            assert ({k: v for k, v in cx.items() if k != "foreverdb_armory"}
                    == {k: v for k, v in cy.items() if k != "foreverdb_armory"})
            assert [g["line"] for g in cy["foreverdb_armory"]["gaps"]] == [
                "ForeverDB's talents could not be read: its format changed.",
                "ForeverDB's worn gear could not be read: its format changed."], name


def test_talents_and_gear_without_kill_records_are_their_own_coverage():
    """A player with ForeverDB's talents and worn gear but no kill or drop
    record: the records read unavailable, the armory complete. One label
    for two things said "no ForeverDB" of a ForeverDB that was there (V403n)."""
    from wow_forever_coach import missing

    at = "2026-11-28T10:00:00Z"
    rows = [{"char": "Testpriest-Fixture", "feed": "wow-foreverdb", "kind": k, "source": "foreverdb", "n": "1",
             "last": at} for k in ("talents", "gear")]
    sigs = {s for r in rows for s in missing.signals_of(r)}
    assert missing.FOREVERDB_ARMORY in sigs and missing.FOREVERDB_OWN not in sigs
    snap = {"per": {}, "acct": [], "setup": None, "last": {"Testpriest-Fixture": {missing.FOREVERDB_ARMORY: at}},
            "foreverdb_obs": {}}
    cov = coverage.build(snap, "Testpriest-Fixture")
    assert cov["foreverdb_armory"] == {"state": "complete", "as_of": at}
    assert cov["foreverdb"]["state"] == "unavailable"
