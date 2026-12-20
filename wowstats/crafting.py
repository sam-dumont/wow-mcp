"""What a craft takes, priced: the recipe, the skill and the gold.

Owner, 2026-11-25: the gear advice said "find and learn its recipe" and
"materials are never checked", and an assistant asked "how much to level
Tailoring" fell back to web guides. This module answers both from our own
data (data/craft-reference.json, tools/craft_reference/export.py):

- The route is Polestar's profession guide (the source of truth): from the
  character's skill to the one it needs, the guide's crafts in its order,
  each with the expected crafts over that stretch at the recipe's colours,
  the bolts and other in-between crafts its reagents need, the recipes to
  learn on the way (trainer, with Polestar's price, or a pattern) and the
  trainer rank when the route passes the cap.
- The recipe of a crafted item: known (Altoholic's recipe list), a pattern
  in the bags or bank that teaches it (the client's recipe items), or where
  to get one: Polestar's pattern vendors, a trainer recipe, the auction house
  (the player's latest price), else "not in our data" and the one action.
- The materials: what the route and the item take, less what the bags and
  bank hold (counts, from the shipper's wow-bags), the rest at Polestar's
  vendor price for vendor goods, else the latest auction house price of the
  character's house (any age, said), else unknown and said.
- The other way: a crafted item that doesn't bind when picked up can be
  bought; its latest auction house price, with its age.

Every number comes from the data or is left out with what would bring it.
Chance of a skill point per craft (Classic's rule, the one Polestar's guides
count with): 1 below yellow, (grey - skill) / (grey - yellow) from yellow to
grey, 0 at grey.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from wowstats import craftdata, favor, forever, itemdata, profcaps, trainers, travel
from wowstats.kb import rules as kbrules
from wowstats.money import price_text
from wowstats.stores import parse_t

EASY, SOME, HARD = 0, 1, 2  # wowstats.gear EFFORT indexes
BANK_OLD_DAYS = 3
GATHERING = (182, 186, 393)  # Herbalism, Mining, Skinning (craftdata.NAMES): skill from the nodes, not crafts













def chance(skill: int, yellow: int, grey: int) -> float:
    if skill < yellow:
        return 1.0
    if skill >= grey or grey <= yellow:
        return 0.0
    return (grey - skill) / (grey - yellow)


def crafts_between(a: int, b: int, yellow: int, grey: int) -> float | None:
    """Expected crafts from skill a to b on one recipe; None when it goes grey first."""
    total = 0.0
    for s in range(a, b):
        p = chance(s, yellow, grey)
        if p <= 0:
            return None
        total += 1 / p
    return total


# Crafter's Journal Planner.lua (GREEN_RISK 0.5): counts with half a standard
# deviation of bad luck on top of the expected crafts, so the materials bought
# cover the run more often than half the time. Here the deviation is the whole
# stretch's: each point is a geometric draw (variance (1 - p) / p^2), and the
# stretch's variance is their sum.
GREEN_RISK = 0.5


def crafts_spread(a: int, b: int, yellow: int, grey: int) -> float | None:
    """The standard deviation of the crafts from skill a to b; None when it goes grey first."""
    var = 0.0
    for s in range(a, b):
        p = chance(s, yellow, grey)
        if p <= 0:
            return None
        var += (1 - p) / (p * p)
    return math.sqrt(var)


def crafts_to_buy(a: int, b: int, yellow: int, grey: int) -> int | None:
    """The crafts to buy materials for: expected plus GREEN_RISK deviations, whole."""
    exp, sd = crafts_between(a, b, yellow, grey), crafts_spread(a, b, yellow, grey)
    if exp is None or sd is None:
        return None
    return math.ceil(exp + GREEN_RISK * sd - 1e-9)




def crafter_of(sheet: dict, held: dict | None, market: dict | None, *, done=None, writ_turnins: dict | None = None,
               level: int | None = None) -> craftdata.Who:
    """The character's crafter state, the one builder for the gear advice and the professions answer: who_from()
    with the quests done and the Recorder's writ hand-ins (Views.writ_turnins) set together, so the Favor plan
    and the writs view count the same writs (one without the hand-ins counted every writ as done before the
    one-time rule: "0 of 3" beside "3 of 3", 9 Dec eval). done None: the quest data wasn't read."""
    who = who_from(sheet, held, market)
    who.quests_done = set(done) if done is not None else None
    if who.quests_done is not None:
        who.writ_turnins = dict(writ_turnins or {})
    who.level = level
    return who


def who_from(sheet: dict, held: dict | None, market: dict | None) -> craftdata.Who:
    """A Who from the gear advice's inputs: the sheet (professions with
    their caps, recipes), wowstats.gear.sheets.newest_bags() and ahsource.market()."""
    ranks, caps, known = {}, {}, {}
    for p in sheet.get("professions") or []:
        ln = craftdata.line_of(p.get("skill_id") if isinstance(p.get("skill_id"), int) else p.get("name"))
        if ln and isinstance(p.get("rank"), (int, float)):
            if p.get("max_rank_from"):
                ranks[ln] = int(p["rank"])
                caps[ln] = p.get("max_rank") if p["max_rank_from"] != "tiers" else None
            else:
                ranks[ln], cap, src = profcaps.cap_of(int(p["rank"]), None, p)
                caps[ln] = cap if src != "tiers" else None
    for r in sheet.get("recipes") or []:
        ln = craftdata.line_of(r.get("profession")) if isinstance(r, dict) else None
        if ln and isinstance(r.get("known"), list):
            known[ln] = {int(x) for x in r["known"] if isinstance(x, (int, float)) or str(x).isdigit()}
    held_obj, held, held_at, ids, bank_days = held, None, {}, set(), None
    ids_by_place = {}
    if held_obj:
        counts = held_obj.get("counts") or {}
        ids_by_place = {k: set(held_obj[k]) for k in ("bags", "bank") if held_obj.get(k) is not None}
        held = {k: {int(i): int(n) for i, n in c.items()} for k, c in counts.items() if c is not None} or None
        held_at = dict(held_obj.get("at") or {})
        ids = {int(i) for k in ("bags", "bank") for i in held_obj.get(k) or []}
        bank_days = _days_ago(held_at.get("bank"))
    mk = market or {}
    fishing = next((int(p["rank"]) for p in sheet.get("professions") or []
                    if (p.get("skill_id") == FISHING or str(p.get("name") or "").lower() == "fishing")
                    and isinstance(p.get("rank"), (int, float))), 0 if sheet.get("professions") else None)
    return craftdata.Who(ranks=ranks, caps=caps, known=known, fishing=fishing, side=sheet.get("faction"), held=held,
                         held_at=held_at,
                         bank_days=bank_days, ids=ids, ids_by_place=ids_by_place, prices=mk.get("latest"),
                         listings=mk.get("items") or {},
                         money=mk.get("money_copper"),
                         goal=mk.get("mount"), auction_faction=(mk.get("scan") or {}).get("faction"),
                         reps=sheet.get("reps"),
                         turn_in_rep=sheet.get("turn_in_rep"), favor_held=sheet.get("favor_held"))


# The slot an Enchanting recipe enchants, as its own name says it ("Enchant
# Necklace - Agility": the client's spell names), by the shipper's slot id.
ENCHANT_SLOT = {"Necklace": 2, "Chest": 5, "Boots": 8, "Bracer": 9, "Gloves": 10, "Cloak": 15, "Weapon": 16,
                "2H Weapon": 16, "Shield": 17, "Off-Hand": 17}


def enchant_requirements() -> dict[str, int]:
    """Lowest recorded skill for each enchant spell, from trainers, formulas and starting recipes."""
    data = craftdata.reference()
    learn: dict[str, int] = {}

    def at(spell, skill) -> None:
        if isinstance(skill, int | float) and skill > 0:
            learn[str(spell)] = min(learn.get(str(spell), 10**6), int(skill))

    for s, r in (data.get("trainer") or {}).items():
        at(s, r.get("from"))
    for s, r in ((data.get("_observations") or {}).get("trainer") or {}).items():
        at(s, r.get("skill"))
    for spell, req in (data.get("patterns") or {}).values():
        at(spell, req)
    for s, r in (data.get("recipes") or {}).items():
        if r.get("auto") and r.get("p") == 333:
            at(s, 1)
    return learn


def enchant_skill() -> dict[int, int]:
    """{slot: the lowest Enchanting skill at which a recipe for that slot can
    be learned}: the trainer's skill for it (the guide's, or one a player's
    trainer showed), 1 for a recipe known from the start, a formula's own
    required skill. A recipe with no known way to learn it says nothing; a
    slot with none isn't in the answer (unknown, never 0)."""
    learn = enchant_requirements()
    out: dict[int, int] = {}
    for s, r in (craftdata.reference().get("recipes") or {}).items():
        name = str(r.get("name") or "")
        slot = ENCHANT_SLOT.get(name.split(" - ")[0][8:]) if r.get("p") == 333 and name.startswith("Enchant ") else None
        need = learn.get(s)
        if slot is not None and need is not None:
            out[slot] = min(out.get(slot, need), need)
    return out


def gear_sources(who: craftdata.Who | None = None) -> dict[str, list[dict]]:
    """Client create-item spells with a way to learn them. Without a character use
    trainers, auto-learned recipes and guide vendors. With one, add the recipes
    they know and the patterns in their bags, bank or current auction listings."""
    data = craftdata.reference()
    recipes, patterns = data.get("recipes") or {}, data.get("patterns") or {}
    if who is None:
        trainer = data.get("trainer") or {}
        observed = (data.get("_observations") or {}).get("trainer") or {}
        skills = {s: r.get("from") for s, r in trainer.items()}
        skills.update({s: r["skill"] for s, r in observed.items()})
        skills.update({s: 1 for s, r in recipes.items() if r.get("auto")})
        # A trainer ForeverDB saw teaching it in Forever (trainer_costs, its
        # s/f labels): a learn route of its own, so a crafted item doesn't
        # hang on ForeverDB's item list still naming the craft (Green Linen
        # Bracers left that list on 2026-12-08, its trainer stayed).
        for s, c in ((itemdata.sources_data() or {}).get("trainer_costs") or {}).items():
            if c.get("label") in ("s", "f"):
                skills.setdefault(s, None)
        sources = data.get("_observations") or {}
        found = set(data.get("pattern_vendor") or {})
        found.update(sources.get("pattern_drop") or {})
        found.update(sources.get("pattern_merchant") or {})
    else:
        skills = {str(s): None for line, spells in who.known.items() for s in spells
                  if (recipes.get(str(s)) or {}).get("p") == line}
        found = {str(i) for i in who.ids}
        found.update(str(i) for i, listing in who.listings.items()
                     if listing.get("price_copper") and i not in data.get("_bop", set()))
    for item in found:
        if item in patterns:
            spell, required = patterns[item]
            skills.setdefault(str(spell), required)
    out = {}
    for spell, required in sorted(skills.items(), key=lambda x: int(x[0])):
        r = recipes.get(spell) or {}
        if r.get("i") and r.get("p") in craftdata.NAMES:
            row = {"kind": "craft", "profession": craftdata.NAMES[r["p"]], "spell": int(spell),
                   "skill": required, "via": "client-recipe"}
            out.setdefault(str(r["i"]), []).append(row)
    return out


def _days_ago(t) -> int | None:
    import time

    if not t:
        return None
    d = parse_t(t)
    if d.year < 2000:
        return None
    return max(0, int((time.time() - d.timestamp()) // 86400))


# --- prices -------------------------------------------------------------------






def days_words(d) -> str:
    return {None: "", 0: "today", 1: "yesterday"}.get(d, f"{d} days ago")


# --- the ledger: what a plan takes, against what is held ----------------------


class Ledger:
    """Materials a plan takes, drawn from the bags first, then the bank,
    then bought. One ledger per answer, so the route and the item share the
    same stacks."""

    def __init__(self, who: craftdata.Who):
        self.who = who
        self.need: dict[int, int] = {}
        self.order: list[int] = []
        self.made: dict[int, int] = {}  # what the route's own crafts made and later crafts haven't used yet

    def produce(self, item_id: int, n: int) -> None:
        self.made[item_id] = self.made.get(item_id, 0) + max(0, n)

    def use_made(self, item_id: int, n: int) -> int:
        """Takes up to n of what the route made; how many it took."""
        took = min(n, self.made.get(item_id, 0))
        self.made[item_id] = self.made.get(item_id, 0) - took
        return took

    def add(self, item_id: int, n: int) -> None:
        if n <= 0:
            return
        if item_id not in self.need:
            self.order.append(item_id)
        self.need[item_id] = self.need.get(item_id, 0) + n

    def held_left(self, item_id: int) -> int:
        stock = sum(self.who.minimum(k, item_id) for k in ("bags", "bank"))
        return max(0, stock - self.need.get(item_id, 0))

    def row(self, i: int, n: int, reserved: int = 0) -> dict:
        bags, bank = (self.who.quantity(k, i) for k in ("bags", "bank"))
        minimum = sum(self.who.minimum(k, i) for k in ("bags", "bank"))
        shortage = max(0, n - max(0, minimum - reserved))
        buy = shortage if shortage == 0 or (bags is not None and bank is not None) else None
        price = craftdata.unit_price(i, self.who) if shortage else None
        cost = price["copper"] * shortage if price else (0 if not shortage else None)
        row = {"item_id": i, "name": craftdata.name(i), "need": n, "bags": bags, "bank": bank, "buy": buy,
               "buy_up_to": shortage, "unit_copper": price["copper"] if price else None,
               "price_from": price["from"] if price else None,
               "cost_copper": cost if buy is not None else None, "budget_copper": cost}
        if price and price["from"] == "ah":
            row.update(seen_day=price.get("seen_day"), days_ago=price.get("days_ago"), seen_t=price.get("seen_t"))
            # The house's depth: the units its newest scan listed. Beyond them the price is unknown (5c for the
            # one cheap stack is not the price of a hundred): priced up to what is listed, the rest said short.
            listed = craftdata.listed_of(i, self.who)
            if listed is not None and shortage > listed:
                row.update(ah_listed=listed, beyond_listed=shortage - listed,
                           cost_copper=price["copper"] * listed if buy is not None else None,
                           budget_copper=price["copper"] * listed)
                way = other_way(i, self.who)
                if way:
                    row["other_way"] = way
        return row

    def rows(self) -> list[dict]:
        return [self.row(i, self.need[i]) for i in self.order]




FISHING = 356
COOKING = 185


def other_way(item_id, who: craftdata.Who) -> dict | None:
    """Another way to a Cooking reagent nobody sells (a raw fish or meat): Fishing for a fish, with the
    character's rank (0: not learned; None: the sheet wasn't read), and the creatures that drop it
    (wowstats.farm) for the rest. None for any other item."""
    if str(item_id) in (craftdata.reference().get("vendor") or {}) or not any(
            r.get("p") == COOKING and any(i == int(item_id) for i, _n in r.get("r") or ())
            for r in (craftdata.reference().get("recipes") or {}).values()):
        return None
    rank = who.fishing
    fish = ("not read" if rank is None else "not learned: train it at a fishing trainer" if not rank
            else f"your skill {rank}")
    return {"fishing_skill": rank,
            "say": f"A fish beyond what the house lists is caught with Fishing ({fish}); meat drops from creatures."}


def mats_summary(rows: list[dict], who: craftdata.Who) -> dict:
    cost = sum(r["budget_copper"] or 0 for r in rows)
    unpriced = [r for r in rows if r["buy_up_to"] and r["budget_copper"] is None]
    short = [r for r in rows if r.get("beyond_listed")]
    covered = sum(r["buy"] == 0 for r in rows)
    ages = [r["days_ago"] for r in rows if r.get("price_from") == "ah" and r.get("days_ago") is not None]
    return {"cost_copper": cost, "items": len(rows), "covered": covered,
            "counts_known": all(r["buy"] is not None for r in rows),
            "unpriced": [r["name"] for r in unpriced]
            + [f"{r['beyond_listed']} {r['name']} beyond the {r['ah_listed']} listed" for r in short],
            "oldest_price_days": max(ages) if ages else None}


def _material_quotes(reagents, who: craftdata.Who) -> tuple[list[dict], int | None]:
    mats = []
    for iid, qty in reagents:
        unit = craftdata.unit_price(iid, who) or {}
        mats.append({"item_id": iid, "item": craftdata.name(iid), "count": qty, "unit_copper": unit.get("copper"),
                     "total_copper": qty * unit["copper"] if unit else None, "source": unit.get("from"),
                     "seen_day": unit.get("seen_day")})
    amounts = [m["total_copper"] for m in mats]
    return mats, sum(amounts) if amounts and None not in amounts else None


def _subcraft_quotes(r: dict, who: craftdata.Who, mats: list[dict]) -> tuple[list[dict], int | None]:
    """Make cheaper intermediates with known recipes. Price whole batches, with no credit for surplus."""
    cheaper = {}
    needed = dict(r["r"])
    for spell in who.known.get(r["p"]) or ():
        sub = craftdata.recipe(spell) or {}
        material = sub.get("i")
        if material not in needed or material == r["i"]:
            continue
        batches = math.ceil(needed[material] / sub["n"])
        inputs, cost = _material_quotes([(i, n * batches) for i, n in sub["r"]], who)
        if cost is not None and (material not in cheaper or cost < cheaper[material]["cost_copper"]):
            cheaper[material] = {"item_id": material, "spell_id": spell, "crafts": batches, "materials": inputs,
                                 "cost_copper": cost}
    alternatives, costs = [], []
    for mat in mats:
        direct = mat["total_copper"]
        sub = cheaper.get(mat["item_id"])
        if sub and (direct is None or sub["cost_copper"] < direct):
            alternatives.append(sub)
            costs.append(sub["cost_copper"])
        else:
            costs.append(direct)
    return alternatives, sum(costs) if alternatives and None not in costs else None


def craft_quote(r: dict, who: craftdata.Who, target: int) -> dict:
    """One craft at direct reagent prices. Owned stacks reduce the shopping bill only."""
    mats, full = _material_quotes(r["r"], who)
    alternatives, made = _subcraft_quotes(r, who, mats)
    led = Ledger(who)
    shopping = [led.row(iid, qty)["cost_copper"] for iid, qty in r["r"]]
    cash = sum(shopping) if None not in shopping else None
    iid, count = r["i"], r["n"]
    ask = craftdata.ah_price(iid, who) if iid not in craftdata.reference()["_bop"] else None
    # The sale: the median of the item's daily prices, not one day's lowest ask (a single auction), less the
    # house's cut and the deposit (sale_value); the auction house takes ah_room of them, a vendor the rest.
    value = sale_value(iid, who)
    gross = value["median_copper"] * count if value else None
    proceeds = value["proceeds_copper"] * count if value else None
    rank, cap = who.ranks[r["p"]], who.caps.get(r["p"])
    yellow, grey = r["y"], r["g"]
    stop = min(target, grey, cap or target)
    exp = crafts_between(rank, stop, yellow, grey) if rank < stop else None
    pct = round(100 * chance(rank, yellow, grey), 1) if cap is None or rank < cap else 0
    quote = {"output_count": count, "materials": mats, "materials_copper": full, "cash_for_materials_copper": cash,
            "ask_unit_copper": ask["price_copper"] if ask else None, "ask_seen_day": (ask or {}).get("seen_day"),
            "median_unit_copper": (value or {}).get("median_copper"), "median_days": (value or {}).get("median_days"),
            "deposit_copper": (value or {}).get("deposit_copper"), "ah_can_take": (value or {}).get("ah_room"),
            "vendor_unit_copper": vendor_sell(iid) or None,
            "in_recent_scan": iid in who.listings, "after_cut_copper": proceeds,
            "gross_margin_copper": gross - full if gross is not None and full is not None else None,
            "margin_after_cut_copper": proceeds - full if proceeds is not None and full is not None else None,
            "yellow": yellow, "grey": grey, "skill_up_pct_now": pct, "skill_to": stop if exp else None,
            "expected_crafts": math.ceil(exp) if exp else None}
    if alternatives:
        quote.update(make_reagents=alternatives, materials_with_subcrafts_copper=made,
                     gross_margin_with_subcrafts_copper=gross - made if None not in (gross, made) else None,
                     margin_with_subcrafts_after_cut_copper=proceeds - made if None not in (proceeds, made) else None)
    return quote


def book_reagents(r: dict, crafts: int, led: Ledger, makers: dict[int, int]) -> tuple[list[dict], list[dict]]:
    """Books a recipe's reagents for `crafts` crafts, the one costing of a crafted item for every tool (the
    professions tool's item plan, the pre-alt's bags and gear): each reagent from the bags and bank first, then
    made from what they hold (bolts from cloth), then bought; a reagent the house doesn't price is made from bought
    materials when those are priced. `makers`: reagent item -> the recipe that makes it (_makers).

    A maker with its own cooldown (Mooncloth from Felcloth: one per 95 hours, the client's SpellCooldowns) makes a
    reagent only when nobody sells it, as the levelling route does (_reagent_unit): the house's units are bought.
    Either way it is said (`cooldowns`): the cooldown, the crafts and the days they take at least, how many the
    held materials make, and buying the reagent as the other way with its price.

    Returns (the in-between crafts [{spell, item, count}], the cooldown notes)."""
    between, cooldowns = [], []
    for item, n in r["r"]:
        need = n * crafts
        take = min(led.held_left(item), need)
        led.add(item, take)
        need -= take
        sub = craftdata.recipe(makers[item]) if need and item in makers else None
        if sub:
            per = sub.get("n") or 1
            cd = cooldown(makers[item])
            buy = craftdata.unit_price(item, led.who)
            can = min((led.held_left(x) // q for x, q in sub["r"]), default=0)
            k = max(0, min(-(-need // per), can))
            if k < -(-need // per) and buy is None and all(
                    craftdata.unit_price(x, led.who) for x, _q in sub["r"]):
                k = -(-need // per)  # the rest isn't at the house: made from bought materials
            if cd:
                h = cd["cooldown_h"]
                made_k = 0 if buy is not None else k
                cooldowns.append({
                    "item": craftdata.name(item), "item_id": item, "need": need, "made_by": sub.get("name"),
                    "spell": makers[item], "cooldown_h": h, "held_make": can * per,
                    "crafts": made_k, "days_at_least": round(max(0, made_k - 1) * h / 24, 1),
                    "buy_instead": ({"unit_copper": buy["copper"], "copper": buy["copper"] * need,
                                     "from": buy["from"], **({"day": buy["seen_day"]} if buy.get("seen_day") else {})}
                                    if buy else "not listed at the house"),
                    "say": (f"{sub.get('name')} has a {h}-hour cooldown (client SpellCooldowns): "
                            + (f"{need} bought at the house; making them instead takes {-(-need // per)} crafts, "
                               f"{round(max(0, -(-need // per) - 1) * h / 24, 1)} days at least"
                               if buy is not None else
                               f"none listed at the house, so {k} crafts, one per cooldown: "
                               f"{round(max(0, k - 1) * h / 24, 1)} days at least"))})
                k = made_k
            if k > 0:
                for x, q in sub["r"]:
                    led.add(x, q * k)
                between.append({"spell": makers[item], "item": item, "count": k})
                need = max(0, need - k * per)
        led.add(item, need)
    return between, cooldowns


def _book_recipe(spell: int, crafts: int, led: Ledger, made_here: dict[int, int] | None = None) -> list[dict]:
    """Books a recipe's reagents for `crafts` crafts; a reagent made by an
    in-between craft (bolts) is made from what the holdings don't cover.
    Returns the in-between crafts [{spell, item, count}]."""
    r = craftdata.recipe(spell)
    if not r or crafts <= 0:
        return []
    extra = []
    for item, n in r["r"]:
        need = n * crafts
        need -= led.use_made(item, need)  # made earlier on the route (the guide's skill-up bolts)
        if need <= 0:
            continue
        via = (made_here or {}).get(item)
        if via:
            have = led.held_left(item) or 0
            take = min(have, need)
            led.add(item, take)
            make = need - take
            if make > 0:
                per = (craftdata.recipe(via) or {}).get("n") or 1
                k = math.ceil(make / per)
                extra.append({"spell": via, "item": item, "count": k})
                extra += _book_recipe(via, k, led)
        else:
            led.add(item, need)
    return extra


# --- the route: Polestar's profession guide -------------------------------------


def specialisation(line: int, spells) -> dict | None:
    """The line's specialisation the character has, from recipes it knows or
    crafted that only a specialisation learns (the client's ItemSparse
    RequiredAbility on the recipe item, data/forever-reference.json
    `spec_plans`): a craft of Enchanted Battlehammer means Master Hammersmith.
    {spell, name, from: [recipes], src}; None when none of them tells."""
    sp = forever.data().get("spec_plans") or {}
    plans, names = sp.get("plans") or {}, sp.get("names") or {}
    if not plans:
        return None
    patterns = craftdata.reference().get("patterns") or {}
    spec_of = {int(v[0]): int(plans[item]) for item, v in patterns.items() if item in plans and v}
    seen: dict[int, list[str]] = {}
    for spell in spells or ():
        r = craftdata.recipe(spell) or {}
        spec = spec_of.get(int(spell))
        if spec and r.get("p") == line:
            seen.setdefault(spec, []).append(r.get("name") or f"Spell {spell}")
    if not seen:
        return None
    # The choices of one rank exclude each other; a master (Hammersmith, 17040) is a Weaponsmith (9787) too,
    # and the client's ids put the masters after: the highest names it.
    spec = max(seen)
    return {"spell": spec, "name": names.get(str(spec)), "from": sorted(set(seen[spec])),
            "src": "a recipe only it learns (client ItemSparse RequiredAbility), known or crafted"}


def guide(line: int) -> dict | None:
    return (craftdata.reference().get("guides") or {}).get(str(line))


def describe_professions(gear: dict, books: list, skills: dict, side: str | None = None,
                         level: int | None = None) -> None:
    """Enrich the character tab from the same sheet and guide the profession planner uses: the next craft
    on the guide, the next rank and where to train it, said first when the only trainer is hard to reach
    (trainers.train_next, the professions tool's own: Annora inside Uldaman, a hostile town, another
    continent)."""
    who = who_from({**gear, "recipes": books}, None, None)
    tiers = profcaps.next_tiers()
    for prof in gear["professions"]:
        line, rank, cap = prof.get("skill_id"), prof.get("rank"), prof.get("max_rank")
        if seen := skills.get(line):
            prof["last_skill"] = {"at": seen.get("t"), "rank": seen.get("rank")}
        if line in who.known:
            prof["known_recipes"] = sorted(((craftdata.recipe(spell) or {}).get("name") or f"Spell {spell}"
                                            for spell in who.known[line]), key=str.casefold)
        elif line in craftdata.NAMES:
            prof["recipes_unscanned"] = True
        tier = tiers.get(cap)
        if tier and (row := trainers.rank(line, tier[0])):
            prof["next_rank"] = {"name": tier[1], "need_skill": tier[3], "need_level": row.get("level", tier[2])}
        if line is not None and (rank is not None or cap is not None):
            tn = trainers.train_next(trainers.ranks_with_trainers(line, side, level), rank, cap)
            if tn:
                at = tn["trainer"]
                prof["train_next"] = {"name": tn["name"], "cap": tn.get("cap"), "hard": tn["hard"], "say": tn["say"],
                                      "trainer": {k: at[k] for k in ("name", "npc_id", "zone", "x", "y", "continent")
                                                  if at.get(k) is not None}}
        if rank is None or not guide(line):
            continue
        target = min(rank + 5, who.caps.get(line) or 300)
        steps = route(line, rank, target, who)["steps"]
        if steps:
            prof["next_craft"] = {k: steps[0][k] for k in ("name", "from", "to", "crafts", "known")}


def trainer_rank_row(line: int, max_rank: int) -> dict | None:
    for n in range(1, 5):
        r = trainers.rank(line, n)
        if r and r.get("max") == max_rank:
            return r
    return None


def _bracket_from(g: dict, st: dict) -> int | None:
    sec = st.get("section")
    secs = g.get("sections") or []
    return secs[sec - 1][0] if isinstance(sec, int) and 0 < sec <= len(secs) else None


def _section(g: dict, st: dict) -> list | None:
    sec, secs = st.get("section"), g.get("sections") or []
    return secs[sec - 1] if isinstance(sec, int) and 0 < sec <= len(secs) else None


def _rank_from(g: dict, mx, st: dict) -> int | None:
    """Where a rank starts to matter: the cap of the rank below it among the guide's own train goals.
    Polestar v0.4.4's guides train a rank ahead, in the section before its cap (Artisan Tailoring in the
    200-205 section), so the section's start is not the rank's; a guide with one rank keeps the section's."""
    below = [x.get("max") for s in g.get("steps") or [] for x in s.get("goals") or []
             if x["t"] == "train" and isinstance(x.get("max"), int) and isinstance(mx, int) and x["max"] < mx]
    return max(below) if below else _bracket_from(g, st)


def trainer_cost(spell: int) -> dict | None:
    """{copper, source} of a trainer recipe from ForeverDB (data/foreverdb/item-sources.json trainer_costs,
    owner 2026-12-01). The source names ForeverDB's data version and build and how sure the price is: "seen
    in Forever" at a Forever trainer, or "Classic data, may differ in Forever"."""

    d = itemdata.sources_data() or {}
    c = (d.get("trainer_costs") or {}).get(str(spell))
    if not c:
        return None
    src = d.get("source") or {}
    return {"copper": c["copper"],
            "source": {"via": "foreverdb", "label": c["label"], "basis": itemdata.BASIS.get(c["label"], ""),
                       "data_version": src.get("data_version"), "build": src.get("build")}}


def _trainer_recipe(spell: int, npcs: list | None = None) -> dict:
    ref = craftdata.reference()
    guide_row = (ref.get("trainer") or {}).get(str(spell)) or {}
    observed = (ref.get("_observations", {}).get("trainer") or {}).get(str(spell)) or {}
    # Who teaches it: the guide's `learn ... npc` trainers (Polestar v0.4.4 on).
    npcs = (ref.get("trainer_npcs") or {}).get(str(spell)) or list(npcs or [])
    if not guide_row and not observed and not npcs:
        return {}
    out = {"kind": "trainer", "skill": guide_row.get("from"), "copper": guide_row.get("copper")}
    if guide_row.get("source"):  # the skill from the pinned guide notes (tools/polestar_notes.py) says so
        out["source"] = guide_row["source"]
    if out["copper"] is None and (cost := trainer_cost(spell)):
        out.update(copper=cost["copper"], copper_source=cost["source"])
    if npcs:
        out["npcs"] = npcs
    return {**out, **observed}


def route(line: int, rank: int, target: int, who: craftdata.Who, led: Ledger | None = None) -> dict:
    """Polestar's guide from `rank` to `target`: its crafts in order with the
    expected count over that stretch, the in-between crafts, the recipes to
    learn and the trainer ranks on the way, the materials booked in `led`."""
    g = guide(line)
    led = led or Ledger(who)
    out: dict = {"profession": craftdata.NAMES.get(line), "from": rank, "to": target, "guide": (g or {}).get("id"),
                 "steps": [], "learn": [], "train": [], "complete": True}
    if not g:
        out.update(complete=False, why=f"no Polestar guide for {craftdata.NAMES.get(line, line)} in our data")
        return out
    if target <= rank:
        return out
    cap = who.caps.get(line)
    s = rank
    pending: list[tuple[dict, dict]] = []  # the guide's learn goals met on the way
    between = {x["item"]: x["spell"] for st in g["steps"] for x in st.get("goals") or []
               if x["t"] == "craft" and not x.get("until") and x.get("item")}
    until_sections = {st.get("section") for st in g["steps"] for x in st.get("goals") or []
                      if x["t"] == "craft" and x.get("until")}
    patterns = craftdata.reference().get("patterns") or {}
    for st in g["steps"]:
        if s >= target:
            break
        goals = st.get("goals") or []
        mains = [x for x in goals if x["t"] == "craft" and x.get("until")]
        # Polestar v0.4.4 levels some brackets with counted crafts ("Craft 30 Bolts of Linen Cloth", 1-30): a
        # counted craft in a section with no `until` craft is that section's skill-up, up to its end. What it
        # makes goes to the ledger for the crafts after it, never made twice.
        sec = _section(g, st)
        if not mains and not st.get("spec") and sec and st.get("section") not in until_sections:
            for x in (x for x in goals if x["t"] == "craft" and not x.get("until") and x.get("count")):
                y = x.get("yellow") or (craftdata.recipe(x["spell"]) or {}).get("y") or 0
                gr = x.get("grey") or (craftdata.recipe(x["spell"]) or {}).get("g") or 0
                stop = min(sec[1], target, gr) if gr else min(sec[1], target)
                if s >= stop:
                    continue
                exp = crafts_between(s, stop, y, gr)
                if exp is None:
                    continue
                n = crafts_to_buy(s, stop, y, gr)
                extra = _book_recipe(x["spell"], n, led, between)
                if x.get("item"):
                    led.produce(x["item"], n * ((craftdata.recipe(x["spell"]) or {}).get("n") or 1))
                out["steps"].append({"step": st["n"], "title": st.get("title"), "spell": x["spell"],
                                     "item_id": x.get("item"), "name": (craftdata.recipe(x["spell"]) or {}).get("name")
                                     or craftdata.name(x.get("item")), "from": s, "to": stop, "crafts": n,
                                     "yellow": y, "grey": gr, "known": who.knows(line, x["spell"]),
                                     "crafts_expected": round(exp, 1),
                                     "also": [{**e, "name": craftdata.name(e["item"])} for e in extra],
                                     "note": st.get("note")})
                s = stop
        for tr in (x for x in goals if x["t"] == "train" and not x.get("optional")):
            # A rank opens the bracket (from, max]: needed when the route goes
            # past `from` and the cap (or, unknown, the skill) is still below.
            mx, frm = tr.get("max"), _rank_from(g, tr.get("max"), st)
            if not mx or frm is None or target <= frm or any(t["max"] == mx for t in out["train"]):
                continue
            if (cap is not None and cap < mx) or (cap is None and s <= frm):
                from wowstats import trainers

                row = trainer_rank_row(line, mx) or {}
                note = trainers.unchecked(row)
                out["train"].append({"rank": tr.get("rank"), "max": mx, "from": frm, "step": st["n"],
                                     "copper": trainers.rank_price(line, tr.get("rank"), row), "known_cap": cap,
                                     **({"price_note": note} if note else {})})
        for le in (x for x in goals if x["t"] == "learn"):
            only = (le.get("only") or {}).get("factions")
            if not (only and who.side and who.side not in only):
                pending.append((st, le))
        # A pattern the guide buys ("Buy Pattern: Runecloth Gloves", from a vendor or the auction house) is a
        # recipe to learn too: its goal is the pattern item, the client's tables say what it teaches.
        for x in (x for x in goals if x["t"] in ("buy", "auction") and str(x.get("item")) in patterns):
            pending.append((st, {"t": "learn", "spell": patterns[str(x["item"])][0], "item": x["item"],
                                 "via": x["t"]}))
        for m in mains:
            if s >= target or m["until"] <= s:
                continue
            stop = min(m["until"], target)
            y = m.get("yellow") or (craftdata.recipe(m["spell"]) or {}).get("y") or 0
            gr = m.get("grey") or (craftdata.recipe(m["spell"]) or {}).get("g") or 0
            exp = crafts_between(s, stop, y, gr)
            if exp is None:
                continue  # grey before the stretch ends: the guide's next craft takes over
            n = crafts_to_buy(s, stop, y, gr)
            # The in-between crafts (bolts): the step's own, else the guide's. Polestar v0.4.4 gives them their
            # own step ahead of the craft that uses them ("Craft 37 Bolts of Woolen Cloth", then the capes).
            made = {**between, **{x["item"]: x["spell"] for x in goals
                                  if x["t"] == "craft" and not x.get("until") and x.get("item")}}
            extra = _book_recipe(m["spell"], n, led, made)
            out["steps"].append({"step": st["n"], "title": st.get("title"), "spell": m["spell"],
                                 "item_id": m.get("item"), "name": (craftdata.recipe(m["spell"]) or {}).get("name")
                                 or craftdata.name(m.get("item")), "from": s, "to": stop, "crafts": n,
                                 "yellow": y, "grey": gr, "known": who.knows(line, m["spell"]),
                                 "crafts_expected": round(exp, 1),
                                 "also": [{**x, "name": craftdata.name(x["item"])} for x in extra],
                                 "note": st.get("note")})
            s = stop
        # A gathering profession's stretch with no craft ("Mine Tin, Silver and Iron until 155"): the skill comes
        # from the nodes the step names, nothing to buy. Without it Mining stopped where smelting does (140).
        if line in GATHERING and not any(x["t"] == "craft" for x in goals):
            for x in (x for x in goals if x["t"] == "skill" and (x.get("level") or 0) > s and s < target):
                stop = min(x["level"], target)
                out.setdefault("gather", []).append({"step": st["n"], "title": st.get("title"), "from": s,
                                                     "to": stop, "note": st.get("note")})
                s = stop
    # A recipe is learnt when the route crafts it (a main craft or a bolt in
    # between), once, and only when the character doesn't know it yet.
    used = {x["spell"] for x in out["steps"]} | {a["spell"] for x in out["steps"] for a in x["also"]}
    seen: set[int] = set()
    for st, le in pending:
        sp = le["spell"]
        if sp not in used or sp in seen or who.knows(line, sp):
            continue
        seen.add(sp)
        entry = {"spell": sp, "name": (craftdata.recipe(sp) or {}).get("name"), "step": st["n"],
                 "known": who.knows(line, sp)}
        if (item := le.get("item")) and not le.get("npcs"):  # npcs: trainers teach it, item or not (#665)
            entry.update(_pattern_entry(item, who))
        else:
            tr = _trainer_recipe(sp, le.get("npcs"))
            entry.update(trainer=True, copper=tr.get("copper"), skill=tr.get("skill"),
                         **({"copper_source": tr["copper_source"]} if tr.get("copper_source") else {}))
        out["learn"].append(entry)
    quest_ranks(out, line, cap, rank, target, who)
    add_tools(out, line, who, led)
    if s < target:
        out.update(complete=False, reached=s, why=f"Polestar's guide stops at {s}")
    capped(out, cap, target)
    return out






def quest_ranks(out: dict, line: int, cap: int | None, rank: int, target: int, who: craftdata.Who) -> None:
    """The quest rank a route past its cap needs when the guide trains no rank there (Polestar's Cooking and
    First Aid guides stop training at Expert: Artisan is a quest)."""
    q = trainers.quest_rank(line, who.side)
    if not q or not isinstance(q["from"], int) or target <= q["from"] or any(t["max"] >= q["max"]
                                                                             for t in out["train"]):
        return
    if (cap is not None and cap < q["max"]) or (cap is None and rank <= q["from"]):
        out["train"].append({"rank": q["name"], "max": q["max"], "from": q["from"], "step": None, "copper": 0,
                             "known_cap": cap, "quest": {k: q[k] for k in ("quest", "npc", "needs_level", "rule",
                                                                          "label", "source_url")}})


def capped(out: dict, cap: int | None, target: int) -> None:
    """A route past the cap with no rank in our data to lift it stops at the cap: said, with where and why."""
    if cap is None or target <= cap:
        return
    lift = max((t["max"] for t in out["train"]), default=cap)
    if lift < target:
        out.update(complete=False, reached=min(out.get("reached") or lift, lift),
                   why=f"the skill cap is {lift} and no trainer rank or quest in our data lifts it past {lift}: "
                       f"the crafts past {lift} give no point until a rank is trained")


# --- selling what a craft makes ---------------------------------------------------

# The game's auction rule, from Forever's own client table AuctionHouse (build
# 1.60.1.71139 on wago.tools): DepositRate 5 and ConsignmentRate 5 at a faction
# house, 25 and 15 at the neutral one (Blackwater). The deposit is the made item's
# vendor sell price times the stack, times the listing's hours over 2, times the
# rate, in percent (CMaNGOS mangos-classic AuctionHouseMgr::GetAuctionDeposit,
# MIN_AUCTION_TIME 2 h; Crafter's Journal Planner.lua AuctionCosts says the same).
# The cut is the rate's share of the sale. A deposit comes back with the sale and
# is lost when it doesn't sell: counted here as a cost of selling, as Crafter's
# Journal does, since nothing says how much sells.
AH_RATES = {"faction": {"deposit": 5, "cut": 5}, "neutral": {"deposit": 25, "cut": 15}}
LIST_HOURS = 24  # the longest listing (2, 8 or 24 h in this client), Crafter's Journal's default
# Crafter's Journal Earn.lua: list at most AH_SHARE 0.3 of the units already for
# sale, MAX_BATCH 10 at most, so a batch doesn't flood the market. The rest goes
# to a vendor at its sell price.
AH_SHARE, MAX_BATCH = 0.3, 10


def house_of(who: craftdata.Who) -> str | None:
    if who.auction_faction in ("Alliance", "Horde"):
        return "faction"
    return "neutral" if who.auction_faction == "Neutral" else None


def vendor_sell(item_id) -> int:
    """What a vendor pays for one (copper, Forever's ItemSparse SellPrice); 0 when the data has none."""
    return int((craftdata.reference().get("sell") or {}).get(str(item_id)) or 0)


def deposit(item_id, n: int = 1, house: str = "faction", hours: int = LIST_HOURS) -> int:
    return vendor_sell(item_id) * n * hours * AH_RATES[house]["deposit"] // (2 * 100)


def ah_room(item_id, who: craftdata.Who) -> int:
    """How many of an item to list: AH_SHARE of the units seen listed on the newest scan day, MAX_BATCH at
    most; 0 when nothing says how many are listed."""
    listed = craftdata.listed_of(item_id, who)
    return min(MAX_BATCH, int(AH_SHARE * listed)) if listed else 0


def sale_value(item_id, who: craftdata.Who) -> dict | None:
    """One made item sold on the character's auction house: the median of its daily prices
    (ahsource.market_value), less the house's cut and the deposit; None without a median, a house, or for an
    item that binds when picked up."""
    p = (who.prices or {}).get(item_id) or (who.prices or {}).get(str(item_id)) or {}
    house = house_of(who)
    if not p.get("median_copper") or house is None or int(item_id) in craftdata.reference()["_bop"]:
        return None
    med = int(p["median_copper"])
    dep = deposit(item_id, 1, house)
    return {"median_copper": med, "median_days": p.get("median_days"), "deposit_copper": dep,
            "cut_copper": med * AH_RATES[house]["cut"] // 100,
            "proceeds_copper": med - med * AH_RATES[house]["cut"] // 100 - dep, "ah_room": ah_room(item_id, who)}


def resale(item_id, who: craftdata.Who, n: float, already: float = 0) -> dict:
    """What n more of an item bring back when `already` were made before: the auction house's proceeds for
    the units its room still takes (when they beat the vendor), the vendor's price for the rest."""
    if not item_id or n <= 0:
        return {"copper": 0.0, "ah": 0.0, "vendor": max(0.0, n)}
    sale, vend = sale_value(item_id, who), vendor_sell(item_id)
    ah = 0.0
    if sale and sale["proceeds_copper"] > vend:
        ah = max(0.0, min(n, sale["ah_room"] - already))
    return {"copper": ah * (sale or {}).get("proceeds_copper", 0) + (n - ah) * vend, "ah": ah, "vendor": n - ah}


# --- the cheapest route ------------------------------------------------------------

# Crafter's Journal Planner.lua: a paid recipe is dropped and the route made again
# when it doesn't pay for itself (FEE_PASSES 4 at most); a stretch of fewer than
# SMOOTH_MIN 3 points goes to the recipe beside it when that costs at most
# SMOOTH_TOLERANCE 100 copper or SMOOTH_PCT 0.5% of the materials more
# (SMOOTH_PASSES 4), so the route doesn't zigzag.
FEE_PASSES = 4
# Crafter's Journal Planner.lua: when choosing, a craft's profit counts in full up
# to PROFIT_FULL_CRAFTS 5 crafts a point and is scaled down past it, each craft
# past it weighing CRAFT_COST 5 copper; else a recipe that sells at a profit wins
# a point at any chance, however close to grey (thousands of crafts for a point).
PROFIT_FULL_CRAFTS, CRAFT_COST = 5, 5
SMOOTH_MIN, SMOOTH_TOLERANCE, SMOOTH_PCT, SMOOTH_PASSES = 3, 100, 0.005, 4
_ACCESS = ("held", "vendor", "ah", "trainer", "skill")


@dataclass
class _Cand:
    spell: int
    r: dict
    from_skill: int  # the skill it can be learnt at (0: known)
    fee: int  # 0: known or a pattern held
    unit: int  # the reagents of one craft, at the cheaper of buying or making each
    makes: dict  # reagent item -> the spell that makes it cheaper than buying
    learn: dict | None  # recipe_state's selected path, when it is to learn
    ah: int = 0  # proceeds of one made item on the auction house (0: not sold there)
    room: int = 0  # how many the auction house takes
    vendor: int = 0  # a vendor's price for one
    guide_from: int | None = None  # Polestar's step: from there on (its recipe when our data has no learn skill)
    last_resort: bool = False  # a reagent or the learn price unpriced: only where no other recipe gives a point
    tc: float = 0  # one craft's cast time at the player's gold per hour
    cash: int | None = None  # the gold of one craft's reagents (unit less the time of in-between crafts)
    tool_costs: dict = field(default_factory=dict)  # tool key -> what getting it costs (tool_way), once a route

    def back(self, n: float, already: float) -> float:
        """What n more made items surely bring back: a vendor's price. The route credits no auction sale (the
        owner, 2026-12-06: a sale is not guaranteed; money_picks weighs it apart)."""
        return n * self.vendor


def _makers(line: int, who: craftdata.Who) -> dict[int, list[int]]:
    """Reagent item -> the recipes of this profession that make it and the character can use: known, or
    taught by a trainer."""
    out: dict[int, list[int]] = {}
    known = who.known.get(line) or set()
    for sp, r in (craftdata.reference().get("recipes") or {}).items():
        if r.get("p") == line and r.get("i") and (int(sp) in known or _trainer_recipe(int(sp))):
            out.setdefault(r["i"], []).append(int(sp))
    return out


def craft_s(spell) -> float:
    """A craft's time in seconds: its cast time from the client's SpellMisc / SpellCastTimes (craft-reference
    `c`), or its cooldown from SpellCooldowns (`cd`, a transmute's hour) when longer, since the next craft waits
    for it; 0 when the data has neither."""
    r = craftdata.recipe(spell) or {}
    return max(r.get("c") or 0, r.get("cd") or 0) / 1000


def cooldown(spell) -> dict:
    """A craft's own cooldown from the client's SpellCooldowns (craft-reference `cd`): {cooldown_h, cooldown}
    for a craft that has one (Mooncloth, a transmute), {} otherwise. It caps how many can be made: one per
    cooldown."""
    cd = (craftdata.recipe(spell) or {}).get("cd") or 0
    if cd < 3_600_000:  # under an hour: a global or short spell cooldown, not a craft limit
        return {}
    h = round(cd / 3_600_000, 1)
    h = int(h) if h == int(h) else h
    return {"cooldown_h": h, "cooldown": {"hours": h, "label": "client data", "table": "SpellCooldowns",
                                          "say": f"each craft starts a {h}-hour cooldown: one craft per {h} hours"}}


def tools_of(spell) -> list[tuple[str, list[int], str]]:
    """The tools a craft needs on it and doesn't use up (the client's SpellTotems, craft-reference `tc`/`ti`):
    [(key, the items that count as it, lowest first, its name)]. An Enchanting rod is a category: a Runed
    Truesilver Rod counts as a Runed Copper Rod too."""
    r = craftdata.recipe(spell) or {}
    tools = craftdata.reference().get("tools") or {}
    out = [(f"c{c}", list((tools.get(str(c)) or {}).get("items") or []), (tools.get(str(c)) or {}).get("name")
            or f"tool {c}") for c in r.get("tc") or ()]
    return out + [(f"i{i}", [i], craftdata.name(i)) for i in r.get("ti") or ()]


def tool_way(key: str, items: list[int], tool: str, line: int, who: craftdata.Who, skill: int | None = None) -> dict:
    """How the character gets one tool at `skill`: one it holds (any item that counts as it), else the cheapest
    of making one (a recipe of this profession learnt by then: its materials and the recipe's price) or buying
    one (a vendor, else the house's latest price). `copper` None: no way priced in our data."""
    out = {"key": key, "tool": tool}
    held = next((i for i in items if who.has(i)), None)
    if held:
        return {**out, "item_id": held, "name": craftdata.name(held), "via": "held", "copper": 0}
    makers = _makers(line, who)
    best = None
    for item in items:
        for sp, r in (craftdata.reference().get("recipes") or {}).items():
            if r.get("p") != line or r.get("i") != item:
                continue
            mats = 0
            for reagent, n in r.get("r") or []:
                g = _reagent_unit(reagent, who, makers)[2]
                if g is None:
                    mats = None
                    break
                mats += g * n
            fee = 0
            if not who.knows(line, int(sp)):
                path = recipe_state(line, int(sp), who, codex=False)["selected"]
                fee, at = path.get("copper"), path.get("skill")
                if not isinstance(at, int) or (skill is not None and at > skill):
                    continue  # not learnt by the time the tool is needed
            else:
                at = None
            if mats is not None and fee is not None and (best is None or mats + fee < best["copper"]):
                best = {"item_id": item, "name": craftdata.name(item), "via": "craft", "spell": int(sp),
                        "copper": mats + fee, "materials_copper": mats, "learn_copper": fee,
                        **({"learn_skill": at} if at else {})}
        buy = craftdata.unit_price(item, who)
        if buy and (best is None or buy["copper"] < best["copper"]):
            best = {"item_id": item, "name": craftdata.name(item), "via": buy["from"], "copper": buy["copper"]}
    return {**out, **(best or {"item_id": items[0] if items else None, "via": None, "copper": None,
                               "why": "no recipe, vendor or auction price for it in our data"})}


def add_tools(out: dict, line: int, who: craftdata.Who, led: Ledger) -> None:
    """The tools the route's crafts need (`out["tools"]`, by the step that first needs one), each booked once:
    a tool made on the way books its materials in the ledger and its recipe in `learn`; a bought one books
    the item. A tool the route already crafts as a step (Polestar crafts its rods) is not booked twice."""
    crafted: dict[int, int] = {}  # spell -> the skill the route first crafts it at
    for s in out["steps"]:
        crafted.setdefault(s["spell"], s["from"])
    seen: set[str] = set()
    out["tools"] = []
    for s in out["steps"]:
        cd = cooldown(s["spell"])
        if cd and s.get("crafts"):  # one craft per cooldown: the step takes that long whatever the materials
            s["cooldown_h"] = cd["cooldown_h"]
            s["days_at_least"] = round((s["crafts"] - 1) * cd["cooldown_h"] / 24, 1)
            out["cooldown_days"] = max(out.get("cooldown_days") or 0, s["days_at_least"])
        for key, items, tool in tools_of(s["spell"]):
            if key in seen:
                continue
            seen.add(key)
            w = {**tool_way(key, items, tool, line, who, s["from"]), "for": s["name"], "from_skill": s["from"]}
            if crafted.get(w.get("spell"), 999) <= s["from"]:
                w.update(via="route", copper=0, materials_copper=0, learn_copper=0)
            elif w["via"] == "craft":
                w["also"] = _book_recipe(w["spell"], 1, led)
                if w["learn_copper"]:
                    out["learn"].append({"spell": w["spell"], "name": (craftdata.recipe(w["spell"]) or {}).get("name"),
                                         "step": s.get("step"), "known": False, "skill": w.get("learn_skill"),
                                         "copper": w["learn_copper"], "for_tool": tool})
            elif w["via"] in ("vendor", "ah"):
                led.add(w["item_id"], 1)
            out["tools"].append(w)


FARM_RULE = "econ.cloth_by_mob_level"


def farm_source(item_name: str | None) -> dict | None:
    """Where a material drops, from the knowledge base's rule (cloth by the level and kind of the creatures
    that drop it): {from, rule, label, source_url}; None for a material the rule doesn't name. The price
    says what it costs; this says where to farm it instead."""
    if not item_name:
        return None
    r = kbrules.static_rule(FARM_RULE) or {}
    row = next((x for x in r.get("value") or [] if isinstance(x, dict) and x.get("cloth") == item_name), None)
    if not row:
        return None
    lo, hi = (row.get("mob_level") or [None, None])[:2]
    kind = {"demon": "demons"}.get(row.get("mob_type"), "humanoids")
    return {"from": f"{kind} of level {lo} to {hi}", "rule": FARM_RULE, "label": r.get("label"),
            "scope": r.get("scope"), "source_url": r.get("source_url")}


def time_copper(spell, who: craftdata.Who) -> float:
    """What one craft's cast time is worth at the player's income per online hour (0: no measured rate)."""
    return craft_s(spell) * (who.gold_per_hour or 0) / 3600


def _reagent_unit(item: int, who: craftdata.Who, makers: dict) -> tuple[int | None, int | None, int | None]:
    """(cost of one, the spell that makes it when making is cheaper, the gold it takes): making counts its cast
    time in the cost, not in the gold. A maker with its own cooldown (Mooncloth: one per 95 h) makes one per
    cooldown, never a route's worth: used only for an item nobody sells, and the craft that needs it is then a
    last resort (_candidates)."""
    buy = (craftdata.unit_price(item, who) or {}).get("copper")
    best, via, cash = buy, None, buy
    for sp in makers.get(item, ()):
        if buy is not None and cooldown(sp):
            continue
        r = craftdata.recipe(sp) or {}
        costs = [(craftdata.unit_price(i, who) or {}).get("copper") for i, _n in r.get("r") or []]
        if not costs or None in costs:
            continue
        gold = sum(c * n for c, (_i, n) in zip(costs, r["r"], strict=True))
        made = math.ceil((gold + time_copper(sp, who)) / (r.get("n") or 1))
        if best is None or made < best:
            best, via, cash = made, sp, math.ceil(gold / (r.get("n") or 1))
    return best, via, cash


def _candidates(line: int, rank: int, who: craftdata.Who) -> list[_Cand]:
    out = []
    makers = _makers(line, who)
    tool_ways: dict[tuple[str, int], dict] = {}
    for sp, r in (craftdata.reference().get("recipes") or {}).items():
        if r.get("p") != line or r["g"] <= rank or not r.get("r"):
            continue
        spell = int(sp)
        learn = None
        if who.knows(line, spell):
            frm, fee = 0, 0
        else:
            path = recipe_state(line, spell, who, codex=False)["selected"]
            if path.get("kind") not in _ACCESS or not isinstance(path.get("skill"), int) or path.get("copper") is None:
                continue  # no way to learn it with gold in our data (a drop, Merchant's Favor, unknown)
            frm, fee, learn = path["skill"], int(path["copper"]), path
        unit, cash, makes = 0, 0, {}
        for item, n in r["r"]:
            c, via, g = _reagent_unit(item, who, makers)
            if c is None:
                unit = None
                break
            unit, cash = unit + c * n, cash + g * n
            if via:
                makes[item] = via
        if unit is not None:
            sale = sale_value(r["i"], who) if r.get("i") else None
            tools = {}
            at = max(rank, frm)
            for k, items, t in tools_of(spell):
                if (k, at) not in tool_ways:
                    tool_ways[k, at] = tool_way(k, items, t, line, who, at)
                tools[k] = tool_ways[k, at]
            out.append(_Cand(spell, r, frm, fee, unit, makes, learn, ah=(sale or {}).get("proceeds_copper", 0),
                             room=(sale or {}).get("ah_room", 0), vendor=vendor_sell(r["i"]) if r.get("i") else 0,
                             tc=time_copper(spell, who), cash=cash,
                             tool_costs={k: w["copper"] or 0 for k, w in tools.items()},
                             # A tool with no price, or a cooldown on the craft or on a reagent it makes on the
                             # way (one Mooncloth per 95 h: a skill-up at that pace takes months), only where no
                             # other recipe gives the point.
                             last_resort=any(w["copper"] is None for w in tools.values()) or bool(cooldown(spell))
                             or any(cooldown(sp) for sp in makes.values())))
    return out


def _point_cost(c: _Cand, s: int, who: craftdata.Who, made: float) -> tuple[float, float] | None:
    """(cost of one point at skill s with this recipe, the crafts it takes) with GREEN_RISK, net of what the
    crafts bring back; None when it gives no point."""
    p = chance(s, c.r["y"], c.r["g"])
    if p <= 0 or c.from_skill > s:
        return None
    n = 1 / p
    out_n = c.r.get("n") or 1
    net = n * c.unit - c.back(n * out_n, made * out_n)
    if net < 0 and n > PROFIT_FULL_CRAFTS:
        net = net * PROFIT_FULL_CRAFTS / n + CRAFT_COST * (n - PROFIT_FULL_CRAFTS)
    # The time the crafts take, at the player's gold per hour; bad luck on a yellow or green point: the extra
    # crafts it may take, at their materials and time.
    return net + n * c.tc + GREEN_RISK * math.sqrt(1 - p) / p * (max(0, c.unit) + c.tc), n


def _evaluate(assign: list[_Cand], rank: int, who: craftdata.Who) -> float:
    made: dict[int, float] = {}
    total = 0.0
    for k, c in enumerate(assign):
        pc = _point_cost(c, rank + k, who, made.get(c.spell, 0))
        if pc is None:
            return math.inf
        total += pc[0]
        made[c.spell] = made.get(c.spell, 0) + pc[1]
    tools = {k: v for c in assign for k, v in c.tool_costs.items()}
    return total + sum(c.fee for c in {c.spell: c for c in assign}.values()) + sum(tools.values())


def _unsure(assign: list[_Cand]) -> int:
    """The points made with a last-resort recipe (a reagent or its learn price unpriced): _evaluate counts what
    isn't priced as 0, so two routes compare on these first."""
    return sum(1 for c in assign if c.last_resort)


def _greedy(cands: list[_Cand], rank: int, target: int, who: craftdata.Who, banned: set) -> list[_Cand] | None:
    made: dict[int, float] = {}
    out = []
    for s in range(rank, target):
        best = None
        for c in sorted(cands, key=lambda c: c.last_resort):
            if c.spell in banned or (c.guide_from is not None and s < c.guide_from) or (c.last_resort and best):
                continue
            pc = _point_cost(c, s, who, made.get(c.spell, 0))
            if pc is not None and (best is None or pc[0] < best[1]):
                best = (c, pc[0], pc[1])
        if best is None:
            return None
        out.append(best[0])
        made[best[0].spell] = made.get(best[0].spell, 0) + best[2]
    return out


def _smooth(assign: list[_Cand], rank: int, who: craftdata.Who) -> list[_Cand]:
    for _ in range(SMOOTH_PASSES):
        runs, k = [], 0
        while k < len(assign):
            j = k
            while j < len(assign) and assign[j].spell == assign[k].spell:
                j += 1
            runs.append((k, j))
            k = j
        base = _evaluate(assign, rank, who)
        mats = sum(c.unit for c in assign)
        changed = False
        for i, (a, b) in enumerate(runs):
            if b - a >= SMOOTH_MIN or len(runs) == 1:
                continue
            for nb in (runs[i - 1] if i else None, runs[i + 1] if i + 1 < len(runs) else None):
                if nb is None:
                    continue
                trial = assign[:a] + [assign[nb[0]]] * (b - a) + assign[b:]
                if _unsure(trial) <= _unsure(assign) and \
                        _evaluate(trial, rank, who) - base <= max(SMOOTH_TOLERANCE, SMOOTH_PCT * mats):
                    assign, changed = trial, True
                    break
            if changed:
                break
        if not changed:
            return assign
    return assign


def cheapest_route(line: int, rank: int, target: int, who: craftdata.Who, led: Ledger | None = None) -> dict:
    """The route that costs the least, counting only what is sure: at each point the recipe with the lowest
    expected cost per point (its reagents over the chance of a point, with GREEN_RISK, and its crafting time,
    less a vendor's price for what it makes), among the recipes the character knows or can learn with gold
    (trainer, a pattern from a vendor or the auction house). When its worst cash point is more than the purse,
    the cheapest route that fits (`cash_fit`), else this one with `cash_short_copper`. Polestar's guide gives
    the trainer ranks and the fallback: without prices, a recipe list or a priced recipe for every point, the
    answer is Polestar's route."""
    led = led or Ledger(who)
    base_led = Ledger(who)
    base = route(line, rank, target, who, base_led)
    if target <= rank or not who.prices or who.known.get(line) is None:
        return {**route(line, rank, target, who, led), "chosen_by": "guide"}
    cands = _candidates(line, rank, who)
    # Polestar's own crafts our data has no learn skill for (a trainer recipe, a pattern nobody lists today):
    # each from the guide's step on, at its price; one with a reagent or learn price unpriced only where no
    # other recipe gives a point, what is unpriced said in the materials.
    have = {c.spell for c in cands}
    makers = _makers(line, who)
    for st in base["steps"]:
        r = craftdata.recipe(st["spell"]) or {}
        if st["spell"] in have or not r.get("r"):
            continue
        # Each reagent at the cheaper of buying and making it (a bolt from its cloth), as _candidates does: bought
        # bolts nobody prices made Runecloth Cuffs a last resort and bought what the cloth makes.
        ways = [_reagent_unit(i, who, makers) for i, _n in r["r"]]
        prices = [w[0] for w in ways]
        makes = {i: w[1] for (i, _n), w in zip(r["r"], ways, strict=True) if w[1]}
        unit = sum((c or 0) * n for c, (_i, n) in zip(prices, r["r"], strict=True))
        pat = next((_pattern_entry(p, who) for p in craftdata.reference()["_teaches"].get(st["spell"], [])), None)
        fee = 0 if who.knows(line, st["spell"]) else int((pat or _trainer_recipe(st["spell"])).get("copper") or 0)
        learn = None if who.knows(line, st["spell"]) else (pat or {**_trainer_recipe(st["spell"]), "kind": "trainer"})
        cands.append(_Cand(st["spell"], r, 0, fee, unit, makes, learn, vendor=vendor_sell(r.get("i") or 0),
                           guide_from=st["from"], tc=time_copper(st["spell"], who),
                           # An unpriced reagent makes it a last resort; an unknown pattern price doesn't: Polestar's
                           # route takes it from this step, and the price is said unknown (_learn_cost). Kept back,
                           # the route crafted the recipe before it to grey instead (Runecloth Cuffs to 295 at
                           # 30 crafts a point, beside Runecloth Shoulders from 280).
                           last_resort=None in prices))
        have.add(st["spell"])
    banned: set[int] = set()
    assign = _greedy(cands, rank, target, who, banned)
    if assign is None:
        return {**route(line, rank, target, who, led), "chosen_by": "guide",
                "why_guide": "no priced recipe for every point"}
    # Drop a paid recipe that doesn't pay for itself, one at a time. A trial that leans on more points of a
    # recipe with an unpriced reagent isn't cheaper, only less counted (its unpriced reagents count 0): banning
    # Runecloth Gloves for the Ironweb Spider Silk cuffs left the belt crafted to grey, 145 crafts for 36 points.
    for _ in range(FEE_PASSES):
        total = (_unsure(assign), _evaluate(assign, rank, who))
        best = None
        for sp in {c.spell for c in assign if c.fee or c.tool_costs}:
            trial = _greedy(cands, rank, target, who, banned | {sp})
            if trial is not None and (t := (_unsure(trial), _evaluate(trial, rank, who))) < total and (
                    best is None or t < best[1]):
                best = (sp, t, trial)
        if best is None:
            break
        banned.add(best[0])
        assign = best[2]
    assign = _smooth(assign, rank, who)
    out = _build(assign, line, rank, target, who, Ledger(who), base)
    if who.money is not None and out["cash_peak_copper"] > who.money:
        fit = _fit_cash(cands, assign, line, rank, target, who, banned, base)
        if fit:
            assign, dropped = fit
            out = _build(assign, line, rank, target, who, Ledger(who), base)
            out["cash_fit"] = dropped
        else:
            out["cash_short_copper"] = out["cash_peak_copper"] - who.money
    # The house's depth: what a route buys beyond the units the newest scan listed has no price (5c for the one
    # stack listed is not the price of a thousand). Polestar's route stays unless the cheapest needs no more of
    # that: Wizardweave Robes for 255-292 took 3490 Runecloth against 1566 listed, Polestar's steps 3220.
    trial = Ledger(who)
    _build(assign, line, rank, target, who, trial, base)
    mine, theirs = _beyond(trial), _beyond(base_led)
    if mine["copper"] > theirs["copper"]:
        guide_rt = route(line, rank, target, who, led)
        return {**guide_rt, "chosen_by": "guide", "why_guide": (
            f"the cheapest by price needs {_short_text(mine)} past the house's listings, Polestar's "
            f"{_short_text(theirs) or 'none'}"),
            "beyond_listed": theirs["units"], "cheapest_beyond_listed": mine["units"]}
    final = _build(assign, line, rank, target, who, led, base)
    _payoffs(final, cands, assign, rank, target, who, banned)
    return {**final, **({"beyond_listed": mine["units"]} if mine["units"] else {}),
            **({"guide_beyond_listed": theirs["units"]} if theirs["units"] else {}),
            **{k: out[k] for k in ("cash_fit", "cash_short_copper") if k in out}}


def _beyond(led: Ledger) -> dict:
    """What a route's ledger buys past the house's listed units: {units: {name: n}, copper: their worth at the
    listed price}."""
    rows = [r for r in led.rows() if r.get("beyond_listed")]
    return {"units": {r["name"]: r["beyond_listed"] for r in rows},
            "copper": sum(r["beyond_listed"] * (r.get("unit_copper") or 0) for r in rows)}


def _short_text(b: dict) -> str:
    return ", ".join(f"{n} {name}" for name, n in b["units"].items())


def _crafts_of(assign: list[_Cand], rank: int, spell: int) -> int:
    """The crafts a route makes of one recipe over the points it holds (crafts_to_buy per run)."""
    n, k = 0, 0
    while k < len(assign):
        j = k
        while j < len(assign) and assign[j].spell == assign[k].spell:
            j += 1
        if assign[k].spell == spell:
            r = assign[k].r
            n += crafts_to_buy(rank + k, rank + j, r["y"], r["g"]) or 0
        k = j
    return n


def _payoffs(rt: dict, cands: list[_Cand], assign: list[_Cand], rank: int, target: int, who: craftdata.Who,
             banned: set) -> None:
    """What each bought recipe saves over its skill window, against the cheapest route without it (both at
    _evaluate's expected cost: materials, cast time and bad luck, net of vendor value, every fee counted).
    A recipe on the route gets `pays_off`: the saving before its price over the crafts it makes, and the crafts
    its price takes to pay back. A recipe dropped because its price beat its saving goes to `runner_up` with
    `pays_off_below_copper`, the price under which it would be picked. Only recipes bought with gold."""
    with_total = _evaluate(assign, rank, who)
    picked = {c.spell: c for c in assign if c.learn and c.fee}
    for e in rt["learn"]:
        c = picked.get(e["spell"])
        trial = _greedy(cands, rank, target, who, banned | {e["spell"]}) if c else None
        if not trial:
            continue
        without = _evaluate(_smooth(trial, rank, who), rank, who)
        saving = without - (with_total - c.fee)
        n = _crafts_of(assign, rank, c.spell)
        if saving <= 0 or not n:
            continue
        per = saving / n
        e["pays_off"] = {"price_copper": c.fee, "saving_before_price_copper": round(saving), "crafts": n,
                         "saving_per_craft_copper": round(per), "break_even_crafts": math.ceil(c.fee / per),
                         "formula": f"route without it {round(without)} - (route with it {round(with_total)} - "
                                    f"price {c.fee}) = {round(saving)} copper saved over {n} crafts; "
                                    f"{c.fee} / {round(per)} a craft = {math.ceil(c.fee / per)} crafts to pay back"}
    runners = []
    by_spell = {c.spell: c for c in cands}
    for sp in sorted(banned):
        c = by_spell.get(sp)
        if c is None or not c.learn or not c.fee:
            continue
        trial = _greedy(cands, rank, target, who, banned - {sp})
        if not trial or sp not in {t.spell for t in trial}:
            continue
        trial = _smooth(trial, rank, who)
        alt = _evaluate(trial, rank, who)
        saving = with_total - (alt - c.fee)
        n = _crafts_of(trial, rank, sp)
        if saving <= 0 or not n:
            continue
        runners.append({"spell": sp, "name": c.r.get("name"), "kind": c.learn.get("kind"), "price_copper": c.fee,
                        **{k: c.learn[k] for k in ("pattern_item_id", "pattern", "seen_day", "days_ago",
                                                     "on_sale_now", "listed", "thin_market") if k in c.learn},
                        "crafts": n, "saving_before_price_copper": round(saving),
                        "pays_off_below_copper": round(saving),
                        "formula": f"route without it {round(with_total)} - (route with it {round(alt)} - price "
                                   f"{c.fee}) = {round(saving)} copper saved over {n} crafts: it pays at a price "
                                   f"below {round(saving)}"})
    if runners:
        rt["runner_up"] = sorted(runners, key=lambda x: x["price_copper"] - x["pays_off_below_copper"])


def _fit_cash(cands, assign, line, rank, target, who: craftdata.Who, banned: set, base: dict):
    """A route whose worst cash point fits the purse: drop the recipe whose loss lowers that point most, again
    while it doesn't fit; the cheapest that fits, with what was dropped. None when no route fits."""
    cur, out_banned, dropped = assign, set(banned), []
    peak = _build(cur, line, rank, target, who, Ledger(who), base)["cash_peak_copper"]
    while True:
        best = None
        for sp in {c.spell for c in cur} - out_banned:
            trial = _greedy(cands, rank, target, who, out_banned | {sp})
            if trial is None:
                continue
            trial = _smooth(trial, rank, who)
            built = _build(trial, line, rank, target, who, Ledger(who), base)
            key = (built["cash_peak_copper"] > who.money, built["cash_peak_copper"] if built["cash_peak_copper"]
                   > who.money else _evaluate(trial, rank, who))
            if best is None or key < best[0]:
                best = (key, sp, trial, built["cash_peak_copper"])
        if best is None or best[3] >= peak:
            return None
        out_banned.add(best[1])
        dropped.append({"spell": best[1], "name": (craftdata.recipe(best[1]) or {}).get("name"),
                        "cash_peak_copper": peak})
        cur, peak = best[2], best[3]
        if peak <= who.money:
            return cur, {"dropped": dropped, "cash_peak_copper": peak, "money_copper": who.money,
                         "extra_cost_copper": round(_evaluate(cur, rank, who) - _evaluate(assign, rank, who))}


def _build(assign: list[_Cand], line: int, rank: int, target: int, who: craftdata.Who, led: Ledger, base: dict) -> dict:
    """The route's answer from one recipe per point: steps with counts, vendor value and what the auction
    house could pay (information only), the recipes to learn, the trainer ranks, the cash it needs."""
    guide_steps = {s["spell"]: s["step"] for s in base["steps"]}
    out = {"profession": craftdata.NAMES.get(line), "from": rank, "to": target, "guide": base.get("guide"),
           "steps": [], "learn": [], "train": base["train"], "complete": True, "chosen_by": "cost"}
    made_items: dict[int, float] = {}
    k = 0
    while k < len(assign):
        c = assign[k]
        j = k
        while j < len(assign) and assign[j].spell == c.spell:
            j += 1
        a, b = rank + k, rank + j
        y, g = c.r["y"], c.r["g"]
        n = crafts_to_buy(a, b, y, g)
        extra = _book_recipe(c.spell, n, led, c.makes)
        item, per = c.r.get("i"), c.r.get("n") or 1
        could = resale(item, who, n * per, made_items.get(item, 0))
        if item:
            made_items[item] = made_items.get(item, 0) + n * per
            # What the step makes feeds the later steps that take it (the 13 Bolts of Runecloth of a 205-214 bolt
            # step go into the Runecloth Belts after it), as route() does: they were bought or made again.
            led.produce(item, n * per)
        out["steps"].append({"step": guide_steps.get(c.spell), "title": None, "spell": c.spell, "item_id": item,
                             "name": c.r.get("name") or craftdata.name(item), "from": a, "to": b, "crafts": n,
                             "crafts_expected": round(crafts_between(a, b, y, g), 1), "yellow": y, "grey": g,
                             "known": who.knows(line, c.spell),
                             "also": [{**x, "name": craftdata.name(x["item"])} for x in extra], "note": None,
                             "materials_copper": (c.unit if c.cash is None else c.cash) * n,
                             "vendor_copper": vendor_sell(item) * n * per if item else 0,
                             # Information, not in the total: what the auction house could pay for the ones it
                             # takes (sale_value's rule), the vendor for the rest.
                             "ah_could_copper": round(could["copper"]) if could["ah"] else None,
                             "ah_could_take": math.floor(could["ah"])})
        k = j
    for c in {c.spell: c for c in assign if c.learn}.values():
        e = {"spell": c.spell, "name": c.r.get("name"), "step": guide_steps.get(c.spell), "known": False,
             "skill": c.from_skill if c.guide_from is None else c.learn.get("skill"),
             "copper": c.fee if c.guide_from is None else c.learn.get("copper"), "kind": c.learn.get("kind")}
        if c.learn.get("pattern_item_id"):
            e.update(pattern_item_id=c.learn["pattern_item_id"], pattern=c.learn.get("pattern"),
                     held=c.learn.get("kind") == "held",
                     **{k: c.learn[k] for k in ("seen_day", "days_ago", "on_sale_now", "listed", "thin_market")
                        if k in c.learn},
                     **_vendor_of(c.learn, who))
        else:
            e.update(trainer=True, **({"copper_source": c.learn["copper_source"]}
                                      if c.learn.get("copper_source") else {}))
        out["learn"].append(e)
    add_tools(out, line, who, led)
    capped(out, who.caps.get(line), target)
    out["vendor_copper"] = sum(s["vendor_copper"] for s in out["steps"])
    out.update(cash_needed(out))
    return out


# --- money picks: crafts to sell -----------------------------------------------------

def sale_evidence(item, who: craftdata.Who) -> dict | None:
    """That the item does sell, from what was recorded, never a guessed demand: the character's own sales in
    ForeverDB's mail ledger, or scan-day pairs where some of its listings left the house (sold or expired).
    None without either."""
    out: dict = {}
    s = (who.sales or {}).get(int(item)) or {}
    if s.get("sales"):
        out.update(ledger_sales=s["sales"], **({"ledger_copper": s["copper"]} if s.get("copper") else {}))
    p = (who.prices or {}).get(item) or (who.prices or {}).get(str(item)) or {}
    if p.get("gone_any"):
        out.update(listings_gone_pairs=p["gone_any"], scan_pairs=p.get("gone_pairs"))
    if not out:
        return None
    words = []
    if out.get("ledger_sales"):
        words.append(f"you sold {out['ledger_sales']} (ForeverDB's mail ledger)")
    if out.get("listings_gone_pairs"):
        words.append(f"listings left the house on {out['listings_gone_pairs']} of {out['scan_pairs']} scan-day "
                     "pairs")
    out["say"] = "; ".join(words)
    return out


def cooldown_crafts(spell, item, who: craftdata.Who, takes: float | None) -> dict | None:
    """A cooldown craft's crafts a day: one per cooldown when the item is seen to sell (sale_evidence), whatever
    the median of what leaves the house says (0 when listings rose on most days: Mooncloth); at most what the
    house takes when that is more than 0 and less. None: not a cooldown craft, or no evidence of a sale."""
    cd = cooldown(spell)
    ev = sale_evidence(item, who) if cd else None
    if not cd or not ev:
        return None
    per_cd = 24 / cd["cooldown_h"]
    capped = bool(takes) and takes < per_cd
    return {"crafts_per_day": round(takes if capped else per_cd, 3), "cooldown_h": cd["cooldown_h"],
            "evidence": ev, "basis": "what the house takes a day" if capped else "one craft per cooldown"}


def money_picks(line: int, rank: int, who: craftdata.Who) -> dict:
    """The crafts that make gold on the auction house now: recipes known, or learnable at this skill with gold
    (the pattern's price counted). A craft sells at its median less the cut and the deposit (sale_value), at
    most what leaves the house a day (ahsource.gone_per_day: sold or expired, so an upper bound) and the
    auction cap (ah_room), and as many as the purse buys materials for; a cooldown craft seen to sell, one per
    cooldown (cooldown_crafts). Ranked by gold a day, every one (no cut here: the answer cuts its own lists
    last). `cash_up_front_copper`: what is out before the first sale (the recipe, a day's materials, the
    deposits)."""
    makers = _makers(line, who)
    picks, sparse, unpriced, no_demand = [], 0, 0, 0
    for sp, r in (craftdata.reference().get("recipes") or {}).items():
        item = r.get("i")
        if r.get("p") != line or not item or not r.get("r") or int(item) in craftdata.reference()["_bop"]:
            continue
        spell, fee, learn = int(sp), 0, None
        if not who.knows(line, spell):
            path = recipe_state(line, spell, who, codex=False)["selected"]
            if (path.get("kind") not in _ACCESS or not isinstance(path.get("skill"), int) or path["skill"] > rank
                    or path.get("copper") is None):
                continue
            fee, learn = int(path["copper"]), path
        sale = sale_value(item, who)
        cash = 0
        for reagent, n in r["r"]:
            _c, _via, g = _reagent_unit(reagent, who, makers)
            if g is None:
                cash = None
                break
            cash += g * n
        if sale is None or cash is None:
            unpriced += 1
            continue
        per = r.get("n") or 1
        profit = per * sale["proceeds_copper"] - cash
        if profit <= 0:
            continue
        p = (who.prices or {}).get(item) or (who.prices or {}).get(str(item)) or {}
        cd = cooldown(spell)
        cdc = cooldown_crafts(spell, item, who, min(p["gone_per_day"], sale["ah_room"]) / per
                              if p.get("gone_per_day") is not None else None)
        if cdc:
            crafts = cdc["crafts_per_day"]
        elif not p.get("gone_pairs") or p.get("gone_per_day") is None:  # no two scans a day apart: no evidence
            sparse += 1
            continue
        else:
            crafts = math.floor(min(p["gone_per_day"], sale["ah_room"]) / per)
            if cd:  # one craft per cooldown (Mooncloth: 95 h), whatever the house would take
                crafts = min(crafts, round(24 / cd["cooldown_h"], 2))
        if who.money is not None and cash and crafts > (who.money - fee) / cash:
            crafts = max(0, (who.money - fee) // cash)
        if crafts <= 0:
            no_demand += 1
            continue
        secs = craft_s(spell)
        day = round(crafts * profit)
        if day <= 0:
            continue
        batch = max(1, math.ceil(crafts))  # a day's crafts, at least the one that starts it
        picks.append({"spell": spell, "name": r.get("name") or craftdata.name(item), "item_id": item,
                      "known": learn is None,
                      **({"learn": {"copper": fee, "kind": learn.get("kind"), "pattern": learn.get("pattern"),
                                    **_vendor_of(learn, who)},
                          "pays_back_days": round(fee / day, 1)} if learn else {}),
                      "profit_per_craft_copper": profit, "materials_copper": cash,
                      "median_copper": sale["median_copper"], "median_days": sale.get("median_days"),
                      "proceeds_copper": per * sale["proceeds_copper"], "gone_per_day": p.get("gone_per_day"),
                      "gone_pairs": p.get("gone_pairs"), "gone_days": p.get("gone_days"),
                      "demand_from": (f"one per cooldown: {cdc['evidence']['say']}" if cdc
                                      else f"from {p.get('gone_days')} days of scans"),
                      "ah_can_take": sale["ah_room"], "crafts_per_day": crafts,
                      **({"cooldown_h": cd["cooldown_h"]} if cd else {}),
                      "gold_per_day_copper": day,
                      "cash_up_front_copper": fee + batch * (cash + per * sale.get("deposit_copper", 0)),
                      "gold_per_craft_hour_copper": round(profit * 3600 / secs) if secs else None})
    picks.sort(key=lambda x: -x["gold_per_day_copper"])
    return {"picks": picks, "dropped_sparse": sparse, "dropped_unpriced": unpriced, "dropped_no_demand": no_demand}


def _vendor_of(learn: dict, who: craftdata.Who) -> dict:
    """The vendor who sells a pattern a pick or route learns from a vendor: {vendor, npc_id, zone, x, y,
    seen}, Polestar's recordings on Forever first (travel.pattern_vendors); {} for another way."""
    item = learn.get("pattern_item_id")
    if learn.get("kind") != "vendor" or not item:
        return {}
    sellers = sorted(travel.pattern_vendors(item, who.side, who.flight_nodes, who.flight_times),
                     key=lambda v: v.get("seen") != travel.RECORDED)
    if not sellers:
        return {"vendor": "no vendor for it in the travel data"}
    v = sellers[0]
    return {"vendor": v["npc"], "npc_id": v["npc_id"], "zone": v.get("zone"), "x": v.get("x"), "y": v.get("y"),
            "seen": v.get("seen"), **({"needs": v["needs"]} if v.get("needs") else {}),
            **({"other_vendors": len(sellers) - 1} if len(sellers) > 1 else {})}


def route_seconds(rt: dict) -> float:
    """The cast time of every craft on a route, the in-between ones (bolts) included, seconds."""
    return sum(s["crafts"] * craft_s(s["spell"]) + sum(a["count"] * craft_s(a["spell"]) for a in s.get("also") or ())
               for s in rt["steps"])


def cash_needed(rt: dict) -> dict:
    """Gold for the first step and the most out at once, if each step's makes go to a vendor before the next
    step: materials priced as bought (what is held lowers it), a recipe when its first step starts, a trainer
    rank when a step reaches its skill."""
    fees = {e["spell"]: e.get("copper") or 0 for e in rt["learn"] if not e.get("held")}
    ranks = sorted(rt["train"], key=lambda t: t["from"])
    spent = back = peak = 0
    first = None
    for s in rt["steps"]:
        while ranks and ranks[0]["from"] < s["to"]:
            spent += ranks.pop(0).get("copper") or 0
        spent += fees.pop(s["spell"], 0) + s.get("materials_copper", 0)
        peak = max(peak, spent - back)
        first = spent if first is None else first
        back += s.get("vendor_copper", 0)
    return {"cash_first_step_copper": first or 0, "cash_peak_copper": peak}


def _pattern_entry(item: int, who: craftdata.Who) -> dict:
    """A pattern to get: held, else Polestar's vendor price, else today's cheapest auction listing."""
    pv = (craftdata.reference().get("pattern_vendor") or {}).get(str(item)) or {}
    skill = pv.get("skill") or ((craftdata.reference().get("patterns") or {}).get(str(item)) or [None, None])[1]
    out = {"pattern_item_id": item, "pattern": craftdata.name(item), "held": who.has(item), "copper": pv.get("copper"),
           "skill": skill, "kind": "vendor" if pv.get("copper") is not None else None}
    ah = ah_pattern(item, who)
    if out["copper"] is None and ah:
        out.update(kind="ah", **ah)
    if out["held"]:
        out["kind"] = "held"
    return {**out, **_vendor_of(out, who)}


def ah_pattern(item: int, who: craftdata.Who) -> dict | None:
    """A pattern's auction house price: today's listing (ahsource.on_sale) when it is on sale now, else its
    newest price in the character's own scans at any age (ahsource.latest), with the day it was seen. A pattern
    only seen in an older scan was once left "source unknown" (a Tailoring answer, Dec 2026: Pattern: Wizardweave
    Turban at 54g and six more were in a scan two days old, out of the on-sale window, so the route never
    weighed them). `thin_market`: the newest scan listed one or didn't count them, so the next buyer may find
    none. None for a pattern that binds when picked up or was never seen."""
    item = int(item)
    if item in craftdata.reference()["_bop"]:
        return None
    now = who.listings.get(item) or {}
    old = craftdata.ah_price(item, who) or {}
    src = now if now.get("price_copper") else old
    if not src.get("price_copper"):
        return None
    listed = now.get("listed") if now.get("price_copper") else (
        old.get("listed") if old.get("listed_day") in (None, src.get("seen_day")) else None)
    out = {"copper": int(src["price_copper"]), "seen_day": src.get("seen_day"),
           "days_ago": now.get("seen_days_ago") if now.get("price_copper") else old.get("days_ago"),
           "on_sale_now": bool(now.get("price_copper")), "listed": listed}
    if listed is None or listed <= 1:
        out["thin_market"] = (f"thin market: the scan of {src.get('seen_day')} listed one, so it may be gone"
                              if listed == 1 else f"the scan of {src.get('seen_day')} didn't count the listings")
    return out


def gold_words(copper: int, who: craftdata.Who) -> str:
    """'~12g 40s of your 29g 69s; riding at 40 still needs 70g 30s'."""
    t = f"~{price_text(copper)}"
    if who.money is not None:
        t += f" of your {price_text(who.money)}"
        if copper > who.money:
            t += f" ({price_text(copper - who.money)} short)"
    g = who.goal or {}
    if g.get("left_copper"):
        t += f"; riding at {g.get('level')} still needs {price_text(g['left_copper'])}"
    return t


def price_caveats(learn: list[dict], train: list[dict], extra: list[dict] = ()) -> list[str]:
    """What a total that sums these prices must say about them: trainer recipe prices ForeverDB has only from
    Classic (copper_source label k), and pinned rank prices the client build moved past (price_note)."""
    k = [e for e in [*learn, *extra] if not e.get("held") and e.get("copper") is not None
         and (e.get("copper_source") or {}).get("label") == "k"]
    out = [f"includes {len(k)} trainer price{'s' if len(k) > 1 else ''} from Classic data, may differ in Forever"] \
        if k else []
    out += [f"rank prices {n}" for n in sorted({t["price_note"] for t in train
                                                 if t.get("copper") is not None and t.get("price_note")})]
    return out


def caveat_words(caveats: list[str]) -> str:
    return f" ({'; '.join(caveats)})" if caveats else ""


def _learn_cost(entries: list[dict]) -> tuple[int, list[str]]:
    cost, unknown = 0, []
    for e in entries:
        if e.get("held"):
            continue
        if e.get("copper") is not None:
            cost += e["copper"]
        else:
            unknown.append(e.get("pattern") or e.get("name") or str(e["spell"]))
    return cost, unknown


# --- one crafted item ------------------------------------------------------------


def recipe_state(line: int, spell: int, who: craftdata.Who, codex: bool = True) -> dict:
    """Known, a pattern held, or where a pattern comes from. `codex`: the pattern vendors of Polestar's Codex
    with the route to each (wowstats.travel); the route and money-pick builders leave them out, so the
    learning paths they weigh stay the guides' (a far vendor isn't a step a route takes on price alone)."""
    known = who.knows(line, spell)
    pats = craftdata.reference().get("_teaches", {}).get(int(spell), [])
    ref = craftdata.reference()
    observed = ref.get("_observations", {})
    trainer = _trainer_recipe(spell)
    paths = []
    for p in pats:
        skill = ref["patterns"][str(p)][1]
        bop = p in ref["_bop"]
        pattern = {"pattern_item_id": p, "pattern": craftdata.name(p), "skill": skill, "bind_on_pickup": bop}
        gate = pattern_gate(p)
        if gate:
            pattern["reputation"] = gate
        n_paths = len(paths)
        if who.has(p):
            paths.append({**pattern, "kind": "held", "location": next(
                (k for k in ("bags", "bank") if who.minimum(k, p)), None), "copper": 0})
        vendor = (ref.get("pattern_vendor") or {}).get(str(p))
        merchant = (observed.get("pattern_merchant", {}).get(str(p)) or {}).get(who.side) or ref["_favor"].get(
            (p, who.side))
        # Who sells it, where, and the way there (Polestar's Codex, the client's taxi tables). A merchant who
        # asks a currency for it (Merchant's Favor) is that path's: the Codex's copper there is the client's
        # BuyPrice, not what the merchant asks.
        sellers = [s for s in travel.pattern_vendors(p, who.side, who.flight_nodes, who.flight_times)
                   if not merchant or s["npc_id"] != merchant.get("npc_id")] if codex else []
        if vendor or sellers:
            # The first seller's price: a vendor recorded on Forever comes first (wowstats.travel.pattern_vendors).
            copper = vendor.get("copper") if vendor else next(
                (s["copper"] for s in sellers if s.get("copper") is not None), None)
            source = (vendor or {}).get("source") or (None if vendor else travel.SRC_VENDOR)
            paths.append({**pattern, "kind": "vendor", "copper": copper, **({"source": source} if source else {}),
                          **({"vendors": sellers} if sellers else {})})
        ah = ah_pattern(p, who)
        if ah:
            paths.append({**pattern, "kind": "ah", **ah})
        drop = (observed.get("pattern_drop") or {}).get(str(p))
        if drop:
            paths.append({**pattern, "kind": "drop", **drop})
        if merchant:
            # The camp's standing for a Merchant's Favor offer (wowstats.favor): a guide's table, or unknown.
            fg = favor.gate(p, who.side) if merchant.get("via") == "foreverdb" else None
            paths.append({**pattern, "kind": "currency_vendor", **merchant,
                          **({"reputation": fg} if fg and (fg.get("standing") or fg.get("unknown")) else {})})
        if gate and len(paths) == n_paths:
            # Nothing else names a seller: the client's gate says a quartermaster sells it, at that standing.
            paths.append({**pattern, "kind": "reputation_vendor", "copper": None})
    for w in paths:
        g = w.get("reputation")
        if g and not g.get("unknown"):
            w["standing"] = favor.check(who.reps, g["faction_id"], g["standing"])
        if g:
            w["standing_words"] = favor.words(g, w.get("standing") or {}, who.reps)
    if trainer:
        paths.append(trainer)
    if not pats and (craftdata.recipe(spell) or {}).get("auto"):
        paths.append({"kind": "skill", "skill": 1, "copper": 0})
    rank = who.ranks.get(line) or 0
    # Prefer a confirmed way the character can use at this rank. A held
    # pattern costs nothing; a reported drop is a lead rather than stock.
    def priority(w):
        costs_too_much = who.money is not None and w.get("copper") is not None and w["copper"] > who.money
        return (w.get("skill") is None, w["kind"] != "held" and _gated(w),
                w["kind"] in ("drop", "currency_vendor"), costs_too_much,
                max(0, (w.get("skill") or 0) - rank), w["kind"] != "held",
                w.get("copper") is None, w.get("copper") or 0)
    paths.sort(key=priority)
    selected = paths[0] if paths else {}
    state = "unknown" if known is None else "missing"
    if known or selected.get("kind") == "held":
        state = "known" if known else "in_bags"
    out = {"state": state, "known": known, "spell_id": spell, "where": paths,
           "trainer_skill": trainer.get("skill"), "patterns": pats, "selected": selected}
    if pats:
        p = selected.get("pattern_item_id") or pats[0]
        out.update(pattern_item_id=p, pattern=craftdata.name(p), pattern_skill=ref["patterns"][str(p)][1],
                   pattern_bop=p in ref["_bop"])
    sib = sibling_pattern(spell, who)
    if sib:
        out["sibling"] = sib
    return out


def _gated(w: dict) -> bool:
    """A path behind a standing the character isn't known to hold (unknown counts as gated)."""
    return bool(w.get("reputation")) and (w.get("standing") or {}).get("met") is not True


def standing_path(rs: dict, who: craftdata.Who) -> dict | None:
    """The way to the standing (and the Favor) the chosen path asks of a recipe the character doesn't have or
    may not have (no recipe list: the state is unknown, and the way is the same): wowstats.favor.path, for a
    camp's offer; for a classic faction only what is to go."""
    w = rs.get("selected") or {}
    g, chk = w.get("reputation"), w.get("standing") or {}
    if rs.get("state") not in ("missing", "unknown") or not g or chk.get("met") is True:
        return None
    if w.get("kind") == "currency_vendor":
        return favor.path(who, g["faction_id"], chk)
    return {"rep_to_go": chk.get("rep_to_go")} if chk.get("rep_to_go") else None


# A client standing (ItemSparse MinReputation counts from 0 Hated) by name.
STANDINGS = ("Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")


def pattern_gate(item: int) -> dict | None:
    """The reputation a pattern's seller asks (data/craft-reference.json `pattern_gates`, the client's
    ItemSparse): {faction_id, name, standing}, None when it asks none."""
    g = (craftdata.reference().get("pattern_gates") or {}).get(str(item))
    if not g:
        return None
    return {"faction_id": g[0], "name": (forever.faction(g[0]) or {}).get("name"), "standing": STANDINGS[g[1]]}


def sibling_pattern(spell: int, who: craftdata.Who) -> dict | None:
    """A pattern held that teaches a close cousin of this recipe (another
    Filigreed circlet): what the player may take for the one asked."""
    r = craftdata.recipe(spell) or {}
    want = set(str(r.get("name") or "").split())
    if not want or not who.ids:
        return None
    for item in sorted(who.ids):
        t = (craftdata.reference().get("patterns") or {}).get(str(item))
        if not t or t[0] == spell:
            continue
        other = craftdata.recipe(t[0]) or {}
        words = set(str(other.get("name") or "").split())
        if other.get("p") == r.get("p") and len(want ^ words) == 2 and len(want) == len(words):
            return {"pattern_item_id": item, "pattern": craftdata.name(item), "makes": other.get("name")}
    return None


def plan(source: dict, item_id: int | None, who: craftdata.Who) -> dict | None:
    """The whole truth of one craft source (wowstats.gear's shape: profession,
    skill, spell_id): the recipe, the skill-up, the materials, the gold,
    the auction house the other way, the effort and one line."""
    line = craftdata.line_of(source.get("profession"))
    spell = source.get("spell_id") or source.get("spell")
    if not line or not spell or not craftdata.reference():
        return None
    rank = who.ranks.get(line)
    rs = recipe_state(line, int(spell), who)
    selected = rs.get("selected") or {}
    # Gear records mix pattern requirements, trainer estimates and recipe colours.
    # Only the character's actual learning path can supply the required rank.
    known = rs["state"] == "known"
    need = None if known else selected.get("skill")
    led = Ledger(who)
    rt = route(line, rank, need, who, led) if need is not None and rank is not None and rank < need else None
    learn_cost, learn_unknown = _learn_cost((rt or {}).get("learn") or [])
    train_cost = sum(t.get("copper") or 0 for t in (rt or {}).get("train") or [])
    route_rows = led.rows()
    route_mats = mats_summary(route_rows, who)
    r = craftdata.recipe(spell) or {}
    # The item's own materials on the route's ledger (what the route takes is reserved): book_reagents, the costing
    # the pre-alt's bags and gear use too.
    before = dict(led.need)
    made, cds = book_reagents(r, 1, led, {i: sp[0] for i, sp in _makers(line, who).items() if i != item_id}) \
        if r.get("r") else ([], [])
    item_rows = [led.row(i, led.need[i] - before.get(i, 0), reserved=before.get(i, 0)) for i in led.order
                 if led.need[i] > before.get(i, 0)]
    item_mats = mats_summary(item_rows, who)
    pattern_cost = selected.get("copper") if rs["state"] != "known" else 0
    craft_total = (route_mats["cost_copper"] + item_mats["cost_copper"] + learn_cost + train_cost
                   + (pattern_cost or 0))
    bop = int(item_id) in craftdata.reference().get("_bop", set()) if item_id else None
    buy, quote = None, None
    if item_id and bop is False:
        listing = who.listings.get(int(item_id))
        if listing and listing.get("price_copper"):
            buy = {"copper": listing["price_copper"], "seen_day": listing.get("seen_day"),
                   "days_ago": listing.get("seen_days_ago"), "seen_t": listing.get("seen_t")}
        elif p := craftdata.ah_price(int(item_id), who):
            quote = {"copper": p["price_copper"], "seen_day": p.get("seen_day"), "days_ago": p.get("days_ago"),
                     "seen_t": p.get("seen_t")}
    can_make = rank is not None and known
    out = {"recipe": rs, "skill": {"profession": craftdata.NAMES[line], "need": need, "have": rank,
                                   "cap": who.caps.get(line)},
           "route": rt, "route_mats": route_rows, "route_mats_summary": route_mats,
           "item_mats": item_rows, "item_mats_summary": item_mats,
           "learn_copper": learn_cost, "train_copper": train_cost, "pattern_copper": pattern_cost,
           "craft_copper": craft_total, "bind_on_pickup": bop, "buy": buy, "estimate": quote, "can_make": can_make,
           "money_copper": who.money, "goal": who.goal, **cooldown(spell),
           **({"made_on_the_way": [{"recipe": (craftdata.recipe(b["spell"]) or {}).get("name"), "crafts": b["count"]}
                                   for b in made]} if made else {}),
           **({"reagent_cooldowns": cds} if cds else {})}
    unpriced = [*learn_unknown, *route_mats["unpriced"], *item_mats["unpriced"]]
    unpriced += [f"rank {t['rank']}" for t in (rt or {}).get("train", []) if t.get("copper") is None]
    if pattern_cost is None and rs["state"] not in ("known", "in_bags") and selected.get("kind") != "currency_vendor":
        unpriced.append(rs.get("pattern") or "learning the recipe")
    if not r.get("r"):
        unpriced.append("recipe materials")
    out["unpriced"] = list(dict.fromkeys(unpriced))
    out["price_caveats"] = price_caveats((rt or {}).get("learn") or [], (rt or {}).get("train") or [],
                                         [selected] if pattern_cost else [])
    out["complete_cost"] = (not unpriced and item_mats["counts_known"] and route_mats["counts_known"]
                            and (not rt or rt["complete"]) and (known or selected.get("kind") != "currency_vendor"))
    out["craft_effort"] = effort(out, who)
    out["effort"] = EASY if buy and (who.money is None or buy["copper"] <= who.money) else out["craft_effort"]
    out["line"] = line_text(out, who)
    out["action"] = action_text(out, who)
    return out


def _unpriced(p: dict) -> list[str]:
    return sorted(set(p["route_mats_summary"]["unpriced"]) | set(p["item_mats_summary"]["unpriced"]))


def effort(p: dict, who: craftdata.Who) -> int:
    """EASY: makeable now, or the pattern is held (or known) and the
    skill-up and mats fit the purse with no trainer rank to buy. SOME:
    the recipe can be had (trainer, vendor,
    auction house) but the gold or a trainer rank stands in the way; HARD:
    where the recipe comes from isn't in our data."""
    affordable = who.money is None or p["craft_copper"] <= who.money
    if p["can_make"] and affordable and p["complete_cost"]:
        return EASY
    st = p["recipe"]["state"]
    if st in ("known", "in_bags") and affordable and p["complete_cost"] and not (p.get("route") or {}).get("train"):
        return EASY
    # A pattern behind a standing the character doesn't hold (or isn't known to) isn't to hand.
    available = any(w["skill"] is not None and w["kind"] in ("trainer", "vendor", "ah", "skill")
                    and not (w["kind"] == "vendor" and _gated(w))
                    for w in p["recipe"].get("where") or [])
    if st in ("known", "in_bags") or available:
        return SOME
    return HARD


def _drop_place(drop: dict) -> str:
    return "from " + drop["npc"] if drop.get("npc") else "in " + drop["area"]


def _recipe_words(rs: dict) -> str:
    st = rs["state"]
    if st == "known":
        return "You know the recipe."
    if st == "in_bags":
        return f"You have {rs['pattern']}."
    out = []
    if st == "missing":
        out.append(f"You don't have {rs['pattern']}." if rs.get("pattern") else "You don't know the recipe.")
    else:
        out.append("Check you know the recipe (no recipe list: open the profession window with Altoholic on).")
    for w in rs.get("where") or []:
        k = w["kind"]
        price = f" for {price_text(w['copper'])}" if w.get("copper") else ""
        gate = w.get("reputation")
        need = f" ({w['standing_words']})" if w.get("standing_words") else ""
        if k == "vendor":
            out.append(f"A vendor sells {craftdata.name(w['pattern_item_id'])}{price}{need}.")
        elif k == "reputation_vendor":
            out.append(f"{gate['name'] or 'A faction'}'s quartermaster sells {craftdata.name(w['pattern_item_id'])} "
                       f"at {gate['standing']}{need} (Forever client).")
        elif k == "ah":
            thin = f" ({w['thin_market']})" if w.get("thin_market") else ""
            out.append(f"{craftdata.name(w['pattern_item_id'])} was listed{price} on {w['seen_day']}{thin}.")
        elif k == "trainer":
            classic = (w.get("copper_source") or {}).get("label") == "k" and price
            out.append(f"A trainer teaches it{' from ' + str(w['skill']) if w.get('skill') else ''}{price}"
                       f"{' (Classic data, may differ in Forever)' if classic else ''}.")
        elif k == "drop":
            out.append(f"Recorded drop {_drop_place(w)}. Availability on this build is unverified.")
        elif k == "currency_vendor":
            out.append(f"{w['npc']} has sold the plans for {w['price']}{need}.")
    if st == "missing" and rs.get("pattern") and not rs.get("where"):
        out.append(f"The client's item table says {rs['pattern']} binds on pickup, so it is never on the auction "
                   "house; no vendor, trainer or drop for it is in our data yet." if rs.get("pattern_bop") else
                   "The pattern source is unknown. Check the auction house with Auctionator.")
    if rs.get("sibling"):
        s = rs["sibling"]
        out.append(f"The one you hold, {s['pattern']}, makes {s['makes']}.")
    return " ".join(out)


def line_text(p: dict, who: craftdata.Who) -> str:
    """One line a player can act on: the recipe, the points to go and their
    crafts on Polestar's route, the gold against the purse, the auction
    house the other way. What has no price is named, with the one action."""
    parts = [_recipe_words(p["recipe"])]
    sk, rt = p["skill"], p.get("route")
    if rt:
        txt = f"{sk['need'] - sk['have']} {sk['profession']} points to go"
        crafts = ", ".join(f"~{s['crafts']} {s['name']}" for s in rt["steps"][:3])
        if crafts:
            txt += f": {crafts}" + (" and more" if len(rt["steps"]) > 3 else "")
        if rt.get("train"):
            txt += "; train " + ", ".join(f"rank {t['rank']}" for t in rt["train"])
        learn = [e for e in rt.get("learn") or [] if not e.get("held")]
        if learn:
            txt += f"; learn {len(learn)} recipe{'s' if len(learn) > 1 else ''} on the way"
        parts.append(txt + ".")
    elif sk["need"] is None and p["recipe"]["state"] != "known":
        if p["recipe"].get("pattern_skill"):
            parts.append(f"Reading the pattern takes {sk['profession']} {p['recipe']['pattern_skill']}.")
        else:
            parts.append("The skill needed to learn this recipe is unverified.")
    elif sk["have"] is None and sk["need"] is not None:
        parts.append(f"Your {sk['profession']} skill isn't on the sheet: it needs {sk['need']}.")
    rm, im = p["route_mats_summary"], p["item_mats_summary"]
    if p["craft_copper"] or rm["items"] or im["items"]:
        total = (gold_words(p["craft_copper"], who) + caveat_words(p.get("price_caveats") or [])
                 + ("." if p["complete_cost"] else " (incomplete estimate)."))
        if rm["counts_known"] and im["counts_known"]:
            parts.append(f"Bags and bank cover {rm['covered'] + im['covered']} of {rm['items'] + im['items']} "
                         f"mats. Estimated cost {total}")
        else:
            parts.append(f"Estimated cost {total}")
    miss = p["unpriced"]
    if miss:
        more = f" and {len(miss) - 3} more" if len(miss) > 3 else ""
        parts.append(f"No price for {', '.join(miss[:3])}{more}"
                     + (": scan the auction house with Auctionator." if _unpriced(p) else "."))
    if not (rm["counts_known"] and im["counts_known"]) and (rm["items"] or im["items"]):
        parts.append("Bag counts unknown: update the shipper.")
    if p.get("cooldown"):
        parts.append(p["cooldown"]["say"].capitalize() + ".")
    if p["bind_on_pickup"]:
        parts.append("It binds when picked up: nobody sells it.")
    elif p["buy"]:
        b = p["buy"]
        parts.append(f"Or buy it: {price_text(b['copper'])} on the auction house "
                     f"({days_words(b.get('days_ago'))}).")
    elif p.get("estimate"):
        quote = p["estimate"]
        day = quote.get("seen_day") or days_words(quote.get("days_ago"))
        parts.append(f"Last seen for {price_text(quote['copper'])} ({day}). No current listing.")
    elif p["bind_on_pickup"] is False:
        parts.append("Not seen on the auction house in your scans.")
    return " ".join(parts)


def action_text(p: dict, who: craftdata.Who) -> str:
    """The one next step."""
    if p["can_make"]:
        return ("Check the missing material prices or counts before crafting." if not p["complete_cost"] else
                f"Make it: the materials cost ~{price_text(p['item_mats_summary']['cost_copper'])}.")
    rs = p["recipe"]
    selected = rs.get("selected") or {}
    rt = p.get("route") or {}
    if rs["state"] == "missing" and selected.get("kind") == "drop":
        return f"Check the recorded drop {_drop_place(selected)}. Availability on this build is unverified."
    if rs["state"] in ("missing", "unknown") and selected.get("kind") == "currency_vendor":
        sp = standing_path(rs, who)
        # No recipe list: the character may know it already, the way to it is the same when it doesn't.
        pre = "If you don't know it yet: " if rs["state"] == "unknown" else ""
        met = (selected.get("standing") or {}).get("met")
        if sp and sp.get("text") and (selected.get("reputation") or {}).get("unknown"):
            return (f"{pre}Check the plans at {selected['npc']} for {selected['price']} "
                    f"({selected['standing_words']}). For Favor and reputation: {sp['text']}.")
        if sp and sp.get("text") and met is None:
            return (f"{pre}Buy the plans at {selected['npc']} for {selected['price']} once you hold the standing "
                    f"({selected['standing_words']}). The way there: {sp['text']}.")
        if sp and sp.get("text") and met is False:
            return (f"{pre}Earn the standing for {selected['npc']}'s {selected['price']} plans first "
                    f"({selected['standing_words']}): {sp['text']}.")
        return f"{pre}Buy the plans at {selected['npc']} for {selected['price']}" + (
            f" ({selected['standing_words']})." if selected.get("standing_words") else ".")
    first = rt.get("steps") or []
    tr = rt.get("train") or []
    if tr and (not first or first[0]["from"] >= tr[0]["from"]):
        return f"Train {p['skill']['profession']} rank {tr[0]['rank']} at a trainer."
    if first:
        s = first[0]
        return f"Craft ~{s['crafts']} {s['name']} ({p['skill']['profession']} {s['from']} → {s['to']})."
    if rs["state"] == "in_bags":
        where = selected.get("location")
        return (f"Take {rs['pattern']} out of the bank and learn it." if where == "bank" else
                f"Learn {rs['pattern']} from your bags.")
    if rs["state"] == "missing":
        kind = selected.get("kind")
        if kind == "trainer":
            if selected.get("skill") is None:
                return f"Check the skill requirement at a {p['skill']['profession']} trainer."
            return f"Learn the recipe from a {p['skill']['profession']} trainer."
        if kind == "vendor" and selected.get("vendors"):
            return f"Buy {rs['pattern']} from {vendor_words(selected['vendors'][0])}."
        if kind in ("ah", "vendor"):
            return f"Buy {rs['pattern']} from " + ("the auction house." if kind == "ah" else "its vendor.")
        if rs.get("pattern_bop"):
            return (f"Find {rs['pattern']}'s vendor or drop in game: it binds on pickup (client data), so no "
                    "auction house sells it.")
        if rs.get("pattern"):
            return f"Check the auction house for {rs['pattern']}."
    return "Check the recipe in your profession window."


def vendor_words(v: dict) -> str:
    """'Qia in Winterspring (61.2, 37.2) for 2g; fly to Everlook, Winterspring (known)'."""
    t = f"{v['npc']}" + (f" in {v['zone']}" if v.get("zone") else "") + (
        f" ({v['x']}, {v['y']})" if v.get("x") is not None else "")
    if v.get("copper") is not None:
        t += f" for {price_text(v['copper'])}"
    if v.get("needs"):
        t += f" at {v['needs']['standing']} with {v['needs']['faction']}"
    fly = (v.get("route") or {}).get("flight_path")
    if fly:
        t += f"; fly to {fly['name']}" + {True: " (known)", False: " (not known yet)"}.get(fly.get("known"), "")
    return t


def brief(p: dict | None) -> dict | None:
    """What a gear source carries of a plan (the professions tool has the rest)."""
    if not p:
        return None
    sk, rs = p["skill"], p["recipe"]
    blockers = []
    if sk["need"] is not None and (sk["have"] is None or sk["have"] < sk["need"]):
        blockers.append(f"{sk['profession']} {sk['need']} required"
                        + (f" (you have {sk['have']})" if sk["have"] is not None else ""))
    if rs["state"] not in ("known", "in_bags"):
        blockers.append("Recipe knowledge unknown" if rs["state"] == "unknown" else
                        f"Missing {rs.get('pattern') or 'recipe'}")
    sel = rs.get("selected") or {}
    if rs["state"] == "missing" and sel.get("standing_words") and (sel.get("standing") or {}).get("met") is not True:
        blockers.append(sel["standing_words"][0].upper() + sel["standing_words"][1:])
    if rs.get("selected", {}).get("kind") == "drop":
        blockers.append(f"Reported drop {_drop_place(rs['selected'])}, unverified for this build")
    rm, im = p["route_mats_summary"], p["item_mats_summary"]
    return {"skill": sk, "blocker": ". ".join(blockers), "craft_effort": p["craft_effort"],
            "cost_complete": p["complete_cost"], "unpriced": p["unpriced"],
            "materials": {"covered": im["covered"] + rm["covered"], "items": im["items"] + rm["items"],
                          "counts_known": rm["counts_known"] and im["counts_known"]},
            "buy": p.get("buy"), "estimate": p.get("estimate"),
            "steps": [{k: s[k] for k in ("name", "crafts", "from", "to")} for s in (p["route"] or {}).get("steps", [])],
            "riding": {k: p["goal"].get(k) for k in ("level", "left_copper")} if p.get("goal") else None,
            "learn": {"trainer_skill": rs.get("trainer_skill"), "pattern_skill": rs.get("pattern_skill"),
                      "kind": (rs.get("selected") or {}).get("kind"), "pattern_bop": rs.get("pattern_bop"),
                      "pattern_id": rs.get("pattern_item_id"),
                      "via": "foreverdb" if any(w.get("via") == "foreverdb" for w in rs["where"]) else None},
            "line": p["line"], "action": p["action"], "effort": p["effort"], "recipe": p["recipe"]["state"],
            "craft_copper": p["craft_copper"], "buy_copper": (p.get("buy") or {}).get("copper"),
            "buy_days_ago": (p.get("buy") or {}).get("days_ago"), "bind_on_pickup": p["bind_on_pickup"],
            "can_make": p["can_make"]}
