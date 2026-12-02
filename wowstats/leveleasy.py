"""The easy levelling weights (variant 3 of docs/level-weights.md's
comparison): no per-spec code, no player data.

- Damage stats: WoWSims Forever's own stat weights at level 60 for the
  spec's preset (data/level-weights-sim60.json: core.StatWeights, the
  finite-difference EP over spell damage), carried to level L by the game's
  per-level tables, one line each:
  - crit (+1%) as at 60; intellect's crit part by crit per intellect at L;
  - hit (+1%) as at 60 while the miss against a same-level creature (4%)
    is above the 1% floor: it is at every level without talents;
  - school damage as at 60; wand DPS as at 60 (0 when the preset never wands).
- Mana stats, "mana is damage": one mana a second is worth what the main
  nuke at L does per mana; one spell damage is worth its coefficient over
  its cast time a second. Spirit: mana a second per point outside the
  five-second rule x the share of time outside it (OUTSIDE_5SR, stated);
  intellect: 15 mana a point, its pool spent once a kill of KILL_S seconds;
  mp5: a fifth of a mana a second.
- Stamina and armour: ForeverDB's raid table (`pve`), as it is.
"""

from __future__ import annotations

import json
from pathlib import Path

BRACKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 59)]
# The one assumption: the share of a kill's time spent outside the
# five-second rule (drinking, running, wanding). No public source; 0.5 is
# the middle of its range, and the doc gives the weights over 0 to 1.
OUTSIDE_5SR = 0.5
# A kill's whole time: Polestar's route model prior (data/route-reference.json rules.kill_s).
KILL_S = 40.0
SIM60 = Path(__file__).resolve().parent.parent / "data" / "level-weights-sim60.json"


def _nuke(src: dict, L: int) -> dict:
    """The main nuke at L: Mind Blast once trained, Smite before."""
    for fam in ("nuke", "smite"):
        have = [r for r in src["client"]["spells"].get(fam, []) if r["avail"] <= L]
        if have:
            return have[-1]
    raise ValueError(L)


def weights_at(src: dict, sim: dict, pve: dict, L: int, rules: dict, outside: float = OUTSIDE_5SR) -> dict:
    ep = sim["ep"]
    nk = _nuke(src, L)
    base = nk["base"] + nk["ppl"] * max(0, min(L, nk["max_level"] or L) - nk["base_level"])
    pen = rules["low_level_penalty"]
    coef = nk["coef"] * (max(0.0, 1 - (pen["below"] - nk["spell_level"]) * pen["per_level"])
                         if nk["spell_level"] < pen["below"] else 1.0)
    cast = max(rules["gcd_s"], nk["cast_s"])
    per_mana_s = (base / nk["mana"]) / (coef / cast)  # spell damage per (1 mana a second)
    reg = rules["regen"]
    per_int = src["sod"]["per_int"]
    miss = rules["spell_miss_same_level_pct"]
    return {"sp": 1.0, "spShadow": ep["spShadow"], "crit": ep["crit_pct"],
            "hit": ep["hit_pct"] if miss > rules["spell_miss_floor_pct"] else 0.0, "wand": ep["ranged_dps"],
            "int": per_int[str(L)] * 100 * ep["crit_pct"] + 15 / KILL_S * per_mana_s,
            "spi": reg["mana_per_spirit_s"] * outside * per_mana_s, "mp5": per_mana_s / 5,
            "sta": pve.get("sta", 0.0), "armor": pve.get("armor", 0.0)}


def brackets(src: dict, pve: dict, rules: dict, spec: str = "PRIEST/shadow", outside: float = OUTSIDE_5SR) -> list:
    sim = json.loads(SIM60.read_text(encoding="utf-8"))[spec]
    out = []
    for lo, hi in BRACKETS:
        ws = [weights_at(src, sim, pve, L, rules, outside) for L in range(lo, hi + 1)]
        m = {k: round(sum(w[k] for w in ws) / len(ws), 3) for k in ws[0]}
        out.append({"from": lo, "to": hi, "weights": {
            "sp": 1.0, "dmgheal": 1.0, "spShadow": m["spShadow"], "int": m["int"], "spi": m["spi"], "mp5": m["mp5"],
            "critRating": round(m["crit"] / 14, 4), "hitRating": round(m["hit"] / 10, 4), "armor": m["armor"],
            "sta": m["sta"], "wand": m["wand"]}})
    return out
