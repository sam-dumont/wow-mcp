"""The pages' numbers from the semantic layer: one definition for the pages
and the MCP's query_metric.

The character page's time per level, XP an hour (per level, the pace, per
dungeon run), the climb's kills and quests (completed levels, and the level
in play apart: climb), the average level and the deaths (how many, by zone,
by level) are metrics of wow_forever_coach/analysis/semantic.yaml. The views
(wow_forever_coach.views.Views.char) hand this module the rows those metrics read,
and take the numbers back; the facts around them (when a split ended, a
run's dungeon name, the newest deaths) stay the rows' own.

One computation path (owner, 2026-11-22: "use the semantic model all the
time"): DuckDB and the layer are core dependencies, and a failure raises
SemanticError, logged as one JSON line (`"event": "semantic_failed"`) and
counted in health() for /healthz. The page then shows its standard failure
state (the last good answer, marked stale); nothing counts the numbers
another way. A missing data source still gets partial answers, from the
layer: its metrics are NULL where nothing was recorded.

It runs when an answer is built (the full view's background builder, the
publisher's static builds), never per page view: a page view gets the built
answer. It reads the character's one analytical copy
(wow_forever_coach.analysis.copies), the same the MCP's tools and the planner read:
one prep of every event, one source of truth. A narrow prep of its own
(the feeds these models read) built a few times faster but was a second
copy of each character in memory, and its sessions had to be patched to end
where the full prep's do (in_level_s, 2026-11-23).

The answer is kept per copy (its character and the events it was built
from): the same data asked again (the snapshot of each level, the meta, an
MCP tool calling the views) reuses it.
"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime

from wow_forever_coach import spending
from wow_forever_coach.analysis import copies, semantic
from wow_forever_coach.stores import SemanticError, iso, opt_num, parse_t

KEEP = 16
_memo: OrderedDict = OrderedDict()
_lock = threading.RLock()
# The operator's view of the layer (health(), the full view's /healthz):
# the characters whose last computation failed, with when. Names never leave
# this module: /healthz answers without a login.
_failing: dict[str, float] = {}
_last_ok: float | None = None


def _failed(char: str, e: BaseException) -> SemanticError:
    """The structured log line and the health record of a failed
    computation; the error to raise. One computation path (owner,
    2026-11-22): the caller shows its failure state, never other numbers."""
    with _lock:
        _failing[char] = time.time()
    print(json.dumps({"event": "semantic_failed", "component": "wow", "level": "error", "char": char,
                      "error": repr(e)[:500]}, ensure_ascii=False), flush=True)
    return SemanticError(f"the semantic layer failed for {char}: {e!r}")


def _ok(char: str) -> None:
    global _last_ok
    with _lock:
        _failing.pop(char, None)
        _last_ok = time.time()


def health() -> dict:
    """The layer's state for /healthz: "failing" while a character's last
    computation failed (the page serves its last good answers, marked
    stale), "ok" once one succeeded, "idle" before the first. Counts and
    times only, no names."""
    with _lock:
        failing = dict(_failing)
        last_ok = _last_ok
    if failing:
        return {"semantic": "failing", "semantic_failing_chars": len(failing),
                "semantic_failed_at": iso(datetime.fromtimestamp(max(failing.values()), UTC))}
    return {"semantic": "ok" if last_ok is not None else "idle"}


def numbers(char: str, cp) -> dict:
    """The page's numbers for `char` from its copy `cp`
    (wow_forever_coach.analysis.copies.of; None: no events). Raises SemanticError
    when the layer fails: there is no other way to count them."""
    key = ("none", char) if cp is None else (cp.key, cp.probe)
    with _lock:
        if key in _memo:
            _memo.move_to_end(key)
            return _memo[key]
    try:
        with copies.holding():
            got = _compute(asker(char, cp))
    except SemanticError:
        raise
    except Exception as e:  # noqa: BLE001 - any layer failure is the page's failure state, said once here
        raise _failed(char, e) from e
    _ok(char)
    with _lock:
        _memo[key] = got
        while len(_memo) > KEEP:
            _memo.popitem(last=False)
    return got


def asker(char: str, cp):
    """`ask(**query_metric's arguments) -> rows as dicts` on the character's
    copy `cp` (None: no events, every metric NULL): the layer's own compiler
    and runner, for the tools and the Overview's rules that read a metric
    (wow_forever_coach.mcp.tools deaths and dungeons, wow_forever_coach.insights). A failure
    raises SemanticError (logged, and in health())."""
    def ask(**q) -> list[dict]:
        try:
            got = (cp or _empty()).run({"limit": semantic.MAX_LIMIT, **q})
            if got["more"] and "limit" not in q:  # an explicit top-N is allowed to have more matches
                raise RuntimeError(f"more than {semantic.MAX_LIMIT} rows for {q.get('group_by')}")
        except SemanticError:
            raise
        except Exception as e:  # noqa: BLE001 - see numbers()
            raise _failed(char, e) from e
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    ask.char = char
    return ask


def _empty():
    """A copy of an empty prep, for a character with no events: every metric
    NULL (unknown), never 0 (copies.empty)."""
    return copies.empty()


# The leveling pace's window: the last three finished levels.
PACE_LEVELS = 3
# The time that isn't leveling, each its own (activity).
OTHER_TIME = (("profession", "profession_s"), ("town", "town_s"), ("afk", "activity_afk_s"))


def leveling_time(ask, lvls: list[int]) -> dict[int, dict]:
    """Per finished level of `lvls` the Recorder saw: its XP (xp_gained, the
    bar's gains at the level) and seconds by what they went to (time_split's
    keys, plus `played`). The XP and the time cover one window, the level
    from ding to ding: the part of the bar filled between the last reading
    and the ding out of the level (the ding reading's at_ding row) was earned
    in that level's minutes, so it counts; leaving it out read 22,457 XP/h
    instead of 23,151 on the owner's levels 46-48.
    The leveling clock pairs the Recorder's XP readings with its minutes, so
    a level is here only when the bar was read on both sides of both its
    dings (its gains hold the level's XP whole) and the played time the
    Recorder missed is measured: that time earned XP the readings after it
    hold, so it counts as leveling (the pace never faster for a gap)."""
    if not lvls:
        return {}
    window = [{"dimension": "level", "op": "in", "values": lvls}]
    reads = {r["level"]: r["ding_reads"] for r in ask(
        metrics=["ding_reads"], group_by=["level"],
        where=[{"dimension": "level", "op": "in", "values": sorted({*lvls, *(lv - 1 for lv in lvls)})}])}
    lv_rows = {r["level"]: r for r in ask(metrics=["played_s", "recorder_missed_s"], group_by=["level"], where=window)}
    act = {r["level"]: r for r in ask(metrics=["xp_gained", "leveling_s", "flight_s", "recorded_s",
                                               *(m for _, m in OTHER_TIME)], group_by=["level"], where=window)}
    out = {}
    for lv in lvls:
        a, p = act.get(lv) or {}, lv_rows.get(lv) or {}
        gap, played = p.get("recorder_missed_s"), p.get("played_s")
        if not (reads.get(lv) and reads.get(lv - 1)) or gap is None or not played or not a.get("xp_gained"):
            continue
        out[lv] = {"xp": a["xp_gained"], "played": played, "leveling": (a.get("leveling_s") or 0) + gap,
                   "flight": a.get("flight_s") or 0, **{k: a.get(m) or 0 for k, m in OTHER_TIME},
                   "unrecorded": max(0.0, played - (a.get("recorded_s") or 0) - gap)}
    return out


def leveling_rate(rows: list[dict]) -> float | None:
    """XP per hour of leveling over leveling_time's rows (a ratio of sums)."""
    secs = sum(r["leveling"] for r in rows)
    return sum(r["xp"] for r in rows) / (secs / 3600) if rows and secs else None


def pace(ask, levels: dict | None = None) -> dict | None:
    """The pace over the last three finished levels (owner, 2026-12-07: "We
    count fly"): `xp_per_hour` is XP per hour of leveling, flights in, with
    the XP over all /played beside it (`per_played_hour`) and where /played
    went (`time_split`, seconds: leveling, flight inside it, profession,
    town, afk, unrecorded). Without the Recorder on every one of those levels
    (leveling_time) the pace is the played one, `basis` "played". `levels`:
    the splits' rows when the caller has them. None with no finished level."""
    split = {"dimension": "partial", "op": "is not null"}
    if levels is None:
        levels = {r["level"]: r for r in ask(metrics=["xp_per_hour"], group_by=["level", "partial"], where=[split])}
    done = sorted(lv for lv, r in levels.items() if r["partial"] == 0)[-PACE_LEVELS:]
    if not done:
        return None
    played = (ask(metrics=["xp_per_hour"], where=[{"dimension": "level", "op": "in", "values": done}]) or [{}])[0]
    out = {"levels": done, "per_played_hour": played.get("xp_per_hour"), "basis": "played",
           "xp_per_hour": played.get("xp_per_hour")}
    rows = leveling_time(ask, done)
    rate = leveling_rate(list(rows.values())) if len(rows) == len(done) else None
    if rate:
        tot = {k: sum(r[k] for r in rows.values()) for k in ("leveling", "flight", *(k for k, _ in OTHER_TIME),
                                                              "unrecorded", "played")}
        xp = sum(r["xp"] for r in rows.values())
        # The played rate on the same XP (the bar's), so the two differ by
        # the time alone; level_s: a level's average of each, the Pace tile's.
        out.update(basis="leveling", xp_per_hour=rate, per_played_hour=xp / (tot["played"] / 3600),
                   leveling_share=round(tot["leveling"] / tot["played"], 3),
                   time_split={k: round(v) for k, v in tot.items() if k != "played"},
                   level_s={k: round(v / len(done)) for k, v in tot.items()})
    return out


def pace_level(pc: dict | None) -> dict | None:
    """A level's average over the pace's levels, as the Pace tile and
    character_summary say it: leveling_s and played_s, and the hours a level
    of professions, town, AFK and unrecorded play. None on the played basis."""
    if not pc or pc.get("basis") != "leveling":
        return None
    ls = pc["level_s"]
    return {"levels": len(pc["levels"]), "leveling_s": ls["leveling"], "played_s": ls["played"],
            **{k: round(ls[k] / 3600, 1) for k in ("profession", "town", "afk", "unrecorded")}}


def pace_xp_per_hour(ask, levels: dict | None = None) -> float | None:
    """The "Next level in" tile's pace: XP per hour of leveling over the last
    three finished levels (pace), else per played hour."""
    return (pace(ask, levels) or {}).get("xp_per_hour")


def split_hours(split: dict | None) -> dict | None:
    """A pace's time_split in hours, one decimal: what an answer shows."""
    return {k: round(v / 3600, 1) for k, v in split.items() if v is not None} if split else None


def _compute(ask) -> dict:
    def one(metric: str, levels: list[int]):
        if not levels:
            return None
        got = ask(metrics=[metric], where=[{"dimension": "level", "op": "in", "values": levels}])
        return got[0][metric] if got else None

    split = {"dimension": "partial", "op": "is not null"}
    levels = {r["level"]: r for r in ask(metrics=["played_s", "planned_s", "level_xp", "split_quests", "split_kills",
                                                  "xp_per_hour"], group_by=["level", "partial", "ding_t"],
                                         where=[split])}
    done = sorted(lv for lv, r in levels.items() if r["partial"] == 0)
    totals = (ask(metrics=["played_s"], where=[split]) or [{}])[0]
    runs = {r["run"]: r for r in ask(metrics=["run_s", "run_xp", "run_xp_per_hour"], group_by=["run"])}
    # The time on each guide step (step_active_s), the one clock the planner
    # and guide_steps read: the page's slowest steps take it (views.build_steps).
    # One guide at a time: a page holds at most semantic.MAX_LIMIT rows.
    step_s = {f"{g['guide']}#{r['step']}": r["step_active_s"]
              for g in ask(metrics=["step_active_s"], group_by=["guide"],
                           where=[{"dimension": "guide", "op": "is not null"}])
              for r in ask(metrics=["step_active_s"], group_by=["step"],
                           where=[{"dimension": "guide", "op": "=", "value": g["guide"]},
                                  {"dimension": "step", "op": "is not null"}])}
    return {"levels": levels, "totals": totals, "runs": runs, "deaths": deaths(ask), "counts": climb(ask),
            "step_s": step_s,
            "in_level_s": in_level(ask),
            "avg_level_s": one("avg_level_s", done[-5:]), "avg_levels": len(done[-5:]),
            "pace": pace(ask, levels), "gold": level_gold(ask),
            "gold_activity": recent_gold_activity(ask), "gold_ledger": gold_ledger(ask)}


def gold_ledger(ask) -> dict | None:
    """Where the money came from and went (ForeverDB_Helper's ledger, wow_forever_coach.spending's windows, the
    character_summary's play.gold): by source, all time and over the recent sessions, with the auction house
    mail behind the auction lines (what sold or was bought, its price, the cut, the net). None without the
    helper's ledger."""
    f = spending.flow(ask)

    def window(w: dict | None) -> dict | None:
        led = (w or {}).get("ledger")
        if not led:
            return None
        return {"by_source": led["by_source"], "online_s": led["online_s"], "moved_copper": led["moved_copper"],
                "unseen_copper": led["unseen_copper"], "from_t": w.get("from_t"), "to_t": w.get("to_t")}

    every = window(f.get("all_time"))
    if not every:
        return None
    mail = [{"item": r.get("item_name"), "item_id": r.get("item_id"), "outcome": r["auction_outcome"],
             "mails": round(r.get("auction_mails") or 0), "qty": round(r.get("auction_qty") or 0),
             "price_copper": round(r.get("auction_price_copper") or 0),
             "cut_copper": round(r.get("auction_cut_copper") or 0),
             "net_copper": round(r.get("auction_net_copper") or 0)}
            for r in ask(metrics=["auction_mails", "auction_qty", "auction_price_copper", "auction_cut_copper",
                                  "auction_net_copper"], group_by=["auction_outcome", "item_name", "item_id"])
            if r.get("auction_outcome")]
    mail.sort(key=lambda r: -abs(r["net_copper"]))
    return {"all_time": every, "recent": window(f.get("recent")), "recent_rule": f.get("recent_rule"),
            "auction_mail": mail}


def recent_gold_activity(ask) -> list[dict]:
    """The newest 25 events of each kind, so questing cannot displace training."""
    order = [{"name": k, "dir": "desc"} for k in ("record_t", "record_id")]
    spends = ask(metrics=["spend_copper"], group_by=["record_t", "record_id", "spend_kind", "spend_name",
                                                     "spend_ref_id", "spend_basis"], order_by=order, limit=25)
    rewards = ask(metrics=["quest_money_copper"], group_by=["record_t", "record_id", "quest_id", "quest_name"],
                  where=[{"dimension": "kind", "op": "=", "value": "turnin"},
                         {"dimension": "record_money_copper", "op": ">", "value": 0}], order_by=order, limit=25)
    events = []
    for row in sorted(spends + rewards, key=lambda r: (r["record_t"], r["record_id"]), reverse=True):
        at = iso(datetime.fromtimestamp(row["record_t"], UTC))
        if "spend_kind" in row:
            events.append({"at": at, "kind": row["spend_kind"], "name": row["spend_name"],
                           "ref_id": row["spend_ref_id"], "copper": row["spend_copper"], "basis": row["spend_basis"]})
        else:
            events.append({"at": at, "kind": "quest reward", "name": row["quest_name"], "ref_id": row["quest_id"],
                           "copper": row["quest_money_copper"], "basis": "quest turn-in"})
    return events


def level_gold(ask) -> dict:
    """The purse per level from the layer's additive measures (gold_moves:
    gold_moved_copper, gold_income_copper, gold_spent_copper; never
    gold_delta_copper, which isn't additive). A move between two purse
    readings counts in the level of its first one, so a level's figure may
    run to a later level (`to_level`, the second reading's level, which holds
    when a ding record is lost) and the levels strictly inside it have none
    of their own. {"levels": {level: {net_copper, income_copper,
    spent_copper, to_level}}, "first": the first level with a reading,
    "last": the level of the last reading}. The levels' net sums to
    gold_moved_copper over every move."""
    rows = ask(metrics=["gold_moved_copper", "gold_income_copper", "gold_spent_copper"], group_by=["level"],
               where=[{"dimension": "level", "op": "is not null"}])
    reach: dict[int, int] = {}
    for r in ask(metrics=["gold_moves"], group_by=["level", "move_end_level"],
                 where=[{"dimension": "level", "op": "is not null"}]):
        lv = int(r["level"])
        reach[lv] = max(reach.get(lv, lv), int(r["move_end_level"] if r["move_end_level"] is not None else lv))
    out = {}
    for r in rows:
        lv = int(r["level"])
        out[lv] = {"net_copper": whole(r["gold_moved_copper"]), "income_copper": whole(r["gold_income_copper"]),
                   "spent_copper": whole(r["gold_spent_copper"]),
                   "to_level": reach[lv] if reach.get(lv, lv) > lv else None}
    return {"levels": out, "first": min(out) if out else None, "last": max(reach.values()) if reach else None}


def gold_cell(level: int, g: dict) -> dict:
    """One level's purse for the level table and the levels tool: net,
    income and spent in copper (`to_level` when its move ran past this
    level), or all three None and `why` says why. Never 0 for unknown."""
    got = g["levels"].get(level)
    if got is not None:
        return {**got, "why": None}
    none = {"net_copper": None, "income_copper": None, "spent_copper": None, "to_level": None}
    if g["first"] is None:
        why = "no purse reading recorded: the Recorder reads the purse at each logout or /reload"
    elif level < g["first"]:
        why = f"before the first purse reading (level {g['first']})"
    else:
        start = max((lv for lv, r in g["levels"].items() if lv < level < (r["to_level"] or lv)), default=None)
        if start is not None:
            why = (f"counted in level {start}: the purse was read at level {start} and next at level "
                   f"{g['levels'][start]['to_level']}")
        elif level == g["last"]:
            why = "one purse reading in this level so far: the next logout or /reload gives its figure"
        else:
            why = f"no purse reading since level {g['last']}: the next logout or /reload reads it"
    return {**none, "why": why}


def in_level(ask) -> int | None:
    """The level in play's time so far (in_level_s): the page's hero line
    and the MCP's character_summary. None when it can't be measured."""
    got = ask(metrics=["in_level_s"], where=[{"dimension": "in_play", "op": "=", "value": 1}])
    v = got[0]["in_level_s"] if got else None
    return None if v is None else int(v)


def climb(ask) -> dict:
    """The climb's kills and quests in their two populations, one
    definition for the page's hero line and the MCP's character_summary
    (climb_kills, climb_quests by in_play): the completed levels (Polestar's
    split counts, the Recorder's records for a level without one), the
    current level so far (None when no row says what it is), and both
    together. A count nobody kept is None, never 0."""
    def n(v):
        return None if v is None else int(v)

    by = {r["in_play"]: r for r in ask(metrics=["climb_kills", "climb_quests"], group_by=["in_play"])}
    lv = ask(metrics=["climb_kills"], group_by=["level", "in_play"])
    done = sorted(int(r["level"]) for r in lv if r["in_play"] == 0)
    cur = next((int(r["level"]) for r in lv if r["in_play"] == 1), None)
    both = (ask(metrics=["climb_kills", "climb_quests"]) or [{}])[0]
    c, p = by.get(0), by.get(1)
    return {"completed_levels": {"from_level": done[0], "to_level": done[-1], "kills": n(c["climb_kills"]),
                                 "quests": n(c["climb_quests"])} if c and done else None,
            "current_level": {"level": cur, "kills": n(p["climb_kills"]), "quests": n(p["climb_quests"])}
            if p and cur is not None else None,
            "including_current_level": {"kills": n(both.get("climb_kills")), "quests": n(both.get("climb_quests"))}}


def deaths(ask, since: str | None = None, until: str | None = None) -> dict:
    """The deaths metric: in all, by zone and by level (the layer places a
    death at the level it happened, a record without a level of its own
    included). since/until: query_metric's, local time. The total is None
    when no Recorder record falls in the window: nobody counted, never 0."""
    when = {k: v for k, v in (("since", since), ("until", until)) if v}
    death = [{"dimension": "kind", "op": "=", "value": "death"}]
    total = (ask(metrics=["deaths"], **when) or [{}])[0].get("deaths")
    return {"total": None if total is None else int(total),
            "by_zone": {r["zone"]: r["deaths"] for r in ask(metrics=["deaths"], group_by=["zone"], where=death,
                                                            **when)},
            "by_level": {r["level"]: r["deaths"] for r in ask(metrics=["deaths"], group_by=["level"], where=death,
                                                              **when)}}


def at_utc(t) -> str | None:
    """Unix seconds as the store writes a time (UTC, milliseconds): a split's `at`."""
    if t is None:
        return None
    return datetime.fromtimestamp(float(t), tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def whole(v) -> int | None:
    """A layer number as the page shows it: whole, rounded like wow_forever_coach.rates."""
    return None if v is None else round(v)


def apply_rows(levels: list[dict], dungeons: list[dict], n: dict) -> None:
    """The layer's numbers into the level splits and the dungeon runs (in
    place). A level the layer times without a split (the game's /played at
    its two starts: a split lost to a crash) joins the list, in level order;
    one whose split was partial is whole with it."""
    have = {lv["level"] for lv in levels}
    for lvl, r in n["levels"].items():
        if lvl not in have and r["played_s"] is not None:
            levels.append({"level": lvl, "seconds": None, "xp": None, "quests": None, "kills": None,
                           "partial": False, "at": at_utc(r.get("ding_t")), "xp_per_hour": None})
    levels.sort(key=lambda lv: lv["level"])
    for lv in levels:
        r = n["levels"].get(lv["level"])
        if r is not None:
            lv.update(seconds=int(r["played_s"] or 0), route_s=whole(r.get("planned_s")), xp=int(r["level_xp"] or 0),
                      quests=opt_num(r["split_quests"]), kills=opt_num(r["split_kills"]),
                      xp_per_hour=whole(r["xp_per_hour"]), partial=bool(r["partial"]))
        if "gold" in n:
            lv["gold"] = gold_cell(lv["level"], n["gold"])
    for d in dungeons:
        r = n["runs"].get(parse_t(d["t"]).timestamp())
        if r is not None:
            d.update(seconds=int(r["run_s"] or 0), xp=int(r["run_xp"] or 0), xp_per_hour=whole(r["run_xp_per_hour"]))


def header(n: dict) -> dict:
    """The hero line's numbers (views.build_header takes them as they are)."""
    t = n["totals"]
    return {"splits_played_s": None if t.get("played_s") is None else int(t["played_s"]),
            "avg_level_s": None if n["avg_level_s"] is None else int(n["avg_level_s"]),
            "avg_levels": n["avg_levels"], "xp_per_hour": whole((n.get("pace") or {}).get("xp_per_hour")),
            # The Pace tile: a level's leveling time and played time over the
            # pace's levels, and what the rest went to (hours a level).
            "pace_level": pace_level(n.get("pace")),
            "in_level_s": n["in_level_s"],
            # The kills and quests with their population named (climb): never one bare total.
            "counts": n["counts"]}


def apply_deaths(de: dict, n: dict, rows: list[dict]) -> None:
    """The layer's death counts into views.build_deaths' answer (in place);
    `rows` are the death records newest first, for the order of the zones."""
    de["total"] = n["deaths"]["total"]
    # As the page lists them: most deaths first, then the zone of the newest death.
    newest: dict[str, int] = {}
    for i, r in enumerate(rows):
        newest.setdefault(r.get("zone") or "Unknown", i)
    by_zone = {(z or "Unknown"): int(c) for z, c in n["deaths"]["by_zone"].items()}
    de["by_zone"] = [{"zone": z, "n": c} for z, c in sorted(
        by_zone.items(), key=lambda x: (-x[1], newest.get(x[0], len(newest))))]
    de["by_level"] = {str(lv): int(c) for lv, c in n["deaths"]["by_level"].items() if lv is not None}
