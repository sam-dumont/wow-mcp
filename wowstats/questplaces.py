"""Where a quest is picked up, handed in and worked: data/quest-places.json.gz
(tools/quest_places/export.py, from forever-db and the route reference's
giver points), searched for the MCP's `quests` tool.

Names, levels, zones and prerequisites are data/forever-reference.json's
(wowstats.forever); this module only adds the places. A point is a zone map
(UiMap) and map percent, as the game's map and the Recorder's `pos` give
them; a distance is in yards on the zone frames' world coordinates, along
a straight line on one continent.
"""

from __future__ import annotations

import gzip
import json
import math
import threading
from pathlib import Path

from wowstats import forever

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "quest-places.json.gz", _HERE.parent / "data" / "quest-places.json.gz")
SIDES = {0: "both", 1: "Alliance", 2: "Horde"}
KINDS = {"n": "npc", "o": "object", "i": "item"}

_lock = threading.Lock()
_data: dict | None = None


def data() -> dict:
    global _data
    with _lock:
        if _data is None:
            _data = {"quests": {}, "frames": {}, "objects": {}}
            for p in BUNDLED:
                try:
                    d = json.loads(gzip.decompress(p.read_bytes()))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1:
                    _data = d
                    break
        return _data


def available() -> bool:
    return bool(data().get("quests"))


def world(ui_map, x, y) -> tuple[int, float, float] | None:
    """(continent Map id, world x, world y) in yards of a map point, None off the known frames."""
    f = (data().get("frames") or {}).get(str(ui_map))
    if not f or x is None or y is None:
        return None
    m, left, right, top, bottom = f
    return m, top - float(y) / 100 * (top - bottom), left - float(x) / 100 * (left - right)


def distance(a: tuple | None, b: tuple | None) -> float | None:
    if not a or not b or a[0] != b[0]:
        return None
    return math.hypot(a[1] - b[1], a[2] - b[2])


def _name(kind: str, i) -> str | None:
    if kind == "npc":
        return forever.npc_name(i)
    if kind == "object":
        return (data().get("objects") or {}).get(str(i))
    return forever.item_name(i)


def _at(place: dict | None) -> dict:
    """A place as the answer gives it: {at: [{zone, ui_map, xy}], spawns} or {instance}."""
    if not place:
        return {"at": None}
    if place.get("instance") is not None:
        m = (forever.data().get("maps") or {}).get(str(place["instance"])) or {}
        return {"instance": m.get("name") or place["instance"]}
    by: dict[int, list] = {}
    for u, x, y in place.get("p") or []:
        by.setdefault(u, []).append([x, y])
    out: dict = {"at": [{"zone": forever.ui_map(u), "ui_map": u, "xy": xy} for u, xy in by.items()]}
    if (place.get("n") or 0) > 1:
        out["spawns"] = place["n"]
    if place.get("via"):
        out["via"] = place["via"]
    return out


def _who(row: list) -> dict:
    k, i, place = row
    kind = KINDS.get(k, k)
    return {f"{kind}_id": i, "name": _name(kind, i), **({} if kind == "item" else _at(place))}


def _objective(row: list) -> dict:
    kind, target, count = row[0], row[1], row[2]
    out: dict = {"kind": kind, "count": count}
    if kind in ("kill", "talk") and target is not None:
        out.update(npc_id=target, name=forever.npc_name(target))
    elif kind == "object" and target is not None:
        out.update(object_id=target, name=_name("object", target))
    elif kind == "item" and target is not None:
        out.update(item_id=target, name=forever.item_name(target))
    if len(row) > 3:
        if kind == "item":
            out["from"] = [{f"{KINDS[k]}_id": i, "name": _name(KINDS[k], i), "chance_pct": ch, **_at(p)}
                           for k, i, ch, p in row[3]]
        else:
            out.update(_at(row[3]))
    return out


def points(q: dict) -> list[tuple]:
    """Every point of a quest's places (giver, ender, objectives) as (part, uiMap, x, y)."""
    out = []
    for part in ("g", "e"):
        for _, _, p in q.get(part) or []:
            out += [(part, *pt) for pt in (p or {}).get("p") or []]
    for o in q.get("o") or []:
        if len(o) > 3 and o[0] == "item":
            out += [("o", *pt) for _, _, _, p in o[3] for pt in (p or {}).get("p") or []]
        elif len(o) > 3:
            out += [("o", *pt) for pt in (o[3] or {}).get("p") or []]
    return out


_index: dict[str, tuple] | None = None


def _indexed() -> dict[str, tuple]:
    """Per quest id: (its points in world yards as (part, continent, x, y), its zone names in lower case), once."""
    global _index
    with _lock:
        if _index is not None:
            return _index
    idx = {}
    for k, q in (data().get("quests") or {}).items():
        pts = points(q)
        idx[k] = (tuple((part, *w) for part, u, x, y in pts for w in [world(u, x, y)] if w),
                  frozenset(n.lower() for _, u, _, _ in pts for n in [forever.ui_map(u)] if n))
    with _lock:
        _index = idx
    return idx


_npcs: dict | None = None


def npc_place(npc) -> tuple | None:
    """(UiMap, x, y) where an NPC that gives or takes a quest stands (its first spawn), None when no quest
    places it. The route reference's places come from the forever-db Polestar's addon bundles; this file
    follows forever-db's own release, so a turn-in NPC it added is placed here first (2026-12-10: forever-db
    2026.12.1 gave the Merchant's Favor writs 36 more turn-ins, Gibbert among them)."""
    global _npcs
    if _npcs is None:
        idx: dict = {}
        for q in (data().get("quests") or {}).values():
            for k, i, place in [*(q.get("g") or []), *(q.get("e") or [])]:
                pts = (place or {}).get("p") if k == "n" and isinstance(place, dict) else None
                if pts and str(i) not in idx:
                    idx[str(i)] = tuple(pts[0])
        with _lock:
            _npcs = idx
    return _npcs.get(str(npc))


def world_points(qid) -> tuple:
    return (_indexed().get(str(qid)) or ((), frozenset()))[0]


def zone_names(qid) -> frozenset:
    return (_indexed().get(str(qid)) or ((), frozenset()))[1]


def row(qid: int, q: dict) -> dict:
    """One quest as the `quests` tool answers it."""
    f = forever.quest(qid) or {}
    all_, any_ = ((forever.data().get("pre") or {}).get(str(qid))) or [[], []]
    out: dict = {"quest_id": qid, "name": f.get("name"), "level": f.get("level"), "min_level": f.get("min_level"),
                 "side": SIDES.get(q.get("s"), q.get("s")), "zone": forever.quest_zone(qid), "xp": q.get("x")}
    if all_:
        out["requires_all"] = {"quest_ids": list(all_)}
    if any_:
        out["requires_one_of"] = {"quest_ids": list(any_)}
    out["giver"] = [_who(r) for r in q.get("g") or []]
    # The same NPC or object both ends (about half the quests): said once.
    same = [r[:2] for r in q.get("e") or []] == [r[:2] for r in q.get("g") or []] and q.get("e")
    out["turn_in"] = "the giver" if same else [_who(r) for r in q.get("e") or []]
    out["objectives"] = [_objective(o) for o in q.get("o") or []]
    return {k: v for k, v in out.items() if v not in (None, [])}


def giver_faction(q: dict) -> int | None:
    """The reputation faction of the quest's first giver NPC that has one
    (the export's `rep`: an independent reputation no race starts Friendly
    in), None when no giver has one or forever-db gives the NPC none."""
    rep = data().get("rep") or {}
    return next((rep[str(r[1])] for r in q.get("g") or [] if r[0] == "n" and str(r[1]) in rep), None)


def giver_npcs(q: dict) -> list[int]:
    """The quest's giver NPCs, in the export's order."""
    return [int(r[1]) for r in q.get("g") or [] if r[0] == "n"]


def rep_factions() -> set[int]:
    """The independent reputations (the export's `rep_factions`, the rule of its `rep`)."""
    return {int(f) for f in data().get("rep_factions") or ()}


def find(text: str) -> list[int]:
    """Quest ids by id or by part of the title (case apart), exact titles first."""
    quests = data().get("quests") or {}
    t = (text or "").strip().lower()
    if t.isdigit():
        return [int(t)] if t in quests else []
    titles = (forever.data().get("quests") or {})
    hits = [(str(v[0]).lower() != t, str(v[0]).lower(), int(k)) for k, v in titles.items()
            if k in quests and v and v[0] and t in str(v[0]).lower()]
    return [i for _, _, i in sorted(hits)]
