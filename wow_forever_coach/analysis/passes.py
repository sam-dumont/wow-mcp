"""The play analysis' passes, as instructions for whatever model drives it.

No model runs on the server (owner, 2026-11-18). The user's own MCP client
(claude.ai, ChatGPT, Claude Code, a local model...) reads these through
`analysis_brief` and does the reasoning; the server holds the run's state
and judges every finding (wow_forever_coach.analysis.drive):

  lanes      ten questions a player asks about their play
             (wow_forever_coach.analysis.lanes: kill speed, pulls, deaths, gear,
             talents, route pace, zones, dungeons, sessions, gold), one at a
             time, kill speed first, then most hours at stake. Each lane
             brings its facts, measured in code with their sample, basis
             and what they can't see; the model judges them, cites them
             by id in findings (the server fills the numbers) and asks what
             else it wants with play_sql, query_metric and the knowledge
             base, with no cap;
  synthesis  every lane's kept findings, distilled, compared with each
             other (clashes get a reconciling query, then one merged
             finding or both marked doubtful), ranked, and nudges (actions,
             the only part the shared page shows) and pattern lines (full
             view) written, each nudge with its feasibility.

Owner, 2026-12-01: "one smaller prompt for each lane and then aggregate
them": each call carries one lane's facts, a few KB, so a whole run fits one
chat; and "why is it stopping?": nothing tells the model to stop or to go
on in a new chat.
"""

from __future__ import annotations

from .synthesis import PRESCRIPTION

INTRO = """\
You are looking at one World of Warcraft: Forever character's play history, recorded in game by the Polestar \
addon and prepared by the server. The player wants to understand how they play and what to do about it. You \
run the analysis, one lane at a time: each lane is a question players ask (kill speed, pulls, deaths, gear...) \
with facts the server measured for it. You judge what they mean, connect them, and say what to do; the server \
keeps the run's state and judges every finding.

Your tools (the wow MCP server): `propose_finding` hands one finding to the judge; `analysis_submit` hands in a \
lane or the synthesis and answers with what comes next; `query_metric` (with `list_metrics` for the names) and \
`play_sql` (one read-only DuckDB SELECT; analysis_brief section `schema` lists the tables) answer anything the \
facts don't; `kb_search`, `kb_get` and `kb_lookup` reach the knowledge base: game reference (spells, items, \
quests, NPCs, zones, talents) and sourced statements, each with its source and last_verified. Ask as many \
queries as the question needs. Pass the character's name as `char` on every call. \
`rules_in_force` (in this brief: a chat's start section, a lane of its own, the synthesis) lists the balance \
changes Blizzard made that apply to this character, newest \
first: apply them, and when advice or a comparison across their dates depends on one, say which and its date. \
Its `coming` lists the changes announced for a later day (`when`): say what changes and when. A lane of its \
own carries the changes on the mechanics its question turns on; `not_here` counts the others by mechanic, \
which the synthesis applies.

Two rules for everything the player sees (owner): it is actionable (what to do, where, what blocks it, the \
next step; a fact with nothing to do about it is an observation, kept apart), and it is gender-neutral (the \
character's name, "the character" or "you", never he or she)."""

FINDING_RULES = """\
A finding is something the data shows. Its `title`, `claim` and `action` are plain words for the player in \
which every measured number is a placeholder naming a column: {col} for the FIRST row, {rows[1].col} for a \
later row (up to rows[19]), typed as {col:dur} (seconds as hours and minutes), {col:pct} (a column whose \
unit is percent or a share), {col:gold} (copper as gold, silver and copper), {col:int} or {col:.1f}. \
The server renders them, and again every night, so the \
text always shows today's value. You never type a number the data measures: "You died {deaths} times" \
stands, "You died 3 times" is refused.

Its evidence is one of three:
- `fact`: the id of a fact in a lane's brief ("gear.weak_slots"). Its placeholders name the fact's columns, \
its rows are the fact's rows in the order shown. The server fills `expect` and adds the fact's `caveat` to \
the claim once (a drop's odds and sample, what blocks a source, a kill speed's like-for-like reading): \
don't write it out yourself. Prefer a fact whenever one measures what you say. A finding that connects \
lanes cites up to four facts, any lanes, as a list (["gold.riding", "zones.travel"]); then each \
placeholder names its column under its fact's alias, the id with dots as underscores and two underscores \
before the column: {gold_riding__riding_gold_gap_copper}, {rows[1].zones_travel__flights}. That \
connection is what the analysis is for: say what one fact means for another.
- `metric_query`: a query_metric call, for what no fact holds.
- `sql`: one play_sql SELECT, when neither does. With metric_query or sql, `expect` holds the values of the \
first row's placeholder columns exactly as the query returned them; the judge re-runs it and refuses a \
mismatch.

Any other number you write goes in `constants`, each as {"value": 30, "label": "level"} (level, top-n, \
threshold, game-rule from a knowledge base document cited in `kb`, patch, group-size, ordinal); a count, a \
time or a share is never a constant. Describe what the player chose to do by what it cost and what it paid, \
never as a fault; never guess why a session stopped. A kill speed is never said bare: with its like-for-like \
index or the reason there is none, and the mix of fights behind it: cite the kill_speed facts, which carry \
both; a seconds-a-kill read with metric_query or sql is refused. \
Null is unknown, never 0: say what it can't see.

Pace: a level's pace is its played time (played_s against planned_s, or vs_route); its calendar time \
(calendar_s) also counts the days the game was closed (offline_s, longest_gap_s). A finding about a slow \
level accounts for the offline time first; when recorder_missed_s is above 0, part of a silence was play the \
Recorder missed. Gear: the advice scores every item for one spec (gear.scored_for: the player's setting, else \
the talents); gear.bis_pct and gear.fit say how each worn item does for it. A finding that judges a worn item \
names that spec, and says when the item is built for another spec or class.

Every finding carries an `action`: `do` (what to do, concretely: with which item, quest, place, skill or \
habit), `where` (in game, or when), `blocked_by` (what stands in the way: a level, gold, a skill, a group; \
empty if nothing) and `next_step` (the first thing to do, where). Placeholders work there too. When the data \
shows something with nothing to act on, send `action: null`: it is kept as an observation and shown apart \
(propose it again with an action if there is one). The judge refuses an action too vague to act on. An \
action is for the character now: its `where` and \
`next_step` fit its current level range, zone and gear. A finding about a level already past (route.levels, \
route.breaks) is kept as an observation whatever its action says; what it teaches for now goes in a nudge."""

FINDING = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "description": "a short stable slug, lowercase and dashes"},
        "title": {"type": "string"},
        "claim": {"type": "string"},
        "fact": {"type": ["string", "array"], "items": {"type": "string"}, "maxItems": 4,
                 "description": "the id of the fact the finding reads (a lane's facts), or a list of up to 4 "
                 "from any lanes: the server fills expect"},
        "metric_query": {"type": "object", "description": "a query_metric call, for what no fact holds"},
        "sql": {"type": "string", "description": "one play_sql SELECT, when neither a fact nor a metric holds it"},
        "expect": {"type": "object", "description": "with metric_query or sql: the first row's placeholder values"},
        "holds": {"type": "string", "description": "optional condition over the row's columns that stays true "
                  "while the finding holds"},
        "effect": {"type": "string", "description": "optional: the column with the played seconds concerned"},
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
    "required": ["key", "title", "claim", "relevance", "action"],
    "additionalProperties": False,
}
LANE_SCHEMA = {"type": "object", "properties": {
    "lane": {"type": "string", "description": "the lane's id, as the server gave it"},
    "read": {"type": "string", "description": "what the lane says about this player, in two or three sentences, "
             "for the synthesis (never shown to the player)"},
    "findings": {"type": "array", "items": {"type": "string"},
                 "description": "the keys of the findings this lane stored, most important first; [] when the "
                                "lane holds nothing worth saying"}},
    "required": ["lane", "read", "findings"], "additionalProperties": False}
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
        "required": ["subject", "findings", "query", "outcome"], "additionalProperties": False}},
    # The dated prescription over the plan's computed items (wow_forever_coach.analysis.synthesis, plan.task).
    "prescription": PRESCRIPTION},
    "required": ["keep", "drop", "nudges", "patterns", "clashes"], "additionalProperties": False}

LANE_TASK = """\
Read the lane's question and facts. Judge what they say about this player: what stands out, what it costs in \
time, what to do about it, and what the facts can't tell (their `cannot_see` and unknowns). Ask whatever else \
the question needs with query_metric, play_sql and the knowledge base. Hand each finding to propose_finding \
as soon as you have it, citing the fact it reads; the judge stores it or says why not (fix it and send it \
again). Then analysis_submit(pass="lane", answer={"lane": ..., "read": ..., "findings": [...]}): the answer \
brings the next lane, and after the last one the synthesis."""

SYNTH_TASK = """\
Below is every lane of this run, distilled: its question, the hours at stake, what you read in it, and the \
findings the judge kept from it (each one's evidence re-run, its numbers matched). Lanes whose facts \
failed are listed with why.

First, check them against each other. Group the findings by the thing they describe (for example a place, a \
level, an equipment slot, a session) and look for claims about the same thing that disagree. For each such \
clash, run a query that reconciles them, then report it in `clashes`: either `merged`, with one new finding in \
`findings` that replaces the clashing ones and states the definition it uses (what is counted, over which \
span), its key in `merged_key`; or `doubtful`, when the query doesn't settle it. Doubtful findings stay out of \
nudges and patterns.

Then list in `keep` the keys worth showing the player, most important first, and in `drop` each finding you \
leave out, with why (a duplicate of a kept one, contradicted by a reconciling query...): a finding named in \
neither stays. Then write the findings only this pass can: ones that connect lanes, each citing the facts \
it joins as a list (`fact`: ["gold.riding", "zones.travel"]), a to-do with where, blocker and next step, or an \
observation; and findings that merge or sharpen kept ones. Same rules; the judge re-runs them too. Then \
write at most five nudges. A nudge is an action, not a description: \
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
How a run goes (`next` in every answer says what to do):
1. lanes: the brief brings the first lane; each analysis_submit(pass="lane") brings the next: the lanes the \
goals name first (`routing`), then kill speed, then the others by hours at stake, until every lane of the run \
is handed in. A focused run (analysis_brief with `lanes`) holds only the lanes it names.
2. synthesis: the last lane's answer brings every lane distilled, the synthesis task and the plan (computed \
numbers for a dated prescription); hand it in with analysis_submit(pass="synthesis").
Then tell the player in a few lines what was kept, what the nudges say, and what was refused and why."""

GOALS_UNKNOWN = ("not given: if you can, ask the player in one line what they want from the game (pace, gear, "
                 "dungeons, gold...) and pass their words as `goals` to analysis_brief; otherwise go on without")

