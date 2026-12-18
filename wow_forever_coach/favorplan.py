"""The Favor gear plan: which Merchant's Favor patterns to buy for gear, in what order, and how to earn the Favor
and the standing they ask, from the character's own data (owner, 2026-12-08: "I can craft a lot of BiS using the
merchant favor so I'll def need a guide for that"; "getting to 120 using gold from stuff bought in the AH is def
going to be a plan").

Code computes, the model judges: everything here is deterministic over the gear advice's upgrades
(wow_forever_coach.gear,
every upgrade before the per-slot cap), the camp's offers and rules (wow_forever_coach.favor, favor-rules.json) and the
character's bags, bank and auction house scans (wow_forever_coach.craftdata.Who).

1. Picks: per slot the biggest gain an unlearned Favor pattern makes that the character can craft at its skill and
   wear now. One pattern a slot; a main hand and its off hand are one setup (the advice's gain for either is the
   setup's), two finger or trinket slots one slot each name.
2. Order: by the standing each pattern asks (the milestones), then gain per Favor. A price tier that asks either of
   two standings is planned at the lower one, said "the vendor shows which".
3. Earning: the standing from the first Waylaid Crate (once), You're Hired! and Special Deliveries (once, since
   2026-12-08) and Craftsman's Writs (one-time quests since 2026-12-08, before once every 12 hours,
   different writs the same day: a count of writs and their gold, never days; a measured hand-in overrides the
   rule); the Favor from the first crate, crates filled from what is held, then crates filled
   from materials bought on the auction house, cheapest per Favor first, never more units than the newest scan
   listed (the house's depth: the price of the one cheap stack is not the price of a hundred). Set against the free
   way (the held materials and the materials gathered by hand, whose time nothing measures).
4. Each craft's materials: held first (shared across the plan, the crafts before the crates), the rest priced,
   a missing price named.
"""
from __future__ import annotations

import math

from wow_forever_coach import craftdata, crafting, favor, writs
from wow_forever_coach.money import price_text

WEAPONS = "Weapons"
HANDS = {16, 17}
STEP_LIMIT = 12  # steps in words: the page and the tools show these, the counts cover the rest


def _slot_key(u: dict) -> str:
    return WEAPONS if u.get("slot") in HANDS else (u.get("slot_name") or str(u.get("slot")))


def _favor_patterns(spell: int, who: craftdata.Who) -> list[tuple[int, int, int | None]]:
    """(pattern item, Favor, skill) of each Favor pattern that teaches the spell, not held."""
    ref = craftdata.reference()
    out = []
    for p in ref.get("_teaches", {}).get(int(spell), []):
        price = favor.price_of(p, who.side)
        if price is not None and not who.has(p):
            out.append((int(p), price, (ref.get("patterns") or {}).get(str(p), [None, None])[1]))
    return out


def picks(upgrades: list[dict], who: craftdata.Who) -> tuple[list[dict], int]:
    """The best Favor-bought upgrade per slot and how many other Favor upgrades lost to it. A slot where a
    recipe the character knows, or a pattern it holds, makes an upgrade as good gets no pick: the plan never buys
    a pattern a known or held one beats (2026-12-10: Gilded Waistcord planned while Black Waistcord was known
    and worn). The worn item is the gains' own baseline (an upgrade's gain is over it)."""
    best: dict[str, dict] = {}
    covered: dict[str, float] = {}  # per slot, the biggest gain a known recipe or a held pattern already makes
    seen = 0
    for u in upgrades:
        if not u.get("now", True) or u.get("late") or (u.get("gain") or 0) <= 0:
            continue
        for s in u.get("sources") or []:
            line = craftdata.line_of(s.get("profession")) if s.get("kind") == "craft" else None
            spell = s.get("spell_id") or s.get("spell")
            rank = who.ranks.get(line) if line else None
            if rank is None or not spell:
                continue
            ref = craftdata.reference()
            if who.knows(line, spell) or any(who.has(int(p)) for p in ref.get("_teaches", {}).get(int(spell), [])):
                k = _slot_key(u)
                covered[k] = max(covered.get(k, 0), u["gain"])
                continue
            for p, price, skill in _favor_patterns(int(spell), who):
                if skill is not None and skill > rank:
                    continue
                seen += 1
                row = {"slot": _slot_key(u), "item_id": u["item_id"], "item": u.get("name"),
                       "gain": u.get("gain"), "pattern_item_id": p, "pattern": craftdata.name(p), "favor": price,
                       "skill": skill, "profession": craftdata.NAMES[line], "spell_id": int(spell)}
                mate = u.get("with") or {}
                if mate.get("kind") == "get":
                    row["with"] = mate.get("name")
                k = row["slot"]
                if k not in best or (row["gain"], -row["favor"]) > (best[k]["gain"], -best[k]["favor"]):
                    best[k] = row
    # One pattern serves one slot: the same pattern picked for two (finger 1 and 2) is bought once.
    out, taken = [], set()
    for r in sorted(best.values(), key=lambda r: -r["gain"]):
        if covered.get(r["slot"], 0) >= r["gain"]:
            continue
        if r["pattern_item_id"] not in taken:
            taken.add(r["pattern_item_id"])
            out.append(r)
    return out, seen - len(out)


def _milestone(p: dict, who: craftdata.Who) -> None:
    g = favor.gate(p["pattern_item_id"], who.side) or {}
    if g.get("either"):
        p["standing"] = min(g["either"], key=lambda s: favor.REACTION[s])
        p["standing_words"] = f"{' or '.join(g['either'])} (the vendor shows which)"
    elif g.get("standing"):
        p["standing"] = g["standing"]
        p["standing_words"] = g["standing"] + (" (from its price tier)" if g.get("source") == favor.TIER_SOURCE_NAME
                                               else "")
    else:
        p["standing"], p["standing_words"] = None, favor.UNKNOWN
    v = (craftdata.reference().get("_favor") or {}).get((p["pattern_item_id"], who.side)) or {}
    if v.get("npc"):
        p["vendor"] = v["npc"] + (f", {v['area']}" if v.get("area") else "")


def _materials(p: dict, who: craftdata.Who, led: crafting.Ledger) -> None:
    """The craft's materials against what is held (the plan's ledger: an earlier craft's stacks are taken)."""
    r = craftdata.recipe(p["spell_id"]) or {}
    rows = [led.row(i, n, reserved=led.need.get(i, 0)) for i, n in r.get("r") or []]
    for i, n in r.get("r") or []:
        led.add(i, n)
    s = crafting.mats_summary(rows, who)
    p["materials"] = [{"item_id": x["item_id"], "item": x["name"], "need": x["need"],
                       "held": x["need"] - x["buy_up_to"], "buy": x["buy_up_to"], "cost_copper": x["budget_copper"]}
                      for x in rows]
    p["materials_copper"] = s["cost_copper"]
    p["unpriced"] = s["unpriced"] + ([] if r.get("r") else ["recipe materials"])


def _rep_from(who: craftdata.Who, camp_id: int) -> tuple[int, bool]:
    """Points from the start of Neutral now, and whether that was recorded (else 0, the owner's start)."""
    have = (who.reps or {}).get(camp_id) or (who.reps or {}).get(str(camp_id))
    if not have:
        return 0, who.reps is not None
    reaction, points = have
    if points is not None:
        return int(points), True
    return favor.floor(reaction) or 0, True


def _crate_rows() -> list[dict]:
    out = []
    for c in (favor.doc().get("crates") or {}).get("items") or []:
        f = favor.crate_favor(c["item"])["favor"]
        if f:
            out.append({"item": c["item"], "name": craftdata.name(c["item"]), "favor": f, "bundles": c["bundles"]})
    return out


def _held_fills(who: craftdata.Who, led: crafting.Ledger) -> list[dict]:
    """Crates the bags and bank fill now, biggest Favor first, the stacks the crafts need left out."""
    left: dict[int, int] = {}
    out = []
    for c in sorted(_crate_rows(), key=lambda c: -c["favor"]):
        crate = favor.empty_crate(c["item"], who)
        boxes = crate["held"]
        for item, n in c["bundles"]:
            have = left.setdefault(int(item), led.held_left(int(item)))
            k = have // n
            if k:
                left[int(item)] = have - k * n
                # Each fill goes into an empty crate: the held ones first, the rest bought at the house's price
                # (None: none listed, loot them).
                in_held = min(boxes, k)
                boxes -= in_held
                buy = k - in_held
                out.append({"crate": c["name"], "crate_item": c["item"], "count": k, "favor": k * c["favor"],
                            "material": craftdata.name(item), "material_item": int(item), "per_crate": n,
                            "crates_held": in_held, "crates_to_buy": buy, "crate_each": crate["copper"],
                            "crate_copper": _boxes(buy, crate["copper"])})
    return out


def _boxes(n: int, each: int | None) -> int | None:
    """n empty crates at the house's price: 0 for none, None when they must be looted (no price)."""
    return 0 if not n else None if each is None else n * each


def _buy_route(want: int, who: craftdata.Who, used: dict[int, int], crates: int | None = None) -> dict:
    """The cheapest crates per Favor bought on the auction house until `want` Favor (or `crates` crates): never
    more units than the newest scan listed, less what `used` already took; an item with no listed count is bought
    at its price and said so."""
    crates_left = crates
    crates = _crate_rows()
    fills: dict[tuple, dict] = {}
    got, gold, depth_unknown = 0, 0, set()

    boxes = {c["item"]: favor.empty_crate(c["item"], who) for c in crates}

    def box_cost(c):
        """The next empty crate: a held one left (0), else one more at the house's price within its listings;
        None when neither (a crate to loot)."""
        b = boxes[c["item"]]
        took = used.get(-c["item"], 0)
        if took < b["held"]:
            return 0
        if b["copper"] is None or b["listed"] is not None and b["listed"] - (took - b["held"]) < 1:
            return None
        return b["copper"]

    def option(c):
        box = box_cost(c)
        if box is None:
            return None
        best = None
        for item, n in c["bundles"]:
            u = craftdata.unit_price(int(item), who)
            if not u:
                continue
            if u["from"] == "ah":
                listed = craftdata.listed_of(int(item), who)
                if listed is None:
                    depth = None
                elif listed - used.get(int(item), 0) < n:
                    continue
                else:
                    depth = listed
            else:
                depth = None
            cost = u["copper"] * n + box
            if best is None or cost < best["copper"]:
                best = {"item": int(item), "n": n, "copper": cost, "unit": u["copper"], "from": u["from"],
                        "listed": depth, "box": box}
        return best

    while got < want if crates_left is None else crates_left > 0:
        if crates_left is not None:
            crates_left -= 1
        opts = [(o["copper"] / c["favor"], c, o) for c in crates if (o := option(c))]
        if not opts:
            break
        _, c, o = min(opts, key=lambda x: (x[0], -x[1]["favor"]))
        used[o["item"]] = used.get(o["item"], 0) + o["n"]
        used[-c["item"]] = used.get(-c["item"], 0) + 1  # the empty crates taken, keyed apart from materials
        f = fills.setdefault((c["item"], o["item"]), {"crate": c["name"], "crate_item": c["item"], "count": 0,
                                                      "favor": 0, "material": craftdata.name(o["item"]),
                                                      "material_item": o["item"], "buy": 0, "copper": 0,
                                                      "crate_copper": 0, "crates_bought": 0,
                                                      "listed": o["listed"], "price_from": o["from"]})
        f["count"] += 1
        f["crate_copper"] += o["box"]
        f["crates_bought"] += 1 if o["box"] else 0
        f["favor"] += c["favor"]
        f["buy"] += o["n"]
        f["copper"] += o["copper"]
        if o["from"] == "ah" and o["listed"] is None:
            depth_unknown.add(craftdata.name(o["item"]))
        got += c["favor"]
        gold += o["copper"]
    rows = sorted(fills.values(), key=lambda f: f["copper"] / f["favor"])
    for f in rows:
        f["copper_per_favor"] = round(f["copper"] / f["favor"])
    out = {"fills": rows, "favor": got, "copper": gold, "crates": sum(f["count"] for f in rows),
           "short_favor": max(0, want - got)}
    if out["short_favor"]:
        out["short_why"] = ("no more empty crates and crate materials priced on your auction house within what "
                            "its newest scan listed (a crate not listed is looted)" if who.prices
                            else "no auction house scan: scan with Auctionator")
    if depth_unknown:
        out["depth_unknown"] = sorted(depth_unknown)
    return out


def crate_note() -> str:
    """Where the empty crates come from (favor.json's turn-ins: the client's quest text and Blizzard's notes)."""
    dd = (favor.doc().get("turn_ins") or {}).get("dungeon_drops") or {}
    return ("empty Waylaid Crates: looted" + (f" (dungeons too since {dd['since']})" if dd.get("since") else "")
            + " or bought on the house, priced in")


def crate_options(who: craftdata.Who, limit: int = 5) -> list[dict]:
    """Gold per Favor of each crate, its cheapest bundle bought at the house's prices, and how many crates the
    newest scan's listings fill (None: no listed count)."""
    out = []
    for c in _crate_rows():
        crate = favor.empty_crate(c["item"], who)
        box = 0 if crate["held"] else crate["copper"]
        if box is None:
            continue  # looted only: not a crate gold buys
        best = None
        for item, n in c["bundles"]:
            u = craftdata.unit_price(int(item), who)
            if not u:
                continue
            listed = craftdata.listed_of(int(item), who) if u["from"] == "ah" else None
            if listed is not None and listed < n:
                continue
            row = {"crate": c["name"], "favor": c["favor"], "material": craftdata.name(item), "per_crate": n,
                   "copper": u["copper"] * n + box, "fill_copper": u["copper"] * n, "crate_copper": box,
                   "crate_held": crate["held"], "copper_per_favor": round((u["copper"] * n + box) / c["favor"]),
                   "crates_listed": listed // n if listed is not None else None}
            if best is None or row["copper"] < best["copper"]:
                best = row
        if best:
            out.append(best)
    return sorted(out, key=lambda r: r["copper_per_favor"])[:limit]


def writ_offers(who: craftdata.Who, rows: list[dict] | None = None) -> list[dict]:
    """The writs the character's house lists, each with the item it asks (forever-db's quest objectives,
    wow_forever_coach.writs), cheapest first: the writ's auction price plus the item's cheapest cost (held, vendor,
    auction or a known recipe). A writ whose item has no price is left out."""
    out = []
    for r in writs.rows(who) if rows is None else rows:
        if r.get("writ_copper") is not None and r.get("total_copper") is not None:
            out.append({"writ": r["writ"], "writ_item": r["writ_item_id"], "item": r["item"],
                        "item_id": r["item_id"], "copper": r["total_copper"],
                        "turn_in": (r.get("turn_in") or {}).get("zone"),
                        **({"rep": r["rep"]} if r.get("rep") else {}),
                        **({"may_be_again": True} if r.get("may_be_again") else {})})
    return sorted(out, key=lambda r: r["copper"])


def held_writs(rows: list[dict]) -> list[dict]:
    """The writs already in the bags, bank or quest log: hand them in first, each where it turns in."""
    return [{"writ": r["writ"], "writ_item": r["writ_item_id"], "item": r["item"], "item_id": r["item_id"],
             "count": r["count"], "have": r["have"], "item_copper": r.get("item_copper"),
             "turn_in": (r.get("turn_in") or {}).get("zone"), "npc": (r.get("turn_in") or {}).get("name"),
             **({"rep": r["rep"]} if r.get("rep") else {"rep_range": r.get("rep_range")})}
            for r in rows if r.get("have")]


def _writs(rep: int, who: craftdata.Who, camp_id: int) -> dict | None:
    """The writs the reputation left asks: the one-time quests the character qualifies for first (You're Hired!,
    Special Deliveries: favor.writ_chain), then a count of writs (one-time quests since 2026-12-08: no days),
    what the cheapest that many cost on the house (writ + item), and the travel nothing measures (each writ turns
    in at its own NPC)."""
    if rep <= 0:
        return None
    chain = favor.writ_chain(who)
    by_chain = min(rep, favor.chain_rep(chain))
    rep_all, rep = rep, rep - by_chain
    r = favor.rules().get("rep_per_writ") or {}
    mine = (who.turn_in_rep or {}).get(int(camp_id))
    if mine and mine.get("median"):
        per = int(mine["median"])
        out = {"rep": rep, "count": math.ceil(rep / per), "per_writ": per, "source": "measured", "n": mine.get("n")}
    else:
        ranks = {k: v for k, v in (r.get("by_rank") or {}).items() if v}
        if not ranks:
            return {"rep": rep, "count": None, "why": "reputation per writ not known"}
        hi, lo = max(ranks.values()), min(ranks.values())
        # A writ's rank isn't in the data: the count runs from all the best rank's to all the lowest's.
        out = {"rep": rep, "count": math.ceil(rep / lo), "count_min": math.ceil(rep / hi), "by_rank": ranks,
               "rank_why": f"{lo}-{hi} rep each by rank; a writ's rank isn't in the data", "source": "rule",
               "checked": r.get("checked")}
    out["daily_cap"] = r.get("daily_cap")
    out["once"] = bool(r.get("once"))
    if chain:
        out["chain"] = chain
        out["chain_rep"] = by_chain
        out["rep"] = rep_all
        out["writs_rep"] = rep
    out["travel_why"] = "each writ turns in at its own NPC: travel not counted"
    rows = writs.rows(who)
    held = held_writs(rows)
    if held:
        out["held"] = held
    offers = writ_offers(who, rows)
    take = offers[:out["count"]]
    if take:
        out["ah"] = {"writs": len(take), "copper": sum(o["copper"] for o in take),
                     "short": out["count"] - len(take), "cheapest": take[:3]}
    else:
        out["ah_why"] = "no writ with its item priced on your house's scan"
    return out


def plan(upgrades: list[dict], who: craftdata.Who) -> dict | None:
    """The Favor gear plan, None when no Favor pattern makes an upgrade the character can craft and wear now."""
    c = favor.camp(who.side)
    if not c or not upgrades:
        return None
    chosen, others = picks(upgrades, who)
    if not chosen:
        return None
    for p in chosen:
        _milestone(p, who)
    chosen.sort(key=lambda p: (favor.REACTION.get(p["standing"] or "Honored", 6), -p["gain"] / p["favor"]))
    led = crafting.Ledger(who)
    cum = 0
    for p in chosen:
        _materials(p, who, led)
        cum += p["favor"]
        p["favor_cumulative"] = cum
        p["gain_per_favor"] = round(p["gain"] / p["favor"], 3)
    total = cum
    # The Favor the character holds (currency 3402: Altoholic's or Syndicator's, shipper favor_held) comes off
    # what the patterns cost before any crate is planned; None when no addon recorded it.
    favor_held = who.favor_held
    to_earn = max(0, total - (favor_held or 0))
    top = max((favor.REACTION[p["standing"]] for p in chosen if p["standing"]), default=None)
    have, recorded = _rep_from(who, c["id"])
    milestones = []
    for name in ("Friendly", "Honored"):
        r = favor.REACTION[name]
        if top and r <= top:
            at = favor.floor(r)
            milestones.append({"standing": name, "rep_at": at, "favor_at": max(
                (p["favor_cumulative"] for p in chosen if favor.REACTION.get(p["standing"] or "", 0) <= r),
                default=0)})
    need_rep = max(0, (milestones[-1]["rep_at"] or 0) - have) if milestones else 0
    rules = favor.rules()
    first = rules.get("first_crate") or {}
    # The Shipping Label handed in is the first crate's (favor.first_crate_done); without quest data, a standing
    # past its reputation.
    label = favor.first_crate_done(who)
    first_done = label if label is not None else have >= (first.get("rep") or 0) and have > 0
    first_rep = 0 if first_done else min(need_rep, first.get("rep") or 0)
    first_favor = 0 if first_done else (first.get("favor") or 0)
    writs = _writs(need_rep - first_rep, who, c["id"])
    # A pattern whose tier asks Friendly or Honored, planned at Friendly: the writs Honored would add (owner,
    # 2026-12-08: "+N if the staff needs Honored").
    if_honored = None
    maybe = [x for x in chosen if x["standing"] != "Honored" and "Honored" in (x["standing_words"] or "")]
    if maybe and milestones and milestones[-1]["standing"] != "Honored":
        to_h = max(0, (favor.floor(favor.REACTION["Honored"]) or 0) - have)
        wh = _writs(to_h - (0 if first_done else min(to_h, first.get("rep") or 0)), who, c["id"])
        extra = _count(wh) - _count(writs) if _count(wh) is not None and _count(writs) is not None else None
        if extra:
            low = ((wh or {}).get("count_min") or 0) - ((writs or {}).get("count_min") or 0)
            if_honored = {"item": maybe[0]["item"], "extra_writs": extra,
                          **({"extra_writs_min": low} if 0 < low < extra else {})}
    # The Favor: the first crate, the held crates, then the bought ones.
    held = _held_fills(who, led)
    # The crafts' own purchases come out of the house's depth first.
    used: dict[int, int] = {}
    for p in chosen:
        for m in p["materials"]:
            used[m["item_id"]] = used.get(m["item_id"], 0) + (m["buy"] or 0)
    first_fill = None
    if not first_done:
        if held:
            h = held[0]
            box = 0
            if h["crates_held"]:
                h["crates_held"] -= 1
            elif h["crates_to_buy"]:
                h["crates_to_buy"] -= 1
                box = h["crate_each"]
                h["crate_copper"] = _boxes(h["crates_to_buy"], h["crate_each"])
            first_fill = {"material": h["material"], "per_crate": h["per_crate"], "copper": box or 0, "held": True,
                          **({"crate_copper": box} if box else {}), **({"crate_looted": True} if box is None else {})}
            h["count"] -= 1
            h["favor"] -= h["favor"] // (h["count"] + 1)
            held = [x for x in held if x["count"]]
        else:
            one = _buy_route(0, who, used, crates=1)
            if one["fills"]:
                f = one["fills"][0]
                first_fill = {"material": f["material"], "per_crate": f["buy"], "copper": f["copper"], "held": False}
    from_held = 0
    held_used = []
    for h in held:
        left = to_earn - first_favor - from_held
        if left <= 0:
            break
        each = h["favor"] // h["count"]
        k = min(h["count"], math.ceil(left / each))
        in_held = min(h["crates_held"], k)
        held_used.append({**h, "count": k, "favor": k * each, "crates_held": in_held, "crates_to_buy": k - in_held,
                          "crate_copper": _boxes(k - in_held, h["crate_each"])})
        from_held += k * each
    for h in held_used:  # the empty crates the held fills take (held first): the buy route has the rest
        used[-h["crate_item"]] = used.get(-h["crate_item"], 0) + min(h["count"], h["crates_held"] + h["crates_to_buy"])
    want = max(0, to_earn - first_favor - from_held)
    # Gold alone (owner, 2026-12-08: "getting to 120 using gold from stuff bought in the AH"): every crate after
    # the first bought, the held stacks kept; its own depth, apart from the plan's.
    everything = _buy_route(max(0, to_earn - first_favor), who, dict(used))
    buy = _buy_route(want, who, used)
    first_copper = (first_fill or {}).get("copper") or 0
    # The empty crates the held fills still need bought (favor.empty_crate): gold, though the materials are free.
    held_crates_copper = sum(h["crate_copper"] or 0 for h in held_used)
    gpf = favor.gold_per_favor(who)
    out = {"camp": c, "picks": chosen, "favor_total": total, "other_favor_upgrades": others,
           "standing_needed": milestones[-1]["standing"] if milestones else None, "milestones": milestones,
           "rep_now": have, "rep_recorded": recorded, "rep_to_go": need_rep,
           "favor_held": favor_held, "favor_to_earn": to_earn,
           "favor_held_why": (f"you hold {favor_held} Merchant's Favor: {to_earn} left to earn of the {total}"
                              if favor_held is not None else "Favor held isn't recorded: counted from 0"),
           "crate_note": crate_note(),
           "first_crate": {"rep": first_rep, "favor": first_favor, "done": first_done, "fill": first_fill,
                           **({"why_done": "Shipping Label handed in" if label else "your standing is past it"}
                              if first_done else {})},
           "writs": writs, "if_honored": if_honored, "held_crates": held_used,
           "routes": {"gold": {"copper": buy["copper"] + first_copper + held_crates_copper, "crates": buy["crates"],
                               "favor": buy["favor"], "held_crates_copper": held_crates_copper,
                               "fills": buy["fills"], "short_favor": buy["short_favor"],
                               **{k: buy[k] for k in ("short_why", "depth_unknown") if k in buy},
                               "crate_cap": "no daily cap on crates in the rules"},
                      "gold_only": {"copper": everything["copper"] + first_copper, "crates": everything["crates"],
                                    "favor": everything["favor"], "fills": everything["fills"],
                                    "short_favor": everything["short_favor"],
                                    **{k: everything[k] for k in ("short_why", "depth_unknown") if k in everything}},
                      "free": {"favor": first_favor + from_held, "gather_favor": want,
                               "gather_why": "the rest from materials you gather or loot: time not measured"}},
           "gold_per_favor": gpf, "crate_options": crate_options(who), "money_copper": who.money,
           "materials_copper": sum(p["materials_copper"] or 0 for p in chosen),
           "materials_unpriced": sorted({u for p in chosen for u in p["unpriced"]}),
           "source": "rules: data/kb/professions/favor-rules.json (dated guides); offers: ForeverDB; "
                     "prices and depth: your house's newest scan; gains: the gear advice"}
    out["writs_text"] = writs_text(out)
    out["steps"] = steps(out)
    return out


def no_price(names: list[str], most: int = 4) -> str:
    """'no price: A, B, C, D +3 more': a missing price is named, never only counted."""
    more = len(names) - most
    return "no price: " + ", ".join(names[:most]) + (f" +{more} more" if more > 0 else "")


def _g(copper) -> str:
    return "~" + price_text(copper) if copper is not None else "no price"


def _where(f: dict) -> str:
    return "vendor, " if f.get("price_from") == "vendor" else "auction house, "


def _count(w: dict | None) -> int | None:
    """Writs to the standing (the most, when a writ's rank isn't known); 0 when no reputation is left."""
    if not w or not w.get("rep"):
        return 0
    return w.get("count")


def writs_text(p: dict) -> str:
    """'4-6 writs to Friendly; Radiant Staff may need Honored: 20-34 more writs (175-300 rep each by rank; ...)':
    a count and its gold, never days (each writ a one-time quest since 2026-12-08)."""
    w = p.get("writs")
    if not w or not w.get("rep"):
        return f"{p['standing_needed']} reached"
    if w.get("writs_rep") == 0:
        return f"{' and '.join(q['quest'] for q in w.get('chain') or [] if q.get('qualifies'))} cover it"
    if w.get("count") is None:
        return "writs not known (no reputation per writ)"
    n = f"{w['count_min']}-{w['count']}" if w.get("count_min") and w["count_min"] != w["count"] else str(w["count"])
    head = f"{n} writs to {p['standing_needed']}"
    hon = p.get("if_honored")
    if hon and hon.get("extra_writs"):
        more = (f"{hon['extra_writs_min']}-{hon['extra_writs']}" if hon.get("extra_writs_min")
                else str(hon["extra_writs"]))
        head += f"; {hon['item']} may need Honored: {more} more writs"
    gold = w.get("ah")
    cost = ((f"cheapest {gold['writs']} on your auction house {_g(gold['copper'])} (writ + item)"
             + (f", {gold['short']} more not listed" if gold["short"] else "")) if gold else w.get("ah_why"))
    basis = (f"your measured {w['per_writ']} rep a writ" if w.get("source") == "measured" else w.get("rank_why"))
    return f"{head} ({'; '.join(filter(None, [basis, cost, w.get('travel_why')]))})"


def steps(p: dict) -> list[str]:
    """The plan as actions, in order."""
    out = []
    fc = p["first_crate"]
    if not fc["done"] and (fc["rep"] or fc["favor"]):
        f = fc.get("fill")
        how = ("from any crate" if not f else f"with {f['per_crate']} {f['material']} you hold"
               + (f" (empty crate {_g(f['crate_copper'])})" if f.get("crate_copper") else "") if f["held"]
               else f"with {f['per_crate']} {f['material']} bought ({_g(f['copper'])})")
        out.append(f"Fill your first Waylaid Crate {how} and hand it in: +{fc['rep']:,} rep, +{fc['favor']} Favor "
                   "(once)")
    for h in p["held_crates"]:
        box = ("" if not h.get("crates_to_buy") else
               f" (buy {h['crates_to_buy']} empty crate{'s' if h['crates_to_buy'] != 1 else ''}, "
               f"{_g(h['crate_copper'])})" if h.get("crate_copper") is not None else
               f" (loot {h['crates_to_buy']} empty crate{'s' if h['crates_to_buy'] != 1 else ''}: none on your house)")
        out.append(f"Fill {h['count']} {h['crate']} with {h['count'] * h['per_crate']} {h['material']} you hold"
                   f"{box}: +{h['favor']} Favor")
    for f in p["routes"]["gold"]["fills"]:
        box = (f" + {f['crates_bought']} empty crate{'s' if f['crates_bought'] != 1 else ''} "
               f"{_g(f['crate_copper'])}" if f.get("crates_bought") else "")
        out.append(f"Buy {f['buy']} {f['material']} ({_where(f)}{_g(f['copper'] - f.get('crate_copper', 0))}){box}, "
                   f"fill {f['count']} {f['crate']}, hand in: +{f['favor']} Favor")
    w = p.get("writs")
    for q in (w or {}).get("chain") or []:
        if q.get("needs_done") is None and q.get("writs_done") is None:
            continue  # no quest data: nothing to say about the character's place in it (the plan keeps the chain)
        if q.get("qualifies"):
            out.append(f"{q['quest']}: {q['asks']}, +{q['rep']:,} rep, +{q['favor']} Favor (once; {q['status']})")
        else:
            out.append(f"{q['quest']} (+{q['rep']:,} rep, +{q['favor']} Favor, once): {q['status']}")
    if w and w.get("rep") and (w.get("writs_rep") is None or w["writs_rep"] > 0):
        out.append(f"Craftsman's Writs: +{w.get('writs_rep', w['rep']):,} rep, {writs_text(p)}")
    for x in p["picks"]:
        mats = ("materials " + ", ".join(filter(None, [
            _g(x["materials_copper"]) if x["materials_copper"] else None,
            no_price(x["unpriced"]) if x["unpriced"] else None])) if x["materials_copper"]
            or x["unpriced"] else "materials held")
        out.append(f"At {x['standing_words']}: buy {x['pattern']} ({x['favor']} Favor"
                   + (f", {x['vendor']}" if x.get("vendor") else "") + f"), craft {x['item']} for {x['slot']}: "
                   f"+{x['gain']} ({mats})")
    return out[:STEP_LIMIT]


def route_words(r: dict) -> dict:
    """A crate route for a tool: its gold, its crates, what to buy (each line an action) and what falls short."""
    return {"copper": r["copper"], "gold": price_text(r["copper"]), "crates": r["crates"],
            "buy": [f"buy {f['buy']} {f['material']} ({_where(f)}{_g(f['copper'] - f.get('crate_copper', 0))})"
                    + (f" + {f['crates_bought']} crate{'s' if f['crates_bought'] != 1 else ''} "
                       f"{_g(f['crate_copper'])}" if f.get("crates_bought") else "")
                    + f": {f['count']} {f['crate']}, +{f['favor']} Favor" for f in r["fills"]],
            **({"short_favor": r["short_favor"]} if r["short_favor"] else {}),
            **{k: r[k] for k in ("short_why", "depth_unknown") if k in r}}


def brief(p: dict | None) -> dict | None:
    """The plan for a tool answer: the steps, the totals and the two routes, kept short."""
    if not p:
        return None
    gold = p["routes"]["gold"]
    w = p.get("writs") or {}
    # The model in one line, the gold of each part (sam-dumont/wow-mcp#708: a player read the numbers without it).
    ah = (w or {}).get("ah") or {}
    rep_part = (p["writs_text"].split(" (")[0]
                + (f", the cheapest {ah['writs']} listed ~{price_text(ah['copper'])}" if ah else "")
                if p.get("standing_needed") else "no standing needed")
    favor_part = (f"{p['favor_total']} Favor"
                  + (f" ({p['favor_held']} held, {p['favor_to_earn']} to earn)" if p.get("favor_held") else "")
                  + f" ~{price_text(gold['copper'])} in crates"
                  + (f" ({gold['short_favor']} short)" if gold.get("short_favor") else ""))
    out = {"model": f"{writs.MODEL} Here: {rep_part}; {favor_part}.",
           "steps": p["steps"], "favor_total": p["favor_total"], "standing_needed": p["standing_needed"],
           "rep_to_go": p["rep_to_go"], "camp": p["camp"]["name"],
           "picks": [{k: x.get(k) for k in ("slot", "item", "gain", "pattern", "favor", "standing_words",
                                            "materials_copper", "unpriced")} for x in p["picks"]],
           # Three ways to the same Favor; the standing is the writs' (writs_text), the same for each.
           "gold_only": route_words(p["routes"]["gold_only"]),
           # Nothing held to use: the same route twice says it once.
           "held_then_gold": (route_words(gold) if route_words(gold) != route_words(p["routes"]["gold_only"])
                              else "same as gold_only: nothing held fills a crate"),
           "free_route": {"favor": p["routes"]["free"]["favor"], "to_gather": p["routes"]["free"]["gather_favor"],
                          "why": p["routes"]["free"]["gather_why"]},
           "writs": p["writs_text"],
           "crate_options": [f"{c['crate']}: "
                             + ("crate held" if c["crate_held"] else f"crate {_g(c['crate_copper'])}")
                             + f" + {c['per_crate']} {c['material']} {_g(c['fill_copper'])}, "
                             f"{_g(c['copper_per_favor'])} per Favor"
                             + (f", listed for {c['crates_listed']} crate{'s' if c['crates_listed'] != 1 else ''}"
                                if c["crates_listed"] is not None else "")
                             for c in p["crate_options"]],
           "materials_copper": p["materials_copper"],
           **({"materials_unpriced": p["materials_unpriced"]} if p["materials_unpriced"] else {}),
           "favor_held": p["favor_held_why"], "crates_from": p["crate_note"],
           **({} if p["rep_recorded"] else {"rep": "standing not recorded: counted from 0"}),
           "source": p["source"]}
    if w.get("source") == "rule":
        out["writ_rule"] = f"{w['rank_why']} (rules, checked {w.get('checked')})"
    return out
