"""Net, spent, income and what no record explains (the owner, 2026-11-30:
"Raw B - A (net gold) / B - A + spent (income) / Spent").

Hand-written play of a level 40 priest, in seconds from T0. Four purse
readings: 10g at 10, 9g at 1,000, 8g 4s at 1,200, 15g at 3,000. Between the
first two the Recorder saw Prayer of Healing learned (1g 80s in the class
trainer's table, which is Classic's), a talent (free), a recipe the guides
price (Minor Mana Potion, 1s, Forever's price), one no table prices,
Cooking's cap go from 75 to 150 (5s in Classic's table), a flight (no fare
in the data) and a hand-in that paid 20s. Between the second and the third,
Smite alone (1g 60s in the table): the purse fell 96s, so the trainer asked
0.6 of the table. Nothing between the last two.
"""

from __future__ import annotations

import pytest

from tests.analysis.test_semantic_stage2 import CHAR, Asked, iso, rec
from wowstats import spending
from wowstats.mcp import playstyle
from wowstats.mcp import tools as T

SPELL, TALENT, RECIPE, NO_PRICE, ALONE = 996, 15326, 2331, 818, 6060
PAID = 9600  # Smite alone between two readings: measured
FIRST = 10800 + 100  # Prayer of Healing at 0.6 of its table price (estimated), the recipe at Forever's price
SPENT = FIRST + PAID


def sheet(s: float, money: int) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-character", "source_id": f"character:{CHAR}:{s}",
            "level": 40, "xp": 100, "xp_max": 50000, "money_copper": money, "zone": "Mistvale", "class": "PRIEST",
            "race": "Human", "faction": "Alliance"}


def play() -> list[dict]:
    return [rec(0, "session", level=40, **{"class": "PRIEST"}), sheet(10, 100000),
            rec(100, "skill", skill_id=185, rank=70, max_rank=75), rec(500, "learn", spell_id=SPELL),
            rec(510, "learn", spell_id=TALENT), rec(520, "learn", spell_id=RECIPE),
            rec(530, "learn", spell_id=NO_PRICE), rec(600, "turnin", quest_id=7, money_copper=2000),
            rec(700, "taxi", from_node=1, to_node=2), rec(800, "skill", skill_id=185, rank=75, max_rank=150),
            sheet(1000, 90000), rec(1100, "learn", spell_id=ALONE), sheet(1200, 90000 - PAID),
            rec(1210, "zone", zone="Mistvale"), sheet(3000, 150000)]


@pytest.fixture(scope="module")
def a() -> Asked:
    return Asked(play())


def test_a_classic_table_price_is_never_the_amount_spent(a):
    """The chain: the purse's own fall around a trainer visit alone, then
    Forever's price, then the Classic table scaled by the measured visits;
    a Classic price with nothing to scale it is an upper bound, not spent."""
    rows = a.sql("SELECT kind, name, copper, table_copper, basis_kind FROM gold_spend ORDER BY t")
    assert rows == [("class training", "Prayer of Healing", 10800, 18000, "estimated"),
                    ("recipe", "Minor Mana Potion", 100, 100, "forever price"),
                    ("recipe", "Basic Campfire", None, None, "none"), ("flight", None, None, None, "none"),
                    ("profession rank", "Cooking to 150", None, 500, "classic table (upper bound)"),
                    ("class training", "Smite", PAID, 16000, "measured")]
    assert "fell 9600 copper" in a.sql("SELECT basis FROM gold_spend WHERE name = 'Smite'")[0][0]
    by = {r["spend_kind"]: r for r in a("spend_copper", "spend_records", "spend_unpriced", by=["spend_kind"])}
    assert by["recipe"] == {"spend_kind": "recipe", "spend_copper": 100, "spend_records": 2, "spend_unpriced": 1}
    assert by["flight"]["spend_copper"] is None  # unknown, not 0
    assert spending.paid_share(lambda **q: a(*q["metrics"], by=q["group_by"], where=q["where"])) == {
        "share": 0.6, "paid_copper": PAID, "table_copper": 16000, "ranks": 1}
    # Something else moved money beside the visit (a hand-in that paid): no measure, no estimate, nothing spent.
    alone = [{"t": 5, "kind": spending.CLASS, "copper": 18000, "basis": ""}]
    assert spending.settle(alone, [(0, 10, -9000, 1)]) == {}
    assert (alone[0]["copper"], alone[0]["table_copper"], alone[0]["basis_kind"]) == (None, 18000, spending.BOUND)


def test_income_is_net_plus_spent_and_the_rest_is_named(a):
    moves = a.sql("SELECT delta_copper, spent_copper, income_copper, quest_copper, other_copper, unpriced_spends, "
                  "source_before FROM gold_moves ORDER BY t0")
    assert moves == [(-10000, FIRST, FIRST - 10000, 2000, FIRST - 12000, 3, "polestar"),
                     (-PAID, PAID, 0, 0, 0, 0, "polestar"), (60000 + PAID, 0, 60000 + PAID, 0, 60000 + PAID, 0, "polestar")]
    whole = a.one("gold_moved_copper", "gold_spent_copper", "gold_income_copper", "gold_quest_copper",
                  "unexplained_gold_delta", "gold_unpriced_spends")
    assert whole == {"gold_moved_copper": 50000, "gold_spent_copper": SPENT, "gold_income_copper": 50000 + SPENT,
                     "gold_quest_copper": 2000, "unexplained_gold_delta": 48000 + SPENT, "gold_unpriced_spends": 3}
    # By level and by session the parts add up to the whole.
    for key, view in (("level", "per_level"), ("session_id", "per_session")):
        assert a.sql(f"SELECT SUM(gold_moved_copper), SUM(gold_spent_copper), SUM(gold_income_copper), "
                     f"SUM(gold_quest_copper) FROM {view}") == [(50000, SPENT, 50000 + SPENT, 2000)], key
        assert sum(r["unexplained_gold_delta"] for r in a("unexplained_gold_delta", by=[key])) == 48000 + SPENT


def test_the_profile_tells_net_spent_income_and_the_unexplained_part(a):
    g = playstyle.profile(T.Metrics(a.layer, a.ro), True, T.dur, T.gold)["gold"]
    every = g["all_time"]
    assert (every["net"], every["spent"], every["income"], every["quest_money"]) == (
        T.gold(50000), T.gold(SPENT), T.gold(50000 + SPENT), T.gold(2000))
    assert every["unexplained"] == T.gold(48000 + SPENT) and every["purse_moves"] == g["n"] == 3
    assert g["recent"] is None and g["recent_is"].startswith("no recent window")
    assert {(k["kind"], k["basis"]): k["spent"] for k in g["spent_by_kind"]} == {
        ("class training", "measured"): T.gold(PAID), ("class training", "estimated"): T.gold(10800),
        ("recipe", "forever price"): T.gold(100), ("recipe", "none"): None, ("flight", "none"): None,
        ("profession rank", "classic table (upper bound)"): None}
    assert g["trainer_price"]["paid_share_of_table"] == 0.6 and g["trainer_price"]["n"] == 1
    assert "repairs" in g["cannot_see"] and "Classic's" in g["basis"]


def test_recent_is_the_newest_sessions_that_hold_five_hours():
    """Five sessions of 2 h with a purse reading: the newest three hold 6 h."""
    asked = []

    def ask(**q):
        asked.append(q)
        if q.get("group_by") == ["session_id"]:
            return [{"session_id": i, "gold_move_online_s": 7200} for i in (1, 2, 3, 4, 5)] + [
                {"session_id": None, "gold_move_online_s": 0}]
        return [{"gold_moves": 4, "gold_changes": 3, "gold_first_t": 1.0, "gold_last_t": 2.0,
                 "gold_unpriced_spends": 0, **dict.fromkeys(spending.FLOW, 100)}]

    f = spending.flow(ask)
    assert f["recent"]["sessions"] == 3 and f["earlier"]["sessions"] == 2 and f["all_time"]["sessions"] == 5
    wheres = [q["where"] for q in asked if "where" in q]
    assert [{"dimension": "session_id", "op": ">=", "value": 3}] in wheres
    assert [{"dimension": "session_id", "op": "<", "value": 3}] in wheres
    # A history no longer than the window has no recent rate.
    assert spending.flow(lambda **q: ask(**q)[:2] if q.get("group_by") else ask(**q))["recent"] is None


def _mount(rate: dict) -> dict:
    from wowstats.analysis import kb
    from wowstats.plan import estimate as E
    from wowstats.plan import facts

    inp = {"level": 39, "xp": 0, "who": {"class": "PRIEST", "faction": "Alliance", "race": "Human"},
           "gold_copper": 500000, "gold_rate": rate, "mount": facts.mount_facts(kb.build({}))}
    return E.mounts(inp, E.pace(inp))


def test_a_purse_that_fell_still_gives_the_mount_a_time():
    """50g to go and a recent window where training cost more than came in:
    no time at that net rate, and never "never": the time at the all-time
    net rate and at the window's income rate, each with its window and n."""
    m = _mount({"copper_per_hour": -4000, "window": "recent", "window_text": "the last 5 sessions, 9.8 h online",
                "n": 12, "recent": {"net_copper": -39000, "spent_copper": 140000, "income_copper": 101000,
                                    "income_copper_per_hour": 10000},
                "all_time": {"net_copper_per_hour": 20000, "income_copper_per_hour": 16000, "moves": 49,
                             "online_s": 41 * 3600}})
    t = m["tiers"][0]
    assert (t["eta_played_s"], t["eta_all_time_played_s"], t["eta_income_played_s"]) == (None, 25 * 3600, 50 * 3600)
    assert [(r["time"], r["rate"], r["window"], r["n"]) for r in m["rates"]] == [
        ("eta_played_s", "net", "recent", 12), ("eta_all_time_played_s", "net", "all time", 50),
        ("eta_income_played_s", "income", "recent", 12)]
    assert m["rates"][2]["if"] == "nothing more is spent" and m["rates"][1]["on"] == "every purse reading, 41.0 h online"
    assert m["purse_fell"]["why"].startswith("14g 00s of training in the window") and "10g 10s" in m["purse_fell"]["why"]
    assert _mount({"copper_per_hour": 20000, "window": "all time"})["purse_fell"] is None


def test_the_mount_tells_its_time_at_both_rates():
    def tier(rate: dict) -> dict:
        return _mount(rate)["tiers"][0]

    fell = tier({"copper_per_hour": -4000, "window": "recent", "all_time": {"net_copper_per_hour": 10000}})
    assert fell["left_copper"] == 500000 and fell["eta_played_s"] is None and fell["purse_fell"]
    assert fell["eta_all_time_played_s"] == 50 * 3600
    rose = tier({"copper_per_hour": 20000, "window": "recent", "all_time": {"net_copper_per_hour": 10000}})
    assert rose["eta_played_s"] == 25 * 3600 and rose["eta_all_time_played_s"] == 50 * 3600 and not rose["purse_fell"]
