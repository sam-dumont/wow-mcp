# The shipper's events

**For:** contributors and anyone writing their own sender.

What `shipper/wow_stats.py` sends and `wow-forever-coach ui` reads. Any receiver that stores the lines in VictoriaLogs with `feed` as a stream field works; the compose kit's is `POST /ingest` on the UI.

## Transport

| Rule | Value |
|---|---|
| Request | `POST <url>`, basic auth (user `wow`), NDJSON, `Content-Type: application/x-ndjson` |
| Size | Shipper splits at 4 MB; ingest refuses over 8 MB (413) |
| Accepted | 2xx. Anything else: the spool stays and the next run retries |
| 429 | Daily budget used up (`INGEST_DAILY_MB`, 512, 0 for none) |
| 503 + `Retry-After: 60` | Over `INGEST_CONCURRENCY` (4) uploads, no slot within `INGEST_WAIT_S` (10 s) |
| 400 | A line isn't a JSON object or its `feed` doesn't match `^wow-[a-z]{1,24}$`. Nothing stored |
| `wow-invalid` | A line whose `_time` doesn't parse, is before 2004-11-09 or over a day ahead, stored at the server's time |

Ingest sets `component: wow` on every line and forwards to `/insert/jsonline` with `_stream_fields=component,feed`, `_time_field=_time`, `_msg_field=_msg`.

## Fields on every event

| Field | What |
|---|---|
| `_time` | RFC 3339 UTC with ms. The event's own time (see "Times") |
| `at_basis` | Only when `_time` is approximate: `commit` (archive capture time, an upper bound) or `run` (shipper's clock) |
| `feed` | One of the feeds below |
| `char` | `Name-Surname` as in the WTF folder. `Name Surname` is the same character |
| `_msg` | A short human line, never a raw combat log line |
| `source_id` | Unique per event, so a resend is harmless |
| `rev` | Optional. Higher wins for the same `source_id` |
| `demo` | `true` only on `dev/seed.py`'s made-up events |

### `source_id`

The server keeps the newest `_time` per `source_id`, then the highest `rev`. An id built from content alone (bags, a quest set, `altoholic:<kind>:<char>:<hash>`) is told apart by `_time` too: the same state seen later is a second observation (`wow_forever_coach/stores.py` `record_id`).

Never sent: the Battle.net account id or the account folder name.

## Times

`_time` is the earliest clock the shipper knows exactly.

| Clock | What | Used for |
|---|---|---|
| event time | when it happened in game | Recorder records, levels, dungeons |
| observation time | when a source wrote what it saw (file mtime, logout stamp) | snapshots: quests, bags, gear, character |
| capture time | when the shipper kept that file version | `at_basis: "commit"`, read as "seen by then" |
| processing time | when the shipper extracted or sent it | last resort only, `at_basis: "run"` |

Each kept version stores the mtimes the live run saw, so a re-extraction gives the same `_time` and ids.

## Per feed

The exact field lists live in the shipper's key sets (`KINDS`, `ALTO_KEYS`, `FDB_KEYS`, `GOLD_KEYS`, `CL_RUN_KEYS`, `PLAYER_KEYS`, `FIGHT_KEYS`); `/ingest` applies the same lists.

| Feed | From | Fields |
|---|---|---|
| `wow-recorder` | Polestar Recorder chunks | `kind` (`pos`, `kill`, `xp`, `turnin`, `death`, `level`, `taxi`...), `map_id`, `x`, `y`, `zone`, per kind `quest_id`, `level`, `xp`, `xp_gained`, `money_copper`, `npc_id`, `npc_name`, `item_names`, `duration_s` (on `step`) |
| `wow-level` | Polestar XP splits | `level`, `seconds`, `xp`, `quests`, `kills`, `partial`. `_time` is the ding |
| `wow-dungeon` | Polestar instance runs | `dungeon_id`, `name`, `dungeon_kind`, `level`, `seconds`, `xp`, `left`, `resumed`. `_time` is the start |
| `wow-character` | Polestar alts, WTF folder, Syndicator | `level`, `xp`, `xp_max`, `money_copper`, `zone`, `race`, `class`, `faction`, `realm`, `bind`, `resting`, `source` |
| `wow-character` `kind: played` | Altoholic | `played_total_s`, `played_level_s`, `level`, `logged_out` |
| `wow-character` `source: altoholic` | Altoholic | `money_copper`, `xp`, `xp_max`, `rested_xp`, `zone`, `subzone`, `bind`, `level`, `logged_out` |
| `wow-altoholic` | Altoholic DataStore | `kind`: `spells`, `reps`, `stats`, `lockouts` |
| `wow-foreverdb` | ForeverDB, Altoholic, Syndicator | `kind`: `pvp` (rank), `obs` (kill, loot, drop counts), `quest_pos`, `quest_kill_pace`, `trainer_prices`, `talents`, `gear`, `talents_format`, `gear_format` |
| `wow-gear` | Syndicator, Polestar, Altoholic | `items` (`slot`, `slot_name`, `item_id`, `name`, `quality`, `item_level`, `req_level`, `enchant_id`), `item_level`, `professions` |
| `wow-talents` | WoWSims Exporter save | `talents`, `level`, `class`, `spec`, `addon_version`, `source: wowsims` |
| `wow-bags` | Syndicator | `bags`, `bank` (item ids), `bags_n`, `bank_n` (`[item_id, count]`) |
| `wow-quests` | Questie, Altoholic | `kind: completed`, `source`, `quest_ids`, `n` |
| `wow-player` | Polestar probe, combat log, ForeverDB_Helper | `player`, `context` (`seen`, `grouped`, `combat`, `dungeon`), `source`, `zone`, `level`, `class` |
| `wow-gold` | ForeverDB_Helper ledger | `kind: move`, `delta_copper`, `before_copper`, `after_copper`, `where`, `source_known`, `level` |
| `wow-prices` | Auctionator scans | `item_id`, `item_key`, `item_name`, `price_copper`, `price_high_copper`, `available`, `scan_day`, `realm`, `faction` |
| `wow-combatlog` | combat log, one per run | `kind: run`, `log`, `first`, `last`, `lines`, `unread`, `version`, `advanced` |
| `wow-fight` | combat log, one per fight | `end_time`, `duration_s`, `active_s`, `damage`, `damage_pet`, `overkill`, `damage_taken`, `hits`, `kills`, `kill_npcs`, `dps_active`, `dps_fight`, `target_level*`, `zone`, `unparsed` |
| `wow-companion` | combat log + creature cache | `kind` (`hunter`, `warlock`), `display_id` |
| `wow-setup` | the shipper's own check, no `char` | `addons`, `recorder_on`, `polestar_lite`, `saved_chars`, `off`, `update_refused`, `shipper`, `versions` / `versions_off`, `combatlog` |

A fight ends after `FIGHT_GAP_S` (6) seconds with no damage or proof the fight goes on. A fight read again goes out under the same `source_id` with a higher `rev` (`FIGHT_READER` x 1,000,000 + its lines).
