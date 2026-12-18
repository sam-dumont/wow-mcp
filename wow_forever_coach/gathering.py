"""The gathering professions: what the character's skill gathers now, what
the next skill opens, and what the gathered goods are worth at its house.

Herbalism, Mining and Skinning by the knowledge base's gathering rules
(gather.herbalism.node_skill, gather.mining.node_skill: the skill a node asks
and the colour offsets; gather.skinning.required_skill: the skill a creature's
level asks), each with its source; the scarce materials a node or a skin may
also give (scarce.materials); the trainer ranks from the trainer table
(wow_forever_coach.trainers); prices from the latest auction scan of the character's
house (craftdata.unit_price). Fishing has no gathering rule in the knowledge
base: its answer says so. Nothing here is a route: where the nodes grow is
not in our data, and the answer says that too.
"""

from __future__ import annotations

from wow_forever_coach import craftdata, crafting, forever
from wow_forever_coach.kb import rules as kbrules

HERBALISM, MINING, FISHING, SKINNING = 182, 186, 356, 393
NAMES = {HERBALISM: "Herbalism", MINING: "Mining", FISHING: "Fishing", SKINNING: "Skinning"}
LINES = {v.lower(): k for k, v in NAMES.items()}
NODE_RULES = {HERBALISM: "gather.herbalism.node_skill", MINING: "gather.mining.node_skill"}
SKIN_RULE = "gather.skinning.required_skill"
SCARCE_RULE = "scarce.materials"
NOT_PLACED = ("Where the nodes grow and which creatures can be skinned are not in our data (the Codex has no loot "
              "window for gathering): no zone is named here.")

_by_name: dict[str, int] | None = None


def line_of(profession) -> int | None:
    if isinstance(profession, int):
        return profession if profession in NAMES else None
    return LINES.get(str(profession or "").strip().lower())


def rank_of(sheet: dict, line: int) -> tuple[int | None, int | None]:
    """(skill, cap) of a gathering line from the character sheet's professions; (None, None) when it isn't
    there."""
    for p in sheet.get("professions") or []:
        if (p.get("skill_id") == line or str(p.get("name") or "").strip().lower() == NAMES[line].lower()) \
                and isinstance(p.get("rank"), (int, float)):
            cap = p.get("max_rank")
            return int(p["rank"]), int(cap) if isinstance(cap, (int, float)) else None
    return None, None


def item_id(name: str) -> int | None:
    """The item a gathered good is, by its exact name in forever-db's items (the lowest id when two share it)."""
    global _by_name
    if _by_name is None:
        idx: dict[str, int] = {}
        for i, n in (forever.data().get("items") or {}).items():
            k = str(n).lower()
            if str(i).isdigit() and (k not in idx or int(i) < idx[k]):
                idx[k] = int(i)
        _by_name = idx
    return _by_name.get(name.lower())


def _goods(line: int, node: str) -> str | None:
    """The good a node gives, by name: the herb is its node; a vein gives its ore ("Iron" -> Iron Ore, "Rich
    Thorium" -> Thorium Ore when no "Rich Thorium Ore" exists)."""
    if line == HERBALISM:
        return node if item_id(node) else None
    for name in (f"{node} Ore", f"{node.split(' ', 1)[-1]} Ore"):
        if item_id(name):
            return name
    return None


def colour(rank: int, need: int, offsets: dict) -> str:
    """The node's colour at this skill (the rule's offsets): orange, yellow, green, grey, or red (not yet)."""
    if rank < need:
        return "red"
    gap = rank - need
    return ("orange" if gap < offsets.get("yellow", 0) else "yellow" if gap < offsets.get("green", 0)
            else "green" if gap < offsets.get("grey", 0) else "grey")


def _price(name: str | None, who) -> dict | None:
    i = item_id(name) if name else None
    p = craftdata.unit_price(i, who) if i and who is not None else None
    if not p or p.get("from") != "ah":
        return {"item_id": i} if i else None
    return {"item_id": i, "unit_copper": p["copper"], "price_seen": crafting.days_words(p.get("days_ago"))}


def skin_skill(mob_level: int) -> int:
    """The skill a creature of this level asks (gather.skinning.required_skill's formula)."""
    return 1 if mob_level <= 10 else (mob_level - 10) * 10 if mob_level <= 20 else mob_level * 5


def _cite(rule: dict, name: str) -> dict:
    return {"rule": name, **{k: rule.get(k) for k in ("source_url", "source_type", "confidence", "date")
                             if rule.get(k)}}


def answer(line: int, rank: int | None, cap: int | None, who=None) -> dict:
    """The gathering part of a professions answer for one line."""
    out: dict = {"profession": NAMES[line], "skill": rank, "cap": cap, "gathering": True}
    if rank is None:
        out["why"] = "the character doesn't have it on its sheet (or the sheet is older than the training)"
    r = rank or 0
    if line in NODE_RULES:
        rule = kbrules.static_rule(NODE_RULES[line]) or {}
        nodes, offs = rule.get("value") or {}, rule.get("colour_offsets") or {}
        rows = []
        for node, need in sorted(nodes.items(), key=lambda kv: (kv[1], kv[0])):
            good = _goods(line, node)
            rows.append({"node": node, "skill": need, "colour": colour(r, need, offs),
                         **({"gives": good} if good and good != node else {}),
                         **({"price": pr} if (pr := _price(good, who)) else {})})
        out["nodes"] = {"now": [x for x in rows if x["colour"] in ("orange", "yellow", "green")],
                        "next": [x for x in rows if x["colour"] == "red"][:3],
                        "grey": [x["node"] for x in rows if x["colour"] == "grey"],
                        "colours": "orange: a skill point every time; yellow: often; green: rarely; grey: never "
                                   "(the rule's offsets); red: not yet", **_cite(rule, NODE_RULES[line])}
        if not nodes:
            out["nodes"]["why"] = f"the knowledge base's {NODE_RULES[line]} isn't loaded"
    elif line == SKINNING:
        rule = kbrules.static_rule(SKIN_RULE) or {}
        top = max((lv for lv in range(1, 64) if skin_skill(lv) <= r), default=None)
        nxt = next((lv for lv in range(1, 64) if skin_skill(lv) > r), None)
        out["creatures"] = {"skins_up_to_level": top, "formula": rule.get("formula"),
                            **({"next_level": nxt, "next_level_skill": skin_skill(nxt)} if nxt else {}),
                            **_cite(rule, SKIN_RULE)}
    else:
        out["why_no_rule"] = (f"The knowledge base has no gathering rule for {NAMES[line]} on Forever: what it "
                              "catches at a skill is not in our data.")
    scarce = kbrules.static_rule(SCARCE_RULE) or {}
    extra = (scarce.get("value") or {}).get(NAMES[line]) or []
    if extra:
        out["scarce"] = {"materials": [{**{k: x[k] for k in ("name", "tier", "nodes") if x.get(k)},
                                        **({"price": pr} if (pr := _price(x.get("name"), who)) else {})}
                                       for x in extra],
                         "how": scarce.get("drop_mechanic"), **_cite(scarce, SCARCE_RULE)}
    out["where"] = NOT_PLACED
    return out
