"""Writes data/level-weights.json: levelling stat weights per spec and level
bracket (wow_forever_coach/leveleasy.py; method, rules and judgments in
docs/level-weights.md).

Its inputs, stored in the file so `--check` recomputes every bracket
offline and fails when one doesn't follow:

- WoWSims Forever's level-60 stat weights (data/level-weights-sim60.json,
  tools/level_weights/sim60.py) for each spec's levelling build.
- Forever's client tables (wago.tools CSV exports at CLIENT_BUILD): each
  mana user's spender by rank (SpellEffect base points, points per level,
  coefficient; SpellLevels; SpellMisc / SpellCastTimes; SpellPower mana or
  per cent of base mana), Spirit Tap's aura (15271), Life Tap's conversion,
  and the hit a talent gives by rank (SpellEffect, TraitDefinition,
  TraitDefinitionEffectPoints, CurvePoint, SpellClassOptions).
- The class's consensus levelling talent path (the knowledge base's
  research/classes.json `paths`): the levels its hit talents are taken at.
- The client's crit per agility and per intellect by level and base mana by
  class, as wowsims/sod ships them (MIT, SOD_COMMIT): their shape by level;
  the 60 anchor is WoWSims Forever's own (FOREVER_60).
- The judgments (data/level-weights-judgments.json).

    uv run python tools/level_weights/export.py --wago DIR --sod DIR
    uv run python tools/level_weights/export.py --check     # offline, a second

`--wago DIR` holds SpellEffect, SpellLevels, SpellMisc, SpellCastTimes,
SpellDuration, SpellPower, SpellCooldowns, SpellRange,
ExpectedStat, ItemSparse, ItemEffect, ItemXItemEffect,
TraitDefinition, TraitDefinitionEffectPoints, CurvePoint and SpellClassOptions
as `<Table>.csv`; `--sod DIR` chancetomeleecrit.txt,
chancetospellcrit.txt and octbasempbyclass.txt at SOD_COMMIT.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wow_forever_coach import leveleasy as le  # noqa: E402

OUT = ROOT / "data" / "level-weights.json"
CLASSREF = ROOT / "data" / "class-reference.json"
SCHEMA = 1
CLIENT_BUILD = "1.60.1.71427"
# Each client build's date: the day wago.tools published its tables (wago.tools/api/builds/wowf, UTC). A rule in
# force dated after a build's day multiplies that build's values; one dated on or before it is in its tables.
CLIENT_BUILDS = {"1.60.1.71139": "2026-11-25", "1.60.1.71427": "2026-12-14"}
SOD_COMMIT = "0e3f6eff5fa3ad356664a1c2abbd02903d4cc97e"
FOREVER_SIM = "https://github.com/wowsims/forever (sim/core/base_stats_auto_gen.go, sim/core/mana.go)"
LEVELS = range(1, 61)
CLASSES = ("WARRIOR", "PALADIN", "HUNTER", "ROGUE", "PRIEST", "SHAMAN", "MAGE", "WARLOCK", "DRUID")
SOD_COLUMN = {c: c.title() for c in CLASSES}

RULES = {
    "gcd_s": 1.5,
    "miss_same_level_pct": 4.0,
    "miss_floor_pct": 1.0,
    "melee_miss_same_level_pct": 5.0,
    "melee_miss_floor_pct": 0.0,
    "low_level_penalty": {"below": 20, "per_level": 0.0375},
    "kill_s": le.KILL_S,
    "outside_5sr": le.OUTSIDE_5SR,
    "spirit_mana_s": le.SPIRIT_MANA_S,
    "regen_tick_s": 2.0,
    "run_speed_yd_s": 7.0,
    "death": {"add_rate": 0.043, "cost_s": 300.0},
    "kill_time": {"at_1": 11.0, "at_60": 30.0,
                  "class_factor": {"WARRIOR": 1.15, "PALADIN": 1.1, "HUNTER": 0.8, "ROGUE": 1.0, "PRIEST": 1.05,
                                   "SHAMAN": 1.0, "MAGE": 0.9, "WARLOCK": 0.85, "DRUID": 1.0}},
}
SOURCES = {
    "gcd_s": "client: SpellCooldowns.StartRecoveryTime 1500 on the spenders",
    "miss_same_level_pct": "Classic rule: 4% spell miss (5% melee) against a same-level target, 1% floor "
                           "(warcraft.wiki.gg 'Hit'; cMaNGOS Unit::MagicSpellHitResult)",
    "melee_miss_same_level_pct": "Classic rule: 5% melee and ranged miss against a same-level target (a "
                                 "two-hander's swings and every special attack), no floor (warcraft.wiki.gg 'Hit')",
    "low_level_penalty": "Classic rule: a rank below level 20 loses 3.75% of its coefficient a level under 20 "
                         "(cMaNGOS Unit::CalculateLevelPenalty; wowpedia 'Spell power coefficient')",
    "kill_s": "a kill's whole time in the route model: Polestar's KILL_SECONDS "
              "(data/route-reference.json rules.kill_s), "
              "an uncalibrated prior: Spirit Tap's 15 s over a kill",
    "outside_5sr": "the one assumption: share of a kill's time outside the five-second rule; no public source",
    "spirit_mana_s": "Forever: 6.25 + Spirit/8 mana a second for every class (WoWSims Forever sim/core/mana.go)",
    "regen_tick_s": "Classic rule: health and mana (food and drink included: their auras 84 and 85 add to it) "
                    "regenerate on a 2 s tick (cMaNGOS Player::RegenerateAll, REGEN_TIME_FULL 2000)",
    "run_speed_yd_s": "Classic rule: base run speed 7 yards a second (warcraft.wiki.gg 'Movement speed'), the "
                      "creature's run in from the opener's range",
    "death": "Polestar's priors (tools/lib/sim/params.js at the pinned tag): extraKill 0.043 incidental kills "
             "per objective kill (mobs in the way, fitted to level checkpoints), deathRisk 300 s lost to a deadly "
             "crossing (deaths, corpse runs, detours); a caster dies only when both bars run out: recorded solo "
             "same-level add fights of a mana class (combat log, 30 Nov to 15 Dec 2026), 0 deaths in 6 out of "
             "mana only, 0 in 7 under 10% health only, 9 in 9 with both out",
    "kill_time": "a fight's length: Polestar's kill-time priors killSec1 11 s, killSec60 30 s, linear, times its "
                 "CLASS_FACTOR (fitzforge/polestar rust/crates/forge-sim/src/params.rs at the pinned tag)",
}
# Forever's crit per agility and per intellect at 60, in per cent a point (WoWSims Forever
# base_stats_auto_gen.go CritPerAgiMaxLevel / CritPerIntMaxLevel, from the game files).
FOREVER_60 = {
    "per_agi_60": {"WARRIOR": 0.05, "PALADIN": 0.0506, "HUNTER": 0.0189, "ROGUE": 0.0345, "PRIEST": 0.05,
                   "SHAMAN": 0.0508, "MAGE": 0.0514, "WARLOCK": 0.05, "DRUID": 0.05},
    "per_int_60": {"WARRIOR": 0.0, "PALADIN": 0.0167, "HUNTER": 0.0165, "ROGUE": 0.0, "PRIEST": 0.0168,
                   "SHAMAN": 0.0169, "MAGE": 0.0168, "WARLOCK": 0.0165, "DRUID": 0.0167},
}
# The mana a spec spends. Casters: the nuke they spam (no cooldown), the first family until the
# second is trained. Physical: the spender (a cooldown, so the simulator's mana weights hold).
# Ranks no trainer teaches (a starting spell) by id.
SPENDERS = {
    "PRIEST": (["Smite", "Mind Blast"], [585]),
    "MAGE/frost": (["Fireball", "Frostbolt"], [133]), "MAGE/arcane": (["Fireball", "Frostbolt"], [133]),
    "MAGE/fire": (["Fireball"], [133]),
    "WARLOCK": (["Shadow Bolt"], [686]),
    "DRUID": (["Wrath"], [5176]),
    "SHAMAN/elemental": (["Lightning Bolt"], [403]), "SHAMAN/enhancement": (["Earth Shock"], []),
    "PALADIN": (["Holy Strike"], []),
    "HUNTER": (["Arcane Shot"], []),
}
# A physical spec's mana: its spender each cooldown (`each`; a paladin's Judgement, which spends the seal it
# then puts back: `with`), and what it casts once a kill (`kill`: a hunter's Serpent Sting).
MANA_LOOP = {"PALADIN": {"each": "Judgement", "with": ["Seal of Righteousness"]},
             "HUNTER": {"kill": ["Serpent Sting"]}}
KIND = {"PRIEST": "caster", "MAGE": "caster", "WARLOCK": "caster", "DRUID/balance": "caster",
        "SHAMAN/elemental": "caster", "SHAMAN/enhancement": "physical", "PALADIN": "physical", "HUNTER": "physical"}
SIM_BUILD = {"HUNTER/survival": "HUNTER/survival_ranged"}  # Survival levels at range (the simulator's sv.siml)
SPIRIT_TAP = {"spec": "PRIEST/shadow", "talent_spell": 15270, "aura_spell": 15271}
WAND = {"PRIEST", "MAGE", "WARLOCK"}
# A physical spec's damage at L against 60, for what 1% crit or hit is worth: the median DPS of the
# uncommon weapons of its kind a character can use from L-5 to L (data/game-items.json; available level
# as wow_forever_coach.gear.weights.available_level). Two-handers, one-handers (dual wield), or ranged (hunters).
WEAPON_KIND = {"WARRIOR/fury": {13, 21, 22}, "ROGUE": {13, 21, 22}, "HUNTER": {15, 26}}
TWO_HAND = {17}
WEAPON_WINDOW = 5
# Direct heals available from the starter spell through the trainer's final rank.
HEALS = {"PRIEST": (["Lesser Heal", "Heal", "Greater Heal"], [2050]),
         "PALADIN": (["Holy Light"], [635]), "SHAMAN": (["Healing Wave"], [331]),
         "DRUID": (["Healing Touch"], [5185])}
HEALERS = {"PRIEST/discipline", "PRIEST/holy", "PALADIN/holy", "SHAMAN/restoration", "DRUID/restoration"}

# Talents that add hit, read from the client: SpellEffect aura 54 (melee and ranged hit), 55 (spell hit), or a
# spell modifier on hit chance (aura 107/108, misc 16) for the spells its class mask names, counted when it names
# the spec's spender (Shadow Focus: Mind Blast, not Smite). Its value by rank is the talent's curve
# (TraitDefinitionEffectPoints -> CurvePoint), taken at the levels of the class's consensus levelling path.
HIT_AURAS = {"54": "melee", "55": "spell"}
SPELL_MOD_AURAS = {"107", "108"}
SPELLMOD_HIT = "16"
CASTER = "1"  # ImplicitTarget 1: the caster
HIT_PATHS = "research/classes.json"
# Who the creature hits: melee specs the whole fight; ranged specs after its run in from the spender's range;
# a pet that tanks from the level its summon is learned (client SpellLevels): Tame Beast, Summon Voidwalker.
RANGED = {"PRIEST", "MAGE", "WARLOCK", "DRUID/balance", "SHAMAN/elemental", "HUNTER"}
PET_TANK = {"HUNTER": 1515, "WARLOCK": 697}
EXPANSION = "-2"  # ExpectedStat's rows for this client (the only expansion it carries)

FALLBACK = "stats outside this model add zero"


def _by(spec: str, table: dict, default=None):
    return table.get(spec, table.get(spec.split("/")[0], default))


def _csv(d: Path, table: str) -> list[dict]:
    with open(d / f"{table}.csv", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _n(v) -> float:
    return float(v or 0)


def client_inputs(wago: Path) -> dict:
    eff: dict[str, list] = {}
    for r in _csv(wago, "SpellEffect"):
        eff.setdefault(r["SpellID"], []).append(r)
    levels = {r["SpellID"]: r for r in _csv(wago, "SpellLevels") if r["DifficultyID"] == "0"}
    misc = {r["SpellID"]: r for r in _csv(wago, "SpellMisc") if r["DifficultyID"] == "0"}
    cast = {r["ID"]: _n(r["Base"]) for r in _csv(wago, "SpellCastTimes")}
    dur = {r["ID"]: _n(r["Duration"]) for r in _csv(wago, "SpellDuration")}
    power = {r["SpellID"]: r for r in _csv(wago, "SpellPower") if r["OrderIndex"] == "0"}
    cds = {r["SpellID"]: max(_n(r["RecoveryTime"]), _n(r["CategoryRecoveryTime"])) / 1000
           for r in _csv(wago, "SpellCooldowns") if r["DifficultyID"] == "0"}
    ranges = {r["ID"]: _n(r["RangeMax_0"]) for r in _csv(wago, "SpellRange")}
    ref = json.loads(CLASSREF.read_text(encoding="utf-8"))["classes"]

    def spell_effect(sid: str, kinds: tuple) -> dict:
        es = [e for e in eff[sid] if e["Effect"] in kinds]  # school damage; weapon damage + bonus
        return sorted(es, key=lambda e: e["EffectIndex"])[0]

    spenders = {}
    heals = {}
    for key, (names, start) in (SPENDERS | {c + "/heal": v for c, v in HEALS.items()}).items():
        cls = key.split("/")[0]
        ranks = sorted((int(lvl), s["id"], names.index(s["name"])) for lvl, rows in ref[cls]["spells"].items()
                       for s in rows if s["name"] in names)
        ranks += [(int(levels[str(sid)]["BaseLevel"]), sid, 0) for sid in start]
        first_next = min((a for a, _, f in ranks if f > 0), default=99)
        out = []
        for avail, sid, fam in sorted(ranks):
            if fam == 0 and avail >= first_next and len(names) > 1:
                continue  # the later family replaces the first once trained
            e = spell_effect(str(sid), ("10",) if key.endswith("/heal") else ("2", "121"))
            lv, m, p = levels[str(sid)], misc[str(sid)], power.get(str(sid), {})
            out.append({"spell": sid, "name": names[fam], "avail": avail, "base": _n(e["EffectBasePointsF"]),
                        "ppl": round(_n(e["EffectRealPointsPerLevel"]), 4), "base_level": int(lv["BaseLevel"]),
                        "max_level": int(lv["MaxLevel"]), "spell_level": int(lv["SpellLevel"]),
                        "coef": round(_n(e["EffectBonusCoefficient"]), 4),
                        "cast_s": max(0.0, cast.get(m["CastingTimeIndex"], 0)) / 1000,
                        "mana": _n(p.get("ManaCost")), "mana_pct": _n(p.get("PowerCostPct")),
                        "cd_s": cds.get(str(sid), 0.0), "range_yd": ranges.get(m["RangeIndex"], 0.0)})
        if key.endswith("/heal"):
            heals[cls] = out
        else:
            spenders[key] = out
    tap = {e["EffectIndex"]: e for e in eff[str(SPIRIT_TAP["aura_spell"])]}
    if tap["0"]["EffectAura"] != "137" or tap["1"]["EffectAura"] != "134":
        raise SystemExit("Spirit Tap's aura is not +spirit% and regen-while-casting%: read it again")
    st_talent = ref["PRIEST"]["talents"]["Spirit Tap"]
    spirit_tap = {"chance_pct": 100.0, "ranks": st_talent["max"], "spirit_pct": _n(tap["0"]["EffectBasePointsF"]),
                  "casting_pct": _n(tap["1"]["EffectBasePointsF"]),
                  "duration_s": dur[misc[str(SPIRIT_TAP["aura_spell"])]["DurationIndex"]] / 1000}
    def mana_ranks(name: str) -> list:
        rows = sorted((int(lvl), s["id"]) for lvl, rr in ref[cls]["spells"].items() for s in rr if s["name"] == name)
        return [{"spell": sid, "name": name, "avail": avail, "mana": _n(power.get(str(sid), {}).get("ManaCost")),
                 "mana_pct": _n(power.get(str(sid), {}).get("PowerCostPct")), "cd_s": cds.get(str(sid), 0.0)}
                for avail, sid in rows]

    loops = {}
    for cls, loop in MANA_LOOP.items():
        loops[cls] = {"each": mana_ranks(loop["each"]) if "each" in loop else None,
                      "with": [mana_ranks(n) for n in loop.get("with", [])],
                      "kill": [mana_ranks(n) for n in loop.get("kill", [])]}
    return {"spenders": spenders, "heals": heals, "mana_loops": loops, "spirit_tap": spirit_tap,
            "drinks": drinks(wago, eff, misc, dur),
            "foods": drinks(wago, eff, misc, dur, aura="84"), "hit_talents": hit_talents(wago, eff, ref),
            "creature": creature(wago),
            "pet_from": {c: int(levels[str(s)]["SpellLevel"]) for c, s in PET_TANK.items()}}


def creature(wago: Path) -> dict:
    """The client's expected same-level creature: its health and melee DPS by level (ExpectedStat)."""
    return {r["Lvl"]: {"health": _n(r["CreatureHealth"]), "dps": round(_n(r["CreatureAutoAttackDps"]), 3),
                       "armor_constant": _n(r["ArmorConstant"]), "player_health": _n(r["PlayerHealth"])}
            for r in _csv(wago, "ExpectedStat") if r["ExpansionID"] == EXPANSION and int(r["Lvl"]) in LEVELS}


def hit_talents(wago: Path, eff: dict, ref: dict) -> dict:
    """Every class talent that adds hit: {class: {talent: {"spell", "parts": [{"kind", "by_rank", "mask"}]}}},
    `by_rank` the value at ranks 1..max from the talent's curve, `mask` the class mask a spell modifier names."""
    trait = {r["SpellID"]: r["ID"] for r in _csv(wago, "TraitDefinition")}
    points = {(r["TraitDefinitionID"], r["EffectIndex"]): r["CurveID"]
              for r in _csv(wago, "TraitDefinitionEffectPoints")}
    curves: dict[str, list] = {}
    for r in _csv(wago, "CurvePoint"):
        curves.setdefault(r["CurveID"], []).append((int(r["OrderIndex"]), _n(r["Pos_0"]), _n(r["Pos_1"])))
    out: dict = {}
    for cls, c in ref.items():
        for name, t in c.get("talents", {}).items():
            sid = str(t["spell"])
            parts = []
            for e in sorted(eff.get(sid, []), key=lambda e: int(e["EffectIndex"])):
                aura = e["EffectAura"]
                if e["Effect"] != "6" or e["ImplicitTarget_0"] != CASTER or _n(e["EffectBasePointsF"]) <= 0 or not (
                        aura in HIT_AURAS or (aura in SPELL_MOD_AURAS and e["EffectMiscValue_0"] == SPELLMOD_HIT)):
                    continue  # the caster's own hit (Insect Swarm's is a debuff on the target)
                curve = points.get((trait.get(sid, ""), e["EffectIndex"]))
                if not curve:
                    raise SystemExit(f"{cls} {name}: a hit effect without a rank curve: read the tables again")
                by_rank = [v for _, _, v in sorted(curves[curve])]
                if len(by_rank) != t["max"]:
                    raise SystemExit(f"{cls} {name}: {len(by_rank)} curve points for {t['max']} ranks")
                mask = ([int(e[f"EffectSpellClassMask_{i}"] or 0) for i in range(4)]
                        if aura in SPELL_MOD_AURAS else None)
                parts.append({"kind": HIT_AURAS.get(aura, "spell"), "by_rank": by_rank, "mask": mask})
            if parts:
                out.setdefault(cls, {})[name] = {"spell": t["spell"], "parts": parts}
    masks = {r["SpellID"]: [int(r[f"SpellClassMask_{i}"] or 0) for i in range(4)]
             for r in _csv(wago, "SpellClassOptions")}
    return {"talents": out, "spell_masks": masks}


def _path_for(spec: str) -> dict | None:
    """The class's consensus levelling path when it is this spec's (the KB has one path a class)."""
    from wow_forever_coach.kb import api

    cls, tail = spec.split("/")
    path = ((api.document(HIT_PATHS) or {}).get("paths") or {}).get(cls)
    if not path or not path.get("spec", "").lower().replace(" ", "").startswith(tail.split("_")[0]):
        return None
    return path


def talent_hit(inp: dict, client: dict) -> dict | None:
    """The hit of the spec's kind (spell for a caster, else melee) its levelling build's talents give at each
    level: the ranks the consensus path has taken by L through each talent's curve; a spell modifier counts
    when its mask names the spender at L. None without a path or a hit talent on it."""
    path = _path_for(inp["build"])
    known = client["hit_talents"]["talents"].get(inp["class"], {})
    if not path or not any(p["talent"] in known for p in path["picks"]):
        return None
    kind = "spell" if inp["kind"] == "caster" else "melee"
    masks = client["hit_talents"]["spell_masks"]
    by_level, used = {}, {}
    for L in LEVELS:
        pct = 0.0
        for name, t in known.items():
            ranks = sum(1 for p in path["picks"] if p["talent"] == name and p["level"] <= L)
            if not ranks:
                continue
            for part in t["parts"]:
                if part["kind"] != kind:
                    continue
                if part["mask"] is not None:
                    r = le._rank(inp["spender"] or [], L)
                    sm = masks.get(str(r["spell"])) if r else None
                    if not sm or not any(a & b for a, b in zip(part["mask"], sm, strict=True)):
                        continue
                pct += part["by_rank"][min(ranks, len(part["by_rank"])) - 1]
                used[name] = part["by_rank"]
        by_level[str(L)] = round(pct, 4)
    if not used:
        return None
    return {"kind": kind, "by_level": by_level,
            "talents": {n: {"by_rank": v, "taken_at": [p["level"] for p in path["picks"] if p["talent"] == n]}
                        for n, v in used.items()},
            "path": f"{HIT_PATHS} paths/{inp['class']} ({path.get('method')}, {path.get('spec')})"}


def drinks(wago: Path, eff: dict, misc: dict, dur: dict, aura: str = "85") -> list:
    """The water a character can buy: common items with a vendor price whose use is a mana regeneration aura
    (SpellEffect 6, aura 85 on mana: points per 5 s), by required level; with aura 84 (health regeneration)
    the food. `mana_s`/`mana` are then health."""
    items = {r["ID"]: r for r in _csv(wago, "ItemSparse")
             if _n(r["BuyPrice"]) > 0 and r.get("OverallQualityID") == "1"}
    spell = {r["ID"]: r["SpellID"] for r in _csv(wago, "ItemEffect")}
    out = []
    for r in _csv(wago, "ItemXItemEffect"):
        it, sid = items.get(r["ItemID"]), spell.get(r["ItemEffectID"])
        es = [e for e in eff.get(sid or "", []) if e["Effect"] == "6" and e["EffectAura"] == aura
              and e["EffectMiscValue_0"] == "0"]
        if it and es and sid in misc and not it["Display_lang"].startswith("Deprecated") and int(r["ItemID"]) < 200000:
            per5, secs = _n(es[0]["EffectBasePointsF"]), dur.get(misc[sid]["DurationIndex"], 0) / 1000
            out.append({"item": int(r["ItemID"]), "name": it["Display_lang"], "level": int(it["RequiredLevel"]),
                        "mana_s": round(per5 / 5, 2), "mana": round(per5 * secs / 5), "secs": secs})
    # a drink, not an elixir: drunk seated, 30 s at most; a required level
    return sorted((d for d in out if 0 < d["secs"] <= 30 and d["level"] > 0), key=lambda d: (d["level"], d["item"]))


def drink_rate(drinks: list) -> dict:
    """Mana a second from drinking at L: the usual drink of each required level (the rate most of that
    level's drinks share, the lower on a tie), the best level the character has reached."""
    from collections import Counter

    tier = {}
    for lv in {d["level"] for d in drinks}:
        c = Counter(d["mana_s"] for d in drinks if d["level"] == lv).most_common()
        tier[lv] = min(r for r, n in c if n == c[0][1])
    return {str(L): max(r for lv, r in tier.items() if lv <= L) for L in LEVELS}


# What a rule's `in_client.probe` reads from the client inputs: the values its table and field give, by row.
PROBES = {
    "drinks": lambda client: {str(d["item"]): d["mana_s"] for d in client["drinks"]},
    "creature_dps": lambda client: {lv: c["dps"] for lv, c in client["creature"].items()},
}
PROBE_TOLERANCE = 0.02  # the tables round: Refreshing Spring Water 8.4 -> 10.6 mana a second is 1.262 for 1.25


def rules_in_build(ruleset: dict, build: str, client: dict) -> dict:
    """The rules in force the build's tables already hold, {name: {"since", "key", "factor", "measured"}}: a rule
    that names its table (`in_client`) and is dated on or before the build's day. The tables must agree: the
    probe's rows against their values at the baseline build (dated before the rule) move by the rule's factor
    when it is in the build, and stay put when it isn't. Anything else stops the export, a hotfix the tables
    carry that the dates don't know of (it would be counted twice) or one they don't (counted not at all)."""
    from statistics import median

    day = CLIENT_BUILDS[build]
    out = {}
    for name, fact in ruleset.items():
        ic = fact.get("in_client") if isinstance(fact, dict) else None
        if not ic:
            continue
        base = ic["baseline"]
        if not fact.get("since") or CLIENT_BUILDS[base["build"]] >= fact["since"]:
            raise SystemExit(f"{name}: its baseline build {base['build']} must predate the rule ({fact.get('since')})")
        factor = fact[ic["key"]]
        has = day >= fact["since"]
        now = PROBES[ic["probe"]](client)
        measured = median(now[k] / v for k, v in base["values"].items())
        want = factor if has else 1.0
        if abs(measured - want) > PROBE_TOLERANCE * want:
            raise SystemExit(f"{name}: {ic['table']}.{ic['field']} at {build} ({day}) is {measured:.3f}x its values at "
                             f"{base['build']}; the rule ({fact['since']}, x{factor}) says x{want}: a change the "
                             f"ruleset doesn't date, or a date that is wrong. Read the patch notes and the tables.")
        if has:
            out[name] = {"since": fact["since"], "key": ic["key"], "factor": factor, "measured": round(measured, 3)}
    return out


def sod_inputs(sod: Path) -> dict:
    def table(name: str) -> dict:
        with open(sod / name, encoding="utf-8") as fh:
            rows = list(csv.reader(fh, delimiter="\t"))
        out = {}
        for c in CLASSES:
            i = rows[0].index(SOD_COLUMN[c])
            out[c] = {r[0]: float(r[i]) for r in rows[1:] if r and r[0].isdigit() and int(r[0]) in LEVELS}
        return out

    return {"crit": {"melee": table("chancetomeleecrit.txt"), "spell": table("chancetospellcrit.txt"), **FOREVER_60},
            "base_mana": table("octbasempbyclass.txt"), "base_attack": base_attack(sod)}


def spec_inputs(spec: str, client: dict, sim: dict, shared: dict) -> dict:
    cls = spec.split("/")[0]
    build = _build(spec)
    key = SIM_BUILD.get(build, build)
    s = sim[key]
    ep, nohit = s["ep"], s.get("ep_nohit")
    capped = nohit and ep.get("hitRating", 0) < 0.1 * ep.get("critRating", 0)
    kind = _by(build, KIND, "none")
    inp = {"spec": spec, "build": build, "sim": key, "class": cls, "kind": kind, "ep": ep,
           "ep_nohit": nohit if capped else None,
           "spender": _by(build, client["spenders"]) if kind != "none" else None}
    ref, at60 = damage_ref(inp, s, client, shared)
    inp["damage_scale"] = {L: round(v / at60, 4) for L, v in ref.items()}
    inp["damage_ref"] = {L: round(v, 2) for L, v in ref.items()}
    inp["kit"] = kit(cls)
    if kind == "physical":
        loop = client["mana_loops"].get(cls, {})
        inp["mana_loop"] = {"each": loop.get("each") or inp["spender"], "with": loop.get("with", []),
                            "kill": loop.get("kill", [])}
    inp["reach"] = "ranged" if _by(build, {k: True for k in RANGED}, False) else "melee"
    if cls in PET_TANK:
        inp["pet_from"] = client["pet_from"][cls]
    if th := talent_hit(inp, client):
        inp["talent_hit"] = th
    if build == SPIRIT_TAP["spec"]:
        inp["spirit_tap"] = client["spirit_tap"]
    if cls in WAND:
        inp["wand"] = True
    return inp


def _weapons(kind: set) -> list:
    from wow_forever_coach.gear import weights as gearweights

    items = json.loads((ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))["items"]
    return [(gearweights.available_level(v), v["stats"]["dps"]) for v in items.values()
            if v.get("class") == 2 and v.get("quality") == 2 and v.get("inv") in kind and v["stats"].get("dps")]


# The kit a character wears at L, for its pools and armour: per slot the mean of the uncommon items of its
# armour type usable from L-5 to L (data/game-items.json, as the weapons). Armour types by level: plate from
# 40 for warriors and paladins (mail before), mail from 40 for hunters and shamans (leather before).
KIT_SLOTS = {"head": ({1}, None), "shoulder": ({3}, None), "chest": ({5, 20}, None), "waist": ({6}, None),
             "legs": ({7}, None), "feet": ({8}, None), "wrist": ({9}, None), "hands": ({10}, None),
             "back": ({16}, 1), "neck": ({2}, 0), "finger": ({11}, 0)}
KIT_COUNT = {"finger": 2}
ARMOR_TYPE = {"WARRIOR": (3, 4), "PALADIN": (3, 4), "HUNTER": (2, 3), "SHAMAN": (2, 3), "ROGUE": (2, 2),
              "DRUID": (2, 2), "PRIEST": (1, 1), "MAGE": (1, 1), "WARLOCK": (1, 1)}
ARMOR_TYPE_FROM = 40


def kit(cls: str) -> dict:
    """{L: {"armor", "sta", "int"}}: the mean uncommon item of each slot (KIT_SLOTS) the class wears at L."""
    from wow_forever_coach.gear import weights as gearweights

    items = [v for v in json.loads((ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))["items"].values()
             if v.get("class") == 4 and v.get("quality") == 2]
    by_slot = {k: [(gearweights.available_level(v), v) for v in items if v.get("inv") in invs] for k, (invs, _) in
               KIT_SLOTS.items()}
    out = {}
    for L in LEVELS:
        sub = ARMOR_TYPE[cls][L >= ARMOR_TYPE_FROM]
        tot = dict.fromkeys(("armor", "sta", "int"), 0.0)
        for k, (_, fixed) in KIT_SLOTS.items():
            want = sub if fixed is None else fixed
            near = [v for lv, v in by_slot[k] if L - WEAPON_WINDOW <= lv <= L and v.get("subclass") == want]
            for stat in tot:
                if near:
                    tot[stat] += KIT_COUNT.get(k, 1) * sum(v["stats"].get(stat, 0) for v in near) / len(near)
        out[str(L)] = {k: round(v, 1) for k, v in tot.items()}
    return out


def weapon_dps(spec: str) -> dict:
    """The median uncommon weapon of the spec's kind usable from L-5 to L, L = 1..59."""
    import statistics

    ws = _weapons(_by(spec, WEAPON_KIND, TWO_HAND))
    m = {L: statistics.median(near) if (near := [d for lv, d in ws if L - WEAPON_WINDOW <= lv <= L]) else None
         for L in LEVELS}
    first = next(v for v in m.values() if v)
    return {L: m[L] or first for L in LEVELS}


def damage_ref(inp: dict, s: dict, client: dict, shared: dict) -> dict:
    """The damage at L with no gear (and the simulator's at 60) in the reference stat: what doubling it is
    worth, so a per
    cent of damage at L over at 60 is its ratio (leveleasy.damage_scale), and a share of the cycle saved is
    that share of it (leveleasy.pool_value).
    Caster: the nuke's (base damage / coefficient + spell damage); at 60 the preset's final spell damage and
    the nuke's school, at L none. Physical: 14 x weapon DPS + attack power (ranged for hunters); at 60 the
    preset's weapon and final attack power, at L the median uncommon weapon and the level's base attack
    power with no gear (wowsims/sod base_stats.go shape, the class's attack power per point)."""
    st = s["stats60"]
    if inp["kind"] == "caster":
        pen = RULES["low_level_penalty"]

        def per_coef(L):
            r = le._rank(inp["spender"], L)
            coef = r["coef"] * (max(0.0, 1 - (pen["below"] - r["spell_level"]) * pen["per_level"])
                                if r["spell_level"] < pen["below"] else 1.0)
            return le._damage(r, L) / coef

        school = le._school(inp)
        at60 = per_coef(60) + st["sp"] + (st.get(school, 0) if school else 0)
        return {str(L): per_coef(L) for L in LEVELS}, at60
    items = json.loads((ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))["items"]
    hunter = inp["class"] == "HUNTER"
    w60 = s["weapons60"][2 if hunter else 0]
    d60 = 14 * items[str(w60)]["stats"]["dps"] + st["rap" if hunter else "ap"]
    wl = weapon_dps(inp["build"])
    base = shared["base_attack"][inp["class"]]
    return {str(L): 14 * wl[L] + base[str(L)]["rap" if hunter else "ap"] for L in LEVELS}, d60


def health_below(shared: dict, first: int = 25) -> None:
    """Base health below the first level wowsims/sod tabulates (25): the client's expected player health
    curve (ExpectedStat PlayerHealth) anchored on the class's 25, not a line run back from 25-40."""
    ph = {L: shared["creature"][str(L)]["player_health"] for L in LEVELS}
    for rows in shared["base_attack"].values():
        at = rows[str(first)]["hp"]
        for L in range(1, first):
            rows[str(L)]["hp"] = round(at * ph[L] / ph[first], 1)


def base_attack(sod: Path) -> dict:
    """Base attack power and ranged attack power by class and level with no gear: the class's base strength
    and agility at 25/40/50/60 (wowsims/sod base_stats.go), linear between them and before 25, through its
    attack power formula there (level x k - c) and per point (2 per strength for warriors, paladins,
    shamans, druids, else 1; 1 per agility for rogues and druids; hunters 2 ranged per agility, WoWSims
    Forever hunter.go)."""
    src = (sod / "base_stats.go").read_text(encoding="utf-8")
    per_str = {"WARRIOR": 2, "PALADIN": 2, "SHAMAN": 2, "DRUID": 2}
    per_agi = {"ROGUE": 1, "DRUID": 1}
    out = {}
    body = src[src.index("var ClassBaseStats"):]
    for c in CLASSES:
        blk = body[body.index(f"proto.Class_Class{c.title()}:"):]
        blk = blk[:blk.index("\n\t},")]
        pts = {}
        for lv, b in re.findall(r"(\d+): \{(.*?)\n\t\t\}", blk, re.S):
            got = {k: v.strip() for k, v in re.findall(r"stats\.(\w+):\s*([^,]+),", b)}
            pts[int(lv)] = {"str": float(got["Strength"]), "agi": float(got["Agility"]),
                            "hp": float(got["Health"]), "sta": float(got["Stamina"]),
                            "int": float(got["Intellect"]), "spi": float(got["Spirit"]),
                            "ap": got["AttackPower"], "rap": got.get("RangedAttackPower", got["AttackPower"])}
        lvls = sorted(pts)

        def lin(k, L):
            b = next((y for y in lvls[1:] if y >= L), lvls[-1])
            a = lvls[lvls.index(b) - 1]
            return max(0.0, pts[a][k] + (pts[b][k] - pts[a][k]) * (L - a) / (b - a))

        def formula(k, L):  # "25*3 - 20" -> 3 x L - 20
            m = re.match(r"\s*(\d+)\s*\*\s*(\d+)\s*-\s*(\d+)", pts[lvls[0]][k])
            return max(0.0, int(m.group(2)) * L - int(m.group(3)) if m else float(pts[lvls[0]][k]))

        out[c] = {str(L): {"int": round(lin("int", L), 1), "spi": round(lin("spi", L), 1),
                           "hp": round(lin("hp", L), 1), "sta": round(lin("sta", L), 1),
                           "ap": round(formula("ap", L) + per_str.get(c, 1) * lin("str", L)
                                     + per_agi.get(c, 0) * lin("agi", L), 1),
                           "rap": round(formula("rap", L) + (2 if c == "HUNTER" else 1) * lin("agi", L), 1)}
                  for L in LEVELS}
    return out


def _build(spec: str) -> str:
    from wow_forever_coach import levelspecs

    return levelspecs.DECLARED[spec].get("build", spec)


def compute(inp: dict, shared: dict, judgments: dict) -> dict:
    if inp["kind"] == "healer":
        return {"brackets": le.healing_brackets(inp, shared, RULES), "judgments": [],
                "split_other_side": {}}
    rows = [r for r in judgments["rows"] if r.get("spec") == inp["build"]]
    br = le.brackets(inp, shared, RULES, rows)
    lo, hi = (le.brackets(inp, shared, RULES, rows, outside=o) for o in (0.0, 1.0))
    for b, b0, b1 in zip(br, lo, hi, strict=True):
        b["outside_5sr_range"] = {k: [b0["weights"][k], b1["weights"][k]] for k in ("spi", "int", "sta")
                                  if b0["weights"][k] != b1["weights"][k]}
    other = {}
    for i, r in enumerate(rows):  # a SPLIT row's other source rule, in numbers (the chosen side stays)
        if "other_side" not in r:
            continue
        alt = {**r, **{k: v for k, v in r["other_side"].items() if k in ("ranking", "share")}}
        ob = le.brackets(inp, shared, RULES, rows[:i] + [alt] + rows[i + 1:])
        keys = ["wand"] if r["judgment"] == "wand" else ["int", "spi", "mp5", "sta", "armor"]
        other[r["id"]] = {"rule": r["other_side"]["rule"],
                          "weights": {k: [b["weights"][k] for b in ob] for k in keys
                                      if any(b["weights"][k] != c["weights"][k] for b, c in zip(ob, br, strict=True))}}
    return {"brackets": br, "judgments": [r["id"] for r in rows], "split_other_side": other}


def build(wago: Path, sod: Path, client_build: str = CLIENT_BUILD) -> dict:
    from wow_forever_coach import levelspecs

    sim = json.loads(le.SIM60.read_text(encoding="utf-8"))["specs"]
    client = client_inputs(wago)
    shared = sod_inputs(sod)
    shared["drink_mana_s"] = drink_rate(client["drinks"])
    shared["drinks"] = client["drinks"]
    shared["food_hp_s"] = drink_rate(client["foods"])
    shared["foods"] = client["foods"]
    shared["creature"] = client["creature"]
    health_below(shared)
    judgments = le.load_judgments()
    shared["ruleset"] = judgments["ruleset"]
    shared["rules_in_build"] = rules_in_build(judgments["ruleset"], client_build, client)
    inputs, specs = {}, {}
    for spec, decl in levelspecs.DECLARED.items():
        if spec in HEALERS:
            cls = spec.split("/")[0]
            inp = {"spec": spec, "class": cls, "kind": "healer", "build": spec, "spender": client["heals"][cls]}
            decl = {**decl, "build": spec}
        else:
            inp = spec_inputs(spec, client, sim, shared)
        inputs[spec] = json.loads(json.dumps(inp))
        specs[spec] = {**decl, "status": levelspecs.MODELLED,
                       "mode": "lvl", "estimate": "reference", "fallback": FALLBACK,
                       **compute(inputs[spec], shared, judgments)}
    from tools.level_weights import cap

    for spec, profiles in cap.build().items():
        specs[spec]["cap"] = profiles
    return {
        "schema": SCHEMA,
        "about": "Levelling stat weights per spec and level bracket: WoWSims Forever's level-60 weights carried "
                 "down by the game's tables, sourced rules for mana, hit and the pools (a kill of the client's "
                 "expected creature), declared judgments for armour, the wand and hunter melee "
                 "(wow_forever_coach/leveleasy.py; docs/level-weights.md). Built by "
                 "tools/level_weights/export.py; do not edit. A spec with status 'modelled' scores gear below 60; "
                 "healing brackets use trained direct heals.",
        "rules": RULES, "rule_sources": SOURCES,
        "source": {"client": {"via": "wago.tools", "product": "wowf", "build": client_build,
                              "date": CLIENT_BUILDS[client_build]},
                   "wowsims_forever": {"repo": FOREVER_SIM, "use": "level-60 stat weights, crit per point at 60, "
                                                                   "spirit regeneration"},
                   "wowsims_sod": {"repo": "https://github.com/wowsims/sod", "commit": SOD_COMMIT, "licence": "MIT",
                                   "files": ["assets/db_inputs/basestats/chancetomeleecrit.txt",
                                             "assets/db_inputs/basestats/chancetospellcrit.txt",
                                             "assets/db_inputs/basestats/octbasempbyclass.txt"]},
                   "judgments": "data/level-weights-judgments.json"},
        "shared": shared,
        "inputs": inputs,
        "specs": specs,
    }


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def check(path: Path = OUT) -> list[str]:
    """Every stored bracket against leveleasy run again over the stored inputs and judgments."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    bad = []
    if doc.get("schema") != SCHEMA:
        bad.append(f"schema {doc.get('schema')} is not {SCHEMA}")
    if doc.get("rules") != json.loads(json.dumps(RULES)):
        bad.append("the stored rules differ from RULES: build again")
    from tools.level_weights import cap

    for spec, profiles in cap.build().items():
        if doc["specs"][spec].get("cap") != profiles:
            bad.append(f"{spec}: cap profiles differ from the measurements and priorities")
    judgments = le.load_judgments()
    bad += ruleset_check(doc.get("shared", {}).get("ruleset"), judgments["ruleset"])
    bad += dated_check(doc)
    for spec, inp in (doc.get("inputs") or {}).items():
        again = json.loads(json.dumps(compute(inp, doc["shared"], judgments)))
        if again["brackets"] != doc["specs"][spec]["brackets"]:
            bad.append(f"{spec}: the brackets don't follow from the stored inputs and judgments")
    return bad


def dated_check(doc: dict) -> list[str]:
    """The rules the stored tables hold against their dates: a rule that names its table is in the build when
    dated on or before the build's day (the export measured it in the tables then; this redoes the dating)."""
    build = ((doc.get("source") or {}).get("client") or {}).get("build")
    day = CLIENT_BUILDS.get(build)
    if not day:
        return [f"client build {build} has no date in CLIENT_BUILDS"]
    shared = doc.get("shared") or {}
    held = set(shared.get("rules_in_build") or {})
    want = {n for n, f in (shared.get("ruleset") or {}).items()
            if isinstance(f, dict) and f.get("in_client") and f.get("since") and day >= f["since"]}
    return [] if held == want else [f"rules in build {sorted(held)} but the dates say {sorted(want)}: build again"]


def ruleset_check(stored: dict | None, ruleset: dict) -> list[str]:
    """The ruleset the tables were built with against the one in the judgments file, and each fact
    against the knowledge base's rule for it once the KB carries one, and against the rules in force
    that name it (data/kb/balance.json `ruleset`): a refresh that brings a new patch fails here until
    the ruleset is updated and the tables built again."""
    bad = []
    if stored != ruleset:
        bad.append("The ruleset in data/level-weights-judgments.json changed since the tables were built: "
                   "build them again (tools/level_weights/export.py --wago DIR --sod DIR).")
    from wow_forever_coach.kb import api

    kb = dict((api.document("rules.json") or {}).get("rules") or {})
    kb.update((api.document("research/game-rules.json") or {}).get("rules") or {})
    for name, fact in ruleset.items():
        link = fact.get("kb") if isinstance(fact, dict) else None
        rule = kb.get(link["rule"]) if link else None
        if not rule:
            continue
        theirs = (rule.get("value") or {}).get(link["key"])
        ours = fact.get("value", fact.get(link["key"]))
        if theirs is not None and theirs != ours:
            bad.append(f"The knowledge base's {link['rule']} says {link['key']} is {theirs}; the weights' ruleset "
                       f"({name}) has {ours}: update the ruleset from {rule.get('source_url') or 'its source'} "
                       f"and build the tables again.")
    # The rules in force (data/kb/balance.json, wow_forever_coach.balance): a balance change that names a ruleset
    # value (D-369: the values live in one block with source and date, and a check fails on a disagreement).
    if isinstance(doc := api.document("balance.json"), dict):
        from wow_forever_coach import balance

        bad += balance.ruleset_disagreements(ruleset, doc.get("records") or [])
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--wago", type=Path, help="a folder of the client tables as CSV")
    ap.add_argument("--sod", type=Path, help="a folder with wowsims/sod's base stat tables")
    ap.add_argument("--build", default=CLIENT_BUILD, choices=sorted(CLIENT_BUILDS),
                    help="the client build the --wago tables were exported at")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        return 1 if bad else 0
    if not (a.wago and a.sod):
        ap.error("--wago and --sod, or --check")
    a.out.write_text(dump(build(a.wago, a.sod, a.build)), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
