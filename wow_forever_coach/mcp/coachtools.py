"""The coach's answers over the Overview's rules (wow_forever_coach.insights):
next_moves, sanity_check, the Favor plan, and play_analysis, the kept
analysis' findings and nudges.
"""

from __future__ import annotations

import copy
import json

import wow_forever_coach.mcp.geartools as GT
import wow_forever_coach.mcp.reads as R
from wow_forever_coach import coverage, eventcache, favor, favorplan, insights
from wow_forever_coach.analysis import routeadvice, served
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear.dungeons import gear_args
from wow_forever_coach.mcp.common import Ctx
from wow_forever_coach.mcp.reads import (
    _cached,
    _store_key,
    analysis_age,
    analysis_status,
    bnet_vm_url,
    combatlog_read,
    combatlog_rows,
    copy_of,
    professions_now,
    setup_combatlog,
)
from wow_forever_coach.plan import dungeonview

from .store import parse_t


def _overview(ctx: Ctx, args: dict) -> tuple[str, dict]:
    """The character's Overview, once for next_moves and sanity_check: each
    worked the whole Overview out again (the page's data, gear, deaths, the
    Dungeons panel), 20 to 30 s each on a real account's first call (sam-dumont/wow-mcp#752).
    Kept like the missing list (_cached: a minute, never past an upload or a
    moved input), with the events it read replayed (as_of)."""
    from .plantools import _inputs

    char = R.resolve_char(ctx, args)

    def overview():
        v = R._views(ctx)
        v.own_aliases(char)  # the character's aliases (Name-Realm and Name Realm are one)
        try:
            panel = dungeonview.build(_inputs(ctx, args))
        except LookupError:
            panel = {}
        return v.overview(char, dungeon_panel=panel)

    def work():
        return eventcache.computed(overview)

    key = ("overview", *_store_key(ctx), char, bnet_vm_url(ctx), json.dumps(args, sort_keys=True, default=str))
    ov, seen = _cached(ctx, key, work)
    eventcache.replay(seen)
    return char, copy.deepcopy(ov)


def _cited(cs: list[dict]) -> list[dict]:
    return [{"point": c["text"], "from": c.get("cite"), "page_section": c.get("link"),
             **({k: c["gain"][k] for k in ("handins", "xp_quests", "unknown_handin_xp") if k in c["gain"]}
                if c.get("kind") == "dungeon" and "handins" in (c.get("gain") or {}) else {})} for c in cs or []]


def _favor_buy(ctx: Ctx, char: str) -> dict | None:
    """The camp offers for the character's professions with Favor's gold price, the crate to fill and the way
    to the camp's standing (wow_forever_coach.favor.buy_lines), kept in the character's copy with the options (read once
    per build, not per call); {"missing": why} without a sheet."""
    from datetime import date

    from wow_forever_coach.mcp import proftools

    def make() -> dict | None:
        g, who, _rate = proftools.who_for(ctx, char)
        if g.get("early") or not who:
            return {"missing": (g.get("early") or {}).get("why") or "no character sheet yet"}
        return favor.buy_lines(who)

    cp = copy_of(ctx, char)
    return cp.kept(("favor_buy", date.today().isoformat()), make) if cp else make()


def favor_plan(ctx: Ctx, char: str) -> dict | None:
    """The Favor gear plan's brief (wow_forever_coach.favorplan, computed in the gear advice): the Favor patterns to buy
    for gear and the ways to their Favor and standing, kept in the character's copy for the day (read once per
    build, not per call). None without a sheet or without a Favor pattern that makes an upgrade now."""
    from datetime import date

    def make() -> dict | None:
        g = GT._gear_inputs(ctx, char)
        if g["early"]:
            return None
        try:
            a = gearadvice.advise(gearrefdata.reference(), g["sheet"], **gear_args(g))
        except geartables.GearError:
            return None
        return favorplan.brief(a.get("favor_plan"))

    cp = copy_of(ctx, char)
    return cp.kept(("favor_plan", date.today().isoformat()), make) if cp else make()


FAVOR_PLAN_NOTE = (" favor_plan: the Merchant's Favor patterns to buy for gear, one a slot, in order (code computed "
                   "it): open with its `model` line as is, give its steps as they are, then gold_only (every crate "
                   "bought on the auction house or from a vendor; the standing is the writs') against free_route "
                   "(the first crate, what is held, the rest gathered, time not measured); name what each line has "
                   "no price for.")


def t_next_moves(ctx: Ctx, args: dict) -> dict:
    char, ov = _overview(ctx, args)
    nm = ov["next_moves"]
    return {"char": char, "question": "Besides following Polestar, what should I do now?",
            "answer": _cited(nm["moves"]), "on_track": _cited(ov["on_track"]["claims"]),
            # The Overview's verdict on that pace, its words naming the route
            # and the band (insights.pace_verdict): say this one, not another.
            "pace_verdict": ov["on_track"].get("verdict"),
            **({"pace_verdict_why": ov["on_track"].get("verdict_why")} if not ov["on_track"].get("verdict") else {}),
            "checked": nm["checks"], "not_possible_yet": nm["not_possible_yet"],
            **({"favor_buy": fb} if (fb := _favor_buy(ctx, char)) else {}),
            **({"favor_plan": fp} if (fp := favor_plan(ctx, char)) else {}),
            "note": ("" if not fp else FAVOR_PLAN_NOTE.strip() + " ")
                    + "Each point says what it was computed from. favor_buy: the Merchant's Favor offers for a "
                    "profession the character has, Favor's gold price, the crate to fill and the way to the "
                    "camp's standing (standing.path); quote its lines as is, with what each line has no price for. "
                    "Gear gains use our levelling weights below 60, "
                    "PvE or PvP weights at 60 (see `score_source`)."}


def t_sanity_check(ctx: Ctx, args: dict) -> dict:
    """The page's findings, the latest deaths, and what the killers stand on:
    the Recorder's death record, with the combat log's standing beside it
    from coverage and the fights stored (never a fixed sentence: the log is
    optional, and a character with fights has one)."""
    char, ov = _overview(ctx, args)
    sc = ov["sanity_check"]
    fields = ("t", "zone", "level", "killer", "attackers", "fight_s", "level_gap", "fight")
    deaths = [{k: d[k] for k in fields if k in d} for d in ov["deaths_detail"]]
    fights, kills = combatlog_rows(R.metrics(ctx, char))
    log = coverage.combatlog(fights, kills, *combatlog_read(ctx, char), setup=setup_combatlog(ctx, char))
    times = [parse_t(d["t"]).timestamp() for d in deaths if d.get("t")]
    inside = sum(any(a - coverage.KILL_BEFORE_S <= t <= b + coverage.KILL_AFTER_S for a, b, *_ in fights)
                 for t in times)
    note = ("Killers come from the Recorder's pick, or the combat log's last hit where the Recorder had none. "
            "Without either, the last hostile creature seen is a likely killer. ")
    if fights:
        note += (f"The combat log holds {len(fights)} fight{'s' if len(fights) != 1 else ''} for this character "
                 f"(coverage {log['state']}); {inside} of the {len(times)} deaths listed "
                 f"{'is' if inside == 1 else 'are'} inside one. A death outside every logged fight has no blow by "
                 "blow.")
    else:
        note += "The combat log holds no fight for this character, so no death can be read blow by blow."
    return {"char": char, "question": "Is there anything stupid I'm doing?",
            "findings": _cited(sc["findings"]), "death_clusters": ov["clusters"], "deaths": deaths,
            "checked": sc["checks"],
            "not_possible_yet": [x for x in sc["not_possible_yet"] if not (fights and x == insights.NO_COMBATLOG)],
            "combatlog": {"state": log["state"], "fights": len(fights), "deaths_listed": len(times),
                          "deaths_in_a_fight": inside, "fix": log.get("fix")},
            "note": note}


def t_play_analysis(ctx: Ctx, args: dict) -> dict:
    """The play analysis' kept findings (wow_forever_coach.analysis), each with the
    SQL that showed it, re-run on the latest data every night."""
    char = R.resolve_char(ctx, args).replace(" ", "-")
    a = served.answer({k: v for k, v in ctx.environ().items() if k.startswith("ANALYSIS_")}, char, "full",
                      route_for=lambda state: routeadvice.live(ctx.store, char, state),
                      professions=professions_now(ctx, char))
    a.pop("runs", None)
    if a.get("last_analysis"):
        a["age"] = analysis_age(ctx, char)
    a["analysis_status"] = analysis_status(ctx, char)
    return a
