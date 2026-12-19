"""The character sheet and the bags: the newest gear sheet from the
shipper's feeds (Polestar, Battle.net, Syndicator), the bags and bank it
holds, and the rows the stores keep of both.
"""

from __future__ import annotations

import json

from wowstats import (
    forever,
    quests,
    stores,
)
from wowstats import items as itemnames
from wowstats.gear.refdata import reference
from wowstats.gear.tables import SLOT_NAMES
from wowstats.stores import PLAYER_LEVEL_KINDS, parse_t


def sheet_has_items(row: dict | None) -> bool:
    """The shipper's gear event lists equipped items. Without Syndicator it
    still sends one, with the professions and no item (2026-11-20);
    Altoholic's and ForeverDB's worn items come as rows of their own
    (worn_rows)."""
    return any(isinstance(i, dict) and _num(i.get("item_id")) for i in _jlist((row or {}).get("items")))


# --- the character sheet -----------------------------------------------------


def _jlist(v) -> list:
    if isinstance(v, list):
        return v
    try:
        v = json.loads(v or "[]")
    except (TypeError, ValueError):
        return []
    return v if isinstance(v, list) else []


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def sheet(row: dict, fallback: dict | None = None) -> dict:
    """advise()'s sheet from a stored wow-gear event (its lists arrive as
    JSON strings); class, race and faction fall back to `fallback`."""
    fb = fallback or {}
    items = [i for i in _jlist(row.get("items")) if isinstance(i, dict)]
    for i in items:
        for k in ("slot", "item_id"):
            i[k] = _num(i.get(k))
    return {
        "items": items,
        "professions": [p for p in _jlist(row.get("professions")) if isinstance(p, dict)],
        "spec": row.get("spec") or None, "spec_from": row.get("spec_from") or None,
        # Talents come from Battle.net only (Views puts them in); an old
        # sheet's SimBench `talents` stays stored, unread.
        "talents": None,
        "recipes": [r for r in _jlist(row.get("recipes")) if isinstance(r, dict)],
        "class": row.get("class") or fb.get("class"), "race": row.get("race") or fb.get("race"),
        "faction": row.get("faction") or fb.get("faction"),
    }


# What a sheet or a bags event may lack and an older one still says: a
# shipper from 0.7.0 leaves `items` out when Syndicator didn't know the
# character on that run, and `bank` when Syndicator holds no bank (never
# opened, or its cache lost). Older shippers sent [] for both.
SHEET_PARTS = ("items",)
BAGS_PARTS = ("bags", "bank")
# Each part's counts ([item ID, count] pairs, shippers after 0.11.2) ride with
# its ID list in the same event: read from the row the list came from,
# never a part of their own (coverage.py counts the lists only).
BAGS_COUNTS = {"bags": "bags_n", "bank": "bank_n"}
# The stored events the advice needs, after a character filter: the sheet
# in force and, for each part, the newest sheet that has it
# (stores.in_force), for pick_sheet; the bags and bank in force, for
# advise(held=...) through newest_bags.
SHEET_FIELDS = "_time, at_basis, source_id, items, professions, recipes, spec, spec_from, class, race, faction"
HELD_FIELDS = "_time, at_basis, source_id, feed, bags, bank, bags_n, bank_n"


# Worn items come from three addons, each read apart (owner, 2026-11-29:
# Altoholic's replace Syndicator's on the suggested list): Syndicator's
# sheet (wow-gear, no `source`), Altoholic's DataStore_Inventory (wow-gear
# with source altoholic: the items and their item level, nothing else) and
# ForeverDB's armory snapshot (wow-foreverdb kind gear: [[slot, item id,
# enchant id, item level]], every worn slot). pick_sheet takes the items of
# the newest read of any of them, the state history's rule (the newest
# information first: wowstats.analysis.state._rank), and the rest of the
# sheet (professions, spec, class) from the newest Polestar/Syndicator
# sheet; where the sources' newest reads differ on a slot it says so with
# both (`items_differ`).
ITEMS_ONLY = ("altoholic", "foreverdb")
WORN_NAMES = {"syndicator": "Syndicator", "altoholic": "Altoholic", "foreverdb": "ForeverDB"}
FDB_GEAR = 'feed:="wow-foreverdb" kind:="gear"'


def worn_source(r: dict) -> str:
    """Which addon a worn-items row came from: Syndicator's sheets carry no `source`."""
    s = r.get("source")
    return s if s in ITEMS_ONLY else "syndicator"


def foreverdb_gear_row(r: dict) -> dict:
    """ForeverDB's armory snapshot as a wow-gear row with items only (the
    shape build_gear and advise read): names and quality from the item
    tables, the item level ForeverDB saved."""
    ref = reference()
    items = []
    for x in _jlist(r.get("items")):
        if not (isinstance(x, list) and len(x) >= 2 and isinstance(_num(x[0]), int) and isinstance(_num(x[1]), int)):
            continue
        slot, iid = _num(x[0]), _num(x[1])
        info = ref.item(iid) or {}
        try:
            name, quality = itemnames.shared().get(iid)
        except Exception:  # noqa: BLE001 - no name is no reason to lose the slot
            name, quality = None, None
        ench = _num(x[2]) if len(x) > 2 else None
        ilvl = _num(x[3]) if len(x) > 3 else None
        details = x[4] if len(x) > 4 and isinstance(x[4], dict) else {}
        items.append({"slot": slot, "slot_name": SLOT_NAMES.get(slot), "item_id": iid,
                      **({"bonus_ids": details["bonus_ids"]} if isinstance(details.get("bonus_ids"), list) else {}),
                      "name": details.get("name") or name or forever.item_name(iid),
                      "quality": quality if quality is not None else info.get("quality"),
                      "item_level": ilvl or info.get("ilvl"), "req_level": info.get("req"),
                      "enchant_id": ench if isinstance(ench, int) else None})
    rated = [i["item_level"] for i in items if i["slot"] not in (4, 19) and i["item_level"]]
    return {k: r[k] for k in ("_time", "_t", "at_basis", "source_id", "char") if k in r} | {
        "feed": "wow-gear", "source": "foreverdb", "items": items,
        "item_level": round(sum(rated) / len(rated), 1) if rated else None}


def worn_rows(rows: list[dict]) -> list[dict]:
    """The rows pick_sheet reads among one character's stored events: every
    wow-gear row, and ForeverDB's armory snapshots as wow-gear rows."""
    fdb = [foreverdb_gear_row(r) for r in rows if r.get("feed") == "wow-foreverdb" and r.get("kind") == "gear"]
    return [r for r in rows if r.get("feed") == "wow-gear"] + [r for r in fdb if r["items"]]


def sheet_rows(read, cf: str, fields: str = SHEET_FIELDS) -> list[dict]:
    """The gear sheet's rows in force for pick_sheet: Syndicator's and
    Polestar's sheets (stores.in_force), and the newest items of Altoholic
    and of ForeverDB."""
    tail = f"| {stores.SNAPSHOT_SORT} | limit 1"
    rows = stores.in_force(read, f'feed:="wow-gear" {cf} -source:="altoholic"', fields, SHEET_PARTS)
    rows += read(f'feed:="wow-gear" {cf} source:="altoholic" items:* | fields _time, at_basis, source_id, source, '
                 f'items, item_level {tail}')
    return rows + worn_rows(read(f'{FDB_GEAR} {cf} items:* | fields _time, at_basis, source_id, feed, kind, items '
                                 f'{tail}'))


def held_rows(read, cf: str) -> list[dict]:
    """The bags and bank rows in force (stores.in_force) for newest_bags."""
    return stores.in_force(read, f'feed:="wow-bags" {cf}', HELD_FIELDS, BAGS_PARTS)


def _worn(r: dict) -> dict[int, int]:
    return {s: i for x in _jlist(r.get("items")) if isinstance(x, dict)
            and isinstance(s := _num(x.get("slot")), int) and isinstance(i := _num(x.get("item_id")), int)}


def items_differ(rows: list[dict]) -> list[dict]:
    """The slots where the newest worn items of two sources differ:
    [{slot, slot_name, values: [{source, name, item_id}]}], a source that
    lists nothing in a slot saying null. One source, or all agreeing: []."""
    newest: dict[str, dict] = {}
    for r in sorted((r for r in rows if sheet_has_items(r)), key=stores.snapshot_rank, reverse=True):
        newest.setdefault(worn_source(r), r)
    if len(newest) < 2:
        return []
    worn = {s: _worn(r) for s, r in newest.items()}
    out = []
    for slot in sorted(set().union(*worn.values())):
        got = {s: w.get(slot) for s, w in worn.items()}
        if len(set(got.values())) > 1:
            out.append({"slot": slot, "slot_name": SLOT_NAMES.get(slot), "values": [
                {"source": s, "name": WORN_NAMES[s], "item_id": got[s]} for s in sorted(got)]})
    return out


def pick_sheet(rows: list[dict]) -> dict | None:
    """The gear sheet in force among wow-gear rows (worn_rows, sheet_rows),
    None without one: the newest Polestar/Syndicator sheet, with the items
    of the newest read of any source (`items_from`: its addon) and
    `items_differ` where two sources' newest reads disagree."""
    full = [r for r in rows if r.get("source") not in ITEMS_ONLY]
    sheet = stores.newest_with(full or rows, ())
    if sheet:
        items_row = stores.part_rows(rows, SHEET_PARTS).get("items")
        if items_row:
            sheet["items"] = items_row["items"]
            sheet["part_at"] = {"items": items_row.get("_time")}
            sheet["items_from"] = worn_source(items_row)
            if items_row.get("item_level") not in (None, ""):
                sheet["item_level"] = items_row["item_level"]
            sheet["items_differ"] = items_differ(rows)
        else:
            sheet.pop("items", None)
        # Ammo belongs to the very same observation as the outfit. A later
        # professions-only row can carry that outfit forward; changing or
        # emptying the ammo slot on a newer outfit supersedes the old stack
        # (Altoholic and ForeverDB save no ammo: their newer read drops it).
        if (items_row or {}).get("ammo_item_id"):
            sheet["ammo_item_id"] = items_row["ammo_item_id"]
        else:
            sheet.pop("ammo_item_id", None)
    return sheet or None


def _json_list(v):
    """A list as the store holds it (a JSON string after /ingest), else None."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return v if isinstance(v, list) else None


def item_counts(v) -> dict[int, int] | None:
    """A wow-bags `bags_n`/`bank_n` ([[item ID, count], ...]) -> {item ID:
    count}, None when the event has none (a shipper before the counts):
    unknown, never zero."""
    pairs = _json_list(v)
    if pairs is None:
        return None
    out: dict[int, int] = {}
    for p in pairs:
        if isinstance(p, list) and len(p) == 2 and isinstance(i := _num(p[0]), int) \
                and isinstance(n := _num(p[1]), int) and n > 0:
            out[i] = out.get(i, 0) + n
    return out


def newest_bags(rows: list[dict]) -> dict | None:
    """The newest wow-bags event's items ({bags, bank, counts, t, at}),
    None when the shipper never sent one (before 0.3.2, or no Syndicator).
    `bags`/`bank` are sorted item IDs; `counts` is {bags, bank}: each
    {item ID: count} from the same event as its list, None when that event
    has no counts (a shipper before them) or the list itself is unknown.
    `t` is the newest event's time, `at` each part's own ({bags, bank}:
    _time): a bank from an older event keeps that event's time (review 6)."""
    mine = [r for r in rows if r.get("feed") == "wow-bags"]
    r = stores.newest_with(mine, BAGS_PARTS)
    if not r:
        return None
    src = stores.part_rows(mine, BAGS_PARTS)
    ids, counts = {}, {}
    for k in BAGS_PARTS:
        v = _json_list(r.get(k))
        # Never read (no list): unknown, not empty (evidence property (e)).
        ids[k] = sorted({int(n) for x in v if isinstance(n := _num(x), int)}) if v is not None else None
        counts[k] = item_counts((src.get(k) or {}).get(BAGS_COUNTS[k])) if ids[k] is not None else None
    return {**ids, "counts": counts, "t": parse_t(r.get("_time")).timestamp(), "at": dict(r.get("part_at") or {})}


def held_items(held: dict | None) -> list[dict]:
    """One row per item the bags or the bank hold (newest_bags' answer):
    {item_id, name, bags, bank, total}, by item id. `bags`/`bank` are the
    counts there (0 when the list is known and lacks it), None when that
    container's counts are unknown (a shipper before them, or a bank never
    opened). `total` is bags + bank over the containers read; None when a
    container read has no counts."""
    if not held:
        return []
    counts = held.get("counts") or {}
    ids = sorted(set(held.get("bags") or ()) | set(held.get("bank") or ()))
    out = []
    for i in ids:
        row = {"item_id": i, "name": forever.item_name(i)}
        known = True
        for k in BAGS_PARTS:
            c = counts.get(k)
            if held.get(k) is None:
                row[k] = None
            elif c is None:
                row[k] = None if i in held[k] else 0
                if row[k] is None:
                    known = False
            else:
                # In the list but not in the counts: one (a slot without a count).
                row[k] = c.get(i, 1 if i in held[k] else 0)
        row["total"] = (row["bags"] or 0) + (row["bank"] or 0) if known else None
        out.append(row)
    return out


def counts_known(held: dict | None) -> bool:
    """Whether every item held has its count: the bags read, and each container read either counted or empty
    (a bank opened with nothing in it has no counts to send, and nothing to count). The one answer for the
    inventory, the holdings (wowstats.holdings) and the professions' bags: they said false and true of the same
    bags (an empty bank read without counts)."""
    if not held or held.get("bags") is None:
        return False
    return all(r["total"] is not None for r in held_items(held))


def held_where(held: dict | None) -> dict[int, str]:
    """item ID -> "bags" or "bank" from a wow-bags event's lists
    (wowstats.plan.facts.newest_bags' shape); the bags win when both hold it."""
    out: dict[int, str] = {}
    for k in ("bank", "bags"):
        for i in (held or {}).get(k) or []:
            if (n := _num(i)) is not None:
                out[int(n)] = k
    return out


def _when(r: dict):
    return str(r.get("_time") or r.get("_t") or "")


def _ints(v) -> list:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _int_or_none(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def standings_of(rows: list[dict]) -> tuple[dict | None, int | None]:
    """(reputations, PvP rank) from the character's events: {faction id:
    (reaction 1-8, points from the start of Neutral)}, the newest of the
    Recorder's rep records (kind rep) and Altoholic's snapshots (kind reps)
    per faction, None when neither sent any. The PvP rank is the newest
    wow-foreverdb kind pvp event (the game's own number, from Syndicator's or
    Altoholic's currency 3473 or ForeverDB's armory snapshot, so it wins);
    without one, 0 when Altoholic's lifetime
    honorable kills are 0, else None (unknown)."""
    seen: dict[int, tuple] = {}
    any_reps = False
    hk = None
    rank = None
    candidates = (r for r in rows if r.get("kind") in ("rep", "reps", "stats", "pvp"))
    for r in sorted(candidates, key=_when):
        if r.get("feed") == "wow-recorder" and r.get("kind") == "rep":
            any_reps = True
            fid, reaction = _int_or_none(r.get("faction_id")), _int_or_none(r.get("reaction"))
            if fid is not None and reaction is not None:
                seen[fid] = (reaction, _int_or_none(r.get("standing")))
        elif r.get("feed") == "wow-altoholic" and r.get("kind") == "reps":
            any_reps = True
            for f in _ints(r.get("factions")):
                if isinstance(f, list) and len(f) == 3:
                    fid, reaction, pts = (_int_or_none(x) for x in f)
                    if fid is not None and reaction is not None:
                        seen[fid] = (reaction, pts)
        elif r.get("feed") == "wow-altoholic" and r.get("kind") == "stats":
            v = _int_or_none(r.get("honorable_kills"))
            if v is not None:
                hk = v
        elif r.get("feed") == "wow-foreverdb" and r.get("kind") == "pvp":
            v = _int_or_none(r.get("pvp_rank"))
            if v is not None and 0 <= v <= 14:
                rank = v
    if rank is None and hk == 0:
        rank = 0
    return (seen if any_reps else None), rank


def favor_of(rows: list[dict]) -> int | None:
    """The Merchant's Favor the character holds: the newest wow-foreverdb kind favor event (currency 3402 from
    Altoholic's or Syndicator's save, shipper extract_favor); None when no addon recorded it."""
    got = latest = None
    for r in rows:
        if r.get("feed") == "wow-foreverdb" and r.get("kind") == "favor":
            v = _int_or_none(r.get("merchant_favor"))
            when = _when(r)
            if v is not None and v >= 0 and (latest is None or when >= latest):
                got, latest = v, when
    return got


def newest_sheet(rows: list[dict], battlenet=None) -> tuple[dict, int, str | None, set] | None:
    """(sheet, level, zone, quests done: wowstats.quests) from one character's stored
    events (wowstats.analysis.prep.query), or None without a sheet or a level."""
    def newest(pred):
        return stores.newest([r for r in rows if pred(r)]) or None

    g = pick_sheet(worn_rows(rows))
    # The character's own level: Polestar's sheet, a ding or a session
    # record. Any Recorder event's `level` once put the advice at a guard's
    # 55 for a level-33 character (a kill's is the creature's): BiS from 20
    # levels up, every badge on the Dungeons panel a third of the doll's.
    lv = newest(lambda r: (r.get("feed") == "wow-character" or (
        r.get("feed") == "wow-recorder" and r.get("kind") in PLAYER_LEVEL_KINDS)) and _num(r.get("level")))
    if g is None or lv is None:
        return None
    zone = newest(lambda r: r.get("feed") in ("wow-recorder", "wow-character") and r.get("zone"))
    who = newest(lambda r: r.get("feed") == "wow-recorder" and r.get("kind") == "session") or {}
    done = set(quests.completed(rows, battlenet=battlenet))
    out = sheet(g, who)
    out["reps"], out["pvp_rank"] = standings_of(rows)
    out["favor_held"] = favor_of(rows)
    return out, int(_num(lv.get("level"))), (zone or {}).get("zone"), done
