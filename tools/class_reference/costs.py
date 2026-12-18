"""Writes data/spell-costs.json: what each spell a character can learn costs
in mana and how long it takes, from Forever's client tables on wago.tools
(product wowf) at the build data/class-reference.json was read at, through
the same fetch as tools/class_reference/export.py.

Which spells: every spell data/class-reference.json lists (trainer ranks,
talents), as tools/class_reference/cooldowns.py. Per spell, when it has a
mana cost or a cast to time:

- `mana`: SpellPower.ManaCost (OrderIndex 0, PowerType 0: mana), `pct`: its
  PowerCostPct (per cent of the class's base mana);
- `school`: SpellMisc.SchoolMask; `cast_ms`: SpellCastTimes.Base;
  `dur_ms`: SpellDuration.Duration (a damage over time spell's or a
  channel's length; -1 until cancelled); `channel`: 1 when
  SpellMisc.Attributes_1 has a channel bit (0x4, 0x40).

`cost_mods`: a spell whose aura changes every spell's mana cost of some
schools (SpellEffect 6, aura 72: per cent, aura 73: flat), [aura, school
mask, amount] each: Shadowform's -50% on Shadow spells.

Read by wow_forever_coach.manacut: what a "spells cost less" on-use effect saves.

    uv run python tools/class_reference/costs.py          # fetch and write
    uv run python tools/class_reference/costs.py --check  # offline: the file matches class-reference.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

REF = ROOT / "data" / "class-reference.json"
OUT = ROOT / "data" / "spell-costs.json"
TABLES = ("SpellPower", "SpellMisc", "SpellCastTimes", "SpellDuration", "SpellEffect")
CHANNEL = 0x4 | 0x40  # SpellMisc.Attributes_1: SPELL_ATTR1_IS_CHANNELLED, SPELL_ATTR1_IS_SELF_CHANNELLED
COST_AURAS = {72: "pct", 73: "flat"}  # SPELL_AURA_MOD_POWER_COST_SCHOOL_PCT, _SCHOOL


def _cooldowns():
    spec = importlib.util.spec_from_file_location("class_reference_cooldowns", Path(__file__).with_name("cooldowns.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _i(v) -> int:
    try:
        return int(float(v or 0))
    except ValueError:
        return 0


def build_doc(ref: dict, t: dict[str, list[dict]]) -> dict:
    want = _cooldowns().wanted(ref)
    power = {_i(r["SpellID"]): r for r in t["SpellPower"] if r["OrderIndex"] == "0" and _i(r["PowerType"]) == 0}
    misc = {_i(r["SpellID"]): r for r in t["SpellMisc"] if r.get("DifficultyID") in ("0", "")}
    cast = {r["ID"]: _i(r["Base"]) for r in t["SpellCastTimes"]}
    dur = {r["ID"]: _i(r["Duration"]) for r in t["SpellDuration"]}
    spells, mods = {}, {}
    for sid in sorted(want):
        p, m = power.get(sid, {}), misc.get(sid)
        if m is None:
            continue
        row = {"mana": _i(p.get("ManaCost")), "pct": _i(p.get("PowerCostPct")), "school": _i(m["SchoolMask"]),
               "cast_ms": max(0, cast.get(m["CastingTimeIndex"], 0)), "dur_ms": dur.get(m["DurationIndex"], 0),
               "channel": int(bool(_i(m["Attributes_1"]) & CHANNEL))}
        if row["mana"] or row["pct"]:
            spells[str(sid)] = row
    for e in t["SpellEffect"]:
        sid, aura = _i(e["SpellID"]), _i(e["EffectAura"])
        if sid in want and _i(e["Effect"]) == 6 and aura in COST_AURAS:
            mods.setdefault(str(sid), []).append([aura, _i(e["EffectMiscValue_0"]), _i(float(e["EffectBasePointsF"]))])
    build = ref["source"]["client"]["build"]
    return {"schema": 1,
            "source": {"client": {"build": build, "product": "wowf", "tables": list(TABLES)},
                       "spells_from": "data/class-reference.json (trainer ranks and talents)",
                       "note": "spells: mana (flat), pct (of base mana), school mask, cast_ms, dur_ms, channel; "
                               "cost_mods: [aura 72 per cent | 73 flat, school mask, amount]"},
            "spells": spells, "cost_mods": dict(sorted(mods.items(), key=lambda kv: int(kv[0])))}


def check(ref: dict, doc: dict) -> list[str]:
    bad = []
    if doc["source"]["client"]["build"] != ref["source"]["client"]["build"]:
        bad.append(f"build {doc['source']['client']['build']} is not class-reference's "
                   f"{ref['source']['client']['build']}: rerun tools/class_reference/costs.py")
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="offline: the file matches data/class-reference.json")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    ref = json.loads(REF.read_text(encoding="utf-8"))
    if a.check:
        bad = check(ref, json.loads(a.out.read_text(encoding="utf-8"))) if a.out.exists() else [f"{a.out} is missing"]
        for b in bad:
            print(b)
        if not bad:
            print("up to date: spell costs")
        return 1 if bad else 0
    spec = importlib.util.spec_from_file_location("class_reference_export", Path(__file__).with_name("export.py"))
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)  # tools/class_reference/export.py: the one fetch
    build = ref["source"]["client"]["build"]
    doc = build_doc(ref, {name: export.wago_rows(name, build) for name in TABLES})
    a.out.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(doc['spells'])} spells with a mana cost, {len(doc['cost_mods'])} cost modifiers, build {build}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
