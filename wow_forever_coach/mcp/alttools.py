"""character_summary, professions, plan_session and gear for a character
with no data: an alt described by class, race, faction and level
(wow_forever_coach.alt, docs/design/coaching.md decision 6). Each answer carries the
alt's state block and the class's rules in force, as a recorded
character's does (tools.call), and says what stays unknown."""

from __future__ import annotations

import wow_forever_coach.mcp.common as C
from wow_forever_coach import alt as A
from wow_forever_coach import craftdata, crafting, farm, options, profcaps
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.mcp.geartools import _gear_item
from wow_forever_coach.mcp.proftools import _mats_out, _route_out, _target, _trainers
from wow_forever_coach.options import horizon
from wow_forever_coach.plan import dungeonview as D
from wow_forever_coach.plan import vsguide as V
from wow_forever_coach.stores import opt_num

TOOLS = frozenset({"character_summary", "professions", "plan_session", "gear"})


def answer(ctx: C.Ctx, name: str, args: dict) -> dict:
    try:
        a = A.parse(args.get("alt"))
    except A.AltError as e:
        raise C.ToolError(str(e)) from None
    block = A.state(a)
    out = {"character_summary": summary, "professions": professions, "plan_session": plan,
           "gear": gear}[name](a, block, args)
    rules = A.rules(a)
    return {"state": block, "alt": a.who(), **out, **({"rules_in_force": rules} if rules else {}),
            "unknown": A.UNKNOWN, "say": A.ALT_SAY}


def _dungeons(level: int) -> list[dict]:
    """The dungeons Polestar lists for the level (floor to top), with their three levels."""
    return [{"dungeon": x["name"], "levels": V.levels(x)["text"]}
            for x in sorted(D.areas().values(), key=lambda x: (x.get("levels") or [0])[0]) if V.fits(x, level)]


def summary(a: A.Alt, block: dict, args: dict) -> dict:
    p = block.get("pace") or {}
    return {"level": a.level, "class": a.cls, "race": a.race, "faction": a.faction,
            "start": (block.get("unlocks") or {}).get("start"),
            "hours_to_cap": {k: p[k] for k in ("hours_to_cap", "hours_to_cap_basis", "n_routes", "own_race_route_h",
                                               "basis") if k in p},
            "dungeons_now": _dungeons(a.level)}


# ---------------------------------------------------------------- professions


def professions(a: A.Alt, block: dict, args: dict) -> dict:
    want = args.get("profession")
    if want and A.skill_line(want) is None:
        raise C.ToolError("profession is one of " + ", ".join(sorted(A.skill_names().values())))
    names = [A.skill_names()[A.skill_line(want)]] if want else [p for p, _ in a.professions]
    if not names:
        raise C.ToolError("name a profession: `profession`, or alt.professions")
    ranks = dict(a.professions)
    reach = max((t["cap"] for t in profcaps.tiers() if t.get("need_level") is None or a.level >= t["need_level"]),
                default=None)
    out = []
    for name in names:
        line = A.skill_line(name)
        rank = ranks.get(name)
        row: dict = {"profession": name, "skill": rank, **({} if rank is not None else {
            "skill_from": "not said: counted from 1, just trained"}), "can_train_to": reach,
            "trainer_ranks": _trainers(line, a.faction)}
        if C.truthy(args.get("farm")) or args.get("zone"):
            out.append({"profession": name, "farm": farm.spots(line, a.level, args.get("zone") or None,
                                                              C.offset_arg(args), C.limit_arg(args, 3, 25),
                                                              a.faction)})
            continue
        if line not in craftdata.NAMES:
            row["route"] = "a gathering profession: no craft route (farm: true lists where reagents drop)"
            out.append(row)
            continue
        start = rank or 1
        target = _target(line, start, reach, args.get("target"))
        if target > start:
            who = craftdata.Who(ranks={line: start}, caps={line: reach}, known={line: set()} if rank is None else {},
                                side=a.faction)
            led = crafting.Ledger(who)
            rt = crafting.cheapest_route(line, start, target, who, led)
            rows = led.rows()
            learn_c, learn_unknown = crafting._learn_cost(rt["learn"])
            mats = crafting.mats_summary(rows, who)
            row.update(target=target, route=_route_out(rt), mats=_mats_out(rows),
                       gold={"vendor_mats_copper": mats["cost_copper"], "recipes_copper": learn_c,
                             "unpriced": (mats["unpriced"] + learn_unknown) or None,
                             "why_unpriced": "no auction prices read for a character with no data: what the "
                                             "auction house sells is unpriced"},
                       craft_hours=round(crafting.route_seconds(rt) / 3600, 1))
        out.append(row)
    return {"professions": out}


# ---------------------------------------------------------------- plan_session


def plan(a: A.Alt, block: dict, args: dict) -> dict:
    from datetime import date

    if str(args.get("context") or "").strip().lower() in ("pvp", "max-level-pve") and a.level < 60:
        raise C.ToolError("for an alt below 60 the plan is levelling: leave context out")
    today = date.fromisoformat(block["as_of"])
    p = block.get("pace") or {}
    hours = opt_num(args.get("hours")) or 3.0
    built = options.build(options.Inputs(block, today, None, [], {}, level=a.level))
    session = {"hours": hours, "levels": A.levels_by_day(p, today, 1, hours) if p.get("levels_h") else [],
               "guide": ((block.get("unlocks") or {}).get("start") or {}).get("guide") if a.level == 1 else None,
               "src": p.get("src"), "basis": p.get("basis")}
    coach: dict = {**built, "dungeons_now": _dungeons(a.level)}
    days, until = args.get("days"), args.get("until")
    if days is not None or until:
        try:
            end = horizon.end_date(today, days, str(until) if until else None)
        except ValueError as e:
            raise C.ToolError(f"until: {e} (a date YYYY-MM-DD from today on)") from None
        hpd = opt_num(args.get("hours_per_day"))
        if not hpd:
            coach["horizon"] = {"why": "no hours a day: nothing is recorded for this character; say how many hours "
                                       "a day (hours_per_day)"}
        else:
            coach["horizon"] = {"from": today.isoformat(), "to": end.isoformat(),
                                "hours_per_day": {"v": hpd, "src": "what the player said"},
                                "days": A.levels_by_day(p, today, (end - today).days + 1, hpd)}
    return {"context": "levelling", "session": session, "coach": coach,
            "note": "Levels at Polestar's route pace for the side and class (n routes in state.pace), a model of a "
                    "quick player. The first session follows the race's start guide at level 1. Numbers: `v` with "
                    "`src`, or `f` over `in`."}


# ---------------------------------------------------------------- gear


def gear(a: A.Alt, block: dict, args: dict) -> dict:
    sheet = gearsheets.sheet({"class": a.cls, "race": a.race, "faction": a.faction}, {})
    try:
        adv = gearadvice.advise(gearrefdata.reference(), sheet, level=a.level, spec=args.get("spec") or None,
                                limit=C.limit_arg(args, 10, 40), mode=args.get("mode") or None,
                                pvp=C.truthy(args.get("pvp")))
    except geartables.GearError as e:
        raise C.ToolError(str(e)) from None
    sp = adv["spec"]
    return {"level": adv["level"], "class": adv["class"], "spec": sp["label"], "spec_from": sp.get("why"),
            "mode": adv["mode"]["label"],
            "note": "Nothing worn is known: every slot counts as empty, so these are the best items for the level "
                    "and gain_points is an item's whole score. Quests count as not done.",
            "slots": [{"slot": x["slot_name"], "best_now": _item(x["best"]), "next_within_3_levels": _item(x["next"])}
                      for x in adv["slots"] if x.get("best") or x.get("next")],
            "weights_from": {k: (adv.get("scoring") or {}).get(k) for k in ("label", "note", "source")},
            "source": adv["source"]}


def _item(u: dict | None) -> dict | None:
    """One item as the alt's gear answer shows it: the gear answer's own words (tools._gear_item), without
    the fit to a worn set and a sheet's craft checks, which a character with no data doesn't have."""
    x = _gear_item(u)
    if not x:
        return None
    return {k: x[k] for k in ("item", "item_id", "quality", "level", "gain_points", "where", "where_wowhead")
            if x.get(k) is not None}
