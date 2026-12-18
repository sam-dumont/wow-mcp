#!/usr/bin/env python3
"""Our item scores against the Forever Leveling BiS addon's, term by term,
for every item in the addon's list and every spec we have weights for.

The addon (Thunder, v1.9.0, "All rights reserved") is read as text from an
installed copy, never run and never copied into this repository: its item
list (Data/Items.lua), its effect values (Data/ItemEffects.lua) and its
manual fixes (Data/Overrides.lua). Its scoring formula is restated below
from Scoring.lua and Weights.lua, with the weights our gear page exports to
it (wow_forever_coach.gearexport: our level-60 PvE profile in its keys), the way a
player who imports them sees the scores:

    score = sum(stat x weight)                                  Scoring.lua 784-797 StatScore
          + effect stats x weight (procs, on-use)               Scoring.lua 751-781, Data/ItemEffects.lua
          + max(0, DPS x DPS weight + speed term + dagger term)  Scoring.lua 829-832 WeaponScore
    weight of +1 weapon damage = DPS weight / 2.4               Weights.lua 333-345 WeaponDamageWeight
          + ranged DPS weight / 2.8 (not priests, mages, warlocks: a wand's damage is magic)
    speed term = (speed - reference) x 10 x speed weight         Weights.lua 204-215 SpeedScore
    dagger term = the hand's dagger weight                      Scoring.lua 823-832

Our profiles carry no speed or dagger weight, so those terms are 0
on both sides. Each (item, spec) pair is compared per term; a
term mismatches when the two sides differ by more than 0.005 points.

    uv run python tools/gear_addon_check.py                 # the table
    uv run python tools/gear_addon_check.py --json out.json # and every mismatch
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ADDON = Path("/Applications/World of Warcraft/_forever_/Interface/AddOns/ForeverLevelingBiS")
TOL = 0.005
TERMS = ("stats", "weapon DPS", "speed and dagger", "+X weapon damage", "shield block", "procs and on-use",
         "conditional effects")

# ---------------------------------------------------------------- reading Lua tables as text (never run)

_TOK = re.compile(r'\s*(?:(\{)|(\})|(,|;)|(=)|("(?:[^"\\]|\\.)*")|(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)|(true|false|nil)'
                  r'|\[([^\]]*)\]|([A-Za-z_][A-Za-z0-9_.]*))')
_COMMENT = re.compile(r"--[^\n]*")


def _table(s: str, i: int):
    i += 1
    arr: list = []
    d: dict = {}
    while True:
        m = _TOK.match(s, i)
        if m is None:
            raise ValueError(f"unreadable at {s[i:i + 40]!r}")
        if m.group(2):
            out = dict(d)
            for n, v in enumerate(arr):
                out[n + 1] = v
            return (arr if arr and not d else out), m.end()
        if m.group(3):
            i = m.end()
            continue
        key = None
        if m.group(8) is not None:
            raw = m.group(8).strip()
            key = int(raw) if re.fullmatch(r"-?\d+", raw) else raw.strip('"')
            m2 = _TOK.match(s, m.end())
            i = m2.end()
        elif m.group(9):
            m2 = _TOK.match(s, m.end())
            if m2 and m2.group(4):
                key, i = m.group(9), m2.end()
        v, i = _value(s, i)
        if key is None:
            arr.append(v)
        else:
            d[key] = v


def _value(s: str, i: int):
    m = _TOK.match(s, i)
    if m.group(1):
        return _table(s, m.start(1))
    if m.group(5):
        return m.group(5)[1:-1], m.end()
    if m.group(6):
        x = m.group(6)
        return (float(x) if any(c in x for c in ".eE") else int(x)), m.end()
    if m.group(7):
        return {"true": True, "false": False, "nil": None}[m.group(7)], m.end()
    if m.group(9):
        return ("ref", m.group(9)), m.end()
    raise ValueError(f"unreadable at {s[i:i + 40]!r}")


def lua_table(path: Path, name: str) -> dict:
    """The table assigned to `name` (`ns.Items = {...}`) in a Lua data file."""
    text = _COMMENT.sub("", path.read_text(encoding="utf-8"))
    at = text.index(name + " =")
    return _table(text, text.index("{", at))[0]


def addon_version(addon: Path) -> str | None:
    m = re.search(r"^## Version:\s*(\S+)", (addon / "ForeverLevelingBiS.toc").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def addon_items(addon: Path) -> dict[int, dict]:
    """Data/Items.lua with Data/Overrides.lua over it (Core.lua's rule: a table replaces the fields it names)."""
    items = lua_table(addon / "Data" / "Items.lua", "ns.Items")
    for iid, o in lua_table(addon / "Data" / "Overrides.lua", "ns.Overrides").items():
        if o is False:
            items.pop(iid, None)
        elif isinstance(o, dict):
            items[iid] = {**items.get(iid, {}), **o}
    return items


# ---------------------------------------------------------------- our weights in the addon's keys

# The weights a player imports from our gear page (wow_forever_coach.gearexport, the
# "Forever Leveling BiS" string): ForeverDB's, with a percent line per 1%, the
# off hand's DPS at half, a hunter's DPS on ranged weapons, a caster's wand
# weight as ranged DPS. No speed, dagger or reference speed: none in ForeverDB's.
WAND_CLASSES = {"PRIEST", "MAGE", "WARLOCK"}
SPEED_REF = {"other": 2.4, "ranged": 2.8}   # Weights.lua 199 ns.SPEED_REF (no reference speed in the weights)
FORM_SPEED = {"feral": 1.0, "bear": 2.5}    # Weights.lua 323
RANGED_INV = {15, 25, 26}


def addon_weights(cls: str, spec: str) -> dict:
    from wow_forever_coach import gearexport

    return gearexport.addon_weights(cls, spec, "pve")[0]


def addon_weapon_damage_weight(cls: str, spec: str, aw: dict) -> float:
    """Weights.lua 333-345 WeaponDamageWeight, with weights that carry no reference speeds."""
    form = FORM_SPEED.get(spec) if cls == "DRUID" else None
    score = (aw.get("dps") or 0) / (form or SPEED_REF["other"])
    if aw.get("ohDps"):
        score += aw["ohDps"] / SPEED_REF["other"]
    if aw.get("rangedDps") and cls not in WAND_CLASSES:
        score += aw["rangedDps"] / SPEED_REF["ranged"]
    return score


def addon_terms(item: dict, cls: str, spec: str, aw: dict, cond_keys: set[str]) -> dict[str, float]:
    """The addon's score of one item, per term (Scoring.lua 837-868 ScoreParts, main hand, no racial)."""
    out = dict.fromkeys(TERMS, 0.0)
    for k, v in (item.get("stats") or {}).items():
        if k == "wpndmg":
            out["+X weapon damage"] += v * addon_weapon_damage_weight(cls, spec, aw)
        elif k == "block":
            out["shield block"] += v * (aw.get("block") or 0)
        elif k in cond_keys:
            out["conditional effects"] += v * (aw.get(k) or 0)
        else:
            out["stats"] += v * (aw.get(k) or 0)
    effect = ((item.get("effects") or {}).get(cls) or {}).get(spec)
    if effect:
        out["procs and on-use"] = sum(v * (aw.get(k) or 0) for k, v in effect.items() if isinstance(v, (int, float)))
    wpn = item.get("weapon") or {}
    if wpn.get("dps"):
        # Only priests, mages and warlocks use wands (their ranged weight is the wand's); the
        # rest of the ranged slot is bows, guns, crossbows and thrown, which they can't use.
        wand = item.get("class") == 2 and item.get("subclass") == 19
        w = (aw.get("rangedDps") if wand == (cls in WAND_CLASSES) else 0) \
            if item.get("slot") in RANGED_INV else aw.get("dps")
        out["weapon DPS"] = max(0.0, wpn["dps"] * (w or 0))
    return out


# ---------------------------------------------------------------- ours


def our_terms(info: dict, w: dict, wpn_w: float, cond: dict[str, float], score_with) -> dict[str, float]:
    """wow_forever_coach.gear.weights.score_with's score of one item, split the same way. Its
    proc or on-use effect (`effect`, wow_forever_coach.itemeffects) is its own term,
    scored in the main hand with no character's fights."""
    st = dict(info.get("stats") or {})
    out = dict.fromkeys(TERMS, 0.0)
    if info.get("effect"):
        out["procs and on-use"] = score_with({**info, "stats": {}, "set": None}, w)
        info = {k: v for k, v in info.items() if k != "effect"}

    def part(keys) -> float:
        sub = {k: st[k] for k in keys if k in st}
        return score_with({**info, "stats": sub, "set": None}, w) if sub else 0.0

    special = {"dps", "wpndmg", "blockValue"}
    cond_ours = {k: min(v, st.get(k, 0)) for k, v in cond.items()}
    base = {k: v - cond_ours.get(k, 0) for k, v in st.items() if k not in special}
    out["stats"] = score_with({**info, "stats": {k: v for k, v in base.items() if v}, "set": None}, w)
    if cond_ours:
        full = score_with({**info, "stats": {k: v for k, v in st.items() if k not in special}, "set": None}, w)
        out["conditional effects"] = full - out["stats"]
    if "dps" in st:  # the addon keeps DPS to two decimals (Data/Items.lua weapon.dps)
        out["weapon DPS"] = score_with({**info, "stats": {"dps": round(st["dps"], 2)}, "set": None}, w)
    out["shield block"] = part(["blockValue"])
    if "wpndmg" in st:
        out["+X weapon damage"] = part(["wpndmg"]) if wpn_w is None else st["wpndmg"] * wpn_w
    return out


# ---------------------------------------------------------------- the comparison

# Our stat keys -> the addon's item stats, for splitting the conditional part out of its stats.
TO_ADDON = {"ap": "atkpwr", "rap": "rgdatkpwr", "mp5": "manargn", "sp": "spldmg", "heal": "splheal",
            "spellPen": "splpen", "hitRating": "hitPct", "critRating": "critPct"}


def compare(addon: Path = ADDON, game_items: Path | None = None, conditional_from: Path | None = None) -> dict:
    from wow_forever_coach import levelweights
    from wow_forever_coach.gear import refdata as gearrefdata
    from wow_forever_coach.gear import weights as gearweights

    ref = gearrefdata.reference()
    game = json.loads((game_items or ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))
    ours_items = game["items"]
    # Each item's conditional lines (tools/game_items/export.py `conditional`), from this
    # file or another (the comparison before they were scored takes the list from after).
    cgame = json.loads(conditional_from.read_text(encoding="utf-8")) if conditional_from else game
    conditional = {k: {s: v for c in e.get("conditional") or [] for s, v in c.get("scored", c["stats"]).items()}
                   for k, e in cgame["items"].items() if e.get("conditional")}
    items = addon_items(addon)
    effects = lua_table(addon / "Data" / "ItemEffects.lua", "ns.ItemEffects")
    weighted = getattr(gearweights, "weapon_damage_weight", None)
    counts = {t: collections.Counter() for t in TERMS}
    pairs = items_n = 0
    rows: list[dict] = []
    specs = [spec.split("/") for spec in (levelweights.data() or {}).get("specs", {})]
    for iid, a in items.items():
        info = ours_items.get(str(iid))
        if info is None:
            continue
        if (ref.item(iid) or {}).get("effect"):  # the scorer's reference carries the effects
            info = {**info, "effect": ref.item(iid)["effect"]}
        items_n += 1
        a = {**a, "effects": effects.get(iid)}
        cond = {k: float(v) for k, v in (conditional.get(str(iid)) or {}).items()}
        cond_keys = {TO_ADDON.get(k, k) for k in cond}
        for cls, key in specs:
            w, _ = gearweights.weights_for(ref, cls, key, "pve", 60)
            if w is None:
                continue
            pairs += 1
            aw = addon_weights(cls, key)
            theirs = addon_terms(a, cls, key, aw, cond_keys)
            mine = our_terms(info, w, weighted(w) if weighted else None, cond, gearweights.score_with)
            for t in TERMS:
                d = mine[t] - theirs[t]
                if abs(d) > TOL:
                    counts[t]["pairs"] += 1
                    counts[t][f"item:{iid}"] += 1
                    rows.append({"item": iid, "name": a.get("name"), "cls": cls, "spec": key, "term": t,
                                 "ours": round(mine[t], 4), "addon": round(theirs[t], 4)})
    summary = {t: {"pairs": c["pairs"], "items": sum(1 for k in c if k.startswith("item:"))}
               for t, c in counts.items()}
    return {"addon": addon_version(addon), "items": items_n, "addon_items": len(items), "specs": len(specs),
            "pairs": pairs, "terms": summary, "rows": rows}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--addon", type=Path, default=ADDON)
    ap.add_argument("--json", type=Path, help="write every mismatch here")
    ap.add_argument("--conditional-from", type=Path, help="a game-items file whose `conditional` list to use")
    a = ap.parse_args(argv)
    if not (a.addon / "Data" / "Items.lua").is_file():
        print(f"{a.addon}: no installed Forever Leveling BiS addon")
        return 2
    r = compare(a.addon, conditional_from=a.conditional_from)
    print(f"Forever Leveling BiS {r['addon']}: {r['items']} of its {r['addon_items']} items, "
          f"{r['specs']} specs, {r['pairs']} item-spec pairs")
    for t, c in r["terms"].items():
        print(f"  {t:22} {c['pairs']:7} pairs  {c['items']:5} items")
    if a.json:
        a.json.write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
