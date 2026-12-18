from __future__ import annotations

import re
import urllib.parse
import urllib.request

from . import common

# ---------------------------------------------------------------------------
# Quest titles and item names from the data addons Polestar installs
# (Interface/AddOns, read only). Records are "<id>\t<name>;<more fields>",
# the name %XX-escaped (and quoted with ' in Polestar_QuestDB).
# ---------------------------------------------------------------------------

_DB_NAME = re.compile(r"^(\d+)\t'?([^;\n]*)", re.M)
NAME_FILES = {  # first one that names an id wins
    "Quests": ["LibForeverData/Data/Quests.lua", "Polestar_QuestDB/Quests.lua"],
    "Items": ["LibForeverData/Data/Items.lua", "Polestar_QuestDB/Items.lua"],
    # Creature names for the deaths' likely killer and the kills.
    "Npcs": ["LibForeverData/Data/Npcs.lua"],
}
NAMES: dict[str, dict[int, str]] = {}


def names(kind: str) -> dict[int, str]:
    """id -> name for kind "Quests", "Items" or "Npcs"; empty when no data addon is
    installed (quest names then come from the Recorder's own `text` records)."""
    if kind not in NAMES:
        found: dict[int, str] = {}
        for rel in NAME_FILES[kind]:
            try:
                text = (common.WOW / "Interface" / "AddOns" / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in _DB_NAME.finditer(text):
                if m.group(2):
                    found.setdefault(int(m.group(1)), urllib.parse.unquote(m.group(2)))
        NAMES[kind] = found
    return NAMES[kind]
