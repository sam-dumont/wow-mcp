"""Writes data/codex-drops.json: which creatures Polestar's Codex says drop
each dungeon item ForeverDB.net saw drop from a boss, with the Codex's rate
and provenance, for the gear advice (wow_forever_coach.gear.refdata.codex_over) to check
ForeverDB's boss and rate against.

Why: ForeverDB's observed loot (label `s`) is a count of looted kills, often
12 to 30 of them, and in Forever's new dungeons it credits loot to the wrong
boss (Fang of Magmatus to Infurnus, Meathook Slicer to The Butcher,
Mograine's Might to Whitemane, whose kill ends the shared encounter). The
Codex is a second, independent count: its drop rows carry provenance
letters, `l` Polestar's own recordings on Forever and `e` the Forever
client among them (Polestar/Lookup/Codex.lua FROM).

One source, in the required set: Polestar's release Codex at
tools/polestar-tag (tools/polestar_codex.py, GPL-3.0; its data notice
Polestar_Codex/LICENSE-DATA.txt). Its instance keys (`the-hall-of-thanes`)
become the instance map through data/route-reference.json's entrances; a
row in another instance than ForeverDB's sightings is left out.

Stdlib only, the same file byte for byte on every run:

    python3 tools/polestar_codex.py /tmp/work      # -> /tmp/work/Polestar-<version>.zip
    python3 tools/codex_drops/export.py --codex /tmp/work/Polestar-<version>.zip
    python3 tools/codex_drops/export.py --check     # offline: the committed file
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

OUT = ROOT / "data" / "codex-drops.json"
FDB = ROOT / "data" / "foreverdb" / "item-sources.json"
ROUTE = ROOT / "data" / "route-reference.json"
GUARDED = ("items",)
FROM = {"a": "AtlasLoot", "c": "client", "d": "dungeons", "e": "Forever client", "g": "guides", "j": "journal",
        "l": "Polestar's recordings on Forever", "p": "pfQuest", "q": "Questie", "r": "RareScanner",
        "u": "curated", "w": "web databases"}


def _num(s: str):
    try:
        v = float(s)
    except ValueError:
        return None
    return int(v) if v == int(v) else v


def sighted() -> dict[int, set[int]]:
    """item -> the instance maps ForeverDB.net saw it drop from a boss in (label s)."""
    items = json.loads(FDB.read_text(encoding="utf-8"))["items"]
    out: dict[int, set[int]] = {}
    for iid, e in items.items():
        for s in e.get("sources") or []:
            if s.get("kind") == "drop" and s.get("label") == "s" and s.get("boss") and s.get("instance"):
                out.setdefault(int(iid), set()).add(int(s["instance"]))
    return out


def instance_maps() -> dict[str, int]:
    """Codex instance key -> instance map (route-reference places.entrances)."""
    ent = (json.loads(ROUTE.read_text(encoding="utf-8")).get("places") or {}).get("entrances") or {}
    return {e["key"]: int(m) for m, e in ent.items() if isinstance(e, dict) and e.get("key") and m.isdigit()}


def build(zip_path: Path) -> dict:
    want, maps = sighted(), instance_maps()
    items, _ = PC.member(zip_path, r"Polestar_Codex/Items\d+\.lua", ("item",))
    _, npc_names = PC.member(zip_path, r"Polestar_Codex/Npcs\d+\.lua", ("npc",))
    rows: dict[str, list] = {}
    for item in sorted(want):
        got = []
        for f in (items.get(item) or [])[7:]:
            if not f.startswith("d"):
                continue
            p = f[1:].split(",")
            m = maps.get(p[2]) if len(p) > 2 else None
            if not p[0].isdigit() or m not in want[item]:
                continue
            got.append([int(p[0]), npc_names.get(int(p[0])), _num(p[1]) if len(p) > 1 and p[1] else None, m,
                        p[3] if len(p) > 3 else ""])
        if got:
            rows[str(item)] = got
    return {"items": rows}


def check(path: Path) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    if doc.get("schema") != 1 or not isinstance(doc.get("items"), dict) or not doc["items"]:
        return ["not a codex-drops file (schema 1, items)"]
    bad = [f"item {i}: row {r}" for i, rs in doc["items"].items() for r in rs
           if not (isinstance(r, list) and len(r) == 5 and isinstance(r[0], int) and isinstance(r[3], int))]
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
                                         "files": ["Polestar_Codex/Items*.lua", "Polestar_Codex/Npcs*.lua"]},
                      "items_of": "data/foreverdb/item-sources.json boss drops (label s)",
                      "instances": "data/route-reference.json places.entrances"},
           "row": "[creature, name, drop percent or null, instance map, provenance letters]",
           "provenance": FROM,
           **got}
    lost = shrink_guard.shrunk(shrink_guard.committed(a.out), doc, list(GUARDED))
    if lost:
        print(f"{a.out}: tables lost rows, nothing written ({'; '.join(lost)}): tools/shrink_guard.py",
              file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(got['items'])} items")
    bad = check(a.out)
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
