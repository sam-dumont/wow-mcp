"""Profession and riding trainers (data/trainers-reference.json, built by
tools/trainers/export.py from Polestar's shipped guides): who teaches a rank
on Forever, where they stand, the level it needs and the price the guide
gives, with whose price it is. A rank the data has no trainer for gives
None: the page says so and links Wowhead's search, it never guesses."""

from __future__ import annotations

import json
import threading
import urllib.parse
from pathlib import Path

from wow_forever_coach import craftdata, itemdata, profcaps, route
from wow_forever_coach.kb import rules as kbrules

from . import forever
from .links import WOWHEAD_BASE, wowhead_url

_HERE = Path(__file__).resolve().parent
BUNDLED = (_HERE / "data" / "trainers-reference.json", _HERE.parent / "data" / "trainers-reference.json")
PRIMARY = {164: "Blacksmithing", 165: "Leatherworking", 171: "Alchemy", 182: "Herbalism", 186: "Mining",
           197: "Tailoring", 202: "Engineering", 333: "Enchanting", 393: "Skinning", 755: "Jewelcrafting"}
SIDES = {"alliance": "A", "horde": "H"}
# The riding reminder's keys: the race's token without spaces.
RACE_KEYS = {"Night Elf": "NightElf", "Undead": "Scourge", "Forsaken": "Scourge"}

_lock = threading.Lock()
_data: dict | None = None


def data() -> dict:
    global _data
    with _lock:
        if _data is None:
            _data = {"professions": {}, "riding": {}}
            for p in BUNDLED:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and d.get("schema") == 1:
                    _data = d
                    break
        return _data


def side(faction: str | None) -> str | None:
    return SIDES.get(str(faction or "").lower())


def place(t: dict) -> dict:
    """A trainer as the page shows it: name, Wowhead link, zone with its
    own link, map coordinates."""
    z = t.get("zone")
    zid = forever.area_id(z)
    return {"npc": t["npc"], "name": t["name"], "url": wowhead_url("npc", t["npc"]), "x": t.get("x"),
            "y": t.get("y"), "zone": {"name": z, "id": zid, "url": wowhead_url("zone", zid) if zid else None}}


def search_url(text: str) -> str:
    return f"{WOWHEAD_BASE}/search?q={urllib.parse.quote(text)}"


def rank(skill_id: int, rank_no: int) -> dict | None:
    """{name, max, level, price_copper, price_scope, trainers} of a rank, or
    None when the guides have no trainer for it."""
    return ((data().get("professions") or {}).get(str(skill_id)) or {}).get("ranks", {}).get(str(rank_no))


def rank_price(skill_id: int, rank_no: int | None, row: dict | None) -> int | None:
    """Base copper from the Forever guide, then the primary-profession rule,
    then the guide's Classic estimate. Secondary skills have their own prices."""
    row = row or {}
    price = row.get("price_copper")
    if price and "Classic" not in str(row.get("price_scope") or ""):
        return price
    if skill_id in PRIMARY:
        costs = (kbrules.static_rule("profession.training_cost") or {}).get("value") or {}
        if str(rank_no) in costs:
            return int(costs[str(rank_no)])
    return price


def unchecked(row: dict | None) -> str | None:
    """"not re-checked since build N" for a rank price taken from the pinned guide notes
    (tools/polestar_notes.py) once the client build the repo's data is built at (data/game-items.json) is no
    longer the pin's: the price may have moved since. None otherwise."""
    pin = (data().get("source") or {}).get("polestar_notes") or {}
    if not row or not pin.get("build") or not pin.get("tag") or pin["tag"] not in (row.get("price_scope") or ""):
        return None
    now = ((itemdata.game_items() or {}).get("source") or {}).get("build")
    return f"not re-checked since build {pin['build']}" if now and now != pin["build"] else None


def for_side(trainers: list[dict], faction: str | None) -> list[dict]:
    """The trainers the character can use: its side's and the neutral ones
    (all of them when the side isn't known). In the data's order, by zone:
    never by distance from the character (the /zogzog/ page must not say
    where it is)."""
    s = side(faction)
    return [place(t) for t in trainers if not s or s in t.get("side", "AH")]


def riding(race: str | None, faction: str | None) -> dict | None:
    """{trainer, tiers, price_scope} for the race's riding trainer, or None."""
    r = data().get("riding") or {}
    if not race:
        return None
    key = f"Skyborne:{faction}" if race == "Skyborne" else RACE_KEYS.get(race, race.replace(" ", ""))
    t = (r.get("trainers") or {}).get(key)
    if not t:
        return None
    return {"trainer": place(t), "tiers": r.get("tiers") or {}, "price_scope": r.get("price_scope")}


def not_class_trainers() -> frozenset[int]:
    """The NPC IDs the data knows as profession or riding trainers: a
    trainer window from one of them is no class training."""
    d = data()
    ids = {t["npc"] for p in (d.get("professions") or {}).values() for r in (p.get("ranks") or {}).values()
           for t in r.get("trainers") or [] if isinstance(t.get("npc"), int)}
    ids |= {t["npc"] for t in ((d.get("riding") or {}).get("trainers") or {}).values() if isinstance(t.get("npc"), int)}
    return frozenset(ids)


def where(t: dict, faction: str | None, level: int | None, here: str | None, need_level: int | None = None) -> dict:
    """A trainer with where it stands and how hard it is to reach, from data (sam-dumont/wow-mcp#708, owner: "take into
    account
    difficult to reach trainers like enchanters in Uldaman"): {name, npc_id, zone, x, y, continent, reach:
    {hard, why: [...]}}. `t` is a trainers-reference row ({npc, name, map, x, y, side, zone}) or a
    knowledge-base one ({name, where}: the place it names resolved through the client's areas, an instance with
    its levels and way in). `here`: the continent the character is on (None: not known)."""
    letter = side(faction)
    out = {"name": t.get("name"), "npc_id": t.get("npc") or forever.npc_id(t.get("name"))}
    why: list[str] = []
    hard = False
    inst = None
    if t.get("map"):
        out.update(zone=t.get("zone") or forever.ui_map(t["map"]), x=t.get("x"), y=t.get("y"),
                   continent=forever.continent(t["map"]))
        owner = forever.CAPITALS.get(t["map"])
        if letter and owner and owner != letter:
            hard = True
            why.append(f"in {out['zone']}, the other side's capital")
    elif t.get("where"):
        aid = forever.area_id(t["where"])
        a = forever.area(aid) or {}
        out["zone"] = t["where"]
        if a.get("instance"):
            inst = a
    if inst:
        hard = True
        ent = route.entrance(route.places(), inst, faction) or {}
        lo, hi = inst.get("levels") or [None, None]
        out["inside"] = {"instance": inst["name"], "kind": inst["instance"], "levels": inst.get("levels"),
                         "can_enter": inst.get("can_enter"),
                         **({"entrance": {k: ent[k] for k in ("zone", "x", "y") if ent.get(k) is not None}}
                            if ent else {})}
        if ent.get("zone"):
            out["continent"] = forever.continent(forever.ui_map_id(ent["zone"]))
        lv = f"level {lo}-{hi}" if lo and hi else "its level unknown"
        you = f"; you are {level}" if isinstance(level, int) else ""
        why.append(f"inside {inst['name']} ({inst['instance']}, {lv}{you}): a run there, a group or a skip to "
                   "reach the trainer" + (f"; its way in is in {ent['zone']}" if ent.get("zone") else ""))
    if isinstance(level, int) and need_level and level < need_level:
        hard = True
        why.append(f"the rank asks level {need_level}; you are {level}")
    if here and out.get("continent") and out["continent"] != here:
        why.append(f"on {out['continent']}; you are on {here}")
    if t.get("side") and letter and letter not in t["side"]:
        hard = True
        why.append("the other side's trainer")
    out["reach"] = {"hard": hard, "why": why}
    return out


def pick(rows: list[dict]) -> tuple[dict | None, str | None]:
    """The trainer to go to: the first that is easy to reach, on the character's continent first; with only
    hard ones, the first of them and a line that says so plainly."""
    easy = [r for r in rows if not r["reach"]["hard"]]
    if easy:
        same = [r for r in easy if not any(w.startswith("on ") for w in r["reach"]["why"])]
        return (same or easy)[0], None
    if not rows:
        return None, None
    r = rows[0]
    return r, f"Only hard to reach: {r['name']} is {'; '.join(r['reach']['why'])}."


def ranks_with_trainers(line: int, faction: str | None, level: int | None = None,
                        here: str | None = None) -> list[dict]:
    """Each rank with who teaches it, where they stand and how hard they are to reach (trainers.where): the
    character's side's trainers, the easy ones first and its own continent first."""
    # What a rank asks before a trainer teaches it (the KB's profession.tiers:
    # Journeyman at skill 50 and level 10), so a rank isn't read as "at the
    # previous cap".
    needs = {t.get("rank"): {k: t[k] for k in ("need_skill", "need_level") if t.get(k) is not None}
             for t in profcaps.tiers()}

    def located(rows: list[dict], n: int, rank_level) -> list[dict]:
        need = needs.get(n, {}).get("need_level") or rank_level
        mine = side(faction)
        out = [where(t, faction, level, here, need) for t in rows
               if not mine or not t.get("side") or mine in t["side"]]
        for t in out:
            if t.get("npc_id"):
                t["wowhead"] = wowhead_url("npc", t["npc_id"])
        return sorted(out, key=lambda t: (t["reach"]["hard"], any(w.startswith("on ") for w in t["reach"]["why"])))

    out = []
    for n in range(1, 5):
        r = rank(line, n)
        if r:
            note = unchecked(r)
            out.append({"rank": n, "name": r.get("name"), "cap": r.get("max"), **needs.get(n, {}),
                        "copper": rank_price(line, n, r),
                        **({"price_note": note} if note else {}),
                        "trainers": located(r.get("trainers") or [], n, r.get("level"))[:4]})
        elif n == 4 and line in craftdata.NAMES and (kbr := artisan_from_kb(line, faction)):
            # No Artisan row in the guides' trainer table (Enchanting's Annora): the KB's rule, with its source,
            # the place it names resolved through the client's areas (an instance: its levels and way in).
            out.append({"rank": n, "name": "Artisan", "cap": 300, **needs.get(n, {}),
                        "copper": rank_price(line, n, None),
                        "trainers": located(kbr["trainers"], n, None),
                        "from_kb": {k: v for k, v in kbr.items() if k != "trainers"}})
        elif n == 4 and (q := quest_rank(line, faction)):
            # Artisan Cooking and First Aid are quests, not a trainer's rank (the KB's rule, with its source).
            out.append({"rank": n, "name": q["name"], "cap": q["max"], "copper": 0,
                        "quest": {k: q[k] for k in ("quest", "npc", "from", "needs_level", "rule", "label",
                                                    "source_url")}})
    return out


def train_next(ranks: list[dict], skill: int | None, cap: int | None) -> dict | None:
    """The next rank to train and where: the trainer to go to (trainers.pick), how hard it is to reach, and a
    line that says it plainly first when the only trainer is hard to reach."""
    top = cap or skill or 0
    nxt = next((r for r in ranks if (r.get("cap") or 0) > top), None)
    if not nxt or not nxt.get("trainers"):
        return None
    at, warn = pick(nxt["trainers"])
    if not at:
        return None
    place = ", ".join(str(x) for x in (at.get("zone"), f"{at['x']}, {at['y']}" if at.get("x") is not None else None)
                      if x)
    why = "; ".join(at["reach"]["why"])
    say = (warn + " " if warn else "") + f"Train {nxt['name']} ({nxt.get('cap')}) at {at['name']}" + (
        f", {place}" if place else "") + (f" ({why})" if not warn and why else "")
    return {"rank": nxt["rank"], "name": nxt["name"], "cap": nxt.get("cap"), "trainer": at, "hard": bool(warn),
            "say": say}


ARTISAN_QUESTS = "prof.secondary.artisan_quests"


def quest_rank(line: int, side: str | None = None) -> dict | None:
    """A rank a quest teaches instead of a trainer (Artisan Cooking: Clamlette Surprise, from Dirge Quikcleave in
    Gadgetzan at skill 225 and level 35), from the knowledge base's rule, the character's side's giver:
    {rank, max, from, quest, npc, needs_level, rule, label, source_url}; None for a profession it doesn't name."""
    r = kbrules.static_rule(ARTISAN_QUESTS) or {}
    profession = craftdata.NAMES.get(line)
    row = next((x for x in r.get("value") or [] if isinstance(x, dict) and x.get("profession") == profession), None)
    if not row:
        return None
    npc = row.get("npc")
    if isinstance(npc, dict):
        npc = npc.get(side) or " or ".join(f"{v} ({k})" for k, v in npc.items())
    return {"rank": 4, "name": "Artisan", "max": 300, "from": row.get("min_skill"), "quest": row.get("quest"),
            "npc": npc, "needs_level": row.get("char_level"), "copper": 0, "rule": ARTISAN_QUESTS,
            "label": r.get("label"), "source_url": r.get("source_url")}


ARTISAN_RULE = "prof.artisan_trainers.crafting"


def artisan_from_kb(line: int, side: str | None) -> dict | None:
    """The Artisan trainers the KB's rule names for a crafting profession, the character's side first:
    {trainers: [{name, where}], rule, label, source_url}; None when the rule doesn't name one."""
    r = kbrules.static_rule(ARTISAN_RULE) or {}
    per = (r.get("value") or {}).get(craftdata.NAMES[line])
    if not isinstance(per, dict):
        return None
    mine = {"a": "Alliance", "h": "Horde"}.get(str(side or "").strip().lower()[:1])
    sides = [mine, "both", "Neutral"] if mine else list(per)
    names: list[str] = []
    for k in sides:
        v = per.get(k)
        names += v if isinstance(v, list) else [v] if v else []
    if not names:
        return None
    rows = [{"name": n.split(",")[0].strip(), "where": n.split(",", 1)[1].strip() if "," in n else None}
            for n in names]
    return {"trainers": rows[:4], "rule": ARTISAN_RULE, "label": r.get("label"), "source_url": r.get("source_url")}
