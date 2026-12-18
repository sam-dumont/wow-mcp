"""The semantic layer check of 2026-11-29: one test per fix and per measure,
each with its unknown case, on a few hand-written records with invented
names. Two small builds for the whole file: a character with the required
addons and a combat log, and one with a single pull and nothing else.

The play, in seconds from T0, one login span:
- level 10, bar at 100 of 1,000. Twelve kills of 20 XP, 12 s in combat
  each; a spell learned at 300; twelve more, 6 s each.
- at 600 a 600 XP hand-in crosses the ding: 420 fill level 10, 180 go on 11.
- a dungeon run from 700 to 800 with 80 s in combat and one paid kill.
- level 11 outside: one paid kill before the last bar reading, one after.
- six fights from the combat log on eight of those creatures.
"""

from __future__ import annotations

import sqlite3
import warnings
from datetime import UTC, datetime

import pytest

from wow_forever_coach.analysis import prep, semantic, state
from wow_forever_coach.analysis.sql import QueryError

CHAR = "Teststage-Fixture"
T0 = 1794900000.0


def iso(s: float) -> str:
    return datetime.fromtimestamp(T0 + s, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rec(s: float, kind: str, **f) -> dict:
    return {"_time": iso(s), "char": CHAR, "feed": "wow-recorder", "kind": kind,
            "source_id": f"rec:stage:1:{int(s * 10)}", **f}


def pull(on: float, kill: float, off: float, **f) -> list[dict]:
    return [rec(on, "combat", on=1), rec(kill, "kill", npc_id=1, level=10, classification="n", **f),
            rec(off, "combat", on=0)]


def creature(npc: int, level: int, hp: int, died_s: float, **f) -> dict:
    return {"npc": npc, "name": f"Fixture {npc}", "level": level, "hp_max": hp, "first_s": 0.0, "died_s": died_s,
            "damage": hp, "damage_others": 0, "others": 0, "damage_to_me": 0, "kill_by": "self", **f}


def fight(s: float, dur: float, creatures: list[dict], opener: str = "Bolt", **f) -> dict:
    bolt = {"id": 1, "name": "Bolt", "damage": 900, "overkill": 100, "hits": 3, "crits": 1, "casts": 3}
    burn = {"id": 2, "name": "Burn", "damage": 100, "overkill": 0, "hits": 2, "crits": 0, "casts": 1}
    return {"_time": iso(s), "char": CHAR, "feed": "wow-fight", "source_id": f"fight:{CHAR}:{s}", "rev": 2_000_009,
            "duration_s": dur, "active_s": dur, "damage": 1000, "hits": 5, "kills": len(creatures),
            "kill_npcs": [[c["npc"], 1] for c in creatures], "absorbed": 0, "damage_taken": 100, "heal_done": 0,
            "overheal_done": 0, "hp_low": 800, "hp_low_max": 1000, "attackers_peak": 1, "damage_others": 0,
            "opener": {"id": 1 if opener == "Bolt" else 2, "name": opener}, "spells": [bolt, burn],
            "taken": [{"kind": "creature", "npc": 1, "name": "Fixture 1", "spell": 9, "spell_name": "Melee",
                       "damage": 100, "hits": 4}],
            "log_start": iso(5), "auras_listed": True, "creatures": creatures, **f}


def recorder() -> list[dict]:
    rows = [rec(0, "session", level=10), rec(1, "xp", xp=100, xp_max=1000)]
    for i in range(12):
        rows += pull(10 + 20 * i, 20 + 20 * i, 22 + 20 * i, xp_reward=20)
    # The first reading comes before any zone record: its XP has no zone.
    rows += [rec(25, "xp", xp=120, xp_max=1000), rec(26, "zone", zone="Mistvale"),
             rec(250, "xp", xp=340, xp_max=1000), rec(300, "learn", spell_id=990001)]
    for i in range(12):
        rows += pull(310 + 20 * i, 314 + 20 * i, 316 + 20 * i, xp_reward=20)
    rows += [rec(540, "xp", xp=580, xp_max=1000),
             rec(600, "level", level=11), rec(600.1, "turnin", quest_id=7, xp_reward=600),
             rec(601, "xp", xp=180, xp_max=1200),
             {"_time": iso(700), "char": CHAR, "feed": "wow-dungeon", "source_id": "dungeon:stage:1",
              "name": "The Vault", "dungeon_id": 9, "level": 11, "seconds": 100},
             rec(710, "combat", on=1), rec(760, "kill", npc_id=5, level=12),
             rec(770, "kill", npc_id=5, level=12, xp_reward=30), rec(790, "combat", on=0),
             rec(805, "xp", xp=210, xp_max=1200), rec(815, "learn", spell_id=990002),
             rec(820, "combat", on=1), rec(828, "kill", npc_id=2, level=11, classification="n", xp_reward=20),
             rec(829, "kill", npc_id=3, level=11, classification="n"), rec(832, "combat", on=0),
             rec(840, "xp", xp=230, xp_max=1200),
             # After the newest bar reading: on no reading yet.
             rec(845, "combat", on=1), rec(850, "kill", npc_id=1, level=10, classification="n", xp_reward=20),
             rec(852, "combat", on=0)]
    return rows


def fights() -> list[dict]:
    return [fight(10, 10, [creature(1, 10, 1000, 10.0)]), fight(30, 10, [creature(1, 10, 1000, 10.0)]),
            fight(310, 4, [creature(1, 10, 1000, 4.0)]), fight(330, 4, [creature(1, 10, 1000, 4.0)]),
            fight(820, 9, [creature(2, 11, 2000, 8.0),
                           creature(3, 11, 1000, 9.0, kill_by="player", kill_player="Helper-Alpha", others=1,
                                    damage_others=300)],
                  opener="Burn", damage_taken=500, absorbed=500, heal_done=300, overheal_done=100, hp_low=300,
                  attackers_peak=2, damage_others=300,
                  spells=[{"id": 2, "name": "Burn", "damage": 1000, "overkill": 0, "hits": 4, "crits": 0, "casts": 2}],
                  taken=[{"kind": "creature", "npc": 2, "name": "Fixture 2", "spell": 8, "spell_name": "Dark Bolt",
                          "damage": 500, "hits": 2}],
                  players=[{"player": "Helper-Alpha", "aff": "outsider", "reaction": "friendly", "side": "ally",
                            "damage": 300}]),
            fight(845, 5, [creature(1, 10, 1000, 5.0)])]


class Asked:
    def __init__(self, rows: list[dict]):
        self.db = prep.build(rows, CHAR)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.layer, self.ro = semantic.local(self.db)

    def __call__(self, *metrics, by=(), **q) -> list[dict]:
        got = semantic.run(self.layer, self.ro, {"metrics": list(metrics), "group_by": list(by), **q})
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    def one(self, *metrics, **q) -> dict:
        (row,) = self(*metrics, **q)
        return row

    def sql(self, text: str) -> list[tuple]:
        return [tuple(r) for r in self.ro.run(text, 100, {})[1]]


@pytest.fixture(scope="module")
def play() -> Asked:
    return Asked(recorder() + fights())


@pytest.fixture(scope="module")
def bare() -> Asked:
    """The required addons, one pull, no combat log: where a measure has nothing to read."""
    return Asked([rec(0, "session", level=10), rec(1, "xp", xp=100, xp_max=1000),
                  *pull(10, 20, 22, xp_reward=20), rec(30, "xp", xp=120, xp_max=1000)])


# ------------------------------------------------------------------ fixes


def test_xp_split_gives_each_level_its_part():
    # 420 left on the old bar, 180 on the new one, a 600 XP record crossing.
    assert prep.xp_split((420, 180), [(7, 600)]) == (7, 420)
    # A later record at the new level took 150 of the new bar: the crossing one put 30 on it.
    assert prep.xp_split((420, 180), [(7, 600), (8, 150)]) == (7, 420)
    assert prep.xp_split((50, 180), [(7, 80), (8, 150)]) == (7, 50)
    # The whole reward fits the new bar, or no record carries the new level: nothing to cut.
    assert prep.xp_split((420, 700), [(7, 600)]) is None
    assert prep.xp_split((420, 180), []) is None


def test_xp_by_source_is_on_the_level_it_filled(play):
    assert play.db.execute("SELECT xp_reward, xp_prev_level, level FROM records WHERE xp_prev_level IS NOT NULL"
                           ).fetchall() == [(600, 420, 11)]
    by = {r["level"]: r for r in play("xp_gained", "kill_xp", "quest_xp", "unattributed_xp", by=["level"])}
    assert (by[10]["xp_gained"], by[10]["kill_xp"], by[10]["quest_xp"], by[10]["unattributed_xp"]) == (900, 480, 420, 0)
    # The kill after the newest bar reading is kill XP, and on no reading yet: out of the residual.
    assert (by[11]["xp_gained"], by[11]["kill_xp"], by[11]["quest_xp"], by[11]["unattributed_xp"]) == (230, 70, 180, 0)
    # Over the levels, the sums are the records' own.
    assert play.one("kill_xp", "quest_xp") == {"kill_xp": 550, "quest_xp": 600}
    # An accept's xp_reward is the quest's offer: never a part of a ding.
    assert prep.XP_PAID == ("kill", "turnin", "explore")


def test_kill_speed_reads_outside_instances_and_unknown_under_ten_kills(play):
    by = {r["level"]: r for r in play("kill_speed_combat_s", "combat_seconds_per_kill", "kills_per_combat_hour",
                                      by=["level"])}
    # 216 s in combat over 24 paid kills; the fights' span and level rows are the combat log's.
    assert (by[10]["combat_seconds_per_kill"], by[10]["kills_per_combat_hour"]) == (9.0, 400.0)
    # Level 11: 80 s and a paid kill inside the dungeon stay out; 2 paid kills outside are no kill speed.
    assert by[11]["combat_seconds_per_kill"] is None and by[11]["kills_per_combat_hour"] is None
    assert by[11]["combat_seconds_per_kill_evidence"] == 2
    assert play.db.execute("SELECT basis, seconds, kills FROM kill_speed WHERE level = 11").fetchall() == [
        ("combatlog", 14.0, 3)]


def test_kill_speed_from_the_recorder_alone(bare):
    # No fight: the span's row is the Recorder's, one paid kill, unknown.
    assert bare.db.execute("SELECT basis, seconds, kills FROM kill_speed").fetchall() == [("recorder", 12.0, 1)]
    got = bare.one("kill_speed_combat_s")
    assert got == {"kill_speed_combat_s": None, "kill_speed_combat_s_evidence": 1}


def test_paid_kills_with_no_combat_record_have_no_kill_speed():
    """Twelve paid kills and not one combat record (parked 56, 30 Nov): the
    seconds are unknown, so the kill speed is NULL, never 0.0 s a kill."""
    a = Asked([rec(0, "session", level=10), rec(1, "xp", xp=100, xp_max=1000)]
              + [rec(10 + 5 * i, "kill", npc_id=1, level=10, classification="n", xp_reward=20) for i in range(12)])
    assert a.db.execute("SELECT basis, seconds, kills, seconds_per_kill FROM kill_speed").fetchall() == [
        ("recorder", None, 12, None)]
    got = a.one("kill_speed_combat_s", "combat_seconds_per_kill")
    assert got["kill_speed_combat_s"] is None and got["combat_seconds_per_kill"] is None


def test_a_factions_standing_needs_its_faction(play):
    for m in ("rep_standing_now", "rep_reaction_now", "rep_to_next_points", "rep_to_next_s"):
        with pytest.raises(QueryError, match="group by faction_id"):
            play(m, by=["level"])
        play(m, by=["faction_id"])
        play(m, where=[{"dimension": "faction_id", "op": "=", "value": 72}])


def test_counts_that_said_the_wrong_thing(play):
    with pytest.raises(QueryError, match="retired: kills_without_xp"):
        play("zero_xp_kills")
    assert semantic.kept_name("zero_xp_kills") == "kills_without_xp"
    # The level in play counts the kills that paid, as a split does: 3 of the 5 records at level 11.
    assert {r["level"]: r["climb_kills"] for r in play("climb_kills", by=["level"])} == {10: 24, 11: 3}
    # Seven readings were taken; the point the series adds at the ding is none.
    assert play.db.execute("SELECT COUNT(*), SUM(at_ding) FROM xp").fetchone() == (8, 1)
    assert play.one("progress_readings", where=[{"dimension": "source", "op": "=", "value": "xp"}]) == {
        "progress_readings": 7}


def test_rows_with_no_zone_or_guide_stand_under_unknown(play):
    zones = dict(play.sql("SELECT zone, xp_gained FROM per_zone"))
    assert zones == {"unknown": 20, "Mistvale": 1110}
    assert sum(zones.values()) == play.one("xp_gained")["xp_gained"]
    assert play.sql("SELECT guide, xp_gained FROM per_guide") == [("unknown", 1130)]
    assert semantic.views()["per_zone"]["no_key"] == "unknown" and semantic.views()["per_level"]["no_key"] is None


def test_unknown_reads_null_on_the_required_addons(bare):
    got = bare.one("worn_items", "slots_at_bis", "slots_scored", "slots_unscored", "sheets", "sheet_items",
                   "stat_saves", "fights")
    assert got == dict.fromkeys(got)


def test_slot_groups_the_slot_counts(bare):
    # It was offered by list_metrics and refused: the measures read the column the dimension renames.
    assert bare("slots_at_bis", "slots_scored", "slots_unscored", by=["slot"]) == []


def test_latest_of_two_rows_of_one_time_is_one_row_in_any_order():
    """Two skills read at the same second, and two bands of one save: the
    latest is the same row whatever order the table is read in."""
    rows = [rec(0, "session", level=10), rec(5, "skill", skill_id=100, rank=7, max_rank=75),
            rec(5, "skill", skill_id=200, rank=9, max_rank=75) | {"source_id": "rec:stage:1:51"},
            {"_time": iso(9), "char": CHAR, "feed": "wow-foreverdb", "kind": "quest_kill_pace", "level": 10,
             "source_id": "fdb:pace:1", "ks_bands": [[1, [30.0, 32.0], [], []], [2, [50.0, 52.0], [], []]]}]
    seen = set()
    for order in ("ASC", "DESC"):
        db = prep.build([dict(r) for r in rows], CHAR)
        for t in ("state", "quest_kill_pace"):
            cols = [c[1] for c in db.execute(f"PRAGMA table_info({t})")]
            held = db.execute(f"SELECT * FROM {t} ORDER BY rowid {order}").fetchall()
            db.execute(f"DELETE FROM {t}")
            db.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(cols))})", held)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            layer, ro = semantic.local(db)
        pace = semantic.run(layer, ro, {"metrics": ["quest_kill_pace_s", "quest_kill_capped"], "group_by": ["level"]})
        skill = semantic.run(layer, ro, {"metrics": ["state_value"], "group_by": ["level"],
                                         "where": [{"dimension": "state_kind", "op": "=", "value": "skill"}]})
        seen.add((repr(pace["rows"]), repr(skill["rows"])))
    # The save's last band, and the last key: the order the rows were written in.
    assert seen == {("[[10, 51.0, 0]]", "[[10, 9.0]]")}


def test_ratios_carry_two_decimals_and_measured_sums_one(play):
    assert semantic.decimals_of({"model": "cross"}) == 2
    assert semantic.decimals_of({"model": "timeline", "kind": "simple", "aggregation": "sum", "unit": "seconds"}) == 1
    # A sum that is no time keeps 2 digits: a gear score of 5.59 stays 5.59.
    assert semantic.decimals_of({"model": "worn", "kind": "simple", "aggregation": "sum", "unit": "points"}) == 2
    assert semantic.decimals_of({"model": "levels", "kind": "simple", "aggregation": "latest"}) is None
    assert semantic.decimals_of({"model": "pulls", "kind": "simple", "aggregation": "median", "decimals": 1}) == 1
    got = semantic.run(play.layer, play.ro, {"metrics": ["quest_xp_share", "combat_s", "paid_kills"]})
    # 600 of 1,130 is 0.5309...; a count is left as it is.
    assert got["rows"] == [[0.53, 315.0, 27]] and "ROUND(" in got["sql"] and 'ROUND(m1."paid_kills"' not in got["sql"]


# ------------------------------------------------------------------ measures


def test_before_and_after_a_dated_change_from_the_recorder(play):
    assert len(play.sql("SELECT change_id FROM per_change")) == 2
    rows = {r["change_what"]: r for r in play(
        "change_kills_before", "change_kills_after", "change_window_kills", "change_s_per_kill_before",
        "change_s_per_kill_after", by=["change_id", "change_what", "level", "comparable"])}
    first, second = rows["spell 990001"], rows["spell 990002"]
    assert (first["level"], first["comparable"], first["change_kills_before"], first["change_kills_after"],
            first["change_s_per_kill_before"], first["change_s_per_kill_after"]) == (10, 1, 12, 12, 12.0, 6.0)
    # Unknown: at level 11 the dungeon's kill stays out, so no kill before and 2 after.
    assert (second["level"], second["comparable"], second["change_kills_before"], second["change_kills_after"],
            second["change_s_per_kill_before"], second["change_s_per_kill_after"]) == (11, 0, 0, 2, None, None)
    with pytest.raises(QueryError, match="group by change_id"):
        play("change_s_per_kill_before")


def test_a_change_says_what_was_killed_on_each_side():
    """A/B 2026-11-30: an answer read "easier mobs" off the XP per kill where
    the store had creatures of 35 to 38 before and 40 to 42 after. Level 40:
    ten paid kills of level 35 to 38, a spell learned, ten of 40 to 42, three
    of them elites."""
    rows = [rec(0, "session", level=40)]
    for i in range(10):
        rows += [rec(10 + 20 * i, "combat", on=1),
                 rec(20 + 20 * i, "kill", npc_id=1, level=35 + i % 4, classification="n", xp_reward=20),
                 rec(22 + 20 * i, "combat", on=0)]
    rows.append(rec(300, "learn", spell_id=990001))
    for i in range(10):
        rows += [rec(310 + 20 * i, "combat", on=1),
                 rec(314 + 20 * i, "kill", npc_id=2, level=40 + i % 3, classification="e" if i < 3 else "n",
                     xp_reward=20), rec(316 + 20 * i, "combat", on=0)]
    a = Asked(rows)
    (row,) = a("change_kills_before", "change_kills_after", "change_creature_level_min_before",
               "change_creature_level_max_before", "change_creature_level_min_after",
               "change_creature_level_max_after", by=["change_id", "level"])
    assert [row[k] for k in list(row)[1:]] == [40, 10, 10, 35, 38, 40, 42]
    (gap,) = a("change_level_gap_before", "change_level_gap_after", "change_elite_kills_before",
               "change_elite_kills_after", by=["change_id"])
    assert [gap[k] for k in list(gap)[1:]] == [-3.7, 0.9, 0, 3]
    assert a.sql("SELECT change_creature_level_max_before, change_level_gap_after, change_elite_kills_after "
                 "FROM per_change") == [(38, 0.9, 3)]


def test_before_and_after_a_dated_change_on_fights(play):
    rows = {r["change_what"]: r for r in play(
        "change_solo_kills_before", "change_solo_kills_after", "change_window_fights",
        "change_s_per_1000hp_before", "change_s_per_1000hp_after",
        by=["change_mob", "change_what", "creature_level", "comparable"]) if r["creature_level"] == 10}
    first, second = rows["spell 990001"], rows["spell 990002"]
    assert (first["comparable"], first["change_solo_kills_before"], first["change_solo_kills_after"],
            first["change_s_per_1000hp_before"], first["change_s_per_1000hp_after"]) == (1, 2, 3, 10.0, 4.33)
    # Level 10 creatures at character level 10 before, and one of the three after at level 11.
    (gap,) = [r for r in play("change_solo_level_gap_before", "change_solo_level_gap_after",
                              by=["change_mob", "change_what", "creature_level"])
              if r["creature_level"] == 10 and r["change_what"] == "spell 990001"]
    assert (gap["change_solo_level_gap_before"], gap["change_solo_level_gap_after"]) == (0.0, -0.3)
    # The second spell: four kills before, one after.
    assert (second["comparable"], second["change_solo_kills_before"], second["change_solo_kills_after"]) == (1, 4, 1)
    # A creature level with a kill on one side only reads unknown.
    (late,) = [r for r in play("change_s_per_1000hp_before", "change_s_per_1000hp_after",
                               by=["change_mob", "change_what", "creature_level", "comparable"])
               if r["creature_level"] == 11 and r["change_what"] == "spell 990001"]
    assert (late["comparable"], late["change_s_per_1000hp_before"], late["change_s_per_1000hp_after"]) == (
        0, None, None)


def test_kill_time_by_creature_level_and_rank(play, bare):
    by = {(r["creature_level"], r["creature_rank"]): r
          for r in play("solo_kills", "solo_kill_s_median", "solo_s_per_1000hp", by=["creature_level", "creature_rank"])}
    assert by[(10, "normal")] == {"creature_level": 10, "creature_rank": "normal", "solo_kills": 5,
                                  "solo_kill_s_median": 5.0, "solo_s_per_1000hp": 6.6}
    # The creature another player hit is no solo kill: one of the two of level 11.
    assert (by[(11, "normal")]["solo_kills"], by[(11, "normal")]["solo_kill_s_median"]) == (1, 8.0)
    assert bare.one("solo_kills", "solo_kill_s_median", "solo_s_per_1000hp") == {
        "solo_kills": None, "solo_kill_s_median": None, "solo_s_per_1000hp": None}


def test_downtime_between_pulls(play, bare):
    lv10 = play.one("pulls", "pull_s_median", "pull_gap_s_median", "pull_down_share",
                    where=[{"dimension": "level", "op": "=", "value": 10}])
    # 24 pulls of 12 s and 6 s; 22 gaps of 8 s and 14 s, one of 68 s and one of 174 s to the dungeon.
    assert lv10 == {"pulls": 24, "pull_s_median": 9.0, "pull_gap_s_median": 14.0, "pull_down_share": 0.69}
    # The fights: gaps of 10, 270, 16 and 16 s, and one of 486 s that is a break.
    assert play.one("fight_gap_s_median", "fight_down_share") == {"fight_gap_s_median": 16.0,
                                                                   "fight_down_share": 0.88}
    # Unknown: one pull has no gap, and no combat log has no fight.
    assert bare.one("pulls", "pull_s_median", "pull_gap_s_median", "pull_down_share", "fight_gap_s_median",
                    "fight_down_share") == {"pulls": 1, "pull_s_median": 12.0, "pull_gap_s_median": None,
                                            "pull_down_share": None, "fight_gap_s_median": None,
                                            "fight_down_share": None}


def test_damage_taken_by_source(play, bare):
    assert play("source_damage", "source_hits", "source_fights", by=["damage_spell"]) == [
        {"damage_spell": "Dark Bolt", "source_damage": 500, "source_hits": 2, "source_fights": 1},
        {"damage_spell": "Melee", "source_damage": 500, "source_hits": 20, "source_fights": 5}]
    assert play.one("damage_taken", "damage_taken_per_kill", "absorbed_share", "overheal_share",
                    "others_damage_share") == {"damage_taken": 1000, "damage_taken_per_kill": 142.9,
                                               "absorbed_share": 0.33, "overheal_share": 0.25,
                                               "others_damage_share": 0.05}
    assert bare.one("source_damage", "damage_taken", "absorbed_share") == {
        "source_damage": None, "damage_taken": None, "absorbed_share": None}


def test_lowest_health_by_pull_size(play, bare):
    assert play.sql("SELECT attackers, fights, damage_taken_per_fight, lowest_health_pct FROM per_pull_size "
                    "ORDER BY 1") == [(1, 5, 100.0, 80.0), (2, 1, 500.0, 30.0)]
    assert bare.one("lowest_health_pct") == {"lowest_health_pct": None}


def test_what_the_damage_is_made_of(play, bare):
    by = {r["fight_spell"]: r for r in play("spell_damage", "spell_damage_share", "spell_damage_per_cast",
                                            "spell_overkill_share", by=["fight_spell"])}
    assert by["Bolt"] == {"fight_spell": "Bolt", "spell_damage": 4500, "spell_damage_share": 0.75,
                          "spell_damage_per_cast": 300.0, "spell_overkill_share": 0.1}
    assert (by["Burn"]["spell_damage"], by["Burn"]["spell_damage_share"]) == (1500, 0.25)
    # An opener reads under 5 fights as unknown, with the count beside it.
    assert play("opener_s_per_kill", by=["opener"]) == [
        {"opener": "Bolt", "opener_s_per_kill": 6.6, "opener_s_per_kill_evidence": 5},
        {"opener": "Burn", "opener_s_per_kill": None, "opener_s_per_kill_evidence": 1}]
    assert bare.one("spell_damage", "spell_damage_share") == {"spell_damage": None, "spell_damage_share": None}


def test_who_i_bump_into(play, bare):
    assert play.one("players_met", "fights_with_players", "players_damage") == {
        "players_met": 1, "fights_with_players": 1, "players_damage": 300}
    assert play.one("kills_by_others", "kills_by_others_unpaid") == {"kills_by_others": 1,
                                                                     "kills_by_others_unpaid": 1}
    assert bare.one("players_met", "kills_by_others") == {"players_met": None, "kills_by_others": None}
    # A model on a table with names: its answers are marked as that table's are.
    assert "fight_players" in semantic.reads({"sem_fight_players", "per_player_met"})
    assert "fight_damage_sources" in semantic.reads({"per_damage_source"})


def spec_db(status: str, learned: list[tuple[int, float]], auras: list[tuple[float, int]]) -> list[tuple]:
    """state.spec_now on hand-written rows: a Discipline build read at 1,000 s."""
    db = sqlite3.connect(":memory:")
    db.executescript(state.SCHEMA)
    db.executescript("CREATE TABLE meta (key TEXT, value TEXT); CREATE TABLE fights (t REAL, auras_partial INTEGER); "
                     "CREATE TABLE fight_auras (fight_t REAL, spell_id INTEGER, on_unit TEXT, up_s REAL);")
    db.execute("INSERT INTO meta VALUES ('class', 'Priest')")
    db.execute("INSERT INTO state_now (kind, key, value_label, source) VALUES ('talent_spec', '', 'Discipline', "
               "'wowsims')")
    db.execute("INSERT INTO state_sources (kind, source, last_read_t, status) VALUES ('talent_spec', 'wowsims', "
               "1000, ?)", (status,))
    db.executemany("INSERT INTO state_changes (kind, source, key, new, seen_t) VALUES ('spell', 'recorder', ?, "
                   "'known', ?)", [(str(k), t) for k, t in learned])
    db.executemany("INSERT INTO fights VALUES (?, ?)", [(1500.0, 0), (1600.0, 0), (1700.0, 1)])
    db.executemany("INSERT INTO fight_auras VALUES (?, ?, 'self', 9.0)", auras)
    state._spec_now(db)
    return db.execute("SELECT spec, spec_read, source_status, talent_spells_since, spells_since, trees_since, "
                      "aura_fights, fights_read, auras_up FROM spec_now").fetchall()


def test_spec_now_with_its_evidence():
    shadowform, trained = 15473, 990001  # a talent with a spell of its own; a trainer's spell
    # Outpaced, a talent spell learned after the read: unknown, the evidence beside it. The fight
    # whose auras are partial is not read.
    assert spec_db("outpaced", [(shadowform, 1200.0), (trained, 1300.0)],
                   [(1500.0, shadowform), (1700.0, shadowform)]) == [
        (None, "Discipline", "outpaced", 1, "Shadowform", "Shadow", 1, 2, "Shadowform (Shadow) 1/2")]
    # Learned before the read, or a trainer's spell after it: the build stands.
    assert spec_db("outpaced", [(shadowform, 900.0), (trained, 1300.0)], [])[0][:4] == (
        "Discipline", "Discipline", "outpaced", 0)
    # A current source stands whatever was learned since.
    assert spec_db("current", [(shadowform, 1200.0)], [])[0][:4] == ("Discipline", "Discipline", "current", 1)
    assert state.spec_verdict("Holy", "outpaced", 0) == "Holy" and state.spec_verdict("Holy", "outpaced", 2) is None


def test_spec_reads_nothing_without_a_build(bare):
    assert bare("spec_talent_spells_since", by=["spec_source", "spec"]) == []
    with pytest.raises(QueryError, match="group by spec_source"):
        bare("spec_talent_spells_since")


def test_the_new_metrics_say_when_they_read_unknown():
    cat = {m["name"]: m for m in semantic.catalogue()["metrics"]}
    for name in ("change_s_per_kill_before", "change_s_per_kill_after", "change_s_per_1000hp_before",
                 "change_s_per_1000hp_after", "solo_kill_s_median", "solo_s_per_1000hp", "pull_gap_s_median",
                 "pull_down_share", "fight_gap_s_median", "fight_down_share", "source_damage", "lowest_health_pct",
                 "spell_damage_share", "opener_s_per_kill", "players_met", "spec_aura_fights"):
        text = f"{cat[name]['description']} {cat[name]['caveats']}"
        assert "nknown (NULL)" in text or "As " in text, name
