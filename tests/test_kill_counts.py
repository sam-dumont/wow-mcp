"""Which kills a number counts (audit 2026-11-28, F2). `kills` is every kill
record, a third of which paid nothing on the owner's data (3,513 against
2,291: another player's tag, grey mobs, group kills without their XP line);
`paid_kills` is the ones that paid XP, Polestar's own count on a solo level
and the combat log's kills in fights. Every kill-based rate reads paid_kills.
On the demo, with kill records that paid nothing added, as real play has.
Polestar's count against paid_kills is checked on the owner's data (the
PR's acceptance): the demo's kills don't pay as the game does (audit F13)."""

from __future__ import annotations

import warnings

import pytest

from tests import degraded as D
from wowstats.analysis import TABLES, duck, prep, semantic
from wowstats.mcp import route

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


@pytest.fixture(scope="module")
def both():
    rows = [r for r in D.rows_for("full") if r.get("char") in (D.CHAR, None)]
    kills = [r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") == "kill"]
    # One kill record in three again, paying nothing: tapped by another player, as the game writes it.
    unpaid = [{**{k: v for k, v in r.items() if k != "xp_reward"}, "source_id": r["source_id"] + ":unpaid",
               "tapped": "true"} for r in kills[::3]]
    return layer(rows), layer(rows + unpaid), len(unpaid)


RATES = ["combat_seconds_per_kill", "kills_per_combat_hour", "deaths_per_100_kills"]


def test_kill_records_and_the_kills_that_paid_are_two_counts(both):
    (_, plain), (_, more), n = both
    [a], [b] = plain(metrics=["kills", "paid_kills"]), more(metrics=["kills", "paid_kills"])
    assert b["kills"] == a["kills"] + n and b["paid_kills"] == a["paid_kills"]


def test_every_kill_rate_reads_the_kills_that_paid(both):
    (_, plain), (_, more), _ = both
    assert more(metrics=RATES) == plain(metrics=RATES)
    [r] = more(metrics=["combat_s", "paid_kills", "combat_seconds_per_kill"],
               where=[{"dimension": "session_id", "op": "is not null"}])
    assert r["combat_seconds_per_kill"] == pytest.approx(r["combat_s"] / r["paid_kills"])


def test_the_fallback_kill_speed_counts_the_kills_that_paid(both):
    db, more = both[1]
    got = db.execute("""SELECT ks.kills, COUNT(r.rec_id) FILTER (WHERE r.xp_reward > 0) FROM kill_speed ks
        LEFT JOIN records r ON r.kind = 'kill' AND r.session_id = ks.session_id AND r.level IS ks.level
        WHERE ks.basis = 'recorder' GROUP BY ks.session_id, ks.level, ks.kills""").fetchall()
    assert got and all(k == paid for k, paid in got)
    assert {r["kill_speed_basis"] for r in more(metrics=["kill_speed_s"], group_by=["kill_speed_basis"])} >= {
        "recorder"}

