"""Random suffix rolls from Forever's ItemBonus, ItemNameDescription and RandPropPoints tables.

The background refresh fetches the build used by the item catalogue. Gear reads only the local copy.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from wow_forever_coach import itemfacts, upstream

TABLES = ("ItemBonus", "ItemNameDescription", "RandPropPoints")
_retry: dict[Path, float] = {}


def _enabled(env) -> bool:
    return all(env.get(k, "on").strip().lower() not in ("off", "0", "false", "no")
               for k in ("KB_GAME_TABLES", "WOW_ITEMS"))


def _file(build, env) -> Path | None:
    if not build or not upstream.BUILD.fullmatch(build) or not _enabled(env):
        return None
    root = Path(env.get("MODEL3D_CACHE_DIR") or Path(tempfile.gettempdir()) / "wow-forever-coach-model3d")
    return root / f"item-suffixes-{build}.json"


def parse(tables) -> dict:
    names = {int(r["ID"]): r["Description_lang"] for r in tables["ItemNameDescription"]}
    budget = {r["ID"]: [int(r[f"{col}_{i}"]) for col in ("Good", "Superior", "Epic") for i in range(5)]
              for r in tables["RandPropPoints"]}
    groups = defaultdict(list)
    for r in tables["ItemBonus"]:
        groups[r["ParentItemBonusListID"]].append((int(r["Type"]), int(r["Value_0"]), int(r["Value_1"])))
    rolls = {}
    for bid, rows in groups.items():
        labels = [names.get(v) for kind, v, _ in rows if kind == 5]
        stats = [(v, amount) for kind, v, amount in rows if kind == 2]
        # A partial roll (another effect, an unknown stat or multiple names) cannot be scored.
        if (len(labels) == 1 and labels[0] and stats and len(stats) + 1 == len(rows)
                and all(v in itemfacts.STAT_KEYS and amount > 0 for v, amount in stats)):
            rolls[bid] = [labels[0], stats]
    return {"rolls": rolls, "budget": budget}


def _catalog_file(env):
    from wow_forever_coach.gear import refdata as gearrefdata

    build = (gearrefdata.reference().data.get("item_stats") or {}).get("build") if _enabled(env) else None
    return build, _file(build, env)


def mark(env) -> str:
    build, path = _catalog_file(env)
    return build if path and path.is_file() else ""


def refresh(env) -> None:
    build, path = _catalog_file(env)
    if path is None or path.is_file() or time.monotonic() < _retry.get(path, 0):
        return
    _retry[path] = time.monotonic() + 86400
    base = upstream.allow(env.get("MODEL3D_WAGO_URL") or upstream.WAGO_URL)
    try:
        tables = {}
        for name in TABLES:
            data = upstream.fetch(upstream.table_url(base, name, build), timeout=120)
            tables[name] = csv.DictReader(io.StringIO((data or b"").decode("utf-8-sig")))
        got = parse(tables)
        if got["rolls"] and got["budget"]:
            upstream.write_file(path, json.dumps(got, separators=(",", ":")).encode())
    except (OSError, upstream.Upstream, ValueError, KeyError, csv.Error):
        return


@lru_cache(maxsize=2)
def _read(path: Path, mtime: int):
    with path.open() as f:
        data = json.load(f)
    return data["rolls"], itemfacts.Facts(budget=data["budget"])


def resolve(build, info: dict, ids) -> tuple[str, dict] | None:
    # Unrecognised combinations might change the same item's stats or item level.
    if not isinstance(ids, list) or len(ids) != 1 or type(ids[0]) is not int:
        return None
    path = _file(build, os.environ)
    if path is None:
        return None
    try:
        rolls, facts = _read(path, path.stat().st_mtime_ns)
        name, allocations = rolls[str(ids[0])]
        stats = facts.stats({"ilvl": info["ilvl"], "inv": info["inv"], "q": info["quality"], "stats": allocations})
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        return None
    return (name, stats) if stats else None
