"""Units listed (sam-dumont/wow-mcp#545): the shipper sends `available` on every wow-prices
event, the shared copy keeps it, the scans read it as `av` (ahshared
PRICE_AGG) and the profession pricing caps auction sales with it. Checked
on 2026-12-06 against a dry-run of the shipper: every one of 214,671 price
events carried it, so a crafted item is not vendor-only for lack of it."""

import time

from wow_forever_coach import ahshared, ahsource, craftdata, crafting

BAG = 10051  # Red Mageweave Bag


def test_a_crafted_items_units_listed_reach_the_auction_cap():
    day = "2026-12-05"
    ev = {"_time": f"{day}T00:00:00Z", "feed": "wow-prices", "realm": "Fixture", "faction": "Alliance",
          "item_id": BAG, "item_key": str(BAG), "item_name": "Red Mageweave Bag", "price_copper": 18000,
          "price_high_copper": 19000, "available": 40, "scan_day": day}
    s = ahshared.shared_event(ev)
    assert s["available"] == 40
    # One row as PRICE_AGG names its columns.
    assert "max(available) as av" in ahshared.PRICE_AGG
    row = {"item_key": s["item_key"], "scan_day": day, "ruleset": s["ruleset"], "faction": s["faction"],
           "lo": s["price_copper"], "hi": s["price_high_copper"], "av": s["available"], "name": s["item_name"],
           "item_id": s["item_id"], "t": s["_time"]}
    now = time.mktime((2026, 12, 5, 12, 0, 0, 0, 0, -1))
    got = ahsource.latest([row], "Alliance", now)[BAG]
    assert got["listed"] == 40
    who = craftdata.Who(prices={BAG: got}, auction_faction="Alliance")
    assert crafting.ah_room(BAG, who) == min(crafting.MAX_BATCH, int(40 * crafting.AH_SHARE))


def test_an_event_without_units_listed_is_still_priced():
    """An older shipper's event without `available`: kept, priced, and sold to a vendor only."""
    ev = {"_time": "2026-12-05T00:00:00Z", "feed": "wow-prices", "realm": "Fixture", "faction": "Alliance",
          "item_key": str(BAG), "price_copper": 18000, "scan_day": "2026-12-05"}
    s = ahshared.shared_event(ev)
    assert s is not None and "available" not in s
    row = {"item_key": s["item_key"], "scan_day": s["scan_day"], "ruleset": s["ruleset"], "faction": s["faction"],
           "lo": s["price_copper"], "hi": None, "av": None, "name": None, "item_id": None, "t": s["_time"]}
    got = ahsource.latest([row], "Alliance", time.mktime((2026, 12, 5, 12, 0, 0, 0, 0, -1)))[BAG]
    assert got["price_copper"] == 18000 and got["listed"] is None
    assert crafting.ah_room(BAG, craftdata.Who(prices={BAG: got}, auction_faction="Alliance")) == 0
