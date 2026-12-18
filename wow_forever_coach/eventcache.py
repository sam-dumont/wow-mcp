"""One character's events, read once and kept in the process.

On 2026-11-18 one load of the full view OOM-killed the events' VictoriaLogs (1 GiB): the page
asks for its overview, gear, people, loot and plan at once, and each of
those ran 4 to 40 LogsQL queries over the character's whole history, 130 in
all, plus the plan's read of every event, which the old range splitting
read ten times over (243k rows for 23k events). Now:

- Every query scoped to one character (`char:=` or `char:in()` of one
  character's spellings) is answered from this cache by wow_forever_coach.logsql;
  only the rest (the character list, prices, the roster) still goes to
  VictoriaLogs.
- A character's events are read in pages of at most VL_PAGE rows, planned
  from an hourly count, so no request asks for more and none is repeated.
- After that, only what changed: the shipper sends a session's events
  after the fact (`_time` is when they happened, not when they arrived), so
  a time cursor would miss late ones. The cursor is the hourly count
  instead: each refresh asks VictoriaLogs for it (one small stats query)
  and re-reads only the hours whose count moved.
- One refresh at a time per character (single-flight): the page's
  parallel requests wait for the same read. A refresh is reused for
  FRESH_S seconds, unless this process wrote to the store since (an
  upload: wow_forever_coach.eventstore's write generation).
- Every VictoriaLogs request of the process goes through one gate,
  stores.VL_GATE (VL_CONCURRENCY, 2 by default).
- One order: each hour's rows are kept by time, then the record's own id
  (stores.in_write_order), so every reader gets the same rows in the same
  order from VictoriaLogs and from SQLite, on every start. Until 2026-11-29
  the store's order was kept, and VictoriaLogs has none: rows sharing a
  `_time` came out differently on each start, and so did the answers of
  the readers that walk them (guide steps passed over, a run's party).
- Indexed by feed and kind: a query that names its feed (`feed:="x"`,
  `feed:in(...)`), and its kinds, is run over those rows only, in the same
  order, with the whole filter still applied (candidates). Every query
  used to walk the character's whole history: 363 walks of 58,000 rows for
  one load of the pages (2026-11-29).
- Complete or it says so: an hour over a page is read by the minute, a
  minute over a page by the second, and a page that comes back fuller than
  its count (events landed in between) is read again finer. A second still
  over a page can't be split: rows() raises stores.IncompleteRead naming
  it, every time, until it fits. It never hands back part of a bucket
  (review 4, G: page 3 and 12 events in one minute gave 4 rows, for good).

Left out of the cache: the auction scans (wow-prices, not a character's
history) and raw combat log lines (wow-combatlog). A query that could reach
them goes to VictoriaLogs.
"""

from __future__ import annotations

import bisect
import contextlib
import contextvars
import heapq
import itertools
import sys
import threading
import time
from array import array
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial

from wow_forever_coach import calltrace

from . import answerdeps, logsql
from .eventstore import generation_of
from .stores import HISTORY_START, IncompleteRead, hour_pages, in_write_order, iso, lq, num, parse_t

EXCLUDED = ("wow-prices", "wow-combatlog")
FRESH_S = 30
MAX_CHARS = 8
HOUR = 3600
# An overfull bucket is counted again at the next finer step; a second is the
# last (VictoriaLogs' hourly, by-minute and by-second counts).
FINER = {HOUR: (60, "1m"), 60: (1, "1s")}
# The hourly count of a character: one row per hour with events (a year of
# play every hour is under 9,000).
HIST_LIMIT = 100_000
# Fields that repeat across rows: one string each in memory.
_INTERN_MAX = 40
_NO_INTERN = frozenset({"_time", "_msg", "source_id", "items", "item_names", "talents", "professions", "wanted"})
# Each snapshot's number, unique in the process: a character's entry dropped
# and read again never hands back a number an older snapshot had.
_STAMPS = itertools.count(1)


_BORROW = contextvars.ContextVar("borrow_raw_event_rows", default=False)


@contextlib.contextmanager
def borrow_raw_rows():
    """For read-only analysis consumers. The caller owns the list, the cache owns its rows."""
    token = _BORROW.set(True)
    try:
        yield
    finally:
        _BORROW.reset(token)


def _deliver(item, query, now):
    rows = item["out"]
    if rows is None:
        # A large projection owns fresh dictionaries. Recreate it from the
        # matches on demand instead of retaining a second event history.
        return query.run_matched(item["matched"], now, copy_rows=False)
    if not query.pipes and _BORROW.get():
        return list(rows)
    return [r.copy() for r in rows]


def norm_char(c: str) -> str:
    return c.strip().replace(" ", "-")


def spellings(char: str) -> list[str]:
    """Polestar writes `Name Realm`, the WTF folder `Name-Realm`: one character."""
    c = norm_char(char)
    return sorted({c, c.replace("-", " ")})


@dataclass
class _Entry:
    lock: threading.Lock = field(default_factory=threading.Lock)
    counts: dict[int, int] = field(default_factory=dict)  # hour (epoch s) -> rows held
    hours: dict[int, list] = field(default_factory=dict)
    rows: tuple = ()
    at: float = 0.0  # time.monotonic() of the last refresh
    short: dict[int, int] = field(default_factory=dict)  # second (epoch s) -> rows it holds, over a page
    index: tuple = ({}, {})  # where each feed's rows, and each (feed, kind)'s, stand in `rows` (_index)
    stamp: int = 0  # which snapshot `rows` is (_STAMPS); moves only when the hourly counts did
    newest: str | None = None  # the newest event's time in `rows` (ISO UTC, seconds): the snapshot's as_of
    gen: int = -1  # the store's write generation (wow_forever_coach.eventstore) the last refresh started at
    # (the stamp before the last refresh, its row count when that refresh only added rows after
    # them, else -1): what a kept answer (memo) needs to fold in only the new rows.
    prev: tuple = (0, -1)
    memo: dict = field(default_factory=dict)  # query -> its answer at a stamp (EventCache._kept)


# Each recurring event shape gets its own class so its ordinary dictionaries
# share a key table in CPython. Unknown shapes use plain dictionaries.
_ROW_TYPES = {("wow-recorder", k): type(f"Recorder_{k}", (), {})
              for k in ("pos", "combat", "spawn", "kill", "loot", "unit", "xp", "session", "zone", "step")}
_ROW_TYPES["wow-fight", None] = type("FightRow", (), {})
_ROW_TYPES["wow-gold", "move"] = type("GoldMoveRow", (), {})


class EventCache:
    def __init__(self, store, page: int | None = None, fresh_s: float = FRESH_S, max_chars: int = MAX_CHARS):
        from .stores import VL_PAGE

        self.store = store
        self.page = page or VL_PAGE
        self.fresh_s = fresh_s
        self.max_chars = max_chars
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._guard = threading.Lock()
        self.reads = 0  # VictoriaLogs requests made for the cache (tests, the log)

    # ------------------------------------------------------------ queries

    def answer(self, query: str) -> list[dict] | None:
        """The rows VictoriaLogs would give for `query`, from the cache; None
        when the query isn't one character's or isn't in the subset."""
        stream = self.store.stream
        if not query.startswith(stream + " "):
            return None
        try:
            q = logsql.parse(query[len(stream) + 1:])
        except logsql.Unsupported:
            return None
        names = scope_names(q.where)
        if names is None:
            return None
        char, *alias = names
        self._note(q.where, names)
        rows, index, stamp = self._whole(char)
        if not logsql.relative(q.where) and not any(
                next(iter(_places(q.where, *self._whole(a)[:2], 0)), None) is not None for a in alias):
            try:
                kept = self._kept(char, query, q, rows, index, stamp)
            except logsql.Unsupported:  # as below: outside the subset, the store answers
                return None
            if kept is not None:
                return kept
        got = candidates(q.where, rows, index)
        for a in alias:
            # The first-name rows (names.first_name_aliases) are their own
            # entry: rows(char), which the prepared tables read, stays the
            # character's own spellings. Both entries are in write order, so
            # the union is too once sorted by it.
            more = candidates(q.where, *self._whole(a)[:2])
            if more:
                got = in_write_order([*got, *more])
        try:
            return q.run(got)
        except logsql.Unsupported:  # the rows themselves are outside the subset (logsql._one_kind)
            return None

    def _kept(self, char: str, text: str, q, rows: tuple, index: tuple, stamp: int) -> list[dict] | None:
        """`q` answered from what it answered before (sam-dumont/wow-mcp#752): the same
        snapshot's answer again (several answers of a build ask the same
        query), else, after a refresh that only added rows, its matches or
        its running stats (logsql.Stats.fold) with only the new rows read.
        None to answer it from every row (a filter relative to now, a
        backfill, a stats pipe whose fields mix numbers and text)."""
        e = self._entries.get(norm_char(char))
        if e is None:
            return None
        item = e.memo.get(text)
        now = datetime.now(UTC)
        if item is None or item["stamp"] != stamp:
            stats = q.pipes[0] if len(q.pipes) == 1 and isinstance(q.pipes[0], logsql.Stats) \
                and q.pipes[0].foldable() else None
            append = item is not None and e.stamp == stamp and e.prev == (item["stamp"], item["n"])
            start = item["n"] if append else 0
            hits = ((i, r) for i, r in candidates_from(q.where, rows, index, start) if q.where.match(r, now))
            matched, state = [], {}
            if append:
                full = (q.pipes and isinstance(q.pipes[0], logsql.Limit)
                        and len(item["matched"]) >= q.pipes[0].n)
                first = None if full else next(hits, None)
                if first is None:
                    # No new match: the old sorted/projected rows or stats
                    # are already the answer. Only advance their provenance.
                    e.memo[text] = {**item, "stamp": stamp, "n": len(rows)}
                    return _deliver(item, q, now)
                hits = itertools.chain((first,), hits)
                matched = list(item["matched"])
                state = _copy_state(item["state"])
            if stats is not None:
                if (len(stats.by) == 1 and stats.by[0][0] == "_time" and stats.by[0][1]
                        and all(not f.args or list(f.args) == ["_time"] for _, f in stats.funcs)):
                    folded = _time_buckets(stats, hits, state, item["out"] if append else [])
                    if folded is None:
                        return None
                    out, state = folded
                else:
                    state = stats.fold(state, hits)
                    if state.get("mixed"):
                        e.memo.pop(text, None)
                        return None
                    out = stats.folded(state)
            else:
                # A leading limit applies before any other pipe. Later appends
                # cannot displace an earlier match; a backfill resets matched.
                if q.pipes and isinstance(q.pipes[0], logsql.Limit):
                    hits = itertools.islice(hits, min(q.pipes[0].n - len(matched), len(rows)))
                matched.extend(r for _, r in hits)
                if not q.pipes:
                    out = matched
                elif len(matched) >= 4096 and len(q.pipes) == 1 and isinstance(q.pipes[0], logsql.Fields):
                    out = None
                else:
                    out = q.run_matched(matched, now, copy_rows=False)
            item = {"stamp": stamp, "n": len(rows), "matched": matched, "state": state, "out": out}
            e.memo[text] = item
        return _deliver(item, q, now)  # the caller may change its rows: never the kept ones

    # ------------------------------------------------------------ the rows

    def rows(self, char: str) -> tuple:
        """Every cached event of the character (both spellings), refreshed
        when older than fresh_s."""
        self._note(None, (char,))
        return self._whole(char)[0]

    def _note(self, where, names) -> None:
        """The answer being worked out read these characters' rows: every
        row (where None, or no feed named), or only the feeds and kinds the
        filter holds them to (candidates): wow_forever_coach.answerdeps."""
        if not answerdeps.active():
            return
        feeds = None if where is None else _exact(where, "feed")
        kinds = None if feeds is None else _exact(where, "kind")
        loc, tenant = getattr(self.store, "vl_url", "") or "", getattr(self.store, "account_id", 0) or 0
        for n in names:
            n = norm_char(n)
            if feeds is None:
                answerdeps.note_events(loc, tenant, n)
            elif kinds is None:
                for f in feeds:
                    answerdeps.note_events(loc, tenant, n, str(f))
            else:
                for f in feeds:
                    for k in kinds:
                        answerdeps.note_events(loc, tenant, n, str(f), str(k))

    def read_mark(self, char: str) -> int:
        """mark(), counted as a read of rows(): for a reader that keeps what
        it built from rows() and uses it again while the number stands
        (wow_forever_coach.analysis.copies.of, which learns the number of the rows it
        read from `marking`). The answer's as_of is recorded and an
        incomplete read raised exactly as rows() does; the rows aren't
        handed out, so nothing walks them."""
        self._note(None, (char,))
        return self._whole(char)[2]

    def _whole(self, char: str) -> tuple[tuple, tuple, int]:
        """rows(), where each feed and kind stands in them (_index) and the
        snapshot's number, of one snapshot."""
        with answerdeps.quiet():  # the refresh's own reads are no answer's
            rows, short, stamp, newest, index = self._fresh(char)
        if short:
            raise IncompleteRead({iso(_dt(s)): n for s, n in short.items()}, self.page)
        note(char, newest)
        _mark(char, stamp)
        return rows, index, stamp

    def mark(self, char: str) -> int:
        """Which snapshot of the character's events rows() hands out now,
        refreshed like rows(): the number moves only when a refresh found
        the hourly counts changed (new, late or expired events). A build
        made from rows() keeps it to know when it's out of date
        (wow_forever_coach.analysis.drive.workspace)."""
        return self._fresh(char)[2]

    def _fresh(self, char: str) -> tuple[tuple, dict[int, int], int, str | None, tuple]:
        """The entry's rows, its seconds over a page, its stamp, its newest
        event's time and its index, as one refresh left them."""
        char = norm_char(char)
        with self._guard:
            e = self._entries.get(char)
            if e is None:
                e = self._entries[char] = _Entry()
            self._entries.move_to_end(char)
            while len(self._entries) > self.max_chars:
                self._entries.popitem(last=False)
        with calltrace.held(e.lock, "event_refresh_lock"):  # single-flight: the others wait for this read
            # Read before the refresh: a write landing during it moves the
            # generation again, and the next read asks once more.
            gen = generation_of(self.store)
            if not (e.at and time.monotonic() - e.at < self.fresh_s and e.gen == gen):
                with calltrace.stage("event_refresh"):
                    self._refresh(char, e)
                e.at, e.gen = time.monotonic(), gen
            return e.rows, dict(e.short), e.stamp, e.newest, e.index

    def _base(self, char: str) -> str:
        cf = "char:in(" + ", ".join(lq(n) for n in spellings(char)) + ")"
        return f"{self.store.stream} {cf} " + " ".join(f"-feed:{f}" for f in EXCLUDED)

    def _refresh(self, char: str, e: _Entry) -> None:
        base = self._base(char)
        hist = self._hist(base, HISTORY_START, datetime.now(UTC), "1h")
        changed = sorted(h for h in set(hist) | set(e.counts) if hist.get(h, 0) != e.counts.get(h, 0))
        if not changed:
            return
        # Only the previous last hour can overlap a chronological append.
        # Save its ordered rows before the store replaces the bucket.
        last = max(e.hours, default=None)
        tail = e.hours[last] if last is not None else []
        # _fill replaces bucket lists. Stage the dictionaries so a failed
        # multi-page read leaves the next retry on the published snapshot.
        pending = _Entry(hours=e.hours.copy(), counts=e.counts.copy(), rows=e.rows, index=e.index)
        for h in changed:
            if not hist.get(h):
                pending.counts.pop(h, None)
                pending.hours.pop(h, None)
        todo = [h for h in changed if hist.get(h)]
        pending.short = {s: n for s, n in e.short.items() if s - s % HOUR not in changed}
        for lo, hi, n in hour_pages(todo, hist, HOUR, self.page):
            self._fill(base, lo, hi, n, HOUR, pending)
        extra = None
        if last is not None and changed[0] >= last:
            current = pending.hours.get(last, [])
            if changed[0] > last or (len(current) >= len(tail) and current[:len(tail)] == tail):
                extra = tuple(itertools.chain(itertools.islice(current, len(tail), None),
                                              *(pending.hours.get(h, ()) for h in todo if h > last)))
        self._snapshot(pending, extra)
        e.prev = (e.stamp, len(e.rows) if extra is not None else -1)
        e.hours, e.counts, e.short = pending.hours, pending.counts, pending.short
        e.rows, e.index, e.newest, e.stamp = pending.rows, pending.index, pending.newest, pending.stamp

    def _fill(self, base: str, lo: int, hi: int, n: int, step: int, e: _Entry) -> None:
        """Every row of [lo, hi) seconds (buckets of `step`, `n` rows when
        counted): one read when it fits a page, else counted again at the
        next finer step and read in pages of that. A second over a page goes
        to e.short, its rows left out, so rows() can say what's missing."""
        if n <= self.page and self._read(base, lo, hi, e):
            return
        self._drop(lo, hi, e)
        if step not in FINER:
            e.short[lo] = n
            h = lo - lo % HOUR
            e.counts[h] = -1  # read again at the next refresh, whatever the count says
            return
        finer, unit = FINER[step]
        sub = self._hist(base, _dt(lo), _dt(hi) - timedelta(microseconds=1), unit)
        for lo2, hi2, n2 in hour_pages(sorted(sub), sub, finer, self.page):
            self._fill(base, lo2, hi2, n2, finer, e)
        for h in range(lo - lo % HOUR, hi, HOUR):  # the hours' counts once every part is in
            if any(s - s % HOUR == h for s in e.short):
                e.counts[h] = -1
            elif e.hours.get(h):
                e.counts[h] = len(e.hours[h])
            else:
                e.hours.pop(h, None)
                e.counts.pop(h, None)

    def _hist(self, base: str, start: datetime, end: datetime, step: str) -> dict[int, int]:
        self.reads += 1
        rows = self.store.vl_direct(f"{base} | stats by (_time:{step}) count() as n", ("_time",), {"n": "sum"},
                                    limit=HIST_LIMIT, start=start, end=end)
        return {int(parse_t(r.get("_time")).timestamp()): int(num(r.get("n"))) for r in rows if r.get("_time")}

    def _read(self, base: str, lo: int, hi: int, e: _Entry) -> bool:
        """Every row in [lo, hi) seconds, in one request of at most `page`
        rows; False, keeping nothing, when more came back than a page
        (events landed since the count: the caller reads finer)."""
        self.reads += 1
        # A new row can already be counted before VictoriaLogs v1.54 can
        # resolve its _stream. Requesting that column hides the entire row
        # until its stream metadata is visible. The cache uses only event fields.
        got = self.store.vl_range(f"{base} | rm _stream, _stream_id", _dt(lo),
                                  _dt(hi) - timedelta(microseconds=1), self.page + 1)
        if len(got) > self.page:
            return False
        fresh: dict[int, list] = {h: [] for h in range(lo - lo % HOUR, hi, HOUR)}
        for raw in got:
            shape = _ROW_TYPES.get((raw.get("feed"), raw.get("kind")))
            r = vars(shape()) if shape else {}
            for k, v in raw.items():
                r[sys.intern(k)] = (sys.intern(v) if k not in _NO_INTERN and isinstance(v, str)
                                    and len(v) <= _INTERN_MAX else v)
            t = int(parse_t(r.get("_time")).timestamp())
            fresh.setdefault(t - t % HOUR, []).append(r)
        for h, rs in fresh.items():
            if lo <= h and h + HOUR <= hi:  # whole hours read: replace them
                e.hours[h] = rs
            else:  # part of an hour (a finer-planned one): add to what the other parts brought
                keep = [r for r in e.hours.get(h, []) if not lo <= parse_t(r.get("_time")).timestamp() < hi]
                e.hours[h] = keep + rs
            # One order, whatever the store's: VictoriaLogs hands a page
            # back in no order at all, SQLite in arrival order.
            e.hours[h] = in_write_order(e.hours[h])
            e.counts[h] = len(e.hours[h])
            if not e.hours[h]:
                e.hours.pop(h)
                e.counts.pop(h)
        return True

    @staticmethod
    def _drop(lo: int, hi: int, e: _Entry) -> None:
        """Forget the rows of [lo, hi) seconds before they're read again finer."""
        for h in range(lo - lo % HOUR, hi, HOUR):
            if h not in e.hours:
                continue
            if lo <= h and h + HOUR <= hi:
                e.hours.pop(h)
            else:
                e.hours[h] = [r for r in e.hours[h] if not lo <= parse_t(r.get("_time")).timestamp() < hi]

    @staticmethod
    def _snapshot(e: _Entry, extra: tuple | None = None) -> None:
        if extra is None:
            e.rows = tuple(r for h in sorted(e.hours) for r in e.hours[h])
            e.index = _index(e.rows)
        else:
            # Readers may still hold the previous index. Only the postings
            # for a feed or kind in this upload need a new list.
            feeds, kinds = _index(extra, len(e.rows))
            old_feeds, old_kinds = e.index
            e.index = (old_feeds | {k: old_feeds[k] + v if k in old_feeds else v for k, v in feeds.items()},
                       old_kinds | {k: old_kinds[k] + v if k in old_kinds else v for k, v in kinds.items()})
            e.rows += extra
        e.stamp = next(_STAMPS)
        last = e.hours[max(e.hours)] if e.hours else ()
        e.newest = max((parse_t(r["_time"]) for r in last if r.get("_time")), default=None)
        e.newest = e.newest.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if e.newest else None

    def expire(self) -> None:
        """The next read of each character asks VictoriaLogs what changed,
        however recent the last one (wow_forever_coach.prebuilt: a build after new
        data must not reuse rows read just before they arrived)."""
        with self._guard:
            for e in self._entries.values():
                e.at = 0.0

    def stats(self) -> dict:
        with self._guard:
            return {c: len(e.rows) for c, e in self._entries.items()}


# ------------------------------------------------------------ the index
#
# Nearly every query of the pages and the tools names one feed, most of them
# one or a few kinds of the Recorder's. The rows of each stand at known
# places in the snapshot, so a query walks those and not the whole history.


def _text(v) -> str:
    return "" if v is None else str(v)  # as logsql.Term.match reads a field


def _index(rows: tuple, start: int = 0) -> tuple[dict, dict]:
    """Where the rows of each feed, and of each (feed, kind), stand in
    `rows`: ascending positions."""
    by_feed = defaultdict(partial(array, "Q"))
    by_kind = defaultdict(partial(array, "Q"))
    for i, r in enumerate(rows, start):
        f, k = _text(r.get("feed")), _text(r.get("kind"))
        by_feed[f].append(i)
        by_kind[f, k].append(i)
    return dict(by_feed), dict(by_kind)


def _exact(where, name: str) -> tuple | None:
    """The values a top-level `name:="v"` or `name:in(...)` term of the
    filter holds every row to; None when it has none."""
    for t in logsql.top_terms(where):
        if isinstance(t, logsql.Term) and t.field == name and t.op in ("eq", "in"):
            return t.values
    return None


def _time_buckets(stats, hits, state, previous):
    """Fold chronological records, keeping only the unfinished bucket between appends."""
    step = stats.by[0][1]
    funcs = [(name, fn.name) for name, fn in stats.funcs]
    out = previous[:-1]
    bucket, count, first, last, latest = state.get("tail", (None, 0, None, None, None))

    def emit():
        row = {"_time": logsql._bucket_text(bucket)}
        values = {"count": str(count), "min": first, "max": last}
        row.update((alias, values[op]) for alias, op in funcs)
        out.append(row)

    for _, row in hits:
        raw = row.get("_time")
        if raw in (None, ""):
            return None
        clock = parse_t(raw)
        start = (clock.timestamp() // step) * step
        if start != bucket:
            if count:
                emit()
            bucket, count, first, last, latest = start, 0, str(raw), str(raw), clock
        elif clock > latest:  # Equal instants keep the first spelling, as Stats.fold does.
            last, latest = str(raw), clock
        count += 1
    if count:
        emit()
    return out, {"tail": (bucket, count, first, last, latest)}


def _copy_state(state: dict) -> dict:
    """A Stats.fold state another reader may still hold: its groups copied."""
    if "g" not in state:
        return state  # the chronological tail is immutable
    return {**state, "g": {k: [g[0], g[1], *(None if x is None else list(x) for x in g[2:])]
                           for k, g in (state.get("g") or {}).items()}}


def _places(where, rows: tuple, index: tuple, start: int):
    """Candidate row indices in write order, from the append point onwards."""
    stop = len(rows)
    # A snapshot is sorted by parsed event time, including ties. Only a
    # positive, top-level time term bounds every match (not OR or NOT).
    def when(r):
        return parse_t(r.get("_time"))

    for term in logsql.top_terms(where):
        if not isinstance(term, logsql.Term) or term.op != "time":
            continue
        if term.lo is not None:
            lower = bisect.bisect_right if term.lo_open else bisect.bisect_left
            start = lower(rows, term.lo, start, stop, key=when)
        if term.hi is not None:
            upper = bisect.bisect_left if term.hi_open else bisect.bisect_right
            stop = upper(rows, term.hi, start, stop, key=when)
    feeds = _exact(where, "feed")
    if feeds is None:
        return range(start, stop)
    by_feed, by_kind = index
    kinds = _exact(where, "kind")
    if kinds is None:
        parts = [by_feed.get(f) for f in dict.fromkeys(feeds)]
    else:
        parts = [by_kind.get((f, k)) for f in dict.fromkeys(feeds) for k in dict.fromkeys(kinds)]
    streams = []
    for part in parts:
        if part:
            lo = bisect.bisect_left(part, start)
            hi = bisect.bisect_left(part, stop, lo)
            if lo < hi:
                streams.append(map(part.__getitem__, range(lo, hi)))
    return streams[0] if len(streams) == 1 else heapq.merge(*streams)


def candidates_from(where, rows: tuple, index: tuple, start: int):
    """Candidate rows with their snapshot indices; a limit can stop early."""
    return ((i, rows[i]) for i in _places(where, rows, index, start))


def candidates(where, rows: tuple, index: tuple):
    """Rows the filter can match, in snapshot order. The caller applies the full filter."""
    places = _places(where, rows, index, 0)
    if isinstance(places, range):
        return rows[places.start:places.stop]
    return [rows[i] for i in places]


# ------------------------------------------------------------ as_of
#
# Which data an answer was computed from: the newest event time of each
# character snapshot rows() handed out while it was worked out. The MCP's
# tools.call and the page's /api/char read it (`reading`), so a model and the
# player can tell whether they look at the same data. Recorded where the rows
# are handed out, not guessed afterwards: a refresh between the read and the
# answer would give a newer time than the numbers stand on.
_SEEN: contextvars.ContextVar[dict | None] = contextvars.ContextVar("eventcache_seen", default=None)


@contextlib.contextmanager
def reading():
    """{character: the newest event time of the snapshot read} for the
    reads made inside (in this context: wow_forever_coach.views' pool copies it)."""
    seen: dict[str, str] = {}
    tok = _SEEN.set(seen)
    try:
        yield seen
    finally:
        _SEEN.reset(tok)


def note(char: str, newest: str | None) -> None:
    """Record that a snapshot whose newest event is `newest` was read
    (rows(), and a reused analysis workspace: wow_forever_coach.analysis.drive)."""
    seen = _SEEN.get()
    if seen is not None and newest:
        c = norm_char(char)
        seen[c] = max(seen.get(c, ""), newest)


class Seen(dict):
    """{character: newest event read}, and `deps`: every input the value
    read (wow_forever_coach.answerdeps), replayed with it."""

    __slots__ = ("deps",)


def computed(fn):
    """(fn(), the snapshots it read): for a cache of computed answers, which
    keeps the second and hands it to `replay` on a hit, so a cached answer
    says the data it was built from, not the data of the moment. The inputs
    it read (wow_forever_coach.answerdeps) go with it, so the answer that hits the
    cache declares them too."""
    with reading() as seen, answerdeps.capturing() as deps:
        value = fn()
    replay(seen)
    out = Seen(seen)
    out.deps = dict(deps)
    return value, out


def replay(seen: dict[str, str]) -> None:
    """Record again what a cached answer read (`computed`)."""
    for c, t in seen.items():
        note(c, t)
    answerdeps.replay(getattr(seen, "deps", None))


def as_of(seen: dict[str, str], char: str | None = None) -> str | None:
    """The answer's as_of: `char`'s snapshot when it names one that was
    read, else the newest of what was read; None when no event was."""
    if char and norm_char(char) in seen:
        return seen[norm_char(char)]
    return max(seen.values(), default=None)


# Which snapshot the rows of a read were: its number (EventCache._STAMPS),
# recorded where the rows are handed out, like as_of. A reader that keeps
# what it builds from them (wow_forever_coach.analysis.copies) can then ask the cache
# for the number alone the next time (read_mark). Rows that didn't come from
# a cache (a store that answers by itself) leave no number.
_MARKS: contextvars.ContextVar[dict | None] = contextvars.ContextVar("eventcache_marks", default=None)


@contextlib.contextmanager
def marking():
    """{character: the number of the snapshot read} for the reads made
    inside; 0 for a character read from two different snapshots."""
    marks: dict[str, int] = {}
    tok = _MARKS.set(marks)
    try:
        yield marks
    finally:
        _MARKS.reset(tok)


def _mark(char: str, stamp: int) -> None:
    marks = _MARKS.get()
    if marks is not None:
        c = norm_char(char)
        marks[c] = stamp if marks.get(c, stamp) == stamp else 0


def _dt(s: int) -> datetime:
    return datetime.fromtimestamp(s, UTC)


def scope(where) -> str | None:
    """The one character a filter is limited to, when it also keeps out the
    feeds the cache doesn't hold; else None."""
    names = scope_names(where)
    return names[0] if names is not None and len(names) == 1 else None


def scope_names(where) -> tuple[str, ...] | None:
    """scope(), and the character's first-name aliases the filter also
    names (wow_forever_coach.names.first_name_aliases: "First" beside
    "First-Realm", rows a shipper up to 0.13.5 filed under the first name):
    (character, *aliases). Until 2026-11-30 such a filter, which the views
    write for every character with such rows once the character list is
    read, went past the cache to the store on every query: 8 s each on the
    owner's SQLite store, the slow real-data pages and next_moves."""
    terms = logsql.top_terms(where)
    names = None
    for t in terms:
        if isinstance(t, logsql.Term) and t.field == "char" and t.op in ("eq", "in"):
            names = {norm_char(v) for v in t.values}
            break
    if not names:
        return None
    full = [n for n in names if "-" in n]
    if len(names) > 1 and not (len(full) == 1 and all(n == full[0] or full[0].startswith(n + "-") for n in names)):
        return None
    ok = False
    negated = set()
    for t in terms:
        if isinstance(t, logsql.Term) and t.field == "feed" and t.op in ("eq", "in", "word") \
                and all(v.startswith("wow-") and v not in EXCLUDED for v in t.values):
            ok = True
        if isinstance(t, logsql.Not) and isinstance(t.x, logsql.Term) and t.x.field == "feed" \
                and t.x.op in ("eq", "word"):
            negated.add(t.x.values[0])
    if ok or set(EXCLUDED) <= negated:
        char = full[0] if full else next(iter(names))
        return (char, *sorted(names - {char}))
    return None


_SHARED: dict[tuple, EventCache] = {}
_SHARED_LOCK = threading.Lock()


def shared(store) -> EventCache:
    """One cache per set of stores in the process: the UI's Store, the
    planner's and the MCP's Views all read the same one. Per person too
    (wow_forever_coach.tenancy): each tenant's events are its own cache, so one
    person's answers never come from another's rows."""
    key = (store.vl_url, store.vl_archive_url, store.stream, store.hot_days, getattr(store, "account_id", 0))
    with _SHARED_LOCK:
        c = _SHARED.get(key)
        if c is None:
            c = _SHARED[key] = EventCache(store)
        return c
