"""Levelling stat weights per spec and level bracket (docs/level-weights.md):
the simulator's level-60 weights carried down by the game's own tables,
sourced rules for what a raid fight never does, and declared judgments for
the three things no formula gives. No per-spec code, no player data.

- Damage stats: WoWSims Forever's own stat weights at level 60 for the
  spec's levelling build (data/level-weights-sim60.json, core.StatWeights,
  EP over the reference stat), carried to level L:
  - crit and hit per 1% scaled by the character's damage at L over the
    simulator's at 60, both with the character's stats (`damage_scale`);
    hit counts only below the cap against a same-level creature (4% spell
    miss over a 1% floor, 5% melee), less the hit the levelling build's
    talents already give at L (`useful_hit`); a preset whose gear caps hit
    takes hit from the run without its hit gear;
  - agility's crit part by crit per agility at L against 60 (the client
    tables' shape, anchored on the simulator's own 60 value).
- Regeneration is drinking time saved (`mana_value`): in steady state what
  a cycle spends is drunk back, so a mana regenerated saves 1 / (the drink's
  mana a second) of rest, against a point of spell damage cutting the casts
  and their mana by coefficient / nuke damage. Spirit 1/8 mana a second
  (Forever's rate, every class) x the share of time outside the five-second
  rule (OUTSIDE_5SR, the one assumption), Spirit Tap included; mp5 a fifth
  of a mana a second.
- A pool is not a rate: everything spent is drunk or eaten back, so
  intellect (and stamina, Life Tap or not) is judged, intellect never below
  its crit part. A spender on a cooldown gets no extra casts from mana, so
  its spirit and mp5 are judged too.
- Judgments (data/level-weights-judgments.json): the guides' ranking prices
  every stat not computed (`judged_stats`), plus the wanded share and
  hunter melee; one rule turns a ranking into a number (`judge`).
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
    """Spell damage one mana a second of regeneration is worth at L (a caster).
    Steady state: a kill-and-rest cycle drinks back what it spends, so a mana
    regenerated is a mana not drunk, 1 / D seconds saved (D: the drink's mana
    a second at L). A point of spell damage cuts the casts, and so both the
    casting time and the mana to drink back, by coefficient / nuke damage of
    the whole cycle. Per second of cycle: (1 / D) / (coefficient / damage) =
    damage / (coefficient x D), independent of the cycle's length."""
    r = _rank(inp["spender"], L)
    pen = rules["low_level_penalty"]
    coef = r["coef"] * (max(0.0, 1 - (pen["below"] - r["spell_level"]) * pen["per_level"])
                        if r["spell_level"] < pen["below"] else 1.0)
    return _damage(r, L) / (coef * drink_rate(shared, L))


def drink_rate(shared: dict, L: int) -> float:
    """D at L: the client's usual drink, times the ruleset's drink change
    (Forever's 1 December 2026 patch: +25%; the client tables hold the
    drinks' values before it)."""
    return shared["drink_mana_s"][str(L)] * shared["ruleset"]["drink_mana"]["value"]


def kill_s(shared: dict) -> float:
    """A kill's whole time: the route model's prior, times the ruleset's open
    world creature health (a kill at equal damage lasts that much longer)."""
    return KILL_S * shared["ruleset"]["creature_health"]["open_world"]


def source_health_per_stamina(src: dict, rs: dict) -> float:
    """The health a point of stamina gave under the ruleset a source was
    written for: the current value for a Forever source dated on or after the
    change, else the value before it (Classic's)."""
    h = rs["health_per_stamina"]
    since, date = h.get("since"), src.get("date")
    if src.get("version") == "Forever" and since and date and date >= since:
        return h["value"]
    return h["classic"]


def stamina_scale(row: dict, rs: dict) -> float:
    """A guide ranked stamina for its own ruleset's health per point: the
    judged value scales by the health a point gives now over what it gave the
    row's sources (their mean), a source written for this ruleset by 1."""
    srcs = row.get("sources") or []
    if not srcs:
        return 1.0
    was = sum(source_health_per_stamina(s, rs) for s in srcs) / len(srcs)
    return rs["health_per_stamina"]["value"] / was


def damage_scale(inp: dict, L: int) -> float:
    """What a per cent of damage is worth at L against the simulator's 60,
    in the reference stat: 1% crit or hit adds a per cent of the damage,
    while a point of spell damage or attack power adds the same at every
    level. The damage counts the character's stats: at 60 the preset's
    final spell damage or attack power (gear, talents, buffs: `stats60`),
    at L the base stats of the level and no gear (export.damage_scale)."""
    return inp["damage_scale"][str(L)]


def spirit_factor(inp: dict, outside: float, kill: float = KILL_S) -> float:
    """The share of time spirit regenerates, Spirit Tap included: for its
    duration after each kill (every kill solo, at its proc chance) spirit
    counts double, and half the regeneration goes on while casting."""
    tap = inp.get("spirit_tap")
    if not tap:
        return outside
    f = min(1.0, tap["duration_s"] / kill) * tap["chance_pct"] / 100
    during = (1 + tap["spirit_pct"] / 100) * (outside + tap["casting_pct"] / 100 * (1 - outside))
    return (1 - f) * outside + f * during


def useful_hit(inp: dict, rules: dict, L: int) -> float:
    """The share of the next 1% of hit that lands below the cap at L. The
    simulator prices hit against a raid boss three levels up (17% spell
    miss, 8% melee), where every point counts; a levelling kill is a
    same-level creature: 4% spell miss over a 1% floor, 5% melee, so 3% and
    5% of hit count at all. The hit the levelling build's talents give at L
    (`talent_hit`, Shadow Focus 1% a rank for Mind Blast) fills that room
    first; what is left, at most the whole 1%, is what the next point buys."""
    th = inp.get("talent_hit") or {}
    kind = th.get("kind") or ("spell" if inp["kind"] == "caster" else "melee")
    pre = "" if kind == "spell" else "melee_"
    room = rules[f"{pre}miss_same_level_pct"] - rules[f"{pre}miss_floor_pct"]
    room -= (th.get("by_level") or {}).get(str(L), 0.0)
    return max(0.0, min(1.0, room))


def weights_at(inp: dict, shared: dict, rules: dict, L: int, outside: float = OUTSIDE_5SR) -> dict:
    """Per point at L (crit and hit per 1%), the reference stat 1."""
    ep = inp["ep"]
    cls = inp["class"]
    scale = damage_scale(inp, L)
    crit1 = ep.get("critRating", 0) * 14 * scale
    w = {k: ep.get(k, 0.0) for k in ("str", "agi", "int", "spi", "mp5", "sp", *SCHOOLS, "ap", "rap", "haste", "dps",
                                      "rdps")}
    hit1 = (inp.get("ep_nohit") or ep).get("hitRating", 0) * 10 * scale
    w["crit"] = crit1
    w["hit"] = hit1 * useful_hit(inp, rules, L)
    melee, spell = shared["crit"]["melee"][cls], shared["crit"]["spell"][cls]
    a60 = shared["crit"]["per_agi_60"][cls] * ep.get("critRating", 0) * 14  # agility's crit part at 60
    if ep.get("agi", 0) > a60 > 0:  # the rest (attack power) as at 60, the crit part at L
        w["agi"] = ep["agi"] - a60 + shared["crit"]["per_agi_60"][cls] * melee[str(L)] / melee["60"] * crit1
    w["wand"] = 0.0
    w["int"] = 0.0  # a bigger pool creates no mana: what is spent is drunk back (judged by ranking)
    if inp["kind"] == "caster":
        v = mana_value(inp, shared, rules, L)
        w["int_crit"] = shared["crit"]["per_int_60"][cls] * crit1 * spell[str(L)] / spell["60"]
        w["spi"] = SPIRIT_MANA_S * spirit_factor(inp, outside, kill_s(shared)) * v
        w["mp5"] = v / 5
        if inp.get("wand"):
            r = _rank(inp["spender"], L)
            w["wand_per_share"] = max(rules["gcd_s"], r["cast_s"]) / r["coef"]  # spell damage per wand DPS
    else:  # a spender on a cooldown: more mana buys no casts, so spirit and mp5 are judged too
        w["spi"] = w["mp5"] = 0.0
    return w


def _school(inp: dict) -> str | None:
    s = {k: inp["ep"].get(k, 0) for k in SCHOOLS}
    return max(s, key=s.get) if any(s.values()) else None


def _anchor(w: dict, stat: str, inp: dict) -> float:
    """A computed stat's value per budget point (0 when not computed:
    stamina, armor and anything the simulator gives nothing; 0 for crit and
    hit too, a rating that moves with level and never anchors a judgment)."""
    if stat == "school":
        k = _school(inp)
        return w.get(k, 0) / COST["school"] if k else 0.0
    if stat not in COST or stat in ("sta", "armor", "int", "crit", "hit") or w.get(stat, 0.0) < NOISE:
        return 0.0
    return w[stat] / COST[stat]


def judge(w: dict, ranking: list, stat: str, inp: dict, judged: dict) -> tuple[float, str]:
    """The ranking rule, one for every row. `ranking` is the guide's order as
    tiers of tied stats. A judged stat tied with computed ones takes their
    value per budget point (geometric mean when several); between two valued
    stats, the geometric mean of the nearest above (the lowest of that tier)
    and below (the highest of that tier), never more than the one above (a
    computed stat the guide puts lower can be worth more); nothing valued
    below: half of the lowest computed stat above, the same for every stat
    in that place (no halving of a halving), never more than a judged stat
    ranked above. Valued = computed, or judged earlier.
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
        if not below:
            raise ValueError(f"{stat}: nothing valued in {ranking}")
        b = max(below)
        return b[0] * COST[stat], f"first: at {b[1]} (the least the order allows)"
    a = min(above)
    if below:
        b = max(below)
        if b[0] >= a[0]:
            return a[0] * COST[stat], f"at {a[1]} (above it; {b[1]} below it is worth more)"
        return math.sqrt(a[0] * b[0]) * COST[stat], f"between {a[1]} and {b[1]}"
    def computed(s):
        return 0.0 if s in judged else _anchor(w, s, inp)

    comp = next(([(computed(s), s) for s in tier if computed(s) > 0] for tier in reversed(ranking[:t])
                 if any(computed(s) > 0 for s in tier)), None)
    c = min(comp) if comp else a
    v = min(c[0] / 2, a[0])
    return v * COST[stat], f"last: half of {c[1]}" + (f" (held at {a[1]})" if v < c[0] / 2 else "")


def _covers(row: dict, lo: int, hi: int) -> bool:
    return row["levels"][0] <= lo and hi <= row["levels"][1]


# Judged from the guides' ranking when the spec has them: intellect for every mana user (its pool), spirit and
# mp5 for a spender on a cooldown, spirit for a class without mana, stamina and armour for everyone.
MANA = {"PRIEST", "MAGE", "WARLOCK", "SHAMAN", "PALADIN", "HUNTER", "DRUID"}


def judged_stats(inp: dict) -> list:
    out = ["sta", "armor"]
    if inp["class"] in MANA:
        out.append("int")
    if inp["kind"] != "caster":
        out += ["spi"] + (["mp5"] if inp["class"] in MANA else [])
    return out


def apply_judgments(w: dict, inp: dict, rows: list, lo: int, hi: int, rs: dict) -> tuple[dict, dict]:
    """This spec's judgment rows that cover the bracket: the ranking row
    gives the judged stats (`judged_stats`) top-down, a stat the guide
    leaves off ranked last; intellect never below its crit part. Then the
    wanded share and hunter melee (1 strength = 1 melee attack power for
    hunters, cMaNGOS StatSystem; the scorer's `ap` is melee and ranged).
    Stamina then scales by the health a point gives now over what it gave
    the row's sources (`stamina_scale`), never above the tier the guide puts
    over it."""
    out, how = dict(w), {}
    for row in rows:
        if row["judgment"] == "stamina" and _covers(row, lo, hi):
            todo = judged_stats(inp)
            ranked = [s for tier in row["ranking"] for s in tier]
            ranking = [list(t) for t in row["ranking"]] + [[s for s in todo if s not in ranked]]
            ranking = [t for t in ranking if t]
            for s in sorted(todo, key=lambda s: next(i for i, t in enumerate(ranking) if s in t)):
                v, h = judge(out, ranking, s, inp, {k: out[k] for k in how})
                if s == "int" and out.get("int_crit", 0) > v:
                    v, h = out["int_crit"], f"its crit part (above the ranking's {v:.2f}, {h})"
                out[s], how[s] = v, h + ("" if s in ranked else "; left off the guide's list: last")
            if "sta" in how:
                _scale_stamina(out, how, inp, ranking, stamina_scale(row, rs))
        elif row["judgment"] == "wand":
            share = sum(_share(row, L) for L in range(lo, hi + 1)) / (hi - lo + 1)
            out["wand"], how["wand"] = share * out.get("wand_per_share", 0.0), f"wanded share {share:.2f}"
    for row in rows:  # after stamina: hunter strength ranks below it
        if row["judgment"] == "hunter_melee" and _covers(row, lo, hi):
            if row.get("with") == "rap":
                melee, h = out["rap"], "ranked with attack power"
            else:
                melee, h = judge(out, row["ranking"], "str", inp, {k: out[k] for k in how})
            st = next((r for r in rows if r["judgment"] == "stamina" and _covers(r, lo, hi)), None)
            tiers = st["ranking"] if st else []
            t = next((i for i, tier in enumerate(tiers) if "str" in tier), None)
            above = [out[s] / COST[s] for tier in tiers[:t] for s in tier
                     if t is not None and s in COST and s not in ("crit", "hit") and out.get(s, 0) > 0]
            if above and melee > min(above) * COST["str"]:
                melee, h = min(above) * COST["str"], h + "; held under what the stamina row ranks above strength"
            out["str"], out["ap"], how["str"] = melee, out["rap"] + melee, h
    for k in ("int_crit", "wand_per_share"):
        out.pop(k, None)
    return out, how


def _scale_stamina(out: dict, how: dict, inp: dict, ranking: list, f: float) -> None:
    if f == 1:
        return
    def val(s):
        return out[s] / COST[s] if s in how else _anchor(out, s, inp)

    t = next(i for i, tier in enumerate(ranking) if "sta" in tier)
    above = next(([val(s) for s in tier if val(s) > 0] for tier in reversed(ranking[:t])
                  if any(val(s) > 0 for s in tier)), None)
    cap = min(above) * COST["sta"] if above else math.inf
    v = min(out["sta"] * f, max(cap, out["sta"]))
    held = " (held at the tier above)" if v < out["sta"] * f else ""
    how["sta"] += f"; x{f:g} for the health a point gives now{held}"
    out["sta"] = v


def _share(row: dict, L: int) -> float:
    return next((s["share"] for s in row["share"] if s["from"] <= L <= s["to"]), 0.0)


def scorer_keys(w: dict, inp: dict) -> dict:
    """In the gear scorer's keys (wowstats.gear): ratings per point (14 crit,
    10 hit rating to 1%), `dmgheal` with spell damage, a hunter's ranged
    weapon as `dps` (weights_for moves it to `rdps`); armour follows the guide judgment."""
    out = {k: round(w.get(k, 0.0), 4) for k in ("str", "agi", "int", "spi", "mp5", "sp", *SCHOOLS, "ap", "rap",
                                                  "wand", "sta", "haste", "armor")}
    out["critRating"], out["hitRating"] = round(w["crit"] / 14, 4), round(w["hit"] / 10, 4)
    out["dmgheal"] = out["sp"]
    out["dps"] = round(w["rdps"] if inp["class"] == "HUNTER" else w["dps"], 4)
    return out


def brackets(inp: dict, shared: dict, rules: dict, rows: list, outside: float = OUTSIDE_5SR) -> list:
    """Per bracket: the mean of each level's computed weights, then the
    judgments (which read the bracket's values), in scorer keys."""
    out = []
    for lo, hi in BRACKETS:
        ws = [weights_at(inp, shared, rules, L, outside) for L in range(lo, hi + 1)]
        m = {k: sum(w.get(k, 0.0) for w in ws) / len(ws) for k in ws[0]}
        j, how = apply_judgments(m, inp, rows, lo, hi, shared["ruleset"])
        out.append({"from": lo, "to": hi, "weights": scorer_keys(j, inp), "judged": how})
    return out


def healing_brackets(inp: dict, shared: dict, rules: dict) -> list:
    """Marginal healing in a two-minute dungeon pull on the starting mana pool.
    While mana-limited, fifteen mana buys 15/cost more casts and one MP5
    buys 24/cost. Once cast time binds, surplus mana buys no healing.
    Healing crit adds half the base heal. Normalise to +1 healing.
    """
    cls = inp["class"]
    duration = 120
    out = []
    for lo, hi in BRACKETS:
        levels = []
        for level in range(lo, hi + 1):
            rank = _rank(inp["spender"], level)
            cost = _mana(rank, level, shared["base_mana"][cls])
            casts = duration * (1 - OUTSIDE_5SR) / max(rules["gcd_s"], rank["cast_s"])
            base = shared["base_attack"][cls][str(level)]
            intellect = base["int"]
            mana = (shared["base_mana"][cls][str(level)] + min(intellect, 20) + 15 * max(0, intellect - 20)
                    + duration * OUTSIDE_5SR * (6.25 + base["spi"] * SPIRIT_MANA_S))
            pen = rules["low_level_penalty"]
            coef = rank["coef"] * (1 - max(0, pen["below"] - rank["spell_level"]) * pen["per_level"])
            healing = _damage(rank, level)
            budget = min(casts, mana / cost)
            scale = budget * coef
            def extra_mana(points):
                return (min(casts, (mana + points) / cost) - budget) * healing / scale
            crit = healing * 0.005 / coef
            curve = shared["crit"]["spell"][cls]
            int_crit = shared["crit"]["per_int_60"][cls] * curve[str(level)] / curve["60"]
            int_value = extra_mana(15 if intellect >= 20 else 1) + int_crit * crit
            levels.append({"heal": 1.0, "dmgheal": 1.0, "int": int_value,
                           "mp5": extra_mana(duration / 5), "critRating": crit / 14,
                           "spi": extra_mana(duration * OUTSIDE_5SR * SPIRIT_MANA_S)})
        weights = {k: round(sum(row[k] for row in levels) / len(levels), 4) for k in levels[0]}
        out.append({"from": lo, "to": hi, "weights": weights})
    return out


def load_judgments(path: Path = JUDGMENTS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
