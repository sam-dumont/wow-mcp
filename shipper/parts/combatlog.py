from __future__ import annotations

import csv
import hashlib
import os
import re
import struct
import unicodedata
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from . import common
from .events import Out, iso, valid_char

# ---------------------------------------------------------------------------
# Combat logs
# ---------------------------------------------------------------------------

# "11/17/2026 15:14:03.1200-5  SPELL_DAMAGE,..." (the year and the UTC offset
# are in newer clients only).
CL_LINE = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))? (\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?([+-]\d{1,4})?\s+([A-Z0-9_]+)(?:,(.*))?$")
CL_GUID = re.compile(r"^(?:[A-Za-z]+-\d|0000000000000000$)")
AFFIL_MINE, AFFIL_GROUP = 0x1, 0x2 | 0x4
TYPE_PLAYER = 0x400
TYPE_PET = 0x1000
# Permanent warlock summons on Forever. A summon names its owner directly,
# even on clients that mark its destination as a Creature rather than a Pet.
DEMON_NPCS = frozenset({416, 417, 1860, 1863, 185317})
CL_PET_GUID = re.compile(r"(Pet|Creature)-\d+-\d+-\d+-\d+-(\d{1,10})-[0-9a-fA-F]+")
CREATURE_CACHE_MAX = 16 * 1024 * 1024
COMPANION_TAIL = 256 * 1024
PLAYER_BUCKET_S = 600
# PLAYER_READER is the sightings reader's rev, kept per log (state "seen"),
# as FIGHT_READER is the fights'. A log read up to some offset by an older
# one is read once more from its start for its sightings alone (cl_reseen:
# from Logs/, else from its kept copy), by itself.
# 1: a shipper up to 0.13.5 cut every name at its first hyphen ("First" for
# "First-Surname-Realm-Region") and filed the rows under the character's
# first name; and up to 0.13.7 a player had one sighting per 10 minutes
# whatever the context, so a groupmate first seen as a stranger in those 10
# minutes was never sent as grouped (the owner's log, 30 Nov 2026: 73
# party-flagged lines of one player, no grouped row).
# 2: whole names, and a groupmate is grouped whatever else was seen (cl_sightings).
PLAYER_READER = 2
# What the combat log sends (security review H1, and the owner on 2026-11-29:
# "what we need is the useful data so raw is not necessary"): the player's
# fights (wow-fight), the sightings of other players (wow-player,
# PLAYER_KEYS), the companions, and one line per log file and run saying what
# was read (wow-combatlog, CL_RUN_KEYS). Never a line of the log: a shipper
# up to 0.13.5 sent one event per line (wow_forever_coach/otherplayers.py still
# screens those). tests/test_otherplayers.py keeps the two copies equal.
CL_RUN_KEYS = frozenset({"kind", "log", "first", "last", "lines", "unread", "version", "advanced"})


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


def cl_sightings(cols: list[str], t: float, char: str | None, zone: str | None, our_chars: set[str],
                 realm: str | None, seen: dict, out, sent=()) -> None:
    """The other players a line names, as wow-player events: one per player
    and PLAYER_BUCKET_S, under the id player:combatlog:<char>:<player>:
    <bucket>, with the context of the first line that names them there
    (`grouped` for a party or raid member, else `combat`). A player first
    seen as a stranger and grouped with inside the same bucket gets a second
    event, the id + ":grouped": a person grouped with is grouped. `seen`:
    the ids taken so far ({id: bucket}); `sent`: ids not to send again."""
    if not cl_standard(cols):
        return
    for guid, name, flags in ((cols[0], cols[1], cols[2]), (cols[4], cols[5], cols[6])):
        if not guid.startswith("Player-"):
            continue
        try:
            fl = int(flags, 16)
        except ValueError:
            continue
        player = cl_player(name, our_chars, realm)[0]
        if fl & AFFIL_MINE or player is None or player in our_chars:
            continue  # ours, or a name that can't be told from its realm
        bucket = int(t // PLAYER_BUCKET_S * PLAYER_BUCKET_S)
        sid = f"player:combatlog:{char or ''}:{player}:{bucket}"
        ctx = "grouped" if fl & AFFIL_GROUP else "combat"
        if ctx == "grouped":
            mark = sid + ":grouped"
            if mark in seen:
                continue
            seen[mark] = bucket
            if sid in seen:
                sid = mark  # the bucket's own event said "combat"
            else:
                seen[sid] = bucket
        elif sid in seen:
            continue
        else:
            seen[sid] = bucket
        if sid in sent:
            continue
        out.emit({"_time": iso(t), "feed": "wow-player", "char": char, "source_id": sid,
                  "_msg": f"{ctx} {player}" + (f" in {zone}" if zone else ""),
                  "player": player, "context": ctx, "source": "combatlog", "zone": zone})


def cl_time(m: re.Match) -> float:
    mon, day, year, hh, mi, ss, frac, tz = m.group(1, 2, 3, 4, 5, 6, 7, 8)
    now = datetime.now()
    y = int(year) if year else now.year
    secs = int(ss) + (float("0." + frac) if frac else 0.0)
    naive = datetime(y, int(mon), int(day), int(hh), int(mi), 0)
    if not year and naive > now + timedelta(days=1):
        naive = naive.replace(year=y - 1)  # a December log read in January
    if tz:
        sign = -1 if tz[0] == "-" else 1
        digits = tz[1:]
        off_min = int(digits) * 60 if len(digits) <= 2 else int(digits[:-2]) * 60 + int(digits[-2:])
        return naive.replace(tzinfo=timezone(timedelta(minutes=sign * off_min))).timestamp() + secs
    return naive.astimezone().timestamp() + secs  # the Mac's local time, DST included


def cl_owner(cols: list[str]) -> str | None:
    """The name of the player the client flags as its own (never its pet),
    as the log writes it: cl_player gives its key."""
    if cl_standard(cols):
        for guid, name, flags in (cols[:3], cols[4:7]):
            if guid.startswith("Player-") and re.fullmatch("0x[0-9a-fA-F]+", flags):
                own = AFFIL_MINE | TYPE_PLAYER
                if int(flags, 16) & own == own:
                    return name
    return None


def cl_companion(event: str, cols: list[str], owner: str | None, t: float, fs: dict, state: dict) -> None:
    """Keep the latest owned combat pet per character. The combat log feed
    can fall back to a folder name. A companion needs a player flagged MINE
    in this session, even on a one-character install."""
    if event == "COMBAT_LOG_VERSION":
        fs.pop("pet_owner", None)
    if owner:
        fs["pet_owner"] = owner if owner != "nil" and valid_char(owner) else None
    char = fs.get("pet_owner")
    if not char or not cl_standard(cols):
        return
    kind = state.get("cl_classes", {}).get(char)
    for index in (0, 4):
        match = CL_PET_GUID.fullmatch(cols[index])
        if not match:
            continue
        npc = int(match[2])
        if npc > 0x7fffffff:
            continue
        if (event == "SPELL_SUMMON" and index == 4 and npc in DEMON_NPCS and owner == char
                and cols[0].startswith("Player-") and kind in (None, "warlock")):
            # cl_owner confirmed the source: the destination is a creature.
            kind = "warlock"
        elif (kind not in ("hunter", "warlock") or match[1] != "Pet"
              or not re.fullmatch("0x[0-9a-fA-F]+", cols[index + 2])
              or int(cols[index + 2], 16) & (AFFIL_MINE | TYPE_PET) != (AFFIL_MINE | TYPE_PET)):
            continue
        seq = fs.get("pet_seq", 0) + 1 if fs.get("pet_tick") == t else 0
        fs.update(pet_tick=t, pet_seq=seq)
        latest = state.setdefault("cl_companions", {})
        previous = latest.get(char, {})
        if previous and [t, seq] <= previous["order"]:
            return  # a rolled or replayed log can contain older sightings
        if previous.get("npc") != npc or previous.get("kind") != kind:
            # WoW can log a swap at the same instant as the old pet's last
            # action. Keep file order on the wire, without changing the time
            # of a later cache correction to this same observation.
            at_us = max(round(t * 1_000_000), previous.get("at_us", 0) + 1)
            latest[char] = {"kind": kind, "npc": npc, "at_us": at_us}
        latest[char]["order"] = [t, seq]
        return


def creature_display(payload: bytes) -> int:
    """The one possible display in a known creature query response. A GUID
    identifies a species, so a list of multiple skins can't identify this pet."""
    if len(payload) < 15 or payload[5:15] != bytes(10) or payload[4] < 2:
        return 0
    start = 15 + payload[4]
    if start + 46 > len(payload) or payload.find(b"\0", 15, start) != start - 1:
        return 0
    count, total, display, scale, weight = struct.unpack_from("<IfIff", payload, start + 26)
    # Some single-model species have no selection weight. A weight chooses
    # between models; there is still only one listed display in this case.
    if count != 1 or not (0 <= total == weight < float("inf") and 0 < scale < float("inf")):
        return 0
    return display if 0 < display <= 0x7fffffff else 0


def creature_displays(data: bytes, wanted: set[int]) -> dict[int, int]:
    """BOMW layout 688/4, observed on Forever 71139. Skip unknown headers, incomplete files
    and conflicting duplicate rows; only the requested numeric IDs leave here."""
    if (len(data) < 24 or data[:4] != b"BOMW" or struct.unpack_from("<I", data, 4)[0] < 71139
            or not re.fullmatch(rb"[A-Z]{2}[a-z]{2}", data[8:12])
            or data[12:24] != struct.pack("<III", 688, 4, 0)):
        return {}
    found = {}
    offset = 24
    while offset + 8 <= len(data):
        npc, size = struct.unpack_from("<II", data, offset)
        offset += 8
        if not npc and not size and offset == len(data):
            return found
        if not npc or not size or size > len(data) - offset:
            return {}
        if npc in wanted:
            display = creature_display(data[offset:offset + size])
            found[npc] = display if found.get(npc, display) == display else 0
        offset += size
    return found if offset == len(data) else {}


def emit_companions(state: dict, out: Out) -> None:
    latest = state.get("cl_companions", {})
    # A resolved observation stays resolved if the player deletes the cache.
    waiting = {char: row for char, row in latest.items() if not row.get("display")}
    if not waiting:
        return
    wanted = {row["npc"] for row in waiting.values() if row["npc"]}
    paths, stamps = [], []
    for path in sorted((common.WOW / "Cache" / "WDB").glob("*/creaturecache.wdb")):
        try:
            stat = path.stat()
        except OSError:
            continue
        paths.append(path)
        stamps.append([path.parent.name, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
    cache = state.get("cl_pet_cache", {})
    displays = dict(cache.get("displays", {})) if cache.get("stamps") == stamps else {}
    missing = {npc for npc in wanted if str(npc) not in displays}
    if missing:
        options: dict[int, set[int]] = {}
        retry = False
        for path, stamp in zip(paths, stamps, strict=True):
            if stamp[2] > CREATURE_CACHE_MAX:
                continue
            try:
                with path.open("rb") as f:
                    data = f.read(stamp[2] + 1)
                    stat = os.fstat(f.fileno())
            except OSError:
                retry = True
                continue
            if [stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns] != stamp[1:]:
                retry = True
                continue
            for npc, display in creature_displays(data, missing).items():
                options.setdefault(npc, set()).add(display)
        for npc in missing:
            ids = options.get(npc, set())
            displays[str(npc)] = ids.pop() if len(ids) == 1 and not retry else 0
        if not retry:
            state["cl_pet_cache"] = {"stamps": stamps, "displays": displays}
    for char, row in waiting.items():
        display = displays.get(str(row["npc"]), 0)
        if row.get("display") == display:
            continue
        at = datetime.fromtimestamp(row["at_us"] / 1_000_000, UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        kind = row["kind"]
        out.emit({"_time": at, "feed": "wow-companion", "char": char, "kind": kind, "display_id": display,
                  "source_id": f"companion:{char}:{kind}:{at}:{row['npc']}:{display}",
                  "_msg": f"{char}'s last combat companion" + ("" if display else " (appearance unknown)")})
        row["display"] = display


CL_BLOCK = 4 * 1024 * 1024  # bytes read at a time: a log of hundreds of MB is never held whole


def cl_open(path: Path, fs: dict):
    """The file opened at the first byte not read yet: (file, offset, digest,
    version), or None when it hasn't changed since. Verifies the consumed
    bytes on a changed file: copy-truncate can reuse both its inode and all
    its old offsets (then it starts again from 0, `fs` cleared)."""
    fh = path.open("rb")
    stat = os.fstat(fh.fileno())
    version = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    if version == fs.get("version"):
        fh.close()
        return None
    offset = fs.get("offset", 0)
    digest = hashlib.sha256()
    left = offset
    while left > 0:
        block = fh.read(min(left, 1024 * 1024))
        if not block:
            break
        digest.update(block)
        left -= len(block)
    if left or ("prefix" in fs and fs["prefix"] != digest.hexdigest()):
        fs.clear()
        fh.seek(0)
        offset, digest = 0, hashlib.sha256()
    return fh, offset, digest, version


def cl_blocks(opened, fs: dict):
    """The complete new lines of an opened log, CL_BLOCK bytes (plus the end
    of a line cut there) at a time; `fs` moves past them once all are read."""
    fh, offset, digest, version = opened
    consumed, tail = 0, b""
    with fh:
        while chunk := fh.read(CL_BLOCK):
            buf = tail + chunk
            cut = buf.rfind(b"\n") + 1
            tail = buf[cut:]
            if cut:
                digest.update(buf[:cut])
                consumed += cut
                yield buf[:cut]
    fs.update(offset=offset + consumed, prefix=digest.hexdigest(), version=version)


def cl_companion_tail(path: Path, end: int, fs: dict, state: dict) -> None:
    """On upgrade, recover owner/pet evidence from the last 256 KiB of the
    most recently changed checkpointed log without replaying other feeds."""
    start = max(0, end - COMPANION_TAIL)
    try:
        with path.open("rb") as f:
            f.seek(start)
            raw = f.read(end - start)
            stat = os.fstat(f.fileno())
        if [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns] != fs["version"]:
            return  # the client rolled or rewrote the log between the cursor check and the tail read
    except OSError:
        return
    if start:
        raw = raw.partition(b"\n")[2]  # the first line may have started outside our window
    for line in raw.splitlines():
        m = CL_LINE.match(line.decode("utf-8", "replace"))
        if m:
            try:
                cols = next(csv.reader([m.group(10) or ""]), [])
                t = cl_time(m)
            except (ValueError, OverflowError, csv.Error):
                continue
            cl_companion(m.group(9), cols, cl_owner(cols), t, fs, state)


# The player's own fights, summed on the PC (owner, 2026-11-28: kill speed is
# damage, and only the combat log has it). One wow-fight event per fight,
# never a line: the player's own numbers and the creatures' npc ids and
# levels only (security review H1: no other player's name, GUID or numbers).
#
# Own damage: a SWING/RANGE/SPELL/SPELL_PERIODIC_DAMAGE or DAMAGE_SHIELD line
# whose source the client flags as its own (COMBATLOG_OBJECT_AFFILIATION_MINE):
# the player, and the player's pet, guardians and totems (damage_pet is their
# part); a line onto one of its own units is not counted. Damage taken: the
# same lines onto the player (own flags, type player) from anything not its own.
# `damage` is the amount less its overkill (the health it took, so a 900 hit on
# a 40 health mob is 40); the overkill is summed apart. SWING_DAMAGE_LANDED
# adds no damage: the client writes it beside the SWING_DAMAGE of the same
# swing (the same amounts), for every one of the player's and onto the player
# in a real log, so counting both would count melee twice; only its advanced
# parameters are read, which are the target's (a SWING_DAMAGE's are the
# attacker's): an own swing's target level.
#
# A fight: from the first own damage dealt or taken to the last one, closed by
# FIGHT_GAP_S seconds with neither (a chain pull, the next mob hit before the
# gap runs out, is one fight with several kills; DoT ticks are own damage, so
# a mob dying to them dies inside the fight), by a new COMBAT_LOG_VERSION (a
# login) or another character.
#
# It stays open while the player and a living unit of it still act on each
# other (fight_on): the gap is counted from the last damage line or the last
# line that proves that, whichever is later. Those lines: an attack that did
# no damage, either way (a *_MISSED line: missed, dodged, parried, blocked,
# resisted, immune, fully absorbed; never EVADE, a creature going home), a
# SPELL_ABSORBED either way, the player's own cast on that unit, a debuff put
# up, refreshed or stacked either way. "Either way": by the player or a pet
# on a unit of the fight not dead, or by such a unit on the player; a
# creature that attacks the player is a unit of the fight from that line on.
# None of them opens a fight or moves its end: `end_time`, `duration_s` and
# `active_s` are the damage lines' as before. Measured on a real log (30 Nov
# 2026): a priest's shield took every hit of an elite for 6.2 s while three
# casts with no damage in them went out, and one pull of 42.0 s was sent as a
# 6.4 s fight without a kill and a 29.4 s one that opened with the wrong spell.
#
# A fight still open when a run ends stays in
# the state; after FIGHT_IDLE_S seconds of the PC's clock with no line it is
# sent, and kept: a line of it that the client writes later (it writes the
# log with some delay) reopens it, and it is sent again, whole, under the same
# id and a higher rev (the lines it holds), which is what a later full read of
# the file sends too: the server keeps the highest rev of an id. Its kills: the creatures (Creature or
# Vehicle GUIDs) the player or a pet damaged in the fight whose UNIT_DIED
# comes while it is open, whoever landed the blow. A fight with no damage line
# dealt sends nothing. Active seconds: first to last own damage dealt, a pause
# between two of them counted FIGHT_PAUSE_S at most; at least 1 s.
#
# Its source_id is the character and the start to the millisecond, so a log
# read again (a rotated copy, a rewritten file read from 0, --replay) gives
# the same ids.
#
# The layout is the one the log declares in its COMBAT_LOG_VERSION line, read
# only when it is one in CL_LAYOUTS, the layouts seen in a real log: Forever's
# client (build 1.60.1, PROJECT_ID 18) writes version 22, and with advanced
# combat logging on (ADVANCED_LOG_ENABLED 1) a damage line is 8 source/dest
# columns, 3 more for a spell (id, name, school), 19 advanced parameters (the
# GUID of their unit first, its level last), then amount, base amount,
# overkill (-1 for none), school, resisted, blocked, absorbed, critical,
# glancing, crushing, and for a spell ST or AOE: 37 columns for a swing, 41
# for the others, after the event. Their unit is the dest of a spell, range or
# DAMAGE_SHIELD line or a SWING_DAMAGE_LANDED, the source of a SWING_DAMAGE. Its level is a creature's
# level (`target_level`); for a player it is not (a level 42 character's
# lines read 32), so the fight carries no level of the player: the server
# takes it from the Recorder at that time. Any other layout (no advanced
# logging, another version) is not guessed: its damage lines count as
# unparsed, the fight is sent without damage, and the run's log says so.
#
# The 19 advanced parameters, read on the owner's log (30 Nov 2026, build
# 1.60.1): unit GUID, owner GUID (a pet's or guardian's player; zeros
# otherwise), health, max health, attack power, spell power, armor, two
# always 0 (0 on every block of the 5 kept logs), absorb (the priest's own
# Power Word: Shield cast reads "...,armor,0,0,474,0,..." : the shield's
# absorb after the two zeros), power type (0 mana, 1 rage, 2 focus, 3 energy; several
# joined by "|", a rogue's "3|4"), power, max power, the line's power cost,
# x, y, map, facing, level. Written after the line lands: a damage line's
# health is the unit's after the hit. Which unit: the dest of a spell,
# range, DAMAGE_SHIELD line or a SWING_DAMAGE_LANDED, of a heal and an
# energize; the source of a SWING_DAMAGE and of a SPELL_CAST_SUCCESS. So the
# player's own state comes from the player's casts, heals onto the player
# and hits the player takes; a creature's from the player's hits on it and
# its own casts and swings. Creatures carry power too: a caster's mana
# (type 0, "3787,3787"), a melee creature's rage at 0 of 0.
FIGHT_GAP_S = 6.0
FIGHT_PAUSE_S = 3.5
FIGHT_IDLE_S = 300.0
CL_LAYOUTS = {("22", "1"): 19}  # (COMBAT_LOG_VERSION, ADVANCED_LOG_ENABLED) -> advanced parameters
CL_DAMAGE = {"SWING_DAMAGE": 8, "SWING_DAMAGE_LANDED": 8, "RANGE_DAMAGE": 11, "SPELL_DAMAGE": 11,
             "SPELL_PERIODIC_DAMAGE": 11, "DAMAGE_SHIELD": 11}  # columns before the advanced parameters
TYPE_MASK = 0xFC00
CL_MOB = re.compile(r"(?:Creature|Vehicle)-\d+-\d+-\d+-\d+-(\d{1,10})-[0-9A-Fa-f]+")

# The fight's detail (owner, 2026-11-29: "the baseline for the rest": meta,
# survivability, grinding, speed, and who you bump into). Read from the same
# lines, in the same layout, into the same event: nested lists, so a fight
# sent again replaces all of it at once (one source_id, the highest rev).
#
# - spells: the player's damage per spell and unit (the player's own, or the player's pets': `by`):
#   damage less overkill, overkill, hits, crits (the line's critical column),
#   casts (the player's SPELL_CAST_SUCCESS from CAST_LEAD_S before the first damage,
#   when no other fight was open, to the last). Melee is spell 0. A damage
#   shield's hits (DAMAGE_SHIELD: Thorns, Retribution Aura, on the player
#   whoever cast it) are a row of their own, `by` shield, with no casts.
#   `opener`: the first thing the player did, a spell cast onto a unit not
#   friendly, or a swing, a shot, a spell the player cast in the fight, or
#   the first hit after a cast with no target (a trap, Consecration) that
#   landed first (fight_act); never a damage shield, a hit that answers a
#   strike on the player (Lightning Shield, an on-hit proc), a proc of the
#   player's swing or a pet's hit.
# - taken: the damage the player took per source (a creature's npc id and name, a
#   player, a player's pet with no owner known) and spell; its damage sums to
#   damage_taken. absorbed: the SPELL_ABSORBED lines onto the player. heal_taken and
#   heal_done less overheal, the overheal apart. Heals, absorbs, the lowest
#   health and the attackers are read while the fight is open: to FIGHT_GAP_S
#   after its last damage or the last line that kept it open (above), or the
#   next fight.
# - hp_low: the player's lowest health in an advanced block that describes the player (a
#   damage line's, a heal's, the player's own cast's, an ENVIRONMENTAL_DAMAGE's).
# - creatures: one per creature (GUID) the player or a pet damaged or that attacked
#   the player, never its GUID: level and max health from a block that describes it,
#   seconds from the fight's start to the player's first damage and to its death, the player's
#   damage, the others' (any source not the player's, NEAR_S seconds of it kept from
#   before the player touched it), what it did to the player, who landed the kill (the
#   source of the damage line that carries an overkill, else the PARTY_KILL
#   line's; `unknown` when the log has neither).
# - players: the other players in it (owner, 2026-11-29: "this is actually
#   what is going to give a history of who you bump into"), under the key a
#   wow-player sighting has (cl_player; no realm, no GUID), a pet under its
#   owner once a block names the owner (else counted in other_pets). A
#   player the player damaged or who damaged the player is an opponent (`pvp`).
# - auras: seconds up inside the fight, on the player (any source) or by the player on a
#   creature of the fight. One already up when the log began is unknown
#   until a line mentions it; that line's fight lists it in auras_late (up
#   since log_start), so the fights before it are known to have missed it.
#   A log that starts at a login lists the player's auras in its first lines
#   (auras_listed); one that starts on /combatlog or a reload doesn't, and an
#   aura never mentioned in it (a form the player stays in) is in none of its fights.
# - deaths: the player's own, with the fight open: the last hit and the damage of the
#   DEATH_S seconds before, per source (falls and the like included). A death no
#   sent fight carries goes as an event of its own (death_send, `lone_death`).
#
# FIGHT_READER is this reader's rev: a fight's `rev` is FIGHT_READER *
# FIGHT_REV + the lines it holds, so a fight read again by a newer reader
# replaces the older reader's copy whatever its line count. A log read up to
# some offset by an older reader (its state has no `reader`, or a lower one)
# is read once more from its start for the fights alone (cl_reread), and a
# log that is gone from Logs/ from its kept copy (cl_reread_kept).
# 2: the fight's detail. 3: a fight stays open while its units still act on
# each other (fight_on), so a pull the older reader cut in two is one fight;
# its second half, an id no reader sends again, is left out by the server
# (wow_forever_coach.analysis.prep superseded). 4: what makes two fights comparable
# (owner, 2026-11-30: "keep per fight the important things"): the player's
# health and power at the pull and at the end, each creature's health at its
# first line and its power, the player's own pet (fight_state, fight_pets).
# 5: a cast's cost is not the unit's power (a health cost, a warrior's
# Overpower point: POWER_TYPES), and a Pet- unit is the pet over a totem.
# 6: the healing split (on the player, on its pet, the spells, its own
# shields' absorbs, its heals on itself between the fights and their power)
# and the damage of casts that hit 2 or more units at one instant
# (aoe_damage, AOE_INSTANT_S; a DoT tick only when the client tags it AOE).
# 7: the opener is something the player did (fight_act, fight_struck): a
# priest buffed with a druid's Thorns, hit before casting, opened with Thorns
# under 6. A damage shield's hits are their own spell row (`by` shield).
# 8: an enemy player or its pet that attacks the player is an attacker
# (attackers, attackers_peak): a battleground death read 0 attackers.
FIGHT_READER = 8
# One cast's hits on several units: Cleave's and Swipe's share a timestamp,
# a Multi-Shot volley's two hits were 52 ms and 222 ms apart on the owner's
# log (projectile travel): one cast within 0.25 s. A periodic tick counts only
# when the client tags its line AOE (the damage line's last column: AOE for
# Arcane Explosion, Consecration, Flamestrike and Volley ticks; ST for every
# one-target DoT, so a Shadow Word: Pain on 3 creatures is no area damage).
# A damage shield (Thorns hitting each attacker) is no cast: not counted.
AOE_INSTANT_S = 0.25
# A damage shield's or an on-hit proc's line comes with the strike it
# answers, or up to half a second later: on the owner's logs, of 1,802
# damage shield and Lightning Shield lines, 1,382 at the strike's instant
# and 1,800 within 0.5 s of it.
ANSWER_S = 0.5
FIGHT_REV = 1_000_000
CAST_LEAD_S = FIGHT_GAP_S
NEAR_S = 30.0
NEAR_MAX = 300
SEEN_S = 600.0
SEEN_MAX = 2000
DEATH_S = 10.0
AURA_LIST_S = 3.0  # a log that starts at a login lists the player's auras in its first lines
OWN = AFFIL_MINE | TYPE_PLAYER
CONTROL_PLAYER = 0x100
ZERO_GUID = "0000000000000000"
# The other lines read: event -> (first advanced column, columns in all).
CL_BLOCKS = {"SPELL_HEAL": (11, 35), "SPELL_PERIODIC_HEAL": (11, 35), "SPELL_CAST_SUCCESS": (11, 30),
             "ENVIRONMENTAL_DAMAGE": (8, 38)}
CL_AURAS = frozenset({"SPELL_AURA_APPLIED", "SPELL_AURA_REMOVED", "SPELL_AURA_REFRESH", "SPELL_AURA_APPLIED_DOSE",
                      "SPELL_AURA_REMOVED_DOSE"})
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
# The keys of a nested row, per list: /ingest keeps these only (otherplayers.FIGHT_ROWS, the same).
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
# An advanced block's power type: the client's own ids (Enum.PowerType).
# The block's power columns name the unit's power on most lines, and on a
# cast line the powers the cast COSTS, which are not always the unit's
# standing ones. Every shape the owner's logs show (5 logs, 28 Nov to 30 Nov
# 2026, every player's lines):
#   0 mana, 1 rage, 2 focus (a hunter's pet), 3 energy: the unit's power.
#   3|4 energy and combo points: a rogue's or a cat's cast that spends
#     points (Eviscerate 35|4, Ferocious Bite 35|5, Rip 30|3): a finisher.
#   4 alone: a cat's finisher costing no energy, points only (Rip 5|5).
#   1|4 rage and one combo point: a warrior's Overpower (50|1), the dodge
#     window the client keeps as a point. Not a finisher, and no combo points
#     on a warrior: points stand beside energy only.
#   -2: a health cost (Bloodrage, Health Funnel, a self-damage buff). Health
#     is no power: the block says nothing about the unit's power.
# Creatures write 1 rage or 3 energy at 0 of 0 for no power at all (the
# prep reads a 0 max as no power).
POWER_TYPES = {0: "mana", 1: "rage", 2: "focus", 3: "energy", 4: "combo_points"}
POINTS_BESIDE = ("energy",)  # the standing power combo points go with


def _flags(v: str) -> int:
    try:
        return int(v, 16)
    except ValueError:
        return 0


def cl_layout(cols: list[str]) -> int | None:
    """The advanced parameters' count a COMBAT_LOG_VERSION line declares
    ("22,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,..."), None for a layout no
    real log has shown."""
    head = dict(zip(cols[1::2], cols[2::2], strict=False))
    return CL_LAYOUTS.get((cols[0] if cols else "", head.get("ADVANCED_LOG_ENABLED", "")))


def cl_damage(event: str, cols: list[str], advanced: int | None) -> tuple[int, int, str, int | None] | None:
    """(amount, overkill, unit, level) of a damage line in the layout the log
    declared: `unit` the advanced parameters' GUID, `level` their last (a
    creature's level; nothing for a player). None for a line that doesn't
    have that layout's columns, or a layout not known."""
    if advanced is None:
        return None
    base = CL_DAMAGE[event]
    at = base + advanced
    if len(cols) != at + (10 if base == 8 else 11) or not CL_GUID.match(cols[base]):
        return None
    try:
        amount, overkill, level = int(cols[at]), int(cols[at + 2]), int(cols[at - 1])
    except ValueError:
        return None
    if amount < 0 or amount > 10_000_000:
        return None
    return amount, max(0, min(overkill, amount)), cols[base], level if 1 <= level <= 99 else None


def cl_power(cols: list[str], at: int) -> list | None:
    """The powers of an advanced block that starts at column `at`: one
    [type, power, max power, the line's cost] per type it states (POWER_TYPES;
    a rogue's or a cat's energy and combo points: "3|4", "100|4", "100|5",
    "35|4", a finisher spending 4 points), None when they don't read."""
    try:
        parts = [cols[at + i].split("|") for i in (10, 11, 12, 13)]
        rows = [[POWER_TYPES.get(int(k), "other"), int(n), int(m), int(c)] for k, n, m, c in zip(*parts, strict=True)
                if int(k) >= 0]  # a negative type is a health cost, no power
    except (ValueError, IndexError):
        return None
    return rows if rows and all(0 <= r[1] <= max(r[2], 0) for r in rows) else None


def cl_keep(old: list | None, new: list | None) -> list | None:
    """A unit's powers after a block (cl_power): its main power, the block's
    else the last one known (a health cost or a points-only cost doesn't
    state it), then its combo points, only beside energy (POINTS_BESIDE: a
    warrior's Overpower point is no standing power)."""
    if not new:
        return old

    def pick(kind: bool) -> list | None:
        return next((r for rows in (new, old or []) for r in rows if (r[0] == "combo_points") == kind), None)

    main, points = pick(False), pick(True)
    if main and main[0] not in POINTS_BESIDE:
        points = None
    return [r for r in (main, points) if r] or None


def cl_finisher(power: list | None) -> int:
    """The combo points a cast spends as a finisher: a points cost alone or
    beside energy (a rogue's, a cat's); 0 beside any other power (a warrior's
    Overpower spends rage and its dodge point)."""
    if not power or any(r[0] not in ("combo_points", *POINTS_BESIDE) for r in power):
        return 0
    return sum(r[3] for r in power if r[0] == "combo_points" and r[3] > 0)


def cl_unit(cols: list[str], at: int, advanced: int | None) -> tuple[str, str, int, int, list | None] | None:
    """(unit, owner, health, max health, power) of an advanced block that
    starts at column `at`: the unit it describes, its owner's GUID (a pet's;
    zeros otherwise), its power (cl_power), None when the columns aren't a
    block's."""
    if advanced is None or len(cols) < at + advanced or not CL_GUID.match(cols[at]):
        return None
    try:
        hp, top = int(cols[at + 2]), int(cols[at + 3])
    except ValueError:
        return None
    return (cols[at], cols[at + 1], hp, top, cl_power(cols, at)) if 0 <= hp <= top and top > 0 else None
