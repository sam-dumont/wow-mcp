from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from .altoholic import _ds_rows, _ds_time, ds_names
from .events import Out, char_of, dated, iso, observed
from .gear import _LINK_NAME, link_bonuses
from .lua import _lua_list, read_sv_versions
from .recorder import EVENT_BASE

# ForeverDB (ForeverDB.net's addon, 0.38.0+): its armory snapshot,
# ForeverDB_DB.armory[<character GUID>] in the account's ForeverDB.lua,
# taken at login, level up and logout, with `name`, `surname`, `time` and a
# `pvp` part (Armory.lua pvpPart): `rank` (UnitPVPRank as 0-14, when the
# client has it), `renown` (currency 3473 "Renown - PvP Rank", 0-14: the
# Forever client's rank track; the client of 2026-11 has no UnitPVPRank, so
# this is the rank there), `highest`, `hk`, `honorPoints`. Only those are
# read: never the snapshot's guild roster, gear or anything else, and never
# `dk` (-64 with no kill in the Forever client: not a count). `hk` goes as
# `foreverdb_hk`, never `honorable_kills` (Altoholic's lifetime count): on
# one real archive it read 0 at a logout where Altoholic's read 2, and went
# 0, 0, 0, 1, 0, 2, 0, 2, 0 over 9 rows (A12a). Those zeros are partial
# snapshots (_fdb_partial): from one, no kill count is sent.
FDB_KEYS = frozenset({"source", "at_basis", "pvp_rank", "rank_from", "renown", "highest_rank", "foreverdb_hk",
                      "honor_points", "partial", "merchant_favor",
                      # kind obs and kind quest_pos (extract_foreverdb_own)
                      "obs_from", "obs_to", "obs_box", "obs_numbered", "obs_read", "obs_since", "obs_kills", "obs_looted", "obs_drops",
                      "quest_id", "spots",
                      # kind quest_kill_pace (extract_quest_kill_pace)
                      "level", "ks_bands",
                      # kind trainer_prices (extract_trainer_prices)
                      "price_class", "prices",
                      # kinds talents, gear, talents_format, gear_format (extract_foreverdb_armory)
                      "talents", "layout", "class", "items", "addon_version", "fdb_v", "why"})


# What GetPVPLifetimeStats gave, and the mark of a snapshot that could not read it.
FDB_LIFETIME = ("highest_rank", "foreverdb_hk", "partial")


def _rank_num(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 14 else None


def _count(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _fdb_partial(snap: dict) -> str | None:
    """Why an armory snapshot is partial ("logout"), None for a whole one.
    The addon takes a snapshot inside PLAYER_LOGOUT (Armory.lua), when the
    game has often dropped part of the player's data already. The mark is
    the Legacy trees being gone: `legacy` holds its track and challenges
    but neither `points` nor `perks`. On one real archive that is 22 of 34
    logout snapshots, and in exactly those GetPVPLifetimeStats answered 0
    kills with a stray `dk` (-119 to 125) where the 12 whole ones read 0, 1,
    2 as Altoholic did; in 8 of the 22 the level read one below the
    Recorder's. The worn items and the talents were right in all 34. A
    snapshot with no `legacy` part can't be judged and counts as whole."""
    leg = snap.get("legacy")
    if snap.get("reason") == "logout" and isinstance(leg, dict) and leg and "points" not in leg and "perks" not in leg:
        return "logout"
    return None


def foreverdb_pvp(acct: Path) -> dict[str, dict]:
    """char -> {pvp_rank, rank_from, renown, highest_rank, foreverdb_hk,
    honor_points, partial, at} from ForeverDB's armory snapshots (the file,
    else the client's .bak). pvp_rank: the game's rank (`rank`), else the
    Forever rank track (`renown`); a snapshot with neither is skipped. From
    a partial snapshot (_fdb_partial) the lifetime stats (`hk`, `highest`)
    are left out, unknown rather than 0, and `partial` says why."""
    db = next((d for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")
               if isinstance((d.get("ForeverDB_DB") or {}).get("armory"), dict)), None)
    out: dict[str, dict] = {}
    for snap in (db["ForeverDB_DB"]["armory"] if db else {}).values():
        if not isinstance(snap, dict) or not isinstance(snap.get("pvp"), dict) or not isinstance(snap.get("name"), str):
            continue
        p = snap["pvp"]
        rank, renown = _rank_num(p.get("rank")), _rank_num(p.get("renown"))
        if rank is None and renown is None:
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        at = snap.get("time") if isinstance(snap.get("time"), (int, float)) else None
        if char in out and (out[char]["at"] or 0) >= (at or 0):
            continue
        partial = _fdb_partial(snap)
        d = {"pvp_rank": rank if rank is not None else renown, "rank_from": "rank" if rank is not None else "renown",
             "renown": renown, "highest_rank": None if partial else _rank_num(p.get("highest")),
             "foreverdb_hk": None if partial else _count(p.get("hk")),
             "honor_points": _count(p.get("honorPoints")), "partial": partial}
        out[char] = {**{k: v for k, v in d.items() if v is not None}, "at": at}
    return out


# The same rank from the addons friends already run (owner, 2026-11-24:
# ForeverDB stays optional). Currency 3473 "Renown - PvP Rank" is the only
# currency read, by id; nothing else of either table leaves the shipper.
# - Syndicator (build 293, Tracking/CurrencyCache.lua:93-161): on Forever
#   (Constants.lua:18 IsForever) ScanAllCurrencies walks the currency list and
#   saves SYNDICATOR_DATA.Characters[<char>].currencies[<currency id>] =
#   quantity for every `discovered` entry with a link (:113-117), a held 0
#   included; an undiscovered currency is absent. The table is replaced at
#   each scan (:159), at login and on CURRENCY_DISPLAY_UPDATE. No time is
#   saved: the character's own folder (its last login or logout) dates it.
# - DataStore_Currencies (Altoholic, 2026.10.14): Forever is "mainline"
#   (AddonFactory Core/Tools.lua:146-148), so ScanCurrencies_Retail
#   (DataStore_Currencies.lua:173-202) runs at login, PLAYER_ALIVE and on
#   CURRENCY_DISPLAY_UPDATE: it wipes Totals (:178), then for every list
#   entry with a link stores DataStore_Currencies_Characters[<character
#   id>].Totals[<currency id>] = quantity + earned this week << 20 (:116-128,
#   :192-195), a 0 included, and sets lastUpdate (:201). Its `Currencies`
#   list keys entries by localized name only: not read.
# The client lists only currencies the character has met, so a missing 3473
# means "not recorded", never rank 0.
PVP_CURRENCY = 3473
PVP_SOURCES = {"foreverdb": "ForeverDB", "altoholic": "Altoholic", "syndicator": "Syndicator"}


def _currency(table, cid: int):
    return table.get(cid, table.get(str(cid))) if isinstance(table, dict) else None


def syndicator_renown(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {renown, at, at_basis} from Syndicator's currencies (only
    currency 3473). at: the character folder's newest file when it is older
    than Syndicator.lua, else the file's own time."""
    f_at, f_basis = observed(acct / "SavedVariables" / "Syndicator.lua")
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    out: dict[str, dict] = {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        v = _rank_num(_currency(c.get("currencies"), PVP_CURRENCY))
        if v is None:
            continue
        char = char_of(str(det["character"]))
        seen = (chars.get(char) or {}).get("seen") or None
        at, basis = (seen, None) if seen and (f_at is None or seen <= f_at) else (f_at, f_basis)
        out[char] = {"renown": v, "at": at, "at_basis": basis}
    return out


def altoholic_renown(acct: Path) -> dict[str, dict]:
    """char -> {renown, at, at_basis} from DataStore_Currencies' Totals (only
    currency 3473; its quantity is bits 0-19). at: the row's lastUpdate."""
    f_at, f_basis = observed(acct / "SavedVariables" / "DataStore_Currencies.lua")
    out: dict[str, dict] = {}
    for char, row in _ds_rows(acct, "DataStore_Currencies.lua", "DataStore_Currencies_Characters",
                              ds_names(acct)).items():
        packed = _currency(row.get("Totals"), PVP_CURRENCY)
        if not isinstance(packed, int) or isinstance(packed, bool) or packed < 0:
            continue
        v = _rank_num(packed & 0xFFFFF)
        if v is None:
            continue
        at = _ds_time(row)
        out[char] = {"renown": v, "at": at or f_at, "at_basis": None if at else f_basis}
    return out


def pvp_ranks(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {pvp_rank, rank_from, renown, highest_rank, foreverdb_hk,
    honor_points, partial, source, at, at_basis}: the newest of ForeverDB's
    armory snapshot, Altoholic's and Syndicator's currency 3473 (a tie goes
    to the one with an exact time: ForeverDB, Altoholic, Syndicator).
    ForeverDB's own counts (highest rank, kills, honor, and `partial` when
    its snapshot was one) ride along whichever wins."""
    f_at, f_basis = observed(acct / "SavedVariables" / "ForeverDB.lua")
    fdb = foreverdb_pvp(acct)
    cands: dict[str, list] = {}
    for char, d in fdb.items():
        cands.setdefault(char, []).append((d.get("at") or f_at or 0, 2, "foreverdb",
                                           {**d, "at": d.get("at") or f_at}, None if d.get("at") else f_basis))
    for prio, source, found in ((1, "altoholic", altoholic_renown(acct)),
                                (0, "syndicator", syndicator_renown(acct, chars))):
        for char, d in found.items():
            cands.setdefault(char, []).append((d["at"] or 0, prio, source,
                                               {"pvp_rank": d["renown"], "rank_from": "renown",
                                                "renown": d["renown"], "at": d["at"]}, d["at_basis"]))
    out: dict[str, dict] = {}
    for char, cs in cands.items():
        _, _, source, d, basis = max(cs, key=lambda c: (c[0], c[1]))
        extra = {k: v for k, v in (fdb.get(char) or {}).items()
                 if k in ("highest_rank", "foreverdb_hk", "honor_points", "partial")}
        out[char] = {**d, **extra, "source": source, "at_basis": basis}
    return out


# Currency 3402 "Merchant's Favor" (the Azeroth Commerce Authority's and Durotar Supply and Logistics' pattern
# price), read the same way as 3473 from the same two tables and nothing else: Syndicator's currencies[3402] and
# DataStore_Currencies' Totals[3402] (quantity in bits 0-19). A missing 3402 is "not recorded", never 0.
FAVOR_CURRENCY = 3402


def favor_held(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {merchant_favor, at, at_basis, source}: the newest of Altoholic's and Syndicator's currency 3402
    (a tie goes to Altoholic, whose row has its own time)."""
    cands: dict[str, list] = {}
    f_at, f_basis = observed(acct / "SavedVariables" / "DataStore_Currencies.lua")
    for char, row in _ds_rows(acct, "DataStore_Currencies.lua", "DataStore_Currencies_Characters",
                              ds_names(acct)).items():
        packed = _currency(row.get("Totals"), FAVOR_CURRENCY)
        if isinstance(packed, int) and not isinstance(packed, bool) and packed >= 0:
            at = _ds_time(row)
            cands.setdefault(char, []).append((at or f_at or 0, 1, "altoholic", packed & 0xFFFFF, at or f_at,
                                               None if at else f_basis))
    s_at, s_basis = observed(acct / "SavedVariables" / "Syndicator.lua")
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        v = _currency(c.get("currencies"), FAVOR_CURRENCY)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            continue
        char = char_of(str(det["character"]))
        seen = (chars.get(char) or {}).get("seen") or None
        at, basis = (seen, None) if seen and (s_at is None or seen <= s_at) else (s_at, s_basis)
        cands.setdefault(char, []).append((at or 0, 0, "syndicator", v, at, basis))
    out: dict[str, dict] = {}
    for char, cs in cands.items():
        _, _, source, v, at, basis = max(cs, key=lambda c: (c[0], c[1]))
        out[char] = {"merchant_favor": v, "at": at, "at_basis": basis, "source": source}
    return out


def extract_favor(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind favor) per character each time its Merchant's Favor changes (favor_held)."""
    seen = state.setdefault("foreverdb", {})
    for char, d in sorted(favor_held(acct, chars).items()):
        if char not in chars:
            continue
        key = f"favor:{char}"
        if seen.get(key) == d["merchant_favor"]:
            continue
        seen[key] = d["merchant_favor"]
        at, basis = dated(d.get("at"), d.get("at_basis"))
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "favor", "char": char, "source": d["source"],
              "at_basis": basis, "source_id": f"{d['source']}:{key}:{d['merchant_favor']}:{iso(at)}",
              "_msg": f"{char}: {d['merchant_favor']} Merchant's Favor ({PVP_SOURCES[d['source']]})",
              "merchant_favor": d["merchant_favor"]}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


def extract_foreverdb(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind pvp) per character each time its PvP
    rank changes, from whichever of ForeverDB, Altoholic and Syndicator saved
    it last (pvp_ranks). The feed keeps ForeverDB's name, the first source;
    `source` says which addon. Only the roster; only FDB_KEYS."""
    seen = state.setdefault("foreverdb", {})
    for char, d in sorted(pvp_ranks(acct, chars).items()):
        if char not in chars:
            continue
        body = {k: v for k, v in d.items() if k not in ("at", "at_basis", "source")}
        # The rank, not who said it: the same rank from another addon is no news.
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        key = f"pvp:{char}"
        # What a partial snapshot can know: the rank and the honor. It is
        # news only when those moved, never for going quiet on the kills, so
        # a whole and a partial logout in turn send nothing.
        known = hashlib.sha1(json.dumps({k: v for k, v in body.items() if k not in FDB_LIFETIME}, sort_keys=True)
                             .encode()).hexdigest()[:12]
        if seen.get(key) == digest or (body.get("partial") and seen.get(f"pvp_known:{char}") == known):
            seen[f"pvp_known:{char}"] = known  # (a state file from before this had none)
            continue
        seen[key], seen[f"pvp_known:{char}"] = digest, known
        at, basis = dated(d.get("at"), d.get("at_basis"))
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "pvp", "char": char, "source": d["source"],
              "at_basis": basis, "source_id": f"{d['source']}:{key}:{digest}",
              "_msg": f"{char}: PvP rank {body['pvp_rank']} ({body['rank_from']}, {PVP_SOURCES[d['source']]})",
              **body}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


# ForeverDB's quest-kill pace (owner, 2026-11-28): how long a "kill N" quest
# objective takes, for planning quest time. Not kill speed: a sample holds the
# search for the next mob, respawns, taps and drinking (kill speed is the
# combat log's fights, wow-fight). Shippers of 0.13.5 sent it as kind
# kill_speed; the server reads both. Read from the addon's
# PlannerCalib.lua (0.77): ForeverDB_DB.planCalib[<character GUID>].bands
# ["<floor(level / 5)>"] holds, per band of five levels (7 = 35-39, 8 = 40-44),
# the last 9 samples (C.KEEP), oldest first, of each estimate; a sample is added
# only to the band of the level the character is at, so a band stops changing
# when he leaves it (band 7 vs band 8 is a before/after comparison):
#   kill    seconds per kill on a "kill N" objective (the time between two
#           progress ticks, still in the same area), clamped to 3-120
#   item    seconds per kill while farming a drop (seconds per item x drop chance)
#   object  seconds per object used or picked up
# Not read: run (yards a second, not a kill), ride, detour, other, the
# hearth spot, the pooled legacy lists, and obsChar's `pace` samples (the same
# samples again, per level) beyond its `lv`, the level the latest sample was
# made at. The character comes from the armory snapshot under the same GUID
# (name, surname; its level is the fallback); the GUID itself never leaves.
KS_FIELDS = ("kill", "item", "object")


def _samples(v) -> list:
    return [x for x in _lua_list(v) if isinstance(x, int | float) and not isinstance(x, bool) and 0 < x <= 120]


def extract_quest_kill_pace(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind quest_kill_pace) per character each time its
    planCalib samples or level change: `level`, `ks_bands` [[band, kill, item,
    object]] (the samples, oldest first). Dated by the file's own time, so the
    archive's versions replay as the series they were (backfill). Only the
    roster; only the samples above."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("planCalib"), dict)), None)
    if not db:
        return
    at, basis = dated(*observed(acct / "SavedVariables" / "ForeverDB.lua"))
    seen = state.setdefault("foreverdb_ks", {})
    armory = db.get("armory") if isinstance(db.get("armory"), dict) else {}
    obs_char = db.get("obsChar") if isinstance(db.get("obsChar"), dict) else {}
    for guid, calib in sorted(db["planCalib"].items(), key=lambda kv: str(kv[0])):
        snap = armory.get(guid)
        if not isinstance(calib, dict) or not isinstance(snap, dict) or not isinstance(snap.get("name"), str):
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        if char not in chars or not isinstance(calib.get("bands"), dict):
            continue
        bands = []
        for band, d in sorted(calib["bands"].items(), key=lambda kv: str(kv[0])):
            if not (isinstance(band, str) and band.isdigit() and len(band) <= 2 and isinstance(d, dict)):
                continue
            row = [_samples(d.get(k)) for k in KS_FIELDS]
            if any(row):
                bands.append([band, *row])
        if not bands:
            continue
        mine = obs_char.get(guid)
        pace = mine.get("pace") if isinstance(mine, dict) else None
        level = next((v for v in ((pace or {}).get("lv") if isinstance(pace, dict) else None, snap.get("level"))
                      if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 100), None)
        body = {"ks_bands": bands, **({"level": level} if level else {})}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        out.emit({"_time": iso(at), "feed": "wow-foreverdb", "kind": "quest_kill_pace", "char": char,
                  "at_basis": basis, "source_id": f"quest_kill_pace:{char}:{digest}", **body,
                  "_msg": f"{char}: quest-kill pace, {len(bands)} bands" + (f" at level {level}" if level else "")})


# TrainerMap.lua (0.55): ForeverDB_DB.trainerPrices.class[<CLASS>][<spell ID>]
# is the copper a class trainer's window asked for that spell, saved each time
# the window opens or updates, for every rank it lists (the ones the character
# can't train yet too). It is the game's own price as shown to the character
# who opened the window, its reputation discount included; the table is one
# per account and class, so two characters of a class share it. A hidden or
# zero cost is unknown, never free. Not read: `prof` (keyed by name and the
# window's status, no rank on this client), `learn` (profession totals by
# character), and the older `trainers` table (name and status, no spell id).
TRAINER_PRICES_MAX = 600  # spells of one class; the largest list has under 250


def extract_trainer_prices(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind trainer_prices) per roster character
    each time its class's price table changes: `price_class`, `prices`
    [[spell id, copper]]. Dated by the file's own time. Only the roster, only
    this account's own table, only spell ids and copper."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("trainerPrices"), dict)), None)
    by_class = (db or {}).get("trainerPrices", {}).get("class")
    if not isinstance(by_class, dict):
        return
    at, basis = dated(*observed(acct / "SavedVariables" / "ForeverDB.lua"))
    seen = state.setdefault("foreverdb_trainer_prices", {})
    for char, c in sorted(chars.items()):
        cls = str(c.get("class") or "").upper()
        table = by_class.get(cls)
        if not cls or not isinstance(table, dict):
            continue
        prices = sorted([int(k), v] for k, v in table.items()
                        if str(k).isdigit() and isinstance(v, int) and not isinstance(v, bool)
                        and 0 < int(k) < 10_000_000 and 0 < v < 100_000_000)[:TRAINER_PRICES_MAX]
        if not prices:
            continue
        body = {"price_class": cls, "prices": prices}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "trainer_prices", "char": char, "at_basis": basis,
              "source_id": f"trainer_prices:{char}:{digest}", **body,
              "_msg": f"{char}: {len(prices)} class trainer prices seen"}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


# ForeverDB's own records of what this player killed, looted and walked
# (owner, 2026-11-28): ForeverDB_DB.obs, the outbox of Observations.lua
# (contract v1): {id = <12 random characters, made once per account file>,
# seq = <last batch's number, only grows>, out = {[seq] = "<rec>^<rec>^..."},
# cap = 400 (the oldest batch goes past it)}. Records read, each confirmed in
# the addon's Observations.lua header (0.58+); every batch holds the counts
# since the last flush ("noted ... and forgotten": O.collect), so batches add up:
#   K:<creature>:<kills>        kills that gave the whole XP line, solo only
#   k:<creature>:<corpses>      corpses of it the player looted
#   d:<creature>:<item>:<n>     what dropped from those corpses (item count)
# Nothing else of the outbox is read (the quest, item-source, vendor, node,
# census and chat-adjacent records stay out; Relay.lua's `relay`, what other
# players' installs passed on, is another table and is never read). A batch
# goes once: state["foreverdb_obs"][<outbox id>] is the highest seq sent.
# ForeverDB_DB.quests[<quest>] gives the quest's spots: `gs` {i, m, x, y} where
# the game's own quest map drew the quest (i: the first unfinished objective,
# 0 when all were done) and `obs` {i, k, m, x, y, ...} where an objective
# advanced (QuestCapture.lua, QuestData.lua recordObjective); x and y are
# percent of the map with one decimal, m the uiMap id. Sent only when the
# quest's spots changed (state["foreverdb_qpos"][<quest>] = a short digest).
OBS_CHUNK = 400  # entries in one obs event
QPOS_PER_RUN = 300  # quest_pos events in one run; the rest waits for the next
OBS_MAX_ID = 2_000_000_000


def _fdb_int(v) -> int | None:
    return int(v) if isinstance(v, str) and v.isdigit() and len(v) <= 10 and int(v) <= OBS_MAX_ID else None


def decode_obs(batch: str) -> tuple[dict, dict, dict]:
    """(K kills, k looted corpses, d drops) of one outbox batch: {creature: n},
    {creature: n}, {(creature, item): n}. A record that isn't one of the three,
    or isn't whole numbers, is skipped."""
    kills: dict[int, int] = {}
    looted: dict[int, int] = {}
    drops: dict[tuple[int, int], int] = {}
    for rec in batch.split("^"):
        f = rec.split(":")
        if f[0] in ("K", "k") and len(f) == 3:
            npc, n = _fdb_int(f[1]), _fdb_int(f[2])
            if npc is not None and n:
                into = kills if f[0] == "K" else looted
                into[npc] = into.get(npc, 0) + n
        elif f[0] == "d" and len(f) == 4:
            npc, item, n = _fdb_int(f[1]), _fdb_int(f[2]), _fdb_int(f[3])
            if npc is not None and item is not None and n:
                drops[npc, item] = drops.get((npc, item), 0) + n
    return kills, looted, drops


def _spots(e: dict) -> list[list]:
    """[source, objective, map, x, y] for each spot of a quest record: source
    `g` the game's quest map, `o` where an objective advanced."""
    out = []
    for src, key in (("g", "gs"), ("o", "obs")):
        for s in _lua_list(e.get(key)):
            if not isinstance(s, dict):
                continue
            i, m, x, y = s.get("i"), s.get("m"), s.get("x"), s.get("y")
            if (isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= 10
                    and isinstance(m, int) and not isinstance(m, bool) and 0 <= m <= 100000
                    and all(isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 100 for v in (x, y))):
                out.append([src, i, m, round(float(x), 1), round(float(y), 1)])
    return out


# ForeverDB's talents and worn gear (owner, 2026-11-29: "Foreverdb in the
# shipper okay if optional"), for the player's own characters only:
# - ForeverDB_DB.talents[<GUID>] = {seen, class, level, build}: the addon's
#   talent capture (talentCapture), rewritten at each capture, so `seen` is
#   the newest time it read that build. `build` is "<layout>.<tree>-<tree>-
#   <tree>", one digit per talent in the client's order, the same digits as
#   WoWSims Exporter's string (checked on 32 saves of one account: the same
#   talents and ranks as the armory's nodes in every one).
# - ForeverDB_DB.armory[<GUID>]: the snapshot taken at login, level-up and
#   logout. Read: name and surname (whose character), time, level, its
#   talents' trees (points per tree) and nodes ([node, entry, rank, max]) to
#   check the build against, and gear {<inventory slot>: {link, ilvl}, or
#   false for an empty slot}: of a link, the item and enchant ids only.
# Nothing else of either record (guildRoster, guild, realm, pets, mounts,
# reps, stats...) and no other table (peerRoutes, relay, botDays, botCounts,
# knowers, the outbox's c, R, b) is read here. The file is only read: the
# addon's folder and the uploader's ack file are never written.
# The format moves under a fixed version (65 to 77 tables in five days, the
# record's `v` 1 throughout): each part is read only when its shape is the
# one below, never by its version number. A part whose shape differs sends
# nothing for itself and one <part>_format event (source "unread"); the
# first read after it sends one with source "ok". Coverage says which.
FDB_PARTS = ("talents", "gear")
FDB_BUILD = re.compile(r"^([0-9a-z]{1,16})\.([0-9]*(?:-[0-9]*){0,2})$")
FDB_LINK = re.compile(r"\|Hitem:(\d+):(\d*):")


def _int_in(v, lo: int, hi: int) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def _fdb_talents(cap, snap: dict) -> tuple[dict | None, str | None]:
    """(the talents part, None) from a talent capture, checked against the
    armory snapshot's nodes and trees when the snapshot holds the same
    build; (None, why) when the shape is not this reader's; (None, None)
    when there is nothing to read."""
    if cap is None:
        return None, None
    if not isinstance(cap, dict):
        return None, "capture"
    m = FDB_BUILD.match(cap.get("build")) if isinstance(cap.get("build"), str) else None
    seen = cap.get("seen")
    level = _int_in(cap.get("level"), 1, 100)
    cls = cap.get("class") if isinstance(cap.get("class"), str) and cap["class"].isalpha() else None
    if not m or not isinstance(seen, (int, float)) or isinstance(seen, bool) or seen < 1e9 or not level or not cls:
        return None, "capture"
    segs = m.group(2).split("-")
    per_tree = [sum(int(c) for c in seg) for seg in segs]
    tal = snap.get("talents")
    if isinstance(tal, dict) and tal.get("code") == cap["build"]:
        nodes = _lua_list(tal.get("nodes"))
        rows = [_lua_list(n) for n in nodes]
        if not nodes or any(len(r) != 4 or any(_int_in(x, 0, 10**7) is None for x in r) or r[2] > r[3] for r in rows):
            return None, "nodes"
        if sum(r[2] for r in rows) != sum(per_tree):
            return None, "nodes"
        tree = next(iter(_lua_list(tal.get("trees"))), None)
        groups = _lua_list(tree.get("groups")) if isinstance(tree, dict) else []
        spent = [_int_in(g.get("spent", 0), 0, 100) if isinstance(g, dict) else None for g in groups]
        if not groups or None in spent or len(segs) > len(groups) \
                or per_tree + [0] * (len(groups) - len(segs)) != spent:
            return None, "trees"
    return {"talents": m.group(2), "layout": m.group(1), "class": cls.upper(), "level": level, "at": float(seen)}, None


def _fdb_gear(snap: dict) -> tuple[dict | None, str | None]:
    """(the worn items part, None) from the armory snapshot: [[slot, item,
    enchant, ilvl, link details]]; (None, why) when the shape is not this reader's. A
    partial snapshot (_fdb_partial) gives its items, right on every real
    one checked, but no level: `partial` says why."""
    gear, at = snap.get("gear"), snap.get("time")
    if gear is None:
        return None, None
    if not isinstance(gear, dict) or not isinstance(at, (int, float)) or isinstance(at, bool) or at < 1e9:
        return None, "gear"
    items = []
    for slot, it in sorted(gear.items(), key=lambda kv: str(kv[0])):
        if it in (False, None) and _int_in(slot, 1, 19) is not None:
            continue  # the addon's mark for an empty slot
        m = FDB_LINK.search(it.get("link")) if isinstance(it, dict) and isinstance(it.get("link"), str) else None
        if _int_in(slot, 1, 19) is None or not m or (it.get("ilvl") is not None and _int_in(it["ilvl"], 0, 1000) is None):
            return None, "gear"
        link = it["link"]
        details = link_bonuses(link)
        if nm := _LINK_NAME.search(link):
            details["name"] = nm.group(1)
        items.append([slot, int(m.group(1)), int(m.group(2)) if m.group(2) else None, it.get("ilvl"), details])
    if not items:
        return None, None
    items.sort()
    partial = _fdb_partial(snap)
    return {"items": items, "level": None if partial else _int_in(snap.get("level"), 1, 100), "partial": partial,
            "at": float(at)}, None


def foreverdb_armory(acct: Path, chars: dict[str, dict]) -> tuple[dict[str, dict], str | None, int | None]:
    """({char: {part: (body, why)}}, addon version, record version) for the
    roster's characters, from the newest readable copy of ForeverDB.lua
    (the file, else the client's .bak). A character absent from the roster
    is never read."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("armory"), dict)), None)
    if not db:
        return {}, None, None
    caps = db.get("talents") if isinstance(db.get("talents"), dict) else {}
    version = db.get("addonVersion") if isinstance(db.get("addonVersion"), str) else None
    out: dict[str, dict] = {}
    rec_v = None
    for guid, snap in sorted(db["armory"].items(), key=lambda kv: str(kv[0])):
        if not isinstance(snap, dict) or not isinstance(snap.get("name"), str):
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        if char not in chars:
            continue
        rec_v = _int_in(snap.get("v"), 0, 10**6)
        out[char] = {"talents": _fdb_talents(caps.get(guid), snap), "gear": _fdb_gear(snap)}
    return out, version, rec_v


def extract_foreverdb_armory(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind talents, kind gear) per own character
    each time that part's content changes, dated by ForeverDB's own time
    (the capture's `seen`, the snapshot's `time`); the same content is never
    sent twice. A part this reader can't read sends one <part>_format event
    (source "unread", the run's time) and nothing else; reading it again
    later sends one with source "ok". Optional: no ForeverDB, no event."""
    got, version, rec_v = foreverdb_armory(acct, chars)
    seen = state.setdefault("foreverdb_armory", {})
    for char, parts in sorted(got.items()):
        for part in FDB_PARTS:
            body, why = parts[part]
            if body is None and why is None:
                continue
            fmt_key, fmt = f"{part}_format:{char}", "unread" if why else "ok"
            if seen.get(fmt_key, "ok") != fmt:
                seen[fmt_key] = fmt
                at, basis = dated(None)
                out.emit({"_time": iso(at), "feed": "wow-foreverdb", "kind": f"{part}_format", "char": char,
                          "source": fmt, "at_basis": basis, "addon_version": version, "fdb_v": rec_v, "why": why,
                          "source_id": f"foreverdb:{part}_format:{char}:{int(at)}",
                          "_msg": f"{char}: ForeverDB's {part} " + (f"could not be read ({why})" if why
                                                                     else "read again")})
            if body is None:
                continue
            content = {k: v for k, v in body.items() if k not in ("at", "level", "partial")}
            digest = hashlib.sha1(json.dumps(content, sort_keys=True).encode()).hexdigest()[:12]
            if seen.get(f"{part}:{char}") == digest:
                continue
            seen[f"{part}:{char}"] = digest
            ev = {"_time": iso(body["at"]), "feed": "wow-foreverdb", "kind": part, "char": char,
                  "source": "foreverdb", "addon_version": version, "fdb_v": rec_v,
                  "source_id": f"foreverdb:{part}:{char}:{int(body['at'])}",
                  "_msg": f"{char}: ForeverDB {part}", **{k: v for k, v in body.items() if k != "at"}}
            out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


def extract_foreverdb_own(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """wow-foreverdb events from ForeverDB's own records, for the account (no
    `char`: the outbox and the quest table are the account's):
    - kind obs: the K, k and d records of the batches not sent yet, summed
      (obs_kills, obs_looted: [[creature, n]]; obs_drops: [[creature, item, n]];
      obs_from and obs_to the seqs they cover), in chunks of OBS_CHUNK entries.
      obs_box: the hash of the outbox id; obs_numbered, obs_read: the
      outbox's running totals since this shipper started counting (from
      the first batch it saw: earlier ones are no loss), the batches
      numbered after the cursor and those read; obs_since: when that count
      started (a lost state file starts a new one). A batch numbered but
      never read left the outbox before a save: its kills and drops never
      reach us (the server's ForeverDB coverage says so). Every part of a run
      carries the same totals, so the server takes the largest per outbox:
      parts and a line stored twice count once.
      `source_id` is obs:<hash of the outbox id>:<last seq>:<part>.
    - kind quest_pos: one event per quest whose spots changed (`quest_id`,
      `spots`: [[source, objective, map, x, y]]), at most QPOS_PER_RUN a run."""
    db = next((d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")
               if isinstance(d.get("ForeverDB_DB"), dict)), None)
    if not db:
        return
    now = time.time()
    ob = db.get("obs")
    if isinstance(ob, dict) and isinstance(ob.get("id"), str) and isinstance(ob.get("out"), dict):
        oid = ob["id"]
        sent = state.setdefault("foreverdb_obs", {})
        top = sent.get(oid, 0)
        seqs = sorted(s for s in ob["out"] if isinstance(s, int) and not isinstance(s, bool) and s > top
                      and isinstance(ob["out"][s], str))
        kills: dict[int, int] = {}
        looted: dict[int, int] = {}
        drops: dict[tuple[int, int], int] = {}
        for s in seqs:
            k, c, d = decode_obs(ob["out"][s])
            for into, got in ((kills, k), (looted, c), (drops, d)):
                for key, n in got.items():
                    into[key] = into.get(key, 0) + n
        if seqs:
            sent[oid] = seqs[-1]
            counts = state.setdefault("foreverdb_obs_count", {})
            # A count starts at the first batch this shipper sees: those
            # numbered before (before it was installed, or before a lost
            # state file) left unseen, not lost. Each count carries the time
            # it started (obs_since): the server sums counts, never mixes them.
            if oid not in counts:
                counts[oid] = [0, 0, int(now)]
                top = max(top, seqs[0] - 1)
            numbered, read, since = (counts[oid] + [0])[:3]
            numbered, read = numbered + seqs[-1] - top, read + len(seqs)
            counts[oid] = [numbered, read, since]
            tag = hashlib.sha1(oid.encode()).hexdigest()[:10]
            rows = ([("obs_kills", [[a, n] for a, n in sorted(kills.items())])]
                    + [("obs_looted", [[a, n] for a, n in sorted(looted.items())])]
                    + [("obs_drops", [[a, b, n] for (a, b), n in sorted(drops.items())])])
            entries = [(key, e) for key, lst in rows for e in lst]
            for part, at in enumerate(range(0, len(entries), OBS_CHUNK)):
                body: dict[str, list] = {}
                for key, e in entries[at:at + OBS_CHUNK]:
                    body.setdefault(key, []).append(e)
                out.emit({"_time": iso(now), "feed": "wow-foreverdb", "kind": "obs",
                          "source_id": f"obs:{tag}:{seqs[-1]}:{part}", "obs_from": seqs[0], "obs_to": seqs[-1],
                          "obs_box": tag, "obs_numbered": numbered, "obs_read": read, "obs_since": since,
                          "_msg": f"ForeverDB records {seqs[0]}-{seqs[-1]}: {len(kills)} kills, {len(drops)} drops",
                          **body})
    quests = db.get("quests")
    if isinstance(quests, dict):
        seen = state.setdefault("foreverdb_qpos", {})
        sent_n = 0
        for qid in sorted(q for q in quests if isinstance(q, int) and not isinstance(q, bool) and 0 < q <= OBS_MAX_ID):
            e = quests[qid]
            spots = _spots(e) if isinstance(e, dict) else []
            if not spots:
                continue
            digest = hashlib.sha1(json.dumps(spots).encode()).hexdigest()[:8]
            if seen.get(str(qid)) == digest:
                continue
            if sent_n >= QPOS_PER_RUN:
                break
            seen[str(qid)] = digest
            sent_n += 1
            out.emit({"_time": iso(now), "feed": "wow-foreverdb", "kind": "quest_pos", "quest_id": qid,
                      "spots": spots, "source_id": f"quest_pos:{qid}:{digest}",
                      "_msg": f"ForeverDB quest {qid}: {len(spots)} spots"})
