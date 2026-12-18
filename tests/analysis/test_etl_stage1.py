"""The ETL check of 2026-11-29 (main against v0.13.5 on real rows): one
test per finding, each on a few hand-written records with invented names.

- A1: the text the shipper stamps on a record that is no zone record is a
  map's name it learned, never a subzone.
- A2: inside an inn the game's zone text is the building's name, on the
  zone's own map: the zone is the map's, the building the subzone.
"""

from __future__ import annotations

from datetime import UTC, datetime

from wow_forever_coach import forever
from wow_forever_coach.analysis import prep

CHAR = "Teststage-Fixture"
T0 = 1794900000.0


def iso(s: float) -> str:
    return datetime.fromtimestamp(T0 + s, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rec(s: float, kind: str, **f) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-recorder", "kind": kind,
            "source_id": f"rec:stage:1:{int(s * 10)}", **f}


def test_a_stamped_map_name_is_no_subzone_and_a_building_is_no_zone(monkeypatch):
    # The client's tables: map 7001 is the zone Mistvale, and Mistvale and
    # Glasshaven are areas. The Rusty Flagon (an inn) is in neither.
    monkeypatch.setattr(forever, "ui_map", lambda m: {7001: "Mistvale"}.get(int(m)))
    monkeypatch.setattr(forever, "area_id", lambda n: {"Mistvale": 1, "Glasshaven": 2}.get(n))
    db = prep.build([
        rec(0, "session", level=20),
        rec(1, "map", map_id=7001, map_type=3, left=10, right=0, top=10, bottom=0),
        rec(2, "zone", zone="Mistvale", subzone="Fernbrook", map_id=7001),
        # The shipper learned "Glasshaven" for the map in that run and stamped it.
        rec(10, "kill", npc_id=1, zone="Glasshaven", map_id=7001),
        # Into the inn: the game names the building, with no subzone.
        rec(20, "zone", zone="The Rusty Flagon", map_id=7001),
        rec(30, "turnin", quest_id=5, zone="Mistvale", map_id=7001),
        rec(31, "pos", map_id=7001, x=1, y=1, zone="Mistvale"),
        # A city the client knows as an area, on the same map: its text stands.
        rec(40, "zone", zone="Glasshaven", subzone="The Spire", map_id=7001),
        rec(50, "kill", npc_id=2, zone="Mistvale", map_id=7001),
    ], CHAR)
    got = db.execute("SELECT kind, zone, subzone FROM records WHERE kind IN ('kill', 'turnin') ORDER BY rec_id")
    assert got.fetchall() == [("kill", "Mistvale", "Fernbrook"),
                              ("turnin", "Mistvale", "The Rusty Flagon"),
                              ("kill", "Glasshaven", "The Spire")]
    assert db.execute("SELECT zone FROM positions").fetchall() == [("Mistvale",)]
    assert db.execute("SELECT detail, dur_s FROM spans WHERE kind = 'zone' ORDER BY t0").fetchall() == [
        ("Mistvale|Fernbrook", 18.0), ("Mistvale|The Rusty Flagon", 20.0), ("Glasshaven|The Spire", 10.0)]
    # The timeline names the same places as the spans, second for second.
    assert db.execute("SELECT zone, subzone, SUM(dur_s) FROM timeline WHERE zone IS NOT NULL GROUP BY 1, 2 "
                      "ORDER BY MIN(t0)").fetchall() == [
        ("Mistvale", "Fernbrook", 18.0), ("Mistvale", "The Rusty Flagon", 20.0), ("Glasshaven", "The Spire", 10.0)]


def test_agg_hour_counts_the_positions_in_the_local_hour(monkeypatch):
    """B1: SQLite's strftime turns "08:59:50+01:00" into UTC, so the walked
    yards of 08:59 local went to hour 7, a key the other aggregates don't
    have, and were dropped."""
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(prep.base, "TZ", ZoneInfo("Etc/GMT-3"))  # three hours ahead of UTC, no summer time
    db = prep.build([
        rec(0, "session", level=20),
        rec(1, "map", map_id=7001, map_type=3, left=100, right=0, top=100, bottom=0),
        rec(2, "zone", zone="Mistvale", map_id=7001),
        rec(10, "pos", map_id=7001, x=10, y=10),
        rec(20, "pos", map_id=7001, x=10, y=40),
        rec(30, "pos", map_id=7001, x=50, y=40),
    ], CHAR)
    hour = datetime.fromtimestamp(T0, ZoneInfo("Etc/GMT-3")).hour
    assert db.execute("SELECT hour_local, positions, distance_yd FROM agg_hour").fetchall() == [(hour, 3, 70.0)]


def test_a_flight_whose_landing_is_stored_ends_at_it_whatever_came_between():
    """E1 (review of sam-dumont/wow-mcp#409): the lost landing's rule ended every flight at the
    first record that can't happen in the air. A quest a party member shares
    in the air is an accept: the flight was cut at it and the game's own
    seconds dropped. A stored landing wins; the rule is for a lost one."""
    from wow_forever_coach.stores import taxi_time

    rows = [rec(0, "session", level=20), rec(1, "zone", zone="Mistvale"), rec(100, "taxi", from_node=1, to_node=2),
            rec(150, "accept", quest_id=9), rec(200, "land", seconds=100), rec(300, "kill", npc_id=1)]
    f, = taxi_time(rows, [(T0, T0 + 300)])
    assert (f["end"] - T0, f["secs"], f["land"] is not None) == (200.0, 100.0, True)
    db = prep.build([dict(r) for r in rows], CHAR)
    assert db.execute("SELECT seconds FROM records WHERE kind = 'taxi'").fetchone() == (100.0,)
    assert dict(db.execute("SELECT kind, SUM(dur_s) FROM spans WHERE kind IN ('zone', 'taxi') GROUP BY 1")) == {
        "taxi": 100.0, "zone": 199.0}


def test_a_flight_with_a_lost_landing_is_air_time_once():
    """B2: the timeline ended such a flight at the first record that can't
    happen in the air, the zone records' time only at a stored landing: its
    seconds counted as air and as zone."""
    from wow_forever_coach.stores import taxi_time, zone_time

    rows = [
        rec(0, "session", level=20), rec(1, "zone", zone="Mistvale"),
        rec(100, "taxi", from_node=1, to_node=2), rec(120, "zone", zone="Overflown"), rec(150, "zone", zone="Glasshaven"),
        rec(200, "pos", map_id=7001, x=1, y=1),  # on the ground: the landing record never came
        rec(300, "kill", npc_id=1),
    ]
    spans = [(T0, T0 + 300)]
    # One rule, in stores: a reader with every record of the sessions gets the flight's end.
    assert [f["end"] - T0 for f in taxi_time(rows, spans)] == [200.0]
    assert [(z["zone"], z["secs"]) for z in zone_time(rows, spans, whole=True)] == [
        ("Mistvale", 99.0), ("Overflown", 0.0), ("Glasshaven", 100.0)]
    # A reader with the flight records alone can't tell: nothing ends it, nothing is cut.
    flights = [r for r in rows if r["kind"] in ("zone", "taxi", "land")]
    assert [f["end"] for f in taxi_time(flights)] == [None]
    assert [z["secs"] for z in zone_time(flights, spans)] == [119.0, 30.0, 150.0]
    # The prepared tables read that one rule: zone time plus air time is the time online.
    db = prep.build([dict(r) for r in rows], CHAR)
    by_kind = dict(db.execute("SELECT kind, SUM(dur_s) FROM spans WHERE kind IN ('zone', 'taxi') GROUP BY 1"))
    assert by_kind == {"taxi": 100.0, "zone": 199.0}
    assert db.execute("SELECT SUM(dur_s), SUM(dur_s * taxi) FROM timeline WHERE zone IS NOT NULL").fetchone() == (
        299.0, 100.0)
    assert dict(db.execute("SELECT zone, SUM(dur_s) FROM timeline WHERE taxi = 0 AND zone IS NOT NULL "
                           "GROUP BY 1")) == {"Mistvale": 99.0, "Glasshaven": 100.0}


def test_a_counted_bag_read_stands_over_an_uncounted_one_of_the_same_time():
    """B3: an older shipper's row lists the bag's item ids, a newer one's the
    counts too, both dated by the same saved file. The row whose source id
    sorted last stood, so the history said "held, count unknown" where the
    count is stored."""
    from wow_forever_coach.analysis import state

    def bags(sid: str, **f) -> dict:
        return {"feed": "wow-bags", "char": CHAR, "_time": iso(0), "_t": T0, "source_id": sid, **f}

    rows = [bags("bags:x:1", bags="[900001, 900002]", bags_n="[[900001, 5], [900002, 1]]"),
            bags("bags:x:9", bags="[900001, 900002]")]  # ids only, and the greater source id
    for order in (rows, rows[::-1]):
        got = {s["key"]: s["value"] for s in state.spans(state.reads(order)) if s["kind"] == "bag"}
        assert got == {"900001": "5", "900002": "1"}


def test_two_spans_of_one_value_in_a_session_are_two_rows_told_apart():
    """state_by_session had no start time: solo, a party, solo again in one
    session gave two rows equal in every column (122 on real rows)."""
    db = prep.build([
        rec(0, "session", level=20), rec(10, "group", size=0, raid="false"),
        rec(100, "group", size=3, raid="false"), rec(200, "group", size=0, raid="false"),
        rec(300, "kill", npc_id=1),
    ], CHAR)
    rows = db.execute("SELECT value, held, from_t - ? FROM state_by_session WHERE kind = 'group' ORDER BY from_t",
                      (T0,)).fetchall()
    assert rows == [("0", "changed_inside", 10.0), ("3", "changed_inside", 100.0), ("0", "changed_inside", 200.0)]
    n, distinct = db.execute("SELECT (SELECT COUNT(*) FROM state_by_session), (SELECT COUNT(*) FROM "
                             "(SELECT DISTINCT * FROM state_by_session))").fetchone()
    assert n == distinct


def test_the_level_and_session_lookups_read_what_one_read_per_time_reads():
    """prep._at_lookups (the level and login span of each fight, searched
    in one read of each table) against _level_then and _session_at's own
    read per time: equal at every record's time, just before and after it,
    on ties, before the first record and past a session's end."""
    db = prep.build([
        rec(0, "session", level=20),
        rec(5, "kill", npc_id=1, level=20),
        rec(5, "kill", npc_id=2, level=21),  # a tie: the last one wins, as the index walks them
        rec(60, "level", level=22),
        rec(4000, "session", level=22),  # a new login after a silence
        rec(4100, "kill", npc_id=3),
    ], CHAR)
    level_then, session_at = prep._at_lookups(db)
    times = sorted({T0 + s + d for s in (-50, 0, 5, 60, 2000, 4000, 4100, 9000) for d in (-0.5, 0, 0.5)})
    assert [level_then(t) for t in times] == [prep._level_then(db, t) for t in times]
    assert [session_at(t) for t in times] == [prep._session_at(db, t) for t in times]
    assert {session_at(t) for t in times} - {None}  # the spans were found


def test_the_online_time_from_the_longest_span_back_is_the_whole_sum():
    """prep._online_in (the sum asked from the window's start less the
    longest span) against _online over the whole timeline: equal to the
    bit for windows inside, across and around a long span, an empty window
    and windows outside the history; and spans found at all."""
    db = prep.build([rec(0, "session", level=20), *(rec(s, "pos", x=s, y=1) for s in range(10, 600, 7)),
                     rec(4000, "session", level=20), rec(4005, "pos", x=1, y=1), rec(6000, "pos", x=2, y=2)], CHAR)
    db.execute("INSERT INTO timeline (t0, t1) VALUES (?, ?)", (T0 + 100, T0 + 5000))  # one span longer than the rest
    online = prep._online_in(db)
    edges = sorted({T0 + s + d for s in (-100, 0, 10, 99, 100, 300, 599, 3000, 4000, 4005, 5000, 6000, 9000)
                    for d in (-0.25, 0, 0.25)})
    windows = [(a, b) for a in edges for b in edges if b >= a]
    assert [online(a, b) for a, b in windows] == [prep._online(db, a, b) for a, b in windows]
    assert any(online(a, b) > 0 for a, b in windows)
