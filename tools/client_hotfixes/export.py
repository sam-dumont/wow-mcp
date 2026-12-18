"""Writes data/client-hotfixes.json: the rows of Forever's hotfix cache that
the daily exports lay over wago.tools' client tables.

Forever changes game data by hotfix: the server pushes the changed rows at
login and the client keeps them in `_forever_/Cache/ADB/<locale>/DBCache.bin`.
wago.tools exports the client's files, where those rows are encrypted, so a
hotfix never reaches its tables, at any build: the 8 December 2026 hotfix cut
the Merchant's Favor recipes' reagents (Black Sandals: 6 Bolt of Runecloth,
was 10), and SpellReagents at 1.60.1.71346 still says 10. The cache does
(push 114720).

Only the tables a daily export reads, as identifiers and numbers (the CSV's
shape, one row per record id, null for a row the hotfix removed):

- SpellReagents (tools/craft_reference/export.py): a recipe's reagents and
  counts; a count of 0 drops the reagent (Nethergeld Shoulders' Greater
  Nether Essence).

The cache is a game client's file, so this export is manual
(tools/kb/rebuild.py): rerun it with the client logged in at the watched
build, then the daily exports. Until then the file keeps its build, the rest of the
update lands, and data_status and the watch's issue name it (tools/kb/watch.py lag_issue).

    uv run python tools/client_hotfixes/export.py \\
        --dbcache "/Applications/World of Warcraft/_forever_/Cache/ADB/enUS/DBCache.bin"
    uv run python tools/client_hotfixes/export.py --check    # offline: the committed file

Game data (c) Blizzard Entertainment, used as facts.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "game_items"))
import export as gi  # noqa: E402 - tools/game_items/export.py: the cache reader

OUT = ROOT / "data" / "client-hotfixes.json"
def watched_build() -> str:
    """The client build the KB watch took (watch.json in the KB, tools/kb/watch.py)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from wow_forever_coach.kb import api  # noqa: PLC0415

    return api.document("watch.json")["client_build"]["known"]

# WoWDBDefs' table hash and Forever 1.60's layout of each table (SpellReagents 1A6A7F6E: the spell, eight
# reagents, their counts, recraft counts and sources; checked on the cache's rows against the files', 2026-12-10).
TABLES = {
    0xAB66C99F: ("SpellReagents", "<i8i8h8h8B",
                 ("SpellID", *(f"Reagent_{k}" for k in range(8)), *(f"ReagentCount_{k}" for k in range(8)),
                  *(f"ReagentRecraftCount_{k}" for k in range(8)), *(f"ReagentSource_{k}" for k in range(8)))),
}


def build_of(path: Path) -> str:
    """The cache's full build: its header's number on the watched build's version."""
    data = path.read_bytes()[:12]
    if data[:4] != b"XFTH":
        raise SystemExit(f"{path}: not a hotfix cache")
    n = struct.unpack_from("<I", data, 8)[0]
    known = watched_build()
    return f"{known.rsplit('.', 1)[0]}.{n}"


def check(doc: dict) -> list[str]:
    bad = []
    if doc.get("schema") != 1 or not (doc.get("source") or {}).get("build"):
        return ["not a client-hotfixes file (schema 1, source.build)"]
    for _h, (name, _fmt, fields) in TABLES.items():
        rows = doc.get(name)
        if not isinstance(rows, dict) or not rows:
            bad.append(f"{name}: no rows")
            continue
        for rid, r in rows.items():
            if r is not None and (r.get("ID") != rid or set(r) != {"ID", *fields}):
                bad.append(f"{name} {rid}: not a row of its layout")
    return bad[:20]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dbcache", type=Path, help="a Forever client's DBCache.bin at the watched build")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(json.loads(a.out.read_text(encoding="utf-8")))
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    if not a.dbcache:
        ap.error("--dbcache is required")
    build = build_of(a.dbcache)
    rows = gi.hotfix_effects(a.dbcache, TABLES)
    doc = {"schema": 1,
           "source": {"hotfix_cache": "DBCache.bin", "build": build,
                      "tables": {name: len(r) for name, r in rows.items()},
                      "note": "rows of a Forever client's hotfix cache, laid over wago.tools' tables of the same "
                              "build by the daily exports; game data (c) Blizzard Entertainment, used as facts"},
           **{name: dict(sorted(r.items(), key=lambda kv: int(kv[0]))) for name, r in rows.items()}}
    bad = check(doc)
    if bad:
        for b in bad:
            print(b, file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: build {build}, " + ", ".join(f"{n} {name} rows" for name, n in doc["source"]["tables"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
