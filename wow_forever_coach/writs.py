"""Craftsman's Writs for the Merchant's Favor camp's standing, in one answer (sam-dumont/wow-mcp#708: "which writs to
reach
Friendly" took an agent ~40 calls and one price call per writ item).

Code computes, the model judges. Everything here is deterministic over:

- the writs (data/forever-reference.json `writs`, tools/forever_reference/export.py): each writ's quest, the item
  it asks and how many (forever-db's quest objectives), its turn-in NPC (forever-db's quest ender, else Polestar's
  Merchant's Favor guide) and its reputation where Polestar's guide gives it (Forever's quest pages), else the
  rules' range by rank (favor-rules.json `rep_per_writ`: a writ's rank isn't in the client's or ForeverDB's data);
- where each turn-in NPC stands (route-reference.json `places.npc`, tools/route_reference/export.mjs) and the
  continent of its zone (forever-reference `ui_continents`, the client's UiMap);
- the character's house (its newest scan), bags, bank, recipes and quest log.

Since the 2026-12-08 hotfix each writ is a one-time quest (before: once every 12 hours; favor-rules.json keeps both,
dated): a writ the character completed is left out, the standing costs gold (the writ and its item) and travel (each
writ turns in at its own NPC), never days. Polestar's per-writ reputation is from before the change: it names the
writ's rank, and the rank's reputation now is the rule's. The one-time quests You're Hired! and Special Deliveries
(favor.writ_chain) come first when the character qualifies. Travel is said as zones and continents, never as a
time: nothing measures it.
"""
from __future__ import annotations

import math

from wow_forever_coach import craftdata, favor, forever, questplaces, route
from wow_forever_coach.money import price_text

# One account of where the reputation comes from, the order the plan's steps take it in (the eval of 2026-12-09:
# "paid with writs" here while the plan's first step gave the first crate's 2,000).
MODEL = ("Reputation, in order: the first Waylaid Crate, You're Hired!, Special Deliveries, then Craftsman's Writs "
         "(all one-time); Merchant's Favor is each pattern's price, paid with Waylaid Crates.")


def table() -> dict[int, dict]:
    """quest id -> {quest, writ, item, count, ends, rep} for every writ that names its item."""
    out = {}
    for q, row in ((forever.data() or {}).get("writs") or {}).items():
        writ, asks, ends, rep = row
        item, count = asks[0]
        out[int(q)] = {"quest": int(q), "writ": int(writ), "item": int(item), "count": count,
                       "count_known": count is not None, "ends": list(ends), "rep": rep}
    return out


def turn_in(npc: int | None) -> dict | None:
    """{npc_id, name, zone, x, y, continent} of a turn-in NPC; zone None when no source places it."""
    if npc is None:
        return None
    places = route.reference().places if route.reference().available else {}
    p = (places.get("npc") or {}).get(str(npc))
    out = {"npc_id": npc, "name": forever.npc_name(npc), "zone": None}
    if isinstance(p, list) and len(p) >= 3:
        out.update(zone=(places.get("zones") or {}).get(str(p[0])) or forever.ui_map(p[0]), x=p[1], y=p[2],
                   continent=forever.continent(p[0]))
    elif isinstance(p, dict) and p.get("instance"):
        out["inside"] = (forever.area(forever.area_of_map(p["instance"])) or {}).get("name") or "an instance"
    elif (q := questplaces.npc_place(npc)) and len(q) >= 3:
        # A turn-in the route reference doesn't place (forever-db added it after Polestar's bundle): where
        # forever-db's own release puts it (wow_forever_coach.questplaces).
        out.update(zone=forever.ui_map(q[0]), x=q[1], y=q[2], continent=forever.continent(q[0]))
    return out


def _makers(item: int) -> list[tuple[int, int, dict]]:
    """(line, spell, recipe) of each craft that makes the item."""
    return [(r["p"], int(sp), r) for sp, r in (craftdata.reference().get("recipes") or {}).items()
            if r.get("i") == item and r.get("p") in craftdata.NAMES]


def item_cost(item: int, count: int, who: craftdata.Who) -> dict:
    """The cheapest way to the item the writ asks: held (bags and bank), else the cheaper of the house's price
    (or a vendor's) and crafting it with a recipe the character knows, its materials at the house's prices."""
    held = sum(who.minimum(k, item) for k in ("bags", "bank"))
    if held >= count:
        return {"copper": 0, "via": "held", "held": held}
    need = count - held
    ways = []
    if (u := craftdata.unit_price(item, who)):
        ways.append({"copper": u["copper"] * need, "via": u["from"]})
    for line, spell, r in _makers(item):
        if not who.knows(line, spell):
            continue
        costs = [(craftdata.unit_price(i, who) or {}).get("copper") for i, _n in r.get("r") or []]
        if costs and None not in costs:
            each = sum(c * n for c, (_i, n) in zip(costs, r["r"], strict=True)) / (r.get("n") or 1)
            ways.append({"copper": math.ceil(each * need), "via": "craft", "spell_id": spell,
                         "recipe": craftdata.NAMES[line]})
    if not ways:
        return {"copper": None, "via": None, **({"held": held} if held else {})}
    best = min(ways, key=lambda w: w["copper"])
    return {**best, **({"held": held} if held else {})}


def measured(who: craftdata.Who) -> dict[int, int]:
    """quest id -> the reputation the character's own hand-in of that writ gave its camp: the Recorder's
    `turnin` joined to the camp's `rep` reading at the same time (wow_forever_coach.gear.dungeons.turn_in_gains,
    who.turn_in_rep); the newest when handed in more than once. The measured value favor-rules.json says
    overrides the amounts."""
    c = favor.camp(who.side)
    if not c:
        return {}
    got = (who.turn_in_rep or {}).get(int(c["id"])) or (who.turn_in_rep or {}).get(str(c["id"])) or {}
    return {int(q): int(r) for q, r in got.get("gains") or [] if q is not None and r}


def _rep(w: dict, mine: dict[int, int] | None = None) -> dict:
    r = favor.rules().get("rep_per_writ") or {}
    ranks = {k: v for k, v in (r.get("by_rank") or {}).items() if v}
    if (mine or {}).get(w["quest"]):
        return {"rep": mine[w["quest"]], "rep_from": "measured: your own hand-in (Recorder turnin + rep)"}
    if w["rep"]:
        rank = favor.writ_rank_of(w["rep"])
        if rank and ranks.get(rank) and ranks[rank] != w["rep"]:
            # Polestar's value predates the change: it names the rank, the rule gives the rank's reputation now.
            return {"rep": ranks[rank], "rank": rank,
                    "rep_from": f"rules: {rank} (Polestar's guide gave {w['rep']}, before "
                                f"{(favor.rules().get('rep_per_writ') or {}).get('since')})"}
        return {"rep": w["rep"], "rep_from": "Polestar's Merchant's Favor guide (Forever's quest pages)"}
    if not ranks:
        return {"rep": None, "rep_range": None}
    return {"rep": None, "rep_range": [min(ranks.values()), max(ranks.values())],
            "rep_from": "rules: by rank, a writ's rank isn't in the data"}


def _profession(item: int, who: craftdata.Who) -> dict:
    makers = _makers(item)
    if not makers:
        return {"profession": None}
    line, spell, _r = next(((ln, sp, r) for ln, sp, r in makers if who.knows(ln, sp)), makers[0])
    return {"profession": craftdata.NAMES[line], "recipe_known": who.knows(line, spell)}


def rows(who: craftdata.Who, log: set[int] | frozenset = frozenset()) -> list[dict]:
    """Every writ on the house's newest scan, in the bags or bank, or in the quest log, each with what it asks,
    its profession, reputation, the writ's price, the item's cheapest cost, the total and the gold per rep. A
    writ the character completed is left out while writs are one-time quests (favor-rules.json `once`)."""
    out = []
    mine = measured(who)
    gone, again = favor.writs_done(who)
    gone = gone or set()
    for w in table().values():
        if w["quest"] in gone:
            continue
        price = craftdata.ah_price(w["writ"], who)
        in_bags = who.has(w["writ"])
        in_log = w["quest"] in log
        if not (price or in_bags or in_log):
            continue
        n = w["count"] or 1
        cost = item_cost(w["item"], n, who)
        writ_c = 0 if (in_bags or in_log) else int(price["price_copper"])
        total = writ_c + cost["copper"] if cost["copper"] is not None else None
        rep = _rep(w, mine)
        row = {"writ": forever.item_name(w["writ"]) or craftdata.name(w["writ"]), "writ_item_id": w["writ"],
               "quest_id": w["quest"], "item": craftdata.name(w["item"]), "item_id": w["item"], "count": n,
               **({} if w["count_known"] else {"count_why": "forever-db gives no count: 1 assumed"}),
               **_profession(w["item"], who), **rep,
               "writ_copper": None if (in_bags or in_log) else writ_c,
               **({"writ_listed": craftdata.listed_of(w["writ"], who)} if price else {}),
               "item_copper": cost["copper"], "item_via": cost["via"],
               **({k: cost[k] for k in ("spell_id", "held") if k in cost}),
               "total_copper": total,
               "turn_in": next((t for t in map(turn_in, w["ends"]) if t), None)}
        if w["quest"] in again:
            row["may_be_again"] = (f"done before {favor.writ_once_since()} or with no dated hand-in: "
                                   "may be available again")
        if in_bags:
            row["have"] = "in your bags or bank"
        if in_log:
            row["have"] = "in your quest log"
        if total is not None:
            if rep["rep"]:
                row["copper_per_rep"] = round(total / rep["rep"])
            elif rep.get("rep_range"):
                lo, hi = rep["rep_range"]
                row["copper_per_rep_range"] = [round(total / hi), round(total / lo)]
        out.append(row)
    return sorted(out, key=_sort_key)


def _sort_key(r: dict) -> tuple:
    """Held writs first, then gold per rep (the range's high end when the rank isn't known: never flattering),
    then the total; unpriced last."""
    per = r.get("copper_per_rep") or (r.get("copper_per_rep_range") or [None, None])[1]
    return (not r.get("have"), per is None, per or 0, r.get("total_copper") or 0, r["writ"])


def _rep_of(r: dict) -> int | None:
    return r["rep"] or (r.get("rep_range") or [None])[0]


def _stops(take: list[dict]) -> list[dict]:
    """The turn-ins grouped by continent, then zone, in the order of the most writs first."""
    by: dict[tuple, list[dict]] = {}
    for r in take:
        t = r.get("turn_in") or {}
        by.setdefault((t.get("continent") or "not placed", t.get("zone") or t.get("inside") or "not in our data"),
                      []).append(r)
    conts: dict[str, int] = {}
    for (c, _z), rs in by.items():
        conts[c] = conts.get(c, 0) + len(rs)
    out = []
    for (c, z), rs in sorted(by.items(), key=lambda kv: (-conts[kv[0][0]], kv[0][0], -len(kv[1]), kv[0][1])):
        out.append({"continent": c, "zone": z, "writs": len(rs), "quests": [r["quest_id"] for r in rs],
                    "npcs": sorted({(r.get("turn_in") or {}).get("name") or "?" for r in rs})})
    return out


def _travel_words(stops: list[dict]) -> str:
    conts = list(dict.fromkeys(s["continent"] for s in stops))
    zones = [s["zone"] for s in stops]
    return (f"{len(zones)} zone{'s' if len(zones) != 1 else ''} on {len(conts)} continent"
            f"{'s' if len(conts) != 1 else ''}: " + "; ".join(
                f"{c}: " + ", ".join(f"{s['zone']} ({s['writs']})" for s in stops if s["continent"] == c)
                for c in conts))


def _pick(rs: list[dict], rep: int) -> dict | None:
    """The cheapest writs per rep until the reputation is covered (each writ once: a different writ each)."""
    take, got, gold = [], 0, 0
    for r in rs:
        if got >= rep:
            break
        if r["total_copper"] is None or not _rep_of(r):
            continue
        take.append(r)
        got += _rep_of(r)
        gold += r["total_copper"]
    if not take:
        return None
    stops = _stops(take)
    return {"writs": len(take), "rep_at_least": got, "copper": gold, "gold": price_text(gold),
            "short_rep": max(0, rep - got), "stops": stops, "travel": _travel_words(stops),
            "order": [f"{r['writ']} → {(r.get('turn_in') or {}).get('name') or 'turn-in not in our data'}"
                      + (f", {(r.get('turn_in') or {}).get('zone')}" if (r.get("turn_in") or {}).get("zone") else "")
                      for s in stops for r in take if r["quest_id"] in s["quests"]]}


def _to_go(who: craftdata.Who) -> dict | None:
    """The reputation from now to the next standing (Friendly, then Honored, then Revered)."""
    c = favor.camp(who.side)
    if not c:
        return None
    have = (who.reps or {}).get(c["id"]) or (who.reps or {}).get(str(c["id"]))
    if have:
        reaction, points = have
        now = int(points) if points is not None else (favor.floor(reaction) or 0)
    else:
        now = 0
    for name in ("Friendly", "Honored", "Revered", "Exalted"):
        at = favor.floor(favor.REACTION[name])
        if at is not None and at > now:
            return {"camp": c["name"], "faction_id": c["id"], "next_standing": name, "rep_now": now,
                    "rep_to_go": at - now, **({} if have else {"rep_why": "standing not recorded: counted from 0"})}
    return None


def view(who: craftdata.Who, log: set[int] | frozenset = frozenset(), *, offset: int = 0, limit: int = 40) -> dict:
    """The writs answer: the model line first, the writs on sale sorted, what is already held or in the log,
    the reputation to the next standing and the cheapest writ set that covers it, grouped by turn-in continent
    and zone, set against the cheapest set that stays on one continent."""
    rs = rows(who, log)
    goal = _to_go(who)
    out: dict = {"model": MODEL}
    chain = favor.writ_chain(who)
    if chain:
        # First: the one-time quests pay more than a dozen writs (3,000 and 4,000 rep).
        out["quest_chain"] = chain
    gone, again = favor.writs_done(who)
    if gone is not None and favor.writ_once():
        out["writs_done"] = len(set(table()) & gone)
        if again & set(table()):
            out["writs_may_be_again"] = len(again & set(table()))
    if goal:
        out["standing"] = goal
        ready = [r for r in rs if r.get("have")]
        spend = [r for r in rs if not r.get("have")]
        rep = goal["rep_to_go"] - sum(_rep_of(r) or 0 for r in ready) - favor.chain_rep(chain)
        best = _pick(spend, rep) if rep > 0 else None
        out["held_writs"] = [{"writ": r["writ"], "have": r["have"], "turn_in": r["turn_in"],
                              "rep": r["rep"], **({"rep_range": r["rep_range"]} if r.get("rep_range") else {}),
                              "item": r["item"], "item_via": r["item_via"], "item_copper": r["item_copper"]}
                             for r in ready]
        if best:
            out["cheapest_set"] = best
            # The same reputation on one continent: the cheapest set may cross the world for a few silver.
            conts = {(r.get("turn_in") or {}).get("continent") for r in spend} - {None}
            one = [s for c in sorted(conts) if (s := _pick([r for r in spend if (r.get("turn_in") or {})
                                                            .get("continent") == c], rep)) and not s["short_rep"]]
            if one and len({s["continent"] for s in best["stops"]}) > 1:
                o = min(one, key=lambda s: s["copper"])
                out["one_continent_set"] = {**o, "extra_copper": o["copper"] - best["copper"],
                                            "extra_gold": price_text(max(0, o["copper"] - best["copper"]))}
        elif rep > 0:
            out["cheapest_set_why"] = ("no writ with its item priced on your house's scan" if who.prices
                                       else "no auction house scan: scan with Auctionator")
    page = rs[offset:offset + limit]
    out.update({"writs": page, "total": len(rs), "offset": offset,
                "next_offset": offset + limit if offset + limit < len(rs) else None,
                "rule": f"{favor.writ_rule_words()} (favor-rules.json rep_per_writ); travel is zones and "
                        "continents, not timed",
                "source": "writs: forever-db quest objectives and enders, Polestar's Merchant's Favor guide (rep); "
                          "places: route-reference places.npc; prices: your house's newest scan"})
    if not who.prices:
        out["prices_why"] = "no auction house scan: scan with Auctionator (the writs on sale come from it)"
    return out
