from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .altoholic import _by_id
from .events import Out, char_of, dated, iso, observed
from .lua import read_sv_versions

# ---------------------------------------------------------------------------
# Completed quests (optional): Questie and Altoholic's DataStore_Quests
# ---------------------------------------------------------------------------

# The Recorder only sees the quests handed in while it runs, so a quest done
# before Polestar was installed read as not done (owner, 2026-11-19: Bazil
# Thredd "blocked" by The Unsent Letter, handed in long before). The game
# keeps the whole set (C_QuestLog.GetAllCompletedQuestIDs); two addons the
# kit already lists save it at every login. Polestar saves nothing of it:
# its completed set lives in memory only (Quests/QuestDB.lua
# client.CompletedSet, Polestar v0.4.1). Syndicator and Auctionator save
# no quests either. wow_forever_coach.quests joins these sets
# with the Recorder's hand-ins and what the quest chains imply.
#
# Questie (12.11.0 as installed): QuestieQuest:Initialize and every quest
# log reset set Questie.db.char.complete = GetQuestsCompleted(), saved by
# AceDB in the account's Questie.lua as QuestieConfig.char[<key>].complete
# = {[questID] = true}. The key is "First Surname" on Forever (AceDB-3.0.lua
# :275, Questie's own copy), "Name - Realm" elsewhere. Exact, but only as
# fresh as the last login Questie ran.
#
# DataStore_Quests (2026.10.14; Forever loads DataStore_Quests.toc,
# "## Interface: 120105, 16001"): API/History.lua refreshes
# DataStore_Quests_History[id].Quests from C_QuestLog.GetAllCompletedQuestIDs
# 5 s after each login (option AutoUpdateHistory, on by default; wiped and
# rebuilt) and sets a bit at each hand-in. 64 quests per Lua number:
# Quests[ceil(q / 64)] bit q % 64 (bit 0 of slot k is quest 64k), set by
# adding 2^bit to a double (LibBit64), and the client writes the number
# with 16 significant digits. A double holds 53 bits, so in a slot whose
# high bits are set the low ones are rounded away, and the 16 digits blur
# them further: decoded naively, the owner's file (2026-11-19) gave 366
# quests for the 323 the game counted. Only the bits that no rounding can
# have touched are read (_ds_bits); the others are left unknown, never
# guessed. Size is the game's own count. With AutoUpdateHistory off the
# number is reloaded and rewritten at every login, its error grows without
# bound, and the file isn't read.


def questie_completed(acct: Path) -> dict[str, list[int]]:
    """char -> the quests Questie's last login with it found completed."""
    out: dict[str, list[int]] = {}
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "Questie.lua")), None) or {}
    for key, c in (((db.get("QuestieConfig") or {}).get("char")) or {}).items():
        done = c.get("complete") if isinstance(c, dict) else None
        if not isinstance(done, dict) or not done:
            continue
        ids = sorted(q for q, v in done.items() if isinstance(q, int) and q > 0 and v is True)
        if ids:
            out[char_of(str(key).split(" - ")[0])] = ids
    return out


def _ds_bits(v) -> tuple[set[int], set[int]]:
    """(the set bits of one DataStore_Quests_History number that no
    rounding can have changed, the bits it can't tell). The number read back differs
    from the exact bit field by the 16-digit print (half a unit in the
    16th digit), the read itself (half a ulp) and the additions that
    built it (half a ulp each, 64 at most); a bit is known when every
    integer within that distance agrees on it."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v < 0 or v >= 2.0 ** 64:
        return set(), set(range(64))
    x = int(v)
    err = 0
    if x >= 2 ** 53:
        ulp = 1 << (x.bit_length() - 53)
        err += ulp // 2 + 32 * ulp
    if x >= 10 ** 16:
        err += 5 * 10 ** (len(str(x)) - 17)
    err += 1 if err else 0
    lo, hi = max(0, x - err), x + err
    known = {b for b in range(64) if lo >> b == hi >> b}
    return {b for b in known if lo >> b & 1}, set(range(64)) - known


def datastore_completed(acct: Path) -> dict[str, dict]:
    """char -> {quest_ids, size, unknown, at} from DataStore_Quests_History:
    the quests its last refresh found completed, as far as the numbers can
    be trusted (_ds_bits), the game's own count, and when."""
    sv = acct / "SavedVariables"
    db = next(iter(read_sv_versions(sv / "DataStore_Quests.lua")), None) or {}
    opts = db.get("DataStore_Quests_Options")
    if isinstance(opts, dict) and opts.get("AutoUpdateHistory") is False:
        return {}
    names: dict[int, str] = {}
    for d in read_sv_versions(sv / "DataStore.lua"):
        ids = (d.get("DataStore_CharacterIDs") or {}).get("Set")
        for key, i in (ids.items() if isinstance(ids, dict) else ()):
            if isinstance(i, int):
                names.setdefault(i, str(key).rsplit(".", 1)[-1])
    for d in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(d.get("DataStore_Characters_Info")).items():
            if isinstance(c, dict) and c.get("name"):
                names[i] = str(c["name"])
    out: dict[str, dict] = {}
    for i, h in _by_id(db.get("DataStore_Quests_History")).items():
        if not isinstance(h, dict) or not names.get(i):
            continue
        done, unknown = set(), 0
        for slot, v in _by_id(h.get("Quests")).items():
            bits, unk = _ds_bits(v)
            unknown += len(unk)
            done |= {64 * (slot - 1) + b if b else 64 * slot for b in bits}
        if done:
            out[char_of(names[i])] = {
                "quest_ids": sorted(done), "unknown": unknown,
                "size": h.get("Size") if isinstance(h.get("Size"), int) else None,
                "at": float(h["LastUpdate"]) if isinstance(h.get("LastUpdate"), (int, float)) else None}
    return out


def extract_quests(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-quests event (kind=completed) per character and source each
    time the set of quests that source says are completed changes."""
    seen = state.setdefault("quests", {})
    snaps: list[tuple[str, str, dict]] = []
    q_at, q_basis = observed(acct / "SavedVariables" / "Questie.lua")
    for char, ids in questie_completed(acct).items():
        snaps.append((char, "questie", {"quest_ids": ids, "at": q_at, "at_basis": q_basis}))
    d_at, d_basis = observed(acct / "SavedVariables" / "DataStore_Quests.lua")
    for char, d in datastore_completed(acct).items():
        # LastUpdate is in the file's content: exact, whatever the rebuild.
        snaps.append((char, "altoholic", {**d, "at": d["at"] or d_at, "at_basis": None if d["at"] else d_basis}))
    for char, source, d in snaps:
        if char not in chars:
            continue
        ids = d["quest_ids"]
        digest = hashlib.sha1(json.dumps(ids).encode()).hexdigest()[:12]
        key = f"{char}:{source}"
        if seen.get(key) == digest:
            continue
        seen[key] = digest
        extra = {k: d[k] for k in ("size", "unknown") if d.get(k) is not None}
        at, basis = dated(d["at"] or None, d.get("at_basis"))
        out.emit({"_time": iso(at), "feed": "wow-quests", "kind": "completed", "char": char,
                  "source": source, "source_id": f"quests:{key}:{digest}",
                  "_msg": f"{char}: {len(ids)} quests completed ({source})", "quest_ids": ids, "n": len(ids),
                  "at_basis": basis, **extra})
