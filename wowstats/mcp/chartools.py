"""The character's own record: data_status, character_summary, levels,
sessions, zones, guide_steps, deaths, dungeons, players and the route
reference.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import wowstats.mcp.common as C
import wowstats.mcp.reads as R
from wowstats import (
    dataversions,
    insights,
    journal,
    names,
    pvpguide,
)
from wowstats.analysis import pages, playstyle, prep
from wowstats.analysis.semantic import Metrics
from wowstats.coverage import attach
from wowstats.durations import dur
from wowstats.mcp.common import (
    GROUPED,
    Ctx,
    ToolError,
    cf,
    dedupe,
    limit_arg,
    offset_arg,
    one_row,
    page_info,
    rec,
    truthy,
)
from wowstats.mcp.reads import (
    SPLIT,
    analysis_status,
    at_utc,
    copy_of,
    current_talents,
    layer_ask,
    level_rows,
    one_metric,
    other_characters,
    public_levels,
    recorder_gaps,
    session_spans,
    sheet_or_record,
    who,
    who_read,
    zone_now,
)
from wowstats.money import price_text
from wowstats.stores import opt_num

from .. import forever, route, storemodels
from ..stores import (
    SESSION_GAP_S,
    SNAPSHOT_SORT,
    jlist,
    newest,
    pick_sheet,
    sheet_rows,
    whole_secs,
)
from ..stores import public_error as stores_public_error
from ..timebounds import in_span
from .store import SourceError, iso, lq, parse_t


def t_data_status(ctx: Ctx, args: dict) -> dict:
    return dataversions.status()


SUMMARY_ROW = ("char", "level", "xp_pct", "zone", "last_seen", "gold", "time_in_level", "played_tracked",
               "xp_per_hour_last_3_levels", "eta_next_level", "deaths")


def _every_character(ctx: Ctx) -> dict:
    """chars: all: one row a character, newest seen first, from each one's
    own summary, so "how are my alts doing" is one call (#714). The play
    profile, talents and PvP stay in the one-character answer."""
    seen = names.fold_chars(ctx.store.logs("char:* | stats by (char) max(_time) as last_seen"))
    order = sorted({c["char"]: c.get("last_seen") or "" for c in seen if c.get("char")}.items(),
                   key=lambda kv: kv[1], reverse=True)
    rows = []
    now = datetime.now(UTC)
    for c, seen_at in order:
        one = t_character_summary(ctx, {"char": c}, brief=True)
        row = {k: one.get(k) for k in SUMMARY_ROW}
        # Its age from the newest record of any feed (the list's), the summary's own when that has none.
        rows.append({**row, **seen_age(seen_at or row.get("last_seen"), now)})
    return {"characters": rows, "total": len(rows),
            "note": None if rows else "no character seen yet",
            **({"stale_note": STALE_NOTE} if any(r.get("stale") for r in rows) else {})}


# A row older than a week has missed at least one weekly reset (Tuesday in the US, Wednesday in Europe): its
# lockouts, writs and the balance changes since are newer than what it says.
STALE_DAYS = 7
STALE_NOTE = (f"stale: the character wasn't seen for {STALE_DAYS} days or more (seen_days_ago), so its row is as "
              "of last_seen: say how old it is before advising on it, and that logging in with it once updates it.")


def seen_age(last_seen, now: datetime) -> dict:
    """{seen_days_ago, stale} of a row from its last_seen; {} when it has none."""
    if not last_seen:
        return {}
    days = (now - parse_t(last_seen)).days
    return {"seen_days_ago": days, "stale": days >= STALE_DAYS}


def t_character_summary(ctx: Ctx, args: dict, brief: bool = False) -> dict:
    if args.get("chars") is not None:
        if args["chars"] != "all":
            raise ToolError("chars takes 'all'; for one character use char")
        return _every_character(ctx)
    char = R.resolve_char(ctx, args)
    st = ctx.store
    snap = sheet_rows(one_row(st), cf(char))
    last = st.logs(f"{rec(char)} kind:in(xp, level, zone) | fields _time, kind, level, xp, xp_max, money_copper, "
                   f"zone | sort by (_time desc) | limit 1", limit=1)
    # The pace and the counts are the layer's metrics (the page's own:
    # wowstats.analysis.pages): played_s, xp_per_hour and avg_level_s over
    # the splits, the climb's kills and quests in their populations
    # (pages.climb), deaths over the Recorder's records.
    m = R.metrics(ctx, char)
    levels = level_rows(m)
    rec_n = (m.ask(metrics=["session_count", "deaths"]) or [{}])[0] if m else {}
    s, r = pick_sheet(snap), (last or [{}])[0]
    top = sheet_or_record(s, r)
    level = opt_num(top.get("level"), 2) or opt_num(s.get("level"), 2) or opt_num(r.get("level"), 2)
    xp, xp_max = opt_num(top.get("xp"), 2), opt_num(top.get("xp_max"), 2)
    if top is r and r.get("kind") == "level":
        xp = 0
    done = [lv for lv in levels if not lv["partial"]]
    estimated = []
    if level is None and levels:
        # Polestar's splits alone: the level after the last one finished,
        # or the one in progress, with its XP so far.
        level = max(lv["level"] + (0 if lv["partial"] else 1) for lv in levels)
        xp = next((lv["xp"] for lv in levels if lv["level"] == level and lv["partial"]), None)
        estimated.append("level")
    # A window that holds a level with no split has no average: unknown,
    # not the average of the rest (owner, 2026-11-23).
    def window(n: int) -> list[int] | None:
        w = done[-n:]
        return None if any(lv["seconds"] is None for lv in w) else [lv["level"] for lv in w]

    # The pace: XP per hour of leveling, flights in (pages.pace, the tile's),
    # with what the rest of /played went to on those levels beside it.
    pc = (pages.pace(m.ask) or {}) if m and window(3) else {}
    xph = None if pc.get("xp_per_hour") is None else round(pc["xp_per_hour"])
    current = next((lv for lv in levels if lv["level"] == level and lv["partial"]), None)
    eta = int((xp_max - xp) / xph * 3600) if xph and xp_max and xp is not None and xp_max > xp else None
    # Any Recorder record (a login span): its death count holds, 0
    # included; without one it is unknown, never 0.
    recorded = bool(rec_n.get("session_count") or last)
    n_deaths = int(rec_n.get("deaths") or 0)
    money = opt_num(s.get("money_copper"), 2) if s.get("money_copper") not in (None, "") else opt_num(
        r.get("money_copper"), 2)
    splits = (m.ask(metrics=["played_s"], where=[SPLIT]) or [{}])[0].get("played_s") if levels else None
    # The level in play's time so far: the layer's in_level_s on the page's
    # own prep (pages.in_level), so the page and this answer say one number;
    # played is the splits plus it, as the page's hero line counts it.
    in_level = None if current else pages.in_level(layer_ask(ctx, char))
    tracked = (splits or 0) + (in_level or 0) if levels else None
    avg5 = one_metric(m, "avg_level_s", window(5)) if done and window(5) else None
    if brief:
        return {"char": char, "level": level, "xp_pct": round(100 * xp / xp_max, 1) if xp is not None and xp_max
                else None, "zone": zone_now(s, r), "last_seen": max(s.get("_time") or "", r.get("_time") or "")
                or None, "gold": price_text(money, "exact"),
                "time_in_level": dur(current["seconds"] if current else in_level),
                "played_tracked": dur(tracked), "xp_per_hour_last_3_levels": xph, "eta_next_level": dur(eta),
                "deaths": n_deaths if recorded else None}
    return {
        "char": char, "level": level, "xp": xp, "xp_max": xp_max,
        "xp_pct": round(100 * xp / xp_max, 1) if xp is not None and xp_max else None,
        "zone": zone_now(s, r), "last_seen": max(s.get("_time") or "", r.get("_time") or "") or None,
        "gold": price_text(money, "exact"), "money_copper": money,
        "time_in_level": dur(current["seconds"] if current else in_level),
        "played_tracked": dur(tracked),
        "avg_last_5_levels": dur(avg5),
        "xp_per_hour_last_3_levels": xph, "eta_next_level": dur(eta),
        # The page's Pace and Next level tiles, one pace: XP per hour of
        # leveling (flights in), per_played_hour on the same XP over all of
        # /played; a_level: a level's leveling and played time over those
        # levels and the hours a level that weren't leveling.
        "pace": {"of": "leveling" if pc.get("basis") == "leveling" else "played",
                 "per_played_hour": pages.whole(pc.get("per_played_hour")),
                 **({"a_level": {"leveling": dur(pl["leveling_s"]), "played": dur(pl["played_s"]),
                                 **{k: pl[k] for k in ("profession", "town", "afk", "unrecorded") if pl[k]}},
                     "levels": pl["levels"]} if (pl := pages.pace_level(pc)) else {})} if xph else None,
        # The kills and quests in named populations (pages.climb, the page's
        # own): completed_levels (Polestar's splits; the Recorder's records
        # for a level without one), current_level so far, and
        # including_current_level. The page's "completed levels" total is
        # counts.completed_levels.
        "counts": pages.climb(m.ask) if m else None,
        # Without any Recorder record the deaths are unknown, never 0.
        "deaths": n_deaths if recorded else None,
        # How the player plays, in one read (wowstats.analysis.playstyle): what
        # each answer rebuilt in tens of calls (analyst A/B, 2026-11-29).
        "play": playstyle.profile(m, recorded, args.get("kill_speed") == "full") if m else None,
        # Where the play analysis stands and how to refresh it, on every
        # answer (auto.Service.freshness): the page's line, the same object.
        "analysis_status": analysis_status(ctx, char),
        **summary_talents(ctx, char),
        # PvP open to the character on any ruleset (wowstats.pvpguide): battlegrounds, Honor, rank, gear;
        # world PvP by its ruleset.
        "pvp": pvpguide.guidance(char, level),
        "other_characters": other_characters(ctx, char),
        # From Polestar's level splits rather than the Recorder or the sheet.
        **({"from_level_splits": estimated} if estimated else {}),
        # What the server's static data was built from (wowstats.dataversions):
        # how fresh the item sources, quests and routes behind every answer are.
        **dataversions.status(),
    }


def summary_talents(ctx: Ctx, char: str) -> dict:
    """The talents now (current_talents: Battle.net's last read, else the
    newest whole build an addon read): the tree with the most points, the
    split in the game's tab order, who read it (`source`), when (`as_of`),
    its standing (`status`: outpaced when other sources stored talent
    changes after that read) and, for an addon's build, the talent spells
    the Recorder saw learned after it (`learned_since`); or why there are
    none, with the talent spells the other sources show known."""
    cls = who(ctx, char).get("class")
    if not cls:
        sheet = ctx.store.logs(f'feed:="wow-gear" {cf(char)} | fields _time, at_basis, source_id, class '
                               f"| {SNAPSHOT_SORT} | limit 1", limit=1)
        cls = newest(sheet).get("class")
    # The dashboard title can contain the profile's class, spec and talent
    # split. With sharing off, only the class from the player's addons is safe.
    from wowstats.views import card_title

    title = None
    if ctx.title:
        title = card_title(cls, None) if ctx.bnet is False else ctx.title(char)
    tal, why = current_talents(ctx, char, cls)
    if not tal:
        return {"title": title, "talents": None, "talents_why": why}
    return {"title": title, "talents": {"spec": tal.get("spec"), "points": tal.get("points"), "as_of": tal.get("at"),
                        "source": tal.get("source"), "status": tal.get("status"),
                        **({"learned_since": tal["learned_since"]} if tal.get("learned_since") else {})},
            "talents_why": None}


def t_levels(ctx: Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args)
    levels = level_rows(R.metrics(ctx, char))
    lo, hi = opt_num(args.get("from_level"), 2), opt_num(args.get("to_level"), 2)
    sel = [lv for lv in levels if (lo is None or lv["level"] >= lo) and (hi is None or lv["level"] <= hi)]
    done = [lv for lv in sel if not lv["partial"]]
    out = {"char": char, "levels": public_levels(sel)}
    if sel:
        # The purse per level: the page's own numbers (pages.numbers, one
        # computation per copy), each with why when it has none.
        from wowstats.analysis import pages

        gold = pages.numbers(char, copy_of(ctx, char))["gold"]
        for row in out["levels"]:
            row["gold"] = pages.gold_cell(row["level"], gold)
        # The level in play without a split (no row above): its purse so far.
        play = [r["level"] for r in R.metrics(ctx, char).ask(metrics=["played_s"], group_by=["level", "in_play"])
                if r["in_play"] and r["level"] is not None]
        if play and play[0] not in {r["level"] for r in out["levels"]} and (hi is None or play[0] <= hi) and (
                lo is None or play[0] >= lo):
            out["gold_in_level"] = {"level": play[0], **pages.gold_cell(play[0], gold)}
        out["gold_note"] = GOLD_NOTE
    if route.reference().available and sel:
        # Each level beside Polestar's planned time for it: the layer's
        # planned_s (`route`, `route_s`) and vs_route, whole splits only.
        for row, lv in zip(out["levels"], sel, strict=True):
            if lv["_planned_s"]:
                row["route"], row["route_s"] = dur(lv["_planned_s"]), lv["_planned_s"]
            if lv["_vs_route"] is not None:
                row["vs_route"] = f"{lv['_vs_route']:.1f}x"
        out["route_note"] = route.NOTE
    if sel:
        # Each level's leveling pace (flights in) and the time that wasn't
        # leveling, apart (pages.pace's clock): professions, town, AFK and
        # the /played the Recorder didn't see.
        act = pages.leveling_time(R.metrics(ctx, char).ask, [lv["level"] for lv in sel if not lv["partial"]])
        for row, lv in zip(out["levels"], sel, strict=True):
            a = act.get(lv["level"])
            if not a:
                continue
            row["xp_per_leveling_hour"] = round(pages.leveling_rate([a]))
            row["leveling"] = dur(a["leveling"])
            other = {k: round(a[k] / 3600, 1) for k in ("profession", "town", "afk", "unrecorded")}
            if any(other.values()):
                row["other_h"] = {k: v for k, v in other.items() if v}
        if any("xp_per_leveling_hour" in r for r in out["levels"]):
            out["pace_note"] = PACE_NOTE
    timed = [lv for lv in done if lv["seconds"] is not None]
    if done:
        out["finished"] = len(done)
    if timed:
        # Over the levels with a split: one without has no time to rank.
        secs = sorted(lv["seconds"] for lv in timed)
        out["median"] = dur(secs[len(secs) // 2])
        out["fastest"] = min(timed, key=lambda lv: lv["seconds"])["level"]
        out["slowest"] = max(timed, key=lambda lv: lv["seconds"])["level"]
    # Raw time favours the long high levels; against the route it is the
    # level that cost the most over its plan (#718).
    if routed := [lv for lv in done if lv["_vs_route"] is not None]:
        worst = max(routed, key=lambda lv: lv["_vs_route"])
        out["slowest_vs_route"] = {"level": worst["level"], "vs_route": f"{worst['_vs_route']:.1f}x"}
    out.update(_over_pace(levels, sel, out["levels"]))
    if len(timed) < len(done):
        out["no_split"] = [lv["level"] for lv in done if lv["seconds"] is None]
    if not sel:
        out["note"] = "no level splits in that range (Polestar's XP splits feed wow-level)"
    return out


def _over_pace(levels: list[dict], sel: list[dict], rows: list[dict]) -> dict:
    """Each finished level against what the route expects of this player (#718): Polestar's planned time times
    the player's own pace on the route (played over planned, a ratio of sums over every whole level with a plan,
    vs_route's rule), and the selected levels ranked by the time over that. Raw time favours the long high
    levels and a bare ratio the short low ones; the gap in time is where the hours went."""
    whole = [lv for lv in levels if not lv["partial"] and lv["seconds"] and lv["_planned_s"]]
    planned = sum(lv["_planned_s"] for lv in whole)
    if len(whole) < 2 or not planned:
        return {}  # one level is its own pace: nothing to stand out from
    factor = sum(lv["seconds"] for lv in whole) / planned
    mine = {lv["level"] for lv in whole}
    ranked = []
    for row, lv in zip(rows, sel, strict=True):
        if lv["level"] not in mine or lv["partial"]:
            continue
        expected = round(lv["_planned_s"] * factor)
        over = lv["seconds"] - expected
        row["expected"], row["over_expected_s"] = dur(expected), over
        ranked.append({"level": lv["level"], "over": ("+" if over >= 0 else "-") + dur(abs(over)),
                       "over_s": over, "dur": lv["dur"], "expected": dur(expected)})
    if not ranked:
        return {}
    ranked.sort(key=lambda r: -r["over_s"])
    return {"your_pace": {"vs_route": f"{factor:.2f}x", "levels": len(whole)},
            "over_your_pace": [r for r in ranked if r["over_s"] > 0][:3], "pace_rank_note": OVER_PACE_NOTE}


OVER_PACE_NOTE = ("your_pace: your played time over Polestar's planned time across every finished level with a "
                  "plan. expected: a level's planned time at that pace; over_expected_s: the time above it (negative: "
                  "faster). over_your_pace: the levels that cost the most time over expected, biggest first: the "
                  "slow levels to look into, whatever their length.")


PACE_NOTE = ("dur and xp_per_hour are over all /played; leveling and xp_per_leveling_hour over leveling time only "
             "(fights, quests, moving, dungeons, flights): the pace the page and the plans use. other_h: the "
             "level's hours that weren't leveling (professions, town, AFK, /played the Recorder didn't see).")


GOLD_NOTE = ("gold: the purse per level in copper, from the Recorder's purse readings (logout or /reload): net, "
             "income (net plus the training the records price) and spent. A move between two readings counts in the "
             "level of its first one; to_level says how far it ran, and the levels it ran through say why they have "
             "none. Repairs, vendor and auction buys have no price: they sit inside the net.")


EARLY_NOTE = ("Entries with `estimated` are logouts without the Recorder: the time played estimated from the "
              "level splits; zones, quests and deaths need the Recorder. Say so once.")


def _early_sessions(st, char: str, start, end, until: float | None) -> list[dict]:
    snaps = dedupe(st.logs(f'feed:="wow-character" {cf(char)} -kind:=played | fields _time, money_copper, '
                           f"level, xp, source_id", start, end))
    if until is not None and not any(parse_t(r.get("_time")).timestamp() < until for r in snaps):
        return []
    levels = st.logs(f'feed:="wow-level" {cf(char)} | fields _time, level, seconds, xp, partial')
    runs = dedupe(st.logs(f'feed:="wow-dungeon" {cf(char)} | fields _time, name, level, seconds, xp, source_id',
                          start, end))
    return [{"logout": r["end"], "played_about": dur(r["played_s"]), "level_start": r["level_start"],
             "level_end": r["level_end"], "dings": r["dings"],
             "gold_change": price_text(r["gold_delta_copper"], "exact"),
             "dungeons": r["dungeons"], "estimated": True}
            for r in journal.by_logout(snaps, levels, runs, until=until)]


def _session_totals(m: Metrics | None, spans: list[dict]) -> dict:
    """Every session of the range at once, not only the page: "how many
    hours did I play this month" in one call (#711). Whole sessions: one
    that overlaps an edge of the range counts whole."""
    if not spans:
        return {"sessions": 0, "dur": dur(0), "seconds": 0, "xp_gained": 0, "deaths": 0}
    ids = {s_["session_id"] for s_ in spans}
    rows = m.every("session_id", metrics=["xp_gained", "deaths"], group_by=["session_id"], where=[
        {"dimension": "session_id", "op": ">=", "value": min(ids)},
        {"dimension": "session_id", "op": "<=", "value": max(ids)}]) if m else []
    rows = [r for r in rows if r["session_id"] in ids]
    secs = int(sum(s_["end_t"] - s_["start_t"] for s_ in spans))
    return {"sessions": len(spans), "dur": dur(secs), "seconds": secs,
            "xp_gained": int(sum(r["xp_gained"] or 0 for r in rows)),
            "deaths": int(sum(r["deaths"] or 0 for r in rows))}


def t_sessions(ctx: Ctx, args: dict) -> dict:
    """The journal: play sessions (330 s without a Recorder record ends one),
    newest first, each with what happened in it."""
    char = R.resolve_char(ctx, args)
    start, end = C.time_range(args, 14)
    limit = limit_arg(args, 10, 50)
    offset = offset_arg(args)
    st = ctx.store
    m = R.metrics(ctx, char)
    # The sessions that overlap the range, from the layer (per_session).
    rng = ([{"dimension": "end_t", "op": ">=", "value": start.timestamp()}] if start else []) + (
        [{"dimension": "start_t", "op": "<=", "value": end.timestamp()}] if end else [])
    every = session_spans(m)
    in_range = session_spans(m, rng)
    # Newest first: a page is `limit` sessions after the `offset` newest.
    sessions = in_range[max(0, len(in_range) - offset - limit):max(0, len(in_range) - offset)]
    # Before the Recorder's first record (or without it): the logout
    # sheets, the time played from the level splits (journal.by_logout).
    rec_first = every[0]["start_t"] if every else None
    early = _early_sessions(st, char, start, end, rec_first)
    if not sessions:
        if early and not in_range:
            return {"char": char, "estimated": True, "sessions": early[offset:offset + limit], "note": EARLY_NOTE,
                    "unlock": "Switch on Polestar's Recorder (/psrec on, then /reload)."}
        return {"char": char, "sessions": [], "totals": _session_totals(m, in_range),
                **page_info(offset, 0, len(in_range)), "note": "no events in that range" if not in_range else
                "offset is past the last session in that range"}
    a0, b1 = sessions[0]["start_t"], sessions[-1]["end_t"]
    lo, hi = datetime.fromtimestamp(a0, tz=UTC), datetime.fromtimestamp(b1, tz=UTC)
    ids = [s_["session_id"] for s_ in sessions]
    mine = [{"dimension": "session_id", "op": "in", "values": ids}]
    # What happened in each: the records' counts, the XP bar, the time per
    # zone (zone_s: the zone records' rule) and the guides moved through.
    counts: dict = {}
    for part in (["xp_gained", "quests_done", "quests_accepted", "kill_records", "paid_kills"],
                 ["deaths", "guide_steps", "steps_skipped", "flights"]):  # 8 metrics a question at most
        for r in m.ask(metrics=part, group_by=["session_id"], where=mine):
            counts.setdefault(r["session_id"], {}).update(r)
    zones: dict[int, list[dict]] = {}
    for r in m.ask(metrics=["zone_s", "zone_visits"], group_by=["session_id", "zone"], where=[*mine, {
            "dimension": "zone", "op": "is not null"}]):
        if r["zone_s"] is not None or r["zone_visits"]:  # a zone record of it, its time 0 s included
            zones.setdefault(r["session_id"], []).append(r)
    guides: dict[int, list[str]] = {}
    for r in m.ask(metrics=["guide_steps"], group_by=["session_id", "guide"], where=[*mine, {
            "dimension": "guide", "op": "is not null"}]):
        if r["guide_steps"]:
            guides.setdefault(r["session_id"], []).append(r["guide"])
    # Polestar's dungeon runs, each in the session it started in.
    runs = m.ask(metrics=["run_s"], group_by=["dungeon", "run"], where=[
        {"dimension": "run", "op": ">=", "value": a0}, {"dimension": "run", "op": "<=", "value": b1}],
        order_by=["run"])
    met = storemodels.fold_names(st.logs(f'feed:="wow-player" {cf(char)} {storemodels.MET} '
                                        f"| fields _time, player, context", lo, hi))
    out = []
    # Play the Recorder missed, on the newest session of its level (the
    # whole history's sessions: `sessions` is cut to the range and limit).
    spans, gaps = recorder_gaps(ctx, char)
    marks = {round(spans[i][0]): g for i, g in attach(gaps, spans).items()}
    for se in reversed(sessions):
        sid, a, b = se["session_id"], datetime.fromtimestamp(se["start_t"], tz=UTC), datetime.fromtimestamp(
            se["end_t"], tz=UTC)
        c = counts.get(sid) or {}
        lv_from, lv_to = se["level_start"], se["level_end"]
        top = sorted(zones.get(sid) or [], key=lambda z: (-whole_secs(z["zone_s"]), z["zone"]))[:4]
        # A session is the closed span [first record, last record]
        # (wowstats.timebounds): what happened on its last record is in it.
        grouped = sorted({p.get("player") for p in met if in_span(parse_t(p.get("_time")), a, b)
                          and p.get("context") in GROUPED and p.get("player") != char})
        secs = (b - a).total_seconds()
        xp = int(c.get("xp_gained") or 0)
        out.append({
            "start": iso(a), "end": iso(b), "dur": dur(secs),
            "levels": f"{lv_from}->{lv_to}" if lv_from is not None else None,
            "xp_gained": xp or None,
            "xp_per_hour": round(xp * 3600 / secs) if xp and secs >= SHORT_SESSION_S else None,
            **({"short": SHORT_SESSION_WHY} if secs < SHORT_SESSION_S and not xp else {}),
            "quests_turned_in": int(c.get("quests_done") or 0), "quests_accepted": int(c.get("quests_accepted") or 0),
            "kill_records": int(c.get("kill_records") or 0), "paid_kills": int(c.get("paid_kills") or 0),
            "deaths": int(c.get("deaths") or 0),
            "zones": [{"zone": z["zone"], "dur": dur(whole_secs(z["zone_s"]))} for z in top],
            "guide_steps": int(c.get("guide_steps") or 0), "guides": sorted(guides.get(sid) or [])[:3],
            "skips": int(c.get("steps_skipped") or 0), "flights": int(c.get("flights") or 0),
            "dungeons": [{"name": d["dungeon"], "dur": dur(d["run_s"] or 0)} for d in runs
                         if se["start_t"] <= d["run"] <= se["end_t"]],
            "grouped_with": grouped[:8],
            # Play around it the Recorder missed: its counts are a floor.
            **({"recorder_off": {"about": dur(g["off_s"]), "in_levels": g["levels"]}}
               if (g := marks.get(round(se["start_t"]))) else {}),
        })
    # Older first-hand sessions fill the limit before the estimated logouts
    # (on the page that reaches the oldest one).
    kept = early[:max(0, limit - len(out))] if offset + len(out) >= len(in_range) else []
    # A cut list says so (invariants, property 7), and the rule is the one
    # the layer's sessions apply (it said 20 min, the pages and the analysis 330 s).
    recent = recent_pace(out) if offset == 0 else None
    return {"char": char, "sessions": out + kept, "totals": _session_totals(m, in_range),
            **({"recent_pace": recent} if recent else {}),
            **page_info(offset, len(out), len(in_range)),
            "more": len(in_range) > offset + len(out) or len(kept) < len(early),
            "gap_rule": f"more than {int(SESSION_GAP_S)} s without a Recorder record ends a session",
            **({"note": EARLY_NOTE, "tracking_from": at_utc(rec_first)} if kept else {})}


# A login this short with no XP (a quick look at the mail, an 18-second login) is no play session: it stays in
# the list, marked, and out of `recent_pace` (the eval of 2026-12-09 had to skip one by hand).
SHORT_SESSION_S = 300
SHORT_SESSION_WHY = f"under {SHORT_SESSION_S // 60} minutes with no XP: left out of recent_pace"
RECENT_PACE_N = 3


def recent_pace(sessions: list[dict], n: int = RECENT_PACE_N) -> dict | None:
    """XP an hour over the `n` newest sessions that aren't short (the sessions' wall-clock time, AFK
    included, as each session's `dur`)."""
    real = [x for x in sessions if not x.get("short") and x.get("start") and x.get("end")]
    if not real:
        return None
    use = real[:n]
    secs = sum((parse_t(x["end"]) - parse_t(x["start"])).total_seconds() for x in use)
    xp = sum(x.get("xp_gained") or 0 for x in use)
    skipped = sum(1 for x in sessions[:sessions.index(use[-1]) + 1] if x.get("short"))
    return {"sessions": len(use), "xp": xp, "dur": dur(secs),
            "xp_per_hour": round(xp * 3600 / secs) if secs else None,
            **({"short_left_out": skipped} if skipped else {})}


def local_range(start: datetime | None, end: datetime | None) -> dict:
    """A tool's UTC range as the layer's since/until (local time, the
    `time` dimension's clock)."""
    return {k: v.astimezone(prep.base.TZ).replace(tzinfo=None).isoformat(timespec="seconds")
            for k, v in (("since", start), ("until", end)) if v is not None}


ZONE_METRICS = ["zone_s", "zone_visits", "xp_gained", "kill_records", "paid_kills", "quests_done", "deaths",
                "xp_per_zone_hour"]
# The layer's own floor for a kill speed (combat_seconds_per_kill's min_evidence): under 10 kills it is unknown.
MIN_KILLS = 10
RATES_NOTE = ("questing_xp_per_hour is questing: all XP in the zone (quests, kills, discoveries) over all the time "
              "there (travel, drinking and hand-ins included); never read it as a grinding rate. `grind` is kills "
              "only: xp_per_kill = kill_xp / paid_kills (the Recorder's kills that paid), s_per_kill = fight_s / "
              "fight_kills (the combat log's fights), xp_per_fight_hour = xp_per_kill x 3600 / s_per_kill, "
              "xp_per_real_hour = xp_per_fight_hour x (1 - between_pulls_share) (the character's downtime between "
              "pulls, character_summary play.downtime). Use grind for a grinding question.")


def t_zones(ctx: Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args)
    start, end = C.time_range(args, None)
    limit = limit_arg(args, 15)
    m = R.metrics(ctx, char)
    lo, hi = opt_num(args.get("from_level"), 2), opt_num(args.get("to_level"), 2)
    if lo is not None and hi is not None and hi < lo:
        raise ToolError(f"to_level ({int(hi)}) is below from_level ({int(lo)})")
    by_level = lo is not None or hi is not None
    # Time per zone from the zone records (zone_s: stores.zone_time's rule),
    # the counts from the records in that zone, the XP from the XP bar's
    # readings there. A level range (#718): the zone time cut at each ding
    # (zone_level_s), the counts and XP of the records at those levels.
    if not m:
        rows = []
    elif by_level:
        rows = _zones_by_level(m, lo, hi, local_range(start, end))
    else:
        rows = m.ask(metrics=ZONE_METRICS, group_by=["zone"], **local_range(start, end))
    fights = _zone_fights(m, _level_where(lo, hi), local_range(start, end)) if m else {}
    down = playstyle.downtime(m).get("between_pulls_share") if fights else None
    out = []
    for r in rows:
        if not (r["zone_visits"] or r["xp_gained"] is not None or r["kill_records"] or r["quests_done"] or r["deaths"]
                or (by_level and r["zone_s"])):
            continue  # records of other kinds only: not a place the tool lists
        secs, xp = whole_secs(r["zone_s"]), int(r["xp_gained"] or 0)
        out.append({"zone": r["zone"] or "Unknown", "secs": secs,
                    "visits": None if by_level else int(r["zone_visits"] or 0), "xp": xp,
                    "kill_records": int(r["kill_records"] or 0), "paid_kills": int(r["paid_kills"] or 0),
                    "quests": int(r["quests_done"] or 0),
                    "deaths": int(r["deaths"] or 0), "dur": dur(secs),
                    "questing_xp_per_hour": round(r["xp_per_zone_hour"])
                    if xp and r["xp_per_zone_hour"] is not None else None,
                    **_grind(r, fights.get(r["zone"]), down)})
    out.sort(key=lambda z: (-z["secs"], z["zone"]))
    if not out and not ctx.store.logs(f"{rec(char)} | limit 1 | fields _time", limit=1):
        # Zones come from the Recorder's records: none ever sent, no count.
        return {"char": char, "zones": [], "zones_total": None,
                "note": "unknown, not 0: the Recorder sent nothing for this character (coverage.recorder)"}
    res = {"char": char, "zones": out[:limit], "zones_total": len(out), "rates_note": RATES_NOTE,
           "between_pulls_share": down,
           **({} if fights else {"grind_unknown": "no combat log fights in this range (the combat log is "
                                                  "optional): the kill-only rate is unknown, not the questing one"})}
    if by_level:
        res["levels"] = {"from": lo, "to": hi}
        res["levels_note"] = ("The time at those levels only (a zone record over a ding counts on both sides); "
                              "visits count zone records, which don't split by level: none here.")
        if not out:
            res["note"] = "no zone time at those levels"
    return res


def _level_where(lo, hi) -> list[dict]:
    return [*([{"dimension": "level", "op": ">=", "value": int(lo)}] if lo is not None else []),
            *([{"dimension": "level", "op": "<=", "value": int(hi)}] if hi is not None else [])]


def _zone_fights(m: Metrics, where: list[dict], window: dict) -> dict:
    """The combat log's fight seconds and kills per zone (the fights model) with the kill XP there (xp_sources),
    as query_metric reads them; only the zones with a logged kill."""
    out = {r["zone"]: dict(r) for r in m.ask(metrics=["fight_s", "fight_kills"], group_by=["zone"], where=where,
                                             **window) if r.get("zone") and r.get("fight_kills")}
    if out:
        for r in m.ask(metrics=["kill_xp"], group_by=["zone"], where=where, **window):
            if r.get("zone") in out:
                out[r["zone"]]["kill_xp"] = r["kill_xp"]
    return out


def _grind(r: dict, f: dict | None, down: float | None) -> dict:
    """A zone's kill-only rate (RATES_NOTE has the formulas): XP a kill from the Recorder's paid kills, seconds a
    kill from the combat log's fights, each side on its own kills, so a stretch one source missed skews neither.
    Under MIN_KILLS on either side it is unknown."""
    if not f:
        return {}
    kxp, paid = int(f.get("kill_xp") or 0), int(r.get("paid_kills") or 0)
    secs, kills = float(f.get("fight_s") or 0), int(f.get("fight_kills") or 0)
    g = {"kill_xp": kxp, "paid_kills": paid, "fight_s": round(secs), "fight_kills": kills}
    if paid < MIN_KILLS or kills < MIN_KILLS or not secs:
        return {"grind": {**g, "unknown": f"under {MIN_KILLS} kills on a side"}}
    per_kill, s_kill = kxp / paid, secs / kills
    per_fight_h = per_kill * 3600 / s_kill
    return {"grind": {**g, "xp_per_kill": round(per_kill), "s_per_kill": round(s_kill, 1),
                      "xp_per_fight_hour": round(per_fight_h),
                      "xp_per_real_hour": None if down is None else round(per_fight_h * (1 - down))}}


def _zones_by_level(m: Metrics, lo, hi, window: dict) -> list[dict]:
    """t_zones' rows at levels lo..hi: zone_levels' time and the records' counts and XP at those levels, joined
    by zone, xp_per_zone_hour recomputed over that time (the layer's is over the whole zone_s)."""
    where = _level_where(lo, hi)
    counts = [x for x in ZONE_METRICS if x not in ("zone_s", "zone_visits", "xp_per_zone_hour")]
    by_zone: dict = {}
    for r in m.ask(metrics=["zone_level_s"], group_by=["zone"], where=where, **window):
        by_zone.setdefault(r["zone"], {})["zone_s"] = r["zone_level_s"]
    for r in m.ask(metrics=counts, group_by=["zone"], where=where, **window):
        by_zone.setdefault(r["zone"], {}).update({k: r[k] for k in counts})
    out = []
    for zone, r in by_zone.items():
        secs, xp = r.get("zone_s"), r.get("xp_gained")
        out.append({"zone": zone, "zone_s": secs, "zone_visits": None, **{k: r.get(k) for k in counts},
                    "xp_per_zone_hour": xp / secs * 3600 if xp and secs else None})
    return out


def _ms_iso(t: float | None) -> str | None:
    """A record's time (unix seconds) as the store writes it: UTC, milliseconds."""
    if t is None:
        return None
    ms = round(t * 1000)
    return f"{datetime.fromtimestamp(ms // 1000, UTC):%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"


def t_guide_steps(ctx: Ctx, args: dict) -> dict:
    """Polestar's step records through the semantic layer (records model:
    steps_done, steps_skipped, steps_jumped, step_picks; the time on a step
    from the timeline, step_active_s, the planner's own), on the
    character's shared semantic copy."""
    char = R.resolve_char(ctx, args)
    start, end = C.time_range(args, None)
    limit = limit_arg(args, 12, 100)
    want = (args.get("guide") or "").strip().lower()
    out = {"char": char, "guides": [], "slowest_steps": [], "median_step": None, "skipped": []}
    cp = copy_of(ctx, char)
    if cp is None:
        return out
    # The tool's UTC range as the layer's local times (its `time` is local).
    span = {k: t.astimezone(prep.base.TZ).strftime("%Y-%m-%dT%H:%M:%S") for k, t in (("since", start), ("until", end))
            if t is not None}

    def ask(**q) -> list[dict]:
        return [r for r in cp.rows({**q, **span})
                if not want or want in (r["guide"] or "").lower()]

    steps_only = [{"dimension": "kind", "op": "=", "value": "step"}]
    both = [{"dimension": "kind", "op": "in", "values": ["step", "skip"]}]
    glist = sorted(ask(metrics=["steps_done", "step_picks", "steps_skipped", "steps_jumped",
                                "first_record_t", "last_record_t"], group_by=["guide"], where=both),
                   key=lambda r: r["first_record_t"])
    # The time on each guide and step: one clock, the timeline's (step_active_s).
    g_s = {r["guide"]: int(r["step_active_s"] or 0) for r in ask(metrics=["step_active_s"], group_by=["guide"])}
    st_s = {(r["guide"], r["step"]): int(r["step_active_s"] or 0)
            for r in ask(metrics=["step_active_s"], group_by=["guide", "step"])}
    guides = []
    for g in glist:
        gs = g_s.get(g["guide"], 0)
        guides.append({"guide": g["guide"], "steps": g["steps_done"], "secs": gs,
                       "skipped": g["steps_skipped"] + g["steps_jumped"], "first": _ms_iso(g["first_record_t"]),
                       "last": _ms_iso(g["last_record_t"]), **({"picks": g["step_picks"]} if g["step_picks"] else {}),
                       "dur": dur(gs)})
    steps = sorted(({**r, "secs": st_s.get((r["guide"], r["step"]), 0)}
                    for r in ask(metrics=["steps_done", "step_zone", "first_record_t"],
                                 group_by=["guide", "step"], where=steps_only) if r["steps_done"]),
                   key=lambda r: (-r["secs"], r["first_record_t"]))
    secs = sorted(r["secs"] for r in steps if r["secs"] > 0)
    ref = route.reference()
    slow = []
    for r in steps[:limit]:
        a = {"guide": r["guide"], "step": r["step"], "secs": r["secs"], "n": r["steps_done"],
             "zone": r["step_zone"], "dur": dur(r["secs"])}
        exp = ref.step_seconds(a["guide"], a["step"]) if ref.available else None
        if exp:
            a["expected"] = dur(exp)
        if ref.available and ref.step_title(a["guide"], a["step"]):
            a["title"] = ref.step_title(a["guide"], a["step"])
        slow.append(a)
    # Each skip record, and each step record that jumped past steps (the
    # steps in between were never reached), newest first.
    skipped = []
    for r in sorted(ask(metrics=["steps_skipped", "steps_jumped"], group_by=["guide", "step", "record_t"],
                        where=both), key=lambda r: r["record_t"]):
        t = _ms_iso(r["record_t"])
        skipped += [{"guide": r["guide"], "steps": [r["step"]], "t": t, "how": "skipped"}] * r["steps_skipped"]
        if r["steps_jumped"]:
            skipped.append({"guide": r["guide"], "steps": list(range(r["step"] - r["steps_jumped"], r["step"])),
                            "t": t, "how": "jumped"})
    out.update(guides=guides[-limit:], slowest_steps=slow, median_step=dur(secs[len(secs) // 2]) if secs else None,
               skipped=skipped[-limit:][::-1])
    if ref.available:
        for g in out["guides"]:
            exp = ref.guide_seconds(g["guide"])
            if exp:
                g["expected"] = dur(exp)
                g["vs_expected"] = f"{round(100 * g['secs'] / exp)}%"
    return out


def death_rows(ctx: Ctx, char: str, start: datetime | None, end: datetime | None) -> list[dict]:
    """The character's death records, one per record: the facts the counts
    come with (when, where). The counts are the semantic layer's (layer_ask)."""
    return dedupe(ctx.store.logs(f"{rec(char)} kind:=death | fields _time, zone, level, _msg, source_id", start, end))


def local_when(t: datetime | None) -> str | None:
    """A tool's since/until (UTC) as query_metric's: the player's local time."""
    return t.astimezone(prep.base.TZ).strftime("%Y-%m-%dT%H:%M:%S") if t else None


def death_details(ask, rows: list[dict]) -> dict:
    """The combat log's row per death (the layer's death_fights: killer, its level, attackers, the pack),
    keyed by the death's time to the millisecond; {} without a matched combat log."""
    if not rows:
        return {}
    try:
        got = ask(metrics=["cl_deaths"], group_by=["death_t", "death_detail"])
    except Exception:  # noqa: BLE001 - a layer without the log's deaths leaves the Recorder's facts alone
        return {}
    return {round(float(r["death_t"]), 3): json.loads(r["death_detail"]) for r in got
            if r.get("death_t") is not None and r.get("death_detail")}


def death_line(r: dict, at: dict, logged: dict) -> dict:
    """One recent death decoded: when, where, the level, and from the combat log the killer (name and
    level), how many creatures hit the character and the pack's kind. Not the Recorder's raw record."""
    key = round(parse_t(r.get("_time")).timestamp(), 3)
    out = {"t": r.get("_time"), "zone": r.get("zone"), "level": opt_num(at.get(key), 2)}
    d = logged.get(key)
    if not d:
        out["killer"] = None
        out["note"] = "no combat log for this death: killer and attackers unknown"
        return out
    name = d.get("last_name") or (forever.npc_name(d["last_npc_id"]) if d.get("last_npc_id") else None)
    out["killer"] = ({"name": name or insights.unnamed_creature(None), "npc_id": d.get("last_npc_id"),
                      "level": d.get("last_level"), "kind": d.get("last_kind")}
                     if d.get("last_kind") or name else None)
    out["attackers"] = d.get("attackers")
    out["attackers_last_10s"] = d.get("attackers_10s")
    if d.get("boss_name"):
        out["boss"] = d["boss_name"]
    if d.get("fight_kind"):
        out["fight"] = d["fight_kind"]
    return out


def t_deaths(ctx: Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args)
    start, end = C.time_range(args, None)
    limit = limit_arg(args, 15)
    rows = death_rows(ctx, char, start, end)
    if not rows and not ctx.store.logs(f"{rec(char)} | limit 1 | fields _time", start, end, limit=1):
        # Deaths come from the Recorder only: none of its records in the
        # range (it was off, or not installed yet), no count.
        out = {"char": char, "total": None, "recent": [], "by_zone": [], "by_level": {}}
        if (start is None and end is None) or not ctx.store.logs(f"{rec(char)} | limit 1 | fields _time", limit=1):
            out["note"] = "unknown, not 0: the Recorder sent nothing for this character (coverage.recorder)"
        else:  # it sent records, none in this range
            out["note"] = "The Recorder wasn't on for this period."
        return out
    rows.sort(key=lambda r: parse_t(r.get("_time")), reverse=True)
    ask = layer_ask(ctx, char)
    n = pages.deaths(ask, local_when(start), local_when(end))
    at = insights.death_levels(ask)  # each death's level as by_level counts it
    # Most deaths first, then the zone of the newest death (as the page lists them).
    newest: dict[str, int] = {}
    for i, r in enumerate(rows):
        newest.setdefault(r.get("zone") or "Unknown", i)
    by_zone = {(z or "Unknown"): int(c) for z, c in n["by_zone"].items()}
    logged = death_details(ask, rows[:limit])
    return {"char": char, "total": n["total"],
            "recent": [death_line(r, at, logged) for r in rows[:limit]],
            "by_zone": [{"zone": z, "n": c} for z, c in sorted(
                by_zone.items(), key=lambda x: (-x[1], newest.get(x[0], len(newest))))][:limit],
            # Highest level first, as the newest deaths came first before.
            "by_level": {str(lv): int(c) for lv, c in sorted(((lv, c) for lv, c in n["by_level"].items()
                                                                if lv is not None), reverse=True)}}


def t_dungeons(ctx: Ctx, args: dict) -> dict:
    if truthy(args.get("options")):
        # The ranked dungeons for now (what dungeon_options answered until
        # 2026-11-23): one tool per question, the runs or the choices.
        if args.get("since") or args.get("until"):
            raise ToolError("since and until filter past runs; options ranks the dungeons for now: drop them")
        from .plantools import t_dungeon_options

        out = t_dungeon_options(ctx, args)
        if isinstance(out.get("dungeons"), list):
            # A page of the ranked dungeons: the answer cap pages it whole dungeons at a time (next_offset),
            # never a dungeon's own hand-ins (11 dungeons with their trips were 92k characters on a fixture).
            every, offset = out["dungeons"], offset_arg(args)
            got = every[offset:offset + limit_arg(args, 20)] if "limit" in args else every[offset:]
            out = {**out, "dungeons": got, **page_info(offset, len(got), len(every))}
        return out
    char = R.resolve_char(ctx, args)
    start, end = C.time_range(args, None)
    limit = limit_arg(args, 20)
    rows = dedupe(ctx.store.logs(f'feed:="wow-dungeon" {cf(char)} | fields _time, name, dungeon_id, level, '
                                 f"source_id", start, end))
    # Each run's time, XP and XP an hour are the layer's (run_s, run_xp,
    # run_xp_per_hour by run, the run named by its start); the records keep
    # when, where and at what level.
    ask = layer_ask(ctx, char)
    when = {k: v for k, v in (("since", local_when(start)), ("until", local_when(end))) if v}
    got = {r["run"]: r for r in ask(metrics=["run_s", "run_xp", "run_xp_per_hour"], group_by=["run"], **when)}
    # The trip around each run (its first run only): the quests' XP with it,
    # the dungeon's own quests handed in outside after the run included
    # (City of Dalaran's at the Silverpine grate), and the trip's XP an hour.
    trip_of: dict = {}
    for r in ask(metrics=["run_count"], group_by=["trip", "run"]):
        if r["trip"] is not None and (r["trip"] not in trip_of or r["run"] < trip_of[r["trip"]]):
            trip_of[r["trip"]] = r["run"]
    trips = {trip_of[r["trip"]]: r for r in ask(
        metrics=["trip_s", "trip_xp", "trip_xp_quests", "trip_quests_outside", "trip_xp_quests_outside",
                 "trip_xp_per_hour"], group_by=["trip"]) if r["trip"] in trip_of}
    runs = []
    for r in rows:
        at = parse_t(r.get("_time")).timestamp()
        n = got.get(at) or {}
        secs = int(n.get("run_s") or 0)
        tr = trips.get(at)
        runs.append({"t": r.get("_time"), "name": r.get("name") or f"dungeon {r.get('dungeon_id', '?')}",
                     "level": opt_num(r.get("level"), 2), "dur": dur(secs), "seconds": secs,
                     "xp": int(n.get("run_xp") or 0),
                     "xp_per_hour": None if n.get("run_xp_per_hour") is None else round(n["run_xp_per_hour"]),
                     **({"trip": {"dur": dur(int(tr["trip_s"] or 0)), "xp": int(tr["trip_xp"] or 0),
                                  "quest_xp": int(tr["trip_xp_quests"] or 0),
                                  "quests_outside": int(tr["trip_quests_outside"] or 0),
                                  "quest_xp_outside": int(tr["trip_xp_quests_outside"] or 0),
                                  "xp_per_hour": None if tr["trip_xp_per_hour"] is None
                                  else round(tr["trip_xp_per_hour"])}} if tr else {})})
    runs.sort(key=lambda d: parse_t(d["t"]), reverse=True)
    runs = runs[:limit]
    if runs:
        # Who was in each party (insights.dungeon_runs: the names the
        # groupmates' sources gave, from joining the group to the run's end).
        from wowstats import insights

        party = {parse_t(p["t"]): p for p in insights.dungeon_runs(lambda q: ctx.store.logs(q), cf(char))}
        for r in runs:
            p = party.get(parse_t(r["t"])) or {}
            if p.get("party"):
                r["party"] = p["party"]
                r["names_known"] = p.get("names_known")
    total = (ask(metrics=["run_count"], **when) or [{}])[0].get("run_count")
    return {"char": char, "runs": runs, "total": int(total or 0)}


def t_players(ctx: Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args)
    out = _players(ctx, char, args)
    if truthy(args.get("groups")):
        # The dungeon runs with what the addons kept of each group (what
        # `people` answered until 2026-11-23).
        from wowstats import insights

        v = R._views(ctx)
        v.own_aliases(char)
        # `sources` stays what named the players (_players); what each addon keeps of a group goes beside it.
        out.update({"dungeon_runs": insights.dungeon_runs(v.q, v.char_filter(char)), "rosters": insights.ROSTER_NOTE,
                    "group_sources": insights.GROUP_SOURCES})
    return out


def _players(ctx: Ctx, char: str, args: dict) -> dict:
    start, end = C.time_range(args, None)
    limit = limit_arg(args, 20)
    name = (args.get("name") or "").strip().lower()
    st = ctx.store
    # Everyone a source named (storemodels.NAMED): the combat log's sightings
    # count as days seen, as Polestar's and the helper's do. The rows an old
    # shipper filed under the first name alone are read too, to be set apart
    # (storemodels.cut_rows: first names only, nobody's day).
    first = storemodels.first_key(char)
    who = f"char:in({lq(char)}, {lq(first)})" if first else cf(char)
    days = st.logs(f'feed:="wow-player" {who} {storemodels.NAMED} | stats by (char, player, context, source, '
                   f"_time:1d) count_uniq(source_id) as n", start, end)
    info = st.logs(f'feed:="wow-player" {cf(char)} {storemodels.NAMED} | stats by (player) max(_time) as last_seen, '
                   f"max(level) as level, uniq_values(class) limit 3 as classes, uniq_values(zone) limit 8 as zones",
                   start, end)

    def keep(p):
        return p != char and (not name or name in p.lower())

    days, cut = storemodels.cut_rows(days, char)
    per = storemodels.players(days, info, keep)
    out = []
    for p, d in per.items():
        out.append({"player": p, "days": d["days"], "group_days": d["group_days_n"] or 0, "grouped": d["grouped"],
                    "sightings": d["sightings"],
                    "contexts": d["contexts"], "last_seen": d["last_seen"], "level": opt_num(d["level"], 2),
                    "class": (jlist(d["classes"]) or [None])[0], "zones": jlist(d["zones"])[:5]})
    # Ties go to the one seen last, then by name: VictoriaLogs' stats rows
    # come in no set order, and the top `limit` changed from call to call
    # over the same events (recovery drill, 2026-11-22).
    out.sort(key=lambda r: r["player"])
    out.sort(key=lambda r: parse_t(r["last_seen"]), reverse=True)
    out.sort(key=lambda r: (-r["days"], -r["grouped"], -r["sightings"]))
    if not days and not cut:
        # No source named anyone (the combat log, ForeverDB_Helper, Polestar's probe): unknown, never 0.
        return {"char": char, "players": [], "total": None, "met_once": None, "sources": [],
                "note": "unknown, not 0: no source named a player (" + ", ".join(
                    n for n, _ in storemodels.PLAYER_SOURCES.values()) + ")"}
    return {"char": char, "players": out[:limit], "total": len(out),
            "met_once": sum(1 for r in out if r["days"] < 2),  # as the page: one group is several sightings
            # What named them, the source that sees a person day after day first, and what each can see.
            "sources": storemodels.player_sources(days, keep, cut)}


def t_route_reference(ctx: Ctx, args: dict) -> dict:
    ref = route.reference()
    if not ref.available:
        return {"available": False, "why": ref.why,
                "instead": "compare against the player's own previous levels (levels, guide_steps)"}
    profile, unread = {}, None
    if not all(args.get(k) for k in ("faction", "class")):
        try:
            profile = who_read(ctx, R.resolve_char(ctx, args))
        except ToolError:
            profile = {}
        except SourceError as e:
            # The route without the character's side and class, said so: it
            # read as the character's own before (invariants, property 7).
            unread = "the character's side and class couldn't be read, so this is every side's route: " + \
                stores_public_error(e, "route_reference")
    out = ref.lookup({k: v for k, v in args.items() if k != "char"}, profile)
    return {**out, "profile_unread": unread} if unread else out
