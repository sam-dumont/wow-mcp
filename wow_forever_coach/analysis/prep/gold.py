"""Gold: what was spent and moved, the gold ledger by source, the auction
ledger, the item values, the inventory and the auction house's prices.
"""

from __future__ import annotations

from datetime import UTC, datetime

import wow_forever_coach.analysis.prep.base as B
from wow_forever_coach import ahsource, spending
from wow_forever_coach.analysis.prep.base import _int, _iso
from wow_forever_coach.analysis.prep.dungeons import _online_in
from wow_forever_coach.analysis.prep.fields import _extra, _level_then, _session_at
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.stores import (
    event_seconds,
    parse_t,
)


def _gold_spend(db, cls: str | None) -> None:
    """gold_spend: what the records show of the money spent (wow_forever_coach.spending)."""
    shown: dict[int, list] = {}
    for t, day, spell, copper, source in db.execute(
            "SELECT t, SUBSTR(time_local, 1, 10), spell_id, copper, source FROM trainer_prices ORDER BY t"):
        shown.setdefault(spell, []).append((t, copper, source, day))

    at = {r[0]: r[1:] for r in db.execute("SELECT rec_id, level, session_id FROM records "
                                          "WHERE kind IN ('learn', 'skill', 'taxi')")}
    rows = spending.facts(
        cls, db.execute("SELECT rec_id, t, spell_id FROM records WHERE kind = 'learn' ORDER BY t").fetchall(),
        [(i, t, _int(_extra(x).get("skill_id")), _int(_extra(x).get("rank")), _int(_extra(x).get("max_rank")))
         for i, t, x in db.execute("SELECT rec_id, t, extra FROM records WHERE kind = 'skill' ORDER BY t")],
        db.execute("SELECT rec_id, t FROM records WHERE kind = 'taxi' ORDER BY t").fetchall(), shown)
    # What else moved money between two purse readings: a trainer visit
    # alone between them is a price measured (spending.settle).
    window = dict(db.execute("SELECT spell_id, copper FROM trainer_prices WHERE newest = 1").fetchall())
    snaps = db.execute("SELECT t, money_copper FROM snapshots ORDER BY t").fetchall()
    seen = spending.settle(rows, [
        (t0, t1, m1 - m0, db.execute(
            "SELECT COUNT(*) FROM records WHERE t > ? AND t <= ? AND (kind IN ('kill', 'loot', 'vendor', 'craft') "
            "OR (kind = 'turnin' AND COALESCE(money_copper, 0) > 0))", (t0, t1)).fetchone()[0])
        for (t0, m0), (t1, m1) in zip(snaps, snaps[1:], strict=False)], spending.list_share(cls, window))
    # Every rank of the class priced now by the same chain: class_guide and sem_class_spells read it.
    db.executemany("INSERT INTO class_rank_prices VALUES (?,?,?,?)", [
        (spell, *v) for spell, v in spending.rank_prices(cls, window, spending.classic_share(seen)).items()])
    db.executemany("INSERT INTO gold_spend VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        (r["rec_id"], r["t"], _iso(r["t"], B.TZ), *at.get(r["rec_id"], (None, None)), r["kind"], r["ref_id"],
         r["name"], r["copper"], r["basis"], r["table_copper"], r["basis_kind"]) for r in rows])


def _gold_moves(db) -> None:
    """The purse between two logout snapshots: net (what it moved), the
    spending the records price in between (gold_spend), the income that
    makes (net plus spent), the part of it the records name (quest money
    handed in after the first and up to the second), and the rest. The rest
    is never called repairs: it is loot coin, vendor and auction sales and
    mail in, less repairs, purchases, unpriced training, flights and mail
    out, and no record names any of them."""
    online = _online_in(db)
    snaps = db.execute("SELECT t, level, money_copper, source FROM snapshots ORDER BY t").fetchall()
    out = []
    for (t0, lv0, m0, s0), (t1, lv1, m1, s1) in zip(snaps, snaps[1:], strict=False):
        quest = db.execute("SELECT COALESCE(SUM(money_copper), 0) FROM records WHERE kind = 'turnin' AND t > ? "
                           "AND t <= ?", (t0, t1)).fetchone()[0]
        dings = db.execute("SELECT COUNT(*) FROM records WHERE kind = 'level' AND t > ? AND t < ?",
                           (t0, t1)).fetchone()[0]
        spent, unpriced = db.execute("SELECT COALESCE(SUM(copper), 0), COUNT(*) - COUNT(copper) FROM gold_spend "
                                     "WHERE t > ? AND t <= ?", (t0, t1)).fetchone()
        session = db.execute("SELECT session_id FROM sessions WHERE start_t <= ? ORDER BY start_t DESC LIMIT 1",
                             (t1,)).fetchone()
        out.append((t0, t1, _iso(t0, B.TZ), lv0, lv1, m0, m1, m1 - m0, quest, m1 - m0 - quest + spent, dings,
                    online(t0, t1), session[0] if session else None, spent, m1 - m0 + spent, unpriced, s0, s1,
                    None, 0, None))
    db.executemany("INSERT INTO gold_moves VALUES (" + ",".join("?" * 21) + ")", out)


# Each change of money the ledger names (ForeverDB_Helper: the window open
# when it happened), by sign, as the source the ledger can tell. An auction
# sale comes by mail; a repair is paid at a vendor.
GOLD_SOURCES = {("vendor", 1): "vendor sales", ("vendor", -1): "vendor purchases and repairs",
                ("ah", 1): "auction house refunds", ("ah", -1): "auction purchases and deposits",
                ("mail", 1): "mail in (auction sales, money sent)", ("mail", -1): "mail out",
                ("trainer", 1): "training", ("trainer", -1): "training", ("flight", 1): "flights",
                ("flight", -1): "flights", ("quest", 1): "quest rewards", ("quest", -1): "quest costs",
                ("loot", 1): "looted coin", ("loot", -1): "looted coin", ("other", 1): "bank and other windows",
                ("other", -1): "bank and other windows"}
NO_WINDOW = "no window open"
# Money in through a window no play time earns: the mail (an auction sale,
# money sent) and the auction house (a refund). The gold rates leave it out.
MAIL_IN = ("mail", "ah")


def gold_source(place: str | None, known: bool, delta: int) -> str:
    if not known:
        return NO_WINDOW
    return GOLD_SOURCES.get((place or "other", 1 if delta >= 0 else -1), "bank and other windows")


def _gold_ledger(db, rows) -> None:
    """gold_ledger: every change of money ForeverDB_Helper's ledger saw
    (wow-gold `move`), with the purse move between two snapshots it falls in
    (move_t0) and that move's session. A move is `covered` when the ledger
    was already running at its first snapshot (a ledger row at or before
    it): its ledger rows then sum to its change but for what the ledger
    missed (gold_moves.ledger_copper beside delta_copper). auction_ledger:
    ForeverDB's auction house mail (wow-gold `auction`): what sold, at what
    price, less the house's cut, what was bought, what expired."""
    moves = [r for r in rows if r.get("feed") == "wow-gold" and r.get("kind") == "move"
             and _int(r.get("delta_copper")) is not None]
    seen, ledger = set(), []
    for r in sorted(moves, key=event_seconds):
        key = r.get("source_id") or (event_seconds(r), r.get("delta_copper"), r.get("after_copper"))
        if key not in seen:
            seen.add(key)
            ledger.append(r)
    spans = db.execute("SELECT t0, t1, session_id FROM gold_moves ORDER BY t0").fetchall()
    first = event_seconds(ledger[0]) if ledger else None
    out, per, mail = [], {}, {}
    for r in ledger:
        t, d = event_seconds(r), _int(r["delta_copper"])
        span = next(((t0, s) for t0, t1, s in spans if t0 < t <= t1), None)
        covered = int(span is not None and first is not None and first <= span[0])
        known = r.get("source_known") in (True, "true", 1)
        session = span[1] if span else _session_at(db, t)
        out.append((t, _iso(t, B.TZ), _int(r.get("level")), session, span[0] if span else None, covered,
                    gold_source(r.get("where"), known, d), r.get("where"), int(known), d,
                    _int(r.get("before_copper")), _int(r.get("after_copper"))))
        if span:
            per[span[0]] = per.get(span[0], 0) + d
            if d > 0 and r.get("where") in MAIL_IN:
                mail[span[0]] = mail.get(span[0], 0) + d
    db.executemany("INSERT INTO gold_ledger VALUES (" + ",".join("?" * 12) + ")", out)
    if first is not None:
        db.executemany("UPDATE gold_moves SET ledger_copper = ?, ledger_covered = ?, mail_in_copper = ? WHERE t0 = ?",
                       [(per.get(t0, 0), int(first <= t0), mail.get(t0, 0), t0) for t0, _t1, _s in spans])
    auctions, seen = [], set()
    for r in sorted((r for r in rows if r.get("feed") == "wow-gold" and r.get("kind") == "auction"),
                    key=event_seconds):
        if r.get("source_id") in seen:
            continue
        seen.add(r.get("source_id"))
        price, cut, dep = (_int(r.get(k)) or 0 for k in ("price_copper", "cut_copper", "deposit_copper"))
        outcome = r.get("outcome")
        net = price - cut if outcome == "sale" else -price if outcome == "buy" else 0
        t = event_seconds(r)
        auctions.append((t, _iso(t, B.TZ), _level_then(db, t), outcome, _int(r.get("item_id")),
                         r.get("item_name"), _int(r.get("qty")), price, dep, cut, net))
    db.executemany("INSERT INTO auction_ledger VALUES (" + ",".join("?" * 11) + ")", auctions)


def _item_values(db, cards) -> None:
    """The vendor price of each item the records name (the client's
    SellPrice on its item card). Auction prices are ah_prices' (_ah)."""
    if cards is None:
        return
    ids = {i for (i,) in db.execute("SELECT item_id FROM loot_items UNION SELECT item_id FROM records "
                                    "UNION SELECT item_id FROM quest_rewards") if i is not None}
    out = []
    for iid in sorted(ids):
        try:
            c = cards(iid) or {}
        except Exception:  # noqa: BLE001 - a card that can't be read is no price
            c = {}
        sell = _int(c.get("sell")) if isinstance(c, dict) else None
        if sell and sell > 0:
            out.append((iid, sell))
    db.executemany("INSERT INTO item_values VALUES (?,?)", out)


def _inventory(db, rows) -> None:
    """What the bags and the bank hold now: the newest wow-bags event per
    container (gearsheets.newest_bags, the read the MCP's inventory and the gear
    advice use), one row per item with its counts (gearsheets.held_items)."""
    held = gearsheets.newest_bags(rows)
    if not held:
        return
    at = {k: parse_t(v).timestamp() if (v := (held.get("at") or {}).get(k)) else None for k in ("bags", "bank")}
    db.executemany("INSERT INTO inventory VALUES (?,?,?,?,?,?,?)",
                   [(r["item_id"], r["name"], r["bags"], r["bank"], r["total"], at["bags"], at["bank"])
                    for r in gearsheets.held_items(held)])


def _ruleset(rows) -> str | None:
    """The character's ruleset: the newest character record's `realm` (the
    client's realm name, the ruleset's on Forever: wow_forever_coach.ahsource)."""
    return next((str(r["realm"]) for r in reversed(rows) if r.get("feed") == "wow-character" and r.get("realm")),
                None)


def _ah(db, prices: list[dict], faction: str | None, ruleset: str | None, now: datetime | None) -> None:
    """The auction house: ah_prices, the scans of the houses that sell to
    the character (its ruleset when known; its side's house and the neutral
    one when its side is known), and ah_upgrades, each upgrade_candidates
    item (and slot) with a price there: its newest price, whether the gear
    advice would call it on sale now (wow_forever_coach.ahsource.on_sale, the same
    rule), what a gold of it buys in score and the easiest other way to get
    it. Prices only: the rows come grouped by item, house and day, and say
    nothing of who scanned (wow_forever_coach.ahshared)."""
    t_now = (now or datetime.now(UTC)).timestamp()
    ok = {None, "", "Neutral", faction} if faction else None
    mine = [r for r in prices if r.get("scan_day") and r.get("lo") not in (None, "", "NaN")
            and (ok is None or (r.get("faction") or None) in ok)
            and (not ruleset or not r.get("ruleset") or ahsource.same_ruleset(r["ruleset"], ruleset))]
    out = []
    for r in mine:
        key = str(r.get("item_key") or "")
        iid = _int(r.get("item_id")) or (int(key) if key.isdigit() else None)
        t = parse_t(r.get("t")).timestamp() if r.get("t") else None
        out.append((iid, key, r.get("name"), r.get("ruleset") or None, r.get("faction") or None, r["scan_day"], t,
                    ahsource._age_days(r.get("t"), t_now) if r.get("t") else None, _int(r.get("lo")),
                    _int(r.get("hi")), _int(r.get("av"))))
    db.executemany("INSERT INTO ah_prices VALUES (" + ",".join("?" * 11) + ")", out)
    if not out:
        return
    # The item's own key only: a "gr:<id>:<suffix>" price is one random
    # suffix's, which the gear score has none of (ahsource.on_sale's rule).
    by_item: dict[int, list[tuple]] = {}
    for p in out:
        if p[0] is not None and p[1] == str(p[0]):
            by_item.setdefault(p[0], []).append(p)
    recent = [r for r in mine if (a := ahsource._age_days(r.get("t"), t_now)) is not None
              and a < ahsource.WINDOW_DAYS] if any(r.get("t") for r in mine) else []
    sale = ahsource.on_sale(recent, faction, t_now, ruleset=ruleset)["items"]
    rank = {e: i for i, e in enumerate(geartables.EFFORT)}
    ups: dict[tuple, dict] = {}
    # A hypothetical pair stays in upgrade_candidates. Buying one part realizes only the gain
    # of the highest scoring setup whose mate is worn or already in the character's inventory.
    for (iid, name, slot, slot_name, now_, fit, gain, share, bis, bis_worn, kind, effort, src) in db.execute(
            "SELECT item_id, name, slot, slot_name, now, fit, gain, gain_share_pct, bis_pct, bis_pct_worn, "
            "source_kind, effort, source_text FROM upgrade_candidates WHERE with_item_id IS NULL "
            "OR with_item_id IN (SELECT item_id FROM gear UNION SELECT item_id FROM inventory) "
            "ORDER BY item_id, slot, gain DESC"):
        if iid not in by_item:
            continue
        u = ups.setdefault((iid, slot), {"row": (iid, name, slot, slot_name, now_, fit, gain, share, bis, bis_worn),
                                         "effort": None, "src": None})
        if (kind != "ah" and effort is not None
                and (u["effort"] is None or rank.get(effort, 9) < rank.get(u["effort"], 9))):
            u["effort"], u["src"] = effort, src
    rows = []
    for (iid, _slot), u in ups.items():
        ps = by_item[iid]
        day = max(p[5] for p in ps)
        newest = min((p for p in ps if p[5] == day), key=lambda p: p[8])
        on = sale.get(iid)
        price = on["price_copper"] if on else newest[8]
        gain = u["row"][6]
        rows.append(u["row"] + (price, on["seen_day"] if on else day, on["seen_days_ago"] if on else newest[7],
                                on["listed"] if on else newest[10], 1 if on else 0,
                                round(gain / (price / 10000), 2) if gain and price else None,
                                min(p[8] for p in ps), max(p[8] for p in ps), len({p[5] for p in ps}),
                                u["effort"], u["src"], newest[3], newest[4]))
    db.executemany("INSERT INTO ah_upgrades VALUES (" + ",".join("?" * 23) + ")", rows)
