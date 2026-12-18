"""A span with no closing record ends at the next record that proves it
over, never at the logout or the end of the data (audit 2026-11-28, F7 and
F8): a flight with its landing lost, a death at a logout."""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta

import pytest

from tests import degraded as D
from wow_forever_coach.analysis import copies, prep
from wow_forever_coach.plan import facts as F

pytestmark = pytest.mark.usefixtures("demo_clock")


def _ask(rows, metrics):
    vl = D.VL(rows)
    try:
        env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": tempfile.mkdtemp(), "DEFAULT_CHAR": D.CHAR}
        st = F.store_for(env)
        got = prep.query(st, st.stream, D.CHAR)
        with copies.holding():
            cp = copies.of(st, D.CHAR, rows=got)
            with cp.scored(None, D.CHAR) as sem:
                return F.ask(sem, metrics=metrics)[0]
    finally:
        vl.close()


def test_a_lost_landing_ends_the_flight_on_the_ground():
    rows = D.rows_for("full", short=True)
    lands = [i for i, r in enumerate(rows) if r.get("feed") == "wow-recorder" and r.get("kind") == "land"]
    assert len(lands) >= 3
    lost = [r for i, r in enumerate(rows) if i not in lands[:3]]
    whole, cut = _ask(rows, ["taxi_s", "online_s"]), _ask(lost, ["taxi_s", "online_s"])
    assert cut["online_s"] == pytest.approx(whole["online_s"])
    assert cut["taxi_s"] - whole["taxi_s"] < 3 * 600, (whole["taxi_s"], cut["taxi_s"])


def _later(row, s):
    t = datetime.fromisoformat(row["_time"].replace("Z", "+00:00")) + timedelta(seconds=s)
    return {**row, "_time": t.isoformat(timespec="milliseconds").replace("+00:00", "Z")}


def test_revive_time_is_online_time():
    """A death, then a day offline before the revive: the span is open
    across the break, and revive_s counts only the time online in it."""
    rows = D.rows_for("full", short=True)
    i = next(k for k, r in enumerate(rows) if r.get("kind") == "death")
    away = [_later(r, -86_400) for r in rows[: i + 1]] + rows[i + 1:]
    whole, cut = (_ask(r, ["revive_s", "dead_s", "online_s", "revives"]) for r in (rows, away))
    assert cut["revives"] == whole["revives"] and cut["online_s"] == pytest.approx(whole["online_s"], abs=600)
    assert cut["revive_s"] - whole["revive_s"] < 600, (whole["revive_s"], cut["revive_s"])
    assert cut["revive_s"] <= cut["dead_s"] + 1


def test_no_position_falls_inside_a_flight():
    """The contract the lost-landing rule stands on: the Recorder writes no
    position on a flight path, so a flight span never holds one."""
    rows = D.rows_for("full", short=True)
    lands = [i for i, r in enumerate(rows) if r.get("feed") == "wow-recorder" and r.get("kind") == "land"]
    lost = [r for i, r in enumerate(rows) if i not in lands[:3]]
    vl = D.VL(lost)
    try:
        env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": tempfile.mkdtemp(), "DEFAULT_CHAR": D.CHAR}
        st = F.store_for(env)
        db = prep.build(prep.query(st, st.stream, D.CHAR), D.CHAR, None)
    finally:
        vl.close()
    n = db.execute("SELECT COUNT(*) FROM records r JOIN spans s ON s.kind = 'taxi' AND r.t > s.t0 AND r.t < s.t1 "
                   "WHERE r.kind = 'pos'").fetchone()[0]
    assert db.execute("SELECT COUNT(*) FROM spans WHERE kind = 'taxi'").fetchone()[0] and n == 0
