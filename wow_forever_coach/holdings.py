"""What the character holds, valued: the bags and the bank (gearsheets.newest_bags,
gearsheets.held_items) at the prices the rest of the MCP uses.

Owner, 2026-12-07: "The bag and bank contents should be served !" In the demo
validation an assistant reading the raw files beat the MCP on "what can I sell
for my mount" and "what do my mats cover", because nothing valued the bags.

Per item: the count, what a vendor pays (the client's SellPrice), what the
auction house would pay net of its cut and deposit (crafting.sale_value: the
median of the house's daily prices), and which of the two the line uses: the house's for the units its
depth takes (crafting.ah_room, as crafting.resale sells), a vendor's for the rest, said as a thin market. Each
item goes in one group: `sell`, `material` (a reagent of a profession the
character has), `upgrade` (gear the advice would equip) or `keep` (quest
items, the hearthstone, what nobody buys).
"""

from __future__ import annotations

from wow_forever_coach import craftdata, crafting, forever, writs
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.money import price_text

HEARTHSTONE = 6948
TOP = 10  # lines an answer shows; the totals cover every line

# Disenchanting, by item level and quality (2 green, 3 blue). The bands are the
# client's (ItemDisenchantLoot on wago.tools, product wowf: 5-15, 16-20, 21-25,
# then by five to 60, 61 and up, the same for armour and weapons). What each
# band gives is the server's loot (CMaNGOS classic-db disenchant_loot_template):
# a green gives the band's dust or essence (armour mostly dust, weapons mostly
# essence) and now and then the shard; a blue gives the shard.
DE_BANDS = (  # (highest item level, dust, essence, shard)
    (15, 10940, 10938, 10978),   # Strange Dust, Lesser Magic Essence, Small Glimmering Shard
    (20, 10940, 10939, 10978),   # Greater Magic Essence
    (25, 10940, 10998, 10978),   # Lesser Astral Essence
    (30, 11083, 11082, 11084),   # Soul Dust, Greater Astral Essence, Large Glimmering Shard
    (35, 11083, 11134, 11138),   # Lesser Mystic Essence, Small Glowing Shard
    (40, 11137, 11135, 11139),   # Vision Dust, Greater Mystic Essence, Large Glowing Shard
    (45, 11137, 11174, 11177),   # Lesser Nether Essence, Small Radiant Shard
    (50, 11176, 11175, 11178),   # Dream Dust, Greater Nether Essence, Large Radiant Shard
    (55, 11176, 16202, 14343),   # Lesser Eternal Essence, Small Brilliant Shard
    (60, 16204, 16203, 14344),   # Illusion Dust, Greater Eternal Essence, Large Brilliant Shard
    (99, 16204, 16203, 14344),
)
ENCHANTING = 333
ARMOR, WEAPON = 4, 2


def _card(cards, item_id: int) -> dict:
    try:
        return (cards(item_id) or {}) if cards else {}
    except Exception:  # noqa: BLE001 - an item table that fails leaves the binding unknown, not the answer
        return {}


def _materials(who: craftdata.Who) -> dict[int, list[int]]:
    """Reagent item id -> the profession lines on the character that use it in a recipe that still gives it
    skill (grey above its rank): a cloth only a grey recipe takes is something to sell."""
    out: dict[int, list[int]] = {}
    for r in (craftdata.reference().get("recipes") or {}).values():
        if r.get("p") in who.ranks and r["g"] > (who.ranks[r["p"]] or 0):
            for iid, _n in r.get("r") or ():
                out.setdefault(int(iid), [])
                if r["p"] not in out[int(iid)]:
                    out[int(iid)].append(r["p"])
    return out


COOLDOWN_MS = 20 * 3600 * 1000  # a daily or longer craft cooldown (Mooncloth's is 95 h, transmutes' 23 h)


def _keep(who: craftdata.Who) -> dict[int, str]:
    """Item id -> why the character keeps it though a vendor or the house would pay for it: a Craftsman's
    Writ not yet handed in (wow_forever_coach.writs: the Merchant's Favor camp's reputation, a one-time quest since
    2026-12-08) and a tool a recipe of one of the character's professions needs on it (craft-reference
    `tools`, the client's SpellTotems: a Runed Truesilver Rod is what Enchanting's crafts need, never a reagent)
    and a recipe item of one of its professions not learned yet that still gives skill."""
    out: dict[int, str] = {}
    done = who.quests_done or set()
    for q, w in writs.table().items():
        if q not in done:
            out[w["writ"]] = "a Craftsman's Writ: hand it in for the Merchant's Favor camp's reputation"
    ref = craftdata.reference()
    tools = ref.get("tools") or {}
    for r in (ref.get("recipes") or {}).values():
        if r.get("p") not in who.ranks:
            continue
        name = craftdata.NAMES.get(r["p"], str(r["p"]))
        for c in r.get("tc") or ():
            for iid in (tools.get(str(c)) or {}).get("items") or ():
                out.setdefault(int(iid), f"a tool your {name} crafts need")
        for iid in r.get("ti") or ():
            out.setdefault(int(iid), f"a tool your {name} crafts need")
    # A recipe item for one of the character's professions it doesn't know yet, while the recipe still gives
    # skill (Pattern: Runecloth Shoulders, Tailoring 260, held at 236 was sold as junk: 9 Dec eval).
    recipes = ref.get("recipes") or {}
    for item, (spell, req) in (ref.get("patterns") or {}).items():
        r = recipes.get(str(spell)) or {}
        line = r.get("p")
        if line not in who.ranks or who.knows(line, int(spell)) is True:
            continue
        rank = who.ranks[line] or 0
        if r.get("g") is not None and rank >= r["g"]:
            continue  # grey for the character: no skill left in it
        name = craftdata.NAMES.get(line, str(line))
        out.setdefault(int(item), f"a {name} recipe you don't know yet: learn it "
                                  + (f"at {name} {req} (you are {rank})" if req and rank < req else "now"))
    return out


def cooldown_outputs(held_ids) -> set[int]:
    """The items the cooldown crafts of held reagents make (Mooncloth for held Felcloth): their prices are read
    with the held items', so the reagent is valued at them (_cooldown_inputs). A price read of the held items
    alone (the inventory tool's) left Felcloth at its own price on the real account (2026-12-09)."""
    held = {int(i) for i in held_ids}
    return {int(r["i"]) for r in (craftdata.reference().get("recipes") or {}).values()
            if (r.get("cd") or 0) >= COOLDOWN_MS and r.get("i") and len(r.get("r") or ()) == 1
            and int(r["r"][0][0]) in held}


def _cooldown_inputs(who: craftdata.Who) -> dict[int, dict]:
    """Reagent id -> the cooldown craft it feeds and what one unit is worth as that craft's output: Felcloth
    made into Mooncloth is worth half a Mooncloth each, not Felcloth's own house price. Only a craft the
    character can make (its profession at the recipe's rank, the recipe known or the list unknown) with one
    reagent; the output is valued as holdings values everything (crafting.sale_value: the house's median after
    its cut)."""
    out: dict[int, dict] = {}
    for spell, r in (craftdata.reference().get("recipes") or {}).items():
        if (r.get("cd") or 0) < COOLDOWN_MS or not r.get("i") or len(r.get("r") or ()) != 1:
            continue
        # A recipe read as known counts at any rank (Forever: Mooncloth is made at Tailoring 236, the reference's
        # 270 is a skill-up colour); without the list, the profession at the recipe's rank.
        known = who.knows(r["p"], int(spell)) if r.get("p") in who.ranks else False
        if known is False or (known is not True and (who.ranks[r["p"]] or 0) < r["y"]):
            continue
        (iid, need), = r["r"]
        sale = crafting.sale_value(int(r["i"]), who)
        if not sale or not sale.get("proceeds_copper"):
            continue
        each = sale["proceeds_copper"] * (r.get("n") or 1) // need
        if each > out.get(int(iid), {}).get("unit_copper", 0):
            out[int(iid)] = {"craft": r["name"], "makes": forever.item_name(int(r["i"])) or r["name"],
                             "need": need, "unit_copper": each, "line": r["p"]}
    return out


def unit_values(item_id: int, who: craftdata.Who, card: dict | None = None) -> dict:
    """One unit's prices: vendor (copper a vendor pays) and ah (what the house pays after its cut and the
    deposit, None without a median price or for an item that binds on pickup)."""
    card = card or {}
    vendor = int(card.get("sell") or 0) or crafting.vendor_sell(item_id)
    sale = None if card.get("b") in ("Binds when picked up", "Quest Item") or card.get("q") == 0 \
        else crafting.sale_value(item_id, who)
    return {"vendor": vendor, "ah": sale["proceeds_copper"] if sale else None,
            "ah_room": sale["ah_room"] if sale else None, "listed": craftdata.listed_of(item_id, who) if sale else None,
            "price_days": sale.get("median_days") if sale else None}


def held_value(held: dict | None, who: craftdata.Who, cards=None, upgrades=()) -> dict:
    """The bags and bank valued (module doc). `held` is gearsheets.newest_bags' read; `upgrades` the item ids the
    gear advice would equip from them. Lines are sorted by value; totals per group in copper. A count
    unknown (a shipper before counts) is valued at one and said."""
    rows = gearsheets.held_items(held)
    mats = _materials(who)
    keep = _keep(who)
    cool = _cooldown_inputs(who)
    ups = {int(i) for i in upgrades}
    lines, totals = [], {"sell": 0, "material": 0, "upgrade": 0, "keep": 0}
    counts_known = True
    unpriced: list[str] = []
    for r in rows:
        iid = r["item_id"]
        n = r["total"]
        if n is None:
            counts_known = False
        n = n or max(1, (r["bags"] or 0) + (r["bank"] or 0))
        card = _card(cards, iid)
        u = unit_values(iid, who, card)
        ah_ok = u["ah"] is not None and u["ah"] > u["vendor"]
        # The house's price holds for the units its depth takes, the room crafting.resale sells into (30% of
        # what the newest scan listed, 10 at most: crafting.ah_room); the rest is valued at the vendor's price.
        # Without it 1,744 Silk Cloth were worth 157g off a scan with 2 listed (sam-dumont/wow-mcp#655).
        ah_units = min(n, u["ah_room"] or 0) if ah_ok else 0
        unit = u["ah"] if ah_units else u["vendor"]
        # Keep: quest items, the hearthstone, and what the item table says no vendor buys with no house price
        # (keys, scrips). Without the table (no card) a missing price is unknown, listed in `unpriced`.
        if card.get("b") == "Quest Item" or iid == HEARTHSTONE or (card and not unit and not ah_ok) or iid in keep:
            group = "keep"
        elif iid in ups:
            group = "upgrade"
        elif iid in mats or iid in cool:
            group = "material"
        else:
            group = "sell"
        line = {"item_id": iid, "item": r["name"] or forever.item_name(iid) or f"item {iid}", "count": n,
                "in_bags": r["bags"], "in_bank": r["bank"], "group": group,
                "unit_copper": unit or None,
                "price_from": ("ah" if ah_units == n else "ah+vendor" if ah_units else "vendor") if unit else None,
                "copper": ah_units * (u["ah"] or 0) + (n - ah_units) * u["vendor"]}
        if u["ah"] and u["vendor"]:
            # Both prices per unit side by side, whichever the line is valued at (9 Dec eval: "sell at the AH or
            # to a vendor?" got one price per item).
            line["ah_unit_copper"], line["vendor_unit_copper"] = u["ah"], u["vendor"]
        if ah_ok:
            line["vendor_copper"] = u["vendor"]
            line["ah_copper"] = ah_units * u["ah"]
            if ah_units < n:
                listed = u["listed"]
                line["thin_market"] = {
                    "listed": listed, "ah_units": ah_units, "ah_unit_copper": u["ah"],
                    "say": (f"thin market: the house listed {listed} on its newest scan, so {ah_units} valued at "
                            f"its price and {n - ah_units} at a vendor's" if listed is not None else
                            f"the newest scan didn't count the listings: {ah_units} valued at the house's price, "
                            f"{n - ah_units} at a vendor's")}
        if iid in keep and group == "keep":
            line["why"] = keep[iid]
        if group == "material":
            line["for"] = [craftdata.NAMES.get(ln, str(ln)) for ln in mats.get(iid) or ()]
            cd = cool.get(iid)
            if cd and cd["unit_copper"] > (unit or 0) and n >= cd["need"]:
                # Valued at the cooldown craft's output for the units it takes; the rest as before.
                crafts = n // cd["need"]
                used = crafts * cd["need"]
                left = n - used  # the units no craft takes, at the house's price within its room, else a vendor's
                rest = min(left, ah_units) * (u["ah"] or 0) + (left - min(left, ah_units)) * u["vendor"]
                line["copper"] = used * cd["unit_copper"] + rest
                line["price_from"] = "cooldown craft"
                line["cooldown"] = {
                    "craft": cd["craft"], "crafts": crafts, "unit_copper": cd["unit_copper"],
                    "say": f"worth more as {cd['makes']}: {used} make {crafts} ({cd['craft']}, one per cooldown); "
                           f"don't sell them at the house's price"}
                name = craftdata.NAMES.get(cd["line"], str(cd["line"]))
                if name not in line["for"]:
                    line["for"].append(name)
        totals[group] += line["copper"]
        if group != "keep" and (not unit and not ah_ok or ah_units < n and not u["vendor"]):
            # No price at all, or the units past the house's depth have no vendor price to fall back on.
            unpriced.append(line["item"])
        lines.append(line)
    lines.sort(key=lambda x: (-x["copper"], x["item"]))
    at = (held or {}).get("at") or {}
    return {"lines": lines, "copper": totals, "counts_known": counts_known and bool(held), "unpriced": unpriced,
            "bags_at": at.get("bags"), "bank_at": at.get("bank"),
            "bank_seen": (held or {}).get("bank") is not None, "bank_days": who.bank_days}


def bank_note(v: dict) -> str | None:
    if not v["bank_seen"]:
        return "the bank not seen yet: open it at a banker in game once (Altoholic or Syndicator on)"
    if (v["bank_days"] or 0) > crafting.BANK_OLD_DAYS:
        return f"bank not opened since {str(v['bank_at'])[:10]}: open it in game to refresh it"
    return None


def sell_block(v: dict) -> dict:
    """mount_goal's `holdings`: what selling the bags and bank would raise now (the `sell` group), the
    materials' worth apart (selling them means buying them back to craft), the top lines."""
    sell = [x for x in v["lines"] if x["group"] == "sell"]
    out = {"sell_now": price_text(v["copper"]["sell"], "exact"), "sell_now_copper": v["copper"]["sell"],
           "materials": price_text(v["copper"]["material"], "exact"), "materials_copper": v["copper"]["material"],
           "top": [{k: x[k] for k in ("item", "item_id", "count", "copper", "price_from", "in_bank")
                    } | ({"thin_market": x["thin_market"]["say"]} if x.get("thin_market") else {})
                   for x in sell[:TOP]],
           "items_to_sell": len(sell), "counts_known": v["counts_known"],
           "unpriced": [x["item"] for x in sell if not x["unit_copper"]][:TOP] or None,
           "bags_at": v["bags_at"], "bank_at": v["bank_at"]}
    note = bank_note(v)
    if note:
        out["note"] = note
    return out


def sell_option(v: dict) -> dict | None:
    """The gold option 'sell what you hold': gold now, not per hour."""
    sell = [x for x in v["lines"] if x["group"] == "sell"]
    if not v["copper"]["sell"]:
        return None
    ah = sum(x.get("ah_copper") or 0 for x in sell)
    return {"what": "sell what you hold in your bags and bank", "copper_now": v["copper"]["sell"],
            "items": [x["item"] for x in sell[:3]],
            "from": f"your bags and bank: {ahsource_words(ah, v['copper']['sell'])}"}


def ahsource_words(ah: int, total: int) -> str:
    if not ah:
        return "at vendor prices"
    if ah == total:
        return "at your auction house's median prices, after its cut and deposit"
    return "auction house prices (after cut and deposit) where known, vendor prices for the rest"


# ---------------------------------------------------------------- professions


def disenchant(item_id: int) -> dict | None:
    """What disenchanting one green or blue gives (DE_BANDS), None for anything else."""
    info = gearrefdata.reference().item(item_id) or {}
    q, il, cls = info.get("quality"), info.get("ilvl"), info.get("class")
    if q not in (2, 3) or not il or il < 5 or cls not in (ARMOR, WEAPON):
        return None
    _top, dust, ess, shard = next(b for b in DE_BANDS if il <= b[0])
    if q == 3:
        mostly, also = shard, None
    else:
        mostly, also = (ess, dust) if cls == WEAPON else (dust, ess)
    return {"item_level": il, "quality": "blue" if q == 3 else "green",
            "mostly": forever.item_name(mostly), "mostly_id": mostly,
            **({"sometimes": forever.item_name(also), "sometimes_id": also} if also else {})}


def held_inputs(line: int, v: dict, who: craftdata.Who, limit: int = TOP) -> dict:
    """professions' `held_inputs` for one line: the held reagents of its recipes with the known recipe that
    still gives skill and uses most of them (crafts the stack makes); for Enchanting also the greens and
    blues held with what disenchanting them gives."""
    rank = who.ranks.get(line) or 0
    recipes = [(int(s), r) for s, r in (craftdata.reference().get("recipes") or {}).items() if r.get("p") == line]
    out: dict = {"materials": []}
    for x in v["lines"]:
        if x["group"] != "material" or craftdata.NAMES.get(line) not in x.get("for", ()):
            continue
        best = None
        for spell, r in recipes:
            n = next((k for i, k in r.get("r") or () if int(i) == x["item_id"]), None)
            if not n or r["g"] <= rank or who.knows(line, spell) is False or x["count"] < n:
                continue
            crafts = x["count"] // n
            if best is None or crafts > best["crafts"]:
                best = {"recipe": r["name"], "crafts": crafts, "known": who.knows(line, spell)}
        out["materials"].append({k: x[k] for k in ("item", "item_id", "count", "copper", "price_from")}
                                | ({"best_use": best} if best else {}))
    out["materials"] = out["materials"][:limit]
    if line == ENCHANTING:
        des = []
        for x in v["lines"]:
            d = disenchant(x["item_id"])
            if d and x["group"] != "upgrade":
                des.append({"item": x["item"], "item_id": x["item_id"], "count": x["count"],
                            "sells_for_copper": x["copper"], **{k: d[k] for k in ("item_level", "mostly", "sometimes")
                                                                if k in d}})
        des.sort(key=lambda d: (-d["item_level"], d["item"]))
        out["disenchant"] = des[:limit]
    out["counts_known"] = v["counts_known"]
    note = bank_note(v)
    if note:
        out["note"] = note
    return out
