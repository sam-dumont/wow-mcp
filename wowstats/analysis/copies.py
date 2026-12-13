"""One analytical copy per character: the semantic layer's DuckDB copy of the
character's prep, shared by everything in the process that reads a metric.

Before this, each reader built its own copy of the same character: the MCP
tools' (8 kept), the pages' narrow one (4 kept), the planner's (one per
plan, plus a module global for its levels) and the gear answer's (one per
call). On the demo (25,655 events) each build took the process up about
350 MB that the allocator never gave back, and three characters asked
through the page and the MCP held up to seven of them: 2.4 GB after four
uploads, against the compose kit's 1 GiB (measured on 0.8.0).

Now one manager holds them:
- one Copy per (stores, tenant, character), built from every event the
  analysis reads (prep.query, the event cache) with the KB's map sizes and
  no gear advice;
- replaced when the events changed (`probe`: the prep's version, the number
  of events and the newest one's time; the event cache answers both from
  memory) or the item catalog a build reads did, the new one swapped in before the old closes when the budget has
  room for both, else the old one closed first;
- at most `cap()` open (wowstats.analysis.budget: from the container's
  memory limit; ANALYSIS_COPIES_MAX), the least recently used closed past
  it, and before a build while the container's headroom is short of what
  one more copy may take (budget.copy_cost);
- one build at a time in the process: a build's transient (the rows as
  JSON for DuckDB to parse) is the biggest thing the process allocates,
  and two at once doubled the high-water mark. Each build ends with
  budget.trim(), so the heap gives that transient back;
- a request (`holding`: tools.call, the page's request, the page's own
  computation) keeps the copies it read open until it ends: a copy evicted
  meanwhile closes when its last holder lets go;
- gear advice is scored in the copy itself (`scored`): the advice's worn
  items and upgrades replace the copy's `gear` and `upgrade_candidates`
  rows for the time of one reader, under the copy's lock, and its own rows
  go back after. No second copy per gear answer.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import functools
import os
import re
import threading
import time
import uuid
import warnings
from collections import OrderedDict

from wowstats import priority
from wowstats.stores import SemanticError

# The tables gear advice is scored into (prep.build's `advice`): the rest of
# the copy never depends on the advice.
SCORED = ("gear", "upgrade_candidates")
# And the auction house's (prep.build's `prices`), read with the advice: the
# lane pack's build differs from the copy in these four tables only (`priced`).
PRICED = (*SCORED, "ah_prices", "ah_upgrades")


class Unlike(Exception):
    """The advice and prices give a column another type than the copy's
    (`priced`): the caller builds its own."""


class Closed(SemanticError):
    """A copy was closed under a reader that didn't hold it (`holding`)."""


class Copy:
    """One character's DuckDB copy and its semantic layer."""

    def __init__(self, key: tuple, probe: tuple, con, as_of: str | None):
        from . import budget, duck, semantic

        self.key, self.probe, self.con, self.as_of = key, probe, con, as_of
        # The event cache's snapshot its rows were read from, or it was last
        # found unchanged at: (number, prep version). None: rows from elsewhere.
        self.fight_image: tuple | None = None
        self.snap: tuple | None = None
        try:
            # A large uncompressed mirror competes with each query for the same
            # memory. Pack it once, before readers, if it exceeds the resident
            # share budget.split assumes for one copy.
            held = con.execute("SELECT SUM(memory_usage_bytes) FROM duckdb_memory()").fetchone()[0]
            if held > budget.current()["copy_limit"] // 4:
                con.execute("CHECKPOINT")
            semantic.prepare(con)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # BSL's own deprecation notes
                self.layer = semantic.Layer(con)
        except Exception:
            con.close()
            raise
        self.ro = duck.ReadOnlyDuck(con)
        self.ro.memo = {}  # the copy's rows change only in scored/priced, which keep their answers apart (_swapped)
        self.lock = threading.RLock()
        self.users = 0
        self.scratch = None
        self.closed = False
        self.used = time.monotonic()
        gear = con.execute("SELECT * FROM gear")
        cols = [d[0] for d in gear.description]
        self._worn = [dict(zip(cols, r, strict=True)) for r in gear.fetchall()]
        self._kept: dict = {}
        self._digests: dict[str, str] = {}
        self._bases: dict[str, frozenset[str]] | None = None

    def kept(self, key, make, keep=None):
        """What `make()` computes from this copy (and from what `key` names
        besides), once: kept in memory with the copy, gone when the copy is
        built again (the events changed) or closed. Never in the prepared
        tables: a key may name a Battle.net read (the owner, 30 Nov 2026).
        Each caller gets its own copy of the result. `keep(result)` False:
        handed out this once and not kept (a source that didn't answer)."""
        from . import duck

        with self.lock:
            if key in self._kept:
                got, read = self._kept[key]
                duck.note_reads(id(self.ro), read)  # what it was made from, for by_tables
                return copy.deepcopy(got)  # an answer's own, to shape as it likes
            with duck.reads() as reads:
                got = make()
            if keep is None or keep(got):
                self._kept[key] = (got, frozenset((reads.get(id(self.ro)) or (0, ()))[1]))
                return copy.deepcopy(got)
            return got

    def _direct(self) -> None:
        """A read of the connection past the runner (by_tables can't tell
        which tables it read): counted, and marked for reads()."""
        from . import duck

        with self.ro.lock:
            self.ro.runs += 1
        duck.note_reads(id(self.ro), (), 1, True)

    def bases(self, names) -> frozenset[str]:
        """The tables `names` (tables and the semantic layer's views) read,
        views followed to their tables. A name that is a word of a view's
        text counts as read: more tables than the view reads, never fewer."""
        with self.lock:
            self._check()
            if self._bases is None:
                cur = self.con.cursor()
                tables = {r[0] for r in cur.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
                views = dict(cur.execute("SELECT view_name, sql FROM duckdb_views() WHERE NOT internal").fetchall())
                known = tables | set(views)
                words = {v: {w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql or "") if w in known} - {v}
                         for v, sql in views.items()}
                out: dict[str, frozenset[str]] = {t: frozenset((t,)) for t in tables}
                for v in views:
                    seen, todo, base = {v}, [v], set()
                    while todo:
                        for w in words.get(todo.pop(), ()):
                            if w in tables:
                                base.add(w)
                            elif w not in seen:
                                seen.add(w)
                                todo.append(w)
                    out[v] = frozenset(base)
                self._bases = out
            got: set[str] = set()
            for n in names:
                if n not in self._bases:
                    raise KeyError(n)
                got |= self._bases[n]
            return frozenset(got)

    def digest(self, names) -> str:
        """What the tables `names` (and the views' tables) hold, as one
        digest: each table's row count and the sum of its rows' hashes,
        worked out once per copy. Rows in another order hash alike."""
        import hashlib

        with self.lock:
            self._check()
            parts = []
            for t in sorted(self.bases(names)):
                if t not in self._digests:
                    n, h = self.con.cursor().execute(f'SELECT count(*), sum(hash(t)) FROM "{t}" AS t').fetchone()
                    self._digests[t] = f"{n}:{h or 0}"
                parts.append(f"{t}={self._digests[t]}")
            return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]

    @property
    def sem(self) -> tuple:
        """(layer, read-only runner): what semantic.run and the planner take."""
        return self.layer, self.ro

    def _check(self) -> None:
        if self.closed:
            raise Closed(f"the copy of {self.key[-1]} was closed: ask again")

    def run(self, q: dict, max_rows: int | None = None) -> dict:
        """semantic.run on this copy, one question at a time."""
        from . import semantic

        with self.lock:
            self._check()
            self.used = time.monotonic()
            return semantic.run(self.layer, self.ro, q, *(() if max_rows is None else (max_rows,)))

    def rows(self, q: dict) -> list[dict]:
        from . import semantic

        with self.lock:
            self._check()
            return semantic.rows(self.layer, self.ro, q)

    def execute(self, sql: str):
        """A plain read of the copy's own (the planner's `meta` header), as
        sqlite3's execute: a cursor to fetch from."""
        with self.lock:
            self._check()
            self._direct()
            return self.con.cursor().execute(sql)

    @contextlib.contextmanager
    def _swapped(self, staged: dict):
        """Install the staged rows together, with the original tables held by
        DuckDB until the caller leaves. The caller holds the copy lock."""
        from . import duck

        suffix = uuid.uuid4().hex
        # Readers use their own cursors, so they need a committed swap. A
        # private cursor rolls its entire transaction back on close if an
        # insert fails, including when DuckDB itself already aborted it.
        with self.con.cursor() as cur:
            cur.execute("BEGIN")
            for table, rows in staged.items():
                original = f"{table}_{suffix}"
                types = [r[1] for r in cur.execute(f'DESCRIBE "{table}"').fetchall()]
                cur.execute(f'ALTER TABLE "{table}" RENAME TO "{original}"')
                cur.execute(f'CREATE TABLE "{table}" AS SELECT * FROM "{original}" LIMIT 0')
                duck._insert(cur, table, types, (rows[i:i + duck.CHUNK] for i in range(0, len(rows), duck.CHUNK)))
            cur.execute("COMMIT")

        previous = self.ro.memo
        self.ro.memo = {}
        try:
            yield self.sem
        finally:
            try:
                with self.con.cursor() as cur:
                    cur.execute("BEGIN")
                    for table in staged:
                        cur.execute(f'DROP TABLE "{table}"')
                        cur.execute(f'ALTER TABLE "{table}_{suffix}" RENAME TO "{table}"')
                    cur.execute("COMMIT")
            except Exception:
                self.close()  # a later reader must rebuild a copy whose restore failed
                raise
            finally:
                self.ro.memo = previous

    @contextlib.contextmanager
    def scored(self, advice: dict | None, char: str, upgrades: list[dict] | None = None, worn: str = "own"):
        """The copy with this gear advice scored in, for the time of the
        block: `upgrades` (the advice's `upgrades_all` when None) as
        upgrade_candidates, and the worn items scored for the advice's spec.
        `worn`: "own" keeps the copy's worn items (the events' sheet, as
        prep.build scores them), "advice" takes the advice's (the MCP's gear
        answer: the live sheet, Battle.net's items). The copy's lock is held
        throughout: no other reader sees the advice."""
        from . import prep

        ups = (advice or {}).get("upgrades_all") or [] if upgrades is None else upgrades
        with self.lock:
            self._check()
            self._direct()  # the swapped tables are the advice's, not the copy's
            stage = prep.advice_db(advice or {}, char, (advice or {}).get("class"), ups,
                                   worn=self._worn if worn == "own" else None)
            try:
                staged = {}
                for t in SCORED:
                    cols = [r[0] for r in self.con.execute(f'DESCRIBE "{t}"').fetchall()]
                    got = stage.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{t}"')
                    staged[t] = got.fetchall()
            finally:
                stage.close()
            with self._swapped(staged) as sem:
                yield sem

    @contextlib.contextmanager
    def priced(self, advice: dict | None, prices: list[dict] | None, char: str, ruleset: str | None, now=None):
        """The copy as prep.build(rows, char, advice=advice, prices=prices,
        now=now) makes it, for the time of the block: the gear scored by the
        advice, its upgrades, and the auction house (ah_prices, ah_upgrades)
        from `prices`, worked out by prep's own steps on a staging database
        that holds the copy's worn items and inventory. `ruleset`:
        prep.ruleset_of(rows, char). The lane pack read a second prep build
        and DuckDB mirror of the same events for these four tables (#752).
        Raises Unlike when a column would take another type than the copy's
        (the views are compiled for the copy's types). The copy's lock is
        held throughout."""
        from . import duck, prep

        with self.lock:
            self._check()
            self._direct()  # the swapped tables are the advice's and prices', not the copy's
            head = dict(self.con.execute("SELECT key, value FROM meta").fetchall())
            ups = (advice or {}).get("upgrades_all") or []
            stage = prep.advice_db(advice or {}, char, head.get("class"), ups, worn=self._worn)
            try:
                inv = self.con.execute('SELECT * FROM "inventory"').fetchall()
                n = len(stage.execute('PRAGMA table_info("inventory")').fetchall())
                stage.executemany(f'INSERT INTO inventory VALUES ({",".join("?" * n)})',
                                  [tuple(prep._scrub(v) for v in r) for r in inv])
                prep._ah(stage, prices or [], head.get("faction"), ruleset, now)
                staged = {}
                for t in PRICED:
                    info = stage.execute(f'PRAGMA table_info("{t}")').fetchall()
                    held = duck._held(stage, t, [c[1] for c in info])
                    types = [duck._column_type(stage, t, c[1], c[2], h) for c, h in zip(info, held, strict=True)]
                    if types != [r[1] for r in self.con.execute(f'DESCRIBE "{t}"').fetchall()]:
                        raise Unlike(t)
                    staged[t] = stage.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall()
            finally:
                stage.close()
            with self._swapped(staged) as sem:
                yield sem

    def memory(self) -> int:
        """The bytes DuckDB's buffer manager holds for this copy
        (duckdb_memory()), for the memory report; 0 while a reader holds it:
        the report never waits for a question."""
        if not self.lock.acquire(blocking=False):
            return 0
        try:
            if self.closed:
                return 0
            got = self.con.cursor().execute("SELECT sum(memory_usage_bytes) FROM duckdb_memory()").fetchone()
            return int(got[0] or 0) if got else 0
        finally:
            self.lock.release()

    def close(self) -> None:
        """Close now (waits for a question running on it)."""
        with self.lock:
            if not self.closed:
                self.closed = True
                self.fight_image = None
                try:
                    self.con.close()
                finally:
                    if self.scratch is not None:
                        self.scratch.close()


_LOCK = threading.Lock()
# One build at a time in the process; a request someone waits on gets it
# before a background build (wowstats.priority).
_BUILD = priority.Lock()
_COPIES: OrderedDict[tuple, Copy] = OrderedDict()
_KEY_LOCKS: dict[tuple, threading.Lock] = {}
_HELD: contextvars.ContextVar[list | None] = contextvars.ContextVar("copies_held", default=None)
_RETIRED: list[Copy] = []  # evicted while held: closed when the last holder lets go
STATS = {"builds": 0, "closed": 0}


def cap(env: dict | None = None) -> int:
    """How many copies stay open: ANALYSIS_COPIES_MAX, else the budget's."""
    from .budget import current

    raw = str((os.environ if env is None else env).get("ANALYSIS_COPIES_MAX") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            raise ValueError(f"ANALYSIS_COPIES_MAX={raw!r}: a whole number") from None
    return current()["copies"]


def key_of(store, char: str) -> tuple:
    """The copy's key: the stores and the person (wowstats.tenancy), the character."""
    from . import prep

    return (getattr(store, "vl_url", None), getattr(store, "vl_archive_url", None), getattr(store, "stream", None)
            or getattr(store, "logs_filter", None), getattr(store, "account_id", 0) or 0, prep.norm(char))


def probe_of(rows: list[dict]) -> tuple:
    """What says a copy of these events is out of date: the prep's version,
    how many, the newest, a digest of each one's id, revision and time (a
    late event, a retention cut and a new revision all move it; 25k events
    in about 10 ms), and the item catalog a build would read
    (prep.catalog_mark: a copy built before the catalog loaded has no
    item_values, and is built again once it is there)."""
    import hashlib

    from . import prep

    h = hashlib.blake2b(digest_size=16)
    for r in rows:
        h.update(f"{r.get('source_id')}|{r.get('rev')}|{r.get('_time')}|{r.get('char')}\n".encode())
    return (prep.PREP_VERSION, len(rows), max((str(r.get("_time") or "") for r in rows), default=""), h.hexdigest(),
            prep.catalog_mark())


@functools.cache
def map_sizes() -> dict:
    """The KB's map frames (kb.packaged's ui_map), as the analysis builds with."""
    from wowstats import forever

    return forever.game_lookups().map_sizes


# Inside by_tables: the store whose copies an answer may name by tables
# (its own App's: value_now asks that one again).
_HERE: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("copies_here", default=None)
# The copies the capture (answerdeps.capturing) read: {key: [write mark
# before the read, the copy or None, its runner's query count then, handed
# out in this capture]}.
_NARROW: contextvars.ContextVar[dict | None] = contextvars.ContextVar("copies_narrow", default=None)


@contextlib.contextmanager
def by_tables(store):
    """What the code inside reads of a character's copy (`of`, this store's)
    counts as a read of the copy's tables its queries touched, with what
    they hold (answerdeps.note_value "tables": ui.App.value_now builds the
    copy again and compares), not of every event of the character. One
    position made the fights and dungeons pages, 9 s of a rebuild, work
    out again what came out the same (#821). Each capture inside (an
    answer, eventcache.computed's cache) notes its own reads when it ends,
    so a kept value replays them. Falls back to the whole character's
    events when it can't tell what was read: no copy, a read of the
    connection past the runner (scored, priced, execute), another thread's
    query meanwhile, the read failing. Enter it around the capture."""
    tok = _HERE.set(key_of(store, "")[:-1])
    try:
        yield
    finally:
        _HERE.reset(tok)


@contextlib.contextmanager
def _capture_scope():
    """Around each answerdeps capture inside by_tables (answerdeps.around_captures)."""
    here = _HERE.get()
    if here is None:
        yield
        return
    from . import duck

    got: dict = {}
    for key, (mark, cp, _runs, _own) in (_NARROW.get() or {}).items():
        if cp is not None:  # handed out around: read here through it
            got[key] = [mark, cp, cp.ro.runs, False]
    tok = _NARROW.set(got)
    try:
        with duck.reads() as read:
            yield
    finally:
        _NARROW.reset(tok)
    _note_reads(got, read, here)


def _note_reads(got: dict, read: dict, here: tuple) -> None:
    from wowstats import answerdeps

    for key, (mark, cp, runs, own) in got.items():
        seen = read.get(id(cp.ro)) if cp is not None else None
        if seen is None and not own:
            continue  # a copy from around, not read in this capture
        tables = None
        if cp is not None and key[:-1] == here and seen is not None and not seen[2] \
                and not cp.closed and cp.ro.runs - runs == seen[0]:
            try:
                tables = sorted(seen[1])
                value = cp.digest(tables)
            except (KeyError, Closed):
                tables = None
        if tables:
            answerdeps.note_value("tables", f"{key[-1]}|{','.join(tables)}", value, mark)
        else:
            from wowstats import eventcache

            # As rows() records it, at the write mark taken before the read.
            answerdeps.note(answerdeps.events_token(mark[0], mark[1], eventcache.norm_char(key[-1])), str(mark[2]))


def value_now(store, arg: str) -> str | None:
    """A "tables" value (by_tables) as the character's copy holds it now:
    the copy built again when the events moved. None: no copy."""
    char, _, names = arg.rpartition("|")
    with holding():
        cp = of(store, char)
        return None if cp is None else cp.digest(names.split(","))


def of(store, char: str, rows: list[dict] | None = None) -> Copy | None:
    """The character's copy (_of). Inside by_tables, the read is recorded
    there, not as a read of the character's events."""
    narrow = _NARROW.get() if rows is None else None
    if narrow is None:
        return _of(store, char, rows)
    from wowstats import answerdeps

    key = key_of(store, char)
    mark = answerdeps.value_mark(store)
    cp = None
    try:
        with answerdeps.apart():
            cp = _of(store, char, rows)
    finally:
        prior = narrow.get(key)
        if cp is None or (prior is not None and prior[1] is not None and prior[1] is not cp):
            narrow[key] = [mark if prior is None else prior[0], None, 0, True]  # the whole character's
        elif prior is None:
            with cp.ro.lock:
                narrow[key] = [mark, cp, cp.ro.runs, True]
        elif prior[1] is cp:
            prior[3] = True
    return cp


def _of(store, char: str, rows: list[dict] | None = None) -> Copy | None:
    """The character's copy, built when there is none or its events changed
    (None when the character has no events). `rows`: prep.query's answer,
    when the caller already read it.

    While the event cache's snapshot is the one the open copy's rows were
    read from, or last found unchanged at, the copy is handed out as it is.
    Without that, every call read the character's whole history again and
    hashed it to learn that nothing had changed: 104 times in one walk of
    the tools, 0.07 s each on 58,000 events (2026-11-29)."""
    from wowstats import eventcache

    from . import prep

    key = key_of(store, char)
    snap = None
    if rows is None:
        with _LOCK:
            cp = _COPIES.get(key)
            known = cp.snap if cp is not None and not cp.closed else None
        # Only a copy whose rows came through the store's event cache has a
        # snapshot: then the cache is asked for its number, not for the rows.
        if known is not None and known == (store.cache.read_mark(key[-1]), prep.PREP_VERSION, prep.catalog_mark()):
            with _LOCK:
                if _COPIES.get(key) is cp and not cp.closed:
                    return _hand_out(key, cp)
        with eventcache.reading() as seen, eventcache.marking() as marks:
            rows = prep.source_events(store, store.stream, key[-1])
        eventcache.replay(seen)
        as_of = eventcache.as_of(seen, key[-1])
        # The number of the very snapshot these rows are, when a cache
        # handed them out: no refresh can slip between the two.
        mark = marks.get(eventcache.norm_char(key[-1]))
        snap = (mark, prep.PREP_VERSION, prep.catalog_mark()) if mark else None
    else:
        as_of = None
    if not rows:
        return None
    probe = probe_of(rows)
    with _LOCK:
        cp = _COPIES.get(key)
        if cp is not None and cp.probe == probe and not cp.closed:
            cp.snap = snap or cp.snap
            return _hand_out(key, cp)
        klock = _KEY_LOCKS.setdefault(key, threading.Lock())
    with klock:  # one build per character: the page's parallel requests wait for it
        from . import budget

        # The container's headroom now: past the cap or short of room, the
        # same way out (budget's docstring).
        large = len(rows) >= prep.DISK_HISTORY_ROWS
        need = budget.copy_cost()
        if large:
            # SQLite preparation and the new DuckDB can both be live during the mirror.
            need += budget.current()["copy_limit"]
        lack = budget.to_close(need)
        closed_idle = False
        with _LOCK:
            cp = _COPIES.get(key)
            if cp is not None and cp.probe == probe and not cp.closed:
                cp.snap = snap or cp.snap
                return _hand_out(key, cp)
            old = _COPIES.get(key)
            # Room for the new one beside the old one? Else the old one goes first.
            if old is not None and (len(_COPIES) + 1 > cap() or lack):
                closed_idle = not old.users
                _evict(key)
                old = None
                lack -= 1
            # Short of headroom still: the least recently used close, as past the cap.
            for k in [k for k in _COPIES if k != key][:max(0, lack)]:
                closed_idle |= not _COPIES[k].users
                _evict(k)
        if large and closed_idle:
            budget.trim()
        new = _build(key, probe, rows, as_of, (store.cache, snap[0]) if snap else None)
        new.snap = snap
        with _LOCK:
            if key in _COPIES:
                _evict(key)
            _COPIES[key] = new
            out = _hand_out(key, new)
            over = [k for k in _COPIES if k != key][:max(0, len(_COPIES) - cap())]
            for k in over:
                _evict(k)
        return out


def build(rows: list[dict], char: str, key: tuple | None = None, probe: tuple | None = None,
          as_of: str | None = None, *, snapshot=None) -> Copy:
    """A copy of these events, as `of` builds one (one build at a time in the
    process), outside the manager when called directly (tests)."""
    from wowstats.mcp import route

    from . import TABLES, budget, duck, prep

    with _BUILD, contextlib.ExitStack() as cleanup:
        # A file-backed database can evict its checkpointed blocks under a
        # tight copy budget. Scratch lives as long as the last held reader.
        scratch = None
        if len(rows) >= prep.DISK_HISTORY_ROWS:
            scratch = cleanup.enter_context(duck.scratch("wow-analysis-"))

        def work(name):
            return {"database": os.path.join(scratch, name)} if scratch else {}

        probe = probe_of(rows) if probe is None else probe
        path = kept_path(key, probe)
        con = None
        if path is not None and os.path.exists(path):
            try:
                con = duck.restore(path, **work("restored.duckdb"))
            except Exception:  # noqa: BLE001 - a file another version or a crash left: built again
                con = None
        stage = None
        if con is None:
            if key is not None and not budget.short(budget.copy_cost()):
                with _LOCK:
                    prior = _COPIES.get(key)
                    previous = prior.fight_image if prior and not prior.closed else None
                stage = prep.FightStage(budget.current()["copy_limit"] // 16, previous)
            db = prep.build(rows, char, route.reference(), map_sizes=map_sizes(), fight_stage=stage, snapshot=snapshot)
            from wowstats import prebuilt

            if not prebuilt.building():  # a request reads a kept copy, only the builder writes one
                path = None
            if path is not None:
                os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            try:
                con = duck.mirror(db, TABLES, keep=path, **work("built.duckdb"))
            except OSError:  # the state folder full or read-only: the copy without its file
                con = duck.mirror(db, TABLES, **work("uncached.duckdb"))
                path = None
            finally:
                db.close()
            if path is not None:
                _prune(path)
        try:
            cp = Copy(key or ("built", prep.norm(char)), probe, con, as_of)
            if stage:
                cp.fight_image = stage.image
        finally:
            budget.trim()
        if scratch:
            cp.scratch = cleanup.pop_all()
        STATS["builds"] += 1
        return cp


def kept_path(key: tuple | None, probe: tuple) -> str | None:
    """Where the copy of these events is kept between runs: the state
    folder's copies/, named by the stores, person and character (key) and
    by the events, prep version and item catalog (probe). A restart reads
    it back (duck.restore) instead of building it again: the owner's
    character took 34 s to its first answer after each restart (#752).
    None without a state folder, or for a copy outside the manager."""
    import hashlib

    from wowstats import __version__

    folder = (os.environ.get("ANALYSIS_STATE_DIR") or os.environ.get("WOW_STATE_DIR") or "").strip()
    if not folder or key is None or key[0] == "built":
        return None
    def digest(v) -> str:
        return hashlib.sha256(repr(v).encode()).hexdigest()[:20]

    # The release too: its prep and route data are what built the file. The
    # item catalog apart: a first answer builds the copy before the catalog
    # is loaded and again after, and both files stay for the next restart.
    events, catalog = probe[:-1], probe[-1]
    d = os.path.join(folder, "copies")
    return os.path.join(d, f"{digest(key)}-{digest((__version__, events))}-{digest(catalog)}.duckdb")


def _prune(path: str) -> None:
    """The same character's copies of other events: gone once these are kept."""
    d, name = os.path.split(path)
    who, events = name.split("-")[:2]
    for other in os.listdir(d):
        parts = other.split("-")
        if parts[0] == who and parts[1:2] != [events]:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(d, other))


def _build(key: tuple, probe: tuple, rows: list[dict], as_of: str | None, snapshot=None) -> Copy:
    return build(rows, key[-1], key, probe, as_of, snapshot=snapshot)


def _hand_out(key: tuple, cp: Copy) -> Copy:
    """(under _LOCK) Most recently used, and held by the current request."""
    _COPIES.move_to_end(key)
    cp.used = time.monotonic()
    held = _HELD.get()
    if held is not None and not any(x is cp for x in held):
        held.append(cp)
        cp.users += 1
    return cp


def _evict(key: tuple) -> None:
    """(under _LOCK) Out of the map; closed now unless a request holds it."""
    cp = _COPIES.pop(key, None)
    if cp is None:
        return
    if cp.users > 0:
        _RETIRED.append(cp)
    else:
        _close(cp)


def _close(cp: Copy) -> None:
    cp.close()
    STATS["closed"] += 1


@contextlib.contextmanager
def holding():
    """One request's scope: every copy it reads stays open until it ends.
    Nested scopes share the outer one."""
    if _HELD.get() is not None:
        yield
        return
    held: list[Copy] = []
    token = _HELD.set(held)
    try:
        yield
    finally:
        _HELD.reset(token)
        with _LOCK:
            for cp in held:
                cp.users -= 1
            done = [cp for cp in _RETIRED if cp.users <= 0]
            _RETIRED[:] = [cp for cp in _RETIRED if cp.users > 0]
        for cp in done:
            _close(cp)


def live() -> list[Copy]:
    """Every copy still open: the kept ones and the retired ones a request holds."""
    with _LOCK:
        return [cp for cp in [*_COPIES.values(), *_RETIRED] if not cp.closed]


def stats() -> dict:
    """For /healthz: how many copies are open, the cap, the builds so far."""
    return {"analysis_copies": len(live()), "analysis_copies_max": cap(), "analysis_copy_builds": STATS["builds"]}


def clear() -> None:
    """Close every copy (tests; a process reset)."""
    with _LOCK:
        gone = [*_COPIES.values(), *_RETIRED]
        _COPIES.clear()
        _RETIRED.clear()
    for cp in gone:
        cp.close()


_EMPTY: list[Copy] = []


def empty() -> Copy:
    """A copy of an empty prep, built once and never evicted: what the page
    reads for a character with no events (every metric NULL, never 0)."""
    from wowstats.mcp import route

    from . import TABLES, duck, prep

    with _LOCK:
        if not _EMPTY:
            db = prep.build([], "", route.reference())
            try:
                _EMPTY.append(Copy(("empty",), (), duck.mirror(db, TABLES), None))
            finally:
                db.close()
        return _EMPTY[0]


@contextlib.contextmanager
def temporary(db):
    """A copy of a prep build of the caller's own (no events of a character:
    the gear answer of a character the stores never saw), closed after."""
    from . import TABLES, duck

    con = duck.mirror(db, TABLES)
    cp = Copy(("temporary",), (), con, None)
    try:
        yield cp
    finally:
        cp.close()


def _register() -> None:
    from wowstats import answerdeps

    answerdeps.around_captures(_capture_scope)


_register()
