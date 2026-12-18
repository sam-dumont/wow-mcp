"""An item as the advice shows it (_item_out, its type and effect), and how
an upgrade is had: held, bought, crafted or a plan (acquisition).
"""

from __future__ import annotations

from wow_forever_coach import (
    forever,
    itemeffects,
)
from wow_forever_coach.gear.refdata import Reference
from wow_forever_coach.gear.sources import pvp_words, rep_words, source_effort
from wow_forever_coach.gear.tables import HELD, SOME
from wow_forever_coach.gear.weights import stat_weight


def effect_note(info: dict | None, w: dict | None, as_offhand: bool = False) -> dict:
    """{"effect": the item card's line} for an item with a proc or on-use effect, else {}:
    the value of the hand it is scored in, and only the stats these weights count."""
    if not (info and info.get("effect") and w):
        return {}
    v = itemeffects.value(info["effect"], w.get("_spec"), as_offhand, w.get("_fights"), w.get("_level"))
    return {"effect": itemeffects.note(v, lambda k: stat_weight(w, k))}


# What kind of weapon or armour an item is, by (ItemClass, ItemSubClass): the
# client's ItemSubClass names (DisplayName_lang; VerboseName_lang for the one-
# and two-handed pair) at Forever 1.60.1.71309, lower-cased. A rogue's main
# hand turns on "dagger" (Tail Spike, 2026-12-08). Rings, necks, trinkets
# and cloaks' "Miscellaneous" aren't a type.
ITEM_TYPES = {
    (2, 0): "one-handed axe", (2, 1): "two-handed axe", (2, 2): "bow", (2, 3): "gun", (2, 4): "one-handed mace",
    (2, 5): "two-handed mace", (2, 6): "polearm", (2, 7): "one-handed sword", (2, 8): "two-handed sword",
    (2, 10): "staff", (2, 11): "one-handed exotic", (2, 12): "two-handed exotic", (2, 13): "fist weapon",
    (2, 15): "dagger", (2, 16): "thrown", (2, 17): "spear", (2, 18): "crossbow", (2, 19): "wand",
    (2, 20): "fishing pole", (4, 1): "cloth", (4, 2): "leather", (4, 3): "mail", (4, 4): "plate",
    (4, 6): "shield", (4, 7): "libram", (4, 8): "idol", (4, 9): "totem",
}


def item_type(info: dict | None) -> str | None:
    """ITEM_TYPES of an item table entry: "dagger", "plate"; None when it has none."""
    return ITEM_TYPES.get(((info or {}).get("class"), (info or {}).get("subclass")))


def _item_out(ref: Reference, item_id: int, info: dict | None, name: str | None = None,
              w: dict | None = None, as_offhand: bool = False) -> dict:
    names = ref.data.get("names") or {}
    # A held item may have no source in Polestar's data, so no name there.
    # A likely suffix (likely_suffix) is a score, not stats to show: the
    # item's own stats then, and random_suffix says its score is a guess.
    likely = bool(info and info.get("suffix") == "likely")
    shown = ref.item(item_id) if likely else info
    return {"item_id": item_id, "name": name or names.get(str(item_id)) or forever.item_name(item_id),
            "quality": info.get("quality") if info else None, "item_level": info.get("ilvl") if info else None,
            "req_level": (info.get("req") or None) if info else None,
            **({"type": tp} if (tp := item_type(info)) else {}),
            "stats": dict(shown.get("stats") or {}) if shown else {}, "random_suffix": likely,
            **({"conditional": shown["conditional"]} if shown and shown.get("conditional") else {}),
            **effect_note(info, w, as_offhand)}


def _r(v, n=1):
    return None if v is None else round(v, n)


def is_held(u: dict) -> bool:
    """An upgrade the character already has in its bags or bank, with the
    other hand's part too when it is a weapon setup."""
    w = u.get("with") or {}
    partner = w.get("kind") != "get" or all(s.get("kind") in HELD for s in w.get("sources") or [{}])
    return bool(u.get("sources")) and u["sources"][0].get("kind") in HELD and partner


def on_sale(u: dict) -> bool:
    """An upgrade the auction house sells now (wow_forever_coach.ahsource)."""
    return any(s.get("kind") == "ah" for s in u.get("sources") or [])


def needs_partner(u: dict) -> bool:
    """The displayed weapon gain requires another item absent from recorded holdings."""
    w = u.get("with") or {}
    return w.get("kind") == "get" and not any(s.get("kind") in HELD for s in w.get("sources") or ())


def affordable_listing(u: dict) -> dict | None:
    return next((s for s in u.get("sources") or () if s.get("kind") == "ah" and s.get("price_copper")
                 and s.get("affordable") is True and s.get("seen_days_ago") in (0, 1)), None)


def unmet_gate(u: dict) -> dict | None:
    """The reputation or PvP rank source the item's vendor sells behind, when
    the character doesn't hold it or no record says so (`met` not True): a
    quartermaster's price is no buy until then (Rumpled Kilt, Ratchet
    Friendly, 2026-12-08)."""
    return next((s for s in u.get("sources") or () if s.get("kind") in ("pvp", "reputation")
                 and s.get("met") is not True), None)


def gate_text(g: dict) -> str:
    """The gate unmet_gate() found, in words: what to hold and where the character stands."""
    if g["kind"] == "reputation":
        return f"{g.get('standing') or 'a standing'} with {g.get('name') or 'a faction'}{rep_words(g)}"
    rank = f"at PvP rank {g['rank']}" if g.get("rank") is not None else "at a PvP rank the data doesn't name"
    return rank + pvp_words(g)


def acquisition(u: dict, level: int | None, money: int | None = None) -> dict:
    """What realizes the displayed gain. Wear level and the score of a possible setup stay separate."""
    if u.get("now") is False or (level is not None and (u.get("level") or 0) > level):
        return {"kind": "level", "immediate": False}
    if needs_partner(u):
        return {"kind": "pair", "immediate": False, "requires_item": u["with"].get("name"),
                "requires_item_id": u["with"].get("item_id")}
    sources = u.get("sources") or []
    if is_held(u):
        return {"kind": sources[0]["kind"], "immediate": True}
    for s in sources:
        if s.get("kind") == "craft" and s.get("can_make"):
            p = s.get("plan") or {}
            mats = p.get("materials") or {}
            if mats.get("counts_known") and mats.get("items") and mats["covered"] == mats["items"]:
                return {"kind": "craft", "immediate": True, "cost_copper": 0}
    priced = []
    if listing := affordable_listing(u):
        priced.append((listing["price_copper"], "ah"))
    if money is not None and not unmet_gate(u):
        priced.extend((s["price_copper"], "vendor") for s in sources if s.get("kind") == "vendor"
                      and s.get("price_copper") and s["price_copper"] <= money and source_effort(s) <= SOME)
    if priced:
        price, kind = min(priced)
        return {"kind": kind, "immediate": True, "cost_copper": price}
    return {"kind": "plan", "immediate": False}


def label_acquisition(u: dict, level: int, money: int | None) -> None:
    u["acquisition"] = acquisition(u, level, money)
    if needs_partner(u):
        # The listing pays for one part. The other part's points cannot be bought at that price.
        for s in u.get("sources") or ():
            if s.get("kind") == "ah":
                s["gain_per_gold"] = None


def action_order(u: dict) -> tuple:
    """Owned upgrades first. For immediate acquisitions, compare gain per copper spent."""
    a = u.get("acquisition") or acquisition(u, None)
    if a["kind"] in HELD:
        return (0, -(u.get("gain") or 0))
    if a["immediate"]:
        price = a.get("cost_copper") or 0
        gain = u.get("gain") or 0
        return (1, bool(price), -(gain / price if price else gain), -gain)
    return (3,) if a["kind"] in ("pair", "level") else (2,)
