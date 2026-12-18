"""The gear data files, read once: Polestar's gear reference joined with
the client's item tables (game-items.json), ForeverDB's sources and weights,
the Codex drops and the item sets (Reference, reference).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from wowstats import (
    crafting,
    forever,
    gearsets,
    itemeffects,
    levelweights,
    questwork,
)
from wowstats.gear.tables import CREDIT, LABEL_ORDER, PVP_RULE, STANDING_NAMES
from wowstats.kb import rules as kbrules
from wowstats.rates import drop_rate

_HERE = Path(__file__).resolve().parent  # wowstats/gear: its parent is wowstats/, then the checkout
# An installed wheel carries it as wowstats/data/; a checkout has it at the root.
BUNDLED = (_HERE.parent / "data" / "gear-reference.json", _HERE.parents[1] / "data" / "gear-reference.json")
WEIGHTS_FILES = (_HERE.parent / "data" / "foreverdb-weights.json", _HERE.parents[1] / "data" / "foreverdb-weights.json")
ITEMS_FILES = (_HERE.parent / "data" / "game-items.json", _HERE.parents[1] / "data" / "game-items.json")
SETS_FILES = (_HERE.parent / "data" / "item-sets.json", _HERE.parents[1] / "data" / "item-sets.json")
# Where gear comes from, ForeverDB.net's addon data (GPL-3.0 with an attribution
# term): tools/foreverdb_sources/export.py, docs/gear-reference.md.
SOURCES_FILES = (_HERE.parent / "data" / "foreverdb" / "item-sources.json",
                 _HERE.parents[1] / "data" / "foreverdb" / "item-sources.json")


@dataclass
class Reference:
    available: bool
    why: str = ""
    data: dict = field(default_factory=dict)
    # data/foreverdb-weights.json (weights_data()).
    weights: dict = field(default_factory=dict, repr=False)
    # likely_suffix's index, built on first use.
    peers: dict | None = field(default=None, repr=False, compare=False)
    # unsourced()'s list, built on first use.
    nowhere: list | None = field(default=None, repr=False, compare=False)

    @property
    def gear(self) -> dict:
        return self.data.get("gear") or {}

    def item(self, item_id) -> dict | None:
        return (self.data.get("items") or {}).get(str(item_id))

    def meta(self) -> dict:
        d = self.data
        return {"polestar": (d.get("polestar") or {}).get("version"), "tag": (d.get("polestar") or {}).get("tag"),
                "leveling": d.get("leveling"), "item_stats": d.get("item_stats"),
                "weights": dict(CREDIT)}

    def spec_weights(self, cls: str, key: str) -> dict | None:
        """Archived ForeverDB entry for research comparisons. Gameplay uses weights_for."""
        archive = self.weights if "specs" in self.weights else (weights_data() or {})
        return ((archive.get("specs") or {}).get(cls) or {}).get(key)


_LOCK = threading.Lock()
_WLOCK = threading.Lock()
_CACHE: dict[str, Reference] = {}


def reference_files() -> list[Path]:
    """The gear data files reference() tries, in order ([] when gear advice is off)."""
    setting = os.environ.get("GEAR_REFERENCE_FILE", "").strip()
    if setting.lower() == "off":
        return []
    return [Path(setting)] if setting else list(BUNDLED)


def reference() -> Reference:
    """The gear data, read once per file (GEAR_REFERENCE_FILE, else the bundled one)."""
    paths = reference_files()
    if not paths:
        return Reference(False, "gear advice is turned off (GEAR_REFERENCE_FILE=off)")
    key = "|".join(str(p) for p in paths)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        ref = Reference(False, "no gear data file (data/gear-reference.json) in this install")
        for p in paths:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("schema") == 1 and data.get("items"):
                if levelweights.data() is None:
                    ref = Reference(False, "no gear scoring profiles (data/level-weights.json) in this install")
                    break
                fdb = _read_weights(sets_only=True) or {}  # Optional item-set facts.
                game = game_items()
                if game is None:
                    ref = Reference(False, "no item data file (data/game-items.json) in this install")
                    break
                ref = Reference(True, data=with_game_items(data, game, fdb), weights=fdb)
                break
        _CACHE[key] = ref
        return ref


def with_game_items(polestar: dict, game: dict, fdb: dict) -> dict:
    """Polestar's gear data with the items from the game's own tables
    (owner, 2026-11-24: "can we get them from the game data instead?"):
    data/game-items.json, tools/game_items/export.py. Every item's stats,
    level, slot and class rules are the client's; Polestar's item table
    isn't read. Where gear comes from is ForeverDB.net's addon data first
    (data/foreverdb/item-sources.json, owner 2026-11-24: quests, vendors,
    drops with their measured chance, crafts, reputation, PvP); for an item
    it has nothing for, Polestar's sources (quest, drop, craft) and
    forever-db's quest rewards (data/forever-reference.json `gear_quests`).
    Polestar still says who wears what (`gear`). Client set membership and
    thresholds drive equipped comparisons. Standalone ladders keep the per-piece
    estimate (including ForeverDB's share for items only known from Era)."""
    items: dict[str, dict] = {}
    names: dict[str, str] = dict(polestar.get("names") or {})
    sets = fdb.get("sets") or {}
    catalog = item_sets() or {}
    client_sets = catalog.get("items") or {}
    definitions = catalog.get("sets") or {}
    era_only: list[str] = []
    old = polestar.get("items") or {}
    quest_supplies = forever.data().get("quest_supplies") or {}
    effects = itemeffects.for_items()
    for iid, e in (game.get("items") or {}).items():
        names[iid] = e["name"]
        items[iid] = {k: v for k, v in e.items() if k not in ("name", "dmg", "from")}
        # Who may wear it: the client's class mask, else Polestar's. The
        # client leaves about 50 class items open to every class (Tier 3, Atiesh,
        # the Zul'Gurub bracers: the server enforces those), Polestar knows.
        if not e.get("allow") and (old.get(iid) or {}).get("allow"):
            items[iid]["allow"] = old[iid]["allow"]
        if iid in quest_supplies:
            items[iid]["quest_supply"] = quest_supplies[iid]
        if iid in effects:  # a proc or on-use effect (wowstats.itemeffects)
            items[iid]["effect"] = effects[iid]
        if e.get("from") == "era":
            era_only.append(iid)
        if iid in client_sets:
            items[iid]["set"] = client_sets[iid]
        elif iid in sets and (not client_sets or e.get("from") == "era"):
            items[iid]["set"] = fdb_share(sets[iid])
    quests = dict(polestar.get("quests") or {})
    guide_quests = forever.data().get("guide_quests") or {}
    gear_quests = {**guide_quests, **(forever.data().get("gear_quests") or {})}
    # ForeverDB's sources first (owner, 2026-11-24); Polestar's and
    # forever-db's only for an item ForeverDB has none for.
    # Where a creature stands: ForeverDB's creature drops name the creature
    # only, Polestar's drop sources say its zone (Scorn: Scarlet Monastery).
    npc_zone = {x["npc"]: (x.get("zone"), x.get("zone_name")) for ss in (polestar.get("sources") or {}).values()
                for x in ss if x.get("kind") == "drop" and x.get("npc") and (x.get("zone") or x.get("zone_name"))}
    unavailable = set(forever.data().get("unavailable_quests") or ())

    def live(ss: list[dict]) -> list[dict]:
        return [s for s in ss if s.get("quest") not in unavailable]

    fdb_items, fdb_meta = foreverdb_sources(items, quests, gear_quests, sources_data(), npc_zone)
    fdb_items = {iid: kept for iid, ss in fdb_items.items() if (kept := live(ss))}
    sources = dict(fdb_items)
    for iid, ss in (polestar.get("sources") or {}).items():
        if iid in items and iid not in fdb_items and (kept := live(ss)):
            sources[iid] = kept
    for qid, (side, races, classes, rewards, choices) in gear_quests.items():
        mine = [str(x) for x in (*rewards, *choices) if str(x) in items and str(x) not in fdb_items]
        if not mine:
            continue
        via = {"via": "polestar-guide"} if qid in guide_quests else {}
        if qid not in quests:
            quests[qid] = _forever_quest(qid, side, races, classes, rewards, choices)
            if via:
                quests[qid]["from"] = via["via"]
        for iid in mine:
            got = sources.setdefault(iid, [])
            if not any(x.get("kind") == "quest" and str(x.get("quest")) == qid for x in got):
                got.append({"kind": "quest", "quest": int(qid), **via})
    for group in (forever.data().get("dungeon_drops") or {}, crafting.gear_sources(),
                  forever.data().get("recorded_loot") or {}):
        for iid, routes in group.items():
            if iid in items and not sources.get(iid):
                sources[iid] = routes
    for iid, ss in list(sources.items()):
        sources[iid] = client_gates(items[iid], ss)
    for iid, qid in quest_supplies.items():
        if iid in sources:
            permanent = [s for s in sources[iid] if s.get("quest") != qid]
            if permanent:
                sources[iid] = permanent
            else:
                del sources[iid]
    # All gear sources share one quest record. Fill the requirements even
    # when Polestar or a ForeverDB source installed a record first. A quest
    # done in a dungeon is that dungeon's, whoever made the record: Polestar
    # zones a quest by its giver and never flags a dungeon (Polestar v0.4.5.2
    # took over The Saltseer Captain, 95791, as Stranglethorn Vale, not a
    # dungeon quest, where forever-db puts it in The Drowned City).
    for qid in quests:
        side, races, classes = forever.quest_gates(qid)
        q = quests[qid]
        dungeon = (forever.area(forever.quest_dungeon(qid)) or {}).get("name")
        quests[qid] = {**q, "side": side if side in (1, 2) else q.get("side", 3),
                       "race": races or q.get("race", 0), "class": classes or q.get("class", 0),
                       "req": (forever.quest(qid) or {}).get("min_level") or q.get("req", 0),
                       **({"zone_name": dungeon, "dungeon": True} if dungeon else {})}
    return {**polestar, "items": items, "names": names, "sources": sources, "quests": quests,
            "era_only": era_only, "item_stats": {k: v for k, v in (game.get("source") or {}).items() if k != "tables"},
            "foreverdb": fdb_meta, "set_definitions": definitions, "set_membership": gearsets.membership(definitions)}


# Warsong Gulch's reputation by side. The client gates its gear with
# MinFactionID 0 (each side reads its own): all 127 such items in ItemSparse
# 1.60.1.71309 are sold by Kelm Hargunth or Illiyana Moonblaze, the two Warsong
# quartermasters (ForeverDB's vendors).
WSG_REPUTATION = {1: 890, 2: 889}


def client_gates(info: dict, srcs: list[dict]) -> list[dict]:
    """An item's sources with the gates the client puts on it
    (data/game-items.json `rep`, `pvp_rank`): ForeverDB lists most battleground
    and Darkspear gear as a bare vendor (Raider Gauntlets, Legionnaire's
    Band), which then read as a buy. Its quartermaster becomes that gate's.
    A vendor of the PvP rule's (Captain Dirgehammer's Premier gear) whose rank
    no source has gets a rank nobody knows: a gate, never a plain buy."""
    vendors = [s for s in srcs if s.get("kind") == "vendor"]
    if not vendors:
        return srcs
    out = list(srcs)
    rep = info.get("rep")
    if rep:
        fid, std = rep
        standing = STANDING_NAMES.get(std + 1)
        if fid:
            fids = [fid]
        else:
            fids = [WSG_REPUTATION[info["side"]]] if info.get("side") in WSG_REPUTATION else \
                list(WSG_REPUTATION.values())
        have = {str(s.get("faction")) for s in srcs if s.get("kind") == "reputation"}
        for f in fids:
            fac = forever.faction(f) or {}
            if str(f) in have:
                out = [{**s, "standing": standing} if s.get("kind") == "reputation" and str(s.get("faction")) == str(f)
                       else s for s in out]
                continue
            out.append({"via": "client", "kind": "reputation", "faction": f, "faction_name": fac.get("name"),
                        "standing": standing, "side": fac.get("side")})
        # The quartermaster sells for that reputation (is_pvp, reputation_id):
        # Warsong's own side's when the item is both sides'.
        out = [{**s, "reputation": fids[0] if len(fids) == 1 else WSG_REPUTATION.get(_SIDE.get(s.get("side")), fids[0])}
               if s.get("kind") == "vendor" and not s.get("reputation") else s for s in out]
    if not any(s.get("kind") == "pvp" for s in out):
        rank = info.get("pvp_rank")
        if rank is None and not rep and not any(s.get("reputation") for s in vendors) and any(
                str(s.get("npc")) in (_rule_value(PVP_RULE).get("vendors") or {}) for s in vendors):
            rank = 0  # a rank no data names
        if rank is not None:
            out.append({"via": "client", "kind": "pvp", "rank": rank or None})
    return out


def _forever_quest(qid: str, side, races, classes, rewards, choices) -> dict:
    fq = forever.quest(qid) or {}
    return {"name": fq.get("name"), "level": fq.get("level") or 0, "req": fq.get("min_level") or 0,
            "side": side if side in (1, 2) else 3, "zone_name": forever.quest_zone(qid), "race": races,
            "class": classes, "dungeon": forever.quest_dungeon(qid) is not None,
            "choices": list(choices), "items": list(rewards), "from": "forever-db"}


_SIDE = {"Alliance": 1, "Horde": 2}


def foreverdb_sources(items: dict, quests: dict, gear_quests: dict, data: dict | None,
                      npc_zone: dict | None = None) -> tuple[dict, dict]:
    """({item: [raw source]}, the file's source block) from
    data/foreverdb/item-sources.json, in the raw shape _source reads, each
    with `via: foreverdb` and its `label`. A quest ForeverDB names that the
    quest table hasn't is added from forever-db (its race and class masks)
    or from ForeverDB itself; `quests` is filled in place. npc_zone: {npc:
    (area id, zone name)} for creature drops ForeverDB places nowhere."""
    if not data:
        return {}, {}
    npcs, insts = data.get("npcs") or {}, data.get("instances") or {}
    out: dict[str, list] = {}
    for iid, e in (data.get("items") or {}).items():
        if iid not in items:
            continue
        if e.get("side") in _SIDE:
            items[iid]["side"] = _SIDE[e["side"]]
        raw = []
        gate = next((x.get("faction") for x in e.get("sources") or [] if x.get("kind") == "reputation"), None)
        sided, gate_side = side_of_gate(e.get("sources") or [])
        if not sided and not any(x.get("side") for x in e.get("sources") or [] if x.get("kind") == "vendor"):
            # No vendor side to keep: Classic's reputation is the only word on
            # the side (Don Julio's Band, Stormpike's Thanthaldis Snowgleam,
            # was offered to the Horde, 2026-12-07).
            sided, gate_side = side_of_gate(e.get("sources") or [], ("f", "s", "k"))
        for x in sorted(e.get("sources") or [], key=lambda x: LABEL_ORDER.get(x.get("label"), 9)):
            k, base = x.get("kind"), {"via": "foreverdb", "label": x.get("label")}
            if k == "quest":
                quest_id = int(x.get("quest") or 0)
                if quest_id <= 0:  # ForeverDB also includes unverified chain notes with ID 0.
                    continue
                q = str(quest_id)
                if q not in quests:
                    gq = gear_quests.get(q)
                    if gq:
                        quests[q] = _forever_quest(q, *gq)
                    else:
                        # A quest Forever added after forever-db's release
                        # (Saving Sunnyglade, 94877) is zoned where ForeverDB
                        # places its giver, unless a dungeon claims it.
                        fq = forever.quest(q) or {}
                        quests[q] = {"name": fq.get("name") or x.get("name"), "level": fq.get("level") or 0,
                                     "req": fq.get("min_level") or x.get("min_level") or 0,
                                     "side": _SIDE.get(x.get("side"), 3),
                                     "zone_name": forever.quest_zone(q, (x.get("giver") or {}).get("map")),
                                     "dungeon": forever.quest_dungeon(q) is not None, "from": "foreverdb"}
                raw.append({**base, "kind": "quest", "quest": quest_id})
            elif k == "drop" and not x.get("boss"):
                # Seen dropping in an instance, from no boss: a random drop
                # players saw there (Gloom Reaper in Scarlet Monastery), not
                # a reason to run that dungeon.
                inst = insts.get(str(x.get("instance"))) or {}
                raw.append({**base, "kind": "drop", "world": True, "pct": x.get("pct"),
                            "zone_name": inst.get("name") or (forever.area(forever.area_of_map(x.get("instance")))
                                                              or {}).get("name")})
            elif k == "drop":
                inst = insts.get(str(x.get("instance"))) or {}
                aid = forever.area_of_map(x.get("instance"))
                raw.append({**base, "kind": "drop", "npc": x.get("npc"), "npc_name": x.get("boss"),
                            "pct": drop_rate(x.get("pct"), x.get("kills")), "kills": x.get("kills"), "zone": aid,
                            # How many of the kills dropped it, for "seen 8 times over 17 kills".
                            **({"seen": round(x["pct"] * x["kills"] / 100)} if x.get("pct") is not None
                               and x.get("kills") else {}),
                            "instance_map": x.get("instance"),
                            "zone_name": (forever.area(aid) or {}).get("name") or inst.get("name"),
                            "raid": bool(x.get("raid"))})
            elif k in ("creature", "rare"):
                aid, zname = (npc_zone or {}).get(x.get("npc")) or (None, None)
                zname = zname or (npcs.get(str(x.get("npc"))) or {}).get("zone")
                name = x.get("name")
                if not aid and not zname and x.get("npc"):
                    # Placed nowhere upstream (forever-db 2026.11.2 has
                    # Krol'dok Stronghold's bosses with no spawn): a boss the
                    # client's encounter list names is in that dungeon.
                    known = name if name and not re.fullmatch(r"NPC \d+", str(name)) else \
                        questwork.creature(x["npc"]).get("name")
                    aid = forever.encounter_area(known)
                    if aid:
                        name, zname = known, (forever.area(aid) or {}).get("name")
                raw.append({**base, "kind": "drop", "npc": x.get("npc"), "npc_name": name,
                            "pct": x.get("pct"), "rare": k == "rare", "zone": aid, "zone_name": zname})
            elif k == "world":
                raw.append({**base, "kind": "drop", "world": True, "level_min": x.get("level_min"),
                            "level_max": x.get("level_max")})
            elif k == "craft":
                raw.append({**base, "kind": "craft", "spell": x.get("spell"), "profession": x.get("profession"),
                            "skill": x.get("skill")})
            elif k == "vendor":
                n = npcs.get(str(x.get("npc"))) or {}
                # Next to a reputation the vendor is its quartermaster: it
                # sells to the reputation's side and is that gate (is_pvp).
                raw.append({**base, "kind": "vendor", "npc": x.get("npc"), "npc_name": n.get("name"),
                            "zone_name": n.get("zone"), "map": n.get("map"), "x": n.get("x"), "y": n.get("y"),
                            "price": x.get("price"),
                            "side": gate_side if sided else x.get("side"),
                            **({"reputation": gate} if gate is not None else {})})
            elif k == "reputation":
                raw.append({**base, "kind": "reputation", "faction": x.get("faction"),
                            "faction_name": x.get("faction_name"), "standing": x.get("standing"),
                            "side": gate_side if sided else _vendor_side(e.get("sources") or [])})
            elif k == "pvp":
                raw.append({**base, "kind": "pvp", "rank": x.get("rank"), "side": x.get("side")})
            elif k in ("container", "object"):
                raw.append({**base, "kind": "container", "name": x.get("name"), "item": x.get("item"),
                            "object": k == "object", "pct": x.get("pct")})
        if raw:
            out[iid] = codex_over(iid, raw)
    src = data.get("source") or {}
    return out, {k: src.get(k) for k in ("name", "url", "build", "data_version")}


def side_of_gate(srcs: list[dict], labels: tuple = ("f", "s")) -> tuple[bool, str | None]:
    """(known, the side of the reputation an item's ForeverDB sources ask
    for: Alliance, Horde or None for a neutral one) from the client's
    Faction table (forever.faction). Not known when there is no reputation, one
    the table doesn't know, or one only Classic's data names (label k or c):
    then each source keeps ForeverDB's side.

    ForeverDB gives a vendor a side but a reputation none, and its vendor
    sides can be wrong: Theramore's quartermaster Bryanna Embreeze is the
    Horde's there, so Volunteer's Lucky Seal never reached an Alliance
    character and was offered to the Horde (2026-11-25); Ratchet's and Booty
    Bay's are too, neutral towns. Only a reputation Forever's own data
    names (f, s) decides: Classic's names one side's faction for gear both
    quartermasters sell (Rune of Duty: Warsong Outriders, seen sold by
    Silverwing's Illiyana Moonblaze). `labels` widens that when no vendor
    has a side of its own."""
    reps = [x.get("faction") for x in srcs if x.get("kind") == "reputation" and x.get("label") in labels]
    known = [forever.faction(f) for f in reps]
    if not reps or any(f is None for f in known) or len({f.get("side") for f in known}) != 1:
        return False, None
    return True, known[0].get("side")


def _vendor_side(srcs: list[dict]) -> str | None:
    """A reputation's side when the Faction table doesn't know it: its
    quartermaster's, as ForeverDB gives it (one side for every vendor)."""
    sides = {x.get("side") for x in srcs if x.get("kind") == "vendor"}
    return next(iter(sides)) if len(sides) == 1 else None


_SOURCES: list = []
_CODEX: list = []
CODEX_FILES = (_HERE.parent / "data" / "codex-drops.json", _HERE.parents[1] / "data" / "codex-drops.json")
# The two-sided 95% normal quantile: a Codex rate outside the Wilson interval
# of ForeverDB's sighting at this level disagrees with it beyond its sample.
Z95 = 1.96


def codex_drops() -> dict:
    """data/codex-drops.json (tools/codex_drops/): {"items": {item: [[creature,
    name, pct, instance map, provenance]]}, "provenance": {letter: words}},
    Polestar's Codex drop rows for the items ForeverDB saw drop from a boss,
    read once; {} without it."""
    with _WLOCK:
        if not _CODEX:
            got: dict = {}
            for p in CODEX_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1:
                    got = d
                    break
            _CODEX.append(got)
        return _CODEX[0]


def wilson(seen: int, kills: int) -> tuple[float, float]:
    """The 95% Wilson interval, in percent, of a rate seen `seen` times over `kills`."""
    p, n = seen / kills, kills
    mid = (p + Z95 * Z95 / (2 * n)) / (1 + Z95 * Z95 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95 * Z95 / (4 * n * n)) / (1 + Z95 * Z95 / n)
    return (mid - half) * 100, (mid + half) * 100


def _from_words(prov: str) -> str:
    names = (codex_drops().get("provenance") or {})
    return ", ".join(names.get(c, c) for c in prov)


def _seen_words(s: dict) -> str:
    """ForeverDB's sighting in words: "Infurnus 8 times over 17 kills"."""
    if s.get("seen") is not None and s.get("kills"):
        return f"{s['npc_name']} {s['seen']} time{'s' if s['seen'] != 1 else ''} over {s['kills']} kills"
    return s["npc_name"] + (f" over {s['kills']} kills" if s.get("kills") else "")


def codex_over(iid: str, raw: list[dict]) -> list[dict]:
    """An item's ForeverDB sources with its observed boss drops (label s)
    checked against Polestar's Codex (data/codex-drops.json), per instance.
    ForeverDB's counts of 12 to 40 kills credit loot to the wrong boss (Fang
    of Magmatus to Infurnus in the Hall of Thanes, Mograine's Might to
    Whitemane, whose kill ends their shared encounter, Deadmines trash loot
    to whichever boss died next); both are observations, so neither
    overturns the other (docs/kb.md, "Sources and licensing"), and a disagreement
    stays explicit:

    - the Codex names ForeverDB's boss: that boss, firm. A sighting without
      a rate takes the Codex's; a Codex rate outside the sighting's 95%
      Wilson interval makes the rate `uncertain`, both said.
    - the Codex names another creature there from Forever evidence (its
      `l` recordings or `e` client rows): the Codex's creature leads,
      `uncertain`, ForeverDB's sightings beside it as `observed` with what
      they saw over how many kills.
    - Codex rows from Classic data only (Questie, pfQuest, web databases)
      rank under a Forever sighting: ForeverDB's stays as it is.
    """
    rows = (codex_drops().get("items") or {}).get(str(iid))
    seen = [s for s in raw if s.get("kind") == "drop" and s.get("label") == "s" and s.get("npc_name")
            and s.get("instance_map") is not None]
    if not rows or not seen:
        return raw
    out = list(raw)
    for m in dict.fromkeys(s["instance_map"] for s in seen):
        here = [r for r in rows if r[3] == m]
        mine = [s for s in seen if s["instance_map"] == m]
        if not here:
            continue
        ids, names = {r[0] for r in here}, {r[1] for r in here}
        hit = [s for s in mine if s.get("npc") in ids or s["npc_name"] in names]
        if hit:
            for s in hit:
                r = next(r for r in here if r[0] == s.get("npc") or r[1] == s["npc_name"])
                codex = {"boss": r[1], "pct": r[2], "from": _from_words(r[4])}
                new = {**s, "codex": codex}
                if s.get("pct") is None and r[2] is not None:
                    # The Codex's rate, not counted over ForeverDB's few kills.
                    new.update(pct=r[2], kills=None, seen=None, rate_from="codex")
                elif r[2] is not None and s.get("seen") is not None and s.get("kills"):
                    lo, hi = wilson(s["seen"], s["kills"])
                    if not lo <= r[2] <= hi:
                        new["uncertain"] = True
                out = [new if x is s else x for x in out]
            continue
        lead = [r for r in here if set(r[4]) & {"l", "e"}]
        if not lead:
            continue
        r = max(lead, key=lambda r: ("e" in r[4], "l" in r[4], len(r[4]), r[2] or 0))
        codex = {"boss": r[1], "pct": r[2], "from": _from_words(r[4])}
        observed = [{"boss": x["npc_name"], "pct": x.get("pct"), "kills": x.get("kills"),
                     **({"seen": x["seen"]} if x.get("seen") is not None else {})} for x in mine]
        # The Codex's creature already a creature source (Stonemason Cloak:
        # Defias Miner, which ForeverDB credits to Rhahk'Zor too): that
        # source leads, the instance's sightings fold in.
        mob = next((s for s in out if s.get("kind") == "drop" and not any(s is x for x in seen) and not s.get("world")
                    and (s.get("npc") == r[0] or s.get("npc_name") == r[1])), None)
        # Its rate: the Codex's, or without one ForeverDB's best counted
        # sighting there, with its kills (the item drops in that run either
        # way; only the boss is in doubt).
        rated = [x for x in mine if x.get("pct") is not None]
        best = max(rated, key=lambda x: (x.get("kills") or 0, x["pct"])) if rated and r[2] is None else None
        rate = ({"pct": best["pct"], "kills": best.get("kills"), "seen": best.get("seen")} if best
                else {"pct": r[2], "kills": None, "seen": None, "rate_from": "codex"})
        lead_src = {**(mob or mine[0]), **({} if mob else {"npc": r[0], "npc_name": r[1]}), **rate,
                    "uncertain": True, "codex": codex, "observed": observed}
        first = mob or mine[0]
        out = [lead_src if s is first else s for s in out]
        out = [s for s in out if s is lead_src or not any(s is x for x in mine)]
    return out


def sources_data() -> dict | None:
    """data/foreverdb/item-sources.json (tools/foreverdb_sources/), read once."""
    with _WLOCK:
        if not _SOURCES:
            got = None
            for p in SOURCES_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and d.get("items"):
                    got = d
                    break
            _SOURCES.append(got)
        return _SOURCES[0]


_GAME: list = []
_SETS: list = []


def item_sets() -> dict | None:
    """data/item-sets.json (tools/game_items/sets.py), read once."""
    with _WLOCK:
        if not _SETS:
            got = None
            for p in SETS_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and isinstance(d.get("items"), dict):
                    got = d
                    break
            _SETS.append(got)
        return _SETS[0]


def fdb_share(share: dict) -> dict:
    """A ForeverDB set share in the client file's units: its "% hit" and
    "% crit" kept as percent, made rating (PCT_RATING: 10 and 14)."""
    per = {"hitRating": 10, "critRating": 14}
    return {k: round(v * per.get(k, 1), 4) for k, v in share.items()}


def game_items() -> dict | None:
    """data/game-items.json (tools/game_items/export.py), read once."""
    with _WLOCK:
        if not _GAME:
            got = None
            for p in ITEMS_FILES:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1 and d.get("items"):
                    got = d
                    break
            _GAME.append(got)
        return _GAME[0]


def _read_weights(*, sets_only: bool) -> dict | None:
    for path in WEIGHTS_FILES:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("schema") != 1:
            continue
        if sets_only and isinstance(data.get("sets"), dict):
            return {"sets": data["sets"]}
        if not sets_only and data.get("specs"):
            return data
    return None


_WEIGHTS: list = []


def weights_data() -> dict | None:
    """The archived tables, loaded only when a comparison asks for them."""
    with _WLOCK:
        if not _WEIGHTS:
            _WEIGHTS.append(_read_weights(sets_only=False))
        return _WEIGHTS[0]


_RULE_VALUES: dict[str, dict] = {}


def _rule_value(name: str) -> dict:
    """A knowledge-base rule's value, read once per process (every source of
    every item asks)."""
    if name not in _RULE_VALUES:
        _RULE_VALUES[name] = ((kbrules.static_rule(name) or {}).get("value")) or {}
    return _RULE_VALUES[name]
