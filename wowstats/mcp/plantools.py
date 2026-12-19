"""The planner's MCP tools (wowstats.plan) and the knowledge base's.

plan_session, how_did_my_plan_go, next_step, mount_goal, whats_new, and
the answers behind `gear` and `dungeons` with options (t_gear_options,
t_dungeon_options): the session planner's numbers,
from game data only (the planner never reads vm-wow). kb_search and
kb_rule, kb_topics: the one knowledge base the analysis and the planner
read, every statement with where it comes from and when it was checked.

Every number in these answers comes from the estimator; a client model
should quote them as they are and say "unknown" where an answer has none.
plan_session answers with the plan's facts and the options priced beside
the route (price_options' shape, runners-up included); the client's model
chooses, writes, and check_plan lists any number neither holds. No model
runs on the server.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import wowstats.mcp.coachtools as CO
import wowstats.mcp.common as C
import wowstats.mcp.geartools as GT
import wowstats.mcp.markettools as MT
import wowstats.mcp.reads as R
import wowstats.mcp.tools as T
from wowstats import balance, forever, holdings, news, options, pvpguide, trainers
from wowstats.analysis import kb, keeping, routeadvice, statefiles
from wowstats.durations import dur
from wowstats.gear import bis as gearbis
from wowstats.gear import tables as geartables
from wowstats.gear import weights as gearweights
from wowstats.links import dungeon_guides, dungeon_url
from wowstats.money import price_text
from wowstats.options import formula, horizon
from wowstats.options.formula import num
from wowstats.plan import dungeonview as DV
from wowstats.plan import estimate as E
from wowstats.plan import planner, price, store, write
from wowstats.stores import opt_num

from .store import SourceError

CHAR = C.CHAR
CONTEXT = {"type": "string", "enum": ["levelling", "max-level-pve", "pvp"],
           "description": "What the session is for. Default: levelling until the route's last level, then "
                          "max-level PvE. Levelling is planned along the route; pvp plans a battleground "
                          "session (battleground, rank goal, rules in force, PvP gear) at any level."}
CITE = ("Game rules and facts here come from the knowledge base with their source and the day it was checked "
        "(kb_search, kb_rule, kb_topics): say 'rule as of <last_verified>, <source>', call a classic_fallback a "
        "fallback, and say 'unknown' where there is none.")


def _env(ctx: C.Ctx) -> dict:
    return ctx.environ()


def _inputs(ctx: C.Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args).replace(" ", "-")
    # The weights' mode (gear's `mode`); Leveling is the cache's plain entry.
    mode = gearweights.mode_key(args["mode"]) if args.get("mode") else None
    # PvP rewards: gear's `pvp` when asked, else the saved toggle (planner.inputs).
    pvp = C.truthy(args["pvp"]) if args.get("pvp") is not None else None
    worn = R.bnet_worn(ctx, char) if R.bnet_vm_url(ctx) else None
    views = R._views(ctx)
    return planner.inputs(_env(ctx), char, store=ctx.store, battlenet=worn,
                          gear_inputs=lambda: views.gear_inputs(char), gear_key=views.inputs_key(char), mode=mode,
                          pvp=pvp)


def _no_data(char: str, why: str) -> dict:
    return {"char": char, "answer": None, "why": why}


def answers(fn):
    """No events for the character is an answer ("nothing yet"), not an error."""
    def wrapped(ctx: C.Ctx, args: dict, **kw) -> dict:
        try:
            return fn(ctx, args, **kw)
        except LookupError as e:
            return _no_data(str(args.get("char") or ctx.default_char or ""), str(e))
    wrapped.__name__ = fn.__name__
    wrapped.__doc__ = fn.__doc__
    return wrapped


PLAN_NOTE = (
    "blocks and facts are the estimator's plan along the route. options are the choices it can price, on one scale "
    "(price_options' shape: seconds, XP and level, each {v, t, b} with b a key of bases): o0 is that route, the "
    "others are runners-up with what they give up against it (vs_default), their risk and what can't be priced "
    "(cant_price, with the reason). Choose for this player and say why: character_summary's play says how they "
    "play, the constraints are theirs. An idea of your own: price it with price_options. Quote numbers as facts "
    "and options give them (t), then check_plan (a number another tool gave: in its `other`). estimated: "
    "a plan by level from the level times, not from guide "
    "steps; unlock says what lifts it. ")


def t_plan_session(ctx: C.Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args).replace(" ", "-")
    if str(args.get("context") or "").strip().lower() == "pvp":
        return pvp_session(ctx, char)

    def priced(inp: dict, e: dict) -> dict:
        # The same inputs and hours as the plan; no dungeon runner-up for a
        # player who ruled dungeons out.
        runners = 0 if (e.get("constraints") or {}).get("no_dungeons") else price.RUNNERS
        return price.price(inp, e["hours"], None, None, T.coverage_for(ctx, inp["who"]["char"]), runners)

    # The words may hold a horizon: hours a day, N days, a date (estimate.parse_constraints). The arguments win.
    said = E.parse_constraints(str(args.get("constraints") or "")[:300])
    days = args.get("days") if args.get("days") is not None else said.get("days")
    until = args.get("until") or said.get("until")
    stated = opt_num(args.get("hours_per_day"))
    stated_src = None
    if stated is None and said.get("hours_per_day"):
        stated = said["hours_per_day"]
        stated_src = said.get("hours_per_day_rule") or f"what the player said: {said['hours_per_day_said']}"
    # Hours a day with no date: day by day to the goal (coach: the raid, else the day the cap lands).
    to_goal = stated is not None and days is None and not until
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or days < 1):
        raise C.ToolError("days is a whole number from 1")
    if stated is not None and not 0 < stated <= 24:
        raise C.ToolError("hours_per_day is a number above 0, at most 24")
    if until:
        from wowstats.kb import facts as kbfacts
        from wowstats.options import horizon

        try:
            horizon.end_date(kbfacts.today(), None, str(until))
        except ValueError as e:
            raise C.ToolError(f"until: {e} (a date YYYY-MM-DD from today on)") from None
    hours = opt_num(args.get("hours"))
    if hours is None and (days or until or to_goal) and stated:
        hours = max(0.5, min(8.0, stated))  # day 1 keeps the route's detail, for the hours of one day
    kept: dict = {}

    def priced_and_coached(inp: dict, e: dict) -> dict:
        got = priced(inp, e)
        try:
            kept["coach"] = coach(ctx, char, inp, days, until, stated, stated_src, to_goal)
        except Exception:  # noqa: BLE001 - the plan stands without its coach; the log keeps the bug
            import logging

            logging.getLogger(__name__).exception("coach: none for %s", char)
            kept["coach"] = None
        # The coach's numbers are numbers a write-up may quote, and its derived ones are recomputed by check_plan.
        if kept["coach"] and isinstance(got, dict):
            got = {**got, "coach_facts": coach_facts(kept["coach"])}
            e["derived"] = formula.derived(kept["coach"])
        return got

    try:
        out = planner.plan(_env(ctx), char, hours, str(args.get("constraints") or "")[:300],
                           args.get("context") or None, store=ctx.store, options=priced_and_coached)
    except LookupError as e:
        return _no_data(char, str(e))
    e = out["estimate"]
    opts = out.get("options") or {}
    return {"char": char, "context": e.get("context"), "supported": e.get("supported"),
            **({"coach": kept["coach"]} if kept.get("coach") else {}),
            "estimated": bool(e.get("estimated")), "unlock": e.get("unlock"),
            # Not supported (max-level PvE, PvP): the estimator's one line.
            **({} if e.get("supported") else {"message": out["markdown"]}),
            "options": opts.get("options") or [], "bases": opts.get("bases") or {},
            "facts": e.get("facts") or {},
            "blocks": [{"id": b["id"], "keys": sorted(k for k in e["facts"] if k.startswith(b["id"] + "."))}
                       for b in e.get("blocks") or []],
            "constraints": e.get("constraints"), "coming_up": _near_events(ctx, char),
            **({"favor_plan": fp} if (fp := CO.favor_plan(ctx, char)) else {}),
            "note": PLAN_NOTE + (COACH_NOTE if kept.get("coach") else "") + CITE
                    + (CO.FAVOR_PLAN_NOTE if fp else "")
                    + " coming_up: Forever events within 4 weeks that concern the character (news tool), with "
                      "their announced day; mention one when it changes what the session should do."}


COACH_NOTE = (
    "coach: what is within reach, priced in full (wowstats.options). goals come from the state block; each option "
    "has its cost, time, gain, prereqs (met or not, and the option that meets it), travel (the flight path, the "
    "fare from home, the measured flight time where flown) and the goals it serves. joins are options sharing a "
    "trip or a prerequisite, the travel counted once (travel.saved_copper) and `pays`: the crafts of a cooldown "
    "that pay a goal's gold. horizon (with days or until, or hours a day alone: to `ends`): day by day to the date, "
    "at hours_per_day (the player's last 7 days unless they said otherwise; its src says a range's rule), "
    "levelling in the hours left. Numbers: `v` with `src`, or `f` over "
    "`in`: quote v and show f. A number of your own goes in check_plan's `derived` with its formula. Pick for "
    "the player, name the join and the runner-up with its price. ")


def coach(ctx: C.Ctx, char: str, inp: dict, days: int | None, until: str | None,
          stated: float | None, stated_src: str | None = None, to_goal: bool = False) -> dict | None:
    """The options and joins (computed once per data change, the market scan and the day: kept with the
    character's shared copy) and, with a date, days or hours a day (to_goal), the plan over the days. None
    without a state block."""
    import logging
    from datetime import date

    from .proftools import who_for

    block = T.state_for(ctx, char)
    if not block:
        return None
    today = date.fromisoformat(block["as_of"])
    try:
        g, who, _rate = who_for(ctx, char)
    except Exception:  # noqa: BLE001 - the options stand without professions and the purse; the log keeps the bug
        logging.getLogger(__name__).exception("coach: no professions for %s", char)
        g, who = {}, None
    scan = ((g.get("market") or {}).get("scan") or {}).get("day")
    held = tuple(sorted((who.held_at if who else {}).items()))

    def make() -> dict:
        p = E.pace(inp)
        dl = E.dungeons(inp, p, E.mounts(inp, p))
        m = R.metrics(ctx, char)
        return options.build(options.Inputs(block, today, who, dl, _rep(m.ask) if m else {},
                                            home=(inp.get("bind"), inp.get("zone")), level=inp.get("level")))

    cp = R.copy_of(ctx, char)
    built = cp.kept(("options", today.isoformat(), scan, held, inp.get("level")), make) if cp else make()
    if days is None and not until and not to_goal:
        return built
    pace = block.get("pace") or {}
    hpd = stated if stated is not None else pace.get("hours_per_day")
    if not hpd:
        built["horizon"] = {"why": "no hours a day: no play recorded in the last 7 days; say how many hours a day "
                                   "(hours_per_day)"}
        return built
    src = stated_src or ("what the player said" if stated is not None else pace.get("hours_per_day_basis"))
    ends = None
    if to_goal:
        end, ends = goal_end(built, pace, today, hpd)
        if end is None:
            built["horizon"] = {"why": "hours a day but no date: no raid on the calendar and no measured pace to "
                                       "the cap; say the days (days) or the date (until)"}
            return built
    else:
        end = horizon.end_date(today, days, until)
    built["horizon"] = horizon.spread(built, block, today, end, hpd, src)
    if ends:
        built["horizon"]["ends"] = ends
    return built


def goal_end(built: dict, pace: dict, today, hpd: float):
    """Where a plan at hours a day with no date ends: the raid on the calendar (a goal's date), else the day
    the cap lands at those hours (state.pace's hours to the cap). (date, why) or (None, None)."""
    import math
    from datetime import date, timedelta

    raid = next((g for g in built.get("goals") or [] if g["id"] == "raid" and g.get("on")), None)
    if raid:
        return date.fromisoformat(raid["on"]), f"the goal's date: {raid['what']} on {raid['on']}"
    # The calendar's hours: the leveling hours with the recent share of
    # professions and town beside them (state.pace play_hours_to_cap).
    key = "play_hours_to_cap" if isinstance(pace.get("play_hours_to_cap"), (int, float)) else "hours_to_cap"
    h = pace.get(key)
    if isinstance(h, (int, float)) and h > 0:
        n = math.ceil(h / hpd)
        return today + timedelta(days=n - 1), {"why": "the day the cap lands at these hours a day",
                                               "days": num(n, f"ceil({key} / hours_per_day)",
                                                           **{key: h}, hours_per_day=hpd)}
    return None, None


def _rep(ask) -> dict:
    """Faction name (lower) -> {per_hour, spot}: the character's own pace for each faction it gained, and the
    zone it gained the most in."""
    out = {}
    try:
        for r in ask(metrics=["rep_per_online_hour"], group_by=["faction_id"]):
            name = (forever.faction(r.get("faction_id")) or {}).get("name")
            if name and r.get("rep_per_online_hour"):
                out[name.lower()] = {"per_hour": float(r["rep_per_online_hour"])}
    except Exception:  # noqa: BLE001 - no pace: the option says unknown; the log keeps the bug
        import logging

        logging.getLogger(__name__).exception("coach: no reputation pace")
    return out


def coach_facts(c: dict) -> dict:
    """Every number of the coach, as a write-up may quote it: its value, and a copper amount as gold."""

    out = {}

    def walk(v, path):
        if isinstance(v, dict):
            if "v" in v and isinstance(v["v"], (int, float)) and not isinstance(v["v"], bool):
                out[path] = str(v["v"])
                if path.endswith("copper"):
                    out[path + ".gold"] = price_text(abs(int(v["v"])))
                for k, x in (v.get("in") or {}).items():
                    if isinstance(x, (int, float)):
                        out[f"{path}.in.{k}"] = str(x)
            for k, x in v.items():
                if k != "in":
                    walk(x, f"{path}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}.{i}")
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[path] = str(v)
            if path.endswith("copper"):
                out[path + ".gold"] = price_text(abs(int(v)))

    walk(c, "coach")
    return out


PVP_NOTE = ("A battleground session, from the knowledge base's sourced PvP rules and the gear tool's PvP mode. "
            "Pick the battleground among `battlegrounds.open_now` for this player and say why from the facts given "
            "(entry levels, where rank points and Honor come from, the rules in force). Rank goals: "
            "`rank.next` with the cumulative rank points it needs, as the source states them (quote its confidence). "
            "Apply `rules_in_force`: a PvP number from before a change's date is outdated by it. Gear: "
            "`gear_targets` are the gear tool's PvP picks; `gear` with mode pvp has the rest. Below 60: "
            "`before_60` is what to get ready. ")


def pvp_session(ctx: C.Ctx, char: str) -> dict:
    """plan_session with context pvp: a battleground session for the
    character's level (wowstats.pvpguide), its rank goal (the KB's rank
    rules), the balance changes in force in PvP (wowstats.balance) and the
    gear tool's PvP targets (mode pvp at 60, PvP rewards counted below)."""
    from wowstats.kb import rules as kbrules

    from .classtools import _who

    who = _who(ctx, char)
    level = who.get("level")
    if level is None:
        return _no_data(char, "no level recorded for the character yet")
    level = int(level)
    tal = who.get("talents") if isinstance(who.get("talents"), dict) else {}
    guide = pvpguide.guidance(char, level) or {}
    out = {"char": char, "context": "pvp", "supported": True, "level": level, "class": who.get("class"),
           "battlegrounds": guide.get("battlegrounds"), "progression": guide.get("progression"),
           "world_pvp": guide.get("world_pvp"), "ruleset": guide.get("ruleset")}
    # The rank: the character's own (the gear sheet's standings), the next one, its rank points and reward.
    try:
        rank = (R._views(ctx).gear_inputs(char).get("sheet") or {}).get("pvp_rank")
    except Exception:  # noqa: BLE001 - an unknown rank is said so; the plan stands without it
        rank = None
    rp, rewards = kbrules.static_rule("rank.cumulative_rp_thresholds"), kbrules.static_rule("rank.rewards")
    nxt = (int(rank) if isinstance(rank, int | float) else 0) + 1
    out["rank"] = {"now": rank if isinstance(rank, int | float) else "unknown",
                   **({"next": {"rank": nxt, "rank_points": (rp.get("value") or {}).get(str(nxt)),
                                "unlocks": ((rewards or {}).get("value") or {}).get(str(nxt)),
                                "source": rp.get("source_url"), "confidence": rp.get("confidence")}}
                      if rp and nxt <= 14 else {})}
    cap = kbrules.static_rule("honor.cap")
    if cap:
        out["honor"] = {"cap": cap.get("value"), "source": cap.get("source_url"), "date": cap.get("date")}
    block = balance.block(who.get("class"), tal.get("spec"), level, ("pvp",), build=balance.build_of(tal))
    if block:
        out["rules_in_force"] = block
    # Gear: the gear tool's own PvP mode (forced to levelling weights below 60, PvP rewards counted).
    try:
        g = T.BY_NAME["gear"].fn(ctx, {"char": char, "mode": "pvp", "pvp": True, "_full_slots": True})
        picks = [{"slot": x["slot"], "item": x["best_now"].get("item"), "line": x["best_now"].get("line"),
                  "item_id": x["best_now"].get("item_id"), "where": x["best_now"].get("where")}
                 for x in g.get("slots") or [] if isinstance(x.get("best_now"), dict)]
        out["gear_targets"] = {"mode": (g.get("mode") or {}).get("label") if isinstance(g.get("mode"), dict)
                               else g.get("mode"), "slots": picks}
    except C.ToolError as e:
        out["gear_targets"] = {"why": str(e)}
    if level < 60:
        later = (guide.get("battlegrounds") or {}).get("next")
        out["before_60"] = [
            "Queue the battlegrounds open now: rank points and Honor count from the first match.",
            *([f"Next battleground: {later}."] if later else []),
            "Count PvP rewards in gear (`gear` with pvp true) while levelling; at 60, `gear` with mode pvp "
            "scores for PvP.",
        ]
    out["note"] = PVP_NOTE + CITE
    return out


def _near_events(ctx: C.Ctx, char: str) -> list[dict]:
    """The events within news.NEAR_DAYS that concern the character, sourced:
    so a plan can make room for an attunement before a raid opens."""
    from .classtools import _who

    try:
        who = _who(ctx, char)
    except Exception:  # noqa: BLE001 - no class or level: no events to weigh
        return []
    rows = news.upcoming(char={**who, "spec": (who.get("talents") or {}).get("spec")
                               if isinstance(who.get("talents"), dict) else None}, cite=True)
    return [r for r in rows if r.get("concerns_you") and r.get("in_days") is not None
            and r["in_days"] <= news.NEAR_DAYS]


def t_check_plan(ctx: C.Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args).replace(" ", "-")
    p = store.latest(_env(ctx), char)
    if not p or not p.get("facts"):
        return _no_data(char, "no plan to check against: call plan_session first")
    # The player's own words from the session request, kept with the plan:
    # the write-up must keep them too, not only quote the facts' numbers.
    cons = E.parse_constraints(p.get("constraints") or "")
    # as_of: the data the plan was made from (none for a plan kept before it was recorded).
    # The plan's facts and its priced options' numbers (plan_session's
    # options): a write-up may pick a runner-up and quote it.
    known = {**(p.get("option_facts") or {}), **p["facts"]}
    other = args.get("other") if isinstance(args.get("other"), list) else []
    names = {t.name for t in T.TOOLS}
    unknown = sorted({str(o.get("tool")) for o in other if isinstance(o, dict) and o.get("tool") not in names})
    if unknown:
        raise C.ToolError(f"other: no tool named {', '.join(unknown)}; name the tool whose answer holds the number")
    year = datetime.fromtimestamp(p["made_t"], UTC).year
    # The model's own `derived` numbers are recomputed by the wrapper (wowstats.mcp.derived); here, the
    # plan's stored ones (the coach's formulas).
    out = write.check(str(args.get("text") or ""), known, cons, p.get("hours"), other, year)
    stored = [formula.recompute(n) for n in p.get("derived") or []]
    wrong = [d for d in stored if not d["ok"]]
    if stored:
        out["plan_derived"] = {"recomputed": len(stored), "wrong": wrong[:10]}
        if wrong:
            out["ok"] = False
            out["problems"] = out["problems"] + [f"the plan's {len(wrong)} derived numbers don't recompute"]
    return {**({"as_of": p["as_of"]} if p.get("as_of") else {}), "char": char, "plan_made": _iso(p["made_t"]),
            **out}


@answers
def t_how_did_my_plan_go(ctx: C.Ctx, args: dict) -> dict:
    inp = _inputs(ctx, args)
    forecasts = store.dungeon_review(_env(ctx), inp)
    revs = inp.get("plan_reviews") or []
    char = inp["who"]["char"]
    if not revs:
        result = _no_data(char, "no plan to compare yet: make one (plan_session), play past its first checkpoint, "
                                "then ask again")
        result.update(latest=None, dungeon_forecasts=forecasts)
        return result
    last = revs[-1]
    return {"char": char, "latest": {**last, "made": _iso(last["made_t"]), "played_since": dur(
        last["played_since_s"]), "checkpoints": [{**c, "planned": dur(c["planned_online_s"]),
                                                  "actual": dur(c["actual_online_s"])} for c in
                                                 last["checkpoints"]]},
            "dungeon_forecasts": forecasts,
            "earlier": [{"made": _iso(r["made_t"]), "ratio": r["ratio"]} for r in revs[:-1]],
            "calibration": inp.get("calibration"),
            "note": "ratio: online time the character needed over the time the plan gave, per checkpoint "
            "(1.0: on plan). The "
                    "median over reviewed plans scales the next plans (calibration)."}


@answers
def t_next_step(ctx: C.Ctx, args: dict) -> dict:
    inp = _inputs(ctx, args)
    e = E.estimate(inp, 0.75, "")
    if not e.get("supported"):
        return {"char": inp["who"]["char"], "answer": None, "why": e["message"], "unlock": e.get("unlock")}
    f = e["facts"]
    return {"char": inp["who"]["char"], "start_level": f["start.level"],
            "estimated": bool(e.get("estimated")), "unlock": e.get("unlock"),
            "blocks": [{"when": f"{f[b['id'] + '.start']} to {f[b['id'] + '.end']}", "what": b["title"],
                        "level_after": f[b["id"] + ".level"],
                        "why": [f"{w['text']} ({w['from']})" if w.get("from") else w["text"] for w in b["why"]],
                        "town_stop": b.get("town_stop", False)} for b in e["blocks"]],
            "town_errands": [f[k] for k in sorted(f) if k.startswith("town.errand")]
            if any(b.get("town_stop") for b in e["blocks"]) else [],
            "drop": [f[k] for k in sorted(f) if k.startswith("abandon")][:2]}


@answers
def t_price_options(ctx: C.Ctx, args: dict) -> dict:
    """wowstats.plan.price on the character's inputs; nothing is stored."""
    hours = opt_num(args.get("hours"))
    if hours is None:
        raise C.ToolError("hours is required: a number from 0.5 to 8")
    options = args.get("options")
    if options is not None and not isinstance(options, list):
        raise C.ToolError("options is a list of {label, parts}")
    if options and len(options) > price.MAX_OPTIONS:
        raise C.ToolError(f"at most {price.MAX_OPTIONS} options")
    if any(isinstance(o, dict) and len(o.get("parts") or []) > price.MAX_PARTS for o in options or []):
        raise C.ToolError(f"at most {price.MAX_PARTS} parts an option")
    inp = _inputs(ctx, args)
    cov = T.coverage_for(ctx, inp["who"]["char"])
    out = price.price(inp, hours, options or None, args.get("wish"), cov)
    return {**out, "coverage": cov} if cov is not None else out


# What the plain gear answer says of a slot, joined onto its options (#709): one call for "what are my
# upgrades and how do I get each".
SLOT_FROM_GEAR = ("worn", "worn_type", "worn_standing", "worn_tier", "left_out", "negligible", "negligible_why",
                  "bis", "pick", "best_now", "next_within_3_levels")
# Of the items it names (bis, best_now, next_within_3_levels), what the item is and how far it goes: its ways
# are in the slot's options, said once (the whole records were 1,000 characters each, 2026-12-08).
ITEM_KEEP = ("item", "item_id", "level", "line", "bis_pct")
# Of an upgrade on sale (buy_now): the same, its slot and the auction house's price.
BUY_KEEP = ("item", "item_id", "slot", "level", "line", "bis_pct", "auction_house")


def _slim(v, keep: tuple = ITEM_KEEP):
    return {k: v[k] for k in keep if k in v} if isinstance(v, dict) and "item" in v else v


def _matches(text: str, *values) -> bool:
    """`text` (lower case) is part of one of the names, or one of the ids."""
    return any(v is not None and (text == str(v) or (isinstance(v, str) and text in v.lower())) for v in values)


def _item_named(x, text: str) -> bool:
    return isinstance(x, dict) and _matches(text, x.get("item"), x.get("name"), x.get("item_id"))


_STANDING = re.compile(r"^(?:BiS|(\d+)% of BiS)")


def _rebadge(o: dict, slot: str, standing: str | None) -> dict:
    """An option's badge on the joined slot's own standing: the options come from the plan's gear advice, the
    standing from the gear answer, and the two can be read at different times (the eval of 2026-12-09, during a
    rebuild: "Staff of Lore 70%" in the options beside "54% of BiS" for the slot). The worn item is the same
    item in both, so its two shares give the ratio of the two BiS scores: each option's share is put on the
    slot's scale, its words and colour with it. Nothing to do when they agree or either share is unknown, nor
    for a ring or trinket: the slot's standing is one of the pair, an option's the one it replaces (34% beside
    the slot's 87%: not the same item, so no ratio)."""
    if slot in {geartables.SLOT_NAMES[i] for i in geartables.PAIRED}:
        return o
    m = _STANDING.match(standing or "")
    worn_a = o.get("bis_pct_worn")
    if not m or not worn_a or o.get("bis_pct") is None:
        return o
    worn_p = int(m.group(1)) if m.group(1) else 100
    if worn_p == worn_a:
        return o
    pct = round(o["bis_pct"] * worn_p / worn_a)
    out = {**o, "bis_pct": pct, "bis_pct_worn": worn_p, "delta_pct": pct - worn_p,
           "bis_tier": gearbis.bis_tier(pct, pct >= 100), "bis_tier_worn": gearbis.bis_tier(worn_p, worn_p >= 100)}
    out["line"] = gearbis.gain_words({**out, "slot_name": slot})
    return out


def _join_slots(options: list[dict], plain: dict | None, slot: str, item: str,
                favor: dict | None = None) -> list[dict]:
    """Every slot: the plain gear answer's standing, BiS and best items beside
    each way to an upgrade (gear_options) and the Favor pattern the Favor gear
    plan buys for it, filtered by slot and item. A slot with no way to an
    upgrade still says where it stands."""
    by_slot = {s["slot"]: s for s in (plain or {}).get("slots") or []}
    pattern = {x["slot"]: x for x in (favor or {}).get("picks") or [] if x.get("slot")}

    def row(k: str, opts: list[dict]) -> dict:
        v = by_slot.get(k) or {}
        opts = [_rebadge(o, k, v.get("worn_standing")) for o in opts]
        got = {f: _slim(v[f]) for f in SLOT_FROM_GEAR if f in v}
        if (got.get("best_now") or {}).get("item_id") is not None and \
                got["best_now"]["item_id"] == (got.get("bis") or {}).get("item_id"):
            got["best_now"] = "bis"  # the BiS is wearable now: said once
        return {"slot": k, **got,
                **({"favor_pattern": pattern[k]} if k in pattern else {}), "options": opts}

    out = [row(s["slot"], s["options"]) for s in options]
    seen = {s["slot"] for s in options}
    out += [row(k, []) for k in [*by_slot, *pattern] if k not in seen and not seen.add(k)]
    if slot:
        out = [s for s in out if slot in str(s["slot"]).lower()]
    if item:
        kept = []
        for s in out:
            opts = [o for o in s["options"] if _item_named(o, item)]
            if opts or _matches(item, s.get("worn")) or any(_item_named(s.get(k), item) for k in
                                                           ("bis", "pick", "best_now", "next_within_3_levels",
                                                            "favor_pattern")):
                kept.append({**s, "options": opts})
        out = kept
    return out


def _bound_options(out: dict, cap: int) -> dict:
    """The answer under `cap` characters with every slot kept: the slot with
    the most ways to an upgrade loses its least worth one outside the zone
    the character is in (gear's order: held, then this zone), until it fits,
    never its first; each slot says how many it left out."""
    def size(v) -> int:
        return len(json.dumps(v, ensure_ascii=False, default=str))

    total = size(out)
    if total <= cap:
        return out
    weights = [[size(o) + 1 for o in s["options"]] for s in out["slots"]]
    while total > cap:
        i = max(range(len(out["slots"])), key=lambda j: len(out["slots"][j]["options"]))
        s = out["slots"][i]
        if len(s["options"]) <= 1:
            break
        opts = s["options"]
        j = next((k for k in range(len(opts) - 1, 0, -1) if not opts[k].get("in_current_zone")), len(opts) - 1)
        del opts[j]
        total -= weights[i].pop(j)
        s["options_left_out"] = s.get("options_left_out", 0) + 1
    out["options_cut"] = (f"Kept under {cap:,} characters, the slots' least worth ways outside this zone left out "
                          "(options_left_out): "
                          "ask again with `slot` or `item` for all of a slot's.")
    return out


@answers
def t_gear_options(ctx: C.Ctx, args: dict, plain: dict | None = None) -> dict:
    """Per slot every way to an upgrade, joined with `plain`, the gear
    answer without options (its standing, BiS and best items per slot, what
    is on sale): one call answers "my upgrades and how to get each"."""
    # Scored in gear's mode (lvl, pvp, pve), like gear without options
    # (MCP eval pve_shoulder, 2026-11-24: options answered the Leveling picks).
    mode, mode_from = gearweights.mode_key(args.get("mode")), args.get("mode_from")
    inp = _inputs(ctx, args)
    p = E.pace(inp)
    m = E.mounts(inp, p)
    dl = E.dungeons(inp, p, m)
    zone = R.current_zone(ctx, R.resolve_char(ctx, args))
    requested = mode
    mode = gearweights.mode_at_level(requested, inp["level"])
    mode_from = GT._gear_mode_from(requested, mode, mode_from)
    slot, item = (str(args.get(k) or "").strip().lower() for k in ("slot", "item"))
    # The Favor gear plan, kept for the day in the character's copy (prep once, serve static).
    favor = CO.favor_plan(ctx, inp["who"]["char"])
    slots = _join_slots(E.gear_options(inp, p, dl, m, zone=zone), plain, slot, item, favor)
    if "limit" in args:
        slots = slots[:C.limit_arg(args, len(slots), 40)]
    # Every slot whole, its ways cut to the answer's own share (tools.KB_CHARS, the knowledge-base tools' too):
    # the footnotes every answer gets (rules_in_force, state, coverage) took 17,000 more on the lab fixture, and
    # the server's own runner cuts a tool result at 40,000 (mcp.auto.RESULT_CHARS). Every way of that
    # fixture's 15 slots was 392,380 characters (2026-12-08).
    out = {"char": inp["who"]["char"], "level": inp["level"], "zone": zone, "spec": inp.get("gear_spec"),
           "mode": gearweights.modes_out(mode, inp["level"]), "mode_from": mode_from,
           "pvp_rewards": {"counted": bool(args.get("pvp")) or mode == "pvp",
                           "from": "the PvP mode" if mode == "pvp" else args.get("pvp_from") or "the default (off)"},
           **({"equipped_sets": plain["equipped_sets"]} if plain and plain.get("equipped_sets") else {}),
           **({"slot": slot} if slot else {}), **({"item": item} if item else {}),
           "slots": slots,
           **({"why": "no slot or upgrade matches " + " and ".join(repr(x) for x in (slot, item) if x)}
              if (slot or item) and not slots else {}),
           "kinds": sorted({o["kind"] for s in slots for o in s["options"]}),
           "buy_now": [_slim(u, BUY_KEEP) for u in (plain or {}).get("buy_now") or []],
           "auction_house": (plain or {}).get("auction_house"),
           **({"standing_against": plain["standing_against"]} if (plain or {}).get("standing_against") else {}),
           # Its picks are each in their slot (favor_pattern); the plan's steps and routes are next_moves' and
           # professions' (3,266 characters on a fixture: room the ways need here).
           **({"favor_plan": {**{x: favor[x] for x in ("camp", "favor_total", "standing_needed") if x in favor},
                              "steps": "next_moves or professions: favor_plan"}} if favor else {}),
           "note": "Every slot, the upgrades' best first: the worn item and its standing (worn_standing, BiS or "
                   "% of BiS against standing_against), bis, pick, best_now and next_within_3_levels (the item and "
                   "how far it goes; its ways are in options), and `options`: every way to an upgrade for it, "
                   "the best first; favor_pattern: the "
                   "Merchant's Favor pattern the Favor gear plan buys for the slot (favor_plan: its totals; its "
                   "steps are next_moves'). best_now \"bis\": the BiS is wearable now. buy_now: on sale, with "
                   "the auction house's price. "
                   "Gains use our levelling weights below 60, PvE or PvP weights at 60 (see `score_source`). "
                   "bis_pct is the item's share "
                   "of its slot's best at this level (100 = BiS), bis_pct_worn the worn one's (null: an empty slot), "
                   "delta_pct the difference; `line` is the page's words, \"70% → 91% on your chest\": say it as "
                   "is, never \"+21%\" (that reads as 21% more stats). All null when there's nothing to "
                   "measure against. `zone` is where the character is now (character_summary's and gear's); "
                   "`in_current_zone` marks an option whose source is there. Each option says what it "
                   "costs: time (a quest on the route, dungeon trips at the drop chance), luck (a world drop: a "
                   "bonus, never a plan step; the observed AH price for the character's house) or a craft. " + CITE}
    return _bound_options(out, T.KB_CHARS)


def _dungeon_links(name: str | None) -> dict:
    """A dungeon's Wowhead Forever page (its guide, else its zone, else a
    search, as the page links it) and, for one split in wings, each wing's
    guide."""
    gs = dungeon_guides(name)
    return {"url": dungeon_url(name, forever.area_id(name) if name else None) or (
        trainers.search_url(name) if name else None),
            **({"guides": gs} if len(gs) > 1 else {})}


DUNGEON_SORTS = ("rank", "gear")
# The parts only a dungeon asked by name carries (estimate.dungeons' `named`), said only then.
NAMED_NOTE = (
    "A dungeon named in `dungeon` is answered at any level, out of range included, with five more parts. "
    "at_your_level: its creatures' levels, the highest level that is gray (0 XP) at the character's level, how "
    "many kinds are gray and the kill XP a run still gives (say 0 XP when gray is 'all'); levels_from says when "
    "the levels are a Classic fallback. bosses: each boss's level, whether it is gray, its drops ForeverDB lists "
    "(`drops`, the upgrades among them in top_items: upgrades_in_top_items); `summon` is what calls it when the "
    "data has it, `spawn` marks one the game spawns by script, whose trigger the data doesn't hold (kb_search the "
    "boss). boss_loot: those other drops, the likeliest first, with the boss and the chance (seen in Forever "
    "unless `basis` says otherwise). dungeon_quests: every quest of the dungeon with every item it rewards, "
    "gear or not, and xp_share, the part of its XP the character still gets by the KB's rule (null: unknown). "
    "gold: per run and per hour from the character's own runs there, or why not. `boss` (with `dungeon`) narrows "
    "bosses and boss_loot to the bosses whose name holds it, their drops whole. ")


def _gold_text(d: dict) -> dict:
    """A named dungeon's gold in words beside its copper."""
    g = d.get("gold")
    if not g or g.get("per_run_copper") is None:
        return {}
    return {"gold": {**g, "per_run": price_text(g["per_run_copper"], "exact"),
                     "per_hour": price_text(g.get("per_hour_copper"), "exact")}}


def _one_boss(d: dict, boss: str) -> dict:
    """A named dungeon's bosses and boss_loot narrowed to the bosses whose name holds `boss`, every drop of
    theirs (a size cut keeps the likeliest of the whole dungeon's), or why none."""
    if "bosses" not in d:
        return d
    bosses = [b for b in d["bosses"] if boss in str(b.get("boss") or "").lower()]
    names = {b.get("boss") for b in bosses}
    out = {**d, "bosses": bosses, "boss_loot": [i for i in d.get("boss_loot") or [] if i.get("boss") in names]}
    if not bosses:
        out["boss_why"] = (f"no boss of {d['name']} holds {boss!r}: its bosses are "
                           + ", ".join(str(b.get("boss")) for b in d["bosses"]))
    return out


FIRST_OPENS_WHY = ("no dungeon is open at this level: first_opens names the first ones, the level their door "
                   "opens (opens_from door: ForeverDB's) or else the Group Finder's minimum, with their levels")


@answers
def t_dungeon_options(ctx: C.Ctx, args: dict) -> dict:
    sort = str(args.get("sort") or "rank").strip().lower()
    if sort not in DUNGEON_SORTS:
        raise C.ToolError(f"sort is one of {', '.join(DUNGEON_SORTS)}")
    asked = str(args.get("dungeon") or "").strip().lower()
    boss = str(args.get("boss") or "").strip().lower()
    if boss and not asked:
        raise C.ToolError("boss narrows a dungeon's loot: name the dungeon too (dungeon)")
    inp = _inputs(ctx, args)
    p = E.pace(inp)
    m = E.mounts(inp, p)
    # A dungeon asked by name: that one at any level, with its whole loot and quest rewards (#712).
    dl = E.dungeons(inp, p, m, named=asked or None)
    if sort == "gear":
        # The gear it holds for this character first: the chance-weighted best upgrade per slot one clear
        # brings, then the gear per hour of the trip; unknown drop rates last.
        def gear_key(d: dict) -> tuple:
            per_h = (d.get("value") or {}).get("gear_per_hour")
            return (d.get("expected_gain_per_clear") is None, -(d.get("expected_gain_per_clear") or 0),
                    per_h is None, -(per_h or 0), d.get("rank") or 0)
        dl = sorted(dl, key=gear_key)
    # The rate every entry's vs_pace divides by, with its basis: one
    # definition (E.recent_pace).
    qxph, pace_from = E.recent_pace(inp, p)
    if boss:
        dl = [_one_boss(d, boss) for d in dl]
    keep = ("rank", "name", "min", "max", "levels", "fits_now", "opens_at", "verdict", "why", "priority", "goals",
            "expected_gain_per_clear", "known_gain_per_clear", "top_items", "quest_rewards", "deferred_quest_rewards",
            "quests_open", "gain", "trip", "value", "redo", "vs_guide")
    named = ("at_your_level", "bosses", "boss_loot", "dungeon_quests", "gold")  # a dungeon asked by name only
    return {"char": inp["who"]["char"], "level": inp["level"],
            "pace_xp_per_hour": round(qxph) if qxph else None, "pace_from": pace_from if qxph else None,
            "sorted_by": sort, **({"dungeon": asked} if asked else {}),
            **({"boss": boss} if boss else {}),
           "dungeons": [{**{k: d.get(k) for k in keep}, **{k: d[k] for k in named if k in d}, **_gold_text(d),
                         **({"boss_why": d["boss_why"]} if d.get("boss_why") else {}),
                          **_dungeon_links(d.get("name"))} for d in dl],
            **({"why": f"no dungeon's name holds {asked!r}"} if asked and not dl else {}),
            **({"first_opens": DV.first_opens(int(inp["level"]), inp["who"].get("faction")), "why": FIRST_OPENS_WHY}
               if not asked and not dl and isinstance(inp.get("level"), int | float) else {}),
            "instance_limit": inp.get("instance_limit") or "unknown: no sourced Forever rule in the knowledge base",
            "note": "sorted_by rank is the planner's order (`rank`); gear puts first the most expected gear per "
                    "clear for this character (expected_gain_per_clear, then gear per trip hour): lead with that "
                    "when the question is gear. Each dungeon lists its top 4 items and 3 quest rewards, all of "
                    "them when `dungeon` names it. "
                    "Lead with a high-priority trip that fits now. State its verdict and goals. A group_only trip is "
                    "only worth joining if the group is already going. 'gain' is one more run at the character's "
                    "level now, the same estimate the Overview and the Dungeons panel show (its 'summary' is their "
                    "line): from the character's own runs there (basis 'runs': trip time, kill XP carried to the "
                    "current level by the kill formula over the creatures killed), else the kill estimate's time "
                    "inside and kill XP (basis 'kill_model'; the knowledge base's clear time when there is none: "
                    "basis 'rules'), plus the pickups, travel and hand-ins Polestar's pick-up and hand-in rules plan "
                    "on the character's own quests from where it was last seen. gain.handins lists every hand-in "
                    "counted once, with its XP before the level cap and whether it is a prerequisite. "
                    "If unknown_handin_xp is positive, xp_quests is the known subtotal. "
                    "gain.trip has each part "
                    "(pickup_s, inside_s, handin_s, travel_s, lfg_s (an assumed wait to find a group), "
                    "total_s, xp_quests, xp_kills, xp_total, xp_per_hour, "
                    "vs_pace) as {value, label}: 'measured' (its own runs), 'route' (Polestar's rules on its "
                    "quests) or 'estimate' (the kill model, the clear time): say 'about' and 'estimate' for those. "
                    "The kill estimate counts in xp, vs_pace and the ranking. kills_unknown: no run and no kill "
                    "estimate, so the XP is the quests' alone and there is no verdict. gain.kill_xp is a run's kill "
                    "XP and time inside at the character's level: 'measured', 'estimate' (Classic's kill formula, "
                    "elites x2.5, players at its level and the wing's party size, Forever's dungeon factor 0.6; "
                    "buffs not included) or 'not_enough_data' (unlock says what is missing). Its provenance and "
                    "as_of carry the sources. Forever's dungeons are meant for their "
                    "quests and gear, not for running the same one over and over: lead with those. 'trip' and "
                    "'value' carry the same numbers for the planner. Expected gear "
                    "per clear is the chance-weighted best upgrade per slot. 'redo' is one more run of a dungeon "
                    "the character did, and looping it from the door. 'levels' keeps apart can_enter (the Group "
                    "Finder's minimum), recommended (the KB's range, `label` from its own sources, else the Group "
                    "Finder's), ideal (when "
                    "players usually go: Polestar's recorded entry levels, null when unknown) and door (ForeverDB's "
                    "entry level, absent when no source gives one); say its 'text' "
                    "('door from 39 (ForeverDB), Group Finder from 44, ...') with the dungeon; the Group "
                    "Finder's level is not the door, never 'not open' under it; 'opens_at' is the door's level "
                    "only. 'fits_now' follows the "
                    "ideal. 'vs_guide' sets each against Polestar's "
                    "dungeons for the level (from a dungeon's ideal, where players start it, to its top): agrees, "
                    "guide_says, we_say, the measured reason when they differ, and its numbers. Polestar is the "
                    "default: without a reason, follow it; quote the reason when offering a dungeon off its "
                    "list. A dungeon run in wings (Scarlet Monastery, Dire Maul, Blackrock Spire, Stratholme, "
                    "Maraudon) is one entry per wing, 'Scarlet Monastery: Library', with that wing's level range, "
                    "quests, kills, drops and trip; the character's runs count for a wing when its kills stayed "
                    "there, else the wing is an estimate. A quest in several wings counts in each: gain.quests[]."
                    "wings says where ('in') and 'how': 'all' needs each of them, 'any' is done in whichever. "
                    "gain.upgrades counts the quests' reward upgrades, gain.drop_upgrades the missing upgrades that "
                    "drop there. gain.drop_chance_pct is the estimated chance one drops per run, or null when unknown. "
                    "known_drop_chance_pct and known_gain_per_clear cover only published rates. "
                    "deferred_quest_rewards lists rewards this trip cannot collect, with the other wings or "
                    "prerequisites still needed. " + (NAMED_NOTE if asked else "") + CITE}


@answers
def t_mount_goal(ctx: C.Ctx, args: dict) -> dict:
    inp = _inputs(ctx, args)
    p = E.pace(inp)
    m = E.mounts(inp, p)
    dl = E.dungeons(inp, p, m)
    options = E.gold_options(inp, m, dl)
    held = _holdings(ctx, inp)
    if held and (o := holdings.sell_option(held)):
        options.insert(0, o)
    return {"char": inp["who"]["char"], "level": inp["level"], "gold": price_text(m["gold_copper"], "exact"),
            "gold_rate": inp.get("gold_rate"),
            "rates": [{**r, "per_hour": price_text(r["copper_per_hour"], "exact")} for r in m.get("rates") or []],
            "purse_fell": m.get("purse_fell"),
            "tiers": [{**t, "need": price_text(t["need_copper"], "exact"),
                       "left": price_text(t["left_copper"], "exact"),
                       "eta_played": dur(t["eta_played_s"]),
                       "eta_all_time_played": dur(t.get("eta_all_time_played_s")),
                       "eta_income_played": dur(t.get("eta_income_played_s")),
                       "gold_at_level": price_text(t["gold_at_level_copper"], "exact")}
                      for t in m["tiers"]],
            "current": (m.get("current") or {}).get("name"), "behind": m["behind"], "discount": m.get("discount"),
            "unknown": m.get("unknown"), "gold_options": options,
            "holdings": holdings.sell_block(held) if held else {
                "note": "no bags read yet (wow-bags from Altoholic or Syndicator): what you hold is unknown"},
            "note": "need is the selected route's remaining cost. A class quest has no training fee; unfinished "
                    "epic quest costs can be unknown. trainer_alternative_copper is the paid alternative. A tier's "
                    "left and eta_played include earlier unpurchased tiers. When comes_with_mount is true the "
                    "training includes the mount; "
                    "extra_mount_copper is a second vendor mount, optional and not in need: never quote it as the "
                    "price of riding. gold_rate is net gold per online hour between purse readings, over two "
                    "windows: `recent` (the newest sessions holding 5 h online) and `all_time`, each with what the "
                    "records show spent (training: the purse's own fall, else the trainer's price), the income (net + "
                    "spent) and the part "
                    "no record explains. Its top-level rate (`window` says which, `window_text` on how much) "
                    "projects eta_played and gold_at_level; eta_all_time_played is the same at the all-time rate, "
                    "eta_income_played at the window's income rate: the time if nothing more is spent. `rates` "
                    "names each time's rate, window and n. purse_fell: the purse fell over the window, so no time "
                    "at that net rate; `why` says what the window holds. Then give the other two times with their "
                    "window, never \"never\". No rate under 5 h online across the purse moves: gold_rate.why and each "
                    "tier's eta_why say so; quote them, never a time at a rate of your own. No forecast: say which "
                    "rate a time rests on. The savings roll "
                    "over to the next tier once one is bought. may_be_trained: the tier counts as not bought, but "
                    "nothing that reads the game saw it either way (no Altoholic spellbook with riding in it): say "
                    "\"if not trained yet\", never that it isn't. Gold options are priced, never required. "
                    "holdings: what selling the bags and bank raises now (sell_now: what no profession of "
                    "yours uses; materials apart), top lines with price_from ah (median, after the house's "
                    "cut and deposit) or vendor; say its note when the bank is old or unseen. The option with "
                    "copper_now is gold at once, not per hour. " + CITE}


def _holdings(ctx: C.Ctx, inp: dict) -> dict | None:
    """The bags and bank valued (wowstats.holdings), the advice's held upgrades kept apart; None when nothing
    is read or the read fails (the goal still answers)."""
    if ctx.store is None:
        return None
    ups = [u["item_id"] for u in inp.get("upgrades") or []
           if any(s.get("kind") in ("bags", "bank") for s in u.get("sources") or [])]
    try:
        return MT.held_valued(ctx, inp["who"]["char"], ups)
    except (SourceError, C.ToolError):
        return None


def t_whats_new(ctx: C.Ctx, args: dict) -> dict:
    days = int(args.get("days") or 7)
    char = R.resolve_char(ctx, args).replace(" ", "-")
    s = statefiles.load_state({k: v for k, v in ctx.environ().items() if k.startswith("ANALYSIS_")}, char)
    if not s:
        return {"answer": None, "why": "no play analysis yet for this character (the analyse tool runs one)"}
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    route = routeadvice.live(ctx.store, char, s)
    fs = [f for f in (s.get("findings") or {}).values() if not f.get("doubtful")]
    pick = ("key", "title", "text", "first_seen", "last_confirmed", "confirmations")
    def one(f: dict) -> dict:  # as_of: the data it last held on, absent when never recorded
        row = {k: f.get(k) for k in pick} | ({"as_of": f["as_of"]} if f.get("as_of") else {})
        past = routeadvice.past_finding(f, route)
        return {**row, "past": past} if past else row

    new = [one(f) for f in fs if (f.get("first_seen") or "") >= since]
    still = [one(f) for f in fs if (f.get("first_seen") or "") < since <=
             (f.get("last_confirmed") or "")]
    dropped = [d for r in s.get("runs") or [] if (r.get("at") or "") >= since for d in r.get("dropped") or []]
    # Balance changes a newer one replaced in the window (wowstats.balance.history): what stopped being a rule.
    from wowstats import balance

    ended = [{"effect": r["effect"], "from": r["date"], "until": r["valid_until"], "source": r["source_url"]}
             for r in balance.history() if str(r.get("valid_until") or "") >= since[:10]]
    # And the research facts a newer one closed (wowstats.kbrows.history), the only reader of that file.
    from wowstats import kbrows

    ended += [{"effect": r["effect"], "from": r["valid_from"], "until": r["valid_until"], "source": r["source_url"]}
              for r in kbrows.history() if str(r.get("valid_until") or "") >= since[:10]]
    # as_of: the newest event the last run's build read; absent on a state
    # kept before it was recorded (never guessed).
    return {**({"as_of": s["as_of"]} if s.get("as_of") else {}), "since": since, "new": new,
            "confirmed_again": still[:10], "dropped": dropped[:10],
            **({"rules_ended": ended} if ended else {}),
            # Held lines (on findings to revalidate) apart: keeping.standing.
            "nudges": (lines := keeping.standing(s, route))["nudges"], "on_hold": lines["on_hold"],
            **({"current_route": routeadvice.current(route)} if route else {}),
            "updated": s.get("updated"), "age": R.analysis_age(ctx, char),
            "note": "Each night every kept finding's SQL runs again on the latest data and its numbers are recomputed, "
                    "except one marked to revalidate: the next analysis judges it again, or retires it."}


def t_kb_search(ctx: C.Ctx, args: dict) -> dict:
    q = str(args.get("query") or "").strip()
    if not q:
        raise C.ToolError("query is required")
    k = kb.shared(_env(ctx))
    offset = C.offset_arg(args)
    page = k.search_page(q, args.get("kind") or None, C.limit_arg(args, 8, 25), args.get("scope") or None, offset,
                         full=bool(args.get("full")))
    if args.get("char"):  # an analysis lane: counted in its coverage
        from wowstats.analysis import drive

        drive.note_kb(_env(ctx), str(args["char"]).replace(" ", "-"))
    return {"query": q, **page, **C.page_info(offset, len(page["results"]), page["total"]),
            "note": "Each result carries its source (url, source_type, date, confidence, scope: forever or "
                    "classic_fallback). Cite it; a Classic fallback is said to be one. Say a fact's `label` (how "
                    "its sources back it) and, for a dated one, `now` with its day. kb_rule gives a static rule."}


def t_kb_rule(ctx: C.Ctx, args: dict) -> dict:
    k = kb.shared(_env(ctx))
    name = str(args.get("name") or "").strip()
    r = k.rule(name) if name else None
    if r is None:
        near = k.nearest_rules(name) if name else []
        return {"name": name or None, "rule": None, **({"nearest": near} if near else {}),
                "known": sorted(k.rules()),
                "why": ("no sourced rule of that name; `nearest` lists the closest names" if near
                        else "no sourced rule of that name: unknown") if name else "give a name from `known`"}
    return {"name": name, "rule": r}


def t_rules_in_force(ctx: C.Ctx, args: dict) -> dict:
    """Every balance change in force (wowstats.balance), or those for a
    character, a class, spec, level, mode or mechanic: the full records,
    with old and new values and sources. Advice answers carry the short
    form (`rules_in_force`)."""
    mode = str(args.get("mode") or "").strip().lower()
    if mode and mode not in balance.MODES:
        raise C.ToolError("mode is pve or pvp (without it: both)")
    mechanic = str(args.get("mechanic") or "").strip() or None
    if mechanic and mechanic not in balance.MECHANICS:
        raise C.ToolError(f"mechanic is one of {', '.join(balance.MECHANICS)}")
    cls, spec, level, char, build = args.get("class"), args.get("spec"), args.get("level"), None, None
    if cls and not balance.who(cls)["class"]:
        raise C.ToolError(f"unknown class {cls!r}")
    if args.get("char") or ctx.default_char:
        # The character's own class (asked by name, or by a class that is its own) brings its build: the
        # changes naming its talents and spells come first, `yours` (flintstep.talents dropped Stormstrike's).
        # A class asked that isn't the character's lists that class's changes, as before.
        who_char = R.resolve_char(ctx, args)
        from wowstats.stores import SourceError as ViewsSourceError

        try:
            w = T.rules_who(ctx, who_char)
        except (SourceError, ViewsSourceError):  # with a class asked, the list goes out without the build
            if not cls:
                raise
            w = {}
        if not cls or (w.get("class") and balance.who(cls)["class"] == balance.who(w["class"])["class"]):
            char, build = who_char, w.get("build") or {}
            cls, spec, level = w.get("class"), spec or w.get("spec"), level if level is not None else w.get("level")
    out = balance.listing(cls, spec, level, (mode,) if mode else balance.MODES, mechanic, build=build)
    return {**({"char": char} if char else {}), **out,
            "how": "Apply these to any advice: a guide's number from before a change's date is outdated by it. "
                   "Cite the change's date and source when a recommendation depends on it. `yours`: the change "
                   "names a talent of the character's build or a spell its class has by its level; state each "
                   "first, with its date and `do`. `coming`: the changes announced for a later day, soonest "
                   "first; each is in force from its date (`when`). `live`: Blizzard gave a window of days."}


def t_kb_topics(ctx: C.Ctx, args: dict) -> dict:
    """The research catalogue by lane: what each covers, as of when, and its
    open questions; with `lane`, that lane's documents, contradictions and
    open questions in full."""
    k = kb.shared(_env(ctx))
    lanes = k.meta.get("research") or {}
    lane = str(args.get("lane") or "").strip()
    if not lane:
        return {"lanes": {n: {x: v[x] for x in ("title", "last_verified", "facts", "notes", "rules",
                                                 "contradictions", "open_questions")} for n, v in lanes.items()},
                "note": "kb_topics with a lane lists its documents, contradictions and open questions; kb_search "
                        "(kind kb-fact or kb-note) finds a lane's dated facts (subject, attribute, value, the "
                        "source's own words) and notes, kb_rule a static rule. Every row carries its "
                        "source, scope (forever or classic_fallback), confidence and last_verified: say 'rule as of "
                        "<last_verified>, <source_type> <source_url>' and call a classic_fallback one a fallback."}
    if lane not in lanes:
        return {"lane": lane, "known": sorted(lanes), "why": "no research lane of that name"}
    rows = k.db.execute("SELECT id, kind, title, body, url, source_type, date, confidence, scope, last_verified "
                        "FROM docs WHERE kind IN ('kb-contradiction', 'kb-open-question') AND id LIKE ? ORDER BY id",
                        (lane + ":%",)).fetchall()
    pick = lambda kind: [{"id": r[0], "text": r[3], **({"source_url": r[4], "source_type": r[5], "date": r[6],  # noqa: E731
                                                      "confidence": r[7], "scope": r[8], "last_verified": r[9]}
                                                     if kind == "kb-contradiction" else {})}
                         for r in rows if r[1] == kind]
    lim = C.limit_arg(args, 15, 50)  # a slice: kb_search finds the rest
    con, opn = pick("kb-contradiction"), pick("kb-open-question")
    return {"lane": lane, **lanes[lane], "contradictions": con[:lim], "open_questions": opn[:lim],
            "truncated": len(con) > lim or len(opn) > lim,
            "note": "Open questions are unknowns: no source answers them, so the answer is 'unknown'."}


def _iso(t) -> str | None:
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="minutes") if t else None


S = C.schema
# One part of an option (wowstats.plan.price). `do` is free text: a part the
# server can't price comes back with cant_price, never an error.
PART = {"type": "object", "properties": {
    "do": {"type": "string", "maxLength": 40, "description": "route, dungeon or other."},
    "minutes": {"type": "number", "minimum": 0, "description": "route: its share of the budget (default: the "
                "rest); other: its length."},
    "name": {"type": "string", "maxLength": 80, "description": "dungeon: its name."},
    "legs": {"type": "array", "items": {"type": "string"}, "description": "dungeon: any of pickup, travel_to, "
             "group, inside, travel_back, handin (default: all)."},
    "group_wait_min": {"type": "number", "minimum": 0, "description": "dungeon: the group wait (default: 20, "
                       "assumed)."},
    "what": {"type": "string", "maxLength": 80, "description": "other: what it is."}},
    "required": ["do"]}
PLAN_TOOLS: tuple[C.Tool, ...] = (
    C.Tool("plan_session", "Plan my next hours",
           "A plan for the next N hours (default 3) to choose from: the route's blocks, checkpoints, end level, XP "
           "and gold, town stop, skips and mount (facts), and `options`: the route and up to 2 runners-up priced "
           "like price_options (value, basis, cant_price). By level without Recorder events. Constraints in "
           "plain words ('no dungeons'). `coach`: goals, the options within reach priced in full (recipes one trip "
           "away, reputations, dungeons, flight paths, dual spec, raid prep) and the joins sharing a trip; with "
           "days or until, a day-by-day plan to the date; with hours a day alone, to the raid or the day the cap "
           "lands. The words count too: '6-7 h/day' is hours a day (a range at its low end), '5 days' or a date "
           "a horizon. Kept for how_did_my_plan_go.",
           S({"char": CHAR, "alt": C.ALT, "hours": {"type": "number", "minimum": 0.5, "maximum": 8,
                                 "description": "How long the first session is, in hours (the route's detail)."},
              "days": {"type": "integer", "minimum": 1,
                       "description": "Plan this many days, day by day (coach.horizon)."},
              "until": {"type": "string", "format": "date", "maxLength": 10,
                        "description": "Plan day by day to this date, YYYY-MM-DD (coach.horizon)."},
              "hours_per_day": {"type": "number", "exclusiveMinimum": 0, "maximum": 24,
                                "description": "The hours a day the player says they play (default: their last "
                                               "7 days)."},
              "constraints": {"type": "string", "maxLength": 300,
                              "description": "Limits in plain words: 'no dungeons', 'only 2h', 'level tailoring', "
                                             "'6-7 h/day', 'the next 5 days'."},
              "context": CONTEXT}), t_plan_session, writes="replaces", footnotes=True),
    C.Tool("check_plan", "Check a plan write-up",
           "Checks a write-up of the latest plan: lists every number in the text that none of the plan's facts, "
           "priced options or coach holds, and every sentence that breaks the player's own constraints from "
           "plan_session (an activity ruled out, more time than given). A number another tool gave goes in "
           "`other`; dates and links aren't checked. Call it before showing a plan you wrote.",
           S({"char": CHAR, "text": {"type": "string", "maxLength": 12000,
                                "description": "Your write-up of the latest plan."},
              "other": {"type": "array", "maxItems": 40, "description":
                        "Numbers in the text that another tool's answer gave, as written: accepted, and listed back.",
                        "items": {"type": "object", "required": ["value", "tool"], "properties": {
                            "value": {"type": "string", "maxLength": 40},
                            "tool": {"type": "string", "maxLength": 40, "description": "The tool that gave it."}}}}},
             ("text",)), t_check_plan),
    C.Tool("how_did_my_plan_go", "Plan vs actual",
           "The latest plan against what happened: each checkpoint's planned and actual online time, the end "
           "level, and the calibration it feeds into the next plans. Dungeon forecast errors compare whole trips "
           "by modeled or personal-run basis. xp_order counts observed pairs that kept or reversed their predicted "
           "XP/hour order.", S({"char": CHAR}), t_how_did_my_plan_go),
    C.Tool("price_options", "Price options for tonight",
           "Prices up to 4 options for the next N hours: each a list of parts (route, dungeon by legs, other) "
           "run in order. Per part and option: seconds, XP and level, each {v, t, b} with b a key of `bases`; "
           "fits, left_s, the route's XP over the same seconds (vs_default), and cant_price. No options: the "
           "route (o0) and the best dungeon trip. Stores nothing.",
           S({"char": CHAR, "hours": {"type": "number", "minimum": 0.5, "maximum": 8,
                                 "description": "The time budget, in hours."},
              "options": {"type": "array", "maxItems": 4, "description": "Options to price; o0, the route, is "
                          "always priced first.", "items": {"type": "object", "properties": {
                              "label": {"type": "string", "maxLength": 80},
                              "parts": {"type": "array", "maxItems": 6, "items": PART}}}},
              "wish": {"type": "string", "maxLength": 300,
                       "description": "The player's words for tonight, echoed back unread."}}, ("hours",)),
           t_price_options),
    C.Tool("next_step", "Next 45 minutes",
           "The first 45 minutes of a plan: the block(s), why, a town stop if it falls there, the two quests "
           "most worth dropping.", S({"char": CHAR, "alt": C.ALT}), t_next_step),
    C.Tool("mount_goal", "Mount progress",
           "Each riding tier from the knowledge base: gold needed, gold now, net gold per hour over recent "
           "sessions and all-time (`rates`, each with spent, income and the unexplained part), three ETAs in "
           "played hours (recent, all-time, income alone) and in levels, `purse_fell`, whether the "
           "character is behind, priced gold options, and `holdings`: what the bags and bank would sell for now "
           "(auction house or vendor prices, top items). For 'what can I sell for my mount'.",
           S({"char": CHAR, "alt": C.ALT}), t_mount_goal),
    C.Tool("whats_new", "New this week",
           "The play analysis' findings new in the last days, those that held again on newer play, those "
           "dropped, and the nudges. `age`: how old the analysis is, as in play_analysis.",
           S({"char": CHAR, "days": {"type": "integer", "minimum": 1, "maximum": 30,
                                         "description": "How many days back."}}), t_whats_new),
    C.Tool("kb_search", "Search the knowledge base",
           "Full-text search of the knowledge base (Forever client tables, Polestar's data and guides, the "
           "research catalogue, static rules). Every result has its source: url, source_type, date, confidence "
           "and scope (forever or classic_fallback); a sourced statement or rule also its `label` from its "
           "sources together ('official', '3 guides agree', 'disputed: ...'), `agree`, `sources` with their "
           "quotes, and `now` when its truth changes on a day. Statements, rules and guides rank above item, "
           "NPC and quest rows; rows with every word come first.",
           S({"query": {"type": "string", "maxLength": 200, "description": "Words to search for."},
              "kind": {"type": "string", "maxLength": 20,
                       "description": "One kind of document (recipe for reagents and skill thresholds, vendor for "
                                      "Favor offers, spell, item, quest, npc, zone, talent, note...)."},
              "scope": {"type": "string", "enum": ["forever", "classic_fallback"],
                        "description": "Only Forever's own sources, or only the Classic ones used where Forever "
                                       "has none."},
              "full": {"type": "boolean",
                       "description": "Each result also carries its document's text (`body`, as kb_get serves "
                                      "it): a rule check is one call, no kb_get after."},
              "limit": C.lim(8, 25), "offset": C.OFFSET,
              "char": {**CHAR, "description": "During an analysis run: the character, so the call counts in its "
                                              "coverage."}},
             ("query",)), t_kb_search, writes="counts"),
    C.Tool("kb_rule", "A static game rule",
           "One static rule the code uses (e.g. riding.apprentice, rested.accrual), with its value as of today "
           "(a dated rule says its next change: 'raids open 9 Dec 2026, in 3 days'), its `label` from its sources "
           "together, `agree`, `sources` with their quotes, `disagree` and `outranked`, and last_verified; "
           "another lane's version is resolved by source authority (client tables, official, datamined, guide, "
           "community, commercial): the higher one is served, a lower one that says otherwise is under "
           "`outranked` with its quote and `says`, one of the same authority under `conflicts`. An unknown name "
           "gets the `nearest` names and the known ones.",
           S({"name": {"type": "string", "maxLength": 80,
                       "description": "The rule's name, e.g. riding.apprentice. Unknown: the answer lists the "
                                      "nearest names."}}), t_kb_rule),
    C.Tool("rules_in_force", "Balance changes in force",
           "Every balance change Blizzard published for Forever (patch notes, hotfixes): date, who it affects "
           "(classes, specs, levels, PvE or PvP), the mechanic, old and new value, the effect and its source. "
           "Changes announced for a later day come apart as `coming`, with their day in words. For the character "
           "(by default, or its own class asked): the changes naming a talent of its build or a spell its class "
           "has by its level come first, `yours`, each with what it asks (`do`). For the character by default; "
           "`class`, `spec`, `level`, `mode`, `mechanic` narrow it. Advice "
           "answers carry the short form as `rules_in_force`.",
           S({"char": CHAR, "class": {"type": "string", "maxLength": 20, "description": "Another class's changes."},
              "spec": {"type": "string", "maxLength": 30, "description": "A talent tree, e.g. Retribution."},
              "level": {"type": "integer", "minimum": 1, "maximum": 60,
                        "description": "Only the changes that reach this level (default the character's)."},
              "mode": {"type": "string", "enum": ["pve", "pvp"], "description": "Only this mode's (default both)."},
              "mechanic": {"type": "string", "maxLength": 20,
                           "description": "One mechanic: health, healing, mana, damage, honor..."}}),
           t_rules_in_force, footnotes=False),
    C.Tool("kb_topics", "What the knowledge base covers",
           "The research catalogue by lane (game rules, dungeons, levelling, economy and professions, PvP, raids): "
           "statements, rules, contradictions and open questions, each lane as of the day it was checked. With a "
           "lane: its documents, its contradictions with their sources, its open questions.",
           S({"lane": {"type": "string", "maxLength": 40,
                       "description": "A research lane's name (without it: the list of lanes), e.g. dungeons."},
              "limit": C.lim(15, 50)}), t_kb_topics),
)
