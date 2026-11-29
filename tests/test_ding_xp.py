"""The XP of a reading across a ding goes on the two levels it filled:
the rest of the old bar on the old level, the new bar's XP on the new one
(audit 2026-11-28, F6: the whole delta landed on the new level, up to 26%
of a level off). Checked against an independent count: a level's XP
gained is its bar's size, where the Recorder read the whole level."""

from __future__ import annotations

import tempfile

import pytest

from tests import degraded as D
from wowstats.analysis import copies, prep
from wowstats.analysis.prep import xp_parts
from wowstats.plan import facts as F

pytestmark = pytest.mark.usefixtures("demo_clock")


def test_a_reading_over_a_ding_splits_at_the_bar():
    assert xp_parts((9000, 10000), 500, 12000) == (1000, 500)  # 1,000 to fill the old bar, 500 on the new one
    assert xp_parts((9000, 10000), 9500, 10000) is None  # same level: no split
    assert xp_parts(None, 500, 12000) is None


def test_each_whole_level_gains_its_bar():
    vl = D.VL(D.rows_for("full"))
    try:
        env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": tempfile.mkdtemp(), "DEFAULT_CHAR": D.CHAR}
        st = F.store_for(env)
        rows = prep.query(st, st.stream, D.CHAR)
        with copies.holding():
            cp = copies.of(st, D.CHAR, rows=rows)
            with cp.scored(None, D.CHAR) as sem:
                got = {r["level"]: r["xp_gained"] for r in F.ask(sem, metrics=["xp_gained"], group_by=["level"])}
                bars = {r["level"]: r["bar_xp_max"] for r in F.ask(sem, metrics=["bar_xp_max"], group_by=["level"])}
    finally:
        vl.close()
    lv = sorted(k for k in got if k is not None)
    whole = [k for k in lv[1:-1] if bars.get(k)]  # the first and the level in play were read in part
    assert whole
    off = {k: round(got[k] / bars[k] - 1, 3) for k in whole if abs(got[k] / bars[k] - 1) > 0.02}
    assert not off, off
