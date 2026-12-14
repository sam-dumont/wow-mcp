# The shipper's events

**For:** contributors and anyone writing their own sender. **At the end:** you know every event and field the shipper sends.

What `shipper/wow_stats.py` sends and what `wow-stats ui` expects to read. Any
receiver that stores these lines in VictoriaLogs (with `feed` as the stream
field) works with the UI; the compose kit's is `POST /ingest` on the UI
itself.

```
 the PC you play on                           server
 shipper (launchd / Task Scheduler)  --POST-->  ui /ingest --> VictoriaLogs /insert/jsonline
   1 keep a version of the addon files          (validates, all or nothing)
   2 extract new events to a spool
   3 ship the spool, then move it to sent/
```

## Transport

- `POST <url>` with basic auth (user `wow` by default), body newline-delimited
  JSON, `Content-Type: application/x-ndjson`. The shipper splits files into
  POSTs of at most 4 MB; the UI's ingest refuses more than 8 MB (413).
- 2xx means stored. Anything else: the shipper keeps the spool file and tries
  again on its next run, so a server outage loses nothing.
- 429: the person's daily budget of accepted bytes is used up
  (`INGEST_DAILY_MB`, 512 by default, 0 for none); the rest goes the next day.
  503 with `Retry-After: 60`: more than `INGEST_CONCURRENCY` (4) uploads at
  once and no slot came free within `INGEST_WAIT_S` (10 s).
- The UI's ingest accepts a POST only when every line is a JSON object with a
  `feed` matching `^wow-[a-z]{1,24}$` (otherwise 400, nothing stored). A line
  whose `_time` doesn't parse, is before 2004-11-09 or more than a day ahead
  is stored as `feed: wow-invalid`, at the server's time, with `feed_sent`,
  `ingest_error` and `time_sent`. It sets `component` to `wow` on every line (never the sender's
  value), and forwards the lines to
  VictoriaLogs' `/insert/jsonline` with `_stream_fields=component,feed`,
  `_time_field=_time`, `_msg_field=_msg` and
  `Content-Type: application/stream+json` (with any other type VictoriaLogs
  answers 200 and stores nothing).
- VictoriaLogs drops events older than its retention on arrival: the compose
  kit sets 100 years, its default is 7 days.

## Fields on every event

- `_time`: RFC 3339 UTC with milliseconds, `2026-11-17T15:14:03.120Z`: the
  event's own time, not when it was sent ("Times" below says which one).
- `at_basis`: only on an event whose `_time` is approximate. `commit` means
  it is the archive's capture time, an upper bound (below); `run` means the
  snapshot had no time at all and carries the shipper's clock. Readers pick
  a snapshot with an exact time before an approximate one.
- `feed`: `wow-recorder`, `wow-level`, `wow-dungeon`, `wow-character`,
  `wow-gear`, `wow-bags`, `wow-quests`, `wow-player`, `wow-prices`, `wow-talents`,
  `wow-altoholic`, `wow-foreverdb`, `wow-combatlog`, `wow-fight`, `wow-companion` or
  `wow-setup`.
- `char`: `Name-Surname` as in the WTF folder, `Testchar-Demo`. Polestar's
  account data writes `Testchar Demo` (a space): the UI treats both as one
  character.
- `_msg`: a short human line (Recorder events: the record line, cut to the
  fields the shipper knows for its kind). Never a raw combat log line.
- `source_id`: unique per event, so a resend (`--replay`, `--reextract`,
  `--backfill`) is harmless:
  `rec:<charId>:<chunkSeq>:<line>`, `level:<char>:<level>`,
  `dungeon:<char>:<entered>`, `character:<char>:<seen>`,
  `gear:<char>:<hash>:<epoch>` (the sheet and when it was read: an outfit
  worn again later is a new event; shippers up to 0.7.0-rc.5 sent
  `gear:<char>:<hash>`, which the UI tells apart by `_time`),
  `player:<source>:<player>:<epoch>`,
  `price:<realm>:<item key>:<day>`,
  `cl-run:<digest of the bytes read>`, `fight:<char>:<start, unix ms>`. The UI keeps the newest `_time` per `source_id`
  (then the highest `rev`). An id made of the content alone (the bags, a
  quest set, Altoholic's `altoholic:<kind>:<char>:<hash>`, the PvP rank's
  `<source>:pvp:<char>:<hash>`, `quest_kill_pace:<char>:<hash>` (`kill_speed:` from the shippers of 0.13.5), `trainer_prices:<char>:<hash>`) is told apart by
  its `_time` too: the same state seen again later is a second observation
  and never erases the first (`wowstats/stores.py` `record_id`).
- Numbers are JSON numbers, booleans JSON booleans, names in snake_case.
- `demo: true` only on `dev/seed.py`'s made-up events: the UI shows a DEMO DATA
  banner for those characters.

Never sent: the Battle.net account id or the account folder name.

## Times

Four different clocks, and an event's `_time` is always the earliest one the
shipper knows exactly:

| Name | What it is | Example |
|---|---|---|
| event time | when it happened in the game | a Recorder `turnin` at 19:02:11 |
| observation time | when a source wrote down what it saw: a snapshot file's modification time, a logout stamp in its content | Questie's file saved at logout, 2026-11-17T07:20 |
| capture time | when the shipper kept that version of the file (in `~/WoWArchive/versions`) | a few minutes after the logout |
| processing time | when the shipper extracted or sent it | the run, or a re-extraction weeks later |

Recorder records, levels and dungeons carry their event time. Snapshots
(`wow-quests`, `wow-bags`, `wow-gear` without a Polestar logout, `wow-character`)
carry their observation time: the quest was done by then, maybe long before.
Processing time is never an event's `_time`, except as a last resort when a
snapshot has no time at all (then `at_basis: "run"`).

A file rebuilt from a kept version would read as written at rebuild time.
So each version carries, for every file a re-extraction reads, the
modification time (ns) the live run saw, and for each character folder its
newest file's time (what dates a character Polestar doesn't track). A
re-extraction puts them back, so the same versions give the same `_time`
(and the same `gear:` id) every time, and the same events the live runs
sent. A version taken over from a git archive (shippers up to 0.13.5) has
the times of that commit's capture manifest, `_capture.json`: the same rule,
the same times.

A git commit made before the manifest existed (shippers up to
0.7.0-rc.7) has nothing to put back: its files are dated by the commit's
time, the capture time, and those events carry `at_basis: "commit"`. Read
that `_time` as "seen by then", never as the moment. wowstats.quests words
that evidence "by <day>" instead of "on <day>" and marks it `t_by`.

## Per feed

**`wow-recorder`** (Polestar Recorder chunks): `kind` (`pos`, `unit`,
`combat`, `step`, `kill`, `rep`, `loot`, `offer`, `progress`, `zone`, `xp`,
`skill`, `craft`, `accept`, `turnin`, `complete`, `abandon`, `death`, `level`,
`taxi`, `land`, `ride`, `vendor`, `trainer`, `rest`, `afk`, `encounter`,
`enter`, `session`, `text`...), `map_id`, `x`, `y` when present, `zone` (the
map name when the shipper can resolve it), and per kind what the record holds:
`quest_id`, `level`, `xp`, `xp_max`, `xp_gained` (the change since the
character's previous `xp` record), `money_copper`, `xp_reward`, `npc_id` (with `npc_name` from LibForeverData's NPC table on death, unit, kill, rare and loot records), `item_names` on loot records (a JSON object, item id to name, from LibForeverData's item table; the loot history),
`step`, `guide`. Only known kinds and their known fields go
(`shipper/wow_stats.py` `KINDS` and `REC_DERIVED`): a field past a kind's
spec is dropped, and a kind the shipper doesn't know goes with its time and
`kind` alone, so a Recorder version that records more (other players, say)
sends nothing new until the shipper learns it. Shippers before 0.7.0 sent
the rest in `args`; `/ingest` drops it.

- `duration_s`, computed by the shipper: on `step` (since the previous
  step), and on `zone` and `taxi` for servers before 0.7.0 only. A zone's
  and a flight's time depend on records the shipper may not have read yet,
  so the server works them out from the stored records instead: a zone to
  the next zone record of the session, else the session's last record
  (`wowstats/stores.py` `zone_time`); a flight to the first `land` before
  the next `taxi`, the land's own `seconds` when it has them
  (`taxi_time`).
- `quest_name` on `accept`, `turnin`, `complete`, `abandon` and `fail`: from
  LibForeverData's quest table (`Interface/AddOns/LibForeverData/Data/Quests.lua`),
  else Polestar_QuestDB's, else the quest title the Recorder saw in a `text`
  record. Missing when none knows the quest.
- `login: true` on the first record after more than 2 minutes without any.
  The Recorder starts every 5-minute chunk with a `session` record, so those
  can't tell a login from the next chunk; this flag can.

**`wow-level`** (`Polestar.lua`, `PolestarCharDB.qol.xp.splits[level]`):
`level`, `seconds` (played time in that level), `xp`, `quests`, `kills`,
`partial`; `_time` is the ding that ended the level. Polestar writes a split
when a level ends, so the level being played has none yet. `partial: true`
marks a split where tracking started partway through the level: the ding is
real, the played time is short.

**`wow-dungeon`** (`PolestarCharDB.instanceRuns`): `dungeon_id`, `name`,
`dungeon_kind` (Polestar's `kind`), `level`, `seconds`, `xp`, `left` (when the
run ended) and `resumed` (when it went on after a break, else null); `_time` is
when the run started. A run still going is sent once it is over.

**`wow-character`** (account `PolestarDB.alts.chars`): a snapshot saved at
logout: `level`, `xp`, `xp_max`, `money_copper`, `zone`, `race`, `class`,
`faction`, `realm`, `bind`, `resting`; `_time` is the snapshot's time.
Shippers before 0.7.0 could add `looks` (Narcissus): still stored,
read by nothing (below).

Characters Polestar doesn't track get one too, so every character of the
account shows up: one event each time what is known about it changes
(`source_id` carries a hash of the fields). They come from the character's
WTF folder (`<realm>/<char>/`, written at each login, even with every addon
off) and Syndicator (`SYNDICATOR_DATA.Characters[...].details` and `money`):
`realm` (the folder's name), `race`, `class`, `faction`, `money_copper`, and `source`,
the files that know it (`folder`, `syndicator`, comma-separated). `_time` is
the newest file in the character's folder. A backfill of archived versions
leaves these to the current tree: a rebuilt version holds only the addon
files the extractors read, not the folder's other files that date it.

**`wow-character` with `kind: played`** (optional, Altoholic): `/played` as
DataStore_Characters saved it. Fields: `played_total_s` and
`played_level_s` (DataStore's `played` and `playedThisLevel`, the game's
answer to the `/played` request it sends at every login and `/reload`),
`level` (bits 0-6 of `BaseInfo`, updated at each ding), `logged_out`
(`lastLogoutTimestamp` below 5000000000), `source: altoholic`; `_time` is
`lastUpdate`, the save (the logout). The values are valid for an earlier
moment, the last login or `/reload` before it, which DataStore doesn't
save: `lastUpdate` is rewritten at logout to the same time as
`lastLogoutTimestamp`, so `played + (lastLogoutTimestamp - lastUpdate)`
adds nothing. The UI never needs that moment (below: it anchors to a level
start). `source_id` is `played:<char>:<played_total_s>`. The character
comes from the entry's `name` ("First Last") else its key in
`DataStore_CharacterIDs.Set` (`Default.<realm>.<name>`, any realm; never
`List`, whose indexes shift when a character is deleted). Files: account `SavedVariables/DataStore.lua`
and `DataStore_Characters.lua`; format read from Thaoky's source
(github.com/Thaoky/DataStore and DataStore_Characters, the releases
Altoholic_Forever depends on). Every other reader of
`wow-character` leaves these out (`-kind:=played`): they carry no gold,
zone or race.

**`wow-character` with `source: altoholic`, no `kind`** (optional, Altoholic):
the character sheet as DataStore_Characters saved it, one event each time it
changes, for every character of the roster Altoholic saw logged in. Fields:
`money_copper` (`money`), `xp`, `xp_max`, `rested_xp` (`XP`, `maxXP`,
`restXP`), `zone`, `subzone`, `bind` (`zone`, `subZone`, `bindLocation`),
`level` (bits 0-6 of `BaseInfo`), `logged_out`. Never `guildRankIndex` or
`BaseInfo`'s other bits (class, race, gender). `_time` is `lastUpdate`.
`source_id` is `altoholic:sheet:<char>:<hash>`. The readers of the sheet
take it with Polestar's; one within 2 minutes of a Polestar sheet with the
same money and level is that sheet (the analysis' `snapshots`).

**`wow-altoholic`** (optional, Altoholic): one event per character and
module each time what that module saved for it changes, `source: altoholic`,
`_time` the module's `lastUpdate` for the character (lockouts: the newest
scan). Only the account's own roster; the fields below only (the shipper's
`ALTO_KEYS`, which `/ingest` applies too). `source_id` is
`altoholic:<kind>:<char>:<hash>`. Format read from Thaoky's source (the
2026-10-14 DataStore modules Altoholic_Forever 1.60.005 loads; Forever runs
their mainline branch).

- `kind: spells` (`DataStore_Spells.lua`, `Spells[tab]`): `spells`, a list
  of `[spell id, level]`, level 0 for a known spell, else the level a spell
  still to come opens at (bits 0-7; bits 8+ the spell id); `class`
  (`englishClass`), `known`, `future` (the counts). Tab names aren't sent.
- `kind: reps` (`DataStore_Reputations.lua`, `Factions`): `factions`, a list
  of `[faction id, reaction 1-8, points from the start of neutral]` (bits 3
  negative, 4-7 standing, 8+ points), normal factions only; `n`. Never
  `guildName` or `guildRep`.
- `kind: stats` (`DataStore_Stats.lua`): the "|"-joined strings as numbers:
  `health_max`, `power_type`, `power_max`; `strength`, `agility`, `stamina`,
  `intellect`, `armor` (Base: four stats, no spirit); `melee_dmg_min`,
  `melee_dmg_max`, `melee_speed`, `melee_ap`, `melee_hit_rating`,
  `melee_crit_pct`, `expertise`; the same for `ranged_*` without expertise;
  `spell_bonus_dmg`, `spell_bonus_heal`, `spell_hit_rating`,
  `spell_crit_pct`, `spell_haste_rating`, `mp5`; `dodge_pct`, `parry_pct`,
  `block_pct`, `resilience` (Defense); `honorable_kills`,
  `dishonorable_kills` (PVP, lifetime). No resistances: DataStore saves none.
- `kind: lockouts` (`DataStore_Agenda.lua`, `SavedInstances` and
  `BossKills`): `lockouts`, a list of `{instance, instance_id, expires
  (scan time + reset seconds), extended, raid, bosses: [[boss, 0/1]]}`;
  `weekly_reset_day` (0 Sunday) and `weekly_reset_hour` from the account's
  Agenda options; `n`. Never `Contacts` or `Calendar`.

A module that isn't there, or holds nothing for a character, sends nothing.
Never read: Agenda's Contacts and Calendar, Containers' and Inventory's
guild tables, Mails, Auctions, `Altoholic_Sharing_Options`,
`DataStore_GuildIDs`, `DataStore_CharacterGuilds`.

**`wow-foreverdb`** (the PvP rank; the feed keeps the name of its first
source): `kind: pvp`, one event per character each time its PvP rank
changes, from the newest of three saves (a tie goes to the exact time:
ForeverDB, Altoholic, Syndicator); the same rank from another addon sends
nothing. `source` says which:

- `syndicator`: `SYNDICATOR_DATA.Characters[<char>].currencies[3473]` in
  `Syndicator.lua` (the currency list's discovered entries, rescanned at
  login and on each currency change). `_time` is the character folder's
  newest file (its last login or logout), else the file's own time.
- `altoholic`: `DataStore_Currencies_Characters[<id>].Totals[3473]` in
  `DataStore_Currencies.lua`, bits 0-19 (bits 20+ are this week's
  earnings, not read). `_time` is the row's `lastUpdate`.
- `foreverdb` (optional, ForeverDB 0.38.0+):
  `ForeverDB_DB.armory[<GUID>].pvp` in `ForeverDB.lua` (taken at login,
  level up and logout), `_time` the snapshot's own `time`.

Currency 3473 is the only currency read, by id; nothing else of either
currency table leaves the shipper. The client lists only currencies the
character has met: without 3473 there is no event (unknown, not rank 0).
Only the account's own roster; the fields below only (the shipper's
`FDB_KEYS`). `source_id` is `<source>:pvp:<char>:<hash>`.

- `pvp_rank` (0-14): the game's rank (`rank`, UnitPVPRank) when the client
  has it, else `renown`; `rank_from` says which (`rank` or `renown`).
- `renown`: currency 3473 "Renown - PvP Rank" (0-14), the Forever client's
  rank track. The client of 2026-11 has no UnitPVPRank, so this is the
  rank there.
- `highest_rank`, `foreverdb_hk`, `honor_points` when ForeverDB saved
  them, whichever source gave the rank. `foreverdb_hk` is ForeverDB's `hk`
  (GetPVPLifetimeStats at its snapshot).
- `partial: logout` when ForeverDB's snapshot is a partial one: the addon
  takes it inside the game's logout event, and the game has often dropped
  part of the player's data by then. The mark is the snapshot's `legacy`
  part holding neither `points` nor `perks` (on one real archive, 22 of 34
  logout snapshots). In those the game answers 0 kills whatever the count
  is, so `foreverdb_hk` and `highest_rank` are left out: unknown, never 0.
  A partial snapshot is news only when its rank or honor moved. Shippers
  before this sent the 0 (a real count read 0, 0, 0, 1, 0, 2, 0, 2, 0, 2, 0),
  up to 0.13.5 as `honorable_kills`: on those rows the count is not to be
  trusted. The lifetime count on every row is Altoholic's (`wow-altoholic`
  kind `stats`).

Never read for this kind: the rest of the snapshot (its talents and gear go
as kinds `talents` and `gear`, below; its guild roster never),
ForeverDB's battleground history, `dk` (-64 with no kill in the Forever
client: not a count). The gear advice takes the newest event as the rank
held (`gear.standings_of`).

**`wow-foreverdb`, kinds `obs`, `quest_pos`, `quest_kill_pace` and `trainer_prices`** (optional, ForeverDB 0.58+;
the account's, so no `char`; `extract_foreverdb_own`):

- `kind: obs`: the new batches of `ForeverDB_DB.obs.out` (the addon's outbox,
  Observations.lua) summed, each batch sent once (state keeps the highest
  `seq` per outbox id; `source_id` is `obs:<hash of the outbox id>:<last
  seq>:<part>`, the id itself never leaves). Each batch is what the addon
  counted since its last flush, so events add up. `obs_from`, `obs_to`: the
  seqs covered; `obs_box`: the hash of the outbox id; `obs_numbered`,
  `obs_read`: the outbox's running totals since the shipper started
  counting (shippers after 0.13.5), the batches numbered after the cursor
  and those it read. A count starts at the first batch the shipper sees:
  batches numbered before it (before the install, or before a lost state
  file) left unseen and are no loss. `obs_since` is when that count started.
  Every part of a run carries the same totals, so the server takes the
  largest per outbox and count (`obs_box`, `obs_since`), and adds the counts. A batch numbered but never read left
  the outbox before a save (`coverage.foreverdb`). `obs_kills`: `[[creature, n]]` from `K:<creature>:<n>`, kills
  that gave the XP line (solo only); `obs_looted`: `[[creature, n]]` from
  `k:<creature>:<n>`, corpses the player looted; `obs_drops`: `[[creature,
  item, n]]` from `d:<creature>:<item>:<n>`, what dropped from those corpses.
  At most 400 entries an event. Every other record kind of the outbox is left
  out, and `ForeverDB_DB.relay` (other installs' facts) is never read.
  The server's drop rate of (creature, item) is drops over the larger of
  kills and looted corpses, and a rate over fewer than 5 is not used
  (`wowstats.rates.drop_rate`, `MIN_DROP_KILLS`, the same rule as ForeverDB.net's rates).
- `kind: quest_pos`: one event per quest whose spots changed (at most 300 a
  run). `quest_id`; `spots`: `[[source, objective, map, x, y]]`, source `g`
  (where the game's own quest map put the quest: `ForeverDB_DB.quests[id].gs`;
  objective 0 is the hand-in) or `o` (where an objective advanced: `.obs`);
  `map` is the uiMap id, x and y percent with one decimal.
- `kind: quest_kill_pace` (ForeverDB 0.77+; one per character, `char`; shippers of
  0.13.5 sent it as `kind: kill_speed`, `source_id` `kill_speed:...`, which the server
  reads as the same save): how long the character's "kill N" quest objectives take, for
  planning quest time. Not kill speed: a sample includes finding the mob, respawns, taps and
  drinking, quest kills only (kill speed is `wow-fight`). From `ForeverDB_DB.planCalib[<guid>].bands`
  (PlannerCalib.lua). A band is `floor(level / 5)` (7: levels 35-39, 8: 40-44);
  it keeps the last 9 samples, oldest first, and takes a sample only while the
  character is in it, so it is frozen once he leaves. A `kill` sample is the
  seconds between two progress ticks of one "kill N" objective (within 240 s
  and 250 yards; clamped to 3-120); `item`: seconds per kill while farming a
  drop; `object`: seconds per object. `level`: the level of the latest sample
  (obsChar's `pace.lv`), else the armory snapshot's. `ks_bands`: `[[band, kill,
  item, object]]`, each a list of seconds. `_time` is the file's own time, sent
  again only when the samples or the level change (state `foreverdb_ks`), so
  the archive's history (`archive_history`, by itself after an update) replays its
  versions as the series they were. The run
  speed, the hearth spot, the pooled lists and the GUID are not sent. The
  server's `quest_kill_pace` table and metrics (`wowstats.analysis.prep`): one row
  per save and band; a sample at the 120 s clamp means "two minutes or more", so it is
  left out of the median and counted (`capped`).
- `kind: trainer_prices` (ForeverDB 0.55+; one per character, `char`;
  `extract_trainer_prices`): what a class trainer's window asked, from
  `ForeverDB_DB.trainerPrices.class[<CLASS>]` (TrainerMap.lua). `price_class`: the
  class token; `prices`: `[[spell id, copper]]`, every rank the window listed, the
  ones the character could not train yet too. The price is the game's own, as shown
  to the character who opened the window, its reputation discount included; the
  addon keeps one table per account and class, so each roster character of the
  class gets it. A cost of 0 is one the addon could not read, never free: left
  out. `_time` is the file's own time; sent again only when the table changes
  (state `foreverdb_trainer_prices`). Not read: the table's `prof` (keyed by name
  and the window's status, no rank) and `learn` parts, the older `trainers` table
  (name and status, no spell id), and nothing of the guild roster. The server's
  `trainer_prices` table, and the second basis of a training's amount after the
  purse's own fall (`wowstats.spending`).

**`wow-foreverdb`, kinds `talents`, `gear`, `talents_format` and `gear_format`**
(optional, ForeverDB 0.75+; shipper `extract_foreverdb_armory`): the player's own
characters only (the roster), read by their shape, never by a version number
(the record's `v` stayed 1 while the file went from 65 to 77 tables in five
days).

- `kind: talents`: ForeverDB's talent capture, `ForeverDB_DB.talents[<GUID>]`
  (`seen`, `class`, `level`, `build`), rewritten at each capture. `talents`: the
  build's digits after its layout prefix (`layout`), one per talent in the
  client's order, three trees split by `-`: the same digits as WoWSims
  Exporter's string, read by the server with the same table. When the armory
  snapshot holds the same build, its nodes' ranks and its trees' points must
  add up to the digits, tree by tree, or the part is not read. `_time` is
  `seen`: the newest capture of that build, so a change lies between the
  previous build's capture and it.
- `kind: gear`: the armory snapshot's worn items (`ForeverDB_DB.armory[<GUID>]
  .gear`, at login, level-up and logout): `items` `[[slot, item, enchant,
  ilvl]]`, every worn slot (an empty one is left out). Of each link, the item
  and enchant ids only. `_time` is the snapshot's `time`. From a partial
  snapshot (`partial: logout`, as for kind `pvp`) the items are sent, right
  on every real one checked against the other addons' sheets, and `level`
  is left out: it read one low in 8 of 22.
- Each is sent again only when its content changes (state `foreverdb_armory`).
  `addon_version` and `fdb_v` (the record's `v`) ride along for the server.
- `kind: talents_format`, `kind: gear_format`: a part whose shape is not the
  one above sends nothing for itself and one note with `source: unread` and
  `why` (`capture`, `nodes`, `trees`, `gear`); the first read after it sends one
  with `source: ok`. Dated by the run (`at_basis: run`). Coverage's
  `foreverdb_armory` entry reads the newest: "ForeverDB's talents could not be read:
  its format changed."
- Never read: the snapshot's guild, guild roster, realm, pets, mounts and the
  rest of the record, and the tables `peerRoutes`, `relay`, `botDays`,
  `botCounts`, `knowers` and the outbox records' `c`, `R`, `b`. The file is
  only read; the uploader's ack file is never written.

**`wow-gear`** (the character sheet): one event each time it changes, for
every character of the account (its folder, Polestar's alts, Syndicator). `_time` is the character's logout snapshot in
`PolestarDB.alts.chars` (the moment the game wrote these files), else the
newest of the files' modification times (an observation time, "Times"). `source_id` carries a hash of the
content, so a sheet that goes back to an earlier state is sent again with
the newer time.

- `items`: the equipped items (left out when Syndicator doesn't know the
  character: unknown, readers keep the last sheet's), from the account's `Syndicator.lua`
  (`SYNDICATOR_DATA.Characters[...].equipped`, a Lua array whose index is the
  inventory slot + 1): `slot` (1 head ... 19 tabard), `slot_name`, `item_id`,
  `name` (from the item link), `quality` (0 poor, 1 common, 2 uncommon,
  3 rare, 4 epic, 5 legendary), `item_level` and `req_level` from
  Polestar_ItemDB (`Forever.lua` over `Items.lua`; null when the item isn't
  there).
- `item_level`: the average over the equipped items, shirt and tabard left out.
- `professions`: `skill_id`, `name`, `rank`, from
  `PolestarDB.alts.chars[...].profs` (saved at logout). With Altoholic
  installed (shippers after 0.9.0), also `cap` and `cap_at`: the cap from
  `DataStore_Crafts.lua`'s `Ranks` (rank + cap << 16, the game's skill list
  rescanned at each login and skill-up) and that row's `lastUpdate` (unix
  seconds); a profession only DataStore knows is added. The server takes the
  highest cap that covers the rank, this one or the Recorder's `skill`
  records (`max_rank`), or a dated CharacterExport-Forever cap
  (`max_rank`, `max_rank_at`) saved by shippers before 0.7.0. Without a
  recorded cap it uses the trainer tiers. A later Apprentice reading at
  rank 1–10 with cap 75 starts a new history if the old one had already
  passed that tier. Smaller differences between rank readings keep the
  known cap. A trainer move hedges unless the cap came from DataStore.
- `wanted`: the upgrades the player tracks in GearQuestForever (the
  character's `GearQuestForeverCharDB.hunts` with status `tracked`):
  `item_id`, `name`, `item_level`, `req_level`, `slot_name`, `level`.
  ForeverLevelingBiS keeps no suggestions in its SavedVariables (it computes
  them in game), only the spec.
- No Polestar gear settings. Shippers up to 0.9.0 sent
  `polestar_spec` (Polestar's Stat weights setting), `gear_adjust` (the
  edits in its Adjust weights window) and `min_upgrade` (its smallest
  upgrade worth showing): still stored, read by nothing. The gear scores are
  the spec’s levelling profile through 59 and its PvE or PvP profile at 60 (docs/gear-reference.md).
- No talents. They come from the whole build an addon read
  (`wow-foreverdb` kind `talents`, then `wow-talents`) and from Battle.net's API
  (the exporter's `/specializations`, below): the newest read is in force, and a
  Battle.net read that shows a build an addon's earlier capture has grown out of
  is `behind`, never in force. Shippers before 0.7.0 sent `talents`,
  `talent_ranks`, `talent_nodes`, `talents_level` and `talents_date` from
  Vulcan SimBench's `/simx` export: still stored, read by nothing.
- `spec` (ForeverLevelingBiS, else GearQuestForever's pick) and `spec_from`, the addon it came from
  (`ForeverLevelingBiS` or `GearQuestForever`), `class`, `race`, `faction`.
  No `sex` or `guild` since 0.7.0: both come from Battle.net's profile
  (the exporter). Older events still carry them; nothing reads them.
- `recipes`: the recipes the character knows, per profession, from
  Altoholic's `DataStore_Crafts.lua` (account SavedVariables), as a list of
  `{profession, known: [recipe spell IDs], seen}` (`seen`: how many recipes
  that profession's window listed). Only professions whose window the
  character opened with Altoholic installed; missing otherwise. DataStore
  rescans a profession only when its window opens, so a recipe learned since
  is added from ForeverDB_Helper's journal (`k = "recipe"` entries, when the
  addon is installed) if that profession's list holds its spell. Gear advice
  says "learn the pattern first" or "find the recipe" from it, and never
  "make it now" without it.
- `class_train_level`: the level of the last class trainer visit, from
  Polestar's `PolestarCharDB.classTrainVisit` (the character's
  SavedVariables), for the planner's class trainer errand.

Never sent in `wow-gear`: the money Syndicator keeps next to the gear (it
goes in `wow-character`, for characters Polestar doesn't track), bag and
bank contents (`wow-bags`, below).

**`wow-gear` with `source: "altoholic"`** (Altoholic's worn items, optional;
shipper after 0.13.5): one event per character each time its worn items
change in the account's `DataStore_Inventory.lua`
(`DataStore_Inventory_Characters[id].Inventory[slot 1-19]`: the item link
when enchanted, else the item id; never `DataStore_Inventory_Guilds`).
Only `items` (the shape above, `enchant_id` 0 for an id without a link; no
ammo slot) and `item_level`; `_time` is the row's `lastUpdate`, exact. A
character with two DataStore ids reads the row with the newest `lastUpdate`.
Readers keep Syndicator's, Altoholic's and ForeverDB's worn items apart (the
state history's sources `syndicator`, `altoholic`, `foreverdb`); the page and
`gear` take the newest read of any of them, with the rest of the sheet from
the newest Polestar/Syndicator `wow-gear`, and name the slots where the
sources' newest reads differ (`items_differ`, `worn_sources_differ`).

**`wow-talents`** (the build, optional): one event each time a character's
build or level changes in the account's `WowSimsExporter.lua` (WoWSims
Exporter: `WSEDB.profiles.*.savedCharacters`, which keeps each character's
latest save only; never `WSEDB.global`, whose `inspectHistory` and
`groupSync` hold other players). `talents` is the addon's string (one digit
per talent in the sim's order, `-` between the three trees, trailing zeros
dropped, `"0"` for none), with `level`, `class`, `spec` and
`addon_version`; `source` is `wowsims`, `_time` the save's own time. A save
the shipper can't match to one character of the account is skipped, never
guessed. The server reads the string with the addon's talent table
(`data/wowsims-talents.json`) into the state history (`talent` and
`talent_tree` rows, source `wowsims`), which the page's talent history and
`talent_changes` read beside the Recorder's learned talent spells.

**`wow-bags`** (what the character holds): one event each time the item
IDs or their counts in its bags or its bank change, from the account's `Syndicator.lua`
(`SYNDICATOR_DATA.Characters[...].bags` and `.bank`, Lua arrays of
containers of slots; the bank as it was the last time the character opened
it). `bags` and `bank` are sorted lists of item IDs. `bags_n` and `bank_n`
(shippers after 0.11.2) are the same items with their counts, `[item_id,
count]` pairs sorted by item ID: each slot's `itemCount` summed over stacks
and containers, a slot without a count counted as one. No links, nothing
else from the slots. `bank` and `bank_n` are left out when Syndicator holds
no bank (never opened, or its cache lost): unknown, and readers keep the last
bank they saw. An event with the ID lists and no `*_n` comes from an older
shipper: its counts are unknown, never 0, and readers take each list's counts
from the event that list came from only. A character whose
bags Syndicator hasn't scanned yet sends nothing; one that holds nothing
sends empty lists, so an older list doesn't stay the newest. A change to
one container sends only that container and its counts. Its observation
time is when the game wrote the save containing those contents. The save
gives no date for a banker visit. The latest observation per container is what the character
has: the gear advice lists a held upgrade with its bag or bank as its only
source ("equip it"), and so do the Overview, the plans and the MCP; the
Dungeons panel marks a drop obtained (worn, in the bags or in the bank). The
MCP's `inventory` and the analysis' `inventory` table list the items with
their counts. No page shows the lists themselves. Both tiers' allow lists stay as they were:
`/zogzog/` already has the advice's `sources[].kind` and the panel's
`where`; the public site has no advice.

`wow-bags` with `source: "altoholic"` (shipper after 0.13.5): the same
fields from the account's `DataStore_Containers.lua`
(`DataStore_Containers_Characters[id].Containers[bag].items[slot]` = stack
count + item id << 16, older saves 10 bits for the count): `bags` are bags
0 to 5 and the keyring (bag -1 on Forever), `bank` bags 6 to 12, left out
until the row has a `bankInfo` (the bank never opened). Never the guild
banks, the account bank, void storage or keystones. `_time` is the row's
`lastUpdate`, exact.

**`wow-quests`** (the quests the game says are completed): `kind` is
`completed`, one event per character and `source` each time that source's
set changes. The Recorder only sees the quests handed in while it runs, so
these carry the ones done before Polestar. `quest_ids` is the sorted list,
`n` its length.

- `source: questie`: Questie's `QuestieConfig.char[<"First Surname">].complete`
  (account `Questie.lua`), the game's full set as of the last login with
  Questie on. `_time` is the file's modification time.
- `source: altoholic`: DataStore_Quests' `DataStore_Quests_History[<id>].Quests`
  (account `DataStore_Quests.lua`), the game's set rebuilt 5 s after each
  login, 64 quests per number. The client saves each number with 16
  significant digits and the addon builds it in a double, so in a slot whose
  high bits are set the low ones are lost: only the bits no rounding can have
  changed are sent (`unknown` counts the others, `size` is the game's own
  count). Never sent when the addon's `AutoUpdateHistory` option is off.
  `_time` is its `LastUpdate`.

wowstats.quests joins them with the Recorder's hand-ins, the game's
"already done" flags in `offer` records, the gear only one quest gives
(held: worn, bags or bank, on any gear or bags snapshot), the gear
Battle.net says the character wears now (read live, never stored, never in
the analysis' database) and the quest chains (a quest done means the quests
it needed were done), into the one
"done" set the Dungeons panel, the plan, the gear advice and the MCP use. A
quest the Recorder saw accepted and never handed in, that this set says is
done, closes as "done (inferred)" with the reason (the analysis' `quests`
table, the plan's open quests). No page shows the lists.

**Appearance.** From Battle.net's profile API only (the exporter, below),
for every character it knows; any other character gets its race's default
look. The shipper sends none. The ids are the game's
(ChrCustomizationOption and ChrCustomizationChoice), the ones the 3D view's
recipe reads. A look that doesn't fit the model (a race change) falls back
to the default per option. Shippers before 0.7.0 could send `looks`
on `wow-character` (Narcissus's barber shop): still stored, read by nothing.

**`wow-player`**: one event per sighting of another player, from Polestar's
probe list (`context: seen`: players you targeted or moused over), the
combat log (`grouped`, or `combat` for a player your log saw nearby, once
per player per 10 minutes; a player first seen nearby and grouped with
inside the same 10 minutes has a second event, its id ending `:grouped`)
and ForeverDB_Helper's journal (optional,
`source: foreverdb-helper`: each groupmate once a day, `dungeon` inside a
dungeon or raid, else `grouped`): `player` (`Name-Surname`, the
character-folder form), `context`, `source`, `zone` when known; from
ForeverDB_Helper also `dungeon` (the instance's name), `level` (none when
the game hadn't loaded the unit: its level 0), `class`, `race`, `role`
(`tank`, `healer`, `damage`) and `guildmate` (true when the groupmate's guild,
as the journal wrote it, is the character's own at that time, as the same
journal dates it; false when it is another; absent when the journal gives
no guild for either). The journal's realm, guilds, map id and group size
are never sent. The People tab and the MCP's `players`
read all of them, one row a person whatever named them, a day counted
whichever source saw them (`sources` says what named them and what each can
see: Polestar's probe names a player once a week, so without the combat log a
second day is rare). The journal's "players met" leaves the `combat`
sightings out. Nothing else about another
player is sent (`PLAYER_KEYS`): no realm, no GUID, no position. Shippers
before 0.7.0 also sent `player_realm` and `map_id`; `/ingest` drops them.
Player names are fields, never stream fields. Full view only. A name is text
another person chose, so it follows the game's own rule (`player_name`: a
name, or a name and a surname joined by a hyphen, each 2 to 12 letters,
nothing else) and is never the client's placeholder for a unit it hasn't
named (`Unknown`). The shipper leaves such a sighting out and its log says
how many and why; `/ingest` leaves it out too, counted in its reply
(`names_dropped`), without refusing the upload.

**`wow-gold`** (optional, shippers after 0.15.6; `shipper/wow_stats.py`
`GOLD_KEYS`, screened again at `/ingest`): kind `move`, one per change of
money ForeverDB_Helper's journal ledger saw (`source: foreverdb-helper`):
`delta_copper`, `before_copper`, `after_copper`, `where` (the window open
then: `vendor`, `trainer`, `ah`, `mail`, `flight`, `loot`, `quest`, `other`),
`source_known` (false when no window was open) and `level`. Sent once each,
newer than the last one sent; every journal of a character is one ledger.
A shipper whose state predates the gold reader's current version
(`GOLD_READER`) sends both ledgers once more from their oldest row, under
the same ids (the server keeps each id once). Kind `auction`, one per row of ForeverDB's
auction mail ledger (`ForeverDB_DB.myLedger`, only with its "Keep a profit
and loss ledger from my mail" setting on; `source: foreverdb`): `outcome`
(`sale`, `buy`, `expired`, `cancelled`, `outbid`), `item_id`, `item_name`,
`qty`, `price_copper`, `deposit_copper`, `cut_copper`. Rows alike to the
second are separate events (the second and later carry `:<rank>` in the
id). The ledger is the
account's: it goes to the roster's highest-level character of the house's
faction. Never the buyer, the seller or the house's realm. A server before
this feed stores it unread.

**`wow-prices`** (the account's `Auctionator.lua`,
`AUCTIONATOR_PRICE_DATABASE`): one event per item and scan day, from the
player's own auction house scans.

- Fields: `item_id`, `item_key` (Auctionator's key: `2592`, or `g:4306:0` for
  some items), `item_name` (LibForeverData's or Polestar_QuestDB's item table),
  `price_copper` (the day's lowest price), `price_high_copper`, `available`
  (items listed), `scan_day` (`YYYY-MM-DD`), `realm`, `faction` (only for
  Auctionator keys of the form "Realm Faction"). The LegacyAH addon uses
  the player's faction even at a neutral auctioneer. A realm-only key has
  an unknown faction and stays private. `_time` is the scan day's local
  midnight.
- Each realm's table is a CBOR string (Auctionator 11+); the shipper decodes
  it with the standard library. Days count from 2020-01-01 local time.
- Within a day the numbers only widen (the low only goes down, the high and
  the listed count only go up). The shipper merges the file, its `.bak` and
  what it sent before, and sends the day again with `rev` + 1 when it changed.
  The UI keeps the highest `rev`.
- The shipper only reads the file (in WTF, or the archived versions during a
  `--backfill`), never writes it. Full view only.

**`wow-combatlog`** (`Logs/WoWCombatLog*.txt`, when combat logging is on):
what a run read of one log, in one event (`kind: run`, shipper `cl_run`,
`CL_RUN_KEYS`): `log` (the file's name), `first` and `last` (the first and
last line's own time among those this run read), `lines` (how many it
read), `unread` (the player's damage lines among them whose columns didn't
read), and the header's `version` and `advanced` (Advanced Combat Logging
on or off) as they stand at the end. `_time` is `last`; the character is
the one the log is on at the run's end, and a log with no line of yours on
an account of several characters says nothing. The id is the digest of the
bytes read so far, so the same bytes read again are the same event. The
combat log's coverage reads these (`coverage.combatlog`, `logged`): the log
was on from when to when, with advanced logging or not.

No line of the log is sent (owner, 2026-11-29: "what we need is the useful
data so raw is not necessary"). What the lines hold goes as the fights
(`wow-fight`), the sightings (`wow-player`) and the companions, all built
on the PC. A shipper up to 0.13.5 sent one event per line: `event`,
`zone`, `source_name` and `dest_name` (`CL_KEYS`), any player but you as
`another player`; shippers before 0.7.0 sent the raw line, which `/ingest`
still parses again the same way (`wowstats/otherplayers.py`). Those rows
stay stored. One place still reads them: the combat log's coverage counts
them for a character no fight and no run speaks for (`lines`, the log was
on and an older shipper stored it). The sightings that shipper keyed by the
first name alone (the surname cut, up to 0.13.5) are nobody's day in the
People list: a first name is shared, so they are counted apart
(`sources[].uncounted`) and never joined to a namesake. A shipper after
0.13.7 reads the logs it still has (in `Logs/` or its archive's copies)
again by itself, once, and sends those sightings with whole names under the
character's own key (`PLAYER_READER`); a first-name row is then replaced,
and no longer counted apart, once the log named a player of that first name
on that day.

**`wow-companion`** (from the same combat logs; shipper `emit_companions`): a
hunter's or warlock's latest combat pet, one event each time it changes.
`kind` (the class: `hunter` or `warlock`), `display_id` (its look, from the
game's `Cache/WDB/<locale>/creaturecache.wdb`; 0 when that file doesn't say,
and sent again once it does). `_time` is when the log saw the pet. The
creature's id rides only in `source_id`
(`companion:<char>:<kind>:<time>:<npc>:<display>`); nothing else of the cache
leaves the PC. The 3D view draws the pet beside the character (current view only).

**`wow-fight`** (the player's own fights, from the same combat logs, read the same
incremental way; shipper `fight_send`): one event per fight, summed on the PC, never a
line. A fight runs from the first damage dealt or taken to the last one and ends after
`FIGHT_GAP_S` (6) seconds with neither, at a new `COMBAT_LOG_VERSION` (a login) or another
character. It stays open while the player and a living unit of it still act on each other
(reader 3, shipper `fight_on`): the 6 seconds count from the last damage line or the last
line that proves that, whichever is later. Those lines are an attack that did no damage
either way (a `*_MISSED` line: missed, dodged, parried, blocked, resisted, immune, fully
absorbed; never `EVADE`), a `SPELL_ABSORBED` either way, the player's own cast on that unit,
and a debuff put up, refreshed or stacked either way. "Either way" is by the player or a pet
on a unit of the fight that is not dead, or by such a unit on the player. None of them opens
a fight or moves its end. Reader 2 counted damage lines only, so a pull whose hits a shield
took for more than 6 seconds went as two fights; read again by reader 3 it is one, under the
first half's id, and the server leaves the second half out (`wowstats.analysis.prep`
`superseded`: an older reader's fight or lone death that starts inside a newer reader's
fight). Still open when a run ends, it stays open in `state.json`, so a run that reads
half of it sends the same fight; after 5 minutes of the PC's clock with no new line it is
sent and kept: a line of it the client writes later (it writes the log late) reopens it,
and it goes again, whole, under the same `source_id` with a higher `rev`, which is what a
later full read of the file sends too. `rev` is the reader's own revision times 1,000,000
plus the lines the fight holds (`FIGHT_READER`, 2 since the fight detail, 3 since a fight
stays open while its units act on each other; a shipper before 2 sent the line count alone), so a fight read again by a newer reader replaces the older
copy whatever its line count. A chain pull is one fight
with several kills. Own damage is a `SWING_DAMAGE`, `RANGE_DAMAGE`, `SPELL_DAMAGE`,
`SPELL_PERIODIC_DAMAGE` or `DAMAGE_SHIELD` line whose source the client flags as its own
(affiliation mine: the player, its pet, guardians and totems) onto a unit that isn't;
damage taken is the same lines onto the player from anything not its own.
`SWING_DAMAGE_LANDED` adds nothing: the client writes it beside the `SWING_DAMAGE` of the
same swing, with the same amounts. `_time` is the first damage.

- `end_time` (the last damage, RFC 3339), `duration_s` (at least 1), `active_s` (first to
  last own hit, a pause between two hits counted 3.5 s at most; at least 1).
- `damage` (the player's and its pets', less overkill: the health it took), `damage_pet`
  (their part), `overkill` (apart), `damage_taken` (health lost), `hits` (damage lines
  dealt).
- `kills` and `kill_npcs` (`[[npc id, count]]`, from Creature or Vehicle GUIDs): the
  creatures the player or a pet damaged in the fight whose `UNIT_DIED` came while it was
  open, whoever landed the blow.
- `dps_active` (damage over `active_s`), `dps_fight` (damage over `duration_s`).
- `target_level`, `target_level_min`, `target_level_max`: the levels of the creatures the
  player or a pet damaged, the first weighted by the damage each took, from the advanced
  parameters of the lines whose unit is that creature (a spell's or range hit's dest, a
  `SWING_DAMAGE_LANDED`'s).
- `zone` (the log's last `ZONE_CHANGE`), `unparsed` (own damage lines dealt or taken that
  didn't read, when any: the event then has no `damage`, `damage_pet`, `overkill`,
  `damage_taken` or `dps_*`, never a part sum, and the run's log line says how many of how
  many and why), and with it `layout`, the log's own header (`22,ADVANCED_LOG_ENABLED,0`:
  advanced logging off), which the answers' `coverage.combatlog` turns into the fix.
- No level of the player: the log has none (the last advanced parameter of a player's
  unit is not its level). The server takes the Recorder's level at `_time`.

The fight's detail (reader 2, shipper `fight_detail`), only when every damage line read
(no `unparsed`). Lists are nested in the one event, so a fight sent again replaces all of
its rows at once; `/ingest` stores each as one JSON text field, as `kill_npcs`, and keeps
only the keys below per row (`FIGHT_ROWS`). A key with no value is left out of a row.

- `spells`: `[{id, name, by, damage, overkill, hits, crits, casts}]`, one per spell and
  per who dealt it (`by: "pet"` for the player's pets, guardians and totems, absent for
  the player). Melee is id 0 (`Melee`), a wand its own spell (`Shoot`). `damage` is less
  overkill and sums to the event's `damage`; `crits` are the lines whose critical column
  is `1`; `casts` are the player's `SPELL_CAST_SUCCESS` lines from 6 s before the first
  damage (when no other fight was open) to the last, so an instant spell that does no
  damage (a shield, a heal) is a row with casts alone. `opener`: `{id, name}`, the first
  spell the player cast onto a unit that isn't friendly in that window, else the first
  to land.
- `taken`: `[{kind, npc, name, player, spell, spell_name, damage, hits}]`, the damage
  the player took per source and spell; sums to `damage_taken`. `kind` is `creature`
  (`npc`, `name`), `player` (`player`) or `pet` (another player's pet whose owner no line
  named). `absorbed`: damage a shield took for the player (`SPELL_ABSORBED`), not in
  `damage_taken`.
- `heal_taken`, `overheal_taken` (heals onto the player, the player's own included, the
  first less the second), `heal_done`, `overheal_done` (the player's heals onto anyone).
  These, `absorbed`, `hp_low` and `attackers` count every line read with the fight open:
  from its first damage to 6 s after the last line that kept it open, or to the next fight. `duration_s` stops
  at the last damage, so a heal that ticks on after the kill is in the fight's heals.
- `hp_low`, `hp_low_max`, `hp_low_time`: the player's lowest health in a line of the
  fight whose advanced parameters describe the player (a hit taken, a heal received, the
  player's own cast or swing).
- `attackers` (distinct creatures that attacked the player, a hit or a miss) and
  `attackers_peak` (the most at once, each from its first to its last attack).
- `creatures`: `[{npc, name, level, hp_max, first_s, died_s, damage, damage_others,
  others, damage_to_me, kill_by, kill_player}]`, one per creature the player or a pet
  damaged or that attacked the player, never its GUID. `first_s` and `died_s` are seconds
  from the fight's start to the player's first damage on it and to its death.
  `damage_others` is everyone else's damage on it, the 30 s before the player touched it
  included (`NEAR_S`), `others` how many sources that was. `kill_by` is `self`, `own pet`,
  `player`, `creature` or `unknown`: the source of the damage line that carries an
  overkill, else the `PARTY_KILL` line's; the log has no other line that says, and a
  creature that died to a DoT tick written without overkill and without `PARTY_KILL` is
  `unknown`.
- `damage_others`, `own_share` (`damage` over `damage` + `damage_others`: 1.0 is a solo
  fight), `others` (other players in it) and `other_pets` (their pets whose owner no line
  named: counted, in no row).
- `players`: `[{player, aff, reaction, side, damage, heal_to_me, heal_from_me,
  damage_to_me, damage_from_me, hp_max, died, kill_by, kill_player}]`, the other players
  in the fight: anyone who damaged one of its creatures or opponents, healed the player
  or was healed by the player, and anyone the player damaged or who damaged the player
  (`side: "opponent"`, else `ally`). `player` is the name a `wow-player` sighting has
  (`Name-Surname`, the realm cut by the same `cl_player`, no GUID); a name the log writes
  with a realm that can't be told from it has no `player` and still counts. `aff` is
  `party`, `raid` or `outsider`, `reaction` `friendly`, `neutral` or `hostile`, both from
  the log's unit flags (on a PvE realm the other faction reads hostile and still hits
  the same creature). A pet's damage is its owner's once a line's advanced parameters
  name the owner.
- `pvp` (true when there is an opponent) and `pvp_outcome`: `killed` (an opponent's
  `UNIT_DIED` came with the fight open), `died`, `both` or `neither`. `kills` stays the
  creatures. The log has no duel flag and no class or level of a player: a duel and
  world PvP are not told apart, and an opponent's class is the People list's. Never yet
  read from a real PvP log (2026-11-29: the owner's two logs hold none).
- `auras`: `[{id, name, on, up_s}]`, seconds up inside the fight, `on: "self"` (any
  source) or `on: "target"` (the player's on the fight's creatures, summed). A log that
  starts at a login lists the player's auras in its first lines (`auras_listed`). One
  that starts on `/combatlog` or a reload doesn't: an aura already up is unknown until a
  line mentions it, that fight then lists it in `auras_late` (up since `log_start`, the
  log's `COMBAT_LOG_VERSION` line), and one never mentioned (a form the player stays in)
  is in none of that log's fights.
- `deaths`: `[{s, last, taken}]`, the player's own deaths with the fight open: seconds
  from its start, the last hit (`{kind, npc, name, player, spell, spell_name, amount}`)
  and the damage of the 10 s before per source and spell (`taken`, rows as above; a fall
  is `kind: "environment"`).

Other players' names are in the event since the fight detail (owner, 2026-11-29: "this is
actually what is going to give a history of who you bump into"), which reverses that part
of security review H1 for this feed ([security](security.md)): a name, never a GUID or a
realm, in `players[].player`, `creatures[].kill_player`, `taken[].player` and
`deaths[].last.player`. The shipper and `/ingest` hold each to the rule a sighting's name
follows (`name_refused`: the game's rule for a name, and never the placeholder
`Unknown`). A name that fails leaves its row, which keeps its numbers; the event counts
them in `names_dropped`, and in `names_placeholder` those that were the placeholder.

`/ingest` keeps a fight of at most 231,872 bytes (`FIGHT_MAX_BYTES`: 64 times the biggest
on the owner's logs, 3,623 bytes, and far under the store's limit on one event) and at most
256 rows in each nested list (`FIGHT_ROWS_MAX`; the longest on those logs is 18). A bigger
fight is left out, without refusing the upload, and the reply names it (`left_out`).

They are text other people chose, and they read like any column (owner, 2026-11-29: "it's
PLAYERS NAMES it's not real stuff or identifying data"). What holds them is declared once
(`wowstats.analysis.prep.NAME_COLUMNS`: `fight_players.player` and `.kill_player`,
`fight_creatures.kill_player`, `fight_damage_sources.player`, `fight_deaths.last_player`
and `.sources`). An answer of `play_sql` or `query_metric` that names one of them, or takes
every column of its table, opens with the `untrusted` note the `players` tool's answers
carry, and the profile an analysis is briefed with says so beside the names it quotes.
Not marked yet, for the next stage: a finding that renders a name into its text. That
stage also joins `fight_players.player` to the People list by the whole name: on
rows a shipper up to 0.13.5 stored, a combat sighting is keyed by the first name alone,
and the People list sets those apart.

A fight with no damage dealt sends nothing. The layout read is the one the
log's `COMBAT_LOG_VERSION` line declares, only when a real log has shown it
(`CL_LAYOUTS`): Forever's client (build 1.60.1, `PROJECT_ID` 18) writes version 22, and
with advanced combat logging on (`ADVANCED_LOG_ENABLED,1`) a damage line has 8 source and
dest columns, 3 more for a spell, 19 advanced parameters (their unit's GUID first, its
level last), then amount, base amount, overkill (`-1` for none), school, resisted,
blocked, absorbed, critical, glancing, crushing and, for a spell, `ST` or `AOE`: 37
columns after the event for a swing, 41 for the others. Any other layout (advanced logging
off, another version) isn't guessed: its fights go with `unparsed` and no damage. The log
is read in blocks of 4 MB, never whole. The server's `fights` table and the `kill_speed`
table and metrics (`wowstats.analysis.prep`, the semantic layer's `fights` and
`kill_speed` models) read these; `wow-combatlog` stays out of the analysis. The
detail is the prepared tables `fight_spells`, `fight_damage_sources`, `fight_creatures`
(with each killed creature's XP from the Recorder's kill record of the same npc within
5 s of its death, and its rank: the Recorder's classification, else forever-db's, else
its max health against the typical normal creature's of its level, else unknown, each
with its basis), `fight_players`, `fight_auras` and `fight_deaths`, all joined to
`fights` on `fight_t`. A fight an older shipper read has `fights.detail = 'older
reader'` and no rows there.

A death no sent fight carries goes as a small `wow-fight` event of its own (`lone_death`,
shipper `death_send`): one with no fight open (more than 6 s after the last line that kept one open,
or after nothing but a fall), and one in a fight that is never sent because you dealt no
damage in it. It has the death's time, `zone` and `deaths` (one row: the last hit, the
10 s before per source), no `duration_s` and no damage. The prep lists it in
`fight_deaths` with `fight_t` NULL and makes no fight of it. A death is kept unless its
log file is removed or emptied before the next run reads it: the fight still open at the
end of a run lives in the shipper's state, and a log that is gone or cut short takes it
with it.

**Reading a log again.** A log an older reader read up to some offset (its state has no
`reader`, or a lower one) is read once more from its start, for the fights alone
(`cl_reread`): they go again under their ids with the detail, and no sighting and no
`wow-combatlog` event is built again. Only while the bytes are the ones that were read (the
state's prefix digest); a rewritten log starts over as it always did. With the archive
on, each run also appends the lines it read to `<archive>/combatlog/<log name>.gz`
(`cl_archive`), whole lines only, and `--reextract` reads the fights of every log kept
there. A log an older reader read that is gone from `Logs/` is read again from that copy,
once, for its fights (`cl_reread_kept`); without a copy there is nothing to read again.

**Stored before 0.7.0.** Every shipper up to 0.6.1 sent other players' data
that 0.7.0 no longer sends, and `/ingest` stored it as it came. To find it
(VictoriaLogs deletes whole events, so read what a filter selects before
deleting anything):

| What | LogsQL |
|---|---|
| Raw combat log lines (every name, realm and GUID in range) | `feed:="wow-combatlog" _msg:~"^[0-9]{1,2}/[0-9]{1,2}"` |
| Recorder fields the shipper didn't know (`args`) | `feed:="wow-recorder" args:*` |
| Other players' realms and the sightings' map ids | `feed:="wow-player" (player_realm:* OR map_id:*)` |

The combat log events have no feature reading them, so the first set can
go whole. The other two are real records with one field too many:
deleting them loses the record.

**`wow-setup`** (the shipper's own check, no `char` field): `addons` (the
addons of `docs/videos/steps.json` found in `Interface/AddOns`, id to its
.toc version), `recorder_on` (Polestar Recorder's switch,
`PolestarRecorderDB.enabled`; `unknown` when no account saved it yet),
`polestar_lite` (Polestar's Lite Mode, `PolestarDB.settings.ui.mode` =
`lite` on any account, since Polestar v0.5.0: its dungeon runs and character
sheets stop, `coverage.polestar` turns partial with the fix; `unknown` when
no account saved Polestar's settings yet),
`saved_chars` (how many characters have Polestar's saved data), `off` (per
character, the installed addons it doesn't load: unticked at character select,
or off by default), `update_refused` (why the last auto-update was refused,
only then), `shipper`
(the shipper's own version; missing from one older than its auto-update,
which `/start` then asks to update once by hand), and `versions` (how many
versions of the addon files this PC keeps) or `versions_off` (why it keeps
none: `wtf_archive = false`, or the error that stopped the last run's;
neither from a shipper up to 0.13.5, which kept them only on a PC with
git), and `combatlog` (the combat log on this PC: `folder`, whether `Logs`
is there; `files`, how many `WoWCombatLog*.txt`; `newest`, the UTC day the
newest was last written; from that file's first `COMBAT_LOG_VERSION` line
its `version`, `advanced` (Advanced Combat Logging) and `readable`, whether
this shipper reads that layout; a fact not seen is null; none of it from an
older shipper, and `coverage.combatlog` then keeps its general fix). The owner's overview flags a person whose newest report has
`versions_off`. Sent with
each send, when it changes (the count of versions alone is no change), and
once a day; no folder or path, and no name but the characters' in `off`.
The start page (`/api/me/status` `setup`) and the "Missing:" lines
(`wowstats/missing.py`) read the newest one; it is not game data, so it
counts for nothing else.

## What the UI builds from them

- Header, climb, zones, guide steps, dungeons, deaths, flights: `wow-recorder`,
  `wow-level`, `wow-dungeon`, `wow-character`. The climb's played time is a
  sum over the `wow-level` splits; the Recorder's records only cover the
  time it was on. Kills and quests always name their population
  (`climb_kills`, `climb_quests` by `in_play` in the semantic layer): the
  **completed levels** (a level's split counts, the Recorder's records for
  a level without one) and the **current level so far** (the Recorder's
  records at the level in play, or its split while one grows). The page
  shows the completed levels' totals with the current level beside them;
  the MCP's `character_summary` returns `counts.completed_levels`,
  `counts.current_level` and `counts.including_current_level`.
- Played time, everywhere (the climb's x axis, pace, ETA): logged-in time,
  never calendar time. Finished levels use their split. The level being
  played has no split yet, so its time so far comes from the Recorder: it
  opens a chunk (a `session` record) every 300 s while the game runs, so a
  silence over 315 s is time offline, and the rest adds up to the same
  logged-in time Polestar's splits count (level 31 of the test character:
  9369 s both ways).
- Total played since level 1: only with Altoholic (`kind: played` above).
  Its `/played` is the game's answer at a login, so `played_total_s -
  played_level_s` is the moment that level began; the UI adds that level's
  split and every later one, plus the level in play, so the total is
  current. A snapshot whose session had a ding is skipped (the answer may
  be from the level before), and so is one from a level before tracking
  began. Without one, the climb says "played since tracking began".
  Polestar's own addons don't save `/played`.
- Guide steps: a `step` record with `reason: pick` is the player picking or
  switching guide (its `step` is often empty): listed as "Picked guide ...",
  never counted or timed as a step. Numbered steps show the step's own text
  from the route reference when the guide is in it.
- Gear and professions panel: the newest `wow-gear` event. The public view
  shows it too (no gold in it).
- Journal: one entry per play session. A session ends after more than
  330 s without a Recorder record (`stores.split_sessions`, also the Overview's, the MCP's
  `sessions` and the semantic layer's). Each entry has start,
  end, played time, levels gained, XP, zones (time clipped to the session),
  quests handed in with names, deaths per zone and dungeons. The full view
  adds the players met and the gold change (the logout snapshot after the
  session against the last one before it).
- Prices panel: `wow-prices`, full view only.
- State history (the analysis' `state`, `state_changes`, `state_now`,
  `state_one`, `state_sources`, `state_by_session`;
  `wowstats/analysis/state.py`): every
  snapshot feed above (`wow-gear`, `wow-bags`, `wow-character`,
  `wow-altoholic`, `wow-talents`, `wow-foreverdb` kinds `pvp`, `talents` and
  `gear`) and the
  Recorder's `learn`, `skill`, `level`, `group` and `bind` records, as spans
  of values per source. A change's window runs from the previous stored event
  of the same feed and part (nothing is stored for an unchanged read), a
  Recorder record is the change itself. Polestar and the Recorder alone fill
  it; every optional addon only adds rows, and `state_sources` says which
  sent nothing for the character.
- `as_of` (the full view's `/api/char`, and every MCP answer about one
  character): the newest `_time` of the character's events the answer was
  computed from, UTC to the second. The page and the MCP read one snapshot
  of them (`wowstats/eventcache.py`), so the same `as_of` means the same
  data. It is an event time (the table above), not when the answer was
  built: that is `generated_at`. The public view and the static builds
  leave it out.
