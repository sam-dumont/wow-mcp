"""Gear advice using the game's item data and the generated per-spec profiles.

What each slot holds now, the best item the character can get at its level
(and the next one coming within a few levels), the gain in percent, and where
to get it: the quest and zone, the dungeon and boss, the craft and profession.

Three data files. data/game-items.json, written by tools/game_items/ from the
Forever client's tables (docs/gear-reference.md): every weapon's and armour
piece's stats, level, slot and class rules, worked out the way the game does
(owner, 2026-11-24: "can we get them from the game data instead? We do that
already for 3D"). data/gear-reference.json, exported from a Polestar release
by tools/gear_reference/: where gear comes from (its quests, drops and
crafts; Polestar's release Codex) and the class rules (who wears what); its own item table
isn't read. The quest rewards it leaves out come from forever-db
(data/forever-reference.json `gear_quests`). Set bonuses are the client's
(data/item-sets.json, tools/game_items/sets.py); data/foreverdb-weights.json
supplies them only for an item the client has no row of its own for.
data/level-weights.json supplies all scoring profiles.
GEAR_REFERENCE_FILE points at another gear file; `off` turns gear advice off.

The score (score_with) sums each stat times its weight, "% hit"
and "% crit" lines as ratings (PCT_RATING), school damage on top of spell
power, weapon DPS for the hands (ranged for hunters), a wand's DPS where the
mode weighs it and armour. Equipped comparisons add the set thresholds
crossed by the swap. A proc or on-use effect counts as the stat
wowstats.itemeffects prices it (WoWSims Forever's level-60 value, or the
client tables' facts), never a guess: one it can't value counts zero and
says so.
The archived ForeverDB comparison has its own test. Every trainable weapon counts.
Worn random suffixes use the exact roll from the item link when available. The bags and the bank
come from the shipper's wow-bags (Syndicator): an item held there is a
candidate, its only source the bag or the bank (`held`), since getting it
again is no errand.

Nothing of Polestar's scoring is read (owner, 2026-11-24: "Ignore polestar
entirely for bis"): no weights or gear settings of its own, in the data file
or from the player's SavedVariables. Polestar's data gives the sources and
the class rules only.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import dataclasses
import hashlib
import json
import math
import os
import re
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from wowstats import (
    ahsource,
    classguide,
    crafting,
    endgame,
    forever,
    gearsets,
    itemeffects,
    itemsuffix,
    levelweights,
    quests,
    questwork,
    stores,
)
from wowstats import items as itemnames
from wowstats.analysis import kb
from wowstats.links import wowhead_url
from wowstats.money import price_text
from wowstats.rates import drop_rate
from wowstats.stores import PLAYER_LEVEL_KINDS, parse_t

_HERE = Path(__file__).resolve()
# An installed wheel carries it as wowstats/data/; a checkout has it at the root.
BUNDLED = (_HERE.parent / "data" / "gear-reference.json", _HERE.parents[1] / "data" / "gear-reference.json")
WEIGHTS_FILES = (_HERE.parent / "data" / "foreverdb-weights.json", _HERE.parents[1] / "data" / "foreverdb-weights.json")
ITEMS_FILES = (_HERE.parent / "data" / "game-items.json", _HERE.parents[1] / "data" / "game-items.json")
SETS_FILES = (_HERE.parent / "data" / "item-sets.json", _HERE.parents[1] / "data" / "item-sets.json")
# Where gear comes from, ForeverDB.net's addon data (GPL-3.0 with an attribution
# term): tools/foreverdb_sources/export.py, docs/gear-reference.md.
SOURCES_FILES = (_HERE.parent / "data" / "foreverdb" / "item-sources.json",
                 _HERE.parents[1] / "data" / "foreverdb" / "item-sources.json")

# --- Gear.lua's tables -------------------------------------------------------

# Inventory type -> equipment slot(s) (Gear.lua SLOTS_OF).
SLOTS_OF = {1: (1,), 2: (2,), 3: (3,), 5: (5,), 20: (5,), 6: (6,), 7: (7,), 8: (8,), 9: (9,), 10: (10,),
            11: (11, 12), 12: (13, 14), 16: (15,), 13: (16, 17), 21: (16,), 17: (16,), 22: (17,), 14: (17,),
            23: (17,), 15: (18,), 25: (18,), 26: (18,), 28: (18,)}
EQUIPPED_SLOTS = (1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18)
MAIN, OFF = 16, 17
RANGED_INV = {15, 25, 26}
MELEE_INV = {13, 17, 21, 22}
OFFHAND_INV = {14, 22, 23}
ANY_ARMOR_INV = {2, 11, 12, 16, 23}  # every class wears these whatever their subclass
OFFHAND_DPS = 0.5  # an off-hand weapon hits for half (ForeverDB: half its weapon-DPS part)
WAND_SUBCLASS = 19
# An item's "% hit" (or crit, dodge...) line as the rating ForeverDB scores
# it with: 10 hit rating per 1% hit, 14 crit, 12 dodge, 15 parry, 5 block.
PCT_RATING = {"hit": ("hitRating", 10), "spellHit": ("hitRating", 10), "crit": ("critRating", 14),
              "spellCrit": ("critRating", 14), "dodge": ("dodgeRating", 12), "parry": ("parryRating", 15),
              "block": ("blockRating", 5)}
# The modes the weights come in (owner, 2026-11-23): Leveling first, the default.
MODES = {"lvl": "Leveling", "pvp": "PvP", "pve": "PvE"}
DEFAULT_MODE = "lvl"
MODE_NAMES = {"lvl": "lvl", "leveling": "lvl", "levelling": "lvl", "pvp": "pvp", "pve": "pve", "raid": "pve"}
CREDIT = {"name": "wow-stats gear weights", "url": "https://github.com/sam-dumont/wow-mcp/blob/main/docs/level-weights.md",
          "text": "Weights from wow-stats"}
# Where an item comes from, when ForeverDB's data says it (every source with
# `via: foreverdb`): the licence's attribution, with its link, wherever one
# shows (wowstats.mcp.tools.call adds it as `where_source`; web/app.js
# sourceEl links it).
SOURCE_CREDIT = {"name": "ForeverDB.net", "url": "https://foreverdb.net", "text": "Source: ForeverDB.net"}
# How sure a ForeverDB source is, in the line's words (its label).
BASIS = {"s": "seen in Forever", "f": "Forever client", "k": "Classic data, may differ in Forever",
         "c": "a clue, unconfirmed"}
# Which of an item's sources to show first: what players saw in Forever, then
# the client, then Classic's data, then a clue.
LABEL_ORDER = {"s": 0, "f": 1, "k": 2, "c": 3}
# ForeverDB's availability rule: an item with no required level counts from
# its item level minus 5; a quest reward from its quest's level minus 5.
NO_REQ_BELOW = 5
QUEST_AHEAD = 5
SLOT_NAMES = {1: "Head", 2: "Neck", 3: "Shoulder", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet", 9: "Wrist",
              10: "Hands", 11: "Finger", 12: "Finger", 13: "Trinket", 14: "Trinket", 15: "Back", 16: "Main hand",
              17: "Off hand", 18: "Ranged"}
SIDES = {"alliance": 1, "horde": 2}
SOON_LEVELS = 3  # "the next one coming": within this many levels
MIN_UPGRADE = 1.0  # the least gain, in percent, that counts as an upgrade
PER_SLOT = 3  # upgrades listed per slot
# A slot whose best item at this level scores under this share of the worn
# gear's score shows no BiS, no percent and no "within reach": one plain line
# with the points instead (negligible_says). ForeverDB's formula counts
# on-use and procs as zero, so every levelling trinket scores 0-1 points and
# the top of almost nothing read "BiS" and "empty → 100%" (owner,
# 2026-11-25: Lookie's Spyglass, a healer trinket, called BiS on a Shadow
# priest at 37). Measured: those trinket slots sit at 0.1-0.7% (that priest
# 0.5%, the level-33 test priest 0.7%, the demo's past levels 35-44 0.3-0.6%);
# the lowest slot that matters is 2.0% (a trinket at 45, the demo's at 46),
# every other slot 3.9% and up.
NEGLIGIBLE_SHARE = 0.01
# What a slot holds, for the negligible line ("No trinket matters much...").
SLOT_NOUNS = {1: "helm", 2: "necklace", 3: "shoulder piece", 5: "chest piece", 6: "belt", 7: "leg piece",
              8: "pair of boots", 9: "bracer", 10: "pair of gloves", 11: "ring", 12: "ring", 13: "trinket",
              14: "trinket", 15: "cloak", 16: "weapon", 17: "weapon", 18: "ranged weapon"}
HELD = frozenset({"bags", "bank"})  # the source kinds of an item the character already has
# How hard an item is to get (owner, 2026-11-24: "weight 'is this easy' vs
# 'this is a pipe dream'. Convenience and easiness before a quarter of a
# point"), from its easiest source (source_effort), in ForeverDB's own
# buckets' words. While levelling a long shot is never a pick or an
# upgrade: it stays visible as the slot's best possible (bis_unknown), with
# its odds. At ENDGAME_LEVEL none of this applies (effort_penalty).
EFFORT = ("easy", "some effort", "hard", "long shot")
EASY, SOME, HARD, LONG_SHOT = range(4)
# What an easier item is worth against a harder one when picking a slot's
# best and ranking upgrades: a harder item wins only when it scores more
# than 1 / (1 - penalty) times the easier one: 5.3% more for "some
# effort", 17.6% more for "hard". A quarter of a point never does.
EFFORT_PENALTY = (0.0, 0.05, 0.15, 0.15)
# From this level the advice ranks on the score alone: a long shot can be the
# pick or an upgrade, its effort and odds shown (owner, 2026-11-24: the
# effort ranking holds "only during end game at lvl 60 where marginal gains
# are the norm", read as: everywhere but there). classguide.MAX_LEVEL.
ENDGAME_LEVEL = 60
# Content Forever hasn't opened (owner, 2026-11-25: "it proposes arena
# rewards for me even though it's not opened yet", then "it should be
# explicit for end game, not 'we don't know so we count as opened'"):
# endgame is shut unless the meta's endgame section opens it
# (wowstats.endgame, data/kb/endgame.json). A shut source is never a way to
# an item; an item with no other source is no candidate at all, not a
# "where: unknown". A source players saw in Forever (ForeverDB's "s") counts.
# What gear is a PvP reward besides a PvP rank's (data/kb/rules.json): the
# battleground reputations' and the PvP vendors' (the Premier rank weapons
# come from Sergeant Thunderhorn with no rank in ForeverDB's data: an "easy"
# free axe for a level 60 who never queued).
PVP_RULE = "pvp_rewards.sources"
# A drop's chance in percent: at least the first for easy, the second for
# some effort, the third for hard; under it a long shot.
DROP_EASY, DROP_SOME, DROP_HARD = 25.0, 8.0, 1.0
# The badge's colour, as the Forever Leveling BiS addon colours a worn item
# against the best one it could swap it for (v1.9.0: UI.lua Tiers.ForWorn and
# Tooltip.lua TierColor; owner, 2026-12-01: "97+ is considered bis"): the BiS
# colour from 97% of the best ("the best, or within 3% of it"), epic over
# 85%, rare over 50%, none below. The addon writes the percent at 97 to 99%
# in the BiS colour, and so do we: "BiS" only for the best itself.
TIER_BIS, TIER_EPIC, TIER_RARE = 97.0, 85.0, 50.0
BADGE_LEGEND = (
    {"tier": "bis", "label": f"BiS {TIER_BIS:g}%+",
     "says": f"the best you can get, or within {100 - TIER_BIS:g}% of it"},
    {"tier": "epic", "label": f"{TIER_EPIC:g}%+", "says": f"over {TIER_EPIC:g}% of the best you can get"},
    {"tier": "rare", "label": f"{TIER_RARE:g}%+", "says": f"over {TIER_RARE:g}% of the best you can get"},
)
STANDING_IDS = {"Neutral": 4, "Friendly": 5, "Honored": 6, "Revered": 7, "Exalted": 8}
STANDING_NAMES = {v: k for k, v in STANDING_IDS.items()} | {1: "Hated", 2: "Hostile", 3: "Unfriendly"}
# Reputation points from the start of Neutral where each tier starts (the
# game's own, as the reps' points count them).
REP_FLOOR = {4: 0, 5: 3000, 6: 9000, 7: 21000, 8: 42000}
PAIRS = ((11, 12), (13, 14))
PAIRED = {11, 12, 13, 14}


class GearError(Exception):
    """No advice: the reason says what's missing."""


@dataclass
class Reference:
    available: bool
    why: str = ""
    data: dict = field(default_factory=dict)
    # data/foreverdb-weights.json (weights_data()).
    weights: dict = field(default_factory=dict, repr=False)
    # likely_suffix's index, built on first use.
    peers: dict | None = field(default=None, repr=False, compare=False)
    # unsourced()'s list, built on first use.
    nowhere: list | None = field(default=None, repr=False, compare=False)

    @property
    def gear(self) -> dict:
        return self.data.get("gear") or {}

    def item(self, item_id) -> dict | None:
        return (self.data.get("items") or {}).get(str(item_id))

    def meta(self) -> dict:
        d = self.data
        return {"polestar": (d.get("polestar") or {}).get("version"), "tag": (d.get("polestar") or {}).get("tag"),
                "leveling": d.get("leveling"), "item_stats": d.get("item_stats"),
                "weights": dict(CREDIT)}

    def spec_weights(self, cls: str, key: str) -> dict | None:
        """Archived ForeverDB entry for research comparisons. Gameplay uses weights_for."""
        archive = self.weights if "specs" in self.weights else (weights_data() or {})
        return ((archive.get("specs") or {}).get(cls) or {}).get(key)


_LOCK = threading.Lock()
_WLOCK = threading.Lock()
_CACHE: dict[str, Reference] = {}


def reference_files() -> list[Path]:
    """The gear data files reference() tries, in order ([] when gear advice is off)."""
    setting = os.environ.get("GEAR_REFERENCE_FILE", "").strip()
    if setting.lower() == "off":
        return []
    return [Path(setting)] if setting else list(BUNDLED)


def reference() -> Reference:
    """The gear data, read once per file (GEAR_REFERENCE_FILE, else the bundled one)."""
    paths = reference_files()
    if not paths:
        return Reference(False, "gear advice is turned off (GEAR_REFERENCE_FILE=off)")
    key = "|".join(str(p) for p in paths)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        ref = Reference(False, "no gear data file (data/gear-reference.json) in this install")
        for p in paths:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("schema") == 1 and data.get("items"):
                if levelweights.data() is None:
                    ref = Reference(False, "no gear scoring profiles (data/level-weights.json) in this install")
                    break
                fdb = _read_weights(sets_only=True) or {}  # Optional item-set facts.
                game = game_items()
                if game is None:
                    ref = Reference(False, "no item data file (data/game-items.json) in this install")
                    break
                ref = Reference(True, data=with_game_items(data, game, fdb), weights=fdb)
                break
        _CACHE[key] = ref
        return ref


def with_game_items(polestar: dict, game: dict, fdb: dict) -> dict:
    """Polestar's gear data with the items from the game's own tables
    (owner, 2026-11-24: "can we get them from the game data instead?"):
    data/game-items.json, tools/game_items/export.py. Every item's stats,
    level, slot and class rules are the client's; Polestar's item table
    isn't read. Where gear comes from is ForeverDB.net's addon data first
    (data/foreverdb/item-sources.json, owner 2026-11-24: quests, vendors,
    drops with their measured chance, crafts, reputation, PvP); for an item
    it has nothing for, Polestar's sources (quest, drop, craft) and
    forever-db's quest rewards (data/forever-reference.json `gear_quests`).
    Polestar still says who wears what (`gear`). Client set membership and
    thresholds drive equipped comparisons. Standalone ladders keep the per-piece
    estimate (including ForeverDB's share for items only known from Era)."""
    items: dict[str, dict] = {}
    names: dict[str, str] = dict(polestar.get("names") or {})
    sets = fdb.get("sets") or {}
    catalog = item_sets() or {}
    client_sets = catalog.get("items") or {}
    definitions = catalog.get("sets") or {}
    era_only: list[str] = []
    old = polestar.get("items") or {}
    quest_supplies = forever.data().get("quest_supplies") or {}
    effects = itemeffects.for_items()
    for iid, e in (game.get("items") or {}).items():
        names[iid] = e["name"]
        items[iid] = {k: v for k, v in e.items() if k not in ("name", "dmg", "from")}
        # Who may wear it: the client's class mask, else Polestar's. The
        # client leaves about 50 class items open to every class (Tier 3, Atiesh,
        # the Zul'Gurub bracers: the server enforces those), Polestar knows.
        if not e.get("allow") and (old.get(iid) or {}).get("allow"):
            items[iid]["allow"] = old[iid]["allow"]
        if iid in quest_supplies:
            items[iid]["quest_supply"] = quest_supplies[iid]
        if iid in effects:  # a proc or on-use effect (wowstats.itemeffects)
            items[iid]["effect"] = effects[iid]
        if e.get("from") == "era":
            era_only.append(iid)
        if iid in client_sets:
            items[iid]["set"] = client_sets[iid]
        elif iid in sets and (not client_sets or e.get("from") == "era"):
            items[iid]["set"] = fdb_share(sets[iid])
    quests = dict(polestar.get("quests") or {})
    guide_quests = forever.data().get("guide_quests") or {}
    gear_quests = {**guide_quests, **(forever.data().get("gear_quests") or {})}
    # ForeverDB's sources first (owner, 2026-11-24); Polestar's and
    # forever-db's only for an item ForeverDB has none for.
    # Where a creature stands: ForeverDB's creature drops name the creature
    # only, Polestar's drop sources say its zone (Scorn: Scarlet Monastery).
    npc_zone = {x["npc"]: (x.get("zone"), x.get("zone_name")) for ss in (polestar.get("sources") or {}).values()
                for x in ss if x.get("kind") == "drop" and x.get("npc") and (x.get("zone") or x.get("zone_name"))}
    unavailable = set(forever.data().get("unavailable_quests") or ())

    def live(ss: list[dict]) -> list[dict]:
        return [s for s in ss if s.get("quest") not in unavailable]

    fdb_items, fdb_meta = foreverdb_sources(items, quests, gear_quests, sources_data(), npc_zone)
    fdb_items = {iid: kept for iid, ss in fdb_items.items() if (kept := live(ss))}
    sources = dict(fdb_items)
    for iid, ss in (polestar.get("sources") or {}).items():
        if iid in items and iid not in fdb_items and (kept := live(ss)):
            sources[iid] = kept
    for qid, (side, races, classes, rewards, choices) in gear_quests.items():
        mine = [str(x) for x in (*rewards, *choices) if str(x) in items and str(x) not in fdb_items]
        if not mine:
            continue
        via = {"via": "polestar-guide"} if qid in guide_quests else {}
        if qid not in quests:
            quests[qid] = _forever_quest(qid, side, races, classes, rewards, choices)
            if via:
                quests[qid]["from"] = via["via"]
        for iid in mine:
            got = sources.setdefault(iid, [])
            if not any(x.get("kind") == "quest" and str(x.get("quest")) == qid for x in got):
                got.append({"kind": "quest", "quest": int(qid), **via})
    for group in (forever.data().get("dungeon_drops") or {}, crafting.gear_sources(),
                  forever.data().get("recorded_loot") or {}):
        for iid, routes in group.items():
            if iid in items and not sources.get(iid):
                sources[iid] = routes
    for iid, ss in list(sources.items()):
        sources[iid] = client_gates(items[iid], ss)
    for iid, qid in quest_supplies.items():
        if iid in sources:
            permanent = [s for s in sources[iid] if s.get("quest") != qid]
            if permanent:
                sources[iid] = permanent
            else:
                del sources[iid]
    # All gear sources share one quest record. Fill the requirements even
    # when Polestar or a ForeverDB source installed a record first. A quest
    # done in a dungeon is that dungeon's, whoever made the record: Polestar
    # zones a quest by its giver and never flags a dungeon (Polestar v0.4.5.2
    # took over The Saltseer Captain, 95791, as Stranglethorn Vale, not a
    # dungeon quest, where forever-db puts it in The Drowned City).
    for qid in quests:
        side, races, classes = forever.quest_gates(qid)
        q = quests[qid]
        dungeon = (forever.area(forever.quest_dungeon(qid)) or {}).get("name")
        quests[qid] = {**q, "side": side if side in (1, 2) else q.get("side", 3),
                       "race": races or q.get("race", 0), "class": classes or q.get("class", 0),
                       "req": (forever.quest(qid) or {}).get("min_level") or q.get("req", 0),
                       **({"zone_name": dungeon, "dungeon": True} if dungeon else {})}
    return {**polestar, "items": items, "names": names, "sources": sources, "quests": quests,
            "era_only": era_only, "item_stats": {k: v for k, v in (game.get("source") or {}).items() if k != "tables"},
            "foreverdb": fdb_meta, "set_definitions": definitions, "set_membership": gearsets.membership(definitions)}


# Warsong Gulch's reputation by side. The client gates its gear with
# MinFactionID 0 (each side reads its own): all 127 such items in ItemSparse
# 1.60.1.71309 are sold by Kelm Hargunth or Illiyana Moonblaze, the two Warsong
# quartermasters (ForeverDB's vendors).
WSG_REPUTATION = {1: 890, 2: 889}


def client_gates(info: dict, srcs: list[dict]) -> list[dict]:
    """An item's sources with the gates the client puts on it
    (data/game-items.json `rep`, `pvp_rank`): ForeverDB lists most battleground
    and Darkspear gear as a bare vendor (Raider Gauntlets, Legionnaire's
    Band), which then read as a buy. Its quartermaster becomes that gate's.
    A vendor of the PvP rule's (Captain Dirgehammer's Premier gear) whose rank
    no source has gets a rank nobody knows: a gate, never a plain buy."""
    vendors = [s for s in srcs if s.get("kind") == "vendor"]
    if not vendors:
        return srcs
    out = list(srcs)
    rep = info.get("rep")
    if rep:
        fid, std = rep
        standing = STANDING_NAMES.get(std + 1)
        if fid:
            fids = [fid]
        else:
            fids = [WSG_REPUTATION[info["side"]]] if info.get("side") in WSG_REPUTATION else \
                list(WSG_REPUTATION.values())
        have = {str(s.get("faction")) for s in srcs if s.get("kind") == "reputation"}
        for f in fids:
            fac = forever.faction(f) or {}
            if str(f) in have:
                out = [{**s, "standing": standing} if s.get("kind") == "reputation" and str(s.get("faction")) == str(f)
                       else s for s in out]
                continue
            out.append({"via": "client", "kind": "reputation", "faction": f, "faction_name": fac.get("name"),
                        "standing": standing, "side": fac.get("side")})
        # The quartermaster sells for that reputation (is_pvp, reputation_id):
        # Warsong's own side's when the item is both sides'.
        out = [{**s, "reputation": fids[0] if len(fids) == 1 else WSG_REPUTATION.get(_SIDE.get(s.get("side")), fids[0])}
               if s.get("kind") == "vendor" and not s.get("reputation") else s for s in out]
    if not any(s.get("kind") == "pvp" for s in out):
        rank = info.get("pvp_rank")
        if rank is None and not rep and not any(s.get("reputation") for s in vendors) and any(
                str(s.get("npc")) in (_rule_value(PVP_RULE).get("vendors") or {}) for s in vendors):
            rank = 0  # a rank no data names
        if rank is not None:
            out.append({"via": "client", "kind": "pvp", "rank": rank or None})
    return out


def _forever_quest(qid: str, side, races, classes, rewards, choices) -> dict:
    fq = forever.quest(qid) or {}
    return {"name": fq.get("name"), "level": fq.get("level") or 0, "req": fq.get("min_level") or 0,
            "side": side if side in (1, 2) else 3, "zone_name": forever.quest_zone(qid), "race": races,
            "class": classes, "dungeon": forever.quest_dungeon(qid) is not None,
            "choices": list(choices), "items": list(rewards), "from": "forever-db"}


_SIDE = {"Alliance": 1, "Horde": 2}


def foreverdb_sources(items: dict, quests: dict, gear_quests: dict, data: dict | None,
                      npc_zone: dict | None = None) -> tuple[dict, dict]:
    """({item: [raw source]}, the file's source block) from
    data/foreverdb/item-sources.json, in the raw shape _source reads, each
    with `via: foreverdb` and its `label`. A quest ForeverDB names that the
    quest table hasn't is added from forever-db (its race and class masks)
    or from ForeverDB itself; `quests` is filled in place. npc_zone: {npc:
    (area id, zone name)} for creature drops ForeverDB places nowhere."""
    if not data:
        return {}, {}
    npcs, insts = data.get("npcs") or {}, data.get("instances") or {}
    out: dict[str, list] = {}
    for iid, e in (data.get("items") or {}).items():
        if iid not in items:
            continue
        if e.get("side") in _SIDE:
            items[iid]["side"] = _SIDE[e["side"]]
        raw = []
        gate = next((x.get("faction") for x in e.get("sources") or [] if x.get("kind") == "reputation"), None)
        sided, gate_side = side_of_gate(e.get("sources") or [])
        if not sided and not any(x.get("side") for x in e.get("sources") or [] if x.get("kind") == "vendor"):
            # No vendor side to keep: Classic's reputation is the only word on
            # the side (Don Julio's Band, Stormpike's Thanthaldis Snowgleam,
            # was offered to the Horde, 2026-12-07).
            sided, gate_side = side_of_gate(e.get("sources") or [], ("f", "s", "k"))
        for x in sorted(e.get("sources") or [], key=lambda x: LABEL_ORDER.get(x.get("label"), 9)):
            k, base = x.get("kind"), {"via": "foreverdb", "label": x.get("label")}
            if k == "quest":
                quest_id = int(x.get("quest") or 0)
                if quest_id <= 0:  # ForeverDB also includes unverified chain notes with ID 0.
                    continue
                q = str(quest_id)
                if q not in quests:
                    gq = gear_quests.get(q)
                    if gq:
                        quests[q] = _forever_quest(q, *gq)
                    else:
                        # A quest Forever added after forever-db's release
                        # (Saving Sunnyglade, 94877) is zoned where ForeverDB
                        # places its giver, unless a dungeon claims it.
                        fq = forever.quest(q) or {}
                        quests[q] = {"name": fq.get("name") or x.get("name"), "level": fq.get("level") or 0,
                                     "req": fq.get("min_level") or x.get("min_level") or 0,
                                     "side": _SIDE.get(x.get("side"), 3),
                                     "zone_name": forever.quest_zone(q, (x.get("giver") or {}).get("map")),
                                     "dungeon": forever.quest_dungeon(q) is not None, "from": "foreverdb"}
                raw.append({**base, "kind": "quest", "quest": quest_id})
            elif k == "drop" and not x.get("boss"):
                # Seen dropping in an instance, from no boss: a random drop
                # players saw there (Gloom Reaper in Scarlet Monastery), not
                # a reason to run that dungeon.
                inst = insts.get(str(x.get("instance"))) or {}
                raw.append({**base, "kind": "drop", "world": True, "pct": x.get("pct"),
                            "zone_name": inst.get("name") or (forever.area(forever.area_of_map(x.get("instance")))
                                                              or {}).get("name")})
            elif k == "drop":
                inst = insts.get(str(x.get("instance"))) or {}
                aid = forever.area_of_map(x.get("instance"))
                raw.append({**base, "kind": "drop", "npc": x.get("npc"), "npc_name": x.get("boss"),
                            "pct": drop_rate(x.get("pct"), x.get("kills")), "kills": x.get("kills"), "zone": aid,
                            # How many of the kills dropped it, for "seen 8 times over 17 kills".
                            **({"seen": round(x["pct"] * x["kills"] / 100)} if x.get("pct") is not None
                               and x.get("kills") else {}),
                            "instance_map": x.get("instance"),
                            "zone_name": (forever.area(aid) or {}).get("name") or inst.get("name"),
                            "raid": bool(x.get("raid"))})
            elif k in ("creature", "rare"):
                aid, zname = (npc_zone or {}).get(x.get("npc")) or (None, None)
                zname = zname or (npcs.get(str(x.get("npc"))) or {}).get("zone")
                name = x.get("name")
                if not aid and not zname and x.get("npc"):
                    # Placed nowhere upstream (forever-db 2026.11.2 has
                    # Krol'dok Stronghold's bosses with no spawn): a boss the
                    # client's encounter list names is in that dungeon.
                    known = name if name and not re.fullmatch(r"NPC \d+", str(name)) else \
                        questwork.creature(x["npc"]).get("name")
                    aid = forever.encounter_area(known)
                    if aid:
                        name, zname = known, (forever.area(aid) or {}).get("name")
                raw.append({**base, "kind": "drop", "npc": x.get("npc"), "npc_name": name,
                            "pct": x.get("pct"), "rare": k == "rare", "zone": aid, "zone_name": zname})
            elif k == "world":
                raw.append({**base, "kind": "drop", "world": True, "level_min": x.get("level_min"),
                            "level_max": x.get("level_max")})
            elif k == "craft":
                raw.append({**base, "kind": "craft", "spell": x.get("spell"), "profession": x.get("profession"),
                            "skill": x.get("skill")})
            elif k == "vendor":
                n = npcs.get(str(x.get("npc"))) or {}
                # Next to a reputation the vendor is its quartermaster: it
                # sells to the reputation's side and is that gate (is_pvp).
                raw.append({**base, "kind": "vendor", "npc": x.get("npc"), "npc_name": n.get("name"),
                            "zone_name": n.get("zone"), "map": n.get("map"), "x": n.get("x"), "y": n.get("y"),
                            "price": x.get("price"),
                            "side": gate_side if sided else x.get("side"),
                            **({"reputation": gate} if gate is not None else {})})
            elif k == "reputation":
                raw.append({**base, "kind": "reputation", "faction": x.get("faction"),
                            "faction_name": x.get("faction_name"), "standing": x.get("standing"),
                            "side": gate_side if sided else _vendor_side(e.get("sources") or [])})
            elif k == "pvp":
                raw.append({**base, "kind": "pvp", "rank": x.get("rank"), "side": x.get("side")})
            elif k in ("container", "object"):
                raw.append({**base, "kind": "container", "name": x.get("name"), "item": x.get("item"),
                            "object": k == "object", "pct": x.get("pct")})
        if raw:
            out[iid] = codex_over(iid, raw)
    src = data.get("source") or {}
    return out, {k: src.get(k) for k in ("name", "url", "build", "data_version")}


def side_of_gate(srcs: list[dict], labels: tuple = ("f", "s")) -> tuple[bool, str | None]:
    """(known, the side of the reputation an item's ForeverDB sources ask
    for: Alliance, Horde or None for a neutral one) from the client's
    Faction table (forever.faction). Not known when there is no reputation, one
    the table doesn't know, or one only Classic's data names (label k or c):
    then each source keeps ForeverDB's side.

    ForeverDB gives a vendor a side but a reputation none, and its vendor
    sides can be wrong: Theramore's quartermaster Bryanna Embreeze is the
    Horde's there, so Volunteer's Lucky Seal never reached an Alliance
    character and was offered to the Horde (2026-11-25); Ratchet's and Booty
    Bay's are too, neutral towns. Only a reputation Forever's own data
    names (f, s) decides: Classic's names one side's faction for gear both
    quartermasters sell (Rune of Duty: Warsong Outriders, seen sold by
    Silverwing's Illiyana Moonblaze). `labels` widens that when no vendor
    has a side of its own."""
    reps = [x.get("faction") for x in srcs if x.get("kind") == "reputation" and x.get("label") in labels]
    known = [forever.faction(f) for f in reps]
    if not reps or any(f is None for f in known) or len({f.get("side") for f in known}) != 1:
        return False, None
    return True, known[0].get("side")


def _vendor_side(srcs: list[dict]) -> str | None:
    """A reputation's side when the Faction table doesn't know it: its
    quartermaster's, as ForeverDB gives it (one side for every vendor)."""
    sides = {x.get("side") for x in srcs if x.get("kind") == "vendor"}
    return next(iter(sides)) if len(sides) == 1 else None


_SOURCES: list = []
_CODEX: list = []
CODEX_FILES = (_HERE.parent / "data" / "codex-drops.json", _HERE.parents[1] / "data" / "codex-drops.json")
# The two-sided 95% normal quantile: a Codex rate outside the Wilson interval
# of ForeverDB's sighting at this level disagrees with it beyond its sample.
Z95 = 1.96


def codex_drops() -> dict:
    """data/codex-drops.json (tools/codex_drops/): {"items": {item: [[creature,
    name, pct, instance map, provenance]]}, "provenance": {letter: words}},
    Polestar's Codex drop rows for the items ForeverDB saw drop from a boss,
    read once; {} without it."""
    with _WLOCK:
        if not _CODEX:
            got: dict = {}
            for p in CODEX_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1:
                    got = d
                    break
            _CODEX.append(got)
        return _CODEX[0]


def wilson(seen: int, kills: int) -> tuple[float, float]:
    """The 95% Wilson interval, in percent, of a rate seen `seen` times over `kills`."""
    p, n = seen / kills, kills
    mid = (p + Z95 * Z95 / (2 * n)) / (1 + Z95 * Z95 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95 * Z95 / (4 * n * n)) / (1 + Z95 * Z95 / n)
    return (mid - half) * 100, (mid + half) * 100


def _from_words(prov: str) -> str:
    names = (codex_drops().get("provenance") or {})
    return ", ".join(names.get(c, c) for c in prov)


def _seen_words(s: dict) -> str:
    """ForeverDB's sighting in words: "Infurnus 8 times over 17 kills"."""
    if s.get("seen") is not None and s.get("kills"):
        return f"{s['npc_name']} {s['seen']} time{'s' if s['seen'] != 1 else ''} over {s['kills']} kills"
    return s["npc_name"] + (f" over {s['kills']} kills" if s.get("kills") else "")


def codex_over(iid: str, raw: list[dict]) -> list[dict]:
    """An item's ForeverDB sources with its observed boss drops (label s)
    checked against Polestar's Codex (data/codex-drops.json), per instance.
    ForeverDB's counts of 12 to 40 kills credit loot to the wrong boss (Fang
    of Magmatus to Infurnus in the Hall of Thanes, Mograine's Might to
    Whitemane, whose kill ends their shared encounter, Deadmines trash loot
    to whichever boss died next); both are observations, so neither
    overturns the other (docs/kb.md, "Sources and licensing"), and a disagreement
    stays explicit:

    - the Codex names ForeverDB's boss: that boss, firm. A sighting without
      a rate takes the Codex's; a Codex rate outside the sighting's 95%
      Wilson interval makes the rate `uncertain`, both said.
    - the Codex names another creature there from Forever evidence (its
      `l` recordings or `e` client rows): the Codex's creature leads,
      `uncertain`, ForeverDB's sightings beside it as `observed` with what
      they saw over how many kills.
    - Codex rows from Classic data only (Questie, pfQuest, web databases)
      rank under a Forever sighting: ForeverDB's stays as it is.
    """
    rows = (codex_drops().get("items") or {}).get(str(iid))
    seen = [s for s in raw if s.get("kind") == "drop" and s.get("label") == "s" and s.get("npc_name")
            and s.get("instance_map") is not None]
    if not rows or not seen:
        return raw
    out = list(raw)
    for m in dict.fromkeys(s["instance_map"] for s in seen):
        here = [r for r in rows if r[3] == m]
        mine = [s for s in seen if s["instance_map"] == m]
        if not here:
            continue
        ids, names = {r[0] for r in here}, {r[1] for r in here}
        hit = [s for s in mine if s.get("npc") in ids or s["npc_name"] in names]
        if hit:
            for s in hit:
                r = next(r for r in here if r[0] == s.get("npc") or r[1] == s["npc_name"])
                codex = {"boss": r[1], "pct": r[2], "from": _from_words(r[4])}
                new = {**s, "codex": codex}
                if s.get("pct") is None and r[2] is not None:
                    # The Codex's rate, not counted over ForeverDB's few kills.
                    new.update(pct=r[2], kills=None, seen=None, rate_from="codex")
                elif r[2] is not None and s.get("seen") is not None and s.get("kills"):
                    lo, hi = wilson(s["seen"], s["kills"])
                    if not lo <= r[2] <= hi:
                        new["uncertain"] = True
                out = [new if x is s else x for x in out]
            continue
        lead = [r for r in here if set(r[4]) & {"l", "e"}]
        if not lead:
            continue
        r = max(lead, key=lambda r: ("e" in r[4], "l" in r[4], len(r[4]), r[2] or 0))
        codex = {"boss": r[1], "pct": r[2], "from": _from_words(r[4])}
        observed = [{"boss": x["npc_name"], "pct": x.get("pct"), "kills": x.get("kills"),
                     **({"seen": x["seen"]} if x.get("seen") is not None else {})} for x in mine]
        # The Codex's creature already a creature source (Stonemason Cloak:
        # Defias Miner, which ForeverDB credits to Rhahk'Zor too): that
        # source leads, the instance's sightings fold in.
        mob = next((s for s in out if s.get("kind") == "drop" and not any(s is x for x in seen) and not s.get("world")
                    and (s.get("npc") == r[0] or s.get("npc_name") == r[1])), None)
        # Its rate: the Codex's, or without one ForeverDB's best counted
        # sighting there, with its kills (the item drops in that run either
        # way; only the boss is in doubt).
        rated = [x for x in mine if x.get("pct") is not None]
        best = max(rated, key=lambda x: (x.get("kills") or 0, x["pct"])) if rated and r[2] is None else None
        rate = ({"pct": best["pct"], "kills": best.get("kills"), "seen": best.get("seen")} if best
                else {"pct": r[2], "kills": None, "seen": None, "rate_from": "codex"})
        lead_src = {**(mob or mine[0]), **({} if mob else {"npc": r[0], "npc_name": r[1]}), **rate,
                    "uncertain": True, "codex": codex, "observed": observed}
        first = mob or mine[0]
        out = [lead_src if s is first else s for s in out]
        out = [s for s in out if s is lead_src or not any(s is x for x in mine)]
    return out


def sources_data() -> dict | None:
    """data/foreverdb/item-sources.json (tools/foreverdb_sources/), read once."""
    with _WLOCK:
        if not _SOURCES:
            got = None
            for p in SOURCES_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and d.get("items"):
                    got = d
                    break
            _SOURCES.append(got)
        return _SOURCES[0]


_GAME: list = []
_SETS: list = []


def item_sets() -> dict | None:
    """data/item-sets.json (tools/game_items/sets.py), read once."""
    with _WLOCK:
        if not _SETS:
            got = None
            for p in SETS_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and isinstance(d.get("items"), dict):
                    got = d
                    break
            _SETS.append(got)
        return _SETS[0]


def fdb_share(share: dict) -> dict:
    """A ForeverDB set share in the client file's units: its "% hit" and
    "% crit" kept as percent, made rating (PCT_RATING: 10 and 14)."""
    per = {"hitRating": 10, "critRating": 14}
    return {k: round(v * per.get(k, 1), 4) for k, v in share.items()}


def game_items() -> dict | None:
    """data/game-items.json (tools/game_items/export.py), read once."""
    with _WLOCK:
        if not _GAME:
            got = None
            for p in ITEMS_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and d.get("items"):
                    got = d
                    break
            _GAME.append(got)
        return _GAME[0]


def _read_weights(*, sets_only: bool) -> dict | None:
    for path in WEIGHTS_FILES:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("schema") != 1:
            continue
        if sets_only and isinstance(data.get("sets"), dict):
            return {"sets": data["sets"]}
        if not sets_only and data.get("specs"):
            return data
    return None


_WEIGHTS: list = []


def weights_data() -> dict | None:
    """The archived tables, loaded only when a comparison asks for them."""
    with _WLOCK:
        if not _WEIGHTS:
            _WEIGHTS.append(_read_weights(sets_only=False))
        return _WEIGHTS[0]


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
# more, 1/speed more DPS, so a point is worth a weapon's DPS weight over a
# usual speed. ForeverDB has no weight for it; this is the Forever Leveling
# BiS addon's rule (v1.9.0 Weights.lua WeaponDamageWeight) on the weights
# this server exports to it (wowstats.gearexport): each hand's DPS weight,
# the main hand's and the off hand's (half of it, OFFHAND_DPS), over 2.4 s,
# plus the ranged DPS weight over 2.8 s, never a wand's (magic damage).
WEAPON_DAMAGE_SPEED, WEAPON_DAMAGE_RANGED_SPEED = 2.4, 2.8


def weapon_damage_weight(w: dict) -> float:
    """The weight of +1 Weapon Damage with these weights (see above)."""
    return (((w.get("dps") or 0) + w.get("ohdps", (w.get("dps") or 0) * OFFHAND_DPS)) / WEAPON_DAMAGE_SPEED
            + (w.get("rdps") or 0) / WEAPON_DAMAGE_RANGED_SPEED)


def score_with(info: dict, w: dict, as_offhand: bool = False, *, standalone: bool = True) -> float:
    """Score each stat with the selected profile. Weapon DPS on the
    weapons the weights say (ranged for hunters, `rdps`; melee for the
    rest, `dps`), an off-hand weapon's at half; a wand's DPS times the wand
    weight. "+X damage and healing" (spell power equal to healing in the
    item table) is one stat, `dmgheal`; school damage counts on top, never
    capped. "+X Weapon Damage" by weapon_damage_weight. An equip effect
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
            s += weapon_damage_weight(w) * v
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
# to the item table's stat keys (wowstats.exporter puts them in vm-wow).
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
    (wowstats.coverage.battlenet's entry for the character's Battle.net
    read): its state, except a read that says complete while the equipment
    came back empty, which is unknown (WORN_UNREAD)."""
    if bnet.get("state") == "complete" and not worn:
        return {**bnet, "state": "unknown", "fix": WORN_UNREAD}
    return bnet


def sheet_has_items(row: dict | None) -> bool:
    """The shipper's gear event lists equipped items. Without Syndicator it
    still sends one, with the professions and no item (2026-11-20);
    Altoholic's and ForeverDB's worn items come as rows of their own
    (worn_rows)."""
    return any(isinstance(i, dict) and _num(i.get("item_id")) for i in _jlist((row or {}).get("items")))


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
# the gear kind's fix in steps.json's list (wowstats.missing), the addon of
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


# --- sources -----------------------------------------------------------------


@dataclass
class Who:
    cls: str
    level: int
    side: int | None
    race_id: int | None
    professions: dict  # name (lower) -> rank
    done: set  # quest IDs handed in
    zone: str | None
    # Recipe spell IDs known per profession (lower-case name), from
    # DataStore_Crafts through the shipper's `recipes`; a profession missing
    # here is unknown, never "not learned".
    recipes: dict = field(default_factory=dict)
    skill_ranks: dict = field(default_factory=dict)  # SkillLine ID -> observed rank for equip requirements
    bags: set = field(default_factory=set)  # item IDs in the bags (wow-bags)
    # {faction id: (reaction 1-8, points from the start of Neutral)}, from
    # the Recorder's rep records and Altoholic's (reputations); None when
    # neither has sent any (unknown, never "not met").
    reps: dict | None = None
    # The PvP rank held (0-14): ForeverDB's armory snapshot, else 0 when
    # Altoholic's lifetime honorable kills are 0; None when unknown.
    pvp_rank: int | None = None
    # PvP rewards (is_pvp) count as sources: the player's toggle, default
    # off (owner, 2026-11-25: "PvP should be toggable too when leveling"),
    # always on in the PvP mode, where they are easy (pvp_mode).
    pvp: bool = False
    pvp_mode: bool = False
    today: str = ""  # YYYY-MM-DD, for closed_content
    # Where the character stands for a quest's work (wowstats.questwork):
    # its level, side, guide step, quests done and in the log.
    pos: questwork.Position | None = None


def _wing_area(area: dict, npc_id) -> dict | None:
    """The wing of a dungeon run in wings a creature stands in (its first, by
    the wings' order), as wowstats.plan.wings.split gives it; None for a
    dungeon run whole or a creature placed in none."""
    from wowstats.plan import wings

    if not npc_id or not wings.dungeon(area.get("name") or ""):
        return None
    # Static data (forever-db's area, the wings' file): once per creature and
    # process, not once per gear answer (26 a character a build, #0161).
    key = (area["name"], npc_id)
    if key not in _WINGS:
        at = wings.npc(area["name"], npc_id)
        aid = forever.area_id(area["name"])
        _WINGS[key] = next((w for _, w in wings.split(str(aid), area) if w["wing"] in at[:1]), None)
    got = _WINGS[key]
    return dict(got) if got is not None else None


_WINGS: dict[tuple, dict | None] = {}


def _source(ref: Reference, s: dict, who: Who, info: dict, item_id: int | None = None) -> dict | None:
    """One source of an item in the answer's shape, or None when this
    character can't take it (the other side's quest, another race's or
    class's, a quest already handed in), from content Forever hasn't opened
    (closed_content), or a PvP reward while PvP rewards don't count. Item-level equip requirements are checked
    by usability before any acquisition route is considered."""
    # A quest's zone as forever-db gives it: where it is done (a raid's
    # tier quest is handed in outside, its zone is the raid's).
    qz = (forever.quest(s["quest"]) or {}).get("zone") if s["kind"] == "quest" else None
    if closed_content(s, who.today or _today(), qz):
        return None
    pvp = is_pvp(s)
    if pvp and not (who.pvp or who.pvp_mode):
        return None
    tag = {"pvp": True, **({"by_playing": True} if who.pvp_mode else {})} if pvp else {}
    if s["kind"] == "quest":
        q = (ref.data.get("quests") or {}).get(str(s["quest"]))
        if not q:
            return None
        if who.side and q.get("side") in (1, 2) and q["side"] != who.side:
            return None
        if q.get("race") and who.race_id and not (q["race"] >> (who.race_id - 1)) & 1:
            return None
        bit = ((ref.gear.get("CLASSES") or {}).get(who.cls) or {}).get("bit")
        if q.get("class") and bit and not (q["class"] // bit) % 2:
            return None
        if s["quest"] in who.done:
            return None
        fq = forever.quest(s["quest"]) or {}
        # What the quest really takes (wowstats.questwork): where the route
        # does it, its chain, its foe, its dungeon; its effort is that work's.
        dungeon = (forever.area(forever.quest_dungeon(s["quest"])) or {}).get("name") if q.get("dungeon") else None
        work = questwork.facts(s["quest"], who.pos or questwork.Position(level=who.level, done=who.done),
                               level=q.get("level") or fq.get("level"),
                               dungeon=dungeon or ("a dungeon" if q.get("dungeon") else None))
        work_effort = work.pop("effort")
        return {"kind": "quest", "quest_id": s["quest"], "name": q.get("name") or fq.get("name"),
                "zone": q.get("zone_name") or forever.quest_zone(s["quest"]), "part": fq.get("part"),
                "level": q.get("level"), "req_level": q.get("req"), "dungeon": bool(q.get("dungeon")),
                "choices": len(q.get("choices") or []), "work": work,
                "work_says": questwork.says(work, who.level), "work_effort": work_effort, **_basis(s)}
    if s["kind"] == "drop":
        summon = (forever.data().get("summons") or {}).get(str(s.get("npc")))
        if summon and not who.bags.issuperset(summon["items"]):
            return None
        # Whether the zone is a dungeon or a raid, and its level range as the
        # game's Group Finder gives it (data/forever-reference.json): Forever's
        # own instances (City of Dalaran) included.
        a = forever.area(s.get("zone")) or {}
        out = {"kind": "drop", "boss": s.get("npc_name") if s.get("npc") or s.get("via") else None,
               "npc_id": s.get("npc") or None, "zone": s.get("zone_name") or a.get("name"),
               "chance_pct": s.get("pct"), "dungeon": a.get("instance") == "dungeon", **_basis(s)}
        if s.get("world"):  # a random world drop: no creature, maybe a level range
            out.update(world=True, levels_drop=[s["level_min"], s["level_max"]] if s.get("level_max") else None)
        elif s.get("npc") and not a.get("instance"):
            # A creature in the open world: its name, levels and rank from
            # forever-db (questwork.creature); ForeverDB.net names a creature
            # it has no name for "NPC 268423", which is no name.
            foe = questwork.creature(s["npc"])
            if not out["boss"] or re.fullmatch(r"NPC \d+", str(out["boss"])):
                out["boss"] = foe.get("name")
            out["zone"] = out["zone"] or foe.get("zone")
            if foe.get("name"):
                out["foe"] = {k: foe[k] for k in ("levels", "rank", "elite") if k in foe}
            # No zone and no level in the data: it spawns nowhere yet
            # (forever-db 2026.11.2 names Zalfan Moonshadow, places it nowhere).
            out["unplaced"] = not (out["zone"] or foe.get("level"))
        if summon:
            out["basis"] = ", ".join(filter(None, (out.get("basis"), summon["note"])))
        if s.get("rare"):
            out["rare"] = True
        if a.get("instance"):
            out["instance"] = a["instance"]
            if a.get("levels"):
                out["levels"] = a["levels"]
            if a.get("ideal"):  # when players go: Polestar's "For your level" starts there (wowstats.plan.vsguide)
                out["ideal"] = a["ideal"]
            # A dungeon run in wings: the wing the boss stands in, with its
            # own range (wowstats.plan.wings), so the Overview's move names
            # the Dungeons panel's line.
            w = _wing_area(a, s.get("npc"))
            if w:
                out.update(zone=w["name"], levels=w["levels"], **({"ideal": w["ideal"]} if "ideal" in w else {}))
        return out
    if s["kind"] == "craft":
        prof = s.get("profession")
        rank = who.professions.get(str(prof).lower()) if prof else None
        known = recipe_known(who, prof, s.get("spell"))
        name = (ref.data.get("names") or {}).get(str(item_id)) or forever.item_name(item_id) if item_id else None
        pattern = pattern_in_bags(who, name) if known is not True else None
        # "Make it now" needs the recipe as well as the skill: a pattern in
        # the bags is learnt first, an unknown one is a find, and with no
        # recipe list (no DataStore_Crafts) it is never claimed.
        return {"kind": "craft", "profession": prof, "skill": None, "spell_id": s.get("spell"),
                "your_rank": rank, "skill_ok": True if rank is not None and known else None,
                "known": known, "pattern_item_id": pattern,
                "can_make": rank is not None and known is True, **_basis(s)}
    # ForeverDB's other kinds: a vendor, a reputation's quartermaster, a PvP
    # rank's, a container. The other side's are left out.
    if s.get("side") and who.side and _SIDE.get(s["side"]) not in (None, who.side):
        return None
    if s["kind"] == "vendor":
        return {"kind": "vendor", "npc_id": s.get("npc"), "name": s.get("npc_name"), "zone": s.get("zone_name"),
                "map": s.get("map"), "x": s.get("x"), "y": s.get("y"), "price_copper": s.get("price") or None,
                **({"reputation_id": s["reputation"]} if s.get("reputation") else {}), **_basis(s), **tag}
    if s["kind"] == "reputation":
        return {"kind": "reputation", "faction_id": s.get("faction"), "name": s.get("faction_name"),
                "standing": s.get("standing"), **rep_check(who, s.get("faction"), s.get("standing")), **_basis(s),
                **tag}
    if s["kind"] == "pvp":
        rank = s.get("rank")
        have = who.pvp_rank
        return {"kind": "pvp", "rank": rank, "your_rank": have,
                "met": None if have is None or rank is None else have >= rank, **_basis(s), **tag}
    if s["kind"] == "container":
        return {"kind": "container", "name": s.get("name"), "container_item_id": s.get("item"),
                **({"object_id": s["object_id"]} if s.get("object_id") else {}),
                **({"zone": (forever.area(s["zone"]) or {}).get("name")} if s.get("zone") else {}),
                "object": bool(s.get("object")), "chance_pct": s.get("pct"), **_basis(s)}
    return None


# One build's _source answers (source_memo): the page builds ~26 gear
# answers a character (every spec, mode and PvP toggle), and each asked
# _source again for every source of every item, though a source's line
# depends on the character, not on the weights (0.16.0 rebuild profile: the
# gear answers were 8 of a fixture build's 11.5 s). None: outside a build.
_SOURCE_MEMO: contextvars.ContextVar[dict | None] = contextvars.ContextVar("gear_source_memo", default=None)


@contextlib.contextmanager
def source_memo():
    """Share _source's answers between the gear answers of one build
    (wowstats.views.Views.build_scope); dropped when it ends."""
    if _SOURCE_MEMO.get() is not None:
        yield
        return
    tok = _SOURCE_MEMO.set({})
    try:
        yield
    finally:
        _SOURCE_MEMO.reset(tok)


def _plain(v):
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return {f.name: _plain(getattr(v, f.name)) for f in dataclasses.fields(v)}
    if isinstance(v, (set, frozenset)):
        return sorted(map(str, v))
    if isinstance(v, dict):
        return sorted((str(k), _plain(x)) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _who_key(ref: Reference, who: Who) -> str:
    """Everything _source reads of the character (all of Who) and the
    reference's quests, as one digest."""
    return hashlib.sha1(json.dumps([_plain(who), id(ref.data.get("quests")), id(ref.gear)],
                                   default=str).encode()).hexdigest()


def _copy(x: dict | None) -> dict | None:
    """A served line the caller may change (advise adds a craft's plan): its
    own top level and nested containers."""
    if x is None:
        return None
    return {k: dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v for k, v in x.items()}


def _source_shared(memo: dict | None, wk: str, ref: Reference, s: dict, who: Who, info: dict,
                   item_id: int | None) -> dict | None:
    """_source, once per character state and source within a build. A
    character's own craft sources are new dicts each answer: worked out."""
    if memo is None or s.get("kind") == "craft":
        return _source(ref, s, who, info, item_id)
    key = (wk, id(s), item_id)
    got = memo.get(key)
    if got is None or got[0] is not s:
        got = memo[key] = (s, _source(ref, s, who, info, item_id))
    return _copy(got[1])


def _digest(v) -> str:
    return hashlib.sha1(json.dumps(_plain(v), default=str).encode()).hexdigest()


def _item_for_shared(memo: dict | None, wk: str, ref: Reference, item_id: int, w: dict) -> dict | None:
    """item_for, once per item and weights within a build: the likely suffix is the costly part."""
    if memo is None:
        return item_for(ref, item_id, w)
    info = ref.item(item_id)
    if not suffix_base(ref, item_id, info):
        return info
    key = ("item", wk, id(ref.data.get("items")), item_id)
    got = memo.get(key)
    if got is None or got[0] is not info:
        got = memo[key] = (info, with_likely_suffix(ref, info, w))
    return got[1]


def _usability_shared(memo: dict | None, uk: tuple, ref: Reference, info: dict, cls: str, level: int,
                      who: Who) -> tuple[bool, str | None, int]:
    """usability, once per item and character state (class, level, side, skill ranks) within a build."""
    if memo is None or not info:
        return usability(ref, info, cls, level, who)
    key = ("use", uk, id(ref.gear), id(info))
    got = memo.get(key)
    if got is None or got[0] is not info:
        got = memo[key] = (info, usability(ref, info, cls, level, who))
    return got[1]


def _plan_shared(memo: dict | None, ck: str, x: dict, item_id: int, crafter) -> dict | None:
    """crafting.brief(crafting.plan(...)), once per craft source and crafter state within a build."""
    if memo is None:
        return crafting.brief(crafting.plan(x, item_id, crafter))
    key = ("plan", ck, item_id, json.dumps(x, sort_keys=True, default=str))
    if key not in memo:
        memo[key] = crafting.brief(crafting.plan(x, item_id, crafter))
    return copy.deepcopy(memo[key])


def rep_check(who: Who, faction, standing) -> dict:
    """A reputation source against the character's standing: `met`,
    `your_standing` and the points still to go; `met` None when no
    reputation was ever sent (Altoholic or the Recorder), False with
    `your_standing` None for a faction the character hasn't met."""
    need = STANDING_IDS.get(str(standing or ""))
    if who.reps is None or need is None:
        return {"met": None}
    have = who.reps.get(faction) or who.reps.get(str(faction))
    if not have:
        return {"met": False, "your_standing": None}
    reaction, points = have
    out = {"met": reaction >= need, "your_standing": STANDING_NAMES.get(reaction)}
    if reaction < need and points is not None:
        out["rep_to_go"] = max(0, REP_FLOOR[need] - points)
    return out


def runs_for(pct) -> int | None:
    """Expected kills (or runs) for a drop at `pct` percent: 1 / p."""
    return max(1, round(100 / pct)) if pct else None


_RULE_VALUES: dict[str, dict] = {}


def _rule_value(name: str) -> dict:
    """A knowledge-base rule's value, read once per process (every source of
    every item asks)."""
    if name not in _RULE_VALUES:
        from wowstats.analysis import kb

        _RULE_VALUES[name] = ((kb.static_rule(name) or {}).get("value")) or {}
    return _RULE_VALUES[name]


def closed_content(s: dict, today: str, quest_zone=None) -> str | None:
    """What shut content a raw source belongs to, None when it counts
    (wowstats.endgame.closed: endgame is shut unless the meta's endgame
    section opens it, or ForeverDB.net saw the source in Forever).
    `quest_zone` is forever-db's zone name for a quest, `today` YYYY-MM-DD."""
    return endgame.closed(s, today, quest_zone)


def is_pvp(s: dict) -> bool:
    """A raw source that is a PvP reward: a PvP rank's, a battleground
    reputation's or its quartermaster's, or a PvP vendor's (PVP_RULE)."""
    k, v = s.get("kind"), _rule_value(PVP_RULE)
    if k == "pvp":
        return True
    if k == "reputation":
        return str(s.get("faction")) in (v.get("reputations") or {})
    # A vendor next to a battleground reputation is its quartermaster.
    return k == "vendor" and (str(s.get("npc")) in (v.get("vendors") or {})
                              or str(s.get("reputation")) in (v.get("reputations") or {}))


def _today() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).date().isoformat()


def _drop_effort(pct, label, harder: bool = False) -> int:
    if pct is None:
        # No rate anyone measured: seen dropping in Forever is hard; only in
        # Classic's data (never seen in Forever, a world drop's Augural
        # Shroud) a long shot.
        e = LONG_SHOT if label in ("k", "c") else HARD
    else:
        e = EASY if pct >= DROP_EASY else SOME if pct >= DROP_SOME else HARD if pct >= DROP_HARD else LONG_SHOT
        if label == "k":  # Classic's rate, never seen in Forever: one bucket harder
            e = min(LONG_SHOT, e + 1)
    return max(e, HARD) if harder else e


def effort_basis(s: dict) -> str | None:
    """Why a source's effort is what it is when no measurement says it: a
    drop with no rate (none known, or one counted over too few kills,
    wowstats.rates.drop_rate) is put at "hard" or "long shot" by
    _drop_effort, an assumption, not a measured rate. "drop rate unknown"
    (with the kills counted, when some were); None when the effort comes
    from a rate or isn't a drop's."""
    if s.get("kind") not in ("drop", "container") or s.get("chance_pct") is not None:
        return None
    n = s.get("kills")
    return "drop rate unknown" + (f" ({n} kill{'s' if n != 1 else ''} counted)" if n else "")


def source_effort(s: dict) -> int:
    """How hard one source is (EFFORT): something to buy, hand in or make,
    or already held, is easy; a drop by its chance (the rate players saw in
    Forever over Classic's); a reputation or a PvP rank by what the
    character holds."""
    k = s.get("kind")
    if k == "vendor" and s.get("pvp") and not s.get("by_playing") and not s.get("reputation_id"):
        # A PvP vendor's gear outside the PvP weights: the honor and the rank
        # it asks aren't in the data, like a rank nothing recorded. A
        # battleground reputation's quartermaster is its reputation's effort
        # (by_effort, item_effort).
        return LONG_SHOT
    if k == "ah" and s.get("affordable") is False:
        # A listing the character can't pay for yet (owner, 2026-11-25:
        # Staff of Jordan at 84g with 16g 72s in the bags): saving the gold
        # first is some effort, never "easy". Gold not known: easy.
        return SOME
    if k == "quest":
        # The quest's work (wowstats.questwork): the route's, else its
        # chain, foe, dungeon and items to bring. Without it (a source built
        # by hand), a hand-in.
        return s.get("work_effort", EASY)
    if k in ("bags", "bank", "ah", "vendor") or s.get("by_playing"):
        # by_playing: a PvP reward while the gear is scored for PvP (owner,
        # 2026-11-25: "for pvp specific gear at 60 it'll automatically come
        # from PvP so it's easy").
        return EASY
    if k == "craft":
        # The plan weighs the real state: recipe held or not, gold, the
        # auction house the other way (wowstats.crafting.effort).
        if (s.get("plan") or {}).get("effort") is not None:
            return s["plan"].get("craft_effort", s["plan"]["effort"])
        return EASY if s.get("can_make") else SOME
    if k == "drop":
        if s.get("npc_id") and (not s.get("boss") or s.get("unplaced")) and not s.get("instance"):
            # A creature nobody names or places: nothing to go and kill.
            return LONG_SHOT
        return _drop_effort(s.get("chance_pct"), s.get("label"),
                            harder=bool(s.get("world") or s.get("instance") == "raid"))
    if k == "container":
        return _drop_effort(s.get("chance_pct"), s.get("label"))
    if k == "reputation":
        if s.get("met"):
            return EASY
        need = STANDING_IDS.get(str(s.get("standing") or ""), 8)
        return SOME if s.get("met") is False and need <= STANDING_IDS["Honored"] else HARD
    if k == "pvp":
        # A rank held is some effort (the quartermaster's price); one not
        # held, or not recorded (no ForeverDB snapshot), is never an
        # errand: the best possible, said with what is missing.
        return SOME if s.get("met") else LONG_SHOT
    return SOME


def effort_penalty(effort: int, level: int) -> float:
    """The share of an item's score its effort costs it in the ranking:
    EFFORT_PENALTY while levelling, nothing at ENDGAME_LEVEL."""
    return 0.0 if level >= ENDGAME_LEVEL else EFFORT_PENALTY[effort]


def ranking_value(gain: float, score: float, effort: int, factor: float, level: int) -> float:
    """What the upgrades sort on: the gain less the effort's share of the
    item's whole score (effort_penalty), times how it fits the spec
    (gearfit's factor)."""
    return (gain - score * effort_penalty(effort, level)) * factor


def item_effort(srcs: list[dict]) -> int:
    """An item's effort: its easiest source's (an auction house listing
    makes anything easy: buy it). No source: a long shot. A vendor next to
    a reputation or a PvP rank is that gate's quartermaster (ForeverDB lists
    both: Master Sergeant's Insignia, Officer Areyn and rank 3): the gate's
    effort, not a vendor's."""
    gated = any(x["kind"] in ("reputation", "pvp") for x in srcs)
    return min((source_effort(x) for x in srcs if not (gated and x["kind"] == "vendor")), default=LONG_SHOT)


def item_effort_basis(srcs: list[dict], effort: int) -> str | None:
    """effort_basis of the item's effort: set when every source at that
    effort is a drop with no rate, so the effort is an assumption."""
    at = [x for x in srcs if source_effort(x) == effort]
    bases = [effort_basis(x) for x in at]
    return bases[0] if at and all(bases) else None


def _listing(sale: dict, money: int | None, item_id: int | None = None) -> dict:
    """An auction house source as the effort reads it: whether the
    character's gold covers it (None: the gold isn't known). `item_id`: the
    page opens the item's price history from it."""
    return {"kind": "ah", **sale, **({"item_id": item_id} if item_id is not None else {}),
            "affordable": None if money is None else (sale.get("price_copper") or 0) <= money}


def action_source(sources: list[dict], level: int | None) -> dict | None:
    """First easy or moderate acquisition the character can take at this level."""
    gated = any(s.get("kind") in ("pvp", "reputation") and s.get("met") is not True for s in sources)
    for s in sources:
        kind = s.get("kind")
        if s.get("effort") in EFFORT[HARD:] or source_effort(s) > SOME:
            continue
        if kind == "ah" and (not s.get("price_copper") or s.get("affordable") is False
                             or s.get("seen_days_ago") not in (0, 1)):
            continue
        starters = (s.get("work") or {}).get("starters") or []
        if starters and not any(w["state"] in HELD for w in starters):
            continue
        if kind == "craft" and not s.get("can_make"):
            continue
        if kind in ("reputation", "pvp") and s.get("met") is not True or kind == "vendor" and gated:
            continue
        if level is not None:
            if kind == "quest" and ((s.get("req_level") or 0) > level or (s.get("level") or 0) > level + 3):
                continue
            if kind == "drop" and s.get("levels") and s["levels"][0] > level + 3:
                continue
        return s
    return None


def by_effort(srcs: list[dict]) -> list[dict]:
    """The sources easiest first (each tagged with its `effort`, a drop
    with its expected `runs`), ForeverDB's label order among equals."""
    out = []
    gated = [source_effort(x) for x in srcs if x["kind"] in ("reputation", "pvp")]
    for x in srcs:
        e = max(source_effort(x), min(gated)) if gated and x["kind"] == "vendor" else source_effort(x)
        x = {**x, "effort": EFFORT[e]}
        if effort_basis(x):
            x["effort_basis"] = effort_basis(x)
        if x["kind"] in ("drop", "container") and x.get("chance_pct"):
            x["expected_runs"] = runs_for(x["chance_pct"])
        out.append(x)
    return sorted(out, key=lambda x: (EFFORT.index(x["effort"]), LABEL_ORDER.get(x.get("label") or "", 0)))


def _basis(s: dict) -> dict:
    """A ForeverDB source's credit and how sure it is (its label), in the
    answer: `via`, `label`, `basis` (words), and a drop's looted kills."""
    placement = {"placement": s["placement"]} if s.get("placement") else {}
    if s.get("via") in ("eg-link", "reviewed-loot"):
        basis = "seen in EG Link loot windows" if s["via"] == "eg-link" else "corroborated Forever drop"
        return {"via": s["via"], "basis": basis}
    if s.get("via") == "forever-db":
        return {"via": "forever-db", "basis": "forever-db loot table", **placement}
    if s.get("via") == "client-recipe":
        return {"via": "client-recipe", "basis": "Forever client recipe"}
    if s.get("via") == "client":
        return {"via": "client", "basis": "Forever client item data"}
    if s.get("via") == "polestar-guide":
        return {"via": s["via"], "basis": "Polestar's Library Books guide"}
    if s.get("via") == "polestar-recording":
        return {"via": s["via"], "basis": "seen in Polestar recordings", "voters": s["voters"], **placement}
    if s.get("via") != "foreverdb":
        return {}
    codex = s.get("codex")
    if codex and s.get("observed"):
        # The Codex's creature over ForeverDB's sightings of another boss
        # (codex_over): uncertain, both sources said, the sample size too.
        o = s["observed"]
        return {"via": "polestar-codex", "uncertain": True,
                "basis": f"uncertain: Polestar's Codex names {codex['boss']} ({codex['from']}); "
                         "ForeverDB.net saw it from " + "; ".join(_seen_words({**x, "npc_name": x["boss"]}) for x in o),
                "observed": o, **({"kills": s["kills"]} if s.get("kills") else {})}
    out = {"via": "foreverdb", "label": s.get("label"), "basis": BASIS.get(s.get("label") or "")}
    if s.get("reviewed"):
        out["basis"] = "earlier ForeverDB.net sighting, independently corroborated"
    if s.get("kills"):
        out["kills"] = s["kills"]
    if codex:
        # The Codex names the same boss (codex_over): its rate beside
        # ForeverDB's, or in place of a sighting without one.
        rate = f"{codex['pct']}%" if codex.get("pct") is not None else ""
        if s.get("rate_from") == "codex":
            out["basis"] += f", rate from Polestar's Codex ({codex['from']})"
            out["rate_from"] = "Polestar's Codex"
        elif s.get("uncertain"):
            out["basis"] = (f"uncertain: seen {_seen_words(s)} on ForeverDB.net, Polestar's Codex says "
                            f"{rate or 'no rate'} ({codex['from']})")
            out["uncertain"] = True
        else:
            out["basis"] += ", Polestar's Codex agrees" + (f" at {rate}" if rate else "")
    return out


def basis_words(s: dict) -> str:
    """How sure a source is, for a line: "seen in Forever", "Classic data,
    may differ in Forever"; "" for a source without a label."""
    return s.get("basis") or ""


def chance_words(s: dict) -> str:
    """A drop's chance, with the looted kills it was measured over when
    players saw it in Forever: "43.75% over 16 kills"; "" when unknown."""
    if s.get("chance_pct") is None:
        return ""
    out = f"{s['chance_pct']}%" + (f" over {s['kills']} kills" if s.get("kills") else "")
    runs = runs_for(s["chance_pct"])
    if runs and runs > 1:
        # What 1 / p means at the keyboard (owner, 2026-11-24): "about 3,333 runs".
        out += f", about {runs:,} {'runs' if s.get('instance') else 'kills'}"
    return out


def craft_status(s: dict) -> str:
    """What stands between the character and making a craft source, in
    words, for every reader (MCP, planner, coach): the skill, then the recipe.
    The reagents aren't in the data, so "make it" always says to check them."""
    if (s.get("plan") or {}).get("line"):
        return s["plan"]["line"]
    prof, need, rank = s.get("profession") or "the profession", s.get("skill"), s.get("your_rank")
    if rank is None:
        return f"a {prof} crafter makes it: buy it or ask one"
    steps = []
    if need is not None and rank < need:
        steps.append(f"reach {prof} {need} (you have {rank})")
    pattern = s.get("pattern_item_id")
    if s.get("known") is False:
        steps.append(f"learn {forever.item_name(pattern) or 'the pattern'}, in your bags" if pattern
                     else "find and learn its recipe (you don't know it)")
    elif s.get("known") is None:
        steps.append(f"learn {forever.item_name(pattern) or 'the pattern'} in your bags if you haven't" if pattern
                     else "check you know the recipe (no recipe list: Altoholic saves it)")
    if steps:
        return "first " + ", then ".join(steps)
    return f"you know the recipe and have {prof} {rank}: make it once you have the materials (not checked)"


# Recipe items are named after what they teach: "Pattern: Shadow Circlet".
RECIPE_PREFIX = re.compile(r"^(Pattern|Formula|Plans|Recipe|Schematic|Manual|Design|Technique|Tome): ")


def recipe_known(who: Who, profession, spell) -> bool | None:
    """Whether the character knows the recipe: True or False from its
    profession's recipe list, None when there is no list for it."""
    got = who.recipes.get(str(profession or "").lower())
    if got is None or not spell:
        return None
    return int(spell) in got


def pattern_in_bags(who: Who, item_name: str | None) -> int | None:
    """The ID of a recipe item in the bags that teaches `item_name`."""
    if not item_name:
        return None
    for i in sorted(who.bags):
        n = forever.item_name(i) or ""
        if RECIPE_PREFIX.match(n) and RECIPE_PREFIX.sub("", n) == item_name:
            return i
    return None


def _says(q: dict) -> tuple:
    return bool(q.get("zone")), bool(q.get("boss")), -(q.get("req_level") or 0)


def _same(x: dict):
    """What makes two sources the same line for a player: a quest by its
    name (the data has some quests twice, a copy with no zone under another
    ID), a drop by its boss and zone, a craft by its recipe."""
    if x["kind"] == "quest":
        return ("quest", x.get("name") or x.get("quest_id"))
    if x["kind"] == "drop":
        return ("drop", x.get("boss") or "", x.get("zone") or "")
    if x["kind"] == "craft":
        return ("craft", x.get("profession"), x.get("spell_id") or x.get("skill"))
    return (x["kind"], x.get("npc_id") or x.get("faction_id") or x.get("rank") or x.get("name"))


def _dedupe(srcs: list[dict]) -> list[dict]:
    """One line per source as the player reads it; of two copies, the one
    that says the most (a zone, a boss)."""
    best: dict = {}
    out: list[dict] = []
    for x in srcs:
        k = _same(x)
        if k not in best:
            best[k] = x
            out.append(x)
        elif _says(x) > _says(best[k]):
            out[out.index(best[k])] = x
            best[k] = x
    return out


def tradeable(info: dict) -> bool:
    """Whether a drop of this item can reach the auction house: it binds when
    equipped or used (the client's ItemSparse Bonding, data/game-items.json
    `bind`). An item that never binds isn't claimed: no `bind` is also what
    a file from before the column says."""
    return info.get("bind") in ("equip", "use")


def buyable(info: dict, level: int) -> bool:
    """Whether an auction house listing of this item's ID is an upgrade to
    buy at this level. Not an uncommon or better item whose only stats are
    armor or weapon damage: a random-suffix base ("of the Owl" lives in the
    link, and the ID's price is the cheapest suffix listed). Not an item
    with no required level in the item table (Forever's own items, many
    endgame ones) before the level it counts from (available_level)."""
    if (info.get("quality") or 0) >= 2 and not (set(info.get("stats") or {}) - _FIXED):
        return False
    return bool(info.get("req")) or available_level(info) <= level


def _source_level(src: dict) -> int:
    """ForeverDB's quest rule: a reward counts once its quest is at most
    QUEST_AHEAD levels above (the game lets some be taken ten levels early,
    nobody does them there), and never before the quest can be taken."""
    if src["kind"] != "quest":
        return 0
    return max(src.get("req_level") or 0, (src.get("level") or 0) - QUEST_AHEAD)


def gates(at: int, level: int, sources: list[dict]) -> list[dict]:
    """What stands between the character and the item, each with what it
    needs and what he has: the level to wear it (or to take its quest), and
    for an item only a craft gives, the profession's skill when he has the
    profession ("skill", Icy Cloak: Tailoring 200, he has 119) or a crafter
    or the auction house when he hasn't ("buy", not a wait). A vendor's price
    is no gate; an item only a reputation or a PvP rank gives never gets
    here (a long shot: item_effort)."""
    out = []
    if at > level:
        out.append({"kind": "level", "need": at, "have": level})
    crafts = [s for s in sources if s["kind"] == "craft"]
    if crafts and len(crafts) == len(sources) and not any(s.get("can_make") for s in crafts):
        s = min(crafts, key=lambda s: (s.get("skill") or 0) - (s.get("your_rank") or 0))
        if s.get("your_rank") is None:
            kind = "skill" if (s.get("plan") or {}).get("bind_on_pickup") else "buy"
            out.append({"kind": kind, "profession": s.get("profession"), "need": s.get("skill"), "have": None})
            return out
        if s.get("skill") is not None and s["your_rank"] < s["skill"]:
            out.append({"kind": "skill", "profession": s.get("profession"), "need": s.get("skill"),
                        "have": s["your_rank"]})
        # The recipe: learnt from the pattern in the bags, or still to find.
        # Without a recipe list or a verified rank, ask the player to check.
        if s.get("known") is False:
            learn = (s.get("plan") or {}).get("learn") or {}
            kind = "learn" if s.get("pattern_item_id") else "recipe"
            if learn.get("kind") == "trainer":
                kind = "trainer_recipe"
            out.append({"kind": kind,
                        "profession": s.get("profession"), "need": s.get("pattern_item_id"), "have": None})
        elif s.get("known") is None and (s.get("skill") is None or s["your_rank"] >= s["skill"]):
            out.append({"kind": "check_recipe", "profession": s.get("profession"), "need": None, "have": None})
    return out


def in_zone(src: dict, zone: str | None) -> bool:
    """A source in the zone the character is in now: the advice's `here`,
    gear_options' `in_current_zone`, one rule."""
    return bool(zone and src.get("zone") and src["zone"].lower() == zone.lower())


# --- the character sheet -----------------------------------------------------


def _jlist(v) -> list:
    if isinstance(v, list):
        return v
    try:
        v = json.loads(v or "[]")
    except (TypeError, ValueError):
        return []
    return v if isinstance(v, list) else []


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def sheet(row: dict, fallback: dict | None = None) -> dict:
    """advise()'s sheet from a stored wow-gear event (its lists arrive as
    JSON strings); class, race and faction fall back to `fallback`."""
    fb = fallback or {}
    items = [i for i in _jlist(row.get("items")) if isinstance(i, dict)]
    for i in items:
        for k in ("slot", "item_id"):
            i[k] = _num(i.get(k))
    return {
        "items": items,
        "professions": [p for p in _jlist(row.get("professions")) if isinstance(p, dict)],
        "spec": row.get("spec") or None, "spec_from": row.get("spec_from") or None,
        # Talents come from Battle.net only (Views puts them in); an old
        # sheet's SimBench `talents` stays stored, unread.
        "talents": None,
        "recipes": [r for r in _jlist(row.get("recipes")) if isinstance(r, dict)],
        "class": row.get("class") or fb.get("class"), "race": row.get("race") or fb.get("race"),
        "faction": row.get("faction") or fb.get("faction"),
    }


# What a sheet or a bags event may lack and an older one still says: a
# shipper from 0.7.0 leaves `items` out when Syndicator didn't know the
# character on that run, and `bank` when Syndicator holds no bank (never
# opened, or its cache lost). Older shippers sent [] for both.
SHEET_PARTS = ("items",)
BAGS_PARTS = ("bags", "bank")
# Each part's counts ([item ID, count] pairs, shippers after 0.11.2) ride with
# its ID list in the same event: read from the row the list came from,
# never a part of their own (coverage.py counts the lists only).
BAGS_COUNTS = {"bags": "bags_n", "bank": "bank_n"}
# The stored events the advice needs, after a character filter: the sheet
# in force and, for each part, the newest sheet that has it
# (stores.in_force), for pick_sheet; the bags and bank in force, for
# advise(held=...) through newest_bags.
SHEET_FIELDS = "_time, at_basis, source_id, items, professions, recipes, spec, spec_from, class, race, faction"
HELD_FIELDS = "_time, at_basis, source_id, feed, bags, bank, bags_n, bank_n"


# Worn items come from three addons, each read apart (owner, 2026-11-29:
# Altoholic's replace Syndicator's on the suggested list): Syndicator's
# sheet (wow-gear, no `source`), Altoholic's DataStore_Inventory (wow-gear
# with source altoholic: the items and their item level, nothing else) and
# ForeverDB's armory snapshot (wow-foreverdb kind gear: [[slot, item id,
# enchant id, item level]], every worn slot). pick_sheet takes the items of
# the newest read of any of them, the state history's rule (the newest
# information first: wowstats.analysis.state._rank), and the rest of the
# sheet (professions, spec, class) from the newest Polestar/Syndicator
# sheet; where the sources' newest reads differ on a slot it says so with
# both (`items_differ`).
ITEMS_ONLY = ("altoholic", "foreverdb")
WORN_NAMES = {"syndicator": "Syndicator", "altoholic": "Altoholic", "foreverdb": "ForeverDB"}
FDB_GEAR = 'feed:="wow-foreverdb" kind:="gear"'


def worn_source(r: dict) -> str:
    """Which addon a worn-items row came from: Syndicator's sheets carry no `source`."""
    s = r.get("source")
    return s if s in ITEMS_ONLY else "syndicator"


def foreverdb_gear_row(r: dict) -> dict:
    """ForeverDB's armory snapshot as a wow-gear row with items only (the
    shape build_gear and advise read): names and quality from the item
    tables, the item level ForeverDB saved."""
    ref = reference()
    items = []
    for x in _jlist(r.get("items")):
        if not (isinstance(x, list) and len(x) >= 2 and isinstance(_num(x[0]), int) and isinstance(_num(x[1]), int)):
            continue
        slot, iid = _num(x[0]), _num(x[1])
        info = ref.item(iid) or {}
        try:
            name, quality = itemnames.shared().get(iid)
        except Exception:  # noqa: BLE001 - no name is no reason to lose the slot
            name, quality = None, None
        ench = _num(x[2]) if len(x) > 2 else None
        ilvl = _num(x[3]) if len(x) > 3 else None
        details = x[4] if len(x) > 4 and isinstance(x[4], dict) else {}
        items.append({"slot": slot, "slot_name": SLOT_NAMES.get(slot), "item_id": iid,
                      **({"bonus_ids": details["bonus_ids"]} if isinstance(details.get("bonus_ids"), list) else {}),
                      "name": details.get("name") or name or forever.item_name(iid),
                      "quality": quality if quality is not None else info.get("quality"),
                      "item_level": ilvl or info.get("ilvl"), "req_level": info.get("req"),
                      "enchant_id": ench if isinstance(ench, int) else None})
    rated = [i["item_level"] for i in items if i["slot"] not in (4, 19) and i["item_level"]]
    return {k: r[k] for k in ("_time", "_t", "at_basis", "source_id", "char") if k in r} | {
        "feed": "wow-gear", "source": "foreverdb", "items": items,
        "item_level": round(sum(rated) / len(rated), 1) if rated else None}


def worn_rows(rows: list[dict]) -> list[dict]:
    """The rows pick_sheet reads among one character's stored events: every
    wow-gear row, and ForeverDB's armory snapshots as wow-gear rows."""
    fdb = [foreverdb_gear_row(r) for r in rows if r.get("feed") == "wow-foreverdb" and r.get("kind") == "gear"]
    return [r for r in rows if r.get("feed") == "wow-gear"] + [r for r in fdb if r["items"]]


def sheet_rows(read, cf: str, fields: str = SHEET_FIELDS) -> list[dict]:
    """The gear sheet's rows in force for pick_sheet: Syndicator's and
    Polestar's sheets (stores.in_force), and the newest items of Altoholic
    and of ForeverDB."""
    tail = f"| {stores.SNAPSHOT_SORT} | limit 1"
    rows = stores.in_force(read, f'feed:="wow-gear" {cf} -source:="altoholic"', fields, SHEET_PARTS)
    rows += read(f'feed:="wow-gear" {cf} source:="altoholic" items:* | fields _time, at_basis, source_id, source, '
                 f'items, item_level {tail}')
    return rows + worn_rows(read(f'{FDB_GEAR} {cf} items:* | fields _time, at_basis, source_id, feed, kind, items '
                                 f'{tail}'))


def held_rows(read, cf: str) -> list[dict]:
    """The bags and bank rows in force (stores.in_force) for newest_bags."""
    return stores.in_force(read, f'feed:="wow-bags" {cf}', HELD_FIELDS, BAGS_PARTS)


def _worn(r: dict) -> dict[int, int]:
    return {s: i for x in _jlist(r.get("items")) if isinstance(x, dict)
            and isinstance(s := _num(x.get("slot")), int) and isinstance(i := _num(x.get("item_id")), int)}


def items_differ(rows: list[dict]) -> list[dict]:
    """The slots where the newest worn items of two sources differ:
    [{slot, slot_name, values: [{source, name, item_id}]}], a source that
    lists nothing in a slot saying null. One source, or all agreeing: []."""
    newest: dict[str, dict] = {}
    for r in sorted((r for r in rows if sheet_has_items(r)), key=stores.snapshot_rank, reverse=True):
        newest.setdefault(worn_source(r), r)
    if len(newest) < 2:
        return []
    worn = {s: _worn(r) for s, r in newest.items()}
    out = []
    for slot in sorted(set().union(*worn.values())):
        got = {s: w.get(slot) for s, w in worn.items()}
        if len(set(got.values())) > 1:
            out.append({"slot": slot, "slot_name": SLOT_NAMES.get(slot), "values": [
                {"source": s, "name": WORN_NAMES[s], "item_id": got[s]} for s in sorted(got)]})
    return out


def pick_sheet(rows: list[dict]) -> dict | None:
    """The gear sheet in force among wow-gear rows (worn_rows, sheet_rows),
    None without one: the newest Polestar/Syndicator sheet, with the items
    of the newest read of any source (`items_from`: its addon) and
    `items_differ` where two sources' newest reads disagree."""
    full = [r for r in rows if r.get("source") not in ITEMS_ONLY]
    sheet = stores.newest_with(full or rows, ())
    if sheet:
        items_row = stores.part_rows(rows, SHEET_PARTS).get("items")
        if items_row:
            sheet["items"] = items_row["items"]
            sheet["part_at"] = {"items": items_row.get("_time")}
            sheet["items_from"] = worn_source(items_row)
            if items_row.get("item_level") not in (None, ""):
                sheet["item_level"] = items_row["item_level"]
            sheet["items_differ"] = items_differ(rows)
        else:
            sheet.pop("items", None)
        # Ammo belongs to the very same observation as the outfit. A later
        # professions-only row can carry that outfit forward; changing or
        # emptying the ammo slot on a newer outfit supersedes the old stack
        # (Altoholic and ForeverDB save no ammo: their newer read drops it).
        if (items_row or {}).get("ammo_item_id"):
            sheet["ammo_item_id"] = items_row["ammo_item_id"]
        else:
            sheet.pop("ammo_item_id", None)
    return sheet or None


# --- the advice --------------------------------------------------------------


def effect_note(info: dict | None, w: dict | None, as_offhand: bool = False) -> dict:
    """{"effect": the item card's line} for an item with a proc or on-use effect, else {}:
    the value of the hand it is scored in, and only the stats these weights count."""
    if not (info and info.get("effect") and w):
        return {}
    v = itemeffects.value(info["effect"], w.get("_spec"), as_offhand, w.get("_fights"), w.get("_level"))
    return {"effect": itemeffects.note(v, lambda k: stat_weight(w, k))}


# What kind of weapon or armour an item is, by (ItemClass, ItemSubClass): the
# client's ItemSubClass names (DisplayName_lang; VerboseName_lang for the one-
# and two-handed pair) at Forever 1.60.1.71309, lower-cased. A rogue's main
# hand turns on "dagger" (Tail Spike, 2026-12-08). Rings, necks, trinkets
# and cloaks' "Miscellaneous" aren't a type.
ITEM_TYPES = {
    (2, 0): "one-handed axe", (2, 1): "two-handed axe", (2, 2): "bow", (2, 3): "gun", (2, 4): "one-handed mace",
    (2, 5): "two-handed mace", (2, 6): "polearm", (2, 7): "one-handed sword", (2, 8): "two-handed sword",
    (2, 10): "staff", (2, 11): "one-handed exotic", (2, 12): "two-handed exotic", (2, 13): "fist weapon",
    (2, 15): "dagger", (2, 16): "thrown", (2, 17): "spear", (2, 18): "crossbow", (2, 19): "wand",
    (2, 20): "fishing pole", (4, 1): "cloth", (4, 2): "leather", (4, 3): "mail", (4, 4): "plate",
    (4, 6): "shield", (4, 7): "libram", (4, 8): "idol", (4, 9): "totem",
}


def item_type(info: dict | None) -> str | None:
    """ITEM_TYPES of an item table entry: "dagger", "plate"; None when it has none."""
    return ITEM_TYPES.get(((info or {}).get("class"), (info or {}).get("subclass")))


def _item_out(ref: Reference, item_id: int, info: dict | None, name: str | None = None,
              w: dict | None = None, as_offhand: bool = False) -> dict:
    names = ref.data.get("names") or {}
    # A held item may have no source in Polestar's data, so no name there.
    # A likely suffix (likely_suffix) is a score, not stats to show: the
    # item's own stats then, and random_suffix says its score is a guess.
    likely = bool(info and info.get("suffix") == "likely")
    shown = ref.item(item_id) if likely else info
    return {"item_id": item_id, "name": name or names.get(str(item_id)) or forever.item_name(item_id),
            "quality": info.get("quality") if info else None, "item_level": info.get("ilvl") if info else None,
            "req_level": (info.get("req") or None) if info else None,
            **({"type": tp} if (tp := item_type(info)) else {}),
            "stats": dict(shown.get("stats") or {}) if shown else {}, "random_suffix": likely,
            **({"conditional": shown["conditional"]} if shown and shown.get("conditional") else {}),
            **effect_note(info, w, as_offhand)}


def _r(v, n=1):
    return None if v is None else round(v, n)


@dataclass
class _Ctx:
    cls: str
    level: int
    key: str
    how: str
    w: dict
    scoring: dict | None
    dual: bool
    who: Who
    worn: Worn
    worn_names: dict
    points: int | None = None  # talent points in the spec's tree (gearfit.capstone)
    mode: str = DEFAULT_MODE
    style: str = "any"  # ForeverDB's weapon style for the spec (WeaponSetups)


def _context(ref: Reference, sheet: dict, level, zone: str | None, done, spec: str | None,
             weights: str | None, mode: str | None = None, pvp: bool = False, log=None,
             route: dict | None = None, fights: dict | None = None, bank: bool = False) -> _Ctx:
    """What advise() and instance_loot() score with: the class, the spec's
    weights in the mode, what is worn. bank: PvE asked before 60 scores with
    the spec's level-60 PvE weights (bank_scoring), the items still the ones
    the character can use now and soon."""
    if not ref.available:
        raise GearError(ref.why)
    cls = class_token(sheet.get("class"))
    if not cls or cls not in (ref.gear.get("CLASSES") or {}):
        raise GearError("no class on the character sheet yet" if not cls else f"no stat weights for {cls}")
    if not level:
        raise GearError("no level for this character yet")
    level = int(level)
    key, how = resolve_spec(ref, cls, sheet, spec, weights)
    asked = mode_key(mode)
    mode = mode_at_level(mode, level)
    w, scoring = (bank_scoring(ref, cls, key) if bank and asked == "pve" and level < ENDGAME_LEVEL
                  else weights_for(ref, cls, key, mode, level))
    if w is None:
        raise GearError(f"no stat weights for {cls} {key}")
    # The character's own fights (wowstats.itemeffects.measures), for the
    # effects whose worth depends on the hits it takes; None: not counted.
    w["_fights"] = fights
    w["_level"] = level
    from wowstats import gearfit

    points = gearfit.spec_points(ref, cls, key, sheet)
    race_id = classguide.race_bit(sheet.get("race"), sheet.get("faction")).bit_length() or None
    prof = (ref.gear.get("PROFICIENCY") or {}).get(cls)
    dual = can_dual_wield(prof, level)
    who = Who(cls=cls, level=level, side=SIDES.get(str(sheet.get("faction") or "").lower()), race_id=race_id,
              professions={str(p.get("name") or "").lower(): p.get("rank") for p in sheet.get("professions") or []
                           if p.get("name") and isinstance(p.get("rank"), (int, float))},
              skill_ranks={int(sid): int(p["rank"]) for p in sheet.get("professions") or []
                          if (sid := _num(p.get("skill_id")) or crafting.line_of(p.get("name")))
                          and isinstance(p.get("rank"), (int, float))},
              done=set(done or ()), zone=zone, recipes=recipe_lists(sheet.get("recipes")),
              reps=sheet.get("reps"), pvp_rank=sheet.get("pvp_rank"), pvp=bool(pvp), pvp_mode=mode == "pvp",
              today=_today())
    side = next((k.title() for k, v in SIDES.items() if v == who.side), None)
    who.pos = questwork.Position(level=level, side=side, guide=(route or {}).get("guide"),
                                 step=(route or {}).get("step"), done=who.done, log=set(log or ()))

    items = [i for i in sheet.get("items") or [] if isinstance(i, dict)]
    worn = worn_from(ref, items, w, sheet.get("worn_stats"))
    worn_names = {i.get("slot"): (worn.infos.get(i.get("slot")) or {}).get("name") or i.get("name") for i in items}
    return _Ctx(cls, level, key, how, w, scoring, dual, who, worn, worn_names, points, mode,
                (scoring or {}).get("style") or "any")


def recipe_lists(rows) -> dict[str, set]:
    """The shipper's `recipes` ([{profession, known: [spell IDs]}], from
    DataStore_Crafts) -> {profession (lower case): known spell IDs}. Only a
    profession whose recipe window was scanned is listed."""
    out: dict[str, set] = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("profession") and isinstance(r.get("known"), list):
            out[str(r["profession"]).lower()] = {int(n) for x in r["known"] if isinstance(n := _num(x), int)}
    return out


def _json_list(v):
    """A list as the store holds it (a JSON string after /ingest), else None."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return v if isinstance(v, list) else None


def item_counts(v) -> dict[int, int] | None:
    """A wow-bags `bags_n`/`bank_n` ([[item ID, count], ...]) -> {item ID:
    count}, None when the event has none (a shipper before the counts):
    unknown, never zero."""
    pairs = _json_list(v)
    if pairs is None:
        return None
    out: dict[int, int] = {}
    for p in pairs:
        if isinstance(p, list) and len(p) == 2 and isinstance(i := _num(p[0]), int) \
                and isinstance(n := _num(p[1]), int) and n > 0:
            out[i] = out.get(i, 0) + n
    return out


def newest_bags(rows: list[dict]) -> dict | None:
    """The newest wow-bags event's items ({bags, bank, counts, t, at}),
    None when the shipper never sent one (before 0.3.2, or no Syndicator).
    `bags`/`bank` are sorted item IDs; `counts` is {bags, bank}: each
    {item ID: count} from the same event as its list, None when that event
    has no counts (a shipper before them) or the list itself is unknown.
    `t` is the newest event's time, `at` each part's own ({bags, bank}:
    _time): a bank from an older event keeps that event's time (review 6)."""
    mine = [r for r in rows if r.get("feed") == "wow-bags"]
    r = stores.newest_with(mine, BAGS_PARTS)
    if not r:
        return None
    src = stores.part_rows(mine, BAGS_PARTS)
    ids, counts = {}, {}
    for k in BAGS_PARTS:
        v = _json_list(r.get(k))
        # Never read (no list): unknown, not empty (evidence property (e)).
        ids[k] = sorted({int(n) for x in v if isinstance(n := _num(x), int)}) if v is not None else None
        counts[k] = item_counts((src.get(k) or {}).get(BAGS_COUNTS[k])) if ids[k] is not None else None
    return {**ids, "counts": counts, "t": parse_t(r.get("_time")).timestamp(), "at": dict(r.get("part_at") or {})}


def held_items(held: dict | None) -> list[dict]:
    """One row per item the bags or the bank hold (newest_bags' answer):
    {item_id, name, bags, bank, total}, by item id. `bags`/`bank` are the
    counts there (0 when the list is known and lacks it), None when that
    container's counts are unknown (a shipper before them, or a bank never
    opened). `total` is bags + bank over the containers read; None when a
    container read has no counts."""
    if not held:
        return []
    counts = held.get("counts") or {}
    ids = sorted(set(held.get("bags") or ()) | set(held.get("bank") or ()))
    out = []
    for i in ids:
        row = {"item_id": i, "name": forever.item_name(i)}
        known = True
        for k in BAGS_PARTS:
            c = counts.get(k)
            if held.get(k) is None:
                row[k] = None
            elif c is None:
                row[k] = None if i in held[k] else 0
                if row[k] is None:
                    known = False
            else:
                # In the list but not in the counts: one (a slot without a count).
                row[k] = c.get(i, 1 if i in held[k] else 0)
        row["total"] = (row["bags"] or 0) + (row["bank"] or 0) if known else None
        out.append(row)
    return out


def is_held(u: dict) -> bool:
    """An upgrade the character already has in its bags or bank, with the
    other hand's part too when it is a weapon setup."""
    w = u.get("with") or {}
    partner = w.get("kind") != "get" or all(s.get("kind") in HELD for s in w.get("sources") or [{}])
    return bool(u.get("sources")) and u["sources"][0].get("kind") in HELD and partner


def on_sale(u: dict) -> bool:
    """An upgrade the auction house sells now (wowstats.ahsource)."""
    return any(s.get("kind") == "ah" for s in u.get("sources") or [])


def needs_partner(u: dict) -> bool:
    """The displayed weapon gain requires another item absent from recorded holdings."""
    w = u.get("with") or {}
    return w.get("kind") == "get" and not any(s.get("kind") in HELD for s in w.get("sources") or ())


def affordable_listing(u: dict) -> dict | None:
    return next((s for s in u.get("sources") or () if s.get("kind") == "ah" and s.get("price_copper")
                 and s.get("affordable") is True and s.get("seen_days_ago") in (0, 1)), None)


def unmet_gate(u: dict) -> dict | None:
    """The reputation or PvP rank source the item's vendor sells behind, when
    the character doesn't hold it or no record says so (`met` not True): a
    quartermaster's price is no buy until then (Rumpled Kilt, Ratchet
    Friendly, 2026-12-08)."""
    return next((s for s in u.get("sources") or () if s.get("kind") in ("pvp", "reputation")
                 and s.get("met") is not True), None)


def gate_text(g: dict) -> str:
    """The gate unmet_gate() found, in words: what to hold and where the character stands."""
    if g["kind"] == "reputation":
        return f"{g.get('standing') or 'a standing'} with {g.get('name') or 'a faction'}{rep_words(g)}"
    rank = f"at PvP rank {g['rank']}" if g.get("rank") is not None else "at a PvP rank the data doesn't name"
    return rank + pvp_words(g)


def acquisition(u: dict, level: int | None, money: int | None = None) -> dict:
    """What realizes the displayed gain. Wear level and the score of a possible setup stay separate."""
    if u.get("now") is False or (level is not None and (u.get("level") or 0) > level):
        return {"kind": "level", "immediate": False}
    if needs_partner(u):
        return {"kind": "pair", "immediate": False, "requires_item": u["with"].get("name"),
                "requires_item_id": u["with"].get("item_id")}
    sources = u.get("sources") or []
    if is_held(u):
        return {"kind": sources[0]["kind"], "immediate": True}
    for s in sources:
        if s.get("kind") == "craft" and s.get("can_make"):
            p = s.get("plan") or {}
            mats = p.get("materials") or {}
            if mats.get("counts_known") and mats.get("items") and mats["covered"] == mats["items"]:
                return {"kind": "craft", "immediate": True, "cost_copper": 0}
    priced = []
    if listing := affordable_listing(u):
        priced.append((listing["price_copper"], "ah"))
    if money is not None and not unmet_gate(u):
        priced.extend((s["price_copper"], "vendor") for s in sources if s.get("kind") == "vendor"
                      and s.get("price_copper") and s["price_copper"] <= money and source_effort(s) <= SOME)
    if priced:
        price, kind = min(priced)
        return {"kind": kind, "immediate": True, "cost_copper": price}
    return {"kind": "plan", "immediate": False}


def label_acquisition(u: dict, level: int, money: int | None) -> None:
    u["acquisition"] = acquisition(u, level, money)
    if needs_partner(u):
        # The listing pays for one part. The other part's points cannot be bought at that price.
        for s in u.get("sources") or ():
            if s.get("kind") == "ah":
                s["gain_per_gold"] = None


def action_order(u: dict) -> tuple:
    """Owned upgrades first. For immediate acquisitions, compare gain per copper spent."""
    a = u.get("acquisition") or acquisition(u, None)
    if a["kind"] in HELD:
        return (0, -(u.get("gain") or 0))
    if a["immediate"]:
        price = a.get("cost_copper") or 0
        gain = u.get("gain") or 0
        return (1, bool(price), -(gain / price if price else gain), -gain)
    return (3,) if a["kind"] in ("pair", "level") else (2,)


def held_where(held: dict | None) -> dict[int, str]:
    """item ID -> "bags" or "bank" from a wow-bags event's lists
    (wowstats.plan.facts.newest_bags' shape); the bags win when both hold it."""
    out: dict[int, str] = {}
    for k in ("bank", "bags"):
        for i in (held or {}).get(k) or []:
            if (n := _num(i)) is not None:
                out[int(n)] = k
    return out


# Names of items that were never meant to be worn (test, placeholder and
# creature-only rows the client's tables keep).
_NOT_LOOT = re.compile(r"^\(?OLD|^(?i:monster|deprecated|qa ?test|\[ph|placeholder|unused|test(?!ament))"
                       r"|(?i:\b(test|debug)\b)")


def unsourced(ref: Reference) -> list[tuple[int, dict]]:
    """Gear with stats and no source we know (owner, 2026-11-24: shown in the
    BiS like ForeverDB does, "where: unknown", never as an upgrade to go and
    get): uncommon or better, not a random-suffix base (its stats are a
    guess), not a placeholder, and in Forever's own client (an item only
    Classic Era describes may not exist there)."""
    if ref.nowhere is None:
        sources = ref.data.get("sources") or {}
        era = set(ref.data.get("era_only") or ())
        names = ref.data.get("names") or {}
        out = []
        for sid, info in (ref.data.get("items") or {}).items():
            if (sid in sources or sid in era or not 2 <= (info.get("quality") or 0) <= 5 or not info.get("stats")
                    or _NOT_LOOT.search(names.get(sid) or "") or suffix_base(ref, int(sid), info)):
                continue
            out.append((int(sid), info))
        ref.nowhere = out
    return ref.nowhere


def advise(ref: Reference, sheet: dict, *, level: int, zone: str | None = None, done: set | None = None,
           spec: str | None = None, limit: int = 25, weights: str | None = None, every: bool = False,
           held: dict | None = None, market: dict | None = None, mode: str | None = None,
           pvp: bool = False, log=None, route: dict | None = None, fights: dict | None = None,
           bank: bool = False, craft_until: int | None = None, writ_turnins: dict | None = None) -> dict:
    """The gear advice for one character.

    sheet: the newest wow-gear event (items, class, race, faction, spec,
    professions). every: also
    return `upgrades_all`, every upgrade before the per-slot cap (the
    analysis' upgrade_candidates and the planner's dungeon ranking need the
    drops a capped list leaves out). held: the newest wow-bags lists
    ({bags, bank}); an item held there has one source, {"kind": "bags"} or
    {"kind": "bank"}: equip it, or take it out of the bank first. market:
    wowstats.ahsource.market(): an item on sale now gets an "ah" source (one
    with no other source the character can use becomes a candidate too),
    with its price against his gold; the answer gets `ah`. mode: the
    weights' mode, Leveling (the default), PvP or PvE (mode_key). pvp: PvP
    rewards (a rank's or a battleground reputation's gear) count as sources;
    off by default, always on in the PvP mode (Who.pvp). log: the quests in
    the character's log; route: its guide position ({guide, step}, the
    Recorder's newest step): a quest source's work reads both
    (wowstats.questwork). fights: wowstats.itemeffects.measures(), what
    the effects that depend on hits taken are priced with. craft_until: a
    craft is also looked at up to this level (past SOON_LEVELS), for the
    professions view's target skill: such an item (`late`, its `level` the one
    to wear it) is only in `upgrades_all`, never a slot's pick or the capped
    list (Blackfury, Blacksmithing 300, left out at 53, 2026-12-08). writ_turnins: Views.writ_turnins, the
    writs handed in since the one-time rule (crafting.crafter_of)."""
    cx = _context(ref, sheet, level, zone, done, spec, weights, mode, pvp, log, route, fights, bank)
    cls, level, key, how, w, scoring = cx.cls, cx.level, cx.key, cx.how, cx.w, cx.scoring
    dual, min_upgrade, who, worn = cx.dual, MIN_UPGRADE, cx.who, cx.worn
    worn_names = cx.worn_names

    # Every item this character can get, with its best option (compare) and
    # its options per slot.
    cands = []
    gated: list[tuple[int, dict, list]] = []
    holding = held_where(held)
    who.bags = {i for i, where in holding.items() if where == "bags"}
    who.pos.inventory = held
    sale = (market or {}).get("items") or {}
    money = (market or {}).get("money_copper")
    # What each craft takes, priced (wowstats.crafting): the recipe, the
    # skill-up on Polestar's route, the mats against the bags and bank, the
    # auction house the other way. Once per recipe and item.
    crafter = crafting.crafter_of(sheet, held, market, done=who.done, writ_turnins=writ_turnins, level=level)
    sources = ref.data.get("sources") or {}
    personal = {i: c for i, c in crafting.gear_sources(crafter).items() if i not in sources and ref.item(i)}
    if personal:
        ref = replace(ref, data={**ref.data, "sources": sources | personal}, nowhere=None)
    bind_on_pickup = crafting.reference().get("_bop", set())
    plans: dict[tuple, dict | None] = {}
    pvp_off = not (who.pvp or who.pvp_mode)
    who_pvp = replace(who, pvp=True)
    memo = _SOURCE_MEMO.get()
    wk = _who_key(ref, who) if memo is not None else ""
    # The keys the build-wide memo shares answers on (source_memo): the weights, what usability reads of the
    # character, and the crafter's whole state.
    wkey = _digest(w) if memo is not None else ""
    uk = (cls, level, who.side, tuple(sorted((who.skill_ranks or {}).items()))) if memo is not None else ()
    ck = _digest(crafter) if memo is not None else ""
    wk_pvp = _who_key(ref, who_pvp) if memo is not None and pvp_off else ""
    pvp_left: list[dict] = []
    for item_id, where in holding.items():
        info = _item_for_shared(memo, wkey, ref, item_id, w)
        if not info:  # not gear, or gear the advice doesn't score
            continue
        usable, _, min_level = _usability_shared(memo, uk, ref, info, cls, level, who)
        if usable and min_level <= level + SOON_LEVELS:
            cands.append({"id": item_id, "info": info, "at": min_level, "sources": [{"kind": where}],
                          "effort": EASY, "here": False})
    # Even a long-shot BiS must be wearable now. Only profession planning
    # asks for crafts beyond the usual look-ahead.
    horizon = max(level + SOON_LEVELS, craft_until or 0)
    for sid, srcs in (ref.data.get("sources") or {}).items():
        item_id = int(sid)
        base = ref.item(item_id)
        if not base or item_id in holding or available_level(base) > horizon:
            continue
        info = _item_for_shared(memo, wkey, ref, item_id, w)
        usable, _, min_level = _usability_shared(memo, uk, ref, info, cls, level, who)
        if not usable:
            continue
        # The other side's reputation and its quartermaster, and PvP rewards
        # while they don't count, are left out source by source (_source:
        # foreverdb_sources gives a reputation's vendor its side and its
        # reputation, so Talisman of Arathor isn't an "easy" 72s buy for a
        # character who never queued).
        here_srcs = _dedupe([x for x in (_source_shared(memo, wk, ref, s, who, info, item_id) for s in srcs) if x])
        if not here_srcs and pvp_off and info["inv"] not in WEAPON_INV and any(is_pvp(s) for s in srcs):
            # Left out by the PvP rewards switch alone: kept aside so a slot
            # can say which better item that rule left out (left_out).
            got = _dedupe([x for x in (_source_shared(memo, wk_pvp, ref, s, who_pvp, info, item_id)
                                       for s in srcs) if x])
            # Only what the switch alone keeps out: wearable now, and no long
            # shot with it on (a PvP rank far off stays one).
            if got and max(min_level, min(_source_level(x) for x in got)) <= level \
                    and item_effort(by_effort(got)) != LONG_SHOT:
                pvp_left.append({"id": item_id, "info": info, "sources": got})
        for x in here_srcs:
            if x["kind"] == "craft":
                k = (x.get("spell_id"), item_id)
                if k not in plans:
                    plans[k] = _plan_shared(memo, ck, x, item_id, crafter)
                if plans[k]:
                    plan = plans[k]
                    need = plan["skill"]["need"]
                    x["pattern_item_id"] = plan["learn"]["pattern_id"] if plan["learn"]["kind"] == "held" else None
                    rank = x.get("your_rank")
                    x.update(plan=plan, skill=need, can_make=plan["can_make"],
                             skill_ok=(rank >= need if rank is not None and need is not None else
                                       True if plan["can_make"] else None))
        if not (who.pvp or who.pvp_mode) and any(is_pvp(s) for s in srcs):
            # A PvP rank's quartermaster goes with its rank (ForeverDB lists
            # both: Master Sergeant's Insignia, Officer Areyn and rank 3).
            here_srcs = [x for x in here_srcs if x["kind"] != "vendor"]
        if item_id in sale and item_id not in bind_on_pickup and buyable(base, level):
            here_srcs.append(_listing(sale[item_id], money, item_id))
        elif tradeable(base):
            # Binds when equipped and no scan priced it: the auction house is
            # still a route, said beside the drop, with no price and no effort
            # of its own (Bow of Searing Arrows read "luck", 2026-12-08).
            # Not buyable()'s rule: that one keeps a random-suffix base's
            # cheapest-suffix price out, and here there is no price (the bow's
            # only stat is its damage, which buyable() reads as such a base).
            here_srcs = [{**x, "auction": "unpriced"} if x["kind"] in ("drop", "container") else x
                         for x in here_srcs]
        if not here_srcs:
            continue
        here_srcs = by_effort(here_srcs)
        selected = action_source(here_srcs, level)
        if selected and selected is not here_srcs[0]:
            here_srcs = [selected, *(s for s in here_srcs if s is not selected)]
        effort = item_effort(here_srcs)
        if effort == LONG_SHOT and level < ENDGAME_LEVEL:
            # A pipe dream (a 0.03% Classic drop, a PvP rank out of reach)
            # with no auction house listing: while levelling, the slot's
            # best possible, shown with its odds, never an upgrade to chase
            # (owner, 2026-11-24). At ENDGAME_LEVEL it competes on its score.
            gated.append((item_id, info, here_srcs))
            continue
        at = max(min_level, min(_source_level(x) for x in here_srcs))
        late = at > level + SOON_LEVELS
        if late and not (craft_until and at <= craft_until and any(x["kind"] == "craft" for x in here_srcs)):
            continue
        cands.append({"id": item_id, "info": info, "at": at, "sources": here_srcs, "effort": effort,
                      "here": any(in_zone(x, zone) for x in here_srcs), **({"late": True} if late else {})})

    # On sale, and in no source Polestar knows (most world-drop greens).
    for item_id, s in sale.items():
        info = ref.item(item_id)
        if (not info or item_id in holding or str(item_id) in (ref.data.get("sources") or {})
                or item_id in bind_on_pickup or not buyable(info, level)):
            continue
        usable, _, min_level = _usability_shared(memo, uk, ref, info, cls, level, who)
        if usable and min_level <= level + SOON_LEVELS:
            srcs = by_effort([_listing(s, money, item_id)])
            cands.append({"id": item_id, "info": info, "at": min_level, "sources": srcs,
                          "effort": item_effort(srcs), "here": False})

    gear_score = sum(worn.scores.values()) + worn.bonus(tuple(worn.ids), *worn.ids.values())
    from wowstats import gearfit

    fits: dict[int, dict] = {}

    def fit_of(c: dict) -> dict:
        # Who the item is built for and how it fits this spec (wowstats.gearfit):
        # a label on every row, and the factor the ranking applies.
        if c["id"] not in fits:
            fits[c["id"]] = gearfit.fit(ref, c["info"], cls, key, how, level, w, c["sources"], cx.points, cx.mode)
        return fits[c["id"]]

    def priced(srcs: list[dict], gain) -> list[dict]:
        return [ahsource.source(s, gain, market or {}) if s["kind"] == "ah" else s for s in srcs]

    stand: dict[int, dict] = {}

    def out(c: dict, r: dict) -> dict:
        # Against a random-suffix item without Battle.net's stats the gain is
        # against its likely suffix: no percent for a guess.
        vs = {r["slot"]} | ({OFF} if c["info"]["inv"] == 17 else set())
        unknown = bool(vs & worn.unknown)
        return {**_item_out(ref, c["id"], c["info"], w=w, as_offhand=r["slot"] == OFF), "level": c["at"],
                "slot": r["slot"], **({"set_changes": r["set_changes"]} if r.get("set_changes") else {}),
                "bis": None if unknown else bis_gain(stand.get(r["slot"]), r),
                **(dict(NO_BADGE) if unknown else bis_badge(stand.get(r["slot"]), r)),
                "slot_name": SLOT_NAMES.get(r["slot"]), "score": _r(r["new"], 2), "gain": _r(r["delta"], 2),
                # The gain as a share of everything worn: "+13.6, 4% of your
                # gear". Against a weak item the percent alone reads +427%.
                "gain_share_pct": _r(r["delta"] / gear_score * 100) if gear_score > 0 else None,
                "gain_pct": None if unknown else _r(r["pct"]), "fills_empty": r["empty"], "vs_unknown": unknown,
                "here": c["here"], "sources": priced(c["sources"], _r(r["delta"], 2)),
                "gates": gates(c["at"], level, c["sources"]), "fit": fit_of(c),
                "effort": EFFORT[c.get("effort", EASY)],
                # An effort no rate measured (effort_basis): said beside it.
                **({"effort_basis": b} if (b := item_effort_basis(c["sources"], c.get("effort", EASY))) else {}),
                # What the ranking sorts on: the gain, a little less for an item
                # built for someone else, less again when a group usually hands
                # it to them, less again the harder it is to get while levelling
                # (effort_penalty, on its whole score). The gain shown stays the gain.
                "value": _r(ranking_value(r["delta"], r["new"], c.get("effort", EASY), fit_of(c)["factor"],
                                          level), 2)}

    # Weapons are set against weapons: a two-hander against main hand + off
    # hand; a one-hand piece with what the other hand wears, and against a
    # worn two-hander with the best other hand the character holds or can
    # get and wear now (Gear.lua pairs it with the best piece in the bags).
    setups = WeaponSetups(cands, worn, w, dual, level, worn_names, cx.style)

    # Per slot: the best now and the best coming within SOON_LEVELS.
    per_slot: dict[int, dict] = {}
    for c in cands:
        if c["info"]["inv"] in WEAPON_INV or c.get("late"):
            continue
        for o in options(c["info"], c["id"], worn, w, dual, every_slot=True):
            if o["slot"] in worn.unknown or worn.ids.get(o["slot"]) == c["id"]:
                continue
            bucket = "now" if c["at"] <= level else "soon"
            slot = per_slot.setdefault(o["slot"], {"now": [], "soon": []})
            slot[bucket].append((o["delta"], -c["id"], c, o))

    # The BiS also counts gear nobody says where to get (unsourced): its own
    # bucket, so it never becomes an upgrade or a pick. Weapons stay out (a
    # setup needs both hands' sources to mean anything).
    unknown_hands: list[tuple[float, int, dict, int, list]] = []
    for item_id, info, srcs in [(i, x, []) for i, x in unsourced(ref)] + gated:
        if item_id in holding:
            continue
        usable, _, at = _usability_shared(memo, uk, ref, info, cls, level, who)
        if not usable or at > level:
            continue
        if info["inv"] in WEAPON_INV:
            if info["inv"] in (13, 17, 21):  # a two-hander, or a main hand with the best off hand there is
                unknown_hands.append((score_with(info, w, standalone=False) + worn.bonus((MAIN, OFF), item_id),
                                      item_id, info, at, srcs))
            continue
        c = {"id": item_id, "info": info, "at": at, "sources": srcs, "here": False}
        for o in options(info, item_id, worn, w, dual, every_slot=True):
            if o["slot"] not in worn.unknown and worn.ids.get(o["slot"]) != item_id:
                per_slot.setdefault(o["slot"], {"now": [], "soon": []}).setdefault("unknown", []).append(
                    (o["delta"], -item_id, c, o))

    def pick(slot: int, bucket: str, exclude: frozenset = frozenset(), exclude_group: int | None = None):
        # ForeverDB's order: the score, then the higher item level, then the
        # lower ID; each score less its effort's penalty (effort_penalty):
        # while levelling an easier item wins unless the harder one is
        # clearly better; at ENDGAME_LEVEL the score alone.
        def adj(t) -> float:
            return t[3]["new"] * (1 - effort_penalty(t[2].get("effort", EASY), level))

        ranked = [t for t in sorted((per_slot.get(slot) or {}).get(bucket) or [],
                                    key=lambda t: (adj(t), t[2]["info"].get("ilvl") or 0, t[1]), reverse=True)
                  if t[2]["id"] not in exclude
                  and not (exclude_group and t[2]["info"].get("unique_group") == exclude_group)]
        better = [t for t in ranked if t[0] > 0]
        if not better:
            return max(ranked, key=lambda t: (t[0], t[2]["info"].get("ilvl") or 0, t[1])) if ranked else None
        # Among the close ones, the one the upgrade list ranks first: its
        # value (ranking_value: the gain less the effort's share, times
        # gearfit's factor). Only those within the largest factor can change
        # places. The factor once multiplied the whole score here, so a 43%
        # dungeon drop (group loot, x0.85) lost 15% of its whole score and a
        # craft the character can't make yet beat it on a smaller gain (MCP
        # eval pve_shoulder, 2026-11-24: Green Silken Shoulders over Bloodmage Mantle).
        close = [t for t in better if adj(t) >= adj(better[0]) * gearfit.CLASS * gearfit.GROUP]
        return max(close, key=lambda t: (ranking_value(t[0], t[3]["new"], t[2].get("effort", EASY),
                                                       fit_of(t[2])["factor"], level),
                                         t[0], t[2]["info"].get("ilvl") or 0, t[1]))

    picks: dict[tuple, tuple | None] = {}
    for bucket in ("now", "soon"):
        for slot in EQUIPPED_SLOTS:
            if slot not in PAIRED:
                picks[(slot, bucket)] = pick(slot, bucket)
        for a, b in PAIRS:
            # Gear.lua compare: an empty slot first, else the weaker of the two
            # takes the best item; the other gets the best one left (a quest
            # reward is one item, worn once).
            # Never the ring the other hand already wears: compare() calls it
            # equipped, and _pair's BiS leaves it out (the doll offered the
            # worn trinket again for an empty trinket slot).
            weak = min((a, b), key=lambda s: (s in worn.ids, s in worn.unknown, worn.score(s)))
            strong = b if weak == a else a
            on = frozenset(worn.ids[x] for x in (a, b) if x in worn.ids)
            pw = picks[(weak, bucket)] = pick(weak, bucket, on)
            picks[(strong, bucket)] = pick(strong, bucket, on | ({pw[2]["id"]} if pw else set()),
                                           pw[2]["info"].get("unique_group") if pw else None)
    # Where each worn item stands against the best the slot can hold now
    # (owner, 2026-11-21: "show bis or second or a percentage of bis").
    stand.update(standings(per_slot, worn, setups, level, gear_score))
    # The weapons' best possible (unsourced, a long shot), shown apart: the
    # standing measures against what can be got (owner, 2026-11-24).
    hands_unknown = _unknown_hands(ref, unknown_hands, setups, level)
    weapon_rows = {"now": setups.row("now", out), "soon": setups.row("soon", out)}

    # Per slot, the pair the page leads with (owner, 2026-11-25: "this is
    # what is the BiS, here is the realistic pick"): the item that scores
    # most at this level whatever it takes (a long shot, gear nobody says
    # where to get, an auction listing out of the gold), and the ranking's
    # pick with what makes it win.
    def bis_item(c: dict, r: dict) -> dict:
        row = out(c, r)
        row["effort"] = EFFORT[c.get("effort", LONG_SHOT)]  # the unknown bucket's are long shots
        return row

    def top_of(slot: int) -> tuple | None:
        # Gear nobody says where to get stays out: no action to give, and
        # unknown is not open (endgame content, owner 2026-11-25).
        rows = [t for b in ("now", "unknown") for t in (per_slot.get(slot) or {}).get(b) or ()
                if t[2]["sources"]]
        return max(rows, key=lambda t: (t[3]["new"], t[2]["info"].get("ilvl") or 0, t[1]), default=None)

    def worn_bis(slot: int) -> dict:
        return {**_item_out(ref, worn.ids[slot], worn.infos.get(slot), worn_names.get(slot), w=w,
                            as_offhand=slot == OFF),
                "slot": slot, "slot_name": SLOT_NAMES.get(slot), "score": _r(worn.score(slot), 2), "worn": True}

    bis_rows: dict[int, dict | None] = {}
    for slot in EQUIPPED_SLOTS:
        if slot in PAIRED or slot in (MAIN, OFF):
            continue
        t = top_of(slot)
        if slot in worn.ids and (t is None or t[3]["new"] <= worn.score(slot) + EPS):
            bis_rows[slot] = worn_bis(slot)
        else:
            bis_rows[slot] = bis_item(t[2], t[3]) if t else None
    for a, b in PAIRS:
        # The best two different items, as _pair: a worn one among them is
        # its slot's BiS; the others go weakest slot first, as the picks.
        on = {worn.ids[x] for x in (a, b) if x in worn.ids}
        rows = {x: {t[2]["id"]: t for bucket in ("now", "unknown") for t in (per_slot.get(x) or {}).get(bucket) or ()
                    if t[2]["sources"] and t[2]["id"] not in on} for x in (a, b)}
        candidates = {**rows[a], **rows[b]}
        scores = {iid: t[3]["new"] - worn.bonus((t[3]["slot"],), iid) for iid, t in candidates.items()}
        groups = {iid: t[2]["info"].get("unique_group") for iid, t in candidates.items()}
        # The raw BiS breaks equal scores by item level and ID, as top_of does for a single slot.
        ranked = sorted(candidates, key=lambda i: (scores[i], candidates[i][2]["info"].get("ilvl") or 0, -i),
                        reverse=True)
        chosen = _paired_slots(a, b, {i: scores[i] for i in ranked}, groups, worn)
        # Follow the picks' slot order when both raw BiS items can make that swap.
        pa, pb = (picks.get((x, "now")) for x in (a, b))
        ida, idb = ((p[2]["id"] if p and p[3]["delta"] > 0 else None) for p in (pa, pb))
        ga, gb = chosen.get(a), chosen.get(b)
        if ((ida and ida == gb) or (idb and idb == ga)) \
                and (ga is None or ga in rows[b]) and (gb is None or gb in rows[a]):
            chosen = {a: gb, b: ga}
        for x in (a, b):
            iid = chosen.get(x)
            if iid and iid == worn.ids.get(x):
                bis_rows[x] = worn_bis(x)
            else:
                t = rows[x].get(iid)
                bis_rows[x] = bis_item(t[2], t[3]) if t else None
    raw_weapons = setups.row("now", out, raw=True)
    raw_total = (raw_weapons or {}).get("setup_score") or setups.current
    if hands_unknown and hands_unknown["sources"] and hands_unknown["score"] > raw_total + EPS:
        bis_rows[MAIN] = {**hands_unknown, "slot": MAIN, "slot_name": SLOT_NAMES[MAIN],
                          "setup_score": hands_unknown["score"]}
    elif raw_weapons is not None:
        bis_rows[MAIN] = raw_weapons
    elif worn.ids.get(MAIN) or worn.ids.get(OFF):
        hand = MAIN if worn.ids.get(MAIN) else OFF
        bis_rows[MAIN] = {**worn_bis(hand), "setup_score": _r(setups.current, 2)}
    else:
        bis_rows[MAIN] = None
    bis_rows[OFF] = None
    for row in bis_rows.values():
        if row and not row.get("worn"):
            label_acquisition(row, level, money)
            row["cost"] = ah_cost(row.get("sources"), market,
                                  mate=(row.get("with") or {}).get("name") if needs_partner(row) else None)

    def part_out(p: dict | None) -> dict | None:
        if p is None:
            return None
        if p["c"] is None:
            return {"item_id": p["id"], "name": worn_names.get(MAIN if p["role"] != "off" else OFF)
                    or forever.item_name(p["id"]), "score": _r(p["score"], 2), "have": "worn"}
        srcs = p["c"]["sources"]
        held_in = srcs[0]["kind"] if srcs and all(x["kind"] in HELD for x in srcs) else None
        return {**_item_out(ref, p["c"]["id"], p["c"]["info"], w=w, as_offhand=p["role"] == "off"),
                "score": _r(p["score"], 2),
                "have": held_in or "get", "level": p["c"]["at"], "sources": [] if held_in else srcs[:2]}

    kinds = {} if worn.unranked(MAIN) else setups.by_kind(level)
    weapon_setups = []
    if "two" in kinds:
        weapon_setups.append({"setup": "two-hander", "score": _r(kinds["two"][0], 2), "worn": setups.worn_two,
                              "parts": [part_out(kinds["two"][1])]})
    if "pair" in kinds:
        weapon_setups.append({"setup": "main hand + off hand", "score": _r(kinds["pair"][0], 2),
                              "worn": not setups.worn_two and bool(worn.ids.get(MAIN)),
                              "parts": [x for x in (part_out(kinds["pair"][1]), part_out(kinds["pair"][2])) if x]})
    slots_out = []
    for slot in EQUIPPED_SLOTS:
        cur_id = worn.ids.get(slot)
        cur_info = worn.infos.get(slot)
        if worn.unranked(slot):
            best = nxt = None
        elif slot in (MAIN, OFF):
            now, soon = weapon_rows["now"], weapon_rows["soon"]
            best = now if now and now["slot"] == slot else None
            nxt = soon if soon and soon["slot"] == slot and (
                not now or soon["setup_score"] > now["setup_score"]) else None
        else:
            now, soon = picks[(slot, "now")], picks[(slot, "soon")]
            best = out(now[2], now[3]) if now and now[3]["delta"] > 0 else None
            # The next one counts when it beats both what is worn and the best now.
            nxt = soon if soon and soon[3]["delta"] > 0 and (not now or soon[3]["new"] > now[3]["new"]) else None
            nxt = out(nxt[2], nxt[3]) if nxt else None
        for row in (best, nxt):
            if row is not None:
                label_acquisition(row, level, money)
        bis = None if worn.unranked(slot) else bis_rows.get(slot)
        # Nothing for the slot matters much (mark_negligible): no BiS and no
        # pick against it, the slot's line instead; best/next keep their points.
        negligible = (stand.get(slot) or {}).get("negligible")
        if negligible:
            bis = None
        pick_row = (weapon_rows["now"] if slot == MAIN else None) if slot in (MAIN, OFF) else best
        if pick_row is not None and not pick_row.get("cost"):
            mate = (pick_row.get("with") or {}).get("name") if needs_partner(pick_row) else None
            pick_row["cost"] = ah_cost(pick_row.get("sources"), market, mate=mate)
        slots_out.append({
            # The slot's BiS (the most points at this level, whatever it
            # takes) and the pick against it (pair_why); weapons on the main
            # hand, as one setup.
            "bis": bis, "pick": pair_why(bis, pick_row, level) if bis else None,
            # The better item one of the two reach rules left out of the badge.
            "left_out": None if negligible or slot == OFF else left_out(
                ref, stand.get(slot), bis, [(c, o) for c in pvp_left
                                            for o in options(c["info"], c["id"], worn, w, dual, every_slot=True)
                                            if o["slot"] == slot]),
            # The slot's BiS when it is gear nobody says where to get: shown
            # with "where": "unknown", never as an upgrade (unsourced).
            "bis_unknown": (None if negligible or worn.unranked(slot) else hands_unknown if slot == MAIN
                            else None if slot == OFF
                            else _unknown_bis(ref, per_slot.get(slot), slot, worn, picks.get((slot, "now")))),
            "slot": slot, "slot_name": SLOT_NAMES[slot], "negligible": negligible,
            "standing": standing_out(stand.get(slot)) if cur_id else None,
            "current": ({**_item_out(ref, cur_id, cur_info, worn_names.get(slot), w=w, as_offhand=slot == OFF),
                         "score": _r(worn.scores.get(slot), 2),
                         "known": slot not in worn.unknown and cur_info is not None,
                         "random_suffix": slot in worn.unknown,
                         **({"stats": "unknown"} if slot in worn.unknown else {}),
                         # How the worn item fits the spec it's scored for, the
                         # same label an upgrade carries: a Shadow circlet on a
                         # Holy priest says so (seeded evaluation, wrong_spec_gear).
                         "fit": gearfit.fit(ref, cur_info, cls, key, how, level, w, [], cx.points, cx.mode)
                         if cur_info and slot not in worn.unknown else None} if cur_id else None),
            "best": best, "next": nxt})

    # Next upgrades: Polestar's compare per item, one pick per quest's reward
    # choices (Rewards.lua RankChoices: an upgrade first, then the larger
    # gain, the higher score, the lower item ID). Weapons come as setups.
    ups = []
    for c in cands:
        if c["info"]["inv"] in WEAPON_INV:
            r = setups.compare(c)
            rows = [r]
            if (r and setups.worn_two and (r["lead"] is not c or not _held_part(r.get("with_part")))
                    and acquisition(c, level, money)["immediate"]):
                # What this purchase actually adds with items already owned. Keep the two-piece
                # project as a separate setup, with its own partner and score.
                rows.append(setups.compare(c, owned_partner=True))
        else:
            rows = [compare(c["info"], c["id"], worn, w, dual)]
        for r in rows:
            if r is None or worn.unranked(r["slot"]) or r.get("equipped") or r["delta"] <= 0:
                continue
            if c["at"] <= level and not is_upgrade(r, c["at"], level, min_upgrade):
                continue
            if c["at"] > level and r.get("pct") is not None and r["pct"] < min_upgrade:
                continue
            ups.append((c, r))
    best_of_quest: dict[int, tuple] = {}
    for c, r in ups:
        for s in c["sources"]:
            if s["kind"] == "quest" and s["choices"] > 1:
                cur = best_of_quest.get(s["quest_id"])
                rank = (r["delta"], r["score"], -c["id"])
                if cur is None or rank > cur[0]:
                    best_of_quest[s["quest_id"]] = (rank, c["id"])
    upgrades = []
    shown_setups: set = set()
    for c, r in ups:
        lead = r.get("lead") or c
        at = max(c["at"], lead["at"])
        c = lead
        srcs = [s for s in c["sources"]
                if not (s["kind"] == "quest" and s["choices"] > 1 and best_of_quest.get(s["quest_id"], (0, c["id"]))[1]
                        != c["id"])]
        if not srcs:
            continue
        u = {**out({**c, "at": at, "sources": srcs}, r), "now": at <= level,
             **({"late": True} if c.get("late") else {})}
        if "with_part" in r:
            u["with"] = setups.partner(r, out)
            mate = u["with"] or {}
            if (level < ENDGAME_LEVEL and mate.get("kind") == "get" and mate.get("effort")
                    and EFFORT.index(mate["effort"]) > EFFORT.index(u["effort"])):
                # Half a weapon setup is as hard as the other half to get
                # (Orb of the Forgotten Seer needs a one-hander first): the
                # setup takes the harder effort, and ranks on it while
                # levelling (at ENDGAME_LEVEL the score decides).
                e = EFFORT.index(mate["effort"])
                u["effort"] = EFFORT[e]
                u["value"] = _r(ranking_value(r["delta"], r["new"], e, (u.get("fit") or {}).get("factor", 1.0),
                                              level), 2)
            # A main hand and its off hand are one setup: listed once.
            pair = frozenset((c["id"], (u["with"] or {}).get("item_id")))
            if pair in shown_setups:
                continue
            shown_setups.add(pair)
        label_acquisition(u, level, money)
        upgrades.append(u)
    # By the share of BiS (owner, 2026-11-21): the slot furthest from its
    # best first (bis_order); in a slot, and for slots with no BiS to measure
    # against, the biggest gain in points (a percent says little against a
    # weak item), gains against a random-suffix item (scored on its base
    # only) after those.
    # Two values equal once rounded (a near tie whose effort penalty is under the rounding) go easier first,
    # never by item id: the penalty that made them equal is what tells them apart.
    upgrades.sort(key=lambda u: (not u["now"], bis_order(u), 1 if u["vs_unknown"] else 0, -(u["value"] or 0),
                                 EFFORT.index(u["effort"]) if u.get("effort") in EFFORT else len(EFFORT),
                                 u["item_id"]))
    alternatives(upgrades)

    # At most PER_SLOT a slot (a pair of ring or trinket slots counts as one):
    # the list is for going out and getting things, twenty hats aren't.
    seen: dict[str, int] = {}
    capped = []
    bought: set[str] = set()
    immediate_slots: set[str] = set()
    # One already in the bags or the bank stays whatever the cap: it is the
    # quickest way to that gain. So does the best one on sale a slot: a
    # purchase away, often below the drops in points.
    for u in upgrades:
        if u.get("late"):  # craft_until's: the professions view's alone
            continue
        k = SLOT_NAMES.get(u["slot"], "")
        sale_here = on_sale(u) and k not in bought
        immediate = u["acquisition"]["immediate"] and k not in immediate_slots
        if is_held(u) or seen.get(k, 0) < PER_SLOT or sale_here or immediate:
            seen[k] = seen.get(k, 0) + 1
            capped.append(u)
            if immediate:
                immediate_slots.add(k)
            if on_sale(u):
                bought.add(k)

    label = next((s["label"] for s in specs_of(ref, cls) if s["key"] == key), key)
    extra = {"upgrades_all": upgrades} if every else {}
    # The Favor gear plan (wowstats.favorplan): the Merchant's Favor patterns to buy for gear, from every upgrade
    # before the per-slot cap; absent when no Favor pattern makes one the character can craft and wear now.
    from wowstats import favorplan

    if fp := favorplan.plan(upgrades, crafter):
        extra["favor_plan"] = fp
    if market is not None:
        extra["ah"] = ahsource.summary(market, capped)
    return {**extra,
        "class": cls, "level": level, "zone": zone,
        "spec": {"key": key, "label": label, "source": how, "choices": specs_of(ref, cls),
                 # None: no spec picked and no talents, for a class whose specs
                 # differ in role (the fit labels then ask to pick one).
                 "role": gearfit.known_role(ref, cls, key, how),
                 "why": spec_why(ref, cls, key, label, how, sheet)},
        "weights": {k: _r(v, 4) for k, v in sorted(w.items()) if v and not k.startswith("_")},
        # The same weights as text for the Forever Leveling BiS addon
        # (wowstats.gearexport): the page's copy buttons, MCP gear `export`.
        "export": _export(cls, key, cx.mode, level),
        # Leveling, PvP or PvE (owner, 2026-11-23), and whose weights they are:
        # every score shown credits ForeverDB.net.
        "mode": _bank_mode(scoring) or modes_out(cx.mode, level), "scoring": scoring, "source": score_source(scoring),
        # The model and bracket that supplied this score.
        "score_source": score_source(scoring),
        # Whether PvP rewards count (the gear page's toggle, the MCP's `pvp`):
        # `forced` in the PvP mode, where they always do.
        "pvp_rewards": {"on": who.pvp or who.pvp_mode, "forced": who.pvp_mode},
        # What the badges measure against, and their colours (reach_words,
        # BADGE_LEGEND): the page and the MCP say these, nothing decided there.
        "badges": {**reach_words(who.pvp or who.pvp_mode, who.pvp_mode), "legend": [dict(x) for x in BADGE_LEGEND]},
        "min_upgrade_pct": min_upgrade, "soon_levels": SOON_LEVELS,
        # Each setup's best on its own, wearable now: what a BiS list per
        # setup shows next to the one best setup the upgrades rank.
        "weapon_setups": weapon_setups,
        **({"equipped_sets": worn.sets.summary()} if worn.sets and worn.sets.equipped else {}),
        "gear_score": None if worn.unknown and not worn.scores else _r(gear_score, 2),
        # What each slot's BiS scores, for rows scored elsewhere
        # (instance_loot): the same badge as the advice's.
        "bis_by_slot": bis_by_slot(stand),
        "slots": slots_out,
        # The top `limit`, plus whatever is in the current zone, already in
        # the bags or bank, or on sale below that: the page can put those first.
        "upgrades": capped[:limit] + [u for u in capped[limit:]
                                      if u["here"] or u["acquisition"]["immediate"] or on_sale(u)],
        "upgrades_total": len(capped),
        "data": ref.meta(),
    }


# --- BiS and the pick -----------------------------------------------------------


def _setup_score(u: dict) -> float:
    """What a pair row scores in its slot: a weapon row its whole setup."""
    return u.get("setup_score") if u.get("setup_score") is not None else (u.get("score") or 0.0)


def _same_item(u: dict | None, v: dict | None) -> bool:
    if not u or not v or u.get("item_id") != v.get("item_id"):
        return False
    return ((u.get("with") or {}).get("item_id") or 0) == ((v.get("with") or {}).get("item_id") or 0)


def odds(u: dict) -> dict | None:
    """The easiest drop of an item: its chance and the runs it takes."""
    s = (u.get("sources") or [None])[0]  # easiest first (by_effort)
    return {"chance_pct": s.get("chance_pct"), "runs": s["expected_runs"]} if s and s.get("expected_runs") else None


def ah_cost(srcs: list[dict] | None, market: dict | None, *, mate: str | None = None) -> dict | None:
    """An auction house listing against the character's gold and the next
    gold goal (the riding training, ahsource.mount_left): the facts and one
    action, the same words on the page and in the MCP. None without a listing."""
    ah = next((x for x in srcs or [] if x.get("kind") == "ah" and x.get("price_copper")), None)
    if ah is None:
        return None
    price = ah["price_copper"]
    money = (market or {}).get("money_copper")
    goal = (market or {}).get("mount") or None
    short = None if money is None else max(0, price - money)
    says = f"{price_text(price)} on the auction house"
    if money is not None:
        says += f": you have {price_text(money)}"
    if goal and goal.get("need_copper"):
        says += f"; riding at {goal['level']} needs {price_text(goal['need_copper'])}"
    if mate:
        action = f"The listed price covers this item. You also need {mate} for the displayed gain."
    elif short is None:
        action = "Check your gold and the current listing."
    elif not short:
        action = "Buy it at the auction house."
    else:
        action = f"Save {price_text(short)} more, then buy it at the auction house."
    return {"price_copper": price, "money_copper": money, "short_copper": short,
            "goal": {"what": "riding", "level": goal["level"], "need_copper": goal["need_copper"],
                     "left_copper": goal.get("left_copper")} if goal and goal.get("need_copper") else None,
            "says": says + ".", "action": action}


def effort_detail(u: dict) -> str:
    """An item's effort with what makes it so: the runs of a drop, the gold
    of a listing, an unknown source."""
    e = u.get("effort") or ""
    o = odds(u)
    if o and e in ("hard", "long shot"):
        return f"{'a ' if e == 'long shot' else ''}{e} (about {o['runs']:,} runs)"
    cost = u.get("cost")
    if cost and cost.get("short_copper"):
        price, short = price_text(cost["price_copper"]), price_text(cost["short_copper"])
        return f"{e} ({price}, {short} more than you have)"
    return f"{'a ' if e == 'long shot' else ''}{e}"


def pair_why(bis: dict | None, pick: dict | None, level: int) -> dict | None:
    """The slot's pick against its BiS (owner, 2026-11-25): the same item
    ("BiS, and within reach" when nothing blocks it), or the pick, how far
    behind BiS it scores and the facts that make it win: an easier source,
    BiS's odds or price, who BiS is built for. None when nothing beats what
    is worn (the BiS row then says what it would take)."""
    if not bis or bis.get("worn") or pick is None:
        return None
    # A craft whose pattern sits behind a reputation (crafting.pattern_gate, a
    # Favor camp's) is no reach until that standing is had (Plans: Blackfury,
    # 2026-12-07); a standing held (wowstats.favor.check) is no block.
    def gated_pattern(s: dict) -> bool:
        rs = (s.get("plan") or {}).get("recipe")
        sel = (rs.get("selected") or {}) if isinstance(rs, dict) else {}
        return bool(sel.get("reputation")) and (sel.get("standing") or {}).get("met") is not True

    srcs = bis.get("sources") or ()
    craft_plan = bool(srcs) and all(s.get("kind") == "craft" and not s.get("can_make") and gated_pattern(s)
                                    for s in srcs)
    blocked = bool((bis.get("cost") or {}).get("short_copper")) or bis.get("effort") in ("hard", "long shot") \
        or craft_plan
    if needs_partner(pick):
        mate = pick["with"].get("name") or f"item {pick['with'].get('item_id')}"
        return {"item_id": pick["item_id"], "name": pick.get("name"), "same": _same_item(bis, pick),
                "behind_bis_pct": behind_pct(_setup_score(bis), _setup_score(pick)), "within_reach": False,
                "reasons": [f"also needs {mate}"], "says": f"The full gain also needs {mate}."}
    if _same_item(bis, pick):
        return {"item_id": pick["item_id"], "name": pick.get("name"), "same": True, "behind_bis_pct": 0,
                "within_reach": not blocked,
                "reasons": [], "says": "BiS, and within reach." if not blocked else "BiS, and your pick."}
    behind = behind_pct(_setup_score(bis), _setup_score(pick))
    reasons = []
    pe, be = pick.get("effort"), bis.get("effort")
    if be and pe and EFFORT.index(pe) < EFFORT.index(be):
        reasons.append(f"{pe} where BiS is {effort_detail(bis)}")
    elif (bis.get("cost") or {}).get("short_copper"):
        reasons.append(f"BiS costs {price_text(bis['cost']['short_copper'])} more than you have")
    bf, pf = bis.get("fit") or {}, pick.get("fit") or {}
    if bf.get("for_you") in ("spec", "class") and pf.get("for_you") in ("yes", "any"):
        reasons.append(f"BiS is built for {bf.get('built_for') or 'another role'}")
    elif bf.get("tip") and not pf.get("tip") and (bf.get("factor") or 1) < (pf.get("factor") or 1):
        reasons.append("others usually roll first on BiS")
    if not reasons and level >= ENDGAME_LEVEL:
        reasons.append("the score decides at level 60")
    says = f"{behind}% behind BiS" + (f": {'; '.join(reasons)}." if reasons else ".")
    return {"item_id": pick["item_id"], "name": pick.get("name"), "same": False, "behind_bis_pct": behind,
            "within_reach": True, "reasons": reasons, "says": says[0].upper() + says[1:]}


# --- standing against BiS ------------------------------------------------------

EPS = 1e-6


def long_shot_why(s: dict) -> str:
    """Why a source is a long shot: the item's own reason ("a 0.02% drop"),
    never the rule, which the badges' caption says once (reach_words)."""
    pct, k = s.get("chance_pct"), s.get("kind")
    if k in ("drop", "container") and pct is not None:
        if pct < DROP_HARD:
            return f"a {pct:g}% drop"
        if s.get("label") == "k" and pct < DROP_SOME:
            return f"a {pct:g}% drop, rate known only from Classic"
    if k in ("drop", "container") and s.get("label") in ("k", "c"):
        return "only in Classic's data"
    if k == "drop" and s.get("unplaced"):
        return "a drop from a creature nobody places yet"
    return f"a long shot: {source_text(s, short=True)}"


def left_out(ref: Reference, st: dict | None, bis: dict | None, pvp: list[tuple]) -> dict | None:
    """The better item a reach rule kept out of the slot's badge (owner,
    2026-12-01: say the rule where the addons disagree): the slot's BiS line
    when it is a long shot, or the best PvP reward while those are off,
    whichever scores more, when it beats the best you can get (the
    standing's target). None when nothing better was left out."""
    target = (st or {}).get("target")
    if not target:
        return None
    best = None
    if bis and not bis.get("worn") and bis.get("effort") == EFFORT[LONG_SHOT] and bis.get("sources"):
        score = _setup_score(bis)
        if score > target + EPS:
            best = (score, bis["item_id"], bis["name"], "long_shot", long_shot_why(bis["sources"][0]))
    for c, o in pvp:
        if o["new"] > target + EPS and (best is None or o["new"] > best[0] + EPS):
            best = (o["new"], c["id"], _item_out(ref, c["id"], c["info"])["name"], "pvp", "a PvP reward")
    if best is None:
        return None
    score, iid, name, rule, why = best
    # `says`: the short line (the upgrade table); `detail`: with the points,
    # for the slot's own detail (its tooltip or comparison).
    return {"item_id": iid, "name": name, "score": _r(score, 2), "rule": rule, "why": why,
            "says": f"Left out: {name}, {why}", "detail": f"Left out: {name} ({_r(score, 2)} points), {why}."}


def _unknown_bis(ref: Reference, slot_pool: dict | None, slot: int, worn: Worn, now: tuple | None) -> dict | None:
    """The best unsourced item for the slot (or one only a reputation or a
    PvP rank gives out of reach: a long shot, item_effort), when it beats both what is worn and the best item
    with a source: {item, score, "where": "unknown" or its source's words,
    sources}."""
    other = {worn.ids.get(x) for pair in PAIRS if slot in pair for x in pair if x != slot}
    rows = [t for t in (slot_pool or {}).get("unknown") or () if t[2]["id"] not in other]
    if not rows:
        return None
    top = max(rows, key=lambda t: (t[3]["new"], t[2]["info"].get("ilvl") or 0, t[1]))
    known = max(worn.score(slot) if slot in worn.ids else 0.0, now[3]["new"] if now else 0.0)
    if top[3]["new"] <= known + EPS:
        return None
    srcs = top[2]["sources"]
    return {**_item_out(ref, top[2]["id"], top[2]["info"]), "score": _r(top[3]["new"], 2), "level": top[2]["at"],
            "where": source_text(srcs[0]) if srcs else "unknown", "sources": srcs,
            "effort": EFFORT[LONG_SHOT] if srcs else None}


def _unknown_hands(ref: Reference, hands: list, setups: WeaponSetups, level: int) -> dict | None:
    """The weapons' unsourced BiS: a two-hander, or a main hand with the
    best off hand the character can get, when it beats both the worn setup
    and the best setup with a source. Its score is the whole setup's."""
    kinds = setups.by_kind(level)
    pair = kinds.get("pair")
    off = pair[2] if pair else None
    best = None
    for sc, item_id, info, at, srcs in hands:
        part = {"id": item_id, "score": sc}
        total = sc
        if info["inv"] != 17:
            total = setups._pair_score(part, off if not off or _pid(off) != item_id else None)
            for mate in setups._mates(part, "off", level):
                total = max(total, setups._pair_score(part, mate))
        if best is None or (total, info.get("ilvl") or 0, -item_id) > (best[0], best[2].get("ilvl") or 0, -best[1]):
            best = (total, item_id, info, at, srcs)
    known = max([setups.current, *(k[0] for k in kinds.values())])
    if best is None or best[0] <= known + EPS:
        return None
    total, item_id, info, at, srcs = best
    return {**_item_out(ref, item_id, info), "score": _r(total, 2), "level": at,
            "where": source_text(srcs[0]) if srcs else "unknown", "sources": srcs,
            "effort": EFFORT[LONG_SHOT] if srcs else None,
            "setup": "two-hander" if info["inv"] == 17 else "main hand + off hand"}


def _bis_pool(slot: dict | None) -> list:
    """What a slot's BiS is measured against: everything wearable now that
    can be got (owner, 2026-11-24: "percent of BiS and standings use the
    achievable pick"). Gear with no known source and long shots (advise's
    "unknown" bucket) are the slot's best possible, shown apart
    (bis_unknown)."""
    return list((slot or {}).get("now") or ())


def _single(pool: dict[int, float], cur: float | None) -> dict | None:
    """One slot: BiS is the best score among what is worn and every item
    the character can wear now; the rank counts the items above the worn one."""
    if not pool:
        return None
    top = max([*pool.values(), cur or 0.0])
    if top <= 0:
        return None
    if cur is None:
        return {"rank": None, "pct": 0, "target": top}
    above = sum(1 for v in pool.values() if v > cur + EPS)
    return _rank(above, cur, top)


def _rank(above: int, cur: float, target: float) -> dict:
    if above == 0 or cur >= target - EPS:
        return {"rank": 1, "pct": 100, "target": target, "share": 100.0}
    # The addon's floor (share_pct): never "100%" for something that isn't BiS.
    pct = share_pct(target, cur)
    # `share`, unrounded, decides the badge's colour (bis_tier).
    return {"rank": 2 if above == 1 else None, "pct": pct, "target": target,
            "share": cur / target * 100 if target > 0 else 0.0}


def bis_tier(share: float | None, top: bool = False) -> str | None:
    """The badge's colour for a share of the best (TIER_*, the addon's own
    comparisons: at least 97, over 85, over 50): "bis", "epic", "rare" or
    None. `top`: the best itself."""
    if top:
        return "bis"
    if share is None:
        return None
    share = round(share, 6)  # 97% of the best is 97, not 96.99999999999999
    return "bis" if share >= TIER_BIS else "epic" if share > TIER_EPIC else "rare" if share > TIER_RARE else None


def reach_words(pvp_on: bool, forced: bool = False) -> dict:
    """What the badges measure against, in a player's words, with the rules'
    own values (owner, 2026-12-01: the addons rank everything; we measure
    against what you can get). `title`: the badge's; `caption`: the gear
    block's, with where to switch PvP rewards on."""
    drops = f"drops under {DROP_HARD:g}% (under {DROP_SOME:g}% when only Classic's rate is known)"
    if pvp_on:
        head = "Best you can get at your level, PvP rewards included" + (" (PvP mode)" if forced else "")
        return {"title": f"{head}. Left out: {drops}.", "caption": f"{head}. Left out: {drops}."}
    head = "Best you can get at your level"
    return {"title": f"{head}. Left out: {drops}, PvP rewards.",
            "caption": f"{head}. Left out: {drops}, PvP rewards (the PvP rewards switch adds them)."}


def _paired_slots(a: int, b: int, scores: dict, groups: dict, worn: Worn) -> dict[int, int]:
    """Place the highest-scoring legal pair. A category upgrade replaces the worn item in that group."""
    current = {worn.ids[s]: worn.scores.get(s, 0) for s in (a, b) if s in worn.ids}
    worn_groups = {s: (worn.infos.get(s) or {}).get("unique_group") for s in (a, b)}
    groups = {**groups, **{worn.ids[s]: g for s, g in worn_groups.items() if g}}
    scores = {**current, **scores}
    slots = (a, b)
    solo = {i: base + worn.bonus(slots, i) for i, base in scores.items()}
    ranked = sorted(scores, key=solo.get, reverse=True)
    chosen, taken = [], set()
    for iid in ranked:
        group = groups.get(iid)
        if group and group in taken:
            continue
        chosen.append(iid)
        taken.add(group)
        if len(chosen) == 2:
            break
    if len(chosen) == 2 and worn.sets:
        members = worn.sets.by_item
        def total(i, j):
            return scores[i] + scores[j] + worn.bonus(slots, i, j)
        best = total(*chosen)
        # Only a shared set changes a pair's value beyond the two solo
        # scores. For each set piece check its mates and its best outsider.
        for i in ranked:
            if i not in members:
                continue
            outsider = False
            for j in ranked:
                if i == j or (groups.get(i) and groups[i] == groups.get(j)):
                    continue
                if not any(g in members.get(j, ()) for g in members[i]):
                    if outsider:
                        continue
                    outsider = True
                points = total(i, j)
                if points > best:
                    chosen, best = [i, j], points
    result = {}
    free = chosen.copy()
    for s in (a, b):
        for iid in free:
            if iid == worn.ids.get(s) or (worn_groups[s] and groups.get(iid) == worn_groups[s]):
                result[s] = iid
                free.remove(iid)
                break
    slots = sorted((s for s in (a, b) if s not in result), key=lambda s: worn.score(s) if s in worn.ids else -1)
    return {**result, **dict(zip(slots, free, strict=False))}


def _pair(a: int, b: int, per_slot: dict, worn: Worn) -> dict[int, dict | None]:
    """Rings or trinkets: BiS is the best two different items. A worn one
    among those two is BiS; the rest measure against the BiS item they'd
    make room for. The best item left goes where compare() and advise()'s
    picks put it: an empty slot, else the weaker worn one; the stronger
    measures against the next. The other way round (until rc.7) the weaker
    ring could read the higher share (40% next to 34%), and every ring line
    started from it while the doll said the replaced ring was the 40% one."""
    pool: dict[int, float] = {}
    groups = {}
    for slot in (a, b):
        for _d, _i, c, o in _bis_pool(per_slot.get(slot)):
            pool[c["id"]] = o["new"] - worn.bonus((slot,), c["id"])
            groups[c["id"]] = (c.get("info") or {}).get("unique_group")
    pool = {i: v for i, v in pool.items() if i not in (worn.ids.get(a), worn.ids.get(b))}
    if not pool:
        return {a: None, b: None}
    out: dict[int, dict | None] = {a: None, b: None}
    for slot, iid in _paired_slots(a, b, pool, groups, worn).items():
        if iid == worn.ids.get(slot):
            out[slot] = {"rank": 1, "pct": 100, "target": worn.score(slot)}
            continue
        target = pool[iid] + worn.bonus((slot,), iid)
        if target <= 0:
            out[slot] = None
        elif slot not in worn.ids:
            out[slot] = {"rank": None, "pct": 0, "target": target}
        else:
            cur = worn.score(slot)
            above = sum(1 for i, v in pool.items() if i != worn.ids[slot] and v + worn.bonus((slot,), i) > cur + EPS)
            # No "2nd" for a pair: the runner-up to the best two reads "2nd"
            # next to a low percent (17% of BiS, 2nd), so a pair says the percent.
            out[slot] = _rank(max(above, 2), cur, target)
    return out


def _weapons(setups: WeaponSetups, worn: Worn, level: int) -> dict | None:
    """Both hands as one setup: BiS is the best two-hander or main hand +
    off hand pair wearable now; the rank counts the setups above the worn one."""
    if not any(p["c"]["at"] <= level for p in setups.parts):
        return None
    best = setups.best_setup(level)
    if not best or best["total"] <= 0:
        return None
    cur = setups.current
    if not worn.ids.get(MAIN) and not worn.ids.get(OFF):
        return {"rank": None, "pct": 0, "target": best["total"]}
    above = 0
    for t in setups._pool("two", level):
        if t["score"] > cur + EPS:
            above += 1
    for m in setups._pool("main", level):
        if above >= 2:
            break
        for o in [None, *setups._pool("off", level, exclude=_pid(m))]:
            if setups._pair_score(m, o) > cur + EPS:
                above += 1
                if above >= 2:
                    break
    return _rank(above, cur, best["total"])


def negligible_says(slot: int, points: float, other: bool = False) -> str:
    """The one line a negligible slot shows in place of BiS and percents;
    `other` when the paired slot (a ring or trinket) does matter."""
    noun = SLOT_NOUNS.get(slot, "item here")
    return f"No {'other ' if other else ''}{noun} matters much at your level: +{points:.1f} points at best."


def mark_negligible(out: dict[int, dict | None], worn: Worn, gear_score: float) -> None:
    """Flag the standings of slots whose best item is worth almost nothing
    next to the worn gear (NEGLIGIBLE_SHARE): `negligible` holds the line to
    show. A slot's best is its standing's target (BiS), or what is worn when
    nothing can be got: a worn slot with nothing to measure against gets a
    standing here, or its BiS row would call the worn trinket BiS. Rings and
    trinkets go slot by slot: a real trinket next to an empty slot whose
    best is a 0.7-point one keeps its badge, and the empty one says "No
    other trinket..."; when both are negligible both say the pair's best.
    The one place that decides it: the badges (bis_badge), the slot's BiS
    and pick, the doll and the MCP read the flag."""
    if gear_score <= 0:
        return

    def best(s: int) -> float | None:
        if s in worn.unknown:
            return None
        if out.get(s):
            return out[s]["target"]
        if s in worn.ids and worn.infos.get(s) is not None:
            return worn.score(s)
        return None

    tops = {s: best(s) for s in EQUIPPED_SLOTS}
    low = {s for s, v in tops.items() if v is not None and v < NEGLIGIBLE_SHARE * gear_score}
    partner = {a: b for x, y in PAIRS for a, b in ((x, y), (y, x))}
    for s in low:
        p = partner.get(s)
        other = p is not None and p not in low and tops.get(p) is not None
        points = max(tops[x] for x in (s, p) if x in low) if p is not None else tops[s]
        says = negligible_says(s, points, other)
        out[s] = {**out[s], "negligible": says} if out.get(s) else {
            "rank": None, "pct": None, "target": tops[s], "negligible": says}


def standings(per_slot: dict, worn: Worn, setups: WeaponSetups, level: int,
              gear_score: float = 0.0) -> dict[int, dict | None]:
    """Each slot's standing against BiS (the best it can hold at this level,
    scored like the upgrades): {"rank": 1 (BiS), 2 (runner-up) or None,
    "pct": the worn score over BiS's, "target": BiS's score}. None where
    there is nothing to measure against (no item for the slot, a
    random-suffix item scored on a guess) or nothing worn is known at all
    (no sheet: every slot would read 0%)."""
    out: dict[int, dict | None] = {}
    if not worn.ids:
        return out
    for slot in EQUIPPED_SLOTS:
        if slot in PAIRED or slot in (MAIN, OFF):
            continue
        cur = worn.score(slot) if slot in worn.ids else None
        if slot in worn.unknown or (slot in worn.ids and worn.infos.get(slot) is None):
            out[slot] = None
            continue
        pool: dict[int, float] = {}
        for _d, _i, c, o in _bis_pool(per_slot.get(slot)):
            pool[c["id"]] = max(pool.get(c["id"], 0.0), o["new"])
        out[slot] = _single(pool, cur)
    for a, b in PAIRS:
        got = _pair(a, b, per_slot, worn)
        for slot in (a, b):
            bad = slot in worn.unknown or (slot in worn.ids and worn.infos.get(slot) is None)
            out[slot] = None if bad else got[slot]
    hands = {MAIN, OFF}
    if hands & worn.unknown or any(s in worn.ids and worn.infos.get(s) is None for s in hands):
        w = None
    else:
        w = _weapons(setups, worn, level)
    out[MAIN] = w
    out[OFF] = w
    mark_negligible(out, worn, gear_score)
    return out


def standing_out(st: dict | None) -> dict | None:
    """The slot's standing as the page and the MCP show it."""
    if not st:
        return None
    if st.get("negligible"):
        # No label (no doll badge, no "BiS"): the line says why; the numbers stay.
        return {"rank": st["rank"], "pct": st["pct"], "label": None, "negligible": st["negligible"]}
    # The colour follows the share (bis_tier), never the rank: a 99% item
    # is BiS-coloured, a 72% one rare, "2nd" or not. "2nd" stays beside
    # the percent, where it still says something.
    top = st["rank"] == 1
    label = "BiS" if top else f"{st['pct']}% of BiS" + (", 2nd best" if st["rank"] == 2 else "")
    return {"rank": st["rank"], "pct": st["pct"], "label": label, "badge": "BiS" if top else f"{st['pct']}%",
            "tier": bis_tier(st.get("share"), top)}


def _bis_new(r: dict) -> float | None:
    """The score a compare result (compare(), WeaponSetups.compare) puts in
    its slot, on BiS's scale: a weapon counts as its whole setup, so a lone
    one-hander or off hand has none (a two-hander is a setup on its own)."""
    if r["slot"] in (MAIN, OFF):
        return r.get("setup_score")
    return r["new"]


def _share(new: float, target: float) -> int:
    # The addon's floor, as _rank (share_pct).
    return share_pct(target, new)


def bis_gain(st: dict | None, r: dict) -> dict | None:
    """An upgrade in BiS terms: the worn item's share of BiS and the
    candidate's ("62% -> 100% of BiS"). Weapons count as whole setups."""
    b = bis_badge(st, r)
    if b["bis_pct"] is None:
        return None
    return {"from_pct": st["pct"], "to_pct": max(b["bis_pct"], st["pct"])}


# `negligible`: the slot's plain line when nothing for it matters much at
# this level (mark_negligible), shown in place of the percents; only on the
# rows of such a slot.
# `bis_tier` and `bis_tier_worn`: the colours of the two (bis_tier).
BADGE = ("bis_pct", "bis_pct_worn", "delta_pct", "bis_tier", "bis_tier_worn", "negligible")
NO_BADGE = {"bis_pct": None, "bis_pct_worn": None, "delta_pct": None, "bis_tier": None, "bis_tier_worn": None}


def bis_badge(st: dict | None, r: dict) -> dict:
    """The badge every item carries wherever it is shown (owner, 2026-11-21):
    `bis_pct`, the item's score as a share of the best its slot can hold at
    this level (the paperdoll's number: 100 is BiS); `bis_pct_worn`, the
    same share for what is worn there now (None for an empty slot); and
    `delta_pct`, the difference. The page says "70% → 91% on your chest"
    (gain_words), never "+21%", which read as 21% more stats. Rings and
    trinkets measure in the slot compare() picks, the weaker of the two
    worn (Gear.lua). st: the slot's standing (standings(); `pct` and
    `target`), r: the item's compare result. All None without a BiS to
    measure against (no candidate, a random-suffix item worn, a lone
    one-hander): no badge, never a guess. A negligible slot
    (mark_negligible): no percents either, its line in `negligible`."""
    if st and st.get("negligible"):
        return {**NO_BADGE, "negligible": st["negligible"]}
    if not st or not st.get("target"):
        return dict(NO_BADGE)
    new = _bis_new(r)
    if new is None:
        return dict(NO_BADGE)
    pct = _share(new, st["target"])
    worn = None if r.get("empty") else st["pct"]
    worn_share = st.get("share", st["pct"])
    return {"bis_pct": pct, "bis_pct_worn": worn, "delta_pct": pct - (worn or 0),
            "bis_tier": bis_tier(new / st["target"] * 100, pct >= 100),
            "bis_tier_worn": None if worn is None else bis_tier(worn_share, st.get("rank") == 1 or worn >= 100)}


def badge_of(u: dict | None) -> dict:
    """The badge fields of a row, for the answers that copy a few keys."""
    return {k: (u or {}).get(k) for k in BADGE}


# A bind-on-equip drop no scan priced (tradeable()): the other route.
AUCTION_WORDS = "; or the auction house: it binds when equipped, no scan of yours priced it"


def source_text(s: dict, short: bool = False) -> str:
    """One source in a few words: 'quest Tharil'zun (Redridge Mountains, req 18)'.
    A ForeverDB source says how sure it is: "seen in Forever, 16 kills",
    "Classic data, may differ in Forever" (basis_words). short: a craft says
    its next step and its gold, not its whole plan (the analysis' tables and
    brief, which have a size; the professions tool has the rest)."""
    basis = basis_words(s)
    if s["kind"] == "bags":
        return "in your bags: equip it"
    if s["kind"] == "bank":
        return "in your bank: take it out at a banker and equip it"
    if s["kind"] == "quest":
        where = ", ".join(x for x in (s.get("zone"), f"req {s['req_level']}" if s.get("req_level") else None,
                                      "dungeon quest" if s.get("dungeon") else None,
                                      f"one of {s['choices']} rewards" if (s.get("choices") or 0) > 1 else None,
                                      basis or None) if x)
        work = f": {s['work_says']}" if s.get("work_says") else ""
        return f"quest {s.get('name') or s.get('quest_id')} ({where}){work}"
    if s["kind"] == "drop":
        chance = f", {chance_words(s)}" if s.get("chance_pct") is not None else ""
        tail = f" ({basis})" if basis else ""
        tail += AUCTION_WORDS if s.get("auction") == "unpriced" else ""
        if s.get("world"):
            lv = s.get("levels_drop")
            seen = f", seen in {s['zone']}" if s.get("zone") else ""
            return f"world drop{f' from level {lv[0]}-{lv[1]} creatures' if lv else ''}{seen}{chance}{tail}"
        inst = ""
        if s.get("instance"):
            lv = s.get("levels")
            inst = f" ({s['instance']}{f', levels {lv[0]}-{lv[1]}' if lv else ''})"
        who = s.get("boss") or ("an unnamed creature, not placed yet" if s.get("npc_id") and not s.get("instance")
                                else "trash")
        foe = s.get("foe") or {}
        lv = foe.get("levels") or []
        if lv and lv[-1]:
            rank = f" {foe['rank']}" if foe.get("rank") not in (None, "normal") else ""
            who = f"{who} (level {lv[0]}{f'-{lv[1]}' if lv[1] != lv[0] else ''}{rank})"
        elif s.get("rare"):
            who = f"{who} (rare)"
        if s.get("boss") and s.get("unplaced"):
            who = f"{who}, not placed yet"
        where = f" in {s['zone']}" if s.get("zone") else ""
        if s.get("chance_pct") is None and s.get("npc_id"):
            # Under MIN_DROP_KILLS kills there is no rate: say the sample.
            n = s.get("kills")
            chance = ", no drop rate known" + (f" ({n} kill{'s' if n != 1 else ''} counted)" if n else "")
        return f"drop: {who}{where}{inst}{chance}{tail}"
    if s["kind"] == "ah":
        share = f", {s['gold_share_pct']:g}% of your gold" if s.get("gold_share_pct") is not None else ""
        return (f"auction house: {price_text(s['price_copper'])}{share}, "
                f"{ahsource.seen_text(s.get('seen_days_ago'))}"
                + (f" ({s['seen_day']})" if s.get("seen_day") else "") + (" (cheap)" if s.get("cheap") else ""))
    tail = f" ({basis})" if basis else ""
    if s["kind"] == "vendor":
        price = f", {price_text(s['price_copper'])}" if s.get("price_copper") else ""
        zone = f" in {s['zone']}" if s.get("zone") else ""
        return f"vendor: {s.get('name') or 'a vendor'}{zone}{price}{tail}"
    if s["kind"] == "reputation":
        return f"reputation: {s.get('name') or 'a faction'} {s.get('standing') or ''}".rstrip() + rep_words(s) + tail
    if s["kind"] == "pvp":
        if s.get("rank") is None:
            return f"PvP: a rank reward, the rank isn't in the data (Wowhead Forever's tooltip has it){tail}"
        return f"PvP: rank {s.get('rank')} reward{pvp_words(s)}{tail}"
    if s["kind"] == "container":
        what = "object" if s.get("object") else "container"
        chance = f", {s['chance_pct']}%" if s.get("chance_pct") is not None else ""
        zone = f" in {s['zone']}" if s.get("zone") else ""
        ah = AUCTION_WORDS if s.get("auction") == "unpriced" else ""
        return f"{what}: {s.get('name') or '?'}{zone}{chance}{tail}{ah}"
    if s["kind"] != "craft":  # a kind the gear data names that has no words here
        return f"{s['kind']}: {s.get('name') or s.get('zone') or '?'}"
    p = s.get("plan") or {}
    profession = s.get("profession") or "profession"
    if s.get("skill") is not None:
        profession += f" {s['skill']}"
    if short and p.get("action"):
        label = "Total" if p.get("cost_complete") else "Priced part"
        gold = f" {label} ~{price_text(p['craft_copper'])}." if p.get("craft_copper") else ""
        buy = f" Or buy it: {price_text(p['buy_copper'])}." if p.get("buy_copper") else ""
        return f"craft: {profession}; {p['action']}{gold}{buy}{tail}"
    return f"craft: {profession}; {craft_status(s)}{tail}"


def rep_words(s: dict) -> str:
    """What the character holds against a reputation source, in words."""
    if s.get("met"):
        return f" (you're {s.get('your_standing')})"
    if s.get("met") is None:
        return " (your standing isn't recorded: Altoholic saves it)"
    if not s.get("your_standing"):
        return " (not met yet)"
    to_go = f": {s['rep_to_go']:,} rep to go" if s.get("rep_to_go") else ""
    return f" (you're {s['your_standing']}{to_go})"


def pvp_words(s: dict) -> str:
    """What the character holds against a PvP rank source, in words."""
    if s.get("your_rank") is None:
        return " (your PvP rank isn't recorded yet)"
    if s.get("met"):
        return f" (you hold rank {s['your_rank']})"
    you = "you have no PvP rank" if s["your_rank"] == 0 else f"you're rank {s['your_rank']}"
    return f" (rank {s.get('rank')} needed, {you})"


def source_link(s: dict) -> str | None:
    """The Wowhead page of a source: the quest, the boss or vendor, the craft's
    spell, the container."""
    container = ("object", s["object_id"]) if s.get("object_id") else ("item", s.get("container_item_id"))
    kind, i = {"quest": ("quest", s.get("quest_id")), "drop": ("npc", s.get("npc_id")),
               "vendor": ("npc", s.get("npc_id")), "craft": ("spell", s.get("spell_id")),
               "container": container}.get(s.get("kind"), (None, None))
    return wowhead_url(kind, i) if kind and isinstance(i, int) and i > 0 else None


def sources_credited(tree) -> bool:
    """Whether an answer shows a source from ForeverDB's data anywhere (a
    `via: foreverdb` source): then it carries SOURCE_CREDIT (wowstats.mcp.tools.call)."""
    stack = [tree]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            if v.get("via") == "foreverdb" or v.get("placement") == "foreverdb":
                return True
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return False


def gain_words(u: dict) -> str:
    """An item's gain in the page's words (web/app.js upText): the slot's
    BiS share from what's worn to this item, "70% → 91% on your chest",
    "empty → 91% on your chest" when nothing is worn there. Weapons are one
    setup: "on your weapons". The points when it has no badge ("+4.3
    points"); with the reason on a negligible slot (mark_negligible): "+0.7
    points, no trinket matters much at your level" (no brackets: lines sit
    inside them, "Roogug's Severed Head (+0.7 points, ...)")."""
    if u.get("negligible"):
        why = u["negligible"].split(":")[0]
        return f"+{u.get('gain') or 0:.1f} points, {why[0].lower()}{why[1:]}"
    if u.get("bis_pct") is None:
        return f"+{u.get('gain') or 0:.1f} points"
    return f"{share_words(u)} on your {slot_words(u)}"


def share_words(u: dict) -> str:
    """The BiS share from what's worn to the item, "70% → 91%" or "empty →
    91%": the figure an Overview move leads with (insights.move_figure),
    the start of gain_words' line. Only for an item with a share (bis_pct)."""
    worn = u.get("bis_pct_worn")
    return f"{'empty' if worn is None else f'{worn}%'} → {u['bis_pct']}%"


def slot_words(u: dict) -> str:
    """The slot as the lines say it: "chest", and "weapons" for a hand (one setup)."""
    name = u.get("slot_name") or "gear"
    return "weapons" if name in ("Main hand", "Off hand") else name.lower()


# What marks an answer as carrying a gear score (scored): a badge or BiS
# field, or the words gain_words writes.
SCORE_KEYS = frozenset({"bis_pct", "bis_pct_worn", "gear_score", "bis_by_slot", "bis_unknown", "gain_points",
                        "upgrade_gain"})
_SCORE_WORDS = re.compile(r"\d+% → \d+% on your|empty → \d+% on your|\d+% of BiS|\+\d+(\.\d)? points")


def scored(tree) -> bool:
    """Whether an answer shows a gear score anywhere (a badge, a standing, a
    BiS, an upgrade's gain): then it credits ForeverDB.net (owner,
    2026-11-24: "Their link every time as we reverse engineered the
    tables"). wowstats.mcp.tools.call adds `score_source` to such answers."""
    stack = [tree]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            for k, x in v.items():
                if k in SCORE_KEYS or (k == "standing" and isinstance(x, dict) and "pct" in x):
                    return True
                stack.append(x)
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str) and _SCORE_WORDS.search(v):
            return True
    return False


def bis_by_slot(stand: dict[int, dict | None]) -> dict[str, dict]:
    """The standings as an answer carries them (string keys, JSON), for the
    rows scored outside advise(): instance_loot() reads them back."""
    return {str(k): {"pct": v["pct"], "target": v["target"],
                     **({"share": _r(v["share"], 4)} if v.get("share") is not None else {}),
                     **({"negligible": v["negligible"]} if v.get("negligible") else {})}
            for k, v in stand.items() if v}


def bis_order(u: dict | None) -> tuple:
    """The ranking by BiS (owner, 2026-11-21): the slot furthest from BiS
    first; anything without a BiS to measure against after, in its old
    order. Within a slot every candidate starts from the same item and
    measures against the same BiS, so the points that break the tie (the
    gain, less for an item built for someone else: wowstats.gearfit) rank
    the one closing most of the gap first, an on-spec item before a
    slightly bigger one made for a healer."""
    b = (u or {}).get("bis")
    if not b:
        return (1, 0)
    return (0, b["from_pct"])


def _slot_group(u: dict) -> str:
    return "Weapon" if u.get("slot") in (MAIN, OFF) else SLOT_NAMES.get(u.get("slot"), "")


def alternatives(upgrades: list[dict]) -> None:
    """On each upgrade built for someone else, the best upgrade for the
    same slot that is built for this spec (or fits any), wearable as soon:
    its name, gain, level and where it comes from. The list is in ranking
    order, so the first one found is the best."""
    for u in upgrades:
        f = u.get("fit") or {}
        if f.get("for_you") not in ("spec", "class"):
            continue
        alt = next((a for a in upgrades if a is not u and a["item_id"] != u["item_id"]
                    and _slot_group(a) == _slot_group(u) and (a.get("fit") or {}).get("for_you") in ("yes", "any")
                    and (a["now"] or not u["now"])), None)
        u["fit"] = {**f, "alternative": None if alt is None else {
            **{k: alt.get(k) for k in ("item_id", "name", "quality", "gain", "level", "now", "slot_name", *BADGE)},
            "label": alt["fit"]["label"], "sources": alt.get("sources", [])[:2]}}


# --- weapons -----------------------------------------------------------------

WEAPON_INV = {13, 14, 17, 21, 22, 23}
MAIN_INV = {13, 21}


def _pid(part: dict) -> int | None:
    return part["c"]["id"] if part.get("c") else part.get("id")


def _held_part(part: dict | None) -> bool:
    """A part the character already has: worn, or in its bags or bank."""
    return part is None or part["c"] is None or all(x["kind"] in HELD for x in part["c"]["sources"])


def _lead(part: dict, partner: dict | None) -> tuple[dict, dict | None]:
    """Which of a setup's two parts the row is about: the one to go and get.
    An off hand in the bags beside a one-hander that drops in a dungeon is
    the dungeon's upgrade, worn with what the bags hold, never "equip it
    now" (a two-hander leaves the off hand nothing to hold it)."""
    if partner is not None and _held_part(part) and not _held_part(partner):
        return partner, part
    return part, partner


class WeaponSetups:
    """What goes in the hands, weighed as a whole: the best two-hander
    against the best main hand + off hand pair (Gear.lua compare: a
    two-hander against main hand + off hand; a one-hander against a worn
    two-hander together with an off-hand piece). Each part is an item the
    character can get (a candidate) or the one it wears."""

    def __init__(self, cands: list[dict], worn: Worn, w: dict, dual: bool, level: int,
                 names: dict | None = None, style: str = "any"):
        self.worn, self.level, self.names, self.style = worn, level, names or {}, style
        main = worn.infos.get(MAIN)
        self.worn_two = bool(main and main["inv"] == 17)
        self.current = worn.hands()
        self.parts: list[dict] = []  # {c, role, score, at}
        for c in cands:
            inv = c["info"]["inv"]
            keep = 1 - effort_penalty(c.get("effort", EASY), level)
            if inv == 17:
                sc = score_with(c["info"], w, False, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "two", "score": sc, "adj": sc * keep})
            if inv in MAIN_INV:
                sc = score_with(c["info"], w, False, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "main", "score": sc, "adj": sc * keep})
            if self._off_ok(c["info"], dual):
                sc = score_with(c["info"], w, True, standalone=False) + worn.bonus((MAIN, OFF), c["id"])
                self.parts.append({"c": c, "role": "off", "score": sc, "adj": sc * keep})
        # What is worn can stay.
        if worn.ids.get(MAIN):
            role = "two" if self.worn_two else "main"
            sc = worn.scores.get(MAIN, 0) + worn.bonus((MAIN, OFF), worn.ids[MAIN])
            self.kept = {role: {"c": None, "role": role, "score": sc, "adj": sc,
                                "id": worn.ids[MAIN]}}
        else:
            self.kept = {}
        if worn.ids.get(OFF):
            sc = worn.scores.get(OFF, 0) + worn.bonus((MAIN, OFF), worn.ids[OFF])
            self.kept["off"] = {"c": None, "role": "off", "score": sc, "adj": sc,
                                "id": worn.ids[OFF]}
        self._pools: dict = {}
        self._ranked: dict = {}
        self._of: dict[int, list[dict]] = {}  # each candidate's parts, in order (compare)
        for p in self.parts:
            self._of.setdefault(id(p["c"]), []).append(p)

        # Only partners in the same set can change a pair's score beyond
        # the two individual contributions against the untouched slots.
        self._set_parts = {}
        if worn.sets:
            for p in [*self.parts, *self.kept.values()]:
                for group in worn.sets.by_item.get(_pid(p), ()):
                    self._set_parts.setdefault((p["role"], group), []).append(p)

    def _mates(self, part, role, level):
        if self._set_parts:
            for group in self.worn.sets.by_item.get(_pid(part), ()):
                for mate in self._set_parts.get((role, group), ()):
                    if role == "off" and mate["c"] and _pid(mate) == self.worn.ids.get(OFF):
                        continue
                    if _pid(mate) != _pid(part) and (mate["c"] is None or mate["c"]["at"] <= level):
                        yield mate

    def _joint(self, part, mate):
        if not (part and mate and self._set_parts):
            return 0.0
        a, b = _pid(part), _pid(mate)
        groups = self.worn.sets.by_item
        if not any(g in groups.get(b, ()) for g in groups.get(a, ())):
            return 0.0
        bonus = self.worn.bonus
        hands = (MAIN, OFF)
        return bonus(hands, a, b) - bonus(hands, a) - bonus(hands, b)

    def _pair_score(self, part, mate, by="score"):
        return part[by] + (mate[by] if mate else 0) + self._joint(part, mate)

    def _best_partner(self, part, role, max_at, raw=False):
        best = self._best(role, max_at, exclude=_pid(part), raw=raw)
        # When both solo scores include the same threshold the best
        # independent partner can lose to an unrelated one.
        if self._joint(part, best) < 0:
            candidates = self._pool(role, max_at, exclude=_pid(part))
        else:
            candidates = self._mates(part, role, max_at)
        by = "score" if raw else "adj"
        for mate in candidates:
            if self._pair_score(part, mate, by) > self._pair_score(part, best, by):
                best = mate
        return best

    def _off_ok(self, info: dict, dual: bool) -> bool:
        """What the spec holds in the off hand (ForeverDB's styles): a
        dual-wielder a weapon, a shield tank a shield, anyone else whatever
        it can hold."""
        inv = info["inv"]
        if not (inv in (14, 23) or (inv in (13, 22) and dual)):
            return False
        if self.style == "dw":
            return info.get("class") == 2
        if self.style == "shield":
            return inv == 14 and info.get("subclass") == 6
        return True

    def _whole_pool(self, role: str, max_at: int) -> list[dict]:
        """_pool with nothing excluded, worked out once per (role, max_at):
        the parts and what is worn are fixed once made (__init__), and a
        compare() per candidate asked for the same pools tens of thousands
        of times per gear answer (2026-12-09 profile: 126k scans, 12 s of a
        165 s build)."""
        k = (role, max_at)
        got = self._pools.get(k)
        if got is None:
            got = [p for p in self.parts if p["role"] == role and p["c"]["at"] <= max_at
                   and not (role == "off" and p["c"]["id"] == self.worn.ids.get(OFF))]
            if role in self.kept:
                got.append(self.kept[role])
            self._pools[k] = got
        return got

    def _pool(self, role: str, max_at: int, exclude: int | None = None) -> list[dict]:
        whole = self._whole_pool(role, max_at)
        return list(whole) if exclude is None else [p for p in whole if _pid(p) != exclude]

    def _best(self, role: str, max_at: int, exclude: int | None = None, raw: bool = False) -> dict | None:
        # The score less its effort's penalty (effort_penalty), or the score
        # alone for the BiS (raw); ForeverDB's order on a tie: the higher
        # item level, then the lower ID. The pool ranked once (a stable sort:
        # the first of equal keys first, as max() picks it), then the first
        # part that isn't the one excluded: max() over the pool less it.
        k = (role, max_at, raw)
        ranked = self._ranked.get(k)
        if ranked is None:
            by = "score" if raw else "adj"
            ranked = self._ranked[k] = sorted(
                self._whole_pool(role, max_at), reverse=True,
                key=lambda p: (p[by], p["c"] is None, (p["c"] or {}).get("info", {}).get("ilvl") or 0,
                               -(_pid(p) or 0)))
        if exclude is None:
            return ranked[0] if ranked else None
        return next((p for p in ranked if _pid(p) != exclude), None)

    def best_setup(self, max_at: int, raw: bool = False) -> dict | None:
        """The best whole setup with parts available by level max_at,
        ForeverDB's way: the best two-hander against the best main hand and
        the best other off hand (an off-hand weapon at half its damage), a tie to the
        two-hander; a dual-wielder or a shield tank takes the pair whenever
        it has both hands, a two-hand spec the two-hander whenever it has one."""
        two = self._best("two", max_at, raw=raw)
        two = {"total": two["score"], "adj": two["adj"], "main": two, "off": None} if two else None
        # The best main hand, then the best off hand that isn't that item.
        m = self._best("main", max_at, raw=raw)
        by = "score" if raw else "adj"
        pair = None
        if m:
            independent = self._best("off", max_at, exclude=_pid(m), raw=raw)
            o = self._best_partner(m, "off", max_at, raw)
            best = self._pair_score(m, o, by)
            if self._joint(m, independent) < 0:
                mains = self._whole_pool("main", max_at)
            else:
                mains = (p for (role, _), parts in self._set_parts.items() if role == "main"
                         for p in parts if not p["c"] or p["c"]["at"] <= max_at)
            for part in mains:
                mate = self._best_partner(part, "off", max_at, raw)
                value = self._pair_score(part, mate, by)
                if value > best:
                    m, o, best = part, mate, value
            pair = {"total": self._pair_score(m, o), "adj": best, "main": m, "off": o}
        if raw:
            for x in (two, pair):
                if x:
                    x["adj"] = x["total"]
        if two is None or pair is None:
            return two or pair
        if self.style == "2h":
            return two
        if self.style in ("dw", "shield") and pair["off"] is not None:
            return pair
        return two if two["adj"] >= pair["adj"] else pair

    def by_kind(self, max_at: int) -> dict:
        """The best two-hander and the best main hand + off hand pair, each
        on its own (a levelling BiS list ranks each setup apart): {"two":
        (score, part), "pair": (score, main, off)}, a kind with no part left
        out."""
        out: dict = {}
        two = self._best("two", max_at)
        if two:
            out["two"] = (two["score"], two)
        for m in self._pool("main", max_at):
            o = self._best_partner(m, "off", max_at)
            total = self._pair_score(m, o)
            if "pair" not in out or total > out["pair"][0]:
                out["pair"] = (total, m, o)
        return out

    def _with(self, part: dict | None, out) -> dict | None:
        """The partner in a setup, in the answer's shape."""
        if part is None:
            return {"kind": "empty"}
        if part["c"] is None:
            slot = OFF if part["role"] == "off" else MAIN
            return {"kind": "worn", "item_id": part["id"], "slot_name": SLOT_NAMES[slot],
                    "name": self.names.get(slot) or forever.item_name(part["id"])}
        return {"kind": "get", **out(part["c"], {"slot": OFF if part["role"] == "off" else MAIN, "new": part["score"],
                                                  "delta": part["score"], "pct": None, "empty": False})}

    def _r(self, slot: int, part: dict, total: float) -> dict:
        delta = total - self.current
        return {"slot": slot, "old": self.current, "new": part["score"], "delta": delta,
                "pct": delta / self.current * 100 if self.current > 0 else None,
                "empty": self.current == 0, "score": part["score"], "equipped": False, "setup_score": total}

    def row(self, bucket: str, out, raw: bool = False) -> dict | None:
        """The equipment panel's weapon line for `bucket` (now / soon): the
        part to get, on the main hand row (with its partner) or, when only
        the off hand changes, on the off-hand row. raw: the setup that
        scores most whatever it takes to get (the slot's BiS)."""
        best = self.best_setup(self.level if bucket == "now" else self.level + SOON_LEVELS, raw)
        if not best or best["total"] <= self.current + 1e-9:
            return None
        m, o = best["main"], best["off"]
        # "Next" only names a setup that needs something not yet in reach.
        if bucket == "soon" and not any(p and p["c"] is not None and p["c"]["at"] > self.level for p in (m, o)):
            return None
        if m["c"] is not None and o is not None and _lead(m, o)[0] is o:
            r = self._r(OFF, o, best["total"])
            row = out(o["c"], r)
            row["with"] = self._with(m, out)
        elif m["c"] is not None:
            r = self._r(MAIN, m, best["total"])
            row = out(m["c"], r)
            if m["role"] == "main":
                row["with"] = self._with(o, out)
        elif o and o["c"] is not None:
            r = self._r(OFF, o, best["total"])
            row = out(o["c"], r)
            row["with"] = self._with(m, out)
        else:
            return None
        row.update(self.worn.changes((MAIN, OFF), _pid(m), _pid(o) if o else None))
        row["setup_score"] = _r(best["total"], 2)
        return row

    def _partner(self, p: dict, owned_only: bool) -> dict | None:
        """The other hand for a one-hand part p. Beside a worn one-hander
        (or nothing in the hands) it is what the other hand holds now: an
        off hand is scored with the main hand worn, never with the best main
        hand on the list, which put that main hand's gain on every off hand
        (a level 33 character's 30 off hands, all scored with one unworn
        weapon). Only against a worn two-hander does a one-hand part need a
        partner it doesn't wear, and then one it can wear now."""
        other = "off" if p["role"] == "main" else "main"
        if not self.worn_two:
            kept = self.kept.get(other)
            return kept if kept and kept["id"] != p["c"]["id"] else None
        if owned_only:
            held = (w for w in self._pool(other, self.level, exclude=p["c"]["id"]) if _held_part(w))
            return max(held, key=lambda w: self._pair_score(p, w), default=None)
        return self._best_partner(p, other, self.level)

    def compare(self, c: dict, *, owned_partner: bool = False) -> dict | None:
        """compare() for one weapon: the best setup it is part of, against
        what is worn in both hands."""
        best = None
        for p in self._of.get(id(c), ()):
            if p["role"] == "two":
                total, partner = p["score"], None
            else:
                partner = self._partner(p, owned_partner)
                if self.worn_two and p["role"] == "off" and partner is None:
                    continue
                total = self._pair_score(p, partner)
            if best is None or total > best[0]:
                best = (total, p, partner)
        if best is None:
            return None
        total, p, partner = best
        lead, other = _lead(p, partner)
        r = self._r(OFF if lead["role"] == "off" else MAIN, lead, total)
        r.update(self.worn.changes((MAIN, OFF), _pid(p), _pid(partner) if partner else None))
        r["lead"] = lead["c"]
        if lead["role"] != "two":
            r["with_part"] = other
        return r

    def partner(self, r: dict, out) -> dict | None:
        return self._with(r.get("with_part"), out) if "with_part" in r else None


SPEC_WHY = {
    "page": "you picked it on this page",
    "server": "the site's WEIGHTS setting picks {label} for this character",
    "picked": "you picked {label} in {addon}",
    "default": "it's the usual leveling spec for a {cls}",
}


SHORT_SOURCE = {"page": "this page", "server": "site setting",
                "talents": "most talent points", "picked": "your pick", "default": "leveling default"}


def scored_for(ref: Reference, cls, sheet: dict, weights: str | None = None) -> dict | None:
    """What the gear advice scores for, for the character card: {key, label,
    source} (the advice's own order, without a page choice). None when gear
    advice is off or the class is unknown."""
    token = class_token(cls)
    if not ref.available or not token or token not in (ref.gear.get("CLASSES") or {}):
        return None
    key, how = resolve_spec(ref, token, sheet, None, weights)
    if not key:
        return None
    label = next((s["label"] for s in specs_of(ref, token) if s["key"] == key), key)
    return {"key": key, "label": label, "source": SHORT_SOURCE.get(how, how)}


def capstone_rule() -> tuple[int, int] | None:
    """(level, points) of a tree's last talent, from the knowledge base's
    talents.points: one point a level from first_level, so capstone_points
    by first_level + capstone_points - 1 (31 by 40 on Forever). None when
    the KB has no such rule: no check."""
    v = (kb.static_rule("talents.points") or {}).get("value") or {}
    if not v.get("first_level") or not v.get("capstone_points"):
        return None
    return v["first_level"] + v["capstone_points"] - 1, v["capstone_points"]


def capstone_check(ref: Reference, cls, key: str, level, tree_points: dict[str, int],
                   capstone: str | None = None) -> str | None:
    """One neutral line when the weights' tree can't reach its 31-point
    talent by level 40 without a respec: only from level 30, only when the
    talents are known. tree_points: tree name -> points (the frame's names).
    The respec cost isn't in any data the kit reads, so it isn't given."""
    token = class_token(cls)
    rule = capstone_rule()
    if rule is None:
        return None
    CAPSTONE_LEVEL, CAPSTONE_POINTS = rule  # noqa: N806 - the names the line reads
    if not isinstance(level, int) or not (CAPSTONE_LEVEL - 10 <= level < CAPSTONE_LEVEL) or not tree_points:
        return None
    mine = sum(p for t, p in tree_points.items() if spec_key(ref, token, t) == key)
    if mine + (CAPSTONE_LEVEL - level) >= CAPSTONE_POINTS:
        return None
    label = next((s["label"] for s in specs_of(ref, token) if s["key"] == key), key)
    talent = capstone or f"{label}'s 31-point talent"
    return (f"{talent} at {CAPSTONE_LEVEL} = full respec into {label}: {mine} point{'s' if mine != 1 else ''} "
            f"there now, {CAPSTONE_LEVEL - level} more by level {CAPSTONE_LEVEL}, {CAPSTONE_POINTS} needed.")


def spec_why(ref: Reference, cls: str, key: str, label: str, how: str, sheet: dict) -> str:
    """Where the spec came from, in plain words: "Scored for Shadow because
    most of your talent points are there (Shadow 21, Discipline 5, as
    Battle.net last read them)", naming who read them (sheet talents_from:
    Battle.net, or the addon whose whole build it is)."""
    if how == "talents":
        pts = [t for t in sheet.get("talents") or [] if isinstance(t, dict) and t.get("points")]
        shown = ", ".join(f"{t.get('tree') or '?'} {t['points']}" for t in sorted(pts, key=lambda t: -t["points"]))
        why = (f"most of your talent points are in {label} ({shown}, as {sheet.get('talents_from') or 'Battle.net'} "
               f"last read them) and nothing "
               f"else picks a spec: pick one on the gear page or set the site's WEIGHTS to score for another")
    else:
        addon = sheet.get("spec_from") or "a gear addon (ForeverLevelingBiS or GearQuestForever)"
        why = SPEC_WHY.get(how, how).format(label=label, addon=addon, cls=cls.title())
        if how == "default":
            why += (". No talents known yet: once Battle.net's read (every 2 hours) knows the character, or an "
                    "addon that saves the whole build (ForeverDB, WoWSims Exporter) sends one, the tree with "
                    "the most points is the hint")
    return f"Scored for {label} because {why}."


def advise_rows(rows: list[dict], weights: str | None = None, battlenet=None, mode: str | None = None,
                pvp: bool = False) -> dict | None:
    """advise() from one character's stored events as the analysis' prep
    reads them (wowstats.analysis.prep.query): the newest sheet, the level
    and zone of the newest record, the quests seen handed in, the newest
    bags and bank. Every upgrade
    is kept (`upgrades_all`). None without a sheet or a level; a GearError
    passes through. `battlenet`: the item ids Battle.net says it wears now
    (wowstats.quests.with_battlenet), read live by the caller."""
    got = newest_sheet(rows, battlenet)
    if got is None:
        return None
    sh, level, zone, done = got
    return advise(reference(), sh, level=level, zone=zone, done=done, weights=weights, every=True,
                  held=newest_bags(rows), mode=mode, pvp=pvp, log=quests.in_log(rows, done),
                  route=quests.position(r for r in rows if r.get("kind") == "step"))


# --- what each dungeon holds for one character -------------------------------


def instance_loot(ref: Reference, sheet: dict, *, level: int, spec: str | None = None,
                  weights: str | None = None, bis: dict | None = None,
                  mode: str | None = None, held: dict | None = None,
                  fights: dict | None = None) -> dict[str, list[dict]]:
    """Every item a dungeon gives this character, by the dungeon's area ID:
    its bosses' drops (with the chance) and the rewards of its own quests
    (the quests whose zone is the dungeon), each scored with the character's
    weights and set against what it wears (Gear.lua compare). Unlike
    advise(), whatever the item's level, whether it is an upgrade or worn
    already, and whether the quest was handed in: the dungeon panel marks
    each one obtained or missing (wowstats.plan.dungeonview). Weapons are
    compared one by one here; the advice's setups (WeaponSetups) give the
    gain for the ones it lists, which the panel prefers. bis: the advice's
    `bis_by_slot` (advise()), so each row carries the same badge
    (bis_badge); a one-hander, scored alone here, has none."""
    from wowstats import gearfit

    cx = _context(ref, sheet, level, None, None, spec, weights, mode, fights=fights)
    cx.who.bags = {i for i, where in held_where(held).items() if where == "bags"}
    summons = forever.data().get("summons") or {}
    quests = ref.data.get("quests") or {}
    out: dict[str, list[dict]] = {}
    for sid, srcs in (ref.data.get("sources") or {}).items():
        item_id = int(sid)
        info = item_for(ref, item_id, cx.w)
        if not info:
            continue
        usable, _, min_level = usability(ref, info, cx.cls, cx.level, cx.who)
        if not usable:
            continue
        by_area: dict[str, dict] = {}
        for s in srcs:
            if s.get("kind") == "drop":
                summon = summons.get(str(s.get("npc")))
                if summon and not cx.who.bags.issuperset(summon["items"]):
                    continue
                a = forever.area(s.get("zone")) or {}
                if a.get("instance") != "dungeon":
                    continue
                d = by_area.setdefault(str(s["zone"]), {"drops": [], "quests": []})
                # A boss ForeverDB names without its creature id (Infurnus,
                # Durgen Dirgehammer in the Hall of Thanes) is still that boss.
                drop = {"boss": s.get("npc_name"), "npc_id": s.get("npc") or None,
                        **({"uncertain": _basis(s)["basis"]} if s.get("uncertain") else {}),
                        **({"source": "Polestar's Codex"} if s.get("rate_from") == "codex" else {}),
                        "chance_pct": s.get("pct"), **({"kills": s["kills"]} if s.get("kills") else {}),
                        "wing": (_wing_area(a, s.get("npc")) or {}).get("name") or s.get("zone_name") or a.get("name")}
                if summon:
                    drop["summon"] = summon["note"]
                if drop not in d["drops"]:
                    d["drops"].append(drop)
            elif s.get("kind") == "quest":
                # The dungeon is forever-db's zone of the quest, where it is
                # done; Polestar's zone is where its giver stands (a city
                # for most dungeon quests), so it only names the dungeon for
                # a quest picked up inside.
                q = quests.get(str(s.get("quest"))) or {}
                zone = forever.quest_dungeon(s.get("quest"))
                if zone is None and (forever.area(q.get("zone")) or {}).get("instance") == "dungeon":
                    zone = q["zone"]
                if zone is None:
                    continue
                src = _source(ref, s, cx.who, info, item_id)  # who.done is empty: handed-in quests stay
                if src:
                    d = by_area.setdefault(str(zone), {"drops": [], "quests": []})
                    if all(x["quest_id"] != src["quest_id"] for x in d["quests"]):
                        d["quests"].append({k: src.get(k) for k in ("quest_id", "name", "level", "req_level",
                                                                    "choices")})
        if not by_area:
            continue
        r = compare(info, item_id, cx.worn, cx.w, cx.dual)
        at = max([min_level] + [_source_level({"kind": "quest", **q}) for d in by_area.values() for q in d["quests"]])
        # A dungeon item its quests don't give is a group drop: the factor
        # for an item others usually roll for first (wowstats.gearfit).
        group = [{"kind": "drop", "dungeon": True}] if not any(d["quests"] for d in by_area.values()) else \
            [{"kind": "quest"}]
        f = gearfit.fit(ref, info, cx.cls, cx.key, cx.how, cx.level, cx.w, group, cx.points, cx.mode)
        # A two-hander is a whole setup; any other weapon alone isn't one.
        rb = {**r, "setup_score": r["new"]} if info["inv"] == 17 else r
        unknown = cx.worn.unranked(r["slot"])
        badge = dict(NO_BADGE) if unknown else bis_badge((bis or {}).get(str(r["slot"])), rb)
        row = {**_item_out(ref, item_id, info, w=cx.w, as_offhand=r["slot"] == OFF), "level": at,
               "slot": r["slot"], **badge,
               "slot_name": SLOT_NAMES.get(r["slot"]), "score": _r(r["score"], 2),
               "gain": None if unknown else _r(r["delta"], 2),
               "gain_pct": None if unknown else _r(r.get("pct")), "fills_empty": bool(r["empty"]),
               "equipped": bool(r.get("equipped")), "fit": f,
               **({"set_changes": r["set_changes"]} if r.get("set_changes") else {}),
               "value": None if unknown else _r(r["delta"] * f["factor"], 2)}
        for area_id, d in by_area.items():
            d["drops"].sort(key=lambda x: -(x["chance_pct"] or 0))
            out.setdefault(area_id, []).append({**row, **d})
    for items in out.values():
        items.sort(key=lambda x: (-(x["score"] or 0), x["item_id"]))
    return out


def _when(r: dict):
    return str(r.get("_time") or r.get("_t") or "")


def _ints(v) -> list:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _int_or_none(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def standings_of(rows: list[dict]) -> tuple[dict | None, int | None]:
    """(reputations, PvP rank) from the character's events: {faction id:
    (reaction 1-8, points from the start of Neutral)}, the newest of the
    Recorder's rep records (kind rep) and Altoholic's snapshots (kind reps)
    per faction, None when neither sent any. The PvP rank is the newest
    wow-foreverdb kind pvp event (the game's own number, from Syndicator's or
    Altoholic's currency 3473 or ForeverDB's armory snapshot, so it wins);
    without one, 0 when Altoholic's lifetime
    honorable kills are 0, else None (unknown)."""
    seen: dict[int, tuple] = {}
    any_reps = False
    hk = None
    rank = None
    candidates = (r for r in rows if r.get("kind") in ("rep", "reps", "stats", "pvp"))
    for r in sorted(candidates, key=_when):
        if r.get("feed") == "wow-recorder" and r.get("kind") == "rep":
            any_reps = True
            fid, reaction = _int_or_none(r.get("faction_id")), _int_or_none(r.get("reaction"))
            if fid is not None and reaction is not None:
                seen[fid] = (reaction, _int_or_none(r.get("standing")))
        elif r.get("feed") == "wow-altoholic" and r.get("kind") == "reps":
            any_reps = True
            for f in _ints(r.get("factions")):
                if isinstance(f, list) and len(f) == 3:
                    fid, reaction, pts = (_int_or_none(x) for x in f)
                    if fid is not None and reaction is not None:
                        seen[fid] = (reaction, pts)
        elif r.get("feed") == "wow-altoholic" and r.get("kind") == "stats":
            v = _int_or_none(r.get("honorable_kills"))
            if v is not None:
                hk = v
        elif r.get("feed") == "wow-foreverdb" and r.get("kind") == "pvp":
            v = _int_or_none(r.get("pvp_rank"))
            if v is not None and 0 <= v <= 14:
                rank = v
    if rank is None and hk == 0:
        rank = 0
    return (seen if any_reps else None), rank


def favor_of(rows: list[dict]) -> int | None:
    """The Merchant's Favor the character holds: the newest wow-foreverdb kind favor event (currency 3402 from
    Altoholic's or Syndicator's save, shipper extract_favor); None when no addon recorded it."""
    got = latest = None
    for r in rows:
        if r.get("feed") == "wow-foreverdb" and r.get("kind") == "favor":
            v = _int_or_none(r.get("merchant_favor"))
            when = _when(r)
            if v is not None and v >= 0 and (latest is None or when >= latest):
                got, latest = v, when
    return got


# The Merchant's Favor camps (Azeroth Commerce Authority, Durotar Supply and Logistics): the reputation a
# hand-in gave them is measured from the character's own readings (turn_in_gains), as no source the
# product may use gives it (#622: not the client's tables or hotfix cache, not ForeverDB, not Blizzard).
CAMP_FACTIONS = (2586, 2587)
TURN_IN_PAIR_S = 600  # a reading this long after the hand-in, with nothing else handed in between, is its


def turn_in_gains(rows: list[dict], factions=CAMP_FACTIONS) -> dict[int, dict]:
    """The reputation each hand-in gave a faction, from the character's own records: two consecutive
    Recorder rep readings of the faction with exactly one quest handed in between them (the second within
    TURN_IN_PAIR_S of it), the difference of their points; a reading's own rep_gained when it carries one
    and one hand-in came just before it. {faction id: {gains: [[quest id, rep]], n, median, low, high}},
    only factions with at least one measured hand-in. Never an estimate: a hand-in with no reading before
    it, or two hand-ins between two readings, is left out."""
    want = {int(f) for f in factions}
    reads: dict[int, list[tuple[str, int | None, int | None]]] = {}
    turnins: list[tuple[str, int | None]] = []
    samples = (r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") in ("rep", "turnin"))
    for r in sorted(samples, key=_when):
        if r.get("kind") == "rep" and _int_or_none(r.get("faction_id")) in want:
            reads.setdefault(_int_or_none(r["faction_id"]), []).append(
                (_when(r), _int_or_none(r.get("standing")), _int_or_none(r.get("rep_gained"))))
        elif r.get("kind") == "turnin":
            turnins.append((_when(r), _int_or_none(r.get("quest_id"))))

    def secs(a: str, b: str) -> float | None:
        try:
            return (datetime.fromisoformat(b.replace("Z", "+00:00"))
                    - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()
        except ValueError:
            return None

    out: dict[int, dict] = {}
    for fid, rs in reads.items():
        gains = []
        for i, (t, pts, gained) in enumerate(rs):
            prev = rs[i - 1] if i else None
            between = [(tt, q) for tt, q in turnins if (prev is None or tt > prev[0]) and tt <= t]
            if len(between) != 1 or between[0][1] is None:
                continue
            gap = secs(between[0][0], t)
            if gap is None or not 0 <= gap <= TURN_IN_PAIR_S:
                continue
            if gained and gained > 0:
                gains.append([between[0][1], gained])
            elif prev is not None and pts is not None and prev[1] is not None and pts > prev[1]:
                gains.append([between[0][1], pts - prev[1]])
        if gains:
            vals = sorted(g for _q, g in gains)
            out[fid] = {"gains": gains, "n": len(gains), "median": vals[len(vals) // 2], "low": vals[0],
                        "high": vals[-1]}
    return out


def standing_rows(q, cf: str) -> list[dict]:
    """The events standings_of() and turn_in_gains() read, for one character: the Recorder's
    rep records and quest hand-ins, Altoholic's newest reputation snapshot and stats."""
    return [*q(f'feed:="wow-recorder" kind:="rep" {cf} | fields _time, feed, kind, faction_id, reaction, standing, '
               f'rep_gained'),
            *q(f'feed:="wow-recorder" kind:="turnin" {cf} | fields _time, feed, kind, quest_id'),
            *q(f'feed:="wow-altoholic" kind:="reps" {cf} | fields _time, feed, kind, factions '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-altoholic" kind:="stats" {cf} | fields _time, feed, kind, honorable_kills '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-foreverdb" kind:="pvp" {cf} | fields _time, feed, kind, pvp_rank '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-foreverdb" kind:="favor" {cf} | fields _time, feed, kind, merchant_favor '
               f'| sort by (_time desc) | limit 1')]


def newest_sheet(rows: list[dict], battlenet=None) -> tuple[dict, int, str | None, set] | None:
    """(sheet, level, zone, quests done: wowstats.quests) from one character's stored
    events (wowstats.analysis.prep.query), or None without a sheet or a level."""
    def newest(pred):
        return stores.newest([r for r in rows if pred(r)]) or None

    g = pick_sheet(worn_rows(rows))
    # The character's own level: Polestar's sheet, a ding or a session
    # record. Any Recorder event's `level` once put the advice at a guard's
    # 55 for a level-33 character (a kill's is the creature's): BiS from 20
    # levels up, every badge on the Dungeons panel a third of the doll's.
    lv = newest(lambda r: (r.get("feed") == "wow-character" or (
        r.get("feed") == "wow-recorder" and r.get("kind") in PLAYER_LEVEL_KINDS)) and _num(r.get("level")))
    if g is None or lv is None:
        return None
    zone = newest(lambda r: r.get("feed") in ("wow-recorder", "wow-character") and r.get("zone"))
    who = newest(lambda r: r.get("feed") == "wow-recorder" and r.get("kind") == "session") or {}
    done = set(quests.completed(rows, battlenet=battlenet))
    out = sheet(g, who)
    out["reps"], out["pvp_rank"] = standings_of(rows)
    out["favor_held"] = favor_of(rows)
    return out, int(_num(lv.get("level"))), (zone or {}).get("zone"), done


def instance_loot_rows(rows: list[dict], weights: str | None = None, bis: dict | None = None,
                       mode: str | None = None) -> dict[str, list[dict]]:
    """instance_loot() from stored events; {} without a sheet or a level.
    bis: the advice's `bis_by_slot`, for the badges."""
    got = newest_sheet(rows)
    if got is None:
        return {}
    sh, level, _, _ = got
    return instance_loot(reference(), sh, level=level, weights=weights, bis=bis, mode=mode, held=newest_bags(rows))


def gear_args(gi: dict) -> dict:
    """advise()'s keyword arguments from Views.gear_inputs (the sheet apart)."""
    return ({k: gi[k] for k in ("level", "zone", "done", "weights", "held", "market")}
            | {"pvp": bool(gi.get("pvp")), "log": gi.get("log"), "route": gi.get("route"),
               "fights": gi.get("fights"), "writ_turnins": gi.get("writ_turnins")})
