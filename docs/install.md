# Install it for real

**For:** players who run their own server, on one computer or a small box at home. **At the
end:** the server runs, the addons and the shipper are on the computer you play on, and your
climb fills in by itself a few minutes after each logout.

From zero to your climb in a web page, on Windows or a Mac. Count an hour the first time,
most of it waiting for downloads. If you tried [the demo](self-host/demo.md), it's the same
server, without the made-up characters.

It's a hobby project, for hobbyists hosting a few friends: GPL-3.0, no warranty, no support
promise. Expect a few more moving parts than a stats page needs (an OAuth server, a hardened
image, a 3D renderer).

> Every step below was run on a Mac (Apple silicon) from a clean home folder. On Windows the
> shipper's install is tested on every change; the Docker steps follow Docker's and
> Microsoft's own instructions but weren't run on a fresh Windows machine.

Three parts, in this order:

1. [Addons](#1-addons) in the game
2. [The server](#2-the-server): Docker, `docker compose pull` and `up -d`
3. [The shipper](#3-the-shipper): a small program on the computer you play on

Then [troubleshooting](#4-troubleshooting), and [what's next](#next).

Someone already runs wow-stats for you and sent you a `/start` link? Skip this guide:
[Join a friend's server](players/getting-started.md).

On the computer that runs the server, extract the
[release v{{app_version}} kit](https://github.com/sam-dumont/wow-mcp/archive/refs/tags/v{{app_version}}.zip).
The commands use the kit's folder, the one with `README.md` in it, and pull the matching public
image. To build a development checkout, see [Build the image yourself](development.md#build-the-image-yourself).

## 1. Addons

The kit reads what your addons already save. It never talks to the game.

**Polestar** is required; the shipper's installer adds **Polestar Recorder** (its pinned
release, checksum checked, never over a newer copy). The others are optional: each fills more
of the page, and a missing one just leaves its part empty. The list, with links and what each
one adds: [Addons](reference/addons.md). The easiest way to install them is the
[CurseForge app](reference/addons.md#with-the-curseforge-app-recommended).

**Turn the Recorder on.** Without Polestar Client (below), the Recorder
stays off until you type `/psrec on` once in game. It then records on this
computer only, into its SavedVariables, which is all the shipper needs.

Polestar Client ([polestar.guide/client](https://polestar.guide/client)) is optional:
with it the Recorder is on by itself, and the shipper reads the client's copy too, so
nothing is lost either way.

### Turn them on, per character

At the character select screen, click **AddOns** (bottom left). The list
has a drop-down at the top: pick the character you're about to play, or
"All characters". Tick the addons above, then **Okay**. Do it for each
character: a character whose addons are off writes nothing the kit can
read.

The game writes addon data (SavedVariables) only when you log out, exit or
type `/reload`. Nothing reaches the page while you're still logged in, so
after installing everything: log in once with each character, then log out
(or `/reload`).

## 2. The server

### Docker

- **Mac**: [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/).
  Open it once and wait for "Engine running".
- **Windows**: [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
  with the WSL 2 backend (the installer's default). The install needs an
  admin account and a reboot; after that a normal account is fine. Open it
  once and wait for "Engine running".

### Start it

Mac (Terminal), from the kit's folder:

```sh
cd deploy/compose
cp .env.example .env
chmod 600 .env
open -e .env
```

Windows (PowerShell), from the kit's folder:

```powershell
cd deploy\compose
Copy-Item .env.example .env
notepad .env
```

In `.env`, set two lines:

- `INGEST_PASSWORD`: a password of 12 characters or more. The shipper uses
  it to send your events.
- `WOW_STATS_IMAGE`: the image to run, the latest release pinned by its
  digest:

  ```sh
  WOW_STATS_IMAGE={{release_image}}
  ```

  The digest is the image's fingerprint: a tag can be moved to another
  image, a digest can't. Each release's notes on GitHub carry the line for
  that release.

Optional lines while you're there:

- `MODEL3D=off` and `WOW_ITEMS=off`, the **small preset**: no 3D view (the
  shipper stops sending game files), and no item names, icons or tooltip
  cards fetched from wago.tools and Wowhead's file host. For a server with no internet access, or a small
  one. Both default to `on`.
- `VL_MAX_DISK=20GiB` (any size): a ceiling for your game events, see
  [Disk space](#disk-space). Empty (the default): no ceiling.
- `UI_MEM_LIMIT=2g`: more memory for `ui` than the default 1 GiB, for a
  long history, see [Memory](#memory).
- `COMPOSE_FILE=compose.yaml:compose.sqlite.yaml` (on Windows `;` instead
  of `:`): your events in SQLite files instead of VictoriaLogs, see
  [Where your events live](#where-your-events-live).

For a 4 GiB SQLite server that keeps its UI and MCP up during publication, use the
[small-host settings and measurements](self-host/sizing.md#nine-characters-on-a-4-gib-sqlite-host).

Save, then (both systems, still in `deploy/compose`):

```sh
docker compose pull
docker compose up -d
```

The first time it downloads the wow-stats image (and VictoriaLogs, unless you picked the
SQLite files), a few hundred MB. No account or login needed. Then open <http://127.0.0.1:8080>:
an empty page until the shipper sends something.

The [local demo](self-host/demo.md) keeps its invented characters in a separate Compose project.
Since 0.13.1 the kit has all nine classes from level 10 to 60, their models
and simulated armory profiles. Both run without a game install or a Battle.net API key.

`Bind for 127.0.0.1:8080 failed: port is already allocated` means
something else on your computer already uses 8080. Pick another port in
`.env` (`UI_PUBLISH=127.0.0.1:18080`), run `docker compose up -d` again,
and use that port everywhere below, the shipper's `url` too. Same for 8081
with `SITE_PUBLISH`.

### Where your events live

Your game events go to VictoriaLogs by default: a log database in its own container, next to `ui`. It's what the maintainer's own
install runs, and it stays the default. The other option is one SQLite file per person, on a
Docker volume, read by the app itself: one container fewer, nothing to size.

| | VictoriaLogs (default) | SQLite files |
|---|---|---|
| Containers | `victorialogs` plus the kit's three | the kit's three |
| Memory | VictoriaLogs' own, up to 1 GiB (`VL_MEM_LIMIT`) | none of its own: `ui` reads the file |
| Backup | its own snapshots, or the volume ([Back up and restore](self-host/backup.md)) | stop `ui`, `publish` (and `ui-public` if you run it), copy the `events` volume |
| Friends | a second VictoriaLogs that can delete (`FRIENDS_VL_URL`) | a file each in the same volume; removing a friend deletes their file |
| Older days elsewhere | an archive VictoriaLogs (`VL_ARCHIVE_URL`) | no archive: every day stays in the file |
| Look inside with | VictoriaLogs' web UI, Grafana, the page's query box | the page's query box (the LogsQL the app itself uses) |

To use the SQLite files, start with
`docker compose -f compose.yaml -f compose.sqlite.yaml up -d`, or put
`COMPOSE_FILE=compose.yaml:compose.sqlite.yaml` in `.env` (on Windows `;` instead of `:`) so
every `docker compose` command uses both. Pick before your first events arrive: nothing moves
your events from one to the other.

### The three ways in

| Address | What | Who |
|---|---|---|
| <http://127.0.0.1:8081/> | the public view: the character card (level, race, class, gear, professions, talents and their changes with the day and who read them, the 3D character), time per level, dungeons cleared, and each past level's gear. No zones, journal, deaths, gold or other players | anyone you give the address to |
| `http://127.0.0.1:8081/zogzog/#<key>` | the public view plus zones, guide steps, the journal, loot, gear advice, prices and deaths as counts, as a sealed static copy; no other players, no killers, nothing about where the character is now | friends you give the whole link to |
| <http://127.0.0.1:8080/> | the live full view: the same plus the MCP endpoint, the Ask Claude and Ask ChatGPT links and the query box | you |

The two sites on 8081 are files rebuilt after each play session (every 10
minutes the `publish` service checks for new events, and at least once a
day). `/zogzog/` is sealed: every data file is encrypted, and the key is
the part of the link after `#`. Browsers never send that part to a server,
so the key never reaches the server, a log or a proxy. No key or a wrong
one shows "Nothing here."

Print the friends' link with `docker compose run --rm publish zogzog-key link`. Making a new
link, switching the sealed site off, the help page and the pictures:
[Share your page](self-host/sharing.md).

Everything here listens on `127.0.0.1` only, so nobody else on your network reaches it.
Reaching the page by a name rather than an address (`nas.local`)? Add it to
`UI_ALLOWED_HOSTS` in `.env`, or the page answers 421: it won't answer for names it doesn't
know, so a web page can't read yours through your browser. A wider `UI_PUBLISH` needs a login
(`UI_AUTH=basic` and its user and password), or `ui` refuses to start. To reach it from your
phone or the internet, with HTTPS and a login:
[Put it behind a reverse proxy](self-host/reverse-proxy.md).

### Disk space

<details>
<summary>How big it gets, and how to cap it</summary>

Your game events are kept 100 years (`-retentionPeriod=100y` in
`compose.yaml`), so nothing ages out by date. They compress well: 55 copies
of the demo's week, 100,705 events, took 6.5 MiB (VictoriaLogs v1.54.0,
the volume's size right after a flush). They live in
the Docker volume `wow-stats_vl-data`; `docker system df -v` shows its size.

To cap it, set `VL_MAX_DISK` in `.env` (`20GiB`, `500MiB`...) and run
`docker compose up -d`. It becomes VictoriaLogs'
`-retention.maxDiskSpaceUsageBytes`: once the volume passes it, VictoriaLogs
deletes whole days, **the oldest first**, until it fits again. Those events
are gone for good: back up first ([Back up and restore](self-host/backup.md)).
Empty or `0`, the default, means no ceiling.

With the SQLite files, the events live in the volume `wow-stats_events`, one file per person,
and nothing caps them: every day stays. They take more room than VictoriaLogs: four copies of
the demo on different dates, 102,640 events, took 47 MiB (0.9.0, the file after the last
write), and a backup of it compressed to 9.3 MiB.

The other volumes stay small: `wow-stats_site-data` (the friends' sites
and their key, rebuilt after each play session) and `wow-stats_ui-state`
(the plans, the play analysis' findings, the MCP logins, and the game
tables `ui` downloads for item names and the 3D view, in
`MODEL3D_CACHE_DIR=/data/model3d-cache`).

</details>

### Memory

<details>
<summary>When to give `ui` more than 1 GiB</summary>

`ui` is the one that grows with your history: it answers the page and
prepares the AI's analysis, which holds a character's whole history in
memory. The Compose defaults cap `ui` at 1 GiB (`UI_MEM_LIMIT`) and VictoriaLogs at
1 GiB (`VL_MEM_LIMIT`). The publisher and static server have no memory limit.
Leave room for both, and for the host. See [Sizing](self-host/sizing.md) for the
measured peaks and which services ran together.

`ui` reads its own limit and splits it, so a bigger limit is used without
another setting:

| Share | What | At 1 GiB | At 2 GiB |
|---|---|---|---|
| The process (planned) | the app, the knowledge base, the page answers | 448 MiB | 448 MiB |
| Copies | one DuckDB copy per character asked for, shared by the page, the MCP and the planner; the least recently used closes past the cap | 2 (`memory_limit` 144 MB each) | 5 (256 MB each) |
| Workspaces | one query process per character your AI's SQL reads | 1 (a query may add 128 MiB) | 2 (300 MiB) |

The process's 448 MiB is a planning figure, measured on the demo. Real
histories take more: three people took `ui` to 4.1-4.5 GiB at idle. So the
counts above are upper bounds, and what is let in follows the memory left
under the limit at that moment: before a new copy or workspace opens, the
least recently used ones close until it fits, and a query process that
doesn't fit isn't started (the AI's query is refused with "try again in a
minute"). Without a limit nothing changes. After each rebuild of the page
answers, `ui` logs one `"event":"memory"` line with its own memory, the
container's, the allocator's and its caches' sizes.

On the demo with three characters, the main tools, the page and four
uploads, `ui` settled at 650-870 MiB at 1 GiB. Below 1 GiB the split can't
fit a query process: keep 1 GiB as the floor. `ANALYSIS_COPIES_MAX` and
`ANALYSIS_WORKSPACES_MAX` override the counts; `/healthz` shows
`analysis_copies` and `analysis_workspaces`.

</details>

### Battle.net data (optional)

The WoW Token price, your look, talents, and your gear when no addon sent it, with
your own Battle.net API client: [Battle.net data](self-host/battlenet.md).

## 3. The shipper

On the computer you play on. It runs every 5 minutes (on a Mac also each
time the game saves), keeps a version of the addon files it reads, turns
what's new into events and sends them to the server. It needs uv (Python
comes with it) and nothing else.

The versions are in `~/WoWArchive/versions`: every state of the addon files
the shipper reads, which is what `--backfill` and `--reextract` read again.
The shipper writes them itself (no git), and no other file of `WTF` is
copied. About 1 MB per day played on the PC measured. To go without them,
set `wtf_archive = false` in the config (below): the shipper then reads the
game files directly and keeps the stats only.
[docs/shipper.md](shipper.md#stats-only-no-wtf-archive) has how they are
kept and what stays either way.

### Install

You're still in `deploy/compose` from part 2: go back to the kit's folder
first.

**Mac.** [uv](https://docs.astral.sh/uv/getting-started/installation/),
then:

```sh
cd ../..
curl -LsSf https://astral.sh/uv/install.sh | sh
shipper/install-mac.sh
```

Then open a new Terminal window, so `uv` is on your `PATH` for the commands
below (the installer finds it either way).

It copies the script to `~/.local/share/wow-stats/`, makes
`~/.config/wow-stats/config.toml` from the example, and loads a launchd
agent (`local.wow-stats`). No admin password.

**Windows.** In PowerShell, uv, then:

```powershell
cd ..\..
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
powershell -ExecutionPolicy Bypass -File .\shipper\install-windows.ps1
```

Open a new PowerShell window after installing uv, so it's on the `PATH`. The
installer copies the script to `%LOCALAPPDATA%\wow-stats\`, makes
`%APPDATA%\wow-stats\config.toml` from the example, and registers a
scheduled task `wow-stats` (at logon and every 5 minutes, no console
window). No admin rights.

### Fill in the config

Mac: `open -e ~/.config/wow-stats/config.toml`. Windows:
`notepad $env:APPDATA\wow-stats\config.toml`. Set:

```toml
[ship]
url = "http://127.0.0.1:8080/ingest"
user = "wow"
password = "the INGEST_PASSWORD from .env"
```

Your game in an unusual place? Uncomment `wow_dir` at the top and point it
at the `_forever_` folder (the one with `WTF` and `Logs` in it). The
installer looks in `/Applications/World of Warcraft/_forever_` and
`C:\Program Files (x86)\World of Warcraft\_forever_` (then without `(x86)`).
On a Mac, run `shipper/install-mac.sh` again after changing `wow_dir`, so
launchd watches the right folders.

Stats only, no history of your `WTF` folder: add `wtf_archive = false` at
the top of the same file, next to `wow_dir`.

### The first run sends your whole history

There's no import step. Within 5 minutes the first run reads everything
already on disk: every character's SavedVariables, the Recorder chunks
still there, the last 8 days of chunks in Polestar Client's `sent.jsonl`,
and the combat logs in `Logs/`. To start it now and watch it:

Mac:

```sh
uv run --script ~/.local/share/wow-stats/wow_stats.py
```

Windows:

```powershell
uv run --script "$env:LOCALAPPDATA\wow-stats\wow_stats.py"
```

It prints what each step did. A first run looks like this (one account,
two characters, levels 22 to 32 over a week, no combat log; lines
shortened, character names changed):

```
polestar client: kept 310 new chunks in ~/WoWArchive/wtf/_polestar-client/sent.jsonl
archive: version 1 kept, 9 files changed
polestar client: 310 chunks (310 in ~/Library/Application Support/gg.polestar.client/sent.jsonl, 310 kept)
extract: 20261118T141342946827Z.ndjson: 23267 events; per feed {"wow-character": 3, "wow-dungeon": 2, "wow-gear": 1, "wow-level": 10, "wow-player": 92, "wow-prices": 1347, "wow-recorder": 21812}; per character {"Testalt-Demo": 1, "Testchar-Demo": 23266}
ship: 20261118T141342946827Z.ndjson: 14258/23267 events sent
ship: 20261118T141342946827Z.ndjson sent (23267 events)
```

That took about a second. Combat logs make it longer: a long history can
be 100,000 events and a minute or so. "per character" is your check: a
character with 1 or 2 events has only its WTF folder, no addon data yet
(see [A character is missing](#4-troubleshooting)). Reload
<http://127.0.0.1:8080> and your characters are there. The next runs only
send what's new.

### Scheduling

The installers did it. To check:

- **Mac**: `launchctl print gui/$(id -u)/local.wow-stats | grep -E 'state|last exit'`.
  It runs every 5 minutes and each time the game writes its SavedVariables
  (logout, `/reload`). A new character's folder joins the watch list when
  you run `shipper/install-mac.sh` again after its first logout.
- **Windows**: `Get-ScheduledTask -TaskName wow-stats | Get-ScheduledTaskInfo`
  shows the last and next run. Task Scheduler (the app) lists it under
  "Task Scheduler Library" as `wow-stats`.

Both installers are safe to run again (after updating the kit, for example).
Your config and archive stay.

## 4. Troubleshooting

**A character is missing.** Its addons are off, or it hasn't saved yet. At
character select, **AddOns**, pick that character, tick Polestar and
friends; log in, then `/reload` or log out. On a Mac run
`shipper/install-mac.sh` again so launchd watches its new folder.

**Battle.net says 404 for a character.** The profile API doesn't know new
or low-level characters yet. It shows up later by itself; until then the
3D view uses the race's default look, and the card shows the talents an
addon read (ForeverDB, WoWSims Exporter), if any.

**Nothing arrives.** Read the shipper's log, the last lines say what each
step did:

- Mac: `tail -n 30 ~/Library/Logs/wow-stats.log`
- Windows: `Get-Content "$env:LOCALAPPDATA\wow-stats\wow-stats.log" -Tail 30`

`unreachable` is the `url` or a server that's down (`docker compose ps`);
`HTTP 401` is a password that doesn't match `INGEST_PASSWORD`; `no WTF
folder` is `wow_dir`. Unsent events wait in `WoWArchive/spool/` and go with
the next run that works.

**Events marked too old.** The log says `events older than the receiver's
retention (N days) kept in .../too-old, not sent`: `retention_days` is set
in the config's `[ship]`. It's for a store that drops old events; the kit's
server keeps 100 years, so delete that line, move the files back into the
spool and run the shipper (Mac: `mv ~/WoWArchive/too-old/* ~/WoWArchive/spool/`;
Windows: `Move-Item $env:USERPROFILE\WoWArchive\too-old\* $env:USERPROFILE\WoWArchive\spool\`).

**The look is wrong.** The look comes from Battle.net only (the exporter,
every 2 hours). Changed it at a barber? Wait for the next read.
No Battle.net client on your server, or a character it doesn't know yet:
the race's default look.

**`/played` before Polestar is unknown.** The page counts played time from
Polestar's level splits, which start the day Polestar did: "played since
tracking began (level N)". Install Altoholic and log in once: its `/played`
turns that into "played since level 1".

## Next

- Your AI on your character: [Connect your AI](ai/connect.md). On this same computer, Claude
  Code needs one command and no login.
- Reach it from your phone, share it with friends, add HTTPS: [The host guide](self-host/production.md).
- Keep it: [Back up and restore](self-host/backup.md), [Upgrade](self-host/upgrade.md).
- Remove it: [Uninstall](self-host/uninstall.md).
