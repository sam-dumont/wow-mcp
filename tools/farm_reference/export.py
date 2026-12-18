"""Writes data/farm-reference.json: which creatures drop each profession
reagent, at what rate, at which level and in which zone, so an answer can
say where a profession's materials drop for a character's level
(wow_forever_coach.farm), and who saw it drop on Forever.

Every drop row carries its source (`src`) and its rate, from three:

- `codex`: Polestar's release Codex at tools/polestar-tag
  (tools/polestar_codex.py, GPL-3.0; its data notice
  Polestar_Codex/LICENSE-DATA.txt). Items*.lua: each item's `d` sources
  (creature, drop percent, instance, provenance letters: `l` Polestar's own
  recordings on Forever, `e` the Forever client, `q` Questie, `p` pfQuest,
  `w` web databases, `a` AtlasLoot, the letters of
  Polestar/Lookup/Codex.lua FROM); Npcs*.lua: each creature's level range,
  elite flag and spawn points per uiMap; Zones*.lua: the uiMap names.
- `polestar`: Polestar's loot recordings on Forever at the same tag
  (data/codex/recorded.json in the checkout, GPL-3.0): every creature a
  reagent was looted from, with the loot windows recorded on it, the
  players who saw the drop (`voters`), Polestar's trust flag and its chance
  when it has one. The Codex's drop list of an item leaves recorded drops
  out: at v0.5.0.2 its 11 rows for Ironweb Spider Silk are all dungeon
  creatures, while the recordings hold Searing Lava Spider (9.09% over 465
  windows) and Plague Lurker and Carrion Lurker in Western Plaguelands
  (seen by 4 players each). Every recorded row is kept, Polestar's
  untrusted ones too: the answer says how many saw it.
- `foreverdb`: ForeverDB.net's boss loot seen in Forever (Data/Loot.lua,
  data/foreverdb/item-sources.json `boss_loot`, GPL-3.0 with its attribution
  term): the chance over the looted kills.

The player's own loot is the fourth source, measured at answer time from
their records (wow_forever_coach.farm.own_rows), never bundled.

The reagents are those of every recipe in data/craft-reference.json. Skinning,
mining and herb nodes aren't loot windows here: the Codex doesn't hold them.

Stdlib only, the same file byte for byte on every run:

    python3 tools/polestar_codex.py /tmp/work      # -> /tmp/work/Polestar-<version>.zip
    python3 tools/farm_reference/export.py --codex /tmp/work/Polestar-<version>.zip --polestar <checkout>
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
FDB = ROOT / "data" / "foreverdb" / "item-sources.json"
RECORDED = Path("data") / "codex" / "recorded.json"  # in the Polestar checkout
SRCS = ("codex", "polestar", "foreverdb")
SCHEMA = 2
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


def _slug(name: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in name.lower().replace("'", "")).split())


def build(zip_path: Path, recorded: dict, fdb: dict) -> dict:
    want = reagents()
    items, names = PC.member(zip_path, r"Polestar_Codex/Items\d+\.lua", ("item",))
    npc_recs, npc_names = PC.member(zip_path, r"Polestar_Codex/Npcs\d+\.lua", ("npc",))
    _, zones = PC.member(zip_path, r"Polestar_Codex/Zones\d+\.lua", ("zone",))
    fdb_names = fdb.get("boss_loot_instances") or {}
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
            drops.append({"npc": int(p[0]), "src": "codex",
                          "pct": _num(p[1]) if len(p) > 1 and p[1] else None,
                          "instance": p[2] if len(p) > 2 else "", "from": p[3] if len(p) > 3 else ""})
        for npc, rec in sorted((recorded.get("drops") or {}).items(), key=lambda kv: int(kv[0])):
            got = (rec.get("items") or {}).get(str(item))
            if not got or not npc.isdigit():
                continue
            inst = (npc_recs.get(int(npc)) or ["", "", "", "", ""])[4:5] or [""]
            drops.append({"npc": int(npc), "src": "polestar", "pct": got.get("chance"), "instance": inst[0] or "",
                          "voters": got.get("voters"), "windows": rec.get("windows"),
                          "trusted": got.get("trusted") is True})
        for inst_id, npc, pct, kills, saw in (fdb.get("boss_loot") or {}).get(str(item)) or []:
            rec = npc_recs.get(int(npc)) or []
            inst = rec[4] if len(rec) > 4 and rec[4] else _slug(fdb_names.get(str(inst_id)) or str(inst_id))
            drops.append({"npc": int(npc), "src": "foreverdb", "pct": pct, "instance": inst,
                          **({"kills": kills} if kills else {}), **({"seen": saw} if saw else {})})
        if drops:
            seen.update(d["npc"] for d in drops)
            rows[str(item)] = {"name": names.get(item), "lines": sorted(want[item]),
                               "drops": [{k: v for k, v in d.items() if v not in (None, "")} for d in drops]}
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


def dump(doc: dict) -> str:
    """One line per reagent, creature and zone: a refresh's diff reads as the rows that moved."""
    parts = []
    for k, v in doc.items():
        if k in ("reagents", "npcs", "zones"):
            rows = ",\n".join(f" {json.dumps(i)}:{json.dumps(e, ensure_ascii=False, separators=(',', ':'))}"
                              for i, e in v.items())
            parts.append(f"{json.dumps(k)}:{{\n{rows}\n}}")
        else:
            parts.append(f"{json.dumps(k)}:{json.dumps(v, ensure_ascii=False, separators=(',', ':'))}")
    return "{" + ",\n".join(parts) + "}\n"


def check(path: Path) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    if doc.get("schema") != SCHEMA or not all(isinstance(doc.get(k), dict) and doc.get(k) for k in GUARDED):
        return [f"not a farm-reference file (schema {SCHEMA}, {', '.join(GUARDED)})"]
    bad = []
    for item, r in doc["reagents"].items():
        for d in r.get("drops") or []:
            if not isinstance(d, dict) or str(d.get("npc")) not in doc["npcs"]:
                bad.append(f"reagent {item}: a drop row without a creature in npcs: {d}")
            elif d.get("src") not in SRCS:
                bad.append(f"reagent {item}: creature {d['npc']}: source {d.get('src')!r} not one of {SRCS}")
            elif d["src"] != "codex" and d.get("pct") is None and not any(d.get(k) for k in ("voters", "kills",
                                                                                               "seen")):
                bad.append(f"reagent {item}: creature {d['npc']} ({d['src']}): no rate and no count")
    return bad[:20]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--codex", type=Path, help="tools/polestar_codex.py's release zip (tools/polestar-tag)")
    ap.add_argument("--polestar", type=Path, help="the Polestar checkout at tools/polestar-tag (its "
                    "data/codex/recorded.json: the loot recordings)")
    ap.add_argument("--foreverdb", type=Path, default=FDB, help="ForeverDB's boss loot (default: the committed file)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not a.codex or not a.polestar:
        ap.error("--codex and --polestar are required")
    recorded = json.loads((a.polestar / RECORDED).read_text(encoding="utf-8"))
    fdb = json.loads(a.foreverdb.read_text(encoding="utf-8"))
    got = build(a.codex, recorded, fdb)
    doc = {"schema": SCHEMA,
           "source": {"polestar_codex": {"tag": PC.tag(), "file": a.codex.name, "licence": "GPL-3.0",
                                         "notice": "Polestar_Codex/LICENSE-DATA.txt",
                                         "files": ["Polestar_Codex/Items*.lua", "Polestar_Codex/Npcs*.lua",
                                                   "Polestar_Codex/Zones*.lua"]},
                      "polestar_recorded": {"tag": PC.tag(), "file": str(RECORDED), "licence": "GPL-3.0",
                                            "sessions": (recorded.get("meta") or {}).get("sessions")},
                      "foreverdb": {"file": "data/foreverdb/item-sources.json boss_loot",
                                    "build": (fdb.get("source") or {}).get("build"),
                                    "credit": "Data from ForeverDB.net (https://foreverdb.net)",
                                    "licence": "GPL-3.0 with an attribution term: data/foreverdb/NOTICE.txt"},
                      "reagents_of": "data/craft-reference.json recipes"},
           "drop_row": {"npc": "creature", "src": "codex, polestar (its loot recordings) or foreverdb (boss loot)",
                        "pct": "drop percent per kill or loot window, absent when the source has none",
                        "instance": "instance key, absent in the open world",
                        "from": "codex: provenance letters (`provenance`)",
                        "voters": "polestar: players who saw it drop", "windows": "polestar: loot windows recorded "
                        "on the creature", "trusted": "polestar: its own trust flag",
                        "kills": "foreverdb: looted kills the chance stands on", "seen": "foreverdb: drops seen"},
           "provenance": FROM,
           "not_here": "skinning, mining and herb gathering: the Codex has no loot window for them",
           **got}
    lost = shrink_guard.shrunk(shrink_guard.committed(a.out), doc, list(GUARDED))
    if lost:
        print(f"{a.out}: tables lost rows, nothing written ({'; '.join(lost)}): tools/shrink_guard.py",
              file=sys.stderr)
        return 1
    a.out.write_text(dump(doc), encoding="utf-8")
    print(f"{a.out}: {len(got['reagents'])} reagents dropped by {len(got['npcs'])} creatures")
    bad = check(a.out)
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
