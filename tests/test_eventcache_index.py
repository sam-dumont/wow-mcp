"""The event cache answers a query from the rows of the feed and kinds it
names, never from fewer rows than it matches: every answer equals the one a
walk of the character's whole history gives, rows in the same order
(wow_forever_coach.eventcache.candidates; the performance pass of 2026-11-29: one load
of the pages walked 58,000 rows 363 times)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_row_order import CF, CHAR, AnyOrderStore
from wow_forever_coach import eventcache, logsql
from wow_forever_coach.stores import in_write_order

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


def test_a_first_name_alias_is_answered_from_the_cache():
    """A shipper up to 0.13.5 filed some rows under the first name alone
    (names.first_name_aliases), and the views then name both. Such a query
    was sent to the store, every time: 8 s each on the owner's SQLite store
    (2026-11-30). Now it is the cache's, with the alias's rows in the order
    one walk of both names gives."""
    first = CHAR.split("-")[0]
    alias = [{**ev(m, feed, kind, npc_id="9"), "char": first, "source_id": f"alias:{m}"}
             for m, feed, kind in ((2, "wow-player", None), (71, "wow-recorder", "kill"))]
    store = AnyOrderStore((ROWS + alias)[::-1])
    cache = eventcache.EventCache(store)
    both = f'char:in("{first}", "{CHAR}")'
    for q in (f'feed:="wow-recorder" {both} kind:=kill | fields _time, npc_id, source_id',
              f'feed:in("wow-player", "wow-recorder") {both} | fields _time, source_id',
              f'feed:="wow-recorder" {both} kind:=death | fields source_id'):
        got = cache.answer(f"feed:wow-* {q}")
        assert got is not None, q
        walk = logsql.parse(f"feed:wow-* {q}").run(in_write_order([*cache.rows(CHAR), *cache.rows(first)]))
        assert got == walk, q
    # Two full names are two characters: never one answer.
    assert cache.answer(f'feed:wow-* feed:="wow-recorder" char:in("{CHAR}", "Other-Realm") | fields _time') is None


def test_a_demo_character_with_first_name_rows_reads_the_store_s_rows(tmp_path):
    """The demo never had rows under the first name alone; the owner's data
    has (the combat log's players up to shipper 0.13.5). On the demo with
    such rows added: every aliased query the views write gives the store's
    own rows, in write order, from the cache."""
    import time_machine

    from tests import degraded as D
    from wow_forever_coach import names
    from wow_forever_coach.mcp.store import Store as MStore

    rows = D.rows_for("full")
    first = D.CHAR.split("-")[0]
    picked = [r for r in rows if r.get("char") == D.CHAR and r["feed"] in ("wow-player", "wow-recorder")][::40]
    alias = [{**r, "char": first, "source_id": f"alias:{i}"} for i, r in enumerate(picked)]
    assert names.first_name_aliases([D.CHAR, first]) == {first: D.CHAR}
    env, vl = D.store_env("sqlite", rows + alias, tmp_path)
    try:
        with time_machine.travel(D.now(), tick=False):
            store = MStore.from_env(env).events
            both = f'char:in("{first}", "{D.CHAR}")'
            asked = 0
            for q in (f'feed:="wow-player" {both} | fields _time, source_id, rev, player',
                      f'feed:="wow-recorder" {both} kind:in(kill, death) | fields _time, source_id, rev, kind',
                      f'feed:in("wow-player", "wow-recorder") {both} | fields _time, source_id, rev'):
                q = f"{store.stream} {q}"
                got = store.cache.answer(q)
                assert got is not None, q
                direct = store.vl_direct(q)
                assert got == in_write_order(direct), q
                asked += len(got)
            assert asked and any(r["source_id"].startswith("alias:") for r in got)
    finally:
        vl.close()


def test_a_closed_stand_in_leaves_no_cache_for_its_port(tmp_path):
    """The kernel hands a closed stand-in's port to a later test's: the
    process's event cache under that URL goes with it, else the later store
    is answered from the earlier one's rows (tests.degraded.VL.close)."""
    from tests import degraded as D
    from wow_forever_coach import eventcache, ui

    vl = D.VL(D.rows_for("full", short=True))
    ui.App({"VIEW": "full", "VL_URL": vl.url, "MODEL3D": "off", "HOME": str(tmp_path),
            "WOW_ITEMS": "off"}).api_char(D.CHAR)
    assert any(k[0] == vl.url for k in eventcache._SHARED)
    vl.close()
    assert not any(vl.url in (k[0], k[1]) for k in eventcache._SHARED)


FOLDED = [*QUERIES,
          f"{REC} | stats by (kind) count() as n, max(_time) as last, min(npc_id) as low",
          f"{CF} -feed:wow-player -feed:wow-prices -feed:wow-combatlog | stats by (feed) count() as n, "
          "max(_time) as last",
          f"{REC} kind:=kill | stats by (npc_id) count_uniq(source_id) as n"]  # not foldable: matches kept


def test_an_answer_kept_and_folded_after_an_upload_is_the_whole_walks():
    """A query's answer is kept per snapshot, and after a refresh that only
    added rows later than every row held (a session uploaded), its matches
    or running stats take the new rows alone (sam-dumont/wow-mcp#752: the same queries over a
    character's whole history at every rebuild). A late row inside the
    history reads everything again. Each answer equals the whole walk."""
    import random

    rnd = random.Random(7)
    rows = list(ROWS)
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    walked = []
    real = eventcache.candidates_from

    def counting(where, rs, index, start):
        got = list(real(where, rs, index, start))
        walked.append((start, len(got)))
        return got

    eventcache.candidates_from = counting
    try:
        minute = 200
        for step in range(6):
            for q in FOLDED:
                got = cache.answer(f"feed:wow-* {q}")
                assert got == logsql.parse(f"feed:wow-* {q}").run(cache.rows(CHAR)), (step, q)
                again = cache.answer(f"feed:wow-* {q}")  # the same snapshot: kept
                assert again == got
            if step == 3:  # a late row in an hour held: every row read again
                rows.append(ev(31, "wow-recorder", "kill", npc_id=str(rnd.randint(1, 3))))
                continue
            for _ in range(rnd.randint(1, 4)):
                minute += rnd.randint(61, 200)
                feed, kind = rnd.choice([("wow-recorder", "kill"), ("wow-recorder", "death"), ("wow-level", None),
                                         ("wow-gear", None)])
                rows.append(ev(minute, feed, kind, npc_id=str(rnd.randint(1, 3)), level=str(30 + step)))
    finally:
        eventcache.candidates_from = real
    assert any(start > 0 for start, _ in walked)  # folded in from the new rows


def test_time_window_candidates_use_parsed_time_and_keep_both_rows_at_a_boundary():
    rows = (ev(0, "wow-recorder", "kill"), ev(1, "wow-recorder", "loot"),
            {**ev(1, "wow-recorder", "kill"), "_time": "2026-11-12T11:01:00+01:00"},
            ev(2, "wow-recorder", "death"))
    index = eventcache._index(rows)
    for left, right, want in [("[", "]", [1, 2, 3]), ("(", "]", [3]), ("[", ")", [1, 2]), ("(", ")", [])]:
        q = logsql.parse(f"{REC} _time:{left}2026-11-12T10:01:00Z, 2026-11-12T10:02:00Z{right}")
        got = list(eventcache.candidates_from(q.where, rows, index, 0))
        assert [i for i, _ in got] == want
        assert [r for _, r in got] == q.run(rows)


def test_leading_limit_keeps_only_the_prefix_across_append_and_backfill():
    rows = [ev(0, "wow-recorder", "kill"), ev(62, "wow-recorder", "kill")]
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    query = f"feed:wow-* {REC} kind:=kill | limit 2 | sort by (_time desc)"
    for extra in ([], [ev(125, "wow-recorder", "kill")], [ev(15, "wow-recorder", "kill")]):
        rows.extend(extra)
        assert cache.answer(query) == logsql.parse(query).run(in_write_order(rows))
        assert len(cache._entries[eventcache.norm_char(CHAR)].memo[query]["matched"]) == 2


def test_unprojected_query_shares_private_rows_and_returns_independent_dicts():
    cache = eventcache.EventCache(AnyOrderStore(ROWS))
    query = f"feed:wow-* {REC} kind:=kill"
    first = cache.answer(query)
    saved = dict(first[0])
    first[0].clear()
    memo = cache._entries[eventcache.norm_char(CHAR)].memo[query]
    assert memo["out"][0] is memo["matched"][0]
    assert cache.answer(query)[0] == saved


def test_same_hour_tail_folds_only_if_the_old_rows_survive(monkeypatch):
    rows = list(ROWS)
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    query = f"feed:wow-* {REC} kind:=kill | stats by (npc_id) count() as n"
    visited = []
    original = eventcache.candidates_from

    def track(where, snapshot, index, start):
        visited.append(start)
        yield from original(where, snapshot, index, start)

    monkeypatch.setattr(eventcache, "candidates_from", track)
    cache.answer(query)
    old_rows, old_index, _ = cache._whole(CHAR)
    rows.append(ev(74, "wow-recorder", "kill", npc_id="7"))
    assert cache.answer(query) == logsql.parse(query).run(in_write_order(rows))
    assert visited[-1] == len(old_rows)
    assert old_index == eventcache._index(old_rows)
    # A revision in the reread hour and an append change its count together.
    rows[-1] = {**rows[-1], "npc_id": "8"}
    rows.append(ev(75, "wow-recorder", "kill", npc_id="9"))
    assert cache.answer(query) == logsql.parse(query).run(in_write_order(rows))
    assert visited[-1] == 0


def test_failed_reread_keeps_the_published_prefix_for_retry(monkeypatch):
    rows = list(ROWS)
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    query = f"feed:wow-* {REC} kind:=kill | stats by (npc_id) count() as n"
    cache.answer(query)
    rows.append(ev(74, "wow-recorder", "kill", npc_id="7"))
    fill = cache._fill

    def fail_after_read(*args):
        fill(*args)
        raise OSError("read interrupted")

    with monkeypatch.context() as m:
        m.setattr(cache, "_fill", fail_after_read)
        with pytest.raises(OSError):
            cache.answer(query)
    assert cache.answer(query) == logsql.parse(query).run(in_write_order(rows))


def test_unrelated_append_reuses_the_projected_answer(monkeypatch):
    rows = list(ROWS)
    cache = eventcache.EventCache(AnyOrderStore(rows), fresh_s=0)
    query = f"feed:wow-* {REC} kind:=kill | sort by (_time desc) | fields npc_id"
    expected = cache.answer(query)
    rows.append(ev(74, "wow-recorder", "pos"))
    with monkeypatch.context() as m:
        def unexpected(*args, **kwargs):
            pytest.fail("the append contains no kill; sorting the old kills again is redundant")
        m.setattr(logsql.Sort, "run", unexpected)
        assert cache.answer(query) == expected
    rows.append(ev(75, "wow-recorder", "kill", npc_id="9"))
    assert cache.answer(query) == logsql.parse(query).run(in_write_order(rows))

def test_borrowing_a_history_leaves_ordinary_answers_private():
    cache = eventcache.EventCache(AnyOrderStore(ROWS[::-1]))
    q = f'feed:wow-* {CF} -feed:wow-prices -feed:wow-combatlog'
    with eventcache.borrow_raw_rows():
        borrowed = cache.answer(q)
        assert borrowed[0] is cache.rows(CHAR)[0]
        borrowed.reverse()
    private = cache.answer(q)
    private[0]["char"] = "changed"
    assert cache.answer(q)[0]["char"] == CHAR
    assert cache.rows(CHAR)[0]["char"] == CHAR


def test_a_large_projection_is_fresh_each_time():
    cache = eventcache.EventCache(AnyOrderStore([ev(0, "wow-recorder", "pos", sample=str(i)) for i in range(4100)]))
    q = f"feed:wow-* {REC} kind:=pos | fields sample"
    first = cache.answer(q)
    assert len(first) == 4100
    first[0]["sample"] = "changed"
    assert cache.answer(q)[0]["sample"] != "changed"

def test_time_buckets_keep_the_last_running_group_across_blocks_and_appends():
    stats = logsql.parse("* | stats by (_time:1m) count() as n, min(_time) as lo, max(_time) as hi").pipes[0]
    rows = [ev(i // 3000, "wow-recorder") for i in range(6100)]
    previous, state = eventcache._time_buckets(stats, iter(enumerate(rows[:5000])), {}, [])
    assert state["tail"][1] == 2000
    assert previous == stats.run(rows[:5000], T0)
    out, state = eventcache._time_buckets(stats, iter(enumerate(rows[5000:], 5000)),
                                         eventcache._copy_state(state), previous)
    assert out == stats.run(rows, T0)
    assert previous == stats.run(rows[:5000], T0)
    assert state["tail"][1] == 100


def test_chronological_time_buckets_preserve_ties_across_appends():
    clocks = ["2026-11-12T11:00:00+01:00", "2026-11-12T10:00:00Z", "2026-11-12T10:00:59Z",
              "2026-11-12T11:00:59+01:00", "2026-11-12T10:01:00Z"]
    rows = [{"_time": c} for c in clocks]
    for funcs in ("count() as n", "min(_time) as start, max(_time) as end"):
        stats = logsql.parse(f"* | stats by (_time:1m) {funcs}").pipes[0]
        out, state = eventcache._time_buckets(stats, enumerate(rows[:3]), {}, [])
        combined, _ = eventcache._time_buckets(stats, enumerate(rows[3:], 3), state, out)
        assert combined == stats.run(rows, T0)
        assert out == stats.run(rows[:3], T0)
        assert eventcache._time_buckets(stats, enumerate([{}]), state, out) is None
