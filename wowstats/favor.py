"""The standing a reputation-gated pattern asks against the character's, and the way there.

Two kinds of gate: a classic faction's (the client's ItemSparse, craft-reference `pattern_gates`) and the
Merchant's Favor camps' (Azeroth Commerce Authority, Durotar Supply and Logistics). For the camps the standing
per offer is ForeverDB's (data/kb/professions/favor.json `standings`); it gives none for a pattern (nor does
the client), so those say "standing not known" with the character's own standing beside it. The character's
standings are the Recorder's and Altoholic's (wowstats.gear standings_of: {faction id: (reaction 1-8, points
from the start of Neutral)}). The way to a camp's standing: the crates the character can fill from what it
holds or cheaply buy (ForeverDB's crate data), and the dungeon drops (Blizzard's hotfix). The reputation per
hand-in is the character's own, measured (wowstats.gear turn_in_gains): no source gives it, neither the client's
tables nor its hotfix cache, ForeverDB or Blizzard (#622). Unmeasured: said, never estimated.
"""
from __future__ import annotations

from wowstats import ahsource

STANDINGS = ("Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")
REACTION = {n: i + 1 for i, n in enumerate(STANDINGS)}  # the game's reaction: 1 Hated .. 8 Exalted
# Points from the start of Neutral where each tier starts, and its width (the game's own).
FLOOR = {4: 0, 5: 3000, 6: 9000, 7: 21000, 8: 42000}
WIDTH = {4: 3000, 5: 6000, 6: 12000, 7: 21000, 8: 1000}
UNKNOWN = "standing not known"


def doc() -> dict:
    from wowstats import crafting

    return crafting.reference().get("_favor_doc") or {}


def camp(side: str | None) -> dict | None:
    """{id, name} of the side's Merchant's Favor reputation."""
    return (doc().get("factions") or {}).get(side or "")


def gate(item: int, side: str | None) -> dict | None:
    """The standing a Favor offer asks: {faction_id, name, standing, source}, or {..., standing None, unknown
    True, further_reading} when ForeverDB gives none; None when the side has no camp data."""
    c = camp(side)
    if not c:
        return None
    st = doc().get("standings") or {}
    items = st.get("items") or {}
    base = {"faction_id": c["id"], "name": c["name"]}
    if str(item) not in items:
        return {**base, "standing": None, "unknown": True, "further_reading": st.get("further_reading")}
    return {**base, "standing": items[str(item)], "source": st.get("source")}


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


def words(g: dict, chk: dict, reps: dict | None = None) -> str:
    """'needs Honored with Azeroth Commerce Authority; you are Friendly 1,200/6,000', or for a standing no
    source gives, 'Durotar Supply and Logistics: standing not known; you are Friendly 1,200/6,000'."""
    who = g.get("name") or "its faction"
    if g.get("unknown"):
        me = you(reps, int(g["faction_id"]))
        mine = f"; you are {me['text']}" if me and me.get("reaction") else (
            "; you haven't met them yet" if me else "")
        return f"{who}: {UNKNOWN}{mine}"
    if not chk.get("needs"):
        return f"no standing needed with {who}"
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
    """Every crate with the way to fill it: held first, then the cheapest to buy."""
    from wowstats import crafting

    out = []
    for c in (doc().get("crates") or {}).get("items") or []:
        way = _bundle_way(c["bundles"], who)
        out.append({"item": c["item"], "name": crafting.name(c["item"]), "level": c["level"], "fill": way})

    def key(c):
        cost = (c["fill"] or {}).get("buy_copper")
        return (cost != 0, cost is None, cost or 0)
    return sorted(out, key=key)


def path(who, faction_id: int, chk: dict) -> dict:
    """The way to a camp's standing: what is to go (when known), the crates fillable from what the character
    holds and the cheapest to buy (a sealed crate gives Favor and reputation: ForeverDB), the dungeon drops.
    The reputation a hand-in gives: the character's own measurement, else said not measured."""
    t = doc().get("turn_ins") or {}
    out: dict = {"sources": sorted({v["source"] for v in t.values() if isinstance(v, dict) and v.get("source")})}
    steps = []
    if chk.get("rep_to_go"):
        out["rep_to_go"] = chk["rep_to_go"]
        steps.append(f"{chk['rep_to_go']:,} rep to go")
    got = (getattr(who, "turn_in_rep", None) or {}).get(int(faction_id))
    if got:
        # Measured from the character's own hand-ins (wowstats.gear turn_in_gains): a reading before and after.
        out["rep_per_turn_in"] = {k: got[k] for k in ("n", "median", "low", "high")}
        spread = f", {got['low']}-{got['high']}" if got["low"] != got["high"] else ""
        each = f"{got['median']} rep per hand-in (median of your {got['n']}{spread})"
        steps.append(each)
        if chk.get("rep_to_go") and got["median"] > 0:
            n = -(-chk["rep_to_go"] // got["median"])
            out["turn_ins_to_go"] = n
            steps.append(f"about {n} hand-ins at that rate")
    else:
        out["rep_per_turn_in"] = None
    steps.append("sealed Waylaid Crates and Craftsman's Writs give reputation" + (
        "" if got else " (how much: not measured yet; a Recorder reading before and after one hand-in measures it, "
                       "no source gives it)"))
    rows = crates(who)
    out["crates"] = rows[:5]
    ready = [c for c in rows if (c["fill"] or {}).get("buy_copper") == 0]
    if ready:
        steps.append("fill from what you hold: " + ", ".join(
            f"{c['name']} ({c['fill']['count']} {c['fill']['name']})" for c in ready[:3]))
    cheap = next((c for c in rows if (c["fill"] or {}).get("buy_copper")), None)
    if cheap:
        w = cheap["fill"]
        steps.append(f"cheapest to fill by buying: {cheap['name']} with {w['count']} {w['name']} "
                     f"(~{ahsource.price_text(w['buy_copper'])})")
    dd = t.get("dungeon_drops") or {}
    if dd:
        steps.append(f"crates and writs drop in dungeons too since {dd['since']}")
    out["text"] = "; ".join(steps)
    return out
