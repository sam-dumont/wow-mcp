"""Every auction house item's price history (feed wow-prices, Auctionator's
scans): one compact store per person's App, made after a build when a new
scan arrived (wowstats.prebuilt check; the stores refreshing together read
each house's shared day rows once and finish them once, HouseDays and HousePart), served one item at a time on request
(the full page's /api/price-history, the MCP prices tool's `history`).

A scan is about 30k items, one scan day each; the history since the first
scan is too many rows to read per request or to prebuild as page answers.
The store reads the scans one scan day at a time (a day is one house read's
size, ahshared.scans), then only the days since the last one it read (the
newest day again, read whole). Per item and house it keeps one array of
(day, lowest, highest, most listed, newest event time, source and which
fields the row had): 48 bytes a point.

It is also what the whole house's price reads are served from once it has
read (ahshared.prepare: the price list, the MCP's `prices`, the plan's and
the analysis' prices): the rows ahshared.price_rows would read, made from
the arrays (rows), and each character's house (houses), read here per new
scan or upload instead of on the request. What its reads read goes with
them (deps): an upload after it makes the answers built from it stale.
"""

from __future__ import annotations

import contextlib
import functools
import re
import threading
import time
from array import array
from datetime import UTC, date, datetime, timedelta

from wowstats import ahshared, answerdeps, eventstore, forever
from wowstats.eventcache import norm_char
from wowstats.logsql import fmt_time

KEY = re.compile(r"(?:g:)?\d+(?::[\w-]+)*")
NONE = -1  # an absent highest price or count in the arrays
P = 6  # a point's numbers: day ordinal, lo, hi, available, t (microseconds), code (_entry)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The prices card shows 60 rows of a search (web/app.js renderPrices): a search fills them.
SEARCH_MAX = 60
# The shared rows are read-only once read: their latest scan's values are put in before they are shared
# (finish does it again, a no-op on them), so no store changes rows another is reading.
LAST_OUTS = ahshared.last_scan_agg(ahshared.PRICE_AGG)[1]


def catalog_name(key: str, item_id: int | None = None) -> str | None:
    """The item's name from forever-db's catalog (wowstats.forever.item_name), for a scan row that carries
    none (Auctionator saves ids; the name comes with the item's first sight in the bags)."""
    if item_id is None:
        m = re.match(r"(?:g:)?(\d+)", str(key or ""))
        item_id = int(m.group(1)) if m else None
    return forever.item_name(item_id) if item_id is not None else None


def _ord(day: str) -> int:
    return date.fromisoformat(day).toordinal()


@functools.lru_cache(maxsize=1 << 16)
def _us(t) -> int:
    """A row's newest event time in microseconds (a scan's items share a handful of times: kept)."""
    if not t:
        return NONE
    from wowstats.stores import parse_t

    d = parse_t(t)
    return NONE if d.year == 1 else (d - EPOCH) // timedelta(microseconds=1)


def _num(v) -> int:
    if type(v) is str and 0 < len(v) < 16 and v.isascii() and v.isdigit():
        return int(v)  # what int(round(float(v))) gives a whole number below 2**53, without the float
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return NONE


class Store:
    """The history of every item the scans carry, by house."""

    def __init__(self):
        self._lock = threading.Lock()
        self.mark: str | None = None  # ahshared.latest_scan at the last read
        self.last_day: str | None = None
        # item_key -> house -> array('q') of P numbers a point (day ordinal, lo, hi, ...), sorted by day.
        self.points: dict[str, dict[str, array]] = {}
        self.names: dict[str, tuple[str | None, int | None]] = {}
        self.read_s: float | None = None
        self.phases: dict = {}  # the last refresh's seconds by phase (refresh), for its log line
        # Each character's house (ahshared.character_house, by norm_char), read per new scan or upload.
        self.homes: dict[str, tuple | None] = {}
        self.deps: dict = {}  # what the reads behind the store read (answerdeps), replayed by its readers
        self._gen: int | None = None  # the person's events' write generation at the last houses read
        self._first = threading.Condition()
        self._readers: list[int] = []  # the threads of the refreshes waiting for their turn or reading (reading)

    @contextlib.contextmanager
    def reading(self):
        """Around a refresh, its wait for its turn (warmup.TURNS) included: a reader of a store that hasn't
        read yet waits for it (wait_first) instead of reading the whole house itself beside it."""
        me = threading.get_ident()
        with self._first:
            self._readers.append(me)
        try:
            yield
        finally:
            with self._first:
                self._readers.remove(me)
                self._first.notify_all()

    def wait_first(self) -> bool:
        """True once the store has read; before that, waits for the refresh under way or waiting for its
        turn (calltrace stage wait:price_history) and says whether it read. A request that read the house
        beside the store's first read doubled both: 0.16.40's first `dungeons` after a start took 81.8 s,
        59 s of it in no stage; locally 49.5 s against 9.9 s once the store had read."""
        if self.mark is not None:
            return True
        from wowstats import calltrace

        with self._first:
            if self._readers and threading.get_ident() not in self._readers:  # never the refresh itself
                with calltrace.stage("wait:price_history"):
                    self._first.wait_for(lambda: not self._readers or self.mark is not None)
        return self.mark is not None

    def refresh(self, own, loc: str) -> bool:
        """Read the scan days the store doesn't have yet; False when no new scan arrived. Each person's
        App keeps a store and all of them refresh after the same check: a house's shared day rows are
        read once for every store that wants them at the same time (HOUSE_DAYS)."""
        with answerdeps.capturing() as deps:
            gen = eventstore.generation_of(own)
            mark = ahshared.latest_scan(own, loc)
            if mark == self.mark:
                if gen != self._gen:  # an upload without a scan: the characters' houses may have moved
                    self._houses(own, loc, gen, deps)
                return False
            new = self._read(own, loc, mark)
            self._houses(own, loc, gen, deps)
        return new

    def _houses(self, own, loc: str, gen: int, deps: dict) -> None:
        """Each character's house, as ahshared.character_house reads it, and what the reads read."""
        names = {r.get("char") for r in own.vl_direct(
            f'{own.stream} feed:in("wow-character", "{ahshared.FEED}") char:* | stats by (char) count() as n',
            ("char",), {"n": "sum"}, limit=10000) if r.get("char")}
        homes = {norm_char(c): ahshared.character_house(own, c, live=True) for c in sorted(names)}
        if loc:
            ahshared.homes(own)  # the houses' read in price_rows: its inputs too
        with self._lock:
            self.homes, self._gen, self.deps = homes, gen, dict(deps)

    def _read(self, own, loc: str, mark: str) -> bool:
        t0 = time.monotonic()
        took = dict.fromkeys(("list", "own", "houses", "rows", "merge"), 0.0)
        smark = ahshared.shared_mark(loc)
        days = sorted({r.get("scan_day") for r in own.vl_direct(
            f'{own.stream} feed:="{ahshared.FEED}" | stats by (scan_day) count() as n', ("scan_day",),
            {"n": "sum"}, limit=100000) if r.get("scan_day")})
        shared_days: set = set()
        if loc:
            shared_days = ahshared.single_flight(("price-history-days", loc, smark), lambda: {
                r.get("scan_day") for r in ahshared.store(loc).vl_direct(
                    f'feed:="{ahshared.FEED}" | stats by (scan_day) count() as n', ("scan_day",), {"n": "sum"},
                    limit=100000) if r.get("scan_day")})
            days = sorted(set(days) | shared_days)
        houses = ahshared.houses(ahshared.homes(own)) if loc else []
        todo = [d for d in days if self.last_day is None or d >= self.last_day]
        took["list"] = time.monotonic() - t0
        needs = {(loc, h, d, smark) for d in todo if d in shared_days for h in houses}
        me = object()
        HOUSE_DAYS.join(me, needs)
        shared = 0
        try:
            for day in todo:
                # A scan day's events are inside the UTC days around it (a local day, or ForeverDB's UTC
                # day): read there, not over the whole history once per day (74 to 100 s a refresh).
                at = datetime.fromisoformat(day).replace(tzinfo=UTC)
                a, z = at - timedelta(days=1), at + timedelta(days=2) - timedelta(microseconds=1)
                where = f"scan_day:={ahshared.lq(day)}"
                t = time.monotonic()
                rows = ahshared.own_rows(own, ahshared.PRICE_AGG, ahshared.PRICE_OPS, a, z, where=where)
                took["own"] += time.monotonic() - t
                t = time.monotonic()
                parts: dict[tuple, HousePart] = {}
                built = [0.0]
                # A side house's rows lose the neutral house's values (ahshared.unmixed): the neutral one first.
                for h in sorted(houses, key=lambda h: h[1] != ahshared.NEUTRAL) if day in shared_days else ():
                    parts[h], mine = HOUSE_DAYS.get(me, (loc, h, day, smark), lambda h=h: HousePart.read(
                        loc, h, a, z, where, parts.get((h[0], ahshared.NEUTRAL)), built))
                    shared += not mine
                took["houses"] += time.monotonic() - t - built[0]
                t = time.monotonic()
                entries = _combine(ahshared.at_last_scan(rows, LAST_OUTS), [parts[h] for h in houses if h in parts])
                took["rows"] += time.monotonic() - t + built[0]
                t = time.monotonic()
                self._merge(day, entries)
                took["merge"] += time.monotonic() - t
        finally:
            HOUSE_DAYS.leave(me)
        with self._lock:
            self.mark = mark
            if days:
                self.last_day = days[-1]
            self.read_s = round(time.monotonic() - t0, 2)
            self.phases = {"days": len(todo), "house_days": len(needs), "shared": shared,
                           **{k: round(v, 2) for k, v in took.items()}}
        return True

    def _merge(self, day: str, entries) -> None:
        """One scan day's points (_entry, in ahshared.finish's order for each item) into the arrays."""
        d = _ord(day)
        points, names = self.points, self.names
        with self._lock:
            for key, house, pt, name, item_id in entries:
                if name or key not in names:
                    names[key] = (name or (names.get(key) or (None, None))[0] or catalog_name(key, item_id), item_id)
                by = points.get(key)
                if by is None:
                    by = points[key] = {}
                a = by.get(house)
                if a is None:
                    by[house] = array("q", (d, *pt))
                    continue
                last = a[-P]
                if last < d:
                    a.extend((d, *pt))
                elif last == d:  # the same day again, read whole: its row as the read gives it now
                    a[-P + 1:] = array("q", pt)
                else:
                    at = _find(a, d)
                    if at is not None:
                        a[at + 1:at + P] = array("q", pt)
                    else:  # an older day read late: keep the days in order
                        a.extend((d, *pt))
                        flat = sorted(tuple(a[i:i + P]) for i in range(0, len(a), P))
                        a[:] = array("q", [v for p in flat for v in p])

    def size(self) -> dict:
        with self._lock:
            arrays = [a for by in self.points.values() for a in by.values()]
            return {"items": len(self.names), "series": len(arrays), "points": sum(len(a) for a in arrays) // P,
                    "bytes": sum(a.itemsize * len(a) for a in arrays), "read_s": self.read_s,
                    "last_day": self.last_day, "phases": dict(self.phases)}

    def search(self, text: str, limit: int = SEARCH_MAX) -> list[dict]:
        """Items whose name holds `text` (case ignored), exact names first, or the item of an id."""
        q = (text or "").strip().lower()
        if not q:
            return []
        with self._lock:
            hits = [(k, n, i) for k, (n, i) in self.names.items()
                    if (n and q in n.lower()) or k == q or (i is not None and str(i) == q)]
            hits.sort(key=lambda h: ((h[1] or "").lower() != q, (h[1] or "").lower(), h[0]))
            hits = [(k, n, i, self._lows(k)) for k, n, i in hits[:limit]]
        return [{"item_key": k, "item": n, "item_id": i, **lows} for k, n, i, lows in hits]

    def _lows(self, key: str) -> dict:
        """One item's lowest price a day over its houses, as the price list's rows give it (views.build_prices):
        the newest day's price, its change from the day before, the range and the days. Under the lock."""
        per: dict[int, int] = {}
        for a in (self.points.get(key) or {}).values():
            for i in range(0, len(a), P):
                per[a[i]] = min(per.get(a[i], a[i + 1]), a[i + 1])
        if not per:
            return {}
        days = sorted(per)
        lows = [per[d] for d in days]
        return {"price": lows[-1], "day": date.fromordinal(days[-1]).isoformat(),
                "change": lows[-1] - lows[-2] if len(lows) > 1 else None, "min": min(lows), "max": max(lows),
                "scans": len(days), "series": [{"day": date.fromordinal(d).isoformat(), "lo": per[d]} for d in days]}

    def rows(self, start: datetime | None, items=()) -> list:
        """The rows ahshared.price_rows(own, loc, start, items) reads, from the arrays (ahshared.Rows): one
        per item, house and scan day whose newest event is at or after `start`; `items`: only those item
        ids'. Made per call (55,000 items, 385,000 rows: 0.25 s), kept by the caller (a build's scope)."""
        since = NONE if start is None else (start - EPOCH) // timedelta(microseconds=1)
        out = ahshared.Rows()
        days: dict[int, str] = {}
        times: dict[int, str] = {}
        shapes: dict[tuple, dict] = {}
        with self._lock:
            keys = self.points if not items else [k for k in dict.fromkeys(str(i) for i in items)
                                                  if k in self.points]
            for k in keys:
                name, item_id = self.names.get(k) or (None, None)
                ident = str(item_id) if item_id is not None else None
                for house, a in self.points[k].items():
                    ruleset, _, faction = house.partition("/")
                    for i in range(0, len(a), P):
                        t = a[i + 4]
                        if t < since:
                            continue
                        day = days.get(a[i]) or days.setdefault(a[i], date.fromordinal(a[i]).isoformat())
                        f, v = ["item_key", "scan_day", "ruleset", "faction", "lo"], [k, day, ruleset, faction,
                                                                                     str(a[i + 1])]
                        if a[i + 2] != NONE:
                            f.append("hi")
                            v.append(str(a[i + 2]))
                        if a[i + 3] != NONE:
                            f.append("av")
                            v.append(str(a[i + 3]))
                        code = a[i + 5]
                        if code & 2 and name:
                            f.append("name")
                            v.append(name)
                        if code & 1 and ident:
                            f.append("item_id")
                            v.append(ident)
                        if t != NONE:
                            f.append("t")
                            v.append(times.get(t) or times.setdefault(
                                t, fmt_time(EPOCH + timedelta(microseconds=t))))
                        f.append("source")
                        v.append(ahshared.SOURCES[code >> 2])
                        shape = tuple(f)
                        at = shapes.get(shape) or shapes.setdefault(shape, ahshared.shape(shape))
                        out.append(ahshared.Row(at, tuple(v)))
        return out

    def house_of(self, char: str):
        """(found, the character's house as ahshared.character_house gives it)."""
        k = norm_char(char)
        with self._lock:
            return (k in self.homes), self.homes.get(k)

    def history(self, key: str) -> dict | None:
        """One item's every scan day by house: [{day, lo, hi, available}], oldest first. None: not scanned."""
        key = str(key or "").strip()
        if not KEY.fullmatch(key):
            raise ValueError("not an item key")
        with self._lock:
            houses = {h: array("q", a) for h, a in (self.points.get(key) or {}).items()}
            name, item_id = self.names.get(key) or (None, None)
        if not houses:
            return None
        out = []
        for house, a in sorted(houses.items()):
            ruleset, _, faction = house.partition("/")
            series = [{"day": date.fromordinal(a[i]).isoformat(), "lo": a[i + 1],
                       "hi": a[i + 2] if a[i + 2] != NONE else None,
                       "available": a[i + 3] if a[i + 3] != NONE else None} for i in range(0, len(a), P)]
            out.append({"ruleset": ruleset or None, "faction": faction or None, "series": series})
        return {"item_key": key, "item": name, "item_id": item_id, "houses": out,
                "source": "your Auctionator scans: each scan day's lowest and highest minimum buyout, and the "
                          "most listed that day"}


def phases_text(size: dict) -> str:
    """The refresh log line's phases (Store.size): where its time went."""
    p = size.get("phases") or {}
    if not p:
        return ""
    return (f" ({p['days']} days: list {p['list']} s, own read {p['own']} s, house read {p['houses']} s "
            f"({p['shared']} of {p['house_days']} house-days from another store's read), rows {p['rows']} s, "
            f"merge {p['merge']} s)")


class HouseDays:
    """A house's shared day rows (ahshared.house_rows) for the stores refreshing at once: every App of
    the process refreshes after the same check (prebuilt.Prebuilt.price_history), and each read the
    whole house history again, three at once from one start on 18 Dec (66 to 97 s each). A store joins
    with the (loc, house, day, shared mark) keys it will read; the first to ask a key reads it
    (ahshared.single_flight: one asking meanwhile waits for it), and the rows wait here for the other
    joined stores that still need them, so a store a few days behind takes them too. Rows nobody
    joined still needs are dropped at once: nothing is kept past the refreshes that overlap.
    What is shared is the house's HousePart: its rows finished too, which each store did again on the
    same rows (rows 26-30 s and merge 17-22 s a refresh, v0.16.32, 19 Dec)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._needs: dict[object, set] = {}
        self._rows: dict[tuple, list] = {}

    def join(self, who, keys: set) -> None:
        with self._lock:
            self._needs[who] = set(keys)

    def leave(self, who) -> None:
        with self._lock:
            self._needs.pop(who, None)
            wanted = set().union(*self._needs.values()) if self._needs else set()
            for k in [k for k in self._rows if k not in wanted]:
                del self._rows[k]

    def _wanted(self, key: tuple) -> bool:
        return any(key in n for n in self._needs.values())

    def get(self, who, key: tuple, read) -> tuple[list, bool]:
        """`key`'s HousePart (what read() gives), and whether this store read it itself."""
        with self._lock:
            self._needs.get(who, set()).discard(key)
            if key in self._rows:
                rows = self._rows[key]
                if not self._wanted(key):
                    del self._rows[key]
                return rows, False
        mine = []
        rows = ahshared.single_flight(("price-history", *key), lambda: mine.append(1) or read())
        with self._lock:
            if self._wanted(key):
                self._rows[key] = rows
        return rows, bool(mine)


HOUSE_DAYS = HouseDays()


def _entry(r) -> tuple | None:
    """A finished row (a group's winner, before ahshared.latest_out) as the store keeps it: (item key, house,
    the point's numbers after its day, name, item id); None: not kept (no key or no lowest price)."""
    key, lo = r.get("item_key"), _num(r.get("lo"))
    if not key or lo == NONE:
        return None
    item_id = _num(r.get("item_id"))
    src = ahshared.source_of(r)
    code = (ahshared.SOURCES.index(src) if src in ahshared.SOURCES else 0) << 2 | bool(r.get("name")) << 1 \
        | bool(r.get("item_id"))
    return (str(key), f'{r.get("ruleset") or ""}/{r.get("faction") or ""}',
            (lo, _num(r.get("hi")), _num(r.get("av")), _us(r.get("t")), code), r.get("name") or None,
            item_id if item_id != NONE else None)


def _groups(rows, neutral) -> dict[tuple, tuple]:
    """ahshared.finish's groups of `rows` (already at their latest scan) with the Blackwater values of
    `neutral(key)`: group key -> (rank, winner, _entry)."""
    return {k: (rank, r, _entry(r)) for k, (rank, r) in ahshared.latest_groups(
        ahshared.unmix(rows, neutral), ahshared.BY).items()}


class HousePart:
    """One house's day rows (ahshared.house_rows at their latest scan) and their finished groups, the same
    for every store that reads the house that day: made once and shared (HouseDays), with the points the
    store keeps already worked out. Read-only once made. A side house's rows are finished with its
    ruleset's neutral house's Blackwater values (ahshared.unmixed): `ctx`, that house's part."""

    __slots__ = ("rows", "neutral", "groups")

    def __init__(self, rows: list, ctx: HousePart | None):
        self.rows = rows
        self.neutral = ahshared.neutral_values(rows)
        self.groups = _groups(rows, (ctx or self).neutral.get)

    @classmethod
    def read(cls, loc: str, h: tuple, a: datetime, z: datetime, where: str, ctx, built: list) -> HousePart:
        rows = ahshared.at_last_scan(ahshared.house_rows(loc, h, ahshared.PRICE_AGG, ahshared.PRICE_OPS, a, z,
                                                         where=where), LAST_OUTS)
        t = time.monotonic()
        part = cls(rows, ctx)
        built[0] += time.monotonic() - t
        return part


def _combine(own: list, parts: list) -> list:
    """The day's _entry points of ahshared.finish(own + each part's rows): the same rows, the same order for
    each item (own groups first, then the houses in order), without finishing the shared houses again.
    Every row a group, a Blackwater value or a winner can touch has the same item and day (and ruleset),
    so the houses' groups stand unless an own row shares their group or adds a Blackwater value."""
    mine = ahshared.neutral_values(own)
    houses = [p.neutral for p in parts if p.neutral]

    def neutral(k):
        got = [n[k] for n in (*houses, mine) if k in n]
        if len(got) < 2:
            return got[0] if got else None
        return set().union(*(g[0] for g in got)), set().union(*(g[1] for g in got))

    redo: dict[int, dict] = {}  # a part's groups finished again with the own Blackwater values
    if mine:
        for i, p in enumerate(parts):
            rows = [r for r in p.rows if (r.get("ruleset"), r.get("item_key"), r.get("scan_day")) in mine]
            if rows:
                again = _groups(rows, neutral)
                redo[i] = {k: again.get(k) for k in {tuple(r.get(f, "") for f in ahshared.BY) for r in rows}}
    out, taken = [], set()
    for k, (rank, r) in ahshared.latest_groups(ahshared.unmix(own, neutral) if (houses or mine) else own,
                                               ahshared.BY).items():
        e = None
        for i, p in enumerate(parts):
            again = redo.get(i, {})
            hit = again[k] if k in again else p.groups.get(k)
            if hit is not None and hit[0] > rank:  # the first of the best: an own row on a tie
                e = hit[2]
                break
        else:
            e = _entry(r)
        taken.add(k)
        if e is not None:
            out.append(e)
    for i, p in enumerate(parts):
        again = redo.get(i, {})
        for k, (_rank, _r, e) in p.groups.items():
            if k in taken:
                continue
            if k in again:
                e = again[k][2] if again[k] is not None else None
            if e is not None:
                out.append(e)
    return out


def _find(a: array, d: int) -> int | None:
    """The index of day `d`'s point in `a` (the newest days are the likely ones: searched from the end)."""
    for i in range(len(a) - P, -1, -P):
        if a[i] == d:
            return i
        if a[i] < d:
            return None
    return None
