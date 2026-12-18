"""check_plan recomputes the numbers a write-up derives from tools' numbers
(docs/design/coaching.md, section 4, decision 3): a derived number shows its
formula, a right one passes the text check, a wrong one is caught. The
operands are read from the fixture plan's own facts, never pinned."""

from __future__ import annotations

import pytest

from wow_forever_coach.mcp import derived as D
from wow_forever_coach.mcp import tools
from wow_forever_coach.plan import estimate as E
from wow_forever_coach.plan import store

CHAR = "Testpriest-Fixture"


@pytest.fixture(scope="module")
def plan(tmp_path_factory, derived):
    env = {"ANALYSIS_STATE_DIR": str(tmp_path_factory.mktemp("plan"))}
    e = E.estimate(derived("plan-inputs.json.gz"), 3, "")
    assert e["supported"]
    store.save(env, CHAR, e)
    return env, e


def check_plan(env, text, **more):
    fn = next(t.fn for t in tools.TOOLS if t.name == "check_plan")
    return fn(tools.Ctx(store=None, env=env), {"char": CHAR, "text": text, **more})


def two_facts(e) -> tuple[float, float]:
    """Two whole numbers the plan's facts hold, read from this fixture."""
    held = sorted(n for n in set().union(*(D.numbers_in(v) for v in e["facts"].values())) if n == int(n) and n > 1)
    assert len(held) >= 2, held
    return held[-1], held[-2]


def free(e, *avoid) -> int:
    """A whole number no fact holds, so the text check would refuse it alone."""
    blob = " ".join(map(str, e["facts"].values()))
    return next(k for k in range(1001, 100000) if str(k) not in blob and k not in avoid)


def test_a_right_derived_number_passes_and_a_wrong_one_is_caught(plan):
    env, e = plan
    a, b = two_facts(e)
    total = int(a + b)
    a, b = int(a), int(b)
    text = f"Those two give {a} + {b} = {total} in all."
    assert not check_plan(env, text)["ok"]  # the sum alone is a number no tool gave
    good = check_plan(env, text, derived=[{"value": str(total), "formula": f"{a} + {b}"}])
    assert good["ok"], good["problems"]
    assert good["derived"][0]["ok"] and good["derived"][0]["recomputed"] == total
    assert "declared" not in good  # derived numbers are not listed as another tool's

    wrong = total + 1
    bad = check_plan(env, text.replace(str(total), str(wrong)),
                     derived=[{"value": str(wrong), "formula": f"{a} + {b}"}])
    assert not bad["ok"] and not bad["derived"][0]["ok"]
    assert any(f"gives {total}" in p for p in bad["problems"]), bad["problems"]
    assert any(str(wrong) in p and "not in the facts" in p for p in bad["problems"]), bad["problems"]


def test_an_operand_needs_a_source_a_constant_or_a_unit(plan):
    env, e = plan
    a, _ = two_facts(e)
    k = free(e, a)
    a = int(a)
    out = check_plan(env, f"{a} x {k} = {a * k}.", derived=[{"value": str(a * k), "formula": f"{a} * {k}"}])
    assert not out["ok"] and any("operands no tool gave" in p for p in out["problems"]), out
    out = check_plan(env, f"{a} x {k} = {a * k}.", derived=[{
        "value": str(a * k), "formula": f"{a} * {k}", "constants": [{"value": str(k), "why": "runs by Friday"}]}])
    assert out["ok"], out["problems"]
    # A unit conversion needs no source; a rounded value passes at its written precision.
    out = check_plan(env, f"{a} / 60 = {a / 60:.1f} a minute.", derived=[{"value": f"{a / 60:.1f}",
                                                                      "formula": f"{a} / 60"}])
    assert out["ok"], out["problems"]


def test_a_formula_that_is_not_arithmetic_is_refused():
    rows, problems = D.check([{"value": "3", "formula": "__import__('os')"}], {3.0})
    assert not rows[0]["ok"] and problems
    rows, problems = D.check([{"value": "3", "formula": "3 / 0"}], {3.0})
    assert not rows[0]["ok"] and "zero" in problems[0]
    assert D.evaluate("53g x 2 cooldowns")[0] == 106
    assert D.number("1,234") == 1234 and D.number("4,5") == 4.5
