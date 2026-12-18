"""Where a level's time went (wow_forever_coach.leveltime): the parts add up to the
level's played time, whatever the Recorder saw."""

from wow_forever_coach import leveltime


def test_the_parts_add_up_to_the_played_time():
    cases = [
        (3600, 3000, 600, {"fighting_s": 900, "dead_s": 60, "flying_s": 120, "afk_s": 30}),
        (3600, 4000, 0, {"fighting_s": 900, "dead_s": 0, "flying_s": 0, "afk_s": 0}),  # online over /played
        (3600, None, 0, {}),  # no Recorder at that level: all of it not recorded
        (3600, 1000, 800, {"fighting_s": 900, "dead_s": 0, "flying_s": 0, "afk_s": 0}),  # overlaps clamp
    ]
    for played, online, dungeon, outside in cases:
        parts = leveltime.split(played, online, dungeon, outside)
        assert set(parts) == set(leveltime.PARTS)
        assert sum(parts.values()) == played
        assert min(parts.values()) >= 0
    assert leveltime.split(3600, None, 0, {})["unrecorded_s"] == 3600
    # A real hole (70 min of 2 h, coverage.a_gap): the rest is what the Recorder saw less the measured parts.
    hole = leveltime.split(7200, 3000, 600, cases[0][3])
    assert hole["unrecorded_s"] == 4200 and hole["rest_s"] == 3000 - 600 - 900 - 60 - 120 - 30


def test_verdict_and_tone_are_the_overviews():
    rows = {"online": [{"level": 10, "online_s": 3000, "dungeon_s": 0}], "out": [{"level": 10, "combat_s": 1000}],
            "ratio": [{"level": 10, "vs_route": 1.44}]}

    def ask(metrics, group_by, where):
        if "vs_route" in metrics:
            return rows["ratio"]
        return rows["online"] if "online_s" in metrics else rows["out"]

    got = leveltime.time_use(ask, [{"level": 10, "seconds": 3600, "partial": 0, "route_s": 2500}])
    lv = got["levels"][10]
    assert (lv["verdict"], lv["tone"], lv["ratio"]) == ("slower than Polestar's route", "mid", 1.44)
    assert got["slowest"] == 10
    assert sum(lv["parts"].values()) == 3600


def test_past_deaths_are_no_move_and_repeated_ones_merge():
    """Coordinator, 1 Dec 2026: deaths fifteen levels back are no to-do;
    the same advice over several zones is one line."""
    from wow_forever_coach import insights

    pull = "Pull one at a time."
    moves = insights.overview_moves({"moves": []}, {"findings": [
        {"kind": "deaths_zone", "action": pull, "title": "2 deaths in Feralas", "deaths": {"n": 2}, "weight": 2},
        {"kind": "deaths_zone", "action": pull, "title": "3 deaths in Tanaris", "deaths": {"n": 3}, "weight": 2,
         "zone": {"name": "Tanaris"}},
        {"kind": "deaths_zone", "action": pull, "title": "2 deaths in Duskwood", "deaths": {"n": 2}, "weight": 3,
         "zone": {"name": "Duskwood"}, "past": "About level 28, 17 levels ago."}]})
    assert [m["title"] for m in moves] == ["5 deaths in Feralas and Tanaris"]
    assert moves[0]["zone"] is None


def test_a_death_five_levels_back_is_past_and_four_is_not():
    """insights.PAST_LEVELS, applied by sanity_check (mark_past): the cut-off itself."""
    from wow_forever_coach import insights

    claims = [{"kind": "deaths_zone", "last_level": 25}, {"kind": "deaths_zone", "last_level": 26},
              {"kind": "deaths_zone", "last_level": None}, {"kind": "talents", "last_level": 10}]
    insights.mark_past(claims, 30)
    assert claims[0]["past"] == "About level 25, 5 levels ago."
    assert "past" not in claims[1] and "past" not in claims[2] and "past" not in claims[3]
    insights.mark_past(claims[1:2], None)
    assert "past" not in claims[1]


def test_pull_rows_fold_the_tail_and_name_zero():
    """killspeed.pull_rows: under PULL_TAIL one row a size, 0 in words; the
    tail (the layer's attackers >= PULL_TAIL) one "4 or more" row."""
    from wow_forever_coach import killspeed

    def r(n, fights):
        return {"attackers": n, "fights": fights, "fight_kills": fights, "fight_seconds_per_kill": 20.0,
                "lowest_health_pct": 50.0, "fight_deaths": 0}

    rows = [r(0, 3), r(1, 100), r(2, 30), r(3, 9), r(4, 2), r(6, 1), r(None, 5)]
    out = killspeed.pull_rows(rows, [r(None, 3)])
    assert [x["attackers"] for x in out] == [0, 1, 2, 3, killspeed.PULL_TAIL]
    assert out[0]["label"] == "none attacked you" and out[1]["label"] == "1 mob" and out[2]["label"] == "2 mobs"
    assert out[-1] == {**out[-1], "label": "4 or more mobs", "fights": 3, "or_more": True}
    assert killspeed.pull_rows(rows, [r(None, 0)])[-1]["attackers"] == 3  # an empty tail adds no row


def test_the_recorders_rounding_is_no_gap_and_a_hole_is():
    """Under coverage.a_gap (15 min and a tenth of the level) the seconds the
    Recorder missed are its rounding, in the rest; a real hole stays "Not
    recorded"; a level it never saw is all "Not recorded"."""
    small = leveltime.split(3600, 3586, 0, {"fighting_s": 1000})
    assert small["unrecorded_s"] == 0 and small["rest_s"] == 2600 and sum(small.values()) == 3600
    hole = leveltime.split(7200, 5400, 0, {"fighting_s": 1000})
    assert hole["unrecorded_s"] == 1800 and sum(hole.values()) == 7200
    assert leveltime.split(3600, None, 0, {})["unrecorded_s"] == 3600
