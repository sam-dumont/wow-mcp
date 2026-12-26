"""Class, spec and mode, and the stat weights for them at a level; an
item's score with those weights (ForeverDB's formula) and whether the class
can use it.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from wowstats import (
    itemeffects,
    levelweights,
)
from wowstats.gear.refdata import Reference
from wowstats.gear.tables import (
    ANY_ARMOR_INV,
    CREDIT,
    DEFAULT_MODE,
    ENDGAME_LEVEL,
    EPS,
    MELEE_INV,
    MODE_NAMES,
    MODES,
    NO_REQ_BELOW,
    OFFHAND_DPS,
    PCT_RATING,
    RANGED_INV,
    WAND_SUBCLASS,
)

if TYPE_CHECKING:  # annotations only: sources imports this module
    from wowstats.gear.sources import Who

# --- class and spec ----------------------------------------------------------

# Each class's usual leveling spec, scored before the player picks one or
# spends a talent point, and the talent column names that aren't a spec's
# key or label. Polestar carried both in Gear/Weights.lua's CLASSES
# (`default`, `names`) up to v0.4.5.2; v0.5.0 dropped them with its built-in
# weights (its gear advice now asks ForeverLevelingBiS for the spec), so the
# values it last shipped are kept here.
LEVELING_SPEC = {"WARRIOR": "arms", "PALADIN": "retribution", "HUNTER": "beastmastery", "ROGUE": "combat",
                 "PRIEST": "shadow", "SHAMAN": "enhancement", "MAGE": "frost", "WARLOCK": "affliction",
                 "DRUID": "feral"}
# Forever Leveling BiS calls Feral's bear "bear"; Battle.net's tree is "Feral Combat".
SPEC_ALIASES = {"DRUID": {"bear": "feral", "feralcombat": "feral"}}


def class_token(v) -> str | None:
    t = str(v or "").strip().upper().replace(" ", "")
    return t or None


def spec_key(ref: Reference, cls: str, name) -> str | None:
    """A spec key of this class from a key, a label or a talent column name
    (Gear.lua specKeyOf: lower case, letters only, against each spec's
    names, SPEC_ALIASES)."""
    meta = (ref.gear.get("CLASSES") or {}).get(cls)
    if not meta or not isinstance(name, str):
        return None
    n = "".join(c for c in name.lower() if c.isalpha())
    n = SPEC_ALIASES.get(cls, {}).get(n, n)
    for spec in meta.get("specs") or []:
        if n == spec["key"] or n in (spec.get("names") or []) or n == "".join(
                c for c in spec["label"].lower() if c.isalpha()):
            return spec["key"]
    return None


def specs_of(ref: Reference, cls: str) -> list[dict]:
    meta = (ref.gear.get("CLASSES") or {}).get(cls) or {}
    return [{"key": s["key"], "label": s["label"]} for s in meta.get("specs") or []]


def most_points(ref: Reference, cls: str, talents) -> str | None:
    """The spec of the tree with the most points (Gear.lua mostPoints): the
    first tree with strictly more than every one before it, named by its
    tree name (specKeyOf: lower case, letters only, against each spec's
    names), else by its position. None before the first point."""
    meta = (ref.gear.get("CLASSES") or {}).get(cls) or {}
    specs = meta.get("specs") or []
    best, top = None, 0
    for i, t in enumerate(talents if isinstance(talents, list) else []):
        pts = t.get("points") if isinstance(t, dict) else None
        if not isinstance(pts, (int, float)) or pts <= top:
            continue
        n = "".join(c for c in str(t.get("tree") or "").lower() if c.isalpha())
        n = SPEC_ALIASES.get(cls, {}).get(n, n)
        key = next((sp["key"] for sp in specs if n and (n == sp["key"] or n in (sp.get("names") or []))), None)
        key = key or (specs[i]["key"] if i < len(specs) else None)
        if key:
            best, top = key, pts
    return best


def resolve_spec(ref: Reference, cls: str, sheet: dict, override: str | None = None,
                 weights: str | None = None) -> tuple[str | None, str]:
    """The spec to score for and where it came from (Gear.lua resolveSpec):

    1. the page's choice ("page");
    2. the server's WEIGHTS setting for this character ("server": the
       player's choice, set where the site runs);
    3. the spec the player picked in a gear addon, ForeverLevelingBiS or
       GearQuestForever (the shipper's `spec`: "picked");
    4. only when nothing above says, the tree with the most talent points
       (Gear.lua DetectSpec), from Battle.net's API (the exporter's daily
       /specializations read, which the caller puts in `talents`): a hint,
       "talents";
    5. the class's leveling default ("default").

    The player's choice comes first (owner, 2026-11-18, restored
    2026-11-20): a Shadow priest leveling with most points in Discipline
    on the way to Shadowform wants Shadow weights. Polestar's own Stat
    weights setting is not read (owner, 2026-11-24)."""
    if override:
        k = spec_key(ref, cls, override)
        if k:
            return k, "page"
    k = spec_key(ref, cls, weights)
    if k:
        return k, "server"
    k = spec_key(ref, cls, sheet.get("spec"))
    if k:
        return k, "picked"
    k = most_points(ref, cls, sheet.get("talents"))
    if k:
        return k, "talents"
    return LEVELING_SPEC.get(cls), "default"


# --- level-aware weights ---------------------------------------------------


def mode_key(mode) -> str:
    """'lvl', 'pvp' or 'pve' from a key or a name (Leveling, PvP, PvE);
    Leveling for anything else."""
    return MODE_NAMES.get(str(mode or "").strip().lower(), DEFAULT_MODE)


def mode_at_level(mode: str | None, level: int | None) -> str:
    """Without a character level, reference readers may request a specific flat table."""
    mode = mode_key(mode)
    if level is None:
        return mode
    if level < 60:
        return "lvl"
    return "pvp" if mode == "pvp" else "pve"


def _bank_mode(scoring: dict | None) -> dict | None:
    """The mode an answer scored with bank_scoring carries: PvE, said to be the endgame weights before 60."""
    if not (scoring or {}).get("bank"):
        return None
    return {"key": "pve", "label": f"{MODES['pve']} (level-60 weights before 60)", "bank": scoring["note"],
            "choices": [{"key": k, "label": MODES[k]} for k in ("lvl", "pve")]}


def modes_out(mode: str, level: int | None = None) -> dict:
    """The mode as an answer carries it: its key, its name and the choices."""
    selected = mode_at_level(mode, level)
    choices = MODES if level is None else ("lvl",) if level < 60 else ("pve", "pvp")
    return {"key": selected, "label": MODES[selected], "choices": [{"key": k, "label": MODES[k]} for k in choices]}


def weights_for(ref: Reference, cls: str, key: str, mode: str,
                level: int | None) -> tuple[dict | None, dict | None]:
    """The same profile used by gear advice, history, fit, and addon exports."""
    level = 60 if level is None else level
    mode = mode_at_level(mode, level)
    model = levelweights.profile(cls, key, level, mode)
    if not model:
        return None, None
    w = dict(model["weights"])
    if cls == "HUNTER" and level < 60:
        w["rdps"] = w.pop("dps", 0)
    w["_spec"] = f"{cls}/{key}"
    w["_level"] = level
    info = {"mode": mode, "label": f"{MODES[mode]} weights", "source": CREDIT["url"],
            "style": levelweights.weapon_style(cls, key),
            "model": {"levels": [model["from"], model["to"]], "estimate": model["estimate"],
                      "stats": sorted(model["weights"])}}
    info["note"] = score_source(info)["text"]
    return w, info


def bank_scoring(ref: Reference, cls: str, key: str) -> tuple[dict | None, dict | None]:
    """PvE asked before 60: the spec's level-60 PvE weights (a healer's
    healing, a tank's mitigation), to see which items to keep for the
    endgame set while levelling; labelled as such (`bank`)."""
    w, info = weights_for(ref, cls, key, "pve", ENDGAME_LEVEL)
    if info is None:
        return w, info
    info = {**info, "bank": True,
            "note": f"{info['note']}, asked before 60: what to keep for the level-60 {key} set, not a levelling "
                    "score"}
    return w, info


def score_source(scoring: dict | None) -> dict:
    model = (scoring or {}).get("model")
    if not model:
        return dict(CREDIT)
    lo, hi = model["levels"]
    label = f"levels {lo}–{hi}" if lo != hi else f"level {lo}"
    return {**CREDIT, "model": dict(model),
            "text": f"{MODES[scoring['mode']]} weights for {label} ({model['estimate']})"}


# --- scoring (ForeverDB's formula) --------------------------------------------


def stat_weight(w: dict, k: str) -> float:
    """The weight of one point of an item stat: a "% hit" line counts as its
    rating (PCT_RATING); hit that only works with a bow, gun or crossbow
    (`rangedHit`) counts for a hunter alone (`rdps`: weights_for)."""
    if k == "rangedHit":
        return (w.get("hitRating") or 0) if "rdps" in w else 0
    if k in PCT_RATING:
        r, per = PCT_RATING[k]
        return (w.get(r) or 0) * per
    return w.get(k) or 0


# "+X Weapon Damage" (item stat 83, `wpndmg`): every physical hit does X
# more, 1/speed more DPS, so a point is worth a weapon's DPS weight over its
# speed. On a known weapon (an enchant on it: `weapon`, its item info) that is
# the weapon's own hand and speed, the conversion a weapon's DPS gets in
# score_with: a two-hander's +9 at 3.6 s is 2.5 DPS, the main hand's weight.
# Not knowing the weapon (an item's own stat), ForeverDB has no weight for it
# and this is the Forever Leveling BiS addon's rule (v1.9.0 Weights.lua
# WeaponDamageWeight) on the weights this server exports to it
# (wowstats.gearexport): each hand's DPS weight, the main hand's and the off
# hand's (half of it, OFFHAND_DPS), over 2.4 s, plus the ranged DPS weight
# over 2.8 s, never a wand's (magic damage). That rule assumes two weapons:
# on a two-hander it counts about twice what the hits add.
WEAPON_DAMAGE_SPEED, WEAPON_DAMAGE_RANGED_SPEED = 2.4, 2.8


def weapon_damage_weight(w: dict, weapon: dict | None = None, as_offhand: bool = False) -> float:
    """The weight of +1 Weapon Damage with these weights: on `weapon` (an item info with its speed in ms) its
    hand's DPS weight over its speed, a wand's 0; without one the addon's rule (see above)."""
    if weapon and weapon.get("speed"):
        sec = weapon["speed"] / 1000
        if weapon.get("class") == 2 and weapon.get("subclass") == WAND_SUBCLASS:
            return 0.0
        if weapon.get("inv") in RANGED_INV:
            return (w.get("rdps") or 0) / sec
        if weapon.get("inv") in MELEE_INV:
            hand = w.get("ohdps", (w.get("dps") or 0) * OFFHAND_DPS) if as_offhand else (w.get("dps") or 0)
            return hand / sec
    return (((w.get("dps") or 0) + w.get("ohdps", (w.get("dps") or 0) * OFFHAND_DPS)) / WEAPON_DAMAGE_SPEED
            + (w.get("rdps") or 0) / WEAPON_DAMAGE_RANGED_SPEED)


def score_with(info: dict, w: dict, as_offhand: bool = False, *, standalone: bool = True,
               weapon: dict | None = None) -> float:
    """Score each stat with the selected profile. Weapon DPS on the
    weapons the weights say (ranged for hunters, `rdps`; melee for the
    rest, `dps`), an off-hand weapon's at half; a wand's DPS times the wand
    weight. "+X damage and healing" (spell power equal to healing in the
    item table) is one stat, `dmgheal`; school damage counts on top, never
    capped. "+X Weapon Damage" by weapon_damage_weight (on `weapon`, the
    item an enchant goes on, when known). An equip effect
    that works only in some areas or against one creature type counts as
    the Forever Leveling BiS addon counts it, already in the item's stats
    (tools/game_items/export.py condition_share; the item names the
    condition: `conditional`). A standalone item ranking uses the archived
    set share. Outfit comparisons price the thresholds separately. A shield's own block
    value is in its blockValue (tools/game_items/export.py, Classic Era's
    shieldblockregular table). A proc or on-use effect counts as the stats
    wowstats.itemeffects.value gives for the spec (w["_spec"]) and hand,
    with the character's fights (w["_fights"]) and level (w["_level"])
    where it needs them, times
    the same weights."""
    st = info["stats"]
    sp, heal = st.get("sp") or 0, st.get("heal") or 0
    s = 0.0
    for k, v in st.items():
        if k == "dps":
            if info.get("class") == 2 and info.get("subclass") == WAND_SUBCLASS:
                s += (w.get("wand") or 0) * v
            elif info["inv"] in RANGED_INV:
                s += (w.get("rdps") or 0) * v
            elif info["inv"] in MELEE_INV:
                s += (w.get("ohdps", (w.get("dps") or 0) * OFFHAND_DPS) if as_offhand else (w.get("dps") or 0)) * v
        elif k in ("sp", "heal") and sp == heal:
            continue
        elif k == "wpndmg":
            s += weapon_damage_weight(w, weapon, as_offhand) * v
        else:
            s += stat_weight(w, k) * v
    if sp and sp == heal:
        s += (w.get("dmgheal") or 0) * sp
    if standalone:  # standalone item ladders use the archived per-piece estimate
        for k, v in (info.get("set") or {}).items():
            s += (w.get(k) or 0) * v
    if info.get("effect"):
        v = itemeffects.value(info["effect"], w.get("_spec"), as_offhand, w.get("_fights"), w.get("_level"))
        for k, x in v["stats"].items():
            s += stat_weight(w, k) * x
    return s


def _export(cls: str, key: str, mode: str, level: int | None = None) -> dict | None:
    from wowstats import gearexport

    try:
        return gearexport.export(cls, key, mode, level=level)
    except gearexport.ExportError:
        return None


def available_level(info: dict) -> int:
    """ForeverDB's level an item counts from: its required level, else its
    item level minus 5 (no item asks for more than the content it drops in).
    Required level 1 is no requirement: Forever's own items say 1 where
    Classic's say 0 (Marshdweller's Pants, item level 55: ForeverDB lists it
    from 50)."""
    if (info.get("req") or 0) > 1:
        return int(info["req"])
    return max(1, int(info.get("ilvl") or 0) - NO_REQ_BELOW) if info.get("ilvl") else 1


def share_pct(target: float, cur: float) -> int:
    """The badge's number: the share of the best, floored, as the Forever
    Leveling BiS addon prints it (v1.9.0 UI.lua "%d%% of the best",
    math.floor(ratio * 100)), so it always agrees with its colour
    (bis_tier): 96.6% is "96%", never a purple "97%". 100 only for the
    best itself."""
    if target <= 0:
        return 0
    if cur >= target - EPS:
        return 100
    return min(99, math.floor(round(cur / target * 100, 6)))


def behind_pct(best: float, alt: float) -> int:
    """ForeverDB's "-N% vs best": 0 when as good, else at least 1."""
    if best <= 0 or alt >= best - EPS:
        return 0
    return max(1, math.floor((best - alt) / best * 100 + 0.5))


def usability(ref: Reference, info: dict, cls: str, level: int, who: Who | None = None, *,
              owned: bool = False) -> tuple[bool, str | None, int]:
    """Gear.lua usability -> usable, reason, the level it counts from
    (available_level: ForeverDB's rule). Without the client's weapon skills,
    every weapon the class can train counts (knowsWeaponSkill's own
    fallback); Dual Wield from the level the class trains it. With a
    character, also require its faction and profession rank. Class-level
    spec fit considers every item the class can wear."""
    g = ref.gear
    prof = (g.get("PROFICIENCY") or {}).get(cls)
    meta = (g.get("CLASSES") or {}).get(cls)
    # A recorded acquisition settles when the item was available. Only its
    # actual equip and proficiency requirements still apply.
    min_level = max(1, int(info.get("req") or 0)) if owned else available_level(info)
    if info.get("quest_supply"):
        return False, "quest supply", min_level
    if who is not None:
        if info.get("side") and info["side"] != who.side:
            return False, "faction", min_level
        skill = info.get("required_skill")
        if skill and who.skill_ranks.get(skill, 0) < max(1, info.get("required_skill_rank") or 0):
            return False, "skill", min_level
    if not (prof and meta):
        return True, None, min_level
    allow = info.get("allow") or 0
    if allow > 0 and (allow // meta["bit"]) % 2 != 1:
        return False, "class", min_level
    sub, inv = info.get("subclass"), info["inv"]
    if info["class"] == 4 and sub is not None and inv not in ANY_ARMOR_INV:
        if 1 <= sub <= 4:
            if sub > prof["armor"]:
                if not (prof.get("armorAt40") and sub <= prof["armorAt40"]):
                    return False, "armor", min_level
                min_level = max(min_level, 40)
        elif sub == 6:
            if not prof.get("shield"):
                return False, "armor", min_level
        elif sub in (7, 8, 9) and prof.get("relic") != sub:
            return False, "armor", min_level
    elif info["class"] == 2 and sub is not None:
        if sub == 20:
            return False, "weapon", min_level
        if sub == 14:
            return False, None, min_level
        if str(sub) not in (prof.get("weapons") or {}):
            return False, "weapon", min_level
        if inv == 22 and not can_dual_wield(prof, level):
            return False, "dualwield", min_level
    return True, None, min_level


def can_dual_wield(prof: dict | None, level: int) -> bool:
    """Gear.lua canDualWield, without the spell book."""
    return bool(prof and prof.get("dualWield") and level >= prof["dualWield"])
