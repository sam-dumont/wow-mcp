"""A character with no data yet: an alt the player describes by class,
race, faction and level (docs/design/coaching.md, section 2 "Alts not
recorded", section 3 "Alts", decision 6). Code computes every line from
public reference data; what only the character's own play could say stays
"unknown", with why.

Known without data:
- calendar: the dated events and KB changes (wowstats.state.calendar);
- rules: the balance changes in force and coming for the class
  (wowstats.balance), on the answer as `rules_in_force`;
- pace: Polestar's route planner for the side and class
  (data/route-reference.json), with how many routes it rests on; a model of
  a quick player, never the player's own pace;
- the start: the race's first Polestar guide, and the flight path the
  client's TaxiNodes name after that zone. Whether a new character knows it
  isn't in Forever's client tables (ChrRaces carries no starting taxi
  column in the build the repo reads), so `known` stays unknown;
- profession trainers by side, the ranks the level allows (KB
  profession.tiers), the riding trainer of the race;
- dual spec's KB price and level.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

from wowstats import balance, classguide, profcaps, route, trainers, travel
from wowstats import state as S
from wowstats.kb import facts as kbfacts
from wowstats.kb import rules as kbrules
from wowstats.options.formula import num

UNKNOWN = {
    "pace_own": "the player's own pace on this character: no play recorded (Polestar's route pace stands in)",
    "hours_per_day": "how long the player plays it: say it (hours_per_day), nothing recorded",
    "deaths": "no deaths recorded: the risk of a pull size isn't known",
    "gold": "the purse and income: no sheet read",
    "reputations": "no standing read",
    "flight_paths_known": "which flight paths it knows: none read (one flight map opened with /psrec on records "
                          "them)",
    "quests_done": "none read: gear from quests counts every quest as open",
    "worn_gear": "none read: gear counts every slot as empty",
    "bags": "no bags or bank read: what it holds is unknown, not empty",
}
REALM_TYPES = ("normal", "pvp", "rp", "rppvp")
SKYBORNE = "Skyborne"
START_SRC = "Polestar route planner's start guide (data/route-reference.json routes)"
START_KNOWN = ("unknown: Forever's client tables don't say which flight paths a new character knows (ChrRaces has no "
               "starting taxi column in the client build the repo reads)")
ALT_SAY = ("This is a character with no data: every number is public reference data (src says which), never the "
           "player's own. Name what stays unknown (`unknown`) and ask for what would change the advice (hours a day, "
           "the rank of a profession).")

# The `alt` argument of character_summary, professions, plan_session, gear, dungeons, next_step, inventory and
# mount_goal (wowstats.mcp.alttools).
SCHEMA = {
    "type": "object",
    "description": "A character with no data (an alt not played yet, or one the player is thinking of): its "
                   "class, race, faction and level, and optionally its professions ('Leatherworking 75') and "
                   "realm type. `char` is then ignored; the answer uses public reference data and says what "
                   "stays unknown.",
    "properties": {
        "class": {"type": "string", "description": "E.g. Warrior."},
        "race": {"type": "string", "description": "E.g. Orc, Night Elf, Undead, Skyborne."},
        "faction": {"type": "string", "enum": ["Alliance", "Horde"],
                    "description": "Needed for a race that plays both (Skyborne)."},
        "level": {"type": "integer", "minimum": 1, "maximum": 60},
        "professions": {"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 40}},
        "realm_type": {"type": "string", "enum": list(REALM_TYPES)},
        "name": {"type": "string", "maxLength": 40, "description": "What the player calls it, if anything."},
    },
    "required": ["class", "race", "level"],
}


class AltError(ValueError):
    """The alt's description doesn't hold (the message says what to send)."""


@dataclass
class Alt:
    cls: str
    race: str
    faction: str
    level: int
    professions: list[tuple[str, int | None]] = field(default_factory=list)
    realm_type: str | None = None
    name: str | None = None

    def who(self) -> dict:
        return {"class": self.cls, "race": self.race, "faction": self.faction, "level": self.level,
                **({"name": self.name} if self.name else {}),
                **({"professions": [p if r is None else f"{p} {r}" for p, r in self.professions]}
                   if self.professions else {}),
                **({"realm_type": self.realm_type} if self.realm_type else {}), "alt": True}


def _key(s) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalpha())


def races() -> dict[str, set[str]]:
    """Playable race -> its sides, from Polestar's routes (every race a route starts with)."""
    out: dict[str, set[str]] = {}
    for r in route.reference().routes:
        out.setdefault(r["race"], set()).add(r["faction"])
    return out


def skill_names() -> dict[int, str]:
    """Every profession the trainer data knows, crafting and gathering: skill line -> name."""
    return {int(k): v["name"] for k, v in (trainers.data().get("professions") or {}).items() if v.get("name")}


def skill_line(name: str) -> int | None:
    want = _key(name)
    return next((k for k, v in skill_names().items() if _key(v) == want), None)


RACE_WORDS = {"undead": "Scourge", "forsaken": "Scourge", "nightelf": "NightElf"}


def as_object(spec):
    """The tools' `alt` argument as the object it describes. A client holding an older tool list (one where `alt`
    had no object schema) sends the object JSON-encoded, as a string: decoded here, for every tool taking `alt`
    (parse below, wowstats.prealt.parse). Anything else comes back as it was, for the caller's own refusal."""
    if isinstance(spec, str) and spec.strip().startswith("{"):
        try:
            got = json.loads(spec)
        except ValueError:
            return spec
        return got if isinstance(got, dict) else spec
    return spec


def parse(spec) -> Alt:
    """The alt from the tools' `alt` argument: {class, race, faction?, level, professions?, realm_type?, name?}."""
    spec = as_object(spec)
    if not isinstance(spec, dict):
        raise AltError("alt is an object: {class, race, faction, level, professions, realm_type}")
    ref = route.reference()
    classes = {r["class"] for r in ref.routes}
    cls = str(spec.get("class") or "").strip().upper().replace(" ", "")
    if cls not in classes:
        raise AltError("alt.class is one of " + ", ".join(sorted(c.title() for c in classes)))
    known = races()
    want = _key(spec.get("race"))
    race = next((r for r in known if _key(r) == want), RACE_WORDS.get(want))
    if race not in known:
        raise AltError("alt.race is one of " + ", ".join(sorted("Undead" if r == "Scourge" else r for r in known)))
    sides = known[race]
    fac = str(spec.get("faction") or "").strip().title()
    if fac and fac not in sides:
        raise AltError(f"alt.faction: a {race} plays {' or '.join(sorted(sides))}")
    if not fac:
        if len(sides) > 1:
            raise AltError(f"alt.faction: a {race} plays {' or '.join(sorted(sides))}; say which")
        fac = next(iter(sides))
    lv = spec.get("level")
    if not isinstance(lv, int) or isinstance(lv, bool) or not 1 <= lv <= classguide.MAX_LEVEL:
        raise AltError(f"alt.level is a whole number from 1 to {classguide.MAX_LEVEL}")
    profs: list[tuple[str, int | None]] = []
    for p in spec.get("professions") or []:
        words = str(p).replace(":", " ").split()
        rank = words.pop() if len(words) > 1 and words[-1].isdigit() else None
        line = skill_line(" ".join(words))
        if line is None:
            raise AltError("alt.professions: each is a profession, optionally with its rank ('Leatherworking' or "
                           "'Leatherworking 75'), one of " + ", ".join(sorted(skill_names().values())))
        r = int(rank) if rank is not None else None
        if r is not None and not 1 <= r <= 300:
            raise AltError("alt.professions: a rank is from 1 to 300")
        profs.append((skill_names()[line], r))
    rt = spec.get("realm_type")
    if rt is not None and str(rt).strip().lower() not in REALM_TYPES:
        raise AltError("alt.realm_type is one of " + ", ".join(REALM_TYPES))
    name = str(spec.get("name") or "").strip()[:40] or None
    return Alt(cls, race, fac, lv, profs, str(rt).strip().lower() if rt is not None else None, name)


# ---------------------------------------------------------------- pace


def pace(alt: Alt, cap: int | None = None) -> dict:
    """Hours to the cap on Polestar's route for the side and class: the
    class's median over the side's starting races per level (route.level,
    the pages' own definition), and the race's own route."""
    cap = cap or classguide.MAX_LEVEL
    ref = route.reference()
    out: dict = {"level": alt.level, "src": "polestar route planner (data/route-reference.json)",
                 "basis": route.NOTE}
    if not ref.available:
        return {**out, "unknown": ref.why or "no route reference installed"}
    if alt.level >= cap:
        return {**out, "cap": "reached"}
    per = {lv: (ref.level(lv, alt.faction, alt.cls) or {}).get("expected_s") for lv in range(alt.level, cap)}
    routes = [r for r in ref.routes if r.get("faction") == alt.faction and r.get("class") == alt.cls]
    missing = sorted(lv for lv, s in per.items() if not s)
    secs = sum(s for s in per.values() if s)
    out["hours_to_cap"] = round(secs / 3600, 1)
    out["hours_to_cap_basis"] = (f"{alt.faction} {alt.cls.title()}: each level's median over the side's "
                                 f"{len(routes)} starting-race routes, summed from {alt.level} to {cap}")
    out["n_routes"] = len(routes)
    out["levels_h"] = {str(lv): round(s / 3600, 2) for lv, s in per.items() if s}
    if missing:
        out["levels_untimed"] = missing
    own = next((r for r in routes if r.get("race") == alt.race), None)
    if own:
        d = dict((int(a), b) for a, b in own.get("dings") or [])
        if alt.level in d and cap in d:
            out["own_race_route_h"] = round((d[cap] - d[alt.level]) / 3600, 1)
            out["own_race_route_basis"] = f"the {alt.race} {alt.cls.title()} route alone (n=1)"
    out["xp_per_hour"] = "unknown: the routes time levels, not XP (Forever's XP table isn't in the data)"
    return out


def levels_by_day(p: dict, start: date, days: int, hours_per_day: float) -> list[dict]:
    """The level reached at the end of each day at Polestar's route hours per level and the hours a day."""
    from datetime import timedelta

    table = [(int(lv), h) for lv, h in sorted((p.get("levels_h") or {}).items(), key=lambda kv: int(kv[0]))]
    out, i, left, done = [], 0, table[0][1] if table else 0.0, 0.0
    for d in range(days):
        free = hours_per_day
        while i < len(table) and free > 0:
            take = min(free, left)
            free -= take
            left -= take
            done += take
            if left <= 1e-9:
                i += 1
                left = table[i][1] if i < len(table) else 0.0
        lv = table[i][0] if i < len(table) else (table[-1][0] + 1 if table else None)
        out.append({"date": (start + timedelta(days=d)).isoformat(),
                    "level_at_end": num(lv, src="polestar route hours per level (levels_h), at hours_per_day"),
                    "levelling_h": num(round(hours_per_day - free, 2), "hours_per_day - left_over",
                                       hours_per_day=hours_per_day, left_over=round(free, 2))})
        if i >= len(table):
            break
    return out


# ---------------------------------------------------------------- the start


def start(alt: Alt) -> dict:
    """The race's first guide and the flight path the client names after its zone."""
    r = next((x for x in route.reference().routes if x.get("race") == alt.race and x.get("faction") == alt.faction),
             None)
    if not r:
        return {"unknown": "no Polestar route starts this race"}
    guide = r.get("start") or ""
    zone = guide.rsplit("/", 1)[-1].split("-", 1)[-1].replace("-", " ")
    out = {"guide": guide, "zone": zone.title(), "src": START_SRC}
    for nid, n in sorted((travel.reference().get("taxi_nodes") or {}).items(), key=lambda kv: int(kv[0])):
        place = str(n.get("name") or "").rsplit(",", 1)
        if len(place) == 2 and place[1].strip().lower() and place[1].strip().lower() in zone \
                and travel.flies(n, alt.faction):
            out["flight_path"] = {"id": int(nid), "name": n["name"], "zone": n.get("zone"), "src": travel.SRC_TAXI,
                                  "known": START_KNOWN}
            break
    else:
        out["flight_path"] = "none: no flight path of the side carries the start zone's name in the client's table"
    return out


# ---------------------------------------------------------------- professions


def professions(alt: Alt, st: dict) -> dict:
    near = {str(st.get("zone") or "").lower(),
            str((st.get("flight_path") or {}).get("zone") or "").lower() if isinstance(st.get("flight_path"), dict)
            else ""} - {""}
    out = []
    for name, rank in alt.professions:
        line = skill_line(name)
        reach = None
        for t in profcaps.tiers():
            if t.get("need_level") is None or alt.level >= t["need_level"]:
                reach = t
        row: dict = {"profession": name, "rank": rank if rank is not None else "not learned yet (said without a rank)",
                     **({"can_train_to": {"rank": reach["name"], "cap": reach["cap"],
                                          "src": "kb profession.tiers (need_level)"}} if reach else {})}
        r1 = trainers.rank(line, 1)
        if r1:
            ts = trainers.for_side(r1.get("trainers") or [], alt.faction)
            close = [t for t in ts if str((t.get("zone") or {}).get("name") or "").lower() in near]
            row["trainers"] = [{"name": t["name"], "npc_id": t["npc"], "zone": (t.get("zone") or {}).get("name"),
                                "x": t.get("x"), "y": t.get("y"), "wowhead": t["url"]} for t in (close or ts)[:3]]
            row["trainers_basis"] = ("in the start zone or its flight path's town" if close else
                                     "the side's trainers (none in the start zone)") + \
                f"; {len(ts)} trainers of the side in all (polestar guides, data/trainers-reference.json)"
        out.append(row)
    return {"professions": out} if out else {"professions": [], "unknown": "no profession said"}


# ---------------------------------------------------------------- the block


def state(alt: Alt, today: date | None = None) -> dict:
    """The state block of wowstats.state for a character with no data."""
    today = today or kbfacts.today()
    st = S._part("start", start, alt)
    dual = kbrules.static_rule("talents.dual_spec") or kbrules.static_rule("econ.dual_spec")
    unlocks: dict = {"start": st, "riding": trainers.riding(alt.race, alt.faction) or "unknown: no riding trainer "
                     "for the race in data/trainers-reference.json", "attunements": [],
                     "attunements_unknown": "none read: a chain's steps done aren't known",
                     "dual_spec": {"bought": "unknown: no source reads it"}}
    if dual:
        d = kbfacts.in_force(dual, today)
        unlocks["dual_spec"].update(rule=dual.get("name"), value=d.get("value"), src=dual.get("source_url"),
                                    on=dual.get("date"), **({"label": dual["label"]} if dual.get("label") else {}))
    return {"as_of": today.isoformat(), "data_to": None, "for": alt.who(), "how": S.HOW,
            "untrusted_reference_data": S.UNTRUSTED,
            "calendar": S._part("calendar", S.calendar, today, None),
            "pace": S._part("pace", pace, alt),
            "reputations": {"standings": [], "unknown": UNKNOWN["reputations"]},
            "unlocks": unlocks,
            "professions": S._part("professions", professions, alt, st if isinstance(st, dict) else {}),
            "gold": {"purse_copper": None, "unknown": UNKNOWN["gold"]},
            "unknown": UNKNOWN}


def rules(alt: Alt) -> dict | None:
    """The answer's `rules_in_force` for the class at the level: PvE and PvP (PvP shows on every realm)."""
    return balance.block(alt.cls, None, alt.level, ("pve", "pvp"))
