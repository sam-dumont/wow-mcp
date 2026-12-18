"""The synthesis' plan section: the computed numbers a dated prescription
is written from, and the check of the prescription handed in
(docs/design/coaching.md, section 7, step 7).

Code computes, the model judges. `items` turns the character's state block
(wow_forever_coach.state) and the lanes' facts into numbered items, each with its
value, unit and where it comes from (`from`: a path in the state or a fact's
cell) or how it is derived (`formula` over other items' ids, with `inputs`):
the gold still missing for dual spec, the hours of play left before the
raids open, the days between the cap and a dated event. The model orders
them into a prescription; `check` renders each step's {item} placeholders
from the items. A number of the model's own is allowed when it shows its
formula (decision 3, docs/design/coaching.md: "derived numbers show their
formula and check_plan recomputes them"): a step's `derived` entry names it
and gives its formula over item ids and constants, the server computes it
and renders it with the formula. A number typed bare is refused, so every
number in an accepted step traces to an item or a formula over items.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from datetime import date

from wow_forever_coach.analysis import lanes, routing
from wow_forever_coach.analysis.verify import fmt

PLAN_TASK = """\
`plan_items` holds the numbers a dated plan is made of, computed by the server: each item's value, its unit and \
where it comes from (`from`) or how it is derived from other items (`formula`). When the goals ask past one \
session or name two goals (`plan.wanted`), or whenever the items show a join worth acting on (a dated event \
against the cap, a price against the purse and the gold rate, a cooldown against a gate), write \
`prescription`: the actions in the order to do them, each with `do` (what and where), `when` (a date item \
as {id}, or words such as "this session"), `amount` (how much, as {id}), `why` (the reason, naming the \
event, gate or finding it rests on) and `uses` (the item ids and finding keys it rests on). Every number is \
an item's {id} placeholder, never typed: the server fills it. A number of your own (a join: the gold gap over \
a cooldown's yield) goes in the step's `derived` as {"id": ..., "formula": "dual_spec_gap / gold_per_hour"} over \
item ids and constants, cited as {id}: the server computes it and shows the formula beside it. A bare typed \
number refuses the step. Name the join when two goals meet (the same trip, the same gold). Leave it [] when \
nothing is worth ordering."""

PRESCRIPTION = {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {
    "do": {"type": "string", "description": "what to do and where; numbers as {item} placeholders"},
    "when": {"type": "string", "description": "a date item as {id}, or words (this session, before the raids)"},
    "amount": {"type": "string", "description": "how much, as {item} placeholders; empty when none"},
    "why": {"type": "string", "description": "the reason, naming the event, gate or finding behind it"},
    "uses": {"type": "array", "items": {"type": "string"},
             "description": "the plan item ids and finding keys this step rests on"},
    "derived": {"type": "array", "maxItems": 6, "description": "numbers of your own, each a formula the server "
                "computes; cite each as {id}", "items": {"type": "object", "properties": {
                    "id": {"type": "string", "pattern": "^[a-z0-9_]+$"},
                    "formula": {"type": "string", "description": "+ - * / ( ) over item ids and constants, also "
                                "min, max, ceil, floor"}},
                    "required": ["id", "formula"], "additionalProperties": False}}},
    "required": ["do", "when", "why", "uses"], "additionalProperties": False}}

COPPER_PER_GOLD = 10_000
WEEK_H = 168


def _slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:32]


def _known(v) -> bool:
    return v is not None and not (isinstance(v, str) and v.startswith("unknown")) and not isinstance(v, dict | list)


class _Items:
    def __init__(self):
        self.rows: list[dict] = []
        self.value: dict = {}

    def add(self, iid: str, what: str, value, unit: str, src: str) -> bool:
        if not _known(value) or iid in self.value:
            return False
        self.rows.append({"id": iid, "what": what, "value": value, "unit": unit, "from": src})
        self.value[iid] = value
        return True

    def derive(self, iid: str, what: str, unit: str, formula: str, inputs: list[str], fn) -> bool:
        if iid in self.value or not all(i in self.value for i in inputs):
            return False
        try:
            value = fn(*(self.value[i] for i in inputs))
        except (ArithmeticError, TypeError, ValueError):
            return False
        if not _known(value):
            return False
        if isinstance(value, float):
            value = round(value, 1)
        self.rows.append({"id": iid, "what": what, "value": value, "unit": unit, "formula": formula,
                          "inputs": inputs})
        self.value[iid] = value
        return True


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def items(pack: dict) -> list[dict]:
    """The plan's items from a fact pack (lanes.pack): its state block and
    its facts. An item whose input is unknown is left out, never guessed."""
    st = pack.get("state") or {}
    facts = lanes.facts_of(pack)
    it = _Items()
    pace = st.get("pace") or {}
    it.add("level", "the character's level", pace.get("level"), "level", "state.pace.level")
    it.add("xp_to_cap", "XP to the level cap", pace.get("xp_to_cap"), "XP", "state.pace.xp_to_cap")
    it.add("xp_per_hour", "XP an hour of leveling (flights in), the last finished levels", pace.get("xp_per_hour"),
           "XP/hour", "state.pace.xp_per_hour")
    it.add("per_played_hour", "XP an hour of all play (professions, town, AFK in it), the same levels",
           pace.get("per_played_hour"), "XP/hour", "state.pace.per_played_hour")
    it.add("hours_per_day", "hours played a day, the last 7 days", pace.get("hours_per_day"), "hours/day",
           "state.pace.hours_per_day")
    it.add("hours_to_cap", "hours of leveling to the cap at that pace", pace.get("hours_to_cap"), "hours",
           "state.pace.hours_to_cap")
    it.add("play_hours_to_cap", "hours of play to the cap, professions and town at their recent share",
           pace.get("play_hours_to_cap"), "hours", "state.pace.play_hours_to_cap")
    if isinstance(pace.get("cap_lands"), str) and re.fullmatch(r"\d{4}-\d\d-\d\d", pace["cap_lands"]):
        it.add("cap_lands", "the day the cap lands at that pace and hours a day", pace["cap_lands"], "date",
               "state.pace.cap_lands")
    today = st.get("as_of")
    it.add("today", "the day the state is of", today, "date", "state.as_of")
    for n, day in enumerate((c for c in st.get("calendar") or [] if isinstance(c, dict)), 1):
        what = "; ".join(str(e.get("what")) for e in day.get("events") or [])[:120]
        if not it.add(f"event_{n}", what, day.get("date"), "date", f"state.calendar[{n - 1}].date"):
            continue
        it.add(f"event_{n}_in_days", f"days to event_{n}", day.get("in_days"), "days",
               f"state.calendar[{n - 1}].in_days")
        it.derive(f"hours_before_event_{n}", f"hours of play before event_{n}", "hours",
                  f"event_{n}_in_days x hours_per_day", [f"event_{n}_in_days", "hours_per_day"],
                  lambda d, h: d * h)
        it.derive(f"cap_after_event_{n}_days", f"days the cap lands after event_{n} (under 0: before)", "days",
                  f"cap_lands - event_{n}", ["cap_lands", f"event_{n}"], _days)
    gold = st.get("gold") or {}
    it.add("purse", "gold in the purse", gold.get("purse_copper"), "copper", "state.gold.purse_copper")
    it.add("gold_per_hour", "net gold an hour played, mail and auction money left out",
           gold.get("net_per_hour_copper"), "copper/hour", "state.gold.net_per_hour_copper")
    dual = (st.get("unlocks") or {}).get("dual_spec") or {}
    val = dual.get("value") if isinstance(dual.get("value"), dict) else {}
    if isinstance(val.get("cost_g"), int | float):
        it.add("dual_spec_price", "dual spec's price", val["cost_g"] * COPPER_PER_GOLD, "copper",
               f"state.unlocks.dual_spec.value.cost_g ({dual.get('rule')}, {dual.get('label') or 'unlabelled'})")
        it.add("dual_spec_level", "the level dual spec opens at", val.get("level"), "level",
               "state.unlocks.dual_spec.value.level")
        _price("dual_spec", "dual spec", it)
    for r in (facts.get("gold.riding") or {}).get("rows") or []:
        if r.get("riding_gold_gap_copper"):
            tid = f"riding_{_slug(str(r.get('tier')).removeprefix('riding.'))}"
            if it.add(f"{tid}_gap", f"gold still missing for {r.get('tier')} riding", r["riding_gold_gap_copper"],
                      "copper", f"fact gold.riding, tier {r.get('tier')}, riding_gold_gap_copper"):
                it.derive(f"{tid}_hours", "hours of play to earn it at the gold rate", "hours",
                          f"{tid}_gap / gold_per_hour", [f"{tid}_gap", "gold_per_hour"], _hours)
            break  # the next tier only: the one the gold goes to first
    tr = ((facts.get("gold.training") or {}).get("rows") or [{}])[0]
    it.add("training_cost", "class ranks trainable now, their cost", tr.get("training_cost_copper"), "copper",
           "fact gold.training, training_cost_copper")
    for p in (st.get("professions") or {}).get("professions") or []:
        pid = f"prof_{_slug(p.get('profession'))}"
        if not it.add(f"{pid}_rank", f"{p.get('profession')} skill", p.get("rank"), "skill",
                      f"state.professions[{p.get('profession')}].rank"):
            continue
        nxt = p.get("next_recipes") if isinstance(p.get("next_recipes"), dict) else {}
        if it.add(f"{pid}_next_skill", f"{p.get('profession')} skill that opens the next recipes",
                  nxt.get("skill"), "skill", f"state.professions[{p.get('profession')}].next_recipes.skill"):
            it.derive(f"{pid}_to_next", f"{p.get('profession')} points to the next recipes", "skill",
                      f"{pid}_next_skill - {pid}_rank", [f"{pid}_next_skill", f"{pid}_rank"], lambda a, b: a - b)
        for cd in p.get("cooldowns") or []:
            cid = f"cd_{_slug(cd.get('recipe'))}"
            if not it.add(f"{cid}_hours", f"{cd.get('recipe')}'s cooldown", cd.get("cooldown_h"), "hours",
                          f"state.professions[{p.get('profession')}].cooldowns[{cd.get('recipe')}].cooldown_h"):
                continue
            it.derive(f"{cid}_per_week", f"{cd.get('recipe')} crafts a week at most", "crafts",
                      f"floor({WEEK_H} / {cid}_hours)", [f"{cid}_hours"], lambda h: math.floor(WEEK_H / h))
            if isinstance(cd.get("learn_skill"), int) and it.add(
                    f"{cid}_learn_skill", f"skill {cd.get('recipe')} is learned at", cd["learn_skill"], "skill",
                    f"state.professions[{p.get('profession')}].cooldowns[{cd.get('recipe')}].learn_skill"):
                it.derive(f"{cid}_skill_gap", f"{p.get('profession')} points before {cd.get('recipe')}", "skill",
                          f"max(0, {cid}_learn_skill - {pid}_rank)", [f"{cid}_learn_skill", f"{pid}_rank"],
                          lambda a, b: max(0, a - b))
    for n, g in enumerate((g for g in (st.get("reputations") or {}).get("gates") or []
                           if isinstance(g, dict) and g.get("state") == "not met"), 1):
        it.add(f"gate_{n}_points", f"{g.get('faction')} reputation to {g.get('standing')} ({g.get('rule')})",
               g.get("points_to_go"), "points", f"state.reputations.gates[{g.get('rule')}].points_to_go")
    d = ((facts.get("deaths.summary") or {}).get("rows") or [{}])[0]
    it.add("deaths", "deaths on record", d.get("deaths"), "deaths", "fact deaths.summary, deaths")
    it.add("deaths_per_hour", "deaths an online hour", d.get("deaths_per_online_hour"), "deaths/hour",
           "fact deaths.summary, deaths_per_online_hour")
    it.add("dead_s", "time dead, death to revive", d.get("dead_s"), "seconds", "fact deaths.summary, dead_s")
    return it.rows


def _hours(gap, rate):
    if not rate or rate <= 0:
        raise ValueError("no positive rate")
    return gap / rate


def _price(key: str, name: str, it: _Items) -> None:
    it.derive(f"{key}_gap", f"gold still missing for {name}", "copper", f"max(0, {key}_price - purse)",
              [f"{key}_price", "purse"], lambda p, g: max(0, p - g))
    if it.value.get(f"{key}_gap"):
        it.derive(f"{key}_hours", "hours of play to earn the rest at the gold rate", "hours",
                  f"{key}_gap / gold_per_hour", [f"{key}_gap", "gold_per_hour"], _hours)
        it.derive(f"{key}_days", "days of play to earn the rest at the hours a day", "days",
                  f"ceil({key}_hours / hours_per_day)", [f"{key}_hours", "hours_per_day"],
                  lambda h, d: math.ceil(h / d))


def section(goals: str | None) -> dict:
    """The synthesis' plan part: the task, its answer shape and whether the
    goals ask for it (routing). The items go beside it (`plan_items`)."""
    r = routing.route(goals)
    return {"task": PLAN_TASK, "wanted": r["plan"], **({"why": r["plan_why"]} if r["plan"] else {}),
            "answer_shape": PRESCRIPTION}


# ---------------------------------------------------------------- the check

PLACE = re.compile(r"\{([a-z0-9_]+)\}")
DIGIT = re.compile(r"\d")


def _say(v, unit: str) -> str:
    if unit == "copper":
        return fmt(v, "gold")
    if unit == "seconds":
        return fmt(v, "dur")
    if unit == "date":
        return str(v)
    return fmt(v, None) + ("" if unit in ("", "level", "skill") else f" {unit}")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg}
_FUNCS = {"min": min, "max": max, "ceil": math.ceil, "floor": math.floor}


def compute(formula: str, values: dict) -> float:
    """A derived number's formula over item ids and constants: + - * / and
    min, max, ceil, floor, nothing else. ValueError on anything else or a
    name no item has."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name):
            v = values.get(n.id)
            if not isinstance(v, int | float) or isinstance(v, bool):
                raise ValueError(f"{n.id} is no numeric plan item")
            return v
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            return _FUNCS[n.func.id](*(ev(a) for a in n.args))
        raise ValueError("only + - * / ( ), min, max, ceil and floor over item ids and constants")
    try:
        return ev(ast.parse(str(formula)[:200], mode="eval"))
    except (SyntaxError, ZeroDivisionError, TypeError) as e:
        raise ValueError(f"{type(e).__name__}") from None


def check(steps, plan_items: list[dict], findings: set[str]) -> tuple[list[dict], list[str]]:
    """The prescription handed in, each step rendered from the items, or
    refused with why: a placeholder no item has, a number typed by hand, a
    `uses` naming neither an item nor a finding of the run. The steps keep
    their order: the order is the model's judgment."""
    by = {i["id"]: i for i in plan_items}
    kept, refused = [], []
    for n, s in enumerate(steps if isinstance(steps, list) else [], 1):
        if not isinstance(s, dict) or not str(s.get("do") or "").strip():
            refused.append(f"step {n}: no `do`")
            continue
        fields = {k: str(s.get(k) or "")[:300] for k in ("do", "when", "amount", "why")}
        mine, wrong = {}, None
        for d in s.get("derived") or []:
            did = str((d or {}).get("id") or "") if isinstance(d, dict) else ""
            if not re.fullmatch(r"[a-z0-9_]+", did) or did in by:
                wrong = f"derived {did or '?'}: an id of letters, digits and _ that no plan item has"
                break
            try:
                v = compute(d.get("formula"), {**{k: i["value"] for k, i in by.items()},
                                               **{k: x["value"] for k, x in mine.items()}})
            except ValueError as e:
                wrong = f"derived {did}: {e}"
                break
            mine[did] = {"value": round(v, 1) if isinstance(v, float) else v, "unit": "",
                         "formula": str(d["formula"])[:200]}
        if wrong:
            refused.append(f"step {n}: {wrong}")
            continue
        cited = [m for t in fields.values() for m in PLACE.findall(t)]
        bad = [c for c in cited if c not in by and c not in mine]
        if bad:
            refused.append(f"step {n}: no plan item {', '.join(sorted(set(bad)))}: cite an id of plan_items")
            continue
        typed = [k for k, t in fields.items() if DIGIT.search(PLACE.sub("", t))]
        if typed:
            refused.append(f"step {n}: a number typed by hand in {', '.join(typed)}: every number is a plan "
                           "item's {id} placeholder")
            continue
        uses = [str(u) for u in s.get("uses") or [] if isinstance(u, str)]
        unknown = [u for u in uses if u not in by and u not in findings]
        if unknown:
            refused.append(f"step {n}: uses {', '.join(unknown)}: neither a plan item nor a finding of this run")
            continue
        def said(m, mine=mine):
            c = m.group(1)
            if c in mine:  # a derived number shows its formula beside it
                return f"{_say(mine[c]['value'], '')} ({mine[c]['formula']})"
            # The step's own words may already name the unit ("{xp_to_cap} XP"): said once, not twice.
            unit = by[c]["unit"]
            if unit and re.match(rf"\s*{re.escape(unit)}\b", m.string[m.end():], re.IGNORECASE):
                unit = ""
            return _say(by[c]["value"], unit)
        out = {k: PLACE.sub(said, t) for k, t in fields.items()}
        out["uses"] = list(dict.fromkeys([*(c for c in cited if c not in mine), *uses]))
        out["numbers"] = {c: {k: x[k] for k in ("value", "unit", "from", "formula", "inputs") if x.get(k) != ""
                              and k in x}
                          for c in dict.fromkeys(cited) for x in [mine.get(c) or by[c]]}
        kept.append({"step": len(kept) + 1, **out})
    return kept, refused
