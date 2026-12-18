#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
# Part of wow-forever-coach, GPL-3.0-only: the installers put the license (LICENSE)
# next to this file, and their header names the source of this version.
"""wow-forever-coach: keep the versions of WoW Forever's addon files, extract events, ship them.

Runs every few minutes (launchd on macOS, Task Scheduler on Windows; the
installers next to this file), and on macOS also each time the client saves
its SavedVariables (logout, /reload). Four steps, each safe to rerun:

1. archive: keep a version of the addon files the readers read
   (`_forever_/WTF/`, ARCHIVED_SOURCES) in <archive_dir>/versions each time
   one of them changed (archive). Polestar Recorder deletes the chunks its
   uploader acked at the next login, so only the last few hours survive in
   the file: these versions are the only place every state is kept. The
   shipper writes them itself, with the standard library: no git, no other
   program. Off with `wtf_archive = false` in the config (stats only: the
   events are still extracted, spooled, sent and kept in sent/; --backfill
   has nothing to replay). With the archive on, each combat log is also kept
   gzipped in <archive_dir>/combatlog/, as far as it was read (cl_archive).
   A git archive made by a shipper up to 0.13.5 (<archive_dir>/wtf) is taken
   over into the versions once, a slice a run (git_import).
2. extract: turn what is new in the SavedVariables (Polestar, Polestar
   Recorder, Auctionator, Syndicator and friends for the gear, Questie and
   Altoholic for the quests done before Polestar) and Logs/WoWCombatLog*.txt into NDJSON events in
   <archive_dir>/spool/. docs/contract.md lists every field.
3. ship: POST each spool file to the receiver in [ship] (basic auth): the
   wow-forever-coach ingest endpoint of the compose kit, or any receiver that takes
   the same NDJSON. Sent files go to sent/ gzipped. No [ship] url or no
   network: log it and stop, the spool waits.
4. update: at most every 2 hours, ask the same server for a newer version
   of this file and replace it once the release's signature checks out
   (check_update; `auto_update = false` pins it).

After shipping, the 3D view's files (ship_assets) and the facts of the items
the server's reference doesn't have yet, from the game's hotfix cache
(ship_item_facts; `item_facts = false` turns it off): both only what the
server asks for.

Python standard library only (3.11+). Settings: config.toml, see
config.example.toml (~/.config/wow-forever-coach/ on macOS and Linux,
%APPDATA%\\wow-forever-coach\\ on Windows, or WOW_FOREVER_COACH_CONFIG).

Flags: --dry-run (extract to stdout, write nothing), --no-ship, --backfill
(re-extract every version kept, for events a past run missed),
--replay (send sent/ again, to a new or emptied server), --reextract (read
the whole archive again with a checkpoint of its own, see reextract),
--install-recorder (the installers: put Polestar Recorder in the AddOns
folder, see install_recorder).
"""
