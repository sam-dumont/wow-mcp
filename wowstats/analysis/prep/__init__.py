"""Prep: one character's play history as SQLite tables, facts only.

The model driving the analysis (wowstats.analysis.drive) asks its own questions of these
tables. So they hold what the records say and neutral sums of it: when,
where, what kind of record, with which ids, and how long between records.
No record is grouped into a category that would answer a question before
it is asked (owner, 2026-11-18: "raw and aggregate data", the conclusions
are the model's). Every table and column is described in `dictionary`.

The temporary database is rebuilt from the stores. Small histories fit in
memory and large ones can spill to a SQLite file removed on close. Battle.net data (vm-wow, 30 days at
most by Blizzard's terms) stays out of it entirely, so it has no talents:
since 2026-11-20 they come from Battle.net's API only (no add-on).

The package: this module is the build (build, query, the walk in _first,
the stages a page build and the analysis copy share), with PREP_VERSION
and DISK_HISTORY_ROWS; the tables it fills live beside it: schema (the
dictionary and DDL), tables (sessions, levels, route, gear, quests),
gold, fields (the Recorder's `extra`), fights, dungeons and advice; base
holds the time zone and the small parsers. The names other code reads as
prep.X are re-exported here.
"""


from __future__ import annotations

import bisect
import calendar
import contextlib
import hashlib
import itertools
import json
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import wowstats.analysis.prep.base as B
from wowstats import (
    eventcache,
    forever,
)
from wowstats import quests as questsmod
from wowstats import timebounds as tb
from wowstats.analysis import activity
from wowstats.analysis.prep.advice import (
    _gear_fit,
    _held_cards,
    _scrub,
    _upgrades,
    advice_db,
    cards_alone,
    catalog_mark,
)
from wowstats.analysis.prep.base import (
    COMMON,
    DROP,
    OFFLINE_S,
    TRIP_GAP_S,
    TZ,
    TZ_NAME,
    _flt,
    _int,
    _iso,
    _json_list,
    _local,
    _on,
    norm,
)
from wowstats.analysis.prep.dungeons import (
    _achievements,
    _attunements,
    _dungeon_quest_marks,
    _dungeon_trips,
    _flight_nodes,
    _lockouts,
    _online,
    _online_in,
)
from wowstats.analysis.prep.fields import (
    CHAR_STATS,
    _altoholic_reps,
    _at_lookups,
    _char_stats,
    _level_then,
    _loot_wanted,
    _offers,
    _quest_kill_pace,
    _quest_rewards,
    _quest_text,
    _reps,
    _session_at,
    _spells_cast,
    _spells_known,
)
from wowstats.analysis.prep.fights import (
    AURAS_PARTIAL,
    OLDER_READER,
    FightStage,
    _death_fights,
    _fight_context,
    _fight_measures,
    _fight_pace,
    _fight_ranks,
    _fights,
    _kept_prefix,
    _kill_speed,
    own_fights,
)
from wowstats.analysis.prep.gold import (
    GOLD_SOURCES,
    NO_WINDOW,
    _ah,
    _gold_ledger,
    _gold_moves,
    _gold_spend,
    _inventory,
    _item_values,
    _ruleset,
    gold_source,
)
from wowstats.analysis.prep.schema import (
    COLUMN_OF,
    DICTIONARY,
    INT_COLS,
    KINDS,
    NAME_COLUMNS,
    NAMES_NOTE,
    _aggregates,
    _dictionary,
    _schema,
    schema_text,
)
from wowstats.analysis.prep.tables import (
    TRAVEL,
    _gear,
    _items,
    _level_starts,
    _levels,
    _quests,
    _route_position,
    _route_steps,
    _sessions,
    _snapshots,
    _trainer_prices,
    _who,
)
from wowstats.stores import (
    VL_PAGE,
    dedupe,
    event_seconds,
    parse_t,
    prepared_travel,
    record_id,
    record_order,
)

# At this size the SQLite prep and the DuckDB copy overlap during a rebuild.
DISK_HISTORY_ROWS = 100_000

# What the tables mean. Bump it in the same change as anything that makes a
# query give another answer on the same events: a table, column or unit, a
# gap or interval, the order rows are read in, a dedupe rule. A finding
# judged under another PREP_VERSION is shown "to revalidate" instead of
# being rechecked (wowstats.analysis.manifest). A pure refactor keeps it.
# 2: a zone record's time from the records' own times (stores.zone_time), not
# the shipper's duration_s; same-time records by chunk and index as numbers.
# 3: a taxi record's time from its land record (stores.taxi_time), not the
# shipper's duration_s, which a flight across two shipper runs lacked.
# 4: the gear in force picked like the page's (an exact sheet first, the
# items from the newest sheet with any); a snapshot whose id is its content
# (bags, quest sets) kept per observation time, so quest evidence keeps
# when it was first seen (evidence properties, tests/invariants/test_evidence.py).
# 5: levels gets its calendar time, offline time and longest silence (the
# view's calendar_s moved here); gear gets the worn items' score and fit for
# the spec the advice scores (seeded evaluation: offline_gap, wrong_spec_gear).
# 6: upgrade_candidates gets each item's BiS share and the worn one's (the
# page's "17% → 100% on your head"), its fit for the scored spec, and each
# source in the gear advice's words with its Wowhead page: the brief and the
# semantic layer's `upgrades` read them (decision data without play_sql).
# 7: levels.planned_s for a character the Recorder never saw uses the class
# and side its character sheets give (as meta does), not the median over
# classes.
# 8: upgrade_candidates gets the inventory slot its gain is measured in, so
# an item that fits both rings or trinkets is one row per slot it was
# measured against (the MCP's gear reads its numbers by item and slot).
# 9: quests gets `failed` (a fail record closes the quest) and the quests in
# the log accepted before tracking (objectives seen done, no accept): the
# plan's open quests read the quests model (semantic wave 3).
# 10: levels gets in_play (the level being played) and climb_kills and
# climb_quests (the split's counts, else the Recorder's records at that
# level): one population-labelled count for the page and the MCP (external
# review, 2026-11-22: 1,188 kills on the page, 1,262 in character_summary).
# 11: the Recorder fields already sent but only in records.extra get tables
# (the 0.7.0 data slice, unit 1): timeline's group, swimming, ghost and
# indoors state; reps, offers, quest_text, quest_rewards, spells_known,
# flight_nodes, attunement_steps, item_values, achievements_seen; and
# loot_items.wanted_quest_id.
# 12: xp.xp_gained from the bar's readings in order (xp_step), never the
# shipper's, which lost a step when a chunk was recovered after the ones
# that follow it; levels gets a row for every level from the lowest known
# to the one in play, a finished level with no split nor ding included.
# 13: levels gets in_level_s, the level in play's time so far (its Recorder
# sessions since the last ding): one metric for the page's hero line and the
# MCP's character_summary, which showed 2h26m and nothing (2026-11-23).
# 14: ah_prices (the Auctionator scans of the character's houses, the price
# list's read) and ah_upgrades (upgrade_candidates' items with their auction
# house price): "the cheapest upgrades on the AH" went unanswered (2026-11-24).
# 15: the data-gap check of 2026-11-24. levels: a level with no split or a
# partial one is timed from the game's /played at its two starts (Altoholic,
# the Recorder's dings: played_from), its XP the bar's size; a finished level
# with no ding has no longest silence (it ran to the last record). The walk
# forgets the zone at a logout. zone_time cuts the time in the air and the
# flicker out of zone time, records.zone_visit marks the arrivals
# (zone_visits). flight_nodes.known_now keeps each continent's newest list.
# 16: dungeon_trips' legs are NULL when the records didn't see them (no
# pickup step: pickup_s and travel_to_s; no hand-in after the run:
# travel_back_s and handin_s; a hand-in after the trip's end: handin_s), so
# a trip logged at the door no longer says it walked there in 0 s.
# 17: inventory, what the bags and the bank hold with counts (the newest
# wow-bags event per container, wowstats.gear.sheets.newest_bags): "how many X do
# I have" read nothing but item IDs (2026-11-25).
# 18: fights (the combat log's own fights, wow-fight) and kill_speed, its
# seconds per kill (else the Recorder's combat time over kills: basis);
# ForeverDB's planCalib table becomes quest_kill_pace, its median without the
# samples at the addon's 120 s cap (counted in capped), owner 2026-11-28:
# "kill speed" from quest ticks was no measure of kill speed.
# 19: a content id (Altoholic's modules and sheet, the PvP rank, quest kill
# pace) kept per observation time (stores.record_id): a state seen again
# later no longer erases its first sighting; and the state history
# (wowstats.analysis.state: state, state_changes, state_now, state_one,
# state_sources, state_by_session).
# 20: the level marks take Polestar's split dings, so a record before the
# Recorder's first mark gets its level from the split, not the next mark.
# 21: ForeverDB's talents and worn gear in the state history (source foreverdb).
# 22 (pre-release batch 1): a reading across a ding splits at the bar, the old
# bar's rest on the old level (xp_parts), the new bar's XP on the new one; and
# a taxi span with its landing lost closes at the first grounded record
# (stores.GROUNDED: a position, a kill, a quest; a combat start), not at the next landing.
# 23 (pre-release batch 2): kill_speed's recorder basis divides by the kills
# that paid XP, the same kills the fights count (every kill record was 3,513
# against 2,291 that paid, audit 2026-11-28), and one rule for the zone at a
# time (the last zone record's).
# 24 (ETL check of 2026-11-29, main against v0.13.5 on real rows): the subzone
# is the last zone record's, never a map name stamped on another record; a
# zone record that names a building reads its map's zone (zone_place); a
# flicker moves no place; agg_hour's positions by the local hour; a flight's
# end is stores.taxi_time's for the timeline and the zone spans alike; a
# counted bag read stands over an uncounted one of its time (state);
# state_by_session carries from_t.
# also 24: the fight's detail (wow-fight read by the shipper's reader 2): fights
# gets the pull-level columns (absorbs, heals, lowest health, attackers, the
# others' damage and the player's share, the opener, PvP), and fight_spells,
# fight_damage_sources, fight_creatures (each killed creature joined to the
# Recorder's kill record: its XP and the game's own rank), fight_players,
# fight_auras and fight_deaths hold its rows.
# also 24 (ETL verdict of 2026-11-29): a fight's ratios and rates are worked
# out here from its own counts, at 2 decimals at most (own_share, dps_active,
# dps_fight, target_level, hp_ratio), none read as a float a store carried:
# VictoriaLogs handed 0.9518 back as 0.9518000000000001. Two copies of one
# record level on time and rev stand by what they hold (stores.stands_over).
# 25 (semantic check of 2026-11-29): a record that crossed a ding carries the
# part of its XP that filled the level before (records.xp_prev_level, the
# bar's own cut: quest XP sat on the next level and 5 levels read a negative
# residual); xp.at_ding marks the point the series adds at a ding, which is
# no reading; kill_speed's recorder basis reads outside instances on both
# sides; a level in play counts the kills that paid; state gets spec_now (the
# build read, its source's status and the talent spells learned since).
# 26 (the owner's chain rule, 2026-11-30): spells_known takes the combat
# log's word after the Recorder's and Altoholic's: a spell the player cast in
# a logged fight is known (source combatlog), so a rank learned with the
# Recorder off no longer reads missing once it was cast.
# 27 (analyst A/B of 2026-11-30): a ride is a boat, zeppelin or tram of
# Polestar's TravelData (_rides: the flag raised at a dock to the route's
# other end, and the tram, which raises no flag, from the positions at its
# two stations); the timeline names it (ride_route, ride_began). Every other
# ride flag stays a record and is no ride in the timeline, the spans, ride_s
# or rides. The owner's 430 flags (4 h) held 13 crossings: the rest were
# stops in fights.
# 28 (the owner on the gold rate, 2026-11-30; 26 on its own branch): gold_spend, the spending the
# records price (training, derived from the bundled trainer tables) and the
# flights, unpriced; a purse move carries its session, what was spent in it,
# the income that makes, who read each end, and other_copper is what no
# record names with that spending counted.
# 29 (the owner's split pull, 2026-11-30): a fight or lone death an older
# reader of the shipper sent that starts inside a fight a newer reader sent
# is left out (superseded): the newer reader read those lines as part of its
# fight, so the older row is a second half no reader sends again.
# also 29 (A/B of 2026-11-30: the trainer tables are Classic's, the purse fell
# 0.6 of them): gold_spend counts the purse's own fall around a trainer
# visit, or the table's price times what those visits paid of it, and
# keeps the table's price apart (table_copper, basis_kind).
# 30 (the owner, 2026-11-30: "we need to find that"): trainer_prices, what a
# trainer's window asked the character per spell (ForeverDB's trainerPrices,
# the Recorder's trainer record); a class spell's table price is Forever's
# list price where the bundled list has it, and gold_spend counts the game's
# own price, then the list's, before any estimate from Classic's table.
# 31 (30 Nov, one price chain): class_rank_prices, every rank of the class
# priced now by wowstats.spending.rank_prices (sem_class_spells and
# class_guide read it); trainer_prices keeps a ForeverDB save only when it
# follows this character's own class trainer visit; the list share is
# taken over the character's newest window prices everywhere; Binding Heal
# and the other ranks the client doesn't teach left the class reference.
# 32 (the owner on kill speed, 2026-11-30: "pulling 3 vs 1 is not the same"): each fight carries what
# makes it comparable (wowstats.fightmix): the player's and the pet's state at the pull and the end, the
# seconds since the fight before, grouped (combat log, then the Recorder), elites, the level gap and its
# con band, creatures already hurt, aura counts and matched; fight_creatures their health and power at
# their first line; kill_speed its mix counts, over its fights or the Recorder's paid kills.
# 33 (the owner, 30 Nov: "Yeah go"): long_cooldown, long_cooldowns and
# long_cooldown_why per fight, from the client's SpellCooldowns
# (data/spell-cooldowns.json); and levelling pace (the owner: chain pulls,
# AoE, healing): HEAL_COLS and PACE_COLS.
# 34 (the analysis lanes, 2026-12-01): upgrade_candidates.drop_kills, the
# kills a drop's chance was measured over, for the gear lane's caveat.
# 35 (the effects review, 2026-12-02): fight_measures, the character's fights at its newest level with
# any, what the gear score prices a when-struck or on-use defensive effect with (wowstats.itemeffects).
# 36 (levelling weights, issue #491): below 60 gear and upgrade_candidates score,
# share and fit with our levelling table (wowstats.levelweights) for the 22
# modelled specs, not ForeverDB's one Leveling table.
# 37 (#510): a worn random-suffix base is told by the item table, not its name.
# 38 (#508): ForeverDB's worn items by name; kill speed changes, one per change and window.
# 39 (#504): death_fights, the combat log's killer and the boss per death.
# 40: every spec uses the same level-aware scoring profiles in stored gear and upgrade facts.
# 41: rebuild the combined scoring and combat evidence when upgrading from either wave.
# 42: AH shopping gains use only partners the character already holds.
# 43: gold_ledger (ForeverDB_Helper's money ledger, by source, each change in
# its purse move) and auction_ledger (ForeverDB's auction mail); gold_moves
# carries what the ledger saw in each move.
# 44: gold_moves.mail_in_copper, the mail and auction money the gold rates leave out.
# 45: death_fights.attackers counts each creature that hit the player, not distinct creature ids.
# 46: prepared gear gains price set thresholds against the actual equipped items.
PREP_VERSION = 46


# Rows per VictoriaLogs request for the analysis' read of one character's
# whole history, when the event cache can't answer it (stores.Store.vl
# answers a one-character query from wowstats.eventcache, read in pages of
# this size, stores.VL_PAGE): small pages keep each request's memory on the
# server small (a VictoriaLogs with a 1 GiB limit was OOM-killed, 2026-11-18).
def query(store, stream: str, char: str) -> list[dict]:
    """Every event of the character the analysis reads (other players, auction
    scans and raw combat log lines are left out), one character and one
    small page at a time."""
    names = sorted({char, char.replace("-", " ")})
    cf = "char:in(" + ", ".join(json.dumps(n) for n in names) + ")"
    return store.vl(f"{stream} {cf} -feed:wow-player -feed:wow-prices -feed:wow-combatlog", limit=VL_PAGE)


# What the coverage reads (coverage_facts): the Recorder's records, Polestar's
# level splits, the character sheets' /played and the fights.
COVERAGE_FEEDS = ("wow-recorder", "wow-level", "wow-character", "wow-fight")


def coverage_events(store, stream: str, char: str) -> list[dict]:
    """The character's events coverage_facts reads, borrowed from the cache
    as source_events' are: the analysis input's four feeds of them."""
    names = sorted({char, char.replace("-", " ")})
    cf = "char:in(" + ", ".join(json.dumps(n) for n in names) + ")"
    feeds = "feed:in(" + ", ".join(json.dumps(f) for f in COVERAGE_FEEDS) + ")"
    with eventcache.borrow_raw_rows():
        return store.vl(f"{stream} {cf} {feeds}", limit=VL_PAGE)


def _layer_s(v: float | None) -> float | None:
    """A sum of seconds as the layer gives it (semantic.decimals_of: one
    decimal): DuckDB's ROUND, the double's exact value half away from zero
    (12.85 is 12.8499... and reads 12.8; 12.25 reads 12.3)."""
    if v is None:
        return None
    from decimal import ROUND_HALF_UP, Decimal

    return float(Decimal(v).quantize(Decimal("0.1"), ROUND_HALF_UP))


def coverage_facts(rows: list[dict], char: str) -> dict:
    """What the coverage footnote (wowstats.coverage) reads of the analysis
    copy, from the events themselves and without building it: the 2026-12-18
    release's first footnote built the whole copy for these few rows (27 of
    a 40 s answer). The tables' own code makes them, on just their inputs:
    - spans: each session's (start_t, end_t), the sessions table's;
    - levels: [(level, ding_t, recorder_missed_s, kills)], the levels
      table's (_levels, its calendar from the sessions, the records' levels
      and the timeline's time per level, the walk's rules);
    - fights: [(t, t + dur_s, unparsed, layout)] per fight start and layout;
    - kills: each Recorder kill record's time, oldest first.
    The parity with the copy's layer is tested (tests/test_coverage_facts.py)."""
    char = norm(char)
    rows = [r for r in dedupe(rows) if norm(r.get("char", "")) == char]
    rec, times, other_feeds = _feeds(rows, _in_order(rows))
    sess_of = _sessions_of(times)
    spans = _session_spans(times, sess_of)
    marks = _level_marks(rec, other_feeds)
    mark_t = [m[0] for m in marks]
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA foreign_keys=OFF")
        _schema(db)
        lv_of = [_level_at(marks, mark_t, t) for t in times]
        db.executemany("INSERT INTO records (rec_id, t, session_id, level, kind) VALUES (?,?,?,?,?)",
                       [(i, times[i], sess_of[i], lv_of[i], r.get("kind") or "") for i, r in enumerate(rec)
                        if r.get("kind") != "pos"])
        db.executemany("INSERT INTO sessions (session_id, start_t, end_t) VALUES (?,?,?)",
                       [(sid, a, b) for sid, (a, b) in enumerate(spans)])
        # The walk's timeline (_interval): each record to the next one of its session, at the record's level.
        db.executemany("INSERT INTO timeline (session_id, t0, t1, dur_s, level) VALUES (?,?,?,?,?)",
                       [(sess_of[i], times[i], times[i + 1], times[i + 1] - times[i], lv_of[i])
                        for i in range(len(times) - 1) if sess_of[i + 1] == sess_of[i] and times[i + 1] > times[i]])
        _levels(db, other_feeds, rec, None)
        levels = db.execute("SELECT level, ding_t, recorder_missed_s, kills FROM levels WHERE level IS NOT NULL "
                            "ORDER BY level").fetchall()
    finally:
        db.close()
    fights: dict[tuple, list] = {}
    for r in own_fights(rows):
        t = event_seconds(r)
        f = fights.setdefault((t, r.get("layout") or None), [0.0, 0])
        f[0] += _flt(r.get("duration_s")) or 0.0
        f[1] += _int(r.get("unparsed")) or 0
    return {"spans": spans, "levels": [(lv, ding, _layer_s(missed), kills) for lv, ding, missed, kills in levels],
            "fights": [(t, t + _layer_s(d), u, lay)
                       for (t, lay), (d, u) in sorted(fights.items(), key=lambda kv: kv[0][0])],
            "kills": sorted({times[i] for i, r in enumerate(rec) if r.get("kind") == "kill"})}


def source_events(store, stream: str, char: str) -> list[dict]:
    """The same analysis input, borrowing the cache's immutable row dictionaries."""
    with eventcache.borrow_raw_rows():
        return query(store, stream, char)


def _rides(rec: list[dict], sess_of: list[int], trips: dict) -> tuple[dict[int, str], set[int]]:
    """The boat, zeppelin and tram rides: ({the index of the record a ride
    begins at: its route, Polestar's TravelData id}, {the index of the record
    each ends at}). Polestar lists the real routes with their docks and
    stations (Nav/TravelData.lua, the route reference's transports), so a
    ride is read from the records against them, each source in turn:

    1. The Recorder's ride flag, raised within DOCK_REACH_YD of a route's
       end. The ride lasts to the flag's off when that is within
       ARRIVAL_REACH_YD of the route's other end. A flag that ends
       elsewhere (a hearth cast on deck, a flight taken straight off the
       boat, a logout aboard: the flag then runs on, or has no off) is
       ended by the next source, the records' own positions: at the last
       record of the unbroken run that places the character within
       ARRIVAL_REACH_YD of the other end, a taxi record cutting it short.
       No record there while the flag is on: boarded and stepped off, no
       ride.
    2. No flag at all: the Recorder raises it when the position moves while
       the player's own speed is 0, and the Deeprun Tram's instance gives
       no position. The positions on both sides say it: a record within
       DOCK_REACH_YD of one end of a route and the very next record with a
       position within DOCK_REACH_YD of its other end, in one login, is that
       ride, the wait on the platform in it.

    Every other ride flag is no ride: a knockback or a pull in a fight
    moves the character at speed 0 too (430 flags on the owner's records:
    13 boats, and 6 trams with no flag)."""
    from wowstats.plan import tripcost  # wowstats.plan reads this module's TRAVEL

    legs = tripcost.transport_legs(trips)
    if not legs:
        return {}, set()
    frames = trips.get("frames") or {}
    reach, far = tripcost.DOCK_REACH_YD, tripcost.ARRIVAL_REACH_YD
    # The maps an end can be seen from (its frame, the arrival reach wider): most records are on none.
    ends = {pt for _tid, s, e in legs for pt in (s, e)}
    maps = {int(m) for m, (c, left, right, top, bottom) in frames.items()
            if any(pt[0] == c and min(top, bottom) - far <= pt[1] <= max(top, bottom) + far
                   and min(left, right) - far <= pt[2] <= max(left, right) + far for pt in ends)}
    def positions(start, stop):
        # A valid position on an unrelated map still breaks dock adjacency.
        for i in range(start, stop):
            r = rec[i]
            m = _int(r.get("map_id")) if r.get("kind") not in ("map", "poi") else None
            if m is None:
                continue
            x, y = _flt(r.get("x")), _flt(r.get("y"))
            if x is not None and y is not None:
                yield i, tripcost.to_world(trips, m, x, y) if m in maps else None

    starts: dict[int, str] = {}
    stops: set[int] = set()
    taken: list[tuple[int, int]] = []

    def ride(a: int, b: int, tid: str) -> None:
        starts[a] = tid
        stops.add(b)
        taken.append((a, b))

    def flag(on: int, off: int | None, last: int) -> None:
        boarding = next((pt for _, pt in positions(on, on + 1)), None)
        arrival = next((pt for _, pt in positions(off, off + 1)), None) if off is not None else None
        best = None
        for tid, s, e in legs:
            if tripcost.yards(boarding, s) > reach:
                continue
            end, distance = off, tripcost.yards(arrival, e)
            if distance > far:
                end = None
                stop = off + 1 if off is not None else last + 1
                stop = next((k for k in range(on + 1, stop) if rec[k].get("kind") == "taxi"), stop)
                for k, pt in positions(on + 1, stop):
                    d = tripcost.yards(pt, e)
                    if d <= far:
                        end, distance = k, d
                    elif end is not None:
                        break  # left the far end: a hearth, a walk away
            if end is not None and (best is None or distance < best[0]):
                best = (distance, end, tid)
        if best:
            ride(on, best[1], best[2])

    on = None
    for i, r in enumerate(rec):
        if i and sess_of[i] != sess_of[i - 1]:
            if on is not None:
                flag(on, None, i - 1)  # logged out aboard: the positions end it
            on = None
        if r.get("kind") != "ride":
            continue
        if _on(r.get("on")):
            on = i if on is None else on
        elif on is not None:
            flag(on, i, i)
            on = None
    if on is not None:
        flag(on, None, len(rec) - 1)
    # Any boarding within reach is in the dock's x stripe or a neighbour.
    # Preserve route order for overlapping docks. The distance test still decides.
    docks: dict[tuple, list] = {}
    for leg in legs:
        continent, x, _ = leg[1]
        stripe = math.floor(x / reach)
        for k in (stripe - 1, stripe, stripe + 1):
            docks.setdefault((continent, k), []).append(leg)
    for (a, pa), (b, pb) in itertools.pairwise(positions(0, len(rec))):
        if pa is None or pb is None or sess_of[a] != sess_of[b]:
            continue
        continent, x, _ = pa
        candidates = docks.get((continent, math.floor(x / reach)))
        if candidates:
            tid = next((tid for tid, s, e in candidates
                        if tripcost.yards(pa, s) <= reach and tripcost.yards(pb, e) <= reach), None)
            if tid and not any(lo <= a < hi for lo, hi in taken):
                ride(a, b, tid)
    return starts, stops


class _Frames:
    """Map sizes in yards (map records first, then the KB's ui_map frames)."""

    def __init__(self, extra: dict | None = None):
        self.size: dict[int, tuple[float, float]] = dict(extra or {})

    def add(self, r: dict) -> None:
        m = _int(r.get("map_id"))
        vals = [_flt(r.get(k)) for k in ("left", "right", "top", "bottom")]
        if m is not None and None not in vals:
            left, right, top, bottom = vals
            self.size[m] = (abs(left - right), abs(top - bottom))

    def dist(self, m, a: tuple, b: tuple):
        s = self.size.get(m)
        if not s or None in a or None in b:
            return None
        return math.hypot((a[0] - b[0]) * s[0] / 100.0, (a[1] - b[1]) * s[1] / 100.0)


# Fields the store or a previous build adds to a line, not the game.
_STORE_FIELDS = ("_stream", "_stream_id", "_t")


def input_mark(rows: list[dict]) -> str:
    """Which source events a build read, whatever their order or their
    copies (rows already one per record: dedupe): each event's identity
    (stores.record_id), its observation time and its revision. Nothing
    prep, the gear scoring or a setting derives goes in, so a definition
    change never moves it; a new event, a later observation or a grown
    record always does. A field the shipper computes from what one run saw
    (a zone's duration_s) doesn't: the same play read in other runs is the
    same input. keeping.data_mark reads it (review 6: the old mark counted
    the prepared tables' rows, and a WEIGHTS change that moved the upgrade
    candidates read as new play)."""
    quote = json.encoder.encode_basestring_ascii
    one = []
    for r in rows:
        identity = r if r.get("source_id") else {k: v for k, v in r.items() if k not in _STORE_FIELDS}
        # The same ASCII JSON array as previous marks, with three known strings.
        one.append(f'[{quote(record_id(identity))}, {quote(str(r.get("_time")))}, {quote(str(r.get("rev") or ""))}]')
    one.sort()
    digest = hashlib.sha256()
    for i in range(0, len(one), 4096):
        if i:
            digest.update(b"\n")
        digest.update("\n".join(one[i:i + 4096]).encode())
    return digest.hexdigest()[:16]


def xp_step(bar: tuple[int, int] | None, xp: int | None, xp_max: int | None):
    """(xp_gained, the bar after) for one xp record read after `bar`, the
    previous xp record's (xp, xp_max), in the order the game wrote them. The
    shipper's own rule (shipper/wow_stats.py, extract_recorder), applied here
    to the whole history: the shipper only knew the readings it had seen, so
    a chunk recovered after the ones that follow it gave its successor no
    delta, and the stored xp_gained stays what that run saw. The first
    reading has no delta; a record without both numbers changes nothing."""
    if xp is None or xp_max is None:
        return None, bar
    if bar is None:
        return None, (xp, xp_max)
    pxp, pmax = bar
    if xp_max == pmax and xp >= pxp:
        return xp - pxp, (xp, xp_max)
    return max(0, pmax - pxp) + xp, (xp, xp_max)  # a level went by: the rest of the old bar plus the new one


def xp_parts(bar: tuple[int, int] | None, xp: int | None, xp_max: int | None) -> tuple[int, int] | None:
    """A reading across a ding (xp_step's "a level went by"): (the rest of
    the old bar, the new bar's XP), so each goes on the level it filled;
    None when no level went by. The whole delta on the new level put up to
    26% of a level on the wrong one (audit 2026-11-28)."""
    if bar is None or xp is None or xp_max is None:
        return None
    pxp, pmax = bar
    if xp_max == pmax and xp >= pxp:
        return None
    return max(0, pmax - pxp), xp


# The record kinds whose xp_reward is XP the character got (an accept's is
# the reward the quest offers).
XP_PAID = ("kill", "turnin", "explore")


def xp_split(parts: tuple[int, int], paid: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The record that crossed a ding and the part of its XP that filled the
    level before: (rec_id, that part), else None. `parts` is xp_parts' pair
    for the reading after the ding; `paid` the (rec_id, xp_reward) of the
    records written since the reading before it that carry the new level, in
    order. The first of them crossed: a record at a ding carries the new
    level and its whole reward (a 7,850 XP hand-in put 3,170 on the wrong
    level, semantic check 2026-11-29). Its part on the new level is what the
    new bar holds less the later records' XP; the rest filled the level
    before, never more than that bar had left."""
    if not paid:
        return None
    (rec_id, xp), later = paid[0], sum(x for _, x in paid[1:])
    here = max(0, min(xp, parts[1] - later))
    before = min(xp - here, parts[0])
    return (rec_id, before) if before > 0 else None


def zone_place(zone, subzone, map_zone):
    """(zone, subzone) of a zone record. Inside an inn or a town hall the
    game's zone text is the building's name, written on the zone's own map:
    the zone is then the map's, and the building the subzone when the record
    names none. `map_zone` is the client's name for the zone map the record
    was written on (forever.ui_map; None for a continent's map or one the
    client's table lacks). A text the client knows as an area stands: a city
    on another zone's map, a zone Forever added. 187 records read an inn's
    name as their zone (ETL check 2026-11-29, A2)."""
    if zone and map_zone and zone != map_zone and forever.area_id(zone) is None:
        return map_zone, subzone or zone
    return zone, subzone


def xp_gains(rows: list[dict]) -> list[tuple[dict, int]]:
    """(record, xp_gained) for each of one character's xp records that
    gained any: the readings once each (dedupe), in the order the game wrote
    them, through xp_step. What build's xp table holds, for a reader that
    has the readings but no prepared database (the page's journal)."""
    out, bar = [], None
    for r in sorted(dedupe(rows), key=lambda r: (parse_t(r.get("_time")), *record_order(r))):
        gained, bar = xp_step(bar, _int(r.get("xp")), _int(r.get("xp_max")))
        if gained:
            out.append((r, gained))
    return out


def build(rows: list[dict], char: str, route=None, map_sizes: dict | None = None,
          now: datetime | None = None, advice: dict | None = None, cards=None,
          prices: list[dict] | None = None, fight_stage: FightStage | None = None, *,
          snapshot=None, offer_first: bool = False, offer_s: float = 0, walk_stage=None) -> sqlite3.Connection:
    """The database for one character. `route` is wowstats.route's
    Reference (or None); `map_sizes` {uiMapID: (width_yd, height_yd)} from
    the KB when the records lack a map's frame; `advice` the gear advice
    with every upgrade (wowstats.gear.advice.advise_rows): its `upgrades_all` for
    upgrade_candidates, its spec and slots for the worn items' fit; `cards`
    item id -> item card (wowstats.itemcard) for item_values, else the
    catalog this process already holds (never fetched here); `prices` the
    Auctionator scans as the price list reads them (wowstats.ahshared.
    price_rows: one row per item, house and scan day, no scanner) for
    ah_prices and ah_upgrades. `snapshot`: (the event cache, its snapshot's
    number) the rows are; `offer_first`: a live reader's build, which leaves
    its first stage for the page build of the same snapshot, the one under
    way or, for `offer_s` seconds, the next (_offer_first). `walk_stage`: _first's."""
    char = norm(char)
    saved = _take_first(snapshot, char, route, map_sizes) if snapshot and not offer_first else None
    if saved is not None:
        mark, first = saved
    else:
        rows = [r for r in dedupe(rows) if norm(r.get("char", "")) == char]
        mark = input_mark(rows)
        shared_mark = (snapshot, mark) if snapshot else mark
        first = _first_held(char, shared_mark, route, map_sizes)
        if first is None:
            t0 = time.monotonic()
            first = _first(rows, char, route, map_sizes, fight_stage, walk_stage)
            STATS["first"] += 1
            STATS["first_s"] += time.monotonic() - t0
            _first_keep(char, shared_mark, route, map_sizes, first)
        if snapshot and offer_first and len(rows) >= DISK_HISTORY_ROWS:
            _offer_first(snapshot, char, route, map_sizes, mark, first, offer_s)
    db, rows, rec = first
    _lockouts(db, rows, now)
    _flight_nodes(db)
    _achievements(db)
    if rows:  # forever-db's chains, for a character the stores know
        _attunements(db, _who(rows, rec).get("faction"))
    _item_values(db, cards if cards is not None else _held_cards())
    _inventory(db, rows)
    _upgrades(db, (advice or {}).get("upgrades_all") or [])
    _gear_fit(db, advice)
    _ah(db, prices or [], _who(rows, rec).get("faction") if rows else None, _ruleset(rows), now)
    _meta(db, char, rows, rec, now, mark)
    from wowstats.analysis import state  # the state history (its own module: it reads prep's tables)

    state.build(db, rows, char)
    _aggregates(db)
    _dictionary(db)
    db.commit()
    return db


# Inside a page build (shared_first): each character's _first, kept for the
# other build of the same events. The page's lane pack (lanes.build) and
# the MCP's analysis copy (copies.build) each ran the whole prep on the same
# rows, a build apart only in the advice and prices: 2 x 4.5 s per
# character on the owner's data (#752).
@dataclass
class _PageBuilds:
    users: int = 0
    key: tuple | None = None
    mark: str = ""
    stage: tuple | None = None


# The process's first stages: built (and their seconds), taken from a live
# reader during a page build, left for the next one, taken from there.
STATS = {"first": 0, "first_s": 0.0, "taken": 0, "left": 0, "left_taken": 0, "walk_taken": 0, "walk_kept": 0}
_FIRST: dict[tuple, tuple] = {}
# A live reader's first stage that no page build was running to take: the
# next page build of the same event cache starts with it (shared_first),
# until its time is up (#822: a live question and then the dashboard on the
# same snapshot each ran the whole prep, 12 s apiece on 703,150 events).
# One per cache: {cache: (key, mark, stage, monotonic deadline)}.
_LEFT: dict[object, tuple] = {}
# Per event cache (store and tenant), one live reader can leave its immutable
# first stage for a dashboard build already running. A claim takes ownership.
_PAGE_BUILDS: dict[object, _PageBuilds] = {}
_FIRST_LOCK = threading.Lock()


@contextlib.contextmanager
def shared_first(cache=None):
    """Share a character's first prep stage while it fits the copy budget."""
    with _FIRST_LOCK:
        page = _PAGE_BUILDS.setdefault(cache, _PageBuilds())
        page.users += 1
        left = _LEFT.pop(cache, None)
        if left is not None and page.stage is None and left[3] > time.monotonic():
            page.key, page.mark, page.stage = left[0], left[1], left[2]
            STATS["left_taken"] += 1
            left = None
    if left is not None:
        left[2][0].close()
    try:
        yield
    finally:
        with _FIRST_LOCK:
            page.users -= 1
            if not page.users:
                del _PAGE_BUILDS[cache]
                if page.stage is not None:
                    page.stage[0].close()
            if not _PAGE_BUILDS:
                for db, *_ in _FIRST.values():
                    db.close()
                _FIRST.clear()


def _first_key(char, mark, route, map_sizes) -> tuple:
    return (char, mark, id(route), json.dumps(map_sizes, sort_keys=True, default=str))


def _take_first(snapshot, char, route, map_sizes):
    cache, stamp = snapshot
    with _FIRST_LOCK:
        page = _PAGE_BUILDS.get(cache)
        if page is None or page.stage is None or page.key != _first_key(char, stamp, route, map_sizes):
            return None
        stage, page.stage = page.stage, None
        STATS["taken"] += 1
        return page.mark, stage


def _offer_first(snapshot, char, route, map_sizes, mark, first, keep_s: float = 0):
    """The first stage, backed up for the page build under way that has
    none, else kept `keep_s` seconds for the next one (_LEFT)."""
    cache, stamp = snapshot
    with _FIRST_LOCK:
        page = _PAGE_BUILDS.get(cache)
        if page is not None and page.stage is not None or page is None and keep_s <= 0:
            return

    # Backup a disk-backed database outside the process-wide cache lock.
    # Only a still-open build of the same store can take ownership.
    first[0].commit()
    with contextlib.ExitStack() as cleanup:
        try:
            db = cleanup.enter_context(contextlib.closing(sqlite3.connect("", check_same_thread=False)))
            first[0].backup(db)
        except sqlite3.Error:
            return  # The optional backup failed. Both readers can still finish.
        key, stage, old = _first_key(char, stamp, route, map_sizes), (db, first[1], first[2]), None
        with _FIRST_LOCK:
            page = _PAGE_BUILDS.get(cache)
            if page is not None:
                if page.stage is None:
                    page.key, page.mark, page.stage = key, mark, stage
                    cleanup.pop_all()
            elif keep_s > 0:
                old = _LEFT.pop(cache, None)
                _LEFT[cache] = (key, mark, stage, time.monotonic() + keep_s)
                STATS["left"] += 1
                cleanup.pop_all()
        if old is not None:
            old[2][0].close()


def drop_left(now: float | None = None) -> int:
    """Close the left first stages whose time is up (the analysis sweep);
    all of them with now=inf. Returns how many."""
    now = time.monotonic() if now is None else now
    with _FIRST_LOCK:
        gone = [_LEFT.pop(c) for c, v in list(_LEFT.items()) if v[3] <= now]
    for left in gone:
        left[2][0].close()
    return len(gone)


def _first_held(char, mark, route, map_sizes) -> tuple | None:
    with _FIRST_LOCK:
        held = _FIRST.get(_first_key(char, mark, route, map_sizes)) if _PAGE_BUILDS else None
        if held is None:
            return None
        db = sqlite3.connect(":memory:", check_same_thread=False)
        held[0].backup(db)
    db.execute("PRAGMA foreign_keys=OFF")
    return db, held[1], held[2]


def _first_keep(char, mark, route, map_sizes, first: tuple) -> None:
    with _FIRST_LOCK:
        if not _PAGE_BUILDS:
            return
        # Lanes normally reuse the DuckDB copy. A speculative backup of a
        # large SQLite prep keeps the database and all its event dicts alive
        # for the whole build. Use the resident share budget allows one copy.
        from .. import budget

        pages = first[0].execute("PRAGMA page_count").fetchone()[0]
        page_size = first[0].execute("PRAGMA page_size").fetchone()[0]
        if pages * page_size > budget.current()["copy_limit"] // 4:
            return
        first[0].commit()  # a backup waits on the source's open transaction
        db = sqlite3.connect(":memory:", check_same_thread=False)
        first[0].backup(db)
        old = _FIRST.pop(_first_key(char, mark, route, map_sizes), None)
        if old is not None:
            old[0].close()
        _FIRST[_first_key(char, mark, route, map_sizes)] = (db, first[1], first[2])


# The tables _first's walk over the Recorder records writes.
WALK_TABLES = ("records", "positions", "loot_items", "xp", "timeline", "spans", "activity")
_WALK_FILES = itertools.count()


@dataclass
class _WalkState:
    """What _first's walk carries from one Recorder record to the next, and what a kept piece
    (_WalkPiece) hands the next build: the place and flags the timeline writes (`st`), the spans still
    open, the ride's first interval, when the flight in the air ends, the last position, the previous
    XP reading and its level, the XP paid since it, the XP that filled the level before (xp_split), and
    activity.minutes_span's own state."""

    st: dict = field(default_factory=lambda: {
        "zone": None, "subzone": None, "map_id": None, "guide": None, "step": None, "afk": 0, "combat": 0,
        "dead": 0, "taxi": 0, "ride": 0, "mounted": 0, "speed": None, "pos_t": None, "group_size": None,
        "in_raid": None, "swimming": 0, "ghost": 0, "indoors": 0, "ride_route": None})
    open_spans: dict = field(default_factory=dict)  # kind -> (t0, detail, session)
    ride_began: int = 0  # 1 until the ride's first interval is written
    air_end: float = math.inf  # when the flight in the air ends (flights)
    last_pos: dict | None = None
    bar: tuple[int, int] | None = None  # the previous xp record's (xp, xp_max): xp_gained
    bar_lv: int | None = None  # the level that reading was at
    paid: list = field(default_factory=list)  # (rec_id, level, xp_reward) of the records since that reading
    xp_prev: dict = field(default_factory=dict)  # rec_id -> the part of its XP that filled the level before
    afk_flight: tuple = (False, 0.0)  # activity.minutes_span's state

    def copy(self) -> _WalkState:
        """Its mutable parts copied: one kept for later builds is never the one a walk changes."""
        return _WalkState(dict(self.st), dict(self.open_spans), self.ride_began, self.air_end,
                          dict(self.last_pos) if self.last_pos is not None else None, self.bar, self.bar_lv,
                          list(self.paid), dict(self.xp_prev), self.afk_flight)


def _marks_upto(mark_t: list[float], t: float) -> int:
    # The level marks level_at reads up to t: those at or before it, and the
    # first, which says the level before any mark.
    return max(1, bisect.bisect_right(mark_t, t))


@dataclass
class _WalkPiece:
    """_first's walk over rec[:n], every session in it finished (rec[n]
    begins a session): its rows, a SQLite file of WALK_TABLES, and the
    walk's state at rec[n]. A later build takes it while everything the walk
    read for those records is unchanged: the records themselves, the map
    frames and zone maps (read over the whole history), the level marks and
    the dungeon runs up to the last of them, the route, and a session still
    beginning at rec[n] (a late record less than OFFLINE_S after them would
    lengthen the last one). Each session's zone times, flights and rides
    are its own records' (stores.prepared_travel, _rides)."""

    path: str
    n: int
    rec: list
    frames: dict
    zone_maps: set
    marks: list
    runs: list
    route: object
    state: _WalkState
    origin: str | None = None  # the database of the build that kept it, or took it last (WalkStage.known)

    def fits(self, rec, times, sess_of, frames, zone_maps, marks, mark_t, runs, route) -> bool:
        n = self.n
        if not 0 < n < len(rec) or sess_of[n] == sess_of[n - 1]:
            return False
        if route is not self.route or frames != self.frames or zone_maps != self.zone_maps:
            return False
        last = times[n - 1]
        if marks[:_marks_upto(mark_t, last)] != self.marks or [x for x in runs if x[0] <= last] != self.runs:
            return False
        return rec[:n] == self.rec


class WalkStage:
    """One analysis copy build's walk (copies.build, #765): the character's
    previous piece (_WalkPiece) to start from, the file this build's
    database is written to, and the piece this build leaves for the next
    (`piece`). Its files go in `folder`, which the caller owns: a rebuild
    after one upload walked the whole history again (703,150 events: 10 s
    of the copy's 33 s), where only the last session had anything new."""

    def __init__(self, folder: str, previous: _WalkPiece | None = None):
        self.folder, self.previous, self.piece = folder, previous, None
        self.path = self._name("prep")
        self.ran = False  # _first walked (else its first stage came from another reader)
        self.taken_from: str | None = None  # the database the piece taken came from (its origin)
        self.base: dict[str, int] = {}  # each walk table's last rowid in the piece taken
        self.watching = False

    def _name(self, what: str) -> str:
        return os.path.join(self.folder, f"{what}-{next(_WALK_FILES)}.sqlite")

    def connect(self) -> sqlite3.Connection:
        """This build's database, in its own file: the next build compares
        its tables with it (duck.mirror_since). Scratch, like SQLite's own
        temporary database: no journal, no sync."""
        self.ran = True
        db = sqlite3.connect(self.path, check_same_thread=False)
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        return db

    def take(self, db, rec, times, sess_of, frames, zone_maps, marks, mark_t, runs, route) -> _WalkPiece | None:
        """The previous piece's rows in `db` when it fits these inputs, else None."""
        p = self.previous
        if p is None or not p.fits(rec, times, sess_of, frames, zone_maps, marks, mark_t, runs, route):
            return None
        # The piece is this build's database as it stood at the end of those
        # sessions (keep): copied in page by page, the way SQLite's backup
        # does, where each row was inserted again (1.3 s of a 703,150-event
        # rebuild's 20). Nothing else is in `db` yet (_first writes the walk
        # first), so the copy replaces only empty tables.
        db.commit()
        src = sqlite3.connect(p.path)
        try:
            src.backup(db)
        finally:
            src.close()
        p.rec = rec[:p.n]  # the same records; this build's dictionaries, so an older history isn't held
        self.taken_from, p.origin = p.origin, self.path
        self.base = {t: db.execute(f"SELECT IFNULL(MAX(rowid), 0) FROM main.{t}").fetchone()[0]  # noqa: S608
                     for t in WALK_TABLES}
        self.piece = p
        STATS["walk_taken"] += 1
        return p

    def keep(self, db, n, rec, times, frames, zone_maps, marks, mark_t, runs, route, state) -> None:
        """The walk's rows so far (rec[:n], finished sessions) and its state, for the next build."""
        # The whole database, page by page (its schema, indexes and rowids
        # with it), where each walk table's rows were inserted again (1.2 s
        # of the 703,150-event rebuild's 20): only the walk's tables hold
        # rows at this point (_first writes nothing else before the walk).
        path = self._name("walk")
        db.commit()
        out = sqlite3.connect(path)
        try:
            out.execute("PRAGMA journal_mode=OFF")
            out.execute("PRAGMA synchronous=OFF")
            db.backup(out)
        finally:
            out.close()
        last = times[n - 1]
        self.piece = _WalkPiece(path, n, rec[:n], dict(frames), set(zone_maps), marks[:_marks_upto(mark_t, last)],
                                [x for x in runs if x[0] <= last], route, state.copy(), self.path)
        STATS["walk_kept"] += 1

    def watch(self, db) -> None:
        """From here to the end of the build, the rowid of every walk table
        row an UPDATE reaches, in temp.walk_touched: the walk inserts its
        rows, and the passes after it (xp_prev_level, the dungeon trips, the
        NPC of a kill, a span's session) update some of them, over the whole
        history. A piece's rows nothing touched since are the same in this
        build's database and in the one that kept it (known)."""
        db.execute("CREATE TEMP TABLE walk_touched (t TEXT, r INTEGER, PRIMARY KEY (t, r)) WITHOUT ROWID")
        for t in WALK_TABLES:
            db.execute(f"CREATE TEMP TRIGGER walk_touched_{t} AFTER UPDATE ON {t} "
                       f"BEGIN INSERT OR IGNORE INTO walk_touched VALUES ('{t}', old.rowid); END")
        self.watching = True

    def keep_touched(self, db) -> str | None:
        """This build's touched rows (watch), in a file of their own for the next build's mirror."""
        if not self.watching:
            return None
        path = self._name("touched")
        db.commit()
        db.execute("ATTACH ? AS touched_out", (path,))
        try:
            db.execute("CREATE TABLE touched_out.walk_touched (t TEXT, r INTEGER, PRIMARY KEY (t, r)) WITHOUT ROWID")
            db.execute("INSERT INTO touched_out.walk_touched SELECT t, r FROM temp.walk_touched")
            db.commit()
        finally:
            db.execute("DETACH touched_out")
        return path

    def known(self, prior_db: str, prior_touched: str | None) -> dict | None:
        """What the mirror may take as the same as the prior build's
        database (duck.mirror_since's `known`): each walk table's rows up to
        the piece's last rowid, but those an update reached in either build,
        when the piece taken is the one that build kept or took (its origin)
        and both builds watched their updates. None otherwise."""
        if not (self.ran and self.watching and self.base and prior_touched and self.taken_from == prior_db):
            return None
        return {"base": dict(self.base), "touched": prior_touched}


def _first(rows: list[dict], char: str, route, map_sizes, fight_stage=None, walk_stage=None) -> tuple:
    """build up to what a build's own inputs (the clock, the gear advice, the
    prices, the item cards) change: the part a page build and the analysis
    copy of the same events share (_first_held). (db, rows, rec).
    `walk_stage` (WalkStage): the walk's finished sessions from the
    character's previous build, and where this build's database goes."""
    rec, times, other_feeds = _feeds(rows, _in_order(rows))
    db = _first_db(rows, walk_stage)
    w = _Walk.of(db, rec, times, other_feeds, map_sizes)
    _walk(w, route, walk_stage)
    _walk_finish(w)
    _record_tables(db, rows, rec, other_feeds, route)
    _fight_tables(db, rows, fight_stage)
    return db, rows, rec


def _in_order(rows: list[dict]) -> list[float]:
    """Sorts rows in place, by event time and, where two times tie, by record_order; each row's clock.
    The cache normally delivers chronological rows: each clock is parsed once, and the chunk and index
    identifiers are decoded only where two event times tie."""
    clocks = [event_seconds(r) for r in rows]
    if any(b < a for a, b in itertools.pairwise(clocks)):
        order = sorted(range(len(rows)), key=clocks.__getitem__)
        rows[:] = [rows[i] for i in order]
        clocks = [clocks[i] for i in order]
        del order
    first = 0
    for end in range(1, len(rows) + 1):
        if end == len(rows) or clocks[end] != clocks[first]:
            if end - first > 1:
                rows[first:end] = sorted(rows[first:end], key=record_order)
            first = end
    return clocks


def _feeds(rows: list[dict], clocks: list[float]) -> tuple[list, list, list]:
    """(the Recorder's records, their clocks, every other feed's but the fights'). The character, gear and
    addon readers consume neither Recorder nor fight events; on a long history those two feeds dominate the
    input."""
    rec, times, other_feeds = [], [], []
    for r, t in zip(rows, clocks, strict=True):
        feed = r.get("feed")
        if feed == "wow-recorder":
            rec.append(r)
            times.append(t)
        elif feed != "wow-fight":
            other_feeds.append(r)
    return rec, times, other_feeds


def _first_db(rows: list[dict], walk_stage) -> sqlite3.Connection:
    """The build's database, with its schema. SQLite removes its unnamed temporary database on close; a
    long history can evict its pages while the next analytical copy is built."""
    db = walk_stage.connect() if walk_stage is not None else sqlite3.connect(
        "" if len(rows) >= DISK_HISTORY_ROWS else ":memory:", check_same_thread=False)
    db.execute("PRAGMA foreign_keys=OFF")
    _schema(db)
    return db


def _level_marks(rec: list[dict], other_feeds: list[dict]) -> list[tuple]:
    """Levels over time, (t, level, kind) in time order: dings, the level the session records carry, and
    Polestar's splits (a required source): a split for level L ends with the ding to L + 1, so a record
    before the Recorder's first mark of its own still reads the level it was at. The Recorder's ding wins
    for a level both have (to the second)."""
    marks = [(event_seconds(r), lv, r.get("kind")) for r in rec if r.get("kind") in ("level", "session")
             and (lv := _int(r.get("level")))]
    dinged = {lv for _t, lv, k in marks if k == "level"}
    marks += [(event_seconds(r), lv + 1, "level") for r in other_feeds if r.get("feed") == "wow-level"
              and (lv := _int(r.get("level"))) is not None and lv + 1 not in dinged]
    marks.sort()
    return marks


def _level_at(marks: list[tuple], mark_t: list[float], t: float):
    """The level written at or before t (_level_marks, their times
    `mark_t`): a ding at t already holds at t."""
    i = tb.at_or_before(mark_t, t)
    if i >= 0:
        return marks[i][1]
    if not marks:
        return None
    # Before the first mark: a ding to N means the character was N - 1
    # until then (records that start mid-level, with no session record).
    return marks[0][1] - 1 if marks[0][2] == "level" else marks[0][1]


def _sessions_of(times: list[float]) -> list[int]:
    """Each record's session: split at silences over OFFLINE_S."""
    sess_of: list[int] = []
    sid, prev = 0, None
    for t in times:
        if tb.ends_session(prev, t, OFFLINE_S):
            sid += 1
        sess_of.append(sid)
        prev = t
    return sess_of


def _session_spans(times: list[float], sess_of: list[int]) -> list[tuple]:
    """Each session's (first, last) record time."""
    bounds: dict[int, list[float]] = {}
    for t, s_id in zip(times, sess_of, strict=True):
        if s_id in bounds:
            bounds[s_id][1] = t
        else:
            bounds[s_id] = [t, t]
    return [tuple(b) for b in bounds.values()]


def _dungeon_runs(other_feeds: list[dict]) -> list[tuple]:
    """Polestar's instanceRuns, (t0, t1, name, dungeon_id, level, seconds, xp) by start: their table is
    written after the walk, so a walk piece holds the walk's alone."""
    runs = []
    for r in other_feeds:
        if r.get("feed") == "wow-dungeon":
            t0 = event_seconds(r)
            left = parse_t(r.get("left")).timestamp() if r.get("left") else None
            secs = _flt(r.get("seconds"))
            t1 = left if left and left > t0 else (t0 + secs if secs else None)
            runs.append((t0, t1, r.get("name"), _int(r.get("dungeon_id")), _int(r.get("level")), secs,
                         _int(r.get("xp"))))
    runs.sort(key=lambda x: x[0])
    return runs


class _RunCursor:
    """The dungeon run a time falls in, asked in time order: once a run ends it cannot cover a later
    interval; for overlapping runs the earliest still wins."""

    def __init__(self, runs: list[tuple]):
        self._left = iter(run for run in runs if run[1])
        self._run = next(self._left, None)

    def at(self, t: float):
        while self._run is not None and self._run[1] <= t:
            self._run = next(self._left, None)
        return self._run[2] if self._run is not None and self._run[0] <= t else None


@dataclass
class _Walk:
    """_first's walk over the Recorder's records: what it reads (the records, their clocks and sessions,
    the map frames, the level marks, the zone and flight times, the dungeon runs), the state it carries
    from record to record (`state`), and the rows it buffers for SQLite. Each step below takes it."""

    db: sqlite3.Connection
    rec: list
    times: list
    sess_of: list
    frames: _Frames
    zone_maps: set  # the maps the Recorder wrote as a zone's (type 3 and up; a continent's is 2)
    marks: list
    mark_t: list
    zone_of: dict
    zone_secs: dict
    flights: dict
    taxi_secs: dict
    runs: list
    run_at: _RunCursor
    weekdays: tuple
    state: _WalkState = field(default_factory=_WalkState)
    rides: dict = field(default_factory=dict)
    ride_ends: set = field(default_factory=set)
    act_from: int = 0  # the first record activity has no rows for yet
    rec_rows: list = field(default_factory=list)
    pos_rows: list = field(default_factory=list)
    loot_rows: list = field(default_factory=list)
    xp_rows: list = field(default_factory=list)
    tl_rows: list = field(default_factory=list)
    span_rows: list = field(default_factory=list)

    @classmethod
    def of(cls, db, rec: list[dict], times: list[float], other_feeds: list[dict], map_sizes) -> _Walk:
        frames = _Frames(map_sizes)
        zone_maps = set()
        for r in rec:
            if r.get("kind") == "map":
                frames.add(r)
                if (_int(r.get("map_type")) or 0) >= 3 and _int(r.get("map_id")) is not None:
                    zone_maps.add(_int(r.get("map_id")))
        marks = _level_marks(rec, other_feeds)
        sess_of = _sessions_of(times)
        # A zone record's time: to the next zone record of its session, else the
        # session's last record (stores.zone_time, the pages' rule), never the
        # shipper's duration_s, which depended on how the chunks arrived.
        # The flights go in too: the time in the air is cut out, and a zone a
        # flight only crossed, or the game's text flickering, is no visit. Every
        # record goes in (whole): a flight whose landing was lost ends where the
        # walk ends it, stores.taxi_time's one rule.
        visits, flight_rows = prepared_travel(rec, _session_spans(times, sess_of))
        zone_of = {(z.get("source_id"), z.get("_time")): z for z in visits}
        # A taxi record's time: from its land record (stores.taxi_time, the
        # page's flights), never the shipper's duration_s, which it set only when
        # the land record came in the same run. And where its flight ends.
        flights = {(f.get("source_id"), f.get("_time")): f for f in flight_rows}
        runs = _dungeon_runs(other_feeds)
        return cls(db, rec, times, sess_of, frames, zone_maps, marks, [m[0] for m in marks], zone_of,
                   {k: z["secs"] for k, z in zone_of.items()}, flights, {k: f["secs"] for k, f in flights.items()},
                   runs, _RunCursor(runs), tuple(calendar.day_abbr))

    def level_at(self, t: float):
        """The level written at or before t: a ding at t already holds at t."""
        return _level_at(self.marks, self.mark_t, t)

    def flight_end(self, r: dict):
        return (self.flights.get((r.get("source_id"), r.get("_time"))) or {}).get("end")

    def add_activity(self, stop: int) -> None:
        """What each recorded minute up to rec[stop] was spent on (activity): the leveling pace's clock."""
        got, self.state.afk_flight = activity.minutes_span(self.rec, self.level_at, self.sess_of, self.flight_end,
                                                           self.times, self.act_from, stop, self.state.afk_flight)
        self.db.executemany("INSERT INTO activity VALUES (?,?,?,?,?,?,?)",
                            [(t0, s_, lv_, c, activity.BUCKET_S, _local(t0).isoformat(timespec="seconds"),
                              _local(t0).hour) for t0, s_, lv_, c in got])
        self.act_from = stop

    def flush(self) -> None:
        """The buffered rows into SQLite, each table's in insertion order (rec_id and the session state
        follow the whole walk; only the tuples waiting for SQLite are buffered)."""
        for sql, pending in (
                ("INSERT INTO records VALUES (" + ",".join("?" * 30) + ",NULL,?,NULL,NULL,NULL)", self.rec_rows),
                ("INSERT INTO positions VALUES (" + ",".join("?" * 13) + ")", self.pos_rows),
                ("INSERT INTO loot_items VALUES (?,?,?,?,?)", self.loot_rows),
                ("INSERT INTO xp VALUES (?,?,?,?,?,?,?,?,?,?)", self.xp_rows),
                ("INSERT INTO timeline (session_id,t0,t1,dur_s,time_local,hour_local,level,zone,subzone,map_id,"
                 "guide,step,instance,afk,combat,dead,taxi,ride,mounted,speed,since_pos_s,opened_by,group_size,"
                 "in_raid,swimming,ghost,indoors,ride_route,ride_began) VALUES (" + ",".join("?" * 29) + ")",
                 self.tl_rows),
                ("INSERT INTO spans VALUES (?,?,?,?,?,?)", self.span_rows)):
            self.db.executemany(sql, pending)
            pending.clear()

    def close_span(self, kind: str, t: float) -> None:
        o = self.state.open_spans.pop(kind, None)
        if o:
            self.span_rows.append((kind, o[0], t, t - o[0], o[2], o[1]))

    def open_span(self, kind: str, t: float, detail, sid_: int) -> None:
        if kind not in self.state.open_spans:
            self.state.open_spans[kind] = (t, detail, sid_)


def _walk(w: _Walk, route, walk_stage) -> None:
    """Walks the records once: the state, and the records, positions, loot, XP, timeline and spans tables.
    The finished sessions (all but the last: a session ends at a silence) the previous build walked come
    back as its rows and its state at the end of them (WalkStage), and the walk starts after them."""
    rec, sess_of = w.rec, w.sess_of
    # Where the last session begins, kept for the next build.
    last_start = bisect.bisect_left(sess_of, sess_of[-1]) if rec else 0
    piece = walk_stage.take(w.db, rec, w.times, sess_of, w.frames.size, w.zone_maps, w.marks, w.mark_t, w.runs,
                            route) if walk_stage is not None else None
    if walk_stage is not None:
        walk_stage.watch(w.db)
    start = 0
    if piece is not None:
        start = piece.n
        w.state = piece.state.copy()
    # A ride begins and ends in one session (_rides): the finished ones' are in the rows taken.
    w.rides, w.ride_ends = _rides(rec[start:], sess_of[start:], getattr(route, "trips", None) or {})
    if start:
        w.rides, w.ride_ends = {i + start: v for i, v in w.rides.items()}, {i + start for i in w.ride_ends}
    w.act_from = start
    for i in range(start, len(rec)):
        if i == last_start and start < last_start and walk_stage is not None:
            # Every session before this one is finished: its rows and the
            # walk's state here are what the next build starts from.
            w.flush()
            w.add_activity(last_start)
            walk_stage.keep(w.db, last_start, rec, w.times, w.frames.size, w.zone_maps, w.marks, w.mark_t, w.runs,
                            route, w.state)
        if i and i % 8192 == 0:
            w.flush()
        _walk_record(w, i)


def _walk_record(w: _Walk, i: int) -> None:
    """One record: the session it ends, the ride or flight it ends or begins, the place, then its row (a
    position's, or a record's with what its kind changes), and the timeline interval to the next record."""
    r, st = w.rec[i], w.state.st
    t, k, s_id = w.times[i], r.get("kind") or "", w.sess_of[i]
    if i and s_id != w.sess_of[i - 1]:
        _logged_out(w, w.times[i - 1])
    _travel(w, i, t, s_id)
    own = _place(w, r, k, t, s_id)
    m = _int(r.get("map_id"))
    if m is not None and k not in ("map", "poi"):
        st["map_id"] = m
    lv = w.level_at(t)
    lt = _local(t)
    local_text = lt.isoformat(timespec="seconds")
    if k == "pos":
        _position(w, i, r, t, local_text, s_id, lv, m)
    else:
        _record_row(w, i, r, k, t, lt, local_text, s_id, lv, own)
        _record_kind(w, i, r, k, t, lt, s_id, lv)
        _record_spans(w, r, k, t, s_id)
    _interval(w, i, t, k, s_id, local_text, lt.hour, lv)


def _logged_out(w: _Walk, tlast: float) -> None:
    """Logged out: what doesn't survive a logout ends at the last record."""
    st, s = w.state.st, w.state
    for kk in list(s.open_spans):
        if kk != "dead":
            w.close_span(kk, tlast)
    for f in ("afk", "combat", "taxi", "ride"):
        st[f] = 0
    st["ride_route"], s.ride_began = None, 0
    # The Recorder writes a group record at each session's start:
    # until it comes, the group is unknown (never "solo").
    st["group_size"] = st["in_raid"] = None
    # Nor the place: a login names its own zone, and a record before
    # that (a death state at login) took the last session's, so the
    # owner's death in Thousand Needles read Stormwind (2026-11-24).
    st["zone"] = st["subzone"] = None
    s.last_pos = None


def _travel(w: _Walk, i: int, t: float, s_id: int) -> None:
    """A boat, zeppelin or tram ride ends and begins at the records _rides named. The flight ends where
    stores.taxi_time says: at its land record, or, the landing lost, at the first record that can't happen
    in the air (a position, a kill, loot, a quest, a death, combat, another take-off). 8 take-offs with no
    landing doubled taxi_s on real data (audit 2026-11-28); zone_time cuts the same seconds."""
    st, s = w.state.st, w.state
    if i in w.ride_ends:
        st["ride"], st["ride_route"] = 0, None
        w.close_span("ride", t)
    if i in w.rides:
        st["ride"], st["ride_route"], s.ride_began = 1, w.rides[i], 1
        w.open_span("ride", t, w.rides[i], s_id)
    if st["taxi"] and t >= s.air_end:
        st["taxi"] = 0
        w.close_span("taxi", t)


def _place(w: _Walk, r: dict, k: str, t: float, s_id: int):
    """One rule for the place at a time: the last zone record's (as zone_time), zone and subzone. The text
    on any other record is a map's name the shipper learned in that run (extract_recorder's map_names), often
    another zone's or an inn's: never the zone, or one zone read under two names and six open-world deaths
    read City of Dalaran (audit 2026-11-28, F5), and never the subzone, or 2,623 records read a zone's name
    where the zone record named the real subzone (ETL check 2026-11-29, A1). A flicker's own (zone, subzone),
    for its own row; None otherwise."""
    st = w.state.st
    if k == "zone":
        zone, sub = zone_place(r.get("zone"), r.get("subzone"),
                               forever.ui_map(_int(r.get("map_id"))) if _int(r.get("map_id")) in w.zone_maps
                               else None)
        if w.zone_of.get((r.get("source_id"), r.get("_time")), {}).get("flicker"):
            # The game's text flickering for a second or two: no change
            # of place. zone_time gives those seconds to the zone before
            # it, and the timeline said the flicker's zone for them (19.6 s
            # in 4 zones on real data, ETL check 2026-11-29, B2).
            return (zone or st["zone"], sub or None)
        st["zone"] = zone or st["zone"]  # an empty text keeps the zone before it
        st["subzone"] = sub or None
        d = w.zone_secs.get((r.get("source_id"), r.get("_time")))
        if d:
            w.span_rows.append(("zone", t, t + d, d, s_id, f"{zone or ''}|{sub or ''}"))
    elif r.get("zone") and k != "map" and st["zone"] is None:
        # Before the session's first zone record the record's own text
        # is the only word on where the character is.
        st["zone"] = r.get("zone")
    return None


def _position(w: _Walk, i: int, r: dict, t: float, local_text: str, s_id: int, lv, m) -> None:
    """A position record: its row, with the time and distance from the last one, and the movement flags."""
    st, s = w.state.st, w.state
    x, y, spd = _flt(r.get("x")), _flt(r.get("y")), _flt(r.get("speed"))
    flags = _int(r.get("flags")) or 0
    dt = dist = None
    if s.last_pos is not None:
        dt = t - s.last_pos["t"]
        if s.last_pos["m"] == m and m is not None:
            dist = w.frames.dist(m, (x, y), (s.last_pos["x"], s.last_pos["y"]))
    w.pos_rows.append((i, t, local_text, s_id, lv, m, st["zone"], x, y, spd, flags, dt, dist))
    s.last_pos = {"t": t, "m": m, "x": x, "y": y}
    st["speed"], st["mounted"], st["pos_t"] = spd, flags & 1, t
    st["swimming"], st["indoors"], st["ghost"] = (1 if flags & b else 0 for b in (2, 4, 32))


def _record_row(w: _Walk, i: int, r: dict, k: str, t: float, lt, local_text: str, s_id: int, lv, own) -> None:
    """Any other record's row: its known fields as columns, the rest as JSON, its seconds, and the XP it
    paid since the last reading."""
    st = w.state.st
    cols = {c: None for c in COLUMN_OF.values()}
    extra = {}
    for f, v in r.items():
        if f in COMMON or f in DROP or f.startswith("_"):
            continue
        if f in COLUMN_OF:
            cols[COLUMN_OF[f]] = _int(v) if COLUMN_OF[f] in INT_COLS else (
                _flt(v) if f in ("x", "y") else v)
        elif f == "item" and k == "turnin":
            cols["item_id"] = _int(v)
        elif f == "level" and k == "kill":
            cols["npc_level"] = _int(v)
        elif f in ("duration_s", "seconds", "on", "level", "xp_gained"):
            continue
        else:
            extra[f] = v
    key = (r.get("source_id"), r.get("_time"))
    secs = w.zone_secs.get(key) if k == "zone" else w.taxi_secs.get(key) if k == "taxi" else (
        _flt(r.get("duration_s")) if r.get("duration_s") not in (None, "") else _flt(r.get("seconds")))
    w.rec_rows.append((i, t, _iso(t), local_text, lt.hour, w.weekdays[lt.weekday()], s_id, lv,
                       k, *(own or (st["zone"], st["subzone"])), cols["map_id"], cols["x"], cols["y"],
                       cols["quest_id"], cols["quest_name"], cols["npc_id"], cols["npc_kind"],
                       cols["npc_level"], cols["item_id"], cols["spell_id"], cols["xp_reward"],
                       cols["money_copper"], _on(r.get("on")), cols["guide"], cols["step"], cols["reason"],
                       secs, cols["count"], json.dumps(extra, ensure_ascii=False) if extra else None,
                       (1 if w.zone_of[key]["visit"] else 0) if k == "zone" and key in w.zone_of else None))
    if cols["xp_reward"] and k in XP_PAID:
        w.state.paid.append((i, lv, cols["xp_reward"]))


def _record_kind(w: _Walk, i: int, r: dict, k: str, t: float, lt, s_id: int, lv) -> None:
    """What a loot, xp, step or group record changes: the loot's items, the XP bar, the guide's step, the
    group."""
    st = w.state.st
    if k == "loot":
        for part in str(r.get("items") or "").split(";"):
            a, _, b = part.partition(":")
            if a.isdigit():
                w.loot_rows.append((i, t, int(a), _int(b) or 1, None))
    elif k == "xp":
        _xp_reading(w, i, r, t, lt, s_id, lv)
    elif k == "step":
        st["guide"], st["step"] = r.get("guide") or None, _int(r.get("step"))
    elif k == "group":
        st["group_size"], st["in_raid"] = _int(r.get("size")), _on(r.get("raid"))


def _xp_reading(w: _Walk, i: int, r: dict, t: float, lt, s_id: int, lv) -> None:
    """An XP reading: the XP gained since the last one, cut at a ding between them."""
    s = w.state
    zone = s.st["zone"]
    parts = xp_parts(s.bar, _int(r.get("xp")), _int(r.get("xp_max")))
    old_bar = s.bar
    gained, s.bar = xp_step(s.bar, _int(r.get("xp")), _int(r.get("xp_max")))
    if parts and parts[0] and lv is not None and s.bar_lv is not None and s.bar_lv < lv:
        # The rest of the old bar on the old level, as a full bar read at the
        # ding: dated a millisecond before the reading, so that reading stays
        # the bar's "now" (bar_level, bar_xp: arg_max(t) keeps the first of a tie).
        w.xp_rows.append((t - 0.001, s_id, s.bar_lv, zone, lt.hour, old_bar[1], old_bar[1], parts[0],
                          _int(r.get("rested_xp")), 1))
        gained = parts[1]
        # The same cut on the record that crossed the ding (xp_split).
        cut = xp_split(parts, [(i_, x) for i_, l_, x in s.paid if l_ == lv])
        if cut:
            s.xp_prev[cut[0]] = cut[1]
    w.xp_rows.append((t, s_id, lv, zone, lt.hour, _int(r.get("xp")), _int(r.get("xp_max")),
                      gained, _int(r.get("rested_xp")), 0))
    if _int(r.get("xp_max")) is not None:
        s.bar_lv = lv
        if _int(r.get("xp")) is not None:
            s.paid.clear()


def _record_spans(w: _Walk, r: dict, k: str, t: float, s_id: int) -> None:
    """The flags and spans a record opens or closes: afk, combat, an escort, a death and its revive, a
    flight, a rest."""
    st, s = w.state.st, w.state
    on = _on(r.get("on"))
    if k in ("afk", "combat", "escort"):  # the ride flag alone is no ride (_rides): it stays a record
        if k != "escort":
            st[k] = 1 if on else 0
        if on:
            w.open_span(k, t, r.get("quest_id") if k == "escort" else None, s_id)
        else:
            w.close_span(k, t)
    elif k == "death":
        st["dead"] = 1
        w.open_span("dead", t, None, s_id)
    elif k == "revive":
        st["dead"] = st["ghost"] = 0  # alive: the last position's flag is out of date
        o = s.open_spans.get("dead")
        if o:
            s.open_spans["dead"] = (o[0], r.get("how"), o[2])
        w.close_span("dead", t)
    elif k == "taxi":
        st["taxi"] = 1
        s.air_end = (w.flights.get((r.get("source_id"), r.get("_time"))) or {}).get("end") or math.inf
        w.open_span("taxi", t, f"{r.get('from_node') or ''}>{r.get('to_node') or ''}", s_id)
    elif k == "rest":
        d = _flt(r.get("seconds"))
        if d:
            w.span_rows.append(("rest", t - d, t, d, s_id, r.get("rest_kind")))


def _interval(w: _Walk, i: int, t: float, k: str, s_id: int, local_text: str, hour: int, lv) -> None:
    """The timeline interval from this record to the next, inside the session."""
    if i + 1 < len(w.rec) and w.sess_of[i + 1] == s_id:
        t1 = w.times[i + 1]
        if t1 > t:
            st, s = w.state.st, w.state
            w.tl_rows.append((s_id, t, t1, t1 - t, local_text, hour, lv,
                              st["zone"], st["subzone"], st["map_id"], st["guide"], st["step"], w.run_at.at(t),
                              st["afk"], st["combat"], st["dead"], st["taxi"], st["ride"], st["mounted"],
                              st["speed"], (t - st["pos_t"]) if st["pos_t"] is not None else None, k,
                              st["group_size"], st["in_raid"], st["swimming"], st["ghost"], st["indoors"],
                              st["ride_route"], s.ride_began))
            s.ride_began = 0


def _walk_finish(w: _Walk) -> None:
    """After the last record: the spans still open end there, the dungeon runs' spans, the buffered rows,
    the XP that filled a level before, the activity, each span's session and the dungeon runs' table."""
    if w.rec:
        for kk in list(w.state.open_spans):
            w.close_span(kk, w.times[-1])
    for t0, t1, name, *_ in w.runs:
        if t1:
            w.span_rows.append(("instance", t0, t1, t1 - t0, None, name))
    w.flush()
    w.db.executemany("UPDATE records SET xp_prev_level = ? WHERE rec_id = ?",
                     [(x, i) for i, x in w.state.xp_prev.items()])
    w.add_activity(len(w.rec))
    w.db.execute("UPDATE spans SET session_id = (SELECT r.session_id FROM records r WHERE r.t <= spans.t0 "
                 "ORDER BY r.t DESC LIMIT 1) WHERE session_id IS NULL")
    w.db.executemany("INSERT INTO dungeon_runs VALUES (?,?,?,?,?,?,?)",
                     [(n, d, lv, t0, t1, s, xp) for t0, t1, n, d, lv, s, xp in w.runs])


def _record_tables(db, rows: list[dict], rec: list[dict], other_feeds: list[dict], route) -> None:
    """The tables read from the walk's and the other feeds' rows: sessions, levels, the route, gear,
    dungeon trips, snapshots, quests, gold, reputations, spells and the character's stats."""
    _sessions(db)
    _levels(db, other_feeds, rec, route)
    _route_steps(db, route)
    _gear(db, rows)
    _dungeon_trips(db, other_feeds)
    _snapshots(db, other_feeds)
    _route_position(db)
    _quests(db, questsmod.explain(rows))
    cls = _who(other_feeds, rec).get("class")
    _trainer_prices(db, other_feeds, cls)
    _gold_spend(db, cls)
    _gold_moves(db)
    _gold_ledger(db, other_feeds)
    _loot_wanted(db)
    _reps(db)
    _offers(db)
    _quest_text(db)
    _quest_rewards(db)
    _spells_known(db, other_feeds)
    _altoholic_reps(db, other_feeds)
    _char_stats(db, other_feeds)
    _quest_kill_pace(db, other_feeds)


def _fight_tables(db, rows: list[dict], fight_stage) -> None:
    """The fights (from the fight stage when the caller has one), and what is read from them."""
    db.execute("CREATE INDEX sessions_start ON sessions(start_t)")
    if fight_stage is None:
        _fights(db, rows)
    else:
        fight_stage.fill(db, rows)
    db.execute("DROP INDEX sessions_start")
    _death_fights(db)
    _spells_cast(db)
    _fight_ranks(db)
    # Both passes update by timestamp once per fight. Keep duplicate
    # timestamps eligible and avoid scanning the whole table for each one.
    db.execute("CREATE INDEX fights_lookup ON fights (t)")
    _fight_context(db)
    _fight_pace(db)
    db.execute("DROP INDEX fights_lookup")
    _kill_speed(db)
    _fight_measures(db)


def ruleset_of(rows: list[dict], char: str) -> str | None:
    """_ruleset of what build(rows, char) reads, without sorting every row:
    the newest character record with a realm, in build's own order (time,
    record_order, then the later row of a tie)."""
    char, best = norm(char), None
    # A newer revision can remove a realm. Include every revision of the
    # candidate identities, even if its own row no longer has the field.
    ids = {record_id(r) for r in rows if r.get("feed") == "wow-character" and r.get("realm")
           and norm(r.get("char", "")) == char}
    if not ids:
        return None
    for i, r in enumerate(dedupe([r for r in rows if record_id(r) in ids])):
        if r.get("feed") == "wow-character" and r.get("realm") and norm(r.get("char", "")) == char:
            k = (parse_t(r.get("_time")).timestamp(), *record_order(r), i)
            if best is None or k > best[0]:
                best = (k, r)
    return str(best[1]["realm"]) if best else None


def _meta(db, char, rows, rec, now, mark: str | None = None) -> None:
    who = _who(rows, rec)
    now = now or datetime.now(UTC)
    meta = {"char": char, "class": who.get("class"), "race": who.get("race"), "faction": who.get("faction"),
            "first_record": _iso(event_seconds(rec[0])) if rec else None,
            "last_record": _iso(event_seconds(rec[-1])) if rec else None,
            "built_at": now.isoformat(timespec="seconds"), "timezone": B.TZ_NAME,
            "polestar_version": who.get("polestar_version"), "game_build": who.get("build"), "input_mark": mark}
    db.executemany("INSERT INTO meta VALUES (?,?)", [(k, None if v is None else str(v)) for k, v in meta.items()])
    counts = dict(db.execute("SELECT kind, COUNT(*) FROM records GROUP BY kind").fetchall())
    counts["pos"] = db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
    db.executemany("INSERT INTO record_kinds VALUES (?,?,?)",
                   [(k, KINDS.get(k, "(not described in the recording contract)"), n)
                    for k, n in sorted(counts.items())])



__all__ = [
    "AURAS_PARTIAL",
    "CHAR_STATS",
    "DICTIONARY",
    "DISK_HISTORY_ROWS",
    "FightStage",
    "GOLD_SOURCES",
    "NAMES_NOTE",
    "NAME_COLUMNS",
    "NO_WINDOW",
    "OFFLINE_S",
    "OLDER_READER",
    "PREP_VERSION",
    "STATS",
    "TRAVEL",
    "TRIP_GAP_S",
    "TZ",
    "TZ_NAME",
    "UTC",
    "VL_PAGE",
    "WALK_TABLES",
    "WalkStage",
    "XP_PAID",
    "_FIRST",
    "_LEFT",
    "_PAGE_BUILDS",
    "_ah",
    "_at_lookups",
    "_dungeon_quest_marks",
    "_first",
    "_flt",
    "_int",
    "_iso",
    "_items",
    "_json_list",
    "_kept_prefix",
    "_level_starts",
    "_level_then",
    "_local",
    "_on",
    "_online",
    "_online_in",
    "_quests",
    "_rides",
    "_route_position",
    "_route_steps",
    "_scrub",
    "_session_at",
    "_upgrades",
    "advice_db",
    "build",
    "cards_alone",
    "catalog_mark",
    "datetime",
    "drop_left",
    "event_seconds",
    "gold_source",
    "input_mark",
    "norm",
    "query",
    "record_id",
    "ruleset_of",
    "schema_text",
    "shared_first",
    "source_events",
    "xp_gains",
    "xp_parts",
    "xp_split",
    "xp_step",
    "zone_place",
]
