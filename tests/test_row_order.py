"""An answer never depends on the order a store hands rows back in.

VictoriaLogs returns a page in no order; SQLite in arrival order. Until
2026-11-29 the event cache kept the store's order, and the readers below
sorted by `_time` alone, so two records on one timestamp (the Recorder's
clock ticks in tenths of a second) were read in whatever order came back:
the demo's steps passed over were 57 on SQLite and 81 to 84 on VictoriaLogs,
a run's party 4 or 0. Each test hands the same rows over in several orders
and wants one answer: the one in the order the records were written."""

from __future__ import annotations

import random
from datetime import UTC, datetime

from wow_forever_coach import eventcache, insights, journal, logsql, stores, views
from wow_forever_coach.stores import HISTORY_START, parse_t

CHAR = "Testpriest-Fixture"
CF = 'char:in("Testpriest Fixture", "Testpriest-Fixture")'


def orders(rows: list[dict], n: int = 6) -> list[list[dict]]:
    """`rows` as written, reversed, and shuffled a few ways (copies: some
    readers sort in place)."""
    out = [list(rows), rows[::-1]]
    for seed in range(n):
        mixed = list(rows)
        random.Random(seed).shuffle(mixed)
        out.append(mixed)
    return [[dict(r) for r in o] for o in out]


def rec(t: str, idx: int, kind: str, **f) -> dict:
    return {"_time": t, "feed": "wow-recorder", "char": CHAR, "kind": kind, "source_id": f"rec:1:7:{idx}", **f}


# ------------------------------------------------------------------ the cache


class AnyOrderStore:
    """A store that answers a range in the order it was told to."""

    stream = "feed:wow-*"
    vl_url, vl_archive_url, hot_days = "http://vl.invalid", "", 89

    def __init__(self, rows):
        self.rows = rows

    def vl_direct(self, query, keys=(), ops=None, limit=0, start=None, end=None):
        lo, hi = start or HISTORY_START, end or datetime.now(UTC)
        return logsql.parse(query[len(self.stream) + 1:]).run([r for r in self.rows if lo <= parse_t(r["_time"]) <= hi])

    def vl_range(self, query, start, end, limit):
        q = logsql.parse(query[len(self.stream) + 1:])
        return q.run([r for r in self.rows if start <= parse_t(r["_time"]) <= end])[:limit]


def test_the_cache_hands_out_one_order_whatever_the_stores():
    tick = "2026-11-12T10:00:00.5Z"
    rows = [rec("2026-11-12T09:59:59Z", 1, "pos"),
            rec(tick, 2, "group", size="0"),
            rec(tick, 9, "step", step="4"),
            rec(tick, 10, "step", step="5"),  # as text, :10 sorts before :9
            rec(tick, 11, "group", size="4"),
            {"_time": tick, "feed": "wow-level", "char": CHAR, "source_id": "level:Testpriest-Fixture:22", "level": "22"},
            {"_time": tick, "feed": "wow-bags", "char": CHAR, "bags": "b"},  # no id: placed by its content
            {"_time": tick, "feed": "wow-bags", "char": CHAR, "bags": "a"},
            rec("2026-11-12T11:30:00Z", 12, "pos")]
    got = [eventcache.EventCache(AnyOrderStore(o)).rows(CHAR) for o in orders(rows)]
    assert all(g == got[0] for g in got)
    ids = [r.get("source_id") or r["bags"] for r in got[0]]
    assert ids == ["rec:1:7:1", "a", "b", "level:Testpriest-Fixture:22", "rec:1:7:2", "rec:1:7:9", "rec:1:7:10",
                   "rec:1:7:11", "rec:1:7:12"]


def test_two_copies_of_a_record_stand_by_revision_then_content():
    t = "2026-11-12T10:00:00Z"
    rows = [{"_time": t, "source_id": "level:A-B:22", "rev": "1", "xp": "10"},
            {"_time": t, "source_id": "level:A-B:22", "rev": "2", "xp": "30"},
            {"_time": t, "source_id": "level:A-B:22", "rev": "2", "xp": "20"}]
    for o in orders(rows):
        assert [r["xp"] for r in stores.in_write_order(o)] == ["10", "20", "30"]


# ------------------------------------------------------------------ guide steps


def test_two_steps_on_one_tick_are_no_jump():
    """The guide moves from step 3 to 4 to 5 in one tick, then to 6: nothing
    was passed over. Read as 5 then 4, step 5 counted as jumped at step 6."""
    tick = "2026-11-12T10:05:00.3Z"
    rows = [rec("2026-11-12T10:00:00Z", 1, "step", guide="g", step="3", reason="auto"),
            rec(tick, 2, "step", guide="g", step="4", reason="auto"),
            rec(tick, 3, "step", guide="g", step="5", reason="auto"),
            rec("2026-11-12T10:09:00Z", 4, "step", guide="g", step="6", reason="auto")]
    for o in orders(rows):
        st = views.build_steps(o, None, {})
        assert (st["total"], st["jumped_total"], st["skipped"]) == (4, 0, [])


def test_the_current_step_is_the_last_one_written():
    """Picking a guide writes the pick and its first step on one tick: the
    character is on step 1, not "picked a guide"."""
    tick = "2026-11-12T10:05:00.3Z"
    rows = [rec("2026-11-12T10:00:00Z", 1, "step", guide="old", step="9", reason="auto"),
            rec(tick, 2, "step", guide="g", step="", reason="pick"),
            rec(tick, 3, "step", guide="g", step="1", reason="auto")]
    for o in orders(rows):
        cur = insights.guide_following({}, None, o)["current"]
        assert (cur["guide"], cur["step"], cur["picked"]) == ("g", 1, False)


# ------------------------------------------------------------------ a run's party


def test_the_group_in_force_is_the_last_one_written():
    """Logging in inside a party writes "alone" and then the party of 4 on
    one tick. The run that starts two minutes later was run with 4: read
    the other way round it was "alone when it began" and lost its names."""
    tick = "2026-11-12T10:00:00Z"
    run = {"_time": "2026-11-12T10:02:00Z", "feed": "wow-dungeon", "name": "The Deadmines", "dungeon_id": "36",
           "level": "18", "seconds": "1800", "xp": "9000", "source_id": "dungeon:Testpriest-Fixture:1"}
    groups = [rec(tick, 3, "group", size="0", raid="false"), rec(tick, 11, "group", size="4", raid="false"),
              rec("2026-11-12T10:20:00Z", 30, "encounter", success="true")]
    mates = [{"_time": f"2026-11-12T10:00:0{i}Z", "feed": "wow-player", "player": f"Stranger{name}-Madeup",
              "context": "grouped", "level": "18", "source_id": f"player:helper:{name}"}
             for i, name in enumerate(["foo", "bar", "baz", "qux"], 1)]
    for g, m in zip(orders(groups), orders(mates), strict=True):
        def q(query: str, g=g, m=m) -> list[dict]:
            return [dict(run)] if "wow-dungeon" in query else m if "wow-player" in query else g

        [got] = insights.dungeon_runs(q, CF)
        assert (got["party_size"], got["bosses"], len(got["party"]), got["names_known"]) == (4, 1, 4, None)


# ------------------------------------------------------------------ lists shown in order


def test_the_journal_lists_two_hand_ins_of_one_tick_as_handed_in():
    tick = "2026-11-12T10:20:00.4Z"
    mins = [{"_time": f"2026-11-12T10:{m:02d}:00Z", "n": "5", "t0": f"2026-11-12T10:{m:02d}:00Z",
             "t1": f"2026-11-12T10:{m:02d}:59Z"} for m in range(30)]
    events = [rec("2026-11-12T10:00:01Z", 1, "session", level="30"),
              rec(tick, 5, "turnin", quest_id="631", quest_name="First"),
              rec(tick, 6, "turnin", quest_id="632", quest_name="Second"),
              rec(tick, 10, "turnin", quest_id="633", quest_name="Third")]
    for o in orders(events):
        [s] = journal.build(mins, [], o, [], [], [])
        assert [x["name"] for x in s["quests"]] == ["First", "Second", "Third"]


def test_the_loot_page_lists_two_loots_of_one_tick_as_looted(monkeypatch):
    from wow_forever_coach import items

    monkeypatch.setattr(items.Items, "get", lambda self, i: (f"Item {i}", 1))
    tick = "2026-11-12T10:05:00.2Z"
    loot = [rec(tick, 9, "loot", items="11:1", zone="Ashenvale"), rec(tick, 10, "loot", items="12:1", zone="Ashenvale"),
            rec(tick, 11, "loot", items="13:1", zone="Ashenvale")]
    for o in orders(loot):
        v = views.Views.__new__(views.Views)
        v._aliases = {}
        monkeypatch.setattr(v, "q", lambda q, o=o: o if "kind:=loot" in q else [], raising=False)
        monkeypatch.setattr(v, "char", lambda c: {"header": {"level": 25}, "levels": []}, raising=False)
        [group] = v.loot(CHAR)["groups"]
        assert [i["item_id"] for i in group["items"]] == [11, 12, 13]
