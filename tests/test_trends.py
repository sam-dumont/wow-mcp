"""Whether a rate rose or fell is computed, once (wowstats.trends): the
answer review of 2026-11-29 read "death rate rising" off a per-level table
where levels 44 and 45 had no deaths and 22-23 ran higher than 46. The
levels tool, the deaths tool and the analysis brief serve the same
direction beside the series."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wowstats import trends
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("demo_clock")

# The review's table: deaths per online hour, levels 22 to 46.
REVIEWED = [(22, .756), (23, .869), (24, .565), (25, 0), (26, 0), (27, .349), (28, .406), (29, .484), (30, 0),
            (31, 0), (32, .221), (33, .503), (34, .267), (35, .381), (36, .845), (37, 0), (38, .693), (39, .629),
            (40, .838), (41, 1.014), (42, .729), (43, .779), (44, 0), (45, 0), (46, .809)]


def test_the_reviewed_deaths_show_no_direction():
    d = trends.direction(REVIEWED, what="deaths_per_online_hour", unit="deaths/hour", events=13)
    assert d["state"] == "no_clear_direction" and (d["from"], d["to"], d["points"]) == (37, 46, 10)


def test_a_steady_climb_rises_and_a_fall_falls():
    up = [(lv, lv * 100) for lv in range(30, 40)]
    assert trends.direction(up, what="xp_per_hour", unit="xp/hour")["state"] == "rising"
    down = [(lv, -v) for lv, v in up]
    assert trends.direction(down, what="xp_per_hour", unit="xp/hour")["state"] == "falling"


def test_too_few_is_a_state_with_its_threshold():
    four = [(lv, lv) for lv in range(1, 5)]
    d = trends.direction(four, what="xp_per_hour", unit="xp/hour")
    assert d["state"] == "too_few" and str(trends.MIN_POINTS) in d["threshold"]
    rising_but_rare = [(lv, lv / 10) for lv in range(1, 11)]
    d = trends.direction(rising_but_rare, what="deaths_per_online_hour", unit="deaths/hour", events=4)
    assert d["state"] == "too_few" and str(trends.MIN_EVENTS) in d["threshold"]


def test_mann_kendall_matches_its_table():
    # 5 points in order: S 10, p 0.027 (two-sided, with continuity); 4 can't reach 5%.
    s, p = trends.mann_kendall([1, 2, 3, 4, 5])
    assert s == 10 and round(p, 3) == 0.027
    assert trends.mann_kendall([1, 2, 3, 4])[1] > trends.ALPHA


@pytest.fixture(scope="module")
def ctx(tmp_path_factory, demo_clock):
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("trend")
    env = {"VIEW": "full", "AUTH": "none", "VL_URL": vl.url, "VM_URL": vl.url, "HOME": str(tmp),
           "ANALYSIS_STATE_DIR": str(tmp)}
    yield T.Ctx(store=MStore(vl_url=vl.url, vm_url=vl.url), default_char=D.CHAR, env=env)
    vl.close()


def test_levels_and_deaths_serve_one_direction(ctx):
    lv = T.call(ctx, "levels", {"char": D.CHAR})
    dt = T.call(ctx, "deaths", {"char": D.CHAR})
    d = lv["directions"]
    assert {"xp_per_hour", "deaths_per_online_hour", "kill_speed_s_recorder"} <= set(d)
    assert set(d) <= {"xp_per_hour", "deaths_per_online_hour", "kill_speed_s_recorder", "kill_speed_s_combatlog"}
    assert dt["direction"] == d["deaths_per_online_hour"]
    whole = [r["level"] for r in lv["levels"] if not r["partial"]][-trends.WINDOW:]
    for k in ("xp_per_hour", "deaths_per_online_hour"):
        x = d[k]
        assert x["state"] in trends.STATES and (x["from"], x["to"]) == (whole[0], whole[-1])
    # The demo's deaths: levels 36 to 45, 10 deaths, no direction.
    assert d["deaths_per_online_hour"]["events"] == sum(int(dt["by_level"].get(str(n), 0)) for n in whole)


def test_deaths_say_what_they_had_in_common_as_counts(ctx):
    """Answer review 29 Nov (R8): answers said the player dies to multi-mob
    pulls or higher-level mobs, while 8 of 9 deaths had one attacker and 6
    of 7 were within a level. `deaths` now serves the page's per-death fight
    (attackers, the likely killer's level gap) and their counts over the
    range's deaths, so there is nothing to guess."""
    dt = T.call(ctx, "deaths", {"char": D.CHAR})
    c = dt["in_common"]
    assert c["deaths"] == sum(c["attackers"].values()) == sum(c["level_gap"].values()) > 0
    assert c["basis"] and "to_creatures_3_plus_above" in c
    assert all({"attackers", "level_gap", "killer"} <= set(r) for r in dt["recent"])


def test_kill_speed_has_a_direction_per_clock(ctx):
    """R5b: kill speed gets the same direction (test, window, too_few
    thresholds) as XP and deaths, one per kill_speed_basis: the Recorder's
    combat time and the combat log's fights are two clocks, never mixed."""
    lv = T.call(ctx, "levels", {"char": D.CHAR})
    for k, x in lv["directions"].items():
        if k.startswith("kill_speed_s_"):
            assert x["what"] == "kill_speed_s" and x["basis"] == k.removeprefix("kill_speed_s_")
            assert x["state"] in trends.STATES and "events" in x
            assert x["state"] != "too_few" or x["points"] < trends.MIN_POINTS or x["events"] < trends.MIN_EVENTS
    # The demo's Recorder combat time covers one level: too few to say.
    assert lv["directions"]["kill_speed_s_recorder"]["state"] == "too_few"


def test_past_runs_say_the_characters_own_role_is_unknown(ctx):
    """Answer review 29 Nov (R13): an answer said "all 11 runs as damage",
    inferred from the groupmates' roles. No source records the character's
    own role, and the runs say so."""
    runs = T.call(ctx, "dungeons", {"char": D.CHAR})
    assert any(r.get("party") for r in runs["runs"]) and runs["own_role"] == T.OWN_ROLE
