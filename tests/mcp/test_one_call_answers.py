"""#718's one-call answers: zones by level range, the slow levels ranked by the
time over the route at the player's own pace, and talent_changes beside
class_meta's target."""

from __future__ import annotations

import pytest

from tests import degraded as D
from tests.mcp import fakes
from tests.mcp.test_annotations import lab  # noqa: F401 - the fixture
from tests.test_talent_sources import call
from wowstats.mcp import tools
from wowstats.stores import whole_secs

CHAR = fakes.CHAR


def test_zones_for_a_level_range_take_one_call(lab):  # noqa: F811
    """~5 s (the lab fixture). The range's zone time is the layer's zone time cut at the dings, nothing from
    outside it: Duskwood (levels 25-26 only) stays out of 23."""
    ctx, _ = lab
    out = tools.call(ctx, "zones", {"char": CHAR, "from_level": 23, "to_level": 23})
    want = {r["zone"]: whole_secs(r["zone_level_s"]) for r in tools.metrics(ctx, CHAR).ask(
        metrics=["zone_level_s"], group_by=["zone"], where=[{"dimension": "level", "op": "=", "value": 23}])}
    assert {z["zone"]: z["secs"] for z in out["zones"]} == want and "Duskwood" not in want
    assert out["levels"] == {"from": 23, "to": 23} and all(z["visits"] is None for z in out["zones"])
    assert sum(z["xp"] for z in out["zones"]) < sum(z["xp"] for z in tools.call(ctx, "zones", {"char": CHAR})["zones"])
    with pytest.raises(tools.ToolError, match="below from_level"):
        tools.call(ctx, "zones", {"char": CHAR, "from_level": 30, "to_level": 20})


def test_levels_rank_the_slow_ones_by_time_over_the_players_pace(lab):  # noqa: F811
    """~5 s. Each finished level's expected time is its plan at the player's own route pace; the ranking is by
    the time above it, biggest first, never by raw time or a bare ratio."""
    ctx, _ = lab
    out = tools.call(ctx, "levels", {"char": CHAR})
    whole = [r for r in out["levels"] if "over_expected_s" in r]
    assert len(whole) >= 2 and out["your_pace"]["levels"] == len(whole)
    ranked = out["over_your_pace"]
    assert [r["over_s"] for r in ranked] == sorted((r["over_expected_s"] for r in whole if r["over_expected_s"] > 0),
                                                   reverse=True)[:3]
    assert ranked[0]["level"] == max(whole, key=lambda r: r["over_expected_s"])["level"]


def test_talent_changes_say_how_each_build_differs_from_the_meta(tmp_path, monkeypatch):
    """~6 s (the demo, once). `now` is class_meta's own talents part; each WoWSims save and fight build carries
    its points per tree beside the meta's at the level its points reach."""
    a, m = call(D.rows_for("full", short=True), tmp_path, monkeypatch, "talent_changes", "class_meta")
    part = next(p for p in m["adherence"]["parts"] if p["key"] == "talents")
    now = a["vs_meta"]["now"]
    assert {k: now[k] for k in ("score", "have", "of", "off_build")} == {k: part[k] for k in
                                                                          ("score", "have", "of", "off_build")}
    assert now["different"] == part["comparison"]["different"]
    saved = [c for c in a["changes"] if c["source"] == "wowsims"]
    assert saved and all(c["vs_meta"]["level"] == sum(t["points"] for t in c["after"]) + 9 for c in saved)
    builds = a["fight_builds"]["builds"]
    assert builds and all(r["by"] == r["points"] - r["meta"] for b in builds for r in b["vs_meta"]["trees"])
