"""The profession advice's method (wowstats.crafting, wowstats.ahsource):
the sale value of a made item, the auction deposit, the craft counts with
a margin for bad luck, the patterns Polestar's guide buys, and the route
picked by gold net of resale. Rules from Crafter's Journal (GPL-3.0, read,
not copied), Forever's AuctionHouse client table and CMaNGOS; small numbers
on the committed craft data (data/craft-reference.json)."""

import pytest

from wowstats import ahsource, crafting

TAILORING = 197
BELT, CORD = 18402, 1257462  # Runecloth Belt (known at 226), Ghostweave Cord (Pattern 254074)


def test_market_value_is_the_median_without_one_day_dips_and_spikes():
    days = [("d1", 100, 5), ("d2", 40, 5), ("d3", 110, 5), ("d4", 300, 5), ("d5", 105, 5), ("d6", 120, 9)]
    v = ahsource.market_value(days)
    # d2 is under half of both neighbours, d4 over double both: left out; the median of 100, 105, 110, 120.
    assert (v["median_copper"], v["median_days"], v["days_dropped"], v["listed"]) == (107, 4, 2, 9)
    # A newest day over three times the day before is a spike until it repeats, unless 20 or more are listed.
    assert ahsource.market_value([("a", 100, 5), ("b", 400, 5)])["median_copper"] == 100
    assert ahsource.market_value([("a", 100, 5), ("b", 400, 20)])["median_copper"] == 250
    assert ahsource.market_value([]) is None


def test_latest_carries_the_median_and_the_units_listed():
    rows = [{"item_key": "14047", "lo": lo, "av": av, "scan_day": f"2026-11-2{d}", "t": f"2026-11-2{d}T10:00:00Z",
             "ruleset": "PvE", "faction": "Alliance"} for d, lo, av in ((0, 500, 80), (1, 100, 3), (2, 520, 90))]
    got = ahsource.latest(rows, "Alliance", 1795435200.0)[14047]  # 2026-11-23
    assert (got["price_copper"], got["median_copper"], got["listed"], got["days_dropped"]) == (520, 510, 90, 1)


def test_craft_counts_carry_half_a_deviation_of_bad_luck():
    # Orange: a point a craft, no margin.
    assert crafting.crafts_spread(10, 14, 20, 40) == 0 and crafts(10, 14, 20, 40) == 4
    # From 0 to 2 at yellow 0, grey 2: chances 1 and 1/2, mean 3, variance 0 + (1/2)/(1/4) = 2.
    assert crafting.crafts_spread(0, 2, 0, 2) == pytest.approx(2 ** 0.5)
    assert crafts(0, 2, 0, 2) == 4  # 3 + 0.5 * 1.414 = 3.7
    assert crafts(5, 7, 0, 6) is None  # grey at 6, before 7


def crafts(a, b, y, g):
    return crafting.crafts_to_buy(a, b, y, g)


def test_deposit_and_cut_follow_the_client_table():
    # Red Mageweave Bag at its vendor price (the client's SellPrice in the craft data): a 24 h listing at a
    # faction house holds 12 two-hour spans at 5%.
    v = crafting.vendor_sell(10051)
    assert v == crafting.reference()["sell"]["10051"] > 0
    assert crafting.deposit(10051) == v * 12 * 5 // 100
    assert crafting.deposit(10051, 2, "neutral", 2) == v * 2 * 25 // 100
    who = crafting.Who(prices={10051: {"median_copper": 18700, "listed": 25}}, auction_faction="Alliance")
    sale = crafting.sale_value(10051, who)
    assert (sale["proceeds_copper"], sale["ah_room"]) == (18700 - 935 - v * 12 * 5 // 100, 7)  # 30% of 25 listed


def test_the_auction_house_takes_ten_at_most_and_a_vendor_the_rest():
    who = crafting.Who(prices={10051: {"median_copper": 18700, "listed": 100}}, auction_faction="Alliance")
    assert crafting.ah_room(10051, who) == 10
    back = crafting.resale(10051, who, 14)
    assert (back["ah"], back["vendor"]) == (10, 4)
    v = crafting.vendor_sell(10051)
    assert back["copper"] == 10 * (18700 - 935 - crafting.deposit(10051)) + 4 * v
    assert crafting.resale(10051, who, 3, already=10)["copper"] == 3 * v
    # Unknown units listed: nothing goes to the auction house.
    assert crafting.ah_room(10051, crafting.Who(prices={10051: {"median_copper": 18700}})) == 0


def who(**kw) -> crafting.Who:
    base = {"ranks": {TAILORING: 226}, "caps": {TAILORING: 300}, "known": {TAILORING: {BELT, 18401}},
            "side": "Alliance", "held": {"bags": {}, "bank": {}}, "auction_faction": "Alliance",
            "prices": {14047: {"price_copper": 500, "median_copper": 500}}, "money": 10**6}
    return crafting.Who(**{**base, **kw})


def test_polestars_patterns_are_recipes_to_learn_with_their_price():
    w = who(listings={14504: {"price_copper": 11000, "seen_day": "2026-12-05"}})
    rt = crafting.route(TAILORING, 226, 300, w)
    got = {e["pattern_item_id"]: (e["copper"], e["kind"]) for e in rt["learn"] if e.get("pattern_item_id")}
    # Runecloth Gloves and Cuffs at Polestar's vendor prices, Runecloth Shoulders on the auction house.
    pv = crafting.reference()["pattern_vendor"]
    assert got == {14481: (pv["14481"]["copper"], "vendor"), 254124: (pv["254124"]["copper"], "vendor"),
                   14504: (11000, "ah")}
    shoulders = rt["steps"][-1]
    assert shoulders["name"] == "Runecloth Shoulders" and shoulders["crafts"] > shoulders["crafts_expected"]


def test_the_route_takes_a_recipe_that_pays_for_itself():
    """At 226 the belt (known, 3 bolts and a Rune Thread, sold to a vendor for 51s) against the Ghostweave
    Cord (its pattern 1g 13s on the auction house, orange to 230, sold on the auction house): the cord wins
    while the auction house takes it."""
    prices = {14047: {"price_copper": 500, "median_copper": 500}, 9210: {"price_copper": 6467},
              14227: {"price_copper": 9696}, 254073: {"price_copper": 49500, "median_copper": 49500, "listed": 40}}
    listings = {254074: {"price_copper": 11300, "seen_day": "2026-12-05"}}
    rt = crafting.cheapest_route(TAILORING, 226, 230, who(prices=prices, listings=listings))
    assert rt["chosen_by"] == "cost"
    assert [(s["name"], s["from"], s["to"]) for s in rt["steps"]] == [("Ghostweave Cord", 226, 230)]
    (learn,) = rt["learn"]
    assert (learn["pattern_item_id"], learn["copper"], learn["kind"]) == (254074, 11300, "ah")
    step = rt["steps"][0]
    assert step["sell_ah"] == 4 and step["resale_copper"] == 4 * (49500 - 2475 - crafting.deposit(254073))


def test_a_pattern_that_costs_more_than_it_saves_is_dropped():
    prices = {14047: {"price_copper": 500, "median_copper": 500}, 9210: {"price_copper": 6467},
              14227: {"price_copper": 9696}, 254073: {"price_copper": 49500, "median_copper": 49500, "listed": 40}}
    listings = {254074: {"price_copper": 50_000_00, "seen_day": "2026-12-05"}}
    rt = crafting.cheapest_route(TAILORING, 226, 230, who(prices=prices, listings=listings))
    assert [s["name"] for s in rt["steps"]] == ["Runecloth Belt"] and rt["learn"] == []


def test_without_prices_or_a_recipe_list_the_route_is_polestars():
    assert crafting.cheapest_route(TAILORING, 226, 240, who(prices=None))["chosen_by"] == "guide"
    assert crafting.cheapest_route(TAILORING, 226, 240, who(known={}))["chosen_by"] == "guide"


def test_a_profit_counts_in_full_up_to_five_crafts_a_point():
    """A craft that sells for more than it costs: at 10 crafts a point its profit counts for 5 of them and the
    other 5 weigh 5 copper each, so a near-grey profitable recipe doesn't win every point."""
    r = {"p": TAILORING, "y": 0, "g": 100, "r": [[14047, 1]], "i": 13856, "n": 1}
    cand = crafting._Cand(BELT, r, 0, 0, 100, {}, None, vendor=300)
    w = crafting.Who()
    cost, crafts = crafting._point_cost(cand, 90, w, 0)  # chance 10/100: 10 crafts
    assert crafts == pytest.approx(10)
    risk = 0.5 * (0.9 ** 0.5) / 0.1 * 100
    assert cost == pytest.approx(10 * (100 - 300) * 5 / 10 + 5 * 5 + risk)


def test_a_craft_costs_its_cast_time_at_the_players_gold_per_hour():
    """A craft's cast time (SpellMisc / SpellCastTimes, in the craft data) at the player's gold per hour; a
    transmute waits for its cooldown; without a measured rate, nothing."""
    cast = crafting.recipe(BELT)["c"] / 1000
    assert crafting.craft_s(BELT) == cast > 0
    assert crafting.time_copper(BELT, crafting.Who(gold_per_hour=3600)) == cast
    assert crafting.time_copper(BELT, crafting.Who()) == 0
    iron_to_gold = crafting.recipe(11479)
    assert crafting.craft_s(11479) == max(iron_to_gold["c"], iron_to_gold["cd"]) / 1000
    r = {"p": TAILORING, "y": 0, "g": 100, "r": [[14047, 1]], "i": 13856, "n": 1}
    cand = crafting._Cand(BELT, r, 0, 0, 100, {}, None, vendor=0, tc=60)
    cost, crafts = crafting._point_cost(cand, 90, crafting.Who(), 0)  # chance 1/10: 10 crafts
    assert cost == pytest.approx(10 * 100 + 10 * 60 + 0.5 * (0.9 ** 0.5) / 0.1 * (100 + 60))


def test_the_route_says_its_hours_and_the_cash_it_needs():
    rt = {"steps": [{"spell": BELT, "crafts": 4, "materials_copper": 1000, "resale_copper": 0, "to": 230,
                     "also": [{"spell": 18401, "count": 3}]},
                    {"spell": CORD, "crafts": 2, "materials_copper": 500, "resale_copper": 1200, "to": 240},
                    {"spell": BELT, "crafts": 1, "materials_copper": 2000, "resale_copper": 0, "to": 250}],
          "learn": [{"spell": CORD, "copper": 300}], "train": [{"from": 235, "copper": 50}]}
    bolt = crafting.craft_s(18401)
    belt = crafting.craft_s(BELT)
    assert crafting.route_seconds(rt) == 5 * belt + 3 * bolt + 2 * crafting.craft_s(CORD)
    # Before the first sale: 1000, then the cord's pattern, the rank due at 235 and its 500. Worst point: the
    # last step's 2000 on top of the 1850 out, less the 1200 the cords brought back.
    assert crafting.cash_needed(rt) == {"cash_before_first_sale_copper": 1850, "cash_peak_copper": 2650}
