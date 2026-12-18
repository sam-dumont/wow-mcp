"""The quests tool: where a quest is picked up, handed in and worked, with
coordinates (wowstats.questplaces, data/quest-places.json.gz from forever-db
and Polestar's guides). Searches by name or id, zone, the character's last
position, its quest log and a level range, one zone or several; up to 20 quests a page.

Reference data alone answers a name, id, zone or level search. The
character is read (the planner's inputs, kept two minutes: wowstats.plan)
only for `near`, `open`, or a `char` named: its side, level, last position,
open quests and the quests it has done.
"""

from __future__ import annotations

import wowstats.mcp.common as C
import wowstats.mcp.reads as R
from wowstats import favor, forever, questrep, state
from wowstats import questplaces as QP
from wowstats.mcp.store import SourceError, parse_t

MAX = 20

NOTE = ("Coordinates are the zone map's x, y in percent (the game's map, /way in a map addon). `spawns`: how many "
        "spawn points the target has (the points listed are a deduped sample). via guide: the point Polestar's "
        "guides send the player to. An item objective lists its top sources with the drop chance in percent.")


REP_NOTE = ("may_need_rep: the giver belongs to that reputation (forever-db), or the Recorder saw the quest or "
            "its giver's hand-ins pay it (`source`: observed in game), so the game may hide the quest until the "
            "standing is high enough (a hint: no source we have holds the requirement, and the ranking ignores it). "
            "`observed`: the Recorder saw another reputation than forever-db's; both are said. "
            "Left out once the character is Friendly or better there.")
FRIENDLY = state.STANDINGS["friendly"]


def _standings(ctx: C.Ctx, char: str) -> dict[str, str] | None:
    """{faction name lowercased: standing} from the character's state block, None when no reputation is read."""
    import wowstats.mcp.tools as T  # noqa: PLC0415 - tools imports this module

    reps = (T.state_for(ctx, char) or {}).get("reputations") or {}
    got = reps.get("standings") if isinstance(reps, dict) else None
    return {str(s.get("faction") or "").lower(): s.get("standing") for s in got} if got else None


def _name(fid: int) -> str:
    return (forever.faction(fid) or {}).get("name") or f"faction {fid}"


def _rep_hint(fid: int, standings: dict[str, str] | None, why: str | None = None) -> dict | None:
    """The `may_need_rep` of a faction, None once the character is Friendly or better there."""
    name = _name(fid)
    if standings is None:
        now = "unknown: no reputation read for the character"
    else:
        now = standings.get(name.lower()) or "not met yet"
        if state.STANDINGS.get(str(now).lower(), 0) >= FRIENDLY:
            return None
    return {"faction": name, "why": (why or f"giver belongs to {name}")
            + "; the requirement itself isn't in any source we have", "standing_now": now}


def _observed(ctx: C.Ctx) -> dict:
    """wowstats.questrep's links over every character of the store, worked out once per upload."""
    def read() -> dict:
        try:
            rows = ctx.store.logs(questrep.QUERY)
        except SourceError:
            return {"quest": {}, "npc": {}}
        return questrep.links(rows, QP.rep_factions(), favor.writ_quest_ids(),
                              lambda r: parse_t(r.get("_time")).timestamp() if r.get("_time") else None)
    return R._cached(ctx, (*R._store_key(ctx), "questrep"), read, ttl=6 * 3600)


def _seen(q: int, quest: dict, obs: dict) -> tuple[int, str] | None:
    """(faction, why) the Recorder saw: the quest's own hand-ins first, else its giver's."""
    if (got := obs["quest"].get(q)):
        f, n = got
        return f, f"observed in game: {n} hand-ins of this quest paid {_name(f)}"
    for npc in QP.giver_npcs(quest):
        if (got := obs["npc"].get(npc)):
            f, n = got
            return f, f"observed in game: {n} hand-ins to this giver paid {_name(f)}"
    return None


def _rep_row(q: int, quest: dict, obs: dict, standings: dict[str, str] | None) -> dict | None:
    """forever-db's giver faction first, the observed one second; both when they differ."""
    mined, seen = QP.giver_faction(quest), _seen(q, quest, obs)
    hint = _rep_hint(mined, standings) if mined else None
    if seen is None or seen[0] == mined:
        return hint
    other = _rep_hint(seen[0], standings, seen[1])
    if other is not None:
        other["source"] = "observed in game"
    if hint is None or other is None:
        return hint or other
    return {**hint, "observed": other}


def _char_inputs(ctx: C.Ctx, args: dict) -> dict:
    from .plantools import _inputs

    try:
        return _inputs(ctx, args)
    except LookupError as e:
        raise C.ToolError(f"no data for the character yet ({e}): search by quest, zone or level instead") from None


def t_quests(ctx: C.Ctx, args: dict) -> dict:
    if not QP.available():
        return {"available": False, "why": "data/quest-places.json.gz isn't in this install",
                "instead": "kb_lookup quest:<id> has the quest's text without coordinates"}
    near, open_ = C.truthy(args.get("near")), C.truthy(args.get("open"))
    text = (args.get("quest") or "").strip()
    zs = args.get("zones")
    if zs is not None and (not isinstance(zs, list) or not all(isinstance(z, str) for z in zs)):
        raise C.ToolError("zones is a list of zone names, e.g. [\"Westfall\", \"Redridge\"]")
    # One zone or several (#716): each a part of a zone name, in the order asked.
    zones = list(dict.fromkeys(n for z in [args.get("zone") or "", *(zs or [])] if (n := z.strip().lower())))
    lo, hi = args.get("from_level"), args.get("to_level")
    if not (text or zones or near or open_ or lo is not None or hi is not None):
        open_ = True  # nothing asked: the character's quest log
    limit, offset = C.limit_arg(args, MAX, MAX), C.offset_arg(args)
    quests = QP.data()["quests"]

    inp = _char_inputs(ctx, args) if (near or open_ or args.get("char")) else None
    side = ((inp or {}).get("who") or {}).get("faction")
    level = (inp or {}).get("level")
    done = set((inp or {}).get("quests_done") or [])
    log = {o["quest_id"]: o for o in (inp or {}).get("open_quests") or []}

    ids = QP.find(text) if text else [int(k) for k in quests]
    if open_:
        ids = [i for i in ids if i in log] if text else [i for i in log if str(i) in quests]
    out_side = {"Alliance": 1, "Horde": 2}.get(side or "")
    if out_side:
        ids = [i for i in ids if quests[str(i)].get("s") in (0, out_side)]
    hit: dict[int, str] = {}
    if zones:
        def zone_of(i: int) -> str | None:
            """The first zone asked that the quest is in (its zone, or a zone it is worked in)."""
            names = [(forever.quest_zone(i) or "").lower(), *QP.zone_names(i)]
            return next((z for z in zones if any(z in n for n in names)), None)
        hit = {i: z for i in ids if (z := zone_of(i))}
        # Zone by zone in the order asked, so a page follows on from the last.
        ids = sorted(hit, key=lambda i: zones.index(hit[i]))
    if lo is not None or hi is not None:
        def lvl(i: int) -> int | None:
            return (forever.quest(i) or {}).get("level")
        ids = [i for i in ids if lvl(i) is not None and (lo is None or lvl(i) >= lo) and (hi is None or lvl(i) <= hi)]

    here = None
    pos = (inp or {}).get("last_position")
    left_out: dict[str, int] = {}
    if near:
        here = QP.world(pos["map_id"], pos["x"], pos["y"]) if pos else None
        if here is None:
            raise C.ToolError("the character's last position isn't on a zone map we know (or none is recorded yet): "
                              "search by zone instead")
        # Quests it can take or is on: not done, and at its level (the game's min_level).
        keep = []
        for i in ids:
            if i in done and i not in log:
                left_out["done"] = left_out.get("done", 0) + 1
            elif i not in log and level is not None and ((forever.quest(i) or {}).get("min_level") or 0) > level:
                left_out["above_level"] = left_out.get("above_level", 0) + 1
            else:
                keep.append(i)
        ids = keep
        dist = {}
        for i in ids:
            # The giver for a quest not in the log, the objectives and turn-in for one in it.
            parts = ("o", "e") if i in log else ("g",)
            ds = [d for part, *w in QP.world_points(i) if part in parts
                  for d in [QP.distance(here, tuple(w))] if d is not None]
            if ds:
                dist[i] = round(min(ds))
        left_out["elsewhere"] = len(ids) - len(dist)
        ids = sorted(dist, key=lambda i: (dist[i], i))

    page = ids[offset:offset + limit]
    rows = []
    for i in page:
        r = QP.row(i, quests[str(i)])
        if near:
            r = {"distance_yd": dist[i], **r}
        if inp is not None:
            r["done"] = i in done and i not in log
            if i in log:
                r["in_log"] = "objectives done: hand it in" if log[i].get("complete") else "in the quest log"
            missing = [p for k in ("requires_all", "requires_one_of") for p in (r.get(k) or {}).get("quest_ids", [])
                       if p not in done]
            if missing and not r["done"] and i not in log:
                r["requires_not_done"] = {"quest_ids": missing}
        rows.append(r)
    obs = _observed(ctx) if page else {"quest": {}, "npc": {}}
    if any(QP.giver_faction(quests[str(i)]) or _seen(i, quests[str(i)], obs) for i in page):
        standings = _standings(ctx, (inp.get("who") or {}).get("char") or R.resolve_char(ctx, args)) \
            if inp is not None else None
        for i, r in zip(page, rows, strict=True):
            if hint := _rep_row(i, quests[str(i)], obs, standings):
                if inp is None:
                    hint.pop("standing_now")
                    (hint.get("observed") or {}).pop("standing_now", None)
                r["may_need_rep"] = hint
    who = {"char": (inp.get("who") or {}).get("char") or R.resolve_char(ctx, args)} if inp is not None else {}
    out: dict = {**who, **C.page_info(offset, len(rows), len(ids)), "quests": rows}
    if len(zones) > 1:
        # Every zone asked with its count (filters above applied), none left out: 0 is "none there".
        out["by_zone"] = {z: sum(1 for i in ids if hit[i] == z) for z in zones}
    if near:
        out["from"] = {"zone": forever.ui_map(pos["map_id"]), "ui_map": pos["map_id"], "xy": [pos["x"], pos["y"]],
                       "level": level}
        out["left_out"] = {k: v for k, v in left_out.items() if v}
    if not rows:
        out["why"] = "no quest matches these filters" + (" on this side" if out_side else "")
    out["note"] = NOTE + (" " + REP_NOTE if any("may_need_rep" in r for r in rows) else "")
    out["source"] = "forever-db (GPL-3.0) and Polestar's guides; data/quest-places.json.gz " \
                    f"(forever-db {((QP.data().get('source') or {}).get('forever_db') or {}).get('version')})"
    return out


QUEST_TOOLS: tuple[C.Tool, ...] = (
    C.Tool("quests", "Quest places",
           "Where a quest is picked up, handed in and done, with map coordinates: giver and turn-in (npc, object or "
           "item), each objective's target with its spawn points or an item's top drop sources and chance, level, "
           "min level, side, XP and the prerequisite quests, and `may_need_rep` when the giver belongs to a "
           "reputation the character isn't Friendly with, or the Recorder saw the quest pay one (a hint: no source "
           "holds the requirement). Search by "
           "`quest` (name part or id), `zone` or `zones` "
           "(several in one call, zone by zone), `near` "
           "(nearest to the character's last position, in yards: what it can take now, or the work of a quest in "
           "its log), `open` (the character's quest log, also what no filter gives), and a level range. Up to 20 "
           "quests a page.",
           C.schema({"char": C.CHAR,
                     "quest": {"type": "string", "description": "Part of a quest name, or a quest id."},
                     "zone": {"type": "string", "description": "Part of a zone name, e.g. Westfall."},
                     "zones": {"type": "array", "items": {"type": "string"},
                               "description": "Several zones in one call, e.g. [\"Westfall\", \"Redridge\"]: "
                                              "their quests zone by zone in this order, by_zone counts each."},
                     "near": {"type": "boolean",
                              "description": "Sort by distance from the character's last recorded position; leaves "
                                             "out quests done and quests above its level."},
                     "open": {"type": "boolean", "description": "Only the quests in the character's quest log."},
                     "from_level": {"type": "integer", "minimum": 1, "maximum": 80,
                                    "description": "Lowest quest level."},
                     "to_level": {"type": "integer", "minimum": 1, "maximum": 80,
                                  "description": "Highest quest level."},
                     "limit": C.lim(MAX, MAX), "offset": C.OFFSET}),
           t_quests),
)
