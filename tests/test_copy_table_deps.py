"""An answer's reads of a character's analytical copy are recorded as the
tables they touched, with what those hold (copies.by_tables, #821), not as
a read of every event of the character; and where that can't be told, as
the whole character's events.

No prep build: a copy of two tables and a view on an in-memory DuckDB,
handed out by copies.of as the manager would."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import duckdb
import pytest

from wowstats import answerdeps, eventstore
from wowstats.analysis import copies, duck

CHAR = "aaa-realm"


def _copy(key: tuple, fights: list[tuple]) -> copies.Copy:
    con = duckdb.connect()
    con.execute("CREATE TABLE fights (t INT, dmg INT)")
    con.execute("CREATE TABLE positions (t INT, x DOUBLE)")
    con.execute("CREATE VIEW sem_fights AS SELECT t, dmg FROM fights")
    if fights:
        con.executemany("INSERT INTO fights VALUES (?, ?)", fights)
    con.execute("INSERT INTO positions VALUES (1, 0.5)")
    cp = copies.Copy.__new__(copies.Copy)
    cp.key, cp.con, cp.closed = key, con, False
    cp.ro = duck.ReadOnlyDuck(con)
    cp.lock = threading.RLock()
    cp._kept, cp._digests, cp._bases = {}, {}, None
    return cp


@pytest.fixture
def world(tmp_path, monkeypatch):
    loc = f"sqlite:{tmp_path / 'events'}"
    store = SimpleNamespace(vl_url=loc, vl_archive_url=None, stream="", account_id=0)
    held = {"cp": _copy(copies.key_of(store, CHAR), [(1, 10)])}
    monkeypatch.setattr(copies, "_of", lambda st, char, rows=None: held["cp"])
    return SimpleNamespace(store=store, held=held, loc=loc)


def _read(store, sql: str = "SELECT sum(dmg) FROM sem_fights") -> dict:
    with copies.by_tables(store), answerdeps.capturing() as got:
        copies.of(store, CHAR).ro.run(sql)
    return got


def test_a_read_through_the_runner_records_the_tables_behind_the_view_with_their_digest(world):
    got = _read(world.store)
    (tok, dig), = got.items()
    assert tok.startswith("val:tables|") and f"|{CHAR}|sem_fights|" in tok
    assert dig.endswith(":" + answerdeps.value_digest(world.held["cp"].digest(["fights"])))
    assert world.held["cp"].bases(["sem_fights"]) == {"fights"}


def test_the_digest_holds_when_other_tables_move_and_moves_with_the_tables_read(world):
    cp = world.held["cp"]
    before = copies.value_now(world.store, f"{CHAR}|sem_fights")
    world.held["cp"] = _copy(cp.key, [(1, 10)])
    world.held["cp"].con.execute("INSERT INTO positions VALUES (2, 1.5)")  # a new position only
    assert copies.value_now(world.store, f"{CHAR}|sem_fights") == before
    world.held["cp"] = _copy(cp.key, [(1, 10), (2, 5)])  # a new fight
    assert copies.value_now(world.store, f"{CHAR}|sem_fights") != before


def test_a_direct_read_another_thread_s_query_or_no_copy_count_as_the_whole_character(world):
    whole = answerdeps.events_token(world.loc, 0, CHAR)
    cp = world.held["cp"]
    with copies.by_tables(world.store), answerdeps.capturing() as got:
        copies.of(world.store, CHAR).execute("SELECT * FROM fights").fetchall()
    assert set(got) == {whole}
    with copies.by_tables(world.store), answerdeps.capturing() as got:
        copies.of(world.store, CHAR).ro.run("SELECT 1 FROM fights")
        other = threading.Thread(target=cp.ro.run, args=("SELECT 1 FROM positions",))  # its reads unseen here
        other.start()
        other.join()
    assert set(got) == {whole}
    world.held["cp"] = None
    with copies.by_tables(world.store), answerdeps.capturing() as got:
        assert copies.of(world.store, CHAR) is None
    assert got == {whole: str(eventstore.generation(world.loc, 0))}


def test_a_kept_result_replays_the_tables_it_was_made_from(world):
    cp = world.held["cp"]
    cp.kept(("n",), lambda: cp.ro.run("SELECT count(*) FROM positions"))  # made by an earlier answer
    with copies.by_tables(world.store), answerdeps.capturing() as got:
        c = copies.of(world.store, CHAR)
        c.kept(("n",), lambda: pytest.fail("made again"))
        c.ro.run("SELECT 1 FROM fights")
    (tok,), = [list(got)]
    assert tok.split("|")[2] == "fights,positions"


def test_an_inner_answer_keeps_its_own_tables_and_the_outer_one_reads_them_too(world):
    with copies.by_tables(world.store), answerdeps.capturing() as outer:
        copies.of(world.store, CHAR).ro.run("SELECT 1 FROM positions")
        with copies.by_tables(world.store), answerdeps.capturing() as inner:
            copies.of(world.store, CHAR).ro.run("SELECT 1 FROM fights")
    assert [t.split("|")[2] for t in inner] == ["fights"]
    assert sorted(t.split("|")[2] for t in outer) == ["fights", "fights,positions"]


def test_a_cache_inside_the_answer_keeps_the_tables_read_through_a_copy_handed_out_around_it(world):
    """eventcache.computed's capture (views.gear_inputs' reuse) holds what
    it read of a copy the answer had taken before: a later answer that
    reuses the value stands on those tables too, never on nothing (a gear
    answer kept after a write that moved its tables)."""
    from wowstats import eventcache

    with copies.by_tables(world.store), answerdeps.capturing() as got:
        cp = copies.of(world.store, CHAR)
        _value, seen = eventcache.computed(lambda: cp.ro.run("SELECT 1 FROM fights"))
        with answerdeps.capturing() as quiet:  # took the copy, read nothing of it
            pass
    assert [t.split("|")[2] for t in seen.deps] == ["fights"]
    assert [t.split("|")[2] for t in got] == ["fights"]
    assert quiet == {}
