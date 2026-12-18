"""Where a level's time went: the Leveling climb's explanation of its slow
levels. Computed once per store state with the char answer (the stored page
answers), from the semantic layer's timeline measures (query_metric's own
definitions). The page draws it; it never sums, ranks or judges it.

The parts split the level's played time (its /played split) and add up to
it exactly:
- in a dungeon: dungeon_s;
- outside dungeons, in fights (combat_s), dead (dead_s), on flights, boats
  and trams (taxi_s + ride_s), AFK (afk_s);
- the rest of the Recorder's online time outside dungeons: questing, moving,
  town, drinking, which no measure splits further;
- not recorded: played time the Recorder didn't see (it was off, or a gap).
The four outside-dungeon parts barely overlap (the game drops combat on a
death, a flight and AFK), so the rest is online time less them, never below
0. When the Recorder saw more online time than /played counted, nothing is
"not recorded" and the rest takes the difference."""

from __future__ import annotations

from wow_forever_coach import coverage, insights

OUTSIDE = (("fighting_s", ("combat_s",)), ("dead_s", ("dead_s",)), ("flying_s", ("taxi_s", "ride_s")),
           ("afk_s", ("afk_s",)))
PARTS = ("dungeon_s", *(k for k, _ in OUTSIDE), "rest_s", "unrecorded_s")
NOT_RECORDED = "played time the Recorder didn't see: it was off, or the game closed between two of its records"
REST = "questing, moving, town and drinking: online time no measure splits further"
# The parts' names as the page prints them, in PARTS order.
NAMES = {"dungeon_s": "In a dungeon", "fighting_s": "Fighting", "dead_s": "Dead", "flying_s": "Flights and boats",
         "afk_s": "AFK", "rest_s": "Questing, moving, town", "unrecorded_s": "Not recorded"}


def _level(r) -> int | None:
    return int(r["level"]) if r.get("level") is not None else None


def split(played: int, online: int | None, dungeon: int, outside: dict) -> dict:
    """One level's parts (PARTS), summing to `played`. `online`: the
    Recorder's online seconds at that level (None: it saw none). What the
    Recorder missed counts as "Not recorded" only when it is a hole by the
    coverage rule (coverage.a_gap: 15 min and a tenth of the level); less is
    its rounding (a chunk's last seconds), counted with the rest."""
    out = dict.fromkeys(PARTS, 0)
    if not online:
        out["unrecorded_s"] = played
        return out
    seen = min(online, played)
    out["unrecorded_s"] = played - seen
    out["dungeon_s"] = min(dungeon, seen)
    left = seen - out["dungeon_s"]
    for k, _ in OUTSIDE:
        out[k] = min(int(outside.get(k) or 0), left)
        left -= out[k]
    out["rest_s"] = left
    if out["unrecorded_s"] and not coverage.a_gap(out["unrecorded_s"], played):
        out["rest_s"] += out["unrecorded_s"]
        out["unrecorded_s"] = 0
    return out


def _median(xs: list[int]) -> int | None:
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else round((xs[mid - 1] + xs[mid]) / 2)


def time_use(ask, levels: list[dict]) -> dict | None:
    """{"levels": {level: {played_s, ratio, verdict, tone, parts: PARTS}},
    "typical": each part's median over the finished levels the Recorder
    saw, "typical_n", "slowest": the finished level with the highest played
    over planned time (the layer's vs_route; None without one), "why":
    {rest_s, unrecorded_s}: what those two parts hold}. The verdict and its
    tone per level are insights.pace_verdict's, the Overview's own. None
    without a finished level. `levels`: the char answer's level rows."""
    done = [lv for lv in levels if not lv.get("partial") and lv.get("seconds")]
    if not done:
        return None
    lvq = [{"dimension": "level", "op": "is not null"}]
    online = {_level(r): r for r in ask(metrics=["online_s", "dungeon_s"], group_by=["level"], where=lvq)}
    metrics = sorted({m for _, ms in OUTSIDE for m in ms})
    out_dg = {_level(r): r for r in ask(metrics=metrics, group_by=["level"],
                                        where=[*lvq, {"dimension": "dungeon", "op": "is null"}])}
    ratio = {_level(r): round(r["vs_route"], 2) for r in ask(metrics=["vs_route"], group_by=["level"], where=lvq)
             if r.get("vs_route") is not None}
    rows: dict = {}
    for lv in done:
        n = lv["level"]
        o = online.get(n) or {}
        od = out_dg.get(n) or {}
        outside = {k: sum(int(od.get(m) or 0) for m in ms) for k, ms in OUTSIDE}
        parts = split(int(lv["seconds"]), int(o["online_s"]) if o.get("online_s") else None,
                      int(o.get("dungeon_s") or 0), outside)
        v = insights.pace_verdict(ratio.get(n))
        rows[n] = {"played_s": int(lv["seconds"]), "ratio": ratio.get(n), "verdict": v["verdict"],
                   "tone": v["verdict_tone"], "parts": parts}
    seen = [r["parts"] for r in rows.values() if r["parts"]["unrecorded_s"] < r["played_s"]]
    typical = {k: _median([p[k] for p in seen]) for k in PARTS} if seen else None
    rated = {n: r["ratio"] for n, r in rows.items() if r["ratio"] is not None}
    slowest = max(rated, key=lambda k: (rated[k], k)) if rated else None
    return {"levels": rows, "typical": typical, "typical_n": len(seen), "slowest": slowest,
            "names": NAMES, "why": {"rest_s": REST, "unrecorded_s": NOT_RECORDED}}
