"""No span outlasts its session, whatever its kind (ledger A8r, audit rk8).
A death before a logout stayed open to the revive in a later session, so
time dead counted the break: one span on the owner's stored rows ran
358,021 s past its session. Every span the prep writes with a session lies
inside that session's first and last record; a death still pending at the
next login goes on there."""

from __future__ import annotations

import pytest

from tests import degraded as D
from tests.analysis.test_data_gaps import CHAR, rec
from wowstats.analysis import prep
from wowstats.mcp import route
from wowstats.stores import SESSION_GAP_S

pytestmark = pytest.mark.usefixtures("demo_clock")


def outside(db):
    return db.execute("SELECT s.kind, s.t0, s.t1 FROM spans s JOIN sessions x ON x.session_id = s.session_id "
                      "WHERE s.t1 > x.end_t + 0.5 OR s.t0 < x.start_t - 0.5").fetchall()


def test_a_death_before_a_logout_ends_with_the_session():
    later = 10 * SESSION_GAP_S
    rows = [rec(0, "session", level=20), rec(10, "afk", on=True), rec(20, "combat", on=True), rec(30, "death"),
            rec(40, "pos", map_id=1, x=1, y=1),
            rec(later, "session", level=20), rec(later + 5, "pos", map_id=1, x=1, y=1),
            rec(later + 60, "revive", how="spirit"), rec(later + 70, "pos", map_id=1, x=1, y=1)]
    db = prep.build(rows, CHAR)
    assert outside(db) == []
    dead = db.execute("SELECT t0, t1, dur_s FROM spans WHERE kind = 'dead' ORDER BY t0").fetchall()
    # Dead from the death to the logout, then from the login to the revive: never the break.
    assert sum(d for *_, d in dead) == pytest.approx(10 + 60)


@pytest.mark.parametrize("scenario", ["full", "recorder-gap", "split-missing", "required-only"])
def test_every_span_lies_inside_its_session(scenario):
    db = prep.build([r for r in D.rows_for(scenario) if r.get("char") in (D.CHAR, None)], D.CHAR, route.reference())
    assert outside(db) == []
