"""Writes data/forever-reference.json: Forever's quest names and its
instances, so the server names every quest and dungeon it shows.

Two upstreams, both facts about the game, each at the version recorded in
the file's `source` (tools/forever_reference/upstream.py, pins below):

- forever-db, Polestar's open quest database (GPL-3.0), at its own newest
  release (`data-v*` on GitHub, a zip checked against its SHA256SUMS), not
  the copy inside Polestar's addon release: forever-db is published ahead
  of the addon (2026.11.2 had The Drowned City's and Riverglades' quests
  while Polestar v0.4.2.2 still shipped 2026.11.1). Each quest's title,
  level, minimum level and zone, its part in a chain of quests with the
  same title (from the prerequisites), the quests it needs done first
  (breadcrumbs left out), each item's name (Forever's ItemSparse holds only
  the items Forever changed), the gear only one quest gives
  (wow_forever_coach.quests: holding it means the quest was handed in), and each
  Craftsman's Writ's item, count and turn-in NPC (`writs`, with the
  reputation Polestar's Merchant's Favor guide gives the writs it routes).
- Forever's client tables on wago.tools at the newest client build, read
  whole: AreaTable (every area's name), Map (every map: which are dungeons
  or raids, each instance's own area), UiMap (the map ids ForeverDB.net
  places quest givers on), DungeonEncounter (each instance's bosses),
  Faction (each reputation's side: a faction under Alliance or Alliance
  Forces is the Alliance's, under Horde or Horde Forces the Horde's, the
  rest neutral) and GroupFinderActivity (a dungeon's level range, as the
  game's Group Finder shows it, the rule Polestar's Codex uses), with the
  Codex's named exceptions (data/codex/levels.json, `max`),
  BattlemasterList (each battleground's level range, `battlegrounds`),
  Holidays and HolidayNames (the Call to Arms battleground weekends,
  `holidays`: the client's own calendar, so a new rotation comes with the
  build) and
  LevelExperience (the XP each level needs, `xp_levels`: answers count the
  XP to the cap from it, never extrapolated), ItemSparse, Item and
  SpellName (the recipes only a profession specialisation learns,
  `spec_plans`).
- Three levels per dungeon, each with its source, because a dungeon opening
  is not the level to go (owner, 2026-12-06: "DM opening early but ideal
  around 20"): `can_enter`, the Group Finder's MinLevel (the client's table
  has no maximum, only a MaxLevelSuggestion); `levels`, the recommended
  range, the knowledge base's official one for Forever's new dungeons
  (`levels_from` "kb"), else the Group Finder's MinLevel to its
  MaxLevelSuggestion (`levels_from` "client"); and `ideal`, when players
  actually go: Polestar's Codex rule (journal.rs levels_of), players'
  recorded 25th percentile entry level (data/codex/recorded.json, 5 people
  with a boss kill or more) never under the range's bottom, with the 90th
  percentile and the number of people, or the Codex's named exception
  (`codex`). Too few recordings: no `ideal` (unknown, never guessed).
  Polestar's Dungeons hub lists a dungeon "For your level" from its ideal
  to its top; wow_forever_coach.plan.vsguide sets the advice against that list.

Both at their pins, recorded in the file's `source`: forever-db at
tools/forever-db-tag, the client build at data/kb/watch.json
`client_build.known` (the watch's client-build kind moves it daily and
reruns this export). Stdlib only, the same file byte for byte for the same
pins:

    uv run python tools/forever_reference/export.py --polestar <checkout>            # at the pins
    uv run python tools/forever_reference/export.py --polestar <checkout> --latest   # forever-db's newest first

`--latest` moves the forever-db pin to its newest release, then exports.
The Polestar checkout (tools/polestar-tag) gives only the Codex's level
exceptions and floors. The pinned release archive supplies quest corrections:
a checkout can carry unpublished removals even with the same database
version in its index. `--forever-db-cache` reuses the unpacked release for the
exports that read it next (tools/dungeon_quests/export.py).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import upstream  # noqa: E402

WAGO = "https://wago.tools/db2/{table}/csv?build={build}"
OUT = Path(__file__).resolve().parents[2] / "data" / "forever-reference.json"


def kb_rules() -> dict:
    """The KB's rules.json (wow_forever_coach.kb.api)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from wow_forever_coach.kb import api  # noqa: PLC0415

    return api.document("rules.json")
INSTANCE = {"1": "dungeon", "2": "raid"}
# Map.InstanceType, for the maps table.
MAP_TYPE = {"0": "world", "1": "dungeon", "2": "raid", "3": "battleground", "4": "arena", "5": "scenario"}
# The client's Faction roots of each side: Alliance and Alliance Forces (the
# battleground reputations), Horde and Horde Forces.
SIDE_ROOTS = {"469": "Alliance", "891": "Alliance", "67": "Horde", "892": "Horde"}


# Prerequisites Forever added that neither forever-db nor the client has
# (the client ships no quest prerequisite table: QuestLineXQuest at
# 1.60.1.71309 holds three quest lines, none of these). Each with its source.
# Blood and Thunder (98325) opens the Horde Onyxia chain before Warlord's
# Command (4903): "you'll begin your journey with the quest 'Blood and
# Thunder' from Warlord Goretooth" (worldofwarcraft.blizzard.com/news/24303009).
FOREVER_PRE: dict[str, list[int]] = {"4903": [98325]}


def table(name: str, build: str) -> list[dict]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from wow_forever_coach.upstream import Upstream, fetch_patiently  # noqa: PLC0415 - the repository's, on the path above

    try:  # a 5xx or a timeout is tried again within the job's budget (wow_forever_coach.upstream.fetch_patiently)
        body = fetch_patiently(WAGO.format(table=name, build=build), timeout=120)
    except Upstream as e:
        raise SystemExit(f"wago.tools {name} {build}: {e}") from None
    rows = list(csv.DictReader(io.StringIO((body or b"").decode("utf-8-sig"))))
    if not rows:
        raise SystemExit(f"wago.tools has no {name} rows for {build}")
    return rows


def same_name(a: str | None, b: str | None) -> bool:
    """Deadmines and The Deadmines alike."""
    def n(x):
        return re.sub(r"^the ", "", (x or "").lower().strip())
    return bool(a and b) and n(a) == n(b)


def i(v) -> int:
    try:
        return int(float(v or 0))
    except ValueError:
        return 0


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower().replace("'", "")).strip("-")


# Polestar's FLOOR_PEOPLE (rust/crates/forge-data/src/codex/journal.rs): fewer
# recorded people and nobody knows when players go.
FLOOR_PEOPLE = 5


def ideal_of(levels: list[int], recorded: dict | None, override: dict | None) -> dict | None:
    """When players actually go (Polestar's floor, journal.rs levels_of):
    {from, p25, p90, people} from players' recorded entry levels, `from`
    their 25th percentile to one decimal (half away from zero, as Rust
    rounds) never under the range's bottom; the named exception's `from`
    (`codex`: an in-game check) over it. None when too few were recorded."""
    r = recorded or {}
    rec = None
    if (r.get("people") or 0) >= FLOOR_PEOPLE and isinstance(r.get("p25"), (int, float)):
        p = int(r["p25"] * 10 + 0.5) / 10
        rec = {"from": max(p, float(levels[0])), "p25": r["p25"], "p90": r.get("p90"), "people": r["people"]}
    if override and isinstance(override.get("floor"), (int, float)):
        return {**(rec or {}), "from": float(override["floor"]), "codex": True}
    return rec


def curated_ranges(rules: dict) -> dict[str, list[int]]:
    """Forever's new dungeons' ranges as the knowledge base curates them
    (data/kb/rules.json dungeon.forever_new, official): dungeon name ->
    [min, max]. They win over the Group Finder's MaxLevelSuggestion, which
    runs two over Blizzard's announcement for some (Alcaz Prison: 48-55 in
    the client, "Levels: 48-53" announced). The recommended range only:
    when players go stays `ideal` (ideal_of)."""
    rule = (rules.get("rules") or {}).get("dungeon.forever_new") or {}
    return {name: [int(d["levels"][0]), int(d["levels"][1])] for name, d in (rule.get("value") or {}).items()
            if len(d.get("levels") or []) == 2}


def curated_for(curated: dict[str, list[int]], map_name: str | None) -> list[int] | None:
    return next((lv for name, lv in curated.items() if same_name(name, map_name)), None)


def chain_parts(db: Path, titles: dict[str, str]) -> dict[str, list[int]]:
    """{quest id: [part, parts]} for chains of quests that share a title
    ("The Missing Diplomat" 1 to 17), from forever-db's prerequisites. Only
    straight chains: one with a fork has no single order, so it gets none."""
    nxt: dict[str, set] = {}
    prv: dict[str, set] = {}
    for line in (db / "data" / "quest_prereq.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        a, b = str(r["pre"]), str(r["quest"])
        if a != b and titles.get(a) and titles.get(a) == titles.get(b):
            nxt.setdefault(a, set()).add(b)
            prv.setdefault(b, set()).add(a)
    out: dict[str, list[int]] = {}
    seen: set[str] = set()
    for n in sorted(set(nxt) | set(prv), key=int):
        if n in seen:
            continue
        comp, todo = set(), [n]
        while todo:
            x = todo.pop()
            if x not in comp:
                comp.add(x)
                todo += [*nxt.get(x, ()), *prv.get(x, ())]
        seen |= comp
        if any(len(nxt.get(x, ())) > 1 or len(prv.get(x, ())) > 1 for x in comp):
            continue
        roots = [x for x in comp if not prv.get(x)]
        if len(roots) != 1:
            continue
        path = roots
        while nxt.get(path[-1]):
            path = [*path, next(iter(nxt[path[-1]]))]
        if len(path) == len(comp):
            out.update({x: [i + 1, len(path)] for i, x in enumerate(path)})
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def only_rewards(db: Path, gear: dict, unavailable: set[int]) -> dict[str, int]:
    """{item id: quest id} for the gear exactly one quest gives and nothing
    else does, so a character holding it handed that quest in (owner,
    2026-11-19: "it should see that I turned it in and got the reward").
    Kept: an item or choice reward of one quest only, with no creature or
    object that drops it (forever-db's item sources), no craft, drop or other
    quest in Polestar's gear data, and green or better (the gear data's quality).
    forever-db has no vendors and no binding; the quality floor keeps out
    what vendors sell (white goods, potions, bags). Anything another way
    gives could have reached the bags without the quest.

    The quests are forever-db's rewards and the gear data's quest sources
    together: forever-db has no reward rows for Forever's new quests (City
    of Dalaran's eight, 2026.11.1) while the gear data names them, so its
    rewards read as nobody's and two Dalaran quests handed in with the
    Recorder off stayed "open" with their reward worn."""
    reward_of: dict[int, set[int]] = {}
    for line in (db / "data" / "quest_reward.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("kind") in ("item", "choice"):
            reward_of.setdefault(int(r["id"]), set()).add(int(r["quest"]))
    for item, gs in (gear.get("sources") or {}).items():
        for s in gs:
            if s.get("kind") == "quest" and s.get("quest"):
                reward_of.setdefault(int(item), set()).add(int(s["quest"]))
    sourced = {int(json.loads(line)["item"])
               for line in (db / "data" / "item_source.jsonl").read_text(encoding="utf-8").splitlines()}
    out = {}
    for item, qs in reward_of.items():
        qs = qs - unavailable
        info = (gear.get("items") or {}).get(str(item)) or {}
        gs = (gear.get("sources") or {}).get(str(item)) or []
        if any(s.get("kind") != "quest" for s in gs):
            continue
        if len(qs) == 1 and item not in sourced and (info.get("quality") or 0) >= 2:
            out[str(item)] = next(iter(qs))
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def reward_quests(db: Path, who: dict) -> dict[str, list]:
    """{quest id: [side, race mask, class mask, [items], [choices]]} for every
    quest with an item reward: where gear comes from for the items Polestar's
    gear data has no source for (wow_forever_coach.gear, owner 2026-11-24: "knowing
    where to get the item is the important"). Side 0 both, 1 Alliance, 2
    Horde; a mask of 0 is everyone."""
    out: dict[str, list] = {}
    for line in (db / "data" / "quest_reward.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        q = str(r["quest"])
        if r.get("kind") not in ("item", "choice") or q not in who:
            continue
        row = out.setdefault(q, [*who[q], [], []])
        row[3 if r["kind"] == "item" else 4].append(int(r["id"]))
    return {k: [*v[:3], sorted(set(v[3])), sorted(set(v[4]))]
            for k, v in sorted(out.items(), key=lambda kv: int(kv[0]))}


def library_rewards(polestar: Path, items: dict, gates: dict, gear_quests: dict) -> dict:
    """Join the guide's declared reward items to the single hand-in whose tip names those choices."""
    guide = polestar / "guides" / "forever" / "miscellaneous" / "library-books.guide"
    if not guide.is_file():
        return {}
    header, *steps = re.split(r"^step ", guide.read_text(encoding="utf-8"), flags=re.M)
    groups = [line.split() for line in re.findall(r"^reward item ([0-9 ]+)$", header, re.M)]
    out = {}
    for step in steps:
        quests = set(re.findall(r"^  turnin (\d+)\b", step, re.M))
        if len(quests) != 1:
            continue
        q = quests.pop()
        if q not in gates or q in gear_quests:
            continue
        tips = " ".join(re.findall(r"^  tip (.+)$", step, re.M))
        for group in groups:
            if all(items.get(i) and items[i] in tips for i in group):
                side, races, classes = gates[q]
                # The side the guide documents: the step's own `only`, else each hand-in line's (v0.5.0
                # documents Greater Friend of the Library for both sides, one librarian each; v0.4.5.2 had
                # Alliance only on the step).
                sides = set(re.findall(r"^  only (Alliance|Horde)$", step, re.M)) or {
                    m or "both" for m in re.findall(rf"^  turnin {q}\b.*?(?: only (Alliance|Horde))?$", step, re.M)}
                if sides == {"Alliance"}:
                    side = 1
                elif sides == {"Horde"}:
                    side = 2
                out[q] = [side, races, classes, [], [int(i) for i in group]]
    return out


# forever-db's quest types the gear advice weighs (Classic's QuestInfo: 1
# Group, 41 PvP, 62 Raid, 81 Dungeon); 0 and the rest are plain quests.
WORK_TYPES = {1, 41, 62, 81}


def quest_work(db: Path, wanted: set[str], sourced_npcs: set[int],
               ui_names: dict[str, str] | None = None) -> tuple[dict, dict]:
    """({quest id: [type, foe, bring, objectives]}, {npc id: [name, level min, level max,
    rank]}) for the quests in `wanted` (the ones that give gear): what a
    quest really takes, for the gear advice (wow_forever_coach.questwork, owner
    2026-11-25: "a few recos here are easier said than done"). `type` is
    forever-db's quest type (WORK_TYPES, else 0); `foe` the strongest
    creature its objectives send the player to (a kill target, or the one
    creature that drops a collected item), by rank then level, as an npc id;
    `bring` the items it asks for that no creature drops and no object
    gives (made, bought, or carried from another quest); `objectives` how
    many it lists (0: a hand-in, or a gate the quest data doesn't say, like
    Library Books' milestones). The npcs map names
    every foe, and every creature ForeverDB.net names as a drop source
    (`sourced_npcs`): its level and rank (0 normal, 1 elite, 2 rare elite, 3
    boss, 4 rare) and, for a drop source, the zone it lives in: the one
    zone map (forever-db's ui_map frames, named by the client's UiMap)
    holding every spawn, else null (frames overlap their neighbours: a
    creature only places when one frame alone holds all its spawns)."""
    def rows(name):
        return [json.loads(line) for line in (db / "data" / name).read_text(encoding="utf-8").splitlines()]

    npc = {r["id"]: r for r in rows("npc.jsonl")}
    qtype = {str(r["id"]): r.get("type") or 0 for r in rows("quest.jsonl")}
    drops: dict[int, set[int]] = {}
    looted: set[int] = set()  # items an object gives (a chest, a bundle on the ground)
    for r in rows("item_source.jsonl"):
        if r.get("kind") == "npc":
            drops.setdefault(int(r["item"]), set()).add(int(r["id"]))
        elif r.get("kind") == "object":
            looted.add(int(r["item"]))
    objs: dict[str, list] = {}
    for r in rows("quest_objective.jsonl"):
        objs.setdefault(str(r["quest"]), []).append(r)

    def strength(n: int) -> tuple:
        x = npc.get(n) or {}
        rank = x.get("rank") or 0
        return (rank in (1, 2, 3), x.get("level_max") or 0, -n)

    out: dict[str, list] = {}
    used: set[int] = set()
    for q in sorted(wanted, key=int):
        foes, bring = set(), []
        for o in objs.get(q, []):
            t = o.get("target")
            if o.get("kind") == "kill" and t in npc:
                foes.add(int(t))
            elif o.get("kind") == "item" and t is not None:
                by = {n for n in drops.get(int(t), ()) if n in npc}
                if len(by) == 1:
                    foes |= by
                elif not drops.get(int(t)) and int(t) not in looted and int(t) not in bring:
                    bring.append(int(t))
        foe = max(foes, key=strength) if foes else None
        kind = qtype.get(q, 0) if qtype.get(q, 0) in WORK_TYPES else 0
        n = len(objs.get(q, []))
        if not (kind or foe or bring) and n:
            continue
        out[q] = [kind, foe, bring, n]
        if foe:
            used.add(foe)
    frames = [f for f in rows("ui_map.jsonl") if (ui_names or {}).get(str(f["ui_map"]))]
    spawns: dict[int, list] = {}
    for r in rows("spawn.jsonl"):
        if r.get("kind") == "npc" and r.get("id") in sourced_npcs:
            spawns.setdefault(r["id"], []).append(r)

    def zone_of(n: int) -> str | None:
        at = None
        for sp in spawns.get(n, []):
            hits = {f["ui_map"] for f in frames if f["map"] == sp["map"] and f["bottom"] <= sp["x"] <= f["top"]
                    and f["right"] <= sp["y"] <= f["left"]}
            at = hits if at is None else at & hits
        return ui_names[str(at.pop())] if at and len(at) == 1 else None

    npcs = {}
    for n in sorted(used | {x for x in sourced_npcs if x in npc}):
        x = npc[n]
        if x.get("name"):
            npcs[str(n)] = [x["name"], x.get("level_min") or 0, x.get("level_max") or 0, x.get("rank") or 0,
                            zone_of(n) if n in sourced_npcs else None]
    return out, npcs


WRIT = "Craftsman's Writ: "
# Polestar's Merchant's Favor guide hands in the writs it routes with the reputation each gives, from Forever's
# quest pages (its header): "turnin 94236 npc 4706       -- Big Bronze Bomb, 75 reputation".
GUIDE_TURNIN = re.compile(r"^\s*turnin (\d+) npc (\d+)\s*--.*?(\d+) reputation", re.M)
FAVOR_GUIDE = Path("guides") / "forever" / "reputation" / "merchants-favor.guide"


def writs(db: Path, items: dict[str, str], polestar: Path) -> dict[str, list]:
    """Forever's Craftsman's Writs (sam-dumont/wow-mcp#708): quest id -> [writ item, [[item, count], ...] it asks (count
    null when
    forever-db gives none), [turn-in NPCs], reputation or null]. The items and the turn-in NPCs are forever-db's
    (quest_objective, quest_end), else the NPC Polestar's Merchant's Favor guide hands it to; the reputation is
    that guide's (Forever's quest pages, for the writs it routes), null for the rest: the client and ForeverDB
    don't carry it."""
    titles = {}
    for line in (db / "data" / "quest.jsonl").read_text(encoding="utf-8").splitlines():
        q = json.loads(line)
        if (q.get("title") or "").startswith(WRIT):
            titles[q["id"]] = q["title"]
    need: dict[int, list] = {}
    for line in (db / "data" / "quest_objective.jsonl").read_text(encoding="utf-8").splitlines():
        o = json.loads(line)
        if o["quest"] in titles and o.get("kind") == "item":
            need.setdefault(o["quest"], []).append((o.get("n") or 0, o["target"], o.get("count")))
    ends: dict[int, list[int]] = {}
    for line in (db / "data" / "quest_end.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        if e["quest"] in titles and e.get("kind") == "npc":
            ends.setdefault(e["quest"], []).append(e["id"])
    guide = (polestar / FAVOR_GUIDE).read_text(encoding="utf-8")
    rep: dict[int, int] = {}
    by_guide: dict[int, set[int]] = {}
    for q, npc, r in GUIDE_TURNIN.findall(guide):
        rep[int(q)] = int(r)
        by_guide.setdefault(int(q), set()).add(int(npc))
    out = {}
    for q in sorted(titles):
        rows = sorted(need.get(q) or [])
        writ = next((t for _n, t, _c in rows if (items.get(str(t)) or "").startswith(WRIT)), None)
        asks = [[t, c] for _n, t, c in rows if t != writ]
        if writ is None or not asks:
            continue
        out[str(q)] = [writ, asks, sorted(set(ends.get(q) or by_guide.get(q) or ())), rep.get(q)]
    if len(out) < 100:
        raise SystemExit(f"only {len(out)} Craftsman's Writs with their items in forever-db")
    return out


def ui_continents(ui: list[dict]) -> dict[str, str]:
    """uiMap id -> the continent uiMap (Type 2) above it in UiMap's parents, for every zone map (Type 3) that
    has one: the continent a place is on."""
    by = {r["ID"]: r for r in ui}
    out = {}
    for r in ui:
        if r.get("Type") != "3":
            continue
        p, seen = by.get(r.get("ParentUiMapID")), set()
        while p and p["ID"] not in seen and p.get("Type") != "2":
            seen.add(p["ID"])
            p = by.get(p.get("ParentUiMapID"))
        if p and p.get("Type") == "2":
            out[r["ID"]] = p["ID"]
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def battlegrounds(rows: list[dict]) -> dict[str, list[int]]:
    """BattlemasterList: {battleground name: [min level, max level]}, the
    battlegrounds (InstanceType 3) that open at a level, the random queues
    left out (Battle for Gilneas, 0-0 at 1.60.1.71309: not open)."""
    return {r["Name_lang"]: [i(r["MinLevel"]), i(r["MaxLevel"])] for r in sorted(rows, key=lambda r: i(r["ID"]))
            if r.get("InstanceType") == "3" and i(r.get("MinLevel")) > 0
            and not r["Name_lang"].startswith("Random ")}


CALL_TO_ARMS = "Call to Arms: "


def packed_date(v) -> str | None:
    """A Holidays Date: the client's packed time (minute bits 0-5, hour 6-10,
    weekday 11-13, day-1 14-19, month-1 20-23, year-2000 24-28), as
    YYYY-MM-DDTHH:MM; None for an empty slot."""
    v = i(v)
    if v <= 0:
        return None
    return (f"{2000 + ((v >> 24) & 0x1F):04d}-{((v >> 20) & 0xF) + 1:02d}-{((v >> 14) & 0x3F) + 1:02d}"
            f"T{(v >> 6) & 0x1F:02d}:{v & 0x3F:02d}")


def holidays(rows: list[dict], names: list[dict]) -> dict[str, dict]:
    """Holidays and HolidayNames: the battleground weekends (Call to Arms:
    <battleground>), {holiday id: {name, battleground, looping, dates,
    durations_h}}. A looping holiday starts at its first date and comes back
    every sum(durations_h) hours, on for the first: Forever's three (1840-1842
    at 1.60.1.71309) run 168 h then wait 336 h, a 3-week rotation
    (wow_forever_coach.forever.call_to_arms). The others list each start."""
    name = {r["ID"]: r["Name_lang"] for r in names}
    out = {}
    for r in sorted(rows, key=lambda r: i(r["ID"])):
        n = name.get(r.get("HolidayNameID")) or ""
        if not n.startswith(CALL_TO_ARMS):
            continue
        dates = [d for d in (packed_date(r.get(f"Date_{k}")) for k in range(26)) if d]
        durations = [i(r.get(f"Duration_{k}")) for k in range(10)]
        durations = durations[:max((k + 1 for k, h in enumerate(durations) if h), default=0)]
        if dates and durations and durations[0] > 0:
            out[r["ID"]] = {"name": n, "battleground": n[len(CALL_TO_ARMS):], "looping": r.get("Looping") == "1",
                            "dates": dates, "durations_h": durations}
    return out


def xp_levels(rows: list[dict], cap: int = 60) -> dict[str, int]:
    """LevelExperience: {level: XP it needs to the next}, below the cap."""
    out = {i(r["Level"]): i(r["Experience"]) for r in rows if i(r.get("ContentSetID")) == 0}
    if any(lv not in out for lv in range(1, cap)):
        raise SystemExit("LevelExperience misses a level under the cap")
    return {str(lv): out[lv] for lv in range(1, cap)}


def spec_plans(sparse: list[dict], items: list[dict], names: list[dict]) -> dict:
    """The recipes only a profession specialisation can learn: {plans: {recipe
    item id: specialisation spell}, names: {spell: its name}}, from ItemSparse
    RequiredAbility on a recipe item (Item ClassID 9): Plans: Enchanted
    Battlehammer needs Master Hammersmith (17040). A character who knows or
    crafts one has that specialisation (wow_forever_coach.crafting.specialisation)."""
    recipe_items = {r["ID"] for r in items if r.get("ClassID") == "9"}
    plans = {r["ID"]: i(r["RequiredAbility"]) for r in sparse
             if r["ID"] in recipe_items and i(r.get("RequiredAbility")) > 0}
    spell_names = {r["ID"]: r["Name_lang"] for r in names}
    specs = sorted(set(plans.values()))
    return {"plans": {k: plans[k] for k in sorted(plans, key=int)},
            "names": {str(sp): spell_names.get(str(sp)) for sp in specs if spell_names.get(str(sp))}}


def faction_sides(rows: list[dict]) -> dict[str, dict]:
    """{faction id: {name, side}} for every faction with a reputation bar
    (ReputationIndex not -1), its side from its parents (SIDE_ROOTS), no
    `side` for a neutral one (the Steamwheedle Cartel's towns, Timbermaw
    Hold). A reputation's quartermaster sells to its side only: ForeverDB.net
    gives a vendor a side but no reputation one, and had Theramore's
    quartermaster as the Horde's (wow_forever_coach.gear.refdata.foreverdb_sources)."""
    by_id = {r["ID"]: r for r in rows}
    out: dict[str, dict] = {}
    for fid, r in by_id.items():
        if i(r["ReputationIndex"]) < 0 or not r.get("Name_lang"):
            continue
        side, at, seen = None, fid, set()
        while at and at != "0" and at not in seen:
            seen.add(at)
            if at in SIDE_ROOTS and at != fid:
                side = SIDE_ROOTS[at]
                break
            at = (by_id.get(at) or {}).get("ParentFactionID")
        out[fid] = {"name": r["Name_lang"], **({"side": side} if side else {})}
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def observed_encounters(fdb_items: dict, encounters: dict, maps: dict) -> dict:
    """NPC IDs seen at one instance, under that map's exact client encounter name."""
    locations = {}
    for row in fdb_items.values():
        for s in row.get("sources") or ():
            if s.get("kind") == "drop" and s.get("label") == "s" and s.get("npc") and s.get("instance"):
                locations.setdefault(str(s["npc"]), set()).add((s.get("boss"), str(s["instance"])))
    out = {}
    for npc, seen in locations.items():
        if len(seen) == 1:
            name, mid = next(iter(seen))
            m = maps.get(mid) or {}
            if m.get("type") == "dungeon" and m.get("area") and name in encounters.get(mid, ()):
                out[npc] = (name, m["area"])
    return out


def dungeon_creatures(rosters: dict, maps: dict, observed_bosses: dict) -> tuple:
    creatures, bosses = {}, set()
    for name, dungeon in rosters["dungeons"].items():
        candidates = [m for mid, m in maps.items() if m["type"] == "dungeon" and m.get("area") and
                      (int(mid) == dungeon.get("map") or (not dungeon.get("map") and same_name(name, m["name"])))]
        columns = rosters["mob_columns"].get(dungeon.get("basis"))
        if len(candidates) != 1 or not columns:
            continue
        for part in (dungeon, *(dungeon.get("wings") or {}).values()):
            for mob in part.get("mobs") or []:
                creatures.setdefault(str(mob[0]), set()).add((mob[1], candidates[0]["area"]))
                if mob[columns.index("boss")]:
                    bosses.add(str(mob[0]))
    credited = observed_bosses.keys() - bosses
    for npc, location in observed_bosses.items():
        roster = creatures.setdefault(npc, set())
        if not any(area == location[1] for _, area in roster):
            roster.add(location)
    bosses.update(observed_bosses)
    placed = {npc: next(iter(locations)) for npc, locations in creatures.items() if len(locations) == 1}
    return placed, bosses, credited


def dungeon_drops(drops: dict, item_sources: Path, placed: dict, bosses: set, credited: set,
                  gear_items: set[str], missing: set[str], rewards: dict) -> dict:
    """Prefer recorded dungeon loot, then a designed forever-db drop. A non-boss
    drop needs all the item's recorded NPC sources in the same dungeon."""
    seen_areas = {}
    for npc, recording in drops.items():
        area = placed[npc][1] if npc in placed else None
        for item in recording.get("items", {}):
            if item in missing:
                seen_areas.setdefault(item, set()).add(area)
    result = {}
    for npc, (name, area) in placed.items():
        for item, seen in drops.get(npc, {}).get("items", {}).items():
            if item not in gear_items or seen.get("trusted") is not True:
                continue
            # A second way of getting an item invalidates possession as proof of a quest hand-in.
            rewards.pop(item, None)
            if item in missing and (npc in bosses or seen_areas[item] == {area}):
                # Gear advice counts dungeon runs. A trash mob's per-kill rate doesn't measure runs.
                chance = seen.get("chance") if npc in bosses else None
                result.setdefault(item, []).append({"kind": "drop", "npc": int(npc), "npc_name": name, "zone": area,
                                                    "pct": chance, "voters": seen["voters"],
                                                    "via": "polestar-recording",
                                                    **({"placement": "foreverdb"} if npc in credited else {})})
    unplaced = missing - result.keys()
    for line in item_sources.read_text(encoding="utf-8").splitlines():
        s = json.loads(line)
        item, npc = str(s["item"]), str(s["id"])
        if item in unplaced and s["kind"] == "npc" and npc in placed:
            name, area = placed[npc]
            result.setdefault(item, []).append({"kind": "drop", "npc": int(npc), "npc_name": name, "zone": area,
                                                "pct": s.get("chance"), "via": "forever-db",
                                                **({"placement": "foreverdb"} if npc in credited else {})})
    return {k: sorted(v, key=lambda d: d["npc"]) for k, v in sorted(result.items(), key=lambda i: int(i[0]))}


def recorded_loot(recordings: dict, data: Path, maps: dict, placed: dict, wanted: set, rewards: dict) -> dict:
    """Direct sightings on named NPCs and game objects. An unplaced source keeps its identity."""
    out = {}
    for kind, file in (("drops", "npc"), ("objects", "object")):
        names = {}
        for line in (data / f"{file}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("name"):
                names[str(row["id"])] = row["name"]
        for sid, record in recordings[kind].items():
            if sid not in names:
                continue
            if kind == "drops":
                name, zone = placed.get(sid, (names[sid], None))
                source = {"kind": "drop", "npc": int(sid), "npc_name": name}
            else:
                zone = (maps.get(str(record.get("instance"))) or {}).get("area")
                source = {"kind": "container", "object": True, "object_id": int(sid), "name": names[sid]}
            if zone:
                source["zone"] = zone
            for item, seen in record["items"].items():
                if seen.get("trusted") is not True:
                    continue
                rewards.pop(item, None)
                if item in wanted:
                    # An ordinary mob's chance is per kill, never per dungeon run.
                    chance = None if kind == "drops" and zone else seen.get("chance")
                    out.setdefault(item, []).append({**source, "via": "polestar-recording",
                                                     "voters": seen["voters"], "pct": chance})
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--polestar", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--latest", action="store_true",
                    help="forever-db's newest release, written to tools/forever-db-tag first")
    ap.add_argument("--forever-db-cache", type=Path, help="where to keep the unpacked forever-db (default: a temp dir)")
    a = ap.parse_args(argv)
    if a.latest:
        upstream.pin_forever_db(upstream.latest_forever_db())
    v = upstream.pinned()
    cache = a.forever_db_cache or Path(tempfile.mkdtemp(prefix="forever-db-"))
    db = upstream.forever_db(v["forever_db"], cache, a.polestar)
    index = json.loads((db / "index.json").read_text())
    # The client tables at the newest build, not forever-db's: Forever adds
    # zones and dungeons faster than forever-db is published, and forever-db
    # 2026.11.1 (client 1.60.1.70532) predates The Drowned City (Map 2970).
    build = v["client_build"]

    gear = json.loads((OUT.parent / "gear-reference.json").read_text())
    codex = gear.get("quests") or {}
    corrections = json.loads((db / "corrections" / "quests.json").read_text())
    unavailable = {int(q) for q, change in corrections.items() if change.get("remove") is True}
    unavailable.update(int(q) for q, row in codex.items() if (row.get("name") or "").startswith("<NYI>"))
    quests: dict[str, list] = {}
    quest_gates = {}
    for line in (db / "data" / "quest.jsonl").read_text(encoding="utf-8").splitlines():
        q = json.loads(line)
        # An untitled record can still have the actual gates, zone and rewards.
        title = q.get("title") or codex.get(str(q["id"]), {}).get("name")
        if not title:
            continue
        quest_gates[str(q["id"])] = [q.get("side") or 0, q.get("races") or 0, q.get("classes") or 0]
        zone = q.get("zone_area") or 0
        quests[str(q["id"])] = [title, q.get("level") or 0, q.get("min_level") or 0, zone if zone > 0 else 0]

    parts = chain_parts(db, {k: v[0] for k, v in quests.items()})
    gear_quests = {q: row for q, row in reward_quests(db, quest_gates).items() if int(q) not in unavailable}

    # What a quest needs done first (forever-db, breadcrumbs left out: they
    # only point the way): {quest id: [[all of these], [any one of these]]}.
    pre: dict[str, list[list[int]]] = {}
    for line in (db / "data" / "quest_prereq.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("breadcrumb") or str(r["quest"]) not in quests:
            continue
        both = pre.setdefault(str(r["quest"]), [[], []])
        both[1 if r.get("mode") == "any" else 0].append(int(r["pre"]))
    for q, needs in FOREVER_PRE.items():
        if q in quests and all(str(n) in quests for n in needs):
            pre.setdefault(q, [[], []])[0].extend(needs)
    pre = {k: [sorted(set(v[0])), sorted(set(v[1]))] for k, v in sorted(pre.items(), key=lambda kv: int(kv[0]))}

    items = {}
    for line in (db / "data" / "item.jsonl").read_text(encoding="utf-8").splitlines():
        it = json.loads(line)
        if it.get("name"):
            items[str(it["id"])] = it["name"]

    # The gear data's drop zones, so a drop says when it is a dungeon's.
    rewards = only_rewards(db, gear, unavailable)
    # The quests that give gear (the gear data's, forever-db's rewards and
    # ForeverDB.net's quest sources) and ForeverDB.net's creature sources:
    # what quest_work describes.
    fdb = json.loads((OUT.parent / "foreverdb" / "item-sources.json").read_text())
    guide_quests = library_rewards(a.polestar, items, quest_gates, gear_quests)
    guide_quests = {q: row for q, row in guide_quests.items() if int(q) not in unavailable}
    wanted = set(gear_quests) | set(guide_quests) | set(gear.get("quests") or {})
    sourced_npcs = set()
    for e in (fdb.get("items") or {}).values():
        for x in e.get("sources") or []:
            if x.get("kind") == "quest" and x.get("quest"):
                wanted.add(str(x["quest"]))
            elif x.get("kind") in ("creature", "rare", "drop") and x.get("npc"):
                sourced_npcs.add(int(x["npc"]))
    ui = table("UiMap", build)
    # Zone maps only (UiMap type 3): a continent's frame holds every zone.
    ui_names = {r["ID"]: r["Name_lang"] for r in ui if r.get("Name_lang") and r["Type"] == "3"}
    areas = table("AreaTable", build)
    maps = {r["ID"]: r for r in table("Map", build)}
    by_area = {r["AreaTableID"]: r for r in maps.values() if INSTANCE.get(r["InstanceType"]) and i(r["AreaTableID"])}
    gfa = table("GroupFinderActivity", build)
    # Each instance's boss encounters by name: a quest that kills one is that
    # dungeon's (tools/dungeon_quests/export.py `boss`), wherever forever-db
    # zones it (The Saltseer Captain: no zone, its giver in Booty Bay).
    bosses: dict[str, set[str]] = {}
    for r in table("DungeonEncounter", build):
        if r.get("Name_lang"):
            bosses.setdefault(r["MapID"], set()).add(r["Name_lang"])
    factions = faction_sides(table("Faction", build))
    bgs = battlegrounds(table("BattlemasterList", build))
    bg_weekends = holidays(table("Holidays", build), table("HolidayNames", build))
    xp_table = xp_levels(table("LevelExperience", build))
    specs = spec_plans(table("ItemSparse", build), table("Item", build), table("SpellName", build))
    overrides = {r["key"]: r for r in json.loads((a.polestar / "data" / "codex" / "levels.json").read_text())["levels"]}
    observations = json.loads((a.polestar / "data" / "codex" / "recorded.json").read_text())
    recorded = observations.get("dungeons") or {}
    curated = curated_ranges(kb_rules())

    def levels(map_id: str, kind: str) -> list[int] | None:
        rows = [r for r in gfa if r["MapID"] == map_id and i(r["MinLevel"])]
        if kind == "dungeon":
            rows = [r for r in rows if r["DifficultyID"] == "1"] or rows
        if not rows:
            return None
        r = min(rows, key=lambda r: (i(r["MinLevel"]), i(r["ID"])))
        return [i(r["MinLevel"]), max(i(r["MinLevel"]), i(r["MaxLevelSuggestion"]))]

    # Every area and every map, named by a quest yet or not: a zone Forever
    # adds (Riverglades) or a dungeon (The Drowned City) resolves the day a
    # source names it. An area is a dungeon's or a raid's when its map is an
    # instance the Group Finder lists (a level range); the other instanced
    # maps (an event's copy of Stranglethorn Vale, Deadwind Pass) are in
    # `maps` with their type, their areas plain names. An instance's own
    # area (maps' `area`, forever.area_of_map) is the one that carries the
    # map's name: Map.AreaTableID (Blackrock Spire's 1583, on the continent),
    # else a top area of the map (Sunken Temple 1417, the zone forever-db's
    # quests use, not Map.AreaTableID's 1477, The Temple of Atal'Hakkar);
    # else Map.AreaTableID (The Stockade, Stormwind Stockade's). None else:
    # Nightmare Grove's lowest area is named Azshara, which isn't a raid.
    by_id = {r["ID"]: r for r in areas}
    on_map: dict[str, list[dict]] = {}
    for r in areas:
        on_map.setdefault(r["ContinentID"], []).append(r)
    out_maps: dict[str, dict] = {}
    for mid, m in maps.items():
        kind = INSTANCE.get(m["InstanceType"])
        top = sorted((r for r in on_map.get(mid, []) if r["ParentAreaID"] == "0" and r["AreaName_lang"]),
                     key=lambda r: i(r["ID"]))
        at = m["AreaTableID"] if i(m["AreaTableID"]) else None
        same = lambda r: same_name(r.get("AreaName_lang"), m["MapName_lang"])  # noqa: E731
        own = ((at if same(by_id.get(at) or {}) else None)
               or next((r["ID"] for r in top if same(r)), None)
               or at)
        mo = {"name": m["MapName_lang"], "type": MAP_TYPE.get(m["InstanceType"], m["InstanceType"])}
        if kind and own:
            mo["area"] = i(own)
        out_maps[mid] = mo

    out_areas: dict[str, dict] = {}
    for r in areas:
        aid = i(r["ID"])
        name = r.get("AreaName_lang") or ""
        if not name:
            continue
        m = maps.get(r["ContinentID"]) or {}
        if not INSTANCE.get(m.get("InstanceType", "")):
            # An instance whose area sits on the continent's map (Blackrock
            # Spire): the instance map names it as its own area.
            m = by_area.get(r["ID"]) or m
        kind = INSTANCE.get(m.get("InstanceType", ""))
        map_id = m.get("ID", r["ContinentID"])
        lv = levels(map_id, kind) if kind else None
        a_out: dict = {"name": name}
        if kind and lv:
            a_out["instance"] = kind
            # The instance's Map id: Polestar's entrances and keys are keyed on it
            # (route-reference.json `places.entrances`).
            a_out["map"] = i(map_id)
            o = overrides.get(slug(m.get("MapName_lang") or name)) or {}
            enter = lv[0]
            if o.get("max"):
                lv = [lv[0], min(lv[1], int(o["max"]))]
            kb_lv = curated_for(curated, m.get("MapName_lang") or name) if kind == "dungeon" else None
            if kb_lv:
                lv = kb_lv
            if bosses.get(str(map_id)):
                a_out["bosses"] = sorted(bosses[str(map_id)])
            a_out["levels"] = lv
            if kind == "dungeon":
                a_out["levels_from"] = "kb" if kb_lv else "client"
                a_out["can_enter"] = enter
                ideal = ideal_of(lv, recorded.get(str(map_id)), o)
                if ideal:
                    a_out["ideal"] = ideal
        out_areas[str(aid)] = a_out
    unnamed = sorted({str(v[3]) for v in quests.values() if v[3]} - set(out_areas), key=int)
    if unnamed:
        raise SystemExit(f"forever-db zones quests in areas client {build} doesn't name: {', '.join(unnamed)}")

    # uiMap id -> its name: where ForeverDB.net places a quest's giver, for a
    # quest forever-db doesn't have yet (wow_forever_coach.forever.ui_map).
    ui_maps = {r["ID"]: r["Name_lang"] for r in ui if r.get("Name_lang")}
    missing = sorted({str(s["zone"]) for ss in (gear.get("sources") or {}).values() for s in ss
                      if s.get("kind") == "drop" and s.get("zone")} - set(out_areas), key=int)
    if missing:
        raise SystemExit(f"the gear data's drop zones client {build} doesn't name: {', '.join(missing)}")

    game_items = json.loads((OUT.parent / "game-items.json").read_text())["items"]
    gear_items = set(game_items)
    known = {k for k, v in fdb["items"].items()
             if any(s.get("kind") != "quest" or (i(s.get("quest")) > 0 and i(s["quest"]) not in unavailable)
                    for s in v.get("sources") or [])}
    known.update(k for k, ss in gear["sources"].items() if any(s.get("quest") not in unavailable for s in ss))
    for rows in (gear_quests, guide_quests):
        known.update(str(item) for q in rows.values() for item in (*q[3], *q[4]))
    rosters = json.loads((OUT.parent / "dungeons" / "kill-xp.json").read_text())
    encounter_npcs = observed_encounters(fdb["items"], bosses, out_maps)
    placed, dungeon_bosses, credited = dungeon_creatures(rosters, out_maps, encounter_npcs)
    loot = dungeon_drops(observations["drops"], db / "data" / "item_source.jsonl", placed, dungeon_bosses, credited,
                         gear_items, gear_items - known, rewards)
    uncommon = {i for i, row in game_items.items() if (row.get("quality") or 0) >= 2}
    other_loot = recorded_loot(observations, db / "data", out_maps, placed, uncommon - known - loot.keys(), rewards)
    sourced_npcs.update(s["npc"] for ss in other_loot.values() for s in ss if "npc" in s and not s.get("zone"))
    # Independently checked fallbacks. Daily upstreams take priority. A known second
    # route also rules out using the item as proof that a quest was completed.
    review = json.loads(Path(__file__).with_name("reviewed-loot.json").read_text())
    for item in review["drops"].keys() | review["quest_supplies"].keys():
        rewards.pop(item, None)
    missing = uncommon - known - loot.keys() - other_loot.keys()
    reviewed = {item: row for item, row in review["drops"].items() if item in missing}
    sourced_npcs.update(row["npc"] for row in reviewed.values() if "npc" in row)
    work, npcs = quest_work(db, {q for q in wanted if q in quests}, sourced_npcs, ui_names)
    for item, row in reviewed.items():
        route = {"kind": "drop", "via": "reviewed-loot", **row}
        if route["via"] == "foreverdb":
            route["reviewed"] = True
        if "npc" in row:
            route["npc_name"] = npcs[str(row["npc"])][0]
        other_loot[item] = [route]
    other_loot = dict(sorted(other_loot.items(), key=lambda kv: int(kv[0])))

    doc = {
        "_notice": [*fdb["_notice"][:2], review["_notice"][0],
                    "NPC encounter placements use ForeverDB.net addon data under GPL-3.0 with its section 7(b) "
                    "attribution term. See data/foreverdb/LICENSE.txt, NOTICE.txt and COPYING.txt."],
        "schema": 1,
        "source": {
            "forever_db": {"version": index.get("version"), "client_build": index.get("clientBuild"),
                           "producer_commit": index.get("producerCommit"), "licence": "GPL-3.0"},
            "client_tables": {"via": "wago.tools", "product": "wowf", "build": build,
                              "tables": ["AreaTable", "Map", "UiMap", "GroupFinderActivity", "DungeonEncounter",
                                         "Faction", "BattlemasterList", "LevelExperience", "ItemSparse",
                                         "Item", "SpellName", "Holidays", "HolidayNames"],
                              "note": "Game data (c) Blizzard Entertainment, used as facts"},
            "guide_quests": "Polestar guides/forever/miscellaneous/library-books.guide (milestone reward choices)",
            "levels_exceptions": "Polestar data/codex/levels.json (max, floor)",
            "can_enter": "GroupFinderActivity MinLevel",
            "curated_levels": "the KB's rules.json dungeon.forever_new (Forever's new dungeons' recommended range, "
                              "levels_from kb; else the Group Finder's MinLevel to MaxLevelSuggestion, client)",
            "dungeon_drops": "Polestar trusted loot recordings and forever-db item_source (table rates), "
                             "matched to kill-xp.json or observed NPC IDs and client dungeon encounters",
            "encounter_placement": "ForeverDB.net observed NPC IDs and maps, checked against DungeonEncounter",
            "recorded_loot": "Polestar trusted NPC and object loot windows, named by the released forever-db",
            "reviewed_loot": review["source"],
            "ideal": "Polestar data/codex/recorded.json (players' 25th and 90th percentile entry level, people "
                     "with a boss kill) or data/codex/levels.json floor (codex)",
        },
        # quest id -> [title, level, minimum level, zone area id (0: none)]
        "quests": dict(sorted(quests.items(), key=lambda kv: int(kv[0]))),
        # quest id -> [part, parts] of a chain of quests with one title
        "parts": parts,
        # quest id -> [[every one of these first], [any one of these first]]
        "pre": pre,
        # item id -> name
        "items": dict(sorted(items.items(), key=lambda kv: int(kv[0]))),
        # item id -> the one quest that gives it (only_rewards)
        "rewards": rewards,
        "quest_supplies": review["quest_supplies"],
        "summons": review["summons"],
        "dungeon_drops": loot,
        "recorded_loot": other_loot,
        # quest id -> [side, race mask, class mask, [item rewards], [choice rewards]] (reward_quests)
        "gear_quests": gear_quests,
        # Explicit forever-db removals and Codex's <NYI> markers override acquisition routes from any source.
        "unavailable_quests": sorted(unavailable.intersection(map(int, wanted))),
        "guide_quests": guide_quests,
        # Quests without a reward row still gate gear found by other sources.
        "quest_gates": {k: quest_gates[k] for k in sorted(wanted & quest_gates.keys(), key=int)
                        if k not in gear_quests and any(quest_gates[k])},
        # quest id -> [type (1 group, 41 PvP, 62 raid, 81 dungeon, else 0), foe npc id, [items to bring],
        # objectives]
        # for the quests that give gear (quest_work)
        "quest_work": work,
        # npc id -> [name, level min, level max, rank (0 normal, 1 elite, 2 rare elite, 3 boss, 4 rare),
        # zone of a drop source or null]
        "npcs": npcs,
        # area id -> {name, instance: dungeon|raid, map: instance Map id, bosses: [encounter names],
        # levels: [min, max] recommended; dungeons also levels_from (kb|client), can_enter (the Group Finder's
        # minimum), ideal {from, p25, p90, people, codex} (when players go; absent: unknown)}: every area
        "areas": dict(sorted(out_areas.items(), key=lambda kv: int(kv[0]))),
        # map id -> {name, type: world|dungeon|raid|battleground|arena|scenario, area: an instance's own area}
        "maps": dict(sorted(out_maps.items(), key=lambda kv: int(kv[0]))),
        # faction id -> {name, side: Alliance|Horde (none: neutral)} (faction_sides)
        "factions": factions,
        # uiMap id -> its name (ForeverDB.net's quest givers' maps)
        "ui_maps": dict(sorted(ui_maps.items(), key=lambda kv: int(kv[0]))),
        # zone uiMap id -> its continent's uiMap id (UiMap's parents, ui_continents)
        "ui_continents": ui_continents(ui),
        # writ quest id -> [writ item, [[item, count]], [turn-in NPCs], reputation or null] (writs)
        "writs": writs(db, items, a.polestar),
        # battleground name -> [min level, max level] (BattlemasterList)
        "battlegrounds": bgs,
        # holiday id -> {name, battleground, looping, dates, durations_h}: the Call to Arms weekends (holidays)
        "holidays": bg_weekends,
        # level -> XP it needs to the next, under the cap (LevelExperience)
        "xp_levels": xp_table,
        # {plans: {recipe item: specialisation spell}, names: {spell: name}} (spec_plans)
        "spec_plans": specs,
    }
    # indent 1 (one key per line, like data/dungeons/wings.json): git merges disjoint changes, where the
    # one-line file conflicted on every PR that touched it (2026-11-25).
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(quests)} quests ({len(parts)} in chains), {len(items)} items "
          f"({len(rewards)} only from one quest), {len(out_areas)} areas "
          f"({sum(1 for x in out_areas.values() if 'instance' in x)} in instances), {len(out_maps)} maps, "
          f"{len(factions)} factions, forever-db {index.get('version')}, build {build}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
