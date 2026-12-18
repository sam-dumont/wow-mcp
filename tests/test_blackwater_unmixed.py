"""Auctionator's faction day without Blackwater's numbers (wow_forever_coach.ahshared.unmixed). Auctionator keys a
ruleset's prices by the player's faction, so a scan at the neutral house widens the faction's day; a labelled
neutral scan of the same item and day (Profiteer, its real file's layout: tests/test_profiteer_prices.py) names
the numbers that are Blackwater's. Made-up items and characters, the live day's prices."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_profiteer_prices import CHAR, SCAN, account, auctionator, prices, profiteer, read
from wow_forever_coach import ahshared
from wow_forever_coach.mcp import tools


def test_auctionators_faction_day_drops_what_blackwater_priced(shipper, tmp_path):
    """Auctionator keys its prices "PvE Alliance" wherever the scan ran, so a scan at Blackwater widens the
    Alliance day: on the live file its high was Blackwater's minimum buyout to the copper, as Profiteer's
    Neutral scan of the same item and day says. That high (and a listed equal to Blackwater's) is no
    Alliance number; a low equal to Blackwater's leaves no Alliance low from Auctionator at all."""
    acct = account(tmp_path, profiteer({}, {101: (14039, 48, SCAN), 102: (3801, 176, SCAN), 103: (900, 3, SCAN)}))
    evs = [*read(shipper, acct, {}),
           {**auctionator(101, 4532), "price_high_copper": 14039, "available": 1167},
           {**auctionator(102, 1475), "price_high_copper": 3801, "available": 176},
           {**auctionator(103, 900), "price_high_copper": 1200, "available": 7},
           {**auctionator(104, 500), "price_high_copper": 700, "available": 9}]
    _, own = prices(tmp_path, evs, [101])
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=CHAR, env={"AH_SHARED_STORE": ""})
    hist = tools.t_prices(ctx, {"items": ["101", "102", "103", "104"], "history": True})
    days = {d["item_id"]: d["days"] for d in hist["items"]}
    assert [(d["low_copper"], d["high_copper"], d["listed"]) for d in days[101]] == [(4532, None, 1167)]
    assert [(d["low_copper"], d["high_copper"], d["listed"]) for d in days[102]] == [(1475, None, None)]
    # Its low is Blackwater's: no Alliance day for it.
    assert 103 not in days
    # No Blackwater scan of the item that day: Auctionator's day as it was.
    assert [(d["low_copper"], d["high_copper"], d["listed"]) for d in days[104]] == [(500, 700, 9)]
    by = {d["item_id"]: d for d in hist["items"]}
    assert by[101]["latest_high"] is None and by[101]["blackwater"]["latest_copper"] == 14039
    # The page, the gear advice and crafting read the same rows (price_rows).
    rows = {r["item_key"]: r for r in ahshared.price_rows(own, "") if r.get("faction") == "Alliance"}
    assert (rows["101"]["hi"], int(rows["101"]["av"])) == (None, 1167) and "103" not in rows
