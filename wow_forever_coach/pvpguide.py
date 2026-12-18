"""PvP for every character: battlegrounds, Honor, rank and PvP gear are open
on every ruleset; only world PvP depends on it.

The owner plays on a Normal ruleset and wants battlegrounds at 60 (2026-12-06):
"right now because I'm not on a PvP server nothing about it is shown". No
code gated PvP on the ruleset; nothing in an answer said PvP was there at all
(the gear's PvP rewards are off by default, the planner has no PvP context),
so the assistant read the Normal ruleset as "no PvP". This is the one block
that says what is open, from the knowledge base's sourced rules:
bg.queue_pool (battlegrounds queue across every ruleset but Hardcore),
each battleground's level from the client's BattlemasterList
(data/forever-reference.json `battlegrounds`; bg.entry_levels for one the
client doesn't list), honor.sources and rank_points.sources, and
world_pvp.by_ruleset for the part that does depend on the ruleset.
"""

from __future__ import annotations

import re

from . import forever
from .ahsource import ruleset_key

# The client's realm names its ruleset ("... Realm 3 PvE"): the knowledge
# base's names (rulesets: Normal, PvP, Roleplay, Roleplay-PvP, Hardcore).
RULESETS = {"pve": "Normal", "normal": "Normal", "pvp": "PvP", "rp": "Roleplay", "roleplay": "Roleplay",
            "rppvp": "Roleplay-PvP", "roleplaypvp": "Roleplay-PvP", "hardcore": "Hardcore"}
WORDS = {"player_kills": "killing enemy players", "battleground_completion": "finishing battlegrounds",
         "battlegrounds": "battlegrounds", "pvp_quests": "PvP quests",
         "season_weekly_tasks": "the season's weekly tasks"}


def ruleset(char: str | None) -> str | None:
    """The knowledge base's name for the character's ruleset, from the realm
    part of Name-Realm; None when the realm doesn't name one."""
    realm = str(char or "").partition("-")[2]
    key = re.sub(r"[^a-z]", "", ruleset_key(realm).lower())
    return RULESETS.get(key)


def _cite(r: dict) -> dict:
    return {"source": r.get("source_url"), "date": r.get("date"), "confidence": r.get("confidence")}


def guidance(char: str | None, level: int | float | None) -> dict | None:
    """What PvP is open to this character now, with sources; None when the
    knowledge base has no battleground rule (an install without data/kb)."""
    from wow_forever_coach.kb import rules as kbrules

    pool, gates = kbrules.static_rule("bg.queue_pool"), kbrules.static_rule("bg.entry_levels")
    if not pool:
        return None
    rs = ruleset(char)
    lv = int(level) if isinstance(level, int | float) else None
    out: dict = {"ruleset": rs or "unknown"}
    bgs = {"open_on": "every ruleset: battlegrounds queue across rulesets, Hardcore apart", **_cite(pool)}
    if rs == "Hardcore":
        bgs["open_on"] = "Hardcore queues on its own"
    # The client's BattlemasterList first (Alterac Valley 51-60 at
    # 1.60.1.71309, which the knowledge base had as disputed); the KB's rule
    # for a battleground the client file doesn't list.
    client = forever.battlegrounds()
    if gates or client:
        levels = {k: v for k, v in ((gates or {}).get("value") or {}).items() if k not in client}
        known = {**{k: v for k, v in levels.items() if isinstance(v, int)}, **{k: v[0] for k, v in client.items()}}
        bgs["entry_levels"] = {**{k: f"from {v}" for k, v in known.items()},
                               **{k: "level range disputed" for k, v in levels.items() if not isinstance(v, int)}}
        if lv is not None:
            bgs["open_now"] = sorted((k for k, v in known.items() if v <= lv), key=lambda k: known[k])
            later = sorted((v, k) for k, v in known.items() if v > lv)
            if later:
                bgs["next"] = f"{later[0][1]} at {later[0][0]}"
        bgs["entry_levels_source"] = (
            {"source": "the client's BattlemasterList", "build": forever.client_build(), "label": "client data"}
            if client else _cite(gates))
    # Call to Arms: the battleground whose holiday week gives more Honor, from
    # the client's Holidays table (forever.call_to_arms), running or next.
    from wow_forever_coach.kb.facts import today

    weeks = forever.call_to_arms(today())
    if weeks:
        bgs["call_to_arms"] = [{k: w[k] for k in ("battleground", "start", "end")} for w in weeks]
        bgs["call_to_arms_source"] = {"source": "the client's Holidays table", "build": forever.client_build(),
                                      "label": "client data"}
    out["battlegrounds"] = bgs
    honor, rank = kbrules.static_rule("honor.sources"), kbrules.static_rule("rank_points.sources")
    prog = {}
    if honor:
        prog["honor_from"] = [WORDS.get(x, x) for x in honor.get("value") or []]
        prog["honor_source"] = _cite(honor)
    if rank:
        prog["rank_points_from"] = [WORDS.get(x, x) for x in rank.get("value") or []]
        prog["rank_points_source"] = _cite(rank)
    if prog:
        prog["note"] = "Rank points set the PvP rank; Honor buys what the rank unlocks."
        out["progression"] = prog
    out["gear"] = ("`gear` with mode pvp scores for PvP at 60; below 60, `gear` with pvp true counts rank and "
                   "battleground reputation rewards as sources. Both on any ruleset.")
    world = kbrules.static_rule("world_pvp.by_ruleset")
    if world:
        said = (world.get("value") or {}).get(rs or "")
        out["world_pvp"] = {"here": {"opt-in": "opt-in on this ruleset",
                                     "on": "on: the other faction can attack you across most of the world"}.get(
            said, "not stated for this ruleset in the sources" if rs else
            "depends on the ruleset, which the realm name doesn't say"), **_cite(world)}
    return out
