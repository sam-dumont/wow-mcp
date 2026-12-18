"""The profession advice's method (wow_forever_coach.crafting, wow_forever_coach.ahsource):
the sale value of a made item, the auction deposit, the craft counts with
a margin for bad luck, the patterns Polestar's guide buys, and the route
picked by gold net of resale. Rules from Crafter's Journal (GPL-3.0, read,
not copied), Forever's AuctionHouse client table and CMaNGOS; small numbers
on the committed craft data (data/craft-reference.json)."""

import pytest

from wow_forever_coach import ahsource, craftdata, crafting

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
    assert v == craftdata.reference()["sell"]["10051"] > 0
    assert crafting.deposit(10051) == v * 12 * 5 // 100
    assert crafting.deposit(10051, 2, "neutral", 2) == v * 2 * 25 // 100
    who = craftdata.Who(prices={10051: {"median_copper": 18700, "listed": 25}}, auction_faction="Alliance")
    sale = crafting.sale_value(10051, who)
    assert (sale["proceeds_copper"], sale["ah_room"]) == (18700 - 935 - v * 12 * 5 // 100, 7)  # 30% of 25 listed


def test_the_auction_house_takes_ten_at_most_and_a_vendor_the_rest():
    who = craftdata.Who(prices={10051: {"median_copper": 18700, "listed": 100}}, auction_faction="Alliance")
    assert crafting.ah_room(10051, who) == 10
    back = crafting.resale(10051, who, 14)
    assert (back["ah"], back["vendor"]) == (10, 4)
    v = crafting.vendor_sell(10051)
    assert back["copper"] == 10 * (18700 - 935 - crafting.deposit(10051)) + 4 * v
    assert crafting.resale(10051, who, 3, already=10)["copper"] == 3 * v
    # Unknown units listed: nothing goes to the auction house.
    assert crafting.ah_room(10051, craftdata.Who(prices={10051: {"median_copper": 18700}})) == 0


def who(**kw) -> craftdata.Who:
    base = {"ranks": {TAILORING: 226}, "caps": {TAILORING: 300}, "known": {TAILORING: {BELT, 18401}},
            "side": "Alliance", "held": {"bags": {}, "bank": {}}, "auction_faction": "Alliance",
            "prices": {14047: {"price_copper": 500, "median_copper": 500}}, "money": 10**6}
    return craftdata.Who(**{**base, **kw})


def test_polestars_patterns_are_recipes_to_learn_with_their_price():
    w = who(listings={14504: {"price_copper": 11000, "seen_day": "2026-12-05"}})
    rt = crafting.route(TAILORING, 226, 300, w)
    got = {e["pattern_item_id"]: (e["copper"], e["kind"]) for e in rt["learn"] if e.get("pattern_item_id")}
    # Runecloth Gloves and Cuffs at Polestar's vendor prices, Runecloth Shoulders on the auction house.
    pv = craftdata.reference()["pattern_vendor"]
    assert got == {14481: (pv["14481"]["copper"], "vendor"), 254124: (pv["254124"]["copper"], "vendor"),
                   14504: (11000, "ah")}
    shoulders = rt["steps"][-1]
    assert shoulders["name"] == "Runecloth Shoulders" and shoulders["crafts"] > shoulders["crafts_expected"]


def test_the_route_counts_no_auction_sale():
    """At 226 the belt (known) against the Ghostweave Cord (its pattern 1g 13s on the auction house, sold
    there for 4g 95s): the route credits only a vendor's price, so the cord's sale doesn't buy it the points;
    what the auction house could pay is said next to a step, not counted."""
    prices = {14047: {"price_copper": 500, "median_copper": 500}, 9210: {"price_copper": 6467},
              14227: {"price_copper": 9696}, 254073: {"price_copper": 49500, "median_copper": 49500, "listed": 40},
              13856: {"price_copper": 30000, "median_copper": 30000, "listed": 40}}
    listings = {254074: {"price_copper": 11300, "seen_day": "2026-12-05"}}
    rt = crafting.cheapest_route(TAILORING, 226, 230, who(prices=prices, listings=listings))
    assert rt["chosen_by"] == "cost"
    assert [s["name"] for s in rt["steps"]] == ["Runecloth Belt"] and rt["learn"] == []
    (step,) = rt["steps"]
    made = step["crafts"]
    assert step["vendor_copper"] == made * crafting.vendor_sell(13856) == rt["vendor_copper"]
    take = min(made, crafting.ah_room(13856, craftdata.Who(prices=prices)))
    proceeds = crafting.sale_value(13856, who(prices=prices))["proceeds_copper"]
    assert step["ah_could_take"] == take
    assert step["ah_could_copper"] == take * proceeds + (made - take) * crafting.vendor_sell(13856)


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
    w = craftdata.Who()
    cost, crafts = crafting._point_cost(cand, 90, w, 0)  # chance 10/100: 10 crafts
    assert crafts == pytest.approx(10)
    risk = 0.5 * (0.9 ** 0.5) / 0.1 * 100
    assert cost == pytest.approx(10 * (100 - 300) * 5 / 10 + 5 * 5 + risk)


def test_a_craft_costs_its_cast_time_at_the_players_gold_per_hour():
    """A craft's cast time (SpellMisc / SpellCastTimes, in the craft data) at the player's gold per hour; a
    transmute waits for its cooldown; without a measured rate, nothing."""
    cast = craftdata.recipe(BELT)["c"] / 1000
    assert crafting.craft_s(BELT) == cast > 0
    assert crafting.time_copper(BELT, craftdata.Who(gold_per_hour=3600)) == cast
    assert crafting.time_copper(BELT, craftdata.Who()) == 0
    iron_to_gold = craftdata.recipe(11479)
    assert crafting.craft_s(11479) == max(iron_to_gold["c"], iron_to_gold["cd"]) / 1000
    r = {"p": TAILORING, "y": 0, "g": 100, "r": [[14047, 1]], "i": 13856, "n": 1}
    cand = crafting._Cand(BELT, r, 0, 0, 100, {}, None, vendor=0, tc=60)
    cost, crafts = crafting._point_cost(cand, 90, craftdata.Who(), 0)  # chance 1/10: 10 crafts
    assert cost == pytest.approx(10 * 100 + 10 * 60 + 0.5 * (0.9 ** 0.5) / 0.1 * (100 + 60))


def test_the_route_says_its_hours_and_the_cash_it_needs():
    rt = {"steps": [{"spell": BELT, "crafts": 4, "materials_copper": 1000, "vendor_copper": 0, "to": 230,
                     "also": [{"spell": 18401, "count": 3}]},
                    {"spell": CORD, "crafts": 2, "materials_copper": 500, "vendor_copper": 1200, "to": 240},
                    {"spell": BELT, "crafts": 1, "materials_copper": 2000, "vendor_copper": 0, "to": 250}],
          "learn": [{"spell": CORD, "copper": 300}], "train": [{"from": 235, "copper": 50}]}
    bolt = crafting.craft_s(18401)
    belt = crafting.craft_s(BELT)
    assert crafting.route_seconds(rt) == 5 * belt + 3 * bolt + 2 * crafting.craft_s(CORD)
    # The first step: 1000. Then the cord's pattern, the rank due at 235 and its 500 (1850 out); the worst
    # point is the last step's 2000 on top, less the 1200 a vendor paid for the cords.
    assert crafting.cash_needed(rt) == {"cash_first_step_copper": 1000, "cash_peak_copper": 2650}


def test_units_gone_a_day_are_the_median_drop_between_scans_a_day_apart():
    days = [("2026-12-01", 100, 30), ("2026-12-02", 100, 20), ("2026-12-03", 100, 26), ("2026-12-05", 100, 5),
            ("2026-12-06", 100, 1)]
    # Pairs a day apart: 30->20 (10 gone), 20->26 (a rise: none), 5->1 (4); 26->5 is two days apart.
    assert ahsource.gone_per_day(days) == {"gone_per_day": 4, "gone_pairs": 3, "gone_days": 5, "gone_any": 2}
    assert ahsource.gone_per_day(days[:1]) == {"gone_per_day": None, "gone_pairs": 0, "gone_days": 0,
                                               "gone_any": 0}


def test_a_route_that_needs_more_cash_than_the_purse_gives_way_to_one_that_fits():
    """Two recipes for the same four points: A nets less a point (a vendor pays back most of it) but needs more
    gold at once than B. A purse between their needs takes B and says A was skipped; a purse short of both
    keeps A and says how much is missing."""
    belt, bolt = craftdata.recipe(BELT), craftdata.recipe(18401)
    va, vb = crafting.vendor_sell(belt["i"]), crafting.vendor_sell(bolt["i"])
    assert va - vb > 150  # the data's vendor prices make A the bigger outlay
    a = crafting._Cand(BELT, {**belt, "y": 300, "g": 320}, 0, 0, va + 50, {}, None, vendor=va)
    b = crafting._Cand(18401, {**bolt, "y": 300, "g": 320, "n": 1}, 0, 0, vb + 200, {}, None, vendor=vb)
    base = {"steps": [], "train": [], "guide": None}
    w = who(money=4 * (vb + 200))
    assert crafting._greedy([a, b], 226, 230, w, set()) == [a] * 4
    assignment, said = crafting._fit_cash([a, b], [a] * 4, TAILORING, 226, 230, w, set(), base)
    assert assignment == [b] * 4 and said["dropped"][0]["spell"] == BELT
    assert said["cash_peak_copper"] == 4 * (vb + 200) <= w.money
    assert crafting._fit_cash([a, b], [a] * 4, TAILORING, 226, 230, who(money=0), set(), base) is None


def test_money_picks_sell_what_leaves_the_house_and_the_purse_can_buy():
    belt = craftdata.recipe(BELT)
    reagents = {i: {"price_copper": 100, "median_copper": 100} for i, _n in belt["r"]}
    priced = who(prices=reagents)
    cost = sum(craftdata.unit_price(i, priced)["copper"] * n for i, n in belt["r"])  # a vendor's when it sells one
    out = {"price_copper": 50_000, "median_copper": 50_000, "listed": 100}
    sale = lambda w: crafting.sale_value(belt["i"], w)["proceeds_copper"]  # noqa: E731

    def picks(gone, pairs, money):
        w = who(prices={**reagents, belt["i"]: {**out, "gone_per_day": gone, "gone_pairs": pairs,
                                                 "gone_days": pairs + 1}},
                known={TAILORING: {BELT}}, money=money)
        got = crafting.money_picks(TAILORING, 226, w)
        return got, next((p for p in got["picks"] if p["spell"] == BELT), None), w

    got, p, w = picks(4, 5, 10**7)
    assert p["profit_per_craft_copper"] == sale(w) - cost
    assert p["crafts_per_day"] == 4  # what leaves the house a day, under the cap of 10
    assert p["gold_per_day_copper"] == 4 * (sale(w) - cost)
    assert p["gold_per_craft_hour_copper"] == round((sale(w) - cost) * 3600 / crafting.craft_s(BELT))
    assert picks(40, 5, 10**7)[1]["crafts_per_day"] == crafting.MAX_BATCH  # the auction cap
    assert picks(4, 5, 2 * cost + 1)[1]["crafts_per_day"] == 2  # the purse buys two
    assert p["demand_from"] == "from 6 days of scans"
    assert picks(4, 1, 10**7)[1]["demand_from"] == "from 2 days of scans"  # one pair is enough, and said
    sparse, none, _w = picks(None, 0, 10**7)
    assert none is None and sparse["dropped_sparse"] >= 1


SHOULDERS, TURBAN, TURBAN_PATTERN = 18449, 18450, 14505  # same thresholds (275 yellow, 305 grey)


def turban_who(pattern_copper: int) -> craftdata.Who:
    """At 275 with Runecloth Shoulders known; Pattern: Wizardweave Turban only in a scan two days old (not on
    sale now, so not in `listings`), one listed. The turban's reagents cost less than the shoulders'."""
    prices = {14047: {"price_copper": 500}, 14227: {"price_copper": 9000}, 8170: {"price_copper": 1000},
              11176: {"price_copper": 2000}, 7910: {"price_copper": 5000},
              TURBAN_PATTERN: {"price_copper": pattern_copper, "seen_day": "2026-12-12", "days_ago": 2,
                               "listed": 1, "listed_day": "2026-12-12"}}
    return craftdata.Who(ranks={TAILORING: 275}, caps={TAILORING: 300}, known={TAILORING: {SHOULDERS, 18401}},
                         side="Alliance", held={"bags": {}, "bank": {}}, auction_faction="Alliance", prices=prices,
                         money=10**8)


def test_a_pattern_seen_in_an_older_scan_is_an_auction_house_source():
    """The pattern isn't on sale today (no listing), but the character's scans priced it: the recipe's source is
    the auction house with that price and day, not unknown."""
    rs = crafting.recipe_state(TAILORING, TURBAN, turban_who(540000), codex=False)
    ah = next(w for w in rs["where"] if w["kind"] == "ah")
    assert (ah["copper"], ah["seen_day"], ah["on_sale_now"], ah["listed"]) == (540000, "2026-12-12", False, 1)
    assert "thin market" in ah["thin_market"]
    assert rs["selected"]["kind"] == "ah"
    # Without any price it stays without a source.
    none = craftdata.Who(**{**turban_who(540000).__dict__, "prices": {}})
    assert not [w for w in crafting.recipe_state(TAILORING, TURBAN, none, codex=False)["where"] if w["kind"] == "ah"]


def test_the_route_buys_the_pattern_when_its_price_is_paid_back_in_its_window():
    rt = crafting.cheapest_route(TAILORING, 275, 300, turban_who(540000))
    assert [s["name"] for s in rt["steps"]] == ["Wizardweave Turban"]
    (e,) = rt["learn"]
    assert (e["kind"], e["copper"], e["seen_day"]) == ("ah", 540000, "2026-12-12")
    po = e["pays_off"]
    assert po["price_copper"] == 540000 and po["crafts"] == rt["steps"][0]["crafts"]
    assert po["saving_before_price_copper"] > 540000
    assert po["break_even_crafts"] == -(-540000 // po["saving_per_craft_copper"])
    assert "540000" in po["formula"]
    assert "runner_up" not in rt


def test_a_pattern_that_costs_more_than_it_saves_is_the_runner_up_with_its_payoff_price():
    cheap = crafting.cheapest_route(TAILORING, 275, 300, turban_who(540000))
    saving = cheap["learn"][0]["pays_off"]["saving_before_price_copper"]
    rt = crafting.cheapest_route(TAILORING, 275, 300, turban_who(saving + 10000))
    assert [s["name"] for s in rt["steps"]] == ["Runecloth Shoulders"] and rt["learn"] == []
    (ru,) = rt["runner_up"]
    assert (ru["spell"], ru["kind"], ru["price_copper"]) == (TURBAN, "ah", saving + 10000)
    assert ru["pays_off_below_copper"] == saving
    assert ru["pattern_item_id"] == TURBAN_PATTERN and ru["thin_market"]
