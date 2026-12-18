"""A plan over days, to a date (docs/design/coaching.md, section 3:
"Horizon"): the chosen options spread over the days at the player's hours a
day, the rest of each day levelling at the measured pace, cooldown crafts
on the days they are ready, a purchase on the first day the gold is there,
and the calendar's days marked. No cap: the horizon is the date asked.

The hours a day are the player's own last 7 days (state.pace, decision 5),
or what the player said. Every number here carries its formula
(wow_forever_coach.options.formula), so check_plan recomputes it.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from .formula import num, val


def pick(built: dict) -> list[dict]:
    """What the days carry: every join, then for each goal the option that
    serves it best and isn't in a join yet (most per hour, else the first
    priced). Dungeons stay out: they wait on a group, the days level."""
    opts = {o["id"]: o for o in built["options"]}
    taken: set[str] = set()
    out = []
    for j in built["joins"]:
        out.append({"ref": j["id"], "what": j["what"], "h": val(j["time_h"]), "members": j["members"],
                    "unknown": j.get("time_unknown") or [], "cost": val(j.get("gold_cost_copper")) or 0})
        taken |= set(j["members"])
    for g in built["goals"]:
        cands = [o for o in built["options"] if o["id"] not in taken and o["kind"] != "dungeon"
                 and any(s["goal"] == g["id"] for s in o.get("serves") or [])]
        if not cands:
            continue

        def score(o):
            day = val((o.get("gain") or {}).get("copper_per_day"))
            return -(day if isinstance(day, (int, float)) else 0)

        o = sorted(cands, key=score)[0]
        out.append(_task(o))
        taken.add(o["id"])
    for t in out:
        _attach(t, opts)
    return out


def _worth(t: dict, opts: dict) -> tuple[float, float]:
    """What a task's gold buys toward the goals, most first (a sort key): the income it adds a day per copper
    it costs (the dual spec's earners), then the skill points per copper. A task that costs nothing ranks
    by what it serves at one copper."""
    serves = [s for m in t["members"] for s in opts[m].get("serves") or []]
    def total(k):
        return sum(v for s in serves if isinstance(v := val(s.get(k)), (int, float)))

    per_day, points = total("copper_per_day"), total("points")
    cost = max(1, t["cost"] or 0)
    return -per_day / cost, -points / cost


def _task(o: dict) -> dict:
    """One option as a task: its own hours (what isn't timed apart) and its cost."""
    h, unknown = 0.0, []
    for k, v in (o.get("time") or {}).items():
        if k == "to_afford_h":
            continue
        if isinstance(val(v), (int, float)):
            h += val(v)
        else:
            unknown.append(f"{o['id']}.{k}")
    parts = {k: val(v) for k, v in (o.get("cost") or {}).items()
             if isinstance(val(v), (int, float)) and o["kind"] != "purchase"}
    # The parts said apart when there are several: a pattern's own price is not the price of the skill points
    # it waits on (exam q2 read 2 g for Pattern: Mooncloth plus 3.5 g of skill route as "5 g 50 s").
    return {"ref": o["id"], "what": o["what"], "h": round(h, 1), "members": [o["id"]], "unknown": unknown,
            "cost": sum(parts.values()), **({"cost_parts": parts} if len(parts) > 1 else {})}


def _paid(t: dict) -> dict:
    """What a placed task spends, and of what, for the day it starts."""
    if not t["cost"]:
        return {}
    return {"copper": -t["cost"], **({"of": t["cost_parts"]} if t.get("cost_parts") else {})}


def _attach(t: dict, opts: dict) -> dict:
    t["cooldowns"] = [o for o in (opts[m] for m in t["members"]) if val(o.get("cooldown_h"))
                      and isinstance((o.get("gain") or {}).get("profit_per_craft_copper"), dict)]
    t["buys"] = [opts[m] for m in t["members"] if opts[m]["kind"] == "purchase"]
    return t


def spread(built: dict, block: dict, start: date, end: date, hours_per_day: float, hours_from: str) -> dict:
    """The days from `start` to `end`, both included."""
    days = (end - start).days + 1
    pace = block.get("pace") or {}
    rate = pace.get("xp_per_hour")
    xp_left = pace.get("xp_to_cap")
    purse = (block.get("gold") or {}).get("purse_copper")
    net = (block.get("gold") or {}).get("net_per_hour_copper")
    cal = {d["date"]: [e["what"] for e in d["events"]] for d in block.get("calendar") or []}
    tasks = pick(built)
    opts = {o["id"]: o for o in built["options"]}
    purchases = [o for o in built["options"] if o["kind"] == "purchase"]
    if purchases and not any(t["buys"] for t in tasks):
        tasks.append({"ref": purchases[0]["id"], "what": purchases[0]["what"], "h": 0.0,
                      "members": [purchases[0]["id"]], "unknown": [], "cooldowns": [], "buys": purchases, "cost": 0})
    raid = next((g for g in built["goals"] if g["id"] == "raid"), None)
    free = [hours_per_day] * days
    plan: list[dict] = [{"date": (start + timedelta(days=i)).isoformat(), "do": []} for i in range(days)]
    crafts: list[tuple[int, dict]] = []  # (day, cooldown option)
    spent = 0  # what the placed tasks cost: a task waits for the day the purse (and the net income) covers it

    def afford(i: int, cost: int) -> bool:
        if not cost or not isinstance(purse, int):
            return True
        return purse + (net or 0) * hours_per_day * i - spent >= cost

    queue = sorted(tasks, key=lambda t: _worth(t, opts))
    while queue:
        t = queue.pop(0)
        if t["buys"] and t["h"] == 0:
            continue  # placed with the gold, below
        need = t["h"] or 0.0
        d = next((i for i in range(days) if free[i] > 0 and afford(i, t["cost"])), None)
        if d is None and len(t["members"]) > 1 and not afford(days - 1, t["cost"]):
            # A trip short of gold as a whole: each of its options on its own, the ones the purse covers placed
            # (the 2 g Mooncloth pattern is not held back by a 200 g skill route sharing its flight path).
            t["placed"] = f"split: together short of gold before the date ({int(t['cost'])} copper)"
            alone = [_attach(_task(opts[m]), opts) for m in t["members"]
                     if opts[m]["kind"] != "purchase" and not any(m in x["members"] for x in tasks if x is not t)]
            tasks += alone
            # Back in the queue by worth, not after everything else: the earner the trip carried is bought
            # before patterns that only add skill points spend the purse (exam q2).
            queue = sorted(queue + alone, key=lambda x: _worth(x, opts))
            continue
        if d is None:
            t["placed"] = ("no room before the date" if afford(days - 1, t["cost"]) else
                           f"short of gold before the date: it costs {int(t['cost'])} copper")
            continue
        spent += int(t["cost"] or 0)
        first = d
        while need > 0 and d < days:
            take = min(free[d], need)
            plan[d]["do"].append({"ref": t["ref"], "what": t["what"], "h": round(take, 1),
                                  **(_paid(t) if d == first else {})})
            free[d] -= take
            need -= take
            d += 1 if need > 0 else 0
        if not t["h"]:
            plan[first]["do"].append({"ref": t["ref"], "what": t["what"], "h": "unknown", "untimed": t["unknown"],
                                      **_paid(t)})
        elif t["unknown"]:
            plan[d if d < days else days - 1]["do"][-1]["untimed"] = t["unknown"]
        for o in t["cooldowns"]:
            at = min(d, days - 1) * 24.0 if not o.get("known") else _ready_h(o.get("ready"), start)
            cd = val(o["cooldown_h"])
            k = 0
            while at + k * cd < days * 24:
                crafts.append((int((at + k * cd) // 24), o))
                k += 1
    for day, o in sorted(crafts, key=lambda c: c[0]):
        plan[day]["do"].append({"ref": o["id"], "what": f"craft {o['recipe']}",
                                "copper": o["gain"]["profit_per_craft_copper"]["v"]})
    # Levelling in the hours left; the gold day by day; a purchase on the first day it is affordable.
    buy = next((t for t in tasks if t["buys"]), None)
    price = val((buy["buys"][0].get("cost") or {}).get("price_copper")) if buy else None
    gold = purse if isinstance(purse, int) else None
    bought = None
    out_days = []
    for i, p in enumerate(plan):
        lv = round(max(0.0, free[i]), 1)
        p["levelling_h"] = lv
        if rate and xp_left is not None:
            before = xp_left
            xp_left = max(0, round(xp_left - lv * rate))
            p["xp_to_cap"] = num(xp_left, "max(0, before - levelling_h * xp_per_hour)", before=before,
                                 levelling_h=lv, xp_per_hour=rate)
        if gold is not None:
            before = gold
            made = sum(x["copper"] for x in p["do"] if isinstance(x.get("copper"), (int, float)))
            after = round(gold + (net or 0) * hours_per_day + made)
            if price is not None and bought is None and after >= price:
                bought = p["date"]
                p["do"].append({"ref": buy["ref"], "what": buy["what"], "copper": -price})
                made -= price
                after -= price
            if net is not None or made:
                gold = after
                p["gold_copper"] = num(gold, "before + net_per_hour * hours + made", before=before,
                                       net_per_hour=net or 0, hours=hours_per_day, made=made)
        if p["date"] in cal:
            p["events"] = cal[p["date"]]
        out_days.append(p)
    summary: dict = {"days": days, "hours_per_day": num(hours_per_day, src=hours_from),
                     "levelling_h": num(round(sum(free), 1), "days * hours_per_day - options_h", days=days,
                                        hours_per_day=hours_per_day,
                                        options_h=round(days * hours_per_day - sum(free), 1))}
    if rate and pace.get("xp_to_cap") is not None:
        cap_day = next((p["date"] for p in out_days if val(p.get("xp_to_cap")) == 0), None)
        summary["cap_lands"] = cap_day or "after the date at this pace"
        summary["cap_lands_without_options"] = pace.get("cap_lands")
        if raid:
            summary["cap_before_raid"] = bool(cap_day and cap_day <= raid["on"])
    if price is not None:
        summary["dual_spec_bought"] = bought or "not before the date at this income"
        if raid and bought:
            summary["dual_spec_before_raid"] = bought <= raid["on"]
    return {"from": start.isoformat(), "to": end.isoformat(), "summary": summary, "days": _compress(out_days),
            "unplaced": [{"ref": t["ref"], "what": t["what"], "why": t["placed"],
                          **({"of": t["cost_parts"]} if t.get("cost_parts") else {})}
                         for t in tasks if t.get("placed")]}


def _ready_h(ready, start: date) -> float:
    """Hours from the start of the first day to a cooldown's ready time ("now": 0)."""
    from datetime import datetime

    if not ready or ready == "now":
        return 0.0
    t = datetime.fromisoformat(str(ready).replace("Z", "+00:00"))
    return max(0.0, (t.timestamp() - datetime.combine(start, datetime.min.time(), t.tzinfo).timestamp()) / 3600)


def _compress(days: list[dict]) -> list[dict]:
    """Runs of days that only level, said once: {from, to, levelling_h a day}."""
    out: list[dict] = []
    for p in days:
        plain = not p["do"] and not p.get("events")
        last = out[-1] if out else None
        if plain and last and last.get("to") is not None and last.get("levelling_h") == p["levelling_h"]:
            last["to"] = p["date"]
            for k in ("xp_to_cap", "gold_copper"):
                if k in p:
                    last[k] = p[k]
            last["n"] += 1
            continue
        if plain:
            out.append({"from": p["date"], "to": p["date"], "n": 1, "levelling_h": p["levelling_h"],
                        **{k: p[k] for k in ("xp_to_cap", "gold_copper") if k in p}})
        else:
            out.append(p)
    return out


def end_date(today: date, days: int | None, until: str | None) -> date:
    """The last day of the horizon: `until` (YYYY-MM-DD, from today on) or `days` days from today."""
    if until:
        d = date.fromisoformat(str(until)[:10])
        if d < today:
            raise ValueError(f"until {d.isoformat()} is before today ({today.isoformat()})")
        return d
    if days is None or days < 1:
        raise ValueError("days is a whole number from 1")
    return today + timedelta(days=math.ceil(days) - 1)
