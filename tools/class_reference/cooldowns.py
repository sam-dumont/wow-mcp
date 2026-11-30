"""Writes data/spell-cooldowns.json: the cooldown of every spell a
character can learn, its own (RecoveryTime) and its category's
(CategoryRecoveryTime), in milliseconds, from Forever's client tables on
wago.tools (product wowf) at the build data/class-reference.json was read
at, through the same fetch as tools/class_reference/export.py.

Which spells: the client's learnable ones (SkillLineAbility: class
abilities, racials, weapon skills such as Shoot, professions) and every
spell data/class-reference.json lists (trainer ranks, talents). One that
SpellCooldowns has with a cooldown is in `spells`; one it has no cooldown
for is in `none` (the client gives it none). Left out: items' use spells,
toys and pets' spells (no learnable skill line): a fight that casts one
reads its cooldown unknown, never "none". A class-reference spell neither
table knows is in `missing`, unknown too.

    uv run python tools/class_reference/cooldowns.py          # fetch and write
    uv run python tools/class_reference/cooldowns.py --check  # offline: the file matches class-reference.json

`date` is the day the spells last changed: a rerun that reads the same rows
keeps the file's bytes.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

REF = ROOT / "data" / "class-reference.json"
OUT = ROOT / "data" / "spell-cooldowns.json"


def wanted(ref: dict) -> set[int]:
    """Every spell id a class can cast that the class reference lists."""
    ids = set()
    for c in ref["classes"].values():
        ids |= {int(r["id"]) for rows in c["spells"].values() for r in rows}
        ids |= {int(t["spell"]) for t in c["talents"].values() if t.get("spell")}
    return ids


def build_doc(ref: dict, rows: list[dict], learnable: set[int], old: dict | None) -> dict:
    want = wanted(ref)
    cd = {int(r["SpellID"]): [int(r["RecoveryTime"] or 0), int(r["CategoryRecoveryTime"] or 0)]
          for r in rows if r.get("DifficultyID") in ("0", "")}
    known = want | learnable
    spells = {str(k): cd[k] for k in sorted(known) if k in cd and max(cd[k]) > 0}
    none = sorted(k for k in known if str(k) not in spells and (k in cd or k in learnable))
    missing = sorted(want - learnable - set(cd))
    same = old and old.get("spells") == spells and old.get("none") == none and old.get("missing") == missing
    build = ref["source"]["client"]["build"]
    return {"schema": 1,
            "source": {"client": {"build": build, "product": "wowf",
                                  "tables": ["SpellCooldowns", "SkillLineAbility"]},
                       "spells_from": "the client's learnable spells (SkillLineAbility) and data/class-reference.json",
                       "note": "spells: [own cooldown, category cooldown] in milliseconds; none: no cooldown; "
                               "missing, and any spell in neither: unknown"},
            "date": old["date"] if same else datetime.now(UTC).strftime("%Y-%m-%d"),
            "spells": spells, "none": none, "missing": missing}


def check(ref: dict, doc: dict) -> list[str]:
    """What is wrong with the bundled file against the class reference (offline)."""
    bad = []
    if doc["source"]["client"]["build"] != ref["source"]["client"]["build"]:
        bad.append(f"build {doc['source']['client']['build']} is not class-reference's "
                   f"{ref['source']['client']['build']}: rerun tools/class_reference/cooldowns.py")
    have = {int(k) for k in doc["spells"]} | set(doc["none"]) | set(doc["missing"])
    if lost := wanted(ref) - have:
        bad.append(f"{len(lost)} of class-reference's spells are not in it: rerun tools/class_reference/cooldowns.py")
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="offline: the file matches data/class-reference.json")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    ref = json.loads(REF.read_text(encoding="utf-8"))
    old = json.loads(a.out.read_text(encoding="utf-8")) if a.out.exists() else None
    if a.check:
        bad = check(ref, old) if old else [f"{a.out} is missing"]
        for b in bad:
            print(b)
        if not bad:
            print("up to date: spell cooldowns")
        return 1 if bad else 0
    import importlib.util

    spec = importlib.util.spec_from_file_location("class_reference_export", Path(__file__).with_name("export.py"))
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)  # tools/class_reference/export.py: the one fetch
    build = ref["source"]["client"]["build"]
    learnable = {int(r["Spell"]) for r in export.wago_rows("SkillLineAbility", build)}
    doc = build_doc(ref, export.wago_rows("SpellCooldowns", build), learnable, old)
    a.out.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(doc['spells'])} with a cooldown, {len(doc['none'])} none, {len(doc['missing'])} missing, "
          f"build {doc['source']['client']['build']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
