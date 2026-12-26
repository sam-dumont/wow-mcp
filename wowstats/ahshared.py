"""The auction house scans everyone on one install shares (owner,
2026-11-24: "scan from AH can be used across users, per faction, basically
a scan of the AH per ruleset").

Auctionator's Classic client keys a price database by realm (the ruleset
on Forever) and the player's faction. The key identifies the addon's
price history. It does not record which auctioneer the player visited.

Where: one more tenant, ACCOUNT, in the friends' event store
(Tenancy.friends_vl: FRIENDS_VL_URL, or the SQLite folder, where it is the
file events-<ACCOUNT>.sqlite). Not the owner's store: in the lab that one is
kept forever and copied to an archive that never deletes. Without several
people (no WOW_STATE_DIR) there is nothing to share: each install reads its
own scans, as before. wowstats.tenancy.env_for hands the location to every
person's App as AH_SHARED_STORE.

What it holds: the price fields of each wow-prices event and nothing else
(SHARED_FIELDS: item, prices, quantity, scan day and time, ruleset,
faction). Never `char`, `source_id`, the shipper's `_msg` or anything that
says who scanned. Since no row knows its scanner, a friend's deletion
(wowstats.tenancy.delete_tenant) can't take their past scans out of it:
the prices they scanned stay, as game data (docs/explanation/privacy.md).

The ruleset: Auctionator keys its prices by the client's realm name
("<name>" or "<name> <faction>"), which on Forever is the ruleset's name; the
shipper sends it as `realm` (shipper/wow_stats.py extract_auctionator), the
same text Altoholic's character records carry as `realm`. Both are read here
as the ruleset.

A key with only a ruleset has no faction. Its prices stay private.
Earlier versions inferred a side before stripping the scanner. The shared
store cannot distinguish those rows from genuine Alliance or Horde keys.
Reads of those sides require the provenance field. A Neutral label was
always explicit. Backfill can recover labelled rows from the original scans.

Reads (scans): the caller's own characters' (ruleset, side) pairs, from
their own store (homes), each with the neutral house of that ruleset.
A character record naming only the ruleset can use its neutral house. A Horde
character never reads an Alliance house, two rulesets never mix.

Retention: PRICE_DAYS (90) days, then pruned (prune_daily, from the
builder's pass, at most once a day: a delete task on the friends'
VictoriaLogs, a DELETE on the SQLite file). A friend's deletion still takes
none of it.

Existing scans, sent before this: `wowstats users ah-share` copies every
person's stored scans into the shared space (backfill). It can run again:
the copies are the same rows (the SQLite store keeps one, VictoriaLogs'
readers take min and max per day, so a second copy changes nothing).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import pickle
import re
import sys
import threading
import time
import weakref
from collections.abc import Mapping
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wowstats import ahsource, calltrace, eventstore
from wowstats.eventcache import norm_char, spellings
from wowstats.stores import SourceError, hour_pages, lq, merge_rows, parse_t

# A tenant no person ever gets: the registry counts friends up from 1
# (wowstats.tenancy.Registry.ensure), VictoriaLogs' AccountID is a uint32.
ACCOUNT = 4_000_000_000
ENV = "AH_SHARED_STORE"
# Days of scans the readers look at (PRICE_DAYS, settings.settings_from_env) and
# the days the shared space keeps: older rows are pruned (owner, 2026-11-24).
PRICE_DAYS = 90
PRUNE_EVERY_S = 86400
FEED = "wow-prices"
SHARED_FIELDS = ("item_id", "item_key", "item_name", "price_copper", "price_high_copper", "available", "scan_day",
                 "scan_at")
# Who scanned a price, as answers name it: the event's house_from (ForeverDB
# and Profiteer set it; Auctionator's events have none) or, in the shared
# space, its price_from.
SOURCES = ("auctionator", "foreverdb", "profiteer")


def source_of(row: Mapping) -> str:
    """auctionator, foreverdb or profiteer: the scanner of one event or stats row."""
    for k in ("price_from", "house_from"):
        if (v := row.get(k)) in SOURCES:
            return v
    return "auctionator"


def latest_rows(rows: list[dict], by: tuple) -> list[dict]:
    """One row per `by` key (item, house, scan day) out of one per source
    and scan: the latest scan wins, wherever it came from. A scan with its
    own time (`scan_at`, Profiteer's) is later than a source that keeps only
    the day (Auctionator, ForeverDB); two of those on one day: the lower
    price, as one merged day was before. Each row says its `source`."""
    return [latest_out(r) for _, r in latest_groups(rows, by).values()]


def scan_rank(r: Mapping) -> tuple:
    """A row's rank in latest_rows: a scan time first, then the later scan, then the lower price."""
    at, lo = _number(r.get("scan_at")), _number(r.get("lo", r.get("price_copper")))
    return (at is not None, at or 0, -lo if lo is not None else float("-inf"))


def latest_groups(rows, by: tuple) -> dict[tuple, tuple]:
    """latest_rows before its output: `by` key -> (scan_rank, row), the first of the best rank, the keys in
    the order they first came."""
    out: dict[tuple, tuple] = {}
    blank = ("",) * len(by)
    for r in rows:
        rank = scan_rank(r)
        k = tuple(map(r.get, by, blank))
        cur = out.get(k)
        if cur is None or rank > cur[0]:
            out[k] = (rank, r)
    return out


def latest_out(r: Mapping) -> dict:
    """latest_rows' row of a group's winner."""
    return {**{f: v for f, v in r.items() if f not in ("house_from", "price_from", "scan_at")},
            "source": source_of(r)}


def _number(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "NaN") else None
    except (TypeError, ValueError):
        return None
SIDES = ("Alliance", "Horde")
NEUTRAL = "Neutral"
# A wow-player race belongs to someone the character met. A wow-prices faction belongs to the house.
_SIDE_FEEDS = ("wow-character", "wow-gear", "wow-recorder")
_CHARACTER_SIDE = f'feed:in({", ".join(map(lq, _SIDE_FEEDS))}) (faction:in("Alliance", "Horde") or race:*)'
# Classic's eight races, as the addons save them (with and without the space).
RACE_SIDE = {"human": "Alliance", "dwarf": "Alliance", "night elf": "Alliance", "nightelf": "Alliance",
             "gnome": "Alliance", "orc": "Horde", "undead": "Horde", "scourge": "Horde", "tauren": "Horde",
             "troll": "Horde"}
BY = ("item_key", "scan_day", "ruleset", "faction")


def location(env: dict) -> str:
    return (env.get(ENV) or "").strip().rstrip("/")


def side(faction=None, race=None) -> str | None:
    """Alliance or Horde, from a faction field, else from a race."""
    f = str(faction or "").strip().title()
    if f in SIDES:
        return f
    return RACE_SIDE.get(str(race or "").strip().lower())


def store(loc: str):
    """The shared space as a read-only Store, in its own tenant."""
    from wowstats.stores import Store

    s = Store(loc, "", "", f'feed:="{FEED}"', account_id=ACCOUNT)
    s.use_cache = False  # the event cache is one character's; nothing here is
    return s


def shared_event(ev: dict) -> dict | None:
    """The shared copy of one wow-prices event: its price fields, the
    ruleset (the event's `realm`) and the house's faction. None when either
    is unknown."""
    ruleset = str(ev.get("realm") or "").strip()
    house = str(ev.get("faction") or "").strip()
    if not ruleset or house not in (*SIDES, NEUTRAL) or not ev.get("_time"):
        return None
    out = {"_time": ev["_time"], "feed": FEED, "component": "wow", "ruleset": ahsource.ruleset_key(ruleset),
           "faction": house, "house_from": "auctionator_key", "price_from": source_of(ev),
           **{k: ev[k] for k in SHARED_FIELDS if ev.get(k) not in (None, "")}}
    out["_msg"] = f"{out.get('item_name') or out.get('item_key') or '?'}: lowest {out.get('price_copper')} copper"
    return out


def _char_filter(char: str) -> str:
    return "char:in(" + ", ".join(lq(n) for n in spellings(char)) + ")"


def _side_in_store(own, char: str) -> str | None:
    """The character's side from the person's own store: the newest event
    with a faction, else with a race."""
    rows = own.vl_direct(f'{own.stream} {_char_filter(char)} {_CHARACTER_SIDE} '
                         "| stats by (faction, race) max(_time) as t", ("faction", "race"), {"t": "maxtime"},
                         limit=1000)
    for r in sorted(rows, key=lambda r: r.get("t") or "", reverse=True):
        if s := side(r.get("faction"), r.get("race")):
            return s
    return None


def share(loc: str, lines: list[bytes]) -> int:
    """At ingest, after the person's own store took `lines`: the price
    events among them, stripped (shared_event), to the shared space. How
    many went."""
    if not loc:
        return 0
    out = []
    for line in lines:
        ev = json.loads(line)
        if ev.get("feed") == FEED and (s := shared_event(ev)) is not None:
            out.append(json.dumps(s, ensure_ascii=False, separators=(",", ":")).encode())
    if out:
        eventstore.get(loc).append(ACCOUNT, out)
    return len(out)


def homes(own) -> set[tuple[str, str]]:
    """The (ruleset, side) pairs of the person's own characters: each
    character's ruleset from its records' `realm` (Altoholic's character
    records, its own scans), its side from its faction or race. A known
    character realm alone grants access to its neutral house."""
    st = own.stream
    realms = own.vl_direct(f'{st} feed:in("wow-character", "{FEED}") realm:* char:* '
                           "| stats by (char, realm, faction, feed) max(_time) as t",
                           ("char", "realm", "faction", "feed"), {"t": "maxtime"}, limit=10000)
    sides = own.vl_direct(f'{st} char:* {_CHARACTER_SIDE} | stats by (char, faction, race) max(_time) as t',
                          ("char", "faction", "race"), {"t": "maxtime"}, limit=10000)
    side_of: dict[str, tuple[str, str]] = {}
    for r in sides:
        s, t = side(r.get("faction"), r.get("race")), r.get("t") or ""
        char = norm_char(r["char"])
        if s and t > side_of.get(char, ("", ""))[1]:
            side_of[char] = (s, t)
    out = set()
    for r in realms:
        s = str(r.get("faction") or "").strip().title()
        if r["feed"] == "wow-character" and s not in SIDES:
            s = side_of.get(norm_char(r["char"]), (None,))[0]
        if not s and r["feed"] == "wow-character":
            s = NEUTRAL  # Both sides can use a known ruleset's neutral house.
        if r.get("realm") and s in (*SIDES, NEUTRAL):
            # The ruleset as Auctionator spells it: a character record's
            # realm is the client's long name (wowstats.ahsource.ruleset_key).
            out.add((ahsource.ruleset_key(r["realm"]), s))
    return out


def _houses(rows) -> dict[tuple[str, str], Rows]:
    """`rows` by house (ruleset, faction), each house's rows in their order."""
    houses: dict[tuple[str, str], Rows] = {}
    for row in rows:
        key = (ahsource.ruleset_key(row.get("ruleset")), str(row.get("faction") or "").title())
        house = houses.get(key)
        if house is None:
            house = houses[key] = Rows()
        house.append(row)
    return houses


def one_house(rows: list[dict], home: tuple[str, str | None] | None, *, exact: bool = False) -> tuple[dict, list[dict]]:
    """Keep every day of one house together for trends and loot valuations.
    A read's rows (Rows) are split once, however many characters ask: the
    house's rows come back shared, read-only like the read's."""
    houses = derived(rows, "houses", _houses)
    if home is None:
        # Without a character, retain the single private, unlabelled history
        # older single-player callers read.
        if len(houses) != 1 or next(iter(houses))[1]:
            return {}, []
        home = next(iter(houses))
    realm, faction = home
    realm = ahsource.ruleset_key(realm)
    # A realm-only key is a separate private history. When a character's
    # scans identify that exact key, use it even if an alt has a labelled key.
    choices = [faction] if exact or faction == "" else [faction, NEUTRAL, ""]
    key = next(((realm, f) for f in choices if (realm, f) in houses), None)
    if key is None:
        return {}, []
    return {"ruleset": key[0] or None, "faction": key[1] or None}, houses[key]


def character_house(own, char: str, live: bool = False) -> tuple[str, str | None] | None:
    """Use the character's realm and side first. Without its realm record,
    use a single Auctionator key attached to that character. Multiple keys
    need an explicit selection; other characters cannot select a default.
    From the person's price history store when it read the character
    (prepare), unless `live`."""
    hit = None if live else _PREPARED.get(store_key(own))
    src = _read_source(hit[1]() if hit else None)
    if src is not None:
        found, home = src.house_of(char)
        if found:
            from wowstats import answerdeps

            answerdeps.replay(src.deps)
            return home
    rows = own.vl_direct(f'{own.stream} {_char_filter(char)} feed:="wow-character" realm:* '
                         "| stats by (char, realm, faction, race) max(_time) as t",
                         ("char", "realm", "faction", "race"), {"t": "maxtime"})
    current = max((r for r in rows if r.get("realm")), key=lambda r: r.get("t") or "", default=None)
    if current:
        faction = side(current.get("faction"), current.get("race")) or _side_in_store(own, current["char"])
        return ahsource.ruleset_key(current["realm"]), faction
    scans = own.vl_direct(f'{own.stream} {_char_filter(char)} feed:="{FEED}" realm:* '
                          "| stats by (realm, faction) max(_time) as t", ("realm", "faction"), {"t": "maxtime"})
    keys = {(ahsource.ruleset_key(r["realm"]), str(r.get("faction") or "").strip().title())
            for r in scans if r.get("realm")}
    if any(f in SIDES for _, f in keys):
        # A neutral house's scans (ForeverDB keeps Blackwater apart) sit beside the side's own: not a second home.
        keys = {k for k in keys if k[1] != NEUTRAL}
    if len(keys) != 1:
        return None
    realm, label = keys.pop()
    if label not in (*SIDES, NEUTRAL, ""):
        return None
    if label in SIDES and (actor_side := _side_in_store(own, char)) and actor_side != label:
        return None
    return realm, label


def for_character(own, char: str, rows: list[dict]) -> tuple[dict, list[dict]]:
    """Prices from the selected character's bucket, empty if it is ambiguous."""
    home = character_house(own, char) if rows else None
    return one_house(rows, home) if home else ({}, [])


def house_filter(pairs: set[tuple[str, str]]) -> str:
    """The LogsQL filter for the houses of `pairs`: each ruleset's side
    house and its neutral one."""
    return " or ".join(f'(ruleset:={lq(r)} faction:in({lq(s)}, "{NEUTRAL}"))' for r, s in sorted(pairs))


def scans(own, loc: str, agg: str, ops: dict, start: datetime | None = None, end: datetime | None = None,
          limit: int = 200000, where: str = "", days: bool = True) -> list[dict]:
    """The scans' stats rows, one per item, house (ruleset, faction) and
    scan day: `agg` is the stats functions after `stats by (item_key,
    scan_day, ruleset, faction)`, `ops` how split answers merge. The person's
    private scans plus any explicitly labelled shared scans in their scope.
    `where`: a LogsQL filter narrowing the rows (a few items' keys).
    `days=False`: one row per item and house, every scan day in one (an
    index of what the house sells, a fraction of the day rows)."""
    end = end or datetime.now(UTC)
    rows = own_rows(own, agg, ops, start, end, limit, where, days)
    pairs = homes(own) if loc else set()
    if pairs:
        rows += shared_rows(loc, pairs, agg, ops, start, end, limit, where, days)
    return finish(rows, agg, ops, days)


def own_rows(own, agg: str, ops: dict, start: datetime | None, end: datetime, limit: int = 200000,
             where: str = "", days: bool = True) -> list[dict]:
    """scans()' read of the person's own scans, before finish."""
    keys = DAY_BY if days else ("item_key", "realm", "faction")
    ops = {**ops, LAST: LAST_OP} if days else ops
    rows = in_pieces(lambda a, z: own.vl_direct(
        f'{own.stream} feed:="{FEED}" {where} | {day_stats(agg) if days else stats(keys, agg)}',
        keys, ops, limit=limit, start=a, end=z), lambda a, z: own.vl_direct(
        f'{own.stream} feed:="{FEED}" | {DAY_COUNT}', ("_time",), {"n": "sum"}, start=a, end=z),
        start, end, keys, ops, limit, whole=days and not where)
    for r in rows:
        r["ruleset"] = ahsource.ruleset_key(r.pop("realm", None))
    return rows


def houses(pairs: set[tuple[str, str]]) -> list[tuple[str, str]]:
    """The houses (ruleset, faction) house_filter(pairs) reads: each pair's
    side house and its ruleset's neutral one."""
    return sorted({h for r, s in pairs for h in ((r, s), (r, NEUTRAL))})


def shared_rows(loc: str, pairs: set[tuple[str, str]], agg: str, ops: dict, start: datetime | None, end: datetime,
                limit: int = 200000, where: str = "", days: bool = True) -> list[dict]:
    """scans()' read of the shared space for the houses of `pairs`, before
    finish. house_rows(loc, house, ...) for each of houses(pairs) gives the
    same rows a house at a time."""
    return _shared_read(loc, house_filter(pairs), agg, ops, start, end, limit, where, days)


def house_rows(loc: str, house: tuple[str, str], agg: str, ops: dict, start: datetime | None, end: datetime,
               limit: int = 200000, where: str = "", days: bool = True) -> list[dict]:
    """shared_rows of one house (ruleset, faction): the same for every
    person who reads it, so concurrent readers can share it
    (wowstats.pricehistory)."""
    return _shared_read(loc, f"(ruleset:={lq(house[0])} faction:={lq(house[1])})", agg, ops, start, end, limit,
                        where, days)


def _shared_read(loc: str, filt: str, agg: str, ops: dict, start: datetime | None, end: datetime, limit: int,
                 where: str, days: bool) -> list[dict]:
    by = BY if days else tuple(k for k in BY if k != "scan_day")
    last = last_scan_agg(agg)[0] if days else ""
    ops = {**ops, LAST: LAST_OP} if days else ops
    confirmed = f'(house_from:="auctionator_key" or faction:="{NEUTRAL}")'
    shared_by = by + (("price_from",) if days else ())
    shared = store(loc)
    found = f'feed:="{FEED}" {where} {confirmed} ({filt})'
    return in_pieces(lambda a, z: shared.vl_direct(
        f'{found} | stats by ({", ".join(shared_by)}) {agg}{last}', shared_by, ops, limit=limit, start=a, end=z),
        lambda a, z: shared.vl_direct(f"{found} | {DAY_COUNT}", ("_time",), {"n": "sum"}, start=a, end=z),
        start, end, shared_by, ops, limit, whole=days and not where)


def finish(rows: list[dict], agg: str, ops: dict, days: bool = True) -> list[dict]:
    """The own and shared rows of a read as scans() answers them."""
    by = BY if days else tuple(k for k in BY if k != "scan_day")
    if not days:
        return compact(merge_rows(rows, by, ops))
    return compact(latest_rows(unmixed(at_last_scan(rows, last_scan_agg(agg)[1])), by))


# The whole house's day rows of a window, read in pieces of at most `limit`
# events, planned from one count of its events a UTC day. One read of the
# house's 90 days held every day's groups at once: past ~22 days of dense
# scans the store refused it for query memory and the halving retry read it
# again after three refusals (18 Dec, after #997). scan_day is in every
# group's key and a group has at least one event, so a piece of at most
# `limit` events holds at most `limit` groups, the rows one read may answer
# anyway. A small house is one piece: the count and one read. A scan day
# whose events straddle a piece's edge (a local day, Profiteer's scans) is
# two groups of one key, merged like split halves.
DAY_S = 86400
DAY_COUNT = "stats by (_time:1d) count() as n"


def in_pieces(read, count, start: datetime | None, end: datetime, keys: tuple, ops: dict, limit: int,
              whole: bool = True) -> list[dict]:
    """read(a, z) over pieces of [start, end] of at most `limit` events by
    count(start, end)'s events a UTC day ({"_time", "n"} rows), the rows
    merged by `keys`. One read(start, end) for a read that isn't the whole
    house's day rows (`whole` False: a few items, one scan day, the index)
    or has no start: its groups are few."""
    if start is None or not whole:
        return read(start, end)
    hist = {int(parse_t(r["_time"]).timestamp()): int(float(r.get("n") or 0))
            for r in count(start, end) if r.get("_time")}
    plan = hour_pages(sorted(hist), hist, DAY_S, limit)
    if len(plan) <= 1:
        return read(start, end) if plan else []
    rows: list[dict] = []
    for lo, hi, _n in plan:
        a = max(start, datetime.fromtimestamp(lo, UTC))
        z = min(end, datetime.fromtimestamp(hi, UTC) - timedelta(microseconds=1))
        rows += read(a, z)
    return merge_rows(rows, keys, ops)


# A day's rows of the person's own scans by source (latest_rows picks one),
# each with its latest scan's own row (last_scan_agg).
DAY_BY = ("item_key", "scan_day", "realm", "faction", "house_from")


def stats(by: tuple, agg: str) -> str:
    return f'stats by ({", ".join(by)}) {agg}'


def day_stats(agg: str) -> str:
    """The stats pipe of scans()' day read of the person's own scans (a
    test's fake store keys on it)."""
    return stats(DAY_BY, agg + last_scan_agg(agg)[0])


# A source with a scan time (Profiteer's `scan_at`, one event per item and
# scan) has many scans a day, the latest of which wins (latest_rows).
# Grouping by scan_at made one stats group per scan: the house's 90 days ran
# the store out of its query memory (17-18 Dec). Instead each group (item,
# day, house, source) carries the row of its latest scan, row_max(scan_at,
# ...), beside the day's aggregates, which stay the answer for the sources
# without a scan time (Auctionator, ForeverDB: one group a day, their revs
# min/max'd as before).
LAST = "last_scan"
LAST_OP = "row_max:scan_at"
_AGG_FN = re.compile(r"\b(min|max)\(([\w.]+)\)\s+as\s+(\w+)")


def last_scan_agg(agg: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The row_max term to add after `agg`, and (output name, event field)
    for each of `agg`'s min/max terms: the latest scan's own values."""
    outs = tuple((name, field) for _fn, field, name in _AGG_FN.findall(agg))
    fields = ", ".join(dict.fromkeys(("scan_at", *(f for _n, f in outs))))
    return f", row_max(scan_at, {fields}) as {LAST}", outs


def at_last_scan(rows: list[dict], outs) -> list[dict]:
    """Rows whose group has a scan time take its latest scan's values
    (`outs` from last_scan_agg) and that `scan_at`; the others keep the
    day's aggregates. The same values a group per scan gave its latest scan:
    a scan's events of one item carry the same numbers."""
    for r in rows:
        raw = r.pop(LAST, None)
        try:
            row = json.loads(raw) if raw else {}
        except ValueError:
            row = {}
        if not isinstance(row, dict) or row.get("scan_at") in (None, ""):
            continue
        r["scan_at"] = row["scan_at"]
        for name, field in outs:
            if row.get(field) in (None, ""):
                r.pop(name, None)  # a stats answer leaves an empty field out
            else:
                r[name] = row[field]
    return rows


# A day row's fields under either aggregate's names (PRICE_AGG's, or the
# price tool's): low, high, listed.
_LOW, _HIGH, _LISTED = ("lo", "price_copper"), ("hi", "price_high_copper"), ("av", "available")


def _field(row: Mapping, names: tuple[str, str]) -> str:
    return names[0] if names[0] in row else names[1]


def unmixed(rows: list[dict]) -> list[dict]:
    """Day rows with Blackwater's numbers taken out of Auctionator's faction
    days. Auctionator keys a ruleset's prices by the player's faction ("PvE
    Alliance"), so a scan at the neutral house lands in the faction's day
    (shipper extract_auctionator): its high and most listed are the larger
    of both houses. A labelled neutral scan (ForeverDB, Profiteer) of the
    same item, ruleset and day names the values that are Blackwater's: a
    high or a listed equal to it is unknown for the faction's house, and a
    low equal to it leaves no low of the faction's own, so the row goes."""
    neutral = neutral_values(rows)
    return unmix(rows, neutral.get) if neutral else rows


def neutral_values(rows) -> dict[tuple, tuple[set, set]]:
    """unmixed's Blackwater values: (ruleset, item_key, scan_day) -> (its lows, its most listed) of the
    labelled neutral scans among `rows`."""
    neutral: dict[tuple, tuple[set, set]] = {}
    for r in rows:
        if str(r.get("faction") or "").title() == NEUTRAL and source_of(r) != "auctionator":
            lows, listed = neutral.setdefault((r.get("ruleset"), r.get("item_key"), r.get("scan_day")), (set(), set()))
            if (lo := _number(r.get(_field(r, _LOW)))) is not None:
                lows.add(lo)
            if (av := _number(r.get(_field(r, _LISTED)))) is not None:
                listed.add(av)
    return neutral


def unmix(rows, neutral) -> list:
    """unmixed with the Blackwater values given by `neutral(key)` (neutral_values' get, or several's)."""
    out = []
    for r in rows:
        seen = neutral((r.get("ruleset"), r.get("item_key"), r.get("scan_day")))
        if seen is not None and (source_of(r) != "auctionator" or str(r.get("faction") or "").title() == NEUTRAL):
            seen = None
        if seen is None:
            out.append(r)
            continue
        lows, listed = seen
        if _number(r.get(_field(r, _LOW))) in lows:
            continue
        r = dict(r)
        hi, av = _field(r, _HIGH), _field(r, _LISTED)
        if _number(r.get(hi)) in lows:
            r[hi] = None
        if _number(r.get(av)) in listed:
            r[av] = None
        out.append(r)
    return out


_FLIGHTS: dict[tuple, Future] = {}
_FLIGHTS_LOCK = threading.Lock()


def single_flight(key: tuple, read):
    """read()'s answer, shared by the calls that ask for the same `key`
    while it runs: 16 searches sent at once read the house's index once,
    not 16 times (#680). The rows are read-only (Row), so sharing them is
    safe; nothing is kept once the read is done."""
    with _FLIGHTS_LOCK:
        flight = _FLIGHTS.get(key)
        leader = flight is None
        if leader:
            flight = _FLIGHTS[key] = Future()
    if not leader:
        return flight.result()
    try:
        out = read()
        flight.set_result(out)
        return out
    except BaseException as e:
        flight.set_exception(e)
        raise
    finally:
        with _FLIGHTS_LOCK:
            _FLIGHTS.pop(key, None)


_CACHE: dict[tuple, tuple[float, object]] = {}
CACHE_S = 60  # how long a whole-house answer is kept; a new scan changes its key at once


# The price history store of a person's App (wowstats.pricehistory.Store) by
# their store (store_key) and shared space: price_rows, character_house and
# scan_mark answer from it once it has read, with no read of the store. Set
# by the builder after the store's first read (prebuilt.Prebuilt.price_history).
_PREPARED: dict = {}


def prepare(own, loc: str, source) -> None:
    """`source` (rows, house_of, mark, deps) answers `own`'s price reads with shared space `loc`."""
    _PREPARED[store_key(own)] = (loc, weakref.ref(source))  # goes with its App


def prepared(own, loc: str):
    """The source prepare set for `own` and `loc`, once it has read; else None. A source whose first
    read is under way or waiting for its turn is waited for (its wait_first): reading the house beside
    it doubled both reads at a start (prebuilt.Prebuilt.price_history prepares it before that read)."""
    hit = _PREPARED.get(store_key(own))
    return _read_source(hit[1]() if hit is not None and hit[0] == loc else None)


def _read_source(src):
    if src is None:
        return None
    if src.mark is None:
        from wowstats import warmup

        wait = getattr(src, "wait_first", None)
        if wait is None or warmup.TURNS.stepping():  # a warm-up step: the refresh waits for it
            return None
        wait()
    return src if src.mark is not None else None


def scan_mark(own, loc: str, start: datetime | None = None, end: datetime | None = None) -> str:
    """latest_scan, or the prepared store's mark when it answers the reads (prepare): a key that changes
    with every scan the answers read."""
    src = prepared(own, loc)
    return f"prepared:{src.mark}" if src is not None else latest_scan(own, loc, start, end)


def latest_scan(own, loc: str, start: datetime | None = None, end: datetime | None = None) -> str:
    """The newest scan event's time and the count of scan events in the
    person's own scans and the shared space (any house): a key that
    changes with every new scan."""
    out = own.vl_direct(f"{own.stream} {_MARK_Q}", (), _MARK_OPS, limit=10, start=start, end=end)
    return "|".join(p for p in (_mark(out), shared_mark(loc, start, end)) if p)


_MARK_Q, _MARK_OPS = f'feed:="{FEED}" | stats max(_time) as t, count() as n', {"t": "maxtime", "n": "sum"}


def _mark(rows) -> str:
    return "|".join(f'{r.get("t") or ""}/{r.get("n") or 0}' for r in rows)


def shared_mark(loc: str, start: datetime | None = None, end: datetime | None = None) -> str:
    """latest_scan of the shared space alone: the same for every person on the install."""
    return _mark(store(loc).vl_direct(_MARK_Q, (), _MARK_OPS, limit=10, start=start, end=end)) if loc else ""


def cached(key: tuple, read):
    """single_flight, and the answer kept CACHE_S seconds for the same key:
    a burst of whole-house price lists (50 people, one house) reads and
    summarizes the house once (#680). `key` must carry what changes the
    answer (latest_scan)."""
    now = time.monotonic()
    with _FLIGHTS_LOCK:
        for k in [k for k, (until, _) in _CACHE.items() if until <= now]:
            del _CACHE[k]
        hit = _CACHE.get(key)
    if hit:
        return hit[1]
    out = single_flight(key, read)
    with _FLIGHTS_LOCK:
        _CACHE[key] = (time.monotonic() + CACHE_S, out)
    return out


def keys_filter(keys) -> str:
    """The LogsQL filter for these item keys' rows (scans' `where`)."""
    return "item_key:in(" + ", ".join(lq(str(k)) for k in sorted(keys)) + ")"


class Row(Mapping):
    """One scans row, read-only, in a fraction of a dict's memory: the
    field names are shared by every row of the same shape and the values
    sit in a tuple. A full house is a few hundred thousand rows (one per
    item, house and scan day), which as dicts held about 3 KB each
    (memory profile, 2026-12-05). Reads like the dict it replaces
    (get, [], in, keys, items, {**row}, == a dict)."""

    __slots__ = ("_at", "_values")

    def __init__(self, at: dict, values: tuple):
        self._at, self._values = at, values

    def __getitem__(self, key):
        return self._values[self._at[key]]

    def get(self, key, default=None):
        i = self._at.get(key)
        return default if i is None else self._values[i]

    def __contains__(self, key) -> bool:
        return key in self._at

    def __iter__(self):
        return iter(self._at)

    def __len__(self) -> int:
        return len(self._at)

    def __repr__(self) -> str:
        return f"Row({dict(self)!r})"


_SHAPES: dict[tuple, dict] = {}


class Rows(list):
    """compact's rows, read-only once made like each Row, with what was
    worked out from them kept beside them (derived) for as long as the rows
    live: inside a build every character's `prices` reads the same house
    rows, and each split them by house and hashed them again (40-57 s of
    an account's build in production, 2026-12-14)."""

    __slots__ = ("_derived",)

    def __init__(self, *args):
        super().__init__(*args)
        self._derived = {}

    def __reduce__(self):
        return Rows, (list(self),)


def derived(rows, name: str, work):
    """work(rows), kept on `rows` when they are Rows (worked out once per
    read), else worked out at each call."""
    memo = getattr(rows, "_derived", None)
    if memo is None:
        return work(rows)
    hit = memo.get(name)
    if hit is None:
        hit = memo.setdefault(name, work(rows))
    return hit


def _fingerprint(rows) -> str:
    h = hashlib.blake2b(digest_size=20)
    shapes: dict[int, int] = {}
    names = []
    for i in range(0, len(rows), 20_000):
        chunk = []
        for r in rows[i:i + 20_000]:
            if type(r) is Row:
                at = shapes.get(id(r._at))
                if at is None:
                    at = shapes[id(r._at)] = len(names)
                    names.append(tuple(r._at))
                chunk.append((at, r._values))
            else:
                chunk.append(tuple(r.items()))
        h.update(pickle.dumps(chunk, protocol=5))
    h.update(pickle.dumps(names, protocol=5))
    return h.hexdigest()


def fingerprint(rows) -> str:
    """A digest of `rows`' fields and values in order: equal for the same
    rows read again (another build, another person of the same house)."""
    return derived(rows, "fingerprint", _fingerprint)


def shape(keys: tuple) -> dict:
    """The field index Rows of these fields share."""
    return _SHAPES.get(keys) or _SHAPES.setdefault(keys, {k: i for i, k in enumerate(keys)})


def compact(rows: list[dict]) -> Rows:
    """`rows` as Rows: one field index per shape, and each text value kept
    once however many rows repeat it (scan days, houses, times, prices).
    The dicts are let go: nothing keeps them past the call."""
    texts: dict[str, str] = {}
    out = Rows()
    for r in rows:
        keys = tuple(r)
        at = _SHAPES.get(keys) or shape(keys)
        out.append(Row(at, tuple(texts.setdefault(v, v) if type(v) is str else v for v in r.values())))
    return out


# The one read of the scans the price list, the gear advice's Auction House
# source and the analysis' ah_prices share: one stats row per item, house and
# scan day. Within a day the shipper only sends wider numbers (rev+1), so
# min/max over every rev is the latest rev's value. Grouped by item and house
# only: no row says who scanned.
PRICE_AGG = ("min(price_copper) as lo, max(price_high_copper) as hi, max(available) as av, "
             "max(item_name) as name, max(item_id) as item_id, max(_time) as t")
PRICE_OPS = {"lo": "min", "hi": "max", "av": "max", "name": "max", "item_id": "max", "t": "maxtime"}


def price_rows(own, loc: str, start: datetime | None = None, items=()) -> list[dict]:
    """The scans as the price list reads them (scans() with PRICE_AGG):
    item_key, scan_day, ruleset, faction, lo, hi, av, name, item_id, t.
    `items`: only these item ids' rows (what the bags hold), not the house.
    From the person's price history store once it has read (prepare): no
    read of the store on the request. Else the whole house inside a build
    (build_scope): read once per window for every reader of the build
    (#752)."""
    src = prepared(own, loc)

    def read(where: str = "") -> list[dict]:
        if src is None:
            with calltrace.stage("price_house_read"):  # what a store that has read answers from memory
                return scans(own, loc, PRICE_AGG, PRICE_OPS, start=start, where=where)
        from wowstats import answerdeps

        answerdeps.replay(src.deps)
        return src.rows(start, items)

    if not items and start is not None:
        memo = _HOUSE.get(store_key(own))
        if memo is not None:
            # The window by its length to the hour: readers a moment apart
            # share the first one's read, its start included.
            key = (loc, round((time.time() - start.timestamp()) / 3600))
            from wowstats import eventcache

            hit = memo.get(key)
            if hit is None:
                # What the read read goes with it: each reader declares it (answerdeps).
                hit = memo[key] = single_flight(("house", id(memo), *key), lambda: eventcache.computed(read))
            eventcache.replay(hit[1])
            return hit[0]
    return read("item_key:in(" + ", ".join(f'"{int(i)}"' for i in items) + ")" if items else "")


# Inside a build of a person's answers (build_scope): the whole house's
# price rows by window, read once and shared by the price list, the gear
# advice, the plan's prices, the analysis' and the MCP's `prices`, whichever
# thread reads them (the analysis' and the plan's pools are their own). On
# the owner's data they were seven reads of 373,000 scan events a build, 2 s
# each on SQLite; on VictoriaLogs the same stats query ran out of its query
# memory when two people's builds overlapped (2026-12-09). By the person's
# store: two people's builds side by side each have their own.
_HOUSE: dict[tuple, dict] = {}
_HOUSE_DEPTH: dict[tuple, int] = {}
_HOUSE_LOCK = threading.Lock()


def store_key(own) -> tuple:
    """A person's event store, as both kinds of store object name it."""
    return (getattr(own, "vl_url", None) or id(own), getattr(own, "account_id", None) or 0,
            getattr(own, "stream", None) or getattr(own, "logs_filter", None))


@contextlib.contextmanager
def build_scope(own):
    """The house's price rows read once per window inside (price_rows), for
    `own`'s store; the rows go when the outermost scope ends."""
    k = store_key(own)
    with _HOUSE_LOCK:
        _HOUSE_DEPTH[k] = _HOUSE_DEPTH.get(k, 0) + 1
        _HOUSE.setdefault(k, {})
    try:
        yield
    finally:
        with _HOUSE_LOCK:
            _HOUSE_DEPTH[k] -= 1
            if not _HOUSE_DEPTH[k]:
                del _HOUSE_DEPTH[k]
                _HOUSE.pop(k, None)


# A PRICE_AGG row under the names another reader's aggregate gives them.
_AS_PRICE = {"lo": "price_copper", "hi": "price_high_copper", "av": "available", "name": "item_name",
             "item_id": "item_id", "t": "t"}


def price_names(cols: tuple[str, ...]) -> dict[str, str]:
    """For each of `cols` (as as_columns names them), the PRICE_AGG field that holds it."""
    back = {v: k for k, v in _AS_PRICE.items()}
    return {c: back.get(c, c) for c in cols}


def as_columns(rows, cols: tuple[str, ...]) -> Rows:
    """price_rows' rows read as scans() with a narrower aggregate gives
    them: only the aggregates in `cols`, under the names _AS_PRICE gives
    them, every other field and the order as they were (PRICE_AGG's order
    is theirs: lo, hi, av, name, item_id, t)."""
    out = []
    for r in rows:
        d = {}
        for k, v in r.items():
            name = _AS_PRICE.get(k, k)
            if k not in _AS_PRICE or name in cols:
                d[name] = v
        out.append(d)
    return compact(out)


def backfill(loc: str, people: list[tuple[str, object]], out=sys.stdout) -> dict:
    """Every person's stored scans into the shared space: [(who, their
    Store)]. One row per item, house and scan day (its lowest and highest
    price, the most listed, its newest time), stripped like at ingest."""
    done = {}
    for who, own in people:
        rows = own.vl_direct(f'{own.stream} feed:="{FEED}" | stats by (realm, faction, item_key, scan_day) '
                             "min(price_copper) as price_copper, max(price_high_copper) as price_high_copper, "
                             "max(available) as available, max(item_name) as item_name, max(item_id) as item_id, "
                             "max(_time) as t",
                             ("realm", "faction", "item_key", "scan_day"),
                             {"price_copper": "min", "price_high_copper": "max", "available": "max",
                              "item_name": "max", "item_id": "max", "t": "maxtime"}, limit=1_000_000)
        lines = []
        for r in rows:
            r = {k: v for k, v in r.items() if v not in (None, "", "NaN")}
            r["_time"] = r.pop("t", None)
            if (s := shared_event(r)) is not None:
                lines.append(json.dumps(s, ensure_ascii=False, separators=(",", ":")).encode())
        for i in range(0, len(lines), 5000):
            eventstore.get(loc).append(ACCOUNT, lines[i:i + 5000])
        done[who] = {"scans": len(rows), "shared": len(lines)}
        print(json.dumps({"who": who, **done[who]}), file=out, flush=True)
    return done


_last_prune = 0.0
_warned = False


def prune(loc: str, key_file: str = "", days: int = PRICE_DAYS, now: datetime | None = None) -> dict:
    """The shared rows older than `days` days, deleted. VictoriaLogs needs
    its delete API (-delete.enable, and the key in `key_file`)."""
    key = Path(key_file).read_text().strip() if key_file and not eventstore.is_sqlite(loc) else ""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    return eventstore.get(loc).delete(ACCOUNT, auth_key=key, before=cutoff)


def prune_daily(loc: str, key_file: str = "", every: float = PRUNE_EVERY_S, log=print) -> bool:
    """prune, at most once per `every` seconds per process. A store that
    refuses (no delete API) is logged once and skipped: the readers ignore
    rows past PRICE_DAYS anyway. True when it ran."""
    global _last_prune, _warned
    if not loc or (_last_prune and time.monotonic() - _last_prune < every):
        return False
    _last_prune = time.monotonic()
    try:
        prune(loc, key_file)
    except (SourceError, OSError) as e:
        if not _warned:
            _warned = True
            log(f"shared auction scans: not pruned ({e}); rows past {PRICE_DAYS} days are ignored by reads")
        return False
    return True
