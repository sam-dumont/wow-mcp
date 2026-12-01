"""Where a level's time went (wowstats.leveltime): the parts add up to the
level's played time, whatever the Recorder saw."""

from wowstats import leveltime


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
    assert leveltime.split(3600, 3000, 600, cases[0][3])["rest_s"] == 3000 - 600 - 900 - 60 - 120 - 30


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
    from wowstats import insights

    pull = "Pull one at a time."
    moves = insights.overview_moves({"moves": []}, {"findings": [
        {"kind": "deaths_zone", "action": pull, "title": "2 deaths in Feralas", "deaths": {"n": 2}, "weight": 2},
        {"kind": "deaths_zone", "action": pull, "title": "3 deaths in Tanaris", "deaths": {"n": 3}, "weight": 2,
         "zone": {"name": "Tanaris"}},
        {"kind": "deaths_zone", "action": pull, "title": "2 deaths in Duskwood", "deaths": {"n": 2}, "weight": 3,
         "zone": {"name": "Duskwood"}, "past": "About level 28, 17 levels ago."}]})
    assert [m["title"] for m in moves] == ["5 deaths in Feralas and Tanaris"]
    assert moves[0]["zone"] is None
