"""price_options (wow_forever_coach.plan.price) on the docs demo character
(tests/degraded.py, scenario full): the default is the estimator's route,
every number has a basis, a part it can't price says so and stops nothing
else, a dungeon's legs add up to the whole trip, the player's words change
no number, the answer fits its budget, and nothing is stored."""

from __future__ import annotations

import copy
import json
import math

import pytest

from tests import degraded as D
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import estimate as E
from wow_forever_coach.plan import planner
from wow_forever_coach.plan import price as P

pytestmark = pytest.mark.usefixtures("demo_clock")

# The characters of one price_options answer, as the client gets it: the
# default answer under BUDGET, the largest call (four options of the caller's
# beside the default) under twice that: text sent to a model. Owner's
# decision, 2026-12-02. On the demo that day: 5,117 for the default, 6,500
# with two options, 8,161 with four.
BUDGET = 6000


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    vl = D.VL(D.rows_for("full", short=True))
    state = tmp_path_factory.mktemp("state")
    env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": str(state), "DEFAULT_CHAR": D.CHAR}
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"], vm_url=env["VM_URL"]), default_char=D.CHAR, env=env)
    planner._CACHE.clear()
    inp = planner.inputs(env, D.CHAR)
    yield {"inp": inp, "ctx": ctx, "state": state}
    vl.close()
    planner._CACHE.clear()


def sent(out: dict) -> int:
    """The size the client reads: the server's own JSON (wow_forever_coach.mcp.server)."""
    return len(json.dumps(out, ensure_ascii=False, separators=(",", ":")))


def numbers(v, path=""):
    """Every {v, b} in an answer, with its path; bases, coverage and the
    parts as sent are not numbers of the answer."""
    if isinstance(v, dict):
        if "v" in v and "b" in v:
            yield path, v
            return
        for k, x in v.items():
            if k not in ("bases", "coverage", "parts"):
                yield from numbers(x, f"{path}.{k}")
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from numbers(x, f"{path}[{i}]")


def bare(v, path=""):
    """Numbers outside a {v, t, b}: none but the hours asked and a part's index."""
    if isinstance(v, dict):
        if "v" in v and "b" in v:
            return
        for k, x in v.items():
            if k not in ("bases", "coverage", "parts", "hours", "part"):
                yield from bare(x, f"{path}.{k}")
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from bare(x, f"{path}[{i}]")
    elif isinstance(v, int | float) and not isinstance(v, bool):
        yield path


MIXED = [{"label": "Uldaman pickups, then the route", "parts": [
            {"do": "dungeon", "name": "Uldaman", "legs": ["pickup"]}, {"do": "route"}]},
         {"label": "cloth, then a shopping trip", "parts": [
            {"do": "other", "what": "farm cloth at the pirate camp", "minutes": 40},
            {"do": "travel", "to": "Stormwind"}, {"do": "buy", "item": 4329}, {"do": "route", "minutes": 30}]},
         {"label": "a dungeon nobody knows", "parts": [
            {"do": "dungeon", "name": "Nowhere Keep"}, {"do": "fly"}, {"do": "route", "minutes": 20}]}]


@pytest.mark.parametrize("hours", [0.75, 2, 3])
def test_the_default_is_the_estimators_route(demo, hours):
    inp = copy.deepcopy(demo["inp"])
    e = E.estimate(inp, hours)
    out = P.price(inp, hours)
    o0 = out["options"][0]
    assert o0["id"] == "o0" and o0["by"] == "server" and o0["parts"] == [{"do": "route"}]
    route = o0["priced"][0]
    assert route["s"]["v"] == e["budget_s"] == o0["total"]["s"]["v"]
    assert route["played_s"]["v"] == e["end"]["played_s"]
    assert route["xp"]["v"] == e["end"]["xp_gained"] == o0["total"]["xp"]["v"]
    assert o0["total"]["level_to"]["v"] == e["end"]["level"]
    assert out["start"]["level"]["v"] == e["start"]["level"]
    assert o0["fits"] is True and "vs_default" not in o0


def test_the_runner_up_is_the_planners_trip(demo):
    """The session is long enough for the shortest worthwhile trip that fits
    now (which one is worthwhile moves with the fixture's pace)."""
    inp = demo["inp"]
    p = E.pace(inp)
    dl = E.dungeons(inp, p, E.mounts(inp, p))
    play = 3600 * (1 - p["stops"]["share"])
    shortest = min(d["trip"]["time_s"] for d in dl if d["fits_now"] and d.get("trip") and d["priority"] == "high")
    hours = max(2, math.ceil(shortest / play * 2) / 2)
    assert hours <= 8, "no worthwhile trip fits a session"
    out = P.price(inp, hours)
    best = E.session_trips(dl, hours * play, None, False)[0]
    o1 = out["options"][1]
    assert o1["by"] == "server" and o1["parts"] == [{"do": "dungeon", "name": best["name"]}, {"do": "route"}]
    assert abs(o1["priced"][0]["s"]["v"] - best["trip"]["time_s"]) <= len(P.LEGS)  # legs rounded apart
    assert o1["vs_default"]["default_xp"]["v"] == out["options"][0]["total"]["xp"]["v"]


def test_a_trip_too_long_for_tonight_splits_at_its_pickups(demo):
    """Half an hour: no trip fits, so the best high-priority one comes as
    its pickups tonight, then the route, and the rest of it beside."""
    inp = demo["inp"]
    p = E.pace(inp)
    dl = E.dungeons(inp, p, E.mounts(inp, p))
    assert not E.session_trips(dl, 1800 * (1 - p["stops"]["share"]), None, False)
    best = next(d for d in dl if d["fits_now"] and d.get("trip") and d["priority"] == "high")
    o1 = P.price(inp, 0.5)["options"][1]
    assert o1["parts"] == [{"do": "dungeon", "name": best["name"], "legs": ["pickup"]}, {"do": "route"}]
    rest = o1["continues"]
    assert rest["parts"][0]["legs"] == [x for x in P.LEGS if x != "pickup"]
    tonight = o1["priced"][0]["s"]["v"]
    assert tonight + rest["priced"][0]["s"]["v"] == sum(v or 0 for v in best["trip"]["phases_s"].values()) + 1200


def test_every_number_has_a_basis(demo):
    out = P.price(demo["inp"], 2, MIXED, wish="level as fast as I can")
    bases = out["bases"]
    nums = list(numbers(out))
    assert len(nums) > 20
    for path, n in nums:
        assert n["b"] in bases, path
        if n["v"] is not None:
            assert isinstance(n.get("t"), str) or isinstance(n["v"], int), path
            assert bases[n["b"]]["kind"] != "unknown", path  # no 0 or any value standing in for unknown
    assert list(bare(out)) == []
    for k, b in bases.items():
        assert b["kind"] in P.KINDS, k
        if b["kind"] == "measured":
            assert b.get("n") or b.get("as_of"), k
        if b["kind"] == "unknown":
            assert b.get("why") and b.get("would_need"), k
        for sub in ("stops", "rested"):
            if sub in b:
                assert b[sub]["kind"] in P.KINDS and (b[sub]["kind"] != "measured" or b[sub].get("n")), k


def test_a_part_that_cant_be_priced_stops_nothing_else(demo):
    out = P.price(demo["inp"], 2, MIXED)
    _, pickups, shopping, nowhere = out["options"]
    assert not pickups.get("cant_price") and pickups["total"]["xp"]["v"] > 0
    # other: its time as given, its XP unknown; travel and buy: later steps.
    other, travel, buy, route = shopping["priced"]
    assert other["s"]["v"] == 40 * 60 and out["bases"][other["s"]["b"]]["kind"] == "given"
    assert other["xp"]["v"] is None and out["bases"][other["xp"]["b"]]["kind"] == "unknown"
    assert travel["do"] == "travel" and travel["s"]["v"] is None and buy["s"]["v"] is None
    assert route["xp"]["v"] > 0  # priced all the same, for its 30 minutes
    assert [c["part"] for c in shopping["cant_price"]] == [0, 1, 2]
    assert shopping["total"]["s"]["v"] is None and shopping["fits"] is None
    # An unknown dungeon names the close ones; an unknown kind lists the kinds.
    d, fly, r = nowhere["priced"]
    why = {c["part"]: c for c in nowhere["cant_price"]}
    assert d["s"]["v"] is None and why[0]["why"] == "no dungeon of that name" and "known" in why[0]
    assert why[1]["known"] == list(P.PARTS)
    assert r["xp"]["v"] > 0
    near = P.price(demo["inp"], 2, [{"label": "typo", "parts": [{"do": "dungeon", "name": "Uldamn"}]}])
    assert near["options"][1]["cant_price"][0]["known"] == ["Uldaman"]


def test_legs_add_up_to_the_whole_trip(demo):
    inp = demo["inp"]
    c = P.Ctx(inp, None)
    checked = 0
    for d in c.dl():
        g = d.get("gain")
        if not d.get("trip") or not g:
            continue
        whole = P.price(inp, 2, [{"label": "whole", "parts": [{"do": "dungeon", "name": d["name"]}]}])
        w = whole["options"][1]["priced"][0]
        legs = P.price(inp, 2, [{"label": leg, "parts": [{"do": "dungeon", "name": d["name"], "legs": [leg]}]}
                                for leg in P.LEGS[:4]])["options"][1:]
        legs += P.price(inp, 2, [{"label": leg, "parts": [{"do": "dungeon", "name": d["name"], "legs": [leg]}]}
                                 for leg in P.LEGS[4:]])["options"][1:]
        one = [o["priced"][0] for o in legs]
        assert w["s"]["v"] == sum(x["s"]["v"] for x in one), d["name"]
        # The shared estimate rounds each leg and its total apart: a second a leg at most.
        assert abs(w["s"]["v"] - g["run_s"]) <= len(P.LEGS), d["name"]
        if g["xp"] is not None:
            assert w["xp"]["v"] == sum(x.get("xp", {}).get("v") or 0 for x in one), d["name"]
            assert abs(w["xp"]["v"] - g["xp"]) <= 1, d["name"]
        else:
            assert w["xp"]["v"] is None
        checked += 1
    assert checked >= 3


def test_prerequisites_pay_on_the_pickup_leg(demo):
    """tripcost walks each prerequisite from its giver to its ender on the
    pickup leg (pickup_stops), so its XP is that leg's."""
    inp = demo["inp"]
    _, g = P.Ctx(inp, None).dungeon("Uldaman")
    pre = sum(h["xp"] or 0 for h in g["handins"] if h["prerequisite"])
    assert pre > 0
    out = P.price(inp, 2, [{"label": "p", "parts": [{"do": "dungeon", "name": "Uldaman", "legs": ["pickup"]}]}])
    assert out["options"][1]["priced"][0]["xp"]["v"] == pre


def test_the_players_words_change_no_number(demo):
    inp = demo["inp"]
    a = P.price(inp, 2, MIXED, wish="level as fast as I can")
    b = P.price(inp, 2, MIXED, wish="I want the wand, the level can wait")
    c = P.price(inp, 2, MIXED)
    assert a.pop("wish") == "level as fast as I can" and b.pop("wish")
    assert a == b == c


def test_a_second_route_part_goes_on_from_the_first(demo):
    out = P.price(demo["inp"], 2, [{"label": "split", "parts": [
        {"do": "route", "minutes": 45}, {"do": "other", "what": "dinner", "minutes": 30}, {"do": "route"}]}])
    first, _, second = out["options"][1]["priced"]
    end = int(first["what"].rsplit(" ", 1)[1])
    assert int(second["what"].split("steps ")[1].split(" ")[0]) == end + 1
    assert second["s"]["v"] == 45 * 60


def test_the_answer_fits_its_budget_and_stores_nothing(demo):
    ctx, state = demo["ctx"], demo["state"]
    plain = T.call(ctx, "price_options", {"char": D.CHAR, "hours": 2})
    four = [MIXED[1], {"label": "Razorfen Downs, then more", "parts": [
        {"do": "dungeon", "name": "Razorfen Downs"}, {"do": "other", "what": "town", "minutes": 10},
        {"do": "dungeon", "name": "Uldaman", "legs": ["pickup", "handin"]}, {"do": "route"}]}]
    three = T.call(ctx, "price_options", {"char": D.CHAR, "hours": 2, "options": four, "wish": "level fast"})
    assert len(three["options"]) == 3 and all(len(o["priced"]) == 4 for o in three["options"][1:])
    assert three["coverage"] and plain["coverage"]
    assert sent(plain) < BUDGET and sent(three) < 2 * BUDGET, (sent(plain), sent(three))
    # A dungeon part counts its hand-ins; the quest list is the dungeons tool's.
    assert "quests" not in json.dumps(three["options"][2]["priced"][0]) and three["options"][2]["priced"][0]["counts"]
    assert not list(state.rglob("*")), "price_options wrote to the state"


def test_the_largest_call_fits_twice_the_budget(demo):
    """Four options of the caller's, the most there may be, beside the default."""
    four = [MIXED[0], MIXED[1], MIXED[2], {"label": "Razorfen Downs, then more", "parts": [
        {"do": "dungeon", "name": "Razorfen Downs"}, {"do": "other", "what": "town", "minutes": 10},
        {"do": "dungeon", "name": "Uldaman", "legs": ["pickup", "handin"]}, {"do": "route"}]}]
    out = T.call(demo["ctx"], "price_options", {"char": D.CHAR, "hours": 3, "options": four})
    assert len(out["options"]) == 5
    assert sent(out) < 2 * BUDGET, sent(out)


def test_a_part_after_another_says_what_it_was_priced_from(demo):
    """Nothing models what an earlier part changes for a later one; the
    answer says so, as a fact on the part it touches: a dungeon after the
    route is priced at the level the option starts at, and a route after a
    dungeon spends the rested XP as it was before the dungeon."""
    inp = {**copy.deepcopy(demo["inp"]), "rested_xp": 20000}
    start = int(inp["level"])
    out = P.price(inp, 3, [{"parts": [{"do": "route", "minutes": 60}, {"do": "dungeon", "name": "Uldaman"}]},
                           {"parts": [{"do": "dungeon", "name": "Razorfen Downs"}, {"do": "route"}]},
                           {"parts": [{"do": "dungeon", "name": "Razorfen Downs"}]}])
    after_route, after_dungeon, alone = out["options"][-3:]
    lv = [r for r in after_route.get("risk") or [] if "priced_at_level" in r]
    assert [r["part"] for r in lv] == [1] and lv[0]["priced_at_level"]["v"] == start
    assert lv[0]["priced_at_level"]["b"] == "level.now" and out["bases"]["level.now"]["kind"] == "measured"
    rest = [r for r in after_dungeon.get("risk") or [] if "rested_before_dungeon" in r]
    assert [r["part"] for r in rest] == [1] and rest[0]["rested_before_dungeon"]["v"] > 0
    assert out["bases"][rest[0]["rested_before_dungeon"]["b"]]["kind"] == "model"
    assert not [r for r in alone.get("risk") or [] if "priced_at_level" in r or "rested_before_dungeon" in r]
    assert not [r for r in out["options"][0].get("risk") or [] if "rested_before_dungeon" in r]


def test_bad_calls_are_the_callers(demo):
    ctx = demo["ctx"]
    for args, says in (({}, "hours"), ({"hours": 2, "options": {"a": 1}}, "list"),
                       ({"hours": 2, "options": [{"parts": []}] * 5}, "at most 4"),
                       ({"hours": 2, "options": [{"parts": [{"do": "route"}] * 7}]}, "at most 6")):
        with pytest.raises(T.ToolError, match=says):
            T.call(ctx, "price_options", {"char": D.CHAR, **args})
