"""What the records show of the money spent.

No addon the kit reads saves a payment: the purse is read at logout and
/reload (Polestar's sheet, Altoholic's) and the Recorder writes quest money
only. Survey of 2026-11-30, every source that carries a money fact:

| fact | source, in order | what it gives |
|---|---|---|
| the purse | Polestar's sheet, Altoholic's DataStore_Characters | a reading at logout and /reload (snapshots) |
| quest money | the Recorder's turnin record | observed, per hand-in |
| training | the Recorder's learn and skill records | an amount by the chain below (`settle`) |
| a trainer's price | ForeverDB's trainerPrices, the Recorder's trainer record | what the window asked, per spell |
| flights | the Recorder's taxi record | counted; the fare is in the client's TaxiPath table, not bundled |
| vendor purchases, repairs | the Recorder's vendor record is the stock at a visit, not a purchase | nothing |
| auction house | Auctionator and the price scans hold prices, no purchase and no sale | nothing |
| coin looted, vendor sales, mail | no record (the loot record lists items) | nothing |
| ForeverDB, the combat log, Battle.net's profile | no money field | nothing |

So one category has an amount, training: a spell or a rank the Recorder saw
learned (`settle` says what the amount rests on). Everything with no record
stays in the purse's unexplained part (wow_forever_coach.analysis.prep gold_moves),
never in a category.

`facts` turns the learn, skill and taxi records into spend rows:
- class training: a learned spell the class's trainer table sells
  (data/class-reference.json; its price is Forever's list price where
  data/class-prices-forever.json has the spell, else Classic's).
- recipe: a learned profession recipe a Polestar guide teaches at a trainer
  (data/craft-reference.json `trainer`); priced at ForeverDB's trainer cost
  (data/foreverdb/item-sources.json `trainer_costs`: Forever's when seen at a
  Forever trainer, else Classic data and said so), else unpriced: a trainer
  recipe the guides don't list, or a pattern bought, looted or mailed.
- profession rank: a profession's cap seen higher than on its skill record
  before (data/trainers-reference.json: Classic's price, Forever's is not
  in the data).
- riding: the first Riding (762) record of a tier, at the trainer's price;
  a class quest route pays less.
- flight: a taxi record, unpriced.
- other learned: a learned spell no bundled table knows; priced only when
  a trainer's window showed its price (a spell the lists lack).
A talent learned is free and makes no row.
"""

from __future__ import annotations

from wow_forever_coach import craftdata, crafting, trainers

RIDING = 762
CLASS, RECIPE, RANK, RIDE, FLIGHT, OTHER = ("class training", "recipe", "profession rank", "riding", "flight",
                                           "other learned")
# Where a table price is from. Forever's own (the class price list, Polestar's
# profession guide, the KB's riding rule) counts as spent; Classic's (a class
# spell the list lacks, the profession ranks) never does on its own (settle).
BASIS = {
    CLASS: "the class trainer table's price",
    RECIPE: "Forever's price: what ForeverDB saw a Forever trainer charge for it, before a reputation discount",
    RANK: "the trainer price of the rank, Classic's",
    RIDE: "Forever's price: the riding trainer's, before a discount; a class quest route pays less",
}
FOREVER_PRICED = (RECIPE, RIDE)
NO_PRICE = {
    RECIPE: "no price in the data: a trainer recipe the guides don't list, or a pattern bought, looted or mailed",
    RANK: "no price in the data for this rank",
    RIDE: "no price in the data for this tier",
    FLIGHT: "the fare isn't in the data (the client's flight path costs aren't bundled)",
    OTHER: "a learned spell no bundled table knows",
}


def _class_prices(cls: str | None) -> tuple[dict[int, tuple], set[int]]:
    """{spell: (price, name, whose price: "forever" or "classic", Classic's price)} and the talents' spells."""
    from wow_forever_coach import classguide

    c = (classguide.reference().get("classes") or {}).get(str(cls or "").upper()) or {}
    prices = {int(s["id"]): (int(s.get("cost_copper") or 0), str(s.get("name") or ""),
                             s.get("cost_from") or "classic", int(s.get("classic_copper") or 0))
              for rows in (c.get("spells") or {}).values() for s in rows if s.get("id")}
    talents = {int(t["spell"]) for t in (c.get("talents") or {}).values() if t.get("spell")}
    return prices, talents


def _shown(seen: list[tuple] | None, t: float) -> tuple | None:
    """The trainer window's price that goes with a spell learned at `t`: the
    newest one seen up to then, else the first seen after (ForeverDB's file
    is saved at the logout after the visit)."""
    before = [o for o in seen or [] if o[0] <= t]
    return before[-1] if before else (seen[0] if seen else None)


def facts(cls: str | None, learns: list[tuple], skills: list[tuple], taxis: list[tuple],
          shown: dict[int, list[tuple]] | None = None) -> list[dict]:
    """Spend rows, oldest first. `learns`: (rec_id, t, spell_id); `skills`:
    (rec_id, t, skill_id, rank, max_rank), oldest first; `taxis`: (rec_id, t);
    `shown`: {spell: [(t, copper, source, day)], oldest first}, what a trainer
    window asked this character (prep trainer_prices).
    Each row: rec_id, t, kind, ref_id, name, copper (None: unpriced), basis;
    a class spell also table ("forever" or "classic"), classic_copper and
    shown (its (t, copper, source, day), when a window showed it)."""
    prices, talents = _class_prices(cls)
    recipes = craftdata.reference().get("recipes") or {}
    lines = {int(k): str(v.get("name") or "") for k, v in (trainers.data().get("professions") or {}).items()}
    tiers = (trainers.data().get("riding") or {}).get("tiers") or {}
    out: list[dict] = []

    def row(rec_id, t, kind, ref, name, copper):
        out.append({"rec_id": rec_id, "t": t, "kind": kind, "ref_id": ref, "name": name or None, "copper": copper,
                    "basis": BASIS[kind] if copper is not None else NO_PRICE[kind]})

    for rec_id, t, spell in learns:
        if spell is None or spell in talents:
            continue
        if spell in prices:
            if prices[spell][0] > 0:  # 0: a quest or the level teaches it
                row(rec_id, t, CLASS, spell, prices[spell][1], prices[spell][0])
                out[-1].update(table=prices[spell][2], classic_copper=prices[spell][3] or prices[spell][0],
                               shown=_shown((shown or {}).get(spell), t))
        elif str(spell) in recipes:
            tr = crafting._trainer_recipe(spell)
            row(rec_id, t, RECIPE, spell, recipes[str(spell)].get("name"), tr.get("copper"))
            if (tr.get("copper_source") or {}).get("label") == "k":
                out[-1]["basis"] = "Classic's trainer price (ForeverDB), may differ in Forever"
            out[-1]["shown"] = _shown((shown or {}).get(spell), t)
        else:
            row(rec_id, t, OTHER, spell, None, None)
            out[-1]["shown"] = _shown((shown or {}).get(spell), t)
    cap: dict[int, int] = {}
    for rec_id, t, skill, _rank, top in skills:
        if skill is None or top is None:
            continue
        before = cap.get(skill)
        cap[skill] = max(top, before or 0)
        if skill == RIDING:
            # Riding gains no point: its record is the training of a tier.
            if before is None or top > before:
                tier = tiers.get(str(max(1, top // 75)))
                row(rec_id, t, RIDE, skill, "Riding", (tier or {}).get("price_copper"))
        elif skill in lines and before is not None and top > before:
            # The first record of a line is a skill-up, not its training.
            rank_row = crafting.trainer_rank_row(skill, top)
            row(rec_id, t, RANK, skill, f"{lines[skill]} to {top}", (rank_row or {}).get("price_copper"))
            if note := trainers.unchecked(rank_row):
                out[-1]["basis"] += f"; {note}"
    for rec_id, t in taxis:
        row(rec_id, t, FLIGHT, None, None, None)
    return sorted(out, key=lambda r: r["t"])


# ------------------------------------------------------------ what a price rests on
# Blizzard changed every class's training costs for Forever (3 Nov 2026) and
# Polestar's lists still hold Classic's (A/B of 2026-11-30: six ranks priced
# 11g 60s, the purse fell 6g 78s 97c). In the owner's order, per row:
# 1. measured: two purse readings with a trainer visit between them and
#    nothing else that moves money (no kill, loot, vendor, craft or paid
#    hand-in; a flight's fare stays in it and the basis says so). The fall
#    is what was paid, split over the things learned by the table's prices.
# 2. game price: what the trainer's window asked this character for that
#    spell, its reputation discount included (ForeverDB's trainerPrices,
#    the Recorder's trainer record when it carries the list).
# 3. forever price: Forever's list price (Method's class lists, ForeverDB's
#    trainer cost for a recipe, the KB's riding rule), times what this
#    character's trainer asked of the list where a window showed it (its
#    discount), else as listed, before a discount.
# 4. estimated: for a thing only Classic's table prices (a class spell the
#    Forever list lacks, a profession rank), that price times what the purse
#    paid of Classic's over this character's measured visits for the kind.
# 5. the Classic table's price alone: an upper bound, never counted as spent.
# Links 2 to 5 of a class rank are rank_price, and nowhere else: settle
# prices a rank learned with it (the window's price of that day), and
# rank_prices prices every rank now for the prepared class_rank_prices,
# which sem_class_spells and class_guide read (tests/analysis/
# test_price_chain.py runs one set of rows through every surface).
MEASURED, GAME, FOREVER, ESTIMATED, BOUND, NONE = ("measured", "game price", "forever price", "estimated",
                                                   "classic table (upper bound)", "none")
WINDOWS = {"foreverdb": "ForeverDB's save", "recorder": "the Recorder's trainer record"}
FOREVER_LIST = "Forever's list price"


def list_share(cls: str | None, window: dict[int, int]) -> tuple[float, int] | None:
    """(share, ranks): what this character's own trainer windows asked of
    Forever's list price, over the class ranks both price (`window`: {spell:
    copper}, the newest each). 0.90 at Honored on the owner's rows, to the
    copper on 83 ranks. None when no window priced a listed rank."""
    listed = {s["id"]: s["cost_copper"] for rows in _ref(cls).values() for s in rows
              if s.get("cost_from") == "forever" and s.get("cost_copper")}
    both = [i for i in window if i in listed]
    return (sum(window[i] for i in both) / sum(listed[i] for i in both), len(both)) if both else None


def _ref(cls: str | None) -> dict:
    from wow_forever_coach import classguide

    return ((classguide.reference().get("classes") or {}).get(str(cls or "").upper()) or {}).get("spells") or {}


def rank_price(rank: dict, window: int | None, share: float | None, est: float | None) -> tuple[int | None, str]:
    """(copper, basis_kind) of one class trainer rank by the chain below the
    measured link, the one place it is written: the price the character's
    own window asked (game price), else Forever's list price at the share
    its windows asked of the list (forever price; the list price itself
    with no window), else Classic's table price times what its measured
    visits paid of Classic's (estimated), else nothing counted (Classic's
    price is an upper bound; none without a price). `rank` is a row of
    data/class-reference.json as classguide.reference() prices it."""
    if window:
        return window, GAME
    table = rank.get("cost_copper")
    if table is None:
        return None, NONE
    if rank.get("cost_from") == "forever":
        return (round(table * share) if share else table), FOREVER
    if est:
        return round(table * est), ESTIMATED
    return None, BOUND


def rank_prices(cls: str | None, window: dict[int, int], est: float | None) -> dict[int, tuple]:
    """{spell: (copper, basis_kind, table_copper)} for every rank the class's
    trainer teaches, priced now by rank_price: `window` the newest price the
    character's own window asked per spell, `est` what its measured trainer
    visits paid of Classic's table for class training (settle's return)."""
    off = list_share(cls, window)
    out = {}
    for rows in _ref(cls).values():
        for s in rows:
            copper, kind = rank_price(s, window.get(s["id"]), off[0] if off else None, est)
            out[s["id"]] = (copper, kind, s.get("cost_copper"))
    return out


def classic_share(seen: dict, kind: str = CLASS) -> float | None:
    """What the measured visits paid of Classic's table for `kind` (settle's
    return), None without one."""
    paid, table, _visits = seen.get(kind, (0, 0, 0))
    return paid / table if table else None


def settle(rows: list[dict], moves: list[tuple], share: tuple[float, int] | None = None) -> dict:
    """Give each spend row of `facts` the amount that counts and its basis.
    `moves`: (t0, t1, delta_copper, other) per pair of purse readings,
    `other` the records in between that move money besides training and
    flights; `share`: list_share of the character's own windows. A row gets
    `table_copper` (the bundled table's price, None without one), `copper`
    (None when only an upper bound or nothing is known), `basis_kind` and
    `basis`; a class spell below the measured link by rank_price. Returns
    what the measured visits paid of Classic's table, by kind: {kind:
    [paid, table, visits]}."""
    for r in rows:
        r["table_copper"], r["copper"], r["basis_kind"] = r["copper"], None, NONE
        # What the split weighs a row by: the table's price, or the window's for a spell no table knows.
        r["_ask"] = r["table_copper"] or (r["shown"][1] if r.get("shown") else None)
    seen: dict[str, list] = {}
    for t0, t1, delta, other in moves:
        inside = [r for r in rows if t0 < r["t"] <= t1]
        priced = [r for r in inside if r["_ask"]]
        total = sum(r["_ask"] for r in priced)
        if not priced or other or not 0 < -delta <= total:
            continue
        fall = left = -delta
        for r in priced[:-1]:
            r["copper"] = round(fall * r["_ask"] / total)
            left -= r["copper"]
        priced[-1]["copper"] = left
        flights = sum(r["kind"] == FLIGHT for r in inside)
        for r in priced:
            r["basis_kind"] = MEASURED
            r["basis"] = (f"measured: the purse fell {fall} copper between two readings {round(t1 - t0)} s apart with "
                          "this trainer visit and nothing else that moves money in between"
                          + (f" but {flights} flight's fare" if flights else "")
                          + f", split by the trainer table's prices ({round(100 * fall / total)}% of them)")
        for kind in {r["kind"] for r in priced}:
            k = seen.setdefault(kind, [0, 0, 0])
            k[0] += sum(r["copper"] for r in priced if r["kind"] == kind)
            k[1] += sum(r.get("classic_copper") or r["_ask"] for r in priced if r["kind"] == kind)
            k[2] += 1
    for r in rows:
        if not r.pop("_ask") or r["basis_kind"] != NONE:
            continue
        est = classic_share(seen, r["kind"])
        if r["kind"] == CLASS:
            r["copper"], r["basis_kind"] = rank_price(
                {"cost_copper": r["table_copper"], "cost_from": r.get("table")},
                r["shown"][1] if r.get("shown") else None, share[0] if share else None, est)
        elif r.get("shown"):
            r["copper"], r["basis_kind"] = r["shown"][1], GAME
        elif r["kind"] in FOREVER_PRICED:
            r["copper"], r["basis_kind"] = r["table_copper"], FOREVER
        elif est:
            r["copper"], r["basis_kind"] = round(r["table_copper"] * est), ESTIMATED
        else:
            r["basis_kind"] = BOUND
        r["basis"] = _said(r, share, seen) or r["basis"]
    return seen


def _said(r: dict, share: tuple | None, seen: dict) -> str | None:
    """The basis of a row priced below the measured link, in words."""
    kind = r["basis_kind"]
    if kind == GAME:
        _t, _copper, source, day = r["shown"]
        return (f"the game's own price: what the trainer's window asked this character for it "
                f"({WINDOWS.get(source, source)} of {day}), its reputation discount included")
    if kind == FOREVER and r["kind"] == CLASS:
        if share:
            return (f"{FOREVER_LIST} ({r['table_copper']} copper) times {share[0]:.2f}, what this character's own "
                    f"trainer window asked of the list on {share[1]} ranks (its reputation discount when the window "
                    "was seen; the one on the day learned is not recorded); no window showed this rank")
        return f"{FOREVER_LIST}, before a reputation discount (no trainer window of this character seen)"
    if kind == ESTIMATED:
        paid, table, visits = seen.get(r["kind"], (0, 0, 0))
        return (f"estimated: the trainer table's price ({r['table_copper']} copper, Classic's) times "
                f"{paid / table:.2f}, what the purse paid of Classic's over this character's {visits} "
                f"measured trainer visits for {r['kind']}")
    if kind == BOUND:
        return ("the bundled trainer table's price, Classic's: an upper bound, not counted as spent (no "
                f"Forever price for it, and no trainer visit of this character for {r['kind']} sits alone "
                "between two purse readings)")
    return None


def paid_share(ask, kind: str = CLASS) -> dict | None:
    """What this character's measured trainer visits paid of the bundled
    table's prices for one kind of spending (a class spell's is Forever's
    list price where the list has it): {share, paid_copper, table_copper,
    ranks}, or None with no measured visit.
    `ask(**question)` returns a metrics question's rows."""
    rows = ask(metrics=["spend_copper", "spend_records"], group_by=["spend_table_copper"],
               where=[{"dimension": "spend_basis", "op": "=", "value": MEASURED},
                      {"dimension": "spend_kind", "op": "=", "value": kind}])
    table = sum((r["spend_table_copper"] or 0) * (r["spend_records"] or 0) for r in rows)
    paid = sum(r["spend_copper"] or 0 for r in rows)
    if not table:
        return None
    return {"share": round(paid / table, 2), "paid_copper": round(paid), "table_copper": round(table),
            "ranks": round(sum(r["spend_records"] or 0 for r in rows))}


def window_prices(ask) -> dict[int, int]:
    """{spell: copper}: the newest price a trainer's window showed this
    character for each spell (prep trainer_prices), {} without one."""
    rows = ask(metrics=["trainer_price_copper"], group_by=["trainer_spell_id"])
    return {int(r["trainer_spell_id"]): round(r["trainer_price_copper"]) for r in rows
            if r.get("trainer_spell_id") and r.get("trainer_price_copper")}


# ------------------------------------------------------------ net, income, spent
# The owner, 2026-11-30: "gold is starting to rain". An all-time average
# hides that, so the purse is read over two windows: every move, and the
# newest sessions that together hold RECENT_HOURS of online time. No
# forecast: two rates and what they rest on.
RECENT_HOURS = 5
# A rate needs that much play behind it, every window alike (semantic.yaml's
# min_evidence on gold_per_online_hour and gold_income_per_online_hour): two
# readings 279 s online apart read 144g an hour from money that came in
# offline or by mail (the owner's data, 2026-12-05).
MIN_RATE_HOURS = RECENT_HOURS


def rate_why(online_s: float | None) -> str:
    """Why a window has no gold rate, from its online seconds."""
    if not online_s:
        return "no online time across the purse moves: the Recorder was off (/psrec on, then /reload)"
    seen = f"{online_s / 3600:.1f} h" if online_s >= 3600 else f"{max(1, round(online_s / 60))} min"
    return (f"not enough play recorded to know your income: {seen} online across the purse moves, a rate "
            f"needs {MIN_RATE_HOURS} h")
FLOW = ("gold_moved_copper", "gold_spent_copper", "gold_income_copper", "gold_quest_copper",
        "unexplained_gold_delta", "gold_move_online_s", "gold_per_online_hour", "gold_income_per_online_hour")


def _window(ask, where: list[dict], sessions: int | None) -> dict | None:
    g = (ask(metrics=list(FLOW), where=where) or [{}])[0]
    e = (ask(metrics=["gold_moves", "gold_changes", "gold_first_t", "gold_last_t", "gold_unpriced_spends",
                      "gold_mail_in_copper"],
             where=where) or [{}])[0]
    if not e.get("gold_moves"):
        return None

    def n(v):
        return None if v is None else round(v)

    return {"net_copper": n(g.get("gold_moved_copper")), "spent_copper": n(g.get("gold_spent_copper")),
            "income_copper": n(g.get("gold_income_copper")), "quest_copper": n(g.get("gold_quest_copper")),
            "unexplained_copper": n(g.get("unexplained_gold_delta")),
            "online_s": n(g.get("gold_move_online_s") or 0),
            "mail_in_copper": n(e.get("gold_mail_in_copper") or 0),
            "net_copper_per_hour": n(g.get("gold_per_online_hour")),
            "income_copper_per_hour": n(g.get("gold_income_per_online_hour")),
            # The purse's own rate: the window's net and income over its online hours, mail and auction money
            # in, so it has the net's sign. The two above leave that money out (no play time earned it).
            **_purse_rates(g),
            **({} if g.get("gold_per_online_hour") is not None
               else {"rate_why": rate_why(g.get("gold_move_online_s"))}),
            "moves": n(e["gold_moves"]), "changes": n(e.get("gold_changes") or 0), "sessions": sessions,
            "unpriced_spends": n(e.get("gold_unpriced_spends") or 0),
            "from_t": e.get("gold_first_t"), "to_t": e.get("gold_last_t"), "ledger": _ledger(ask, where)}


def _purse_rates(g: dict) -> dict:
    """The net and income of a window per online hour, mail and auction
    money in: the rate of the purse change the window shows as its net.
    Published on the same evidence as the play rates (None below it)."""
    online = g.get("gold_move_online_s") or 0
    if g.get("gold_per_online_hour") is None or online <= 0:
        return {"purse_copper_per_hour": None, "purse_income_copper_per_hour": None}
    return {"purse_copper_per_hour": round((g.get("gold_moved_copper") or 0) / online * 3600),
            "purse_income_copper_per_hour": round((g.get("gold_income_copper") or 0) / online * 3600)}


def _ledger(ask, where: list[dict]) -> dict | None:
    """Where the money came from and went, by source, over the purse moves
    ForeverDB_Helper's ledger covers in the window (gold_ledger): in, out,
    net and net per online hour each, and how the ledger reconciles with the
    purse: `moved_copper` (the covered moves' change) = the sources' net +
    `unseen_copper` (what the ledger missed). None without the helper."""
    g = (ask(metrics=["gold_ledger_copper", "gold_ledger_gap_copper", "gold_covered_moved_copper",
                      "gold_ledger_online_s"], where=where) or [{}])[0]
    if g.get("gold_covered_moved_copper") is None:
        return None
    hours = (g.get("gold_ledger_online_s") or 0) / 3600
    rows = ask(metrics=["ledger_copper", "ledger_in_copper", "ledger_out_copper", "ledger_changes"],
               group_by=["gold_source"], where=[*where, {"dimension": "ledger_covered", "op": "=", "value": 1}])
    by = sorted(({"source": r["gold_source"], "in_copper": round(r.get("ledger_in_copper") or 0),
                  "out_copper": round(r.get("ledger_out_copper") or 0),
                  "net_copper": round(r.get("ledger_copper") or 0),
                  "net_copper_per_hour": round((r.get("ledger_copper") or 0) / hours) if hours else None,
                  "changes": round(r.get("ledger_changes") or 0)} for r in rows if r.get("gold_source")),
                key=lambda r: -abs(r["net_copper"]))
    return {"by_source": by, "moved_copper": round(g["gold_covered_moved_copper"]),
            "seen_copper": round(g.get("gold_ledger_copper") or 0),
            "unseen_copper": round(g.get("gold_ledger_gap_copper") or 0),
            "online_s": round(g.get("gold_ledger_online_s") or 0)}


def flow(ask) -> dict:
    """Net, spent, income, quest money and the unexplained part of the purse
    moves, over every move (`all_time`), the newest sessions holding
    RECENT_HOURS of online time (`recent`) and the ones before (`earlier`).
    `ask(**question)` returns a metrics question's rows as dicts. `recent`
    and `earlier` are None when the history is not longer than the window,
    or when no session is known (no Recorder)."""
    per = sorted((r for r in ask(metrics=["gold_move_online_s"], group_by=["session_id"])
                  if r.get("session_id") is not None), key=lambda r: -r["session_id"])
    took, online = 0, 0.0
    for r in per:
        took, online = took + 1, online + (r.get("gold_move_online_s") or 0)
        if online >= RECENT_HOURS * 3600:
            break
    out = {"all_time": _window(ask, [], len(per) or None), "recent": None, "earlier": None,
           "recent_rule": f"the newest sessions with a purse reading that together hold {RECENT_HOURS} h online"}
    if online >= RECENT_HOURS * 3600 and took < len(per):
        cut = per[took - 1]["session_id"]
        out["recent"] = _window(ask, [{"dimension": "session_id", "op": ">=", "value": cut}], took)
        out["earlier"] = _window(ask, [{"dimension": "session_id", "op": "<", "value": cut}], len(per) - took)
    return out
