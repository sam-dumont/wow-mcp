"""Plans kept, and compared with what happened.

Each plan is saved to ANALYSIS_STATE_DIR/plans.json (the MCP state volume)
with what a later comparison needs: when it was made, the start, the
checkpoints (played offset and level) and the end. Nothing in it comes from
Battle.net (the planner never reads vm-wow; the worn item ids a caller
passes for the quests done stay in the inputs' two-minute cache), so it
needs no 30-day expiry; the newest MAX_PLANS per character are kept.

`review()` lays a plan over the XP the character really made after it: the
online time at which he reached each checkpoint's level against the time
the plan gave it. `calibration()` turns the reviewed plans into one factor
(the median of time actually needed over the time the plan would have given
before its own calibration, which each plan keeps) that the estimator
multiplies its step times by, with how many plans it rests on.
"""

from __future__ import annotations

import contextlib
import json
import os
import statistics
import tempfile
from pathlib import Path

from wow_forever_coach import answerdeps
from wow_forever_coach.analysis.statefiles import folder_lock

from . import forecast

FILE = "plans.json"
SCHEMA = 1
MAX_PLANS = 30
CAL_MIN, CAL_MAX = 0.5, 2.0


def path(env: dict) -> Path | None:
    d = (env.get("ANALYSIS_STATE_DIR") or "").strip()
    return Path(d) / FILE if d else None


def load(env: dict) -> dict:
    """The kept plans. Its "plans" records, per character, what an answer
    being prepared read of it (wow_forever_coach.answerdeps.Plans): a plan for one
    character makes only the answers that read that character's stale."""
    p = path(env)
    if p is None:
        return {"schema": SCHEMA, "plans": {}}
    with contextlib.suppress(OSError, ValueError), answerdeps.quiet():
        s = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(s, dict) and s.get("schema") == SCHEMA:
            plans = s.get("plans")
            return {**s, "plans": answerdeps.Plans(str(p), plans if isinstance(plans, dict) else {})}
    return {"schema": SCHEMA, "plans": answerdeps.Plans(str(p), {})}


def _save(env: dict, s: dict) -> None:
    p = path(env)
    if p is None:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".plans-")
    # Writing every character's plans is no read of them: the answer being
    # built keeps depending on its own character's only.
    with os.fdopen(fd, "w", encoding="utf-8") as f, answerdeps.quiet():
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def record(est: dict) -> dict:
    """What is kept of a plan: numbers and labels the estimator derived from
    game data, nothing else."""
    return {"made_t": est["made_t"], "estimator": est.get("estimator"), "hours": est["hours"],
            # The calibration its step times were multiplied by: a review's
            # ratio is the error left after it (calibration()).
            "calibration": est["pace"]["calibration"]["factor"],
            "context": est.get("context"),
            "constraints": (est.get("constraints") or {}).get("text") or "",
            "stops_share": est["pace"]["stops"]["share"],
            "start": {k: est["start"].get(k) for k in ("level", "xp", "gold_copper", "zone")},
            "checkpoints": [{"at_s": c["at_s"], "level": c["level"], "step": c.get("step")}
                            for c in est["checkpoints"]],
            "end": {k: est["end"].get(k) for k in ("level", "gold_copper", "played_s")},
            "pace": {k: est["pace"][k]["factor"] for k in ("questing", "travel", "town", "dungeon")},
            **({"dungeon_forecast": est["dungeon_forecast"]} if est.get("dungeon_forecast") else {}),
            "facts": est.get("facts") or {},  # for check_plan: a client's write-up against these numbers
            # plan_session's priced options (price.texts): numbers a write-up may quote too.
            **({"option_facts": est["option_facts"]} if est.get("option_facts") else {}),
            # The coach's derived numbers (wow_forever_coach.options.formula): check_plan recomputes each.
            **({"derived": est["derived"]} if est.get("derived") else {}),
            # The newest event the plan's numbers stand on (wow_forever_coach.eventcache); check_plan says it.
            **({"as_of": est["as_of"]} if est.get("as_of") else {})}


def save(env: dict, char: str, est: dict, inp: dict | None = None) -> None:
    p = path(env)
    if p is None or not est.get("supported"):
        return
    with folder_lock(p.parent):
        s = load(env)
        plans = s.setdefault("plans", {}).setdefault(char, [])
        plans.append(record(est))
        plans.sort(key=lambda entry: entry["made_t"])
        del plans[:-MAX_PLANS]
        if inp:
            _remember(plans, forecast.report(plans, inp.get("trips") or [], inp.get("progress") or []))
        _save(env, s)


def dungeon_review(env: dict, inp: dict, *, archive=False) -> dict:
    """Only the private background builder archives evidence. A read works on a read-only state volume."""
    p = path(env)
    # The normal case before anyone makes a plan needs no write lock and
    # creates no state. Re-read under the lock when there is a decision.
    plans = (load(env).get("plans") or {}).get(inp["who"]["char"]) or []
    trips, progress = inp.get("trips") or [], inp.get("progress") or []
    if not archive or not plans or p is None:
        return forecast.summary(forecast.report(plans, trips, progress))
    with folder_lock(p.parent):
        s = load(env)
        plans = (s.get("plans") or {}).get(inp["who"]["char"]) or []
        report = forecast.report(plans, trips, progress)
        if _remember(plans, report):
            _save(env, s)
        return forecast.summary(report)


def _remember(plans: list[dict], report: dict) -> bool:
    rows = {r["made_t"]: r for r in report["reviews"]}
    changed = False
    for plan in plans:
        row = rows.get(plan["made_t"])
        if row and row["budget_end_t"] != plan.get("budget_end_t"):
            plan["budget_end_t"] = row["budget_end_t"]
            changed = True
        if row and row["observations"] != (plan.get("dungeon_observations") or []):
            plan["dungeon_observations"] = row["observations"]
            changed = True
        if row and row.get("alternative_observations", {}) != plan.get("alternative_observations", {}):
            plan["alternative_observations"] = row.get("alternative_observations", {})
            changed = True
    return changed


def latest(env: dict, char: str) -> dict | None:
    plans = (load(env).get("plans") or {}).get(char) or []
    return plans[-1] if plans else None


def review(plan: dict, progress: list[dict]) -> dict | None:
    """One plan against the progress after it: `progress` is the XP records'
    (t, level as a float, online seconds since the first record) in order.
    None until he has played past the plan's first checkpoint."""
    after = [p for p in progress if p["t"] >= plan["made_t"]]
    if len(after) < 2:
        return None
    on0 = after[0]["online_s"]
    played = after[-1]["online_s"] - on0
    stop = 1 - (plan.get("stops_share") or 0)
    rows = []
    for c in plan["checkpoints"]:
        planned_online = c["at_s"] / stop if stop > 0 else c["at_s"]
        hit = next((p for p in after if p["level"] >= c["level"]), None)
        actual = (hit["online_s"] - on0) if hit else None
        if actual is None and played < planned_online:
            break  # not played that far yet: no verdict on this one
        rows.append({"level": c["level"], "step": c.get("step"), "planned_online_s": round(planned_online),
                     "actual_online_s": round(actual) if actual is not None else None,
                     "ratio": round(actual / planned_online, 2) if actual and planned_online else None})
    if not rows:
        return None
    end_planned = plan["end"]["played_s"] / stop if stop > 0 else plan["end"]["played_s"]
    at_end = next((p for p in after if p["online_s"] - on0 >= end_planned), None)
    ratios = [r["ratio"] for r in rows if r["ratio"]]
    return {"made_t": plan["made_t"], "estimator": plan.get("estimator"), "calibration": plan.get("calibration"),
            "hours": plan["hours"],
            "constraints": plan.get("constraints"),
            "start_level": plan["start"]["level"], "played_since_s": round(played), "checkpoints": rows,
            "end_planned_level": plan["end"]["level"],
            "end_actual_level": round(at_end["level"], 2) if at_end else None,
            "ratio": round(statistics.median(ratios), 2) if ratios else None,
            "missed": sum(1 for r in rows if r["actual_online_s"] is None)}


def reviews(env: dict, char: str, progress: list[dict]) -> list[dict]:
    plans = load(env)["plans"].get(char) or []
    out = []
    for i, p in enumerate(plans):
        nxt = plans[i + 1]["made_t"] if i + 1 < len(plans) else None
        prog = [x for x in progress if nxt is None or x["t"] < nxt]  # a newer plan replaced it from there
        r = review(p, prog)
        if r:
            out.append(r)
    return out


def calibration(env: dict, char: str, progress: list[dict] | None = None) -> dict:
    return review_calibration(reviews(env, char, progress or []))


def review_calibration(reviewed: list[dict]) -> dict:
    """The median, over reviewed plans this estimator's version made
    (estimate.ESTIMATOR), of time needed over the time the plan would have
    given uncalibrated: the review's ratio times the factor the plan was
    made with. A calibrated plan's ratio is only the error left after its
    factor; taking that leftover for the whole factor pulled a player
    steadily 1.5x slower back to 1.23 over ten plans (review of sam-dumont/wow-mcp#395).
    Clamped; 1.0 with n=0 before any was reviewed. An older plan is still
    reviewed, but its ratio measures the older estimator's error (backtest
    2026-11-28); a plan saved without its factor (this version, before the
    factor was kept) is reviewed and shown, never learned from."""
    from .estimate import ESTIMATOR

    rs = [round(r["ratio"] * r["calibration"], 2) for r in reviewed
          if r.get("ratio") and r.get("estimator") == ESTIMATOR and r.get("calibration")]
    if not rs:
        return {"factor": 1.0, "n": 0}
    return {"factor": round(min(CAL_MAX, max(CAL_MIN, statistics.median(rs))), 2), "n": len(rs),
            "ratios": rs[-5:]}
