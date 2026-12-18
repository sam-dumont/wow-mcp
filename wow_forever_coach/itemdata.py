"""Two bundled item data files, each read once: the client's item table
(data/game-items.json, tools/game_items/export.py) and where ForeverDB.net
says items come from (data/foreverdb/item-sources.json,
tools/foreverdb_sources/export.py; GPL-3.0 with an attribution term,
docs/gear-reference.md).

They sit below gear, crafting and trainers, which all read them, so none of
those has to import another for a file.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent  # wow_forever_coach/: an installed wheel carries data/ here, a checkout one up
ITEMS_FILES = (_HERE / "data" / "game-items.json", _HERE.parent / "data" / "game-items.json")
SOURCES_FILES = (_HERE / "data" / "foreverdb" / "item-sources.json",
                 _HERE.parent / "data" / "foreverdb" / "item-sources.json")

# How sure a ForeverDB source is, in the line's words (its label).
BASIS = {"s": "seen in Forever", "f": "Forever client", "k": "Classic data, may differ in Forever",
         "c": "a clue, unconfirmed"}

_LOCK = threading.Lock()
_GAME: list = []
_SOURCES: list = []


def _read_once(files: tuple[Path, ...], held: list) -> dict | None:
    """The first of `files` that is a schema-1 file with items, read on the first call and kept in `held`."""
    with _LOCK:
        if not held:
            got = None
            for p in files:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and d.get("items"):
                    got = d
                    break
            held.append(got)
        return held[0]


def game_items() -> dict | None:
    """data/game-items.json, read once."""
    return _read_once(ITEMS_FILES, _GAME)


def sources_data() -> dict | None:
    """data/foreverdb/item-sources.json, read once."""
    return _read_once(SOURCES_FILES, _SOURCES)
