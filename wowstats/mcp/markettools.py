"""Prices and holdings: prices (Auctionator scans per house), market (the
WoW Token and rulesets), inventory (the bags and bank, valued) and the
gear sold.
"""

from __future__ import annotations

import copy
import logging
import threading
from datetime import UTC, datetime, timedelta

import wowstats.mcp.common as C
import wowstats.mcp.reads as R
from wowstats import (
    ahshared,
    crafting,
    eventstore,
    holdings,
)
from wowstats.gear import sheets as gearsheets
from wowstats.gear import worn as gearworn
from wowstats.mcp.chartools import local_range
from wowstats.mcp.common import Ctx, ToolError, cf, item_terms, limit_arg, offset_arg, one_row, page_info
from wowstats.mcp.geartools import t_gear
from wowstats.money import price_text
from wowstats.plan.facts import card_lookup
from wowstats.stores import opt_num

from .. import ahsource, forever, storemodels
from ..crafting import AH_RATES
from ..stores import public_error as stores_public_error
from .store import SourceError, iso, parse_t


def _price_house(ctx: Ctx, args: dict, own, rows: list) -> tuple[str | None, dict, list]:
    """The character and the one house `rows` are narrowed to (wowstats.ahshared)."""
    char = None
    if "ruleset" in args or "faction" in args:
        faction = str(args.get("faction") or "").title()
        ruleset = str(args.get("ruleset") or "").strip()
        if not ruleset or faction not in (*ahshared.SIDES, ahshared.NEUTRAL, "Unknown") or args.get("char"):
            raise ToolError("Select a character, or give both ruleset and faction for an auction house.")
        house, rows = ahshared.one_house(rows, (ruleset, "" if faction == "Unknown" else faction), exact=True)
    else:
        if rows or args.get("char") or ctx.default_char:
            char = R.resolve_char(ctx, args)
        house, rows = ahshared.for_character(own, char, rows) if char else ahshared.one_house(rows, None)
    return char, house, rows


def _price_key(row) -> str:
    return str(row.get("item_id") or row.get("item_key") or "")


def _price_label(row) -> str:
    key = _price_key(row)
    return (row.get("item_name") or (forever.item_name(key) if key.isdecimal() else None) or f"item {key}").casefold()


def _price_search(want: str, index: list) -> set[str]:
    """The keys of the index items `want` names: an item id, else every
    word of it in the name. A one-letter word must start a word of the
    name: inside a word it is in almost every name, so "writ: r" matched
    every writ, not the writs for an R item (#708)."""
    if want.isdecimal():
        return {want}
    words = item_terms(want)

    def hit(word: str, label: str) -> bool:
        return any(w.startswith(word) for w in label.split()) if len(word) == 1 else word in label

    return {_price_key(row) for row in index if all(hit(w, _price_label(row)) for w in words)}


def _price_wanted(wanted: list[str], index: list) -> tuple[set[str], list[str]]:
    """The keys of the items listed by exact name or id (a bulk lookup),
    and the entries no item of the house answers."""
    by_name: dict[str, set[str]] = {}
    for row in index:
        by_name.setdefault(_price_label(row), set()).add(_price_key(row))
    ids = set().union(*by_name.values()) if by_name else set()
    keys, missing = set(), []
    for entry in wanted:
        e = " ".join(entry.casefold().split())
        hit = ({e} & ids) if e.isdecimal() else by_name.get(e, set())
        keys |= hit
        if not hit:
            missing.append(entry)
    return keys, missing


def _price_matches(matches: set[str], index: list, house: dict, read) -> tuple[list, list]:
    """The day rows of the items `matches` keys, from the house's `index`
    (one row per item): read(where) reads only their keys. Every day of a
    matching key is kept, even if an old shipper omitted the name. Second:
    the same items' rows at the ruleset's neutral house (Blackwater) when
    the house is a faction's, from the same read."""
    item_keys = {str(row.get("item_key")) for row in index if _price_key(row) in matches and row.get("item_key")}
    if not item_keys:
        return [], []
    every = read(ahshared.keys_filter(item_keys))
    ruleset = house.get("ruleset") or ""
    _, rows = ahshared.one_house(every, (ruleset, house.get("faction") or ""), exact=True)
    beside = []
    if house.get("faction") in ahshared.SIDES:
        _, beside = ahshared.one_house(every, (ruleset, ahshared.NEUTRAL), exact=True)
    return ([row for row in rows if _price_key(row) in matches],
            [row for row in beside if _price_key(row) in matches])


# The neutral house is Blackwater on Forever (its client's name). Its cut is 15% of a sale, a faction house's 5%
# (crafting.AH_RATES, from the client's AuctionHouse table): selling there pays only when its price clears that.
NEUTRAL_HOUSE = "Blackwater Auction House"


BLACKWATER_SAYS = (f"the item's latest at the neutral {NEUTRAL_HOUSE}, a market of its own: buy_there when it costs "
                   f"less there, sell_there when it nets more there after its {AH_RATES['neutral']['cut']}% cut "
                   f"({AH_RATES['faction']['cut']}% at a faction house); "
                   "compare the two latest_day")


# Each price's scanner, as the answer names it (ahshared.SOURCES).
SOURCE_NAMES = {"auctionator": "Auctionator", "foreverdb": "ForeverDB", "profiteer": "Profiteer"}


def house_name(house: dict | None) -> str | None:
    f = (house or {}).get("faction")
    return NEUTRAL_HOUSE if f == "Neutral" else f"{f} auction house" if f else None


def _price_beside(items: list[dict], beside: list[dict]) -> None:
    """Each item's latest at the neutral house next to its home price (`blackwater`), in place:
    buy_there when it costs less there, sell_there when it nets more there after the house's cut."""
    if not beside:
        return
    cut = AH_RATES
    keep, home = (100 - cut["neutral"]["cut"]) / 100, (100 - cut["faction"]["cut"]) / 100
    there = {d["item_id"]: d for d in _price_items(beside)}
    for d in items:
        b = there.get(d["item_id"])
        p, q = d.get("latest_copper"), (b or {}).get("latest_copper")
        if not b or not p or not q:
            continue
        d["blackwater"] = {"latest": b["latest"], "latest_copper": q, "latest_day": b["latest_day"],
                           **({"source": b["source"]} if b.get("source") else {}),
                           "buy_there": q < p, "sell_there": q * keep > p * home}


def _price_days(rows: list) -> dict:
    """item id -> its scan days, oldest first: [{day, low, high, listed}] (the house's day rows)."""
    by: dict = {}
    for r in rows:
        day, lo = r.get("scan_day"), opt_num(r.get("price_copper"), 2)
        if not day or lo is None:
            continue
        d = by.setdefault(opt_num(r.get("item_id"), 2), {}).setdefault(day, {"day": day, "low_copper": lo,
                                                                         "high_copper": None, "listed": None})
        if r.get("source"):
            d["source"] = SOURCE_NAMES.get(r["source"], r["source"])
        d["low_copper"] = min(d["low_copper"], lo)
        for f, k in (("high_copper", "price_high_copper"), ("listed", "available")):
            v = opt_num(r.get(k), 2)
            if v is not None:
                d[f] = v if d[f] is None else max(d[f], v)
    return {i: [{**d, "low": price_text(d["low_copper"], "exact"),
                 "high": price_text(d["high_copper"], "exact") if d["high_copper"] else None}
                for _, d in sorted(days.items())] for i, days in by.items()}


def _price_sorted(out: list[dict], want: str, order: str) -> list[dict]:
    """The answer's order: an exact name match first, then by name and id; by price for a price sort."""
    out = sorted(out, key=lambda d: (d["item"].lower() != want, d["item"].lower(), d["item_id"] or 0))
    if order != "name":
        out.sort(key=lambda d: d["latest_copper"], reverse=order == "highest_price")
    return out


class _HouseItems:
    """_price_items of one house's rows, by the rows' digest, and its orders (sorted on first use)."""

    def __init__(self, digest: str, items: list[dict]):
        self.digest, self.items, self.orders = digest, items, {}

    def ordered(self, order: str) -> list[dict]:
        hit = self.orders.get(order)
        if hit is None:
            hit = self.orders.setdefault(order, _price_sorted(self.items, "", order))
        return hit


# The whole house's item list by its rows' digest, one per house: the
# price list's two calls of a build (the account's and the character's)
# summarized the same rows twice, and every build again though a session
# without a scan leaves them as they were: 3.3 s of the owner's rebuild
# (#752). The rows are one per item and scan day, so they change when a
# scan arrives or a day leaves the window, and the digest with them. Each
# order of the list is sorted once and shared, read-only: every character
# of every account of the house deep-copied, then sorted, the whole list
# (55,000 items in production), for the 20 rows of its page (2026-12-14).
_HOUSE_ITEMS: dict[tuple, _HouseItems] = {}
_HOUSE_LOCK = threading.Lock()


def _house_items(house: dict, rows: list, cols: tuple[str, ...] | None = None) -> _HouseItems:
    """_price_items of one house's rows (read as as_columns(rows, cols) gives them, with `cols`), kept until
    they change."""
    digest = ahshared.fingerprint(rows)
    key = (tuple(sorted((str(k), str(v)) for k, v in (house or {}).items())), cols)
    with _HOUSE_LOCK:
        hit = _HOUSE_ITEMS.get(key)
    if hit is not None and hit.digest == digest:
        return hit
    # The rows read under their own names (cols: as as_columns names them), not copied renamed first:
    # a 55,000-item house's summary took 2.9 s, 2.1 s without (rebuild_perf house_prices, 18 Dec).
    out = _HouseItems(digest, _price_items(rows, names=ahshared.price_names(cols) if cols else None))
    with _HOUSE_LOCK:
        _HOUSE_ITEMS[key] = out
    return out


_SCAN_FIELDS = ("item_key", "item_id", "item_name", "price_copper", "price_high_copper", "scan_day")


def _price_items(rows: list, history: bool = False, names: dict | None = None) -> list[dict]:
    """One answer row per item over its day rows; `history`: every scan day too (`days`). `names`: the
    rows' field for each of the summary's (ahshared.price_names), when they carry another aggregate's."""
    days = _price_days(rows) if history else {}
    out = []
    if names is None:
        scans = [{**r, "_time": r.get("t")} for r in rows]
    else:
        # Only what storemodels.prices reads, under its names: one small dict a row.
        src = [names.get(f, f) for f in _SCAN_FIELDS]
        t = names.get("t", "t")
        scans = [{**dict(zip(_SCAN_FIELDS, map(r.get, src), strict=True)), "_time": r.get(t)} for r in rows]
    # Who scanned each item's latest day (ahshared.latest_rows: one source per item, house and day).
    newest: dict = {}
    for r in rows:
        k, day = opt_num(r.get("item_id"), 2), r.get("scan_day") or ""
        if r.get("source") and (k not in newest or day > newest[k][0]):
            newest[k] = (day, r.get("source"))
    for key, d in storemodels.prices(scans, calendar_day=True).items():
        name = d["price_item"] or forever.item_name(key) or f"item {key}"
        p, hi = opt_num(d["price_latest_copper"], 2), opt_num(d["price_latest_high_copper"], 2)
        out.append({"item": name, "item_id": opt_num(d["item_id"], 2), "latest": price_text(p, "exact"),
                    "latest_copper": p,
                    "latest_high": price_text(hi, "exact"), "latest_day": d["price_latest_day"],
                    **({"source": SOURCE_NAMES.get(src, src)}
                       if (src := (newest.get(opt_num(d["item_id"], 2)) or (None, None))[1]) else {}),
                    "min": price_text(d["price_min_copper"], "exact"),
                    "max": price_text(d["price_max_copper"], "exact"),
                    "scan_days": d["price_scan_days"],
                    **({"days": days.get(opt_num(d["item_id"], 2)) or []} if history else {}),
                    # NULL with one scan day (the metric's min_evidence), as it was.
                    "change_vs_first": price_text(d["price_change_copper"], "exact")
                    if d["price_change_copper"] is not None
                    else None})
    return out


def t_prices(ctx: Ctx, args: dict) -> dict:
    """The Auctionator scans (feed wow-prices: one event per item and scan
    day, re-sent with a higher `rev` while the day's numbers move): the
    player's own, or on a shared install anyone's scans of the character's
    ruleset and faction (wowstats.ahshared). Nothing from Blizzard's API."""
    want = (args.get("item") or "").strip().lower()
    wanted = args.get("items")
    history = bool(args.get("history"))
    if history and not (want or wanted):
        raise ToolError("history needs item or items: one item's every scan day, not the whole house's.")
    # An item's history: every scan day since the first, unless since says otherwise.
    start, end = C.time_range(args, None if history else 30)
    if wanted is not None:
        if want:
            raise ToolError("Give item (a search) or items (exact names or ids), not both.")
        if not isinstance(wanted, list) or not wanted or not all(isinstance(e, str | int) for e in wanted):
            raise ToolError("items must be a list of item names or ids")
        wanted = [str(e).strip() for e in wanted if str(e).strip()]
        if not wanted:
            raise ToolError("items must be a list of item names or ids")
    # A bulk lookup answers every listed item on one page.
    limit = limit_arg(args, len(wanted), max(100, len(wanted))) if wanted else limit_arg(args, 100 if want else 20, 100)
    offset = offset_arg(args)
    order = args.get("sort", "name")
    if order not in ("name", "highest_price", "lowest_price"):
        raise ToolError("sort must be name, highest_price or lowest_price")
    # One row per item, house and scan day, like the page's price list
    # (views.price_rows): within a day the shipper only sends wider numbers
    # (rev+1), so min/max over every rev is the newest rev's. Raw events
    # failed live: a full scan puts thousands on one instant, more than a
    # read may return (2026-11-24).
    # Several people on the install: the shared scans of this person's own
    # houses (ruleset, faction), anyone's newest (wowstats.ahshared).
    # A search reads the house's index first (one row per item, not per
    # day), then the day rows of the matching keys only: reading every day
    # of the house and filtering by name after held a whole house per call,
    # and 16 parallel searches OOM-killed the server (#680).
    from wowstats import ahshared

    own, loc = ctx.store.events, ahshared.location(ctx.environ())
    agg = ("min(price_copper) as price_copper, max(price_high_copper) as price_high_copper, "
           "max(item_name) as item_name, max(item_id) as item_id, max(_time) as t"
           + (", max(available) as available" if history else ""))
    ops = {"price_copper": "min", "price_high_copper": "max", "item_name": "max", "item_id": "max", "t": "maxtime",
           **({"available": "max"} if history else {})}
    flight = (getattr(own, "vl_url", id(own)), getattr(own, "account_id", None), loc,
              start.replace(second=0, microsecond=0) if start else None, end)
    missing = None
    if want or wanted:
        # Searches sent together share one index read: the same person, shared
        # store and range (its start to the minute: calls a moment apart).
        rows = ahshared.single_flight(("prices-index", *flight), lambda: ahshared.scans(
            own, loc, "max(item_name) as item_name, max(item_id) as item_id",
            {"item_name": "max", "item_id": "max"}, start, end, days=False))
        char, house, rows = _price_house(ctx, args, own, rows)
        if wanted:
            keys, missing = _price_wanted(wanted, rows)
        else:
            keys = _price_search(want, rows)
        home, beside = _price_matches(keys, rows, house, lambda where: ahshared.scans(
            own, loc, agg, ops, start, end, where=where))
        out = _price_items(home, history)
        _price_beside(out, beside)
        has_scans = bool(rows)
    else:
        # The whole house: read and summarized once for every call of the
        # same person, house and range until a new scan arrives (#680).
        key = ("prices-house", *flight, args.get("char"), args.get("ruleset"), args.get("faction"),
               ctx.default_char, ahshared.latest_scan(own, loc, start, end))

        def whole():
            cols = None
            if end is None and not history:
                # The price list's read, shared inside a build (ahshared.build_scope), split by
                # house and hashed once per read: its columns as `agg` names them on a new digest only.
                rows = ahshared.price_rows(own, loc, start=start)
                cols = ("price_copper", "price_high_copper", "item_name", "item_id", "t")
            else:
                rows = ahshared.scans(own, loc, agg, ops, start, end)
            c, h, r = _price_house(ctx, args, own, rows)
            return c, h, bool(r), _house_items(h, r, cols)

        char, house, has_scans, items = ahshared.cached(key, whole)
        out = items.ordered(order)
    if want or wanted:
        out = _price_sorted(out, want, order)
    note = None
    if not has_scans:
        note = "No scan available for the selected house and time range. Check the house or widen the dates."
    elif not out:
        note = "This house has scans in the requested range. No item matched the search in those scans."
    elif missing:
        note = (f"{len(missing)} listed item(s) are in no scan of the house under that exact name or id "
                "(not_found): search one with item to find its spelling.")
    # No scan of the house at all: the count is unknown, never 0 (a scan with nothing matching is 0).
    # The whole house's list is shared: only the page's rows are copied.
    page = copy.deepcopy(out[offset:offset + limit])
    return {"char": char, **page_info(offset, len(page), len(out) if has_scans else None),
            "items": page, "note": note, "sort": order, "house": house or None, "house_name": house_name(house),
            **({"not_found": missing} if wanted else {}),
            "prices": "lowest minimum buyout per unit in the day's latest scan; source names who scanned it "
                      "(Auctionator, ForeverDB or Profiteer)",
            **({"blackwater": BLACKWATER_SAYS} if any("blackwater" in d for d in page) else {}),
            **({"days_are": "each scan day's lowest (low) and highest (high) minimum buyout and the most listed "
                            "(listed); Auctionator keeps no median"} if history else {})}


def t_market(ctx: Ctx, args: dict) -> dict:
    """Battle.net API data (30-day store): the Retail WoW Token and the
    Forever rulesets' status. No auction house: the project reads no Auction
    House API (owner's rule, 2026-11-20); `prices` has the player's own
    Auctionator scans. Not served over the MCP (MARKET below) unless the
    person turned on "Battle.net data to my AI" (mcp_tools, wowstats.tenancy):
    a chat keeps a tool's answer longer than Blizzard's 30 days (docs/mcp.md)."""
    st = ctx.store
    try:
        token = st.metrics('last_over_time(wow_token_price_gold{game="retail"}[3h])')
        week = st.metrics('last_over_time(wow_token_price_gold{game="retail"}[3h] offset 7d)')
        realms = st.metrics("last_over_time(wow_realm_up[15m])")
    except SourceError as e:
        raise ToolError(stores_public_error(e, "wow_token")) from None
    tok = round(float(token[0]["value"][1])) if token else None
    prev = round(float(week[0]["value"][1])) if week else None
    rulesets = [{"name": r["metric"].get("realm") or f"ruleset {r['metric'].get('ruleset_id', '?')}",
                 "up": float(r["value"][1]) >= 1} for r in realms]
    return {"retail_token_gold": tok,
            "retail_token_change_7d": tok - prev if tok is not None and prev is not None else None,
            "rulesets": sorted(rulesets, key=lambda r: r["name"]),
            "source": "Battle.net API, kept 30 days at most"}


# The bank is Syndicator's copy from the last time the character opened it:
# past this many days the answer says how old it is.
BANK_STALE_DAYS = 3
COUNTS_UNLOCK = ("Counts come with a newer shipper: it updates itself within 2 hours of a run, or run the update "
                 "line on your start page.")


def inventory_answer(held: dict | None, want: str = "", limit: int = 50, now: datetime | None = None,
                     offset: int = 0, valued: dict | None = None, sort: str = "name",
                     group: str | None = None) -> dict:
    """The inventory tool's answer from gearsheets.newest_bags' read: one row per
    item (gearsheets.held_items) matching `want` (part of a name, or an id), when
    each container was read, and what to do when the counts or the bank are
    missing or old. `sort` "value": the worthiest first; `group`: only that
    worth group (sell, material, upgrade, keep), with its total (#710)."""
    if sort not in ("name", "value"):
        raise ToolError("sort must be name or value")
    if group is not None and group not in INVENTORY_GROUPS:
        raise ToolError("group must be one of " + ", ".join(INVENTORY_GROUPS))
    if held is None:
        return {**page_info(offset, 0, None), "items": [], "total_items": None,
                "counts_known": False, "bags_at": None, "bank_at": None,
                "note": "no bags read yet (feed wow-bags, from Altoholic or Syndicator): unknown, not 0",
                "unlock": gearworn.SHEET_UNLOCK}
    want = (want or "").strip().lower()
    terms = item_terms(want)
    rows = [r for r in gearsheets.held_items(held)
            if (want == str(r["item_id"]) if want.isdecimal() else all(w in (r["name"] or "").casefold()
                                                                       for w in terms))]
    rows.sort(key=lambda r: ((r["name"] or "").casefold() != want, (r["name"] or "~").casefold(), r["item_id"]))
    worth = {x["item_id"]: x for x in (valued or {}).get("lines") or ()}
    for r in rows:
        r["name"] = r["name"] or f"item {r['item_id']}"
        w = worth.get(r["item_id"])
        if w:
            r.update({"group": w["group"], "unit_copper": w["unit_copper"], "price_from": w["price_from"],
                      "value_copper": w["copper"], **({"thin_market": w["thin_market"]["say"]}
                                                      if w.get("thin_market") else {})})
            if w.get("why"):
                r["why"] = w["why"]  # why a kept item isn't sold ("learn it at Tailoring 260")
            if w.get("ah_unit_copper") and w.get("vendor_unit_copper"):
                # Each unit at the house (after its cut and deposit) beside a vendor's price.
                r["unit_prices"] = {"ah": price_text(w["ah_unit_copper"], "exact"),
                                    "vendor": price_text(w["vendor_unit_copper"], "exact"),
                                    "better": "ah" if w["ah_unit_copper"] > w["vendor_unit_copper"] else "vendor"}
    if group:
        rows = [r for r in rows if r.get("group") == group]
    if sort == "value":
        rows.sort(key=lambda r: -(r.get("value_copper") or 0))  # stable: name order within a worth
    at = held.get("at") or {}
    when = {k: parse_t(at[k]) if at.get(k) else None for k in ("bags", "bank")}
    counts = held.get("counts") or {}
    known = counts.get("bags") is not None and (held.get("bank") is None or counts.get("bank") is not None)
    notes = []
    if held.get("bank") is None:
        notes.append("the bank not seen yet: open it at a banker in game once")
    elif when["bank"] and (now or datetime.now(UTC)) - when["bank"] > timedelta(days=BANK_STALE_DAYS):
        notes.append(f"bank contents last observed in the save on {when['bank'].date().isoformat()}: "
                     "open the bank in game to check them")
    if group and not valued:
        notes.append("no worth known (no prices read), so no item is in a group yet")
    elif not rows:
        notes.append(f"nothing matching {want!r} in the bags or the bank" if want else "the bags and bank are empty")
    page = rows[offset:offset + limit]
    out = {**page_info(offset, len(page), len(rows)), "items": page, "total_items": len(rows), "counts_known": known,
           # Each container's own read; `as_of` (the newest event read) the server adds.
           "bags_at": iso(when["bags"]) if when["bags"] else None,
           "bank_at": iso(when["bank"]) if when["bank"] else None,
           "note": "; ".join(notes) or None}
    if valued:
        # Every line's worth (wowstats.holdings), not only this page's: what selling would raise.
        out["value"] = {k: price_text(c, "exact") for k, c in valued["copper"].items()} | {
            "copper": valued["copper"], "groups": "sell: nothing uses it; material: a reagent of a profession "
                                                  "you have; upgrade: gear to equip; keep: quest items, the "
                                                  "hearthstone, what nobody buys"}
    if group or want:
        # The selection's worth, every matching line, not only this page's.
        sel = sum(r.get("value_copper") or 0 for r in rows)
        out["selection_value"] = {"copper": sel, "gold": price_text(sel, "exact")}
    if not known:
        out["unlock"] = COUNTS_UNLOCK
    return out


# held_valued's answers per account, character and upload (the store's write generation) and day (the
# prices' ages). The page build after each upload works out the stored inventory and mount_goal answers
# (STORED, ui.App.page_answers), which fills this; a read with a filter then finds it (1.3 s warm otherwise
# on a real account, the held items' price rows on a 250k-row store).
_HELD: dict[tuple, tuple] = {}


def held_valued(ctx: Ctx, char: str, upgrades=(), held: dict | None = None) -> dict | None:
    """held_value once per upload (_HELD), else _held_valued."""
    gen = eventstore.generation_of(ctx.store)
    key = (ctx.store.vl_url, ctx.store.account_id, char, tuple(sorted(upgrades)))
    stamp = (gen, datetime.now(UTC).date())
    hit = _HELD.get(key)
    if gen and hit and hit[0] == stamp:
        return hit[1]
    out = _held_valued(ctx, char, upgrades, held)
    if gen:
        _HELD[key] = (stamp, out)
    return out


def _held_valued(ctx: Ctx, char: str, upgrades=(), held: dict | None = None) -> dict | None:
    """The bags and bank valued at the character's prices (wowstats.holdings.held_value); None without a
    bags read. Reads only what it needs: the bags, the newest gear sheet (its professions: what counts as a
    material) and the price rows of the held items alone at the character's house. Not gear_inputs (talents,
    fights, the whole market): on a real account that was 59 s of a cold inventory and 5.6 s of a warm one,
    the market's latest prices over 250k scan rows for 74 items (2026-12-07)."""
    read = one_row(ctx.store)
    held = held if held is not None else gearsheets.newest_bags(gearsheets.held_rows(read, cf(char)))
    if not held:
        return None
    row = gearsheets.pick_sheet(gearsheets.sheet_rows(read, cf(char))) or {}
    sheet = gearsheets.sheet(row) if row else {}
    ids = set(held.get("bags") or ()) | set(held.get("bank") or ())
    ids = sorted(ids | holdings.cooldown_outputs(ids))
    days = max(ahsource.HISTORY_DAYS, ahsource.WINDOW_DAYS)
    rows = ahshared.price_rows(ctx.store.events, ahshared.location(ctx.environ()),
                               start=datetime.now(UTC) - timedelta(days=days), items=ids) if ids else []
    house, rows = ahshared.for_character(ctx.store.events, char, rows) if rows else ({}, [])
    market = {"latest": ahsource.latest(rows, house.get("faction")) if rows else None,
              "scan": {"faction": house.get("faction") or None}}
    who = crafting.who_from(sheet, held, market)
    return holdings.held_value(held, who, card_lookup(), upgrades)


INVENTORY_GROUPS = ("sell", "material", "upgrade", "keep")


def t_inventory(ctx: Ctx, args: dict) -> dict:
    """What the character holds: the bags and the bank in force (wow-bags,
    gearsheets.held_rows), with counts from a shipper that sends them."""
    char = R.resolve_char(ctx, args)
    held = gearsheets.newest_bags(gearsheets.held_rows(one_row(ctx.store), cf(char)))
    try:
        valued = held_valued(ctx, char, held=held) if held else None
    except SourceError:
        valued = None  # no prices is no reason to lose the list
    return {"char": char, **inventory_answer(held, args.get("item") or "", limit_arg(args, 50, 200),
                                             offset=offset_arg(args), valued=valued,
                                             sort=args.get("sort") or "name", group=args.get("group"))}


SOLD_DAYS = 14  # a sale this recent is said beside any advice to get the item again


def recent_sales(ctx: Ctx, char: str, days: int = SOLD_DAYS) -> dict[int | str, dict]:
    """item id, and lower-case item name -> {day, copper, n}: what the character sold on the auction house in
    the last `days` days (ForeverDB's mail ledger, the layer's auction_* measures), the newest day per item.
    The name too: the ledger's mails name the item, an id only when ForeverDB could tell it (the real Robes of
    Insight sale had none). {} when not read."""
    m = R.metrics(ctx, char)
    if m is None:
        return {}
    since = local_range(datetime.now(UTC) - timedelta(days=days), None)["since"]
    try:
        rows = m.ask(metrics=["auction_mails", "auction_price_copper"], group_by=["item_id", "item_name", "time"],
                     grain="day", where=[{"dimension": "auction_outcome", "op": "=", "value": "sale"}], since=since)
    except Exception:  # noqa: BLE001 - the advice stands without it
        logging.getLogger(__name__).exception("gear: no auction sales for %s", char)
        return {}
    out: dict[int | str, dict] = {}
    for r in rows or []:
        if not r.get("auction_mails"):
            continue
        day = str(r.get("day") or r.get("time") or "")[:10]
        got = {"day": day, "copper": int(r.get("auction_price_copper") or 0), "n": int(r["auction_mails"])}
        for key in (int(r["item_id"]) if r.get("item_id") is not None else None,
                    str(r["item_name"]).lower() if r.get("item_name") else None):
            if key is not None and (key not in out or day > out[key]["day"]):
                out[key] = got
    return out


def mark_sold(out: dict, sold: dict[int | str, dict]) -> dict:
    """Every item of a gear answer the character sold lately says so (`you_sold`), and the answer lists them
    (`sold_recently`) with what to say: the eval of 2026-12-09 had gear name Robes of Insight the chest BiS a
    day after the character sold it, with no word of the sale."""
    if not sold or not isinstance(out, dict):
        return out
    hit: dict[int | str, dict] = {}

    def walk(v):
        if isinstance(v, dict):
            iid, name = v.get("item_id"), v.get("item") or v.get("name")
            got = {k: walk(x) for k, x in v.items()}
            key = iid if isinstance(iid, int) and iid in sold else \
                name.lower() if isinstance(name, str) and iid is not None and name.lower() in sold else None
            if key is not None:
                s = sold[key]
                hit[iid] = {"item": name, "item_id": iid, **s}
                got["you_sold"] = f"you sold it on {s['day']} for {price_text(s['copper'], 'exact')}"
            return got
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    got = walk(out)
    if hit:
        got["sold_recently"] = {"items": list(hit.values()),
                                "say": "The character sold these on the auction house lately: never advise buying "
                                       "one back without saying so (when, for how much) and why it is worth it now."}
    return got


def t_gear_sold(ctx: Ctx, args: dict) -> dict:
    """gear, each item the character sold in the last SOLD_DAYS days marked (mark_sold)."""
    out = t_gear(ctx, args)
    if isinstance(out, dict) and isinstance(out.get("char"), str) and not args.get("export"):
        out = mark_sold(out, recent_sales(ctx, out["char"]))
    return out
