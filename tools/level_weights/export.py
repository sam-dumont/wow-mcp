"""Writes data/level-weights.json: levelling stat weights per spec and level
bracket, from our own kills-per-hour model (wowstats/levelmodel.py, method
in docs/level-weights.md). Shadow priest only so far.

Every input is stored in the file with its source, so `--check` runs the
model again over the stored inputs, offline, and fails when a stored weight
doesn't follow from them (or the rules here changed):

- Forever's client tables (wago.tools CSV exports at CLIENT_BUILD): the
  spells' base points, points per level, bonus coefficients, ticks, cast
  times, cooldowns, mana costs and levels (SpellEffect, SpellLevels,
  SpellMisc, SpellDuration, SpellCastTimes, SpellCooldowns, SpellPower);
  the talents' per-rank numbers (TraitDefinitionEffectPoints, CurvePoint);
  the vendor water's and food's regeneration (ItemSparse, ItemXItemEffect,
  ItemEffect, SpellEffect aura 85 / 84, points per 5 s).
- The client's spell crit per intellect and base spell crit, as wowsims/sod
  ships them (MIT, assets/db_inputs/basestats, pinned at SOD_COMMIT).
- cMaNGOS classic-db (GPL-3.0, pinned at CMANGOS_COMMIT, the dump the
  project already reads in tools/dungeon_xp): the reference creature of
  each level (median health and melee damage per second of the open-world
  normal creatures placed at that level) and the priest's base intellect
  and spirit (player_levelstats, mean over the races).
- The game rules in RULES, each with its public source.

    uv run python tools/level_weights/export.py --wago DIR --cmangos ClassicDB.sql.gz --sod DIR
    uv run python tools/level_weights/export.py --check     # offline, seconds

`--wago DIR` holds the tables above as `<Table>.csv` (wago.tools
/db2/<Table>/csv?build=CLIENT_BUILD). `--sod DIR` holds
chancetospellcrit.txt and chancetospellcritbase.txt at SOD_COMMIT.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wowstats import levelmodel as lm  # noqa: E402

OUT = ROOT / "data" / "level-weights.json"
CLASSREF = ROOT / "data" / "class-reference.json"
SCHEMA = 1
CLIENT_BUILD = "1.60.1.71139"
SOD_COMMIT = "0e3f6eff5fa3ad356664a1c2abbd02903d4cc97e"
CMANGOS_COMMIT = "28ef6259c782928b08a8dc9cacf6bc02e64f2b29"
CMANGOS_SOURCE = "993dd4e496082115be862f48faa3b74a8856e144"  # mangos-classic, the formulas cited in RULES
LEVELS = range(1, 60)
BRACKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 59)]

# The game's rules, each with where it comes from (docs/level-weights.md).
RULES = {
    "gcd_s": 1.5,
    "spell_miss_same_level_pct": 4.0,
    "spell_miss_floor_pct": 1.0,
    "spell_crit_bonus": 0.5,
    "low_level_penalty": {"below": 20, "per_level": 0.0375},
    "regen": {"five_second_rule_s": 5.0, "mana_per_spirit_s": 1 / 8, "mana_base_s": 6.25,
              "health_per_spirit_s": 0.15, "health_base_s": 1.4, "sitting": 1.5},
    "armor": {"k_base": 400, "k_per_level": 85},
    "reference_kill_s": 40,
    "reference_session_s": 0.0,
    "reference_killing_blow_share": 1.0,
}
SOURCES = {
    "gcd_s": "client: SpellCooldowns.StartRecoveryTime 1500 on every rotation spell (checked at build)",
    "spell_miss_same_level_pct": "Classic rule: 96% spell hit against a same-level target (warcraft.wiki.gg 'Hit', "
                                 "cMaNGOS Unit::MagicSpellHitResult); the combat log measures Forever's",
    "spell_miss_floor_pct": "Classic rule: a spell always has 1% to miss (same sources)",
    "spell_crit_bonus": "Classic rule: a spell crit does 150% (cMaNGOS Unit::SpellCriticalDamageBonus)",
    "low_level_penalty": "Classic rule: a rank below level 20 loses 3.75% of its coefficient a level under 20 "
                         "(cMaNGOS Unit::CalculateLevelPenalty; wowpedia 'Spell power coefficient')",
    "regen": "cMaNGOS mangos-classic Unit::OCTRegenMPPerSpirit (priest: (Spirit/4 + 12.5) per 2 s tick, the same "
             "as wowsims/sod sim/priest/priest.go), Unit::OCTRegenHPPerSpirit (priest: Spirit x 0.15 + 1.4 a "
             "second, x1.5 sitting: Player::RegenerateHealth), the five-second rule (Player::Regenerate, "
             "IsUnderLastManaUseEffect)",
    "reference_kill_s": "a kill's whole time in the project's route model: Polestar's route planner KILL_SECONDS "
                        "(tools/route_reference/trips.mjs, data/route-reference.json rules.kill_s), an "
                        "uncalibrated prior; the reference gap between kills is it less the reference fight "
                        "(no talents, no gear). The player's fights replace it (fight_measures.cycle_s)",
    "reference_session_s": "a rest session's fixed overhead (sit, start eating and drinking, stand, rebuff, "
                           "re-pull): no public source gives it and the client gives drinking and eating no global "
                           "cooldown (SpellCooldowns.StartRecoveryTime 0 on the vendor water and food spells), so "
                           "the reference counts none; the player's timeline `rest` segments measure it. The data "
                           "file's `per_session_second` says how each weight moves per second of it",
    "reference_killing_blow_share": "Spirit Tap fires only on the player's own killing blow (its tooltip: after "
                                    "killing a target; Warcraft Tavern's priest guide: 'only works if you get the "
                                    "killing blow'): solo, every kill is the player's own; the combat log's own "
                                    "damage share per fight measures it in groups",
    "armor": "damage cut armor / (armor + 400 + 85 x attacker level) for attackers below 60 (warcraft.wiki.gg "
             "'Armor')",
}

# The rotation's spells: family -> (name, school, can crit). Periodic damage
# can't crit in Classic (Shadow Word: Pain, Mind Flay).
FAMILIES = {"dot": ("Shadow Word: Pain", "shadow", False), "nuke": ("Mind Blast", "shadow", True),
            "flay": ("Mind Flay", "shadow", False), "smite": ("Smite", "holy", True)}
# Ranks no trainer teaches: Smite 1 (a starting spell, Smite 2's `prev`) and
# Mind Flay 1 (the talent).
START_RANKS = {"smite": 585, "flay": 15407}
# The talents the model prices, and what each one's client numbers mean.
TALENTS = {
    "Wand Specialization": {"curve": 0},
    "Spirit Tap": {"curve": 0, "extra": {"spell": 15271, "spirit_pct": (0, "base"), "duration_s": "duration"}},
    "Shadow Focus": {"curve": 0},
    "Improved Shadow Word: Pain": {"curve": 0, "scale": 1 / 1000},
    "Improved Mind Blast": {"curve": 0, "scale": -1 / 1000},
    "Mind Flay": {"fixed": 1},
    "Improved Mind Flay": {"curve": 0},
    "Dark Inspiration": {"curve": 0, "extra": {"spell": 1326168, "duration_s": "duration"}},
    "Darkness": {"curve": 0},
    "Shadowform": {"fixed": 1, "extra": {"spell": 15473, "damage_pct": (1, "base"), "physical_taken_pct": (2, "base"),
                                         "mana_pct": (3, "base"), "crit_bonus_pct": (4, "base")}},
}
# Talents outside Shadow the reference build may take: Wand Specialization
# (Discipline's first row), the one the priest guides name for levelling.
OFF_TREE = {"Wand Specialization"}
WATER = {"item_ids": [159, 1179, 1205, 1708, 1645, 8766], "aura": 85}  # vendor water, every innkeeper
FOOD = {"item_ids": [4540, 4541, 4542, 4544, 4601, 8950], "aura": 84}  # vendor bread, every innkeeper
# The reference wand at level L: the median DPS and speed of the white, green
# and blue wands Forever's item table has that a character can use from L-5
# to L (data/game-items.json; wowstats.gear.available_level's rule: the
# required level, else item level - 5).
WAND_WINDOW = 5
WAND_SUBCLASS = 19
CREATURE_TYPES = {"1", "2", "3", "4", "5", "6", "7", "9", "10"}  # beasts to mechanicals; no critters (8)
SPEC = "PRIEST/shadow"
# What a modelled spec supplies to this generator, in one place: its class,
# its rotation's spell families (client names), the ranks no trainer
# teaches, the talents the model prices and what their client numbers mean,
# its tree and the off-tree talents its levelling build takes, its filler
# weapon (the wand: casters). The model's side is wowstats.levelmodel.HOOKS;
# what each spec is and which build it levels in, wowstats.levelspecs.
SUPPLIES = {
    "PRIEST/shadow": {"class": "PRIEST", "families": FAMILIES, "start_ranks": START_RANKS, "talents": TALENTS,
                      "tree": "Shadow", "off_tree": OFF_TREE, "wand": True},
}
FALLBACK_KEYS = "every other stat (haste, spell penetration...) keeps today's Leveling table"


# --- reading the sources ---------------------------------------------------------


def _csv(d: Path, table: str) -> list[dict]:
    with open(d / f"{table}.csv", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _num(v) -> float:
    return float(v or 0)


def client_inputs(wago: Path, sup: dict) -> dict:
    eff: dict[str, list] = {}
    for r in _csv(wago, "SpellEffect"):
        eff.setdefault(r["SpellID"], []).append(r)
    levels = {r["SpellID"]: r for r in _csv(wago, "SpellLevels") if r["DifficultyID"] == "0"}
    misc = {r["SpellID"]: r for r in _csv(wago, "SpellMisc") if r["DifficultyID"] == "0"}
    dur = {r["ID"]: _num(r["Duration"]) for r in _csv(wago, "SpellDuration")}
    cast = {r["ID"]: _num(r["Base"]) for r in _csv(wago, "SpellCastTimes")}
    cds = {r["SpellID"]: r for r in _csv(wago, "SpellCooldowns") if r["DifficultyID"] == "0"}
    power = {r["SpellID"]: _num(r["ManaCost"]) for r in _csv(wago, "SpellPower") if r["OrderIndex"] == "0"}
    ref = json.loads(CLASSREF.read_text(encoding="utf-8"))["classes"][sup["class"]]
    ranks: dict[str, list] = {f: [] for f in sup["families"]}
    for lvl, rows in ref["spells"].items():
        for s in rows:
            for fam, (name, _, _) in sup["families"].items():
                if s["name"] == name:
                    ranks[fam].append((int(lvl), s["id"]))
    for fam, sid in sup["start_ranks"].items():
        ranks[fam].append((int(levels[str(sid)]["BaseLevel"]), sid))
    spells: dict[str, list] = {}
    for fam, (name, school, crits) in sup["families"].items():
        out = []
        for avail, sid in sorted(ranks[fam]):
            e = [r for r in eff[str(sid)] if r["EffectIndex"] == "0"][0]
            m, lv, cd = misc[str(sid)], levels[str(sid)], cds[str(sid)]
            if _num(cd["StartRecoveryTime"]) != RULES["gcd_s"] * 1000:
                raise SystemExit(f"{name} {sid}: GCD {cd['StartRecoveryTime']} ms, not the rule's")
            period = _num(e["EffectAuraPeriod"]) / 1000
            d = dur.get(m["DurationIndex"], 0) / 1000
            row = {"spell": sid, "avail": avail, "name": name, "school": school, "crits": crits,
                   "base": _num(e["EffectBasePointsF"]), "ppl": round(_num(e["EffectRealPointsPerLevel"]), 4),
                   "base_level": int(lv["BaseLevel"]), "max_level": int(lv["MaxLevel"]),
                   "spell_level": int(lv["SpellLevel"]), "coef": round(_num(e["EffectBonusCoefficient"]), 4),
                   "mana": power.get(str(sid), 0.0), "cast_s": cast.get(m["CastingTimeIndex"], 0) / 1000,
                   "cd_s": max(_num(cd["RecoveryTime"]), _num(cd["CategoryRecoveryTime"])) / 1000}
            if period:
                row.update({"period_s": period, "ticks": int(round(d / period))})
            if fam == "flay":
                row.update({"channel": True, "cast_s": d})
            out.append(row)
        spells[fam] = out
    # talents: per-rank numbers from the rank curves; extras from the aura spells
    tal = ref["talents"]
    tdep = {r["TraitDefinitionID"]: r for r in _csv(wago, "TraitDefinitionEffectPoints")}
    curve: dict[str, list] = {}
    for r in _csv(wago, "CurvePoint"):
        curve.setdefault(r["CurveID"], []).append((_num(r["Pos_0"]), _num(r["Pos_1"])))
    talents = {}
    for name, how in sup["talents"].items():
        t = {"max": tal[name]["max"], "gate": tal[name]["gate"], "needs": tal[name]["needs"],
             "row": tal[name]["row"], "col": tal[name]["col"]}
        if "fixed" in how:
            t["per_rank"] = how["fixed"]
        else:
            pts = sorted(curve[tdep[str(tal[name]["defs"][0])]["CurveID"]])
            if [int(r) for r, _ in pts] != list(range(1, tal[name]["max"] + 1)):
                raise SystemExit(f"{name}: its rank curve has no point per rank: {pts}")
            t["ranks"] = [round(v * how.get("scale", 1), 4) for _, v in pts]
        for k, v in (how.get("extra") or {}).items():
            if k == "spell":
                continue
            sid = str(how["extra"]["spell"])
            if v == "duration":
                t[k] = dur[misc[sid]["DurationIndex"]] / 1000
            else:
                t[k] = _num([r for r in eff[sid] if r["EffectIndex"] == str(v[0])][0]["EffectBasePointsF"])
        talents[name] = t
    # all of the shadow tree, for the talent path's fillers and gates
    tree = {n: {"max": v["max"], "gate": v["gate"], "needs": v["needs"], "row": v["row"], "col": v["col"],
                "tree": v["tree"]} for n, v in tal.items() if v["tree"] == sup["tree"] or n in sup["off_tree"]}
    # water and food
    sparse = {r["ID"]: r for r in _csv(wago, "ItemSparse")}
    ie = {r["ID"]: r for r in _csv(wago, "ItemEffect")}
    x: dict[str, list] = {}
    for r in _csv(wago, "ItemXItemEffect"):
        if r["ItemEffectID"] in ie:
            x.setdefault(r["ItemID"], []).append(ie[r["ItemEffectID"]]["SpellID"])

    def regen(spec: dict) -> list:
        out = []
        for iid in spec["item_ids"]:
            sid = x[str(iid)][0]
            e = [r for r in eff[sid] if r["EffectAura"] == str(spec["aura"])][0]
            out.append({"item": iid, "name": sparse[str(iid)]["Display_lang"],
                        "req": int(sparse[str(iid)]["RequiredLevel"]), "spell": int(sid),
                        "per_5s": _num(e["EffectBasePointsF"])})
        return out

    return {"spells": spells, "talents": talents, "tree": tree, "main_tree": sup["tree"], "water": regen(WATER),
            "food": regen(FOOD)}


def sod_inputs(sod: Path) -> dict:
    def col(name: str) -> dict[int, float]:
        with open(sod / name, encoding="utf-8") as fh:
            rows = list(csv.reader(fh, delimiter="\t"))
        i = rows[0].index("Priest")
        return {int(r[0]) if r[0].isdigit() else 0: float(r[i]) for r in rows[1:] if r}

    per = col("chancetospellcrit.txt")
    base = col("chancetospellcritbase.txt")
    return {"per_int": {L: per[L] for L in LEVELS}, "base": next(iter(base.values()))}


def cmangos_inputs(path: Path) -> dict:
    spec = importlib.util.spec_from_file_location("dungeon_xp_export", ROOT / "tools" / "dungeon_xp" / "export.py")
    dx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dx)
    txt = dx._sql(path)
    placed = {r["id"] for r in dx._rows(txt, "creature") if r["map"] in ("0", "1")}
    by: dict[int, list] = {}
    for t in dx._rows(txt, "creature_template"):
        if (t["Entry"] not in placed or t["Rank"] != "0" or t["CreatureType"] not in CREATURE_TYPES
                or t["NpcFlags"] != "0" or t["Civilian"] != "0"):
            continue
        swing_s = _num(t["MeleeBaseAttackTime"]) / 1000
        if swing_s <= 0:
            continue
        per_swing = (_num(t["MinMeleeDmg"]) + _num(t["MaxMeleeDmg"])) / 2 * _num(t["DamageMultiplier"])
        dps = per_swing / swing_s + _num(t["MeleeAttackPower"]) / 14
        for lv, hp in ((t["MinLevel"], t["MinLevelHealth"]), (t["MaxLevel"], t["MaxLevelHealth"])):
            if 1 <= int(lv) <= 60 and _num(hp) > 0:
                by.setdefault(int(lv), []).append((_num(hp), dps))
    mob = {L: {"hp": statistics.median(h for h, _ in by[L]),
               "melee_dps": round(statistics.median(d for _, d in by[L]), 2), "n": len(by[L])} for L in LEVELS}
    st = [r for r in dx._rows(txt, "player_levelstats") if r["class"] == "5"]
    cls = {int(r["level"]): r for r in dx._rows(txt, "player_classlevelstats") if r["class"] == "5"}
    base = {}
    for L in LEVELS:
        rows = [r for r in st if int(r["level"]) == L]
        base[L] = {"int": round(statistics.mean(_num(r["inte"]) for r in rows), 2),
                   "spi": round(statistics.mean(_num(r["spi"]) for r in rows), 2),
                   "sta": round(statistics.mean(_num(r["sta"]) for r in rows), 2), "races": len(rows),
                   "base_mana": _num(cls[L]["basemana"]), "base_hp": _num(cls[L]["basehp"])}
    return {"mob": mob, "base": base}


# --- the model's inputs at one level ----------------------------------------------


def level_inputs(src: dict, L: int) -> dict:
    """What the model reads at level L, from the stored sources."""
    spells = {}
    for fam, ranks in src["client"]["spells"].items():
        have = [r for r in ranks if r["avail"] <= L]
        if have:  # Mind Flay counts only with the talent (levelmodel.best)
            spells[fam] = have[-1]

    def tier(rows: list) -> dict:
        return max((r for r in rows if r["req"] <= L), key=lambda r: r["req"])

    inp = {"spec": src["spec"], "level": L, "spells": spells, "talents": src["client"]["talents"],
            "mob": src["cmangos"]["mob"][str(L)], "base": src["cmangos"]["base"][str(L)],
            "crit": {"per_int": src["sod"]["per_int"][str(L)], "base": src["sod"]["base"]},
            "water": {"mana_per_s": tier(src["client"]["water"])["per_5s"] / 5},
            "food": {"health_per_s": tier(src["client"]["food"])["per_5s"] / 5}}
    t_kill = lm.fight(lm.Stats(), inp, {}, RULES, "smite")[0]
    inp["gap_s"] = max(0.0, RULES["reference_kill_s"] - t_kill)
    b = inp["base"]
    inp["pool"] = {"int": b["int"], "sta": b["sta"], "base_mana": b["base_mana"], "base_hp": b["base_hp"]}
    if src.get("wands"):
        wands = src["wands"]
        near = [w for w in wands if L - WAND_WINDOW <= w["from"] <= L] or [max(
            (w for w in wands if w["from"] <= L), key=lambda w: w["from"], default={"dps": 0.0, "speed_s": 1.5})]
        inp["wand"] = {"dps": statistics.median(w["dps"] for w in near)}
        inp["spells"]["wand"] = {"speed_s": statistics.median(w["speed_s"] for w in near), "school": "wand"}
    inp["session_s"] = RULES["reference_session_s"]
    inp["killing_blow_share"] = RULES["reference_killing_blow_share"]
    return inp


def _legal(tree: dict, ranks: dict, name: str) -> bool:
    """A rank can go in: below its max, its tree's gate met (the points in
    that tree: talentgen's assumption), its arrow's source maxed."""
    t = tree[name]
    spent = sum(r for n, r in ranks.items() if tree[n]["tree"] == t["tree"])
    return ranks.get(name, 0) < t["max"] and spent >= t["gate"] and (
        not t["needs"] or ranks.get(t["needs"], 0) >= tree[t["needs"]]["max"])


def talent_path(src: dict) -> dict[int, dict]:
    """The reference build, level by level: each new point goes where the
    model says it saves the most seconds per kill at that level; a point
    no priced talent can take goes to the first open shadow talent (row,
    column), and a talent another priced one needs counts for half of that
    one's saving. All points in Shadow (the spec)."""
    from wowstats import talentgen

    tree, priced = src["client"]["tree"], src["client"]["talents"]
    ranks: dict[str, int] = {}
    path = {}
    for L in LEVELS:
        inp = level_inputs(src, L)
        while sum(ranks.values()) < talentgen.points_at(L):
            now = lm.best(lm.Stats(), inp, ranks, RULES).cycle
            options = []
            for n in sorted(tree):
                if not _legal(tree, ranks, n):
                    continue
                try_ranks = {**ranks, n: ranks.get(n, 0) + 1}
                if n in priced:
                    options.append((now - lm.best(lm.Stats(), inp, try_ranks, RULES).cycle, n))
                else:
                    dep = next((d for d, t in tree.items() if t["needs"] == n and d in priced), None)
                    in_tree = dep and sum(r for m, r in try_ranks.items() if tree[m]["tree"] == tree[dep]["tree"])
                    if dep and try_ranks[n] >= tree[n]["max"] and in_tree >= tree[dep]["gate"]:
                        both = {**try_ranks, dep: 1}
                        options.append(((now - lm.best(lm.Stats(), inp, both, RULES).cycle) / 2, n))
            gain, pick = max(options, default=(0.0, None))
            if pick is None or gain <= 1e-9:
                pick = min((n for n in tree if _legal(tree, ranks, n) and n not in priced
                            and tree[n]["tree"] == src["client"]["main_tree"]),
                           key=lambda n: (tree[n]["row"], tree[n]["col"]), default=None)
                if pick is None:
                    break
            ranks[pick] = ranks.get(pick, 0) + 1
        path[L] = dict(ranks)
    return path


def compute(src: dict) -> dict:
    """Per level: the talents, the base cycle, the weights and their split
    into kill speed and downtime. Per bracket: each stat's share of the
    cycle one step saves, averaged over the bracket's levels, over spell
    damage's (a ratio of means: a level where spell damage saves almost
    nothing, the wand doing the work, doesn't blow the ratio up); and how
    each weight moves per second of rest-session overhead
    (`per_session_second`: with one second of overhead less without)."""
    path = talent_path(src)
    per, more = {}, {}
    for L in LEVELS:
        inp = level_inputs(src, L)
        got = lm.weights(lm.Stats(), inp, path[L], RULES)
        more[L] = lm.weights(lm.Stats(), {**inp, "session_s": inp["session_s"] + 1.0}, path[L], RULES)
        per[str(L)] = {"talents": path[L], "base": {k: (round(v, 4) if isinstance(v, float) else v)
                                                   for k, v in got["base"].items()},
                       "weights": {k: round(v, 4) for k, v in got["weights"].items()},
                       "kill": {k: round(v, 4) for k, v in got["kill"].items()},
                       "share": {k: round(v, 8) for k, v in got["share"].items()},
                       "share_kill": {k: round(v, 8) for k, v in got["share_kill"].items()}}
    brackets = []
    for lo, hi in BRACKETS:
        rows = [per[str(L)] for L in range(lo, hi + 1)]

        def ratio(part: str, rs: list) -> dict:
            m = {k: statistics.mean(r[part][k] for r in rs) for k in lm.STATS}
            ref = statistics.mean(r["share"]["sp"] for r in rs)
            return {k: round(v / ref, 3) if ref > 0 else 0.0 for k, v in m.items()}

        w, kill = ratio("share", rows), ratio("share_kill", rows)
        alt = ratio("share", [{"share": more[L]["share"]} for L in range(lo, hi + 1)])
        brackets.append({"from": lo, "to": hi, "weights": scorer_keys(w),
                         "split": {"kill": kill, "downtime": {k: round(w[k] - kill[k], 3) for k in lm.STATS}},
                         "per_session_second": {k: round(alt[k] - w[k], 3) for k in lm.STATS}})
    return {"levels": per, "brackets": brackets}


def scorer_keys(w: dict) -> dict:
    """The model's stats in the gear scorer's keys (wowstats.gear: ratings
    per point, PCT_RATING 14 crit and 10 hit rating to 1%)."""
    return {"sp": 1.0, "dmgheal": 1.0, "spShadow": w["spShadow"], "spHoly": w["spHoly"], "int": w["int"],
            "spi": w["spi"], "mp5": w["mp5"], "critRating": round(w["crit"] / 14, 4),
            "hitRating": round(w["hit"] / 10, 4), "armor": w["armor"], "sta": w["sta"], "wand": w["wand"]}


def wand_inputs() -> list[dict]:
    from wowstats import gear

    items = json.loads((ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))["items"]
    return sorted(({"item": int(k), "name": v["name"], "from": gear.available_level(v), "quality": v["quality"],
                    "dps": round(v["stats"].get("dps", 0.0), 2), "speed_s": v["speed"] / 1000}
                   for k, v in items.items() if v.get("class") == 2 and v.get("subclass") == WAND_SUBCLASS
                   and v.get("quality") in (1, 2, 3) and v["stats"].get("dps")), key=lambda w: (w["from"], w["item"]))


def build(wago: Path, cmangos: Path, sod: Path) -> dict:
    from wowstats import levelspecs

    shared = {"sod": sod_inputs(sod), "cmangos": cmangos_inputs(cmangos)}
    inputs = {}
    for spec, sup in SUPPLIES.items():
        src = {"spec": spec, "client": client_inputs(wago, sup), **shared,
               "wands": wand_inputs() if sup["wand"] else []}
        inputs[spec] = json.loads(json.dumps(src))  # the stored shape (string keys): --check computes from the same
    specs = {}
    for spec, decl in levelspecs.DECLARED.items():
        if spec in inputs:
            specs[spec] = {**decl, "status": levelspecs.MODELLED, "mode": "lvl", "estimate": "reference",
                           "fallback": FALLBACK_KEYS, **compute(inputs[spec])}
        else:
            specs[spec] = {**decl, "status": levelspecs.NOT_YET}
    return {
        "schema": SCHEMA,
        "about": "Levelling stat weights per spec and level bracket from our kills-per-hour model "
                 "(wowstats/levelmodel.py; method and sources: docs/level-weights.md). Built by "
                 "tools/level_weights/export.py; do not edit. Reference estimates: a character with no gear "
                 "against the median creature of its level, not the player's own fights.",
        "rules": RULES, "rule_sources": SOURCES,
        "source": {"client": {"via": "wago.tools", "product": "wowf", "build": CLIENT_BUILD},
                   "wowsims_sod": {"repo": "https://github.com/wowsims/sod", "commit": SOD_COMMIT, "licence": "MIT",
                                   "files": ["assets/db_inputs/basestats/chancetospellcrit.txt",
                                             "assets/db_inputs/basestats/chancetospellcritbase.txt"]},
                   "cmangos_db": {"repo": "https://github.com/cmangos/classic-db", "commit": CMANGOS_COMMIT,
                                  "licence": "GPL-3.0", "tables": ["creature_template", "creature",
                                                                   "player_levelstats"]},
                   "cmangos_formulas": {"repo": "https://github.com/cmangos/mangos-classic",
                                        "commit": CMANGOS_SOURCE, "licence": "GPL-2.0",
                                        "use": "formulas cited as facts, no code copied"}},
        "inputs": inputs,
        "specs": specs,
    }


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def check(path: Path = OUT) -> list[str]:
    """The stored weights against the model run again over the stored inputs."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    bad = []
    if doc.get("schema") != SCHEMA:
        bad.append(f"schema {doc.get('schema')} is not {SCHEMA}")
    if doc.get("rules") != json.loads(json.dumps(RULES)):
        bad.append("the stored rules differ from RULES: build again")
    for spec, src in (doc.get("inputs") or {}).items():
        again = compute(src)
        if again["levels"] != doc["specs"][spec]["levels"]:
            bad.append(f"{spec}: a level's weights don't follow from the stored inputs")
        if again["brackets"] != doc["specs"][spec]["brackets"]:
            bad.append(f"{spec}: the brackets don't follow from the stored inputs")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--wago", type=Path, help="a folder of the client tables as CSV")
    ap.add_argument("--cmangos", type=Path, help="cMaNGOS classic-db's dump at CMANGOS_COMMIT")
    ap.add_argument("--sod", type=Path, help="a folder with wowsims/sod's spell crit tables")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        return 1 if bad else 0
    if not (a.wago and a.cmangos and a.sod):
        ap.error("--wago, --cmangos and --sod, or --check")
    a.out.write_text(dump(build(a.wago, a.cmangos, a.sod)), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
