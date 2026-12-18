"""Net, spent, income and what no record explains (the owner, 2026-11-30:
"Raw B - A (net gold) / B - A + spent (income) / Spent").

Hand-written play of a level 40 priest, in seconds from T0. Four purse
readings: 10g at 10, 9g at 1,000, 8g 4s at 1,200, 15g at 3,000. Between the
first two the Recorder saw Prayer of Healing learned (1g 30s in Forever's
class price list, 1g 80s in Classic's table), a talent (free), a recipe the
guides price (Minor Mana Potion, 1s, Forever's price), one no table prices,
Cooking's cap go from 75 to 150 (5s in Classic's table), a flight (no fare
in the data) and a hand-in that paid 20s. Between the second and the third,
Smite alone (1g 20s in Forever's list, 1g 60s in Classic's): the purse fell
96s, 0.8 of the list and 0.6 of Classic's. Nothing between the last two.

That is the required set alone (Polestar and the Recorder). `windows` adds
what a trainer's window asked: the Recorder's trainer record with its list,
and ForeverDB's saved prices.
"""

from __future__ import annotations

import pytest

from tests.analysis.test_semantic_stage2 import CHAR, Asked, iso, rec
from wow_forever_coach import spending
from wow_forever_coach.analysis import playstyle
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.money import price_text

SPELL, TALENT, RECIPE, NO_PRICE, ALONE = 996, 15326, 2331, 818, 6060
PAID = 9600  # Smite alone between two readings: measured
FIRST = 13000 + 100  # Prayer of Healing at Forever's list price, the recipe at Forever's price
MIND_BLAST, HOLY_FIRE, NO_TABLE = 8106, 15265, 1277638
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
    """The required set alone: the purse's own fall around a trainer visit,
    then Forever's list price; a Classic price with nothing to scale it is
    an upper bound, not spent."""
    rows = a.sql("SELECT kind, name, copper, table_copper, basis_kind FROM gold_spend ORDER BY t")
    assert rows == [("class training", "Prayer of Healing", 13000, 13000, "forever price"),
                    ("recipe", "Minor Mana Potion", 100, 100, "forever price"),
                    ("recipe", "Basic Campfire", None, None, "none"), ("flight", None, None, None, "none"),
                    ("profession rank", "Cooking to 150", None, 500, "classic table (upper bound)"),
                    ("class training", "Smite", PAID, 12000, "measured")]
    assert "before a reputation discount" in a.sql("SELECT basis FROM gold_spend WHERE name = 'Prayer of Healing'")[0][0]
    assert a.sql("SELECT COUNT(*) FROM trainer_prices") == [(0,)]
    assert "fell 9600 copper" in a.sql("SELECT basis FROM gold_spend WHERE name = 'Smite'")[0][0]
    by = {r["spend_kind"]: r for r in a("spend_copper", "spend_records", "spend_unpriced", by=["spend_kind"])}
    assert by["recipe"] == {"spend_kind": "recipe", "spend_copper": 100, "spend_records": 2, "spend_unpriced": 1}
    assert by["flight"]["spend_copper"] is None  # unknown, not 0
    assert spending.paid_share(lambda **q: a(*q["metrics"], by=q["group_by"], where=q["where"])) == {
        "share": 0.8, "paid_copper": PAID, "table_copper": 12000, "ranks": 1}
    # Something else moved money beside the visit (a hand-in that paid): no measure, no estimate, nothing spent.
    alone = [{"t": 5, "kind": spending.CLASS, "copper": 18000, "basis": ""}]
    assert spending.settle(alone, [(0, 10, -9000, 1)]) == {}
    assert (alone[0]["copper"], alone[0]["table_copper"], alone[0]["basis_kind"]) == (None, 18000, spending.BOUND)


def windows() -> list[dict]:
    """The same play with the trainer's own prices. The Recorder's trainer
    record at 400 lists Prayer of Healing at 1g 17s, Mind Blast with a
    hidden cost (0) and a service with no spell id. ForeverDB's save at 900
    has Prayer of Healing at 1g 23s 50c (a later price), Mind Blast at the
    same, a recipe, a spell no table knows, a hidden price, and another
    class's table. Learned in the first visit besides: Mind Blast, Holy
    Fire (no window showed it) and the spell no table knows."""
    def saved(cls: str, prices: list) -> dict:
        return {"_time": iso(900), "char": CHAR, "feed": "wow-foreverdb", "kind": "trainer_prices",
                "source_id": f"trainer_prices:{CHAR}:{cls}", "price_class": cls, "prices": prices}

    return play() + [
        rec(400, "trainer", npc_id=376, services=f"{SPELL}:11700:40:a;{MIND_BLAST}:0:40:u;0:300:1:a:Placeholder"),
        rec(540, "learn", spell_id=MIND_BLAST), rec(560, "learn", spell_id=HOLY_FIRE), rec(570, "learn", spell_id=NO_TABLE),
        saved("PRIEST", [[SPELL, 12350], [MIND_BLAST, 12350], [NO_PRICE, 4500], [NO_TABLE, 24300], [HOLY_FIRE, 0]]),
        saved("MAGE", [[HOLY_FIRE, 1]])]


def test_each_row_takes_the_first_basis_of_the_chain_that_has_it():
    w = Asked(windows())
    got = {name or kind: (copper, basis) for kind, name, copper, basis in
           w.sql("SELECT kind, name, copper, basis_kind FROM gold_spend")}
    assert got["Smite"] == (PAID, "measured")  # 1: the purse, even with a list price
    assert got["Prayer of Healing"] == (11700, "game price")  # 2: the newest window price up to the learn
    assert got["Mind Blast"] == (12350, "game price")  # the Recorder's 0 is unknown: the first price seen after
    assert got["Basic Campfire"] == (4500, "game price") and got["other learned"] == (24300, "game price")
    # 3: no window showed Holy Fire (0 is unknown, another class's table is not read): the list price, 1g 40s,
    # times what the character's windows ask now of the list on the two ranks that have both, 24700 / 26000.
    # (4, estimated, is in tests/analysis/test_price_chain.py: a priest has no Classic-only rank left.)
    assert got["Holy Fire"] == (13300, "forever price")
    assert got["Cooking to 150"] == (None, "classic table (upper bound)")  # 5
    said = dict(w.sql("SELECT name, basis FROM gold_spend WHERE name IN ('Prayer of Healing', 'Mind Blast')"))
    assert "the Recorder's trainer record of" in said["Prayer of Healing"] and "ForeverDB's save" in said["Mind Blast"]
    # One row per spell, source and price; the newest of a spell is marked, and the layer reads that one.
    assert w.sql("SELECT spell_id, copper, source, newest FROM trainer_prices ORDER BY t, spell_id") == [
        (SPELL, 11700, "recorder", 0), (NO_PRICE, 4500, "foreverdb", 1), (SPELL, 12350, "foreverdb", 1),
        (MIND_BLAST, 12350, "foreverdb", 1), (NO_TABLE, 24300, "foreverdb", 1)]
    assert spending.window_prices(lambda **q: w(*q["metrics"], by=q["group_by"])) == {
        SPELL: 12350, MIND_BLAST: 12350, NO_PRICE: 4500, NO_TABLE: 24300}
    assert w.one("trainer_prices_seen") == {"trainer_prices_seen": 4}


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
    g = playstyle.profile(T.Metrics(a.layer, a.ro), True)["gold"]
    every = g["all_time"]
    assert (every["net"], every["spent"], every["income"], every["quest_money"]) == (
        price_text(50000, "exact"), price_text(SPENT, "exact"), price_text(50000 + SPENT, "exact"), price_text(2000, "exact"))
    assert every["unexplained"] == price_text(48000 + SPENT, "exact") and every["purse_moves"] == g["n"] == 3
    assert g["recent"] is None and g["recent_is"].startswith("no recent window")
    assert {(k["kind"], k["basis"]): k["spent"] for k in g["spent_by_kind"]} == {
        ("class training", "measured"): price_text(PAID, "exact"), ("class training", "forever price"): price_text(13000, "exact"),
        ("recipe", "forever price"): price_text(100, "exact"), ("recipe", "none"): None, ("flight", "none"): None,
        ("profession rank", "classic table (upper bound)"): None}
    assert g["trainer_price"]["paid_share_of_table"] == 0.8 and g["trainer_price"]["n"] == 1
    assert g["trainer_price"]["window_prices"] == 0
    assert "repairs" in g["cannot_see"] and "Classic's" in g["basis"]
    # quest_money is the hand-ins between two purse readings, said so (a
    # 10s total read as 32 quests' gold, demo validation 2026-12-07).
    assert every["between"][0] is not None and every["between"][0] <= every["between"][1]
    assert "not every quest" in g["basis"]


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
    from wow_forever_coach.analysis import kb
    from wow_forever_coach.plan import estimate as E
    from wow_forever_coach.plan import facts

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


# ------------------------------------------------------------ minimum evidence
# The owner's data, 2026-12-05: two purse readings, +11.2g between them and
# 279 s of play the Recorder saw. 11.2g over 279 s read 144g an hour, and
# the plan projected the purse, the mount and the crafting time from it.
H = 3600


def _two_readings(online_s: float) -> list[dict]:
    """A session, a reading, records every 5 min while online, then a reading with 11.2g more."""
    return ([rec(0, "session", level=40, **{"class": "PRIEST"}), sheet(10, 4900)]
            + [rec(s, "zone", zone="Mistvale") for s in range(300, int(online_s), 300)]
            + [rec(online_s - 5, "zone", zone="Mistvale"), sheet(online_s, 4900 + 112051)])


@pytest.fixture(scope="module")
def few() -> Asked:
    return Asked(_two_readings(289))


def _rate(asked: Asked) -> dict:
    from wow_forever_coach.plan import facts

    return facts.gold_rate(asked.db, sem=(asked.layer, asked.ro), levels=[])


def test_the_layer_holds_the_gold_rate_to_the_recent_window(few):
    """The minimum is the window the gold rate is already read on, not a number of its own."""
    from wow_forever_coach.analysis import semantic

    by = {m["name"]: m for m in semantic.catalogue()["metrics"]}
    for name in ("gold_per_online_hour", "gold_income_per_online_hour"):
        assert by[name]["min_evidence"]["at_least"] == spending.MIN_RATE_HOURS == spending.RECENT_HOURS
    row = few.one("gold_per_online_hour", "gold_income_per_online_hour", "gold_moved_copper")
    assert row["gold_moved_copper"] == 112051  # the money is known
    assert row["gold_per_online_hour"] is None and row["gold_income_per_online_hour"] is None
    assert 0 < row["gold_per_online_hour_evidence"] < spending.MIN_RATE_HOURS


def test_too_little_play_gives_no_rate_and_every_reader_says_why(few):
    gr = _rate(few)
    assert gr["copper_per_hour"] is None and gr["all_time"]["income_copper_per_hour"] is None
    assert gr["why"].startswith("not enough play recorded to know your income")
    g = playstyle.profile(T.Metrics(few.layer, few.ro), True)["gold"]
    assert "net_per_hour" not in g["all_time"] and g["all_time"]["no_rate"] == gr["why"]
    # The mount: no time at all, never one at a default rate, and the reason in what is unknown.
    m = _mount(gr)
    t = m["tiers"][0]
    assert (t["eta_played_s"], t["eta_all_time_played_s"], t["eta_income_played_s"]) == (None, None, None)
    assert t["eta_why"].startswith("unknown until more play is recorded") and gr["why"] in t["eta_why"]
    assert m["rates"] == [] and any(gr["why"] in u for u in m["unknown"])
    # Professions: the crafting time is not priced, the route weighs gold only and says so.
    from wow_forever_coach.mcp import proftools

    out, words = proftools._time_words({"steps": []}, None)
    assert "time_copper" not in out and "not enough play recorded" in out["time_ignored"]
    assert "route by gold only" in words


def test_enough_play_gives_the_rate(few):
    long = Asked(_two_readings(6 * H))
    row = long.one("gold_per_online_hour", "gold_move_online_s")
    assert row["gold_per_online_hour_evidence"] >= spending.MIN_RATE_HOURS
    assert row["gold_per_online_hour"] == pytest.approx(112051 / (row["gold_move_online_s"] / H), rel=1e-3)
    gr = _rate(long)
    assert gr["copper_per_hour"] == round(row["gold_per_online_hour"]) and "why" not in gr
    t = _mount(gr)["tiers"][0]
    assert t["eta_played_s"] and "eta_why" not in t
