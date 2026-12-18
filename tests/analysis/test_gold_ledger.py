"""Where the gold came from and went, by source, reconciled with the purse
moves (owner, 2026-12-06: "sold vs bought plus a ledger somehow of where the
gold went").

The play of tests/analysis/test_gold_flow.py (four purse readings) with
ForeverDB_Helper's money ledger beside it: every change inside the first two
moves, and in the last one a sale's mail, a repair and coin with no window
open, but not all of it (the helper missed some: the gap). One change before
the first reading, which no move holds. ForeverDB's auction mail: one sale,
one expired auction, one win.
"""

from __future__ import annotations

import pytest

from tests.analysis.test_gold_flow import FIRST, PAID, play
from tests.analysis.test_semantic_stage2 import CHAR, Asked, iso
from wow_forever_coach import spending
from wow_forever_coach.analysis import prep
from wow_forever_coach.money import price_text

# (seconds from T0, change, where, a window was open)
LEDGER = [(5, 100, "vendor", True),
          (520, -FIRST, "trainer", True), (600, 2000, "quest", True), (650, FIRST - 12000 + 2000 - 2000, "vendor", True),
          (1100, -PAID, "trainer", True),
          (1500, 50000, "mail", True), (1600, -500, "vendor", True), (1700, 1000, "other", False)]
LAST_MOVE = 150000 - (90000 - PAID)  # the last purse move: what the ledger should have summed to
AUCTIONS = [(1400, "sale", 10051, "Red Mageweave Bag", 1, 40000, 2000), (1450, "expired", 4306, "Silk Cloth", 20, 0, 0),
            (1460, "buy", 2589, "Linen Cloth", 5, 3000, 0)]


def moves() -> list[dict]:
    out, purse = [], 99900
    for i, (s, d, where, known) in enumerate(LEDGER):
        out.append({"_time": iso(s), "char": CHAR, "feed": "wow-gold", "kind": "move",
                    "source_id": f"gold:foreverdb-helper:{CHAR}:{s}:{i}", "source": "foreverdb-helper",
                    "delta_copper": d, "before_copper": purse, "after_copper": purse + d, "where": where,
                    "source_known": known, "level": 40})
        purse += d
    for s, outcome, item, name, q, price, cut in AUCTIONS:
        out.append({"_time": iso(s), "char": CHAR, "feed": "wow-gold", "kind": "auction",
                    "source_id": f"auction:foreverdb:{s}", "source": "foreverdb", "outcome": outcome, "item_id": item,
                    "item_name": name, "qty": q, "price_copper": price, "cut_copper": cut, "deposit_copper": 0})
    return out


@pytest.fixture(scope="module")
def a() -> Asked:
    return Asked(play() + moves())


def ask(a):
    return lambda **q: a(*q["metrics"], by=q.get("group_by", ()), where=q.get("where", []))


def test_every_change_has_its_source_and_the_moves_reconcile(a):
    got = a.sql("SELECT covered, gold_source, delta_copper FROM gold_ledger ORDER BY t")
    assert [(c, d) for c, _s, d in got] == [(int(s > 10), d) for s, d, *_ in LEDGER]
    want = {prep.gold_source(w, k, d) for _s, d, w, k in LEDGER}
    assert {s for _c, s, _d in got} == want
    assert prep.gold_source("mail", True, 1).startswith("mail in") and prep.gold_source("other", False, 1) == prep.NO_WINDOW
    # Each covered move: its change = what the ledger saw in it + what it missed.
    per = dict(a.sql("SELECT move_t0, SUM(delta_copper) FROM gold_ledger WHERE move_t0 IS NOT NULL GROUP BY move_t0"))
    got = a.sql("SELECT t0, delta_copper, ledger_copper, ledger_covered FROM gold_moves ORDER BY t0")
    assert [c for *_, c in got] == [1] * len(got)
    assert [seen for _t0, _d, seen, _c in got] == [per.get(t0, 0) for t0, *_ in got]
    # The first two moves hold every change; the last one misses some.
    assert [d == seen for _t0, d, seen, _c in got] == [True, True, False]
    whole = a.one("gold_covered_moved_copper", "gold_ledger_copper", "gold_ledger_gap_copper")
    in_moves = sum(d for s, d, *_ in LEDGER if s > 10)
    assert whole["gold_ledger_copper"] == in_moves
    assert whole["gold_covered_moved_copper"] == whole["gold_ledger_copper"] + whole["gold_ledger_gap_copper"]
    assert whole["gold_ledger_gap_copper"] == LAST_MOVE - sum(d for s, d, *_ in LEDGER if s > 1200)


def test_the_flow_splits_each_window_by_source(a):
    led = spending.flow(ask(a))["all_time"]["ledger"]
    assert led["moved_copper"] == led["seen_copper"] + led["unseen_copper"]
    assert sum(r["net_copper"] for r in led["by_source"]) == led["seen_copper"]
    by = {r["source"]: r for r in led["by_source"]}
    assert by[prep.gold_source("mail", True, 1)]["in_copper"] == 50000
    assert by[prep.gold_source("vendor", True, -1)]["out_copper"] == 500
    assert by["training"]["out_copper"] == FIRST + PAID
    # Per hour over the covered moves' online time, when the Recorder saw any.
    hours = led["online_s"] / 3600
    for r in led["by_source"]:
        assert r["net_copper_per_hour"] == (round(r["net_copper"] / hours) if hours else None)


def test_without_the_helper_there_is_no_ledger():
    bare = Asked(play())
    assert spending.flow(ask(bare))["all_time"]["ledger"] is None
    assert bare.sql("SELECT COUNT(*) FROM gold_ledger") == [(0,)]


def test_the_auction_mail_names_what_sold(a):
    rows = a("auction_mails", "auction_qty", "auction_price_copper", "auction_cut_copper", "auction_net_copper",
             by=["auction_outcome", "item_name"])
    by = {r["auction_outcome"]: r for r in rows}
    sale = next(x for x in AUCTIONS if x[1] == "sale")
    assert by["sale"]["item_name"] == sale[3] and by["sale"]["auction_net_copper"] == sale[5] - sale[6]
    buy = next(x for x in AUCTIONS if x[1] == "buy")
    assert by["buy"]["auction_net_copper"] == -buy[5]
    assert by["expired"]["auction_net_copper"] == 0 and by["expired"]["auction_qty"] == 20


def test_the_profile_shows_the_sources_and_what_sold(a):
    from wow_forever_coach.analysis import playstyle
    from wow_forever_coach.mcp import tools as T

    g = playstyle.profile(T.Metrics(a.layer, a.ro), True)["gold"]
    led = spending.flow(ask(a))["all_time"]["ledger"]
    assert [r["source"] for r in g["all_time"]["by_source"]] == [r["source"] for r in led["by_source"]]
    assert g["all_time"]["by_source_adds_up"]["ledger_missed"] == price_text(led["unseen_copper"], "exact")
    assert {r["item"] for r in g["auction_mail"]} == {x[3] for x in AUCTIONS}
    assert "which item a sale" in g["cannot_see"]


def test_without_the_helper_or_the_mail_ledger_the_answer_says_so():
    """The required set alone: net change between snapshots, labelled, and how to get sources and items."""
    from wow_forever_coach.analysis import playstyle
    from wow_forever_coach.mcp import tools as T

    bare = Asked(play())
    g = playstyle.profile(T.Metrics(bare.layer, bare.ro), True)["gold"]
    assert g["all_time"]["by_source"] is None and g["all_time"]["by_source_is"] == playstyle.NO_LEDGER
    assert "net change between purse snapshots" in g["all_time"]["by_source_is"]
    assert g["auction_mail"] is None and "from then on" in g["auction_mail_is"]
    assert g["all_time"]["net"] == price_text(spending.flow(ask(bare))["all_time"]["net_copper"], "exact")


def test_helper_without_the_mail_ledger_says_how_to_turn_it_on():
    """ForeverDB Helper's money ledger is there, its mail ledger is empty: the answer names the setting and where."""
    from wow_forever_coach.analysis import playstyle
    from wow_forever_coach.mcp import tools as T

    helper = Asked(play() + [m for m in moves() if m["kind"] == "move"])
    g = playstyle.profile(T.Metrics(helper.layer, helper.ro), True)["gold"]
    assert g["all_time"]["by_source"]
    assert g["auction_mail"] is None and g["auction_mail_is"] == playstyle.NO_MAIL
    assert "Keep a profit and loss ledger from my mail" in g["auction_mail_is"]
    assert "search 'mail'" in g["auction_mail_is"]


def test_moves_before_the_ledger_are_named(a):
    from wow_forever_coach.analysis import playstyle
    from wow_forever_coach.mcp import tools as T

    g = playstyle.profile(T.Metrics(a.layer, a.ro), True)["gold"]["all_time"]
    f = spending.flow(ask(a))["all_time"]
    assert g["by_source_adds_up"]["before_ledger"] == price_text(f["net_copper"] - f["ledger"]["moved_copper"], "exact")


def test_the_gold_rates_leave_mail_and_auction_money_out():
    """Six hours of play and 11.2g more in the purse, 10g of it an auction sale by mail: the rates are the play's
    1.2g over the hours, not 11.2g. Without the helper the mail is unseen and stays in."""
    from tests.analysis.test_gold_flow import H, _two_readings

    mail = 100000
    rows = _two_readings(6 * H)
    ledger = [{"_time": iso(2 * H), "char": CHAR, "feed": "wow-gold", "kind": "move", "source": "foreverdb-helper",
               "source_id": f"gold:foreverdb-helper:{CHAR}:mail", "delta_copper": mail, "before_copper": 4900,
               "after_copper": 4900 + mail, "where": "mail", "source_known": True, "level": 40},
              {"_time": iso(5), "char": CHAR, "feed": "wow-gold", "kind": "move", "source": "foreverdb-helper",
               "source_id": f"gold:foreverdb-helper:{CHAR}:start", "delta_copper": 0, "before_copper": 4900,
               "after_copper": 4900, "where": "vendor", "source_known": True, "level": 40}]
    names = ("gold_per_online_hour", "gold_income_per_online_hour", "gold_mail_in_copper", "gold_moved_copper",
             "gold_move_online_s")
    seen, unseen = Asked(rows + ledger).one(*names), Asked(rows).one(*names)
    hours = seen["gold_move_online_s"] / 3600
    assert seen["gold_mail_in_copper"] == mail and unseen["gold_mail_in_copper"] == 0
    assert seen["gold_per_online_hour"] == pytest.approx((seen["gold_moved_copper"] - mail) / hours, rel=1e-3)
    assert seen["gold_income_per_online_hour"] == pytest.approx((seen["gold_moved_copper"] - mail) / hours, rel=1e-3)
    assert unseen["gold_per_online_hour"] == pytest.approx(unseen["gold_moved_copper"] / hours, rel=1e-3)


def test_the_net_and_its_rate_share_a_sign_when_auction_money_outweighs_the_play():
    """The real layout of a character that sells at the auction house: the purse rose 11.2g over six hours,
    but 30g of it came by mail, so the play alone lost money. The profile's net_per_hour is the net over the
    same hours (positive like the net); the play's rate, negative, is named apart with the mail it leaves out."""
    from tests.analysis.test_gold_flow import H, _two_readings
    from wow_forever_coach.analysis import playstyle
    from wow_forever_coach.mcp import tools as T

    mail, net = 300000, 112051
    rows = _two_readings(6 * H)
    ledger = [{"_time": iso(2 * H), "char": CHAR, "feed": "wow-gold", "kind": "move", "source": "foreverdb-helper",
               "source_id": f"gold:foreverdb-helper:{CHAR}:mail", "delta_copper": mail, "before_copper": 4900,
               "after_copper": 4900 + mail, "where": "mail", "source_known": True, "level": 40},
              {"_time": iso(5), "char": CHAR, "feed": "wow-gold", "kind": "move", "source": "foreverdb-helper",
               "source_id": f"gold:foreverdb-helper:{CHAR}:start", "delta_copper": 0, "before_copper": 4900,
               "after_copper": 4900, "where": "vendor", "source_known": True, "level": 40}]
    a = Asked(rows + ledger)
    w = spending.flow(lambda **q: a(*q["metrics"], by=q.get("group_by", ()), where=q.get("where", [])))["all_time"]
    hours = w["online_s"] / 3600
    assert w["net_copper"] == net and w["mail_in_copper"] == mail
    assert w["purse_copper_per_hour"] == round(net / hours) > 0
    assert w["net_copper_per_hour"] == pytest.approx((net - mail) / hours, abs=1) and w["net_copper_per_hour"] < 0
    g = playstyle.profile(T.Metrics(a.layer, a.ro), True)["gold"]["all_time"]
    assert g["net"] == price_text(net, "exact") and g["net_per_hour"] == price_text(round(net / hours), "exact")
    assert g["play_net"] == price_text(net - mail, "exact") and g["play_net_per_hour"] == price_text(w["net_copper_per_hour"], "exact")
    assert g["mail_and_auction_in"] == price_text(mail, "exact") and "-" not in g["net_per_hour"]
