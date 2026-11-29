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
    Applied where a rate enters (wowstats.gear.foreverdb_sources,
    wowstats.ownobs.rates), so no reader meets a thin one."""
    if pct is None or (kills is not None and kills < MIN_DROP_KILLS):
        return None
    return pct


# What a drop chance stands on (`rate_basis`), one word per kind of source,
# for every reader: the page, the MCP's rows and the planner say the same.
#   forever_kills: counted in Forever over `kills` looted kills (ForeverDB.net's players)
#   own_kills:     counted over the player's own kills (their ForeverDB records)
#   classic_table: Classic's designed loot table (CMaNGOS classic-db), may differ in Forever
#   uncounted:     a number its source gives without the kills behind it
#   too_few_kills: counted over fewer than MIN_DROP_KILLS kills, so no rate: unknown
# None (with no chance): no source has a chance for it.
RATE_BASES = ("forever_kills", "own_kills", "classic_table", "uncounted", "too_few_kills")


def drop_chance(pct, kills=None, classic_pct=None, label=None, counted="forever_kills") -> tuple:
    """(chance in percent or None, its basis) for one drop source: a rate
    counted over enough kills, else Classic's table rate when the source
    has one, else unknown with "too_few_kills" when kills were counted.
    `label` "k" marks a whole source as Classic's data (ForeverDB's label)."""
    if kills:
        got = drop_rate(pct, kills)
        if got is not None and classic_pct and pct is not None:
            # A count and a table for the same drop: the table is the rate
            # unless the count rules it out (its 95% interval misses it:
            # Forever changed the drop). The count stays beside it.
            lo, hi = interval_95(round(pct * kills / 100), kills) or (0, 100)
            return (classic_pct, "classic_table") if lo <= classic_pct <= hi else (got, counted)
        if got is not None:
            return got, counted
        return (classic_pct, "classic_table") if classic_pct else (None, "too_few_kills")
    if pct is not None:
        return pct, "classic_table" if label == "k" else "uncounted"
    if classic_pct:
        return classic_pct, "classic_table"
    return None, None


def interval_95(drops, kills) -> list[float] | None:
    """The 95% Wilson interval of a counted drop rate, in percent [low, high]:
    4 drops in 6 kills is 66.67%, anywhere from 30% to 90%. None without a
    count to stand on."""
    try:
        d, n = int(drops), int(kills)
    except (TypeError, ValueError):
        return None
    if n <= 0 or not 0 <= d <= n:
        return None
    z = 1.959964
    p = d / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return [round(max(0.0, mid - half) * 100, 1), round(min(1.0, mid + half) * 100, 1)]
