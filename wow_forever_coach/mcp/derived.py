"""Derived numbers in a plan's write-up, recomputed (docs/design/coaching.md,
section 4, decision 3).

"Never compute a new number" kept the model from joining two tools' numbers
("53g a cooldown x 2 by 15 Dec = 106g"). The rule is now: a derived number
shows its formula, and check_plan recomputes it. Each entry of check_plan's
`derived` is {value, formula, constants?}: every operand of the formula must
be a number the plan's facts or priced options hold, one declared in `other`,
one of the entry's `constants` (with why), or a unit conversion (UNITS). The
formula is evaluated here (+ - * / and brackets, nothing else); a value its
formula doesn't give, to the stated precision, is a problem, and the number
stays refused in the text. A value that recomputes is accepted in the text
like a fact's.

This wraps plantools.t_check_plan and keeps wow_forever_coach.plan.write unchanged:
the accepted numbers reach its text check as declared ones and are listed
back under `derived`, not under `declared`.
"""

from __future__ import annotations

import ast
import copy
import operator
import re
from dataclasses import replace

import wow_forever_coach.mcp.common as C
import wow_forever_coach.mcp.reads as R
from wow_forever_coach.plan import store

SELF = "check_plan"
# Unit conversions an operand may use without a source: minutes and seconds
# in an hour, percent, hours a day, days a week, copper in a gold.
UNITS = frozenset({60.0, 100.0, 3600.0, 24.0, 7.0, 10000.0})
NUM = re.compile(r"\d+(?:[.,]\d+)*")
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}

DESCRIPTION = (" A number you computed from tools' numbers goes in `derived` with its formula ('53 * 2'); "
               "every operand is a fact's, an `other` one, one of its `constants` (with why) or a unit "
               "conversion (60, 100, 3600, 24, 7, 10000). It is recomputed: a value its formula doesn't give "
               "is a problem.")
SCHEMA = {"type": "array", "maxItems": 40, "description":
          "Numbers in the text you derived from tools' numbers: the value as written and its formula. Recomputed.",
          "items": {"type": "object", "required": ["value", "formula"], "properties": {
              "value": {"type": "string", "maxLength": 40},
              "formula": {"type": "string", "maxLength": 200,
                          "description": "Arithmetic on the operands: + - * / and brackets ('(53 - 3) * 2')."},
              "constants": {"type": "array", "maxItems": 10, "description":
                            "Operands no tool gave (a count of runs, of cooldowns by a date), each with why.",
                            "items": {"type": "object", "required": ["value", "why"], "properties": {
                                "value": {"type": "string", "maxLength": 20},
                                "why": {"type": "string", "maxLength": 120}}}}}}}


def number(s: str) -> float | None:
    """A number as the tools and people write it: 1,234 and 1234 are one,
    4,5 is 4.5."""
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def numbers_in(text: str) -> set[float]:
    """Every number written in a value: '2h 47m' holds 2 and 47, '1:30' 1 and 30."""
    out = set()
    for m in NUM.finditer(str(text)):
        for part in [m.group(0), *m.group(0).split(":")]:
            n = number(part)
            if n is not None:
                out.add(n)
    return out


def _expr(formula: str) -> tuple[str, list[float]]:
    """The formula as Python arithmetic, units and words dropped, and its operands."""
    f = formula.lower().replace("×", "*").replace("÷", "/").replace("−", "-")
    f = re.sub(r"(?<=[\d)\s])x(?=[\s\d(])", "*", f)
    f = re.sub(r"[^\d.,:+\-*/() ]", " ", f)
    operands: list[float] = []

    def sub(m: re.Match) -> str:
        n = number(m.group(0))
        if n is None:
            raise ValueError(f"'{m.group(0)}' is no number")
        operands.append(n)
        return repr(n)
    return NUM.sub(sub, f), operands


def evaluate(formula: str) -> tuple[float, list[float]]:
    """The formula's value and its operands. ValueError: not arithmetic."""
    src, operands = _expr(formula)
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise ValueError("not arithmetic on numbers (+ - * / and brackets)") from e

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        raise ValueError("not arithmetic on numbers (+ - * / and brackets)")
    try:
        return float(ev(tree)), operands
    except ZeroDivisionError as e:
        raise ValueError("divides by zero") from e


def fmt(n: float) -> str:
    """A number as written, without an exponent: 59451392, 4.1667."""
    return f"{round(n, 4):f}".rstrip("0").rstrip(".")


def _close(stated: str, got: float) -> bool:
    """The recomputed value, rounded as the stated one is written."""
    m = NUM.search(stated)
    want = number(m.group(0)) if m else None
    if want is None:
        return False
    if stated.lstrip().startswith("-"):
        want = -want
    decimals = len(re.split(r"[.,]", m.group(0))[-1]) if re.search(r"[.,]\d{1,2}$", m.group(0)) else 0
    return abs(got - want) <= 0.5 * 10 ** -decimals + 1e-9


def check(derived: list, held: set[float]) -> tuple[list[dict], list[str]]:
    """Each derived entry recomputed against the numbers the plan holds:
    the entries with `ok` and `recomputed`, and the problems."""
    rows, problems = [], []
    for d in derived or []:
        if not isinstance(d, dict):
            continue
        value, formula = str(d.get("value") or "").strip(), str(d.get("formula") or "").strip()
        consts = [c for c in d.get("constants") or [] if isinstance(c, dict) and str(c.get("why") or "").strip()]
        own = set().union(*(numbers_in(c.get("value") or "") for c in consts)) if consts else set()
        row = {"value": value, "formula": formula, **({"constants": consts} if consts else {})}
        try:
            got, operands = evaluate(formula)
        except ValueError as e:
            rows.append({**row, "ok": False})
            problems.append(f"derived {value} = {formula}: {e}")
            continue
        row["recomputed"] = round(got, 4)
        loose = sorted({o for o in operands if o not in held and o not in own and o not in UNITS})
        bad = []
        if loose:
            bad.append("operands no tool gave: " + ", ".join(fmt(o) for o in loose)
                       + " (cite the fact, declare it in other, or add it to constants with why)")
        if not _close(value, got):
            bad.append(f"the formula gives {fmt(got)}, not {value}")
        rows.append({**row, "ok": not bad})
        problems += [f"derived {value} = {formula}: {b}" for b in bad]
    return rows, problems


def held_numbers(ctx: C.Ctx, args: dict) -> set[float]:
    """The numbers the latest plan's facts and priced options hold, and the
    ones declared in `other`."""
    from . import plantools

    char = R.resolve_char(ctx, args).replace(" ", "-")
    p = store.latest(plantools._env(ctx), char) or {}
    values = [*(p.get("facts") or {}).values(), *(p.get("option_facts") or {}).values()]
    values += [o.get("value") for o in args.get("other") or [] if isinstance(o, dict)]
    return set().union(set(), *(numbers_in(v) for v in values if v is not None))


def wrap(fn):
    """check_plan with `derived`: recompute each, let the ones that hold
    (and their constants) through the text check, report them apart."""
    def t_check_plan(ctx: C.Ctx, args: dict) -> dict:
        derived = args.get("derived") if isinstance(args.get("derived"), list) else []
        if not derived:
            return fn(ctx, args)
        rows, problems = check(derived, held_numbers(ctx, args))
        passed = [{"value": r["value"], "tool": SELF} for r in rows if r["ok"]]
        passed += [{"value": str(c["value"]), "tool": SELF} for r in rows if r["ok"] for c in r.get("constants", [])]
        other = [o for o in (args.get("other") or []) if isinstance(o, dict)]
        out = fn(ctx, {**{k: v for k, v in args.items() if k != "derived"}, "other": other + passed})
        if "problems" not in out:  # no plan: the answer says so
            return out
        declared = [o for o in out.pop("declared", []) if o.get("tool") != SELF]
        out.pop("declared_is", None)
        if declared:
            out["declared"] = declared
            out["declared_is"] = ("numbers you said another tool gave: accepted on your word, not checked here")
        out["problems"] = out["problems"] + problems
        out["ok"] = not out["problems"]
        out["derived"] = rows
        return out
    t_check_plan.__name__ = fn.__name__
    t_check_plan.__doc__ = fn.__doc__
    return t_check_plan


def attach(tools: tuple) -> tuple:
    """The tool list with check_plan taking `derived`."""
    def one(t):
        if t.name != SELF:
            return t
        schema = copy.deepcopy(t.input_schema)
        schema.setdefault("properties", {})["derived"] = SCHEMA
        return replace(t, description=t.description + DESCRIPTION, input_schema=schema, fn=wrap(t.fn))
    return tuple(one(t) for t in tools)
