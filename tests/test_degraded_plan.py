"""The session plan with a source missing (tests/degraded.py): never a
refusal while there is anything to plan from. Without the Recorder there is
no guide step to plan, so the plan goes by level from Polestar's level
splits, says it is an estimate, and ends with the one line that unlocks the
step-by-step plan (owner, 2026-11-20: "everything needs to be able to run in
a degraded mode")."""

from __future__ import annotations

import re

import pytest

from tests import degraded as D
from wowstats import plan as planmod
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore
from wowstats.plan import write

# The demo days are fixed: read them on the demo's clock, not the wall clock.
pytestmark = pytest.mark.usefixtures("demo_clock")

NO_RECORDER = ("no-recorder", "recorder-off", "polestar-only", "only-level-splits")
# The plan has two rungs: the step-by-step one from the Recorder's guide
# steps, and the one by level without them. One set-up per way of landing on
# each: everything installed and the two required addons alone (steps); the
# Recorder never installed, installed and off, Polestar alone, and the level
# splits with no setup report (by level). The other scenarios of
# tests/degraded.py take away a source the rung does not read (a plan was
# built on each of the 24, 589 s of CI for these two outcomes); the switch-on
# day is tests/test_degraded.py's.
SERVED = ("full", "required-only", *NO_RECORDER)


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    """One stand-in store per scenario, and the plan made on each."""
    out = {}
    for sc in SERVED:
        vl = D.VL(D.rows_for(sc))
        tmp = tmp_path_factory.mktemp(sc)
        env = {"VL_URL": vl.url, "VM_URL": vl.url, "ANALYSIS_STATE_DIR": str(tmp), "DEFAULT_CHAR": D.CHAR}
        planmod._CACHE.clear()
        out[sc] = {"vl": vl, "env": env, "plan": planmod.plan(env, D.CHAR, 2),
                   "inputs": planmod.inputs(env, D.CHAR)}
    yield out
    for v in out.values():
        v["vl"].close()
    planmod._CACHE.clear()


@pytest.mark.parametrize("sc", SERVED)
def test_a_plan_whatever_is_missing(served, sc):
    out = served[sc]["plan"]
    e = out["estimate"]
    assert e["supported"], e.get("message")
    assert e["blocks"] and e["end"]["level"] > e["start"]["level"]
    assert write.rendered_ok(out["markdown"], e["facts"]) == []  # every number from the facts
    if sc in NO_RECORDER:
        assert e["estimated"] and e["mode"] == "by_level"
        assert "(estimated)" in out["markdown"]
        assert out["markdown"].rstrip().endswith("for a step-by-step plan.")
        assert "/psrec on" in out["markdown"]
    else:
        assert not e["estimated"] and e["mode"] == "route" and "/psrec" not in out["markdown"]


def test_the_friend_gets_a_plan_by_level(served):
    """The case that started it: Polestar on, its Recorder never switched
    on. His level splits give the pace, the route the guide per level, the
    sheet the gold."""
    e = served["recorder-off"]["plan"]["estimate"]
    md = served["recorder-off"]["plan"]["markdown"]
    p = e["pace"]
    # The recent rate: his last 3 finished levels, the Next level in tile's (one definition, 2026-11-28).
    assert p["xp_per_hour"]["n"] == 3 and p["xp_per_hour"]["value"] > 0
    # His own pace against the route's: near it on the demo's last levels (0.96), never the route's 1.
    assert p["level_factor"]["from"] == "your level times against Polestar's" and p["level_factor"]["factor"] != 1
    # Polestar's guide for each level, a checkpoint at each level-up.
    assert all("Polestar's" in b["title"] and "guide" in b["title"] for b in e["blocks"])
    planmod._CACHE.clear()  # kept per person and name: every scenario here is the same character
    four = planmod.plan(served["recorder-off"]["env"], D.CHAR, 4)["estimate"]
    dings = [c for c in four["checkpoints"] if c.get("ding")]
    assert dings and all(float(c["level"]).is_integer() for c in dings)
    assert re.search(r"- Level \d+ at about \+\dh(?: \d\dm)?\b", write.fallback(four))  # the page's format (wowstats.durations)
    # The gold line: a rate from the splits, the riding goal with an ETA.
    gr = e["mount"]["gold_rate"]
    assert gr["estimated"] and gr["copper_per_hour"] and "no gold rate" not in md
    assert e["unlock"] == "Switch on Polestar's Recorder (/psrec on, then /reload) for a step-by-step plan."


def test_the_unlock_line_follows_the_setup(served):
    assert served["recorder-off"]["inputs"]["recorder"] == "off"
    assert served["no-recorder"]["inputs"]["recorder"] == "missing"
    assert served["no-recorder"]["plan"]["estimate"]["unlock"].startswith("Add Polestar's Recorder")
    assert served["full"]["inputs"]["recorder"] == "on"
    assert served["only-level-splits"]["inputs"]["recorder"] is None  # no setup report: the plain line


def test_the_estimated_gold_rate_matches_the_recorded_one(served):
    """The splits' played time between two sheets against the Recorder's
    timeline on the same play: within a tenth."""
    full, off = served["full"]["inputs"]["gold_rate"], served["recorder-off"]["inputs"]["gold_rate"]
    # Over the same moves: every purse reading. The rate that projects is
    # the recent sessions' with the Recorder and the all-time one without
    # (no session known), so the two top-level rates are not one window.
    rec, est = full["all_time"]["net_copper_per_hour"], off["all_time"]["net_copper_per_hour"]
    assert rec and est and abs(est - rec) / rec < 0.1
    assert full["window"] == "recent" and full["copper_per_hour"] == full["recent"]["net_copper_per_hour"]
    assert off["window"] == "all time" and off["copper_per_hour"] == est and off["recent"] is None
    assert full["all_time"]["moves"] == off["all_time"]["moves"] and off["n"] == off["all_time"]["moves"] + 1


def test_level_from_the_splits_alone(served):
    inp = served["only-level-splits"]["inputs"]
    splits = [r for r in D.rows_for("only-level-splits")]
    assert inp["level"] == max(int(r["level"]) for r in splits) + 1  # the last split is a finished level
    e = served["only-level-splits"]["plan"]["estimate"]
    assert e["start"]["level"] == inp["level"] and e["supported"]


def test_progress_from_sheets_lets_a_plan_be_reviewed(served):
    prog = served["polestar-only"]["inputs"]["progress"]
    assert len(prog) > 2 and all(p.get("estimated") for p in prog)
    on = [p["online_s"] for p in prog]
    lv = [p["level"] for p in prog]
    assert on == sorted(on) and lv == sorted(lv) and on[-1] > 0


@pytest.mark.parametrize("sc", ["recorder-off", "only-level-splits"])
def test_the_mcp_answers_by_level(served, sc):
    env = served[sc]["env"]
    ctx = T.Ctx(store=MStore(vl_url=env["VL_URL"], vm_url=env["VM_URL"]), default_char=D.CHAR, env=env)
    planmod._CACHE.clear()
    out = T.call(ctx, "plan_session", {"char": D.CHAR, "hours": 2})
    assert out["supported"] and out["estimated"] and "/psrec on" in out["unlock"]
    assert out["facts"]["unlock"] == out["unlock"]
    # A plan made without the Recorder says so in its own answer, as every read does (parked 25).
    assert out["coverage"]["recorder"]["state"] == "unavailable" and out["missing"]
    # The plan as data to choose from: no scripted text, the route priced as option o0.
    assert out["blocks"] and "markdown" not in out and "brief" not in out
    assert out["options"][0]["id"] == "o0" and out["options"][0]["total"]["s"]["v"] == 7200
    step = T.call(ctx, "next_step", {"char": D.CHAR})
    assert step["estimated"] and step["blocks"] and step["unlock"] == out["unlock"]
    mount = T.call(ctx, "mount_goal", {"char": D.CHAR})
    assert mount["tiers"]
