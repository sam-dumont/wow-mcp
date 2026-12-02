"""The simple levelling weights (variant 2 of docs/level-weights.md's
comparison): one-line conversions per level for the damage stats, the
kill-and-rest arithmetic only for spirit, intellect, stamina, mp5 and armour.

No rotation search, no talent optimiser. What it reads at level L: the
game's own tables as tools/level_weights/export.py stores them (spell ranks,
talent ranks, crit per intellect, the reference creature, water, food,
wands; never variant 1's results), and what this file declares per class:

- MIX: the share of damage by source per bracket, stated, not derived;
- ROTATION: the casts per kill and the filler per bracket;
- TALENTS: the talents a levelling build has at each level, listed.

Damage stats, each as damage gained over the damage +1 spell damage gains:
- spell damage: coefficient / base damage of the class's main nuke at L,
  times the share of damage spells do (the wand's gets none);
- school damage: that school's share of the spell damage;
- crit (+1%): 1% x the share of damage that can crit x the crit bonus;
- hit (+1%): 1% / hit chance, on each source whose miss is above the floor;
- wand (+1 DPS): the wand's share / the reference wand's DPS.

Spirit, intellect (its mana; its crit is a damage stat), stamina, mp5 and
armour: the seconds one point saves in drinking, eating and rest sessions
after a fight of the declared rotation, over the seconds +1 spell damage
saves in that fight.
"""

from __future__ import annotations

import statistics

STATS = ("sp", "spShadow", "spHoly", "int", "spi", "mp5", "crit", "hit", "armor", "sta", "wand")
BRACKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 59)]

# PRIEST. The damage mix: Smite and Shadow Word: Pain first; the wand carries
# the fights from 11 to 40 (Warcraft Tavern: "Wands are a major part of your
# DPS, especially in the first 40 levels"); Shadowform and Mind Flay after 40.
# crit: the share of damage that can crit (Smite, Mind Blast; periodic damage
# and wands don't).
MIX = {
    "PRIEST": {
        (1, 10): {"holy": 0.5, "shadow": 0.3, "wand": 0.2, "crit": 0.5},
        (11, 20): {"holy": 0.1, "shadow": 0.4, "wand": 0.5, "crit": 0.2},
        (21, 30): {"holy": 0.0, "shadow": 0.5, "wand": 0.5, "crit": 0.25},
        (31, 40): {"holy": 0.0, "shadow": 0.55, "wand": 0.45, "crit": 0.25},
        (41, 50): {"holy": 0.0, "shadow": 0.9, "wand": 0.1, "crit": 0.3},
        (51, 59): {"holy": 0.0, "shadow": 1.0, "wand": 0.0, "crit": 0.3},
    },
}
# The rotation: casts per kill, then the filler until the creature dies.
ROTATION = {
    "PRIEST": {
        (1, 10): {"casts": {"dot": 1}, "filler": "smite", "main": "smite"},
        (11, 20): {"casts": {"dot": 1, "nuke": 1}, "filler": "wand", "main": "nuke"},
        (21, 30): {"casts": {"dot": 1, "nuke": 2}, "filler": "wand", "main": "nuke"},
        (31, 40): {"casts": {"dot": 1, "nuke": 2}, "filler": "wand", "main": "nuke"},
        (41, 50): {"casts": {"dot": 1, "nuke": 2}, "filler": "flay", "main": "nuke"},
        (51, 59): {"casts": {"dot": 1, "nuke": 2}, "filler": "flay", "main": "nuke"},
    },
}


def talents_at(cls: str, L: int) -> dict:
    """The levelling build's talents at L, listed (Warcraft Tavern's order:
    Spirit Tap, then Wand Specialization, then down Shadow to Shadowform):
    a point a level from 10."""
    assert cls == "PRIEST"
    pts = max(0, L - 9)
    order = [("Spirit Tap", 5), ("Wand Specialization", 2), ("Shadow Focus", 5), ("Improved Shadow Word: Pain", 2),
             ("Improved Mind Blast", 5), ("Mind Flay", 1), ("Dark Inspiration", 5), ("Darkness", 5),
             ("Shadowform", 1)]
    out = {}
    for name, n in order:
        take = min(n, pts)
        if take:
            out[name] = take
        pts -= take
    return out


def _rank(t: dict, r: int) -> float:
    return (t["ranks"][r - 1] if "ranks" in t else t["per_rank"] * r) if r else 0.0


def _spell(src: dict, fam: str, L: int) -> dict | None:
    have = [r for r in src["client"]["spells"].get(fam, []) if r["avail"] <= L]
    return have[-1] if have else None


def _dmg(sp: dict, L: int, power: float, rules: dict) -> float:
    top = sp["max_level"] or L
    base = sp["base"] + sp["ppl"] * max(0, min(L, top) - sp["base_level"])
    pen = rules["low_level_penalty"]
    coef = sp["coef"] * (max(0.0, 1 - (pen["below"] - sp["spell_level"]) * pen["per_level"])
                         if sp["spell_level"] < pen["below"] else 1.0)
    n = sp.get("ticks") or 1
    return n * (base + coef * power), n * coef


def _bracket(table: dict, L: int):
    return next(v for (lo, hi), v in table.items() if lo <= L <= hi)


def _wand(src: dict, L: int) -> dict:
    near = [w for w in src["wands"] if L - 5 <= w["from"] <= L] or [
        max((w for w in src["wands"] if w["from"] <= L), key=lambda w: w["from"],
            default={"dps": 0.0, "speed_s": 1.5})]
    return {"dps": statistics.median(w["dps"] for w in near)}


def damage_weights(src: dict, cls: str, L: int, rules: dict) -> dict:
    """The damage stats at L, per +1 spell damage."""
    mix, rot, tal = _bracket(MIX[cls], L), _bracket(ROTATION[cls], L), talents_at(cls, L)
    td = src["client"]["talents"]
    main = _spell(src, rot["main"], L) or _spell(src, "smite", L)
    total, coef = _dmg(main, L, 0.0, rules)
    spells = mix["holy"] + mix["shadow"]
    g_sp = spells * coef / total
    bonus = rules["spell_crit_bonus"] * (2.0 if tal.get("Shadowform") else 1.0)
    miss = {"holy": rules["spell_miss_same_level_pct"], "wand": rules["spell_miss_same_level_pct"],
            "shadow": rules["spell_miss_same_level_pct"] - _rank(td["Shadow Focus"], tal.get("Shadow Focus", 0))}
    floor = rules["spell_miss_floor_pct"]
    g_hit = sum(mix[s] * 0.01 / (1 - max(floor, m) / 100) for s, m in miss.items() if m > floor)
    wand = _wand(src, L)["dps"] * (1 + _rank(td["Wand Specialization"], tal.get("Wand Specialization", 0)) / 100)
    g = {"crit": 0.01 * mix["crit"] * bonus, "hit": g_hit, "wand": (mix["wand"] / wand) if wand else 0.0}
    w = {k: v / g_sp for k, v in g.items()}
    w["spShadow"] = mix["shadow"] / spells if spells else 0.0
    w["spHoly"] = mix["holy"] / spells if spells else 0.0
    w["int_crit"] = src["sod"]["per_int"][str(L)] * 100 * w["crit"]
    return w


def _rest(need: float, sit: float, rate, gap: float) -> float:
    """Seconds sitting so that sit x t + the regeneration over t + gap covers need."""
    def got(t: float) -> float:
        return sit * t + rate(t + gap)
    if need <= got(0.0):
        return 0.0
    lo, hi = 0.0, 1.0
    while got(hi) < need and hi < 3600:
        hi *= 2
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if got(mid) >= need else (mid, hi)
    return hi


def cycle(src: dict, cls: str, L: int, rules: dict, d: dict) -> float:
    """One kill's seconds with the declared rotation: the fight, then
    max(drinking, eating), plus the rest sessions' overhead."""
    rot, tal = _bracket(ROTATION[cls], L), talents_at(cls, L)
    td = src["client"]["talents"]
    mob, base = src["cmangos"]["mob"][str(L)], src["cmangos"]["base"][str(L)]
    form = bool(tal.get("Shadowform"))
    sp = d.get("sp", 0.0)
    done, t, mana = 0.0, 0.0, 0.0
    for fam, n in rot["casts"].items():
        s = _spell(src, fam, L)
        if not s:
            continue
        done += n * _dmg(s, L, sp, rules)[0]
        t += n * max(rules["gcd_s"], s["cast_s"])
        mana += n * s["mana"] * (0.5 if form and s["school"] == "shadow" else 1.0)
    fs = _spell(src, rot["filler"], L) if rot["filler"] != "wand" else None
    if rot["filler"] == "wand":
        dps = _wand(src, L)["dps"] * (1 + _rank(td["Wand Specialization"], tal.get("Wand Specialization", 0)) / 100)
        mps = 0.0
    else:
        fs = fs or _spell(src, "smite", L)
        c = max(rules["gcd_s"], fs["cast_s"])
        dps, mps = _dmg(fs, L, sp, rules)[0] / c, fs["mana"] * (0.5 if form and fs["school"] == "shadow" else 1) / c
    hp = mob["hp"]
    t_fill = max(0.0, hp - done) / dps if dps else 0.0
    t_kill = (t * hp / done) if done >= hp else t + t_fill
    mana += mps * t_fill
    reg = rules["regen"]
    spi = base["spi"] + d.get("spi", 0.0)
    mp5 = d.get("mp5", 0.0) / 5
    tap = _rank(td["Spirit Tap"], tal.get("Spirit Tap", 0)) / 100 * td["Spirit Tap"]["spirit_pct"] / 100
    tap_s = td["Spirit Tap"]["duration_s"]

    def mana_regen(u: float) -> float:  # spirit's and mp5's mana over u seconds after the kill
        r = reg["mana_per_spirit_s"] * spi
        return mp5 * u + (r + reg["mana_base_s"]) * u + r * tap * min(u, tap_s)

    def hp_regen(u: float) -> float:
        r = reg["health_per_spirit_s"] * spi
        return (r + reg["health_base_s"]) * u + r * tap * min(u, tap_s)

    # The gap to the next pull: a kill's whole time (the route model's 40 s)
    # less the reference fight, Smite alone with no talents and no gear: the
    # same stated input as docs/level-weights.md's, from the same tables.
    smite = _spell(src, "smite", L)
    ref_fight = hp / (_dmg(smite, L, 0.0, rules)[0] / max(rules["gcd_s"], smite["cast_s"]))
    gap = max(0.0, rules["reference_kill_s"] - ref_fight)
    free = t_fill if rot["filler"] == "wand" else 0.0  # the wand spends no mana: spirit runs past five seconds
    in_fight = mp5 * t_kill + (reg["mana_per_spirit_s"] * spi + reg["mana_base_s"]) * max(0.0, free - 5)
    k = rules["armor"]["k_base"] + rules["armor"]["k_per_level"] * L
    armor = d.get("armor", 0.0)
    taken = mob["melee_dps"] * (1 - armor / (armor + k)) * t_kill * (0.85 if form else 1.0)
    water = max((r for r in src["client"]["water"] if r["req"] <= L), key=lambda r: r["req"])["per_5s"] / 5
    food = max((r for r in src["client"]["food"] if r["req"] <= L), key=lambda r: r["req"])["per_5s"] / 5
    t_drink = _rest(mana - in_fight, water, mana_regen, gap)
    t_eat = _rest(taken, food * 1.0, lambda u: hp_regen(u) * reg["sitting"], gap)
    i, s = base["int"] + d.get("int", 0.0), base["sta"] + d.get("sta", 0.0)
    pool_m = base["base_mana"] + min(i, 20) + 15 * max(0.0, i - 20)
    pool_h = base["base_hp"] + min(s, 20) + 10 * max(0.0, s - 20)
    sessions = max(water * t_drink / pool_m, food * t_eat / pool_h)
    return t_kill + max(t_drink, t_eat) + rules["reference_session_s"] * sessions


def weights_at(src: dict, cls: str, L: int, rules: dict) -> dict:
    dmg = damage_weights(src, cls, L, rules)
    base = cycle(src, cls, L, rules, {})
    ref = base - cycle(src, cls, L, rules, {"sp": 1.0})
    rest = {k: (base - cycle(src, cls, L, rules, {k: 1.0})) / ref if ref > 0 else 0.0
            for k in ("spi", "int", "mp5", "sta", "armor")}
    return {"sp": 1.0, "spShadow": dmg["spShadow"], "spHoly": dmg["spHoly"], "crit": dmg["crit"], "hit": dmg["hit"],
            "wand": dmg["wand"], "int": dmg["int_crit"] + rest["int"], "spi": rest["spi"], "mp5": rest["mp5"],
            "sta": rest["sta"], "armor": rest["armor"]}


def brackets(src: dict, cls: str, rules: dict) -> list[dict]:
    """Per bracket: the mean of each level's weights, in the scorer's keys."""
    out = []
    for lo, hi in BRACKETS:
        ws = [weights_at(src, cls, L, rules) for L in range(lo, hi + 1)]
        m = {k: round(statistics.mean(max(0.0, w[k]) for w in ws), 3) for k in STATS}
        out.append({"from": lo, "to": hi, "weights": {
            "sp": 1.0, "dmgheal": 1.0, "spShadow": m["spShadow"], "spHoly": m["spHoly"], "int": m["int"],
            "spi": m["spi"], "mp5": m["mp5"], "critRating": round(m["crit"] / 14, 4),
            "hitRating": round(m["hit"] / 10, 4), "armor": m["armor"], "sta": m["sta"], "wand": m["wand"]}})
    return out
