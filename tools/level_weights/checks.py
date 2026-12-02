"""Checks of the easy variant (docs/level-weights.md) for every spec the simulator has, against three
independent references: today's ForeverDB tables, the guides' agreed points, and the Forever Leveling
BiS addon's default tables read as text at run time from an installed copy (never stored; only flags
and disagreement shares come out). Prints per spec: zero-gaps, assertions, disagreement; writes JSON.

    uv run --frozen python tools/level_weights/checks.py OUT.json
"""

import collections
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, "tools")
import gear_addon_check as gac

from wowstats import gear

ref = gear.reference()
sim = json.loads((gac.ROOT / "data" / "level-weights-sim60.json").read_text(encoding="utf-8"))["specs"]
MW = gac.lua_table(gac.ADDON / "Data" / "ModelWeights.lua", "ns.ModelWeights")
WAND = {"PRIEST", "MAGE", "WARLOCK"}
PRIMARY = ("str", "agi", "int", "sp", "dmgheal", "ap", "rap")
SCHOOL = {
    "arcsplpwr": "spArcane",
    "firsplpwr": "spFire",
    "frosplpwr": "spFrost",
    "holsplpwr": "spHoly",
    "natsplpwr": "spNature",
    "shasplpwr": "spShadow",
}
LEVELS = (15, 25, 35, 45, 55)


def addon_table(cls, key, L):
    spec = MW[cls].get(key) or {}
    b = next((b for b in spec.get("brackets", []) if b["upTo"] >= L), None)
    if not b:
        return None
    s = b["stats"]
    w = {}
    for k in ("str", "agi", "sta", "int", "spi", "armor"):
        if k in s:
            w[k] = s[k]
    m = {
        "atkpwr": "ap",
        "rgdatkpwr": "rap",
        "hastertng": "haste",
        "manargn": "mp5",
        "spldmg": "sp",
        "splpwr": "dmgheal",
        **SCHOOL,
    }
    for a, o in m.items():
        if a in s:
            w[o] = s[a]
    if "critPct" in s:
        w["critRating"] = s["critPct"] / 14
    elif "critstrkrtng" in s:
        w["critRating"] = s["critstrkrtng"]
    if "hitPct" in s:
        w["hitRating"] = s["hitPct"] / 10
    elif "hitrtng" in s:
        w["hitRating"] = s["hitrtng"]
    if "dps" in s:
        w["dps"] = s["dps"]
    if "rangedDps" in s:
        if cls in WAND:
            w["wand"] = s["rangedDps"]
        elif cls == "HUNTER":
            w["rdps"] = s["rangedDps"]
    return w


def easy_table(spec):
    cls = spec.split("/")[0]
    e = dict(sim[spec]["ep"])
    pve = ref.spec_weights(*spec.split("/"))["pve"]
    w = {k: v for k, v in e.items() if k not in ("ohdps", "rdps", "dps")}
    w["dmgheal"] = e["sp"]
    if cls == "HUNTER":
        w["rdps"] = e["rdps"]
    else:
        w["dps"] = e["dps"]
    if cls in WAND:
        w["wand"] = e["rdps"]
    w["sta"], w["armor"] = pve.get("sta", 0.0), pve.get("armor", 0.0)
    return w


def norm(w):
    top = max([abs(w.get(k, 0) or 0) for k in PRIMARY] + [1e-9])
    return {k: v / top for k, v in w.items() if isinstance(v, (int, float))}


def fdb(spec, mode):
    w, _ = gear.weights_for(ref, *spec.split("/"), mode)
    return {k: v for k, v in w.items() if not k.startswith("_")}


def primaries(w):
    return {k: w.get(k, 0) for k in ("str", "agi", "sta", "int", "spi")}


def top(w):
    p = primaries(w)
    return max(p, key=p.get)


ASSERT = {
    "WARRIOR": [
        ("weapon DPS matters", lambda w: w.get("dps", 0) > 0),
        ("strength first of the primaries", lambda w: top(w) == "str"),
    ],
    "ROGUE": [
        ("weapon DPS matters", lambda w: w.get("dps", 0) > 0),
        ("agility over strength", lambda w: w.get("agi", 0) > w.get("str", 0)),
    ],
    "HUNTER": [("agility first of the primaries", lambda w: top(w) == "agi")],
    "PALADIN/retribution": [
        ("strength first of the primaries", lambda w: top(w) == "str"),
        ("weapon DPS matters", lambda w: w.get("dps", 0) > 0),
    ],
    "SHAMAN/enhancement": [("weapon DPS matters", lambda w: w.get("dps", 0) > 0)],
    "DRUID/feral": [
        (
            "strength and agility the top two primaries",
            lambda w: set(sorted(primaries(w), key=primaries(w).get)[-2:]) == {"str", "agi"},
        )
    ],
    "DRUID/balance": [
        (
            "spell damage >= intellect > spirit > stamina",
            lambda w: w["sp"] >= w.get("int", 0) > w.get("spi", 0) > w.get("sta", 0),
        )
    ],
    "MAGE": [("intellect at least spell damage", lambda w: w.get("int", 0) >= w["sp"])],
    "WARLOCK": [
        ("stamina high: above spirit and intellect", lambda w: w.get("sta", 0) > max(w.get("spi", 0), w.get("int", 0))),
        (
            "spirit last of stamina, intellect, spirit",
            lambda w: w.get("spi", 0) < min(w.get("sta", 0), w.get("int", 0)),
        ),
    ],
    "PRIEST/shadow": [("the wand first (it carries weight)", lambda w: w.get("wand", 0) > 0)],
}


def pairs(spec, tables, L):
    cls = spec.split("/")[0]
    items = [
        (i, x)
        for i, x in ref.data["items"].items()
        if x.get("quality", 0) >= 1 and (lambda u: u[0] and u[2] <= L)(gear.usability(ref, x, cls, L))
    ]
    by = collections.defaultdict(list)
    for i, x in items:
        by[gear._INV_GROUP.get(x["inv"], x["inv"])].append((i, x))
    sc = {k: {i: gear.score_with(x, t, False) for i, x in items} for k, t in tables.items() if t}
    n = collections.Counter()
    for its in by.values():
        for (a, ia), (b, ib) in itertools.combinations(its, 2):
            if abs((ia.get("ilvl") or 0) - (ib.get("ilvl") or 0)) > 5:
                continue
            sg = {k: (s[a] - s[b] > 1e-9) - (s[a] - s[b] < -1e-9) for k, s in sc.items()}
            if not any(sg.values()):
                continue
            n["pairs"] += 1
            for k in sg:
                if k != "easy":
                    n[k] += sg[k] != sg["easy"]
    return {k: (v if k == "pairs" else round(100 * v / max(1, n["pairs"]), 1)) for k, v in n.items()}


out = {}
for spec in sim:
    cls, key = spec.split("/")
    e = easy_table(spec)
    en = norm(e)
    lvl, pve = fdb(spec, "lvl"), fdb(spec, "pve")
    ln = norm(lvl)
    gaps = set()
    for L in LEVELS:
        a = addon_table(cls, key, L)
        if not a:
            continue
        an = norm(a)
        for k in set(ln) & set(an):
            if abs(en.get(k, 0)) < 0.1 and ln[k] >= 0.1 and an[k] >= 0.1:
                gaps.add(k)
    asserts = [(n, bool(f(e))) for n, f in ASSERT.get(spec, []) + ASSERT.get(cls, [])]
    dis = {L: pairs(spec, {"easy": e, "lvl": lvl, "pve": pve, "addon": addon_table(cls, key, L)}, L) for L in LEVELS}
    out[spec] = {
        "gaps": sorted(gaps),
        "asserts": asserts,
        "dis": dis,
        "wall_s": sim[spec]["wall_s"],
        "norm": {k: round(v, 3) for k, v in en.items()},
    }
    print(
        spec,
        sim[spec]["wall_s"],
        sorted(gaps),
        [(n, p) for n, p in asserts],
        {L: dis[L].get("addon") for L in LEVELS},
        file=sys.stderr,
    )
Path(sys.argv[1]).write_text(json.dumps(out, indent=1), encoding="utf-8")

# (d) presets: points per tree and the weapons worn
SUB = {
    0: "1h axe",
    1: "2h axe",
    2: "bow",
    3: "gun",
    4: "1h mace",
    5: "2h mace",
    6: "polearm",
    7: "1h sword",
    8: "2h sword",
    10: "staff",
    13: "fist",
    15: "dagger",
    16: "thrown",
    18: "crossbow",
    19: "wand",
    20: "fishing pole",
}
for spec, s in sim.items():
    trees = [sum(int(c) for c in t if c.isdigit()) for t in (s.get("talents") or "").split("-")]
    wp = []
    for iid in s.get("weapons") or []:
        x = ref.item(iid) if iid else None
        wp.append(
            SUB.get(x.get("subclass"), x.get("inv")) if x and x.get("class") == 2 else ("shield/offhand" if x else "-")
        )
    print("PRESET", spec, trees, wp, file=sys.stderr)
