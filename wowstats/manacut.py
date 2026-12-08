"""What a "spells cost less" on-use effect saves: Robes of Insight's Insight
(spell 18820, aura 73: every spell's mana cost -200 for 12 s, no charge
limit) cuts every spell cast in its window, each by at most what that spell
costs. One use saves the sum over the window's casts of min(cut, the spell's
cost after the spec's own cost auras, such as Shadowform's -50% on Shadow
spells).

Which casts, best source first:

- the character's own: its casts a second of fight at its newest level with
  fights (the combat log's fight_spells, wowstats.itemeffects.measures), each
  spell at its own cost;
- else the spec's levelling rotation at its level: ROTATIONS by name where
  written down, else the spender the levelling weights model
  (data/level-weights.json inputs[spec].spender), the highest rank trained.
  Cast in priority order over the window: a cooldown waits
  (data/spell-cooldowns.json), a damage over time spell isn't cast again
  while it ticks, a channel takes its length, anything at least the global
  cooldown.

Costs, cast times, schools and the cost auras are the client's
(data/spell-costs.json, tools/class_reference/costs.py); a cost in per cent
is of the class's base mana at the level (data/level-weights.json
shared.base_mana).
"""

from __future__ import annotations

import json
import threading

GCD_S = 1.5  # client: SpellCooldowns.StartRecoveryTime 1500 on the spenders (data/level-weights.json rules.gcd_s)
# A spec's levelling rotation where the spender alone misses it, highest priority first: the damage over
# time spell kept up, the spell on a cooldown, the filler. Names as data/class-reference.json lists them.
ROTATIONS = {"PRIEST/shadow": ("Shadow Word: Pain", "Mind Blast", "Mind Flay", "Smite")}
# Cost auras a spec keeps up once it has them (data/spell-costs.json cost_mods): Shadowform is the Shadow
# tree's 31st point, up for the whole levelling session.
FORMS = {"PRIEST/shadow": ("Shadowform",)}
TALENT_FIRST_LEVEL = 10  # data/class-reference.json talent_rules.points.first_level, one point a level

_LOCK = threading.Lock()
_DATA: list = []


def data() -> dict:
    """data/spell-costs.json ({} when the install has none)."""
    with _LOCK:
        if not _DATA:
            from wowstats.classguide import _data_file

            p = _data_file("spell-costs.json")
            try:
                _DATA.append(json.loads(p.read_text(encoding="utf-8")) if p else {})
            except (OSError, ValueError):
                _DATA.append({})
        return _DATA[0]


def _class_ref(cls: str) -> dict:
    from wowstats import classguide

    return (classguide._load("ref", "class-reference.json").get("classes") or {}).get(cls) or {}


def trained(cls: str, name: str, level: int) -> int | None:
    """The highest rank of a spell the class has at a level: a trainer rank, or the talent that teaches it
    (one talent point a level from 10: a talent gated at N points is taken at 10 + N)."""
    ref = _class_ref(cls)
    best = None
    for lv, rows in (ref.get("spells") or {}).items():
        for r in rows:
            if r["name"] == name and int(lv) <= level and (best is None or int(lv) >= best[0]):
                best = (int(lv), int(r["id"]))
    t = (ref.get("talents") or {}).get(name)
    if t and t.get("spell") and TALENT_FIRST_LEVEL + (t.get("gate") or 0) <= level and best is None:
        best = (TALENT_FIRST_LEVEL + (t.get("gate") or 0), int(t["spell"]))
    return best[1] if best else None


def _base_mana(cls: str, level: int) -> float:
    from wowstats import levelweights

    return (((levelweights.data() or {}).get("shared") or {}).get("base_mana") or {}).get(cls, {}).get(
        str(level), 0.0)


def mods(spec: str, level: int) -> list[list[int]]:
    """The spec's cost auras in force at a level."""
    cls = spec.split("/")[0]
    out = []
    for name in FORMS.get(spec, ()):
        sid = trained(cls, name, level)
        out += (data().get("cost_mods") or {}).get(str(sid), []) if sid else []
    return out


def cost(sid: int, cls: str, level: int, auras: list[list[int]]) -> float | None:
    """A spell's mana cost at a level under the cost auras, None for a spell the file doesn't list."""
    s = (data().get("spells") or {}).get(str(sid))
    if not s:
        return None
    c = s["mana"] + s["pct"] * _base_mana(cls, level) / 100
    for aura, school, amount in auras:
        if s["school"] & school:
            c = c * (1 + amount / 100) if aura == 72 else c + amount
    return max(0.0, c)


def rotation(spec: str, level: int) -> list[int]:
    """The spell ids the spec casts at a level, highest priority first."""
    cls = spec.split("/")[0]
    if spec in ROTATIONS:
        return [sid for name in ROTATIONS[spec] if (sid := trained(cls, name, level))]
    from wowstats import levelweights

    spender = (((levelweights.data() or {}).get("inputs") or {}).get(spec) or {}).get("spender") or []
    ranks = [r for r in spender if r["avail"] <= level]
    return [max(ranks, key=lambda r: r["avail"])["spell"]] if ranks else []


def window_casts(ids: list[int], window_s: float) -> list[int]:
    """The casts started inside the window, casting by priority from its start."""
    from wowstats import fightmix

    cds = fightmix.cooldowns()
    spells = data().get("spells") or {}
    ready: dict[int, float] = {}
    t, out = 0.0, []
    while t < window_s:
        for sid in ids:
            s = spells.get(str(sid)) or {}
            if ready.get(sid, 0) > t + 1e-9:
                continue
            dur = max(0, s.get("dur_ms", 0)) / 1000
            took = dur if s.get("channel") else (s.get("cast_ms", 0) / 1000)
            took = max(took, GCD_S)
            dot = 0.0 if s.get("channel") or s.get("cast_ms") else dur  # an instant with a duration ticks on
            ready[sid] = t + max(cds.get(sid) or 0.0, dot)
            out.append(sid)
            t += took
            break
        else:
            t = min(ready.values()) if ready else window_s
    return out


def saved(fact: dict, spec: str | None, level: int | None, fights: dict | None) -> tuple[float, str] | None:
    """Mana one use saves -> (mana, how), None when neither the character's casts nor a rotation
    for its spec and level can price it."""
    if not spec or not data():
        return None
    cls = spec.split("/")[0]
    cut, window, schools = fact["cut"], fact["duration_s"], fact.get("schools") or 127
    rates = (fights or {}).get("cast_rates") or {}
    lv = level or (fights or {}).get("level")
    if not lv:
        return None
    auras = mods(spec, lv)

    def part(sid: int) -> float:
        c = cost(sid, cls, lv, auras)
        s = (data().get("spells") or {}).get(str(sid)) or {}
        return min(cut, c) if c and s.get("school", 0) & schools else 0.0

    if rates:
        mana = window * sum(r * part(int(sid)) for sid, r in rates.items())
        from wowstats.itemeffects import sample

        return mana, f"your casts in {sample(fights)}, each spell's cost cut for {window:g} s"
    casts = window_casts(rotation(spec, lv), window)
    if not casts:
        return None
    return sum(part(sid) for sid in casts), f"the spec's level-{lv} rotation, each spell's cost cut for {window:g} s"
