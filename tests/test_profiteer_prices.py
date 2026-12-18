"""Forever Profiteer's own scans as a third price source, beside Auctionator
and ForeverDB, per house (SavedVariables/ForeverProfiteer.lua, the player's
own data). The fixture is the real file's layout, trimmed and anonymised:
realms "?-Alliance" and "?-Neutral", each with prices[<itemID>] = {min buyout
per unit, quantity, scan time}. Made-up prices and characters.

Per item, house and day the latest scan wins, wherever it came from, and
the answer names its source; Blackwater (Neutral) stays its own house."""

from __future__ import annotations

import contextlib
import io
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from wow_forever_coach import ahshared, ahsource, eventstore
from wow_forever_coach.mcp import tools
from wow_forever_coach.stores import Store

CHAR = "Hero-Test"
# Yesterday at local noon: inside the readers' window and FRESH_DAYS, whatever the hour of the run.
NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
SCAN = int(NOON.timestamp())
DAY = NOON.strftime("%Y-%m-%d")

def profiteer(alliance: dict, neutral: dict) -> str:
    def house(prices):
        rows = "".join(f'[{i}] = {{\n{p},\n{q},\n{t},\n}},\n' for i, (p, q, t) in prices.items())
        return f'{{\n["hist"] = {{\n}},\n["lastScan"] = {SCAN},\n["prices"] = {{\n{rows}}},\n}}'

    return ('ForeverProfiteerDB = {\n["dbVersion"] = 3,\n["realms"] = {\n'
            f'["?-Alliance"] = {house(alliance)},\n["?-Neutral"] = {house(neutral)},\n}},\n}}\n')

POLESTAR = 'PolestarDB = {\n["alts"] = {\n["chars"] = {\n["Hero Test-PvE"] = {\n["name"] = "Hero Test",\n},\n},\n},\n}\n'

def account(tmp_path, text: str):
    sv = tmp_path / "WTF" / "Account" / "ACCT" / "SavedVariables"
    sv.mkdir(parents=True, exist_ok=True)
    (sv / "ForeverProfiteer.lua").write_text(text, encoding="utf-8")
    (sv / "Polestar.lua").write_text(POLESTAR, encoding="utf-8")
    return sv.parent

def read(shipper, acct, state, fn="extract_profiteer") -> list[dict]:
    out = shipper.Out(dry=True)
    got: list[dict] = []
    out.emit = got.append
    with contextlib.redirect_stderr(io.StringIO()):
        getattr(shipper, fn)(acct, CHAR, state, out)
    return got

def auctionator(item: int, copper: int) -> dict:
    """A wow-prices event as extract_auctionator sends it: the day's local midnight, no time of day."""
    midnight = NOON.replace(hour=0)
    return {"_time": midnight.astimezone(UTC).isoformat().replace("+00:00", "Z"), "feed": "wow-prices",
            "char": CHAR, "source_id": f"price:PvE Alliance:{item}:1", "rev": 1, "item_id": item,
            "item_key": str(item), "item_name": f"Item {item}", "price_copper": copper, "scan_day": DAY,
            "realm": "PvE", "faction": "Alliance"}

def foreverdb(prices: dict) -> str:
    """ForeverDB 0.91's per-house daily summary (tests/test_foreverdb_auctions.py) for the Alliance house."""
    items = ", ".join(f'["{i}"] = "{p},{p},5,1,1"' for i, p in prices.items())
    return ('ForeverDB_DB = {\n["auctions"] = {\n["Madeup Realm 3 PvE|A"] = {\n["f"] = "A",\n'
            f'["r"] = "Madeup Realm 3 PvE",\n["d"] = {{\n["{DAY}"] = {{ {items} }},\n}},\n}},\n}},\n}}\n')

def prices(tmp_path, events: list[dict], items) -> dict:
    loc = f"sqlite:{tmp_path / 'store'}"
    own = Store(loc, account_id=1)
    me = {"_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"), "feed": "wow-character", "char": CHAR,
          "realm": "Madeup Realm 3 PvE", "faction": "Alliance", "source_id": f"character:{CHAR}:1"}
    eventstore.get(loc).append(own.account_id, [json.dumps({k: v for k, v in e.items() if v is not None}).encode()
                                                for e in (me, *events)])
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=CHAR, env={"AH_SHARED_STORE": ""})
    return tools.t_prices(ctx, {"items": [str(i) for i in items]}), own

def test_each_house_alone_and_sent_once(shipper, tmp_path):
    """Profiteer alone: one event per house and item scan, the ruleset from Polestar's characters,
    Blackwater as Neutral; read again nothing goes, a newer scan of one item sends that one."""
    acct = account(tmp_path, profiteer({101: (2600, 13, SCAN), 102: (1400, 6, SCAN)}, {101: (2800, 1, SCAN + 60)}))
    state: dict = {}
    got = read(shipper, acct, state)
    by = {(e["faction"], e["item_id"]): e for e in got}
    assert sorted(by) == [("Alliance", 101), ("Alliance", 102), ("Neutral", 101)]
    assert {k: by[("Alliance", 101)][k] for k in ("realm", "price_copper", "available", "scan_day", "scan_at",
                                                    "house_from", "feed")} == {
        "realm": "PvE", "price_copper": 2600, "available": 13, "scan_day": DAY, "scan_at": SCAN,
        "house_from": "profiteer", "feed": "wow-prices"}
    assert read(shipper, acct, state) == []
    account(tmp_path, profiteer({101: (2500, 12, SCAN + 3600), 102: (1400, 6, SCAN)}, {101: (2800, 1, SCAN + 60)}))
    again = read(shipper, acct, state)
    assert [(e["item_id"], e["price_copper"]) for e in again] == [(101, 2500)]
    # No Profiteer file: nothing, and no error.
    (acct / "SavedVariables" / "ForeverProfiteer.lua").unlink()
    assert read(shipper, acct, {}) == []

def test_profiteer_alone_is_priced_and_named(shipper, tmp_path):
    acct = account(tmp_path, profiteer({101: (2600, 13, SCAN)}, {}))
    got, _ = prices(tmp_path, read(shipper, acct, {}), [101])
    (item,) = got["items"]
    assert (item["latest_copper"], item["latest_day"], item["source"]) == (2600, DAY, "Profiteer")

def test_same_day_the_latest_scan_wins_and_says_its_source(shipper, tmp_path):
    """Auctionator, ForeverDB and Profiteer on one day: Profiteer's scan has its own time, the others only
    the day, so it is the latest. Two day-only sources on one day: the lower, as before."""
    acct = account(tmp_path, profiteer({101: (3000, 4, SCAN)}, {}))
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(foreverdb({101: 2000, 102: 1500}), encoding="utf-8")
    evs = [*read(shipper, acct, {}), *read(shipper, acct, {}, "extract_foreverdb_auctions"),
           auctionator(101, 1000), auctionator(102, 1800)]
    got, own = prices(tmp_path, evs, [101, 102])
    by = {d["item_id"]: d for d in got["items"]}
    # Profiteer's 30s beats both cheaper day-only prices: the min of all three would have said 10s.
    assert (by[101]["latest_copper"], by[101]["source"]) == (3000, "Profiteer")
    assert (by[102]["latest_copper"], by[102]["source"]) == (1500, "ForeverDB")
    # The gear advice and crafting read the same rows (ahsource): the same price, the same source.
    rows = ahshared.price_rows(own, "")
    sale = ahsource.on_sale(rows, "Alliance", ruleset="PvE")
    assert (sale["items"][101]["price_copper"], sale["items"][101]["source"]) == (3000, "profiteer")
    assert sale["scan"]["day"] == DAY

def test_blackwater_stays_apart_from_alliance(shipper, tmp_path):
    """Profiteer's Neutral house is Blackwater: never the Alliance price, shown beside it with its source.
    The freshness of a house is its own newest scan, from any source."""
    later = SCAN + 3600
    acct = account(tmp_path, profiteer({101: (2600, 13, SCAN)}, {101: (2000, 2, later)}))
    got, own = prices(tmp_path, [*read(shipper, acct, {}), auctionator(102, 900)], [101, 102])
    by = {d["item_id"]: d for d in got["items"]}
    assert got["house_name"] == "Alliance auction house"
    assert (by[101]["latest_copper"], by[101]["source"]) == (2600, "Profiteer")
    assert (by[101]["blackwater"]["latest_copper"], by[101]["blackwater"]["source"]) == (2000, "Profiteer")
    assert (by[102]["latest_copper"], by[102]["source"]) == (900, "Auctionator")
    rows = ahshared.price_rows(own, "")
    neutral = ahsource.on_sale([r for r in rows if r.get("faction") == "Neutral"], None)
    assert neutral["scan"]["faction"] == "Neutral" and neutral["scan"]["day"] == DAY


def test_the_professions_market_read_prices_all_three_sources(shipper, tmp_path):
    """The read the professions and gear answers price from (views gear_inputs: ahshared.for_character, then
    ahsource.market) on a store holding Auctionator, ForeverDB and Profiteer scans, Blackwater beside: priced,
    latest scan wins, the house's own. 17 Dec: this read failed in production and the answer said the market
    couldn't be read, every mat unpriced."""
    from wow_forever_coach.mcp import proftools

    acct = account(tmp_path, profiteer({101: (3000, 4, SCAN)}, {101: (2000, 2, SCAN + 60)}))
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(foreverdb({101: 2500, 102: 1500}), encoding="utf-8")
    evs = [*read(shipper, acct, {}), *read(shipper, acct, {}, "extract_foreverdb_auctions"),
           auctionator(101, 1000), auctionator(103, 700)]
    _, own = prices(tmp_path, evs, [101])
    rows = ahshared.price_rows(own, "", start=datetime.now(UTC) - timedelta(days=ahsource.WINDOW_DAYS))
    assert {r.get("source") for r in rows} == {"auctionator", "foreverdb", "profiteer"}
    house = ahshared.for_character(own, CHAR, rows)[1]
    mk = ahsource.market({"items": house, "money": [{"_time": "2026-12-17T10:00:00Z", "realm": "PvE",
                                                     "money_copper": "100000"}]},
                         faction="Alliance", money=100000)
    latest = mk["latest"]
    assert (latest[101]["price_copper"], latest[101]["source"]) == (3000, "profiteer")
    assert (latest[102]["price_copper"], latest[102]["source"]) == (1500, "foreverdb")
    assert (latest[103]["price_copper"], latest[103]["source"]) == (700, "auctionator")
    from wow_forever_coach import crafting

    who = crafting.crafter_of({"faction": "Alliance", "professions": []}, None, mk)
    ah = proftools._ah_state({"market": mk}, who)
    assert ah["state"] == "priced" and ah["prices_known"] and ah["ruleset"] == "PvE"
    # A store failure is said with its cause, not swallowed.
    down = proftools._ah_state({"market": None, "market_error": "StoreOutOfMemory"}, who)
    assert down["state"] == "unavailable" and down["cause"] == "StoreOutOfMemory"
