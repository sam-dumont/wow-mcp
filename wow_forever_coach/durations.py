"""One way to write a duration, the page's (web/app.js dur): "45s", "12m",
"2h 47m", "3h". The server's answers, the plan's facts and the analysis'
rendered numbers all say it this way, so one page never shows "2h 47m"
beside "6h37" (coordinator, review of sam-dumont/wow-mcp#467, 1 Dec 2026)."""

from __future__ import annotations

import math


def dur(s: float | None, minute: bool = False) -> str | None:
    """Seconds in words: under a minute in seconds, else rounded to the
    minute (half up, as Math.round). None for no figure, never "0".
    `minute`: a plan's span, first rounded to the whole minute and never
    below zero (the plan's facts: "1m", "0s", "2h 05m")."""
    if s is None:
        return None
    if minute:
        s = round(max(0.0, float(s)) / 60.0) * 60
    sign = "-" if s < 0 else ""
    s = abs(float(s))
    if s < 59.5:
        return f"{sign}{math.floor(s + 0.5)}s"
    m = math.floor(s / 60 + 0.5)
    if m < 60:
        return f"{sign}{m}m"
    h, mm = divmod(m, 60)
    return f"{sign}{h}h {mm:02d}m" if mm else f"{sign}{h}h"
