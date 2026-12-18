from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .events import Out, char_of, dated, iso, observed
from .gear import _LINK_NAME, NO_ITEM_LEVEL, SLOTS, item_info, link_bonuses, link_enchant
from .lua import read_sv_versions
from .recorder import EVENT_BASE

# ---------------------------------------------------------------------------
# Altoholic's /played (optional): DataStore_Characters, account SavedVariables
# ---------------------------------------------------------------------------

# Read from Thaoky's source (github.com/Thaoky, 2026-10-14 releases, the ones
# Altoholic_Forever depends on):
# - DataStore/DataStore.lua: each character's key is "Default.<realm>.<name>"
#   (ThisCharKey), stored with StoreToSetAndList in DataStore_CharacterIDs =
#   {Set = {[key] = id}, List = {key, ...}, Count = n} (API/Utility.lua).
#   Only Set maps a key to its id. The realm is GetRealmName(), unverified on
#   Forever, so only the name part is used.
# - DataStore_Characters/DataStore_Characters.lua: DataStore_Characters_Info
#   [id] (API/Core.lua GetCharacterDB) holds `name` (AddonFactory's
#   GetPlayerName: "First Last" on Forever), `played` and `playedThisLevel`
#   (seconds, from TIME_PLAYED_MSG, which it requests at every login and
#   /reload: option RequestPlayTime, on by default), `BaseInfo` (bits 0-6:
#   the level, updated at each ding), `lastUpdate` and `lastLogoutTimestamp`.
# `lastUpdate` does NOT mark when `played` was captured: OnPlayerAlive sets
# it at login, then OnPlayerLogout sets it again, to the same time() as
# lastLogoutTimestamp. So played + (lastLogoutTimestamp - lastUpdate) adds
# nothing, and the moment `played` is valid for (the last login or /reload)
# isn't saved anywhere. The server anchors it to a level start instead:
# played - playedThisLevel is /played when that level began, a fixed point,
# and Polestar's splits plus the Recorder's time carry it to now
# (wow_forever_coach.views.played_total). It holds whenever no ding came between
# that login and the save.
DS_LOGGED_IN = 5_000_000_000


def _by_id(v) -> dict[int, object]:
    """A Lua array as the reader gives it (a list, or {"1": a, ...}) by index."""
    if isinstance(v, list):
        return {i + 1: x for i, x in enumerate(v)}
    if isinstance(v, dict):
        return {int(k): x for k, x in v.items() if str(k).isdigit()}
    return {}


def altoholic_played(acct: Path, only: set[str] | None = None) -> list[dict]:
    """One /played snapshot per character and saved version of
    DataStore_Characters.lua: {char, played_total_s, played_level_s, level,
    at, logged_out}. Empty without Altoholic (DataStore) installed. only:
    the account's own roster; any other character is never sent."""
    sv = acct / "SavedVariables"
    keys: dict[int, str] = {}
    for db in read_sv_versions(sv / "DataStore.lua"):
        ids = db.get("DataStore_CharacterIDs") or {}
        if not isinstance(ids, dict):
            continue
        # Set only: List indexes shift when a character is deleted.
        for key, i in (ids.get("Set") or {}).items() if isinstance(ids.get("Set"), dict) else ():
            if isinstance(i, int):
                keys.setdefault(i, str(key))
    out = []
    for db in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(db.get("DataStore_Characters_Info")).items():
            if not isinstance(c, dict):
                continue
            played, at = c.get("played"), c.get("lastUpdate")
            if not isinstance(played, (int, float)) or played <= 0 or not isinstance(at, (int, float)):
                continue
            name = c.get("name") or keys.get(i, "").rsplit(".", 1)[-1]
            if not name or (only is not None and char_of(str(name)) not in only):
                continue
            lvl = c.get("BaseInfo")
            plv = c.get("playedThisLevel")
            out_ts = c.get("lastLogoutTimestamp")
            out.append({"char": char_of(str(name)), "played_total_s": int(played),
                        "played_level_s": int(plv) if isinstance(plv, (int, float)) else None,
                        "level": int(lvl) & 0x7F if isinstance(lvl, (int, float)) else None,
                        "at": float(at),
                        "logged_out": isinstance(out_ts, (int, float)) and out_ts < DS_LOGGED_IN})
    return out


# ---------------------------------------------------------------------------
# Altoholic's other modules (optional): spellbook, reputations, the purse and
# XP, stats and lockouts (owner, 2026-11-22)
# ---------------------------------------------------------------------------

# Read from Thaoky's source (github.com/Thaoky, the 2026-10-14 releases
# Altoholic_Forever 1.60.005 depends on). Forever runs each module's
# mainline branch (AddonFactory isForever implies isMainline). Every table
# is account-wide and keyed by the character id of DataStore_CharacterIDs
# (ds_names). Only the account's own roster is ever sent, and only the
# fields in ALTO_KEYS; wow_forever_coach/otherplayers.py screens /ingest with a copy.
# Never read, by design: Agenda Contacts (the friends list) and Calendar
# (event titles other players write), the guild banks and guild members'
# gear (Containers/Inventory _Guilds), Mails (senders, subjects, bodies),
# Auctions (bidders), Altoholic_Sharing_Options, DataStore_GuildIDs,
# DataStore_CharacterGuilds, Reputations' guildName and guildRep,
# Characters' guildRankIndex and BaseInfo's gender bits.
#
# - DataStore_Spells.lua: DataStore_Spells_Characters[id].Spells[tab] =
#   {n...}, one per spellbook entry (ScanSpellTab_Retail): bits 0-7 the
#   level a not-yet-learned entry (FutureSpell) becomes available at, 0
#   when known; bits 8 and up the spell id. englishClass ("PRIEST").
# - DataStore_Reputations.lua: DataStore_Reputations_Characters[id]
#   .Factions[factionID] = n (ScanSingleFaction): bits 0-2 the type (0 a
#   normal faction; friendship and major factions, retail only, are left
#   out), bit 3 negative, bits 4-7 the standing (1 hated .. 8 exalted),
#   bits 8+ the points counted from the start of neutral (the game's
#   currentStanding; negative when bit 3 is set), as the Recorder's rep
#   records count them. A snapshot: each scan overwrites it.
# - DataStore_Characters.lua: DataStore_Characters_Info[id] money (copper),
#   XP, maxXP, restXP, zone, subZone, bindLocation, refreshed at login, on
#   each money/XP/zone/hearth event and at logout.
# - DataStore_Stats.lua: DataStore_Stats_Characters[id] (ScanStats) as
#   "|"-joined strings: Base "str|agi|sta|int|armor" (the loop stops at 4:
#   no spirit), Melee "min-max|speed|AP|hit rating|crit %|expertise",
#   Ranged "min-max|speed|AP|hit rating|crit %", Spell "+damage|+healing|
#   hit rating|crit %|haste rating|mp5", Defense "armor|0|dodge %|parry %|
#   block %|resilience", PVP "honorable kills|dishonorable kills" (the
#   lifetime counts), HealthMax, MaxPower "power type|max". No resistances
#   anywhere.
# - DataStore_Agenda.lua: DataStore_Agenda_SavedInstances[id]["<instance>|
#   <instanceID>"] = "reset s|scan time|extended|isRaid" (API/
#   SavedInstances.lua; expired ones are dropped by the addon) and
#   DataStore_Agenda_BossKills[id][same key] = {"<boss>|0/1"...}; the
#   account's DataStore_Agenda_Options WeeklyResetDay (0 Sunday) and
#   WeeklyResetHour. Empty until a lockout exists (raids open 2026-12-09).

# What each Altoholic event may carry besides EVENT_BASE (the shipper's
# allowlist; wow_forever_coach/otherplayers.py ALTO_KEYS is the /ingest copy,
# tests/test_otherplayers.py keeps them equal). "sheet" is the
# wow-character snapshot with source altoholic.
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


def ds_names(acct: Path) -> dict[int, str]:
    """DataStore's character id -> the character (folder form): the key in
    DataStore_CharacterIDs.Set ("Default.<realm>.<First Last>"; Set only,
    List indexes shift when a character is deleted), or the `name`
    DataStore_Characters_Info saved."""
    sv = acct / "SavedVariables"
    names: dict[int, str] = {}
    for d in read_sv_versions(sv / "DataStore.lua"):
        ids = (d.get("DataStore_CharacterIDs") or {}).get("Set") if isinstance(d, dict) else None
        for key, i in (ids.items() if isinstance(ids, dict) else ()):
            if isinstance(i, int) and str(key).rsplit(".", 1)[-1].strip():
                names.setdefault(i, char_of(str(key).rsplit(".", 1)[-1]))
    for d in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(d.get("DataStore_Characters_Info") if isinstance(d, dict) else None).items():
            if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip():
                names[i] = char_of(c["name"])
    return names


def _ds_rows(acct: Path, file: str, table: str, names: dict[int, str]) -> dict[str, dict]:
    """char -> its row of one DataStore module's per-character table, from
    the newest save (the file, else its .bak). Nothing without the file.
    DataStore can keep two ids for one character (one key with an empty
    realm, one with it: datastore_crafts), the older row no longer
    updated: the row with the newest lastUpdate wins, never the last id
    read (on one real archive the stale row matched Syndicator's worn gear
    in 39 of 111 versions, the newest in 111 of 111)."""
    db = next(iter(read_sv_versions(acct / "SavedVariables" / file)), None) or {}
    out: dict[str, dict] = {}
    for i, row in sorted(_by_id(db.get(table)).items()):
        if not (isinstance(row, dict) and names.get(i)):
            continue
        have = out.get(names[i])
        if have is None or (_ds_time(row) or 0) > (_ds_time(have) or 0):
            out[names[i]] = row
    return out


def _ds_time(row: dict) -> float | None:
    t = row.get("lastUpdate")
    return float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and 0 < t < DS_LOGGED_IN else None


def _ds_num(v):
    """One number of a DataStore stats string ("12", "3.50", "nil"), else None."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    return int(x) if x == int(x) and "." not in str(v) else round(x, 2)


def _ds_fields(s, names: tuple) -> dict:
    """A "|"-joined DataStore_Stats string as {name: number}; a name None skips its part."""
    parts = s.split("|") if isinstance(s, str) else []
    return {n: _ds_num(p) for n, p in zip(names, parts, strict=False) if n}


def _ds_range(s, lo: str, hi: str) -> dict:
    a, _, b = str(s).partition("-")
    return {lo: _ds_num(a), hi: _ds_num(b)}


def altoholic_spells(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {class, spells: [[spell id, level]] (level 0: known, else the
    level it becomes available at), at}."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Spells.lua", "DataStore_Spells_Characters", names).items():
        best: dict[int, int] = {}
        tabs = row.get("Spells")
        for tab in (tabs.values() if isinstance(tabs, dict) else tabs if isinstance(tabs, list) else []):
            for v in (tab.values() if isinstance(tab, dict) else tab if isinstance(tab, list) else []):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                    continue
                v = int(v)
                sid, lvl = v >> 8, v & 0xFF
                if sid > 0:
                    best[sid] = min(best.get(sid, lvl), lvl)
        if best:
            cls = row.get("englishClass")
            out[char] = {"class": cls if isinstance(cls, str) and cls.isalpha() else None,
                         "spells": [[s, best[s]] for s in sorted(best)], "at": _ds_time(row)}
    return out


def altoholic_reps(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {factions: [[faction id, reaction 1-8, points from neutral]], at}."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Reputations.lua", "DataStore_Reputations_Characters",
                              names).items():
        got = []
        for fid, v in _by_id(row.get("Factions")).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                continue
            v = int(v)
            if v & 0x7:  # friendship or major faction: retail only
                continue
            reaction, value = v >> 4 & 0xF, v >> 8
            if 1 <= reaction <= 8:
                got.append([fid, reaction, -value if v >> 3 & 1 else value])
        if got:
            out[char] = {"factions": sorted(got), "at": _ds_time(row)}
    return out


def altoholic_sheet(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {level, xp, xp_max, rested_xp, money_copper, zone, subzone,
    bind, logged_out, at} from DataStore_Characters_Info."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, c in _ds_rows(acct, "DataStore_Characters.lua", "DataStore_Characters_Info", names).items():
        def n(k):
            v = c.get(k)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None

        def s(k):
            v = c.get(k)
            return v.strip() if isinstance(v, str) and v.strip() else None

        ev = {"money_copper": n("money"), "xp": n("XP"), "xp_max": n("maxXP"), "rested_xp": n("restXP"),
              "zone": s("zone"), "subzone": s("subZone"), "bind": s("bindLocation")}
        if all(v is None for v in ev.values()):
            continue
        lvl = n("BaseInfo")
        out_ts = c.get("lastLogoutTimestamp")
        out[char] = {**ev, "level": (lvl & 0x7F) or None if lvl is not None else None,
                     "logged_out": isinstance(out_ts, (int, float)) and out_ts < DS_LOGGED_IN, "at": _ds_time(c)}
    return out


def altoholic_stats(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {ALTO_STATS..., at} from DataStore_Stats_Characters."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, c in _ds_rows(acct, "DataStore_Stats.lua", "DataStore_Stats_Characters", names).items():
        st: dict = {"health_max": _ds_num(c.get("HealthMax"))}
        st.update(_ds_fields(c.get("MaxPower"), ("power_type", "power_max")))
        st.update(_ds_fields(c.get("Base"), ("strength", "agility", "stamina", "intellect", "armor")))
        m = c.get("Melee").split("|") if isinstance(c.get("Melee"), str) else []
        if m:
            st.update(_ds_range(m[0], "melee_dmg_min", "melee_dmg_max"))
            st.update(_ds_fields("|".join(m[1:]), ("melee_speed", "melee_ap", "melee_hit_rating", "melee_crit_pct",
                                                "expertise")))
        r = c.get("Ranged").split("|") if isinstance(c.get("Ranged"), str) else []
        if r:
            st.update(_ds_range(r[0], "ranged_dmg_min", "ranged_dmg_max"))
            st.update(_ds_fields("|".join(r[1:]), ("ranged_speed", "ranged_ap", "ranged_hit_rating", "ranged_crit_pct")))
        st.update(_ds_fields(c.get("Spell"), ("spell_bonus_dmg", "spell_bonus_heal", "spell_hit_rating",
                                           "spell_crit_pct", "spell_haste_rating", "mp5")))
        st.update(_ds_fields(c.get("Defense"), (None, None, "dodge_pct", "parry_pct", "block_pct", "resilience")))
        st.update(_ds_fields(c.get("PVP"), ("honorable_kills", "dishonorable_kills")))
        st = {k: v for k, v in st.items() if k in ALTO_STATS and v is not None}
        if st:
            out[char] = {**st, "at": _ds_time(c)}
    return out


def altoholic_lockouts(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {lockouts: [{instance, instance_id, expires, extended, raid,
    bosses: [[boss, killed 0/1]]}], weekly_reset_day, weekly_reset_hour, at}.
    expires: the scan time plus the reset seconds the game gave then."""
    names = ds_names(acct) if names is None else names
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "DataStore_Agenda.lua")), None) or {}
    saved, kills = _by_id(db.get("DataStore_Agenda_SavedInstances")), _by_id(db.get("DataStore_Agenda_BossKills"))
    opts = db.get("DataStore_Agenda_Options") if isinstance(db.get("DataStore_Agenda_Options"), dict) else {}
    day, hour = opts.get("WeeklyResetDay"), opts.get("WeeklyResetHour")
    out = {}
    for i, inst in saved.items():
        if not isinstance(inst, dict) or not names.get(i):
            continue
        got, newest = [], None
        for key, val in inst.items():
            name, _, iid = str(key).rpartition("|")
            reset, scan, ext, raid = (str(val).split("|") + [None] * 4)[:4]
            reset, scan = _ds_num(reset), _ds_num(scan)
            if not name or not iid.isdigit() or not isinstance(reset, int) or not isinstance(scan, int):
                continue
            newest = max(newest or 0, scan)
            bk = (kills.get(i) or {}) if isinstance(kills.get(i), dict) else {}
            bosses = []
            for _, b in sorted(_by_id(bk.get(key)).items()):
                boss, _, k = str(b).rpartition("|")
                if boss and k in ("0", "1"):
                    bosses.append([boss, int(k)])
            got.append({"instance": name, "instance_id": int(iid), "expires": scan + reset,
                        "extended": 1 if ext == "1" else 0, "raid": 1 if raid == "1" else 0, "bosses": bosses})
        if got:
            out[names[i]] = {"lockouts": sorted(got, key=lambda x: (x["instance_id"], x["instance"])),
                             "weekly_reset_day": day if isinstance(day, int) and 0 <= day <= 6 else None,
                             "weekly_reset_hour": hour if isinstance(hour, int) and 0 <= hour <= 23 else None,
                             "at": float(newest) if newest else None}
    return out


# Altoholic's worn gear and bags (optional; owner, 2026-11-29: they replace
# Syndicator's on the suggested list). Thaoky's 2026.10.14 sources:
# - DataStore_Inventory.lua: DataStore_Inventory_Characters[id].Inventory
#   [slot 1-19] = the item link when the item is enchanted, else its item
#   id (ScanInventorySlot); an empty slot holds nothing. No ammo slot.
# - DataStore_Containers.lua: DataStore_Containers_Characters[id].Containers
#   [bag id].items[slot] = stack count + item id << 16 (ScanContainer; saves
#   from before 10.2.013 kept 10 bits for the count: bits 13-15 set,
#   _GetItemCountPosition). Forever runs the mainline branch: bags 0-5
#   (the backpack, four bags and the reagent bag, as Syndicator's
#   AllBagIndexes on Forever), the bank 6-12, scanned only while the bank is
#   open (`bankInfo` is written then: no bankInfo, no bank read yet).
#   The keyring: bag -1 on Forever (Syndicator counts its keyring with the
#   bags; on one real archive its keyring ids were in Altoholic's bag -1
#   in 101 of 101 versions, in no other bag).
# Both keep `lastUpdate` (time()) per character: the read's exact time.
# Never read: DataStore_Inventory_Guilds (guild members' gear) and every
# other Containers table (guild banks, the account bank, void storage,
# keystones).
ALTO_BAGS = range(0, 6)
ALTO_BANK = range(6, 13)
ALTO_KEYRING = (-1,)
_LINK_ID = re.compile(r"item:(\d+)")


def _ds_bags(v) -> dict[int, object]:
    """DataStore's containers by bag id, negative ids too (_by_id keeps
    only the positive ones)."""
    if isinstance(v, list):
        return {i + 1: x for i, x in enumerate(v)}
    if isinstance(v, dict):
        return {int(k): x for k, x in v.items() if str(k).lstrip("-").isdigit()}
    return {}


def _ds_slot(v) -> tuple[int, int] | None:
    """(item id, count) of one DataStore container slot, None for anything else."""
    if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
        return None
    pos = 10 if (v >> 13) & 0x7 else 16
    iid, n = v >> pos, v & ((1 << pos) - 1)
    return (iid, n or 1) if iid > 0 else None


def altoholic_worn(acct: Path, names: dict[int, str]) -> dict[str, dict]:
    """char -> {items, item_level, at} from DataStore_Inventory: every worn
    slot 1-19 (gear_of's item shape; an unenchanted item's enchant is 0).
    A character whose row lists no item is left out: nothing scanned yet."""
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Inventory.lua", "DataStore_Inventory_Characters", names).items():
        items = []
        for slot, v in sorted(_by_id(row.get("Inventory")).items()):
            if slot not in SLOTS:
                continue
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                iid, link = v, None
            elif isinstance(v, str) and (m := _LINK_ID.search(v)):
                iid, link = int(m.group(1)), v
            else:
                continue
            nm = _LINK_NAME.search(link or "")
            items.append({"slot": slot, "slot_name": SLOTS[slot], **item_info(iid, nm.group(1) if nm else None),
                          "enchant_id": link_enchant(link) if link else 0, **link_bonuses(link)})
        if not items:
            continue
        rated = [i["item_level"] for i in items if i["slot"] not in NO_ITEM_LEVEL and i["item_level"]]
        out[char] = {"items": items, "item_level": round(sum(rated) / len(rated), 1) if rated else None,
                     "at": _ds_time(row)}
    return out


def altoholic_held(acct: Path, names: dict[int, str]) -> dict[str, dict]:
    """char -> {bags, bank, bags_n, bank_n, at} from DataStore_Containers,
    in inventory_of's shape: the bank None until it was opened once."""
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Containers.lua", "DataStore_Containers_Characters", names).items():
        bags = _ds_bags(row.get("Containers"))
        if not bags:
            continue
        counts: dict[str, dict[int, int]] = {"bags": {}, "bank": {}}
        for bid, bag in bags.items():
            part = ("bags" if bid in ALTO_BAGS or bid in ALTO_KEYRING else "bank" if bid in ALTO_BANK else None)
            if part is None or not isinstance(bag, dict):
                continue
            for v in _by_id(bag.get("items")).values():
                if (got := _ds_slot(v)) is not None:
                    counts[part][got[0]] = counts[part].get(got[0], 0) + got[1]
        pairs = {k: [[i, n[i]] for i in sorted(n)] for k, n in counts.items()}
        bank = "bankInfo" in row
        out[char] = {"bags": sorted(counts["bags"]), "bank": sorted(counts["bank"]) if bank else None,
                     "bags_n": pairs["bags"], "bank_n": pairs["bank"] if bank else None, "at": _ds_time(row)}
    return out


def extract_altoholic_gear(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """Altoholic's worn items (wow-gear, source altoholic: `items` and
    `item_level` only; the professions, spec and the rest stay on the
    Polestar and Syndicator sheet, gear_of) and its bags and bank (wow-bags,
    source altoholic), one event per character each time it changes, dated
    by DataStore's lastUpdate. The server keeps every source's reads apart
    and picks the newest (wow_forever_coach.gear.pick_sheet, newest_bags)."""
    names = ds_names(acct)
    if not names:
        return
    seen = state.setdefault("altoholic_gear", {})
    for char, g in sorted(altoholic_worn(acct, names).items()):
        if char not in chars:
            continue
        body = {k: g[k] for k in ("items", "item_level")}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(f"gear:{char}") == digest:
            continue
        seen[f"gear:{char}"] = digest
        at, basis = dated(*((g["at"], None) if g["at"] else observed(acct / "SavedVariables" / "DataStore_Inventory.lua")))
        out.emit({"_time": iso(at), "feed": "wow-gear", "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"gear:altoholic:{char}:{digest}:{int(at)}",
                  "_msg": f"{char}: {len(g['items'])} items equipped"
                          + (f", item level {g['item_level']}" if g["item_level"] else "") + " (Altoholic)",
                  **body})
    for char, inv in sorted(altoholic_held(acct, names).items()):
        if char not in chars:
            continue
        body = {k: inv[k] for k in ("bags", "bank", "bags_n", "bank_n")}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(f"bags:{char}") == digest:
            continue
        seen[f"bags:{char}"] = digest
        at, basis = dated(*((inv["at"], None) if inv["at"] else observed(acct / "SavedVariables" / "DataStore_Containers.lua")))
        out.emit({"_time": iso(at), "feed": "wow-bags", "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"bags:altoholic:{char}:{digest}",
                  "_msg": f"{char}: " + ", ".join(f"{len(inv[k])} items in {k}" for k in ("bags", "bank")
                                                  if inv[k] is not None) + " (Altoholic)",
                  **{k: v for k, v in body.items() if v is not None}})


def extract_played(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-character event (kind=played) per new /played snapshot of a
    character in the roster."""
    sent = set(state.setdefault("played", []))
    for p in altoholic_played(acct, set(chars)):
        sid = f"played:{p['char']}:{p['played_total_s']}"
        if sid in sent:
            continue
        sent.add(sid)
        state["played"].append(sid)
        out.emit({"_time": iso(p["at"]), "feed": "wow-character", "kind": "played", "char": p["char"],
                  "source_id": sid, "source": "altoholic",
                  "_msg": f"{p['char']}: {p['played_total_s'] // 3600}h {p['played_total_s'] % 3600 // 60}m "
                          f"played (Altoholic), level {p['level']}",
                  "played_total_s": p["played_total_s"], "played_level_s": p["played_level_s"],
                  "level": p["level"], "logged_out": p["logged_out"]})


def extract_altoholic(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One event per character and Altoholic module each time what that
    module saved for it changes: wow-altoholic kind spells, reps, stats and
    lockouts, and a wow-character snapshot (source altoholic) for the purse,
    XP and places. A module that isn't there, or holds nothing for the
    character, sends nothing. Only ALTO_KEYS' fields go."""
    seen = state.setdefault("altoholic", {})
    names = ds_names(acct)
    if not names:
        return
    modules = (("spells", altoholic_spells, "DataStore_Spells.lua"),
               ("reps", altoholic_reps, "DataStore_Reputations.lua"),
               ("stats", altoholic_stats, "DataStore_Stats.lua"),
               ("lockouts", altoholic_lockouts, "DataStore_Agenda.lua"),
               ("sheet", altoholic_sheet, "DataStore_Characters.lua"))
    for kind, read, file in modules:
        f_at, f_basis = observed(acct / "SavedVariables" / file)
        for char, d in sorted(read(acct, names).items()):
            if char not in chars:
                continue
            body = {k: v for k, v in d.items() if k != "at"}
            digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
            key = f"{kind}:{char}"
            if seen.get(key) == digest:
                continue
            seen[key] = digest
            # lastUpdate (or the newest lockout scan) is in the file's
            # content: exact, whatever the rebuild; else the file's time.
            at, basis = dated(d.get("at") or f_at, None if d.get("at") else f_basis)
            ev = {"_time": iso(at), "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"altoholic:{key}:{digest}"}
            if kind == "sheet":
                ev.update(feed="wow-character", _msg=f"{char}: level {d.get('level')}, "
                          f"{(d.get('money_copper') or 0) // 10000}g in {d.get('zone')} (Altoholic)")
            else:
                ev.update(feed="wow-altoholic", kind=kind, _msg=f"{char}: {ALTO_MSG[kind](d)} (Altoholic)")
            if kind == "spells":
                body.update(known=sum(1 for _, lv in d["spells"] if lv == 0),
                            future=sum(1 for _, lv in d["spells"] if lv > 0))
            elif kind in ("reps", "lockouts"):
                body["n"] = len(d["factions" if kind == "reps" else "lockouts"])
            ev.update({k: v for k, v in body.items() if k in ALTO_KEYS[kind]})
            out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in ALTO_KEYS[kind]})


ALTO_MSG = {
    "spells": lambda d: f"{sum(1 for _, lv in d['spells'] if lv == 0)} spells known, "
                        f"{sum(1 for _, lv in d['spells'] if lv > 0)} to learn",
    "reps": lambda d: f"{len(d['factions'])} reputations",
    "stats": lambda d: f"{d.get('health_max')} health, {d.get('honorable_kills')} honorable kills",
    "lockouts": lambda d: f"{len(d['lockouts'])} lockouts",
}
