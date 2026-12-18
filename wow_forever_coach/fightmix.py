"""What makes two kill speeds comparable: a fight's context, the mix of a set
of fights, and the matched comparison (owner, 2026-11-30: "The zones go
higher in levels so don't forget to have some kind of ratio" and "pulling 3
vs 1 is not the same"). One definition each, read by the prep (each fight's
level_gap_band and matched columns, kill_speed's mix counts), the store
models (fight_builds) and every tool that puts a kill speed beside another.

A fight here is a dict with the prepared fights' columns: grouped, elites,
ranks_unknown, creatures, attackers_peak, level_gap, level_gap_band,
hp_start_pct, power_type, power_start_pct, gap_before_s, finishers,
finisher_points, pet_present, pet_hp_start_pct, pet_damage_share,
pet_taken_share, dur_s, active_s, damage, kills. A key that is missing or None is unknown, never 0.
"""

from __future__ import annotations

import json
from statistics import median

# The game's con colours against the character's level: yellow is within 2
# levels either side, orange and red 3 or more above, green and grey 3 or more
# below. One band per fight, from its level_gap.
CON_AT = 2
BANDS = ("below", "at", "above")

# The matching rule: the fights two periods are compared on. A solo pull
# (no other player: the own pet is no groupmate) of exactly one creature
# that is no elite, within one level of the character, with the character
# (and the pet, when one fought) at 80% health or more at the pull. An
# unknown on any of these is not matched. Sides are compared on fights with
# a pet or on fights without one, never one against the other.
MATCH_CREATURES = 1
MATCH_GAP_MIN, MATCH_GAP_MAX = -1, 1
MATCH_HP_PCT = 80
MATCH_PET_HP_PCT = 80
# Under this many matched fights a side's matched number is NULL with why.
MATCH_MIN_FIGHTS = 5
# Under this many kills before or after, a change's kill speeds compare
# nothing (sem_change_kills.comparable reads it too).
CHANGE_MIN_KILLS = 10

# What a power type's value at the pull MEANS, one row per type, for every
# class alike. `ready`: its share at the pull says whether the character was
# ready for the pull. Where it doesn't, health at the pull and the time since
# the last fight (gap_before_s) carry that question.
POWER = {
    "mana": {"ready": True, "means": "drains over fights and limits the next pull: its share at the pull says how "
                                     "ready the character was; recovery between fights is drinking time"},
    "rage": {"ready": False, "means": "starts near 0, builds from damage dealt and taken, decays out of combat: rage "
                                      "at the pull is a bonus, not a reserve, and a share of max is not readiness"},
    "energy": {"ready": False, "means": "refills itself in seconds: nearly always full at the pull, so its share "
                                        "says little; the limit is its regen rate"},
    "focus": {"ready": False, "means": "refills itself like energy: its share at the pull says little"},
    "combo_points": {"ready": False, "means": "built from 0 in each fight, spent by finishers, lost when the target "
                                              "dies: 0 at the pull by nature; finishers per fight and points per "
                                              "finisher tell how it was used. Beside energy only: the "
                                              "one point a rage cast costs is a proc marker, never a "
                                              "finisher (shipper POWER_TYPES)"},
    "other": {"ready": False, "means": "a resource with no rule here: its share at the pull is not read"},
}
NOT_READY = "health at the pull and the time since the last fight say whether the character was ready"
ELITE_RANKS = ("elite", "rare elite", "boss")
# A long cooldown: an ability the client gives a cooldown of a minute or more
# (data/spell-cooldowns.json, its own or its category's). The class
# abilities' cooldowns break there: 4 at 45 s, none between, 21 at 60 s, then
# 2 to 60 minutes; 30 s and under are the rotation.
LONG_COOLDOWN_S = 60
# A chain: fights with at most this many seconds between one's end and the
# next one's start. The owner's archive (302 gaps, 28-30 Nov 2026): up to 20 s
# the character comes back with 2.6% health at the median (looting, walking
# to the next creature); from 20 s on it comes back with 7.5% and more (it
# sat down, healed or drank). No class differs in the data (one priest).
CHAIN_GAP_S = 20
# A fight played as a healer: its healing on others is at least half of its
# healing on others plus its own damage (grouped fights only).
HEALER_SHARE = 0.5
# An area pull: at least half of the player's own damage came from casts
# that hit 2 or more units at one instant (the reader's aoe_damage).
AOE_PULL_SHARE = 0.5
# Pull bands: creatures fought. The owner's 352 fights: 237 of 1, 77 of 2, 29
# of 3-4, 7 of 5-9, 1 of 10 and more; a mage's area pull is 5 and more.
PULL_BANDS = ((1, "1"), (2, "2"), (4, "3-4"), (9, "5-9"))


def pull_band(creatures) -> str | None:
    if creatures is None or creatures < 1:
        return None
    return next((name for top, name in PULL_BANDS if creatures <= top), "10+")


def chain_end(f: dict, ready: tuple) -> str | None:
    """Why a chain ended after `f`: died, low health, low power (a reserve
    power, POWER ready), each under what the level's chained pulls started
    with, else ready. `ready`: those medians (health, power). None when the
    reader read no state at the end, or the level has no chained pull to
    judge against (prep chain_why)."""
    if f.get("deaths"):
        return "died"
    hp, pw = f.get("hp_end_pct"), f.get("power_end_pct")
    if hp is None or ready[0] is None:
        return None
    if ready[0] is not None and hp < ready[0]:
        return "low health"
    kind = f.get("power_type_end") or f.get("power_type")
    if POWER.get(kind, {}).get("ready") and pw is not None and ready[1] is not None and pw < ready[1]:
        return "low power"
    return "ready"
_COOLDOWNS: dict | None = None


def cooldowns() -> dict:
    """data/spell-cooldowns.json, {spell id: seconds}: the longer of the
    spell's own cooldown and its category's, 0 for one the client gives
    none; a spell not in it (an item's, a toy's) is unknown."""
    global _COOLDOWNS
    if _COOLDOWNS is None:
        from wow_forever_coach.classguide import _data_file

        p = _data_file("spell-cooldowns.json")
        try:
            doc = json.loads(p.read_text(encoding="utf-8")) if p else {}
        except (OSError, ValueError):
            doc = {}
        _COOLDOWNS = {**{int(k): 0.0 for k in doc.get("none") or []},
                      **{int(k): max(v) / 1000 for k, v in (doc.get("spells") or {}).items()}}
    return _COOLDOWNS


def long_cooldowns(casts: list[tuple[int, str]]) -> tuple[int | None, list[str], str | None]:
    """A fight's own casts [(spell id, name)] -> (1 when one has a long
    cooldown, 0 when every one is known and none has, None when one is not
    in the table and none is long; the long ones' names; why None)."""
    cd = cooldowns()
    long = sorted({n for i, n in casts if cd.get(i, 0) >= LONG_COOLDOWN_S})
    if long:
        return 1, long, None
    unknown = sorted({n for i, n in casts if i not in cd})
    if unknown:
        return None, [], f"no cooldown known for {', '.join(unknown[:3])}{' and more' if len(unknown) > 3 else ''}"
    return 0, [], None


def band(gap) -> str | None:
    """below, at or above for a level gap (creature less character), the
    con colours' boundaries (CON_AT) on the gap rounded to whole levels (a
    mean of -2.5 is 3 under, half away from 0); None when it is unknown."""
    if gap is None:
        return None
    whole = int(abs(gap) + 0.5) * (1 if gap >= 0 else -1)
    return "above" if whole > CON_AT else "below" if whole < -CON_AT else "at"


def unmatched_why(f: dict) -> str | None:
    """Why a fight is not one the matched comparison reads; None when it is.
    The first failing condition of the rule, in the rule's order."""
    if f.get("grouped") is None:
        return "grouped or solo unknown"
    if f["grouped"]:
        return "grouped"
    if f.get("creatures") is None:
        return "pull size unknown (older reader)"
    if f["creatures"] != MATCH_CREATURES:
        return f"{f['creatures']} creatures in the pull"
    if f.get("elites"):
        return "an elite in the pull"
    if f.get("ranks_unknown"):
        return "the creature's rank is unknown"
    if f.get("level_gap") is None:
        return "level gap unknown"
    if not MATCH_GAP_MIN <= f["level_gap"] <= MATCH_GAP_MAX:
        return "level gap outside -1..+1"
    if f.get("hp_start_pct") is None:
        return "health at the pull unknown"
    if f["hp_start_pct"] < MATCH_HP_PCT:
        return f"health under {MATCH_HP_PCT}% at the pull"
    if f.get("pet_present") is None:
        return "pet or no pet unknown"
    if f["pet_present"]:
        if f.get("pet_hp_start_pct") is None:
            return "the pet's health at the pull unknown"
        if f["pet_hp_start_pct"] < MATCH_PET_HP_PCT:
            return f"the pet under {MATCH_PET_HP_PCT}% health at the pull"
    return None


def tally(fights: list[dict]) -> dict:
    """The counts a mix is read from, so a share over many rows is a ratio of
    sums (the prep keeps them per kill_speed row; mix() divides). Each count
    has its own known-denominator: a fight whose value is unknown is left
    out of that one share, never read as 0."""
    out = {"n": len(fights), "gap_n": 0, "gap_sum": 0.0, "below_n": 0, "at_n": 0, "above_n": 0, "pull_n": 0,
           "pull_sum": 0, "multi_n": 0, "elite_known_n": 0, "elite_n": 0, "grouped_known_n": 0, "grouped_n": 0,
           "hp_n": 0, "hp_sum": 0.0, "pet_known_n": 0, "pet_n": 0}
    for f in fights:
        if (g := f.get("level_gap")) is not None:
            out["gap_n"] += 1
            out["gap_sum"] += g
            out[f"{band(g)}_n"] += 1
        if (c := f.get("creatures")) is not None:
            out["pull_n"] += 1
            out["pull_sum"] += c
            out["multi_n"] += c >= 2
        if f.get("elites"):
            out["elite_known_n"] += 1
            out["elite_n"] += 1
        elif f.get("elites") is not None and not f.get("ranks_unknown"):
            out["elite_known_n"] += 1
        if (g := f.get("grouped")) is not None:
            out["grouped_known_n"] += 1
            out["grouped_n"] += bool(g)
        if (h := f.get("hp_start_pct")) is not None:
            out["hp_n"] += 1
            out["hp_sum"] += h
        if (p := f.get("pet_present")) is not None:
            out["pet_known_n"] += 1
            out["pet_n"] += bool(p)
    out["gap_sum"] = round(out["gap_sum"], 2)
    out["hp_sum"] = round(out["hp_sum"], 1)
    return out


def _share(a, b, digits=2):
    return round(a / b, digits) if b else None


def _mean(v: list, digits=1):
    v = [x for x in v if x is not None]
    return round(sum(v) / len(v), digits) if v else None


def mix(fights: list[dict]) -> dict:
    """The mix of a set of fights, what a kill speed is read beside: n, the
    mean level gap and the share in each con band, creatures per pull and
    the share of pulls of 2 or more, the share with an elite, grouped, the
    mean health share at the pull, the power at the pull per power type
    (POWER says which type's share means readiness; the others say what
    they cannot tell), the median seconds since the fight before, and the
    pet's part; finishers per fight and combo points per finisher where the
    fights have combo points (NULL otherwise). Each share over the fights
    where that value is known."""
    t = tally(fights)
    power = {}
    for f in fights:
        if (p := f.get("power_type")) is not None:
            power.setdefault(p, []).append(f.get("power_start_pct"))
    gaps = [f["gap_before_s"] for f in fights if f.get("gap_before_s") is not None]
    out = {"n": t["n"], "level_gap": _share(t["gap_sum"], t["gap_n"], 1),
           **{b: _share(t[f"{b}_n"], t["gap_n"]) for b in BANDS},
           "pull_creatures": _share(t["pull_sum"], t["pull_n"]), "multi_pull": _share(t["multi_n"], t["pull_n"]),
           "elite": _share(t["elite_n"], t["elite_known_n"]), "grouped": _share(t["grouped_n"], t["grouped_known_n"]),
           "hp_start_pct": _share(t["hp_sum"], t["hp_n"], 1),
           "power": [_power(p, v) for p, v in sorted(power.items(), key=lambda kv: -len(kv[1]))],
           "gap_before_s": round(median(gaps), 1) if gaps else None,
           "pet": _share(t["pet_n"], t["pet_known_n"])}
    fin = [f for f in fights if f.get("finishers") is not None]
    if fin:
        n = sum(f["finishers"] for f in fin)
        out["finishers_per_fight"] = round(n / len(fin), 2)
        out["points_per_finisher"] = round(sum(f.get("finisher_points") or 0 for f in fin) / n, 2) if n else None
    else:
        out["finishers_per_fight"] = out["points_per_finisher"] = None
    lc = [f["long_cooldown"] for f in fights if f.get("long_cooldown") is not None]
    out["long_cooldown"] = _share(sum(lc), len(lc))
    # Levelling pace: chains, area pulls, the pull bands, healing.
    ch = [f for f in fights if f.get("chain_len") is not None]
    lens = {f["chain_id"]: f["chain_len"] for f in ch}
    out["in_chain"] = _share(sum(f["chain_len"] >= 2 for f in ch), len(ch))
    out["chain_fights"] = _mean(list(lens.values()), 2)
    judged = [f for f in fights if f.get("ready_stop") is not None]  # chain ends with a known answer
    stops = [f for f in judged if f["ready_stop"]]
    out["ready_stops"] = len(stops) if judged else None
    out["ready_stop_s"] = round(sum(f.get("ready_stop_s") or 0 for f in stops)) if judged else None
    aoe = [f["aoe_pull"] for f in fights if f.get("aoe_pull") is not None]
    out["aoe_pull"] = _share(sum(aoe), len(aoe))
    bands = [b for f in fights if (b := pull_band(f.get("creatures")))]
    out["pull_bands"] = {name: _share(bands.count(name), len(bands)) for _, name in (*PULL_BANDS, (0, "10+"))
                         if name in bands} or None
    healed = [f for f in fights if f.get("heal_casts") is not None]
    out["self_heal_cast"] = _share(sum(bool(f["heal_casts"]) for f in healed), len(healed))
    out["healed_by_others"] = _share(sum(bool(f.get("heal_from_others")) for f in healed), len(healed))
    roles = [f["role"] for f in fights if f.get("role")]
    out["healer"] = _share(roles.count("healer"), len(roles))
    # The creatures' health per kill: at the same damage per second, a kill takes longer on a bigger creature.
    hp = [(f["creature_hp"], f.get("kills") or 0) for f in fights if f.get("creature_hp") is not None]
    out["creature_hp"] = (round(sum(h * k for h, k in hp) / sum(k for _, k in hp))
                          if sum(k for _, k in hp) else None)
    if t["pet_n"]:
        out["pet_damage_share"] = _mean([f.get("pet_damage_share") for f in fights if f.get("pet_present")], 2)
        out["pet_taken_share"] = _mean([f.get("pet_taken_share") for f in fights if f.get("pet_present")], 2)
    return out


def _power(kind: str, pcts: list) -> dict:
    """One power type's line in a mix: its mean share at the pull where
    POWER says that share is readiness, else what it cannot tell."""
    rule = POWER.get(kind, POWER["other"])
    if rule["ready"]:
        return {"type": kind, "fights": len(pcts), "start_pct": _mean(pcts)}
    return {"type": kind, "fights": len(pcts), "start_pct": None, "means": rule["means"], "ready": NOT_READY}


def _speed(fights: list[dict], seconds: str) -> tuple[float | None, float | None]:
    kills = sum(f.get("kills") or 0 for f in fights)
    secs = sum(f.get(seconds) or 0 for f in fights)
    hit = [f for f in fights if f.get("damage") is not None]
    active = sum(f.get("active_s") or 0 for f in hit)
    return (round(secs / kills, 1) if kills else None,
            round(sum(f["damage"] for f in hit) / active, 1) if active else None)


# The like-for-like index (the owner, 2026-11-30: "We get a like for like
# index and also use all the fights of course"): direct standardisation.
# Every fight sits in one cell of its context; a cell's seconds per kill
# (and dps) on each side are weighted by a reference mix, the pooled fights
# of the cells both sides have kills in, so two periods are compared on the
# same mix of fights. The cells: con band x pull size (1, 2, 3+) x elite
# (none, some) x grouped (solo, grouped) x pet (present, not). Health at the
# pull is left out: on the owner's 307 fights its median is 100%, so a band
# would split cells without telling them apart. A fight with a cell key
# unknown sits in no cell and lowers its side's coverage.
LFL_FLOOR = 0.5  # under this share of a side's fights in shared cells, no index
FLAT = 0.03  # an index within this of 1.00 reads "flat"


def index_word(x, kind: str) -> str | None:
    """The plain word an index is said with: flat within FLAT of 1.00, else
    for seconds a kill (kind "s") slower or faster, for damage a second
    ("dps") more or less; None without an index."""
    if x is None:
        return None
    if abs(x - 1) <= FLAT:
        return "flat"
    return ("more" if x > 1 else "less") if kind == "dps" else ("slower" if x > 1 else "faster")
PULL_CELLS = (1, 2, 3)  # 3 stands for 3 or more


def cell(f: dict) -> tuple | None:
    """A fight's cell for the like-for-like index, None when a key of it is unknown."""
    b, c, g, p = band(f.get("level_gap")), f.get("creatures"), f.get("grouped"), f.get("pet_present")
    p = p and f.get("pet_kind") != "guardian"  # a totem or a guardian alone is no pet: the no-pet cells
    if b is None or c is None or g is None or p is None or f.get("elites") is None or f.get("ranks_unknown"):
        return None
    return b, min(int(c), PULL_CELLS[-1]), bool(f["elites"]), bool(g), bool(p)


def _cells(fights: list[dict], seconds: str) -> dict:
    out: dict = {}
    for f in fights:
        if (k := cell(f)) is None:
            continue
        c = out.setdefault(k, {"n": 0, "kills": 0, "s": 0.0, "damage": 0, "active": 0.0})
        c["n"] += 1
        c["kills"] += f.get("kills") or 0
        c["s"] += f.get(seconds) or 0
        if f.get("damage") is not None:
            c["damage"] += f["damage"]
            c["active"] += f.get("active_s") or 0
    return out


def like_for_like(before: list[dict], after: list[dict], seconds: str = "dur_s") -> dict:
    """`after` against `before` on the same mix of fights (LFL_FLOOR, cell):
    each side's seconds per kill and dps standardised to the pooled fights
    of the cells both sides have kills in, the index after over before
    (1.00 the same; under 1 after kills faster on like fights), what each
    side used of its fights, the cells shared; NULL with why when a side
    has under LFL_FLOOR of its fights in shared cells, or under
    MATCH_MIN_FIGHTS fights or CHANGE_MIN_KILLS kills there. And the strict rule's
    numbers (unmatched_why), the narrowest cell, as a detail."""
    healers = [sum(f.get("role") == "healer" for f in side) for side in (before, after)]
    before, after = ([f for f in side if f.get("role") != "healer"] for side in (before, after))
    a, b = _cells(before, seconds), _cells(after, seconds)
    shared = [k for k in a if k in b and a[k]["kills"] and b[k]["kills"]]
    used = [sum(side[k]["n"] for k in shared) for side in (a, b)]
    out = {"index": None, "word": None, "s_per_kill": [None, None], "dps_index": None, "dps_word": None,
           "dps": [None, None],
           "fights_used": used, "fights": [len(before), len(after)],
           "coverage": [round(u / n, 2) if n else None for u, n in zip(used, (len(before), len(after)), strict=True)],
           "cells": len(shared), "why": None, "strict": _strict(before, after, seconds),
           "left_out": (f"{healers[0]} and {healers[1]} fights played as a healer (HEALER_SHARE): no kill speed "
                        "there; they stay in the mix and the all-fights numbers") if any(healers) else None}
    low = [c for c in out["coverage"] if c is None or c < LFL_FLOOR]
    if not shared or low:
        # In a player's words (review of sam-dumont/wow-mcp#467: "cells" is ours): a like fight is the same level gap,
        # pull size, elites, group and pet.
        out["why"] = (f"too few like fights: under {round(LFL_FLOOR * 100)}% of the fights before or after have "
                      f"one like it on the other side (same level gap, pull size, elites, group and pet; "
                      f"{used[0]} of {len(before)} before, {used[1]} of {len(after)} after)")
        return out
    kills = [sum(side[k]["kills"] for k in shared) for side in (a, b)]
    if min(used) < MATCH_MIN_FIGHTS or min(kills) < CHANGE_MIN_KILLS:
        out["why"] = (f"too few like fights: under {MATCH_MIN_FIGHTS} fights or {CHANGE_MIN_KILLS} kills on a "
                      f"side among the fights like the other side's ({used[0]} and {used[1]} fights, "
                      f"{kills[0]} and {kills[1]} kills)")
        return out
    weight = {k: a[k]["n"] + b[k]["n"] for k in shared}
    total = sum(weight.values())
    spk = [sum(weight[k] * side[k]["s"] / side[k]["kills"] for k in shared) / total for side in (a, b)]
    out["s_per_kill"] = [round(x, 1) for x in spk]
    out["index"] = round(spk[1] / spk[0], 2) if spk[0] else None
    hit = [k for k in shared if a[k]["active"] and b[k]["active"]]
    if hit:
        w = sum(weight[k] for k in hit)
        dps = [sum(weight[k] * side[k]["damage"] / side[k]["active"] for k in hit) / w for side in (a, b)]
        out["dps"] = [round(x, 1) for x in dps]
        out["dps_index"] = round(dps[1] / dps[0], 2) if dps[0] else None
    out["word"], out["dps_word"] = index_word(out["index"], "s"), index_word(out["dps_index"], "dps")
    return out


def _strict(before: list[dict], after: list[dict], seconds: str) -> dict:
    """The strict rule (unmatched_why) on both sides, one pet stratum: the
    narrowest cell, a detail beside the index, never the fights that count."""
    ok = [[f for f in side if unmatched_why(f) is None] for side in (before, after)]
    pets = [bool(f.get("pet_present")) for side in ok for f in side]
    pet = pets.count(True) > pets.count(False)
    ok = [[f for f in side if bool(f.get("pet_present")) == pet] for side in ok]
    speeds = [_speed(side, seconds)[0] if len(side) >= MATCH_MIN_FIGHTS else None for side in ok]
    return {"n": [len(x) for x in ok], "pet": pet, "s_per_kill": speeds}


def compare(sides: list[list[dict]], seconds: str = "dur_s") -> list[dict]:
    """Each side (periods oldest first, e.g. one per build) with its mix and,
    from the second on, its like_for_like against the side before it
    (like_for_like). Every fight stays in the side's mix and its all-fights
    speed; the index is what compares two sides."""
    out = []
    for i, fights in enumerate(sides):
        lfl = like_for_like(sides[i - 1], fights, seconds) if i else None
        out.append({"mix": mix(fights), "like_for_like": lfl})
    return out


# The rules in words, for a tool's `how` and a page's note.
LFL_RULE = ("like_for_like: a period against the one before on the same mix of fights (cells: con band x pull "
            "size x elite x grouped x pet; each side's speed per cell weighted by both sides' fights there); index "
            f"after/before, under 1 faster; NULL under {round(LFL_FLOOR * 100)}% of a side's fights in shared cells, "
            f"or under {MATCH_MIN_FIGHTS} fights or {CHANGE_MIN_KILLS} kills a side there. Read the index with "
            "fights_used and dps_index beside it: a slower index with a steady dps_index is time without kills, "
            "not less output")
MATCH_RULE = (f"solo, one creature, no elite, level gap {MATCH_GAP_MIN}..+{MATCH_GAP_MAX}, health (and "
              f"the pet's) {MATCH_HP_PCT}%+ at the pull, the same pet or no pet each side; NULL under "
              f"{MATCH_MIN_FIGHTS} fights")
