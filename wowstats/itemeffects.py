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
  own fights from the combat log (`measures`), read when the gear answer is
  prepared. Without them the effect is not counted: null, never 0, never a
  made-up default.

An effect is counted once: a stat the simulator values (anything but the
defensive stats) comes from the measured value when the spec has one for
the item, else from the facts; the defensive stats (stamina, armour,
dodge, parry, block) always from the facts, since a DPS sim gives them 0.
"""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent
FILES = (_HERE.parent / "data" / "item-effects.json", _HERE.parents[1] / "data" / "item-effects.json")
SCHEMA = 1
DEFENSIVE = {"sta", "armor", "dodgeRating", "parryRating", "blockRating", "defense", "blockValue"}
# A point of stamina is 10 health (Classic's rule, Wowpedia "Stamina": "each point of Stamina
# grants 10 health"), so health an effect gives or saves each pull is worth health / 10 stamina.
HEALTH_PER_STA = 10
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
        use = any(k.get("kind") == "use" for k in e.get("effects") or [])
        out[iid] = {k: v for k, v in (("m", m), ("facts", e.get("facts")), ("not_counted", e.get("not_counted")),
                                      ("use", use)) if v}
    return out


# --- the character's own fights ---------------------------------------------------------------------


def measures(run, level) -> dict | None:
    """What the damage-taken effects need, from the character's prepared copy
    (`run`: the semantic layer's run(query)): at the character's level, else
    the nearest level below with fights. fight_s: a fight's mean length;
    cycle_s: a pull's length with the gap to the next one (fight seconds
    over 1 - the pulls view's fight_down_share); hits_per_s: hits taken a
    second of fight (damage_sources' source_hits over fight_s);
    damage_per_hit. None without the combat log."""
    if run is None or not level:
        return None

    def by_level(metrics: list[str]) -> dict[int, dict]:
        got = run({"metrics": metrics, "group_by": ["level"], "where": [
            {"dimension": "level", "op": "<=", "value": int(level)}], "order_by": ["level"], "limit": 100})
        return {int(r["level"]): r for r in (dict(zip(got["columns"], x, strict=True)) for x in got["rows"])
                if r.get("level") is not None}

    fights = {lv: r for lv, r in by_level(["fights", "fight_s", "damage_taken"]).items() if r.get("fights")}
    if not fights:
        return None
    lv = max(fights)
    f = fights[lv]
    hits = (by_level(["source_hits"]).get(lv) or {}).get("source_hits")
    pulls = by_level(["fight_gap_s", "pull_fight_s"]).get(lv) or {}
    n, secs = int(f["fights"]), float(f["fight_s"] or 0)
    if not secs:
        return None
    gap, in_fight = pulls.get("fight_gap_s"), pulls.get("pull_fight_s")
    mean = secs / n
    return {"level": lv, "fights": n, "fight_s": round(mean, 2),
            "cycle_s": round(mean * (gap + in_fight) / in_fight, 2) if gap is not None and in_fight else None,
            "hits_per_s": round(hits / secs, 4) if hits else None,
            "damage_per_hit": round(f["damage_taken"] / hits, 2) if hits and f.get("damage_taken") else None}


# --- the arithmetic ---------------------------------------------------------------------------------


def uptime(duration_s: float, cooldown_s: float) -> float:
    """Share of the time an on-use buff is up when used on cooldown: duration / cooldown, at most 1."""
    return min(1.0, duration_s / cooldown_s) if cooldown_s else 0.0


def mana_mp5(mana: float, cooldown_s: float) -> float:
    """Mana on use as mana per 5 seconds: mana x 5 / cooldown. A "next spell costs less" item's
    mana is the whole cut, assuming the next spell costs at least that much."""
    return mana * 5 / cooldown_s if cooldown_s else 0.0


def uses_per_pull(cooldown_s: float, fight_s: float, cycle_s: float) -> float:
    """Uses of an on-use item per pull: once a pull when the cooldown is back by the next one
    (else pull length / cooldown), plus a use for each full cooldown inside the fight."""
    return min(1.0, cycle_s / cooldown_s) + math.floor(fight_s / cooldown_s)


def proc_rate(chance: float, hits_per_s: float, icd_s: float) -> float:
    """Procs a second from hits taken: a hit lands every 1/(chance x hits a second) on average,
    then the internal cooldown blocks it (a renewal process: one proc every wait + cooldown)."""
    if chance <= 0 or hits_per_s <= 0:
        return 0.0
    return 1 / (1 / (chance * hits_per_s) + icd_s)


def _hand(spec_m: dict | None, as_offhand: bool) -> float | None:
    if not spec_m:
        return None
    return spec_m.get("off") if as_offhand else spec_m.get("main")


def value(eff: dict | None, spec: str | None, as_offhand: bool, fights: dict | None) -> dict | None:
    """One item's effect for one spec and hand -> {"stats": {key: points of the stat}, "parts":
    [what was counted], "missing": [why a part was not]}, or None for an item with no effect."""
    if not eff:
        return None
    stats: dict[str, float] = {}
    parts: list[str] = []
    missing: list[str] = []
    m = (eff.get("m") or {}).get(spec)
    measured = _hand(m, as_offhand)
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
        if x.get("not_counted"):
            missing.append(x["not_counted"])
        elif t == "stat_on_use":
            add(x["stats"], uptime(x["duration_s"], x["cooldown_s"]))
            parts.append("on-use uptime")
        elif t == "mana_on_use":
            stats["mp5"] = stats.get("mp5", 0) + mana_mp5(x["mana"], x["cooldown_s"])
            parts.append("mana on use, the next spell taking the whole cut" if x["how"] == "cost cut"
                         else "mana on use")
        elif t == "health_on_use":
            if not fights or not fights.get("cycle_s"):
                missing.append(NEEDS_LOG)
                continue
            per_pull = x["health"] * uses_per_pull(x["cooldown_s"], fights["fight_s"], fights["cycle_s"])
            stats["sta"] = stats.get("sta", 0) + per_pull / HEALTH_PER_STA
            parts.append(f"{x['how']} on use")
        elif t == "when_struck":
            h = (fights or {}).get("hits_per_s")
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
                parts.append("when struck")
                continue
            if saved is None:
                missing.append(NEEDS_LOG)
                continue
            stats["sta"] = stats.get("sta", 0) + per_pull * saved / HEALTH_PER_STA
            parts.append("when struck")
    if not parts and not missing:
        missing.append(eff.get("not_counted") or ("no value for this spec" if eff.get("m") else
                                                 "the simulator has no code for it"))
    return {"stats": {k: v for k, v in stats.items() if v}, "parts": parts, "missing": missing}


STAT_WORDS = {"ap": "attack power", "dmgheal": "spell damage", "sta": "stamina", "mp5": "mana every 5 s",
              "dodgeRating": "dodge rating", "armor": "armour", "agi": "agility", "str": "strength",
              "hitRating": "hit rating", "critRating": "crit rating", "heal": "healing", "sp": "spell damage"}


def note(v: dict | None) -> str | None:
    """The item card's line for an effect: what it counts as, or why it doesn't."""
    if v is None:
        return None
    if not v["stats"] and v["parts"] and not v["missing"]:
        return "Proc or on-use: worth nothing for this spec (the simulator measures no gain at level 60)."
    if not v["stats"]:
        return "Proc or on-use: effect not counted (" + "; ".join(dict.fromkeys(v["missing"])) + ")."
    worth = ", ".join(f"{round(x, 1):g} {STAT_WORDS.get(k, k)}"
                      for k, x in sorted(v["stats"].items(), key=lambda kv: -kv[1]))
    how = ", ".join(dict.fromkeys("the simulator's level-60 value, used at every level" if p == "simulated" else p
                                  for p in v["parts"] if p != "simulated at 0"))
    out = f"Proc or on-use: scored as {worth} ({how})."
    if v["missing"]:
        out += " Part not counted: " + "; ".join(dict.fromkeys(v["missing"])) + "."
    return out
