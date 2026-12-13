"""A copy build starts from the character's last one (#765).

A rebuild after one upload walked the whole history again and loaded every
table into DuckDB again: 33 s of a 65 s rebuild on 703,150 events, where
only the last session had anything new. Now the walk's finished sessions
are kept (prep.WalkStage) and the mirror loads only the rows after the last
build's (duck.mirror_since). Either way the copy is the one a build from
nothing makes: these compare every table, rows in order.
"""

from __future__ import annotations

import pytest

from tests.test_layer_pages import CHAR, seed_rows
from wowstats import prebuilt
from wowstats.analysis import TABLES, copies, duck, prep
from wowstats.stores import event_seconds

KEY = ("sqlite:x", None, "feed:wow-*", 0, prep.norm(CHAR))


@pytest.fixture
def rows(monkeypatch, tmp_path):
    monkeypatch.setattr(prep, "DISK_HISTORY_ROWS", 1)  # the large-history path on the small seed
    monkeypatch.setenv("ANALYSIS_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "scratch").mkdir()
    monkeypatch.setenv("SQLITE_TMPDIR", str(tmp_path / "scratch"))
    copies.clear()
    with prebuilt.stages():  # the builder's builds
        yield seed_rows(tmp_path)
    copies.clear()


def tables(cp) -> dict:
    have = {r[0] for r in cp.con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
    out = {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in TABLES if t in have}  # noqa: S608
    out["meta"] = [r for r in out["meta"] if r[0] != "built_at"]  # the clock
    return out


def built(rows, key=KEY) -> dict:
    cp = copies.build(rows, CHAR, key)
    try:
        return tables(cp)
    finally:
        cp.close()


def recorder(rows) -> list[dict]:
    return sorted((r for r in rows if r.get("feed") == "wow-recorder"), key=event_seconds)


def counts() -> tuple:
    return prep.STATS["walk_taken"], prep.STATS["walk_kept"], duck.STATS["mirrors_since"]


def test_an_upload_walks_and_loads_only_what_is_new(rows):
    late = {id(r) for r in recorder(rows)[-40:]}
    before = [r for r in rows if id(r) not in late]
    taken, kept, since = counts()
    built(before)
    assert prep.STATS["walk_kept"] == kept + 1  # the seed has finished sessions
    got = built(rows)
    assert counts()[0] == taken + 1 and counts()[2] == since + 1
    assert got == built(rows, None)  # no key: nothing before it


def test_a_late_record_in_a_finished_session_walks_it_all_again(rows):
    rec = recorder(rows)
    late = rec[len(rec) // 3]
    before = [r for r in rows if r is not late]
    built(before)
    taken = prep.STATS["walk_taken"]
    got = built(rows)
    assert prep.STATS["walk_taken"] == taken  # the piece no longer fits: walked from the first record
    assert got == built(rows, None)


def test_the_same_events_again_and_one_more_upload(rows):
    """A piece taken is kept as it is, and fits the build after."""
    rec = recorder(rows)
    first = {id(r) for r in rec[-40:]}
    second = {id(r) for r in rec[-20:]}
    built([r for r in rows if id(r) not in first])
    built([r for r in rows if id(r) not in second])
    taken = prep.STATS["walk_taken"]
    got = built(rows)
    assert prep.STATS["walk_taken"] == taken + 1
    assert got == built(rows, None)
