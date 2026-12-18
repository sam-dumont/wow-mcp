"""What the bags and bank are worth (wow_forever_coach.holdings): each stack at the
house's median after its cut, else what a vendor pays, grouped as sell,
material, upgrade or keep; the mount goal's 'sell what you hold', the
professions' held inputs and the inventory tool's values. Made-up stacks."""

import dataclasses
import json
from datetime import UTC, datetime

import pytest

from wow_forever_coach import craftdata, holdings
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.mcp import tools

CHAR = "Hunter-Fixture"
HEARTH, LINEN, SILK, ROBE, WAND, QUEST = 6948, 2589, 4306, 2585, 11287, 9999901
TAILORING = 197
CARDS = {LINEN: {"sell": 13, "q": 1}, SILK: {"sell": 37, "q": 1}, ROBE: {"sell": 638, "q": 2},
         WAND: {"sell": 110, "q": 2}, QUEST: {"b": "Quest Item", "q": 1}}


def _ev(t: str, **parts) -> dict:
    return {"_time": t, "feed": "wow-bags", "char": CHAR, "source_id": f"bags:{CHAR}:{t}",
            **{k: json.dumps(v) for k, v in parts.items()}}


HELD = gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=[LINEN, HEARTH, QUEST, ROBE, WAND],
                                   bags_n=[[LINEN, 40], [HEARTH, 1], [QUEST, 1], [ROBE, 1], [WAND, 1]],
                                   bank=[SILK], bank_n=[[SILK, 20]])])


def _who(ranks=None) -> craftdata.Who:
    return craftdata.Who(ranks=ranks or {}, auction_faction="Alliance", held_at=HELD["at"], bank_days=0,
                         prices={SILK: {"median_copper": 1000, "price_copper": 1000, "listed": 40}})


# 40 listed: the house's room is 10 (crafting.ah_room), so 10 silk at its 950 after the cut, 10 at a vendor's 37.
SILK_WORTH = 10 * 950 + 10 * 37


def test_each_stack_is_valued_at_the_house_or_a_vendor_and_grouped():
    v = holdings.held_value(HELD, _who(), CARDS.get)
    by = {x["item_id"]: x for x in v["lines"]}
    # Silk: the median less the faction house's 5% cut (no deposit: no vendor price in the craft data).
    assert by[SILK].items() >= {"count": 20, "in_bank": 20, "unit_copper": 950, "price_from": "ah+vendor",
                                "copper": SILK_WORTH,
                             "vendor_copper": 37, "group": "sell"}.items()
    assert by[LINEN]["price_from"] == "vendor" and by[LINEN]["copper"] == 40 * 13
    assert by[HEARTH]["group"] == by[QUEST]["group"] == "keep"
    assert v["copper"]["sell"] == SILK_WORTH + 520 + 638 + 110 and v["counts_known"]
    assert v["lines"][0]["item_id"] == SILK  # by value
    block = holdings.sell_block(v)
    assert block["sell_now_copper"] == v["copper"]["sell"] and block["top"][0]["item"] == "Silk Cloth"
    assert "note" not in block and block["unpriced"] is None
    opt = holdings.sell_option(v)
    assert opt["copper_now"] == v["copper"]["sell"] and "where known" in opt["from"]


def test_stock_past_the_houses_depth_is_valued_at_the_vendor_and_said_thin():
    """sam-dumont/wow-mcp#655, the demo's own numbers: 1,744 Silk Cloth against a scan of 2 listed at ~9s 50c. The house takes 30%
    of what it lists (none of 2), so every unit is at the vendor's 37c, not 157g of auction price; a stack
    within the room keeps the house's price."""
    held = gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=[SILK], bags_n=[[SILK, 1744]])])
    who = craftdata.Who(auction_faction="Alliance", prices={SILK: {"median_copper": 950, "listed": 2}})
    line = holdings.held_value(held, who, CARDS.get)["lines"][0]
    assert line["copper"] == 1744 * 37 and line["price_from"] == "vendor" and line["unit_copper"] == 37
    assert line["thin_market"]["listed"] == 2 and line["thin_market"]["ah_units"] == 0
    assert "the house listed 2" in holdings.sell_block(holdings.held_value(held, who, CARDS.get))["top"][0]["thin_market"]
    small = gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=[SILK], bags_n=[[SILK, 3]])])
    deep = craftdata.Who(auction_faction="Alliance", prices={SILK: {"median_copper": 1000, "listed": 40}})
    line = holdings.held_value(small, deep, CARDS.get)["lines"][0]
    assert line["price_from"] == "ah" and line["copper"] == 3 * 950 and "thin_market" not in line


def test_a_reagent_a_profession_still_levels_on_is_a_material():
    # Tailoring 100: Bolt of Silk Cloth (grey 120) still gives skill, so the silk is kept for it.
    who = _who({TAILORING: 100})
    v = holdings.held_value(HELD, who, CARDS.get)
    assert {x["item_id"]: x["group"] for x in v["lines"]}[SILK] == "material"
    assert v["copper"]["material"] == SILK_WORTH and holdings.sell_block(v)["materials_copper"] == SILK_WORTH
    got = holdings.held_inputs(TAILORING, v, who)
    assert got["materials"][0]["item"] == "Silk Cloth"
    assert got["materials"][0]["best_use"].items() >= {"recipe": "Bolt of Silk Cloth", "crafts": 5}.items()
    # Past the recipe's grey the silk is something to sell.
    assert {x["item_id"]: x["group"] for x in holdings.held_value(HELD, _who({TAILORING: 120}), CARDS.get)
            ["lines"]}[SILK] == "sell"


def test_held_greens_say_what_they_disenchant_into():
    # Armour gives mostly the band's dust, weapons mostly its essence (DE_BANDS).
    assert holdings.disenchant(ROBE).items() >= {"item_level": 21, "mostly": "Strange Dust",
                                                "sometimes": "Lesser Astral Essence"}.items()
    assert holdings.disenchant(WAND)["mostly"] == "Lesser Magic Essence"
    assert holdings.disenchant(LINEN) is None
    who = _who({holdings.ENCHANTING: 50})
    des = holdings.held_inputs(holdings.ENCHANTING, holdings.held_value(HELD, who, CARDS.get), who)["disenchant"]
    assert [d["item_id"] for d in des] == [ROBE, WAND]


def test_the_blocks_stay_small_with_a_full_bag():
    # 60 stacks, every one a Tailoring reagent or a green: each block shows TOP lines, totals cover all.
    ids = [ROBE, WAND, SILK, LINEN, *range(9_000_001, 9_000_057)]
    full = gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=ids, bags_n=[[i, 7] for i in ids])])
    cards = {i: {"sell": 100 + i % 50, "q": 1} for i in ids} | CARDS
    who = _who({TAILORING: 100, holdings.ENCHANTING: 50})
    v = holdings.held_value(full, who, cards.get)
    assert len(v["lines"]) == 60 and v["copper"]["sell"] > 0
    size = lambda x: len(json.dumps(x, ensure_ascii=False))  # noqa: E731 - as the analysis runner counts
    assert size(holdings.sell_block(v)) <= 2_500
    assert size(holdings.held_inputs(TAILORING, v, who)) <= 1_500
    assert size(holdings.held_inputs(holdings.ENCHANTING, v, who)) <= 1_500


def test_an_old_or_unseen_bank_is_said():
    v = holdings.held_value(HELD, craftdata.Who(bank_days=9, held_at=HELD["at"]), CARDS.get)
    assert "bank not opened since" in holdings.sell_block(v)["note"]
    bags_only = gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=[LINEN], bags_n=[[LINEN, 3]])])
    v = holdings.held_value(bags_only, craftdata.Who(), CARDS.get)
    assert "bank not seen" in holdings.sell_block(v)["note"]
    # IDs only (a shipper before counts): one each, said.
    ids_only = holdings.held_value(gearsheets.newest_bags([_ev("2026-11-20T20:00:00Z", bags=[LINEN])]), craftdata.Who(),
                                   CARDS.get)
    assert not ids_only["counts_known"] and ids_only["lines"][0]["count"] == 1
    # No price anywhere: listed as unpriced, never counted as worth nothing in silence.
    v = holdings.held_value(bags_only, craftdata.Who(), None)
    assert v["unpriced"] == ["Linen Cloth"] and holdings.sell_option(v) is None


def test_the_inventory_tool_carries_each_items_worth():
    v = holdings.held_value(HELD, _who(), CARDS.get)
    out = tools.inventory_answer(HELD, "silk", now=datetime(2026, 11, 21, tzinfo=UTC), valued=v)
    assert out["items"][0].items() >= {"group": "sell", "price_from": "ah+vendor",
                                         "value_copper": SILK_WORTH}.items()
    assert out["value"]["copper"]["sell"] == v["copper"]["sell"]  # every line, not this page's
    assert "value" not in tools.inventory_answer(HELD, now=datetime(2026, 11, 21, tzinfo=UTC))


def test_the_inventory_tool_lists_what_to_sell_worthiest_first():
    """sam-dumont/wow-mcp#710: "what should I sell" was paging by name and sorting by hand."""
    v = holdings.held_value(HELD, _who(), CARDS.get)
    out = tools.inventory_answer(HELD, now=datetime(2026, 11, 21, tzinfo=UTC), valued=v, group="sell", sort="value")
    worth = [r["value_copper"] for r in out["items"]]
    assert out["items"] and {r["group"] for r in out["items"]} == {"sell"} and worth == sorted(worth, reverse=True)
    assert out["selection_value"]["copper"] == v["copper"]["sell"] == sum(worth)
    with pytest.raises(tools.ToolError):
        tools.inventory_answer(HELD, valued=v, sort="price")


def test_writs_tools_and_cooldown_inputs_are_never_sold():
    """The eval of 9 Dec: held Craftsman's Writs and the Runed Truesilver Rod Enchanting's crafts need were in
    `sell`, and 11 Felcloth were worth their 6g 90s house price, though 2 make one ~57g Mooncloth (Tailoring's
    cooldown). Writs and tools are kept with a reason; Felcloth is valued as the Mooncloth it makes."""
    writ, rod, felcloth, mooncloth = 264011, 11145, 14256, 14342
    held = gearsheets.newest_bags([_ev("2026-12-09T05:00:00Z", bags=[writ, rod, felcloth],
                                       bags_n=[[writ, 1], [rod, 1], [felcloth, 11]])])
    who = craftdata.Who(ranks={TAILORING: 285, holdings.ENCHANTING: 225}, auction_faction="Alliance",
                        prices={writ: {"median_copper": 7500, "listed": 10},
                                rod: {"median_copper": 30000, "listed": 10},
                                felcloth: {"median_copper": 6300, "listed": 30},
                                mooncloth: {"median_copper": 600000, "listed": 30}})
    v = holdings.held_value(held, who, {writ: {"sell": 1, "q": 1}, rod: {"sell": 1000, "q": 2},
                                        felcloth: {"sell": 400, "q": 1}}.get)
    by = {x["item_id"]: x for x in v["lines"]}
    assert by[writ]["group"] == by[rod]["group"] == "keep"
    assert "Writ" in by[writ]["why"] and "Enchanting" in by[rod]["why"]
    fel = by[felcloth]
    assert fel["group"] == "material" and fel["cooldown"]["crafts"] == 5
    # 10 as five Mooncloth at its 567,600 after the cut and deposit (283,800 a Felcloth), the eleventh at the
    # house's 5,985.
    assert fel["copper"] == 10 * 283800 + 5985 and "Mooncloth" in fel["cooldown"]["say"]
    assert holdings.sell_option(v) is None and v["copper"]["sell"] == 0
    # The real character makes Mooncloth at Tailoring 236 (its cooldown read from Altoholic), under the
    # reference's 270: a recipe read as known counts at any rank; not known at that rank, it doesn't.
    low = dataclasses.replace(who, ranks={TAILORING: 236, holdings.ENCHANTING: 225}, known={TAILORING: {18560}})
    assert holdings._cooldown_inputs(low)[felcloth]["craft"] == "Mooncloth"
    assert felcloth not in holdings._cooldown_inputs(dataclasses.replace(low, known={TAILORING: {1}}))
    assert felcloth not in holdings._cooldown_inputs(dataclasses.replace(low, known={}))
    # The inventory reads the prices of the held items and of what their cooldown crafts make.
    assert holdings.cooldown_outputs([writ, felcloth]) == {mooncloth}


def test_an_unlearned_recipe_of_a_profession_held_is_kept_to_learn():
    """The eval of 2026-12-09: Pattern: Runecloth Shoulders (Tailoring 260) held at Tailoring 236 was in `sell`
    ("used by no profession of yours"). A recipe item of the character's profession it doesn't know, while the
    recipe still gives skill, is kept with the rank to learn it at; known or another profession's: sold."""
    pattern, spell = 14504, 18449
    held = gearsheets.newest_bags([_ev("2026-12-09T05:00:00Z", bags=[pattern], bags_n=[[pattern, 1]])])
    cards = {pattern: {"sell": 1500, "q": 2}}.get
    prices = {pattern: {"median_copper": 40000, "listed": 3}}

    def line(**kw):
        who = craftdata.Who(auction_faction="Alliance", prices=prices, **kw)
        return holdings.held_value(held, who, cards)["lines"][0]

    kept = line(ranks={TAILORING: 236}, known={TAILORING: set()})
    assert kept["group"] == "keep" and kept["why"].endswith("learn it at Tailoring 260 (you are 236)")
    assert line(ranks={TAILORING: 265})["why"].endswith("learn it now")
    v = holdings.held_value(held, craftdata.Who(auction_faction="Alliance", prices=prices, ranks={TAILORING: 236}), cards)
    assert "learn it at Tailoring 260" in tools.inventory_answer(held, valued=v)["items"][0]["why"]
    for kw in ({"ranks": {TAILORING: 270}, "known": {TAILORING: {spell}}}, {"ranks": {holdings.ENCHANTING: 225}}):
        assert line(**kw)["group"] == "sell", kw


def test_each_item_shows_the_house_and_a_vendor_price_side_by_side():
    """The eval of 2026-12-09: "sell at the AH or to a vendor?" got one price per item. Both per unit where both
    exist, whichever the line is valued at."""
    v = holdings.held_value(HELD, _who(), CARDS.get)
    by = {x["item_id"]: x for x in v["lines"]}
    assert (by[SILK]["ah_unit_copper"], by[SILK]["vendor_unit_copper"]) == (950, 37)
    assert "ah_unit_copper" not in by[LINEN]  # no house price: the vendor's alone
    out = tools.inventory_answer(HELD, "silk", now=datetime(2026, 11, 21, tzinfo=UTC), valued=v)
    assert out["items"][0]["unit_prices"] == {"ah": "9s 50c", "vendor": "0s 37c", "better": "ah"}
