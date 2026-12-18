"""Gear.lua's tables and the advice's fixed rules: slots, modes, efforts,
badges, standings and the limits the advice ranks with.
"""

from __future__ import annotations

from wowstats import project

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
CREDIT = {"name": "wow-stats gear weights", "url": f"{project.SOURCE_URL}/blob/main/docs/level-weights.md",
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



EPS = 1e-6
