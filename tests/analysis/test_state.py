"""The state history with sources taken away (wowstats.analysis.state), on
the demo (tests/degraded.py) and its degraded scenarios.

- The design's example questions (state-history design C5), as play_sql a
  small model would send, run against the demo, the required addons alone
  and a history with no state at all, and fail on a missing column (the PR
  #382 lesson: a column the dictionary named but no table had).
- Every scenario builds; whatever optional source is missing, what the
  Recorder knows stays (spells learned to the second, skills, group, level,
  bind) and state_sources says which sources sent nothing, agreeing with the
  coverage every answer carries (wowstats.coverage).
"""

from __future__ import annotations

import pytest

from tests import degraded as D
from wowstats import coverage
from wowstats.analysis import TABLES, duck, prep, state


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
    "SELECT kind, source, cadence, reads, first_t, last_read_t, spans, changes_since, status, coverage, covers, "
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

@pytest.fixture(scope="module")
def scenarios():
    out = {}
    for sc in D.SCENARIOS:
        rows = [r for r in D.rows_for(sc) if r.get("char") == D.CHAR]
        out[sc] = (prep.build(rows, D.CHAR), coverage.from_rows(rows, D.CHAR), rows)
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


def test_state_sources_agrees_with_the_coverage(scenarios):
    """One definition of 'there': a source coverage tracks reads unavailable
    exactly when the history has no read of it, and every optional source
    with no event says no_events, never 'current'."""
    for sc, (db, cov, _rows) in scenarios.items():
        src = db.execute("SELECT source, MAX(reads), MAX(coverage), GROUP_CONCAT(DISTINCT status) "
                         "FROM state_sources GROUP BY source").fetchall()
        for source, reads, cov_state, statuses in src:
            key = state.COVERAGE_OF.get(source)
            if key in cov:
                assert cov_state == cov[key]["state"], (sc, source)
                if source != "polestar":  # Polestar's coverage is its splits; its reads here are its sheets
                    assert (cov_state == "unavailable") == (reads == 0), (sc, source, cov_state, reads)
            if reads == 0:
                assert statuses == "no_events", (sc, source)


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
