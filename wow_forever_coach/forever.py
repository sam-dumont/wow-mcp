"""Forever's quest, item and creature names and its instances
(data/forever-reference.json, docs/forever-reference.md; creatures from the
knowledge base's game data), so every quest, item, creature and dungeon the
page shows has a name, whatever the shipper sent.

The shipper names quests from the data addons on the player's PC and the
Recorder's own `text` records of the same run; records shipped before it
learned to (or from a run that never saw the quest's text) carry only the
id, and the page used to print "quest 631". Here the server names them:
the record's own name, else forever-db's title, else the title of a
Recorder `text` record in the store (Views.quest_titles), else nothing,
logged, and the page says "Unknown quest (631)".
"""

from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from wow_forever_coach import dungeonquests

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "forever-reference.json", _HERE.parent / "data" / "forever-reference.json")

_lock = threading.Lock()
_data: dict | None = None


def data() -> dict:
    global _data
    with _lock:
        if _data is None:
            _data = {"quests": {}, "items": {}, "areas": {}}
            for p in BUNDLED:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1:
                    _data = d
                    break
        return _data


def quest(qid) -> dict | None:
    """{name, level, min_level, zone, part} for a quest id, or None. `part`
    is [n, of] in a chain of quests that share the title, else None."""
    try:
        row = (data().get("quests") or {}).get(str(int(qid)))
    except (TypeError, ValueError):
        return None
    if not row:
        return None
    title, level, min_level, area_id = row
    a = area(area_id)
    return {"name": title, "level": level or None, "min_level": min_level or None,
            "zone": a["name"] if a else None, "part": (data().get("parts") or {}).get(str(int(qid)))}


def quest_gates(qid) -> tuple[int, int, int]:
    """Side, race mask and class mask for a gear or dungeon quest."""
    d = data()
    q = str(qid)
    row = ((d.get("gear_quests") or {}).get(q) or (d.get("guide_quests") or {}).get(q)
           or (d.get("quest_gates") or {}).get(q))
    if not row:
        from . import dungeonquests

        row = dungeonquests.data().get("quest_gates", {}).get(q)
    return tuple(row[:3]) if row else (0, 0, 0)


def dungeon_area(aid) -> str | None:
    """The dungeon an area ID stands for, as its instance area ID: itself,
    or the same-named area the client zones the dungeon's quests in. Four
    dungeons have two IDs: Razorfen Kraul is 491 as an instance and 1717 as
    its quests' zone (Gnomeregan 721/133, Uldaman 1337/1517, Zul'Farrak
    1176/978), so matching on the instance ID alone found none of their
    quests."""
    areas = data().get("areas") or {}
    a = areas.get(str(aid)) if aid is not None else None
    if not a:
        return None
    if a.get("instance") == "dungeon":
        return str(aid)
    twin = area_id(a.get("name"))  # the instance, when the name is twice in the table
    return str(twin) if twin and (area(twin) or {}).get("instance") == "dungeon" else None


def quest_dungeon(qid) -> int | None:
    """The dungeon a quest belongs to (its instance AreaTable id), when
    forever-db zones it in one: the place its work is done, wherever it is
    picked up. Polestar's quest table zones a quest by its giver instead (A
    Green Sample: Stormwind City, for City of Dalaran). A quest forever-db
    zones nowhere, or doesn't have yet (Forever's newest content), takes
    its one dungeon from data/dungeons/quests.json (a boss it kills,
    Polestar's journal or its dungeon runs)."""
    try:
        row = (data().get("quests") or {}).get(str(int(qid)))
    except (TypeError, ValueError):
        return None
    if row and row[3]:
        aid = dungeon_area(row[3])
        return int(aid) if aid else None
    maps = dungeonquests.dungeons_of(qid)
    return area_of_map(maps[0]) if len(maps) == 1 else None


def quest_zone(qid, giver_map=None) -> str | None:
    """Where a quest is done, by name: forever-db's zone, else its dungeon
    (quest_dungeon), else the zone of the map its giver stands on (ForeverDB
    places every giver: `giver_map` is a UiMap id). None when no source
    places it."""
    q = quest(qid) or {}
    if q.get("zone"):
        return q["zone"]
    return (area(quest_dungeon(qid)) or {}).get("name") or ui_map(giver_map)


def item_name(item_id) -> str | None:
    """forever-db's name for an item: Forever's own ItemSparse names only the
    items Forever changed, Polestar's gear data only those with a source."""
    try:
        return (data().get("items") or {}).get(str(int(item_id)))
    except (TypeError, ValueError):
        return None


def area(area_id) -> dict | None:
    """{name, instance?, levels?} for an AreaTable id, or None."""
    try:
        return (data().get("areas") or {}).get(str(int(area_id))) if area_id else None
    except (TypeError, ValueError):
        return None


def xp_to_next(level) -> int | None:
    """The XP `level` needs to the next, from the client's LevelExperience
    (the file's `xp_levels`), or None (no such level, an older file)."""
    try:
        v = (data().get("xp_levels") or {}).get(str(int(level)))
    except (TypeError, ValueError):
        return None
    return int(v) if isinstance(v, int | float) else None


def battlegrounds() -> dict[str, list[int]]:
    """{battleground: [min level, max level]} from the client's
    BattlemasterList; empty with an older file."""
    return dict(data().get("battlegrounds") or {})


def call_to_arms(today) -> list[dict]:
    """Each battleground's Call to Arms weekend running on `today` or the
    next one, soonest first, from the client's Holidays table (the file's
    `holidays`): [{battleground, start, end, holiday}], days as YYYY-MM-DD.
    A looping holiday comes back every sum(durations_h) hours from its first
    date, on for the first (Forever: 7 days on, 14 off). Empty with an older
    file. The table's hour (08:00) is the client calendar's; only the days
    are served."""
    from datetime import date, datetime, timedelta

    t0 = datetime.combine(today if isinstance(today, date) else date.fromisoformat(str(today)), datetime.min.time())
    out = []
    for hid, h in (data().get("holidays") or {}).items():
        dur = [int(x) for x in h.get("durations_h") or [] if isinstance(x, int | float)]
        try:
            starts = [datetime.fromisoformat(d) for d in h.get("dates") or []]
        except ValueError:
            continue
        if not dur or dur[0] <= 0 or not starts:
            continue
        on = timedelta(hours=dur[0])
        if h.get("looping") and sum(dur) > 0:
            period = timedelta(hours=sum(dur))
            first = starts[0]
            k = max(0, (t0 - first - on) // period + 1) if t0 > first + on else 0
            starts = [first + k * period, first + (k + 1) * period]
        nxt = next((s for s in sorted(starts) if (s + on).date() >= t0.date()), None)
        if nxt is not None:
            out.append({"battleground": h.get("battleground"), "start": nxt.date().isoformat(),
                        "end": (nxt + on).date().isoformat(), "holiday": int(hid)})
    return sorted(out, key=lambda r: (r["start"], str(r["battleground"])))


def client_build() -> str | None:
    """The client build the file's client tables were read at."""
    return ((data().get("source") or {}).get("client_tables") or {}).get("build")


def ui_map(map_id) -> str | None:
    """A world map's name by its UiMap id (where ForeverDB.net places a quest
    giver: Riverglades is 2548), or None when the client table doesn't have it."""
    try:
        return (data().get("ui_maps") or {}).get(str(int(map_id))) if map_id else None
    except (TypeError, ValueError):
        return None


def ui_map_id(name: str | None) -> int | None:
    """A zone map's UiMap id by its name (the records' zone), or None."""
    if not name:
        return None
    by = {v: int(k) for k, v in sorted((data().get("ui_maps") or {}).items(), key=lambda kv: -int(kv[0]))}
    return by.get(name) or by.get(name.removeprefix("The ")) or by.get("The " + name)


CONTINENTS = {"1414": "Kalimdor", "1415": "Eastern Kingdoms"}
# The capitals (uiMap ids) and the side each belongs to.
CAPITALS = {1453: "A", 1455: "A", 1457: "A", 1454: "H", 1456: "H", 1458: "H"}


def continent(map_id) -> str | None:
    """The continent a zone map is on, by name (the client's UiMap parents, forever-reference `ui_continents`);
    None when the zone is on none (Zephras Isle) or isn't known."""
    c = (data().get("ui_continents") or {}).get(str(map_id)) if map_id else None
    return (ui_map(c) or CONTINENTS.get(str(c))) if c else None


def faction(faction_id) -> dict | None:
    """{name, side?} for a reputation's Faction id (the client's table; no
    `side`: neutral), or None when the table doesn't have it."""
    try:
        return (data().get("factions") or {}).get(str(int(faction_id))) if faction_id else None
    except (TypeError, ValueError):
        return None


_by_map: dict[int, int] | None = None


def instance_areas(kind: str | None = None) -> dict[str, dict]:
    """Each dungeon's or raid's own area (one per instance map), by area id;
    `kind` "dungeon" or "raid" keeps those. Name lookups go through these:
    every room of an instance is an area too, and some carry a world zone's
    name (the Emerald Dream map's Feralas)."""
    d = data() or {}
    areas = d.get("areas") or {}
    own = {str(m["area"]) for m in (d.get("maps") or {}).values() if m.get("area")}
    return {k: a for k, a in areas.items() if a.get("instance") and (kind is None or a["instance"] == kind)
            and (not own or k in own)}


def area_of_map(map_id) -> int | None:
    """The AreaTable id of an instance by its Map id (ForeverDB names
    instances by Map id; the areas carry `map`). None when unknown."""
    global _by_map
    if _by_map is None:
        # The map's own area (the export's `maps`), else its first instance area.
        by: dict[int, int] = {int(m): int(x["area"]) for m, x in (data().get("maps") or {}).items() if x.get("area")}
        for k, a in sorted((data().get("areas") or {}).items(), key=lambda kv: (not kv[1].get("instance"), int(kv[0]))):
            if a.get("map") is not None:
                by.setdefault(int(a["map"]), int(k))
        _by_map = by
    try:
        return _by_map.get(int(map_id)) if map_id is not None else None
    except (TypeError, ValueError):
        return None


_by_boss: dict[str, int | None] | None = None


def encounter_area(name: str | None) -> int | None:
    """The dungeon whose boss list (the client's DungeonEncounter, `bosses`
    on each dungeon's own area) names this creature, as its own area id;
    None when no dungeon or more than one does. Forever's own dungeons'
    bosses are in no zone in forever-db (Krol'dok Stronghold's Twilight
    Commander Zarmok, 2026-12-01): the encounter list places them, and it
    follows the client build. Raids are left out: the client lists world
    bosses under a raid map of their own (Lord Kazzak's The Tainted Scar),
    and those stay world bosses (wow_forever_coach.endgame.world_boss)."""
    global _by_boss
    if not name:
        return None
    if _by_boss is None:
        by: dict[str, int | None] = {}
        for k, a in instance_areas("dungeon").items():
            for b in a.get("bosses") or ():
                by[b] = int(k) if by.get(b, int(k)) == int(k) else None
        _by_boss = by
    return _by_boss.get(name)


_by_name: dict[str, int] | None = None


def area_id(name: str | None) -> int | None:
    """The AreaTable id of a zone or dungeon by its name (what the records
    and the gear data carry), for a Wowhead link. A name that is twice in
    the table (Razorfen Kraul: the dungeon and its entrance) gives the
    instance. A dungeon wing ("Scarlet Monastery: Library") gives its
    dungeon when the wing itself isn't in the table. None when unknown."""
    global _by_name
    if not name:
        return None
    if _by_name is None:
        # An instance's own area first (Razorfen Kraul: the dungeon, not its
        # entrance), then a plain area (Stranglethorn Vale the zone, not an
        # event's instanced copy), lowest id first: the zone before a sub-area.
        areas = data().get("areas") or {}
        own = {int(x["area"]) for x in (data().get("maps") or {}).values()
               if x.get("area") and (areas.get(str(x["area"])) or {}).get("instance")}
        by: dict[str, int] = {}
        for k, a in sorted((data().get("areas") or {}).items(),
                           key=lambda kv: (int(kv[0]) not in own, bool(kv[1].get("instance")), int(kv[0]))):
            by.setdefault(a.get("name"), int(k))
        _by_name = by
    return _by_name.get(name) or (_by_name.get(name.split(":", 1)[0].strip()) if ":" in name else None)


QUEST_WHO = re.compile(r"(NPC|object|item) (\d+) ([^;.]+)")


def quest_who(body: str, label: str) -> list[dict]:
    """"Starts: NPC 234 Gryan Stoutmantle; item 2874 An Unsent Letter." ->
    [{kind, id, name}], as tools/kb/export.py writes forever-db's quests."""
    m = re.search(label + r": (.*?)\.(?: [A-Z][a-z]+:|$)", body)
    return [{"kind": k.lower(), "id": int(i), "name": n.strip()} for k, i, n in QUEST_WHO.findall(m.group(1))] \
        if m else []


def starter_sources(body: str) -> list[dict]:
    """The creatures and objects the bundled item document lists as sources."""
    m = re.search(r"Sources: (.*?)(?:\. [A-Z][a-z]+:|$)", body)
    sources = re.findall(r"(NPC|object) (\d+) ([^;]+?) \d+(?:\.\d+)?%", m.group(1)) if m else []
    return [{"kind": kind.lower(), "id": int(i), "name": name.strip()} for kind, i, name in sources]


@dataclass
class _GameLookups:
    map_sizes: dict
    starters: dict
    names: dict[int, str]
    ranks: dict[int, tuple[str, str]]


_game_lookups: _GameLookups | None = None
_RANK = re.compile(r"\bLevel ([\d?-]+), ([a-z ]+)\.")


def game_lookups(docs=None, meta=None) -> _GameLookups:
    """Small indexes over the bundled game documents. The search builder
    supplies the documents it already decoded; other readers load them once."""
    global _game_lookups
    if _game_lookups is not None:
        return _game_lookups
    with _lock:
        if _game_lookups is None:
            if docs is None:
                from wow_forever_coach.kb import rules as kbrules

                docs, meta = kbrules.packaged()
            items = {d["id"]: d["body"] for d in docs if d.get("kind") == "item"}
            starters, names, ranks = {}, {}, {}
            for d in docs:
                if d.get("kind") == "quest":
                    starts = quest_who(d.get("body") or "", "Starts")
                    if starts and all(w["kind"] == "item" for w in starts):
                        starters[int(d["id"][6:])] = [
                            {**w, "sources": starter_sources(items.get(f"item:{w['id']}", ""))} for w in starts]
                elif d.get("kind") == "npc" and d.get("id", "")[4:].isdigit():
                    nid = int(d["id"][4:])
                    if d.get("title"):
                        names[nid] = d["title"]
                    if m := _RANK.search(d.get("body") or ""):
                        ranks[nid] = (m.group(1), m.group(2))
            _game_lookups = _GameLookups(meta.get("ui_map") or {}, starters, names, ranks)
        return _game_lookups


def item_starters(qid: int) -> list[dict]:
    """Quests started exclusively by items, with the objects or creatures supplying them."""
    return game_lookups().starters.get(qid, [])


def npc_name(npc_id) -> str | None:
    """The bundled creature name for a Recorder or combat-log id, when known."""
    try:
        nid = int(npc_id)
    except (TypeError, ValueError):
        return None
    return game_lookups().names.get(nid)


def npc_id(name: str | None) -> int | None:
    """The creature id of an NPC name, when exactly one creature carries it (Annora: 11073); None else."""
    if not name:
        return None
    hits = [k for k, v in game_lookups().names.items() if v == name]
    return hits[0] if len(hits) == 1 else None


def npc_rank(npc_id) -> tuple[str, str] | None:
    """(level, rank) as forever-db gives it ("63", "boss"; "58-60", "elite")."""
    try:
        nid = int(npc_id)
    except (TypeError, ValueError):
        return None
    return game_lookups().ranks.get(nid)


def log_unknown(what: str, ids) -> None:
    ids = sorted({i for i in ids if i is not None})
    if ids:
        print(f"wow-forever-coach: {len(ids)} {what} without a name in any source: {', '.join(map(str, ids))}",
              file=sys.stderr, flush=True)


def name_quests(rows: list[dict], titles: dict[int, str] | None = None) -> list[dict]:
    """Fills `name`, `level`, `zone` and `part` of quest rows ({quest_id, name?}) in
    place: the row's own name first, then forever-db, then `titles` (the
    Recorder's own text records). Returns the rows."""
    unknown = []
    for r in rows:
        q = quest(r.get("quest_id"))
        if not r.get("name"):
            r["name"] = (q or {}).get("name") or (titles or {}).get(r.get("quest_id")) or None
        if q:
            r.setdefault("level", q["level"])
            if q["part"] and r.get("name") == q["name"]:
                r["part"] = q["part"]
            if not r.get("zone"):
                r["zone"] = q["zone"]
        if not r.get("name"):
            unknown.append(r.get("quest_id"))
    log_unknown("quests", unknown)
    return rows
