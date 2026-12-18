from __future__ import annotations

import hashlib
import json
import re
import struct
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from . import common
from .assets import _assets_call, ship_assets
from .casc import Casc, CascError, casc_files
from .common import config_path, log
from .state import load_state, save_state, take_lock
from .update import UpdateError, update_source

# ---------------------------------------------------------------- item facts from the game's hotfix cache

# Forever's newest items (a dungeon added in a patch) reach the game client
# as hotfixes, not in its files: the server sends them at login and the
# client keeps them in _forever_/Cache/ADB/<locale>/DBCache.bin. No data
# source we can use has them yet (wago.tools and forever-db read the files,
# where those rows are encrypted), so the server would know a new dungeon's
# drops by name only. This reads that one file, read-only, and sends the
# facts of the weapons and armour the server says it lacks: id, name, slot,
# class and subclass, quality, item level, required level, stat ids with
# their allocations, speed, binding, icon file id, vendor price, which
# classes may use it. Never the
# whole cache, never another table's rows.
#
# Once per change of the file: the shipper sends [id, hash of its facts]
# for every item in the cache (POST <base>/install/items/need), the server
# answers the ids it wants (not in its reference, or stored with another
# hash) and whether it needs the client's RandPropPoints table (the stat
# budget per item level, which turns an allocation into a number: read from
# the game's storage like the 3D view's tables). Same server, password and
# rules as the 3D files; `item_facts = false` in the config turns it off.
ITEMS_PATH = "/install/items"
ITEMS_RETRY_S = 15 * 60          # after a failed try
ITEMS_RECHECK_S = 24 * 3600      # unchanged cache: ask again once a day (the server may have lost its copy)
DBCACHE_MAX = 64 * 1024 * 1024   # the real one is ~8 MB
HOTFIX_ROW_MAX = 64 * 1024
HOTFIX_ENTRIES_MAX = 2_000_000
ITEMS_POST_MAX = 500
HOTFIX_HEADER = {9: 44}          # DBCache.bin version -> header size (magic, version, build, 32-byte hash)
HOTFIX_VALID = 1                 # a row's status: 1 valid, 2 removed, 3 invalid, 4 not public
HOTFIX_QUERIED = 0x1000000       # push ids from here on: rows the client asked the server for
HOTFIX_SPARSE, HOTFIX_ITEM = 0x919BE54E, 0x50238EC2  # ItemSparse, Item (WoWDBDefs' table hashes)
# ItemSparse Flags_4: a caster weapon's lower damage (0x100), its spell
# power or a healing weapon's (0x200, 0x400): wow_forever_coach.itemfacts.
CASTER_FLAGS = 0x100 | 0x200 | 0x400
# The rows as Forever 1.60 writes them (WoWDBDefs, ItemSparse layout
# 6FCC3191 and Item 9A2A4834; the id is the row's record id). A row whose
# length doesn't match is skipped; when most don't, the layout changed and
# nothing is sent until this is updated.
_SPARSE_STRINGS = ("Description_lang", "Display3_lang", "Display2_lang", "Display1_lang", "Display_lang")
_SPARSE_FIELDS = (
    ("ExpansionID", "i", 1), ("DmgVariance", "f", 1), ("LimitCategory", "i", 1), ("DurationInInventory", "I", 1),
    ("QualityModifier", "f", 1), ("BagFamily", "I", 1), ("StartQuestID", "i", 1), ("LanguageID", "i", 1),
    ("ItemRange", "f", 1), ("StatPercentageOfSocket", "f", 10), ("StatPercentEditor", "i", 10),
    ("StatModifier_bonusStat", "i", 10), ("Stackable", "i", 1), ("MaxCount", "i", 1), ("MinReputation", "i", 1),
    ("RequiredAbility", "I", 1), ("AllowableRace", "i", 2), ("SellPrice", "I", 1), ("BuyPrice", "I", 1),
    ("VendorStackCount", "I", 1), ("PriceVariance", "f", 1), ("PriceRandomValue", "f", 1), ("Flags", "i", 5),
    ("OppositeFactionItemID", "i", 1), ("ModifiedCraftingReagentItemID", "i", 1), ("ContentTuningID", "i", 1),
    ("PlayerLevelToItemLevelCurveID", "i", 1), ("ItemLevelOffsetCurveID", "i", 1),
    ("ItemLevelOffsetItemLevel", "i", 1), ("ItemSquishEraID", "i", 1), ("ItemNameDescriptionID", "H", 1),
    ("RequiredTransmogHoliday", "H", 1), ("RequiredHoliday", "H", 1), ("Gem_properties", "H", 1),
    ("Socket_match_enchantment_ID", "H", 1), ("TotemCategoryID", "H", 1), ("InstanceBound", "H", 1),
    ("ZoneBound", "H", 2), ("ItemSet", "H", 1), ("LockID", "H", 1), ("PageID", "H", 1), ("ItemDelay", "H", 1),
    ("MinFactionID", "H", 1), ("RequiredSkillRank", "H", 1), ("RequiredSkill", "H", 1), ("ItemLevel", "H", 1),
    ("AllowableClass", "h", 1), ("ArtifactID", "B", 1), ("SpellWeight", "B", 1), ("SpellWeightCategory", "B", 1),
    ("SocketType", "B", 3), ("SheatheType", "B", 1), ("Material", "B", 1), ("PageMaterialID", "B", 1),
    ("Bonding", "B", 1), ("DamageType", "B", 1), ("ContainerSlots", "B", 1), ("RequiredPVPMedal", "B", 1),
    ("RequiredPVPRank", "b", 1), ("RequiredLevel", "b", 1), ("InventoryType", "b", 1),
    ("OverallQualityID", "b", 1), ("AmmunitionType", "B", 1))
_ITEM_FIELDS = (
    ("ClassID", "i", 1), ("SubclassID", "B", 1), ("Material", "B", 1), ("InventoryType", "b", 1),
    ("SheatheType", "B", 1), ("ItemPetFoodID", "i", 1), ("Sound_override_subclassID", "b", 1),
    ("IconFileDataID", "i", 1), ("ItemGroupSoundsID", "I", 1), ("ContentTuningID", "i", 1),
    ("ModifiedCraftingReagentItemID", "i", 1), ("AmmunitionType", "B", 1), ("CraftingQualityID", "i", 1),
    ("ItemSquishEraID", "i", 1), ("RecraftReagentCountPercentage", "f", 1), ("OrderSource", "B", 1))


def _layout(fields) -> tuple[struct.Struct, list[tuple[str, int, int]]]:
    """One struct for a run of fixed-size fields, and (name, first value, count) for each."""
    fmt, names, at = "<", [], 0
    for name, code, n in fields:
        fmt += f"{n}{code}" if n > 1 else code
        names.append((name, at, n))
        at += n
    return struct.Struct(fmt), names


_SPARSE_TAIL, _SPARSE_NAMES = _layout(_SPARSE_FIELDS)
_ITEM_ROW, _ITEM_NAMES = _layout(_ITEM_FIELDS)


def _fields(values: tuple, names) -> dict:
    return {name: values[at] if n == 1 else list(values[at:at + n]) for name, at, n in names}


def _sparse_row(data: bytes) -> dict | None:
    """One ItemSparse hotfix row, or None when it isn't the length the layout says."""
    pos, row = 0, {}
    for name in _SPARSE_STRINGS:
        end = data.find(b"\0", pos)
        if end < 0 or end - pos > 1024:
            return None
        row[name] = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
    if len(data) - pos != _SPARSE_TAIL.size:
        return None
    row.update(_fields(_SPARSE_TAIL.unpack_from(data, pos), _SPARSE_NAMES))
    return row


def _item_row(data: bytes) -> dict | None:
    if len(data) != _ITEM_ROW.size:
        return None
    return _fields(_ITEM_ROW.unpack_from(data, 0), _ITEM_NAMES)


def facts_hash(f: dict) -> int:
    """What the server compares to know an item's facts changed."""
    return zlib.crc32(json.dumps(f, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def hotfix_items(data: bytes) -> tuple[dict[int, dict], str]:
    """The weapons and armour in a DBCache.bin, as facts: ({item id: facts},
    "" or why there are none). Never raises: a short, damaged or unknown
    file gives what it could read up to the damage, or nothing."""
    if len(data) < 8 or data[:4] != b"XFTH":
        return {}, "not a hotfix cache"
    version = struct.unpack_from("<I", data, 4)[0]
    pos = HOTFIX_HEADER.get(version)
    if pos is None:
        return {}, f"hotfix cache version {version} isn't one this shipper reads"
    newest: dict[tuple[int, int], tuple[tuple, int, int, int]] = {}  # (table, id) -> (rank, status, start, size)
    n = 0
    while pos + 32 <= len(data) and n < HOTFIX_ENTRIES_MAX:
        if data[pos:pos + 4] != b"XFTH":
            break
        _region, push, _uniq, table, rid, size, status = struct.unpack_from("<iiIIIiB", data, pos + 4)
        if size < 0 or size > HOTFIX_ROW_MAX or pos + 32 + size > len(data):
            break
        n += 1
        if table in (HOTFIX_SPARSE, HOTFIX_ITEM):
            # A hotfix the server pushed beats a row the client asked for
            # (push = HOTFIX_QUERIED + the row's id: an item it met that its
            # files lack); the newest push of each kind wins.
            rank = (push < HOTFIX_QUERIED, push, n)
            old = newest.get((table, rid))
            if old is None or rank > old[0]:
                newest[(table, rid)] = (rank, status, pos + 32, size)
        pos += 32 + size
    sparse: dict[int, dict] = {}
    item: dict[int, dict] = {}
    bad = good = 0
    for (table, rid), (_rank, status, start, size) in newest.items():
        if status != HOTFIX_VALID:
            continue
        row = (_sparse_row if table == HOTFIX_SPARSE else _item_row)(data[start:start + size])
        if row is None:
            bad += 1
            continue
        good += 1
        (sparse if table == HOTFIX_SPARSE else item)[rid] = row
    if bad > 20 and bad > good // 20:
        return {}, f"{bad} of {bad + good} item rows don't match the layout this shipper knows (a new client?)"
    out: dict[int, dict] = {}
    for rid, s in sparse.items():
        it = item.get(rid)
        if it is None or it["ClassID"] not in (2, 4) or not 0 < rid < 10_000_000:
            continue
        name = s["Display_lang"].strip()
        if not name:
            continue
        stats = [[sid, a] for sid, a in zip(s["StatModifier_bonusStat"], s["StatPercentEditor"], strict=True)
                 if a and 0 <= sid < 256]
        f = {"id": rid, "name": name[:120], "inv": s["InventoryType"], "class": it["ClassID"],
             "sub": it["SubclassID"], "q": s["OverallQualityID"], "ilvl": s["ItemLevel"],
             "req": max(0, s["RequiredLevel"]), "stats": stats, "speed": s["ItemDelay"], "bond": s["Bonding"],
             "icon": max(0, it["IconFileDataID"]), "sell": s["SellPrice"], "unique": int(s["MaxCount"] == 1),
             "allow": s["AllowableClass"]}
        # A caster weapon's bits of Flags_4: the server adds its spell power
        # (wow_forever_coach.itemfacts.caster_power). Only when set, so no other
        # item's hash changes.
        if s["Flags"][4] & CASTER_FLAGS:
            f["caster"] = s["Flags"][4] & CASTER_FLAGS
        # A weapon's damage spread (the server reads the ItemDamage tables).
        if it["ClassID"] == 2 and 0 <= s["DmgVariance"] <= 2:
            f["var"] = s["DmgVariance"]
        f["h"] = facts_hash(f)
        out[rid] = f
    return out, ""


def item_facts_on() -> bool:
    """On unless the config says `item_facts = false`."""
    v = common.CONFIG.get("item_facts", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def dbcache_path(wow: Path, locale: str) -> Path:
    """The client's hotfix cache for its text locale (enUS...)."""
    return wow / "Cache" / "ADB" / locale / "DBCache.bin"


def read_dbcache(path: Path) -> bytes | None:
    """The file, or None when it's missing, unreadable or larger than DBCACHE_MAX."""
    try:
        with open(path, "rb") as f:
            data = f.read(DBCACHE_MAX + 1)
    except OSError:
        return None
    return data if len(data) <= DBCACHE_MAX else None


def _hotfix_cache_due(st: dict, now: float, force: bool) -> tuple[Casc, Path, str] | None:
    """(the install, its hotfix cache, the cache's signature) when it is time
    to look: forced, or ITEMS_RECHECK_S after the last try on the same file,
    ITEMS_RETRY_S on a changed one. None without a readable install or a
    cache (the client hasn't been logged in yet)."""
    try:
        casc = Casc(common.WOW.parent)
    except CascError:
        return None  # no readable install: the 3D files say why, once
    path = dbcache_path(common.WOW, casc.locale_name)
    try:
        info = path.stat()
    except OSError:
        return None
    sig = f"{casc.version}:{info.st_size}:{info.st_mtime_ns}"
    try:
        ago = now - float(st.get("tried", 0))
    except (TypeError, ValueError):
        ago = now
    if not force and 0 <= ago < (ITEMS_RECHECK_S if st.get("sig") == sig else ITEMS_RETRY_S):
        return None
    return casc, path, sig


class _FactsSend:
    """One run's item facts to one server (ITEMS_PATH)."""

    def __init__(self, base: str, auth: dict, casc: Casc, items: dict):
        self.base, self.auth, self.casc, self.items = base, auth, casc, items
        self.q = urllib.parse.urlencode({"build": casc.version})

    def need(self, st: dict, sig: str) -> tuple[list[int], dict[str, int], int] | str:
        """(the items it wants, the tables it wants, items a post) or, when
        it can't say, what happened."""
        body = json.dumps({"items": [[i, f["h"]] for i, f in sorted(self.items.items())]}).encode()
        code, ans = _assets_call(f"{self.base}{ITEMS_PATH}/need?{self.q}",
                                 {**self.auth, "Content-Type": "application/json"}, body)
        if code == 404:  # a server without item facts
            st["sig"] = sig
            return "no server"
        if code != 200:
            if code:
                log(f"item facts: the server answered HTTP {code}")
            return "no server"
        try:
            need = json.loads(ans)
            want = [int(i) for i in need.get("want") or [] if int(i) in self.items]
            tables = {str(k): int(v) for k, v in (need.get("tables") or {}).items()
                      if re.fullmatch(r"[A-Za-z]{1,40}", str(k))}
            per_post = max(1, min(ITEMS_POST_MAX, int(need.get("max_items") or ITEMS_POST_MAX)))
        except (ValueError, TypeError, AttributeError):
            return "no server"
        return want, tables, per_post

    def tables(self, tables: dict[str, int]) -> bool:
        """The client tables it asked for; False when it refused one."""
        try:
            got, by_name, _ = casc_files(self.casc, [], tables, follow=False)
        except CascError as e:
            log(f"item facts: can't read the game's files ({e})")
            got, by_name = {}, {}
        for name in tables:
            blob = got.get(by_name.get(name, -1))
            if blob is None:
                continue
            headers = {**self.auth, "X-Content-SHA256": hashlib.sha256(blob).hexdigest()}
            code, _ = _assets_call(f"{self.base}{ITEMS_PATH}/table/{name}?{self.q}", headers, blob)
            if code != 200:
                log(f"item facts: the server refused the {name} table (HTTP {code})")
                return False
        return True

    def facts(self, want: list[int], per_post: int, tally: dict | None) -> int | None:
        """The wanted items' facts, per_post a post: how many went, None when
        a post was refused (the rest next run)."""
        sent = 0
        for k in range(0, len(want), per_post):
            part = want[k:k + per_post]
            chunk = json.dumps({"items": [self.items[i] for i in part]}, ensure_ascii=False).encode()
            code, _ = _assets_call(f"{self.base}{ITEMS_PATH}/facts?{self.q}",
                                   {**self.auth, "Content-Type": "application/json"}, chunk)
            if code != 200:
                log(f"item facts: {sent} of {len(want)} sent, then HTTP {code}; the rest next run")
                return None
            sent += len(part)
            if tally is not None:
                tally["items"] = sent
        return sent


def _read_hotfix_items(st: dict, path: Path, sig: str) -> dict | str | None:
    """The cache's items, or "unreadable" (logged once per reason), None
    when the file can't be read."""
    data = read_dbcache(path)
    if data is None:
        return None
    items, why = hotfix_items(data)
    if why:
        if st.get("error") != why:
            log(f"item facts: {why}")
        st["error"] = why
        st["sig"] = sig  # the same file says the same: no retry before it changes
        return "unreadable"
    st.pop("error", None)
    return items


def ship_item_facts(state: dict, now: float | None = None, force: bool = False,
                    tally: dict | None = None) -> str | None:
    """The item facts (above): None when skipped, else what happened.
    force: now, whatever the last try's time (--prefill); tally gets the counts."""
    if not item_facts_on():
        return None
    st = state.setdefault("item_facts", {})
    now = time.time() if now is None else now
    due = _hotfix_cache_due(st, now, force)
    if due is None:
        return None
    casc, path, sig = due
    st["tried"] = now
    try:
        src = update_source()
    except UpdateError as e:
        log(f"item facts: {e}")
        return "refused"
    if src is None:
        return None
    items = _read_hotfix_items(st, path, sig)
    if not isinstance(items, dict):
        return items
    send = _FactsSend(*src, casc, items)
    need = send.need(st, sig)
    if isinstance(need, str):
        return need
    want, tables, per_post = need
    if tally is not None:
        tally["items_known"] = len(items) - len(want)
        tally["items"] = 0
    if tables and not send.tables(tables):
        return "refused"
    sent = send.facts(want, per_post, tally)
    if sent is None:
        return "refused"
    st["sig"] = sig
    if sent:
        log(f"item facts: {sent} item(s) the server didn't have, from the game's hotfix cache")
    return "sent" if sent else "nothing new"


PREFILL_LOCK_WAIT_S = 300   # a background run holds the lock for a minute or two
PREFILL_ROUNDS = 8           # 3D file runs (ASSETS_RUN_BYTES each) before it stops for today


def wait_lock(path: Path, wait_s: float | None = None):
    """A run typed by hand (--prefill, --backfill, --replay, --reextract):
    the lock once the background run lets it go, at most wait_s later; None
    past that. Says once that it waits, on the terminal and in the log."""
    if (lock := take_lock(path)) is not None:
        return lock
    wait_s = PREFILL_LOCK_WAIT_S if wait_s is None else wait_s
    print(f"A background run holds the lock: waiting for it (up to {int(wait_s // 60)} min)...", flush=True)
    log("another run holds the lock; waiting for it")
    end = time.monotonic() + wait_s
    while (lock := take_lock(path)) is None:
        if time.monotonic() > end:
            return None
        time.sleep(2)
    return lock


def prefill() -> int:
    """--prefill: the item facts and 3D files the server still lacks, now,
    in one pass, whatever the last run's time; then a summary and exit. The
    same calls as every run (ship_item_facts, ship_assets): nothing else is
    read or sent, events stay with the normal runs."""
    try:
        src = update_source()
    except UpdateError as e:
        print(f"Not sent: {e}.")
        return 2
    if src is None:
        print(f"Not sent: [ship] url in {config_path()} isn't a wow-forever-coach server's /ingest.")
        return 2
    common.ARCHIVE.mkdir(parents=True, exist_ok=True)
    if (lock := wait_lock(common.ARCHIVE / ".lock")) is None:
        print("A background run is still going: try again in a few minutes.")
        return 1
    try:
        state = load_state()
        tally: dict = {}
        items = ship_item_facts(state, force=True, tally=tally)
        files = None
        # Each run sends what the server named, a model's skin and skeleton
        # a few asks later (ASSETS_ROUNDS): again until a run sends nothing.
        for _ in range(PREFILL_ROUNDS):
            files = ship_assets(state, force=True, tally=tally)
            if files != "sent":
                break
        save_state(state)
    finally:
        lock.close()
    if items is None:
        line = "item facts: off (item_facts = false)" if not item_facts_on() else \
            "item facts: no hotfix cache yet (log in once in WoW)"
    elif "items" in tally:
        line = f"item facts: {tally['items']} sent, {tally['items_known']} already on the server"
    else:
        line = f"item facts: {items}"
    print(line)
    if files is None:
        line = "3D files: off (model3d_files = false)"
    elif files in ("sent", "nothing new"):
        line = f"3D files: {tally.get('files', 0)} sent ({tally.get('bytes', 0) // 1024} KB)"
        if tally.get("files_refused"):
            line += f", {tally['files_refused']} refused"
        line += "; more to send: run it again later" if files == "sent" else "; nothing left to send"
    else:
        line = f"3D files: {files}"
    print(line)
    log("prefill: done")
    return 0 if items not in ("refused", "no server") and files not in ("refused", "no server") else 1
