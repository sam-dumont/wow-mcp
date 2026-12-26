"""Twink mode of the pre-alt plan (class_guide with `alt: {..., twink: true}`): an alt the level-60 main gears
out to level fast. Owner, 2026-12-19: "I'll probably level some alts when I get to 60, make some twinks to level
fast and the mcp should help there".

Per level bracket:

- gear: the BoE pieces the account can send, per slot the cheapest way to each (held in a character's bags or
  bank, made by one of the account's crafters, or the house's lowest buyout: wowstats.prealt.twink_option),
  measured against the slot's reliable free piece (a quest reward, the alt's own craft, a drop at 8% or more);
- enchants: Enchanting's enchants for the slots the bracket's pieces fill, scored with the class's levelling
  weights at the bracket's top, their reagents at the house's prices (and the recipe's, when the enchanter
  doesn't know it);
- both picked by the owner's buy rule (D-769, wowstats.prealt.BUY_F): value = gain x levels kept / gold, counted
  only at or above the plan's bag upgrade's value; a held piece costs no gold and counts when it is kept a level.

And whether the realm has an XP lock, from the knowledge base (client data has no NPC table to say it).
"""

from __future__ import annotations

from wowstats import craftbuffs, craftdata, prealt
from wowstats.kb import api as kbapi
from wowstats.money import price_text

MAX_LEVEL = 60
TOP = prealt.LEVELLING_TOP
# Character slots Enchanting reaches, by the plan's slot names (craftbuffs.SLOTS).
ENCHANT_SLOTS = {"Chest": 5, "Feet": 8, "Wrist": 9, "Hands": 10, "Back": 15, "Main hand": 16, "Off hand": 17}
INV_ROBE, INV_CHEST = 20, 5
OFF_HAND_INV = {"shield": prealt.INV_SHIELD, "any": prealt.INV_HELD}

F = ("value = gain x levels_kept / gold (gold = copper / 10000); gain = the piece's score - the slot's reliable "
     "free piece's (an enchant's: its stats' score, weapon damage as DPS of the main hand it goes on: points / "
     "its speed x the DPS weight), with the class's levelling weights at the bracket's top (59 "
     "for 50-60); levels_kept = from_level (the bracket's first, or the level it is worn from) to the level a "
     "later bracket's free piece or pick for the slot scores higher (an enchant: while its piece is worn), else "
     "60; counted when value >= bag_bar or held (no gold) and kept a level; per slot the counted option with the "
     "highest gain")
HOW = ("Per bracket and slot, the pick: `how` held (a character's bags or bank: mail it, unless it bound when "
       "worn), craft (made by `by`, its materials from its bags first, the rest at the house, `learn` when it "
       "doesn't know the recipe) or house (the newest scan's lowest buyout, `day` when older); `over` the reliable "
       "free piece it beats. Enchants go on the bracket's new pieces (the pick, else the free one), made by the "
       "account's best enchanter: gold = the reagents at the house, plus the recipe's price (`learn`) in the first "
       "bracket that picks it. No Enchanting enchant has an item-level floor in the client "
       "(SpellItemEnchantment ItemLevelMin 0 for each), so a level-10 piece takes any of them. "
       "runner_up: the best value of the slot's other options.")
XP_CHECKED = ("client data, checked 2026-12-26 on Forever's build 1.60.1 (wago.tools, product wowf): no spell in "
              "SpellName turns experience off, and the client's Creature table holds companions only, so it can't "
              "show an NPC either way")


def value(gain: float, kept: int, copper: int) -> float | None:
    """gain x levels kept / gold; None for a held piece (no gold)."""
    return None if not copper else round(gain * kept / (copper / 10000), 2)


def counted(v: float | None, copper: int, kept: int, bar: float | None) -> bool:
    """The buy rule (D-769): kept a level, and held (no gold), no bar, or value at least the bag bar."""
    return kept > 0 and (not copper or bar is None or (v is not None and v >= bar))


def _until(later: list[tuple[int, float]], start: int, score: float) -> int:
    return min((lv for lv, sc in later if sc > score and lv > start), default=MAX_LEVEL)


def _rank(rows: list[dict]) -> tuple[dict | None, dict | None]:
    """(the pick: the counted row with the highest gain, the cheaper on a tie; the runner-up: the best value of
    the rest, a held one first)."""
    ok = sorted((r for r in rows if r["counted"]), key=lambda r: (-r["gain"], r["copper"]))
    pick = ok[0] if ok else None
    rest = sorted((r for r in rows if r is not pick and r["levels_kept"] > 0),
                  key=lambda r: (r["copper"] != 0, -(r["value"] or 0)))
    return pick, (rest[0] if rest else None)


def gear_picks(brackets: list[dict], bar: float | None) -> list[dict]:
    """Per bracket (each {levels, cands: {slot: [option]}, base: {slot: {score, item, at, two_hand?}}}) the gear
    picks, runner-ups and the piece each slot wears (`worn`: the pick, else the free one, with its levels).
    Worked from the last bracket down: how long a piece is kept depends on what later brackets put in the slot."""
    later: dict[str, list[tuple[int, float]]] = {}
    out: list[dict] = [{} for _ in brackets]
    for i in range(len(brackets) - 1, -1, -1):
        b = brackets[i]
        lo, _hi = b["levels"]
        picks, runners, worn = [], [], {}
        for key in sorted({*b.get("cands", {}), *b.get("base", {})}):
            base = b["base"].get(key)
            floor = base["score"] if base else 0
            rows = []
            for o in b.get("cands", {}).get(key) or []:
                if o["score"] <= floor:
                    continue
                start = max(o["wear_at"], lo)
                until = _until(later.get(key, []), start, o["score"])
                kept = max(0, until - start)
                gain = round(o["score"] - floor, 1)
                v = value(gain, kept, o["copper"])
                rows.append({**o, "slot": key, "over": base["item"] if base else None, "gain": gain,
                             "from_level": start, "kept_until": until, "levels_kept": kept, "value": v,
                             "counted": counted(v, o["copper"], kept, bar), "price": price_text(o["copper"])
                             if o["copper"] else "held: no gold"})
            pick, runner = _rank(rows)
            if pick:
                picks.append(pick)
                worn[key] = {"item": pick["item"], "item_id": pick["item_id"], "inv": pick.get("inv"),
                             "from_level": pick["from_level"], "kept_until": pick["kept_until"]}
            elif base:
                start = max(base["at"] or lo, lo)
                worn[key] = {"item": base["item"], "item_id": base.get("item_id"), "inv": base.get("inv"),
                             "from_level": start,
                             "kept_until": _until(later.get(key, []), start, base["score"])}
            if runner:
                runners.append(runner)
        for key in {*b.get("base", {}), *(p["slot"] for p in picks)}:
            base = b["base"].get(key)
            if base:
                later.setdefault(key, []).append((max(base["at"] or lo, lo), base["score"]))
        for p in picks:
            later.setdefault(p["slot"], []).append((p["from_level"], p["score"]))
        picks.sort(key=lambda r: (r["copper"] != 0, -(r["value"] or 0)))
        out[i] = {"levels": b["levels"], "gear": picks, "runner_up": runners, "worn": worn}
    return out


def enchant_options(slot: str, inv: int | None, w: dict | None, who: craftdata.Who | None,
                    memo: dict | None = None, weapon: dict | None = None) -> list[dict]:
    """Every Enchanting enchant for a slot and its piece's InventoryType (a two-hander's own enchants only on a
    two-hander; an off hand only a shield or held item's), its gain with the weights `w`, its reagents at the
    house's prices and the recipe's price when the enchanter doesn't know it (learn_copper). Only those with a
    gain, priced reagents and a way to learn them in the data. `weapon`: the main hand's item info, so weapon damage
    counts at its own speed and hand (wowstats.gear.weights.weapon_damage_weight)."""
    sid = ENCHANT_SLOTS.get(slot)
    if sid is None or w is None or (sid == 17 and inv not in (prealt.INV_SHIELD, prealt.INV_HELD)):
        return []
    ref = craftdata.reference()
    stats_of = ref.get("enchant_stats") or {}
    memo = {} if memo is None else memo
    rank = (who.ranks.get(craftbuffs.ENCHANTING) or 0) if who else 0
    rows = []
    for sp, e in (ref.get("enchants") or {}).items():
        if sid not in e["slots"] or (e.get("two_hand") and inv != prealt.INV_TWO_HAND):
            continue
        if e.get("inv") and inv is not None and inv not in e["inv"] and not (inv == INV_ROBE and INV_CHEST in e["inv"]):
            continue
        st = (stats_of.get(str(e["e"])) or {}).get("stats")
        gain = craftbuffs.score(st, w, weapon if sid == 16 else None) or 0
        if not st or gain <= 0:
            continue
        if sp not in memo:
            memo[sp] = _enchant_cost(sp, who, rank)
        cost = memo[sp]
        if cost is None:
            continue
        rows.append({"enchant": cost["name"], "spell_id": int(sp), "line": craftbuffs.words(st),
                     "gain": round(gain, 2), **{k: v for k, v in cost.items() if k != "name"}})
    return rows


def _enchant_cost(sp: str, who: craftdata.Who | None, rank: int) -> dict | None:
    r = craftdata.recipe(sp) or {}
    if who is None:
        return None
    _mats, reagents = craftbuffs._mats(r, who, where=False)
    if reagents is None:
        return None
    known = who.knows(craftbuffs.ENCHANTING, sp)
    learn = None if known else craftbuffs._learn(craftbuffs.ENCHANTING, int(sp), who)
    sel = (learn or {}).get("selected") or {}
    need = (learn or {}).get("skill")
    if not known and (not sel or sel.get("copper") is None and sel.get("kind") != "drop"):
        return None  # no way to learn it in the data, or one with no price
    learn_c = 0 if known else (sel.get("copper") or 0)
    can = bool(known) or (need is not None and need <= rank)
    return {"name": r.get("name"), "reagents_copper": reagents, "learn_copper": learn_c,
            **({"learn": {k: sel[k] for k in ("kind", "copper", "npc", "pattern", "zone", "pct", "creature")
                          if sel.get(k) is not None}, "needs_skill": need} if not known else {}),
            **({} if can else {"by": "another enchanter: the account's best Enchanting is below the recipe's skill"})}


def enchant_picks(gear: list[dict], cls: str, spec_key: str | None, who: craftdata.Who | None, bar: float | None,
                  weights=None) -> list[dict]:
    """Per bracket, the enchants for the pieces that start in it (`worn` new since the bracket before), by the
    buy rule; the levels kept are its piece's. The gold is the reagents, plus the recipe's price in the first
    bracket that picks it (learnt once). `weights(level)`: the class's levelling weights (default
    gear.weights.weights_for in the Leveling mode)."""
    from wowstats.gear import refdata as gearrefdata

    if weights is None:
        from wowstats.gear import weights as gearweights

        def weights(level):
            return gearweights.weights_for(gearrefdata.reference(), cls, spec_key or "", "lvl", level)[0]

    memo: dict = {}
    out, before, learnt = [], {}, set()
    for b in gear:
        lo, hi = b["levels"]
        w = weights(min(hi, TOP))
        picks, runners = [], []
        for slot, piece in sorted(b["worn"].items()):
            if before.get(slot) == piece["item"]:
                continue  # the piece the bracket before enchanted
            start, until = piece["from_level"], piece["kept_until"]
            kept = max(0, until - start)
            rows = []
            weapon = gearrefdata.reference().item(piece["item_id"]) if slot == "Main hand" and piece.get("item_id") \
                else None
            for o in enchant_options(slot, piece.get("inv"), w, who, memo, weapon):
                o = dict(o)
                learn_c = o.pop("learn_copper")
                if o["spell_id"] in learnt:
                    learn_c = 0
                    o.pop("learn", None)
                    o.pop("needs_skill", None)
                c = o["reagents_copper"] + learn_c
                v = value(o["gain"], kept, c)
                rows.append({**o, "copper": c, "slot": slot, "on": piece["item"], "from_level": start,
                             "kept_until": until, "levels_kept": kept, "value": v, "counted": counted(v, c, kept, bar),
                             "price": price_text(c)})
            pick, runner = _rank(rows)
            if pick:
                picks.append(pick)
                learnt.add(pick["spell_id"])
            if runner:
                runners.append(runner)
        before = {k: p["item"] for k, p in b["worn"].items()}
        picks.sort(key=lambda r: -(r["value"] or 0))
        out.append({"levels": b["levels"], "enchants": picks, "runner_up": runners})
    return out


def xp_lock() -> dict:
    """Whether the realm lets a character stop gaining experience: the knowledge base's realm rule on it (client
    data has no NPC table to show an Experience Eliminator either way), in one line."""
    rows = [r for r in kbapi.by_subject(["game:realm_rules"]).get("rows") or []
            if r.get("attribute") == "available" and "experience" in str(r.get("effect") or "").lower()]
    src = {}
    if rows:
        r = rows[0]
        src = {k: r.get(k) for k in ("id", "effect", "quote", "source_url", "source_type", "date", "confidence")}
        if str(r.get("new")).lower() == "false":
            eff = str(r.get("effect") or "")
            say = (f"No XP lock: {eff[:1].lower() + eff[1:]} ({r.get('source_type')}, {r.get('date')}). A twink "
                   "levels out of its bracket's gear like any alt, so the picks count only the levels each "
                   "piece is kept.")
            avail = False
        else:
            say = f"The KB says an XP lock exists ({r.get('effect')}); where and its cost aren't in the data."
            avail = True
    else:
        say, avail = "Unknown: the knowledge base has no realm rule on an XP lock.", None
    return {"available": avail, "say": say, **({"source": src} if src else {}), "client_data": XP_CHECKED}


def plan(gear: dict, cls: str, enchanter: craftdata.Who | None, enchanter_name: str | None, bar: float | None,
         bar_f: str, crafters: list[dict]) -> dict:
    """The twink part: gear and enchant picks per bracket from the gear section's `_twink` lists (taken out of
    it here), their gold by bracket and in all, and the XP lock line."""
    raw = []
    spec_key = None
    for b in gear.get("by_bracket") or []:
        tw = b.pop("_twink", None) or {}
        spec_key = spec_key or tw.get("spec_key")
        raw.append({"levels": b["levels"], "cands": tw.get("cands") or {}, "base": tw.get("base") or {}})
    if not raw:
        return {"unknown": gear.get("unknown") or "no gear advice for the class", "xp_lock": xp_lock()}
    g = gear_picks(raw, bar)
    e = enchant_picks(g, cls, spec_key, enchanter, bar)
    by, total = [], 0
    for gb, eb in zip(g, e, strict=True):
        gc = sum(r["copper"] for r in gb["gear"])
        ec = sum(r["copper"] for r in eb["enchants"])
        total += gc + ec
        by.append({"levels": gb["levels"], "gear": gb["gear"], "enchants": eb["enchants"],
                   "runner_up": gb["runner_up"] + eb["runner_up"], "gear_copper": gc, "enchants_copper": ec,
                   "copper": gc + ec, "gold": price_text(gc + ec) or "0c",
                   "f": f"gear {gc} + enchants {ec} = {gc + ec} copper"})
    return {"crafters": crafters, "enchanter": enchanter_name, "bag_bar": bar, "bag_bar_f": bar_f, "f": F,
            "how": HOW, "by_bracket": by, "total_copper": total, "total": price_text(total) or "0c",
            "total_f": " + ".join(str(b["copper"]) for b in by) + f" = {total} copper (each bracket's picks)",
            "xp_lock": xp_lock(),
            "authority": "client data (items, binding, enchant stats); guide and datamined (free pieces' "
                         "sources); the account's own data (prices, bags, recipes); knowledge base (XP lock)"}


def _line(r: dict, what: str) -> str:
    by = f" by {r['by']}" if r.get("by") and r.get("how") in ("held", "craft") else ""
    how = f" ({r['how']}{by})" if r.get("how") else ""
    return f"{r['slot']}: {r[what]} {r['price']}{how} +{r['gain']}x{r['levels_kept']}lv"


def summary(t: dict, top: int = 4) -> dict:
    """The twink part in short: per bracket its gold and the best `top` gear picks and enchants by value (held
    first), each "slot: item price (how) +gain x levels kept"; every pick in section twink."""
    if not isinstance(t.get("by_bracket"), list):
        return t
    return {"by_bracket": [{"levels": b["levels"], "gold": b["gold"], "copper": b["copper"],
                            "gear": [_line(r, "item") for r in b["gear"][:top]],
                            "enchants": [_line(r, "enchant") for r in b["enchants"][:top]],
                            "picks": f"{len(b['gear'])} gear, {len(b['enchants'])} enchants"} for b in t["by_bracket"]],
            "total": t["total"], "total_copper": t["total_copper"], "bag_bar": t["bag_bar"],
            "xp_lock": t["xp_lock"]["say"], "enchanter": t.get("enchanter"),
            "how": "per bracket the best picks by value (gain x levels kept / gold, held first), \"slot: item price "
                   "(how) +gain x levels kept\"; every pick, its runner-up and formula: section twink"}
