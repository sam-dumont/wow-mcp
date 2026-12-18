"""The character's own tables from the walk's records and the other
feeds: sessions, levels and their calendar, the route position, the
items and gear, the snapshots, the quests and the trainer prices.
"""

from __future__ import annotations

import json
import re
import sqlite3

import wow_forever_coach.analysis.prep.base as B
from wow_forever_coach import classguide, coverage, forever, profcaps
from wow_forever_coach import quests as questsmod
from wow_forever_coach import timebounds as tb
from wow_forever_coach.analysis.prep.base import OFFLINE_S, _flt, _int, _iso, _json_list, _local, _on
from wow_forever_coach.analysis.prep.dungeons import _online_in
from wow_forever_coach.analysis.prep.fields import _extra, _ids
from wow_forever_coach.analysis.prep.schema import PASSIVE_LAST
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.stores import (
    event_seconds,
    pick_splits,
    truthy,
)

# A step that is the trip somewhere ("Fly to ...", "Hearth to ..."): the
# route position starts past it when the character already stands there.
TRAVEL = re.compile(r"^(fly|boat|tram|zeppelin|portal|to|back to|hearth|take the|ride)\b", re.I)


def _sessions(db: sqlite3.Connection) -> None:
    # Each session's lookups by an index on it, for this step only: without
    # one each walked the records in time order to the session, sessions x
    # records (sam-dumont/wow-mcp#752). Dropped after, so the copy's schema is unchanged.
    db.execute("CREATE INDEX sessions_records ON records (session_id, t)")
    db.execute("CREATE INDEX sessions_positions ON positions (session_id)")
    db.execute("CREATE INDEX sessions_xp ON xp (session_id)")
    try:
        _sessions_rows(db)
    finally:
        for ix in ("sessions_records", "sessions_positions", "sessions_xp"):
            db.execute(f"DROP INDEX {ix}")


def _sessions_rows(db: sqlite3.Connection) -> None:
    rows = db.execute("SELECT session_id, MIN(t), MAX(t), COUNT(*) FROM (SELECT session_id, t FROM records "
                      "UNION ALL SELECT session_id, t FROM positions) GROUP BY session_id ORDER BY session_id"
                      ).fetchall()
    prev_end = None
    out = []
    for sid, t0, t1, n in rows:
        def one(q, *a):
            r = db.execute(q, a).fetchone()
            return r[0] if r else None
        lv0 = one("SELECT level FROM records WHERE session_id=? AND level IS NOT NULL ORDER BY t LIMIT 1", sid)
        lv1 = one("SELECT level FROM records WHERE session_id=? AND level IS NOT NULL ORDER BY t DESC LIMIT 1", sid)
        last = db.execute("SELECT kind, zone, subzone FROM records WHERE session_id=? AND kind NOT IN "
                          f"({','.join('?' * len(PASSIVE_LAST))}) ORDER BY t DESC LIMIT 1",
                          (sid, *PASSIVE_LAST)).fetchone() or (None, None, None)
        lz = db.execute("SELECT zone, subzone FROM records WHERE session_id=? AND zone IS NOT NULL ORDER BY t DESC "
                        "LIMIT 1", (sid,)).fetchone() or (None, None)
        out.append((sid, t0, t1, _iso(t0, B.TZ), _iso(t1, B.TZ), _local(t0).strftime("%a"), _local(t0).hour, t1 - t0, n,
                    lv0, lv1, one("SELECT COALESCE(SUM(xp_gained),0) FROM xp WHERE session_id=?", sid),
                    one("SELECT COUNT(*) FROM records WHERE session_id=? AND kind='kill'", sid),
                    one("SELECT COUNT(*) FROM records WHERE session_id=? AND kind='death'", sid),
                    one("SELECT COUNT(*) FROM records WHERE session_id=? AND kind='turnin'", sid),
                    one("SELECT COALESCE(SUM(dist_yd),0) FROM positions WHERE session_id=?", sid),
                    one("SELECT zone FROM records WHERE session_id=? AND zone IS NOT NULL ORDER BY t LIMIT 1", sid),
                    lz[0], lz[1], last[0], (t0 - prev_end) if prev_end is not None else None))
        prev_end = t1
    db.executemany("INSERT INTO sessions VALUES (" + ",".join("?" * 21) + ")", out)


# Two readings of the game's /played at one level start agree within this
# many seconds (the Recorder's ding and Altoholic's saves, 2 s apart on the
# owner's level 35, 2026-11-24).
PLAYED_TOL_S = 10.0


def _level_starts(rows, rec, dings: dict[int, float]) -> dict[int, tuple[float, str]]:
    """The game's /played when each level began: {level: (seconds, source)}.

    Two sources, both the game's own clock. The Recorder's ding record
    carries /played at the ding (`played_s`): exact. Altoholic saves
    `played` and `playedThisLevel` as the game answered at the last login or
    /reload (shipper.altoholic_played), so played - playedThisLevel is
    /played when the saved level began, unless a ding came between that
    answer and the save: the save then names the new level with the old
    level's start (the owner's level-34 save of 2026-11-23 read 205,280, level
    33's start). Such a reading equals a lower level's start and is dropped;
    a level's start is kept when two saves (different totals: two sessions)
    agree, when the Recorder's ding confirms it, or when the ding into the
    level came before the save before it (the answer is from a login after
    the ding). Starts that don't rise with the level are dropped."""
    starts: dict[int, tuple[float, str]] = {}
    for r in rec:
        if r.get("kind") == "level" and (lv := _int(r.get("level"))) and (p := _flt(r.get("played_s"))):
            starts.setdefault(lv, (p, "recorder"))
    snaps = sorted(((event_seconds(r), _int(r.get("level")), _flt(r.get("played_total_s")),
                     _flt(r.get("played_level_s")))
                    for r in rows if r.get("feed") == "wow-character" and r.get("kind") == "played"),
                   key=lambda x: x[0])
    cands: dict[int, list[tuple[float, float, float | None]]] = {}
    prev_t = None
    for t, lv, total, in_level in snaps:
        if lv and total and in_level is not None and 0 <= in_level <= total:
            cands.setdefault(lv, []).append((total - in_level, total, prev_t))
        prev_t = t
    lower: list[float] = []
    for lv in sorted(set(cands) | set(starts)):
        mine = [c for c in cands.get(lv, []) if not any(abs(c[0] - x) <= PLAYED_TOL_S for x in lower)]
        if lv not in starts and mine:
            best = None
            for p, _total, before in mine:
                agree = {c[1] for c in mine if abs(c[0] - p) <= PLAYED_TOL_S}
                ding = dings.get(lv - 1)
                if len(agree) >= 2 or (ding is not None and before is not None and ding < before):
                    best = p if best is None else min(best, p)
            if best is not None:
                starts[lv] = (best, "altoholic")
        lower += [c[0] for c in cands.get(lv, [])] + ([starts[lv][0]] if lv in starts else [])
    out, top = {}, None
    for lv in sorted(starts):
        if top is None or starts[lv][0] > top:
            out[lv] = starts[lv]
            top = starts[lv][0]
    return out


def _levels(db, rows, rec, route) -> None:
    splits = {lv: r for lv, r in pick_splits([r for r in rows if r.get("feed") == "wow-level"]).items()
              if isinstance(lv, int) and lv}
    dings = {}
    for r in rec:
        if r.get("kind") == "level" and (lv := _int(r.get("level"))):
            dings.setdefault(lv - 1, event_seconds(r))
    # A level with no split, or a partial one (a crash lost the end of a
    # Polestar save, tracking began mid-level), still has its whole time when
    # the game's /played is known at both ends (_level_starts): the owner's
    # level 33 read 1,901 s of a 12,260 s level and 27,158 XP/h (2026-11-24).
    # Its XP is then the whole level's, the bar's size at it (the Recorder's
    # xp_max), never the partial split's.
    starts = _level_starts(rows, rec, {**dings, **{lv: event_seconds(s) for lv, s in splits.items()
                                                   if not truthy(s.get("partial"))}})
    bar = {}
    for lv, xm, _n in db.execute("SELECT level, xp_max, COUNT(*) FROM xp WHERE level IS NOT NULL AND xp_max > 0 "
                                "GROUP BY level, xp_max ORDER BY level, COUNT(*), xp_max"):
        bar[lv] = xm  # the most read size at the level wins
    whole = {lv: (starts[lv + 1][0] - starts[lv][0], "recorder" if starts[lv][1] == starts[lv + 1][1] == "recorder"
                  else "altoholic") for lv in starts if lv + 1 in starts}
    who = _who(rows, rec)
    side, cls = who.get("faction"), who.get("class")
    # Every level from the lowest known to the highest: a finished level with
    # neither a split nor a ding out of it (the split lost, the Recorder off
    # at the ding) still has its row, its counts unknown (NULL), so a total
    # over the climb never skips it as if it weren't there; the coverage says
    # Polestar's split is missing (wow_forever_coach.coverage.polestar_gaps).
    known = set(splits) | set(dings) | {lv for (lv,) in db.execute(
        "SELECT DISTINCT level FROM records WHERE level IS NOT NULL")}
    known = {lv for lv in known if lv > 0}
    seen = set(range(min(known), max(known) + 1)) if known else set()
    # The level being played: the highest level known, unless the Recorder
    # saw the ding out of it or Polestar closed a whole split for it (a
    # partial split is one still growing). Without the Recorder or a split
    # for it there is no such row: its counts are unknown, never 0.
    top = max(seen, default=None)
    in_play = top if top is not None and top not in dings and (
        top not in splits or truthy(splits[top].get("partial"))) else None
    # The climb's counts, one population per row (pages.climb): Polestar's
    # split counts the whole level, so it wins; a level without one (the
    # level in play, or Polestar off) counts the Recorder's records at it,
    # for kills the ones that paid XP, as the split does (the level in play
    # read 128 where 86 paid, semantic check 2026-11-29).
    recorded = {lv: (k, q) for lv, k, q in db.execute(
        "SELECT level, COUNT(*) FILTER (WHERE kind='kill' AND xp_reward > 0), COUNT(*) FILTER (WHERE kind='turnin') "
        "FROM records WHERE level IS NOT NULL GROUP BY level")}
    out = []
    for lv in sorted(seen):
        s = splits.get(lv) or {}
        plan = med = guide = None
        if route is not None and getattr(route, "available", False):
            # The pages' and the MCP's route time (Route.level), and beside it the median over classes.
            exp = route.level(lv, side, cls) if cls else None
            plan = exp.get("expected_s") if exp else None
            med_row = route.level(lv, side)
            med, guide = (med_row.get("expected_s"), med_row.get("guide")) if med_row else (None, None)
        ding = dings.get(lv) or (event_seconds(s) if s else None)
        if s:
            ck, cq = _int(s.get("kills")), _int(s.get("quests"))
        else:
            ck, cq = recorded.get(lv, (None, None))
        played, xp = _flt(s.get("seconds")), _int(s.get("xp"))
        partial = (1 if truthy(s.get("partial")) else 0) if s else None
        src = "polestar" if s else None
        if partial != 0 and lv in whole and lv != in_play:
            played, partial, src = whole[lv][0], 0, whole[lv][1]
            xp = bar.get(lv)
        out.append((lv, ding, played, xp, _int(s.get("quests")), _int(s.get("kills")), partial, plan, med, guide,
                    1 if lv == in_play else 0, ck, cq, src))
    db.executemany("INSERT INTO levels VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL,NULL,?,?,?,NULL,?)", out)
    _level_calendar(db, rows)


def _level_calendar(db, rows) -> None:
    """Each level's calendar beside its played time: a level that took three
    weeks with its played time on plan was a break, not slow play (seeded
    evaluation, offline_gap). The window is the previous ding to this one
    (timebounds: half-open), or to the last record for the level in play;
    the silences are the gaps between the sessions table's spans."""
    spans = db.execute("SELECT start_t, end_t FROM sessions ORDER BY start_t").fetchall()
    last = db.execute("SELECT MAX(t) FROM records").fetchone()[0]
    lv_rows = db.execute("SELECT level, ding_t, played_s, partial, in_play FROM levels ORDER BY level").fetchall()
    # The coverage's rule over the levels' own time (a level timed from
    # /played included), each level's window its two dings.
    missed = {g["level"]: g["off_s"] for g in coverage.recorder_gaps(
        [(a, b) for a, b in spans], [{"_time": _iso(d), "level": lv, "seconds": p, "partial": q == 1}
                                     for lv, d, p, q, _i in lv_rows if d is not None])}
    dings = {lv: d for lv, d, *_ in lv_rows}
    first = spans[0][0] if spans else None
    # A whole level with no window (the ding into it lost: the owner's level
    # 33 after a client lost level 32's save) is still timed by the game's
    # /played; the Recorder's time at it is the timeline's. Without this its
    # 10,358 unrecorded seconds read as no gap at all (ledger A12c).
    online = dict(db.execute("SELECT level, SUM(dur_s) FROM timeline WHERE level IS NOT NULL GROUP BY level"))
    out = []
    for lv, ding, played, partial, in_play in lv_rows:
        a = dings.get(lv - 1)
        # The level's end: its ding, or now for the level in play. A finished
        # level whose ding nobody saw has no window: never to the last record,
        # which read the owner's levels 33 and 34 as level 32's longest silence.
        b = ding if ding is not None else (last if in_play else None)
        cal = ding - a if a is not None and ding is not None else None
        off = max(0.0, cal - played) if cal is not None and played is not None and partial == 0 else None
        gap = gap_from = gap_to = None
        if a is not None and b is not None and b > a:
            cursor = a
            for s0, s1 in spans:
                if s1 < a or s0 >= b:
                    continue
                if s0 > cursor and (gap is None or s0 - cursor > gap):
                    gap, gap_from, gap_to = s0 - cursor, cursor, s0
                cursor = max(cursor, s1)
            if b > cursor and (gap is None or b - cursor > gap):
                gap, gap_from, gap_to = b - cursor, cursor, b
        # The coverage's own rule (wow_forever_coach.coverage.recorder_gaps): measured
        # only for a whole level the Recorder was already on for.
        whole = cal is not None and played is not None and partial == 0 and first is not None and a >= first
        lost = None
        if not whole and a is None and lv - 1 in dings and played is not None and partial == 0 and not in_play \
                and online.get(lv):
            gone = played - online[lv]
            lost = float(gone) if coverage.a_gap(gone, played) else 0.0
        out.append((cal, off, gap, _iso(gap_from, B.TZ) if gap is not None else None,
                    _iso(gap_to, B.TZ) if gap is not None else None,
                    float(missed.get(lv, 0)) if whole else lost, lv))
    db.executemany("UPDATE levels SET calendar_s=?, offline_s=?, longest_gap_s=?, longest_gap_from_local=?, "
                   "longest_gap_to_local=?, recorder_missed_s=? WHERE level=?", out)
    # The level in play's time so far: its sessions since the ding out of
    # the level before, the session rule's spans (timebounds.SESSION_GAP_S),
    # logged-in time like a split. Unknown without that ding or a session.
    row = db.execute("SELECT level FROM levels WHERE in_play = 1").fetchone()
    a = dings.get(row[0] - 1) if row else None
    if a is not None:
        after = [(max(s0, a), s1) for s0, s1 in spans if s1 > a]
        if after:
            db.execute("UPDATE levels SET in_level_s=? WHERE level=?", (sum(s1 - s0 for s0, s1 in after), row[0]))


def _route_steps(db, route) -> None:
    if route is None or not getattr(route, "available", False):
        return
    used = {g for (g,) in db.execute("SELECT DISTINCT guide FROM records WHERE kind='step' AND guide IS NOT NULL")}
    out = []
    for g in sorted(used):
        row = route.guides.get(g)
        if not row:
            continue
        for st in row.get("steps") or []:
            out.append((g, row.get("title"), st[0], st[1], st[2] if len(st) > 2 else None))
    db.executemany("INSERT INTO route_steps VALUES (?,?,?,?,?)", out)


def _route_position(db) -> None:
    """Where the player is in Polestar's route: the guide and step Polestar
    shows, the furthest step its pointer reached in that guide (the step he
    was on, not yet done), and the step to do next. Polestar falls back to
    the first unfinished step at login (an open quest from earlier): when it
    shows a step before the furthest one, the next step is the furthest
    instead, or the first step after it named after where he stands (past it
    when that step is the trip there). One rule for the plan, the next_step
    tool and play_sql: a model that read the newest step record answered 45
    where next_step said 66 (eval-mcp, route_next_step)."""
    last = db.execute("SELECT guide, step, reason FROM records WHERE kind='step' AND guide LIKE 'forever/%' "
                      "AND guide NOT LIKE 'forever/professions/%' AND guide NOT LIKE 'forever/lookup/%' "
                      "ORDER BY t DESC, rec_id DESC LIMIT 1").fetchone()
    if not last:
        return
    guide, step, reason = last
    furthest = db.execute("SELECT MAX(step) FROM records WHERE kind='step' AND guide=? AND reason IN "
                          "('next','done','skip','auto')", (guide,)).fetchone()[0] or step or 1
    step = step or furthest
    sub = db.execute("SELECT subzone, zone FROM records WHERE subzone IS NOT NULL OR zone IS NOT NULL ORDER BY t "
                     "DESC, rec_id DESC LIMIT 1").fetchone() or (None, None)
    bind = (db.execute("SELECT bind FROM snapshots ORDER BY t DESC LIMIT 1").fetchone() or (None,))[0]
    titles = {int(n): t or "" for n, t in db.execute("SELECT step, title FROM route_steps WHERE guide=?", (guide,))}
    gtitle = (db.execute("SELECT guide_title FROM route_steps WHERE guide=? LIMIT 1", (guide,)).fetchone()
              or (None,))[0]
    anchor, why = furthest, "the step Polestar's pointer reached last"
    names = list(dict.fromkeys(x for x in (sub[0], bind) if x))
    if step < furthest:
        for n in range(furthest, furthest + 11):
            t = titles.get(n, "")
            if any(x.lower() in t.lower() or t.lower() in x.lower() for x in names if t):
                there = TRAVEL.match(t) and any(x.lower() in t.lower() for x in names) and n + 1 in titles
                anchor = n + 1 if there else n
                why = (f"Polestar fell back to step {step}; you are at {', '.join(names)}, so the plan starts "
                       f"{'after' if there else 'at'} step {n} ({t})")
                break
    db.execute("INSERT INTO route_position VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (guide, gtitle, step, titles.get(step), reason, furthest, anchor, titles.get(anchor), why, *sub))


def _items(g: dict) -> list:
    items = g.get("items")
    try:
        items = json.loads(items) if isinstance(items, str) else (items or [])
    except ValueError:
        items = []
    return [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []


def _slots_of(sheet: dict) -> dict:
    return {_int(it.get("slot")): _int(it.get("item_id")) for it in _items(sheet)}


def _gear(db, rows) -> None:
    worn = gearsheets.worn_rows(rows)
    sheets = sorted(worn, key=event_seconds)
    if not sheets:
        return
    # The shipper can send the same sheet twice (same time): one each. Two
    # addons saving the same outfit at one logout (Syndicator's and
    # Altoholic's or ForeverDB's, seconds apart) are one sheet too: the
    # first kept, so a second source never doubles the history.
    kept: list[dict] = []
    for sh in sheets:
        prev = kept[-1] if kept else None
        if prev and (event_seconds(sh) == event_seconds(prev) or (
                gearsheets.worn_source(sh) != gearsheets.worn_source(prev)
                and event_seconds(sh) - event_seconds(prev) <= OFFLINE_S
                and _slots_of(sh) == _slots_of(prev))):
            continue
        kept.append(sh)
    sheets = kept
    hist = []
    for sh in sheets:
        t = event_seconds(sh)
        lv = db.execute("SELECT level FROM records WHERE t <= ? AND level IS NOT NULL ORDER BY t DESC LIMIT 1",
                        (t,)).fetchone()
        for it in _items(sh):
            hist.append((t, _local(t).isoformat(timespec="seconds"), lv[0] if lv else None,
                         _int(it.get("slot")), it.get("slot_name"), _int(it.get("item_id")), it.get("name"),
                         _int(it.get("quality")), _int(it.get("item_level")), _int(it.get("req_level"))))
    db.executemany("INSERT INTO gear_sheets VALUES (?,?,?,?,?,?,?,?,?,?)", hist)
    # The sheet in force, as the page and the MCP pick it (gearsheets.pick_sheet):
    # an exact one before one dated by a commit or the run, and the items
    # of the newest sheet that has any when the newest has none to say.
    g = gearsheets.pick_sheet(worn)
    out = []
    for it in _items(g):
        iid = _int(it.get("item_id"))
        if iid is None:
            continue
        ti = db.execute("SELECT quest_id, t FROM records WHERE kind='turnin' AND item_id=? ORDER BY t LIMIT 1",
                        (iid,)).fetchone() or (None, None)
        lt = db.execute("SELECT MIN(t) FROM loot_items WHERE item_id=?", (iid,)).fetchone()[0]
        ct = db.execute("SELECT MIN(t) FROM records WHERE kind='craft' AND item_id=?", (iid,)).fetchone()[0]
        vs = db.execute("SELECT COUNT(*) FROM records WHERE kind='vendor' AND (extra LIKE ? OR extra LIKE ?)",
                        (f'%"{iid}:%', f'%;{iid}:%')).fetchone()[0]
        ft = min((x for x in (ti[1], lt, ct) if x is not None), default=None)
        fl = None
        if ft is not None:
            r = db.execute("SELECT level FROM records WHERE t <= ? AND level IS NOT NULL ORDER BY t DESC LIMIT 1",
                           (ft,)).fetchone()
            fl = r[0] if r else None
        out.append((_int(it.get("slot")), it.get("slot_name"), iid, it.get("name"), _int(it.get("quality")),
                    _int(it.get("item_level")), _int(it.get("req_level")), event_seconds(g), ti[0], ti[1], lt, ct,
                    1 if vs else 0, ft, fl))
    db.executemany("INSERT INTO gear VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL)", out)
    profs = g.get("professions")
    try:
        profs = json.loads(profs) if isinstance(profs, str) else (profs or [])
    except ValueError:
        profs = []
    skills = profcaps.newest_skills([r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") == "skill"])
    db.executemany("INSERT INTO professions VALUES (?,?,?,?,?)",
                   [(_int(p.get("skill_id")), p.get("name"), _int(p.get("rank")), _int(p.get("max_rank")),
                     p.get("max_rank_from"))
                    for p in profcaps.fill([p for p in profs if isinstance(p, dict)], skills)])


# Altoholic's sheet (DataStore_Characters) is saved at the same logout as
# Polestar's: within this many seconds, with the same money and level, it is
# the same snapshot, and only adds what Polestar's lacks (rested XP, the
# subzone). Alone (no Polestar, or a logout Polestar didn't save), it is a
# snapshot of its own.
SAME_SNAPSHOT_S = 120


def _snapshots(db, rows) -> None:
    online = _online_in(db)
    snaps = sorted((r for r in rows if r.get("feed") == "wow-character" and r.get("kind") != "played"
                    and _int(r.get("money_copper")) is not None), key=event_seconds)
    alto = [r for r in snaps if r.get("source") == "altoholic"]
    snaps = [r for r in snaps if r.get("source") != "altoholic"]
    kept: list[dict] = []
    for r in snaps:
        if kept and event_seconds(r) == event_seconds(kept[-1]):
            continue
        kept.append({**r, "source": r.get("source") or "polestar"})
    for a in alto:
        t = event_seconds(a)
        twin = next((k for k in kept if abs(event_seconds(k) - t) <= SAME_SNAPSHOT_S and k.get("source") != "altoholic"
                     and _int(k.get("money_copper")) == _int(a.get("money_copper"))
                     and _int(k.get("level")) == _int(a.get("level"))), None)
        if twin is None:
            kept.append(a)
            continue
        for f in ("rested_xp", "subzone", "bind", "xp", "xp_max", "zone"):
            if twin.get(f) in (None, "") and a.get(f) not in (None, ""):
                twin[f] = a[f]
        twin["source"] = f"{twin['source']},altoholic"
    kept.sort(key=event_seconds)
    out, prev = [], None
    for r in kept:
        if prev is not None and event_seconds(r) == prev:
            continue
        rest = _on(r.get("resting"))
        t = event_seconds(r)
        out.append((t, _iso(t, B.TZ), _int(r.get("level")), _int(r.get("xp")), _int(r.get("xp_max")),
                    _int(r.get("money_copper")), r.get("zone"), r.get("bind"), rest,
                    online(prev, event_seconds(r)) if prev is not None else None, _int(r.get("rested_xp")),
                    r.get("subzone"), r.get("source")))
        prev = event_seconds(r)
    db.executemany("INSERT INTO snapshots VALUES (" + ",".join("?" * 13) + ")", out)


def _quests(db, done: dict[int, dict] | None = None) -> None:
    """Each quest the log held, from its accept to its hand-in or abandon
    (records paired by quest_id, in time order), and the online time it took.

    Time on a quest is `quest_s`: every online second (timeline) while the
    quest was in the log, shared equally among the quests open in that
    second. Wall time from accept to hand-in (`wall_s`) counts the nights in
    between, and online time while open (`open_online_s`) counts the same
    second once per open quest: ten quests in the log would each claim the
    whole evening. Shared, the quests' times add up to the online time with
    at least one quest open, nothing counted twice. It doesn't know which
    quest the player was working on: a quest that sits in the log while
    others get done takes its share of their time.

    A hand-in with no accept before it (accepted before tracking began) is
    `untimed`; an accept while the same quest is already open keeps the
    first; an abandon closes it; a fail closes it as `failed` (the log still
    shows it, but it can't be handed in); what is still in the log is
    `open`, its time counted up to the last record. Objectives seen done
    (a complete record) with no accept before them open the quest too,
    untimed: it was accepted before tracking began and is in the log, ready
    to hand in (`untimed` once handed in).

    `done` is wow_forever_coach.quests.explain of the character's events. A quest
    still in the log that it says was handed in some other way (a reward
    only that quest gives, worn or in the bags; Questie's list; ...) was
    handed in while the Recorder was off: it closes as `done (inferred)`,
    with the reason, when that evidence was first seen after the accept."""
    done = done or {}
    db.executemany("INSERT INTO quests_done VALUES (?,?,?,?,?,?)",
                   [(q, (forever.quest(q) or {}).get("name"), e["from"], e["why"], e["t"],
                     _iso(e["t"], B.TZ) if e["t"] is not None else None) for q, e in sorted(done.items())])
    evs = db.execute("SELECT t, kind, quest_id, quest_name, level, zone, xp_reward, money_copper FROM records "
                     "WHERE kind IN ('accept', 'turnin', 'abandon', 'complete', 'fail') AND quest_id IS NOT NULL "
                     "ORDER BY t, rec_id").fetchall()
    rows: list[dict] = []
    open_: dict[int, dict] = {}
    closed_at: dict[int, float] = {}
    for t, kind, qid, name, lv, zone, xp, money in evs:
        q = open_.get(qid)
        if kind == "accept":
            if q is None:
                q = {"quest_id": qid, "quest_name": name, "status": "open", "accepted_t": t, "closed_t": None,
                     "level_accepted": lv, "level": lv, "zone": zone, "xp": None, "money_copper": None}
                open_[qid] = q
                rows.append(q)
        elif kind == "complete":
            # Done objectives of a quest whose accept came before tracking (or
            # in a Recorder gap): in the log all the same. Not the complete
            # written with the hand-in that just closed it.
            if q is None and closed_at.get(qid) != t:
                q = {"quest_id": qid, "quest_name": name, "status": "open", "accepted_t": None, "closed_t": None,
                     "level_accepted": None, "level": lv, "zone": zone, "xp": None, "money_copper": None}
                open_[qid] = q
                rows.append(q)
        elif kind == "turnin":
            closed_at[qid] = t
            if q is None:
                rows.append({"quest_id": qid, "quest_name": name, "status": "untimed", "accepted_t": None,
                             "closed_t": t, "level_accepted": None, "level": lv, "zone": zone, "xp": xp,
                             "money_copper": money})
                continue
            q.update(status="done" if q["accepted_t"] is not None else "untimed", closed_t=t, level=lv,
                     zone=zone or q["zone"], xp=xp, money_copper=money, quest_name=q["quest_name"] or name)
            del open_[qid]
        elif q is not None:  # abandon, or failed by the game
            closed_at[qid] = t
            q.update(status="abandoned" if kind == "abandon" else "failed", closed_t=t, level=lv,
                     quest_name=q["quest_name"] or name)
            del open_[qid]
    for qid, q in open_.items():
        e = done.get(qid)
        if questsmod.settles_open(e, q["accepted_t"]):
            first = e["t"] if e["t"] is not None and (q["accepted_t"] is None or e["t"] >= q["accepted_t"]) else None
            q.update(status=questsmod.INFERRED, closed_t=first, done_why=e["why"])
    # The time: one sweep over the timeline, quests opened as their accept passes.
    timed = sorted((q for q in rows if q["accepted_t"] is not None), key=lambda q: q["accepted_t"])
    for q in timed:
        q["open_online_s"] = q["quest_s"] = 0.0
    active: list[dict] = []
    i = 0
    for t0, dur in db.execute("SELECT t0, dur_s FROM timeline ORDER BY t0"):
        while i < len(timed) and timed[i]["accepted_t"] <= t0:
            active.append(timed[i])
            i += 1
        active = [q for q in active if tb.within(t0, q["accepted_t"], q["closed_t"])]
        if active and dur:
            share = dur / len(active)
            for q in active:
                q["open_online_s"] += dur
                q["quest_s"] += share
    out = []
    for n, q in enumerate(rows, 1):
        a, c = q["accepted_t"], q["closed_t"]
        out.append((n, q["quest_id"], q["quest_name"], q["status"], a, c, _iso(a, B.TZ) if a else None,
                    _iso(c, B.TZ) if c else None, q["level_accepted"], q["level"], q["zone"], q["xp"],
                    q["money_copper"], (c - a) if a is not None and c is not None else None,
                    q.get("open_online_s"), q.get("quest_s"), q.get("done_why")))
    db.executemany("INSERT INTO quests VALUES (" + ",".join("?" * 17) + ",NULL,NULL)", out)
    # The dungeon a quest belongs to, and the trip its hand-in counted toward.
    # Each quest's two lookups by an index for the update only: without one
    # each scanned every record, quests x records (2.9 s of 41 for a first
    # character_summary on the owner's history, sam-dumont/wow-mcp#752). Dropped after, so the
    # copy's schema is unchanged.
    db.execute("CREATE INDEX quests_lookup ON records (quest_id, kind, t)")
    db.execute("UPDATE quests SET dungeon_id = (SELECT MAX(r.dungeon_quest) FROM records r WHERE r.quest_id = "
               "quests.quest_id), trip_id = (SELECT MAX(r.trip_quest_id) FROM records r WHERE r.kind = 'turnin' "
               "AND r.quest_id = quests.quest_id AND r.t = quests.closed_t)")
    db.execute("DROP INDEX quests_lookup")


def _trainer_prices(db, rows, cls: str | None) -> None:
    """trainer_prices: what this character's own trainer window asked, per
    spell. ForeverDB's table of the character's class (shipper
    extract_trainer_prices, feed wow-foreverdb kind trainer_prices: [[spell,
    copper]]) and the Recorder's trainer record (`services`:
    "spell:cost:level:state;..."; empty on every record up to Recorder
    0.4.3.1, which reads the list before the game has loaded it). 0 is a
    price the addon could not read, never free.

    ForeverDB keeps one table per account and class: a save counts as this
    character's own window only when the Recorder saw it at one of its
    class's trainers since its previous save (or before the first). A save
    that changed with no such visit is another character's of the class
    (its reputation discount, not this one's), and is left out."""
    mine = {int(t["npc"]) for t in ((classguide.reference().get("classes") or {}).get(str(cls or "").upper())
                                    or {}).get("trainers") or [] if t.get("npc")}
    visits = [t for t, npc in db.execute("SELECT t, npc_id FROM records WHERE kind = 'trainer' ORDER BY t")
              if npc in mine]
    seen, before = [], None
    for r in rows:
        if (r.get("feed") == "wow-foreverdb" and r.get("kind") == "trainer_prices" and cls
                and str(r.get("price_class") or "").upper() == str(cls).upper()):
            own = any((before is None or v > before) and v <= event_seconds(r) for v in visits)
            before = event_seconds(r)
            if own:
                seen += [(event_seconds(r), _int(e[0]), _int(e[1]), "foreverdb") for e in _json_list(r.get("prices"))
                         if isinstance(e, list) and len(e) == 2]
    for t, x in db.execute("SELECT t, extra FROM records WHERE kind = 'trainer' ORDER BY t"):
        for part in _ids(_extra(x).get("services")):
            f = part.split(":")
            if len(f) >= 4 and f[0].isdigit() and f[1].isdigit():
                seen.append((t, int(f[0]), int(f[1]), "recorder"))
    out, last = [], {}
    for t, spell, copper, source in sorted((o for o in seen if o[1] and o[2] and o[1] > 0 and o[2] > 0),
                                           key=lambda o: (o[0], o[3], o[1])):
        if last.get((spell, source)) != copper:
            last[(spell, source)] = copper
            out.append([t, _iso(t, B.TZ), spell, copper, source, 0])
    newest = {}
    for row in out:
        newest[row[2]] = row
    for row in newest.values():
        row[5] = 1
    db.executemany("INSERT INTO trainer_prices VALUES (?,?,?,?,?,?)", out)


def _who(rows, rec) -> dict:
    """The character's class, race and side: its latest Recorder session
    record. A character the recorder never saw (its folder, Syndicator,
    Polestar's alts only) still has them in its snapshots and gear sheet:
    without them the dungeons list mixed both sides' cities, and the route
    planner's time per level fell back to the median over classes."""
    who = next((r for r in reversed(rec) if r.get("kind") == "session"), {})
    if all(who.get(k) for k in ("class", "race", "faction")):
        return who
    known = sorted((r for r in rows if r.get("feed") in ("wow-character", "wow-gear") and r.get("kind") != "played"),
                   key=lambda r: str(r.get("_time") or ""))
    for k in ("class", "race", "faction"):
        if not who.get(k):
            who = {**who, k: next((r[k] for r in reversed(known) if r.get(k)), None)}
    return who
