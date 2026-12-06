"""Where a profession's reagents drop, for a character's level: the
creatures of data/farm-reference.json (tools/farm_reference/export.py,
Polestar's Codex) grouped by zone, nearest the level first.

A drop counts as seen on Forever only when Polestar's own recordings
(`l`) or the Forever client (`e`) list it; the rest come from Classic's
databases (Questie, pfQuest, web) and are said to be uncorroborated, never
claimed for Forever. Skinning, mining and herbs aren't loot windows in the
Codex: an answer says so instead of guessing.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from wowstats import crafting

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "farm-reference.json", _HERE.parent / "data" / "farm-reference.json")
SRC = "Polestar's Codex (Items, Npcs, Zones), data/farm-reference.json"
SEEN = "seen on Forever (Polestar's recordings or the Forever client)"
UNSEEN = "uncorroborated: only Classic's databases list it (Questie, pfQuest, web); not seen on Forever"
NOT_HERE = ("Skinning, mining and herb gathering aren't in the data (the Codex has no loot window for them): "
            "leather from skinning isn't covered here.")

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


def _seen(letters: str) -> bool:
    return "l" in letters or "e" in letters


def _zone_match(want: str | None, map_id: str, zones: dict) -> bool:
    if not want:
        return True
    w = want.strip().lower()
    return w == map_id or w in str(zones.get(map_id) or "").lower()


def spots(line: int, level: int, zone: str | None = None, offset: int = 0, limit: int = 3,
          side: str | None = None) -> dict:
    """Zones whose creatures drop the line's reagents, the zone with the
    creature nearest the level first: {zones: [...], dungeons, next_offset}."""
    ref = reference()
    if not ref:
        return {"zones": [], "why": "the farm data (data/farm-reference.json) isn't installed"}
    zones, npcs = ref.get("zones") or {}, ref.get("npcs") or {}
    by_zone: dict[str, dict[str, dict]] = {}
    dungeons: dict[str, dict] = {}
    for item, r in (ref.get("reagents") or {}).items():
        if line not in (r.get("lines") or []):
            continue
        for npc, pct, inst, letters in r.get("drops") or []:
            n = npcs.get(str(npc)) or {}
            if side and side[:1] in str(n.get("side") or ""):
                continue  # friendly to the character's side (a town guard): not a creature it fights
            drop = {"item": r.get("name"), "item_id": int(item), **({"pct": pct} if pct is not None else {}),
                    "seen_on_forever": _seen(letters)}
            if inst or n.get("instance"):
                d = dungeons.setdefault(inst or n["instance"], {"dungeon": inst or n["instance"], "items": set()})
                d["items"].add(r.get("name"))
                continue
            for m, points in (n.get("maps") or {}).items():
                if not _zone_match(zone, m, zones):
                    continue
                mob = by_zone.setdefault(m, {}).setdefault(str(npc), {
                    "npc": int(npc), "name": n.get("name"), "levels": n.get("level"),
                    **({"elite": True} if n.get("elite") else {}), "spawn_points": points, "drops": []})
                mob["drops"].append(dict(drop))
    out = []
    for m, mobs in by_zone.items():
        seen, unseen = [], 0
        for x in mobs.values():
            x["level_gap"] = _gap(level, x["levels"])
            got = sorted((d for d in x["drops"] if d.pop("seen_on_forever")), key=lambda d: -(d.get("pct") or 0))
            if len(got) < len(x["drops"]):
                x["drops_not_seen_on_forever"] = len(x["drops"]) - len(got)
            x["drops"] = got
            if got:
                seen.append(x)
            else:
                unseen += 1
        seen.sort(key=lambda x: (x["level_gap"] if x["level_gap"] is not None else 99,
                                 -max((d.get("pct") or 0) for d in x["drops"])))
        best = min((x["level_gap"] for x in seen if x["level_gap"] is not None), default=None)
        out.append({"zone": zones.get(m) or f"map {m}", "ui_map": int(m), "nearest_level_gap": best,
                    "creatures": seen,
                    **({"creatures_only_in_classic_data": unseen} if unseen else {})})
    out.sort(key=lambda z: (z["nearest_level_gap"] if z["nearest_level_gap"] is not None else 99,
                            -len(z["creatures"]), z["zone"]))
    page = out[offset:offset + limit]
    return {"profession": crafting.NAMES.get(line), "level": level, **({"zone_asked": zone} if zone else {}),
            "zones": page, "zones_total": len(out),
            "next_offset": offset + limit if offset + limit < len(out) else None,
            "dungeons": sorted(({"dungeon": d["dungeon"], "items": sorted(x for x in d["items"] if x)}
                                for d in dungeons.values()), key=lambda d: d["dungeon"]) if not zone else [],
            "level_gap": "0: the creature's level range holds the level; else levels away from it",
            "drops": f"only those {SEEN}; drops_not_seen_on_forever and creatures_only_in_classic_data count "
                     f"the rest ({UNSEEN}), never claimed for Forever",
            "src": SRC, "not_covered": NOT_HERE}
