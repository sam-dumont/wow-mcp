"""Where a profession's reagents drop, for a character's level: the
creatures of data/farm-reference.json (tools/farm_reference/export.py) grouped
by zone, nearest the level first, with the player's own loot over them.

Each drop says its source (`src`) and rate:
- `codex`: Polestar's Codex, seen on Forever only when Polestar's own
  recordings (`l`) or the Forever client (`e`) list it; the rest come from
  Classic's databases (Questie, pfQuest, web) and are said to be
  uncorroborated, never claimed for Forever;
- `polestar`: Polestar's loot recordings on Forever (players who saw it,
  loot windows, its chance when it has one);
- `foreverdb`: ForeverDB.net's boss loot seen in Forever (chance over looted
  kills);
- `you`: the player's own loot records (own_rows): the kills of that
  creature with the item in the loot, over all its kills.

Skinning, mining and herbs aren't loot windows in the Codex: an answer says
so instead of guessing.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from wow_forever_coach import craftdata

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "farm-reference.json", _HERE.parent / "data" / "farm-reference.json")
SRC = ("Polestar's Codex (Items, Npcs, Zones) and loot recordings, ForeverDB.net's boss loot "
       "(data/farm-reference.json), and your own loot records")
SEEN = ("seen on Forever (codex rows from Polestar's recordings or the Forever client; polestar: its loot "
        "recordings; foreverdb: ForeverDB.net players; you: your own loot)")
UNSEEN = "uncorroborated: only Classic's databases list it (Questie, pfQuest, web); not seen on Forever"
NOT_HERE = ("Skinning, mining and herb gathering aren't in the data (the Codex has no loot window for them): "
            "leather from skinning isn't covered here.")
RATE = ("pct: drops per 100 kills or loot windows, as the source measured it; polestar rows without pct: "
        "`voters` players saw it over `windows` loot windows recorded on the creature (`untrusted`: too few "
        "players for Polestar's own trust); foreverdb: over `kills` looted kills; you: `seen` of your `kills` "
        "of it had it in the loot. One row per item: its best measure, the other sources that saw it in `also`")

# Creatures shown per zone when no zone is asked. Since Polestar's loot recordings joined (16 Dec 2026) the
# Barrens alone has 132 creatures with a Tailoring drop seen on Forever: all of them made 192 KB for 8 zones,
# and five a zone, with the Wowhead links and the rest of the answer, went past the MCP's 40,000-character cap
# (wow_forever_coach.mcp.tools.ANSWER_CHARS), which then cut whole zones. Three a zone: 8 zones of Tailoring at level
# 30 measured 24,690 characters, 28,542 with the links. `zone` pages through every creature of one zone.
PER_ZONE = 3

_lock = threading.Lock()
_ref: dict | None = None


def reference() -> dict:
    """The farm data, or {} when the file isn't there."""
    global _ref
    with _lock:
        if _ref is None:
            p = next((p for p in BUNDLED if p.exists()), None)
            _ref = json.loads(p.read_text(encoding="utf-8")) if p else {}
        return _ref


def _gap(level: int, lv: list | None) -> int | None:
    if not lv:
        return None
    lo, hi = lv[0], lv[1]
    return 0 if lo <= level <= hi else (lo - level if level < lo else level - hi)


def _seen(d: dict) -> bool:
    return d.get("src") != "codex" or "l" in (d.get("from") or "") or "e" in (d.get("from") or "")


def _zone_match(want: str | None, map_id: str, name: str | None) -> bool:
    if not want:
        return True
    w = want.strip().lower()
    return w == map_id or w in str(name or "").lower()


def own_rows(loot: list[dict], kills: list[dict]) -> list[dict]:
    """The player's own loot per creature, zone and reagent, from the semantic layer's rows
    (wow_forever_coach.mcp.proftools._own_loot): `loot` by npc_id, zone, item_id and trip_id (loot_windows,
    looted_items), `kills` by npc_id, zone and npc_level (kill_records)."""
    killed: dict[tuple, dict] = {}
    for k in kills:
        e = killed.setdefault((k["npc_id"], k["zone"]), {"kills": 0, "levels": []})
        e["kills"] += int(k.get("kill_records") or 0)
        if k.get("npc_level") is not None:
            e["levels"].append(int(k["npc_level"]))
    rows: dict[tuple, dict] = {}
    for r in loot:
        if r.get("npc_id") is None or r.get("item_id") is None:
            continue
        key = (int(r["npc_id"]), r.get("zone"), int(r["item_id"]))
        k = killed.get((r["npc_id"], r.get("zone"))) or {"kills": 0, "levels": []}
        o = rows.setdefault(key, {"npc": key[0], "zone": key[1], "item": key[2], "dungeon": False,
                                  "kills": k["kills"], "seen": 0, "items": 0,
                                  "levels": [min(k["levels"]), max(k["levels"])] if k["levels"] else None})
        o["dungeon"] = o["dungeon"] or r.get("trip_id") is not None
        o["seen"] += int(r.get("loot_windows") or 0)
        o["items"] += int(r.get("looted_items") or 0)
    return list(rows.values())


def _by_item(drops) -> list[dict]:
    """One row per item: the source that measured it best (your own loot first, then the highest rate, then the
    most players), the other sources that saw it in `also`; the highest rate first."""
    rows: dict[int, list[dict]] = {}
    for d in drops:
        rows.setdefault(d["item_id"], []).append(d)
    out = []
    for ds in rows.values():
        ds.sort(key=lambda d: (d["src"] != "you", d.get("pct") is None, -(d.get("pct") or 0), -(d.get("voters") or 0)))
        also = sorted({d["src"] for d in ds[1:]} - {ds[0]["src"]})
        top = {k: v for k, v in ds[0].items() if k not in ("from", "trusted")}
        if ds[0].get("trusted") is False:
            top["untrusted"] = True  # Polestar's own flag: too few players saw it for its trust
        out.append(top | ({"also": also} if also else {}))
    return sorted(out, key=lambda d: (d["src"] != "you", -(d.get("pct") or 0)))


def _said(x: dict) -> str:
    """A dungeon item in a line: its best rate seen on Forever, the creature and the source, when there is one."""
    if x.get("pct") is None:
        return x["item"]
    return f"{x['item']}: {x['pct']}% from {x.get('creature') or 'a creature'} ({x['src']})"


def _row(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("npc", "instance")}


def spots(line: int, level: int, zone: str | None = None, offset: int = 0, limit: int = 3,
          side: str | None = None, own: list[dict] | None = None) -> dict:
    """Zones whose creatures drop the line's reagents, the zone with the
    creature nearest the level first: {zones: [...], dungeons, next_offset}.
    `own`: own_rows(), the player's measured loot, a source of its own."""
    ref = reference()
    if not ref:
        return {"zones": [], "why": "the farm data (data/farm-reference.json) isn't installed"}
    zones, npcs = ref.get("zones") or {}, ref.get("npcs") or {}
    by_name = {str(v).lower(): k for k, v in zones.items()}
    names: dict[str, str] = dict(zones)
    by_zone: dict[str, dict[str, dict]] = {}
    dungeons: dict[str, dict] = {}
    items = {int(i): r for i, r in (ref.get("reagents") or {}).items() if line in (r.get("lines") or [])}

    def add(m: str, npc: str, n: dict, drop: dict, points: int | None) -> None:
        if not _zone_match(zone, m, names.get(m)):
            return
        mob = by_zone.setdefault(m, {}).setdefault(npc, {
            "npc": int(npc), "name": n.get("name"), "levels": n.get("level"),
            **({"elite": True} if n.get("elite") else {}), **({"spawn_points": points} if points else {}),
            "drops": []})
        mob["drops"].append(dict(drop))

    def dungeon(key: str, drop: dict, who: str | None) -> None:
        d = dungeons.setdefault(key, {"dungeon": key, "items": {}})
        if _seen(drop) and drop.get("pct") is not None:
            best = d["items"].get(drop["item"])
            if not best or (best.get("pct") or -1) < drop["pct"]:
                d["items"][drop["item"]] = {"item": drop["item"], "creature": who, "src": drop["src"],
                                            "pct": drop["pct"]}
        else:
            d["items"].setdefault(drop["item"], {"item": drop["item"]})

    for item, r in items.items():
        for d in r.get("drops") or []:
            n = npcs.get(str(d["npc"])) or {}
            if side and side[:1] in str(n.get("side") or ""):
                continue  # friendly to the character's side (a town guard): not a creature it fights
            drop = {"item": r.get("name"), "item_id": item, **_row(d)}
            if d.get("instance") or n.get("instance"):
                dungeon(d.get("instance") or n["instance"], drop, n.get("name"))
                continue
            for m, points in (n.get("maps") or {}).items():
                add(m, str(d["npc"]), n, drop, points)
    for o in own or []:
        r = items.get(o["item"])
        if r is None or not o["seen"]:
            continue
        n = npcs.get(str(o["npc"])) or {}
        pct = round(100 * o["seen"] / o["kills"], 1) if o["kills"] >= o["seen"] else None
        drop = {"item": r.get("name"), "item_id": o["item"], "src": "you", "seen": o["seen"],
                "kills": o["kills"], "items": o["items"], **({"pct": pct} if pct is not None else {})}
        if o["dungeon"]:
            dungeon(n.get("instance") or o["zone"] or "a dungeon", drop, n.get("name"))
            continue
        m = by_name.get(str(o["zone"] or "").lower())
        if m is None:
            m = f"zone:{o['zone']}"
            names[m] = o["zone"]
        add(m, str(o["npc"]), {**n, "level": n.get("level") or o["levels"]}, drop, None)
    out = []
    for m, mobs in by_zone.items():
        seen, unseen = [], 0
        for x in mobs.values():
            x["level_gap"] = _gap(level, x["levels"])
            got = _by_item(d for d in x["drops"] if _seen(d))
            if any(not _seen(d) and d["item_id"] not in {g["item_id"] for g in got} for d in x["drops"]):
                x["drops_not_seen_on_forever"] = len({d["item_id"] for d in x["drops"]} - {g["item_id"] for g in got})
            x["drops"] = got
            if got:
                seen.append(x)
            else:
                unseen += 1
        seen.sort(key=lambda x: (x["level_gap"] if x["level_gap"] is not None else 99,
                                 -max((d.get("pct") or 0) for d in x["drops"])))
        best = min((x["level_gap"] for x in seen if x["level_gap"] is not None), default=None)
        out.append({"zone": names.get(m) or f"map {m}", **({"ui_map": int(m)} if m.isdigit() else {}),
                    "nearest_level_gap": best, "creatures_total": len(seen), "creatures": seen,
                    **({"creatures_only_in_classic_data": unseen} if unseen else {})})
    out.sort(key=lambda z: (z["nearest_level_gap"] if z["nearest_level_gap"] is not None else 99,
                            -z["creatures_total"], z["zone"]))
    if zone:  # one zone asked: every creature of it, paged
        most = max((z["creatures_total"] for z in out), default=0)
        for z in out:
            z["creatures"] = z["creatures"][offset:offset + limit]
        page, total, more = out, len(out), offset + limit < most
    else:
        for z in out:
            z["creatures"] = z["creatures"][:PER_ZONE]
        page, total, more = out[offset:offset + limit], len(out), offset + limit < len(out)
    return {"profession": craftdata.NAMES.get(line), "level": level, **({"zone_asked": zone} if zone else {}),
            "zones": page, "zones_total": total, "next_offset": offset + limit if more else None,
            "creatures": (f"with zone: every creature, `limit` a page; else the {PER_ZONE} nearest the level a zone "
                          "(creatures_total: all with a drop seen on Forever; ask with zone for the rest)"),
            "dungeons": sorted(({"dungeon": d["dungeon"],
                                 "items": sorted(_said(x) for x in d["items"].values() if x["item"])}
                                for d in dungeons.values()), key=lambda d: d["dungeon"]) if not zone else [],
            "level_gap": "0: the creature's level range holds the level; else levels away from it",
            "drops": f"only those {SEEN}; drops_not_seen_on_forever and creatures_only_in_classic_data count "
            f"the rest ({UNSEEN}), never claimed for Forever",
            "rate": RATE, "src": SRC, "not_covered": NOT_HERE}
