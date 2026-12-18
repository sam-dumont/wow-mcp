"""The auction house in the analysis data (prep 14): ah_prices, the price
list's own read of the Auctionator scans (wow_forever_coach.ahshared.price_rows), and
ah_upgrades, the gear advice's upgrades with their price. On the docs site's
demo character (tests/degraded.py, made-up play; real scans of Forever's
market, sam-dumont/wow-mcp#656): its scans price five of its upgrades. "Which upgrades are cheapest on the Auction House" went
unanswered before (lab run on 0.9.0, 2026-11-24)."""

from __future__ import annotations

import json
import warnings

import pytest

from tests import degraded as D
from tests.analysis.test_analysis import env_for
from wow_forever_coach import ahsource, route
from wow_forever_coach.analysis import drive, lanes, manifest, prep, readable, runner, semantic
from wow_forever_coach.mcp import auto
from wow_forever_coach.plan.facts import store_for

warnings.filterwarnings("ignore", module="boring_semantic_layer")

SKIP = ("wow-prices", "wow-player", "wow-combatlog")  # prep.query's own filter


def _mine(rows):
    return [dict(r) for r in rows if r.get("char") == D.CHAR and r["feed"] not in SKIP]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    rows = D.base_rows()
    with D.clock():
        env, _vl = D.store_env("sqlite", rows, tmp_path_factory.mktemp("ah"))
        prices = runner.prices_for(store_for(env), env, D.CHAR)  # its own house, as the lanes read it
        mine = _mine(rows)
        db = prep.build(mine, D.CHAR, route.reference(), advice=runner.advice_for(mine, D.CHAR, {}), prices=prices)
        layer, ro = semantic.local(db)
        yield {"rows": rows, "prices": prices, "db": db, "layer": layer, "ro": ro, "env": env,
               "ah": lanes.facts_of(lanes.pack(db, layer, ro))["gear.auction_house"]}


def test_the_prices_are_the_price_lists_read(demo):
    # The demo lists a Horde house too (sam-dumont/wow-mcp#656): the Alliance character reads its own.
    scans = [r for r in demo["rows"] if r["feed"] == "wow-prices" and r["faction"] == "Alliance"]
    days = {(r["item_key"], r["scan_day"]) for r in scans}
    assert len(demo["prices"]) == len(days) > 0
    got = demo["db"].execute("SELECT COUNT(*), COUNT(DISTINCT scan_day), MIN(ruleset), MIN(faction) "
                             "FROM ah_prices").fetchone()
    assert got == (len(days), 2, "Dawnwatch", "Alliance")
    one = next(r for r in scans if r["item_key"] == "2589" and r["scan_day"] == "2026-11-17")
    assert demo["db"].execute("SELECT price_copper, price_high_copper, listed FROM ah_prices "
                              "WHERE item_key = '2589' AND scan_day = '2026-11-17'").fetchone() == (
        int(one["price_copper"]), int(one["price_high_copper"]), int(one["available"]))


def test_no_row_says_who_scanned(demo):
    db = demo["db"]
    for t in ("ah_prices", "ah_upgrades"):
        cols = {c[1] for c in db.execute(f'PRAGMA table_info("{t}")')}
        assert not cols & {"char", "character", "source_id", "player", "_msg"}, t
        assert cols == set(prep.DICTIONARY[t][1]), t
        for row in db.execute(f'SELECT * FROM "{t}"'):
            assert D.CHAR not in json.dumps(row), t
    # Even when a read hands a scanner's name along, nothing keeps it.
    raw = [{**r, "char": "Someone-Else", "source_id": "x"} for r in demo["prices"]]
    other = prep.build(_mine(demo["rows"])[:50], D.CHAR, None, prices=raw)
    assert "Someone-Else" not in json.dumps(other.execute("SELECT * FROM ah_prices").fetchall())


def test_the_join_prices_the_upgrades_as_the_gear_advice_does(demo):
    db = demo["db"]
    got = {r[0]: r[1:] for r in db.execute("SELECT item_id, price_copper, on_sale, effort_elsewhere, gain_per_gold "
                                           "FROM ah_upgrades")}
    ups = {r[0] for r in db.execute("SELECT item_id FROM upgrade_candidates")}
    priced = {r[0] for r in db.execute("SELECT item_id FROM ah_prices WHERE item_key = CAST(item_id AS TEXT)")}
    # Which upgrades are on sale moves with the levelling weights: read, not pinned.
    assert set(got) == ups & priced and {1980, 10028} <= set(got)
    with D.clock():
        import time

        sale = ahsource.on_sale(demo["prices"], "Alliance", time.time(), ruleset="Dawnwatch")["items"]
    for iid, (price, on, effort, per_gold) in got.items():
        assert on == 1 and price == sale[iid]["price_copper"]
        gain = db.execute("SELECT MAX(gain) FROM upgrade_candidates WHERE item_id = ?", (iid,)).fetchone()[0]
        assert per_gold == round(gain / (price / 10000), 2)
        assert effort in ("easy", "some effort", "hard")


def test_one_query_answers_the_cheapest_upgrade_on_the_ah(demo):
    out = semantic.rows(demo["layer"], demo["ro"], drive.AH_QUERY)
    # Every upgrade on sale, the cheapest first (which ones moves with the levelling weights: read).
    want = sorted(demo["db"].execute("SELECT item_id, price_copper FROM ah_upgrades").fetchall(), key=lambda r: r[1])
    assert [(r["item_id"], r["ah_upgrade_price_copper"]) for r in out] == want
    shoulder = next(r for r in out if r["item_id"] == 10028)
    assert shoulder["slot"] == "Shoulder" and shoulder["effort_elsewhere"] == "hard"
    # The demo tailor has 195 skill, no recipe list and no verified route to
    # learn Shadoweave Shoulders (12076). The auction price buys the finished item.
    craft = demo["db"].execute("SELECT source_kind, profession, skill, can_make FROM upgrade_candidates "
                               "WHERE item_id = ?", (shoulder["item_id"],)).fetchall()
    assert craft == [("craft", "Tailoring", None, 0)]
    # And a price over time, by item: two scan days give a change.
    p = semantic.rows(demo["layer"], demo["ro"], {"metrics": ["ah_price_latest_copper", "ah_price_change_copper"],
                                                  "group_by": ["item_id"],
                                                  "where": [{"dimension": "item_id", "op": "=", "value": 1980}]})
    assert p == [{"item_id": 1980, "ah_price_latest_copper": 245500, "ah_price_change_copper": 500,
                  "ah_price_change_copper_evidence": 2}]


def test_the_judge_can_cite_them():
    # verify.history_read counts "game" tables only: a finding on the auction
    # house must stand on them; a WEIGHTS change revalidates the join.
    assert readable.TABLES["ah_prices"] == readable.TABLES["ah_upgrades"] == "game"
    assert semantic.reads({"sem_ah_upgrades"}) == {"ah_upgrades"}
    assert semantic.reads({"sem_ah_prices"}) == {"ah_prices"}
    assert manifest.reads_scoring({"sql": "SELECT MIN(price_copper) FROM ah_upgrades"})
    assert not manifest.reads_scoring({"sql": "SELECT MIN(price_copper) FROM ah_prices"})


def test_the_gear_lane_cites_them(demo, tmp_path, monkeypatch):
    """The gear lane's gear.auction_house fact: the upgrades on sale now,
    cheapest first, from the same query a model would send."""
    ah = demo["ah"]
    on_sale = demo["db"].execute("SELECT COUNT(*) FROM ah_upgrades").fetchone()[0]
    assert len(ah["rows"]) == on_sale and ah["source"] == "Auctionator scans"
    prices = [r["ah_upgrade_price_copper"] for r in ah["rows"]]
    assert prices == sorted(prices)
    rows, got = _mine(demo["rows"]), demo["prices"]
    monkeypatch.setattr(prep, "query", lambda store, stream, char: [dict(r) for r in rows])
    monkeypatch.setattr(runner, "other_players", lambda store, stream, char: set())
    monkeypatch.setattr(runner, "prices_for", lambda store, env, char: got)
    drive._WS.clear()
    env = {**env_for(tmp_path), "DEFAULT_CHAR": D.CHAR}
    with D.clock():
        b = drive.brief(env, D.CHAR)
    run = drive._load_run(env, D.CHAR)
    drive._WS.clear()
    assert lanes.facts_of(run["pack"])["gear.auction_house"]["rows"] == ah["rows"]
    # Text sent to a model, held to the server's own tool-result cap (owner's decision, 2026-12-02, as in
    # test_analysis.py): the start brief carries the first lane whole, and kill speed's is the largest, so
    # this brief went to 16,991 that day once kill speed went first.
    assert len(json.dumps(b)) <= auto.RESULT_CHARS


def test_without_scans_the_tables_are_empty_and_the_line_says_so():
    class Down:
        def vl_direct(self, *a, **k):
            raise OSError("down")

    assert runner.prices_for(None, {}) == [] and runner.prices_for(Down(), {}) == []
    db = prep.build([], "Nobody", None)
    assert db.execute("SELECT (SELECT COUNT(*) FROM ah_prices) + (SELECT COUNT(*) FROM ah_upgrades)").fetchone() == (0,)
    ah = lanes.facts_of(lanes.pack(db, *semantic.local(db)))["gear.auction_house"]
    assert ah["unknown"].startswith("no Auctionator scan")


def test_a_weapon_listings_gain_is_only_what_the_purchase_adds_with_equipment_already_owned():
    from datetime import UTC, datetime

    from tests.test_ahsource import NOW, day, price

    orb = {"item_id": 287016, "name": "Shadow-Seer Orb", "slot": 17, "slot_name": "Off hand", "now": True,
           "sources": [{"kind": "ah", "price_copper": 17999}], "gain": 13.8,
           "with": {"kind": "get", "item_id": 7714}}
    headband = {"item_id": 10033, "name": "Red Mageweave Headband", "slot": 1, "slot_name": "Head", "now": True,
                "gain": 22.85, "sources": [{"kind": "ah", "price_copper": 8574}]}
    for has_blade in (False, True):
        db = prep.advice_db({}, "Fixture", "PRIEST", [orb, headband])
        try:
            if has_blade:
                db.execute("INSERT INTO inventory (item_id, bank) VALUES (7714, 1)")
            costs = [dict(price(i, 0, copper), scan_day=day(0)) for i, copper in ((287016, 17999), (10033, 8574))]
            prep._ah(db, costs, "Alliance", None, datetime.fromtimestamp(NOW, UTC))
            priced = dict(db.execute("SELECT item_id, gain_per_gold FROM ah_upgrades"))
            assert priced.get(287016) == (round(13.8 / 1.7999, 2) if has_blade else None)
            assert priced[10033] == round(22.85 / 0.8574, 2)
        finally:
            db.close()


def test_the_lane_pack_reads_the_copy_with_advice_and_prices_swapped_in(demo, monkeypatch):
    """lanes.build reads the character's analysis copy with the gear advice and the prices swapped in
    (copies.Copy.priced), not a second prep build and DuckDB mirror of the same events: the same pack as a
    build of its own, and the copy's own rows back after (sam-dumont/wow-mcp#752)."""
    on_sale = demo["db"].execute("SELECT COUNT(*) FROM ah_upgrades").fetchone()[0]
    from wow_forever_coach.analysis import copies

    mine = _mine(demo["rows"])
    with D.clock():
        ref = prep.build([dict(r) for r in mine], D.CHAR, route.reference(), map_sizes=copies.map_sizes(),
                         advice=runner.advice_for(mine, D.CHAR, {}), prices=demo["prices"])
        want = lanes.pack(ref, *semantic.local(ref))
        cp = copies.build([dict(r) for r in mine], D.CHAR)
        try:
            own = {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in copies.PRICED}
            with cp.priced(runner.advice_for(mine, D.CHAR, {}), demo["prices"], D.CHAR,
                           prep.ruleset_of(mine, D.CHAR)) as (layer, ro):
                assert cp.con.execute("SELECT COUNT(*) FROM ah_upgrades").fetchone()[0] == on_sale
                got = lanes.pack(cp, layer, ro)
            assert got == want
            assert {t: cp.con.execute(f'SELECT * FROM "{t}"').fetchall() for t in copies.PRICED} == own
        finally:
            cp.close()
        # lanes.build itself: no prep build of its own once the copy is there.
        copies.clear()
        env = {**demo["env"], "WOW_ITEMS": "off"}
        copies.of(store_for(env), D.CHAR)
        calls = []
        real = prep.build
        monkeypatch.setattr(prep, "build", lambda *a, **k: calls.append(1) or real(*a, **k))
        try:
            got = lanes.build(env, D.CHAR)
        finally:
            copies.clear()
        assert calls == [] and got["pack"]["lanes"]
