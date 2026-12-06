"""Writes data/farm-reference.json: which creatures drop each profession
reagent, at what rate, at which level and in which zone, so an answer can
say where a profession's materials drop for a character's level
(wowstats.farm), and whether anyone saw it drop on Forever.

One source, in the required set: Polestar's release Codex at
tools/polestar-tag (tools/polestar_codex.py, GPL-3.0; its data notice
Polestar_Codex/LICENSE-DATA.txt):

- Items*.lua: each item's `d` sources (creature, drop percent, instance,
  provenance letters: `l` Polestar's own recordings on Forever, `e` the
  Forever client, `q` Questie, `p` pfQuest, `w` web databases, `a`
  AtlasLoot, the letters of Polestar/Lookup/Codex.lua FROM);
- Npcs*.lua: each creature's level range, elite flag and spawn points per
  uiMap;
- Zones*.lua: the uiMap names.

The reagents are those of every recipe in data/craft-reference.json. Skinning,
mining and herb nodes aren't loot windows here: the Codex doesn't hold them.

Stdlib only, the same file byte for byte on every run:

    python3 tools/polestar_codex.py /tmp/work      # -> /tmp/work/Polestar-<version>.zip
    python3 tools/farm_reference/export.py --codex /tmp/work/Polestar-<version>.zip
    python3 tools/farm_reference/export.py --check     # offline: the committed file
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import polestar_codex as PC  # noqa: E402 - tools/polestar_codex.py
import shrink_guard  # noqa: E402 - tools/shrink_guard.py

OUT = ROOT / "data" / "farm-reference.json"
CRAFT = ROOT / "data" / "craft-reference.json"
GUARDED = ("reagents", "npcs")
FROM = {"a": "AtlasLoot", "c": "client", "d": "dungeons", "e": "Forever client", "g": "guides", "j": "journal",
        "l": "Polestar's recordings on Forever", "p": "pfQuest", "q": "Questie", "r": "RareScanner",
        "u": "curated", "w": "web databases"}


def _num(s: str):
    try:
        v = float(s)
    except ValueError:
        return None
    return int(v) if v == int(v) else v


def reagents() -> dict[int, set[int]]:
    """reagent item -> the profession lines whose recipes use it."""
    doc = json.loads(CRAFT.read_text(encoding="utf-8"))
    out: dict[int, set[int]] = {}
    for r in (doc.get("recipes") or {}).values():
        for item, _n in r.get("r") or []:
            if r.get("p"):
                out.setdefault(int(item), set()).add(int(r["p"]))
    return out


def build(zip_path: Path) -> dict:
    want = reagents()
    items, names = PC.member(zip_path, r"Polestar_Codex/Items\d+\.lua", ("item",))
    npc_recs, npc_names = PC.member(zip_path, r"Polestar_Codex/Npcs\d+\.lua", ("npc",))
    _, zones = PC.member(zip_path, r"Polestar_Codex/Zones\d+\.lua", ("zone",))
    rows: dict[str, dict] = {}
    seen: set[int] = set()
    for item in sorted(want):
        drops = []
        for f in (items.get(item) or [])[7:]:
            if not f.startswith("d"):
                continue
            p = f[1:].split(",")
            if not p[0].isdigit():
                continue
            drops.append([int(p[0]), _num(p[1]) if len(p) > 1 and p[1] else None, p[2] if len(p) > 2 else "",
                          p[3] if len(p) > 3 else ""])
            seen.add(int(p[0]))
        if drops:
            rows[str(item)] = {"name": names.get(item), "lines": sorted(want[item]), "drops": drops}
    npcs: dict[str, dict] = {}
    for n in sorted(seen):
        rec = npc_recs.get(n)
        row: dict = {"name": npc_names.get(n)}
        if rec:
            lo, hi = _num(rec[0]) if rec[0] else None, _num(rec[1]) if len(rec) > 1 and rec[1] else None
            if lo is not None:
                row["level"] = [lo, hi if hi is not None else lo]
            if len(rec) > 2 and rec[2] in ("A", "H", "AH"):
                row["side"] = rec[2]  # friendly to that side: not a creature its characters fight
            if len(rec) > 3 and "e" in rec[3]:
                row["elite"] = True
            if len(rec) > 4 and rec[4]:
                row["instance"] = rec[4]
            maps: dict[str, int] = {}
            for g in rec[7:]:
                parts = g.split(",")
                if parts and parts[0].isdigit() and len(parts) >= 4:
                    maps[parts[0]] = maps.get(parts[0], 0) + (len(parts) - 2) // 2
            if maps:
                row["maps"] = maps
        npcs[str(n)] = row
    used = sorted({m for r in npcs.values() for m in r.get("maps") or {}}, key=int)
    return {"reagents": rows, "npcs": npcs, "zones": {m: zones.get(int(m)) for m in used if zones.get(int(m))}}


def check(path: Path) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    if doc.get("schema") != 1 or not all(isinstance(doc.get(k), dict) and doc.get(k) for k in GUARDED):
        return [f"not a farm-reference file (schema 1, {', '.join(GUARDED)})"]
    bad = []
    for item, r in doc["reagents"].items():
        for d in r.get("drops") or []:
            if str(d[0]) not in doc["npcs"]:
                bad.append(f"reagent {item}: creature {d[0]} not in npcs")
    return bad[:20]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--codex", type=Path, help="tools/polestar_codex.py's release zip (tools/polestar-tag)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not a.codex:
        ap.error("--codex is required")
    got = build(a.codex)
    doc = {"schema": 1,
           "source": {"polestar_codex": {"tag": PC.tag(), "file": a.codex.name, "licence": "GPL-3.0",
                                         "notice": "Polestar_Codex/LICENSE-DATA.txt",
                                         "files": ["Polestar_Codex/Items*.lua", "Polestar_Codex/Npcs*.lua",
                                                   "Polestar_Codex/Zones*.lua"]},
                      "reagents_of": "data/craft-reference.json recipes"},
           "drop_row": "[creature, drop percent or null, instance key or \"\", provenance letters]",
           "provenance": FROM,
           "not_here": "skinning, mining and herb gathering: the Codex has no loot window for them",
           **got}
    lost = shrink_guard.shrunk(shrink_guard.committed(a.out), doc, list(GUARDED))
    if lost:
        print(f"{a.out}: tables lost rows, nothing written ({'; '.join(lost)}): tools/shrink_guard.py",
              file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(got['reagents'])} reagents dropped by {len(got['npcs'])} creatures")
    bad = check(a.out)
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
