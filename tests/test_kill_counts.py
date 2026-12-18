"""Which kills a number counts (audit 2026-11-28, F2). `kill_records` (once `kills`) is every kill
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
from wow_forever_coach import route
from wow_forever_coach.analysis import duck, prep, semantic
from wow_forever_coach.analysis.readable import TABLES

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
    # The combat log from the switch-on day only: before it, kill_speed reads the Recorder (its fallback). On
    # the whole demo every level with kills has fights since Polestar v0.4.5.2's route, and no row fell back.
    rows = [r for r in D.rows_for("combatlog-later") if r.get("char") in (D.CHAR, None)]
    kills = [r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") == "kill"]
    # One kill record in three again, paying nothing: tapped by another player, as the game writes it.
    unpaid = [{**{k: v for k, v in r.items() if k != "xp_reward"}, "source_id": r["source_id"] + ":unpaid",
               "tapped": "true"} for r in kills[::3]]
    return layer(rows), layer(rows + unpaid), len(unpaid)


RATES = ["combat_seconds_per_kill", "kills_per_combat_hour", "deaths_per_100_kills"]


def test_kill_records_and_the_kills_that_paid_are_two_counts(both):
    (_, plain), (_, more), n = both
    [a], [b] = plain(metrics=["kill_records", "paid_kills"]), more(metrics=["kill_records", "paid_kills"])
    assert b["kill_records"] == a["kill_records"] + n and b["paid_kills"] == a["paid_kills"]


def test_every_kill_rate_reads_the_kills_that_paid(both):
    (_, plain), (db, more), _ = both
    assert more(metrics=RATES) == plain(metrics=RATES)
    [r] = more(metrics=["combat_seconds_per_kill"])
    # Outside instances on both sides: inside one, a group's kills mostly carry no XP line.
    kills = db.execute(
        "SELECT COUNT(*) FROM records r WHERE r.kind = 'kill' AND r.xp_reward > 0 AND r.session_id IS NOT NULL AND "
        "(SELECT CASE WHEN r.t <= tl.t1 THEN tl.instance END FROM timeline tl WHERE tl.t0 < r.t ORDER BY tl.t0 DESC "
        "LIMIT 1) IS NULL").fetchone()[0]
    combat = db.execute("SELECT SUM(dur_s) FROM timeline WHERE combat = 1 AND instance IS NULL AND session_id IS "
                        "NOT NULL").fetchone()[0]
    assert r["combat_seconds_per_kill"] == pytest.approx(combat / kills, abs=0.0051)
    assert r["combat_seconds_per_kill_evidence"] == kills


def test_the_fallback_kill_speed_counts_the_kills_that_paid(both):
    db, more = both[1]
    # Outside instances, as every kill rate (the RATES test above): a dungeon's kills stay out.
    got = db.execute("""SELECT ks.kills, COUNT(r.rec_id) FILTER (WHERE r.xp_reward > 0) FROM kill_speed ks
        LEFT JOIN records r ON r.kind = 'kill' AND r.session_id = ks.session_id AND r.level IS ks.level
        AND (SELECT CASE WHEN r.t <= tl.t1 THEN tl.instance END FROM timeline tl WHERE tl.t0 < r.t
             ORDER BY tl.t0 DESC LIMIT 1) IS NULL
        WHERE ks.basis = 'recorder' GROUP BY ks.session_id, ks.level, ks.kills""").fetchall()
    assert got and all(k == paid for k, paid in got), [g for g in got if g[0] != g[1]]
    assert {r["kill_speed_basis"] for r in more(metrics=["kill_speed_combat_s"], group_by=["kill_speed_basis"])} >= {
        "recorder"}



# The id `kills` was retired for `kill_records` (owner, 2026-11-29: "Kills to
# kills record is okay"). A finding kept before names `kills` in its
# metric_query, its SQL's column and its placeholders: it keeps rendering,
# its number still counted over kill records (never recomputed over paid
# kills), through the one map semantic.RETIRED. A new question with `kills`
# is refused, naming both counts.
def test_a_new_question_for_kills_is_refused_naming_both_counts(both):
    from wow_forever_coach.analysis.sql import QueryError

    _, ask = both[0]
    with pytest.raises(QueryError) as e:
        ask(metrics=["kills"])
    assert "retired" in str(e.value) and "kill_records" in str(e.value) and "paid_kills" in str(e.value)


def test_a_finding_kept_with_kills_still_renders(both):
    from wow_forever_coach.analysis import definitions, verify

    db, _ = both[0]
    con = duck.mirror(db, TABLES)
    semantic.prepare(con)
    lay, ro = semantic.Layer(con), duck.ReadOnlyDuck(con)
    now = lay.compile({"metrics": ["kill_records"]})
    # As it was kept before the rename: the column, the query and the text say kills.
    old_sql = now["sql"].replace('"kill_records"', '"kills"').replace(" kill_records", " kills")
    stored = {"key": "old-kills", "title_template": "Kills", "claim_template": "You have {kills} kill records.",
              "sql": old_sql, "sql_params": now["params"], "metric_query": {"metrics": ["kills"]},
              "units": {"kills": "kill records"}, "holds": None}
    got, why = verify.recheck(stored, ro)
    assert got, why
    [want] = semantic.run(lay, ro, {"metrics": ["kill_records"]})["rows"]
    assert got["row"]["kills"] == want[0] and f"{want[0]:,}".replace(",", " ") in got["text"]
    assert verify.column_units({"metrics": ["kills"]}, "")["kills"] == "kill records"
    assert "metric:kill_records" in definitions.names_of(stored)


@pytest.mark.parametrize("old, new", [("seconds_per_kill", "quest_kill_pace_s"),
                                      ("seconds_per_kill_best", "quest_kill_pace_s"),
                                      ("kill_speed_s", "kill_speed_fight_s"),
                                      ("kill_speed_seconds", "kill_speed_fight_seconds"),
                                      ("kill_speed_kills", "kill_speed_fight_kills")])
def test_an_old_kill_speed_name_says_its_new_names_never_an_empty_answer(both, old, new):
    """0.13.5's seconds_per_kill (33.11 on the owner's data, ForeverDB's
    quest objectives) read empty on main, where the name had gone to the
    combat log's fights (regression check 2026-11-29). A new question gets
    the names to read; a kept finding reads its successor's definition."""
    from wow_forever_coach.analysis.sql import QueryError

    _, ask = both[0]
    with pytest.raises(QueryError) as e:
        ask(metrics=[old])
    msg = str(e.value)
    assert "renamed" in msg and all(n in msg for n in ("quest_kill_pace_s", "kill_speed_fight_s", "kill_speed_combat_s"))
    assert semantic.kept_name(old) == new
    ask(metrics=[new])  # the successor is a metric of today's layer
