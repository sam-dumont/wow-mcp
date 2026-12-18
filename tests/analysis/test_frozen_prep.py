"""A copy build starts from the character's last one (sam-dumont/wow-mcp#765).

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
from wow_forever_coach import prebuilt
from wow_forever_coach.analysis import copies, duck, prep
from wow_forever_coach.analysis.readable import TABLES
from wow_forever_coach.stores import event_seconds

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
    return prep.STATS["walk_taken"], prep.STATS["walk_kept"], duck.STATS["mirrors_since"], duck.STATS["mirrors_known"]


def test_an_upload_walks_and_loads_only_what_is_new(rows):
    late = {id(r) for r in recorder(rows)[-40:]}
    before = [r for r in rows if id(r) not in late]
    taken, kept, since, known = counts()
    built(before)
    assert prep.STATS["walk_kept"] == kept + 1  # the seed has finished sessions
    got = built(rows)
    assert counts()[0] == taken + 1 and counts()[2] == since + 1
    assert counts()[3] == known + 1  # the piece's untouched rows weren't compared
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



def _walked(path, values: dict[int, int], touched: tuple[int, ...] = ()):
    """A build's database: table w's rows (rowid: value) and the rows its updates reached."""
    import sqlite3

    db = sqlite3.connect(path)
    db.execute("CREATE TABLE w (id INTEGER PRIMARY KEY, v INTEGER)")
    db.executemany("INSERT INTO w VALUES (?, ?)", sorted(values.items()))
    db.execute("CREATE TEMP TABLE walk_touched (t TEXT, r INTEGER, PRIMARY KEY (t, r)) WITHOUT ROWID")
    db.executemany("INSERT INTO walk_touched VALUES ('w', ?)", [(r,) for r in touched])
    db.commit()
    return db


@pytest.mark.parametrize("touched_here, touched_there", [((2,), ()), ((), (2,))])
def test_a_touched_row_of_the_piece_is_compared(tmp_path, touched_here, touched_there):
    """Rows 1-5 are the piece's in both builds; row 2 changed after it, in
    this build or the one before (recorded where it happened): the mirror
    compares it, loads the table again and holds this build's rows."""
    piece = {i: i * 10 for i in range(1, 6)}
    prior = _walked(tmp_path / "prior.sqlite", {**piece, 2: 21} if touched_there else {**piece, 6: 60}, touched_there)
    con = duck.mirror(prior, ["w"], database=str(tmp_path / "prior.duckdb"))
    con.execute("CHECKPOINT")
    con.close()
    held = duck.held_schema(prior, ["w"])
    prior.execute("ATTACH ? AS out", (str(tmp_path / "touched.sqlite"),))
    prior.execute("CREATE TABLE out.walk_touched AS SELECT * FROM temp.walk_touched")
    prior.commit()
    prior.close()
    now = {**piece, 2: 22, 6: 60, 7: 70} if touched_here else {**piece, 6: 60, 7: 70}
    db = _walked(tmp_path / "now.sqlite", now, touched_here)
    got = duck.mirror_since(db, (str(tmp_path / "prior.sqlite"), str(tmp_path / "prior.duckdb"), held), ["w"],
                            database=str(tmp_path / "now.duckdb"),
                            known={"base": {"w": 5}, "touched": str(tmp_path / "touched.sqlite")})
    assert got is not None
    assert got[0].execute("SELECT id, v FROM w ORDER BY id").fetchall() == sorted(now.items())
    got[0].close()


def test_rows_an_update_reaches_in_the_piece_are_compared(rows, monkeypatch):
    """A pass after the walk that changes a piece's row (here the first
    record's XP, which the build before left alone): the copy taken from the
    last build's is still the one a whole build makes."""
    late = {id(r) for r in recorder(rows)[-40:]}
    built([r for r in rows if id(r) not in late])
    real = prep._dungeon_quest_marks

    def marks(db):
        real(db)
        db.execute("UPDATE records SET xp_reward = COALESCE(xp_reward, 0) + 1 WHERE rec_id = (SELECT MIN(rec_id) FROM records)")

    monkeypatch.setattr(prep.dungeons, "_dungeon_quest_marks", marks)
    known = duck.STATS["mirrors_known"]
    got = built(rows)
    assert duck.STATS["mirrors_known"] == known + 1
    assert got == built(rows, None)
