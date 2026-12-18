"""The play analysis (full view only): prep, recheck, judge, keep.

1. prep: the character's events from VictoriaLogs into an in-memory SQLite
   database, facts and neutral sums only (wow_forever_coach.analysis.prep);
2. explore: the user's own MCP client reads ten lanes, one at a time,
   each a question with facts measured in code (wow_forever_coach.analysis.lanes),
   judges them, asks its own questions with query_metric, read-only SQL
   and the knowledge base, then writes the synthesis
   (wow_forever_coach.analysis.passes), through the MCP tools
   (wow_forever_coach.mcp.analysistools). No model runs on the server
   (owner, 2026-11-18): the server holds the run's state and judges
   (wow_forever_coach.analysis.drive);
3. judge: each finding's evidence (a fact, a metric query or SQL) runs
   again and must give the numbers the model saw; the text is rendered from the re-run
   (wow_forever_coach.analysis.verify);
   the synthesis' clashes, nudges' feasibility and shared lines are checked
   the same way, in code;
4. recheck, nightly: every kept finding runs its SQL again on today's data;
   one that doesn't hold fades and is dropped once its weight is under
   MIN_WEIGHT. One that holds is still applicable (`last_checked`); it is
   better supported (weight, `confirmations`) only when there is play the
   last support didn't see (`data_mark`). No model. Only under the
   definitions it was judged with: a finding whose build (its `manifest`,
   wow_forever_coach.analysis.manifest) had another prep version, semantic model or
   reference data is "to revalidate" instead, until an analysis proposes
   it again.
5. keep: findings, nudges and the shared page's pattern lines go to
   ANALYSIS_STATE_DIR/chars/<char>/analysis.json, ranked, one file per
   character.

The knowledge base (kb.py, SQLite FTS5, every document with its source):
the Forever client's spell, zone, talent and class tables from wago.tools
(daily, cached); Polestar's forever-db quests, NPCs and items, its guides'
notes, dungeon runs, route model and rested constants, quoted
(data/kb-reference.json.gz, rebuilt with tools/kb/export.py from a Polestar
checkout); short levelling notes in data/kb/, written by an LLM from the
sources each names and labelled so. Forever first, Classic Era labelled
where it is the only source; no Wowhead, Icy Veins, Reddit or armory pages.

Where it shows: public, nothing. /zogzog/: the nudges as cards the server
builds from structured fields (verify.shared_card: what to do, the quests,
items and dungeons the nudge's KB ids name, the level it waits for), and
time per level. No text a model wrote goes there: a wording screen can't
promise free text never says where the character is now (review of 9 Dec
2026: "leave your present location in Duskwood" passed it). A nudge with
nothing allowed to name has no card; pattern lines stay in the full view.
Served by the full view on ANALYSIS_SHARE_PORT (that and nothing else) to
the publisher (ANALYSIS_SHARE_URL), which rebuilds each card's words
(verify.recheck_card) and seals them. Full view: everything, /api/analysis, the "How you play" section and
the MCP tool play_analysis.

Nothing from Battle.net enters the database, so the kept file holds only
the player's own game data (kept forever, like the events themselves). The recheck runs
nightly inside the full view's process group (start_schedule), for every
person on the server one after another, each in a child process with a time
cap, or `wow-forever-coach analyse`, and logs one JSON line per character (event
analysis_recheck).

Environment: VL_URL, VL_ARCHIVE_URL, LOGS_FILTER, DEFAULT_CHAR (as the UI),
ANALYSIS_STATE_DIR (unset: off), ANALYSIS_HOUR (4, local: WOW_TIMEZONE, Europe/Brussels),
ANALYSIS_SHARE_PORT, and the KB's MODEL3D_CACHE_DIR / KB_GAME_TABLES.

The package's modules import one way. At the bottom, statefiles (the
character's analysis.json, its folder lock and migration) and readable (the
tables a driver's SQL may read); keeping (weight, rank, the nightly recheck of
each finding) above them; runner (one run, `wow-forever-coach analyse`), schedule (the
nightly pass) and served (what the views and tools show) on top. This file
imports nothing, so reading one module doesn't load the analysis.
"""
