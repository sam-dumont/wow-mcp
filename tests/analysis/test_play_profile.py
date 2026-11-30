"""The analyst's missing inputs (A/B of 2026-11-29): deaths next to pull size
and the one read of how the player plays, on the hand-written play of
test_semantic_stage2 plus three deaths. Two builds: with a combat log, and
the required addons alone.

The deaths, in seconds from T0:
- at 400, killer 31, with creatures 31 and 32 seen hostile in the 15 s
  before and creature 33 seen 60 s before: 2 around;
- at 500, killer 34 and nothing seen: 1 around;
- at 900, no killer and nothing seen: no count.
The last logged fight (845) has 3 attackers and one death inside it.
"""

from __future__ import annotations

import pytest

from tests.analysis.test_semantic_stage2 import Asked, creature, fight, fights, rec, recorder
from wowstats.mcp import playstyle
from wowstats.mcp import tools as T


def deaths() -> list[dict]:
    return [rec(340, "unit", npc_id=33, reaction="h", level=10),
            rec(390, "unit", npc_id=31, reaction="h", level=10), rec(395, "unit", npc_id=32, reaction="n", level=10),
            rec(396, "unit", npc_id=35, reaction="f", level=10),  # friendly: never an attacker
            rec(400, "death", npc_id=31, npc_level=10), rec(500, "death", npc_id=34, npc_level=12),
            rec(900, "death")]


def logged() -> list[dict]:
    last = fight(845, 5, [creature(1, 10, 1000, 5.0)], attackers_peak=3, hp_low=20,
                 deaths=[{"s": 4.0, "last": {"kind": "creature", "npc": 1, "name": "Fixture 1", "amount": 50},
                          "taken": [{"npc": 1, "damage": 50}]}])
    return [*fights()[:-1], last]


@pytest.fixture(scope="module")
def full() -> Asked:
    return Asked(recorder() + deaths() + logged())


@pytest.fixture(scope="module")
def required() -> Asked:
    return Asked(recorder() + deaths())


def profile(a: Asked, recorded: bool = True) -> dict:
    return playstyle.profile(T.Metrics(a.layer, a.ro), recorded, T.dur, T.gold)


def test_a_death_counts_the_hostile_creatures_seen_just_before_it(full):
    by = {r["attackers"]: r["deaths"] for r in full("deaths", by=["attackers"],
                                                    where=[{"dimension": "kind", "op": "=", "value": "death"}])}
    assert by == {1: 1, 2: 1, None: 1}


def test_pull_size_holds_the_fights_and_the_deaths_of_each_size(full):
    rows = {r[0]: r[1:] for r in full.sql("SELECT attackers, fights, lowest_health_pct, fight_deaths, deaths "
                                          "FROM per_pull_size")}
    assert rows == {1: (4, 80.0, 0, 1), 2: (1, 30.0, 0, 1), 3: (1, 2.0, 1, None)}
    assert full.one("fight_deaths", "fights", "deaths") == {"fight_deaths": 1, "fights": 6, "deaths": 3}


def test_without_a_combat_log_the_deaths_still_have_their_size(required):
    assert required.sql("SELECT attackers, fights, fight_deaths, deaths FROM per_pull_size ORDER BY 1") == [
        (1, None, None, 1), (2, None, None, 1)]
    assert required.one("fight_deaths")["fight_deaths"] is None  # unknown, not 0


def test_the_profile_reads_the_layers_own_numbers(full):
    p = profile(full)
    assert set(p) == {"group", "xp_by_source", "travel", "downtime", "deaths", "gold", "professions", "pull_size",
                      "damage_make_up"}
    # Every field says what it rests on, or what is missing.
    assert all(("unknown" in f) or ({"n", "n_of", "basis"} <= set(f)) for f in p.values())
    assert all(f["metrics"] for f in p.values())
    d = p["deaths"]
    assert d["deaths"] == d["n"] == 3 and d["in_logged_fights"] == {"deaths": 1, "fights": 6}
    assert d["by_creatures_around"] == [{"creatures": 1, "deaths": 1}, {"creatures": 2, "deaths": 1},
                                        {"creatures": "no count", "deaths": 1}]
    assert p["downtime"]["n"] == full.one("pulls")["pulls"]
    assert p["downtime"]["between_pulls_share"] == full.one("pull_down_share")["pull_down_share"]
    x = p["xp_by_source"]
    assert x["quests"]["share"] == full.one("quest_xp_share")["quest_xp_share"] and x["n"] == full.one(
        "xp_gained")["xp_gained"]
    assert [r["attackers"] for r in p["pull_size"]["by_attackers"]] == [1, 2, 3] and p["pull_size"]["n"] == 6
    assert p["pull_size"]["by_attackers"][2]["deaths_in_them"] == 1
    assert p["damage_make_up"]["top"][0]["spell"] == "Bolt"


def test_the_required_addons_alone_answer_and_say_what_is_missing(required):
    p = profile(required)
    assert "combat log" in p["pull_size"]["unknown"] and "combat log" in p["damage_make_up"]["unknown"]
    assert "unknown" in p["professions"] and "unknown" in p["gold"]
    d = p["deaths"]
    assert d["deaths"] == 3 and "unknown" in d["in_logged_fights"] and len(d["by_creatures_around"]) == 3
    assert p["downtime"]["n"] > 0 and p["xp_by_source"]["n"] > 0 and "unknown" not in p["travel"]


def test_no_recorder_record_leaves_the_deaths_unknown(required):
    assert profile(required, recorded=False)["deaths"]["unknown"].startswith("unknown, not 0")
