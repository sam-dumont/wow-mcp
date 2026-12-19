"""A dungeon's whole loot by boss, for a dungeon asked by name (the MCP's
`dungeons` with `dungeon`): every drop ForeverDB.net lists for its instance
(data/foreverdb/item-sources.json, wowstats.itemdata), not only the upgrades
the gear advice scores, so a farm question (a level-59 in Zul'Farrak) gets
the BoE and the boss items too.

Each boss carries its level (forever-db's creature table), whether it is
gray at the character's level, and how it comes out: placed in the
dungeon's spawn data, or not placed there (the game spawns it by script: a
summon or an event), with what the summon needs when the reviewed summons
table has it (forever-reference.json `summons`).
"""

from __future__ import annotations

from wowstats import forever, itemdata

from . import dungeongain as G
from . import dungeonxp as X
from . import wings as W

TRASH = "trash or a creature ForeverDB doesn't name"


def _area(name: str) -> tuple[dict, int | None]:
    """The dungeon's area and its instance map; a wing's own area keeps its
    boss list, its dungeon gives the map."""
    a = forever.area(forever.area_id(name)) or {}
    m = a.get("map")
    if m is None and a.get("dungeon_area"):
        m = (forever.area(a["dungeon_area"]) or {}).get("map")
    return a, m


def _placed(name: str) -> set[int] | None:
    """The creatures the spawn table places (the kill model's roster from
    cMaNGOS spawns); None when the dungeon has no spawn table."""
    hit = X.entry(name)
    if not hit or hit[1].get("basis") != "spawns":
        return None
    e = hit[1]
    mobs = e.get("mobs") or [m for v in (e.get("wings") or {}).values() for m in v.get("mobs") or []]
    return {m[0] for m in mobs}


def by_boss(name: str, level: int, rule: dict | None = None) -> list[dict]:
    """Every listed drop of the dungeon (a wing: the creatures placed in
    it), by boss in the client's boss order, trash last; each boss with its level, gray at `level` or not, and how
    it spawns. [] when ForeverDB lists nothing for the instance."""
    area, inst = _area(name)
    src = (itemdata.sources_data() or {}).get("items") or {}
    if inst is None or not src:
        return []
    order = list(area.get("bosses") or [])
    wing = W.wing_of(name)
    rule = rule or G.kill_rule()
    gray_at = None if not rule else level if level >= G.MAX_LEVEL else G.grey(level, rule)
    npcs = forever.data().get("npcs") or {}
    summons = forever.data().get("summons") or {}
    placed = _placed(name)
    groups: dict[str, dict] = {}
    for iid, it in src.items():
        for s in it.get("sources") or []:
            if s.get("kind") != "drop" or s.get("instance") != inst:
                continue
            boss = s.get("boss") or TRASH
            # A wing keeps the creatures placed in it (wowstats.plan.wings); trash and a creature placed
            # nowhere (a boss the game spawns by script) may be in any.
            placed_in = W.npc(name, s["npc"]) if wing and s.get("npc") else []
            if placed_in and wing[1] not in placed_in:
                continue
            g = groups.setdefault(boss, {"boss": boss, "npc_id": s.get("npc"), "items": []})
            # Seen in Forever is the rule; any other basis is said on the item.
            g["items"].append({"item": it.get("name"), "item_id": int(iid), "chance_pct": s.get("pct"),
                               **({} if s.get("label") == "s" else
                                  {"basis": itemdata.BASIS.get(s.get("label"), s.get("label"))})})
    out = []
    for g in groups.values():
        g["items"].sort(key=lambda r: -(r["chance_pct"] or 0))
        npc = g["npc_id"]
        row = npcs.get(str(npc)) if npc else None
        if row:
            g["level"] = [row[1], row[2]]
            if gray_at is not None:
                g["gray"] = row[2] <= gray_at
        if npc and str(npc) in summons:
            g["summon"] = summons[str(npc)]["note"]
        elif npc and placed is not None and g["boss"] in order and npc not in placed:
            g["spawn"] = "not placed in the spawn data: the game spawns it by script (a summon or an event)"
        out.append(g)
    rank = {b: i for i, b in enumerate(order)}
    out.sort(key=lambda g: (g["boss"] == TRASH, rank.get(g["boss"], len(rank)), g["boss"]))
    return out


def quests(name: str) -> list[dict]:
    """The dungeon's quests (data/dungeons/quests.json, wowstats.dungeonquests: the whole dungeon, every wing)
    with every item they reward, gear or not (a mount trinket the gear advice never scores): forever-db's
    quest table and its reward lists."""
    from wowstats import dungeonquests

    _, inst = _area(name)
    if inst is None:
        return []
    fd = forever.data()
    gear = fd.get("gear_quests") or {}
    only: dict[str, list[int]] = {}
    for iid, q in (fd.get("rewards") or {}).items():
        only.setdefault(str(q), []).append(int(iid))
    out = []
    for qid, maps in (dungeonquests.data().get("quests") or {}).items():
        if not any(m == inst for m, _ in maps):
            continue
        row = (fd.get("quests") or {}).get(qid) or []
        g = gear.get(qid)
        items = list(dict.fromkeys([*(g[3] if g else []), *(g[4] if g else []), *only.get(qid, [])]))
        out.append({"quest_id": int(qid), "quest": row[0] if row else None, "level": row[1] if row else None,
                    "rewards": [{"item": forever.item_name(i), "item_id": i} for i in items]})
    out.sort(key=lambda q: (not q["rewards"], q["level"] or 0, q["quest_id"]))
    return out
