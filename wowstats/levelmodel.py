"""The levelling stat model: how many seconds one kill costs a character at
level L, and so what one point of a stat is worth in kills per hour
(docs/level-weights.md has the method and every input's source).

One kill's cycle is the fight plus the rest after it:

    cycle = t_kill + t_rest,  t_rest = max(drinking, eating)

- t_kill: a fixed spell order (a damage-over-time spell at the pull, the
  cooldown nuke whenever it is ready, a filler in between) against one
  creature of the character's level, its health the reference's (or the
  player's fights'). Each spell's expected damage is its client numbers
  (base points, points per level, bonus coefficient, ticks) times hit,
  crit and the talents' multipliers.
- drinking: the mana spent in the fight, less the regeneration the fight
  allowed (mp5 only: casting all fight long keeps the five-second rule on),
  refilled by water plus spirit regeneration once five seconds have passed
  since the last cast; Spirit Tap and Dark Inspiration raise spirit in
  their windows.
- eating: the melee damage taken in the fight (creature DPS after armour)
  refilled by food plus spirit's health regeneration, sitting.

Kills per hour = 3600 / (cycle + whatever the cycle doesn't hold: travel,
looting). That last part is the same with or without a stat point, so a
weight, the cycle seconds one point saves over those one point of spell
damage saves, doesn't need it.

Pure functions over plain dicts: tools/level_weights/export.py runs them
over the reference inputs it stores in data/level-weights.json, and its
--check runs them again over the stored inputs.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

# The stats the model prices, and the step one "point" is (a weight is per
# step: +1 spell damage, +1% crit or hit, +1 armour...).
STATS = ("sp", "spShadow", "spHoly", "int", "spi", "mp5", "crit", "hit", "armor", "sta", "wand")
STEP = {"crit": 1.0, "hit": 1.0}
HORIZON_S = 600.0  # a fight longer than this is not a levelling kill: the timeline stops there


@dataclass(frozen=True)
class Stats:
    """What the character brings: base stats plus gear, as plain numbers.
    crit and hit are percent from gear (the base crit comes from intellect)."""

    sp: float = 0.0
    spShadow: float = 0.0
    spHoly: float = 0.0
    int: float = 0.0
    spi: float = 0.0
    mp5: float = 0.0
    crit: float = 0.0
    hit: float = 0.0
    armor: float = 0.0
    sta: float = 0.0
    wand: float = 0.0  # wand DPS on top of the reference wand's

    def plus(self, key: str, d: float) -> Stats:
        return replace(self, **{key: getattr(self, key) + d})


@dataclass
class Result:
    t_kill: float
    t_drink: float
    t_eat: float
    mana: float
    taken: float
    filler: str
    t_session: float = 0.0  # session overhead per kill: overhead x sessions per kill
    sessions: float = 0.0
    cycle: float = field(init=False)

    def __post_init__(self):
        self.cycle = self.t_kill + max(self.t_drink, self.t_eat) + self.t_session


def talent(inputs: dict, talents: dict, name: str, key: str = "per_rank") -> float:
    """A talent's value at the character's rank: the client's rank curve's
    point for that rank (stored in the inputs), or rank x a fixed value."""
    t = inputs["talents"].get(name)
    r = talents.get(name, 0)
    if not t or not r:
        return 0.0
    return t["ranks"][r - 1] if key == "per_rank" and "ranks" in t else t[key] * r


def spell_damage(sp: dict, level: int) -> float:
    """A spell rank's base damage at `level` (per hit, per tick): base
    points plus points per level from its base level up to its max level
    (SpellLevels), the variance being symmetric about it."""
    top = sp["max_level"] or level
    return sp["base"] + sp["ppl"] * max(0, min(level, top) - sp["base_level"])


def coefficient(sp: dict, rules: dict) -> float:
    """The client's bonus coefficient, less the low-level penalty for a
    rank below level 20: (1 - (20 - spell level) x 0.0375)."""
    pen = rules["low_level_penalty"]
    lvl = sp["spell_level"]
    if lvl < pen["below"]:
        return sp["coef"] * max(0.0, 1 - (pen["below"] - lvl) * pen["per_level"])
    return sp["coef"]


# --- what a spec supplies ---------------------------------------------------------
#
# Everything above and below this section is the class-agnostic part: the
# kill-and-rest cycle, the finite differences, the split. A spec plugs in a
# `Hooks`: its resource, the stats it prices, its rotation as a timeline of
# events and their damage, its fillers, and the few talents that change the
# shared formulas (hit, crit bonus, spirit, damage taken). What it is, which
# build it levels in and why: wowstats/levelspecs.py.


@dataclass(frozen=True)
class Hooks:
    resource: str  # "mana", later "rage", "energy"
    stats: tuple
    timeline: object  # (inputs, talents, rules, filler) -> events (time, key, 1, start, end, mana)
    damage_by_time: object  # (st, inputs, talents, rules, events) -> {time: expected damage}
    fillers: object  # (inputs, talents) -> the filler keys the character has
    hit_bonus: object = lambda inputs, talents, school: 0.0
    crit_bonus_mult: object = lambda inputs, talents, school: 1.0
    spirit_mult: object = lambda u, inputs, talents: 1.0
    taken_mult: object = lambda inputs, talents: 1.0


def hooks(inputs: dict) -> Hooks:
    """The spec's hooks: `inputs["spec"]` ("PRIEST/shadow"), the reference's
    spec when the inputs don't say (the data file's first one)."""
    return HOOKS[inputs.get("spec", "PRIEST/shadow")]


def chances(st: Stats, inputs: dict, talents: dict, rules: dict, school: str) -> tuple[float, float, float]:
    """(hit chance, crit chance, crit bonus) of a spell of this school."""
    h = hooks(inputs)
    miss = rules["spell_miss_same_level_pct"] - st.hit - h.hit_bonus(inputs, talents, school)
    miss = max(rules["spell_miss_floor_pct"], miss)
    crit = inputs["crit"]["base"] + (inputs["base"]["int"] + st.int) * inputs["crit"]["per_int"] + st.crit / 100
    bonus = rules["spell_crit_bonus"] * h.crit_bonus_mult(inputs, talents, school)
    return 1 - miss / 100, min(1.0, crit), bonus


def school_power(st: Stats, school: str) -> float:
    return st.sp + (st.spShadow if school == "shadow" else st.spHoly if school == "holy" else 0)


def fight(st: Stats, inputs: dict, talents: dict, rules: dict, filler: str) -> tuple[float, float, float, float]:
    """(seconds to kill, mana spent by then, seconds of the fight past the
    five-second rule, seconds from the last mana spent to the kill): the
    expected damage of the events landing at each moment, summed along the
    timeline and taken as linear between moments, until the creature's
    health. Wand shots spend no mana, so spirit regenerates while wanding
    once five seconds have passed since the last spell (warcraft.wiki.gg
    'Mana regeneration': the window counts from the end of the cast)."""
    hp = inputs["mob"]["hp"]
    h = hooks(inputs)
    events = h.timeline(inputs, talents, rules, filler)
    at = h.damage_by_time(st, inputs, talents, rules, events)
    done, prev_t, kill = 0.0, 0.0, HORIZON_S
    for te in sorted(at):
        dmg = at[te]
        if dmg > 0 and done + dmg >= hp:
            kill = prev_t + (te - prev_t) * (hp - done) / dmg
            break
        done += dmg
        prev_t = te
    mana = 0.0
    for (_te, _key, _share, ms, me, m) in events:
        if ms >= kill:
            continue
        mana += m * (1.0 if me <= kill or me == ms else (kill - ms) / (me - ms))
    five = rules["regen"]["five_second_rule_s"]
    spends = sorted({min(me, kill) for (_te, _k, _s, ms, me, m) in events if m > 0 and ms < kill})
    if not spends:
        return kill, mana, kill, five
    free = sum(max(0.0, b - a - five) for a, b in zip(spends, [*spends[1:], kill], strict=True))
    return kill, mana, free, kill - spends[-1]


def integral(rate_fn, a: float, b: float, step: float = 0.25) -> float:
    """The integral of rate_fn over [a, b] (piecewise constant, breaks on
    quarter seconds)."""
    out, u = 0.0, a
    while u < b - 1e-12:
        nxt = min(b, (int(u / step) + 1) * step)
        out += rate_fn(u) * (nxt - u)
        u = nxt
    return out


def rest_needed(need: float, sit_rate: float, regen, gap: float) -> float:
    """Seconds sitting (eating or drinking at sit_rate) so that the sitting
    plus the regeneration over the sitting and the gap after it cover
    `need`: sit_rate x t + regen(t, t + gap) >= need. Bisection."""
    if need <= regen(0.0, gap):
        return 0.0
    lo, hi = 0.0, 1.0
    while sit_rate * hi + regen(hi, gap) < need and hi < 3600:
        hi *= 2
    for _ in range(50):
        mid = (lo + hi) / 2
        if sit_rate * mid + regen(mid, gap) >= need:
            hi = mid
        else:
            lo = mid
    return hi


def pools(st: Stats, inputs: dict, rules: dict) -> tuple[float, float]:
    """(max mana, max health): base plus intellect's and stamina's (the first
    20 points give 1 each, every point past them 15 mana or 10 health:
    cMaNGOS Unit::GetManaBonusFromIntellect, GetHealthBonusFromStamina)."""
    p = inputs["pool"]
    i = p["int"] + st.int
    s = p["sta"] + st.sta
    return (p["base_mana"] + min(i, 20) + 15 * max(0.0, i - 20),
            p["base_hp"] + min(s, 20) + 10 * max(0.0, s - 20))


def cycle(st: Stats, inputs: dict, talents: dict, rules: dict, filler: str) -> Result:
    """One kill's cycle. After the kill the character sits (water, food)
    as long as it must, then spends the gap to the next pull (running,
    looting: `gap_s`); spirit regenerates over both, mana only from five
    seconds after the last cast, health at 1.5x while sitting. Each rest is
    a session with a fixed overhead (`session_s`); a session refills the
    pool, so sessions per kill = what sitting restores per kill / the pool."""
    t_kill, mana, free_s, since = fight(st, inputs, talents, rules, filler)
    spi = inputs["base"]["spi"] + st.spi
    mp5 = st.mp5 / 5
    reg = rules["regen"]
    gap = inputs["gap_s"]
    five = reg["five_second_rule_s"]

    h = hooks(inputs)
    if h.resource != "mana":
        raise NotImplementedError(f"{inputs['spec']}: the {h.resource} cycle isn't modelled yet")

    def spirit_mana(u: float) -> float:
        if u + since < five:
            return mp5
        return mp5 + reg["mana_per_spirit_s"] * spi * h.spirit_mult(u, inputs, talents) + reg["mana_base_s"]

    def mana_regen(t: float, g: float) -> float:
        return integral(spirit_mana, 0.0, t + g)

    def spirit_hp(u: float) -> float:
        return reg["health_per_spirit_s"] * spi * h.spirit_mult(u, inputs, talents) + reg["health_base_s"]

    def hp_regen(t: float, g: float) -> float:
        return reg["sitting"] * integral(spirit_hp, 0.0, t) + integral(spirit_hp, t, t + g)

    armor = st.armor
    k = rules["armor"]["k_base"] + rules["armor"]["k_per_level"] * inputs["level"]
    taken = inputs["mob"]["melee_dps"] * (1 - armor / (armor + k)) * t_kill * h.taken_mult(inputs, talents)
    in_fight = mp5 * t_kill + (reg["mana_per_spirit_s"] * spi + reg["mana_base_s"]) * free_s
    water, food = inputs["water"]["mana_per_s"], inputs["food"]["health_per_s"]
    t_drink = rest_needed(mana - in_fight, water, mana_regen, gap)
    t_eat = rest_needed(taken, food, hp_regen, gap)
    pool_m, pool_h = pools(st, inputs, rules)
    sat_m = water * t_drink + integral(spirit_mana, 0.0, t_drink)
    sat_h = food * t_eat + reg["sitting"] * integral(spirit_hp, 0.0, t_eat)
    sessions = max(sat_m / pool_m, sat_h / pool_h)
    return Result(t_kill, t_drink, t_eat, mana, taken, filler, inputs.get("session_s", 0.0) * sessions, sessions)


def best(st: Stats, inputs: dict, talents: dict, rules: dict) -> Result:
    """The cycle with the faster filler of those the character has: Mind
    Flay (talent), Smite, or the wand, which wins when its damage per second
    beats a spell's once the spell's mana is paid back in drinking."""
    options = hooks(inputs).fillers(inputs, talents) or ["none"]
    return min((cycle(st, inputs, talents, rules, f) for f in options), key=lambda r: (r.cycle, r.filler))


def weights(st: Stats, inputs: dict, talents: dict, rules: dict) -> dict:
    """Seconds per kill one step of each stat saves, over what one point of
    spell damage saves (the filler held at the base's choice). sp = 1.
    Each weight splits into its kill-speed part (the fight's seconds) and
    its downtime part (rest and sessions): `kill` + `downtime` = the weight."""
    base = best(st, inputs, talents, rules)
    flt = base.filler

    def gain(key: str) -> tuple[float, float]:
        r = cycle(st.plus(key, STEP.get(key, 1.0)), inputs, talents, rules, flt)
        return base.cycle - r.cycle, base.t_kill - r.t_kill

    raw = {k: gain(k) for k in hooks(inputs).stats}
    ref = raw["sp"][0]
    out = {k: (g / ref if ref > 0 else 0.0) for k, (g, _) in raw.items()}
    kill = {k: (gk / ref if ref > 0 else 0.0) for k, (_, gk) in raw.items()}
    return {"weights": out, "kill": kill, "downtime": {k: out[k] - kill[k] for k in raw},
            # the cycle's share one step saves (all, and in the fight): what brackets average
            "share": {k: g / base.cycle for k, (g, _) in raw.items()},
            "share_kill": {k: gk / base.cycle for k, (_, gk) in raw.items()},
            "base": {"t_kill": base.t_kill, "t_drink": base.t_drink, "t_eat": base.t_eat, "t_session": base.t_session,
                     "sessions": base.sessions, "cycle": base.cycle, "mana": base.mana, "taken": base.taken,
                     "filler": base.filler, "sp_gain_s": ref}}


# --- PRIEST/shadow ------------------------------------------------------------------


def multiplier(inputs: dict, talents: dict, school: str) -> float:
    if school != "shadow":
        return 1.0
    m = 1 + talent(inputs, talents, "Darkness") / 100
    if talents.get("Shadowform"):
        m *= 1 + inputs["talents"]["Shadowform"]["damage_pct"] / 100
    return m


def mana_cost(sp: dict, inputs: dict, talents: dict) -> float:
    c = sp["mana"]
    if sp["school"] == "shadow" and talents.get("Shadowform"):
        c *= 1 + inputs["talents"]["Shadowform"]["mana_pct"] / 100
    return c


def timeline(inputs: dict, talents: dict, rules: dict, filler: str) -> list[tuple]:
    """The fight's events, stat-free: (time the damage lands, spell key,
    damage share of one cast that lands then, mana start, mana end, mana).
    The order: the DoT at the pull, the nuke on cooldown, the filler."""
    spells = inputs["spells"]
    gcd = rules["gcd_s"]
    ev: list[tuple] = []
    t = 0.0
    if "dot" in spells:
        d = spells["dot"]
        ticks = d["ticks"] + int(talent(inputs, talents, "Improved Shadow Word: Pain") / d["period_s"])
        ev += [(d["period_s"] * k, "dot", 1.0, 0.0, gcd, mana_cost(d, inputs, talents) / ticks) for k in
               range(1, ticks + 1)]
        t = gcd
    nuke = spells.get("nuke")
    nuke_cd = (nuke["cd_s"] - talent(inputs, talents, "Improved Mind Blast")) if nuke else None
    ready = t
    fill = spells.get(filler)
    while t < HORIZON_S and (nuke or fill):
        if nuke and t >= ready:
            c = max(nuke["cast_s"], gcd)
            ev.append((t + nuke["cast_s"], "nuke", 1.0, t, t + c, mana_cost(nuke, inputs, talents)))
            ready = t + nuke_cd
            t += c
        elif fill and filler == "wand":
            c = fill["speed_s"]
            ev.append((t + c, "wand", 1.0, t, t + c, 0.0))
            t += c
        elif fill:
            c = max(fill["cast_s"], gcd)
            n = fill.get("ticks") or 1
            cost = mana_cost(fill, inputs, talents)
            if fill.get("channel"):
                ev += [(t + fill["cast_s"] * k / n, filler, 1.0, t, t + c, cost / n) for k in range(1, n + 1)]
            else:
                ev.append((t + fill["cast_s"], filler, 1.0, t, t + c, cost))
            t += c
        else:
            t = ready
    return sorted(ev)


def wand_dps(st: Stats, inputs: dict, talents: dict, rules: dict) -> float:
    """The wand's expected damage per second: its DPS (the reference wand's,
    plus gear) x Wand Specialization x spell hit (a wand's damage is magic,
    its Shoot a spell). No crit, no spell damage (warcraft.wiki.gg 'Wand')."""
    w = inputs.get("wand") or {}
    hit, _, _ = chances(st, inputs, talents, rules, "wand")
    return (w.get("dps", 0.0) + st.wand) * (1 + talent(inputs, talents, "Wand Specialization") / 100) * hit


def event_damage(st: Stats, inputs: dict, talents: dict, rules: dict, key: str, k_tick: int = 0) -> float:
    if key == "wand":
        return wand_dps(st, inputs, talents, rules) * inputs["spells"]["wand"]["speed_s"]
    sp = inputs["spells"][key]
    school = sp["school"]
    hit, crit, bonus = chances(st, inputs, talents, rules, school)
    per = spell_damage(sp, inputs["level"]) + coefficient(sp, rules) * school_power(st, school)
    if key == "flay":
        per *= (1 + talent(inputs, talents, "Improved Mind Flay") / 100) ** k_tick
    crit_part = 1 + crit * bonus if sp["crits"] else 1.0
    return hit * per * multiplier(inputs, talents, school) * crit_part


def _spirit_mult(u: float, inputs: dict, talents: dict) -> float:
    """Spirit's multiplier u seconds after the kill (expected value)."""
    m = 1.0
    st = inputs["talents"].get("Spirit Tap")
    if st and talents.get("Spirit Tap") and u < st["duration_s"]:
        m += (talent(inputs, talents, "Spirit Tap") / 100 * inputs.get("killing_blow_share", 1.0)
              * st["spirit_pct"] / 100)
    di = inputs["talents"].get("Dark Inspiration")
    if di and talents.get("Dark Inspiration") and u < di["duration_s"]:
        m += talent(inputs, talents, "Dark Inspiration") / 100
    return m


def _priest_damage_by_time(st: Stats, inputs: dict, talents: dict, rules: dict, events: list) -> dict:
    """Each event's expected damage, summed per landing time; Mind Flay's
    ticks numbered within their channel (Improved Mind Flay grows them)."""
    at: dict[float, float] = {}
    tick_no, last_start = 0, None
    for (te, key, _share, ms, _me, _m) in events:
        k = 0
        if key == "flay":
            if last_start != ms:
                tick_no, last_start = 0, ms
            k, tick_no = tick_no, tick_no + 1
        at[te] = at.get(te, 0.0) + event_damage(st, inputs, talents, rules, key, k)
    return at


def _priest_fillers(inputs: dict, talents: dict) -> list:
    return [f for f in ("flay", "smite", "wand") if f in inputs["spells"] and (f != "flay" or talents.get("Mind Flay"))]


def _shadow_focus(inputs: dict, talents: dict, school: str) -> float:
    return talent(inputs, talents, "Shadow Focus") if school == "shadow" else 0.0


def _shadowform_crit(inputs: dict, talents: dict, school: str) -> float:
    if school == "shadow" and talents.get("Shadowform"):
        return 1 + inputs["talents"]["Shadowform"]["crit_bonus_pct"] / 100
    return 1.0


def _shadowform_taken(inputs: dict, talents: dict) -> float:
    if talents.get("Shadowform"):
        return 1 + inputs["talents"]["Shadowform"]["physical_taken_pct"] / 100
    return 1.0


HOOKS = {
    "PRIEST/shadow": Hooks(resource="mana", stats=STATS, timeline=timeline, damage_by_time=_priest_damage_by_time,
                           fillers=_priest_fillers, hit_bonus=_shadow_focus, crit_bonus_mult=_shadowform_crit,
                           spirit_mult=_spirit_mult, taken_mult=_shadowform_taken),
}
