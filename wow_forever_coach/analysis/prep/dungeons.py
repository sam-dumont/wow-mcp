"""Dungeons and their keys: lockouts (recorded and estimated), flight
nodes, achievements and attunement chains, who was online, and the
dungeon trips with their quests.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import wow_forever_coach.analysis.prep.base as B
from wow_forever_coach import (
    dungeonquests,
    forever,
)
from wow_forever_coach import timebounds as tb
from wow_forever_coach.analysis.prep.advice import slug
from wow_forever_coach.analysis.prep.base import TRIP_GAP_S, _flt, _int, _iso, _json_list, _local, _on
from wow_forever_coach.analysis.prep.fields import ATTUNEMENTS, _alto, _extra, _ids, _of
from wow_forever_coach.stores import (
    event_seconds,
)


def _lockouts(db, rows, now: datetime | None) -> None:
    """Altoholic's saved instances, one row per lockout (instance and its
    reset time), as its newest save lists it; active while it hasn't
    expired at build time."""
    now_t = (now or datetime.now(UTC)).timestamp()
    seen: dict[tuple, tuple] = {}
    for r in _alto(rows, "lockouts"):
        day, hour = _int(r.get("weekly_reset_day")), _int(r.get("weekly_reset_hour"))
        for lo in _json_list(r.get("lockouts")):
            if not isinstance(lo, dict):
                continue
            iid, exp = _int(lo.get("instance_id")), _flt(lo.get("expires"))
            if iid is None or exp is None:
                continue
            bosses = [b for b in (lo.get("bosses") or []) if isinstance(b, list) and len(b) == 2]
            seen[(iid, lo.get("instance"), exp)] = (
                lo.get("instance"), iid, _int(lo.get("raid")), _int(lo.get("extended")), event_seconds(r), exp,
                _iso(exp, B.TZ), 1 if exp > now_t else 0, sum(1 for b in bosses if _int(b[1]) == 1), len(bosses),
                json.dumps(bosses, ensure_ascii=False), day, hour, "altoholic")
    if not seen:
        _lockouts_estimated(db, now_t)
        return
    db.executemany(f"INSERT INTO lockouts VALUES ({','.join('?' * 14)})",
                   sorted(seen.values(), key=lambda x: (x[5], x[1])))


# Without Altoholic, a raid boss killed (an encounter record, success 1, raid
# size: five-player dungeons never lock) in the last 7 days stands for a
# lockout: an estimate, since the reset day and the game's own lockout id are
# Altoholic's (DataStore_Agenda) only.
ESTIMATE_LOCKOUT_S = 7 * 86400


def _lockouts_estimated(db, now_t: float) -> None:
    kills: dict[str, dict] = {}
    for _r, t, *_rest, extra in _of(db, "encounter"):
        e = _extra(extra)
        if _on(e.get("success")) != 1 or (_int(e.get("size")) or 0) <= 5:
            continue
        inst = (db.execute("SELECT name FROM dungeon_runs WHERE ? BETWEEN start_t AND COALESCE(left_t, start_t) "
                           "ORDER BY start_t DESC LIMIT 1", (t,)).fetchone()
                or db.execute("SELECT instance FROM timeline WHERE t0 <= ? AND instance IS NOT NULL ORDER BY t0 DESC "
                              "LIMIT 1", (t,)).fetchone() or (None,))[0]
        k = kills.setdefault(inst or "unknown raid", {"t": t, "bosses": set()})
        if t - k["t"] > ESTIMATE_LOCKOUT_S:  # an older week's kills: start again
            k.update(t=t, bosses=set())
        k["t"] = max(k["t"], t)
        k["bosses"].add(_int(e.get("encounter_id")))
    out = [(inst, None, 1, None, k["t"], None, None, 1 if now_t - k["t"] < ESTIMATE_LOCKOUT_S else 0,
            len(k["bosses"]), None, None, None, None, "recorder") for inst, k in sorted(kills.items())]
    db.executemany(f"INSERT INTO lockouts VALUES ({','.join('?' * 14)})", out)


def _flight_nodes(db) -> None:
    first: dict[int, float] = {}
    opened: dict[int, int] = {}
    # The flight map lists the known nodes of the continent it opens on
    # only, so the newest list alone forgot the other continent's (the
    # owner's 9 Eastern Kingdoms nodes read unknown after a Kalimdor map,
    # 2026-11-24). Newest list per continent: a continent's known nodes only
    # grow, so its lists share a node, and two continents' never do. A list
    # replaces every earlier list it shares a node with.
    lists: list[set[int]] = []
    for _r, t, *_, extra in _of(db, "flightmaster"):
        e = _extra(extra)
        known = {n for n in (_int(x) for x in _ids(e.get("known_nodes"))) if n is not None}
        if known:
            lists = [k for k in lists if not k & known] + [known]
        for n in known:
            first.setdefault(n, t)
        at = _int(e.get("taxi_node"))
        if at is not None:
            opened[at] = opened.get(at, 0) + 1
            first.setdefault(at, t)
    flown_from: dict[int, int] = {}
    flown_to: dict[int, int] = {}
    for *_, extra in _of(db, "taxi"):
        e = _extra(extra)
        for key, acc in (("from_node", flown_from), ("to_node", flown_to)):
            n = _int(e.get(key))
            if n is not None:
                acc[n] = acc.get(n, 0) + 1
    newest = set().union(*lists)
    db.executemany("INSERT INTO flight_nodes VALUES (?,?,?,?,?,?,?)",
                   [(n, t, _local(t).isoformat(timespec="seconds"), 1 if n in newest else 0, opened.get(n, 0),
                     flown_from.get(n, 0), flown_to.get(n, 0)) for n, t in sorted(first.items())])


def _achievements(db) -> None:
    out = []
    for rec_id, t, tl, _s, lv, z, *_, extra in _of(db, "achieve"):
        a = _int(_extra(extra).get("achievement_id"))
        if a is not None:
            out.append((rec_id, t, tl, lv, z, a))
    db.executemany("INSERT INTO achievements_seen VALUES (?,?,?,?,?,?)", out)


def _chain(last: int, pre: dict) -> list[tuple[int, list[int]]]:
    """(quest, the quests it needs) for `last` and every quest before it in
    forever-db's prerequisites (`pre`), in an order they can be done: each
    after every quest it needs (then by id)."""
    needs: dict[int, list[int]] = {}
    todo = [last]
    while todo:
        q = todo.pop()
        if q not in needs:
            needs[q] = sorted({int(x) for part in (pre.get(str(q)) or []) for x in part})
            todo += needs[q]
    depth: dict[int, int] = {}
    ready = True
    while ready:  # a cycle in the data leaves its quests unplaced: they go last
        ready = [q for q, n in needs.items() if q not in depth and all(x in depth for x in n)]
        for q in ready:
            depth[q] = 1 + max((depth[x] for x in needs[q]), default=0)
    return [(q, needs[q]) for q in sorted(needs, key=lambda q: (depth.get(q, len(needs)), q))]


def _attunements(db, faction: str | None) -> None:
    """Each raid's attunement chain for the character's side (both when the
    side is unknown), step by step, with what quests_done says is done."""
    pre = forever.data().get("pre") or {}
    done = dict(db.execute("SELECT quest_id, source FROM quests_done").fetchall())
    out = []
    for name, ends in ATTUNEMENTS.items():
        for side, last in ends.items():
            if (faction in ("Alliance", "Horde") and side != faction) or forever.quest(last) is None:
                continue  # the other side's chain, or no forever-db to walk
            for step, (q, needs) in enumerate(_chain(last, pre), 1):
                info = forever.quest(q) or {}
                out.append((name, side, step, q, info.get("name"), info.get("level"), info.get("min_level"),
                            json.dumps(needs), 1 if q in done else 0, done.get(q)))
    db.executemany("INSERT INTO attunement_steps VALUES (?,?,?,?,?,?,?,?,?,?)", out)


def _online(db, t0: float, t1: float) -> float:
    if t1 <= t0:
        return 0.0
    return db.execute("SELECT COALESCE(SUM(MIN(t1, ?) - MAX(t0, ?)), 0) FROM timeline WHERE t1 > ? AND t0 < ?",
                      (t1, t0, t0, t1)).fetchone()[0]


def _online_in(db):
    """_online over the timeline as it stands now, for a step that asks it
    many times: each ask walked the timeline from its first span to the
    window's end, asks x spans (sam-dumont/wow-mcp#752). No span longer than the longest
    reaches the window from before its start less that length, so the sum
    is asked from there: the same spans in the same order (the index on t0),
    the same total to the last bit. One read of the longest span, where the
    whole timeline was read into memory by each of the three steps that ask
    (0.6 s a step on a 703,150-event history)."""
    longest = db.execute("SELECT MAX(t1 - t0) FROM timeline WHERE t0 IS NOT NULL AND t1 IS NOT NULL").fetchone()[0]

    def online(t0: float, t1: float) -> float:
        if t1 <= t0:
            return 0.0
        # A second under the bound: t1 - t0 rounds, and a span cut off would change the sum.
        since = t0 - longest - 1 if longest is not None else t1
        return db.execute("SELECT COALESCE(SUM(MIN(t1, ?) - MAX(t0, ?)), 0) FROM timeline "
                          "WHERE t1 > ? AND t0 < ? AND t0 >= ?", (t1, t0, t0, t1, since)).fetchone()[0]

    return online


def _dungeon_trips(db, rows) -> None:
    """dungeon_trips: one row per dungeon run, widened to the Polestar lookup
    guides' pickup and hand-in steps around it. Observable facts only.

    A dungeon quest's hand-in (wow_forever_coach.dungeonquests: the quest belongs to
    the dungeon in Forever's data) counts toward the nearest run of that
    dungeon before it, within a day, wherever it was made: City of
    Dalaran's at the Silverpine grate, the Deadmines' in Westfall. The trip's
    end follows such a hand-in when it chains (TRIP_GAP_S) and comes before
    the next run; a later one adds its XP only (`xp_quests_outside`). The
    records carry the trip (`trip_quest_id`) so a zone's quest XP can leave
    it out."""
    online = _online_in(db)
    runs = db.execute("SELECT name, dungeon_id, level, start_t, COALESCE(left_t, start_t + COALESCE(seconds, 0)), "
                      "xp FROM dungeon_runs ORDER BY start_t").fetchall()
    _dungeon_quest_marks(db)
    if not runs:
        return
    # Only guide steps and quest activity contribute below. A dungeon can
    # own a later hand-in, so select by kind across the whole history.
    recs = db.execute("SELECT rec_id, t, kind, guide, step, quest_id, xp_reward, item_id, money_copper, reason "
                      "FROM records WHERE kind IN ('step', 'accept', 'progress', 'complete', 'objectives', 'turnin') "
                      "ORDER BY t, rec_id").fetchall()
    steps = [(r[1], r[3], r[4], r[9]) for r in recs if r[2] == "step" and r[3]]
    snaps = sorted((event_seconds(r), _int(r.get("money_copper"))) for r in rows
                   if r.get("feed") == "wow-character" and _int(r.get("money_copper")) is not None)
    worn = {r[0] for r in db.execute("SELECT item_id FROM gear WHERE item_id IS NOT NULL")}
    accepts: dict[int, list[float]] = {}
    for _, t, kind, _, _, qid, *_ in recs:
        if kind == "accept" and qid is not None:
            accepts.setdefault(qid, []).append(t)
    # Which run each dungeon quest's hand-in counts toward, decided once for
    # every run: a hand-in belongs to one trip only.
    owner = dungeonquests.attribute(
        [(i, did, r0, r1) for i, (_, did, _, r0, r1, _) in enumerate(runs)],
        [(r[0], r[1], r[5]) for r in recs if r[2] == "turnin" and r[5] is not None
         and dungeonquests.dungeons_of(r[5])], accepts)

    def chain(ts: list[float], anchor: float, backwards: bool) -> list[float]:
        out, edge = [], anchor
        for t in sorted(ts, reverse=backwards):
            if abs(t - edge) > TRIP_GAP_S:
                break
            out.append(t)
            edge = t
        return sorted(out)

    # The AFK time asked below per trip: an interval reaching into the trip
    # began less than the longest interval before its start, so the index
    # range starts there instead of at the first one (the trips x timeline
    # scan was 0.8 s of the 703,150-event rebuild). The same rows in the
    # same order: the same sum.
    longest = db.execute("SELECT MAX(t1 - t0) FROM timeline WHERE afk = 1").fetchone()[0] or 0.0
    trips, counted = [], {}
    for i, (name, did, lv, r0, r1, xp_in) in enumerate(runs):
        s = slug(name)
        prev_end = max((x[4] for x in runs[:i] if slug(x[0]) == s), default=float("-inf"))
        next_start = min((x[3] for x in runs[i + 1:]), default=float("inf"))
        # A pickup up to the entry, the entry's second included; a hand-in from
        # the exit up to the next run, [r1, next_start): a step on an edge
        # belongs to one trip only.
        pick_t = chain([t for t, g, *_ in steps if g == f"lookup/pickup/{s}" and prev_end < t <= r0], r0, True)
        hand_t = chain([t for t, g, *_ in steps
                        if g == f"lookup/handin/{s}" and tb.within(t, r1, next_start)], r1, False)
        start = pick_t[0] if pick_t else r0
        end = hand_t[-1] if hand_t else r1
        # The dungeon quests handed in after the run that count toward it: the
        # trip runs on to them while they chain and come before the next run.
        mine = sorted((t, rid) for rid, t, kind, *_ in recs if owner.get(rid) == i)
        end = max([end, *chain([t for t, _ in mine if t > end and t < next_start], end, False)])
        used = [f"{g}#{st if st is not None else ''}" for t, g, st, _ in steps
                if g in (f"lookup/pickup/{s}", f"lookup/handin/{s}") and start <= t <= end]
        # The trip's quests: worked on inside (objective progress, completion,
        # a hand-in), or accepted as a pickup guide step advanced (within 3 s),
        # and the dungeon quests whose hand-in counts toward this run.
        auto_t = [t for t, g, st, why in steps if g == f"lookup/pickup/{s}" and why in ("auto", "done")
                  and start <= t <= r0]
        qset = set()
        for _, t, kind, _, _, qid, *_ in recs:
            if qid is not None and ((r0 <= t <= r1 and kind in ("progress", "complete", "objectives", "turnin"))
                                    or (kind == "accept" and start <= t <= r0
                                        and any(0 <= a - t <= 3 for a in auto_t))):
                qset.add(qid)
        rewards, money, xp_q, xp_q_inside, handed = [], 0, 0, 0, set()
        xp_out, n_out = 0, 0
        acc_last = hand_first = None
        for rid, t, kind, _, _, qid, xpr, iid, cop, _ in recs:
            if kind == "turnin" and rid in owner:
                ours = owner[rid] == i  # a dungeon quest: the attribution alone decides
            else:
                ours = qid in qset and start <= t <= end
            if not ours:
                continue
            if kind == "accept" and t <= r0 and start <= t:
                acc_last = t
            elif kind == "turnin" and qid not in handed:
                qset.add(qid)
                handed.add(qid)
                counted[rid] = i + 1
                xp_q += xpr or 0
                if r0 <= t < r1:  # one at the exit's second is the hand-in after, as below
                    xp_q_inside += xpr or 0
                elif rid in owner:
                    xp_out += xpr or 0
                    n_out += 1
                money += cop or 0
                if iid:
                    rewards.append(iid)
                if t >= r1 and t <= end and hand_first is None:
                    hand_first = t
        pick_end = min(acc_last if acc_last is not None else (pick_t[-1] if pick_t else start), r0)
        back_end = hand_first if hand_first is not None else (hand_t[0] if hand_t else r1)
        back_end = max(back_end, r1)
        # Which legs the records saw, one by one (an outside review, again:
        # an unseen leg read as 0 s, and the planner took that 0 as his
        # time). The pickup and the walk there: only when pickup steps open
        # the trip; logged at the door, the trip starts at the entry and
        # neither was seen. The walk back: only when a hand-in follows the
        # run inside the trip. The hand-ins: that, and none of the trip's
        # hand-ins came after its end (City of Dalaran's handed in at the
        # grate hours later: its XP counts here, its time was never seen).
        seen_out = bool(pick_t)
        seen_back = hand_first is not None or bool(hand_t)
        late = any(owner.get(rid) == i and t > end for rid, t, kind, *_ in recs if kind == "turnin")
        seen_hand = seen_back and not late
        loot = db.execute("SELECT item_id, SUM(count) FROM loot_items WHERE t >= ? AND t <= ? GROUP BY item_id "
                          "ORDER BY item_id", (r0, r1)).fetchall()
        xk = db.execute("SELECT COALESCE(SUM(xp_reward), 0) FROM records WHERE kind = 'kill' AND t >= ? AND t <= ?",
                        (r0, r1)).fetchone()[0]
        # Polestar's run XP is the bar's gain inside, so a quest handed in to
        # an NPC inside the instance (Blackfathom Deeps' In Search of
        # Thaelrid) is in it too. That XP is the trip's quest XP (xp_quests):
        # counted in both, the run read as kill XP it never paid.
        xp_kills = None if xp_in is None else max(0, xp_in - xp_q_inside)
        afk = db.execute("SELECT COALESCE(SUM(MIN(t1, ?) - MAX(t0, ?)), 0) FROM timeline WHERE afk = 1 AND "
                         "t1 > ? AND t0 < ? AND t0 >= ?", (end, start, start, end, start - longest - 1)).fetchone()[0]
        lvs = db.execute("SELECT level FROM records WHERE t <= ? AND level IS NOT NULL ORDER BY t DESC LIMIT 1",
                         (start,)).fetchone()
        before = [m for t, m in snaps if t <= start]
        after = [m for t, m in snaps if t >= end]
        items = [x[0] for x in loot] + rewards
        trips.append((i + 1, name, did, lvs[0] if lvs else lv, start, end,
                      _local(start).isoformat(timespec="seconds"), _local(end).isoformat(timespec="seconds"),
                      "guides" if pick_t or hand_t else "instance",
                      online(start, pick_end) if seen_out else None,
                      online(pick_end, r0) if seen_out else None, online(r0, r1),
                      online(r1, back_end) if seen_back else None,
                      online(back_end, end) if seen_hand else None, online(start, end),
                      afk, xk, xp_kills, xp_q,
                      json.dumps(sorted(qset)), len(handed), json.dumps([list(x) for x in loot]),
                      sum(x[1] for x in loot), json.dumps(rewards),
                      json.dumps(sorted({x for x in items if x in worn})), money,
                      before[-1] if before else None, after[0] if after else None, json.dumps(used), n_out, xp_out))
    db.executemany("INSERT INTO dungeon_trips VALUES (" + ",".join("?" * 31) + ")", trips)
    for x in trips:
        db.execute("UPDATE records SET dungeon_trip_id = ? WHERE t >= ? AND t <= ?", (x[0], x[4], x[5]))
        db.execute("UPDATE timeline SET dungeon_trip_id = ? WHERE t0 >= ? AND t0 < ?", (x[0], x[4], x[5]))
    db.executemany("UPDATE records SET trip_quest_id = ? WHERE rec_id = ?", [(v, k) for k, v in counted.items()])


def _dungeon_quest_marks(db) -> None:
    """records.dungeon_quest: the dungeon (instance map) a quest record's
    quest belongs to (wow_forever_coach.dungeonquests), NULL for any other."""
    ids = [r[0] for r in db.execute("SELECT DISTINCT quest_id FROM records WHERE quest_id IS NOT NULL")]
    marks = [(q, ms[0]) for q in ids for ms in [dungeonquests.dungeons_of(q)] if ms]
    if not marks:
        return
    # One pass over the records, where an update per quest scanned them all
    # (no index on quest_id): quests x records, 0.5 s on 703,150 events.
    db.execute("CREATE TEMP TABLE dungeon_quest_of (quest_id INTEGER PRIMARY KEY, dungeon INTEGER)")
    try:
        db.executemany("INSERT INTO dungeon_quest_of VALUES (?, ?)", marks)
        db.execute("UPDATE records SET dungeon_quest = (SELECT dungeon FROM dungeon_quest_of d WHERE "
                   "d.quest_id = records.quest_id) WHERE quest_id IN (SELECT quest_id FROM dungeon_quest_of)")
    finally:
        db.execute("DROP TABLE temp.dungeon_quest_of")
