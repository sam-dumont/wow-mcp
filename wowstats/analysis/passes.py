"""The play analysis' passes, as instructions for whatever model drives it.

No model runs on the server (owner, 2026-11-18). The user's own MCP client
(claude.ai, ChatGPT, Claude Code, a local model...) reads these through
`analysis_brief` and does the reasoning; the server holds the run's state
and judges every finding (wowstats.analysis.drive):

  survey     the server runs a fixed playbook of expert questions first
             (PLAYBOOK: each with its SQL shape over the views and its
             benchmark); the model reads the schema, the neutral profile
             of every table and the knowledge base's contents and adds
             10-25 free questions of its own for the player's goals;
  lanes      a few questions each, the playbook's first: SQL and the
             knowledge base, findings to propose_finding, which questions
             the data answered, and what to ask next;
  follow-ups the most promising "ask next" items, picked by the model,
             get a second round of lanes;
  coverage   a final check: one lane naming the tables no query has read
             yet (never a lane per table);
  synthesis  the run's kept findings compared with each other
             (clashes get a reconciling query, then one merged finding or
             both marked doubtful), ranked by the hours at stake (each
             pace finding's `effect`: played seconds against its
             benchmark), the biggest lever first, and nudges (actions, the
             only part the shared page shows) and pattern lines (full
             view) written, each nudge with its feasibility.

Every pass gets the same neutral material: the schema with the dictionary,
the tools, the player's goals in their own words and what the pass must
hand back. Owner decision, 2026-11-28 (it replaces "no hypothesis, no
category, no earlier result: the model asks its own questions", 2026-11-18):
the run asks the expert questions first (the playbook), then the model's
own; each checks WoW Forever's own changes (the knowledge base, with dates)
before it blames a habit, and uses the character's own data, the Polestar
route and the Forever knowledge base as benchmarks, Classic guide
heuristics only as hypotheses the data must confirm. The server-side rules
stand: no model on the server, a finding states its numbers only as
placeholders over its query, the judge re-runs it (docs/guarantees.md). The
brief's `facts` are
measurements the same for every run (a level's calendar beside its played
time, the worn gear against the spec it's scored for), not conclusions:
the seeded evaluation showed a client reading a three-week break as slow
play and a Shadow item on a Holy priest as fine when those two facts sat
only in columns it had to think of joining (docs/evaluation.md).
"""

from __future__ import annotations

import re

INTRO = """\
You are looking at one World of Warcraft: Forever character's play history, recorded in game by the Polestar \
addon and loaded into a DuckDB database (the schema section describes it; DuckDB's SQL: 7/2 is 3.5, `//` \
divides whole numbers, COUNT(*) FILTER (WHERE ...) counts a condition). The player wants to understand how \
they play. You run the analysis; the server keeps the run's state and judges every finding.

Your tools (the wow MCP server): `play_sql` runs one read-only SELECT on the database (paged): read the \
views per grain first (per_level, per_session, per_zone, per_dungeon, per_trip, per_guide, per_quest, per_slot: the \
named metrics, one row per key, top of the schema section), the raw tables when no view has what you need; \
`list_metrics` (an index without arguments; `names`, `model` or `search` for full definitions and caveats) and \
`query_metric` answer with named metrics compiled to SQL, and a finding may cite a query_metric call as its \
evidence (metric_query) instead of SQL; `kb_search`, \
`kb_get` and `kb_lookup` reach a knowledge base: game reference (spells, items, quests, NPCs, zones and talents, \
by id or name), levelling strategy documents and the research catalogue's sourced statements, contradictions \
and open questions (kinds kb-statement, kb-contradiction, kb-open-question), each with its source, scope and \
last_verified; `propose_finding` hands one finding to \
the judge; `analysis_submit` hands in what a pass produced and answers with the next step; `analysis_progress` \
says where the run stands, so a new chat can go on with it. Pass the character's name as `char` on every \
call: the run, the database and the judge are that character's.

Two rules for everything the player sees (owner): it is actionable (what to do, where, what blocks it, the \
next step; a fact with nothing to do about it is an observation, kept apart), and it is gender-neutral (the \
character's name, "the character" or "you", never he or she)."""

FINDING_RULES = """\
A finding is something the data shows, with the SQL that shows it. Its `title`, `claim` and `action` are \
plain words for the player in which every number the query measures is a placeholder naming its result: \
{col} for a column of the FIRST row, {rows[1].col} for a cell of a later row (up to rows[19]), typed as \
{col:dur} (seconds as hours/minutes), {col:pct} (a column whose unit is percent or a share, written by its \
unit: percent 1.5 is 1.5%, share 0.015 is 1.5%; a column with no declared unit gets no pct), {col:int} or \
{col:.1f}. The server renders them from the re-run when it keeps the finding and again every night, so \
the text always shows today's value. Any other number you write goes in `constants`, each as \
{"value": 30, "label": "level"}. A \
level, top-n or threshold is a parameter your query applies and must be written in its SQL (WHERE level = \
30, LIMIT 3); a game-rule comes from a knowledge base document cited in `kb`; patch, group-size and ordinal \
are declared as they are. The judge refuses a number that is neither, and a constant equal to a \
placeholder's value or contradicting it: a count, a time or a share is never a constant. "You died {n} \
times." with `SELECT COUNT(*) AS n ...` stands; "You died 3 times." is refused. `expect` holds the values of \
the placeholders' columns exactly as your query returned them: the judge runs the SQL again and refuses the \
finding if they differ. The SQL must read the character's tables: a constant (`SELECT 3 AS n`) is refused. \
For common counts and times (deaths, kills, time played) prefer a query_metric call as evidence. Describe \
what the player chose to do by what it cost and what it paid, never as a fault; describe interruptions \
neutrally and never guess why a session stopped. List in `kb` the ids of the knowledge base documents a \
finding relies on.

Two measurements to read before judging (the brief's `facts` lists where they stand out). Pace: a level's \
pace is its played time (levels.played_s against planned_s, or the metric vs_route); its calendar time \
(calendar_s) also counts the days the game was closed (offline_s, longest_gap_s). A finding about a slow, \
long or stalled level accounts for the offline time first, and says when a level's calendar was mostly a \
break; when recorder_missed_s is above 0, part of a silence was play the Recorder missed, not time away. \
A pace finding (the time a level, zone, trip, dungeon or session took, with an action) names its `effect`: \
the column of its query with the played seconds at stake against the benchmark (the character's own median, \
the route's planned_s, a Forever KB rule), as a gap in seconds (over_route_s...). The run ranks by it, in \
hours; the judge refuses a pace finding without one.
Gear: the advice scores every item for one spec (gear.scored_for: the player's setting, else the \
talents); gear.bis_pct and gear.fit say how each worn item does for it. A finding that judges a worn item \
names that spec, and says when the item is built for another spec or class; its action points the slot \
at an upgrade for that spec (the brief's gear_fit lists each listed slot's best, or query_metric's \
`upgrades` model: upgrade_gain by slot and item, rank_now <= 3).

Every finding carries an `action`: `do` (what to do, concretely: with which item, quest, place, skill or \
habit), `where` (in game, or when), `blocked_by` (what stands in the way: a level, gold, a skill, a group; \
empty if nothing) and `next_step` (the first thing to do, where). Placeholders work there too. When the data \
shows something with nothing to act on, send `action: null`: it is kept as an observation and shown apart. \
The judge refuses an action too vague to act on. Write about the character by name, as "the character" or \
as "you", never he or she."""

FINDING = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "description": "a short stable slug, lowercase and dashes"},
        "title": {"type": "string"},
        "claim": {"type": "string"},
        "sql": {"type": "string"},
        "expect": {"type": "object"},
        "holds": {"type": "string", "description": "optional condition over the row's columns that stays true "
                  "while the finding holds"},
        "effect": {"type": "string", "description": "required for a pace finding with an action: the column with the "
                   "played seconds at stake against the benchmark (the run ranks by it); optional otherwise"},
        "sample": {"type": "string", "description": "optional: the column with the number of observations"},
        "constants": {"type": "array", "maxItems": 12, "description": "the numbers in the text the query doesn't "
                      "measure, each declared with its kind",
                      "items": {"type": "object", "properties": {"value": {"type": "number"},
                                                                 "label": {"type": "string", "enum": [
                                                                     "level", "top-n", "threshold", "game-rule",
                                                                     "patch", "group-size", "ordinal"]}},
                                "required": ["value", "label"], "additionalProperties": False}},
        "relevance": {"type": "integer", "enum": [1, 2, 3]},
        "kb": {"type": "array", "items": {"type": "string"}},
        "action": {"type": ["object", "null"], "description": "what to do about it; null: an observation",
                   "properties": {"do": {"type": "string"}, "where": {"type": "string"},
                                  "blocked_by": {"type": "string"}, "next_step": {"type": "string"}},
                   "required": ["do", "where", "blocked_by", "next_step"], "additionalProperties": False},
    },
    "required": ["key", "title", "claim", "sql", "expect", "relevance", "action"],
    "additionalProperties": False,
}
QUESTION = {"type": "object", "properties": {
    "id": {"type": "string"}, "question": {"type": "string"},
    "tables": {"type": "array", "items": {"type": "string"}}},
    "required": ["question", "tables"], "additionalProperties": False}
SURVEY_SCHEMA = {"type": "object", "properties": {
    "questions": {"type": "array", "items": QUESTION, "minItems": 10, "maxItems": 25}},
    "required": ["questions"], "additionalProperties": False}
LANE_SCHEMA = {"type": "object", "properties": {
    "lane": {"type": "string", "description": "the lane's id, as the server gave it"},
    "answers": {"type": "array", "items": {"type": "object", "properties": {
        "question_id": {"type": "string"}, "answered": {"type": "boolean"}, "note": {"type": "string"},
        "findings": {"type": "array", "items": {"type": "string"},
                     "description": "the keys of the findings this answer rests on, as propose_finding stored them"}},
        "required": ["question_id", "answered", "note", "findings"], "additionalProperties": False}},
    "ask_next": {"type": "array", "items": {"type": "object", "properties": {
        "question": {"type": "string"}, "why": {"type": "string"},
        "tables": {"type": "array", "items": {"type": "string"}}},
        "required": ["question", "why", "tables"], "additionalProperties": False}, "maxItems": 5}},
    "required": ["lane", "answers", "ask_next"], "additionalProperties": False}
PICK_SCHEMA = {"type": "object", "properties": {"picks": {"type": "array", "items": {"type": "integer"}}},
               "required": ["picks"], "additionalProperties": False}
LINE = {"type": "object", "properties": {
    "text": {"type": "string"}, "findings": {"type": "array", "items": {"type": "string"}}},
    "required": ["text", "findings"], "additionalProperties": False}
SYNTH_SCHEMA = {"type": "object", "properties": {
    "keep": {"type": "array", "items": {"type": "string"}},
    "drop": {"type": "array", "description": "each finding of this run left out, with why; one named nowhere stays",
             "items": {"type": "object", "properties": {"key": {"type": "string"}, "why": {"type": "string"}},
                       "required": ["key", "why"], "additionalProperties": False}},
    "findings": {"type": "array", "items": FINDING, "maxItems": 10},
    "nudges": {"type": "array", "items": {"type": "object", "properties": {
        "text": {"type": "string",
                 "description": "what to do; values that change as the character plays are {column} "
                                "placeholders from a cited finding's row"},
        "gist": {"type": "string"},
        "where": {"type": "string"}, "blocked_by": {"type": "string"},
        "next_step": {"type": "string", "description": "the first thing to do, where"},
        "findings": {"type": "array", "items": {"type": "string"}},
        "verdict": {"type": "string", "enum": ["now", "at_level", "not_relevant"]},
        "at_level": {"type": ["integer", "null"], "description": "at_level: the level it becomes possible"},
        "constraints": {"type": "array", "items": {"type": "object", "properties": {
            "what": {"type": "string", "description": "the requirement, and the player's value against it"},
            "kb": {"type": "array", "items": {"type": "string"}, "description": "KB ids it comes from"}},
            "required": ["what", "kb"], "additionalProperties": False}}},
        "required": ["text", "gist", "where", "blocked_by", "next_step", "findings", "verdict", "at_level",
                     "constraints"],
        "additionalProperties": False}, "maxItems": 8},
    "patterns": {"type": "array", "items": LINE, "maxItems": 6},
    "clashes": {"type": "array", "items": {"type": "object", "properties": {
        "subject": {"type": "string", "description": "the thing both findings describe"},
        "findings": {"type": "array", "items": {"type": "string"}, "minItems": 2},
        "query": {"type": "string", "description": "the SQL you ran to reconcile them"},
        "outcome": {"type": "string", "enum": ["merged", "doubtful"]},
        "merged_key": {"type": "string", "description": "merged: the key of the new finding in `findings`"}},
        "required": ["subject", "findings", "query", "outcome"], "additionalProperties": False}}},
    "required": ["keep", "drop", "nudges", "patterns", "clashes"], "additionalProperties": False}

FOREVER_FIRST = """\
Forever first (owner, 2026-11-28): WoW Forever's meta changes, and it is not Classic. For every question, before \
you explain a result by a habit, check whether a Forever change could explain it: `kb_rule` (a static rule with \
its value, source and last_verified), `class_meta` (the character's class and spec: what changed lately, with \
dates), `news` (dated changes) and `kb_search` / `kb_get` / `kb_lookup`. A change dated inside the stretch the \
result covers (a class's talent or spell change, a dungeon XP or rested rule) is named in the finding, with \
its date, and its KB document goes in `kb`; a finding about a result a change explains says so rather than \
blaming the player. Benchmarks are, in this order: the character's own data (its median level, zone or \
session), the Polestar route (planned_s, class_planned_s, vs_route) and the Forever knowledge base. A Classic \
guide's heuristic is a hypothesis the data must confirm, never a fact you state: a Classic number (a dungeon's \
XP, a rested rate, a drop chance) is never quoted as Forever's (Forever's dungeon kill XP is 60% of Classic: \
wowstats.plan.dungeonxp). A rule you can't find in the knowledge base is "unknown"."""

# The expert questions every run asks first (owner, 2026-11-28). `shape` is
# the query to start from, over the views per grain; `benchmark` what the
# result is read against; `tables` the prep tables it reads (those the
# workspace lacks are left out). `needs` names a view or table the question
# only uses when it exists (the kill_speed view is another change's).
PLAYBOOK = [
    {"id": "waterfall",
     "question": "Where does the time of each level and each zone go: combat, flight path, ride, dead, AFK, "
                 "inside a dungeon, or idle (none of those)?",
     "shape": "per_level and per_zone: online_s, combat_s, taxi_s, ride_s, dead_s, afk_s, dungeon_s, idle_s, each "
              "over online_s, one row per level (then per zone), the levels with the least combat share first.",
     "benchmark": "the character's own median level (the median of each share over its levels) and the route's "
                  "planned_s (vs_route). Say what each state's gap to the median costs in played seconds: that "
                  "gap is the finding's `effect`.",
     "tables": ["levels", "timeline"]},
    {"id": "over-route",
     "question": "Which 3 levels ran the most over the route, in hours?",
     "shape": "per_level: level, played_s, planned_s, over_route_s, vs_route, offline_s, longest_gap_s, "
              "recorder_missed_s WHERE over_route_s IS NOT NULL ORDER BY over_route_s DESC LIMIT 3.",
     "benchmark": "per_level over_route_s (the route's planned_s). Account for offline_s and the calendar first: "
                  "a level that took weeks on the calendar with its played time on plan was a break. `effect` is "
                  "over_route_s.",
     "tables": ["levels"]},
    {"id": "biggest-lever",
     "question": "What is the single biggest lever on this character's pace, in hours at stake?",
     "shape": "Not a query of its own: set the hours at stake of the questions above side by side (each one's "
              "`effect`: the waterfall's gaps, over_route_s, the death, idle and travel costs) and take the "
              "largest that the player can act on. Propose it as a finding whose query returns that gap.",
     "benchmark": "hours at stake, the same unit for every candidate: played seconds against the character's own "
                  "median level or the route. Name the runner-up in the claim.",
     "tables": ["levels"]},
    {"id": "kill-speed-changes",
     "question": "Did the character's kill speed change by level band before and after each talent or gear "
                 "change?",
     "shape": "talent_changes (query_metric model talent_changes: date, gained, dropped) and gear_changes "
              "(per_level.gear_changes: the levels where gear changed) as the cuts; kills_per_combat_hour "
              "and kill_xp_per_online_hour per level band (level // 5) on each side of each cut.",
     "benchmark": "the character's own band before the change. Check the KB for a Forever change in that window "
                  "(class_meta, news: a spell or talent change dated near the cut explains a shift the player "
                  "didn't cause) before you credit or blame the change.",
     "tables": ["records", "timeline", "levels"],
     "needs": {"kill_speed": "The `kill_speed` view exists: read it for the kill events' speed by level band "
                             "(kill_speed, by name) and join the cut dates onto it."}},
    {"id": "dungeon-vs-questing",
     "question": "Does a dungeon trip, with its travel and the wait for a group, pay more XP an hour than "
                 "questing at the same level?",
     "shape": "per_dungeon: trip_xp_per_hour, trip_travel_s, trip_s, trip_inside_share; per_trip: trip_pickup_s, "
              "trip_travel_to_s, trip_inside_s, trip_travel_back_s, trip_handin_s, trip_xp_inside, "
              "trip_xp_quests; per_level: dungeon_vs_quest_xp_ratio and quest_xp_per_played_hour at the trips' "
              "levels.",
     "benchmark": "questing XP an hour at the same level (quest_xp_per_played_hour) and dungeon_vs_quest_xp_ratio "
                  "(1.0: even). Forever's dungeon kill XP is 60% of Classic: never quote a Classic dungeon XP; "
                  "the data and kb_rule are the benchmark. `effect`: the hours the trips cost beyond what the "
                  "same XP took questing.",
     "tables": ["dungeon_trips", "levels", "records"]},
    {"id": "death-cost",
     "question": "What do the deaths cost: dead time, the run back to the corpse, and mobs 3 or more levels "
                 "above the character?",
     "shape": "per_death: zone, level, npc_id, npc_level, level_gap_max (npc_level - level >= 3 is the high "
              "group); per_level: deaths, dead_s and the timeline's ghost_s (the corpse run) at those levels.",
     "benchmark": "the character's own median dead_s and deaths_per_online_hour per level. `effect`: dead_s plus "
                  "ghost_s over the median level's.",
     "tables": ["records", "timeline", "levels"]},
    {"id": "idle-share",
     "question": "How much of the online time is idle or standing, and where does it concentrate?",
     "shape": "per_level and per_zone: idle_s, idle_share, afk_share; per_session: session_s, afk_share, "
              "start_hour. The levels, zones and sessions with the highest idle_share.",
     "benchmark": "the character's own median idle_share. idle_s counts walking and mounted travel too: say what "
                  "it doesn't separate. `effect`: idle_s over the median share of online_s.",
     "tables": ["timeline", "levels", "sessions"]},
    {"id": "skipped-quests",
     "question": "Which quests and quest givers did the character skip or pass over, and what were they worth?",
     "shape": "per_quest_giver: giver_zone, quests_offered, quests_skipped, quests_held_back; per_guide: "
              "steps_done, steps_skipped, steps_jumped; per_quest: quest_reward_xp.",
     "benchmark": "the Polestar route (its steps against the ones done) and the quest's reward from the KB "
                  "(kb_lookup of the quest id). A held-back quest (a prerequisite or level missing) is not a "
                  "skipped one. `effect`: the reward XP of the skipped ones over the character's XP an hour.",
     "tables": ["records", "route_steps"]},
    {"id": "flight-paths",
     "question": "Which flight paths did the character not use, and which rides ran long?",
     "shape": "per_flight_node: known_flight_nodes, node_flights_from, node_flights_to; per_level and per_zone: "
              "taxi_s, ride_s, rides; per_session: flights, distance_yd.",
     "benchmark": "the route's planned_s for the travel steps and the character's own median taxi_s and ride_s per "
                  "level; the flight masters the KB lists for the zones played. `effect`: ride_s beyond the "
                  "median.",
     "tables": ["flight_nodes", "timeline", "levels"]},
    {"id": "rested-xp",
     "question": "How much rested XP did the character gain, and how much did it use?",
     "shape": "per_level: rested_xp, rested_used_xp, rested_kill_xp, rested_per_kill_xp, offline_s.",
     "benchmark": "the Forever rested rule from the KB (kb_rule rested.accrual: cite it, never assume Classic's "
                  "rate) and the character's own median use per level. `effect`: the unused rested XP over the "
                  "XP an hour of its kills.",
     "tables": ["records", "levels"]},
    {"id": "zone-outliers",
     "question": "Is there a zone far slower per XP than the character's others?",
     "shape": "per_zone: online_s, xp_gained, online_s / xp_gained as hours per 1000 XP, kills_per_combat_hour, "
              "deaths_per_online_hour, quest_xp_per_online_hour; the zones with at least a few hours online.",
     "benchmark": "the character's own median zone and the route's planned_s for the levels played there. "
                  "`effect`: online_s beyond what the median zone's rate would have taken for the same XP.",
     "tables": ["timeline", "records", "levels"]},
    {"id": "next-character",
     "question": "What does this character's run teach the next character of the same faction: slow levels and "
                 "zones, dungeons that paid, deaths?",
     "shape": "No new query: from the findings above (and per_level, per_zone, per_dungeon, per_death), the "
              "levels and zones that ran over, the dungeons whose trip_xp_per_hour beat questing, the places "
              "the deaths were. Propose it as a plan line for a new character of the same faction: where to "
              "go, where not, which dungeon at which level.",
     "benchmark": "the findings of this run and the route. `effect`: the hours the plan line would have saved "
                  "on this run.",
     "tables": ["levels"]},
]


def playbook(tables: list[str], present: set[str] | None = None) -> list[dict]:
    """The playbook's questions as the run stores them: the question with
    its SQL shape and benchmark, the tables it reads that this database has,
    and an extra clause for a view or table that exists (`needs`)."""
    have = set(present or ()) | set(tables)
    out = []
    for q in PLAYBOOK:
        extra = " ".join(v for k, v in (q.get("needs") or {}).items() if k in have)
        out.append({"question": q["question"], "tables": [t for t in q["tables"] if t in tables][:6],
                    "shape": (q["shape"] + (" " + extra if extra else ""))[:900],
                    "benchmark": q["benchmark"][:600], "playbook": q["id"]})
    return out


SURVEY_TASK = """\
The server runs a playbook of expert questions first (the `playbook` list of this section: each has its SQL \
shape over the views and its benchmark; they become the first lanes, whatever you hand in). Read the schema, \
the profile and the knowledge base contents (analysis_brief sections `schema`, `profile` and `kb`), and write \
between 10 and 25 free questions of your own about how this player plays that bear on their goals and that the \
playbook doesn't cover. Questions, not answers: each will be investigated separately with SQL and the \
knowledge base. You may run a few queries and knowledge base searches to see what the data holds before you \
write them. Hand them in with analysis_submit(pass="survey", answer={"questions": [...]}); the server puts \
the playbook first, your questions after, and cuts them into lanes. A table no question reads is a final \
check at the end, not a lane of its own: put the table in `tables` of the question that reads it."""

LANE_TASK = """\
Investigate the lane's questions with SQL (play_sql, about 20 queries per lane) and the knowledge base. Hand \
each finding to propose_finding as soon as you have it: the judge re-runs the SQL and stores it or says why \
not; fix a refused one and try once more, then move on. When the lane is done, hand in with \
analysis_submit(pass="lane", answer={"lane": ..., "answers": [...], "ask_next": [...]}): for each question \
whether the data answered it, with a one-line note and the keys of the findings the answer rests on, and up \
to five questions you would ask next. Only findings reach the player, never a note: whatever answers a question \
is a finding, an observation (action null) when there is nothing to act on. An answered question with no \
finding behind it comes back once.

""" + FOREVER_FIRST + "\n\n" + FINDING_RULES

PICK_TASK = """\
Below are questions that earlier lanes proposed to ask next. Pick the ones most worth a second round for the \
player's goals (at most {n}), by their number, and hand them in with analysis_submit(pass="pick", \
answer={{"picks": [...]}}). No queries are needed."""

COVERAGE_TASK = """\
A final check, one lane: the tables no query has read yet are named in its question. Run one query on each; \
propose a finding only where a table holds something that bears on the goals or contradicts a finding of this \
run, and answer false for the rest. It is a check that nothing was left unread, not a survey of every table."""

SYNTH_TASK = """\
Below are the findings the judge kept this run (each one's SQL re-run, its numbers matched) and the questions asked.

First, check them against each other. Group the findings by the thing they describe (for example a place, a \
level, an equipment slot, a session) and look for claims about the same thing that disagree. For each such \
clash, run a query that reconciles them, then report it in `clashes`: either `merged`, with one new finding in \
`findings` that replaces the clashing ones and states the definition it uses (what is counted, over which \
span), its key in `merged_key`; or `doubtful`, when the query doesn't settle it. Doubtful findings stay out of \
nudges and patterns.

Then rank by the hours at stake: each pace finding's `effect` (played seconds against its benchmark) is in \
the listing and the findings come sorted by it. List in `keep` the keys worth showing the player, the biggest \
lever first, and in `drop` each finding you \
leave out, with why (a duplicate of a kept one, contradicted by a reconciling query...): a finding named in \
neither stays. You may write new findings that merge or sharpen kept ones (same \
rules; the judge re-runs them too). Lead with the biggest lever: the first nudge and the first pattern say \
"the biggest lever is X, worth Y hours" (Y a placeholder over the finding's `effect` column, typed {col:dur}), \
then the others in falling order of hours at stake. The playbook's last question (what this run teaches the \
next character) becomes a nudge written as a plan line for a new character of the same faction: the levels and \
zones to watch, the dungeons that paid, the deaths to avoid. Then write at most five nudges. \
A nudge is an action, not a description: \
`text` says what to do, `where` where in game, `blocked_by` what stands in the way (empty if nothing), \
`next_step` the first thing to do, and `gist` the same in one short line; a nudge with no next step is \
dropped. Nudges are also what the page the player shares with friends shows, whole: there a nudge that names \
another player, a creature from the records, a clock time or a date, or says where the character is now ("you \
are in ..."), stays in the full view only; zones, dungeons, items and levels are fine. Then up to six \
`patterns`: plain lines that describe how the player plays, for the full view only. Every nudge and pattern \
names the finding keys it rests on. The text says "you", "the character" or the name, never he or she.

Check every nudge is something the player can act on. Look up its constraints in the KB: a required level, \
the level range of a place or instance against the player's current level, a skill requirement, a cost \
against the gold the data shows. List each in `constraints` with the KB ids it comes from, and set `verdict`: \
`now`, `at_level` (with `at_level`, the level it opens at) or `not_relevant` (the player has passed it, or it \
doesn't apply). A nudge with no game constraint has none listed and is `now`. A finding about the past stays \
a finding; a nudge built on it points at what fits the player now (the same kind of thing, in their range), \
or is not written. A nudge that names one option (a place, an instance, an item, a route) is checked against \
the others of the same kind the data holds: if one of them is strictly better on what the nudge argues (more \
upgrades for the player, more XP per hour, less time, in range now), name that one instead, or say why not. \
A nudge's text follows the finding rules for numbers: one above 100 typed by hand drops the nudge. \
Anything in a nudge or pattern that changes as the character plays (a level, a count, a percentage, a \
duration) is a `{column}` placeholder naming a column that a cited finding's query returns, never typed: \
the server fills it from the finding's row and renders it again every night. A line that types the level it \
was written at ("well behind level 32") is dropped once the character is past it. The \
server's answer lists every finding, nudge and pattern it dropped, with why.

Hand it in with analysis_submit(pass="synthesis", answer={...}). The server re-runs every reconciling query \
and merged finding, checks the nudges' verdicts against the player's level and their KB ids, and screens the \
nudges for the shared page.

""" + FINDING_RULES

PROCEDURE = """\
How a run goes (analysis_progress says where it stands; `next` in every answer says what to do):
1. survey: read the sections `schema`, `profile` and `kb` (one page at a time if your context is small), then \
`survey` (it lists the playbook the server runs first), and hand in your own 10 to 25 questions.
2. lanes: read the section `lane` once; then for each lane the server hands you, investigate and hand it in \
(the playbook's questions first, yours after).
3. follow-ups: read the section `followups` (the "ask next" list), hand in your picks; their lanes follow.
4. coverage: a final check, one lane for the tables still unread, if any.
5. synthesis: read the section `synthesis` (this run's kept findings, biggest lever first, paged), hand in \
the synthesis.
Then tell the player in a few lines what was kept, what the nudges say, and what was refused and why.
A new chat goes on where the last stopped: call analysis_progress first."""

GOALS_UNKNOWN = ("not given: if you can, ask the player in one line what they want from the game (pace, gear, "
                 "dungeons, gold...) and pass their words as `goals` to analysis_brief; otherwise go on without")


def lanes_of(questions: list[dict], per: int) -> list[list[dict]]:
    """Questions in the order given, a few per lane. The caller adds the
    playbook and the model's own apart, so a lane never mixes them."""
    return [questions[i:i + per] for i in range(0, len(questions), per)]


def tables_in(sql: str, tables: list[str]) -> set[str]:
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql or ""))
    return {t for t in tables if t in words}
