"""What is worn and how an item compares with it (Gear.lua compare): the
worn items' scores and set bonuses, random suffixes, the Battle.net armory's
items, and the slots an item can go in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from wow_forever_coach import (
    forever,
    gearsets,
    itemsuffix,
)
from wow_forever_coach import items as itemnames
from wow_forever_coach.gear.refdata import _LOCK, Reference, reference
from wow_forever_coach.gear.tables import EQUIPPED_SLOTS, MAIN, OFF, OFFHAND_INV, SLOTS_OF
from wow_forever_coach.gear.weights import score_with

# --- comparison (Gear.lua compare) -------------------------------------------


@dataclass
class Worn:
    """What is worn: per slot the item ID (or None), its info and score
    (Gear.lua refreshEquipped: an item without data still fills its slot,
    with a score of 0)."""

    ids: dict = field(default_factory=dict)
    infos: dict = field(default_factory=dict)
    scores: dict = field(default_factory=dict)
    # Slots whose item has random stats ("of the Owl") the item table can't
    # see: Polestar reads them from the client, the server can't.
    unknown: set = field(default_factory=set)

    sets: gearsets.EquippedSets | None = None

    def bonus(self, slots: tuple, *items) -> float:
        if self.sets and any(i in self.sets.by_item for i in items):
            return self.sets.value(slots, *items)
        return 0.0

    def score(self, slot: int) -> float:
        item = self.ids.get(slot)
        return self.scores.get(slot, 0) + (self.bonus((slot,), item) if item else 0.0)

    def hands(self) -> float:
        slots = (MAIN, OFF)
        return sum(self.scores.get(s, 0) for s in slots) + self.bonus(slots, *(self.ids.get(s) for s in slots))

    def changes(self, slots: tuple, *items) -> dict:
        if not self.sets or not (any(s in self.sets.equipped for s in slots)
                                 or any(i in self.sets.by_item for i in items)):
            return {}
        changes = self.sets.changes(slots, *items)
        return {"set_changes": changes} if changes else {}

    def unranked(self, slot: int) -> bool:
        # Weapon upgrades compare the two hands as one setup.
        return bool(self.unknown & {MAIN, OFF}) if slot in (MAIN, OFF) else slot in self.unknown


def worn_from(ref: Reference, items: list[dict], w: dict, real: dict | None = None) -> Worn:
    """real: {slot: {"item_id", "stats"}}, what Battle.net's equipment
    answer says each worn item really has (worn_stats()); a random-suffix
    item is scored only when its roll is known."""
    worn = Worn()
    for it in items:
        slot = it.get("slot")
        if slot not in EQUIPPED_SLOTS or not it.get("item_id"):
            continue
        info = ref.item(int(it["item_id"]))
        if random_suffix(ref, int(it["item_id"]), it.get("name"), info) or suffix_base(ref, int(it["item_id"]), info):
            got = (real or {}).get(slot) or {}
            if got.get("item_id") == int(it["item_id"]) and set(got.get("stats") or {}) - _FIXED:
                extra = {k: v for k, v in got["stats"].items() if k not in _FIXED}
                info = {**info, "stats": {**info["stats"], **extra}, "suffix": "real"}
            elif roll := itemsuffix.resolve((ref.data.get("item_stats") or {}).get("build"), info, it.get("bonus_ids")):
                suffix_name, extra = roll
                base = (ref.data.get("names") or {}).get(str(it["item_id"])) or forever.item_name(it["item_id"])
                name = f"{base} {suffix_name}" if base else it.get("name")
                info = {**info, "stats": {**info["stats"], **extra}, "suffix": "real", "name": name}
            else:
                worn.unknown.add(slot)
        worn.ids[slot] = int(it["item_id"])
        worn.infos[slot] = info
        if slot not in worn.unknown:
            worn.scores[slot] = score_with(info, w, slot == OFF, standalone=False) if info else 0
    if membership := ref.data.get("set_membership"):
        worn.sets = gearsets.EquippedSets(ref.data["set_definitions"], membership, worn.ids, w)
    return worn


_SUFFIX = re.compile(r" of (the )?[A-Z][a-z]+$")
_FIXED = {"armor", "dps"}
# Battle.net's equipment answer: slot types to inventory slots, stat types
# to the item table's stat keys (wow_forever_coach.exporter puts them in vm-wow).
BNET_SLOTS = {"head": 1, "neck": 2, "shoulder": 3, "chest": 5, "waist": 6, "legs": 7, "feet": 8, "wrist": 9,
              "hands": 10, "finger_1": 11, "finger_2": 12, "trinket_1": 13, "trinket_2": 14, "back": 15,
              "main_hand": 16, "off_hand": 17, "ranged": 18}
BNET_STATS = {"STRENGTH": "str", "AGILITY": "agi", "STAMINA": "sta", "INTELLECT": "int", "SPIRIT": "spi"}
# Peers of a random-suffix item: the same slot (a robe is a chest), the same
# quality, within this many item levels.
SUFFIX_ILVL = 2
_INV_GROUP = {20: 5}


def suffix_base(ref: Reference, item_id: int, info: dict | None) -> bool:
    """An item that rolls a random suffix ("of the Owl"): uncommon, no stat
    beyond armor or weapon damage in the item table, and no quest, craft or
    vendor source (those give fixed items; an uncommon with a proc and no
    stat is one of them)."""
    if not info or info.get("quality") != 2 or set(info.get("stats") or {}) - _FIXED:
        return False
    return only_drops(ref, item_id)


def only_drops(ref: Reference, item_id: int) -> bool:
    """No quest, craft or vendor gives the item: those give fixed items,
    so only an item that drops (or has no known source) can roll a suffix."""
    return all(s.get("kind") == "drop" for s in (ref.data.get("sources") or {}).get(str(item_id)) or [])


def _peers(ref: Reference) -> dict:
    """The stats beyond armor and damage of every fixed-stat item, by
    (slot group, quality): [(item level, stats)]."""
    with _LOCK:
        if ref.peers is None:
            peers: dict = {}
            for it in (ref.data.get("items") or {}).values():
                extra = {k: v for k, v in (it.get("stats") or {}).items() if k not in _FIXED}
                if extra:
                    inv = _INV_GROUP.get(it["inv"], it["inv"])
                    peers.setdefault((inv, it.get("quality")), []).append((it.get("ilvl") or 0, extra))
            ref.peers = peers
        return ref.peers


def likely_suffix(ref: Reference, info: dict, w: dict) -> dict:
    """The stats a random-suffix item most likely adds, for these weights.

    The item table can't say which suffix an item has (it's in the item
    link) nor which ones it can roll (the server's loot tables): scored by
    the most likely suffix, not a range, so every comparison (options,
    weapon setups, the per-slot pick) stays one number. Blizzard gives a
    suffix the stat budget of a fixed-stat item of the same slot, quality
    and level, so the likely suffix is the median, by this character's
    weights, of what those items carry beyond armor and damage: half the
    suffixes it could roll are worth less to him, half more. {} without
    peers (the item keeps its base stats)."""
    pool = _peers(ref).get((_INV_GROUP.get(info["inv"], info["inv"]), info.get("quality"))) or []
    ilvl = info.get("ilvl") or 0
    near = [st for lv, st in pool if abs(lv - ilvl) <= SUFFIX_ILVL]
    if not near:
        return {}
    near.sort(key=lambda st: (score_with({"inv": info["inv"], "class": None, "stats": st}, w, False),
                              sorted(st.items())))
    return dict(near[(len(near) - 1) // 2])


def item_for(ref: Reference, item_id: int, w: dict) -> dict | None:
    """A candidate's item table entry, a random-suffix one with its likely
    suffix (a drop or a held item: which suffix it has isn't known)."""
    info = ref.item(item_id)
    return with_likely_suffix(ref, info, w) if suffix_base(ref, item_id, info) else info


def with_likely_suffix(ref: Reference, info: dict, w: dict) -> dict:
    """The item with its likely suffix's stats added (likely_suffix)."""
    extra = likely_suffix(ref, info, w)
    return {**info, "stats": {**info["stats"], **extra}, "suffix": "likely"} if extra else info


def armory_worn(store, char: str) -> dict:
    """worn_stats() of what the store's Battle.net equipment says; {} when
    vm-wow is down or absent (the likely suffix then: worn_read says so)."""
    try:
        return worn_stats(store.character_equipment(char))
    except Exception:  # noqa: BLE001
        return {}


WORN_UNREAD = "Battle.net's equipment didn't answer. Worn items with unknown suffix stats have no score."


def worn_read(bnet: dict, worn: dict) -> dict:
    """Whether the worn items' real stats were read, in coverage's terms
    (wow_forever_coach.coverage.battlenet's entry for the character's Battle.net
    read): its state, except a read that says complete while the equipment
    came back empty, which is unknown (WORN_UNREAD)."""
    if bnet.get("state") == "complete" and not worn:
        return {**bnet, "state": "unknown", "fix": WORN_UNREAD}
    return bnet


def no_sheet(fallback: dict, worn: dict, row: dict | None = None) -> tuple[dict, str | None]:
    """A sheet whose equipped items Syndicator never saved (sheet()'s
    input): what Battle.net says it wears (armory_worn), else nothing worn,
    every slot open, so the advice is the best items for its level. `row`:
    the shipper's gear event without items, whose professions, spec and
    the rest stay. The whole set comes from Battle.net, never slot by slot:
    a sheet with items lists every slot worn, so an empty one there is
    really empty. Class, race and faction from the row, else `fallback`
    (Polestar's character sheet). Returns the row and where the worn items
    come from ("battle.net", or None: unknown)."""
    items = [{"slot": slot, "item_id": r["item_id"]} for slot, r in sorted((worn or {}).items())
             if isinstance(r.get("item_id"), int)]
    row = {**(row or {}), "items": items,
           **{k: (row or {}).get(k) or fallback.get(k) for k in ("class", "race", "faction")}}
    return row, ("battle.net" if items else None)


def battlenet_items(worn: dict) -> list[dict]:
    """The page's equipped items from Battle.net's equipment (armory_worn):
    slot, id, name, quality and item level, as build_gear gives the
    shipper's. vm-wow keeps 23 days and the store reads the last 2, so
    nothing older than Blizzard's 30 days ever shows."""
    ref = reference()
    out = []
    for slot, r in sorted((worn or {}).items()):
        iid = r.get("item_id")
        if not isinstance(iid, int):
            continue
        info = ref.item(iid) or {}
        try:
            name, quality = itemnames.shared().get(iid)
        except Exception:  # noqa: BLE001 - no name is no reason to lose the slot
            name, quality = None, info.get("quality")
        out.append({"slot": slot, "item_id": iid, "name": name, "quality": quality if quality is not None
                    else info.get("quality"), "item_level": info.get("ilvl"), "req_level": info.get("req"),
                    "enchant_id": None, "enchant": None, "slot_name": None})
    return out


# The one action that turns the estimate into upgrades over what is worn:
# the gear kind's fix in steps.json's list (wow_forever_coach.missing), the addon of
# the suggested list that saves the worn items (Altoholic).
SHEET_UNLOCK = "Tick Altoholic in AddOns at character select, log in with this character, then log out."


def unknown_worn(worn_from: str | None) -> dict:
    """What an advice made without a character sheet adds: where the worn
    items come from, whether it is an estimate, and what unlocks the rest."""
    return {"worn_from": worn_from, "estimated": worn_from is None, "unlock": SHEET_UNLOCK}


def worn_stats(rows: dict) -> dict:
    """worn_from()'s `real` from the store's Battle.net equipment
    (stores.character_equipment): {slot: {"item_id", "stats"}}."""
    out = {}
    for slot_type, r in (rows or {}).items():
        slot = BNET_SLOTS.get(str(slot_type).lower())
        if slot and isinstance(r.get("item_id"), int):
            out[slot] = {"item_id": r["item_id"],
                         "stats": {BNET_STATS[k]: v for k, v in (r.get("stats") or {}).items() if k in BNET_STATS}}
    return out


def random_suffix(ref: Reference, item_id: int, name, info: dict | None) -> bool:
    """An item worn with a random suffix ("Elder's Cloak of the Elder"):
    its item table entry holds no stat beyond armor or weapon damage, the
    suffix's stats are in the item link only. A name that only looks like
    one ("Mark of Resolution", a quest's trinket) is a fixed item when a
    quest, craft or vendor gives it (only_drops, as suffix_base)."""
    return bool(isinstance(name, str) and _SUFFIX.search(name) and info is not None
                and not (set(info["stats"]) - _FIXED) and only_drops(ref, item_id))


def options(info: dict, item_id: int, worn: Worn, w: dict, dual: bool, every_slot: bool = False) -> list[dict]:
    """Gear.lua compare's choices for a candidate: [{slot, old, new, empty}].
    Rings and trinkets replace the weaker of the two (a unique item only its
    own copy); a two-hander is weighed against main hand + off hand; a
    one-hander or an off-hand piece against a worn two-hander is scored
    alone (0 for the other hand, as with useBags off): the advice's weapon
    setups (WeaponSetups) pair it, held pieces included.
    every_slot: both ring or trinket slots, for the per-slot view."""
    inv = info["inv"]
    slots = SLOTS_OF[inv]
    as_off = inv in OFFHAND_INV
    score = score_with(info, w, as_off, standalone=False)
    out = []

    def opt(slot, old, new, empty):
        clears_hands = inv == 17 or (slot in (MAIN, OFF) and (worn.infos.get(MAIN) or {}).get("inv") == 17)
        removed = (MAIN, OFF) if clears_hands else (slot,)
        new += worn.bonus(removed, item_id)
        out.append({"slot": slot, "old": worn.hands() if clears_hands else old, "new": new,
                    "empty": bool(empty), "score": new, **worn.changes(removed, item_id)})

    if inv in (11, 12):
        a, b = slots
        group = info.get("unique_group")
        occupied = next((s for s in slots if (group and (worn.infos.get(s) or {}).get("unique_group") == group)
                         or (info.get("unique") and worn.ids.get(s) == item_id)), None)
        if occupied is not None:
            opt(occupied, worn.score(occupied), score, False)
        else:
            opt(a, worn.score(a), score, a not in worn.ids)
            opt(b, worn.score(b), score, b not in worn.ids)
            if not every_slot:
                out = [max(out, key=lambda o: (o["empty"], o["slot"] not in worn.unknown, o["new"] - o["old"]))]
    elif inv == 17:
        opt(MAIN, worn.score(MAIN) + worn.score(OFF), score, MAIN not in worn.ids and OFF not in worn.ids)
    elif inv in (13, 21) or inv in OFFHAND_INV:
        main = worn.infos.get(MAIN)
        two_hander = bool(main and main["inv"] == 17)
        if inv in (13, 21):
            if two_hander:
                opt(MAIN, worn.score(MAIN), score, False)
            else:
                opt(MAIN, worn.score(MAIN), score, MAIN not in worn.ids)
        if inv in OFFHAND_INV or (inv == 13 and dual):
            as_off_score = score if inv in OFFHAND_INV else score_with(info, w, True, standalone=False)
            if two_hander:
                opt(OFF, worn.score(MAIN), as_off_score, False)
            else:
                opt(OFF, worn.score(OFF), as_off_score, OFF not in worn.ids)
    else:
        slot = slots[0]
        opt(slot, worn.score(slot), score, slot not in worn.ids)
    for o in out:
        o["delta"] = o["new"] - o["old"]
        o["pct"] = o["delta"] / o["old"] * 100 if o["old"] > 0 and not o["empty"] else None
    return out


def compare(info: dict, item_id: int, worn: Worn, w: dict, dual: bool) -> dict:
    """Gear.lua compare: the option with the largest gain (the first on a tie)."""
    # The last slot wearing this very item (a pair of the same dagger: the off hand).
    worn_at = [s for s in SLOTS_OF[info["inv"]] if worn.ids.get(s) == item_id]
    if worn_at:
        s = worn_at[-1]
        return {"slot": s, "old": worn.score(s), "new": worn.score(s), "delta": 0, "pct": 0,
                "equipped": True, "empty": False, "score": worn.score(s)}
    best = None
    for o in options(info, item_id, worn, w, dual):
        if best is None or o["delta"] > best["delta"]:
            best = o
    if worn.unranked(best["slot"]):
        return {**best, "old": None, "delta": None, "pct": None, "equipped": False}
    return {**best, "equipped": False}


def is_upgrade(r: dict, min_level: int, level: int, min_upgrade: float) -> bool:
    """Gear.lua Gear.IsUpgrade: wearable now and at least minUpgrade percent
    better (any gain fills an empty slot)."""
    if r.get("equipped") or r["delta"] is None:
        return False
    up = r["delta"] > 0 and min_level <= level
    if up and r.get("pct") is not None:
        up = r["pct"] >= min_upgrade
    return up
