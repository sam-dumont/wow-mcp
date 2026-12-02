"""Levelling stat weights per spec and level bracket (docs/level-weights.md):
the simulator's level-60 weights carried down by the game's own tables,
sourced rules for what a raid fight never does, and declared judgments for
the three things no formula gives. No per-spec code, no player data.

- Damage stats: WoWSims Forever's own stat weights at level 60 for the
  spec's levelling build (data/level-weights-sim60.json, core.StatWeights,
  EP over the reference stat), carried to level L:
  - crit and hit per 1% scaled by the damage at L against 60
    (`damage_scale`: a per cent of a smaller damage is worth less; a point
    of spell damage or attack power adds the same at every level); a
    same-level creature's miss is above the floor at every level; a preset
    whose gear caps hit takes hit from the run without its hit gear;
  - agility's crit part by crit per agility at L against 60, intellect's
    (casters) by crit per intellect at L against 60: the client tables'
    shape, anchored on the simulator's own 60 value.
- Mana, "mana is damage". A caster spams a nuke with no cooldown, so a mana
  a second is worth the nuke's damage per mana over what a point of spell
  damage adds a second (coefficient over cast time): intellect 15 mana
  spent once a kill of KILL_S seconds; spirit 1/8 mana a second (Forever's
  rate, every class) x the share of time outside the five-second rule
  (OUTSIDE_5SR, the one assumption); mp5 a fifth of a mana a second.
  Spirit Tap (shadow) doubles spirit for its duration after a kill and
  keeps half the regeneration going while casting; Life Tap (warlocks)
  turns health into mana one for one, so stamina's 10 health are 10 mana
  a kill. A physical spec's spender has a cooldown, so the rotation the
  simulator runs already caps what mana buys: intellect is the simulator's,
  carried by the spender's damage per mana at L against 60, and read as
  15 mana a kill it prices a mana a second for spirit and mp5 the same way
  (a raid fight never leaves the five-second rule, so the simulator's own
  spirit is about 0).
- Judgments (data/level-weights-judgments.json): stamina by the guides'
  ranking, the share of a fight that is wanded, hunter melee; one rule
  turns a ranking into a number (`judge`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

BRACKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 59)]
# The one assumption: the share of a kill's time spent outside the
# five-second rule (drinking, running, looting, wanding). No public source;
# 0.5 is the middle of its range; the doc gives the weights over 0 to 1.
OUTSIDE_5SR = 0.5
# A kill's whole time: Polestar's route model prior (data/route-reference.json rules.kill_s).
KILL_S = 40.0
HEALTH_PER_STA, MANA_PER_INT = 10, 15  # past the first 20 (cMaNGOS GetHealthBonusFromStamina / FromIntellect)
SPIRIT_MANA_S = 1 / 8  # Forever: 6.25 + Spirit/8 mana a second, every class (WoWSims Forever sim/core/mana.go)
DATA = Path(__file__).resolve().parent.parent / "data"
SIM60 = DATA / "level-weights-sim60.json"
JUDGMENTS = DATA / "level-weights-judgments.json"
# Item budget per point (Allakhazam "Itemization Formulas", Hyzenthlei's analysis; stamina 1 before The
# Burning Crusade, its footnote); a rating point 1, so +1% crit 14 and +1% hit 10 (the game's ratings).
COST = {"str": 1, "agi": 1, "int": 1, "spi": 1, "sta": 1, "ap": 0.5, "rap": 0.4, "sp": 0.86, "school": 0.7,
        "mp5": 2.5, "armor": 0.1, "crit": 14, "hit": 10}
# A weight under this is the simulator's noise, not a computed value (its EP stdev is about 0.01).
NOISE = 0.01
SCHOOLS = ("spArcane", "spFire", "spFrost", "spHoly", "spNature", "spShadow")


def _rank(ranks: list, L: int) -> dict | None:
    have = [r for r in ranks if r["avail"] <= L]
    return have[-1] if have else None


def _damage(r: dict, L: int) -> float:
    return r["base"] + r["ppl"] * max(0, min(L, r["max_level"] or L) - r["base_level"])


def _mana(r: dict, L: int, base_mana: dict) -> float:
    return r["mana"] or r["mana_pct"] / 100 * base_mana[str(L)]


def mana_value(inp: dict, shared: dict, rules: dict, L: int) -> float:
    """Caster: reference-stat points one mana a second is worth at L.
    Physical: the spender's damage per mana at L over at 60."""
    bm = shared["base_mana"][inp["class"]]
    r = _rank(inp["spender"], L)
    if inp["kind"] == "physical":
        r60 = _rank(inp["spender"], 60)
        if not r:
            return 0.0
        return (_damage(r, L) / _mana(r, L, bm)) / (_damage(r60, 60) / _mana(r60, 60, bm))
    pen = rules["low_level_penalty"]
    coef = r["coef"] * (max(0.0, 1 - (pen["below"] - r["spell_level"]) * pen["per_level"])
                        if r["spell_level"] < pen["below"] else 1.0)
    cast = max(rules["gcd_s"], r["cast_s"])
    return (_damage(r, L) / _mana(r, L, bm)) / (coef / cast)


def damage_scale(inp: dict, rules: dict, L: int) -> float:
    """What a per cent of damage is worth at L against 60, in the reference
    stat: 1% crit or hit adds a per cent of the damage, which grows with
    level, while a point of spell damage or attack power adds the same at
    every level. Caster: the nuke's damage over its coefficient at L against
    60 (client tables); physical: the weapon's DPS at L against 60
    (`damage_scale`, the export's reference weapons). Both without gear."""
    if inp["kind"] != "caster":
        return inp["damage_scale"][str(L)]

    def per_coef(r, lv):
        pen = rules["low_level_penalty"]
        coef = r["coef"] * (max(0.0, 1 - (pen["below"] - r["spell_level"]) * pen["per_level"])
                            if r["spell_level"] < pen["below"] else 1.0)
        return _damage(r, lv) / coef

    return per_coef(_rank(inp["spender"], L), L) / per_coef(_rank(inp["spender"], 60), 60)


def spirit_factor(inp: dict, outside: float) -> float:
    """The share of time spirit regenerates, Spirit Tap included: for its
    duration after each kill (every kill solo, at its proc chance) spirit
    counts double, and half the regeneration goes on while casting."""
    tap = inp.get("spirit_tap")
    if not tap:
        return outside
    f = min(1.0, tap["duration_s"] / KILL_S) * tap["chance_pct"] / 100
    during = (1 + tap["spirit_pct"] / 100) * (outside + tap["casting_pct"] / 100 * (1 - outside))
    return (1 - f) * outside + f * during


def weights_at(inp: dict, shared: dict, rules: dict, L: int, outside: float = OUTSIDE_5SR) -> dict:
    """Per point at L (crit and hit per 1%), the reference stat 1."""
    ep = inp["ep"]
    cls = inp["class"]
    scale = damage_scale(inp, rules, L)
    crit1 = ep.get("critRating", 0) * 14 * scale
    w = {k: ep.get(k, 0.0) for k in ("str", "agi", "int", "spi", "mp5", "sp", *SCHOOLS, "ap", "rap", "haste", "dps",
                                      "rdps")}
    hit1 = (inp.get("ep_nohit") or ep).get("hitRating", 0) * 10 * scale
    w["crit"] = crit1
    w["hit"] = hit1 if rules["miss_same_level_pct"] > rules["miss_floor_pct"] else 0.0
    melee, spell = shared["crit"]["melee"][cls], shared["crit"]["spell"][cls]
    a60 = shared["crit"]["per_agi_60"][cls] * ep.get("critRating", 0) * 14  # agility's crit part at 60
    if ep.get("agi", 0) > a60 > 0:  # the rest (attack power) as at 60, the crit part at L
        w["agi"] = ep["agi"] - a60 + shared["crit"]["per_agi_60"][cls] * melee[str(L)] / melee["60"] * crit1
    w["wand"] = 0.0
    if inp["kind"] == "caster":
        v = mana_value(inp, shared, rules, L)
        w["int"] = (shared["crit"]["per_int_60"][cls] * crit1 * spell[str(L)] / spell["60"]
                    + MANA_PER_INT / KILL_S * v)
        w["spi"] = SPIRIT_MANA_S * spirit_factor(inp, outside) * v
        w["mp5"] = v / 5
        if inp.get("life_tap"):
            w["sta_rule"] = HEALTH_PER_STA * inp["life_tap"]["mana_per_health"] / KILL_S * v
        if inp.get("wand"):
            r = _rank(inp["spender"], L)
            w["wand_per_share"] = max(rules["gcd_s"], r["cast_s"]) / r["coef"]  # spell damage per wand DPS
    elif inp["kind"] == "physical":
        w["int"] = ep.get("int", 0.0) * mana_value(inp, shared, rules, L)
        v = w["int"] * KILL_S / MANA_PER_INT  # the simulator's price of mana, read as intellect's pool once a kill
        w["spi"] = SPIRIT_MANA_S * spirit_factor(inp, outside) * v
        w["mp5"] = v / 5
    return w


def _school(inp: dict) -> str | None:
    s = {k: inp["ep"].get(k, 0) for k in SCHOOLS}
    return max(s, key=s.get) if any(s.values()) else None


def _anchor(w: dict, stat: str, inp: dict) -> float:
    """A computed stat's value per budget point (0 when not computed:
    stamina, armor and anything the simulator gives nothing)."""
    if stat == "school":
        k = _school(inp)
        return w.get(k, 0) / COST["school"] if k else 0.0
    if stat not in COST or stat in ("sta", "armor") or w.get(stat, 0.0) < NOISE:
        return 0.0
    return w[stat] / COST[stat]


def judge(w: dict, ranking: list, stat: str, inp: dict, judged: dict) -> tuple[float, str]:
    """The ranking rule, one for every row. `ranking` is the guide's order as
    tiers of tied stats. A judged stat tied with computed ones takes their
    value per budget point (geometric mean when several); between two valued
    stats, the geometric mean of the nearest above (the lowest of that tier)
    and below (the highest of that tier), never more than the one above (a
    computed stat the guide puts lower can be worth more); nothing valued
    below: half of the one above. Valued = computed, or judged earlier.
    -> weight per point, how it was reached."""
    def val(s):
        return judged[s] / COST[s] if s in judged else _anchor(w, s, inp)

    t = next(i for i, tier in enumerate(ranking) if stat in tier)
    same = [s for s in ranking[t] if s != stat and val(s) > 0]
    if same:
        return math.prod(val(s) for s in same) ** (1 / len(same)) * COST[stat], "tied with " + "/".join(same)
    above = next(([(val(s), s) for s in tier if val(s) > 0] for tier in reversed(ranking[:t])
                  if any(val(s) > 0 for s in tier)), None)
    below = next(([(val(s), s) for s in tier if val(s) > 0] for tier in ranking[t + 1:]
                  if any(val(s) > 0 for s in tier)), None)
    if not above:
        raise ValueError(f"{stat}: nothing valued above it in {ranking}")
    a = min(above)
    if below:
        b = max(below)
        if b[0] >= a[0]:
            return a[0] * COST[stat], f"at {a[1]} (above it; {b[1]} below it is worth more)"
        return math.sqrt(a[0] * b[0]) * COST[stat], f"between {a[1]} and {b[1]}"
    return a[0] / 2 * COST[stat], f"last: half of {a[1]}"


def _covers(row: dict, lo: int, hi: int) -> bool:
    return row["levels"][0] <= lo and hi <= row["levels"][1]


def apply_judgments(w: dict, inp: dict, rows: list, lo: int, hi: int) -> tuple[dict, dict]:
    """This spec's judgment rows that cover the bracket: stamina by ranking
    (warlocks: at least what Life Tap makes it), the wanded share, hunter
    melee (1 strength = 1 melee attack power for hunters, cMaNGOS
    StatSystem; the scorer's `ap` is both melee and ranged)."""
    out, how = dict(w), {}
    for row in rows:
        if row["judgment"] == "stamina" and _covers(row, lo, hi):
            v, h = judge(out, row["ranking"], "sta", inp, {})
            if out.get("sta_rule", 0) > v:
                v, h = out["sta_rule"], f"Life Tap's mana (above the ranking's {v:.2f}, {h})"
            out["sta"], how["sta"] = v, h
        elif row["judgment"] == "wand":
            share = sum(_share(row, L) for L in range(lo, hi + 1)) / (hi - lo + 1)
            out["wand"], how["wand"] = share * out.get("wand_per_share", 0.0), f"wanded share {share:.2f}"
    for row in rows:  # after stamina: hunter strength ranks below it
        if row["judgment"] == "hunter_melee" and _covers(row, lo, hi):
            if row.get("with") == "rap":
                melee, h = out["rap"], "ranked with attack power"
            else:
                melee, h = judge(out, row["ranking"], "str", inp, {"sta": out["sta"]} if "sta" in out else {})
            out["str"], out["ap"], how["str"] = melee, out["rap"] + melee, h
    out.pop("sta_rule", None)
    out.pop("wand_per_share", None)
    return out, how


def _share(row: dict, L: int) -> float:
    return next((s["share"] for s in row["share"] if s["from"] <= L <= s["to"]), 0.0)


def scorer_keys(w: dict, inp: dict, armor: float) -> dict:
    """In the gear scorer's keys (wowstats.gear): ratings per point (14 crit,
    10 hit rating to 1%), `dmgheal` with spell damage, a hunter's ranged
    weapon as `dps` (weights_for moves it to `rdps`); armor ForeverDB's.
    Haste stays ForeverDB's (levelling gear has next to none)."""
    out = {k: round(w.get(k, 0.0), 4) for k in ("str", "agi", "int", "spi", "mp5", "sp", *SCHOOLS, "ap", "rap",
                                                  "wand", "sta")}
    out["critRating"], out["hitRating"] = round(w["crit"] / 14, 4), round(w["hit"] / 10, 4)
    out["dmgheal"] = out["sp"]
    out["dps"] = round(w["rdps"] if inp["class"] == "HUNTER" else w["dps"], 4)
    out["armor"] = armor
    return out


def brackets(inp: dict, shared: dict, rules: dict, rows: list, armor: float, outside: float = OUTSIDE_5SR) -> list:
    """Per bracket: the mean of each level's computed weights, then the
    judgments (which read the bracket's values), in scorer keys."""
    out = []
    for lo, hi in BRACKETS:
        ws = [weights_at(inp, shared, rules, L, outside) for L in range(lo, hi + 1)]
        m = {k: sum(w.get(k, 0.0) for w in ws) / len(ws) for k in ws[0]}
        j, how = apply_judgments(m, inp, rows, lo, hi)
        out.append({"from": lo, "to": hi, "weights": scorer_keys(j, inp, armor), "judged": how})
    return out


def load_judgments(path: Path = JUDGMENTS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
