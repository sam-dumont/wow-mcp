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
- A pool is not a rate (`rest_cycle`, `pool_value`): everything spent is
  drunk or eaten back, so a bigger pool only means fewer sits, each costing
  one regeneration tick. Intellect's pool part and stamina are that saving,
  from one kill of the client's expected same-level creature: its health
  over the nuke's damage per mana, its DPS (the ruleset's open-world damage)
  for the part of the fight it reaches the character. Intellect adds its
  crit part. A spender on a cooldown gets no extra casts from mana, so its
  spirit and mp5 are judged.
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


def rule(shared: dict, name: str, key: str = "value") -> float:
    """A rule in force's factor on the client value it names: 1 when the
    tables' build already holds it (shared["rules_in_build"], decided and
    checked against the tables by tools/level_weights/export.py), so a
    hotfix is counted once."""
    if name in shared.get("rules_in_build", {}):
        return 1.0
    return shared["ruleset"][name][key]


def drink_rate(shared: dict, L: int) -> float:
    """D at L: the client's usual drink, times the ruleset's drink change
    (Forever's 1 December 2026 patch: +25%) when the tables predate it."""
    return shared["drink_mana_s"][str(L)] * rule(shared, "drink_mana")


def kill_s(shared: dict) -> float:
    """A kill's whole time: the route model's prior, times the ruleset's open
    world creature health (a kill at equal damage lasts that much longer)."""
    return KILL_S * shared["ruleset"]["creature_health"]["open_world"]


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


def fight_s(inp: dict, rules: dict, shared: dict, L: int) -> float:
    """A fight's length at L: Polestar's kill-time prior (11 s at 1 to 30 s at 60, linear) times its class
    factor, times the ruleset's open-world creature health (a kill at equal damage lasts that much longer)."""
    k = rules["kill_time"]
    base = k["at_1"] + (k["at_60"] - k["at_1"]) * (L - 1) / 59
    return base * k["class_factor"][inp["class"]] * shared["ruleset"]["creature_health"]["open_world"]


def exposure(inp: dict, rules: dict, shared: dict, L: int, add: bool = False) -> float:
    """The share of a fight a creature hits the character. Melee: all of it. Ranged: all but its run in
    from the opener's range (the spender's, at the creature's run speed). The creature a tanking pet
    holds (`pet_from`, from the level the pet comes): none; an incidental one (`add`) the pet doesn't
    hold, so it reaches the character like any other."""
    reach = inp.get("reach", "melee")
    if reach == "melee":
        return 1.0
    if not add and inp.get("pet_from") and inp["pet_from"] <= L:
        return 0.0
    r = _rank(inp["spender"], L) if inp.get("spender") else None
    rng = (r or {}).get("range_yd") or 0.0
    return max(0.0, 1 - rng / rules["run_speed_yd_s"] / fight_s(inp, rules, shared, L))


def pools(inp: dict, shared: dict, L: int) -> tuple[float, float]:
    """Mana and health at L: base mana and health plus the class's base intellect and stamina and the
    kit's (`kit`: the mean uncommon item of each slot at L); 1 mana a point of intellect for the first 20,
    then 15; 1 health a point of stamina for the first 20, then the ruleset's."""
    b, k = shared["base_attack"][inp["class"]][str(L)], (inp.get("kit") or {}).get(str(L), {})
    hp_per = shared["ruleset"]["health_per_stamina"]["value"]
    mana, i, s = shared["base_mana"][inp["class"]][str(L)], b["int"] + k.get("int", 0), b["sta"] + k.get("sta", 0)
    mana = mana + min(i, 20) + 15 * max(0.0, i - 20) if mana else 0.0
    health = b["hp"] + min(s, 20) + hp_per * max(0.0, s - 20)
    return mana, health


def rest_cycle(inp: dict, shared: dict, rules: dict, L: int, outside: float = OUTSIDE_5SR,
               wand_share: float = 0.0) -> dict:
    """One kill of a same-level open-world creature (the client's expected creature health and melee DPS
    at L, the ruleset's open-world damage), and what it takes from the two pools:
    - health: the creature's DPS for the part of the fight it reaches the character (`exposure`), less
      what the kit's armour stops (armour / (armour + the client's armour constant at L));
    - mana: a caster's spells carry the kill's damage the wand doesn't (creature health x the spell share
      / the nuke's damage per mana), a spender on a cooldown casts it each cooldown of the fight; less the
      spirit regeneration outside the five-second rule in the kill's whole time (Spirit Tap included);
    - an add's mana (`add_mana`, a caster's only): the same kill's spells again, with no time to regenerate
      between the two fights. A physical spec out of mana still swings; a caster out of mana has its wand.
    Each pool is refilled by eating or drinking (F, D) in a sit; the cycle is the kill plus the longer sit."""
    cr = shared["creature"][str(L)]
    t = fight_s(inp, rules, shared, L)
    armor = (inp.get("kit") or {}).get(str(L), {}).get("armor", 0.0)
    hit = cr["dps"] * rule(shared, "enemy_damage", "open_world") * t * cr["armor_constant"] / (
        armor + cr["armor_constant"])
    main, add = hit * exposure(inp, rules, shared, L), hit * exposure(inp, rules, shared, L, add=True)
    took = main + rules["death"]["add_rate"] * add
    spent = add_mana = 0.0
    r = _rank(inp["spender"], L) if inp.get("spender") else None
    if r:
        cost = _mana(r, L, shared["base_mana"][inp["class"]])
        if inp["kind"] == "caster":
            spent = add_mana = cr["health"] * (1 - wand_share) * cost / _damage(r, L)
        else:
            spent = _loop_mana(inp, shared, rules, L, t)
        spi = shared["base_attack"][inp["class"]][str(L)]["spi"]
        k = kill_s(shared)
        spent = max(0.0, spent - k * (outside * 6.25 + spirit_factor(inp, outside, k) * spi * SPIRIT_MANA_S))
    mana, health = pools(inp, shared, L)
    sit = max(spent / drink_rate(shared, L), took / shared["food_hp_s"][str(L)])
    return {"mana_spent": spent, "mana": mana, "health_lost": took, "add_lost": add, "health": health,
            "add_mana": add_mana, "cycle_s": kill_s(shared) + sit}


def _loop_mana(inp: dict, shared: dict, rules: dict, L: int, t: float) -> float:
    """A physical spec's mana a fight of t seconds: its spender (and what goes with it) each cooldown, and
    what it casts once a kill."""
    loop, base = inp.get("mana_loop") or {"each": inp["spender"]}, shared["base_mana"][inp["class"]]

    def cost(ranks):
        r = _rank(ranks or [], L)
        return _mana(r, L, base) if r else 0.0

    each = _rank(loop["each"], L)
    out = sum(cost(rr) for rr in loop.get("kill", []))
    if each:
        n = t / max(rules["gcd_s"], each.get("cd_s") or 0.0, each.get("cast_s") or 0.0)
        out += n * (_mana(each, L, base) + sum(cost(rr) for rr in loop.get("with", [])))
    return out


def pool_value(drain: float, pool: float, per_point: float, cycle: float, tick: float, ref: float) -> float:
    """What a pool's point saves, in the reference stat: everything spent is drunk or eaten back (a pool is
    not a rate), so a bigger pool only means fewer sits, and a sit's fixed cost is one regeneration tick
    (half a tick waiting for the first, half wasted on the last). Sits a kill: drain / pool; a point
    saves tick x drain x per_point / pool^2 seconds a kill, a share of the cycle worth `ref` (a cycle's
    damage in the reference stat: what 100% more damage is worth)."""
    if drain <= 0 or pool <= 0:
        return 0.0
    return tick * drain * per_point / pool ** 2 / cycle * ref


def pool_weights(inp: dict, shared: dict, rules: dict, L: int, outside: float = OUTSIDE_5SR,
                 wand_share: float = 0.0) -> dict:
    """Intellect's pool part and stamina at L (`rest_cycle`, `pool_value`). Health also decides deaths: an
    incidental creature joins a kill at the route model's add rate, and the character dies to it when the
    bar can't take another fight's loss: first order, the share of the bar the add's fight costs (the add
    reaches the character even where a pet holds the kill's creature). A point then saves add rate x a
    death's cost x the add's loss x the health a point gives / pool^2, on top of the sits. A caster also
    needs its mana bar to fail: out of mana alone it wands and fears, low on health alone it heals or kills
    first. Recorded solo same-level add fights of a mana class: 0 deaths in 6 that ran out of mana only, 0
    in 7 under 10% health only, 9 in 9 where both ran out. So a caster's death is the product of the two
    shares: stamina's term is weighed by the add's share of the mana bar, intellect gets the same term on
    the add's mana weighed by its share of the health bar."""
    c = rest_cycle(inp, shared, rules, L, outside, wand_share)
    tick, ref = rules["regen_tick_s"], inp["damage_ref"][str(L)]
    hp_per = shared["ruleset"]["health_per_stamina"]["value"]
    death = rules["death"]["add_rate"] * rules["death"]["cost_s"]
    # A caster dies when both bars run out: the wand and fears outlast an empty mana bar, and with mana it
    # heals or kills before the health runs out. The chance is the product of the two shares, so each
    # point's death term is weighed by the other bar's share (a physical spec: health alone).
    share_h = min(1.0, c["add_lost"] / c["health"]) if c["health"] else 1.0
    share_m = min(1.0, c["add_mana"] / c["mana"]) if c["add_mana"] and c["mana"] else 1.0
    return {"int_pool": pool_value(c["mana_spent"], c["mana"], 15, c["cycle_s"], tick, ref)
            + pool_value(c["add_mana"], c["mana"], 15, c["cycle_s"], death * share_h, ref),
            "sta": pool_value(c["health_lost"], c["health"], hp_per, c["cycle_s"], tick, ref)
            + pool_value(c["add_lost"], c["health"], hp_per, c["cycle_s"], death * share_m, ref)}


def weights_at(inp: dict, shared: dict, rules: dict, L: int, outside: float = OUTSIDE_5SR,
               wand_share: float = 0.0) -> dict:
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
    pw = pool_weights(inp, shared, rules, L, outside, wand_share)
    w["sta"], w["int"] = pw["sta"], pw["int_pool"]
    if inp["kind"] == "caster":
        v = mana_value(inp, shared, rules, L)
        w["int"] += shared["crit"]["per_int_60"][cls] * crit1 * spell[str(L)] / spell["60"]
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


# Judged from the guides' ranking when the spec has them: spirit and mp5 for a spender on a cooldown, spirit
# for a class without mana, armour for everyone. Intellect and stamina are computed (`pool_weights`).
MANA = {"PRIEST", "MAGE", "WARLOCK", "SHAMAN", "PALADIN", "HUNTER", "DRUID"}
COMPUTED_POOLS = ("sta", "int")


def judged_stats(inp: dict) -> list:
    out = ["armor"]
    if inp["kind"] != "caster":
        out += ["spi"] + (["mp5"] if inp["class"] in MANA else [])
    return out


def apply_judgments(w: dict, inp: dict, rows: list, lo: int, hi: int, rs: dict) -> tuple[dict, dict]:
    """This spec's judgment rows that cover the bracket: the ranking row
    gives the judged stats (`judged_stats`) top-down, a stat the guide
    leaves off ranked last; the computed intellect and stamina leave the
    ranking (their place in it no longer prices anything). Then the wanded share and hunter melee (1 strength =
    1 melee attack power for hunters, cMaNGOS StatSystem; the scorer's `ap`
    is melee and ranged)."""
    out, how = dict(w), {}
    for row in rows:
        if row["judgment"] == "stamina" and _covers(row, lo, hi):
            todo = judged_stats(inp)
            ranked = [s for tier in row["ranking"] for s in tier]
            ranking = [list(t) for t in row["ranking"]] + [[s for s in todo if s not in ranked]]
            ranking = [t for t in ranking if t]
            ranking = [t for t in ([s for s in t if s not in COMPUTED_POOLS] for t in ranking) if t]
            for s in sorted(todo, key=lambda s: next(i for i, t in enumerate(ranking) if s in t)):
                v, h = judge(out, ranking, s, inp, {k: out[k] for k in how})
                out[s], how[s] = v, h + ("" if s in ranked else "; left off the guide's list: last")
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
                     if t is not None and s in COST and s not in ("crit", "hit", *COMPUTED_POOLS) and out.get(s, 0) > 0]
            if above and melee > min(above) * COST["str"]:
                melee, h = min(above) * COST["str"], h + "; held under what the stamina row ranks above strength"
            out["str"], out["ap"], how["str"] = melee, out["rap"] + melee, h
    out.pop("wand_per_share", None)
    return out, how


def _share(row: dict, L: int) -> float:
    return next((s["share"] for s in row["share"] if s["from"] <= L <= s["to"]), 0.0)


def scorer_keys(w: dict, inp: dict) -> dict:
    """In the gear scorer's keys (wow_forever_coach.gear): ratings per point (14 crit,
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
        wand = next((r for r in rows if r["judgment"] == "wand"), None)
        ws = [weights_at(inp, shared, rules, L, outside, _share(wand, L) if wand else 0.0)
              for L in range(lo, hi + 1)]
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
