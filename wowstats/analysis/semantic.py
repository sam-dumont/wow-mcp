"""The semantic layer: the analysis' metrics, declared once in semantic.yaml
(Boring Semantic Layer's format), compiled to DuckDB SQL and run on the
character's DuckDB copy of the prep (wowstats.analysis.duck).

A question is (metrics, group_by, where, grain, since, until, order_by,
limit). Every name comes from the model's closed list, the join path from the
model's joins, and the values from the caller are bound as parameters: each one
goes into the compiler as a random sentinel and comes out as `$p0`, `$p1`...
(BSL compiles through ibis and sqlglot, which would otherwise write the value
into the SQL as a quoted literal). Dates (since, until) are parsed to datetimes
before they reach the compiler. The SQL then runs through the same read-only
runner as play_sql: same checks, timeout and row cap.

The answer carries the rows, the SQL that made them, its parameters and each
metric's definition and caveats, so the reader can check it; propose_finding
takes the same call as evidence and re-runs it.

BSL is only a compiler here: the tables handed to it are unbound ibis tables
(name and schema), so no ibis backend, pandas or pyarrow is loaded.
"""

from __future__ import annotations

import ast
import copy
import functools
import math
import re
import secrets
import threading
from datetime import date, datetime
from pathlib import Path

from wowstats import answerdeps, calltrace, classguide, riding, timebounds
from wowstats.analysis import duck, prep
from wowstats.analysis.readable import TABLES
from wowstats.fightmix import CHANGE_MIN_KILLS
from wowstats.kb import rules as kbrules

from .sql import QueryError

MODEL_FILE = Path(__file__).with_name("semantic.yaml")
GRAINS = {"day": "TIME_GRAIN_DAY", "week": "TIME_GRAIN_WEEK", "month": "TIME_GRAIN_MONTH"}
OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "not in", "is null", "is not null")
# Six dimensions: an upgrade row is slot, item, its id and how it fits; its
# source is the text, the kind and the page (the brief's gear_fit reads both).
MAX_METRICS, MAX_GROUP, MAX_WHERE, MAX_IN, MAX_TEXT = 8, 6, 8, 50, 200
DEFAULT_LIMIT, MAX_LIMIT = 50, 500
# The app's own readers (the plan's facts, the tools) read every key: run()'s max_rows.
EVERY_ROW = 100_000
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")

# The views the model reads (semantic.yaml `table`): the prep's table with its
# time in the player's timezone, and the character's name and class. The
# calendar time per level is the prep's own column (levels.calendar_s).
_WHO = ("(SELECT value FROM meta WHERE key = 'char') AS character, "
        "(SELECT value FROM meta WHERE key = 'class') AS char_class")
# The dated changes a kill time is compared across: a spell learned, the gear
# worn, the talents. w0 to w1 is the window the change fell in (one instant
# for a change the Recorder dated). change_id numbers them in time order.
_CHANGES = ("SELECT ROW_NUMBER() OVER (ORDER BY seen_t, kind, key, source, new) AS change_id, "
            "kind, key, new, key_label, "
            "CASE WHEN op = 'first' THEN '(unknown)' ELSE COALESCE(old_label, '(absent)') END || ' -> ' || "
            "COALESCE(new_label, '(absent)') AS change_text, source, window_start_t AS w0, seen_t AS w1, window_s, "
            "level, session_id, zone FROM state_changes WHERE kind IN ('spell', 'gear', 'talent', 'talent_spec') "
            "AND level IS NOT NULL")

VIEWS = {
    "sem_levels": "SELECT l.*, {ts:l.ding_t} AS at_local, {who} FROM levels l",
    # The guide's and the step's titles from the route reference (route_steps,
    # one row per guide and step: MIN only guards against a duplicate).
    "sem_timeline": ("SELECT t.*, rs.guide_title, rs.step_title, {ts:t.t0} AS at_local, {who} FROM timeline t "
                     "LEFT JOIN (SELECT guide, step, MIN(guide_title) AS guide_title, MIN(title) AS step_title "
                     "FROM route_steps GROUP BY guide, step) rs ON rs.guide = t.guide AND rs.step = t.step"),
    # level_whole: the record's level has a whole split (played time, not
    # partial), for the ratios that pair records with the level's split.
    # elite: a kill's creature an elite, rare elite or boss (the record's
    # classification), for the kill XP a run would pay at another level
    # (wowstats.plan.dungeongain). run_start: the dungeon run the record
    # falls in (start to leave), as dungeon_runs names it. skill_id and
    # skill_rank: a skill record's own (records.extra); the mount goal's
    # Riding rank is sem_riding's (the spellbook too).
    # at_guide, at_step: the guide step in force at the record, a step (or
    # skip) record's own, else the one of the online interval the record closes
    # ((t0, t1]: the intervals of a session follow each other, so one at
    # most). step_jump: the steps a step record passed over, counted from the
    # guide's previous step record (picks included), 2 to 25 steps ahead
    # (wowstats.mcp.tools t_guide_steps' rule: further is a new start).
    # The interval is found with an ASOF join (the latest interval starting
    # before the record, kept when it hasn't ended): one row per record by
    # construction, and a range join here made every query joining records
    # to another model 30 times slower (0.01 s to 0.33 s on a 10k-record
    # history; the views per grain hit their 5 s cap in a parallel test
    # run). run_start is a join for the same reason (a correlated subquery
    # beside the other joins).
    "sem_records": ("SELECT r.*, CASE WHEN l.played_s > 0 AND l.partial = 0 THEN 1 ELSE 0 END AS level_whole, "
                    "CASE WHEN json_extract_string(r.extra, '$.classification') IN ('e', 'R', 'b') THEN 1 ELSE 0 "
                    "END AS elite, TRY_CAST(json_extract_string(r.extra, '$.skill_id') AS BIGINT) AS skill_id, "
                    "TRY_CAST(json_extract_string(r.extra, '$.rank') AS BIGINT) AS skill_rank, "
                    "TRY_CAST(json_extract_string(r.extra, '$.max_rank') AS BIGINT) AS skill_max_rank, ru.run_start, "
                    "CASE WHEN r.kind IN ('step', 'skip') THEN r.guide WHEN r.t <= tl.t1 THEN tl.guide END "
                    "AS at_guide, "
                    "CASE WHEN r.kind IN ('step', 'skip') THEN r.step WHEN r.t <= tl.t1 THEN tl.step END AS at_step, "
                    "COALESCE(j.jump, 0) AS step_jump, CASE WHEN r.t <= tl.t1 THEN tl.instance END AS instance, "
                    "CASE WHEN df.rec_t IS NOT NULL THEN df.attackers ELSE da.death_attackers END AS death_attackers, "
                    "{ts:r.t} AS at_local, "
                    "{who} FROM records r "
                    "LEFT JOIN levels l ON l.level = r.level "
                    "ASOF LEFT JOIN timeline tl ON r.t > tl.t0 "
                    "LEFT JOIN (SELECT rec_id, CASE WHEN COALESCE(reason, '') <> 'pick' AND d BETWEEN 2 AND 25 "
                    "THEN d - 1 END AS jump FROM (SELECT rec_id, reason, step - LAG(step) OVER (PARTITION BY guide "
                    "ORDER BY t, rec_id) AS d FROM records WHERE kind = 'step' AND step IS NOT NULL)) j "
                    "ON j.rec_id = r.rec_id "
                    "LEFT JOIN (SELECT r2.rec_id, MIN(d.start_t) AS run_start FROM records r2 JOIN dungeon_runs d "
                    "ON r2.t BETWEEN d.start_t AND d.left_t GROUP BY r2.rec_id) ru ON ru.rec_id = r.rec_id "
                    # A death's pull size as the Recorder alone can say it: the
                    # hostile and neutral creatures seen in the 15 s before it,
                    # and its own likely killer. A join over the deaths only.
                    # The combat log's count wins when it matched the death
                    # (insights.death_attackers, the one rule).
                    "LEFT JOIN (SELECT rec_id, COUNT(DISTINCT npc) AS death_attackers FROM ("
                    "SELECT d.rec_id, u.npc_id AS npc FROM records d JOIN records u ON u.kind = 'unit' AND "
                    "u.t BETWEEN d.t - 15 AND d.t AND json_extract_string(u.extra, '$.reaction') IN ('h', 'n') "
                    "WHERE d.kind = 'death' UNION ALL SELECT rec_id, npc_id FROM records WHERE kind = 'death') "
                    "GROUP BY rec_id HAVING COUNT(DISTINCT npc) > 0) da ON da.rec_id = r.rec_id "
                    "LEFT JOIN (SELECT rec_t, MAX(attackers) AS attackers FROM death_fights GROUP BY rec_t) df "
                    "ON r.kind='death' AND r.t=df.rec_t"),
    # The XP bar's readings with the guide step of the interval each closes.
    "sem_xp": ("SELECT x.*, CASE WHEN x.t <= tl.t1 THEN tl.guide END AS guide, "
               "CASE WHEN x.t <= tl.t1 THEN tl.step END AS step, {ts:x.t} AS at_local, {who} FROM xp x "
               "ASOF LEFT JOIN timeline tl ON x.t > tl.t0"),
    "sem_activity": "SELECT a.*, {ts:a.t0} AS at_local, {who} FROM activity a",
    "sem_sessions": "SELECT *, {ts:start_t} AS at_local, {who} FROM sessions",
    # A zone record's time (stores.zone_time), kept by the prep as a `zone`
    # span: its detail is "zone|subzone".
    "sem_zone_time": ("SELECT s.*, NULLIF(split_part(s.detail, '|', 1), '') AS zone, {ts:s.t0} AS at_local, {who} "
                      "FROM spans s WHERE s.kind = 'zone'"),
    # trip_id: the trip around the run (its dungeon, the run starting inside it).
    "sem_dungeon_runs": ("SELECT d.*, (SELECT MIN(t.trip_id) FROM dungeon_trips t WHERE t.dungeon = d.name AND "
                         "d.start_t BETWEEN t.start_t AND t.end_t) AS trip_id, {ts:d.start_t} AS at_local, {who} "
                         "FROM dungeon_runs d"),
    "sem_dungeon_trips": "SELECT *, {ts:start_t} AS at_local, {who} FROM dungeon_trips",
    "sem_snapshots": "SELECT *, {ts:t} AS at_local, {who} FROM snapshots",
    # Altoholic's character sheet stats (DataStore_Stats), one row per save.
    "sem_char_stats": "SELECT *, {ts:t} AS at_local, {who} FROM char_stats",
    # ForeverDB's planner calibration: seconds per quest kill, one row per save and band.
    # ord: the rows in the order they were written (a save's bands in
    # order), so "the latest" of two rows of one save is one row whatever
    # order the table is read in.
    "sem_quest_kill_pace": ("SELECT *, ROW_NUMBER() OVER (ORDER BY t, band) AS ord, {ts:t} AS at_local, {who} "
                            "FROM quest_kill_pace"),
    # The combat log's own fights, one row per fight.
    # hp_start_band, power_start_band: a share at the pull in four bands
    # (under 50, 50-79, 80-99, full); the power's reads as readiness only for
    # mana (wowstats.fightmix.POWER).
    "sem_fights": ("SELECT *, {ts:t} AS at_local, {who}, CAST(ROUND(target_level) AS INTEGER) AS target_level_r, "
                   "CAST(ROUND(target_level) AS INTEGER) - level AS target_vs_char, "
                   "CASE WHEN hp_start_pct IS NULL THEN NULL WHEN hp_start_pct >= 100 THEN 'full' "
                   "WHEN hp_start_pct >= 80 THEN '80-99' WHEN hp_start_pct >= 50 THEN '50-79' ELSE 'under 50' END "
                   "AS hp_start_band, CASE WHEN power_start_pct IS NULL THEN NULL WHEN power_start_pct >= 100 "
                   "THEN 'full' WHEN power_start_pct >= 80 THEN '80-99' WHEN power_start_pct >= 50 THEN '50-79' "
                   "ELSE 'under 50' END AS power_start_band, "
                   "json_object('creatures', creatures, 'elites', elites, 'ranks_unknown', ranks_unknown, "
                   "'grouped', grouped, 'level_gap', level_gap, 'hp_start_pct', hp_start_pct, 'power_type', "
                   "power_type, 'power_start_pct', power_start_pct, 'gap_before_s', gap_before_s, 'finishers', "
                   "finishers, 'finisher_points', finisher_points, 'pet_present', pet_present, 'pet_kind', pet_kind, "
                   "'pet_hp_start_pct', "
                   "pet_hp_start_pct, 'pet_damage_share', pet_damage_share, 'pet_taken_share', "
                   "pet_taken_share, 'creature_hp', creature_hp, 'long_cooldown', long_cooldown, 'chain_id', chain_id, "
                   "'chain_len', chain_len, 'ready_stop', ready_stop, 'ready_stop_s', ready_stop_s, 'aoe_pull', "
                   "aoe_pull, 'role', role, 'heal_casts', heal_casts, 'heal_from_others', heal_from_others)"
                   "::VARCHAR AS "
                   "fight_context FROM fights"),
    # Kill speed per login span and level: the fights', else the Recorder's.
    "sem_kill_speed": "SELECT *, {ts:t} AS at_local, {who} FROM kill_speed",
    # The fights a gear effect is priced with (prep.fight_measures: one row).
    "sem_fight_measures": "SELECT *, {who} FROM fight_measures",
    # A lockout's time: its reset (Altoholic), else the last raid boss kill
    # (the Recorder's estimate, which has no reset time).
    "sem_lockouts": ("SELECT *, {ts:at_t} AS at_local, {who} FROM (SELECT *, COALESCE(expires_t, scan_t) AS at_t "
                     "FROM lockouts)"),
    # complete_t: the newest complete record of the quest between its accept
    # (any time before, when the accept wasn't seen) and its close.
    "sem_quests": ("SELECT *, {ts:at_t} AS at_local, {who} FROM (SELECT q.*, "
                   "COALESCE(q.closed_t, q.accepted_t) AS at_t, "
                   "COALESCE(q.quest_name, 'Quest ' || CAST(q.quest_id AS VARCHAR)) AS quest, "
                   "(SELECT MAX(c.t) FROM records c WHERE c.kind = 'complete' AND c.quest_id = q.quest_id "
                   "AND (q.accepted_t IS NULL OR c.t >= q.accepted_t) AND (q.closed_t IS NULL OR c.t <= q.closed_t)) "
                   "AS complete_t FROM quests q)"),
    "sem_gold_moves": "SELECT *, {ts:t0} AS at_local, {who} FROM gold_moves",
    "sem_gold_spend": "SELECT *, {ts:t} AS at_local, {who} FROM gold_spend",
    "sem_gold_ledger": "SELECT *, {ts:t} AS at_local, {who} FROM gold_ledger",
    "sem_auction_ledger": "SELECT *, {ts:t} AS at_local, {who} FROM auction_ledger",
    "sem_trainer_prices": ("SELECT *, ROW_NUMBER() OVER (ORDER BY t, source, spell_id) AS ord, {ts:t} AS at_local, "
                           "{who} FROM trainer_prices"),
    # Each interval between two XP records where the rested pool went down,
    # with the kill XP inside it outside dungeon trips (kill_xp) and inside
    # them (trip_kill_xp): what rested_per_kill_xp pairs.
    "sem_rested": ("SELECT x.t, x.level, x.zone, x.session_id, x.pr - x.r AS rested_used, "
                   "CAST((SELECT COALESCE(SUM(k.xp_reward), 0) FROM records k WHERE k.kind = 'kill' AND "
                   "k.dungeon_trip_id IS NULL AND k.t > x.pt AND k.t <= x.t) AS BIGINT) AS kill_xp, "
                   "CAST((SELECT COALESCE(SUM(k.xp_reward), 0) FROM records k WHERE k.kind = 'kill' AND "
                   "k.dungeon_trip_id IS NOT NULL AND k.t > x.pt AND k.t <= x.t) AS BIGINT) AS trip_kill_xp, "
                   "{ts:x.t} AS at_local, {who} FROM (SELECT t, level, zone, session_id, rested_xp AS r, "
                   "LAG(t) OVER (ORDER BY t) AS pt, LAG(rested_xp) OVER (ORDER BY t) AS pr FROM xp) x "
                   "WHERE x.pr > x.r"),
    # The loot with the record it came in: its trip, level and zone.
    "sem_loot": ("SELECT li.item_id, li.count AS n, li.t, li.rec_id, r.npc_id, r.dungeon_trip_id, r.level, r.zone, "
                 "r.session_id, "
                 "{ts:li.t} AS at_local, {who} FROM loot_items li JOIN records r ON r.rec_id = li.rec_id"),
    # The gear advice's upgrades (one row per item and source) with each
    # item's place in its slot among those wearable now: 1 is the biggest
    # gain. Rows of one item share its rank (same gain, same id).
    "sem_upgrades": ("SELECT u.*, CASE WHEN u.now = 1 THEN DENSE_RANK() OVER (PARTITION BY u.slot_name, u.now "
                     "ORDER BY u.gain DESC, u.item_id) END AS rank_now, {who} FROM upgrade_candidates u"),
    # The auction house scans (one row per item, house and scan day), each
    # with its house in one word and day_rank: 1 on the item's newest scan
    # day, whatever the house. The upgrades with an auction price (ah_upgrades).
    "sem_ah_prices": ("SELECT p.*, p.ruleset || ' ' || p.faction AS house, DENSE_RANK() OVER (PARTITION BY "
                      "p.item_key ORDER BY p.scan_day DESC) AS day_rank, {who} FROM ah_prices p"),
    "sem_ah_upgrades": "SELECT a.*, {who} FROM ah_upgrades a",
    # What the bags and the bank hold now, one row per item.
    "sem_inventory": "SELECT i.*, {who} FROM inventory i",
    # The worn items on the newest sheet, as the gear advice scores them.
    # weak_rank 1 is the item an upgrade replaces: the slot's only one, or
    # the weaker of two rings or trinkets (wowstats.gear.bis.bis_badge's rule).
    "sem_gear": ("SELECT *, ROW_NUMBER() OVER (PARTITION BY slot_name ORDER BY score ASC NULLS LAST, slot) "
                 "AS weak_rank, slot AS inv_slot, {who} FROM gear WHERE name IS NOT NULL"),
    # The level over time (the plan's review reads it): each XP bar reading
    # with its level and fraction, and the online time up to it; the
    # snapshots apart (source), with none. online_to_s: the timeline
    # intervals, in start order, up to the first one not ended by the
    # reading (a running total and the latest end so far per interval, the
    # last one ended by then found with an ASOF join). The fraction is
    # level + xp / xp_max in double precision, as the plan computed it.
    "sem_progress": (
        "SELECT p.*, {ts:p.t} AS at_local, {who} FROM ("
        "SELECT 'xp' AS source, ROW_NUMBER() OVER (ORDER BY x.t, x.rowid) AS reading, x.t, x.level, x.xp, x.at_ding, "
        "CASE WHEN x.xp_max <> 0 THEN x.level + COALESCE(x.xp, 0) / CAST(x.xp_max AS DOUBLE) "
        "ELSE CAST(x.level AS DOUBLE) END AS level_frac, COALESCE(o.online_to_s, 0) AS online_to_s FROM xp x "
        "ASOF LEFT JOIN (SELECT reach, MAX(online_to_s) AS online_to_s FROM (SELECT MAX(t1) OVER w AS reach, "
        "COALESCE(SUM(dur_s) OVER w, 0) AS online_to_s FROM timeline WINDOW w AS (ORDER BY t0, seg_id ROWS "
        "UNBOUNDED PRECEDING)) GROUP BY reach) o ON x.t >= o.reach WHERE x.level IS NOT NULL "
        "UNION ALL SELECT 'snapshot', ROW_NUMBER() OVER (ORDER BY s.t, s.rowid), s.t, s.level, s.xp, 0, "
        "CASE WHEN s.xp_max <> 0 THEN s.level + COALESCE(s.xp, 0) / CAST(s.xp_max AS DOUBLE) "
        "ELSE CAST(s.level AS DOUBLE) END, NULL FROM snapshots s WHERE s.level IS NOT NULL) p"),
    # Every character sheet the shipper sent (Syndicator's, wow-gear), one row
    # per item worn on it. changed: 1 when the inventory slot held another
    # item on the slot's previous sheet (a slot's first sheet is no change):
    # the gear history the sheets model counts.
    "sem_gear_sheets": ("SELECT g.*, CASE WHEN ROW_NUMBER() OVER w > 1 AND LAG(g.item_id) OVER w "
                        "IS DISTINCT FROM g.item_id THEN 1 ELSE 0 END AS changed, {ts:g.sheet_t} AS at_local, {who} "
                        "FROM gear_sheets g WINDOW w AS (PARTITION BY g.slot ORDER BY g.sheet_t, g.item_id)"),
    "sem_professions": "SELECT *, {who} FROM professions",
    "sem_quests_done": "SELECT *, {ts:seen_t} AS at_local, {who} FROM quests_done",
    "sem_route_position": "SELECT *, {who} FROM route_position",
    # The 0.7.0 data slice, unit 3: models over the tables prep 11 added. Each
    # is a view of its own, never a column added to an existing one: a kept
    # finding is tied to the model views it reads (wowstats.analysis.
    # definitions), so editing sem_loot or sem_zone_time would send every
    # per_level, per_zone and per_week finding to revalidate.
    #
    # The level records' played time (records.extra played_s): the game's
    # /played total at the ding, when the record carries it.
    "sem_dings": ("SELECT r.rec_id, r.t, r.level, r.zone, r.session_id, "
                  "TRY_CAST(json_extract_string(r.extra, '$.played_s') AS DOUBLE) AS played_total_s, "
                  "{ts:r.t} AS at_local, {who} FROM records r WHERE r.kind = 'level'"),
    # Each death to its revive (the prep's `dead` spans: detail is the
    # revive's how, NULL when none came), with the death record's level and
    # zone and the online seconds spent a ghost inside it (timeline ghost:
    # the position flag 32 after the release, so the run back).
    # revive_s is the online time inside the span (the timeline's intervals
    # from the death to the revive): a death at a logout keeps its span open
    # across the break, and its wall clock read 358,032 s for one death
    # (audit 2026-11-28).
    "sem_death_fights": ("SELECT d.*, to_json(d)::VARCHAR AS death_detail, {ts:d.rec_t} AS at_local, {who} "
                         "FROM death_fights d"),
    "sem_revives": ("SELECT s.t0 AS death_t, s.t1 AS revive_t, COALESCE(o.online_s, 0) AS revive_s, "
                    "s.detail AS how, s.session_id, "
                    "d.level, d.zone, COALESCE(g.ghost_s, 0) AS ghost_s, {ts:s.t0} AS at_local, {who} FROM spans s "
                    "LEFT JOIN (SELECT t, MIN(level) AS level, MIN(zone) AS zone FROM records WHERE kind = 'death' "
                    "GROUP BY t) d ON d.t = s.t0 "
                    "LEFT JOIN (SELECT s2.t0, SUM(tl.dur_s) AS ghost_s FROM spans s2 JOIN timeline tl ON tl.ghost = 1 "
                    "AND tl.t0 >= s2.t0 AND tl.t0 < s2.t1 WHERE s2.kind = 'dead' GROUP BY s2.t0) g ON g.t0 = s.t0 "
                    "LEFT JOIN (SELECT s3.t0, SUM(tl.dur_s) AS online_s FROM spans s3 JOIN timeline tl ON "
                    "tl.t0 >= s3.t0 AND tl.t0 < s3.t1 WHERE s3.kind = 'dead' GROUP BY s3.t0) o ON o.t0 = s.t0 "
                    "WHERE s.kind = 'dead'"),
    # The zone records' time (as sem_zone_time) cut at each ding: a span
    # over a level-up counts on both levels. A level's edges are the levels
    # table's dings (the previous level's ding to its own); a ding missing
    # (the Recorder off at it, no split) is the first record at the next
    # level, so the window stays closed: open, it took the whole history
    # (level 32 read 129,959 s against 9,756 s online, 2026-11-28). Only the
    # first level's start and the level in play's end stay open. No level
    # known: the span whole, level NULL.
    "sem_zone_levels": ("SELECT z.*, {ts:z.t0} AS at_local, {who} FROM (SELECT s.session_id, "
                        "NULLIF(split_part(s.detail, '|', 1), '') AS zone, lv.level, "
                        "GREATEST(s.t0, COALESCE(lv.start_t, s.t0)) AS t0, "
                        "LEAST(s.t1, COALESCE(lv.end_t, s.t1)) - GREATEST(s.t0, COALESCE(lv.start_t, s.t0)) AS dur_s "
                        "FROM spans s LEFT JOIN (SELECT l.level, "
                        "COALESCE(CASE WHEN LAG(l.level) OVER w = l.level - 1 THEN LAG(l.ding_t) OVER w END, "
                        "(SELECT MIN(r.t) FROM records r WHERE r.level = l.level)) AS start_t, "
                        "COALESCE(l.ding_t, (SELECT MIN(r.t) FROM records r WHERE r.level = l.level + 1)) AS end_t "
                        "FROM levels l WINDOW w AS (ORDER BY l.level)) lv "
                        "ON (lv.start_t IS NULL OR lv.start_t < s.t1) AND "
                        "(lv.end_t IS NULL OR lv.end_t > s.t0) WHERE s.kind = 'zone') z"),
    # A quest giver's window (offers), with taken: 1 when the character
    # accepted the quest at some point or it is known done.
    "sem_offers": ("SELECT o.*, CASE WHEN EXISTS (SELECT 1 FROM records r WHERE r.kind = 'accept' AND "
                   "r.quest_id = o.quest_id) OR EXISTS (SELECT 1 FROM quests_done d WHERE d.quest_id = o.quest_id) "
                   "THEN 1 ELSE 0 END AS taken, {ts:o.t} AS at_local, {who} FROM offers o"),
    "sem_quest_rewards": "SELECT q.*, {who} FROM quest_rewards q",
    # The loot an unfinished quest objective wanted (loot_items.wanted_quest_id).
    "sem_quest_loot": ("SELECT li.wanted_quest_id AS quest_id, li.item_id, li.count AS n, li.t, r.level, r.zone, "
                       "r.session_id, {ts:li.t} AS at_local, {who} FROM loot_items li JOIN records r "
                       "ON r.rec_id = li.rec_id WHERE li.wanted_quest_id IS NOT NULL"),
    # The loot at a vendor's price (item_values: the client's sell price,
    # never an auction price). value_copper NULL: no vendor price known.
    "sem_loot_value": ("SELECT li.item_id, li.count AS n, li.t, v.vendor_copper, li.count * v.vendor_copper "
                       "AS value_copper, r.dungeon_trip_id, r.level, r.zone, r.session_id, {ts:li.t} AS at_local, "
                       "{who} FROM loot_items li JOIN records r ON r.rec_id = li.rec_id "
                       "LEFT JOIN item_values v ON v.item_id = li.item_id"),
    "sem_flight_nodes": "SELECT f.*, {ts:f.first_known_t} AS at_local, {who} FROM flight_nodes f",
    # A flight, taxi to land, kept by the prep as a `taxi` span: its detail is
    # "from node>to node" (a flight with a node missing has no number there).
    "sem_flights": ("SELECT s.*, TRY_CAST(split_part(s.detail, '>', 1) AS INTEGER) AS from_node, "
                    "TRY_CAST(split_part(s.detail, '>', 2) AS INTEGER) AS to_node, {ts:s.t0} AS at_local, {who} "
                    "FROM spans s WHERE s.kind = 'taxi' AND s.dur_s > 0"),
    "sem_attunement_steps": "SELECT a.*, {who} FROM attunement_steps a",
    "sem_achievements_seen": "SELECT a.*, {ts:a.t} AS at_local, {who} FROM achievements_seen a",
    # The state history (wowstats.analysis.state). held_until_t: the year 2100
    # while in force, so `held_until_t > T` holds; change and window: a change
    # and its window as one text each, so a listing fits in six group-bys.
    "sem_state": ("SELECT s.*, ROW_NUMBER() OVER (ORDER BY s.from_t, s.kind, s.key, s.source, s.value) AS ord, "
                  "COALESCE(s.to_t, 4102444800.0) AS held_until_t, "
                  "CASE WHEN s.to_t IS NULL THEN 1 ELSE 0 END AS in_force, {ts:s.from_t} AS at_local, {who}, "
                  "ss.status AS source_status "
                  "FROM state s LEFT JOIN state_sources ss ON ss.kind = s.kind AND ss.source = s.source"),
    "sem_state_changes": ("SELECT c.*, c.kind || ':' || c.key AS kind_key, c.op AS change_op, "
                          "CASE WHEN c.op = 'first' THEN '(unknown)' ELSE COALESCE(c.old_label, '(absent)') END "
                          "|| ' -> ' || COALESCE(c.new_label, '(absent)') AS change_text, "
                          "CASE WHEN c.window_s > 0 THEN c.after_local || ' .. ' || c.seen_local ELSE c.seen_local "
                          "END AS window_text, TRY_CAST(c.old AS DOUBLE) AS old_num, TRY_CAST(c.new AS DOUBLE) AS "
                          "new_num, {ts:c.seen_t} AS at_local, {who} FROM state_changes c"),
    # XP by source on the level it filled: the records, the one that crossed
    # a ding as two rows, its part on the level before (records.xp_prev_level,
    # the bar's own cut) and the rest. Every record, so a level and zone the
    # Recorder saw with no paying record reads 0 XP, never unknown. bar_read:
    # 1 up to the newest bar reading, what the residual against the bar counts.
    "sem_xp_sources": ("SELECT r.* REPLACE (r.xp_reward - COALESCE(r.xp_prev_level, 0) AS xp_reward), "
                       "CASE WHEN r.t <= (SELECT MAX(t) FROM xp) THEN 1 ELSE 0 END AS bar_read FROM sem_records r "
                       "UNION ALL SELECT r.* REPLACE (r.level - 1 AS level, r.xp_prev_level AS xp_reward, "
                       "CASE WHEN l.played_s > 0 AND l.partial = 0 THEN 1 ELSE 0 END AS level_whole), "
                       "CASE WHEN r.t <= (SELECT MAX(t) FROM xp) THEN 1 ELSE 0 END FROM sem_records r "
                       "LEFT JOIN levels l ON l.level = r.level - 1 "
                       "WHERE r.kind IN ('kill', 'turnin', 'explore') AND r.xp_prev_level > 0"),
    # Before and after a dated change, from the Recorder alone: the kills
    # that paid XP and the seconds in combat, both outside instances, at the
    # character level of the change, each side of its window. With what was
    # killed on each side: the creatures' level range, their mean level
    # against the character's, and how many were elites (the kill record's
    # own rank), so two sides on other mobs don't read as one change's work.
    "sem_change_kills": (
        "WITH chg AS (" + _CHANGES + "), "
        "grp AS (SELECT session_id, t, TRY_CAST(json_extract_string(extra, '$.size') AS INTEGER) AS size "
        "FROM records WHERE kind = 'group' AND session_id IS NOT NULL), "
        "pk0 AS (SELECT r.t, r.level, r.npc_level, r.session_id, CASE WHEN json_extract_string(r.extra, "
        "'$.classification') IN ('e', 'R', 'b') THEN 1 ELSE 0 END AS elite FROM records r ASOF LEFT JOIN "
        "timeline tl ON r.t > tl.t0 WHERE r.kind = 'kill' AND r.xp_reward > 0 AND (r.t > tl.t1 OR tl.instance "
        "IS NULL)), "
        "pk AS (SELECT p.*, CASE WHEN g.size > 0 THEN 1 ELSE 0 END AS grouped FROM pk0 p ASOF LEFT JOIN grp g "
        "ON p.session_id = g.session_id AND p.t >= g.t), "
        # The matched fights (fights.matched, wowstats.fightmix) at the change's level, in the pet stratum
        # most of that level's matched fights are in: never a side with its pet against one without.
        "mf AS (SELECT f.t, f.t_end, f.level, f.dur_s, f.kills FROM fights f WHERE f.matched = 1 AND "
        "f.pet_present = (SELECT m.pet_present FROM fights m WHERE m.matched = 1 AND m.level = f.level "
        "GROUP BY m.pet_present ORDER BY COUNT(*) DESC, m.pet_present LIMIT 1)), "
        "mt AS (SELECT c.change_id, COUNT(*) FILTER (WHERE m.t_end < c.w0) AS matched_before, "
        "COUNT(*) FILTER (WHERE m.t > c.w1) AS matched_after, SUM(m.dur_s) FILTER (WHERE m.t_end < c.w0) AS "
        "matched_s_before, SUM(m.dur_s) FILTER (WHERE m.t > c.w1) AS matched_s_after, SUM(m.kills) FILTER "
        "(WHERE m.t_end < c.w0) AS matched_kills_before, SUM(m.kills) FILTER (WHERE m.t > c.w1) AS "
        "matched_kills_after FROM chg c JOIN mf m ON m.level = c.level GROUP BY c.change_id), "
        "ka AS (SELECT c.change_id, COUNT(*) FILTER (WHERE p.t < c.w0) AS kills_before, COUNT(*) FILTER "
        "(WHERE p.t > c.w1) AS kills_after, COUNT(*) FILTER (WHERE p.t >= c.w0 AND p.t <= c.w1) AS kills_in_window, "
        "MIN(p.npc_level) FILTER (WHERE p.t < c.w0) AS npc_level_min_before, "
        "MAX(p.npc_level) FILTER (WHERE p.t < c.w0) AS npc_level_max_before, "
        "MIN(p.npc_level) FILTER (WHERE p.t > c.w1) AS npc_level_min_after, "
        "MAX(p.npc_level) FILTER (WHERE p.t > c.w1) AS npc_level_max_after, "
        "ROUND(AVG(p.npc_level - p.level) FILTER (WHERE p.t < c.w0), 1) AS level_gap_before, "
        "ROUND(AVG(p.npc_level - p.level) FILTER (WHERE p.t > c.w1), 1) AS level_gap_after, "
        "COUNT(*) FILTER (WHERE p.t < c.w0 AND p.elite = 1) AS elite_before, "
        "COUNT(*) FILTER (WHERE p.t > c.w1 AND p.elite = 1) AS elite_after, "
        "COUNT(*) FILTER (WHERE p.t < c.w0 AND p.grouped = 1) AS grouped_before, "
        "COUNT(*) FILTER (WHERE p.t > c.w1 AND p.grouped = 1) AS grouped_after "
        "FROM chg c JOIN pk p ON p.level = c.level GROUP BY c.change_id), "
        "ca AS (SELECT c.change_id, SUM(GREATEST(0, LEAST(m.t1, c.w0) - m.t0)) AS combat_s_before, "
        "SUM(GREATEST(0, m.t1 - GREATEST(m.t0, c.w1))) AS combat_s_after FROM chg c JOIN timeline m "
        "ON m.level = c.level AND m.combat = 1 AND m.instance IS NULL GROUP BY c.change_id) "
        "SELECT c.*, COALESCE(ka.kills_before, 0) AS kills_before, COALESCE(ka.kills_after, 0) AS kills_after, "
        "COALESCE(ka.kills_in_window, 0) AS kills_in_window, ROUND(COALESCE(ca.combat_s_before, 0), 1) AS "
        "combat_s_before, ROUND(COALESCE(ca.combat_s_after, 0), 1) AS combat_s_after, "
        "ka.npc_level_min_before, ka.npc_level_max_before, ka.npc_level_min_after, ka.npc_level_max_after, "
        "ka.level_gap_before, ka.level_gap_after, COALESCE(ka.elite_before, 0) AS elite_before, "
        "COALESCE(ka.elite_after, 0) AS elite_after, COALESCE(ka.grouped_before, 0) AS grouped_before, "
        "COALESCE(ka.grouped_after, 0) AS grouped_after, COALESCE(mt.matched_before, 0) AS matched_before, "
        "COALESCE(mt.matched_after, 0) AS matched_after, mt.matched_s_before, mt.matched_s_after, "
        "CAST(mt.matched_kills_before AS BIGINT) AS matched_kills_before, "
        "CAST(mt.matched_kills_after AS BIGINT) AS matched_kills_after, "
        "CASE WHEN COALESCE(ka.kills_in_window, 0) = 0 AND COALESCE(ka.kills_before, 0) >= "
        + str(CHANGE_MIN_KILLS) + " AND COALESCE(ka.kills_after, 0) >= " + str(CHANGE_MIN_KILLS) +
        " THEN 1 ELSE 0 END AS comparable, {ts:c.w1} AS at_local, {who} "
        "FROM chg c LEFT JOIN ka ON ka.change_id = c.change_id LEFT JOIN ca ON ca.change_id = c.change_id "
        "LEFT JOIN mt ON mt.change_id = c.change_id"),
    # The same on the combat log's fights: the kills nobody helped with, of
    # normal creatures of one level, each side of the change.
    "sem_change_fights": (
        "WITH chg AS (SELECT c.*, (SELECT COUNT(*) FROM fights f WHERE f.t <= c.w1 AND f.t_end >= c.w0) AS "
        "fights_in_window FROM (" + _CHANGES + ") c), "
        "solo AS (SELECT fc.fight_t, f.t_end, fc.level AS npc_level, fc.kill_s, fc.hp_max, f.level AS char_level "
        "FROM fight_creatures fc "
        "JOIN fights f ON f.t = fc.fight_t WHERE fc.died = 1 AND fc.other_sources = 0 AND fc.kill_s > 0 AND "
        "fc.hp_max > 0 AND fc.rank = 'normal' AND fc.level IS NOT NULL) "
        "SELECT g.*, CAST(g.change_id AS VARCHAR) || ':' || CAST(g.npc_level AS VARCHAR) AS change_mob, "
        "CASE WHEN g.fights_in_window = 0 AND g.kills_before > 0 AND g.kills_after > 0 THEN 1 ELSE 0 END AS "
        "comparable, {ts:g.w1} AS at_local, {who} FROM (SELECT c.change_id, c.kind, c.key, c.key_label, "
        "c.change_text, c.source, c.w0, c.w1, c.window_s, c.level, c.fights_in_window, s.npc_level, "
        "COUNT(*) FILTER (WHERE s.t_end < c.w0) AS kills_before, COUNT(*) FILTER (WHERE s.fight_t > c.w1) AS "
        "kills_after, ROUND(COALESCE(SUM(s.kill_s) FILTER (WHERE s.t_end < c.w0), 0), 1) AS kill_s_before, "
        "ROUND(COALESCE(SUM(s.kill_s) FILTER (WHERE s.fight_t > c.w1), 0), 1) AS kill_s_after, "
        "CAST(COALESCE(SUM(s.hp_max) FILTER (WHERE s.t_end < c.w0), 0) AS BIGINT) AS hp_before, "
        "CAST(COALESCE(SUM(s.hp_max) FILTER (WHERE s.fight_t > c.w1), 0) AS BIGINT) AS hp_after, "
        "ROUND(AVG(s.npc_level - s.char_level) FILTER (WHERE s.t_end < c.w0), 1) AS level_gap_before, "
        "ROUND(AVG(s.npc_level - s.char_level) FILTER (WHERE s.fight_t > c.w1), 1) AS level_gap_after "
        "FROM chg c JOIN solo s ON TRUE GROUP BY ALL) g WHERE g.kills_before + g.kills_after > 0"),
    # A fight's creatures with the fight's level, zone and login span. solo:
    # it died and nobody else damaged it, the kills a kill time is read on.
    "sem_fight_kills": (
        "SELECT fc.fight_t, fc.idx, fc.npc_id, fc.level AS npc_level, fc.hp_max, fc.kill_s, fc.died, fc.kill_by, "
        "fc.rank, fc.damage, fc.damage_others, fc.other_sources, fc.damage_to_me, fc.kill_rec_id, "
        "CASE WHEN fc.kill_by = 'player' THEN 1 ELSE 0 END AS by_other, "
        "CASE WHEN fc.kill_by = 'player' AND COALESCE(k.xp_reward, 0) = 0 THEN 1 ELSE 0 END AS by_other_unpaid, "
        "CASE WHEN fc.died = 1 AND fc.other_sources = 0 AND fc.kill_s > 0 THEN 1 ELSE 0 END AS solo, "
        "f.level, f.zone, f.session_id, {ts:fc.fight_t} AS at_local, {who} FROM fight_creatures fc "
        "JOIN fights f ON f.t = fc.fight_t LEFT JOIN records k ON k.rec_id = fc.kill_rec_id"),
    # Pulls and the time between them, within a login span: the Recorder's
    # combat spans (basis recorder), and the combat log's fights (basis
    # combatlog). gap_s: from this pull's end to the next one's start, NULL
    # on the span's last pull.
    "sem_pulls": (
        "SELECT p.* EXCLUDE (gap), CASE WHEN p.gap IS NOT NULL THEN GREATEST(0, p.gap) END AS gap_s, "
        "{ts:p.t0} AS at_local, {who} FROM ("
        "SELECT 'recorder' AS basis, s.t0, s.t1, s.dur_s, s.session_id, CASE WHEN s.t0 <= tl.t1 THEN tl.level END "
        "AS level, CASE WHEN s.t0 <= tl.t1 THEN tl.zone END AS zone, LEAD(s.t0) OVER (PARTITION BY "
        "s.session_id ORDER BY s.t0, s.t1) - s.t1 AS gap FROM spans s ASOF LEFT JOIN timeline tl "
        "ON s.t0 >= tl.t0 WHERE s.kind = 'combat' AND s.session_id IS NOT NULL "
        "UNION ALL SELECT 'combatlog', f.t, f.t_end, f.dur_s, f.session_id, f.level, f.zone, LEAD(f.t) "
        "OVER (PARTITION BY f.session_id ORDER BY f.t) - f.t_end FROM fights f WHERE f.session_id IS NOT NULL) p"),
    # The damage taken, one row per fight, source and spell.
    "sem_damage_sources": (
        "SELECT d.fight_t, d.kind, d.npc_id, d.name, d.spell_id, d.spell, d.damage, d.hits, f.level, f.zone, "
        "f.session_id, {ts:d.fight_t} AS at_local, {who} FROM fight_damage_sources d JOIN fights f "
        "ON f.t = d.fight_t"),
    # The damage dealt, one row per fight and spell. all_damage: every row's
    # damage, the whole a spell's share is read against.
    "sem_fight_spells": (
        "SELECT s.*, CAST(SUM(s.damage) OVER () AS BIGINT) AS all_damage, f.level, f.zone, f.session_id, "
        "{ts:s.fight_t} AS at_local, {who} FROM fight_spells s JOIN fights f ON f.t = s.fight_t"),
    # The other players in the player's fights, one row per fight and player.
    "sem_fight_players": (
        "SELECT p.fight_t, p.player, p.side, p.affiliation, p.reaction, p.damage, p.died, f.level, f.zone, "
        "f.session_id, {ts:p.fight_t} AS at_local, {who} FROM fight_players p JOIN fights f ON f.t = p.fight_t"),
    # The spec each build read stands for now, with its evidence (state.spec_now).
    "sem_spec_now": "SELECT s.*, {ts:s.read_t} AS at_local, {who} FROM spec_now s",
}


# Three model views carry bundled reference data in their SQL, written when
# this module loads: the KB's reputation tiers and riding costs (static
# rules) and the class trainers' lists (data/class-reference.json). Their
# SQL is their definition: a reference that moves changes it, and the
# findings that read it revalidate (wowstats.analysis.definitions).

def _lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _kb_rule(name: str) -> dict | None:
    try:
        rules, _ = kbrules.load_rules(kbrules.rules_paths())
    except Exception:  # noqa: BLE001 - no readable KB: the views say unknown
        return None
    return rules.get(name)


# The game's reactions 4 (neutral) to 7 (revered), each with its tier's
# name in reputation.thresholds (the width of the tier, in points).
REP_TIERS = ((4, "neutral"), (5, "friendly"), (6, "honored"), (7, "revered"))


def _reps_sql() -> str:
    """sem_reps: each rep record, and each of Altoholic's reputation
    snapshots, with the online seconds since the faction's previous row of the
    same source (the window its gain was made in: NULL for the faction's
    first, and for an Altoholic row whose gain prep left out because the
    Recorder's rows cover it) and the points to the next tier, from the KB's
    reputation.thresholds (NULL below neutral, at exalted, or without the
    rule)."""
    widths = ((_kb_rule("reputation.thresholds") or {}).get("value") or {})
    edge, cases = 0, []
    for reaction, tier in REP_TIERS:
        w = widths.get(tier)
        if not isinstance(w, int) or w <= 0:
            cases = []
            break
        edge += w
        cases.append(f"WHEN {reaction} THEN {edge}")
    nxt = f"(CASE x.reaction {' '.join(cases)} END - x.rep_points)" if cases else "CAST(NULL AS BIGINT)"
    return ("SELECT x.*, CASE WHEN x.prev_t IS NULL OR (x.source = 'altoholic' AND x.rep_gained IS NULL) THEN NULL "
            "ELSE CAST((SELECT COALESCE(SUM(tl.dur_s), 0) "
            "FROM timeline tl WHERE tl.t0 >= x.prev_t AND tl.t0 < x.t) AS DOUBLE) END AS online_since_s, "
            f"{nxt} AS rep_to_next, " + "{ts:x.t} AS at_local, {who} FROM (SELECT r.*, LAG(r.t) OVER "
            "(PARTITION BY r.faction_id, r.source ORDER BY r.t, r.rec_id) AS prev_t FROM reps r) x")


RIDING_SKILL = 762
RIDING_TIERS = ("riding.apprentice", "riding.journeyman")


def _riding_sql() -> str:
    """sem_riding: one row per riding tier the KB has a sourced cost for,
    with the newest snapshot's money and the riding rank any read saw
    (wowstats.riding): the Recorder's skill records of the Riding line, and
    the riding spells spells_known lists known (Altoholic's spellbook, the
    Recorder's learn records). The Recorder misses a training it didn't see.
    book_rank: the rank Altoholic's spellbook alone shows (0 without one).
    gap_copper: what the training still needs, 0 once the rank is reached,
    NULL without a snapshot with money."""
    tiers = []
    for name in RIDING_TIERS:
        v = (_kb_rule(name) or {}).get("value") or {}
        if all(isinstance(v.get(k), int) for k in ("level", "skill", "training_copper")):
            tiers.append(f"({_lit(name)}, {v['level']}, {v['skill']}, {v['training_copper']})")
    rows = ", ".join(tiers) or "(NULL, NULL, NULL, NULL)"
    spell_rank = "CASE spell_id " + " ".join(f"WHEN {sp} THEN {rk}" for sp, rk in riding.SPELL_RANK.items()) + " END"
    return ("SELECT t.tier, t.tier_level, t.tier_skill, t.training_copper, m.money_copper, "
            "GREATEST(COALESCE(k.rank, 0), COALESCE(b.rank, 0), COALESCE(l.rank, 0)) AS riding_rank, "
            "COALESCE(b.rank, 0) AS book_rank, "
            "CASE WHEN GREATEST(COALESCE(k.rank, 0), COALESCE(b.rank, 0), COALESCE(l.rank, 0)) >= t.tier_skill "
            "THEN 0 WHEN m.money_copper IS NULL THEN NULL "
            "ELSE GREATEST(t.training_copper - m.money_copper, 0) END AS gap_copper, {who} "
            f"FROM (VALUES {rows}) t(tier, tier_level, tier_skill, training_copper) "
            "LEFT JOIN (SELECT money_copper FROM snapshots WHERE money_copper IS NOT NULL ORDER BY t DESC LIMIT 1) m "
            "ON TRUE LEFT JOIN (SELECT MAX(TRY_CAST(json_extract_string(extra, '$.rank') AS BIGINT)) AS rank "
            "FROM records WHERE kind = 'skill' AND TRY_CAST(json_extract_string(extra, '$.skill_id') AS BIGINT) = "
            f"{RIDING_SKILL}) k ON TRUE "
            f"LEFT JOIN (SELECT MAX({spell_rank}) AS rank FROM spells_known WHERE known = 1 "
            f"AND source = 'altoholic') b ON TRUE LEFT JOIN (SELECT MAX({spell_rank}) AS rank FROM spells_known "
            "WHERE known = 1 AND source <> 'altoholic') l ON TRUE WHERE t.tier IS NOT NULL")


def _class_spells_sql() -> str:
    """sem_class_spells: the character's class trainer ranks up to its level
    (class-reference.json, for its race), each with a status:

    - learned: spells_known has it (the Recorder's learn records,
      Altoholic's spellbook, or the player's cast of it in a logged fight),
      or a later rank of the same spell (a rank needs the one before);
      source says which of them showed this very rank;
    - talent: a rank of a talent's spell, no rank of it learned (the trainer
      shows it only with the talent);
    - missing: still to train. With Altoholic's spellbook (spells_known
      rows of source altoholic) the list is exact: every rank not known.
      Without it, the estimate: only ranks from a level above the one
      the Recorder started at, less the ones the combat log shows cast;
    - unknown: without Altoholic's spellbook, a rank from that level or
      below that no source shows: learned before the Recorder, or not,
      can't be told.
    - later: a rank from a level above the character's (what the next
      trainer visits teach).

    cost_copper and cost_from are the rank's price now and its basis from
    the prepared class_rank_prices (wowstats.spending.rank_prices, the
    chain gold_spend uses): nothing here prices a rank on its own.

    basis says which: altoholic (exact) or recorder (the estimate, from the
    Recorder's learn records and the combat log's casts).
    """
    classes = (classguide.reference().get("classes") or {})
    rows = []
    for cls in sorted(classes):
        spells = classes[cls].get("spells") or {}
        prev = {r["id"]: r.get("prev") for rs in spells.values() for r in rs}
        needs = classguide._needs(cls)
        for lv in sorted(spells, key=int):
            for r in spells[lv]:
                root, seen = r["id"], set()
                while prev.get(root) and root not in seen:
                    seen.add(root)
                    root = prev[root]
                rows.append("(" + ", ".join(_lit(x) for x in (
                    cls, r["id"], r.get("name"), r.get("rank") or 1, int(lv), int(r.get("races") or 0), root,
                    needs.get(r["id"]))) + ")")
    values = ", ".join(rows) or "(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)"
    race_bit = " ".join(f"WHEN {_lit(k)} THEN {v}" for k, v in sorted(classguide.RACE_BIT.items()))
    sky_bit = " ".join(f"WHEN {_lit(k)} THEN {v}" for k, v in sorted(classguide.SKYBORNE_BITS.items()))
    return (
        "WITH ref(cls, spell_id, spell, rank, spell_level, races, chain, needs_talent) AS "
        f"(VALUES {values}), "
        "me AS (SELECT (SELECT value FROM meta WHERE key = 'class') AS cls, "
        "(SELECT MAX(l) FROM (SELECT level AS l FROM records UNION ALL SELECT level FROM snapshots "
        "UNION ALL SELECT level FROM levels)) AS level_now, "
        "(SELECT level FROM records WHERE level IS NOT NULL ORDER BY t, rec_id LIMIT 1) AS recorder_level, "
        "CASE WHEN EXISTS (SELECT 1 FROM spells_known WHERE source = 'altoholic') THEN 'altoholic' "
        "ELSE 'recorder' END AS basis, "
        "(SELECT CASE lower(regexp_replace(value, '[^A-Za-z]', '', 'g')) "
        f"{race_bit} WHEN 'skyborne' THEN (SELECT CASE lower(value) {sky_bit} END FROM meta WHERE key = 'faction') "
        "END FROM meta WHERE key = 'race') AS race_bit), "
        # Every rank seen learned, with its chain and rank; Altoholic's spells
        # still to come (known 0) are not learned.
        "got AS (SELECT r.chain, MAX(r.rank) AS rank FROM spells_known k JOIN ref r ON r.spell_id = k.spell_id "
        "JOIN me ON r.cls = me.cls WHERE COALESCE(k.known, 1) = 1 GROUP BY r.chain), "
        # The price of each rank and its basis: wowstats.spending.rank_prices,
        # prepared (class_rank_prices).
        "SELECT c.*, CASE WHEN c.learned = 1 THEN 'learned' WHEN c.needs_talent IS NOT NULL AND c.chain_learned = 0 "
        "THEN 'talent' WHEN c.spell_level > c.level_now THEN 'later' "
        "WHEN c.basis = 'altoholic' OR c.spell_level > c.recorder_level THEN 'missing' "
        "ELSE 'unknown' END AS status, {who} "
        "FROM (SELECT ref.spell_id, ref.spell, ref.rank, ref.spell_level, p.copper AS cost_copper, "
        "CASE WHEN p.basis_kind <> 'none' THEN p.basis_kind END AS cost_from, me.level_now, "
        "ref.needs_talent, "
        "(SELECT k.source FROM spells_known k WHERE k.spell_id = ref.spell_id AND COALESCE(k.known, 1) = 1) "
        "AS source, me.recorder_level, me.basis, CASE WHEN got.rank >= ref.rank THEN 1 ELSE 0 END AS learned, "
        "CASE WHEN got.chain IS NOT NULL THEN 1 ELSE 0 END AS chain_learned FROM ref JOIN me ON me.cls = ref.cls "
        "AND (ref.races = 0 OR me.race_bit IS NULL OR "
        "(ref.races // me.race_bit) % 2 = 1) LEFT JOIN got ON got.chain = ref.chain "
        "LEFT JOIN class_rank_prices p ON p.spell_id = ref.spell_id) c")


VIEWS.update({"sem_reps": _reps_sql(), "sem_riding": _riding_sql(), "sem_class_spells": _class_spells_sql()})
CROSS_KEY = "cross_model_metrics"
# The views per grain (semantic.yaml `views`): per_level, per_session...,
# compiled from the metrics by view_sql and added beside VIEWS by prepare.
VIEWS_KEY = "views"
# The store models (semantic.yaml `store_models`): what a tool reads from the
# store itself rather than the prep (other players, the player's price scans,
# talents, the groups in a dungeon run). Each declares its relation's
# `columns`; `read` loads the rows the tool fetched for one answer into an
# in-memory DuckDB for that call only and runs the question there, with the
# same compiler and contract. Nothing is kept: no copy, no cache of rows,
# the store's own retention untouched (Battle.net's 30 days above all).
STORE_KEY = "store_models"
OURS = (CROSS_KEY, VIEWS_KEY, STORE_KEY)

# The fields a metric's metadata carries beside kind, unit and caveats: the
# caveats the compiler enforces instead of only printing (review 4, 2026-11-21).
# aggregation: how the rows become the number (max: the largest value in
# the group, for a per-item fact the model repeats on each of the item's rows;
# min: the smallest, a price's low or the first of a window; earliest: the
# value on the group's first row in time, as latest is on its last; count_distinct:
# how many different values, a player's days; top: the value on the slot's
# top row, its best upgrade or weakest worn item; median: the middle value, a
# pull's or a kill's seconds). time_meaning: what the model's
# `time` is for this metric. evidence_basis: how the number was obtained.
# eligibility: {where, means}, the rows every side of a two-sided metric reads
# (a predicate over the model's row; for a cross-model metric one per model).
# min_evidence: {count, at_least, means}: fewer observations in a row than
# at_least and the value is NULL, with the count beside it (<name>_evidence).
AGGREGATIONS = ("sum", "ratio_of_sums", "latest", "earliest", "endpoint_difference", "max", "min", "count_distinct",
                "top", "median")
TIME_MEANINGS = ("interval_start", "level_completion", "snapshot_observation", "quest_closure", "event")
EVIDENCE_BASES = ("observed", "reconstructed", "allocated", "inferred", "estimated")
FIELDS = ("aggregation", "time_meaning", "evidence_basis", "eligibility", "min_evidence")
# Two more, on the metrics that need them. needs_group: the dimensions a
# question must group by or pin to one value (=), else it is refused: a
# faction's standing "now" over every faction is one faction's, picked by
# the engine (it changed between two runs, semantic check 2026-11-29).
# decimals: the digits the value is shown with, where the rule below
# doesn't fit.
EXTRA = ("needs_group", "decimals")
# The owner's rule (2026-11-29): a ratio or a rate carries 2 decimals at
# most, a sum of measured seconds or yards 1, as the game shows them. A
# float sum's last digits change with the order its rows are read in; the
# rounded value doesn't.
RATIO_DECIMALS, SUM_DECIMALS = 2, 1


def decimals_of(m: dict) -> int | None:
    """The digits a metric's value is rounded to, None for one left as it
    is (a count, a time, a latest value)."""
    if m.get("decimals") is not None:
        return int(m["decimals"])
    if m["model"] == "cross" or m.get("calculated") or m.get("kind") in ("ratio", "derived") \
            or m.get("aggregation") == "ratio_of_sums":
        return RATIO_DECIMALS
    if m.get("aggregation") == "sum":  # measured seconds as the game shows a time; a score keeps its 2 digits
        return SUM_DECIMALS if m.get("unit") == "seconds" else RATIO_DECIMALS
    return None
_AGG_CALL = re.compile(r"\.(sum|count|nunique|mean|median|min|max|argmax|argmin)\(")


def _guide_intervals(con) -> None:
    """Coalesce adjacent (t0, t1] intervals with the same guide, step and instance.

    The record and XP views need only these three values from the immutable
    timeline. A position update can add an interval without changing any of them.
    Preserve gaps and the strict left boundary of the original ASOF join.
    """
    con.execute("CREATE TABLE _guide_intervals AS SELECT t0,t1,guide,step,instance FROM timeline LIMIT 0")
    types = [r[1] for r in con.execute("DESCRIBE _guide_intervals").fetchall()]

    def batches(cur):
        pending = []
        last_start = last_end = last = None
        while part := cur.fetchmany(4096):
            for start, end, guide, step, instance in part:
                state = (guide, step, instance)
                if last is not None and start == last_end and state == last:
                    last_end = end
                    continue
                if last is not None:
                    pending.append((last_start, last_end, *last))
                last_start, last_end, last = start, end, state
            if len(pending) >= 4096:
                yield pending
                pending = []
        if last is not None:
            pending.append((last_start, last_end, *last))
        if pending:
            yield pending

    with con.cursor() as cur:
        cur.execute("SELECT t0,t1,guide,step,instance FROM timeline ORDER BY t0")
        duck._insert(con, "_guide_intervals", types, batches(cur))


def prepare(con, tz: str | None = None, views: dict[str, str] | None = None) -> dict[str, str]:
    """Add the model's views to a DuckDB copy of the prep (before any query),
    then the views per grain compiled from them (view_sql), and return those.
    `views`: the views per grain another copy of the same tables compiled
    (they read the model views only, so the timezone doesn't change them):
    a query process (duckproc) takes its parent's rather than compiling them
    again, a second each."""
    zone = (tz or prep.base.TZ_NAME).replace("'", "''")
    _guide_intervals(con)
    for name, body in VIEWS.items():
        # Keep the canonical definitions and evidence dependencies on timeline.
        if name in ("sem_records", "sem_xp"):
            body = body.replace("ASOF LEFT JOIN timeline tl", "ASOF LEFT JOIN _guide_intervals tl")
        sql = re.sub(r"\{ts:([a-z_.0-9]+)\}", lambda m: f"timezone('{zone}', to_timestamp({m.group(1)}))", body)
        con.execute(f"CREATE VIEW {name} AS {sql.replace('{who}', _WHO)}")
    per = view_sql(con) if views is None else views
    for name, sql in per.items():
        con.execute(f"CREATE VIEW {name} AS {sql}")
    return per


def signature(con, models: dict | None = None) -> tuple:
    """The model's views' columns and types on this copy (or `models`'
    tables): all the compiler reads from it, so the key its output is
    cached under."""
    cur = con.cursor()
    return tuple((cfg["table"], tuple((c[0], c[1]) for c in cur.execute(f'DESCRIBE "{cfg["table"]}"').fetchall()))
                 for cfg in (spec() if models is None else models).values())


def view_sql(con) -> dict[str, str]:
    """Each view per grain as the SQL the compiler writes for its metrics at
    its entity (no limit, no parameters), for this copy's column types.
    Read from the state folder when the builder stored them (store_views:
    the compile costs 1.6 to 5.3 s in every new process), else compiled in
    memory. A request never writes them: a tool annotated read-only stays
    read-only (2026-12-01)."""
    return dict(_view_sql(signature(con)))


def views_kept(sig: tuple) -> Path | None:
    """Where the compiled views for `sig` are kept: the state folder of the
    process (WOW_STATE_DIR, else ANALYSIS_STATE_DIR), named by a hash of
    everything the compile reads: the column types, the package's own code
    and data files (semantic.yaml among them) and the libraries' versions.
    None: no state folder."""
    import hashlib

    d = _state_dir()
    if d is None:
        return None
    h = hashlib.sha256(repr(sig).encode())
    h.update(_code_hash().encode())
    return d / "cache" / f"views-{h.hexdigest()[:32]}.json"


def parts_kept() -> Path | None:
    """Where the compiled parts (_PARTS) are kept, as views_kept: their key
    holds the columns, so one file for every signature."""
    d = _state_dir()
    return None if d is None else d / "cache" / f"parts-{_code_hash()[:32]}.json"


def _state_dir() -> Path | None:
    import os

    d = (os.environ.get("WOW_STATE_DIR") or os.environ.get("ANALYSIS_STATE_DIR") or "").strip()
    return Path(d) if d else None


@functools.cache
def _code_hash() -> str:
    """The libraries' versions and the package's own code and data files: what a compile reads besides the
    columns. Once per process (the files don't change under it)."""
    import hashlib
    import importlib.metadata

    h = hashlib.sha256()
    for lib in ("duckdb", "ibis-framework", "sqlglot", "boring-semantic-layer"):
        h.update(f"{lib}={importlib.metadata.version(lib)}".encode())
    root = Path(__file__).resolve().parents[1]
    for f in sorted(p for p in root.rglob("*") if p.suffix in (".py", ".yaml") and p.is_file()):
        h.update(str(f.relative_to(root)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


# The signatures compiled or read in this process, for store_views.
_SEEN: dict[tuple, None] = {}


@functools.lru_cache(maxsize=8)
def _view_sql(sig: tuple) -> tuple:
    import json

    _SEEN[sig] = None
    kept = views_kept(sig)
    if kept is not None:
        # Named by everything the compile reads, so it holds what compiling
        # would give: no answer's input. Recorded, the store_views() after a
        # first build made every answer stale and rebuilt them all at once.
        try:
            with answerdeps.quiet():
                text = kept.read_text(encoding="utf-8")
            return tuple((str(a), str(b)) for a, b in json.loads(text))
        except (OSError, ValueError, TypeError):
            pass
    with calltrace.stage("sql_compile"):
        return _compile_views(sig)


def store_views() -> int:
    """Store the views this process compiled that the state folder doesn't
    hold yet (views_kept), for the next process to read. The builder calls
    it after a build (wowstats.prebuilt), the one place that writes the
    prepared answers; a request never does. Returns how many it wrote."""
    import json
    import os
    import tempfile
    import time

    wrote = _store_parts()
    for sig in list(_SEEN):
        kept = views_kept(sig)
        if kept is None or kept.is_file():
            continue
        out = _view_sql(sig)
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=kept.parent, prefix=".views-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(out, f)
                os.replace(tmp, kept)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            wrote += 1
            # Another release's views, not read for a week: gone.
            for old in kept.parent.glob("views-*.json"):
                if old != kept and time.time() - old.stat().st_mtime > 7 * 86400:
                    old.unlink(missing_ok=True)
        except OSError:
            pass  # compiled again by the next process
    return wrote


def _compile_views(sig: tuple) -> tuple:
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # BSL's own deprecation notes
        layer = Layer(sig=sig)
    out = []
    for name, v in views().items():
        c = layer.compile({"metrics": v["metrics"], "group_by": [v["entity"]], "where": v["where"]},
                          attrs=v["dimensions"], view=True, no_key=v["no_key"], zero=tuple(v["zero"]))
        if c["params"]:
            raise ValueError(f"view {name}: a view binds no value (its where tests for null only)")
        out.append((name, c["sql"]))
    return tuple(out)


def local(db, tz: str | None = None):
    """The layer and a read-only runner on an in-process DuckDB copy of a
    prep build, rows included: for a caller holding the SQLite build only
    (the seeded evaluation's facts, tests). The workspace keeps its own."""
    import warnings

    con = duck.mirror(db, TABLES)
    prepare(con, tz)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # BSL's own deprecation notes
        layer = Layer(con)
    return layer, duck.ReadOnlyDuck(con)


# Constants the model's prose names, filled in when it is read: one session
# rule for every text that states it (the descriptions said 330 s while a
# page counted 315, 2026-11-23).
PROSE = {"{SESSION_GAP_S}": lambda: str(int(timebounds.SESSION_GAP_S))}


def _filled(v):
    if isinstance(v, str):
        for k, f in PROSE.items():
            v = v.replace(k, f()) if k in v else v
        return v
    if isinstance(v, dict):
        return {k: _filled(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_filled(x) for x in v]
    return v


@functools.cache
def _file() -> dict:
    from boring_semantic_layer.io import read_yaml_file

    return _filled(read_yaml_file(str(MODEL_FILE)))


@functools.cache
def spec() -> dict:
    """semantic.yaml's models, as BSL reads them (our cross-model section left
    out), plus the measures the compiler adds: for a metric with eligibility,
    each measure it reads restricted to the eligible rows (`<measure>__for_<metric>`);
    for one with min_evidence, its evidence count (`<metric>__evidence`).
    Neither is in the catalogue: a caller can't name them."""
    models = _expand({k: v for k, v in _file().items() if k not in OURS})
    for name, m in (_file().get(CROSS_KEY) or {}).items():
        where = ((m.get("metadata") or {}).get("eligibility") or {}).get("where") or {}
        for model, pred in where.items():
            cfg = models[model]
            for base in re.findall(r"[a-z_][a-z0-9_]*", str(m.get("expr") or "")):
                if base in (cfg.get("measures") or {}):
                    _paired(cfg, name, f"_.{base}", pred)
    return models


def _expand(models: dict) -> dict:
    """A copy of the models with the compiler's own measures added (spec)."""
    models = copy.deepcopy(models)
    for cfg in models.values():
        for section in ("measures", "calculated_measures"):
            for name, m in list((cfg.get(section) or {}).items()):
                meta = m.get("metadata") or {}
                if meta.get("eligibility") and section == "calculated_measures":
                    m["expr"] = _paired(cfg, name, m["expr"], meta["eligibility"]["where"])
                elif meta.get("eligibility"):
                    # A measure written as a ratio of two aggregations: each reads the eligible rows.
                    m["expr"] = _with_where(m["expr"], meta["eligibility"]["where"])
                if meta.get("min_evidence"):
                    cfg["measures"][f"{name}__evidence"] = {
                        "expr": meta["min_evidence"]["count"], "description": f"{name}: its evidence count."}
    return models


@functools.cache
def store_spec() -> dict:
    """semantic.yaml's store models as BSL reads them (their `columns` left
    out), with the compiler's own measures added as in spec()."""
    return _expand({k: {f: v for f, v in cfg.items() if f != "columns"}
                    for k, cfg in (_file().get(STORE_KEY) or {}).items()})


def _paired(cfg: dict, metric: str, expr: str, pred: str) -> str:
    """`expr` (a calculated measure) reading `<m>__for_<metric>` instead of
    each measure m it names, a copy of m restricted to the rows `pred` holds:
    both sides of a ratio or difference count the same rows."""
    measures = cfg.setdefault("measures", {})
    calc = cfg.get("calculated_measures") or {}

    def swap(mo):
        base = mo.group(1)
        if base in calc:
            raise ValueError(f"{metric}: eligibility reads measures only, {base} is calculated")
        if base not in measures:
            return mo.group(0)
        part = f"{base}__for_{metric}"
        measures[part] = {"expr": _with_where(measures[base]["expr"], pred),
                          "description": f"{base}, the rows {metric} compares."}
        return f"_.{part}"

    return re.sub(r"_\.([a-z_][a-z0-9_]*)\b(?!\()", swap, expr)


def _with_where(expr: str, pred: str) -> str:
    """Each aggregation call of a measure's expression with `pred` added to
    its where: `_.x.sum()` -> `_.x.sum(where=(pred))`, an existing where kept
    and both required."""
    calls = list(_AGG_CALL.finditer(expr))
    if not calls:
        raise ValueError(f"no aggregation to restrict in {expr!r}")
    for m in reversed(calls):
        start = m.end()
        depth, i = 1, start
        while depth:
            depth += {"(": 1, ")": -1}.get(expr[i], 0)
            i += 1
        inner = expr[start:i - 1].strip()
        if not inner:
            new = f"where=({pred})"
        elif inner.startswith("where="):
            new = f"where=({pred}) & ({inner[6:]})"
        elif "where=" in inner:
            head, _, w = inner.partition("where=")
            new = f"{head}where=({pred}) & ({w})"
        else:
            new = f"{inner}, where=({pred})"
        expr = expr[:start] + new + expr[i - 1:]
    return expr


def check_metric(m: dict) -> None:
    """A metric's own fields, checked when the catalogue is built: a ratio or
    difference (two sides) has eligibility, an endpoint difference has
    min_evidence, and every value is one the compiler knows."""
    name = m["name"]
    if m.get("aggregation") not in AGGREGATIONS:
        raise ValueError(f"{name}: aggregation is one of {', '.join(AGGREGATIONS)}")
    tm = m.get("time_meaning")
    if not all(t in TIME_MEANINGS for t in (tm if isinstance(tm, list) else [tm])):
        raise ValueError(f"{name}: time_meaning is one of {', '.join(TIME_MEANINGS)}")
    if m.get("evidence_basis") not in EVIDENCE_BASES:
        raise ValueError(f"{name}: evidence_basis is one of {', '.join(EVIDENCE_BASES)}")
    two_sided = m["model"] == "cross" or m.get("calculated") or m["aggregation"] == "ratio_of_sums"
    el = m.get("eligibility")
    if two_sided and not (isinstance(el, dict) and el.get("where") and el.get("means")):
        raise ValueError(f"{name}: a metric read from two sides needs eligibility {{where, means}}")
    if m["model"] == "cross" and el and set(el["where"]) != set(m["models"]):
        raise ValueError(f"{name}: eligibility names a predicate for each of {', '.join(m['models'])}")
    ev = m.get("min_evidence")
    if m["aggregation"] == "endpoint_difference" and not ev:
        raise ValueError(f"{name}: an endpoint difference needs min_evidence")
    if ev and not (isinstance(ev, dict) and ev.get("count") and isinstance(ev.get("at_least"), int)
                   and ev["at_least"] >= 1 and ev.get("means")):
        raise ValueError(f"{name}: min_evidence is {{count, at_least, means}}")
    if ev and m["model"] == "cross" and ev["count"] not in m["of"]:
        raise ValueError(f"{name}: a cross-model metric's evidence count is one of the metrics it reads")
    need = m.get("needs_group")
    if need is not None and not (isinstance(need, list) and need and set(need) <= set(m["group_by"])):
        raise ValueError(f"{name}: needs_group lists dimensions of the metric")
    d = m.get("decimals")
    if d is not None and not (isinstance(d, int) and 0 <= d <= 2):
        raise ValueError(f"{name}: decimals is 0, 1 or 2")


_ARITH = (ast.Add, ast.Sub, ast.Mult, ast.Div)


def _cross_terms(name: str, expr: str, known: dict[str, str]) -> tuple[ast.expr, list[str]]:
    """A cross-model expression parsed and checked: metric names, numbers,
    + - * / and parentheses only. Returns the tree and the metrics it reads."""
    try:
        tree = ast.parse(expr, mode="eval").body
    except SyntaxError:
        raise ValueError(f"{name}: not an expression: {expr!r}") from None
    used: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in known:
                raise ValueError(f"{name}: {node.id!r} is not a metric of a model")
            used.append(node.id)
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, int | float):
                raise ValueError(f"{name}: only numbers as constants")
        elif isinstance(node, ast.BinOp):
            if not isinstance(node.op, _ARITH):
                raise ValueError(f"{name}: only + - * /")
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.USub):
                raise ValueError(f"{name}: only unary minus")
        elif not isinstance(node, ast.expr_context | ast.operator | ast.unaryop):
            raise ValueError(f"{name}: {type(node).__name__} is not allowed")
    used = list(dict.fromkeys(used))
    if len({known[u] for u in used}) < 2:
        raise ValueError(f"{name}: a cross-model metric reads metrics of two models at least")
    return tree, used


def _sql_of(node: ast.expr, col) -> str:
    """The checked expression as DuckDB SQL over the joined columns; a
    division by zero gives NULL, like the models' own ratios."""
    if isinstance(node, ast.Name):
        return col(node.id)
    if isinstance(node, ast.Constant):
        return repr(float(node.value)) if isinstance(node.value, float) else str(int(node.value))
    if isinstance(node, ast.UnaryOp):
        return f"(-{_sql_of(node.operand, col)})"
    a, b = _sql_of(node.left, col), _sql_of(node.right, col)
    if isinstance(node.op, ast.Div):
        return f"(CAST({a} AS DOUBLE) / NULLIF({b}, 0))"
    return f"({a} {dict(((ast.Add, '+'), (ast.Sub, '-'), (ast.Mult, '*')))[type(node.op)]} {b})"


def _listed(s: dict) -> tuple[list[dict], dict]:
    """The models' metrics and dimensions as written (catalogue)."""
    metrics, dims = [], {}
    for model, cfg in s.items():
        own = cfg.get("dimensions") or {}
        for name, d in own.items():
            e = dims.setdefault(name, {"name": name, "description": d.get("description"), "models": [],
                                       "entity": bool(d.get("is_entity")),
                                       "unit": (d.get("metadata") or {}).get("unit")})
            e["models"].append(model)
            if d.get("is_time_dimension"):
                e["grains"] = list(GRAINS)
        for section in ("measures", "calculated_measures"):
            for name, m in (cfg.get(section) or {}).items():
                meta = m.get("metadata") or {}
                metrics.append({"name": name, "model": model, "kind": meta.get("kind"), "unit": meta.get("unit"),
                                "description": m.get("description"), "caveats": meta.get("caveats"),
                                **{f: meta.get(f) for f in FIELDS}, "calculated": section == "calculated_measures",
                                **{f: meta[f] for f in EXTRA if meta.get(f) is not None},
                                "expr": m.get("expr"), "group_by": sorted(own)})
    return metrics, dims


@functools.cache
def catalogue() -> dict:
    """list_metrics' answer: every metric with its definition, the
    dimensions it can be grouped and filtered by, and the time grains."""
    s = {k: v for k, v in _file().items() if k not in OURS}  # as written: no generated parts
    metrics, dims = _listed(s)
    owner = {m["name"]: m["model"] for m in metrics}
    for name, m in (_file().get(CROSS_KEY) or {}).items():
        meta = m.get("metadata") or {}
        _, used = _cross_terms(name, str(m.get("expr") or ""), owner)
        if any(next(x for x in metrics if x["name"] == u).get("min_evidence") for u in used):
            raise ValueError(f"{name}: a cross-model metric can't read a metric with min_evidence")
        models = list(dict.fromkeys(owner[u] for u in used))
        shared = set.intersection(*(set(s[mo].get("dimensions") or {}) for mo in models))
        if m.get("dimensions"):
            shared &= set(m["dimensions"])
        metrics.append({"name": name, "model": "cross", "models": models, "of": used, "kind": meta.get("kind"),
                        "unit": meta.get("unit"), "description": m.get("description"),
                        "caveats": meta.get("caveats"), **{f: meta.get(f) for f in FIELDS}, "calculated": True,
                        **{f: meta[f] for f in EXTRA if meta.get(f) is not None},
                        "expr": m.get("expr"), "group_by": sorted(shared)})
    for m in metrics:
        check_metric(m)
    return {"metrics": metrics, "dimensions": sorted(dims.values(), key=lambda d: d["name"]),
            "grains": list(GRAINS), "ops": list(OPS)}


TYPES = ("INTEGER", "REAL", "TEXT")


@functools.cache
def store_catalogue() -> dict:
    """The store models' metrics and dimensions, checked as catalogue()'s
    (each metric's contract fields) and named apart from them: a name means
    one thing across both. list_metrics lists them; their tools read them
    (read), query_metric doesn't (no prep holds their rows)."""
    raw = _file().get(STORE_KEY) or {}
    for model, cfg in raw.items():
        cols = cfg.get("columns") or {}
        if not cols or any(t not in TYPES for t in cols.values()):
            raise ValueError(f"store model {model}: columns {{name: {' | '.join(TYPES)}}}")
    metrics, dims = _listed(raw)
    taken = {m["name"] for m in catalogue()["metrics"]}
    for m in metrics:
        if m["name"] in taken:
            raise ValueError(f"{m['name']}: a store metric's name is its own, not a prep metric's")
        m["source"] = "store"
        check_metric(m)
    return {"metrics": metrics, "dimensions": sorted(dims.values(), key=lambda d: d["name"]),
            "grains": list(GRAINS), "ops": list(OPS)}


def read(model: str, rows: list[dict], q: dict) -> dict:
    """A store model's question over `rows`, the relation a tool read from
    the store for this one answer (one dict per row, the model's `columns`):
    loaded into an in-memory DuckDB (locked down, as the prep's copy) for
    this call only, compiled and run as query_metric runs a question, and
    closed. No row limit but the rows given: the tool reads every key."""
    return read_many(model, rows, [q])[0]


def read_many(model: str, rows: list[dict], qs: list[dict]) -> list[dict]:
    """read's answer to each of `qs` over the one relation, loaded once
    (#752: the People tab mirrored the same rows into DuckDB five times)."""
    import sqlite3

    cfg = (_file().get(STORE_KEY) or {}).get(model)
    if cfg is None:
        raise QueryError(f"unknown store model {model!r}")
    cols = cfg["columns"]
    table = cfg["table"]
    db = sqlite3.connect(":memory:")
    con = None
    try:
        db.execute(f'CREATE TABLE "{table}" (' + ", ".join(f'"{c}" {t}' for c, t in cols.items()) + ")")
        db.executemany(f'INSERT INTO "{table}" VALUES (' + ",".join("?" * len(cols)) + ")",
                       [tuple(r.get(c) for c in cols) for r in rows])
        con = duck.mirror(db)
        models = {model: store_spec()[model]}
        layer = _store_layer(signature(con, models))
        out = []
        for q in qs:
            c = layer.compile(q, max_limit=max(len(rows), 1))
            out_cols, got, _ = duck.ReadOnlyDuck(con).run(c["sql"], max(len(rows), 1), c["params"])
            out.append({"columns": out_cols, "rows": [dict(zip(out_cols, r, strict=True)) for r in got],
                        "definitions": c["definitions"], "query": c["query"], "sql": c["sql"],
                        "params": c["params"]})
        return out
    finally:
        if con is not None:
            con.close()
        db.close()


@functools.lru_cache(maxsize=32)
def _store_layer(sig: tuple):
    """The layer for one store model at these column types: no rows in it
    (ibis' unbound tables), so caching it keeps nothing of the data."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # BSL's own deprecation notes
        return Layer(sig=sig, store=True)


# The units of a count a view may read as 0 where its model has no row (views' `zero`).
COUNT_UNITS = ("deaths", "fights", "kills", "records")


@functools.cache
def views() -> dict[str, dict]:
    """semantic.yaml's views per grain, checked: each metric can be grouped by
    the view's entity (else refused: a metric that can't be read at that
    grain is left out, never faked), each dimension belongs to one of the
    view's models, and the columns with what each one means. A metric's
    rules (eligibility, min_evidence, time_meaning) hold in the view: it is
    the same compiled measure."""
    cat = catalogue()
    by_name = {m["name"]: m for m in cat["metrics"]}
    dims = {d["name"]: d for d in cat["dimensions"]}
    out = {}
    for name, v in (_file().get(VIEWS_KEY) or {}).items():
        if not re.match(r"^per_[a-z_]{2,30}$", name) or name in VIEWS or name in TABLES:
            raise ValueError(f"view {name}: a name per_<grain>, not a table's or a model view's")
        entity, metrics = v.get("entity"), list(v.get("metrics") or [])
        if entity not in dims or entity == "time":
            raise ValueError(f"view {name}: entity {entity!r} is not a dimension (time has grains: query_metric)")
        if not metrics or len(set(metrics)) != len(metrics):
            raise ValueError(f"view {name}: a list of distinct metrics")
        models: set[str] = set()
        for n in metrics:
            m = by_name.get(n)
            if m is None:
                raise ValueError(f"view {name}: {n!r} is not a metric")
            if entity not in m["group_by"]:
                raise ValueError(f"view {name}: {n} can't be read by {entity}: leave it out")
            models.update(m.get("models") or [m["model"]])
        attrs = list(v.get("dimensions") or [])
        for a in attrs:
            if a not in dims or a in (entity, "time") or not models & set(dims[a]["models"]):
                raise ValueError(f"view {name}: dimension {a!r} isn't one of its models'")
        where = [dict(w) for w in v.get("where") or []]
        if any(w.get("op") not in ("is null", "is not null") for w in where):
            raise ValueError(f"view {name}: where tests for null only (a view binds no value)")
        no_key = v.get("no_key")
        if no_key is not None and not (isinstance(no_key, str) and _NAME.match(no_key)
                                       and not any(w.get("dimension") == entity for w in where)):
            raise ValueError(f"view {name}: no_key is a word, on a view that keeps the rows with no {entity}")
        for n in metrics:
            if not set(by_name[n].get("needs_group") or []) <= {entity}:
                raise ValueError(f"view {name}: {n} needs a group the view doesn't have: leave it out")
        cols = [{"name": entity, "description": dims[entity]["description"], "grain": True}]
        cols += [{"name": a, "description": dims[a]["description"]} for a in attrs]
        for n in metrics:
            m = by_name[n]
            cols.append({"name": n, **{k: m.get(k) for k in ("kind", "unit", "description", "caveats", *FIELDS)}})
            if m.get("min_evidence"):
                cols.append({"name": f"{n}_evidence", "unit": "observations",
                             "description": f"How many observations {n} rests on: below "
                                            f"{m['min_evidence']['at_least']} it is NULL (0: none, unavailable)."})
        zero = list(v.get("zero") or [])
        for n in zero:
            if n not in metrics or by_name[n]["model"] == "cross" or by_name[n].get("unit") not in COUNT_UNITS:
                raise ValueError(f"view {name}: zero lists the view's own counts only, not {n!r}")
        out[name] = {"name": name, "entity": entity, "description": v.get("description"), "metrics": metrics,
                     "dimensions": attrs, "where": where, "no_key": no_key, "zero": zero,
                     "models": sorted(models), "columns": cols}
    return out


def views_text() -> str:
    """The views per grain for the schema listing (analysis_brief section
    schema) and play_sql: read first, the prep's tables after them."""
    out = ["# Views per grain (governed: read these first)", "",
           "Compiled from the semantic layer's metrics, one row per key (no fan-out). Each metric column is the "
           "list_metrics metric of that name, its rules included: a ratio reads its eligible rows, a metric with "
           "min_evidence is NULL below it with <name>_evidence beside it, and NULL is unknown, never 0. Join "
           "them on their key (level, session_id, zone, dungeon, trip, guide, quest_id, death_t, week, slot, "
           "faction_id, node_id, npc_id) with each other or a raw table."]
    # Each column is described once, in the first view that has it: the
    # listing has to fit the schema section's first page (12,000 characters)
    # with the raw tables' heading after it, and per_session and per_zone
    # repeat most of per_level's columns.
    seen: set[str] = set()
    for v in views().values():
        out += ["", f"## {v['name']}: one row per {v['entity']}", v["description"] or ""]
        again = []
        for c in v["columns"]:
            if c["name"] in seen:
                again.append(c["name"])
                continue
            seen.add(c["name"])
            unit = f" ({c['unit']})" if c.get("unit") else ""
            out.append(f"- {c['name']}{unit}: {c['description']}")
        if again:
            out.append(f"- also, as described above: {', '.join(again)}")
    return "\n".join(out)


def view_reads(name: str) -> set[str]:
    """The model views (sem_*) a view per grain reads."""
    spec_ = spec()
    return {spec_[mo]["table"] for mo in views()[name]["models"]}


def relations_in(sql: str) -> set[str]:
    """The relations a query's text names: prep tables, model views (sem_*)
    and views per grain, string literals left out. For SQL no runner has
    read (a kept finding's); a runner's `last_read` is exact."""
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", re.sub(r"'(?:[^']|'')*'", "''", sql or "")))
    return {w for w in words if w in TABLES or w in VIEWS or w in views()}


def reads(names) -> set[str]:
    """The prep tables (wowstats.analysis.readable.TABLES) the relations `names` stand
    on, transitively: a prep table itself, a model view (sem_*) the tables
    and views its SQL names, a view per grain its models' views. The one
    dependency resolver: the run's coverage (drive._count_query), the
    judge's evidence test (verify.history_read) and the definition check
    (manifest.reads_scoring) all ask it, so a view declared in semantic.yaml
    is seen through everywhere (external review, 2026-11-22: each kept its
    own list of names, and none knew the per_* views). A name it doesn't
    know (a CTE, a store model) stands on nothing."""
    per = views()
    out: set[str] = set()
    seen: set[str] = set()
    todo = list(names)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        if n in TABLES:
            out.add(n)
        elif n in VIEWS:
            todo += relations_in(VIEWS[n]) - {n}
        elif n in per:
            todo += view_reads(n)
    return out


# Metric ids retired, to the one that holds the same definition, with what a
# new question reads instead. The one place a retired id is known: stored
# findings (their metric_query, their semantic_reads) read through
# kept_name(); a new question gets the error that names what to read.
_KILL_SPEED = ("renamed: quest_kill_pace_s is ForeverDB's quest-kill pace; kill speed is kill_speed_fight_s (the "
               "combat log's fights, also fight_seconds_per_kill) or kill_speed_combat_s (the Recorder's combat "
               "time, where no fight is)")
RETIRED = {
    # Every kill record, a third of which paid nothing on the owner's data:
    # "kills" read as kills that paid (audit 2026-11-28, owner 2026-11-29).
    "kills": ("kill_records", "kill_records counts every kill record (paid or not), paid_kills the kills that "
                              "paid XP"),
    # 0.13.5's seconds_per_kill was ForeverDB's quest objectives (now
    # quest_kill_pace_s); main then gave the name to the combat log's fights
    # (now fight_seconds_per_kill), which read empty without fights, so a
    # 0.13.5 client asking for 33.11 got nothing (regression check
    # 2026-11-29). A kept finding reads as its 0.13.5 quantity.
    "seconds_per_kill": ("quest_kill_pace_s", _KILL_SPEED),
    "seconds_per_kill_best": ("quest_kill_pace_s", _KILL_SPEED),
    # The blended kill speed of #386, split by its two clocks.
    "kill_speed_s": ("kill_speed_fight_s", _KILL_SPEED),
    "kill_speed_seconds": ("kill_speed_fight_seconds", _KILL_SPEED),
    "kill_speed_kills": ("kill_speed_fight_kills", _KILL_SPEED),
    # It tested xp_reward = 0, a value no kill record holds: 0 everywhere,
    # shown as "kills that paid nothing" beside 1,258 that did (semantic
    # check 2026-11-29).
    "zero_xp_kills": ("kills_without_xp", "kills_without_xp counts the kill records with no XP line (a kill that "
                                          "paid nothing has no xp_reward at all, never 0)"),
}


def kept_name(name):
    """A metric id as stored data names it, under today's id: a retired id
    becomes the metric with its definition. Stored data only: a new query
    with a retired id is refused (_metric)."""
    return RETIRED[name][0] if isinstance(name, str) and name in RETIRED else name


def _metric(name: str, cat: dict | None = None) -> dict:
    m = next((x for x in (cat or catalogue())["metrics"] if x["name"] == name), None)
    if m is None:
        if name in RETIRED:
            raise QueryError(f"metric {name!r} is retired: {RETIRED[name][1]}")
        raise QueryError(f"unknown metric {name!r}: list_metrics names them")
    return m


# The compiled models per column signature, shared by every Layer at it:
# {(sig, store): (the spec they were built from, BSL's models, {part: SQL})}.
# Building them (from_config, 0.3 s) and compiling a model's part (BSL's
# query and ibis' to_sql, 50 ms) depend on the column types and the
# question's shape only, never on rows: each page, tool and recheck built and
# compiled them again, 12,000 compiles in one test run (2026-11-22, the CI
# test job past its 20 minutes). A reloaded semantic.yaml (spec() made
# again) is a new entry.
_COMPILED: dict = {}
_COMPILED_MAX = 16  # signatures kept (one per schema in practice)
_PARTS_MAX = 4096  # parts kept per signature (one per question shape and model)
# The compiled parts, shared across signatures: a model aggregates its own
# table only (no join between models: each part is one model's aggregate),
# so its SQL depends on the spec, that table's columns and the question's
# shape, never on the other tables. A character's copy whose columns differ
# anywhere (a column one history lacks) is a signature of its own, and its
# every part was compiled again, 40 ms each (2026-12-09: 329 compiles, 28 s
# of a 134 s profiled build of one person; most are shapes of their own).
# {(store, model, table, its columns, shape): (spec, sql, floats)}; the
# bound is the per-signature parts' over every signature kept.
_PARTS: dict = {}
# compile's value tokens: random per process (a caller can't write one), the
# same for every compile in it, so a part compiled once serves the next
# question of that shape whatever its values.
_NONCE = secrets.token_hex(6)
# The compiled parts across processes (parts_kept): a plan's gathering
# compiled 67 parts in a new process, 4.6 s of 11.7 locally and ~3x that on
# the hosted server (2026-12-20), every restart. Stored by the builder with
# the views (store_views), read once by the next process (_load_parts), the
# value tokens written with a placeholder for this process' nonce.
_PARTS_IO = {"loaded": False, "stored": 0}
_PARTS_LOCK = threading.Lock()


def _tokens(nonce: str) -> tuple[str, str]:
    """compile's value tokens' fixed parts for `nonce`: the text's and the number's (sentinel)."""
    return f"wsq{nonce}", f"7{int(nonce, 16) % 10**12:012d}"


def _tuples(x):
    return tuple(_tuples(v) for v in x) if isinstance(x, list) else x


def _load_parts() -> None:
    """The parts a previous process stored (parts_kept), once per process."""
    import json

    with _PARTS_LOCK:
        if _PARTS_IO["loaded"]:
            return
        _PARTS_IO["loaded"] = True
        kept = parts_kept()
        if kept is None:
            return
        try:
            with answerdeps.quiet():  # named by everything the compile reads: no answer's input (_view_sql)
                text = kept.read_text(encoding="utf-8")
        except OSError:
            return
        s_tok, n_tok = _tokens(_NONCE)
        try:
            rows = json.loads(text.replace("@WSQ@", s_tok).replace("@NUM@", n_tok))
            for key, sql, floats in rows:
                key = _tuples(key)
                src = store_spec() if key[0] else spec()
                _PARTS.setdefault(key, (src, sql, frozenset(floats)))
        except (ValueError, TypeError, IndexError):
            return
        _PARTS_IO["stored"] = len(_PARTS)


def _store_parts() -> int:
    """The compiled parts for the next process (parts_kept) when this one compiled new ones: 1 when it wrote."""
    import json
    import os
    import tempfile

    kept = parts_kept()
    with _PARTS_LOCK:
        if kept is None or len(_PARTS) <= _PARTS_IO["stored"]:
            return 0
        rows = [[list(k), v[1], sorted(v[2])] for k, v in list(_PARTS.items())]
        n = len(rows)
    s_tok, n_tok = _tokens(_NONCE)
    text = json.dumps(rows, default=repr).replace(s_tok, "@WSQ@").replace(n_tok, "@NUM@")
    try:
        kept.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=kept.parent, prefix=".parts-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, kept)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError:
        return 0
    with _PARTS_LOCK:
        _PARTS_IO["stored"] = max(_PARTS_IO["stored"], n)
    return 1


def _compiled(sig: tuple, store: bool) -> tuple:
    import ibis
    from boring_semantic_layer import from_config

    src = store_spec() if store else spec()
    hit = _COMPILED.get((sig, store))
    if hit is not None and hit[0] is src:
        return hit
    types = {"BIGINT": "int64", "INTEGER": "int64", "DOUBLE": "float64", "VARCHAR": "string",
             "TIMESTAMP": "timestamp", "BOOLEAN": "boolean"}
    tables = {name: ibis.table({c: types.get(t, "string") for c, t in cols}, name=name) for name, cols in sig}
    # store: the store models whose tables `sig` names (read), else the prep's.
    models = {k: v for k, v in src.items() if v["table"] in tables} if store else src
    hit = (src, from_config(models, tables=tables), {})
    if len(_COMPILED) >= _COMPILED_MAX:
        _COMPILED.pop(next(iter(_COMPILED)), None)
    _COMPILED[(sig, store)] = hit
    return hit


class Layer:
    """The model compiled against one character's DuckDB copy (its column
    types), built once per signature (_compiled)."""

    def __init__(self, con=None, *, sig: tuple | None = None, store: bool = False):
        sig = sig if sig is not None else signature(con)
        self._src, self.models, _ = _compiled(sig, store)
        self._store, self._cols = store, dict(sig)
        self.cat = store_catalogue() if store else None

    def _one(self, model: str, measures: list[str], label: str, q: dict, values: list, attrs=()) -> tuple:
        """One model's part: its metrics aggregated to the question's
        group_by (and a view's dimensions this model has), filters on its own
        dimensions; columns named plainly. With the columns that are floats
        (the ones a rounding rule applies to)."""
        import ibis

        sem = self.models[model]
        own = set(sem.get_dimensions())
        missing = [d for d in q["group_by"] + [w["dimension"] for w in q["where"]] if d not in own]
        if missing:
            raise QueryError(f"{label} can't be grouped or filtered by {missing[0]!r}: "
                             f"its dimensions are {', '.join(sorted(own))}")
        filters = []
        for w, v in zip(q["where"], values, strict=True):
            if w["op"] in ("is null", "is not null"):
                filters.append({"field": w["dimension"], "operator": w["op"]})
            elif w["op"] in ("in", "not in"):
                filters.append({"field": w["dimension"], "operator": w["op"], "values": v})
            else:
                filters.append({"field": w["dimension"], "operator": w["op"], "value": v})
        # Parsed datetimes, never caller text: the compiler writes them as
        # timestamp literals. The edges are wowstats.timebounds' rule.
        for op, value in timebounds.range_edges(q["since"], q["until"]):
            filters.append({"field": "time", "operator": op, "value": value})
        kw = {"time_grain": GRAINS[q["grain"]]} if q["grain"] else {}
        dims = q["group_by"] + [a for a in attrs if a in own]
        table = self._src[model]["table"]
        key = (self._store, model, table, self._cols.get(table), tuple(dims), tuple(measures), repr(filters),
               repr(kw))
        if not _PARTS_IO["loaded"]:
            _load_parts()
        hit = _PARTS.get(key)
        if hit is not None and hit[0] is self._src:
            return hit[1], hit[2]
        try:
            with calltrace.stage("part_compile"):
                expr = sem.query(dimensions=dims or None, measures=measures,
                                 filters=filters or None, **kw).to_untagged()
                sql = str(ibis.to_sql(expr, dialect="duckdb"))
                floats = frozenset(n for n, t in expr.schema().items() if t.is_floating() or t.is_decimal())
            if len(_PARTS) >= _PARTS_MAX * _COMPILED_MAX:
                _PARTS.clear()
            _PARTS[key] = self._src, sql, floats
            return sql, floats
        except QueryError:
            raise
        except Exception as e:  # BSL's and ibis' own errors: the caller's mix doesn't fit the model
            raise QueryError(f"can't compile that: {str(e).splitlines()[0][:240]}") from None

    def compile(self, q: dict, attrs=(), view: bool = False, max_limit: int | None = None,
                no_key: str | None = None, exact: bool = False, zero: tuple = ()) -> dict:
        """The query checked and compiled: {sql, params, columns, definitions, query}.
        One model: its aggregate. Several: each model's aggregate, joined on
        the group_by columns (a full outer join, so a level with time but no
        kills keeps its row). For a view per grain (`view`): any number of
        metrics, no limit, and `attrs`, dimensions grouped in the models that
        have them and joined on group_by only (one value per key: the views'
        test checks no key comes out twice). `no_key`: the label a view
        shows its rows with no key under (per_zone's XP with no zone), where
        a NULL key would read as a row to skip. `exact`: the values before
        their rounding, for a check that works a ratio out again from its
        sides (tests/invariants/test_paired.py); no answer shown uses it.
        `zero`: a view's counts that read 0, not NULL, on a row their model
        has nothing at, when that model has rows at all (its source ran: a
        pull size with no death record had no death; with no record at all
        the count stays unknown)."""
        q = normalise(q, max_metrics=None if view else MAX_METRICS, cat=self.cat, max_limit=max_limit)
        cat = self.cat

        def _m(n: str) -> dict:
            return _metric(n, cat)

        metrics = [_m(n) for n in q["metrics"]]
        # A cross-model metric is computed after the join from the models'
        # own metrics: those go into their models' parts (unshown if not asked).
        # Each metric's parts, as (model, measure): a cross metric with
        # eligibility reads its terms' paired copies (spec), a metric with
        # min_evidence its evidence count too.
        def parts_of(m: dict) -> dict[str, tuple[str, str]]:
            if m["model"] == "cross":
                tag = f"__for_{m['name']}" if m.get("eligibility") else ""
                return {n: (_m(n)["model"], n + tag) for n in m["of"]}
            own = {m["name"]: (m["model"], m["name"])}
            if m.get("min_evidence"):
                own["__evidence"] = (m["model"], f"{m['name']}__evidence")
            return own

        by_model: dict[str, list[str]] = {}
        label: dict[str, str] = {}
        for m in metrics:
            for model, measure in parts_of(m).values():
                if measure not in by_model.setdefault(model, []):
                    by_model[model].append(measure)
                label.setdefault(model, m["name"])
        pinned = {w["dimension"] for w in q["where"] if w["op"] == "="}
        for m in metrics:
            miss = [d for d in m.get("needs_group") or [] if d not in q["group_by"] and d not in pinned]
            if miss:
                raise QueryError(f"{m['name']} is one {miss[0]}'s value: group by {miss[0]} or filter on one "
                                 f"(where {miss[0]} = ...)")
        for m in metrics:
            if m["model"] == "cross":
                bad = [d for d in q["group_by"] + [w["dimension"] for w in q["where"]] if d not in m["group_by"]]
                if bad:
                    raise QueryError(f"{m['name']} can't be grouped or filtered by {bad[0]!r}: its dimensions "
                                     f"(shared by {', '.join(m['models'])}) are {', '.join(m['group_by'])}")
        nonce = _NONCE
        params: dict[str, object] = {}
        tokens: dict[str, str] = {}

        def sentinel(v):
            key = f"p{len(params)}"
            params[key] = v
            if isinstance(v, str):
                tok = f"wsq{nonce}{key}"
                tokens[f"'{tok}'"] = f"${key}"
                return tok
            tok = int(f"7{int(nonce, 16) % 10**12:012d}{len(params):04d}")
            tokens[str(tok)] = f"${key}"
            return tok

        values = [[sentinel(x) for x in w["values"]] if "values" in w else sentinel(w["value"]) if "value" in w
                  else None for w in q["where"]]
        built = {model: self._one(model, ms, label[model], q, values, attrs) for model, ms in by_model.items()}
        parts = {model: sql for model, (sql, _) in built.items()}
        floats = {model: fl for model, (_, fl) in built.items()}
        for tok, ph in tokens.items():
            hits = [m for m, sql in parts.items() if tok in sql]
            if len(hits) != len(parts):
                raise QueryError("a filter value didn't reach the query (refused rather than run unfiltered)")
            parts = {m: sql.replace(tok, ph) for m, sql in parts.items()}
        def out(d: str) -> str:
            return q["grain"] if d == "time" else d

        dims = q["group_by"]
        names = list(parts)
        ctes = ",\n".join(f'm{i} AS (\n{parts[m]}\n)' for i, m in enumerate(names))
        def key(d: str, n: int) -> str:
            """Dimension d of the row joined so far from m0..m(n-1): the first
            model that has it. A sparse model (dungeon runs) leaves its own
            column NULL on the others' rows."""
            return f'COALESCE({", ".join(f"m{i}.{_q(d)}" for i in range(n))})' if n > 1 else f"m0.{_q(d)}"

        def col(d: str) -> str:
            c = key(d, len(names))
            if no_key and d != "time":
                c = f"COALESCE(CAST({c} AS VARCHAR), {_lit(no_key)})"
            # A day, week or month comes out as its first day: 2026-11-09, not a midnight timestamp.
            return f"CAST({c} AS DATE) AS {_q(out(d))}" if d == "time" else f"{c} AS {_q(out(d))}"

        def part_col(model: str, measure: str) -> str:
            return f"m{names.index(model)}.{_q(measure)}"

        sel = [col(d) for d in dims]
        columns = [out(d) for d in dims]
        for a in attrs:
            has = [i for i, mo in enumerate(names) if a in self.models[mo].get_dimensions()]
            cells = ", ".join(f"m{i}.{_q(a)}" for i in has)
            sel.append(f"{f'COALESCE({cells})' if len(has) > 1 else cells} AS {_q(a)}")
            columns.append(a)
        for m in metrics:
            p = parts_of(m)
            if m["model"] == "cross":
                tree, _ = _cross_terms(m["name"], m["expr"], {n: _m(n)["model"] for n in m["of"]})
                value = _sql_of(tree, lambda n, p=p: part_col(*p[n]))
            else:
                value = part_col(*p[m["name"]])
                if m["name"] in zero:
                    # 0 only when every count of the model is on a row the view has (none on an unknown key)
                    # and the model has rows at all (its source ran).
                    model, measure = p[m["name"]]
                    total, _ = self._one(model, [measure], m["name"], {**q, "group_by": [], "where": []}, [], ())
                    value = (f"COALESCE({value}, CASE WHEN EXISTS (SELECT 1 FROM {_q(spec()[model]['table'])}) "
                             f"AND (SELECT {_q(measure)} FROM ({total})) = (SELECT COALESCE(SUM({_q(measure)}), 0) "
                             f"FROM m{names.index(model)}) THEN 0 END)")
            # A float only: a count or a whole sum reads as it is (floats).
            digits = decimals_of(m)
            if digits is not None and not exact and (m["model"] == "cross"
                                                     or m["name"] in floats.get(m["model"], ())):
                value = f"ROUND({value}, {digits})"
            if m.get("min_evidence"):
                # Too few observations: NULL, never the number they happen to
                # give (one snapshot's difference with itself is 0), and the
                # count beside it says why. A cross-model metric counts one of
                # the metrics it reads, on the rows it reads.
                count = p[m["min_evidence"]["count"]] if m["model"] == "cross" else p["__evidence"]
                ev = f"COALESCE({part_col(*count)}, 0)"
                need = int(m["min_evidence"]["at_least"])
                sel.append(f"CASE WHEN {ev} >= {need} THEN {value} END AS {_q(m['name'])}")
                sel.append(f"{ev} AS {_q(m['name'] + '_evidence')}")
                columns.append(m["name"])
                columns.append(m["name"] + "_evidence")
                continue
            sel.append(f"{value} AS {_q(m['name'])}")
            columns.append(m["name"])
        frm = "m0"
        for i in range(1, len(names)):
            # On the keys of everything joined before, not m0's alone: a level
            # m0 lacks would otherwise match nothing in m2 and split in two
            # (review 2026-11-21, A).
            on = " AND ".join(f"{key(d, i)} IS NOT DISTINCT FROM m{i}.{_q(d)}" for d in dims) or "TRUE"
            frm += f" FULL OUTER JOIN m{i} ON {on}"
        # Then by every group_by not named: one row per group, so the order is
        # total. "-deaths" alone left tied zones in whatever order DuckDB's
        # threads handed them, and the lanes' fact pack (and its hash) with them.
        order = list(q["order_by"] or [])
        order += [(d, "asc") for d in dims if d not in {n for n, _ in order}]
        ob = ", ".join(f"{_q(out(n))} {d.upper()} NULLS LAST" for n, d in order)
        sql = f"WITH {ctes}\nSELECT {', '.join(sel)}\nFROM {frm}" + (f"\nORDER BY {ob}" if ob else "")
        if not view:
            sql += f"\nLIMIT {int(q['limit']) + 1}"  # one row past the limit: run() says `more` from it
        return {"sql": sql, "params": params, "columns": columns,
                "definitions": {m["name"]: {k: m[k] for k in ("kind", "unit", "description", "caveats", *FIELDS,
                                                             *EXTRA, "model", "models", "of", "expr") if k in m and (
                                    m["model"] == "cross" or k not in ("expr",))}
                                for m in metrics},
                "query": q}


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _scalar(v, what: str):
    if isinstance(v, bool) or v is None:
        raise QueryError(f"{what}: a number or a text")
    if isinstance(v, int):
        if abs(v) > 2 ** 62:
            raise QueryError(f"{what}: number too large")
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            raise QueryError(f"{what}: a finite number")
        return v
    if isinstance(v, str):
        if len(v) > MAX_TEXT:
            raise QueryError(f"{what}: text longer than {MAX_TEXT} characters")
        return v
    raise QueryError(f"{what}: a number or a text")


def _when(v, what: str) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v.isoformat()
    if not isinstance(v, str) or not _DATE.match(v):
        raise QueryError(f"{what}: a date, YYYY-MM-DD (or YYYY-MM-DDTHH:MM)")
    try:
        datetime.fromisoformat(v)
    except ValueError:
        raise QueryError(f"{what}: not a real date") from None
    return v


def normalise(q: dict, max_metrics: int | None = MAX_METRICS, cat: dict | None = None,
              max_limit: int | None = None) -> dict:
    """The query's shape checked, names against the closed lists: a QueryError
    says what's wrong. Values are only type-checked: they are bound later.
    max_metrics None: a view per grain's own compile, every metric it lists.
    cat: a store model's catalogue (read); max_limit: read's own row count."""
    if not isinstance(q, dict):
        raise QueryError("a query is an object: metrics, group_by, where, grain, order_by, limit")
    cat = cat or catalogue()
    known_m = {m["name"] for m in cat["metrics"]}
    known_d = {d["name"] for d in cat["dimensions"]}

    def names(v, what, known, cap):
        v = [v] if isinstance(v, str) else (v or [])
        if not isinstance(v, list) or len(v) > cap or not all(isinstance(x, str) for x in v):
            raise QueryError(f"{what}: a list of at most {cap} names")
        bad = [x for x in v if x not in known or not _NAME.match(x)]
        if bad and bad[0] in RETIRED:
            raise QueryError(f"{what}: {bad[0]!r} is retired: {RETIRED[bad[0]][1]}")
        if bad:
            raise QueryError(f"{what}: unknown {bad[0]!r} (list_metrics names them)")
        return list(dict.fromkeys(v))

    metrics = names(q.get("metrics"), "metrics", known_m, max_metrics or len(known_m))
    if not metrics:
        raise QueryError("metrics: at least one (list_metrics names them)")
    group = names(q.get("group_by"), "group_by", known_d, MAX_GROUP)
    grain = q.get("grain") or None
    if grain is not None and grain not in GRAINS:
        raise QueryError(f"grain: one of {', '.join(GRAINS)}")
    if grain and "time" not in group:
        group.append("time")
    if "time" in group and not grain:
        grain = "day"
    where = []
    raw = q.get("where") or []
    if not isinstance(raw, list) or len(raw) > MAX_WHERE:
        raise QueryError(f"where: a list of at most {MAX_WHERE} conditions")
    for i, w in enumerate(raw):
        if not isinstance(w, dict):
            raise QueryError(f"where[{i}]: an object {{dimension, op, value}}")
        d, op = w.get("dimension"), str(w.get("op") or "=").lower().strip()
        if d not in known_d or d == "time":
            raise QueryError(f"where[{i}]: dimension {d!r} unknown (time: use since and until)")
        if op not in OPS:
            raise QueryError(f"where[{i}]: op is one of {', '.join(OPS)}")
        c = {"dimension": d, "op": op}
        if op in ("in", "not in"):
            vals = w.get("values", w.get("value"))
            if not isinstance(vals, list) or not 0 < len(vals) <= MAX_IN:
                raise QueryError(f"where[{i}]: values is a list of 1 to {MAX_IN}")
            c["values"] = [_scalar(v, f"where[{i}]") for v in vals]
        elif op not in ("is null", "is not null"):
            c["value"] = _scalar(w.get("value"), f"where[{i}]")
        where.append(c)
    order = []
    for o in q.get("order_by") or []:
        name, desc = (o, False) if isinstance(o, str) else (None, False)
        if isinstance(o, str) and o.startswith("-"):
            name, desc = o[1:], True
        if isinstance(o, dict):
            name, desc = o.get("name"), str(o.get("dir") or "asc").lower() == "desc"
        out_names = {*metrics, *group, *([grain] if grain else [])}
        if name == grain:
            name = "time"
        if name not in out_names | {"time"}:
            raise QueryError(f"order_by: {name!r} is not a metric or group_by of this query")
        order.append((name, "desc" if desc else "asc"))
    top = max_limit or MAX_LIMIT
    limit = q.get("limit", top if max_limit else DEFAULT_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= top:
        raise QueryError(f"limit: 1 to {top}")
    return {"metrics": metrics, "group_by": group, "where": where, "grain": grain,
            "since": _when(q.get("since"), "since"), "until": _when(q.get("until"), "until"),
            "order_by": order, "limit": limit}


def run(layer: Layer, ro, q: dict, max_rows: int = MAX_LIMIT, exact: bool = False) -> dict:
    """Compile and run: rows plus the SQL, parameters and definitions. The SQL
    asks for one row past the limit, so `more` is true only when one exists.
    A metric with min_evidence gets an `evidence` entry: how many rows are
    measured, unknown (some evidence, not enough) and unavailable (none)."""
    # A reader of the app's own (not a caller's question) may ask for every
    # key: max_rows past MAX_LIMIT lifts the limit to it.
    c = layer.compile(q, max_limit=max_rows if max_rows > MAX_LIMIT else None, exact=exact)
    cols, rows, cut = ro.run(c["sql"], min(max_rows, c["query"]["limit"]), c["params"])
    out = {"columns": cols, "rows": [list(r) for r in rows], "more": cut, "sql": c["sql"], "params": c["params"],
           "definitions": c["definitions"], "query": c["query"]}
    evidence = {}
    for name, d in c["definitions"].items():
        ev = d.get("min_evidence")
        if not ev:
            continue
        i = cols.index(name + "_evidence")
        n = [r[i] or 0 for r in rows]
        evidence[name] = {"needs": ev["means"], "at_least": ev["at_least"],
                          "measured": sum(x >= ev["at_least"] for x in n),
                          "unknown": sum(0 < x < ev["at_least"] for x in n), "unavailable": sum(x == 0 for x in n),
                          "column": name + "_evidence"}
    if evidence:
        out["evidence"] = evidence
    return out


def rows(layer: Layer, ro, q: dict, max_rows: int = 100_000) -> list[dict]:
    """Every row of a question, as dicts: for the product's own readers (the
    brief's facts, the plan's inputs, the typed tools), which need all of a
    character's guide steps or quests where query_metric pages at
    MAX_LIMIT. Compiled exactly like query_metric (same metrics, rules and
    bound values), without the page limit; more than `max_rows` is refused
    rather than cut."""
    c = layer.compile(q, view=True)
    cols, got, cut = ro.run(c["sql"], max_rows, c["params"])
    if cut:
        raise QueryError(f"more than {max_rows} rows: group or filter further")
    return [dict(zip(cols, r, strict=True)) for r in got]


# The rows one read of Metrics.every takes before it goes on from the last
# key: semantic.rows' bound for the app's own readers.
EVERY_ROWS = 100_000


class Metrics:
    """One character's semantic layer over a DuckDB copy of its prep: the
    character's shared copy (`copy`), or a (layer, ro) pair of a test's own."""

    def __init__(self, layer, ro, copy=None):
        self.layer, self.ro, self.copy = layer, ro, copy

    def _run(self, q: dict, max_rows: int | None = None) -> dict:
        rows = () if max_rows is None else (max_rows,)
        if self.copy is not None:
            return self.copy.run(q, *rows)
        return run(self.layer, self.ro, q, *rows)

    def ask(self, **q) -> list[dict]:
        """One query_metric question's rows as dicts. Never cut unless it
        asks for a limit: a question that could have more rows than one
        answer pages with every()."""
        got = self._run({"limit": MAX_LIMIT, **q})
        if got["more"] and "limit" not in q:  # a limit asked for cuts on purpose
            raise RuntimeError(f"more than {MAX_LIMIT} rows for {q.get('group_by')}: page with every()")
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    def every(self, key: str, **q) -> list[dict]:
        """Every row of a question grouped by the numeric dimension `key`, in
        its order. One read: a reader of the app's own lifts query_metric's
        page limit (semantic.run's max_rows). It read MAX_LIMIT rows a page,
        and each page ran the whole grouped query again: 70 pages of the
        same 35,000 fights, twice, on the 703,150-event history, 7 of a
        rebuild's 52 s (#825). Past EVERY_ROWS it goes on from the last key."""
        out: list[dict] = []
        where = list(q.pop("where", None) or [])
        while True:
            after = [{"dimension": key, "op": ">", "value": out[-1][key]}] if out else []
            got = self._run({**q, "where": where + after, "order_by": [key], "limit": EVERY_ROWS}, EVERY_ROWS)
            out += [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]
            if not got["more"]:
                return out
