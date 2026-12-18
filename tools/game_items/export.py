"""Writes data/game-items.json: every weapon and armour piece as World of
Warcraft: Forever's own client tables describe it, for the gear advice
(wow_forever_coach.gear: the score, who can wear it, from what level).

The client keeps an item in two places, and this reads both:

- Its files: Forever's ItemSparse and Item tables as wago.tools exports them
  (its CSV downloads, which its robots.txt allows), at the build named in
  the file (`--build`, Forever's latest by default: tools/kb/watch.py moves
  the pin).
- Its hotfix cache: the items Forever changed or added since the files were
  built reach the client as hotfixes (encrypted in the files, so wago.tools
  can't read them) and land in `_forever_/Cache/ADB/<locale>/DBCache.bin`.
  `--dbcache` reads one, read-only, with the shipper's own parser
  (shipper/wow_stats.py) for ItemSparse and Item. ItemLimitCategory supplies
  the one-per-pair rules for rings and trinkets. A hotfix row wins over the file's. The cache's build must be
  the files' build. Without it, about half of Forever's changed items keep
  their old numbers, so the file records how many rows came from it.
- An item neither has (680 of Polestar's 10,621, none with a known source)
  takes the Classic Era client's numbers (`--era`), as Polestar's item table
  did, marked `"from": "era"`.

The numbers are the tooltip's, computed the client's way, and checked
against ForeverDB.net's (tests/test_gear_foreverdb.py: 6,441 of 6,444 of its
ladder items equal):

- a stat = its allocation (StatPercentEditor) x the item level's budget
  (RandPropPoints: Epic for epics, Superior for rares, Good below; the slot's
  column) / 10000, rounded half away from zero; stat 50 is bonus armour;
- weapon damage from the ItemDamage table of its kind (one-hand, two-hand,
  caster versions, ranged, thrown, wand) at its item level and quality, the
  spread from DmgVariance; DPS = (min + max) / 2 / speed;
- armour = ItemArmorTotal (item level, material) x ArmorLocation (slot) x
  ItemArmorQuality, or ItemArmorShield for a shield, plus bonus armour;
- "% hit", "% crit" and attack power on an equip spell (ItemEffect,
  SpellEffect) as ForeverDB scores them: hit 10 and crit 14 rating a
  percent, the first spell's attack power (a creature-type one too); a hit
  that only works with a bow, gun or crossbow (SpellEquippedItems) is
  `rangedHit`, which only a hunter's score counts;
- spell damage and healing on an equip spell (an aura raising spell damage,
  13, or healing, 135): all magic schools at once is `sp` (and `heal`, the
  same number, when the spell raises both: "+X damage and healing"), one
  school is `spShadow`, `spFire`... Like attack power, the first equip
  spell that carries a line counts: Forever's "doubled in Marsh and Swamp
  areas" is a second spell of the same kind (Briarwood Reed, Cleansed
  Vilebranch Icon). An equip aura of that kind with no stat key (a few
  schools but not all) is left out and counted in `source.equip_not_scored`;
- "+X Weapon Damage" (item stat 83) as `wpndmg`;
- an equip spell that works only under a condition (SpellCastingRequirements'
  areas, an attack power aura against one creature type): counted as the
  Forever Leveling BiS addon counts it (condition_share: against a creature
  type nothing, in Forest and Grassland areas half, in other areas in full)
  when the item has no always-on line of that kind, the condition and the
  game's number kept in the item's `conditional` list (owner, 2026-12-02); on
  top of an always-on line, left out and counted in `source.equip_not_scored`;
- a caster weapon's spell power, which Forever adds in the game from the
  item's own flags (ItemSparse Flags_4): 0x200 gives "+X damage and
  healing" of twice the item's stat budget (RandPropPoints, first column),
  0x400 a healing weapon's "healing by up to H and damage by up to D", D
  1.25 times that budget and H 3.76 times it, both rounded down
  (wow_forever_coach.itemfacts.caster_power, shared with the hotfix facts). Measured
  on the item lists that show it (Wowhead Forever tooltips, the Forever
  Leveling BiS addon's list, 2026-12-01): 134 of 134 spell power weapons
  and 41 of 41 healing weapons exact. A caster weapon (Flags_4 0x100) keeps
  2/3 of the ItemDamage table's damage one-handed, 0.7436 two-handed
  (wow_forever_coach.itemfacts.caster_damage). Each such entry names the
  added stats in `spell_power`, so a test can take them off again.

Set bonuses are in their own file, from the same client tables and hotfix
cache (tools/game_items/sets.py, data/item-sets.json); ForeverDB's set data
only fills a piece the client has no set for.

Game data (c) Blizzard Entertainment, used as facts. Stdlib only, the same
bytes for the same inputs:

    uv run python tools/game_items/export.py \\
        --dbcache "/Applications/World of Warcraft/_forever_/Cache/ADB/enUS/DBCache.bin"
    uv run python tools/game_items/export.py --check    # offline: the committed file
"""

from __future__ import annotations

import argparse
import collections
import csv
import io
import json
import math
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "game-items.json"
ERA_BUILD = "1.15.9.70576"  # Classic Era's build the fallback rows come from
FILE_TABLES = ("ItemSparse", "Item", "RandPropPoints", "ItemDamageOneHand", "ItemDamageOneHandCaster",
               "ItemDamageTwoHand", "ItemDamageTwoHandCaster", "ItemDamageRanged", "ItemDamageThrown",
               "ItemDamageWand", "ItemArmorTotal", "ArmorLocation", "ItemArmorQuality", "ItemArmorShield",
               "ItemEffect", "ItemXItemEffect", "SpellEffect", "SpellEquippedItems", "ItemLimitCategory",
               "SpellCastingRequirements", "SpellAuraRestrictions", "Spell")
HOTFIX_LIMIT_CATEGORY = 0x7BBA1EB1
# Equip spells changed by hotfix: WoWDBDefs' table hashes and Forever 1.60
# layouts (ItemXItemEffect 96F083AD, ItemEffect 4CA77678, SpellEffect
# 5362E3D4; the record id is the row's id, the relation comes last).
HOTFIX_EFFECT_TABLES = {
    0x00CB674F: ("ItemXItemEffect", "<ii", ("ItemEffectID", "ItemID")),
    0x4002A5B1: ("ItemEffect", "<BBhiiHiHi", ("LegacySlotIndex", "TriggerType", "Charges", "CoolDownMSec",
                                             "CategoryCoolDownMSec", "SpellCategoryID", "SpellID",
                                             "ChrSpecializationID", "PlayerConditionID")),
    0xF04238A5: ("SpellEffect", "<hhiIfiiffiiifffifffffffii2i2I4i2hi",
                 ("EffectAura", "DifficultyID", "EffectIndex", "Effect", "EffectAmplitude", "EffectAttributes",
                  "EffectAuraPeriod", "EffectBonusCoefficient", "EffectChainAmplitude", "EffectChainTargets",
                  "EffectItemType", "EffectMechanic", "EffectPointsPerResource", "EffectPos_facing",
                  "EffectRealPointsPerLevel", "EffectTriggerSpell", "BonusCoefficientFromAP", "PvpMultiplier",
                  "Coefficient", "Variance", "ResourceCoefficient", "GroupSizeBasePointsCoefficient",
                  "EffectBasePointsF", "ScalingClass", "Node__Field_12_0_0_63534_001", "EffectMiscValue_0",
                  "EffectMiscValue_1", "EffectRadiusIndex_0", "EffectRadiusIndex_1", "EffectSpellClassMask_0",
                  "EffectSpellClassMask_1", "EffectSpellClassMask_2", "EffectSpellClassMask_3", "ImplicitTarget_0",
                  "ImplicitTarget_1", "SpellID")),
    # What a spell needs to apply (conditions()): Forever 1.60's layouts,
    # checked on the cache's own rows against the file's (2026-12-01).
    0x61025756: ("SpellCastingRequirements", "<iiHiHBH",
                 ("SpellID", "FacingCasterFlags", "MinFactionID", "MinReputation", "RequiredAreasID",
                  "RequiredAuraVision", "RequiresSpellFocus")),
    0xBA978F4E: ("SpellAuraRestrictions", "<h4i4i4hi",
                 ("DifficultyID", "CasterAuraState", "TargetAuraState", "ExcludeCasterAuraState",
                  "ExcludeTargetAuraState", "CasterAuraSpell", "TargetAuraSpell", "ExcludeCasterAuraSpell",
                  "ExcludeTargetAuraSpell", "CasterAuraType", "TargetAuraType", "ExcludeCasterAuraType",
                  "ExcludeTargetAuraType", "SpellID")),
}
HOTFIX_REMOVED = 2
# Spell damage and healing auras (SpellEffect EffectAura) and their school
# mask (EffectMiscValue_0): 126 is the six magic schools, 127 with physical.
AURA_DAMAGE, AURA_HEALING = 13, 135
# Other equip auras: attack power (99), against a creature type (102 melee,
# 131 ranged: left out, counted), a skill (30: counted), mana per 5 seconds
# (85, misc 0) and spell penetration (123 on the magic schools, negative).
AURA_ATTACK_POWER, AURA_VERSUS_CREATURE, AURA_SKILL = 99, (102, 131), 30
AURA_POWER_REGEN, AURA_TARGET_RESISTANCE = 85, 123
ALL_MAGIC = 126
ERA_TABLES = ("ItemSparse", "Item", "ItemEffect", "SpellEffect", "SpellCastingRequirements", "SpellAuraRestrictions",
              "Spell")
# Weapons and armour the gear advice can score: wearable slots, no shirts,
# tabards, bags, ammo or quivers (wow_forever_coach.gear SLOTS_OF).
GEAR_INV = {1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 20, 21, 22, 23, 25, 26, 28}
# ForeverDB's stat ids -> the gear advice's stat keys (tests/test_gear_foreverdb.py NAMES).
STAT_KEYS = {3: "agi", 4: "str", 5: "int", 6: "spi", 7: "sta", 12: "defense", 13: "dodgeRating",
             14: "parryRating", 15: "blockRating", 31: "hitRating", 32: "critRating", 36: "haste",
             37: "expertise", 38: "ap", 39: "rap", 41: "heal", 42: "sp", 43: "mp5", 46: "hp5", 47: "spellPen",
             48: "blockValue", 84: "spHoly", 85: "spFire", 86: "spNature", 87: "spFrost", 88: "spShadow",
             83: "wpndmg", 89: "spArcane"}
DMGHEAL, BONUS_ARMOR = 45, 50
# The budget column of an inventory type (wow_forever_coach.itemfacts.SLOT_GROUP).
SLOT_GROUP = {1: 0, 4: 0, 5: 0, 7: 0, 17: 0, 20: 0, 3: 1, 6: 1, 8: 1, 10: 1, 12: 1, 2: 2, 9: 2, 11: 2, 14: 2, 16: 2,
              23: 2, 13: 3, 21: 3, 22: 3, 15: 4, 25: 4, 26: 4, 28: 4}
CASTER_WEAPON = 0x200  # ItemSparse Flags_1
MATERIAL = {1: ("Cloth", "Clothmodifier"), 2: ("Leather", "Leathermodifier"), 3: ("Mail", "Chainmodifier"),
            4: ("Plate", "Platemodifier")}
ALL_CLASSES = 1 | 2 | 4 | 8 | 16 | 64 | 128 | 256 | 1024
SCHOOLS = {2: "spHoly", 4: "spFire", 8: "spNature", 16: "spFrost", 32: "spShadow", 64: "spArcane"}
PRIMARY = {0: "str", 1: "agi", 2: "sta", 3: "int", 4: "spi"}
# The five items the owner named (2026-11-24), as ForeverDB.net shows them:
# --check holds the file to them. A caster weapon's DPS is the game's
# (Wowhead Forever, 2026-12-01): ForeverDB.net shows the ItemDamage table's
# before the caster cut (Staff of the Shade 22.3077, Spine 27.7778).
CHECKS = {
    "2549": {"name": "Staff of the Shade", "stats": {"sta": 15, "spShadow": 37, "dps": 16.5385}},
    "9381": {"name": "Earthen Rod", "stats": {"heal": 9, "sp": 3, "dps": 35.5882}},
    "286989": {"name": "Violet Sorcerer's Wraps", "stats": {"int": 9, "hitRating": 10, "armor": 31}},
    "273040": {"name": "Spine of the Devourer", "stats": {"sta": 14, "spellPen": 3, "sp": 36, "dps": 20.6944}},
    "7001": {"name": "Gravestone Scepter", "stats": {"spi": 3, "spShadow": 6, "dps": 29.0}},
    # Spell power the item table leaves out, as the game's tooltip shows it
    # (Wowhead Forever, 2026-12-01): a caster weapon's, an equip spell's.
    "873": {"name": "Staff of Jordan", "stats": {"sp": 60, "heal": 60, "int": 20, "spi": 10, "hitRating": 15}},
    "274998": {"name": "Shadowlight Athame", "stats": {"sp": 52, "heal": 52, "int": 5, "sta": 9}},
    "7721": {"name": "Hand of Righteousness", "stats": {"sp": 31, "heal": 94, "sta": 7, "spi": 8}},
    "270276": {"name": "Cleansed Vilebranch Icon", "stats": {"sp": 8, "heal": 8, "critRating": 7}},
}


def i(v) -> int:
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def half_up(x: float) -> int:
    """Rounded half away from zero (a -3.5 Spirit shows -4)."""
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def wago(table: str, build: str) -> list[dict]:
    from wow_forever_coach.upstream import WAGO_URL, fetch_patiently, table_url

    body = fetch_patiently(table_url(WAGO_URL, table, build), timeout=180)
    if not body:
        raise SystemExit(f"wago.tools has no {table} for {build}")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    if not rows:
        raise SystemExit(f"wago.tools has no {table} rows for {build}")
    return rows


def flat(row: dict) -> dict:
    """A hotfix row (lists for arrays) in the CSV's shape (Name_0, Name_1...)."""
    out = {}
    for k, v in row.items():
        if isinstance(v, list):
            out.update({f"{k}_{n}": x for n, x in enumerate(v)})
        else:
            out[k] = v
    return out


def limit_category(data: bytes) -> dict | None:
    """Forever ItemLimitCategory (WoWDBDefs layout B0A784BD). Skip the localized name."""
    _, separator, fields = data.partition(b"\0")
    if separator and len(fields) == 5:
        quantity, flags = struct.unpack("<BI", fields)
        return {"Quantity": quantity, "Flags": flags}
    return None


def hotfix_rows(path: Path) -> tuple[int, dict, dict, dict]:
    """Build and ItemSparse, Item and ItemLimitCategory rows of a DBCache.bin, each record's
    newest valid row (the shipper's own rule: a pushed hotfix beats a row the
    client asked for)."""
    sys.path.insert(0, str(ROOT / "shipper"))
    import wow_stats as ws

    data = path.read_bytes()
    if data[:4] != b"XFTH":
        raise SystemExit(f"{path}: not a hotfix cache")
    version, build = struct.unpack_from("<II", data, 4)
    pos = ws.HOTFIX_HEADER.get(version)
    if pos is None:
        raise SystemExit(f"{path}: hotfix cache version {version} unknown")
    newest: dict = {}
    n = 0
    while pos + 32 <= len(data) and data[pos:pos + 4] == b"XFTH":
        _region, push, _uniq, table, rid, size, status = struct.unpack_from("<iiIIIiB", data, pos + 4)
        if size < 0 or pos + 32 + size > len(data):
            break
        n += 1
        if table in (ws.HOTFIX_SPARSE, ws.HOTFIX_ITEM, HOTFIX_LIMIT_CATEGORY):
            rank = (push < ws.HOTFIX_QUERIED, push, n)
            old = newest.get((table, rid))
            if old is None or rank > old[0]:
                newest[(table, rid)] = (rank, status, pos + 32, size)
        pos += 32 + size
    sparse, item, categories = {}, {}, {}
    tables = {ws.HOTFIX_SPARSE: (sparse, ws._sparse_row), ws.HOTFIX_ITEM: (item, ws._item_row),
              HOTFIX_LIMIT_CATEGORY: (categories, limit_category)}
    for (table, rid), (_rank, status, start, size) in newest.items():
        if status != ws.HOTFIX_VALID:
            continue
        raw = data[start:start + size]
        rows, parse = tables[table]
        row = parse(raw)
        if row is not None:
            rows[str(rid)] = flat(row)
    return build, sparse, item, categories


def hotfix_effects(path: Path, tables: dict | None = None) -> dict[str, dict[str, dict | None]]:
    """ItemXItemEffect, ItemEffect and SpellEffect rows of a DBCache.bin (or
    `tables`' rows, same shape as HOTFIX_EFFECT_TABLES), in the CSV's shape
    (strings), each record's newest row: None when the hotfix removed it.
    Forever adds equip spells to items by hotfix too."""
    tables = tables or HOTFIX_EFFECT_TABLES
    sys.path.insert(0, str(ROOT / "shipper"))
    import wow_stats as ws

    data = path.read_bytes()
    pos = ws.HOTFIX_HEADER.get(struct.unpack_from("<I", data, 4)[0])
    if data[:4] != b"XFTH" or pos is None:
        raise SystemExit(f"{path}: not a hotfix cache this reads")
    newest: dict = {}
    n = 0
    while pos + 32 <= len(data) and data[pos:pos + 4] == b"XFTH":
        _region, push, _uniq, table, rid, size, status = struct.unpack_from("<iiIIIiB", data, pos + 4)
        if size < 0 or pos + 32 + size > len(data):
            break
        n += 1
        if table in tables:
            rank = (push < ws.HOTFIX_QUERIED, push, n)
            old = newest.get((table, rid))
            if old is None or rank > old[0]:
                newest[(table, rid)] = (rank, status, pos + 32, size)
        pos += 32 + size
    out: dict[str, dict[str, dict | None]] = {name: {} for name, _f, _n in tables.values()}
    for (table, rid), (_rank, status, start, size) in newest.items():
        name, fmt, names = tables[table]
        if status == HOTFIX_REMOVED:
            out[name][str(rid)] = None
        elif status == ws.HOTFIX_VALID and size == struct.calcsize(fmt):
            values = struct.unpack_from(fmt, data, start)
            row = {"ID": str(rid)} | {k: repr(v) if isinstance(v, float) else str(v)
                                      for k, v in zip(names, values, strict=True)}
            out[name][str(rid)] = row
    return out


def with_hotfixes(rows: list[dict], hot: dict[str, dict | None]) -> list[dict]:
    """A file table with the hotfix cache's rows over it (by id)."""
    by_id = {r["ID"]: r for r in rows}
    for rid, r in hot.items():
        if r is None:
            by_id.pop(rid, None)
        else:
            by_id[rid] = r
    return list(by_id.values())


class Client:
    """The budget, damage, armour and effect tables of one build."""

    def __init__(self, t: dict[str, list[dict]]):
        self.budget = {r["ID"]: r for r in t["RandPropPoints"]}
        self.damage = {name: {r["ItemLevel"]: r for r in t[name]}
                       for name in FILE_TABLES if name.startswith("ItemDamage")}
        self.armor_total = {r["ItemLevel"]: r for r in t["ItemArmorTotal"]}
        self.armor_loc = {r["ID"]: r for r in t["ArmorLocation"]}
        self.armor_quality = {r["ID"]: r for r in t["ItemArmorQuality"]}
        self.shield = {r["ItemLevel"]: r for r in t["ItemArmorShield"]}
        self.effects = spell_effects(t["SpellEffect"])
        ie = {r["ID"]: r for r in t["ItemEffect"]}
        self.equip: dict[str, list[dict]] = collections.defaultdict(list)
        for r in t["ItemXItemEffect"]:
            e = ie.get(r["ItemEffectID"])
            if e and e["TriggerType"] == "1":
                self.equip[r["ItemID"]].append(e)
        for v in self.equip.values():
            v.sort(key=lambda e: (i(e["LegacySlotIndex"]), i(e["ID"])))
        self.ranged_only = ranged_only(t["SpellEquippedItems"])
        self.conditions = conditions(t)
        self.areas = area_words(t.get("Spell") or [])
        self.conditional: dict[str, list[tuple[str, dict[str, float]]]] = {}
        self.not_scored: collections.Counter = collections.Counter()

    def stats(self, r: dict) -> tuple[dict[int, int], int]:
        """Stat id -> amount, and bonus armour."""
        p = self.budget.get(str(i(r["ItemLevel"])))
        g = SLOT_GROUP.get(i(r["InventoryType"]))
        if not p or g is None:
            return {}, 0
        q = i(r["OverallQualityID"])
        col = "Epic" if q >= 4 else "Superior" if q == 3 else "Good"
        points = f(p.get(f"{col}F_{g}")) or f(p.get(f"{col}_{g}"))
        out: dict[int, int] = {}
        for n in range(10):
            sid, alloc = i(r.get(f"StatModifier_bonusStat_{n}")), f(r.get(f"StatPercentEditor_{n}"))
            if sid > 0 and alloc:
                out[sid] = out.get(sid, 0) + half_up(alloc * points / 10000)
        return out, out.pop(BONUS_ARMOR, 0)

    def weapon(self, r: dict, subclass: int, cut: bool = True) -> tuple[int, int] | None:
        inv, q = i(r["InventoryType"]), i(r["OverallQualityID"])
        caster = "Caster" if i(r.get("Flags_1")) & CASTER_WEAPON else ""
        name = ("ItemDamageWand" if subclass == 19 else "ItemDamageThrown" if inv == 25 else
                "ItemDamageRanged" if inv in (15, 26) else f"ItemDamageTwoHand{caster}" if inv == 17 else
                f"ItemDamageOneHand{caster}")
        row = self.damage[name].get(str(i(r["ItemLevel"])))
        speed = i(r["ItemDelay"])
        if not row or not speed:
            return None
        from wow_forever_coach.itemfacts import caster_damage

        # A caster weapon keeps less of it (wow_forever_coach.itemfacts.caster_damage).
        avg = f(row[f"Quality_{q}"]) * speed / 1000 * (caster_damage(i(r.get("Flags_4")), inv) if cut else 1.0)
        var = f(r["DmgVariance"])
        return math.floor(avg * (1 - var / 2)), math.floor(avg * (1 + var / 2) + 0.5)

    def armor(self, r: dict, subclass: int) -> float:
        inv, q, lvl = i(r["InventoryType"]), i(r["OverallQualityID"]), str(i(r["ItemLevel"]))
        if subclass == 6:
            row = self.shield.get(lvl)
            return f(row[f"Quality_{q}"]) if row else 0.0
        if inv == 16:  # a cloak is cloth
            subclass = 1
        if subclass not in MATERIAL:
            return 0.0
        tot, loc, aq = self.armor_total.get(lvl), self.armor_loc.get(str(5 if inv == 20 else inv)), \
            self.armor_quality.get(lvl)
        if not (tot and loc and aq):
            return 0.0
        mat, mod = MATERIAL[subclass]
        return f(tot[mat]) * f(loc[mod]) * f(aq[f"Qualitymod_{q}"])

    def spell_lines(self, sid: str, versus_counts: bool) -> dict[str, float]:
        return spell_lines(self.effects.get(sid, []), sid in self.ranged_only, self.not_scored, versus_counts)

    def equip_lines(self, item_id: str) -> dict[str, float]:
        """The equip spells' lines that always apply (spell_lines): the
        first spell of a kind counts (Forever's "doubled in Marsh and Swamp
        areas" is a second spell of the same kind: Briarwood Reed, Cleansed
        Vilebranch Icon), hit and crit add up. A conditional spell's lines
        go to `self.conditional[item_id]` (conditional_lines), not here."""
        out: dict[str, float] = {}
        cond: list[tuple[str, dict[str, float]]] = []
        for e in self.equip.get(item_id, []):
            sid = e["SpellID"]
            when = self.when(sid)
            lines = self.spell_lines(sid, when is not None)
            if when is not None:
                cond.append((when, lines))
                continue
            for key, v in lines.items():
                if key in ("hitRating", "rangedHit", "critRating"):
                    out[key] = out.get(key, 0) + v
                elif key not in out:
                    out[key] = v
        self.conditional[item_id] = cond
        return out

    def when(self, sid: str) -> str | None:
        return when(sid, self.conditions, self.areas, self.effects.get(sid, []))

    def caster_power(self, r: dict) -> dict[str, int]:
        """The spell power Forever gives a caster weapon from its flags
        (wow_forever_coach.itemfacts.caster_power, the hotfix facts' rule too)."""
        from wow_forever_coach.itemfacts import caster_power

        p = self.budget.get(str(i(r["ItemLevel"])))
        if not p:
            return {}
        q = i(r["OverallQualityID"])
        col = "Epic" if q >= 4 else "Superior" if q == 3 else "Good"
        return caster_power(i(r.get("Flags_4")), f(p.get(f"{col}F_0")) or f(p.get(f"{col}_0")))


def spell_lines(effects: list[tuple[int, int, float]], ranged: bool, not_scored: collections.Counter,
            versus_counts: bool) -> dict[str, float]:
    """One equip spell's lines, ForeverDB's way: hit and crit as rating,
    attack power, spell power, mana per 5 seconds, spell penetration.
    `versus_counts`: attack power against one creature type (auras
    102/131) counts as attack power, for a spell whose effect is
    conditional anyway (Seal of the Dawn); else it is counted as left out."""
    hit = crit = ap = versus = 0.0
    out: dict[str, float] = {}
    for a, m, v in effects:
        if a in (54, 55):
            hit = max(hit, v)
        elif a in (52, 57, 290):
            crit = max(crit, v)
        elif a == AURA_ATTACK_POWER:
            ap = max(ap, v)
        elif a in AURA_VERSUS_CREATURE:
            versus = max(versus, v)
        elif a == AURA_SKILL:
            not_scored[f"skill, skill line {m}"] += 1
        elif a == AURA_POWER_REGEN and m == 0 and v > 0:
            out["mp5"] = max(out.get("mp5", 0), v)  # "Restores X mana per 5 sec."
        elif a == AURA_TARGET_RESISTANCE and m & ALL_MAGIC == ALL_MAGIC and v < 0:
            out["spellPen"] = max(out.get("spellPen", 0), -v)  # "Decreases the magical resistances..."
        elif a == AURA_HEALING and v > 0:
            out["heal"] = max(out.get("heal", 0), v)
        elif a == AURA_DAMAGE and v > 0:
            key = "sp" if m & ALL_MAGIC == ALL_MAGIC else SCHOOLS.get(m)
            if key:
                out[key] = max(out.get(key, 0), v)
            else:
                not_scored[f"damage done, school mask {m}"] += 1
    if versus and not ap and versus_counts:
        ap = versus
    elif versus:  # one effect, however many auras (melee and ranged): on top of plain attack power
        not_scored[ONLY_VERSUS_CREATURE] += 1
    if hit:
        out["rangedHit" if ranged else "hitRating"] = hit * 10
    if crit:
        out["critRating"] = crit * 14
    if ap:
        out["ap"] = ap
    return out


def when(sid: str, conds: dict[str, str], areas: dict[str, str], effects: list[tuple[int, int, float]]) -> str | None:
    """The condition a spell's effect applies under, as the page says it
    ("in Forest and Grassland areas", "against Undead"), or None."""
    c = conds.get(sid)
    if c == ONLY_IN_AREAS:
        return areas.get(sid) or "in some areas"
    if c == ONLY_WITH_AURA:
        return "under a condition"
    versus = [m for a, m, _v in effects if a in AURA_VERSUS_CREATURE]
    if versus and not any(a == AURA_ATTACK_POWER for a, _m, _v in effects):
        return "against " + creature_types(versus[0])
    return None


# How much of a conditional line the score counts, as the Forever Leveling BiS
# addon v1.9.0 counts it (owner, 2026-12-02: the same as the addon). The addon
# has no rule in code; its item data does it item by item, and these are the
# cases it covers: attack power against one creature type counts nothing
# (Data/Items.lua 3551, Seal of the Dawn: no attack power among its stats); an
# area bonus in Forest and Grassland areas counts half (Data/Overrides.lua
# 19-21, Wisdom of Ursol: 2 mana per 5 of 4, "half ships, like the other
# Forest/Grassland bonuses"); another area's counts in full (Data/Overrides.lua
# 18, Royal Seal of Eldre'Thalas: its 9 mana per 5 "in Haunted areas"). A
# condition the addon has no case for (an aura it needs) counts nothing.
HALF_AREAS = ("Forest", "Grassland")
NOT_SCORED_VERSUS = "against a creature type, not scored (as the Forever Leveling BiS addon)"
HALF_SCORED = "in Forest and Grassland areas, half scored (as the Forever Leveling BiS addon)"


def condition_share(when_: str) -> float:
    """The part of a conditional line the score counts (above)."""
    if when_.startswith("in ") and when_ != "in some areas":
        return 0.5 if any(w in when_.split() for w in HALF_AREAS) else 1.0
    if when_ == "in some areas":
        return 1.0
    return 0.0


def _num(v: float) -> float | int:
    return int(v) if float(v).is_integer() else v


def add_conditional(stats: dict[str, float], cond: list[tuple[str, dict[str, float]]],
                    not_scored: collections.Counter) -> list[dict]:
    """A conditional spell's lines into `stats` at the addon's share
    (condition_share), each where the item has no line of that kind already;
    -> the item's `conditional` list: the game's numbers, what the score
    counts and the condition ([{"stats": {"ap": 78}, "scored": {}, "when":
    "against Undead"}]). The rest is counted in `not_scored`."""
    out = []
    for when_, lines in cond:
        got, scored = {}, {}
        share = condition_share(when_)
        for key, v in lines.items():
            if key in stats or (key in ("sp", "heal") and "dmgheal" in stats):
                not_scored[ON_TOP] += 1
                continue
            got[key] = _num(v)
            if share:
                stats[key] = scored[key] = _num(v * share)
            if share == 0:
                not_scored[NOT_SCORED_VERSUS if when_.startswith("against") else f"only {when_}, not scored"] += 1
            elif share < 1:
                not_scored[HALF_SCORED] += 1
        if got:
            out.append({"stats": got, "scored": scored, "when": when_})
        elif not lines:
            not_scored[f"{'only ' + when_ if not when_.startswith('only') else when_}, not a scored stat"] += 1
    return out


def ranged_only(rows: list[dict]) -> set[str]:
    """Spells that only work with a bow, gun or crossbow equipped."""
    ranged = (1 << 2) | (1 << 3) | (1 << 18)
    return {r["SpellID"] for r in rows if r["EquippedItemClass"] == "2" and i(r["EquippedItemSubclass"])
            and not i(r["EquippedItemSubclass"]) & ~ranged}


def spell_effects(rows: list[dict]) -> dict[str, list[tuple[int, int, float]]]:
    """Spell id -> [(aura, misc value, amount)] of its aura effects."""
    out: dict[str, list] = collections.defaultdict(list)
    for e in rows:
        if e.get("Effect") != "6":
            continue
        # Forever's rows carry the amount as a float; Classic Era's as base
        # points plus one die side.
        amount = f(e.get("EffectBasePointsF")) or f(e.get("EffectBasePoints")) + f(e.get("EffectDieSides"))
        out[e["SpellID"]].append((i(e["EffectAura"]), i(e["EffectMiscValue_0"]), amount))
    return out


# An equip effect that applies only under a condition its spell states:
# SpellCastingRequirements.RequiredAreasID (Wisdom of Ursol: "in Forest and
# Grassland areas"), a SpellAuraRestrictions row (an aura or state it
# needs), or attack power against one creature type only (auras 102/131:
# Seal of the Dawn, undead). The hotfix cache's rows of both tables count
# as the file's (HOTFIX_EFFECT_TABLES). Scored as the Forever Leveling BiS
# addon scores it (owner, 2026-12-02: condition_share below), when the item
# has no always-on line of that kind; the item keeps the condition and the
# game's number (`conditional`) so the page says it. An extra on top of an always-on line
# ("an additional 6 mana in a Forest": Enriched Seal) isn't scored, as the
# Forever Leveling BiS addon doesn't: counted in source.equip_not_scored.
ONLY_IN_AREAS, ONLY_WITH_AURA = "only in some areas", "only under an aura condition"
ONLY_VERSUS_CREATURE = "against a creature type, on top of plain attack power"
ON_TOP = "on top of an always-on line of the same kind"
# SpellEffect EffectMiscValue_0 of auras 102/131: creature types as bits (1 << (type - 1)).
CREATURE_TYPES = ("Beasts", "Dragonkin", "Demons", "Elementals", "Giants", "Undead", "Humanoids", "Critters",
                  "Mechanicals")
_AREAS = re.compile(r"\bin ((?:[A-Z][\w'-]*)(?: (?:and|or) [A-Z][\w'-]*| [A-Z][\w'-]*)*) areas?\b")


def creature_types(mask: int) -> str:
    """"Undead", "Beasts and Demons": the creature types of an aura's mask."""
    names = [n for b, n in enumerate(CREATURE_TYPES) if mask & (1 << b)]
    return " and ".join(names) if names else "one creature type"


def area_words(rows: list[dict]) -> dict[str, str]:
    """Spell id -> "in Forest and Grassland areas", from the spell's own
    tooltip text (Spell.Description_lang), for spells that say it."""
    out = {}
    for r in rows:
        m = _AREAS.search(r.get("Description_lang") or "")
        if m:
            out[r["ID"]] = f"in {m.group(1)} areas"
    return out


def conditions(t: dict[str, list[dict]]) -> dict[str, str]:
    """Spell id -> the condition its effect applies under, for spells with one."""
    out = {r["SpellID"]: ONLY_WITH_AURA for r in t.get("SpellAuraRestrictions", [])
           if any(i(v) for k, v in r.items() if k not in ("ID", "DifficultyID", "SpellID"))}
    out.update({r["SpellID"]: ONLY_IN_AREAS for r in t.get("SpellCastingRequirements", [])
                if i(r.get("RequiredAreasID"))})
    return out


def bonus_stats(effects: list[tuple[int, int, float]]) -> dict[str, float]:
    """One set bonus spell's stats, ForeverDB's way (percents kept as percent)."""
    o: dict[str, float] = collections.Counter()
    hit = 0.0
    for a, m, v in effects:
        if a == 29 and m in PRIMARY:
            o[PRIMARY[m]] += v
        elif a == 13 and m in (126, 127):
            o["dmg"] += v
        elif a == 13 and m in SCHOOLS:
            o[SCHOOLS[m]] += v
        elif a == 135:
            o["heal"] += v
        elif a == 99:
            o["ap"] += v
        elif a == 124:
            o["rap"] += v
        elif a == 85 and m == 0:
            o["mp5"] += v
        elif a == 161:
            o["hp5"] += v
        elif (a == 22 or a == 674) and m == 1:
            o["armor"] += v
        elif a in (54, 55):
            hit = max(hit, v)
        elif a in (52, 57, 290):
            o["critRating"] += v
        elif a == 30 and m == 95:
            o["defense"] += v
        elif a == 49:
            o["dodgeRating"] += v
        elif a == 47:
            o["parryRating"] += v
        elif a == 51:
            o["blockRating"] += v
        elif a == 158:
            o["blockValue"] += v
    if hit:
        o["hitRating"] += hit
    if o.get("rap") and o.get("rap") == o.get("ap"):  # "+X Attack Power" sets both: one line
        o.pop("rap")
    return o



def stat_keys(raw: dict[int, int]) -> dict[str, float]:
    """ForeverDB's stat ids as the gear advice's keys: "+X damage and
    healing" (45) is spell power and healing alike, unless the item also has
    a healing or a damage line (then one `dmgheal`)."""
    out: dict[str, float] = {}
    alone = not any(k in (41, 42) for k in raw)
    for k, v in raw.items():
        if k == DMGHEAL:
            for key in (("sp", "heal") if alone else ("dmgheal",)):
                out[key] = out.get(key, 0) + v
        elif k in STAT_KEYS:
            out[STAT_KEYS[k]] = out.get(STAT_KEYS[k], 0) + v
    return out


def era_item(r: dict, effects: dict, equip: list[str], ranged: set[str], cond: dict[str, str]) -> dict[str, float]:
    """A Classic Era row's stats: amounts in the row, the rest on equip
    spells that always apply (`cond`: conditions())."""
    raw: dict[int, int] = {}
    for n in range(10):
        sid, amount = i(r.get(f"StatModifier_bonusStat_{n}")), i(r.get(f"StatModifier_bonusAmount_{n}"))
        if sid >= 0 and amount:
            raw[sid] = raw.get(sid, 0) + amount
    st = stat_keys(raw)
    for sid in equip:
        if sid in cond:
            continue
        b = bonus_stats(effects.get(sid, []))
        if sid in ranged and b.get("hitRating"):
            b["rangedHit"] = b.pop("hitRating") * 10
        for k in ("hitRating", "critRating", "dodgeRating", "parryRating", "blockRating"):
            if b.get(k):
                b[k] *= {"hitRating": 10, "critRating": 14, "dodgeRating": 12, "parryRating": 15, "blockRating": 5}[k]
        dmg, heal = b.pop("dmg", 0), b.pop("heal", 0)
        if dmg and dmg == heal:
            b["sp"] = b.get("sp", 0) + dmg
            b["heal"] = b.get("heal", 0) + heal
        else:
            if dmg:
                b["sp"] = b.get("sp", 0) + dmg
            if heal:
                b["heal"] = b.get("heal", 0) + heal
        b.pop("armor", None)
        for k, v in b.items():
            if v:
                st[k] = st.get(k, 0) + v
    return st


def gates(r: dict) -> dict:
    """Who may buy or wear an item (ItemSparse): `rep` [MinFactionID, MinReputation], a reputation (0 for
    Warsong Gulch's, each side's own: wow_forever_coach.gear.refdata.client_gates) at a standing (0 Hated .. 7 Exalted);
    `pvp_rank`, RequiredPVPRank 5 .. 18 as rank 1 .. 14."""
    out: dict = {}
    if i(r.get("MinReputation")) > 0:
        out["rep"] = [i(r.get("MinFactionID")), i(r["MinReputation"])]
    if i(r.get("RequiredPVPRank")) > 4:
        out["pvp_rank"] = i(r["RequiredPVPRank"]) - 4
    return out


# ItemSparse Bonding: who may trade the item once it is had. A bind-on-equip
# drop (Bow of Searing Arrows) also sells on the auction house; a
# bind-on-pickup one never does (wow_forever_coach.gear.sources.tradeable).
BONDING = {1: "pickup", 2: "equip", 3: "use", 4: "quest"}


def bind(r: dict) -> dict:
    """`bind` from ItemSparse Bonding ("pickup", "equip", "use", "quest"); {} for an item that never binds."""
    b = BONDING.get(i(r.get("Bonding")))
    return {"bind": b} if b else {}


def refresh_gates(path: Path, dbcache: Path | None, build: str | None = None, era: str | None = ERA_BUILD) -> int:
    """The gates (gates()) of the committed file's items, from ItemSparse at `build` (the file's own by
    default) with the hotfix cache's rows when the cache is that build; the stats stay as they are (no
    rebuild). Run at 1.60.1.71309 on 2026-12-07: a full rebuild there gave every item of the 71139 file the
    same stats, and Forever's new items (Raider Gauntlets) are hotfix rows only, so the gates are that
    build's (source.gates.build). The binding (bind(), ItemSparse Bonding) comes along: the era items' from
    Classic Era's ItemSparse at `era`, the rest from the same rows (2026-12-08, source.bind)."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    build = build or doc["source"]["build"]
    sparse = {r["ID"]: r for r in wago("ItemSparse", build)}
    if dbcache:
        hot_build, hot_sparse, _item, _cat = hotfix_rows(dbcache)
        if str(hot_build) == build.rsplit(".", 1)[-1]:
            sparse.update(hot_sparse)
        else:
            print(f"{dbcache} is build {hot_build}, not {build}: the file's rows only", file=sys.stderr)
    era_sparse = {r["ID"]: r for r in wago("ItemSparse", era)} if era else {}
    n = bound = 0
    for k, e in doc["items"].items():
        for key in ("rep", "pvp_rank", "bind"):
            e.pop(key, None)
        got = gates(sparse[k]) if e.get("from") != "era" and k in sparse else {}
        row = era_sparse.get(k) if e.get("from") == "era" else sparse.get(k)
        got.update(bind(row) if row else {})
        n += bool(got.keys() & {"rep", "pvp_rank"})
        bound += "bind" in got
        if got:
            doc["items"][k] = {**{x: v for x, v in e.items() if x != "stats" and x not in got and
                                  list(e).index(x) < list(e).index("stats")}, **got,
                               **{x: v for x, v in e.items() if list(e).index(x) >= list(e).index("stats")}}
    doc["source"]["gates"] = {"columns": ["MinFactionID", "MinReputation", "RequiredPVPRank"], "build": build,
                              "items": n}
    doc["source"]["bind"] = {"column": "Bonding", "build": build, "era_build": era or None, "items": bound}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{path}: {n} items with a reputation or PvP rank gate, {bound} that bind, build {build}")
    return 0


def entry(r: dict, it: dict, stats: dict[str, float], armor: float, dmg, origin: str) -> dict:
    subclass = i(it["SubclassID"])
    e: dict = {"name": r["Display_lang"].strip(), "inv": i(r["InventoryType"]), "ilvl": i(r["ItemLevel"]),
               "req": max(0, i(r["RequiredLevel"])), "quality": i(r["OverallQualityID"]),
               "class": i(it["ClassID"]), "subclass": subclass}
    st = {k: (round(v, 4) if isinstance(v, float) and not v.is_integer() else int(v)) for k, v in stats.items() if v}
    if armor:
        st["armor"] = half_up(armor)
    if dmg and i(r["ItemDelay"]):
        e["speed"] = i(r["ItemDelay"])
        e["dmg"] = list(dmg)
        st["dps"] = (dmg[0] + dmg[1]) / 2 / (i(r["ItemDelay"]) / 1000)
    allow = i(r.get("AllowableClass"))
    if allow > 0 and allow & ALL_CLASSES != ALL_CLASSES:
        e["allow"] = allow
    if i(r.get("RequiredSkill")):
        e["required_skill"] = i(r["RequiredSkill"])
        e["required_skill_rank"] = i(r.get("RequiredSkillRank"))
    if i(r.get("MaxCount")) == 1:
        e["unique"] = True
    e.update(gates(r))
    e.update(bind(r))
    e["stats"] = dict(sorted(st.items()))
    if origin != "file":
        e["from"] = origin
    return e


# A shield's own block value ("40 Block" on Skullflame Shield). No Forever
# table has it, and no ItemSparse column in any build (WoWDBDefs): the game
# reads it from a game table by item level and quality, which Forever's
# client doesn't ship (an empty file at 1.60.1.71139). Classic Era's does:
# gametables/shieldblockregular.txt, file id 2200979, at ERA_BUILD, fetched
# from wago.tools' CASC endpoint. Its value plus the item's own "+X Block"
# lines (stat 48, aura 158) is the tooltip's block value.
SHIELD_BLOCK_FILE = 2200979
SHIELD_SUBCLASS = 6


def shield_block_table(body: bytes) -> dict[int, list[float]]:
    """shieldblockregular.txt (Level, Poor..Artifact, tab-separated) ->
    {item level: [block by quality 0-6]}."""
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig")), delimiter="\t"))
    if not rows or rows[0][:2] != ["Level", "Poor"] or len(rows[0]) != 8:
        raise SystemExit("shieldblockregular.txt: not the layout this reads (Level, Poor..Artifact)")
    return {int(r[0]): [float(x) for x in r[1:8]] for r in rows[1:] if r and r[0].strip()}


def add_shield_block(items: dict[str, dict], table: dict[int, list[float]]) -> int:
    """Each shield's own block value into its blockValue; -> how many."""
    n = 0
    for e in items.values():
        if e["class"] == 4 and e["subclass"] == SHIELD_SUBCLASS and table.get(e["ilvl"]):
            v = table[e["ilvl"]][e["quality"]]
            if v:
                e["stats"]["blockValue"] = _num(e["stats"].get("blockValue", 0) + v)
                n += 1
    return n


def build_items(t: dict[str, list[dict]], hot_sparse: dict, hot_item: dict, hot_categories: dict,
                era: dict[str, list[dict]] | None):
    cl = Client(t)
    categories = {r["ID"]: r for r in t["ItemLimitCategory"]} | hot_categories
    unique_groups = {int(k) for k, r in categories.items() if i(r["Quantity"]) == 1 and i(r["Flags"]) == 1}
    sparse = {r["ID"]: r for r in t["ItemSparse"]}
    origin = dict.fromkeys(sparse, "file")
    for k, r in hot_sparse.items():
        sparse[k] = r
        origin[k] = "hotfix"
    item = {r["ID"]: r for r in t["Item"]}
    item.update(hot_item)
    out: dict[str, dict] = {}
    for k, r in sparse.items():
        it = item.get(k)
        if not it or i(it["ClassID"]) not in (2, 4) or i(r["InventoryType"]) not in GEAR_INV:
            continue
        if not r["Display_lang"].strip():
            continue
        raw, bonus = cl.stats(r)
        lines = cl.equip_lines(k)
        added: dict[str, float] = {}
        for part in (
                {key: lines.pop(key) for key in ("sp", "heal", "mp5", "spellPen", *SCHOOLS.values())
                 if key in lines},
                cl.caster_power(r) if i(it["ClassID"]) == 2 else {}):
            for key, v in part.items():
                added[key] = added.get(key, 0) + v
        sp, heal = added.pop("sp", 0), added.pop("heal", 0)
        # As the item table writes them: equal damage and healing is "+X
        # damage and healing" (45), else a damage (42) and a healing line (41).
        for sid, v in (((45, sp),) if sp and sp == heal else ((42, sp), (41, heal))):
            if v:
                raw[sid] = raw.get(sid, 0) + v
        stats = stat_keys(raw)
        for key, v in (*lines.items(), *added.items()):
            stats[key] = stats.get(key, 0) + v
        cond = add_conditional(stats, cl.conditional.get(k, []), cl.not_scored)
        sub = i(it["SubclassID"])
        dmg = cl.weapon(r, sub) if i(it["ClassID"]) == 2 else None
        armor = (cl.armor(r, sub) if i(it["ClassID"]) == 4 else 0.0) + bonus
        e = entry(r, it, stats, armor, dmg, origin[k])
        spell = {key: v for key, v in (("sp", sp), ("heal", heal), *added.items()) if v}
        if spell:
            e["spell_power"] = {key: int(v) if float(v).is_integer() else v for key, v in sorted(spell.items())}
        table = cl.weapon(r, sub, cut=False) if dmg else None
        if table and table != dmg:
            # A caster weapon's DPS before the game's cut: ForeverDB.net's
            # numbers use it, so a test can compare with them.
            e["table_dps"] = (table[0] + table[1]) / 2 / (e["speed"] / 1000)
        if cond:
            e["conditional"] = cond
        group = i(r.get("LimitCategory"))
        if e["inv"] in (11, 12) and group in unique_groups:
            e["unique_group"] = group
        out[k] = e
    era_n = 0
    if era:
        effects = spell_effects(era["SpellEffect"])
        econd = conditions(era)
        eareas = area_words(era.get("Spell") or [])
        equip: dict[str, list[str]] = collections.defaultdict(list)
        for e in era["ItemEffect"]:
            if e["TriggerType"] == "1":
                equip[e["ParentItemID"]].append(e["SpellID"])
        eitem = {r["ID"]: r for r in era["Item"]}
        for r in era["ItemSparse"]:
            k = r["ID"]
            it = item.get(k) or eitem.get(k)
            if k in out or k in sparse or not it or i(it["ClassID"]) not in (2, 4) \
                    or i(r["InventoryType"]) not in GEAR_INV or not r["Display_lang"].strip():
                continue
            dmg = (i(r["MinDamage_0"]), i(r["MaxDamage_0"])) if i(it["ClassID"]) == 2 and i(r["MaxDamage_0"]) else None
            st = era_item(r, effects, equip.get(k, []), cl.ranged_only, econd)
            # Conditional spells as the file's are (Client.equip_lines, add_conditional).
            cond = [(w, spell_lines(effects.get(sid, []), sid in cl.ranged_only, cl.not_scored, True))
                    for sid in equip.get(k, []) if (w := when(sid, econd, eareas, effects.get(sid, [])))]
            got = add_conditional(st, cond, cl.not_scored)
            e = entry(r, it, st, f(r.get("Resistances_0")), dmg, "era")
            if got:
                e["conditional"] = got
            out[k] = e
            era_n += 1
    return dict(sorted(out.items(), key=lambda kv: int(kv[0]))), era_n, dict(sorted(cl.not_scored.items()))


def check(path: Path) -> list[str]:
    """What's wrong with the committed file (offline)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{path}: {e}"]
    return problems(doc)


def problems(doc: dict) -> list[str]:
    bad = []
    src = doc.get("source") or {}
    if doc.get("schema") != 1 or not src.get("build") or not isinstance(doc.get("items"), dict):
        return ["not a game-items file (schema 1, source.build, items)"]
    hc = src.get("hotfix_cache") or {}
    if not hc.get("items"):
        bad.append("no equipped items from a client hotfix cache")
    if str(hc.get("build")) != src["build"].rsplit(".", 1)[-1]:
        bad.append(f"hotfix cache build {hc.get('build')} isn't the files' {src['build']}")
    for k, e in doc["items"].items():
        if not k.isdigit() or not isinstance(e.get("stats"), dict) or not e.get("name") \
                or e.get("inv") not in GEAR_INV or e.get("class") not in (2, 4):
            bad.append(f"item {k}: malformed")
            if len(bad) > 20:
                break
    for k, want in CHECKS.items():
        got = doc["items"].get(k)
        if not got:
            bad.append(f"{want['name']} ({k}) missing")
            continue
        if got["name"] != want["name"]:
            bad.append(f"{k}: named {got['name']!r}, not {want['name']!r}")
        for s, v in want["stats"].items():
            if abs((got["stats"].get(s) or 0) - v) > 1e-3:
                bad.append(f"{want['name']}: {s} {got['stats'].get(s)}, ForeverDB.net shows {v}")
    # Every shield carries at least its own block value (SHIELD_BLOCK_FILE).
    block = {int(lv): row for lv, row in ((src.get("shield_block") or {}).get("table") or {}).items()}
    if not block:
        bad.append("no shield block table (source.shield_block)")
    for k, e in doc["items"].items():
        if block and e["class"] == 4 and e["subclass"] == SHIELD_SUBCLASS and e["ilvl"] in block:
            want_b = block[e["ilvl"]][e["quality"]]
            if (e["stats"].get("blockValue") or 0) < want_b:
                bad.append(f"{e['name']} ({k}): block {e['stats'].get('blockValue')}, its table value is {want_b}")
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", help="Forever's client build (default: wago.tools' latest wowf)")
    ap.add_argument("--dbcache", type=Path, help="a Forever client's DBCache.bin, same build")
    ap.add_argument("--era", default=ERA_BUILD,
                    help="Classic Era build for the items Forever has nowhere ('' for none)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    ap.add_argument("--gates", action="store_true",
                    help="refresh only the items' gates and binding, at the file's build")
    a = ap.parse_args(argv)
    if a.gates:
        return refresh_gates(a.out, a.dbcache, a.build, a.era)
    if a.check:
        bad = check(a.out)
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{a.out}: {'ok' if not bad else f'{len(bad)} problems'}")
        return 1 if bad else 0
    from wow_forever_coach.upstream import PRODUCT, WAGO_URL, build_of, builds_url, fetch

    if not a.dbcache:
        ap.error("--dbcache is required to build the item reference")
    build = a.build or build_of(fetch(builds_url(WAGO_URL, PRODUCT)))
    hot_build, hot_sparse, hot_item, hot_categories = hotfix_rows(a.dbcache)
    if str(hot_build) != build.rsplit(".", 1)[-1]:
        raise SystemExit(f"{a.dbcache} is build {hot_build}, the files are {build}: log in with that client first")
    t = {name: wago(name, build) for name in FILE_TABLES}
    hot_effects = hotfix_effects(a.dbcache)
    for name, rows in hot_effects.items():
        t[name] = with_hotfixes(t[name], rows)
    era = {name: wago(name, a.era) for name in ERA_TABLES} if a.era else None
    items, era_n, not_scored = build_items(t, hot_sparse, hot_item, hot_categories, era)
    block_body = fetch(f"{WAGO_URL}/api/casc/{SHIELD_BLOCK_FILE}?version={ERA_BUILD}", timeout=60)
    if not block_body:
        raise SystemExit(f"wago.tools has no file {SHIELD_BLOCK_FILE} for {ERA_BUILD}")
    block_table = shield_block_table(block_body)
    shields = add_shield_block(items, block_table)
    n_hot = sum(1 for e in items.values() if e.get("from") == "hotfix")
    doc = {
        "schema": 1,
        "source": {
            "via": "wago.tools", "product": PRODUCT, "build": build, "tables": list(FILE_TABLES),
            "hotfix_cache": {"build": hot_build, "items": n_hot,
                             "effect_rows": {name: len(rows) for name, rows in hot_effects.items()},
                             "note": "ItemSparse, Item, ItemLimitCategory and the equip spells (ItemXItemEffect, "
                                     "ItemEffect, SpellEffect) from a same-build Forever DBCache.bin"},
            "era": {"product": "wow_classic_era", "build": a.era, "items": era_n, "tables": list(ERA_TABLES),
                    "note": "items Forever has in neither its files nor the hotfix cache"} if a.era else None,
            "shield_block": {"file": SHIELD_BLOCK_FILE, "path": "gametables/shieldblockregular.txt",
                             "product": "wow_classic_era", "build": ERA_BUILD, "shields": shields,
                             "table": {str(lv): [_num(v) for v in row] for lv, row in sorted(block_table.items())},
                             "note": "a shield's own block value by item level and quality; Forever's client "
                                     "has no such table"},
            "equip_not_scored": {"effects": not_scored,
                                 "note": "equip spell lines no stat key names (left out, never guessed)"},
            "note": "Game data (c) Blizzard Entertainment, used as facts",
        },
        "items": items,
    }
    # indent 1 (one key per line, like data/dungeons/wings.json): git merges disjoint changes, where the
    # one-line file conflicted on every PR that touched it (2026-11-25).
    bad = problems(doc)
    if bad:
        for b in bad:
            print(b, file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(items)} items ({n_hot} from the hotfix cache, {era_n} from Classic Era), build {build}")
    # The gates and binding in the same run: the full build alone dropped every item's reputation and PvP rank
    # gate and source.bind until `--gates` ran too (2026-12-10, rebuilding at 71346: 630 items lost a gate).
    return refresh_gates(a.out, a.dbcache, build, a.era)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
