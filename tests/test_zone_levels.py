"""Time in a zone at a level adds up to the time in the zone, with or
without every ding (audit 2026-11-28, F4: a level with no ding opened its
window to the whole history, so its zone time doubled)."""

from __future__ import annotations

import tempfile

import pytest

from tests import degraded as D
from wow_forever_coach.analysis import copies, prep
from wow_forever_coach.plan import facts as F

pytestmark = pytest.mark.usefixtures("demo_clock")


@pytest.mark.parametrize("scenario", ["full", "split-missing"])
def test_zone_time_by_level_adds_up_to_zone_time(scenario):
    vl = D.VL(D.rows_for(scenario))
    try:
        env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": tempfile.mkdtemp(), "DEFAULT_CHAR": D.CHAR}
        st = F.store_for(env)
        rows = prep.query(st, st.stream, D.CHAR)
        with copies.holding():
            cp = copies.of(st, D.CHAR, rows=rows)
            with cp.scored(None, D.CHAR) as sem:
                whole = F.ask(sem, metrics=["zone_level_s", "zone_s"])[0]
                by = F.ask(sem, metrics=["zone_level_s", "online_s"], group_by=["level"])
    finally:
        vl.close()
    assert whole["zone_level_s"] == pytest.approx(whole["zone_s"], rel=1e-6)
    for r in by:
        if r["level"] is not None and r["online_s"]:
            assert r["zone_level_s"] <= r["online_s"] * 1.05 + 60, r  # zone records are online time
