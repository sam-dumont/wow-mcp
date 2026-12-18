"""The professions tool: what levelling a profession costs, from our data.

Owner, 2026-11-25: an assistant asked "how much to level Tailoring from 121
to 190" found no answer in the MCP and fell back to a web guide. This tool
answers it alone: Polestar's profession guide as the route (the source of
truth), the recipes the character knows and the patterns it holds, the
materials against its bags and bank (counts), priced at Polestar's vendor
prices and the latest auction house scan of its house, the gold against its
purse and the riding goal, and the crafted gear the skill opens, craft or buy.
All of it from wow_forever_coach.crafting and the gear advice's own inputs.
"""

from __future__ import annotations

import time

import wow_forever_coach.mcp.coachtools as CO
import wow_forever_coach.mcp.common as C
import wow_forever_coach.mcp.geartools as GT
import wow_forever_coach.mcp.reads as R
from wow_forever_coach import (
    ahshared,
    ahsource,
    craftbuffs,
    craftdata,
    crafting,
    farm,
    favor,
    favorplan,
    forever,
    gathering,
    holdings,
    spending,
    state,
    travel,
)
from wow_forever_coach.analysis.semantic import MAX_IN
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear.dungeons import gear_args
from wow_forever_coach.money import price_text
from wow_forever_coach.plan.facts import card_lookup

from .store import SourceError, lq

MAX_GEAR = 8


def _profession_arg(v) -> int | None:
    if v in (None, ""):
        return None
    line = craftdata.line_of(v) or gathering.line_of(v)
    if line is None:
        raise C.ToolError("profession is one of " + ", ".join(sorted({*craftdata.NAMES.values(),
                                                                      *gathering.NAMES.values()})))
    return line


def _gathering(line: int, sheet: dict, who: craftdata.Who) -> dict:
    """A gathering line's answer (wow_forever_coach.gathering): what the skill gathers now and next, priced at the
    house,
    with the trainer ranks."""
    rank, cap = gathering.rank_of(sheet, line)
    return {**gathering.answer(line, rank, cap, who), "trainer_ranks": _trainers(line, who.side)}


def _guide_step(ctx: C.Ctx, char: str, gid: str | None) -> dict | None:
    """The character's newest step on Polestar's profession guide."""
    if not gid:
        return None
    try:
        rows = ctx.store.logs(f'{C.rec(char)} kind:=step guide:={lq(gid)} | fields _time, step '
                              f'| sort by (_time desc) | limit 1', limit=1)
    except SourceError:
        return None
    r = (rows or [None])[0]
    if not r or r.get("step") in (None, ""):
        return None
    n = int(float(r["step"]))
    g = crafting.guide(craftdata.LINES.get(gid.rsplit("/", 1)[-1].replace("-", " ")) or 0) or {}
    st = next((x for x in g.get("steps") or [] if x["n"] == n), None)
    return {"step": n, "title": (st or {}).get("title"), "at": r.get("_time")}


def _patterns_held(line: int, who: craftdata.Who) -> list[dict]:
    out = []
    for item in sorted(who.ids):
        t = (craftdata.reference().get("patterns") or {}).get(str(item))
        if not t or (craftdata.recipe(t[0]) or {}).get("p") != line:
            continue
        loc = next((k for k in ("bags", "bank") if who.minimum(k, item)), None)
        out.append({"item_id": item, "name": craftdata.name(item),
                    "teaches": (craftdata.recipe(t[0]) or {}).get("name"),
                    "spell_id": t[0], "needs_skill": t[1] or None, "learned": who.knows(line, t[0]),
                    "where": loc})
    return out


def _mats_out(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        x = {"item_id": r["item_id"], "item": r["name"], "need": r["need"], "in_bags": r["bags"],
             "in_bank": r["bank"], "to_buy": r["buy"], "to_buy_up_to": r["buy_up_to"], "unit_copper": r["unit_copper"],
             "cost_copper": r["cost_copper"], "price_from": r["price_from"]}
        if r.get("price_from") == "ah":
            x["price_seen"] = crafting.days_words(r.get("days_ago"))
        x.update({k: r[k] for k in ("ah_listed", "beyond_listed", "other_way") if k in r})
        farm = crafting.farm_source(r["name"])
        if farm:
            x["farm"] = farm
        out.append(x)
    return out


VENDOR_KEYS = ("vendor", "npc_id", "zone", "x", "y", "seen", "needs", "other_vendors")
# A pattern bought on the auction house: the scan day it was seen, whether today's scan still lists it, the units
# its newest scan listed and the thin-market words (crafting.ah_pattern).
AH_KEYS = ("seen_day", "days_ago", "on_sale_now", "listed", "thin_market")


def _route_out(rt: dict) -> dict:
    return {"guide": rt.get("guide"), "from": rt["from"], "to": rt["to"], "complete": rt["complete"],
            **({"why_incomplete": rt["why"], "stops_at": rt.get("reached")} if rt.get("why") else {}),
            **({"cooldown_days": rt["cooldown_days"]} if rt.get("cooldown_days") else {}),
            "chosen_by": rt.get("chosen_by", "guide"),
            "crafts": [{"polestar_step": s["step"], "craft": s["name"], "spell_id": s["spell"], "count": s["crafts"],
                        **({"count_expected": s["crafts_expected"]} if s.get("crafts_expected") is not None else {}),
                        "skill_from": s["from"], "skill_to": s["to"], "yellow": s["yellow"], "grey": s["grey"],
                        "known": s["known"],
                        **{k: s[k] for k in ("materials_copper", "vendor_copper", "cooldown_h", "days_at_least")
                           if k in s},
                        **({"ah_could_copper": s["ah_could_copper"], "ah_could_take": s["ah_could_take"],
                            "ah_note": f"could sell for ~{price_text(s['ah_could_copper'])} with the auction "
                                       f"house taking {s['ah_could_take']}; not in the total, see money_picks"}
                           if s.get("ah_could_copper") else {}),
                        "first_make": [{"craft": a["name"], "item_id": a["item"], "count": a["count"]}
                                       for a in s["also"]]} for s in rt["steps"]],
            "learn": [{"recipe": e.get("name"), "spell_id": e["spell"], "polestar_step": e["step"],
                       "from": ("pattern " + e["pattern"]) if e.get("pattern") else "a trainer",
                       **({"buy_at": e["kind"]} if e.get("kind") in ("vendor", "ah") else {}),
                       "pattern_held": e.get("held"), "needs_skill": e.get("skill"), "copper": e.get("copper"),
                       **{k: e[k] for k in VENDOR_KEYS if e.get(k) is not None},
                       **({"for_tool": e["for_tool"]} if e.get("for_tool") else {}),
                       **({"copper_source": e["copper_source"]} if e.get("copper_source") else {}),
                       **{k: e[k] for k in AH_KEYS + ("pays_off",) if e.get(k) is not None}}
                      for e in rt["learn"]],
            **({"runner_up": rt["runner_up"]} if rt.get("runner_up") else {}),
            "train": [{"rank": t["rank"], "cap": t["max"], "from_skill": t["from"], "polestar_step": t["step"],
                       "copper": t["copper"], **({"price_note": t["price_note"]} if t.get("price_note") else {}),
                       **({"quest": t["quest"]} if t.get("quest") else {})}
                      for t in rt["train"]],
            "tools": [{"tool": t["tool"], "for": t["for"], "from_skill": t["from_skill"], "get": t.get("name"),
                       "item_id": t.get("item_id"), "via": t["via"], "copper": t["copper"],
                       **{k: t[k] for k in ("spell", "materials_copper", "learn_copper", "why")
                          if t.get(k) is not None},
                       **({"first_make": [{"craft": craftdata.name(a["item"]), "count": a["count"]}
                                          for a in t["also"]]} if t.get("also") else {})}
                      for t in rt.get("tools") or []]}


# The ranks, their trainers and the next to train live in wow_forever_coach.trainers: the page's Professions card shows
# them too.
from wow_forever_coach.trainers import ARTISAN_RULE  # noqa: E402,F401 - tests and callers name it here
from wow_forever_coach.trainers import artisan_from_kb as _artisan_from_kb  # noqa: E402,F401
from wow_forever_coach.trainers import ranks_with_trainers as _trainers  # noqa: E402
from wow_forever_coach.trainers import train_next as _train_next  # noqa: E402


def _target(line: int, rank: int, cap: int | None, asked) -> int:
    if asked not in (None, ""):
        try:
            t = int(asked)
        except (TypeError, ValueError):
            raise C.ToolError("target is a skill number, e.g. 190") from None
        if not 1 <= t <= 300:
            raise C.ToolError("target is a skill between 1 and 300")
        return t
    if cap and cap > rank:
        return cap
    g = crafting.guide(line) or {}
    return next((b for _a, b in g.get("sections") or [] if b > rank), 300)


MAX_SKILL = 300


def _advice(g: dict, craft_until: int | None) -> dict | None:
    """The gear advice on the page's inputs (Views.gear_inputs, geardungeons.gear_args), every upgrade, once per answer
    and window: each profession's crafted gear and the Favor gear plan read the same one."""
    kept = g.setdefault("_advice", {})
    if craft_until not in kept:
        try:
            kept[craft_until] = gearadvice.advise(gearrefdata.reference(), g["sheet"], every=True, **gear_args(g),
                                                  craft_until=craft_until)
        except geartables.GearError:
            kept[craft_until] = None
    return kept[craft_until]


def _scoring(ctx: C.Ctx, char: str, g: dict) -> tuple[dict | None, dict]:
    """(the gear weights the gear advice scores with for the character in its saved mode, the worn items'
    infos): what a food's buff and an enchant are ranked by. (None, {}) without a class or level."""
    if "_scoring" not in g:
        from wow_forever_coach import gearmode

        try:
            c = gearadvice._context(gearrefdata.reference(), g["sheet"], g.get("level"), g.get("zone"), g.get("done"),
                                    None, g.get("weights"), mode=gearmode.saved(ctx.environ(), char),
                                    log=g.get("log"), route=g.get("route"), fights=g.get("fights"))
            g["_scoring"] = (c.w, dict(c.worn.infos))
        except geartables.GearError:
            g["_scoring"] = (None, {})
    return g["_scoring"]


def _at_cap(ctx: C.Ctx, char: str, g: dict, line: int, who: craftdata.Who, limit: int) -> dict:
    """At the cap (or the asked skill), what the line still gives: the recipes to learn with their buff and
    reagents, and the crafts that sell (money_picks, Blackwater beside)."""
    w, _infos = _scoring(ctx, char, g)
    out = {"to_learn": craftbuffs.to_learn(line, who, w, limit)}
    if who.prices:
        mp = crafting.money_picks(line, who.ranks[line], who)
        mp["picks"] = mp["picks"][:limit]
        _blackwater(ctx, g, who, mp["picks"])
        out["money_picks"] = mp
    return out


def _blackwater(ctx: C.Ctx, g: dict, who: craftdata.Who, picks: list[dict]) -> None:
    """Each pick's sale at Blackwater (the neutral house) beside the faction house's: its latest scan there
    and the profit a craft after Blackwater's cut and deposit. Nothing when the character's ruleset is unknown
    or no scan of the item exists there."""
    ruleset = ((g.get("market") or {}).get("scan") or {}).get("ruleset")
    if not picks or not ruleset:
        return
    own = ctx.store.events
    rows = ahshared.price_rows(own, ahshared.location(ctx.environ()), items=[p["item_id"] for p in picks])
    newest: dict[int, dict] = {}
    for r in rows:
        if r.get("faction") != ahshared.NEUTRAL or ahsource.ruleset_key(r.get("ruleset")) != ruleset:
            continue
        iid = int(float(r.get("item_id") or r.get("item_key") or 0))
        if iid and (iid not in newest or str(r.get("scan_day")) > str(newest[iid].get("scan_day"))):
            newest[iid] = r
    for p in picks:
        r = newest.get(p["item_id"])
        if not r or r.get("lo") in (None, ""):
            continue
        n = (craftdata.recipe(p["spell"]) or {}).get("n") or 1
        lo = int(float(r["lo"]))
        rate = crafting.AH_RATES["neutral"]
        proceeds = n * lo * (100 - rate["cut"]) // 100 - crafting.deposit(p["item_id"], n, house="neutral")
        p["blackwater"] = {"latest_copper": lo, "seen_day": r.get("scan_day"), "source": r.get("source"),
                           "profit_per_craft_copper": proceeds - p["materials_copper"],
                           "basis": "Blackwater's latest scan less its 15% cut and its deposit"}


def _crafted_gear(ctx: C.Ctx, char: str, g: dict, line: int, rank: int, target: int) -> list[dict]:
    """The gear the advice would have the character craft in this profession
    up to the target skill, best gain first, each with its plan."""
    # A maxed crafter's next crafts are level-60 gear (Blackfury at Blacksmithing 300): the advice's level + 3
    # window hides them, so the professions view looks to 60 (sam-dumont/wow-mcp#664).
    craft_until = 60 if (rank or 0) >= MAX_SKILL else None
    a = _advice(g, craft_until)
    if a is None:
        return []
    out, seen = [], set()
    for u in sorted(a.get("upgrades_all") or a.get("upgrades") or [], key=lambda u: -(u.get("gain") or 0)):
        src = next((s for s in u.get("sources") or [] if s["kind"] == "craft"
                    and craftdata.line_of(s.get("profession")) == line
                    and (s.get("can_make") or (s.get("skill") is not None and s["skill"] <= target))), None)
        if not src or u["item_id"] in seen:
            continue
        seen.add(u["item_id"])
        p = src.get("plan") or {}
        out.append({"item": u.get("name"), "item_id": u["item_id"], "slot": u.get("slot_name"),
                    "level": u.get("level"), "gain_points": u.get("gain"), "needs_skill": src.get("skill"),
                    "line": p.get("line") or gearsources.craft_status(src), "next_step": p.get("action"),
                    "effort": geartables.EFFORT[p["effort"]] if p.get("effort") is not None else None,
                    "craft_copper": p.get("craft_copper"), "buy_copper": p.get("buy_copper"),
                    "bind_on_pickup": p.get("bind_on_pickup"),
                    **({"wear_at_level": u.get("level")} if u.get("late") else {})})
        if (p.get("learn") or {}).get("via") == "foreverdb":
            out[-1]["via"] = "foreverdb"
        if len(out) >= MAX_GEAR:
            break
    return out


def _inventory(who: craftdata.Who) -> dict:
    states = {k: "counted" if (who.held or {}).get(k) is not None
              else "ids_only" if k in who.ids_by_place else "unobserved" for k in ("bags", "bank")}
    out = {"counts_known": states["bags"] == "counted" and states["bank"] != "ids_only",
           "bags_at": who.held_at.get("bags"), "bank_at": who.held_at.get("bank"), "containers": states}
    if not out["counts_known"]:
        out["unlock"] = "Update the shipper and upload after logging out to include stack counts."
    if states["bank"] == "unobserved":
        out["note"] = "No saved bank contents yet. Open the bank in game with Altoholic on."
    elif states["bank"] == "ids_only":
        out["note"] = "The save includes the bank's item IDs. Stack counts are unknown."
    elif (who.bank_days or 0) > crafting.BANK_OLD_DAYS:
        out["note"] = f"Bank contents last observed in the save on {str(who.held_at.get('bank'))[:10]}."
    return out


def _gold_rate(ctx: C.Ctx, char: str) -> dict | None:
    """The player's income per online hour, the rate character_summary shows as play.gold income_per_hour
    (wow_forever_coach.spending.flow: the semantic layer's gold_income_per_online_hour): the recent window when there
    is one, else all time. None without a measured rate: no purse move with online time, or under
    spending.MIN_RATE_HOURS of it (the layer's min_evidence), never a default rate."""

    m = R.metrics(ctx, char)
    if m is None:
        return None
    f = spending.flow(m.ask)
    for window in ("recent", "all_time"):
        w = f.get(window) or {}
        if w.get("income_copper_per_hour") and w["income_copper_per_hour"] > 0:
            return {"copper_per_hour": w["income_copper_per_hour"], "window": window,
                    "online_s": w.get("online_s"), "metric": "gold_income_per_online_hour"}
    return None


def _cooldowns(ctx: C.Ctx, char: str, line: int) -> list[dict]:
    """Each cooldown craft of the line and when it is ready again: the last craft recorded plus the client's
    cooldown (wow_forever_coach.state.cooldowns). [] when the layer can't be read or the line has none."""
    m = R.metrics(ctx, char)
    if m is None:
        return []
    try:
        return state.cooldowns(m.ask, line, time.time())
    except Exception:  # noqa: BLE001 - the answer stands without it; the log keeps the bug
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).exception("professions: no cooldowns for %s", char)
        return []


def _specialisation(m, line: int, who: craftdata.Who) -> dict | None:
    """The line's specialisation from the recipes known or crafted that only it learns (state.specialisation);
    None when none tells (unknown, said by its absence)."""
    known = who.known.get(line) or set()
    try:
        return state.specialisation(m.ask, line, known) if m is not None else crafting.specialisation(line, known)
    except Exception:  # noqa: BLE001 - the answer stands without it; the log keeps the bug
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).exception("professions: no specialisation for line %s", line)
        return None


def _sales(ctx: C.Ctx, char: str, who: craftdata.Who) -> None:
    """What the character sold on the auction house, by item (ForeverDB's mail ledger, optional): the evidence
    that a cooldown craft sells (crafting.sale_evidence). Left empty when the layer can't be read."""
    m = R.metrics(ctx, char)
    if m is None:
        return
    try:
        rows = m.ask(metrics=["auction_mails", "auction_qty", "auction_price_copper"], group_by=["item_id"],
                     where=[{"dimension": "auction_outcome", "op": "=", "value": "sale"}])
    except Exception:  # noqa: BLE001 - the answer stands without it; the log keeps the bug
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).exception("professions: no auction sales for %s", char)
        return
    who.sales = {int(r["item_id"]): {"sales": r.get("auction_mails") or 0, "qty": r.get("auction_qty") or 0,
                                     "copper": r.get("auction_price_copper") or 0}
                 for r in rows or [] if r.get("item_id") is not None and r.get("auction_mails")}


def _flights(ctx: C.Ctx, char: str, who: craftdata.Who) -> None:
    """The flight paths the character knows and its measured flight times, for a pattern vendor's route.
    Left unknown (None) when the character's layer can't be read: the route then says so."""
    m = R.metrics(ctx, char)
    if m is None:
        return
    try:
        who.flight_nodes = set(state.known_nodes(m.ask))
        who.flight_times = travel.measured(m.ask)
    except Exception:  # noqa: BLE001 - the answer stands without the route; the log keeps the bug
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).exception("professions: no flight paths for %s", char)
        who.flight_nodes, who.flight_times = None, {}


def _time_words(rt: dict, rate: dict | None) -> tuple[dict, str]:
    secs = crafting.route_seconds(rt)
    hours = round(secs / 3600, 1)
    out = {"craft_hours": hours}
    if rate:
        out.update(gold_per_hour_copper=round(rate["copper_per_hour"]), gold_per_hour_window=rate["window"],
                   time_copper=round(secs * rate["copper_per_hour"] / 3600))
        words = (f"; the crafts take ~{hours} h of casting, worth ~{price_text(out['time_copper'])} at "
                 f"your {price_text(out['gold_per_hour_copper'])} an hour "
                 f"({'recent' if rate['window'] == 'recent' else 'all-time'} income per online hour)")
    else:
        out["time_ignored"] = ("no measured gold per hour (not enough play recorded to know your income: a rate "
                               f"needs {spending.MIN_RATE_HOURS} h online across the purse moves): the route weighs "
                               "gold only")
        words = f"; the crafts take ~{hours} h of casting (no measured gold per hour: route by gold only)"
    if rt.get("cash_peak_copper") is not None:
        out.update({k: rt[k] for k in ("cash_first_step_copper", "cash_peak_copper", "cash_short_copper",
                                       "cash_fit") if k in rt})
        words += (f"; cash ~{price_text(rt['cash_first_step_copper'])} for the first step, "
                  f"~{price_text(rt['cash_peak_copper'])} out at most if each step's makes go to a vendor "
                  f"(materials as bought)")
        if rt.get("cash_short_copper"):
            words += f"; no route fits your purse: {price_text(rt['cash_short_copper'])} short"
        elif rt.get("cash_fit"):
            f = rt["cash_fit"]
            words += (f"; skips {', '.join(d['name'] for d in f['dropped'])} to fit your purse "
                      f"(~{price_text(f['extra_cost_copper'])} more in all)")
    return out, words


def who_for(ctx: C.Ctx, char: str) -> tuple[dict, craftdata.Who | None, dict | None]:
    """(the gear inputs, the character's craftdata.Who with its income per hour and flight paths, the rate):
    what the professions answer and the options (wow_forever_coach.options) read. Who is None with no sheet yet."""
    g = GT._gear_inputs(ctx, char)
    if g["early"]:
        return g, None, None
    who = crafting.crafter_of(g["sheet"], g["held"], g["market"], done=g.get("done"),
                              writ_turnins=g.get("writ_turnins"), level=g.get("level"))
    rate = _gold_rate(ctx, char)
    who.gold_per_hour = rate["copper_per_hour"] if rate else None
    _flights(ctx, char, who)
    _sales(ctx, char, who)
    return g, who, rate


def _chunks(ids: list[int]) -> list[list[int]]:
    """`in` filters of the layer's size (wow_forever_coach.analysis.semantic.MAX_IN values a filter)."""
    return [ids[i:i + MAX_IN] for i in range(0, len(ids), MAX_IN)]


def _own_loot(ctx: C.Ctx, char: str, lines) -> list[dict]:
    """The character's own loot of the lines' reagents, through the semantic layer (wow_forever_coach.farm.own_rows):
    per
    creature and zone, the loot windows that held each item and the kills of that creature. A source of its own
    beside the bundled ones; empty when the character's layer can't be read, and the answer stands on the rest."""
    want = sorted({int(i) for i, r in (farm.reference().get("reagents") or {}).items()
                   if set(r.get("lines") or ()) & set(lines)})
    m = R.metrics(ctx, char) if want else None
    if m is None:
        return []
    try:
        got = [r for part in _chunks(want)
               for r in m.ask(metrics=["loot_windows", "looted_items"],
                              group_by=["npc_id", "zone", "item_id", "trip_id"],
                              where=[{"dimension": "item_id", "op": "in", "value": part},
                                     {"dimension": "npc_id", "op": "is not null"}])]
        kills = [r for part in _chunks(sorted({r["npc_id"] for r in got}))
                 for r in m.ask(metrics=["kill_records"], group_by=["npc_id", "zone", "npc_level"],
                                where=[{"dimension": "npc_id", "op": "in", "value": part}])]
    except Exception:  # noqa: BLE001 - the answer stands without it; the log keeps the bug
        import logging  # noqa: PLC0415

        logging.getLogger(__name__).exception("professions: no own loot for %s", char)
        return []
    return farm.own_rows(got, kills)


def t_professions(ctx: C.Ctx, args: dict) -> dict:
    char = R.resolve_char(ctx, args)
    want = _profession_arg(args.get("profession"))
    if not craftdata.reference().get("recipes"):
        raise C.ToolError("the craft data (data/craft-reference.json) isn't installed")
    g, who, rate = who_for(ctx, char)
    g = {**g}  # this answer's own: its advice is kept on it (_advice), never on the shared inputs
    if g["early"]:
        return {**g["early"], "reference_lookup": "kb_search with kind recipe can still find the Forever "
                                                  "reagents, skill thresholds and pattern IDs."}
    if C.truthy(args.get("writs")):
        from wow_forever_coach import writs

        return {"char": char, **writs.view(who, set(g.get("log") or ()), offset=C.offset_arg(args),
                                           limit=C.limit_arg(args, 40, 150)),
                "say": WRITS_SAY}
    if want in gathering.NAMES and want not in craftdata.NAMES:
        # Herbalism, Skinning, Fishing: no crafts, so no route; what the skill gathers, its worth, the trainers.
        # `farm` too: the Codex has no loot window for gathering, the answer says where that leaves it.
        return {"char": char, "professions": [_gathering(want, g["sheet"], who)], "say": GATHER_SAY}
    items = args.get("items")
    if items not in (None, []):
        if args.get("item") not in (None, ""):
            raise C.ToolError("Use `item` or `items`, not both.")
        if not isinstance(items, list) or not all(isinstance(x, (str, int)) and not isinstance(x, bool)
                                                  for x in items):
            raise C.ToolError("items is a list of crafted item names or ids")
        return _items_answer(ctx, char, g, who, want, items, C.limit_arg(args, 100, 100))
    if C.truthy(args.get("farm")) or args.get("zone"):
        from wow_forever_coach import farm

        if not isinstance(g.get("level"), int):
            raise C.ToolError("the character's level isn't read yet: farm needs it")
        # 8 zones are ~10 KB a profession (measured 2026-12-08); 50 holds every zone of any line (36-46).
        lines = [want] if want else [ln for ln in who.ranks if ln in craftdata.NAMES]
        own = _own_loot(ctx, char, lines)
        spots = [farm.spots(ln, g["level"], args.get("zone") or None, C.offset_arg(args),
                            C.limit_arg(args, 8, 50), who.side, own)
                 for ln in lines]
        if want:
            return {"char": char, "farm": spots[0]}
        if not spots:
            raise C.ToolError("no crafting profession on the character sheet: give `profession` with farm")
        return {"char": char, "farms": spots}
    # The continent the character is on, for how far each trainer is (its last zone, the client's UiMap).
    here = forever.continent(forever.ui_map_id(g.get("zone")))
    lines = [want] if want else [ln for ln in who.ranks if ln in craftdata.NAMES and crafting.guide(ln)]
    gathered = [] if want else [_gathering(ln, g["sheet"], who) for ln in gathering.NAMES
                                if ln not in craftdata.NAMES and gathering.rank_of(g["sheet"], ln)[0] is not None]
    if not lines and gathered:
        return {"char": char, "professions": gathered, "say": GATHER_SAY}
    if not lines:
        return {"char": char, "professions": [], "why": "no crafting profession on the character sheet",
                "unlock": "Log in once with Polestar on, then log out: the sheet carries the professions."}
    item = args.get("item")
    compare = C.truthy(args.get("compare_sales"))
    preview_sales = bool(want and args.get("target") and not item and who.prices and "compare_sales" not in args)
    offset = C.offset_arg(args)
    if ("limit" in args or offset) and not (compare or item):
        raise C.ToolError("Use limit and offset with compare_sales or an item search.")
    sale_limit = C.limit_arg(args, 8, 100)
    match_limit = C.limit_arg(args, 100, 100)
    out = []
    for line in lines:
        rank, cap = who.ranks.get(line), who.caps.get(line)
        if rank is None:
            out.append({"profession": craftdata.NAMES[line], "skill": None,
                        "why": "the character doesn't have it on its sheet (or the sheet is older than the training)",
                        "reference_lookup": "Search kb_search with kind recipe for its recipe facts."})
            continue
        target = _target(line, rank, cap, args.get("target") if want else None)
        if compare:
            p = {"profession": craftdata.NAMES[line], "skill": rank, "cap": cap, "target": target,
                 "sale_comparison": _sale_comparison(line, target, who, offset, sale_limit)}
            if target <= rank or rank == cap:
                p.update(_at_cap(ctx, char, g, line, who, sale_limit))
            if item not in (None, ""):
                p["item"] = _item_plan(line, str(item), who, target, offset, match_limit)
            out.append(p)
            continue
        if target <= rank:
            out.append({"profession": craftdata.NAMES[line], "skill": rank, "cap": cap, "target": target,
                        "why": f"{craftdata.NAMES[line]} is already at {rank}: nothing to level up to {target}",
                        "patterns_held": _patterns_held(line, who),
                        "crafted_gear": _crafted_gear(ctx, char, g, line, rank, rank),
                        **_at_cap(ctx, char, g, line, who, sale_limit)})
            if (tn := _train_next(_trainers(line, who.side, g.get("level"), here), rank, cap)):
                out[-1]["train_next"] = tn
            if item not in (None, ""):
                out[-1]["item"] = _item_plan(line, str(item), who, target, offset, match_limit)
            continue
        led = crafting.Ledger(who)
        rt = crafting.cheapest_route(line, rank, target, who, led)
        rows = led.rows()
        mats = crafting.mats_summary(rows, who)
        learn_c, learn_unknown = crafting._learn_cost(rt["learn"])
        train_c = sum(t.get("copper") or 0 for t in rt["train"])
        unpriced = mats["unpriced"] + learn_unknown + [f"rank {t['rank']}" for t in rt["train"]
                                                       if t.get("copper") is None]
        total = mats["cost_copper"] + learn_c + train_c
        back = rt.get("vendor_copper")
        back_words = (f"; a vendor pays ~{price_text(back)} for what you make (net "
                      f"~{price_text(max(0, total - back))})" if back else "")
        tm, time_words = _time_words(rt, rate)
        known = who.known.get(line)
        p = {"profession": craftdata.NAMES[line], "skill": rank, "cap": cap, "target": target,
             "recipes_known": len(known) if known is not None else None,
             **({} if known is not None else {
                 "recipes_unlock": "Open the profession window once with Altoholic on, then log out."}),
             "patterns_held": _patterns_held(line, who),
             "polestar_guide_step": _guide_step(ctx, char, rt.get("guide")),
             "route": _route_out(rt), "mats": _mats_out(rows),
             "gold": {"mats_copper": mats["cost_copper"], "recipes_copper": learn_c, "training_copper": train_c,
                      "total_copper": total, "unpriced": unpriced or None, "quantities_known": mats["counts_known"],
                      **({"vendor_copper": back, "net_copper": max(0, total - back)} if back else {}), **tm,
                      "line": f"{craftdata.NAMES[line]} {rank} → {target}: {crafting.gold_words(total, who)}"
                              + back_words + time_words
                              + crafting.caveat_words(crafting.price_caveats(rt["learn"], rt["train"]))
                              + (f" (without {', '.join(unpriced[:5])}: no price in our data)" if unpriced else "")
                              + (" (upper estimate for priced supplies; saved quantities incomplete)"
                                 if not mats["counts_known"] else ""),
                      "oldest_price_days": mats["oldest_price_days"]},
             "trainer_ranks": _trainers(line, who.side, g.get("level"), here)}
        if (tn := _train_next(p["trainer_ranks"], rank, cap)):
            p["train_next"] = tn
        if who.prices:
            p["money_picks"] = crafting.money_picks(line, rank, who)
        cds = _cooldowns(ctx, char, line)
        if cds:
            p["cooldowns"] = cds
        st = rt["steps"][0] if rt["steps"] else None
        if rt["train"] and (not st or st["from"] >= rt["train"][0]["from"]):
            q = rt["train"][0].get("quest")
            p["next_step"] = (f"Do the quest {q['quest']} ({q['npc']}, level {q['needs_level']}) for "
                              f"{craftdata.NAMES[line]} {rt['train'][0]['rank']}." if q else
                              f"Train {craftdata.NAMES[line]} rank {rt['train'][0]['rank']} at a trainer.")
        elif st:
            first = st["also"][0] if st["also"] else None
            p["next_step"] = (f"Make {first['count']} {first['name']} first, then " if first else "") + \
                f"craft ~{st['crafts']} {st['name']} ({st['from']} → {st['to']})."
        if item not in (None, ""):
            p["item"] = _item_plan(line, str(item), who, target, offset, match_limit)
        if preview_sales:
            sales = _sale_comparison(line, target, who, 0, 3)
            if any(page["next_offset"] is not None for page in sales.get("pages", {}).values()):
                sales["continue_with"] = {"char": char, "profession": craftdata.NAMES[line], "target": target,
                                          "compare_sales": True, "limit": 3, "offset": 3}
            p["sale_comparison"] = sales
        p["crafted_gear"] = _crafted_gear(ctx, char, g, line, rank, target)
        out.append(p)
    m = R.metrics(ctx, char)
    held = holdings.held_value(g["held"], who, card_lookup()) if g.get("held") else None
    for p in out:
        line = craftdata.line_of(p.get("profession"))
        if line and p.get("skill") is not None and (spec := _specialisation(m, line, who)):
            p["specialisation"] = spec
        if line == craftbuffs.ENCHANTING and p.get("skill") is not None:
            # The character's own enchants: per worn slot the best by its gear weights, made or bought.
            w, infos = _scoring(ctx, char, g)
            p["own_enchants"] = craftbuffs.own_enchants(g["sheet"], infos, w, who)
        if line and p.get("skill") is not None and held and not compare:
            # What the bags and bank already hold for this line: reagents and the crafts they make, and for
            # Enchanting what the held greens and blues disenchant into (wow_forever_coach.holdings).
            p["held_inputs"] = holdings.held_inputs(line, held, who)
        if p.get("profession") == gathering.NAMES[gathering.MINING]:
            # Mining gathers before it smelts: its veins answered as Herbalism's nodes are.
            p["gathering"] = {k: v for k, v in gathering.answer(gathering.MINING, p.get("skill"), p.get("cap"),
                                                                who).items() if k in ("nodes", "scarce", "where")}
    out += gathered
    ah = _ah_state(g, who)
    return {"char": char, "money_copper": who.money, "riding_goal": who.goal,
            "auction_house": ah,
            "inventory": _inventory(who), "professions": out,
            **({"favor_buy": fb} if (fb := favor.buy_lines(who)) else {}),
            # The Favor gear plan: a buying plan, in the plain answer (not a resale comparison).
            **({"favor_plan": fp} if (fp := None if compare or preview_sales else favorplan.brief(
                (_advice(g, None) or {}).get("favor_plan"))) else {}),
            "say": (CO.FAVOR_PLAN_NOTE.strip() + " " if fp else "") + (
                    "For resale questions use sale_comparison and money_picks. The route is the cheapest by "
                    "gold less a vendor's price for what it makes (route.chosen_by cost; guide: Polestar's). "
                    "Compare the listed margins, skill chances and "
                    "learning costs. Sales are at the median daily price less the cut and the deposit, at most "
                    "ah_can_take on the auction house. Margins exclude learning costs."
                    if compare or preview_sales
                    else "favor_buy: the Merchant's Favor offers to buy first, quote each line as is, with what it "
                    "has no price for; give gold_per_favor, the crate and standing.path (the way to the camp's "
                    "standing, from 0 when it isn't recorded). "
                    "Quote each `gold.line` and `next_step` as is; list `route.crafts` in order with their "
                    "counts and `mats` with what is held and what to buy, and `route.learn` with where to buy "
                    "each recipe. route.chosen_by cost: the cheapest recipes by gold less a vendor's price for "
                    "what they make, and the crafting time at gold.gold_per_hour_copper (time_ignored: no measured "
                    "rate, gold only); guide: Polestar's route. No auction sale is counted in the route: a step's "
                    "ah_note is information. A craft count covers bad luck: the expected count plus half a "
                    "standard deviation (count_expected is the mean). Present money_picks apart, as crafts to "
                    "sell: profit per craft, crafts_per_day (what leaves the house a day, sold or expired, so at "
                    "most, with demand_from: the scan days it rests on) and gold_per_day_copper; "
                    "dropped_sparse items had no two scans a day apart; show every pick with its "
                    "cash_up_front_copper. cooldown_h: the craft's own cooldown (client data), one craft per "
                    "cooldown; a cooldown pick's demand_from says the sales seen. `cooldowns`: when each cooldown "
                    "craft is ready again. route.train with a `quest`: a rank a quest teaches; route.tools: the "
                    "tools the crafts need, in the gold; route.learn names the vendor of a vendor recipe. "
                    "A pattern with buy_at ah: say its price, its seen_day and thin_market as given (on_sale_now "
                    "false: the scan is older than today's, it may be gone). A bought recipe's `pays_off`: say its "
                    "price, break_even_crafts and the formula as given. route.runner_up: patterns the route left "
                    "out because their price beat what they save; say each with pays_off_below_copper and its "
                    "formula. "
                    "A mat's `farm`: where it drops, from the knowledge "
                    "base with its label. A trainer rank with `from_kb`: the trainer comes from the knowledge base "
                    "(its label), not the trainer table.")}


WRITS_SAY = ("Open with `model` as is, in one sentence. Then `quest_chain` first, each quest with its "
             "`rep`, `favor`, `asks` and `status` as is (You're Hired! and Special Deliveries, once each, since "
             "2026-12-08). Then the standing: `standing.rep_to_go` to "
             "`next_standing`. Each writ is a one-time quest (`rule`): `writs_done` were handed in since "
             "2026-12-08 and are gone; a writ with `may_be_again` was done before (a daily then): say it may be "
             "available again. `held_writs`: writs already in the bags or quest log, each with its turn-in, hand "
             "them in first. `cheapest_set`: the writs to buy, `order` grouped by turn-in continent and zone "
             "(`travel`); when `one_continent_set` is there, set it against the cheapest (its `extra_gold`) and "
             "let the player pick: the cheapest set may cross continents. A writ with `rep_range` has no known "
             "rank: say the range. Travel is zones and continents, never a time. `writs` lists each writ on sale "
             "with `total_copper` (writ + item, `item_via` held, ah, vendor or craft) and gold per rep.")


GATHER_SAY = ("A gathering profession (`gathering` true): `nodes.now` are the nodes the skill gathers with a "
              "chance of a skill point (colour from the knowledge base's rule, cited), each with the good it gives "
              "and its price at the house's latest scan; `nodes.next` the next ones the skill opens; Skinning: the "
              "highest creature level the skill skins (`creatures`); `scarce`: the rare extra materials; "
              "`trainer_ranks`: where to train. `where`: no zone for nodes is in our data, say so, never guess one.")


def _sale_comparison(line: int, target: int, who: craftdata.Who, offset: int, limit: int) -> dict:
    """Scan all tradeable outputs that can give a point now, including off-guide recipes."""
    groups = {"known": [], "to_learn": []}
    rank = who.ranks[line]
    # At the cap (or the asked skill) no recipe gives a point: every tradeable one is compared on its margin
    # alone, grey ones too (a maxed cook's food still sells).
    at_cap = target <= rank or rank == who.caps.get(line)
    ref = craftdata.reference()
    unverified = []
    gaps = {"missing_output_ask": 0, "missing_material_cost": 0}
    for sp, r in ref["recipes"].items():
        if r["p"] != line or not r.get("i") or r["i"] in ref["_bop"] or (r["g"] <= rank and not at_cap):
            continue
        state = crafting.recipe_state(line, int(sp), who, codex=False)
        path = state["selected"]
        if not state["known"] and not path.get("skill"):
            unverified.append({"item": r["name"], "item_id": r["i"], "spell_id": int(sp),
                               "pattern_skill": state.get("pattern_skill"), "known": state["known"]})
            continue
        if not state["known"] and path["skill"] > rank:
            continue
        quote = crafting.craft_quote(r, who, target)
        mats = quote.pop("materials")
        for sub in quote.get("make_reagents", []):
            mats.extend(sub.pop("materials"))
        quote["unpriced"] = [m["item"] for m in mats if m["total_copper"] is None]
        gaps["missing_output_ask"] += quote["ask_unit_copper"] is None
        gaps["missing_material_cost"] += (quote["materials_copper"] is None
                                          and quote.get("materials_with_subcrafts_copper") is None)
        dates = [m["seen_day"] for m in mats if m["seen_day"]]
        groups["known" if state["known"] else "to_learn"].append(
            {"item": r["name"], "item_id": r["i"], "spell_id": int(sp), "known": state["known"],
             "learning": None if state["known"] else path, "oldest_material_quote_day": min(dates, default=None),
             **quote})
    def sale_order(q):
        margins = ("margin_with_subcrafts_after_cut_copper", "margin_after_cut_copper",
                   "gross_margin_with_subcrafts_copper", "gross_margin_copper")
        margin = next((q[k] for k in margins if q.get(k) is not None), None)
        return (margin is None, not q["in_recent_scan"], -(margin or 0), q["item"], q["spell_id"])

    for rows in groups.values():
        rows.sort(key=sale_order)
    groups["unverified_access"] = sorted(unverified, key=lambda r: (r["item"] or "", r["spell_id"]))
    pages = {k: v[offset:offset + limit] for k, v in groups.items()}
    return {"basis": "Priced recent listings first, by margin using the cheaper of buying or making reagents. "
                     "A faction sale assumes Auctionator's 5% cut. "
                     "Skill-up chances use the guide's estimate. Learning costs are one-time."
                     + (" At the cap: every recipe by its margin alone, no skill-up." if at_cap else ""),
            **({"at_cap": True} if at_cap else {}),
            "client_build": ref["source"]["client_tables"]["build"],
            "sources_checked": {"learned_recipes_saved": line in who.known,
                                "acquisition": "Forever client patterns, Polestar, recorded trainer and vendor "
                                               "observations, held patterns and the selected auction house",
                                "price_gaps_in_known_and_to_learn": gaps},
            "unverified_access_note": "These recipes have skill-up potential but no verified learning path at this "
                                      "skill in the available sources. Look up an item ID for its evidence.",
            "counts": {k: len(v) for k, v in groups.items()},
            "pages": {k: C.page_info(offset, len(pages[k]), len(v)) for k, v in groups.items()}, **pages}


def _recipe_label(r: dict) -> str:
    return (forever.item_name(r["i"]) or r.get("name") or "").casefold()


def _preference(sp: str, r: dict, who: craftdata.Who) -> tuple:
    """Which of several recipes for one item name the character means (sam-dumont/wow-mcp#713: two Crimson Silk Robe
    recipes): one it knows, then one whose item the Forever client has, one of its own professions,
    one its skill reaches now, then the nearest skill."""
    line, rank = r["p"], who.ranks.get(r["p"])
    need = (crafting.recipe_state(line, int(sp), who, codex=False).get("selected") or {}).get("skill")
    return (who.knows(line, sp) is not True, forever.item_name(r["i"]) is None, rank is None,
            rank is None or need is None or need > rank, abs((need or 0) - (rank or 0)), int(sp))


def _item_plan(lines, item, who: craftdata.Who, target, offset: int, limit: int) -> dict | None:
    """One crafted item, craft or buy: by name or id among the lines' recipes (one line or several).
    Recipes for the same item name are one item: the character's own is chosen (_preference), the
    others listed in `matches`. `target`: a skill, or a function of the line for several lines."""
    lines = {lines} if isinstance(lines, int) else set(lines)
    ref = craftdata.reference().get("recipes") or {}
    query = str(item).strip().casefold()
    if not query:
        return {"why": "Give a crafted item's name or ID."}
    terms = C.item_terms(query)
    hits, exact = [], []
    for sp, r in ref.items():
        if r.get("p") not in lines or not r.get("i"):
            continue
        labels = {(r.get("name") or "").casefold(), (forever.item_name(r["i"]) or "").casefold()}
        if query == str(r["i"]) or query in labels:
            exact.append((sp, r))
            hits.append((sp, r))
        elif not query.isdecimal() and any(all(w in label for w in terms) for label in labels):
            hits.append((sp, r))
    if not hits:
        names = " or ".join(sorted(craftdata.NAMES[ln] for ln in lines)) if len(lines) < 4 else "crafting"
        return {"why": f"no {names} recipe makes {item!r} in our data"}
    choices = [{"item": forever.item_name(r["i"]) or r["name"], "item_id": r["i"], "spell_id": int(sp),
                **({"profession": craftdata.NAMES[r["p"]]} if len(lines) > 1 else {})} for sp, r in hits]
    choices.sort(key=lambda c: ((c["item"] or "").casefold(), c["item_id"], c["spell_id"]))
    page = choices[offset:offset + limit]
    matches = {"matches": page, "match_count": len(choices), **C.page_info(offset, len(page), len(choices))}
    pool = exact or hits
    resolved = None
    if len(pool) > 1:
        if len({_recipe_label(r) for _, r in pool}) > 1:
            return {"why": "Several recipes match. Narrow the name or select an item ID.", **matches}
        pool = sorted(pool, key=lambda h: _preference(h[0], h[1], who))
        resolved = ("Several recipes make this name: chosen the one the character knows, else one whose item "
                    "is in the Forever client, on its professions, its skill reaches. The others are in matches.")
    sp, r = pool[0]
    line = r["p"]
    rank = who.ranks.get(line)
    p = crafting.plan({"profession": craftdata.NAMES[line], "spell_id": int(sp)}, r["i"], who)
    if not p:
        return None
    quote = None
    if rank is not None:
        quote = crafting.craft_quote(r, who, target(line) if callable(target) else target)
        if not p["recipe"]["known"] and (p["skill"]["need"] is None or p["skill"]["need"] > rank):
            quote.update(skill_up_pct_now=None, skill_to=None, expected_crafts=None)
    return {"item": forever.item_name(r["i"]) or r.get("name"), "item_id": r["i"], "spell_id": int(sp),
            **({"profession": craftdata.NAMES[line]} if len(lines) > 1 else {}),
            **({"not_on_sheet": f"The character has no {craftdata.NAMES[line]} on its sheet: buy it or ask a "
                f"crafter."} if rank is None else {}),
            **({"resolved": resolved} if resolved else {}),
            "needs_skill": p["skill"]["need"] or None, "line": p["line"], "next_step": p["action"],
            "effort": geartables.EFFORT[p["effort"]], "recipe": p["recipe"], "craft_copper": p["craft_copper"],
            "buy": p["buy"], "last_price": p["estimate"], "complete_cost": p["complete_cost"],
            "unpriced": p["unpriced"], "bind_on_pickup": p["bind_on_pickup"],
            **({"cooldown_h": p["cooldown_h"]} if p.get("cooldown_h") else {}), "item_mats": _mats_out(p["item_mats"]),
            "quote": quote,
            "recipe_source": craftdata.reference()["source"]["client_tables"],
            **(matches if len(choices) > 1 else {})}


ITEMS_SAY = ("One row per asked item, in the order asked: craft or buy. Quote each `line` and `next_step` as is; "
             "`craft_copper` (with the skill-up and the recipe when not known) against `buy` (a listing now) or "
             "`last_price`; `item_mats` already carry the bags and bank counts and each unit price, so no "
             "inventory or prices call is needed per material. `resolved`: several recipes made the name and "
             "the character's was chosen; `matches` holds the rest. `not_on_sheet`: the character lacks that "
             "profession. A row with `why` and `matches` is a name that fits several items: show the matches.")


def _items_answer(ctx: C.Ctx, char: str, g: dict, who: craftdata.Who, want: int | None, items: list,
                  limit: int) -> dict:
    """sam-dumont/wow-mcp#713: craft or buy for several items in one call. Each item resolves among the asked
    profession,
    else every crafting profession with the character's own first (_preference)."""
    mine = [ln for ln in who.ranks if ln in craftdata.NAMES]
    lines = [want] if want else list(craftdata.NAMES)

    def target(line):
        return _target(line, who.ranks[line], who.caps.get(line), None)

    rows = []
    for asked in items:
        row = _item_plan(lines, asked, who, target, 0, limit) or {"why": f"no craft plan for {asked!r}"}
        rows.append({"asked": asked, **row})
    return {"char": char, "money_copper": who.money, "professions_on_sheet": [craftdata.NAMES[ln] for ln in mine],
            "auction_house": _ah_state(g, who), "inventory": _inventory(who), "items": rows, "say": ITEMS_SAY}


def _ah_state(g: dict, who: craftdata.Who) -> dict:
    mk = g["market"] or {}
    scan = mk.get("scan") or {}
    ah = {"prices_known": bool(who.prices), "newest_scan_day": scan.get("day"),
          "ruleset": scan.get("ruleset"), "faction": scan.get("faction")}
    if g["market"] is None:
        ah.update(state="unavailable", unlock="The market inputs could not be read. Retry prices for the item.",
                  **({"cause": g["market_error"]} if g.get("market_error") else {}))
    elif not who.prices:
        ah.update(state="no_prices", unlock=ahsource.notice_none())
    else:
        ah["state"] = "priced"
    return ah


PROF_TOOLS: tuple[C.Tool, ...] = (
    C.Tool("professions", "Professions: skill-up cost",
           "Use this first for any profession question (cost to level Tailoring, what to craft, recipes known, "
           "make or buy an item). The cheapest route to `target` (default the cap) by gold less what a vendor "
           "pays for the crafts, with the crafting time at the player's measured gold per hour and the cash it "
           "needs against the purse, Polestar's where nothing is priced: crafts with counts, the recipes to buy "
           "or train and the trainer ranks; mats against the bags and bank with vendor and auction prices; the "
           "gold against the character's gold and riding goal; held_inputs: the reagents already in the bags and "
           "bank with the crafts they make, and for Enchanting the greens and blues held with what they "
           "disenchant into; money_picks: crafts to sell on the auction "
           "house, by gold a day; the crafted gear it opens, craft or buy; favor_plan: the Merchant's Favor "
           "patterns to buy for gear, one a slot, with the crates, writs and gold to earn them; train_next: the "
           "next rank's trainer, where and how hard to reach (a dungeon, the level, another continent). "
           "A priced target route includes a resale comparison. Use compare_sales to explore all priced and "
           "unpriced alternatives, including off-guide recipes. At the cap: to_learn (recipes not known, a food's "
           "Well Fed stat, where to learn it, reagents and their drops) and money_picks with Blackwater beside. "
           "Enchanting: own_enchants, the best enchant per worn slot by the gear weights, made or bought. "
           "writs: the Craftsman's Writs for the Merchant's Favor camp's standing in one call.",
           C.schema({"char": C.CHAR, "alt": C.ALT,
                     "profession": {"type": "string", "description": "E.g. Tailoring, or a gathering one "
                                                                     "(Herbalism, Skinning, Fishing, Mining). "
                                                                     "Default: every profession the character "
                                                                     "has."},
                     "farm": {"type": "boolean", "description": "Where the reagents drop, zones with creatures "
                                                                "nearest the level first (limit: zones, default "
                                                                "8, max 50; 3 creatures a zone), each drop with "
                                                                "its source and rate: Polestar's Codex and loot "
                                                                "recordings, ForeverDB's boss loot, the "
                                                                "character's own loot. Without `profession`: every "
                                                                "crafting profession the character has, in `farms`."},
                     "writs": {"type": "boolean", "description": "The Craftsman's Writs on the character's "
                               "auction house, sorted by gold per reputation: each with the item it asks, its "
                               "profession, reputation, the writ's price, the item's cheapest cost (held, auction "
                               "or a known recipe), the total and the turn-in NPC with zone and continent; the "
                               "writs in the bags or the quest log; the reputation to the next standing and the "
                               "cheapest set for it grouped by turn-in zone, set against the cheapest on one "
                               "continent. limit/offset page the writs (default 40, max 150)."},
                     "zone": {"type": "string", "maxLength": 60,
                              "description": "With farm: only this zone's creatures, all of "
                                                                "them, `limit` a page."},
                     "compare_sales": {"type": "boolean", "description": "Rank skill-up alternatives by resale "
                                       "margin per craft, with asks, all reagent costs, skill chances and unlocks."},
                     "offset": C.OFFSET,
                     "limit": {**C.lim(8, 100), "description": "Comparison rows per group (default 8, max 100); "
                                                              "item-name matches per page (default and max 100); "
                                                              "farm zones (default 8, max 50)."},
                     "target": {"type": "integer", "minimum": 1, "maximum": 300,
                                "description": "The skill to reach (with `profession`). Default: the cap."},
                     "item": {"type": "string", "description": "A crafted item, by part of its name or its id "
                                                               "(with `profession`)."},
                     "items": {"type": "array", "maxItems": 100,
                               "items": {"type": "string"},
                               "description": "Craft or buy for several crafted items in one call, by name or "
                                              "id: one row each in `items`, with mats, held counts and prices. "
                                              "Without `profession` every crafting profession is searched, the "
                                              "character's own recipe chosen where several make one name."}}),
           t_professions),
)
