"""The standing a reputation-gated pattern asks against the character's, and the way there.

Two kinds of gate: a classic faction's (the client's ItemSparse, craft-reference `pattern_gates`) and the
Merchant's Favor camps' (Azeroth Commerce Authority, Durotar Supply and Logistics), whose standing per
pattern comes from data/kb/professions/favor.json `standings` (a guide's table: the client gates none of
these patterns). The character's standings are the Recorder's and Altoholic's (wowstats.gear standings_of:
{faction id: (reaction 1-8, points from the start of Neutral)}). For the camps, the path to a standing
and to the Favor price: writs, Forged Delivery Receipts, crates the character can fill from what it holds
or cheaply buy, each number from favor.json's quoted `turn_ins`.
"""
from __future__ import annotations

import math

from wowstats import ahsource

STANDINGS = ("Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")
REACTION = {n: i + 1 for i, n in enumerate(STANDINGS)}  # the game's reaction: 1 Hated .. 8 Exalted
# Points from the start of Neutral where each tier starts, and its width (the game's own).
FLOOR = {4: 0, 5: 3000, 6: 9000, 7: 21000, 8: 42000}
WIDTH = {4: 3000, 5: 6000, 6: 12000, 7: 21000, 8: 1000}
UNKNOWN = "standing unknown: no source lists it"


def doc() -> dict:
    from wowstats import crafting

    return crafting.reference().get("_favor_doc") or {}


def camp(side: str | None) -> dict | None:
    """{id, name} of the side's Merchant's Favor reputation."""
    return (doc().get("factions") or {}).get(side or "")


def gate(item: int, side: str | None) -> dict | None:
    """The standing a Favor offer asks: {faction_id, name, standing (None: none listed), source}, or
    {..., standing None, unknown True} when no source lists it; None when the side has no camp data."""
    c = camp(side)
    if not c:
        return None
    st = doc().get("standings") or {}
    items = st.get("items") or {}
    base = {"faction_id": c["id"], "name": c["name"]}
    if str(item) not in items:
        return {**base, "standing": None, "unknown": True}
    return {**base, "standing": items[str(item)], "source": st.get("source"), "source_kind": st.get("kind")}


def you(reps: dict | None, faction_id: int) -> dict | None:
    """The character's standing: {reaction, standing, points, of, text: 'Friendly 1,200/6,000'}; None when
    no reputation was recorded, {reaction None} when the faction isn't met yet."""
    if reps is None:
        return None
    have = reps.get(faction_id) or reps.get(str(faction_id))
    if not have:
        return {"reaction": None, "standing": None, "text": "not met yet"}
    reaction, points = have
    out = {"reaction": reaction, "standing": STANDINGS[reaction - 1] if 1 <= reaction <= 8 else str(reaction)}
    if points is not None and reaction in FLOOR:
        out.update(points=max(0, points - FLOOR[reaction]), of=WIDTH[reaction])
        out["text"] = f"{out['standing']} {out['points']:,}/{out['of']:,}"
    else:
        out["text"] = out["standing"]
    return out


def check(reps: dict | None, faction_id, need: str | None) -> dict:
    """A gate against the character: met (None: unknown), you, rep_to_go and the words, e.g. 'needs Honored
    with Azeroth Commerce Authority; you are Friendly 1,200/6,000'."""
    need_r = REACTION.get(need or "")
    if not need_r or need_r <= REACTION["Neutral"]:
        return {"met": True, "needs": None}
    me = you(reps, int(faction_id))
    out: dict = {"met": None, "needs": need, "you": me}
    if me is None:
        return {**out, "you_text": "your standing isn't recorded (Altoholic or the Recorder saves it)"}
    if me["reaction"] is None:
        out.update(met=False, you_text="you haven't met them yet", rep_to_go=FLOOR[need_r])
        return out
    out["met"] = me["reaction"] >= need_r
    out["you_text"] = f"you are {me['text']}"
    if not out["met"] and me.get("points") is not None:
        out["rep_to_go"] = FLOOR[need_r] - (FLOOR[me["reaction"]] + me["points"]) if me["reaction"] in FLOOR \
            else None
    return out


def words(g: dict, chk: dict) -> str:
    """'needs Honored with Azeroth Commerce Authority; you are Friendly 1,200/6,000'."""
    who = g.get("name") or "its faction"
    if g.get("unknown"):
        return f"{who}: {UNKNOWN}"
    if not chk.get("needs"):
        return f"no standing needed with {who}" + (" (guide)" if g.get("source_kind") == "guide" else "")
    return f"needs {chk['needs']} with {who}; {chk.get('you_text')}"


def _bundle_way(bundles: list, who) -> dict | None:
    """The bundle the character fills from what it holds, else the cheapest one to buy: {item, count,
    held, buy_copper (None: no price)}."""
    from wowstats import crafting

    best = None
    for item, n in bundles:
        held = sum(who.minimum(k, int(item)) for k in ("bags", "bank"))
        if held >= n:
            return {"item": int(item), "name": crafting.name(item), "count": n, "held": held, "buy_copper": 0}
        u = crafting.unit_price(int(item), who)
        cost = u["copper"] * (n - held) if u else None
        row = {"item": int(item), "name": crafting.name(item), "count": n, "held": held, "buy_copper": cost}
        if best is None or cost is not None and (best["buy_copper"] is None or cost < best["buy_copper"]):
            best = row
    return best


def crates(who) -> list[dict]:
    """Every crate with the way to fill it: held first, then the cheapest Favor per gold."""
    from wowstats import crafting

    out = []
    for c in (doc().get("crates") or {}).get("items") or []:
        way = _bundle_way(c["bundles"], who)
        out.append({"item": c["item"], "name": crafting.name(c["item"]), "level": c["level"], "favor": c["favor"],
                    "fill": way})

    def key(c):
        w = c["fill"] or {}
        cost = w.get("buy_copper")
        return (cost != 0, cost is None, (cost or 0) / max(1, c["favor"] or 1))
    return sorted(out, key=key)


def path(who, faction_id: int, chk: dict, favor_price: int | None = None) -> dict:
    """How to reach the standing (writs, receipts after Friendly, the one-time Shipping Label) and the Favor
    price (crates): counts from favor.json's quoted turn-ins, and the crates fillable now."""
    t = doc().get("turn_ins") or {}
    out: dict = {"sources": sorted({v["source"] for v in t.values() if isinstance(v, dict) and v.get("source")})}
    steps = []
    to_go = chk.get("rep_to_go")
    if chk.get("met") is False and to_go:
        out["rep_to_go"] = to_go
        writs = (t.get("writs") or {}).get("rep") or {}
        if writs:
            out["writs"] = {rank: math.ceil(to_go / rep) for rank, rep in writs.items()}
            steps.append(f"{to_go:,} rep to go: ~{out['writs'].get('Expert')} Expert writs ("
                         + ", ".join(f"{r} {v}" for r, v in writs.items())
                         + " rep each; each distinct writ once a day)")
        rc = t.get("receipt") or {}
        me = chk.get("you") or {}
        if rc.get("rep") and (me.get("reaction") or 0) >= REACTION[rc.get("needs") or "Friendly"]:
            out["receipts"] = math.ceil(to_go / rc["rep"])
            steps.append(f"or ~{out['receipts']} Forged Delivery Receipts on empty crates "
                         f"({rc['rep']} rep each, {rc['favor_cost']} Favor apiece)")
        lab = t.get("shipping_label") or {}
        # Only a character with no camp reputation yet can still have it ahead.
        if lab.get("rep") and (me.get("reaction") is None or me.get("reaction") == 4 and not me.get("points")):
            steps.append(f"your first crate or writ starts the Shipping Label quest: {lab['rep']:,} rep once")
    if favor_price:
        rows = crates(who)
        out["crates"] = rows[:5]
        ready = [c for c in rows if (c["fill"] or {}).get("buy_copper") == 0]
        if ready:
            steps.append("fill from what you hold: " + ", ".join(
                f"{c['name']} ({c['fill']['count']} {c['fill']['name']}, {c['favor']} Favor)" for c in ready[:3]))
        cheap = next((c for c in rows if (c["fill"] or {}).get("buy_copper")), None)
        if cheap:
            w = cheap["fill"]
            steps.append(f"cheapest to buy: {cheap['name']} with {w['count']} {w['name']} "
                         f"(~{ahsource.price_text(w['buy_copper'])} for {cheap['favor']} Favor)")
        best = max((c["favor"] or 0) for c in rows) if rows else 0
        if best:
            out["crates_for_price"] = math.ceil(favor_price / best)
            steps.append(f"{favor_price} Favor is at least {out['crates_for_price']} crates "
                         f"({min(c['favor'] for c in rows)}-{best} Favor each; your Favor balance isn't recorded)")
    dd = t.get("dungeon_drops") or {}
    if dd:
        steps.append(f"crates and writs drop in dungeons too since {dd['since']}")
    out["text"] = "; ".join(steps)
    return out
