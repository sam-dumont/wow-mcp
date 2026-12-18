"""One rule for the zone at a time (audit 2026-11-28, F5). The zone is what
the last zone record said; the zone or inn text other records carry goes to
the subzone. The timeline, the records and the XP readings took the last
text of any record, so the owner's current zone had 9,633 s by zone
records and 4,823 s online by zone (the rest under an inn's name), three
XP-an-hour values, and six open-world deaths read City of Dalaran."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wow_forever_coach import route
from wow_forever_coach.analysis import prep

pytestmark = pytest.mark.usefixtures("demo_clock")


@pytest.fixture(scope="module")
def db():
    rows = [r for r in D.rows_for("full") if r.get("char") in (D.CHAR, None)]
    return prep.build(rows, D.CHAR, route.reference())


def names(db, sql):
    return {z for (z,) in db.execute(sql) if z}


@pytest.mark.parametrize("table", ["timeline", "records", "xp"])
def test_every_zone_a_table_names_is_a_zone_record_zone(db, table):
    zones = names(db, "SELECT DISTINCT substr(detail, 1, instr(detail, '|') - 1) FROM spans WHERE kind = 'zone'")
    assert zones
    assert names(db, f"SELECT DISTINCT zone FROM {table}") - zones == set()


def test_online_time_by_zone_is_the_zone_records_time(db):
    """Outside the air (zone_s leaves the flight out), the timeline's online
    seconds by zone are the zone records' seconds, zone by zone."""
    zone_s = dict(db.execute("SELECT substr(detail, 1, instr(detail, '|') - 1), SUM(dur_s) FROM spans "
                             "WHERE kind = 'zone' GROUP BY 1"))
    online = dict(db.execute("SELECT zone, SUM(dur_s) FROM timeline WHERE taxi = 0 AND zone IS NOT NULL GROUP BY zone"))
    assert len(zone_s) > 10
    assert online == pytest.approx(zone_s, rel=1e-6)
