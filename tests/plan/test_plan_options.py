"""plan_session as options to choose from, and the two wrong facts of the
analyst A/B (2026-11-29): an auction house offered in a town without one,
a grey vendor item on the sell list. Hand-written inputs, no build."""

from __future__ import annotations

from types import SimpleNamespace

from wow_forever_coach.plan import estimate as E
from wow_forever_coach.plan import facts, price, write


def seller(**f) -> dict:
    """A character behind on the mount whose loot sells: the one errand is the auction house."""
    return {"level": 42, "trainer": {}, "professions": [], "upgrades": [], "step_history": [],
            "loot_value": {"ah_per_hour": 9000, "ah_items": [{"name": "Silk Cloth"}]}, **f}


def block(i: int, ah: str | None = None, **f) -> dict:
    return {"id": f"b{i}", "level_to": 43, "town": True, "title": f"town {i}", "step_from": 50 + i, "ah": ah, **f}


def test_auction_houses_stand_in_the_capitals_and_the_three_neutral_towns():
    towns = E.ah_towns()
    assert {"Stormwind", "Orgrimmar", "Booty Bay", "Gadgetzan", "Everlook"} <= set(towns)
    assert "Powderfuse Port" not in towns


def test_the_auction_house_errand_needs_a_town_that_has_one():
    behind = {"behind": True}
    # A town step with no auction house: nothing to do there, no stop.
    assert E.town_stop(seller(), {}, [block(1)], behind) is None
    # The route passes one later: the stop goes there.
    blocks = [block(1), block(2, "Booty Bay")]
    ts = E.town_stop(seller(), {}, blocks, behind)
    assert ts["block"] == "b2" and [e["what"] for e in ts["errands"]] == ["auction house"]
    # Another errand keeps the stop where it was, without the auction house.
    ts = E.town_stop(seller(trainer={"last_level": 40}), {}, [block(1)], behind)
    assert ts["block"] == "b1" and [e["what"] for e in ts["errands"]] == ["class trainer"]


def test_the_sell_option_says_when_the_route_has_no_auction_house():
    behind = {"behind": True}
    where = E.gold_options(seller(), behind, [], [block(1)])[0]["where"]
    assert where.startswith("no auction house on this session's route") and "Booty Bay" in where
    assert "econ.ah.cut" in where
    assert "where" not in E.gold_options(seller(), behind, [], [block(1), block(2, "Stormwind")])[0]
    # A plan by level knows no route step: it can't say what the route passes.
    assert "where" not in E.gold_options(seller(), behind, [], [{"id": "b1", "level_to": 43}])[0]


def test_grey_loot_is_vendor_loot_whatever_its_scan_price():
    assert facts.on_ah({"q": 1}, 500) and facts.on_ah({}, 500)  # no card: as before, the scan decides
    assert not facts.on_ah({"q": 0}, 500)
    assert not facts.on_ah({"q": 2, "b": "Binds when picked up"}, 500) and not facts.on_ah({"q": 1}, None)
    cards = {1: {"q": 0, "sell": 800}, 2: {"q": 1, "sell": 150}}.get
    got = facts.run_loot({"loot_inside": [(1, 2), (2, 3)]}, cards, {1: {"copper": 5000}, 2: {"copper": 400}})
    assert got["vendor_copper"] == 2050 and got["ah_copper"] == 1200


def dungeon(name: str, time_s: int, pickup_s: int = 600, priority: str = "high") -> dict:
    return {"name": name, "fits_now": True, "priority": priority, "goals": [],
            "trip": {"time_s": time_s, "phases_s": {"pickup_s": pickup_s}}}


def test_runners_up_fit_first_then_the_pickup_legs():
    c = SimpleNamespace(stops=0.0, dl=lambda: [dungeon("Fits", 3000), dungeon("Long", 9000), dungeon("Also", 3500),
                                               dungeon("Low", 2000, priority="low"),
                                               dungeon("No pickup", 9000, pickup_s=0)])
    def names(n):
        return [(parts[0]["name"], parts[0].get("legs"), bool(more)) for parts, more in price.runners_up(c, 7200, n)]

    assert names(1) == [("Fits", None, False)]  # price_options' one runner-up, as before
    assert names(3) == [("Fits", None, False), ("Also", None, False), ("Long", ["pickup"], True)]
    assert names(0) == []
    none = SimpleNamespace(stops=0.0, dl=lambda: [dungeon("Low", 2000, priority="low")])
    assert price.runners_up(none, 7200, 3) == []


OPTIONS = [
    {"id": "o0", "label": "the route", "by": "server", "parts": [{"do": "route"}],
     "priced": [{"do": "route", "s": {"v": 7200, "t": "2h00", "b": "given"},
                 "xp": {"v": 41050, "t": "41,050", "b": "route.xp"}}],
     "total": {"xp": {"v": 41050, "t": "41,050", "b": "sum"}, "level_to": {"v": 43.06, "t": "43.1", "b": "sum"}}},
    {"id": "o1", "label": "Uldaman: pickups, then the route", "by": "server",
     "parts": [{"do": "dungeon", "name": "Uldaman", "legs": ["pickup"]}, {"do": "route"}],
     "priced": [{"do": "dungeon", "legs": {"pickup": {"s": {"v": 3795, "t": "1h03", "b": "legs.pace"}}},
                 "counts": {"pickup_stops": {"v": 8, "b": "trip.rules"}}, "xp": {"v": None, "b": "quest.xp"}}],
     "total": {"xp": {"v": 26149, "t": "26,149", "b": "sum"}},
     "vs_default": {"xp": {"v": -14901, "t": "-14,901", "b": "sum"}},
     "cant_price": [{"part": 0, "what": "inside XP", "why": "no run of yours there and no kill estimate"}]},
]


def test_a_write_up_may_quote_a_runner_up():
    t = price.texts(OPTIONS)
    assert t["o1.total.xp"] == "26,149" and t["o1.vs_default.xp"] == "-14,901" and t["o0.total.level_to"] == "43.1"
    assert t["o1.priced.0.legs.pickup.s"] == "1h03" and t["o1.priced.0.counts.pickup_stops"] == "8"
    assert "o1.priced.0.xp" not in t  # unknown: nothing to quote
    plan = {"end.xp": "41,050", "hours": "2h00"}
    text = "Uldaman's 8 pickups take 1h03 and leave 26,149 XP, 14,901 under the route's 41,050."
    assert write.check(text, {**t, **plan})["ok"]
    assert not write.check(text, plan)["ok"]  # the plan's facts alone don't hold them


def test_the_class_trainer_errand_needs_a_rank_to_train():
    """A priest last trained at 42 whose session reaches 43: priest ranks come
    at even levels, so nothing is new and no trainer stop is pencilled (seen
    in an answer review: "the trainer at 43"). At 44 the ranks due are named."""
    ranks = [{"level": 44, "status": "later", "spell": "Mind Blast", "rank": 8},
             {"level": 44, "status": "later", "spell": "Renew", "rank": 9},
             {"level": 40, "status": "missing", "spell": "Heal", "rank": 3}]  # skipped on purpose: not new
    priest = seller(loot_value={}, trainer={"last_level": 42, "ranks": ranks})
    assert E.town_stop(priest, {}, [block(1)], {}) is None
    ts = E.town_stop(priest, {}, [block(1, level_to=44)], {})
    assert ts["errands"][0]["why"].startswith("2 ranks to train at level 44 (Mind Blast 8, Renew 9)")
    # No rank list (the class unknown): the level alone, as before.
    assert E.town_stop(seller(loot_value={}, trainer={"last_level": 42}), {}, [block(1)], {})["errands"]
