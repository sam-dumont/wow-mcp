"""Where the game events live: VictoriaLogs (the default) or one SQLite file
per person. Every read, write, deletion and health check of the events goes
through here; nothing else in the app speaks to VictoriaLogs' HTTP API
(tests/test_eventstore.py fails on a stray one).

EVENTS_STORE picks it (events_location):

- `vl` (the default): VictoriaLogs at VL_URL, each person a tenant
  (AccountID, stores.tenant_headers), older days optionally in a second
  VictoriaLogs (VL_ARCHIVE_URL), friends on FRIENDS_VL_URL.
- `sqlite:/data/events`: a folder with one file per person,
  events-<account id>.sqlite. A query is answered by wow_forever_coach.logsql over
  the rows the file's index narrows it to (character, feed, time); there is
  no VictoriaLogs to fall back on, so the app's queries all stay inside the
  subset (tests/test_eventstore.py, the logsql conformance and the slices
  run on this store too). No archive, no VictoriaLogs UI or Grafana; a
  backup is a copy of the folder with the app stopped.

The rows read back are shaped like VictoriaLogs' answers, from either:
every value a string, empty values left out, `_time` in RFC 3339 UTC.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
import pickle
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from wow_forever_coach import logsql
from wow_forever_coach.ingest import STREAM_FIELDS
from wow_forever_coach.logsql import Not, Stats, Term, fmt_time, lenient, top_terms
from wow_forever_coach.stores import VL_GATE

from . import stores
from .stores import QUERY_TIMEOUT, SourceError, iso_us, parse_t, tenant_headers

DEFAULT_VL_URL = "http://victorialogs:9428"
SQLITE = "sqlite:"


class Unanswerable(SourceError):
    """A query outside what the SQLite store answers (wow_forever_coach.logsql's
    subset). A SourceError: an app query that hits it fails like a store
    that didn't answer, never with a guess."""


def events_location(env: dict) -> str:
    """The events' store from the settings: VL_URL, or `sqlite:<folder>`
    with EVENTS_STORE=sqlite:<folder>."""
    choice = (env.get("EVENTS_STORE") or "vl").strip()
    if choice == "vl":
        return (env.get("VL_URL") or DEFAULT_VL_URL).strip().rstrip("/")
    if choice.startswith(SQLITE) and len(choice) > len(SQLITE):
        return SQLITE + choice[len(SQLITE):].rstrip("/")
    raise ValueError(f"EVENTS_STORE={choice!r}: `vl` (VictoriaLogs at VL_URL) or sqlite:<folder>, "
                     "e.g. sqlite:/data/events")


def is_sqlite(location: str) -> bool:
    return location.startswith(SQLITE)


def describe(location: str) -> str:
    """For the log and the admin page: the folder, or VictoriaLogs' host and
    port (a user:password@ in the URL stays out)."""
    if is_sqlite(location):
        return f"SQLite files in {location[len(SQLITE):]}"
    u = urllib.parse.urlsplit(location)
    return f"VictoriaLogs at {u.hostname}{f':{u.port}' if u.port else ''}"


_OPEN: dict[str, object] = {}
_OPEN_LOCK = threading.Lock()

# The write generation of each (store, tenant): moved by every write this
# process makes (append, delete), after the rows are readable. Every cache
# of what the events say keeps the generation it read at and is out of date
# once it moved (wow_forever_coach.eventcache, ui.App's answers, wow_forever_coach.prebuilt,
# the MCP's character list, the plan's inputs). Testing sam-dumont/wow-mcp#239, a character
# ingested for the first time was "no events for X" until those caches'
# clocks ran out. Writes from another process (the demo seeded straight to
# VictoriaLogs) don't move it: the page's minute check (prebuilt) still
# finds those.
_GEN: dict[tuple[str, int], int] = {}
_GEN_LOCK = threading.Lock()
# What each write touched (sam-dumont/wow-mcp#689), per (store, tenant): the last generation
# that moved a character, a character's feed, a character's feed and kind
# ((char,), (char, feed), (char, feed, kind)), and "?": the last write whose
# rows aren't known (a delete, another process' rows seen by the publisher).
# Bounded by the characters, feeds and kinds, not by the writes.
_TOUCHED: dict[tuple[str, int], dict] = {}


def touched_of(lines) -> set[tuple[str, str, str]] | None:
    """{(character, feed, kind)} of screened lines (bytes or dicts); None
    when a line can't be read (the write then counts as touching all)."""
    from .eventcache import norm_char

    out = set()
    for line in lines:
        try:
            ev = line if isinstance(line, dict) else json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        out.add((norm_char(str(ev.get("char") or "")), str(ev.get("feed") or ""), str(ev.get("kind") or "")))
    return out


def changed(location: str, tenant: int, touched: set | None = None) -> None:
    """Invalidate local readers after a write or an observed external change.
    `touched`: what the write's rows were (touched_of); None: not known.
    With the run's bus (share): the write's generation is the run's, the
    same in every process of the server."""
    key = (location.rstrip("/"), int(tenant))
    with _GEN_LOCK:
        if _SHARED is not None:
            _SHARED.write(key[0], key[1], touched)
            _SHARED.mine()
            _pull(force=True)
            return
        _note(key, _GEN.get(key, 0) + 1, touched)


def _note(key: tuple[str, int], gen: int, touched: set | None) -> None:
    """Generation `gen` of `key` took a write of `touched` (None: not known). Under _GEN_LOCK."""
    _GEN[key] = max(_GEN.get(key, 0), gen)
    t = _TOUCHED.setdefault(key, {})
    if touched is None:
        t["?"] = gen
        return
    for char, feed, kind in touched:
        t[(char,)] = t[(char, feed)] = t[(char, feed, kind)] = t[("*", feed)] = t[("*", feed, kind)] = gen


# The run's bus (wow_forever_coach.bus) when the server runs as several processes:
# the writes any of them made, folded in before each read here.
_SHARED = None


def share(bus) -> None:
    """Take the write generations from `bus` (wow_forever_coach.bus.Bus) from now on;
    None: this process' own again (the counters start over)."""
    global _SHARED
    with _GEN_LOCK:
        _SHARED = bus
        _GEN.clear()
        _TOUCHED.clear()
        if bus is not None:
            bus.mine()
            _pull(force=True)


# How often a read looks at the bus for another process' writes. A page's
# staleness check reads every answer's inputs, about 13 event tokens each:
# one look per token was half of a /healthz over 20 people's sets (sam-dumont/wow-mcp#825's
# probe at 300 ms). This process' own writes are folded in at once
# (changed); another's (the page's uploads, seen by a builder) within this.
PULL_S = 0.05
_PULLED_AT = -math.inf


def _pull(force: bool = False) -> None:
    """The bus' writes this process has not folded in yet. Under _GEN_LOCK."""
    global _PULLED_AT
    if _SHARED is None:
        return
    now = time.monotonic()
    if not force and now - _PULLED_AT < PULL_S:
        return
    _PULLED_AT = now
    for loc, tenant, gen, touched in _SHARED.new_writes():
        _note((loc, int(tenant)), gen, touched)


def _unknown(location: str, tenant: int) -> int:
    """The last generation whose write didn't say its rows."""
    with _GEN_LOCK:
        _pull()
        return (_TOUCHED.get((location.rstrip("/"), int(tenant))) or {}).get("?", 0)


def known_since(location: str, tenant: int, gen: int) -> bool:
    """Every write since generation `gen` says which rows it touched."""
    return _unknown(location, tenant) <= gen


def touched_after(location: str, tenant: int, parts: tuple[str, ...], gen: int) -> bool:
    """Whether a write since generation `gen` touched rows a read of `parts`
    (wow_forever_coach.answerdeps.events_token: a character, its feed, its kind, or
    "*" for any row) returns."""
    key = (location.rstrip("/"), int(tenant))
    with _GEN_LOCK:
        _pull()
        if _GEN.get(key, 0) <= gen:
            return False
        t = _TOUCHED.get(key) or {}
        if t.get("?", 0) > gen or parts == ("*",):
            return True
        return t.get(tuple(parts), 0) > gen


def generation(location: str, tenant: int) -> int:
    """How many writes this process (with the run's bus: the server's
    processes) made to `location` for `tenant`."""
    key = (location.rstrip("/"), int(tenant))
    if _SHARED is None:
        return _GEN.get(key, 0)
    with _GEN_LOCK:
        _pull()
        return _GEN.get(key, 0)


def generation_of(store) -> int:
    """The write generation of a store object (wow_forever_coach.stores.Store, the
    MCP's Store): its events' location and tenant. 0 for one without them
    (a test's fake)."""
    location = getattr(store, "vl_url", None)
    if not isinstance(location, str):
        return 0
    return generation(location, getattr(store, "account_id", 0) or 0)


def save_folds() -> None:
    """Every SQLite store's kept stats answers, to disk (SQLiteEvents.save_folds):
    called once a build is done."""
    with _OPEN_LOCK:
        open_ = list(_OPEN.values())
    for s in open_:
        if isinstance(s, SQLiteEvents):
            with contextlib.suppress(OSError):  # a full or read-only folder: worked out again after a restart
                s.save_folds()


class _FoldUnpickler(pickle.Unpickler):
    """Only the types a fold holds: a file in the events folder is the
    process' own, and still no class of its choosing is built from it."""
    OK = {("builtins", n) for n in ("dict", "list", "tuple", "set", "frozenset", "int", "float", "str", "bool")} \
        | {("datetime", "datetime"), ("datetime", "timezone"), ("datetime", "timedelta")}

    def find_class(self, module, name):
        if (module, name) not in self.OK:
            raise pickle.UnpicklingError(f"{module}.{name}")
        return super().find_class(module, name)


def _worth_keeping(state: dict) -> bool:
    """A fold far smaller than the rows it sums up: the account's per
    character counts and latest times (thousands of rows a group). The
    house's price stats by item and day hold two rows a group: saved, they
    made a 200 MB file that took 2.9 s to read back, about what folding
    them again costs (measured on the owner's history, sam-dumont/wow-mcp#752)."""
    groups = state.get("g") or {}
    return sum(g[1] for g in groups.values()) >= 100 * max(1, len(groups))


def _save_folds(path: Path, folds: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        os.chmod(tmp, 0o600)
        pickle.dump({"v": 1, "folds": folds}, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, path)


def _load_folds(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            got = _FoldUnpickler(f).load()
        return got["folds"] if isinstance(got, dict) and got.get("v") == 1 else {}
    except FileNotFoundError:
        return {}
    except Exception:  # noqa: BLE001 - another version's or a torn file: worked out again
        return {}


def get(location: str):
    """The store at `location` (an http(s) URL or sqlite:<folder>), one per
    process."""
    location = location.rstrip("/")
    with _OPEN_LOCK:
        s = _OPEN.get(location)
        if s is None:
            s = _OPEN[location] = SQLiteEvents(location[len(SQLITE):]) if is_sqlite(location) \
                else VictoriaLogs(location)
        return s


# ---------------------------------------------------------------- VictoriaLogs


class VictoriaLogs:
    """VictoriaLogs' HTTP API, in the caller's tenant."""

    kind = "vl"
    archive = True  # VL_ARCHIVE_URL may name a second one for older days

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def query(self, tenant: int, q: str, start: datetime, end: datetime, limit: int) -> list[dict]:
        """One request, through the process' gate (stores.VL_GATE)."""
        with VL_GATE:
            body = stores.http_get(f"{self.url}/select/logsql/query", {
                "query": q, "start": iso_us(start), "end": iso_us(end), "limit": str(limit),
            }, headers=tenant_headers(tenant))
        return [json.loads(line) for line in body.splitlines() if line.strip()]

    def append(self, tenant: int, lines: list[bytes]) -> None:
        """Screened NDJSON lines (wow_forever_coach.ingest) to the jsonline API, which
        answers 200 and stores nothing unless the content type is
        application/stream+json."""
        q = urllib.parse.urlencode({"_stream_fields": STREAM_FIELDS, "_time_field": "_time", "_msg_field": "_msg"})
        req = urllib.request.Request(f"{self.url}/insert/jsonline?{q}", data=b"\n".join(lines) + b"\n",
                                     method="POST", headers={"Content-Type": "application/stream+json",
                                                             **tenant_headers(tenant)})
        at = describe(self.url)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                r.read()
        except urllib.error.HTTPError as e:
            raise SourceError(f"{at} answered {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise SourceError(f"{at} unreachable: {e}") from None
        self.flush(tenant)
        changed(self.url, tenant, touched_of(lines))

    def flush(self, tenant: int = 0) -> None:
        """Make what was just stored searchable now: VictoriaLogs holds new
        rows in memory for up to a few seconds first, and a read in between
        (the page right after /ingest, its write generation moved) would
        cache the answer without them. Best effort: a VictoriaLogs that
        refuses it (-forceFlushAuthKey) is only that late."""
        try:
            # A POST (v1.54.0 answers a GET 405, so the flush silently didn't
            # happen: sam-dumont/wow-mcp#240's logsql job), in the caller's tenant like every
            # request here (it flushes every tenant's rows all the same).
            req = urllib.request.Request(f"{self.url}/internal/force_flush", data=b"", method="POST",
                                         headers=tenant_headers(tenant))
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
        except (urllib.error.URLError, OSError):
            pass

    def delete(self, tenant: int, auth_key: str = "", before: datetime | None = None) -> dict:
        """Every event of the tenant, or only those older than `before`: a
        delete task (VictoriaLogs needs -delete.enable, and -deleteAuthKey
        when `auth_key` is given)."""
        flt = "*" if before is None else f"_time:<{iso_us(before)}"
        body = urllib.parse.urlencode({"filter": flt, **({"authKey": auth_key} if auth_key else {})}).encode()
        req = urllib.request.Request(f"{self.url}/delete/run_task", data=body, method="POST",
                                     headers={**tenant_headers(tenant),
                                              "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise SourceError(f"VictoriaLogs refused the delete: {e.code} "
                              f"{e.read(200).decode('utf-8', 'replace')}") from None
        changed(self.url, tenant)
        return out

    def health(self, timeout: float = 5) -> dict:
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(f"{self.url}/health", timeout=timeout) as r:  # noqa: S310 - our own env's
                r.read(4096)
            return {"ok": True, "ms": round((time.monotonic() - t0) * 1000)}
        except Exception as e:  # noqa: BLE001 - any failure is the answer
            return {"ok": False, "ms": round((time.monotonic() - t0) * 1000), "error": type(e).__name__}


# ---------------------------------------------------------------- SQLite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    t_us INTEGER NOT NULL,
    char TEXT,
    feed TEXT,
    source_id TEXT,
    line_key BLOB NOT NULL UNIQUE,
    row TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_char_feed_time ON events (char, feed, t_us);
CREATE INDEX IF NOT EXISTS events_time ON events (t_us);
"""


def stored(ev: dict, now: datetime | None = None) -> dict:
    """An event as VictoriaLogs stores and answers it: every value a string
    (numbers in the text they were sent as, booleans true/false, nested
    values as compact JSON), empty and null values left out, `_time` in
    RFC 3339 UTC."""
    out: dict[str, str] = {}
    for k, v in ev.items():
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            v = "true" if v else "false"
        elif isinstance(v, (int, float)):
            v = json.dumps(v)
        elif isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        out[k] = str(v)
    t = parse_t(out.get("_time"))
    if t.year < 2:
        t = now or datetime.now(UTC)
    out["_time"] = fmt_time(t if t.tzinfo else t.replace(tzinfo=UTC))
    return out


def _us(t: datetime) -> int:
    t = t if t.tzinfo else t.replace(tzinfo=UTC)
    return int((t - datetime(1970, 1, 1, tzinfo=UTC)).total_seconds() * 1_000_000)


def _prefilter(where) -> tuple[list[str], list, int | None, int | None]:
    """SQL conditions that keep at least every row the filter can match:
    the positive top-level terms on the indexed columns (character, feed)
    and the absolute time bounds. wow_forever_coach.logsql then applies the whole
    filter to what's left."""
    conds, args, lo, hi = [], [], None, None
    for t in top_terms(where):
        neg = isinstance(t, Not) and isinstance(t.x, Term)
        if neg:
            t = t.x
        if not isinstance(t, Term):
            continue
        if t.field in ("char", "feed") and t.op == "any":
            # `char:*`: the column (the prices' and the setup's rows have none).
            conds.append(f"IFNULL({t.field}, '') {'=' if neg else '!='} ''")
            continue
        if t.field not in ("char", "feed", "_time") and t.op in ("eq", "in", "any") and '"' not in t.field:
            # Any other field, from the row's JSON in SQLite's C (sam-dumont/wow-mcp#752): a row
            # the term refuses is never parsed in Python. Every stored value
            # is text (stored), and a missing one reads "" as in Term.match.
            # A whole-store read for one field's value (`demo:=true`, a kind,
            # a few item keys) parsed every row of the store, 617,000 on the
            # owner's data, to keep none or a handful.
            v = f"IFNULL(json_extract(row, '$.\"{t.field}\"'), '')"
            if t.op == "any":
                conds.append(f"{v} {'=' if neg else '!='} ''")
            else:
                vals = t.values[:1] if t.op == "eq" else t.values
                conds.append(f"{v} {'NOT IN' if neg else 'IN'} ({', '.join('?' * len(vals))})")
                args += [str(x) for x in vals]
            continue
        if neg and t.field in ("char", "feed") and t.op in ("eq", "in"):
            # `-feed:wow-combatlog`: a character's read skips its fights' rows unparsed.
            vals = t.values[:1] if t.op == "eq" else t.values
            conds.append(f"IFNULL({t.field}, '') NOT IN ({', '.join('?' * len(vals))})")
            args += [str(x) for x in vals]
            continue
        if neg:
            continue
        if t.field in ("char", "feed") and t.op in ("eq", "in"):
            conds.append(f"{t.field} IN ({', '.join('?' * len(t.values))})")
            args += list(t.values)
        elif t.field == "feed" and t.op == "prefix" and t.values[0]:
            # A range on the text: `wow-*` is every feed from "wow-" up to,
            # not including, "wow." ("-" plus one).
            p = t.values[0]
            conds.append("feed >= ? AND feed < ?")
            args += [p, p[:-1] + chr(ord(p[-1]) + 1)]
        elif t.op == "time" and t.rel_s is None:
            if t.lo is not None:
                lo = max(lo or -(2 ** 62), _us(t.lo))
            if t.hi is not None:
                hi = min(hi if hi is not None else 2 ** 62, _us(t.hi))
    return conds, args, lo, hi


def _foldable(parsed) -> bool:
    """One stats pipe that Stats.fold answers, and no time relative to now."""
    def rel(x) -> bool:
        if isinstance(x, Term):
            return x.op == "time" and x.rel_s is not None
        return any(rel(y) for y in (getattr(x, "xs", None) or [getattr(x, "x", None)]) if y is not None)

    return (len(parsed.pipes) == 1 and isinstance(parsed.pipes[0], Stats) and parsed.pipes[0].foldable()
            and not rel(parsed.where))


def _header_filter(where, now):
    """For a character/feed filter, test each distinct pair once per read."""
    for term in top_terms(where):
        term = term.x if isinstance(term, Not) else term
        if not isinstance(term, Term) or term.field not in ("char", "feed"):
            return None

    @functools.lru_cache(maxsize=256)
    def matches(char, feed):
        return where.match({"char": char, "feed": feed}, now)

    return matches


def _header_stats(parsed) -> bool:
    stats = parsed.pipes[0]
    fields = {name for name, _ in stats.by}
    for _, fn in stats.funcs:
        fields.update(fn.args)
    return fields <= {"char", "feed", "source_id", "_time"}


class SQLiteEvents:
    """One SQLite file per person in `folder` (events-<account id>.sqlite),
    in WAL mode. The same line sent twice is stored once (the shipper
    resends a file whose answer it didn't get); a record sent again with a
    change (a growing level split, a higher `rev`) is a new line, kept like
    VictoriaLogs keeps it, and the readers' dedupe picks the newest."""

    kind = "sqlite"
    archive = False

    def __init__(self, folder: str):
        self.location = SQLITE + folder  # as named, the write generation's key (Store.vl_url)
        self.folder = Path(folder)
        self._made: set[Path] = set()
        self._lock = threading.Lock()

    def path(self, tenant: int) -> Path:
        return self.folder / f"events-{int(tenant)}.sqlite"

    @contextlib.contextmanager
    def _conn(self, tenant: int, create: bool):
        p = self.path(tenant)
        if not create and not p.exists():
            yield None
            return
        if create:
            self.folder.mkdir(parents=True, exist_ok=True)
        try:
            con = sqlite3.connect(p, timeout=QUERY_TIMEOUT, isolation_level=None)
        except sqlite3.Error as e:
            raise SourceError(f"{p}: {e}") from None
        try:
            if p not in self._made:
                with self._lock:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.executescript(_SCHEMA)
                    self._made.add(p)
            con.execute("PRAGMA synchronous=NORMAL")
            yield con
        except sqlite3.Error as e:
            raise SourceError(f"{p}: {e}") from None
        finally:
            con.close()

    def append(self, tenant: int, lines: list[bytes] | list[dict]) -> int:
        """Screened lines (wow_forever_coach.ingest) or event dicts; how many were new."""
        now = datetime.now(UTC)
        rows = []
        for line in lines:
            ev = line if isinstance(line, dict) else json.loads(line, parse_int=str, parse_float=str,
                                                                  parse_constant=str)
            r = stored(ev, now)
            text = json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            rows.append((_us(parse_t(r["_time"])), r.get("char"), r.get("feed"), r.get("source_id"),
                         hashlib.blake2b(text.encode(), digest_size=16).digest(), text))
        if not rows:
            return 0
        with self._conn(tenant, create=True) as con:
            con.execute("BEGIN IMMEDIATE")
            before = con.total_changes
            con.executemany("INSERT OR IGNORE INTO events (t_us, char, feed, source_id, line_key, row) "
                            "VALUES (?, ?, ?, ?, ?, ?)", rows)
            con.execute("COMMIT")
            new = con.total_changes - before
        if new:
            changed(self.location, tenant, touched_of(lines))
        return new

    def query(self, tenant: int, q: str, start: datetime, end: datetime, limit: int) -> list[dict]:
        limit = max(0, int(limit))
        try:
            parsed = logsql.parse(q)
        except logsql.Unsupported as e:
            raise Unanswerable(f"LogsQL outside what the SQLite store answers ({e}): {q[:200]}") from None
        conds, args, lo, hi = _prefilter(parsed.where)
        lo = max(_us(start), lo) if lo is not None else _us(start)
        hi = min(_us(end), hi) if hi is not None else _us(end)
        if hi < lo:
            lo = hi + 1  # an empty range: no row, but a stats pipe still answers (count 0)
        if _foldable(parsed):
            got = self._folded(tenant, q, parsed, conds, args, lo, hi)
            if got is not None:
                return got[:limit]
        rows: list[dict] = []
        with self._conn(tenant, create=False) as con:
            if con is not None:  # None: nothing stored yet for this person, an empty store
                sql = " AND ".join(["t_us >= ?", "t_us <= ?", *conds])
                cur = con.execute(f"SELECT row FROM events WHERE {sql} ORDER BY t_us, id", [lo, hi, *args])  # noqa: S608
                # The event cache fills its hours with unaggregated rows, usually
                # removing only VictoriaLogs' two stream fields. These decoded
                # dictionaries belong to this call. Filter and strip them once.
                strip = (parsed.pipes[0].names if len(parsed.pipes) == 1
                         and isinstance(parsed.pipes[0], logsql.Fields) and parsed.pipes[0].remove else ())
                direct = (not parsed.pipes or bool(strip)) and not logsql.relative(parsed.where)
                if direct:
                    if limit <= 0:
                        return []
                    now = datetime.now(UTC)
                    matches = _header_filter(parsed.where, now)
                    for (data,) in cur:
                        row = json.loads(data)
                        keep = (matches(row.get("char"), row.get("feed")) if matches is not None
                                else parsed.where.match(row, now))
                        if keep:
                            for key in strip:
                                row.pop(key, None)
                            if row:
                                rows.append(row)
                                if len(rows) >= limit:
                                    break
                    return rows
                rows = [json.loads(r) for (r,) in cur]
        try:
            with logsql.lenient():
                out = parsed.run(rows)
        except logsql.Unsupported as e:
            raise Unanswerable(f"LogsQL outside what the SQLite store answers ({e}): {q[:200]}") from None
        return out[:limit]

    # A stats answer kept between reads (sam-dumont/wow-mcp#752), per person and query text:
    # its running groups (logsql.Stats.fold), the last row id they hold, and
    # the stored rows its range began and ended on. A read whose range holds
    # the same stored rows is answered from the groups; when rows arrived
    # since and the kept answer reached past the newest row then, only the
    # new rows are read and folded in. The same few whole-store reads (the
    # characters, a feed's newest row, the house's prices, an hourly count)
    # ran 2 to 14 times a build, each parsing every row: 617,000 on the
    # owner's data, 1.5 s each; an upload's rebuild read them all again.
    _FOLDS_LOCK = threading.Lock()

    def _folded(self, tenant, q, parsed, conds, args, lo, hi) -> list[dict] | None:
        st = parsed.pipes[0]
        # The bounds are taken on the column conditions alone: every row the
        # whole prefilter keeps is among them, so the same bounds mean the
        # same rows.
        cols, cargs, i = [], [], 0
        for c in conds:
            n = c.count("?")
            if "json_extract" not in c:
                cols.append(c)
                cargs += args[i:i + n]
            i += n
        where = " AND ".join(["1", *cols])
        # Per window length too: the price list reads the same stats over 90
        # and 30 days, and one kept answer per query had each replace the
        # other, both read whole at every build (sam-dumont/wow-mcp#752). A window that moves
        # with the clock keeps its key.
        lock_key = (int(tenant), q, hi - lo)
        with SQLiteEvents._FOLDS_LOCK:
            folds = self.__dict__.setdefault("_folds", {})
            locks = self.__dict__.setdefault("_fold_locks", {})
            klock = locks.setdefault(lock_key, threading.Lock())
            loaded = self.__dict__.setdefault("_folds_loaded", set())
            if int(tenant) not in loaded:
                loaded.add(int(tenant))
                for k, v in _load_folds(self.folds_path(tenant)).items():
                    folds.setdefault(k, v)
        with klock, self._conn(tenant, create=False) as con:
            if con is None:
                return None
            top = con.execute("SELECT IFNULL(MAX(id), 0) FROM events").fetchone()[0]
            unknown = _unknown(self.location, tenant)

            def bound(first: bool, upto: int):
                order = "ASC" if first else "DESC"
                r = con.execute(f"SELECT t_us FROM events WHERE t_us >= ? AND t_us <= ? AND id <= ? AND {where} "  # noqa: S608
                                f"ORDER BY t_us {order} LIMIT 1", [lo, hi, upto, *cargs]).fetchone()
                return r[0] if r else None

            def past_end() -> bool:
                # Any row at all past the range's end (one step of the time
                # index): then an upload's rows can't be told from rows the
                # kept answer left out, and the next read works it out again.
                return (con.execute("SELECT MAX(t_us) FROM events").fetchone()[0] or hi) > hi

            def read(after: int):
                sql = " AND ".join(["id > ?", "id <= ?", "t_us >= ?", "t_us <= ?", *conds])
                now = datetime.now(UTC)
                matches = _header_filter(parsed.where, now)
                if matches is not None and _header_stats(parsed):
                    # Keep the original timestamp text, including fractional seconds.
                    cur = con.execute(f"SELECT t_us, id, char, feed, source_id, json_extract(row, '$._time') "
                                      f"FROM events WHERE {sql} ORDER BY t_us, id", [after, top, lo, hi, *args])
                    for t, i_, char, feed, sid, stamp in cur:
                        if matches(char, feed):
                            yield (t, i_), {"char": char, "feed": feed, "source_id": sid, "_time": stamp}
                    return
                cur = con.execute(f"SELECT t_us, id, row FROM events WHERE {sql} ORDER BY t_us, id",  # noqa: S608
                                  [after, top, lo, hi, *args])
                for t, i_, r in cur:
                    row = json.loads(r)
                    if parsed.where.match(row, now):
                        yield (t, i_), row

            e = folds.get(lock_key)
            if e is not None and "count" in e:
                # Read back after a restart (save_folds): the process' count
                # of deletes starts again, so the rows the fold holds are
                # checked by their count instead.
                held = con.execute("SELECT COUNT(*) FROM events WHERE id <= ?", (e["top"],)).fetchone()[0]
                e = {**e, "unknown": unknown} if held == e["count"] else None
            state = None
            if e is not None and e["unknown"] == unknown and top >= e["top"] \
                    and (bound(True, e["top"]), bound(False, e["top"])) == (e["lo"], e["hi"]) \
                    and (top == e["top"] or e["open"]):
                state = e["state"]
                if top > e["top"]:
                    with lenient():
                        st.fold(state, read(e["top"]))
            else:
                with lenient():
                    state = st.fold({}, read(0))
            if state.get("mixed"):
                folds.pop(lock_key, None)
                return None
            if e is None or top != e["top"]:
                self.__dict__.setdefault("_folds_dirty", set()).add(int(tenant))
            folds[lock_key] = {"state": state, "top": top, "unknown": unknown, "lo": bound(True, top),
                               "hi": bound(False, top), "open": not past_end()}
            with lenient():
                return st.folded(state)

    def folds_path(self, tenant: int) -> Path:
        return self.folder / f"events-{int(tenant)}.folds"

    def save_folds(self) -> None:
        """The kept stats answers (_folded) written beside their events file,
        for the next process: after a restart, the account's first answer
        folded the whole store again, three reads and 5 s on the owner's
        history (sam-dumont/wow-mcp#752). Only a tenant whose folds moved since the last save;
        an entry a delete made stale stays out."""
        with SQLiteEvents._FOLDS_LOCK:
            dirty = self.__dict__.get("_folds_dirty") or set()
            self.__dict__["_folds_dirty"] = set()
            folds = dict(self.__dict__.get("_folds") or {})
        for tenant in dirty:
            unknown = _unknown(self.location, tenant)
            with self._conn(tenant, create=False) as con:
                if con is None:
                    continue
                keep = {}
                for k, e in folds.items():
                    if k[0] != tenant or e.get("unknown") != unknown or not _worth_keeping(e["state"]):
                        continue
                    n = con.execute("SELECT COUNT(*) FROM events WHERE id <= ?", (e["top"],)).fetchone()[0]
                    keep[k] = {**{f: e[f] for f in ("state", "top", "lo", "hi", "open")}, "count": n}
            _save_folds(self.folds_path(tenant), keep)

    def delete(self, tenant: int, auth_key: str = "", before: datetime | None = None) -> dict:
        """Every event of the person: their file, gone. With `before`, only
        the rows older than it."""
        with contextlib.suppress(FileNotFoundError):
            self.folds_path(tenant).unlink()  # kept answers of rows about to go
        if before is not None:
            with self._conn(tenant, create=False) as con:
                if con is None:
                    return {"deleted_rows": 0}
                cur = con.execute("DELETE FROM events WHERE t_us < ?", (_us(before),))
            changed(self.location, tenant)
            return {"deleted_rows": cur.rowcount}
        gone = []
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.path(tenant)}{suffix}")
            with contextlib.suppress(FileNotFoundError):
                p.unlink()
                gone.append(p.name)
        self._made.discard(self.path(tenant))
        changed(self.location, tenant)
        return {"deleted_files": gone}

    def health(self, timeout: float = 5) -> dict:
        t0 = time.monotonic()
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            ok = os.access(self.folder, os.W_OK)
            with self._conn(0, create=False) as con:
                if con is not None:
                    con.execute("SELECT 1 FROM events LIMIT 1").fetchall()
            out = {"ok": ok, "ms": round((time.monotonic() - t0) * 1000)}
            return out if ok else {**out, "error": "read-only folder"}
        except Exception as e:  # noqa: BLE001 - any failure is the answer
            return {"ok": False, "ms": round((time.monotonic() - t0) * 1000), "error": type(e).__name__}
