"""What each of the 27 specs is to the levelling model, in one place
(docs/level-weights.md, "Every class"): its family, its resource, its pet,
the build it levels in, and whether the model covers it yet.

A spec the model covers is "modelled": data/level-weights.json holds its
brackets and wowstats.gear's Leveling mode reads them. Every other spec is
"not modelled yet: ForeverDB table": the file says so and the scorer keeps
ForeverDB's Leveling weights for it, so a partial roll-out reads as one.

Healer and tank specs level in a damage build of their class: solo questing
is the levelling the model prices (kills per hour), and the class guides
level them that way (Warcraft Tavern's priest, paladin, druid, shaman and
warrior levelling guides: Shadow, Retribution, Feral cat, Enhancement, Arms).
`build` names the spec whose rotation and talents the model uses for them;
their gear weights then come from that build's fights.

To model a spec: its generator inputs (tools/level_weights/export.py
SUPPLIES: spells, talents, tree), its model hooks (wowstats.levelmodel
HOOKS: resource, rotation, fillers, the talents that change the shared
formulas), then its status here becomes modelled by the build itself.
"""

from __future__ import annotations

MODELLED = "modelled"
NOT_YET = "not modelled yet: ForeverDB table"
# Computed and stored, not read by the scorer until the owner has seen the tables.
COMPUTED = "computed, not wired: ForeverDB table"
WIRED = {"PRIEST/shadow"}


def _s(family: str, resource: str, pet: bool = False, build: str | None = None, why: str = "") -> dict:
    d = {"family": family, "resource": resource, "pet": pet}
    if build:
        d.update({"build": build, "why": why})
    return d


_HEAL = "a healer levels in its class's damage build: solo kills are what the model prices"
_TANK = "a tank levels in its class's damage build: solo kills are what the model prices"

DECLARED = {
    "PRIEST/shadow": _s("caster", "mana"),
    "PRIEST/discipline": _s("caster", "mana", build="PRIEST/shadow", why=_HEAL),
    "PRIEST/holy": _s("caster", "mana", build="PRIEST/shadow", why=_HEAL),
    "MAGE/arcane": _s("caster", "mana"),
    "MAGE/fire": _s("caster", "mana"),
    "MAGE/frost": _s("caster", "mana"),
    "WARLOCK/affliction": _s("caster", "mana", pet=True),
    "WARLOCK/demonology": _s("caster", "mana", pet=True),
    "WARLOCK/destruction": _s("caster", "mana", pet=True),
    "SHAMAN/elemental": _s("caster", "mana"),
    "SHAMAN/enhancement": _s("mana melee", "mana"),
    "SHAMAN/restoration": _s("mana melee", "mana", build="SHAMAN/enhancement", why=_HEAL),
    "PALADIN/retribution": _s("mana melee", "mana"),
    "PALADIN/holy": _s("mana melee", "mana", build="PALADIN/retribution", why=_HEAL),
    "PALADIN/protection": _s("mana melee", "mana", build="PALADIN/retribution", why=_TANK),
    "DRUID/balance": _s("caster", "mana"),
    "DRUID/feral": _s("energy melee", "energy",
                      why="levels in cat form (energy); bear form (rage) for the pulls that need it"),
    "DRUID/restoration": _s("energy melee", "energy", build="DRUID/feral", why=_HEAL),
    "WARRIOR/arms": _s("rage melee", "rage"),
    "WARRIOR/fury": _s("rage melee", "rage"),
    "WARRIOR/protection": _s("rage melee", "rage", build="WARRIOR/arms", why=_TANK),
    "ROGUE/assassination": _s("energy melee", "energy"),
    "ROGUE/combat": _s("energy melee", "energy"),
    "ROGUE/subtlety": _s("energy melee", "energy"),
    "HUNTER/beastmastery": _s("hunter", "mana", pet=True),
    "HUNTER/marksmanship": _s("hunter", "mana", pet=True),
    "HUNTER/survival": _s("hunter", "mana", pet=True),
}
