"""The fields the Recorder's records carry in `extra` (the 0.7.0 data
slice), each its own table: wanted loot, reputations, quest offers and
rewards, spells known and cast, Altoholic's reputations, the character's
stats, the quest kill pace.
"""

from __future__ import annotations

import bisect
import json

import wow_forever_coach.analysis.prep.base as B
from wow_forever_coach import (
    forever,
)
from wow_forever_coach.analysis.prep.base import _flt, _int, _iso, _json_list, _median
from wow_forever_coach.stores import (
    SESSION_GAP_S,
    event_seconds,
)

# ---------------------------------------------------------------- the fields
# already sent: the Recorder's own records, parsed out of records.extra (the
# 0.7.0 data slice). Each reads the records table, so a kind the shipper
# never sent leaves its table empty.

# A quest's progress record this soon after a loot counts the looted item.
WANTED_PROGRESS_S = 3
# The raids whose door needs a quest chain, by its last quest per side
# (forever-db; KB raids-endgame: only Onyxia's Lair, the Drakefire Amulet).
ATTUNEMENTS = {"Onyxia's Lair": {"Alliance": 6502, "Horde": 6602}}


def _extra(v) -> dict:
    try:
        d = json.loads(v) if v else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _ids(v) -> list[str]:
    """A Recorder list field ("12;34" or "12:1;34:2") as its parts."""
    return [p for p in str(v if v is not None else "").split(";") if p]


def _of(db, kind: str, cols: str = "rec_id, t, time_local, session_id, level, zone, subzone, npc_id, quest_id, "
        "item_id, spell_id, npc_kind, extra"):
    return db.execute(f"SELECT {cols} FROM records WHERE kind = ? ORDER BY rec_id", (kind,)).fetchall()


def _loot_wanted(db) -> None:
    """loot_items.wanted_quest_id. A loot record's `wanted` lists every
    unfinished item objective in the log as quest:objective, not which item
    is for which quest. An item counts for a quest when one of these says so:
    the quest's objective names the item (objectives record, against the
    loot's item names or forever-db's), or a one-item loot is followed within
    WANTED_PROGRESS_S, in the same session, by that objective's progress
    record. A looted item gets the quest when exactly one of its loot's
    wanted quests fits."""
    objs: dict[int, list[tuple[str, str]]] = {}  # quest -> [(type, item name)] by objective index
    for *_, q, _i, _s, _k, extra in _of(db, "objectives"):
        if q is not None:
            objs[q] = [(f[0], f[2]) for f in ((o.split(":", 2) + ["", ""])[:3]
                                              for o in _ids(_extra(extra).get("objectives")))]

    def objective(key: str) -> tuple[str, str] | None:
        """(type, item name) of quest:objective, None when it can't be an
        item objective (malformed, or the quest's own list says otherwise).
        Without an objectives record, `wanted` holds item objectives only."""
        q, _, oi = key.partition(":")
        if not (q.isdigit() and oi.isdigit()):
            return None
        listed = objs.get(int(q))
        if listed is None:
            return ("item", "")
        if not 0 < int(oi) <= len(listed) or listed[int(oi) - 1][0] != "item":
            return None
        return listed[int(oi) - 1]

    progress: dict[int, list[tuple[float, str]]] = {}
    for _r, t, _tl, sid, _lv, _z, _sz, _n, q, _i, _sp, _k, extra in _of(db, "progress"):
        if q is not None:
            key = f"{q}:{_int(_extra(extra).get('objective'))}"
            progress.setdefault(sid, []).append((t, key))
    item_quests: dict[int, set[int]] = {}
    loots: dict[int, set[int]] = {}
    for rec_id, t, _tl, s, *_, extra in _of(db, "loot"):
        e = _extra(extra)
        wanted = {w for w in _ids(e.get("wanted")) if objective(w)}
        items = {int(a) for a, _, _ in (p.partition(":") for p in _ids(e.get("items"))) if a.isdigit()}
        if not wanted or not items:
            continue
        loots[rec_id] = {int(w.partition(":")[0]) for w in wanted}
        names = _extra(e.get("item_names")) if isinstance(e.get("item_names"), str) else {}
        for w in wanted:
            name = objective(w)[1].strip()
            for iid in items:
                if name and name == (names.get(str(iid)) or forever.item_name(iid) or "").strip():
                    item_quests.setdefault(iid, set()).add(int(w.partition(":")[0]))
        if len(items) == 1:
            for pt, key in progress.get(s, ()):
                if t <= pt <= t + WANTED_PROGRESS_S and key in wanted:
                    item_quests.setdefault(next(iter(items)), set()).add(int(key.partition(":")[0]))
    if not item_quests:
        return
    upd = []
    for rowid, rec_id, iid in db.execute("SELECT rowid, rec_id, item_id FROM loot_items"):
        if iid in item_quests and rec_id in loots:
            fit = item_quests[iid] & loots[rec_id]
            if len(fit) == 1:
                upd.append((next(iter(fit)), rowid))
    db.executemany("UPDATE loot_items SET wanted_quest_id = ? WHERE rowid = ?", upd)


def _reps(db) -> None:
    out = []
    for rec_id, t, tl, s, lv, z, *_, extra in _of(db, "rep"):
        e = _extra(extra)
        fid = _int(e.get("faction_id"))
        if fid is not None:
            out.append((rec_id, t, tl, s, lv, z, fid, _int(e.get("reaction")), _int(e.get("standing")),
                        _int(e.get("rep_gained")), "recorder"))
    db.executemany("INSERT INTO reps VALUES (?,?,?,?,?,?,?,?,?,?,?)", out)


OFFER_STATES = (("quests_available", "available"), ("quests_active", "active"), ("quests_done", "done"),
                ("quests_not_offered", "not_offered"))


def _offers(db) -> None:
    out = []
    for rec_id, t, tl, _s, lv, z, sz, npc, _q, _i, _sp, nk, extra in _of(db, "offer"):
        e = _extra(extra)
        for field, state in OFFER_STATES:
            for q in _ids(e.get(field)):
                if _int(q) is not None:
                    out.append((rec_id, t, tl, lv, z, sz, nk, npc, _int(q), state))
    db.executemany("INSERT INTO offers VALUES (?,?,?,?,?,?,?,?,?,?)", out)


def _quest_text(db) -> None:
    out: dict[int, tuple] = {}
    for _r, t, *_, q, _i, _sp, _k, extra in _of(db, "text"):
        e = _extra(extra)
        if q is not None and q not in out and any(e.get(k) for k in ("title", "objective", "text")):
            out[q] = (q, t, e.get("title"), e.get("objective"), e.get("text"))
    db.executemany("INSERT INTO quest_text VALUES (?,?,?,?,?)", list(out.values()))


def _quest_rewards(db) -> None:
    offered: dict[int, list[tuple]] = {}
    for *_, q, _i, _sp, _k, extra in _of(db, "accept"):
        e = _extra(extra)
        got = [(int(a), _int(b) or 1, kind) for field, kind in (("choices", "choice"), ("items", "reward"))
               for a, _, b in (p.partition(":") for p in _ids(e.get(field))) if a.isdigit()]
        if q is not None and got:
            offered[q] = got  # the newest accept's list
    picked = {q: i for *_, q, i, _sp, _k, _e in _of(db, "turnin") if q is not None}
    out = []
    for q, items in sorted(offered.items()):
        done = q in picked
        for iid, n, kind in items:
            chosen = None
            if kind == "choice" and done and picked[q] is not None:
                chosen = 1 if picked[q] == iid else 0
            out.append((q, iid, n, kind, 1 if done else 0, chosen))
    db.executemany("INSERT INTO quest_rewards VALUES (?,?,?,?,?,?)", out)


def _alto(rows, kind: str) -> list[dict]:
    """Altoholic's events of one kind (the shipper's wow-altoholic feed), oldest first."""
    return [r for r in rows if r.get("feed") == "wow-altoholic" and r.get("kind") == kind]


def _level_then(db, t: float):
    """The character's level at t: the newest record at or before it, else the first after."""
    row = (db.execute("SELECT level FROM records WHERE level IS NOT NULL AND t <= ? ORDER BY t DESC LIMIT 1",
                      (t,)).fetchone()
           or db.execute("SELECT level FROM snapshots WHERE level IS NOT NULL AND t <= ? ORDER BY t DESC LIMIT 1",
                         (t,)).fetchone())
    return row[0] if row else None


def _spells_known(db, rows=()) -> None:
    """The Recorder's learn records, then Altoholic's newest spellbook: every
    spell it lists known that the Recorder didn't see learned (learned
    before it, or with it off), and every spell it lists for a later level
    (known 0, available_level the level the game gives)."""
    out: dict[int, tuple] = {}
    for _r, t, tl, _s, lv, z, _sz, _n, _q, _i, sp, _k, _e in _of(db, "learn"):
        if sp is not None and sp not in out:
            out[sp] = (sp, t, tl, lv, z, "learn", 1, None)
    book = _alto(rows, "spells")
    if book:
        r = book[-1]
        for pair in _json_list(r.get("spells")):
            if not isinstance(pair, list) or len(pair) != 2:
                continue
            sp, lvl = _int(pair[0]), _int(pair[1])
            if sp is None or lvl is None or sp in out:
                continue
            t = event_seconds(r)
            out[sp] = (sp, t, _iso(t, B.TZ), None, None, "altoholic", 1 if lvl == 0 else 0, lvl or None)
    db.executemany("INSERT INTO spells_known VALUES (?,?,?,?,?,?,?,?)", list(out.values()))


def _spells_cast(db) -> None:
    """The combat log's word on the spellbook, after the Recorder's and
    Altoholic's: a spell the player cast in a logged fight is a spell it
    knows (a cast of a rank is that rank learned). Every spell id
    fight_spells holds a cast of by the player goes into spells_known as
    source combatlog, dated at the first fight that cast it, unless a source
    before it already lists it known. A spell Altoholic's spellbook listed
    for a later level and a fight after that save cast: known since. An
    item's or a racial's spell comes along; the class's ranks are picked by
    id (sem_class_spells). A rank never cast in a logged fight stays as it
    was: not here."""
    rows = db.execute(
        "SELECT s.spell_id, f.t, f.time_local, f.level, f.zone FROM (SELECT spell_id, MIN(fight_t) AS t "
        "FROM fight_spells WHERE by = 'player' AND casts > 0 AND spell_id > 0 GROUP BY spell_id) s "
        "JOIN fights f ON f.t = s.t LEFT JOIN spells_known k ON k.spell_id = s.spell_id "
        "WHERE k.spell_id IS NULL OR (k.known = 0 AND k.t < s.t) ORDER BY s.spell_id").fetchall()
    db.executemany("INSERT OR REPLACE INTO spells_known VALUES (?,?,?,?,?,'combatlog',1,NULL)", rows)


def _altoholic_reps(db, rows) -> None:
    """Altoholic's reputation snapshots into reps (source altoholic): a row
    for a faction the first time a snapshot lists it and each time its
    points move. rep_gained is the move since the faction's previous
    snapshot, NULL for its first, and NULL when the Recorder saw the faction
    change in between (its own rows already count those points)."""
    last: dict[int, tuple] = {}
    out = []
    for r in _alto(rows, "reps"):
        t = event_seconds(r)
        for f in _json_list(r.get("factions")):
            if not isinstance(f, list) or len(f) != 3:
                continue
            fid, reaction, pts = (_int(x) for x in f)
            if fid is None or reaction is None or pts is None:
                continue
            prev = last.get(fid)
            if prev is not None and prev[1] == pts:
                continue
            gained = None
            if prev is not None and not db.execute(
                    "SELECT 1 FROM reps WHERE source = 'recorder' AND faction_id = ? AND t > ? AND t <= ? LIMIT 1",
                    (fid, prev[0], t)).fetchone():
                gained = pts - prev[1]
            last[fid] = (t, pts)
            out.append((None, t, _iso(t, B.TZ), None, _level_then(db, t), None, fid, reaction, pts, gained,
                        "altoholic"))
    db.executemany("INSERT INTO reps VALUES (?,?,?,?,?,?,?,?,?,?,?)", out)


CHAR_STATS = ("health_max", "power_type", "power_max", "strength", "agility", "stamina", "intellect", "armor",
              "melee_dmg_min", "melee_dmg_max", "melee_speed", "melee_ap", "melee_hit_rating", "melee_crit_pct",
              "expertise", "ranged_dmg_min", "ranged_dmg_max", "ranged_speed", "ranged_ap", "ranged_hit_rating",
              "ranged_crit_pct", "spell_bonus_dmg", "spell_bonus_heal", "spell_hit_rating", "spell_crit_pct",
              "spell_haste_rating", "mp5", "dodge_pct", "parry_pct", "block_pct", "resilience",
              "honorable_kills", "dishonorable_kills")
_REAL_STATS = {"melee_speed", "melee_crit_pct", "ranged_speed", "ranged_crit_pct", "spell_crit_pct", "dodge_pct",
               "parry_pct", "block_pct"}


def _char_stats(db, rows) -> None:
    """Altoholic's character sheet stats, one row per save that changed them."""
    out = []
    for r in _alto(rows, "stats"):
        vals = [(_flt(r.get(k)) if k in _REAL_STATS else _int(r.get(k))) for k in CHAR_STATS]
        t = event_seconds(r)
        out.append((t, _iso(t, B.TZ), _level_then(db, t), *vals, "altoholic"))
    db.executemany(f"INSERT INTO char_stats VALUES ({','.join('?' * (len(CHAR_STATS) + 4))})", out)


# A quest-kill pace sample is clamped to 3-120 s by the addon, so 120 is "two
# minutes or more": censored, left out of the median and counted (`capped`).
PACE_CAP_S = 120


def _quest_kill_pace(db, rows) -> None:
    """ForeverDB's planner calibration: one row per snapshot and band
    (shipper extract_quest_kill_pace, feed wow-foreverdb kind
    quest_kill_pace; kind kill_speed from the shippers of 0.13.5, the same
    content under the same id after its prefix, so a save sent under both
    counts once; the same content at another time is another observation,
    stores.record_id)."""
    out, seen = [], set()
    for r in rows:
        if r.get("feed") != "wow-foreverdb" or r.get("kind") not in ("quest_kill_pace", "kill_speed"):
            continue
        key = (str(r.get("source_id") or "").partition(":")[2] or id(r), r.get("_time"))
        if key in seen:
            continue
        seen.add(key)
        level = _int(r.get("level"))
        for e in _json_list(r.get("ks_bands")):
            if not (isinstance(e, list) and len(e) == 4 and str(e[0]).isdigit()):
                continue
            band = int(e[0])
            kill, item, obj = ([x for x in (_flt(v) for v in (lst if isinstance(lst, list) else [])) if x is not None]
                               for lst in e[1:])
            if not (kill or item or obj):
                continue
            free = [x for x in kill if x < PACE_CAP_S]
            out.append((event_seconds(r), _iso(event_seconds(r), B.TZ), level, band, band * 5, band * 5 + 4,
                        None if level is None else int(band * 5 <= level <= band * 5 + 4), len(kill),
                        len(kill) - len(free), _median(free), _median(free),
                        (sum(free) / len(free)) if free else None, kill[-1] if kill else None,
                        json.dumps(kill), _median(item), _median(obj), "foreverdb"))
    db.executemany(f"INSERT INTO quest_kill_pace VALUES ({','.join('?' * 17)})", out)


def _at_lookups(db):
    """(_level_then, _session_at) for many times over tables that don't
    change meanwhile: each read once, in the order their index walks them
    (time, then rowid), and searched; the same rows the two reads pick
    (the newest at or before t, the last of a tie). _fights asked both once
    per fight: fights x 2 reads, 1.4 s on a 703,150-event history."""
    lv = db.execute("SELECT t, level FROM records WHERE level IS NOT NULL AND t IS NOT NULL "
                    "ORDER BY t, rec_id").fetchall()
    lv_t = [r[0] for r in lv]
    ss = db.execute("SELECT start_t, session_id, end_t FROM sessions WHERE start_t IS NOT NULL "
                    "ORDER BY start_t, session_id").fetchall()
    ss_t = [r[0] for r in ss]

    def level_then(t: float):
        i = bisect.bisect_right(lv_t, t) - 1
        return lv[i][1] if i >= 0 else _level_then(db, t)  # none: the snapshots, as _level_then reads them

    def session_at(t: float):
        i = bisect.bisect_right(ss_t, t) - 1
        if i < 0:
            return None
        return ss[i][1] if t <= ss[i][2] + SESSION_GAP_S else None

    return level_then, session_at


def _session_at(db, t: float):
    """The login span around t: the newest one started at or before it that
    hadn't ended more than the session gap before (a fight's first hit can
    come before the Recorder's next record)."""
    row = db.execute("SELECT session_id, end_t FROM sessions WHERE start_t <= ? ORDER BY start_t DESC LIMIT 1",
                     (t,)).fetchone()
    return row[0] if row and t <= row[1] + SESSION_GAP_S else None


# A fight event with the reader's detail (shipper FIGHT_READER 2 and later) always carries `absorbed`.
# A killed creature is the Recorder's kill record of the same npc nearest its
# death in the log, within these seconds. On the owner's two logged sessions
# (2026-11-28 and 29) 80 of 80 kills matched, the record 1.9 s before to 0.6 s
# after the log's UNIT_DIED (1.3 s before on average).
KILL_JOIN_S = 5.0
# The Recorder's classification of a unit, as the rank the tables use.
RANKS = {"n": "normal", "normal": "normal", "trivial": "normal", "minus": "normal", "e": "elite", "elite": "elite",
         "r": "rare", "rare": "rare", "R": "rare elite", "rareelite": "rare elite", "b": "boss", "worldboss": "boss"}
# A creature with no rank from the game or forever-db: an elite when its max
# health is this many times the typical normal creature's of its level (the
# median of at least HP_TYPICAL_MIN creatures fought outside instances). On
# the owner's two logged sessions 81 creatures sat at 1.0 to 1.4 times their
# level's median and one, an elite by forever-db, at 3.0: nothing between.
ELITE_HP_RATIO = 2.0
HP_TYPICAL_MIN = 3


def superseded(rows: list[dict]) -> list[dict]:
    """The wow-fight rows less the ones a newer reader's fight holds. The
    shipper's reader 3 keeps a fight open while its units still act on each
    other, so a pull reader 2 cut in two comes again as one fight under the
    first half's id (the same start, a higher rev: dedupe keeps it). The
    second half has an id no reader sends again; it is left out here, by
    the rows alone: a fight or lone death whose time lies inside a fight
    of a higher reader (after its start, up to its last damage) was read by
    that reader as part of that fight. The reader is the rev's millions
    (shipper FIGHT_READER * FIGHT_REV). Fights of one reader don't overlap,
    so the one that began last before the row is the only one that can
    hold it."""
    fights = [r for r in rows if r.get("feed") == "wow-fight"]
    spans: dict[int, list[tuple[float, float]]] = {}
    for r in fights:
        dur = _flt(r.get("duration_s"))
        if dur is not None:
            t = event_seconds(r)
            spans.setdefault((_int(r.get("rev")) or 0) // 1_000_000, []).append((t, t + dur))
    for held in spans.values():
        held.sort()

    def inside(r) -> bool:
        reader = (_int(r.get("rev")) or 0) // 1_000_000
        for newer, held in spans.items():
            i = bisect.bisect_left(held, (event_seconds(r),)) - 1
            if newer > reader and i >= 0 and held[i][1] + 0.0005 >= event_seconds(r):
                return True
        return False

    return [r for r in fights if not inside(r)] if len(spans) > 1 else fights
