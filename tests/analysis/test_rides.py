"""A ride is a boat, a zeppelin or a tram Polestar lists, never the flag alone.

The Recorder raises its ride flag whenever the position moves while the
player's own speed is 0 (Polestar_Recorder World.lua): aboard a boat, and
also at a stop in a fight. The first analyst A/B read 84 "rides" inside one
zone, about 4 h. Polestar ships the real routes (Nav/TravelData.lua, in the
route reference), so a ride is read against them, each source in turn
(prep._rides): the flag raised at a dock to the route's other end, the
positions when the flag ends elsewhere, and the positions alone for the
tram, where the game gives no position and so no flag.
"""

from __future__ import annotations

from datetime import UTC, datetime

from wow_forever_coach import route
from wow_forever_coach.analysis import prep

CHAR = "Testrides-Fixture"
T0 = 1794900000
# Polestar's docks and stations as a record's map point (uiMap, x, y): Menethil Harbor's boat to Auberdine
# and Auberdine's end of it, the tram's platform in Ironforge and in Stormwind.
MENETHIL, AUBERDINE = (1437, 4.71, 56.95), (1439, 32.39, 43.87)
TRAM_IF, TRAM_SW = (1455, 78.03, 51.38), (1453, 69.58, 30.27)


def _play(*recs: tuple) -> list[dict]:
    """One login, then each record: (seconds in, kind, (map, x, y), more fields)."""
    def rec(s: float, kind: str, n: int, at: tuple = (), **kw) -> dict:
        place = dict(zip(("map_id", "x", "y"), at, strict=False))
        return {"_time": datetime.fromtimestamp(T0 + s, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "char": CHAR,
                "feed": "wow-recorder", "kind": kind, "source_id": f"rec:aa:1:{n}", **place, **kw}

    return [rec(0, "session", 1, level=30), rec(0, "zone", 2, zone="Wetlands"),
            *(rec(s, kind, 3 + i, at, **(more[0] if more else {})) for i, (s, kind, at, *more) in enumerate(recs)),
            rec(900, "xp", 99, xp=10, xp_max=100)]


def _read(rows: list[dict]) -> tuple:
    db = prep.build(rows, CHAR, route.reference())
    return (db.execute("SELECT detail, dur_s FROM spans WHERE kind='ride' ORDER BY t0").fetchall(),
            db.execute("SELECT ride_route, SUM(ride_began), SUM(dur_s) FROM timeline WHERE ride = 1 "
                       "GROUP BY 1 ORDER BY 1").fetchall(),
            db.execute("SELECT COUNT(*) FROM records WHERE kind='ride' AND on_flag = 1").fetchone()[0])


def test_a_flag_from_a_dock_to_the_routes_other_end_is_a_ride_and_names_it():
    on, off = {"on": "true"}, {"on": "false"}
    spans, timeline, _ = _read(_play((60, "ride", MENETHIL, on), (210, "ride", AUBERDINE, off)))
    assert spans == [("boat-menethil-auberdine", 150.0)]
    assert timeline == [("boat-menethil-auberdine", 1, 150.0)]
    # The flag ends elsewhere: a hearth cast on deck, the flag off 100 s later in Ironforge. The positions
    # are the next source: the ride ends at the last one off Auberdine, not 4 h later and not never.
    spans, timeline, _ = _read(_play((60, "ride", MENETHIL, on), (160, "pos", (1439, 31.0, 44.5), {"speed": 0}),
                                     (170, "pos", (1439, 32.2, 43.9), {"speed": 0}),
                                     (270, "ride", (1455, 50.0, 50.0), off)))
    assert spans == [("boat-menethil-auberdine", 110.0)] and timeline == [("boat-menethil-auberdine", 1, 110.0)]


def test_a_flag_in_a_fight_is_no_ride():
    # Mid-zone, 12 s, the character knocked back in a fight: the flag stays a record, nothing more.
    # Then the dock, with the flag off in the same harbour: boarded and stepped off, no crossing.
    on, off = {"on": "true"}, {"on": "false"}
    spans, timeline, flags = _read(_play((60, "ride", (1437, 50.2, 50.1), on), (72, "ride", (1437, 50.3, 50.1), off),
                                         (300, "ride", MENETHIL, on), (306, "ride", (1437, 4.9, 57.0), off)))
    assert spans == [] and timeline == [] and flags == 2


def test_the_tram_raises_no_flag_and_is_read_from_the_positions_at_its_stations():
    # The game gives no position inside the Deeprun Tram: the last one on Ironforge's platform, the next
    # one on Stormwind's, 95 s later, the wait on the platform in it.
    spans, timeline, flags = _read(_play((60, "pos", (1455, 50.0, 50.0), {"speed": 7}),
                                         (120, "pos", TRAM_IF, {"speed": 7}),
                                         (215, "zone", TRAM_SW, {"zone": "Stormwind City"}),
                                         (260, "pos", (1453, 60.0, 40.0), {"speed": 7})))
    assert spans == [("tram-stormwind-ironforge", 95.0)] and flags == 0
    assert timeline == [("tram-stormwind-ironforge", 1, 95.0)]


def test_unflagged_ride_at_reach_across_a_negative_stripe_uses_first_matching_route():
    trips = {"frames": {"1": [0, 0, 1000, -500, 500]}, "graph": {"transports": [
        ["first", "", [0, -100, 0], [0, 400, 0]], ["second", "", [0, 0, 0], [0, 400, 0]]
    ]}}
    rows = [{"kind": "pos", "map_id": 1, "x": 0, "y": y} for y in (50, 90)]
    assert prep._rides(rows, [1, 1], trips) == ({0: "first"}, {1})
    rows[0]["y"] = 50.1  # 101 yards from the first dock
    assert prep._rides(rows, [1, 1], trips) == ({0: "second"}, {1})


def test_unmapped_position_breaks_dock_adjacency_but_missing_position_does_not():
    rows = _play((60, "pos", TRAM_IF), (90, "pos", (999999, 50, 50)), (155, "pos", TRAM_SW))
    trips = route.reference().trips
    assert prep._rides(rows, [1] * len(rows), trips) == ({}, set())
    del rows[3]["x"]
    assert prep._rides(rows, [1] * len(rows), trips) == ({2: "tram-stormwind-ironforge"}, {4})
