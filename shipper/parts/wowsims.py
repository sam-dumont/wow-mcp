from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .common import log
from .events import Out, char_of, iso
from .lua import read_sv_versions

# Altoholic's DataStore_Talents (bundled in Altoholic_Forever, Thaoky,
# version 2026.10.14 as installed), read from its source:
# - Forever (interface 16001) loads DataStore_Talents.toc ("## Interface:
#   120105, 16001"), whose files are Enum, DataStore_Talents.lua and
#   API/Specialization, Covenant, StatPriorities, Glyphs: not
#   API/TalentTrees.lua (only the Vanilla and TBC tocs list it).
#   AddonFactory/Core/Tools.lua:146-148 sets isForever for 16000-19999.
# - DataStore_Talents.lua:355-415 registers no scan at all on any client
#   (its ScanTalents_* functions and their events are commented out), so
#   DataStore_Talents_Characters holds no trees or ranks; on Forever it
#   only gets Glyphs (API/Glyphs.lua).
# - API/Specialization.lua:4 keeps the file on Forever; :194-202 scans at
#   PLAYER_ENTERING_WORLD, PLAYER_ALIVE and CHARACTER_POINTS_CHANGED;
#   :30-42 stores DataStore_Talents_Specializations[character id] = spec
#   index (bits 0-2) + role id << 3 + name id << 5, the names and roles in
#   DataStore_Talents_SpecializationInfos.Names/Roles = {List, Set, Count}
#   (decoded as :83-88 does). The id is DataStore_CharacterIDs.Set[key]
#   (characterIdTables; DataStore.lua:71-75 assigns the id), as for Characters_Info.
# On Forever 1.60.1 the spec it reads is the class itself ("Priest",
# "Hunter" in the account's own file, 2026-11-18): C_SpecializationInfo
# knows one spec named after the class with no points. So Altoholic gives
# no talents and no real spec here, and the shipper doesn't read
# DataStore_Talents: the card's talents come from Battle.net (the exporter).


# ---------------------------------------------------------------------------
# WoWSims Exporter (optional): talents, account SavedVariables
# ---------------------------------------------------------------------------

# Read from wowsims/exporter's source (MIT, 2026-11-14) and the shape of a
# real file (v3.2.11, Forever, 2026-11-20):
# - WowSimsExporter.lua: "## SavedVariables: WSEDB", an AceDB: WSEDB =
#   {global, profileKeys, profiles = {<profile> = {savedCharacters = {[i] =
#   entry}}}}. `global` holds other players' data (inspectHistory, groupSync):
#   never read, only profiles.*.savedCharacters.
# - SavedDataManager.lua SaveCharacterData: one entry per character, the
#   latest save only ({name = UnitName-GetRealmName, data = JSON string,
#   timestamp, dateString}); auto-save is on by default, 1 s after a talent
#   change, at every level on Forever (Flavors/Forever/Flavor.lua).
# - ExportStructures/Character.lua: data = {class, level, spec, talents,
#   version, ...}; newer versions add name ("Firstname Surname") and realm.
#   talents is the sim's string, one digit per talent, "-" between trees
#   (Flavors/Forever/Talents.lua; the server reads it, wow_forever_coach.wowsims).
# The file holds no history: each change is one wow-talents event.
WSE_TALENTS = re.compile(r"^[0-9]{0,40}(-[0-9]{0,40}){0,2}$")


def wowsims_saves(acct: Path) -> list[dict]:
    """Every saved build in the account's WowSimsExporter.lua (and its .bak):
    [{entry_name, name, timestamp, talents, level, class, spec, version}],
    from profiles.*.savedCharacters only."""
    return [x for db in read_sv_versions(acct / "SavedVariables" / "WowSimsExporter.lua") for x in wse_saves_of(db)]


def wse_saves_of(db: dict) -> list[dict]:
    """One version of the file: its profiles.*.savedCharacters, read."""
    out = []
    profiles = (db.get("WSEDB") or {}).get("profiles") if isinstance(db.get("WSEDB"), dict) else None
    for prof in (profiles.values() if isinstance(profiles, dict) else []):
        saved = prof.get("savedCharacters") if isinstance(prof, dict) else None
        for e in (saved.values() if isinstance(saved, dict) else saved or []):
            if not isinstance(e, dict) or not isinstance(e.get("data"), str):
                continue
            try:
                d = json.loads(e["data"])
            except ValueError:
                continue
            if not isinstance(d, dict) or not isinstance(d.get("talents"), str) \
                    or not WSE_TALENTS.match(d["talents"]) or not isinstance(e.get("timestamp"), (int, float)):
                continue
            out.append({"entry_name": e.get("name") if isinstance(e.get("name"), str) else None,
                        "name": d.get("name") if isinstance(d.get("name"), str) else None,
                        "timestamp": float(e["timestamp"]), "talents": d["talents"],
                        "level": d.get("level") if isinstance(d.get("level"), int) else None,
                        "class": d.get("class") if isinstance(d.get("class"), str) else None,
                        "spec": d.get("spec") if isinstance(d.get("spec"), str) else None,
                        "version": d.get("version") if isinstance(d.get("version"), str) else None})
    return out


def wowsims_counts(acct: Path, chars: dict[str, dict]) -> dict[str, int]:
    """--talents-check: what the shipper would do with the account's file, as
    counts only (no name, no build): entries in profiles.*.savedCharacters,
    the ones it can read, the ones it matches to one character."""
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "WowSimsExporter.lua")), None) or {}
    w = db.get("WSEDB") if isinstance(db.get("WSEDB"), dict) else {}
    profiles = w.get("profiles") if isinstance(w.get("profiles"), dict) else {}
    entries = sum(len(p["savedCharacters"]) for p in profiles.values()
                  if isinstance(p, dict) and isinstance(p.get("savedCharacters"), (dict, list)))
    newest = wse_saves_of(db)  # the file only, not the client's .bak copy
    matched = sum(wowsims_char(s, chars) is not None for s in newest)
    return {"file": int(bool(db)), "profiles": len(profiles), "entries": entries, "readable": len(newest),
            "with a full name": sum(bool(s["name"]) for s in newest), "matched": matched,
            "not matched": len(newest) - matched, "characters on this account": len(chars)}


def wowsims_char(save: dict, chars: dict[str, dict]) -> str | None:
    """The roster character a save is: its "Firstname Surname" when the addon
    wrote one, else the entry's "Firstname-Realm" when exactly one character
    of the account has that first name and class. None otherwise (never a
    guess)."""
    if save["name"]:
        c = char_of(save["name"])
        return c if c in chars else None
    first = (save["entry_name"] or "").split("-")[0].strip()
    if not first:
        return None
    hits = [c for c, v in chars.items() if c.split("-")[0] == first
            and (not save["class"] or not v.get("class") or str(v["class"]).lower() == save["class"])]
    return hits[0] if len(hits) == 1 else None


def extract_talents(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-talents event each time a character's saved build (talents and
    level) changes: an unchanged file sends nothing."""
    sent = state.setdefault("talents", {})
    unmatched = 0
    for sv in sorted(wowsims_saves(acct), key=lambda s: s["timestamp"]):
        char = wowsims_char(sv, chars)
        if char is None:
            unmatched += 1
            continue
        digest = hashlib.sha1(json.dumps([sv["talents"], sv["level"]]).encode()).hexdigest()[:12]
        last = sent.get(char) or {"d": None, "t": 0}
        # Never back in time: the client's .bak (the save before the current
        # one) is read every run, sent once at most.
        if sv["timestamp"] <= last["t"]:
            continue
        sent[char] = {"d": digest, "t": sv["timestamp"]}
        if last["d"] == digest:  # saved again, same build (a gear change)
            continue
        out.emit({"_time": iso(sv["timestamp"]), "feed": "wow-talents", "char": char, "source": "wowsims",
                  "source_id": f"talents:{char}:{digest}:{int(sv['timestamp'])}",
                  "_msg": f"{char}: talents {sv['talents'] or '(none)'}"
                          + (f" at level {sv['level']}" if sv["level"] else "") + " (WowSims)",
                  "talents": sv["talents"] or "0", "level": sv["level"], "class": sv["class"], "spec": sv["spec"],
                  "addon_version": sv["version"]})
    if unmatched:
        log(f"talents: {unmatched} WowSims saves matched no character of this account")
