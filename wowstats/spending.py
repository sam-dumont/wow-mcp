"""What the records show of the money spent.

No addon the kit reads saves a payment: the purse is read at logout and
/reload (Polestar's sheet, Altoholic's) and the Recorder writes quest money
only. Survey of 2026-11-30, every source that carries a money fact:

| fact | source, in order | what it gives |
|---|---|---|
| the purse | Polestar's sheet, Altoholic's DataStore_Characters | a reading at logout and /reload (snapshots) |
| quest money | the Recorder's turnin record | observed, per hand-in |
| training | the Recorder's learn and skill records, at the bundled trainer tables' price | derived, no payment seen |
| flights | the Recorder's taxi record | counted; the fare is in the client's TaxiPath table, not bundled |
| vendor purchases, repairs | the Recorder's vendor record is the stock at a visit, not a purchase | nothing |
| auction house | Auctionator and the price scans hold prices, no purchase and no sale | nothing |
| coin looted, vendor sales, mail | no record (the loot record lists items) | nothing |
| ForeverDB, the combat log, Battle.net's profile | no money field | nothing |

So one category is priced, training, and it is derived: a spell or a rank
the Recorder saw learned, at the price the trainer table asks, before any
reputation discount. Everything with no record stays in the purse's
unexplained part (wowstats.analysis.prep gold_moves), never in a category.

`facts` turns the learn, skill and taxi records into spend rows:
- class training: a learned spell the class's trainer table sells
  (data/class-reference.json, cost_copper).
- recipe: a learned profession recipe; priced when Polestar's guide gives
  its trainer price (data/craft-reference.json `trainer`), else unpriced: a
  trainer recipe the guides don't list, or a pattern bought, looted or mailed.
- profession rank: a profession's cap seen higher than on its skill record
  before (data/trainers-reference.json: Classic's price, Forever's is not
  in the data).
- riding: the first Riding (762) record of a tier, at the trainer's price;
  a class quest route pays less.
- flight: a taxi record, unpriced.
- other learned: a learned spell no bundled table knows, unpriced.
A talent learned is free and makes no row.
"""

from __future__ import annotations

RIDING = 762
CLASS, RECIPE, RANK, RIDE, FLIGHT, OTHER = ("class training", "recipe", "profession rank", "riding", "flight",
                                           "other learned")
BASIS = {
    CLASS: "derived: the class trainer table's price, before a reputation discount",
    RECIPE: "derived: the trainer price in Polestar's profession guide",
    RANK: "derived: the trainer price of the rank (Classic's; Forever's is not in the data)",
    RIDE: "derived: the riding trainer's price before a discount; a class quest route pays less",
}
NO_PRICE = {
    RECIPE: "no price in the data: a trainer recipe the guides don't list, or a pattern bought, looted or mailed",
    RANK: "no price in the data for this rank",
    RIDE: "no price in the data for this tier",
    FLIGHT: "the fare isn't in the data (the client's flight path costs aren't bundled)",
    OTHER: "a learned spell no bundled table knows",
}


def _class_prices(cls: str | None) -> tuple[dict[int, tuple[int, str]], set[int]]:
    from wowstats import classguide

    c = (classguide.reference().get("classes") or {}).get(str(cls or "").upper()) or {}
    prices = {int(s["id"]): (int(s.get("cost_copper") or 0), str(s.get("name") or ""))
              for rows in (c.get("spells") or {}).values() for s in rows if s.get("id")}
    talents = {int(t["spell"]) for t in (c.get("talents") or {}).values() if t.get("spell")}
    return prices, talents


def facts(cls: str | None, learns: list[tuple], skills: list[tuple], taxis: list[tuple]) -> list[dict]:
    """Spend rows, oldest first. `learns`: (rec_id, t, spell_id); `skills`:
    (rec_id, t, skill_id, rank, max_rank), oldest first; `taxis`: (rec_id, t).
    Each row: rec_id, t, kind, ref_id, name, copper (None: unpriced), basis."""
    from wowstats import crafting, trainers

    prices, talents = _class_prices(cls)
    recipes = crafting.reference().get("recipes") or {}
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
        elif str(spell) in recipes:
            row(rec_id, t, RECIPE, spell, recipes[str(spell)].get("name"),
                crafting._trainer_recipe(spell).get("copper"))
        else:
            row(rec_id, t, OTHER, spell, None, None)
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
            row(rec_id, t, RANK, skill, f"{lines[skill]} to {top}", crafting.trainer_rank_price(skill, top))
    for rec_id, t in taxis:
        row(rec_id, t, FLIGHT, None, None, None)
    return sorted(out, key=lambda r: r["t"])


# ------------------------------------------------------------ net, income, spent
# The owner, 2026-11-30: "gold is starting to rain". An all-time average
# hides that, so the purse is read over two windows: every move, and the
# newest sessions that together hold RECENT_HOURS of online time. No
# forecast: two rates and what they rest on.
RECENT_HOURS = 5
FLOW = ("gold_moved_copper", "gold_spent_copper", "gold_income_copper", "gold_quest_copper",
        "unexplained_gold_delta", "gold_move_online_s", "gold_per_online_hour", "gold_income_per_online_hour")


def _window(ask, where: list[dict], sessions: int | None) -> dict | None:
    g = (ask(metrics=list(FLOW), where=where) or [{}])[0]
    e = (ask(metrics=["gold_moves", "gold_changes", "gold_first_t", "gold_last_t", "gold_unpriced_spends"],
             where=where) or [{}])[0]
    if not e.get("gold_moves"):
        return None

    def n(v):
        return None if v is None else round(v)

    return {"net_copper": n(g.get("gold_moved_copper")), "spent_copper": n(g.get("gold_spent_copper")),
            "income_copper": n(g.get("gold_income_copper")), "quest_copper": n(g.get("gold_quest_copper")),
            "unexplained_copper": n(g.get("unexplained_gold_delta")),
            "online_s": n(g.get("gold_move_online_s") or 0),
            "net_copper_per_hour": n(g.get("gold_per_online_hour")),
            "income_copper_per_hour": n(g.get("gold_income_per_online_hour")),
            "moves": n(e["gold_moves"]), "changes": n(e.get("gold_changes") or 0), "sessions": sessions,
            "unpriced_spends": n(e.get("gold_unpriced_spends") or 0),
            "from_t": e.get("gold_first_t"), "to_t": e.get("gold_last_t")}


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
