"""Two answers the recovery drill (2026-11-22) tripped on, on a real history
restored twice into empty servers: `players` gave another top 20 on every
call over the same events, and `zones` failed outright on a character
whose XP rows in one zone carried no `xp_gained`. A stub store answers
the tools' queries; the rows are made up."""

from __future__ import annotations

from tests.mcp import fakes
from wowstats import stores
from wowstats.mcp import common, tools
from wowstats.mcp.store import Store


class Rows:
    """A store that answers each query from the first (needle, rows) pair it contains."""

    def __init__(self, *pairs):
        self.pairs = pairs

    def logs(self, query, start=None, end=None, limit=None):
        return next((list(rows) for needle, rows in self.pairs if needle in query), [])


def ctx(store):
    return tools.Ctx(store=store)


def test_players_breaks_ties_the_same_way_whatever_order_the_store_answers():
    # Five players met once, on the same day, in the same context: a tie on
    # days, grouped and sightings. VictoriaLogs' stats rows come in no set
    # order, so the top `limit` used to change from one call to the next.
    met = [{"player": f"P{i}-Realm", "context": "seen", "_time": "2026-11-20T00:00:00Z", "n": "1"} for i in range(5)]
    info = [{"player": f"P{i}-Realm", "last_seen": f"2026-11-20T1{i}:00:00Z"} for i in range(5)]
    answers = []
    for order in (met, met[::-1], met[2:] + met[:2]):
        store = Rows(("count_uniq(source_id) as n", order), ("max(_time) as last_seen", info))
        answers.append(tools.t_players(ctx(store), {"char": "Me-Realm", "limit": 3})["players"])
    assert answers[0] == answers[1] == answers[2]
    # Among equals, the one seen last comes first.
    assert [p["player"] for p in answers[0]] == ["P4-Realm", "P3-Realm", "P2-Realm"]


def test_zones_reads_a_sum_over_no_values_as_nothing():
    # One XP bar reading (no change to measure: no xp_gained) and kills: the
    # zone's XP sums no values, so it is 0 and its XP an hour unknown.
    def at(m):
        return f"2026-11-20T18:{m:02d}:00.000Z"

    raw = ([{"_time": at(0), "feed": "wow-recorder", "kind": "zone", "zone": "Durotar", "source_id": "rec:1:1:0"}]
           + [{"_time": at(1 + i), "feed": "wow-recorder", "kind": "xp", "level": 5, "xp": 100 * i, "xp_max": 2000,
               "zone": "Durotar", "source_id": f"rec:1:1:{1 + i}"} for i in range(1)]
           + [{"_time": at(5 + i), "feed": "wow-recorder", "kind": "kill", "level": 4, "zone": "Durotar",
               "source_id": f"rec:1:1:{5 + i}"} for i in range(4)])
    fake = fakes.FakeStores(logs=[], metrics=[], raw=raw, char="Me-Realm")
    try:
        out = tools.t_zones(tools.Ctx(store=Store(vl_url=fake.url)), {"char": "Me-Realm"})
    finally:
        fake.close()
    (z,) = out["zones"]
    assert (z["zone"], z["xp"], z["kill_records"], z["questing_xp_per_hour"]) == ("Durotar", 0, 4, None)


def test_num_and_opt_num_never_hand_back_a_nan():
    for mod in (stores, common):  # the tools' num is common's; their opt_num is stores'
        assert mod.num("NaN") == 0.0
        assert mod.num("Inf", default=1.0) == 1.0
        assert mod.num("2.5") == 2.5
    assert stores.opt_num("NaN") is None
    assert stores.opt_num("-Inf") is None


class _Zones:
    """A layer stand-in for t_zones: one zone with 20 paid kills (6,000 kill XP of 9,000) over an hour, and 25
    combat-log kills in 500 fight seconds; the Recorder's pulls 40% downtime."""

    def __init__(self, fights=True):
        self.fights = fights

    def ask(self, metrics, **q):
        if "fight_s" in metrics:
            return [{"zone": "Mount Hyjal", "fight_s": 500.0, "fight_kills": 25}] if self.fights else []
        if metrics == ["kill_xp"]:
            return [{"zone": "Mount Hyjal", "kill_xp": 6000}]
        if metrics == ["zone_level_s"]:
            return [{"zone": "Mount Hyjal", "zone_level_s": 3600}]
        if "pulls" in metrics:
            return [{"pulls": 30, "pull_down_share": 0.4, "pull_gap_s_median": 20, "pull_s_median": 15}]
        return [{"zone": "Mount Hyjal", "zone_s": 3600, "zone_visits": 1, "xp_gained": 9000, "kill_records": 22,
                 "paid_kills": 20, "quests_done": 2, "deaths": 0, "xp_per_zone_hour": 9000.0}]


def test_zones_give_a_kill_only_rate_beside_the_questing_one(monkeypatch):
    from wowstats.mcp import chartools
    monkeypatch.setattr(chartools.R, "resolve_char", lambda ctx, args: "Me-Realm")
    monkeypatch.setattr(chartools.R, "metrics", lambda ctx, char: _Zones())
    out = chartools.t_zones(None, {"char": "Me-Realm"})
    (z,) = out["zones"]
    assert z["questing_xp_per_hour"] == 9000 and "grind" in out["rates_note"]
    # 6000 / 20 = 300 XP a kill; 500 / 25 = 20 s a kill; 300 x 3600 / 20 = 54,000 a fight hour; x (1 - 0.4).
    assert z["grind"] == {"kill_xp": 6000, "paid_kills": 20, "fight_s": 500, "fight_kills": 25, "xp_per_kill": 300,
                          "s_per_kill": 20.0, "xp_per_fight_hour": 54000, "xp_per_real_hour": 32400}
    assert out["between_pulls_share"] == 0.4 and "grind_unknown" not in out
    monkeypatch.setattr(chartools.R, "metrics", lambda ctx, char: _Zones(fights=False))
    out = chartools.t_zones(None, {"char": "Me-Realm", "from_level": 58, "to_level": 59})
    assert "grind" not in out["zones"][0] and "grind_unknown" in out
