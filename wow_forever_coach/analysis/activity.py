"""What each recorded minute was spent on: the leveling pace's clock.

The headline pace is XP per hour of leveling, flights in (owner, 2026-12-07:
"We count fly"); profession training and crafting, town (trainer, vendor, a
capital city), AFK and the /played the Recorder never saw are their own
categories with their own hours, never in the pace. On the owner's levels
46-48: 23,151 XP/h against 16,709 XP/h over /played on the same XP, an
evening of profession training in the /played.

Each minute of the clock with at least one Recorder record is one row, put
in the first class that holds, in this order:

    afk > flight > profession > combat > questing > town > instance > move

- afk: the AFK flag. It ends on login or on any activity (a fight, a kill, a
  quest, a craft, a flight), since the Recorder writes `afk on` and no `off`
  at a logout.
- flight: a flight path, from its take-off to its landing (stores.taxi_time).
- profession: a craft, a profession skill-up, or a cast in a capital city with
  no fight in the minute.
- combat, questing (accept, progress, objectives, complete, turn-in).
- town: a trainer, a vendor, a spell learned, or a capital city.
- instance: entering one; move: any other minute (walking, riding, looting).

A minute with no record at all is not here: the time between the minutes
here and /played is `unrecorded`.
"""
from __future__ import annotations

from wow_forever_coach.stores import event_seconds

BUCKET_S = 60

# The profession skill lines (SkillLine ids): Alchemy, Blacksmithing,
# Leatherworking, Engineering, Enchanting, Tailoring, Herbalism, Mining,
# Skinning, First Aid, Cooking, Fishing, Jewelcrafting.
PROFESSION_SKILLS = frozenset({171, 164, 165, 202, 333, 197, 182, 186, 393, 129, 185, 356, 755})
CAPITALS = frozenset({"Orgrimmar", "Thunder Bluff", "Undercity", "Stormwind City", "Ironforge", "Darnassus"})

LEVELING = ("combat", "questing", "move", "instance", "flight")
OTHER = ("profession", "town", "afk")
CLASSES = LEVELING + OTHER

_QUEST = frozenset({"accept", "turnin", "progress", "complete", "objectives"})
_FIGHT = frozenset({"combat", "kill"})
_AFK_ENDS = frozenset({"combat", "kill", "accept", "turnin", "craft", "taxi", "progress"})


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _on(v) -> bool:
    # The stores give the flag as text ("true"), the shipper's files as a bool.
    return str(v).lower() in ("true", "1")


def _secs(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _shipped_end(r: dict) -> float | None:
    # Without the prep's flights: the take-off plus the shipper's duration_s.
    d = _secs(r.get("duration_s"))
    return event_seconds(r) + d if d else None


def _class(rs: list[dict], t: float, flying_until: float) -> str:
    kinds = {r.get("kind") for r in rs}
    zones = {r.get("zone") for r in rs}
    if any(r.get("kind") == "afk" and _on(r.get("on")) for r in rs):
        return "afk"
    if "taxi" in kinds or t < flying_until:
        return "flight"
    if ("craft" in kinds or any(r.get("kind") == "skill" and _int(r.get("skill_id")) in PROFESSION_SKILLS for r in rs)
            or ("cast" in kinds and not kinds & _FIGHT and zones & CAPITALS)):
        return "profession"
    if kinds & _FIGHT:
        return "combat"
    if kinds & _QUEST:
        return "questing"
    if kinds & {"trainer", "vendor", "learn"} or zones & CAPITALS:
        return "town"
    if "enter" in kinds:
        return "instance"
    return "move"


def minutes(rec: list[dict], level_at, session_of: list[int],
            flight_end=None, *, times=None) -> list[tuple[float, int, int | None, str]]:
    """(minute start, session, level, class) for every minute of the clock
    holding a Recorder record. `rec`: the character's Recorder records in
    time order, optionally with aligned `times` in unix seconds; `level_at(t)`: the level at a time;
    `session_of[i]`: the login span of rec[i]; `flight_end(taxi record)`:
    when that flight lands, unix seconds (the prep's stores.taxi_time: its
    land record, never the shipper's duration_s, which it sets only when the
    landing came in the same upload, so a flight cut by a chunk boundary
    read as moving)."""
    if times is None:
        times = [event_seconds(r) for r in rec]
    return minutes_span(rec, level_at, session_of, flight_end, times, 0, len(rec))[0]


def minutes_span(rec: list[dict], level_at, session_of: list[int], flight_end, times: list[float],
                 start: int, stop: int, state: tuple[bool, float] = (False, 0.0)) -> tuple[list, tuple[bool, float]]:
    """minutes for rec[start:stop], from the AFK flag and the flight end the
    records before `start` left (`state`), and the state it leaves: the
    prep's walk resumes after its finished sessions (sam-dumont/wow-mcp#765). `start` and
    `stop` fall where a session begins, so no minute holds records of both
    sides (sessions end at silences longer than a minute)."""
    out: list[tuple[float, int, int | None, str]] = []
    afk, flying_until = state
    i, n = start, stop
    while i < n:
        b = int(times[i] // BUCKET_S)
        j = i
        while j < n and int(times[j] // BUCKET_S) == b:
            j += 1
        rs, t = rec[i:j], b * BUCKET_S
        for r in rs:
            k = r.get("kind")
            if k == "taxi" and (end := (flight_end or _shipped_end)(r)):
                flying_until = max(flying_until, end)
            if k == "afk":
                afk = _on(r.get("on"))
            elif k in _AFK_ENDS or (k == "session" and _on(r.get("login"))):
                afk = False
        out.append((t, session_of[i], level_at(t), "afk" if afk else _class(rs, t, flying_until)))
        i = j
    return out, (afk, flying_until)
