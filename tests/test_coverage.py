"""Coverage: what an answer stood on (wow_forever_coach.coverage, review 4).

- derived per source from what is stored, never assumed;
- the Recorder's gaps are exact: a finished level's Polestar split (the
  game's played time) against the Recorder's sessions in it;
- one `coverage` on the page's /api/char, the journal's sessions, every MCP
  answer on one character, query_metric and play_sql;
- a missing source reads unknown, never 0 (the MCP's deaths and summary,
  the journal's estimated logouts, Back in time's deaths).

The page and MCP cases run on the demo (tests/degraded.py), with the
Recorder off for an hour of one evening ("recorder-gap")."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wow_forever_coach import coverage, journal, missing, ui
from wow_forever_coach.analysis import drive, prep
from wow_forever_coach.mcp import reads as mreads
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("demo_clock")


def ts(s: str) -> float:
    return coverage._ts(s)


# ---------------------------------------------------------------- derivation per source


def snap(per: dict, last: dict, setup: dict | None = None, acct: list | None = None) -> dict:
    acct = sorted(set(acct or []) | {s for v in per.values() for s in v})
    return {"per": per, "acct": acct, "setup": setup, "last": last}


SETUP = {"at": "2026-11-18T09:00:00Z", "addons": {"recorder": "1", "polestar": "1", "altoholic": "1",
                                                   "questie": "1", "auctionator": "1"},
         "recorder_on": True, "saved_chars": 1, "off": {}, "shipper": "0.7.0"}


def test_every_source_from_what_arrived():
    c = "Testchar-Demo"
    s = snap({c: ["wow-recorder", "wow-level", "wow-gear", "quests:questie", "wow-character"]},
             {c: {"wow-recorder": "2026-11-18T09:05:00Z", "wow-level": "2026-11-17T17:13:18Z",
                  "wow-dungeon": None, "wow-gear": "2026-11-17T19:20:00Z", "quests:questie": "2026-11-17T19:20:00Z"},
              "": {"wow-prices": "2026-11-17T17:50:00Z"}},
             SETUP, acct=["wow-prices"])
    cov = coverage.build(s, c, [], {"as_of": ts("2026-11-18T08:00:00Z"), "fallback": False})
    assert cov == {
        "recorder": {"state": "complete", "as_of": "2026-11-18T09:05:00Z"},
        "polestar": {"state": "complete", "as_of": "2026-11-17T17:13:18Z"},
        "gear": {"state": "unavailable", "fix": cov["gear"]["fix"]},  # wow-bags is the signal, not wow-gear
        "quests": {"state": "complete", "as_of": "2026-11-17T19:20:00Z"},
        "prices": {"state": "complete", "as_of": "2026-11-17T17:50:00Z", "scan_day": "2026-11-18"},  # the account's
        "battlenet": {"state": "complete", "as_of": "2026-11-18T08:00:00Z"},
        # Optional, and none of its own records came.
        "foreverdb": {"state": "unavailable", "fix": missing.addons()["foreverdb"]["step"]},
        "foreverdb_armory": {"state": "unavailable", "fix": missing.addons()["foreverdb"]["step"]},
    }
    assert cov["gear"]["fix"] == missing.WAIT  # Altoholic installed: its data just hasn't come


def test_prices_name_the_scan_day_not_the_midnight_before_it():
    # 2026-12-08 23:40 CET scan: wow-prices _time is the day's local midnight, 2026-12-07T23:00Z.
    c = "Testchar-Demo"
    for midnight, day in (("2026-12-07T23:00:00Z", "2026-12-08"), ("2026-12-08T05:00:00Z", "2026-12-08")):
        s = snap({c: ["wow-recorder"]}, {c: {"wow-recorder": "2026-12-08T22:40:00Z"}, "": {"wow-prices": midnight}},
                 SETUP, acct=["wow-prices"])
        assert coverage.build(s, c)["prices"] == {"state": "complete", "as_of": midnight, "scan_day": day}


def test_a_missing_source_names_its_fix_and_nothing_at_all_says_so():
    c = "Testalt-Demo"
    cov = coverage.build(snap({c: ["wow-level"]}, {c: {"wow-level": "2026-11-10T19:00:00Z"}}, None), c)
    assert cov["recorder"]["state"] == "unavailable" and "Recorder" in cov["recorder"]["fix"]
    assert cov["polestar"] == {"state": "complete", "as_of": "2026-11-10T19:00:00Z"}
    none = coverage.build(snap({}, {}, None), "Nobody-Demo")
    assert {v["state"] for k, v in none.items() if k != "battlenet"} == {"unavailable"}
    assert none["recorder"]["fix"] == missing.NOTHING["fix"]


def test_the_recorder_is_partial_with_a_gap_or_switched_off():
    c = "Testchar-Demo"
    base = snap({c: ["wow-recorder"]}, {c: {"wow-recorder": "2026-11-18T09:05:00Z"}}, SETUP)
    gap = [{"level": 28, "from": "2026-11-05T17:11:28Z", "to": "2026-11-05T18:45:24Z", "off_s": 4200}]
    cov = coverage.build(base, c, gap)
    # A past gap: nothing to do in game (ledger A12c).
    assert cov["recorder"] == {"state": "partial", "as_of": "2026-11-18T09:05:00Z", "gaps": gap}
    off = coverage.build({**base, "setup": {**SETUP, "recorder_on": False}}, c, [])
    assert off["recorder"]["state"] == "partial" and "gaps" not in off["recorder"]


def test_polestar_in_lite_mode_is_a_notice_on_its_source():
    """Polestar v0.5.0's Lite Mode stops its dungeon runs and character sheets, the level splits go on:
    the source stays, partial, with the way back; nothing else moves."""
    c = "Testchar-Demo"
    base = snap({c: ["wow-recorder", "wow-level"]},
                {c: {"wow-recorder": "2026-12-14T09:05:00Z", "wow-level": "2026-12-14T08:00:00Z"}}, SETUP)
    assert coverage.build(base, c, [])["polestar"] == {"state": "complete", "as_of": "2026-12-14T08:00:00Z"}
    lite = coverage.build({**base, "setup": {**SETUP, "polestar_lite": True}}, c, [])
    assert lite["polestar"] == {"state": "partial", "as_of": "2026-12-14T08:00:00Z", "fix": coverage.POLESTAR_LITE_FIX}
    assert "/polestar full" in lite["polestar"]["fix"] and lite["recorder"]["state"] == "complete"
    gaps = [{"level": 20}]
    both = coverage.build({**base, "setup": {**SETUP, "polestar_lite": True}}, c, [], splits_missing=gaps)
    assert both["polestar"]["gaps"] == gaps and both["polestar"]["fix"] == coverage.POLESTAR_LITE_FIX


def test_battlenet_states():
    assert coverage.battlenet(None) == {"state": "unavailable"}  # no exporter on this server
    assert coverage.battlenet({}) == {"state": "unavailable", "fix": coverage.BNET_NEVER}
    assert coverage.battlenet("unknown") == {"state": "unknown"}
    fb = coverage.battlenet({"as_of": ts("2026-11-18T06:00:00Z"), "fallback": True})
    assert fb == {"state": "partial", "as_of": "2026-11-18T06:00:00Z"}
    assert set(coverage.unknown()) == set(coverage.SOURCES)


# ---------------------------------------------------------------- the Recorder's gaps


LEVELS = [{"_time": "2026-11-05T10:00:00Z", "level": "27", "seconds": "9000"},
          {"_time": "2026-11-05T12:00:00Z", "level": "28", "seconds": "7200"},
          {"_time": "2026-11-05T14:00:00Z", "level": "29", "seconds": "7200"}]


def test_a_gap_is_a_level_longer_than_the_recorder_saw():
    # Level 28 ran 10:00-12:00 and took 7200 s; the Recorder saw 10:00-11:00.
    spans = [(ts("2026-11-05T09:00:00Z"), ts("2026-11-05T11:00:00Z")),
             (ts("2026-11-05T12:00:00Z"), ts("2026-11-05T14:00:00Z"))]
    assert coverage.recorder_gaps(spans, LEVELS) == [
        {"level": 28, "from": "2026-11-05T10:00:00Z", "to": "2026-11-05T12:00:00Z", "off_s": 3600}]
    # Under 15 minutes is rounding, not a gap.
    near = [(ts("2026-11-05T09:00:00Z"), ts("2026-11-05T11:50:00Z")), spans[1]]
    assert coverage.recorder_gaps(near, LEVELS) == []
    # A level that began before the Recorder's first record is its "on since".
    late = [(ts("2026-11-05T11:30:00Z"), ts("2026-11-05T14:00:00Z"))]
    assert [g["level"] for g in coverage.recorder_gaps(late, LEVELS)] == []
    # A partial split (tracking began in the level) is short by nature.
    part = [dict(r, partial="true") if r["level"] == "28" else r for r in LEVELS]
    assert coverage.recorder_gaps(spans, part) == []
    assert coverage.recorder_gaps([], LEVELS) == []


def test_a_gap_goes_to_the_newest_session_of_its_level_once():
    spans = [(ts("2026-11-05T09:00:00Z"), ts("2026-11-05T10:30:00Z")),
             (ts("2026-11-05T11:00:00Z"), ts("2026-11-05T11:20:00Z")),
             (ts("2026-11-05T12:00:00Z"), ts("2026-11-05T14:00:00Z"))]
    gaps = coverage.recorder_gaps(spans, LEVELS)
    assert coverage.attach(gaps, spans) == {1: {"off_s": gaps[0]["off_s"], "levels": [28]}}


# ---------------------------------------------------------------- the page and the MCP with a gap


@pytest.fixture(scope="module")
def gap(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("recorder-gap"))
    tmp = tmp_path_factory.mktemp("gap")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "MODEL3D": "off",
           "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    T._MISSING.clear()
    with D.clock():
        yield env, ui.App(env)
    vl.close()
    mp.undo()
    T._MISSING.clear()


def test_the_page_says_what_the_recorder_missed(gap):
    env, app = gap
    cov = app.api_char(D.CHAR)["coverage"]
    assert cov["recorder"]["state"] == "partial" and [g["level"] for g in cov["recorder"]["gaps"]] == [28]
    assert cov["battlenet"] == {"state": "unavailable"}  # no vm-wow on this server
    sessions = app.api_journal(D.CHAR)["sessions"]
    marked = [s for s in sessions if s.get("recorder_off")]
    # Once, on the newest session of level 28 (the evening after the gap).
    assert len(marked) == 1 and marked[0]["recorder_off"]["levels"] == [28]
    assert marked[0]["start"].startswith("2026-10-23T18:3")


def test_the_mcp_answer_carries_the_coverage(gap):
    env, _ = gap
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"]), default_char=D.CHAR, env=env)
    d = T.call(ctx, "deaths", {"char": D.CHAR})
    assert d["coverage"]["recorder"]["state"] == "partial" and d["total"] is not None
    s = T.call(ctx, "sessions", {"char": D.CHAR, "since": "2026-10-18", "until": "2026-10-24", "limit": 20})
    marked = [x for x in s["sessions"] if x.get("recorder_off")]
    assert [x["recorder_off"]["in_levels"] for x in marked] == [[28]]
    # An answer that isn't about one character carries none.
    assert "coverage" not in T.call(ctx, "kb_topics", {})


@pytest.mark.parametrize("case", ["recorder-gap", "split-missing", "base"])
def test_query_metric_and_play_sql_carry_the_same_coverage_as_every_answer(case, monkeypatch, tmp_path):
    """One coverage per character (tools.coverage_for): query_metric and
    play_sql used to carry their own, worked out from the prep's rows
    without the setup report and with gaps of their own, so the same
    character could read complete there and partial in every other tool."""
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.short_rows() if case == "base" else D.rows_for(case))
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
    drive._WS.clear()
    T._MISSING.clear()
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            m = T.call(ctx, "query_metric", {"char": D.CHAR, "metrics": ["deaths"]})
            q = T.call(ctx, "play_sql", {"char": D.CHAR, "query": "SELECT COUNT(*) AS n FROM levels"})
            d = T.call(ctx, "deaths", {"char": D.CHAR})
            p2 = T.call(ctx, "play_sql", {"char": D.CHAR, "query": "SELECT 1 AS n", "page": 2})
            # The state history (wow_forever_coach.analysis.state): its table and its two models.
            hist = [T.call(ctx, "play_sql", {"char": D.CHAR, "query": "SELECT COUNT(*) AS n FROM state_changes"}),
                    *(T.call(ctx, "query_metric", {"char": D.CHAR, "metrics": [k]}) for k in ("changes", "state_spans"))]
    finally:
        vl.close()
        drive._WS.clear()
        T._MISSING.clear()
    assert m["coverage"] == q["coverage"] == d["coverage"]
    assert all(h["coverage"] == m["coverage"] for h in hist)
    want = {"recorder-gap": ("partial", "complete"), "split-missing": ("complete", "partial"),
            "base": ("complete", "complete")}[case]
    assert (m["coverage"]["recorder"]["state"], m["coverage"]["polestar"]["state"]) == want
    if case == "recorder-gap":  # the Recorder off for an hour of one evening at 28
        gaps = m["coverage"]["recorder"]["gaps"]
        assert [g["level"] for g in gaps] == [28] and 60 * 60 <= gaps[0]["off_s"] <= 75 * 60
    if case == "split-missing":  # the level in play has no split yet by design
        assert m["coverage"]["polestar"]["gaps"] == [{"level": 44}]
    assert "coverage" not in p2


# ---------------------------------------------------------------- zero vs unknown vs unavailable


@pytest.fixture(scope="module")
def no_recorder(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("no-recorder"))
    tmp = tmp_path_factory.mktemp("norec")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "MODEL3D": "off",
           "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    T._MISSING.clear()
    with D.clock():
        yield env, ui.App(env)
    vl.close()
    mp.undo()
    T._MISSING.clear()


def test_mcp_deaths_without_the_recorder_are_unknown(no_recorder):
    env, _ = no_recorder
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"]), default_char=D.CHAR, env=env)
    d = T.call(ctx, "deaths", {"char": D.CHAR})
    assert d["total"] is None and "unknown" in d["note"]
    assert d["coverage"]["recorder"]["state"] == "unavailable" and "Recorder" in d["coverage"]["recorder"]["fix"]
    assert T.call(ctx, "character_summary", {"char": D.CHAR})["deaths"] is None


def test_estimated_logouts_have_no_death_count(no_recorder):
    _, app = no_recorder
    est = [s for s in app.api_journal(D.CHAR)["sessions"] if s.get("estimated")]
    assert est and all(s["deaths"]["total"] is None for s in est)
    assert app.api_char(D.CHAR)["coverage"]["recorder"]["state"] == "unavailable"


def test_back_in_time_deaths_without_the_recorder_are_not_recorded(no_recorder):
    _, app = no_recorder
    sn = app.snapshot(D.CHAR, 30)
    assert sn["deaths"] is None


def test_estimated_logouts_from_the_journal_itself():
    snaps = [{"_time": "2026-11-05T10:00:00Z", "level": "27", "xp": "0", "money_copper": "100"},
             {"_time": "2026-11-05T12:00:00Z", "level": "28", "xp": "0", "money_copper": "300"}]
    levels = [{"_time": "2026-11-05T11:00:00Z", "level": "27", "seconds": "3600", "xp": "1000"}]
    out = journal.by_logout(snaps, levels, [])
    assert out and out[0]["deaths"]["total"] is None


# ---------------------------------------------------------------- a finished level with no split


def test_a_finished_level_without_a_split_keeps_its_row():
    """Level 44 finished with no Polestar split and no Recorder ding out of
    it, its records still there: the prep keeps a row for it, done and
    with nothing Polestar counted (NULL, never 0), so no total over the
    climb skips it silently."""
    db = prep.build(D.rows_for("split-missing", short=True), D.CHAR)
    got = db.execute("SELECT level, ding_t, played_s, partial, in_play FROM levels WHERE level = 44").fetchall()
    assert got == [(44, None, None, None, 0)]
    lv = [r[0] for r in db.execute("SELECT level FROM levels ORDER BY level")]
    assert lv == list(range(lv[0], lv[-1] + 1)), "no level between the first and the one in play is left out"


def test_the_mcp_says_the_split_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("split-missing", short=True))
    T._MISSING.clear()
    try:
        env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path),
               "ANALYSIS_STATE_DIR": str(tmp_path), "WOW_ITEMS": "off"}
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            for tool in ("levels", "character_summary"):
                pol = T.call(ctx, tool, {"char": D.CHAR})["coverage"]["polestar"]
                assert pol["state"] == "partial" and pol["gaps"] == [{"level": 44}], tool
    finally:
        vl.close()
        T._MISSING.clear()


def test_the_levels_tool_lists_the_level_without_a_split(tmp_path, monkeypatch):
    """Level 44 has no split: `levels` lists it with its time and counts
    unknown (null, never 0), and the window averages that cross it are
    unknown too, instead of skipping it (owner, 2026-11-23)."""
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("split-missing", short=True))
    T._MISSING.clear()
    try:
        env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path),
               "ANALYSIS_STATE_DIR": str(tmp_path), "WOW_ITEMS": "off"}
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            out = T.call(ctx, "levels", {"char": D.CHAR})
            s = T.call(ctx, "character_summary", {"char": D.CHAR})
        row = next(lv for lv in out["levels"] if lv["level"] == 44)
        assert row["seconds"] is None and row["dur"] is None and row["xp"] is None, row
        assert row["quests"] is None and row["kills"] is None and row["partial"] is False, row
        assert [lv["level"] for lv in out["levels"]] == sorted({lv["level"] for lv in out["levels"]})
        assert s["level"] - 1 - 44 < 3, "the fixture's window holds level 44"
        assert s["avg_last_5_levels"] is None and s["xp_per_hour_last_3_levels"] is None, s
        assert s["eta_next_level"] is None
        assert out["coverage"]["polestar"]["gaps"] == [{"level": 44}]
    finally:
        vl.close()
        T._MISSING.clear()


def test_deaths_in_a_window_the_recorder_never_saw_say_so(gap):
    env, _ = gap
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"]), default_char=D.CHAR, env=env)
    d = T.call(ctx, "deaths", {"char": D.CHAR, "since": "2026-10-01", "until": "2026-10-08"})
    assert d["total"] is None and d["note"] == "The Recorder wasn't on for this period."


def test_deaths_in_a_window_the_recorder_never_saw_are_unknown(gap):
    """The history starts in mid-October 2026: the week before it has no Recorder
    record, so its deaths are unknown, never 0; the whole history has some."""
    env, _ = gap
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"]), default_char=D.CHAR, env=env)
    d = T.call(ctx, "deaths", {"char": D.CHAR, "since": "2026-10-01", "until": "2026-10-08"})
    assert d["total"] is None and d["by_level"] == {}
    assert T.call(ctx, "deaths", {"char": D.CHAR})["total"] > 0


def test_the_page_says_the_split_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("split-missing", short=True))
    try:
        env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "MODEL3D": "off",
               "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path), "WOW_ITEMS": "off"}
        with D.clock():
            pol = ui.App(env).api_char(D.CHAR)["coverage"]["polestar"]
        assert pol["state"] == "partial" and pol["gaps"] == [{"level": 44}]
    finally:
        vl.close()


def test_the_combat_logs_coverage():
    """combatlog(): unavailable without a fight; a run of Recorder kills
    outside every fight is one gap, a run of fights without damage another;
    the fix is for now (the newest fight unread, or kills after it)."""
    assert coverage.combatlog([], [100.0]) == {"state": "unavailable", "fix": coverage.COMBATLOG_FIX}
    read = [(1000.0, 1020.0, 0, None), (2000.0, 2010.0, 0, None)]
    assert coverage.combatlog(read, [1018.0, 1025.0, 2009.0]) == {"state": "complete",
                                                                  "as_of": coverage._iso(2010)}
    # A run of uncovered kills shorter than the Recorder's GAP_MIN_S is rounding (a kill the log
    # missed), never a gap: a healthy log stays complete.
    stray = coverage.combatlog(read, [1018.0, 1500.0, 1600.0, 2009.0])
    assert stray == {"state": "complete", "as_of": coverage._iso(2010)}
    early = [-coverage.GAP_MIN_S - 100.0, -50.0]  # kills over 15 minutes before logging began
    late = coverage.combatlog(read, [*early, 1018.0, 2009.0])
    assert late["gaps"] == [{"from": coverage._iso(early[0]), "to": coverage._iso(early[1]), "kills": 2}]
    assert "fix" not in late
    off_now = coverage.combatlog(read, [2009.0, 3000.0, 3000.0 + coverage.GAP_MIN_S])
    assert off_now["fix"] == coverage.COMBATLOG_FIX  # logging off now
    assert coverage.combatlog(read, [2009.0, 3000.0])["state"] == "complete"
    off = [(1000.0, 1020.0, 0, None), (2000.0, 2010.0, 3, "22,ADVANCED_LOG_ENABLED,0")]
    got = coverage.combatlog(off, [1018.0, 2009.0])
    assert got["state"] == "partial" and got["fix"] == coverage.ADVANCED_FIX
    assert got["gaps"] == [{"from": coverage._iso(2000), "to": coverage._iso(2010), "fights_without_damage": 1}]
    other = [(2000.0, 2010.0, 3, "23,ADVANCED_LOG_ENABLED,1")]
    assert coverage.combatlog(other, [])["fix"] == coverage.LAYOUT_FIX


# The setup report's combat log against the Recorder's newest kill (2026-11-30): every
# combination, in the order the player must act (review 2026-12-02). "Old" is a newest
# file from a day before that kill: logging is off now, and that file's header is the past.
SETUP_KILL = 1_796_050_000.0  # 2026-11-30 UTC
SETUP_FILE = {"folder": True, "files": 3, "newest": "2026-11-30", "version": 22, "advanced": True, "readable": True}
OLD = "2026-11-21"
NULLS = {"newest": None, "version": None, "advanced": None, "readable": None}
STOPPED = ("Your PC's newest combat log is from 2026-11-21, and you played after it: type /combatlog in game to "
           "turn it on again. ForeverDB's Live mode or AutoCombatLogger keep it on (FAQ).")
STOPPED_ADVANCED = ("Your PC's newest combat log is from 2026-11-21, and you played after it: type /combatlog in game, "
                    "then /console advancedCombatLogging 1 once. ForeverDB's Live mode or AutoCombatLogger keep it "
                    "on (FAQ).")
LAYOUT_23 = ("Your PC's newest combat log is COMBAT_LOG_VERSION 23, a layout this shipper doesn't read: update the "
             "shipper.")
SETUP_TABLE = [
    ("no Logs folder", {"folder": False, "files": 0, **NULLS}, "no_log", coverage.NO_LOG_FIX),
    ("an empty Logs folder", {"folder": True, "files": 0, **NULLS}, "no_log", coverage.NO_LOG_FIX),
    ("old file, advanced on", {**SETUP_FILE, "newest": OLD}, "stopped", STOPPED),
    # The review's case: the console line alone writes no new file.
    ("old file, advanced off", {**SETUP_FILE, "newest": OLD, "advanced": False, "readable": False},
     "stopped_not_advanced", STOPPED_ADVANCED),
    ("old file, unreadable layout", {**SETUP_FILE, "newest": OLD, "version": 23, "readable": False}, "stopped", STOPPED),
    ("old file, empty header", {**SETUP_FILE, **NULLS, "newest": OLD}, "stopped", STOPPED),
    ("current file, advanced on", SETUP_FILE, None, coverage.COMBATLOG_FIX),
    ("current file, advanced off", {**SETUP_FILE, "advanced": False, "readable": False}, "not_advanced",
     coverage.SETUP_ADVANCED_FIX),
    ("current file, unreadable layout", {**SETUP_FILE, "version": 23, "readable": False}, "layout", LAYOUT_23),
    ("current file, empty header", {**SETUP_FILE, **NULLS, "newest": "2026-11-30"}, None, coverage.COMBATLOG_FIX),
    ("files, nothing else seen", {"folder": True, "files": None, **NULLS}, None, coverage.COMBATLOG_FIX),
    ("all null", {"folder": None, "files": None, **NULLS}, None, coverage.COMBATLOG_FIX),
    ("an older shipper", None, None, coverage.COMBATLOG_FIX),
    ("an empty report", {}, None, coverage.COMBATLOG_FIX),
]


@pytest.mark.parametrize("cl, state, fix", [c[1:] for c in SETUP_TABLE], ids=[c[0] for c in SETUP_TABLE])
def test_the_setup_report_says_what_to_do_about_the_combat_log(cl, state, fix):
    """No fight for the character and one Recorder kill: the line to do from
    what the shipper saw on the PC, today's line when it says nothing more."""
    got = coverage.combatlog([], [SETUP_KILL], setup=cl)
    assert (got.get("setup"), got.get("fix")) == (state, fix)


def test_the_setup_reports_line_where_fights_came():
    """Without a kill, a header fact is all there is; a fight's own fix stands
    whatever the report; kills after the newest fight name the stop."""
    kill = SETUP_KILL
    no_kill = coverage.combatlog([], [], setup={**SETUP_FILE, "newest": OLD, "advanced": False})
    assert (no_kill["setup"], no_kill["fix"]) == ("not_advanced", coverage.SETUP_ADVANCED_FIX)
    assert coverage.combatlog([], [kill]) == coverage.combatlog([], [kill], setup=None)
    unread = [(kill - 100, kill - 90, 3, "22,ADVANCED_LOG_ENABLED,0")]
    assert coverage.combatlog(unread, [kill], setup={**SETUP_FILE, "folder": False})["fix"] == coverage.ADVANCED_FIX
    read = [(kill - 90_000, kill - 89_990, 0, None)]
    late = [kill - 89_995, kill - coverage.GAP_MIN_S - 10, kill]
    got = coverage.combatlog(read, late, setup={**SETUP_FILE, "newest": "2026-11-29"})
    assert (got["setup"], got["fix"]) == ("stopped", coverage.STOPPED_FIX.format(day="2026-11-29"))
    assert all(len(x) <= len(coverage.COMBATLOG_FIX) + 60 for x in (
        coverage.NO_LOG_FIX, coverage.SETUP_ADVANCED_FIX, coverage.STOPPED_FIX, coverage.STOPPED_ADVANCED_FIX))


# ---------------------------------------------------------------- ForeverDB (optional)


def test_foreverdbs_coverage():
    """Unavailable without its own records (the install step); partial when
    its outboxes numbered batches the shipper never read (they left before a
    save), with the setting that causes it; complete when they counted and
    lost nothing; unknown when no run carried a count (owner, 2026-11-29:
    a loss nobody measured is unknown, never complete)."""
    step = missing.addons()["foreverdb"]["step"]
    assert coverage.foreverdb(None, {}) == {"state": "unavailable", "fix": step}
    at = "2026-11-18T09:00:00Z"
    assert coverage.foreverdb(at, {"boxes": [{"numbered": 2, "read": 2}]}) == \
        {"state": "complete", "as_of": at, "loss": "none"}
    # No count (a shipper before it, or only quest spots): unknown, with no gap and no fix.
    assert coverage.foreverdb(at, {}) == {"state": "unknown", "as_of": at, "loss": "unknown"}
    lost = coverage.foreverdb(at, {"boxes": [{"numbered": 3646, "read": 2443}]})  # the measured machine
    assert lost["state"] == "partial" and lost["fix"] == coverage.FOREVERDB_PASS_FIX
    assert lost["gaps"] == [{"batches_lost": 1203, "batches": 3646}]


def test_every_answer_says_what_foreverdb_stood_on(tmp_path, monkeypatch):
    """On a store: the PvP rank Syndicator saved in ForeverDB's feed is no
    ForeverDB record (unavailable); its own records with skipped batches
    read partial, the same in query_metric and every other answer. The
    required sources read the same with or without it."""
    monkeypatch.setenv("WOW_ITEMS", "off")
    t = "2026-11-18T08:00:00Z"
    rank = {"_time": t, "feed": "wow-foreverdb", "kind": "pvp", "char": D.CHAR, "source": "syndicator",
            "pvp_rank": 3, "source_id": "syndicator:pvp:x"}
    obs = {"_time": t, "feed": "wow-foreverdb", "kind": "obs", "source_id": "obs:ab:9:0", "obs_from": 3, "obs_to": 9,
           "obs_box": "ab", "obs_numbered": 9, "obs_read": 5, "obs_kills": "[[6,10]]"}
    got = {}
    for name, extra in (("rank", [rank]), ("own", [rank, obs])):
        vl = D.VL(D.short_rows() + extra)
        env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path / name),
               "ANALYSIS_STATE_DIR": str(tmp_path / name), "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
        drive._WS.clear()
        T._MISSING.clear()
        try:
            ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
            with D.clock():
                got[name] = (T.call(ctx, "deaths", {"char": D.CHAR})["coverage"],
                             T.call(ctx, "query_metric", {"char": D.CHAR, "metrics": ["deaths"]})["coverage"])
        finally:
            vl.close()
            drive._WS.clear()
            T._MISSING.clear()
    for d, m in got.values():
        assert d == m
    assert got["rank"][0]["foreverdb"]["state"] == "unavailable"
    own = got["own"][0]["foreverdb"]
    assert own["state"] == "partial" and own["gaps"] == [{"batches_lost": 4, "batches": 9}]
    assert {k: v for k, v in got["rank"][0].items() if k != "foreverdb"} == \
        {k: v for k, v in got["own"][0].items() if k != "foreverdb"}


def test_a_kept_read_survives_a_clock_set_back(monkeypatch):
    """The footnotes' reads (tools._cached) keep 64 entries and drop the one
    stored longest ago. A clock set back (a test's travel to the demo's day
    after entries stamped on the wall clock) made the entry just stored the
    oldest by its stamp: each call dropped it and read the store again
    (tests/test_page_budget.py, red on a worker that ran other files first)."""
    import time_machine

    monkeypatch.setattr(mreads, "_MISSING", {})
    monkeypatch.setattr(mreads, "generation_of", lambda store: 0)
    ctx = T.Ctx(store=object())
    for i in range(64):
        T._cached(ctx, ("filler", i), lambda: {})
    reads = []
    with time_machine.travel("2020-01-01T00:00Z", tick=False):
        for _ in range(3):
            T._cached(ctx, ("mine",), lambda: reads.append(1) or {"n": len(reads)})
    assert len(reads) == 1 and ("filler", 0) not in T._MISSING
