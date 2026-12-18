"""The auction house as an upgrade source (wow_forever_coach.ahsource): only what the
player's own newest Auctionator scan saw listed, today or yesterday, with
its price against his gold. Synthetic scans: no real prices here."""

import time
from datetime import UTC, datetime, timedelta

import pytest

from tests.mcp import fakes
from wow_forever_coach import ahsource
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.mcp import tools
from wow_forever_coach.mcp.store import Store
from wow_forever_coach.money import price_text

NOW = time.time()
SPELLBINDER_VEST = 2969  # chest, req 12: no source in Polestar's data (a world-drop green)
ROBE_OF_EVOCATION = 14150  # chest, Ragefire Chasm, Jergosh 36.7%
CRYSTALLINE_CUFFS = 14148  # wrist, Ragefire Chasm
ADEPTS_GLOVES = 4768  # in the fixture's bags (fakes.BAGS)


def midnight(days_ago: int) -> str:
    """A scan day's _time as the shipper writes it: local midnight."""
    d = datetime.fromtimestamp(NOW).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return d.astimezone(UTC).isoformat().replace("+00:00", "Z")


def day(days_ago: int) -> str:
    return (datetime.fromtimestamp(NOW) - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def scans(*days: tuple[int, int], ruleset="Fixture", faction=None) -> list[dict]:
    """Filler price_rows rows (wow_forever_coach.views): (days ago, items priced that day), keys 900000+."""
    return [price(900000 + i, a, 100, ruleset=ruleset, faction=faction) for a, n in days for i in range(n)]


def price(item, days_ago, copper, ruleset="Fixture", faction=None, listed=3) -> dict:
    """A price_rows row (wow_forever_coach.views)."""
    return {"ruleset": ruleset, "faction": faction, "item_key": str(item), "scan_day": day(days_ago),
            "lo": str(copper), "av": str(listed), "t": midnight(days_ago)}


def as_stored(r: dict) -> dict:
    """A price row as one person's own store answers it: `realm`, the addon's name for the ruleset."""
    return {**{k: v for k, v in r.items() if k != "ruleset"}, "realm": r["ruleset"]}


def test_on_sale_is_the_newest_full_scan_today_or_yesterday():
    items = [*scans((0, 300), (1, 400)),
             price(1, 0, 500), price(2, 1, 700),  # 2: yesterday, not in today's full scan
             price(3, 0, 900), price(3, 1, 100),  # 3: today's price, not the older lower one
             {**price(4, 0, 50), "item_key": "gr:4:of the Owl"}]  # one suffix: not the item
    got = ahsource.on_sale(items, "Alliance", NOW)
    assert got["scan"]["day"] == day(0) and got["scan"]["full_day"] == day(0)
    assert set(got["items"]) - set(range(900000, 901000)) == {1, 3}
    assert {k: v for k, v in got["items"][3].items() if k != "seen_t"} == {"price_copper": 900, "seen_day": day(0),
                                                                           "seen_days_ago": 0, "listed": 3}
    assert got["items"][3]["seen_t"]  # the scan's time: "days ago" moves on from it (prebuilt.on_top)


def test_a_search_after_the_full_scan_also_says_listed():
    """Yesterday's full scan, today's search: both saw what they priced."""
    items = [*scans((1, 300)), price(1, 1, 500), price(2, 0, 300), price(3, 3, 10)]
    got = ahsource.on_sale(items, None, NOW)
    assert got["scan"]["full_day"] == day(1) and got["scan"]["day"] == day(0)
    assert set(got["items"]) - set(range(900000, 901000)) == {1, 2}
    assert got["items"][1]["seen_days_ago"] == 1


def test_stale_prices_are_never_shown():
    """Auctions last 24 hours at most: a scan two days old says nothing about now."""
    got = ahsource.on_sale([*scans((2, 300)), price(1, 2, 500)], None, NOW)
    assert got["items"] == {}
    s = ahsource.summary({**got, "money_copper": 10000}, [])
    assert "last scan for this house is 2 days old" in s["notice"]


def test_no_scan_at_all_is_one_line_to_scan():
    got = ahsource.on_sale([], "Horde", NOW)
    assert got == {"scan": None, "items": {}}
    assert ahsource.summary(got, [])["notice"] == ahsource.notice_none()


def test_the_other_factions_house_is_not_his():
    items = [price(1, 0, 100, faction="Horde"), price(2, 1, 200, faction="Alliance")]
    assert set(ahsource.on_sale(items, "Alliance", NOW)["items"]) == {2}


def test_a_newer_blackwater_scan_never_replaces_the_factions_own_house():
    """The player trades at the faction's house; ForeverDB scans the neutral one (Blackwater) apart.
    Today's Blackwater scan is newer than yesterday's Alliance one: the advice still prices at Alliance."""
    items = [*scans((1, 300), faction="Alliance"), price(1, 1, 500, faction="Alliance"),
             *scans((0, 300), faction="Neutral"), price(1, 0, 300, faction="Neutral")]
    got = ahsource.on_sale(items, "Alliance", NOW)
    assert got["scan"]["faction"] == "Alliance" and got["items"][1]["price_copper"] == 500
    assert ahsource.latest(items, "Alliance", NOW)[1]["price_copper"] == 500
    # With no scan of its own house, the neutral one still serves.
    neutral = [r for r in items if r["faction"] == "Neutral"]
    assert ahsource.on_sale(neutral, "Alliance", NOW)["items"][1]["price_copper"] == 300


def test_gold_per_level_and_the_mount():
    snaps = [{"_time": midnight(3), "level": 30, "money_copper": 22597},
             {"_time": midnight(1), "level": 32, "money_copper": 34042}]
    assert ahsource.gold_per_level(snaps, NOW) == 5722
    # A loss, or no level gained: nothing is called cheap.
    assert ahsource.gold_per_level([{**snaps[0], "level": 32}, snaps[1]], NOW) is None
    m = ahsource.mount_left(34042, [])
    assert m["name"] == "riding.apprentice" and m["left_copper"] == m["need_copper"] - 34042
    assert ahsource.mount_left(0, [{"skill_id": "762", "rank": "75"}])["name"] == "riding.journeyman"


def test_price_text():
    assert price_text(124037) == "12g 40s"
    assert price_text(31000) == "3g 10s"
    assert price_text(4521) == "45s 21c"
    assert price_text(7) == "7c"


def test_every_money_style_comes_from_one_formatter():
    """The wordings the pages and answers showed before wow_forever_coach.money held them all."""
    c = 1234567  # 123g 45s 67c
    assert [price_text(c, s) for s in ("tag", "round", "exact", "ledger", "words")] == [
        "123g 45s", "123g", "123g 45s 67c", "123g 45s 67c", "123 gold 45 silver 67 copper"]
    assert [price_text(10500, s) for s in ("tag", "round", "exact", "ledger")] == [
        "1g 5s", "1g 05s", "1g 5s 0c", "1g 05s 00c"]
    assert price_text(-4521) == "-45s 21c" and price_text(-31000, "round") == "-3g 10s"
    assert price_text(None) is None and price_text(None, "round") == "n/a" and price_text("NaN") is None
    assert price_text(0) == "0c" and price_text(0, "words") == "0 copper"


# --- in the gear advice -------------------------------------------------------


def sheet() -> dict:
    return {"items": [{"slot": 5, "item_id": 6098, "name": "Neophyte's Robe"},
                      {"slot": 16, "item_id": 36, "name": "Worn Mace"}],
            "class": "PRIEST", "race": "Troll", "faction": "Horde", "spec": "Shadow"}


def market(items: dict, money=123456, per_level=5000) -> dict:
    return {"scan": {"day": day(0), "days_ago": 0}, "items": items, "money_copper": money,
            "gold_per_level_copper": per_level, "mount": {"left_copper": 1000000 - money}}


def sale(copper, days_ago=0):
    return {"price_copper": copper, "seen_day": day(days_ago), "seen_days_ago": days_ago, "listed": 2}


def ah_of(u):
    return next((s for s in u["sources"] if s["kind"] == "ah"), None)


@pytest.fixture(scope="module")
def ref():
    r = gearrefdata.reference()
    assert r.available, r.why
    return r


def test_a_cheap_boe_upgrade_is_on_the_list(ref):
    a = gearadvice.advise(ref, sheet(), level=14, market=market({SPELLBINDER_VEST: sale(3100)}), every=True)
    u = next(u for u in a["upgrades_all"] if u["item_id"] == SPELLBINDER_VEST)
    s = ah_of(u)
    # Buying it first: the auction house makes it easy (ForeverDB's two
    # world-drop sightings, no rate, come after).
    assert [x["kind"] for x in u["sources"]] == ["ah", "drop", "drop"] and u["gates"] == []
    assert u["effort"] == "easy"
    assert s["price_copper"] == 3100 and s["seen_days_ago"] == 0 and s["listed"] == 2
    assert s["gain_per_gold"] == pytest.approx(u["gain"] / 0.31, abs=0.01)
    assert s["gold_share_pct"] == pytest.approx(2.5) and s["affordable"] and s["cheap"]
    assert a["ah"]["upgrades_on_sale"] >= 1 and "notice" not in a["ah"]


def test_cheap_is_at_most_a_level_of_gold(ref):
    a = gearadvice.advise(ref, sheet(), level=14, market=market({SPELLBINDER_VEST: sale(5001)}), every=True)
    s = ah_of(next(u for u in a["upgrades_all"] if u["item_id"] == SPELLBINDER_VEST))
    assert not s["cheap"] and s["affordable"]
    a = gearadvice.advise(ref, sheet(), level=14, market=market({SPELLBINDER_VEST: sale(3100)}, per_level=None),
                          every=True)
    assert not ah_of(next(u for u in a["upgrades_all"] if u["item_id"] == SPELLBINDER_VEST))["cheap"]


def test_a_drop_on_sale_keeps_its_drop_and_gets_the_price(ref):
    a = gearadvice.advise(ref, sheet(), level=14, market=market({ROBE_OF_EVOCATION: sale(9000)}), every=True)
    u = next(u for u in a["upgrades_all"] if u["item_id"] == ROBE_OF_EVOCATION)
    assert [x["kind"] for x in u["sources"]] == ["drop", "ah"]


def test_what_no_scan_lists_is_never_an_ah_source(ref):
    """A soulbound item can't be listed, so it is never in a scan: its
    sources stay its own. An item held (bags or bank) stays an equip away,
    and a random-suffix base is never priced by its ID."""
    a = gearadvice.advise(ref, sheet(), level=14, held={"bags": [ADEPTS_GLOVES], "bank": []},
                          market=market({ADEPTS_GLOVES: sale(100)}), every=True)
    assert not any(ah_of(u) for u in a["upgrades_all"])
    u = next(u for u in a["upgrades_all"] if u["item_id"] == ADEPTS_GLOVES)
    assert [x["kind"] for x in u["sources"]] == ["bags"]
    assert all(x["kind"] == "drop" for u in a["upgrades_all"] if u["item_id"] == CRYSTALLINE_CUFFS
               for x in u["sources"])
    assert not gearsources.buyable({"quality": 2, "req": 10, "stats": {"armor": 20}}, 14)
    assert gearsources.buyable({"quality": 2, "req": 10, "stats": {"armor": 20, "int": 3}}, 14)
    assert gearsources.buyable({"quality": 1, "req": 10, "stats": {"armor": 20}}, 14)
    # No required level known: only up to his own level.
    assert gearsources.buyable({"quality": 2, "req": 0, "ilvl": 14, "stats": {"int": 3}}, 14)
    assert not gearsources.buyable({"quality": 4, "req": 0, "ilvl": 60, "stats": {"int": 3}}, 14)


def test_without_a_market_the_answer_is_as_before(ref):
    a = gearadvice.advise(ref, sheet(), level=14)
    assert "ah" not in a and not any(ah_of(u) for u in a["upgrades"])


# --- the MCP ------------------------------------------------------------------


def test_mcp_gear_carries_the_auction_house():
    # The store answers with the addon's field name (realm); the read calls it the ruleset.
    logs = [("stats by (item_key, scan_day, realm, faction, house_from, scan_at) min(price_copper) as lo",
             [as_stored(r) for r in (*scans((0, 60)), price(SPELLBINDER_VEST, 0, 3100),
                                     price(CRYSTALLINE_CUFFS, 3, 50))]),
            *fakes.LOGS]
    fake = fakes.FakeStores(logs=logs)
    try:
        out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR, "limit": 40})
    finally:
        fake.close()
    vest = next(u for u in out["buy_now"] if u["item_id"] == SPELLBINDER_VEST)
    ah = vest["auction_house"]
    assert ah["price"] == "31s" and ah["price_copper"] == 3100 and ah["on_sale"] == "seen today"
    assert ah["share_of_your_gold_pct"] == pytest.approx(2.5) and ah["affordable"] is True
    assert ah["gain_per_gold"] == pytest.approx(vest["gain_points"] / 0.31, abs=0.01)
    assert {"cheap", "listed", "seen_day", "share_of_next_riding_left_pct"} <= set(ah)
    # listed whole in next_upgrades too: there with its ways, here its line and price (detail_in)
    whole = next(u for u in out["next_upgrades"] if u["item_id"] == SPELLBINDER_VEST) \
        if vest.get("detail_in") == "next_upgrades" else vest
    assert any(w.startswith("auction house: 31s") for w in whole["where"])
    assert out["auction_house"]["upgrades_on_sale"] >= 1 and "to_do" not in out["auction_house"]
    # The stale price (3 days) is nowhere.
    assert not any(u["item_id"] == CRYSTALLINE_CUFFS and "auction_house" in u for u in out["next_upgrades"])


def test_mcp_gear_without_scans_says_to_scan():
    logs = [r for r in fakes.LOGS if r[1] not in (fakes.PRICES, fakes.PRICE_DAYS, fakes.PRICE_KEYS)]
    fake = fakes.FakeStores(logs=logs)
    try:
        out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR})
    finally:
        fake.close()
    assert out["auction_house"]["to_do"] == ahsource.notice_none()
    assert not any("auction_house" in u for u in out["next_upgrades"])


def test_price_list_one_point_a_day_across_faction_houses():
    """The shared price read (views.price_rows) groups by faction too, for
    the Auction House source; the price list still shows one point a day
    per ruleset, the lowest of its houses."""
    from wow_forever_coach.views import build_prices

    rows = [{"item_key": "2592", "scan_day": "2026-11-17", "ruleset": "R", "faction": "Alliance", "lo": "50", "hi": "80",
             "av": "3", "name": "Wool Cloth", "item_id": "2592"},
            {"item_key": "2592", "scan_day": "2026-11-17", "ruleset": "R", "faction": "Horde", "lo": "40", "hi": "60",
             "av": "9", "name": "Wool Cloth", "item_id": "2592"}]
    it = build_prices(rows)["items"][0]
    assert it["series"] == [{"day": "2026-11-17", "lo": 40.0, "hi": 80.0, "available": 9.0}]
    assert it["price"] == 40 and it["scans"] == 1


def test_the_client_realm_name_and_auctionators_ruleset_are_one_house():
    """Forever's client calls the realm "<cluster> Realm <n> <ruleset>"; Auctionator keys the
    scans by the ruleset alone. A character's records carry the first, its scans the second:
    the house is the same (2026-11-25: every scan was dropped, the gear said to scan the AH)."""
    assert ahsource.ruleset_key("CAMWOW EU5 Realm 3 PvE") == "PvE"
    assert ahsource.ruleset_key("PvE") == "PvE"
    assert ahsource.same_ruleset("CAMWOW EU5 Realm 3 PvE", "PvE")
    assert not ahsource.same_ruleset("CAMWOW EU5 Realm 3 PvE", "PvP")
    items = [*scans((0, 300), ruleset="PvE", faction="Alliance"), price(1, 0, 500, ruleset="PvE", faction="Alliance")]
    got = ahsource.on_sale(items, "Alliance", NOW, ruleset="CAMWOW EU5 Realm 3 PvE")
    assert got["scan"]["ruleset"] == "PvE" and 1 in got["items"]
    assert ahsource.on_sale(items, "Alliance", NOW, ruleset="CAMWOW EU5 Realm 3 PvP")["scan"] is None


@pytest.mark.parametrize("later_days", [0.5, 1, 2, 3])
def test_the_gear_answer_s_scan_line_moved_on_equals_the_one_worked_out_then(later_days):
    """The `ah` summary kept in the page's set and moved on by the clock
    (summary_now) is the one worked out at that time: its age, its line to
    scan again, and no scan once it is past the market's window."""
    items = [*scans((0, 300))]
    res = {"items": items, "money": [], "skills": []}
    kept = ahsource.summary(ahsource.market(res, faction=None, money=None, now=NOW), [])
    later = NOW + later_days * 86400
    fresh = ahsource.summary(ahsource.market(res, faction=None, money=None, now=later), [])
    got = ahsource.summary_now(kept, later)
    if later_days >= ahsource.FRESH_DAYS + 1:
        # The listings left the sale: the advice itself changes (its sources,
        # its order), so the page's set is built again then (window_edge);
        # the count goes with it.
        assert got.pop("on_sale") == 300 and fresh.pop("on_sale") == 0
    assert got == fresh
