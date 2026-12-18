"""One analytical copy per character, whoever asks (wow_forever_coach.analysis.copies).

On 0.8.0 each reader built its own DuckDB copy of the same character: the
MCP's tools, the pages' narrow prep, the planner and every gear answer. On
the demo each build left the process about 350 MB bigger, and three
characters read by the page and the MCP took `ui` to 2.4 GB against the
compose kit's 1 GiB. These checks count copies (DuckDB connections made
from a prep), never resident memory: the same answer on every machine.
"""

from __future__ import annotations

import threading
import time
import warnings
from pathlib import Path

import pytest

from tests.test_layer_pages import CHAR, SeedVL, seed_rows
from wow_forever_coach import eventcache, stores, ui
from wow_forever_coach.analysis import budget, copies, duck, pages
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import planner

warnings.filterwarnings("ignore", module="boring_semantic_layer")


@pytest.fixture
def seeded(monkeypatch, tmp_path):
    rows = seed_rows(tmp_path)
    fake = SeedVL(rows)
    monkeypatch.setattr(stores, "http_get", fake)
    monkeypatch.setattr(MStore, "_get", lambda self, url, params, extra=None: fake(url, params))
    monkeypatch.setattr(eventcache, "_SHARED", {})
    monkeypatch.setattr(pages, "_memo", type(pages._memo)())
    monkeypatch.setattr(planner, "_CACHE", {})
    for k, v in {"ANALYSIS_STATE_DIR": str(tmp_path / "state"), "KB_GAME_TABLES": "off"}.items():
        monkeypatch.setenv(k, v)
    copies.clear()
    made = []
    real = duck.mirror

    def counted(db, tables=None, rows=True, keep=None):
        # A character's prep, rows and all (TABLES). Not semantic.read's
        # one-relation copies of a store model, made and closed per answer.
        con = real(db, tables, rows, keep)
        if rows and tables is not None:
            made.append(con)
        return con

    monkeypatch.setattr(duck, "mirror", counted)
    yield {"rows": rows, "made": made, "fake": fake}
    copies.clear()


def app(home) -> ui.App:
    return ui.App({"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": "http://vl.invalid",
                   "MODEL3D": "off", "WOW_ITEMS": "off", "DEFAULT_CHAR": CHAR, "HOME": str(home / "full")})


def mstore():
    """The stores as the MCP and the pages hand them to copies.of."""
    from wow_forever_coach.plan.facts import store_for

    return store_for({}, MStore(vl_url="http://vl.invalid"))


def ctx() -> T.Ctx:
    return T.Ctx(store=MStore(vl_url="http://vl.invalid"), default_char=CHAR)


def test_one_copy_serves_the_tools_the_pages_the_plan_and_the_gear(seeded, tmp_path):
    """Every reader of the layer, one after the other, on one character:
    one DuckDB copy with rows is made in the whole process, and it stays."""
    a = app(tmp_path)
    c = ctx()
    for name, args in (("character_summary", {}), ("levels", {}), ("deaths", {}), ("dungeons", {}),
                       ("sessions", {}), ("gear", {}), ("plan_session", {"hours": 2}), ("next_step", {})):
        T.call(c, name, {**args, "char": CHAR})
    a.api_char(CHAR)
    a.overview(CHAR)
    planner.inputs(a.env, CHAR, a.store)
    assert len(seeded["made"]) == 1, f"{len(seeded['made'])} copies built for one character"
    live = copies.live()
    assert len(live) == 1 and live[0].key[-1] == CHAR and copies.STATS["builds"] >= 1


def test_the_gear_advice_is_scored_in_the_copy_and_taken_back_out(seeded):
    cp = copies.of(mstore(), CHAR)
    before = cp.con.execute("SELECT COUNT(*) FROM upgrade_candidates").fetchone()[0]
    advice = {"class": "PRIEST", "slots": [{"slot": 1, "slot_name": "Head",
                                            "current": {"item_id": 4321, "name": "Test cap", "quality": 2}}],
              "upgrades_all": []}
    with cp.scored(advice, CHAR, worn="advice"):
        assert cp.con.execute("SELECT item_id FROM gear").fetchall() == [(4321,)]
    assert cp.con.execute("SELECT COUNT(*) FROM upgrade_candidates").fetchone()[0] == before
    assert (4321,) not in cp.con.execute("SELECT item_id FROM gear").fetchall()
    assert len(seeded["made"]) == 1


def test_new_events_swap_the_copy_and_close_the_old_one(seeded, monkeypatch):
    st = mstore()
    old = copies.of(st, CHAR)
    assert copies.of(st, CHAR) is old  # same events: the same copy
    late = {**seeded["rows"][-1], "source_id": "late:1", "kind": "zone"}
    seeded["fake"].rows.append(late)
    for cache in eventcache._SHARED.values():
        cache.expire()
    new = copies.of(st, CHAR)
    assert new is not old and old.closed and not new.closed
    assert [cp.key for cp in copies.live()] == [new.key]


def test_past_the_cap_the_least_recently_used_closes_unless_a_request_holds_it(seeded, monkeypatch):
    rows = seeded["rows"]
    others = [{**r, "char": "Copyone-Gearholt"} for r in rows]
    seeded["fake"].rows.extend(others)
    monkeypatch.setenv("ANALYSIS_COPIES_MAX", "1")
    st = mstore()
    first = copies.of(st, CHAR)
    second = copies.of(st, "Copyone-Gearholt")
    assert first.closed and not second.closed and len(copies.live()) == 1
    with pytest.raises(copies.Closed):
        first.run({"metrics": ["deaths"]})
    # Held by a request: evicted from the map, open until the request ends.
    with copies.holding():
        mine = copies.of(st, CHAR)
        copies.of(st, "Copyone-Gearholt")
        assert not mine.closed and len(copies.live()) == 2
        mine.run({"metrics": ["deaths"]})
    assert mine.closed and len(copies.live()) == 1


def test_short_of_headroom_the_least_recently_used_closes_first(seeded, monkeypatch):
    """Under the cap but the container short of room for one more copy: the
    least recently used closes before the build, as past the cap. With room,
    both stay."""
    seeded["fake"].rows.extend({**r, "char": "Copyone-Gearholt"} for r in seeded["rows"])
    st = mstore()
    room = [None]
    monkeypatch.setattr(budget, "headroom", lambda: room[0])
    first = copies.of(st, CHAR)
    room[0] = budget.copy_cost()
    second = copies.of(st, "Copyone-Gearholt")
    assert not first.closed and len(copies.live()) == 2
    copies.clear()
    first = copies.of(st, CHAR)
    room[0] = budget.copy_cost() - 1
    second = copies.of(st, "Copyone-Gearholt")
    assert first.closed and not second.closed and [cp.key for cp in copies.live()] == [second.key]


def test_one_build_at_a_time(seeded, monkeypatch):
    """Two characters asked at once: their builds never overlap (a build's
    transient is the biggest thing the process allocates)."""
    seeded["fake"].rows.extend({**r, "char": "Copyone-Gearholt"} for r in seeded["rows"])
    inside, most = [0], [0]
    from wow_forever_coach.analysis import prep

    real = prep.build

    def slow(*a, **k):
        inside[0] += 1
        most[0] = max(most[0], inside[0])
        time.sleep(0.2)
        try:
            return real(*a, **k)
        finally:
            inside[0] -= 1

    monkeypatch.setattr(prep, "build", slow)
    st = mstore()
    ts = [threading.Thread(target=copies.of, args=(st, c)) for c in (CHAR, "Copyone-Gearholt")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert most[0] == 1 and len(copies.live()) == 2


# ------------------------------------------------------------- the budget


def test_the_cgroup_limit(tmp_path):
    f = tmp_path / "memory.max"
    f.write_text("max\n")
    assert budget.cgroup_limit([str(f)]) is None
    f.write_text(str(1 << 30))
    assert budget.cgroup_limit([str(tmp_path / "missing"), str(f)]) == 1 << 30
    f.write_text("9223372036854771712\n")  # cgroup v1's "no limit"
    assert budget.cgroup_limit([str(f)]) is None
    assert budget.cgroup_limit([str(tmp_path / "missing")]) is None


@pytest.mark.parametrize("gib", [1, 1.5, 2, 4, 8])
def test_the_split_fits_the_limit(gib):
    """What the budget allows, counted at its worst (every copy at its
    memory_limit's quarter, every workspace with a query at its cap), stays
    within the limit, from the 1 GiB floor (docs/install.md, Memory) up."""
    limit = int(gib * (1 << 30))
    b = budget.split(limit)
    worst = (budget.PROCESS + b["copies"] * (b["copy_limit"] // 4 + budget.COPY_OVERHEAD)
             + b["workspaces"] * (budget.WORKSPACE_BASE + b["query"]))
    assert worst <= limit and b["copies"] >= budget.COPIES_MIN and b["workspaces"] >= 1


def test_no_limit_keeps_the_old_defaults_but_the_most_copies():
    b = budget.split(None)
    assert (b["copies"], b["workspaces"], b["query"], b["copy_limit"]) == (budget.COPIES_MAX, 6, 512 << 20, 256 << 20)



@pytest.mark.parametrize("file_backed", [False, True])
def test_a_copy_is_kept_on_disk_and_read_back_after_a_restart(tmp_path, monkeypatch, file_backed):
    """sam-dumont/wow-mcp#752: a restart built every character's copy again (34 s to the owner's
    first answer). The copy is written to the state folder, named by its
    events, and read back: the same tables and rows, no prep run. New
    events: built again, and the older file goes."""
    from wow_forever_coach.analysis import prep
    from wow_forever_coach.analysis.readable import TABLES

    monkeypatch.setattr(prep, "DISK_HISTORY_ROWS", 1 if file_backed else 100_000)
    monkeypatch.setenv("ANALYSIS_STATE_DIR", str(tmp_path))
    from wow_forever_coach import prebuilt

    rows = seed_rows(tmp_path)
    key = ("sqlite:x", None, "feed:wow-*", 0, prep.norm(CHAR))
    copies.build(rows, CHAR, key).close()  # a request's build: writes nothing
    assert not (tmp_path / "copies").exists()
    stage = prebuilt.stages()
    stage.__enter__()  # the builder's: kept
    first = copies.build(rows, CHAR, key)
    if file_backed:
        path = first.con.execute("SELECT path FROM duckdb_databases() WHERE NOT internal").fetchone()[0]
        working_file = Path(path)
        assert working_file.is_file()
    kept = list((tmp_path / "copies").iterdir())
    assert len(kept) == 1 and kept[0].suffix == ".duckdb"

    def tables(cp):
        have = {r[0] for r in cp.con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        return {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in TABLES if t in have}

    want = tables(first)
    answer = first.run({"metrics": ["xp_per_hour"]})["rows"]
    if file_backed:
        first.con.execute("CREATE TABLE live_only AS SELECT 1 AS n")
        first.con.execute("CHECKPOINT")
    first.close()
    if file_backed:
        assert not working_file.parent.exists()
    real, ran = prep.build, []
    monkeypatch.setattr(prep, "build", lambda *a, **k: ran.append(1) or real(*a, **k))
    again = copies.build(rows, CHAR, key)
    assert not again.con.execute("SELECT 1 FROM duckdb_tables() WHERE table_name = 'live_only'").fetchall()
    assert not ran and tables(again) == want and again.run({"metrics": ["xp_per_hour"]})["rows"] == answer
    again.close()
    # The item catalog loading between two builds of the same events (a first
    # answer after a restart): both files stay, so the next restart restores both.
    monkeypatch.setattr(prep, "catalog_mark", lambda: "build-1:2")
    copies.build(rows, CHAR, key).close()
    assert ran == [1] and len(list((tmp_path / "copies").iterdir())) == 2
    copies.build(rows[:-1], CHAR, key).close()  # other events: built, and the older files gone
    assert ran == [1, 1] and len(list((tmp_path / "copies").iterdir())) == 1
    stage.__exit__(None, None, None)


def test_a_copy_answers_a_repeated_question_once(monkeypatch):
    """A character's copy keeps each query's answer (duck.ReadOnlyDuck.memo): a repeat runs no query, a query on
    the clock is never kept. Copy.scored and Copy.priced keep the swapped rows' answers apart (sam-dumont/wow-mcp#752)."""
    import duckdb

    from wow_forever_coach.analysis import copies, duck

    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t (x BIGINT)")
    con.execute("INSERT INTO t VALUES (1), (2)")
    ro = duck.ReadOnlyDuck(con)
    ro.memo = {}
    ran = []
    real = con.cursor

    class Spy:
        def __init__(self):
            self.c = real()

        def execute(self, q, *a):
            ran.append(q)
            return self.c.execute(q, *a)

        def __getattr__(self, n):
            return getattr(self.c, n)

    monkeypatch.setattr(ro, "con", type("C", (), {"cursor": lambda self: Spy()})())
    assert ro.run("SELECT SUM(x) FROM t")[1] == ro.run("SELECT SUM(x) FROM t")[1] == [(3,)]
    assert ran.count("SELECT SUM(x) FROM t") == 1
    ro.run("SELECT now() IS NOT NULL FROM t")
    ro.run("SELECT now() IS NOT NULL FROM t")
    assert ran.count("SELECT now() IS NOT NULL FROM t") == 2
    assert copies.PRICED[:2] == copies.SCORED


def test_scored_swap_is_atomic_if_the_second_table_fails(seeded, monkeypatch):
    cp = copies.of(mstore(), CHAR)
    before = {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in copies.SCORED}
    memo = cp.ro.memo
    insert = duck._insert

    def abort_second(cur, table, types, parts):
        if table == copies.SCORED[1]:
            cur.execute("ROLLBACK")  # the engine has already discarded this transaction
            raise RuntimeError("original insert failure")
        insert(cur, table, types, parts)

    monkeypatch.setattr(duck, "_insert", abort_second)
    with pytest.raises(RuntimeError, match="original insert failure"), cp.scored(None, CHAR, worn="advice"):
        pytest.fail("partial staging reached a reader")

    assert cp.ro.memo is memo
    assert {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in copies.SCORED} == before


def test_nested_scoring_restores_the_callers_rows_after_a_reader_fails(seeded):
    cp = copies.of(mstore(), CHAR)
    original = cp.con.execute("SELECT item_id FROM gear").fetchall()
    cap = {"slots": [{"slot": 1, "slot_name": "Head", "current": {"item_id": 4321}}]}
    with cp.scored(cap, CHAR, worn="advice"):
        assert cp.con.cursor().execute("SELECT item_id FROM gear").fetchall() == [(4321,)]
        outer_memo = cp.ro.memo
        with pytest.raises(ValueError, match="reader failure"), cp.scored(None, CHAR, worn="advice"):
            assert cp.con.cursor().execute("SELECT item_id FROM gear").fetchall() == []
            raise ValueError("reader failure")
        assert cp.ro.memo is outer_memo
        assert cp.con.cursor().execute("SELECT item_id FROM gear").fetchall() == [(4321,)]
    assert cp.con.cursor().execute("SELECT item_id FROM gear").fetchall() == original


def test_copy_checkpoints_before_readers_when_it_exceeds_its_resident_budget(seeded, monkeypatch):
    # Exercise the large-history path on the small fixture. Keep the engine's
    # actual query limit; the resident share alone is small for this test.
    monkeypatch.setattr(budget, "current", lambda: dict(budget.split(None), copy_limit=1024))
    cp = copies.of(mstore(), CHAR)
    assert cp.con.execute("SELECT COUNT(*) FROM records").fetchone()[0] > 0
    assert cp.con.execute("SELECT bool_and(persistent) FROM pragma_storage_info('records')").fetchone() == (True,)
    assert cp.con.execute("SELECT current_setting('enable_external_access')").fetchone() == (False,)
