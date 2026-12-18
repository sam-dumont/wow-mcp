"""What the bundled static data was built from: each outside source's
version as the shipped files record it, so anyone can see how fresh the
server's data is. Dashboards, snapshots and MCP all read status().

Bundled revisions come from their files. The watch date advances when a
change is accepted. It cannot establish when an upstream last changed.

- `gear_weights`: the generated profiles, their client build and content revision.
- `foreverdb`: ForeverDB.net's addon data (item sources, set bonuses): its
  data version, addon version, manifest fingerprint and client build;
- `forever_db`: Polestar's quest database release and the client build it
  was made from;
- `polestar`: the Polestar addon release the route, gear, trainer and class
  exports read;
- `client_build`: the Forever client build each set of client tables was
  read at (`zones`: zones, dungeons and factions; `spells`: spells, trainers
  and talents; `items`: the item table, rebuilt by hand with a client's
  hotfix cache; `crafting`: recipes, patterns and bindings, with the hotfix
  cache's reagents); `client_build_mixed`: said in words when those builds
  or the watched one differ, never left for the reader to spot (2026-12-10,
  items and crafting at 71139 beside 71346), naming the tables held at an
  older build (`lagging`) and the export a person reruns for each;
- `wowsims`: the exporter and sim revisions in the bundled talent order;
- `checked_addons`: the client addon releases the watch last accepted;
- `checked`: the day the refresh job last landed a watch change.

A file that is missing or unreadable leaves its field out.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from pathlib import Path

from wow_forever_coach import __version__

from . import kbcache
from .kb import api

_HERE = Path(__file__).resolve().parent
DATA_DIRS = (_HERE / "data", _HERE.parent / "data")
_LOCK = threading.Lock()
_CACHE: dict[tuple, dict] = {}
kbcache.register(_CACHE.clear)


def _dir() -> Path | None:
    return next((d for d in DATA_DIRS if d.is_dir()), None)


def _read(path: Path) -> dict:
    try:
        raw = path.read_bytes()
        value = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        return value if isinstance(value, dict) else {}
    except (EOFError, OSError, ValueError):
        return {}


def _get(d: dict, *keys: str):
    for k in keys:
        d = d.get(k) if isinstance(d, dict) else None
    return d if isinstance(d, (str, int)) else None


FILES = ("level-weights.json", "foreverdb/item-sources.json", "foreverdb-weights.json", "forever-reference.json",
         "route-reference.json", "class-reference.json", "game-items.json", "craft-reference.json",
         "wowsims-talents.json", "dungeons/kill-xp.json")


def _kb(name: str) -> dict:
    """A KB document (wow_forever_coach.kb.api); {} when the KB lacks it."""
    doc = api.document(name)
    return doc if isinstance(doc, dict) else {}


def _research() -> list[dict]:
    return [_kb(n) for n in api.names("research/") if n.endswith(".json")]


# The client tables only a game client's hotfix cache (DBCache.bin at the watched build) rebuilds, so a person
# reruns them: when the watch takes a build they stay at theirs, held back while every daily export moves
# (the KB bot lands what passes, per kind: sam-dumont/wow-mcp#761). name -> (file, where its build is, the export to
# rerun).
HOTFIX_CACHE_TABLES = {
    "items": ("game-items.json", ("source", "build"), "tools/game_items/export.py --dbcache <DBCache.bin>"),
    "item sets": ("item-sets.json", ("source", "build"), "tools/game_items/sets.py --dbcache <DBCache.bin>"),
    "recipe hotfixes": ("client-hotfixes.json", ("source", "build"),
                        "tools/client_hotfixes/export.py --dbcache <DBCache.bin>"),
}


def lagging(data: Path) -> list[dict]:
    """The hotfix-cache tables at a build other than the watched one: [{table, file, build, watched, rerun}]
    ([] when the watch or a file says nothing)."""
    want = _get(_kb("watch.json"), "client_build", "known")
    out = []
    for name, (file, path, rerun) in HOTFIX_CACHE_TABLES.items():
        got = _get(_read(data / file), *path)
        if want and got and got != want:
            out.append({"table": name, "file": f"data/{file}", "build": got, "watched": want, "rerun": rerun})
    return out


def build(data: Path) -> dict:
    """The versions from the files in `data` (see the module's doc)."""
    src = _read(data / "foreverdb" / "item-sources.json").get("source") or {}
    weights = _read(data / "foreverdb-weights.json").get("source") or {}
    fref = _read(data / "forever-reference.json").get("source") or {}
    route = _read(data / "route-reference.json")
    cref = _read(data / "class-reference.json").get("source") or {}
    items = _read(data / "game-items.json").get("source") or {}
    craft = _read(data / "craft-reference.json").get("source") or {}
    wowsims = _read(data / "wowsims-talents.json")
    watch = _kb("watch.json")
    out: dict = {}
    model = _read(data / "level-weights.json")
    if model.get("specs"):
        encoded = json.dumps(model["specs"], sort_keys=True, separators=(",", ":")).encode()
        out["gear_weights"] = {"schema": model["schema"], "specs": len(model["specs"]),
                               "revision": hashlib.sha256(encoded).hexdigest()[:16],
                               "client_build": _get(model, "source", "client", "build")}
    fdb = {k: v for k, v in (("data_version", _get(src, "data_version")), ("build", _get(src, "build")),
                             ("weights_data_version", _get(weights, "data_version")),
                             ("addon_version", _get(src, "addon_version")),
                             ("fingerprint", _get(src, "fingerprint")),
                             ("weights_fetched", _get(weights, "fetched"))) if v}
    if fdb:
        out["foreverdb"] = fdb
    fd = {k: v for k, v in (("version", _get(fref, "forever_db", "version")),
                            ("client_build", _get(fref, "forever_db", "client_build"))) if v}
    if fd:
        out["forever_db"] = fd
    tag = _get(route, "polestar", "tag")
    if tag:
        out["polestar"] = tag
    builds = {k: v for k, v in (("zones", _get(fref, "client_tables", "build")),
                                ("spells", _get(cref, "client", "build")), ("items", _get(items, "build")),
                                ("crafting", _get(craft, "client_tables", "build"))) if v}
    if builds:
        out["client_build"] = builds
    revisions = {k: wowsims[k] for k in ("exporter", "sim") if _get(wowsims, k)}
    if revisions:
        out["wowsims"] = revisions
    addons = {a["name"]: a["known"] for a in watch.get("addons") or []
              if _get(a, "name") and _get(a, "repo") and _get(a, "known")}
    if addons:
        out["checked_addons"] = addons
    if _get(watch, "checked"):
        out["checked"] = watch["checked"]
    if _get(watch, "client_build", "known"):
        out["watched_client_build"] = watch["client_build"]["known"]
    lag = lagging(data)
    seen = set(builds.values()) | ({out["watched_client_build"]} if out.get("watched_client_build") else set())
    if lag or len(seen) > 1:
        want = out.get("watched_client_build")
        behind = sorted(k for k, v in builds.items() if want and v != want)
        out["client_build_mixed"] = (
            "client tables at different builds: " + ", ".join(f"{k} {v}" for k, v in builds.items())
            + (f"; the watch took {want}: " + ", ".join(behind) + " predate it, so their data may miss the "
               "changes since" if want and behind else "")
            + ("; held at their build until a person reruns them with a client at the watched one: "
               + ", ".join(f"{x['table']} {x['build']} ({x['rerun']})" for x in lag) if lag else ""))
    if _get(cref, "client", "hotfix", "push"):
        out["spell_hotfix_push"] = cref["client"]["hotfix"]["push"]
    weeks = {}
    for source, key in (("news", "digests"), ("community", "weeks")):
        rows = _kb(f"{source}.json").get(key) or []
        dates = [row["week"] for row in rows if isinstance(_get(row, "week"), str)]
        if dates:
            weeks[source] = max(dates)
    if weeks:
        out["kb_digest_week"] = weeks
    learning = _kb("professions/learning.json")
    dungeons = _read(data / "dungeons/kill-xp.json")
    recipe_files = (learning.get("foreverdb") or {}).get("files") or {}
    recipe_versions = {name: r["version"] for name, r in recipe_files.items() if _get(r, "version")}
    if recipe_versions:
        out["profession_file_versions"] = recipe_versions
    observations = {
        "dungeon_xp_as_of": _get(dungeons, "as_of"),
        "dungeon_eg_link_commit": _get(dungeons, "sources", "eg_link", "commit"),
        "gear_reviewed": _get(fref, "reviewed_loot", "reviewed_on"),
        "gear_eg_link_commit": _get(fref, "reviewed_loot", "eg_link_commit"),
        "profession_reviewed": _get(learning, "eg_link", "reviewed"),
        "profession_latest_capture_build": _get(learning, "eg_link", "latest_build"),
        "profession_eg_link_commit": _get(learning, "eg_link", "commit"),
    }
    if known := {key: value for key, value in observations.items() if value}:
        out["observations"] = known
    reviews = [date for doc in _research() for key in ("statements", "facts", "notes")
               for row in doc.get(key) or [] if isinstance(date := _get(row, "last_verified"), str) and date]
    if reviews:
        out["kb_statement_reviews"] = {"oldest": min(reviews), "newest": max(reviews)}
    return out


def status() -> dict:
    """The app release and its bundled source revisions; independent of character data."""
    return {"version": __version__, "data_versions": versions()}


def versions() -> dict:
    """`build` on the bundled data folder, read again only when a file changed."""
    data = _dir()
    if data is None:
        return {}
    key = (str(data), *(_mtime(data / f) for f in FILES))
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is None:
            _CACHE.clear()
            hit = _CACHE[key] = build(data)
    return dict(hit)


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0
