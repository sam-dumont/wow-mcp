"""The state history with sources taken away (wow_forever_coach.analysis.state), on
the demo (tests/degraded.py) and its degraded scenarios.

- The design's example questions (state-history design C5), as play_sql a
  small model would send, run against the demo, the required addons alone
  and a history with no state at all, and fail on a missing column (the PR
  sam-dumont/wow-mcp#382 lesson: a column the dictionary named but no table had).
- Every scenario builds; whatever optional source is missing, what the
  Recorder knows stays (spells learned to the second, skills, group, level,
  bind) and state_sources says which sources sent nothing, agreeing with the
  coverage every answer carries (wow_forever_coach.coverage).
"""

from __future__ import annotations

import pytest

from tests import degraded as D
from wow_forever_coach import coverage
from wow_forever_coach.analysis import duck, prep, state
from wow_forever_coach.analysis.readable import TABLES


def _open(rows):
    db = prep.build([r for r in rows if r.get("char") == D.CHAR], D.CHAR)
    return {"db": db, "play": duck.ReadOnlyDuck(duck.mirror(db, TABLES), tables=TABLES)}


@pytest.fixture(scope="module", params=["full", "required-only", "only-level-splits"])
def hist(request):
    return _open(D.rows_for(request.param))


def _t(db, sql: str) -> float:
    return db.execute(sql).fetchone()[0] or 0


# C5's questions 1 to 5 and "what was X at T".
SQL_QUESTIONS = [
    "SELECT kind, key_label, old_label, new_label, source, after_local, seen_local, basis FROM state_changes "
    "WHERE window_start_t < {t1} AND seen_t >= {t0} ORDER BY seen_t",
    "SELECT kind, key_label, value_label, source, held FROM state_by_session WHERE session_id = {sid} AND "
    "(kind = 'talent_spec' OR (kind = 'gear' AND key IN ('16', '18')))",
    "SELECT key_label, old_label, new_label, after_local, seen_local, window_s, online_s, sessions_in_window, "
    "source, basis FROM state_changes WHERE kind IN ('talent', 'talent_tree') ORDER BY seen_t DESC",
    "SELECT c.key_label, c.old_label, c.new_label, c.after_local, c.seen_local, c.level FROM state_changes c "
    "JOIN state_changes r ON r.kind = 'talent_tree' AND r.key = 'Shadow' AND r.delta >= 1 "
    "WHERE c.kind = 'gear' AND c.seen_t >= r.seen_t ORDER BY c.seen_t",
    "SELECT key_label, source, value, from_t, last_read_t, agrees, newest FROM state_now "
    "WHERE kind = 'talent_tree' ORDER BY key_label, source",
    "SELECT key_label, value_label, source, basis FROM state WHERE kind = 'gear' AND from_t <= {t1} "
    "AND (to_t IS NULL OR {t1} < to_t)",
    "SELECT kind, source, cadence, reads, first_t, last_read_t, spans, changes_since, status, coverage_source, covers, "
    "caveat FROM state_sources ORDER BY kind, source",
    "SELECT kind, key, value, source, from_t, to_t, sources, disagree FROM state_one WHERE kind = 'level'",
]


def test_the_example_questions_run(hist):
    t = _t(hist["db"], "SELECT MAX(seen_t) FROM state_changes") or 1795770960
    sid = _t(hist["db"], "SELECT MAX(session_id) FROM sessions")
    for sql in SQL_QUESTIONS:
        cols, _rows, _cut = hist["play"].run(sql.format(sid=int(sid), t0=t - 1800, t1=t + 1800))
        assert cols, sql


def test_a_missing_column_fails_the_question(hist):
    with pytest.raises(Exception):  # noqa: B017 - DuckDB's binder error, through the runner
        hist["play"].run("SELECT narrow_after_t FROM state_changes")


def test_the_dictionary_names_every_column_and_no_other():
    db = prep.build([], D.CHAR)
    for t in state.TABLES:
        cols = [c[1] for c in db.execute(f"PRAGMA table_info({t})")]
        assert set(cols) == set(state.DICTIONARY[t][1]), t


# ---------------------------------------------------------------- degraded

# One set-up per answer the tests below can give: every Recorder record
# there (full, and two with an optional source missing), none, and a part.
# The other 20 scenarios of tests/degraded.py are one of these three again
# (the prep was built for all 25: 24 s).
BUILT = ("full", "required-only", "no-wowsims", "no-recorder", "recorder-off")


@pytest.fixture(scope="module")
def scenarios():
    out = {}
    for sc in BUILT:
        rows = [r for r in D.rows_for(sc) if r.get("char") == D.CHAR]
        out[sc] = (prep.build(rows, D.CHAR), None, rows)
    return out


RECORDER_KINDS = {"spell", "skill", "level", "group", "bind_zone"}


def test_every_scenario_builds_and_keeps_what_the_recorder_knows(scenarios):
    full = scenarios["full"][0]
    want = {r[0]: r[1] for r in full.execute("SELECT kind, COUNT(*) FROM state WHERE source = 'recorder' "
                                             "GROUP BY kind")}
    assert set(want) >= RECORDER_KINDS
    n_rec = sum(1 for r in scenarios["full"][2] if r["feed"] == "wow-recorder")
    for sc, (db, _cov, rows) in scenarios.items():
        mine = sum(1 for r in rows if r["feed"] == "wow-recorder")
        has_rec = mine > 0
        got = {r[0]: r[1] for r in db.execute("SELECT kind, COUNT(*) FROM state WHERE source = 'recorder' "
                                              "GROUP BY kind")}
        if mine == n_rec:  # every Recorder record there: a missing optional source takes nothing of them
            assert got == want, sc
        if not has_rec:
            assert not got, sc
        assert db.execute("SELECT COUNT(*) FROM state_sources").fetchone()[0] >= len(state.KINDS), sc


def test_the_required_addons_alone_still_date_a_learned_spell(scenarios):
    full, req = scenarios["full"][0], scenarios["required-only"][0]
    q = "SELECT key, seen_t, basis FROM state_changes WHERE kind = 'spell' AND source = 'recorder' ORDER BY seen_t"
    assert req.execute(q).fetchall() == full.execute(q).fetchall() != []
    assert {b for (_, _, b) in req.execute(q)} == {"event"}
    assert not req.execute("SELECT 1 FROM state WHERE source NOT IN ('recorder', 'polestar')").fetchall()
    assert req.execute("SELECT COUNT(*) FROM state WHERE kind = 'level' AND source = 'polestar'").fetchone()[0]
    # Polestar's gear sheet, items unknown without Syndicator: its profession ranks stay.
    q = "SELECT key, value FROM state WHERE kind = 'skill' AND source = 'polestar' ORDER BY key, from_t"
    assert req.execute(q).fetchall() == full.execute(q).fetchall() != []
    assert not req.execute("SELECT 1 FROM state WHERE kind IN ('gear', 'recipe', 'skill_cap', 'bag') "
                           "AND source <> 'recorder'").fetchall()


def test_every_source_with_no_event_says_no_events(scenarios):
    for sc, (db, _none, _rows) in scenarios.items():
        for source, reads, statuses in db.execute("SELECT source, MAX(reads), GROUP_CONCAT(DISTINCT status) "
                                                   "FROM state_sources GROUP BY source"):
            if reads == 0:
                assert statuses == "no_events", (sc, source)


def _answer(sc: str, tmp_path, monkeypatch) -> dict:
    """state_sources on the workspace play_sql answers from, and the one
    coverage every answer carries (tools.coverage_for)."""
    from wow_forever_coach.analysis import drive
    from wow_forever_coach.mcp import tools as T
    from wow_forever_coach.mcp.store import Store as MStore

    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for(sc, short=True))
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
    drive._WS.clear()
    T._MISSING.clear()
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            cov = T.coverage_for(ctx, D.CHAR)
            w = drive.workspace(env, D.CHAR, ctx.store)
            cols, rows, _cut = w.ro.run("SELECT source, MAX(reads) AS reads, MAX(coverage_source) AS "
                                        "coverage_source FROM state_sources GROUP BY source")
            return {"coverage": cov, "rows": [dict(zip(cols, r, strict=True)) for r in rows]}
    finally:
        vl.close()
        drive._WS.clear()
        T._MISSING.clear()


# Every source on, every optional one off, the Recorder off: each source's
# entry is seen both there and unavailable. (no-syndicator ran too: one of
# the sources required-only already takes away.)
@pytest.mark.parametrize("sc", ["full", "required-only", "no-recorder"])
def test_state_sources_names_the_answers_own_coverage_and_agrees_with_it(sc, tmp_path, monkeypatch):
    """One definition of 'there': state_sources holds no copy of the
    coverage, it names the entry of the answer's own block (coverage_for)
    for each source, and that entry is there, so a coverage source that goes
    missing fails here. A source coverage says unavailable has no read in the
    history, and one it says is on has some (Polestar aside: its coverage is
    its splits, its reads here its sheets)."""
    got = _answer(sc, tmp_path, monkeypatch)
    cov = got["coverage"]
    assert cov, got
    named = {r["source"]: r for r in got["rows"] if r["coverage_source"]}
    assert set(named) == set(state.COVERAGE_OF), named
    for source, r in named.items():
        entry = cov[r["coverage_source"]]  # a KeyError when the coverage source went missing
        if source != "polestar":
            assert (entry["state"] == "unavailable") == (r["reads"] == 0), (sc, source, entry, r)


def test_without_wowsims_no_talent_row_and_the_source_says_so(scenarios):
    db = scenarios["no-wowsims"][0]
    assert not db.execute("SELECT 1 FROM state WHERE kind LIKE 'talent%'").fetchall()
    assert {r[0] for r in db.execute("SELECT status FROM state_sources WHERE source = 'wowsims'")} == {"no_events"}
    full = scenarios["full"][0]
    assert full.execute("SELECT COUNT(*) FROM state_changes WHERE kind = 'talent_tree'").fetchone()[0] > 0


def test_every_coverage_source_is_a_state_source_or_holds_no_state():
    """The combat log (wow-fight) and Battle.net hold no state: coverage
    tracks them, the history has no row for them, and nothing else is left out."""
    assert set(coverage.SOURCES) == set(state.COVERAGE_OF.values()) | set(state.NO_STATE)


# ---------------------------------------------------------------- play time in a window


def test_play_time_in_a_window_is_the_whole_timelines_sum():
    """online() walks only the spans that can touch the window: the same
    sum, to the last bit, as a walk of every span. The spans here overlap,
    one long span holds short ones (their ends go down while their starts
    go up), and two begin together. Floats: the spans are added in the
    timeline's order, as before."""
    import sqlite3

    spans = [(0.0, 10.1), (5.0, 300.7), (20.3, 25.9), (30.0, 31.1), (30.0, 90.2), (100.5, 100.5), (120.0, 130.3),
             (400.0, 410.6), (405.0, 406.1), (900.1, 1000.7)]
    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE records (t REAL, level INT, zone TEXT, session_id INT);"
                     "CREATE TABLE sessions (session_id INT, start_t REAL, end_t REAL);"
                     "CREATE TABLE timeline (t0 REAL, t1 REAL, dur_s REAL);")
    db.executemany("INSERT INTO timeline VALUES (?, ?, ?)", [(a, b, b - a) for a, b in spans[::-1]])
    ctx = state._Context(db)
    ordered = list(db.execute("SELECT t0, t1 FROM timeline ORDER BY t0, rowid"))
    edges = sorted({x + d for span in spans for x in span for d in (-0.1, 0.0, 0.1)} | {-50.0, 2000.0})
    for a in edges:
        for b in edges:
            whole = float(sum(min(t1, b) - max(t0, a) for t0, t1 in ordered if t1 > a and t0 < b)) if b > a else 0.0
            assert ctx.online(a, b) == whole, (a, b)
    assert ctx.online(26.0, 29.0) == 3.0  # inside the long span only: the short ones around it are over or not begun
    assert ctx.online(310.0, 399.0) == 0.0 and ctx.online(1000.7, 2000.0) == 0.0


def test_a_talent_source_is_outpaced_by_a_talent_change_only():
    """ForeverDB's talent capture read `outpaced` after the next weapon
    skill-up (parked 134, 30 Nov), while storemodels.build_at kept its build
    in force: a skill-up says nothing of the talents. Now the standing counts
    what this kind reads: any talent change, a talent spell learned
    included; a skill-up still outpaces a skill source."""
    import sqlite3

    from wow_forever_coach import classguide

    db = sqlite3.connect(":memory:")
    db.executescript(state.SCHEMA.split("CREATE INDEX")[0] + "CREATE TABLE meta (key TEXT, value TEXT);")
    db.execute("INSERT INTO meta VALUES ('class', 'PRIEST')")
    talent = str(classguide.reference()["classes"]["PRIEST"]["talents"]["Shadowform"]["spell"])
    later = 10 * prep.OFFLINE_S

    def change(kind, key, t):
        return (kind, key, *[None] * 7, "recorder", None, t)

    def standing(changes):
        db.execute("DELETE FROM state_sources")
        state._sources(db, [{"kind": "talent", "source": "foreverdb", "t": 0.0},
                            {"kind": "skill", "source": "polestar", "t": 0.0}], [], changes)
        return dict(db.execute("SELECT kind || ' ' || source, status FROM state_sources "
                               "WHERE kind IN ('talent', 'skill') AND reads > 0").fetchall())

    assert standing([change("skill", "44", later)]) == {"talent foreverdb": "current", "skill polestar": "outpaced"}
    assert standing([change("spell", talent, later)])["talent foreverdb"] == "outpaced"
    assert standing([change("spell", "585", later)])["talent foreverdb"] == "current"  # Smite is no talent
