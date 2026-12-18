"""plan_session's coach on the fake stores (tests/mcp/fakes.py): the options
within reach, the joins and, with days or until, the plan over the days;
check_plan recomputes every derived number (docs/design/coaching.md,
decision 3). One plan made, read by every test."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.mcp import fakes
from wow_forever_coach.mcp import tools
from wow_forever_coach.mcp.store import Store
from wow_forever_coach.options import formula


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    import os

    old = os.environ.get("ANALYSIS_STATE_DIR")
    os.environ["ANALYSIS_STATE_DIR"] = str(tmp_path_factory.mktemp("plans"))
    f = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    ctx = tools.Ctx(store=Store(vl_url=f.url, vm_url=f.url))
    out = tools.call(ctx, "plan_session", {"char": fakes.CHAR, "days": 5, "hours_per_day": 2.5})
    yield ctx, out
    f.close()
    if old is None:
        os.environ.pop("ANALYSIS_STATE_DIR", None)
    else:
        os.environ["ANALYSIS_STATE_DIR"] = old


def test_the_plan_carries_goals_options_and_the_days(made):
    _ctx, out = made
    c = out["coach"]
    assert c["goals"] and c["options"]
    assert {o["kind"] for o in c["options"]} <= {"recipe", "cooldown", "reputation", "dungeon", "flight_path",
                                                 "purchase", "raid_prep"}
    for o in c["options"]:
        assert o["id"] and o["what"] and "serves" in o and isinstance(o["prereqs"], list) and o["sources"]
    h = c["horizon"]
    assert h["summary"]["days"] == 5 and formula.val(h["summary"]["hours_per_day"]) == 2.5
    assert h["summary"]["hours_per_day"]["src"] == "what the player said"
    first = date.fromisoformat(h["from"])
    assert date.fromisoformat(h["to"]) == first + timedelta(days=4)
    assert sum(d.get("n", 1) for d in h["days"]) == 5
    assert all(formula.recompute(n)["ok"] for n in formula.derived(c))


def test_check_plan_recomputes_the_plan_and_a_derived_number(made):
    ctx, out = made
    g = next(g for g in out["coach"]["goals"] if "short_copper" in g)
    short, price = formula.val(g["short_copper"]), formula.val(g["price_copper"])
    purse = price - short
    text = f"Dual spec costs {price} copper; you are {short} short, so you hold {purse}."
    got = tools.call(ctx, "check_plan", {"char": fakes.CHAR, "text": text,
                                         "derived": [{"value": str(purse), "formula": f"{price} - {short}"}]})
    assert got["ok"], got["problems"]
    assert got["derived"][0]["ok"] and got["plan_derived"]["recomputed"] > 0 and not got["plan_derived"]["wrong"]
    bad = tools.call(ctx, "check_plan", {"char": fakes.CHAR, "text": text,
                                         "derived": [{"value": str(purse + 7), "formula": f"{price} - {short}"}]})
    assert not bad["ok"] and any("derived" in p for p in bad["problems"])


def test_a_date_before_today_is_refused(made):
    ctx, out = made
    with pytest.raises(tools.ToolError):
        tools.call(ctx, "plan_session", {"char": fakes.CHAR, "until": "2000-01-01"})
