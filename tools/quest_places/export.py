"""Writes data/quest-places.json.gz: where each Forever quest is picked up,
handed in and worked, for the MCP's `quests` tool (wowstats.questplaces).

Sources, every one already bundled for something else:

- forever-db at its pinned release (tools/forever-db-tag, the release
  data/forever-reference.json is exported from): each quest's side and XP,
  its givers and enders (quest_start, quest_end), its objectives
  (quest_objective: kill, object, item, talk, event) and the creatures and
  objects that drop each collected item with their chance (item_source),
  the spawn points (spawn, world yards) and the zone map frames that turn
  them into map percent (ui_map, named by the client's UiMap in
  data/forever-reference.json `ui_maps`).
- data/route-reference.json `places`: where a giver or ender stands, from
  Polestar's guides first (tools/route_reference/export.mjs). That one
  point is what the Dungeons panel shows, so a giver it places is taken
  from it, never worked out again here; a giver it doesn't place gets its
  spawns, like an objective's target.

- `rep`: the reputation a giver NPC belongs to, for the `quests` tool's
  "may need reputation" hint (forever-db has no quest reputation
  requirement, nor has the client's QuestV2 or Polestar's QuestDB). The
  NPC's forever-db faction_template, the client's FactionTemplate.Faction
  and Faction at the pinned build (wago.tools). Kept: an independent
  faction (no ParentFactionID: not a side's city or battleground faction,
  nor a Steamwheedle Cartel town) with a reputation bar and the
  reputation panel's description (not an internal one such as
  Battleground Neutral) that no race
  starts at Friendly or better (not a race's home city: Forever's
  Skyborne cities, Kirin Tor). NPCs forever-db gives no faction_template
  (most of Forever's new ones) get none.

- `rep_factions`: every faction that rule keeps, the filter of the
  reputation the Recorder saw a hand-in pay (wowstats.questrep).

Names, levels, zones and prerequisites stay in data/forever-reference.json
(wowstats.forever): this file only adds the places.

A spawn is placed on the named zone frame that holds it. Frames overlap
their neighbours (Auberdine's spawns sit inside Felwood's rectangle too),
so a target's spawns go to the frame that holds most of them, then the
frame named like the quest's zone, then the smallest. Points are deduped
on a 2% grid: up to 3 for a giver or ender, 8 for an objective's target,
6 for each of an item's top 3 sources (by drop chance). A target whose
spawns are all on an instance map gets that map id instead.

Stdlib only, the same bytes on every run (gzip with mtime 0, sorted keys):

    uv run python tools/quest_places/export.py --polestar <checkout>
    uv run python tools/quest_places/export.py --polestar <checkout> --check   # exit 1 when it differs
    ... [--forever-db-cache DIR]   # the forever reference export's, so forever-db isn't fetched twice
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "quest-places.json.gz"
CAPS = {"giver": 3, "target": 8, "source": 6}
SOURCES_PER_ITEM = 3
GRID = 2.0  # percent


def _rows(db: Path, name: str) -> list[dict]:
    return [json.loads(line) for line in (db / "data" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]


class Places:
    """Spawn points on named zone frames."""

    def __init__(self, db: Path, ui_names: dict[str, str]):
        self.frames = sorted((f for f in _rows(db, "ui_map") if ui_names.get(str(f["ui_map"]))),
                             key=lambda f: f["ui_map"])
        self.ui_names = ui_names
        self.continents = {f["map"] for f in self.frames}
        self.spawns: dict[str, dict[int, list]] = {"npc": defaultdict(list), "object": defaultdict(list)}
        for s in sorted(_rows(db, "spawn"), key=lambda s: (s["kind"], s["id"], s.get("n") or 0)):
            if s["kind"] in self.spawns:
                self.spawns[s["kind"]][s["id"]].append((s["map"], s["x"], s["y"]))

    def _holding(self, m: int, x: float, y: float) -> list[dict]:
        return [f for f in self.frames
                if f["map"] == m and f["bottom"] <= x <= f["top"] and f["right"] <= y <= f["left"]]

    @staticmethod
    def _pct(f: dict, x: float, y: float) -> list:
        px = (f["left"] - y) / (f["left"] - f["right"]) * 100
        py = (f["top"] - x) / (f["top"] - f["bottom"]) * 100
        return [f["ui_map"], round(px, 1), round(py, 1)]

    def points(self, kind: str, i: int, cap: int, zone: str | None = None) -> dict | None:
        """{"p": [[uiMap, x, y], ...], "n": spawns} or {"instance": Map id}, None when nothing places it."""
        sp = self.spawns.get(kind, {}).get(i) or []
        if not sp:
            return None
        hits = [self._holding(*s) for s in sp]
        counts = Counter(f["ui_map"] for h in hits for f in h)
        if not counts:
            maps = {m for m, _, _ in sp if m not in self.continents}
            return {"instance": maps.pop()} if len(maps) == 1 and all(m not in self.continents for m, _, _ in sp) \
                else None
        size = {f["ui_map"]: abs((f["left"] - f["right"]) * (f["top"] - f["bottom"])) for h in hits for f in h}
        rank = sorted(counts, key=lambda u: (-counts[u], self.ui_names.get(str(u)) != zone, size[u], u))
        order = {u: n for n, u in enumerate(rank)}
        seen: dict[tuple, list] = {}
        for (_, x, y), h in zip(sp, hits, strict=True):
            if not h:
                continue
            f = min(h, key=lambda f: order[f["ui_map"]])
            p = self._pct(f, x, y)
            seen.setdefault((p[0], round(p[1] / GRID), round(p[2] / GRID)), p)
        pts = sorted(seen.values(), key=lambda p: (order[p[0]], p[1], p[2]))
        return {"p": pts[:cap], "n": len(sp)}


def _in(at: dict | None, ui_names: dict[str, str], zone: str | None) -> bool:
    return bool(zone and at and at.get("p") and ui_names.get(str(at["p"][0][0])) == zone)


FRIENDLY = 3000  # Faction.ReputationBase points at the start of Friendly


def independent(factions: list[dict]) -> list[int]:
    """The independent reputations no race starts at Friendly or better in
    (the module's `rep_factions`, the rule of its `rep`)."""
    def home(r: dict) -> bool:
        return any(int(r.get(f"ReputationBase_{k}") or 0) >= FRIENDLY
                   and (int(r.get(f"ReputationRaceMasks{k}_0") or 0) or int(r.get(f"ReputationRaceMasks{k}_1") or 0))
                   for k in range(4))
    return sorted(int(r["ID"]) for r in factions
                  if int(r.get("ReputationIndex") or -1) >= 0 and int(r.get("ParentFactionID") or 0) == 0
                  and (r.get("Description_lang") or "").strip() and not home(r))


def giver_factions(npcs: dict, givers: set[int], templates: list[dict], factions: list[dict]) -> dict[str, int]:
    """{giver npc: faction} for the givers of an independent reputation no
    race starts at Friendly or better in (the module's `rep`)."""
    kept = set(independent(factions))
    of = {int(r["ID"]): int(r.get("Faction") or 0) for r in templates}
    return {str(n): f for n in sorted(givers)
            if (t := (npcs.get(n) or {}).get("faction_template")) is not None and (f := of.get(t)) in kept}


def build(db: Path, route: dict, ref: dict, templates: list[dict], factions: list[dict]) -> dict:
    ui_names = ref.get("ui_maps") or {}
    area_names = {k: v.get("name") for k, v in (ref.get("areas") or {}).items()}
    pl = Places(db, ui_names)
    known = (route.get("places") or {})
    guided = {"npc": known.get("npc") or {}, "object": known.get("object") or {}}
    npcs = {n["id"]: n for n in _rows(db, "npc")}
    objects = {o["id"]: o.get("name") for o in _rows(db, "object")}

    quests: dict[str, dict] = {}
    zone_of: dict[str, str | None] = {}
    for q in _rows(db, "quest"):
        k = str(q["id"])
        quests[k] = {"s": q.get("side") or 0, **({"x": q["xp"]} if q.get("xp") else {}), "g": [], "e": [], "o": []}
        zone_of[k] = area_names.get(str(q.get("zone_area"))) if q.get("zone_area") else None
    used_objects: set[int] = set()

    def contact(kind: str, i: int, zone: str | None) -> list:
        g = guided.get(kind, {}).get(str(i))
        if isinstance(g, list):
            at: dict | None = {"p": [g[:3]], "n": g[3] if len(g) > 3 else 1, "via": "guide"}
        elif isinstance(g, dict) and g.get("instance") is not None:
            at = {"instance": g["instance"]}
        else:
            at = pl.points(kind, i, CAPS["giver"], zone)
        if kind == "object":
            used_objects.add(i)
        return [kind[0], i, at]

    for key, part in (("quest_start", "g"), ("quest_end", "e")):
        for s in sorted(_rows(db, key), key=lambda s: (s["quest"], s["kind"], s["id"])):
            k = str(s["quest"])
            if k not in quests:
                continue
            if s["kind"] in ("npc", "object"):
                quests[k][part].append(contact(s["kind"], s["id"], zone_of[k]))
            elif s["kind"] == "item":
                quests[k][part].append(["i", s["id"], None])

    drops: dict[int, list] = defaultdict(list)
    for s in _rows(db, "item_source"):
        if s.get("kind") in ("npc", "object"):
            drops[s["item"]].append((s["kind"], s["id"], s.get("chance")))
    for o in sorted(_rows(db, "quest_objective"), key=lambda o: (o["quest"], o["n"])):
        k = str(o["quest"])
        if k not in quests:
            continue
        kind, t, z = o["kind"], o.get("target"), zone_of[k]
        row = [kind, t, o.get("count")]
        if kind == "kill" and t is not None:
            row.append(pl.points("npc", t, CAPS["target"], z))
        elif kind == "talk" and t in npcs:
            row.append(pl.points("npc", t, CAPS["giver"], z))
        elif kind == "object" and t is not None:
            used_objects.add(t)
            row.append(pl.points("object", t, CAPS["target"], z))
        elif kind == "item" and t is not None:
            # The sources in the quest's zone first (Wolves Across the Border: Elwynn's wolves before Dun
            # Morogh's, all at 80%), then by drop chance, then any placed before none.
            src = [(sk, si, ch, pl.points(sk, si, CAPS["source"], z)) for sk, si, ch in drops.get(t, [])]
            src.sort(key=lambda d: (not _in(d[3], ui_names, z), -(d[2] or 0), not d[3], d[0], d[1]))
            for sk, si, _, _ in src[:SOURCES_PER_ITEM]:
                if sk == "object":
                    used_objects.add(si)
            row.append([[sk[0], si, ch, at] for sk, si, ch, at in src[:SOURCES_PER_ITEM]])
        quests[k]["o"].append(row)

    frames = {str(f["ui_map"]): [f["map"], f["left"], f["right"], f["top"], f["bottom"]] for f in pl.frames}
    idx = json.loads((db / "index.json").read_text(encoding="utf-8"))
    return {
        "schema": 1,
        "about": "Per quest id: s side (0 both, 1 Alliance, 2 Horde), x XP, g givers and e enders as [kind (n npc, "
                 "o object, i item), id, place], o objectives as [kind, target, count, place] (an item: [kind, "
                 "item, count, [[source kind, id, drop chance %, place]]]). A place is {p: [[uiMap, x, y]], n: "
                 "spawns, via: guide when Polestar's guides put it there} or {instance: Map id}, null when nothing "
                 "places it. frames: uiMap -> [Map id, left, right, top, bottom] in world yards. rep: giver npc -> the "
                 "reputation faction it belongs to (an independent one no race starts Friendly in). rep_factions: "
                 "every such faction (the observed reputations' filter, wowstats.questrep).",
        "source": {"forever_db": {k: idx.get(k) for k in ("version", "clientBuild", "producerCommit")},
                   "licence": "GPL-3.0, with CC BY 4.0 and MIT parts (THIRD_PARTY.md, forever-db's notice)",
                   "givers": "data/route-reference.json places (Polestar's guides) first, else forever-db spawns",
                   "rep": "forever-db npc faction_template; client FactionTemplate and Faction via wago.tools"},
        "frames": frames,
        "objects": {str(i): objects[i] for i in sorted(used_objects) if objects.get(i)},
        "quests": quests,
        "rep": giver_factions(npcs, {c[1] for q in quests.values() for c in q["g"] if c[0] == "n"},
                              templates, factions),
        "rep_factions": independent(factions),
    }


def encode(doc: dict) -> bytes:
    import io

    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=9) as gz:
        gz.write(raw)
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--polestar", required=True, type=Path, help="tools/kb/checkout.py's forever-db overlay")
    ap.add_argument("--check", action="store_true", help="exit 1 when data/quest-places.json.gz differs")
    ap.add_argument("--forever-db-cache", type=Path,
                    help="where tools/forever_reference/export.py unpacked forever-db (default: fetch it again)")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT / "tools" / "forever_reference"))
    import upstream

    db = upstream.forever_db(upstream.pinned()["forever_db"],
                             a.forever_db_cache or Path(tempfile.mkdtemp(prefix="forever-db-")), a.polestar)
    route = json.loads((ROOT / "data" / "route-reference.json").read_text(encoding="utf-8"))
    ref = json.loads((ROOT / "data" / "forever-reference.json").read_text(encoding="utf-8"))
    sys.path.insert(0, str(ROOT))
    from tools.forever_reference.export import table

    build_id = upstream.pinned()["client_build"]
    doc = build(db, route, ref, table("FactionTemplate", build_id), table("Faction", build_id))
    data = encode(doc)
    if a.check:
        if gzip.decompress(OUT.read_bytes()) != gzip.decompress(data):
            print(f"{OUT.relative_to(ROOT)} is not the export: rerun tools/quest_places/export.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_bytes(data)
    q = doc["quests"]

    def placed(part):
        return sum(1 for x in q.values() if any(c[2] for c in x[part]))

    print(f"{OUT.relative_to(ROOT)}: {len(q)} quests, {len(gzip.decompress(data))} bytes raw, {len(data)} gzip; "
          f"givers placed {placed('g')}, enders {placed('e')}, objectives {sum(1 for x in q.values() if x['o'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
