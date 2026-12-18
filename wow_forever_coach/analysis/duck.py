"""The analysis' query engine: the prep's tables in a private DuckDB, read
only, for play_sql, the judge and the semantic layer (wow_forever_coach.analysis.semantic).

The prep itself still builds in SQLite (the standard library; the plan and
the dashboard read it there). `mirror` copies its tables into DuckDB once per
workspace, column types from SQLite's declared types and the values actually
stored. Arrow transfers a batch of rows at a time into the destination
table. A character copy can checkpoint those rows in memory before serving
queries.

DuckDB has no authorizer, so a query is checked before it runs, on DuckDB's own
parse tree (`json_serialize_sql`):
- one statement, and a SELECT (WITH allowed);
- tables: the prep's own and the query's CTEs; table functions: range,
  generate_series and unnest only (no read_csv, read_parquet, query(),
  glob()...);
- no function that grows a value from a number in the query (repeat, lpad,
  rpad, printf, format, scalar range, list_resize, bar, to_base, replace,
  regexp_replace): DuckDB's memory limit doesn't count a single value, and
  `lpad('x', 500000000)` made 1.6 GB, `range(300000000)` 34 GB (tried
  2026-11-20 on DuckDB 2.0.0).
And the connection is locked down at creation: no file or network access
(`enable_external_access`), no extension install or autoload, no Python
replacement scans, no spilling to disk, a memory limit, and the configuration
locked so a query can't change it. A query stops after QUERY_SECONDS
(`interrupt` from a timer). DuckDB's memory limit doesn't count one value a
scalar function builds (`x || x || ...` on a string_agg went past 8 GB), so
play_sql, the judge and the recheck run their queries in a child process with
a memory cap (`worker`, wow_forever_coach.analysis.duckproc).

Dialect, for the tool descriptions: `/` divides as decimals (7/2 = 3.5, `//`
is integer division), strftime takes the time first
(`strftime(to_timestamp(t), '%H')`), booleans sum only after a cast
(`SUM(CAST(kind = 'kill' AS INT))` or `COUNT(*) FILTER (WHERE ...)`).
"""

from __future__ import annotations

import datetime as _dt
import decimal
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid

from wow_forever_coach.analysis.budget import duckdb_size

from .sql import MAX_ROWS, MAX_SQL, NOT_ALLOWED, QueryError, first_word

# This process's mirrors with rows and their seconds (the load tests' report).
STATS = {"mirrors": 0, "mirror_s": 0.0, "mirrors_since": 0, "mirrors_known": 0}
TOO_BIG = "the query needs more memory than a query may use: aggregate or narrow it"

QUERY_SECONDS = 5.0
MEMORY_LIMIT = "256MB"
CHUNK = 2000
ENGINE = "duckdb"
# Functions that make a value larger than anything in the database from a
# number in the query: refused before the query runs.
GROWERS = frozenset({"repeat", "lpad", "rpad", "printf", "format", "range", "generate_series", "list_resize",
                     "array_resize", "bar", "to_base", "replace", "regexp_replace"})
# Table functions a query may use: rows from numbers, streamed (the timeout
# bounds them), and unnest of a list the query made.
TABLE_FUNCS = frozenset({"range", "generate_series", "unnest"})
_TYPES = {"INTEGER": "BIGINT", "REAL": "DOUBLE", "TEXT": "VARCHAR"}
# A query whose answer moves with the clock or chance: never kept (ReadOnlyDuck.memo).
_MOVING = re.compile(r"\b(now|today|current_date|current_time|current_timestamp|localtime|localtimestamp|"
                     r"get_current_time|get_current_timestamp|transaction_timestamp|random|setseed|uuid|"
                     r"gen_random_uuid|current_setting)\b", re.IGNORECASE)


def available() -> bool:
    try:
        import duckdb  # noqa: F401
    except ImportError:
        return False
    return True


def _config() -> dict:
    """Locked down, and sized from the process' memory budget
    (wow_forever_coach.analysis.budget: the container's limit; MEMORY_LIMIT and two
    threads without one)."""
    from .budget import current

    b = current()
    return {"enable_external_access": False, "autoinstall_known_extensions": False,
            "autoload_known_extensions": False, "allow_community_extensions": False,
            "python_enable_replacements": False, "threads": b["threads"],
            "memory_limit": duckdb_size(b["copy_limit"]) if b["limit"] else MEMORY_LIMIT,
            "temp_directory": ""}


def _held(db: sqlite3.Connection, table: str, cols: list[str], after: int | None = None) -> list[set[str]]:
    """The SQLite types each column holds, in one pass over the table (one
    pass per column was a second of each copy's build, sam-dumont/wow-mcp#752); `after`: in
    its rows past that rowid only."""
    if not cols:
        return []
    sel = ", ".join(f'group_concat(DISTINCT typeof("{c}"))' for c in cols)
    where = "" if after is None else f" WHERE rowid > {int(after)}"
    got = db.execute(f'SELECT {sel} FROM "{table}"{where}').fetchone() or (None,) * len(cols)  # noqa: S608
    return [set((v or "").split(",")) - {"", "null"} for v in got]


def _column_type(db: sqlite3.Connection, table: str, col: str, declared: str, held: set[str] | None = None) -> str:
    """BIGINT, DOUBLE or VARCHAR: what the column really holds (SQLite lets
    an INTEGER column keep a float or a string), else what it declares."""
    if held is None:
        held = _held(db, table, [col])[0]
    if "text" in held or "blob" in held:
        return "VARCHAR"
    if "real" in held:
        return "DOUBLE"
    if "integer" in held:
        return "BIGINT"
    d = (declared or "").upper()
    return next((v for k, v in _TYPES.items() if k in d), "DOUBLE" if "NUM" in d or "FLOA" in d else "VARCHAR")


def _finite(v):
    return None if isinstance(v, float) and not math.isfinite(v) else v


def scratch(prefix: str) -> tempfile.TemporaryDirectory:
    """Use the disk scratch volume beside SQLite when the service has one."""
    folder = os.environ.get("SQLITE_TMPDIR")
    if folder:
        try:
            return tempfile.TemporaryDirectory(prefix=prefix, dir=folder)
        except OSError:
            pass
    return tempfile.TemporaryDirectory(prefix=prefix)


def mirror(db: sqlite3.Connection, tables=None, rows: bool = True, keep: str | None = None, *,
           database: str | None = None, schema=None):
    """A private DuckDB with the prep's tables (all of them, or `tables`),
    same names, columns and order, locked down. `rows=False`: the tables
    empty, for a parent whose queries run in a child (wow_forever_coach.analysis.duckproc)
    and which only checks and compiles them. `keep`: a file the tables are
    also written to, for restore. `database` is a private working file whose
    checkpointed pages the buffer manager can evict under a small limit."""
    import duckdb

    t0 = time.monotonic()
    config = {**_config(), "enable_external_access": keep is not None and database is None}
    con = duckdb.connect(database or ":memory:", config=config)
    try:
        if schema is None:
            schema = mirror_schema(db, tables)
        elif tables is not None:
            schema = {t: cols for t, cols in schema.items() if t in tables}
        _load(con, db, schema, rows)
        if keep is not None:
            if database is None:
                _copy_database(con, keep, out=True)
                con.execute("SET enable_external_access = false")
            else:
                con.execute("CHECKPOINT")
                _save_file(database, keep)
        con.execute("SET lock_configuration = true")
    except BaseException:
        con.close()
        raise
    if rows:
        STATS["mirrors"] += 1
        STATS["mirror_s"] += time.monotonic() - t0
    return con


def mirror_schema(db, tables=None) -> dict:
    """The DuckDB column types actually present in this SQLite snapshot, in source order."""
    return schema_of(held_schema(db, tables))


def _names(db, tables=None) -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY rowid")
            if tables is None or r[0] in tables]


def _columns(db, t: str) -> list[tuple[str, str]]:
    return [(c[1], c[2]) for c in db.execute(f'PRAGMA main.table_info("{t}")')]


def held_schema(db, tables=None) -> dict:
    """{table: (its (column, declared type) pairs, the SQLite types each
    column holds)}, in source order: what mirror_schema's types come from,
    and what a later mirror_since starts from."""
    out = {}
    for t in _names(db, tables):
        cols = _columns(db, t)
        out[t] = (cols, _held(db, t, [c for c, _ in cols]))
    return out


def schema_of(held: dict) -> dict:
    """held_schema's tables as mirror's schema: {table: [(column, DuckDB type)]}."""
    return {t: [(c, _column_type(None, t, c, d, h)) for (c, d), h in zip(cols, hs, strict=True)]
            for t, (cols, hs) in held.items()}


def _same_rows(db, t: str, cols: list[str], n: int, top: int) -> bool:
    """main.t's rows up to rowid `top` are prior.t's n rows: the same rowids,
    each value the same with the same SQLite type."""
    if db.execute(f'SELECT count(*) FROM main."{t}" WHERE rowid <= ?', (top,)).fetchone()[0] != n:  # noqa: S608
        return False
    same = " AND ".join(f'a."{c}" IS b."{c}" AND typeof(a."{c}") = typeof(b."{c}")' for c in cols)
    return db.execute(f'SELECT count(*) FROM main."{t}" a JOIN prior."{t}" b ON a.rowid = b.rowid '  # noqa: S608
                      f'WHERE {same or "1"}').fetchone()[0] == n


def _same_rows_known(db, t: str, cols: list[str], n: int, top: int, base: int) -> bool:
    """_same_rows when both databases hold the same walk piece's rows up to
    rowid `base` (prep.WalkStage.known): only the rows after it, and those
    an update reached in either build (temp.walk_touched here,
    touched_prior.walk_touched there), are compared. The rest are the
    piece's rows in both, inserted once and never changed: comparing them
    joined every row of the history (2.7 s of the 703,150-event rebuild)."""
    count = 'SELECT count(*) FROM {}."{}" WHERE rowid <= ? AND rowid > ?'
    for lo, hi in ((0, base), (base, top)):
        if db.execute(count.format("main", t), (hi, lo)).fetchone()[0] != \
                db.execute(count.format("prior", t), (hi, lo)).fetchone()[0]:
            return False
    if db.execute(f'SELECT count(*) FROM main."{t}" WHERE rowid <= ?', (top,)).fetchone()[0] != n:  # noqa: S608
        return False
    same = " AND ".join(f'a."{c}" IS b."{c}" AND typeof(a."{c}") = typeof(b."{c}")' for c in cols)
    differ = db.execute(f'SELECT count(*) FROM main."{t}" a JOIN prior."{t}" b ON a.rowid = b.rowid '  # noqa: S608
                        f"WHERE a.rowid <= ? AND (a.rowid > ? OR a.rowid IN (SELECT r FROM temp.walk_touched "
                        f"WHERE t = ?) OR a.rowid IN (SELECT r FROM touched_prior.walk_touched WHERE t = ?)) "
                        f"AND NOT ({same or '1'})", (top, base, t, t)).fetchone()[0]
    return differ == 0


def mirror_since(db: sqlite3.Connection, prior: tuple, tables=None, keep: str | None = None, *,
                 database: str, known: dict | None = None):
    """mirror(db, tables, keep=keep, database=database) from an earlier
    mirror of the same character's database (sam-dumont/wow-mcp#765): `prior` is that
    database's SQLite file, the DuckDB file its mirror was right after it
    was made, and its held_schema. A table whose rows up to the prior's last
    are the prior's (value and SQLite type) gets only the rows after them;
    another is loaded again whole. A rebuild after one upload loaded every
    table again (703,150 events: 10 s of the copy's 33 s), where a few
    hundred rows were new. Returns (the DuckDB, its held_schema), or None
    when a table came or went or a column's DuckDB type would change: then
    the caller mirrors in full. `known` (prep.WalkStage.known): rows the
    two databases hold the same by construction, which aren't compared."""
    t0 = time.monotonic()
    prior_db, prior_duck, prior_held = prior[:3]
    names = _names(db, tables)
    if names != list(prior_held):
        return None
    plan, held = {}, {}
    db.commit()  # ATTACH waits for no open transaction
    db.execute("ATTACH ? AS prior", (prior_db,))
    base = {}
    if known:
        db.execute("ATTACH ? AS touched_prior", (known["touched"],))
        base = known["base"]
        STATS["mirrors_known"] += 1
    try:
        for t in names:
            cols, (old_cols, old_held) = _columns(db, t), prior_held[t]
            if cols != old_cols or not _has_rowid(db, t):
                return None
            names_t = [c for c, _ in cols]
            n, top = db.execute(f'SELECT count(*), max(rowid) FROM prior."{t}"').fetchone()  # noqa: S608
            if not n or (_same_rows_known(db, t, names_t, n, top, base[t]) if t in base
                         else _same_rows(db, t, names_t, n, top)):
                tail = _held(db, t, names_t, after=top)
                hs = [a | b for a, b in zip(old_held, tail, strict=True)]
                plan[t] = top
            else:
                hs = _held(db, t, names_t)
                plan[t] = "whole"
            if schema_of({t: (cols, hs)}) != schema_of({t: (old_cols, old_held)}):
                return None
            held[t] = (cols, hs)
    finally:
        db.commit()
        db.execute("DETACH prior")
        if known:
            db.execute("DETACH touched_prior")
    con = restore(prior_duck, database=database)
    try:
        for t, since in plan.items():
            types = [ty for _, ty in schema_of({t: held[t]})[t]]
            if since == "whole":
                con.execute(f'DELETE FROM "{t}"')
                cur = db.execute(f'SELECT * FROM "{t}" ORDER BY rowid')  # noqa: S608
            elif since is None:
                cur = db.execute(f'SELECT * FROM "{t}" ORDER BY rowid')  # noqa: S608
            else:
                cur = db.execute(f'SELECT * FROM "{t}" WHERE rowid > ? ORDER BY rowid', (since,))  # noqa: S608
            _insert(con, t, types, iter(lambda c=cur: c.fetchmany(CHUNK), []))
        if keep is not None:
            con.execute("CHECKPOINT")
            _save_file(database, keep)
    except BaseException:
        con.close()
        raise
    STATS["mirrors"] += 1
    STATS["mirrors_since"] += 1
    STATS["mirror_s"] += time.monotonic() - t0
    return con, held


def _load(con, db, schema, rows):
    for t, cols in schema.items():
        con.execute(f'CREATE TABLE "{t}" (' + ", ".join(f'"{c}" {ty}' for c, ty in cols) + ")")
        if not rows:
            continue
        cur = db.execute(f'SELECT * FROM "{t}" ORDER BY rowid' if _has_rowid(db, t) else f'SELECT * FROM "{t}"')
        _insert(con, t, [ty for _, ty in cols], iter(lambda: cur.fetchmany(CHUNK), []))


def _save_file(database: str, path: str) -> None:
    """Publish a checkpointed file atomically, keeping the live copy private."""
    fd, target = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    os.close(fd)
    try:
        shutil.copyfile(database, target)
        os.replace(target, path)
    finally:
        if os.path.exists(target):
            os.unlink(target)


def restore(path: str, *, database: str | None = None):
    """Restore a private writable copy. The kept snapshot is never opened for writing."""
    import duckdb

    if database is not None:
        shutil.copyfile(path, database)
    con = duckdb.connect(database or ":memory:", config={**_config(), "enable_external_access": database is None})
    try:
        if database is None:
            _copy_database(con, path, out=False)
            con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    except BaseException:
        con.close()
        raise
    return con


def _copy_database(con, path: str, out: bool) -> None:
    """The in-memory database into the file at `path` (out), written beside
    it and renamed into place, or the file's tables into it."""
    target = f"{path}.{uuid.uuid4().hex}.tmp" if out else path
    lit = "'" + target.replace("'", "''") + "'"
    con.execute(f"ATTACH {lit} AS kept" + ("" if out else " (READ_ONLY)"))
    try:
        con.execute("COPY FROM DATABASE memory TO kept" if out else "COPY FROM DATABASE kept TO memory")
    finally:
        con.execute("DETACH kept")
    if out:
        os.chmod(target, 0o600)  # the person's events: theirs alone, as the state folder's other files
        os.replace(target, path)


_ARROW = {"BIGINT": "int64", "DOUBLE": "float64", "VARCHAR": "string"}


def _insert(con, table: str, types: list[str], parts) -> None:
    """Rows into a DuckDB table, a part at a time, as an Arrow table of the
    part's columns (DuckDB reads it in place). One JSON text per part was
    the first way: its parse took the process up 230 MB on a 9,600-row
    records table (2026-11-23). Then one list parameter per column, zipped
    back into rows by unnest: 0.3 us a cell, 2.4 s of the owner's 7.5 M-cell
    copy, against 0.35-0.8 s as Arrow (sam-dumont/wow-mcp#752)."""
    import pyarrow as pa

    cols = [f"c{i}" for i in range(len(types))]
    kinds = [getattr(pa, _ARROW.get(ty, "string"))() for ty in types]
    for part in parts:
        if not part:
            continue
        data = pa.table([pa.array(_column(ty, c), type=k) for ty, k, c in
                         zip(types, kinds, zip(*part, strict=True), strict=True)], names=cols)
        con.from_arrow(data).insert_into(f'"{table}"')


def _column(ty: str, values) -> list:
    """One column's values as its DuckDB type takes them: text for VARCHAR
    (SQLite lets a column mix numbers and text), floats for DOUBLE, and
    NULL for an infinity or NaN (no number for it, as before)."""
    if ty == "VARCHAR":
        return [None if v is None else v if isinstance(v, str) else _text(v) for v in values]
    if ty == "DOUBLE":
        return [None if v is None else _finite(float(v)) for v in values]
    return list(values)


def _text(v) -> str:
    if isinstance(v, float):
        return json.dumps(v) if math.isfinite(v) else None
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)


def _has_rowid(db, t: str) -> bool:
    try:
        db.execute(f'SELECT rowid FROM "{t}" LIMIT 0')
        return True
    except sqlite3.Error:
        return False


def _walk(node, found: dict, in_table_fn: bool = False) -> None:
    if isinstance(node, list):
        for x in node:
            _walk(x, found)
        return
    if not isinstance(node, dict):
        return
    kind = node.get("type")
    if kind == "BASE_TABLE":
        found["tables"].add((node.get("catalog_name") or "", node.get("schema_name") or "", node.get("table_name")))
    elif kind == "TABLE_FUNCTION":
        fn = node.get("function") or {}
        found["table_funcs"].add(str(fn.get("function_name") or "").lower())
        _walk(fn.get("arguments"), found)
        for k, v in node.items():
            if k != "function":
                _walk(v, found)
        return
    elif node.get("class") == "FUNCTION" and not in_table_fn:
        found["funcs"].add(str(node.get("function_name") or "").lower())
    if "cte_map" in node:
        for m in (node.get("cte_map") or {}).get("map") or []:
            found["ctes"].add(m.get("key"))
    for v in node.values():
        _walk(v, found)


def plan_check(con, q: str, tables) -> set[str]:
    """Refuse a query before it runs (QueryError); returns the tables it reads."""
    try:
        stmts = con.extract_statements(q)
    except Exception as e:  # duckdb.ParserException and friends
        raise QueryError(_short(e)) from None
    if len(stmts) != 1:
        raise QueryError("one statement only")
    if stmts[0].type.name != "SELECT":
        raise QueryError(NOT_ALLOWED)
    raw = con.execute("SELECT json_serialize_sql(?)", [q]).fetchone()[0]
    ast = json.loads(raw)
    if ast.get("error"):
        raise QueryError(str(ast.get("error_message") or NOT_ALLOWED))
    found = {"tables": set(), "table_funcs": set(), "funcs": set(), "ctes": set()}
    _walk(ast.get("statements"), found)
    bad_fn = sorted(found["table_funcs"] - TABLE_FUNCS)
    if bad_fn:
        raise QueryError(f"{NOT_ALLOWED} (table function {bad_fn[0]})")
    grow = sorted(found["funcs"] & GROWERS)
    if grow:
        raise QueryError(f"{grow[0]}() is not allowed: it can build values bigger than the database "
                         f"(refused: {', '.join(sorted(GROWERS))})")
    read = set()
    for cat, schema, name in found["tables"]:
        if name in found["ctes"] and not cat and not schema:
            continue
        if cat or schema not in ("", "main") or (tables is not None and name not in tables):
            raise QueryError(NOT_ALLOWED)
        read.add(name)
    return read


def _short(e: Exception) -> str:
    return str(e).splitlines()[0][:300]


def plain(v):
    """A DuckDB value as the SQLite engine gave it: numbers, text, None."""
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() and abs(v) < 2 ** 63 else float(v)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float) and not math.isfinite(v):  # 0/0 in a float ratio: no JSON for it, no number either
        return None
    if isinstance(v, _dt.datetime | _dt.date | _dt.time):
        return v.isoformat()
    if isinstance(v, _dt.timedelta):
        return v.total_seconds()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, bytes | bytearray | memoryview):
        return bytes(v).hex()
    if isinstance(v, list | tuple | dict):
        return json.dumps(v, default=str)
    return v


class ReadOnlyDuck:
    """play_sql's and the judge's runner on the DuckDB mirror; the same
    interface as sql.ReadOnly (run, first_row, touched)."""

    engine = ENGINE

    def __init__(self, con, seconds: float = QUERY_SECONDS, tables=None, worker=None):
        self.con, self.seconds, self.worker = con, seconds, worker
        self.tables = None if tables is None else frozenset(tables)
        self.lock = threading.Lock()
        self.touched: set[tuple[str, str]] = set()
        # The tables (and the semantic layer's views) the last query read:
        # the judge refuses evidence that reads none. The calling thread's
        # own (`last_read`): queries of lanes at once run side by side.
        self._seen = threading.local()
        self._cols: dict[str, list[str]] = {}
        # The tables each query text reads (plan_check: a pure function of the
        # text and `tables`, a json_serialize_sql round trip each).
        self._plans: dict[str, frozenset[str]] = {}
        # Answers kept by query (`memo`, off unless the owner turns it on): a
        # character's copy (wow_forever_coach.analysis.copies) is asked the same
        # question by several tools and pages, 1.4 s of a rebuild's 4.3 s of
        # queries on the owner's history (sam-dumont/wow-mcp#752). Whoever changes the rows
        # clears it (forget).
        self.memo: dict | None = None

    @property
    def last_read(self) -> set[str]:
        """The tables the calling thread's last query read."""
        return getattr(self._seen, "read", set())

    @last_read.setter
    def last_read(self, read: set[str]) -> None:
        self._seen.read = read

    def columns(self, table: str) -> list[str]:
        if table not in self._cols:
            self._cols[table] = [r[0] for r in self.con.cursor().execute(f'DESCRIBE "{table}"').fetchall()]
        return self._cols[table]

    def run(self, sql: str, max_rows: int = MAX_ROWS, params: dict | None = None
            ) -> tuple[list[str], list[tuple], bool]:
        """(columns, rows, cut). One statement only; `params` binds $name."""
        q = (sql or "").strip().rstrip(";").strip()
        if not q:
            raise QueryError("empty query")
        if len(q) > MAX_SQL:
            raise QueryError(f"query longer than {MAX_SQL} characters")
        if first_word(q) not in ("SELECT", "WITH"):
            raise QueryError(NOT_ALLOWED)
        with self.lock:
            cur = self.con.cursor()
            self.last_read = set()
            read = self._plans.get(q)
            if read is None:
                read = self._plans[q] = frozenset(plan_check(cur, q, self.tables))
            self.last_read = set(read)
            words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", q))
            for t in read:
                self.touched.update((t, c) for c in self.columns(t) if c in words)
                self.touched.add((t, ""))
            key, memo = None, self.memo  # the dict of the rows this query reads (Copy swaps it with them)
            if memo is not None and self.worker is None and not _MOVING.search(q):
                key = (q, max_rows, json.dumps(params, sort_keys=True, default=repr) if params else None)
                hit = memo.get(key)
                if hit is not None:
                    cur.close()
                    return list(hit[0]), list(hit[1]), hit[2]
            # a child process with a memory cap runs it (wow_forever_coach.analysis.duckproc)
            if self.worker is not None:
                cur.close()
                return self.worker.run(q, max_rows, params, self.tables)
            timer = threading.Timer(self.seconds, cur.interrupt)
            timer.start()
            try:
                res = cur.execute(q, params) if params else cur.execute(q)
                cols = [d[0] for d in res.description or []]
                rows = res.fetchmany(max_rows + 1)
            except Exception as e:
                name = type(e).__name__
                if name == "InterruptException":
                    msg = f"stopped after {self.seconds:.0f} s: narrow the query"
                elif name == "PermissionException":
                    msg = NOT_ALLOWED
                elif name == "OutOfMemoryException":
                    msg = TOO_BIG
                else:
                    msg = _short(e)
                raise QueryError(msg) from None
            finally:
                timer.cancel()
                cur.close()
        rows = [tuple(plain(v) for v in r) for r in rows]
        out = cols, rows[:max_rows], len(rows) > max_rows
        if key is not None:
            memo[key] = (tuple(out[0]), tuple(out[1]), out[2])
        return out

    def forget(self) -> None:
        """The kept answers go (memo): the rows changed under them."""
        with self.lock:
            if self.memo is not None:
                self.memo = {}

    def first_row(self, sql: str, params: dict | None = None) -> dict:
        cols, rows, _ = self.run(sql, 1, params)
        if not rows:
            raise QueryError("no rows")
        return dict(zip(cols, rows[0], strict=False))
