"""Publish the scored profiles and their recipe without requiring a running server."""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.level_weights.cap import PRIORITIES, SCHOOLS  # noqa: E402
from wow_forever_coach import __version__, gearexport, source_tag_url  # noqa: E402

DATA = ROOT / "data"
SCHEMA = 1


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def pack():
    data = read("level-weights.json")
    judgments = read("level-weights-judgments.json")
    base = source_tag_url().replace("/tree/", "/blob/") + "/"
    sources = {"level": base + "tools/level_weights/export.py", "levelling": base + "wow_forever_coach/leveleasy.py",
               "healing": base + "data/level-weights-heal60.json", "tank": base + "data/level-weights-tank60.json",
               "sim60": base + "data/level-weights-sim60.json", "cap": base + "tools/level_weights/cap.py",
               "priorities": "https://foreverbattlegrounds.com/gearing/"}
    rows = {r["id"]: r for r in judgments["rows"]}
    specs, imports = {}, {}
    for name, spec in sorted(data["specs"].items()):
        cls, key = name.split("/")
        healer = data["inputs"][name]["kind"] == "healer"
        priority = PRIORITIES[cls][key].split()
        profiles = []
        flb = {mode: gearexport.flb_string(cls, key, mode) for mode in ("pve", "pvp")}
        for bracket in [*spec["brackets"], *({"from": 60, "to": 60, "mode": m, "weights": w}
                                            for m, w in spec["cap"].items())]:
            lo, hi, mode = bracket["from"], bracket["to"], bracket.get("mode", "lvl")
            weights = gearexport.bracket_weights(cls, key, mode, hi)
            stats = {}
            for stat, weight in weights.items():
                kind, refs = "computed", ["level", "levelling"]
                recipe = bracket.get("judged", {}).get(stat)
                if mode == "lvl" and cls == "HUNTER" and stat == "ap":
                    recipe = bracket.get("judged", {}).get("str")
                if recipe:
                    kind = "judged" if stat in ("wand", "str", "ap") else "ranked"
                    refs += [r for r in spec["judgments"] if rows[r]["levels"][0] <= hi and rows[r]["levels"][1] >= lo]
                if mode != "lvl":
                    refs = ["cap", "healing" if healer else "sim60"]
                    if key == "protection":
                        refs.append("tank")
                    if mode == "pvp" and (stat in priority or stat in ("sta", "dmgheal")
                                           or (stat in SCHOOLS and "sp" in priority)):
                        kind = "ranked" if stat in priority else "judged"
                        refs.append("priorities")
                stats[stat] = {"weight": weight, "kind": kind, "sources": refs}
                if recipe:
                    stats[stat]["recipe"] = recipe
            label = f"{name} {lo}-{hi}" if lo != hi else f"{name} 60 {mode.upper()}"
            pawn = gearexport.pawn_string(cls, key, mode, hi)
            pawn = pawn.replace(f'"{gearexport.profile_name(mode)}"', f'"wow-forever-coach {label}"', 1)
            profiles.append({"from": lo, "to": hi, "mode": mode, "stats": stats, "pawn": pawn})
        specs[name] = profiles
        imports[name] = flb
    return {"schema": SCHEMA, "version": __version__, "license": "GPL-3.0-only", "sources": sources,
            "judgments": rows, "ruleset": judgments["ruleset"], "inputs": data["source"],
            "rules": data["rules"], "rule_sources": data["rule_sources"],
            "specs": specs, "flb": imports}


def lua(v):
    if isinstance(v, dict):
        return "{\n" + ",\n".join(f"[{lua(k)}]={lua(val)}" for k, val in v.items()) + "\n}"
    if isinstance(v, list):
        return "{" + ",".join(lua(x) for x in v) + "}"
    if v is None:
        return "nil"
    return json.dumps(v, ensure_ascii=False)


def as_page(doc):
    parts = []
    for name, profiles in doc["specs"].items():
        stats = sorted(set().union(*(p["stats"] for p in profiles)))
        parts.extend([f"## {name}", "", "| Stat | " + " | ".join(
            f"{p['from']}–{p['to']}" if p["mode"] == "lvl" else "60 " + p["mode"].upper() for p in profiles) + " |",
            "| " + " | ".join(["---"] * (len(profiles) + 1)) + " |"])
        for stat in stats:
            values = [str(p["stats"].get(stat, {}).get("weight", 0)) for p in profiles]
            parts.append(f"| {stat} | " + " | ".join(values) + " |")
        parts += ["", "<details>", "<summary>Copy addon imports</summary>", ""]
        strings = [("Forever Leveling BiS · " + mode.upper(), val) for mode, val in doc["flb"][name].items()]
        strings += [(f"Pawn · {p['from']}–{p['to']} · {p['mode'].upper()}", p["pawn"]) for p in profiles]
        for label, val in strings:
            parts.extend([label, "", "```text", val, "```", ""])
        parts += ["</details>", ""]
    return "\n".join(parts)


def write(target, doc):
    data = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    tables = {name: [{**{k: p[k] for k in ("from", "to", "mode")},
                      "weights": {k: v["weight"] for k, v in p["stats"].items()}} for p in ps]
              for name, ps in doc["specs"].items()}
    imports = []
    for name, ps in doc["specs"].items():
        imports += [name, *doc["flb"][name].values(), *(p["pawn"] for p in ps), ""]
    method = (ROOT / "docs/level-weights.md").read_text()
    docs = source_tag_url().replace("/tree/", "/blob/") + "/docs/"
    method = re.sub(r"\]\((?!https?://|#)([^)]+)\)", lambda m: "](" + urljoin(docs, m[1]) + ")", method)
    method += "\n## Judgment table\n\n| Build | Judgment | Evidence |\n|---|---|---|\n"
    for r in doc["judgments"].values():
        refs = ", ".join(f"[{i}]({s['url']})" for i, s in enumerate(r["sources"], 1))
        method += f"| {r.get('spec') or r['role']} | {r['sentence']} | {refs} |\n"
    schema = ("Schema 1. specs maps CLASS/spec to eight profiles with inclusive from/to levels and mode lvl, pve "
              "or pvp. Each stats entry gives score per point, kind (computed, ranked or judged), and source keys "
              "resolved in sources or judgments. A missing stat adds zero. Rating weights are per rating, weapon "
              "weights per DPS. flb holds two multi-bracket imports per spec. Each profile has its own Pawn string. "
              "ruleset records the patch facts and dates. weights.lua returns a table with schema and specs. "
              "recipe contains the captured inputs, simulator measurements, judgments and generation code. "
              "Original pack content is GPL-3.0-only. See LICENSE and "
              "THIRD_PARTY.md for the simulator and game-data notices.\n")
    files = {"weights.json": data, "weights.lua": "return " + lua({"schema": SCHEMA, "specs": tables}) + "\n",
             "imports.txt": "\n".join(imports), "METHOD.md": method, "README.txt": schema,
             "LICENSE": (ROOT / "LICENSE").read_text(), "THIRD_PARTY.md": (ROOT / "THIRD_PARTY.md").read_text()}
    recipe = ["data/level-weights.json", "data/level-weights-sim60.json", "data/level-weights-heal60.json",
              "data/level-weights-tank60.json", "data/level-weights-judgments.json", "wow_forever_coach/leveleasy.py",
              "wow_forever_coach/levelspecs.py", "tools/level_weights/export.py", "tools/level_weights/cap.py",
              "tools/level_weights/heal60.py", "tools/level_weights/tank60.py"]
    files.update({"recipe/" + name: (ROOT / name).read_text() for name in recipe})
    effects = read("item-effects.json")["specs"]
    files["recipe/damage-baselines.json"] = json.dumps({
        name: {k: profile[k] for k in ("base_dps", "dps_per_point")} for name, profile in effects.items()
    }, indent=1) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in files.items():
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            archive.writestr(entry, content.encode(), compress_type=zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--page", action="store_true", help="print the tables and import blocks as Markdown")
    options = parser.parse_args()
    document = pack()
    write(options.out, document)
    if options.page:
        print(as_page(document))
