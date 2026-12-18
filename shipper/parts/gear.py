from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import common
from .datanames import names
from .events import Out, char_of, dated, iso, observed
from .foreverdb_helper import foreverdb_layout
from .lua import _lua_list, read_sv_versions

# ---------------------------------------------------------------------------
# Gear and professions: Syndicator (equipped items), Polestar (profession
# ranks), DataStore_Crafts (each profession's rank and cap, when Altoholic
# is installed; else the server reads the cap from the Recorder),
# GearQuestForever (tracked upgrades). Talents and the look come from
# Battle.net's API only (the exporter), never from a local file.
# ---------------------------------------------------------------------------

# Syndicator's `equipped` is a Lua array from inventory slot 0 (ammo): its
# index is the slot + 1. Slots 20 and up are bags, not gear.
SLOTS = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet",
         9: "Wrist", 10: "Hands", 11: "Finger", 12: "Finger", 13: "Trinket", 14: "Trinket", 15: "Back",
         16: "Main hand", 17: "Off hand", 18: "Ranged", 19: "Tabard"}
NO_ITEM_LEVEL = {4, 19}  # shirt and tabard: cosmetic, left out of the average
PROFESSIONS = {129: "First Aid", 164: "Blacksmithing", 165: "Leatherworking", 171: "Alchemy", 182: "Herbalism",
               185: "Cooking", 186: "Mining", 197: "Tailoring", 202: "Engineering", 333: "Enchanting",
               356: "Fishing", 393: "Skinning"}
# A line is `[id]="..."` (Polestar before 0.5.0.2) or `id<TAB>...` (its
# chunked tables, DB.RegisterChunks, from 0.5.0.2 on).
_ITEMDB_STATS = re.compile(r'^\[?(\d+)(?:\]="|\t)(\d+) (\d+) (\d+) (\d+) ', re.M)
# Names: not a stats line, a quest line ("44 40 1 ...") or a source ("q1031").
_ITEMDB_NAME = re.compile(r'^\[?(\d+)(?:\]="|\t)((?!\d+ \d+ |[qdc]\d)[^"\t\n]+)', re.M)
_LINK_NAME = re.compile(r"\|h\[([^\]]*)\]\|h")
# item:<id>:<enchantId>:<gem1>...: the enchant is the link's second field.
_LINK_ITEM = re.compile(r"(?:\|H|(?<![A-Za-z]))item:(\d+):(-?\d*)")


def link_enchant(link) -> int | None:
    """The enchant id in an item link: 0 when the field is empty or 0 (no
    enchant), None when there's no item link at all (unknown)."""
    m = _LINK_ITEM.search(str(link or ""))
    if not m:
        return None
    return int(m.group(2)) if m.group(2).lstrip("-").isdigit() and int(m.group(2)) > 0 else 0


def link_bonuses(link) -> dict:
    """The count at field 13 and the IDs after it. A missing or truncated link gives no evidence."""
    m = _LINK_ITEM.search(link) if isinstance(link, str) else None
    if not m:
        return {}
    fields = link[m.start(1):].partition("|")[0].split(":")
    count = fields[12] if len(fields) > 12 else ""
    if count in ("", "0"):
        return {"bonus_ids": []}
    ids = fields[13:]
    if not count.isascii() or not count.isdigit() or len(count) > 3 or len(ids) < int(count):
        return {}
    ids = ids[:int(count)]
    if not all(v.isascii() and v.isdigit() and 0 < len(v) <= 10 for v in ids):
        return {}
    return {"bonus_ids": [int(v) for v in ids]}


ITEMDB: dict[str, dict] = {}


def item_db() -> dict[str, dict]:
    """item id -> (item level, required level) and item id -> name, from
    Polestar_ItemDB: Forever.lua (Forever's own stats) over Items.lua (the
    Classic Era client tables). Empty without the addon."""
    if not ITEMDB:
        stats: dict[int, tuple[int, int]] = {}
        nm: dict[int, str] = {}
        for rel in ("Polestar_ItemDB/Forever.lua", "Polestar_ItemDB/Items.lua"):
            try:
                text = (common.WOW / "Interface" / "AddOns" / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            # Only DB.Register's table (DB.RegisterChunks' from Polestar
            # 0.5.0.2 on) holds item stats; RegisterLeveling's quest table
            # has lines of the same shape keyed by quest id.
            start = text.find("DB.Register(")
            if start < 0:
                start = text.find("DB.RegisterChunks(")
            end = text.find("\n})", start)
            block = text[start:end] if start >= 0 else ""
            for m in _ITEMDB_STATS.finditer(block):
                stats.setdefault(int(m.group(1)), (int(m.group(3)), int(m.group(4))))
            for m in _ITEMDB_NAME.finditer(text):
                nm.setdefault(int(m.group(1)), m.group(2))
        ITEMDB.update(stats=stats, names=nm)
    return ITEMDB


def item_info(item_id: int, link_name: str | None = None) -> dict:
    db = item_db()
    ilvl, req = (db.get("stats") or {}).get(item_id, (None, None))
    name = link_name or names("Items").get(item_id) or (db.get("names") or {}).get(item_id)
    return {"item_id": item_id, "name": name, "item_level": ilvl, "req_level": req or None}


def _first(*dbs: dict | None):
    return next((d for d in dbs if isinstance(d, dict)), None)


def _syndicator_sheet(acct: Path, char: str) -> dict | None:
    """The character's entry in Syndicator's data, None when it doesn't know it."""
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") or {}
        if isinstance(det, dict) and char_of(str(det.get("character") or "")) == char:
            return c
    return None


def _equipped(sheet: dict | None) -> tuple[list[dict], int | None]:
    """(the items worn, by slot; the ammo's item id) of a Syndicator sheet."""
    items = []
    ammo_item_id = None
    for idx, it in ((sheet or {}).get("equipped") or {}).items():
        try:
            slot = int(idx) - 1
        except (TypeError, ValueError):
            continue
        if not isinstance(it, dict) or type(it.get("itemID")) is not int:
            continue
        if slot == 0 and it["itemID"] > 0:
            ammo_item_id = it["itemID"]
        if slot not in SLOTS:
            continue
        m = _LINK_NAME.search(str(it.get("itemLink") or ""))
        info = item_info(it["itemID"], m.group(1) if m else None)
        items.append({"slot": slot, "slot_name": SLOTS[slot], **info,
                      "quality": it.get("quality") if isinstance(it.get("quality"), int) else None,
                      # Since 0.2.2; the server reads a missing key as "unknown".
                      "enchant_id": link_enchant(it.get("itemLink")), **link_bonuses(it.get("itemLink"))})
    items.sort(key=lambda i: i["slot"])
    return items, ammo_item_id


def _professions(acct: Path, char: str) -> list[dict]:
    """The character's professions: Polestar's ranks, with DataStore_Crafts'
    caps (profession_caps), highest rank first."""
    profs: dict[int, dict] = {}
    pole = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar.lua")), None) or {}
    for key, c in ((((pole.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
        if isinstance(c, dict) and char_of(c.get("name") or str(key).split("-")[0]) == char:
            for sid, rank in (c.get("profs") or {}).items():
                if isinstance(sid, int) and isinstance(rank, (int, float)):
                    profs[sid] = {"skill_id": sid, "name": PROFESSIONS.get(sid), "rank": int(rank)}
    for sid, cap in profession_caps(acct, char).items():
        p = profs.setdefault(sid, {"skill_id": sid, "name": PROFESSIONS.get(sid), "rank": cap["rank"]})
        p.update(rank=max(p["rank"], cap["rank"]), cap=cap["cap"], cap_at=cap["cap_at"])
    return sorted((p for p in profs.values() if p["name"]), key=lambda p: (-(p["rank"] or 0), p["name"]))


def _spec(acct: Path, char: str, cls, gq: dict) -> tuple[str | None, str | None]:
    """(spec, the addon it came from): ForeverLevelingBiS's, else
    GearQuestForever's pick for the class."""
    spec = spec_from = None
    bis = next(iter(read_sv_versions(acct / "SavedVariables" / "ForeverLevelingBiS.lua")), None) or {}
    for key, c in (((bis.get("ForeverLevelingBiSDB") or {}).get("chars")) or {}).items():
        if char_of(str(key).split("-")[0]) == char and isinstance(c, dict) and isinstance(c.get("spec"), str):
            spec, spec_from = c["spec"], "ForeverLevelingBiS"
    if not spec and isinstance(cls, str):
        spec = ((gq.get("specPick") or {}).get(cls))
        spec_from = "GearQuestForever" if spec else None
    return spec, spec_from


def _wanted(gq: dict) -> list[dict]:
    """Upgrades the player chose to hunt in GearQuestForever:
    "gen:<class>:<item id>:<slot>:<level>:<spec>:<faction>" -> status."""
    wanted = []
    for key, h in (gq.get("hunts") or {}).items():
        parts = str(key).split(":")
        if len(parts) < 5 or not isinstance(h, dict) or h.get("status") != "tracked" or not parts[2].isdigit():
            continue
        info = item_info(int(parts[2]))
        wanted.append({**info, "slot_name": parts[3], "level": int(parts[4]) if parts[4].isdigit() else None})
    wanted.sort(key=lambda w: (w["level"] or 0, w["slot_name"]))
    return wanted


def _class_train_level(cdir: Path) -> dict:
    """Polestar's last class trainer visit: the level it was at (Engine.lua
    classTrainVisit, set when a class trainer's window opens)."""
    pcdb = next(iter(read_sv_versions(cdir / "Polestar.lua")), None) or {}
    visit = (pcdb.get("PolestarCharDB") or {}).get("classTrainVisit")
    return {"class_train_level": int(visit)} if isinstance(visit, (int, float)) and visit > 0 else {}


def gear_of(acct: Path, cdir: Path, char: str) -> dict | None:
    """The character sheet for one character, from the account's and the
    character's SavedVariables. None when no addon knows its gear or skills."""
    sheet = _syndicator_sheet(acct, char)
    det = (sheet or {}).get("details") or {}
    items, ammo_item_id = _equipped(sheet)
    professions = _professions(acct, char)
    cls = det.get("className")
    gq = (_first(*read_sv_versions(cdir / "GearQuestForever.lua")) or {}).get("GearQuestForeverCharDB") or {}
    spec, spec_from = _spec(acct, char, cls, gq)
    wanted = _wanted(gq)
    if not items and not professions and not ammo_item_id:
        return None
    recipes = recipes_of(acct, char)
    rated = [i["item_level"] for i in items if i["slot"] not in NO_ITEM_LEVEL and i["item_level"]]
    # Syndicator doesn't know the character: its equipment wasn't seen, so
    # `items` goes out (unknown), not as an empty list that reads "wears
    # nothing" and hides an earlier sheet's items (evidence property (d)).
    return {"items": items if sheet is not None else None, "professions": professions, "wanted": wanted,
            **({"ammo_item_id": ammo_item_id} if ammo_item_id else {}),
            "item_level": round(sum(rated) / len(rated), 1) if rated else None,
            "spec": spec.title() if isinstance(spec, str) else None,
            "spec_from": spec_from if isinstance(spec, str) else None,
            # Sex and guild come from Battle.net's profile (owner, 2026-11-20).
            "class": cls, "race": det.get("race"), "faction": det.get("faction"),
            **({"recipes": recipes} if recipes else {}),
            **_class_train_level(cdir)}


def datastore_crafts(acct: Path, char: str) -> dict | None:
    """The character's row of DataStore_Crafts (Altoholic's data store), or
    None. Its characters are keyed "Default.<realm>.<Name>" (DataStore.lua);
    one character can hold two keys (one with an empty realm,
    "Default..<Name>", seen 2026-11-23): the row DataStore updated last wins."""
    sv = acct / "SavedVariables"
    ids = next(iter(read_sv_versions(sv / "DataStore.lua")), None) or {}
    crafts = next(iter(read_sv_versions(sv / "DataStore_Crafts.lua")), None) or {}
    keys = ((ids.get("DataStore_CharacterIDs") or {}).get("Set")) or {}
    rows = crafts.get("DataStore_Crafts_Characters") or {}
    mine = [rows.get(v) for k, v in keys.items() if isinstance(k, str) and char_of(k.rsplit(".", 1)[-1]) == char]
    mine = [c for c in mine if isinstance(c, dict)]
    return max(mine, key=lambda c: c.get("lastUpdate") if isinstance(c.get("lastUpdate"), int | float) else 0,
               default=None)


def profession_caps(acct: Path, char: str) -> dict[int, dict]:
    """skill id -> {rank, cap, cap_at} from DataStore_Crafts: the game's own
    skill list (GetProfessions + GetProfessionInfo), rescanned at every login
    and skill-up and saved at logout. Ranks[slot] = rank + (max rank << 16),
    Indices = {profession name: slot} (DataStore_Crafts_Retail.lua
    SetProfessionRank); cap_at is the row's lastUpdate (unix seconds).
    The cap is the point: Polestar saves the rank only, and Polestar
    Recorder writes a skill record only when the list changes while it
    records, so a trainer visit it didn't see left an Expert enchanter
    told to train Expert (2026-11-24). Names are the English ones of
    PROFESSIONS: another client language finds none, and the server falls
    back to the Recorder and the trainer tiers."""
    c = datastore_crafts(acct, char)
    if not c:
        return {}
    by_name = {n.lower(): sid for sid, n in PROFESSIONS.items()}
    ranks = c.get("Ranks") or {}
    ranks = ranks if isinstance(ranks, dict) else dict(enumerate(ranks, 1))
    at = c.get("lastUpdate")
    out = {}
    for name, slot in (c.get("Indices") or {}).items():
        sid, v = by_name.get(str(name).lower()), ranks.get(slot)
        if sid is None or not isinstance(v, int) or v <= 0:
            continue
        rank, cap = v & 0xFFFF, v >> 16
        if cap:
            out[sid] = {"rank": rank, "cap": cap, "cap_at": int(at) if isinstance(at, int | float) else None}
    return out


def recipes_of(acct: Path, char: str) -> list[dict]:
    """The recipes the character knows, per profession, from DataStore_Crafts
    (Altoholic's data store): [{profession, known: [spell IDs], seen}].
    DataStore saves every recipe of a profession window the character opened,
    each as one number: bit 2 learned, bits 7 and up the recipe's spell ID
    (DataStore_Crafts_Retail.lua _GetRecipeInfo). A profession whose window
    was never opened lists none and is left out: unknown, not "unlearned".
    Its characters are keyed "Default.<realm>.<Name>" (DataStore.lua)."""
    c = datastore_crafts(acct, char)
    profs = (c or {}).get("Professions") or {}
    learned = journal_recipes(acct, char)
    out = []
    for p in (profs.values() if isinstance(profs, dict) else profs):
        if not isinstance(p, dict) or not isinstance(p.get("Name"), str):
            continue
        known, seen, listed = set(), 0, set()
        for cat in (p.get("Crafts") or {}).values():
            for v in (cat.values() if isinstance(cat, dict) else cat if isinstance(cat, list) else []):
                if isinstance(v, int) and v > 0:
                    seen += 1
                    listed.add(v >> 7)
                    if v >> 2 & 1:
                        known.add(v >> 7)
        # DataStore rescans a profession only when its window opens (TRADE_SKILL_SHOW): a pattern learned
        # since stays "unlearned" there until then (2026-12-10: three patterns learned at 11:13, still
        # unlearned at 11:14). ForeverDB_Helper's journal logs each learned recipe as it happens; a spell
        # this profession's list holds is learned.
        known |= learned & listed
        if seen:
            out.append({"profession": p["Name"], "known": sorted(known), "seen": seen})
    return sorted(out, key=lambda r: r["profession"])


def journal_recipes(acct: Path, char: str) -> set[int]:
    """The recipe spells ForeverDB_Helper's journal saw the character learn
    (journal["<first name>-<realm>"].entries, `k = "recipe"`, `spell`): its
    Journal.lua logs one on each recipe learned, whether or not a profession
    window opens. Every journal of the character's first name is read, as the
    gold ledger reads them (one character can hold a second, realm-less key,
    seen 2026-12-10). Empty without the addon or with a layout this reader
    doesn't know."""
    first = char.split("-")[0]
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua")[:1]:
        db = db.get("ForeverDBHelperDB")
        lay, _ = foreverdb_layout(db) if isinstance(db, dict) else (None, None)
        if not lay:
            return set()
        books = [b for k, b in db[lay["journal"]].items()
                 if isinstance(b, dict) and char_of(str(k).split("-")[0]) == first]
        return {int(r["spell"]) for b in books for r in _lua_list(b.get(lay["entries"]))
                if isinstance(r, dict) and r.get(lay["kind"]) == "recipe" and isinstance(r.get("spell"), int)
                and not isinstance(r.get("spell"), bool) and r["spell"] > 0}
    return set()


def extract_gear(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gear event per character each time its sheet changes (gear,
    skills, guild, tracked upgrades), for every character of the roster.
    The time is the character's logout snapshot in Polestar, when the game
    wrote these files, else the newest of the files read."""
    seen = state.setdefault("gear", {})
    logout: dict[str, float] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        for key, c in ((((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
            if isinstance(c, dict) and isinstance(c.get("seen"), (int, float)):
                ch = char_of(c.get("name") or str(key).split("-")[0])
                logout[ch] = max(logout.get(ch, 0), c["seen"])
    for char, c in sorted(chars.items()):
        # The character's own SavedVariables, when it has a folder.
        cdir = (c.get("folder") or acct / "-" / "-" / char) / "SavedVariables"
        g = gear_of(acct, cdir, char)
        if g is None:
            continue
        digest = hashlib.sha1(json.dumps(g, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        at, basis = logout.get(char), None  # the logout is in Polestar's content: exact
        if at is None:
            at, basis = dated(*observed(acct / "SavedVariables" / "Syndicator.lua", cdir / "Polestar.lua"))
        profs = ", ".join(f"{p['name']} {p['rank']}" for p in g["professions"])
        # The id is the occurrence (content and capture time), not the content
        # alone: a sheet worn again later is a second record, and readers keep
        # the newest copy of an id (review 2026-11-21, C; old ids:
        # wow_forever_coach.stores.record_id). A resend of this line keeps it.
        out.emit({"_time": iso(at), "feed": "wow-gear", "char": char,
                  "source_id": f"gear:{char}:{digest}:{int(at)}", "at_basis": basis,
                  "_msg": f"{char}: {len(g.get('items') or [])} items equipped"
                          + (f", item level {g['item_level']}" if g["item_level"] else "")
                          + (f"; {profs}" if profs else ""),
                  **g})


def _slots(containers):
    """Each filled slot of Syndicator's bags or bank: a Lua array of
    containers, each a Lua array of slots ({} when empty, else itemID,
    itemCount, itemLink...; Tracking/BagCache.lua)."""
    for bag in (containers.values() if isinstance(containers, dict) else containers or []):
        for it in (bag.values() if isinstance(bag, dict) else bag or []):
            if isinstance(it, dict) and isinstance(it.get("itemID"), int) and it["itemID"] > 0:
                yield it


def _item_ids(containers) -> list[int]:
    """The item IDs in Syndicator's bags or bank (_slots), sorted."""
    return sorted({it["itemID"] for it in _slots(containers)})


def _item_counts(containers) -> list[list[int]]:
    """[[item ID, count], ...] in Syndicator's bags or bank, sorted by ID:
    each item's itemCount summed over its stacks and containers. A slot
    without a count holds one."""
    n: dict[int, int] = {}
    for it in _slots(containers):
        c = it.get("itemCount")
        n[it["itemID"]] = n.get(it["itemID"], 0) + (c if isinstance(c, int) and c > 0 else 1)
    return [[i, n[i]] for i in sorted(n)]


def inventory_of(acct: Path, char: str) -> dict | None:
    """Which items the character holds in its bags and its bank, by ID
    (`bags`, `bank`) and with counts (`bags_n`, `bank_n`), from Syndicator (the bank as it was the last time the character opened
    it). None when Syndicator doesn't know the character or hasn't scanned
    its bags yet (no containers); empty lists when it holds nothing. `bank`
    None (left out of the event) when Syndicator holds no bank containers:
    a bank never opened is unknown, and an empty list would read as "holds
    nothing" and erase an earlier read (evidence properties (d), (e)).
    `bank_n` goes with `bank`: None (left out) whenever it is."""
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") or {}
        if isinstance(det, dict) and char_of(str(det.get("character") or "")) == char:
            if not c.get("bags"):
                return None
            bank = c.get("bank") or None
            return {"bags": _item_ids(c.get("bags")), "bank": _item_ids(bank) if bank else None,
                    "bags_n": _item_counts(c.get("bags")), "bank_n": _item_counts(bank) if bank else None}
    return None


def extract_inventory(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-bags event per character each time what its bags or bank
    hold changes (the item IDs or their counts): what it has, for
    "obtained" next to a dungeon's drops, and how many. `bags`/`bank` stay
    ID lists for servers before the counts; `bags_n`/`bank_n` are
    [item ID, count] pairs. No links."""
    seen = state.setdefault("bags", {})
    for char in sorted(chars):
        inv = inventory_of(acct, char)
        if inv is None:
            continue
        digest = hashlib.sha1(json.dumps(inv, sort_keys=True).encode()).hexdigest()[:12]
        previous = seen.get(char)
        parts = {k: hashlib.sha1(json.dumps(inv[k + "_n"]).encode()).hexdigest()[:12]
                 for k in ("bags", "bank") if inv[k] is not None}
        # Older shippers kept one digest for both containers. Seed the
        # separate markers without re-dating the last observation.
        known = previous if isinstance(previous, dict) else {}
        seen[char] = {**known, **parts}
        changed = [k for k, value in parts.items() if value != known.get(k)]
        if previous == digest or not changed:
            continue
        at, basis = dated(*observed(acct / "SavedVariables" / "Syndicator.lua"))
        fields = {field: inv[field] if k in changed else None for k in ("bags", "bank") for field in (k, k + "_n")}
        # Keep the content ID stable when an old archive has only the commit's
        # time. Readers use _time alongside this ID for repeated observations.
        out.emit({"_time": iso(at), "feed": "wow-bags", "char": char, "source_id": f"bags:{char}:{digest}",
                  "at_basis": basis,
                  "_msg": f"{char}: " + ", ".join(f"{len(inv[k])} items in {k}" for k in changed),
                  **fields})
