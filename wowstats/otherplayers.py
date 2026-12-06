"""What /ingest keeps of other players' data (security review H1).

Other players' data leaves a player's PC only where a feature uses it. The
shipper builds its events that way since 0.7.0; this screens the events a
0.6.x shipper still sends until it updates, before anything is stored:

- `wow-combatlog`: what one run read of one log (CL_RUN_KEYS), the only
  event of this feed a shipper sends now. A shipper up to 0.13.5 sent one
  per line: the parsed fields only (CL_KEYS), never the raw line. Another
  player is ANOTHER_PLAYER; their name, realm and GUID are dropped. A raw
  line (a 0.6.x `_msg`) is parsed again (cl_fields, here only since).
- `wow-recorder`: the kind's known fields (KINDS) plus what the shipper
  derives (REC_DERIVED); `args` (fields past a kind's spec, or a kind the
  shipper didn't know) is dropped and `_msg` is cut to the known fields.
- `wow-player`: what the People tab, the journal and the MCP read
  (PLAYER_KEYS); `player_realm` and `map_id` are dropped.

- `wow-altoholic` (0.7.0+), and `wow-character` snapshots of source
  `altoholic`: their kind's fields (ALTO_KEYS) only. Altoholic's friends
  list, calendar, guild and mail tables are never read by the shipper; a
  shipper that sent any of it anyway has it dropped here.
- `wow-gold` (shippers after 0.15.6): its kind's fields (GOLD_KEYS) only: amounts, where
  the money moved, and for an auction mail the item, never who bought.

Every other feed passes unchanged. The constants and functions below are
copies of the shipper's (shipper/wow_stats.py, a standalone stdlib script):
tests/test_otherplayers.py keeps them equal, so change both.
"""

from __future__ import annotations

import csv
import re
import unicodedata

# Recorder records: shipper/wow_stats.py KINDS, REC_DERIVED, EVENT_BASE, rec_keys, rec_line.
KINDS = {
    "session": ["char_id", "race", "class", "faction", "sex", "level", "locale", "build", "interface",
                "region", "ruleset", "recorder_version", "polestar_version", "packs"],
    "dropped": ["chunks_dropped"],
    "map": ["map", "map_type", "parent_map_id", "continent", "top", "left", "bottom", "right"],
    "mark": ["P", "text"],
    "where": ["where_kind", "where_id", "subzone", "indoors"],
    "poi": ["quest_id", "done", "P"],
    "imap": ["world_map_id", "inst_map_id", "group", "floor"],
    "open": ["spell_id", "P", "npc_kind", "npc_id"],
    "rep": ["faction_id", "reaction", "standing", "rep_gained"],
    "skill": ["skill_id", "rank", "max_rank"],
    "explore": ["area_id", "xp_reward", "P"],
    "craft": ["spell_id", "item_id", "count"],
    "learn": ["spell_id"],
    "achieve": ["achievement_id"],
    "step": ["guide", "step", "reason", "P"],
    "combat": ["on", "P"],
    "afk": ["on"],
    "revive": ["P", "how"],
    "objectives": ["quest_id", "objectives"],
    "escort": ["quest_id", "on", "P"],
    "progress": ["quest_id", "objective", "have", "need", "P"],
    "complete": ["quest_id"],
    "fail": ["quest_id", "P"],
    "offer": ["npc_kind", "npc_id", "P", "quests_available", "quests_active", "quests_log", "quests_done",
              "quests_not_offered"],
    "text": ["quest_id", "title", "objective", "text"],
    "detail": ["quest_id", "npc_kind", "npc_id", "P", "item_id"],
    "accept": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "items", "choices"],
    "turnin": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "item"],
    "abandon": ["quest_id"],
    "gossip": ["npc_kind", "npc_id", "P", "gossip_id", "text"],
    "unit": ["npc_id", "level", "classification", "reaction", "P", "seen_by"],
    "unitx": ["npc_id", "spawn_uid", "P"],
    "rare": ["npc_id", "level", "classification", "P", "seen_by"],
    "treasure": ["object_id", "P"],
    "kill": ["npc_id", "level", "classification", "P", "xp_reward", "rested_bonus", "tapped", "quests"],
    "spawn": ["npc_id", "spawn_uid", "P"],
    "engage": ["encounter_id", "difficulty", "size"],
    "encounter": ["encounter_id", "success", "difficulty", "size"],
    "gather": ["object_id", "P", "how", "skill_line", "skill_rank"],
    "loot": ["npc_kind", "npc_id", "P", "gather", "items", "wanted"],
    "enter": ["instance_id", "instance_kind", "difficulty", "P"],
    "pos": ["P", "flags", "speed"],
    "ride": ["on", "P"],
    "zone": ["P", "zone", "subzone"],
    "xp": ["xp", "xp_max", "rested_xp"],
    "level": ["level", "P", "played_s"],
    "death": ["P", "npc_id", "npc_level"],
    "flightmaster": ["npc_id", "P", "taxi_node", "known_nodes"],
    "taxi": ["from_node", "to_node"],
    "land": ["to_node", "seconds", "P"],
    "bind": ["npc_id", "P"],
    "trainer": ["npc_id", "P", "services"],
    "vendor": ["npc_id", "P", "items"],
    "cast": ["spell_id", "item_id", "P", "npc_kind", "npc_id"],
    "rest": ["rest_kind", "seconds"],
    "group": ["size", "raid"],
    "refuse": ["P", "npc_kind", "npc_id", "error"],
}
REC_DERIVED = frozenset({"map_id", "x", "y", "login", "quest_name", "duration_s", "xp_gained", "npc_name",
                         "item_names", "zone"})
EVENT_BASE = frozenset({"_time", "feed", "char", "kind", "source_id", "_msg", "rev", "demo"})


def rec_keys(kind: str) -> frozenset:
    """The fields an event of this Recorder kind may carry, besides EVENT_BASE."""
    spec = KINDS.get(kind)
    return frozenset(n for n in spec if n != "P") | REC_DERIVED if spec else frozenset()


def rec_line(kind: str, line: str) -> str:
    """A record line cut to the fields its kind is known to have: the kind,
    the time offset and KINDS' fields ("P" is three)."""
    spec = KINDS.get(kind) or []
    return "\t".join(line.split("\t")[:2 + sum(3 if n == "P" else 1 for n in spec)])


# The combat log: shipper/wow_stats.py CL_LINE, CL_GUID, CL_RUN_KEYS, PLAYER_KEYS, cl_standard, cl_player.
# ANOTHER_PLAYER, CL_KEYS and cl_fields were the shipper's too while it sent the lines (up to 0.13.5).
CL_LINE = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))? (\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?([+-]\d{1,4})?\s+([A-Z0-9_]+)(?:,(.*))?$")  # noqa: E501
CL_GUID = re.compile(r"^(?:[A-Za-z]+-\d|0000000000000000$)")
AFFIL_MINE = 0x1
ANOTHER_PLAYER = "another player"
CL_KEYS = frozenset({"event", "zone", "source_name", "dest_name"})  # a line, as a shipper up to 0.13.5 sent it
# What one run read of one log (shipper cl_run): the only wow-combatlog event since.
CL_RUN_KEYS = frozenset({"kind", "log", "first", "last", "lines", "unread", "version", "advanced"})
PLAYER_KEYS = frozenset({"player", "context", "zone", "level", "class", "race", "dungeon", "role", "source",
                         "guildmate"})
# A wow-fight event (shipper fight_send): the player's own fight, summed on the PC.
FIGHT_KEYS = frozenset({"end_time", "duration_s", "active_s", "zone", "damage", "damage_pet", "overkill",
                        "damage_taken", "hits", "kills", "kill_npcs", "dps_active", "dps_fight", "unparsed",
                        "target_level", "target_level_min", "target_level_max", "layout",
                        "spells", "opener", "taken", "absorbed", "heal_taken", "overheal_taken", "heal_done",
                        "overheal_done", "hp_low", "hp_low_max", "hp_low_time", "attackers", "attackers_peak",
                        "damage_others", "own_share", "others", "other_pets", "players", "creatures", "auras",
                        "auras_late", "auras_listed", "log_start", "deaths", "pvp", "pvp_outcome",
                        "names_dropped", "names_placeholder", "lone_death",
                        "hp_start", "hp_start_max", "power_type", "power_start", "power_start_max", "start_s",
                        "hp_end", "hp_end_max", "power_type_end", "power_end", "power_end_max", "end_s",
                        "pet_npc", "pet_kind", "pet_units", "pet_damage_taken", "pet_hp_start",
                        "pet_hp_start_max", "pet_hp_low", "pet_hp_end", "pet_hp_max", "pet_power_type",
                        "pet_power_start", "pet_power_start_max", "pet_died", "power2_type", "power2_start",
                        "power2_end", "power2_max", "finishers", "finisher_points",
                        "heal_self", "overheal_self", "heal_pet", "heal_spells", "absorb_own", "aoe_damage",
                        "heal_before", "overheal_before", "heal_before_cost"})
# The keys of a nested row, per list: /ingest keeps these only (fight_rows).
FIGHT_ROWS = {
    "spells": frozenset({"id", "name", "by", "damage", "overkill", "hits", "crits", "casts", "points"}),
    "opener": frozenset({"id", "name"}),
    "taken": frozenset({"kind", "npc", "name", "player", "spell", "spell_name", "damage", "hits"}),
    "creatures": frozenset({"npc", "name", "level", "hp_max", "hp_first", "power_type", "power_first", "power_max",
                            "first_s", "died_s", "damage", "damage_others", "others", "damage_to_me", "kill_by",
                            "kill_player"}),
    "players": frozenset({"player", "aff", "reaction", "side", "damage", "heal_to_me", "heal_from_me",
                          "damage_to_me", "damage_from_me", "hp_max", "died", "kill_by", "kill_player"}),
    "auras": frozenset({"id", "name", "on", "up_s"}),
    "auras_late": frozenset({"id", "name"}),
    "deaths": frozenset({"s", "last", "taken"}),
    "last": frozenset({"kind", "npc", "name", "player", "spell", "spell_name", "amount"}),
}
FIGHT_NAMES = ("player", "kill_player")  # another player's key in a nested row
# A nested list's rows kept (fight_rows): the owner's longest is 18 (auras); a
# raid's players or a long pull's creatures stay well under it.
FIGHT_ROWS_MAX = 256


def nfc(name):
    """A name in one form (Unicode NFC) before the rule and before it is
    kept: an accented letter sent decomposed is the same name. Letters of
    any script stay letters (other regions' players have such names)."""
    return unicodedata.normalize("NFC", name) if isinstance(name, str) else name


def player_name(name) -> bool:
    """Another player's name as a fight may carry it: the game's rule, a
    name or a name and a surname joined by a hyphen, each 2 to 12 letters.
    Text someone else chose, so nothing else passes: no space, no digit,
    no punctuation (every one of the 911 names on the owner's store does)."""
    if not isinstance(name, str):
        return False
    parts = nfc(name).split("-")
    return 1 <= len(parts) <= 2 and all(
        2 <= len(p) <= 12 and all(unicodedata.category(c).startswith("L") for c in p) for p in parts)


PLACEHOLDER = "Unknown"  # what the client writes for a unit whose name it hasn't got yet


def name_refused(name) -> str | None:
    """Why another player's name may not be kept (a sighting's, a fight's):
    `placeholder`, the game's own stand-in for a name, which is nobody's;
    `not a name`, what the game's rule refuses (player_name). None: kept."""
    if name == PLACEHOLDER:
        return "placeholder"
    return None if player_name(name) else "not a name"


def fight_rows(ev: dict) -> dict:
    """A wow-fight event's nested lists as they may be stored: each row cut
    to the keys its list has (FIGHT_ROWS: no GUID, realm or anything else
    rides along), its values plain (a number, a short text, a flag). Another
    player's name is text someone else chose: one the game's rule refuses,
    or the game's placeholder (name_refused), leaves its row, which stays
    with its numbers. `names_dropped` counts them, the shipper's own
    included, and `names_placeholder` those of them that were the
    placeholder."""
    dropped = {"placeholder": 0, "not a name": 0}

    def row(v, keys):
        if not isinstance(v, dict):
            return None
        out = {}
        for k, w in v.items():
            if k not in keys:
                continue
            if k in ("last", "taken"):
                w = row(w, FIGHT_ROWS["last"]) if k == "last" else rows(w, FIGHT_ROWS["taken"])
                if w is None:
                    continue
            elif isinstance(w, str):
                if len(w) > 120:
                    continue
            elif not isinstance(w, int | float | bool):
                continue
            # A name another player chose, and the `name` of a row whose source is a player (the
            # shipper sends none there: one that comes is held to the same rule).
            if k in FIGHT_NAMES or k == "name" and v.get("kind") == "player":
                w = nfc(w)
                if why := name_refused(w):
                    dropped[why] += 1
                    continue
            out[k] = w
        return out

    def rows(v, keys):
        return [r for r in (row(x, keys) for x in v[:FIGHT_ROWS_MAX]) if r is not None] if isinstance(v, list) else None

    out = dict(ev)
    for k, keys in FIGHT_ROWS.items():
        if k not in out:
            continue
        v = row(out[k], keys) if k == "opener" else rows(out[k], keys)
        if v is None:
            del out[k]
        else:
            out[k] = v
    for k, n in (("names_dropped", sum(dropped.values())), ("names_placeholder", dropped["placeholder"])):
        sent = out.pop(k, 0)  # the shipper's own count of the names it left out
        n += sent if isinstance(sent, int) and not isinstance(sent, bool) and 0 < sent < 10_000 else 0
        if n:
            out[k] = n
    return out


def cl_standard(cols: list[str]) -> bool:
    """The standard source/dest prefix: GUID, name, flags, raid flags, twice
    (COMBATANT_INFO also opens with a player's GUID, then numbers)."""
    return len(cols) >= 8 and bool(CL_GUID.match(cols[0])) and cols[2][:2] == cols[6][:2] == "0x"


def cl_player(raw: str, known: set[str], realm: str | None) -> tuple[str | None, str | None]:
    """A player as the combat log names them -> (character key, realm), or
    (None, None) when it can't be told. A name with a space, or with no
    hyphen, ends at the first hyphen ("First Surname-Realm"). Forever's log
    joins every part with a hyphen, the realm's too: "First-Surname-Realm-
    Region" for the folder "First-Surname" (2026-11-28: cut at the first
    hyphen, the owner's fights went to a key no other feed has). There
    `known`, the account's folder keys, gives the key and the realm, and
    `realm`, the one learned so, tells another player's name from it.
    Nothing is guessed: a realm is never sent."""
    name = unicodedata.normalize("NFC", raw.strip())
    if " " in name or "-" not in name:
        head, _, rest = name.partition("-")
        return head.replace(" ", "-"), rest or None
    for key in sorted(known, key=len, reverse=True):
        if name == key or name.startswith(key + "-"):
            return key, name[len(key) + 1:] or None
    if realm and name.endswith("-" + realm) and len(name) > len(realm) + 1:
        return name[:-len(realm) - 1], realm
    return None, None


def cl_fields(event: str, cols: list[str], mine: set[str], realm: str | None = None) -> dict:
    """A combat log line's sent fields (CL_KEYS and `_msg`) from its event and
    columns. `mine`: our characters, in the character-folder form; `realm`:
    the realm part the log writes after them (cl_player)."""
    ev = {"event": event}
    if event == "ZONE_CHANGE" and len(cols) >= 2:
        ev["zone"] = cols[1]
    if cl_standard(cols):
        for key, guid, name, flags in (("source_name", *cols[0:3]), ("dest_name", *cols[4:7])):
            if not name or name == "nil":
                continue
            if guid.startswith("Player-"):
                try:
                    own = int(flags, 16) & AFFIL_MINE
                except ValueError:
                    own = 0
                if not own and cl_player(name, mine, realm)[0] not in mine:
                    name = ANOTHER_PLAYER
            ev[key] = name
    who = " > ".join(ev[k] for k in ("source_name", "dest_name") if k in ev)
    ev["_msg"] = " ".join(x for x in (event, ev.get("zone"), who) if x)
    return ev


# Altoholic's modules: shipper/wow_stats.py ALTO_STATS, ALTO_KEYS.
ALTO_STATS = ("health_max", "power_type", "power_max", "strength", "agility", "stamina", "intellect", "armor",
              "melee_dmg_min", "melee_dmg_max", "melee_speed", "melee_ap", "melee_hit_rating", "melee_crit_pct",
              "expertise", "ranged_dmg_min", "ranged_dmg_max", "ranged_speed", "ranged_ap", "ranged_hit_rating",
              "ranged_crit_pct", "spell_bonus_dmg", "spell_bonus_heal", "spell_hit_rating", "spell_crit_pct",
              "spell_haste_rating", "mp5", "dodge_pct", "parry_pct", "block_pct", "resilience",
              "honorable_kills", "dishonorable_kills")
ALTO_KEYS = {
    "spells": frozenset({"source", "at_basis", "class", "spells", "known", "future"}),
    "reps": frozenset({"source", "at_basis", "factions", "n"}),
    "stats": frozenset({"source", "at_basis", *ALTO_STATS}),
    "lockouts": frozenset({"source", "at_basis", "lockouts", "n", "weekly_reset_day", "weekly_reset_hour"}),
    "sheet": frozenset({"source", "at_basis", "level", "xp", "xp_max", "rested_xp", "money_copper", "zone",
                        "subzone", "bind", "logged_out"}),
}

# Where the gold went: shipper/wow_stats.py GOLD_KEYS (ForeverDB_Helper's
# money ledger, ForeverDB's auction mail ledger). Never the house's realm,
# the buyer or the seller.
GOLD_KEYS = {
    "move": frozenset({"source", "delta_copper", "before_copper", "after_copper", "where", "source_known", "level"}),
    "auction": frozenset({"source", "outcome", "item_id", "item_name", "qty", "price_copper", "deposit_copper",
                          "cut_copper"}),
}


def _folder(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).replace(" ", "-")


class Dropped:
    """An event left out for a reason of its own (`why`): not stored, and
    not a refused line either, so the shipper's file still goes through."""

    def __init__(self, why: str):
        self.why = why


def allowed(ev):
    """One event as the shipper of this version would have sent it: other
    players' data cut to what a feature reads. Anything that isn't a dict,
    or a feed not listed above, is returned as it came (ingest.screen
    judges it). A sighting whose player's name may not be kept
    (name_refused) is a Dropped."""
    if not isinstance(ev, dict):
        return ev
    feed, msg = ev.get("feed"), ev.get("_msg")
    if feed == "wow-player":
        keys = PLAYER_KEYS
        if "player" in ev:
            ev = {**ev, "player": nfc(ev["player"])}
        if "player" in ev and (why := name_refused(ev["player"])):
            return Dropped(why)  # a sighting of nobody, or of a name that is no name
    elif feed == "wow-companion":
        keys = ("display_id",)
    elif feed == "wow-fight":
        keys = FIGHT_KEYS
        ev = fight_rows(ev)
    elif feed == "wow-recorder":
        kind = ev.get("kind")
        keys = rec_keys(kind) if isinstance(kind, str) else frozenset()
        if isinstance(kind, str) and isinstance(msg, str):
            ev = {**ev, "_msg": rec_line(kind, msg)}
    elif feed == "wow-combatlog" and ev.get("kind") == "run":
        keys = CL_RUN_KEYS
    elif feed == "wow-combatlog":
        keys = CL_KEYS
        m = CL_LINE.match(msg) if isinstance(msg, str) else None
        if m:  # a 0.6.x raw line: parsed again, its names screened
            rest = m.group(10) or ""
            cols = next(csv.reader([rest]), []) if rest else []
            char = ev.get("char")
            mine = {_folder(char)} if isinstance(char, str) else set()
            ev = {k: v for k, v in ev.items() if k not in ("source_name", "dest_name")}
            fields = cl_fields(m.group(9), cols, mine)
            if "zone" in ev and "zone" not in fields:
                fields["zone"] = ev["zone"]
            ev = {**ev, **fields}
    elif feed == "wow-altoholic":
        kind = ev.get("kind")
        keys = ALTO_KEYS.get(kind, frozenset()) if isinstance(kind, str) and kind != "sheet" else frozenset()
    elif feed == "wow-character" and ev.get("source") == "altoholic" and "kind" not in ev:
        keys = ALTO_KEYS["sheet"]
    elif feed == "wow-gold":
        kind = ev.get("kind")
        keys = GOLD_KEYS.get(kind, frozenset()) if isinstance(kind, str) else frozenset()
    else:
        return ev
    return {k: v for k, v in ev.items() if k in EVENT_BASE or k in keys}
