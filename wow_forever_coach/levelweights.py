"""Level-aware gear weights built from the game client, simulator runs, and guide research."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

log = logging.getLogger(__name__)

_HERE = Path(__file__).resolve().parent
SCHEMA = 1


def files(here: Path = _HERE) -> tuple[Path, Path]:
    """Where the file is looked for, `here` being this module's folder: the
    installed package's own (pyproject force-include puts it at
    wow_forever_coach/data/), then a source checkout's data/."""
    return here / "data" / "level-weights.json", here.parent / "data" / "level-weights.json"


FILES = files()
_LOCK = threading.Lock()
_DATA: list = []


def data() -> dict | None:
    """data/level-weights.json, read once (None when the install has none)."""
    with _LOCK:
        if not _DATA:
            got = None
            for p in FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == SCHEMA and d.get("specs"):
                    got = d
                    break
            if got is None:
                log.warning("level weights: no usable %s; gear scores unavailable",
                            FILES[0].name)
            _DATA.append(got)
        return _DATA[0]


def for_level(cls: str, key: str, level) -> dict | None:
    """The model's bracket for this spec and level: {weights, from, to,
    estimate}, None when the file doesn't cover them."""
    d = data()
    spec = ((d or {}).get("specs") or {}).get(f"{cls}/{key}")
    if not spec or spec.get("status") != "modelled" or not isinstance(level, (int, float)):
        return None
    for b in spec.get("brackets") or []:
        if b["from"] <= level <= b["to"]:
            return {"weights": dict(b["weights"]), "from": b["from"], "to": b["to"],
                    "estimate": spec.get("estimate"), "fallback": spec.get("fallback")}
    return None


def profile(cls: str, key: str, level: int, mode: str) -> dict | None:
    if level < 60:
        return for_level(cls, key, level)
    spec = (data() or {}).get("specs", {}).get(f"{cls}/{key}", {})
    weights = spec.get("cap", {}).get(mode)
    if weights:
        return {"weights": dict(weights), "from": 60, "to": 60,
                "estimate": "battleground priorities" if mode == "pvp" else "simulator reference"}
    return None


def weapon_style(cls: str, key: str) -> str:
    if key == "protection":
        return "shield"
    if cls == "ROGUE" or key == "fury":
        return "dw"
    if key in ("arms", "retribution", "enhancement", "survival"):
        return "2h"
    return "any"
