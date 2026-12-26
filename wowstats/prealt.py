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
- levelling: the class path's build in one order, the spec's tree first (classes lane), the guides' builds,
  the class's spec statements; the rules in force ride beside (alttools);
- speed: every class's Polestar route time on the side, this class's rank,
  and the classes lane's solo statements (downtime, pet, self-heal);
- prepare: plain bags (the client's container subclass Bag; a soul, herb or reagent bag only for the class or
  profession that uses it) the main holds, the house lists or the main crafts (its recipes, its materials first,
  the rest and a missing recipe at the house: the cheaper of making and buying), and a Warlock's soul bag;
  gear per bracket from quest rewards and dungeon drops first (wowstats.gear.advice), a house BoE only where it
  scores above them, bought by score per gold within the main's gold; the alt's professions' materials (the
  cheapest route, wowstats.crafting, each count's formula) against the main's counts; gold to set aside
  (training per rank from wowstats.spending's chain, riding at 40 and 60 from the KB's riding rules, a Warlock's
  or Paladin's from its class mount quests, unknown where the chain's cost is), and the "send" list: what the
  main holds that the alt can use, its gold beside the total;
- class quests: the class's own quests the side can't take (forever-db's side and race masks, datamined);
- professions: the main's, and the class meta's pair (KB class-meta lane), a meta profession the main has kept
  when it makes class gear that binds on pickup (client ItemSparse), the other place to a gatherer that feeds
  the account's crafts;
- route: Polestar's guides and the dungeons by bracket, hours per bracket
  and to 60 at Polestar's route pace for the side and class.

The answer is the same for every call until the account's data changes, so
the MCP keeps it (reads._cached) and builds it on the first ask.
"""

from __future__ import annotations

import functools
import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from wowstats import alt as altmod
from wowstats import classguide, classmeta, craftdata, crafting, profcaps, route, spending, talents
from wowstats.gear.tables import DROP_SOME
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
# The last bracket is scored at 59, the last level the levelling weights cover: at 60 the gear advice takes the
# level-60 raid weights (armour 0, hit at its raid value), and a cloth caster robe with hit won an Enhancement
# Shaman's chest over mail.
LEVELLING_TOP = classguide.MAX_LEVEL - 1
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
    sheet: dict | None = None  # gearsheets.sheet: professions with caps, the recipes known


def crafter(main: Main, prices: dict | None, scan: dict | None, faction: str) -> craftdata.Who:
    """The main as a crafter (crafting.who_from): its ranks, the recipes it knows (unknown when the sheet lists
    none), its bags and bank, the account's house."""
    sheet = {**(main.sheet or {"professions": main.professions}), "faction": faction}
    return crafting.who_from(sheet, main.held, {"latest": prices or {}, "scan": scan or {}})


def _makers_of(item_id: int) -> list[tuple[int, dict]]:
    """The recipes that make an item (data/craft-reference.json), indexed once per reference."""
    recipes = craftdata.reference().get("recipes") or {}
    with _lock:
        got = _cache.get("makers")
        if got is None or got[0] is not recipes:
            idx: dict[int, list] = {}
            for sp, r in recipes.items():
                if r.get("i"):
                    idx.setdefault(int(r["i"]), []).append((int(sp), r))
            got = _cache["makers"] = (recipes, idx)
    return got[1].get(int(item_id), [])


def craft_way(item_id: int, count: int, who: craftdata.Who, codex: bool = False,
              unknown_source: bool = False) -> dict | None:
    """The cheapest way the main makes `count` of an item: a recipe of a profession it has at the rank the recipe
    asks, the materials from its bags and bank first (a bolt or leather it can make from what it holds, made),
    the rest at the house (`day`) or a vendor, and the recipe's price when the main isn't known to have it (its
    pattern at the house or a vendor, or the trainer). None when the main can't make it. `codex`: a pattern sold by
    a vendor only Polestar's Codex knows counts too (crafting.recipe_state: a soul bag's pattern in Tanaris).
    `unknown_source`: a recipe whose pattern no source in the data teaches is priced too, its `learn` saying the
    source unknown and `copper` None (`mats_copper` the materials alone). The materials are booked by
    crafting.book_reagents, the professions tool's costing: a reagent made on a cooldown (Mooncloth) is said in
    `reagent_cooldowns`, with buying it as the other way."""
    best = None
    for spell, r in _makers_of(item_id):
        line, rank = r.get("p"), who.ranks.get(r.get("p")) or 0
        if not rank:
            continue
        rs = crafting.recipe_state(line, spell, who, codex=codex)
        sel = rs.get("selected") or {}
        own = rs["state"] in ("known", "in_bags")
        if rs["known"] is False and not sel and not (unknown_source and rs.get("pattern")):
            continue  # not known and nothing in the data teaches it
        if rank < (sel.get("skill") or rs.get("trainer_skill") or r.get("y") or 0):
            continue
        crafts = -(-count // (r.get("n") or 1))
        led = crafting.Ledger(who)
        between, cds = crafting.book_reagents(r, crafts, led, {i: sp[0] for i, sp in crafting._makers(line, who).items()
                                                              if i != item_id})
        rows = led.rows()
        # Every unit to buy at the house's price, past the units its newest scan listed too (`house_listed` says
        # how many it had: the rest may cost more).
        costs = [0 if not x.get("buy_up_to") else (x["unit_copper"] * x["buy_up_to"]
                                                   if x.get("unit_copper") is not None else None) for x in rows]
        mats = None if None in costs else sum(costs)
        learn = None if own else {"kind": sel.get("kind"), "copper": sel.get("copper"),
                                  **({"pattern": sel["pattern"], "pattern_item_id": sel["pattern_item_id"]}
                                     if sel.get("pattern") else {}),
                                  **({"day": sel["seen_day"]} if sel.get("seen_day") else {}),
                                  "if": "the main doesn't know it" if rs["known"] is None else "not known"}
        if learn and not sel:  # a pattern no source in the data teaches (Pattern: Felcloth Bag)
            learn = {"kind": None, "copper": None, "pattern": rs.get("pattern"),
                     "source": "unknown: no trainer, vendor, drop or auction house listing for the pattern in the "
                               "data", "if": learn["if"]}
        learn_c = 0 if own else sel.get("copper")
        total = None if mats is None or learn_c is None else mats + learn_c
        way = {"recipe": r.get("name"), "spell": spell, "profession": craftdata.NAMES.get(line), "crafts": crafts,
               "known": {"known": True, "in_bags": "pattern in the bags"}.get(rs["state"], rs["known"]),
               "mats": [{"item": x["name"], "item_id": x["item_id"], "need": x["need"],
                         "held": (x.get("bags") or 0) + (x.get("bank") or 0), "buy": x.get("buy_up_to"),
                         **({"unit_copper": x["unit_copper"], "from": x["price_from"]}
                            if x.get("unit_copper") is not None else {}),
                         **({"day": x["seen_day"]} if x.get("seen_day") else {}),
                         **({"house_listed": x["ah_listed"]} if x.get("beyond_listed") else {})} for x in rows],
               **({"made_on_the_way": [{"recipe": (craftdata.recipe(b["spell"]) or {}).get("name"),
                                        "crafts": b["count"]} for b in between]} if between else {}),
               **({"reagent_cooldowns": cds} if cds else {}),
               "mats_copper": mats, **({"learn": learn} if learn else {}), "copper": total,
               **({"unit_copper": total // count} if total is not None else {}),
               **({"unpriced": [x["name"] for x, c in zip(rows, costs, strict=True) if c is None]}
                  if mats is None else {})}
        if best is None or (total is not None and (best["copper"] is None or total < best["copper"])):
            best = way
    return best


def buy_or_craft(buy_copper: int | None, way: dict | None) -> str | None:
    """"craft" when the main makes it for less than the house asks (or the house lists none), "buy" when the house
    is cheaper, None when neither is priced."""
    craft = (way or {}).get("copper")
    if craft is None:
        return "buy" if buy_copper is not None else None
    return "craft" if buy_copper is None or craft < buy_copper else "buy"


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


def tree_first(cls: str) -> list[dict]:
    """The class path's build (the points the guides agree on) in one coherent order: the spec's tree first, then
    each other tree in the order the path first enters it, each tree's own points in the path's order. The path's
    per-point median levels hop between trees (an Enhancement Shaman's Tidal Focus at 32, Concussion at 50 between
    Enhancement points), a mix no guide plays; a tree's row gates count that tree's points only, so keeping each
    tree's order keeps every pick legal (classguide.check_path).

    One point a level from 10: a talent of one rank (an ability or a key passive: Mortal Strike) goes at the first
    level its row allows given the points spent (talentgen.legal_space: 5 points a row in its tree, its arrow's
    source maxed), ahead of the multi-rank points of the same tree the path put before it. The path's own order
    had the Warrior's Mortal Strike at 42 though its 30th Arms point came at 39 (owner's review, 2026-12-20)."""
    from wowstats import talentgen

    p = classguide.path(cls)
    got = classguide.picks(cls)
    trees = list(dict.fromkeys([p.get("tree"), *(x["tree"] for x in got)]))
    left = [x for t in trees for x in got if x["tree"] == t]
    out, ranks = [], {}
    lv = 10
    while left:
        take = 0
        for i, x in enumerate(left[1:], 1):
            if x["tree"] != left[0]["tree"]:
                break
            if x.get("max") == 1 and not ranks.get(x["talent"]) and not talentgen.legal_space(
                    cls, lv, ranks)["talents"].get(x["talent"], {}).get("why_not", [None]):
                take = i
                break
        x = left.pop(take)
        ranks[x["talent"]] = ranks.get(x["talent"], 0) + 1
        out.append({**x, "level": lv, "rank": ranks[x["talent"]]})
        lv += 1
    return out


def levelling_section(cls: str) -> dict:
    p = classguide.path(cls)
    if not p:
        return {"unknown": f"no levelling path for {cls.title()} in the classes lane"}
    guides = classguide.reference_guides(cls)
    return {"spec": p.get("spec"), "build": p.get("split"), "talent_order": _runs(tree_first(cls)),
            "talent_order_how": "one line per run of points: levels, talent, the rank reached of its max, tree; one "
                                "point a level from 10; the build's points with the spec's tree filled first, then "
                                "the other trees (tree_first)",
            "path_source": {"authority": _auth(p.get("source_type")), "src": p.get("source_url"),
                            "date": p.get("date"), "confidence": p.get("confidence")},
            "reference_label": "the points most guides take (path_source), ordered tree by tree; no single guide's "
                               "own order",
            **({"guides_disagree": {"builds": {g["site"]: g["build"] for g in guides.get("guides") or []},
                                    "split_on": str(p.get("based_on") or "").split("They split on ")[-1].rstrip(".")
                                    if "They split on" in str(p.get("based_on") or "") else None}}
               if guides.get("guides") else {}),
            "spec_statements": [_statement(s) for s in classguide.statements(cls, "spec")],
            "respec": [_statement(s) for s in classguide.statements(cls, "respec")]}


# ---------------------------------------------------------------- speed


def speed_section(cls: str, faction: str) -> dict:
    tot = route.reference().class_totals(faction)
    order = list(tot)
    rows = [{"class": c.title(), "hours": round(v["expected_s"] / 3600, 1)} for c, v in tot.items()]
    out: dict = {"route_hours_by_class": rows, "authority": POLESTAR, "src": SRC_ROUTE, "basis": "route.basis"}
    if cls in tot:
        out["rank"] = f"{order.index(cls) + 1} of {len(order)} on the {faction} side (1 = fastest)"
    solo = [_statement(s) for s in classguide.statements(cls, "solo")]
    out["solo"] = solo or "unknown: no solo statement for the class in the classes lane"
    return out


# ---------------------------------------------------------------- class quests on one side only

SIDE_BIT = {"Alliance": 1, "Horde": 2}
SRC_QUEST_GATES = ("forever-db's quest table (data/forever-reference.json gear_quests and quest_gates: side, race "
                   "and class masks)")
SRC_QUEST_PLACES = ("data/quest-places.json.gz (forever-db's quest sides and spawns, Polestar's guides placing the "
                    "givers)")


def _class_quest_ids(cls_bit: int) -> set[int]:
    """The class's own quests below level 60: those whose class mask is this class alone (forever-db gates them
    only when they reward gear), and every quest of the same name the gates don't give to another class (the
    chain's other steps carry no gate: Call of Water has twelve ids, two gated)."""
    from wowstats import forever

    d = forever.data()
    quests = d.get("quests") or {}
    gated = {int(q) for q in set(d.get("gear_quests") or {}) | set(d.get("quest_gates") or {})
             if forever.quest_gates(q)[2] == cls_bit}
    names = {(quests.get(str(q)) or [None])[0] for q in gated} - {None}
    out = set()
    for q, info in quests.items():
        if info and info[0] in names and forever.quest_gates(q)[2] in (0, cls_bit):
            req = (info + [None, None, None])[2]
            if (req or 0) < classguide.MAX_LEVEL:
                out.add(int(q))
    return out


def _quest_side(q: int, faction: str) -> tuple[bool, str]:
    """(this side can take it, from which data): quest-places' side (forever-db, `s`: 0 both, 1 Alliance,
    2 Horde), else forever-db's gates (side and race masks)."""
    from wowstats import forever, questplaces

    mine = SIDE_BIT.get(faction, 0)
    row = (questplaces.data().get("quests") or {}).get(str(q))
    if row and row.get("s") is not None:
        return (row["s"] == 0 or row["s"] == mine), "quest-places"
    side, rmask, _c = forever.quest_gates(q)
    races = sum({classguide.RACE_BIT[race_key(r["race"])] for r in races_of(faction)
                 if race_key(r["race"]) in classguide.RACE_BIT}) | classguide.SKYBORNE_BITS.get(faction.lower(), 0)
    return (side in (0, 3) or bool(side & mine)) and (not rmask or bool(rmask & races)), "gates"


def _both_sides(q: int) -> bool:
    """forever-db opens the quest to both sides (quest-places' `s` 0, else the gates' side 0 or 3): a Warlock's
    Orb of Soran'ruk from Doan Karhan in the Barrens is the Alliance's too."""
    from wowstats import forever, questplaces

    row = (questplaces.data().get("quests") or {}).get(str(q))
    if row and row.get("s") is not None:
        return row["s"] == 0
    return forever.quest_gates(q)[0] in (0, 3)


def _giver(q: int) -> dict | None:
    """The quest's first giver: its name and zone (quest-places, Polestar's guides placing it, else forever-db's
    spawns)."""
    from wowstats import forever, questplaces

    row = (questplaces.data().get("quests") or {}).get(str(q)) or {}
    for kind, gid, place in row.get("g") or []:
        name = forever.npc_name(gid) if kind == "n" else (questplaces.data().get("objects") or {}).get(str(gid))
        zone = next((forever.ui_map(u) for u, _x, _y in (place or {}).get("p") or []), None)
        return {"giver": name or f"{'npc' if kind == 'n' else 'object'} {gid}", **({"zone": zone} if zone else {}),
                "authority": "guide" if (place or {}).get("via") == "guide" else "datamined"}
    return None


def class_quests(cls: str, faction: str) -> dict:
    """The class's own quests to level 59, per side: the chains this side takes (`this_side`, each with its quest
    ids, levels and first giver) and the ones only the other side gets (`other_side_only`: no quest of the same
    name for this side; a Dwarf Shaman has no Da Voodoo). A quest's side is forever-db's (quest-places' `s`, else
    the gates' side and race masks): datamined; the client's tables hold no quest races. A Dwarf Shaman's Call of
    Fire, Water and Air are their own Alliance quests (94466...), not the Horde's 1525 or 1531."""
    from wowstats import forever

    bit = next((b for b, c in talents.CLASS_BITS.items() if c == cls), None)
    if bit is None:
        return {"unknown": f"no class bit for {cls.title()}"}
    quests = forever.data().get("quests") or {}
    mine: dict[str, list] = {}
    theirs: dict[str, list] = {}
    for q in sorted(_class_quest_ids(bit)):
        name, level, req = ((quests.get(str(q)) or []) + [None, None, None])[:3]
        ok, _how = _quest_side(q, faction)
        (mine if ok else theirs).setdefault(name, []).append((q, level, req))

    def chain(name: str, qs: list) -> str:
        lv = sorted({x[1] for x in qs if x[1]})
        first = min(qs, key=lambda x: (x[2] or 0, x[0]))
        g = _giver(first[0])
        return (f"{name} (level {lv[0] if lv else '?'}{f'-{lv[-1]}' if len(lv) > 1 else ''}, from {first[2] or 1}"
                + (f"; giver {g['giver']}" + (f" ({g['zone']})" if g.get("zone") else "") if g else "")
                + ("; both sides" if all(_both_sides(x[0]) for x in qs) else "")
                + f"; quest{'s' if len(qs) > 1 else ''} {', '.join(str(x[0]) for x in qs)})")

    def order(d: dict) -> list[str]:
        return [chain(n, qs) for n, qs in sorted(d.items(), key=lambda kv: (min(x[2] or 0 for x in kv[1]), kv[0]))]

    other = {n: qs for n, qs in theirs.items() if n not in mine}
    return {"this_side": order(mine), "other_side_only": order(other), "side": faction,
            "authority": "datamined", "src": f"{SRC_QUEST_PLACES}; {SRC_QUEST_GATES}",
            "givers_authority": "guide (Polestar's guides place the giver), else datamined (forever-db spawns)",
            "how": f"the class's own quests below level 60 (forever-db's class mask, and the quests of the same name "
                   f"no other class's mask claims), split by side: this_side the {faction} side takes, "
                   "other_side_only none of the same name open to it",
            "note": "\"both sides\": forever-db opens every quest of the chain to either side; "
                    "sides are forever-db's (datamined from the server); the client's tables "
                    "hold no quest races, so "
                    "no client-data check exists; a guide saying the same is a second source, not a stronger one"}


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
        rows.append({"levels": [lo, hi], "ranks": n, "copper": c, **(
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


def _class_riding(cls: str, race: str | None, faction: str, skill: int) -> dict | None:
    """The class mount quest that teaches this riding rank (KB rule riding.class_quests: Blizzard's Forever
    hotfixes of 9 and 25 Nov 2026 and the client's PlayerCondition), for the side and, when one is asked, the
    race; None for a class without one."""
    rule = kbrules.static_rule("riding.class_quests") or {}
    for row in (rule.get("value") or {}).get("routes") or []:
        if row.get("cls") != cls.upper() or row.get("skill") != skill or row.get("faction", faction) != faction:
            continue
        if race and row.get("races") and race_key(race) not in {race_key(r) for r in row["races"]}:
            continue
        src = row.get("riding_source") or rule.get("source_url")
        return {"quest": row.get("name"), "quest_id": row.get("quest_id"),
                "remaining_copper": row.get("remaining_copper"), "src": src,
                # The authority of the rule's own source for this URL (its `type`), else the rule's.
                "authority": _auth(next((x.get("type") for x in rule.get("sources") or [] if x.get("url") == src),
                                        None) or rule.get("source_type")),
                "rule": {"name": "riding.class_quests", "says": rule.get("statement"), "date": rule.get("date"),
                         "src": rule.get("source_url")}}
    return None


def riding_gold(cls: str | None = None, race: str | None = None, faction: str | None = None) -> dict:
    """Each riding tier's gold: its training and mount (KB riding rules), or nothing for a class whose mount quest
    teaches it (riding.class_quests: Warlock and Paladin). A quest whose own cost the data doesn't hold (the
    level-60 epic mount chains, gold and materials) says it unknown, with the trainer's price as the other way."""
    m = F.mount_facts(_Rules())
    rows = []
    for t in m.get("tiers") or []:
        need = t["training_copper"] + (0 if t.get("comes_with_mount") else (t.get("vendor_mount_copper") or 0))
        src = t.get("source") or {}
        row = {"level": t["level"], "name": t["name"], "copper": need, "gold": price_text(need, "exact"),
               "comes_with_mount": t.get("comes_with_mount"), "authority": _auth(src.get("label") or
                                                                                 src.get("source_type")),
               "src": src.get("source_url")}
        q = _class_riding(cls, race, faction, t.get("skill")) if cls and faction and t.get("skill") else None
        if q:
            left = q.pop("remaining_copper")
            row = {**row, "copper": left, "gold": price_text(left, "exact") if left is not None else
                   f"unknown (class quest chain), trainer alternative {price_text(need)}", "comes_with_mount": True,
                   "class_quest": q, "authority": q["authority"], "src": q["src"],
                   "trainer_copper": need,
                   **({} if left is not None else {
                       "quest_cost": "unknown: the class quest teaches the riding and waives the trainer's fee; "
                                     "the chain asks gold and materials the data doesn't price (trainer_copper: "
                                     "the other way)"})}
        rows.append(row)
    disc = m.get("discount") or {}
    return {"tiers": rows, "copper": sum(r["copper"] or 0 for r in rows),
            **({"copper_complete": False} if any(r["copper"] is None for r in rows) else {}),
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


BAG_SLOTS = 4  # the alt's four bag slots beside its backpack
# A bag that holds one family of items (data/alt-reference.json `kind`, the client's Item class and subclass) is for
# the class or profession that carries it; only a plain bag ("bag") holds anything and counts for the four slots.
BAG_USERS = {"soul": {"class": "WARLOCK", "holds": "soul shards"},
             "quiver": {"class": "HUNTER", "holds": "arrows"}, "ammo": {"class": "HUNTER", "holds": "bullets"},
             "herb": {"profession": ("Herbalism",), "holds": "herbs"},
             "enchanting": {"profession": ("Enchanting",), "holds": "enchanting materials"},
             "mining": {"profession": ("Mining",), "holds": "ore and stone"},
             "skinning": {"profession": ("Skinning",), "holds": "leather and hides"},
             "engineering": {"profession": ("Engineering",), "holds": "engineering parts"},
             "reagent": {"profession": ("Alchemy", "Blacksmithing", "Enchanting", "Engineering", "Leatherworking",
                                        "Tailoring"), "holds": "crafting reagents"}}


def bag_for(kind: str, cls: str, professions: list[str]) -> str | None:
    """Who a bag of this kind is for, when the alt is one of them: "bag" for every character, a special bag for its
    class or one of its professions. None: the alt can't use it."""
    if kind == "bag":
        return "any character"
    u = BAG_USERS.get(kind) or {}
    if u.get("class") == cls:
        return f"{cls.title()}: {u['holds']}"
    hit = next((p for p in u.get("profession") or () if p in professions), None)
    return f"{hit}: {u['holds']}" if hit else None


def _special_pick(house: int | None, way: dict) -> dict:
    """A class or profession bag (a Warlock's Felcloth Bag): buy_or_craft, and when the only unknown of the craft
    is where the pattern comes from, the materials against the house's price with that condition said."""
    learn = way.get("learn") or {}
    if way.get("copper") is None and way.get("mats_copper") is not None and learn.get("source"):
        cheaper = house is None or way["mats_copper"] < house
        return {"pick": "craft" if cheaper else "buy",
                "pick_if": (f"the main learns {learn.get('pattern') or 'the pattern'} (its source: unknown in the "
                            f"data): materials {price_text(way['mats_copper'])}"
                            + (f" against {price_text(house)} at the house" if house is not None else ""))}
    return {"pick": buy_or_craft(house, way)}


BAG_PICK_F = ("over the sizes no bigger bag undercuts, the one before the steepest rise in gold per added slot "
              "((four - the smaller's four) / (4 x added slots)), within the main's gold; upgrade: the next size")


def bag_pick(by_size: list[dict], gold: int | None) -> tuple[dict | None, dict | None]:
    """(the four bags to set aside, the next size up as an upgrade): over the sizes no bigger bag undercuts, the
    size before the steepest rise in gold per added slot (Runecloth Bags at 1g 24s for 4 x 14, where four
    Traveler's Backpacks for 2 more slots each cost 88g 76s), kept within the main's gold. Each row gets
    `per_slot`, its four's copper over their slots."""
    rows = sorted((x for x in by_size if x.get("copper") is not None), key=lambda x: x["slots"])
    frontier: list[dict] = []
    for x in rows:  # smallest first: a bigger bag as cheap or cheaper drops the smaller ones
        while frontier and frontier[-1]["copper"] >= x["copper"]:
            frontier.pop()
        frontier.append(x)
    if not frontier:
        return None, None
    for x in frontier:
        x["per_slot"] = round(x["copper"] / (BAG_SLOTS * x["slots"]))
    steps = [frontier[0]["copper"] / (BAG_SLOTS * frontier[0]["slots"])] + [
        (b["copper"] - a["copper"]) / (BAG_SLOTS * (b["slots"] - a["slots"]))
        for a, b in zip(frontier, frontier[1:], strict=False)]
    k = len(frontier) - 1
    if len(steps) > 1:  # the steepest rise: step i+1 over step i, the pick is frontier[i]
        k = max(range(len(steps) - 1), key=lambda i: steps[i + 1] / max(steps[i], 1e-9))
    if gold is not None:
        while k > 0 and frontier[k]["copper"] > gold:
            k -= 1
    pick = frontier[k]
    nxt = frontier[k + 1] if k + 1 < len(frontier) else None
    up = ({"slots": nxt["slots"], "item": nxt["item"], "copper": nxt["copper"],
           "four": price_text(nxt["copper"]), "extra_copper": nxt["copper"] - pick["copper"],
           "extra": price_text(nxt["copper"] - pick["copper"]),
           "copper_per_added_slot": round(steps[k + 1]),
           **({"fits_gold": nxt["copper"] <= gold} if gold is not None else {})} if nxt else None)
    return pick, up


def bags_section(main: Main, prices: dict | None, who: craftdata.Who | None = None, cls: str = "",
                 professions: list[str] | None = None) -> dict:
    allbags = reference().get("bags") or {}
    profs = list(professions or [])
    bags = {i: b for i, b in allbags.items() if b.get("kind", "bag") == "bag"}
    special = {i: b for i, b in allbags.items() if b.get("kind", "bag") != "bag" and bag_for(b["kind"], cls, profs)}
    held = [{"item": b["name"], "item_id": int(i), "slots": b["slots"], "where": _where(main.held, int(i)),
             "count": _counts(main.held).get(int(i)), **({"kind": b["kind"], "for": bag_for(b["kind"], cls, profs)}
                                                         if b.get("kind", "bag") != "bag" else {})}
            for i, b in {**bags, **special}.items() if _where(main.held, int(i))]
    listed = sorted(({"item": b["name"], "item_id": int(i), "slots": b["slots"], "price": p}
                     for i, b in bags.items() if (p := _price(prices, int(i)))),
                    key=lambda x: (-x["slots"], x["price"]["copper"]))
    best: dict = {}
    for x in listed:  # the cheapest of each size, biggest first
        best.setdefault(x["slots"], x)
    # Bags the main can make: four of each, from what it holds and the house's prices, beside the house's price.
    crafted = []
    for i, b in bags.items() if who else ():
        way = craft_way(int(i), BAG_SLOTS, who)
        if way and way["copper"] is not None:  # a bag whose materials the house doesn't price: left out
            p = _price(prices, int(i))
            buy = p["copper"] * BAG_SLOTS if p else None
            crafted.append({"item": b["name"], "item_id": int(i), "slots": b["slots"], "craft": way,
                            "house_copper": buy, **({"house_day": p["day"]} if p else {}),
                            "pick": buy_or_craft(buy, way)})
    crafted.sort(key=lambda x: (-x["slots"], x["craft"]["copper"] is None, x["craft"]["copper"] or 0))
    crafted = [c for k, c in enumerate(crafted) if not k or crafted[k - 1]["slots"] != c["slots"]]  # each size's best
    # Per size, the cheaper of four bought (the house's cheapest of the size) and four made (the main's cheapest).
    by_size = []
    for slots in sorted({*best, *(c["slots"] for c in crafted if c["craft"]["copper"] is not None)}, reverse=True):
        b = best.get(slots)
        c = next((x for x in crafted if x["slots"] == slots and x["craft"]["copper"] is not None), None)
        buy = b["price"]["copper"] * BAG_SLOTS if b else None
        how = buy_or_craft(buy, c and c["craft"])
        pick = c if how == "craft" else b
        by_size.append({"slots": slots, "pick": how, "item": pick["item"], "item_id": pick["item_id"],
                        "copper": c["craft"]["copper"] if how == "craft" else buy,
                        **({"buy": {"item": b["item"], "copper": buy, "day": b["price"]["day"]}} if b else {}),
                        **({"craft": {"item": c["item"], "copper": c["craft"]["copper"],
                                      **({"cooldowns": [x["say"] for x in c["craft"]["reagent_cooldowns"]]}
                                         if c["craft"].get("reagent_cooldowns") else {})}} if c else {})})
    gold = main.gold_copper
    chosen, upgrade = bag_pick(by_size, gold)
    # The special bags for this alt (a Warlock's soul bags, a herbalist's herb bags), per kind: the biggest the main
    # can make (a pattern a vendor sells counts: codex) or the house lists, one of it; the others named.
    extra = []
    for kind in dict.fromkeys(b["kind"] for b in special.values()):
        rows = []
        for i, b in special.items():
            if b["kind"] != kind:
                continue
            p = _price(prices, int(i))
            way = craft_way(int(i), 1, who, codex=True, unknown_source=True) if who and who.ranks else None
            rows.append((i, b, p, way))
        # The biggest with a price (the house's or a priced craft), else the biggest the main can get at all.
        rows.sort(key=lambda x: (not (x[2] or (x[3] and x[3]["copper"] is not None)), not (x[2] or x[3]),
                                 -x[1]["slots"]))
        top, others = None, []
        for i, b, p, way in rows:
            if top is None and (p or way):
                top = {"item": b["name"], "item_id": int(i), "slots": b["slots"],
                       **({"house_copper": p["copper"], "house_day": p["day"]} if p else {}),
                       **({"craft": way, **_special_pick(p["copper"] if p else None, way)} if way else {})}
            else:
                why = "the main can make it" if way else "listed at the house" if p else (
                    "no recipe the main can learn in the data" if _makers_of(int(i)) else "nobody makes it")
                others.append(f"{b['name']} ({b['slots']}: {why})")
        extra.append({"kind": kind, "for": bag_for(kind, cls, profs), "best": top or "none the main can make or "
                      "the house lists", **({"others": others} if others else {})})
    class_bags = [dict(x["best"], kind=x["kind"], **{"for": x["for"]}) for x in extra
                  if isinstance(x["best"], dict) and x["best"].get("craft") and BAG_USERS[x["kind"]].get("class")]
    for x in extra:  # the full way stays in craft_on_main: the special row keeps its sum
        if isinstance(x["best"], dict) and isinstance(x["best"].get("craft"), dict):
            c = x["best"]["craft"]
            x["best"] = {**x["best"], "craft": {k: c[k] for k in ("recipe", "profession", "known", "copper",
                                                                  "mats_copper", "learn", "reagent_cooldowns",
                                                                  "unpriced") if k in c}}
    out = {"main_holds": held if main.held else "unknown: no bags read for the main",
           "house_cheapest_by_size": list(best.values()) if prices else "unknown: no auction house scan",
           "craft_on_main": class_bags + crafted if who and who.ranks
           else "unknown: no profession read for the main",
           "four_by_size": by_size,
           **({"set_aside": {"slots": chosen["slots"], "item": chosen["item"], "copper": chosen["copper"],
                             "four": price_text(chosen["copper"]),
                             "copper_per_slot": chosen["per_slot"],
                             **({"cooldowns": chosen["craft"]["cooldowns"]} if chosen["pick"] == "craft"
                                and (chosen.get("craft") or {}).get("cooldowns") else {}),
                             "f": BAG_PICK_F + " (the main's gold: "
                                  + (price_text(gold) if gold is not None else "not read") + ")"}}
              if chosen else {}),
           **({"upgrade": upgrade} if upgrade else {}),
           **({"special": extra} if extra else {}),
           "authority": CLIENT + " (bag sizes and kinds, recipes); " + OWN + " (holdings, prices)",
           "note": "the alt has a 16-slot backpack and four bag slots; only plain bags (client container subclass "
                   "Bag) fill them, special bags only for their class or profession; prices: lowest buyout on `day`; "
                   "craft_on_main: the main's cheapest per size (four, its own materials first; `learn` when it "
                   "lacks the recipe) and the class's own bag; four_by_size: per size the cheaper of four bought or "
                   "made"}
    return out


@functools.lru_cache(maxsize=4096)
def _raid_gated(qid: int) -> bool:
    """A quest that takes a raid: forever-db's quest type Raid (questwork.RAID) on it or on a quest its chain needs
    (`pre` all, and an `any` list whose every choice is one: the Onyxia Tooth Pendant's Celebrating Good Times
    after Victory for the Alliance)."""
    from wowstats import forever, questwork

    d = forever.data()
    work, pre = d.get("quest_work") or {}, d.get("pre") or {}

    def walk(q: int, seen: frozenset) -> bool:
        row = work.get(str(q))
        if row and row[0] == questwork.RAID:
            return True
        all_, any_ = pre.get(str(q)) or [[], []]
        seen = seen | {q}
        return any(p not in seen and walk(p, seen) for p in all_) or \
            bool(any_) and all(p in seen or walk(p, seen) for p in any_)

    return walk(qid, frozenset())


@functools.lru_cache(maxsize=1)
def _dungeons_by_name() -> dict[str, dict]:
    from wowstats.plan import dungeonview as D

    return {a["name"]: a for a in D.areas().values()}


def _dungeon_floor(zone: str | None) -> int:
    """The Group Finder's lowest level for a dungeon named `zone` (or its wing's dungeon), else 0: a quest set
    inside Blackrock Depths (Abandoned Hope) isn't a 40-49 reward when the dungeon opens at 52."""
    a = _dungeons_by_name().get(zone or "") or _dungeons_by_name().get((zone or "").split(": ")[0])
    return int(((a or {}).get("levels") or [0])[0] or 0)


def _enemy_dungeon(zone: str | None, side: str) -> str | None:
    """The other side's capital a dungeon's way in stands in (dungeonview.enemy_city on the entrances), by the
    dungeon's name or, for a wing ("Blackrock Spire: Upper"), the name before the colon."""
    from wowstats.plan import dungeonview as D

    if not zone:
        return None
    a = _dungeons_by_name().get(zone) or _dungeons_by_name().get(zone.split(": ")[0])
    return D.enemy_city(route.places(), a, side) if a else None


@functools.lru_cache(maxsize=4096)
def _brings(qid: int) -> bool:
    """A turn-in of items no creature or object gives (forever-db quest_work `bring`: a full Darkmoon deck,
    Cenarion badges from other quests, Arcanite Bars) or a summoned foe's quest (_summoned). Gear a fresh alt
    doesn't get by levelling."""
    from wowstats import forever

    row = (forever.data().get("quest_work") or {}).get(str(qid))
    # ... or one whose foe a summon brings out (The Darkreaver Menace: the Divination Scryer).
    return bool(row and (row[2] or (row[1] and int(row[1]) in _summoned())))


@functools.lru_cache(maxsize=1)
def _summoned() -> frozenset[int]:
    """The creatures a summon brings out: forever-reference's reviewed `summons` (an item to bring), and those a
    quest kills beside an item objective no creature or object gives (quest-places: the amulet carried to
    Lord Valthalak's brazier)."""
    from wowstats import forever, questplaces

    out = {int(n) for n in forever.data().get("summons") or {}}
    for row in (questplaces.data().get("quests") or {}).values():
        obj = row.get("o") or []
        if any(o[0] == "item" and not (o[3] if len(o) > 3 else None) for o in obj):
            out |= {int(o[1]) for o in obj if o[0] == "kill"}
    return frozenset(out)


def race_quests(faction: str, race: str | None) -> tuple[frozenset[int], frozenset[int]]:
    """(the quests only other races' start guides hand in, the quests the race's own start guides hand in):
    Polestar's levelling guides of the side (data/route-reference.json turnins), its races' start guides under
    the side's race folders and the shared ones (the side's numbered guides, the level-range folders); reputation,
    class and collection guides don't count. `race` is the client's race key (Skyborne, NightElf). Empty sets
    without one."""
    if not race:
        return frozenset(), frozenset()
    ref, side = route.reference(), faction.lower()
    starts = {r["start"].split("/")[2] for r in ref.routes
              if r.get("faction") == faction and race_key(r["race"]) == race_key(race) and r.get("start")}
    own, start, other = set(), set(), set()
    for g, rows in (ref.turnins or {}).items():
        parts, ids = g.split("/"), {int(x[0]) for x in rows}
        if len(parts) > 2 and parts[1] == side and not parts[2][0].isdigit():
            (start if parts[2] in starts else other).update(ids)  # a race's start guide
        elif (len(parts) > 2 and parts[1] == side) or (len(parts) > 1 and parts[1][:1].isdigit()):
            own.update(ids)  # the side's shared levelling guides
    return frozenset(other - own - start), frozenset(start)


def race_field(name: str | None, faction: str) -> str | None:
    """The client's race key (ChrRaces, data/alt-reference.json `race`) for a race as named or keyed: High Order
    Skyborne -> Skyborne, Night Elf -> NightElf."""
    if not name:
        return None
    return next((r["race"] for r in races_of(faction) if race_key(name) in (race_key(r["race"]),
                                                                              race_key(r["name"]))), name)


def _free_source(u: dict, info: dict, side: str, off_race: frozenset = frozenset(),
                 only: frozenset | None = None, top: int | None = None) -> str | None:
    """A levelling quest reward's or a 5-man dungeon drop's short label ("quest Whirlwind Weapon", "Uldaman:
    Ironaya"), else None. Not free levelling gear: a legendary (client quality 5), an item that needs a reputation
    (client ItemSparse: the Bronze Dragonflight's signet asks the Brood of Nozdormu, met in a raid), a quest that
    takes a raid (_raid_gated), a turn-in of items nobody drops (_brings), another race's start-zone quest
    (`off_race`), in levels 1-9 a quest off the race's own start guides (`only`), a quest set inside a dungeon
    whose floor is over the bracket's `top`, a raid's drop (the
    instance's type), a dungeon whose floor is over the bracket's `top`, a summoned boss's (_summoned) and a
    dungeon whose way in stands in the other side's capital (Ragefire Chasm for the Alliance).
    Of the sources left, the surest: a quest, else the drop with the highest chance (_odds)."""
    if (info.get("quality") or 0) >= 5 or info.get("rep"):
        return None
    ok = []
    for x in u.get("sources") or []:
        q = int(x["quest_id"]) if x.get("kind") == "quest" and x.get("quest_id") else None
        if x.get("kind") == "quest" and not (q and (_raid_gated(q) or _brings(q) or q in off_race
                                                    or (only is not None and q not in only))) \
                and not (top is not None and _dungeon_floor(x.get("zone")) > top):
            return f"quest {x.get('name') or x.get('quest_id')}" + (f" ({x['zone']})" if x.get("zone") else "")
        # A dungeon the bracket reaches: its floor (the Group Finder's levels) at most the bracket's top.
        if x.get("kind") == "drop" and x.get("dungeon") and not _enemy_dungeon(x.get("zone"), side) \
                and not (x.get("npc_id") and int(x["npc_id"]) in _summoned()) \
                and not (top is not None and (x.get("levels") or [0])[0] > top):
            ok.append(x)
    if not ok:
        return None
    x = max(ok, key=lambda s: s.get("chance_pct") if s.get("chance_pct") is not None else -1)
    return f"{x.get('zone') or 'dungeon'}: {x.get('boss') or 'drop'}; {_odds(x)}"


# A drop under this chance is a rare drop: the gear advice's effort bands call it "hard" below 8% (gear.tables
# DROP_SOME, 13 or more runs expected), and so does a drop whose chance no data holds (_drop_effort).
RARE_PCT = DROP_SOME


def _odds(x: dict) -> str:
    """A drop's chance in whole percents, over the kills it was counted on: "drop 14% (14 kills)"; under RARE_PCT or
    unknown, a rare drop with the runs it means (1 / p, gear.sources.runs_for): "rare drop 1%: expect 100 runs",
    "rare drop: chance unknown"."""
    from wowstats.gear.sources import runs_for

    pct = x.get("chance_pct")
    if pct is None:
        return "rare drop: chance unknown"
    over = f" ({x['kills']} kills)" if x.get("kills") else ""
    if pct < RARE_PCT:
        return f"rare drop {round(pct, 2):g}%{over}: expect {runs_for(pct)} runs"
    return f"drop {round(pct)}%{over}"


def _sure(label: str) -> bool:
    """A free row's source the alt gets by doing it: a quest, its own craft or a drop at RARE_PCT or more."""
    return "rare drop" not in label


INV_TWO_HAND, TWO_HAND = 17, "Two-hand"  # the client's InventoryType 17: both hands


TWO_HAND_TALENTS = ("Two-Handed Weapon Specialization", "Mortal Strike")
INV_SHIELD, INV_HELD = 14, 23  # InventoryType: a shield, a held-in-off-hand item; 13 and 22 are weapons


def weapon_style(cls: str) -> dict:
    """What the plan's own build holds, from its talents and the class's spells and proficiencies: "2h" for a build
    taking a two-hander talent (TWO_HAND_TALENTS), or a Windfury Weapon spec that can't dual wield (the client's
    proficiency has no Dual Wield for it); "dw" for a build taking Dual Wield Specialization and a class that can
    dual wield; else ForeverDB's spec style (levelweights.weapon_style: a shield tank "shield", casters "any")."""
    from wowstats import levelweights
    from wowstats.gear import refdata as gearrefdata

    p = classguide.path(cls)
    spec = str(p.get("spec") or "")
    taken = {t["talent"] for t in tree_first(cls)}
    prof = ((gearrefdata.reference().gear or {}).get("PROFICIENCY") or {}).get(cls) or {}
    dual = prof.get("dualWield")
    spells = {x["name"] for ss in (classguide.reference().get("classes", {}).get(cls, {}).get("spells") or {}).values()
              for x in ss}
    if hit := [t for t in TWO_HAND_TALENTS if t in taken]:
        return {"style": "2h", "why": f"the build takes {' and '.join(hit)}"}
    if "Dual Wield Specialization" in taken and dual:
        return {"style": "dw", "why": f"the build takes Dual Wield Specialization; Dual Wield from {dual}"}
    key = spec.lower().replace(" ", "")
    if "Windfury Weapon" in spells and not dual and levelweights.weapon_style(cls, key) == "2h":
        return {"style": "2h", "why": f"{spec}: Windfury Weapon procs on one slow weapon; the client gives the "
                                      f"{cls.title()} no Dual Wield"}
    style = levelweights.weapon_style(cls, key)
    if style == "dw" and not dual:
        style = "any"
    return {"style": style, "why": f"{spec}: ForeverDB's spec style"}


def off_hand_fits(info: dict, style: str) -> bool:
    """The off hands the spec holds: a dual-wielder a weapon (scored at the off-hand rate by the advice), a shield
    tank a shield, anyone else a held item; a two-hander spec none."""
    inv = info.get("inv")
    return {"dw": inv not in (INV_SHIELD, INV_HELD), "shield": inv == INV_SHIELD,
            "any": inv == INV_HELD}.get(style, False)


def _weapon_set(free: dict, per: dict, style: str) -> str | None:
    """The bracket's weapons as the spec holds them (weapon_style): a two-hander spec the best two-hander in the
    main hand and no off hand (a one-hander only when no two-hander is free or sold); a dual-wielder or a shield
    tank main hand + off hand, no two-hander; anyone else a two-hander against main hand + held item by their
    summed scores. The losing slots go, from the free rows and the house's. Says the pick."""
    two = free.pop(TWO_HAND, None)
    two_buy = per.pop(TWO_HAND, None)
    if style == "2h":
        free.pop("Off hand", None)
        per.pop("Off hand", None)
        if two:
            free["Main hand"] = two
        if two_buy and ("Main hand" not in per or two or two_buy[1] >= per["Main hand"][1]):
            per["Main hand"] = two_buy
        return f"two-hander only: {two[2]}" if two else None
    if style in ("dw", "shield"):
        return None
    pair = sum(free[k][1] for k in ("Main hand", "Off hand") if k in free)
    if two and two[1] >= pair:
        for k in ("Main hand", "Off hand"):
            free.pop(k, None)
            per.pop(k, None)
        free["Main hand"] = two
        if two_buy:
            per["Main hand"] = two_buy
        return f"two-hander {two[2]} {round(two[1])} >= main hand + held item {round(pair)}"
    if two:
        return f"main hand + held item {round(pair)} > two-hander {two[2]} {round(two[1])}"
    if two_buy and two_buy[1] > pair:  # no free two-hander: the house's competes with the free pair
        per["Main hand"] = two_buy
        per.pop("Off hand", None)
    return None


def _melee_dps_counts(cls: str, advised: dict, level: int) -> bool | None:
    """Whether the spec's levelling weights (data/level-weights.json) give melee weapon DPS any worth at `level`;
    None when they aren't known."""
    from wowstats import levelweights

    w = (levelweights.for_level(cls, str((advised.get("spec") or {}).get("key") or ""), min(level, LEVELLING_TOP))
         or {}).get("weights")
    return None if not w else bool(w.get("dps"))


def _with_sure(f: tuple, sure: dict) -> str:
    """A free row; a rare drop's (_odds) with the slot's best piece got by doing it: a quest, a craft or a drop
    at RARE_PCT or more (Destiny, a rare drop from Warder Stilgiss, beside the quest reward two-hander)."""
    if _sure(f[0]):
        return f[0]
    s = sure.get(f[4])
    return f[0] + (f"; reliable: {s[0]}" if s else "; reliable: none in the data for this slot")


def twink_option(u: dict, info: dict, key: str, at: int, twink: list[tuple[str, craftdata.Who, dict | None]],
                 memo: dict) -> dict | None:
    """One BoE piece as a twink gets it, the cheapest way: held by one of the account's characters (no gold, sent
    by mail), made by one of them (craft_way: its materials from its own bags first, the rest at the house, its
    recipe's price when it isn't known), or the house's lowest buyout. None when none of them is open."""
    iid = int(u["item_id"])
    row = {"slot": u.get("slot_name"), "item": u["name"], "item_id": iid, "score": round(u.get("score") or 0, 1),
           "wear_at": at, "inv": info.get("inv")}
    for name, _who, held in twink:
        if where := _where(held, iid):
            return {**row, "how": "held", "by": name, "where": where, "copper": 0}
    ah = next((s for s in u.get("sources") or [] if s.get("kind") == "ah" and s.get("price_copper")), None)
    best = None
    if any(s.get("kind") == "craft" for s in u.get("sources") or []):
        for name, who, _held in twink:
            if not who.ranks:
                continue
            if (name, iid) not in memo:
                memo[(name, iid)] = craft_way(iid, 1, who)
            way = memo[(name, iid)]
            if way and way.get("copper") is not None and (best is None or way["copper"] < best["copper"]):
                best = {**row, "how": "craft", "by": name, "copper": way["copper"], "recipe": way["recipe"],
                        "profession": way["profession"], "mats_copper": way["mats_copper"],
                        **({"learn": way["learn"]} if way.get("learn") else {})}
    if ah and (best is None or ah["price_copper"] < best["copper"]):
        return {**row, "how": "house", "copper": ah["price_copper"],
                **({"day": ah["seen_day"]} if ah.get("seen_day") else {}),
                **({"craft_copper": best["copper"], "craft_by": best["by"]} if best else {})}
    if best and ah:
        best["house_copper"] = ah["price_copper"]
    return best


def twink_base(key: str, free: dict, sure: dict, style: str) -> dict | None:
    """The slot's free piece a twink measures a buy against: the bracket's free pick when the alt gets it by doing
    it (_sure), else the slot's best quest reward, own craft or drop at RARE_PCT or more; a twink doesn't farm a
    0.03% drop. A two-hander spec's main hand is its two-hander's."""
    def inv(k: str) -> int | None:  # what an enchant needs to know of the piece (wowstats.twink)
        return INV_TWO_HAND if k == TWO_HAND else {"shield": INV_SHIELD, "any": INV_HELD}.get(style) \
            if k == "Off hand" else None

    f = free.get(key)
    if f and _sure(f[0]):
        return {"score": f[1], "item": f[2], "item_id": f[6], "at": f[5], "inv": inv(f[4])}
    keys = (key, TWO_HAND) if key == "Main hand" and style in ("2h", "any") else (key,)
    got = max(((sure[k], k) for k in keys if k in sure), key=lambda x: x[0][1], default=None)
    return {"score": got[0][1], "item": got[0][2], "item_id": got[0][4], "at": got[0][3], "inv": inv(got[1])} \
        if got else None


def _twink_hands(tw: dict, style: str) -> dict:
    """The twink's weapon options as the spec holds them (weapon_style): a two-hander spec its two-handers in the
    main hand (one-handers only when no two-hander is open) and no off hand; a dual-wielder or a shield tank no
    two-hander; anyone else a two-hander against a one-hander on score."""
    out = {k: list(v) for k, v in tw.items()}
    two = out.pop(TWO_HAND, [])
    if style == "2h":
        out.pop("Off hand", None)
        if two:
            out["Main hand"] = two
    elif style == "any" and two:
        out["Main hand"] = out.get("Main hand", []) + two
    return out


def gear_section(cls: str, race: str | None, faction: str, main: Main, prices: dict | None,
                 scan: dict | None, who: craftdata.Who | None = None,
                 bound: dict[int, dict] | None = None,
                 twink: list[tuple[str, craftdata.Who, dict | None]] | None = None) -> tuple[dict, list[dict]]:
    """(per bracket and slot: the best quest reward or dungeon drop for the class's levelling weights, and the
    house's BoE items that score above it, each with its gain over it and that gain per gold; the BoE items the
    main holds that the alt can wear): gear.advice with the main's bags and bank as held. A slot quests or dungeons
    fill as well as the house is never bought. `twink`: the account's characters that gear a twink, (name, as a
    crafter, bags and bank): each bracket also keeps `_twink`, every BoE piece over the slot's reliable free one
    by its cheapest way (held, made by one of them, the house), for wowstats.twink."""
    from wowstats.gear import advice as gearadvice
    from wowstats.gear import refdata as gearrefdata
    from wowstats.gear import sheets as gearsheets
    from wowstats.gear import sources as gearsources
    from wowstats.gear import tables as geartables

    ref = gearrefdata.reference()
    if not ref.available:
        return {"unknown": ref.why or "no gear reference installed"}, []
    sale = {i: {"price_copper": p["price_copper"], "seen_day": p.get("seen_day"), "seen_days_ago": p.get("days_ago")}
            for i, p in (prices or {}).items()}
    sheet = gearsheets.sheet({"class": cls, "race": race, "faction": faction}, {})
    bound = bound or {}
    off_race, on_route = race_quests(faction, race)
    hands = weapon_style(cls)
    brackets, send, scoring, ladder = [], {}, None, []
    craft_memo: dict = {}
    market = {"items": sale, "latest": prices or {}, "money_copper": main.gold_copper}
    try:
        # One memo of the items' sources for the six brackets, and each bracket's rows from its own floor: the
        # brackets below were written out again by every higher one and dropped here (the Warrior's cold call took
        # ~53 s in production on 2026-12-20, nearly all of it in these six calls).
        with gearsources.source_memo():
            advised = [gearadvice.advise(ref, sheet, level=min(hi, LEVELLING_TOP), limit=40, every=True,
                                         held=main.held, rows_from=lo, market=market) for lo, hi in BRACKETS]
    except geartables.GearError as e:
        return {"unknown": str(e)}, []
    for (lo, hi), a in zip(BRACKETS, advised, strict=True):
        scoring = scoring or {"label": (a.get("scoring") or {}).get("label"),
                              "spec": (a.get("spec") or {}).get("label"), "src": (a.get("scoring") or {}).get("source")}
        per: dict = {}
        free: dict = {}
        sure: dict = {}  # per slot, the best free piece got by doing it (_sure): beside a rare drop's row
        mine: dict = {}
        tw: dict = {}  # per slot key, the twink's options (twink_option)
        for u in a.get("upgrades_all") or []:
            at = int(u.get("level") or 0)
            if not lo <= at <= hi:
                continue
            info = ref.item(u["item_id"]) or {}
            kinds = {s.get("kind") for s in u.get("sources") or []}
            slot, score = u.get("slot_name"), u.get("score") or 0
            if kinds & {"bags", "bank"} and info.get("bind") != "pickup" and \
                    (slot not in mine or score > mine[slot][1]):
                mine[slot] = ({"item": u["name"], "item_id": u["item_id"], "wear_at": at, "slot": slot,
                               "where": _where(main.held, u["item_id"])}, score)
            # A two-hander competes as its own set against the best one-hand main hand and off hand (below).
            key = TWO_HAND if slot == "Main hand" and info.get("inv") == INV_TWO_HAND else slot
            if slot == "Off hand" and not off_hand_fits(info, hands["style"]):
                continue  # an off hand the spec doesn't hold (weapon_style)
            made = bound.get(u["item_id"])
            got = (f"made: {made['profession']} {made['skill']}, binds on pickup" if made
                   else _free_source(u, info, faction, off_race, on_route if hi < 10 and race else None, hi))
            # The alt's own bound craft takes the slot unless a free piece is strictly better.
            if got and (key not in free or (score, bool(made)) > (free[key][1], free[key][3])):
                free[key] = (f"{slot}: {u['name']} ({got}) {round(score)}", score, u["name"], bool(made), key, at,
                             u["item_id"])
            if got and _sure(got) and (key not in sure or score > sure[key][1]):
                sure[key] = (f"{u['name']} ({got}) {round(score)}", score, u["name"], at, u["item_id"])
            if twink is not None and info.get("bind") != "pickup" and \
                    (opt := twink_option(u, info, key, at, twink, craft_memo)):
                tw.setdefault(key, []).append(opt)
            ah = next((s for s in u.get("sources") or [] if s.get("kind") == "ah" and s.get("price_copper")), None)
            if not ah or info.get("bind") == "pickup":
                continue
            if key not in per or score > per[key][1]:
                per[key] = ({"slot": slot, "item": u["name"], "item_id": u["item_id"], "wear_at": at,
                              "copper": ah["price_copper"], "score": round(score),
                              **({"day": ah["seen_day"]} if ah.get("seen_day") != (scan or {}).get("day") else {})},
                             score)
        weapons = _weapon_set(free, per, hands["style"])
        if twink is not None:
            tw_base = {k: twink_base(k, free, sure, hands["style"]) for k in {*free, *tw, *sure}}
            tw_by = _twink_hands(tw, hands["style"])
            tw_out = {"cands": tw_by, "base": {k: v for k, v in tw_base.items() if v and k in {*tw_by, *free}},
                      "spec_key": (a.get("spec") or {}).get("key")}
        if not weapons and "Main hand" not in free and _melee_dps_counts(cls, a, hi) is False:
            # A caster's start zone hands out staves and daggers with melee DPS only (Gnarled Short Staff, Camping
            # Knife in Dun Morogh): they score 0, the wand is its weapon.
            weapons = ("no free weapon scores: the levelling weights count melee DPS 0 for this spec (a caster's "
                       "weapon counts by its spell stats, its wand by wand DPS)")
        for r, _s in mine.values():  # the main's best held piece per slot and bracket
            send.setdefault(r["item_id"], r)
        buys = []
        for slot, (r, score) in sorted(per.items(), key=lambda kv: kv[0] or ""):
            base = free.get(slot)
            if base and base[1] >= score:
                continue  # a quest or a dungeon gives as much: not bought
            if who and who.ranks and (way := craft_way(r["item_id"], 1, who)):
                how = buy_or_craft(r["copper"], way)
                r["craft_on_main"] = {k: way[k] for k in ("recipe", "profession", "copper", "mats_copper", "known",
                                                          "learn") if k in way}
                r["pick"] = how
                if how == "craft":
                    r["house_copper"], r["copper"] = r["copper"], way["copper"]
            gain = round(score - (base[1] if base else 0), 1)  # gain_per_gold from the gain as shown
            r.update(over=base[2] if base else None, gain=gain,
                     gain_per_gold=round(gain / max(r["copper"], 1) * 10000, 2))
            buys.append(r)
        # What the slot holds from when in this bracket (free picks and buys): how long an earlier buy is kept.
        ladder.append((lo, [(f[0].split(": ", 1)[0], max(f[5], lo), f[1]) for f in free.values()]
                       + [(r["slot"], max(r["wear_at"], lo), r["score"]) for r in buys]))
        brackets.append({"levels": [lo, hi], "free_slots": len(free), "buy": buys, **({"weapons": weapons} if weapons
                                                                                      else {}),
                         "free": sorted(_with_sure(f, sure) for f in free.values()),
                         **({"_twink": tw_out} if twink is not None else {})})
    for i, b in enumerate(brackets):
        for r in b["buy"]:
            start = max(r["wear_at"], b["levels"][0])
            until = min((at for _lo, rows in ladder[i + 1:] for slot, at, sc in rows if slot == r["slot"]
                         and sc > r["score"]), default=classguide.MAX_LEVEL)
            r.update(from_level=start, kept_until=until, levels_kept=max(0, until - start))
    out = {"weights": scoring, "hands": hands, "by_bracket": brackets,
           "how": "per bracket and slot (free_slots: how many quests and dungeons fill): free = the best quest "
                  "reward or 5-man dungeon drop the side can reach (\"slot: item (source) score\", the repo's gear "
                  "score for the class's levelling weights, the last bracket at 59: the levelling weights' top); "
                  "never free: raid drops and quests that take a raid (forever-db quest type Raid on the chain), "
                  "legendaries, items that need a reputation, turn-ins of items nobody drops (a deck, badges), "
                  "summoned bosses, dungeons entered in the other side's capital, another race's start-zone quests "
                  "(race.levelling_as: the race asked, else the fastest route_h_1_60; 1-9: its start guides "
                  "only); the alt's own bound craft (made: profession skill) takes its slot unless a "
                  "free piece scores higher; a drop says its chance (over the kills counted); under 8% or with no "
                  "chance in the data it is a rare drop (the gear advice's effort bands: under 8% is hard, 13+ "
                  "runs) with the runs it means (1 / chance), and its row adds the slot's best quest reward, craft "
                  "or 8%+ drop (reliable); weapons as hands.style holds them (2h: a two-hander, no off hand; dw: "
                  "two weapons, the off hand at the off-hand rate; shield: a shield; any: a two-hander against main "
                  "hand + held item by summed score); buy = the "
                  "house's BoE item "
                  "only when it scores above it, gain = its score - the free one's, gain_per_gold = gain / gold, "
                  "copper the lowest buyout on the scan day or the main's cheaper craft; gold.gear takes what fits",
           "authority": "client data (items, binding); guide and datamined (quest and drop sources); " + OWN +
                        " (prices)"}
    if not prices:
        out["unknown"] = "no auction house scan on the account sells to this side: no BoE priced"
    if scan:
        out["house"] = scan
    return out, list(send.values())


BUY_F = ("value = gain x levels_kept / gold; levels_kept = from_level (its level, or its bracket's first) to the "
         "level the plan's next free piece or buy for the slot scores above it, else 60; counted in the set-aside "
         "total when value >= the bag bar (bag_bar_f)")


def bag_bar(bags: dict) -> tuple[float | None, str]:
    """(the value per gold a buy must reach, its formula): the plan's cheapest bag upgrade by the same rule, slots
    gained x levels kept / gold. The upgrade on offer (four bags, from the picked size to the next: Runecloth Bag
    14 to Traveler's Backpack 16 is 4 x 2 slots for 87g 51s), kept from 1 to 60; with no upgrade, the picked bags
    against none. None without a priced bag."""
    pick, up = bags.get("set_aside") or {}, bags.get("upgrade") or {}
    keep = classguide.MAX_LEVEL - 1
    if up.get("extra_copper") and pick.get("slots") and up.get("slots"):
        gained, copper, what = 4 * (up["slots"] - pick["slots"]), up["extra_copper"], f"{pick['item']} to {up['item']}"
    elif pick.get("copper") and pick.get("slots"):
        gained, copper, what = 4 * pick["slots"], pick["copper"], f"four {pick['item']}"
    else:
        return None, "no priced bag in the plan: every buy counted"
    bar = round(gained * keep / (copper / 10000), 2)
    return bar, f"{what}: {gained} slots x {keep} levels / {price_text(copper)} = {bar} a gold"


def gear_buys(gear: dict, bar: float | None) -> dict:
    """Every house buy ranked by value (BUY_F: score gained x levels the alt keeps it, per gold, owner 2026-12-20:
    "for 1 level, not good; for 10 levels at level 15, great"), its running cost; `now` those at or above the bag
    bar (bag_bar), the ones counted in the set-aside total."""
    rows = []
    for b in gear.get("by_bracket") or []:
        for r in b.get("buy") or []:
            kept = r.get("levels_kept", 0)
            rows.append({**r, "levels": b["levels"],
                         "value": round(r["gain"] * kept / max(r["copper"], 1) * 10000, 2)})
    rows.sort(key=lambda r: -r["value"])
    run, ranked = 0, []
    for r in rows:
        run += r["copper"]
        ranked.append({**{k: r[k] for k in ("item", "item_id", "slot", "levels", "gain", "from_level", "levels_kept",
                                            "copper", "value") if k in r},
                       "price": price_text(r["copper"]), "running_copper": run,
                       "counted": bar is None or r["value"] >= bar})
    now = [r for r in ranked if r["counted"]]
    return {"ranked": ranked, "now": now, "now_copper": sum(r["copper"] for r in now), "f": BUY_F}


# ---------------------------------------------------------------- professions


PROFESSIONS = ("Alchemy", "Blacksmithing", "Enchanting", "Engineering", "Leatherworking", "Tailoring", "Herbalism",
               "Mining", "Skinning")


def _named(text: str) -> list[str]:
    """The professions a text names, in the order it names them."""
    low = str(text or "").lower()
    return sorted((p for p in PROFESSIONS if p.lower() in low), key=lambda p: low.index(p.lower()))


def _meta_pair(cls: str) -> tuple[list[str], list[dict]]:
    """The class meta's profession statements, and the pair they recommend: the class's curated statement
    (class-meta:<class>:all:professions) first, then the newer ones; from each, the professions its title names,
    then those its first sentence names, in the order named; the first statement that names two gives the pair,
    else the first that names one. A statement with no title ("Pair Mining with Blacksmithing ...", the Warrior's
    newer one) is read from its text, so a missing title no longer empties the pair."""
    d = classmeta.describe(cls, None, None, cite=True) or {}
    rows = d.get("professions") or []
    main_id = f"class-meta:{cls.lower()}:all:professions"
    ordered = sorted(rows, key=lambda r: r.get("id") != main_id)
    found: list[list[str]] = []
    for r in ordered:
        first = str(r.get("text") or "").split(". ")[0]
        names = list(dict.fromkeys(_named(r.get("title") or "") + _named(first)))
        if names:
            found.append(names)
    pair = next((n[:2] for n in found if len(n) >= 2), None) or (found[0][:1] if found else [])
    return pair, [_statement(r) | {"text": r.get("text")} for r in rows]


def route_formula(steps: list[dict]) -> tuple[list[str], dict[int, list[str]]]:
    """The route as lines ("214-255 Runecloth Belt x150 (expected 130.8): 3 Bolt of Runecloth, 1 Rune Thread a
    craft; takes 13 Bolt of Runecloth made at 205-214; makes 437 Bolt of Runecloth on the way (5 Runecloth
    each)") and, per material, the terms its count adds up from: each step's crafts times its recipe's reagents
    (data/craft-reference.json, the client's), less what an earlier step made ("- 13 made at 205-214"), a reagent
    made on the way (a bolt from cloth) counted as its own reagents ("437 x 5 made Bolt of Runecloth for 214-255").
    The units an earlier step made are taken first, as crafting.cheapest_route's ledger does. A step that is
    Polestar's own says its guide step."""
    lines, terms = [], {}
    pool: dict[int, list[list]] = {}  # item -> [[units left, "a-b"]] made by earlier steps
    for st in steps:
        r = craftdata.recipe(st["spell"]) or {}
        span = f"{st['from']}-{st['to']}"
        made = {x["item"]: x for x in st.get("also") or []}
        regs = ", ".join(f"{n} {craftdata.name(i)}" for i, n in r.get("r") or [])
        extra = []
        for i, n in r.get("r") or []:
            need = n * st["crafts"]
            used = []
            for lot in pool.get(int(i), []):
                k = min(lot[0], need - sum(u for u, _s in used))
                if k > 0:
                    lot[0] -= k
                    used.append((k, lot[1]))
            m = made.get(i)
            per = ((craftdata.recipe(m["spell"]) or {}).get("n") or 1) if m else 1
            on_way = m["count"] * per if m else 0
            left = need - sum(u for u, _s in used) - on_way
            minus = "".join(f" - {u} made at {sp}" for u, sp in used) + (f" - {on_way} made on the way" if m else "")
            if left > 0:
                terms.setdefault(int(i), []).append(f"{st['crafts']} x {n} {st['name']} ({span}){minus}")
            for u, sp in used:
                extra.append(f"takes {u} {craftdata.name(i)} made at {sp}")
            if m:
                sub = craftdata.recipe(m["spell"]) or {}
                extra.append(f"makes {m['count']} {m['name']} on the way ("
                             + ", ".join(f"{q} {craftdata.name(j)}" for j, q in sub.get("r") or []) + " each)")
                for j, q in sub.get("r") or []:
                    terms.setdefault(int(j), []).append(f"{m['count']} x {q} made {m['name']} for {span}")
        if r.get("i"):
            pool.setdefault(int(r["i"]), []).append([st["crafts"] * (r.get("n") or 1), span])
        lines.append(f"{span} {st['name']} x{st['crafts']} (expected {st.get('crafts_expected')}): {regs} a craft"
                     + "".join(f"; {x}" for x in extra)
                     + (f"; Polestar's guide step {st['step']}" if st.get("step") else ""))
    return lines, terms


CRAFTS_F = ("crafts per step = ceil(E + 0.5 x SD) (crafting.crafts_to_buy: GREEN_RISK half a deviation of bad "
            "luck); E = sum over its skill points s of 1/p(s), p(s) = 1 below yellow, else (grey - s) / (grey - "
            "yellow); a material's need = sum over the steps of crafts x its count a craft (`f`)")


def profession_route(line: int, faction: str, main: Main, prices: dict | None, scan: dict | None,
                     to: int | None = None) -> dict:
    """1 to the cap a level-60 character can train to (or `to`) on the cheapest route: the steps with their
    crafts, the materials at the house with the formula of each count, and the main's counts of each (to send)."""
    reach = to or max((t["cap"] for t in profcaps.tiers()), default=300)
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
    lines, terms = route_formula(rt["steps"])
    # A gathering stretch (Mining past smelting): the nodes Polestar's step names, by skill; no zones in the data.
    gather = [(g["from"], f"{g['from']}-{g['to']} {g['title']} (gathering, nothing to buy; Polestar's guide step "
                          f"{g['step']}" + (f": {g['note']}" if g.get("note") else "") + ")")
              for g in rt.get("gather") or []]
    if gather:
        lines = [x for _f, x in sorted([(st["from"], ln) for st, ln in zip(rt["steps"], lines, strict=True)] + gather,
                                      key=lambda t: t[0])]
    return {"to": reach, "complete": rt["complete"], **({"why_incomplete": rt["why"]} if rt.get("why") else {}),
            **({"gather_from": "Polestar's guide (data/craft-reference.json guides): the veins or nodes and the "
                               "skill each needs; which zones hold them is not in the data"} if gather else {}),
            "steps": lines,
            "mats": [{"item": r["name"], "item_id": r["item_id"], "need": r["need"],
                      **({"f": " + ".join(terms[r["item_id"]])} if terms.get(r["item_id"]) else {}),
                      **({"unit_copper": r["unit_copper"], "from": r["price_from"]}
                         if r.get("unit_copper") is not None else {}),
                      **({"main_holds": have[r["item_id"]]} if r["item_id"] in have else {}),
                      **({"house_listed": r["ah_listed"], "beyond_listed": r["beyond_listed"]}
                         if r.get("beyond_listed") else {})} for r in rows],
            "chosen_by": rt.get("chosen_by"), **({"why_guide": rt["why_guide"]} if rt.get("why_guide") else {}),
            **({"beyond_listed": rt["beyond_listed"]} if rt.get("beyond_listed") else {}),
            "mats_copper": mats["cost_copper"], "recipes_copper": learn_c,
            "mats_due": mats_due(rt["steps"], {r["item_id"]: r.get("unit_copper") or 0 for r in rows},
                                 mats["cost_copper"] or 0),
            "unpriced": (mats["unpriced"] + learn_unknown) or None,
            "craft_hours": round(crafting.route_seconds(rt) / 3600, 1)}


def mats_due(steps: list[dict], unit: dict[int, int], total: int) -> dict[int, int]:
    """{character level: copper} of a route's materials, by when the alt needs them: a step from skill s is due at
    the level its trainer rank asks (the KB's profession.tiers: Journeyman 10 from 75, Expert 20 from 150,
    Artisan 35 from 225; Apprentice at 1). The total is shared by each step's reagents x crafts x unit price,
    so the parts add up to `total` exactly (the last level takes the rounding)."""
    tiers = profcaps.tiers()
    weight: dict[int, int] = {}
    for st in steps:
        lv = next((t.get("need_level") or 1 for t in tiers if st["from"] < t["cap"]), 1)
        w = sum(unit.get(int(i), 0) * n * st["crafts"] for i, n in (craftdata.recipe(st["spell"]) or {}).get("r") or [])
        weight[lv] = weight.get(lv, 0) + w
    whole = sum(weight.values())
    if not whole:
        return {1: total} if total else {}
    out, left = {}, total
    for lv in sorted(weight)[:-1]:
        out[lv] = total * weight[lv] // whole
        left -= out[lv]
    out[max(weight)] = left
    return {lv: c for lv, c in out.items() if c}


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


def bound_gear(profession: str, cls: str) -> list[dict]:
    """The class's own gear the profession makes: items that bind when picked up and that the client lets only some
    classes use, this one among them (client ItemSparse binding and AllowableClass, the class able to wear it at
    60 through wowstats.gear's usability). Another character can't make it for the alt (Robe of the Void,
    Tailoring, Warlock only). Gear any class may wear isn't counted: a reason to want a profession, not one only
    this class has. Highest item level first."""
    from wowstats.gear import refdata as gearrefdata
    from wowstats.gear import weights as gearweights

    ref, line = gearrefdata.reference(), craftdata.line_of(profession)
    if not ref.available or line is None:
        return []
    every, cref = sum(F_BITS), craftdata.reference()
    out = []
    for sp, r in (cref.get("recipes") or {}).items():
        info = ref.item(r.get("i")) if r.get("p") == line and r.get("i") else None
        allow = int((info or {}).get("allow") or 0)
        if not info or info.get("bind") != "pickup" or info.get("class") not in (2, 4) or allow <= 0 \
                or allow & every == every:
            continue
        ok, _why, _lv = gearweights.usability(ref, info, cls.upper(), classguide.MAX_LEVEL)
        if ok:
            skill = ((cref.get("trainer") or {}).get(sp) or {}).get("from") or next(
                (cref["patterns"][str(x)][1] for x in cref.get("_teaches", {}).get(int(sp), [])
                 if str(x) in cref["patterns"]), None) or r.get("y")
            out.append({"item": craftdata.name(r["i"]), "item_id": r["i"], "ilvl": info.get("ilvl"), "skill": skill,
                        "classes": [c.title() for b, c in talents.CLASS_BITS.items() if allow & b]})
    return sorted(out, key=lambda x: -(x["ilvl"] or 0))


# The playable classes' bits in the client's AllowableClass mask.
F_BITS = tuple(talents.CLASS_BITS)


def choose_pair(meta: list[str], main_has: list[str], cls: str) -> dict:
    """The alt's two professions beside the main's. A profession of the class meta's pair stays when the main
    doesn't have it, or when it makes gear that binds on pickup for the class (bound_gear: the main can't make it
    for the alt). The open places go to gatherers whose output the account's crafts (the main's and the alt's
    kept ones) take most, recipes counted; with both places open, a gatherer and the craft no one on the account
    has that takes its output most. The runner-up: the next gatherer. Each says why with its count."""
    have = set(main_has)
    bound = {p: bound_gear(p, cls) for p in meta if p in have}
    keep = [p for p in meta if p not in have or bound.get(p)]
    drop = [p for p in meta if p not in keep]
    why_keep = [f"{p}: the main has it too, but {len(bound[p])} of its recipes "
                f"{'makes' if len(bound[p]) == 1 else 'make'} class gear that binds on pickup the "
                f"alt can wear (e.g. {bound[p][0]['item']}, skill {bound[p][0]['skill']}, "
                f"{' and '.join(bound[p][0]['classes'])} only): the main can't make it for the alt"
                for p in keep if bound.get(p)]
    base = {"meta_pair_duplicates_main": [p for p in meta if p in have] or None,
            **({"kept_for_bound_gear": {p: bound[p][:3] for p in keep if bound.get(p)}} if why_keep else {}),
            "basis": "recipes: data/craft-reference.json (Polestar Codex, client); what each gatherer yields: the "
                     "client's Item subclass (data/alt-reference.json yields); bound gear: the client's ItemSparse "
                     "binding and allowed classes", "authority": CLIENT}
    if meta and not drop:
        why = ("; ".join(why_keep) + "; " if why_keep else "") + (
            "the class meta's pair" + ("" if have & set(meta) else
                                       f"; the main has neither ({', '.join(main_has) or 'none read'})"))
        return {"pick": meta, "why": why, "runner_up": None, **base}
    crafts = (have | set(keep)) & set(CRAFTS)
    feeds = _uses(crafts)
    gath = sorted((g for g in GATHERERS if g not in have and g not in keep), key=lambda g: (-feeds.get(g, 0), g))
    if not gath:
        return {"pick": meta, "why": "the main has every gatherer: the class meta's pair", "runner_up": None, **base}
    g, second = gath[0], (gath[1] if len(gath) > 1 else None)
    whose = " and ".join(sorted(crafts)) or "crafts"
    feed_why = (f"{g} feeds the account's {whose}: {feeds.get(g, 0)} of their recipes take what it gathers"
                if feeds.get(g) else f"{g}: the account's crafts take nothing it yields")
    dropped = (f"{' and '.join(drop)} dropped: the main has it and it makes no class gear bound for the alt"
               if drop else "")
    if len(keep) == 1:
        pick = [*keep, g]
        why = "; ".join(x for x in (*why_keep, dropped, feed_why) if x)
        runner = [*keep, second] if second else None
        return {"pick": pick, "why": why, "runner_up": runner,
                "runner_up_why": (f"{second}: {feeds.get(second, 0)} of the account's recipes take its output"
                                  if runner else None), **base}
    if len(keep) >= 2:
        return {"pick": keep[:2], "why": "; ".join(why_keep) or "the class meta's pair", "runner_up": None, **base}
    takes = {c: _uses({c}).get(g, 0) for c in CRAFTS if c not in have}
    craft = next((c for c in meta if c in takes), None) or max(takes, key=lambda c: (takes[c], c), default=None)
    pick = [g] + ([craft] if craft else [])
    why = "; ".join(x for x in (dropped, feed_why) if x)
    if craft:
        why += (f"; {craft}: no one on the account has it (main: {', '.join(main_has)}), "
                f"{takes[craft]} of its recipes take {g}'s output" + (" and the class meta names it"
                                                                       if craft in meta else ""))
    runner = [g, second] if second else None
    return {"pick": pick, "why": why, "runner_up": runner,
            "runner_up_why": (f"two gatherers for the account: {g} and {second} ({feeds.get(second, 0)} of its "
                              "recipes take its output); no craft of its own") if runner else None, **base}


def profession_section(cls: str, faction: str, main: Main, asked: list[str], prices: dict | None,
                       scan: dict | None) -> dict:
    pair, said = _meta_pair(cls)
    main_has = [str(p.get("name")) for p in main.professions if p.get("name")]
    chosen = {"pick": asked, "why": "asked", "runner_up": None} if asked else choose_pair(pair, main_has, cls)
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
    out["routes_how"] = ("the cheapest route 1 to the top cap at the house's prices (unit_copper, from: ah or "
                         "vendor; none: unpriced); main_holds: the main's count; steps and each count's `f`: crafts_f")
    out["crafts_f"] = CRAFTS_F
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


def _fastest_why(rows: list[dict]) -> str:
    """Why the race nobody asked for leads the levelling: its Polestar route's hours against the next race's."""
    timed = [r for r in rows if r.get("route_h_1_60") is not None]
    if not timed:
        return "not asked, no race has a Polestar route: the first race the class can be"
    a = timed[0]
    nxt = f" vs {timed[1]['race']} {timed[1]['route_h_1_60']} h" if len(timed) > 1 else ", the only race with one"
    return f"not asked: the fastest Polestar route, {a['route_h_1_60']} h{nxt}; levels 1-9 gear from its start zone"


def plan(cls: str, race: str | None, faction: str, main: Main, house: dict, professions: list[str],
         twink: bool = False, others: list[Main] | None = None) -> dict:
    """The whole plan. `twink`: an alt the main gears out (wowstats.twink), with the account's `others` on the
    side as crafters and holders beside the main."""
    prices, scan = house.get("prices"), house.get("scan")
    who = crafter(main, prices, scan, faction) if main.name else None
    gearers = None
    if twink:
        gearers = [(m.name, who if m is main else crafter(m, prices, scan, faction), m.held)
                   for m in [main, *(others or [])] if m.name and (m is main or m.faction in (None, faction))]
    races = race_section(cls, faction, race)
    # The race the levelling follows (its start zones' quests): the one asked, else the fastest Polestar route's.
    asked_ok = race and any(x.get("asked") for x in races.get("by_race") or [])
    start = race if asked_ok else next(iter(races.get("can_make") or []), None)
    if start:
        races["levelling_as"] = {"race": start, "why": "asked" if asked_ok else _fastest_why(races["by_race"])}
    prof = profession_section(cls, faction, main, professions, prices, scan)
    bound = {g["item_id"]: {"profession": p, "skill": g["skill"]} for p in prof["planned"] if p in CRAFTS
             for g in bound_gear(p, cls)}
    gear, gear_send = gear_section(cls, race_field(start, faction), faction, main, prices, scan, who, bound,
                                   twink=gearers)
    if start and "by_bracket" in gear:
        gear["levels_1_9_as"] = f"{start} ({races['levelling_as']['why'].split(':')[0]})"
    bags = bags_section(main, prices, who, cls, prof["planned"])
    train = training_gold(cls, race, faction)
    ride = riding_gold(cls, race, faction)
    first_bags = (bags.get("set_aside") or {}).get("copper")
    prof_c = sum((r.get("mats_copper") or 0) + (r.get("recipes_copper") or 0)
                 for r in prof["routes"].values() if isinstance(r, dict))
    # What bags and professions need by each level: bags and recipes at 1, materials at their trainer rank's level.
    held: dict[int, int] = {1: (first_bags or 0)}
    for r in prof["routes"].values():
        if isinstance(r, dict):
            held[1] += r.get("recipes_copper") or 0
            for lv, c in (r.get("mats_due") or {}).items():
                held[lv] = held.get(lv, 0) + c
    # The house's gear: every buy ranked by value (gain x levels kept, per gold); the set-aside total counts those
    # at least as good as the plan's bag upgrade by the same rule.
    bar, bar_f = bag_bar(bags)
    tw = None
    if gearers is not None:
        from wowstats import twink as twinkmod

        if not gearers:
            tw = {"unknown": "no character on the account to gear the twink", "xp_lock": twinkmod.xp_lock()}
        ench = max(gearers, key=lambda g: g[1].ranks.get(twinkmod.craftbuffs.ENCHANTING) or 0, default=None)
        tw = tw or twinkmod.plan(gear, cls, ench[1], ench[0], bar, bar_f,
                           [{"char": n, "professions": sorted(craftdata.NAMES.get(ln, str(ln)) for ln in w.ranks),
                             "bags_read": bool(h)} for n, w, h in gearers])
    buys = gear_buys(gear, bar) if gear.get("by_bracket") else None
    if buys is not None:
        buys.update(bag_bar=bar, bag_bar_f=bar_f)
    gear_c = buys["now_copper"] if buys else 0
    gear_due: dict[int, int] = {}
    for r in (buys or {}).get("now") or []:
        gear_due[r["levels"][0]] = gear_due.get(r["levels"][0], 0) + r["copper"]
    rides = {f"riding_{t['level']}": t["copper"] for t in ride["tiers"]}
    parts = {"training": train["copper"], **rides, "boe_gear": gear_c, "profession_mats": prof_c,
             **({"bags": first_bags} if first_bags is not None else {})}
    known = {k: v for k, v in parts.items() if v is not None}
    total = sum(known.values())
    open_ = [t for t in ride["tiers"] if t["copper"] is None]
    # When each part is needed: bags and recipes at the start, profession materials at their trainer rank's level,
    # the gear bought now and the training by each bracket, at a riding tier's level; what's due by a level is the
    # sum up to it.
    due: dict[int, int] = {}
    for b in train["by_bracket"]:
        due[b["levels"][0]] = due.get(b["levels"][0], 0) + b["copper"]
    for t in ride["tiers"]:
        due[t["level"]] = due.get(t["level"], 0) + (t["copper"] or 0)
    for part in (held, gear_due):
        for lv, c in part.items():
            due[lv] = due.get(lv, 0) + c
    when, run = [], 0
    for lv in sorted(due):
        run += due[lv]
        when.append({"by_level": lv, "copper": due[lv], "so_far_copper": run})
    unknown_txt = "; ".join(f"riding_{t['level']} unknown ({t['class_quest']['quest']}: class quest chain), "
                            f"trainer alternative {price_text(t['trainer_copper'])}" for t in open_)
    gold = {"training": train, "riding": ride, "gear": buys, "parts_copper": parts, "total_copper": total,
            "when": when,
            "total": price_text(total) + (f" + {unknown_txt}" if open_ else ""),
            **({"total_complete": False} if open_ else {}),
            "f": " + ".join(k for k in parts if parts[k] is not None) + " = "
                 + " + ".join(str(v) for v in known.values()) + f" = {total} copper"
                 + (f"; not in it: {unknown_txt}" if open_ else ""),
            "main_gold_copper": main.gold_copper,
            "main_gold": price_text(main.gold_copper) if main.gold_copper is not None
            else "unknown: no gold read for the main",
            **({"main_covers": main.gold_copper >= total} if main.gold_copper is not None else {}),
            **({"main_short_copper": total - main.gold_copper} if main.gold_copper is not None
               and main.gold_copper < total else {}),
            "note": "riding_N: training and mount due at level N (null: a class quest whose cost the data doesn't "
                    "hold, said in `total`); when: due by each level, so_far its running sum; bags: "
                    "bags.set_aside; profession_mats: due at the trainer rank's level (Journeyman 10, Expert 20, "
                    "Artisan 35); boe_gear: gold.gear.now, the house buys whose gain x levels kept per gold is at "
                    "least the bag upgrade's slots x levels kept per gold (gold.gear.f, bag_bar_f), due at their "
                    "bracket's first level; quest rewards and dungeon drops fill the rest"}
    mats_send = []
    for name, r in prof["routes"].items():
        for m in r.get("mats") or [] if isinstance(r, dict) else []:
            if "main_holds" in m:
                mats_send.append({"item": m["item"], "item_id": m["item_id"], "count": m["main_holds"], "for": name,
                                  "need": m["need"]})
    # A copy: the size cut (tools.fit, after a deepcopy that keeps shared lists shared) would cut both.
    send = {"bags": [dict(b) for b in bags["main_holds"]] if isinstance(bags["main_holds"], list) else [],
            "gear": gear_send, "mats": mats_send,
            "gold": {"suggest_copper": min(total, main.gold_copper) if main.gold_copper is not None else total,
                     "f": "the smaller of gold.total_copper and the main's gold"},
            "how": "what the main holds that the alt can use, by mail on the same realm; gear only when it doesn't "
                   "bind on pickup (an item the main wore is bound: check before mailing)"}
    if not main.held:
        send["unknown"] = "no bags or bank read for the main: what it can send isn't known"
    return {"race": races, "levelling": levelling_section(cls),
            "speed": speed_section(cls, faction), "class_quests": class_quests(cls, faction), "send": send,
            "gold": gold, "bags": bags, "gear": gear, "professions": prof, "route": route_section(cls, faction),
            **({"twink": tw} if tw is not None else {})}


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
        "twink": {"type": "boolean",
                  "description": "Optional: an alt the main gears out to level fast. Adds part `twink`: per level "
                                 "bracket the BoE gear the account can send (held, crafted by its characters, or "
                                 "bought at the house) and the enchants worth putting on it, each by gain x levels "
                                 "kept per gold, and whether an XP lock exists."},
    },
    "required": ["class"],
}


class AskError(ValueError):
    """The pre-alt's description doesn't hold (the message says what to send)."""


def twink_asked(spec) -> bool:
    """class_guide's `alt.twink`: true, "true", 1."""
    spec = altmod.as_object(spec)
    v = spec.get("twink") if isinstance(spec, dict) else None
    return v is True or str(v).strip().lower() in ("true", "1", "yes")


def parse(spec, main_faction: str | None) -> tuple[str, str | None, str, list[str]]:
    """(class token, race name or None, faction, professions) from class_guide's `alt`."""
    spec = altmod.as_object(spec)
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


# ---------------------------------------------------------------- what one call returns: the summary or a section

# class_guide's `section` with `alt`: one part of the plan in full, paged by `offset` (alttools.prealt_answer).
SECTIONS = ("race", "levelling", "speed", "class_quests", "send", "gold", "bags", "gear", "professions", "route",
            "rules_in_force", "twink")
SECTION_HOW = ("The plan's summary. A part in full (its sources, ids, every row): class_guide with the same `alt` "
               "and `section`, paged by `offset` (next_offset).")


_KILLS = re.compile(r" \(\d+ kills\)")


def _short_row(row: str) -> str:
    """A free row for the summary: without the kills a chance was counted on, the reliable piece by its kind and
    chance only ("; reliable: Warblade of Caer Darrow (quest) 1076"); section gear has both in full."""
    row = _KILLS.sub("", row)
    head, sep, alt_ = row.partition("; reliable: ")
    if not sep or " (" not in alt_:
        return row
    name, rest = alt_.split(" (", 1)
    src, _p, score = rest.rpartition(") ")
    kind = ("quest" if src.startswith("quest ") else "made" if src.startswith("made:")
            else src.rsplit("; ", 1)[-1] if "; " in src else "drop")
    return f"{head}{sep}{name} ({kind}) {score}"


def _pick_keys(d: dict, keys: tuple[str, ...]) -> dict:
    return {k: d[k] for k in keys if k in d}


def _route_short(r) -> dict | str:
    if not isinstance(r, dict):
        return r
    return {**_pick_keys(r, ("to", "complete", "why_incomplete", "chosen_by", "why_guide", "beyond_listed",
                             "mats_copper", "recipes_copper", "craft_hours")),
            "steps": len(r.get("steps") or []), "materials": len(r.get("mats") or []),
            **({"unpriced": len(r["unpriced"])} if r.get("unpriced") else {})}


def summary(out: dict) -> dict:
    """The plan in one answer that always fits (alttools caps it at the knowledge base's size): what to do first
    and every number it rests on, each part's long lists left to `section`. Lists are copied, so cutting the
    summary never touches the kept plan."""
    s = json.loads(json.dumps(out))  # a copy: the kept plan is shared between calls
    race, lev, speed, gold, bags = (s.get(k) or {} for k in ("race", "levelling", "speed", "gold", "bags"))
    gear, prof = s.get("gear") or {}, s.get("professions") or {}
    if isinstance(race.get("by_race"), list):
        race["by_race"] = [{**_pick_keys(r, ("race", "route_h_1_60", "asked")),
                            "racials": [_pick_keys(x, ("name", "text")) for x in r.get("racials") or []]}
                           for r in race["by_race"]]
        race.pop("kb_new_combinations", None)
    if lev.get("talent_order"):
        lev = {**_pick_keys(lev, ("spec", "build", "talent_order", "talent_order_how", "path_source",
                                  "guides_disagree")),
               "statements": len(lev.get("spec_statements") or []) + len(lev.get("respec") or [])}
    if isinstance(speed.get("solo"), list):
        speed["solo"] = f"{len(speed['solo'])} statements: section speed"
    if gold.get("riding"):
        g = gold
        gold = {**_pick_keys(g, ("total", "total_copper", "total_complete", "f", "parts_copper", "when",
                                 "main_gold", "main_gold_copper", "main_covers", "main_short_copper")),
                "riding": [_pick_keys(t, ("level", "name", "copper", "gold", "trainer_copper", "quest_cost"))
                           | ({"class_quest": t["class_quest"]["quest"]} if t.get("class_quest") else {})
                           for t in (g.get("riding") or {}).get("tiers") or []],
                "training": _pick_keys(g.get("training") or {}, ("copper", "gold", "unpriced_ranks", "f")),
                **({"gear_now": [f"{r['levels'][0]}-{r['levels'][1]} {r['slot']}: {r['item']} {r['price']} "
                                 f"+{r['gain']}x{r.get('levels_kept')}lv"
                                 for r in sorted(g["gear"].get("now") or [], key=lambda r: r["levels"])],
                    "gear_f": f"gear_now (\"levels slot: item price +gain x levels kept\"): counted when gain x "
                              f"levels kept / gold >= {g['gear'].get('bag_bar')} (the bag upgrade's slots x levels "
                              "/ gold); every buy ranked: section gold"} if g.get("gear") else {})}
    if bags.get("four_by_size"):
        bags = {**_pick_keys(bags, ("set_aside", "upgrade", "four_by_size")),
                "special": [{"kind": x["kind"], "for": x.get("for"),
                             **({"best": _pick_keys(x["best"], ("item", "slots", "house_copper", "pick", "pick_if"))
                                 | ({"craft_copper": x["best"]["craft"].get("copper"),
                                     "learn": (x["best"]["craft"].get("learn") or {}).get("source")
                                     or (x["best"]["craft"].get("learn") or {}).get("kind")}
                                    if isinstance(x["best"].get("craft"), dict) else {})}
                                if isinstance(x.get("best"), dict) else {"best": x.get("best")})}
                            for x in bags.get("special") or []]}
    if isinstance(gear.get("by_bracket"), list):
        gear = {**_pick_keys(gear, ("weights", "hands", "levels_1_9_as", "unknown")),
                "by_bracket": [{"levels": b["levels"], "free_slots": b.get("free_slots"),
                                "free": [_short_row(x) for x in b.get("free") or []],
                                "buys": len(b.get("buy") or []), **_pick_keys(b, ("weapons",))}
                               for b in gear["by_bracket"]],
                "how": "free: per slot the best quest reward or dungeon drop (\"slot: item (source) score\"; a rare "
                       "drop with the slot's reliable piece); buys: count (section gear); counted: gold.gear_now"}
    if prof.get("routes"):
        ch = prof.get("chosen") or {}
        prof = {**_pick_keys(prof, ("main_has", "class_meta_pair", "planned")),
                "chosen": {**_pick_keys(ch, ("pick", "why", "runner_up", "runner_up_why",
                                             "meta_pair_duplicates_main")),
                           **({"kept_for_bound_gear": {p: [x["item"] for x in v]
                                                       for p, v in ch["kept_for_bound_gear"].items()}}
                              if ch.get("kept_for_bound_gear") else {})},
                "routes": {k: _route_short(v) for k, v in prof["routes"].items()}}
    cq = s.get("class_quests") or {}
    if isinstance(cq.get("this_side"), list):
        # The quest ids stay in section class_quests: "Call of Water (level 20-23, from 20; giver ...)".
        cq = {**{k: [x.split("; quest")[0] + ")" for x in cq[k]] for k in ("this_side", "other_side_only")},
              **_pick_keys(cq, ("side", "authority"))}
    if race.get("src"):
        race = {k: v for k, v in race.items() if k not in ("src", "route_h_note")}
    s.update(race=race, levelling=lev, speed=speed, gold=gold, bags=bags, gear=gear, professions=prof,
             class_quests=cq)
    if isinstance(s.get("twink"), dict):
        from wowstats import twink as twinkmod

        s["twink"] = twinkmod.summary(s["twink"])
        if isinstance(gear.get("by_bracket"), list):
            # A twink's summary carries its picks: the free rows they beat go to section gear, so the summary fits.
            for b in gear["by_bracket"]:
                b["free"] = f"{len(b.get('free') or [])} rows: section gear"
            gear["how"] = "free: per slot the best quest reward or dungeon drop, in section gear (a twink's picks " \
                          "beat the reliable ones: twink)"
    s["sections"] = {"names": [n for n in SECTIONS if n != "twink" or "twink" in s], "how": SECTION_HOW}
    return s


def _tag(rows: list, **tag) -> list[dict]:
    return [{**tag, **(r if isinstance(r, dict) else {"row": r})} for r in rows or []]


def section_rows(name: str, body) -> tuple[dict, list[dict]]:
    """A section as (its head, its rows): the rows are what pages (each self-describing: which bracket, which
    profession, which list), the head rides on every page."""
    if not isinstance(body, dict):
        return {"value": body}, []
    b = json.loads(json.dumps(body))
    if name == "gear" and isinstance(b.get("by_bracket"), list):
        rows = [r for x in b["by_bracket"] for r in _tag(x.get("free") or [], levels=x["levels"], kind="free")
                + _tag(x.get("buy") or [], levels=x["levels"], kind="buy")]
        b["by_bracket"] = [{"levels": x["levels"], "free_slots": x.get("free_slots"), "free": len(x.get("free") or []),
                            "buy": len(x.get("buy") or []), **_pick_keys(x, ("weapons",))} for x in b["by_bracket"]]
        return b, rows
    if name == "twink" and isinstance(b.get("by_bracket"), list):
        rows = [r for x in b["by_bracket"] for k in ("gear", "enchants", "runner_up")
                for r in _tag(x.get(k) or [], levels=x["levels"], kind=k)]
        b["by_bracket"] = [{k: x[k] for k in ("levels", "gold", "copper", "f")}
                           | {"gear": len(x["gear"]), "enchants": len(x["enchants"])} for x in b["by_bracket"]]
        return b, rows
    if name == "professions" and isinstance(b.get("routes"), dict):
        rows = []
        for p, r in b["routes"].items():
            if isinstance(r, dict):
                rows += _tag(r.get("steps") or [], profession=p, kind="step")
                rows += _tag(r.get("mats") or [], profession=p, kind="material")
        b["routes"] = {k: _route_short(v) for k, v in b["routes"].items()}
        return b, rows
    lists = {"send": ("bags", "gear", "mats"), "race": ("by_race",), "bags": ("craft_on_main", "special",
                                                                              "main_holds", "house_cheapest_by_size"),
             "rules_in_force": ("rules",), "class_quests": ("this_side", "other_side_only"),
             "levelling": ("spec_statements", "respec"), "speed": ("solo",)}.get(name, ())
    rows = []
    for k in lists:
        if isinstance(b.get(k), list):
            rows += _tag(b.pop(k), list=k)
    return b, rows
