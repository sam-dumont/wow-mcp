"""Regenerate data/wowsims-talents.json from WowSimsExporter's Forever table.

WowSimsExporter (wowsims/exporter, MIT) saves a character's talents as the
wowsims sim's positional string: digit i of tree t is the i-th talent of tree
t in wowsims/forever's ui/sim/talents/trees/<class>.json, which the addon
maps to Forever's TraitDefinition IDs in Flavors/Forever/Talents.lua
(between its GENERATED markers). The shipper's talent events carry that
string; the server reads it back to talents with this table.

Usage: python tools/wowsims_talents.py EXPORTER SIM [--check]

Read the trees at the repository's simulator pin. Check their positional IDs
against the exporter's actual encoder before accepting a new table.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "wowsims-talents.json"


def parse(lua: str) -> tuple[str, dict[str, list[list[int]]]]:
    block = lua.split("-- BEGIN GENERATED TALENTS", 1)[1].split("-- END GENERATED TALENTS", 1)[0]
    source = re.search(r"-- Source: (\S+)", block)
    classes: dict[str, list[list[int]]] = {}
    for m in re.finditer(r"\n    ([A-Z]+) = \{(.*?)\n    \},", block, re.S):
        classes[m.group(1)] = [[int(x) for x in re.findall(r"\d+", row)]
                               for row in re.findall(r"\{([\d,\s]+)\}", m.group(2))]
    return (source.group(1) if source else "unknown"), classes


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exporter", type=Path)
    parser.add_argument("sim", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv[1:])
    repo = args.exporter
    _, encoded = parse((repo / "Flavors" / "Forever" / "Talents.lua").read_text(encoding="utf-8"))
    pin = (OUT.parents[1] / "tools/item_effects/wowsims-forever-commit").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}", pin):
        raise ValueError("invalid WoWSims Forever pin")
    source = f"wowsims/forever@{pin[:12]}"
    classes = {}
    for cls in encoded:
        path = f"ui/sim/talents/trees/{cls.lower()}.json"
        data = subprocess.check_output(["git", "-C", str(args.sim), "show", f"{pin}:{path}"])
        classes[cls] = [[t["definitionId"] for t in tree["talents"]] for tree in json.loads(data)]
        if classes[cls] != encoded[cls]:
            print(f"{cls}: simulator and exporter disagree on talent positions", file=sys.stderr)
            return 1
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True,
                            text=True, check=False).stdout.strip() or "unknown"
    if len(classes) != 9 or any(len(t) != 3 for t in classes.values()):
        print(f"unexpected table: {sorted(classes)}", file=sys.stderr)
        return 1
    doc = {"about": "WowSimsExporter's Forever talent order (Flavors/Forever/Talents.lua): "
                    "class -> three trees -> TraitDefinition IDs, digit order of its talent string. "
                    "MIT, THIRD_PARTY.md.",
           "exporter": f"wowsims/exporter@{commit}", "sim": source, "classes": classes}
    output = json.dumps(doc, indent=1) + "\n"
    if args.check:
        if OUT.read_text(encoding="utf-8") != output:
            print(f"{OUT} differs from the pinned talent trees", file=sys.stderr)
            return 1
    else:
        OUT.write_text(output, encoding="utf-8")
    print(f"{OUT}: {sum(len(r) for t in classes.values() for r in t)} talents, {source}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
