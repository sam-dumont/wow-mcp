# Where the data comes from

**For:** players who wonder why an addon is on the list, and self-hosters deciding whether to
set up a Battle.net client. **At the end:** you know which part of the page comes from
an addon, which from Blizzard's API, and why.

## The rule

Each fact has a chain of sources: the most accurate addon first, then the next addon that has
it, then Battle.net's read, and "unknown" only when the whole chain is empty. The answer names
the source it used. The required addons (Polestar and its Recorder) alone still answer for
everything they record. Battle.net comes last for two reasons:

1. **The API doesn't have it.** Blizzard's Classic profile API (the one Forever answers) covers
   a character's profile, appearance, equipment, talents, media, statistics, achievements,
   reputations, PvP and hunter pets. No professions, no quests, no bags, no gold, no played
   time, no zone.
2. **You need history.** Blizzard's terms cap API data at 30 days, so wow-stats deletes every
   API reading after 23 to 30 days. Your gear at level 24, how long level 31 took, what Wool
   Cloth cost last month: none of that survives from the API. The addon copy is your own file
   and you keep it as long as you want.

Its profile also lags the game: an addon saves at your logout, the API reads every 2 hours.

The look, sex, guild and Legacy points come from the API alone: the shipper doesn't send sex
or guild, and the server doesn't guess Legacy points from levels and skills. The current
talents come from the newest whole build a source read: ForeverDB's capture or WoWSims
Exporter's save when one is newer than the API's read, else the API's.

Talent history: every source side by side, none hidden. The Polestar Recorder (required)
writes each talent spell you learn, to the second (Shadowform, Vampiric Embrace), but not
points per tree or a passive talent. ForeverDB (optional) captures the build, points per tree
and ranks, saved at logout: a change shows between two captures. WoWSims Exporter is no longer
suggested (its v3.2.20 saves by itself only at the level cap, and wherever both are at the same
level its build equals ForeverDB's), but a player who has it keeps it read, one event per saved
build. Where two builds differ, the history shows both. A source that stopped
saving while the others moved on shows as possibly out of date, never as your current build.
Battle.net's last 3 weeks are read live from the exporter's own series in vm-wow (23 days), and
a published page is built with them, dropping them once it is 23 days old.

A Battle.net read that shows a build an addon's earlier capture had already grown out of is a
late read: the history marks it `behind` and it is never the build in force (nor is the profile
catching up afterwards). A logged fight inside the window between two captures of one addon,
where the later build grew out of the earlier one, gets its build from the character's level
then, and the answer says it's placed by level.

Which spell is a talent comes from the client's talent tables
(`data/class-reference.json`), for every class. A talent the sim behind the addon doesn't know (a Forever-only one) isn't
in its saves: the page names it under the history instead of leaving it out.

## Without a Battle.net client

A self-hosted site without the exporter (see [Battle.net client](../self-host/battlenet.md))
takes the talents from the addons alone (ForeverDB's capture, else the Recorder's learned
talent spells for the history). It has no sex, no guild and no Legacy points (the page says
"unknown"), and every 3D model wears its race's default look (the 3D view lets you pick male or female). Everything else works from the
addons.

## Field by field

"API" means the exporter's read of Blizzard's profile API, every 2 hours (a new character within
about 5 minutes), kept 23 days. "Live" means
the exporter calls it on Forever today; "listed" means the endpoint exists for Classic but
nobody here has called it on Forever yet.

| What the page uses | Comes from today | Blizzard API has it? | Addon still needed because |
|---|---|---|---|
| Talents, spec hint by points | the newest whole build: ForeverDB's capture, WoWSims Exporter's save (read, not suggested), else the API (`/specializations`) | yes, live | the API lags the game |
| The 3D look | API (`/appearance`) | yes, live | - |
| The paperdoll's picture | our renderer, from your game files, the API's look and your gear (never Blizzard's render) | yes (`/character-media`), not read | its renders sit on paths shared by character id across the Classic games: one showed another player's character |
| Armory item level | API (profile) | yes, live | - |
| Worn items | Altoholic (`DataStore_Inventory`), ForeverDB's armory snapshot, Syndicator when you have it (read, no longer suggested): the newest read wins, and where two differ the page and `gear` show both; without any, the API's whole set; API for random-suffix stats | yes, live (`/equipment`) | history: gear per level, after 30 days |
| Item level (our average) | the worn items above + Polestar_ItemDB | yes, live (profile) | history |
| Stats of items newer than our reference (a dungeon added in a patch) | the game's hotfix cache, read by the shipper | no | no API |
| Level, class, race, faction | Polestar, Syndicator, Altoholic (level); each one they didn't send, the API's | yes, live (profile) | history: the level curve |
| Sex | API (profile `gender`) | yes, live | - |
| Guild | API (profile `guild`) | yes, listed | - |
| Level splits, time per level, XP | Polestar | no | no API |
| Sessions, zones, deaths, loot, flights, trainer visits | Polestar Recorder | no | no API |
| Dungeon runs | Polestar | no (statistics has counts at best) | no API |
| Profession ranks | Polestar | no | no API |
| Profession caps | Altoholic (`DataStore_Crafts`, the game's skill list, read at each login) and Polestar Recorder's skill records: the higher wins. Neither saw the trainer visit: the move says when each last looked, "if not done yet" | no | no API |
| Riding | Altoholic's spellbook (`DataStore_Spells`) and Polestar Recorder's skill and learn records: the highest rank wins. Past level 40 with nothing seeing riding: hedged, "if not trained yet" | no | no API |
| Recipes known | Altoholic | no | no API |
| Spells known, and the class's spells still to come with their level | Altoholic's spellbook; without it, an estimate from the Recorder's learn records and the ranks the combat log saw you cast (spells learned before both: unknown) | no | no API |
| Character sheet stats (base stats, attack power, crit, hit rating, spell power, mp5, dodge, parry, block), lifetime honorable kills | Altoholic | `/statistics`, `/pvp-summary`: not read | no resistances anywhere: Altoholic doesn't save them |
| Raid and dungeon lockouts, bosses killed, the weekly reset day | Altoholic | no | no API |
| Quests done | Polestar Recorder (hand-ins, the game's "done" flags at quest givers); Altoholic (Questie's list too when you have it, read but not suggested); a reward only one quest gives, worn or held on any gear or bags sheet ever sent; then what the API says you wear now (read live, never kept, only adds quests); and the quests a done one needed first | yes (`/quests/completed`), not read | the history is kept past the API terms' 30 days, so it holds only addon data |
| `/played` since level 1 | Altoholic | no | no API |
| Gold, bags, bank | Bags (the keyring with them) and bank from Altoholic (`DataStore_Containers`), or Syndicator when you have it (read, no longer suggested); gold from Polestar, Altoholic and Syndicator; XP and rested XP of every character at logout from Altoholic | no | no API |
| The gear advice's spec | the gear page's pick, ForeverLevelingBiS, GearQuestForever; the talents only as a hint. Polestar's Stat weights, Adjust weights and smallest upgrade are no longer read | no (they're your settings) | no API |
| Gear scores | the spec’s levelling profile through 59 and its PvE or PvP profile at 60, in the mode picked on the gear page (Leveling, PvP, PvE), shipped in the image | no | - |
| Item stats | Forever's own client tables and hotfixes, shipped in the image | the API's item data is Classic's | - |
| Your own drop rates | The ForeverDB addon's own records of your kills and drops (optional), beside ForeverDB.net's rate for the same creature and labelled "your kills"; under 5 kills counted, no rate | no | - |
| Kill speed and damage (seconds per kill, damage per second, per fight) | The game's combat log, optional and off by default, no addon needed (`/combatlog` in game, and `/console advancedCombatLogging 1` once for the damage; ForeverDB's Live mode is one optional way), summed per fight on your computer: `play_sql` tables `fights` and `kill_speed`, metrics `dps`, `dps_fight`, `fight_seconds_per_kill` (the fights; `kill_speed` view: `kill_speed_fight_s`, else the Recorder's combat time, `kill_speed_combat_s` and `combat_seconds_per_kill`, which understate a damage change), the mobs' levels (`target_level`). Compare across a talent change (`talent_changes` has the date) on the same mob levels. Without the log: kill speed from the Recorder's combat time alone, no damage per second; answers say so in `coverage.combatlog` (unavailable, or partial with the stretches it missed) | no | - |
| Quest-kill pace (seconds per quest kill, per five-level band) | The ForeverDB addon's planner calibration (optional): the last 9 samples per band, which stops changing when you leave the band. For planning quest time, not kill speed: a sample holds finding the mob and drinking. `play_sql` table `quest_kill_pace`, metric `quest_kill_pace_s` (samples at the 120 s cap left out, counted in `quest_kill_capped`) | no | - |
| What your class trainer asks, per spell | The ForeverDB addon's saved trainer prices (optional): what the trainer's window asked your character, reputation discount included, for every rank it listed. `play_sql` table `trainer_prices`, metric `trainer_price_copper`. Without the addon: Forever's list price, shipped in the image (`data/class-prices-forever.json`, from Method's class spell pages), before a discount | no | - |
| Where an objective is | The ForeverDB addon's quest spots, for a prerequisite quest the reference names no place for: "the objective is near Badlands 49.6, 66.2" | no | - |
| Where an item comes from | ForeverDB.net's addon data first (drop rates, vendors, the reputation or PvP rank a source asks for; refreshed at most weekly), then Polestar's item table and forever-db's quest rewards, shipped in the image | no | - |
| Reputation standings (for reputation gear) | Polestar Recorder's reputation records and Altoholic's snapshot, newest per faction | yes, not read | - |
| PvP rank (for rank gear) | Syndicator and Altoholic (`DataStore_Currencies`), from the "Renown - PvP Rank" currency once you hold some; the ForeverDB addon's armory snapshot too, if you run it (optional). The newest save wins; none: "your PvP rank isn't recorded yet" | `/pvp-summary`: not read | - |
| Auction prices | Auctionator scans | no (the project reads no Auction House API) | history: price trends |
| Legacy points earned | API (`/achievements`: each Legacy challenge is one) | yes, listed | - |
| Legacy points spent | not shown | no | no addon saves them either |
| Talent spells learned, to the second | Polestar Recorder (required: each talent spell you learn; no points per tree, no passive talent) | no (your own file) | history |
| Talent changes, points per tree | ForeverDB, optional (its build at each logout); WoWSims Exporter's saves too when you have it (read, not suggested) | no (your own file) | history: every save since you installed it |
| Talent changes, last 3 weeks | API (`/specializations`, each read in vm-wow) | yes, live | - |
| Reputations | Polestar Recorder (each change it saw); Altoholic (the standing of every faction, each character it saw logged in, the Recorder's or not) | yes (`/reputations`), not read | history: Altoholic's snapshots are your own data, kept like the rest |

The rule per kind: when an addon sent it, the addon's value is used and
the API's isn't, even when the exporter read one. When no addon did, the API's fills it. An
API value read 30 days ago or more is never shown, whatever a store still holds (Blizzard's
terms), and it never goes into VictoriaLogs, the analysis folders or a backup. Worn items come
as a whole set, never slot by slot: an addon's read with items lists every slot worn, so an
empty slot there is really empty. Professions have no Classic profile endpoint, so they stay
the addon's.

## What the dashboard can tell you

The full dashboard and your two share links answer different questions. “Shared” below means the secret
zogzog link. The public page has a separate list of fields. Both links show the last published snapshot.

| What you want to know | Evidence on your full dashboard | What travels with a share link |
|---|---|---|
| How far through this level am I? | The last XP bar gives current XP, maximum XP and XP remaining. The ETA uses recent played time. Rested XP has its own reading and can be unknown after a level-up. At 60 the next-level ETA no longer applies. | Shared has XP, ETA and rested state. Public has the XP bar, played time and level splits. |
| What changed last session? | Journal has session boundaries, XP, levels, quest hand-ins, deaths and dungeon runs. It labels estimated sessions. The weekly summary can also group recorded play, XP, quests, deaths and gear changes. Unrecorded time leaves gaps. | Shared has session summaries and purse changes. Public has the climb and dated dungeon runs. |
| Where did my XP and time go? | Recorded kills, quest hand-ins and exploration have separate XP totals. The XP bar gives the overall change. Travel, combat and AFK time can explain a slow level when Recorder was on. | Shared has historical zone totals, level pace and time budgets. Public has played time per level and the route benchmark. |
| Where do I resume? | The planner reconciles Polestar's displayed step with the furthest recorded step. Quest hand-ins, completed flags and uniquely identified rewards establish progress. A missing earlier hand-in leaves uncertainty about a prerequisite. | Shared has selected next moves and historical guide records. The current position and next guide step stay on the full dashboard. Public has no next moves. |
| Which flight paths have I unlocked? | The last flight map the Recorder saw identifies known nodes on that map. Leveling lists journeys actually taken. A route the player never flew can still be unlocked, and an unopened flight map leaves nodes unobserved. | Shared has historical flights and their durations. Public has no flight log. |
| Can I wear the upgrade now? | Character shows the worn slot, score gain and acquisition route. A two-piece weapon setup can depend on a missing partner. Bag and bank reads have separate dates. The level slider distinguishes a saved outfit from a reconstructed one. | Shared has upgrade details. Public has worn gear, its standing and historical outfits. |
| Can I afford it? | Purse snapshots show cash on hand. Auctionator gives observed prices for the character's house. Neither tells you whether a listing still exists, whether your auction sold or when the mail will arrive. | Shared has purse values, prices and price history. Public has none of these. |
| Can I craft or train it? | A profession rank, its cap, a learned recipe and sufficient materials are separate facts. With an older inventory save, an item ID can be known while its stack count is unknown. A named trainer or pattern supplies a route even when you cannot craft the item yet. | Shared has upgrade and crafting estimates. Public has profession ranks and class training reference information. |
| Which spell or riding rank is missing? | Altoholic can supply the spellbook. Recorder learns and spell casts provide partial evidence. A missed trainer visit leaves older ranks uncertain. Riding combines skill and learned-spell evidence with the next tier's price. | Shared has class information and selected training or riding moves. Public has class reference spells and trainers. |
| Did this build help? | Character and Timeline show talent readings and changes. Fights can compare damage on comparable pulls when both builds have enough logged fights. Recorder alone can estimate seconds per kill. It cannot supply damage per spell. | Both links have talent history. Detailed fights and damage stay on the full dashboard. |
| What killed me, and who was there? | Recorder times a death. A nearby combat-log fight can identify a likely killer. Sightings record encounters with players and do not establish group membership or a kill. | Shared has death counts by zone and anonymous dungeon history. Public has dungeon name, level and date. Player sightings and killer identities stay private. |
| Which dungeon or raid can I progress? | Leveling has completed runs and dungeon options. The planner can combine quest prerequisites, pickups, travel and possible rewards. Attunement steps are also queryable. Altoholic can supply a lockout ID and reset time. A Recorder boss kill alone supports only an estimated save. | Shared has dungeon forecasts and quest or drop options. Public has completed runs. The full view keeps the detailed lockout evidence. |
| Which reputation or PvP reward is in reach? | Recorded standing changes support points to the next tier and, where a gain rate exists, a time estimate. PvP rank gates use the latest rank observation. Lifetime honorable kills and ruleset-wide news cannot establish a personal rank. | Shared gear can name reward requirements. Personal standing and current PvP rank stay off the public card. |
| Is this achievement progress complete? | The profile can report Legacy points earned. Recorder knows the achievement events it saw. Legacy points spent and a complete pre-tracking achievement timeline are unavailable. | Both links can show the Legacy information on the character card. |

Two useful Overview questions need no new addon. **What changed last session?** can use the same totals
as Journal. **What is the next obstacle?** can use the planner's current step below 60, or a specific
gear requirement, attunement quest or measured reputation target at 60. Each answer needs the date
and coverage of the record that supports it. A publication timestamp only dates the page.

The measures define the totals and their observation windows. Each published output has an explicit
field list. [Semantic measures](../../wowstats/analysis/semantic.yaml) · [Sharing rules](../../wowstats/redact.py).

The regression fixtures cover XP attribution, missing readings, upgrade feasibility and the contents
of each published page. [XP sources](../../tests/test_xp_sources.py) · [Missing data](../../tests/test_coverage.py) ·
[Gear acquisition](../../tests/test_advice_truth.py) · [Published pages](../../tests/test_publish.py).

## The MCP

Your AI assistant gets the same current talents and talent changes (`talent_changes`) as the page: every source side by
side (the Recorder's learned talent spells, WoWSims Exporter's saves, Altoholic's spellbook, ForeverDB's talent
captures), each change with its source
and window, a source that stopped saving marked as possibly out of date, a late Battle.net read marked `behind`, and the API's last 3 weeks, which the MCP reads
live from the same VictoriaMetrics (23 days) and keeps nothing.
The quests done follow the same rule: the worn items the API reports count only when the
switch below lets Battle.net data reach your AI. On a multi-user install the "Battle.net data
to my AI" switch in Settings decides, like for the `market` tool. A one-person install has no
such switch: whoever set `VM_URL` is the person.

## Not checked live yet

Guild and achievements are "listed": the endpoints exist for Classic, the exporter reads them,
and nobody has seen Forever's answer yet. If Forever's `/achievements` lists
nothing, the Legacy points read 0 of 65 until that's sorted out.
