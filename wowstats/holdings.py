"""What the character holds, valued: the bags and the bank (gear.newest_bags,
gear.held_items) at the prices the rest of the MCP uses.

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

from wowstats import crafting, forever
from wowstats import gear as gearmod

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


def _materials(who: crafting.Who) -> dict[int, list[int]]:
    """Reagent item id -> the profession lines on the character that use it in a recipe that still gives it
    skill (grey above its rank): a cloth only a grey recipe takes is something to sell."""
    out: dict[int, list[int]] = {}
    for r in (crafting.reference().get("recipes") or {}).values():
        if r.get("p") in who.ranks and r["g"] > (who.ranks[r["p"]] or 0):
            for iid, _n in r.get("r") or ():
                out.setdefault(int(iid), [])
                if r["p"] not in out[int(iid)]:
                    out[int(iid)].append(r["p"])
    return out


def unit_values(item_id: int, who: crafting.Who, card: dict | None = None) -> dict:
    """One unit's prices: vendor (copper a vendor pays) and ah (what the house pays after its cut and the
    deposit, None without a median price or for an item that binds on pickup)."""
    card = card or {}
    vendor = int(card.get("sell") or 0) or crafting.vendor_sell(item_id)
    sale = None if card.get("b") in ("Binds when picked up", "Quest Item") or card.get("q") == 0 \
        else crafting.sale_value(item_id, who)
    return {"vendor": vendor, "ah": sale["proceeds_copper"] if sale else None,
            "ah_room": sale["ah_room"] if sale else None, "listed": crafting.listed_of(item_id, who) if sale else None,
            "price_days": sale.get("median_days") if sale else None}


def held_value(held: dict | None, who: crafting.Who, cards=None, upgrades=()) -> dict:
    """The bags and bank valued (module doc). `held` is gear.newest_bags' read; `upgrades` the item ids the
    gear advice would equip from them. Lines are sorted by value; totals per group in copper. A count
    unknown (a shipper before counts) is valued at one and said."""
    rows = gearmod.held_items(held)
    mats = _materials(who)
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
        # Without it 1,744 Silk Cloth were worth 157g off a scan with 2 listed (#655).
        ah_units = min(n, u["ah_room"] or 0) if ah_ok else 0
        unit = u["ah"] if ah_units else u["vendor"]
        # Keep: quest items, the hearthstone, and what the item table says no vendor buys with no house price
        # (keys, scrips). Without the table (no card) a missing price is unknown, listed in `unpriced`.
        if card.get("b") == "Quest Item" or iid == HEARTHSTONE or (card and not unit and not ah_ok):
            group = "keep"
        elif iid in ups:
            group = "upgrade"
        elif iid in mats:
            group = "material"
        else:
            group = "sell"
        line = {"item_id": iid, "item": r["name"] or forever.item_name(iid) or f"item {iid}", "count": n,
                "in_bags": r["bags"], "in_bank": r["bank"], "group": group,
                "unit_copper": unit or None,
                "price_from": ("ah" if ah_units == n else "ah+vendor" if ah_units else "vendor") if unit else None,
                "copper": ah_units * (u["ah"] or 0) + (n - ah_units) * u["vendor"]}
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
        if group == "material":
            line["for"] = [crafting.NAMES.get(ln, str(ln)) for ln in mats[iid]]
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


def sell_block(v: dict, gold) -> dict:
    """mount_goal's `holdings`: what selling the bags and bank would raise now (the `sell` group), the
    materials' worth apart (selling them means buying them back to craft), the top lines."""
    sell = [x for x in v["lines"] if x["group"] == "sell"]
    out = {"sell_now": gold(v["copper"]["sell"]), "sell_now_copper": v["copper"]["sell"],
           "materials": gold(v["copper"]["material"]), "materials_copper": v["copper"]["material"],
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
    info = gearmod.reference().item(item_id) or {}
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


def held_inputs(line: int, v: dict, who: crafting.Who, limit: int = TOP) -> dict:
    """professions' `held_inputs` for one line: the held reagents of its recipes with the known recipe that
    still gives skill and uses most of them (crafts the stack makes); for Enchanting also the greens and
    blues held with what disenchanting them gives."""
    rank = who.ranks.get(line) or 0
    recipes = [(int(s), r) for s, r in (crafting.reference().get("recipes") or {}).items() if r.get("p") == line]
    out: dict = {"materials": []}
    for x in v["lines"]:
        if x["group"] != "material" or crafting.NAMES.get(line) not in x.get("for", ()):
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
