"""The public view: what anonymous visitors may see, by allow-list.

Four things, for every character (owner, 2026-11-18, after v0.2.0 showed
"way too much data"):

1. the character card: the 3D model in its gear, name, level, race and
   class, item level, equipment, professions; its spec, talents (the frame
   and points per tree, from Battle.net) and Legacy points; and its
   class at that level (owner, 2026-11-19: the trainer spells to buy and
   the class trainers of its side, the next talent points, habits: built
   from the card's own class, race, side, level and talents);
2. the climb: played time per level against Polestar's route, totals per
   level only;
3. the dungeons: which one, when, at what level;
4. the level snapshots: the gear (and the 3D look) at each past level.

Plus each worn slot's BiS standing on the paperdoll (owner, 2026-11-23):
the badge only, its rank, percent and label (wow_forever_coach.gear.bis.standing_out),
never the gear advice behind it (the upgrades, what to wear, where to get it).

Plus one state under the equipment: whether it may be out of date
(wow_forever_coach.coverage.public; owner, 2026-11-22), never when it was read.

Everything else stays in the full content (/zogzog/, /full/): the Overview's
advice, the current zone and guide step, deaths and killers, the journal,
guide steps, flights, zones, the timeline's events, tracked and next
upgrades, gear advice, prices, gold, market data and other players.

PUBLIC holds one shape per answer. A shape names every key that may leave
the server: {key: None} is a plain value (a string, a number, a bool),
{key: {...}} an object with its own shape, {key: [shape]} a list of those.
public() builds a NEW object from a shape, so a field added to a full answer,
or a whole new answer, stays private until someone lists it here.
tests/test_publish.py walks the built public bundle against its own copy of
this list.
"""

from __future__ import annotations

# Every item's badge (wow_forever_coach.gear.bis.bis_badge): its share of BiS and the
# change from the worn one. /zogzog/ only: the public view has no advice,
# only the worn slots' standing (STANDING).
from wow_forever_coach.gear.bis import BADGE

SCALAR = (str, int, float, bool, type(None))

ITEM = {k: None for k in ("slot", "slot_name", "item_id", "name", "quality", "item_level", "req_level", "enchant_id",
                          "enchant", "two_hand")}
# An item's tooltip (wow_forever_coach.itemcard): game data only, the same for every
# player. A bundle holds the cards of the items its own answers name.
CARD = {**{k: None for k in ("id", "n", "q", "i", "b", "u", "s", "t", "ar", "sp", "dps", "rl", "il", "set", "de")},
        "w": [None], "g": [None]}
# A worn slot's standing against BiS (wow_forever_coach.gear.bis.standing_out), the
# doll's badge: public since 2026-11-23 (owner), numbers and the label only.
# A negligible slot (wow_forever_coach.gear.bis.mark_negligible) has no label, so no
# badge; its line carries the advice's points and stays out.
STANDING = {k: None for k in ("slot", "rank", "pct", "label", "badge", "tier")}
# What the badges measure against and their colours (wow_forever_coach.gear
# reach_words, BADGE_LEGEND): rule words, nothing of the character's.
BADGES = {"title": None, "legend": [{k: None for k in ("tier", "label", "says")}]}
PROFESSION = {k: None for k in ("skill_id", "name", "rank", "max_rank", "max_rank_from")}
# A past level's item: from a sheet ("exact") or the gear replay ("likely",
# wow_forever_coach.history). Public: how it was got, not where or from whom.
SNAP_ITEM = {**ITEM, "certainty": None, "source": {"kind": None}}
M3D_ITEM = {k: None for k in ("slot", "slot_name", "item_id", "name", "why")}


class PresentFields(dict):
    """Allow-listed fields whose absence is meaningful (a kit may have no animation)."""


# A numeric texture-type -> FileDataID map. An item row can introduce a
# new texture type without opening the recipe to arbitrary labels or text.
TEXTURE_FILES = object()
# A KB source: a URL, or a source object ({url, quote, ...}, wow_forever_coach.kb.facts) cut to its URL,
# so a public page links the source as before and carries no quote.
SOURCE_URL = object()


def _keys(*names: str) -> dict:
    return {k: None for k in names}


# Game records for the automatic previews. Only an ammo projectile has an
# item ID and texture replacements. A kit may carry models, animation, a
# beam, or a combination. Preserve those distinctions across publication.
M3D_EFFECT = {
    **_keys("effect_id", "model", "scale", "alpha", "attach_id", "attachment", "start_animation", "animation",
            "end_animation", "delay_ms", "flags"), "offset": [None], "rotation": [None],
}
M3D_MISSILE = PresentFields({
    **_keys("effect_id", "model", "scale", "alpha", "missile_id", "attachment", "destination_attachment", "flags",
            "motion_id", "decay_ms", "ammo_item_id", "ammo_source"),
    "offset": [None], "destination_offset": [None], "textures": TEXTURE_FILES,
})
M3D_CHAIN = {
    **_keys("id", "procedure_id", "texture", "start_width", "end_width", "tex_coord_scale", "seg_duration",
            "seg_delay", "avg_seg_len", "noise_scale", "blend_mode", "flags"),
    "params": [None], "color": [None],
}
M3D_KIT = PresentFields({
    **_keys("kit_id", "event_id", "phase", "target", "start_event", "end_event", "target_type", "delay_ms",
            "max_delay_ms", "initial_animation", "animation", "animation_id", "animation_kit_id", "animation_speed"),
    "flags": [None], "start_offset_ms": [None], "end_offset_ms": [None], "effects": [M3D_EFFECT],
    "chains": [M3D_CHAIN], "procedures": [{**_keys("id", "type"), "values": [None]}],
})
M3D_ACTION = PresentFields({
    **_keys("name", "label", "equipment", "target", "spell_id", "item_id", "rank", "item_delay_ms", "visual_id",
            "visual_flags", "weapon_visual_id", "cast_ms", "duration_ms", "speed", "launch_delay_ms"),
    "kits": [M3D_KIT], "missiles": [M3D_MISSILE],
})
# The 3D view's recipe (wow_forever_coach.character3d, v1): file ids, geoset ids and
# numbers only, game data with nothing of the player's but how they look.
M3D_GEOSETS = {"set": {}, "groups": {}}
M3D_RECIPE = {
    "companion": {"kind": None, "model": None, "textures": {}},
    "mounts": [{"name": None, "model": None, "textures": {"11": None, "12": None, "13": None}, "scale": None}],
    "v": None, "model": None, "geosets": M3D_GEOSETS, "animation": None, "textures": {},
    "attack": None, "class_id": None, "level": None, "ranged": {"kind": None, "at_rest": None},
    "actions": [M3D_ACTION],
    "materials": [{"type": None, "width": None, "height": None,
                   "layers": [{k: None for k in ("file", "target", "x", "y", "w", "h", "blend")}]}],
    "skinned": [{"model": None, "textures": {}, "geosets": M3D_GEOSETS}],
    "attachments": [{"slot": None, "attach": None, "model": None, "textures": {}, "scale": None,
                     "visuals": [{"model": None, "attach": None}]}],
    "collections": [{"slot": None, "model": None, "textures": {}, "geosets": M3D_GEOSETS}],
}
# The card's talents (wow_forever_coach.talents): the frame the game draws, filled in
# from Battle.net's API or from the newest whole build an addon read
# (Views.talents_now), with who read it, when, and its standing.
TREE_POINTS = {"tree": None, "points": None}
TALENTS = {
    **{k: None for k in ("available", "source", "source_key", "status", "at", "level", "spec", "why", "unmatched")},
    "learned_since": [None],
    "points": [TREE_POINTS],
    "sections": [{"name": None, "points": None,
                  "nodes": [{k: None for k in ("col", "row", "name", "icon", "rank", "max", "desc")}],
                  # The prerequisite arrows, cell to cell (talents.py, TraitEdge).
                  "edges": [{k: None for k in ("fc", "fr", "tc", "tr")}]}],
}
# What the gear is scored for, without its sanity_check (the full view's
# planning note).
SPEC_CARD = {"name": None, "source": None, "split": None, "points": [TREE_POINTS],
             "scored_for": {"key": None, "label": None, "source": None}}
LEGACY = {**{k: None for k in ("available", "earned_points", "total", "spent", "why")}, "earned": [None]}
# "Your class at level N" (wow_forever_coach.classguide): what to train now and next,
# the class trainers in the capitals of the character's side (race capital
# first, never by distance), the next talent points, a habit or two. Built
# from the class, race, side, level and talents only: public.
CG_SPELL = {k: None for k in ("id", "name", "rank", "level", "cost_copper", "url", "needs_talent")}
CG_TRAIN = {"level": None, "spells": [CG_SPELL]}
CLASS_GUIDE = {
    **{k: None for k in ("class", "level", "spec")},
    "train": {"now": CG_TRAIN, "next": CG_TRAIN},
    "trainers": [{**{k: None for k in ("npc", "name", "url", "x", "y")},
                  "zone": {k: None for k in ("name", "id", "url")}}],
    "talents": [{k: None for k in ("level", "talent", "tree", "rank", "max", "url", "now")}],
    "habits": [None],
    "respec": {k: None for k in ("level", "action")},
}

# "State of the meta" (wow_forever_coach.classmeta.paragraph): the knowledge base's
# words for the class and spec, and when they were last checked. Built from
# the class, spec and level only: no data of the player's. /zogzog/ only
# (owner, 2026-11-20); the full description and the adherence are the live
# full view's (/api/meta). `soon`: one line when an event that concerns the
# class at its level starts within two weeks (wow_forever_coach.news.soon_line; owner,
# 2026-11-20), from the class, spec and level too.
META_PARAGRAPH = {**_keys("class", "spec", "text", "checked", "stale", "soon"),
                  "evidence": [PresentFields({**_keys("source_url", "scope", "confidence", "last_verified"),
                                              "sources": [SOURCE_URL]})]}

# Only the versions the data has (wow_forever_coach.dataversions leaves out what it can't read): a key the data
# lacks stays out rather than reading null, so the published config is the server's own
# (2026-12-05: a client build without a hotfix pin dropped `spell_hotfix_push`, and the page said null).
DATA_VERSIONS = PresentFields({
    "gear_weights": {"schema": None, "specs": None, "client_build": None, "revision": None},
    "foreverdb": {}, "forever_db": {}, "polestar": None, "client_build": {},
    "wowsims": {}, "checked_addons": {}, "checked": None, "watched_client_build": None,
    "spell_hotfix_push": None, "kb_digest_week": {}, "kb_statement_reviews": {}, "observations": {},
    "profession_file_versions": {}, "client_build_mixed": None})

LEVEL_SPLIT = {k: None for k in ("level", "seconds", "partial", "route_s")}

PUBLIC: dict[str, dict] = {
    # What the page may turn on: nothing beyond the four parts above.
    # What the static data was built from (wow_forever_coach.dataversions): source
    # versions, nothing about a person.
    "config": {"version": None, "view": None, "static": None, "data_versions": DATA_VERSIONS},
    # The character switcher.
    "chars": {"chars": [{"char": None, "level": None, "demo": None}]},
    # The card, the climb and the dungeons. No zone, no "last seen", no
    # guild, no gold, no kills or quests, no pace or ETA: only what the card
    # and the climb draw.
    "char": {
        "char": None, "generated_at": None, "stale": None, "route_source": None,
        "header": {k: None for k in (
            "char", "name", "race", "class", "faction", "level", "at_level_cap", "xp", "xp_max", "polestar", "title",
            # The climb: played time (Polestar's splits, Altoholic's /played)
            # and how far into the level in play.
            "played_s", "played_total_s", "first_level", "first_partial", "time_in_level_s")},
        "levels": [LEVEL_SPLIT],
        # Cleared, when, at what level: no group, no bosses, no time or XP.
        "dungeons": [{"name": None, "level": None, "t": None}],
        "gear": {"item_level": None, "armory_item_level": None, "armory_item_level_source": None,
                 # Battle.net's items when no addon sent any, and the line that says so.
                 "items_from": None, "items_note": None,
                 "render": {"ext": None, "pending": None}, "items": [ITEM],
                 "professions": [PROFESSION],
                 # The doll's badges: each worn slot's standing (worn_standing).
                 "standing": [STANDING], "badges": BADGES},
        "spec": SPEC_CARD, "talents": TALENTS, "legacy": LEGACY, "class_guide": CLASS_GUIDE,
        # Whether the equipment may be out of date (wow_forever_coach.coverage.public):
        # a state, never when it was read (owner, 2026-11-22).
        "coverage": {"battlenet": None},
    },
    # The level slider's stops: no events.
    "timeline": {"char": None, "generated_at": None, "levels": [None]},
    # The gear at a past level: no time, zones, quests, deaths or upgrades.
    # Its picture (wow_forever_coach.pictures): drawn (the file's extension) or pending.
    "snapshot": {"char": None, "level": None, "available": None, "why": None, "generated_at": None,
                 "gear_reconstructed": None, "gear": {"item_level": None, "items": [SNAP_ITEM]},
                 "picture": {"ext": None, "pending": None}},
    # The cards of the items the answers above name (their tooltips).
    "items": {"items": [CARD]},
    # The talent changes (views.talent_history; owner, 2026-11-30: the public
    # page tells them as the friends' page does): exactly what the section
    # draws. Each change with its source, its day (never a time of day: that
    # tells a visitor when the player played; owner, 2026-11-30), the points
    # per tree before and after and the talents gained and dropped; each
    # source's standing;
    # where two sources differ now; what WoWSims Exporter can't save. No
    # builds per fight, no fight, no other player. Not the addon hint (a
    # step for the player, not for a visitor), and a source is its name and
    # its state: never when it was last read (owner, 2026-11-22, as the
    # card's coverage), nor the lines on what it can and can't show (how
    # each addon reads, and what its reads missed: the player's business).
    "talents": {**{k: None for k in ("char", "available", "why", "generated_at")},
                "sources": [{k: None for k in ("source", "name", "status", "why")}],
                "changes": [{**{k: None for k in ("date", "source", "source_name", "basis", "row")},
                             "before": [TREE_POINTS], "after": [TREE_POINTS],
                             "gained": [{k: None for k in ("name", "spell", "from", "to")}],
                             "dropped": [{k: None for k in ("name", "spell", "from", "to")}]}],
                "disagree": [{"what": None, "values": [{"source": None, "value": None}]}],
                "not_recorded": [None]},
    # The 3D viewer's answer (wow_forever_coach.model3d): the recipes to draw (the
    # updated model, and the original one for the page's Classic toggle),
    # the look's source and the gear it wears.
    "model3d": {
        "race": None, "sex": None, "sex_known": None, "class": None, "level": None, "why": None, "models": None,
        "recipe": M3D_RECIPE, "recipe_sd": M3D_RECIPE,
        # The options with no original version (the page's note under Classic).
        "no_classic": [None],
        "appearance": {"source": None, "refreshed": None, "scope": None},
        "items": [M3D_ITEM], "missing": [M3D_ITEM],
    },
}


# ------------------------------------------------------------ /zogzog/

# The full content friends open with the link (owner, 2026-11-18): the public
# view, plus the loot history and the Overview's moves (owner, 2026-11-18:
# they name the item, the dungeon, the profession, the zone), plus the rest
# of the full view, minus
# - other players: the People view, group members, the players around a
#   session, a run's party size (those stay in /full/ only);
# - where the character is now: its zone, when it was last seen, the guide
#   step it's on, the "Right now" lines;
# - the deaths' killers: deaths are counts per level and zone at most;
# - the advice's lines about creatures (the Overview's moves keep items,
#   dungeons, professions, zones, guide steps: ZOGZOG_MOVE_KINDS).
# Same shapes as PUBLIC: a key not listed here never reaches the bundle.


CLAIM = _keys("text", "link", "cite", "kind", "item_id", "skill_id")
# What the two questions looked at; their lines are the Overview's moves.
CHECKS = {"checks": [None], "not_possible_yet": [None]}
# The Overview's moves (wow_forever_coach.insights.overview_moves), named: the item
# and its slot, the dungeon, the profession's next rank, its trainers and
# price, riding, the zone where deaths pile up with what they had in common
# (counts: levels, how many above, how many against several). Only these
# kinds: a death to a creature, or to one well above the character's level,
# names or comes from a killer. Trainers come in the data's order, by zone,
# never by distance from the character.
ZOGZOG_MOVE_KINDS = frozenset({"upgrade", "dungeon", "profession", "riding", "deaths_zone", "slow_steps", "talents",
                               "enchant"})
PLACE = {**_keys("name", "id", "url"), "levels": [None]}
MOVE_ITEM = {**_keys("item_id", "name", "quality", "slot", "slot_name", "gain", "gain_share_pct", "url", *BADGE),
             "with": _keys("item_id", "name", "slot_name", "kind", "url", "price_copper", "seen_day", "seen_days_ago")}
TRAINER = {**_keys("npc", "name", "url", "x", "y"), "zone": PLACE}
# One more run of a dungeon (wow_forever_coach.plan.dungeongain): time, XP, pace
# against the character's own questing, the quests to pick up and who gives
# them (game data: the NPC's spawn, never the character's place).
WHO = _keys("kind", "id", "name", "url", "zone", "x", "y", "spawns", "inside")
GAIN = {**_keys("own_runs", "level", "run_s", "time", "xp_kills", "xp_quests", "xp", "level_pct", "xp_per_hour",
                "kills_unknown", "pace_xp_per_hour", "pace_from", "vs_pace", "pace_s", "quests_shown", "summary",
                "lead", "forecast_note", "upgrades", "drop_upgrades", "drop_chance_pct", "known_drop_chance_pct",
                "unknown_drop_rates", "expected_gain_per_clear", "known_gain_per_clear", "unknown_handin_xp"),
        "quests": [{**_keys("quest_id", "name", "url", "xp_now", "state", "level"), "starts": [WHO]}],
        "handins": [_keys("quest_id", "name", "url", "xp", "prerequisite")],
        # A wing's quests its trip doesn't finish (game data: the wings it still needs).
        "quests_needing_other_wings": [{**_keys("quest_id", "name", "url", "xp_now", "state"),
                                        "other_wings": [None], "objectives_here": [None]}],
        # The trip's parts, each with its label (measured / route / estimate).
        # `from` says where it starts ("you", "entrance"), never the place.
        "trip": {**{k: _keys("value", "label") for k in ("pickup_s", "inside_s", "handin_s", "travel_s", "lfg_s",
                                                         "total_s", "xp_quests", "xp_kills", "xp_total",
                                                         "xp_per_hour", "vs_pace")},
                 "from": None, "stops": _keys("pickup", "handin")}}
# A dungeon's quest rewards he could use (wow_forever_coach.plan.dungeonview
# quest_rewards): the item, its gain, the quest and who gives it.
QUEST_REWARD = {**_keys("item_id", "name", "quality", "slot_name", "gain", "gain_pct", "fills_empty", "level", "now",
                        "url", "of", *BADGE),
                "quest": {**_keys("quest_id", "name", "url", "state", "complete", "min_level"), "starts": [WHO],
                          "needs": [_keys("quest_id", "name", "url")], "other_wings": [None]}}
# Our dungeon against Polestar's dungeons for the level (wow_forever_coach.plan.vsguide):
# dungeon names, levels and the character's own counts and paces.
VS_GUIDE = {**_keys("agrees", "we_say", "reason", "under_floor", "text"), "guide_says": [None],
            "numbers": _keys("level", "can_enter", "floor", "from_level", "ideal_known", "max", "quests_ready",
                             "quests_in_log",
                             "quest_xp_in_log", "own_runs", "run_xp_per_hour", "pace_xp_per_hour",
                             "vs_pace")}
# A dungeon's three levels apart (wow_forever_coach.plan.vsguide.levels): game data
# and players' recorded entry levels, and the level of a run of the
# character's under the Group Finder's minimum (the door is open there).
IDEAL = _keys("from_level", "source", "p25", "p90", "people")
LEVELS = {**_keys("can_enter", "can_enter_from", "door", "door_from", "ran_below_at", "text"),
          "recommended": {"levels": [None], "from": None}, "ideal": IDEAL}
MOVE = {**_keys("text", "link", "cite", "kind", "title", "detail", "action", "blocker", "item_id", "skill_id",
                "weight"),
        # The one number a move leads with (insights.move_figure), from the move's own fields above.
        "figure": _keys("value", "label"),
        "item": MOVE_ITEM, "items": [MOVE_ITEM], "zone": PLACE, "quest_rewards": [QUEST_REWARD],
        "source": {**_keys("kind", "boss", "profession", "blocker", "price_copper", "seen_day", "seen_days_ago"),
                   "quest": _keys("id", "name", "url"), "zone": PLACE},
        "skill": {**_keys("skill_id", "name", "rank", "max_rank", "next", "need_level", "level_ok", "need_skill",
                          "skill_ok", "cost_copper", "cost_scope", "money_copper", "search_url"),
                  "trainers": [TRAINER]},
        "deaths": {**_keys("n", "above", "crowd", "come_back_at"), "levels": [None]}, "gain": GAIN,
        "vs_guide": VS_GUIDE}
HEADER_Z = _keys("char", "name", "full_name", "race", "class", "faction", "guild", "guild_known", "spec", "title",
                 "sex", "level", "at_level_cap",
                 "xp",
                 "xp_max", "rested_xp", "rested_state", "rested_seen_level", "rested_estimate_xp",
                 "time_in_level_s", "played_s", "played_total_s", "played_total_from",
                 "played_total_at", "first_partial", "first_level", "avg_level_s", "avg_levels", "xp_per_hour",
                 "eta_s", "polestar", "sources", "money_copper", "money_at") | {
    # A level over the pace's levels (wow_forever_coach.analysis.pages.pace_level).
    "pace_level": _keys("levels", "leveling_s", "played_s", "profession", "town", "afk", "unrecorded"),
    # The climb's kills and quests in their populations (wow_forever_coach.analysis.pages.climb).
    "counts": {"completed_levels": _keys("from_level", "to_level", "kills", "quests"),
               "current_level": _keys("level", "kills", "quests"),
               "including_current_level": _keys("kills", "quests")}}
# An "ah" source (wow_forever_coach.ahsource): the price his own scan saw today or
# yesterday, and what it costs against his gold.
SOURCE = _keys("kind", "quest_id", "name", "zone", "level", "req_level", "dungeon", "choices", "boss", "npc_id",
               "chance_pct", "instance", "profession", "skill", "spell_id", "your_rank",
               "can_make", "skill_ok", "known", "pattern_item_id", "price_copper", "seen_day",
               "seen_days_ago", "listed", "gain_per_gold", "gold_share_pct", "affordable", "mount_share_pct",
               "cheap",
               # ForeverDB's sources (wow_forever_coach.gear foreverdb_sources): game data and
               # how sure it is, nothing about the character.
               "via", "label", "basis", "kills", "world", "rare", "standing", "faction_id", "rank",
               "container_item_id", "object", "map", "x", "y",
               # How hard it is (wow_forever_coach.gear source_effort) and a drop's expected runs.
               "effort", "effort_basis", "expected_runs",
               # What a quest takes (wow_forever_coach.questwork says): the route's
               # hand-in, the chain, the foe; and a creature's levels and rank.
               "work_says", "unplaced") | {"foe": {**_keys("rank", "elite"), "levels": [None]},
                               "levels": [None], "part": [None], "levels_drop": [None],
                               "ideal": _keys("from", "p25", "p90", "people", "codex"),
    # What a craft takes, priced (wow_forever_coach.crafting.brief): its line, the next
    # step, the gold to craft it and the auction house price the other way.
    "plan": {**_keys("line", "action", "effort", "craft_effort", "recipe", "craft_copper", "buy_copper", "buy_days_ago",
                     "bind_on_pickup", "can_make", "blocker", "cost_complete"),
             "skill": _keys("profession", "need", "have", "cap"), "unpriced": [None],
             "materials": _keys("covered", "items", "counts_known"),
             "buy": _keys("copper", "seen_day", "days_ago"), "estimate": _keys("copper", "seen_day", "days_ago"),
             "steps": [_keys("name", "crafts", "from", "to")], "riding": _keys("level", "left_copper"),
             "learn": _keys("kind", "trainer_skill", "pattern_skill", "pattern_bop", "via")}}

AH = {**_keys("available", "scan_day", "scan_days_ago", "on_sale", "upgrades_on_sale", "money_copper",
              "cheap_under_copper", "notice"), "mount": _keys("name", "level", "need_copper", "left_copper")}
# `stats`: the item's stats as the scoring reads them (game data), for the
# side-by-side comparison.
ADVICE_ITEM = {**_keys("item_id", "name", "quality", "item_level", "req_level", "score", "known", "random_suffix"),
               "stats": {}}
# Who an item is built for and how it fits the spec (wow_forever_coach.gearfit):
# game data and the character's spec, nothing about his place or people.
FIT = {**_keys("for_you", "label", "built_for", "wasted_pct", "tip", "factor"), "notes": [None],
       "wasted_stats": [None], "armor": _keys("item", "best"),
       "alternative": {**_keys("item_id", "name", "quality", "gain", "level", "now", "slot_name", "label", *BADGE),
                       "sources": [SOURCE]}}
# No "here" (in the zone the character is in now).
UPGRADE = {**ADVICE_ITEM, **_keys("level", "slot", "slot_name", "gain", "gain_pct", "gain_share_pct",
                                  "fills_empty", "now", "vs_unknown", "setup_score", "value", "effort", "effort_basis",
                                  *BADGE),
           "sources": [SOURCE],
           "bis": _keys("from_pct", "to_pct"),
           "gates": [_keys("kind", "profession", "need", "have")], "fit": FIT}
UPGRADE["acquisition"] = _keys("kind", "immediate", "cost_copper", "requires_item", "requires_item_id")
UPGRADE_PAIR = {**UPGRADE, "with": {**UPGRADE, "kind": None}}
# A slot's BiS and the pick against it (wow_forever_coach.gear pair_why, ah_cost):
# the item, how hard it is, and on the auction house its price against his
# gold and the riding goal (gold stays in the full content).
COST = {**_keys("price_copper", "money_copper", "short_copper", "says", "action"),
        "goal": _keys("what", "level", "need_copper", "left_copper")}
BIS = {**UPGRADE_PAIR, **_keys("worn", "setup"), "cost": COST}
PICK = {**_keys("item_id", "name", "same", "within_reach", "behind_bis_pct", "says"), "reasons": [None]}
SPEC = {**_keys("key", "label", "source", "why", "role"), "choices": [_keys("key", "label")]}
GEAR_SHEET = {**_keys("at", "item_level", "guild", "spec", "class", "race", "faction", "sex", "armory_item_level",
                      "armory_item_level_source", "items_from", "items_note"),
              "render": _keys("ext", "pending"),
              "items": [ITEM], "professions": [PresentFields({**PROFESSION, "known_recipes": [None],
                  "recipes_unscanned": None,
                  "last_skill": _keys("at", "rank"), "next_rank": _keys("name", "need_skill", "need_level"),
                  "next_craft": _keys("name", "from", "to", "crafts", "known")})],
              "wanted": [_keys("item_id", "name", "item_level", "req_level", "slot_name", "level")]}
# per_level: the ratio and how many levels it read, not which ones (which
# levels the Recorder saw whole is coverage's to say: COVERAGE_Z below).
DEATH_COUNTS = {"total": None, "by_zone": [_keys("zone", "n")], "by_level": {},
                "per_level": _keys("value", "deaths", "n")}
# The full view's coverage lines (wow_forever_coach.coverage, owner 2026-11-22): what
# the Recorder missed, by level and length, and when Battle.net last read the
# equipment. Only what the page's lines read: no gap's times. A past gap has
# no fix line (ledger A12c), so the fix goes only where coverage gives one.
COVERAGE_Z = {"recorder": PresentFields({**_keys("state", "fix"), "gaps": [_keys("level", "off_s")]}),
              "battlenet": _keys("state", "as_of")}
LOOT_ITEM = _keys("item_id", "name", "quality", "count", "t", "zone")

# The Dungeons panel (wow_forever_coach.plan.dungeonview): game data, his own runs
# (no party), what he has of each dungeon's items, the gold its loot made.
QREF = {**_keys("quest_id", "name", "state", "url", "any"), "starts": [WHO], "drops": [WHO], "found": [WHO],
        "objective_at": _keys("zone", "x", "y", "objective", "source")}
DUNGEON = {
    **_keys("area_id", "name", "min", "max", "state", "opens_at", "url", "zone_url", "value", "verdict", "why",
            "drops_shown", "missing_now", "obtained", "expected_gain_per_clear", "expected_gain_share_pct",
            "chance_one_per_clear_pct", "known_gain_per_clear"),
    "goals": [None], "fits_now": None,
    "drops": [{**_keys("item_id", "name", "quality", "item_level", "slot_name", "score", "gain", "gain_pct",
                       "fills_empty", "level", "now", "state", "where", "url", "value", *BADGE),
               "drops": [_keys("boss", "npc_id", "chance_pct", "kills", "source", "wing", "url")], "quests": [None],
               "fit": FIT}],
    "kb_drops": [{**_keys("name", "boss", "armour", "item_id", "url", "fit", "confidence", "item_level", "quality",
                          "slot_name"), "roles": [None], "stats": [None]}],
    "kb_fit": None,
    "quests": [{**_keys("quest_id", "name", "level", "min_level", "xp", "money_copper", "route", "state", "complete",
                        "xp_now", "url", "reward_choices", "pickup_unknown", "prerequisite_unavailable"),
                "wings": {"in": [None], "how": None, "other_wings": [None], "objectives_here": [None]},
                "starts": [WHO], "ends": [WHO], "needs": [QREF], "blocked": None,
                "rewards": [_keys("item_id", "name", "quality", "gain", "state", "where", "url", *BADGE)]}],
    "quest_rewards": [QUEST_REWARD], "deferred_quest_rewards": [QUEST_REWARD],
    "trip": {**_keys("measured", "n", "inside_s", "travel_s", "quests_s", "total_s", "xp_kills", "xp_quests",
                     "xp_per_run", "xp_per_hour", "again_s", "again_xp", "again_xp_per_hour", "vendor_copper",
                     "ah_copper", "quest_money_copper", "quest_xp_left"),
             "boe": [_keys("item_id", "name", "quality", "ah_copper")]},
    "gain": GAIN,
    "history": [_keys("t", "level", "inside_s", "total_s", "xp_kills", "xp_quests", "quests_handed_in",
                      "vendor_copper", "items")],
    "entrance": {**_keys("zone", "x", "y", "source", "prep"), "flight": _keys("name", "x", "y")},
    "guides": [_keys("name", "url")],
    "keys": [{**_keys("name", "kind", "need", "note", "item_id", "url", "have"), "quests": [QREF]}],
    "next": _keys("do", "quest_id", "name", "level", "to_go", "meanwhile", "where"),
    "vs_guide": VS_GUIDE,
    "levels": LEVELS,
}

ZOGZOG: dict[str, dict] = {
    "config": {**_keys("version", "view", "static", "players", "gold", "market", "prices", "debug", "mcp", "journal",
                       "people", "loot"), "data_versions": DATA_VERSIONS},
    "chars": {"chars": [_keys("char", "events", "level", "demo")]},
    "char": {
        **_keys("char", "generated_at", "stale", "route_source"),
        "header": HEADER_Z,
        "gold_activity": [_keys("at", "kind", "name", "ref_id", "copper", "basis")],
        "levels": [{**LEVEL_SPLIT, **_keys("xp", "quests", "kills", "at", "xp_per_hour")}],
        "climb": [_keys("level", "t")],
        "zones": [_keys("zone", "secs", "visits")],
        "steps": {**_keys("skipped_total", "total", "median_s", "picks_total"), "guides": [None],
                  "slowest": [_keys("guide", "step", "secs", "n", "zone", "title", "guide_title")],
                  "skipped": [{**_keys("guide", "t", "zone", "how", "guide_title"), "steps": [None]}],
                  "picks": [_keys("guide", "title", "step", "t")]},
        "dungeons": [_keys("name", "level", "seconds", "xp", "t", "xp_per_hour")],
        "deaths": DEATH_COUNTS,
        "flights": {**_keys("count", "total_s"),
                    "longest": _keys("from_zone", "to_zone", "secs", "t"),
                    "recent": [_keys("from_zone", "to_zone", "secs", "t")]},
        "gear": GEAR_SHEET,
        "spec": SPEC_CARD, "talents": TALENTS, "legacy": LEGACY, "class_guide": CLASS_GUIDE,
        "meta": META_PARAGRAPH, "coverage": COVERAGE_Z,
    },
    "journal": {**_keys("char", "gap_s", "generated_at"), "sessions": [{
        **_keys("start", "end", "played_s", "level_start", "level_end", "levels_gained", "xp", "gold_delta_copper",
                "estimated"),
        "recorder_off": {"off_s": None, "levels": [None]},
        "dings": [_keys("level", "t")], "zones": [_keys("zone", "secs")],
        "quests": [_keys("quest_id", "name", "level", "zone", "t") | {"part": [None]}],
        "deaths": {"total": None, "by_zone": [_keys("zone", "n")]},
        "dungeons": [_keys("name", "level", "seconds", "xp", "t")]}]},
    "gear": {
        **_keys("char", "name", "polestar", "available", "why", "at", "class", "level", "min_upgrade_pct",
                "soon_levels", "upgrades_total", "generated_at", "stale", "gear_score", "estimated", "unlock"),
        # The weights' mode and whose they are: the page credits ForeverDB.net.
        "mode": {**_keys("key", "label"), "choices": [_keys("key", "label")]},
        "pvp_rewards": _keys("on", "forced"),
        "scoring": {**_keys("mode", "label", "note", "source", "style"),
                    "model": {**_keys("estimate"), "levels": [None], "stats": [None]}},
        "source": _keys("name", "url", "text"),
        # Whose weights the scores use (wow_forever_coach.gear.weights.score_source).
        "score_source": {**_keys("name", "url", "text"),
                         "model": {**_keys("estimate"), "levels": [None], "stats": [None]}},
        "spec": SPEC, "weights": {}, "talents": [{}],
        # The weights as text for Forever Leveling BiS (wow_forever_coach.gearexport):
        # the same numbers as `weights`, nothing of the character's.
        "export": {**_keys("class", "spec", "mode", "setup", "setup_label", "name", "how", "flb", "pawn"),
                   "credit": _keys("name", "url", "text"), "notes": [None], "pawn_notes": [None]},
        # negligible: the slot's line when nothing for it matters much
        # (wow_forever_coach.gear.bis.mark_negligible), shown in place of BiS and percents.
        "badges": {**_keys("title", "caption"), "legend": [_keys("tier", "label", "says")]},
        "slots": [{**_keys("slot", "slot_name", "negligible"),
                   "standing": _keys("rank", "pct", "label", "badge", "tier", "negligible"),
                   "left_out": _keys("item_id", "name", "score", "rule", "why", "says", "detail"),
                   "current": ADVICE_ITEM, "best": {**UPGRADE_PAIR, "cost": COST},
                   "next": UPGRADE_PAIR, "bis": BIS, "pick": PICK}],
        "upgrades": [UPGRADE_PAIR],
        "ah": AH,
    },
    "overview": {
        **_keys("char", "generated_at", "route_source", "levels_seen"),
        "header": HEADER_Z,
        "on_track": {**_keys("route_ratio", "played_s", "route_s", "last_level", "last_s", "own_median_s",
                             "own_ratio", "eta_s", "verdict", "verdict_tone", "verdict_why",
                             "level_played_s"),
                     "route_levels": [None], "claims": [CLAIM],
                     # The ratio, its verdict and tone per level (the Pace card's chart): they
                     # follow from seconds and route_s, already here.
                     "per_level": [_keys("level", "seconds", "route_s", "ratio", "verdict", "tone")]},
        # No "current": the step the character is on now.
        "guide": {**_keys("total", "skipped", "jumped", "in_order", "over_plan_s"), "claims": [CLAIM],
                  "over_plan": [_keys("guide", "step", "secs", "route_s", "title", "guide_title", "zone")]},
        "moves": [MOVE],
        "next_moves": CHECKS,
        "sanity_check": CHECKS,
    },
    "timeline": {**_keys("char", "generated_at", "gear_history_since"), "kinds": [None], "levels": [None],
                 "events": [_keys("t", "type", "text", "link", "seconds")]},
    "snapshot": {
        **_keys("char", "level", "available", "why", "generated_at", "from", "to", "seconds", "so_far",
                "partial_time", "gear_partial", "gear_at", "route_s", "deaths", "gear_reconstructed",
                "gear_records_from"),
        "counts": {}, "levels": [None], "zones": [_keys("zone", "secs")],
        # The quest and the zone, never the creature (as the loot list).
        "gear": {"item_level": None, "professions": [PROFESSION],
                 "items": [{**ITEM, "certainty": None, "source": _keys("kind", "quest", "zone", "t")}]},
        "looted_gear": [_keys("item_id", "name", "inv", "item_level")],
        "bis": {"gear_score": None, "spec": _keys("key", "label", "source", "why"),
                "upgrades": [UPGRADE_PAIR]},
        "picture": PUBLIC["snapshot"]["picture"],
    },
    "dungeons": {**_keys("char", "level", "class", "faction", "spec", "pace_xp_per_hour", "pace_from",
                         "inventory_known", "available", "why", "generated_at", "stale"),
                 "dungeons": [DUNGEON]},
    "loot": {**_keys("char", "generated_at", "total", "notable", "quality_known"),
             "groups": [{**_keys("kind", "name", "level", "t", "notable"), "items": [LOOT_ITEM]}]},
    "model3d": PUBLIC["model3d"],
    "items": PUBLIC["items"],
    # The play analysis: the nudges as cards the server builds from
    # structured fields (verify.shared_card: quests, items, dungeons, the
    # level), and the time per level. No text a model wrote: a wording
    # screen can't keep where the character is now out of free text.
    # The talent history as the full view tells it (views.talent_history):
    # the stored sources and Battle.net's readings of the last 3 weeks, read
    # from vm-wow when the bundle is built, each change with its source.
    # `generated_at`: the page drops the Battle.net part of a bundle older
    # than the store's 23 days (web/app.js BNET_KEPT_DAYS).
    "talents": {**_keys("char", "days", "available", "why", "since", "generated_at"),
                "sources": [{**_keys("source", "name", "status", "why", "first_read", "last_read", "cadence", "shows",
                                     "cannot_show"), "behind": _keys("source", "build", "read")}],
                "addon": _keys("name", "url", "then"),
                "changes": [{**_keys("date", "t", "source", "source_name", "basis", "window_start", "window_s",
                                     "outage"),
                             "before": [_keys("tree", "points")],
                             "after": [_keys("tree", "points")],
                             "gained": [_keys("name", "spell", "from", "to")],
                             "dropped": [_keys("name", "spell", "from", "to")]}],
                "disagree": [{**_keys("kind", "what", "behind"), "values": [_keys("source", "value")]}],
                "not_recorded": [None]},
    "analysis": {**_keys("available", "char"),
                 "nudges": [{**_keys("text", "verdict", "at_level"), "subjects": [_keys("kind", "name")]}],
                 "time_budget": [_keys("level", "online_s", "instance_s", "taxi_s", "dead_s", "afk_s", "planned_s")]},
    "market": {**_keys("configured", "reason", "generated_at"),
               "token": {**_keys("label", "gold", "change_7d", "at"), "series": [[None]]},
               "realms": [_keys("name", "up", "dipped_24h")]},
    "prices": {**_keys("generated_at", "last_scan", "scan_days", "total"),
               "items": [{**_keys("available", "change", "day", "item_id", "item_key", "max", "min", "name", "price",
                                  "realm", "scans"),
                          "series": [_keys("available", "day", "hi", "lo")]}]},
}


def shape(value, spec):
    """value cut down to spec (see the module's docstring)."""
    if spec is None:
        return value if isinstance(value, SCALAR) else None
    if isinstance(spec, list):
        return [shape(v, spec[0]) for v in value] if isinstance(value, list) else []
    if spec is SOURCE_URL:
        url = value.get("url") if isinstance(value, dict) else value
        return url if isinstance(url, str) else None
    if not isinstance(value, dict):
        return None
    if spec is TEXTURE_FILES:
        return {str(k): v for k, v in value.items() if str(k).isascii() and str(k).isdigit()
                and type(v) is int and v > 0}
    if isinstance(spec, PresentFields):
        return {k: shape(value[k], sub) for k, sub in spec.items() if k in value}
    if not spec:  # {}: a map of plain values (counts by kind, weights by stat)
        return {str(k): v for k, v in value.items() if isinstance(v, (int, float, str, bool))}
    return {k: shape(value.get(k), sub) for k, sub in spec.items()}


def public(what: str, value: dict) -> dict:
    """The public answer `what`; KeyError for an answer that has none."""
    return shape(value, PUBLIC[what])


def zogzog(what: str, value: dict) -> dict:
    """The /zogzog/ answer `what`; KeyError for an answer it doesn't have
    (people). Deaths lose their killer here, before the shape: a timeline
    event's text and a snapshot's death list name it, and the Overview
    keeps only the moves of ZOGZOG_MOVE_KINDS."""
    if what == "timeline":
        value = {**value, "events": [{**e, "text": "Died"} if e.get("type") == "death" else e
                                     for e in value.get("events") or [] if isinstance(e, dict)]}
    elif what == "snapshot" and isinstance(value.get("deaths"), list):
        value = {**value, "deaths": len(value["deaths"])}
    elif what == "overview":
        moves = [m for m in value.get("moves") or [] if isinstance(m, dict)]
        if any(m.get("owner_only") for m in moves):
            from .insights import overview_moves

            # Rank the shared list without current-zone suggestions. A normal
            # near-cap reminder from the sanity check still belongs here.
            if "next_moves" in value and "sanity_check" in value:
                shared = [m for m in value["next_moves"].get("moves", []) if not m.get("owner_only")]
                moves = overview_moves({"moves": shared}, value["sanity_check"])
            else:
                moves = [m for m in moves if not m.get("owner_only")]
        value = {**value, "moves": [m for m in moves if m.get("kind") in ZOGZOG_MOVE_KINDS]}
    return shape(value, ZOGZOG[what])


TIERS = {"public": public, "zogzog": zogzog}


def worn_standing(advice: dict | None) -> list[dict]:
    """The worn slots' standing against BiS from a gear advice answer
    (wow_forever_coach.gear.advice.advise: slots[].standing), for the public doll's badges
    (owner, 2026-11-23). Nothing else of the advice: the shape (STANDING)
    keeps the slot, rank, percent and label."""
    out = []
    for sl in (advice or {}).get("slots") or []:
        st = sl.get("standing") if isinstance(sl, dict) else None
        if isinstance(st, dict) and sl.get("current"):
            out.append(shape({**st, "slot": sl.get("slot")}, STANDING))
    return out


def worn_badges(advice: dict | None) -> dict | None:
    """What the public doll's badges measure against (the advice's
    `badges`: its title and legend, no switch to point at)."""
    b = (advice or {}).get("badges")
    return shape(b, BADGES) if isinstance(b, dict) else None


def char(d: dict, route: dict[int, int] | None = None, route_source: str | None = None) -> dict:
    """The character page's answer, with the route's time for each level
    (Polestar's route clock, wow_forever_coach.route) next to the played one."""
    if route is None and route_source is None:
        return public("char", d)
    route = route or {}
    levels = [{**lv, "route_s": route.get(lv.get("level"))} for lv in d.get("levels") or [] if isinstance(lv, dict)]
    return public("char", {**d, "levels": levels, "route_source": route_source})
