"""The page's Fights block (wowstats.killspeed) and the Talents block's one
row per change (views.talent_rows): cheap unit tests on small inputs, no
store and no browser."""

from __future__ import annotations

from wowstats import coverage, killspeed
from wowstats.views import talent_rows

N = killspeed.MIN_FIGHTS


def side(fights, s_per_kill, deaths=0):
    return {"fights": fights, "kills": fights, "s_per_kill": s_per_kill, "deaths": deaths}


def test_the_combat_log_off_wins_over_every_other_rule():
    tip = killspeed.pick({"fix": coverage.COMBATLOG_FIX}, {"one": side(N, 10), "more": side(N, 20)}, {})
    assert tip == {"rule": "combatlog", "fix": coverage.COMBATLOG_FIX}


def test_a_rule_speaks_only_with_its_evidence():
    # Too few fights on one side, or a gap under GAP: no line, an observation.
    assert killspeed.pick({}, {"one": side(N - 1, 10), "more": side(N, 20)}, {}) is None
    assert killspeed.pick({}, {"one": side(N, 10), "more": side(N, 10.5)}, {}) is None
    assert killspeed.pick({}, {}, {}) is None


def test_bigger_pulls_slower_per_kill_say_pull_one():
    tip = killspeed.pick({}, {"one": side(N, 10), "more": side(N, 14)}, {})
    assert tip["rule"] == "pull_one" and tip["gap"] == 0.4


def test_bigger_pulls_faster_say_pull_more_only_without_a_death_in_them():
    assert killspeed.pick({}, {"one": side(N, 14), "more": side(N, 10)}, {})["rule"] == "pull_more"
    assert killspeed.pick({}, {"one": side(N, 14), "more": side(N, 10, deaths=1)}, {}) is None


def test_the_wider_gap_wins_between_pull_size_and_mob_level():
    tip = killspeed.pick({}, {"one": side(N, 10), "more": side(N, 12)},
                         {"above": side(N, 15), "at": side(N, 10)})
    assert tip["rule"] == "mobs_at_level" and tip["gap"] == 0.5
    # Mobs above the level that die faster are no reason to move.
    assert killspeed.pick({}, {}, {"above": side(N, 8), "at": side(N, 10)}) is None


def test_no_copy_is_unknown_with_the_combat_logs_fix():
    a = killspeed.answer(None)
    assert a["basis"] is None and a["coverage"]["fix"] == coverage.COMBATLOG_FIX


class FakeRun:
    """A copy's run(query): answers by the first metric asked."""

    def __init__(self, by_metric: dict):
        self.by_metric = by_metric

    def __call__(self, q):
        rows = self.by_metric.get(q["metrics"][0], [])
        cols = list(rows[0]) if rows else q["metrics"]
        return {"columns": cols, "rows": [list(r.values()) for r in rows], "more": False}


def test_without_a_fight_the_recorders_pulls_answer_with_that_basis():
    run = FakeRun({"kill_speed_combat_s": [{"kill_speed_combat_s": 25.83, "kill_speed_paid_kills": 412,
                                            "kill_speed_combat_seconds": 10642.0}],
                   "pulls": [{"pulls": 300, "pull_s_median": 21.04}]})
    a = killspeed.answer(run)
    assert a["basis"] == "recorder" and a["s_per_kill"] == 25.8 and a["kills"] == 412
    assert a["recorder"] == {"pulls": 300, "pull_s_median": 21.0}
    assert a["do"]["rule"] == "combatlog"  # no fight at all: the log was never on


def test_with_neither_source_it_is_unknown():
    a = killspeed.answer(FakeRun({}))
    assert a["basis"] is None and "s_per_kill" not in a


def change(t, source, gained=(), dropped=(), start=None, after=()):
    return {"t": t, "source": source, "window_start": start, "window_s": 0 if start is None else 3600,
            "gained": [{"name": n, "spell": 1, "from": f, "to": to} for n, f, to in gained],
            "dropped": [{"name": n, "spell": 1, "from": f, "to": to} for n, f, to in dropped],
            "after": list(after)}


def test_one_move_seen_by_four_sources_is_one_row():
    pen = [("Penance", 0, 1)]
    out = talent_rows([
        change("2026-11-26T09:39:00Z", "wowsims", pen, start="2026-11-25T13:55:00Z", after=[1]),
        change("2026-11-26T09:16:00Z", "altoholic", [("Penance", None, None)], start="2026-11-25T21:56:00Z"),
        change("2026-11-25T22:36:00Z", "foreverdb", pen, start="2026-11-25T13:45:00Z", after=[1]),
        change("2026-11-25T22:36:00Z", "recorder", [("Penance", None, None)]),
    ])
    assert {c["row"] for c in out} == {0}
    assert out[0]["after"]  # the one with points per tree leads the row


def test_a_rank_up_whose_window_touches_the_first_rank_is_its_own_row():
    out = talent_rows([
        change("2026-11-26T22:33:00Z", "foreverdb", [("Shadow Reach", 1, 2)], start="2026-11-26T17:05:00Z", after=[1]),
        change("2026-11-26T17:05:00Z", "wowsims", [("Shadow Reach", 0, 1)], start="2026-11-26T09:39:00Z", after=[1]),
    ])
    assert [(c["row"], c["gained"][0]["to"]) for c in out] == [(0, 2), (1, 1)]


def test_the_same_talent_on_days_apart_is_two_rows():
    pen = [("Penance", None, None)]
    out = talent_rows([change("2026-11-28T10:00:00Z", "recorder", pen), change("2026-11-25T10:00:00Z", "recorder", pen)])
    assert [c["row"] for c in out] == [0, 1]
