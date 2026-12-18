"""Every auction house item's price history (feed wow-prices, Auctionator's
scans): one compact store per person's App, made after a build when a new
scan arrived (wowstats.prebuilt check; the stores refreshing together read
each house's shared day rows once, HouseDays), served one item at a time on request
(the full page's /api/price-history, the MCP prices tool's `history`).

A scan is about 30k items, one scan day each; the history since the first
scan is too many rows to read per request or to prebuild as page answers.
The store reads the scans one scan day at a time (a day is one house read's
size, ahshared.scans), then only the days since the last one it read (the
newest day again: its numbers widen while it lasts). Per item and house it
keeps one array of (day, lowest, highest, most listed): 32 bytes a point.
"""

from __future__ import annotations

import re
import threading
import time
from array import array
from datetime import UTC, date, datetime, timedelta

from wowstats import ahshared, forever

KEY = re.compile(r"(?:g:)?\d+(?::[\w-]+)*")
NONE = -1  # an absent highest price or count in the arrays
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


def _num(v) -> int:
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
        # item_key -> house -> array('q') of day ordinal, lo, hi, available, ... sorted by day.
        self.points: dict[str, dict[str, array]] = {}
        self.names: dict[str, tuple[str | None, int | None]] = {}
        self.read_s: float | None = None
        self.phases: dict = {}  # the last refresh's seconds by phase (refresh), for its log line

    def refresh(self, own, loc: str) -> bool:
        """Read the scan days the store doesn't have yet; False when no new scan arrived. Each person's
        App keeps a store and all of them refresh after the same check: a house's shared day rows are
        read once for every store that wants them at the same time (HOUSE_DAYS)."""
        mark = ahshared.latest_scan(own, loc)
        if mark == self.mark:
            return False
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
                for h in houses if day in shared_days else ():
                    got, mine = HOUSE_DAYS.get(me, (loc, h, day, smark), lambda h=h: ahshared.at_last_scan(
                        ahshared.house_rows(loc, h, ahshared.PRICE_AGG, ahshared.PRICE_OPS, a, z, where=where),
                        LAST_OUTS))
                    rows += got
                    shared += not mine
                took["houses"] += time.monotonic() - t
                t = time.monotonic()
                rows = ahshared.finish(rows, ahshared.PRICE_AGG, ahshared.PRICE_OPS)
                took["rows"] += time.monotonic() - t
                t = time.monotonic()
                self._merge(day, rows)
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

    def _merge(self, day: str, rows) -> None:
        d = _ord(day)
        with self._lock:
            for r in rows:
                key, lo = r.get("item_key"), _num(r.get("lo"))
                if not key or lo == NONE:
                    continue
                key = str(key)
                house = f'{r.get("ruleset") or ""}/{r.get("faction") or ""}'
                if r.get("name") or key not in self.names:
                    item_id = _num(r.get("item_id"))
                    item_id = item_id if item_id != NONE else None
                    self.names[key] = (r.get("name") or (self.names.get(key) or (None, None))[0]
                                       or catalog_name(key, item_id), item_id)
                a = self.points.setdefault(key, {}).setdefault(house, array("q"))
                pt = (d, lo, _num(r.get("hi")), _num(r.get("av")))
                at = _find(a, d)
                if at is None:
                    a.extend(pt)
                    if len(a) > 4 and a[-8] > d:  # an older day read late: keep the days in order
                        flat = sorted(tuple(a[i:i + 4]) for i in range(0, len(a), 4))
                        a[:] = array("q", [v for p in flat for v in p])
                else:  # the same day again: within a day the numbers only widen (the shipper's rev)
                    a[at + 1] = min(a[at + 1], lo)
                    a[at + 2], a[at + 3] = max(a[at + 2], pt[2]), max(a[at + 3], pt[3])

    def size(self) -> dict:
        with self._lock:
            arrays = [a for by in self.points.values() for a in by.values()]
            return {"items": len(self.names), "series": len(arrays), "points": sum(len(a) for a in arrays) // 4,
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
            for i in range(0, len(a), 4):
                per[a[i]] = min(per.get(a[i], a[i + 1]), a[i + 1])
        if not per:
            return {}
        days = sorted(per)
        lows = [per[d] for d in days]
        return {"price": lows[-1], "day": date.fromordinal(days[-1]).isoformat(),
                "change": lows[-1] - lows[-2] if len(lows) > 1 else None, "min": min(lows), "max": max(lows),
                "scans": len(days), "series": [{"day": date.fromordinal(d).isoformat(), "lo": per[d]} for d in days]}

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
                       "available": a[i + 3] if a[i + 3] != NONE else None} for i in range(0, len(a), 4)]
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
    joined still needs are dropped at once: nothing is kept past the refreshes that overlap."""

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
        """`key`'s rows, and whether this store read them itself."""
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


def _find(a: array, d: int) -> int | None:
    """The index of day `d`'s point in `a` (the newest days are the likely ones: searched from the end)."""
    for i in range(len(a) - 4, -1, -4):
        if a[i] == d:
            return i
        if a[i] < d:
            return None
    return None
