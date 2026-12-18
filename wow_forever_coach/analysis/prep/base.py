"""What every part of the prep reads: the player's time zone (TZ), the
session gap, the fields every row has, and the small parsers (_int,
_flt, _local, _iso, the JSON readers).

TZ is reached as base.TZ (imported as B) outside this module: a test sets it here.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from wow_forever_coach import timebounds as tb
from wow_forever_coach.stores import (
    SESSION_GAP_S,
)


def _zone() -> tuple[str, ZoneInfo]:
    """The player's local time for hours, weekdays and the nightly recheck
    (wow_forever_coach.timebounds.zone: WOW_TIMEZONE, Europe/Brussels when unset)."""
    return tb.zone()


TZ_NAME, TZ = _zone()
# The Recorder opens a chunk with a `session` record every 300 s while the
# game runs (Polestar_Recorder CHUNK_SECONDS): a silence longer than this is
# time logged out.
OFFLINE_S = SESSION_GAP_S  # one session rule with the pages (wow_forever_coach.stores)
# A dungeon trip's guide steps chain while each comes within this of the next
# (or of the instance): an older pickup step belongs to an earlier attempt.
TRIP_GAP_S = 7200
# Fields every row has, or that only the transport adds: not part of `extra`.
COMMON = {"_msg", "_time", "_stream", "_stream_id", "component", "layer", "site", "feed", "kind", "char",
          "source_id", "migrated_from", "rev", "demo"}
# Never in the database: other players' names (the records' `player`).
DROP = {"player", "seen_by_player"}


def _int(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if math.isfinite(f) else None


def _flt(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _on(v):
    if v is None:
        return None
    s = str(v).lower()
    return 1 if s in ("true", "1") else 0 if s in ("false", "0") else None


def _local(t: float) -> datetime:
    return tb.local(t, TZ)


def _iso(t: float, tz=UTC) -> str:
    return datetime.fromtimestamp(t, tz).isoformat(timespec="seconds")


def norm(c: str) -> str:
    return (c or "").strip().replace(" ", "-")


def _json_list(v) -> list:
    """A list field as an event carries it: a list, or the JSON string the
    store makes of a nested value."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _median(v: list[float]) -> float | None:
    v = sorted(v)
    n = len(v)
    return None if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


def _json_dict(v) -> dict:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


def _dicts(v) -> list[dict]:
    return [e for e in _json_list(v) if isinstance(e, dict)]


def _ratio(over, under, digits: int) -> float | None:
    """`over` / `under` at `digits` decimals; None when either is missing or
    `under` is 0. A fight's ratios and rates are worked out from its own
    counts, never read as a float a store carried: each store writes a
    float its own way (0.9518 came back from VictoriaLogs as
    0.9518000000000001), and nothing the game shows has more digits."""
    if over is None or not under:
        return None
    return round(over / under, digits)
