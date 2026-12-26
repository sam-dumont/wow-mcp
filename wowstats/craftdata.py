"""The crafting reference (data/craft-reference.json, tools/craft_reference/,
with the knowledge base's learning and Merchant's Favor documents), the
profession lines, and what the character brings to a craft (Who) with the
prices it pays: a vendor's, else its own auction house's.

Crafting, Merchant's Favor and the trainers all read these, so they sit
below all three: crafting imports favor and trainers, never the reverse.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from wowstats import forever, kbcache
from wowstats.kb import api

_HERE = Path(__file__).resolve().parent


BUNDLED = (_HERE / "data" / "craft-reference.json", _HERE.parent / "data" / "craft-reference.json")


NAMES = {129: "First Aid", 164: "Blacksmithing", 165: "Leatherworking", 171: "Alchemy", 185: "Cooking",
         186: "Mining", 197: "Tailoring", 202: "Engineering", 333: "Enchanting"}


LINES = {v.lower(): k for k, v in NAMES.items()}


_lock = threading.Lock()


_ref: dict | None = None


def _drop_reference() -> None:
    global _ref
    with _lock:
        _ref = None


kbcache.register(_drop_reference)


def reference() -> dict:
    """The craft data, or {} when the file isn't there (every answer then
    says it can't price a craft)."""
    global _ref
    with _lock:
        if _ref is None:
            p = next((p for p in BUNDLED if p.exists()), None)
            _ref = json.loads(p.read_text(encoding="utf-8")) if p else {}
            pats: dict[int, list[int]] = {}
            for item, (spell, _req) in (_ref.get("patterns") or {}).items():
                pats.setdefault(int(spell), []).append(int(item))
            _ref["_observations"] = api.document("professions/learning.json") or {}
            merchants, offers = {}, {}
            if isinstance(fav := api.document("professions/favor.json"), dict):
                offers = fav
                for vendor in offers["vendors"]:
                    for item, cost in vendor["offers"].items():
                        merchants[int(item), vendor["side"]] = {
                            **{k: vendor[k] for k in ("npc_id", "npc", "area", "x", "y")},
                            "price": f"{cost} Merchant's Favor", "source": offers["source"], "via": "foreverdb"}
            _ref["_favor"] = merchants
            _ref["_favor_doc"] = offers
            _ref["_teaches"] = pats
            _ref["_bop"] = set(_ref.get("bop") or [])
        return _ref


def line_of(profession) -> int | None:
    if isinstance(profession, int):
        return profession if profession in NAMES else None
    return LINES.get(str(profession or "").strip().lower())


def recipe(spell) -> dict | None:
    return (reference().get("recipes") or {}).get(str(spell))


def name(item_id) -> str:
    """A pattern's name as the client gives it (craft-reference pattern_names), else forever-db's: forever-db
    keeps Classic's names for the patterns Forever renamed."""
    return ((reference().get("pattern_names") or {}).get(str(item_id)) or forever.item_name(item_id)
            or f"item {item_id}")


@dataclass
class Who:
    """What the character brings: its rank and cap in each profession,
    the recipes it knows (None: no recipe list), what it holds (counts,
    None: unknown), the prices of its auction house, its gold and goal."""

    ranks: dict = field(default_factory=dict)  # line -> rank
    caps: dict = field(default_factory=dict)  # line -> cap (None: unknown)
    known: dict = field(default_factory=dict)  # line -> set of spells; a line missing: unknown
    side: str | None = None  # "Alliance" / "Horde"
    held: dict | None = None  # {"bags": {id: n} | None, "bank": {id: n} | None}
    held_at: dict = field(default_factory=dict)  # {"bags": iso, "bank": iso}
    bank_days: int | None = None  # how old the bank read is
    ids: set = field(default_factory=set)  # item ids in the bags and bank (no counts needed)
    ids_by_place: dict = field(default_factory=dict)  # observed ID lists, independent of stack counts
    prices: dict | None = None  # item id -> {price_copper, seen_day, days_ago}; None: no scan
    listings: dict = field(default_factory=dict)  # current items from ahsource.on_sale
    money: int | None = None
    goal: dict | None = None  # ahsource.mount_left
    auction_faction: str | None = None
    # The player's income per online hour, copper (wowstats.spending.flow: gold_income_per_online_hour); None:
    # no measured rate, the route weighs gold only.
    gold_per_hour: float | None = None
    # The taxi nodes the character knows (wowstats.state.known_nodes; None: not read) and its measured flight
    # times (wowstats.travel.measured): a pattern vendor's route.
    flight_nodes: set | None = None
    flight_times: dict = field(default_factory=dict)
    # What the character sold on the auction house, item id -> {sales, qty, copper}: ForeverDB's mail ledger
    # (its optional profit and loss setting); empty: none recorded or not read.
    sales: dict = field(default_factory=dict)
    # Fishing's rank from the sheet (skill 356), 0 when the sheet lists professions without it, None when no
    # sheet was read: the other way to get a raw fish the auction house doesn't list enough of.
    fishing: int | None = None
    # {faction id: (reaction 1-8, points from the start of Neutral)} (wowstats.gear standings_of); None: no
    # reputation recorded (a gate's `met` is then unknown, never "not met").
    reps: dict | None = None
    # {faction id: {gains, n, median, low, high}}: the reputation the character's own hand-ins gave the Merchant's
    # Favor camps (wowstats.gear turn_in_gains); None: not read.
    turn_in_rep: dict | None = None
    # Quest ids the character has completed (the gear inputs' `done`); None: not read. Since 2026-12-08 a
    # Craftsman's Writ is a one-time quest, so a completed one is gone (wowstats.favor writ_chain).
    quests_done: set | None = None
    # Merchant's Favor held (currency 3402, wow-foreverdb kind favor: gearsheets.favor_of); None: not recorded.
    favor_held: int | None = None
    # Writ quest id -> the Recorder's last hand-in (unix s); None: not read. Only a hand-in since the rule's
    # date makes a writ gone for good: one done while writs were dailies may be available again.
    writ_turnins: dict | None = None
    level: int | None = None

    def knows(self, line: int, spell) -> bool | None:
        got = self.known.get(line)
        if got is None or not spell:
            return None
        return int(spell) in got

    def quantity(self, where: str, item_id: int) -> int | None:
        counts = (self.held or {}).get(where)
        ids = self.ids_by_place.get(where)
        if counts is not None:
            return counts.get(item_id, 1 if ids is not None and item_id in ids else 0)
        if ids is not None and item_id not in ids:
            return 0
        return None

    def minimum(self, where: str, item_id: int) -> int:
        n = self.quantity(where, item_id)
        return n if n is not None else int(item_id in self.ids_by_place.get(where, ()))

    def has(self, item_id: int) -> bool:
        return item_id in self.ids or any(self.minimum(k, item_id) for k in ("bags", "bank"))


def unit_price(item_id: int, who: Who) -> dict | None:
    """What one more of an item costs: Polestar's vendor price for vendor
    goods, else the latest auction house price of the character's house."""
    v = (reference().get("vendor") or {}).get(str(item_id))
    if v:
        return {"copper": int(v), "from": "vendor"}
    p = (who.prices or {}).get(item_id) or (who.prices or {}).get(str(item_id))
    if p and p.get("price_copper"):
        return {"copper": int(p["price_copper"]), "from": "ah", "seen_day": p.get("seen_day"),
                "days_ago": p.get("days_ago"), "seen_t": p.get("seen_t")}
    return None


def ah_price(item_id: int, who: Who) -> dict | None:
    p = (who.prices or {}).get(item_id) or (who.prices or {}).get(str(item_id))
    return dict(p) if p and p.get("price_copper") else None


def listed_of(item_id, who: Who) -> int | None:
    """The units of an item the newest auction house scan listed (ahsource: the current listings, else the
    price row's newest scan day); None when no scan says."""
    listed = (who.listings.get(int(item_id)) or {}).get("listed")
    if listed is None:
        listed = ((who.prices or {}).get(item_id) or (who.prices or {}).get(str(item_id)) or {}).get("listed")
    return int(listed) if isinstance(listed, int | float) else None
