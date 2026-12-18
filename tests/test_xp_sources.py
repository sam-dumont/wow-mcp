"""XP by source adds up to the bar (audit 2026-11-28, F3). In group play a
kill's XP line often isn't matched to its record: inside the owner's four
dungeon runs the records named 1,115 of 39,311 XP, and 9.1% of all XP had no
source. That XP is its own named bucket, unattributed_xp, never folded into
a share: quest_xp_share is quest XP over the bar's XP (56.3% on that data,
where quest over quest + kill read 63.3%). On the demo, with the kill
records inside its dungeon runs stripped of their XP line, as groups have it."""

from __future__ import annotations

import warnings

import pytest

from tests import degraded as D
from wow_forever_coach import route
from wow_forever_coach.analysis import duck, prep, semantic
from wow_forever_coach.analysis.readable import TABLES
from wow_forever_coach.stores import parse_t

warnings.filterwarnings("ignore", module="boring_semantic_layer")
pytestmark = pytest.mark.usefixtures("demo_clock")


def layer(rows):
    db = prep.build(rows, D.CHAR, route.reference())
    con = duck.mirror(db, TABLES)
    semantic.prepare(con)
    lay, ro = semantic.Layer(con), duck.ReadOnlyDuck(con)

    def ask(**q):
        got = semantic.run(lay, ro, q)
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]
    return db, ask


PARTS = ["kill_xp", "quest_xp", "explore_xp", "unattributed_xp", "xp_gained", "quest_xp_share"]


@pytest.fixture(scope="module")
def grouped():
    rows = [r for r in D.rows_for("full", short=True) if r.get("char") in (D.CHAR, None)]
    runs = []
    for r in rows:
        if r.get("feed") == "wow-dungeon" and r.get("seconds"):
            t0 = parse_t(r["_time"]).timestamp()
            runs.append((t0, t0 + float(r["seconds"])))
    inside = lambda r: any(a <= parse_t(r["_time"]).timestamp() <= b for a, b in runs)  # noqa: E731
    out = [{k: v for k, v in r.items() if k != "xp_reward"}
           if r.get("feed") == "wow-recorder" and r.get("kind") == "kill" and inside(r) else r for r in rows]
    assert out != rows, "the demo has kills inside its runs"
    return layer(out)[1]


@pytest.mark.parametrize("by", [None, "level", "zone", "session_id"])
def test_the_sources_and_the_unattributed_xp_add_up_to_the_bar(grouped, by):
    for r in grouped(metrics=PARTS, **({"group_by": [by]} if by else {})):
        if r["xp_gained"] is None:
            continue
        named = sum(r[k] or 0 for k in ("kill_xp", "quest_xp", "explore_xp"))
        assert named + (r["unattributed_xp"] or 0) == pytest.approx(r["xp_gained"]), r


def test_the_quest_share_is_over_the_bar(grouped):
    [r] = grouped(metrics=PARTS)
    assert r["unattributed_xp"] > 0  # the runs' kill XP
    # A share carries 2 decimals: 0.0951 reads 0.1.
    assert r["quest_xp_share"] == pytest.approx(r["quest_xp"] / r["xp_gained"], abs=0.0051)
