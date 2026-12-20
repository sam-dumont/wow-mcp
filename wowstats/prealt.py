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

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from wowstats import alt as altmod
from wowstats import classguide, classmeta, craftdata, crafting, profcaps, route, spending, talents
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


def craft_way(item_id: int, count: int, who: craftdata.Who, codex: bool = False) -> dict | None:
    """The cheapest way the main makes `count` of an item: a recipe of a profession it has at the rank the recipe
    asks, the materials from its bags and bank first (a bolt or leather it can make from what it holds, made),
    the rest at the house (`day`) or a vendor, and the recipe's price when the main isn't known to have it (its
    pattern at the house or a vendor, or the trainer). None when the main can't make it. `codex`: a pattern sold by
    a vendor only Polestar's Codex knows counts too (crafting.recipe_state: a soul bag's pattern in Tanaris)."""
    best = None
    for spell, r in _makers_of(item_id):
        line, rank = r.get("p"), who.ranks.get(r.get("p")) or 0
        if not rank:
            continue
        rs = crafting.recipe_state(line, spell, who, codex=codex)
        sel = rs.get("selected") or {}
        own = rs["state"] in ("known", "in_bags")
        if rs["known"] is False and not sel:
            continue  # not known and nothing in the data teaches it
        if rank < (sel.get("skill") or rs.get("trainer_skill") or r.get("y") or 0):
            continue
        crafts = -(-count // (r.get("n") or 1))
        led = crafting.Ledger(who)
        between = _book(r, crafts, led, {i: sp[0] for i, sp in crafting._makers(line, who).items() if i != item_id})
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
               "mats_copper": mats, **({"learn": learn} if learn else {}), "copper": total,
               **({"unit_copper": total // count} if total is not None else {}),
               **({"unpriced": [x["name"] for x, c in zip(rows, costs, strict=True) if c is None]}
                  if mats is None else {})}
        if best is None or (total is not None and (best["copper"] is None or total < best["copper"])):
            best = way
    return best


def _book(r: dict, crafts: int, led: crafting.Ledger, makers: dict[int, int]) -> list[dict]:
    """Books a recipe's reagents for `crafts` crafts: each from the main's bags and bank first, then made from
    what it holds (bolts from its cloth), then bought; a reagent the house doesn't price is made from bought
    materials when those are priced. Returns the in-between crafts [{spell, count}]."""
    between = []
    for item, n in r["r"]:
        need = n * crafts
        take = min(led.held_left(item), need)
        led.add(item, take)
        need -= take
        sub = craftdata.recipe(makers[item]) if need and item in makers else None
        if sub:
            per = sub.get("n") or 1
            can = min((led.held_left(x) // q for x, q in sub["r"]), default=0)
            k = max(0, min(-(-need // per), can))
            if k < -(-need // per) and craftdata.unit_price(item, led.who) is None and all(
                    craftdata.unit_price(x, led.who) for x, _q in sub["r"]):
                k = -(-need // per)  # the rest isn't at the house: made from bought materials
            if k > 0:
                for x, q in sub["r"]:
                    led.add(x, q * k)
                between.append({"spell": makers[item], "count": k})
                need = max(0, need - k * per)
        led.add(item, need)
    return between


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
    tree's order keeps every pick legal (classguide.check_path)."""
    p = classguide.path(cls)
    got = classguide.picks(cls)
    trees = list(dict.fromkeys([p.get("tree"), *(x["tree"] for x in got)]))
    order = [x for t in trees for x in got if x["tree"] == t]
    out, seen = [], {}
    for lv, x in zip(range(10, 10 + len(order)), order, strict=False):
        seen[x["talent"]] = seen.get(x["talent"], 0) + 1
        out.append({**x, "level": lv, "rank": seen[x["talent"]]})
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


def class_quests(cls: str, faction: str) -> dict:
    """The class's own quests (class mask with the class's bit, not every class) to level 59 that only the other
    side gets (side and race masks), no quest of the same name for this side: a Dwarf Shaman has no Da Voodoo. The
    masks are forever-db's (datamined from the server); the client's tables don't carry a quest's races."""
    from wowstats import forever

    bit = next((b for b, c in talents.CLASS_BITS.items() if c == cls), None)
    if bit is None:
        return {"unknown": f"no class bit for {cls.title()}"}
    d = forever.data()
    mine = SIDE_BIT.get(faction, 0)
    races = sum({classguide.RACE_BIT[race_key(r["race"])] for r in races_of(faction)
                 if race_key(r["race"]) in classguide.RACE_BIT}) | classguide.SKYBORNE_BITS.get(faction.lower(), 0)
    ids = set(d.get("gear_quests") or {}) | set(d.get("quest_gates") or {})
    rows, own = [], set()
    for q in ids:
        side, rmask, classes = forever.quest_gates(q)
        if classes != bit:
            continue  # a class quest is this class's alone
        info = (d.get("quests") or {}).get(str(q)) or []
        name, level, req = (info + [None, None, None])[:3]
        if not name or (req or 0) >= classguide.MAX_LEVEL:
            continue
        if (side in (0, 3) or side & mine) and (not rmask or rmask & races):
            own.add(name)
        else:
            rows.append({"quest": name, "quest_id": int(q), "level": level, "from_level": req})
    by_name: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["quest_id"]):
        if r["quest"] not in own:
            by_name.setdefault(r["quest"], r)
    other = [f"{r['quest']} (quest {r['quest_id']}, level {r['level']}, from {r['from_level']})"
             for r in sorted(by_name.values(), key=lambda r: (r["from_level"] or 0, r["quest"]))]
    return {"other_side_only": other, "authority": "datamined", "src": SRC_QUEST_GATES,
            "how": f"the class's own quests (class mask: this class alone) below level 60 that the {faction} "
                   "side's races can't take (side and race masks), none of the same name open to them",
            "note": "side and race masks are forever-db's (datamined from the server); the client's tables hold no "
                    "quest races, so no client-data check exists; a guide saying the same is a second source, not "
                    "a stronger one"}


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
                        **({"craft": {"item": c["item"], "copper": c["craft"]["copper"]}} if c else {})})
    # The size the gold sets aside: the biggest whose four the main's gold covers now (else the smallest priced),
    # the biggest when its gold isn't read.
    gold = main.gold_copper
    fits = [x for x in by_size if gold is None or x["copper"] <= gold]
    chosen = fits[0] if fits else (by_size[-1] if by_size else None)
    # The special bags for this alt (a Warlock's soul bags, a herbalist's herb bags), per kind: the biggest the main
    # can make (a pattern a vendor sells counts: codex) or the house lists, one of it; the others named.
    extra = []
    for kind in dict.fromkeys(b["kind"] for b in special.values()):
        rows = []
        for i, b in special.items():
            if b["kind"] != kind:
                continue
            p = _price(prices, int(i))
            way = craft_way(int(i), 1, who, codex=True) if who and who.ranks else None
            rows.append((i, b, p, way))
        # The biggest with a price (the house's or a priced craft), else the biggest the main can get at all.
        rows.sort(key=lambda x: (not (x[2] or (x[3] and x[3]["copper"] is not None)), not (x[2] or x[3]),
                                 -x[1]["slots"]))
        top, others = None, []
        for i, b, p, way in rows:
            if top is None and (p or way):
                top = {"item": b["name"], "item_id": int(i), "slots": b["slots"],
                       **({"house_copper": p["copper"], "house_day": p["day"]} if p else {}),
                       **({"craft": way, "pick": buy_or_craft(p["copper"] if p else None, way)} if way else {})}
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
            x["best"] = {**x["best"], "craft": {k: c[k] for k in ("recipe", "profession", "copper", "learn",
                                                                  "unpriced") if k in c}}
    out = {"main_holds": held if main.held else "unknown: no bags read for the main",
           "house_cheapest_by_size": list(best.values()) if prices else "unknown: no auction house scan",
           "craft_on_main": class_bags + crafted if who and who.ranks
           else "unknown: no profession read for the main",
           "four_by_size": by_size,
           **({"set_aside": {"slots": chosen["slots"], "item": chosen["item"], "copper": chosen["copper"],
                             "f": "the biggest size in four_by_size whose four cost <= the main's gold "
                                  f"({price_text(gold) if gold is not None else 'not read: the biggest'})"}}
              if chosen else {}),
           **({"special": extra} if extra else {}),
           "authority": CLIENT + " (bag sizes and kinds, recipes); " + OWN + " (holdings, prices)",
           "note": "the alt has a 16-slot backpack and four bag slots; only plain bags (client container subclass "
                   "Bag) fill them, special bags only for their class or profession; prices: lowest buyout on `day`; "
                   "craft_on_main: the main's cheapest per size (four, its own materials first; `learn` when it "
                   "lacks the recipe) and the class's own bag; four_by_size: per size the cheaper of four bought or "
                   "made"}
    return out


def _free_source(u: dict) -> str | None:
    """A quest reward's or a dungeon drop's short label ("quest Whirlwind Weapon", "Uldaman: Ironaya"), else None."""
    for x in u.get("sources") or []:
        if x.get("kind") == "quest":
            return f"quest {x.get('name') or x.get('quest_id')}" + (f" ({x['zone']})" if x.get("zone") else "")
        if x.get("kind") == "drop" and x.get("dungeon"):
            return f"{x.get('zone') or 'dungeon'}: {x.get('boss') or 'drop'}"
    return None


def gear_section(cls: str, race: str | None, faction: str, main: Main, prices: dict | None,
                 scan: dict | None, who: craftdata.Who | None = None) -> tuple[dict, list[dict]]:
    """(per bracket and slot: the best quest reward or dungeon drop for the class's levelling weights, and the
    house's BoE items that score above it, each with its gain over it and that gain per gold; the BoE items the
    main holds that the alt can wear): gear.advice with the main's bags and bank as held. A slot quests or dungeons
    fill as well as the house is never bought."""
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
                              "spec": (a.get("spec") or {}).get("label"), "src": (a.get("scoring") or {}).get("source")}
        per: dict = {}
        free: dict = {}
        mine: dict = {}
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
            got = _free_source(u)
            if got and (slot not in free or score > free[slot][1]):
                free[slot] = (f"{slot}: {u['name']} ({got}) {round(score)}", score, u["name"])
            ah = next((s for s in u.get("sources") or [] if s.get("kind") == "ah" and s.get("price_copper")), None)
            if not ah or info.get("bind") == "pickup":
                continue
            if slot not in per or score > per[slot][1]:
                per[slot] = ({"slot": slot, "item": u["name"], "item_id": u["item_id"], "wear_at": at,
                              "copper": ah["price_copper"], "score": round(score),
                              **({"day": ah["seen_day"]} if ah.get("seen_day") != (scan or {}).get("day") else {})},
                             score)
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
            gain = score - (base[1] if base else 0)
            r.update(over=base[2] if base else None, gain=round(gain, 1),
                     gain_per_gold=round(gain / max(r["copper"], 1) * 10000, 2))
            buys.append(r)
        brackets.append({"levels": [lo, hi], "free_slots": len(free), "buy": buys,
                         "free": sorted(r for r, *_x in free.values())})
    out = {"weights": scoring, "by_bracket": brackets,
           "how": "per bracket and slot (free_slots: how many quests and dungeons fill): free = the best quest "
                  "reward or dungeon drop (\"slot: item (source) "
                  "score\", the repo's gear score for the class's levelling weights); buy = the house's BoE item "
                  "only when it scores above it, gain = its score - the free one's, gain_per_gold = gain / gold, "
                  "copper the lowest buyout on the scan day or the main's cheaper craft; gold.gear takes what fits",
           "authority": "client data (items, binding); guide and datamined (quest and drop sources); " + OWN +
                        " (prices)"}
    if not prices:
        out["unknown"] = "no auction house scan on the account sells to this side: no BoE priced"
    if scan:
        out["house"] = scan
    return out, list(send.values())


def gear_buys(gear: dict, budget: int | None) -> dict:
    """The house buys worth their gold, in order of score gained per gold, while their running sum fits `budget`
    (the main's gold left after what is due at level 1); the rest are later buys. No budget read: none now."""
    rows = sorted(({**r, "levels": b["levels"]} for b in gear.get("by_bracket") or [] for r in b.get("buy") or []),
                  key=lambda r: -r["gain_per_gold"])
    now, later, run = [], [], 0
    for r in rows:
        if budget is not None and run + r["copper"] <= budget:
            run += r["copper"]
            now.append(r)
        else:
            later.append(r)
    return {"now": [{k: r[k] for k in ("item", "item_id", "slot", "levels", "copper", "gain", "gain_per_gold")}
                    for r in now],
            "now_copper": run, "later": [{k: r[k] for k in ("item", "slot", "levels", "copper", "gain_per_gold")}
                                         for r in later],
            "f": "the buys (gear.by_bracket[].buy) by gain_per_gold, highest first, each taken while the running "
                 "sum <= budget" + ("" if budget is not None else " (no gold read: none taken)")}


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
    """The route as lines ("219-231 Runecloth Belt x13: 3 Bolt of Runecloth, 1 Rune Thread a craft") and, per
    material, the terms its count adds up from ("13 x 3 Runecloth Belt", "39 x 5 made Bolt of Runecloth"): each
    step's crafts times its recipe's reagents (data/craft-reference.json, the client's), a reagent made on the way
    (a bolt from cloth) counted as its own reagents."""
    lines, terms = [], {}
    for st in steps:
        r = craftdata.recipe(st["spell"]) or {}
        made = {x["item"]: x for x in st.get("also") or []}
        regs = ", ".join(f"{n} {craftdata.name(i)}" for i, n in r.get("r") or [])
        lines.append(f"{st['from']}-{st['to']} {st['name']} x{st['crafts']} (expected {st.get('crafts_expected')}): "
                     f"{regs} a craft")
        for i, n in r.get("r") or []:
            m = made.get(i)
            left = n * st["crafts"] - (m["count"] * ((craftdata.recipe(m["spell"]) or {}).get("n") or 1) if m else 0)
            if left > 0:
                terms.setdefault(int(i), []).append(f"{st['crafts']} x {n} {st['name']}"
                                                    + (f" - {n * st['crafts'] - left} made" if m else ""))
            if m:
                for j, q in (craftdata.recipe(m["spell"]) or {}).get("r") or []:
                    terms.setdefault(int(j), []).append(f"{m['count']} x {q} made {m['name']}")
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
    return {"to": reach, "complete": rt["complete"], **({"why_incomplete": rt["why"]} if rt.get("why") else {}),
            "steps": lines,
            "mats": [{"item": r["name"], "item_id": r["item_id"], "need": r["need"],
                      **({"f": " + ".join(terms[r["item_id"]])} if terms.get(r["item_id"]) else {}),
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


def plan(cls: str, race: str | None, faction: str, main: Main, house: dict, professions: list[str]) -> dict:
    prices, scan = house.get("prices"), house.get("scan")
    who = crafter(main, prices, scan, faction) if main.name else None
    gear, gear_send = gear_section(cls, race, faction, main, prices, scan, who)
    prof = profession_section(cls, faction, main, professions, prices, scan)
    bags = bags_section(main, prices, who, cls, prof["planned"])
    train = training_gold(cls, race, faction)
    ride = riding_gold(cls, race, faction)
    first_bags = (bags.get("set_aside") or {}).get("copper")
    prof_c = sum((r.get("mats_copper") or 0) + (r.get("recipes_copper") or 0)
                 for r in prof["routes"].values() if isinstance(r, dict))
    # The house's gear: what the main's gold covers after what is due at level 1 (bags, profession materials),
    # best score per gold first; the rest waits (quest rewards and dungeon drops fill the other slots).
    budget = None if main.gold_copper is None else max(0, main.gold_copper - (first_bags or 0) - prof_c)
    buys = gear_buys(gear, budget) if gear.get("by_bracket") else None
    if buys is not None:
        buys["budget_copper"] = budget
        buys["budget_f"] = (f"main gold {main.gold_copper} - bags {first_bags or 0} - profession_mats {prof_c} = "
                            f"{budget} copper" if budget is not None else "unknown: no gold read for the main")
    gear_c = buys["now_copper"] if buys else 0
    rides = {f"riding_{t['level']}": t["copper"] for t in ride["tiers"]}
    parts = {"training": train["copper"], **rides, "boe_gear": gear_c, "profession_mats": prof_c,
             **({"bags": first_bags} if first_bags is not None else {})}
    known = {k: v for k, v in parts.items() if v is not None}
    total = sum(known.values())
    open_ = [t for t in ride["tiers"] if t["copper"] is None]
    # When each part is needed: at the start (bags, profession materials, the gear bought now), by each bracket
    # (training), at a riding tier's level; what's due by a level is the sum up to it.
    due: dict[int, int] = {}
    for b in train["by_bracket"]:
        due[b["levels"][0]] = due.get(b["levels"][0], 0) + b["copper"]
    for t in ride["tiers"]:
        due[t["level"]] = due.get(t["level"], 0) + (t["copper"] or 0)
    due[1] = due.get(1, 0) + (first_bags or 0) + prof_c + gear_c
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
                    "bags.set_aside; boe_gear: gold.gear.now, the house buys that fit the main's gold after the "
                    "level-1 costs, best score per gold first; quest rewards and dungeon drops fill the rest"}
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
    return {"race": race_section(cls, faction, race), "levelling": levelling_section(cls),
            "speed": speed_section(cls, faction), "class_quests": class_quests(cls, faction), "send": send,
            "gold": gold, "bags": bags, "gear": gear, "professions": prof, "route": route_section(cls, faction)}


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
