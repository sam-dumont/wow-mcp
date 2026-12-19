"""A pre-alt plan: how to level a class the account hasn't made yet, next to
the main that will fund it (class_guide with `alt`, wowstats.mcp.alttools).
Owner, 2026-12-19: "be able to ask what's the best way to level alts, what to
do, for instance if I want to level a warrior / a shamy / a lock what to look
for etc. Like a pre-alt".

One answer, every part computed here from data the repo holds, each item with
its source and authority (client data, official, datamined, guide, community,
or the account's own data), unknowns said as unknown:

- race: the side's races that can make the class (client CharBaseInfo,
  data/alt-reference.json), each one's racials for the class (client
  SkillLineAbility and Spell text), the KB rows on those racial spells, and
  the race's own Polestar route time;
- levelling: the class path's spec and talent order by level (classes lane),
  the class's spec statements; the rules in force ride beside (alttools);
- speed: every class's Polestar route time on the side, this class's rank,
  and the classes lane's solo statements (downtime, pet, self-heal);
- prepare: plain bags (client ItemSparse) the main holds or the house lists,
  BoE gear per bracket for the class's levelling weights priced at the
  account's house (wowstats.gear.advice over the house's newest prices, the
  main's bags and bank as held), the alt's professions' materials (Polestar's
  route, wowstats.crafting) against the main's counts, gold to set aside
  (training per rank from wowstats.spending's chain, riding at 40 and 60
  from the KB's riding rules), and the "send" list: what the main holds that
  the alt can use, its gold beside the total;
- professions: the main's, and the class meta's pair (KB class-meta lane);
- route: Polestar's guides and the dungeons by bracket, hours per bracket
  and to 60 at Polestar's route pace for the side and class.

The answer is the same for every call until the account's data changes, so
the MCP keeps it (reads._cached) and builds it on the first ask.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from wowstats import classguide, classmeta, craftdata, crafting, profcaps, route, spending
from wowstats.kb import api as kbapi
from wowstats.kb import rules as kbrules
from wowstats.money import price_text
from wowstats.plan import facts as F

_HERE = Path(__file__).resolve().parent
DATA = (_HERE / "data" / "alt-reference.json", _HERE.parent / "data" / "alt-reference.json")
_lock = threading.Lock()
_cache: dict[str, dict] = {}

CLIENT = "client data"
OWN = "the account's own data"
POLESTAR = "guide"  # Polestar's route planner and guides: a levelling guide addon's data
SRC_ALT_REF = "data/alt-reference.json (Forever client tables via wago.tools: CharBaseInfo, ChrRaces, " \
              "SkillLineAbility, Spell)"
SRC_ROUTE = "Polestar route planner (data/route-reference.json)"
AUTHORITY = ("client data", "official", "datamined", "guide", "community")
BRACKETS = classguide.BRACKETS
SAY = ("A plan for a character not made yet, funded by the main: every number is a tool's or derived with its "
       "formula shown (`f`). Each item says its source and `authority`; what isn't in the data says `unknown`. "
       "Order the answer as actions: what the main sends or buys first (send, gold), the race pick, the "
       "levelling spec and route. Name the rules in force a choice depends on, with their day.")


def reference() -> dict:
    with _lock:
        if "ref" not in _cache:
            p = next((x for x in DATA if x.exists()), None)
            try:
                _cache["ref"] = json.loads(p.read_text(encoding="utf-8")) if p else {}
            except (OSError, ValueError):
                _cache["ref"] = {}
        return _cache["ref"]


@dataclass
class Main:
    """The character that funds the alt: what its sheet, bags and snapshot say (None: not read)."""
    name: str | None
    cls: str | None = None
    race: str | None = None
    faction: str | None = None
    level: int | None = None
    gold_copper: int | None = None
    held: dict | None = None  # gearsheets.newest_bags: {bags, bank, counts, at}
    professions: list[dict] = field(default_factory=list)  # [{name, rank}]


def _auth(source_type) -> str:
    """A KB row's source_type as one of the authority labels."""
    s = str(source_type or "").lower()
    return next((a for a in AUTHORITY if a.split()[0] in s), s or "unknown")


def _kb_row(r: dict) -> dict:
    return {"says": r.get("effect") or r.get("text") or r.get("new"), "date": r.get("date") or r.get("valid_from"),
            "authority": _auth(r.get("source_type")), "src": r.get("source_url")}


def _statement(s: dict) -> dict:
    return {"says": s.get("title") or s.get("text"), **({"levels": s["levels"]} if s.get("levels") else {}),
            "authority": _auth(s.get("source_type")), "src": s.get("source_url"), "date": s.get("date"),
            "id": s.get("id")}


# ---------------------------------------------------------------- race


def races_of(faction: str) -> list[dict]:
    return [r for r in (reference().get("races") or {}).values() if r.get("faction") == faction]


def race_key(race) -> str:
    return "".join(ch for ch in str(race or "").lower() if ch.isalpha()).replace("undead", "scourge") \
        .replace("forsaken", "scourge")


def _race_hours(cls: str, faction: str) -> dict[str, float]:
    """Each race's own Polestar route from 1 to 60 for the class and side, hours."""
    out = {}
    for r in route.reference().routes:
        if r.get("faction") == faction and r.get("class") == cls:
            d = dict((int(a), b) for a, b in r.get("dings") or [])
            if 1 in d and classguide.MAX_LEVEL in d:
                out[race_key(r["race"])] = round((d[classguide.MAX_LEVEL] - d[1]) / 3600, 1)
    return out


def race_section(cls: str, faction: str, asked: str | None) -> dict:
    side = races_of(faction)
    if not side:
        return {"unknown": "no race table installed (data/alt-reference.json)"}
    can = [r for r in side if cls in r.get("classes") or []]
    hours = _race_hours(cls, faction)
    spells = sorted({x["spell"] for r in can for x in r.get("racials") or []})
    kb = kbapi.by_subject([f"spell:{s}" for s in spells], None, 6000).get("rows") or []
    by_spell: dict[int, list[dict]] = {}
    for row in kb:
        for subj in [row.get("subject"), *(row.get("also") or [])]:
            if str(subj).startswith("spell:") and str(subj)[6:].isdigit() and int(str(subj)[6:]) in spells:
                by_spell.setdefault(int(str(subj)[6:]), []).append(_kb_row(row))
    rows = []
    for r in can:
        racials = [{"name": x["name"], "spell": x["spell"], "text": x["text"],
                    **({"text_partial": True} if x.get("text_partial") else {}),
                    **({"kb": by_spell[x["spell"]][:1]} if by_spell.get(x["spell"]) else {})}
                   for x in r.get("racials") or [] if not x.get("classes") or cls in x["classes"]]
        rows.append({"race": r["name"], "racials": racials,
                     "route_h_1_60": hours.get(race_key(r["race"])),
                     **({"asked": True} if asked and race_key(asked) == race_key(r["race"]) else {})})
    rows.sort(key=lambda x: (x["route_h_1_60"] is None, x["route_h_1_60"] or 0))
    combos = [_kb_row(x) for x in kbapi.by_subject([f"class:{cls}"], None, 4000).get("rows") or []
              if "game:races" in (x.get("also") or []) or x.get("subject") == "game:races"]
    out = {"side": faction, "races_on_side": sorted(r["name"] for r in side),
           "can_make": [r["race"] for r in rows], "cannot_make": sorted(r["name"] for r in side if r not in can),
           "by_race": rows, "authority": CLIENT, "src": SRC_ALT_REF,
           "route_h_note": "route_h_1_60: the race's own Polestar route for the class (n=1): its start zone",
           **({"kb_new_combinations": combos} if combos else {}),
           "pick": "the model's call: racials that act while levelling (damage, haste, regeneration, stun or "
                   "fear breaks, pet damage) over profession or stealth ones; say which racial decides it"}
    if asked and not any(x.get("asked") for x in rows):
        out["asked_not_allowed"] = (f"the client doesn't let a {asked} be a {cls.title()} on the {faction} side "
                                    f"(CharBaseInfo)")
    return out


# ---------------------------------------------------------------- levelling


def _runs(picks: list[dict]) -> list[str]:
    """The talent path in runs, one line each: "10-12 Suppression 3/5 (Affliction)", consecutive points in one
    talent as one run, the rank it reaches of its max."""
    runs: list[dict] = []
    for p in picks:
        last = runs[-1] if runs else None
        if last and last["talent"] == p["talent"] and last["to"] == p["level"] - 1:
            last.update(to=p["level"], rank=p["rank"])
            continue
        runs.append({"from": p["level"], "to": p["level"], "talent": p["talent"], "tree": p.get("tree"),
                     "rank": p["rank"], "max": p.get("max")})
    return [(f"{r['from']}-{r['to']}" if r["to"] > r["from"] else str(r["from"]))
            + f" {r['talent']} {r['rank']}/{r['max'] or '?'} ({r['tree']})" for r in runs]


def levelling_section(cls: str) -> dict:
    p = classguide.path(cls)
    if not p:
        return {"unknown": f"no levelling path for {cls.title()} in the classes lane"}
    return {"spec": p.get("spec"), "talent_order": _runs(classguide.picks(cls)),
            "talent_order_how": "one line per run of points: levels, talent, the rank reached of its max, tree; one "
                                "point a level from 10",
            "path_source": {"authority": _auth(p.get("source_type")), "src": p.get("source_url"),
                            "date": p.get("date"), "confidence": p.get("confidence")},
            "reference_label": "a median over the guides (path_source), no single guide's order",
            "spec_statements": [_statement(s) for s in classguide.statements(cls, "spec")],
            "respec": [_statement(s) for s in classguide.statements(cls, "respec")]}


# ---------------------------------------------------------------- speed


def speed_section(cls: str, faction: str) -> dict:
    tot = route.reference().class_totals(faction)
    order = list(tot)
    rows = [{"class": c.title(), "hours": round(v["expected_s"] / 3600, 1)} for c, v in tot.items()]
    out: dict = {"route_hours_by_class": rows, "authority": POLESTAR, "src": SRC_ROUTE, "basis": route.NOTE}
    if cls in tot:
        out["rank"] = f"{order.index(cls) + 1} of {len(order)} on the {faction} side (1 = fastest)"
    solo = [_statement(s) for s in classguide.statements(cls, "solo")]
    out["solo"] = solo or "unknown: no solo statement for the class in the classes lane"
    return out


# ---------------------------------------------------------------- gold to set aside


def training_gold(cls: str, race: str | None, faction: str) -> dict:
    """The trainer ranks by bracket, each rank at wowstats.spending's price with nothing of a character's
    (Forever's list price, before a reputation discount); ranks no list prices are counted apart."""
    prices = spending.rank_prices(cls, {}, None)
    spells = ((classguide.reference().get("classes") or {}).get(cls) or {}).get("spells") or {}
    rows, total, unpriced = [], 0, 0
    for lo, hi in BRACKETS:
        c, n, miss = 0, 0, 0
        for lv in sorted(int(k) for k in spells):
            if lo <= lv <= hi:
                for r in classguide.taught(cls, lv, race, faction):
                    copper, how, _t = prices.get(r["id"], (None, spending.NONE, None))
                    n += 1
                    if copper is None or how in (spending.NONE, spending.BOUND):
                        miss += 1
                    else:
                        c += copper
        rows.append({"levels": [lo, hi], "ranks": n, "copper": c, "gold": price_text(c), **(
            {"unpriced_ranks": miss} if miss else {})})
        total += c
        unpriced += miss
    return {"by_bracket": rows, "copper": total, "gold": price_text(total),
            **({"unpriced_ranks": unpriced} if unpriced else {}),
            "f": "sum of each trainer rank's price, levels 1-60, the class path's talent ranks only",
            "authority": "guide", "src": "Forever's trainer price list (data/class-prices-forever.json, "
                                         "wowstats.spending), before the Honored 10% discount"}


class _Rules:
    @staticmethod
    def rule(name: str):
        return kbrules.static_rule(name)


def riding_gold() -> dict:
    m = F.mount_facts(_Rules())
    rows = []
    for t in m.get("tiers") or []:
        need = t["training_copper"] + (0 if t.get("comes_with_mount") else (t.get("vendor_mount_copper") or 0))
        src = t.get("source") or {}
        rows.append({"level": t["level"], "name": t["name"], "copper": need, "gold": price_text(need, "exact"),
                     "comes_with_mount": t.get("comes_with_mount"), "authority": _auth(src.get("label") or
                                                                                         src.get("source_type")),
                     "src": src.get("source_url")})
    disc = m.get("discount") or {}
    return {"tiers": rows, "copper": sum(r["copper"] for r in rows),
            **({"discount": f"{disc.get('pct')}% at {disc.get('reputation')} with the race's home city "
                            "(the alt's standing: unknown until it is played)"} if disc.get("pct") else {})}


# ---------------------------------------------------------------- the house and the main's holdings


def _counts(held: dict | None) -> dict[int, int | None]:
    """item id -> count the main holds (bags + bank); None for an item held without a count."""
    if not held:
        return {}
    out: dict[int, int | None] = {}
    counts = held.get("counts") or {}
    for place in ("bags", "bank"):
        c = counts.get(place)
        for i in held.get(place) or []:
            i = int(i)
            n = (c or {}).get(i, (c or {}).get(str(i))) if c is not None else None
            if n is None:
                out.setdefault(i, None)
            else:
                out[i] = (out.get(i) or 0) + int(n)
    return out


def _where(held: dict | None, iid: int) -> str | None:
    if not held:
        return None
    if iid in {int(x) for x in held.get("bags") or []}:
        return "bags"
    return "bank" if iid in {int(x) for x in held.get("bank") or []} else None


def _price(prices: dict | None, iid: int) -> dict | None:
    p = (prices or {}).get(iid)
    return {"copper": p["price_copper"], "day": p.get("seen_day")} if p else None


def bags_section(main: Main, prices: dict | None) -> dict:
    bags = reference().get("bags") or {}
    held = [{"item": b["name"], "item_id": int(i), "slots": b["slots"], "where": _where(main.held, int(i)),
             "count": _counts(main.held).get(int(i))}
            for i, b in bags.items() if _where(main.held, int(i))]
    listed = sorted(({"item": b["name"], "item_id": int(i), "slots": b["slots"], "price": p}
                     for i, b in bags.items() if (p := _price(prices, int(i)))),
                    key=lambda x: (-x["slots"], x["price"]["copper"]))
    best = {}
    for x in listed:  # the cheapest of each size, biggest first
        best.setdefault(x["slots"], x)
    out = {"main_holds": held if main.held else "unknown: no bags read for the main",
           "house_cheapest_by_size": list(best.values()) if prices else "unknown: no auction house scan",
           "authority": CLIENT + " (bag sizes); " + OWN + " (holdings, prices)",
           "note": "four bag slots: the alt starts with a 16-slot backpack; price = lowest buyout seen on `day`"}
    return out


def gear_section(cls: str, race: str | None, faction: str, main: Main, prices: dict | None,
                 scan: dict | None) -> tuple[dict, list[dict]]:
    """(the best BoE item per slot and bracket the house lists for the class's levelling weights, the BoE items
    the main holds that the alt can wear): gear.advice with the main's bags and bank as held."""
    from wowstats.gear import advice as gearadvice
    from wowstats.gear import refdata as gearrefdata
    from wowstats.gear import sheets as gearsheets
    from wowstats.gear import tables as geartables

    ref = gearrefdata.reference()
    if not ref.available:
        return {"unknown": ref.why or "no gear reference installed"}, []
    sale = {i: {"price_copper": p["price_copper"], "seen_day": p.get("seen_day"), "seen_days_ago": p.get("days_ago")}
            for i, p in (prices or {}).items()}
    sheet = gearsheets.sheet({"class": cls, "race": race, "faction": faction}, {})
    brackets, send, scoring = [], {}, None
    for lo, hi in BRACKETS:
        try:
            a = gearadvice.advise(ref, sheet, level=hi, limit=40, every=True, held=main.held,
                                  market={"items": sale, "latest": prices or {}, "money_copper": main.gold_copper})
        except geartables.GearError as e:
            return {"unknown": str(e)}, []
        scoring = scoring or {"label": (a.get("scoring") or {}).get("label"),
                              "spec": (a.get("spec") or {}).get("label"), "why": (a.get("spec") or {}).get("why"),
                              "src": (a.get("scoring") or {}).get("source")}
        per: dict = {}
        mine: dict = {}
        for u in a.get("upgrades_all") or []:
            at = int(u.get("level") or 0)
            if not lo <= at <= hi:
                continue
            info = ref.item(u["item_id"]) or {}
            kinds = {s.get("kind") for s in u.get("sources") or []}
            slot = u.get("slot_name")
            if kinds & {"bags", "bank"} and info.get("bind") != "pickup" and \
                    (slot not in mine or (u.get("score") or 0) > mine[slot][1]):
                mine[slot] = ({"item": u["name"], "item_id": u["item_id"], "wear_at": at, "slot": slot,
                               "where": _where(main.held, u["item_id"])}, u.get("score") or 0)
            ah = next((s for s in u.get("sources") or [] if s.get("kind") == "ah" and s.get("price_copper")), None)
            if not ah or info.get("bind") == "pickup":
                continue
            if slot not in per or (u.get("score") or 0) > per[slot][1]:
                per[slot] = ({"slot": slot, "item": u["name"], "item_id": u["item_id"], "wear_at": at,
                              "copper": ah["price_copper"],
                              **({"day": ah["seen_day"]} if ah.get("seen_day") != (scan or {}).get("day") else {})},
                             u.get("score") or 0)
        for r, _s in mine.values():  # the main's best held piece per slot and bracket
            send.setdefault(r["item_id"], r)
        rows = sorted((r for r, _s in per.values()), key=lambda x: x["slot"] or "")
        brackets.append({"levels": [lo, hi], "items": rows, "copper": sum(r["copper"] for r in rows),
                         "gold": price_text(sum(r["copper"] for r in rows))})
    out = {"weights": scoring, "by_bracket": brackets,
           "how": "per slot, the highest-scoring item for the class's levelling weights that the house lists and "
                  "doesn't bind on pickup, wearable in the bracket (wear_at); copper = lowest buyout seen on the "
                  "house's scan day (`house.day`, else the row's `day`); a bracket's copper is every slot bought",
           "authority": "client data (items, binding); " + OWN + " (prices)"}
    if not prices:
        out["unknown"] = "no auction house scan on the account sells to this side: no BoE priced"
    if scan:
        out["house"] = scan
    return out, list(send.values())


# ---------------------------------------------------------------- professions


def _meta_pair(cls: str) -> tuple[list[str], list[dict]]:
    """The class meta's profession statements, and the professions its first one names, in the order named."""
    d = classmeta.describe(cls, None, None, cite=True) or {}
    rows = d.get("professions") or []
    names = sorted(craftdata.NAMES.values(), key=len, reverse=True) + ["Herbalism", "Mining", "Skinning"]
    first = str((rows[0].get("title") if rows else "") or "")
    found = sorted({n for n in names if n.lower() in first.lower()}, key=lambda n: first.lower().index(n.lower()))
    return found[:2], [_statement(r) | {"text": r.get("text")} for r in rows]


def profession_route(line: int, faction: str, main: Main, prices: dict | None, scan: dict | None) -> dict:
    """1 to the cap a level-60 character can train to on Polestar's cheapest route: the materials at the house,
    and the main's counts of each (to send)."""
    reach = max((t["cap"] for t in profcaps.tiers()), default=300)
    have = _counts(main.held)
    who = craftdata.Who(ranks={line: 1}, caps={line: reach}, known={line: set()}, side=faction, prices=prices,
                        auction_faction=(scan or {}).get("faction"),
                        held={"bags": {i: n for i, n in have.items() if n is not None}, "bank": {}} if main.held
                        else None, ids=set(have))
    led = crafting.Ledger(who)
    rt = crafting.cheapest_route(line, 1, reach, who, led)
    rows = led.rows()
    learn_c, learn_unknown = crafting._learn_cost(rt["learn"])
    mats = crafting.mats_summary(rows, who)
    # What the main holds first, then the dearest: a cut (the answer's size) takes the cheapest rows.
    rows = sorted(rows, key=lambda r: (r["item_id"] not in have, r.get("unit_copper") is None,
                                       -(r.get("unit_copper") or 0) * (r.get("need") or 0)))
    return {"to": reach, "complete": rt["complete"], **({"why_incomplete": rt["why"]} if rt.get("why") else {}),
            "mats": [{"item": r["name"], "item_id": r["item_id"], "need": r["need"],
                      **({"unit_copper": r["unit_copper"], "from": r["price_from"]}
                         if r.get("unit_copper") is not None else {}),
                      **({"main_holds": have[r["item_id"]]} if r["item_id"] in have else {})} for r in rows],
            "mats_copper": mats["cost_copper"], "recipes_copper": learn_c,
            "unpriced": (mats["unpriced"] + learn_unknown) or None,
            "craft_hours": round(crafting.route_seconds(rt) / 3600, 1)}


CRAFTS = ("Alchemy", "Blacksmithing", "Enchanting", "Engineering", "Leatherworking", "Tailoring")
GATHERERS = ("Herbalism", "Mining", "Skinning")


def _uses(crafts: set[str]) -> dict[str, int]:
    """gathering profession (or Enchanting's disenchanting) -> how many recipes of `crafts` take a reagent it
    yields (data/alt-reference.json yields: the client's Item subclass of each craft reagent)."""
    made = {k: set(v) for k, v in (reference().get("yields") or {}).items()}
    lines = {craftdata.line_of(c) for c in crafts} - {None}
    out = dict.fromkeys(made, 0)
    for r in (craftdata.reference().get("recipes") or {}).values():
        if r.get("p") in lines:
            ids = {int(i) for i, _n in r.get("r") or []}
            for k, v in made.items():
                if ids & v:
                    out[k] += 1
    return out


def choose_pair(meta: list[str], main_has: list[str]) -> dict:
    """The alt's two professions beside the main's. The class meta's pair when it shares none of the main's;
    else a gatherer whose output the main's crafts take most (recipes counted), with the craft the account has
    no one for that takes that gatherer's output most (the meta's own craft first); the runner-up: the meta's
    pair, else the next gatherer. Each says why with its count."""
    have = set(main_has)
    if meta and not have & set(meta):
        return {"pick": meta,
                "why": f"the class meta's pair; the main has neither ({', '.join(main_has) or 'none read'})",
                "runner_up": None}
    feeds = _uses(have & set(CRAFTS))
    gath = sorted((g for g in GATHERERS if g not in have), key=lambda g: (-feeds.get(g, 0), g))
    if not gath:
        return {"pick": meta, "why": "the main has every gatherer: the class meta's pair", "runner_up": None}
    g = gath[0]
    takes = {c: _uses({c}).get(g, 0) for c in CRAFTS if c not in have}
    craft = next((c for c in meta if c in takes), None) or max(takes, key=lambda c: (takes[c], c), default=None)
    pick = [g] + ([craft] if craft else [])
    why = (f"{g} feeds the main's {' and '.join(sorted(have & set(CRAFTS))) or 'crafts'}: {feeds.get(g, 0)} of "
           f"their recipes take what it gathers; " if feeds.get(g) else f"{g}: the main gathers nothing it yields; ")
    if craft:
        why += (f"{craft}: no one on the account has it (main: {', '.join(main_has)}), "
                f"{takes[craft]} of its recipes take {g}'s output"
                + (" and the class meta names it" if craft in meta else ""))
    second = gath[1] if len(gath) > 1 else None
    runner = ([g, second] if second else None)
    return {"pick": pick, "why": why,
            "meta_pair_duplicates_main": [p for p in meta if p in have] or None,
            "runner_up": runner, "runner_up_why": (f"two gatherers for the main: {g} and {second} "
                                                   f"({feeds.get(second, 0)} of the main's recipes take {second}'s "
                                                   "output); no craft of its own") if runner else None,
            "basis": "recipes: data/craft-reference.json (Polestar Codex, client); what each gatherer yields: the "
                     "client's Item subclass (data/alt-reference.json yields)", "authority": CLIENT}


def profession_section(cls: str, faction: str, main: Main, asked: list[str], prices: dict | None,
                       scan: dict | None) -> dict:
    pair, said = _meta_pair(cls)
    main_has = [str(p.get("name")) for p in main.professions if p.get("name")]
    chosen = {"pick": asked, "why": "asked", "runner_up": None} if asked else choose_pair(pair, main_has)
    picked = chosen["pick"]
    out: dict = {"main_has": [{"profession": p.get("name"), "rank": p.get("rank")} for p in main.professions]
                 or "unknown: no profession read for the main",
                 "class_meta": said or "unknown: no profession statement for the class in the class-meta lane",
                 "class_meta_pair": pair, "planned": picked, "chosen": chosen}
    routes = {}
    for name in picked:
        line = craftdata.line_of(name)
        if line in craftdata.NAMES:
            routes[name] = profession_route(line, faction, main, prices, scan)
        else:
            routes[name] = "a gathering profession: no craft route, nothing to prepare but the trainer's fee"
    out["routes"] = routes
    out["routes_how"] = ("Polestar's route 1 to the top cap at the house's prices (unit_copper, from: ah = the "
                         "account's scan, or vendor; no unit_copper: unpriced); main_holds: the main's count (bags "
                         "and bank); the main's materials first, then the dearest")
    return out


# ---------------------------------------------------------------- route


def _dungeons(level: int, side: str) -> list[str]:
    """The dungeons Polestar lists for the level (floor to top), none whose way in stands in the other side's
    capital (as alt's character_summary lists them)."""
    from wowstats.plan import dungeonview as D
    from wowstats.plan import vsguide as V

    places = route.places()
    return [x["name"] for x in sorted(D.areas().values(), key=lambda x: (x.get("levels") or [0])[0])
            if V.fits(x, level) and not D.enemy_city(places, x, side)]


def route_section(cls: str, faction: str) -> dict:
    ref = route.reference()
    if not ref.available:
        return {"unknown": ref.why or "no route reference installed"}
    side = ref.levels.get(faction) or {}
    rows, total = [], 0.0
    for lo, hi in BRACKETS:
        guides, secs = [], 0
        for lv in range(lo, hi + (1 if hi < classguide.MAX_LEVEL else 0)):
            x = ref.level(lv, faction, cls) or {}
            secs += x.get("expected_s") or 0
            title = ref.title((side.get(str(lv)) or {}).get("guide"))
            if title and title not in guides:
                guides.append(title)
        dungeons: list[str] = []
        for lv in range(lo, hi + 1):
            dungeons += [d for d in _dungeons(lv, faction) if d not in dungeons]
        rows.append({"levels": [lo, hi], "hours": round(secs / 3600, 1), "guides": guides, "dungeons": dungeons})
        total += secs / 3600
    return {"by_bracket": rows, "hours_to_60": round(total, 1),
            "f": "sum of each level's median over the side's starting-race routes for the class, 1 to 60",
            "authority": POLESTAR, "src": SRC_ROUTE, "basis": route.NOTE,
            "dungeons_how": "Polestar's dungeons that fit a level of the bracket (floor to top), the side's"}


# ---------------------------------------------------------------- the plan


def plan(cls: str, race: str | None, faction: str, main: Main, house: dict, professions: list[str]) -> dict:
    prices, scan = house.get("prices"), house.get("scan")
    gear, gear_send = gear_section(cls, race, faction, main, prices, scan)
    bags = bags_section(main, prices)
    prof = profession_section(cls, faction, main, professions, prices, scan)
    train = training_gold(cls, race, faction)
    ride = riding_gold()
    first_bags = (bags["house_cheapest_by_size"][0]["price"]["copper"] * 4
                  if isinstance(bags["house_cheapest_by_size"], list) and bags["house_cheapest_by_size"] else None)
    gear_c = sum(b["copper"] for b in gear.get("by_bracket") or [])
    prof_c = sum((r.get("mats_copper") or 0) + (r.get("recipes_copper") or 0)
                 for r in prof["routes"].values() if isinstance(r, dict))
    rides = {f"riding_{t['level']}": t["copper"] for t in ride["tiers"]}
    parts = {"training": train["copper"], **rides, "boe_gear": gear_c, "profession_mats": prof_c,
             **({"bags": first_bags} if first_bags is not None else {})}
    total = sum(parts.values())
    # When each part is needed: at the start (bags, the first brackets), by each bracket (training, gear), at a
    # riding tier's level; what's due by a level is the sum up to it.
    due: dict[int, int] = {}
    for b in train["by_bracket"]:
        due[b["levels"][0]] = due.get(b["levels"][0], 0) + b["copper"]
    for b in gear.get("by_bracket") or []:
        due[b["levels"][0]] = due.get(b["levels"][0], 0) + b["copper"]
    for t in ride["tiers"]:
        due[t["level"]] = due.get(t["level"], 0) + t["copper"]
    due[1] = due.get(1, 0) + (first_bags or 0) + prof_c
    when, run = [], 0
    for lv in sorted(due):
        run += due[lv]
        when.append({"by_level": lv, "copper": due[lv], "so_far_copper": run, "so_far": price_text(run)})
    gold = {"training": train, "riding": ride, "parts_copper": parts, "total_copper": total, "when": when,
            "total": price_text(total),
            "f": " + ".join(parts) + " = " + " + ".join(str(v) for v in parts.values()) + f" = {total} copper",
            "main_gold_copper": main.gold_copper,
            "main_gold": price_text(main.gold_copper) if main.gold_copper is not None
            else "unknown: no gold read for the main",
            **({"main_covers": main.gold_copper >= total} if main.gold_copper is not None else {}),
            "note": "riding_40 and riding_60: each tier's training with its mount, due at its level; when: what is "
                    "due by each level (a bracket's training and gear at its first level, bags and profession "
                    "materials at 1), so_far its running sum; bags: four of the biggest the house lists at its "
                    "cheapest; boe_gear: every bracket's slots bought, the most it takes (quest rewards replace "
                    "many)"}
    mats_send = []
    for name, r in prof["routes"].items():
        for m in r.get("mats") or [] if isinstance(r, dict) else []:
            if "main_holds" in m:
                mats_send.append({"item": m["item"], "item_id": m["item_id"], "count": m["main_holds"], "for": name,
                                  "need": m["need"]})
    # A copy: the size cut (tools.fit, after a deepcopy that keeps shared lists shared) would cut both.
    send = {"bags": [dict(b) for b in bags["main_holds"]] if isinstance(bags["main_holds"], list) else [],
            "gear": gear_send, "mats": mats_send,
            "gold": {"suggest_copper": total, "f": "gold.total_copper"},
            "how": "what the main holds that the alt can use, by mail on the same realm; gear only when it doesn't "
                   "bind on pickup (an item the main wore is bound: check before mailing)"}
    if not main.held:
        send["unknown"] = "no bags or bank read for the main: what it can send isn't known"
    return {"race": race_section(cls, faction, race), "levelling": levelling_section(cls),
            "speed": speed_section(cls, faction), "send": send, "gold": gold, "bags": bags, "gear": gear,
            "professions": prof, "route": route_section(cls, faction)}


# ---------------------------------------------------------------- the ask

# class_guide's `alt`: a class not made yet (wowstats.mcp.alttools.prealt_answer).
SCHEMA = {
    "type": "object",
    "description": "A pre-alt: a class not made yet, levelled next to the main (`char`, default the last one "
                   "seen). The answer is the plan to level it: race pick and racials, spec and talent order, what "
                   "makes the class fast or slow, what the main should send and the gold to set aside (priced "
                   "at the account's house), professions beside the main's, and the route by bracket.",
    "properties": {
        "class": {"type": "string", "description": "E.g. Warlock."},
        "race": {"type": "string", "description": "Optional: one race to look at. Default: every race the side "
                                                  "can make the class with."},
        "faction": {"type": "string", "enum": ["Alliance", "Horde"],
                    "description": "Default: the main's side (alts share the realm)."},
        "professions": {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 40},
                        "description": "Optional: the alt's two professions. Default: the class meta's pair."},
    },
    "required": ["class"],
}


class AskError(ValueError):
    """The pre-alt's description doesn't hold (the message says what to send)."""


def parse(spec, main_faction: str | None) -> tuple[str, str | None, str, list[str]]:
    """(class token, race name or None, faction, professions) from class_guide's `alt`."""
    if not isinstance(spec, dict):
        raise AskError("alt is an object: {class, race?, faction?, professions?}")
    cls = classguide.token(spec.get("class"))
    if not cls:
        raise AskError("alt.class is one of " + ", ".join(x.title() for x in classguide.CLASSES))
    races = reference().get("races") or {}
    race = None
    sides = {"Alliance", "Horde"}
    if spec.get("race"):
        hits = [r for r in races.values() if race_key(r["race"]) == race_key(spec["race"])
                or race_key(r["name"]) == race_key(spec["race"])]
        if not hits:
            raise AskError("alt.race is one of " + ", ".join(sorted({r["name"] for r in races.values()})))
        race, sides = hits[0]["race"], {r["faction"] for r in hits}
    fac = str(spec.get("faction") or "").strip().title() or None
    if fac and fac not in ("Alliance", "Horde"):
        raise AskError("alt.faction is Alliance or Horde")
    fac = fac or (main_faction if main_faction in sides else None) or (next(iter(sides)) if len(sides) == 1 else None)
    if not fac:
        raise AskError("alt.faction: say Alliance or Horde (no main's side read)")
    if race and fac not in sides:
        raise AskError(f"alt.race: a {spec['race']} plays {' or '.join(sorted(sides))}")
    profs = []
    for p in spec.get("professions") or []:
        line = craftdata.line_of(str(p).strip())
        name = craftdata.NAMES.get(line) if line else None
        name = name or next((n for n in ("Herbalism", "Mining", "Skinning") if n.lower() == str(p).strip().lower()),
                            None)
        if not name:
            raise AskError(f"alt.professions: {p!r} isn't a profession")
        profs.append(name)
    return cls, race, fac, profs
