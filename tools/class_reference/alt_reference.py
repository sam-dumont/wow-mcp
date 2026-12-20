"""What a new alt is made of, from Forever's client tables: which classes
each race can make (CharBaseInfo), its side (ChrRaces.Alliance), its racial
abilities (SkillLineAbility on the race's racial skill line, the text from
Spell with its numbers filled from SpellEffect and SpellDuration), and the
bags a main can send it (ItemSparse: InventoryType 18, not bound on pickup),
each with its kind from Item's class and subclass (a plain bag, or a soul,
herb, enchanting, mining, skinning, engineering or reagent bag, a quiver or
an ammo pouch: those hold one kind of item). Read by wowstats.prealt (class_guide's `alt` answer).

The tables come from wago.tools (product wowf) at the build
data/class-reference.json was read at, so a client build that moves the class
reference moves this file in the same run (tools/kb/rebuild.py).

    uv run python tools/class_reference/alt_reference.py           # fetch and write data/alt-reference.json
    uv run python tools/class_reference/alt_reference.py --check   # offline: the file's build is class-reference's

`date` is the day the rows last changed: a rerun that reads the same rows keeps the file's bytes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

REF = ROOT / "data" / "class-reference.json"
OUT = ROOT / "data" / "alt-reference.json"
TABLES = ["CharBaseInfo", "ChrRaces", "ChrClasses", "SkillLine", "SkillLineAbility", "SpellName", "Spell",
          "SpellEffect", "SpellMisc", "SpellDuration", "ItemSparse", "Item"]
CRAFT = ROOT / "data" / "craft-reference.json"
# Item.ClassID 7 (Trade Goods) subclasses a gathering profession (or disenchanting) yields: which profession's
# output a recipe's reagent is, for a pair that feeds the main's crafts (wowstats.prealt).
TRADE_GOODS = "7"
YIELD = {"7": "Mining", "9": "Herbalism", "6": "Skinning", "12": "Enchanting"}
BAG_INV = "18"
# Item (ClassID, SubclassID) of a container -> its kind: what it holds. Only "bag" holds anything; the rest hold one
# family of items (a soul bag soul shards, a reagent bag crafting reagents, a quiver arrows), so they are for the
# class or profession that carries those (wowstats.prealt.BAG_USERS).
BAG_KINDS = {("1", "0"): "bag", ("1", "1"): "soul", ("1", "2"): "herb", ("1", "3"): "enchanting",
             ("1", "4"): "engineering", ("1", "6"): "mining", ("1", "7"): "skinning", ("1", "11"): "reagent",
             ("11", "2"): "quiver", ("11", "3"): "ammo"}
RACIAL_CATEGORY = "9"  # SkillLine.CategoryID of the racial lines (with First Aid, Riding...): named by "Racial"
TOKEN = re.compile(r"\$(\d*)([sdoth])(\d?)")


def _racial_lines(skill_lines: list[dict]) -> dict[str, str]:
    """SkillLine id -> its name, for the racial lines ("Orc Racial", "Racial - Gnome", "Skyborne Racial")."""
    return {r["ID"]: r["DisplayName_lang"] for r in skill_lines
            if r.get("CategoryID") == RACIAL_CATEGORY and "racial" in r.get("DisplayName_lang", "").lower()}


def _bits(mask: int) -> list[int]:
    return [i for i in range(64) if mask >> i & 1]


def fill(text: str, spell: str, effects: dict, durations: dict) -> tuple[str, bool]:
    """The tooltip with $s1, $d, $o1, $t1, $h and their other-spell forms ($20578s1) filled from the client
    tables; (text, whole): whole False when a token stays (the client computes it at run time)."""
    whole = True

    def one(m: re.Match) -> str:
        nonlocal whole
        sid, kind, idx = m.group(1) or spell, m.group(2), int(m.group(3) or 1)
        eff = effects.get(sid, {})
        if kind == "d" and durations.get(sid):
            ms = durations[sid]
            return f"{ms // 60000} min" if ms >= 60000 and ms % 60000 == 0 else f"{ms / 1000:g} sec"
        if kind in ("s", "o") and idx - 1 in eff:
            return f"{abs(eff[idx - 1]['points']):g}"
        if kind == "t" and idx - 1 in eff and eff[idx - 1]["period"]:
            return f"{eff[idx - 1]['period'] / 1000:g}"
        if kind == "h" and 0 in eff:
            return "a"  # proc chance: SpellAuraOptions, not read here
        whole = False
        return m.group(0)

    return TOKEN.sub(one, text or ""), whole


def yields(items: list[dict], reagents: set[str]) -> dict[str, list[int]]:
    """profession -> the craft reagents its gathering (or disenchanting) yields, by the client's Item subclass."""
    out: dict[str, list[int]] = {}
    for r in items:
        if r["ID"] in reagents and r.get("ClassID") == TRADE_GOODS and r.get("SubclassID") in YIELD:
            out.setdefault(YIELD[r["SubclassID"]], []).append(int(r["ID"]))
    return {k: sorted(v) for k, v in sorted(out.items())}


def build_doc(rows: dict[str, list[dict]], build: str, old: dict | None, reagents: set[str] = frozenset()) -> dict:
    classes = {r["ID"]: r["Filename"].upper() if r.get("Filename") else r["Name_lang"].upper().replace(" ", "")
               for r in rows["ChrClasses"]}
    races = {}
    for r in rows["ChrRaces"]:
        races[r["ID"]] = {"race": r["ClientFileString"], "name": r["Name_lang"],
                          "faction": "Horde" if r.get("Alliance") == "1" else "Alliance",
                          "bit": int(r.get("PlayableRaceBit") or -1)}
    combos: dict[str, list[str]] = {}
    for r in rows["CharBaseInfo"]:
        if r["RaceID"] in races and r["ClassID"] in classes:
            combos.setdefault(r["RaceID"], []).append(classes[r["ClassID"]])
    lines = _racial_lines(rows["SkillLine"])
    names = {r["ID"]: r["Name_lang"] for r in rows["SpellName"]}
    text = {r["ID"]: r.get("Description_lang") or "" for r in rows["Spell"]}
    effects: dict[str, dict[int, dict]] = {}
    for r in rows["SpellEffect"]:
        if r.get("DifficultyID", "0") != "0":
            continue
        effects.setdefault(r["SpellID"], {})[int(r["EffectIndex"])] = {
            "points": float(r.get("EffectBasePointsF") or 0), "period": int(r.get("EffectAuraPeriod") or 0)}
    dur_ms = {r["ID"]: int(r["Duration"]) for r in rows["SpellDuration"]}
    durations = {r["SpellID"]: dur_ms[r["DurationIndex"]] for r in rows["SpellMisc"]
                 if r.get("DifficultyID", "0") == "0" and dur_ms.get(r.get("DurationIndex")) not in (None, 0, -1)}
    by_bit = {v["bit"]: k for k, v in races.items() if v["bit"] >= 0}
    class_bits = {int(k) - 1: v for k, v in classes.items()}
    racials: dict[str, list[dict]] = {}
    for r in rows["SkillLineAbility"]:
        if r["SkillLine"] not in lines or not names.get(r["Spell"]):
            continue
        mask = int(r.get("RaceMasks_0") or 0) | int(r.get("RaceMasks_1") or 0) << 32
        cmask = int(r.get("ClassMask") or 0)
        desc, whole = fill(text.get(r["Spell"], ""), r["Spell"], effects, durations)
        row = {"spell": int(r["Spell"]), "name": names[r["Spell"]], "text": desc.strip(),
               **({} if whole else {"text_partial": True}),
               **({"classes": sorted(class_bits[b] for b in _bits(cmask) if b in class_bits)}
                  if cmask > 0 else {})}
        for b in _bits(mask):
            if b in by_bit:
                racials.setdefault(by_bit[b], []).append(row)
    out_races = {}
    for rid, v in sorted(races.items(), key=lambda kv: int(kv[0])):
        if rid not in combos:
            continue
        out_races[rid] = {"race": v["race"], "name": v["name"], "faction": v["faction"],
                          "classes": sorted(set(combos[rid])),
                          "racials": sorted(racials.get(rid, []), key=lambda x: (x["name"], x["spell"]))}
    bags = {}
    kind_of = {r["ID"]: BAG_KINDS.get((r.get("ClassID"), r.get("SubclassID"))) for r in rows["Item"]}
    for r in rows["ItemSparse"]:
        name = r.get("Display_lang") or ""
        if r.get("InventoryType") == BAG_INV and kind_of.get(r["ID"]) and r.get("Bonding") != "1" \
                and int(r.get("ContainerSlots") or 0) > 0 and name and not name.startswith(("Deprecated", "Test ")):
            bags[r["ID"]] = {"name": name, "slots": int(r["ContainerSlots"]), "req": int(r.get("RequiredLevel") or 0),
                             "kind": kind_of[r["ID"]]}
    bags = dict(sorted(bags.items(), key=lambda kv: int(kv[0])))
    made_of = yields(rows["Item"], set(reagents))
    same = old and old.get("races") == out_races and old.get("bags") == bags and old.get("yields") == made_of
    return {"schema": 1,
            "source": {"client": {"build": build, "product": "wowf", "tables": TABLES},
                       "note": "classes: CharBaseInfo (the race/class pairs the client lets you make); faction: "
                               "ChrRaces.Alliance; racials: the race's racial skill line (SkillLineAbility), "
                               "`classes` when the row is for some classes only; text: Spell's tooltip with its "
                               "numbers from SpellEffect and SpellDuration, text_partial when a token stays; bags: "
                               "ItemSparse's bags not bound on pickup (slots = ContainerSlots), kind from Item.ClassID "
                               "and SubclassID (1/0 bag: holds anything; 1/1 soul, 1/2 herb, 1/3 enchanting, 1/4 "
                               "engineering, 1/6 mining, 1/7 skinning, 1/11 reagent, 11/2 quiver, 11/3 ammo: one "
                               "family of items), "
                               "the rows Forever's client holds; yields: the craft reagents "
                               "(data/craft-reference.json) each gathering profession yields, by Item.SubclassID "
                               "(Trade Goods: 7 Metal & Stone = "
                               "Mining, 9 Herb = Herbalism, 6 Leather = Skinning, 12 Enchanting = Enchanting)"},
            "date": old["date"] if same else datetime.now(UTC).strftime("%Y-%m-%d"),
            "races": out_races, "bags": bags, "yields": made_of}


def check(ref: dict, doc: dict) -> list[str]:
    if doc["source"]["client"]["build"] != ref["source"]["client"]["build"]:
        return [f"build {doc['source']['client']['build']} is not class-reference's "
                f"{ref['source']['client']['build']}: rerun tools/class_reference/alt_reference.py"]
    return []


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="offline: the file's build is class-reference's")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    ref = json.loads(REF.read_text(encoding="utf-8"))
    old = json.loads(a.out.read_text(encoding="utf-8")) if a.out.exists() else None
    if a.check:
        bad = check(ref, old) if old else [f"{a.out} is missing"]
        for b in bad:
            print(b)
        if not bad:
            print("up to date: alt reference")
        return 1 if bad else 0
    import importlib.util

    spec = importlib.util.spec_from_file_location("class_reference_export", Path(__file__).with_name("export.py"))
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)  # tools/class_reference/export.py: the one fetch
    build = ref["source"]["client"]["build"]
    craft = json.loads(CRAFT.read_text(encoding="utf-8"))
    reagents = {str(i) for r in (craft.get("recipes") or {}).values() for i, _n in r.get("r") or []}
    doc = build_doc({t: export.wago_rows(t, build) for t in TABLES}, build, old, reagents)
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(doc['races'])} races, {len(doc['bags'])} bags, build {build}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
