"""The event cache answers a query from the rows of the feed and kinds it
names, never from fewer rows than it matches: every answer equals the one a
walk of the character's whole history gives, rows in the same order
(wowstats.eventcache.candidates; the performance pass of 2026-11-29: one load
of the pages walked 58,000 rows 363 times)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_row_order import CF, CHAR, AnyOrderStore
from wowstats import eventcache, logsql

T0 = datetime(2026, 11, 12, 10, tzinfo=UTC)


def ev(minute: int, feed: str, kind: str | None = None, **f) -> dict:
    t = (T0 + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"_time": t, "char": CHAR, "feed": feed, "source_id": f"{feed}:{minute}", **({"kind": kind} if kind else {}),
            **f}


ROWS = [ev(0, "wow-recorder", "session", level="30"), ev(1, "wow-recorder", "kill", npc_id="1"),
        ev(2, "wow-recorder", "death", zone="Duskwood"), ev(3, "wow-level", level="30"),
        ev(4, "wow-recorder", "kill", npc_id="2"), ev(5, "wow-character", "played", level="30"),
        ev(6, "wow-character", level="30"), ev(7, "wow-recorder", "step", guide="g", step="1"),
        ev(70, "wow-recorder", "kill", npc_id="1"), ev(71, "wow-gear", items="[]"),
        ev(72, "wow-recorder", "death", zone="Westfall"), ev(73, "wow-recorder", "unit", npc_id="2")]

REC = f'feed:="wow-recorder" {CF}'
QUERIES = [
    f"{REC} kind:=kill | fields _time, npc_id, source_id",
    f"{REC} kind:in(kill, death) | fields _time, kind, source_id",
    f"{REC} kind:in(death, kill, death) | fields _time, kind",  # a value named twice: each row once
    f"{REC} kind:in(kill, nothing-of-the-kind) npc_id:=1 | stats by (npc_id) count() as n",
    f"{REC} kind:=taxi | fields _time",  # a kind with no row
    f"{REC} -kind:=kill | fields _time, kind",  # a negation narrows nothing by itself
    f"{REC} kind:* | stats by (kind) count() as n",
    f"{REC} kind:=death _time:[2026-11-12T10:00:00Z, 2026-11-12T10:30:00Z] | fields _time, zone",
    f'feed:in("wow-level", "wow-gear", "wow-recorder") {CF} level:* | fields _time, feed, level',
    f'feed:="wow-character" {CF} -kind:=played | fields _time, level, source_id',
    f'feed:="wow-character" {CF} kind:="" | fields _time, source_id',  # no kind at all
    f'feed:="wow-bags" {CF} | fields _time',  # a feed with no row
    f"{CF} -feed:wow-player -feed:wow-prices -feed:wow-combatlog",  # no feed named: every row
    f'feed:="wow-recorder" {CF} kind:in(kill, unit) | sort by (_time desc) | limit 2 | fields _time, kind',
]


@pytest.mark.parametrize("query", QUERIES)
def test_an_answer_is_the_whole_walks(query):
    cache = eventcache.EventCache(AnyOrderStore(ROWS[::-1]))
    got = cache.answer(f"feed:wow-* {query}")
    assert got == logsql.parse(f"feed:wow-* {query}").run(cache.rows(CHAR))
    assert got is not None


def test_a_query_walks_the_rows_of_its_feed_and_kinds_only():
    cache = eventcache.EventCache(AnyOrderStore(ROWS))
    rows, index, _ = cache._whole(CHAR)

    def walked(q: str) -> list[str]:
        return [r["source_id"] for r in eventcache.candidates(logsql.parse(f"feed:wow-* {q}").where, rows, index)]

    assert walked(f"{REC} kind:=death") == ["wow-recorder:2", "wow-recorder:72"]
    # Two kinds: their rows together, in the snapshot's order.
    assert walked(f"{REC} kind:in(unit, kill)") == ["wow-recorder:1", "wow-recorder:4", "wow-recorder:70",
                                                    "wow-recorder:73"]
    assert len(walked(REC)) == 8 and walked(f'feed:="wow-gear" {CF}') == ["wow-gear:71"]
    assert len(walked(f"{CF} -feed:wow-player -feed:wow-prices -feed:wow-combatlog")) == len(ROWS)


def test_the_index_follows_the_rows_when_they_change():
    rows = list(ROWS)
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    q = f"feed:wow-* {REC} kind:=death | fields source_id"
    assert [r["source_id"] for r in cache.answer(q)] == ["wow-recorder:2", "wow-recorder:72"]
    rows.append(ev(30, "wow-recorder", "death", zone="Elwynn Forest"))  # a late event, in an hour already read
    assert [r["source_id"] for r in cache.answer(q)] == ["wow-recorder:2", "wow-recorder:30", "wow-recorder:72"]
