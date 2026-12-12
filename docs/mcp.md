# Ask your assistant about your character (MCP)

**For:** self-hosters and contributors who want the details behind the MCP. **At the end:** you know how the tools, the plans, the play analysis and the login work inside. To connect only: [Connect your AI](ai/connect.md).

The full view serves MCP tools at `/mcp`: add it as a connector in claude.ai
(web, desktop, phone), Claude Code, ChatGPT or any MCP client. Most tools
compute their answer in code from the character's events, the same numbers
the page shows: no model runs on the server for them, and the same data gives
the same answer. The client's model picks the tools and writes the reply, in
your own account, at no cost beyond your plan.

**The analysis is the client's too.** The `analyse` prompt has the client's
model ask its own questions of the data; the server prepares the data, holds
the run's state and judges every number: a kept finding is one whose numbers
match its saved query on a re-run, and the query is kept with it for you to
read. That checks the numbers, not the reading. The one exception is opt-in:
a host who configures an AI provider has the server run the analysis itself
after `ANALYSIS_STALE_PLAYED_HOURS` of play without a refresh
([Server-side analysis](self-host/server-analysis.md)); no MCP call and no
button starts one. The character page's **Ask Claude** and **Ask ChatGPT** links
open a new chat (`https://claude.ai/new?q=`, `https://chatgpt.com/?prompt=`: ChatGPT's `?q=` would send it at once) with
one instruction typed in, "Using the wow connector, run the analyse prompt
for <character>.", and nothing else: no data in the link, nothing sent
until you press send.

It is off in `VIEW=public`: every path below answers 404 there. In the
full view the MCP is off too until `MCP_PUBLIC_URL` is set.

## Tools

The same list, generated from the server's registry with every argument:
[Tools and prompts](reference/mcp-tools.md).

| Tool | What it answers |
| --- | --- |
| `data_status` | Running wow-stats version, bundled data releases and builds, last accepted source change, weights fetch date and KB digest weeks. Takes no arguments and works without any characters. |
| `character_summary` | Level, XP, gold, time in this level, pace over the last 3 levels (XP per hour of leveling, flights in; `pace` gives the XP per played hour on the same XP and `a_level`: a level's leveling and played time, with the hours a level that went to professions, town, AFK and unrecorded play, as the page's Pace tile says it), ETA to the next, the talents now (`talents`, with its source and read time, or `talents_why`), `analysis_status` (where the play analysis stands and how to refresh it), and `play`: how the player plays in one read (group share, XP by source, time on foot, downtime between pulls, deaths, gold (net, spent, income, unexplained, recent against earlier), professions, pull size, damage make-up), each field with the source that answered, its n, basis, what that source cannot see and its metrics, or `unknown` when no source has it. `chars` all: every character in one call, one row each |
| `levels` | Time per level, slowest and median, from Polestar's splits; `over_your_pace`: the levels that cost the most time over the route's plan at the player's own pace (`your_pace`), biggest gap first, each level with its `expected` time; XP per played hour and per hour of leveling (`leveling` and `xp_per_leveling_hour`, with `other_h`: the hours that weren't leveling), and the purse per level (`gold`: net, income, spent, or why none) |
| `sessions` | Play sessions (330 s without a Recorder record ends one), with XP, deaths, quests, dungeons, who you grouped with; `totals` sums every session of the range, not only the page |
| `zones` | Time, XP and deaths per zone, XP per hour; `from_level` and `to_level` keep the time and records at those levels (a zone record over a ding counts on both sides) |
| `quests` | Where a quest is picked up, handed in and done, with map coordinates and objectives' spawn points or drop sources; by `quest`, `zone` or `zones` (several in one call), `near` the character, `open` (the quest log) |
| `guide_steps` | Time per guide step, steps you jumped or skipped, and the guide's expected time on Polestar's route |
| `deaths` | Deaths by zone and what killed you |
| `dungeons` | Runs, length, XP per hour. With `options`: dungeons ranked, fits now or opens at level N; one more run at your level now (`gain`: time, XP, share of the level, XP/h against your recent XP rate (`pace_xp_per_hour`: XP per hour of leveling, flights in, over the last 3 finished levels (per played hour without the Recorder on them), or the planner's questing rate before one, `pace_from` says which), the quests to pick up; the same line as the Overview and the Dungeons panel); expected gear per clear, top items (with `bis_pct`, `bis_pct_worn`, `delta_pct`); for done ones a redo verdict and the loop numbers. `sort` gear: the most expected gear per clear first; `dungeon`: one dungeon with all its loot |
| `players` | Other players the character keeps running into, one row a person whatever named them: days seen, days grouped, contexts, level, class, zones, and `sources` (what named them: the combat log, ForeverDB_Helper, Polestar's probe; what each can see). A regular is someone seen on two different days. With `groups`: also the dungeon runs with group size, bosses, wipes, deaths and who was in the party (`names_known` when some names are missing) |
| `prices` | Auctionator scans for your ruleset and faction (feed `wow-prices`). Shared installs pool observations for the same house. `item` matches every word; `items` prices a list of exact names or ids in one call, `not_found` for the rest |
| `inventory` | What the character holds in its bags and bank with counts (feed `wow-bags`), filtered by part of a name or an id, and when each was read: the bank is as of the last time you opened it, and `note` says so past 3 days. A shipper from before the counts gives the IDs only, `counts_known` false. `group` sell with `sort` value: what to sell, worthiest first, with `selection_value` |
| `professions` | Per crafting profession: skill and cap, recipes known, patterns held, the skill-up route from Polestar's profession guide up to `target` (crafts in order with counts, bolts first, recipes to learn, trainer ranks), the mats against the bags and bank (counts) priced at vendor and auction house prices, the gold against the character's gold and riding goal, and the crafted gear it opens, craft or buy. `item`: one crafted item's recipe, mats and price; `items`: craft or buy for several in one call, every profession searched; `farm` without `profession`: every crafting profession's farms; `favor_plan`: the Merchant's Favor patterns to buy for gear, with the crates, writs and gold to earn them, opening with the model in one line (reputation in order: the first crate, the one-time quests, then writs; Favor is each pattern's price, paid with crates). `train_next`: the next rank's trainer for the character's side with zone, spot, continent and how hard it is to reach, from data (inside a dungeon with its levels and way in, the rank's level, the other side's capital, another continent), said first when the only trainer is hard to reach (Annora, Artisan Enchanting, inside Uldaman). `writs`: the Craftsman's Writs in one call: each writ on the character's auction house with the item it asks, its profession, reputation (the rank Polestar's guide names at its reputation since the 2026-12-08 hotfix, else the 175-300 range by rank; one-time quests now, completed ones left out), the writ's price, the item's cheapest cost (held, auction house, vendor or a known recipe), the total and gold per rep, the turn-in NPC with zone and continent; the writs in the bags or the quest log; the reputation to the next standing and the cheapest writ set for it grouped by turn-in continent and zone, against the cheapest on one continent; You're Hired! and Special Deliveries first, with where the character stands on them. Data: `data/craft-reference.json` (`tools/craft_reference/export.py`), `data/forever-reference.json` `writs` |
| `gear` | Per slot what is worn, the best item at this level and the next within 3 levels, then the next upgrades with where to get them, the slot furthest from BiS first; the spec’s levelling profile through 59 and its PvE or PvP profile at 60 (`mode`: Leveling, PvP, PvE; without it, the mode picked on the gear page, else Leveling; credit `source`). Each item carries the page's badge: `bis_pct` (its share of the slot's best at this level, 100 is BiS), `bis_pct_worn` (the worn one's, null for an empty slot) and `delta_pct`. [Gear reference](gear-reference.md). With `options`: per slot, every source kind with its cost: quest (where), dungeon (whole-trip time / drop chance), world drop (luck, AH), craft (skill needed), Favor pattern, auction house, and any other kind a source carries, every slot by default; each item with `bis_pct`, `bis_pct_worn`, `delta_pct`. `slot` or `item` narrows it to one slot or item |
| `route_reference` | Expected time per level, per guide and per step on Polestar's route (see "Route times"). With a class and no level, the table is that class's own, and `class_totals` gives every class's whole route in the one answer, fastest first |
| `next_moves` | "Besides following Polestar, what should I do now?" Upgrades in reach (with the same `bis_pct`, `bis_pct_worn`, `delta_pct` as `gear`), dungeons that drop them, profession trainer visits due, rested XP, time to the next level, the pace against the route with the Overview's verdict on it (`pace_verdict`), the Favor gear plan (`favor_plan`); each point with the data it came from |
| `sanity_check` | "Is there anything stupid I'm doing?" Death clusters (zone, creature, level gap) with the likely killer, guide steps far over plan, steps passed over, upgrades not taken, a capped profession, unspent talent points, slow levels; each finding with its data. `combatlog` says what the combat log holds for the character (state, fights, how many of the deaths listed are inside one), and the note is written from it. An Enchanter's bare slots are its own to do only where its skill reaches the lowest recipe for the slot; the others say the skill they need |
| `plan_session` | A time-boxed plan for the next `hours` (0.5 to 8), with `constraints` in plain text ("no dungeons", "level tailoring") and `context` (`levelling`; `max-level-pve` and `pvp` answer "not supported yet" with KB pointers). Returns the estimator's `facts` (every number), the `blocks`, and `options`: the route and up to two runners-up priced as `price_options` prices them, for the client's model to choose from. See "Session plans" |
| `check_plan` | A write-up of the latest plan against its facts and the player's own constraints: lists every number in the text that neither the facts nor the priced options hold (a number another tool gave goes in `other`, `[{value, tool}]`, and is listed back; dates and links aren't checked), and every sentence that breaks a constraint from `plan_session` (an activity ruled out, such as "no dungeons", or more time than the plan has), naming it. `ok` is true when it found nothing |
| `price_options` | Prices up to 4 options for the next `hours`, each a list of parts run in order (the route, a dungeon by its legs, other): per part and option the seconds, XP and level reached, each with its basis, whether it fits, the route's XP over the same seconds (`vs_default`) and what can't be priced (`cant_price`). Without `options`: the route and the best dungeon trip. Stores nothing |
| `how_did_my_plan_go` | Planned and actual online time per checkpoint, plus the calibration factor for the next plan. For dungeon forecasts saved before entry, it reports the number of matched trips and mean absolute error in seconds and XP, separately for modeled and personal-run forecasts. The XP ranking counts pairs of eligible dungeons you actually played. The three latest decisions show what happened to the first pick. |
| `next_step` | The next 30 to 45 minutes: the first block of a short plan, the town errands, what to drop |
| `mount_goal` | Each riding tier (from the KB's `rules.json`): gold needed, gold left, net gold per hour over the recent sessions and all-time (`rates`, each window with spent, income and the unexplained part), three ETAs in played time (the recent rate, the all-time rate, the income rate: the time if nothing more is spent) and in levels, `purse_fell` when the purse fell over the window (no time at that net rate), priced options to speed it up; what isn't known (the time to a level past the route's clock) is listed under `unknown` |
| `whats_new` | Analysis findings new, held again on newer play or dropped in the last `days` (7 by default), and the nudges |
| `kb_search` | The knowledge base, full text, each hit with its source URL, type, confidence and scope (`forever` or `classic_fallback`); `scope` filters; `full`: each hit's text in the same call, no `kb_get` after |
| `kb_rule` | One static rule (`riding.apprentice`, `rested.accrual`...) with its value, source and `last_verified`, plus any other lane's differing version under `conflicts`, or "unknown" |
| `kb_topics` | The research catalogue by lane (game rules, dungeons, levelling, economy and professions, PvP, raids): counts and the day each was checked; with `lane`, its documents, contradictions (with sources) and open questions |
| `class_guide` | How to level the character's class at its level (or `class` and `level`): the levelling spec, the guides' reference talent picks for this bracket and the next (`reference_talents`: a median over the guides, not the points to spend, with `reference_guides`: each guide's URL, build and what it takes instead; from the character's current talents on Battle.net when the MCP may read them, see below), the trainer spells to buy now and next (for the character's own class and level, `train.now` is only the ranks its recorded spellbook lacks, newest level first, the newest ten one by one and the rest counted and priced under `older`, with `cost` as 2g 20s beside `cost_copper`, each priced by the first that has it: what the trainer's window asked this character, Forever's list price times the character's discount, Forever's list price, then Classic's table as an upper bound (`cost_from` on that row, `cost_basis` counts the ranks per basis); the spellbook is Altoholic's, then the Recorder's learn records, then the ranks the combat log shows you cast, and `sources` names the ones used) with the class trainers in the capitals of its side, stat priority, solo play, dungeon role, class quests, mistakes and the respec moment; every statement with its source, date, confidence and scope, and the contradictions between sources (the KB's `classes` lane). `to_level`: the talent path from the level to it, one pick a point |
| `class_meta` | The state of the meta for the character's class and spec (or `class`, `spec`, `level`): how each spec stands, the build, stat priority, gear, enchants by slot, consumables, professions and what changed lately, every statement with its source, date and confidence (the KB's `class-meta` lane and the weekly meta pass); for the character, how close it is: a 0-100 score from its talents, gear and enchants, and the top gaps with where to fix each and what is coming that concerns it, with the prep it needs (see "How close am I to the meta" in the player's guide) |
| `talent_changes` | The character's talent changes from every source, none hidden: the Recorder's learned talent spells (to the second, no points per tree), WoWSims Exporter's saves (points per tree and ranks; as of v3.2.20 it saves by itself only at the level cap), Altoholic's spellbook, ForeverDB's talent captures, and Battle.net's last 3 weeks (read live, kept nowhere). Each change names its `source`, its `basis` (`event`: the change itself; `reads`, `first_seen`: between `window_start` and `t`) and its window. `sources` lists each one with what it can and can't show and its `status`: `current`, `outpaced` (other sources stored changes after its newest read, so its newest value may be old), `no_events`, `unavailable`, or `behind` for Battle.net when its newest read shows a build an addon's earlier capture has grown out of (no tree with more points, fewer in total: the profile lags the game; `behind` names the capture). `disagree` lists where two builds differ now (WoWSims Exporter, ForeverDB, and Battle.net's newest read), with every value and `behind`, the source whose build the fights are not filed under. `not_recorded` names talents the addon can't save. Newest first. A Battle.net change is dated between two of its reads (2 hours apart; `outage` when reads were missed and the window is wider) and listed only where no addon that reads the whole build has a read on both sides of it; a late read is no change, and neither is the profile catching up with what the addon already captured. `fight_builds`: the combat log's fights by the talent build in force, from the best source whose build holds the whole fight (ForeverDB, then WoWSims Exporter, then Battle.net between two of its reads; an addon's newest build stays in force until a stored source saw a talent change or a level gained, and a late Battle.net read holds no fight past the start of the window the addon saw the change in; a fight no read holds, between two captures of an addon, is placed by the character's level then, basis `level`: the earlier build at the level of its points, which is certain, and above it the build that level's points give, on the assumption that each point was spent at its ding, the builds in between only when the whole gain is in one talent), with fights, kills, `dps` and `s_per_kill` per build (one row per build whatever the source: every source's build is told in the class's three trees in the game's order, and `sources` says who read it for how many fights), and `unknown` for the fights with none and why (`change_window`, `before_first_read`, `after_newest_read`, `source_outpaced`, `talent_order`, `no_source`). It is joined for the answer and kept nowhere (`keepable: false`): nothing from Battle.net enters the prepared tables, so a kept finding can't quote it. `vs_meta`: the build now scored as `class_meta` scores its talents, and each change and fight build beside the meta's points per tree at the level its points reach, with the talents gained that the meta doesn't take by then |
| `news` | What's new on Forever: this week's digest from the weekly KB pass (or everything `since` a day, or an earlier `week`), one line per item in our words with its category, day, source and who it concerns (classes, levels, roles), the character's first (or filtered by `class`, `level`, `role`); the events to come with their announced day, or "announced, no date"; and `community`, what players are saying on the forums and r/wowforever (opinions, never facts; `category=community` for those alone) |
| `skills` | The how-to skills below, for a client that gives the model tools only: the list (name and description), then a skill's `SKILL.md` or another of its files by `name` and `file`, byte for byte what the Skills extension serves. Reads no player data |
| `play_analysis` | The character's kept analysis: findings with their SQL, nudges with feasibility, the shared lines, `last_run` (with `build`, the manifest that run read) and the recheck, and `analysis_status` |
| `analyse` | The `analyse` prompt as a tool (ChatGPT has no prompts): the procedure and where the run stands |
| `analysis_brief` | The play analysis' brief: `start` (the rules, the ten lanes in order and the lane to do now with its facts), `lane` (that lane again; with `lane: <id>`, that lane whole for a subagent, with the rules and the `run` id), `synthesis` (every lane distilled, once all are handed in), `schema` (the tables `play_sql` reads, 12,000 characters a page) |
| `play_sql` | One read-only SELECT on that database, paged (40 rows by default, 60 at most, 1,000 deep, 6,000 characters a page). It runs in a child process with 512 MB over the data and the query's timeout: a query past either fails alone, with a plain error, and the server carries on |
| `list_metrics` | The semantic layer's catalogue ([Semantic layer](reference/semantic-layer.md)). Without arguments an index that fits a client's output limit: each model in one line with its metrics' names, the views per grain, the dimension names and the time grains. With `names`, `model` or `search`: each metric's kind, unit, definition, caveats and dimensions, and the views' columns (40 metrics a call) |
| `query_metric` | Named metrics grouped, filtered and cut by day, week or month; the server writes the SQL from the model file and returns the rows, that SQL with its bound parameters and each metric's definition. A metric counted in copper also gets a `<metric>_gold` column (16g 72s 10c), so nobody converts by hand |
| `propose_finding` | The judge: re-runs the finding's evidence (a lane's `fact` by id, a `metric_query` or SQL), checks every number, `expect`, `holds` and KB ids, then stores it for the character or refuses it with the reason |
| `analysis_submit` | Hands in a lane (its answer brings the next lane, after the last one the synthesis) or the synthesis (which lists in `drop` each finding it leaves out, with why); the server checks it and answers with what comes next. With `lane` (and `run`): that lane only, once, and no other lane comes back; with `missing` too, that lane is handed in missing, with why |
| `analysis_progress` | Where the run stands (lanes done, open and failed, each lane's state in `lanes.each`: open, handed in or missing with why, its queries and findings; queries, proposed, verified, refused with why), the next step, the last run and the nightly recheck. `resumes` says what going on keeps when the run sat for an hour or was another driver's. While the server's own run of the character goes, this and every tool that drives a run answer `refused: "second_driver"` with who runs it, since when and where it is. The other way round, while an assistant drives (its last call under 60 minutes ago), the server's timer waits ([one driver per run](self-host/server-analysis.md)) |
| `kb_get`, `kb_lookup` | Knowledge base documents (up to 10) and names (up to 100) by id |
| `dashboard_refresh` | Refreshes the caller's play analysis on the client: their own model runs it, so it costs the server nothing and starts nothing there ([Server-side analysis](self-host/server-analysis.md)). Picks the character whose analysis is most out of date (or `char`) and returns `analyse`'s answer for it, plus `do` (analysis_brief, the passes, then analysis_submit, which refreshes the dashboard and resets that character's timer) and `then`, the caller's other characters with play since their refresh, one run each. Under `server_automatic_refresh`, the server's automatic refreshes only: each character's play since its refresh against the threshold, the last refresh and who did it, whether an automatic refresh of theirs runs or waits, `last_try` (how the last one ended, each run's lanes with their status, calls, tokens and cost, and why one didn't finish; `unchanged` when the facts were the ones the last analysis judged and no model was called), `budget` (`scope: "install"`: every person's runs this month against the one cap) and `yours` (`scope: "you"`: the caller's own runs, cost and tokens) |

Every tool about a character takes `char` (default: `DEFAULT_CHAR`, else
the character seen last); `data_status`, `kb_rule`, `kb_topics`,
`list_metrics`, `skills` and `market` take none. A name that isn't one of yours is an error (`isError`) naming your
characters; a character of yours with nothing arrived yet is not, and says so
under `missing`. An unknown metric in `query_metric` or `list_metrics` is an
error too. Time ranges take `7d`, `36h`, `2w` or an ISO date. Rates per hour are
rounded to a whole number, the same in every tool and page.

Every answer about one character carries `coverage`: what it stood on, one
entry per source (`recorder`, `polestar`, `gear`, `quests`, `prices`,
`battlenet`, `combatlog`, `foreverdb`, `foreverdb_armory`), each `{state, as_of, gaps, fix}` with `state` one of
`complete` (arrived, no hole found: only the Recorder and Battle.net are
looked at for one), `partial` (arrived with a hole), `unavailable` (nothing arrived;
`fix` is the one thing that brings it) or `unknown` (the store didn't
answer; for ForeverDB, see below). The Recorder's `gaps` are exact: a finished level whose Polestar
split (the game's own played time) is longer than the Recorder's sessions in
it, `{level, from, to, off_s}`. `sessions` marks the newest session of such a
level with `recorder_off`. Polestar's `gaps` are the finished levels after
its first split that have none, `{level}`: any count over the climb misses them. The combat log's (optional, off by
default: the fights, so damage and dps) is `unavailable` without any fight or anything read, carries `logged` `{from, to, lines, unread, logs, advanced, version}` when the shipper says what it read of the logs (the log was on between those times, with Advanced Combat Logging or not), is `partial` with `lines` when only an older shipper's stored lines say the log was on, and `partial` with `gaps` `{from, to, kills}`
(a run of the Recorder's kills outside every fight spanning 15 minutes or more, the Recorder's own gap minimum: logging off then; a shorter run is a kill the log has no fight for, such as another player's kill near you) and `{from, to, fights_without_damage}` (Advanced Combat
Logging off, or a layout the shipper doesn't read), its `fix` the step for now. The pages draw no line for it: no page
shows fights. ForeverDB's (optional: your own kill and drop counts) is `unavailable` until
one of its own records arrives (its PvP rank in the same feed may be Syndicator's or Altoholic's, which doesn't count),
`partial` when batches of its outbox left before the game saved them, `gaps` `[{batches_lost, batches}]` since the
shipper started counting, with the setting that causes it as the `fix`; a rate then reads over fewer kills, never a higher chance;
`complete` with `loss: none` when the outboxes counted and nothing was lost; `unknown` with `loss: unknown` when no run
carried a count (a shipper of 0.13.5 or before): its records arrived and are read, and how many batches were lost was
never measured, so no gap, no `fix` and no claim either way.
ForeverDB's talents and worn gear have their own entry, `foreverdb_armory`, since a player can have them without any kill
or drop record: `complete` once either arrived for the character, `unavailable` with the install step before, and
`partial` when the shipper could not read them because their format changed: one gap per part, `{part, line}`
("ForeverDB's talents could not be read: its format changed."), until a shipper reads it again.
`query_metric` and `play_sql` (its first page) carry the same value as every other answer. A count from a source that sent nothing is
`null`, never 0: `deaths` and `character_summary` without any Recorder
record. All of it comes from what is stored (`wowstats/coverage.py`).

Every answer computed from a character's events also carries one top-level
`as_of`: the newest event time (UTC, to the second) of the data it read. The
MCP and the page read one character's events through the same in-process
event cache (`wowstats/eventcache.py`), so a model and the player can check
they look at the same snapshot: the page's `/api/char` carries the same field.
`query_metric`, `play_sql` and the other analysis tools say the snapshot their
workspace was built from; `mount_goal`, `next_step` and the planner's other
answers the one their (two-minute) inputs were gathered from; `check_plan`
the one its plan was made from; `play_analysis` and `whats_new` the one the
last run read, and each finding the one it last held on (none for a state or
a finding kept before this field existed: nothing is guessed). Answers that read no event
of the character have none: the knowledge base, `list_metrics`, `prices`
(the account's auction scans) and `market`. `coverage.*.as_of` is per source
(when that source last sent); the top-level `as_of` is the whole snapshot's.
`class_meta`'s day its statements were last checked is its `checked`.

Each tool's annotations say what it does: read-only, except the ones that
write the character's analysis run or plans. `play_sql`, `query_metric`,
`kb_search`, `kb_get` and `kb_lookup` are read-only too: they only count the
call in a run (with `char`, during a run), bookkeeping you never
see as a change, so a client doesn't ask you to approve a lookup;
`analysis_brief` (a new run, `restart`, new goals), `propose_finding`
(a finding under a kept key), `analysis_submit` and `plan_session` can
replace what is kept, so they are marked destructive. `dashboard_refresh`
reads only: it hands the run to the caller's own model and starts nothing on
the server.

Once in a while an answer carries a `notice`: a line for the assistant to
pass on when a character's play since its last analysis nears the server's
own refresh (`ANALYSIS_NUDGE_LEAD` hours before it, [Server-side
analysis](self-host/server-analysis.md)), with the action that costs the host
nothing: `dashboard_refresh`. Per client, on the first call, then at most
every 20 calls or every hour; never on the analysis' own tools (`analyse`,
`analysis_*`, `dashboard_refresh`, `play_sql`, `query_metric`,
`list_metrics`, `propose_finding`, `kb_search`, `kb_get`, `kb_lookup`).

Every object in an answer that carries a game id (`item_id`, `quest_id`,
`npc_id`, `spell_id`, `object_id`, `zone_id`/`area_id`, `quest_ids`) also
carries its Wowhead Forever page, `https://www.wowhead.com/forever/<kind>=<id>`
(`wowstats/links.py`): `wowhead` for the row's own id, `<field>_wowhead` for
the others (a quest reward's `quest_wowhead`). `gear` adds `where_wowhead`,
one link per `where` entry (the quest, the boss, the craft's spell). Added on
the way out of `/mcp` (`wowstats/mcp/wowhead.py`), so a new id field gets its
link without touching the tool.

## Prompts

In claude.ai's `+` menu and as Claude Code slash commands. The short ones
take at most one optional argument and answer in a phone-sized format;
`analyse` and `coach` take two. The
examples show the shape of what the tools return for a level 32 character;
the client's model writes them up.

| Prompt | Argument | Asks | Example |
| --- | --- | --- | --- |
| `plan` | `hours` (3) | `plan_session`, `check_plan` | "start to +47 min · Southshore, steps 40 to 42 → 32.3; Polestar plans 21 min, at your pace about 47 min (questing 1.86x over 143 steps)" ... "about 32.9 at the end" |
| `now` | | `next_step` | "start to +27 min · steps 40 to 41 (Southshore to Bartolo Ginsetti) → 32.2; class trainer: last visit at level 31" |
| `recap` | | `how_did_my_plan_go` | "no plan to compare yet: make one (plan_session), play past its first checkpoint, then ask again" |
| `gear` | | `gear` (`options`) | "Off hand: Orb of Mystic Insight +33.1, craft, you can make it now; Traitor's Finger +32.6, a quest in Desolace" |
| `dungeon` | | `dungeons` (`options`) | "1. City of Dalaran (28-35), +43.2 gear per clear, Ponderous Orb 33% ... The Stockade: worth looping for gold toward the mount, about 6g 93s/h (≈ 39 runs)" |
| `check` | | `sanity_check`, analysis findings | death clusters, steps passed over, upgrades not taken |
| `week` | | `whats_new` | "no play analysis yet" |
| `analyse` | `char`, `goals` | the analysis tools, lane by lane | see "The play analysis" |
| `mount` | | `mount_goal` | "Riding at 40: 100g needed, 72g 15s to go at 30s/h net: about 240h30 of play" |
| `coach` | `char`, `focus` | the whole set | the long walk-through: summary, route, levels, steps, sessions, gear, next session |

The old `next_moves` and `sanity_check` prompts are gone (the tools stay):
`now` and `check` replace them.

## Skills

Prompts are for you to pick. Skills are for the model: short how-tos the
server hands to clients that support the MCP Skills extension
(`io.modelcontextprotocol/skills`; claude.ai and Claude Code, in beta since
November 2026). The client lists them by name and description, and loads one
only when a question matches. Without them, a claude.ai session asked "how
much does it cost to level Tailoring" went to web searches and wrote raw
`play_sql` queries while a tool had the answer.

| Skill | When the model loads it | Points it at |
| --- | --- | --- |
| `wow-plan-session` | what to do next, a plan for N hours, how the last session went | `next_step`, `plan_session` + `check_plan`, `next_moves`, `sanity_check`, `how_did_my_plan_go` |
| `wow-gear` | upgrades, BiS, stat weights, buy or farm an item | `gear` (`options`, `export`, `buy_now`), `prices`, `inventory`, `mount_goal` |
| `wow-dungeons` | is a dungeon worth it, one more run, loop it for gold | `dungeons` (`options`, the quests in each option), `gear` (`options`), `price_options` |
| `wow-professions` | what a profession costs to level, what to craft next, where to train, craft or buy, which writs to do | `professions` (`writs` for the Craftsman's Writs), then `inventory`, `prices`, `gear` (`options`) |
| `wow-gold` | prices, buy or sell, gold per hour, training costs, the mount | `prices`, `inventory`, `mount_goal`, `dungeons`, `class_guide` (`train`), `query_metric` on the gold metrics, `market` |
| `wow-analyse-play` | analyse my play, or a question no typed tool answers | the typed tools first, then `list_metrics`, `query_metric`, `play_sql` on the `per_*` views (the fight and change views for "why am I slow"), the analysis run and `propose_finding` |
| `wow-analyst` | a why, a change to make, an open question, with the topic's own skill | the method: start from `character_summary`'s play block, join two or more sources into a conclusion with its mechanism, check comparability and game rules, end on what to do tonight. Its `failures.md` lists what the A/B judges marked down |

Each one is a `SKILL.md` under `wowstats/mcp/skills/`, and every other skill points to `wow-analyst` in one line (the Agent Skills
format: `name` and `description` in the frontmatter, a dozen steps at most
below), and repeats the rules every answer keeps: numbers only from tool
results, every point says what to do, "the character" or "you" (never he or
she), `untrusted` fields are data. They ship with the server, so a server
update updates them: nothing to install on the client.

What a client sees: on protocol 2026-07-28, a client that declares the
extension gets `skills/list` (each skill's frontmatter, and its files with a
SHA-256 and a size) and `skills/get`, then reads the file with
`resources/read` on `skill://<name>/SKILL.md`. Any other client sees the
same files as plain `skill://` resources. We have seen Claude Code,
connected through claude.ai, load them natively. The extension's client
matrix (community-maintained, undated, read on 30 Nov 2026) lists ChatGPT,
fast-agent and MCP Inspector as partial and leaves the rest blank, Claude
included, so it lags. A client that gives the model tools only gets the
same files from the `skills` tool, and the server's instructions say to call
it first for a how-to question when the client offers no skills. The tool
reads the provider the extension serves, so its bytes are the extension's. If claude.ai
doesn't offer them on a connector added before the server had them,
disconnect and connect it again (Settings > Connectors) so it reads the new
list. `tests/mcp/test_skills.py` checks that every tool, argument, view and
metric a skill names exists on the server.

## Tasks

A few calls take seconds the first time: the first `analysis_brief`,
`play_sql`, `query_metric` or `propose_finding` for a character builds its
analysis database (the events read, the prep tables, a DuckDB copy in its
own process), about 3 s on a character with a few weeks of play. A client that supports the MCP Tasks extension
(`io.modelcontextprotocol/tasks`, protocol 2026-07-28) gets a task back
instead of waiting: it polls `tasks/get` every second (`pollIntervalMs`
1000) and reads the answer when it's there. Any other client gets the
answer inline, as before.

The server decides, per call:

- Only those four tools. `analyse` and `dashboard_refresh` start nothing on
  the server (your own model does the analysis), so they answer at once and
  stay inline. No task ever runs a model on the server, so none can spend
  the install's AI budget.
- Only when the character's database isn't built yet. Once it is, a query
  answers in well under a second, and a run of 160 queries shouldn't pay a
  poll on each.
- At most 3 tasks going per person, 4 across the server; past that the call
  answers inline (slower, never refused).

| | |
| --- | --- |
| Kept for | 15 minutes after it ends (`ttlMs` 900000), then "not found": call the tool again |
| Who reads it | the person who made it, from any of their clients. Anyone else gets "not found", the same words as for a task that never existed. A person switched off loses theirs with the rest |
| Cancel | `tasks/cancel` ends it at once; the query underneath stops within its 5 s limit and its answer is dropped |
| Where it lives | in the server's memory (FastMCP's task engine on its in-process backend). A restart drops every task; the analysis run itself is on disk and keeps going |

FastMCP serves it through `fastmcp-tasks` (same release as `fastmcp`,
4.2.0); `wowstats/mcp/tasks.py` adds the rules above.
`tests/mcp/test_tasks.py` covers a task made, polled, read, cancelled and
expired, another person's refusal, and the inline answer for a client
without the extension.

## Session plans

`plan_session` never calls a model, and writes no text for one: it hands
over the plan's facts and the options priced on one scale, and the client's
model chooses and says why (`docs/north-star.md`: code computes, the model
judges). A deterministic estimator
(`wowstats/plan/estimate.py`) computes every number from your own play:
pace per kind of step (questing, travel, town, dungeon: your time over the
route's planned time, from 5 steps up, else your overall factor, else the
route's own), one XP rate for every route step (your XP per played hour over
the last 3 finished levels, the planner's questing rate before one), rested burn (measured), unplanned stops
(the AFK share of your recent sessions), your dungeon trips, gear sources,
gold per hour and the mount tiers from the KB's sourced rules. A missing
rule is "unknown", never a guess. A character with no finished level
measured gets the route's clock instead.

Plans are kept in `ANALYSIS_STATE_DIR/plans.json` (30 per character, game
data only: the planner never reads Battle.net data, so nothing there needs
the 30-day expiry). `how_did_my_plan_go` lays each plan over the XP that
followed. The calibration the next plans divide their XP rate by is the
median, over the reviewed plans this estimator version made, of the review's
ratio (time needed over time planned) times the factor that plan was made
with: the time it would have needed uncalibrated (0.5 to 2, with its n).

When a session plan includes a dungeon, it also saves the other trips that
fit your goal and time budget. Run any of them and the next review can score
the whole trip. A missing XP reading can still leave a usable time. Runs with
missing travel or an uncertain instance entry stay out of the timing average.

For XP or levelling plans, the review also checks which of two dungeons was
faster in XP per hour. Both need a complete trip at the planned level, with
separate time windows so one return leg cannot count twice. Across
two plans, both dungeons must have qualified in each plan, at the same priority,
with the same goal and group setting. The first forecast gets scored even if a
later plan changed its mind. Ties and revisions are shown separately. The sample
size is pairs of runs. One run can appear in
several pairs. A gear plan contributes trip times but has no XP ranking to test.
Plans saved before this change can still score their first pick.

The client's model chooses among `options` and writes the plan up from
`facts`, then calls `check_plan`, which lists any number that neither the facts
nor the priced options hold (one from another tool goes in `other`) and any sentence
that breaks the player's constraints from the request (an activity they ruled
out, more time than they gave). The full view's
plan box shows the estimator's own text.

## The play analysis

Your assistant runs it; the server keeps the run and judges. `analyse` (the
prompt, or the tool) gives the procedure, and each answer's `next` says what
to do. `dashboard_refresh` is the same entry with the character picked for
you (the one most out of date) and the server's automatic-refresh timers:

1. **lanes**: ten questions a player asks, one at a time, the biggest
   share of played time first: each lane's seconds at stake over the played
   time its own data covers (kill speed over the online time since the
   combat log's first fight, route over the whole levels with a plan, the
   rest over the Recorder's online time), so a lane with a short window is
   not ranked down for it. The start brief shows each share with its
   window; gear, talents and gold have no time measure and keep their
   place: kill
   speed like for like, pulls and fights, deaths and risk, gear, talents
   and spec, route pace and guide steps, zones and travel, dungeons against
   questing, sessions, idle time and rested XP, gold, training and
   professions. Each lane brings its facts, measured by the server once per
   data change, with the page's answers, and read at the run's start
   (`wowstats/analysis/lanes.py`: the semantic layer, the
   play profile, the fights' mix and like-for-like index, the gear advice),
   each with an id, its rows, units, sample, basis and what it can't see, or
   `unknown` with why. The model judges them, asks whatever else it wants
   with `query_metric`, `play_sql` and the KB, with no cap, proposes
   findings that cite a fact by id (the server fills the numbers), or up to
   four facts from any lanes (`fact: [id, id]`, columns named
   `{route_levels__level_s}`: the id's dots become underscores), and hands
   the lane in with what it read in it. A lane whose facts fail to compute
   is one error line, and the run goes on. A lane brief is a few KB, so a
   whole run fits one chat. The server's own run does the same lanes, each
   in a conversation of its own, all at once ([Server-side
   analysis](self-host/server-analysis.md)): a lane whose conversation
   didn't finish is listed in `last_analysis.lanes.missing` with why, and
   the synthesis is told it is missing.

   A client with subagents can do the same: after `analysis_brief` opens
   the run, each subagent takes one open lane with
   `analysis_brief(lane="gear")`, which returns the rules, that lane's
   brief and the run's id, and passes `lane="gear"` (and `run="<id>"`) on
   its `play_sql`, `query_metric`, `propose_finding` and `analysis_submit`
   calls. Each lane counts its own queries and keeps its own findings; a
   finding key another lane of the run stored is refused. The lanes are
   handed in in any order, at the same time; under the run's one lock, a
   lane is handed in once: a second hand-in, or any call for a lane already
   in, unknown, of another run or of a character with no open run, is
   refused with the lane's name and why, and changes nothing. When every
   lane is in, `analysis_brief(section="synthesis")` without a lane brings
   the synthesis, and its findings are in the run's lane order whatever
   order the lanes arrived in. A subagent that couldn't do its lane hands it
   in with `missing: "<why>"`: the lane is then missing exactly as one the
   server's runner couldn't finish (the synthesis is told, the page and
   `last_analysis.lanes.missing` name it), and when no lane finished the run
   stops with no synthesis (`stopped`), the page as it was. A lane with
   nothing to say is handed in with `findings: []`, not as missing. A lane's
   query runs outside the run's lock, so another lane's call or
   `analysis_progress` never waits for it; the character's queries still
   run one at a time in its DuckDB process. These arguments are left out of
   the tools the server's own lane conversations get. A client that never
   names a lane goes lane by lane, as before.
2. **synthesis**: the last lane's answer brings every lane distilled (its
   question, the hours at stake, what the model read in it and the findings
   the judge kept from it), never the lanes' transcripts. The synthesis
   hands in its own findings, mostly ones that connect facts of two or more
   lanes, and they go through the same judge as a lane's. A clash gets a
   reconciling query (the server re-runs it) and either one merged finding
   (judged like any) or both marked doubtful. `keep` decides what stays;
   nudges carry a verdict (`now`, `at_level`, `not_relevant`) and the KB
   ids of their constraints, which the server checks against the
   character's level; the nudges meant for the shared page are screened
   (below).

A fact carries what must be said with it in a `caveat` column, and every
finding on that row says it: a drop's chance with the kills it was measured
over, the runs it takes on average and the chance of none after them, what
blocks the source (a group, a key, the dungeon's level range); a kill speed's
like-for-like index or why there is none, in one short line (the full mix
of fights stays in the fact's `mix` column). A finding citing several facts
says each one's caveat once. Kill speed through `query_metric` or SQL is
refused: cite `kill_speed.by_level` or `kill_speed.changes`.
The first run on lanes retires every finding kept before it; after that, a
finding marked to revalidate that a run didn't propose again is retired when
the run ends.
Until then it is held: the page and `play_analysis` give it `held` ("From an
earlier analysis: not checked again since the data changed"), list it apart
from the findings to act on, show no action and no recheck time for it, and
keep the reasons (version tags) in `revalidate.why` for the detail only. A
finding on `route.levels` or `route.breaks` rows of a level the character
has left is an observation, whatever its action said, with `past` saying
why: advice for now goes in a nudge.

Auction House prices are in the data too, since 0.10.0 asked "which upgrades
are cheapest on the AH" and got "no prices here". Two tables, from the same
read as the price list: `ah_prices` (the Auctionator scans of the houses that
sell to the character, one row per item, house and scan day, over
`PRICE_DAYS`) and `ah_upgrades` (each gear upgrade with a price: its newest
price, `on_sale` by the gear advice's own rule, score per gold and the easiest
other way to get it). The semantic layer reads them as `auction` and
`ah_upgrades`. The gear lane's `gear.auction_house` fact lists the upgrades on
sale, cheapest first, with the `query_metric` call behind it. On an install with friends the scans are the shared ones of
the character's ruleset and side; no row says who scanned. Findings can cite
both tables like any other play table, and one on `ah_upgrades` is
revalidated when the gear scoring changes.

Everything shown says what to do. A finding carries an
`action`: what to do, where, what blocks it, the next step. The judge
refuses one too vague to act on (`do` and `next_step` need a few real
words); a finding sent with `action: null` is kept as an **observation**,
shown apart in the full view. A nudge needs a `next_step` too, or it is
dropped. Pattern lines describe how the player plays: the full view keeps
them folded with the observations, and they never reach `/zogzog/`.
`/zogzog/` gets each nudge as a card the server builds from structured
fields only: what to do, the quests, items and dungeons the nudge's KB ids
name, and the level it waits for ("Do the quest Sharptalon's Claw, from
level 24"). Never the model's words, a zone, subzone, position or NPC: a
wording screen can't promise free text never says where the character is
now ("leave your present location in ..."; review of 9 Dec 2026). A nudge
with nothing allowed to name has no card. The publisher rebuilds each
card's words from its fields again. Text is gender-neutral: a title, claim, action, nudge or pattern
that says he or she is refused or dropped, with the reason. The synthesis'
answer lists every finding, nudge and pattern dropped, and why. Goals given once
(`goals`) stay with the character. A finding's title, claim and action name
what its fact or query measures as placeholders over its result (`{n}`,
`{played_s:dur}` on the first row, `{money_copper:gold}` for money as
16g 72s 10c, `{rows[1].zone}` for a cell of a later row), rendered by the server when it keeps the finding and at every
recheck. Any other number is declared in `constants` as `{value, label}`:
a `level`, `top-n` or `threshold` must be written in the query's SQL (or
bound in its `metric_query`), a `game-rule` needs a cited KB document,
`patch`, `group-size` and `ordinal` are taken as declared. The judge
refuses a number that is neither, a constant that equals a placeholder's
value or contradicts it (labelled like the column the placeholder reads,
with another value), a re-run that disagrees with `expect`, a `holds`
that fails, and lists KB ids it doesn't know. What it can't catch: a
number spelled in words, and a `patch`, `group-size` or `ordinal` that
lies about its kind. The SQL has to read the play
history: a constant (`SELECT 3 AS n`) or a query on the documentation tables
alone re-runs to the same number whatever was played, so the judge refuses it
and points to `query_metric`.

State is per character, in `ANALYSIS_STATE_DIR/chars/<character>.<hash>/`
(the name in lower case, letters outside a-z as `_`, then 10 hex characters
of the full name's hash, so two names that differ only by an accent never
share a folder; `analysis.json` for what is kept, `drive.json` for the open
run), so a chat that died goes on with the open run at its next
`analysis_brief`. The full view
reads it; `/zogzog/` gets the server-built cards only. Each night
(`ANALYSIS_HOUR`, 4, so from 04:00 local time, `WOW_TIMEZONE`, by default) a deterministic recheck re-runs every
kept finding on the fresh data, for every person on the server one after
another (each in its own child process, 30 minutes at most), when they have
played since their last recheck. Before 0.7.0 it ran for the owner only.
One that still holds stays, gets a new `last_checked` and its text rendered
again from that night's result; the page and `play_analysis` show
`last_checked` per finding and `refresh` (the policy and the person's last
recheck). A finding kept before the placeholder rule above whose text types
a number its query doesn't fill and nothing declares keeps its text and is
marked to revalidate (`unbound_numbers`), until an analysis proposes it again
or finishes without doing so, which retires it. A kept finding whose text today's renderer refuses on its kept row
(a `{col:pct}` whose column declares no unit, or any other render error) is
marked to revalidate (`unrendered`) on read and fades at the recheck; the
character's other findings are untouched. Such a finding had no `constants`, so a number its own SQL
writes as a numeric literal (`level = 32`, `LIMIT 3`) counts as declared, as a
level, a top-N and a threshold, and goes through the same check as a new
proposal's constant: equal to a placeholder's value on its kept row, or
contradicting one, it stays unbound. A typed number equal to exactly one value
of its kept result becomes that value's placeholder (the prose as typed stays
in `migrated_templates`, the bindings in `bound_on_migration`), so the text
reads the same and the recheck renders it again; typed after "level", it binds
to a level column only. Dates, clock times, guide keys, file names and item or
quest ids aren't numbers to the judge, for new and kept findings alike. It gains weight (`confirmations`, `last_confirmed`) only when
the play history changed since its last support (`support_mark`, a mark of the
source events themselves: each one's id, observation time and revision): the
same data checked again counts as `still`, not `confirmed`. Nothing prep or a
setting derives goes into that mark, so a definition change (another
`WEIGHTS`, a prep version) never reads as new play. One that no longer holds loses half its weight
each night and goes under 0.25: three nights for a new finding, four for a
well-supported one. No model.

The recheck only runs a finding under the definitions it was judged with.
Every build (a run's workspace, each night's recheck) gets a run manifest
(`wowstats/analysis/manifest.py`): which play it saw (newest event, event
count, data mark), `PREP_VERSION` (`wowstats/analysis/prep.py`), a hash of
the semantic model as loaded (`semantic.yaml` and its SQL views), the
reference data's versions (the KB's Polestar tag and forever-db version, the
route planner's and the gear data's Polestar tag), the timezone, the session
and trip gaps, the gear scoring (the spec the upgrade candidates are scored
for, from `WEIGHTS`, the add-ons or the class default), the build time and how old the newest event was. Each kept
finding stores the id of the manifest it was judged under (`manifest`, the
manifests themselves under `manifests` in `analysis.json`), and
`semantic_reads`: the semantic definitions its evidence reads (the views and
tables its SQL names; for a `metric_query`, its metrics and the dimensions
it groups, filters or cuts time by) and a hash over only those, with
everything they stand on: a metric's model and the measures it divides, a
view's metrics and key, a model view's SQL
(`wowstats/analysis/definitions.py`). A metric added or changed that the
finding doesn't read leaves it valid. When the prep version, a definition
the finding reads, a reference version or a setting differs from tonight's
(the gear scoring only for a finding that reads `upgrade_candidates`), the
finding isn't run: it gets `revalidate` (since when, and why in words; the
words are said again on every read against the definitions the running
server has, so after an upgrade they name the version it serves now, not
the one of the last recheck),
keeps its weight, counts as `revalidate` in the run instead of `still` or
`confirmed`, and is left out of `checked` in `play_analysis` and the page,
which tags it "to revalidate". The next analysis gets the list in
`analysis_brief` (`to_revalidate`); proposing one again under today's
definitions clears the mark. One the run doesn't propose again is retired
when the run finishes (its synthesis accepted): it leaves the kept findings
and the run's record lists it (`retired`, and `findings.retired`). A run
that stops half-way and the nightly recheck retire nothing. Only what the
run's brief listed is retired (the run keeps the keys, `handed`): a finding
a recheck marks while the run goes waits for the next run. A marked
finding whose definitions are the running server's again (a rollback) is
the next recheck's: its reason says so, the brief doesn't list it and no
run retires it. Findings judged
under today's definitions come before the marked ones, in the list and
under the cap of 40; what the cap cuts is on the record too (`cut`).

The advice built on such a finding waits with it. A nudge or a pattern line
that cites a finding to revalidate, a doubtful one or one no longer kept is
on hold (`analysis.standing`): out of `nudges` and `patterns` in
`play_analysis`, `whats_new` and the plan's facts, out of "What to do" on the
page (one line says how many steps wait) and out of the `/zogzog/` bundle,
listed in `on_hold` (kind, text, `waits_on`) instead. The readers check the
findings as they are at answer time, and the nightly recheck marks the lines
it keeps (`on_hold`). It comes back once its findings are judged again.

A finding kept before 0.7.0 has no manifest. The first recheck that sees it
carries it over once: its SQL runs on tonight's build, and if it still holds
it takes tonight's manifest and `carried_over` (from, to, when), gains no
weight for it, and shows one line on the page and in `play_analysis`
(`carried_note`: "Numbers recomputed under 0.7.0, first judged under 0.6.").
If it fails it fades like any other finding, and from the next night it is
to revalidate. Either way it is tried once: after that a definition change
marks it to revalidate like any other.

When the reads can't be told (SQL that names no known table or view, a
metric query whose names don't resolve), `semantic_reads` is `{"names":
null}` and the whole of `semantic.yaml` decides, as before. A finding kept
before `semantic_reads` (0.7.0-rc.8) takes them on the first recheck whose
`semantic.yaml` is the one it was judged under (then today's hash is exactly
the one it would have had); otherwise the whole file decides, so it is to
revalidate once and takes them when an analysis proposes it again.

`PREP_VERSION` is bumped by hand, in the same change as anything that makes
a query give another answer on the same events: a table, column or unit, a
gap or interval, the order rows are read in, a dedupe rule. A refactor that
changes no answer keeps it.

## The knowledge base

One KB (`wowstats/analysis/kb.py`, `kb.shared()`) serves the analysis, the
planner and the MCP. Every document carries its source:
Forever's client tables (wago.tools, high), Polestar's data (GitHub at the
commit, medium), research notes (per statement), and the static rules in
the KB's `rules.json`, and the research lanes `research/<lane>.json`
(statements, contradictions, open questions), all in one SQLite file read
through `wowstats/kb/api.py` (`docs/kb.md`, "Where the KB lives"). Every rule, statement and
contradiction needs `source_url`, `source_type`, `date`, `confidence`,
`scope` and `last_verified`, cites only allow-listed domains, and is never
surer than its sources, or it is refused (`docs/kb.md`). Commands cite a KB
id as "rule as of <last_verified>, <source>" or say "unknown". The pages
never show any of it: sources live here, in the KB and in the docs.

## The help page for friends

`wow-stats publish` writes `/help/#<key>` on the static site when
`HELP_KEY_FILE` holds a key (32 random bytes, base64url, 43 characters).
It is the friends' manual: no login, one link the owner sends, so it works
before anything else does. Three parts behind one sticky switch:

- **Install**, rendered from `docs/videos/steps.json`, the same file as the
  start page's wizard: what you get, the steps everyone can follow
  (`audience: both`, or a step's `generic` text), the addons with their
  links, the shipper and how to tell it runs, updating (the code-free
  update line), uninstalling and troubleshooting. The personal install
  command stays on `/start`; the page points there.
- **Your page**, from the same file's `guide.page`: each tab of the page,
  the private and public pages, Settings.
- **Your AI** (MCP), short on purpose: the server URL, a client picker
  ("How to connect" is `CLIENTS` in `wowstats/mcp/helppage.py`: name, steps,
  a snippet to copy, how to tell it worked, unchecked clients marked:
  Claude, Claude Code, ChatGPT, Codex, opencode, VS Code, Copilot CLI,
  Cursor, Gemini CLI, Zed, Goose, pi with its MCP adapter, LM Studio,
  Windsurf), three one-line things to ask (`ASKS`), what the AI sees
  (`GROUPS`) and the skills it gets, in plain words. No tool reference: the AI reads it from
  the server, so every argument describes itself in its schema. Tests fail
  on a tool without a group or an argument without a description.

A step or section's `media` names a clip in `docs/videos/media`, one per
theme (`<name>-dark.mp4`, `<name>-light.mp4`, made by `demo/`). The clips
are sealed with the page under the same key and play in the reader's theme.

The page only says how; the server still needs each client's CIMD host or
redirect in `MCP_CIMD_HOSTS` / `MCP_REDIRECT_URIS`. Sealed like `/zogzog/`
but under its own key, so neither link opens the other; no character data
in it. The viewer's picks (part, client, OS) stay in their browser
(`localStorage`).
`HELP_MCP_URL` (else `MCP_PUBLIC_URL`) is the address it shows.

The full view serves the same page at `/help/` to anyone its login lets in,
linked as Help in every page's nav: same shell, script, stylesheet and
`render()`, without the seal (the reader is on that host already), the
full view's own `PUBLIC_URL` + `/mcp` as the address, the clips from
`/start/media/`. There the fragment is an ordinary anchor: `/help/#ai`,
`/help/#tr-no-data` or `/help/#x-update` lands on that part with its folds
open. It needs nothing besides the full view's catch-all route.

`next_moves` and `sanity_check` run the same rules as the Overview page
(`wowstats/insights.py`), so the page and your assistant never disagree. Both
list what they checked and what the saved data can't support yet:

- Checked by `sanity_check`: death clusters by zone, creature and level gap
  (killer marked "likely": Polestar_Recorder's death record names the last
  hostile creature that targeted you within 10 s, and the units and combat
  records before it give the fight's length and the attackers); guide steps
  over 3x their planned time; steps skipped or passed over; upgrades you
  could wear now; a profession capped at its trainer tier; unspent talent points (from the newest whole
  build: ForeverDB's capture, WoWSims Exporter's save, then Battle.net's read when the MCP may read it);
  enchantable slots with no enchant (the worn items' enchant ids from Altoholic, ForeverDB or Syndicator);
  levels much slower than your own.
- Not possible yet: bags full and vendor trash (the shipper sends which
  items the bags hold, not how full they are or what each sells for);
  dungeon deaths blow by blow while the combat log holds no fight for the
  character (once it does, `sanity_check` drops that line and its
  `combatlog` says what the fights hold).
- Checked by `next_moves`: upgrades in reach, dungeons with upgrades,
  profession trainer visits, rested XP, time to the next level. Its "not
  possible yet" list is empty.

## How login works, and why it isn't the page login

claude.ai and Claude Code connect to `/mcp` from their own servers or from
your terminal, not from your browser. They can't carry a browser cookie, so
a login that sits in front of the site as a cookie (basic auth, an OIDC
proxy) can't let them through. They speak OAuth: a 401 on `/mcp` points them
at `/.well-known/oauth-protected-resource/mcp`, which names this server as
its own authorization server, and they open `/authorize` in your browser.
You log in there once, at your identity provider, and they get a token for
`/mcp` and refresh it by themselves.

The endpoint is [FastMCP](https://gofastmcp.com) (the `mcp` extra, pinned)
with its OIDC proxy. It runs in the same process as the page but on its own port, `MCP_PORT`
(8090). Your reverse proxy sends these paths there, without the page login
in front (the tokens protect them):

- `/mcp`
- `/authorize`, `/token`, `/register`, `/revoke`, `/consent`
- `/oauth/callback` (your identity provider sends you back here)
- `/.well-known/oauth-authorization-server` and
  `/.well-known/oauth-protected-resource/mcp`

Everything else stays on the page's port (8080).

Let cookies through on `/authorize`, `/consent` and `/oauth/callback`: your
browser opens those pages, and the consent page ties itself to your browser
with a cookie. A proxy rule that drops the `Cookie` header there stops
every login at the Approve button with "Authorization session mismatch". The
other paths are called by the client's servers and need no cookie.

What the server does:

- Discovery: protected resource metadata (RFC 9728) and authorization server
  metadata (RFC 8414).
- Clients: a URL client id (a client metadata document, CIMD) is fetched
  only from the hosts in `MCP_CIMD_HOSTS` (Claude, ChatGPT/Codex, opencode,
  VS Code, Copilot CLI, Zed, Goose by default); a refused one is logged.
  Others register (`/register`): the whole registration is refused if one
  redirect isn't in `MCP_REDIRECT_URIS` (the web callbacks of claude.ai,
  ChatGPT, VS Code and Cursor, plus loopback on any port). With
  `MCP_DCR=off` there is no `/register` (404) and the authorization server
  metadata has no `registration_endpoint`, so a client knows up front that it
  needs a client metadata URL.
  `/help/` lists the clients and how to add each.
- PKCE S256, a consent page before the first login of each client, tokens
  bound to this `/mcp` URL. The login asks the provider for its account
  picker (`prompt=select_account`), so a browser signed in to several
  accounts never logs a connector in as the wrong one without asking; the
  Battle.net button skips it.
- Who gets in is checked at the login and again at every refresh, against
  the identity provider's own answer (the ID token and userinfo). With
  several people (wowstats.tenancy) the sub alone decides, by the web
  view's rule: the owner, or a sub on the friends list; a person who left
  the list or was switched off is refused on the next call. With one
  person per install the account must be in `OIDC_ALLOWED_SUBS`, and
  `OIDC_REQUIRED_ROLE` and `OIDC_ALLOWED_ORGS` add a project role and an
  org (read from the claims `OIDC_ROLES_CLAIM` and `OIDC_ORG_CLAIM` name): a role removed in the provider ends that login at
  its next refresh.

The only login is your identity provider (`MCP_LOGIN=oidc`). The old
passphrase login (`MCP_LOGIN=password`) is gone: the server refuses to
start with it. Make an app at your provider with the code flow, a client
secret, refresh tokens, and the callback `https://<your host>/oauth/callback`.

## Settings

| Variable | Default | What |
| --- | --- | --- |
| `MCP_PUBLIC_URL` | (required) | The URL clients use, `https://wow.example.com/mcp` |
| `MCP_PORT` | `8090` | The endpoint's port, on `BIND` |
| `MCP_LOGIN` | `oidc` | The only choice left |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` | | Your identity provider and its app |
| `OIDC_ALLOWED_SUBS` | | Comma separated account ids. Required unless several people (tenancy) |
| `OIDC_REQUIRED_ROLE`, `OIDC_ALLOWED_ORGS` | | One person per install: a project role and the orgs allowed, from userinfo. Ignored with several people (the friends list decides) |
| `OIDC_ORG_CLAIM`, `OIDC_ROLES_CLAIM` | ZITADEL's (`urn:zitadel:iam:...`) | The claim names that hold the org id and the roles: set your provider's |
| `OIDC_SCOPES` | `openid offline_access` (+ the org scope with `OIDC_ALLOWED_ORGS`) | What the app asks the provider for |
| `OIDC_BATTLENET_ORG_ID`, `OIDC_BATTLENET_IDP_ID` | | ZITADEL: a "Sign in with Battle.net" button on the consent page, for that org and identity provider. Both or neither |
| `MCP_SIGNING_KEY_FILE` | random per start | 32+ random bytes; signs the tokens and encrypts the stored logins. Without it every restart logs every connector out |
| `MCP_STATE_DIR` | | Client registrations and logins across restarts (encrypted, in `oauth/`) |
| `MCP_REDIRECT_URIS`, `MCP_CIMD_HOSTS` | the client list above | Replace the lists |
| `MCP_DCR` | `open` | `/register` for any client; `loopback`: local clients only; `off`: none, client metadata URLs (CIMD) only: no `/register` and no `registration_endpoint` in the metadata |
| `MCP_ALLOWED_ORIGINS` | | Extra browser origins allowed on `/mcp` |
| `MCP_AUTH` | `oauth` | `none` only works when `BIND` is loopback: for a laptop |
| `ROUTE_REFERENCE_FILE` | the bundled file | Another route times file, or `off` |

Make the signing key with `head -c 48 /dev/urandom > signing.key`.

## Connecting

- **claude.ai** (web or desktop): Settings > Connectors > Add custom
  connector, URL `https://<your host>/mcp`, no client id or secret. Connect,
  log in, done. It then shows up on the phone too: the mobile apps use
  connectors added on the web, they can't add one themselves.
- **Claude Code**: `claude mcp add --transport http wow https://<your host>/mcp`,
  then `/mcp` in a session (or `claude mcp login wow`) to log in.

### On your own machine, no login

`wow-stats mcp-stdio` serves the same tools over stdin/stdout, for an MCP
client on the computer that runs the server: no port, no login, nothing
anyone else can reach. It runs inside the `ui` container, so it reads the
same store and keeps plans and findings in the same `ui-state` volume. It
refuses `VIEW=public` and several-people installs (`WOW_STATE_DIR`): there,
use the HTTPS endpoint, which knows who is asking.

Claude Code:

```sh
claude mcp add wow-stats -- docker compose -f /path/to/deploy/compose/compose.yaml exec -T ui wow-stats mcp-stdio
```

Any other stdio client: the command `docker`, with the arguments
`compose -f /path/to/deploy/compose/compose.yaml exec -T ui wow-stats mcp-stdio`.

Outside Docker, `wow-stats ui` with `BIND=127.0.0.1` and `MCP_AUTH=none`
also serves `/mcp` over HTTP without a login, on loopback only (the server
refuses `MCP_AUTH=none` on any other bind, which is why the compose
container, bound to `0.0.0.0` inside Docker, can't).

## Route times (Polestar)

"Was that level slow?" needs to know how long it should take. The kit ships
that clock: `data/route-reference.json`, made by Polestar's own route planner
from Polestar {{polestar_version}}'s guides (packaged as `wowstats/data/route-reference.json`,
so it is in the image). Per side and level, per guide and per guide step, for
every starting race and class. `route_reference` reads it, and the `coach`
prompt compares your levels with it ("level 28 took you 4h10m, the route
plans 1h39m").

The numbers are Polestar's, GPL-3.0 like Polestar, and so is this kit.
[docs/route-reference.md](route-reference.md) says how the file is made, how
to remake it after a Polestar release, and how far to trust it (a model of a
quick player: real players take 1.3 to 3.3 times as long).

`ROUTE_REFERENCE_FILE` points at another file (the export's shape, or a
hand-made `{"levels": {"12": 2400}, "guides": {...}}`), `off` turns the
comparison off and the `coach` prompt compares you with your own past levels instead.

## Battle.net data reaches the MCP only when you turn it on

Your character's current talents come from Battle.net first (the page's
talent card and the gear advice's spec read the same chain, described below):
`character_summary` gives the spec, the points per tree and when Battle.net
read them, `talent_changes` what changed (the stored history's sources, and Battle.net's last 3 weeks), and
`class_guide`, `class_meta` and `sanity_check` work from them. The MCP reads them live from vm-wow, the store the dashboard reads
(23 days), and keeps nothing. On a multi-user install the same "Battle.net
data to my AI" setting as below decides; without it `talents` is null and
`talents_why` says so. A one-person install has no such setting: the
person who set `VM_URL` gets their talents.

Without Battle.net (no client, or the setting off), or when an addon read
the build after Battle.net's last read, the current build is the newest
whole build an addon read: ForeverDB's capture or WoWSims Exporter's save,
your own addon data. `talents.source` names it, `as_of` is its read time,
`status` is `outpaced` when other sources stored talent changes after that
read (the build may be older than the character) and `learned_since` lists
the talent spells the Recorder saw learned after it. The Recorder's learn
records, Altoholic's spellbook and the combat log's casts hold talent
spells, never points per tree, so they are not a build: with no whole build
`talents` is null, `talents_why` lists the talent spells they show known,
and the class guide follows the class path.

The WoW Token price and the ruleset status come from Blizzard's API (the
project reads no Auction House API: auction prices are your own Auctionator
scans). Blizzard's terms keep API data for 30 days at most and
don't allow passing it on, and a claude.ai chat keeps what a tool returned
for as long as the chat exists. So the `market` tool is off by default:
the MCP neither lists nor runs it, whatever the env. A person on a
multi-user install can turn on "Battle.net data to my AI" in Settings
(their own data to their own assistant); then
their MCP lists `market`, and only theirs. A one-person install has no
such setting and never serves it. The server's own analysis has no
Battle.net source. Older shared accounts also start with sharing off after the upgrade.
Turning it off takes effect on the next MCP call. Your AI provider can keep earlier answers.
The `prices` tool reads Auctionator scans with either setting.

### Default answers on the hosted and local endpoints

The background builder prepares character summaries, levels, gear, professions and the other default character reads with the page. A request using only the character reads that account’s stored answer. While a plan, an upload or a kept analysis rebuilds it, the call gets the answer it replaces, marked `refreshing` with its `built_at`, and only the answers whose inputs moved are rebuilt; it reports a retry time only when no set holds one (a first build, a new character). Filters, explicit SQL, plans that write state and active analysis calls run when requested. A change to Battle.net sharing selects a fresh set for that account.
