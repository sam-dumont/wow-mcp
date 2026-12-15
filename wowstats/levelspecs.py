"""Levelling builds for every supported spec. Tanks level in a damage build and healers use dungeon heals."""

from __future__ import annotations

MODELLED = "modelled"


def _s(family: str, resource: str, pet: bool = False, build: str | None = None, why: str = "") -> dict:
    d = {"family": family, "resource": resource, "pet": pet}
    if build:
        d["build"] = build
    if why:
        d["why"] = why
    return d


_HEAL = "dungeon healing with trained direct heals"
_TANK = "a tank levels in its class's damage build: solo kills are what the model prices"

DECLARED = {
    "PRIEST/shadow": _s("caster", "mana"),
    "PRIEST/discipline": _s("healer", "mana", why=_HEAL),
    "PRIEST/holy": _s("healer", "mana", why=_HEAL),
    "MAGE/arcane": _s("caster", "mana"),
    "MAGE/fire": _s("caster", "mana"),
    "MAGE/frost": _s("caster", "mana"),
    "WARLOCK/affliction": _s("caster", "mana", pet=True),
    "WARLOCK/demonology": _s("caster", "mana", pet=True),
    "WARLOCK/destruction": _s("caster", "mana", pet=True),
    "SHAMAN/elemental": _s("caster", "mana"),
    "SHAMAN/enhancement": _s("mana melee", "mana"),
    "SHAMAN/restoration": _s("healer", "mana", why=_HEAL),
    "PALADIN/retribution": _s("mana melee", "mana"),
    "PALADIN/holy": _s("healer", "mana", why=_HEAL),
    "PALADIN/protection": _s("mana melee", "mana", build="PALADIN/retribution", why=_TANK),
    "DRUID/balance": _s("caster", "mana"),
    "DRUID/feral": _s("energy melee", "energy",
                      why="levels in cat form (energy); bear form (rage) for the pulls that need it"),
    "DRUID/restoration": _s("healer", "mana", why=_HEAL),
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
