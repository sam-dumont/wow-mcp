"""The page's Fights block (wow_forever_coach.killspeed) and the Talents block's one
row per change (views.talent_rows): cheap unit tests on small inputs, no
store and no browser."""

from __future__ import annotations

from wow_forever_coach import coverage, killspeed
from wow_forever_coach.views import talent_rows

N = killspeed.MIN_FIGHTS


def test_history_pages_keep_the_previous_boundary_for_tied_fight_starts():
    from contextlib import closing

    from wow_forever_coach.analysis import copies, duck, prep
    from wow_forever_coach.analysis.readable import TABLES

    with closing(prep.build([], "Testchar-Demo")) as db:
        db.executemany("INSERT INTO fights(t) VALUES (?)", [(i,) for i in range(killspeed.PAGE)])
        with closing(copies.Copy((), (), duck.mirror(db, TABLES), None)) as cp:
            run, size = killspeed.history_reader(cp)
            assert size > killspeed.PAGE
            assert run({"metrics": ["fights"]})["rows"] == [[killspeed.PAGE]]
        db.execute("INSERT INTO fights(t) VALUES (?)", (killspeed.PAGE - 1,))
        with closing(copies.Copy((), (), duck.mirror(db, TABLES), None)) as cp:
            run, size = killspeed.history_reader(cp)
            assert size == killspeed.PAGE and run == cp.run


def side(fights, s_per_kill, deaths=0):
    return {"fights": fights, "kills": fights, "s_per_kill": s_per_kill, "deaths": deaths}


def test_the_combat_log_off_wins_over_every_other_rule():
    tip = killspeed.pick({"fix": coverage.COMBATLOG_FIX}, {"one": side(N, 10), "more": side(N, 20)})
    assert tip == {"rule": "combatlog", "fix": coverage.COMBATLOG_FIX}


def test_a_rule_speaks_only_with_its_evidence():
    # Too few fights on one side, or a gap under GAP: no line, an observation.
    assert killspeed.pick({}, {"one": side(N - 1, 10), "more": side(N, 20)}) is None
    assert killspeed.pick({}, {"one": side(N, 10), "more": side(N, 10.5)}) is None
    assert killspeed.pick({}, {}) is None


def test_bigger_pulls_slower_per_kill_say_pull_one():
    tip = killspeed.pick({}, {"one": side(N, 10), "more": side(N, 14)})
    assert tip["rule"] == "pull_one" and tip["gap"] == 0.4


def test_bigger_pulls_faster_say_pull_more_only_without_a_death_in_them():
    assert killspeed.pick({}, {"one": side(N, 14), "more": side(N, 10)})["rule"] == "pull_more"
    assert killspeed.pick({}, {"one": side(N, 14), "more": side(N, 10, deaths=1)}) is None


def mob(vs, fights, secs):
    return {"target_level_vs_char": vs, "fights": fights, "fight_kills": fights, "fight_s": secs}


def test_mob_level_is_an_observation_on_the_mixs_band_never_a_line_to_do():
    # +1 and +2 count as at your level (fightmix.CON_AT), as the mix's figure does.
    obs = killspeed.mob_level([mob(3, 14, 14 * 26.2), mob(1, 100, 1700), mob(0, 238, 238 * 17.4)])
    assert obs["band"] == 3 and obs["above"]["fights"] == 14 and obs["at"]["fights"] == 338
    assert obs["said"].startswith("14 fights against mobs 3 or more levels above you took 26.2 s a kill; "
                                  "338 against mobs at your level or below took ")
    assert "pick" not in obs["said"].lower()
    # Under the like-for-like floor on a side: nothing said.
    assert killspeed.mob_level([mob(3, 4, 100), mob(0, 300, 5000)]) is None
    # Mobs above never make a line to do.
    assert killspeed.pick({}, {"one": side(N, 10), "more": side(N, 10)}) is None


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


def test_the_fights_block_says_what_the_setup_report_saw():
    """The page's Fights block carries the setup report's line (prepared with
    the block, as its coverage): no log on the PC, say so; nothing said, today's line."""
    none = {"folder": True, "files": 0, "newest": None, "version": None, "advanced": None, "readable": None}
    run = FakeRun({"kill_speed_combat_s": [{"kill_speed_combat_s": 25.83, "kill_speed_paid_kills": 412,
                                            "kill_speed_combat_seconds": 10642.0}]})
    a = killspeed.answer(run, setup=none)
    assert a["coverage"]["setup"] == "no_log" and a["do"] == {"rule": "combatlog", "fix": coverage.NO_LOG_FIX}
    assert killspeed.answer(None, setup=none)["coverage"] == {"state": "unavailable", "fix": coverage.NO_LOG_FIX,
                                                              "setup": "no_log"}
    assert killspeed.answer(run)["do"] == {"rule": "combatlog", "fix": coverage.COMBATLOG_FIX}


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
