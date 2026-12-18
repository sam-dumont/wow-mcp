"""A question or goal routed to the lanes that answer it
(docs/design/coaching.md, section 7, step 7).

The player's words ("why do I die", "how do I get gold for dual spec") name
subjects; each subject belongs to lanes. The lanes a goal names go first in
the run, in the order of how much of the goal they answer, and a run can
hold only them (a focused run: `lanes` on analysis_brief). A goal that asks
past one session (a week, a date, a plan) or names two subjects asks for the
synthesis' plan: the dated prescription over the computed facts.

Code only: word matching on the goal's text, no model. A goal that names no
lane leaves the order as it was (kill speed first, then by time at stake).
"""

from __future__ import annotations

import re

# Each lane and the words that name its subject. A word matches whole
# (a phrase as written), lowercase; a lane named by more of the goal's words
# goes before one named by fewer, then in this table's order.
WORDS = (
    ("deaths", ("die", "dies", "dying", "died", "death", "deaths", "wipe", "wipes", "corpse", "risk", "dangerous",
                "survive")),
    ("pulls", ("die", "dies", "dying", "died", "death", "deaths", "pull", "pulls", "aoe", "chain", "downtime",
               "drink", "drinking", "mana")),
    ("kill_speed", ("slow", "slower", "kill", "kills", "killing", "kill speed", "faster", "dps", "damage")),
    ("route", ("slow", "slower", "leveling", "levelling", "guide", "route", "quest", "quests",
               "questing", "pace", "cap", "60")),
    ("gold", ("gold", "money", "broke", "poor", "afford", "cost", "costs", "dual spec", "dual-spec", "riding",
              "mount", "training", "profession", "professions", "craft", "crafting", "cooldown", "auction")),
    ("gear", ("gear", "upgrade", "upgrades", "item", "items", "bis", "weapon", "armor", "armour", "pre-raid")),
    ("talents", ("talent", "talents", "spec", "specs", "build", "dual spec", "dual-spec", "respec", "healer",
                 "healing", "tank")),
    ("zones", ("zone", "zones", "travel", "flight", "flights", "flight path", "fly", "walking")),
    ("dungeons", ("dungeon", "dungeons", "instance", "instances", "group", "raid", "raids", "attunement",
                  "reputation", "rep")),
    ("sessions", ("session", "sessions", "afk", "rested", "hours", "evening", "tonight", "play time")),
)
# What a goal is about, as the player would count goals: two subjects named
# is a two-goal question (the plan section).
SUBJECT = {"deaths": "risk", "pulls": "risk", "kill_speed": "pace", "route": "pace", "sessions": "pace",
           "zones": "pace", "dungeons": "endgame", "gold": "money", "gear": "gear", "talents": "spec"}
# A goal past one session: a plan over days (the synthesis' plan section).
DAYS = re.compile(r"\b(week|weeks|days|plan|schedule|before|until|by (the )?(raids?|reset|\d)|tomorrow|"
                  r"weekend|month|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b", re.I)


def _hits(text: str, words) -> list[str]:
    return [w for w in words if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text)]


def route(goals: str | None, lane_ids=None) -> dict:
    """The lanes the goal names, most named first: {lanes, why: {lane:
    words}, plan: bool, plan_why}. No goal, or none of its words: no lane."""
    text = (goals or "").lower()
    ids = set(lane_ids) if lane_ids is not None else None
    named = []
    for pos, (lid, words) in enumerate(WORDS):
        if ids is not None and lid not in ids:
            continue
        hit = _hits(text, words)
        if hit:
            named.append((-len(hit), pos, lid, hit))
    named.sort()
    lanes = [lid for _, _, lid, _ in named]
    subjects = sorted({SUBJECT[lid] for lid in lanes})
    days = DAYS.search(text)
    plan_why = (f"the goal reaches past one session (\"{days.group(0)}\")" if days else
                f"the goal names {len(subjects)} subjects ({', '.join(subjects)})" if len(subjects) > 1 else None)
    return {"lanes": lanes, "why": {lid: hit for _, _, lid, hit in named}, "plan": plan_why is not None,
            **({"plan_why": plan_why} if plan_why else {})}


def order(lanes: list[dict], goals: str | None) -> list[dict]:
    """The pack's lanes with those the goal names first, in the goal's
    order; the others keep theirs (lanes.order)."""
    first = route(goals, [ln["id"] for ln in lanes])["lanes"]
    by = {ln["id"]: ln for ln in lanes}
    return [by[i] for i in first] + [ln for ln in lanes if ln["id"] not in first]


def said(goals: str | None, lane_ids) -> dict | None:
    """The routing as the brief says it to the model: the lanes the goal
    names and why, the call that runs only them, and whether the plan
    section applies. None without a goal that names a lane."""
    r = route(goals, lane_ids)
    if not r["lanes"]:
        return {"lanes": [], "plan": r["plan"], **({"plan_why": r["plan_why"]} if r["plan"] else {})} \
            if r["plan"] else None
    return {**r, "focused_run": {"tool": "analysis_brief",
                                 "arguments": {"goals": goals, "lanes": r["lanes"], "restart": True}},
            "how": "These lanes go first in the run. To answer only the goal, run only them (focused_run); "
                   "the synthesis then reads those lanes alone."}
