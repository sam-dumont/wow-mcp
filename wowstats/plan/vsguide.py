"""Our dungeon advice against Polestar's, and the measured reason when they
differ (owner, 2026-11-19: "we need a REASON why it deviates from the
guide": the advice said Scarlet Monastery: Library at level 32 while
Polestar had Razorfen Kraul).

Polestar is the default. Each dungeon carries three levels, apart
(data/forever-reference.json, tools/forever_reference/export.py), because
a dungeon opening is not the level to go (owner, 2026-12-06: "DM opening
early but ideal around 20"):

- `can_enter`: the Group Finder's minimum, the client's own table. It is
  not the door: answers say "Group Finder from X", never "opens at X" or
  "not open" under it, and a run of the character's under it says the
  door is open (Uldaman: Group Finder 41, a run at 39);
- `door`: the level the door lets a character in from, ForeverDB's "Enter
  from level N" (the knowledge base's dungeon.door_levels, by the instance
  Map id): Zul'Farrak's door is 39, its Group Finder 44 (#663). None for a
  dungeon no source gives one for;
- `levels`: the recommended range, the knowledge base's one for Forever's
  new dungeons (labelled from its own sources: official or client data),
  else the Group Finder's minimum to its suggested maximum;
- `ideal`: when players actually go, the 25th percentile of the entry
  levels Polestar recorded (with the 90th and the number of people), or a
  Codex exception. Unknown when too few were recorded.

Polestar's Dungeons hub lists a dungeon "For your level" from its ideal
(its floor) to its top. The Deadmines: Group Finder from 17, players go
from 20.3; Alcaz Prison: Group Finder from 48, players go from 50.9. With the ideal unknown, the
recommended range's bottom stands in, and the line says it is unknown.

A dungeon we suggest outside that list carries one line: Polestar's
dungeons for the level, ours, and the reason, from numbers measured on the
character only:

- under the floor, his own quests there (ready to hand in first) or his own
  runs there paying more XP an hour than his questing. Gear alone never
  sends him under a floor: three players in four start the dungeon there or
  later;
- over the top (he outlevels it), the panel's verdict and its numbers
  (quests left, upgrades at their drop chance, XP or gold an hour).

Without such a reason the advice follows Polestar: the dungeon waits for
its floor (the Dungeons panel's verdict says from which level), and the
session plan and dungeon_options rank it with what doesn't fit now.

The same answer, `vs_guide`, sits on the Dungeons panel's blocks, the
Overview's dungeon move (dungeonview.with_gain), dungeon_options and the
session plan's dungeon list (estimate.dungeons):
{agrees, guide_says, we_say, reason, numbers, text}.
"""

from __future__ import annotations

import math

SHOWN = 3  # dungeons named in the line (the page's rule: the best plus two)
SLOWER = 0.9  # a whole trip under this share of his questing pace loses to questing (dungeonview.judge, trip_order)


def ideal(area: dict) -> dict | None:
    """When players go ({from, p25, p90, people, codex}), None: unknown."""
    i = area.get("ideal")
    return i if isinstance(i, dict) and isinstance(i.get("from"), (int, float)) else None


def floor(area: dict) -> float:
    """The level "go now" starts at: the ideal's, else the recommended
    range's bottom (no recordings, a dungeon from the knowledge base)."""
    i = ideal(area)
    lo = (area.get("levels") or [0, 0])[0]
    return float(i["from"]) if i and i["from"] >= lo else float(lo)


def from_level(area: dict) -> int:
    """The first whole level Polestar lists it at (its floor, rounded up)."""
    return math.ceil(floor(area) - 1e-9)


def can_enter(area: dict) -> int:
    """The Group Finder's minimum, else the recommended range's bottom."""
    c = area.get("can_enter")
    return int(c) if isinstance(c, int | float) else int((area.get("levels") or [0, 0])[0])


KB_RANGES = "dungeon.forever_new"
DOOR_LEVELS = "dungeon.door_levels"


def door(area: dict) -> int | None:
    """The level the dungeon's door lets a character in from, where a source
    gives one (ForeverDB's "Enter from level N", the KB's DOOR_LEVELS by
    instance Map id; a wing has its dungeon's), else None: never the Group
    Finder's minimum."""
    from wowstats.analysis import kb

    v = ((kb.static_rule(DOOR_LEVELS) or {}).get("value") or {}).get(str(area.get("map") or ""))
    return int(v["enter_from"]) if isinstance(v, dict) and isinstance(v.get("enter_from"), int) else None


def kb_range_label(name: str | None) -> dict:
    """Where a KB range comes from, from its own sources (wowstats.analysis.kbfacts): the label for that
    dungeon when a source covers only some of them (the client's Group Finder for three, the announcement
    for six), else the record's. {from, label}: `from` official only when the label says so (#578)."""
    from wowstats.analysis import kb

    r = kb.static_rule(KB_RANGES) or {}
    label = (r.get("labels") or {}).get(name or "") or r.get("label")
    if not label:
        return {}
    low = str(label).lower()
    kind = "group_finder" if low.startswith("client") else "official" if low.startswith("official") else "guide"
    return {"from": kind, "label": label}


def entry_words(area: dict) -> str:
    """The entry level as what it is: the Group Finder's minimum ("Group
    Finder from 41"), not the door. The door can open earlier: Uldaman's
    Group Finder minimum is 41 and a character ran it at 39 (demo
    validation, 2026-12-07). Without a Group Finder level, the recommended
    range's bottom."""
    enter = can_enter(area)
    return f"Group Finder from {enter}" if "can_enter" in area else f"recommended from {enter}"


def ran_below(area: dict, run_levels: list[int] | None) -> int | None:
    """The lowest level the character ran it at, when under the Group
    Finder's minimum: proof the door is open from there."""
    low = min((int(x) for x in run_levels or [] if isinstance(x, int | float)), default=None)
    return low if low is not None and low < can_enter(area) else None


def levels(area: dict, run_levels: list[int] | None = None) -> dict:
    """The three levels, each with its source, and the one line answers
    show: "Group Finder from 48, recommended 48-53, players usually go from
    51 (30 recorded)". `run_levels`: the levels the character's own runs
    there started at; one under the Group Finder's minimum is said, as the
    door being open from it."""
    lv = area.get("levels") or [0, 0]
    i = ideal(area)
    enter = can_enter(area)
    rec = {"levels": list(lv), "from": {"kb": "official", "client": "group_finder"}.get(area.get("levels_from") or "",
                                                                                     "guide")}
    if area.get("levels_from") == "kb":
        rec.update(kb_range_label(area.get("name")))
    at = door(area)
    line = ((f"door from {at} (ForeverDB), " if at is not None else "")
            + (f"Group Finder from {enter}, " if "can_enter" in area else "") + f"recommended {lv[0]}-{lv[1]}")
    below = ran_below(area, run_levels)
    if below is not None and (at is None or below < at):
        line += f" (you ran it at {below}: the door is open below the Group Finder's level)"
    if i and i.get("codex"):
        go = {"from_level": from_level(area), "source": "polestar_codex",
              **{k: i[k] for k in ("p25", "p90", "people") if k in i}}
        line += f", players usually go from {go['from_level']} (Polestar's in-game check)"
    elif i:
        go = {"from_level": from_level(area), "source": "polestar_recordings", "p25": i.get("p25"),
              "p90": i.get("p90"), "people": i.get("people")}
        line += (f", players usually go from {go['from_level']} (25th percentile entry level of "
                 f"{i.get('people')} recorded players)")
    else:
        go = None
        line += ", when players usually go: unknown (too few recorded)"
    return {"can_enter": enter, "can_enter_from": "group_finder" if "can_enter" in area else "recommended",
            **({"door": at, "door_from": "foreverdb"} if at is not None else {}),
            **({"ran_below_at": below} if below is not None else {}),
            "recommended": rec, "ideal": go, "text": line}


def fits(area: dict, level: int) -> bool:
    """On Polestar's "For your level" at this level: floor to top."""
    lv = area.get("levels") or []
    return len(lv) == 2 and floor(area) <= level <= lv[1]


def for_level(level: int, areas: dict[str, dict], skip: set[str] | None = None) -> list[str]:
    """Polestar's dungeons for this level, as names: the ones that fit,
    those whose run opened last first (the newest for the level), without
    `skip` (the other side's, the ones with nothing left for him) unless
    nothing else is left."""
    on = [(a, aid) for aid, a in areas.items() if fits(a, level)]
    keep = [x for x in on if x[1] not in (skip or set())] or on
    keep.sort(key=lambda x: (-floor(x[0]), x[0]["name"]))
    return [a["name"] for a, _ in keep]


def k_xp(n: float) -> str:
    """XP the way the line writes it: 3,400 under ten thousand, else 14k."""
    n = round(n or 0)
    return f"{n:,}" if n < 10000 else f"{round(n / 1000)}k"


def _names(names: list[str]) -> str:
    shown = names[:SHOWN]
    more = len(names) - len(shown)
    if more:
        return ", ".join(shown) + f" and {more} more"
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def measured(quests: list[dict], gain: dict | None) -> tuple[str | None, dict]:
    """The reason to go under a dungeon's floor, from the character's own
    numbers: quests of it ready to hand in, quests of it in his log, his
    own runs there beating the recent pace (estimate.recent_pace). (text, numbers); text
    None when nothing measured beats following Polestar."""
    ready = [q for q in quests if q.get("state") == "open" and q.get("complete")]
    # A wing's "all" quest its trip doesn't finish is no reason to go there.
    log = [q for q in quests if q.get("state") == "open" and not (q.get("wings") or {}).get("other_wings")]
    xp_log = sum(q.get("xp_now") or 0 for q in log)
    g = gain or {}
    runs = g.get("own_runs") or 0
    xph, qxph = g.get("xp_per_hour"), g.get("pace_xp_per_hour")
    ratio = round(xph / qxph, 1) if runs and xph and qxph and not g.get("kills_unknown") else None
    # Quests in his log are no reason to go before players do when the whole
    # trip that earns them is known to lose to his questing.
    slow = bool(xph and qxph and not g.get("kills_unknown") and xph < SLOWER * qxph)
    nums = {"quests_ready": len(ready), "quests_in_log": len(log), "quest_xp_in_log": round(xp_log),
            "own_runs": runs, "run_xp_per_hour": round(xph) if ratio else None,
            "pace_xp_per_hour": round(qxph) if qxph else None, "vs_pace": ratio}
    bits = []
    if ready:
        bits.append(f"{len(ready)} of your quests there {'is' if len(ready) == 1 else 'are'} ready to hand in"
                    + (f" ({k_xp(sum(q.get('xp_now') or 0 for q in ready))} XP)" if any(
                        q.get("xp_now") for q in ready) else ""))
    elif log and not slow:
        bits.append(f"{len(log)} of your quests {'is' if len(log) == 1 else 'are'} there"
                    + (f" ({k_xp(xp_log)} XP)" if xp_log else ""))
    if ratio and xph >= qxph:
        from .estimate import pace_words

        bits.append(f"your runs there give {ratio:.1f}× {pace_words(g.get('pace_from'))}")
    return (", and ".join(bits) if bits else None), nums


def compare(level: int, name: str, area: dict, guide: list[str], *, recommended: bool, why: str | None,
            quests: list[dict], gain: dict | None) -> dict:
    """`vs_guide` for one dungeon at `level`. `recommended`: whether our
    advice sends him there now (the panel's high value); `why`: the
    panel's reason for it (used for a dungeon he outlevels)."""
    lv = area.get("levels") or [0, 0]
    reason, nums = measured(quests, gain)
    nums = {"level": level, "can_enter": can_enter(area), "floor": floor(area), "from_level": from_level(area),
            "ideal_known": ideal(area) is not None, "max": lv[1], **nums}
    agrees = fits(area, level)
    under = level < floor(area)
    if agrees:
        reason = None
    elif not under:  # he outlevels it: the panel's own numbers are the reason
        reason = why if recommended else None
    out = {"agrees": agrees, "guide_says": guide, "we_say": name, "reason": reason, "numbers": nums,
           "under_floor": under, "text": None}
    if not agrees and recommended and reason and guide:
        out["text"] = f"Polestar's dungeons for level {level}: {_names(guide)}. {name} instead: {reason}."
    elif not agrees and recommended and reason:
        out["text"] = f"Polestar has no dungeon for level {level}. {name}: {reason}."
    return out


def named(v: dict | None, name: str | None) -> dict | None:
    """The same answer for a wing or a move that names the dungeon its own
    way ("Scarlet Monastery: Library" for Scarlet Monastery's block)."""
    if not v or not name or v["we_say"] == name:
        return v
    text = v.get("text")
    we = v["we_say"]
    if text and f"{we} instead:" in text:
        text = text.replace(f"{we} instead:", f"{name} instead:", 1)
    elif text:
        text = text.replace(f". {we}: ", f". {name}: ", 1)
    return {**v, "we_say": name, "text": text}


def agree_text(v: dict | None) -> str | None:
    """The short line under a move that agrees: on Polestar's list too."""
    if not v or not v.get("agrees"):
        return None
    return f"On Polestar's list for level {v['numbers']['level']} too."
