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
The build with a combat log also holds two positions, on foot at 100 and on
a mount at 110; the required one holds none.

The required build has no character sheet with professions. Its Recorder
saw five skill-ups: Tailoring (197) at 140 of 150 then 148 of 225, Riding
(762), a weapon skill (95) and Forever's own sub-line of Tailoring (2948).
"""

from __future__ import annotations

import pytest

from tests.analysis.test_semantic_stage2 import Asked, creature, fight, fights, rec, recorder
from wow_forever_coach.analysis import playstyle
from wow_forever_coach.mcp import tools as T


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


def moves() -> list[dict]:
    return [rec(100, "pos", map_id=1, x=0.5, y=0.5, speed=7, flags=0),
            rec(110, "pos", map_id=1, x=0.6, y=0.5, speed=14, flags=1)]


def skills() -> list[dict]:
    return [rec(200, "skill", skill_id=197, rank=140, max_rank=150),
            rec(650, "skill", skill_id=197, rank=148, max_rank=225),
            rec(651, "skill", skill_id=762, rank=75, max_rank=75), rec(652, "skill", skill_id=95, rank=60, max_rank=65),
            rec(653, "skill", skill_id=2948, rank=148, max_rank=225)]


@pytest.fixture(scope="module")
def full() -> Asked:
    return Asked(recorder() + deaths() + moves() + logged())


@pytest.fixture(scope="module")
def required() -> Asked:
    return Asked(recorder() + deaths() + skills())


def profile(a: Asked, recorded: bool = True) -> dict:
    return playstyle.profile(T.Metrics(a.layer, a.ro), recorded)


def test_a_death_counts_the_hostile_creatures_seen_just_before_it(full):
    by = {r["attackers"]: r["deaths"] for r in full("deaths", by=["attackers"],
                                                    where=[{"dimension": "kind", "op": "=", "value": "death"}])}
    assert by == {1: 1, 2: 1, None: 1}


def test_pull_size_holds_the_fights_and_the_deaths_of_each_size(full):
    rows = {r[0]: r[1:] for r in full.sql("SELECT attackers, fights, lowest_health_pct, fight_deaths, deaths "
                                          "FROM per_pull_size")}
    assert rows == {1: (4, 80.0, 0, 1), 2: (1, 30.0, 0, 1), 3: (1, 2.0, 1, None)}
    assert full.one("fight_deaths", "fights", "deaths") == {"fight_deaths": 1, "fights": 6, "deaths": 3}


def test_a_pull_size_no_death_had_reads_zero_deaths():
    """Parked 73 (30 Nov): a pull size with fights and no death record read
    NULL deaths, where 0 is the truth once every death has its size. Here
    the death with no count (900) is left out: size 3 had none. With it in
    (the test above) a size with no death could be that one: unknown."""
    a = Asked(recorder() + deaths()[:-1] + logged())
    assert a.sql("SELECT attackers, deaths FROM per_pull_size ORDER BY 1") == [(1, 1), (2, 1), (3, 0)]


def test_without_a_combat_log_the_deaths_still_have_their_size(required):
    assert required.sql("SELECT attackers, fights, fight_deaths, deaths FROM per_pull_size ORDER BY 1") == [
        (1, None, None, 1), (2, None, None, 1)]
    assert required.one("fight_deaths")["fight_deaths"] is None  # unknown, not 0


def test_the_profile_reads_the_layers_own_numbers(full):
    p = profile(full)
    assert set(p) == {"group", "xp_by_source", "travel", "downtime", "deaths", "gold", "professions", "pull_size",
                      "damage_make_up", "kill_speed"}
    # Every field says its source, what it rests on and what that source
    # cannot see, or what is missing.
    assert all(("unknown" in f) or ({"n", "n_of", "source", "basis", "cannot_see"} <= set(f)) for f in p.values())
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
    # Kill speed by level: every logged fight, its mix, and no index without a level before it.
    k = p["kill_speed"]  # the brief: the current level, the latest change, where the rest is
    assert k["n"] == 6 and k["levels"] >= 1 and "full" in k["more"]
    assert set(k["level"]) >= {"s_per_kill", "dps", "mix", "like_for_like"} and isinstance(k["level"]["mix"], str)
    k = playstyle.kill_speed(T.Metrics(full.layer, full.ro))
    assert k["n"] == 6 and sum(r["fights"] for r in k["by_level"]) == 6
    assert all({"s_per_kill", "dps", "mix", "like_for_like"} <= set(r) for r in k["by_level"])
    assert k["by_level"][0]["like_for_like"] is None and "like_for_like" in k["how"]
    t, moved = p["travel"], full.one("unmounted_move_s", "mounted_move_s", "online_s")
    assert moved["unmounted_move_s"] > 0 and moved["mounted_move_s"] > 0
    assert t["on_foot_share"] == round(moved["unmounted_move_s"] / moved["online_s"], 2) and t["n"] == round(
        moved["online_s"])


def test_the_required_addons_alone_answer_and_say_what_is_missing(required):
    p = profile(required)
    assert "combat log" in p["damage_make_up"]["unknown"]
    assert "kill_speed_combat_s" in p["kill_speed"]["unknown"]
    # No logged fight: the Recorder's kills per pull, and what only the log sees.
    size, k = p["pull_size"], required.one("kill_records", "pulls")
    assert size["source"] == "Recorder" and size["kills_per_pull"] == round(k["kill_records"] / k["pulls"], 2)
    assert size["by_attackers"] is None and "combat log" in size["cannot_see"]
    assert "unknown" in p["gold"]
    # No sheet: the Recorder's newest skill-up of each profession, and only professions.
    pr = p["professions"]
    assert pr["list"] == [{"profession": "Tailoring", "rank": 148, "max_rank": 225}]
    assert pr["source"] == "Recorder skill-ups" and "may be short" in pr["cannot_see"]
    d = p["deaths"]
    assert d["deaths"] == 3 and "unknown" in d["in_logged_fights"] and len(d["by_creatures_around"]) == 3
    assert p["downtime"]["n"] > 0 and p["xp_by_source"]["n"] > 0
    # Online with no position record: the time on foot is unknown, never 0.
    assert required.one("online_s", "unmounted_move_s") == {"online_s": pytest.approx(900, abs=100),
                                                            "unmounted_move_s": 0}
    assert p["travel"]["unknown"].startswith("no position record") and "on_foot" not in p["travel"]


def test_no_recorder_record_leaves_the_deaths_unknown(required):
    assert profile(required, recorded=False)["deaths"]["unknown"].startswith("unknown, not 0")


def test_the_combat_log_answers_where_the_recorder_wrote_nothing():
    """The next source before unknown: a Recorder that wrote its sessions but
    no combat record (an old one), and no Recorder at all."""
    old = Asked([r for r in recorder() if r.get("kind") != "combat"] + logged())
    d = profile(old)["downtime"]
    assert d["source"] == "combat log" and d["n"] == 6 and d["between_pulls_share"] == old.one(
        "fight_down_share")["fight_down_share"]
    p = profile(Asked(logged()), recorded=False)
    assert p["deaths"]["source"] == "combat log" and p["deaths"]["deaths"] is None  # no total from the log
    assert p["deaths"]["in_logged_fights"] == {"deaths": 1, "fights": 6}
    assert p["group"]["source"] == "combat log" and p["group"]["group_share"] is None
    assert p["group"]["others_damage_share_in_logged_fights"] is not None and p["group"]["dungeon_runs"] == 0
    assert all("unknown" in p[k] for k in ("downtime", "professions", "travel", "xp_by_source", "gold"))
