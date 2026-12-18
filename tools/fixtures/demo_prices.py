"""The demo auction house's prices (tools/fixtures/demo-ah-prices.json), from
real Auctionator scans as the `prices` MCP tool returns them (sam-dumont/wow-mcp#656).

Why these and not a formula: the repo has no other per-item market price.
The client's SellPrice (craft-reference `sell`) covers crafted items only
(no cloth, herbs or dust), and a vendor price multiplied by a guess is still
a guess. The scans are Forever's own market for the same ruleset, and the
`prices` tool already serves them per (ruleset, faction) house.

Refresh: call `prices` (an item name or id, since 14d) on a character of the
house, save each JSON answer to a file, then

    uv run python tools/fixtures/demo_prices.py answer1.json answer2.json ...

Each answer's `house.faction` picks the column. Rows already in the table and
absent from the answers stay. A side with no scan of its own (no Horde scan
exists yet) is left out of the table, and the demo lists the other side's
prices on its house, said so in `source.borrowed`.

Listing depth: the `prices` tool doesn't return listed units, so the table
holds none. The generator lists DEPTH_MAT units of a material (two stacks of
20) and DEPTH_GEAR of a gear piece, which keeps crafting.ah_room (30% of the
units listed, 10 at most) at 10 for materials and 1 for gear.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TABLE = Path(__file__).with_name("demo-ah-prices.json")
SIDES = ("Alliance", "Horde")
DEPTH_MAT, DEPTH_GEAR = 40, 4


def copper(text: str | int | None) -> int | None:
    """'1g 2s 3c' (the tool's money text) in copper."""
    if text is None or isinstance(text, int):
        return text
    units = {"g": 10000, "s": 100, "c": 1}
    parts = re.findall(r"(\d+)([gsc])", str(text))
    return sum(int(n) * units[u] for n, u in parts) if parts else None


def load() -> dict:
    return json.loads(TABLE.read_text())


def merge(table: dict, answer: dict) -> None:
    side = str((answer.get("house") or {}).get("faction") or "").title()
    if side not in SIDES:
        raise SystemExit(f"not a faction house: {answer.get('house')}")
    days = table["source"].setdefault("scan_days", {})
    for row in answer.get("items") or []:
        item = table["items"].setdefault(str(row["item_id"]), {"name": row["item"]})
        lo, last = copper(row.get("min")), int(row["latest_copper"])
        item[side] = {"low": min(lo, last) if lo else last, "latest": last,
                      "latest_high": max(last, copper(row.get("latest_high")) or last)}
        days[side] = max(days.get(side, ""), row.get("latest_day") or "")
    table["source"]["ruleset"] = (answer.get("house") or {}).get("ruleset")


def main(paths: list[str]) -> int:
    table = load() if TABLE.exists() else {"source": {}, "items": {}}
    for p in paths:
        merge(table, json.loads(Path(p).read_text()))
    have = {s for it in table["items"].values() for s in SIDES if s in it}
    table["source"]["borrowed"] = {s: next(iter(have)) for s in SIDES if s not in have and have}
    table["items"] = dict(sorted(table["items"].items(), key=lambda kv: int(kv[0])))
    TABLE.write_text(json.dumps(table, indent=1) + "\n")
    print(f"{TABLE}: {len(table['items'])} items, sides {sorted(have)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
