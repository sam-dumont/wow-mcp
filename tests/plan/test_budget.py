"""The session fills the hours it is given (Testpriest's inputs,
tests/plan/test_plan.py): a questing step is divisible, so the plan's
last one is taken partway and says so; a town or travel step is whole or
left out, and the time it leaves is unplanned, said in seconds. Plans the
older estimator made don't feed the calibration (backtest 2026-11-28)."""

from __future__ import annotations

import copy

import pytest

from wow_forever_coach.durations import dur
from wow_forever_coach.plan import estimate as E
from wow_forever_coach.plan import store


@pytest.fixture(scope="module")
def priest(derived):
    return derived("plan-inputs.json.gz")


def route(inp: dict, *steps: tuple[str, float, str]) -> dict:
    """`inp` with these steps ahead: (kind, the step's time at his pace, title)."""
    inp = copy.deepcopy(inp)
    p = E.pace(inp)
    first = inp["route_ahead"][0]
    inp["route_ahead"] = [{"guide": first["guide"], "guide_title": first["guide_title"], "step": i + 1,
                           "planned_s": est / (p[kind]["factor"] * p["calibration"]["factor"]), "title": title,
                           "kind": kind} for i, (kind, est, title) in enumerate(steps)]
    return inp


def test_a_long_questing_step_is_taken_partway(priest):
    play = E.estimate(priest, 2)["play_s"]
    e = E.estimate(route(priest, ("questing", 600, "The murlocs"), ("questing", 30 * 3600, "Level 44")), 2)
    last = e["blocks"][-1]
    assert e["end"]["played_s"] == e["play_s"] == play and e["end"]["unplanned_s"] == 0
    assert last["step_to"] == 2 and last["partial_step"]["step"] == 2
    assert last["partial_step"]["share"] == pytest.approx((play - 600) / (30 * 3600), abs=0.01)
    assert any("partway" in w["text"] for w in last["why"])
    whole = E.estimate(route(priest, ("questing", 600, "The murlocs"), ("questing", play - 600, "Level 44")), 2)
    assert e["end"]["xp_gained"] == pytest.approx(whole["end"]["xp_gained"], abs=2)  # pro rata: the same time pays the same


@pytest.mark.parametrize("kind", ["town", "travel"])
def test_a_town_or_travel_step_is_whole_or_left_out(priest, kind):
    play = E.estimate(priest, 2)["play_s"]
    e = E.estimate(route(priest, ("questing", play - 900, "The murlocs"), (kind, 1500, "Fly to Stormwind")), 2)
    assert all(b["step_to"] == 1 for b in e["blocks"]) and not any(b.get("partial_step") for b in e["blocks"])
    assert e["end"]["played_s"] == play - 900
    assert e["end"]["unplanned_s"] == 900 == e["play_s"] - e["end"]["played_s"]
    assert e["facts"]["unplanned"] == dur(900, minute=True)
    fits = E.estimate(route(priest, ("questing", play - 900, "The murlocs"), (kind, 600, "Fly to Stormwind")), 2)
    assert fits["blocks"][-1]["step_to"] == 2 and fits["end"]["unplanned_s"] == 300


def test_older_plans_dont_feed_the_calibration(tmp_path):
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    plan = {"hours": 2, "stops_share": 0, "start": {"level": 30.0}, "end": {"level": 31.0, "played_s": 3600},
            "checkpoints": [{"at_s": 3600, "level": 31.0}]}
    old = {**plan, "made_t": 1000.0}  # no version: the estimator before 2026-11-28
    new = {**plan, "made_t": 10000.0, "estimator": E.ESTIMATOR, "calibration": 1.0,
           "checkpoints": [{"at_s": 3600, "level": 32.0}]}
    store._save(env, {"schema": store.SCHEMA, "plans": {"X": [old, new]}})
    progress = [{"t": 1000.0, "level": 30.0, "online_s": 0}, {"t": 2000.0, "level": 31.0, "online_s": 1800},
                {"t": 10000.0, "level": 31.0, "online_s": 5000}, {"t": 11000.0, "level": 32.0, "online_s": 7700}]
    rs = store.reviews(env, "X", progress)
    assert [r["ratio"] for r in rs] == [0.5, 0.75]  # both still reviewed
    assert [r.get("estimator") for r in rs] == [None, E.ESTIMATOR]
    assert store.calibration(env, "X", progress) == {"factor": 0.75, "n": 1, "ratios": [0.75]}


def test_the_route_pays_the_recent_rate(priest):
    """Every route step pays the one recent rate: the last 3 finished levels'
    XP over their played time (facts.measured_pace, the "Next level
    in" tile's), over the step's time at his pace. The per-kind averages over
    his whole history ran 17% low on real sessions (backtest 2026-11-28)."""
    rate = priest["xp_per_hour"]
    assert rate
    e = E.estimate(priest, 2)
    p = e["pace"]
    cal = p["calibration"]["factor"]
    assert p["xp_per_hour"]["value"] == rate and p["xp_per_hour"]["n"] <= 3
    assert E.recent_pace(priest, E.pace(priest)) == (rate, E.PACE_LEVELS)  # the dungeon comparison reads the same rate
    for b in e["blocks"]:
        if b.get("step_from"):
            # dur_s is whole seconds rounded at both ends (estimate.py) and xp a whole number: the rounding is
            # one second of XP at the rate plus one (Polestar 0.4.4's route landed one step 2.07 off).
            assert b["xp"] == pytest.approx(b["dur_s"] / 3600 * rate / cal, abs=rate / cal / 3600 + 1), b["title"]
    first = next(b for b in e["blocks"] if b.get("step_from"))
    assert any("last" in w["from"] and "finished level" in w["from"] for w in first["why"])
    assert e["facts"]["xph"] == E.fint(rate) and not any(k.startswith("xph.") and k != "xph.n" for k in e["facts"])


@pytest.mark.parametrize("cal", [0.7, 1.5])
def test_a_calibrated_rate_is_named_with_its_calibration(priest, cal):
    """With plans of this estimator reviewed, the route's XP an hour is the
    recent rate over their calibration (their residual error, the version
    filter keeps older plans out), and the block's basis says both numbers
    (review of sam-dumont/wow-mcp#395)."""
    inp = {**copy.deepcopy(priest), "calibration": {"factor": cal, "n": 3}, "rested_xp": 0}
    e = E.estimate(inp, 2)
    rate = inp["xp_per_hour"]
    assert e["end"]["xp_gained"] == pytest.approx(e["end"]["played_s"] / 3600 * rate / cal, rel=0.002)
    first = next(b for b in e["blocks"] if b.get("step_from"))
    w = next(w for w in first["why"] if w["text"].startswith("XP at"))
    assert w["text"] == f"XP at {E.fint(rate / cal)} an hour"
    assert f"({E.fint(rate)} an hour)" in w["from"] and f"{cal}x over 3 plans" in w["from"]


def _steady(env, slower, plans):
    """A player who always needs `slower` times the uncalibrated plan's time:
    each plan is made with the calibration the plans before it give, saved
    the way store.save keeps it, and reviewed once he has played it."""
    base = [{"at_s": 3600.0 * (i + 1), "level": 31.0 + i} for i in range(2)]
    stored, progress, t = [], [], 0.0
    for _ in range(plans):
        cal = store.calibration(env, "X", progress)
        est = {"made_t": t, "estimator": E.ESTIMATOR, "hours": 2, "start": {"level": 30.0},
               "pace": {"stops": {"share": 0}, "calibration": cal,
                        **{k: {"factor": 1.0} for k in ("questing", "travel", "town", "dungeon")}},
               "checkpoints": [{"at_s": c["at_s"] * cal["factor"], "level": c["level"]} for c in base],
               "end": {"level": 32.0, "played_s": 7200 * cal["factor"]}}
        stored.append(store.record(est))
        store._save(env, {"schema": store.SCHEMA, "plans": {"X": stored}})
        on0 = progress[-1]["online_s"] if progress else 0
        progress += [{"t": t, "level": 30.0, "online_s": on0}] + [
            {"t": t + c["at_s"] * slower, "level": c["level"], "online_s": on0 + c["at_s"] * slower} for c in base]
        t += 100_000
    return store.calibration(env, "X", progress)


@pytest.mark.parametrize("slower", [1.5, 0.8])
def test_a_steady_player_settles_at_his_own_factor(tmp_path, slower):
    """A plan made with a calibration of 1.5 that took 1.5x its uncalibrated
    time reviews at 1.0: the leftover error. The factor learns from that
    ratio times the plan's own factor, so a player steadily 1.5x slower
    settles at 1.5 and stays there (review of sam-dumont/wow-mcp#395)."""
    cal = _steady({"ANALYSIS_STATE_DIR": str(tmp_path)}, slower, 10)
    assert cal["n"] == 10 and cal["factor"] == pytest.approx(slower, abs=0.02)
    assert all(r == pytest.approx(slower, abs=0.02) for r in cal["ratios"])


def test_a_plan_saved_without_its_factor_is_reviewed_not_learned_from(tmp_path):
    """A plan of this estimator stored before the factor was kept: its ratio
    can't be turned into a whole factor, so it is still reviewed and shown
    and the calibration skips it."""
    env = {"ANALYSIS_STATE_DIR": str(tmp_path)}
    plan = {"made_t": 0.0, "estimator": E.ESTIMATOR, "hours": 2, "stops_share": 0, "start": {"level": 30.0},
            "end": {"level": 31.0, "played_s": 3600}, "checkpoints": [{"at_s": 3600, "level": 31.0}]}
    store._save(env, {"schema": store.SCHEMA, "plans": {"X": [plan]}})
    progress = [{"t": 0.0, "level": 30.0, "online_s": 0}, {"t": 5400.0, "level": 31.0, "online_s": 5400}]
    assert [r["ratio"] for r in store.reviews(env, "X", progress)] == [1.5]
    assert store.calibration(env, "X", progress) == {"factor": 1.0, "n": 0}
