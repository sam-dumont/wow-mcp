"""The coverage footnote's facts without the analysis copy (2026-12-18).

The first character answer after a release took 40.4 s, 27.3 s of it the
character's analysis copy, built for the coverage footnote alone: its
session spans, levels, fights and kill times. prep.coverage_facts makes
them from the events with the tables' own code. Here: the same facts as the
copy's layer on the demo's scenarios (the lost stretch of ledger A12c
among them), and a footnote that builds no copy."""

from __future__ import annotations

import pytest

from tests import degraded as D
from tests.test_lost_stretch import lost_rows
from wowstats.analysis import copies, prep
from wowstats.analysis.semantic import Metrics
from wowstats.mcp import reads as R
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("demo_clock")

# The scenarios that move what the footnote reads: the combat log's, the
# Recorder's and Polestar's gaps, a split lost.
SCENARIOS = ("full", "combatlog-no-advanced", "combatlog-later", "recorder-later", "recorder-gap", "split-missing",
             "polestar-only", "old-shipper", "no-recorder")


def _num(v):
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else v


def _norm(facts: dict | None) -> dict | None:
    if facts is None:
        return None
    return {**{k: [tuple(_num(x) for x in row) for row in facts[k]] for k in ("spans", "levels", "fights")},
            "kills": [_num(t) for t in facts["kills"]]}


def _layer(rows: list[dict]) -> dict | None:
    cp = copies.build(rows, D.CHAR)
    try:
        return R.layer_facts(Metrics(cp.layer, cp.ro, cp))
    finally:
        cp.close()


@pytest.mark.parametrize("rows", [
    *[pytest.param(lambda s=s: D.rows_for(s, short=True), id=s) for s in SCENARIOS],
    pytest.param(lost_rows, id="lost-stretch"),
    pytest.param(lambda: D.rows_for("full"), id="full-history"),
])
def test_the_facts_are_the_copys(rows):
    rows = rows()
    if not any(r.get("feed") in prep.COVERAGE_FEEDS for r in rows):
        pytest.skip("no event the coverage reads")
    want = _norm(_layer(rows))
    got = _norm(prep.coverage_facts([r for r in rows if r.get("feed") in prep.COVERAGE_FEEDS], D.CHAR))
    assert got == want


def test_the_footnote_builds_no_copy(tmp_path):
    stores, vl = D.store_env("sqlite", D.rows_for("recorder-gap", short=True), tmp_path)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "HOME": str(tmp_path),
           "ANALYSIS_STATE_DIR": str(tmp_path), "WOW_ITEMS": "off"}
    builds, firsts = copies.STATS["builds"], prep.STATS["first"]
    try:
        cov = T.coverage_for(T.Ctx(store=MStore.from_env(env), env=env), D.CHAR)
    finally:
        vl.close()
    assert (copies.STATS["builds"], prep.STATS["first"]) == (builds, firsts)
    assert cov["recorder"]["state"] == "partial" and cov["recorder"]["gaps"]
    assert cov["combatlog"]["state"] in ("complete", "partial")

