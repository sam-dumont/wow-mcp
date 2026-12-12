"""Client set thresholds for a swap against one equipped character sheet."""

from __future__ import annotations

from copy import deepcopy


def membership(definitions: dict) -> dict:
    by_item = {}
    for key, group in definitions.items():
        for item in group["pieces"]:
            by_item.setdefault(item, []).append(key)
    return by_item


class EquippedSets:
    def __init__(self, definitions: dict, by_item: dict, equipped: dict, weights: dict):
        self.groups = definitions
        self.by_item = by_item
        self.equipped = {slot: item for slot, item in equipped.items() if item in by_item}
        self.weights = weights
        self._outside = {}

    def outside(self, slots: tuple) -> frozenset:
        if slots not in self._outside:
            self._outside[slots] = frozenset(i for s, i in self.equipped.items() if s not in slots)
        return self._outside[slots]

    def value(self, slots: tuple, *items: int) -> float:
        """Points gained by adding these distinct pieces to the untouched slots."""
        groups = {g for i in items for g in self.by_item.get(i, ())}
        if not groups:
            return 0.0
        kept = self.outside(slots)
        after = kept.union(items)
        total = 0.0
        for key in sorted(groups):
            group = self.groups[key]
            before_n = len(kept.intersection(group["pieces"]))
            after_n = len(after.intersection(group["pieces"]))
            for b in group["bonuses"]:
                if before_n < b["pieces"] <= after_n:
                    total += sum((self.weights.get(k) or 0) * v for k, v in b.get("stats", {}).items())
        return total

    def summary(self) -> list:
        worn = set(self.equipped.values())
        out = []
        for key in sorted({g for i in worn for g in self.by_item[i]}):
            group = self.groups[key]
            pieces = sorted(worn.intersection(group["pieces"]))
            out.append({"set": group["name"], "equipped_items": pieces, "equipped_count": len(pieces),
                        "bonuses": [{**deepcopy(b), "active": len(pieces) >= b["pieces"]} for b in group["bonuses"]]})
        return out

    def changes(self, slots: tuple, *items: int) -> list:
        old = [self.equipped[s] for s in slots if s in self.equipped]
        keys = {g for i in (*old, *items) for g in self.by_item.get(i, ())}
        out = []
        for key in sorted(keys):
            group = self.groups[key]
            before = len(set(self.equipped.values()).intersection(group["pieces"]))
            after = len(self.outside(slots).union(items).intersection(group["pieces"]))
            for b in group["bonuses"]:
                if min(before, after) < b["pieces"] <= max(before, after):
                    out.append({"set": group["name"], "from_pieces": before, "to_pieces": after,
                                "change": "gained" if after > before else "lost", **deepcopy(b)})
        return out
