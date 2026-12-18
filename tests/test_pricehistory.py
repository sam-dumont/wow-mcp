"""The auction house price history store (wowstats.pricehistory) and the full page's route to it."""

from __future__ import annotations

import json
import re
import time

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
    assert sz["items"] == 2 and sz["points"] == 4 and sz["bytes"] == 4 * 4 * 8


def test_a_house_sized_history_stays_compact_and_answers_in_milliseconds():
    # 30k items over 10 scan days, about a real house's scan (#680: ~30k events a scan).
    days = {f"2026-11-{d:02d}": [(str(i), f"Item {i}", 100 + d, 200 + d, d) for i in range(1, 30001)]
            for d in range(20, 30)}
    st = pricehistory.Store()
    t0 = time.perf_counter()
    st.refresh(Scans(days), "")
    built = time.perf_counter() - t0
    sz = st.size()
    assert sz["points"] == 300000 and sz["bytes"] == 300000 * 32  # 9.2 MiB of arrays
    t0 = time.perf_counter()
    for i in range(1, 101):
        st.history(str(i * 17))
    per = (time.perf_counter() - t0) / 100
    assert per < 0.01, per
    assert built < 30, built


def test_the_full_page_serves_an_items_history_from_the_store(run_app):
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off"})
    app.price_history.refresh(Scans({"2026-12-01": [("2592", "Wool Cloth", 40, 90, 200)]}), "")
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
