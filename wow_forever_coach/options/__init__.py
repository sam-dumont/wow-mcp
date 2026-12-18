"""What is within reach for a character, each option priced in full, and the
options that share a trip or a prerequisite joined into one
(docs/design/coaching.md, section 3, step 3b). Code only: no model.

Kinds, one enumerator each, all reading the state block (wow_forever_coach.state):
- recipe: a recipe one trip away: the skill to get there (the professions
  answer's own cheapest route), the pattern's vendor and the way there
  (wow_forever_coach.travel), the income per day under its cooldown at the house's
  median; a cooldown recipe already known is a `cooldown` option.
- reputation: a standing a KB rule asks for (a gate: Blackmaw Hold's
  Timbermaw Neutral) or a pattern's vendor asks for, what it opens, where the
  character gained it (else where the faction's vendor stands), and the time
  at the character's own measured pace for that faction.
- dungeon: the dungeons answer's trips whose ideal window holds the level now.
- flight_path: a flight path another option's way passes and the character
  doesn't know.
- purchase: dual spec at its KB price against the purse and the income.
- raid_prep: an attunement chain not done, before the calendar's raid day.

Every number is {"v", "src"} read as it is, or {"v", "f", "in"} derived
(wow_forever_coach.options.formula), so check_plan recomputes it. A number no
source gives is "unknown" with why, never a default.

Goals come from the state (the level cap by the first raid day, the raid
day, the dual spec gold, each profession's reachable cap); each option says
which it serves and by how much. A join is computed, not summed: the travel
to a cluster of flight paths is counted once, then the hops between them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from wow_forever_coach import craftdata, crafting, favor, profcaps, travel
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.state import STANDINGS, _points_to

from .formula import num, val

SRC_PACE = ("state.pace (XP an hour of leveling over the character's last finished levels, with the share of "
            "play that was professions and town)")
SRC_ROUTE = "professions: the cheapest route (craft-reference, the house's prices)"
SRC_SALE = "the house's median daily price less the cut and the deposit (ahsource)"
SRC_CD = "client SpellCooldowns"
SRC_REP = "recorder, altoholic: the character's own reputation changes (rep_per_online_hour)"
SRC_FLIGHT = "the character's own flights (the median, taxi to land)"
UNKNOWN_TIME = "unknown: no measured pace for it in the character's data"


@dataclass
class Inputs:
    """What the options are built from: the state block and what the
    professions and dungeons answers read for the same character."""

    block: dict
    today: date
    who: craftdata.Who | None = None  # None: no character sheet (no professions, no purse)
    dungeons: list = field(default_factory=list)  # estimate.dungeons rows
    rep: dict = field(default_factory=dict)  # faction name (lower) -> {per_hour, zone}
    home: tuple = ()  # where the character starts: the hearth's town (the plan inputs' bind), then its zone
    level: int | None = None


# ---------------------------------------------------------------- travel


def _known(inp: Inputs) -> set[int] | None:
    if inp.who is not None and inp.who.flight_nodes is not None:
        return set(inp.who.flight_nodes)
    fp = ((inp.block.get("unlocks") or {}).get("flight_paths") or {})
    nodes = fp.get("nodes")
    return {int(n["id"]) for n in nodes} if isinstance(nodes, list) else None


def _home(inp: Inputs, known: set[int] | None) -> int | None:
    """The known flight path at the hearth (its town or zone), else where the character is."""
    if not known:
        return None
    for place in inp.home:
        z = str(place or "").lower()
        for n in sorted(known):
            nd = travel.node(n) or {}
            if z and z in (str(nd.get("name") or "").split(",")[0].strip().lower(), str(nd.get("zone") or "").lower()):
                return n
    return None


def _ride_to(target: int, known: set[int]) -> list[int] | None:
    """The fewest direct-flight hops from `target` to a known flight path: [known, ..., target]; the
    character flies to the first and rides the rest (it can't fly to a flight path it doesn't know)."""
    edges = _edges()
    prev, todo = {target: None}, [target]
    while todo:
        nxt = []
        for a in todo:
            for b in sorted(edges.get(a, {})):
                if b in prev:
                    continue
                prev[b] = a
                if b in known:
                    path = [b]
                    while path[-1] != target:
                        path.append(prev[path[-1]])
                    return path
                nxt.append(b)
        todo = nxt
    return None


def _edges() -> dict[int, dict[int, int]]:
    """Direct flights (the client's TaxiPath): node -> node -> fare, either way the cheaper."""
    out: dict[int, dict[int, int]] = {}
    for a, b, c in travel.reference().get("taxi_paths") or []:
        for x, y in ((a, b), (b, a)):
            if c < out.setdefault(x, {}).get(y, math.inf):
                out[x][y] = c
    return out


def leg(inp: Inputs, map_id, x, y) -> dict:
    """The way to a spot: its flight path (the nearest of the character's
    side in that zone), the fare from home over known flight paths, the
    measured flight time where the character flew it. An unknown flight path
    is reached by flying to a known one beside it (a direct flight in the
    client's table) and riding on."""
    who = inp.who
    side = who.side if who else (inp.block.get("for") or {}).get("faction")
    fly = travel.nearest(map_id, x, y, side)
    if not fly:
        return {"node": None, "why": "no flight path of the character's side in that zone (client tables)"}
    known = _known(inp)
    out = {"node": fly["id"], "flight_path": fly["name"], "zone": fly.get("zone"),
           "known": None if known is None else fly["id"] in known}
    if known is None:
        return {**out, "fare": "unknown: the known flight paths aren't read yet"}
    home = _home(inp, known)
    target, then = fly["id"], None
    if fly["id"] not in known:
        path = _ride_to(fly["id"], known)
        if not path:
            return {**out, "fare": "unknown: no known flight path links there in the client's table"}
        target = path[0]
        then = "ride on " + ", ".join(f"to {(travel.node(n) or {}).get('name')}" for n in path[1:]) + \
            " (flight paths not known: learn each)"
    if home is None:
        out["from"] = "unknown: no known flight path in the hearth's zone"
        return {**out, "fly_to": (travel.node(target) or {}).get("name"), **({"then": then} if then else {})}
    fare = 0 if home == target else (travel.fares_to(target, known).get(home) or (None,))[0]
    out.update(from_id=home, **{"from": (travel.node(home) or {}).get("name")},
               fly_to=(travel.node(target) or {}).get("name"), fly_to_id=target)
    out["fare_copper"] = num(fare, src=travel.FARE_NOTE) if fare is not None else \
        "unknown: no chain of known flight paths from home"
    t = (who.flight_times if who else {}).get((home, target)) if home != target else None
    out["flight_s"] = num(t["median_s"], src=f"{SRC_FLIGHT}, {t['n']} flights") if t else (
        num(0, src="already there") if home == target else
        "unknown: never flown (the client tables carry no flight time)")
    if then:
        out["then"] = then
    return out


# ---------------------------------------------------------------- goals


def goals(inp: Inputs) -> list[dict]:
    b = inp.block
    pace = b.get("pace") or {}
    out = []
    raid = next(((d["date"], d["in_days"], e) for d in b.get("calendar") or [] for e in d["events"]
                 if "raid" in str(e.get("what") or "").lower() and "reset" not in str(e.get("what")).lower()), None)
    if raid:
        out.append({"id": "raid", "what": raid[2]["what"], "on": raid[0], "in_days": raid[1],
                    "src": raid[2].get("src")})
    if pace.get("xp_to_cap"):
        g = {"id": "cap", "what": "the level cap", "xp_to_go": num(pace["xp_to_cap"], src="state.pace")}
        # The calendar's hours (state.pace): leveling with the recent share of
        # professions and town beside it, as hours_per_day counts all play.
        need = pace.get("play_hours_to_cap") if isinstance(pace.get("play_hours_to_cap"), (int, float)) else \
            pace.get("hours_to_cap")
        if raid and isinstance(need, (int, float)) and pace.get("hours_per_day"):
            g["by"] = raid[0]
            g["hours_needed"] = num(need, src=SRC_PACE)
            g["hours_until"] = num(round(pace["hours_per_day"] * raid[1], 1), "hours_per_day * days",
                                   hours_per_day=pace["hours_per_day"], days=raid[1])
            g["short_h"] = num(round(max(0.0, need - val(g["hours_until"])), 1),
                               "max(0, hours_needed - hours_until)", hours_needed=need,
                               hours_until=val(g["hours_until"]))
        out.append(g)
    dual = ((b.get("unlocks") or {}).get("dual_spec") or {})
    cost = (dual.get("value") or {}).get("cost_g") if isinstance(dual.get("value"), dict) else None
    if isinstance(cost, (int, float)):
        purse = (b.get("gold") or {}).get("purse_copper")
        g = {"id": "dual_spec", "what": "dual spec gold", "price_copper": num(int(cost * 10000), "cost_g * 10000",
                                                                         cost_g=cost),
             "src": dual.get("src"), "label": dual.get("label"), "bought": dual.get("bought")}
        if isinstance(purse, int):
            g["short_copper"] = num(max(0, int(cost * 10000) - purse), "max(0, price - purse)",
                                    price=int(cost * 10000), purse=purse)
        out.append(g)
    for p in (b.get("professions") or {}).get("professions") or []:
        reach = _reach(p, inp.level)
        if reach and p.get("rank") is not None and reach["cap"] > p["rank"]:
            out.append({"id": f"skill:{p['profession']}", "what": f"{p['profession']} {reach['cap']}",
                        "points": num(reach["cap"] - p["rank"], "cap - rank", cap=reach["cap"], rank=p["rank"]),
                        **({"train": reach["train"]} if reach.get("train") else {})})
    return out


def _reach(p: dict, level: int | None) -> dict | None:
    """The highest cap the character can train to at its level (the KB's
    profession.tiers), with the rank to train when it is above today's cap."""
    cap = p.get("cap")
    if cap is None:
        return None
    best = {"cap": cap}
    for t in profcaps.tiers():
        if t["cap"] > best["cap"] and (t.get("need_level") is None or (level or 0) >= t["need_level"]):
            best = {"cap": t["cap"], "train": {"rank": t.get("name"), "cap": t["cap"],
                                               "needs_level": t.get("need_level"), "src": "kb profession.tiers"}}
    return best


# ---------------------------------------------------------------- recipes


def _line_profit(spell: int, who: craftdata.Who) -> dict | None:
    """One craft sold on the house: its proceeds less the materials bought
    (or made, at the cheaper), and what the house takes a day."""
    r = craftdata.recipe(spell) or {}
    item = r.get("i")
    sale = crafting.sale_value(item, who) if item else None
    if not sale or not r.get("r"):
        return None
    makers = crafting._makers(r["p"], who)
    mats = 0
    for reagent, n in r["r"]:
        _c, _via, g = crafting._reagent_unit(reagent, who, makers)
        if g is None:
            return None
        mats += g * n
    per = r.get("n") or 1
    p = (who.prices or {}).get(item) or (who.prices or {}).get(str(item)) or {}
    out = {"item_id": item, "proceeds_copper": num(per * sale["proceeds_copper"], src=SRC_SALE),
           "materials_copper": num(mats, src="the house's prices, Polestar's vendor prices"),
           "median_days": sale.get("median_days")}
    out["profit_copper"] = num(val(out["proceeds_copper"]) - mats, "proceeds - materials",
                               proceeds=val(out["proceeds_copper"]), materials=mats)
    if p.get("gone_per_day") is not None and p.get("gone_pairs"):
        out["house_takes_per_day"] = num(min(p["gone_per_day"], sale["ah_room"]),
                                         src=f"what leaves the house a day, {p.get('gone_days')} days of scans")
    return out


def _route_cost(line: int, rank: int, target: int, who: craftdata.Who, cache: dict) -> dict:
    """The skill from `rank` to `target`: gold and casting hours of the
    professions answer's cheapest route."""
    if target <= rank:
        return {"gold_copper": num(0, src="already at the skill"), "craft_h": num(0, src="already at the skill")}
    key = (line, rank, target)
    if key not in cache:
        led = crafting.Ledger(who)
        rt = crafting.cheapest_route(line, rank, target, who, led)
        mats = crafting.mats_summary(led.rows(), who)
        learn, unknown = crafting._learn_cost(rt["learn"])
        train = sum(t.get("copper") or 0 for t in rt["train"])
        unknown += [f"rank {t['rank']}" for t in rt["train"] if t.get("copper") is None] + mats["unpriced"]
        h = round(crafting.route_seconds(rt) / 3600, 1)
        cache[key] = {"gold_copper": num(mats["cost_copper"] + learn + train, "materials + recipes + training",
                                         materials=mats["cost_copper"], recipes=learn, training=train),
                      "craft_h": num(h, src=f"{SRC_ROUTE}: the casting time"),
                      "chosen_by": rt.get("chosen_by", "guide"),
                      **({"unpriced": unknown[:8]} if unknown else {})}
    return cache[key]


def recipes(inp: Inputs, cache: dict) -> list[dict]:
    """Cooldown recipes of the character's professions (known: craft it
    each cooldown; not known: learn it), and vendor patterns within the
    reachable cap whose craft sells at a profit with the house's demand."""
    who = inp.who
    if who is None:
        return []
    out = []
    ref = travel.reference()
    for p in (inp.block.get("professions") or {}).get("professions") or []:
        line, rank = craftdata.line_of(p["profession"]), p.get("rank")
        reach = _reach(p, inp.level)
        if not line or rank is None or not reach:
            continue
        seen: set[int] = set()
        for cd in p.get("cooldowns") or []:
            spell = cd["spell_id"]
            seen.add(spell)
            o = _recipe_option(inp, p, line, rank, reach, spell, cache)
            if o:
                if cd.get("ready"):
                    o["ready"] = cd["ready"]
                out.append(o)
        for item, rv in (ref.get("recipe_vendors") or {}).items():
            t = (craftdata.reference().get("patterns") or {}).get(str(item))
            if rv.get("line") != line or not t or t[0] in seen or not isinstance(rv.get("skill"), int) \
                    or rv["skill"] > reach["cap"] or who.knows(line, t[0]):
                continue
            seen.add(t[0])
            prof = _line_profit(t[0], who)
            if not prof or val(prof["profit_copper"]) <= 0 or not val(prof.get("house_takes_per_day")):
                continue  # the income of a non-cooldown craft needs the house's demand, above 0: no guess
            o = _recipe_option(inp, p, line, rank, reach, t[0], cache, prof)
            if o:
                out.append(o)
    return out


def _recipe_option(inp: Inputs, p: dict, line: int, rank: int, reach: dict, spell: int, cache: dict,
                   prof: dict | None = None) -> dict | None:
    who = inp.who
    r = craftdata.recipe(spell) or {}
    known = who.knows(line, spell)
    cd = crafting.cooldown(spell)
    prof = prof or _line_profit(spell, who)
    st = crafting.recipe_state(line, spell, who) if not known else {}
    skill = st.get("pattern_skill") or (st.get("selected") or {}).get("skill") or 0
    if not known and skill > reach["cap"]:
        return None
    o: dict = {"kind": "cooldown" if known and cd else "recipe", "profession": p["profession"],
               "recipe": r.get("name"), "spell_id": spell, "known": known}
    o["what"] = (f"Craft {r.get('name')} each cooldown" if known and cd
                 else f"Learn {r.get('name')} ({p['profession']} {skill or rank})")
    cost, time, prereqs, sources = {}, {}, [], [SRC_ROUTE]
    if not known:
        if skill > rank:
            rc = _route_cost(line, rank, skill, who, cache)
            cost["skill_copper"], time["craft_h"] = rc["gold_copper"], rc["craft_h"]
            if rc.get("unpriced"):
                o["unpriced"] = rc["unpriced"]
            prereqs.append({"what": f"{p['profession']} {skill}", "met": False,
                            "points": num(skill - rank, "skill - rank", skill=skill, rank=rank)})
            if reach.get("train") and skill > (p.get("cap") or 0):
                prereqs.append({"what": f"train {reach['train']['rank']}", "met": False, **reach["train"]})
        vendors = [w for w in st.get("where") or [] if w.get("kind") == "vendor"]
        sellers = (vendors[0].get("vendors") or []) if vendors else []
        sel = st.get("selected") or {}
        if sellers:
            v = sellers[0]
            o["pattern"] = {"item_id": st.get("pattern_item_id"), "name": st.get("pattern"),
                            "vendor": v.get("npc"), "npc_id": v.get("npc_id"), "zone": v.get("zone"),
                            "seen": v.get("seen"), "src": v.get("src")}
            if v.get("copper") is not None:
                cost["pattern_copper"] = num(v["copper"], src=travel.SRC_VENDOR)
            if v.get("needs"):
                chk = favor.check(who.reps, v["needs"]["faction_id"], v["needs"]["standing"]) \
                    if v["needs"].get("faction_id") else {"met": None}
                prereqs.append({"what": f"{v['needs']['faction']} {v['needs']['standing']}", "met": chk["met"],
                                "rep": v["needs"], **({"you": chk["you_text"]} if chk.get("you_text") else {}),
                                **({"rep_to_go": chk["rep_to_go"]} if chk.get("rep_to_go") else {})})
            npc = (travel.reference().get("npcs") or {}).get(str(v.get("npc_id"))) or {}
            if npc.get("map") is not None:
                o["travel"] = leg(inp, npc["map"], npc.get("x"), npc.get("y"))
                o["zone"] = npc.get("zone")
            sources.append(travel.SRC_VENDOR)
        elif sel.get("kind") in ("held", "trainer", "ah", "skill"):
            o["learn_from"] = sel.get("kind")
            if sel.get("copper") is not None:
                cost["learn_copper"] = num(int(sel["copper"]), src=sel.get("source") or "craft-reference")
        elif sel.get("kind") == "currency_vendor":
            # A Merchant's Favor camp: the price is Favor, the standing the camp's (wow_forever_coach.favor).
            o["learn_from"] = f"currency_vendor: {sel.get('npc')} for {sel.get('price')}"
            if sel.get("standing_words"):
                chk = sel.get("standing") or {}
                prereqs.append({"what": sel["standing_words"], "met": chk.get("met"),
                                **({"rep_to_go": chk["rep_to_go"]} if chk.get("rep_to_go") else {}),
                                **({"path": sp["text"]} if (sp := crafting.standing_path(st, who)) and sp.get("text")
                                   else {})})
        else:
            o["learn_from"] = f"{sel.get('kind') or 'unknown'}: no vendor in the data"
    if cd:
        o["cooldown_h"] = num(cd["cooldown_h"], src=SRC_CD)
        sources.append(SRC_CD)
    gain = {}
    if prof:
        gain["profit_per_craft_copper"] = prof["profit_copper"]
        per_day = 24 / cd["cooldown_h"] if cd else None
        takes = val(prof.get("house_takes_per_day"))
        cdc = crafting.cooldown_crafts(spell, r.get("i"), who, takes) if per_day is not None and r.get("i") else None
        if cdc:
            # Seen to sell (the mail ledger's sales, or listings that left the house): one per cooldown, at most
            # what the house takes when that is above 0; the median of what leaves can be 0 when listings rose on
            # most days, which is no evidence that nothing sells.
            capped = cdc["basis"] != "one craft per cooldown"
            gain["crafts_per_day"] = num(cdc["crafts_per_day"], "house_takes" if capped else "24 / cooldown_h",
                                         cooldown_h=cd["cooldown_h"], **({"house_takes": takes} if capped else {}))
            gain["sells"] = cdc["evidence"]["say"]
            sources.append("ForeverDB mail ledger" if cdc["evidence"].get("ledger_sales") else SRC_SALE)
        elif per_day is not None:
            crafts = min(per_day, takes) if takes is not None else per_day
            gain["crafts_per_day"] = num(round(crafts, 3), "min(24 / cooldown_h, house_takes)" if takes is not None
                                         else "24 / cooldown_h", cooldown_h=cd["cooldown_h"],
                                         **({"house_takes": takes} if takes is not None else {}))
        elif takes is not None:
            gain["crafts_per_day"] = num(takes, src="what the house takes a day")
        if "crafts_per_day" in gain:
            gain["copper_per_day"] = num(round(val(prof["profit_copper"]) * val(gain["crafts_per_day"])),
                                         "profit * crafts_per_day", profit=val(prof["profit_copper"]),
                                         crafts_per_day=val(gain["crafts_per_day"]))
        sources.append(SRC_SALE)
    else:
        gain["copper_per_day"] = "unknown: no price for the craft or a material on the character's house"
    o.update(cost=cost, gain=gain, time=time, prereqs=prereqs, sources=sorted(set(sources)))
    return o


# ---------------------------------------------------------------- reputation


def reputations(inp: Inputs, recipe_opts: list[dict]) -> list[dict]:
    """One option per standing to reach (a KB gate not met, or a pattern
    vendor's), with everything that standing opens."""
    want: dict[tuple[str, str], dict] = {}
    for g in (inp.block.get("reputations") or {}).get("gates") or []:
        if g.get("state") == "met" or not g.get("faction"):
            continue
        k = (g["faction"], g["standing"])
        w = want.setdefault(k, {"opens": [], "gate": g})
        w["opens"].append({"rule": g["rule"], "src": g.get("src"), "on": g.get("on"),
                           **({"status": g["status"]} if g.get("status") else {})})
    standings = {s["faction"].lower(): s for s in (inp.block.get("reputations") or {}).get("standings") or []}
    for o in recipe_opts:
        for pr in o.get("prereqs") or []:
            rep = pr.get("rep")
            if rep:
                have = standings.get(str(rep["faction"]).lower())
                if have and STANDINGS.get(str(have["standing"]).lower(), 0) >= STANDINGS.get(
                        str(rep["standing"]).lower(), 9):
                    pr["met"] = True
                    continue
                w = want.setdefault((rep["faction"], rep["standing"]), {"opens": [], "gate": None})
                w["opens"].append({"pattern": (o.get("pattern") or {}).get("name"), "for": o["what"]})
    out = []
    for (faction, standing), w in sorted(want.items()):
        g = w["gate"] or {}
        o = {"kind": "reputation", "what": f"{faction} to {standing}", "faction": faction, "standing": standing,
             "opens": w["opens"], "now": g.get("now") or (standings.get(faction.lower()) or {}).get("standing")
             or "not met yet", "cost": {}, "gain": {}, "prereqs": [], "sources": [SRC_REP]}
        pts = g.get("points_to_go")
        have = standings.get(faction.lower())
        if pts is None and have and isinstance(have.get("points"), int):
            widths = (kbrules.static_rule("reputation.thresholds") or {}).get("value") or {}
            pts = _points_to(have["points"], None, STANDINGS.get(standing.lower(), 0), widths)
        rate = inp.rep.get(faction.lower()) or {}
        if pts is not None:
            o["points_to_go"] = num(pts, src="state.reputations (the KB's reputation.thresholds)")
        if pts is not None and rate.get("per_hour") and rate["per_hour"] > 0:
            o["time"] = {"rep_h": num(round(pts / rate["per_hour"], 1), "points / per_hour", points=pts,
                                      per_hour=round(rate["per_hour"]))}
        else:
            o["time"] = {"rep_h": UNKNOWN_TIME if pts is not None else
                         "unknown: the points to go aren't known (the faction isn't in the character's list yet)"}
        spot = rate.get("spot") or _faction_spot(faction)
        if spot:
            o["zone"] = spot["zone"]
            o["zone_from"] = spot["from"]
            if spot.get("map") is not None:
                o["travel"] = leg(inp, spot["map"], spot.get("x"), spot.get("y"))
        out.append(o)
    return out


def _faction_spot(faction: str) -> dict | None:
    """Where a faction's vendor stands (a pattern vendor asking its standing,
    Polestar's Codex): where to go for it when the character never gained it."""
    ref = travel.reference()
    for rv in (ref.get("recipe_vendors") or {}).values():
        if str((rv.get("rep") or {}).get("name") or "").lower() == faction.lower():
            for v in rv.get("vendors") or []:
                npc = (ref.get("npcs") or {}).get(str(v["npc"])) or {}
                if npc.get("map") is not None:
                    return {"zone": npc.get("zone"), "map": npc["map"], "x": npc.get("x"), "y": npc.get("y"),
                            "from": f"where {npc.get('name')}, the faction's vendor, stands ({travel.SRC_VENDOR})"}
    return None


# ---------------------------------------------------------------- dungeons, purchases, raid prep


def dungeons(inp: Inputs) -> list[dict]:
    """The dungeons answer's trips whose ideal window holds the level now."""
    rate = (inp.block.get("pace") or {}).get("xp_per_hour")
    out = []
    for d in inp.dungeons or []:
        trip = d.get("trip") if isinstance(d.get("trip"), dict) else {}
        if not d.get("fits_now") or not trip.get("time_s"):
            continue
        o = {"kind": "dungeon", "what": f"Run {d['name']}", "dungeon": d["name"], "verdict": d.get("verdict"),
             "levels": (d.get("levels") or {}).get("text"), "cost": {},
             "time": {"trip_h": num(round(trip["time_s"] / 3600, 1), "time_s / 3600", time_s=trip["time_s"])},
             "gain": {"xp": num(trip.get("xp"), src="dungeons: the trip (its basis there)")},
             "prereqs": [{"what": "a group", "met": None}] if d.get("needs_group") else [],
             "risk": "group needed" if d.get("needs_group") else None, "sources": ["dungeons (estimate.dungeons)"]}
        if rate and trip.get("xp_per_hour"):
            o["gain"]["vs_pace"] = num(round(trip["xp_per_hour"] / rate, 2), "trip_xp_per_hour / pace",
                                       trip_xp_per_hour=trip["xp_per_hour"], pace=rate)
        out.append(o)
    return out


def purchases(inp: Inputs) -> list[dict]:
    """Dual spec: the KB's price and level against the purse and the measured net income."""
    b = inp.block
    dual = (b.get("unlocks") or {}).get("dual_spec") or {}
    v = dual.get("value") if isinstance(dual.get("value"), dict) else {}
    if not isinstance(v.get("cost_g"), (int, float)):
        return []
    price = int(v["cost_g"] * 10000)
    o = {"kind": "purchase", "what": "Buy dual spec at a class trainer", "bought": dual.get("bought"),
         "cost": {"price_copper": num(price, "cost_g * 10000", cost_g=v["cost_g"])}, "gain": {}, "time": {},
         "prereqs": [{"what": f"level {v.get('level')}", "met": None if inp.level is None
                      else inp.level >= (v.get("level") or 0)}],
         "src": dual.get("src"), "label": dual.get("label"), "sources": [str(dual.get("rule") or "kb")]}
    gold = b.get("gold") or {}
    purse, rate = gold.get("purse_copper"), gold.get("net_per_hour_copper")
    if isinstance(purse, int):
        short = max(0, price - purse)
        o["short_copper"] = num(short, "max(0, price - purse)", price=price, purse=purse)
        if short and isinstance(rate, (int, float)) and rate > 0:
            o["time"]["to_afford_h"] = num(round(short / rate, 1), "short / net_per_hour", short=short,
                                           net_per_hour=rate)
        elif short:
            o["time"]["to_afford_h"] = "unknown: " + str(gold.get("net_per_hour") or "no net gold rate")
    return [o]


def raid_prep(inp: Inputs) -> list[dict]:
    out = []
    for a in (inp.block.get("unlocks") or {}).get("attunements") or []:
        if a.get("done") is not None and a.get("steps") and a["done"] < a["steps"]:
            out.append({"kind": "raid_prep", "what": f"{a['chain']} attunement", "chain": a["chain"],
                        "steps_left": num(a["steps"] - a["done"], "steps - done", steps=a["steps"], done=a["done"]),
                        "next_quest_id": a.get("next_quest_id"), "cost": {}, "gain": {},
                        "time": {"h": "unknown: the chain's quests aren't timed in the data"},
                        "prereqs": [{"what": f"level {a['next_min_level']}",
                                     "met": None if inp.level is None else inp.level >= a["next_min_level"]}]
                        if a.get("next_min_level") else [], "sources": ["attunements (quests done)"]})
    return out


def flight_paths(inp: Inputs, opts: list[dict]) -> list[dict]:
    """A flight path the way to another option passes that the character
    doesn't know: learning it makes the next trip a flight."""
    by: dict[int, dict] = {}
    for o in opts:
        t = o.get("travel") or {}
        if t.get("node") is not None and t.get("known") is False:
            f = by.setdefault(t["node"], {"kind": "flight_path", "what": f"Learn the {t['flight_path']} flight path",
                                          "node": t["node"], "zone": t.get("zone"), "for": [], "cost": {},
                                          "gain": {}, "time": {"h": "unknown: the ride from the nearest flight "
                                                                    "path isn't timed in the data"},
                                          "prereqs": [], "travel": {"node": t["node"], "way": f"as {o['id']}"},
                                          "sources": [travel.SRC_TAXI]})
            f["for"].append(o["id"])
            o["prereqs"].append({"what": f"the {t['flight_path']} flight path", "met": False, "option": None})
    return list(by.values())


# ---------------------------------------------------------------- serves


def _serves(o: dict, gs: dict[str, dict]) -> list[dict]:
    out = []
    if o["kind"] in ("recipe", "cooldown") and f"skill:{o['profession']}" in gs:
        pts = next((pr["points"] for pr in o["prereqs"] if pr.get("points")), None)
        if pts:
            out.append({"goal": f"skill:{o['profession']}", "points": val(pts)})
    gain = o.get("gain") or {}
    if isinstance(gain.get("copper_per_day"), dict) and "dual_spec" in gs and val(gain["copper_per_day"]) > 0:
        out.append({"goal": "dual_spec", "copper_per_day": val(gain["copper_per_day"])})
    if o["kind"] == "purchase" and "dual_spec" in gs:
        out.append({"goal": "dual_spec"})
    if o["kind"] == "dungeon" and "cap" in gs and isinstance(gain.get("xp"), dict):
        out.append({"goal": "cap", "xp": val(gain["xp"])})
    if o["kind"] == "raid_prep" and "raid" in gs:
        out.append({"goal": "raid"})
    if o["kind"] == "reputation" and any("rule" in x for x in o["opens"]):
        out.append({"goal": "access", "opens": [x["rule"] for x in o["opens"] if "rule" in x]})
    return out


# ---------------------------------------------------------------- joins


def _fare(n) -> int | None:
    v = val(n)
    return v if isinstance(v, (int, float)) else None


def _on_site_h(o: dict) -> tuple[float, list[str]]:
    """The option's own hours (casting, reputation, trip), and what isn't timed."""
    h, unknown = 0.0, []
    for k, v in (o.get("time") or {}).items():
        if k == "to_afford_h":
            continue
        if isinstance(val(v), (int, float)):
            h += val(v)
        else:
            unknown.append(f"{o['id']}.{k}")
    return h, unknown


def joins(opts: list[dict], gs: dict[str, dict]) -> list[dict]:
    """Options that share a trip (the same flight path, or flight paths a
    direct flight joins in the client's table) or a prerequisite (one opens
    the other) become one: the travel to the cluster counted once."""
    edges = _edges()
    # Only what serves a goal joins a trip, with the flight paths and standings it needs: a pattern no goal
    # wants (a grey Stormsewn pattern the house takes none of) never rides along (exam q2).
    useful = {o["id"] for o in opts if o.get("serves")}
    needs = {pr["rep"]["faction"] + " to " + pr["rep"]["standing"] for o in opts if o["id"] in useful
             for pr in o.get("prereqs") or [] if pr.get("rep")}
    useful |= {o["id"] for o in opts if set(o.get("for") or ()) & useful or o["what"] in needs}
    opts = [o for o in opts if o["id"] in useful]
    parent = {o["id"]: o["id"] for o in opts}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    placed = [o for o in opts if (o.get("travel") or {}).get("node") is not None]
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            na, nb = a["travel"]["node"], b["travel"]["node"]
            if na == nb or nb in edges.get(na, {}):
                union(a["id"], b["id"])
    by_what = {o["what"]: o["id"] for o in opts}
    for o in opts:
        for pr in o.get("prereqs") or []:
            rep = pr.get("rep")
            if rep and pr.get("met") is not True:
                other = by_what.get(f"{rep['faction']} to {rep['standing']}")
                if other:
                    pr["option"] = other
                    union(o["id"], other)
        for fid in o.get("for") or []:
            union(o["id"], fid)
    groups: dict[str, list[dict]] = {}
    for o in opts:
        groups.setdefault(find(o["id"]), []).append(o)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        out.append(_join(members, edges, gs))
    out.sort(key=lambda j: -len(j["members"]))
    for i, j in enumerate(out, 1):
        j["id"] = f"j{i}"
    return out


def _join(members: list[dict], edges: dict, gs: dict) -> dict:
    ids = [o["id"] for o in members]
    # One leg per place: a flight path learned on the way to an option shares that option's leg.
    legs = list({o["travel"]["node"]: o["travel"] for o in members
                 if (o.get("travel") or {}).get("node") is not None and "known" in o["travel"]}.values())
    nodes = sorted({t["node"] for t in legs})
    zones = sorted({o.get("zone") for o in members if o.get("zone")})
    j: dict = {"members": ids, "what": " + ".join(o["what"] for o in members), "zones": zones,
               "flight_paths": [(travel.node(n) or {}).get("name") for n in nodes]}
    # Travel: each member alone flies from home; together, one flight in, then the hops between the
    # cluster's flight paths (a spanning tree of the client's direct flights, cheapest first).
    alone = [_fare(t.get("fare_copper")) for t in legs]
    known_alone = [f for f in alone if f is not None]
    entry = min(known_alone) if known_alone else None
    # Hops between the cluster's flight paths: a direct flight between two known ones has its fare; a
    # flight path not known yet is ridden to (no fare).
    flyable = {t["node"] for t in legs if t.get("known")}
    hops, inner, todo = 0, set(nodes[:1]), set(nodes[1:])
    while todo:
        best = min(((edges.get(a, {}).get(b, math.inf), a, b) for a in inner for b in todo),
                   default=(math.inf, None, None))
        b = best[2] if best[0] != math.inf else min(todo)
        if best[0] != math.inf and best[1] in flyable and b in flyable:
            hops += best[0]
        inner.add(b)
        todo.discard(b)
    if entry is not None:
        fares = {f"fare{i}": f for i, f in enumerate(known_alone, 1)}
        j["travel"] = {"alone_copper": num(sum(known_alone), " + ".join(fares), **fares) if len(fares) > 1
                       else num(known_alone[0], src=travel.FARE_NOTE),
                       "together_copper": num(entry + hops, "entry + hops", entry=entry, hops=hops)}
        j["travel"]["saved_copper"] = num(val(j["travel"]["alone_copper"]) - val(j["travel"]["together_copper"]),
                                          "alone - together", alone=val(j["travel"]["alone_copper"]),
                                          together=val(j["travel"]["together_copper"]))
        times = [val(t.get("flight_s")) for t in legs if isinstance(val(t.get("flight_s")), (int, float))]
        if times:
            j["travel"]["flight_in_h"] = num(round(min(times) / 3600, 2), "flight_s / 3600", flight_s=min(times))
    # Hours: each member's own once, the flight in once.
    hours, unknown = 0.0, []
    for o in members:
        h, u = _on_site_h(o)
        hours += h
        unknown += u
    fly = val((j.get("travel") or {}).get("flight_in_h"))
    j["time_h"] = num(round(hours + (fly or 0), 1), "members_h + flight_in_h", members_h=round(hours, 2),
                      flight_in_h=fly or 0)
    if unknown:
        j["time_unknown"] = unknown
    cost = 0
    parts = {}
    # One profession's skill routes start at the same rank: the longest covers the others, counted once.
    longest: dict[str, str] = {}
    for o in members:
        sk = val((o.get("cost") or {}).get("skill_copper"))
        if isinstance(sk, (int, float)) and o.get("profession"):
            was = longest.get(o["profession"])
            if was is None or sk > val(next(m for m in members if m["id"] == was)["cost"]["skill_copper"]):
                longest[o["profession"]] = o["id"]
    for o in members:
        for k, v in (o.get("cost") or {}).items():
            if k == "skill_copper" and o.get("profession") and longest.get(o["profession"]) != o["id"]:
                continue
            if isinstance(val(v), (int, float)) and k != "short_copper":
                parts[f"{o['id']}_{k.removesuffix('_copper')}"] = val(v)
                cost += val(v)
    if parts:
        j["gold_cost_copper"] = num(cost, " + ".join(parts), **parts)
    # Serves: every member's goals; a cooldown's income against the dual spec still short.
    j["serves"] = sorted({s["goal"] for o in members for s in o.get("serves") or []})
    per_day = [o for o in members if isinstance((o.get("gain") or {}).get("copper_per_day"), dict)
               and val(o["gain"]["copper_per_day"]) > 0]
    dual = gs.get("dual_spec") or {}
    short = val(dual.get("short_copper"))
    for o in per_day:
        cd = val(o.get("cooldown_h"))
        if short and cd:
            per = val(o["gain"]["profit_per_craft_copper"])
            n = math.ceil(short / per)
            j.setdefault("pays", []).append({
                "goal": "dual_spec", "by": o["id"],
                "crafts": num(n, "ceil(short / profit_per_craft)", short=short, profit_per_craft=per),
                "days_after_learning": num(round((n - 1) * cd / 24, 1), "(crafts - 1) * cooldown_h / 24",
                                           crafts=n, cooldown_h=cd)})
    return j


# ---------------------------------------------------------------- the whole


def build(inp: Inputs) -> dict:
    """{goals, options, joins}: every option with its id, cost, time, gain,
    prerequisites, the goals it serves and its sources."""
    cache: dict = {}
    gl = goals(inp)
    gs = {g["id"]: g for g in gl}
    rec = recipes(inp, cache)
    opts = rec + reputations(inp, rec) + dungeons(inp) + purchases(inp) + raid_prep(inp)
    for i, o in enumerate(opts, 1):
        o["id"] = f"o{i}"
    fps = flight_paths(inp, opts)
    for i, o in enumerate(fps, len(opts) + 1):
        o["id"] = f"o{i}"
    for o in opts:  # an unknown flight path a way passes: the option that learns it
        for pr in o.get("prereqs") or []:
            if pr.get("option") is None and "flight path" in pr["what"]:
                pr["option"] = next((f["id"] for f in fps if o["id"] in f["for"]), None)
    opts += fps
    for o in opts:
        o["serves"] = _serves(o, gs)
    js = joins(opts, gs)
    return {"as_of": inp.today.isoformat(), "goals": gl, "options": opts, "joins": js}
