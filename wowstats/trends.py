"""Whether a rate went up or down over the levels (or sessions) a series
covers: one definition for every rate a tool serves beside its series, so a
model says "rising" only when the code does (owner's rule: code computes what
has one right answer; the answer review of 2026-11-29 found "death rate
rising" read off levels 44 and 45 with no deaths).

The test is Mann-Kendall's, two-sided, at 5%: it counts, over every pair of
points, whether the later one is higher or lower, so a single outlier level
can't make a trend and a run of zeros counts as ties. Below MIN_POINTS
points (or, for a rate of events such as deaths, MIN_EVENTS events in the
window) no test can say, and the state is "too_few", with the threshold
named."""

from __future__ import annotations

import math

WINDOW = 10  # the last complete levels the direction covers
MIN_POINTS = 5  # fewer points can't reach 5% two-sided (4 points: p >= 0.08)
MIN_EVENTS = 5  # a rate of events (deaths) over fewer events says nothing
ALPHA = 0.05
STATES = ("rising", "falling", "no_clear_direction", "too_few")


def mann_kendall(ys: list[float]) -> tuple[int, float]:
    """(S, two-sided p) of Mann-Kendall's test, with the tie correction."""
    n = len(ys)
    s = sum((ys[j] > ys[i]) - (ys[j] < ys[i]) for i in range(n) for j in range(i + 1, n))
    counts: dict[float, int] = {}
    for y in ys:
        counts[y] = counts.get(y, 0) + 1
    var = (n * (n - 1) * (2 * n + 5) - sum(t * (t - 1) * (2 * t + 5) for t in counts.values())) / 18
    if var <= 0:
        return s, 1.0
    z = (s - math.copysign(1, s)) / math.sqrt(var) if s else 0.0
    return s, math.erfc(abs(z) / math.sqrt(2))


def direction(points: list[tuple], *, what: str, unit: str, events: int | None = None, over: str = "level") -> dict:
    """The direction of a rate over `points` [(x, value), ...] in x order
    (the last WINDOW are used): {state, what, unit, over, from, to, points,
    events, test, p, threshold}. `events`: how many events the window's
    rate counts (deaths), None for a rate that isn't a count of events."""
    pts = [(x, float(v)) for x, v in points if v is not None][-WINDOW:]
    out = {"what": what, "unit": unit, "over": over, "from": pts[0][0] if pts else None,
           "to": pts[-1][0] if pts else None, "points": len(pts),
           "test": f"Mann-Kendall, two-sided, p < {ALPHA}",
           "threshold": f"at least {MIN_POINTS} {over}s" + (f" and {MIN_EVENTS} events" if events is not None else "")}
    if events is not None:
        out["events"] = events
    if len(pts) < MIN_POINTS or (events is not None and events < MIN_EVENTS):
        return {"state": "too_few", **out}
    s, p = mann_kendall([v for _, v in pts])
    state = "no_clear_direction" if p >= ALPHA else ("rising" if s > 0 else "falling")
    return {"state": state, **out, "p": round(p, 3)}


def level_directions(ask) -> dict:
    """The directions served beside the per-level series (the levels and
    deaths tools, the analysis brief's facts): XP an hour and deaths an
    online hour over the last WINDOW whole levels, from the semantic
    layer's own metrics (`xp_per_hour`, `deaths_per_online_hour`), one
    definition each. `ask(**query)` -> rows, a query_metric question.
    Kill speed (`kill_speed_s`, seconds per kill) gets one direction per
    clock it reads (kill_speed_basis: recorder, combatlog), never across
    the two: `kill_speed_s_recorder` always, `kill_speed_s_combatlog` when
    the combat log has fights in the window. Its events are the kills."""
    whole = sorted(r["level"] for r in ask(metrics=["xp_per_hour"], group_by=["level", "partial", "in_play"])
                   if r["level"] is not None and r["partial"] is not None and not r["partial"] and not r["in_play"])
    xph = {r["level"]: r["xp_per_hour"] for r in ask(metrics=["xp_per_hour"], group_by=["level"])}
    dead = {r["level"]: r for r in ask(metrics=["deaths", "deaths_per_online_hour"], group_by=["level"])}
    win = whole[-WINDOW:]
    dpts = [(lv, dead[lv]["deaths_per_online_hour"]) for lv in win
            if lv in dead and dead[lv]["deaths_per_online_hour"] is not None]
    n = sum(int(dead[lv]["deaths"] or 0) for lv, _ in dpts)
    out = {"xp_per_hour": direction([(lv, xph.get(lv)) for lv in win], what="xp_per_hour", unit="xp/hour"),
           "deaths_per_online_hour": direction(dpts, what="deaths_per_online_hour", unit="deaths/hour", events=n)}
    ks: dict[str, dict] = {}
    for r in ask(metrics=["kill_speed_s", "kill_speed_kills"], group_by=["level", "kill_speed_basis"]):
        if r["level"] in win and r["kill_speed_s"] is not None and r["kill_speed_basis"]:
            ks.setdefault(r["kill_speed_basis"], {})[r["level"]] = r
    for basis in sorted({"recorder", *ks}):
        rows = ks.get(basis, {})
        out[f"kill_speed_s_{basis}"] = {
            **direction([(lv, rows[lv]["kill_speed_s"]) for lv in win if lv in rows], what="kill_speed_s",
                        unit="seconds/kill", events=sum(int(r["kill_speed_kills"] or 0) for r in rows.values())),
            "basis": basis}
    return out


def words(d: dict) -> str:
    """One direction in a line, its basis included, for the analysis brief:
    "no_clear_direction (levels 36-45, 10 levels, p 0.525)", "too_few (3
    levels; needs at least 5 levels)". The tools serve the whole dict."""
    if d["state"] == "too_few":
        return f"too_few ({d['points']} {d['over']}s; needs {d['threshold']})"
    ev = f", {d['events']} events" if d.get("events") is not None else ""
    return f"{d['state']} ({d['over']}s {d['from']}-{d['to']}, {d['points']} {d['over']}s{ev}, p {d['p']})"
