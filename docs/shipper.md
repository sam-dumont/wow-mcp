# The shipper

**For:** players who run their own server, and anyone debugging the shipper. **At the end:** you know when it runs, what it keeps on your computer, its files and flags.

`shipper/wow_stats.py` runs on the computer you play on. One file, Python 3.11+
standard library only, run by uv (`uv run --script`) or a plain `python3`
when uv isn't there.

## When it runs

- macOS: a launchd agent (`local.wow-stats`) every 5 minutes, and each time
  the game saves its SavedVariables (logout, `/reload`).
- Windows: a scheduled task (`wow-stats`) at logon and every 5 minutes,
  without a console window.

Each run waits until no file in `WTF` changed for 5 seconds (the game writes
its files one after another; it gives up after 2 minutes and tries next
run), then:

1. **archive**: keeps a version of the addon files it reads (21 file names
   under `_forever_/WTF/`) in `~/WoWArchive/versions`, each time one of them
   changed. Polestar Recorder deletes the chunks its uploader acked at the
   next login, so these versions are the only place every state survives.
   The shipper writes them itself, with Python's standard library: no git,
   nothing else to install, the same on every PC. Off with
   `wtf_archive = false` (below).
2. **extract**: turns what is new into NDJSON in `~/WoWArchive/spool/`:
   the SavedVariables, the combat logs, and Polestar Client's `sent.jsonl`
   when the client is installed (below). `state.json` remembers what was
   already sent, so nothing goes twice.
3. **ship**: POSTs each spool file to `[ship] url`, in posts of at most 4 MB,
   then moves it to `~/WoWArchive/sent/` gzipped. Server down or no network:
   it logs that and the spool waits for the next run. The spool file shrinks
   after each post, so a run cut short resends nothing.
4. **3D files**: at most every 15 minutes, sends the game files the 3D view
   asked for ([The 3D view's files](#the-3d-views-files)).
5. **item facts**: when the game's hotfix cache changed, sends the facts of
   the items the server lacks ([Item facts](#item-facts)).
6. **foreverdb.net** (off unless you turn it on): [Sending to foreverdb.net](#sending-to-foreverdbnet).
7. **update**: at most every 2 hours, asks the same server for a newer
   shipper and takes it ([Auto-update](#auto-update)).

## Auto-update

The shipper updates itself. After a run's own work, at most once every 2
hours, it asks the server it ships to for the current version:
`GET <server>/install/update/shipper`, with the same upload password as
`/ingest`. The answer is the version of the `wow_stats.py` that server
carries (its `VERSION` line), the sha256 of each file, and the release's
signature over both:

```json
{"version": "0.7.0",
 "files": {"wow_stats.py": {"sha256": "9f2c...", "size": 121344},
           "install-mac.sh": {"sha256": "51ab...", "size": 4310}},
 "signature": {"statement": "{\"files\":{...},\"version\":\"0.7.0\"}",
               "signature": "base64 Ed25519 signature"}}
```

Each release signs the statement (the version and every shipper file's
sha256) with the project's Ed25519 key, and the shipper pins the public half
(`UPDATE_KEY` in `wow_stats.py`). The server only passes the statement on, so
whoever takes over a server can't push code to your computer: the shipper
checks the signature first and takes only the files the statement names,
with their hashes. No signature, or one that doesn't check out: it keeps its
version, logs why, and the owner's overview shows "auto-update refused" on
your row. The update line on your start page still works by hand.

When that version is higher than its own and the signature checks out, it
downloads `/install/update/shipper/wow_stats.py` from the same server, checks the
signed sha256 and that the file compiles and names the version announced, writes
it next to itself and renames it into place in one step. The old copy
stays as `wow_stats.py.prev`. The new version runs from the next run on.
When the server's installer for your system (`install-mac.sh` and
`wow-stats.plist`, or `install-windows.ps1`) differs from the copy the
installer left next to the script, the shipper also runs the new installer
once, in the background, to rewrite the launchd agent or the scheduled task.

What it never does:

- **Downgrade.** An equal or lower version is left alone.
- **Talk to anyone else.** Only the server in `[ship] url`, over https (plain
  http only to this computer, `127.0.0.1` or `localhost`), and no redirect.
- **Take an unsigned update.** A server built from a tree between releases
  (or your own fork's, see [Signing your own build](self-host/upgrade.md#signing-your-own-build))
  serves no signature the shipper accepts: it stays on its version.
- **Break the shipping.** No endpoint (a server older than 0.5.1), no network,
  no signature, a wrong hash, a file that doesn't compile: it keeps the running
  version and logs one line (`auto-update: ...; keeping 0.7.0`). An addon
  file it can't read costs that file's events for the run, never the
  shipping or the update check.
- **Touch your config or `state.json`.** They stay where they are; a version
  that changes their format reads the old one.
- **Rewrite a copy you run by hand.** Only the installed script
  (`~/.local/share/wow-stats/wow_stats.py`, `%LOCALAPPDATA%\wow-stats\wow_stats.py`)
  updates itself, not a git checkout.

To pin the version you have, put this at the top of the config, next to
`wow_dir` (your start page then gives the update command once the server
has had a newer version for 7 hours):

```toml
auto_update = false
```

A shipper from before 0.5.1 can't update itself: run the update line once
(below). Shippers from 0.5.1 to 0.6.x check no signature: they take the first
signed release (0.7.0) the old way, on the sha256 alone, and check every
update after it. `/start` says so while the server still sees one: its setup report
carries the shipper's version from 0.5.1 on.

## The 3D view's files

The 3D view draws your characters from the game's own files, with its own
viewer: nothing comes from anyone else. Your shipper reads them from your WoW install (read-only: it opens
the game's storage under `Data/` and never writes there) and sends them to
your own server, the one in `[ship]`, with the same upload password as
`/ingest`:

- it asks `GET <server>/install/assets/need` what the server still wants:
  53 client tables on Forever build 1.60.1.71139 (23 MB per patch). They
  describe character models, gear and spells. The shipper then sends the
  models and textures for the character’s outfits, spell effects, ranged shots,
  last recorded hunter pet or warlock demon, and learned mounts. The models name their skins, skeletons and animations,
  including the rider's seated pose and the mount's walk and run.
- it sends them one by one, at most 96 MB a run, within the same daily
  budget as your events. A file the server already has is never sent again.
  One file can be 48 MB at most (the server's limit, given in its answer to
  `need`; Forever's HD character models are 17 to 28 MB): a bigger one is
  skipped and the log says how many were.

Only what your game has on disk can go: the launcher downloads some files
only when the game needs them, so a look you never saw in game (the Classic
models while you play with the updated ones) may lack pieces. The view draws
without them and lists what's missing. A table's encrypted rows (content not
out yet) go blank.

Nothing goes anywhere but your server. With several people, your files stay
in your own folder there and go with your account. `model3d_files = false`
in the config turns it off; the paperdoll then keeps its silhouette and
the 3D view says why.

## Item facts

Forever adds items the item reference doesn't have yet (a new dungeon's
loot). Your game already knows them: it keeps the rows the server sent it
in its hotfix cache, `_forever_/Cache/ADB/<locale>/DBCache.bin`. The
shipper reads that one file (read-only, never more than 64 MB) and:

- sends `POST <server>/install/items/need` the list of weapons and armour in
  it (id and a checksum of each, about 6,500 items, no names);
- sends the facts of the items the server says it lacks, 500 a post: name,
  slot, armour or weapon type, quality, item level, required level, stat
  allocations, speed, a weapon's damage spread, icon id, sell price;
- once per game patch, the game's item-level budget table (`RandPropPoints`,
  36 kB) and its five weapon damage tables (`ItemDamageOneHand`,
  `TwoHand`, `Ranged`, `Thrown`, `Wand`), which turn the allocations and the
  speed into the tooltip's numbers.

It reads the file again only when it changed, and asks once a day anyway.
An item the reference has is never sent. A cache it can't read (a new
format, a damaged file) sends nothing and says why in the log. Same upload
password and daily budget as `/ingest`; with several people, your facts
stay in your own folder there and go with your account.
`item_facts = false` in the config turns it off.

## Sending to foreverdb.net

Off by default. `foreverdb_send = true` in the config (or the environment
variable `WOW_STATS_FOREVERDB_SEND=1`) makes each run, after the rest of its
work, do what <https://foreverdb.net/send> does in a browser when you pick your
`_forever_` folder and press "Send my latest data", without a login. There is
no Mac build of ForeverDB's own uploader. The file doing it,
`foreverdb_send.py`, sits next to `wow_stats.py` (the installer copies it);
without it, or with the setting off, nothing happens.

- It reads each account's `WTF/Account/<account>/SavedVariables/ForeverDB.lua`
  (never the `.bak`), keeps the sections the page keeps (quests, drops,
  vendors, trainers, beasts, gathering spots, fish, skins, talent builds,
  boss fights, spam counts, auction prices, rares, flights, trails, route
  reports, anonymous game facts), and turns your characters' names in the
  quests' text into `$N`, as the page does (it asks
  `https://foreverdb.net/api/gamewords` for the game's own words first; if
  that fails nothing is sent).
- `POST https://foreverdb.net/api/anon/addon-file`, one request per account:
  the JSON `{"kind":"fdb-upload","v":1,"addonVersion":...,"data":{...},"armory":[]}`
  gzipped, with the headers `Content-Type: application/gzip`, `X-FDB: 1` and
  `X-FDB-Install` (a random code made on the first send and kept in the state
  file, which is how the page tells uploads apart). The anonymous page never
  sends a character snapshot (`armory` is empty), and the Helper's
  `ForeverDB_Helper.lua` needs a Battle.net login there, so it is not read.
  There is no upload key: the page sends none.
- Only what changed: the page's own rule, a SHA-256 of what would be sent,
  per account, remembered in `<archive_dir>/foreverdb-send.json` once the
  site answered 2xx. A file whose size and time did not change isn't even
  read. At most one attempt every 15 minutes; a failed one tries again after
  that. Resending is harmless on the site's side.
- **Your own profile (optional, temporary).** The page credits an upload to
  your ForeverDB profile, and sends the Helper's data too, when you are logged
  in. Its credential is your browser's session cookie `fdb_s`, so until
  ForeverDB ships an official Mac uploader (then this goes away: use that),
  you can put that one cookie in a file and the shipper sends what the
  logged-in page sends: `POST https://foreverdb.net/api/me/addon-file` (no
  `X-FDB-Install`), `ForeverDB.lua` with the data, and `ForeverDB_Helper.lua`'s
  share section (`{"share": ...}`: runs, kills, finds, wishlist ids, tips;
  numbers and ids, never a name or a goal's title, filtered as the page
  does; nothing is sent while it holds no run, kill, find, tip, wish or goal).
  The steps, in Chrome:
  1. Log in at <https://foreverdb.net> with Battle.net.
  2. Press F12 (Developer tools), open Application, Cookies,
     `https://foreverdb.net`, and click the cookie named `fdb_s`.
  3. Copy its Value. Never copy `cf_clearance` or the others: they are
     Cloudflare's and not needed, and the shipper ignores them if pasted.
  4. Paste the value as one line into `~/WoWArchive/foreverdb-session` (or
     the file `foreverdb_session_file` names), then
     `chmod 600 ~/WoWArchive/foreverdb-session`.

  The file is used only if it is a plain file, mode 600 and yours (the log
  says why once when not). Only `fdb_s` is sent, to `https://foreverdb.net`
  and nowhere else, no redirect is followed with it, and it is never logged,
  put on a command line or kept in the state file. The shipper does not
  imitate a browser: if Cloudflare ever answers with a challenge it logs that
  and stops, and does nothing about it. Change detection is kept separately
  for logged-in sends. When the site answers 401 or 403 the session has
  expired: the log says `foreverdb.net session expired: paste a new one into
  <file>` once, ForeverDB.lua goes anonymously as before (the Helper's data is
  not sent) and the same expired value isn't tried again. No file, no
  logged-in sends. `foreverdb_session_file = ""` turns it off.
  **Your armory:** the page sends the characters you tick (name, realm, gear,
  talents, professions, reputations; private until you make them public).
  Here none go unless you list them: `foreverdb_armory = ["Name", ...]`.
- The log has one line per send: `foreverdb: account 1: sent 481162 bytes,
  anon, HTTP 201, quests 241/241, loot 341/341, ...` (`me` instead of `anon`
  when logged in; counts only, no names, no data). The site's answer is the
  proof: a send counts as done when it is 2xx and the answer parses and
  carries the shared counts, and the line shows each section as sent/stored
  (`quests 241/241`). A section the site stored differently (it dedupes some,
  e.g. `botCounts MISMATCH 0/5`), or a character it did not store, is a
  warning on the line only: the file is recorded as sent. No answer, an error
  or no counts at all: the line says `will retry`, and the file is not
  recorded.
- By hand: `python3 foreverdb_send.py --dry-run` prints the size and the
  top-level shape of each request and sends nothing; `--force` sends every
  file now.

## Stats only (no WTF archive)

By default, every run that finds a changed addon file keeps a version in
`~/WoWArchive/versions`. A version holds the files the shipper's readers
read (Polestar, the Recorder, Altoholic's DataStore files, ForeverDB,
Auctionator and the others of `ARCHIVED_SOURCES`, 21 file names) and no
other file of `WTF`: your settings, your macros and the other addons' saves
are not copied. That history is what the shipper reads again by itself after
an update that reads something new (`--backfill` by hand, for everything),
what `--reextract` rebuilds a server from, and the only copy of the Recorder
chunks an uploader already deleted. No git and no other program: a PC keeps
versions from its first run, with nothing to set.

How it is kept:

- **Each content once.** A file's content is stored under its SHA-256 in
  `versions/objects/`, compressed, whole or as the lines that differ from
  the content before it (at most 10 such steps away from a whole copy). A
  read checks the content against its name: a damaged file is left out of
  the version and the log names it.
- **A version** is one small file in `versions/list/`: when it was kept,
  and for each file its content, its size and the time the game wrote it
  ([the contract's "Times"](contract.md#times)). A file that didn't change
  costs a line. A save that changed only a file's time makes no version;
  the new time goes with the next one.
- **A crash leaves it readable.** Every file is written under a temporary
  name, flushed and renamed, and a version only names contents already on
  disk. A run cut in the middle leaves the versions before it whole, and
  the next run keeps the one it missed.
- **The price file once a day.** Auctionator rewrites its whole file at
  every scan (1.8 MB in one line on the PC measured, which no line
  difference shrinks) and holds 21 days of prices per item itself. Its
  first save of a day is kept, the later ones that day are not, and its
  `.bak` (the save before) never. The cost: a re-extraction gives one scan
  a day where the live runs sent each scan (those are in `sent/`).
- **Size.** Nothing is deleted, so it grows with your play: about 1 MB
  per day played on the PC measured (10 days played, a 2.8 MB ForeverDB
  file and a 1.8 MB price file, each saved several times a day), so about
  350 MB for a year played every day. No old version is thinned out: the
  Recorder's file drops what its uploader took, so an old version can be
  the only copy of that play, and a version dropped is a state no later
  reader can read again.

On that PC the archive was a git repository until 0.13.5: 131 versions of
the whole folder, 184 MB on disk. The same 131 versions of the 48 files the
readers read (208 MB of contents) take 19.6 MB in `versions/`: 19.2 MB of
contents (402 whole, 473 as line differences) and 0.3 MB of version files.
One compressed copy per content would take 26.7 MB. Of the 19.2 MB, 12.7
are the price file's 48 saves (0.26 MB each), which a takeover keeps all,
and 6.5 MB the other files. Hence the 1 MB per day played from now on:
0.66 MB of the other files, 0.26 MB for one price file, 0.03 MB of version
files.

**A git archive from before** (`~/WoWArchive/wtf/.git`, made by a shipper
up to 0.13.5 on a PC that had git) is taken over once: each commit becomes
a version with the same files, the same times and the commit's id, in the
commits' order. 20 seconds of it a run, every git call with 10 seconds and
no run past 60; the next run goes on from the commit it reached. A try that
fails (git gone, an error, no answer) is not done: the count and the error
are kept in `versions/git-import.json` and in the run's summary, and the
next try is a day later. When the last commit is in, the log says so, git
is never called again, and everything in `~/WoWArchive/wtf` can be deleted
except `_polestar-client/`. New versions are kept from the first run either
way.

Every run's summary line ends with `file versions kept: N`, or
`file versions NOT kept: <why>`, and the setup report carries the same
(`versions`, `versions_off`), so the owner's overview flags a person whose
PC keeps none.

To keep the stats only, put this at the top of the config, next to
`wow_dir`:

```toml
wtf_archive = false
```

The shipper then reads the game files where they are and keeps no version.
What stays either way, all under `archive_dir`:

| | What | Size |
|---|---|---|
| `spool/` | events not sent yet | empty once the server has them |
| `sent/` | every event sent, gzipped: your own copy, for a new server | grows with your play |
| `state.json` | what was already sent, so nothing goes twice; `state.json.prev` is the one before, used when a power cut leaves the new one unreadable | small |
| `wtf/_polestar-client/sent.jsonl` | the Polestar Client chunks kept beyond its 8 days (only with Polestar Client) | grows with your play |

With the archive on there is also `combatlog/`: each combat log in `Logs/`, gzipped, as
far as it was read (a 13.2 MB log of 49 minutes is 0.87 MB there, about 1 MB per hour
of play with the log on). The game's `Logs` folder is the only other copy, and
`--reextract` reads your fights again from here. It holds the log as the game wrote it,
other players' names included, and never leaves your PC. Not kept with
`wtf_archive = false`.

Without the archive, `--backfill` and `--reextract` have nothing to read:
events a past run missed can only come back while the game files still
hold them. `--replay` still works: it only needs `sent/`. Versions
already kept stay where they are; delete `~/WoWArchive/versions` by hand if
you don't want them.

## The first run sends your whole history

There's no import step. The first run after installing finds nothing in
`state.json`, so it extracts everything already on disk: every character's
SavedVariables, the Recorder chunks still there, the last 8 days of chunks
Polestar Client keeps, and the combat logs in `Logs/`. That can be 100,000
events or more. The log then has one line per feed and per character
(`extract: ...: 23514 events; per feed {...}; per character {...}`) and, for
a big spool file, a progress line after each post
(`ship: ...: 40000/112000 events sent`). Until `[ship] url` is set, all of
it waits in the spool.

**Retention.** VictoriaLogs drops events older than its retention when they
arrive, and still answers 200. The compose kit keeps 100 years. Sending to a
store with a shorter one (the default is 7 days)? Set `retention_days` in
`[ship]`: older events are kept in `~/WoWArchive/too-old/` instead of being
posted into a store that drops them, and the log says how many.

## The combat log

The game writes `Logs/WoWCombatLog*.txt` only while combat logging is on: off
by default, `/combatlog` in game turns it on, and `/console
advancedCombatLogging 1` once adds the damage numbers. ForeverDB's Live mode
or AutoCombatLogger keep it on for you ([FAQ](faq.md)). Each run reads what is
new in each log and sends, built on the PC:

- your fights (`wow-fight`): one event per fight, from the first damage dealt
  or taken to the last, closed after 6 seconds with neither. A miss, an
  absorb, your cast on the mob or a debuff keeps it open. Kills, damage,
  heals, the players in it with their damage and heals, and who killed you.
- the players the log names (`wow-player`): name, when, zone, level, class,
  race, role, dungeon, and whether you were grouped.
- a hunter's or warlock's combat pet (`wow-companion`), for the 3D view.
- one line per log and run saying what was read (`wow-combatlog`).

Never a line of the log itself ([the contract](contract.md)). With the
archive on, each log is also kept gzipped in `combatlog/` (below). When a
newer shipper reads fights or players better, it reads the logs it still
has (in `Logs/` or `combatlog/`) once more, by itself.

Its setup report also says how the log stands on your PC (`combatlog`):
whether there is a `Logs` folder, how many `WoWCombatLog*.txt` it holds, the
day the newest was last written, and from that file's first line its
`COMBAT_LOG_VERSION`, whether Advanced Combat Logging was on and whether this
shipper reads that layout. Your page and the assistant turn that into what
to do: turn logging on, turn Advanced Combat Logging on, update the shipper,
or "nothing written since <day>". No line, name or path from the log.

## Polestar Client's sent.jsonl

Polestar Recorder deletes its chunks from the SavedVariables once Polestar
Client has uploaded them. The client keeps a copy of every chunk its server
accepted in the last 8 days in `sent.jsonl`, so the shipper reads that file
on every run, as a second source of the same chunks: it fills in what the
WTF archive missed (the play before you installed the shipper, a run that
didn't happen). A chunk gives the same events whichever file it came from
(same `source_id`, same durations and XP), and one already sent is never
sent again.
Each run also appends the chunks it hasn't kept yet to its own copy,
`~/WoWArchive/wtf/_polestar-client/sent.jsonl`, which only grows and is
never pruned: as long as the shipper runs once every 8 days, no chunk is lost.

| | Folder (Tauri's app data folder for `gg.polestar.client`) |
|---|---|
| macOS | `~/Library/Application Support/gg.polestar.client/` |
| Windows | `%APPDATA%\gg.polestar.client\` |
| Linux | `~/.local/share/gg.polestar.client/` |

`polestar_client_dir` in the config points it elsewhere. The shipper only
reads `sent.jsonl` there, never the client's tokens or settings, and never
writes to that folder. No Polestar Client, no file: nothing to read, not an
error.

Lines that aren't valid events never leave the PC: they go to
`~/WoWArchive/rejected/` and the log says how many.

## Files

| What | macOS | Windows |
|---|---|---|
| Script | `~/.local/share/wow-stats/wow_stats.py` | `%LOCALAPPDATA%\wow-stats\wow_stats.py` |
| Config | `~/.config/wow-stats/config.toml` | `%APPDATA%\wow-stats\config.toml` |
| Log | `~/Library/Logs/wow-stats.log` | `%LOCALAPPDATA%\wow-stats\wow-stats.log` |
| Archive | `~/WoWArchive` | `%USERPROFILE%\WoWArchive` |
| Polestar Client (read only) | `~/Library/Application Support/gg.polestar.client/sent.jsonl` | `%APPDATA%\gg.polestar.client\sent.jsonl` |
| Background job | `~/Library/LaunchAgents/local.wow-stats.plist` | scheduled task `wow-stats` |
| uv, when none was there | `~/.local/bin/uv` (not added to your `PATH`) | `%USERPROFILE%\.local\bin\uv.exe`, and the Python 3.12 it installs under `%APPDATA%\uv` |
| Polestar Recorder | `_forever_/Interface/AddOns/Polestar_Recorder` | the same |

The installer adds only these. `WOW_STATS_CONFIG` points it at another config file. `config.example.toml`
lists every setting: `wow_dir` (the `_forever_` folder, found by itself in the
usual install places), `archive_dir`, `wtf_archive` (default `true`),
`log_file`, `polestar_client_dir`, `auto_update` (default `true`),
`model3d_files` and `item_facts` (default `true`: [the 3D view's files](#the-3d-views-files),
[item facts](#item-facts)), `foreverdb_send` (default `false`),
`foreverdb_session_file` and `foreverdb_armory` ([Sending to foreverdb.net](#sending-to-foreverdbnet)), and
`[ship]` with `url`, `user`, `password` or `password_file`, and
`retention_days`.

## Flags

- `--dry-run`: extract to stdout, write nothing, send nothing. The quickest
  way to see what it would send.
- `--no-ship`: archive and extract, keep the spool.
- `--backfill`: re-extract every version kept, for what this PC
  hasn't sent yet. Not needed after installing (the first run sends what is
  there), and not needed after an update either: the archive's history
  goes by itself (`archive_history`). Five readers can read a file's
  earlier states from the archived versions: ForeverDB's talent builds and
  worn gear, its PvP snapshot, its quest-kill pace, Altoholic's worn items
  and bags, and Altoholic's spells, reputations, stats, lockouts and sheet.
  Each has a revision, and `state.json` keeps the revision that last walked
  this PC's archive (`archive_history.readers`). A reader with none there
  (a PC that gets this release, a release that adds a reader) or a lower
  one is owed: the next run reads the versions that changed its files, with
  that reader alone, and sends what this PC never sent, under the addon's
  own times. Nothing is typed, on your PC or a friend's.
  - **Bounded.** 20 seconds of versions a run, then the next run goes on
    from the version it reached. On a PC with a git archive from before, it
    starts once that archive is taken over whole (above), since it reads
    from the oldest version on.
  - **A failed try is not done.** When a run of it stops on an error,
    what was read before it is sent and kept, and `archive_history.failed`
    keeps the count, the error and the time of the next try: a day later
    at the soonest, and no run touches the archive until then. The log
    says `archive history (...): ... failed (try 2): ...`, and the summary
    line of every run that sends events repeats it until a try goes
    through. It never gives up.
  - **Nothing twice.** An event whose `source_id` is in `sent/`, in the
    spool or made earlier in the same run is left out, under the id an
    older shipper gave it too (0.13.5's `kill_speed:` for
    `quest_kill_pace:`). If `sent/` was emptied, the history goes again
    with the same ids, times and content, and the server keeps one of each
    (`source_id`, [contract](contract.md)).
  - **The state it shares with the normal run.** The run after an update
    sends the file's current state at its latest capture; when that state
    was captured before too, the history sends it at its first capture.
    The analysis reads the two as one state that began at the first, with
    no change between them. An id made of the content alone (the PvP
    snapshot, the bags) goes once, at the normal run's time.

  `--backfill` itself reads every version for every feed and sends again
  what it finds, snapshots the server has included (harmless: every event
  has a `source_id`). It is not a restore: on a PC that sent everything, it
  finds next to nothing new.
- `--replay`: send every event in `sent/` again, as it went the first time,
  then stop. For a new or emptied server
  ([Back up and restore](self-host/backup.md#restore)). Writes nothing on the PC
  and doesn't need the WoW folder. A damaged file in `sent/` still sends what
  reads whole; the log names it and the run exits 1.
- `--reextract`: read every version kept again from scratch, with a
  record of its own, and send it all. For a server to refill when `sent/` is
  gone too. `state.json` stays byte for byte as it was. The fights come from the
  combat logs kept in `combatlog/`. No line of a log is sent; the ones a shipper up to
  0.13.5 sent are only in `sent/`.
- `--prefill`: sends the [3D view's files](#the-3d-views-files) and the [item facts](#item-facts)
  the server still lacks, now (the background runs wait up to a day), prints how many
  went and exits. Events stay with the background runs.
- `--preflight`: the installers' last step, a checklist with one line per
  check (the WoW folder, Polestar, Polestar Recorder and its switch, each
  optional addon (Auctionator, Altoholic, ForeverDB), saved game data, the server with
  your password, the background program): a check mark, or a cross with the
  one thing that fixes it. Exits 2 only when the install can't work as it is
  (no WoW folder, the password refused, no background program); a missing
  addon is a cross, never a failure. The addon list is
  `docs/videos/steps.json`'s, copied into `ADDONS` (a test keeps them equal).
- `--print-wow-dir`: prints the `_forever_` folder in use and exits. The installers use it.
- `--install-recorder`: puts Polestar Recorder in the AddOns folder: the pinned
  release, its checksum checked; a newer Recorder already there stays. The
  installers run it, so the update command does too, and the auto-update only
  when it sets the background program up again.
- `--talents-check`: what the shipper reads from WoWSims Exporter's file,
  per account, as counts only (entries, readable saves, saves with the
  character's full name, saves matched to one character, characters on the
  account): no name, no build. Read-only, sends nothing.

- `--casc-extract FOLDER --fdids <ids> --tables <names>`: copies the
  game files the 3D view would ask for (file ids, client tables such as
  `ChrModel`) from your WoW install to FOLDER, one file per id plus
  `manifest.json` (what was missing and why). Read-only on the game folder;
  it also takes what each model names (its first skin, skeleton, parent
  skeleton and the animations the 3D view plays). `@file` reads either
  list from a file; `--wow-root` overrides the folder holding `.build.info` (default: the one
  above your `_forever_`). For checking by hand: nothing is sent.
- `--casc-diagnose`: prints how the WoW install's storage is laid out
  (each index's versions and header, the archives' sizes, where the
  encoding table is and whether it reads), never a file's contents. For a
  report when `--casc-extract` fails.

## Addons it reads

Polestar and Polestar Recorder for nearly everything, Auctionator for prices,
Syndicator (equipped items; the bags and the bank, item IDs and counts; currency 3473 "Renown - PvP Rank" only, by id: the PvP
rank), Altoholic (its DataStore files: Characters for `/played` since level 1
and the character sheet, Quests for the quests done before Polestar,
Currencies for currency 3473 only (the PvP rank), Inventory for the worn
items, Containers for the bags and bank, Spells, Reputations, Stats, Agenda
for the lockouts only, Crafts for the professions and recipes; never Mails or
Auctions), Questie (the same
quests, exact), WoWSims Exporter (`WowSimsExporter.lua`, its
`profiles.*.savedCharacters` only: each character's talents, one
`wow-talents` event per change; never its `global` table, which holds
other players),
GearQuestForever and ForeverLevelingBiS (tracked upgrades, spec) for the
gear panel, ForeverDB (optional: its talent capture and its armory snapshot's
worn gear and PvP part, the same rank with the honorable kills; the newest of the three saves wins; also its outbox's kill, looted-corpse
and drop counts, the spots of your quests' objectives, its planner's seconds per quest kill (`quest_kill_pace`, read again from the archive by itself after an update) and what your class trainer's window asked per spell (`trainer_prices`): [the contract](contract.md)),
ForeverDB_Helper (optional: its journal's groupmate entries only, who you
grouped with, in which zone or dungeon, their level, class, race and role;
never their realm or guild, nor the rest of the journal), and LibForeverData, Polestar_QuestDB or Polestar_ItemDB only to
look up quest and item names and item levels.
Missing addons just mean fewer events.

## Something looks wrong

- **Nothing on the page.** Read the log: the last lines say what each step
  did (`archive: version 132 kept, 3 files changed`, `extract: ...`,
  `ship: ... sent (5299 events)`). `unreachable` means the url or the server;
  `401` means the password doesn't match `INGEST_PASSWORD`.
- **Old days missing.** The server's VictoriaLogs drops events older than
  its retention when they arrive. The compose kit keeps 100 years; a
  VictoriaLogs you run yourself defaults to 7 days: set `retention_days` and
  look in `~/WoWArchive/too-old/`. Recorder chunks from before the shipper
  was installed exist only while Polestar Client keeps them, 8 days.
- **A new character doesn't show up.** It needs one logout first, so the game
  writes its SavedVariables. On macOS rerun the installer after that, so
  launchd watches the new folder too.
- **Quest names missing.** Install LibForeverData (or Polestar_QuestDB), then
  run with `--backfill`.

## Update and uninstall

Update: it updates itself (above). By hand, or once for a shipper from
before 0.5.1: `git pull` and rerun the installer, or the update line from
your start page. Config, state and archive stay.

Backup, uninstall and deleting your data are three separate steps:
[Back up and restore](self-host/backup.md) and [Uninstall](self-host/uninstall.md). In
short: uninstalling (macOS `launchctl bootout gui/$(id -u)/local.wow-stats`
and the plist; Windows `schtasks /Delete /TN wow-stats /F`, not
`Unregister-ScheduledTask`: under a Restricted execution policy PowerShell 7
can't load its module) leaves `~/WoWArchive` in place until you delete it.
