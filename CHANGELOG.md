# Changelog

## Unreleased

- Every advice answer of the MCP and the play analysis now carries the balance changes in force for the character: health per Stamina, consumable healing, enemy damage, class and spec changes, Alterac Valley, each with its date, old and new value and the patch notes link. A new `rules_in_force` tool lists them all. The weekly knowledge-base pass adds new ones from patch notes only when the notes state the numbers, and the gear weights check fails when their ruleset disagrees with them.
- The balance changes in force now include the 4 December Hunter damage cuts, the class tuning announced the same day for 7 December (Druid, Paladin, Shadow Priest, Rogue, Shaman), and 37 November and early December hotfixes the first list left out. A change announced for a later day is kept and shows from that day; before, the knowledge-base pass dropped it.
- PvP shows for every character, not only on PvP rulesets: the character summary says which battlegrounds the character can queue now, where Honor and rank points come from, and how to score gear for PvP. Battlegrounds queue across rulesets; only world PvP depends on the ruleset, and the summary says which applies. `plan_session` with the PvP context now plans a battleground session: the battlegrounds open at the character's level, the next rank and its rank points, the balance changes that matter in PvP, PvP gear targets, and what to get ready before 60.
- Profession advice picks the cheapest recipes to level, among the recipes the character knows or can buy, and lists every pattern to buy with its price. The route counts only what is sure: materials, patterns and crafting time (cast times and a transmute's cooldown from the client data, at the player's own income per online hour), less what a vendor pays for the crafts. It says the hours, the cash for the first step and the most out at once, takes a route that fits the purse when one does, and says how much is missing when none does. What the auction house could pay is shown next to a step, not counted. Craft counts cover bad luck: the expected count plus half a standard deviation.
- Money picks list the crafts to sell on the auction house, by gold a day: the median daily price less the cut and deposit, at most what leaves the house a day (sold or expired) and 30% of the units listed (10 at most), as many as the purse buys materials for. Each pick says how many days of scans its demand rests on; an item with no two scans a day apart is left out and counted.
- A rebuild of the page's answers reads the auction scans once and works out each character's gear inputs once, for every gear variant. The scans are held compactly during the build and let go after it, so they no longer stay in memory between builds.
- A server start builds each person's answers once. The random-suffix tables are now fetched before the first build, not after it, which had rebuilt every person's set a minute after the start. The build's log line names which parts of the data moved when new data triggers it.
- The publisher reads the auction scans once per view and works out each character's gear inputs once per build, like the server's rebuild. After each pass it lets go of the planner inputs it gathered, returns free heap pages to the system and logs the same memory report as the server, which now also sizes the client tables' catalogs and icons (#540).
- The daily knowledge-base refresh no longer stops on an earlier run's PR. Each run replaces a refused or stuck PR of its mode, and leaves a PR a person pushed to open for them while it lands its own change on a new branch. Spell cooldowns now move with the client build.
- The daily knowledge-base refresh lands each mode of a run: the second mode's update keeps the first mode's moves in `data/kb/watch.json` instead of being refused on that file, and is refused only when both moved one value differently. A source refused once (a ForeverDB.net download that didn't match its manifest, say) keeps its issue but no longer fails the run while the rest lands; a refusal that repeats on the next run does.
- Tests that pinned values from the refreshed data now read them from the data, so a correct data update merges on its own.
- Knowledge-base answers keep what they say when an addon is missing or unreadable: longer coverage notes no longer cut the answer. The published data versions leave out a version the data doesn't have instead of showing it empty.

## 0.15.6 (2026-12-05)

- Profession resale comparisons price every reagent, including bolts in the bank, and show what changes when the character makes the bolts. Each recipe has an estimated skill-up chance and a dated asking price. The MCP can page through matching auctions and find faction vendors for 312 Merchant's Favor patterns.
- Named auction searches return up to 100 matches by default. Sorting by price ranks the full search before paging. Inventory, recipe and knowledge-base searches now identify partial pages and let clients continue. The knowledge base links item records to their recipes and recorded Favor vendors.

## 0.15.5 (2026-12-04)

- Professions shows the next guide craft, training requirements, and the recipes in your saved book. Economy names recent quest rewards and training, labels the source of each price, and charts the change in your purse.

## 0.15.4 (2026-12-04)

- The character dashboard opens on progression and the next step. Category tabs hold the details, and the saved plan stays visible while the dashboard rebuilds.
- Gear and dungeon advice uses the December 4 item sources and encounter placements. The knowledge base includes the December 1 and 3 hotfixes, verifies new staff replies with Blizzard, and dates each citation from the original post.
- The docs site updates DOMPurify to 3.5.1.

## 0.15.3 (2026-12-04)

### Knowledge base

- Knowledge base refresh (#521 watch): Polestar v0.4.4.1 to v0.4.4.2; addons Questie, WoWSims Exporter; data rebuilt: dungeon-quests, route-reference, gear-reference, kb-reference, class-reference, trainers, craft-reference, dungeon-wings, wowsims-talents.

## 0.15.2 (2026-12-03)

- Shopping and quest advice accounts for missing weapon partners, recipe skills, quest starters, and dungeon prerequisites. Personal quest rewards no longer carry group-loot instructions.
- The Overview and MCP check saved route advice against the character’s current guide step. Auction prices identify the last observed day and the shared house they came from.

## 0.15.1 (2026-12-03)

- A cold analysis build leaves the dashboard’s HTTP probe available. The UI container uses `/livez`. The `/healthz` endpoint reports build and store diagnostics.
- New uploads interrupt obsolete dashboard builds. The default character’s summary and deaths are prepared ahead of the other tabs, and guide steps reuse the character’s prepared data.
- Auction prices in MCP show the calendar day Auctionator saved, including when local midnight falls on the previous UTC day.
- The homepage and gear reference identify the level-aware scoring profiles and distinguish ForeverDB’s archived comparison tables.

## 0.15.0 (2026-12-03)

- Every release includes a gear weights pack for all 27 specs. The manual has tables and copy buttons for both in-game import formats.

- Empty ForeverDB Helper journals no longer produce a warning on each sync. Analysis formats copper amounts as game currency. Reference rebuilds use pinned upstream revisions.
- Default MCP character reads come from the account’s prepared answers. Filtered requests and state-changing tools still run on demand.
- Daily KB checks read new official patch notes and staff posts. Confirmed numeric changes carry their source and effective date.

- Dungeon deaths use the combat log when the Recorder missed the killer. A boss that damaged the player is identified even if trash dealt the final blow. Repeated boss and trash deaths get separate advice.
- Analysis can share recommendations that mention NPCs. Kill-speed comparisons group simultaneous changes and exclude riding and profession skills.
- Dungeon experience reads the boss flag from the source table's named column.

- Publishing the same gear repeatedly now reuses a bounded item-fit cache. Retained memory in a 12-publish, three-account test was 145 MiB after collection.

- All 27 specs use their levelling brackets through 59. The five healer specs price trained heals. At 60 the default is PvE, with PvP available. Gear advice and addon exports follow the same transition and report the source of the weights.
- An oversized analysis brief returns the next call or a page of evidence. A proc based on incoming melee swings reports its sample and lower bound, and hotfix-only gear reports when effect data is unavailable.

- The shipper now sends the bonus IDs on worn items. The server reads their suffix names and stats from the Forever client tables. On an item-level 30 Elder's Cloak, bonus 12746 adds 4 Intellect, 2 Spirit and 2 spell damage and healing. A worn item whose suffix stats are still unknown stays out of the gear score and upgrade rankings, even when the addon sends only its base name. The gear panel marks the slot “Suffix stats unknown.”

- Parallel analysis lanes now accept the run ID on all five calls a client makes. A call for a previous run names both runs and leaves the current lane's counts alone.

- The shipper now reads auction prices when Auctionator splits a realm's scans into chunks. The first run after updating sends the missing prices still in the file. No new scan is needed.

## 0.14.0 (2026-12-02)

- Levelling stat weights that change with level, for the 22 specs the game simulator covers, in the Leveling mode below 60: docs/level-weights.md. Each starts from WoWSims Forever's own level-60 weights for the spec's levelling build, carried down by the game's tables: 1% crit or hit is a per cent of an ungeared character's damage at the level against the preset's geared damage at 60, and spirit and mana per 5 s are worth the drinking time they save against the water a character of that level can buy (from the client's items). What no formula gives (stamina, armour, intellect's pool, a hybrid's spirit, how much of a fight is wanded, hunter melee) comes from the levelling guides' stat order, the majority of independent sources across game versions, one rule turning a ranking into a number; each judgment, its sources and who is against it is in `data/level-weights-judgments.json`. A shadow priest in the 41-50 bracket now prices intellect 1.02, spirit 0.90, stamina 0.45 and a wand DPS 1.22 spell damage, so Staff of Lore beats Staff of the Shade 57.6 to 45.1 (ForeverDB's flat Leveling table had it the other way). The gear card says where its weights come from ("computed from the game simulator and the game's tables, ranked from the levelling guides; the other stats ForeverDB.net"), and the string for the Forever Leveling BiS addon carries the six level brackets, the addon switching as you level (Pawn: your level's). Level 60, the five healer specs, and the PvE and PvP modes keep ForeverDB's weights. Forever's patch of 1 December 2026 is in: stamina gives 15 health a point, so the guides' stamina (written at 10) counts 1.5 times, and drinks give 25% more mana, so casters' spirit and mp5 count a fifth less. These game rules live in one `ruleset` block with their sources; `export.py --check` fails when the knowledge base later says otherwise.
- Procs and on-use effects count in the gear score. Thrash Blade on a fury warrior is worth 72.5 attack power in the main hand and 26 in the off hand, Hand of Justice 21, Ironfoe 87.5: WoWSims Forever's DPS with the item minus with a twin that has no effect, over the spec's DPS per point of attack power or spell damage, at level 60, for the 22 specs it sims (`data/item-effects.json`, made by `tools/item_effects/export.py`, 12,500 iterations, each spec's own preset). The level-60 value is used at every level: the simulator has no lower one. On-use stat buffs count for their uptime (duration over cooldown) where the sim can't value the stat (stamina, armour, dodge, parry, block, and every stat for healers); mana on use as mana per 5 where the spec has no sim value for the item; a heal or absorb on use and a proc when you're struck as stamina, from the melee swings you take in your own fights at your newest level (prepared data 35: `fight_measures`, one row per character; the item says how many fights). Without a combat log those aren't counted and the item says "needs your combat log". A stat the spec's weights give nothing adds nothing, and the item says so: a protection warrior's weights have no attack power. Of 742 items with an effect, 312 have a simulated value, 23 more one from arithmetic alone (90 carry facts the arithmetic prices), and 407 aren't counted (the simulator has no code for them, or nothing it sims can use them), nor are the 494 Classic Era-only items with one; hover an item to read what its effect counts as, or why not. Against the Forever Leveling BiS addon's own effect values, on the 569 item and spec pairs both sides value: 218 within 5%, 113 within 10%, 146 within 25%, 92 further apart. A loss the simulator measures is never subtracted (109 item and spec pairs; the sim's Ravager is a 9 s channel with no swings): the item scores from its stats and says the effect isn't counted, as the addon's table holds no negative value. `--check` in CI fails only when the file disagrees with itself (every value recomputed from its stored raw numbers) or with the simulator pin, settings, harness or presets; item data that moved since is printed, not failed.
- When a character has no fight from the combat log, your page and the assistant now say why, from what the shipper sees on your PC. Before, a friend whose Recorder data came in fine but who had never sent a combat log line got the same general line whatever the cause. The shipper's setup report now carries `combatlog`: whether the game's `Logs` folder is there, how many `WoWCombatLog*.txt` it holds, the day the newest was last written, and from that file's first line its `COMBAT_LOG_VERSION`, whether Advanced Combat Logging was on and whether the shipper reads that layout. No line, name or path. The line to do is then one of: no combat log on your PC (type /combatlog), Advanced Combat Logging off in the newest file (/console advancedCombatLogging 1), a layout the shipper doesn't read (with its version: update the shipper), or the newest file from a day before your last kill (logging went off since: /combatlog, and when that file had Advanced Combat Logging off, the console line after it in the same line; the old file's layout is not judged). `coverage.combatlog` names it in `setup` (`no_log`, `stopped`, `stopped_not_advanced`, `not_advanced`, `layout`), and the Fights block shows the same line. A shipper that doesn't send it, or a log that looks right, keeps today's line.
- The gear badges agree with the Forever Leveling BiS addon. Its weights were already ForeverDB's, the same as ours; the gap was item data and two of our rules. A caster weapon now carries the spell power the game gives it from its flags (and an equip spell's), 217 items: Staff of Jordan's +60 shows. Its healing rounds down as the game does (41 of 41 healing weapons exact), and its weapon damage is the game's, lower than the damage table's: two thirds one-handed, 0.7436 two-handed, measured on all 195 such weapons since no client table carries the factor (231 items change; 923 of the addon's 930 weapons exact, the 7 others hotfix items: Blade of Eternal Darkness, Torturing Poker and Iceblade Hacker, whose damage Forever split into an elemental hit, and four bomb satchels). Equip spells' mana per 5 and spell penetration count. An equip effect that works only under a condition its spell states (in some areas: Wisdom of Ursol's +4 mana per 5 "in Forest and Grassland areas"; against one creature type: Seal of the Dawn's +78 attack power against Undead) now counts as the addon counts it (owner, 2 December: the same as the addon): attack power against one creature type counts nothing, an area bonus in Forest and Grassland areas half, one in another area in full (Royal Seal of Eldre'Thalas's +9 mana per 5 "in Haunted areas"). The item says when it works, with the game's number: "Equip: +78 Attack Power. Only against Undead." 40 catalog items carry such a line; 38 of them are creature-type attack power and count nothing. One on top of an always-on line of the same kind ("an additional 3 mana per 5 in some areas") doesn't count either, as in the addon: 22 effects. "+X Weapon Damage" counts too, at each hand's DPS weight over 2.4 s plus the ranged one's over 2.8 s, the addon's rule: Edgemaster's Handguards and 7 other items. A weapon only your hotfix cache knows now has its damage, from the game's five weapon damage tables the shipper sends once per patch; before, it had none and scored without DPS. A shield's own block value counts (Skullflame Shield's 40), from Classic Era's shieldblockregular game table by item level and quality, since Forever's client ships none: 472 shields, the same as the addon on its 261 and as WoWSims Forever's database on the 165 it holds. `tools/gear_addon_check.py` scores every item of the addon's list (8,316 items) for all 27 specs both ways and lists what differs, term by term. The badge colour follows the addon: BiS from 97% of the best, epic over 85%, rare over 50%, decided by the server, and the legend says "BiS 97%+"; the percent is floored as the addon prints it, so a 96.6% item says 96%, not 97%. "2nd best" is said beside the percent and no longer replaces it. The caption under the doll says once what its badges measure against (drops under 1%, PvP rewards unless the PvP rewards switch is on). A slot whose better item a rule left out names it with its own reason ("a PvP reward", "a 0.02% drop") in the slot's detail and in its upgrade row, not on the doll. 111 dungeon bosses the data placed nowhere take the dungeon the client's encounter lists name. The shipper sends a hotfix item's caster flags (`caster`); an older shipper is still accepted, and its hotfix caster weapons show without the spell power until it updates.
- Your page only ever shows answers prepared ahead of time. A first start or a new release used to work each answer out while you waited: on the CI runner, the first walk through the page took 61 s, and a request could compute for 30 s. Now the server builds the page in the background whenever data arrives, the server starts or a release changes what the page holds, and each block shows as soon as its answer is ready, starting with your main character's Overview; a block still waiting says the page is building and roughly how long that takes. An answer is never shown once what it was made from has changed: a new upload, a plan, a gear mode or PvP choice, a character hidden or shown on the public page. Every gear mode, PvP setting, spec and news week the page offers is prepared too, and so is the talent history behind the Talents and Fights blocks, rebuilt when Battle.net reads your talents. If one answer fails to build, that block says so, the rest of the page works, and the server tries it again a minute later. Still worked out on request: a plan you ask for, the analysis, and the 3D viewer. The server's `/healthz` says `answers: ready` once the page is prepared, how many answers are in, and which kinds failed.
- The dashboard is redesigned around the next session. Overview opens with at most 3 moves, each with one figure from the server ("4 deaths", "77g still to save of 100g"), then three cards: pace against the route per level, kill speed (seconds a kill with its level gap and pull size, and the newest talent change against like fights), and gold (purse, rate, net for the last 8 levels). "Also worth doing" shows 2, the rest sit behind "N more". A death claim 5 or more levels behind you is an observation, not a move, and repeated death moves merge into one ("5 deaths in Feralas and Tanaris"). Leveling draws the climb as columns per level, where the time went at a level, and gold per level; the record table moved into Details. Fights draws one before-and-after row per talent change, on like fights, 4 at most. How you play splits to-do cards, findings on hold, and observations folded under "What the data shows". Gear lists by slot, weakest first, by default: what you wear with its share of best in slot, the pick, the gain, when it opens. Gone: the climb's calendar view, the level-over-played-time stairs, the kills and quests totals. Durations read one way everywhere, MCP answers and kept findings included: "45s", "12m", "1h 29m", "3h", where they said "1h29" or "29 min"; a few round a minute differently.
- The play analysis runs as ten lanes, one at a time, then a synthesis, all in one chat. Each lane is a question players ask (kill speed, pulls, deaths, gear, talents, route, zones, dungeons, sessions, gold) with its facts measured in code; the model judges them and cites them by id, up to 4 facts from any lanes, and the server writes every number. Lanes go in order of the time at stake. Nothing tells the model to stop or to go on in a new chat any more. On the demo a whole run took 42 tool calls and 129 KB of tool results, against 54 calls and 344 KB for 3 lanes before. The first `analysis_brief` on a copy of a real archive (157,766 events) takes 16.5 s, 11.7 s of it building the character's workspace. The first run in lanes retires every finding kept before it. Two numbers were wrong: a share worked out as `x * 100.0 / y` read "3510%", and dungeon XP an hour against questing went negative or 50 times too high. It is now whole trips at the level they started over questing at that level, unknown with why under 10 minutes of trips or an hour of questing. On the page, a finding kept from an earlier analysis says "From an earlier analysis: not checked again since the data changed" instead of version tags, sits under "On hold until the next analysis", and no longer claims its numbers were recomputed.
- The server's own analysis runs each lane in a conversation of its own, all ten at once, then the synthesis in one more. It was one long conversation that the server cut every 120,000 tokens, nudged twice when the model stopped to ask "continue?", and capped at 12 conversations and 300 calls. In a scripted run on the demo's nine characters (tokens estimated from each request's size, not a bill) a run went from 284,000 to 338,000 tokens down to 150,000 to 157,000, about 14,000 a lane. A lane whose conversation doesn't finish (the model ends its turn in words, a provider error, the budget) is reported missing and the other lanes go on: the synthesis is told, the page says "Not judged in this analysis: Gold, training and professions", `play_analysis` lists it with why, and `dashboard_refresh`'s last try lists every lane with its calls, tokens and cost. `ANALYSIS_LANE_MODEL` puts the lanes on a cheaper model; the synthesis stays on `ANALYSIS_MODEL`. The lanes' facts are built by the page's builder with the page's answers, once per data change, and stored with a hash of their content; a run reads them and works none out. When the hash is the one the last finished analysis judged, and judged the same way, the server calls no model: the run is `unchanged`, costs $0 and isn't a try. "The same way" is a hash of the first request each conversation would send (prompts, rules, shapes, schemas, the player's goals, every tool's description, the models) with the facts replaced by their hash. Facts whose build failed make a try that says so with the builder's error, on /admin too, and aren't a run. A kept analysis written no longer makes any character's facts stale, so a second due character's run isn't held up by the first one's findings, and the rebuild it starts keeps the facts as they were worked out; every other rebuild (new data, the day) works them out again. A conversation that makes the same tool call again gets the same answer once, said to be a repeat; the next identical call ends that lane as missing ("repeated the same call"). Calls are compared after the tool's checks: SQL without comments or extra blanks, and an unknown argument refused whatever its value. On an endpoint with no prices and no token cap, a lane repeating one query 400 times held the server's analysis worker. The first-run estimate on Anthropic is $1.60 for Opus 5.5 (was $3.50), from `tools/analysis_cost.py` remodelled for lanes; an OpenAI-compatible endpoint has none and is held by the check before every call, where the run's first call now goes alone so ten lanes can't pass the budget on a guess. The nightly recheck renders a finding on a lane's fact again after a prepared-data or semantic-model bump, instead of marking it "to revalidate". A semantic-layer answer's tied rows now come in the order of their group: deaths by zone with two zones at 1 death came back in a different order per process, and so did the facts' hash.
- Your own assistant can run the analysis' lanes at once, one subagent each, so a run in Claude Code takes as long as its slowest lane instead of the sum of ten. Before, `analysis_brief` always handed out the first open lane and the run had one query counter for whichever lane came next, so two subagents could not work two lanes. Now a subagent calls `analysis_brief(lane="gear")` (the rules, that lane's facts and the run's id) and passes `lane="gear"` and `run` on its `play_sql`, `query_metric`, `propose_finding` and `analysis_submit` calls. Each lane counts its own queries and keeps its own findings; a key another lane already stored is refused. A subagent that couldn't do its lane hands it in with `missing` and why: it is then missing exactly as a lane the server's runner couldn't finish, named to the synthesis, on the page and in `play_analysis`, and when no lane finished the run stops with no synthesis. A lane's query no longer holds the run's lock, so another lane's calls and `analysis_progress` don't wait behind it (one character's queries still run one at a time in its DuckDB process). Lanes come in in any order and at the same time: a lane is handed in once, and a second hand-in, two racing for one lane, or a call for a lane already in, unknown, of another run or of a character with no open run, is refused with the lane's name and why, and changes nothing. The synthesis opens when every lane is in, and its findings come in the run's lane order whatever order the lanes arrived in. `analysis_progress` lists each lane's state (`lanes.each`: open, handed in or missing, its queries and findings). The server's own lane conversations get none of these arguments: their requests are the same bytes as before, so the upgrade reruns no character's analysis. An assistant that never names a lane gets the same answers as before, lane by lane: on a whole demo run, 52 of its 64 tool answers are the same bytes, and the other 12 differ only by the fields below. Gone: the run's `touched` and `columns` (the tables and columns its queries read), with `tables_touched`, `tables_total` and `untouched` from `analysis_progress` and `tables`, `tables_total`, `untouched`, `columns` and `columns_total` from a finished run's `coverage`, which keeps `sql_calls` and `kb_calls`. Nothing read them since the lanes replaced the coverage pass.
- Every MCP tool call writes one `mcp_call` log line: the tool, the result (`ok`, `tool_error`, `error`), seconds, the answer's size in bytes, and an opaque `caller` that changes at each restart. An analysis run writes `analysis_run` lines (run opened, finding accepted or refused, pass handed in, run finished or left) and `analysis_workspace` lines (opened, closed). No tool arguments, SQL, answer text, finding sentences or readable caller. Before, a run on a live server left nothing in the app's logs: the MCP logged only crashes. `/healthz` counts the calls (see Upgrading). docs/self-host/monitoring.md shows each line.
- A dungeon run's party keeps what ForeverDB_Helper said about each groupmate. A run on 1 Dec showed its four groupmates by name with no level, class, race or role, though the helper had recorded all of them and the shipper had sent them. The helper names a groupmate once a day, when the group forms; since 0.13.8 the combat log also names every groupmate every 10 minutes, with nothing but the name, and the party took the newest row per player. Each fact now comes from the best row that has it, and a row with less never erases one; `source` says where they came from. The fix is on the server: runs already stored show their facts again with no resend. A level of 0 (the game hadn't loaded that unit) is now no level. With the helper, each groupmate also says `guildmate`: whether they were in your guild, as the helper's journal gives both guilds at that time (the shipper compares them on your machine and sends only yes or no; nothing when the journal lacks either). The shipper's log now says once a run when ForeverDB_Helper's journal is in a layout it doesn't know (1.9.0 writes the same as 1.7.4).
- Opening Fights no longer works out the talent history again. Each open re-ran the history's semantic-layer questions just to find the kept answer's key: 29 ms of a 30 ms request on a Mac, 800 to 900 ms on CI's runner, where every other kept answer takes a few. The history is now kept with the character's copy of the events and worked out again only when the events change, Battle.net reads the talents again, or the UTC day turns; a vm-wow that doesn't answer is said and not kept. The Talents tab and the MCP's talent changes read the same kept history.
- While your page is being rebuilt, it says so instead of working each answer out beside the rebuild. After an upload (every play session) or a setting changed while the server was down, the page shows one line in place of its tabs ("New data arrived. Rebuilding the page: about 1m."), checks again when the server says to, and draws itself once the new answers are in, without a reload. Before, each request worked its answer out on the slow path next to the rebuild (23 s for a page on the owner's data on a Mac, around a minute on a home server), which also slowed the rebuild. An upload now shows when its rebuild is done (decision 2026-12-01). The MCP tools answer as before. The live public view (`VIEW=public`) now serves only its own prepared set too, with the same placeholder while it is built; the static public site and the friends' sealed bundles are files and never wait.
- An icon that fails to load no longer turns into the game's red question mark. On the hosted demo's public page, one failed request (a phone changing networks, a host busy with the page's hundred-odd icons) swapped Black Slippers' boots for the question mark for good, which the game uses for an item with no icon at all. The page now loads a failed icon twice more before it gives up, and then keeps the slot's glyph. An item whose icon the catalog can't name keeps its glyph too, titled "Icon not known": 111 of the catalog's 32,011 (45 with no icon file in the Item table, 3 pointing at the question mark's own file, 63 with a file the icon table doesn't name), none on the demo, 4 in the owner's own records. The demo's guard test missed the question mark on the public page and now catches it.
- Gold per level. Each level of the climb now carries its purse: net, income and what the records price as spent, from the Recorder's purse readings, and the level in play its purse so far. A level with no figure of its own says why: before the first reading, or counted in an earlier level when one move between two readings ran through it. The `levels` tool returns the same numbers (`gold`), as its help line already promised. Leveling draws them as bars, one per level, and the Overview's gold card shows the net for the last 8 levels.
- A reference bump that changes no data no longer marks your kept findings "to revalidate". Polestar 0.4.4.1 changed only version strings, yet every finding read from the KB, the route or the gear data was marked and waited for a new analysis. Each analysis build now records a digest of what those files hold, minus where they come from, and a kind whose data is the same is not a change. Findings already marked by that bump hold again on load and go back to the nightly recheck.
- Polestar 0.4.4.1: 0.4.4's data with a fix for a blocked-action warning in the older dungeons, and the shipper installs Recorder 0.4.4.1. The prices of the patterns and vendor goods the profession guides buy now come from the release's Codex, which had them all along, instead of 0.4.3.1's pinned guides; the trainer recipe and rank prices, and 8 rows the guides no longer buy, still come from the pin.
- Trainer recipes are priced at ForeverDB's prices, seen at a Forever trainer, with ForeverDB's data version and client build named. Before, 24 of the 67 recipes Polestar's guides teach at a trainer had a price (from 0.4.3.1's guides) and 43 had none; now all 67 do (the 24 unchanged), and so do 80 more the guides name a trainer for. A price ForeverDB only has from Classic says so. The skill a recipe is learned at still comes from 0.4.3.1's guides. The 31 profession rank prices, still from those guides, now say "not re-checked since build 1.60.1.71139" once the client build moves past it, and a test fails at that bump so the bumper decides. ForeverDB's data is taken at 2026-12-01.ea223a3a for this.
- The Overview's verdict says what it compares with. It read "On track" beside "the last 5 levels took 1.4× Polestar's route time": "on track" meant up to 1.5× the route, and the page never said so. The verdict now says it against the route: "at or ahead of Polestar's route" with a green dot up to 1.0×, then "slower than Polestar's route" (amber, up to 1.5×), "behind Polestar's route" and "well behind Polestar's route" (red). The server picks the words and the dot, and `next_moves` carries the same words as `pace_verdict`, or `pace_verdict_why` when there is no pace.
- A fight's opener is something you did. A priest buffed with someone's Thorns and hit before casting had Thorns as the opener: the client writes a damage shield's hit with the buffed player as its source. The opener is now a cast, a swing, a shot, or a spell you cast in that fight; a damage shield, an item or enchant proc and a pet's hit never are. A damage shield's damage still counts in the fight's damage, on a spell row of its own (`by` shield). The shipper reads its combat logs again by itself (fight reader 7): on the owner's logs 4 of 352 fights had Thorns as their opener; 2 now open with the cast, 2 the shield alone answered have none.
- The page's kept answers follow the clock. A set built at 10:00 and opened at 20:00 showed the rested XP of 10:00, and an auction listing stayed "on sale today" until the next build, up to a day later. Each answer now keeps the time it was worked out from (the last rested reading, a listing's scan, a scan's day, an event's start) and the server applies the clock per request, with no store read: rested XP, every auction "days ago" and the words made from it, a scan past its 3-day window, the days to a coming event. What a moving window counts (gold per level over 30 days, the price list's days, a listing leaving the sale) changes the advice itself, so the set is built again at the instant the next row leaves, served as it was until that build is in. The MCP tools work these out per call, as before, and agree with the page at the same instant. An answer worked out when asked (before the first build) takes the clock the same way: it was made from the planner's inputs, kept up to 2 minutes, and across an hourly rested XP step said 2,622 where the kept answer said 2,625.
- A restart with nothing changed builds nothing. The first check after a start rebuilt the whole set (35 s on the owner's data) and held the first page's talent history and Fights for 11 to 15 s. It now builds again only when the data or the state folder's choices (gear modes, the PvP toggle, plans, kept analyses) moved while the process was down, and it makes the copy of the events that the talent history reads once at the start. The Fights block is in the set, and follows a talent history that moved after the build. A character name the store doesn't know costs one store read per 10 s at most, not one per request, and the price list (900 KB on a real account) loads with the Character tab, the only one that shows it.
- `analyse` no longer writes to the state folder. It is annotated read-only, yet in a fresh process the first tool to open the analysis stored the compiled semantic views (`cache/views-<hash>.json`). The page's builder now stores them after each full build, so the next process still skips the 1.6 to 5.3 s compile, and a tool call only reads them.
- The answer-review stack (`tools/answer_review/stack.py`) serves its page from a built set, as a server does. Its first page worked out every answer on the cold path, 26 to 27 s on CI's runner against `shot.py`'s 30 s wait.
- Kill speed is the analysis' first lane, whatever its share of the time at stake; the other nine keep their order. A ForeverDB.net data refresh (item sources, stat weights) no longer marks kept findings "to revalidate": a finding on the upgrade tables was held until the next analysis, though the nightly recheck runs it on the new data anyway.

### Upgrading

- Update the shipper on each player's PC, friends' too, for the combat log's line to say why: an older shipper's setup report has no `combatlog`, and the answer stays the general "Type /combatlog in game..." line.
- The first start on this release builds the page's whole set: a set on disk from another release is not read. Each block shows once its answer is built, the main character's Overview first. Measured on a Mac from process start, data already in the store, `MODEL3D` and `WOW_ITEMS` off: the one-character demo had its Overview at 10.2 s, its first tab at 12.2 s and the whole set at 23.1 s (73 answers); the nine-character demo 10.6 s, 12.8 s and 159.0 s (456 answers). Not measured on a home server or a real archive. The set file (`answers-<view>-<account>.json` in `ANALYSIS_STATE_DIR`, else `WOW_STATE_DIR`) grows: the review's nine-character run went from 343 answers and 8.7 MB to 553 answers and 29.0 MB, 84% of it gear.
- The page's answer routes (`/api/chars`, `/api/char`, `/api/overview` and the others the page reads, full and live public view) answer 503 with `Retry-After` (2 to 10 s, 5 when the last build's time is unknown) and `{rebuilding, why, since, expected_s, line}` while their answer waits for a build. `why` is `first`, `version`, `new data` or `changed`. A probe or `curl -f` loop on `/api/chars` now fails until the first tab is built: wait on `/healthz` instead. An answer a finished set lacks is a 500 naming its key. `/healthz`, `/api/config`, static files, sign-in and `/ingest` never wait.
- `/healthz` still answers 200 while the page builds and gains: `answers` (`ready`, `building` or `incomplete`), `answers_built`, `answers_expected` (null before the first full build), `answers_stage` (`first tab`, `default choices`, `whole`; null before the first tab), `answers_failing` (the kinds that failed, only when one did; retried at the builder's next pass, every 60 s), `analysis_findings_accepted`, `analysis_findings_refused`, and, when the MCP runs in that process, `mcp_calls` and `mcp_call_seconds`. Those two are nested per tool, so a pusher that forwards only flat keys skips them.
- Durations in MCP answers and kept findings read "1h 29m", not "1h29" or "29 min". A script that parses them needs the new form.
- Kept findings stay until the first analysis in lanes, which retires them all.
- `ANALYSIS_LANE_MODEL` is new and optional: unset, the lanes run on `ANALYSIS_MODEL`. No setting is removed or renamed: the caps that went (120,000-token segments, 12 conversations, 300 calls, the nudges) were constants in the code.
- A release that changes anything a conversation of the analysis reads first (prompts, finding rules, shapes, tool descriptions), new goals for a character, or a host that changes `ANALYSIS_MODEL` or `ANALYSIS_LANE_MODEL`, makes each character's next due run call the model again even on the same facts: one run per character, at its next due time. The first due run after this upgrade is one of those (no earlier run recorded how it was judged).
- The spend file keeps finished runs' averages under `lane_runs`. The old `runs` averages, one-conversation runs at about twice the tokens, are no longer read, so the first run after the upgrade is estimated from the guess again.
- A run in progress across the upgrade goes on where it was: its run file loads, and loses `touched` and `columns` at its next save. Analyses kept before keep those fields in their past runs' `coverage`; new runs don't write them. A script reading `untouched` or `tables_touched` from `analysis_progress` gets nothing.
- Update the shipper on each player's Mac: it now sends a weapon's damage spread (`var`), all its caster flags (`caster`, with 0x100) and the five weapon damage tables. With an older shipper, a weapon known only from the hotfix cache gets its average damage (no spread, so the tooltip shows one number) and a caster weapon's damage without the game's cut (a third too high one-handed). It updates itself from the server; the updated shipper sends those items again by itself.
- Update the shipper on each player's Mac: it now sends a weapon's caster flags (`caster`) with the item facts it reads from the client's hotfix cache. An older shipper is still accepted, but a caster weapon known only from its hotfix cache (an item newer than the shipped catalog) then shows without the spell power the game gives it and scores too low; the updated shipper sends those items again by itself.
- The lane order is part of each character's facts, so their hash moves for every character whose first lane was not kill speed: those rerun once, at their next due time after the facts are rebuilt. The judge key (prompts, rules, models) does not move, and a character whose first lane was already kill speed reruns nothing.
- No new port or volume.

## 0.13.9 (2026-12-01)

- Polestar 0.4.4. Routes, class, trainer, gear and dungeon data are rebuilt from it, and the shipper installs Recorder 0.4.4 (its code is the same as 0.4.3.1's). Its profession guides dropped the trainer recipe prices, pattern and vendor prices, and rank prices and levels from their notes, so those still come from 0.4.3.1's guides, pinned and named as such in the data.
- An export that comes out with a table empty, or short by more than a fifth, now fails and names the table, instead of writing it. Rerun on 0.4.4, the craft export had quietly emptied 100 rows.
- Expert and Artisan Blacksmithing, Leatherworking, Tailoring and Engineering trainers stay in the trainer data: 0.4.4 names one trainer per faction step, which the export would have skipped.
- Profession guide steps keep their specialisation (Armorsmith, Weaponsmith and the rest), and a recipe's trainers come from the guide's `learn` line.

## 0.13.8 (2026-11-30)

- A late Battle.net read no longer puts an old talent build back. Battle.net's profile lags the game: it still read 2/0/31 nine minutes after ForeverDB had captured 4/0/31, `fight_builds` took the later read for the newer truth, and all 280 fights sat under 2/0/31. Two causes. ForeverDB's capture was set aside as `outpaced` as soon as the Recorder stored anything after it (a weapon skill-up is enough), and nothing checked what the later Battle.net read showed. Now the chain is the addons first: a Battle.net read that shows a build an addon's earlier capture has grown out of (no tree with more points, fewer in total) is a late read. It holds no fight past the start of the window the addon saw the change in, it is no change, and neither is the profile catching up afterwards. Battle.net's source line reads `behind` with the capture that shows it, and `disagree` lists its value beside the addon's (the page says "Battle.net 2, ForeverDB 4"). An addon's newest build stays in force after its newest read until a stored source saw a talent change or a level gained (a point to spend), whatever else was recorded. The fights between ForeverDB's two captures are no longer Battle.net's to place (it showed the old build until after that window had closed). The next source that has it places them: the character's level at the fight, since a level gives its talent points (basis `level`, new). At the level of the old build's points the fight has the old build, which is certain. Above it the fight has the build that level's points give, on the assumption that each point was spent at its ding: said in `how`, never presented as a read, and not used when the stored data contradicts it (a point already there and unspent at the old build's last capture). 33 to 35 points across levels 42, 43 and 44 reads 2/0/31, 3/0/31, 4/0/31, the middle one because the whole gain is in one talent; with several talents gained the levels in between say `talent_order`, and a respec inside the window stays `change_window`. Read-time only, no rebuild.
- "To revalidate" names the prepared data the server serves now. After an upgrade the chips said "prep version 17 -> 25" under a status line saying the server serves 30: the reasons were the text the last nightly recheck wrote, under the version the server had that night. They are now said again on every read against the running server (the page, `play_analysis`, `analysis_brief`). `play_analysis` no longer has a bare `manifest` that read as the server's: the last run's build is under `last_run.build`, and the version served now is `analysis_status.version.now`. A marked finding whose definitions are the server's again (a rollback) says the next recheck runs it; the brief doesn't hand it to a run and a finished run doesn't retire it.
- One driver per analysis run. A character has one run file, and the server's own run plays the same tools as your assistant: on 30 Nov the timer's run started while the owner's assistant was running the analysis he had been told was "cheaper" to run himself, both went on from what the other handed in, and he paid for the server's run. Now the run's record names its driver. While your assistant is driving it (its last call under an hour ago) the server's timer and the page's button wait for that character: the timer looks again at the next rebuild, the button says why not. While the server's run goes, `analyse`, `dashboard_refresh`, `analysis_progress`, `analysis_brief`, `analysis_submit` and `propose_finding` are refused with who runs it, since when and where it is ("now at lane 21 of 27") and what to do (wait, then `play_analysis`); `play_sql` and `query_metric` still answer and no longer count in the server's run. A run left half-way for an hour is nobody's: `analysis_progress` says what going on keeps (its questions, lanes handed in, verified findings) and the take-over is written on the run and on its record when it finishes (`resumed`); one with nothing handed in gives way to a new run. The words changed with it: past the threshold the card and the assistant's notice say the server refreshes it "after your next /reload or logout" (the timer is checked when new play lands), where they said "any time now", and that it waits while your assistant runs it; `analysis_status` says when the server's own run comes on your own account too; and while the server's run goes, neither the page nor `analysis_status` says to ask your assistant.
- A finished analysis is what you see. A run that said it kept 24 findings left the page with the same 40 as before, each "to revalidate", and no nudge: a finding judged under older definitions is not re-run by the nightly recheck, so its weight never moved, and ranked by score the 40 old ones stood above every new one under the cap of 40. Findings judged under today's definitions now come first, in the list and under the cap. A finished run retires every finding still marked "to revalidate" that it did not propose again (the brief says so; a run that stops half-way and the nightly recheck retire nothing, and a finding a recheck marks while the run goes was never handed to it, so it waits for the next run). The run's record tells what is in the list: `findings` has `kept` (this run's findings really there), `cut` and `retired`, with their keys in `cut` and `retired`.
- "People you keep running into" has people in it. After three weeks of play the section said "382 players crossed your path, none of them twice yet". It read Polestar's version probe, which asks a player once a week, and ForeverDB_Helper's groupmates, and left the combat log's sightings out: 381 names on the owner's rows and nobody on two days, while the log named 1,706 players in a single day. The page and the `players` tool now count a day whichever source saw the person, one row a person, and say under the count what named them, since when, and why a second day could hardly show before (`sources`). The sightings a shipper up to 0.13.5 stored with first names only (two days, 410 of them) are said and left out: on Forever a first name is shared, and read as "the one surnamed player with that first name" it was somebody else for 11 of 37 names when checked against the log itself. The journal's "Players around" keeps to the people probed or grouped with. With `groups`, the `players` tool keeps `sources` as what named the people; what each addon keeps of a group, which had that key, is now `group_sources`.
- The shipper gets those sightings back by itself, and a groupmate is grouped. It kept one combat log sighting per player and 10 minutes whatever the context, so a player who fought nearby and was invited inside the same 10 minutes was never sent as grouped: 73 party-flagged lines of one player in the owner's log, no grouped row. Such a player now has a second event. And every combat log an older shipper read is read once more for its sightings alone, from `Logs/` or from the archive's copy when the log is gone: whole names under the character's own key, the lost groupmates with them. On the server a first-name row is replaced once the log named a player of that first name on that day, and "not counted" shrinks to what no log gave back. A row in the section now means two days: "grouped twice" counted sightings, and a groupmate in the combat log is one every 10 minutes. The Grouped column shows days.

## 0.13.7 (2026-11-30)

- Class training is priced at Forever's real prices. The 0.60 estimate from Classic's table is gone for class spells: the shipper now reads the prices ForeverDB saved from your trainer's window (spell id and copper, what the game asked you, reputation discount included; feed `wow-foreverdb`, kind `trainer_prices`), and a bundled Forever list covers everyone else (`data/class-prices-forever.json`: 1,294 prices for the nine classes, from Method's class spell pages, read 2026-11-30). The two agree: 83 priest prices from the window are each 0.9 of the list, to the copper (Honored). Each training row takes the first basis that has it: the purse's own fall (`measured`), the window's price (`game price`), the list at the share the window asked of it, or as listed with no window seen (`forever price`), then Classic's table times the measured share (`estimated`) for the few spells the list lacks, then Classic's alone, an upper bound never counted. On the owner's 49 trained ranks: 12 measured, 13 at the window's price, 24 at the list times 0.90, none estimated. Training since level 40 reads 17g 7s 67c; the estimate said 14g 5s, because Forever flattened prices by level and the cheap Classic ranks went up. `class_guide` prices `train.now` the same way and `cost_basis` counts the ranks on each basis; `training_cost_copper` follows, with `training_cost_from`. New table and model `trainer_prices` (`trainer_price_copper`, `trainer_prices_seen`). Nothing to do by hand: the shipper sends the table on its next run and the rebuild re-prices old spends.
- A pull is one fight even when a shield takes every hit for a while. A fight ended 6 seconds after its last damage line, so a priest whose shield absorbed an elite's hits for 6.2 s while three casts with no damage in them went out had one 42.0 s pull sent as two fights: 6.4 s with no kill, then 29.4 s with the kill and the wrong opener. A fight now stays open while the player and a living unit of it still act on each other without damage: attacks missed, dodged, parried, resisted or fully absorbed either way, the player's own cast on it, a debuff put up either way. Its end, its length and `active_s` are still the damage lines'. On the real logs read: 140 fights before, 139 after, and no other fight changed. The combat log reader is revision 3, so the shipper reads your logs again by itself after the update (a log deleted from `Logs/` from its kept copy in `combatlog/`), the merged fight replaces the first half, and the server leaves the second half out. Prepared data 29, rebuilt on the next start.
- Published pages tell the talents by the same chain as your private page. The friends' page listed talent changes only from your addons' saves, with Battle.net's readings left out of every bundle, and the public page had no talent changes at all. Now both are built with them, Battle.net's readings read from the server's own store (never a call to Battle.net), and each change names its source and when, as on the private page. The public page shows the changes with their day and each source's standing, nothing else new: no time of day, no fights, no other players. The card on the public page, the friends' page and the demo says who read the build it draws. One limit: the server keeps Battle.net's reads 23 days and rebuilds every page daily, so a page nobody rebuilt for 23 days (a publisher that stopped) draws no Battle.net talents or changes and says the source is no longer current.
- The skills reach a client that has tools only. A host that shows the model neither MCP skills nor resources never passed the how-tos on. A new `skills` tool lists them by name and description and hands a skill's file when asked, byte for byte what the Skills extension serves, and the server's instructions say to call it first for a how-to question. A new skill, `wow-analyst`, holds the method for advice past the tables (join sources, name the mechanism, check the comparison and the game rule, end on what to do tonight), with the checks the A/B judges marked in `failures.md`; every other skill points to it.
- Class training is counted at what the purse paid. The bundled trainer table holds Classic's prices and Forever asks less: on the owner's rows six ranks priced 11g 60s cost 6g 78s 97c, and 6g 80s priced cost 4g 25s 79c. That gap sat in `gold_spent_copper`, in the income and in the part no record explains (48,103 copper of income in 7 minutes that never existed). `gold_spend` now takes, in order: the purse's own fall when two readings sit around a trainer visit with nothing else that moves money (measured); Forever's price for a recipe and for riding; the Classic table times what the measured visits paid of it (estimated, 0.60 on the owner's rows); and with no measured visit nothing is counted, the table's price stays beside the row as an upper bound and the income is at least the net. Every row says which (`spend_basis`, new, with `spend_table_copper`). Since level 40 the owner's training reads 14g 5s, it read 23g 70s. `class_guide`'s training prices are scaled the same way and say so (`cost_basis`): 13 ranks at 9g 72s, where it said 16g 20s. Prep 29.
- `mount_goal` gives a time when the purse fell. With a negative recent net rate the answer was "never". Each tier now has the time at the all-time net rate and at the window's income rate (if nothing more is spent), `rates` names each one's window and n, and `purse_fell` says what the window holds: 14g 5s of training against 10g 12s that came in, on the owner's rows, and about 2d3h of play to the 100g either way. The plan's text and the page's mount line say the same.
- `check_plan` can say ok. It refused the plan's own XP, because rested XP grew by the second between two `plan_session` calls (46,734 then 46,733): the time away now counts in whole hours, so the same store gives the same plan. It also refused years, dates and the item id inside a Wowhead link: those are skipped. A number another tool gave goes in `other` (`[{value, tool}]`), is accepted and is listed back as declared; a number typed by hand is still refused.
- A talent build stays in force after Battle.net's newest read. `talent_changes` counted 44 fights and 68 kills on the current build where the log had 52 and 80: the 8 fights after the newest read had no build. Now the newest build holds until a stored source says the talents changed (the Recorder saw a talent spell learned, or an addon saved another build), the rule the addons' builds already had.
- A change's before and after say what was killed. `per_change` gains the creature level range, the mean creature level against the character's and the elite kills on each side (`change_creature_level_min_before` to `change_elite_kills_after`), and `per_change_mob` the level gap at the fights. An answer had read "easier mobs" off the XP per kill where the store had creatures of 35 to 38 before and 40 to 42 after.
- `list_metrics` without arguments is a two-level index: each model in one line with its metrics' names (19,600 characters, it was 37,900 with a line per metric and 99 from its limit), and a metric's definition with `model`, `names` or `search` as before.
- "How you play" says where your analysis stands, always, and you can refresh it from the page. One line in every state: current, getting old, out of date, made on older analysis data (the prepared data it was made on is not the version the server serves now) or no analysis yet (that one only where you can do something about it: an assistant to ask, or the button below). A read that failed says so there, never "current" or "no analysis yet". Before, the page said nothing until the analysis was out of date. `play_analysis` and `character_summary` carry the same object on every answer as `analysis_status`, with the play since, who made it, the level then and now, and how to refresh. On the full page of whoever pays for the server's runs (you on your own install, the owner's account on a shared one), when the server has a model configured, a **Refresh on the server** button starts the server's own run for that character: it shows what a run costs, on your own credit, before the click, refuses with the reason while a run of yours is in progress or the month's budget would be crossed, and follows the run to its result without a reload. Asking your own assistant stays the free way, next to it. A friend's account on a shared server has no button, since the run would be on the host's credit: its line says when the server's own run comes. Never on the public page, a friend's view or a zogzog bundle.
- A ride is a boat, a zeppelin or a tram, read against Polestar's own list of routes. `rides` and `ride_s` counted every ride flag the Recorder raised, and it raises one whenever your position moves while your own speed is 0: a knockback in a fight does it. One real history read 430 rides and 4 h 01 aboard, 84 of them inside one zone. Now a ride begins at one of Polestar's docks or stations and ends at that route's other end: the same history holds 13 boat crossings and 6 tram rides, 48 min, each with its route (`ride_route`: `boat-menethil-southshore`, `tram-stormwind-ironforge`). A boat's flag that ends elsewhere (a hearth cast on deck, a flight straight off the boat, a logout aboard) is ended by your positions at the far dock. The tram raises no flag, the game gives no position inside it, so it is read from your positions at its two stations. The other flags stay in the records and count as nothing.
- The current talents come from whichever source has the whole build. `character_summary`, `class_guide` and `class_meta` answered "no talents known" whenever Battle.net was off or absent, even with ForeverDB's capture or WoWSims Exporter's save in the store. The page's talent card said "No talents yet" and the gear advice fell to the levelling default in the same case. Now it is a chain: Battle.net's read when it is on and has the character; the newest whole build an addon read otherwise, or when that read is the newer one, in the game's three trees, with its `source`, its read time, `status` (`outpaced` when other sources stored talent changes after it) and `learned_since` (the talent spells the Recorder saw learned after it). With no whole build there is still none, and `talents_why` lists the talent spells the Recorder, Altoholic and the combat log show known: spells are not points per tree, so no build is made of them. The talent card and the gear advice's spec read the same chain: the card draws the addon's build and says who read it and when, and the advice says "as ForeverDB last read them" when that is where the points came from.
- Seven wrong facts from the first A/B of the analyst, each fixed where it was made. Gear: a reputation item asked for one standing too low (Talisman of Arathor at Neutral, it is Friendly; no item in the file asked for Exalted). ForeverDB's rank counts from 0 and the export read it from 1: the mapping is fixed and the 308 reputation sources in `data/foreverdb/item-sources.json` moved up one standing. `class_guide`: `train.now` listed every rank of the level; for the character's own class and level it now lists only the ranks its recorded spellbook lacks (the newest ten one by one, the rest counted and priced), each with `cost` as a player reads it (2g 20s) beside `cost_copper`. The spellbook reads every source in turn: Altoholic's, the Recorder's learn records, then the combat log, where a rank you cast is a rank you learned, so a rank trained with the Recorder off is no longer listed to buy once a logged fight shows it cast (`sources` names the ones used). Its reference talents come with `reference_guides`: each guide's URL, build and what it takes instead, so the median is no longer handed over as a verdict. `route_reference` with a class and no level returned the side's median under the class's name; it now returns the class's own table and `class_totals`, every class's whole route in one answer. `sanity_check` said "there is no combat log" whatever the store held: its note and a new `combatlog` field are written from coverage and the fights, and an Enchanter's bare slot is its own to do only where its skill reaches the lowest recipe for that slot (the neck needs 210). Two knowledge base records now say what their sources say: Method's priest pull casts Shadow Word: Death on cooldown (the finisher advice is the 30% backlash rule's), and the battleground XP record no longer cites a thread for the opposite of what it says. The `rides` count is fixed in the entry above.
- The loot's vendor value no longer depends on what the server did first. `item_values` is read from the item catalog, which a page or the plan loads; an analysis built before that kept no prices for as long as it lived (`loot_vendor_copper` unknown, every item in `loot_items_unpriced`), on the same events that gave prices a minute later. The catalog is now part of what says an analysis is out of date: it is built again the first time it is read with the catalog there, and on a new game build. With no catalog at all the value still reads unknown, never 0.
- Gold reads as net, spent, income and what no record explains. An A/B answer said "you earned 20g 96s since level 40 but the purse only went up 1g 65s; the data can't see what the rest was spent on". The semantic layer now holds, for every move of the purse between two readings: net (`gold_moved_copper`, the purse at the end less the purse at the start), spent (`gold_spent_copper`, new: what the Recorder saw learned, a class spell, a recipe, a profession rank, a riding tier, at the bundled trainer tables' price; derived, never a payment seen), income (`gold_income_copper`, new: net plus spent, so at least this was earned), the quest money recorded (`gold_quest_copper`) and `unexplained_gold_delta`, now income less quest money: loot coin and sales less the spending nothing records. Repairs, vendor and auction purchases, sales, mail and flight fares have no record in any addon the kit reads: they stay in the unexplained part, never in a category. A new model, `gold_spend` (`spend_copper`, `spend_records`, `spend_unpriced` by `spend_kind`), lists each thing learned with its price or why it has none, and each flight, unpriced. By level (`per_level`), by session (`per_session`, new for gold) and by hour (`gold_income_per_online_hour`, new, next to `gold_per_online_hour`); the levels and the sessions add up to the whole. On the owner's data since level 40: net 1g 65s, class training 23g 70s (16 spells), income at least 25g 35s, quest money 6g 13s, 19g 22s of income no record names. Prepared data version 26: each character's tables are rebuilt once.
- The gold rate has a recent window next to the all-time one, and what projects from it says which it used. `character_summary`'s `play.gold`, `mount_goal` and the plan read the purse over the newest sessions that together hold 5 h online, over the ones before, and over everything; a mount tier gives its time at the recent rate and at the all-time one (`eta_all_time_played`), and says when the purse fell over the window instead of a time. The plan's gold rate was the last 14 days; it is now those two windows. On the owner's data: 1g 05s an hour net all-time, -40s over the last 5 sessions (9 h 45 m, 23g 70s of training in them), and 2g 02s against 2g 05s an hour of income, recent against earlier. Two rates and what they rest on, no forecast.
- `character_summary` says how you play, in one read: `play` holds the solo and group share, XP by source, the time on foot and mounted, the downtime between pulls, the deaths with the creatures around each, net gold an hour, professions, lowest health by pull size and the damage make-up. Each field goes down its own chain of sources, the most accurate first, and says which one answered (`source`), on how much (`n`), how (`basis`), what that source cannot see (`cannot_see`) and the metrics `query_metric` cuts further; `unknown` only when the whole chain is empty, never a 0 (no position record: the time on foot is unknown). Professions come from the character sheet, else from the Recorder's newest skill-up of each profession (`skill_rank_now`, `skill_cap_now`, new): a profession with no skill-up since recording started isn't seen, and the field says so. With no combat log the pull size is the Recorder's kills per pull. Without the Recorder the deaths are the combat log's own, inside its fights only, the group is Polestar's dungeon time and the damage others dealt in the logged fights, and the gold is the net moved with no rate. Polestar and the Recorder alone fill everything but the damage make-up. In the first A/B of the analyst stage each answer rebuilt this picture in 37 to 569 calls.
- Deaths sit next to pull size. `per_pull_size` now holds, per number of attackers, the logged fights with their lowest health and the deaths inside them (`fight_deaths`, new) beside the Recorder's deaths that had that many hostile creatures around (`deaths` by `attackers`: the count `sanity_check` already gave, now a dimension). On the owner's data: 16 deaths with one creature around, 3 with two, 10 with no count, and 0 deaths in the 52 logged fights, said as a number instead of left to a guess.
- `plan_session` answers with options to choose from, in `price_options`' shape: the route (`o0`) and up to two runners-up, each with its time, XP and level, the basis of every number, what it gives up against the route, its risk and what can't be priced with the reason. Its `markdown` and `brief` are gone from the MCP answer (two versions of one brief gave the same sentences); the page's plan text is unchanged. `check_plan` accepts the numbers of the priced options, so a write-up can pick a runner-up. The `wow-plan-session` skill no longer forbids the web or SQL and asks for the choice and its reason.
- The plan no longer sends you to an auction house in a town that has none. The errand goes to a stop in a capital or in Gadgetzan, Booty Bay or Everlook (the knowledge base's `econ.ah.cut`); when the session's route passes none, the sell option says so. On the owner's plan it was offered in Powderfuse Port, which has the Black Market only.
- A grey item is vendor loot whatever its scan price: the sell-on-the-AH list and its gold an hour leave out Poor quality items (the client's item quality). On the owner's data Long Soft Tail was the second item of the list and the rate read 1g 30s an hour; it reads 86s.
- One talent build reads as one build whatever the source. `talent_changes` showed one build as two in `fight_builds`, which reads as a respec that never happened: ForeverDB's `31/0/2` "Shadow" and Battle.net's `2/31` "Shadow Magic" are the same priest. Every source's build is now told in the class's three trees, in the game's tab order and by the client's names (`2/0/31`, Shadow), so equal builds are one row with their fights summed, and `sources` on the row says who read it for how many fights. An addon's build also no longer gives way to a Battle.net read of the same build spelled another way.

## 0.13.6 (2026-11-29)

- Talent builds for a player on the required addons alone: a fight now has a build beside it. `talent_changes` answers with `fight_builds`, the combat log's fights by the build in force (fights, kills, dps and seconds per kill per build), from the best source whose build holds the whole fight: ForeverDB, then WoWSims Exporter, then Battle.net between two of its reads. A fight inside the window a change fell in, before Battle.net's first read or after its newest one reads unknown, with the reason. Battle.net's builds are dated by its real reads, 2 hours apart, not one per day: a change lies between two reads, the window is wider when reads were missed and says so, and a Battle.net change is listed only where no addon that reads the whole build covers it. All of it is read from Battle.net's 3 weeks when asked, behind "Battle.net data to my AI", and kept nowhere: the prepared tables are the same with and without it, so a kept finding can't quote a Battle.net build. No page and no answer calls Battle.net: the exporter reads it every 2 hours into the server's own store (23 days), and a character's readings are worked out once per read of the exporter's, however often a private page or the tool asks. The public site and the demo, built once, take nothing from Battle.net. An addon's newest build no longer stands for a fight after Battle.net read another build: that fight gets Battle.net's, or none.
- Prepared data 25, rebuilt on the next start. XP by source sits on the level it filled: a hand-in that crossed a ding put all its XP on the next level, so 5 of the owner's levels read a negative `unattributed_xp`. The record now carries the part that filled the old bar (`xp_prev_level`, the bar's own cut), and the residual stops at the newest bar reading. Kill speed (`combat_seconds_per_kill`, `kills_per_combat_hour`, `kill_speed_combat_s`) reads outside instances on both sides and is unknown under 10 paid kills: the owner's levels 24, 31, 32 and 33 read 239, 86, 545 and 42 s a kill from 3, 6, 1 and 4 kills between dungeon runs. A faction's standing (`rep_standing_now`, `rep_reaction_now`, `rep_to_next_points`, `rep_to_next_s`) is refused unless asked by `faction_id`: by level it returned whichever faction changed last. `zero_xp_kills` is retired (the Recorder writes no XP of 0 on a kill; `kills_without_xp` is the count), `climb_kills` counts the kills that paid, `progress_readings` leaves out the point added at a ding. `per_zone` and `per_guide` keep the rows with no zone or guide under an `unknown` row (8.1% of the owner's XP was missing from `per_zone`). Gear, sheet, stat and fight counts read unknown (NULL) without their source, where they read 0. Ratios and rates carry 2 decimals at most, sums of seconds 1, on both stores and in any row order.
- Nine measures over the fights and the dated changes, each unknown (NULL) when it has too little to read. Before and after a change: kills and seconds per kill each side of a spell learned, a gear swap or a talent, from the Recorder alone (`per_change`), and seconds per 1,000 HP by creature level from the fights (`per_change_mob`). Kill time by creature level and rank (`per_creature_level`). Downtime between pulls (`pull_gap_s_median`, `pull_down_share`, and the fights' own). Damage taken by source (`per_damage_source`). Lowest health by pull size (`per_pull_size`). What your damage is made of, and the opener (`per_spell`, `per_opener`). The players you met in fights (`per_player_met`). The spec read with its evidence (`per_spec_source`): unknown when the build is older than talent spells learned since. A finding whose text may hold another player's name, or the name a player gave a pet, carries the `untrusted` note in `play_analysis`, `propose_finding` and the judge's brief.
- Answers come sooner, with the same content. Every question the pages and the tools put to a character's events walked its whole history; a question that names its feed and its kinds now walks those rows only. And every answer read and hashed the whole history again to learn that its tables were still current; it now asks whether the events moved since those tables were built. And building those tables walked every stretch of play for each change of state; it now walks the stretches the change can touch, 2.3 s a build where it took 3.0. On a real history of 58,000 events on VictoriaLogs, a first load of the 14 pages on a fresh server takes 12.2 s where it took 18.8, the 38 tools asked again 4.4 s where they took 6.3, and asked two minutes after their last answer 14.7 s where they took 26.1. Nothing to do.
- An answer no longer depends on the order the store hands rows back in. VictoriaLogs returns a page of rows in no order, the server kept that order, and five readers read meaning from the place of rows they had sorted by time alone, so two records on one tenth of a second were read differently on each start of the server: on the demo, the guide steps passed over were 57 on SQLite and 81 to 84 on VictoriaLogs, a dungeon run's party 4 or 0 with its names lost, and two hand-ins or two loots of the same moment swapped places. The server now keeps a character's events in one order (time, then the record's own id, the order the Recorder wrote them in), the same on VictoriaLogs and SQLite, and those readers (guide steps, the step you are on, a run's party, the journal's hand-ins, the loot list) sort by it themselves. 52 answers are now identical over five starts on VictoriaLogs and equal to SQLite's, on the demo and on a real history. Nothing to do.
- Shipper: it keeps the versions of your addon files by itself, with no git. Until 0.13.5 the versions lived in a git repository, so a PC without git kept none, and only its own log said so. Now every PC keeps them from its first run with this shipper, in `<archive_dir>/versions`, written with Python's standard library: each content once under its SHA-256, compressed, whole or as the lines that differ from the one before, and one small file per version with every file's time. Only the 21 file names the readers read are kept, no other file of `WTF`. Every file is written under a temporary name and renamed, so a crash leaves the versions readable, and a damaged content is left out and named, never read as something else. Auctionator's price file is kept once a day, without its `.bak` (it is rewritten whole at every scan and holds 21 days of prices itself). Measured on one PC: 131 versions that took 184 MB as a git repository take 19.6 MB, and new versions add about 1 MB per day played; nothing is deleted. A git archive from before is taken over once, 20 seconds a run, with the same versions, files and times; then git is never called again and `<archive_dir>/wtf` can be deleted except `_polestar-client/`. The run's summary says `file versions kept: N` or why none is kept, the setup report carries it (`versions`, `versions_off`), and the owner's overview flags a person whose PC keeps none. The install pages no longer ask for git. Extraction always reads the game's own files now; the mirror of `WTF` it used to read is gone.
- Shipper: the history your PC's archive holds goes by itself, on your PC and your friends': nobody runs `--backfill` or reads these notes to get it. Five readers can read a file's earlier states from the archive (ForeverDB's talent builds and worn gear, its PvP snapshot, its quest-kill pace, Altoholic's worn items and bags, Altoholic's spells, reputations and stats). Each has a revision, and a PC where a reader is new, or where a release raised its revision, reads the archived versions of that reader's files, with that reader alone: 20 seconds a run until done, nothing your PC already sent. A git that fails or hangs is cut after 10 seconds, is never taken for done, and is tried again a day later, with the count and the error in the log. On the owner's archive: 48 of 131 versions, three runs (21, 22 and 10 seconds), 86 events and 103 KB, from 18 to 29 November: 24 ForeverDB builds and gear sets, 5 PvP snapshots, 54 Altoholic gear sets and bags, 3 Altoholic stats and spells, and 0 quest-kill paces (0.13.5 had sent all 26).
- A sighting of another player keeps its name only when it is one the game allows: a name, or a name and a surname, each 2 to 12 letters. A sentence passed as a name before. The client's placeholder for a unit it hasn't named, Unknown, is no longer stored as a person. Sightings already stored stay as they are. Needs the next shipper release for the PC's side; the server applies it now.
- A fight from the combat log now says what happened in it, not only its totals: damage and casts per spell (melee and wand apart, crits, the opener), damage taken per creature and spell, absorbs, heals and overheal, your lowest health and when, how many creatures were on you at once, each creature (level, max health, seconds to kill, your damage and everyone else's, who landed the kill, the XP its kill paid, its rank), the other players in it by name, your auras' uptime, and your own deaths with the last hit. `play_sql` has `fight_spells`, `fight_damage_sources`, `fight_creatures`, `fight_players`, `fight_auras` and `fight_deaths`. On the owner's two logged sessions: 52 fights, 82 creatures, 80 kills all matched to their kill record. A fight against another player is a fight too (`pvp`), built on made-up logs: no real PvP log has been read yet. The first run after the update reads the combat logs already on the PC again for their fights (not their lines), and each log is kept gzipped in the archive (`combatlog/`, about 1 MB per hour of play). Needs the next shipper release.
- Shipper: the combat log's lines are no longer sent, only what is read from them: your fights, the players you met, your companions, and one line per log and run saying what was read (from when to when, how many lines, Advanced Combat Logging on or off). On the owner's two sessions that is about 90 KB an hour of play instead of 11.5 MB. The combat log's coverage states that reading (`logged`) and no longer counts lines; lines an older shipper stored stay, and still tell the coverage the log was on where nothing newer does. A death the log saw outside any fight (more than 6 s after the last hit, a fall, or killed without hitting back) is now in `fight_deaths`, with no fight.
- Prepared data 24, rebuilt on the next start. The subzone is the last zone record's, never a map's name another record carried, and a zone record that names a building reads its map's zone with the building as the subzone. Positions and distance by hour use the local hour (551 positions dropped before, on one player's data). A flight whose landing was lost counts once, as air time, never as zone time too (1,640.6 s counted twice before). A bag read with counts stands over one of the same time without. `state_by_session` has a `from_t` column, so two stretches of one value in a session are two rows (122 rows repeated in full before). The fight's detail above comes with the same rebuild.
- Two copies of one record on the same time with no revision no longer go to whichever the store handed back last. The copy with more fields filled stands, then the one with the greater content, so the pick depends on the two copies only. After a fresh install sent its history again over stored rows, 4,368 records (a creature's or a quest's name there or not), 26 quests and 1 bind zone changed with the load order, and VictoriaLogs gave a third answer; now the two SQLite load orders and VictoriaLogs build the same tables byte for byte. A fight's share, its two damage rates and its mean target level are worked out in the prepared tables from the fight's own counts, at 2 decimals at most (`own_share` 0.95, was 0.9518), never read as a float a store carried: VictoriaLogs returned 0.9518 as 0.9518000000000001 on 5 of 52 fights. `hp_ratio` has 2 decimals (was 3), and `kill_s` and `t_end` stop at the millisecond.
- One zone at a time: the timeline, the records, the XP readings and the positions take the zone the last zone record named, and an inn's or subzone's name another record carries is the subzone. The owner's current zone had 9,633 s by zone records and 4,823 s online by zone; it now reads 9,722 s online (the rest is flight), one XP-an-hour value (33,443 against 33,752 by zone time, where it read 67,408), and three open-world deaths that read City of Dalaran read Alterac Mountains.
- A stretch nothing recorded reads as a gap again. A level timed by the game's /played with no Polestar split now counts as a missing split, and a whole level whose ding into it was lost still gets its unrecorded time (the owner's levels 32 and 33: Polestar's split missing at 32, 10,358 of 12,260 s unrecorded at 33). A past gap carries no fix: the Recorder's "/psrec on" shows only when the setup report says it is off now.
- The People list and the journal count the people met again: a name the combat log saw nearby in a fight isn't one, and a bare first name an older shipper cut from a name with a realm is that same person. Reading an older shipper's combat log rows as the character's had put them in (353 people became 479, the newest session 8 became 130).
- `seconds_per_kill` asked by an older client or kept finding no longer reads empty: it is retired, and a question gets its new names (0.13.5's figure, ForeverDB's quest objectives, is `quest_kill_pace_s`; kill speed is `kill_speed_fight_s` or `kill_speed_combat_s`). The combat log's fight seconds per kill is `fight_seconds_per_kill`; `kill_speed_s`, `kill_speed_seconds` and `kill_speed_kills` say their new names the same way.
- The advice to turn the combat log on gives three ways: type /combatlog (and /console advancedCombatLogging 1 once for the damage numbers); or, to keep it on by itself, ForeverDB's Live mode if you use ForeverDB, or instead the lightweight addon AutoCombatLogger with Log World Zones and Log Instances set to Yes in /acl (both No by default). One of the two, never both.
- ForeverDB's lost-batch count starts at the first batch the shipper sees. Batches numbered before a new install are no longer counted as lost. A lost state file starts a new count that adds to the old one instead of mixing totals with it (`obs_since`). Needs the next shipper release.
- Coverage has a `foreverdb_armory` entry for ForeverDB's talents and worn gear, apart from `foreverdb` (its kill and drop records). A player with the armory and no kill record read "unavailable" for a ForeverDB that was there. A talents or gear format the shipper can't read is now that entry's gap.
- ForeverDB's honorable kill count goes as `foreverdb_hk`, never `honorable_kills`: it read 0 at a logout where Altoholic's lifetime count read 2, so the one lifetime count is Altoholic's. Older events keep the old name; no reader takes it from ForeverDB's feed. Needs the next shipper release.
- The shipper installs the Recorder 0.4.3.1 (was 0.4.1.1), its SHA-256 from the release's SHA256SUMS. A backfill now rebuilds Altoholic's spells, stats and lockouts too (`DataStore_Spells`, `_Stats`, `_Agenda` were read live and left out of the archive's list). ForeverDB's description says what it gives today: the pace between quest kills (not "how long a kill takes you"), talents and worn gear. Needs the next shipper release.
- Altoholic gives your worn gear and your bags, and Syndicator leaves the suggested addons (a player who has it keeps it read). The shipper now reads Altoholic's `DataStore_Inventory` and `DataStore_Containers` for your own characters (never a guild's tables): on one 11-day archive its worn items equalled Syndicator's in 1,709 of 1,709 slots, enchants too, and its bags in 5,508 of 5,508 item ids with every count equal once the keyring is counted. When DataStore keeps two rows for one character, the newest is read, for every Altoholic module. The gear page and `gear` take the newest worn items of Altoholic, ForeverDB or Syndicator, so gear known from Altoholic or ForeverDB is no longer "estimated" with "Add Syndicator"; where two addons' newest reads differ on a slot, both show. Missing lines for gear and bags name Altoholic. Needs the next shipper release.
- Questie and WoWSims Exporter leave the suggested addons: the start page, the help, the docs, the wizard and the installer's check stop asking for them, and no Missing line or hint names them. Altoholic's completed list covers the quests (Questie's own list stayed at 183 ids on one 11-day archive, 38 of them only Questie's), and ForeverDB's capture covers the talents (its build equalled the exporter's wherever both were at the same level). A player who has them keeps them read. The talent history's hint now names ForeverDB.
- ForeverDB (optional) is one more talent and gear source: the shipper reads its talent capture and its armory snapshot's worn items for your own characters, by their shape, never by its version number, and the history shows its changes next to the Recorder's and WoWSims Exporter's. Where two builds differ, `talent_changes` and the page say so with both. A ForeverDB the shipper can't read changes no answer; coverage says "ForeverDB's talents could not be read: its format changed." Nothing reaches players until the next shipper release.
- Knowledge-base answers keep room for their fixed reference-data note: it used to eat the footnotes' share, so a longer coverage line could cut the answer.

- The time on a guide step has one definition: `step_active_s`, the timeline's active time while Polestar showed the step, a dungeon run left out unless the step is a dungeon guide's. The planner's pace, `guide_steps` and the page's slowest steps read it. The shipper's step timer (`step_s`) is gone: it put a step's time on the step it moved to. `sanity_check` now counts every step passed over (482 on a real store, where it said 93 from the page's last 30).
- A plan keeps the calibration it was made with, and the calibration learns from each review's ratio times that factor. A calibrated plan's ratio is only the error left after its factor, so a player steadily 1.5x slower than the plans drifted back to 1.23 over ten plans; now the factor settles at 1.5. A plan saved without its factor is still reviewed and shown, but not learned from.
- A combat log that is on no longer reads as off. With its lines stored (a shipper up to 0.13.5 sends them without damage, never a fight), `coverage.combatlog` is partial with the count of `lines` and says there's nothing to do in game; it used to say unavailable and ask you to type /combatlog. Lines stored with no character count for none.
- Kill counts say which kills they count. The metric `kills` is now `kill_records`, every kill record (3,513 on the owner's data); a new question asking for `kills` is refused with both names, and a finding kept with `kills` still renders, its number still over kill records. The new `paid_kills` is the kills that paid you XP (2,291), Polestar's own count on a solo level and the same kills the combat log's fights count. Every kill-based rate now divides by `paid_kills`: kill speed's Recorder fallback (`combat_seconds_per_kill` and `kill_speed_combat_s`, 16.8 s became 25.8 s a kill, kept apart from the fights' `kill_speed_fight_s`), `kills_per_combat_hour` (214 became 140) and `deaths_per_100_kills` (0.83 became 1.27). In a group the XP line often isn't matched to its kill, so those read slow there, and the caveats say so.
- XP with no known source is its own number, `unattributed_xp`: the bar's XP less kill, quest and discovery XP. In a group a kill's XP line often isn't matched to its record, so 9.1% of the owner's XP had no source. `quest_xp_share` is now quest XP over all the bar's XP (56.3% on the owner's data, where quest over quest and kill XP read 63.3%), and `kill_xp`'s caveat no longer says an unmatched kill mostly paid nothing.
- Session plans fill their time and price the route at your recent rate. The last step of a plan is now taken partway when it is a questing step (a grind to a level, objectives), its time and XP pro rata, and the plan says it stops partway; a town or travel step is whole or left out, and the time it leaves is `unplanned_s`, never dropped. Before, a long grind step could leave half a two-hour plan unpriced. Every route step's XP is now the recent rate (your last 3 finished levels' XP over their played time, the Next level in tile's), the one the dungeon comparison already used, instead of per-kind averages over your whole history, which ran low as you levelled. Saved plans carry the estimator's version (`estimator`); the calibration learns only from plans this version made, and older plans are still reviewed. Checked on 25 real sessions: median error from -17% to +1%.
- Talent changes come from every source the history holds, none hidden: the Recorder's learned talent spells (to the second, so the required addons alone now show a talent learned), WoWSims Exporter's saves and Altoholic's spellbook, beside Battle.net's last 3 weeks. Each change says its source and when (to the second, or between two saves); each source says what it can and can't show, and one that stopped saving while the others moved on reads "may be out of date" instead of passing for your current build. Which spell is a talent comes from the client's talent tables, for every class. `talent_changes` and the page give the same answer.
- The class meta's "talents aren't on your page" gap offers the fix the coverage names (Battle.net reads a new character within 2 hours; its store didn't answer and comes back on its own), or no move when there is nothing to do, as on a site without a Battle.net client. It no longer asks for a WoWSims Exporter save, which below the level cap it can't give.
- A death before the Recorder's first level mark of the session gets the level Polestar's split dings say, not the level of the next mark: `deaths`, `by_level` and `sanity_check` agree on it.
- Time in a zone at a level no longer doubles when a ding is missing: a level with no ding (the Recorder off at it, no split) ends at the first record of the next level, so `zone_level_s` adds up to `zone_s` again. On a real store level 32 read 129,959 s against 9,756 s online; it now reads 9,183 s.
- One history of your character's state for your AI: talents, spells, gear, skills, recipes, bags, reputation, stats, money, zone, hearthstone, level, group and PvP rank, each value with when it was held and which addon saw it. `play_sql` has the tables `state`, `state_changes`, `state_now`, `state_one`, `state_sources` and `state_by_session`. Polestar and its Recorder alone fill it; `state_sources` says which optional addon sent nothing, and flags one that stopped saving while the others moved on (WoWSims Exporter below the level cap saves only when you export).
- The XP of a reading across a ding goes on both levels: the rest of the old bar on the old level, the new bar's XP on the new one. Before, the whole delta landed on the new level: on a real store level 24 read 25% under its bar and level 25 26% over; every level now reads its bar. `xp_gained` and `xp_per_active_hour` by level move; the total does not.
- Two open spans close where the data proves them over. A flight whose landing record was lost ends at the next kill, loot, quest, death or the first position the Recorder writes (it writes none in the air) instead of running on. On a real store `taxi_s` goes from 16,414 s to 9,334 s: the 48 landed flights' 7,694 s, and 1,641 s for the 8 take-offs whose landing was lost, each counted to the first record on the ground, and `revive_s` is the online time between a death and its revive, not the wall clock across a logout (one death read 358,032 s; the store's total from 361,397 s to 3,603 s, equal to `dead_s`).
- "How you play" says when the analysis is out of date: once the character has played past `ANALYSIS_STALE_PLAYED_HOURS` since it was made, the page marks it with the date, the play since, the level then and now, and how to refresh it, provider or not. With the Recorder off since, it says the play can't be counted. `play_analysis` and `whats_new` carry the same facts as `age` (`made_at`, `played_since`, `refresh_after`, `out_of_date`, `unknown_why`).
- The start page ticks ForeverDB once its own records arrive (kill and drop counts, quest spots, quest-kill pace, or the PvP rank it saved itself). It never ticked: the feed alone would have ticked for anyone whose Syndicator or Altoholic saved a PvP rank. The tick, the Missing lines and coverage now read what arrived through one function (`missing.signals_of`).
- Answers carry `coverage.foreverdb`: unavailable until ForeverDB's own records arrive, partial when its outbox lost batches before a save (one machine: 1,203 of 3,646), with the setting to untick. The shipper now sends each outbox's running totals of batches numbered and read (`obs_box`, `obs_numbered`, `obs_read`), the same on every part of a run, so a run sent in several parts or a line stored twice counts once; this needs the next shipper release. Records from an older shipper read `unknown` with `loss: unknown`: they arrived and are read, and nobody counted the batches lost. Own drop rates were not biased by the lost batches: kills and drops come from the same batches.

- Kill speed from the combat log: with combat logging on (or ForeverDB's Live mode), the shipper sums your own fights on your PC and sends one `wow-fight` event per fight: when, how long, your damage and your pet's, damage taken, which creatures died and their levels (`target_level`, to compare on the same mob levels). The combat log is optional and needs no addon (`/combatlog`, and `/console advancedCombatLogging 1` once for the damage); without the damage numbers the fights go without them and the shipper's log says so. Every answer's `coverage` has a `combatlog` entry: unavailable without any fight, partial with the stretches it missed (kills outside every fight, fights without damage), with the step that fixes it. `play_sql` has `fights` and `kill_speed` tables, `query_metric` has `dps`, `dps_fight`, `seconds_per_kill`, `damage` and kill speed in two names that never mix: `kill_speed_fight_s` (the fights' seconds per kill, where a session has fights) and `kill_speed_combat_s` (the Recorder's combat seconds per paid kill elsewhere, which understates a damage change), each row saying its `kill_speed_basis`. Another player's damage, name or id never leaves your PC. The combat log is now read 4 MB at a time, never whole.
- Fights reach your character. Forever's combat log writes a player as First-Surname-Realm-Region; the shipper cut that at the first hyphen and filed the combat log's rows under your first name alone, so the fights above read 0 and coverage said the combat log was off. The shipper now takes your character from your folder names and other players' names from your realm; a name it can't tell from its realm is not sent. Rows an older shipper stored under the first name count as the one character with that first name: it no longer shows as another character or as the newest one. The shipper part needs the next release.
- 0.13.5's "kill speed" from ForeverDB is renamed quest-kill pace (`quest_kill_pace` table, `quest_kill_pace_s` metric): it times quest objectives, finding the next mob and drinking included, so it is for planning quest time, not a kill speed. Samples at the addon's 2-minute cap are left out of the median and counted (`quest_kill_capped`). Saves 0.13.5 sent are read as before.
- A state seen again keeps its first sighting: Altoholic's modules, the PvP rank and ForeverDB's quest-kill pace were read by their newest copy, so a PvP rank that went back to an earlier value erased when it was first held (a real history's 9 rank observations read as 5).
- A dungeon's drop upgrades of unknown chance are no longer the reason its verdict gives when it has a known one: a hand-in, a drop with a known chance, then a quest waiting on other wings come first. Scarlet Monastery: Armory on the demo reads "part of a multi-wing quest" again, not "only if a group is going" for a trash mace nobody knows the drop chance of.
- `query_metric` and `play_sql` carry the same `coverage` as every other answer on the character. They used to work out their own from the analysis' rows, without the shipper's setup report and with Recorder gaps of their own, so the same character could read complete there and partial everywhere else.
- `gear` and `professions` read the gear page's inputs, so an item has one gain wherever it shows. The MCP had a builder of its own that read Battle.net's worn stats from a store with no equipment read: a worn random-suffix item fell back to its likely suffix there (a belt at +8.2 in `gear`, 5.7 in the options) and kept its real stats on the page. `gear` and the page now say whether Battle.net's worn stats stood behind the scores (`worn_stats`: complete, partial, unavailable, or unknown when the read came back empty).
- A drop with no drop rate (none known, or under 5 kills) still counts as "hard" for finding the easiest source, but that is an assumption, and the answer now says so: its source and the upgrade carry `effort_basis: "drop rate unknown (N kills counted)"`. Such a drop no longer shows in "Besides following Polestar" (Robes of the Lich at 3 kills, for one).
- `deaths` gives each recent death the level `by_level` counts it at (the semantic layer's), no longer null for the Recorder's death records, which carry no level.
- A drop rate counted over fewer than 5 kills is unknown everywhere, not only on the Dungeons panel: `gear`, `next_moves` and the gear options no longer say "100% over 1 kills", rate it "easy" or count "100% per clear" trips for it. The line says how many kills were counted. One rule (`wowstats/rates.py` `drop_rate`), applied where ForeverDB.net's rates and your own come in.
- `dungeons` compares a trip with one rate, named for what it measures: "N× your recent XP rate", your XP per played hour over your last 3 finished levels (questing, travel, dungeons and idle time all in it), the "Next level in" tile's pace. Before you finish a level it is the planner's questing rate, and the line says so. In the answer, `questing_xp_per_hour`, `vs_questing` and `questing_s` are now `pace_xp_per_hour`, `vs_pace` and `pace_s`, with `pace_from` (`last_3_levels` or `planner`); the top level is the same rate as every entry's, no longer the planner's beside it.
- New MCP tool `price_options`: your AI prices options for the next N hours (the route, a dungeon whole or leg by leg, say the pickups tonight and the run tomorrow, or anything else for the minutes it names) and gets hours and XP per part, each number with where it comes from, plus what the route would have paid over the same time. What it can't price comes back as "can't price" with the reason. It stores nothing, so asking twice leaves your plan alone.

## 0.13.5 (2026-11-28)

- Talent rules now come from the game's tables, not a hard-coded 5 a row: `wowstats/talentgen.py` has `legal_space` (points a level earns, what each talent needs: row gate, arrow, max rank) and an `effects` table of what each rank does (98% of rank texts parse, the rest are flagged, never guessed). The client's gate is 5 points per row (Vampiric Embrace needs 15 spent in Shadow, so it is the 16th point) and 51 points from level 10 to 60. `class_guide` now labels the KB's talent path "reference: guide consensus" (`reference_talents`), not "next talent points".
- Fixes 0.13.4's shipper auto-update, which answered HTTP 500 for every shipper: the image didn't carry `foreverdb_send.py`. The wheel now takes the whole `shipper/` folder, a test keeps it equal to what the endpoint serves, and a missing file answers 503 naming it.
- Kill speed: the shipper sends the ForeverDB addon's seconds per kill, per band of five levels, and `play_sql` has a `kill_speed` table and `query_metric` a `seconds_per_kill` metric, so your AI can compare kills before and after a talent change (`talent_changes` has the date). `--backfill` rebuilds the series from the archived copies of the addon's file. Optional addon; no names or other players' data.

## 0.13.4 (2026-11-28)

- A dungeon drop's rate keeps the kills ForeverDB.net counted it over, so one lucky sighting (the Obsidian Sentinel's wand, 1 kill) is no longer "100% a clear". When ForeverDB.net's rate and yours both exist, the one counted over more kills stands, and the row says whose it is.
- Your own ForeverDB records count: a dungeon item's drop rate from your kills sits beside ForeverDB.net's, labelled "your kills" (under 5 kills it is no rate), and a prerequisite quest whose place the data lacks says where its objective is from your quest map ("the objective is near Badlands 49.6, 66.2"). The shipper sends the kill, looted-corpse and drop counts and the quest spots (optional addon; no names or other players' data); update it from your start page.
- KB refresh run: goes red only for a change it refused or never landed. A kind it landed whose upstream moved again during the run gets an issue saying the next daily run lands it, and the run stays green.
- The shipper can send your ForeverDB addon data to foreverdb.net by itself, as the site's "Send my latest data" page does (anonymous, only what changed, no Mac uploader needed). Off until you set `foreverdb_send = true` in the shipper's config; a file with the value of your foreverdb.net `fdb_s` cookie makes it upload as you (profile credit, Helper data too) until an official Mac uploader exists; `foreverdb_send.py --dry-run` shows what would go. [Details](docs/shipper.md#sending-to-foreverdbnet)
- **View in 3D** turns the character about its own body: a long weapon no longer pulls the turn axis aside. Zoom with the mouse wheel or a two-finger pinch.
- Dungeons are optional. The Overview's dungeon card starts "If you like dungeons:", sits after upgrades, professions and riding, and its trip counts an assumed 20 minutes to find a group (the text says so).
- "N× your questing" compares a dungeon trip with your measured XP an hour, the same number as the "Next level in" tile.
- Upgrades you can buy rank by points per gold. One that would push riding further away goes after the cheaper ones and says what it does to riding.
- A drop rate counted over fewer than 5 kills is unknown, so one lucky kill no longer makes a dungeon "100% a clear". The line reads "at least one of N drop upgrades drops: X%".
- The Rested tile says "unknown" (since which level) when the Recorder has not read your XP bar, shows the planner's estimate labelled as one, and no longer tells you to log out in an inn when you are resting in one.
- The news card shows only what concerns the open character, and an item a later one supersedes is dropped: "Loot restored to the Obsidian Sentinel" replaces the "loot removed" card.
- A dungeon's quest rewards skip items made for another class and mark ones for another spec of yours.
- A quest with no known required level no longer shows as "1 above you" from its own level. The Overview's upgrades list leaves out drops from dungeons you have outgrown.

## 0.13.3 (2026-11-28)

### Knowledge base

- Knowledge base refresh (#369 watch): ForeverDB.net data; data rebuilt: forever-reference, foreverdb-sources, foreverdb-weights.

## 0.13.2 (2026-11-28)

- Battle.net sharing with your AI starts off for new accounts on shared installs. Existing accounts keep the setting they had.
- Whether the faster XP forecast held up now compares only dungeons whose priority stayed the same from one plan to the next. Pairs whose verdict changed in between counted too.
- A dungeon's open-quest XP (`quest_xp_open`) is unknown when the knowledge base has no XP rule for a quest's level. It used to read 0.
- Dungeon pickups and hand-ins check who your character can talk to. For Tabetha’s Task, Nibbet’s route from Stormwind now names Jennea Cannon on the quest card.
- A saved session plan tracks the other dungeons that fit, even if you skip the first pick. The private dashboard and MCP compare whole-trip time and XP with what you actually played. Once two eligible dungeons have recorded runs at the same level, you can see whether the faster XP forecast held up.
- A new SQLite Compose profile keeps the UI and MCP online during publication on a 4 GiB host. Two 2-CPU guests published nine characters in 4m37s and 5m07s while answering a cold MCP call and accepting an upload. The profile turns off 3D and item downloads. [Setup and measurements](docs/self-host/sizing.md)
- The hosted demo shows item, spell and talent icons taken from the game client, like its 3D art: every item's icon, so any page has its pictures. Building the demo no longer calls Wowhead. A missing icon fails the build and names the icon. Player dashboards still fetch theirs from Wowhead.
- `demo3d.py build-icons` extracts the demo's icons from the local client. It needs the new `demo-art` group (Pillow).

## 0.13.1 (2026-11-27)

- Leave **View in 3D** open and the character occasionally swings, fires a ranged weapon or casts a spell. The shipper supplies the spell visuals from the game client. A recorded pet or demon stands beside its owner.
- The nine demo characters span levels 10 to 60. Each has a played-time history, dated outfits and talent picks. The gear and talent grids show the game icons again. Hesta rides a Warhorse at 53. Brakka rides a Swift Timber Wolf at 60 and carries an Arcanite Reaper.
- Back in time respects the level an item becomes wearable when reconstructing gear before the first saved outfit.
- Choose **On mount** to ride a learned mount. The mount walks or runs on its own. Choose **On foot** to dismount. The viewer fits the rider, mount and gear to the space you have.
- Overview, dungeon details and MCP now use the same trip verdict and XP rate. The Armory keeps cross-wing quest rewards out of its drop chance. An unknown drop rate stays unknown.
- The class build comparison shows where your points differ and what a reset costs. The full dashboard includes the scope, confidence and source of each reference in the detailed class advice.

## 0.13.0 (2026-11-26)

The Climb shows your played time beside Polestar’s planned time on all three dashboards. Craft cards break out recipe requirements, materials and auction prices. The dashboard and MCP also show which client build and data sources those recommendations use.

### Fixed

- The dashboards retry the item catalog once after a dropped connection. Equipped items such as shirts and tabards can then show their names without a page reload.
- The timeline keeps the level you picked in Back in time when new timeline data arrives or you change an event filter.
- The Climb uses Polestar 0.4.3.1 for all 90 race and class routes. Tailoring now starts Black Mageweave Headband at 200. A tailor with an Expert cap of 225 only needs Artisan when planning past 225.
- The rogue guide now cites a November 26 Blackrock Spire kill. On Gizrul the Slavener, the same rogue’s normal Sinister Strikes averaged 31% more damage with Expose Armor active.
- The daily KB watch run failed every day since 2026-11-23: it minted the App's token once per job, and by the time it pushed or wrote the issues, after an hour or more of gates, the token had expired (an installation token lasts an hour). The rebase and its gates now run before the token is minted, and each step that writes gets a fresh one. The jobs' time limits follow the gates' real length too: the suite takes about 50 minutes in one job, and the 75-minute limit cancelled the 2026-11-26 run during its gates.
- The Climb shows Polestar's planned time beside the recorded time on the owner, friends and public dashboards. The friends export uses the owner's saved gear settings. A late level record rebuilds the published chart even when the newest event hasn't changed.
- Switching characters drops late replies for the one you left. The friends dashboard shows the published spec, gear estimates and requirement status. Both static dashboards respect the 3D setting for current and historical equipment.
- Next Moves checks how the character can get an item. A hard drop needs an easier alternative to make the list. An auction purchase carries its price and scan date. Gear checks faction, race, class, quest and equip-skill requirements even for an item already in the bank.
- Craft cards separate the recipe, skill-ups, missing materials and the finished item's auction price. Black Slippers uses 150 for the observed trainer requirement and 140 for the pattern. The profession tool and gear cards use recorded trainer offers and pattern sources. An unverified learning rank or expired auction quote stays visible as a blocker.
- Plans count dungeon rewards when the session reaches them, stop leveling forecasts at 60 and keep the gear ranking for the chosen spec. Riding savings include unpaid earlier training. Class mount quests and an unread purse each get their own answer.
- Auctionator trends, dungeon loot and planner valuations use one auction house. The MCP `prices` tool also takes an explicit ruleset and faction. Saved gear findings flag a change of PvP setting, stat weights or source data for revalidation.
- Bags and bank keep separate observation dates. Combat records follow character changes and log rotation. An appearance failure for one character allows the next character's refresh to run, and a missing portrait layer can be picked up on a later build.
- Gear, recipes, zones and spells now identify client build 71139. Don Julio's Band and Don Rodrigo's Band share a unique-equipped limit. The gear scorer checks the pair. The route exporter reads both Polestar race-pack layouts and its v0.4.3 deferred guides. The dungeon checklist accounts for the Agamaggan quest moving outdoors, and the reset rule cites Blizzard's November 20 update. Forum evidence distinguishes a player's report from a staff reply.
- A two-point difference between profession readings keeps a trained Expert cap. Gear still shows which specs suit faction- or profession-gated items, while checking those requirements for a particular character.
- The knowledge base includes Blizzard's November 23 and 25 hotfixes. News for a character with an unknown role includes changes affecting tanks and healers.
- The scheduled reference refresh reports test progress and identifies timed-out tests in the job log.
- All three dashboard footers show the app version and bundled data sources. MCP exposes the same versions and dates through `data_status` and `character_summary`. Run `wow-stats data-status` for the same JSON locally.

### Upgrading

Compose passes the owner's `WEIGHTS` to the publisher and reads saved gear settings from the existing read-only UI state volume. For a separately configured publisher, set `PUBLISH_GEAR_SETTINGS_DIR` to the directory containing the owner's `gear-modes.json`.

## 0.12.0 (2026-11-25)

What this release changes, in short. Advice says what it really takes: a quest reward rates its effort on the route, the chain and the foe instead of calling everything easy, and a craft says whether you hold the pattern, what the mats cost against your bags, bank and the auction house, and when buying beats crafting. A new `professions` tool prices a skill-up from your skill to a target, and `inventory` counts what your bags and bank hold. Forever's new zones and dungeons read their real names (The Drowned City, Riverglades), and the bundled data follows ForeverDB, forever-db and Polestar every day. The MCP serves six skills and hands back a task for a character's first, slow analysis call. Every change follows.

### Added

- MCP tasks (the MCP Tasks extension, `io.modelcontextprotocol/tasks`): the first `analysis_brief`, `play_sql`, `query_metric` or `propose_finding` for a character builds its analysis database: a few seconds (about 3 s on a real character). A client with tasks now gets a task back for that call and polls it (every second, answer kept 15 minutes, only its maker reads it, `tasks/cancel` stops it); later calls on the same character answer inline. Clients without tasks see no change. Nothing a task runs calls a model on the server, so the AI budget stays where it was. Tasks live in memory: a restart drops them, and the client calls the tool again. New dependency: `fastmcp-tasks` 4.2.0, the same release as `fastmcp` (it brings Docket and its in-process Redis stand-in). The `wow-analyse-play` skill says what to expect.
- MCP skills (the MCP Skills extension, `io.modelcontextprotocol/skills`): six short how-tos the model loads only when a question matches: `wow-plan-session`, `wow-gear`, `wow-professions`, `wow-dungeons`, `wow-gold` and `wow-analyse-play`. Each one points at the tools and named views that answer it, so the model stops reaching for the web or raw `play_sql` first (a claude.ai session asked what levelling Tailoring costs did both). claude.ai and Claude Code read them from the server; clients without skills work as before and see them as `skill://` resources. A claude.ai connector added before this may need one reconnect. FastMCP 4.2.0, already pinned, serves them from `wowstats/mcp/skills/`.
- Item counts for the bags and the bank. The shipper sends `bags_n` and `bank_n` next to the ID lists on `wow-bags`: each item with its count, stacks summed. Servers before this keep reading the ID lists. Your first run after the update sends one new bags event, even if nothing moved.
- MCP tool `inventory`: "how many Linen Cloth do I have", "what's in my bank". Per item the count in the bags, in the bank and the total, and when each was read. The bank is Syndicator's copy from the last time you opened it, so past 3 days the answer says how old it is. With an older shipper you get the item IDs and a line on how to get counts.
- Analysis table `inventory` (prep 17) and the semantic model of the same name (`held_count`, `held_in_bank`): what the character holds now, one row per item. No `per_item` view on top: the table already is one row per item.
- `professions`, a new MCP tool for "how much to get Tailoring from 121 to 190". It walks Polestar's profession guide from your skill to the target: each craft with the expected count at its colours (Stylish Red Shirt, ~7 crafts for 121 to 125), the bolts to make first, the recipes and the trainer rank to buy on the way, the mats less what your bags and bank hold, priced at the vendor's price or your house's newest auction price (with its age), and the total against your gold and the next riding training. It also lists the patterns you hold, the trainers per rank and the crafted gear the skill opens, craft or buy. A claude.ai session asked this question with the old tools and fell back to a web guide; this one answers from our own data. One more MCP check question asks it (`tailoring_cost`).
- `data/craft-reference.json` (`tools/craft_reference/export.py`): Polestar's 12 profession guides, step by step, and Forever's client tables for 2,484 recipes (colours, reagents, the item made), 2,008 recipe items (the recipe each teaches) and which crafted items bind when picked up. The Polestar bump remakes it with the other exports.

### Fixed

- Auction house scans priced nothing for a character whose records name the realm the client's way: Forever's client says `CAMWOW EU5 Realm 3 PvE`, Auctionator keys its scans `PvE`, and the gear advice, the analysis' `ah_prices` and the shared scans all compared the two as text. `prices` listed the scans while `gear` said "Scan the auction house" and `ah_prices` stayed empty. A realm name and an Auctionator key now match on the ruleset (`ahsource.ruleset_key`), so a scan from 2 days ago shows as one, and a friend who never scans gets the shared scans of their ruleset and side again.
- The gear page put quests from Forever's newest content under "Quests in an unknown zone" (Saving Sunnyglade, The Saltseer Captain). forever-db came from Polestar's addon release (v0.4.2.2 carries 2026.11.1, which predates those quests), its client build predates The Drowned City, and the zone table kept only the areas a quest named. forever-db now comes from its own releases (2026.11.2, pinned in `tools/forever-db-tag`, `--latest` moves it) and the client tables are read whole at the newest build the knowledge base knows: every area and every map, both versions recorded in the file. A quest forever-db can't place takes its one dungeon, else the zone ForeverDB.net puts its giver in: Saving Sunnyglade reads Riverglades, The Saltseer Captain The Drowned City (a new rule: a quest that kills a dungeon's boss is that dungeon's). Gear quests with no zone went from 152 to 21. The Dungeons panel lists one dungeon per instance map and reads Forever's new ones from the client (The Drowned City 35-42, Krol'dok Stronghold, Alcaz Prison, Blackmaw Hold, The Shaper's Terrace), with Polestar's way in or the knowledge base's; The Drowned City now shows its real loot. The refresh job reruns the zones with each new client build, and a test fails when a quest, a quest giver or a dungeon in the bundled data has no zone name.
- The gear advice called every quest reward easy, whatever the quest asked. A level-37 Alliance character got Master Hunter's Wand (Big Game Hunter: King Bangalash, a level-43 elite, 13 quests into Hemet Nesingwary's chain) and Philanthropist's Ring (Greater Friend of the Library: 24 library books first) as easy errands. Each quest source now says what it takes and rates its effort on it: where your Polestar route hands it in ("on your route: hand-in at about level 39, step 61, a step the guide keeps for a group"), the chain before it ("9 of 13 done, 2 in your log; next: Panther Mastery, part 3 of 4"), the foe with its level and rank, the dungeon, the items to bring. A quest the route does within 3 levels stays easy (the guide does the chain and the elite at its own pace); off the route, an elite over your level or 5 quests still to do is hard. The page, `gear` and `gear` with `options` all show the line.
- A drop from a creature nobody places read "drop: NPC 268423 in None" and counted as hard. A creature with no level and no zone in the data now says "not placed yet" (Ogre Magi's Mantle: Zalfan Moonshadow) and is a long shot: there's nothing to go and kill. A creature with a name gets its levels and rank, and "no drop rate known" when nobody measured one (Robe of the Magi: Firemane Scout, level 41-42).
- An off hand that needs a main hand you don't have yet was rated by the off hand alone. Below 60 the setup now takes the harder of the two efforts.
- A craft in the gear advice said "find and learn its recipe (you don't know it)" and "materials are never checked", whatever you held. It now says the whole thing in one line: whether you know the recipe, hold its pattern (bags or bank) or where to get one (vendor, trainer, the auction house price), the skill-ups on Polestar's route, the gold for the mats and the skill-ups against your gold and riding, and for an item that doesn't bind when picked up its auction house price, so you can buy it instead. Holding the pattern of a sibling item says so: Pattern: Filigreed Silky Circlet doesn't teach the Shadow circlet, and the two read alike. Effort follows: a held or known recipe with the gold for it is easy, a recipe nobody says where to get is hard. Same line on the gear page, in the plan and in the MCP's `gear` and `options`.
- The KB refresh job left its own PRs and issues stale: a watch PR that went CONFLICTING after its run gave up waited for a person (#249), and issues whose PR had merged stayed open a day or more (#212, #171), because only the next run of the same mode ever looked again. Every run now starts with `tools/kb/reconcile.py`, whatever its mode: open bot PRs are rebased, the watch PR is made again on main with the kinds its branch carries, and every `kb-watch` issue whose condition holds on main is closed with the reason.
- Volunteer's Lucky Seal and Enriched Seal never showed up in the gear advice for an Alliance character, even with **PvP rewards** ticked: ForeverDB gives their quartermaster (Bryanna Embreeze, Theramore Expeditionary Force) the Horde's side. A reputation's side now comes from the client's Faction table and its quartermaster sells to that side only. With PvP rewards on, 43 Theramore items reach the Alliance and 54 Alliance items (Theramore, League of Arathor) leave the Horde's advice; 12 Horde items (Defilers, Darkspear Raiders) leave the Alliance's. Ratchet's and Booty Bay's 10 items, neutral, now reach the Alliance too, PvP or not. Battleground reputation gear stays a PvP reward: off unless you tick the toggle or pick the PvP weights.
- Gear called a healer trinket (Lookie's Spyglass) "BiS" on a level 37 Shadow priest, and the empty trinket slot read "empty → 100%" and "BiS, and within reach" for a 0.7-point item. ForeverDB's formula counts on-use and procs as zero, so every levelling trinket scores 0 to 1 point and the top of almost nothing read as the best. A slot whose best item is worth under 1% of the worn gear (`gear.NEGLIGIBLE_SHARE`) now shows no badge, no percents, no BiS and no pick: one line, "No trinket matters much at your level: +0.7 points at best.", the same on the doll, By slot, the comparison, the Overview, the plan and /zogzog/; its items say "+0.7 points, no trinket matters much at your level". The MCP `gear` answer marks such a slot `negligible: true` with `negligible_why`, and its items `negligible: true`; the points stay. The public doll shows no badge there.

### Changed

- The KB refresh no longer refuses data that only moves a golden character's dungeon pick. ForeverDB.net's 25 November data moved the bare test character's pick from Maraudon: Orange to Uldaman, and the behaviour check refused it as lost behaviour. A swapped dungeon pick is now taken like a moved upgrade, as long as the dungeon it left is still in that character's dungeon list (a new `dungeons` part of `tests/slices/golden.json`). A dungeon that leaves the list, so leaves the data, still stops the refresh.
- The big bundled data files (`route-reference`, `forever-reference`, `gear-reference`, `craft-reference`, `game-items` and the dungeon quests) are now written one key per line (indent 1, like the dungeon wings) instead of one long line, so git can merge two PRs that change different parts of a file. Same data, same key order: the exporters at the current pins rebuild them byte for byte. On disk they grow from 7.3 MB to 10.8 MB; gzipped (the image layers, git's packs) about 6% more, and they load as fast.
- The derived test fixtures are no longer committed. The planner's inputs for the synthetic priest and hunter and the priest's gear answer are the product's own code run on the generated events, so every planner, gear or data change rewrote them (20 to 44 times each in five days) and they conflicted on every PR. The first test that needs them now builds them (`tests/derived.py`, about 20 s) into a cache keyed by a hash of what they're made from, and later runs reuse it; with xdist one worker builds and the others wait. The layer pages' snapshot stays committed as plain JSON (`tests/data/layer-pages-demo.json`, one key per line) and leaves out the gear advice and the plan's picks, which have their own tests. `tools/fixtures/generate.py --check` takes 2 s instead of 20.
- The bundled data now follows its sources every day and shows its age. ForeverDB.net's data was held to one update a week, so the 25 November run took nothing while ForeverDB had published new data that morning; it is now taken whenever a file we read changed. forever-db, Polestar's quest database, now moves on its own: the watch takes each new `data-v*` release, checks it (checksums, licence and notice) and reruns everything that reads it, so the knowledge base and the dungeon wings no longer wait for a Polestar release either. The route times stay on Polestar's own copy. Every day the refresh job also rebuilds every static data file built from an outside source (one list, `tools/kb/rebuild.py`: the route, gear, forever, class, trainer and knowledge-base references, the dungeon quests and wings, the WoWSims talent table, ForeverDB's item sources and weights), opens one PR only when a byte changed, and the merge releases a patch version the same day. `/api/config` and the MCP's `character_summary` now carry `data_versions`: ForeverDB.net's data version, the forever-db release, the Polestar tag and the client build of each set of client tables.
- The MCP check measures the skills: `make eval-mcp EVAL_ARGS="--skills"` runs each question without and with the server's six skills, on the same tools plus Claude Code's `Skill` and web tools, and reports per question the skill loaded, the tools called, any web search and any `play_sql` where a typed tool answers. Claude Code loads skills from an MCP server only in an interactive session, never in `claude -p`, so the check fetches the skills over MCP and installs them as project skills: it measures their text, not their delivery.
- `list_metrics` without a filter no longer repeats `query_metric`'s argument grammar (500 characters): the index sat at 31,974 of its 32,000. The grammar stays in `query_metric`'s input schema, in every filtered `list_metrics` answer and in the `wow-analyse-play` skill.
- The MCP check's CI tier starts its fixture servers once per run instead of once per test worker plus a second set for the probes, and runs the scenarios side by side: `test_probes_hold_the_answers` had hit pytest's 300 s limit on CI (its setup took 188 s). On CI the file's longest test takes 132 s, where the probes test alone took 107 s on top of its own setup.

## 0.11.2 (2026-11-25)

What 0.11.2 changes over 0.11.1, in short. One kept analysis finding with a percent on a column of no declared unit took down every answer of its character: the overview, the dungeons, the plan and the shared analysis all failed on each rebuild. 0.11.1 promised such a finding fades at the nightly recheck; it now does, and the rest of the character's findings read as before.

### Fixed

- Reading a character's kept analysis raised `UnitError: {:pct} on a value in no declared unit` when one kept finding wrote `{col:pct}` and declared a constant: the check that compares constants with the placeholders rendered the percent without its column's unit, and the strict renderer of 0.11.1 refused it. Every answer that reads the analysis failed for that character (in the lab: one character's overview, dungeons and plan answers, and the share endpoint closed the connection). The same check made `propose_finding` fail on any finding with a percent and a constant. The number checks now compare values without the unit refusal, which stays with the unit check. On read, each kept finding goes through one rendering of its text (`verify.render_kept`, the nightly recheck uses it too); a finding it refuses, for a missing unit or any other render error, is marked to revalidate (`unrendered`, its reason first) and fades at the nightly recheck, as 0.11.1 said. One finding's error never reaches the character's other findings.

## 0.11.1 (2026-11-25)

What 0.11.1 changes over 0.11.0, in short. Gear stops proposing content Forever hasn't opened: raids, world bosses, Dungeon Set 2 and world events count only when the meta says they're open (Onyxia's Lair, Barrow Deeps and Hyjal Summit reopen on 9 Dec 2026), and PvP gear only with the new toggle. Each slot shows its BiS next to your realistic pick, with the auction house price against your gold. Dungeon forecasts stop counting legs nobody saw as 0 s (City of Dalaran: 32m02s, 1h07 or 2h32 depending on your quests, not 32m02s every time). Percents follow their declared unit, so a 1.5% upgrade no longer reads as 150%, and the published quick start always hands out the real image digest. The Forever Leveling BiS export now says what the addon does with your weights. Every change follows.

### Fixed

- A kept analysis finding said "Lorekeeper's Ring adds 150% to the worn gear score." for an upgrade worth 1.5% of the gear. `{col:pct}` now writes each value by the unit its column declares: a percent as it is (1.5 is 1.5%), a share or a ratio times 100 (0.015 is 1.5%). The old renderer guessed from the size (anything up to 1.5 was a share), so the unit checks the judge got in 0.8.0 never reached the text. A column with no declared unit is refused, when the finding is proposed, at the nightly recheck (it fades) and in the nudges that cite it. Kept findings keep the units they were judged with (`units`). Found by an external review.
- The published quick start and "Try it at home" said `...@sha256:<digest from the release notes>` after 0.11.0's release. The site build read the release without a token and fell back to that placeholder when GitHub refused. A published build now reads the image line of its own version's release with the workflow's token, or fails. The push run of a release commit is no longer published before its release exists (release.yml publishes the site once it does), and every deploy reads the live quick start back and fails unless it hands out the release's `@sha256` digest (`tools/check_live_quickstart.py`). The README's Quick start links to the published page: GitHub shows that Markdown with the image value unfilled. Found by an external review.
- The docs no longer say the analysis "doesn't keep wrong numbers": they say what the judge checks (the numbers are the query's, written by the server, a percent by its unit) and what it doesn't (whether the query measures the right thing).
- A dungeon's forecast no longer counts a leg you weren't seen walking as 0 s. A run logged at
  the door saw its time inside and nothing else, and the estimate took those zeros over the
  route's pickups, travel and hand-ins while still adding the route's quest XP: City of Dalaran
  seen inside only gave 32m02s whether the quests around it took 0, 35 or 120 minutes (an outside
  review, the third time this came back). Each leg (pickups, walk there, walk back, hand-ins) is
  now seen or not on every trip: `dungeon_trips` has NULL for a leg it didn't see (no pickup step;
  no hand-in after the run; a quest of the trip handed in after its end), the semantic layer and the
  planner's trip facts keep it, and the estimate takes each leg from your runs that saw it, else Polestar's rules at your pace,
  else your other trips that saw it. The rules run on your quests now: a quest in your log needs no
  pickup, a done one no pickup, hand-in or XP, and a leg the route has no stop for costs nothing
  even when an old trip measured one. The same run now reads 32m02s, 1h07 or 2h32. A leg nothing
  can time leaves the trip's time and its "×" unknown (`gain.trip.unknown_legs`) instead of a
  quest's XP paid in no time. Your pace compares only the legs a trip saw, the panel's "XP a trip"
  rate fills a trip's unseen legs from the rules' replay of it, and `again_*` on the panel's trip
  are the shared estimate's. Findings show "to revalidate" once (`PREP_VERSION` 16).
- Gear advice no longer proposes endgame Forever hasn't opened, and "not known to be closed"
  no longer counts as open. Raids, world bosses, the Dungeon Set 2 chain (Helm of Heroism and
  the rest of Lord Valthalak's chain) and world events (Gurubashi Arena, the Ahn'Qiraj war
  effort) count only when the meta's new endgame section (`data/kb/endgame.json`) says they're
  open or their announced day has come, or when ForeverDB.net saw the source in Forever. What is
  endgame comes from the data (raid areas and their quests, level-63 bosses outside instances),
  so a raid nobody listed is shut too. Onyxia's Lair, Barrow Deeps and Hyjal Summit reopen on
  their own on 9 Dec 2026. 438 items lose every source today (255 before); a level-36 character
  sees no change, a level 46 loses 3 Classic world-drop long shots, a level-60 priest's best
  head and feet were Dungeon Set 2 pieces. The level-60 five-mans and every levelling dungeon
  and quest still count. The weekly meta pass now keeps the section from the news
  (`endgame` in its answer, a day only when the item states it), the lifecycle folds it in and
  the gates check it like any KB file. The KB rules `content.raids_not_open` and
  `content.events_not_open` are gone.

- The Forever Leveling BiS export says what the addon does with it. Imported for a level-36
  Shadow priest, its Best in slot showed five "of Shadow Wrath" BoE greens, an epic BoE staff
  and a 1.3% dungeon drop. The string was right (every key one the addon reads, "+X%" lines at
  its per-1% scale, now tested against its import vocabulary); the addon ranks on score alone,
  scores each random-suffix green with its best suffix, and has no field in its string for
  drop chance or effort. The notes under the buttons, the MCP `gear` export and the gear docs
  now say so, and how to get closer to this page's picks (untick BoE in its filters).

### Added

- **BiS, and your pick**, per slot (owner request): the gear page's By slot view and the item
  comparison show the slot's BiS (the most points at your level, whatever it takes) under the
  pick, with why the pick wins in numbers ("14% behind BiS: easy where BiS is a long shot (about
  3,333 runs)"), or once as "BiS, and within reach" when it's the same item. A BiS on the auction
  house says its price against your gold and the next riding training, with one action ("Save
  67g 28s more, then buy it at the auction house."). The MCP's `gear` carries `bis` and `pick`
  per slot; the Overview names the BiS beside an upgrade that is the pick when they differ. Gear
  with no known source is never the BiS.
- **PvP rewards** toggle on the gear page, off by default: honor rank and battleground
  reputation gear only count as sources when it's on. Kept per character; the MCP's `gear`
  takes `pvp`. Next moves, the plan and the analysis follow it.
- In the PvP weights, PvP gear is easy: it comes from playing PvP.

### Changed

- An auction house listing that costs more than the character's gold is **some effort**, no
  longer easy: Staff of Jordan at 84g with 16g 72s in the bags read as an easy pick.
- CI: the required `test` check now waits for `logsql`, the queries against a real VictoriaLogs. It wasn't required on its own, so #240 and #241 merged with it red.

### Knowledge base

- Knowledge base refresh (#249 watch): client build 1.60.1.71091; addons Questie.

## 0.11.0 (2026-11-24)

What 0.11.0 brings over 0.10.0, in short. Every change follows.

**For players**

- At level 60 gear ranks on the score alone, so a rare drop can be the pick (its odds next to
  it). Below 60 easier items still win near ties. Every upgrade row says how hard it is to get.
- The gear page's weights copy into the Forever Leveling BiS addon (its own string or a Pawn
  scale), so the game ranks items the way the page does.
- Levels a crash cut short get their real time from /played. Flights no longer count as time
  in the zones they cross, and kill XP stops going blank when one kill had no XP line.
- A dungeon's quests count toward the run they came from, wherever you hand them in: City of
  Dalaran's trips read about a third faster.
- With ForeverDB_Helper installed, each dungeon run says who was in the party. The 3D character
  moves now and then and plays its emotes.
- A character you upload for the first time shows up at once, not after a restart.

**For your AI**

- `gear` exports the weights (`export: flb | pawn`), reads reputations and PvP rank like the
  page, and `dungeons` gives each run its trip XP with the quests turned in outside.
- Money reads as `16g 72s 10c` in a `_gold` column next to every copper one (an analysis had
  reported 16g 72s as 167.2g). `players` with `groups` returns each run's party.
- The analysis database moves to version 15: kept findings show as "to revalidate" once.

**For hosts**

- The docs lead with three ways in (players, AI, hosts), and the host guide is the front page
  for self-hosting, every step in order.
- The ui no longer crash-loops on a leftover share-token file after a full disk.
- CI runs the tests in four parts balanced by measured time (the slowest part had hit its
  20-minute limit).

### Added

- The gear page's weights go into the game. **Copy for Forever Leveling BiS** and **Copy as Pawn
  scale**, under the upgrades, copy ForeverDB.net's weights for the spec and mode shown in the two
  formats the addon imports (its own `FLB1;...` string and a Pawn scale tag), named "ForeverDB
  Leveling" (or PvP, PvE). Paste them in `/bis`, Stat weights, Import, and the addon ranks items
  the way the page does. MCP `gear` takes `export: flb | pawn` and returns the string. A test scores
  every item of the game data both ways for nine specs and gets the same numbers; the Pawn scale
  loses ranged-only hit for hunters and says so. Weights only: the addon keeps its own items.
- Dungeon quests handed in outside count toward their run. A dungeon quest's hand-in goes to
  the nearest run of that dungeon before it, within a day, the quest taken before the run ended;
  otherwise it stays its zone's quest XP. Which dungeon a quest belongs to is a new bundled file,
  `data/dungeons/quests.json` (`tools/dungeon_quests/export.py`, rerun at each Polestar tag), from
  forever-db's zones, Polestar's cited dungeon journal and its dungeon runs: every dungeon of the
  panel but The Shaper's Terrace (no XP quests) has quests, City of Dalaran its 8. The Dungeons
  panel shows "XP a trip" with "includes N quests turned in outside"; MCP `dungeons` gives each run
  its `trip` (quest XP, quests turned in outside, XP an hour); `dungeons` with `options` and
  `next_moves` read the trips with them. The analysis gets `dungeon_quest` and `trip_quest` on
  records and quests, `dungeon_quest_xp`, `zone_quest_xp` and `zone_quest_xp_per_online_hour` in
  `per_zone`, and `trip_quests_outside`, `trip_xp_quests_outside` in `per_trip` and `per_dungeon`.
- Who you grouped with. The shipper reads ForeverDB_Helper's journal (optional, from ForeverDB.net;
  not in the install list), which names each groupmate once a day when they join your party:
  `wow-player` events with `source: foreverdb-helper`, context `dungeon` inside an instance, else
  `grouped`, with their level, class, race and role (new field `role`: tank, healer, damage). Never
  their realm or guild, nor the rest of the journal. Each dungeon run on the People view and each
  past run on the Dungeons panel lists its party, matched from the moment you joined the group
  (the Recorder's group records) to the run's end (the combat log's groupmates count too), so a second run with the same party still finds
  the names. When the Recorder counted more players than the journal named, the run says "2 of 4
  names known". MCP `players` with `groups` returns the same `party` per run; `sessions`'
  `grouped_with` picks the names up too. Friends' and public views never show a party.
- A `<metric>_gold` column (at the end of the row) for every metric counted in copper in
  `query_metric`, and every `*_copper` column in `play_sql`: 167210 reads `16g 72s 10c`. An analysis had divided by 1000 and
  reported 167.2g for 16g 72s. Findings write money with `{col:gold}`.

- The 3D view comes alive: the character stands, and every 8 to 20 seconds swings its weapon
  (the swing its weapon type uses: a staff's two-handed one), casts, channels or roars, then stands
  again. Only animations the model has play; none while you turn it, for 3 seconds after, under
  reduced motion, in a hidden tab, or in the still pictures. The emotes (talk, exclaim, question,
  bow, cheer, laugh) play too: the server asks the shipper for their animation files.
- With a two-hander the paperdoll's off hand shows that weapon greyed, as the game's character
  pane does, instead of "Empty".

### Changed

- CI runs the tests in four parts split by measured time instead of three split by the hash of
  the file name. The hash gave one part 17 minutes and another 5 (the slow one was cancelled at
  its 20-minute limit on a slower runner, #235); `tests/shard_times.json` holds each file's
  seconds, and `tools/shard_times.py` writes it again from a run with `--durations=0`.
- The demo's Nibbet is a level 46 Shadow priest. Thirteen more evenings take him from 34 to 46
  through Arathi, Badlands, Stranglethorn, Dustwallow, Feralas, Tanaris and the Hinterlands, with
  Scarlet Monastery's four wings, Razorfen Downs, Uldaman and Zul'Farrak, and end at the Stormwind
  trainers. Every worn item is a drop, quest reward or his own craft that a level 46 could have, at
  63% of the best for his level on average (ForeverDB's Shadow Leveling weights), four slots at
  their best. One is made for another class: the Fiery Cord he tailored (Fire spell power) where
  the Black Cord would score more than twice as high. He holds the Dreamstaff he enchanted himself
  and a White Obsidian Wand from Uldaman, and a Talisman of Arathor from Refuge Pointe's
  quartermaster. His talents are 37 points of Shadow, Shadowform at 40.
  The auction house lists two upgrades at his level next to the Shadoweave Shoulders. The
  generator refuses gear from content Forever hasn't opened: every worn item needs a source
  ForeverDB saw in Forever or the Forever client has, or one in Polestar's drop tables (the
  Gurubashi Arena's Arena Master, Classic data only, can't be worn).
- The demo shows who was in each dungeon run and a dungeon quest handed in outside. Nibbet's
  first four runs name the party from the combat log; from Scarlet Monastery on,
  ForeverDB_Helper names them with level, class and role, and Razorfen Downs says "3 of 4 names
  known". Its groupmates carry Forever's two-part names (Mirelle-Dawnsong). Zul'Farrak's Troll
  Temper is taken and handed in at Gadgetzan, so that trip includes a quest turned in outside.
  The demo's runs from City of Dalaran on counted 5 others in the party (the Recorder counts the
  others: 4), so each said "4 of 5 names known" with everyone named.
- The demo's real 3D model moves to the `demo-3d-2` release (`site/demo3d.sha256` pins the new
  archive): `demo-3d-1` has none of his new gear. Until that release exists the demo draws
  golden3d's figure.

- How hard an item is to get weighs only while levelling (owner, 2026-11-24: "only during end
  game at lvl 60 where marginal gains are the norm"). Below 60 nothing moves: harder items lose
  5% or 15% of their score in the pick and the upgrade order, and a long shot is the slot's best
  possible, never a pick or an upgrade. At 60 (`gear.ENDGAME_LEVEL`) the score alone ranks: a
  long shot is a candidate like any other, with its effort and expected runs. One function
  (`gear.effort_penalty`) holds the rule for the page, the MCP's `gear`, `next_moves` and plans,
  the analysis brief and the public views. The golden level-60 warrior's top upgrade move
  changes slot with it.
- The 0.10.0 notes said every upgrade says how hard it is; the page only said so under "Best
  possible". Every upgrade row now shows its effort class next to its source (the list by
  where, by slot, and the compact list); the MCP's upgrades already carried `effort`.

### Fixed

- A character you upload for the first time is on the page and in the MCP the moment the upload
  is in. The page said "no events for X" (and the MCP "unknown character") until a restart or a
  cache ran out: the answers built before the upload, the page's 45-second cache, the MCP's
  minute-long character list and the event cache's 30 seconds all still held the list without
  it. New events of a character you already had were late the same way. Each upload now moves
  the store's write generation (VictoriaLogs and SQLite alike), every one of those caches checks
  it, and the server asks VictoriaLogs to make the rows searchable right away
  (`/internal/force_flush`) instead of waiting for its own flush.
- Your own character plays the 3D view's emotes, not only the demo. The server asked the shipper
  for the animation files of Stand and the closed hands only, and Forever's HD gnome keeps its six
  emotes in headerless `.anim` files, which the server refused (415) even when asked. Now one list,
  `M3D.ANIMATIONS` in the viewer, is what the server asks for (`assets.ANIMATIONS`, a test keeps
  them equal), and a headerless file is taken as an animation when a stored model names it as one.
  On the owner's gnome: 48 files, 6 MB more over 8 character models (158 MB to 164 MB, under the
  512 MB per person). Shippers already installed send them as they are, no update needed; the
  still pictures never ask for them.
- MCP: `sessions` and `dungeons` now say other players chose the names in them (`untrusted`), like
  `players`.
- The Upgrades list no longer fails to load ("Couldn't load gear advice") when an item's only
  auction house listing is older than yesterday: the Auction House group's total read the fresh
  listing, which such an item doesn't have.
- The MCP `gear` tool reads the character's reputations and PvP rank, as the gear page does.
  Without them every reputation gate was unknown, a Friendly quartermaster's cape a hard pick, and
  the tool's best item for a slot could differ from the page's.
- A weapon's own glow (its ItemVisual from the game data) is drawn only on the attachment points
  its model has. The Dreamstaff's visual names five points, the staff has four: the fifth glow sat
  in the hand.
- The MCP check gives the model the tools' clock. The tools run on the demo's frozen day, the
  model on today's date, so "where is the character now?" read six-day-old data as stale and
  answered NONE (`zone_now`). The docs count 71 questions (4 in market).
- A level whose Polestar split a crash lost, or left partial, gets its whole time. The game's
  /played at the level's start and at the next one (Altoholic's saves, the Recorder's dings) gives
  it: one history read level 33 as 1,901 s at 27,158 XP/h where it took 12,260 s, and had no time
  at all for level 32 (9,982 s). The pages, `levels` (`from: altoholic`) and the analysis use it;
  its XP is the bar's size at the level. A save the game answered before a ding but wrote after it
  names the new level with the old one's start, and is dropped. A finished level whose ding nobody
  saw no longer takes the next levels' longest silence.
- A death written at login no longer takes the previous session's zone: the walk forgets the zone
  at a logout (a death in Thousand Needles read Stormwind).
- Kill XP sums the kills whose XP line the Recorder matched, instead of going unknown for a whole
  level or zone as soon as one kill had none. `kills_without_xp` stays beside it, and its note
  gives the actual reasons: kills another player tapped or grey ones (no XP), some instance kills,
  and XP lines the Recorder couldn't match. It used to blame an old Recorder.
- Known flight paths keep every continent. The flight map lists its own continent's nodes only, so
  opening one in Kalimdor forgot the Eastern Kingdoms (9 known paths read where there were 18).
- Zone time leaves flights out: a taxi to its land is flight time (`taxi_s`), not time in the
  zones it crosses, and a zone only flown over is no visit. The game's zone text flickering to
  another zone and back within 3 s (a loading screen, a cave mouth) is no visit either. Zone
  time, visits, XP per zone hour, the zones tool, the sessions' main zones and the page's zones
  all read it.
- A slot's best pick no longer goes to a craft the character can't make over an easier, better
  drop. The pick took the group-loot factor (x0.85) off a dungeon drop's whole score, so in PvE
  Green Silken Shoulders (+2.0, Tailoring 165 with 141) beat Bloodmage Mantle (+2.4, a 43% drop).
  The pick now ranks on the same value as the upgrade list: the gain, less the effort's share,
  times the fit factor. `gear options` says `available: "once you can make it"` and `now: false`
  for a craft still to skill up or learn, never "now".
- `gear` with `options: true` keeps `buy_now` and `auction_house`, so "which upgrade is on sale"
  works either way.
- The gear notes and docs credit ForeverDB.net's weights for the scores. Some still said
  "Polestar's gear points" (the `gear options` and `next_moves` notes, `class_meta`, the FAQ and
  glossary). Polestar still gives the route, the guide and where gear comes from.
- The share token no longer crash-loops the ui after a full disk. A failed write left
  `share-token.1.tmp` behind, and in a container (pid 1) every restart failed on it. The
  temporary file now gets a fresh name each time and is removed whatever fails.

### Upgrading

- The analysis database's version moves to 15 (levels, zone time and visits, flight paths): kept
  findings show as "to revalidate" once.

### Docs

- The docs lead with what you get, then three ways in: players, people using an AI assistant, hosts. The README and the home page say it in their first screen; the player and AI pages open with a three-step start.
- The host guide (`docs/self-host/production.md`) is the hosts' front page: what you need, the three choices before your first event (where your events live, who logs in, what you share), every step in order, what's locked down for you.
- How this was built: the six days from a levelling question to this, and why it ended up like this.
- Fixed where the docs disagreed with the code: the start page says "It works" (not "Data arrived"), `char` is `Name-Realm`, the Overview has no "ahead of the route", People is a section of the Character tab, the Battle.net setting's wording, the SQLite store in backup, upgrade, monitoring, friends, troubleshooting and uninstall, `RENDER_TOKEN_FILE` in the environment reference, and upgrade sections for 0.7 to 0.8, 0.8 to 0.9 and 0.9 to 0.10. A `-f` on the command line replaces `COMPOSE_FILE`: the proxy pages say so.
- The player, AI and reference pages follow the gear and moves changes above: ForeverDB.net's weights and the Weights pick (gear page, FAQ, glossary, the AI page's `mode`), how hard each item is to get and "Best possible, out of plain reach", profession caps and riding from Altoholic with the "if not done yet" hedge (Overview, FAQ, data sources), and the KB watch never going back.
- The server analysis' default timer and the friends' purge delay are filled from the code (`analysis_hours` and `purge_days` in `tools/docs_values.py`).

## 0.10.0 (2026-11-24)

What 0.10.0 brings over 0.9.0, in short. Every change follows.

**For players**

- Gear is scored with ForeverDB.net's stat weights, for Leveling, PvP or PvE (your pick, kept
  per character). Polestar's weights are gone from the scores.
- Every upgrade says where to get it and how hard that is: easy, some effort, hard or long
  shot. A rare drop never becomes the pick; an auction house listing makes anything easy.
- Reputation and PvP rank gear checks what you hold ("16,500 rep to go", "rank 3 needed").
- Next moves stop telling you to train what you already know (professions and riding).

**For your AI**

- `gear` with `options` scores in the mode you ask, and `prices` and `gear` read a full
  auction scan again (over 5,000 items on one second broke them).
- The full analysis reads auction prices: "which upgrades are cheapest on the AH" is one query
  (`ah_prices`, `ah_upgrades`). Kept findings show as "to revalidate" once.

**For hosts**

- Auction scans are shared between friends on one install, per ruleset and faction, prices
  only, kept 90 days. Run `wow-stats users ah-share` once after the upgrade.
- The MCP check grows from 10 questions to 70, and its tool-routing half runs in CI.

### Fixed

- The knowledge-base refresh no longer fails a model step on an expired identity token. GitHub's ID
  token lives about five minutes and the SDK re-reads it at each exchange, so the weekly review's
  community step got a 401 six minutes after the mint. Every model step now runs under
  `tools/kb/with-oidc.sh`, which mints first and again every three minutes while it runs; a test
  fails any step that sets `ANTHROPIC_IDENTITY_TOKEN_FILE` without it.
- /zogzog/ no longer prints "levels undefined-undefined" on a drop with no level range (a world drop,
  an open-world rare). Its redactor sends an absent range as an empty list where the full view sends
  none, and the page only checked that one was there. Every level range on the page now goes through
  one reader that shows nothing unless both ends are known.
- The release's browser tests caught up with 0.10.0's gear: the fake gear answers take the scoring
  mode the server passes since the three modes (the live page's gear tab got a 500 and drew no
  upgrade), the gate and fit checks take their items from the regenerated fixture instead of two
  items ForeverDB's weights no longer pick, and ForeverDB.net's credit link is allowed next to
  Wowhead (its licence asks for it wherever its data shows) while every other outside link still
  fails.
- A full Auctionator scan writes every item at the scan day's midnight. Once that was more than
  5,000 items at one instant, the MCP `prices` tool refused to answer ("one second holds more
  records than a read can return") and `gear` lost the auction house without a word
  (`auction_house: null`, no "buy it" upgrades). The MCP now reads the scans the way the gear
  page does: one stats row per item, auction house and scan day. `gear` takes the page's own
  price read. The page and `next_moves` already did.
- The MCP check's stand-in store answered `_time:3d` on the wall clock while its stdio server ran
  on the demo's clock, so the gear advice showed no scan there. The store now runs on the
  server's clock, and the auction upgrade question is back.
- The daily KB watch no longer moves an addon or Polestar back to an older release while the
  newer one still exists; when the newer release is really gone, the commit says so. The KB
  watch tests no longer break when a watch PR moves `data/kb/watch.json` (#211).
- Next moves told an Expert enchanter to "Train Expert Enchanting". Polestar Recorder writes a
  skill record only when the skill list changes while it records, so a trainer visit it didn't
  see never reached us and its last record (150/150) stood. The shipper now also reads each
  profession's cap from Altoholic's `DataStore_Crafts` (the game's own list, rescanned at every
  login) and the higher cap wins. Without Altoholic, the move says what it last saw and when
  ("Enchanting 150/150 when Polestar Recorder last saw it (17 Nov): if you haven't trained
  Expert since...") and its title ends "if not done yet", on the page too.
- Riding had the same blind spot: with no Polestar Recorder record of the Riding skill, next
  moves and the mount goal took riding as not trained, so a training the Recorder didn't see
  read "not learned". Riding now also comes from Altoholic's spellbook (`DataStore_Spells`,
  read at each login: Apprentice Riding is spell 33388) and the Recorder's learn records; the
  highest rank wins. Past level 40 with nothing seeing riding, the move says so and when it
  last looked ("No riding in your spellbook as Altoholic last read it (23 Nov) nor in Polestar
  Recorder's records: if you haven't trained Apprentice Riding yet..."), its title ends "if not
  trained yet", and `mount_goal` marks the tier `may_be_trained`. The gear page's riding share
  and the semantic layer's `riding` model (new `riding_rank`) read the same.

### Changed

- The play analysis sees Auction House prices. The lab's 0.10.0 run left "which upgrades are
  cheapest on the AH" unanswered with a full Auctionator scan sitting right there. Prep 14 adds
  `ah_prices` (the price list's own read of the character's houses, one row per item, house and scan
  day, `PRICE_DAYS` back) and `ah_upgrades` (each upgrade with its newest price, on sale now or not
  by the gear advice's rule, score per gold, the easiest other source). The semantic layer reads them
  as `auction` and `ah_upgrades`, so the cheapest upgrade on sale is one `query_metric` call. The
  brief adds one line (scan age, upgrades priced and on sale) and stays under its size cap. Shared
  scans carry no scanner and neither do these tables. Findings on them are judged and rechecked like
  any other; the bumped prep version marks older findings to revalidate.
- PvP rank gear reads your rank from Syndicator or Altoholic too: both save Forever's "Renown - PvP
  Rank" currency (3473), and the shipper now sends that one currency, nothing else from either
  currency table. ForeverDB stays optional; the newest of the three saves wins. With none saved,
  the gear says "your PvP rank isn't recorded yet" instead of asking you to install ForeverDB.
- Auction scans are shared on an install with friends (owner: "a scan of the AH per ruleset"). A
  scan is one ruleset and one faction's house, so everyone's newest scan of their own rulesets and
  factions feeds their gear advice ("on the AH, easy"), price list and `prices`. Only the price
  fields go (item, prices, quantity, scan day, ruleset, faction), never the character or the
  account; Horde never reads Alliance, rulesets never mix. The shared space is one tenant of the
  friends' store; a deleted friend's past prices stay in it, since nothing there says who scanned
  them ([Shared auction scans](docs/self-host/friends.md#shared-auction-scans)).

- The shared auction scans keep 90 days (`PRICE_DAYS`), then older rows are pruned once a day
  (a delete task on the friends' VictoriaLogs, a `DELETE` on the SQLite file). A deleted friend's
  anonymous prices are still not deleted.

- Where gear comes from is ForeverDB.net's addon data now (GPL-3.0 with an attribution term, bundled in
  `data/foreverdb/`): 7,577 items with quests, vendors and their price, boss drops with the chance players
  measured and over how many kills, rares, crafts, reputation, PvP and containers. Each source says how
  sure it is (seen in Forever, Forever client, Classic data, a clue) and links ForeverDB.net. 856 of
  ForeverDB's 935 picked items have a source, 462 before. Polestar's sources fill in only where ForeverDB
  has none.
- The gear advice weighs how hard an item is to get (owner: "convenience and easiness before a quarter
  of a point"). Each item is easy, some effort, hard or a long shot from its easiest source; a harder
  item wins a slot only when it scores 5.3% (some effort) or 17.6% (hard) more. A long shot (a drop
  under 1%, Classic's data alone, a PvP rank not held) is never an upgrade: it shows as the slot's best
  possible with its odds ("0.01%, about 10,000 runs"). An auction house listing makes anything easy.
  Drops say their expected runs or kills.
- `gear` with `options` scores in the asked `mode` (PvE, PvP) and says it (`mode`, `mode_from`), like
  `gear` without options.
- Reputation gear is checked against the recorded standings (the Recorder and Altoholic): an upgrade
  once the standing is held, else "you're Friendly: 16,500 rep to go". PvP rank gear is checked against
  the rank ForeverDB's armory snapshot saves (the shipper reads `ForeverDB.lua`, new `wow-foreverdb`
  events): a rank held makes its gear some effort (the quartermaster), else "rank 3 needed, you're
  rank 1". Without ForeverDB, 0 honorable kills in Altoholic still means no rank.
- The stat weights come from the same addon data (`Data/GearFinder.lua`) instead of the website's files:
  one number moved (Marksmanship PvP mp5, 0.028 to 0.03), 138 more set pieces.
- The KB watch refreshes ForeverDB's data at most once a week (`tools/kb/bump.py foreverdb`,
  `foreverdb` gate, `watch.json` `foreverdb.taken`); releases download nothing.
- Gear items come from the game's own tables now, not Polestar's item table: Forever's client
  tables and its hotfixes (`data/game-items.json`, `tools/game_items/export.py`), the way the
  3D view reads them. 17,908 weapons and armour pieces, 1,186 more than before, with Forever's
  numbers (Staff of the Shade: 37 Shadow damage, not Classic's 21). Scored from them, 36,674 of
  ForeverDB.net's 36,746 ladder scores match.
- Where gear comes from adds forever-db's quest rewards (the quest database Polestar bundles):
  172 more items with a quest to get them from.
- Gear nobody says where to get shows as the slot's best possible when it beats what can be got:
  the gear page lists it apart, the answers as `bis_unknown` with `"where": "unknown"`. It is
  never an upgrade to go and get; standings and "N% → M%" lines measure against what can be got.
- The analysis brief's upgrades carry their easiest source and its `effort` (the others through
  `upgrade_sources`), and list five weak worn items, built-for-someone-else first.
- Required level 1 counts as none (ForeverDB's rule): Forever's own items count from their item
  level - 5.
- Hit that only works with a bow, gun or crossbow counts for hunters only.
- Every MCP answer that shows a gear score, standing, BiS or upgrade carries `score_source`, the
  ForeverDB.net link, and every place on the page that shows one links it (next moves, the
  comparison, dungeons, level snapshots).

- Gear scoring is now ForeverDB.net's: the widely used community stat weights per spec, its
  formula, and three modes: Leveling (the default: Stamina, armour and a caster's wand count
  much more), PvP and PvE. Pick the mode on the gear page; the MCP `gear` tool takes `mode`.
  Every score carries the credit "Weights: ForeverDB.net" with the link (page legend, `source`
  in MCP answers). Checked against ForeverDB's own ladders: 36,690 of 36,746 scores equal,
  the rest a tenth apart.
- An item with no required level is wearable from its item level - 5, a quest reward from the
  quest's level - 5 (ForeverDB's rule).
- The gear page's Weights pick (Leveling, PvP, PvE) is kept on the server per character, not
  in the browser. Your AI's `gear` answers use the same pick; its `mode` argument still
  overrides it for one call (`mode_from` says which). The plan, next moves, the analysis and
  the public page's badges stay on Leveling.
- "Who an item is built for" (the fit label and the group-loot tip) reads ForeverDB.net's
  weights in the mode you score in, not always PvE. Leveling halves a healer's healing, so a
  Shadow priest now reads "Built for your spec" on caster pieces that carry some healing.
- An upgrade has to gain at least 1% over what you wear, for everyone.

### Removed

- Every Polestar weight from the gear scores: its level-band weights, racial multipliers,
  school damage cap and formula tables are out of `data/gear-reference.json`, which now keeps
  only the items, their sources, the quests and the class rules (who wears what).
- Polestar's gear settings: your Adjust weights edits, its Stat weights spec and its smallest
  upgrade no longer change anything. The shipper stops sending them (`polestar_spec`,
  `gear_adjust`, `min_upgrade`); what an older shipper sends is stored and never read.
- `weights_adjusted_by_player` in the MCP `gear` answer and `spec.adjusted` in the gear API.

### Upgrading

- Shared installs: run `wow-stats users ah-share` once after the upgrade, so the auction scans
  stored before it reach the shared space. Until then each person's gear and prices see only
  the scans sent since the upgrade. One-person installs: nothing to do.
- Profession caps from Altoholic come with the new shipper (it updates itself) and its next
  character sheet, sent after a logout or `/reload`. Until then a trained rank the Recorder
  missed still shows, hedged. The sheet's professions gain `cap` and `cap_at`
  (docs/contract.md).
- Every gear score, gain and "% of BiS" changes, and so do the upgrades and the dungeons
  suggested from them. A caster levelling sees Stamina pieces and wands rise, Spirit pieces
  drop. Nothing to do on the host: `data/foreverdb-weights.json` ships in the image.
- A player who had set a spec in Polestar's Stat weights and nothing else gets the spec from
  the gear page, the site's `WEIGHTS`, ForeverLevelingBiS or GearQuestForever, else the
  talents. Pick it on the gear page if it changed.
- Kept findings show as "to revalidate" once: the run manifest's gear scoring no longer
  carries the Polestar edits.
- Gear page users who picked PvP or PvE on main since the ForeverDB change pick it once more:
  the browser's copy isn't read.

### Tests

- `test_push_reaches_every_pod` no longer fails now and then under parallel runs: its "down pod"
  is a port held by a bound, non-listening socket, so no other test worker can take it and the
  push always gets a refused connection.
- The MCP check grows from 10 easy lookups to 70 questions in 15 groups: multi-tool questions
  ("2 hours tonight", "am I slower than usual"), every gear mode and another spec, hedges on
  riding and trainers, plans checked with `check_plan`, prices, people, the knowledge base,
  missing addons, unknown names, an injected player name and French. A run passes a question
  only when the answer is right, the expected tools were called and nothing forbidden was said
  (a long shot as the gear pick, an invented count). `--jobs`, `--max-usd`, `--group`,
  `--coverage`.
- Its deterministic half runs in CI: `tests/test_eval_mcp.py` runs every question's probes on
  the fixture server without a model, and fails when an MCP tool has no probe and no reason in
  `tools/eval_mcp/coverage.yaml`, or a listed mode (`gear:mode=pvp`, `deaths:since`,
  `scenario:no-recorder`...) has none.
- `tests/test_workflow_guard.py` checks the pull-request workflows against main's required
  checks (`.github/required-checks.txt`, kept equal to the ruleset by hand): no reusable-workflow
  call job named like a required check, and each required check made by exactly one job (#202's
  skipped `test` passed the gate).
- `tests/test_riding.py`: riding from a DataStore_Spells save through the shipper to the moves
  and the mount goal, hedged when nothing saw it.
- `tests/test_gear_foreverdb.py` replaces the Polestar Lua parity test: weights, ladder
  scores, picks and weapon setups against ForeverDB fixtures, in the normal suite. A slice
  checks the page and the MCP agree in each mode.
- `tests/test_gearmode.py` and a slice check the mode kept on the server: the page's pick
  reaches the MCP, `mode` overrides it, Leveling clears it. `tools/gearfit_check.py` judges
  the levelling tables in Leveling and the level-60 ones in PvE.

## 0.9.0 (2026-11-23)

What 0.9.0 brings over 0.8.0, in short. Every change follows.

**For players**

- The time in your current level is one number everywhere: the page and your AI both count
  the Recorder's sessions since your last ding, and time played includes it.
- Gear coverage stops asking for Syndicator when your gear sheet is already there.

**For your AI**

- `character_summary` gives the time in your current level, and time played counts it.
- `dungeons` with `options` no longer lists the other side's city dungeon, and `next_moves`
  prices auction-house upgrades instead of calling them out of reach.

**For hosts**

- The install guide runs the released image (`WOW_STATS_IMAGE`, tag@digest): no Docker Hub
  login, no build.
- Events can live in SQLite files instead of VictoriaLogs (`EVENTS_STORE`,
  `compose.sqlite.yaml`): one container fewer. VictoriaLogs stays the default.
- `ui` sizes its memory from its container's limit and keeps one DuckDB copy per character:
  650-870 MiB on the demo instead of 950-1,020.
- `/admin`'s AI analysis cell works again (`store: AttributeError` since 0.7.0).

### Added

- Your events can live in SQLite files instead of VictoriaLogs: `EVENTS_STORE=sqlite:<folder>`, one file per person, read by the app itself. In the compose kit, `compose.sqlite.yaml` on top of `compose.yaml` (or `COMPOSE_FILE=compose.yaml:compose.sqlite.yaml` in `.env`): one container fewer, no database memory to size. Friends get a file each in the same folder (no `FRIENDS_VL_URL`), and removing one deletes their file after the usual `FRIENDS_PURGE_DAYS`. What you give up: the archive of older days (`VL_ARCHIVE_URL` is refused), VictoriaLogs' own UI and Grafana; the page's query box answers the LogsQL the app itself uses and says so for the rest. Back it up by copying the `events` volume with `ui` and `publish` stopped. VictoriaLogs stays the default and fully supported. The two don't convert: pick before your first events. [Where your events live](docs/install.md#where-your-events-live).
- `LOGS_FILTER` and the query box take a stream filter (`{component="wow"}`) without a trip to VictoriaLogs.

### Changed

- The install guide runs the released image: `WOW_STATS_IMAGE` (tag@digest, from the release notes) in `.env`, then `docker compose pull` and `docker compose up -d`. No Docker Hub login any more; building from source (`docker login dhi.io`, `--build`) moved to [Development](docs/development.md#build-the-image-yourself). The quick start, the demo, upgrading and the reverse proxy pages follow.
- Every read, write, deletion and health check of the events goes through one module (`wowstats/eventstore.py`); the admin page's store check names the store in use.
- One DuckDB copy per character, shared by the page, the MCP's tools, the planner and the gear advice (`wowstats/analysis/copies.py`). Before, each built its own (the tools kept 8, the page 4, the planner one per plan, the gear answer one per call), and each build left the heap about 350 MB bigger. A copy is rebuilt when the character's events change, swapped in before the old one closes when there is room, closed when it is the least recently used past `ANALYSIS_COPIES_MAX`, never under a request still reading it; one build at a time. Gear advice is scored inside that copy and taken back out.
- The copy is filled column by column instead of parsing the rows as JSON: the records table's build went from +230 MB to +45 MB, as fast.
- `ui` sizes itself from its container's memory limit (`/sys/fs/cgroup/memory.max`, cgroup v1 too): DuckDB's `memory_limit` and threads per copy, how many copies (`ANALYSIS_COPIES_MAX`), how many analysis workspaces (`ANALYSIS_WORKSPACES_MAX`) and what one query may add. At 1 GiB: 2 copies, 1 workspace. Without a limit the old defaults stay (4 copies, 6 workspaces). [Memory](docs/install.md#memory).
- On the compose kit's demo (three characters, the 11 main tools, the page, 4 uploads) `ui`'s container settles at 650-870 MiB instead of 950-1,020, and the `ui` process' peak went from 804 to 711 MiB.

### Fixed

- `/admin`: the AI analysis cell showed `store: AttributeError` for every person since 0.7.0.
  It handed the timer the page's store, which can't run the timer's query; it now reads
  through the MCP's store, like the server's own runs. The server's runs and the nightly
  recheck were not affected. A broken cell now shows the error's message, not only its type.
- The time in your current level is one number: the page said 2h26m, the MCP's `character_summary` said nothing and its time played left the level out. Both now read `in_level_s`, the Recorder's sessions since your last ding (a new semantic-layer metric), and time played is your level splits plus that. One session rule everywhere: a silence over 330 s ends a session (the page counted 315).
- Gear coverage no longer says "unavailable, add Syndicator" when your gear sheet is there. The gear sheet and the bags are two kinds now (`Missing: your bags` alone, with the wait, when only the bags are late; one line for both when Syndicator is missing), a source with any part on record is at least `partial` (a character sheet before your first ding too), and no line tells you to add an addon whose data already arrived.
- `dungeons` with `options` no longer lists the other side's city dungeon (Ragefire Chasm for an Alliance character): same list as the Dungeons panel.
- `next_moves` no longer says auction-house wins are out of reach: the gear advice prices what's on sale.
- The self-host page said a friend's data goes the moment they leave the list: it goes 7 days later (`FRIENDS_PURGE_DAYS`), or at once with `users delete --yes`.
- The demo sends Syndicator's bags and lists Syndicator in its setup, as a player with it would.

### Upgrading

- `ANALYSIS_WORKSPACES_MAX` now defaults from `ui`'s memory limit: 1 at 1 GiB, 6 without a limit. Set it to keep the old 6 under a limit. New: `ANALYSIS_COPIES_MAX` (2 at 1 GiB, 4 without a limit).
- Nothing to change for an install on VictoriaLogs. The SQLite event store is opt-in (`EVENTS_STORE=sqlite:<folder>`, or `compose.sqlite.yaml` on top of `compose.yaml`) and doesn't convert: an install that switches starts with no events, so pick it before your first ones.
- To move to a released image, put `WOW_STATS_IMAGE=<the release's tag@digest>` in `deploy/compose/.env` and run `docker compose pull && docker compose up -d`. Built from source, keep `WOW_STATS_IMAGE` empty and `docker compose up -d --build` as before.

### Tests

- Integration slices (`tests/slices`, marker `slice`, in the normal suite, about 30 s): five golden characters sent through `/ingest` into a VictoriaLogs stand-in and into the SQLite event store, then read by the page API and the MCP tools. They check that one number means one thing on every surface (level, time in level, played, pace, ETA, dungeon trip lines, best upgrade per slot), that coverage and `missing` agree with what arrived, that every number in a move has a source, and that no move, raid prep or class effect of the committed snapshot (`tests/slices/golden.json`) goes away. The KB refresh runs the same snapshot as a gate (`behaviour` in `tools/kb/gates.py`): the #189 digest that took the Onyxia attunement from every level 60 would have been refused.
- The degraded suite and `tests/test_logsql.py` run on both event stores; the `logsql` CI job compares the SQLite store's answers with a real VictoriaLogs', and any test fails when the SQLite store meets a query outside its subset.

## 0.8.0 (2026-11-23)

What 0.8.0 brings over 0.7.0, in short. Every change follows.

**For players**

- Dungeons are planned as whole trips: pickups, travel, time inside and hand-ins, from where
  you were last seen, at your own pace. "~1h55 trip for ~58k XP + 4 quest upgrades, 9 drop
  upgrades (88% a run), 2.1× your questing".
- Dungeons run in parts get one line per wing: Scarlet Monastery, Dire Maul, Blackrock Spire,
  Stratholme and Maraudon.
- A dungeon you haven't run gets a kill XP estimate and a time from its kills, labelled
  `estimate`. Your own runs replace both.
- The public page shows the BiS badge on each worn item, as the full view does.
- One demo, the docs site's Nibbet, loaded with `docker compose run --rm demo`.

**For your AI**

- 38 tools instead of 41, one question each: `gear_options`, `dungeon_options` and `people`
  became `gear`, `dungeons` and `players` with `options`/`groups`. See "Upgrading".
- `list_metrics` without arguments is a 29,000-character index instead of 200,000.
- Every answer about a character carries `as_of`, the newest event it read, and the MCP reads
  through the page's cache: same `as_of`, same data.
- A character or metric name that doesn't exist is an error, not an empty answer.

**For hosts**

- The compose kit's VictoriaLogs runs with query limits and a 1 GiB memory cap.
- `/healthz` says when VictoriaLogs stops answering.
- The renderer keeps each person's game files apart.

### Added

- Kill XP for a dungeon you haven't run: `dungeons` with `options` gives `gain.kill_xp`, a run's kill XP, kills and time inside at your level, labelled `estimate`, or `not_enough_data` with what's missing. Your own runs replace it (`measured`). The original dungeons come from cMaNGOS's spawn tables (85% of the packs, per wing for Scarlet Monastery, Dire Maul, Blackrock Spire and Stratholme), Ruins of Lordaeron and The Drowned City from players' logged runs, City of Dalaran from two reference runs; the six other new dungeons say not enough data yet. Classic's kill formula, elites ×2.5, five players of your level, Forever's 60% dungeon factor; no buffs. The estimate counts in the run's XP, its "× your questing" and the dungeon ranking, labelled. Checked against a recorded Stockade full clear (+3%) and Dalaran's two runs (−10%): [Dungeon kill XP](docs/dungeon-xp.md).
- The Dungeons panel shows a run's kill XP under "What a trip is worth", after the quests and the gear: measured on your runs, an estimate, or not enough data yet. One line at the top says what Forever's dungeons are for: their quests and gear, not running the same one over and over.
- Dungeons run in parts get one line per wing, in the Dungeons panel, the Overview's move and `dungeons` with `options`: Scarlet Monastery (Graveyard, Library, Armory, Cathedral), Dire Maul (East, West, North), Blackrock Spire (Lower, Upper), Stratholme (Live, Undead) and Maraudon (Orange, Purple, Inner). Each wing has its own level range, quests (the ones whose objectives are in it; a quest that needs several wings counts in each and `gain.quests[].wings` says so), pickups and hand-ins, kill XP, drops and keys. Your runs count for a wing when your kills stayed there; otherwise the wing is an estimate. A handful of quests done outside every wing (deliveries, outdoor steps) are on no wing's line.
- A dungeon's pickups, travel and hand-ins run at your pace: each of your past trips is replayed on Polestar's rules as you stood at its start, and your measured legs over the planned ones (summed over your trips, kept between 1× and 4×) stretch the next trip's. The line's split says the stretched minutes; `gain.trip.pace` gives `{factor, trips, label}` and those parts are labelled `your pace`. No trip yet: 1×, the straight run. Time inside is unchanged. One player's four trips: 2.13×. Semantic layer: `quest_closed_t` (quests) and `done_seen_t` (done_quests).
- `/healthz` on the full view says when VictoriaLogs doesn't answer: `"store": "failing"` with `store_failed_at`, still `200`, like `semantic` ([Monitor it](docs/self-host/monitoring.md)). It said `ok` while uploads and fresh reads failed.

### Changed

- A dungeon's line says the whole trip, from where you were last seen, and counts both kinds of upgrades: "~1h55 trip for ~58k XP + 4 quest upgrades, 9 drop upgrades (88% a run), 2.1× your questing (20 min pickups · 1h15 inside · 15 min hand-ins)". The pickups, travel and hand-ins follow Polestar's pick-up and hand-in rules on your own quests (done, in the log) instead of the mean of your other trips; your runs there still replace each part. Quest upgrades are the trip's quest rewards you'd wear; drop upgrades are your missing upgrades that drop there, with the chance one drops in a run. A part with nothing in it is left out. `dungeons` with `options` gives each part as `gain.trip` with its label (`measured`, `route`, `your pace` or `estimate`): [Route reference](docs/route-reference.md#dungeon-trips).
- A dungeon you haven't run takes its time from its kills (kills × the seconds a kill took in the reference runs) instead of a guide's clear time, in the panel's line, the Overview's move and `dungeons` with `options` (basis `kill_model`). Gnomeregan at 34 goes from ~40 min to ~1h15 inside; a real run takes about an hour. Your own runs still replace it.
- A dungeon with neither a run of yours nor a kill estimate no longer says "slower than questing: go for the drops only" (or faster, or about the same): that compared the dungeon's quests alone with your questing, and the kills could flip it. The line keeps the time and what the quests are worth, and `vs_questing` is `null` there.
- The public page shows the BiS badge on each worn item of the paperdoll (BiS, 2nd, or its share like 62%) and the badge legend under it, as the full view and `/zogzog/` do. Privacy: what's newly public is, per worn slot, the badge's rank, percent and label (`char.gear.standing`, [privacy table](docs/explanation/privacy.md)). Nothing else of the gear advice: no upgrades, no best item, no where to get it, no comparison on click.
- Every answer about a character says which data it was computed from: a top-level `as_of`, the newest event time it read, on the MCP's answers and the full view's `/api/char`. The MCP now reads a character's events through the same cache as the page instead of asking VictoriaLogs on its own, so the same `as_of` on both sides means the same data. Cached answers (the planner's, the analysis workspace, kept findings and plans) keep the `as_of` they were built from.
- `query_metric`, `play_sql` and the finding judge see new data on the next request after it lands, like the page, instead of up to 30 minutes later. A request already running finishes on the data it started with.
- Your AI has 38 tools instead of 41, each answering one question: `gear` with `options` gives what `gear_options` gave (every way to an upgrade per slot, with its cost), `dungeons` with `options` what `dungeon_options` gave (the dungeons worth it now, ranked), and `players` with `groups` the dungeon runs with group size, bosses, wipes and deaths that `people` added. The `gear` and `dungeon` prompts call the new forms. The tool list a client reads at connect is 34,500 characters instead of 35,600.
- `list_metrics` without arguments answers with an index, each model's metrics with one line each, about 29,000 characters. It was the whole catalogue, 200,000 characters: over Claude Code's limit for one tool answer, and the server's own analysis saw only the first fifth. `names`, `model` or `search` give the full definitions, 40 metrics a call.
- `kb_get`, `kb_lookup`, `kb_search`, `play_sql` and `query_metric` are marked read-only, so a client no longer asks you to approve each lookup. They only count the call in an open analysis run.
- The words say what the code does, no more. A kept finding reads "Numbers recomputed from your data" (its SQL runs again each night; that doesn't prove the sentence true). A guide step past 3× its plan says to look at what holds it up and skip it only if no later step needs it: the code can't tell a prerequisite or travel from a detour. Tool descriptions and prompts call the judge's findings "kept", not "verified". A source's `complete` coverage is documented as "no hole found": only the Recorder and Battle.net are looked at for one.
- The session plan's "Skip or drop" section is now "Look at, maybe skip", and the coach prompt's "What to skip" likewise: both say to look at what holds a step up and skip it only if no later step needs it.
- One demo. The local demo (`dev/seed.py`) loads Nibbet, the docs site's made-up priest, from the same generator (`tools/fixtures/generate.py`), instead of five hand-written characters (Testchar, Testalt and three dressed for the 3D view) that had no class, race, gear or talents. In the compose kit it is one line on every system, `docker compose run --rm demo`; the piped `python - < dev/seed.py` is gone. What it lacks next to the site's demo (Battle.net, the 3D view, the pictures) is listed in [Try the demo](docs/self-host/demo.md).
- The demo's characters show up on the page seconds after the seed, not 80 seconds later: the seed sends through `/ingest` like a shipper (`--ingest`), which wakes the page.
- With `MCP_DCR=off` the authorization server metadata no longer advertises a `registration_endpoint`, and `/register` answers 404: a client sees up front that it needs a client metadata URL instead of trying to register and getting refused. An unknown client id at `/authorize` is no longer pointed at `/register` either. `open` and `loopback` are unchanged.

### Fixed

- A quest that needs a boss in several wings (Scarlet Monastery's In the Name of the Light: the Library, the Armory and the Cathedral) no longer counts its full XP, reward and hand-in on each wing's trip. A wing's trip pays it only when it finishes it: complete in your log, or the other wings' bosses killed on your trips since you took it. Until then the wing's data lists it under `quests_needing_other_wings`. The Armory at level 38 went from "~35 min trip for ~9.7k XP" with 4,700 of it from that quest to "~25 min trip for ~5k XP".
- A level-60 character gets the "Before Barrow Deeps, Hyjal Summit and Onyxia's Lair open" moves again (the Onyxia attunement, starting with Dragonkin Menace) and the raid's class effects. A news item from 23 Nov mentioned the raid opening again with no preparation, and the newest mention replaced the whole event. Mentions of an event now merge: a newer one can move its day, window, levels or status, but only one that brings preparation or effects restates its name and description, and an empty field never erases. The weekly news pass writes a bare re-mention the same way, with the event's name and no description.
- A dungeon run's kill XP (`dungeon_trips.xp_inside`, `trip_xp_inside`, the dungeons page's kill XP) no longer holds the quests handed in inside the instance. Polestar's run XP is the bar's gain inside, so a quest turned in to an NPC in there (Blackfathom Deeps' In Search of Thaelrid) counted as kill XP and again as quest XP.
- The analysis judge refuses a `{n:pct}` or `{n:dur}` placeholder on a value whose unit it doesn't fit (a count shown as "2%", kills shown as a duration). The refusal says which format fits.
- The judge takes a raw query's units from what each column is made of, not from its name: `SELECT played_s AS n FROM levels` with `{n:pct}` was kept as "Level 34 took 7100%". An alias, a cast, a sum or an average, a CTE or a subquery keep the unit of the columns they read (a view per grain's metric, a prep table's `*_s` seconds or `*_pct` percent), one count or time over another is a ratio, and `{n:dur}` on `played_s AS n` stands. A value whose unit can't be told (a plain `xp`, a literal) gets neither format: write `{n}` there. Found by a pre-release check.
- Knowledge base statements take their `source_type` from their URL (`data/kb/sources.json`), not from the model: 353 records changed, mostly Wowhead and ForeverDB guide pages and kami-labs.fr that said `datamined` and are now `guide`. The KB jobs write it the same way, and a record whose type differs from its URL's is refused.
- A character name that isn't one of yours is now an error naming your characters, instead of "Nothing arrived yet" as if it existed and hadn't played. One of yours with nothing arrived yet still answers. An unknown metric in `query_metric` or `list_metrics` is an error too: both used to come back as a normal answer.
- A finished level with no Polestar split keeps its row: `levels` lists it with its time, XP and counts unknown (null, never 0), the analysis keeps it instead of dropping it when no Recorder ding came out of it either, and the `polestar` coverage reads `partial` with that level in `gaps`, on the page's data and every MCP answer, instead of `complete`. `character_summary`'s `avg_last_5_levels` and `xp_per_hour_last_3_levels` are unknown while their window holds such a level, instead of averaging the others.
- XP gained is worked out from the bar's readings in order, by the analysis and the Journal alike, not taken from the shipper: a Recorder chunk recovered after the ones that follow it no longer loses the XP of its step (100 → 200 → 300 counted 100 instead of 200), and the Journal shows the same XP as your AI.
- `deaths` over a range with no Recorder record (before it was installed, or while it was off) says `total: null`, not 0, and "The Recorder wasn't on for this period."
- The renderer keeps each person's game files in their own folder. It kept them by file id for everyone, so a file one friend's shipper sent could stand in for another's in their past-level pictures.
- The compose kit's VictoriaLogs now runs with the limits [security.md](docs/security.md) asks for: 30 s per query, 4 queries at once, 10 s in the queue, and 1 GiB of memory (`VL_MEM_LIMIT`). Until now it ran on VictoriaLogs' defaults with no memory limit.
- The Python answers to the views' LogsQL (`wowstats/logsql.py`) now match VictoriaLogs v1.54.0 where they didn't, checked against a real VictoriaLogs in CI (`tests/test_logsql.py`): an unnamed `count()` is `count(*)`, `sum()` of no number is `NaN`, `min()` over rows without the field is empty, text sorts in natural order (item 9 before item 10), `inf`, `nan` and padded numbers aren't numbers, a row left with no field isn't answered, `<` and `'` are escaped in JSON values, and single-quoted strings go to VictoriaLogs instead of matching nothing.
- The LogsQL conformance tests (`tests/test_logsql.py`) write every time bound in UTC (`Z`): one had no zone, so the suite failed against a VictoriaLogs running in another time zone (`TZ=Europe/Brussels`).
- The README's demo writes `INGEST_PASSWORD` to `.env` instead of exporting it, so every later `docker compose` command works in a new terminal too (the Claude Code line in [Try the demo](docs/self-host/demo.md) failed there).

### Upgrading

- `class_meta`, `/api/meta` and the card's meta paragraph (`char.meta`) call the day their statements were last checked `checked` instead of `as_of`: `as_of` now means the data an answer read. A script that reads the old field needs the new name.
- MCP: `gear_options`, `dungeon_options` and `people` are gone. Call `gear` with `options: true`, `dungeons` with `options: true` and `players` with `groups: true`. A saved prompt or script that names the old tools needs the new call.
- Compose: VictoriaLogs gets a 1 GiB memory limit. It peaked at 217 MiB on a year of the demo; with a much longer history, set `VL_MEM_LIMIT=2g` in `.env` before `docker compose up -d`.
- The demo: `docker compose run --rm demo` replaces `docker compose exec -T ui python - --ingest ... < ../../dev/seed.py` and its PowerShell form. `docker compose down -v` removes the old demo characters with the rest.
- The renderer: the first picture after the update re-sends that person's files to the renderer once.

## 0.7.0 (2026-11-23)

What 0.7.0 brings over 0.6.1, in short. Every change follows, then each release candidate's.

**For players**

- Every slot says how far it is from its best in slot (BiS): a badge on each item icon
  (orange for BiS, purple from 85%, blue from 50%), and "70% → 91% on your chest" on every
  upgrade, dungeon drop and quest reward.
- Route times follow Polestar 0.4.2.2: every route to 60 is 16 to 25 hours shorter, nearly
  all of it from level 50 (the grind steps became quests). "Ahead" and "behind the route"
  read differently from 50 on.
- Numbers say what they count. The climb reads "1,225 kills and 88 quests handed in over the
  completed levels (levels 22–33)", then "Level 34 so far: 93 kills and 6 quests". Your page
  and your AI give the same numbers.
- A number that's missing something says so: "The Recorder missed about 2h of play (level
  31): deaths from then aren't counted", "Equipment last read 5 hours ago". Without the
  Recorder, deaths are unknown, never 0.
- Your picture and "View in 3D" are drawn from your own game files. Blizzard's armory renders
  are gone (they could show another player's character).
- A quest you finished counts as done everywhere, even with the Recorder off. Battle.net
  fills what your addons don't send, every 2 hours.
- Before the server runs your play analysis on its host's AI credit, your page offers the
  prompt to run it with your own assistant instead.
- When a host takes you off their friends list, your access stops at once and your data goes
  7 days later. Back on the list within those 7 days, you get everything back.

**For your AI**

- One computation path: the tools, `query_metric`, five ready-made tables (`per_level`,
  `per_session`, `per_zone`, `per_dungeon`, `per_slot`) and your page all read the same
  named metrics.
- A finding can't state a number its query didn't give, and every kept finding is rechecked
  each night, for every person.
- `character_summary` swaps `kills` and `quests_turned_in` for `counts` (completed levels,
  current level, both). `gear_options` names your current zone and marks what's there.
- Other players' names and outside text arrive without invisible characters, marked
  `untrusted`.
- `dashboard_refresh` refreshes "How you play" with your own AI, at no cost to the host.

**For hosts**

- The server can run the play analysis itself (Anthropic, OpenAI or any compatible
  endpoint) with a monthly cap. It stays off until you configure a provider.
- `MCP_DCR` (`open`, `loopback`, `off`) narrows who may register an AI client.
  `FRIENDS_PURGE_DAYS` (7) sets how long a removed friend's data waits, and a friends list
  that would remove everyone at once is refused.
- DuckDB and the semantic layer are core now: a failure keeps the last good answer, marked
  out of date, and `/healthz` says `"semantic": "failing"`.
- One-button releases, signed shipper updates, the image on Docker's hardened Python.
  Upgrading from 0.6.x: see "Upgrading from 0.6.x" under 0.7.0-rc.8.

### Added

- The docs site's demo draws Nibbet as a real 3D model, like Wowhead's dressing room, instead of the block figure: his gnome and his gear, read from a Forever client by `tools/fixtures/demo3d.py` and published only as the `demo-3d` release's asset, never in git. The Pages build checks it against `site/demo3d.sha256`; without it the demo draws the block figure again. Every item the demo character wears is now one his level allows and Forever can draw: his first staff was a mace with no look in the game, and his hood, bracers and second trinket asked for levels above his own.
- With Altoholic installed, the shipper also sends each of your characters' spellbook (known spells and the ones still to come, with their level), reputations, character sheet stats and lifetime honorable kills, raid and dungeon lockouts, and money, XP, rested XP and hearthstone at logout (feeds `wow-altoholic`, and `wow-character` with `source: altoholic`). Your AI gets them as `spells_known` (exact, no more "unknown" ranks), `reps` (characters the Recorder never saw), two new tables, `char_stats` and `lockouts`, and metrics over them (`spell_crit_pct`, `melee_hit_rating`, `honorable_kills_lifetime`, `lockouts_active`, `weekly_reset_day`...). Without Altoholic nothing breaks: stats read unknown, lockouts are estimated from the Recorder's raid boss kills of the last 7 days, and each caveat names Altoholic as what gives more. It is your own data, kept like the rest of your history (no 30-day limit). Never read: Altoholic's friends list, calendar, guild tables, mail and auctions; `/ingest` drops them from an older shipper too. With the spellbook, `class_spells` is exact (a spell still to come is never "learned") and `reputation` has a `rep_source` dimension; findings over those two models revalidate, every other kept finding stays valid.
- Text other people wrote leaves your AI's tools without invisible characters: the Unicode Tags block (which can spell hidden ASCII instructions), bidi overrides and isolates, zero-width spaces, joiners and BOMs. Emoji sequences keep their joins (a family emoji stays one emoji). It runs once, where every tool's answer leaves the server, so player names, KB statements, news and guides are all covered; the KB refresh strips the same characters from fetched pages before its model reads them, and both log how many they removed. `players` and `people` now say other players chose those names (`untrusted`), like the KB tools already did. New `MCP_DCR` (`open` by default, `loopback`, `off`) narrows who may register a client on a hosted server.
- Players are asked to refresh their own analysis before the server pays for it. From 5 hours of play before the server's own refresh (`ANALYSIS_NUDGE_LEAD`, so from 10 h with 15), the full view shows a card above the Ask links: "Your analysis is 10h 12m of play old. In about 4h 48m of play the server refreshes it on Sam's credit. Be nice to Sam: ask your own assistant to run it.", with the prompt to copy; dismissed, it stays hidden for that browser session. Your AI's tool answers carry the same as a `notice` once in a while: a client's first call, then at most every 20 calls or every hour, never on the analysis' own tools. The name is `OPERATOR_NAME` ("the host" when unset), and the host reads "your own credit" on their own page. No nudge while the server's refresh is off, and never on the public page or `/zogzog/`.
- Your AI can ask more of the data the server already gets, with no shipper or addon change. XP by source (`explore_xp` joins `kill_xp` and `quest_xp`) and each one per online hour by level and zone, `xp_per_active_hour`, `dungeon_vs_quest_xp_ratio` (a level's dungeon trips against its questing), `runs_per_online_hour` (a dungeon farm's pace), `rides`, `distance_yd` and `gold_earned_copper` over the whole history, `slots_at_bis` out of `slots_scored`, and a `sheets` model for the gear over time (`gear_changes`, `first_worn_t`). Two new views: `per_death` (one row per death: where, at what level, the likely killer) and `per_week`; `per_level`, `per_session`, `per_zone` and `per_dungeon` get the new columns. Kills whose record doesn't say what they paid (an older Recorder) now make `kill_xp` unknown instead of 0, and `kills_without_xp` counts them. `sanity_check` no longer says kill XP can't be split from quest XP. Kept findings show as "to revalidate" until the next analysis, since the metric file changed.
- Your AI's `play_sql` can read more of what the Recorder already sends, with no shipper update: reputation changes (`reps`), what each quest giver offered (`offers`), quest reward choices and the one you picked (`quest_rewards`), spells learned (`spells_known`), flight paths known (`flight_nodes`), the Onyxia attunement chain with the steps done (`attunement_steps`), achievements earned (`achievements_seen`), vendor prices of what you looted (`item_values`, never auction prices) and the quest texts you read (`quest_text`, for searching only: findings never quote it). The timeline gets your group size, raid, swimming, indoors and ghost time, and a looted item the quest it counted for. Findings judged before show as "to revalidate" (`PREP_VERSION` 11).
- Your AI can ask `query_metric` about those new tables too, with each number's rules attached. Solo against grouped time (`solo_s`, `grouped_s`, `group_share`), how you travel (`mounted_move_s`, `unmounted_move_s`, `swim_s`, `ghost_s`), each death to its revive (`corpse_runs`, `spirit_res`, `corpse_run_s`, `avg_corpse_run_s`), zone time by level (`zone_level_s`), your /played at each ding when the level record carries it, quests a giver offered that you never took (`quests_skipped`) or that it held back, reward picks, loot a quest wanted, loot at vendor price per online hour (`loot_value_per_online_hour`: vendor prices only, your own auction scans stay out), flight paths known, reputation pace and the online time to the next tier (`rep_to_next_s`, an estimate on the KB's low-confidence tier widths), the Onyxia attunement's next step, achievements earned, class trainer ranks you can learn now and their cost (`spells_trainable_now`: exact with Altoholic's spellbook; without it, ranks from before the Recorder ran read unknown, not missing), and the gold still needed for riding (`riding_gold_gap_copper`). Three new views for `play_sql`: `per_faction`, `per_flight_node`, `per_quest_giver`. `sanity_check` and `next_moves` no longer list flights not taken and class trainer visits as impossible. Findings that don't read these metrics keep their check.

### Changed

- A kept finding goes "to revalidate" only when a semantic definition it reads changes: its metrics, the dimensions it groups or filters by, the views and model SQL under them. Before, any edit to `semantic.yaml` (one metric added) sent every kept finding of every person to revalidate. Each finding now keeps `semantic_reads`, the names it reads and a hash over only those; when they can't be told, the whole file still decides. Findings kept before this go to revalidate once if `semantic.yaml` changed since they were judged (it did since 0.7.0-rc.8, and so did `PREP_VERSION`), and follow the new rule from their next analysis.
- Kept findings that typed a number their own result holds now show it as that value: "You died 5 times." next to a query that counted 5 becomes `You died {n} times.`, reads the same today and moves with the next recheck. A number that matches no value, or two columns at once, stays "to revalidate". Dates, clock times, guide keys (`forever/alliance/30-40/01-hillsbrad`), file names and item or quest ids no longer count as numbers in any finding, new or kept; `` `3` ``, `#3` and `3/5` still do. On the 113 synthetic eval states, 627 of 2,202 kept findings are flagged instead of 772.
- A finding kept before the prose rule no longer goes to "to revalidate" for a level, top-N or threshold its own SQL writes: "At level 32 ..." next to `WHERE level = 32` stands, checked exactly like a new finding's declared constant (a number equal to the count it sits next to still doesn't). On the 113 synthetic eval states, 772 of 2,202 kept findings are flagged instead of 883; the rest type numbers their query never wrote. A level written only inside a string or a comment of the SQL no longer counts for new findings either, and `IN (30,31)` reads as 30 and 31.
- Taking a friend off the friends list stops their access at once (login, AI, uploads, install codes, and their public page and `/zogzog/` link within a minute) and deletes their data 7 days later instead of on the spot. Listed again within those 7 days, they're back with everything. `FRIENDS_PURGE_DAYS` sets the wait (`0`: at once), `wow-stats users delete <slug> --yes` skips it for a friend who asks, and `users list`, the admin overview and the start log show who waits and until when. A list that would remove every friend at once (`{}`, a wrongly empty render) is now refused and logged as `empty_list_refused`; `wow-stats users reconcile --allow-empty` or `FRIENDS_ALLOW_EMPTY=1` applies it. The privacy page says all of this with the install's own number.
- The page's numbers have one computation path, the semantic layer, and kills and quests say what they count. Before, when the layer failed, the page quietly counted its numbers again with its own formulas; now DuckDB and the layer are core dependencies (the shipper never installs the package, and the renderer image leaves them out), a failure keeps the last good answer marked out of date, logs one `"event": "semantic_failed"` line, and the full view's `/healthz` says `"semantic": "failing"` to alert on. The demo's page said 1,188 kills and 94 quests where `character_summary` said 1,262 and 99: both right, one without the level in play. The page now says "over the completed levels (levels 22-31)" and adds "Level 32 so far: 74 kills and 5 quests"; `character_summary` drops `kills` and `quests_turned_in` for `counts` with `completed_levels`, `current_level` and `including_current_level`, from the same metrics (`climb_kills`, `climb_quests` by `in_play`). A level without a Polestar split now counts the Recorder's records on both sides. Findings judged before show as "to revalidate" (`PREP_VERSION` 10).
- The knowledge base's jobs split into what needs a model and what doesn't. The daily watch now only checks upstream versions (the client build, Polestar, Questie) and lands them like Dependabot, with no model call. The model runs once a week (mode `review`, `meta` still works) and only on what a free check saw change: an official page whose text hash moved, a forum thread's new posts (not the whole thread), new news items, new community threads, and stale statements whose page changed since they last held. A quiet week makes no model call. The known statements go first in each page call, sorted and cached for an hour when three pages or more are read, and every call's `cache_creation_input_tokens` and `cache_read_input_tokens` land in the job summary. Before, nine daily runs re-sent the same ~50K tokens uncached on every page: about 1.4M tokens and 7 euros in one week.
- Route times come from Polestar 0.4.2.2, and every route to 60 is 16 to 25 hours shorter than in 0.6.1 (21 on the median run). The cut is Polestar's own: its 50-60 rebuild redid both factions' routes and swapped the 50-60 grind steps for quests, Mount Hyjal included; its own notes put the Horde at 106 hours instead of 121 and the Alliance at 115 instead of 130. A Gnome Priest's route goes from 109 h to 85 h, and levels 50 to 60 alone from 45 h to 23 h; levels 1 to 50 move by about an hour. So "ahead of the route" and "behind the route" read differently from 50 on. Findings judged on the old route show as "to revalidate" until the next analysis.
- The knowledge base's watch no longer refuses a version bump because main moved under it. The bump is deterministic, so when another PR changed the same files during the run (the test data, say), the job makes it again on the current main, gates it and lands that, up to twice; before, Polestar 0.4.2.2 sat refused on a fixture conflict. The versions lane is one script now, `tools/kb/versions.sh`, run by the watch and again on a moved main.
- The knowledge base's watch now takes a Polestar release whose route times, levels or gear numbers moved: Polestar is the source of truth. It still stops on a changed licence term, a renamed saved table, or an export or test-data generator that fails. It had refused the release with that 50-60 rebuild for its shorter routes.
- Your AI's `levels`, `zones`, `sessions` and the pace and counts in `character_summary` now read the same metrics as `query_metric` and the views, and so do the plan's inputs (each level's time and XP, the recent sessions, where the character stands now) and the analysis' time budget. Same answers on the demo data, with three exceptions: XP read without a zone of its own lands in the zone you stood in instead of "Unknown"; a zone's XP an hour divides by its exact seconds (one or two XP off before); zones with the same time are listed by name. New metrics: `zone_s`, `zone_visits`, `xp_per_zone_hour`, `ride_s`, `class_planned_s`, `guide_steps`, `flights`, the newest XP bar reading and snapshot (`bar_*`, `snapshot_last_xp_max`, `snapshot_last_zone`, `money_copper`, `bind`, `resting`), `level_now`, `level_max` and `session_records`. Without the Recorder, `levels` now sets each level beside the route for the class the character sheet names, where it used the median over every class.
- Your AI's SQL now starts from five ready-made tables instead of raw ones: `per_level` (played, wall clock, the longest silence, how much of the level the Recorder saw, deaths and deaths an hour, the route plan against your play, quests, gold), `per_session`, `per_zone`, `per_dungeon` and `per_slot` (what you wear in each slot, how it fits your spec, the best upgrade you can wear now and the "17% → 100%" numbers). Nobody wrote their SQL: each is the named metrics compiled at that grain, so a view says exactly what `query_metric` says. `list_metrics` lists them, `play_sql` and the analysis' schema put them first, the raw tables stay as the fallback.
- Deaths and dungeons read through the semantic layer, like the pages' numbers: the `deaths` and `dungeons` tools, the Overview's "on track" verdict and its death clusters, `sanity_check`, `next_moves` and the Dungeons page's trips (`dungeon_options`) count with `query_metric`'s metrics, no SQL of their own. Same answers on the demo and every test fixture, with one change: `deaths` now gives `by_level` for every death the layer can place at a level, not only for death records that carried one (the demo's carry none, so it was empty). New metrics for your AI: `deaths_above`, `level_gap_max` and `come_back_level` (deaths to creatures 3+ levels above you, and the level to come back at), each trip's phases (`trip_pickup_s`, `trip_travel_to_s`, `trip_travel_back_s`, `trip_handin_s`) with its XP, quests and quest money, a `run` on every record (the kills of one run) and a `per_trip` table for `play_sql`.
- Every answer now says what it stood on. The page, your AI's tools on one character, `query_metric` and `play_sql` carry one `coverage`: per source (Recorder, Polestar, gear and bags, quests, prices, Battle.net) complete, partial, unavailable or unknown, when it was last read, and for a missing one the one thing that brings it. The Recorder's gaps are exact: a finished level whose Polestar time (the game's own played timer) is longer than what the Recorder saw. The pages show it only where it changes a number: "The Recorder missed about 1h 10m of play (level 28): deaths from then aren't counted." under Deaths and on that level's last session in the journal, and "Equipment last read 5 h ago" when Battle.net's gear is older than one read.
- Gold, loot, rested XP, riding, gear, other players, prices, talent changes and dungeon groups now read through the semantic layer like everything else, with no hand-written SQL or tallies left in those tools: new metrics on the prep (`gold_per_online_hour`, `rested_per_kill_xp`, `looted_items`, `skill_rank`...) and four small store models (`players`, `prices`, `talent_changes`, `run_groups`) that only read what the store already holds for one answer and keep nothing. Two numbers move because the old code counted rows the metric excludes. The rested burn skips stretches with a dungeon kill in them, so the demo's 0.55 becomes 0.5, the rule it was built on. The gold rate only counts purse changes the Recorder has play time for, so a character whose Recorder started late gets an honest rate (about 4,200 copper an hour on the demo instead of 12,100) and mount ETAs move with it. Upgrade candidates now carry the inventory slot and paired weapon their gain was measured against, so the same trinket in slot 13 and 14 stays two rows; findings judged before show as "to revalidate" (`PREP_VERSION` 8).
- The `/zogzog/` link shows the same coverage lines as your own page (the Recorder's gap under Deaths and in the journal, the equipment's last read). The public page says "Equipment may be out of date." where your page says how old the read is, and never when or how long; its data holds that one state, with no time.
- Guide steps, the plan's step history and open quests, its kill XP share, last trainer visit and profession pace, and the brief's long breaks now read the semantic layer, like `query_metric`. Two more views: `per_guide` (time on each Polestar guide, its XP, steps done, skipped and jumped, Polestar's own step timer) and `per_quest`. Same numbers as before, except: `guide_steps` sums a guide's step times before rounding (a few seconds more, so 234% can read 235%) and names the zone of a step the record left blank; a quest handed in the same second its objectives completed no longer shows as still in your log (the demo's Willix the Importer); a quest the game failed is `failed`, and a quest you picked up before tracking started is in your open quests once its objectives are done. Findings judged before show as "to revalidate" (`PREP_VERSION` 9).
- The last hand-written SQL left the tools and the plan. The plan's review series (your level and online time at each XP reading, the sheets without the Recorder), where you stand in the route, your professions, the quests known done and what you already own now read the semantic layer, with the same answers on the demo and every fixture. New for your AI: a `progress` model you can ask by day, week or month (`progress_level`, `progress_online_s`), `professions`, `done_quests`, `position` (`route_next_step` and friends) and `first_looted_t`. A test now fails on any new SQL in the package outside the compiler, the prep build, `play_sql`'s executor and a short list of plumbing, each with its reason.

### Fixed

- Parts of the page still moved after it looked ready, on a busy computer: a section link could stop where you clicked it, a screen short of its section (Safari's engine stops a smooth scroll when content lands above it), and the Overview could draw twice and show its news empty in between. The page now marks itself busy until every answer is drawn and its fonts are in, a section link lands once the page is done, and only the last Overview asked for draws. The help page waits for its fonts the same way.
- A tab clicked while the page was still loading was lost: the tabs only listened once the page's config had come back, so the page stayed on Overview. They listen from the start now.
- A section's "Missing:" line was gone from the page until the next frame each time the section redrew (the gear advice landing in its panel, the minute's refresh), and anything that read the page in between found the section without it. The line is now put back before anything else runs.
- On `/zogzog/`, a section link clicked before the gear advice came in ended a screen or more above its section: the advice lands above every section after the page shows and pushed it down, and WebKit stopped its smooth scroll where it was. The page now follows the section until everything is drawn or you scroll yourself, as a browser does for a link it follows itself. The same goes for the Overview's and the timeline's links to a section, on every page.
- A browser that left before its answer was written (a closed tab) showed in the server's log as a bug: "error on /api/...", then a 500 written to the same closed connection and its traceback. Nothing went wrong on the server's side; it now just drops that connection.
- Pages, your AI's tools and the nightly recheck spend about 40% less CPU. The semantic layer compiled every question again (about 50 ms each, and a page asks dozens), and each analysis query process compiled the views per grain again at start (a second each). A question's SQL is now compiled once per shape and column types, the values bound as before, and the query process takes its parent's views. Same SQL, same answers. The CI test job, which had started hitting its 20-minute limit, takes about a third less.
- The `ui` process no longer grows with the number of characters and shippers. Each character's analysis workspace (the prep your AI's SQL reads, with its DuckDB query process) stayed open until a restart: about 20 characters held 4-5 GB. Now one closes after 15 minutes unused (`ANALYSIS_WORKSPACE_IDLE_S`) and at most 6 stay open (`ANALYSIS_WORKSPACES_MAX`), the least recently used going first, never one a call is using; the next call rebuilds it with the same answers, a few seconds slower. Uploads are read whole, so at most 4 run at once (`INGEST_CONCURRENCY`); one more waits up to 10 seconds (`INGEST_WAIT_S`), then gets a 503, and the shipper keeps that file in its spool for its next run, 5 minutes later. `/healthz` counts both: `analysis_workspaces`, `analysis_workspaces_held`, `uploads_running`, `uploads_waiting`.
- A finding's text can no longer say a number its query didn't give. With 5 deaths on record, "You died 3 times." next to `SELECT COUNT(*) AS n FROM records WHERE kind='death'` was kept and shown beside the right row, because numbers up to 100 were allowed in the text (an outside review). Now everything the query measures is a placeholder the server fills from the result (`{n}`, `{played_s:dur}`, `{rows[1].zone}` for a later row), when the finding is kept and again every night; any other number goes in the finding's `constants` with its kind (a level or top-N written in the query, a game rule with a cited KB document, a patch...). Findings kept before keep their text; one that types a number nothing binds shows "to revalidate" until the next analysis. Each finding now says when it was last checked, and the page and `play_analysis` say how the nightly recheck works. That recheck also ran for the owner only: your friends' findings were never checked again. It now runs for everyone on the server, one person at a time, with no model.
- The knowledge base's daily watch could record an addon release or a client build it never checked. After the bump checked Questie or exported the class reference, the accept step asked GitHub or wago.tools again and recorded whatever was newest then, so a release out in between skipped the contract check; an addon whose release couldn't be read was passed over without a word and then accepted on a later read. The bump and the export now hand over what they checked, and the accept records exactly that: a release out meanwhile waits for the next run, an unreadable one stays pending with the reason on its issue. Polestar already worked this way (`--release`), and the accept now never reads upstream for any kind.
- The knowledge base's weekly review could mark a forum post read that it never got. A thread known at 20 posts got a 21st; the topic loaded, post 21 answered 503, the pass found no new text, called the thread read, and the accept step fetched the thread again and recorded 21 posts. Post 21 was never read and the next watch saw nothing to do. A failed fetch now leaves the page pending (a deleted post, 404, still counts as nothing to read), and the accept records the version the model read, handed over from the pass, never a fresh fetch, so a post that lands while the model reads waits for the next run. The same holds for the news pass (a blue post that failed to load holds the feed there, and a batch the model stopped on isn't read), the guides and re-verified pages (a failed fetch moves no hash), and the community corner (Reddit searches the model never ran aren't recorded as run). Found by an outside review.
- Your AI couldn't save a finding on the ready-made tables it's told to read first. `SELECT COUNT(*) AS n FROM per_level` returned its rows and the judge still answered "the query reads none of the character's tables", on all eight `per_*` tables: it knew the raw tables and the `sem_*` views by name, not these. And a `per_slot` finding judged under Holy stayed "checked" under Shadow while the scoring alone moved its upgrade gain, because the definition check had its own list of gear tables. One resolver (`semantic.reads`) now says which tables any table or view stands on, and the coverage, the judge and the definition check all ask it, so a new view is covered the day it's declared.
- Your AI's `gear_options` now says the zone the character is in now (the same as `character_summary` and `gear`) and marks each option there with `in_current_zone`, like `gear` already did. Without it, asked for the quest upgrade in the current zone, Claude Haiku read the zone off `sessions`, found three in Arathi Highlands where `gear` lists one, and picked the wrong one about one run in ten. `make eval-mcp`'s question now asks for the biggest of the three and its expected answer is computed over both tools.
- Your AI's SQL now has the next guide step: `route_position` (one row) holds the step to do next by the rule the plan and `next_step` use, and `play_sql` points to it. Polestar falls back to an earlier step at login, so the newest step record can be behind: Claude Haiku read it and answered step 45 where `next_step` says 66, about one run in ten of `make eval-mcp`. The rule moved from the plan into the analysis database, so both read one row.
- A player who has just started no longer breaks your AI's tools. With one XP record and no `xp_gained` the store answers its sums as "NaN", and `zones` failed on it. Every typed tool now has a test on a nearly empty store (one session, one XP record, no level-up, no death) and must answer without an error or a NaN; the start page's event counts and the setup report's saved-character count read "NaN" and "Infinity" as no number too.
- A character the Recorder never saw (Polestar or Syndicator only) got the median route time over every class for each level, not its own class's: the analysis knew the class from the character sheet but the level table only looked at Recorder sessions. It reads the sheet too now. Findings judged before show as "to revalidate" (`PREP_VERSION` 7).
- What to equip next no longer needs SQL. The analysis brief named a worn item that fits your spec badly (a Shadow circlet on a Holy priest) but not what to wear instead: the best head pieces for Holy sat in a table only `play_sql` reached. Each item the brief lists now carries its slot's best three upgrades you can wear now, said as the page says them ("17% → 100% on your head"), where to get each and the Wowhead pages. Your AI can ask for any slot through `query_metric` (new `upgrades` and `worn` models). The `gear` tool also scored the gear for your add-on's spec while the page and every other tool used the spec you set (`WEIGHTS`); it uses yours now, and says how each worn item fits it. Findings judged before show as "to revalidate" (`PREP_VERSION` 6).
- The knowledge base's daily watch never took the Polestar release with the 50-60 rebuild. Polestar's data notices list each source's revision and how many names it took, both move with every data build, and the watch read that as a licence change. It now skips those lines and still refuses any changed term. The watch also drops a model-written record that would fail the KB checks before it reaches the PR (listed under "Dropped"), runs the test suite the way CI does, and stays with its PR until it merges, rebasing it when main moves; a PR that doesn't merge ends the run red.
- The analysis sometimes found something and never said it: a lane answered "Wetlands has eight deaths" in its note and proposed no finding, and a note never reaches what you see. An answered question now has to rest on a finding (an observation when there is nothing to act on): the lane goes back to your AI once to propose it. The server's own runner also stopped a run after a model asked "continue?" three times while it was still working; any tool call now restarts the count, with 8 nudges a run at most. And the synthesis could drop a verified finding just by not listing it (Claude Sonnet left out "Almost half the deaths are in Wetlands" without a word): a finding now leaves only when the synthesis says why.
- A light check of the MCP tools (contributors only): `make eval-mcp` asks Claude Haiku ten questions about the demo character with one exact answer each, computed from the demo data, through the MCP tools alone, and grades the answers without a model. About a minute on a Claude Code login; it flags any answer found only through `play_sql`.
- The analysis evaluation (contributors only): `--client kind:model` runs several models side by side (`claude:claude-haiku-5-5`, `server:gpt-6-luna`...), each server model with its own cap, now $12 by default, and priced as itself (a model named on the command line got gpt-6.1-sol's prices). A scenario most of them miss is flagged. The evaluation is an optional tool, not a release gate.
- The analysis evaluation (contributors only): every run of a batch goes at once, each with its own server, client and folder; each scenario gets 20 minutes, not 10, and reports its minutes and tool calls per tool even when cut; `--repeats` runs each scenario N times and a scenario passes at two runs of three; `--client server` runs the server's own analysis runner under a per-batch spend cap (`--max-usd`). The `recorder_off` check now reads what a finding means (the Recorder missed that stretch) instead of one wording. Two more grader false negatives found by the first release eval are fixed: a finding made from a metric is re-run as the server rechecks it, and a finding that faults the off-spec circlet no longer counts as praising it.
- Shipper tests pass on a Mac with the Polestar client installed: they read that machine's real client data (a leak between tests) and one asserted on `os.fsync` where macOS uses `F_FULLFSYNC`. A test now runs the real `F_FULLFSYNC` on a file and a directory on macOS; the shipper code needed no change.
- On macOS the shipper's flushes now use `F_FULLFSYNC`, which empties the drive's write cache; plain fsync there doesn't survive a power cut. A filesystem that refuses it gets plain fsync.
- A published page with no 3D model for a character (the publisher ran without the 3D) showed "No 3D model yet: 404 Not Found." on the Equipment panel, over a "View in 3D" button that could only fail. It now shows the picture alone, no button. Any other failure to load the model reads "The 3D model didn’t load: reload the page to try again.", with no status code.
- A source that sent nothing read as 0. `deaths` and `character_summary` said 0 deaths for a character without the Recorder, the journal's estimated logouts carried 0 deaths, and Back in time said "Deaths 0" at a level the Recorder never saw. They now say unknown: `null` for your AI, "not recorded" on the page.
- The shipper gave a Recorder record its zone, a guide step its time and a session its login from what that one run had read: a run that started mid-session gave its first records no zone and called them a login. It now carries the zone and step over from the chunk before, so the events are the same however the runs split the chunks.
- `play_sql` and `query_metric` said `more: false` on an answer cut at its size limit. The MCP's `sessions` cut its list without saying so and still described a 20-minute session rule (it is 330 seconds).
- When the data store failed, `route_reference` answered for every side without saying the character's couldn't be read, `talent_changes` asked a player who has WoWSims Exporter to install it, and `dashboard_refresh` showed no timer. Each now says what it couldn't read.
- A flight that took off in one shipper run and landed in the next had no time in the analysis: the shipper only timed a flight whose landing it read in the same run. The server now times every flight from its stored landing (the game's own seconds in the air when the Recorder has them), for the page and the analysis alike. Findings judged before show as "to revalidate" (`PREP_VERSION` 3).
- When Battle.net's store (vm-wow) didn't answer, the page and your AI said the character hadn't been read yet: "No talents known yet", Legacy points unknown because "Battle.net hasn't read this account's characters", coverage `unknown`. They now say the store didn't answer, and coverage says `unavailable` as of the last read the server saw.
- `/ingest` stored the part of an upload that arrived when the shipper was killed or the connection dropped mid-upload, if it ended on a whole line, and answered 200 to nobody. It now refuses an upload shorter than its `Content-Length` and stores nothing of it; the shipper sends the whole file again.
- The shipper flushes its spool and its `state.json` to the disk before renaming them in place, the spool first, and keeps the previous state as `state.json.prev`. A power cut used to be able to leave a short `state.json`; the shipper then started over from nothing and sent snapshots it had already sent (the roster, Questie) again with a later time, so the server dated them days late. It now goes on from the previous state.
- Snapshots (gear sheets, bags, quest sets, character sheets) are picked by one rule everywhere, the page, your AI's tools and the analysis: a snapshot with an exact time before one dated only by an archive commit or the shipper's clock, then the newest, then the same tie-break whatever order they arrived in. Before, an archive copy with an approximate later time could replace the sheet you really wore, and two sheets on the same second gave a different answer depending on which arrived first.
- The same bags or quest set seen again later (the game rewrites the file at every logout, a run after a lost `state.json`) erased when it was first seen: a quest reward in your bags since Tuesday could read as first seen on Friday. Each observation is now kept.
- A partial snapshot no longer erases what an earlier one saw. The shipper leaves the bank out when Syndicator never saw it (it sent an empty bank), and the equipped items out when Syndicator doesn't know the character (it sent none); the readers then take them from the last snapshot that had them, and the money from the last character sheet that had it. A bank never seen reads unknown, not empty. A snapshot the shipper had to date with its own clock says so (`at_basis: "run"`).
- After an exporter restart, a first Battle.net read that failed half way (a 503 on the equipment) left the character with no Battle.net data at all until the next full read, 2 hours later: no gear, no talents, no look. The pages now keep the last complete read (still inside vm-wow's 2-day window) and say how old it is. Nothing new is stored.
- Back in time counted a death on the second you dinged in both levels. It counts in the new level only, as the deaths by level already did.
- Your AI's `sessions` left out a dungeon you entered, or a player you grouped with, on the session's very last record. The page had them.
- Without the Recorder, the page and the `/zogzog/` bundle said 0 deaths. They now say unknown (`null`), as your AI's `deaths` already did; the page still reads "No deaths recorded" with the Recorder's switch.
- One character whose store read failed stopped the nightly recheck for every character after it, and the night counted as done. The others are rechecked now; the failed one keeps its last answer, and the night ends in an error.
- A finding judged under another `WOW_TIMEZONE` (or session gap) is marked "to revalidate", like one judged under another semantic model: its hours and days meant other hours.
- Changing `WEIGHTS` (Holy to Shadow) made the nightly recheck count the same play as new play: findings got more weight and a "seen" more without a single new event. A finding on your upgrade candidates is now "to revalidate" when the spec your gear is scored for changes, the others stay as they were, and only new events from the game add weight. Proposing a finding again after a prep change no longer adds weight either. Some findings on upgrades show as "to revalidate" once after the upgrade.
- After ten or more partial snapshots in a row (a week of runs with Syndicator's bank cache lost, say), the page and your AI lost the equipment, the bank and the money, while the analysis still had them: they only looked at the newest 10 snapshots. They now find, for each part, the newest snapshot that has it, however old, and say when that was: the hero line's money shows the time of the sheet it came from, and `coverage` lists each part's time under `gear` and `polestar`.
- With an archive for older days (`VL_ARCHIVE_URL`), an archive that didn't answer gave a shorter history without saying so: the page and the analysis counted only the recent days (1 death of 2) and still called the Recorder complete, and the server dropped the older days it had already read, for up to 10 minutes after the archive came back. A read that needs the older days now fails with an error that says the archive didn't answer, nothing already read is dropped, and everything is back as soon as the archive answers again.
- A nudge resting on a finding "to revalidate" stayed in "What to do" on the page, in your AI's answers, in session plans and on the shared page. It now waits with its finding ("1 step is on hold until the next analysis judges its finding again.") and comes back once the finding is judged again. The same goes for a finding marked doubtful or dropped.
- Deaths "Per level" divided every death the Recorder saw by every level Polestar knows, so a Recorder switched on late made it far too low (0.25 for a character dying once a level). It now counts only the levels the Recorder saw whole, on both sides, and says how many: "1.0 over 1 level recorded whole".
- `--replay` stopped at "no WTF folder" and sent nothing on a computer without the game (not installed yet, or moved), although it only reads `sent/`. It now runs without the WoW folder.
- Your AI's `players` gave a different top 20 on each call over the same events when players tied (met as often, on as many days): the store's rows come in no set order. Ties now go to the one seen last, then by name.
- The play analysis read a three-week break as a slow level, and a Shadow head piece on a Holy priest as fine: both facts sat in columns your AI had to think of joining. The analysis tables now give each level its calendar time, offline time and longest silence beside its played time (new metrics `offline_s` and `offline_share`), and each worn item its score, share of the slot's best and fit for the spec the gear is scored for. `analysis_brief` lists the levels with a silence of three days or more and the worn items built for another spec or under 25% of their slot's best, and its finding rules say to weigh both before judging pace or gear. Findings judged before show as "to revalidate" (`PREP_VERSION` 5).
- Your AI's `zones` failed ("cannot convert float NaN to integer") when the XP records of a zone carried no XP amount: the store answers a sum over nothing as `NaN`. Every number read from the store now takes `NaN` as no number.
- `--replay` sent nothing from a `sent/` file whose last part a crash had cut short, not even the whole parts before it, and still exited 0. It now sends every part that reads whole, names the damaged file and how many bytes it couldn't read, and exits 1.
- After a power cut, the shipper could lose events: it flushed the spool and `state.json` before renaming them, but not the renames themselves, and never flushed the copy in `sent/`, the spool file shortened after each upload, or a downloaded update. Each now reaches the disk before the next step counts on it (on Windows, the renames rely on NTFS: Python can't flush a folder there).
- `--reextract` ended with a normal run that moved `state.json` on, although the restore keeps a record of its own. The next background run then skipped play that only the restore had sent. It now leaves `state.json` exactly as it was; the background run after it carries on from there.
- The server's outbound URLs (wago.tools' tables, Wowhead's icons) now take only values of a strict shape: an icon name from a request, a build from wago.tools' answer, a table from a fixed list, each checked whole and quoted before it goes in. `fetch` reaches only the fixed hosts, plus `MODEL3D_WAGO_URL` and `ICON_URL` when you set them. An icon name ending in a newline used to pass the old check (CodeQL #42).

## 0.7.0-rc.8 (2026-11-21)

What 0.7.0 brings over 0.6.1, in short. Every change is below, one
release candidate at a time.

**For players**

- Gear says how far each slot is from its best in slot (BiS): a badge on
  every item icon, orange for BiS, purple from 85%, blue from 50%, and
  "70% → 91% on your chest" on every upgrade, dungeon drop and quest
  reward. The upgrades come slot furthest from BiS first.
- The paperdoll's picture is a still of your own 3D model, drawn by the
  server's renderer. Blizzard's armory renders are gone: they could show
  another player's character.
- "View in 3D" draws your character from your own game files: a weapon in
  each hand, pauldrons on the right shoulder, eyes with their colour.
- A quest you finished counts as done everywhere, even with the Recorder
  off: the whole gear and bags history, every Questie or Altoholic save,
  the rewards you hold, and what Battle.net says you wear.
- New dungeon loot (The Drowned City's) gets its stats from your own
  game's cache.
- Talent tooltips show the game's numbers: the one for your rank, and
  the ones another spell holds (Spirit Tap's Spirit and its 15 sec).
- Battle.net fills what your addons don't send, every 2 hours.
- Other players' names, realms and game ids stay on your PC unless a page
  uses them.

**For your AI**

- `dashboard_refresh` refreshes "How you play" with your own AI, for the
  character whose analysis is the oldest. It never starts a run on the
  server and costs the host nothing.
- The connector's login asks which account to use and, when the host set
  it up, can send you straight to Battle.net.
- Named metrics (`list_metrics`, `query_metric`) and `play_sql` on DuckDB.
  A finding's query must read your play history: a constant is refused.

**For hosts**

- The server can run the play analysis itself, for friends who never ask
  their own AI: Anthropic, OpenAI or any OpenAI-compatible endpoint,
  through workload identity federation or a key file, with a monthly cap.
  It runs for a character once it has 10 hours of play since its last
  refresh (`ANALYSIS_STALE_PLAYED_HOURS`), and on nothing else.
- `WOW_OWNER_SUB` takes a list of accounts. A friend listed without a name
  gets one from their BattleTag.
- One-button releases, signed shipper updates, the image on Docker's
  hardened Python. After 0.7.0, a knowledge base refresh goes out as a
  patch release by itself.

### Upgrading from 0.6.x

- 0.6 shippers update themselves within 6 hours of the server moving to
  0.7.0. Nothing to reinstall.
- Pictures need the renderer now: `RENDER_URL` on the publisher and
  `RENDER_FROM` on the full view (docs/reference/environment.md). Without
  them the paperdoll shows the silhouette and the 3D toggle.
- `PROFILE_INTERVAL` defaults to 7200 (it was 86400) and picks clock slots.
- `ui-public` with several people takes `USERS_URL` and
  `ANALYSIS_SHARE_TOKEN_FILE` to follow Settings.
- Lines stored before 0.7.0 keep what 0.6 sent about other players:
  docs/contract.md, "Stored before 0.7.0", lists the filters that find
  them.
- Building from source needs `docker login dhi.io` once (a free Docker Hub
  account). The released images pull as before.
- Findings kept before this change have no manifest. The first nightly
  recheck runs each one once on the new build: one that still holds is
  carried over (it gets the manifest and a note, "Checked against 0.7.0
  data, first judged under 0.6."), one that doesn't fades as usual and
  shows "to revalidate" until the next analysis proposes it again.
- The server's own analysis stays off until you configure a provider;
  `ANALYSIS_AUTO=off` keeps it off with one.
- The exporter's profile series carry a new `snapshot` label, plus
  `wow_character_snapshot` and `wow_character_part_refreshed_timestamp_seconds`.
  Your own queries on vm-wow see each series twice for 2 days after the
  upgrade (with and without the label); the pages pick the newest.

### Docs

- Every page checked against 0.7.0's behaviour: the server's own analysis
  and what it sends where, `dashboard_refresh` on your own AI, the BiS
  badges, the picture, owner aliases, BattleTag names, quest completion,
  the connector's account picker, the knowledge base's patch releases.
  Screenshots retaken on the demo character.

### Added

- A seeded evaluation of the play analysis, for contributors: `make eval-analysis` runs the whole analysis with a real MCP client (Claude Code by default, any OpenAI-compatible endpoint by config) on five synthetic histories with a known effect injected (a death spike in one zone, four unrecorded evenings, a three-week break, a wrong-spec item, and a healthy control), then re-runs every kept query and grades the kept lines against the truth. Not in CI: hosted CI has no client. [docs/evaluation.md](docs/evaluation.md).

### Changed

- The nightly recheck runs a finding only under the definitions it was judged with. Each analysis build now keeps a run manifest (the play it saw, `PREP_VERSION`, a hash of the semantic model, the reference data's versions, timezone and gaps, build time, freshness) and each finding the id of its own. When the prep version, the semantic model or the reference data changed since, the finding shows as "to revalidate" on the page and in `play_analysis`, stays out of the checked count, and `analysis_brief` lists it for the next analysis to judge again. Before, the same SQL could pass on data that meant something else.
- A finding kept by 0.6 is carried over once instead of waiting "to revalidate" until the next analysis, which for a character who rarely plays could take weeks: the first recheck runs its SQL on the new build, and if it holds it gets the new manifest and a one-line note on the page and in `play_analysis` ("Checked against 0.7.0 data, first judged under 0.6."). No weight is gained for it. One that fails fades as before.

### Fixed

- An item said its gain three ways: "17% → 82% on your head" on the Overview, "▲ 17% → 82% at hand" on the paperdoll, "HEAD 17% → 100%" in the Upgrades list and "(0% → 100%)" in Back in time. Every place now says "17% → 82% on your head" (Upgrades in both views, its comparison, Back in time, the moves, the Dungeons panel), and the paperdoll says "17% → 82% with the best at hand" under the slot. Your AI gets the same words as `line` on each item of `gear`, `gear_options` and `dungeon_options`, and in the plan's gear lines. An empty ring or trinket slot no longer offers the one the other slot already wears.
- A Battle.net refresh that failed half way (a 503 on the equipment) marked the whole character fresh while its gear was hours old. Each call now keeps its own time and the character reads "as of" the oldest. A talent dropped in a respec or a slot emptied also lingered on the pages for up to 2 days; they now go with the next refresh.
- A minute with more events than one read holds (5,000) was read once, cut at the page, and stayed cut: the cache never went back for the rest. It's now read by the second. More events in one second than a page gives an error that says so ("no answer rather than a partial one"), never a partial history.
- The backup guide's restore didn't restore: `--backfill` reads the archive against `state.json`, which already lists every record sent, so an emptied server got no Recorder record back (21 of 21 missing in the test). Two new shipper flags do the restore. `--replay` sends `sent/` again as it went (same ids, same fields) and writes nothing on the PC. `--reextract` reads the whole WTF archive again with a record of its own, never `state.json`. `--backfill` keeps its meaning: what this PC hasn't sent yet. The archive's `_capture.json` also dates each character folder, so a re-extraction brings back the characters Polestar doesn't track as they were sent.
- A re-extraction from the WTF archive (`--backfill`) dated Questie, DataStore and Syndicator snapshots at the time of the re-extraction, because git keeps no file times: a Questie save from 17 Nov came back as seen the day you ran it. Each archive commit now carries `_capture.json`, the files' times as the live run read them, and a re-extraction puts them back. Commits from before it are dated by the commit and say so (`at_basis: "commit"`); quest evidence from those reads "by <day>" (docs/contract.md, "Times").
- A ring or trinket line could start from the other worn ring's share: the paperdoll read 40% and 34% for the two rings, and every ring upgrade said "40% → …" though it replaces the 34% one. The doll measured the stronger worn ring against the best item left and the weaker against the next, so the weaker could read the higher share. The best item left now goes to the slot it replaces (an empty one, else the weaker worn), the stronger against the next, so the weaker always reads the lower share and every line starts from it. The stronger ring or trinket can read a higher share than before, and only the best ring left reads 100% going into the slot it replaces (the second of the best two reads its share of the best).
- Your AI scored the gear for the spec your add-ons pick even when the host set `WEIGHTS` for that character: `gear_options`, `dungeon_options` and `next_step` could say Shadow while the page said Discipline, and whichever asked first decided what the other got for two minutes. The MCP now reads the same settings as the page, and the planner keeps one answer per spec.
- `query_metric` compared the route plan of levels you never timed: `vs_route` and `over_route_s` added the level in play's plan (no split yet) to the planned side only, so one finished level on plan read 0.5 and 100 s ahead. Both now read whole splits with a planned time on both sides; `planned_s` on its own is still the whole target.
- One logout snapshot gave a money change of 0. `gold_delta_copper` is now empty below two snapshots with money at different times, and a `gold_delta_copper_evidence` column says how many there were (0: none, 1: not enough).
- `query_metric` with a `limit` said `more: false` when there were more rows. The query now asks for one row past the limit.
- Each metric in `list_metrics` says how it adds up (`aggregation`), what its time is (`time_meaning`), where the number comes from (`evidence_basis`), and, when they apply, the rows both sides read (`eligibility`) and the observations it needs (`min_evidence`). The last two are enforced, not just printed.
- Time per zone no longer depends on how the shipper happened to read a session. It set a zone's time from the chunks it had seen so far and never sent the record again, so a zone read mid-session kept 5 s where the whole session gave 306 s. The server now works the time out from the stored records (to the next zone record, else the end of the session) for the zone table, the journal, the level snapshots, the MCP's `zones` and `sessions` and the analysis' `spans`. Nothing to rebuild: the old records read right as they are.
- Two Recorder records at the same second follow each other by chunk and record number, not as text: record 10 sorted before record 2, and the earlier of two zone records took the later one's time in the analysis and the zone tables.
- Findings judged before these two fixes show as "to revalidate" (`PREP_VERSION` 2) until the next analysis judges them again: the analysis' zone spans and the order of same-time records changed under them. Findings kept by 0.6 (no manifest) are carried over once as above, on the new prep.
- After a query ran out of memory, the next one could fail with the same "more memory than a query may use" error on a two-row answer: the query process that hit the cap answered, then crashed on a later query (4 runs in 20 on x86 Linux). A process that ran out of memory now answers that query and is replaced before the next one.

## 0.7.0-rc.7 (2026-11-21)

### Added

- "How you play" says when the analysis ran and who ran it, under its heading: "As of Thu 19 Nov, by the server." or "by you." when your own AI did.

### Changed

- The Dungeons panel's drops and quest rewards say the Overview's item line, "59% → 100% on your wrist" (plus "at level 36" when it can't be worn yet), instead of a bold share, an "empty slot" note and a slot chip. A dungeon's "Gear a clear" says the chance a clear drops one of your upgrades ("17%: chance one of your 3 upgrades drops") instead of "+19.8", a points scale no item line uses any more. The Overview's place groups count upgrades the same way ("2 upgrades you can take now", "31% chance one of your 3 upgrades drops", "34% chance your upgrade drops", "2 upgrades for 4g 10s in all"), and the meta's gear bar says "of what the best gear for your level gives" instead of a count of points.

### Fixed

- The Dungeons panel and the Overview's quest rewards read about a third of the paperdoll's BiS share ("12% → 18% on your chest" next to a doll at 39%). The planner took the character's level from the newest Recorder event with a `level`, and a kill's level is the creature's: a level-33 character who last killed a level-55 guard got BiS from 20 levels up. Only a ding, a session record or Polestar's sheet set the level now. The planner also scores from the paperdoll's own inputs (Battle.net's talents and worn stats, the auction house) instead of its own copy, so each worn slot has one BiS share and every item line on the Overview and the Dungeons panel starts from the badge the doll shows (the MCP's `next_moves`, `next_step`, `gear_options` and `dungeon_options` too).
- A talent whose number grows with its rank showed it as 0: Spirit Tap 5/5 read "Gives you a 0% chance to increase your Spirit". Forever keeps those numbers in a per-rank curve (wago.tools' `TraitDefinitionEffectPoints` and `CurvePoint`), and the spell itself says 0. The talent frame now reads the curve for every talent that has one, in every class and the Legacy trees: Spirit Tap says 20% at 1/5 and 100% at 5/5, and a talent not learned yet shows rank 1's numbers. The cached talent catalog is rebuilt once.
- Talent tooltips no longer show "?" for a number that lives in another spell, a duration, the stacks or a formula. Spirit Tap read "increase your Spirit by ?% for ?"; it now reads "by 100% for 15 sec", and Improved Scorch "by 3% and lasts 30 sec, stacking up to 5 times". The catalog reads the spells a description names (`$15271s1`) from the same wago.tools tables, plus SpellDuration, SpellAuraOptions and SpellRadius, and works out `${$s1/-1000}`-style formulas. A number only the game client knows (your spell power, your level) is left out with the words that carried it: "Shields up to ? damage" reads "Shields damage". "Your next 1 spells" says "spell". The cached catalog is rebuilt once more.
- The nginx kit refused the 3D view's HD character models (17 to 28 MB) with a 413: it capped the whole full-view host at 8 MiB. `/install/assets/` now takes up to 48 MiB, the server's own limit; `/ingest` and the rest keep 8 MiB.
- The compose kit's `exporter` passes `PROFILE_CHARACTERS_URL` from `.env` and reads the share token from `ui-state` (read-only), so friends' characters get Battle.net's copy without a `compose.override.yaml`.

## 0.7.0-rc.6 (2026-11-21)

### Changed

- `dashboard_refresh` runs on the client: the calling AI does the analysis itself, with the same flow as `analyse` (analysis_brief, the passes, analysis_submit), for the character whose analysis is most out of date. It starts nothing on the server and costs the host nothing; it used to queue a run of the server's own model, and the owner's Claude calling it spent the lab's OpenAI money. Its answer is `analyse`'s, plus `do` (the one line to follow), `then` (the other characters to refresh) and `server_automatic_refresh`: the timers, budget and last try of the server's automatic refreshes, which stay for players who don't refresh themselves. No MCP call starts a server run any more (and /admin never had a button for one); the accepted synthesis resets the character's timer like any refresh. The tool is now read-only and no longer open-world.
- Every item the page shows (the Overview's upgrade and dungeon cards, the Dungeons panel's drops, quest rewards and what you already have, the gear advice and its comparison, past levels' best upgrades) carries the paperdoll's BiS badge on its icon, in the same colours, and says what it changes as the slot's share of BiS with what you wear, then with the item: "70% → 91% on your head" ("empty → 91%" for an empty slot) instead of "+32.0 points (11% of your gear)". Rings and trinkets count against the weaker of the two worn, weapons as a whole setup. An item with nothing to measure against (a one-hander scored alone, a random-suffix item worn) has no badge and keeps its points. The MCP's `gear`, `gear_options`, `next_moves` and `dungeon_options` items carry the same `bis_pct`, `bis_pct_worn` (null for an empty slot) and `delta_pct` (the difference); `gear` drops `share_of_bis_pct` for them.

### Fixed

- The analysis' judge accepted a finding whose SQL read nothing: `SELECT 3 AS n` with "You died {n} times." was kept with 3 while the records held 5 deaths, because a constant re-runs to the same value every time. A finding's query (and a clash's reconciling query) must now read the character's play history; a constant, a CTE of constants, `range()` or a read of the documentation tables alone is refused with why, and the refusal points to `query_metric` for counts like deaths. A kept finding with such a query fades on the next recheck. This closes that hole only: a query that reads a table can still compute the wrong thing.
- `query_metric` with metrics from three or more models (say `run_s`, `played_s`, `online_s` by level) no longer splits a level into two rows when the first model has no row for it (dungeon runs cover a few levels only). Each model now joins on the keys of all the models before it, so every order of the metrics gives the same rows.
- An upload the store refused (VictoriaLogs down or answering an error) no longer counts as one: `/ingest` answers 502 as before, and now leaves the person's first-event mark, their last upload in /admin and the day's upload budget as they were. Those three are set only once the store has the lines.
- A gear sheet worn again no longer erases its earlier occurrence: outfit A, then B, then A again showed B, A in the gear history, and a level played in the first A had no sheet. The shipper now names each sheet by its content and the time it was read (`gear:<char>:<hash>:<epoch>`), and the server keeps every occurrence; a resend of the same line still counts once. Sheets from older shippers (`gear:<char>:<hash>`) are told apart by their time, so the history already stored comes back whole without a shipper update.
- The nightly recheck raised a kept finding's weight (and its "seen N×" tag) every night, even when no play had been added: three nights on the same data took a finding from 1.0 to 2.5. Still applicable and better supported are now apart: a finding that holds gets `last_checked`; its weight, `confirmations` and `last_confirmed` move only when the play history changed since its last support (`support_mark`). Proposing the same finding again on the same data adds nothing either. The recheck's log line and run record count `still` next to `confirmed`.
- `query_metric` didn't count in the analysis run's bookkeeping: no query counted, and a table read only through a metric stayed "untouched", so the coverage round asked about it again. `play_sql` and `query_metric` now share one bookkeeping: both count as queries, and a metric's semantic-layer view counts as the prep tables (and columns) under it.
- A server analysis run that didn't finish put back the character's files from its start, erasing anything the player's own AI had written to the same character meanwhile (a finding it proposed, its run's progress). The server run now watches who else writes that character's analysis while it runs, in its process or another one (the nightly recheck runs as a child process, and `wow-stats analyse` can be run by hand): every write takes a lock on the character's folder and moves a revision kept there (`revision`, `.lock`). It rolls back only when nobody else wrote, and otherwise leaves the files alone and ends its reason with "not rolled back".
- The README, the landing page, the FAQ, the architecture and MCP pages said no model runs on the server and your own assistant does all the thinking. Since 0.7.0 a host can also have the server run the play analysis itself, with an AI provider they configure, once a character has `ANALYSIS_STALE_PLAYED_HOURS` (10) of play since its last refresh. Those summaries now say who processes what and when, like the privacy pages; the in-app Privacy page gives the host's hours and says your AI never starts a server run. Kept findings are described as checked against their saved query (which you can read), not as proven. Also: the data sources table had "quests done" from Questie or Altoholic only, with no API (the Recorder, rewards held and quest chains count too, and Battle.net has the list but isn't read), and the security notes still had S6 open (the repository is public with a ruleset on main).

- Gear (the page and the MCP `gear` tool) no longer offers a quest's reward again once the reward that proved the quest done is sold or replaced: it read only the newest sheet and bags, the planner the whole history. Every gear and bags sheet now counts, as one answer per character for Gear, the Overview, `next_moves`, `sanity_check`, the planner and the Dungeons panel. What Battle.net says the character wears now counts too, everywhere (the only proof for a friend without Syndicator): read live, after the history and only adding quests, never kept past the readers' short caches nor put in the analysis' database; over MCP only when the person lets Battle.net data reach their AI.
- The in-app Privacy page said the server runs the play analysis itself whenever an AI provider was configured, even with `ANALYSIS_AUTO=off`, when no server run ever starts. It now says the host configured a provider but turned the server's own analysis off, and that nothing goes to it.

- Gear, the Overview, next steps and the MCP read only the newest 20 quest-addon snapshots, while the planner read them all: a quest only an older Questie or Altoholic save listed (DataStore's saves lose different low bits each time) was done for the planner and not done everywhere else. Every reader now reads every snapshot. Working the list out is also about 7 times faster (1,000 snapshots of 800 quests: 1.7 s before, 0.2 s now), for the planner too.

## 0.7.0-rc.5 (2026-11-21)

### Added

- `WOW_OWNER_SUB` takes a comma-separated list: an owner who signs in with two accounts (the usual one and one linked to Battle.net) is the owner with both, on the web, over MCP and on /admin, with one set of data and one analysis timer. A single sub works as before. A sub in both this list and the friends list is the owner's; the start log names it by its place in the list, and no data is made or deleted for it. A BattleTag header never gives the owner's other login a friend's name or tenant.

### Changed

- A knowledge base refresh merged on main now goes out by itself as a stable patch release (X.Y.Z+1), so Renovate and Dependabot pick up the KB baked into the image. Its notes say "Knowledge base refresh" and what moved (a Polestar tag, the lanes). Nothing goes out while a release candidate series is open: the KB rides the next candidate or the final (`.github/workflows/kb-release.yml`, docs/development.md "Knowledge base releases").
- Gear: the BiS badge on each worn item's icon is coloured by how close it is, like the Forever Leveling BiS addon: orange for BiS, purple from 85%, blue from 50%, the plain dark band below. A legend under the paperdoll says so. The badge keeps its text ("BiS", "84%"), and the item's border still shows its quality.
- The paperdoll's picture is our own still of the character's 3D model (the same race, look and gear as "View in 3D"), drawn by the renderer (`RENDER_URL`) when the publisher builds, in the public site and /zogzog/ (`data/render/<char>.webp`), and in the full view through `RENDER_FROM`. It is kept per person, character and look, so new gear draws it again. No still yet (the renderer down or busy): "Picture on its way. View it in 3D meanwhile."; no renderer: the silhouette and the 3D toggle. The 3D view's caption says "Look as of <date>." instead of "Look from Battle.net".

### Removed

- Blizzard's armory renders, everywhere: the exporter no longer reads `/character-media` (no `wow_character_render` series), the publisher no longer downloads from `render.worldofwarcraft.com`, and the old cache of those downloads (`MODEL3D_CACHE_DIR/render`) is deleted at start. Blizzard serves its renders on paths shared by character id across the Classic games: the owner's Gnome showed a stranger's Night Elf, byte for byte what Blizzard served for that character. `/render/<char>.webp` serves only a WebP; `RENDER_FROM` empty now means no picture rather than Blizzard's.

### Fixed

- The server's first analysis ran for every character with no refresh on record, including an alt logged into once to reserve its name ($0.32 for nothing in the lab). The timer is now each character's own: its play since its last refresh, or all its play on record when it has none, so that alt stays at 10 minutes of the 10 hours and a 40-hour main is due straight away. An automatic run takes only the due characters. `dashboard_refresh` still runs on demand whatever the play, and it and /admin list each character's play against `ANALYSIS_STALE_PLAYED_HOURS`, "never refreshed" included.
- The 3D view's Updated models had pale, washed-out eyes, the iris almost gone (a Gnome looked startled; Humans' eyes went white). The viewer read the model's second set of texture coordinates upside down, so the eye's shine layer added the bright half of the eye texture over the whole eye. It now reads them as stored, and the eyes have their colour back. Glowing eyes (Undead, Night Elves) are unchanged.

## 0.7.0-rc.4 (2026-11-21)

### Added

- `dashboard_refresh` and /admin give each person's own server runs this month apart from the install's: the tool's `budget` is now marked `scope: "install"` ("this month, whole install"), and `yours` has the caller's own runs, cost and tokens (`scope: "you"`). /admin's AI analysis tile says "whole install", and each person's AI analysis cell adds their runs and cost this month. The spend file now records them per tenant number; runs from before this release aren't in anyone's share, and `yours` says how many.

### Fixed

- `dashboard_refresh` told a player whose refresh was waiting behind someone else's that "a refresh is already running for you". The server runs one refresh at a time: the answer now says `state: "running"` only when the caller's own job runs, else `state: "queued"` with its `position` ("queued behind another refresh (position 1)"). Calling again while queued adds no second job; a queued timer check becomes the player's own refresh, which runs whatever the timer says.
- An account with no data said "no character has any events yet: is the shipper sending?" even when the session was signed in as the wrong account (a Battle.net sign-in that landed on another of the person's accounts). It now names who the session is signed in as: "No character has any events yet for <name>. If that isn't you, sign in again with the account that ships your data."
- The server's run log line names the character (`char`).
- The MCP login's normal "Allow" button signed in as whichever account the browser's identity provider had used last: after one Battle.net sign-in, every later connector login landed on that account without asking, so the owner couldn't get his own back. The normal login now sends `prompt=select_account`, and the provider asks which account; the Battle.net button still goes straight to Battle.net.

## 0.7.0-rc.3 (2026-11-21)

### Added

- Gear: each worn item says where it stands against the best you can wear at your level for that slot: BiS, 2nd, or its percent of BiS (on the icon, so a phone shows it too). Nothing when there's no item to compare it with. Each upgrade says it in the same terms, "62% → 100% of BiS", and the upgrades are ordered by it: the slot furthest from BiS first, then the item that closes most of the gap. The same order and numbers in the Overview's gear moves and the MCP `gear` tool (`worn_standing`, `share_of_bis_pct`).
- The server can run the play analysis itself ("How you play": findings, nudges, patterns), for friends who never ask their own AI. It plays the MCP client with the same tools and prompt, through Anthropic's API (the default) or any OpenAI-compatible endpoint (OpenAI, OpenRouter, Ollama, vLLM, LM Studio): `ANALYSIS_PROVIDER`. It refreshes a player once they have played `ANALYSIS_STALE_PLAYED_HOURS` (10) since their last analysis, in the background after a page rebuild; any refresh resets that timer, including one from the player's own AI. A monthly cap in USD (`ANALYSIS_MONTHLY_BUDGET`) or tokens (`ANALYSIS_MONTHLY_TOKENS`) stops it; /admin shows the month's spend and each player's play since their last refresh. Credentials: workload identity federation (`ANALYSIS_WIF_*`, both providers) or `ANALYSIS_API_KEY_FILE`; off without them. See [Server-side analysis](docs/self-host/server-analysis.md).
- MCP tool `dashboard_refresh`: the caller's own analysis, refreshed now by the server, with what it started or skipped and why, and the budget left.
- Friends' page names from their BattleTag: a friend listed without a name (`""`, `null`, or the friends file as a plain list of subs) gets one at their first web login, from the header `PROXY_BATTLETAG_HEADER` names: the BattleTag's name in a-z and 0-9, a hyphen and 4 hex of an HMAC of the whole tag (`petrel-3f9a`), 6 or 8 when that is taken or reserved. Never the `#1234`. The key is `slug-key` in `WOW_STATE_DIR`, made on the first start; the BattleTag is read at that login and never stored. A name in the list still wins, existing names never change, and without a BattleTag the friend is in without an address as before. Slugs may now hold one hyphen and 24 characters. See [Names from the BattleTag](docs/self-host/friends.md#names-from-the-battletag).
- `wow_stats.py --prefill`: sends the server the item facts and 3D files it still lacks right away (the background runs ask once a day for item facts), prints how many went and exits.

### Fixed

- Server-side analysis took a model ending its turn as the end of a conversation: gpt-6.1-terra stopped twice in one run to ask the player to say "continue" in a new chat, and the server opened a new one each time, re-reading the brief, with up to 12 such restarts before giving up. Done stays the protocol's (the synthesis accepted); now the server's prompt says it runs unattended and must finish in one go; a model that still stops is told nobody will reply, twice in a row at most, then the run ends "incomplete" (on /admin, with the pass it stopped at). A run that doesn't finish puts the character's analysis back as it was: the player keeps the last finished one, never a partial run's findings. The MCP client's `analyse` prompt is unchanged.
- Quests handed in while the Recorder was off stayed "open" for good: the plan, the Dungeons panel, the abandon advice and the analysis kept sending players back to quests finished long ago (two City of Dalaran quests, their rewards already worn). A quest still in the log now closes as "done (inferred)", with the reason, when a reward only that quest gives is worn, in the bags or bank, or on any later gear or bags snapshot, or Questie's or Altoholic's list has it. The reward list now also takes the gear data's quest-only items forever-db has no reward rows for (Forever's new quests, 189 items). The analysis gets the reason in `quests.done_why` and every done quest in a new `quests_done` table.
- Gear: every off hand was scored as if worn with the best main hand on the list, not the one you wear, so its gain carried that main hand's too (a level 33 priest's orbs read +47 when they were worth +15). An off hand is now scored with your main hand, and a main hand with your off hand; only against a two-hander does a one-hand piece come with a partner to get, and then one you can wear now. The page, the Overview and the MCP `gear` tool name the worn hand it goes with.
- Server-side analysis on an OpenAI-compatible model never started its first run under a $3.50 monthly budget, and said "budget spent: $0.00": with no run of its own yet, the estimate was the priciest Claude run's. It is now the endpoint's own prices over a typical run's tokens (about $2 for glm-5.3, $0.11 for gpt-6-luna), and a run refused on that estimate says so, with the amount and what's left.
- Server-side analysis on OpenAI's own API failed every run with "the endpoint refused tool calling": OpenAI's reasoning models (gpt-6 and later) take function tools on the Responses API only, and Chat Completions answered 400 "use /v1/responses". OpenAI itself (no `ANALYSIS_BASE_URL`, or `api.openai.com`) now goes through Responses, stateless (`store: false`, the reasoning passed back each turn); every other OpenAI-compatible endpoint stays on Chat Completions.
- A failed server-side run says what the AI provider said: any 4xx naming tools used to read as "refused tool calling", other errors as a bare status, and z.ai's "Insufficient balance" (a 429) as a rate limit to wait out. Only an endpoint saying the model has no tools counts as a refusal now; the run's reason carries the provider's message (key-shaped strings masked).
- Server-side analysis on OpenAI counted cached prompt tokens at the full input price: a run's prompts are mostly cached, so the meter read several times the bill and the monthly cap stopped runs early. `ANALYSIS_PRICE_CACHED_INPUT_PER_MTOK` sets their price (the input price when unset).
- "How you play" said "No analysis yet" above the kept findings when the only client run was saved before runs had a `kind`.
- The nightly recheck re-ran a nudge's or pattern's findings but kept its words, so a line written at level 32 still said "well behind level 32" at 33. The client now writes changing values as `{column}` placeholders from the cited findings, rendered again every night; a line that types the level it was written at goes once the character is past it, and an `at_level` nudge turns `now` when reached. Older lines keep working.
- The journal in the night theme: each session was a pale parchment card on the dark page. It now takes the page's colours like every other panel; by day it stays parchment.
- The 3D view asked the shipper for no model files on a new server: the answer made before the client tables arrived was kept 10 minutes, and the gear history's outfits were never counted (an unpack error, logged as `model3d: <name>'s gear history: ValueError`).
- The 3D view never had a character model: Forever's HD models are 17-28 MB, over the server's 16 MB limit per file (now 48 MB). The shipper says in its log when a file is over the limit.
- New dungeon loot kept its bare names until the next day: the page's answers were rebuilt when events arrived, and the shipper sends its item facts after its events. New item facts now rebuild them too.

## 0.7.0-rc.2 (2026-11-20)

### Fixed

- The dungeon page's research-note drops (The Drowned City's) were empty in the container image: the lane file was looked up from the checkout's layout, not the installed one. CI now checks the installed layout inside the image.

## 0.7.0-rc.1 (2026-11-20)

**New dungeon loot gets its stats from your own game.** Forever's new
items (The Drowned City's) aren't in the item reference yet. The shipper
now reads the game's hotfix cache, sends the server the facts of the items
it lacks (name, slot, item level, stats, never anything else), and the
dungeon page shows their item level and stats and checks them against your
spec, like any other drop. Their tooltips fill in too. The reference wins
for any item it has. `item_facts = false` in the shipper's config turns it
off (docs/shipper.md, "Item facts").

**MCP connector: sign in with Battle.net.** With `OIDC_BATTLENET_ORG_ID`
and `OIDC_BATTLENET_IDP_ID` set (ZITADEL), the consent page a connector opens
has a "Sign in with Battle.net" button: the same login, sent straight to
Battle.net, so a friend needs no account session in that browser first.
Unset, nothing changes. The consent page now wears wow-stats' colours, day
and night.

**KB: JudgeHype as corroboration only.** JudgeHype (French) may be cited
next to another source but never counts as one, and the refresh doesn't
read it: of its 17 newest Forever items, 10 relayed sources we already
read. Its raid tier list is Wowhead's, so the new raid-tier line per class
rests on Wowhead alone, at low confidence, with the Holy Paladin
disagreement recorded.

**KB: the main article, not the first.** Page text now comes from the
`<article>` with the most text, so a sidebar teaser no longer stands in
for the page.

**3D view: lit like Blizzard's renders.** The light comes from the front,
above and the right, where it came from the left almost level: a blade
turned that way got no light and showed half as bright. The shine some
materials add on top is drawn too.

**3D view: a weapon in each hand, pauldrons on the right shoulder.** An
off-hand weapon is drawn in the left hand (it was refused as "in that
hand"), and a hunter holds their melee weapons like everyone else, the bow
or gun only when a hand is free, as Blizzard's own renders show them. A
one-sided pauldron sits on the shoulder it was made for, and a Skyborne's
Classic look is their Updated model (it was a goblin).

**No 3D model yet, said once and in the middle.** With nothing to draw,
"View in 3D" is off from the start and the line above it says why in one
sentence; on a phone that line stays between the two icon columns.

**tools/3dcases: the 3D view checked against Blizzard's renders.** Real
characters from public Battle.net profiles, drawn from your own install and
graded pass, warn or fail against the official Updated and Classic renders,
with a contact sheet per case. The repository keeps anonymous specs only;
names and renders stay on your disk, 30 days at most (tools/3dcases/README.md).

**Other players' data stays on your PC unless a page uses it.** The
shipper sent every combat log line as it was, with the name, realm and game
id of every player in range, plus each Recorder record whole (fields it
didn't know included) and the realm of every player Polestar's probe noted.
Now the combat log goes out parsed: the event, the zone, and who did what to
whom, where anyone but you and the monsters is "another player". Recorder
records carry only the kinds and fields the shipper knows, so a future
Recorder version that records more sends nothing new until the shipper
learns it. Other players reach the server as a name, when and where you met
them, and how (grouped, nearby, targeted): what the People tab, the journal
and the MCP's `players` read. No realm, no position. `/ingest` applies the
same cut to what a 0.6 shipper still sends until it updates
(`wowstats/otherplayers.py`). Every page works as before.

Upgrading: lines stored before this keep what 0.6 sent. The event contract
lists the LogsQL filters that find them (docs/contract.md, "Stored before
0.7.0"); read what they select before deleting anything.

**Battle.net fills what the addons didn't send, every 2 hours.** The
exporter reads every character every 2 hours on the clock (00:00, 02:00...
UTC, `PROFILE_INTERVAL=7200`) instead of once a day from whenever the pod
started, and a character it has never read within about 5 minutes: a friend
who installs at 09:30 no longer waits until the next morning. That's 6 calls
a character a pass, one at a time: about 390 calls an hour for 130
characters, 1% of Blizzard's 36,000 an hour. On the page, per kind: what an
addon sent wins and the API isn't used for it; what no addon sent comes from
the API. A friend without Syndicator sends a gear event with the professions
and no item, and the paperdoll was empty: it now shows Battle.net's worn
items (the whole set, said so), and the gear advice scores them. Level
splits only? The class, race and faction come from Battle.net, so the class
tools and the advice work. An API value read 30 days ago or more is never
shown. With nothing from either yet, the Equipment panel says when
Battle.net's copy comes instead of staying blank.

Upgrading: `PROFILE_INTERVAL` now defaults to 7200 (it was 86400). If you
set it yourself, it now also picks the clock slots: 86400 runs at 00:00 UTC.

**Six fixes from the server's security review.** Nothing removed, every
SQL function still there.

- `play_sql`, the judge and the recheck run their DuckDB queries in a child
  process capped at 512 MB over its loaded data. DuckDB's own
  `memory_limit` doesn't count a single value: `x || x || ...` over a
  `string_agg` took 2.3 GB with the limit at 256 MB, and 64 of them killed
  the whole server. Now only that query fails, with "aggregate or narrow
  it", and the next one gets a fresh child.
- The live public view (`ui-public`) follows Settings when you give it
  `USERS_URL` and the share token: public page off answers 404 everywhere,
  and a character you hid from the public page isn't there. Before, it
  showed everyone.
- `/ingest` answers 400 to JSON nested a few thousand levels deep, instead
  of a 500.
- A store error no longer hands its VictoriaLogs address and error text to
  the page, the shipper or the AI: they get "the data store didn't answer"
  with a request id, and the server's log has the detail under that id.
- Outbound downloads (wago.tools, the icon host, Blizzard's render host,
  `RENDER_FROM`) follow a redirect only to the same host, or to another
  allowed render address. Anywhere else is an error.
- Each character's analysis folder is its name plus a short hash, so Ærin
  and Érin of one realm no longer share one. An existing folder moves to
  its new name the first time the character comes up.

Upgrading: nothing to do. `ui-public` with several people takes `USERS_URL`
and `ANALYSIS_SHARE_TOKEN_FILE` to follow Settings (docs/self-host/friends.md).

**Releases are one button, and this repository is the only one.**
Development moved here from the private repository it was exported from.
Actions > release > Run workflow picks the next version (`rc` for a
release candidate `X.Y.Z-rc.N`, a prerelease), merges the release commit
through a pull request, builds and signs both images, tags and publishes
the GitHub release with this file's section and each image's digest
(docs/development.md, "Releasing"). The knowledge base's refresh job runs
in a private CI mirror that holds its credentials, and its pull requests
land here behind the same checks. From 0.7.0 the shipper orders release
candidates: a candidate sorts below its final, and a 0.7 shipper takes one.
A 0.6 shipper can't read a candidate's version: it stays put and takes the
final.

**The installers download a pinned uv.** When a friend's machine has no uv,
the install command fetches uv 0.13.9 from its GitHub release and checks the
SHA-256 before unpacking it, instead of piping astral.sh's installer into a
shell. The proxy docs now lead with `PROXY_SECRET_FILE`: trusting a subnet
also trusts every other container on it.

**The shipper only takes signed updates.** Each release signs the shipper
files (version plus every file's sha256) with an Ed25519 key that lives in
a GitHub environment, and the shipper pins the public half. Before, the
hashes came from the same server as the files, so whoever took over a
server could run code on every friend's PC within 2 hours. Now the worst
they get is holding people on their version. An update without a valid
signature is refused: the shipper keeps its version, logs why, and the
owner's overview shows "auto-update refused" on that row. Shippers from
0.5.1 to 0.6.x don't check signatures yet, so they take 0.7.0 the old way
and check everything after it. Building your own image with a changed
shipper: sign it with your own key first (docs/self-host/upgrade.md,
"Signing your own build"), or your players stay on their version.

**/zogzog/ file names give nothing away.** A sealed file used to sit at
`data/char/<Name>.json.enc`, so a 404 or a 200 told anyone whether a
hidden character existed. Names are now an HMAC of the path under the
link's key. The publisher rewrites the files on the new version and the
links people already have keep working.

**The knowledge base's text is marked as data for AI clients.** The KB
refreshes and merges on its own, from web pages through a model, and the
MCP hands that text to friends' AI clients. A new gate refuses any KB text
shaped like an instruction to a model (tool-call markup, "ignore the
previous instructions", a chat role at the start of a line), and every
tool that answers with KB text says so in its description and in an
`untrusted_reference_data` field at the top of the answer.

**One odd addon file no longer stops the shipping.** A SavedVariables file
nested 5,000 deep, or a Syndicator file with a string where a table goes,
made the run fail before it shipped or checked for updates, so the fix
could never arrive. Each addon is now read on its own: a file that can't be
read costs its events for that run and one line in the log, and the run
still ships what's spooled and checks for an update. A corrupt `state.json`
is kept as `state.json.corrupt` and the run starts fresh.

**Smaller fixes from the same review.** The shipper never follows a
redirect when it ships or checks the server (a 302 used to carry the upload
password to the other host, and its 200 marked the events sent). The
installers write the WoW folder as a proper TOML string, so a folder like
`D:\Jeux d'été\...` works on Windows and is no longer left out on a Mac.
The 3D view's file reader holds every compressed block to its declared size
(80 MB used to come out of a block that declared 16 bytes). And the Mac
install line refuses anything but https, redirects included.

**0.6 shippers update themselves to 0.7.0, no reinstall.** They ask the
server they ship to, never GitHub, so the repository move changes nothing
for them: within 6 hours of the server moving to 0.7.0 they take it, and
from then on every update is signed. `tests/test_shipper_upgrade.py` runs
the real 0.6.1 file against this server to prove it. A shipper that still
reports an older version 7 hours after the server moved (`auto_update =
false`, or an update it refused) gets the update command on its start page.

**kb_topics names every document.** A lane's statements folded in from
another lane, or written by a model pass, carry no research document; the
lane's `documents` no longer lists them as a nameless `""` entry (the 0.7.0
release candidate's A/B check).

**Four things the A/B check caught before 0.7.0.** Without a Battle.net
read of the achievements, the Legacy count says "unknown" again instead of
0, and the card's guild tells "no guild" from "not read yet" (the exporter
now says which). A level's snapshot shows each profession's cap as the
Recorder had seen it by then. A session that starts mid-minute keeps that
minute's XP in the journal. And the class guide keeps its contradictions and
knowledge-base ids: the 24,000-character cap now cuts them last, and the
next bracket sends the statements it repeats by id.

**Every page with a source missing.** Without Syndicator, the gear page and
the `gear` tool give the best items for your level (or upgrades over what
Battle.net says you wear), marked as an estimate, with the one step that
turns them into upgrades over your own gear. Without the Recorder, the
journal has one entry per logout with the time played estimated from your
level times, the level page counts Polestar's quests and kills, and
`sessions` answers the same way. With only level splits, the summary takes
the level from them, and the class tools say the class isn't known yet
instead of failing. Switch the Recorder on later (or install Syndicator)
and the earlier history stays, with one marker where the detail starts;
the hint goes once its data arrives, and the plan turns step by step.

**Gear says who it's built for.** Every upgrade, dungeon drop and the MCP
`gear` tool now say "Built for your spec", "Not made for your spec. Fine
while levelling", "Made for healers, not for a mage", or "Role unknown: pick
your role in settings",
with what it costs you ("Leather: you can wear mail", "Most of its stats do
nothing for a Fury warrior") and who usually rolls first in a group.
Off-spec pieces name the on-spec one for the same slot. Stats your class
can't use (healing power for a warrior, Spirit for a rogue, attack power for
a mage) now count zero; stats your class uses but your spec doesn't (a
shadow priest's healing power) count partly, more before the spec's
31-point talent at 40. Close options rank the on-spec one first, so some
lists, dungeon suggestions and plans reorder.
Nothing is hidden. Checked against published gear tables for every spec
(docs/gear-reference.md, "Who an item is built for").

**An A/B check before each release.** `tools/ab/ab.py` records what your
install asks its stores once, then shows the same answers to the old and the
new version with the clock frozen, and lists every answer that changed, a
section per feature, regressions first (docs/development.md, "Before a
release: the A/B check"). Recordings stay out of git and go after 30 days.

**"View in 3D" draws your character from your own game files, with our own
viewer.** The 3D view no longer loads anything from Wowhead, so Forever's
own races and items (Skyborne on its own body, the armor Forever added)
show as in game, with the enchant's glow, and the Updated/Classic switch
works for every race the game has both models of. The files are the ones
your shipper sends (it updates itself); until they've come, the toggle keeps
Battle.net's picture and says why in one line. The public and friends'
sites carry each character's files, nothing more.

**/start's addon list reads true.** The summary counts the rows ("4 sending
· 1 installed, not sending yet · 2 optional to add"), an optional addon you
haven't installed says "optional, not installed" instead of a red cross,
and an installed one that isn't sending yet shows only the step left ("Log
in once with each character"), never "Install it".

**A plan without the Recorder.** "Plan my next 2 hours" used to refuse a
character whose Polestar Recorder was off. It now plans by level from
Polestar's level splits: the XP an hour of the last five levels, the level
reached in the time asked, Polestar's guide for each level, a checkpoint at
each level-up, the dungeon branch and the mount goal. The plan says it is
estimated and ends with the one line that turns it into the step-by-step
plan (`/psrec on`, then `/reload`). The gold rate and a plan's review use the
level splits too when the Recorder's online time is missing.

**The shipper sends the 3D view its files.** Every 15 minutes at most, it
asks your server which game files the 3D view still wants (client tables,
then your characters' models and textures) and sends them from your WoW
install, within the same daily budget as your events, never twice. Each
person's files are kept in their own folder and go when they are removed.
`model3d_files = false` turns it off (docs/shipper.md, "The 3D view's
files").

**The shipper no longer calls valid game files missing.** It checks each
file against its content key instead of header fields the game doesn't
keep reliably, and reads the files the game downloaded while playing
(stored with no header). It also tries every index entry and reads the index again
when the game rewrites it, and tries each copy the game lists for a file
(one per platform, say) before calling it missing.

**Every talent change, with WoWSims Exporter.** An optional addon now
fills the talent history: WoWSims Exporter saves your build each time a
talent changes, at every level, and the shipper sends one event per change
(never the other players the addon keeps in its file). With it, the talents
end with every change since you installed it; without it, Battle.net's last
3 weeks and the one step that fills in the rest. A talent the addon can't
save is named under the history, not dropped. The MCP's `talent_changes`
gives the same. Help, /start, the installers' check and the docs now show
one addon list, each with what it adds and its one step; the shipper's
`--talents-check` counts what it would read from the addon's file, counts
only.

**Talent changes are back, from Battle.net.** The character page's talents
end with "Talent changes over the last 3 weeks", where "Build by level" was:
each day the build changed, the points per tree before and after, and the
talents gained or dropped. It reads the exporter's daily talent reads
straight from vm-wow (23 days), on the live full view only: no static
bundle, file or cache keeps them. Without Battle.net, or with no change,
the block says so in one line. The MCP has the same answer in a new tool,
`talent_changes`, under the same "Battle.net data to my AI" switch.

**Some figures shift slightly: sessions and route time have one definition
everywhere**, the semantic layer's: a session ends after 330 s without a
Recorder record (was 20 minutes or a login), at its last record, and a
level's route time is the class's median over its side's races (was your
race's own run). `route_reference` drops `race`.

**The shipper can read the game's own files.** A first step towards a 3D
view drawn from each player's own WoW install instead of Wowhead's: the
shipper reads Forever's storage (CASC), read-only, and
`wow_stats.py --casc-extract` copies the files the 3D view needs to a folder
for checking by hand (docs/shipper.md, "Flags"). Nothing is sent yet.

**The shipper checks for updates every 2 hours** instead of 6, so fixes reach
players' PCs the same afternoon. Shippers already installed keep their 6 hours
until they take this version. `auto_update = false` still pins it.

**Blue posts from Wowhead's Forever blue tracker.** The weekly meta pass no
longer reads the forums' own staff-post list (`/groups/blizzard-tracker`,
which the forums' robots.txt disallows). It takes the list from Wowhead's
Forever blue tracker feed and each staff post's text from the forum topic's
JSON, with any player post it quotes cut out. The digest line says "Blizzard
staff", never a name (docs/kb.md, "The meta pass").

**Three addons fewer: Blizzard's API first.** wow-stats no longer reads
CharacterExport-Forever, Narcissus or Vulcan SimBench. The rule now: data
comes from Blizzard's API when it has it, from an addon only when it doesn't
or when you need history past Blizzard's 30 days (new page: [Where the data
comes from](docs/explanation/data-sources.md)).

- Talents come from Battle.net only. A character Battle.net doesn't know
  yet has no talents on the card. The "Build by level" talent
  history and the talents line in level snapshots are gone: they came from
  `/simx` exports, and Battle.net's readings can't be kept.
- The 3D look comes from Battle.net only; a character it doesn't know wears
  its race's default look.
- Profession caps come from Polestar Recorder's skill records, else from the
  trainer tiers (a floor: the move then says "if you haven't trained it
  yet"). Professions in the answers carry `max_rank_from` (`recorder` or
  `tiers`).
- A self-hosted site without a Battle.net client has no talents and no
  looks (every model wears the race's default).

**Your choice of spec first, the talents only as a hint.** The gear advice
scores for the spec you chose (the site's `WEIGHTS`, Polestar's Stat
weights, then ForeverLevelingBiS's or GearQuestForever's pick) and falls
back on the tree with the most talent points only when none of them says
anything. A Shadow priest levelling with most points in Discipline gets
Shadow weights. This is the 2026-11-18 rule again: the change above had put
the talents before the addon's pick.

**Sex, guild and Legacy points from Battle.net.** The exporter now reads
the guild from the profile and the completed achievements (each Legacy
challenge is one). The card's guild, the 3D model's sex and the Legacy
count come from there. Without Battle.net they read "unknown", and the
Legacy count is no longer a floor guessed from levels and skills. The
shipper stops sending `sex` and `guild`.

**The MCP has your current talents.** `character_summary` gives the spec,
the points per tree and when Battle.net read them; `class_guide`,
`class_meta` and `sanity_check` use them. Read live from the dashboard's
VictoriaMetrics (23 days), nothing kept. On a multi-user install the
"Battle.net data to my AI" setting decides.

Upgrading: nothing to change. Events already stored with `talents`,
`talent_ranks`, `looks` or a CharacterExport cap stay stored and nothing
reads them. The shipper updates itself and stops sending those fields; an
older server takes the newer shipper's events (the fields are just absent),
and this server takes an older shipper's (it ignores them). You can uninstall
the three addons.

**Level times and dungeon runs from Mac characters with an accent.** The
Mac client can hand back a character folder's name with its accents split
off ("E" plus a combining mark). The shipper used that name for level
splits, dungeon runs and the Recorder's sessions, the app refuses it, so
those events were skipped while the character itself (named by Polestar)
arrived. Names are now composed (NFC) everywhere; the next run sends the
whole history Polestar kept.

**"Installed" is not "on" for Polestar Recorder.** The setup report says
`recorder_on: "unknown"` when no account ever saved the Recorder's switch
(installed by the install command, the game not played since), instead of
leaving the field out. The start page, the admin badge and the missing-data
lines treat it like "off": type /psrec on in game, then /reload.

**State of the meta for your class.** The character card has a short
paragraph on what your class and spec run on Forever right now, with the
day it was last checked; friends see it on your zogzog link (it holds
nothing of yours). Your own page adds a 0-100 score of how close you are
(talents against the levelling build, gear against the best you can wear
now, enchants the meta uses), the gaps that cost the most with where to fix
each, and the meta in full. The MCP's new `class_meta` tool answers "how
close am I to the meta?". The knowledge comes from a new sourced KB lane
(`data/kb/research/class-meta.json`), and the weekly meta pass now tags each
class statement with its spec and the part of the meta it changes. New
route: `/api/meta` (full view only).

Tank and healer specs score their talents against the levelling build
before 60 and against their role's endgame build at 60 (eight sourced
builds in the lane; a spec without one shows "no target yet").

**This week on Forever.** The weekly KB pass now also writes a news digest:
one line per item in our own words, with its category, day, source and who
it concerns, and the events it announces (with the day only when the source
names it, else "announced, no date"). The full view's Overview has a "This week
on Forever" panel (your characters' news first, earlier weeks a click away),
the meta box a "Coming up" list, and "What to change" the prep for an event
less than four weeks away (attunement quests, resistance, consumables:
advice, not scored). The card (and the zogzog link) gets one line when an
event for the class and level is under two weeks away. New MCP tool `news`;
`class_meta` and `plan_session` know what's coming. New route: `/api/news`
(full view only).

**Named metrics for your AI.** Two new MCP tools, `list_metrics` and
`query_metric`, answer from a semantic layer: 47 metrics (time at a level
counted four ways, XP per hour, dungeon time, deaths, gold, sessions...) and
14 dimensions, defined once in `wowstats/analysis/semantic.yaml` and compiled
to SQL by [Boring Semantic Layer](https://github.com/boringdata/boring-semantic-layer).
An answer carries its rows, the SQL that made them and each metric's
definition; filter values are bound as parameters, never written into the SQL.
`propose_finding` takes a `query_metric` call as evidence (`metric_query`).
[Semantic layer](docs/reference/semantic-layer.md) has the catalogue.

**The layer answers the four questions it couldn't.** 66 metrics now, 25
dimensions:
- **Quests:** `quest` and `quest_id` dimensions over a new `quests` table
  (each accept paired with its hand-in or abandon), and `quest_xp_per_min`.
  A quest's time is the online time while it was in the log, shared equally
  among the quests open then: the times add up to the time played, nothing
  counted twice ([Time on a quest](docs/reference/semantic-layer.md#time-on-a-quest)).
- **Guide steps:** `guide`, `step`, and their titles from the route
  reference, on the timeline.
- **Money:** `unexplained_gold_delta`, what the purse did between two logouts
  less the quest money in between, by level or by week (`gold_moved_copper`
  adds up, unlike `gold_delta_copper`). No addon the kit reads saves
  spending, so it is never "repairs".
- **Across two models:** `kills_per_combat_hour`, `deaths_per_online_hour`,
  `quest_xp_per_played_hour`, declared as expressions over metric names
  and grouped by the dimensions both models share.

**The character page reads the layer.** Time, XP, quests and kills per
level, the pace and the average level, each dungeon run's time and XP/hour,
and the deaths by zone and level come from the same definitions as
`query_metric`, worked out when the answers are built (never per page
view). Same numbers on the demo, checked against a snapshot taken before.
A death record with no level or zone of its own now counts at the level of
the dings and session records around it and in the zone of the last zone
record, as `query_metric` always counted it (it showed under "Unknown" or no
level before). The session journal, the Overview's pace against the route
and the purse still count their own way: the layer defines those
differently, and changing them is a separate decision.

**`play_sql` runs on DuckDB.** Same tables, columns, row cap and timeout, one
character's data, read only, no file or network access. The dialect changes in
a few places: `7/2` is 3.5 (`//` for whole numbers), `SUM(kind = 'kill')`
becomes `COUNT(*) FILTER (WHERE kind = 'kill')`, and `repeat`, `lpad`, `rpad`,
`printf`, `format`, `replace` and `regexp_replace` are refused (they can build
a value bigger than the memory limit counts). Findings kept before keep
being rechecked on SQLite.

**The main image is on Docker's hardened Python, not Alpine.** DuckDB ships
no wheel for Alpine's musl, and Debian slim, the first glibc base we tried,
came with 53 HIGH and CRITICAL findings in Trivy (47 with no fix).
`dhi.io/python:3.15-debian13` is glibc, has no shell and no system package
manager, and its HIGH findings drop to 15, all marked not affected in the
image's own VEX statements. The image is 291 MB (amd64). Same user (10001),
ports, entrypoint and read-only root filesystem. `docker exec ... sh` no
longer works: use `docker exec ... python -c ...` or `wow-stats ...`.
**Building from source now needs a free Docker Hub account**: run
`docker login dhi.io` once. The released images pull as before. The
renderer stays on Debian slim. Sizes in [Sizing](docs/self-host/sizing.md).

**What players are saying.** "This week on Forever" now ends with up to
five of the week's busiest threads from the official forums' Forever
discussion and r/wowforever, each with one line in our own words and a link
to the thread, labelled as opinion: they never set a date or count as a
fact. The weekly KB pass writes them (`data/kb/community.json`); Reddit is
read through the model's web search, never Reddit's site or API. The MCP's
`news` returns them as `community`, or alone with `category=community`.

**The knowledge base stops growing week after week.** A lifecycle runs with
the weekly KB pass (`tools/kb/lifecycle.py`, same PR): the week's file folds
into the lanes (one current file each, git keeps the history), statements
leave a week after their `expires` or once `superseded_by` a newer one, the
same claim from two sources becomes one statement citing both, statements
not checked for 120 days are re-read against their source, and the news
keeps 8 weeks in `data/kb/news.json` (older weeks: one line each in
`digest-history.json`). First run: 2.10 MiB to 1.71 MiB, 6 duplicates
merged. Each KB file and the total have a size cap
(`data/kb/budget.json`); going over fails a test and opens one issue.
The MCP's KB answers (`kb_*`, `class_guide`, `class_meta`, `news`) stay
under 24,000 characters (the largest was 86,924): `kb_topics` lists 15
per lane by default, `class_guide` no longer sends the next bracket's
repeats twice, and anything past the cap says what it cut.

## 0.6.1 (2026-11-20)

The fixes from the review before the repository went public, Battle.net
data per person, no more Auction House API, and visitor counts on the full
view. On upgrade: drop the Auction House settings, and route Plausible ahead
of the full view's login if you count visits (both below). The shipper
picks up 0.6.1 by itself within 6 hours.

**Battle.net data is per person.** Every profile series the exporter writes
now carries the `account_id` of the person whose character it is, and every
reader (the pages, `/render/`, the 3D view, the MCP, the publisher) asks for
its own account. A character name two people send goes to the owner if it is
theirs, else to nobody: a friend who names someone else's character reads
nothing. The exporter reads at most 12 characters a day per friend. On
upgrade, the exporter's first profile pass (at start) relabels everything;
until it runs, pages show no Battle.net data. The privacy page also says
that the program updates itself without asking, that the /zogzog/ link
exists for everyone, and that the app's log names a character in a few lines.

**No Auction House API.** The exporter no longer reads Blizzard's Auction
House API: no `auctions` loop, no `wow_auction_*` series. Auction prices come
only from your own Auctionator scans, as the gear advice and the price list
already did. The full view's market strip keeps the WoW Token and the
ruleset status; the MCP's `market` tool (still behind "Battle.net data to my
AI") now returns those two and takes no arguments. `/api/market` takes no
`faction`. On upgrade, drop `AH_FACTION`, `AH_NONCOMMODITY`, `AH_INTERVAL`,
`WATCH_ITEMS` and `BNET_RULESET_ID` from your settings: nothing reads them.
Auction series already in your Battle.net store expire with its retention.

**The full view counts visits too.** With `PLAUSIBLE_DOMAIN` set on the ui,
every page of the full view sends one Plausible pageview, like the public and
`/zogzog/` pages: its path alone, never the query or the `#fragment`, an
install code replaced by `code`. Use the same `PLAUSIBLE_DOMAIN` as the
publisher and every host counts into one Plausible site, a new friend's page
included; Plausible's Hostname filter tells them apart. The privacy page now
says what Plausible gets. On upgrade: route `/js/script.js` and `/api/event`
on the full view's name to Plausible ahead of its login, and let
`GET /privacy/*` through without one (docs/deploy.md, "Visitor counts").

**Classic models say when they can't show the hairstyle.** The updated
models added hairstyles (and faces, beards) the classic ones never had: a
gnome male's "Genius" is the 12th style, classic gnome males have 7, so
Classic drew the 7th. Forever has no classic customization to map it
properly, so under Classic one line now says "This hairstyle doesn't exist
on classic models: switch to Updated to see it." The same goes for any
other choice past the end of the classic list. Nothing changes under
Updated.

**Three review fixes (memory and a proxy).** `play_sql` values are capped at
64 KB instead of 1 MB: the sorter kept 1,000 rows of 999 KB in memory (568
MB) and now spills to disk (57 MB). `/api/model3d` answers 400 to a `sex`
that isn't male or female, `/api/plan` checks the character like the other
routes, and the per-key lock tables no longer grow (a lock lives while its
answer is built; the plan's locks are 64 stripes and its cache 64 entries), so a friend can't grow the shared process one name
at a time. With `AUTH=open` on the full view, a request that carries a
proxy header (`X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`,
`Forwarded`, `Via`, `X-Real-IP`) gets 403, and `ALLOWED_HOSTS` together
with `AUTH=open` stops the server at start: put a login on it first
(`AUTH=basic` or `AUTH=proxy`). The public view and `ALLOW_OPEN=1` are
unchanged. The 421 page now says to set a login too.

**The 3D model draws when the Character tab opens.** With 3D remembered
from an earlier visit, the full view (which opens on the Overview) started the
model in the hidden Character tab, where the frame had no size. Wowhead's
viewer refused a 0/0 aspect ratio and the page said "Couldn't draw the
model: undefined." twice. The frame now waits until the tab is shown, and
an error from the viewer says what it said instead of "undefined".

**A friend who isn't on the list yet knows they're waiting.** The refusal
page said "This account doesn't have access yet. Ask the person who runs
this site to add you." It now says they're signed in, the person who runs
the site hasn't let them in yet, and to reload once they have. With a login
provider that lets everyone through (the friends list being the lock),
that's the page a new friend sees after their first sign-in.

## 0.6.0 (2026-11-19)

Everything since 0.5.0 in one release. The full view opens on answers it
already built, the shipper updates itself, a new friend no longer restarts
anything, and the owner gets `/admin`. Run the shipper's update line once
on each computer (below); after that it keeps itself current.

**The privacy page says what the owner can see.** It used to say the
server's logs kept the time, the page and the login id. They keep more: the
web server's access log has the IP address, the browser and the page, and
the app's own log has login ids and account numbers. The page now lists
those, the login service, the goals, plan constraints and findings people
or their AI store, and what the MCP server receives (tools and their
arguments, never the conversation). The offboarding promise now covers
logs and backups: both expire on their own. Upgrading: set
`PRIVACY_LOG_DAYS` to what your log store keeps (unset, the page tells
friends to ask you), and keep query strings out of your access log.

**An overview for the owner, at `/admin`.** On a shared install, one page
with a row per person: on the friends list or not, the last visit, the last
AI use, the last upload (events, shipper version, Mac or Windows), how many
characters, the public page, the last site build and its error, and the
addons as one badge, with a red flag for no upload in 3 days or an old
shipper. Above it, the server's version, the publisher's last pass, the
Battle.net exporter's last read, the state folder's size, and green/red
checks of the stores and services it's set up with. Times, counts and
versions only: no character name, zone or gold. Friends get a 404 there, and
their privacy page says what the owner sees. Upgrading: the publisher now
POSTs its pass to the share port (`/publisher.json`, next to `USERS_URL`;
`PUBLISH_REPORT_URL` to point it elsewhere): a full view older than the
publisher refuses it, and the pass goes on.

**A new friend no longer needs a restart.** The full view watches the
friends list (`WOW_FRIENDS_FILE`) and applies a change within about 10
seconds: the new friend is provisioned and their answers are built at
once, a removed one is offboarded. A broken file still changes nothing.
Upgrading: mount the file's folder, not the file alone (a Kubernetes
`subPath` mount never sees a new version), and drop any pod checksum of
the list, so adding a friend stops restarting the server.

**The shipper updates itself.** Every 6 hours at most it asks the server
it ships to for its version and, when it's newer, replaces itself with the
server's copy: same server, same upload password, https only (or this
computer), the sha256 checked, a file that doesn't compile refused, never
a downgrade. The old copy stays as `wow_stats.py.prev`; a changed launchd
agent or scheduled task is set up again by the new installer. A shipper
from before this version can't do it yet: `/start` asks for the update line
once, from the version in the setup report. `auto_update = false` pins it
(docs/shipper.md, "Auto-update").

**Auction prices are no longer sent twice.** Auctionator keys a realm's
prices "Realm Faction" or "Realm" and moved one account's from one key to
the other with the same numbers: the shipper sent all 1,347 again. A price
already sent under the realm's other key now counts as sent.

**Upgrading:** route `/install/update/shipper*` like `/ingest`, without
your page login (docs/self-host/reverse-proxy.md). Run the shipper's update
line (or its installer) once on each computer.

**Forever's own armor in 3D, and Classic models.** Armor Forever added
(Violet Sash, Graveweave Bindings, Ephemeral Grips...) has no model data on
Wowhead, so the 3D view drew the character without it. It is now dressed
from Forever's own client tables, shipped with the image
(`data/model3d-reference.json.gz`, docs/model3d-reference.md); anything
still missing is listed under the model as its icon. A switch under the
model picks Updated or Classic models, like the game's option, remembered
in the browser; Settings sets the default for everyone who opens your
page. Classic face and hair are approximate. With one person,
`MODEL3D_MODELS=sd` sets that default.

**The full view opens without waiting on the logs.** One background thread
builds every answer a plain open of the page asks for, once per new data
(checked every 60 seconds, market prices every 5 minutes), and the page
serves that set. "Reading the logs" on every open is gone.

**Advice that matches the character.** A profession cap read while the
window was open no longer says "Train Expert" after you trained it: the
newer of the window's cap and the Recorder's wins, and an old reading says
to open the window and `/reload`. A weapon pair leads with the half you
still need, and "craft it now" needs the recipe known, read from
Altoholic's `DataStore_Crafts`, as well as the skill. The missing-data
lines name the character they're about and use the shipper's setup report
(which addons each character loads) instead of guessing "add X".

**Friends get their page name from the friends list.** The owner sets it
there (`{sub: slug}`); the name form and `POST /api/me/slug` are gone. A
name that's taken or reserved shows "Your page's address needs a fix from
the person who runs this site" on `/start`, one log line, and a "name
conflict" row in `/admin`. No owner name is written into the product
anymore.

**A new account gets a page, not a 404.** With no character yet, the
publisher writes a short "No character yet" page with the `/reload` line.
Unknown addresses get a 404 in the site's own look.

**Docs and the help video.** The docs site is now a manual by reader
(player, AI user, self-hoster), with screenshots from the demo. The `/help`
clips are re-recorded on the decoy character from today's `/start`, and
the page catches up by itself after the first upload.

**Releases build arm64 natively.** Each image and platform builds on a
runner of its own architecture, no QEMU, and the legs merge into one index
with its provenance and SBOM checked. The compose kit's Caddy, nginx and
Traefik images are bumped (2.11.8, 1.31.0, 3.7.18).

## 0.5.0 (2026-11-19)

The first public edition. The start page asks one question at a time, the
install says what is missing, and the advice says where it disagrees with
Polestar.

**The public edition.** This tree now builds the release anyone can run:
the license in every binary, a compose kit that builds from the tree, the
demo's five made-up characters, synthetic test fixtures, `mcp-stdio` for an
AI client on the same machine, docs for running it yourself, and images
for amd64 and arm64. Nothing in it names a private server. `ui` gets a
1 GiB memory limit (`UI_MEM_LIMIT`): it peaked at 472 MiB on 55 weeks of
the demo, 100,705 events, which took 6.5 MiB on disk.

**`/start` asks one thing per visit.** The seven-step wizard showed about
1,650 words every time. Now one state at a time: not installed (the install
command for your system), installed and waiting (play), nothing arrived
(the one fix), or data arriving (when it last did, and "Open my page").
50 to 90 words visible; the rest sits in folds, the full manual at
`/start/print`.

**The install ends with a checklist, the pages say what's missing.** The
installer checks the WoW folder, Polestar, the Recorder and its switch,
Questie or Altoholic, the optional addons, saved data, the server and the
background program: a tick, or a cross with one fix. Only a missing WoW
folder, a refused password or an unregistered background program fail it.
The shipper sends a small setup report, and the full view, `/start` and
the MCP show one "Missing: ... <fix>" line per kind of data you don't send
yet. `docs/videos/steps.json` is the one addon list. The report also lists,
per character, the addons it doesn't load (unticked at character select),
so a line says "installed but not ticked for this character", "play to your
next level" or "Add Questie" as the case is, and never guesses from the gap
alone. On `/start` each line names the character it is about: a fresh level
1 alt's gaps no longer read as your main's.

**Dungeon advice follows Polestar, and says why when it doesn't.** At level
32 it said Scarlet Monastery: Library while Polestar said Razorfen Kraul.
Below Polestar's entry level only a measured reason sends you in (its
quests ready, or your runs beating your questing XP per hour); gear alone
never does. Razorfen Kraul and Gnomeregan now show their quests: four
dungeons file them under a second area id.

**Upgrades from the Auction House, and random-suffix items scored on real
stats.** An upgrade on sale in your latest Auctionator scan (today or
yesterday) shows its price, the gain per gold and "cheap" when it costs
what you make in one level; a drop on sale says "or buy it now". A
random-suffix item is scored on its actual suffix when we have the link,
else on its likely one, not on armor alone.

**No more auto-reload.** The full view redrew every section each minute,
closing folds and moving the page. It now checks every 3 minutes while the
tab is visible and shows a "New data · Show" pill.

**The character picture, Forever's weapons in 3D, one item level.** The
picture works with several people on one server, weapons Forever added
show in the 3D view with their own texture, and the panel shows one item
level.

**The MCP login works through a reverse proxy.** `docs/mcp.md` says which
paths must keep their cookies (`/authorize`, `/consent`,
`/oauth/callback`), and a test runs the whole login through a proxy.

**Releases you can check.** Each image carries its build provenance and an
SBOM per platform, and from the public repository GitHub attestations and a
cosign signature: `docs/development.md`, "Verifying an image". CI fails on
a known vulnerability in any locked package, a secret in the history or a
broken workflow; Dependabot proposes updates weekly. SECURITY.md says how
to report a vulnerability privately.

### Upgrading

- The images now have a `HEALTHCHECK` (`python -m wowstats.healthcheck`,
  it picks the port from the mode): `docker ps` and compose show
  `healthy`. Kubernetes ignores it and keeps its own probes.
- New OCI labels on both images: `org.opencontainers.image.version`,
  `revision`, `title` and `description`.

## 0.4.3 (2026-11-19)

Friends get in by the list alone, every past level gets a picture, every
class gets a guide, and quests done before Polestar count.

**Quests done before Polestar count as done.** The Recorder only sees the
quests you hand in while it runs, so a quest finished before you installed
it read as not done: The Stockade's Bazil Thredd showed as blocked by The
Unsent Letter, handed in long before. One answer now serves the Dungeons
panel, its blockers, the plan, the gear advice and the MCP
(`wowstats/quests.py`). A quest is done when the Recorder saw it handed in,
when the game flagged it done to the Recorder, when Questie or Altoholic
saved it in the game's full list of completed quests (new `wow-quests`
feed from the shipper), when you hold gear only that quest gives, or when
a quest that needed it is done (forever-db's prerequisites, down the
chain: this one works with no extra addon). Altoholic saves that list in a
way that loses some low bits; the shipper only sends what it can trust.
The addon list now says Questie or Altoholic gives the quests you did
before Polestar. The MCP's plan facts carry `quests_done_from`, a count per
source.

**The help page starts with what to do.** `/help/` was a wall of text: the
required addons said three times, a raw address in a sentence, three
install routes mixed together, and a friend had to read it all to find the
first step. It is now one page in the order a friend needs it. The first
phone screen says what you get and gives 3 steps with one action each (the
CurseForge app and Polestar, your start page for your own install command
with Mac and Windows tabs, then play). The install and update commands now
put Polestar Recorder in the AddOns folder themselves: the official release
pinned at 0.4.1.1, its SHA-256 checked, never over a newer copy, the game's
saved data untouched; the zip by hand stays as a fold. Uninstall still
leaves every addon in place. Below: your page (the
tour, one line per tab), your AI (its address, an app picker, 3 things to
ask), 6 questions for when something is wrong, and everything else folded
(the addons by hand, what the program sends, the sending check, update,
uninstall). 337 words show before anything is opened; a browser test keeps
it under 350 and the 3 steps inside the first 390x844 screen.

**A guide for every class.** The character page says what the character's
class needs at its level: the trainer spells to buy now and at the next
training level, with the class trainers in the capitals of its side (its
race's capital first, Wowhead links and map coordinates), the next talent
points (from its own talents when an export holds them), and a habit or
two. It shows on the public page, `/zogzog/` and the full view: it is built
from the class, race, side, level and talents only. The MCP's new
`class_guide` tool gives the whole guide for any class and level: spec and
talent path by bracket, stat priority, solo play, dungeon role, class
quests, common mistakes and the respec moment, every statement sourced
(official, datamined, guide authors) with its date, confidence and scope,
and the contradictions between sources. The knowledge base gains the
`classes` lane; every talent path is checked against Forever's current
trees, and the trainer lists and talent names come from Forever's own data
(`tools/class_reference/export.py`).
**The dungeon estimate says the verdict first.** "Worth it: ~35 min for ~17k
XP (27% of a level), 1.4× faster than your questing." Under 0.8× of the
player's questing it reads "Slower than questing: go for the drops only", in
between "About the same as questing" (`FASTER`/`SLOWER` in
`plan/dungeongain.py`). The move and the Dungeons panel now go verdict, quests
to pick up, then the drops, and a quest blocked by another says where to get
that one first ("The Unsent Letter first: An Unsent Letter drops from Edwin
VanCleef"). Same line in the MCP's `dungeon_options`.

**The gear comparison is readable in both themes.** Opened under the doll
by day, it showed cream text on parchment: the character plate kept its
night text colours but took the day page's panel colour. The plate now
takes the whole night palette and the journal's parchment the whole day
palette, so anything opened on them gets its background and its text from
the same set. Item names darken by day through the palette too, not by a
page-wide rule, so they stay bright on the plate. A few day colours went a
shade darker to clear 4.5:1 (muted text, gold, the journal's muted and gold
at night). The comparison also drops the score's arithmetic line: the
header already gives the gain. `tests/test_contrast_browser.py` checks every
visible text in the comparison, the tooltip, the dungeon cards, the
character plate and the journal entries for WCAG AA, Chromium and WebKit,
dark and light.

**Dungeons link their guide.** A dungeon's name sent you to Wowhead's zone
page, a map and a list. It now opens Wowhead's Forever dungeon guide (how
to get in, quests, loot), with a "Dungeon guide" link next to the levels;
Scarlet Monastery, Dire Maul, Stratholme and Blackrock Spire list one guide
per wing. 32 guides, each fetched on 2026-11-19, kept as a static list in
the knowledge base (`dungeon.wowhead_guides`). Krol'dok Stronghold,
Blackmaw Hold and Shaper's Terrace have no guide yet and keep their old
link. The entrance still links the zone, and the MCP's `dungeon_options`
gives each dungeon its link too. `tests/test_links.py` holds every link
builder to the `/forever/` form and every fixed link (guides, addon pages,
the Ask links) to the checked list.

**Dungeon or quest? The dungeon move says.** The Overview's dungeon move,
the Dungeons panel and the MCP's `dungeon_options` now give one more run of
the dungeon at the character's level, from one estimate: the time, the XP,
the share of the level, and the XP per hour against the player's own
questing, then the dungeon's quests to pick up first, who gives them and
where. "One run: ~35 min, ~17k XP (27% of level 32), about 1.4× your
questing pace." The numbers come from the player's own runs there, the kill
XP carried to the level now with Classic's kill formula over the creatures
killed (`xp.kill_formula` in the KB). A dungeon never run gets the KB's
clear time plus the player's own travel time, and the quests' XP alone,
said so: its kill XP is never guessed. `dungeon_options` used the average
of every trip anywhere, so its XP per hour disagreed with the page; it
gives the same `gain` now.

**Friends get in.** A friend on the list got "Not set up yet ... its
organisation isn't allowed" on the full view: the login proxy sent the org
header empty, and the web view refused anyone without it. The friends list
alone decides now, on the web and the MCP alike: the owner's sub, or a sub
on `WOW_FRIENDS_FILE`, nothing else. A listed friend who logs in before the
next pass over the list is set up on the spot. Without the list only the
owner gets in. `WOW_OWNER_ORG`, `OIDC_ALLOWED_ORGS` and `PROXY_ORG_HEADER`
no longer do anything with `WOW_STATE_DIR`, and neither do the MCP's role
and org checks there. A refused login gets a page in the app's own style:
"This account doesn't have access yet. Ask <the owner> to add you.", with a log-out
link to switch accounts.

**A picture for every past level.** Level by level now shows the character
as it looked at that level, in that level's gear, with "View in 3D" next to
it, on the public page and `/zogzog/`. The pictures are drawn by a new
renderer, `wow-stats render`, in its own image
(the renderer image, the Dockerfile's `renderer` target) and its own pod that holds no key:
the publisher sends it the race, sex, look and item display ids and keeps
the picture. A picture not drawn yet says so, and the 3D view works
meanwhile. Set `RENDER_URL` on the publisher (docs/deploy.md).

**A character name can't write outside its bundle.** The publisher used
names from stored events as file names and wrote wherever the decoded path
led: `../../victim/b1/public/data/char/X` landed next to the build. A name
is now letters, space, hyphen, apostrophe and ASCII digits, starting with a
letter (`wowstats/names.py`). `/ingest` refuses a line with any other, the
shipper skips it, and the publisher skips a stored one and logs it. Every
bundle write also resolves its destination and refuses one outside the
bundle.

**`/zogzog/` names nobody in clear.** Its link preview carried the
character's name and title in the page's HTML, even with the public page
off. Sealed pages get a generic preview; the title appears once the data is
open.

**"Make a new link" works for the owner.** His key came from
`ZOGZOG_KEY_FILE` whatever the generation, so he got the same link back. The
file now seeds his first link only; after that his key is derived from the
master like a friend's. No key or link is printed any more, not even the
first one: `wow-stats zogzog-key link` prints it on demand. Install codes
are out of the request log.

**Removing the last friend removes them.** A valid `{}` friends list means
nobody, and offboards everyone listed before. A missing, unreadable or
broken file still changes nothing.

**MCP tools say what they write.** `plan_session`, `analysis_brief`,
`propose_finding` and `analysis_submit` are marked as writers that can
replace data; `play_sql` and the KB lookups as writers that only add to a
run's coverage. A test keeps every tool classified.

**MCP answers that were wrong.** `sessions` mixed creature levels into the
level range (a level-10 hunter showed 3 to 14). `character_summary` counted
deaths by `source_id` and said 0 without it; it now counts them like
`deaths`. XP per hour is rounded, not truncated, everywhere. `mount_goal`
and `dungeon_options` answered with an error when the time to a level was
unknown; they answer with what's known and say what's missing.
`check_plan` passed a dungeon plan after "no dungeons": it now checks the
plan against the constraints and the time budget and names the one broken.

**The friends' manual.** The help page (`/help/`) covers what a friend
needs without asking: what you get, the install, how to tell the shipper
runs, a section per part of your page (Overview, Character, dungeons, the
plan, Timeline, Journal, the zogzog and public pages, Settings), your AI,
updating, uninstalling and how to have your data deleted. Eight clips go
with it, a dark and a light take each, played in the reader's theme: the
onboarding (45 s), a tour of the page (60 s), the zogzog link, Settings,
and the Mac terminal for the install, the shipper's log, the update and the
uninstall. The start page plays the onboarding at the top and the install
clip at step 4, served with byte ranges (Safari needs them). `demo/`
records them on a throwaway lab with invented characters
(`demo/README.md`). Windows has no clip: VHS can't record PowerShell on a
Mac.

**Your AI, in one screen.** The help page's AI part is the server, the
client picker, five one-line asks and what your AI sees. The 34-tool
reference is gone from the page: the AI reads it from the server, and every
tool argument now describes itself in its schema (`market`'s `faction` had
borrowed a levelling route's text). The addon list is a name and a line
each; the Recorder's CurseForge caveat is said once, in the step that needs
it. The level ring's CSS class was `.badge`, so every badge on the help
page drew as an 82 px dark ring over its text: it is `.lvring` now, and a
browser test keeps badges one line tall.

## 0.4.2 (2026-11-19)

The friends list decides who's in, and Forever's new dungeons have the right
levels.

**Friends come and go with the list** (#25). With `WOW_FRIENDS_FILE` (rendered
from your identity provider: user id and slug), the full view checks the list
every 2 minutes. A listed friend gets their tenant and slug before their
first login; a login that isn't listed gets none. A friend who leaves the
list is offboarded on the spot: their events (their VictoriaLogs tenant),
state, registry entry and upload password go, their shipper gets a 401, the
MCP refuses them, and the publisher drops their site from every static pod
(`GET /bundles` on the upload port). A missing, empty or unreadable list
changes nothing, and the owner is never touched. `wow-stats users reconcile`
runs a pass now. The privacy page says how long backups keep events (30 days).

**Forever's dungeon ranges** (#23). Ruins of Lordaeron is 15-22, Excavation
Site: Wetlands 26-33 and City of Dalaran 28-35. They come from the game
client's own table, which Polestar agrees with and the owner checked in game.
Blizzard's announcement gave narrower ranges; the KB keeps that statement
and says why it lost.

## 0.4.1 (2026-11-19)

Bags and bank count, a sourced knowledge base, Windows tested end to end,
and pages that only say what to do.

**Bags and bank** (#17). What you carry now counts. An upgrade you already
hold says "In your bags: equip it" (or "in the bank: take it out first") on
the Character page, the Overview, the plans and the MCP's `gear`, instead of
where it drops. This also finds upgrades that drop nowhere in particular,
such as vendor items and random drops. The Dungeons panel says when a drop
you have is still an upgrade to equip. Emptied bags now send an empty list,
so an old one doesn't linger.

**Knowledge base** (#18). Six research lanes are in `data/kb/research/`:
game rules, dungeons, levelling, economy and professions, PvP and raids.
That's 1,585 statements, 158 contradictions kept side by side and 330 open
questions. Each statement has a source, a date and a confidence. The loader
and the tests refuse a source that isn't on the allow-list. Profession ranks,
training prices, riding, the talent capstone, the instance limit and
Forever's new dungeons come from the KB now, not from constants in the code.
New MCP tool `kb_topics`; `kb_rule` shows a rule's conflicts.

**The KB stays current** (#18, `docs/kb.md`). The `kb-refresh` workflow
watches the game build, the hotfix pages, Polestar and the addons every day
and opens one issue per kind of change. It proposes new statements as a PR,
never merged on its own and capped at $3 a run. Once a month it checks
every cited link.

**Windows, tested for real** (#16). A CI job on Windows runs a friend's
whole path: the `/start` install line in PowerShell 5.1 and 7 under a fresh
Windows's Restricted policy, the scheduled task, a ship to `/ingest`, the
update line, a password reset and the uninstall line. It runs for a plain
profile and for `C:\Users\Zoë Ü` without Git. Fixed along the way: uv's
installer failed under the Restricted policy; the task could pick a
virtualenv's Python; the uninstall line failed in PowerShell 7; an accented
WoW folder came back garbled; the app couldn't lock its user list on
Windows. A git failure in the shipper log now shows git's own message.

**Pages say what to do** (#19). The Overview, Character and Dungeons pages
dropped their explainers and footers. Actions, numbers and Wowhead links
stay. A caveat that changes the action stays in a few words, like "100g
(less with reputation)".

**Shared pages show actions only** (#19). How-you-play patterns stay in the
full view. `/zogzog/` gets the analysis nudges in full, minus any that name
another player, a creature from your records, a time, a date or where you
are right now.

**Empty states** (#19). No data yet, a level-1 character or nothing
equipped: the page names the next install step instead of a spinner or a
blank panel. `/settings` can reset the upload password and shows the new
command right away.

**Every item has a name** (#19). About 12,000 items showed as "Unknown item
(211500)". They have names now. An item with no name anywhere shows as
"Head item, see on Wowhead", never as a number.

**Fixes.** `/ingest` stores `component=wow` as a stream field, so a store
filtered on `{component="wow"}` (a shared `LOGS_FILTER`) sees events sent
through the app, friends' included (#17). A level-1 character with no play
session got the other faction's dungeons (#19).

**CI** runs on pushes to main and on PRs again, without the browser
tests: those run locally before every push and release (#20, #21).

### Upgrading from 0.4.0

- No new or changed variables, ports, volumes or routes (`docs/deploy.md`
  is unchanged for the deployment). Pin image 0.4.1 with its digest on
  every pod.
- Move your own shipper to `/ingest`. In `~/.config/wow-stats/config.toml`,
  set `[ship]` `url = "https://<full host>/ingest"`, `user` to your slug
  and the password to the upload password from `/settings` (reset
  it there to get a fresh one). Your events land in tenant 0, the store the
  pages read, with `component=wow`. Then stop sending to the old receiver,
  so each event arrives once (duplicates are harmless anyway: every event
  has a `source_id`).

## 0.4.0 (2026-11-19)

The big one: friends can have their own wow-stats on the same install, no
model runs on the server anymore, and every page tells you what to do next
instead of just what happened.

**Several people on one install.** Anyone in an allowed org who logs in
gets their own store tenant, state, upload password, zogzog key and site
(`<name>-wow.<domain>`) at first login. Nobody is added by hand. `/start`
walks a new player through the install with a single-use code (15
minutes); updates use one code-free command (`/install/update`). `/settings`,
`/privacy`, and `wow-stats users list|hosts|disable|enable|delete` for the
owner. Two-tenant tests check that one person never sees another's names,
over every page, MCP tool, plan, analysis and built site.

**No model on the server.** The Coach button, `/api/coach`, the nightly
model run and the `wow-stats-agent` image (340 MB of Claude Code CLI) are
gone. The play analysis is now driven by your own assistant over the MCP:
it asks its own questions in SQL (`analysis_brief`, `play_sql`), and the
server re-runs every finding before keeping it (`propose_finding`). Every
finding says what to do, where, what blocks it and the next step; one
without that is kept as an observation. **Ask Claude** and **Ask ChatGPT**
on the character page open a chat with the instruction typed in and no
data in the link.

**MCP on FastMCP**, on
its own port (8090). The login is your identity provider (OIDC) only: the
passphrase login is gone, and the server refuses to start with
`MCP_LOGIN=password`. Works with 14 clients (Claude, Claude Code, ChatGPT,
Codex, Cursor, VS Code, Gemini CLI...). Battle.net market data reaches an
assistant only for a person who turns on "Battle.net data to my AI".

**Overview**: one verdict, four numbers (pace against the route, next
level, guide steps in order, rested XP) and at most 3 moves on show, each
naming the item, quest, dungeon, trainer or zone, with Wowhead Forever
links. /zogzog/ keeps its moves but never one about a creature.

**Character tab**: click a slot to compare what you wear with the best
replacement stat by stat; upgrades by where you get them or by slot; real
gates ("Level 35 + Tailoring 200", not just the level).

**Dungeons**: one block per dungeon that matters to you, with a verdict on
the whole trip (gear, quests, XP, gold), the next step, the entrance from
Polestar's data, the drops scored for your spec, the quests and what a run
is worth. A character below every dungeon gets the first three that open.

**Help page** (`/help/#<key>`, sealed under its own key): an Install part
from the same steps as `/start`, and an MCP part for developers with a
client picker and a card per tool.

**Lighter on VictoriaLogs.** One cache per character serves every endpoint:
a full-view load went from 132 queries to 15 and the store's peak from 691
to 146 MiB on a local copy (vl-wow was OOM-killed three times on
2026-11-18). At most 2 VictoriaLogs requests at once per process
(`VL_CONCURRENCY`).

**Fixed**

- Deaths named "creature 1871" when the recorder had no name for the
  killer: now forever-db's name (13,226 creatures), else "an elite
  creature" or "an unnamed creature". Never an id.
- The Overview crashed for a character with no level anywhere (no
  snapshot, no ding). The level now comes from the newest ding when there's
  no snapshot.
- The help page scrolled sideways at 390 px.

**Upgrading**: docs/deploy.md, "Upgrading from 0.3.x", lists every env
var to remove, change and add.
