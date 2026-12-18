# The shipper

**For:** hosts and anyone debugging the shipper.

`shipper/wow_stats.py` runs on the PC you play on: one file, Python 3.11+ standard library, run by `uv run --script` or `python3` (built from the modules in `shipper/parts/`: [Development](development.md#architecture)). Install steps: [Getting started](players/getting-started.md). Event format: [the contract](contract.md).

## When it runs

- macOS: launchd agent `local.wow-forever-coach`, every 5 minutes and when the game saves its SavedVariables.
- Windows: scheduled task `wow-forever-coach`, at logon and every 5 minutes.

Each run waits until `WTF` is quiet for 5 seconds (gives up after 2 minutes), then:

1. **archive:** keeps a version of the addon files it reads in `~/WoWArchive/versions`.
2. **extract:** new SavedVariables data, combat logs and Polestar Client's `sent.jsonl` to NDJSON in `~/WoWArchive/spool/`. `state.json` remembers what went.
3. **ship:** POSTs the spool to `[ship] url` in 4 MB posts, then moves it gzipped to `~/WoWArchive/sent/`. Server down: the spool waits.
4. **3D files**, at most every 15 minutes.
5. **item facts**, when the hotfix cache changed.
6. **foreverdb.net**, if turned on.
7. **update**, at most every 2 hours.

The first run sends everything already on disk, often 100,000+ events.

## What it reads

The addons listed in [Addons](reference/addons.md), Polestar Client's `sent.jsonl` (last 8 days of Recorder chunks), and `Logs/WoWCombatLog*.txt` when combat logging is on. From the combat log it sends fights, players seen, a hunter or warlock pet, and one line per log read, never a raw log line. Missing addons mean fewer events. Invalid lines go to `~/WoWArchive/rejected/`.

## Config

`~/.config/wow-forever-coach/config.toml` (Windows `%APPDATA%\wow-forever-coach\config.toml`; `WOW_FOREVER_COACH_CONFIG` overrides). Every key is in `shipper/config.example.toml`.

| Key | Default | What |
|---|---|---|
| `wow_dir` | found | The `_forever_` folder |
| `archive_dir` | `~/WoWArchive` | Versions, spool, sent files |
| `wtf_archive` | `true` | Keep addon file versions |
| `auto_update` | `true` | Update from the server |
| `model3d_files` | `true` | Send game files for the 3D view |
| `item_facts` | `true` | Send facts of items the server lacks |
| `foreverdb_send` | `false` | Send ForeverDB data to foreverdb.net |
| `foreverdb_session_file` | `~/WoWArchive/foreverdb-session` | Your foreverdb.net session, if the file exists |
| `foreverdb_armory` | none | Characters to put in your ForeverDB armory |
| `log_file` | see below | The log |
| `polestar_client_dir` | the client's app data folder | Where `sent.jsonl` lives |
| `[ship] url`, `user`, `password` / `password_file` | empty | Where events go. Empty url: the spool keeps everything |
| `[ship] retention_days` | none | Older events go to `too-old/` instead |

## Auto-update

Every 2 hours at most it asks `GET <server>/install/update/shipper` (upload password). The answer is signed with the project's Ed25519 key; the shipper pins the public half (`UPDATE_KEY`). It takes a newer version only when the signature and each sha256 check out, keeps the old copy as `wow_stats.py.prev`, and never downgrades. Only `https` or localhost, no redirects. `auto_update = false` pins your version.

## The 3D view's files

The shipper asks `GET <server>/install/assets/need` and sends the game files the 3D view wants, read only from your WoW install: at most 96 MB a run, 48 MB a file, within the daily upload budget. Off with `model3d_files = false`.

## Item facts

The shipper reads `_forever_/Cache/ADB/<locale>/DBCache.bin` (read only, 64 MB max), asks `POST <server>/install/items/need`, and sends the facts of items the server lacks (name, slot, type, quality, levels, stats), 500 a post. Off with `item_facts = false`.

## Sending to foreverdb.net

Off unless `foreverdb_send = true` (or `WOW_FOREVER_COACH_FOREVERDB_SEND=1`). `foreverdb_send.py`, next to `wow_stats.py`, sends each account's `ForeverDB.lua` the way <https://foreverdb.net/send> does: anonymous, character names replaced by `$N`, only what changed, at most every 15 minutes. `python3 foreverdb_send.py --dry-run` shows what would go.

To credit your ForeverDB profile and send `ForeverDB_Helper.lua` too:

1. Log in at <https://foreverdb.net> with Battle.net.
2. In Chrome, F12, Application, Cookies, `https://foreverdb.net`: copy the value of `fdb_s` (nothing else).
3. Paste it as one line into `~/WoWArchive/foreverdb-session`, then `chmod 600 ~/WoWArchive/foreverdb-session`.

The cookie goes only to foreverdb.net and is never logged. When it expires the log says so and sends go anonymous again.

## Stats only (no WTF archive)

`wtf_archive = false` keeps no versions. Events are still read, sent and kept in `sent/`, but `--backfill` and `--reextract` have nothing to read.

## Flags

| Flag | Does |
|---|---|
| `--dry-run` | Extract to stdout, write and send nothing |
| `--no-ship` | Archive and extract, keep the spool |
| `--backfill` | Re-read every kept version, send what this PC never sent |
| `--replay` | Send everything in `sent/` again, for an empty server |
| `--reextract` | Rebuild every event from the versions, for when `sent/` is gone too |
| `--prefill` | Send 3D files and item facts now |
| `--preflight` | The installer's checklist; exits 2 only if the install can't work |
| `--print-wow-dir` | Print the `_forever_` folder in use |
| `--install-recorder` | Install the pinned Polestar Recorder |
| `--talents-check` | Counts of what it reads from the talent export file |

## The log

`~/Library/Logs/wow-forever-coach.log` (macOS), `%LOCALAPPDATA%\wow-forever-coach\wow-forever-coach.log` (Windows). Each run says what each step did: `archive: version 132 kept`, `extract: ...`, `ship: ... sent (5299 events)`. `unreachable` means the url or the server; `401` means the password doesn't match `INGEST_PASSWORD`.
