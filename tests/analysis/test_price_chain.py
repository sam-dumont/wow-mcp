"""One trainer price chain, every surface (parked finding 117, 30 Nov).

The chain (wow_forever_coach.spending): measured, the game's price (the character's
own trainer window), Forever's list price at the share its windows asked,
estimated (Classic's table times what its measured visits paid of
Classic's), Classic's price as an upper bound. It used to be written three
times (spending.settle, classguide._asked, the SQL of sem_class_spells),
with the list share taken over different ranks: on these rows gold_spend
priced Slam at 30s 60c and class_guide and class_spells at 34s.

Hand-written play of a Human warrior from level 4 to 22, in seconds:
- 100, a visit to an Alliance warrior trainer; 110 Cleave (Forever's list
  34s, Classic's 40s) and 120 Dual Wield (Classic's table only, 40s)
  learned; the purse falls 60s between the readings at 10 and 200: measured,
  0.75 of Classic's.
- 300, ForeverDB's save after that visit: Rend and Retaliation at 30s 60c,
  0.90 of the list. 400 Slam (no window), 410 Rend learned; a kill before
  the next reading, so nothing more is measured.
- 600, a save of the same account table with no visit of this character
  since: another warrior's window (34s each), never this one's price.
"""

from __future__ import annotations

import pytest

from tests.analysis.test_semantic_stage2 import CHAR, Asked, iso, rec
from wow_forever_coach import classguide, spending
from wow_forever_coach.mcp import classtools, reads
from wow_forever_coach.mcp import tools as T

TRAINER = 912  # an Alliance warrior trainer (data/class-reference.json)
CLEAVE, DUAL_WIELD, REND, RETALIATION, SLAM, PARRY = 845, 674, 6547, 20230, 1240193, 3127


def sheet(s: float, money: int, level: int = 22) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-character", "source_id": f"character:{CHAR}:{s}",
            "level": level, "xp": 100, "xp_max": 50000, "money_copper": money, "zone": "Mistvale",
            "class": "WARRIOR", "race": "Human", "faction": "Alliance"}


def saved(s: float, prices: list) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-foreverdb", "kind": "trainer_prices",
            "source_id": f"trainer_prices:{CHAR}:{s}", "price_class": "WARRIOR", "prices": prices}


def play() -> list[dict]:
    return [rec(0, "session", level=4, **{"class": "WARRIOR"}), sheet(10, 100000),
            rec(100, "trainer", npc_id=TRAINER), rec(110, "learn", spell_id=CLEAVE),
            rec(120, "learn", spell_id=DUAL_WIELD), sheet(200, 94000),
            saved(300, [[REND, 3060], [RETALIATION, 3060]]),
            rec(400, "learn", spell_id=SLAM), rec(410, "learn", spell_id=REND),
            rec(450, "kill", npc_id=1, level=22, classification="n", xp_reward=100),
            saved(600, [[REND, 3400], [RETALIATION, 3400]]), sheet(700, 120000)]


def every(a: Asked, text: str) -> list[tuple]:
    return [tuple(r) for r in a.ro.run(text, 10_000, {})[1]]


@pytest.fixture(scope="module")
def a() -> Asked:
    return Asked(play())


def test_another_characters_window_never_prices_this_one(a):
    assert a.sql("SELECT spell_id, copper FROM trainer_prices ORDER BY spell_id") == [(REND, 3060), (RETALIATION, 3060)]


def test_every_surface_gives_a_rank_the_same_price(a, monkeypatch):
    m = T.Metrics(a.layer, a.ro)
    monkeypatch.setattr(reads, "metrics", lambda ctx, char: m)
    sem = {r[0]: (r[1], r[2], r[3]) for r in every(a, "SELECT spell_id, cost_copper, cost_from, status "
                                                               "FROM sem_class_spells")}
    prepared = {r[0]: (r[1], r[2]) for r in every(a, "SELECT spell_id, copper, basis_kind FROM class_rank_prices")}
    # sem_class_spells is the prepared chain, rank by rank.
    assert {s: v[:2] for s, v in sem.items()} == {s: (c, None if k == "none" else k) for s, (c, k) in prepared.items()
                                                  if s in sem}
    assert sem[SLAM][:2] == (3060, spending.FOREVER) and sem[RETALIATION][:2] == (3060, spending.GAME)
    assert sem[PARRY] == (75, spending.ESTIMATED, "missing")  # Classic's 1s times the measured 0.75

    # class_guide's train.now: the same price and basis on each rank it lists, and the same total.
    book, prices = classtools._spellbook(None, CHAR), classtools._prices(None, CHAR)
    now = classguide.train("WARRIOR", 22, "Human", "Alliance", book=book, tool=True, prices=prices)["now"]
    for r in now["spells"]:
        assert (r.get("cost_copper"), r.get("cost_from")) == sem[r["id"]][:2], r["name"]
    total = m.ask(metrics=["training_cost_copper"])[0]["training_cost_copper"]
    assert now["cost_copper"] == total and now["ranks"] == sum(v[2] == "missing" for v in sem.values())

    # gold_spend: a rank learned below the measured link costs what the chain gives it, at the price of the day.
    spend = {r[0]: (r[1], r[2]) for r in a.sql("SELECT ref_id, copper, basis_kind FROM gold_spend")}
    assert spend[SLAM] == prepared[SLAM] and spend[REND] == prepared[REND]
    assert spend[CLEAVE][1] == spend[DUAL_WIELD][1] == spending.MEASURED
    assert spend[CLEAVE][0] + spend[DUAL_WIELD][0] == 6000

    # mount_goal's spent (spending.flow's window) is gold_spend's sum.
    flow = spending.flow(lambda **q: m.ask(**q))
    assert flow["all_time"]["spent_copper"] == sum(c for c, _k in spend.values() if c) == 6000 + 3060 + 3060
