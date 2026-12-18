from __future__ import annotations

from pathlib import Path

from .common import log
from .events import PLAYER_KEYS, Out, char_of, iso, player_of, valid_char
from .lua import _lua_list, read_sv_versions
from .recorder import EVENT_BASE

# ForeverDB_Helper (ForeverDB.net's companion addon, 1.7+, optional): its
# journal, ForeverDBHelperDB.journal["<first name>-<realm>"].entries, gets a
# `k = "player"` entry for each party or raid member on GROUP_ROSTER_UPDATE,
# once per player per day (Journal.lua captureGroup), when the group forms:
# at the entrance or in town, so `instance` is rarely set. The only addon that
# saves who you grouped with. Sent as wow-player, PLAYER_KEYS only: the name,
# level, class, race, role, the zone and, inside a dungeon or raid, that
# instance, and `guildmate`. Never the entry's realm, guild, map id or group
# size, and nothing else of the journal (notes, sessions); its gold ledger is
# extract_foreverdb_gold's.
FDBH_ROLES = {"TANK": "tank", "HEALER": "healer", "DAMAGER": "damage"}
# The journal's layouts this reader knows, by ForeverDBHelperDB.schema: where
# each fact of a groupmate is (Journal.lua captureGroup) and where the
# character's own guild is (captureGuild: `snap.guild` = {guild, rank, index}
# as the journal last saw it, a `k = "guild"` entry each time it changed:
# `what` join, leave, change or promotion, `guild` the new one, or the one
# left). Schema 1 is what 1.7.4 to 1.9.0 write (1.9.0, 2026-12-01: the same
# keys as 1.7.4; its new runs, share and sync sections hold no groupmate).
# A schema not listed is read for nothing and said in the log
# (foreverdb_layout).
FDBH_LAYOUTS = {
    1: {"journal": "journal", "entries": "entries", "kind": "k", "player": "player", "guild_kind": "guild",
        "name": "name", "t": "t", "level": "level", "class": "class", "race": "race", "role": "role",
        "zone": "zone", "instance": "instance", "guild": "guild", "what": "what", "snap": "snap"},
}


def _str(v) -> str | None:
    return v if isinstance(v, str) and v else None


def _own_guild(book: dict, t: float, lay: dict) -> str | None:
    """The character's own guild at `t` as its journal says it: "" in none,
    None when the journal can't tell (a `change` is its oldest guild entry
    and `t` is before it, or no snapshot). Never a roster."""
    changes = [e for e in _lua_list(book.get(lay["entries"]))
               if isinstance(e, dict) and e.get(lay["kind"]) == lay["guild_kind"]
               and isinstance(e.get(lay["t"]), (int, float)) and isinstance(e.get(lay["guild"]), str)]
    if changes:
        first = changes[0]
        what = first.get(lay["what"])
        now = "" if what == "join" else first[lay["guild"]] if what in ("leave", "promotion") else None
    else:
        snap = ((book.get(lay["snap"]) or {}).get(lay["guild"]))
        now = snap.get(lay["guild"]) if isinstance(snap, dict) and isinstance(snap.get(lay["guild"]), str) else None
    for e in changes:
        if e[lay["t"]] > t:
            break
        now = "" if e.get(lay["what"]) == "leave" else e[lay["guild"]]
    return now


def _guildmate(e: dict, book: dict, t: float, lay: dict) -> bool | None:
    """Whether a groupmate was in the character's guild, as the journal
    states both at that time: True or False, None when it can't tell. The
    helper writes a groupmate's guild only when the game gave one (no key:
    no guild, or not read), so a groupmate without one is None. So is a
    character without one: the journal writes a `leave` and a `join` a
    second or two apart at most logins (the game hasn't loaded the guild
    yet; 28 such pairs in the owner's two journals, 1 Dec 2026)."""
    theirs = _str(e.get(lay["guild"]))
    mine = _own_guild(book, t, lay)
    if not theirs or not mine:
        return None
    return theirs == mine


def foreverdb_layout(db: dict) -> tuple[dict | None, str | None]:
    """(the layout of this ForeverDBHelperDB, None and why when this reader
    doesn't know it)."""
    schema = db.get("schema")
    lay = FDBH_LAYOUTS.get(schema) if isinstance(schema, int) and not isinstance(schema, bool) else None
    if lay is None:
        return None, f"schema {schema!r}, known: {sorted(FDBH_LAYOUTS)}"
    if not isinstance(db.get(lay["journal"]), dict):
        return None, "no journal table"
    return lay, None


def extract_foreverdb_groups(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-player event per groupmate ForeverDB_Helper's journal names,
    for the roster's characters: context `dungeon` inside an instance, else
    `grouped`; source `foreverdb-helper`. A journal is keyed by the first
    name only (UnitName on Forever): one that matches two characters of the
    roster is skipped rather than guessed. A level of 0 is the game's for a
    unit it hadn't loaded (out of range): sent as no level. Once a run, the
    log says when the newest file is in a layout this reader doesn't know,
    or when none of its groupmates has the facts the layout puts there."""
    seen = state.setdefault("fdbh_players", [])
    done = set(seen)
    by_first: dict[str, list[str]] = {}
    for c in chars:
        by_first.setdefault(c.split("-")[0], []).append(c)
    checked = False
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua"):
        db = db.get("ForeverDBHelperDB")
        if not isinstance(db, dict):
            continue
        lay, why = foreverdb_layout(db)
        books = mates = bare = 0
        for key, book in (db.get(lay["journal"]) if lay else {}).items():
            mine = by_first.get(char_of(str(key).split("-")[0]), [])
            if not isinstance(book, dict):
                continue
            books += 1
            for e in _lua_list(book.get(lay["entries"])):
                if not isinstance(e, dict) or e.get(lay["kind"]) != lay["player"] or not _str(e.get(lay["name"])):
                    continue
                t, level = e.get(lay["t"]), e.get(lay["level"])
                if not isinstance(t, (int, float)) or isinstance(t, bool):
                    continue
                mates += 1
                bare += not _str(e.get(lay["class"]))
                if len(mine) != 1:
                    continue
                char = mine[0]
                player = player_of(e[lay["name"]])[0]
                if not valid_char(player) or player in chars:
                    continue
                sid = f"player:foreverdb-helper:{player}:{int(t)}"
                if sid in done:
                    continue
                done.add(sid)
                seen.append(sid)
                inst = e.get(lay["instance"]) is True
                zone = _str(e.get(lay["zone"]))
                ctx = "dungeon" if inst else "grouped"
                ev = {"_time": iso(t), "feed": "wow-player", "char": char, "source_id": sid,
                      "_msg": f"{ctx} {player}" + (f" in {zone}" if zone else ""),
                      "player": player, "context": ctx, "source": "foreverdb-helper", "zone": zone,
                      "dungeon": zone if inst else None,
                      "level": level if isinstance(level, int) and not isinstance(level, bool) and level > 0 else None,
                      "class": _str(e.get(lay["class"])), "race": _str(e.get(lay["race"])),
                      "role": FDBH_ROLES.get(e.get(lay["role"])), "guildmate": _guildmate(e, book, t, lay)}
                out.emit({k: v for k, v in ev.items() if v is not None and (k in EVENT_BASE or k in PLAYER_KEYS)})
        if not checked:  # the newest file says the layout; the .bak is the same helper's or an older one's
            checked = True
            if why is None and mates and bare == mates:
                why = "no groupmate has a class"
            if why:
                log(f"ForeverDB_Helper journal: {books} journals read, {mates} groupmates, {bare} without class: "
                    f"layout not recognised ({why}); update the shipper")


# Where the gold went (owner, 2026-12-06: "sold vs bought plus a ledger of
# where the gold went"). Two addons already save it; nothing else the kit
# reads does (Auctionator's AUCTIONATOR_POSTING_HISTORY holds only what it
# posted, DataStore_Mails and DataStore_Auctions only what is still in the
# mailbox or up for sale, Syndicator the same).
#
# - ForeverDB_Helper 1.7+ (Journal.lua, PLAYER_MONEY): journal[<book>].ledger
#   = {{id, t, delta, before, after, where, sourceKnown, lv, k = "gold"}},
#   one row per change of money, the newest MAX_LEDGER (4000) kept. `where`
#   is the window open at that moment (MERCHANT_SHOW vendor, TRAINER_SHOW
#   trainer, AUCTION_HOUSE_SHOW ah, MAIL_SHOW mail, TAXIMAP_OPENED flight,
#   LOOT_OPENED loot, QUEST_COMPLETE or QUEST_TURNED_IN quest, a bank other),
#   "other" with sourceKnown false when none was. An auction sale arrives as
#   mail, so it is a `mail` row; a repair is a `vendor` row.
# - ForeverDB 0.76+ (Market.lua), only with its "Keep a profit and loss
#   ledger from my mail" setting (mkLedger) on: ForeverDB_DB.myLedger =
#   {{t, type = sale|buy|expired|cancelled|outbid, item, name, q, price,
#   deposit, cut, house}}, read from the auction house's mail
#   (GetInboxInvoiceInfo: price, deposit and the house's cut). Account-wide,
#   by house ("<realm>|<A|H|N>"); never the buyer or seller.
#
# Sent as wow-gold: kind `move` (GOLD_KEYS["move"]) and kind `auction`
# (GOLD_KEYS["auction"]). Never the house's realm, the journal's notes,
# sessions or anything else. An older server stores the feed as it came
# (wow_forever_coach/otherplayers.py screens unknown feeds through unchanged).
GOLD_KEYS = {
    "move": frozenset({"source", "delta_copper", "before_copper", "after_copper", "where", "source_known", "level"}),
    "auction": frozenset({"source", "outcome", "item_id", "item_name", "qty", "price_copper", "deposit_copper",
                          "cut_copper"}),
}
GOLD_WHERE = frozenset({"vendor", "trainer", "ah", "mail", "flight", "loot", "quest", "other"})
AUCTION_OUTCOMES = frozenset({"sale", "buy", "expired", "cancelled", "outbid"})
AUCTION_SENT_KEEP = 4000  # ids remembered: ForeverDB keeps 2000 rows, 90 days
# The gold ledgers' reader. 2: a character's journals read as one ledger, and
# auction rows alike to the second each sent; a state below it reads both
# ledgers once more from their oldest row (extract_foreverdb_gold).
GOLD_READER = 2


def _copper(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _gold_books(db: dict, lay: dict, chars: dict[str, dict]) -> dict[str, list[dict]]:
    """The gold rows of each roster character's journals, read as one ledger;
    a first name two characters share: skipped."""
    by_first: dict[str, list[str]] = {}
    for c in chars:
        by_first.setdefault(c.split("-")[0], []).append(c)
    books: dict[str, list[dict]] = {}
    for key, book in db[lay["journal"]].items():
        mine = by_first.get(char_of(str(key).split("-")[0]), [])
        if len(mine) != 1 or not isinstance(book, dict):
            continue
        books.setdefault(mine[0], []).extend(
            r for r in _lua_list(book.get("ledger")) if isinstance(r, dict) and r.get("k", "gold") == "gold"
            and isinstance(r.get("t"), (int, float)) and not isinstance(r.get("t"), bool)
            and _copper(r.get("delta")) is not None)
    return books


def _gold_moves(char: str, rows: list[dict], marks: dict, out: Out) -> None:
    """A character's ledger rows newer than its mark, one wow-gold `move` each."""
    last = tuple(marks.get(char) or (0, 0))
    for r in sorted(rows, key=lambda r: (r["t"], _copper(r.get("id")) or 0)):
        at = (int(r["t"]), _copper(r.get("id")) or 0)
        if at <= last:
            continue
        where = r.get("where") if r.get("where") in GOLD_WHERE else "other"
        known = r.get("sourceKnown") is True
        out.emit({"_time": iso(r["t"]), "feed": "wow-gold", "kind": "move", "char": char,
                  "source_id": f"gold:foreverdb-helper:{char}:{at[0]}:{at[1]}",
                  "_msg": f"{r['delta']:+d} copper at {where if known else 'no window'}",
                  "source": "foreverdb-helper", "delta_copper": r["delta"],
                  "before_copper": _copper(r.get("before")), "after_copper": _copper(r.get("after")),
                  "where": where, "source_known": known, "level": _copper(r.get("lv"))})
        last = max(last, at)
    if last != (0, 0):
        marks[char] = list(last)


def _auction_char(r: dict, chars: dict[str, dict]) -> str | None:
    """The roster's highest-level character of the house's faction. The
    client's realm folder isn't the realm's name, so the house's side alone
    picks the character."""
    faction = {"A": "alliance", "H": "horde"}.get(str(r.get("house") or "").rpartition("|")[2])
    here = [c for c, v in chars.items()
            if faction is None or str(v.get("faction") or "").lower() in ("", faction)]
    return max(here, key=lambda c: (_copper(chars[c].get("level")) or 0, c)) if here else None


def _auction_rows(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gold `auction` per row of ForeverDB's mail ledger not sent yet."""
    sent = state.setdefault("fdb_auctions", [])
    done = set(sent)
    alike: dict[str, int] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")[:1]:
        led = _lua_list((db.get("ForeverDB_DB") or {}).get("myLedger")) if isinstance(db, dict) else []
        for r in led:
            if not isinstance(r, dict) or r.get("type") not in AUCTION_OUTCOMES:
                continue
            t = r.get("t")
            if not isinstance(t, (int, float)) or isinstance(t, bool):
                continue
            char = _auction_char(r, chars)
            if char is None:
                continue
            item, q = _copper(r.get("item")) or 0, max(1, _copper(r.get("q")) or 1)
            price = _copper(r.get("price")) or 0
            sid = f"auction:foreverdb:{int(t)}:{r['type']}:{item or r.get('name')}:{q}:{price}"
            alike[sid] = alike.get(sid, 0) + 1
            if alike[sid] > 1:
                sid += f":{alike[sid]}"
            if sid in done:
                continue
            done.add(sid)
            sent.append(sid)
            name = r.get("name") if isinstance(r.get("name"), str) else None
            out.emit({"_time": iso(t), "feed": "wow-gold", "kind": "auction", "char": char, "source_id": sid,
                      "_msg": f"auction {r['type']}: {q} x {name or item} for {price} copper",
                      "source": "foreverdb", "outcome": r["type"], "item_id": item or None,
                      "item_name": name[:80] if name else None, "qty": q, "price_copper": price,
                      "deposit_copper": _copper(r.get("deposit")), "cut_copper": _copper(r.get("cut"))})
    del sent[:-AUCTION_SENT_KEEP]


def extract_foreverdb_gold(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gold `move` per change of money ForeverDB_Helper's ledger
    holds, for the roster's characters, newer than the last one sent (a
    journal matched by first name like extract_foreverdb_groups; two
    characters with that first name: skipped). Then one wow-gold `auction`
    per row of ForeverDB's mail ledger, for the roster's highest-level
    character of that house's realm and faction (the ledger is the
    account's; it doesn't say which character's mail it read).

    A character can have several journals (the Helper keys a book
    "<first name>-<realm>" and kept the older "<first name>-" one): their
    rows are read as one ledger under one mark, so the older book's rows
    are not hidden behind the newer book's mark (2026-12-06: 989 rows of
    24-26 Nov never sent). Two rows of the auction ledger
    alike to the second (two of the same item sold for the same price) are
    two events: the second and later ones carry their rank in the id.

    A shipper whose state predates GOLD_READER reads both ledgers once
    more from their oldest row (no flag needed): the ids are the rows', so
    the server keeps each row once (wow_forever_coach.analysis.prep _gold_ledger)."""
    if state.get("gold_reader", 0) < GOLD_READER:
        state.pop("fdbh_gold", None)
        state.pop("fdb_auctions", None)
        state["gold_reader"] = GOLD_READER
    marks = state.setdefault("fdbh_gold", {})
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua")[:1]:
        db = db.get("ForeverDBHelperDB")
        lay, _ = foreverdb_layout(db) if isinstance(db, dict) else (None, None)
        if not lay:
            continue
        for char, rows in _gold_books(db, lay, chars).items():
            _gold_moves(char, rows, marks, out)
    _auction_rows(acct, chars, state, out)
