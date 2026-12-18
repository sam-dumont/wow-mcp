"""What an item's proc or on-use effect adds to its gear score.

Two sources, both prepared before any request (data/item-effects.json,
tools/item_effects/export.py):

- measured: WoWSims Forever's DPS with the item minus with an effectless
  twin, over the spec's DPS per point of attack power or spell damage, at
  level 60, per hand. The score is that many points of the stat times the
  spec's own weight for it. The level-60 value is used at every level: the
  simulator has no lower level (core.CharacterLevel is 60).
- facts: the client tables' amounts, durations, cooldowns and proc
  chances, priced with the arithmetic below. Three kinds need nothing
  from the character (stat buffs on use, mana on use); the rest need its
  own fights from the combat log (`measures`: the prepared build's
  fight_measures row). Without them the effect is not counted: null, never
  0, never a made-up default.

An effect is counted once: where the simulator has a value for the spec
and hand, that value stands alone for everything it covers (offensive
stats, mana); only the defensive stats (stamina, armour, dodge, parry,
block) come from the facts on top, since a DPS sim gives them 0.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from pathlib import Path

from wow_forever_coach import levelweights, manacut

log = logging.getLogger(__name__)

_HERE = Path(__file__).resolve().parent


def files(here: Path = _HERE) -> tuple[Path, Path]:
    """Where the file is looked for, `here` being this module's folder: the
    installed package's own (pyproject force-include puts it at
    wow_forever_coach/data/), then a source checkout's data/."""
    return here / "data" / "item-effects.json", here.parent / "data" / "item-effects.json"


FILES = files()
SCHEMA = 1
DEFENSIVE = {"sta", "armor", "dodgeRating", "parryRating", "blockRating", "defense", "blockValue"}
CLASSIC_HEALTH_PER_STA = 10  # Wowpedia "Stamina": "each point of Stamina grants 10 health"


def health_per_sta() -> float:
    """Health a point of stamina gives, from the levelling weights' ruleset
    (data/level-weights-judgments.json `ruleset`, 15 since Forever's 1 December
    2026 patch), Classic's 10 when the install has no weights file: health an
    effect gives or saves each pull is worth health / this in stamina."""
    rs = ((levelweights.data() or {}).get("shared") or {}).get("ruleset") or {}
    return (rs.get("health_per_stamina") or {}).get("value", CLASSIC_HEALTH_PER_STA)
NEEDS_LOG = "needs your combat log"

_LOCK = threading.Lock()
_DATA: list = []


def data() -> dict | None:
    """data/item-effects.json, read once (None when the install has none)."""
    with _LOCK:
        if not _DATA:
            got = None
            for p in FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == SCHEMA and d.get("items"):
                    got = d
                    break
            if got is None:  # said once: every proc and on-use effect then counts 0, as before the file
                log.warning("item effects: no usable %s (looked in %s); proc and on-use effects not counted",
                            FILES[0].name, ", ".join(str(p.parent) for p in FILES))
            _DATA.append(got)
        return _DATA[0]


def for_items() -> dict[str, dict]:
    """item id -> what the scorer reads: {"m": {spec: {"stat", "main", "off"}}, "facts", "not_counted",
    "use": an on-use effect}."""
    d = data()
    if not d:
        return {}
    stat = {s: v["stat"] for s, v in (d.get("specs") or {}).items()}
    out = {}
    for iid, e in d["items"].items():
        m = {spec: {"stat": stat[spec], **{h: x["value"] for h, x in hands.items()}}
             for spec, hands in (e.get("measured") or {}).items() if spec in stat}
        kinds = e.get("effects") or []
        use = any(k.get("kind") == "use" for k in kinds)
        # every effect a charged on-use one: the simulator's value is that use every cooldown
        charged = min(k["charges"] for k in kinds) if kinds and all(
            k.get("kind") == "use" and k.get("charges") for k in kinds) else 0
        out[iid] = {k: v for k, v in (("m", m), ("facts", e.get("facts")), ("not_counted", e.get("not_counted")),
                                      ("use", use), ("charges", charged)) if v}
    return out


# --- the character's own fights ---------------------------------------------------------------------


def measures(cp) -> dict | None:
    """What the damage-taken effects need: the prepared build's fight_measures
    row, read through the semantic layer (its fight_measures model) on the
    character's copy `cp` (wow_forever_coach.analysis.copies; None: no events): the
    fights at its newest level with any. None without the combat log. A read
    that fails raises: the caller says why."""
    if cp is None:
        return None
    got = cp.rows({"metrics": [f"effect_{k}" for k in MEASURES], "group_by": ["level"]})
    if not got or not got[0].get("effect_fights"):
        return None
    out = {"level": got[0]["level"], **{k: got[0][f"effect_{k}"] for k in MEASURES}}
    # The player's casts at that level, a second of fight: what a cost cut on every spell saves
    # (wow_forever_coach.manacut).
    secs = (out["fights"] or 0) * (out["fight_s"] or 0)
    casts = cp.rows({"metrics": ["spell_casts"], "group_by": ["fight_spell_id"],
                     "where": [{"dimension": "level", "op": "=", "value": out["level"]},
                               {"dimension": "damage_by", "op": "=", "value": "player"}]}) if secs else []
    out["cast_rates"] = {int(r["fight_spell_id"]): round(r["spell_casts"] / secs, 4) for r in casts
                         if r.get("fight_spell_id") and r.get("spell_casts")}
    return out


MEASURES = ("fights", "fight_s", "cycle_s", "melee_hits", "melee_hits_per_s", "damage_per_hit")


def sample(fights: dict) -> str:
    """The note's words for the fights a value rests on."""
    n = fights["fights"]
    return f"{n} fight{'s' if n != 1 else ''} at level {fights['level']}"


# --- the arithmetic ---------------------------------------------------------------------------------


def uptime(duration_s: float, cooldown_s: float) -> float:
    """Share of the time an on-use buff is up when used on cooldown: duration / cooldown, at most 1."""
    return min(1.0, duration_s / cooldown_s) if cooldown_s else 0.0


def mana_mp5(mana: float, cooldown_s: float) -> float:
    """Mana on use as mana per 5 seconds: mana x 5 / cooldown. A "next spell costs less" item's
    mana is the whole cut, assuming the next spell costs at least that much; a cut on every spell
    for a while is what its casts save (cost_cut)."""
    return mana * 5 / cooldown_s if cooldown_s else 0.0


def uses_per_pull(cooldown_s: float, fight_s: float, cycle_s: float) -> float:
    """Uses of an on-use item per pull: once a pull when the cooldown is back by the next one
    (else pull length / cooldown), plus a use for each full cooldown inside the fight."""
    return min(1.0, cycle_s / cooldown_s) + math.floor(fight_s / cooldown_s)


def cost_cut(x: dict, spec: str | None, level: int | None, fights: dict | None) -> tuple[float, str] | None:
    """A cost cut on every spell of its window (the client's aura has no charge limit,
    `aura_charges` 0): the mana its casts save (wow_forever_coach.manacut), None for any other mana on use
    and for a "next spell" cut, which keeps the whole cut on one spell."""
    if x.get("how") != "cost cut" or x.get("aura_charges") != 0 or not x.get("cut"):
        return None
    return manacut.saved(x, spec, level, fights)


def proc_rate(chance: float, hits_per_s: float, icd_s: float) -> float:
    """Procs a second from hits taken: a hit lands every 1/(chance x hits a second) on average,
    then the internal cooldown blocks it (a renewal process: one proc every wait + cooldown)."""
    if chance <= 0 or hits_per_s <= 0:
        return 0.0
    return 1 / (1 / (chance * hits_per_s) + icd_s)


def spent(charges: int) -> str:
    """Why a charged on-use effect is no part of a lasting score."""
    return (f"{charges} charge{'s' if charges != 1 else ''}: {charges} use{'s' if charges != 1 else ''} "
            "in the item's life, not a cooldown")


def _hand(spec_m: dict | None, as_offhand: bool) -> float | None:
    if not spec_m:
        return None
    return spec_m.get("off") if as_offhand else spec_m.get("main")


def value(eff: dict | None, spec: str | None, as_offhand: bool, fights: dict | None,
          level: int | None = None) -> dict | None:
    """One item's effect for one spec and hand at the character's level -> {"stats": {key: points of
    the stat}, "parts": [what was counted], "missing": [why a part was not]}, or None for an item with
    no effect."""
    if not eff:
        return None
    stats: dict[str, float] = {}
    parts: list[str] = []
    missing: list[str] = []
    m = (eff.get("m") or {}).get(spec)
    measured = _hand(m, as_offhand)
    if eff.get("charges"):
        # The Manual Crowd Pummeler's haste is 3 uses in the item's life (ItemEffect.Charges), not a
        # use every 3 minutes: the simulator's 180 s fight can't tell the two apart.
        missing.append(spent(eff["charges"]))
        measured = None
    simulated = measured is not None  # the simulator values this spec's offensive stats, whatever the sign
    if measured is not None and measured < 0:
        # A loss in the simulator is never subtracted (the Forever Leveling BiS addon's table holds no
        # negative value): not counted, null. Ravager's proc is a 9 s channel with no swings there.
        missing.append("the simulator measures a loss for this spec" + (
            ": not pressing it costs nothing" if eff.get("use")
            else ""))
        measured = None
    if measured is not None:
        stats[m["stat"]] = stats.get(m["stat"], 0) + measured
        parts.append("simulated" if measured else "simulated at 0")

    def add(st: dict, share: float) -> None:
        for k, v in st.items():
            if simulated and k not in DEFENSIVE:
                continue  # the simulator counted it already
            stats[k] = stats.get(k, 0) + v * share

    for x in eff.get("facts") or []:
        t = x["type"]
        if x.get("charges"):
            missing.append(spent(x["charges"]))
        elif x.get("not_counted"):
            missing.append(x["not_counted"])
        elif t == "stat_on_use":
            add(x["stats"], uptime(x["duration_s"], x["cooldown_s"]))
            parts.append("on-use uptime")
        elif t == "mana_on_use":
            if simulated:
                continue  # the simulator's value has the mana in it already
            got = cost_cut(x, spec, level, fights)
            if got:
                stats["mp5"] = stats.get("mp5", 0) + mana_mp5(got[0], x["cooldown_s"])
                parts.append(got[1])
                continue
            stats["mp5"] = stats.get("mp5", 0) + mana_mp5(x["mana"], x["cooldown_s"])
            parts.append("mana on use, the next spell taking the whole cut" if x["how"] == "cost cut"
                         else "mana on use")
        elif t == "health_on_use":
            if not fights or not fights.get("cycle_s"):
                missing.append(NEEDS_LOG)
                continue
            per_pull = x["health"] * uses_per_pull(x["cooldown_s"], fights["fight_s"], fights["cycle_s"])
            stats["sta"] = stats.get("sta", 0) + per_pull / health_per_sta()
            parts.append(f"{x['how']} on use, from your {sample(fights)}")
        elif t == "when_struck":
            h = (fights or {}).get("melee_hits_per_s")
            if not h:
                missing.append(NEEDS_LOG)
                continue
            r = proc_rate(x["chance"], h, x["icd_s"])
            per_pull = r * fights["fight_s"]
            lands = x["lands"]
            if lands == "health":
                saved = x["health"]
            elif lands == "less damage a hit":
                hit = fights.get("damage_per_hit")
                saved = min(x["per_hit"], hit) * h * x["duration_s"] if hit else None
            elif lands == "immunity":
                hit = fights.get("damage_per_hit")
                saved = hit * h * x["duration_s"] if hit else None
            else:
                add(x["stats"], min(1.0, r * x["duration_s"]))
                parts.append(f"when struck, lower bound from melee swings in your {sample(fights)}")
                continue
            if saved is None:
                missing.append(NEEDS_LOG)
                continue
            stats["sta"] = stats.get("sta", 0) + per_pull * saved / health_per_sta()
            parts.append(f"when struck, lower bound from melee swings in your {sample(fights)}")
    if not parts and not missing:
        missing.append(eff.get("not_counted") or ("no value for this spec" if eff.get("m") else
                                                 "the simulator has no code for it"))
    return {"stats": {k: v for k, v in stats.items() if v}, "parts": parts, "missing": missing}


STAT_WORDS = {"ap": "attack power", "dmgheal": "spell damage", "sta": "stamina", "mp5": "mana every 5 s",
              "dodgeRating": "dodge rating", "armor": "armour", "agi": "agility", "str": "strength",
              "hitRating": "hit rating", "critRating": "crit rating", "heal": "healing", "sp": "spell damage"}


def note(v: dict | None, weight=None) -> str | None:
    """The item card's line for an effect: what it counts as, or why it doesn't.
    weight(stat) -> the spec's weight for it (wow_forever_coach.gear.weights.stat_weight): a
    stat the weights give nothing is no part of the score, so not shown as one."""
    if v is None:
        return None
    if not v["stats"] and v["parts"] and not v["missing"]:
        return "Proc or on-use: worth nothing for this spec (the simulator measures no gain at level 60)."
    if not v["stats"]:
        return "Proc or on-use: effect not counted (" + "; ".join(dict.fromkeys(v["missing"])) + ")."
    counted = {k: x for k, x in v["stats"].items() if weight is None or weight(k)}
    omitted = " Part not counted: " + "; ".join(dict.fromkeys(v["missing"])) + "." if v["missing"] else ""
    if not counted:
        unweighted = " and ".join(dict.fromkeys(STAT_WORDS.get(k, k) for k in v["stats"]))
        return (f"Proc or on-use: adds nothing to this spec's score under these weights (they give "
                f"{unweighted} no weight)." + omitted)
    worth = ", ".join(f"{round(x, 1):g} {STAT_WORDS.get(k, k)}"
                      for k, x in sorted(counted.items(), key=lambda kv: -kv[1]))
    how = ", ".join(dict.fromkeys("the simulator's level-60 value, used at every level" if p == "simulated" else p
                                  for p in v["parts"] if p != "simulated at 0"))
    return f"Proc or on-use: scored as {worth} ({how})." + omitted
