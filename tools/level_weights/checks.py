"""Checks of the levelling tables (docs/level-weights.md) for every computed spec, against three
independent references: archived ForeverDB tables, the guides' agreed points, and the Forever Leveling
BiS addon's default tables read as text at run time from an installed copy (never stored; only flags
and disagreement shares come out). Prints per spec: zero-gaps, the assertions on the 31-40 bracket, the
share of item pairs ranked differently from the addon per level; writes JSON.

    uv run --frozen python tools/level_weights/checks.py OUT.json
"""

import collections
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, "tools")
import gear_addon_check as gac

from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.gear import worn as gearworn

ref = gearrefdata.reference()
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


DOC = json.loads((gac.ROOT / "data" / "level-weights.json").read_text(encoding="utf-8"))


def table(spec, L):
    """The weights the gear page scores with at L (gearweights.weights_for)."""
    w, _ = gearweights.weights_for(ref, *spec.split("/"), "lvl", L)
    return {k: v for k, v in w.items() if not k.startswith("_")}


def norm(w):
    top = max([abs(w.get(k, 0) or 0) for k in PRIMARY] + [1e-9])
    return {k: v / top for k, v in w.items() if isinstance(v, (int, float))}


def fdb(spec, mode):
    cls, key = spec.split("/")
    w = dict((ref.spec_weights(cls, key) or {}).get(mode) or {})
    if cls == "HUNTER" and "dps" in w:
        w["rdps"] = w.pop("dps")
    return w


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
    "PRIEST/shadow": [("the wand first (it carries weight)", lambda w: w.get("wand", 0) > 0)],
}


from wow_forever_coach import leveleasy  # noqa: E402

JUDG = leveleasy.load_judgments()
SCHOOLS = ("spArcane", "spFire", "spFrost", "spHoly", "spNature", "spShadow")


def per_budget(w, s):
    """A stat's weight per item-budget point (leveleasy.COST), in the scorer's keys."""
    if s == "school":
        return max(w.get(k, 0) for k in SCHOOLS) / leveleasy.COST["school"]
    if s in ("crit", "hit"):
        return w.get(s + "Rating", 0)
    if s == "sp":
        return max(w.get("sp", 0), w.get("dmgheal", 0)) / leveleasy.COST["sp"]
    return w.get(s, 0) / leveleasy.COST[s]


def order_asserts(spec):
    """The guides' majority order the table is built from (the spec's ranking row), as one statement:
    each tier at least the next, per item-budget point, among the stats that carry weight."""
    build = DOC["inputs"][spec]["build"]
    row = next((r for r in JUDG["rows"] if r.get("spec") == build and r["judgment"] == "stamina"), None)
    if not row:
        return []
    # A rating (crit, hit) is compared per point by the guides, never per budget point: left out, as it
    # never anchors a judgment (wow_forever_coach.leveleasy._anchor).
    rk = [t for t in ([s for s in tier if s not in ("crit", "hit")] for tier in row["ranking"]) if t]

    def ok(w):
        tiers = [[per_budget(w, s) for s in tier if per_budget(w, s) > 0.005] for tier in rk]
        tiers = [t for t in tiers if t]
        return all(min(a) >= max(b) * (1 - 1e-3) for a, b in zip(tiers, tiers[1:], strict=False))

    return [("the guides' order: " + " > ".join("/".join(t) for t in rk), ok)]


SANE = 10  # a ranked stat at least a tenth of the main stat per point


def sanity_asserts(spec):
    """Two statements every table keeps whatever its sources: no stat the row ranks is worth less than a tenth
    of the main stat per point (strength, agility, intellect or spell damage, the highest), and the row's own
    order holds at level 5 too (a later row, hunter melee, cannot lift strength over it)."""
    build = DOC["inputs"][spec]["build"]
    row = next((r for r in JUDG["rows"] if r.get("spec") == build and r["judgment"] == "stamina"), None)
    if not row:
        return []
    ranked = [s for tier in row["ranking"] for s in tier if s in ("str", "agi", "int", "spi", "sta", "mp5")]

    def ok(w):
        main = max(w.get(k, 0) or 0 for k in ("str", "agi", "int", "sp"))
        return all((w.get(s, 0) or 0) * SANE >= main for s in ranked)

    return [(f"every ranked stat ({', '.join(ranked)}) at least 1/{SANE} of the main stat per point", ok)]


def pairs(spec, tables, L):
    cls = spec.split("/")[0]
    items = [
        (i, x)
        for i, x in ref.data["items"].items()
        if x.get("quality", 0) >= 1 and (lambda u: u[0] and u[2] <= L)(gearweights.usability(ref, x, cls, L))
    ]
    by = collections.defaultdict(list)
    for i, x in items:
        by[gearworn._INV_GROUP.get(x["inv"], x["inv"])].append((i, x))
    sc = {k: {i: gearweights.score_with(x, t, False) for i, x in items} for k, t in tables.items() if t}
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


def run():
    out = {}
    for spec, s in DOC["specs"].items():
        if "brackets" not in s:
            continue
        cls, key = spec.split("/")
        mine = {L: table(spec, L) for L in (5, *LEVELS)}
        lvl, pve = fdb(spec, "lvl"), fdb(spec, "pve")
        ln = norm(lvl)
        gaps = set()
        for L in LEVELS:
            a = addon_table(cls, key, L)
            if not a:
                continue
            an, en = norm(a), norm(mine[L])
            for k in set(ln) & set(an):
                if abs(en.get(k, 0)) < 0.1 and ln[k] >= 0.1 and an[k] >= 0.1:
                    gaps.add(f"{k}@{L}")
        e = mine[35]
        asserts = [(n, bool(f(e))) for n, f in ASSERT.get(spec, []) + ASSERT.get(cls, [])]
        asserts += [(f"{n} at {L}", bool(f(mine[L]))) for n, f in order_asserts(spec) for L in (5, *LEVELS)]
        asserts += [(f"{n} at {L}", bool(f(mine[L]))) for n, f in sanity_asserts(spec) for L in (5, *LEVELS)]
        dis = {L: pairs(spec, {"easy": mine[L], "lvl": lvl, "pve": pve, "addon": addon_table(cls, key, L)}, L)
               for L in LEVELS}
        out[spec] = {"gaps": sorted(gaps), "asserts": asserts, "dis": dis,
                     "norm35": {k: round(v, 3) for k, v in norm(e).items()}}
        print(spec, sorted(gaps), [(n, p) for n, p in asserts], {L: dis[L].get("addon") for L in LEVELS},
              file=sys.stderr)
    return out


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(run(), indent=1), encoding="utf-8")
