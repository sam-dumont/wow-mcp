"""character_summary, professions, plan_session and gear for a character
with no data: an alt described by class, race, faction and level
(wowstats.alt, docs/design/coaching.md decision 6). Each answer carries the
alt's state block and the class's rules in force, as a recorded
character's does (tools.call), and says what stays unknown."""

from __future__ import annotations

import wowstats.mcp.common as C
from wowstats import alt as A
from wowstats import balance, classguide, craftdata, crafting, farm, options, prealt, profcaps, route
from wowstats.gear import advice as gearadvice
from wowstats.gear import refdata as gearrefdata
from wowstats.gear import sheets as gearsheets
from wowstats.gear import tables as geartables
from wowstats.kb import rules as kbrules
from wowstats.mcp.geartools import _gear_item
from wowstats.mcp.proftools import _mats_out, _route_out, _target, _trainers
from wowstats.money import price_text
from wowstats.options import horizon
from wowstats.plan import dungeonview as D
from wowstats.plan import estimate as E
from wowstats.plan import facts as F
from wowstats.plan import vsguide as V
from wowstats.stores import opt_num

TOOLS = frozenset({"character_summary", "professions", "plan_session", "gear", "dungeons", "next_step", "inventory",
                   "mount_goal", "class_guide"})


def answer(ctx: C.Ctx, name: str, args: dict) -> dict:
    if name == "class_guide":
        return prealt_answer(ctx, args)
    try:
        a = A.parse(args.get("alt"))
    except A.AltError as e:
        raise C.ToolError(str(e)) from None
    block = A.state(a)
    if name == "professions":
        out = professions(a, block, args, house(ctx, a.faction))
    else:
        out = TOOL_FNS[name](a, block, args)
    rules = A.rules(a)
    return {"state": block, "alt": a.who(), **out, **({"rules_in_force": rules} if rules else {}),
            "unknown": A.UNKNOWN, "say": A.ALT_SAY}


def _dungeons(level: int, side: str | None = None) -> list[dict]:
    """The dungeons Polestar lists for the level (floor to top), with their three levels; none whose way in
    stands in the other side's capital (D.enemy_city)."""
    places = route.places()
    return [{"dungeon": x["name"], "levels": V.levels(x)["text"]}
            for x in sorted(D.areas().values(), key=lambda x: (x.get("levels") or [0])[0])
            if V.fits(x, level) and not D.enemy_city(places, x, side)]


def summary(a: A.Alt, block: dict, args: dict) -> dict:
    p = block.get("pace") or {}
    return {"level": a.level, "class": a.cls, "race": a.race, "faction": a.faction,
            "start": (block.get("unlocks") or {}).get("start"),
            "hours_to_cap": {k: p[k] for k in ("hours_to_cap", "hours_to_cap_basis", "n_routes", "own_race_route_h",
                                               "basis") if k in p},
            "dungeons_now": _dungeons(a.level, a.faction)}


# ---------------------------------------------------------------- professions


def house(ctx: C.Ctx, faction: str) -> dict:
    """The account's own auction house for the alt's side: {prices (ahsource.latest), scan, why}. The scans of
    the person's houses (Views.price_rows: their characters' realms), the side's own house first, else the
    newest one that sells to it (ahsource.on_sale's pick); prices None with `why` when there is none."""
    from wowstats import ahsource
    from wowstats.stores import SourceError as ViewsSourceError

    from . import reads as R
    from .store import SourceError

    try:
        rows = R._views(ctx).price_rows()
    except (SourceError, ViewsSourceError):
        return {"prices": None, "scan": None, "why": "the account's auction house scans couldn't be read just now"}
    scan = ahsource.on_sale(rows, faction).get("scan")
    prices = ahsource.latest(rows, faction) if scan else {}
    if not prices:
        return {"prices": None, "scan": None,
                "why": f"no auction house scan on the account that sells to the {faction} side: "
                       + ahsource.notice_none()}
    return {"prices": prices, "scan": {k: scan.get(k) for k in ("ruleset", "faction", "day", "days_ago")},
            "why": None}


def professions(a: A.Alt, block: dict, args: dict, ah: dict | None = None) -> dict:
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
                                side=a.faction, prices=(ah or {}).get("prices"),
                                auction_faction=((ah or {}).get("scan") or {}).get("faction"))
            led = crafting.Ledger(who)
            rt = crafting.cheapest_route(line, start, target, who, led)
            rows = led.rows()
            learn_c, learn_unknown = crafting._learn_cost(rt["learn"])
            mats = crafting.mats_summary(rows, who)
            row.update(target=target, route=_route_out(rt), mats=_mats_out(rows),
                       gold={"mats_copper": mats["cost_copper"], "recipes_copper": learn_c,
                             "unpriced": (mats["unpriced"] + learn_unknown) or None,
                             **({"why_unpriced": unpriced_why(ah)} if mats["unpriced"] or learn_unknown else {})},
                       craft_hours=round(crafting.route_seconds(rt) / 3600, 1))
        out.append(row)
    scan = (ah or {}).get("scan")
    return {"professions": out,
            "auction_house": {"prices_known": bool(scan), **(
                {"house": f"{scan.get('ruleset') or 'unnamed ruleset'} {scan.get('faction') or 'neutral'}",
                 "newest_scan_day": scan.get("day"),
                 "note": "the account's own scans of the house that sells to the alt's side (the side's own "
                         "first); with houses on several rulesets, the newest scan's: say which"}
                if scan else {"why": (ah or {}).get("why") or "no scan read"})}}


def unpriced_why(ah: dict | None) -> str:
    """Why a material or recipe of the alt's route has no price: no scan at all, or not in the house's scans."""
    if not (ah or {}).get("prices"):
        return (ah or {}).get("why") or "no auction house scan read"
    return ("no vendor sells it and the account's scans of the house list none, or fewer than the route needs "
            "(beyond_listed); a recipe's: no price in our data")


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
    coach: dict = {**built, "dungeons_now": _dungeons(a.level, a.faction)}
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


# ---------------------------------------------------------------- dungeons


def dungeons(a: A.Alt, block: dict, args: dict) -> dict:
    """The dungeons for the alt's level and side (Polestar's list, as character_summary's dungeons_now), or the
    one asked by name; the first to open when none is open yet. No runs: nothing is recorded."""
    from .plantools import FIRST_OPENS_WHY

    asked = str(args.get("dungeon") or "").strip().lower()
    if asked:
        rows = [{"dungeon": x["name"], "levels": V.levels(x)["text"]} for x in D.areas().values()
                if asked in x["name"].lower()]
        return {"level": a.level, "dungeon": asked, "dungeons": rows,
                **({"why": f"no dungeon's name holds {asked!r}"} if not rows else {}),
                "runs": "none: a character with no data has no runs recorded"}
    now = _dungeons(a.level, a.faction)
    return {"level": a.level, "dungeons": now,
            **({} if now else {"first_opens": D.first_opens(a.level, a.faction), "why": FIRST_OPENS_WHY}),
            "runs": "none: a character with no data has no runs recorded",
            "note": "Polestar's dungeons for the level, its floor (when players usually go) to the top of its range, "
                    "with each dungeon's door, Group Finder and recommended levels (`levels`). XP, loot and time "
                    "per run need the character's own data."}


# ---------------------------------------------------------------- next_step


NEXT_H = 0.75  # the next_step tool's 45 minutes


def next_step(a: A.Alt, block: dict, args: dict) -> dict:
    """The next 45 minutes at Polestar's route pace for the side and class: the race's start guide at level 1,
    else the levelling route; the level at the end."""
    from datetime import date

    p = block.get("pace") or {}
    start = (block.get("unlocks") or {}).get("start") or {}
    day = A.levels_by_day(p, date.fromisoformat(block["as_of"]), 1, NEXT_H) if p.get("levels_h") else []
    what = (f"the {start.get('zone') or 'start zone'} start guide (Polestar)" if a.level == 1 and start.get("guide")
            else "Polestar's levelling guide for the level and side")
    return {"start_level": a.level, "estimated": True,
            "blocks": [{"when": "the first 45 minutes", "what": what,
                        **({"guide": start["guide"]} if a.level == 1 and start.get("guide") else {}),
                        "level_after": day[0]["level_at_end"] if day else None,
                        "why": ["Polestar's route pace for the side and class (state.pace), a quick player's: the "
                                "character's own pace isn't recorded"]}],
            "town_errands": [], "drop": [],
            "unknown_here": "the quests in its log and where it stands: nothing read, so no quest to drop"}


# ---------------------------------------------------------------- inventory


def inventory(a: A.Alt, block: dict, args: dict) -> dict:
    return {"items": [], "total_items": None, "counts_known": False, "bags_at": None, "bank_at": None,
            "note": A.UNKNOWN["bags"]}


# ---------------------------------------------------------------- mount_goal


class _Rules:
    """The KB's static rules as facts.mount_facts reads them (knowledge.rule)."""

    @staticmethod
    def rule(name: str):
        return kbrules.static_rule(name)


def mount_goal(a: A.Alt, block: dict, args: dict) -> dict:
    """The riding tiers from the KB (facts.mount_facts): each one's level, training and mount, the levels and
    Polestar route hours to it. The purse, the gold rate and the home city's standing are unknown: no tier is
    priced against them, and the discount says it is conditional (estimate.city_discount)."""
    m = F.mount_facts(_Rules())
    p = block.get("pace") or {}
    hours = {int(k): v for k, v in (p.get("levels_h") or {}).items()}
    tiers = []
    for t in m["tiers"]:
        need = t["training_copper"] + (0 if t.get("comes_with_mount") else (t.get("vendor_mount_copper") or 0))
        to_go = max(0, t["level"] - a.level)
        h = [hours.get(lv) for lv in range(a.level, t["level"])]
        tiers.append({"name": t["name"], "level": t["level"], "need_copper": need,
                      "need": price_text(need, "exact"), "comes_with_mount": t.get("comes_with_mount"),
                      "levels_to_go": to_go,
                      "route_hours_to_level": round(sum(h), 1) if to_go and None not in h else 0.0 if not to_go
                      else None,
                      "source": t.get("source")})
    return {"level": a.level, "gold": None, "tiers": tiers, "discount": E.city_discount(m),
            "unknown": [A.UNKNOWN["gold"], A.UNKNOWN["reputations"]] + (m.get("unknown") or []),
            "note": "need_copper is the tier's training, and its vendor mount when the training comes without one. "
                    "route_hours_to_level: Polestar's route hours from the level to the tier's (state.pace), a quick "
                    "player's. No ETA in gold: the purse and income aren't read."}


TOOL_FNS = {"character_summary": summary, "plan_session": plan, "gear": gear, "dungeons": dungeons,
            "next_step": next_step, "inventory": inventory, "mount_goal": mount_goal}


# ---------------------------------------------------------------- class_guide: a pre-alt


def _main(ctx: C.Ctx, args: dict) -> prealt.Main | None:
    """The main that funds the alt: class, race, side and level (classtools._who), gold and professions from its
    sheet (else the Recorder's newest gold), bags and bank. None when the account has no character."""
    from . import classtools
    from . import reads as R

    try:
        char = R.resolve_char(ctx, args)
    except C.ToolError:
        if args.get("char"):
            raise
        return None
    read = C.one_row(ctx.store)
    who = classtools._who(ctx, char)
    s = gearsheets.pick_sheet(gearsheets.sheet_rows(read, C.cf(char))) or {}
    money = opt_num(s.get("money_copper"))
    if money is None:  # the logout snapshot's, else the Recorder's newest
        for q in (f'feed:="wow-character" {C.cf(char)} money_copper:* | fields _time, money_copper',
                  f"{C.rec(char)} money_copper:* | fields _time, money_copper"):
            last = ctx.store.logs(f"{q} | sort by (_time desc) | limit 1", limit=1)
            money = opt_num((last or [{}])[0].get("money_copper"))
            if money is not None:
                break
    sheet = gearsheets.sheet(s) if s else None
    profs = [{"name": p.get("name"), "rank": p.get("rank")} for p in (sheet or {}).get("professions") or []
             if p.get("name")]
    lv = who.get("level")
    return prealt.Main(char, classguide.token(who.get("class")), who.get("race"), who.get("faction"),
                       int(lv) if lv else None, int(money) if money is not None else None,
                       gearsheets.newest_bags(gearsheets.held_rows(read, C.cf(char))), profs, sheet)


def _others(ctx: C.Ctx, name: str) -> list[prealt.Main]:
    """The account's other characters on the main's realm (mail reaches them), each as a Main: what they hold and
    craft, for a twink (wowstats.twink)."""
    from . import reads as R

    realm = name.rsplit("-", 1)[1] if "-" in name else None
    out = []
    for c in R.other_characters(ctx, name, note=False):
        if not realm or not c.endswith("-" + realm):
            continue
        try:
            m = _main(ctx, {"char": c})
        except C.ToolError:
            continue
        if m:
            out.append(m)
    return out


def prealt_answer(ctx: C.Ctx, args: dict) -> dict:
    """class_guide with `alt`: the pre-alt plan (wowstats.prealt) for a class not made yet, next to the main: its
    summary, or with `section` one part in full, paged by `offset`. The whole plan is built on the first ask and
    kept until the account's data changes (plan_of); each call only slices it."""
    from . import tools as T

    if args.get("section") and args["section"] not in prealt.SECTIONS:
        raise C.ToolError("section is one of " + ", ".join(prealt.SECTIONS))
    if args.get("section") == "twink" and not prealt.twink_asked(args.get("alt")):
        raise C.ToolError("section twink is the twink part: send alt.twink true")
    plan = plan_of(ctx, args)
    cap = T.KB_CHARS - T._size({T.KB_TEXT_FIELD: T.KB_TEXT_NOTE})
    if args.get("section"):
        return section_page(plan, str(args["section"]), C.offset_arg(args), cap)
    return fit_summary(prealt.summary(plan), cap)


def plan_of(ctx: C.Ctx, args: dict) -> dict:
    """The whole pre-alt plan, uncut: built on the first ask and kept until the account's data changes
    (reads._cached: an upload drops it). Shared between calls: read it, never change it."""
    from wowstats.analysis.drive import lane_rules

    from . import reads as R
    from . import tools as T

    main = _main(ctx, args)
    try:
        cls, race, faction, profs = prealt.parse(args.get("alt"), main.faction if main else None)
    except prealt.AskError as e:
        raise C.ToolError(str(e)) from None
    twink = prealt.twink_asked(args.get("alt"))
    key = (*R._store_key(ctx), "prealt", main.name if main else None, cls, race, faction, tuple(profs), twink)

    def build() -> dict:
        ah = house(ctx, faction)
        m = main or prealt.Main(None)
        body = prealt.plan(cls, race, faction, m, ah, profs, twink=twink,
                           others=_others(ctx, m.name) if twink and m.name else None)
        rules = lane_rules(balance.block(cls, None, classguide.MAX_LEVEL, ("pve", "pvp")))
        out = {T.KB_TEXT_FIELD: T.KB_TEXT_NOTE,
               "alt": {"class": cls.title(), "race": race, "faction": faction, "professions": profs or None,
                       **({"twink": True} if twink else {}),
                       "level": 1, "alt": True},
               "main": ({"char": m.name, "class": m.cls, "race": m.race, "faction": m.faction, "level": m.level,
                         "gold": price_text(m.gold_copper) if m.gold_copper is not None else None,
                         "bags_read": bool(m.held)} if main else
                        "unknown: no character on the account, so nothing to send and no gold read"),
               "auction_house": ({"house": f"{ah['scan'].get('ruleset') or 'unnamed ruleset'} "
                                           f"{ah['scan'].get('faction') or 'neutral'}",
                                  "scan_day": ah["scan"].get("day"), "days_ago": ah["scan"].get("days_ago")}
                                 if ah.get("scan") else {"unknown": ah.get("why")}),
               **body,
               **({"rules_in_force": {**rules, "how": T.RULES_SHORT_HOW, "levels": "1-60: every rule the alt "
                                      "meets on the way"}} if rules else {}),
               "unknown": {k: A.UNKNOWN[k] for k in ("pace_own", "hours_per_day", "deaths", "reputations")},
               "say": prealt.SAY}
        return out

    return R._cached(ctx, key, build, ttl=PREALT_TTL)


# What the summary never loses to the size cut (tools.fit's `never`, every list inside them too), the owner's
# review of 2026-12-20: the races and racials, every class's hours, the profession pair and runner-up, the talents,
# the route, the riding, the gold with its formula, the whole send list and the best quest or dungeon item per slot
# and bracket. The cut cut the send list's materials, the planned professions, the runner-up, the meta pair and
# every gear row before the plan became a summary with sections. The rules in force go first (their oldest days;
# the rules_in_force tool and section rules_in_force have them all), then the other short lists, each a section.
NEVER_CUT = ("alt", "main", "race", "levelling.talent_order", "speed.route_hours_by_class", "send", "gold.riding",
             "gold.when", "gold.parts_copper", "gear.by_bracket", "professions.main_has", "professions.planned",
             "professions.class_meta_pair", "professions.chosen", "route", "sections", "twink")


def fit_summary(out: dict, cap: int) -> dict:
    """The summary under `cap`: the rules in force lose their oldest days first (tools.fit cuts them last, after
    the answer's own lists), then tools.fit cuts what NEVER_CUT leaves, each cut said in `trimmed`."""
    from . import tools as T

    rules = (out.get("rules_in_force") or {}).get("rules")
    gone = 0
    while isinstance(rules, list) and len(rules) > 1 and T._size(out) > cap:
        rules.pop()
        gone += 1
    got = T.fit(out, cap, never=NEVER_CUT)
    if gone:
        t = got.setdefault("trimmed", {"cut": {}, "max_chars": cap, "note": SUMMARY_CUT_NOTE})
        t["cut"] = {"rules_in_force.rules": gone + t["cut"].get("rules_in_force.rules", 0),
                    **{k: v for k, v in t["cut"].items() if k != "rules_in_force.rules"}}
        t["note"] = SUMMARY_CUT_NOTE
    elif "trimmed" in got:
        got["trimmed"]["note"] = SUMMARY_CUT_NOTE
    return got


SUMMARY_CUT_NOTE = ("The summary was cut to stay small: what went is in its section in full (class_guide with the "
                    "same `alt` and `section`); the rules in force all come with the rules_in_force tool.")


def section_page(plan: dict, name: str, offset: int, cap: int) -> dict:
    """One section of the plan in full: its head and as many of its rows from `offset` as fit under `cap`, with
    the paging (next_offset) for the rest. Every row comes back on some page; none is cut."""
    from . import tools as T

    head, rows = prealt.section_rows(name, plan.get(name))
    base = {T.KB_TEXT_FIELD: plan.get(T.KB_TEXT_FIELD), "alt": plan.get("alt"), "section": name, name: head}
    if offset > len(rows):
        raise C.ToolError(f"offset {offset} is past the section's {len(rows)} rows")
    page: list = []
    for r in rows[offset:]:
        trial = {**base, "rows": [*page, r], **C.page_info(offset, len(page) + 1, len(rows))}
        if page and T._size(trial) > cap:
            break
        page.append(r)
    out = {**base, "rows": page, **C.page_info(offset, len(page), len(rows)),
           "rows_how": "the section's lists as rows, each saying which list (or bracket, profession) it belongs to"}
    # A head alone over the cap (none measured) is cut like any answer, its paths said in `trimmed`.
    return T.fit(out, cap, never=("rows",)) if T._size(out) > cap else out


# Kept until an upload (reads._cached drops it on the store's next write generation) or this long: the house's
# prices and the KB move on their own.
PREALT_TTL = 3600
