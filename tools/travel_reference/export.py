"""Writes data/travel-reference.json: the flight paths (where each one is,
which side may use it, where it flies and for how much) and who sells each
profession pattern, where, so an answer can say "Pattern: Mooncloth, 2g
from Qia in Winterspring (61.2, 37.2); fly to Everlook" (wow_forever_coach.travel).

Two sources, both in the required set (docs/design/coaching.md, decision 4):

- Forever's client tables on wago.tools (`--build`, by default the build
  data/kb/watch.json took): TaxiNodes (each node's name,
  continent and side: Flags bit 1 shows it on the Alliance flight map, bit
  2 on the Horde one) and TaxiPath (each direct flight and its fare in
  copper). The tables carry no flight time: TaxiPath has the fare only, and
  TaxiPathNode the track, not a speed. A flight's time is the character's
  own measured one (the Recorder's taxi and land records, wow_forever_coach.travel),
  never an estimate made here.
- Polestar's release zip at tools/polestar-tag (tools/polestar_codex.py,
  GPL-3.0; its Codex data notice Polestar_Codex/LICENSE-DATA.txt):
  Polestar_Codex/Recipes*.lua (each recipe item's vendors: NPC, copper per
  vendor stack, the limited-stock flag; the reputation it asks), Npcs*.lua
  (each vendor's name, side, title and first spawn: uiMap and map
  coordinates), Zones1.lua and Factions1.lua (names), and
  Polestar/Nav/TravelData.lua (each taxi node's uiMap and map coordinates,
  so a vendor's nearest flight path is a lookup in the same zone).

Stdlib only, the same file byte for byte on every run:

    python3 tools/polestar_codex.py /tmp/work      # -> /tmp/work/Polestar-<version>.zip
    uv run python tools/travel_reference/export.py --codex /tmp/work/Polestar-<version>.zip
    uv run python tools/travel_reference/export.py --check     # offline: the committed file
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import polestar_codex as PC  # noqa: E402 - tools/polestar_codex.py
import shrink_guard  # noqa: E402 - tools/shrink_guard.py

OUT = ROOT / "data" / "travel-reference.json"
def watched_build() -> str:
    """The client build the KB watch took (watch.json in the KB, tools/kb/watch.py)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from wow_forever_coach.kb import api  # noqa: PLC0415

    return api.document("watch.json")["client_build"]["known"]

TABLES = ("TaxiNodes", "TaxiPath")
GUARDED = ("taxi_nodes", "taxi_paths", "recipe_vendors", "npcs")
TRAVEL = "Polestar/Nav/TravelData.lua"
# TaxiNodes.Flags: shown on the Alliance flight map, on the Horde one.
ALLIANCE, HORDE = 0x1, 0x2
SIDE = {"A": "Alliance", "H": "Horde", "AH": "both"}
# A taxi row of TravelData.lua: id, continent, wx, wy, uiMapID, x, y, faction mask, name[, ...].
TRAVEL_ROW = re.compile(r'^\t\t\{(\d+),(\d+),[-\d.]+,[-\d.]+,(\d+),([-\d.]+),([-\d.]+),(\d+),"', re.M)


def i(v) -> int:
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def wago(table: str, build: str) -> list[dict]:
    sys.path.insert(0, str(ROOT))
    from wow_forever_coach.upstream import WAGO_URL, fetch_patiently, table_url

    body = fetch_patiently(table_url(WAGO_URL, table, build), timeout=180)
    if not body:
        raise SystemExit(f"wago.tools has no {table} for {build}")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    if not rows:
        raise SystemExit(f"wago.tools has no {table} rows for {build}")
    return rows


def unesc(s: str) -> str:
    """A Codex field's text: %XX escapes written out (Polestar/Lookup/Codex.lua unesc)."""
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), s)


def side_of(flags: int) -> str | None:
    a, h = bool(flags & ALLIANCE), bool(flags & HORDE)
    return "both" if a and h else "Alliance" if a else "Horde" if h else None


def taxi(nodes: list[dict], paths: list[dict], placed: dict[int, tuple], zones: dict[int, str]) -> tuple[dict, list]:
    """The nodes (name, continent, side, zone and map spot where Polestar places it) and the direct flights."""
    out = {}
    for r in sorted(nodes, key=lambda r: i(r["ID"])):
        nid = i(r["ID"])
        name = r["Name_lang"]
        spot = placed.get(nid)
        zone = zones.get(spot[0]) if spot else None
        row = {"name": name, "continent": i(r["ContinentID"]), "side": side_of(i(r["Flags"])),
               "zone": zone or (name.split(", ", 1)[1] if ", " in name else None)}
        if spot:
            row.update(map=spot[0], x=spot[1], y=spot[2])
        out[str(nid)] = row
    legs = sorted([i(p["FromTaxiNode"]), i(p["ToTaxiNode"]), i(p["Cost"])] for p in paths
                  if str(i(p["FromTaxiNode"])) in out and str(i(p["ToTaxiNode"])) in out)
    return out, legs


def placed_nodes(zip_path: Path) -> dict[int, tuple]:
    """taxi node -> (uiMapID, x, y) from Polestar's TravelData.lua."""
    with zipfile.ZipFile(zip_path) as z:
        text = z.read(TRAVEL).decode("utf-8")
    block = text[text.index("taxi = {"):]
    block = block[:block.index("\n\t},")]
    got = {int(m.group(1)): (int(m.group(3)), float(m.group(4)), float(m.group(5))) for m in TRAVEL_ROW.finditer(block)}
    if not got:
        raise SystemExit(f"{zip_path}: {TRAVEL} has no taxi rows")
    return got


def vendors(zip_path: Path) -> tuple[dict, dict, dict, dict]:
    """(recipe item -> its vendors, npc -> where it stands, uiMapID -> zone name, faction id -> name)."""
    recs, items = PC.member(zip_path, r"Polestar_Codex/Recipes\d+\.lua", ("recipe",))
    _, zones = PC.member(zip_path, r"Polestar_Codex/Zones\d+\.lua", ("zone",))
    _, factions = PC.member(zip_path, r"Polestar_Codex/Factions\d+\.lua", ("faction",))
    npc_recs, npc_names = PC.member(zip_path, r"Polestar_Codex/Npcs\d+\.lua", ("npc",))
    out: dict[str, dict] = {}
    want: set[int] = set()
    for item, r in sorted(recs.items()):
        if len(r) < 7 or not r[5].isdigit():
            continue  # no profession skill line: a class book, not a pattern
        sold = []
        for s in r[7:]:
            if not s.startswith("v"):
                continue
            f = s[1:].split(",")
            if not f[0].isdigit():
                continue
            # A vendor the Codex names without a price: still where the pattern is, its price unknown.
            sold.append({"npc": int(f[0]), **({"copper": int(f[1])} if len(f) > 1 and f[1].isdigit() else {}),
                         **({"limited": True} if len(f) > 2 and f[2] == "1" else {}),
                         # Provenance letter l: Polestar's own recordings saw this vendor sell it on Forever (the
                         # others come from Classic's databases, Questie and pfQuest, which Forever may have moved).
                         **({"recorded": True} if len(f) > 3 and "l" in f[3] else {})})
            want.add(int(f[0]))
        if not sold:
            continue
        row = {"name": items.get(item), "line": int(r[5]), **({"skill": int(r[6])} if r[6].isdigit() else {}),
               "vendors": sorted(sold, key=lambda v: (not v.get("recorded"), v.get("copper") is None,
                                                      v.get("copper") or 0, v["npc"]))}
        if r[3].isdigit() and r[4].isdigit():
            row["rep"] = {"faction": int(r[3]), "name": factions.get(int(r[3])), "standing": int(r[4])}
        out[str(item)] = row
    npcs: dict[str, dict] = {}
    for n in sorted(want):
        rec = npc_recs.get(n)
        if not rec:
            npcs[str(n)] = {"name": npc_names.get(n)}
            continue
        row = {"name": npc_names.get(n), **({"side": SIDE[rec[2]]} if rec[2] in SIDE else {})}
        title = next((unesc(f[1:]) for f in rec[7:] if f.startswith("t")), None)
        if title:
            row["title"] = title
        spawn = next((f.split(",") for f in rec[7:] if f[:1].isdigit()), None)
        if spawn and len(spawn) >= 4 and spawn[0].isdigit():
            m = int(spawn[0])
            # Tenths of a percent; Polestar v0.4.5.2 gives some a decimal ("417.3": 41.73).
            row.update(map=m, zone=zones.get(m), x=round(float(spawn[2]) / 10, 2), y=round(float(spawn[3]) / 10, 2))
        npcs[str(n)] = row
    return out, npcs, zones, factions


def check(path: Path) -> list[str]:
    """What's wrong with the committed file (offline): its shape, and every reference resolving."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    if doc.get("schema") != 1 or not all(isinstance(doc.get(k), dict | list) and doc.get(k) for k in GUARDED):
        return [f"not a travel-reference file (schema 1, {', '.join(GUARDED)})"]
    bad = []
    nodes = doc["taxi_nodes"]
    for f, t, c in doc["taxi_paths"]:
        if str(f) not in nodes or str(t) not in nodes or c < 0:
            bad.append(f"taxi path {f} -> {t}: an unknown node or a negative fare")
    for item, r in doc["recipe_vendors"].items():
        for v in r.get("vendors") or []:
            if str(v["npc"]) not in doc["npcs"]:
                bad.append(f"recipe {item}: vendor {v['npc']} not in npcs")
        if not r.get("vendors"):
            bad.append(f"recipe {item}: no vendor")
    return bad[:20]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--codex", type=Path, help="tools/polestar_codex.py's release zip (tools/polestar-tag)")
    ap.add_argument("--build", help="Forever's client build (default: data/kb/watch.json's, the watched one)")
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
    build = a.build or watched_build()
    tag = PC.tag()
    recipes, npcs, zones, _ = vendors(a.codex)
    nodes, legs = taxi(wago("TaxiNodes", build), wago("TaxiPath", build), placed_nodes(a.codex), zones)
    doc = {
        "schema": 1,
        "source": {
            "client_tables": {"via": "wago.tools", "product": "wowf", "build": build, "tables": list(TABLES),
                              "note": "Game data (c) Blizzard Entertainment, used as facts"},
            "polestar_codex": {"tag": tag, "file": a.codex.name, "licence": "GPL-3.0",
                               "notice": "Polestar_Codex/LICENSE-DATA.txt",
                               "files": ["Polestar_Codex/Recipes*.lua", "Polestar_Codex/Npcs*.lua",
                                         "Polestar_Codex/Zones*.lua", "Polestar_Codex/Factions*.lua", TRAVEL],
                               "note": "recipe vendors (copper per vendor stack, limited flag, recorded on Forever by "
                                       "Polestar or only in Classic's databases, reputation asked), "
                                       "the vendors' spots, and each taxi node's map spot"},
        },
        "flight_time": "not in the client tables: TaxiPath carries the fare only. A flight's time is the "
                       "character's own measured one (the Recorder's taxi and land records), with its count.",
        "taxi_nodes": nodes,
        "taxi_paths": legs,
        "recipe_vendors": recipes,
        "npcs": npcs,
    }
    lost = shrink_guard.shrunk(shrink_guard.committed(a.out), doc, list(GUARDED))
    if lost:
        print(f"{a.out}: tables lost rows, nothing written ({'; '.join(lost)}): tools/shrink_guard.py",
              file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(nodes)} taxi nodes, {len(legs)} taxi paths, {len(recipes)} recipes sold by "
          f"{len(npcs)} vendors, build {build}")
    bad = check(a.out)
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
