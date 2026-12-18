"""Per-hour rates, one rounding for every answer: the MCP's tools, the
planner and the pages say the same XP/hour for the same data (int() cut
9826.9 to 9826 in one tool while the planner said 9827)."""

from __future__ import annotations


def per_hour(amount, seconds) -> int | None:
    """`amount` per hour over `seconds`, rounded to a whole number; None
    without time to divide by."""
    try:
        a, s = float(amount), float(seconds)
    except (TypeError, ValueError):
        return None
    return round(a / s * 3600) if s > 0 else None


# A drop rate counted over fewer kills than this is no rate (owner,
# 2026-11-28): one kill that dropped the item reads as 100%. ForeverDB.net's
# item sources and the player's own ForeverDB records both carry the kills a
# rate was counted over; a source without that count (older data) keeps its rate.
MIN_DROP_KILLS = 5


def drop_rate(pct, kills) -> float | None:
    """A drop's chance in percent as every reader sees it: `pct`, or None
    (unknown) when it was counted over fewer than MIN_DROP_KILLS kills.
    Applied where a rate enters (wow_forever_coach.gear.refdata.foreverdb_sources,
    wow_forever_coach.ownobs.rates), so no reader meets a thin one."""
    if pct is None or (kills is not None and kills < MIN_DROP_KILLS):
        return None
    return pct
