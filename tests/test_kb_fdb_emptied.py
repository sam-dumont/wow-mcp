"""The refresh's ForeverDB gate refuses an export that emptied a table
(tools/kb/gates.fdb_emptied)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import gates  # noqa: E402


def test_the_refresh_refuses_an_export_that_emptied_a_table():
    """ForeverDB.net's 2026-11-29.87a1a642 export shipped an empty Loot.lua
    `inst` table: its drops with a kill count went from 729 to 0 and with an
    npc from 1635 to 0, and the self-merging refresh would have landed it.
    Some to none is refused whole; main's own data and a change like sam-dumont/wow-mcp#404's
    (58 items new, 16 gone, 315 changed) pass."""
    import copy

    main = json.loads((ROOT / "data" / "foreverdb" / "item-sources.json").read_text(encoding="utf-8"))
    assert gates.fdb_emptied(main, main) == []
    emptied = copy.deepcopy(main)
    for e in emptied["items"].values():
        for x in e["sources"]:
            if x["kind"] == "drop":
                x.pop("kills", None)
                x.pop("npc", None)
    refused = gates.fdb_emptied(main, emptied)
    assert any(r.startswith("foreverdb: drop sources with `kills` went from ") and r.endswith(" to 0") for r in refused)
    assert any("`npc`" in r for r in refused)
    assert gates.fdb_emptied(main, {**main, "instances": {}}) == [
        f"foreverdb: the `instances` table went from {len(main['instances'])} rows to none"]
    # a normal change: some items gone, others new, one kill count fewer
    moved = copy.deepcopy(main)
    for k in list(moved["items"])[:16]:
        del moved["items"][k]
    moved["items"]["999999"] = {"sources": [{"kind": "drop", "label": "s", "kills": 9}]}
    assert gates.fdb_emptied(main, moved) == []
