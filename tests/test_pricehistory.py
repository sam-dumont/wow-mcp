"""The auction house price history store (wowstats.pricehistory) and the full page's route to it."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, datetime, timedelta

from wowstats import pricehistory, ui


class Scans:
    """A store holding wow-prices day rows: {day: [(item_key, name, lo, hi, av)]}, one house."""

    stream = ""

    def __init__(self, days: dict):
        self.days = days
        self.reads: list[str] = []
        self.windows: dict[str, tuple] = {}

    def vl_direct(self, query, keys=(), ops=None, limit=0, start=None, end=None):
        self.reads.append(query)
        if m := re.search(r'scan_day:="?([\d-]+)', query):
            self.windows[m.group(1)] = (start, end)
        if "max(_time) as t, count() as n" in query:
            n = sum(len(v) for v in self.days.values())
            return [{"t": max(self.days, default=""), "n": n}]
        if "stats by (scan_day)" in query:
            return [{"scan_day": d, "n": len(v)} for d, v in self.days.items()]
        if "scan_day:=" not in query:
            return []  # the characters' houses (Store._houses): none here
        day = re.search(r'scan_day:="?([\d-]+)', query).group(1)
        return [{"item_key": k, "scan_day": day, "realm": "Normal", "faction": "Alliance", "lo": lo, "hi": hi,
                 "av": av, "name": name, "item_id": k, "t": f"{day}T12:00:00Z"}
                for k, name, lo, hi, av in self.days.get(day, [])]


def test_the_store_reads_each_scan_day_once_then_only_the_newest_again():
    own = Scans({"2026-12-01": [("2592", "Wool Cloth", 40, 90, 200)],
                 "2026-12-02": [("2592", "Wool Cloth", 35, 80, 150), ("4306", "Silk Cloth", 120, None, 40)]})
    st = pricehistory.Store()
    assert st.refresh(own, "") is True
    got = st.history("2592")
    assert got["item"] == "Wool Cloth" and [h["faction"] for h in got["houses"]] == ["Alliance"]
    assert got["houses"][0]["series"] == [{"day": "2026-12-01", "lo": 40, "hi": 90, "available": 200},
                                          {"day": "2026-12-02", "lo": 35, "hi": 80, "available": 150}]
    assert st.history("4306")["houses"][0]["series"][0]["hi"] is None
    # Each day read over the UTC days around it, not the whole history (74 to 100 s a refresh, 18 Dec).
    assert {d: (a.isoformat(), z.isoformat()) for d, (a, z) in own.windows.items()} == {
        "2026-12-01": ("2026-11-30T00:00:00+00:00", "2026-12-02T23:59:59.999999+00:00"),
        "2026-12-02": ("2026-12-01T00:00:00+00:00", "2026-12-03T23:59:59.999999+00:00")}
    # No new scan: one count read, nothing else.
    n = len(own.reads)
    assert st.refresh(own, "") is False and len(own.reads) == n + 1
    # The newest day widens and a new day comes: only those two are read again.
    own.days["2026-12-02"] = [("2592", "Wool Cloth", 30, 95, 160)]
    own.days["2026-12-03"] = [("2592", "Wool Cloth", 33, 70, 90)]
    n = len(own.reads)
    assert st.refresh(own, "") is True
    day_reads = [q for q in own.reads[n:] if "scan_day:=" in q]
    assert len(day_reads) == 2
    series = st.history("2592")["houses"][0]["series"]
    assert [(p["day"], p["lo"], p["hi"]) for p in series] == [("2026-12-01", 40, 90), ("2026-12-02", 30, 95),
                                                              ("2026-12-03", 33, 70)]
    assert [x["item"] for x in st.search("cloth")] == ["Silk Cloth", "Wool Cloth"]
    silk = st.search("4306")
    assert [(x["item_key"], x["item"], x["price"], x["day"], x["scans"]) for x in silk] == [
        ("4306", "Silk Cloth", 120, "2026-12-02", 1)]
    assert st.history("999") is None
    sz = st.size()
    assert sz["items"] == 2 and sz["points"] == 4 and sz["bytes"] == 4 * 6 * 8


def test_a_house_sized_history_stays_compact_and_answers_in_milliseconds():
    # 30k items over 10 scan days, about a real house's scan (#680: ~30k events a scan).
    days = {f"2026-11-{d:02d}": [(str(i), f"Item {i}", 100 + d, 200 + d, d) for i in range(1, 30001)]
            for d in range(20, 30)}
    st = pricehistory.Store()
    t0 = time.perf_counter()
    st.refresh(Scans(days), "")
    built = time.perf_counter() - t0
    sz = st.size()
    assert sz["points"] == 300000 and sz["bytes"] == 300000 * 48  # 13.7 MiB of arrays
    t0 = time.perf_counter()
    for i in range(1, 101):
        st.history(str(i * 17))
    per = (time.perf_counter() - t0) / 100
    assert per < 0.01, per
    assert built < 30, built


def test_the_full_page_serves_an_items_history_from_the_store(run_app, monkeypatch):
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off"})
    app.price_history.refresh(Scans({"2026-12-01": [("2592", "Wool Cloth", 40, 90, 200)]}), "")
    # Read after a build (prebuilt), never by a request.
    monkeypatch.setattr(pricehistory.Store, "refresh", lambda *a: (_ for _ in ()).throw(AssertionError("read")))
    r = run_app(app)
    status, _, body = r.get("/api/price-history?item=2592")
    got = json.loads(body)
    assert status == 200 and got["houses"][0]["series"][0]["lo"] == 40
    status, _, body = r.get("/api/price-history?q=wool")
    assert status == 200 and json.loads(body)["items"][0]["item_key"] == "2592"
    assert r.get("/api/price-history?item=x%22%29%20or%20*")[0] == 400
    assert json.loads(r.get("/api/price-history?item=1")[2])["houses"] == []


def test_an_unnamed_scan_item_takes_the_catalogs_name():
    """Auctionator's rows carry ids; the dialog read "Item 10001" (owner, 9 Dec). forever-db's catalog names it,
    and only an id nowhere named stays unnamed."""
    from wowstats import forever

    assert pricehistory.catalog_name("10001") == forever.item_name(10001) is not None
    assert pricehistory.catalog_name("g:10001:0") == forever.item_name(10001)
    assert pricehistory.catalog_name("999999999") is None


def test_a_search_finds_an_item_past_the_price_lists_first_3000():
    """The owner, 9 Dec: "mooncloth" found nothing in the prices card, which filtered the 3,000 first items by
    name of 75,783. The search runs over every scanned item and gives each the list's price, day and change."""
    scans = {"2026-12-0" + str(d): [(str(10000 + i), f"Aaa Item {i:05d}", 100 + d, 200, 5) for i in range(3500)]
             + [("14342", "Mooncloth", 560000 - d * 1000, 600000, 4)] for d in (1, 2)}
    st = pricehistory.Store()
    st.refresh(Scans(scans), "")
    hit = st.search("mooncloth")
    assert [(x["item"], x["price"], x["change"], x["day"]) for x in hit] == [
        ("Mooncloth", 558000, -1000, "2026-12-02")]
    assert [p["lo"] for p in hit[0]["series"]] == [559000, 558000]
    assert len(st.search("aaa item")) == pricehistory.SEARCH_MAX == 60


class Shared:
    """The shared space: wow-prices day rows by house {(ruleset, faction): {day: [(item_key, lo)]}}."""

    def __init__(self, houses: dict):
        self.houses = houses
        self.day_reads: list[tuple] = []
        self.go = threading.Event()

    def vl_direct(self, query, keys=(), ops=None, limit=0, start=None, end=None):
        days = sorted({d for by in self.houses.values() for d in by})
        if "max(_time) as t, count() as n" in query:
            return [{"t": days[-1], "n": sum(len(v) for by in self.houses.values() for v in by.values())}]
        if "stats by (scan_day)" in query:
            return [{"scan_day": d, "n": 1} for d in days]
        self.go.wait(5)  # until every store refreshing has joined
        day = re.search(r'scan_day:="?([\d-]+)', query).group(1)
        house = re.search(r'ruleset:="([^"]+)" faction:="([^"]+)"', query).groups()
        self.day_reads.append((house, day))
        time.sleep(0.01)
        return [{"item_key": k, "scan_day": day, "ruleset": house[0], "faction": house[1], "price_from": "auctionator",
                 "lo": lo, "hi": lo * 2, "av": 3, "name": f"Item {k}", "item_id": k, "t": f"{day}T12:00:00Z"}
                for k, lo in self.houses[house].get(day, [])]


def test_stores_refreshing_at_once_read_each_house_day_once_and_log_their_phases(monkeypatch):
    """18 Dec: the full page's four people's stores refreshed after the same check, and three each read the
    whole house history (66, 74 and 97 s, from one start). A house's day rows are read once for all of them."""
    from wowstats import ahshared

    shared = Shared({("Normal", "Alliance"): {"2026-12-01": [("2592", 40)], "2026-12-02": [("2592", 35)]},
                     ("Normal", "Neutral"): {"2026-12-02": [("4306", 120)]}})
    monkeypatch.setattr(ahshared, "store", lambda loc: shared)
    monkeypatch.setattr(ahshared, "homes", lambda own: {("Normal", "Alliance")})
    joined, real_join = [], pricehistory.HOUSE_DAYS.join

    def join(who, keys):
        real_join(who, keys)
        joined.append(who)
        if len(joined) == 2:
            shared.go.set()

    monkeypatch.setattr(pricehistory.HOUSE_DAYS, "join", join)
    built, real_init = [], pricehistory.HousePart.__init__

    def init(self, rows, ctx):
        built.append(len(rows))
        real_init(self, rows, ctx)

    monkeypatch.setattr(pricehistory.HousePart, "__init__", init)
    stores = [pricehistory.Store(), pricehistory.Store()]
    runs = [threading.Thread(target=st.refresh, args=(Scans({}), "shared")) for st in stores]
    for t in runs:
        t.start()
    for t in runs:
        t.join(10)
    # Two houses (the side's and the ruleset's neutral one) a day, two days: four reads, not eight.
    assert sorted(shared.day_reads) == sorted(set(shared.day_reads)) and len(shared.day_reads) == 4
    # Finished once too (rows and merge were 26-30 s and 17-22 s a refresh, each store on the same house).
    assert len(built) == 4 and stores[0].points == stores[1].points and stores[0].names == stores[1].names
    for st in stores:
        assert [p["lo"] for p in st.history("2592")["houses"][0]["series"]] == [40, 35]
        assert st.history("4306")["houses"][0]["faction"] == "Neutral"
    phases = [st.size()["phases"] for st in stores]
    assert sum(p["shared"] for p in phases) == 4 and all(p["house_days"] == 4 for p in phases)
    text = pricehistory.phases_text(stores[0].size())
    assert re.fullmatch(r" \(2 days: list [\d.]+ s, own read [\d.]+ s, house read [\d.]+ s \(\d of 4 house-days "
                        r"from another store's read\), rows [\d.]+ s, merge [\d.]+ s\)", text), text
    assert not pricehistory.HOUSE_DAYS._rows  # nothing kept once the refreshes are done


def test_a_cold_prices_answer_reads_nothing_once_the_store_has_read(tmp_path, monkeypatch):
    """The whole house's prices (the MCP's `prices`, the page's price list) come from the price history
    store's read, made per new scan: a cold call made 9 store reads and took 11.9 s on a 55,000-item house
    (rebuild_perf first_ask --house). Same answer as the live read, and what the store read goes with it."""
    from types import SimpleNamespace

    from wowstats import ahshared, answerdeps, eventstore, stores
    from wowstats.mcp import tools

    day = (datetime.now(UTC) - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    char = "Ada-Normal"
    evs = [{"_time": day.isoformat(), "feed": "wow-character", "char": char, "realm": "Normal",
            "faction": "Alliance", "source_id": "character:1"}]
    for d in (0, 2):
        t = day - timedelta(days=d)
        evs += [{"_time": t.isoformat(), "feed": "wow-prices", "char": char, "source_id": f"price:{i}:{d}",
                 "item_id": 1000 + i, "item_key": str(1000 + i), "item_name": f"Item {i}",
                 "price_copper": 100 + i + d, **({"price_high_copper": 200 + i} if i % 2 else {}), "available": 3,
                 "scan_day": t.strftime("%Y-%m-%d"), "realm": "Normal", "faction": "Alliance"} for i in range(30)]
    loc = f"sqlite:{tmp_path}"
    eventstore.get(loc).append(0, [json.dumps(e).encode() for e in evs])
    own = stores.Store(loc, account_id=0)
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=char, env={})
    start = datetime.now(UTC) - timedelta(days=30)
    live_rows, live = ahshared.price_rows(own, "", start=start), tools.t_prices(ctx, {})

    ph = pricehistory.Store()
    assert ph.refresh(own, "")
    ahshared.prepare(own, "", ph)
    reads = []
    real = stores.Store.vl_direct
    monkeypatch.setattr(stores.Store, "vl_direct", lambda self, q, *a, **k: reads.append(q) or real(self, q, *a, **k))
    with answerdeps.capturing() as deps:
        got = tools.t_prices(ctx, {})
    assert reads == [] and got == live and got["items"] and got["house"] == {"ruleset": "Normal", "faction": "Alliance"}
    assert answerdeps.events_token(loc, 0, "*", "wow-prices") in deps  # an upload after it makes it stale

    def norm(rows):
        return sorted((r["item_key"], r["scan_day"], r["ruleset"], r["faction"], int(r["lo"]),
                       int(r["hi"]) if r.get("hi") is not None else None, int(r["av"]), r.get("name"),
                       str(r.get("item_id")), r["source"], stores.parse_t(r["t"])) for r in rows)

    assert norm(ahshared.price_rows(own, "", start=start)) == norm(live_rows) and len(live_rows) == 60
    assert reads == []


def test_a_price_read_waits_for_the_stores_first_read_instead_of_reading_the_house_beside_it():
    """0.16.40's first `dungeons` after a start read the whole house while the store's first read, queued
    behind the warm-up, read it too: 81.8 s, 59 of them in no stage. A reader now waits for a first read
    under way or waiting for its turn (stage wait:price_history), never in the refresh's own thread or a
    warm-up step's (the refresh waits for that one)."""
    from types import SimpleNamespace

    from wowstats import ahshared, calltrace, warmup

    own = SimpleNamespace(vl_url="sqlite:x", account_id=7, stream="")
    ph = pricehistory.Store()
    ahshared.prepare(own, "", ph)
    assert ahshared.prepared(own, "") is None  # no read under way: the caller reads the house itself

    in_read, release, got = threading.Event(), threading.Event(), {}

    def refresh():
        with ph.reading():
            assert ahshared.prepared(own, "") is None  # the refresh itself never waits for itself
            in_read.set()
            release.wait(5)
            ph.mark = "scan-1"

    def reader():
        with calltrace.tracing() as stages:
            got["src"] = ahshared.prepared(own, "")
        got["stages"] = stages

    r = threading.Thread(target=refresh)
    r.start()
    assert in_read.wait(5)
    w = threading.Thread(target=reader)
    w.start()
    w.join(0.2)
    assert w.is_alive()  # waiting for the store
    release.set()
    w.join(5)
    r.join(5)
    assert got["src"] is ph and got["stages"]["wait:price_history"][1] == 1

    ph2 = pricehistory.Store()
    ahshared.prepare(own, "", ph2)
    turns = warmup.Turns()
    with ph2.reading(), turns.step():  # a refresh waiting for its turn behind this step
        real, warmup.TURNS = warmup.TURNS, turns
        try:
            assert ahshared.prepared(own, "") is None  # the step reads the house itself, never waits
        finally:
            warmup.TURNS = real


def test_a_store_finishes_the_shared_houses_once_and_its_own_scans_as_the_whole_read_would():
    """The houses' finished groups are shared (HousePart) and each person's own scans combined after: the
    same points, in the same order for each item, as ahshared.finish over the own and the houses' rows. Own
    rows tie, win, lose and add a Blackwater value (a labelled neutral scan of their own)."""
    from wowstats import ahshared
    from wowstats.pricehistory import HousePart, _combine, _entry

    day = "2026-12-02"

    def row(key, faction, lo, src="auctionator", **more):
        return {"item_key": key, "scan_day": day, "ruleset": "PvE", "faction": faction, "price_from": src,
                "lo": str(lo), "hi": str(lo * 2), "av": "3", "name": f"Item {key}", "item_id": key,
                "t": f"{day}T12:00:00Z", **more}

    side = [row("1", "Alliance", 50), row("1", "Alliance", 45, "profiteer", scan_at="1764676800"),
            row("2", "Alliance", 70), row("3", "Alliance", 30), row("4", "Alliance", 80),
            row("5", "Alliance", 90, name=""), row("6", "Alliance", 40), row("7", "Alliance", 66),
            {**row("8", "Alliance", 1), "lo": ""}]
    neutral = [row("3", "Neutral", 30, "foreverdb"), row("4", "Neutral", 81, "foreverdb", av="3"),
               row("9", "Neutral", 12, "foreverdb")]

    def mine(key, lo, faction="Alliance", **more):
        r = {**row(key, faction, lo, **more), "house_from": more.pop("src", "auctionator")}
        r.pop("price_from")
        return r

    own = [mine("2", 70), mine("6", 39), mine("7", 66, name=""), mine("10", 5), mine("4", 80),
           {**mine("7", 60, faction="Neutral"), "house_from": "foreverdb"}]
    n = HousePart(neutral, None)
    parts = [HousePart(side, n), n]
    got = _combine(ahshared.at_last_scan([dict(r) for r in own], pricehistory.LAST_OUTS), parts)
    want = ahshared.finish([dict(r) for r in own] + side + neutral, ahshared.PRICE_AGG, ahshared.PRICE_OPS)

    def by_item(entries):
        out = {}
        for key, house, pt, name, item_id in entries:
            out.setdefault(key, []).append((house, pt, name, item_id))
        return out

    as_finished = [_entry({**r, "price_from": r["source"]}) for r in want]
    assert by_item(got) == by_item(e for e in as_finished if e) and len(got) == 11
    # The profiteer scan wins its day, the Blackwater low takes item 3's side row out, the own neutral
    # scan of item 7 makes the side's most listed Blackwater's (unknown), on the house's row too.
    assert [h for h, *_ in by_item(got)["3"]] == ["PvE/Neutral"] and by_item(got)["1"][0][1][0] == 45
    assert [(h, pt[:3]) for h, pt, *_ in by_item(got)["7"]] == [("PvE/Alliance", (66, 132, -1)),
                                                               ("PvE/Neutral", (60, 120, 3))]
    # Without the own scan of item 7's side row: the house's row is finished again with the own value.
    rest = [own[0], own[1], own[5]]
    got = _combine(ahshared.at_last_scan([dict(r) for r in rest], pricehistory.LAST_OUTS), parts)
    want = ahshared.finish([dict(r) for r in rest] + side + neutral, ahshared.PRICE_AGG, ahshared.PRICE_OPS)
    assert by_item(got) == by_item(e for r in want if (e := _entry({**r, "price_from": r["source"]})))
    assert [(h, pt[:3]) for h, pt, *_ in by_item(got)["7"]] == [("PvE/Neutral", (60, 120, 3)),
                                                               ("PvE/Alliance", (66, 132, -1))]
