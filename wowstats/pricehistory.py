"""Every auction house item's price history (feed wow-prices, Auctionator's
scans): one compact store per process, made after a build when a new scan
arrived (wowstats.prebuilt check), served one item at a time on request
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

    def refresh(self, own, loc: str) -> bool:
        """Read the scan days the store doesn't have yet; False when no new scan arrived."""
        mark = ahshared.latest_scan(own, loc)
        if mark == self.mark:
            return False
        t0 = time.monotonic()
        days = sorted({r.get("scan_day") for r in own.vl_direct(
            f'{own.stream} feed:="{ahshared.FEED}" | stats by (scan_day) count() as n', ("scan_day",),
            {"n": "sum"}, limit=100000) if r.get("scan_day")})
        if loc:
            days = sorted(set(days) | {r.get("scan_day") for r in ahshared.store(loc).vl_direct(
                f'feed:="{ahshared.FEED}" | stats by (scan_day) count() as n', ("scan_day",), {"n": "sum"},
                limit=100000) if r.get("scan_day")})
        todo = [d for d in days if self.last_day is None or d >= self.last_day]
        for day in todo:
            # A scan day's events are inside the UTC days around it (a local day, or ForeverDB's UTC
            # day): read there, not over the whole history once per day (74 to 100 s a refresh).
            at = datetime.fromisoformat(day).replace(tzinfo=UTC)
            rows = ahshared.scans(own, loc, ahshared.PRICE_AGG, ahshared.PRICE_OPS, start=at - timedelta(days=1),
                                  end=at + timedelta(days=2) - timedelta(microseconds=1),
                                  where=f"scan_day:={ahshared.lq(day)}")
            self._merge(day, rows)
        with self._lock:
            self.mark = mark
            if days:
                self.last_day = days[-1]
            self.read_s = round(time.monotonic() - t0, 2)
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
                    "last_day": self.last_day}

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


def _find(a: array, d: int) -> int | None:
    """The index of day `d`'s point in `a` (the newest days are the likely ones: searched from the end)."""
    for i in range(len(a) - 4, -1, -4):
        if a[i] == d:
            return i
        if a[i] < d:
            return None
    return None
