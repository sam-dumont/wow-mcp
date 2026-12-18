"""The leveling pace (owner, 2026-12-07: "We count fly"): XP per hour of
leveling, flights in; professions, town, AFK and the /played the Recorder
didn't see are their own hours, never in the pace. On made-up events with
known minutes of each kind (wow_forever_coach.analysis.activity, pages.pace)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from wow_forever_coach.analysis import activity, pages, prep
from wow_forever_coach.plan import facts

CHAR = "Testpace-Fixture"
T0 = 1794900000.0  # a whole minute


def iso(s: float) -> str:
    return datetime.fromtimestamp(T0 + s, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rec(s: float, kind: str, **f) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-recorder", "kind": kind,
            "source_id": f"rec:pace:{s}:{kind}", **f}


def split(s: float, level: int, seconds: int, xp: int) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-level", "source_id": f"level:{CHAR}:{level}",
            "level": level, "seconds": seconds, "xp": xp, "quests": 1, "kills": 1, "partial": False}


# Each level: (minutes, the record each minute holds). Combat minutes carry
# an XP reading. "flight" is a take-off, a sighting each minute in the air
# and the landing in its last minute; "afk" the flag, then positions until the next fight;
# "silent" minutes hold no record (the session goes on: under 330 s).
LEVELS = {
    9: (1000, [("combat", 10)]),
    10: (2000, [("combat", 30), ("questing", 10), ("flight", 5), ("town", 5), ("profession", 5)]),
    11: (3000, [("combat", 40), ("afk", 4), ("combat", 10), ("silent", 4), ("profession", 20), ("town", 6)]),
    12: (4000, [("combat", 50), ("move", 10), ("flight", 8), ("questing", 2)]),
}
KIND = {"questing": ("accept", {"quest_id": 1}), "town": ("vendor", {}), "profession": ("craft", {}),
        "move": ("pos", {"x": 0.5, "y": 0.5, "speed": 7}), "combat": ("kill", {"npc_id": 1})}
LEFT = 100  # each level ends with this much of its bar unread: the reading after the ding fills it


def history() -> tuple[list[dict], dict[int, dict]]:
    rows, want, m = [rec(0, "session", level=9, login=True), rec(1, "zone", zone="Westfall")], {}, 0
    for lv, (xp_max, plan) in LEVELS.items():
        start, xp, minutes = m, 50, {}
        combat_minutes = sum(n for k, n in plan if k == "combat")
        step = (xp_max - LEFT - 50) // combat_minutes
        for k, n in plan:
            minutes[k] = minutes.get(k, 0) + n
            for i in range(n):
                t = m * 60 + 1
                if k == "flight":
                    # A sighting in the air each minute (a position would
                    # mean the ground: stores.GROUNDED); landed in the last.
                    rows.append(rec(t, "taxi", from_node=1, to_node=2) if i == 0 else rec(t, "unit", npc_id=2))
                    if i == n - 1:
                        rows.append(rec(t + 29, "land", to_node=2))
                elif k == "afk":
                    rows.append(rec(t, "afk", on=True) if i == 0 else rec(t, "pos", x=0.5, y=0.5, speed=0))
                elif k != "silent":
                    kind, f = KIND[k]
                    rows.append(rec(t, kind, **f))
                    if k == "combat":
                        xp += step
                        rows.append(rec(t + 2, "xp", xp=xp, xp_max=xp_max))
                m += 1
        ding = (m - 1) * 60 + 30  # in the level's last minute
        nxt = LEVELS.get(lv + 1, (5000, []))[0]
        rows += [rec(ding, "level", level=lv + 1), split(ding, lv, (m - start) * 60, xp_max),
                 rec(ding + 1, "xp", xp=50, xp_max=nxt)]
        # The bar's gains at the level: 50 after the ding into it, the fights'
        # steps, and the rest of the bar to the ding (earned in the level's
        # minutes, read on the reading after it): the whole level's XP.
        want[lv] = {"xp": xp_max, **minutes}
    # Level 13 in play: a few fights.
    for _ in range(3):
        rows.append(rec(m * 60 + 1, "kill", npc_id=1))
        m += 1
    return rows, want


@pytest.fixture(scope="module")
def built():
    rows, want = history()
    return prep.build(rows, CHAR), want


def test_each_minute_is_put_in_the_first_class_that_holds():
    """afk > flight > profession > combat > questing > town > instance > move,
    by whole minutes of the clock; the flight runs its length, the AFK flag to
    the next activity or login."""
    def r(s, kind, **f):
        return {"_t": T0 + s, "kind": kind, **f}

    rec_ = [r(1, "kill"), r(2, "craft"),  # a craft in a fight's minute: profession
            r(61, "taxi", duration_s=150), r(121, "pos"), r(181, "pos"), r(241, "pos"),  # flight to 211 s
            r(301, "afk", on="true"), r(361, "pos"), r(421, "accept"),  # afk until the quest
            r(481, "cast", zone="Ironforge"), r(541, "trainer"), r(601, "zone", zone="Orgrimmar"),
            r(661, "enter"), r(721, "pos")]
    got = [c for _t, _s, _lv, c in activity.minutes(rec_, lambda t: 10, [1] * len(rec_))]
    assert got == ["profession", "flight", "flight", "flight", "move", "afk", "afk", "questing", "profession",
                   "town", "town", "instance", "move"]


def test_the_prep_keeps_the_minutes_by_level(built):
    db, want = built
    got = {(lv, c): n for lv, c, n in db.execute(
        "SELECT level, activity, COUNT(*) FROM activity GROUP BY level, activity")}
    for lv in (10, 11, 12):
        for k, n in want[lv].items():
            if k != "xp" and k != "silent":
                assert got.get((lv, k)) == n, (lv, k, got)


def test_the_pace_is_xp_over_leveling_time_with_the_rest_apart(built):
    db, want = built
    pc = pages.pace(facts.ask_on(db))
    assert pc["levels"] == [10, 11, 12] and pc["basis"] == "leveling"
    lev = sum(want[lv].get(k, 0) for lv in (10, 11, 12) for k in activity.LEVELING) * 60
    xp = sum(want[lv]["xp"] for lv in (10, 11, 12))
    assert pc["xp_per_hour"] == pytest.approx(xp / (lev / 3600))
    played = sum(sum(n for _k, n in LEVELS[lv][1]) * 60 for lv in (10, 11, 12))
    assert pc["per_played_hour"] == pytest.approx((2000 + 3000 + 4000) / (played / 3600))
    split = pc["time_split"]
    assert split["leveling"] == lev and split["flight"] == (5 + 8) * 60
    assert (split["profession"], split["town"], split["afk"]) == ((5 + 20) * 60, (5 + 6) * 60, 4 * 60)
    # The silent minutes are the /played the Recorder's minutes didn't hold.
    assert split["unrecorded"] == 4 * 60
    assert sum(split[k] for k in ("leveling", "profession", "town", "afk", "unrecorded")) == played
    assert pc["leveling_share"] == round(lev / played, 3)
    # The Pace tile: a level's leveling and played time, the rest in hours a level.
    pl = pages.pace_level(pc)
    assert (pl["levels"], pl["leveling_s"], pl["played_s"]) == (3, round(lev / 3), round(played / 3))
    assert (pl["profession"], pl["town"]) == (round(25 * 60 / 3 / 3600, 1), round(11 * 60 / 3 / 3600, 1))


def test_the_last_stretch_before_a_ding_counts_in_the_level():
    """XP and time cover one window, ding to ding: the bar filled between the
    last reading and the ding was earned in the level's counted minutes, so
    the pace counts it (leaving it out read 22,457 for 23,151 on real data)."""
    rows, want = history()
    db = prep.build(rows, CHAR)
    got = dict(db.execute("SELECT level, SUM(xp_gained) FROM xp WHERE level BETWEEN 10 AND 12 GROUP BY level"))
    assert got == {lv: LEVELS[lv][0] for lv in (10, 11, 12)} == {lv: want[lv]["xp"] for lv in (10, 11, 12)}


def test_without_the_recorder_on_the_levels_the_pace_is_the_played_one(built):
    """The leveling clock pairs the Recorder's XP readings with its minutes:
    a window level whose ding wasn't read on both sides falls back to XP
    over /played, said so (basis)."""
    db, _ = built
    db.execute("DELETE FROM xp WHERE level = 9 AND at_ding = 1")
    try:
        pc = pages.pace(facts.ask_on(db))
    finally:
        db.rollback()
    assert pc["basis"] == "played" and "time_split" not in pc
    assert pc["xp_per_hour"] == pc["per_played_hour"]


def test_the_cap_date_keeps_the_time_that_isnt_leveling(built):
    """state.pace: the hours to the cap at the leveling pace, and the
    calendar at the share of play that was leveling, so professions and town
    still take their part of each day (the date gets no rosier)."""
    import math
    from datetime import date, timedelta

    from wow_forever_coach import state
    from wow_forever_coach.analysis import semantic

    db, _ = built
    layer, ro = semantic.local(db)
    end = db.execute("SELECT MAX(t) FROM records").fetchone()[0]
    out = state.pace(lambda **q: semantic.rows(layer, ro, q), (layer, ro), date(2026, 12, 7), end, None)
    pc = pages.pace(facts.ask_on(db))
    assert out["xp_per_hour"] == round(pc["xp_per_hour"]) and out["per_played_hour"] == round(pc["per_played_hour"])
    assert out["time_split"] == pages.split_hours(pc["time_split"])
    assert out["hours_to_cap"] == round(out["xp_to_cap"] / out["xp_per_hour"], 1)
    share = pc["leveling_share"]
    assert out["play_hours_to_cap"] == round(out["xp_to_cap"] / out["xp_per_hour"] / share, 1)
    per_day = out["hours_per_day"]
    days = math.ceil(out["xp_to_cap"] / out["xp_per_hour"] / share / (db.execute(
        "SELECT SUM(dur_s) FROM timeline").fetchone()[0] / 3600 / state.DAYS))
    assert per_day > 0 and out["cap_lands"] == (date(2026, 12, 7) + timedelta(days=days)).isoformat()


def test_a_plan_to_the_cap_counts_its_days_on_the_play_hours():
    """plan_session's end at the cap: the play hours (leveling with the
    recent share of professions and town) over the hours a day."""
    from datetime import date

    from wow_forever_coach.mcp import plantools

    end, why = plantools.goal_end({"goals": []}, {"hours_to_cap": 10.0, "play_hours_to_cap": 14.0},
                                  date(2026, 12, 7), 2.0)
    assert end == date(2026, 12, 13) and why["days"]["f"] == "ceil(play_hours_to_cap / hours_per_day)"
