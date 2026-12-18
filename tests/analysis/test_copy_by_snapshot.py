"""copies.of hands out the open copy while the event cache's snapshot is the
one it was built from, without reading the character's history again: every
call used to read all of it and hash it to learn nothing had changed (104
times in one walk of the tools, 2026-11-29). New, late or expired events
still give a new copy. The build itself is stubbed: these check which copy
comes back and what was read for it."""

from __future__ import annotations

import pytest

from tests.test_row_order import CHAR, AnyOrderStore, rec
from wow_forever_coach import eventcache
from wow_forever_coach.analysis import copies, prep


class CachedStore(AnyOrderStore):
    """A store that answers one character's queries from its event cache."""

    use_cache = True

    def __init__(self, rows, fresh_s: float = 0):
        super().__init__(rows)
        self.cache = eventcache.EventCache(self, fresh_s=fresh_s)

    def vl(self, query, keys=(), ops=None, limit=0):
        return self.cache.answer(query)


class Built:
    """What copies.of keeps of a copy, without the DuckDB behind it."""

    def __init__(self, key, probe, rows, as_of, snapshot=None):
        self.key, self.probe, self.as_of, self.n = key, probe, as_of, len(rows)
        self.snap, self.closed, self.users, self.used = None, False, 0, 0.0

    def close(self):
        self.closed = True


@pytest.fixture
def read(monkeypatch):
    """How many times the character's whole history was read and hashed."""
    n = {"query": 0, "probe": 0}
    query, probe = prep.query, copies.probe_of

    def counted_query(*a, **k):
        n["query"] += 1
        return query(*a, **k)

    def counted_probe(rows):
        n["probe"] += 1
        return probe(rows)

    monkeypatch.setattr(prep, "query", counted_query)
    monkeypatch.setattr(copies, "probe_of", counted_probe)
    monkeypatch.setattr(copies, "_build", Built)
    copies.clear()
    yield n
    copies.clear()


def rows3() -> list[dict]:
    return [rec("2026-11-12T10:00:00Z", 1, "session", level="30"), rec("2026-11-12T10:05:00Z", 2, "kill"),
            rec("2026-11-12T10:09:00Z", 3, "zone", zone="Duskwood")]


def test_the_same_snapshot_hands_out_the_copy_without_reading_the_history(read):
    st = CachedStore(rows3())
    first = copies.of(st, CHAR)
    assert (read["query"], read["probe"], first.n) == (1, 1, 3)
    for _ in range(5):  # each call still asks the store whether anything changed (fresh_s 0)
        assert copies.of(st, CHAR) is first
    assert (read["query"], read["probe"]) == (1, 1)


def test_new_events_still_give_a_new_copy(read):
    rows = rows3()
    st = CachedStore(rows)
    first = copies.of(st, CHAR)
    rows.append(rec("2026-11-12T10:07:00Z", 4, "death"))  # a late event, in an hour already read
    second = copies.of(st, CHAR)
    assert second is not first and first.closed and second.n == 4
    assert copies.of(st, CHAR) is second and read["query"] == 2
    del rows[0]  # an event gone (retention)
    third = copies.of(st, CHAR)
    assert third is not second and third.n == 3


def test_the_answer_still_says_which_data_it_read(read):
    st = CachedStore(rows3())
    copies.of(st, CHAR)
    with eventcache.reading() as seen:
        copies.of(st, CHAR)
    assert seen == {CHAR: "2026-11-12T10:09:00Z"}  # as rows() records it, though no row was handed out


def test_a_copy_built_from_rows_a_caller_read_is_found_by_its_content_once(read):
    """The planner hands in the rows it already read: no snapshot is known
    for that copy. The next plain call checks it once by content, then by
    the snapshot."""
    st = CachedStore(rows3())
    mine = copies.of(st, CHAR, rows=prep.query(st, st.stream, CHAR))
    assert mine.snap is None and read["probe"] == 1
    assert copies.of(st, CHAR) is mine and read["probe"] == 2
    assert copies.of(st, CHAR) is mine and read["probe"] == 2 and mine.snap is not None


def test_a_new_prep_version_is_a_new_snapshot(read, monkeypatch):
    st = CachedStore(rows3())
    first = copies.of(st, CHAR)
    monkeypatch.setattr(prep, "PREP_VERSION", prep.PREP_VERSION + 1)
    assert copies.of(st, CHAR) is not first


def test_rows_that_did_not_come_from_the_cache_are_checked_by_content(read, monkeypatch):
    """A store that answers by itself, and a test that hands prep.query its
    rows: no snapshot is known for the copy, the cache is never asked, and
    each call reads and hashes as before."""
    st = CachedStore(rows3())
    st.vl = lambda query, keys=(), ops=None, limit=0: st.vl_direct(query)  # no cache behind it
    first = copies.of(st, CHAR)
    assert copies.of(st, CHAR) is first and first.snap is None and (read["query"], read["probe"]) == (2, 2)
    copies.clear()
    rows = rows3()
    monkeypatch.setattr(prep, "query", lambda store, stream, char: rows)
    monkeypatch.setattr(st, "cache", None)  # asking it would fail
    first = copies.of(st, CHAR)
    assert copies.of(st, CHAR) is first and first.snap is None


def test_a_copy_built_before_the_item_catalog_is_built_again_with_it(monkeypatch):
    """item_values is read from the item catalog the process holds, and a
    page or the plan loads it: a copy built before that kept an empty
    item_values for as long as it lived (same events, another table, by
    what the process did first). The catalog is part of what says a copy is
    out of date; without one the loot's value reads unknown, not 0."""
    import time
    from types import SimpleNamespace

    from wow_forever_coach import itemcard
    from wow_forever_coach.analysis import drive

    copies.clear()
    st = CachedStore([*rows3(), rec("2026-11-12T10:06:00Z", 5, "loot", items="11:2", zone="Duskwood")])
    value = {"metrics": ["loot_vendor_copper", "loot_items_unpriced"]}
    try:
        before = copies.of(st, CHAR)
        ws = SimpleNamespace(catalog=prep.catalog_mark(), mark=None)  # as a workspace built now keeps it
        assert before.execute("SELECT COUNT(*) FROM item_values").fetchone()[0] == 0
        assert [(r["loot_vendor_copper"], r["loot_items_unpriced"]) for r in before.rows(value)] == [(None, 2)]
        assert copies.of(st, CHAR) is before and not drive._outdated(ws)

        cat = itemcard.Catalog("https://wago.test", "wowf", None)
        cat.cards, cat.build, cat.checked = {11: {"sell": 25}}, "1.15.8.1", time.time()
        monkeypatch.setattr(itemcard, "_shared", cat)  # a page loaded the catalog
        after = copies.of(st, CHAR)
        assert after is not before and before.closed and drive._outdated(ws)
        assert after.execute("SELECT * FROM item_values").fetchall() == [(11, 25)]
        assert [(r["loot_vendor_copper"], r["loot_items_unpriced"]) for r in after.rows(value)] == [(50, 0)]
        assert copies.of(st, CHAR) is after  # and it stands while the catalog does
    finally:
        copies.clear()


@pytest.mark.parametrize("held", [False, True])
def test_large_rebuild_releases_an_idle_copy_before_preparation(read, monkeypatch, held):
    import contextlib

    from wow_forever_coach.analysis import budget

    rows = rows3()
    st = CachedStore(rows)
    monkeypatch.setattr(prep, "DISK_HISTORY_ROWS", len(rows))
    monkeypatch.setattr(budget, "headroom", lambda: budget.copy_cost() + 1)
    trimmed = []
    monkeypatch.setattr(budget, "trim", lambda: trimmed.append(True))
    with copies.holding() if held else contextlib.nullcontext():
        old = copies.of(st, CHAR)

        def build(*args):
            assert old.closed == (not held)
            assert bool(trimmed) == (not held)
            return Built(*args)

        monkeypatch.setattr(copies, "_build", build)
        rows.append(rec("2026-11-12T10:12:00Z", 4, "death"))
        assert copies.of(st, CHAR) is not old
    assert old.closed
