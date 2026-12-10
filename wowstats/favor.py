"""Merchant's Favor, Forever's profession economy: the standing a gated pattern asks against the character's,
what an offer is worth, and the cheapest way up a camp's reputation.

Every rule is data (data/kb/professions/favor-rules.json, dated, each with its sources): Blizzard tunes this
economy, so a patch is a change there, never here. The first value found wins: a client table (craft-reference
`pattern_gates`, the classic factions' gates from ItemSparse), ForeverDB's data (favor.json: prices, crates,
two offers' standings), the character's own measurement (wowstats.gear turn_in_gains: reputation per hand-in),
then the rules file (the price tier's standing, Favor per crate, reputation per writ). Neither the client's
tables nor its hotfix cache give a camp offer's standing or a hand-in's reputation (#622). A rule a source
doesn't give is said unknown, never estimated.

The character's standings are the Recorder's and Altoholic's (wowstats.gear standings_of: {faction id:
(reaction 1-8, points from the start of Neutral)}).
"""
from __future__ import annotations

import json
import math
import re
from functools import cache
from pathlib import Path

from wowstats import ahsource

STANDINGS = ("Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")
REACTION = {n: i + 1 for i, n in enumerate(STANDINGS)}  # the game's reaction: 1 Hated .. 8 Exalted
UNKNOWN = "standing not known"
RULES = ("favor-rules.json",)
TIER_SOURCE_NAME = "derived from the Merchant's Favor price tier"


@cache
def rules() -> dict:
    """The rules file's `rules` ({} without one: every rule then unknown)."""
    here = Path(__file__).resolve().parent
    for base in (here / "data", here.parent / "data"):
        p = base / "kb" / "professions" / RULES[0]
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8")).get("rules") or {}
    return {}


def _rule(name: str) -> dict:
    return rules().get(name) or {}


def _cite(r: dict) -> dict:
    return {"checked": r.get("checked"), "sources": [s["url"] for s in r.get("sources") or []]}


@cache
def _widths() -> dict[int, int]:
    """Points in each standing from Neutral up, by reaction (the KB rule the rules file names)."""
    from wowstats.analysis import kb

    v = (kb.static_rule(_rule("standing_widths").get("kb_rule") or "reputation.thresholds") or {}).get("value") or {}
    out = {REACTION[n.capitalize()]: int(v[n]) for n in ("neutral", "friendly", "honored", "revered")
           if isinstance(v.get(n), int | float)}
    return out


def floor(reaction: int) -> int | None:
    """Points from the start of Neutral where a standing starts; None when a width isn't known."""
    if reaction == REACTION["Neutral"]:
        return 0
    w = _widths()
    if any(r not in w for r in range(REACTION["Neutral"], reaction)):
        return None
    return sum(w[r] for r in range(REACTION["Neutral"], reaction))


def doc() -> dict:
    from wowstats import crafting

    return crafting.reference().get("_favor_doc") or {}


def camp(side: str | None) -> dict | None:
    """{id, name} of the side's Merchant's Favor reputation."""
    return (doc().get("factions") or {}).get(side or "")


def gate(item: int, side: str | None) -> dict | None:
    """The standing a Favor offer asks: ForeverDB's when it gives one, else its price tier's (the rules file,
    labelled derived), else {standing None, unknown True}; a tier that asks either of two standings says both.
    None when the side has no camp data."""
    c = camp(side)
    if not c:
        return None
    st = doc().get("standings") or {}
    items = st.get("items") or {}
    base = {"faction_id": c["id"], "name": c["name"]}
    if str(item) in items:
        return {**base, "standing": items[str(item)], "source": st.get("source")}
    tier, price = _rule("price_tier"), price_of(item, side)
    label = {"source": TIER_SOURCE_NAME, "price": price, **_cite(tier)}
    if str(price) in (tier.get("standing") or {}):
        return {**base, "standing": tier["standing"][str(price)], **label}
    if str(price) in (tier.get("either") or {}):
        return {**base, "standing": None, "unknown": True, "either": list(tier["either"][str(price)]), **label}
    return {**base, "standing": None, "unknown": True, "further_reading": st.get("further_reading")}


def price_of(item: int, side: str | None) -> int | None:
    """The Merchant's Favor an offer costs at the side's camp (favor.json, ForeverDB's prices)."""
    for v in doc().get("vendors") or []:
        if v.get("side") == side and str(item) in (v.get("offers") or {}):
            return int(v["offers"][str(item)])
    return None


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
    base, width = floor(reaction), _widths().get(reaction)
    if points is not None and base is not None and width:
        out.update(points=max(0, points - base), of=width)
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
        out.update(met=False, you_text="you haven't met them yet", rep_to_go=floor(need_r))
        return out
    out["met"] = me["reaction"] >= need_r
    out["you_text"] = f"you are {me['text']}"
    if not out["met"] and me.get("points") is not None:
        need, have = floor(need_r), floor(me["reaction"])
        out["rep_to_go"] = need - (have + me["points"]) if need is not None and have is not None else None
    return out


def words(g: dict, chk: dict, reps: dict | None = None) -> str:
    """'needs Honored with Azeroth Commerce Authority; you are Friendly 1,200/6,000', or for a standing no
    source gives, 'Durotar Supply and Logistics: standing not known; you are Friendly 1,200/6,000'."""
    who = g.get("name") or "its faction"
    if g.get("unknown"):
        me = you(reps, int(g["faction_id"]))
        mine = f"; you are {me['text']}" if me and me.get("reaction") else (
            "; you haven't met them yet" if me else "")
        if g.get("either"):
            return f"{who}: {' or '.join(g['either'])} (the vendor shows which){mine}"
        return f"{who}: {UNKNOWN}{mine}"
    derived = g.get("price") and g.get("source") == TIER_SOURCE_NAME
    tier = f" (its {g['price']}-Favor price tier)" if derived else ""
    if not chk.get("needs"):
        return f"no standing needed with {who}{tier}"
    return f"needs {chk['needs']} with {who}{tier}; {chk.get('you_text')}"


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


def empty_crate(item: int, who) -> dict:
    """The empty Waylaid Crate itself, an item of its own the materials go into: {held (bags and bank), copper
    (one at the house's latest scan; None: not on the house's scan, a crate to loot), listed}. Held or priced, it
    is part of a crate's cost; never priced at nothing (2026-12-10: "~40c per Favor" left out the 80s crate)."""
    from wowstats import crafting

    held = sum(who.minimum(k, int(item)) for k in ("bags", "bank"))
    p = crafting.ah_price(int(item), who)
    return {"held": held, "copper": int(p["price_copper"]) if p else None,
            "listed": crafting.listed_of(int(item), who) if p else None}


def crate_words(crate: dict) -> str:
    """'the empty crate ~80s at your house', 'an empty crate you hold', 'loot the empty crate (none on your house's
    scan)'."""
    if crate["held"]:
        return f"{crate['held']} empty crate{'s' if crate['held'] != 1 else ''} held"
    if crate["copper"] is not None:
        return f"empty crate ~{ahsource.price_text(crate['copper'])} at your house"
    return "loot the empty crate (none on your house's scan)"


def crates(who) -> list[dict]:
    """Every crate with the way to fill it and the empty crate's own cost: held first, then the cheapest to
    buy whole (crate and fill); a crate neither held nor on the house's scan is looted, last."""
    from wowstats import crafting

    out = []
    for c in (doc().get("crates") or {}).get("items") or []:
        way = _bundle_way(c["bundles"], who)
        crate = empty_crate(c["item"], who)
        fill = (way or {}).get("buy_copper")
        box = 0 if crate["held"] else crate["copper"]
        out.append({"item": c["item"], "name": crafting.name(c["item"]), "level": c["level"], "fill": way,
                    "crate": crate, "copper": fill + box if fill is not None and box is not None else None})

    def key(c):  # the materials held first (the crate is the only buy left), then the cheapest whole
        fill = (c["fill"] or {}).get("buy_copper")
        return (fill != 0, c["copper"] is None, c["copper"] or 0)
    return sorted(out, key=key)


RANKS = ("Apprentice", "Journeyman", "Expert", "Artisan")
NO_GPF = "no crate whose empty crate and materials both have a price at your house (an unlisted crate is looted)"


def crate_favor(item: int) -> dict:
    """{rank, kind, favor (None: unknown)} of a Waylaid Crate from its name and the rules file."""
    from wowstats import crafting

    r = _rule("favor_per_crate")
    words = re.findall(r"[A-Za-z]+", crafting.name(item))
    rank = next((w for w in words if w in RANKS), None)
    kind = "raw" if words and words[-1] in (r.get("raw") or []) else (
        "crafted" if words and words[-1] in (r.get("crafted") or []) else None)
    by = (r.get("by_rank") or {}).get(rank or "")
    return {"rank": rank, "kind": kind, "favor": by.get(kind) if isinstance(by, dict) and kind else None}


def _full_cost(bundles: list, who) -> int | None:
    """The cheapest bundle bought whole at its unit price (None: no bundle has a price)."""
    from wowstats import crafting

    costs = [u["copper"] * n for item, n in bundles if (u := crafting.unit_price(int(item), who))]
    return min(costs) if costs else None


def gold_per_favor(who) -> dict | None:
    """What a Merchant's Favor costs in gold: the crate that, bought whole at the character's house prices (the
    empty crate and the materials that fill it), costs least per Favor. A crate the house's scan doesn't list is
    looted, not bought: left out. None when no crate has a Favor value, a crate price and a fill price."""
    best = None
    for c in (doc().get("crates") or {}).get("items") or []:
        f = crate_favor(c["item"])["favor"]
        cost = _full_cost(c["bundles"], who)
        box = empty_crate(c["item"], who)["copper"]
        if f and cost is not None and box is not None and (best is None or (cost + box) / f < best["exact"]):
            best = {"exact": (cost + box) / f, "copper": round((cost + box) / f), "crate": c["item"],
                    "crate_favor": f, "fill_copper": cost, "crate_copper": box}
    if best:
        from wowstats import crafting

        best.pop("exact")
        best["crate_name"] = crafting.name(best["crate"])
        best["basis"] = ("the empty crate and its cheapest materials at your house's prices, over the Favor it "
                         "gives")
    return best


def offer_value(item: int, side: str | None, who, gpf: dict | None = None) -> dict | None:
    """What an offer is worth, deterministic: the crafted result's house price, its materials' cost, the
    pattern's gold cost (its Favor at gold_per_favor) and the crafts it takes to repay it. A missing price is
    listed under `unpriced`, never guessed."""
    from wowstats import crafting

    favor = price_of(item, side)
    taught = (crafting.reference().get("patterns") or {}).get(str(item))
    r = crafting.recipe(taught[0]) if taught else None
    if favor is None or not r:
        return None
    gpf = gpf if gpf is not None else gold_per_favor(who)
    g = gate(int(item), side) or {}
    out: dict = {"item": int(item), "recipe": r.get("name"), "profession": r.get("p"), "favor": favor,
                 "skill": taught[1] if len(taught) > 1 else None,
                 "standing": g.get("standing") or " or ".join(g.get("either") or []) or UNKNOWN, "unpriced": []}
    sale = crafting.ah_price(r["i"], who) if r.get("i") else None
    if sale:
        out["sale_copper"] = int(sale["price_copper"]) * int(r.get("n") or 1)
    else:
        out["unpriced"].append(crafting.name(r["i"]) if r.get("i") else "its result")
    mats = 0
    for reagent, n in r.get("r") or []:
        u = crafting.unit_price(int(reagent), who)
        if u is None:
            out["unpriced"].append(crafting.name(reagent))
            mats = None
        elif mats is not None:
            mats += u["copper"] * n
    if mats is not None:
        out["materials_copper"] = mats
    if gpf:
        out["favor_copper"] = favor * gpf["copper"]
    if "sale_copper" in out and mats is not None:
        out["profit_per_craft_copper"] = out["sale_copper"] - mats
        if out.get("favor_copper") is not None and out["profit_per_craft_copper"] > 0:
            out["crafts_to_repay"] = math.ceil(out["favor_copper"] / out["profit_per_craft_copper"])
    return out


def buy_first(who, limit: int = 5) -> dict | None:
    """The camp offers for the character's professions, best first: the priced ones by profit per craft, then
    those a price is missing for (each names what), the ones its skill reads before those it doesn't yet.
    None without a camp or an offer for its professions. `need`: the lowest standing an offer asks that the
    character isn't known to hold (the one to earn first)."""
    c = camp(who.side)
    if not c:
        return None
    gpf = gold_per_favor(who)
    lines = set((who.ranks or {}).keys())
    rows = []
    need = None
    for v in doc().get("vendors") or []:
        if v.get("side") != who.side:
            continue
        for item in v.get("offers") or {}:
            val = offer_value(int(item), who.side, who, gpf)
            if not val or val["profession"] not in lines:
                continue
            g = gate(int(item), who.side) or {}
            chk = check(who.reps, g["faction_id"], g["standing"]) if g.get("standing") else {"met": None}
            val["met"] = chk.get("met")
            r = REACTION.get(g.get("standing") or "")
            if r and r > REACTION["Neutral"] and chk.get("met") is not True and (need is None or r < need):
                need = r
            rows.append(val)
    if not rows:
        return None
    rank_of = who.ranks or {}

    def key(x):
        priced = x.get("profit_per_craft_copper") is not None
        readable = x.get("skill") is None or x["skill"] <= (rank_of.get(x["profession"]) or 0)
        return (not priced, x["met"] is not True, not readable,
                -(x.get("profit_per_craft_copper") or 0), len(x["unpriced"]), x["favor"], x["recipe"] or "")
    rows.sort(key=key)
    unpriced = sum(1 for x in rows if x.get("profit_per_craft_copper") is None)
    return {"gold_per_favor": gpf, "offers": rows[:limit], "offers_total": len(rows), "unpriced": unpriced,
            "camp": c, "need": STANDINGS[need - 1] if need else None,
            **({} if gpf else {"why": NO_GPF})}


def writ_ranks() -> dict[str, int]:
    """Reputation per writ by rank, the rule in force (rep_per_writ)."""
    return {k: v for k, v in (_rule("rep_per_writ").get("by_rank") or {}).items() if v}


def writ_rank_of(old_rep) -> str | None:
    """The rank a writ's reputation from before a change names (Polestar's guide gives 75: Journeyman then)."""
    for h in _rule("rep_per_writ").get("history") or []:
        for rank, rep in (h.get("by_rank") or {}).items():
            if rep and old_rep == rep:
                return rank
    return None


def writ_once() -> bool:
    return bool(_rule("rep_per_writ").get("once"))


def writ_once_since() -> str:
    return _rule("rep_per_writ").get("since") or "the last change"


def writ_rule_words() -> str:
    """How often a writ can be done, as the rule in force says, with its date."""
    r = _rule("rep_per_writ")
    if r.get("once"):
        return f"each writ once (one-time quests since {r.get('since') or 'the last change'})"
    return f"each writ once every {r.get('repeat_hours')} hours, different writs the same day"


def writs_done(who) -> tuple[set[int] | None, set[int]]:
    """(the writ quests handed in since the one-time rule's date, by the Recorder's hand-in times: gone for
    good; the ones done otherwise, before that date or with no dated hand-in: they may be available again).
    None first when the quest data wasn't read. Before the rule (or with `once` off) nothing is gone."""
    from datetime import UTC, datetime

    done = getattr(who, "quests_done", None)
    if done is None:
        return None, set()
    ids = writ_quest_ids() & {int(q) for q in done}
    r = _rule("rep_per_writ")
    if not r.get("once"):
        return set(), set()
    since = datetime.fromisoformat(r.get("since") or "1970-01-01").replace(tzinfo=UTC).timestamp()
    turnins = getattr(who, "writ_turnins", None) or {}
    gone = {q for q in ids if (turnins.get(q) or turnins.get(str(q)) or 0) >= since}
    return gone, ids - gone


def writ_quest_ids() -> set[int]:
    return {int(q) for q in ((_forever().get("writs")) or {})}


def _forever() -> dict:
    from wowstats import forever

    return forever.data() or {}


HIRED_UNKNOWN = "unknown: hand-in not recorded"


def first_crate_done(who) -> bool | None:
    """Whether the character handed in its first Waylaid Crate: the stocked crate gives the Shipping Label, the
    one-time quest that pays the first crate's reputation (the Recorder's quest text, 98247/98248: the
    youre_hired rule's needs_quests), so its completion is the first crate's. None when the quest data wasn't
    read."""
    done = getattr(who, "quests_done", None)
    if done is None:
        return None
    ids = _rule("youre_hired").get("needs_quests") or ()
    return any(int(q) in done for q in ids) if ids else None


def writ_chain(who) -> list[dict]:
    """The one-time quests that pay most for a camp's standing since 2026-12-08 (favor-rules.json youre_hired,
    special_deliveries), with where the character stands on them from its own quest data: Shipping Label done
    (the first one's condition, by its quest ids), writs completed (one-time quests: each completed writ quest
    counts toward Special Deliveries). The two quests aren't in forever-db yet, so whether one was taken or
    handed in is said unknown once (HIRED_UNKNOWN: neither the client's QuestV2 at 1.60.1.71346 nor forever-db
    names them; the hotfix added them server-side), never guessed. [] without the rules."""
    hired, special = _rule("youre_hired"), _rule("special_deliveries")
    if not hired.get("rep") and not special.get("rep"):
        return []
    done = getattr(who, "quests_done", None)
    label = None if done is None else any(int(q) in done for q in hired.get("needs_quests") or ())
    gone, _maybe = writs_done(who)
    writs_done_n = None if gone is None else len(gone)
    out = []
    if hired.get("rep"):
        status = ("quest data not read" if label is None else
                  f"needs {hired.get('needs_name')} first" if not label else
                  f"open to you; {HIRED_UNKNOWN}")
        out.append({"quest": hired["quest"], "rep": hired["rep"], "favor": hired.get("favor"),
                    "asks": f"{hired['asks']['stocked_crates']} more stocked Waylaid Crates",
                    "reward": hired.get("reward"), "givers": hired.get("givers"),
                    "needs": hired.get("needs_name"), "needs_done": label, "status": status,
                    "qualifies": bool(label), "since": hired.get("since"), **_cite(hired)})
    if special.get("rep"):
        n = special["asks"]["writs"]
        out.append({"quest": special["quest"], "rep": special["rep"], "favor": special.get("favor"),
                    "asks": f"{n} Craftsman's Writs", "reward": special.get("reward"),
                    "needs": special.get("needs_name"),
                    "writs_done": writs_done_n, "writs_counted_since": special.get("retroactive_since"),
                    "status": ("quest data not read" if writs_done_n is None else
                               f"{min(writs_done_n, n)} of {n} writs done since {special.get('retroactive_since')}"
                               f"; after {special.get('needs_name')}"),
                    "qualifies": bool(label), "since": special.get("since"), **_cite(special)})
    return out


def chain_rep(chain: list[dict]) -> int:
    """The reputation the quests the character qualifies for still give (both once)."""
    return sum(q["rep"] for q in chain if q.get("qualifies"))


def chain_words(chain: list[dict]) -> str | None:
    """The chain first, in words: what each pays, asks, and where the character stands."""
    if not chain:
        return None
    return "; then ".join(f"{q['quest']} (+{q['rep']:,} rep, +{q['favor']} Favor, once: {q['asks']}; {q['status']})"
                          for q in chain)


def rep_ways(who, faction_id: int) -> list[dict]:
    """Every way up a camp's reputation the rules and data give, with its reputation, gold and time: the
    character's own measurement first, then the first crate, the writs, the receipt, the dungeon drops."""
    ways = []
    mine = (getattr(who, "turn_in_rep", None) or {}).get(int(faction_id))
    if mine:
        ways.append({"way": "your hand-ins", "rep": mine["median"], "n": mine["n"], "low": mine["low"],
                     "high": mine["high"], "source": "measured"})
    first, writ, crate, receipt = (_rule(k) for k in ("first_crate", "rep_per_writ", "rep_per_crate",
                                                      "delivery_receipt"))
    rows = crates(who)
    if first.get("rep"):
        best = rows[0] if rows else None
        ways.append({"way": "first Waylaid Crate (once)", "rep": first["rep"], "favor": first.get("favor"),
                     "crate": best, "gold_copper": (best or {}).get("fill", {}).get("buy_copper") if best else None,
                     **_cite(first)})
    for q in writ_chain(who):
        ways.append({"way": f"{q['quest']} (once)", "rep": q["rep"], "favor": q.get("favor"), "asks": q["asks"],
                     "status": q["status"], "qualifies": q["qualifies"], "checked": q.get("checked"),
                     "sources": q.get("sources")})
    for rank, rep in (writ.get("by_rank") or {}).items():
        ways.append({"way": f"{rank} Craftsman's Writ", "rep": rep, "once": bool(writ.get("once")),
                     "repeat_hours": writ.get("repeat_hours"), "daily_cap": writ.get("daily_cap"),
                     "min_level": (writ.get("min_level") or {}).get(rank),
                     "gold_copper": None, "gold_why": "the writ's crafted item: varies by writ", **_cite(writ)})
    if receipt.get("rep"):
        ways.append({"way": "Forged Delivery Receipt on an empty crate", "rep": receipt["rep"],
                     "from": receipt.get("from"), "single_source": receipt.get("single_source"), **_cite(receipt)})
    if "rep" in crate:
        ways.append({"way": "Waylaid Crates after the first", "rep": crate["rep"], "favor_only": True,
                     **_cite(crate)})
    return ways


def path(who, faction_id: int, chk: dict) -> dict:
    """The way to a camp's standing: what is to go, the ways ranked (the first crate, then writs by reputation
    a day), Favor's gold price, the dungeon drops. A reputation no rule or measurement gives is said unknown."""
    t = doc().get("turn_ins") or {}
    out: dict = {"sources": sorted({v["source"] for v in t.values() if isinstance(v, dict) and v.get("source")})}
    ways = rep_ways(who, faction_id)
    out["ways"] = ways
    steps = []
    togo = chk.get("rep_to_go")
    target = chk.get("needs")
    from_zero = False
    if togo is None and target and "you" in chk and chk["you"] is None and REACTION.get(target):
        # No standing recorded (no Altoholic, no Recorder reading): the climb from 0, the start of Neutral,
        # the most it can be; said as such.
        togo, from_zero = floor(REACTION[target]), True
    mine = next((w for w in ways if w.get("source") == "measured"), None)
    if mine:
        out["rep_per_turn_in"] = {"n": mine["n"], "median": mine["rep"], "low": mine["low"], "high": mine["high"]}
        spread = f", {mine['low']}-{mine['high']}" if mine["low"] != mine["high"] else ""
        steps.append(f"{mine['rep']} rep per hand-in (median of your {mine['n']}{spread})")
    else:
        out["rep_per_turn_in"] = None
    if togo:
        out["rep_to_go"] = togo
        if from_zero:
            out["from_zero"] = True
        left, plan = togo, []
        first = next((w for w in ways if w["way"].startswith("first Waylaid")), None)
        if first:
            c = (first.get("crate") or {})
            fill = c.get("fill") or {}
            how = ("you hold enough" if fill.get("buy_copper") == 0 else
                   f"fill for ~{ahsource.price_text(fill['buy_copper'])}" if fill.get("buy_copper") else
                   "no price for its materials")
            done = first_crate_done(who)
            if not done:  # done: the Shipping Label is handed in, its 2,000 already in the standing
                plan.append(f"your first Waylaid Crate once for {first['rep']:,} rep"
                            + (", if not handed in yet" if done is None else "")
                            + f" ({c.get('name') or 'any crate'}: {how}"
                            + (f", {crate_words(c['crate'])}" if c.get("crate") else "") + ")")
                left = max(0, left - first["rep"])
        for q in (w for w in ways if w["way"].endswith("(once)") and w.get("qualifies")):
            plan.append(f"{q['way']} for {q['rep']:,} rep and {q['favor']} Favor ({q['asks']})")
            left = max(0, left - q["rep"])
        writs = sorted((w for w in ways if w["way"].endswith("Craftsman's Writ")), key=lambda w: -w["rep"])
        if left and writs:
            plan.append(f"then {left:,} rep from Craftsman's Writs: " + " or ".join(
                f"{math.ceil(left / w['rep'])} {w['way'].split()[0]} ({w['rep']})" for w in writs)
                + f", {writ_rule_words()}")
        head = (f"{target} from 0 reputation ({togo:,} rep; your standing isn't recorded, so counted from the "
                f"start of Neutral)" if from_zero else f"{target or 'next standing'} ({togo:,} rep to go)")
        steps.append(f"{head}: " + "; ".join(plan))
    elif not mine:
        steps.append("reputation per hand-in: not measured yet")
    gpf = gold_per_favor(who)
    out["gold_per_favor"] = gpf
    if gpf:
        steps.append(f"crates after the first give Favor only: ~{ahsource.price_text(gpf['copper'])} per Favor "
                     f"({gpf['crate_name']}, {gpf['crate_favor']} Favor)")
    dd = t.get("dungeon_drops") or {}
    if dd:
        steps.append(f"crates and writs drop in dungeons too since {dd['since']}")
    out["text"] = "; ".join(steps)
    return out


def offer_line(v: dict) -> str:
    """One offer in words: what it sells for, its materials, its Favor in gold, the net and the crafts to repay.
    A missing price is named."""
    g = ahsource.price_text
    parts = [f"{v['recipe']} ({v['favor']} Favor"
             + (f" = ~{g(v['favor_copper'])}" if v.get("favor_copper") is not None else ", no gold price for Favor")
             + f", {v['standing']})"]
    if v.get("sale_copper") is not None:
        parts.append(f"sells {g(v['sale_copper'])}")
    if v.get("materials_copper") is not None:
        parts.append(f"materials {g(v['materials_copper'])}")
    if v.get("profit_per_craft_copper") is not None:
        parts.append(f"net {g(v['profit_per_craft_copper'])} a craft")
    if v.get("crafts_to_repay"):
        parts.append(f"repays in {v['crafts_to_repay']} craft{'s' if v['crafts_to_repay'] > 1 else ''}")
    if v.get("unpriced"):
        parts.append("no price for " + ", ".join(v["unpriced"]))
    return ": ".join(parts[:1]) + (": " + ", ".join(parts[1:]) if parts[1:] else "")


def buy_lines(who, limit: int = 3) -> dict | None:
    """The offers to buy first in words, Favor's gold price (or why it is unknown), the crate to fill and the
    way from the character's standing (from 0 when it isn't recorded) to the first standing an offer asks;
    None only when the side has no camp or no offer serves the character's professions. An offer a price is
    missing for is served with what is missing named, never dropped."""
    b = buy_first(who, limit)
    if not b:
        return None
    gpf = b["gold_per_favor"]
    out: dict = {"lines": [offer_line(v) for v in b["offers"]],
                 "offers_total": b["offers_total"],
                 "gold_per_favor": (f"~{ahsource.price_text(gpf['copper'])} per Favor ({gpf['crate_name']}: "
                                    f"empty crate ~{ahsource.price_text(gpf['crate_copper'])} + materials "
                                    f"~{ahsource.price_text(gpf['fill_copper'])} at your house's prices, "
                                    f"{gpf['crate_favor']} Favor)") if gpf
                 else b.get("why")}
    if b["unpriced"]:
        out["unpriced_offers"] = b["unpriced"]
        out["unpriced_why"] = ("no house price for the crafted result or a material (named on each line): "
                               "scan the auction house with Auctionator; the net a craft is unknown until then")
    rows = crates(who)
    held = next((c for c in rows if (c["fill"] or {}).get("buy_copper") == 0), None)
    if held:
        out["crate"] = f"{held['name']}: you hold the materials to fill it now ({crate_words(held['crate'])})"
    elif rows and (f := rows[0]["fill"] or {}).get("buy_copper") and rows[0]["copper"] is not None:
        out["crate"] = (f"no crate fillable from your bags and bank; cheapest to buy whole: {rows[0]['name']} "
                        f"~{ahsource.price_text(rows[0]['copper'])} ({crate_words(rows[0]['crate'])}, "
                        f"{f['count']} {f['name']} ~{ahsource.price_text(f['buy_copper'])})")
    need = b.get("need")
    if need:
        p = path(who, b["camp"]["id"], check(who.reps, b["camp"]["id"], need))
        out["standing"] = {"needs": need, "camp": b["camp"]["name"], "path": p["text"],
                           **({"rep_to_go": p["rep_to_go"]} if p.get("rep_to_go") else {}),
                           **({"from_zero": True} if p.get("from_zero") else {})}
    out["source"] = "rules: data/kb/professions/favor-rules.json; prices: your house's latest scan"
    return out
