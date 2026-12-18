"""A derived number and its formula, recomputed (docs/design/coaching.md,
decision 3: a number derived from the tools' numbers shows its formula and
check_plan recomputes it).

A derived number is {"v": value, "f": "profit * 24 / cooldown_h", "in":
{"profit": 5300, "cooldown_h": 95}}: `f` over the names in `in`. A number
read as it is carries its `src` and no `f`. The formulas are arithmetic
only: + - * / //, parentheses, numbers, names, and min, max, ceil, floor,
round. Nothing else is evaluated.
"""

from __future__ import annotations

import ast
import math
import operator

FUNCS = {"min": min, "max": max, "ceil": math.ceil, "floor": math.floor, "round": round}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv}
MAX_LEN = 300  # a formula longer than this is no formula a reader can follow: refused


def num(v, f: str | None = None, src: str | None = None, **ins) -> dict:
    """A number: read (`src`) or derived (`f` over `ins`)."""
    out: dict = {"v": v}
    if f:
        out["f"] = f
        out["in"] = ins
    if src:
        out["src"] = src
    return out


def val(n):
    """The value of a number or of a plain value (None stays None)."""
    return n.get("v") if isinstance(n, dict) else n


def evaluate(expr: str, names: dict | None = None) -> float:
    """The value of `expr`; ValueError for anything but the arithmetic above
    or a name not in `names`."""
    expr = str(expr or "").replace("×", "*").replace("÷", "/").strip()
    if not expr or len(expr) > MAX_LEN:
        raise ValueError("a formula is 1 to 300 characters")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        raise ValueError(f"not a formula: {expr!r}") from None
    names = names or {}

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name):
            v = val(names.get(n.id))
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise ValueError(f"no number named {n.id!r}")
            return v
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, (ast.Div, ast.FloorDiv)) and b == 0:
                raise ValueError("division by zero")
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and not n.keywords:
            return FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError(f"not allowed in a formula: {ast.dump(n)[:60]}")

    return ev(tree)


def _decimals(v) -> int:
    s = repr(float(v)) if isinstance(v, float) else str(v)
    return len(s.split(".", 1)[1]) if "." in s and "e" not in s else 0


def close(stated, got: float) -> bool:
    """`got` rounds to `stated` at the decimals `stated` is written with."""
    try:
        s = float(str(stated).replace(",", ""))
    except ValueError:
        return False
    tol = 0.5 * 10 ** -_decimals(str(stated).replace(",", "")) + 1e-9
    return abs(s - got) <= tol


def recompute(n: dict) -> dict:
    """One derived number recomputed: {f, stated, got, ok}."""
    try:
        got = evaluate(n["f"], n.get("in") or {})
    except (ValueError, TypeError, OverflowError) as e:
        return {"f": n.get("f"), "stated": n.get("v"), "ok": False, "why": str(e)}
    return {"f": n["f"], "stated": n.get("v"), "got": round(got, 4), "ok": close(n.get("v"), got)}


def derived(tree) -> list[dict]:
    """Every derived number in an answer, depth first."""
    out = []
    if isinstance(tree, dict):
        if "f" in tree and "v" in tree and isinstance(tree.get("in"), dict):
            out.append(tree)
        for v in tree.values():
            out += derived(v)
    elif isinstance(tree, list):
        for v in tree:
            out += derived(v)
    return out
