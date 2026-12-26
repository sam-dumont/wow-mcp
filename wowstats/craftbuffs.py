"""What a profession at its cap still has to give: the recipes not learned
yet with what each made thing does (a food's Well Fed buff, from the client's
spell effects), where to learn it and where its reagents drop; and for an
Enchanter, the best enchant for each worn slot by the character's own gear
weights, made or bought.

The stats are data/craft-reference.json's `buffs`, `enchants` and
`enchant_stats` (tools/craft_reference/export.py: SpellEffect auras,
SpellItemEnchantment, SpellEquippedItems at the client build it names),
in the gear weights' stat keys, so one score (wowstats.gear.weights.score_with)
ranks an item, a food and an enchant alike."""

from __future__ import annotations

from wowstats import craftdata, crafting, farm
from wowstats.gear import weights as gearweights

ENCHANTING, COOKING = 333, 185
# Character slots Enchanting reaches (wowstats.insights.ENCHANTABLE).
SLOTS = {2: "Neck", 5: "Chest", 8: "Feet", 9: "Wrist", 10: "Hands", 15: "Back", 16: "Main hand", 17: "Off hand"}
TWO_HAND_INV = 17
WORDS = {"str": "Strength", "agi": "Agility", "sta": "Stamina", "int": "Intellect", "spi": "Spirit",
         "sp": "spell damage", "heal": "healing", "mp5": "mana per 5 s", "hp5": "health per 5 s",
         "ap": "attack power", "rap": "ranged attack power", "crit": "% critical strike",
         "spellCrit": "% spell critical strike", "hit": "% hit", "spellHit": "% spell hit", "dodge": "% dodge",
         "parry": "% parry", "block": "% block", "defense": "Defense", "armor": "armor", "wpndmg": "weapon damage",
         "blockValue": "block value", "spHoly": "Holy damage", "spFire": "Fire damage",
         "spNature": "Nature damage", "spFrost": "Frost damage", "spShadow": "Shadow damage",
         "spArcane": "Arcane damage"}
SOURCE = "client spell effects (data/craft-reference.json buffs/enchants, wago.tools {build})"


def source() -> str:
    return SOURCE.format(build=((craftdata.reference().get("source") or {}).get("client_tables") or {}).get("build"))


def words(stats: dict | None) -> str | None:
    """'+15 Intellect, +5 Spirit' (and what the weights don't score, as the client names it)."""
    if not stats:
        return None
    parts = [f"+{v:g} {WORDS.get(k, k)}" if not WORDS.get(k, "").startswith("%") else f"+{v:g}{WORDS[k]}"
             for k, v in stats.items() if k != "other"]
    return ", ".join(parts + list(stats.get("other") or [])) or None


def score(stats: dict | None, w: dict | None, weapon: dict | None = None) -> float | None:
    """The stats' worth with the gear weights (wowstats.gear.weights.score_with); None without weights. `weapon`:
    the item info of the weapon an enchant goes on, so its weapon damage counts at that weapon's speed."""
    if w is None or not stats:
        return None
    st = {k: v for k, v in stats.items() if k != "other"}
    return round(gearweights.score_with({"stats": st, "inv": 0}, w, standalone=False, weapon=weapon), 2)


def buff(item_id) -> dict | None:
    b = (craftdata.reference().get("buffs") or {}).get(str(item_id))
    return {"name": b.get("name"), "stats": b["stats"], "line": words(b["stats"])} if b else None


def drops(item_id: int, limit: int = 2) -> list[dict]:
    """Where a reagent drops, best rate seen on Forever first (wowstats.farm's data, its sources named)."""
    ref = farm.reference()
    r = (ref.get("reagents") or {}).get(str(item_id))
    if not r:
        return []
    npcs, zones = ref.get("npcs") or {}, ref.get("zones") or {}
    rows = []
    for d in r.get("drops") or []:
        n = npcs.get(str(d["npc"])) or {}
        if not farm._seen(d) or not n.get("name") or not (n.get("maps") or n.get("instance") or d.get("instance")):
            continue
        maps = sorted((n.get("maps") or {}).items(), key=lambda kv: -(kv[1] or 0))
        rows.append({"creature": n.get("name"), "levels": n.get("level"),
                     "zone": zones.get(maps[0][0]) if maps else (d.get("instance") or n.get("instance")),
                     "pct": d.get("pct"),
                     "src": d.get("src")})
    rows.sort(key=lambda x: (x["pct"] is None, -(x["pct"] or 0)))
    seen, out = set(), []
    for x in rows:  # one creature once, at its best measure
        if x["creature"] not in seen:
            seen.add(x["creature"])
            out.append(x)
    return out[:limit]


def _mats(r: dict, who: craftdata.Who, where: bool = True) -> tuple[list[dict], int | None]:
    mats, total = crafting._material_quotes(r["r"], who)
    out = []
    for m in mats:
        held = sum(who.quantity(k, m["item_id"]) or 0 for k in ("bags", "bank"))
        got = drops(m["item_id"]) if where else []
        out.append({"item": m["item"], "item_id": m["item_id"], "count": m["count"], "held": held,
                    "unit_copper": m["unit_copper"], "price_from": m["source"],
                    **({"drops": got} if got else {})})
    return out, total


def _learn(line: int, spell: int, who: craftdata.Who) -> dict:
    """The selected way to learn a recipe and every other: trainer, vendor (price, who), drop, auction house."""
    st = crafting.recipe_state(line, spell, who)
    keep = ("kind", "skill", "copper", "pattern", "pattern_item_id", "npc", "price", "source", "seen_day",
            "zone", "area", "pct", "creature", "reputation", "standing_words", "bind_on_pickup")

    def brief(p):
        out = {k: p[k] for k in keep if p.get(k) is not None}
        if p.get("vendors"):
            v = p["vendors"][0]
            out["vendor"] = {k: v.get(k) for k in ("npc", "npc_id", "zone", "copper") if v.get(k) is not None}
        return out

    if not st["selected"] and st.get("pattern_item_id"):
        # A pattern no seller, drop record or auction scan in our data names: its item and skill, said so.
        return {"selected": {"kind": "pattern", "pattern": st["pattern"], "pattern_item_id": st["pattern_item_id"],
                             "skill": st["pattern_skill"], "bind_on_pickup": st["pattern_bop"],
                             "where": "no vendor, drop or auction scan of it in our data"},
                "other_ways": [], "skill": st["pattern_skill"]}
    return {"selected": brief(st["selected"]) if st["selected"] else None,
            # A pattern whose item asks no skill (RequiredSkillRank 0) says nothing of the skill: unknown.
            "other_ways": [brief(p) for p in st["where"][1:4]], "skill": st["selected"].get("skill") or None}


def to_learn(line: int, who: craftdata.Who, w: dict | None, limit: int) -> dict:
    """The line's recipes the character doesn't know: for a food or drink its buff and the buff's worth with
    the gear weights, the way to learn it, the reagents (held, price, where they drop). Best buff first, then
    the skill it needs. Without a recipe list nothing can be said unknown: `why`."""
    known = who.known.get(line)
    if known is None:
        return {"why": "no recipe list for this profession: open its window once with Altoholic on, then log out"}
    rows = []
    for sp, r in (craftdata.reference().get("recipes") or {}).items():
        if r.get("p") != line or int(sp) in known or not r.get("i") or r.get("auto"):
            continue
        b = buff(r["i"])
        learn = _learn(line, int(sp), who)
        if learn["selected"] is None:
            continue
        mats, cost = _mats(r, who)
        rows.append({"recipe": r.get("name"), "spell_id": int(sp), "item_id": r["i"],
                     **({"buff": b, "buff_score": score(b["stats"], w)} if b else {}),
                     "needs_skill": learn["skill"], "learn": learn["selected"],
                     **({"other_ways": learn["other_ways"]} if learn["other_ways"] else {}),
                     "reagents": mats, "reagents_copper": cost})
    rows.sort(key=lambda x: (-(x.get("buff_score") or 0), x["needs_skill"] or 999, x["recipe"] or ""))
    return {"count": len(rows), "recipes": rows[:limit],
            "order": "the buff's worth with your gear weights first, then the skill the recipe needs",
            "buff_source": source()}


def _worn(sheet: dict) -> dict[int, dict]:
    return {i["slot"]: i for i in sheet.get("items") or [] if isinstance(i, dict) and i.get("slot") in SLOTS
            and i.get("item_id")}


def own_enchants(sheet: dict, worn_infos: dict, w: dict | None, who: craftdata.Who, limit: int = 5) -> dict:
    """Per worn slot Enchanting reaches, the enchants that beat the one on it with the gear weights: each with
    its stats, the gain, whether it is known, the skill and the way to learn it, the reagents at the house's
    prices, gain per gold, and the skill-up chance at the current rank. An enchant the character can't make
    (not known, its skill above the rank or no way to learn it) is one to buy from another enchanter: the
    reagents and a tip. `best`: the top gains per gold over every slot."""
    if w is None:
        return {"why": "no gear weights for the character's class and spec: the enchants can't be ranked"}
    ref = craftdata.reference()
    stats_of, rank = ref.get("enchant_stats") or {}, who.ranks.get(ENCHANTING) or 0
    worn = _worn(sheet)
    slots, every = [], []
    for slot, it in sorted(worn.items()):
        inv = (worn_infos.get(slot) or {}).get("inv")
        if slot == 17 and inv not in (14, 23):
            continue  # an off-hand weapon: Enchanting's off-hand rules are a shield's or a held item's
        cur_id = it.get("enchant_id")
        cur = stats_of.get(str(cur_id)) if cur_id else None
        weapon = worn_infos.get(slot) if slot == 16 else None  # the main hand's own speed for weapon damage
        cur_score = score(cur["stats"], w, weapon) if cur else 0.0
        cands = []
        for sp, e in (ref.get("enchants") or {}).items():
            if slot not in e["slots"] or (e.get("two_hand") and inv != TWO_HAND_INV):
                continue
            if e.get("inv") and inv is not None and inv not in e["inv"] and not (inv == 20 and 5 in e["inv"]):
                continue
            st = (stats_of.get(str(e["e"])) or {}).get("stats")
            gain = (score(st, w, weapon) or 0) - (cur_score or 0)
            if not st or gain <= 0:
                continue
            r = craftdata.recipe(sp)
            mats, cost = _mats(r, who, where=False)  # dusts and essences: disenchanted, not dropped
            known = who.knows(ENCHANTING, sp)
            learn = _learn(ENCHANTING, int(sp), who)
            need = learn["skill"]
            can = bool(known) or (need is not None and need <= rank and learn["selected"] is not None)
            pct = round(100 * crafting.chance(rank, r["y"], r["g"]), 1) if rank < r["g"] else 0
            row = {"enchant": r.get("name"), "spell_id": int(sp), "stats": st, "line": words(st),
                   "gain": round(gain, 2), "known": known, "needs_skill": need,
                   "you_can_make": can, "reagents": mats, "reagents_copper": cost,
                   "gain_per_gold": round(gain / (cost / 10000), 2) if cost else None,
                   "skill_up_pct_now": pct, "yellow": r["y"], "grey": r["g"]}
            if not known:
                row["learn"] = learn["selected"]
                if learn["other_ways"]:
                    row["other_ways"] = learn["other_ways"]
            if not can:
                row["buy_from"] = ("another enchanter: bring the reagents and a tip (no enchant is sold on the "
                                   "auction house)")
            cands.append(row)
        cands.sort(key=lambda x: -x["gain"])
        slots.append({"slot": SLOTS[slot], "item": it.get("name"), "item_id": it["item_id"],
                      "current": ({"enchant_id": cur_id, "name": cur["name"], "line": words(cur["stats"]),
                                   "score": cur_score} if cur else
                                  {"enchant_id": cur_id, "name": None} if cur_id else None),
                      "better": cands[:limit], "better_count": len(cands)})
        every += [{**c, "slot": SLOTS[slot]} for c in cands]
    best = sorted((c for c in every if c["gain_per_gold"] is not None), key=lambda c: -c["gain_per_gold"])
    return {"weights": w.get("_spec"), "level": w.get("_level"), "skill": rank,
            "slots": slots, "best_per_gold": [{k: c[k] for k in ("slot", "enchant", "line", "gain", "known",
                                                                 "you_can_make", "needs_skill", "reagents_copper",
                                                                 "gain_per_gold", "skill_up_pct_now")}
                                              for c in best[:limit]],
            "how": "gain: the enchant's stats less the one on the slot, with the gear weights; gain_per_gold: "
                   "gain over the reagents' gold at your house. skill_up_pct_now: the chance of a point now "
                   "(0: grey). you_can_make false: buy it from another enchanter (buy_from).",
            "stats_source": source()}
