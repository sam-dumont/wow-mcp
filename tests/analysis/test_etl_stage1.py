"""The ETL check of 2026-11-29 (main against v0.13.5 on real rows): one
test per finding, each on a few hand-written records with invented names.

- A1: the text the shipper stamps on a record that is no zone record is a
  map's name it learned, never a subzone.
- A2: inside an inn the game's zone text is the building's name, on the
  zone's own map: the zone is the map's, the building the subzone.
"""

from __future__ import annotations

from datetime import UTC, datetime

from wowstats import forever
from wowstats.analysis import prep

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

    monkeypatch.setattr(prep, "TZ", ZoneInfo("Etc/GMT-3"))  # three hours ahead of UTC, no summer time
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
