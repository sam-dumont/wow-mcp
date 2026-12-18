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

from __future__ import annotations

import argparse
import base64
import bisect
import calendar
import contextlib
import csv
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

# The release this file belongs to: pyproject's version, moved with it at each
# release (tests/test_shipper_update.py keeps them equal). The server reads
# it from the file it serves, auto_update compares it, and the setup report
# carries it (/start asks an install without it to update once by hand).
VERSION = "0.16.28"

WINDOWS = os.name == "nt"
HOME = Path.home()
WOW_CANDIDATES = [
    Path("/Applications/World of Warcraft/_forever_"),
    Path(r"C:\Program Files (x86)\World of Warcraft\_forever_"),
    Path(r"C:\Program Files\World of Warcraft\_forever_"),
]
# NO_REAL_WOW=1 (the test suite, an agent): only a WoW folder under a temp
# directory, never the player's real install, not even read-only or by
# default (2026-11-20: an agent's check ran on the owner's own files).
SANDBOX = os.environ.get("NO_REAL_WOW") == "1"
if SANDBOX:
    WOW_CANDIDATES = [Path(tempfile.gettempdir()) / "wow-forever-coach-no-real-wow" / "_forever_"]


def temp_roots() -> list[Path]:
    return [Path(p).resolve() for p in {tempfile.gettempdir(), "/tmp", "/private/tmp"} if Path(p).exists()]


def in_temp(p: Path) -> bool:
    """A fixture's folder: under a temp directory."""
    try:
        r = Path(p).expanduser().resolve()
    except OSError:
        return False
    return any(r == t or t in r.parents for t in temp_roots())


# 1.0.0 renamed wow-stats to wow-forever-coach (migrate.py moves an install):
# the environment is WOW_FOREVER_COACH_*, and 0.16's WOW_STATS_* is read for
# one more version when the new name is unset.
OLD_NAME, NEW_NAME = "wow-stats", "wow-forever-coach"
ENV_PREFIX, OLD_ENV_PREFIX = "WOW_FOREVER_COACH_", "WOW_STATS_"
_OLD_ENV_SEEN: set[str] = set()


def env_value(name: str, default: str | None = None) -> str | None:
    """The variable `name` (WOW_FOREVER_COACH_<X>), else 0.16's WOW_STATS_<X>
    (with a deprecation line on stderr; the log gets old_env_used()), else
    default."""
    v = os.environ.get(name)
    if v is not None:
        return v
    old = OLD_ENV_PREFIX + name.removeprefix(ENV_PREFIX)
    v = os.environ.get(old)
    if v is None:
        return default
    if old not in _OLD_ENV_SEEN:
        _OLD_ENV_SEEN.add(old)
        if sys.stderr is not None:
            print(f"{old} is deprecated: set {name} (the next version reads only the new name)", file=sys.stderr)
    return v


def old_env_used() -> list[str]:
    """The old variable names this run read."""
    return sorted(_OLD_ENV_SEEN)


def config_path() -> Path:
    """The config: WOW_FOREVER_COACH_CONFIG, else the platform's place. A
    path under 0.16's folder (a 0.16 shipper passes its own to the installer)
    reads the moved copy once migrate.py moved it, and 0.16's place is read
    while a move that failed left the config there."""
    base = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming")) if WINDOWS else HOME / ".config"
    given = env_value("WOW_FOREVER_COACH_CONFIG")
    p = Path(given).expanduser() if given else base / NEW_NAME / "config.toml"
    if p.is_relative_to(base / OLD_NAME):  # the moved copy first: the old place may be the link to it
        other = base / NEW_NAME / p.relative_to(base / OLD_NAME)
        return other if other.exists() else p
    other = base / OLD_NAME / p.relative_to(base / NEW_NAME) if not given else None
    return other if other is not None and not p.exists() and other.exists() else p


def default_log() -> Path:
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "wow-forever-coach" / "wow-forever-coach.log"
    if sys.platform == "darwin":
        return HOME / "Library" / "Logs" / "wow-forever-coach.log"
    return HOME / ".local" / "state" / "wow-forever-coach" / "wow-forever-coach.log"


# Set by configure() from config.toml; these are the defaults.
CONFIG: dict = {}
WOW = WOW_CANDIDATES[0]
ARCHIVE = HOME / "WoWArchive"
REPO = ARCHIVE / "wtf"
STATE = ARCHIVE / "state.json"
SPOOL = ARCHIVE / "spool"
SENT = ARCHIVE / "sent"
REJECTED = ARCHIVE / "rejected"
TOO_OLD = ARCHIVE / "too-old"
LOG = default_log()

QUIET_S = 5  # the client writes its files one after another: wait for 5 s of quiet
QUIET_MAX_WAIT_S = 120
POST_MAX_BYTES = 4 * 1024 * 1024
# In the git archive of a shipper up to 0.13.5 (git_import reads them, nothing
# writes them any more): the addon list of each commit, and its capture
# manifest, the mtime (ns) every file it rebuilds had when it was captured,
# the observation time the live run read. Git keeps no mtimes, so without it
# a rebuilt file reads as written at rebuild time (review 4, B). The version
# store keeps both in each version (archive).
ADDONS_FILE = "_addons.tsv"
CAPTURE_FILE = "_capture.json"
# The files a version keeps: what the readers read, and so what a rebuild of
# a version holds (archive, archived_versions).
ARCHIVED_SOURCES = re.compile(
    r"^Account/[^/]+/(SavedVariables/(Polestar|Polestar_Recorder|Auctionator|Syndicator"
    r"|ForeverLevelingBiS|DataStore|DataStore_Characters|DataStore_Crafts|DataStore_Quests"
    r"|DataStore_Reputations|DataStore_Currencies|DataStore_Inventory|DataStore_Containers"
    r"|DataStore_Spells|DataStore_Stats|DataStore_Agenda"
    r"|Questie|ForeverDB|ForeverDB_Helper|ForeverProfiteer"
    r"|WowSimsExporter)\.lua(\.bak)?"
    r"|[^/]+/[^/]+/SavedVariables/(Polestar|Polestar_Recorder"
    r"|GearQuestForever)\.lua(\.bak)?)$")
# No console window for git (git_import) when Task Scheduler runs us with pythonw.
NO_WINDOW = {"creationflags": 0x08000000} if WINDOWS else {}


def configure() -> None:
    global CONFIG, WOW, ARCHIVE, REPO, STATE, SPOOL, SENT, REJECTED, TOO_OLD, LOG
    p = config_path()
    try:
        CONFIG = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        CONFIG = {}
    path = lambda v: Path(os.path.expandvars(str(v))).expanduser()
    if CONFIG.get("wow_dir"):
        WOW = path(CONFIG["wow_dir"])
    else:
        WOW = next((c for c in WOW_CANDIDATES if (c / "WTF").is_dir()), WOW_CANDIDATES[0])
    ARCHIVE = path(CONFIG.get("archive_dir", HOME / "WoWArchive"))
    REPO, STATE = ARCHIVE / "wtf", ARCHIVE / "state.json"
    SPOOL, SENT, REJECTED = ARCHIVE / "spool", ARCHIVE / "sent", ARCHIVE / "rejected"
    TOO_OLD = ARCHIVE / "too-old"
    LOG = path(CONFIG.get("log_file", default_log()))
    if SANDBOX and not in_temp(WOW):
        raise SystemExit(f"NO_REAL_WOW=1: refusing the WoW folder {WOW} (not under a temp directory)")


DRY = False  # --dry-run: the log goes to stderr only


def set_dry(on: bool) -> None:
    """main(): --dry-run and the read-only modes."""
    global DRY
    DRY = on


def log(*parts: object) -> None:
    line = " ".join([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *map(str, parts)])
    if sys.stderr is not None and (DRY or sys.stderr.isatty()):
        print(line, file=sys.stderr, flush=True)
    if DRY:
        return
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def flush_fd(fd: int) -> None:
    """fsync, and on macOS the real one: there os.fsync leaves the data in
    the drive's own write cache, which a power cut loses; F_FULLFSYNC asks
    the drive to empty it. A filesystem that refuses it (some network
    shares) gets the plain fsync, and so does a Python whose fcntl has no
    F_FULLFSYNC (only macOS builds define it). One place, so every flush of
    the shipper's durability (docs/guarantees.md) is the same one."""
    if sys.platform == "darwin":
        import fcntl  # not on Windows, and only needed here

        full = getattr(fcntl, "F_FULLFSYNC", None)
        if full is not None:
            try:
                fcntl.fcntl(fd, full)
                return
            except OSError:
                pass
    os.fsync(fd)


def fsync_dir(d: Path) -> None:
    """Puts d's entries on the disk: a rename or a new file is a change to
    the directory, which fsync on the file doesn't cover. Without it a
    power cut can keep one rename and lose another (the state's and not
    the spool's: two directories). Not on Windows: os.open can't open a
    folder there (no O_DIRECTORY, PermissionError) and Python has no
    portable way to flush one; NTFS journals its metadata and os.replace
    is MoveFileEx, which is as far as it goes. A filesystem that refuses
    (some network shares) is left as it is: the rename happened."""
    if WINDOWS:
        return
    with contextlib.suppress(OSError):
        fd = os.open(d, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            flush_fd(fd)
        finally:
            os.close(fd)


def fsync_path(path: Path) -> None:
    """A file written by someone else (shutil, zipfile) to the disk."""
    with path.open("ab") as fh:  # write access: Windows' fsync needs it
        flush_fd(fh.fileno())


def append_durable(path: Path, data: bytes, gz: bool = False) -> None:
    """Appends data (as one gzip member when gz) and puts it on the disk
    before returning, the new file's directory entry too: what calls it
    shortens the spool next, and then this is the only copy. One fsync
    per call."""
    new = not path.exists()
    with path.open("ab") as fh:
        if gz:
            with gzip.GzipFile(fileobj=fh, mode="wb") as dst:  # closing it ends the member, not fh
                dst.write(data)
        else:
            fh.write(data)
        fh.flush()
        flush_fd(fh.fileno())
    if new:
        fsync_dir(path.parent)


# ---------------------------------------------------------------------------
# Extract: one WTF tree (the live folder, or a kept version rebuilt)
# ---------------------------------------------------------------------------

def accounts(wtf: Path) -> list[Path]:
    base = wtf / "Account"
    return sorted(p for p in base.iterdir() if p.is_dir() and p.name != "SavedVariables") if base.is_dir() else []


def char_sv_dirs(acct: Path) -> list[Path]:
    return sorted(p for p in acct.glob("*/*/SavedVariables") if p.is_dir())


ARCHIVE_ERROR = ""  # why this run kept no version, when it should have (main)


def set_archive_error(why: str) -> None:
    global ARCHIVE_ERROR
    ARCHIVE_ERROR = why


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the upload password elsewhere: refused."""

    def redirect_request(self, *a, **k):
        return None


# ------------------------------------------------------- from wow-stats (0.16)

# 1.0.0 renamed the project: the folders, the log, the launchd agent and the
# scheduled task moved from wow-stats to wow-forever-coach, and the
# environment from WOW_STATS_* to WOW_FOREVER_COACH_*. A 0.16 shipper updates
# itself into this version in its old folder (it asks the server for
# wow_stats.py by that name, which is why the file keeps it), then runs the
# new installer, which stops the old agent, calls --migrate and sets up the
# new one. migrate() is also every run's first step, for what that missed.
# Left in an old folder that could only be copied (a file in use on Windows):
# the next runs leave that folder alone.
MOVED_MARK = f"MOVED-TO-{NEW_NAME}.txt"
# The installers move the config before the new agent runs, and stop the old
# agent only once it does: meanwhile (or for good, when an installer stops
# halfway) 0.16 keeps running and reads its config at the old place. A moved
# config folder leaves a link there; the installers remove it with the old
# agent. Linux has no installer and no 0.16 agent: the run that moves it is
# the new code, so no link.


def _roots() -> tuple[Path, Path]:
    """(the config's parent, the program's parent) per platform."""
    if WINDOWS:
        return (Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming")),
                Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")))
    return HOME / ".config", HOME / ".local" / "share"


def legacy_install_dir() -> Path:
    """Where a 0.16 installer put the script."""
    return _roots()[1] / OLD_NAME


def legacy_moves() -> list[tuple[Path, Path]]:
    """(old, new) for each folder and file a 0.16 install kept under the old
    name, in the order they move: the logs first, out of the folders they
    sit in (the program's folder on Windows, which moves last)."""
    conf, prog = _roots()
    if WINDOWS:
        old_logs, new_logs, moves = prog / OLD_NAME, prog / NEW_NAME, []
    elif sys.platform == "darwin":
        old_logs = new_logs = HOME / "Library" / "Logs"
        moves = [(old_logs / f"{OLD_NAME}.launchd.log", new_logs / f"{NEW_NAME}.launchd.log")]
    else:
        old_logs, new_logs = HOME / ".local" / "state" / OLD_NAME, HOME / ".local" / "state" / NEW_NAME
        moves = []
    moves += [(old_logs / f"{OLD_NAME}{s}", new_logs / f"{NEW_NAME}{s}") for s in (".log", ".log.1")]
    if not WINDOWS and sys.platform != "darwin":
        moves.append((old_logs, new_logs))
    return [*moves, (conf / OLD_NAME, conf / NEW_NAME), (prog / OLD_NAME, prog / NEW_NAME)]


def _copy(old: Path, new: Path) -> None:
    """old to new through a temporary sibling, so a failed copy leaves no
    half folder under the new name."""
    tmp = new.with_name(f".{new.name}.migrating")
    if tmp.is_dir():
        shutil.rmtree(tmp)
    elif tmp.exists():
        tmp.unlink()
    try:
        if old.is_dir():
            shutil.copytree(old, tmp, symlinks=True)
        else:
            shutil.copy2(old, tmp)
        os.replace(tmp, new)
    except BaseException:
        if tmp.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            tmp.unlink(missing_ok=True)
        raise


def migrate_path(old: Path, new: Path) -> list[str]:
    """One old folder or file to its new name: one rename when the new one
    doesn't exist, else a copy that keeps the old one (marked). When both
    exist, a folder's entries the new one lacks move in and the new one's
    stay; a file stays where it is. What happened, one line each."""
    if not os.path.lexists(old) or (old.is_dir() and (old / MOVED_MARK).exists()):
        return []
    if old.is_symlink() and os.path.lexists(new) and old.resolve() == new.resolve():
        return []  # the link a move left for 0.16 (link_old_config)
    if not os.path.lexists(new):
        new.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(old, new)
            return [f"moved {old} to {new}"]
        except OSError as e:
            first = e
        try:
            _copy(old, new)
        except OSError as e:
            return [f"could not move {old} to {new} ({first}; copy: {e}): it stays where it is"]
        try:
            if old.is_dir():
                (old / MOVED_MARK).write_text(f"Copied to {new} on {time.strftime('%Y-%m-%d %H:%M')}; "
                                              "this folder can go.\n", encoding="utf-8")
        except OSError:
            pass
        return [f"copied {old} to {new} (could not move it: {first}); the old copy stays"]
    if not (old.is_dir() and new.is_dir()):
        return [f"kept {old}: {new} exists"] if old.is_file() else []
    out = []
    for child in sorted(old.iterdir()):
        out += migrate_path(child, new / child.name)
    try:
        old.rmdir()  # only when everything moved
    except OSError:
        pass
    return out


def migrate_log(old: Path, new: Path) -> list[str]:
    """A log: renamed when the new one doesn't exist, else its lines go in
    front of the new one's and it goes. A log another process holds open
    (Windows: the installer's output, which 0.16 points at its log) can't be
    renamed or removed: its lines are taken all the same and it is emptied,
    so the next run takes nothing twice and removes it."""
    if not old.is_file():
        return []
    if not os.path.lexists(new):
        new.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(old, new)
            return [f"moved {old} to {new}"]
        except OSError:
            pass
    data = old.read_bytes()
    if data:
        tmp = new.with_name(f".{new.name}.migrating")
        tmp.write_bytes(data + (new.read_bytes() if new.exists() else b""))
        os.replace(tmp, new)
    try:
        old.unlink()
        return [f"moved {old} into {new}"] if data else [f"removed the empty {old}"]
    except OSError:
        with old.open("r+b") as fh:  # in use: emptied, removed by a later run
            fh.truncate(0)
        return [f"moved {old}'s lines into {new}; the file stays until it is closed"] if data else []


def link_old_config(old: Path, new: Path) -> list[str]:
    """old, just renamed to new, becomes a link to it, so a 0.16 agent still
    running reads its config. A Windows account without the right to make
    links gets a junction."""
    try:
        os.symlink(new, old, target_is_directory=True)
    except OSError as e:
        if not WINDOWS:
            return [f"could not link {old} to {new} ({e})"]
        try:
            import _winapi
            _winapi.CreateJunction(str(new), str(old))
        except OSError as e2:
            return [f"could not link {old} to {new} ({e}; junction: {e2})"]
    return [f"linked {old} to {new} until the old agent is gone"]


def migrate_legacy(skip: tuple[Path, ...] = ()) -> list[str]:
    """Every legacy_moves() pair but those whose old path is in skip; the
    lines of what happened. Safe to run on every start: a done move is a
    no-op. NO_REAL_WOW=1 (the test suite, an agent) moves nothing outside a
    temp directory (2026-12-18: a test's run renamed the machine's own
    config and stopped its 0.16 agent for hours)."""
    moves = legacy_moves()
    if SANDBOX and not all(in_temp(p) for pair in moves for p in pair):
        return []
    conf = moves[-2]
    out = []
    for old, new in moves:
        if old in skip:
            continue
        try:
            done = migrate_log(old, new) if old.name.endswith((".log", ".log.1")) else migrate_path(old, new)
            if (old, new) == conf and done == [f"moved {old} to {new}"] and (WINDOWS or sys.platform == "darwin"):
                done += link_old_config(old, new)
            out += done
        except OSError as e:  # never stops a run: the old place is still read where it matters
            out.append(f"could not move {old} to {new} ({e})")
    return out


def drop_legacy_install(new_dir: Path) -> list[str]:
    """0.16's program folder, once this runs from the new one (macOS,
    Windows: the installer registered the new agent, so the old folder
    serves nothing). Its previous version goes beside the new script; a
    file still in use keeps the folder until a later run."""
    old = legacy_install_dir()
    if WINDOWS or sys.platform == "darwin":
        if old.is_dir() and old.resolve() != new_dir.resolve():
            prev, mine = old / "wow_stats.py.prev", new_dir / "wow_stats.py.prev"
            try:
                if prev.is_file() and not mine.exists():
                    os.replace(prev, mine)
            except OSError:
                pass
            shutil.rmtree(old, ignore_errors=True)
            return [f"removed {old}"] if not old.exists() else [f"could not remove all of {old} yet"]
    return []


def legacy_agent() -> Path | None:
    """The 0.16 launchd agent's plist when it is still there (macOS), the
    scheduled task's name on Windows is checked by its installer."""
    p = HOME / "Library" / "LaunchAgents" / f"local.{OLD_NAME}.plist"
    return p if sys.platform == "darwin" and p.exists() else None


# ---------------------------------------------------------------------------
# SavedVariables: a Lua table reader (the subset the client writes)
# ---------------------------------------------------------------------------

_NUM = re.compile(rb"-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_NAME = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
_PLAIN = re.compile(rb'[^"\'\\]+')
_ESC = {ord("n"): b"\n", ord("t"): b"\t", ord("r"): b"\r", ord("a"): b"\a", ord("b"): b"\b",
        ord("f"): b"\f", ord("v"): b"\v", ord("\\"): b"\\", ord('"'): b'"', ord("'"): b"'",
        ord("\n"): b"\n"}


class LuaError(ValueError):
    pass


class LuaReader:
    """raw=True keeps strings as bytes: Auctionator stores binary CBOR in them."""

    def __init__(self, data: bytes, raw: bool = False):
        self.s, self.i, self.raw = data, 0, raw

    def _ws(self) -> None:
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c in b" \t\r\n":
                self.i += 1
            elif s.startswith(b"--", self.i):
                if s.startswith(b"--[[", self.i):
                    j = s.find(b"]]", self.i)
                    self.i = n if j < 0 else j + 2
                else:
                    j = s.find(b"\n", self.i)
                    self.i = n if j < 0 else j + 1
            else:
                return

    def _expect(self, ch: bytes) -> None:
        self._ws()
        if not self.s.startswith(ch, self.i):
            raise LuaError(f"expected {ch!r} at byte {self.i}")
        self.i += len(ch)

    def document(self) -> dict:
        out = {}
        while True:
            self._ws()
            if self.i >= len(self.s):
                return out
            m = _NAME.match(self.s, self.i)
            if not m:
                raise LuaError(f"expected a name at byte {self.i}")
            self.i = m.end()
            self._expect(b"=")
            out[m.group().decode()] = self.value()
            self._ws()
            if self.s.startswith(b";", self.i):
                self.i += 1

    def value(self):
        self._ws()
        s, i = self.s, self.i
        if i >= len(s):
            raise LuaError("unexpected end")
        c = s[i]
        if c == ord("{"):
            return self._table()
        if c in (ord('"'), ord("'")):
            return self._string()
        for word, val in ((b"true", True), (b"false", False), (b"nil", None)):
            if s.startswith(word, i) and not s[i + len(word):i + len(word) + 1].isalnum():
                self.i = i + len(word)
                return val
        for word, val in ((b"-inf", float("-inf")), (b"inf", float("inf")), (b"-nan", float("nan")),
                          (b"nan", float("nan"))):
            if s.startswith(word, i):
                self.i = i + len(word)
                return val
        m = _NUM.match(s, i)
        if not m:
            raise LuaError(f"unexpected {s[i:i + 20]!r} at byte {i}")
        self.i = m.end()
        t = m.group()
        if t.lower().startswith((b"0x", b"-0x")):
            return int(t, 16)
        if re.fullmatch(rb"-?\d+", t):
            return int(t)
        return float(t)

    def _string(self) -> str:
        s = self.s
        q = s[self.i]
        self.i += 1
        buf = bytearray()
        while True:
            m = _PLAIN.match(s, self.i)
            if m:
                buf += m.group()
                self.i = m.end()
            if self.i >= len(s):
                raise LuaError("unterminated string")
            c = s[self.i]
            if c == q:
                self.i += 1
                return bytes(buf) if self.raw else buf.decode("utf-8", errors="replace")
            if c != ord("\\"):  # the other quote character
                buf.append(c)
                self.i += 1
                continue
            e = s[self.i + 1]
            if e in _ESC:
                buf += _ESC[e]
                self.i += 2
            elif 48 <= e <= 57:
                m = re.match(rb"\d{1,3}", s[self.i + 1:self.i + 4])
                buf.append(int(m.group()) & 0xFF)
                self.i += 1 + len(m.group())
            elif e == ord("x"):
                buf.append(int(s[self.i + 2:self.i + 4], 16))
                self.i += 4
            elif e == ord("z"):
                self.i += 2
                while self.i < len(s) and s[self.i] in b" \t\r\n":
                    self.i += 1
            elif e == ord("u"):
                j = s.index(b"}", self.i)
                buf += chr(int(s[self.i + 3:j], 16)).encode()
                self.i = j + 1
            else:
                buf.append(e)
                self.i += 2

    def _table(self) -> dict:
        self.i += 1  # {
        out: dict = {}
        n = 0
        while True:
            self._ws()
            s = self.s
            if s.startswith(b"}", self.i):
                self.i += 1
                return out
            if s.startswith(b"[", self.i):
                self.i += 1
                key = self.value()
                self._expect(b"]")
                self._expect(b"=")
                out[key] = self.value()
            else:
                m = _NAME.match(s, self.i)
                j = m.end() if m else -1
                k = j
                while 0 <= k < len(s) and s[k] in b" \t\r\n":
                    k += 1
                if m and s.startswith(b"=", k) and not s.startswith(b"==", k):
                    self.i = k + 1
                    out[m.group().decode()] = self.value()
                else:
                    n += 1
                    out[n] = self.value()
            self._ws()
            if self.s[self.i:self.i + 1] in (b",", b";"):
                self.i += 1


def read_sv(path: Path, raw: bool = False) -> dict | None:
    """The globals of one SavedVariables file, None when absent or unreadable."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        return LuaReader(data, raw).document()
    # RecursionError (tables nested thousands deep), TypeError (a table used
    # as a key), OverflowError (a huge \u{} escape): one odd file is skipped,
    # never the run (client review 2026-11-20, M1).
    except (LuaError, IndexError, ValueError, RecursionError, TypeError, OverflowError) as e:
        log(f"cannot parse {path.name}: {type(e).__name__}: {str(e)[:200]}")
        return None


def read_sv_versions(path: Path, raw: bool = False) -> list[dict]:
    """The file and the client's previous copy (.bak), newest first."""
    out = []
    for p in (path, path.with_name(path.name + ".bak")):
        d = read_sv(p, raw)
        if d is not None:
            out.append(d)
    return out


def _lua_list(v) -> list:
    """A Lua array as read_sv keeps it ({1: ..., 2: ...}), in order."""
    if not isinstance(v, dict):
        return []
    return [v[k] for k in sorted(k for k in v if isinstance(k, int))]


# ---------------------------------------------------------------------------
# CBOR (RFC 8949): Auctionator serializes its price database with
# C_EncodingUtil.SerializeCBOR. Lua strings come out as byte strings.
# ---------------------------------------------------------------------------

class CborError(ValueError):
    pass


def cbor_decode(data: bytes):
    def item(i: int):
        if i >= len(data):
            raise CborError("truncated")
        ib = data[i]
        mt, ai = ib >> 5, ib & 31
        i += 1
        if mt == 7:
            if ai == 20:
                return False, i
            if ai == 21:
                return True, i
            if ai in (22, 23):
                return None, i
            if ai == 25:
                return struct.unpack(">e", data[i:i + 2])[0], i + 2
            if ai == 26:
                return struct.unpack(">f", data[i:i + 4])[0], i + 4
            if ai == 27:
                return struct.unpack(">d", data[i:i + 8])[0], i + 8
            raise CborError(f"simple value {ai} at byte {i - 1}")
        if ai < 24:
            n = ai
        elif ai in (24, 25, 26, 27):
            size = 1 << (ai - 24)
            n = int.from_bytes(data[i:i + size], "big")
            i += size
        elif ai == 31:
            n = None  # indefinite length, up to a 0xff break
        else:
            raise CborError(f"bad length {ai} at byte {i - 1}")
        if mt == 0:
            return n, i
        if mt == 1:
            return -1 - n, i
        if mt in (2, 3):
            if n is None:
                parts = []
                while data[i] != 0xFF:
                    part, i = item(i)
                    parts.append(part)
                return "".join(parts), i + 1
            return data[i:i + n].decode("utf-8", errors="replace"), i + n
        if mt == 4:
            out = []
            while (n is None and data[i] != 0xFF) or (n is not None and len(out) < n):
                v, i = item(i)
                out.append(v)
            return out, (i + 1 if n is None else i)
        if mt == 5:
            m = {}
            count = 0
            while (n is None and data[i] != 0xFF) or (n is not None and count < n):
                k, i = item(i)
                v, i = item(i)
                m[k] = v
                count += 1
            return m, (i + 1 if n is None else i)
        if mt == 6:
            return item(i)  # a tag: keep the tagged value
        raise CborError(f"major type {mt}")

    try:
        return item(0)[0]
    except (IndexError, struct.error, RecursionError, OverflowError) as e:
        raise CborError(f"{type(e).__name__}: {str(e)[:200]}") from None


# ---------------------------------------------------------------------------
# Quest titles and item names from the data addons Polestar installs
# (Interface/AddOns, read only). Records are "<id>\t<name>;<more fields>",
# the name %XX-escaped (and quoted with ' in Polestar_QuestDB).
# ---------------------------------------------------------------------------

_DB_NAME = re.compile(r"^(\d+)\t'?([^;\n]*)", re.M)
NAME_FILES = {  # first one that names an id wins
    "Quests": ["LibForeverData/Data/Quests.lua", "Polestar_QuestDB/Quests.lua"],
    "Items": ["LibForeverData/Data/Items.lua", "Polestar_QuestDB/Items.lua"],
    # Creature names for the deaths' likely killer and the kills.
    "Npcs": ["LibForeverData/Data/Npcs.lua"],
}
NAMES: dict[str, dict[int, str]] = {}


def names(kind: str) -> dict[int, str]:
    """id -> name for kind "Quests", "Items" or "Npcs"; empty when no data addon is
    installed (quest names then come from the Recorder's own `text` records)."""
    if kind not in NAMES:
        found: dict[int, str] = {}
        for rel in NAME_FILES[kind]:
            try:
                text = (WOW / "Interface" / "AddOns" / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in _DB_NAME.finditer(text):
                if m.group(2):
                    found.setdefault(int(m.group(1)), urllib.parse.unquote(m.group(2)))
        NAMES[kind] = found
    return NAMES[kind]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

# Files rebuilt from an archived version that has no capture manifest (made
# before it existed): their mtime is the commit's time, an approximate
# capture time. observed() labels what is dated by one.
APPROX: set[Path] = set()


def observed(*files: Path) -> tuple[float | None, str | None]:
    """The observation time of the newest of `files` that exist (its mtime:
    when the game wrote it), and its basis: None when exact, "commit" when
    that file was rebuilt from an archived version without a capture
    manifest, so the time is the commit's, when the shipper captured it: an
    upper bound ("seen by then"), never an exact time. (None, None) when
    none exists. docs/contract.md, "Times"."""
    got = [(f.stat().st_mtime, f) for f in files if f.exists()]
    if not got:
        return None, None
    t, f = max(got)
    return t, ("commit" if f in APPROX else None)


def dated(at: float | None, basis: str | None = None) -> tuple[float, str | None]:
    """A snapshot's (time, at_basis): its observation time, else the run's
    own clock, marked `at_basis: "run"` so readers rank it below any
    snapshot with a real observation time (docs/contract.md, "Times";
    evidence property (b), tests/invariants/test_evidence.py)."""
    return (at, basis) if at is not None else (time.time(), "run")


def iso(epoch: float) -> str:
    dt = datetime.fromtimestamp(epoch, tz=UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def char_of(display: str) -> str:
    """'Testpriest Fixture' -> 'Testpriest-Fixture', the form of the client's character folders.
    NFC: the Mac client's folder names come back decomposed ("E" + a combining
    accent), which valid_char refuses and which differs from the name the
    addons save; a friend's levels and dungeons were all skipped (2026-11-20)."""
    return unicodedata.normalize("NFC", display.strip()).replace(" ", "-")


def player_of(raw: str) -> tuple[str, str | None]:
    """A player as a source names them -> (player, realm). Forever names are
    'First Surname'; a cross-realm name carries '-Realm'. The player field
    uses the character-folder form, so it compares with `char`."""
    name, _, realm = raw.partition("-")
    return char_of(name), (realm or None)


def nfc(name):
    """A name in one form (Unicode NFC) before the rule and before it is
    kept: an accented letter sent decomposed is the same name. Letters of
    any script stay letters (other regions' players have such names)."""
    return unicodedata.normalize("NFC", name) if isinstance(name, str) else name


def player_name(name) -> bool:
    """Another player's name as a fight may carry it: the game's rule, a
    name or a name and a surname joined by a hyphen, each 2 to 12 letters.
    Text someone else chose, so nothing else passes: no space, no digit,
    no punctuation (every one of the 911 names on the owner's store does)."""
    if not isinstance(name, str):
        return False
    parts = nfc(name).split("-")
    return 1 <= len(parts) <= 2 and all(
        2 <= len(p) <= 12 and all(unicodedata.category(c).startswith("L") for c in p) for p in parts)


PLACEHOLDER = "Unknown"  # what the client writes for a unit whose name it hasn't got yet


def name_refused(name) -> str | None:
    """Why another player's name may not be kept (a sighting's, a fight's):
    `placeholder`, the game's own stand-in for a name, which is nobody's;
    `not a name`, what the game's rule refuses (player_name). None: kept."""
    if name == PLACEHOLDER:
        return "placeholder"
    return None if player_name(name) else "not a name"


def valid_char(name) -> bool:
    """A character name the app accepts (wow_forever_coach/names.py, the same rule:
    tests/test_names.py keeps them equal). The publisher writes each
    character's files under its name, so /ingest refuses any other."""
    if not isinstance(name, str) or not 0 < len(name) <= 64:
        return False
    if not unicodedata.category(name[0]).startswith("L"):
        return False
    return all(c in " -'0123456789" or unicodedata.category(c).startswith("L") for c in name)


class Out:
    """Collects events: to stdout (dry run) or a spool file."""

    def __init__(self, dry: bool):
        self.dry = dry
        self.counts: dict[str, int] = {}
        self.skipped = 0
        self.unnamed: dict[str, int] = {}  # sightings left out, per reason (name_refused)
        self.failed: dict[str, int] = {}  # a step beside the feed that failed this run (fail), the feed went on
        self.watch: tuple[str, ...] = ()  # source_id prefixes whose ids this run remembers (archive_history)
        self.ids: set[str] = set()
        self.chars: dict[str, int] = {}
        self.fh = None
        self.tmp: Path | None = None

    def emit(self, ev: dict) -> None:
        ev = {k: v for k, v in ev.items() if v is not None and v != ""}
        if "char" in ev and not valid_char(ev["char"]):
            self.skipped += 1  # the app would refuse the whole batch
            return
        if ev.get("feed") == "wow-player" and "player" in ev:
            ev["player"] = nfc(ev["player"])  # one form, as /ingest keeps it
        if ev.get("feed") == "wow-player" and "player" in ev and (why := name_refused(ev["player"])):
            self.unnamed[why] = self.unnamed.get(why, 0) + 1  # nobody's name, or no name: /ingest leaves it out too
            return
        if self.watch and str(ev.get("source_id", "")).startswith(self.watch):
            self.ids.add(ev["source_id"])
        key = ev["feed"] + (":" + ev["kind"] if "kind" in ev else "")
        self.counts[key] = self.counts.get(key, 0) + 1
        # No char: the account's own (wow-setup, ForeverDB's quest_pos/obs/...,
        # docs/contract.md), never a lost name; the log said "?" (2026-12-08).
        who = ev.get("char") or "(account)"
        self.chars[who] = self.chars.get(who, 0) + 1
        line = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
        if self.dry:
            print(line)
            return
        if self.fh is None:
            SPOOL.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=SPOOL, prefix="partial-", suffix=".partial")
            self.fh, self.tmp = os.fdopen(fd, "w", encoding="utf-8"), Path(name)
        self.fh.write(line + "\n")

    def fail(self, what: str) -> None:
        """Count a failure of a step beside the feed (the run summary says it)."""
        self.failed[what] = self.failed.get(what, 0) + 1

    def close(self) -> Path | None:
        if self.fh is None:
            return None
        self.fh.flush()
        flush_fd(self.fh.fileno())  # on the disk before the state that counts on it (docs/guarantees.md)
        self.fh.close()
        dest = SPOOL / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".ndjson")
        os.replace(self.tmp, dest)
        fsync_dir(SPOOL)  # the rename too, before the state that counts on it
        return dest

    def summary(self) -> str:
        """Events per feed and per character, for the log."""
        feeds: dict[str, int] = {}
        for key, n in self.counts.items():
            feeds[key.split(":")[0]] = feeds.get(key.split(":")[0], 0) + n
        return (f"{sum(feeds.values())} events; per feed {json.dumps(dict(sorted(feeds.items())))}; "
                f"per character {json.dumps(dict(sorted(self.chars.items())), ensure_ascii=False)}"
                + (f"; {self.skipped} skipped (a character name the app refuses)" if self.skipped else "")
                + (f"; sightings left out for the player's name: {json.dumps(dict(sorted(self.unnamed.items())))}"
                   if self.unnamed else "")
                + (f"; failed, the feed went on: {json.dumps(dict(sorted(self.failed.items())))}"
                   if self.failed else ""))

    def discard(self) -> None:
        if self.fh is not None:
            self.fh.close()
            self.tmp.unlink(missing_ok=True)
PLAYER_KEYS = frozenset({"player", "context", "zone", "level", "class", "race", "dungeon", "role", "source",
                         "guildmate"})


class Held(Out):
    """Events kept in memory, as Out would write them."""

    def __init__(self):
        super().__init__(dry=True)
        self.events: list[dict] = []

    def emit(self, ev: dict) -> None:
        self.events.append({k: v for k, v in ev.items() if v is not None and v != ""})


# ---------------------------------------------------------------------------
# Polestar Recorder records (Polestar_Recorder/Recorder.lua, schema 2)
# ---------------------------------------------------------------------------

# Field names per kind, in the order the addon's ns.Rec calls write them.
# "P" is the position: map, x, y (hundredths of a percent) or three empty fields.
KINDS = {
    "session": ["char_id", "race", "class", "faction", "sex", "level", "locale", "build", "interface",
                "region", "ruleset", "recorder_version", "polestar_version", "packs"],
    "dropped": ["chunks_dropped"],
    "map": ["map", "map_type", "parent_map_id", "continent", "top", "left", "bottom", "right"],
    "mark": ["P", "text"],
    "where": ["where_kind", "where_id", "subzone", "indoors"],
    "poi": ["quest_id", "done", "P"],
    "imap": ["world_map_id", "inst_map_id", "group", "floor"],
    "open": ["spell_id", "P", "npc_kind", "npc_id"],
    "rep": ["faction_id", "reaction", "standing", "rep_gained"],
    "skill": ["skill_id", "rank", "max_rank"],
    "explore": ["area_id", "xp_reward", "P"],
    "craft": ["spell_id", "item_id", "count"],
    "learn": ["spell_id"],
    "achieve": ["achievement_id"],
    "step": ["guide", "step", "reason", "P"],
    "combat": ["on", "P"],
    "afk": ["on"],
    "revive": ["P", "how"],
    "objectives": ["quest_id", "objectives"],
    "escort": ["quest_id", "on", "P"],
    "progress": ["quest_id", "objective", "have", "need", "P"],
    "complete": ["quest_id"],
    "fail": ["quest_id", "P"],
    "offer": ["npc_kind", "npc_id", "P", "quests_available", "quests_active", "quests_log", "quests_done",
              "quests_not_offered"],
    "text": ["quest_id", "title", "objective", "text"],
    "detail": ["quest_id", "npc_kind", "npc_id", "P", "item_id"],
    "accept": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "items", "choices"],
    "turnin": ["quest_id", "npc_kind", "npc_id", "P", "level", "xp_reward", "money_copper", "item"],
    "abandon": ["quest_id"],
    "gossip": ["npc_kind", "npc_id", "P", "gossip_id", "text"],
    "unit": ["npc_id", "level", "classification", "reaction", "P", "seen_by"],
    "unitx": ["npc_id", "spawn_uid", "P"],
    "rare": ["npc_id", "level", "classification", "P", "seen_by"],
    "treasure": ["object_id", "P"],
    "kill": ["npc_id", "level", "classification", "P", "xp_reward", "rested_bonus", "tapped", "quests"],
    "spawn": ["npc_id", "spawn_uid", "P"],
    "engage": ["encounter_id", "difficulty", "size"],
    "encounter": ["encounter_id", "success", "difficulty", "size"],
    "gather": ["object_id", "P", "how", "skill_line", "skill_rank"],
    "loot": ["npc_kind", "npc_id", "P", "gather", "items", "wanted"],
    "enter": ["instance_id", "instance_kind", "difficulty", "P"],
    "pos": ["P", "flags", "speed"],
    "ride": ["on", "P"],
    "zone": ["P", "zone", "subzone"],
    "xp": ["xp", "xp_max", "rested_xp"],
    "level": ["level", "P", "played_s"],
    "death": ["P", "npc_id", "npc_level"],
    "flightmaster": ["npc_id", "P", "taxi_node", "known_nodes"],
    "taxi": ["from_node", "to_node"],
    "land": ["to_node", "seconds", "P"],
    "bind": ["npc_id", "P"],
    "trainer": ["npc_id", "P", "services"],
    "vendor": ["npc_id", "P", "items"],
    "cast": ["spell_id", "item_id", "P", "npc_kind", "npc_id"],
    "rest": ["rest_kind", "seconds"],
    "group": ["size", "raid"],
    "refuse": ["P", "npc_kind", "npc_id", "error"],
}
TEXT_FIELDS = {
    "char_id", "race", "class", "faction", "locale", "ruleset", "recorder_version", "polestar_version", "packs",
    "text", "where_kind", "subzone", "guide", "reason", "how", "objectives", "npc_kind", "quests_available",
    "quests_active", "quests_log", "quests_done", "quests_not_offered", "title", "objective", "items", "choices",
    "item", "classification", "reaction", "seen_by", "spawn_uid", "quests", "gather", "wanted", "instance_kind",
    "zone", "known_nodes", "services", "rest_kind", "error", "skill_line",
}
BOOL_FIELDS = {"indoors", "done", "on", "tapped", "success", "raid", "wanted"}
# What a Recorder event may carry (security review H1): its kind's own fields
# (KINDS), what the shipper derives from them, and the fields every event
# has. A kind this list doesn't know goes with its time and kind only, and a
# record's fields past its spec are dropped: a Recorder version that records
# more (other players, say) sends nothing new until the shipper learns it.
# wow_forever_coach/otherplayers.py holds a copy for 0.6.x shippers' events;
# tests/test_otherplayers.py keeps the two equal.
REC_DERIVED = frozenset({"map_id", "x", "y", "login", "quest_name", "duration_s", "xp_gained", "npc_name",
                         "item_names", "zone"})
EVENT_BASE = frozenset({"_time", "feed", "char", "kind", "source_id", "_msg", "rev", "demo"})
QUEST_NAME_KINDS = {"accept", "turnin", "complete", "abandon", "fail"}
LOGIN_GAP_S = 120  # more than a /reload: the first record after it is a login


def _scalar(name: str, v: str):
    if name in BOOL_FIELDS and v in ("0", "1"):
        return v == "1"
    if name in TEXT_FIELDS:
        return v
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def rec_keys(kind: str) -> frozenset:
    """The fields an event of this Recorder kind may carry, besides EVENT_BASE."""
    spec = KINDS.get(kind)
    return frozenset(n for n in spec if n != "P") | REC_DERIVED if spec else frozenset()


def rec_line(kind: str, line: str) -> str:
    """A record line cut to the fields its kind is known to have: the kind,
    the time offset and KINDS' fields ("P" is three)."""
    spec = KINDS.get(kind) or []
    return "\t".join(line.split("\t")[:2 + sum(3 if n == "P" else 1 for n in spec)])


def parse_record(kind: str, fields: list[str]) -> dict:
    """The known fields of a record; anything past its spec, or every field
    of a kind KINDS doesn't know, is left out (rec_keys)."""
    spec = KINDS.get(kind)
    out: dict = {}
    if spec is None:
        return out
    i = 0
    for name in spec:
        if name == "P":
            m, x, y = (fields[i:i + 3] + ["", "", ""])[:3]
            i += 3
            if m:
                out["map_id"] = int(m)
            if x and y:
                out["x"], out["y"] = int(x) / 100, int(y) / 100
            continue
        if i < len(fields) and fields[i] != "":
            out[name] = _scalar(name, fields[i])
        i += 1
    if kind == "pos" and isinstance(out.get("speed"), int):
        out["speed"] = out["speed"] / 10  # tenths of a yard per second
    if kind == "map" and "map" in out:  # a map's projection, not a position
        out["map_id"] = out.pop("map")
    return out


def load_chunks(sv_dirs: list[Path]) -> tuple[dict, dict[int, int]]:
    """(charId, seq) -> (epoch, lines), from every Polestar_Recorder.lua(.bak)
    found, and map id -> map type (Enum.UIMapType: 2 continent, 3 zone, 4 dungeon)."""
    chunks: dict = {}
    map_types: dict[int, int] = {}
    for d in sv_dirs:
        for db in read_sv_versions(d / "Polestar_Recorder.lua"):
            rdb = db.get("PolestarRecorderDB")
            if not isinstance(rdb, dict) or not isinstance(rdb.get("chunks"), dict):
                continue
            for text in (rdb.get("maps") or {}).values():
                f = str(text).split("\t")
                if len(f) > 1 and f[0].isdigit() and f[1].isdigit():
                    map_types[int(f[0])] = int(f[1])
            for text in rdb["chunks"].values():
                add_chunk(chunks, text)
    return chunks, map_types


def add_chunk(chunks: dict, text) -> None:
    """One chunk's text into chunks[(charId, seq)] = (epoch, lines), whatever
    its source (the SavedVariables or Polestar Client's sent.jsonl): the same
    text gives the same records, so the same events. The longest version wins:
    the chunk being written grows until it rolls."""
    if not isinstance(text, str):
        return
    lines = text.split("\n")
    head = lines[0].split("\t")
    if head[0] != "chunk" or len(head) < 5:
        return
    try:
        key, epoch = (head[4], int(head[2])), int(head[3])
    except ValueError:
        return
    if key not in chunks or len(lines) > len(chunks[key][1]):
        chunks[key] = (epoch, lines)


# Polestar Client (the uploader) keeps every chunk its server accepted in the
# last 8 days in sent.jsonl, one {"at", "install", "seq", "text"} per line,
# where `text` is the chunk exactly as in PolestarRecorderDB.chunks. The
# Recorder deletes acked chunks from its SavedVariables at the next login, so
# a chunk the WTF archive never saw (a run that didn't happen, the history
# before the shipper was installed) is still there for a week. Read only.
CLIENT_ID = "gg.polestar.client"
CLIENT: dict = {}  # its chunks, loaded by main() for the current tree's extraction


def client_dir() -> Path:
    """Tauri's app_data_dir() for the client (apps/client/src-tauri/src/lib.rs in
    github.com/fitzforge/polestar): <data dir>/gg.polestar.client."""
    if CONFIG.get("polestar_client_dir"):
        return Path(os.path.expandvars(str(CONFIG["polestar_client_dir"]))).expanduser()
    if WINDOWS:
        base = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = HOME / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
    return base / CLIENT_ID


def client_chunks(d: Path | None = None) -> dict:
    """(charId, seq) -> (epoch, lines) from the client's sent.jsonl. No client
    (no file) is the usual case for players who don't run it: empty."""
    chunks: dict = {}
    p = (d or client_dir()) / "sent.jsonl"
    try:
        data = p.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return chunks
    except OSError as e:
        log(f"polestar client: can't read {p}: {e}")
        return chunks
    for line in data.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            add_chunk(chunks, rec.get("text"))
    return chunks


def client_chunks_of(acct: Path) -> dict:
    """CLIENT's chunks of the characters whose folders are in acct (by the
    Recorder's per-character id, as extract_tree maps them); a character no
    account folder knows goes with the first account."""
    if not CLIENT:
        return {}
    accts = accounts(acct.parent.parent)
    owner: dict[str, Path] = {}
    for a in accts:
        for d in char_sv_dirs(a):
            for db in read_sv_versions(d / "Polestar_Recorder.lua"):
                cid = (db.get("PolestarRecorderCharDB") or {}).get("id")
                if isinstance(cid, str):
                    owner.setdefault(cid, a)
    return {k: v for k, v in CLIENT.items() if owner.get(k[0], accts[0]) == acct}


def merge_chunks(chunks: dict, more: dict) -> None:
    for key, (epoch, lines) in more.items():
        if key not in chunks or len(lines) > len(chunks[key][1]):
            chunks[key] = (epoch, lines)


def sessions_of(chunks: dict) -> list[dict]:
    """Records grouped into play sessions per character. A chunk continues
    the previous one when it opened as that one rolled (5 min age or 16 KiB)
    or right after a /reload; a gap means the player logged out."""
    by_char: dict[str, list] = {}
    for (cid, seq), (epoch, lines) in chunks.items():
        recs = []
        for idx, line in enumerate(lines):
            f = line.split("\t")
            if len(f) < 2 or idx == 0:
                continue
            try:
                dt = int(f[1])
            except ValueError:
                continue
            recs.append({"idx": idx, "kind": f[0], "t": epoch + dt / 10, "line": line, "fields": f[2:]})
        by_char.setdefault(cid, []).append({"seq": seq, "epoch": epoch, "recs": recs})
    sessions = []
    for cid, lst in by_char.items():
        lst.sort(key=lambda c: c["seq"])
        cur = None
        for c in lst:
            last_t = cur["chunks"][-1]["recs"][-1]["t"] if cur and cur["chunks"][-1]["recs"] else None
            prev_epoch = cur["chunks"][-1]["epoch"] if cur else None
            cont = cur is not None and (c["epoch"] - prev_epoch <= 330 or (last_t is not None and c["epoch"] - last_t <= 120))
            if not cont:
                cur = {"char_id": cid, "chunks": []}
                sessions.append(cur)
            cur["chunks"].append(c)
    for s in sessions:
        s["recs"] = [(c["seq"], r) for c in s["chunks"] for r in c["recs"]]
        ts = [r["t"] for _, r in s["recs"]] or [s["chunks"][0]["epoch"]]
        s["start"], s["end"] = s["chunks"][0]["epoch"], max(ts)
    sessions.sort(key=lambda s: s["start"])
    return sessions


# Records whose creature gets its name (LibForeverData's NPC table): a death's
# likely killer, the units around it and the kills.
NPC_NAMED = {"death", "unit", "kill", "rare", "loot"}


class _Cursor:
    """What a session carries from one record to the next: the zone in
    effect and the time of the last guide step."""

    def __init__(self, zone: str | None, step_t: float):
        self.zone, self.step_t = zone, step_t


def _learn_map_names(sessions: list[dict], map_types: dict, map_names: dict) -> None:
    """Map names first: a zone record names the map it was written on, but
    at login that can still be the continent's (type 2)."""
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "zone":
                p = parse_record("zone", r["fields"])
                if "map_id" in p and p.get("zone") and map_types.get(p["map_id"], 0) >= 3:
                    map_names[str(p["map_id"])] = p["zone"]


def _xp_before(sessions: list[dict], last_xp: dict) -> dict:
    """Each character's last XP bar from earlier runs, when it came before
    the first XP record of this run."""
    first_xp_t: dict[str, float] = {}
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "xp":
                first_xp_t.setdefault(s["char_id"], r["t"])
    return {cid: v for cid, v in last_xp.items() if cid in first_xp_t and v[0] < first_xp_t[cid]}


def _learn_quest_titles(sessions: list[dict], quest_titles: dict) -> None:
    """Quest titles: Polestar_QuestDB when installed, else the ones the
    Recorder saw itself (`text` records carry the title)."""
    for s in sessions:
        for _, r in s["recs"]:
            if r["kind"] == "text":
                p = parse_record("text", r["fields"])
                if isinstance(p.get("quest_id"), int) and p.get("title"):
                    quest_titles[str(p["quest_id"])] = p["title"]


def _session_start(s: dict, held: dict) -> tuple[_Cursor, bool]:
    """The cursor a session starts from, and whether the chunk before
    (held from this run or an earlier one) continues into it, by
    sessions_of's own rule."""
    first = s["chunks"][0]
    prev_seq = max((int(q) for q in held if int(q) < first["seq"]), default=None)
    prev = held.get(str(prev_seq)) if prev_seq is not None else None
    carried = prev is not None and (first["epoch"] - prev["epoch"] <= 330 or first["epoch"] - prev["t"] <= 120)
    return _Cursor(prev["zone"] if carried else None, prev["step_t"] if carried else s["start"]), carried


def _is_login(s: dict, carried: bool, ends: tuple[float | None, ...]) -> bool:
    """The session's first record is a login, not a /reload or a chunk roll.
    The latest end before this session: one earlier in this run, or the last
    run's when it came before (a chunk sent before and seen again must not
    make a later session a login)."""
    if not s["recs"]:
        return False
    before = max((x for x in ends if x is not None and x < s["start"]), default=None)
    login_t = s["recs"][0][1]["t"]
    return not (carried or (before is not None and login_t - before <= LOGIN_GAP_S))


def _timing(ev: dict, i: int, r: dict, s: dict, cur: _Cursor) -> None:
    """duration_s of a zone (until the next one), a guide step (since the
    one before) and a flight (its landing's seconds); the cursor's zone."""
    kind, recs = r["kind"], s["recs"]
    if kind == "zone":
        cur.zone = ev.get("zone") or cur.zone
        nxt = next((r2["t"] for _, r2 in recs[i + 1:] if r2["kind"] == "zone"), s["end"])
        ev["duration_s"] = round(nxt - r["t"], 1)
    elif kind == "step":
        ev["duration_s"] = round(r["t"] - cur.step_t, 1)
        cur.step_t = r["t"]
    elif kind == "taxi":
        land = next((r2 for _, r2 in recs[i + 1:] if r2["kind"] == "land"), None)
        if land:
            secs = parse_record("land", land["fields"]).get("seconds")
            ev["duration_s"] = secs if isinstance(secs, (int, float)) else round(land["t"] - r["t"], 1)


def _xp_gained(ev: dict, r: dict, cid: str, prev_xp: dict) -> None:
    """xp_gained since the character's last XP record; a level that went by
    counts the rest of the old bar plus the new one."""
    if not (r["kind"] == "xp" and isinstance(ev.get("xp"), int) and isinstance(ev.get("xp_max"), int)):
        return
    p = prev_xp.get(cid)
    if p:
        _, pxp, pmax = p
        if ev["xp_max"] == pmax and ev["xp"] >= pxp:
            ev["xp_gained"] = ev["xp"] - pxp
        else:
            ev["xp_gained"] = max(0, pmax - pxp) + ev["xp"]
    prev_xp[cid] = [r["t"], ev["xp"], ev["xp_max"]]


def _names(ev: dict, kind: str) -> None:
    """The NPC's name, and the loot history's item names (LibForeverData's
    item table: the server's own tables don't name every Forever item)."""
    if isinstance(ev.get("npc_id"), int) and kind in NPC_NAMED:
        nm = names("Npcs").get(ev["npc_id"])
        if nm:
            ev["npc_name"] = nm
    if kind == "loot" and isinstance(ev.get("items"), str):
        inames = {i: names("Items").get(int(i)) for i, _, _ in
                  (part.partition(":") for part in ev["items"].split(";")) if i.isdigit()}
        inames = {i: n for i, n in inames.items() if n}
        if inames:
            ev["item_names"] = json.dumps(inames, ensure_ascii=False, separators=(",", ":"))


def _zone(ev: dict, kind: str, map_names: dict, cur: _Cursor) -> None:
    """The zone a record happened in: its map's name, else the zone in effect."""
    if kind == "map":
        return
    if "map_id" in ev and str(ev["map_id"]) in map_names:
        ev.setdefault("zone", map_names[str(ev["map_id"])])
    elif cur.zone:
        ev.setdefault("zone", cur.zone)


class _RecRun:
    """One run's reading of the Recorder sessions: what every session reads
    and updates (the state's tables, the names)."""

    def __init__(self, map_names: dict, quest_titles: dict, prev_xp: dict):
        self.map_names, self.quest_titles, self.prev_xp = map_names, quest_titles, prev_xp
        self.qdb = names("Quests")

    def event(self, s: dict, i: int, r: dict, cur: _Cursor, login: bool) -> dict:
        """Record i of session s as the event's fields."""
        kind = r["kind"]
        ev = parse_record(kind, r["fields"])
        if login:
            ev["login"] = True
        if kind in QUEST_NAME_KINDS and isinstance(ev.get("quest_id"), int):
            ev["quest_name"] = self.qdb.get(ev["quest_id"]) or self.quest_titles.get(str(ev["quest_id"]))
        _timing(ev, i, r, s, cur)
        _xp_gained(ev, r, s["char_id"], self.prev_xp)
        _names(ev, kind)
        _zone(ev, kind, self.map_names, cur)
        return ev


def _send_session(run: _RecRun, s: dict, char: str, cur: _Cursor, login: bool, held: dict, done: dict,
                  out: Out) -> None:
    """The session's records not sent yet; each chunk's last record leaves
    the cursor to the next chunk (held)."""
    cid = s["char_id"]
    chunk_end = {c["seq"]: (c["recs"][-1]["idx"] if c["recs"] else 0) for c in s["chunks"]}
    for i, (seq, r) in enumerate(s["recs"]):
        ev = run.event(s, i, r, cur, login and i == 0)
        if r["idx"] == chunk_end[seq]:
            c = next(c for c in s["chunks"] if c["seq"] == seq)
            held[str(seq)] = {"epoch": c["epoch"], "t": r["t"], "zone": cur.zone, "step_t": cur.step_t}
        if r["idx"] <= done.get(f"{cid}:{seq}", 0):
            continue
        kind, keys = r["kind"], rec_keys(r["kind"])
        out.emit({"_time": iso(r["t"]), "feed": "wow-recorder", "char": char, "kind": kind,
                  "_msg": rec_line(kind, r["line"]), "source_id": f"rec:{cid}:{seq}:{r['idx']}",
                  **{k: v for k, v in ev.items() if k in keys}})
    for c in s["chunks"]:
        key = f"{cid}:{c['seq']}"
        done[key] = max(done.get(key, 0), c["recs"][-1]["idx"] if c["recs"] else 0)


def extract_recorder(sessions: list[dict], map_types: dict, char_ids: dict, state: dict, out: Out) -> None:
    done = state.setdefault("rec", {})
    map_names = state.setdefault("map_names", {})
    last_xp = state.setdefault("last_xp", {})
    _learn_map_names(sessions, map_types, map_names)
    prev_xp = _xp_before(sessions, last_xp)
    quest_titles = state.setdefault("quest_titles", {})
    _learn_quest_titles(sessions, quest_titles)
    run = _RecRun(map_names, quest_titles, prev_xp)
    # The end of each character's previous session, to tell a login from a
    # chunk that only continues one (every chunk opens with a `session` record).
    last_end = state.setdefault("last_rec_t", {})
    run_end: dict[str, float] = {}
    # What a chunk leaves to the next one of its session (the zone in effect,
    # the last guide step's time), per character and chunk: the next chunk
    # may come in a later run, once this one is acked and gone from the file.
    # Without it a run that started mid-session sent its records with no zone
    # and its first step timed from the chunk, not the step before
    # (invariants, property 3: the same history in one run or several).
    chunk_ctx = state.setdefault("rec_ctx", {})
    for s in sessions:
        cid = s["char_id"]
        held = chunk_ctx.get(cid, {})
        cur, carried = _session_start(s, held)
        login = _is_login(s, carried, (run_end.get(cid), last_end.get(cid)))
        run_end[cid] = max(run_end.get(cid, 0), s["end"])
        _send_session(run, s, char_ids.get(cid, f"charid-{cid}"), cur, login, held, done, out)
        if held:
            # The newest few chunks are all a later run can continue from.
            chunk_ctx[cid] = {q: held[q] for q in sorted(held, key=int)[-8:]}
    for cid, v in prev_xp.items():
        if cid not in last_xp or v[0] >= last_xp[cid][0]:
            last_xp[cid] = v
    for cid, t in run_end.items():
        last_end[cid] = max(last_end.get(cid, 0), t)


def where_at(sessions: list[dict], char_ids: dict, map_names: dict, t: float):
    """(char, zone, map_id) of the session playing at epoch t, from the Recorder."""
    for s in sessions:
        if s["start"] - 60 <= t <= s["end"] + 60:
            zone = map_id = None
            for _, r in s["recs"]:
                if r["t"] > t:
                    break
                if r["kind"] in ("zone", "pos"):
                    p = parse_record(r["kind"], r["fields"])
                    map_id = p.get("map_id", map_id)
                    if r["kind"] == "zone" and p.get("zone"):
                        zone = p["zone"]
            if map_id is not None and str(map_id) in map_names:
                zone = map_names[str(map_id)]
            return char_ids.get(s["char_id"]), zone, map_id
    return None, None, None


# ---------------------------------------------------------------------------
# Polestar (account and character SavedVariables)
# ---------------------------------------------------------------------------

class _Once:
    """The source ids sent before (the state's `emitted`): a call says
    whether an id is new, and remembers it."""

    def __init__(self, sent: list[str]):
        self.seen = set(sent)

    def __call__(self, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


def _alts(pdb: dict, once: _Once, latest: tuple | None, out: Out) -> tuple | None:
    """One wow-character per alt snapshot; (the character, when) of the
    latest snapshot, this version's or `latest`."""
    chars = ((pdb.get("alts") or {}).get("chars")) or {}
    for key, c in chars.items():
        if not isinstance(c, dict) or not isinstance(c.get("seen"), (int, float)):
            continue
        char = char_of(c.get("name") or str(key).split("-")[0])
        if latest is None or c["seen"] > latest[1]:
            latest = (char, c["seen"])
        sid = f"character:{char}:{int(c['seen'])}"
        if not once(sid):
            continue
        out.emit({"_time": iso(c["seen"]), "feed": "wow-character", "char": char, "source_id": sid,
                  "_msg": f"{char} level {c.get('level')} {c.get('xp')}/{c.get('xpMax')} xp, "
                          f"{(c.get('money') or 0) // 10000}g in {c.get('zone')}",
                  "level": c.get("level"), "xp": c.get("xp"), "xp_max": c.get("xpMax"),
                  "money_copper": c.get("money"), "zone": c.get("zone"), "class": c.get("class"),
                  "race": c.get("race"), "faction": c.get("faction"), "realm": c.get("realm"),
                  "bind": c.get("bind"), "resting": c.get("resting")})
    return latest


def _probed(pdb: dict, once: _Once, where, latest: tuple | None, out: Out) -> None:
    """Players Polestar's version probe asked: same faction, targeted or moused
    over out of combat, outside groups, guilds, instances and rest areas;
    one per player a week, at most 10 a session (Polestar/Core/Update.lua).
    Only what the People tab shows goes (PLAYER_KEYS): the name, when and
    the zone. Never their realm (security review H1). `where`: epoch ->
    (char, zone, map id), from the Recorder (where_at)."""
    probed = ((pdb.get("update") or {}).get("probed")) or {}
    for raw, at in probed.items():
        if not isinstance(at, (int, float)) or not isinstance(raw, str):
            continue
        player = player_of(raw)[0]
        sid = f"player:probed:{player}:{int(at)}"
        if not once(sid):
            continue
        char, zone, _ = where(at)
        char = char or (latest[0] if latest else None)
        out.emit({"_time": iso(at), "feed": "wow-player", "char": char, "source_id": sid,
                  "_msg": f"seen {player}" + (f" in {zone}" if zone else ""),
                  "player": player, "context": "seen", "source": "polestar-probe", "zone": zone})


def _level_splits(cdb: dict, char: str, once: _Once, out: Out) -> None:
    """One wow-level per level Polestar timed."""
    splits = (((cdb.get("qol") or {}).get("xp") or {}).get("splits")) or {}
    for level, sp in splits.items():
        if not isinstance(sp, dict) or not isinstance(sp.get("at"), (int, float)):
            continue
        sid = f"level:{char}:{level}"
        if not once(sid):
            continue
        secs = sp.get("seconds")
        out.emit({"_time": iso(sp["at"]), "feed": "wow-level", "char": char, "source_id": sid,
                  "_msg": f"{char} finished level {level} in "
                          f"{round(secs / 3600, 2) if isinstance(secs, (int, float)) else '?'} h played, "
                          f"{sp.get('quests')} quests, {sp.get('kills')} kills",
                  "level": level, "seconds": secs, "xp": sp.get("xp"), "quests": sp.get("quests"),
                  "kills": sp.get("kills"), "partial": bool(sp.get("partial", False))})


def _dungeon_runs(cdb: dict, char: str, once: _Once, out: Out) -> None:
    """One wow-dungeon per instance run that is over."""
    runs = cdb.get("instanceRuns") or {}
    for run in runs.values():
        if not isinstance(run, dict) or not isinstance(run.get("entered"), (int, float)):
            continue
        if not isinstance(run.get("left"), (int, float)):
            continue  # still inside: emitted once it is over
        sid = f"dungeon:{char}:{int(run['entered'])}"
        if not once(sid):
            continue
        out.emit({"_time": iso(run["entered"]), "feed": "wow-dungeon", "char": char, "source_id": sid,
                  "_msg": f"{char} ran {run.get('name')} at level {run.get('level')}: "
                          f"{round((run.get('time') or 0) / 60)} min, {run.get('xp')} xp",
                  "dungeon_id": run.get("id"), "name": run.get("name"), "dungeon_kind": run.get("kind"),
                  "level": run.get("level"), "seconds": run.get("time"), "xp": run.get("xp"),
                  "left": iso(run["left"]), "resumed": iso(run["resumed"]) if run.get("resumed") else None})


def extract_polestar(acct: Path, char_dirs: list[Path], sessions, char_ids, state, out: Out) -> str | None:
    once = _Once(state.setdefault("emitted", []))
    map_names = state.get("map_names", {})
    latest = None
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        pdb = db.get("PolestarDB") or {}
        latest = _alts(pdb, once, latest, out)
        _probed(pdb, once, lambda at: where_at(sessions, char_ids, map_names, at), latest, out)
    for cdir in char_dirs:
        char = char_of(cdir.parent.name)
        for db in read_sv_versions(cdir / "Polestar.lua"):
            cdb = db.get("PolestarCharDB") or {}
            _level_splits(cdb, char, once, out)
            _dungeon_runs(cdb, char, once, out)
    state["emitted"] = sorted(once.seen)
    return latest[0] if latest else None


# ForeverDB_Helper (ForeverDB.net's companion addon, 1.7+, optional): its
# journal, ForeverDBHelperDB.journal["<first name>-<realm>"].entries, gets a
# `k = "player"` entry for each party or raid member on GROUP_ROSTER_UPDATE,
# once per player per day (Journal.lua captureGroup), when the group forms:
# at the entrance or in town, so `instance` is rarely set. The only addon that
# saves who you grouped with. Sent as wow-player, PLAYER_KEYS only: the name,
# level, class, race, role, the zone and, inside a dungeon or raid, that
# instance, and `guildmate`. Never the entry's realm, guild, map id or group
# size, and nothing else of the journal (notes, sessions); its gold ledger is
# extract_foreverdb_gold's.
FDBH_ROLES = {"TANK": "tank", "HEALER": "healer", "DAMAGER": "damage"}
# The journal's layouts this reader knows, by ForeverDBHelperDB.schema: where
# each fact of a groupmate is (Journal.lua captureGroup) and where the
# character's own guild is (captureGuild: `snap.guild` = {guild, rank, index}
# as the journal last saw it, a `k = "guild"` entry each time it changed:
# `what` join, leave, change or promotion, `guild` the new one, or the one
# left). Schema 1 is what 1.7.4 to 1.9.0 write (1.9.0, 2026-12-01: the same
# keys as 1.7.4; its new runs, share and sync sections hold no groupmate).
# A schema not listed is read for nothing and said in the log
# (foreverdb_layout).
FDBH_LAYOUTS = {
    1: {"journal": "journal", "entries": "entries", "kind": "k", "player": "player", "guild_kind": "guild",
        "name": "name", "t": "t", "level": "level", "class": "class", "race": "race", "role": "role",
        "zone": "zone", "instance": "instance", "guild": "guild", "what": "what", "snap": "snap"},
}


def _str(v) -> str | None:
    return v if isinstance(v, str) and v else None


def _own_guild(book: dict, t: float, lay: dict) -> str | None:
    """The character's own guild at `t` as its journal says it: "" in none,
    None when the journal can't tell (a `change` is its oldest guild entry
    and `t` is before it, or no snapshot). Never a roster."""
    changes = [e for e in _lua_list(book.get(lay["entries"]))
               if isinstance(e, dict) and e.get(lay["kind"]) == lay["guild_kind"]
               and isinstance(e.get(lay["t"]), (int, float)) and isinstance(e.get(lay["guild"]), str)]
    if changes:
        first = changes[0]
        what = first.get(lay["what"])
        now = "" if what == "join" else first[lay["guild"]] if what in ("leave", "promotion") else None
    else:
        snap = ((book.get(lay["snap"]) or {}).get(lay["guild"]))
        now = snap.get(lay["guild"]) if isinstance(snap, dict) and isinstance(snap.get(lay["guild"]), str) else None
    for e in changes:
        if e[lay["t"]] > t:
            break
        now = "" if e.get(lay["what"]) == "leave" else e[lay["guild"]]
    return now


def _guildmate(e: dict, book: dict, t: float, lay: dict) -> bool | None:
    """Whether a groupmate was in the character's guild, as the journal
    states both at that time: True or False, None when it can't tell. The
    helper writes a groupmate's guild only when the game gave one (no key:
    no guild, or not read), so a groupmate without one is None. So is a
    character without one: the journal writes a `leave` and a `join` a
    second or two apart at most logins (the game hasn't loaded the guild
    yet; 28 such pairs in the owner's two journals, 1 Dec 2026)."""
    theirs = _str(e.get(lay["guild"]))
    mine = _own_guild(book, t, lay)
    if not theirs or not mine:
        return None
    return theirs == mine


def foreverdb_layout(db: dict) -> tuple[dict | None, str | None]:
    """(the layout of this ForeverDBHelperDB, None and why when this reader
    doesn't know it)."""
    schema = db.get("schema")
    lay = FDBH_LAYOUTS.get(schema) if isinstance(schema, int) and not isinstance(schema, bool) else None
    if lay is None:
        return None, f"schema {schema!r}, known: {sorted(FDBH_LAYOUTS)}"
    if not isinstance(db.get(lay["journal"]), dict):
        return None, "no journal table"
    return lay, None


def extract_foreverdb_groups(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-player event per groupmate ForeverDB_Helper's journal names,
    for the roster's characters: context `dungeon` inside an instance, else
    `grouped`; source `foreverdb-helper`. A journal is keyed by the first
    name only (UnitName on Forever): one that matches two characters of the
    roster is skipped rather than guessed. A level of 0 is the game's for a
    unit it hadn't loaded (out of range): sent as no level. Once a run, the
    log says when the newest file is in a layout this reader doesn't know,
    or when none of its groupmates has the facts the layout puts there."""
    seen = state.setdefault("fdbh_players", [])
    done = set(seen)
    by_first: dict[str, list[str]] = {}
    for c in chars:
        by_first.setdefault(c.split("-")[0], []).append(c)
    checked = False
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua"):
        db = db.get("ForeverDBHelperDB")
        if not isinstance(db, dict):
            continue
        lay, why = foreverdb_layout(db)
        books = mates = bare = 0
        for key, book in (db.get(lay["journal"]) if lay else {}).items():
            mine = by_first.get(char_of(str(key).split("-")[0]), [])
            if not isinstance(book, dict):
                continue
            books += 1
            for e in _lua_list(book.get(lay["entries"])):
                if not isinstance(e, dict) or e.get(lay["kind"]) != lay["player"] or not _str(e.get(lay["name"])):
                    continue
                t, level = e.get(lay["t"]), e.get(lay["level"])
                if not isinstance(t, (int, float)) or isinstance(t, bool):
                    continue
                mates += 1
                bare += not _str(e.get(lay["class"]))
                if len(mine) != 1:
                    continue
                char = mine[0]
                player = player_of(e[lay["name"]])[0]
                if not valid_char(player) or player in chars:
                    continue
                sid = f"player:foreverdb-helper:{player}:{int(t)}"
                if sid in done:
                    continue
                done.add(sid)
                seen.append(sid)
                inst = e.get(lay["instance"]) is True
                zone = _str(e.get(lay["zone"]))
                ctx = "dungeon" if inst else "grouped"
                ev = {"_time": iso(t), "feed": "wow-player", "char": char, "source_id": sid,
                      "_msg": f"{ctx} {player}" + (f" in {zone}" if zone else ""),
                      "player": player, "context": ctx, "source": "foreverdb-helper", "zone": zone,
                      "dungeon": zone if inst else None,
                      "level": level if isinstance(level, int) and not isinstance(level, bool) and level > 0 else None,
                      "class": _str(e.get(lay["class"])), "race": _str(e.get(lay["race"])),
                      "role": FDBH_ROLES.get(e.get(lay["role"])), "guildmate": _guildmate(e, book, t, lay)}
                out.emit({k: v for k, v in ev.items() if v is not None and (k in EVENT_BASE or k in PLAYER_KEYS)})
        if not checked:  # the newest file says the layout; the .bak is the same helper's or an older one's
            checked = True
            if why is None and mates and bare == mates:
                why = "no groupmate has a class"
            if why:
                log(f"ForeverDB_Helper journal: {books} journals read, {mates} groupmates, {bare} without class: "
                    f"layout not recognised ({why}); update the shipper")


# Where the gold went (owner, 2026-12-06: "sold vs bought plus a ledger of
# where the gold went"). Two addons already save it; nothing else the kit
# reads does (Auctionator's AUCTIONATOR_POSTING_HISTORY holds only what it
# posted, DataStore_Mails and DataStore_Auctions only what is still in the
# mailbox or up for sale, Syndicator the same).
#
# - ForeverDB_Helper 1.7+ (Journal.lua, PLAYER_MONEY): journal[<book>].ledger
#   = {{id, t, delta, before, after, where, sourceKnown, lv, k = "gold"}},
#   one row per change of money, the newest MAX_LEDGER (4000) kept. `where`
#   is the window open at that moment (MERCHANT_SHOW vendor, TRAINER_SHOW
#   trainer, AUCTION_HOUSE_SHOW ah, MAIL_SHOW mail, TAXIMAP_OPENED flight,
#   LOOT_OPENED loot, QUEST_COMPLETE or QUEST_TURNED_IN quest, a bank other),
#   "other" with sourceKnown false when none was. An auction sale arrives as
#   mail, so it is a `mail` row; a repair is a `vendor` row.
# - ForeverDB 0.76+ (Market.lua), only with its "Keep a profit and loss
#   ledger from my mail" setting (mkLedger) on: ForeverDB_DB.myLedger =
#   {{t, type = sale|buy|expired|cancelled|outbid, item, name, q, price,
#   deposit, cut, house}}, read from the auction house's mail
#   (GetInboxInvoiceInfo: price, deposit and the house's cut). Account-wide,
#   by house ("<realm>|<A|H|N>"); never the buyer or seller.
#
# Sent as wow-gold: kind `move` (GOLD_KEYS["move"]) and kind `auction`
# (GOLD_KEYS["auction"]). Never the house's realm, the journal's notes,
# sessions or anything else. An older server stores the feed as it came
# (wow_forever_coach/otherplayers.py screens unknown feeds through unchanged).
GOLD_KEYS = {
    "move": frozenset({"source", "delta_copper", "before_copper", "after_copper", "where", "source_known", "level"}),
    "auction": frozenset({"source", "outcome", "item_id", "item_name", "qty", "price_copper", "deposit_copper",
                          "cut_copper"}),
}
GOLD_WHERE = frozenset({"vendor", "trainer", "ah", "mail", "flight", "loot", "quest", "other"})
AUCTION_OUTCOMES = frozenset({"sale", "buy", "expired", "cancelled", "outbid"})
AUCTION_SENT_KEEP = 4000  # ids remembered: ForeverDB keeps 2000 rows, 90 days
# The gold ledgers' reader. 2: a character's journals read as one ledger, and
# auction rows alike to the second each sent; a state below it reads both
# ledgers once more from their oldest row (extract_foreverdb_gold).
GOLD_READER = 2


def _copper(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _gold_books(db: dict, lay: dict, chars: dict[str, dict]) -> dict[str, list[dict]]:
    """The gold rows of each roster character's journals, read as one ledger;
    a first name two characters share: skipped."""
    by_first: dict[str, list[str]] = {}
    for c in chars:
        by_first.setdefault(c.split("-")[0], []).append(c)
    books: dict[str, list[dict]] = {}
    for key, book in db[lay["journal"]].items():
        mine = by_first.get(char_of(str(key).split("-")[0]), [])
        if len(mine) != 1 or not isinstance(book, dict):
            continue
        books.setdefault(mine[0], []).extend(
            r for r in _lua_list(book.get("ledger")) if isinstance(r, dict) and r.get("k", "gold") == "gold"
            and isinstance(r.get("t"), (int, float)) and not isinstance(r.get("t"), bool)
            and _copper(r.get("delta")) is not None)
    return books


def _gold_moves(char: str, rows: list[dict], marks: dict, out: Out) -> None:
    """A character's ledger rows newer than its mark, one wow-gold `move` each."""
    last = tuple(marks.get(char) or (0, 0))
    for r in sorted(rows, key=lambda r: (r["t"], _copper(r.get("id")) or 0)):
        at = (int(r["t"]), _copper(r.get("id")) or 0)
        if at <= last:
            continue
        where = r.get("where") if r.get("where") in GOLD_WHERE else "other"
        known = r.get("sourceKnown") is True
        out.emit({"_time": iso(r["t"]), "feed": "wow-gold", "kind": "move", "char": char,
                  "source_id": f"gold:foreverdb-helper:{char}:{at[0]}:{at[1]}",
                  "_msg": f"{r['delta']:+d} copper at {where if known else 'no window'}",
                  "source": "foreverdb-helper", "delta_copper": r["delta"],
                  "before_copper": _copper(r.get("before")), "after_copper": _copper(r.get("after")),
                  "where": where, "source_known": known, "level": _copper(r.get("lv"))})
        last = max(last, at)
    if last != (0, 0):
        marks[char] = list(last)


def _auction_char(r: dict, chars: dict[str, dict]) -> str | None:
    """The roster's highest-level character of the house's faction. The
    client's realm folder isn't the realm's name, so the house's side alone
    picks the character."""
    faction = {"A": "alliance", "H": "horde"}.get(str(r.get("house") or "").rpartition("|")[2])
    here = [c for c, v in chars.items()
            if faction is None or str(v.get("faction") or "").lower() in ("", faction)]
    return max(here, key=lambda c: (_copper(chars[c].get("level")) or 0, c)) if here else None


def _auction_rows(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gold `auction` per row of ForeverDB's mail ledger not sent yet."""
    sent = state.setdefault("fdb_auctions", [])
    done = set(sent)
    alike: dict[str, int] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")[:1]:
        led = _lua_list((db.get("ForeverDB_DB") or {}).get("myLedger")) if isinstance(db, dict) else []
        for r in led:
            if not isinstance(r, dict) or r.get("type") not in AUCTION_OUTCOMES:
                continue
            t = r.get("t")
            if not isinstance(t, (int, float)) or isinstance(t, bool):
                continue
            char = _auction_char(r, chars)
            if char is None:
                continue
            item, q = _copper(r.get("item")) or 0, max(1, _copper(r.get("q")) or 1)
            price = _copper(r.get("price")) or 0
            sid = f"auction:foreverdb:{int(t)}:{r['type']}:{item or r.get('name')}:{q}:{price}"
            alike[sid] = alike.get(sid, 0) + 1
            if alike[sid] > 1:
                sid += f":{alike[sid]}"
            if sid in done:
                continue
            done.add(sid)
            sent.append(sid)
            name = r.get("name") if isinstance(r.get("name"), str) else None
            out.emit({"_time": iso(t), "feed": "wow-gold", "kind": "auction", "char": char, "source_id": sid,
                      "_msg": f"auction {r['type']}: {q} x {name or item} for {price} copper",
                      "source": "foreverdb", "outcome": r["type"], "item_id": item or None,
                      "item_name": name[:80] if name else None, "qty": q, "price_copper": price,
                      "deposit_copper": _copper(r.get("deposit")), "cut_copper": _copper(r.get("cut"))})
    del sent[:-AUCTION_SENT_KEEP]


def extract_foreverdb_gold(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gold `move` per change of money ForeverDB_Helper's ledger
    holds, for the roster's characters, newer than the last one sent (a
    journal matched by first name like extract_foreverdb_groups; two
    characters with that first name: skipped). Then one wow-gold `auction`
    per row of ForeverDB's mail ledger, for the roster's highest-level
    character of that house's realm and faction (the ledger is the
    account's; it doesn't say which character's mail it read).

    A character can have several journals (the Helper keys a book
    "<first name>-<realm>" and kept the older "<first name>-" one): their
    rows are read as one ledger under one mark, so the older book's rows
    are not hidden behind the newer book's mark (2026-12-06: 989 rows of
    24-26 Nov never sent). Two rows of the auction ledger
    alike to the second (two of the same item sold for the same price) are
    two events: the second and later ones carry their rank in the id.

    A shipper whose state predates GOLD_READER reads both ledgers once
    more from their oldest row (no flag needed): the ids are the rows', so
    the server keeps each row once (wow_forever_coach.analysis.prep _gold_ledger)."""
    if state.get("gold_reader", 0) < GOLD_READER:
        state.pop("fdbh_gold", None)
        state.pop("fdb_auctions", None)
        state["gold_reader"] = GOLD_READER
    marks = state.setdefault("fdbh_gold", {})
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua")[:1]:
        db = db.get("ForeverDBHelperDB")
        lay, _ = foreverdb_layout(db) if isinstance(db, dict) else (None, None)
        if not lay:
            continue
        for char, rows in _gold_books(db, lay, chars).items():
            _gold_moves(char, rows, marks, out)
    _auction_rows(acct, chars, state, out)


# ---------------------------------------------------------------------------
# Gear and professions: Syndicator (equipped items), Polestar (profession
# ranks), DataStore_Crafts (each profession's rank and cap, when Altoholic
# is installed; else the server reads the cap from the Recorder),
# GearQuestForever (tracked upgrades). Talents and the look come from
# Battle.net's API only (the exporter), never from a local file.
# ---------------------------------------------------------------------------

# Syndicator's `equipped` is a Lua array from inventory slot 0 (ammo): its
# index is the slot + 1. Slots 20 and up are bags, not gear.
SLOTS = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet",
         9: "Wrist", 10: "Hands", 11: "Finger", 12: "Finger", 13: "Trinket", 14: "Trinket", 15: "Back",
         16: "Main hand", 17: "Off hand", 18: "Ranged", 19: "Tabard"}
NO_ITEM_LEVEL = {4, 19}  # shirt and tabard: cosmetic, left out of the average
PROFESSIONS = {129: "First Aid", 164: "Blacksmithing", 165: "Leatherworking", 171: "Alchemy", 182: "Herbalism",
               185: "Cooking", 186: "Mining", 197: "Tailoring", 202: "Engineering", 333: "Enchanting",
               356: "Fishing", 393: "Skinning"}
# A line is `[id]="..."` (Polestar before 0.5.0.2) or `id<TAB>...` (its
# chunked tables, DB.RegisterChunks, from 0.5.0.2 on).
_ITEMDB_STATS = re.compile(r'^\[?(\d+)(?:\]="|\t)(\d+) (\d+) (\d+) (\d+) ', re.M)
# Names: not a stats line, a quest line ("44 40 1 ...") or a source ("q1031").
_ITEMDB_NAME = re.compile(r'^\[?(\d+)(?:\]="|\t)((?!\d+ \d+ |[qdc]\d)[^"\t\n]+)', re.M)
_LINK_NAME = re.compile(r"\|h\[([^\]]*)\]\|h")
# item:<id>:<enchantId>:<gem1>...: the enchant is the link's second field.
_LINK_ITEM = re.compile(r"(?:\|H|(?<![A-Za-z]))item:(\d+):(-?\d*)")


def link_enchant(link) -> int | None:
    """The enchant id in an item link: 0 when the field is empty or 0 (no
    enchant), None when there's no item link at all (unknown)."""
    m = _LINK_ITEM.search(str(link or ""))
    if not m:
        return None
    return int(m.group(2)) if m.group(2).lstrip("-").isdigit() and int(m.group(2)) > 0 else 0


def link_bonuses(link) -> dict:
    """The count at field 13 and the IDs after it. A missing or truncated link gives no evidence."""
    m = _LINK_ITEM.search(link) if isinstance(link, str) else None
    if not m:
        return {}
    fields = link[m.start(1):].partition("|")[0].split(":")
    count = fields[12] if len(fields) > 12 else ""
    if count in ("", "0"):
        return {"bonus_ids": []}
    ids = fields[13:]
    if not count.isascii() or not count.isdigit() or len(count) > 3 or len(ids) < int(count):
        return {}
    ids = ids[:int(count)]
    if not all(v.isascii() and v.isdigit() and 0 < len(v) <= 10 for v in ids):
        return {}
    return {"bonus_ids": [int(v) for v in ids]}


ITEMDB: dict[str, dict] = {}


def item_db() -> dict[str, dict]:
    """item id -> (item level, required level) and item id -> name, from
    Polestar_ItemDB: Forever.lua (Forever's own stats) over Items.lua (the
    Classic Era client tables). Empty without the addon."""
    if not ITEMDB:
        stats: dict[int, tuple[int, int]] = {}
        nm: dict[int, str] = {}
        for rel in ("Polestar_ItemDB/Forever.lua", "Polestar_ItemDB/Items.lua"):
            try:
                text = (WOW / "Interface" / "AddOns" / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            # Only DB.Register's table (DB.RegisterChunks' from Polestar
            # 0.5.0.2 on) holds item stats; RegisterLeveling's quest table
            # has lines of the same shape keyed by quest id.
            start = text.find("DB.Register(")
            if start < 0:
                start = text.find("DB.RegisterChunks(")
            end = text.find("\n})", start)
            block = text[start:end] if start >= 0 else ""
            for m in _ITEMDB_STATS.finditer(block):
                stats.setdefault(int(m.group(1)), (int(m.group(3)), int(m.group(4))))
            for m in _ITEMDB_NAME.finditer(text):
                nm.setdefault(int(m.group(1)), m.group(2))
        ITEMDB.update(stats=stats, names=nm)
    return ITEMDB


def item_info(item_id: int, link_name: str | None = None) -> dict:
    db = item_db()
    ilvl, req = (db.get("stats") or {}).get(item_id, (None, None))
    name = link_name or names("Items").get(item_id) or (db.get("names") or {}).get(item_id)
    return {"item_id": item_id, "name": name, "item_level": ilvl, "req_level": req or None}


def _first(*dbs: dict | None):
    return next((d for d in dbs if isinstance(d, dict)), None)


def _syndicator_sheet(acct: Path, char: str) -> dict | None:
    """The character's entry in Syndicator's data, None when it doesn't know it."""
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") or {}
        if isinstance(det, dict) and char_of(str(det.get("character") or "")) == char:
            return c
    return None


def _equipped(sheet: dict | None) -> tuple[list[dict], int | None]:
    """(the items worn, by slot; the ammo's item id) of a Syndicator sheet."""
    items = []
    ammo_item_id = None
    for idx, it in ((sheet or {}).get("equipped") or {}).items():
        try:
            slot = int(idx) - 1
        except (TypeError, ValueError):
            continue
        if not isinstance(it, dict) or type(it.get("itemID")) is not int:
            continue
        if slot == 0 and it["itemID"] > 0:
            ammo_item_id = it["itemID"]
        if slot not in SLOTS:
            continue
        m = _LINK_NAME.search(str(it.get("itemLink") or ""))
        info = item_info(it["itemID"], m.group(1) if m else None)
        items.append({"slot": slot, "slot_name": SLOTS[slot], **info,
                      "quality": it.get("quality") if isinstance(it.get("quality"), int) else None,
                      # Since 0.2.2; the server reads a missing key as "unknown".
                      "enchant_id": link_enchant(it.get("itemLink")), **link_bonuses(it.get("itemLink"))})
    items.sort(key=lambda i: i["slot"])
    return items, ammo_item_id


def _professions(acct: Path, char: str) -> list[dict]:
    """The character's professions: Polestar's ranks, with DataStore_Crafts'
    caps (profession_caps), highest rank first."""
    profs: dict[int, dict] = {}
    pole = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar.lua")), None) or {}
    for key, c in ((((pole.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
        if isinstance(c, dict) and char_of(c.get("name") or str(key).split("-")[0]) == char:
            for sid, rank in (c.get("profs") or {}).items():
                if isinstance(sid, int) and isinstance(rank, (int, float)):
                    profs[sid] = {"skill_id": sid, "name": PROFESSIONS.get(sid), "rank": int(rank)}
    for sid, cap in profession_caps(acct, char).items():
        p = profs.setdefault(sid, {"skill_id": sid, "name": PROFESSIONS.get(sid), "rank": cap["rank"]})
        p.update(rank=max(p["rank"], cap["rank"]), cap=cap["cap"], cap_at=cap["cap_at"])
    return sorted((p for p in profs.values() if p["name"]), key=lambda p: (-(p["rank"] or 0), p["name"]))


def _spec(acct: Path, char: str, cls, gq: dict) -> tuple[str | None, str | None]:
    """(spec, the addon it came from): ForeverLevelingBiS's, else
    GearQuestForever's pick for the class."""
    spec = spec_from = None
    bis = next(iter(read_sv_versions(acct / "SavedVariables" / "ForeverLevelingBiS.lua")), None) or {}
    for key, c in (((bis.get("ForeverLevelingBiSDB") or {}).get("chars")) or {}).items():
        if char_of(str(key).split("-")[0]) == char and isinstance(c, dict) and isinstance(c.get("spec"), str):
            spec, spec_from = c["spec"], "ForeverLevelingBiS"
    if not spec and isinstance(cls, str):
        spec = ((gq.get("specPick") or {}).get(cls))
        spec_from = "GearQuestForever" if spec else None
    return spec, spec_from


def _wanted(gq: dict) -> list[dict]:
    """Upgrades the player chose to hunt in GearQuestForever:
    "gen:<class>:<item id>:<slot>:<level>:<spec>:<faction>" -> status."""
    wanted = []
    for key, h in (gq.get("hunts") or {}).items():
        parts = str(key).split(":")
        if len(parts) < 5 or not isinstance(h, dict) or h.get("status") != "tracked" or not parts[2].isdigit():
            continue
        info = item_info(int(parts[2]))
        wanted.append({**info, "slot_name": parts[3], "level": int(parts[4]) if parts[4].isdigit() else None})
    wanted.sort(key=lambda w: (w["level"] or 0, w["slot_name"]))
    return wanted


def _class_train_level(cdir: Path) -> dict:
    """Polestar's last class trainer visit: the level it was at (Engine.lua
    classTrainVisit, set when a class trainer's window opens)."""
    pcdb = next(iter(read_sv_versions(cdir / "Polestar.lua")), None) or {}
    visit = (pcdb.get("PolestarCharDB") or {}).get("classTrainVisit")
    return {"class_train_level": int(visit)} if isinstance(visit, (int, float)) and visit > 0 else {}


def gear_of(acct: Path, cdir: Path, char: str) -> dict | None:
    """The character sheet for one character, from the account's and the
    character's SavedVariables. None when no addon knows its gear or skills."""
    sheet = _syndicator_sheet(acct, char)
    det = (sheet or {}).get("details") or {}
    items, ammo_item_id = _equipped(sheet)
    professions = _professions(acct, char)
    cls = det.get("className")
    gq = (_first(*read_sv_versions(cdir / "GearQuestForever.lua")) or {}).get("GearQuestForeverCharDB") or {}
    spec, spec_from = _spec(acct, char, cls, gq)
    wanted = _wanted(gq)
    if not items and not professions and not ammo_item_id:
        return None
    recipes = recipes_of(acct, char)
    rated = [i["item_level"] for i in items if i["slot"] not in NO_ITEM_LEVEL and i["item_level"]]
    # Syndicator doesn't know the character: its equipment wasn't seen, so
    # `items` goes out (unknown), not as an empty list that reads "wears
    # nothing" and hides an earlier sheet's items (evidence property (d)).
    return {"items": items if sheet is not None else None, "professions": professions, "wanted": wanted,
            **({"ammo_item_id": ammo_item_id} if ammo_item_id else {}),
            "item_level": round(sum(rated) / len(rated), 1) if rated else None,
            "spec": spec.title() if isinstance(spec, str) else None,
            "spec_from": spec_from if isinstance(spec, str) else None,
            # Sex and guild come from Battle.net's profile (owner, 2026-11-20).
            "class": cls, "race": det.get("race"), "faction": det.get("faction"),
            **({"recipes": recipes} if recipes else {}),
            **_class_train_level(cdir)}


def datastore_crafts(acct: Path, char: str) -> dict | None:
    """The character's row of DataStore_Crafts (Altoholic's data store), or
    None. Its characters are keyed "Default.<realm>.<Name>" (DataStore.lua);
    one character can hold two keys (one with an empty realm,
    "Default..<Name>", seen 2026-11-23): the row DataStore updated last wins."""
    sv = acct / "SavedVariables"
    ids = next(iter(read_sv_versions(sv / "DataStore.lua")), None) or {}
    crafts = next(iter(read_sv_versions(sv / "DataStore_Crafts.lua")), None) or {}
    keys = ((ids.get("DataStore_CharacterIDs") or {}).get("Set")) or {}
    rows = crafts.get("DataStore_Crafts_Characters") or {}
    mine = [rows.get(v) for k, v in keys.items() if isinstance(k, str) and char_of(k.rsplit(".", 1)[-1]) == char]
    mine = [c for c in mine if isinstance(c, dict)]
    return max(mine, key=lambda c: c.get("lastUpdate") if isinstance(c.get("lastUpdate"), int | float) else 0,
               default=None)


def profession_caps(acct: Path, char: str) -> dict[int, dict]:
    """skill id -> {rank, cap, cap_at} from DataStore_Crafts: the game's own
    skill list (GetProfessions + GetProfessionInfo), rescanned at every login
    and skill-up and saved at logout. Ranks[slot] = rank + (max rank << 16),
    Indices = {profession name: slot} (DataStore_Crafts_Retail.lua
    SetProfessionRank); cap_at is the row's lastUpdate (unix seconds).
    The cap is the point: Polestar saves the rank only, and Polestar
    Recorder writes a skill record only when the list changes while it
    records, so a trainer visit it didn't see left an Expert enchanter
    told to train Expert (2026-11-24). Names are the English ones of
    PROFESSIONS: another client language finds none, and the server falls
    back to the Recorder and the trainer tiers."""
    c = datastore_crafts(acct, char)
    if not c:
        return {}
    by_name = {n.lower(): sid for sid, n in PROFESSIONS.items()}
    ranks = c.get("Ranks") or {}
    ranks = ranks if isinstance(ranks, dict) else dict(enumerate(ranks, 1))
    at = c.get("lastUpdate")
    out = {}
    for name, slot in (c.get("Indices") or {}).items():
        sid, v = by_name.get(str(name).lower()), ranks.get(slot)
        if sid is None or not isinstance(v, int) or v <= 0:
            continue
        rank, cap = v & 0xFFFF, v >> 16
        if cap:
            out[sid] = {"rank": rank, "cap": cap, "cap_at": int(at) if isinstance(at, int | float) else None}
    return out


def recipes_of(acct: Path, char: str) -> list[dict]:
    """The recipes the character knows, per profession, from DataStore_Crafts
    (Altoholic's data store): [{profession, known: [spell IDs], seen}].
    DataStore saves every recipe of a profession window the character opened,
    each as one number: bit 2 learned, bits 7 and up the recipe's spell ID
    (DataStore_Crafts_Retail.lua _GetRecipeInfo). A profession whose window
    was never opened lists none and is left out: unknown, not "unlearned".
    Its characters are keyed "Default.<realm>.<Name>" (DataStore.lua)."""
    c = datastore_crafts(acct, char)
    profs = (c or {}).get("Professions") or {}
    learned = journal_recipes(acct, char)
    out = []
    for p in (profs.values() if isinstance(profs, dict) else profs):
        if not isinstance(p, dict) or not isinstance(p.get("Name"), str):
            continue
        known, seen, listed = set(), 0, set()
        for cat in (p.get("Crafts") or {}).values():
            for v in (cat.values() if isinstance(cat, dict) else cat if isinstance(cat, list) else []):
                if isinstance(v, int) and v > 0:
                    seen += 1
                    listed.add(v >> 7)
                    if v >> 2 & 1:
                        known.add(v >> 7)
        # DataStore rescans a profession only when its window opens (TRADE_SKILL_SHOW): a pattern learned
        # since stays "unlearned" there until then (2026-12-10: three patterns learned at 11:13, still
        # unlearned at 11:14). ForeverDB_Helper's journal logs each learned recipe as it happens; a spell
        # this profession's list holds is learned.
        known |= learned & listed
        if seen:
            out.append({"profession": p["Name"], "known": sorted(known), "seen": seen})
    return sorted(out, key=lambda r: r["profession"])


def journal_recipes(acct: Path, char: str) -> set[int]:
    """The recipe spells ForeverDB_Helper's journal saw the character learn
    (journal["<first name>-<realm>"].entries, `k = "recipe"`, `spell`): its
    Journal.lua logs one on each recipe learned, whether or not a profession
    window opens. Every journal of the character's first name is read, as the
    gold ledger reads them (one character can hold a second, realm-less key,
    seen 2026-12-10). Empty without the addon or with a layout this reader
    doesn't know."""
    first = char.split("-")[0]
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB_Helper.lua")[:1]:
        db = db.get("ForeverDBHelperDB")
        lay, _ = foreverdb_layout(db) if isinstance(db, dict) else (None, None)
        if not lay:
            return set()
        books = [b for k, b in db[lay["journal"]].items()
                 if isinstance(b, dict) and char_of(str(k).split("-")[0]) == first]
        return {int(r["spell"]) for b in books for r in _lua_list(b.get(lay["entries"]))
                if isinstance(r, dict) and r.get(lay["kind"]) == "recipe" and isinstance(r.get("spell"), int)
                and not isinstance(r.get("spell"), bool) and r["spell"] > 0}
    return set()


def extract_gear(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-gear event per character each time its sheet changes (gear,
    skills, guild, tracked upgrades), for every character of the roster.
    The time is the character's logout snapshot in Polestar, when the game
    wrote these files, else the newest of the files read."""
    seen = state.setdefault("gear", {})
    logout: dict[str, float] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        for key, c in ((((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
            if isinstance(c, dict) and isinstance(c.get("seen"), (int, float)):
                ch = char_of(c.get("name") or str(key).split("-")[0])
                logout[ch] = max(logout.get(ch, 0), c["seen"])
    for char, c in sorted(chars.items()):
        # The character's own SavedVariables, when it has a folder.
        cdir = (c.get("folder") or acct / "-" / "-" / char) / "SavedVariables"
        g = gear_of(acct, cdir, char)
        if g is None:
            continue
        digest = hashlib.sha1(json.dumps(g, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        at, basis = logout.get(char), None  # the logout is in Polestar's content: exact
        if at is None:
            at, basis = dated(*observed(acct / "SavedVariables" / "Syndicator.lua", cdir / "Polestar.lua"))
        profs = ", ".join(f"{p['name']} {p['rank']}" for p in g["professions"])
        # The id is the occurrence (content and capture time), not the content
        # alone: a sheet worn again later is a second record, and readers keep
        # the newest copy of an id (review 2026-11-21, C; old ids:
        # wow_forever_coach.stores.record_id). A resend of this line keeps it.
        out.emit({"_time": iso(at), "feed": "wow-gear", "char": char,
                  "source_id": f"gear:{char}:{digest}:{int(at)}", "at_basis": basis,
                  "_msg": f"{char}: {len(g.get('items') or [])} items equipped"
                          + (f", item level {g['item_level']}" if g["item_level"] else "")
                          + (f"; {profs}" if profs else ""),
                  **g})


def _slots(containers):
    """Each filled slot of Syndicator's bags or bank: a Lua array of
    containers, each a Lua array of slots ({} when empty, else itemID,
    itemCount, itemLink...; Tracking/BagCache.lua)."""
    for bag in (containers.values() if isinstance(containers, dict) else containers or []):
        for it in (bag.values() if isinstance(bag, dict) else bag or []):
            if isinstance(it, dict) and isinstance(it.get("itemID"), int) and it["itemID"] > 0:
                yield it


def _item_ids(containers) -> list[int]:
    """The item IDs in Syndicator's bags or bank (_slots), sorted."""
    return sorted({it["itemID"] for it in _slots(containers)})


def _item_counts(containers) -> list[list[int]]:
    """[[item ID, count], ...] in Syndicator's bags or bank, sorted by ID:
    each item's itemCount summed over its stacks and containers. A slot
    without a count holds one."""
    n: dict[int, int] = {}
    for it in _slots(containers):
        c = it.get("itemCount")
        n[it["itemID"]] = n.get(it["itemID"], 0) + (c if isinstance(c, int) and c > 0 else 1)
    return [[i, n[i]] for i in sorted(n)]


def inventory_of(acct: Path, char: str) -> dict | None:
    """Which items the character holds in its bags and its bank, by ID
    (`bags`, `bank`) and with counts (`bags_n`, `bank_n`), from Syndicator (the bank as it was the last time the character opened
    it). None when Syndicator doesn't know the character or hasn't scanned
    its bags yet (no containers); empty lists when it holds nothing. `bank`
    None (left out of the event) when Syndicator holds no bank containers:
    a bank never opened is unknown, and an empty list would read as "holds
    nothing" and erase an earlier read (evidence properties (d), (e)).
    `bank_n` goes with `bank`: None (left out) whenever it is."""
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") or {}
        if isinstance(det, dict) and char_of(str(det.get("character") or "")) == char:
            if not c.get("bags"):
                return None
            bank = c.get("bank") or None
            return {"bags": _item_ids(c.get("bags")), "bank": _item_ids(bank) if bank else None,
                    "bags_n": _item_counts(c.get("bags")), "bank_n": _item_counts(bank) if bank else None}
    return None


def extract_inventory(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-bags event per character each time what its bags or bank
    hold changes (the item IDs or their counts): what it has, for
    "obtained" next to a dungeon's drops, and how many. `bags`/`bank` stay
    ID lists for servers before the counts; `bags_n`/`bank_n` are
    [item ID, count] pairs. No links."""
    seen = state.setdefault("bags", {})
    for char in sorted(chars):
        inv = inventory_of(acct, char)
        if inv is None:
            continue
        digest = hashlib.sha1(json.dumps(inv, sort_keys=True).encode()).hexdigest()[:12]
        previous = seen.get(char)
        parts = {k: hashlib.sha1(json.dumps(inv[k + "_n"]).encode()).hexdigest()[:12]
                 for k in ("bags", "bank") if inv[k] is not None}
        # Older shippers kept one digest for both containers. Seed the
        # separate markers without re-dating the last observation.
        known = previous if isinstance(previous, dict) else {}
        seen[char] = {**known, **parts}
        changed = [k for k, value in parts.items() if value != known.get(k)]
        if previous == digest or not changed:
            continue
        at, basis = dated(*observed(acct / "SavedVariables" / "Syndicator.lua"))
        fields = {field: inv[field] if k in changed else None for k in ("bags", "bank") for field in (k, k + "_n")}
        # Keep the content ID stable when an old archive has only the commit's
        # time. Readers use _time alongside this ID for repeated observations.
        out.emit({"_time": iso(at), "feed": "wow-bags", "char": char, "source_id": f"bags:{char}:{digest}",
                  "at_basis": basis,
                  "_msg": f"{char}: " + ", ".join(f"{len(inv[k])} items in {k}" for k in changed),
                  **fields})


# ---------------------------------------------------------------------------
# The roster: every character any local file knows, not only Polestar's
# ---------------------------------------------------------------------------

def char_folders(acct: Path) -> list[Path]:
    """Each character's WTF folder in an account folder: <realm>/<char>/."""
    return [d for d in sorted(acct.glob("*/*")) if d.is_dir() and d.parent.name != "SavedVariables"]


def roster(acct: Path) -> dict[str, dict]:
    """Every character of one account folder: its WTF folder
    (<realm>/<char>/, written at each login), Polestar's alts list and
    Syndicator's characters. Auctionator keeps nothing per character.
    char -> what is known: realm, race, class, faction, money, level, last
    seen, and which sources know it. Sex and guild are Battle.net's (owner,
    2026-11-20), not read here."""
    chars: dict[str, dict] = {}

    def put(char: str, source: str, **kv) -> None:
        c = chars.setdefault(char, {"sources": set(), "seen": 0.0})
        c["sources"].add(source)
        for k, v in kv.items():
            if k == "seen":
                c["seen"] = max(c["seen"], v or 0.0)
            elif v not in (None, "") and c.get(k) in (None, ""):
                c[k] = v

    for d in char_folders(acct):
        times = [f.stat().st_mtime for f in d.rglob("*") if f.is_file()]
        put(char_of(d.name), "folder", folder=d, seen=max(times, default=0.0), realm=d.parent.name)
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua"):
        for key, c in ((((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) or {}).items():
            if isinstance(c, dict):
                put(char_of(c.get("name") or str(key).split("-")[0]), "polestar",
                    seen=c.get("seen") if isinstance(c.get("seen"), (int, float)) else 0.0,
                    level=c.get("level"), race=c.get("race"), **{"class": c.get("class")},
                    faction=c.get("faction"))
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        put(char_of(str(det["character"])), "syndicator", race=det.get("race"),
            **{"class": det.get("className")}, faction=det.get("faction"),
            money_copper=c.get("money") if isinstance(c.get("money"), int) else None)
    return chars


def extract_roster(chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-character snapshot for each character Polestar doesn't track
    (Polestar's own logout snapshots cover the others), each time what is
    known about it changes. Its time is the newest file in its WTF folder:
    the client writes them at login and logout."""
    sent = state.setdefault("roster", {})
    for char, c in sorted(chars.items()):
        if "polestar" in c["sources"]:
            continue
        ev = {"realm": c.get("realm"), "race": c.get("race"), "class": c.get("class"),
              "faction": c.get("faction"), "money_copper": c.get("money_copper"),
              "level": c.get("level"), "source": ",".join(sorted(c["sources"]))}
        digest = hashlib.sha1(json.dumps(ev, sort_keys=True).encode()).hexdigest()[:12]
        if sent.get(char) == digest:
            continue
        sent[char] = digest
        what = " ".join(str(x).title() for x in (c.get("race"), c.get("class")) if x)
        at, basis = dated(c["seen"] or None)
        out.emit({"_time": iso(at), "feed": "wow-character", "char": char, "at_basis": basis,
                  "source_id": f"character:{char}:{digest}",
                  "_msg": f"{char}: {what or 'only its WTF folder'} ({ev['source']})", **ev})


# ---------------------------------------------------------------------------
# Altoholic's /played (optional): DataStore_Characters, account SavedVariables
# ---------------------------------------------------------------------------

# Read from Thaoky's source (github.com/Thaoky, 2026-10-14 releases, the ones
# Altoholic_Forever depends on):
# - DataStore/DataStore.lua: each character's key is "Default.<realm>.<name>"
#   (ThisCharKey), stored with StoreToSetAndList in DataStore_CharacterIDs =
#   {Set = {[key] = id}, List = {key, ...}, Count = n} (API/Utility.lua).
#   Only Set maps a key to its id. The realm is GetRealmName(), unverified on
#   Forever, so only the name part is used.
# - DataStore_Characters/DataStore_Characters.lua: DataStore_Characters_Info
#   [id] (API/Core.lua GetCharacterDB) holds `name` (AddonFactory's
#   GetPlayerName: "First Last" on Forever), `played` and `playedThisLevel`
#   (seconds, from TIME_PLAYED_MSG, which it requests at every login and
#   /reload: option RequestPlayTime, on by default), `BaseInfo` (bits 0-6:
#   the level, updated at each ding), `lastUpdate` and `lastLogoutTimestamp`.
# `lastUpdate` does NOT mark when `played` was captured: OnPlayerAlive sets
# it at login, then OnPlayerLogout sets it again, to the same time() as
# lastLogoutTimestamp. So played + (lastLogoutTimestamp - lastUpdate) adds
# nothing, and the moment `played` is valid for (the last login or /reload)
# isn't saved anywhere. The server anchors it to a level start instead:
# played - playedThisLevel is /played when that level began, a fixed point,
# and Polestar's splits plus the Recorder's time carry it to now
# (wow_forever_coach.views.played_total). It holds whenever no ding came between
# that login and the save.
DS_LOGGED_IN = 5_000_000_000


def _by_id(v) -> dict[int, object]:
    """A Lua array as the reader gives it (a list, or {"1": a, ...}) by index."""
    if isinstance(v, list):
        return {i + 1: x for i, x in enumerate(v)}
    if isinstance(v, dict):
        return {int(k): x for k, x in v.items() if str(k).isdigit()}
    return {}


def altoholic_played(acct: Path, only: set[str] | None = None) -> list[dict]:
    """One /played snapshot per character and saved version of
    DataStore_Characters.lua: {char, played_total_s, played_level_s, level,
    at, logged_out}. Empty without Altoholic (DataStore) installed. only:
    the account's own roster; any other character is never sent."""
    sv = acct / "SavedVariables"
    keys: dict[int, str] = {}
    for db in read_sv_versions(sv / "DataStore.lua"):
        ids = db.get("DataStore_CharacterIDs") or {}
        if not isinstance(ids, dict):
            continue
        # Set only: List indexes shift when a character is deleted.
        for key, i in (ids.get("Set") or {}).items() if isinstance(ids.get("Set"), dict) else ():
            if isinstance(i, int):
                keys.setdefault(i, str(key))
    out = []
    for db in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(db.get("DataStore_Characters_Info")).items():
            if not isinstance(c, dict):
                continue
            played, at = c.get("played"), c.get("lastUpdate")
            if not isinstance(played, (int, float)) or played <= 0 or not isinstance(at, (int, float)):
                continue
            name = c.get("name") or keys.get(i, "").rsplit(".", 1)[-1]
            if not name or (only is not None and char_of(str(name)) not in only):
                continue
            lvl = c.get("BaseInfo")
            plv = c.get("playedThisLevel")
            out_ts = c.get("lastLogoutTimestamp")
            out.append({"char": char_of(str(name)), "played_total_s": int(played),
                        "played_level_s": int(plv) if isinstance(plv, (int, float)) else None,
                        "level": int(lvl) & 0x7F if isinstance(lvl, (int, float)) else None,
                        "at": float(at),
                        "logged_out": isinstance(out_ts, (int, float)) and out_ts < DS_LOGGED_IN})
    return out


# ---------------------------------------------------------------------------
# Altoholic's other modules (optional): spellbook, reputations, the purse and
# XP, stats and lockouts (owner, 2026-11-22)
# ---------------------------------------------------------------------------

# Read from Thaoky's source (github.com/Thaoky, the 2026-10-14 releases
# Altoholic_Forever 1.60.005 depends on). Forever runs each module's
# mainline branch (AddonFactory isForever implies isMainline). Every table
# is account-wide and keyed by the character id of DataStore_CharacterIDs
# (ds_names). Only the account's own roster is ever sent, and only the
# fields in ALTO_KEYS; wow_forever_coach/otherplayers.py screens /ingest with a copy.
# Never read, by design: Agenda Contacts (the friends list) and Calendar
# (event titles other players write), the guild banks and guild members'
# gear (Containers/Inventory _Guilds), Mails (senders, subjects, bodies),
# Auctions (bidders), Altoholic_Sharing_Options, DataStore_GuildIDs,
# DataStore_CharacterGuilds, Reputations' guildName and guildRep,
# Characters' guildRankIndex and BaseInfo's gender bits.
#
# - DataStore_Spells.lua: DataStore_Spells_Characters[id].Spells[tab] =
#   {n...}, one per spellbook entry (ScanSpellTab_Retail): bits 0-7 the
#   level a not-yet-learned entry (FutureSpell) becomes available at, 0
#   when known; bits 8 and up the spell id. englishClass ("PRIEST").
# - DataStore_Reputations.lua: DataStore_Reputations_Characters[id]
#   .Factions[factionID] = n (ScanSingleFaction): bits 0-2 the type (0 a
#   normal faction; friendship and major factions, retail only, are left
#   out), bit 3 negative, bits 4-7 the standing (1 hated .. 8 exalted),
#   bits 8+ the points counted from the start of neutral (the game's
#   currentStanding; negative when bit 3 is set), as the Recorder's rep
#   records count them. A snapshot: each scan overwrites it.
# - DataStore_Characters.lua: DataStore_Characters_Info[id] money (copper),
#   XP, maxXP, restXP, zone, subZone, bindLocation, refreshed at login, on
#   each money/XP/zone/hearth event and at logout.
# - DataStore_Stats.lua: DataStore_Stats_Characters[id] (ScanStats) as
#   "|"-joined strings: Base "str|agi|sta|int|armor" (the loop stops at 4:
#   no spirit), Melee "min-max|speed|AP|hit rating|crit %|expertise",
#   Ranged "min-max|speed|AP|hit rating|crit %", Spell "+damage|+healing|
#   hit rating|crit %|haste rating|mp5", Defense "armor|0|dodge %|parry %|
#   block %|resilience", PVP "honorable kills|dishonorable kills" (the
#   lifetime counts), HealthMax, MaxPower "power type|max". No resistances
#   anywhere.
# - DataStore_Agenda.lua: DataStore_Agenda_SavedInstances[id]["<instance>|
#   <instanceID>"] = "reset s|scan time|extended|isRaid" (API/
#   SavedInstances.lua; expired ones are dropped by the addon) and
#   DataStore_Agenda_BossKills[id][same key] = {"<boss>|0/1"...}; the
#   account's DataStore_Agenda_Options WeeklyResetDay (0 Sunday) and
#   WeeklyResetHour. Empty until a lockout exists (raids open 2026-12-09).

# What each Altoholic event may carry besides EVENT_BASE (the shipper's
# allowlist; wow_forever_coach/otherplayers.py ALTO_KEYS is the /ingest copy,
# tests/test_otherplayers.py keeps them equal). "sheet" is the
# wow-character snapshot with source altoholic.
ALTO_STATS = ("health_max", "power_type", "power_max", "strength", "agility", "stamina", "intellect", "armor",
              "melee_dmg_min", "melee_dmg_max", "melee_speed", "melee_ap", "melee_hit_rating", "melee_crit_pct",
              "expertise", "ranged_dmg_min", "ranged_dmg_max", "ranged_speed", "ranged_ap", "ranged_hit_rating",
              "ranged_crit_pct", "spell_bonus_dmg", "spell_bonus_heal", "spell_hit_rating", "spell_crit_pct",
              "spell_haste_rating", "mp5", "dodge_pct", "parry_pct", "block_pct", "resilience",
              "honorable_kills", "dishonorable_kills")
ALTO_KEYS = {
    "spells": frozenset({"source", "at_basis", "class", "spells", "known", "future"}),
    "reps": frozenset({"source", "at_basis", "factions", "n"}),
    "stats": frozenset({"source", "at_basis", *ALTO_STATS}),
    "lockouts": frozenset({"source", "at_basis", "lockouts", "n", "weekly_reset_day", "weekly_reset_hour"}),
    "sheet": frozenset({"source", "at_basis", "level", "xp", "xp_max", "rested_xp", "money_copper", "zone",
                        "subzone", "bind", "logged_out"}),
}


def ds_names(acct: Path) -> dict[int, str]:
    """DataStore's character id -> the character (folder form): the key in
    DataStore_CharacterIDs.Set ("Default.<realm>.<First Last>"; Set only,
    List indexes shift when a character is deleted), or the `name`
    DataStore_Characters_Info saved."""
    sv = acct / "SavedVariables"
    names: dict[int, str] = {}
    for d in read_sv_versions(sv / "DataStore.lua"):
        ids = (d.get("DataStore_CharacterIDs") or {}).get("Set") if isinstance(d, dict) else None
        for key, i in (ids.items() if isinstance(ids, dict) else ()):
            if isinstance(i, int) and str(key).rsplit(".", 1)[-1].strip():
                names.setdefault(i, char_of(str(key).rsplit(".", 1)[-1]))
    for d in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(d.get("DataStore_Characters_Info") if isinstance(d, dict) else None).items():
            if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip():
                names[i] = char_of(c["name"])
    return names


def _ds_rows(acct: Path, file: str, table: str, names: dict[int, str]) -> dict[str, dict]:
    """char -> its row of one DataStore module's per-character table, from
    the newest save (the file, else its .bak). Nothing without the file.
    DataStore can keep two ids for one character (one key with an empty
    realm, one with it: datastore_crafts), the older row no longer
    updated: the row with the newest lastUpdate wins, never the last id
    read (on one real archive the stale row matched Syndicator's worn gear
    in 39 of 111 versions, the newest in 111 of 111)."""
    db = next(iter(read_sv_versions(acct / "SavedVariables" / file)), None) or {}
    out: dict[str, dict] = {}
    for i, row in sorted(_by_id(db.get(table)).items()):
        if not (isinstance(row, dict) and names.get(i)):
            continue
        have = out.get(names[i])
        if have is None or (_ds_time(row) or 0) > (_ds_time(have) or 0):
            out[names[i]] = row
    return out


def _ds_time(row: dict) -> float | None:
    t = row.get("lastUpdate")
    return float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and 0 < t < DS_LOGGED_IN else None


def _ds_num(v):
    """One number of a DataStore stats string ("12", "3.50", "nil"), else None."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    return int(x) if x == int(x) and "." not in str(v) else round(x, 2)


def _ds_fields(s, names: tuple) -> dict:
    """A "|"-joined DataStore_Stats string as {name: number}; a name None skips its part."""
    parts = s.split("|") if isinstance(s, str) else []
    return {n: _ds_num(p) for n, p in zip(names, parts, strict=False) if n}


def _ds_range(s, lo: str, hi: str) -> dict:
    a, _, b = str(s).partition("-")
    return {lo: _ds_num(a), hi: _ds_num(b)}


def altoholic_spells(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {class, spells: [[spell id, level]] (level 0: known, else the
    level it becomes available at), at}."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Spells.lua", "DataStore_Spells_Characters", names).items():
        best: dict[int, int] = {}
        tabs = row.get("Spells")
        for tab in (tabs.values() if isinstance(tabs, dict) else tabs if isinstance(tabs, list) else []):
            for v in (tab.values() if isinstance(tab, dict) else tab if isinstance(tab, list) else []):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                    continue
                v = int(v)
                sid, lvl = v >> 8, v & 0xFF
                if sid > 0:
                    best[sid] = min(best.get(sid, lvl), lvl)
        if best:
            cls = row.get("englishClass")
            out[char] = {"class": cls if isinstance(cls, str) and cls.isalpha() else None,
                         "spells": [[s, best[s]] for s in sorted(best)], "at": _ds_time(row)}
    return out


def altoholic_reps(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {factions: [[faction id, reaction 1-8, points from neutral]], at}."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Reputations.lua", "DataStore_Reputations_Characters",
                              names).items():
        got = []
        for fid, v in _by_id(row.get("Factions")).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                continue
            v = int(v)
            if v & 0x7:  # friendship or major faction: retail only
                continue
            reaction, value = v >> 4 & 0xF, v >> 8
            if 1 <= reaction <= 8:
                got.append([fid, reaction, -value if v >> 3 & 1 else value])
        if got:
            out[char] = {"factions": sorted(got), "at": _ds_time(row)}
    return out


def altoholic_sheet(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {level, xp, xp_max, rested_xp, money_copper, zone, subzone,
    bind, logged_out, at} from DataStore_Characters_Info."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, c in _ds_rows(acct, "DataStore_Characters.lua", "DataStore_Characters_Info", names).items():
        def n(k):
            v = c.get(k)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None

        def s(k):
            v = c.get(k)
            return v.strip() if isinstance(v, str) and v.strip() else None

        ev = {"money_copper": n("money"), "xp": n("XP"), "xp_max": n("maxXP"), "rested_xp": n("restXP"),
              "zone": s("zone"), "subzone": s("subZone"), "bind": s("bindLocation")}
        if all(v is None for v in ev.values()):
            continue
        lvl = n("BaseInfo")
        out_ts = c.get("lastLogoutTimestamp")
        out[char] = {**ev, "level": (lvl & 0x7F) or None if lvl is not None else None,
                     "logged_out": isinstance(out_ts, (int, float)) and out_ts < DS_LOGGED_IN, "at": _ds_time(c)}
    return out


def altoholic_stats(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {ALTO_STATS..., at} from DataStore_Stats_Characters."""
    names = ds_names(acct) if names is None else names
    out = {}
    for char, c in _ds_rows(acct, "DataStore_Stats.lua", "DataStore_Stats_Characters", names).items():
        st: dict = {"health_max": _ds_num(c.get("HealthMax"))}
        st.update(_ds_fields(c.get("MaxPower"), ("power_type", "power_max")))
        st.update(_ds_fields(c.get("Base"), ("strength", "agility", "stamina", "intellect", "armor")))
        m = c.get("Melee").split("|") if isinstance(c.get("Melee"), str) else []
        if m:
            st.update(_ds_range(m[0], "melee_dmg_min", "melee_dmg_max"))
            st.update(_ds_fields("|".join(m[1:]), ("melee_speed", "melee_ap", "melee_hit_rating", "melee_crit_pct",
                                                "expertise")))
        r = c.get("Ranged").split("|") if isinstance(c.get("Ranged"), str) else []
        if r:
            st.update(_ds_range(r[0], "ranged_dmg_min", "ranged_dmg_max"))
            st.update(_ds_fields("|".join(r[1:]), ("ranged_speed", "ranged_ap", "ranged_hit_rating", "ranged_crit_pct")))
        st.update(_ds_fields(c.get("Spell"), ("spell_bonus_dmg", "spell_bonus_heal", "spell_hit_rating",
                                           "spell_crit_pct", "spell_haste_rating", "mp5")))
        st.update(_ds_fields(c.get("Defense"), (None, None, "dodge_pct", "parry_pct", "block_pct", "resilience")))
        st.update(_ds_fields(c.get("PVP"), ("honorable_kills", "dishonorable_kills")))
        st = {k: v for k, v in st.items() if k in ALTO_STATS and v is not None}
        if st:
            out[char] = {**st, "at": _ds_time(c)}
    return out


def altoholic_lockouts(acct: Path, names: dict[int, str] | None = None) -> dict[str, dict]:
    """char -> {lockouts: [{instance, instance_id, expires, extended, raid,
    bosses: [[boss, killed 0/1]]}], weekly_reset_day, weekly_reset_hour, at}.
    expires: the scan time plus the reset seconds the game gave then."""
    names = ds_names(acct) if names is None else names
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "DataStore_Agenda.lua")), None) or {}
    saved, kills = _by_id(db.get("DataStore_Agenda_SavedInstances")), _by_id(db.get("DataStore_Agenda_BossKills"))
    opts = db.get("DataStore_Agenda_Options") if isinstance(db.get("DataStore_Agenda_Options"), dict) else {}
    day, hour = opts.get("WeeklyResetDay"), opts.get("WeeklyResetHour")
    out = {}
    for i, inst in saved.items():
        if not isinstance(inst, dict) or not names.get(i):
            continue
        got, newest = [], None
        for key, val in inst.items():
            name, _, iid = str(key).rpartition("|")
            reset, scan, ext, raid = (str(val).split("|") + [None] * 4)[:4]
            reset, scan = _ds_num(reset), _ds_num(scan)
            if not name or not iid.isdigit() or not isinstance(reset, int) or not isinstance(scan, int):
                continue
            newest = max(newest or 0, scan)
            bk = (kills.get(i) or {}) if isinstance(kills.get(i), dict) else {}
            bosses = []
            for _, b in sorted(_by_id(bk.get(key)).items()):
                boss, _, k = str(b).rpartition("|")
                if boss and k in ("0", "1"):
                    bosses.append([boss, int(k)])
            got.append({"instance": name, "instance_id": int(iid), "expires": scan + reset,
                        "extended": 1 if ext == "1" else 0, "raid": 1 if raid == "1" else 0, "bosses": bosses})
        if got:
            out[names[i]] = {"lockouts": sorted(got, key=lambda x: (x["instance_id"], x["instance"])),
                             "weekly_reset_day": day if isinstance(day, int) and 0 <= day <= 6 else None,
                             "weekly_reset_hour": hour if isinstance(hour, int) and 0 <= hour <= 23 else None,
                             "at": float(newest) if newest else None}
    return out


# Altoholic's worn gear and bags (optional; owner, 2026-11-29: they replace
# Syndicator's on the suggested list). Thaoky's 2026.10.14 sources:
# - DataStore_Inventory.lua: DataStore_Inventory_Characters[id].Inventory
#   [slot 1-19] = the item link when the item is enchanted, else its item
#   id (ScanInventorySlot); an empty slot holds nothing. No ammo slot.
# - DataStore_Containers.lua: DataStore_Containers_Characters[id].Containers
#   [bag id].items[slot] = stack count + item id << 16 (ScanContainer; saves
#   from before 10.2.013 kept 10 bits for the count: bits 13-15 set,
#   _GetItemCountPosition). Forever runs the mainline branch: bags 0-5
#   (the backpack, four bags and the reagent bag, as Syndicator's
#   AllBagIndexes on Forever), the bank 6-12, scanned only while the bank is
#   open (`bankInfo` is written then: no bankInfo, no bank read yet).
#   The keyring: bag -1 on Forever (Syndicator counts its keyring with the
#   bags; on one real archive its keyring ids were in Altoholic's bag -1
#   in 101 of 101 versions, in no other bag).
# Both keep `lastUpdate` (time()) per character: the read's exact time.
# Never read: DataStore_Inventory_Guilds (guild members' gear) and every
# other Containers table (guild banks, the account bank, void storage,
# keystones).
ALTO_BAGS = range(0, 6)
ALTO_BANK = range(6, 13)
ALTO_KEYRING = (-1,)
_LINK_ID = re.compile(r"item:(\d+)")


def _ds_bags(v) -> dict[int, object]:
    """DataStore's containers by bag id, negative ids too (_by_id keeps
    only the positive ones)."""
    if isinstance(v, list):
        return {i + 1: x for i, x in enumerate(v)}
    if isinstance(v, dict):
        return {int(k): x for k, x in v.items() if str(k).lstrip("-").isdigit()}
    return {}


def _ds_slot(v) -> tuple[int, int] | None:
    """(item id, count) of one DataStore container slot, None for anything else."""
    if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
        return None
    pos = 10 if (v >> 13) & 0x7 else 16
    iid, n = v >> pos, v & ((1 << pos) - 1)
    return (iid, n or 1) if iid > 0 else None


def altoholic_worn(acct: Path, names: dict[int, str]) -> dict[str, dict]:
    """char -> {items, item_level, at} from DataStore_Inventory: every worn
    slot 1-19 (gear_of's item shape; an unenchanted item's enchant is 0).
    A character whose row lists no item is left out: nothing scanned yet."""
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Inventory.lua", "DataStore_Inventory_Characters", names).items():
        items = []
        for slot, v in sorted(_by_id(row.get("Inventory")).items()):
            if slot not in SLOTS:
                continue
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                iid, link = v, None
            elif isinstance(v, str) and (m := _LINK_ID.search(v)):
                iid, link = int(m.group(1)), v
            else:
                continue
            nm = _LINK_NAME.search(link or "")
            items.append({"slot": slot, "slot_name": SLOTS[slot], **item_info(iid, nm.group(1) if nm else None),
                          "enchant_id": link_enchant(link) if link else 0, **link_bonuses(link)})
        if not items:
            continue
        rated = [i["item_level"] for i in items if i["slot"] not in NO_ITEM_LEVEL and i["item_level"]]
        out[char] = {"items": items, "item_level": round(sum(rated) / len(rated), 1) if rated else None,
                     "at": _ds_time(row)}
    return out


def altoholic_held(acct: Path, names: dict[int, str]) -> dict[str, dict]:
    """char -> {bags, bank, bags_n, bank_n, at} from DataStore_Containers,
    in inventory_of's shape: the bank None until it was opened once."""
    out = {}
    for char, row in _ds_rows(acct, "DataStore_Containers.lua", "DataStore_Containers_Characters", names).items():
        bags = _ds_bags(row.get("Containers"))
        if not bags:
            continue
        counts: dict[str, dict[int, int]] = {"bags": {}, "bank": {}}
        for bid, bag in bags.items():
            part = ("bags" if bid in ALTO_BAGS or bid in ALTO_KEYRING else "bank" if bid in ALTO_BANK else None)
            if part is None or not isinstance(bag, dict):
                continue
            for v in _by_id(bag.get("items")).values():
                if (got := _ds_slot(v)) is not None:
                    counts[part][got[0]] = counts[part].get(got[0], 0) + got[1]
        pairs = {k: [[i, n[i]] for i in sorted(n)] for k, n in counts.items()}
        bank = "bankInfo" in row
        out[char] = {"bags": sorted(counts["bags"]), "bank": sorted(counts["bank"]) if bank else None,
                     "bags_n": pairs["bags"], "bank_n": pairs["bank"] if bank else None, "at": _ds_time(row)}
    return out


def extract_altoholic_gear(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """Altoholic's worn items (wow-gear, source altoholic: `items` and
    `item_level` only; the professions, spec and the rest stay on the
    Polestar and Syndicator sheet, gear_of) and its bags and bank (wow-bags,
    source altoholic), one event per character each time it changes, dated
    by DataStore's lastUpdate. The server keeps every source's reads apart
    and picks the newest (wow_forever_coach.gear.pick_sheet, newest_bags)."""
    names = ds_names(acct)
    if not names:
        return
    seen = state.setdefault("altoholic_gear", {})
    for char, g in sorted(altoholic_worn(acct, names).items()):
        if char not in chars:
            continue
        body = {k: g[k] for k in ("items", "item_level")}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(f"gear:{char}") == digest:
            continue
        seen[f"gear:{char}"] = digest
        at, basis = dated(*((g["at"], None) if g["at"] else observed(acct / "SavedVariables" / "DataStore_Inventory.lua")))
        out.emit({"_time": iso(at), "feed": "wow-gear", "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"gear:altoholic:{char}:{digest}:{int(at)}",
                  "_msg": f"{char}: {len(g['items'])} items equipped"
                          + (f", item level {g['item_level']}" if g["item_level"] else "") + " (Altoholic)",
                  **body})
    for char, inv in sorted(altoholic_held(acct, names).items()):
        if char not in chars:
            continue
        body = {k: inv[k] for k in ("bags", "bank", "bags_n", "bank_n")}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(f"bags:{char}") == digest:
            continue
        seen[f"bags:{char}"] = digest
        at, basis = dated(*((inv["at"], None) if inv["at"] else observed(acct / "SavedVariables" / "DataStore_Containers.lua")))
        out.emit({"_time": iso(at), "feed": "wow-bags", "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"bags:altoholic:{char}:{digest}",
                  "_msg": f"{char}: " + ", ".join(f"{len(inv[k])} items in {k}" for k in ("bags", "bank")
                                                  if inv[k] is not None) + " (Altoholic)",
                  **{k: v for k, v in body.items() if v is not None}})


def extract_played(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-character event (kind=played) per new /played snapshot of a
    character in the roster."""
    sent = set(state.setdefault("played", []))
    for p in altoholic_played(acct, set(chars)):
        sid = f"played:{p['char']}:{p['played_total_s']}"
        if sid in sent:
            continue
        sent.add(sid)
        state["played"].append(sid)
        out.emit({"_time": iso(p["at"]), "feed": "wow-character", "kind": "played", "char": p["char"],
                  "source_id": sid, "source": "altoholic",
                  "_msg": f"{p['char']}: {p['played_total_s'] // 3600}h {p['played_total_s'] % 3600 // 60}m "
                          f"played (Altoholic), level {p['level']}",
                  "played_total_s": p["played_total_s"], "played_level_s": p["played_level_s"],
                  "level": p["level"], "logged_out": p["logged_out"]})


def extract_altoholic(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One event per character and Altoholic module each time what that
    module saved for it changes: wow-altoholic kind spells, reps, stats and
    lockouts, and a wow-character snapshot (source altoholic) for the purse,
    XP and places. A module that isn't there, or holds nothing for the
    character, sends nothing. Only ALTO_KEYS' fields go."""
    seen = state.setdefault("altoholic", {})
    names = ds_names(acct)
    if not names:
        return
    modules = (("spells", altoholic_spells, "DataStore_Spells.lua"),
               ("reps", altoholic_reps, "DataStore_Reputations.lua"),
               ("stats", altoholic_stats, "DataStore_Stats.lua"),
               ("lockouts", altoholic_lockouts, "DataStore_Agenda.lua"),
               ("sheet", altoholic_sheet, "DataStore_Characters.lua"))
    for kind, read, file in modules:
        f_at, f_basis = observed(acct / "SavedVariables" / file)
        for char, d in sorted(read(acct, names).items()):
            if char not in chars:
                continue
            body = {k: v for k, v in d.items() if k != "at"}
            digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
            key = f"{kind}:{char}"
            if seen.get(key) == digest:
                continue
            seen[key] = digest
            # lastUpdate (or the newest lockout scan) is in the file's
            # content: exact, whatever the rebuild; else the file's time.
            at, basis = dated(d.get("at") or f_at, None if d.get("at") else f_basis)
            ev = {"_time": iso(at), "char": char, "source": "altoholic", "at_basis": basis,
                  "source_id": f"altoholic:{key}:{digest}"}
            if kind == "sheet":
                ev.update(feed="wow-character", _msg=f"{char}: level {d.get('level')}, "
                          f"{(d.get('money_copper') or 0) // 10000}g in {d.get('zone')} (Altoholic)")
            else:
                ev.update(feed="wow-altoholic", kind=kind, _msg=f"{char}: {ALTO_MSG[kind](d)} (Altoholic)")
            if kind == "spells":
                body.update(known=sum(1 for _, lv in d["spells"] if lv == 0),
                            future=sum(1 for _, lv in d["spells"] if lv > 0))
            elif kind in ("reps", "lockouts"):
                body["n"] = len(d["factions" if kind == "reps" else "lockouts"])
            ev.update({k: v for k, v in body.items() if k in ALTO_KEYS[kind]})
            out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in ALTO_KEYS[kind]})


ALTO_MSG = {
    "spells": lambda d: f"{sum(1 for _, lv in d['spells'] if lv == 0)} spells known, "
                        f"{sum(1 for _, lv in d['spells'] if lv > 0)} to learn",
    "reps": lambda d: f"{len(d['factions'])} reputations",
    "stats": lambda d: f"{d.get('health_max')} health, {d.get('honorable_kills')} honorable kills",
    "lockouts": lambda d: f"{len(d['lockouts'])} lockouts",
}


# ---------------------------------------------------------------------------
# Completed quests (optional): Questie and Altoholic's DataStore_Quests
# ---------------------------------------------------------------------------

# The Recorder only sees the quests handed in while it runs, so a quest done
# before Polestar was installed read as not done (owner, 2026-11-19: Bazil
# Thredd "blocked" by The Unsent Letter, handed in long before). The game
# keeps the whole set (C_QuestLog.GetAllCompletedQuestIDs); two addons the
# kit already lists save it at every login. Polestar saves nothing of it:
# its completed set lives in memory only (Quests/QuestDB.lua
# client.CompletedSet, Polestar v0.4.1). Syndicator and Auctionator save
# no quests either. wow_forever_coach.quests joins these sets
# with the Recorder's hand-ins and what the quest chains imply.
#
# Questie (12.11.0 as installed): QuestieQuest:Initialize and every quest
# log reset set Questie.db.char.complete = GetQuestsCompleted(), saved by
# AceDB in the account's Questie.lua as QuestieConfig.char[<key>].complete
# = {[questID] = true}. The key is "First Surname" on Forever (AceDB-3.0.lua
# :275, Questie's own copy), "Name - Realm" elsewhere. Exact, but only as
# fresh as the last login Questie ran.
#
# DataStore_Quests (2026.10.14; Forever loads DataStore_Quests.toc,
# "## Interface: 120105, 16001"): API/History.lua refreshes
# DataStore_Quests_History[id].Quests from C_QuestLog.GetAllCompletedQuestIDs
# 5 s after each login (option AutoUpdateHistory, on by default; wiped and
# rebuilt) and sets a bit at each hand-in. 64 quests per Lua number:
# Quests[ceil(q / 64)] bit q % 64 (bit 0 of slot k is quest 64k), set by
# adding 2^bit to a double (LibBit64), and the client writes the number
# with 16 significant digits. A double holds 53 bits, so in a slot whose
# high bits are set the low ones are rounded away, and the 16 digits blur
# them further: decoded naively, the owner's file (2026-11-19) gave 366
# quests for the 323 the game counted. Only the bits that no rounding can
# have touched are read (_ds_bits); the others are left unknown, never
# guessed. Size is the game's own count. With AutoUpdateHistory off the
# number is reloaded and rewritten at every login, its error grows without
# bound, and the file isn't read.


def questie_completed(acct: Path) -> dict[str, list[int]]:
    """char -> the quests Questie's last login with it found completed."""
    out: dict[str, list[int]] = {}
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "Questie.lua")), None) or {}
    for key, c in (((db.get("QuestieConfig") or {}).get("char")) or {}).items():
        done = c.get("complete") if isinstance(c, dict) else None
        if not isinstance(done, dict) or not done:
            continue
        ids = sorted(q for q, v in done.items() if isinstance(q, int) and q > 0 and v is True)
        if ids:
            out[char_of(str(key).split(" - ")[0])] = ids
    return out


def _ds_bits(v) -> tuple[set[int], set[int]]:
    """(the set bits of one DataStore_Quests_History number that no
    rounding can have changed, the bits it can't tell). The number read back differs
    from the exact bit field by the 16-digit print (half a unit in the
    16th digit), the read itself (half a ulp) and the additions that
    built it (half a ulp each, 64 at most); a bit is known when every
    integer within that distance agrees on it."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v < 0 or v >= 2.0 ** 64:
        return set(), set(range(64))
    x = int(v)
    err = 0
    if x >= 2 ** 53:
        ulp = 1 << (x.bit_length() - 53)
        err += ulp // 2 + 32 * ulp
    if x >= 10 ** 16:
        err += 5 * 10 ** (len(str(x)) - 17)
    err += 1 if err else 0
    lo, hi = max(0, x - err), x + err
    known = {b for b in range(64) if lo >> b == hi >> b}
    return {b for b in known if lo >> b & 1}, set(range(64)) - known


def datastore_completed(acct: Path) -> dict[str, dict]:
    """char -> {quest_ids, size, unknown, at} from DataStore_Quests_History:
    the quests its last refresh found completed, as far as the numbers can
    be trusted (_ds_bits), the game's own count, and when."""
    sv = acct / "SavedVariables"
    db = next(iter(read_sv_versions(sv / "DataStore_Quests.lua")), None) or {}
    opts = db.get("DataStore_Quests_Options")
    if isinstance(opts, dict) and opts.get("AutoUpdateHistory") is False:
        return {}
    names: dict[int, str] = {}
    for d in read_sv_versions(sv / "DataStore.lua"):
        ids = (d.get("DataStore_CharacterIDs") or {}).get("Set")
        for key, i in (ids.items() if isinstance(ids, dict) else ()):
            if isinstance(i, int):
                names.setdefault(i, str(key).rsplit(".", 1)[-1])
    for d in read_sv_versions(sv / "DataStore_Characters.lua"):
        for i, c in _by_id(d.get("DataStore_Characters_Info")).items():
            if isinstance(c, dict) and c.get("name"):
                names[i] = str(c["name"])
    out: dict[str, dict] = {}
    for i, h in _by_id(db.get("DataStore_Quests_History")).items():
        if not isinstance(h, dict) or not names.get(i):
            continue
        done, unknown = set(), 0
        for slot, v in _by_id(h.get("Quests")).items():
            bits, unk = _ds_bits(v)
            unknown += len(unk)
            done |= {64 * (slot - 1) + b if b else 64 * slot for b in bits}
        if done:
            out[char_of(names[i])] = {
                "quest_ids": sorted(done), "unknown": unknown,
                "size": h.get("Size") if isinstance(h.get("Size"), int) else None,
                "at": float(h["LastUpdate"]) if isinstance(h.get("LastUpdate"), (int, float)) else None}
    return out


def extract_quests(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-quests event (kind=completed) per character and source each
    time the set of quests that source says are completed changes."""
    seen = state.setdefault("quests", {})
    snaps: list[tuple[str, str, dict]] = []
    q_at, q_basis = observed(acct / "SavedVariables" / "Questie.lua")
    for char, ids in questie_completed(acct).items():
        snaps.append((char, "questie", {"quest_ids": ids, "at": q_at, "at_basis": q_basis}))
    d_at, d_basis = observed(acct / "SavedVariables" / "DataStore_Quests.lua")
    for char, d in datastore_completed(acct).items():
        # LastUpdate is in the file's content: exact, whatever the rebuild.
        snaps.append((char, "altoholic", {**d, "at": d["at"] or d_at, "at_basis": None if d["at"] else d_basis}))
    for char, source, d in snaps:
        if char not in chars:
            continue
        ids = d["quest_ids"]
        digest = hashlib.sha1(json.dumps(ids).encode()).hexdigest()[:12]
        key = f"{char}:{source}"
        if seen.get(key) == digest:
            continue
        seen[key] = digest
        extra = {k: d[k] for k in ("size", "unknown") if d.get(k) is not None}
        at, basis = dated(d["at"] or None, d.get("at_basis"))
        out.emit({"_time": iso(at), "feed": "wow-quests", "kind": "completed", "char": char,
                  "source": source, "source_id": f"quests:{key}:{digest}",
                  "_msg": f"{char}: {len(ids)} quests completed ({source})", "quest_ids": ids, "n": len(ids),
                  "at_basis": basis, **extra})


# Altoholic's DataStore_Talents (bundled in Altoholic_Forever, Thaoky,
# version 2026.10.14 as installed), read from its source:
# - Forever (interface 16001) loads DataStore_Talents.toc ("## Interface:
#   120105, 16001"), whose files are Enum, DataStore_Talents.lua and
#   API/Specialization, Covenant, StatPriorities, Glyphs: not
#   API/TalentTrees.lua (only the Vanilla and TBC tocs list it).
#   AddonFactory/Core/Tools.lua:146-148 sets isForever for 16000-19999.
# - DataStore_Talents.lua:355-415 registers no scan at all on any client
#   (its ScanTalents_* functions and their events are commented out), so
#   DataStore_Talents_Characters holds no trees or ranks; on Forever it
#   only gets Glyphs (API/Glyphs.lua).
# - API/Specialization.lua:4 keeps the file on Forever; :194-202 scans at
#   PLAYER_ENTERING_WORLD, PLAYER_ALIVE and CHARACTER_POINTS_CHANGED;
#   :30-42 stores DataStore_Talents_Specializations[character id] = spec
#   index (bits 0-2) + role id << 3 + name id << 5, the names and roles in
#   DataStore_Talents_SpecializationInfos.Names/Roles = {List, Set, Count}
#   (decoded as :83-88 does). The id is DataStore_CharacterIDs.Set[key]
#   (characterIdTables; DataStore.lua:71-75 assigns the id), as for Characters_Info.
# On Forever 1.60.1 the spec it reads is the class itself ("Priest",
# "Hunter" in the account's own file, 2026-11-18): C_SpecializationInfo
# knows one spec named after the class with no points. So Altoholic gives
# no talents and no real spec here, and the shipper doesn't read
# DataStore_Talents: the card's talents come from Battle.net (the exporter).


# ---------------------------------------------------------------------------
# WoWSims Exporter (optional): talents, account SavedVariables
# ---------------------------------------------------------------------------

# Read from wowsims/exporter's source (MIT, 2026-11-14) and the shape of a
# real file (v3.2.11, Forever, 2026-11-20):
# - WowSimsExporter.lua: "## SavedVariables: WSEDB", an AceDB: WSEDB =
#   {global, profileKeys, profiles = {<profile> = {savedCharacters = {[i] =
#   entry}}}}. `global` holds other players' data (inspectHistory, groupSync):
#   never read, only profiles.*.savedCharacters.
# - SavedDataManager.lua SaveCharacterData: one entry per character, the
#   latest save only ({name = UnitName-GetRealmName, data = JSON string,
#   timestamp, dateString}); auto-save is on by default, 1 s after a talent
#   change, at every level on Forever (Flavors/Forever/Flavor.lua).
# - ExportStructures/Character.lua: data = {class, level, spec, talents,
#   version, ...}; newer versions add name ("Firstname Surname") and realm.
#   talents is the sim's string, one digit per talent, "-" between trees
#   (Flavors/Forever/Talents.lua; the server reads it, wow_forever_coach.wowsims).
# The file holds no history: each change is one wow-talents event.
WSE_TALENTS = re.compile(r"^[0-9]{0,40}(-[0-9]{0,40}){0,2}$")


def wowsims_saves(acct: Path) -> list[dict]:
    """Every saved build in the account's WowSimsExporter.lua (and its .bak):
    [{entry_name, name, timestamp, talents, level, class, spec, version}],
    from profiles.*.savedCharacters only."""
    return [x for db in read_sv_versions(acct / "SavedVariables" / "WowSimsExporter.lua") for x in wse_saves_of(db)]


def wse_saves_of(db: dict) -> list[dict]:
    """One version of the file: its profiles.*.savedCharacters, read."""
    out = []
    profiles = (db.get("WSEDB") or {}).get("profiles") if isinstance(db.get("WSEDB"), dict) else None
    for prof in (profiles.values() if isinstance(profiles, dict) else []):
        saved = prof.get("savedCharacters") if isinstance(prof, dict) else None
        for e in (saved.values() if isinstance(saved, dict) else saved or []):
            if not isinstance(e, dict) or not isinstance(e.get("data"), str):
                continue
            try:
                d = json.loads(e["data"])
            except ValueError:
                continue
            if not isinstance(d, dict) or not isinstance(d.get("talents"), str) \
                    or not WSE_TALENTS.match(d["talents"]) or not isinstance(e.get("timestamp"), (int, float)):
                continue
            out.append({"entry_name": e.get("name") if isinstance(e.get("name"), str) else None,
                        "name": d.get("name") if isinstance(d.get("name"), str) else None,
                        "timestamp": float(e["timestamp"]), "talents": d["talents"],
                        "level": d.get("level") if isinstance(d.get("level"), int) else None,
                        "class": d.get("class") if isinstance(d.get("class"), str) else None,
                        "spec": d.get("spec") if isinstance(d.get("spec"), str) else None,
                        "version": d.get("version") if isinstance(d.get("version"), str) else None})
    return out


def wowsims_counts(acct: Path, chars: dict[str, dict]) -> dict[str, int]:
    """--talents-check: what the shipper would do with the account's file, as
    counts only (no name, no build): entries in profiles.*.savedCharacters,
    the ones it can read, the ones it matches to one character."""
    db = next(iter(read_sv_versions(acct / "SavedVariables" / "WowSimsExporter.lua")), None) or {}
    w = db.get("WSEDB") if isinstance(db.get("WSEDB"), dict) else {}
    profiles = w.get("profiles") if isinstance(w.get("profiles"), dict) else {}
    entries = sum(len(p["savedCharacters"]) for p in profiles.values()
                  if isinstance(p, dict) and isinstance(p.get("savedCharacters"), (dict, list)))
    newest = wse_saves_of(db)  # the file only, not the client's .bak copy
    matched = sum(wowsims_char(s, chars) is not None for s in newest)
    return {"file": int(bool(db)), "profiles": len(profiles), "entries": entries, "readable": len(newest),
            "with a full name": sum(bool(s["name"]) for s in newest), "matched": matched,
            "not matched": len(newest) - matched, "characters on this account": len(chars)}


def wowsims_char(save: dict, chars: dict[str, dict]) -> str | None:
    """The roster character a save is: its "Firstname Surname" when the addon
    wrote one, else the entry's "Firstname-Realm" when exactly one character
    of the account has that first name and class. None otherwise (never a
    guess)."""
    if save["name"]:
        c = char_of(save["name"])
        return c if c in chars else None
    first = (save["entry_name"] or "").split("-")[0].strip()
    if not first:
        return None
    hits = [c for c, v in chars.items() if c.split("-")[0] == first
            and (not save["class"] or not v.get("class") or str(v["class"]).lower() == save["class"])]
    return hits[0] if len(hits) == 1 else None


def extract_talents(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """A wow-talents event each time a character's saved build (talents and
    level) changes: an unchanged file sends nothing."""
    sent = state.setdefault("talents", {})
    unmatched = 0
    for sv in sorted(wowsims_saves(acct), key=lambda s: s["timestamp"]):
        char = wowsims_char(sv, chars)
        if char is None:
            unmatched += 1
            continue
        digest = hashlib.sha1(json.dumps([sv["talents"], sv["level"]]).encode()).hexdigest()[:12]
        last = sent.get(char) or {"d": None, "t": 0}
        # Never back in time: the client's .bak (the save before the current
        # one) is read every run, sent once at most.
        if sv["timestamp"] <= last["t"]:
            continue
        sent[char] = {"d": digest, "t": sv["timestamp"]}
        if last["d"] == digest:  # saved again, same build (a gear change)
            continue
        out.emit({"_time": iso(sv["timestamp"]), "feed": "wow-talents", "char": char, "source": "wowsims",
                  "source_id": f"talents:{char}:{digest}:{int(sv['timestamp'])}",
                  "_msg": f"{char}: talents {sv['talents'] or '(none)'}"
                          + (f" at level {sv['level']}" if sv["level"] else "") + " (WowSims)",
                  "talents": sv["talents"] or "0", "level": sv["level"], "class": sv["class"], "spec": sv["spec"],
                  "addon_version": sv["version"]})
    if unmatched:
        log(f"talents: {unmatched} WowSims saves matched no character of this account")


# ForeverDB (ForeverDB.net's addon, 0.38.0+): its armory snapshot,
# ForeverDB_DB.armory[<character GUID>] in the account's ForeverDB.lua,
# taken at login, level up and logout, with `name`, `surname`, `time` and a
# `pvp` part (Armory.lua pvpPart): `rank` (UnitPVPRank as 0-14, when the
# client has it), `renown` (currency 3473 "Renown - PvP Rank", 0-14: the
# Forever client's rank track; the client of 2026-11 has no UnitPVPRank, so
# this is the rank there), `highest`, `hk`, `honorPoints`. Only those are
# read: never the snapshot's guild roster, gear or anything else, and never
# `dk` (-64 with no kill in the Forever client: not a count). `hk` goes as
# `foreverdb_hk`, never `honorable_kills` (Altoholic's lifetime count): on
# one real archive it read 0 at a logout where Altoholic's read 2, and went
# 0, 0, 0, 1, 0, 2, 0, 2, 0 over 9 rows (A12a). Those zeros are partial
# snapshots (_fdb_partial): from one, no kill count is sent.
FDB_KEYS = frozenset({"source", "at_basis", "pvp_rank", "rank_from", "renown", "highest_rank", "foreverdb_hk",
                      "honor_points", "partial", "merchant_favor",
                      # kind obs and kind quest_pos (extract_foreverdb_own)
                      "obs_from", "obs_to", "obs_box", "obs_numbered", "obs_read", "obs_since", "obs_kills", "obs_looted", "obs_drops",
                      "quest_id", "spots",
                      # kind quest_kill_pace (extract_quest_kill_pace)
                      "level", "ks_bands",
                      # kind trainer_prices (extract_trainer_prices)
                      "price_class", "prices",
                      # kinds talents, gear, talents_format, gear_format (extract_foreverdb_armory)
                      "talents", "layout", "class", "items", "addon_version", "fdb_v", "why"})


# What GetPVPLifetimeStats gave, and the mark of a snapshot that could not read it.
FDB_LIFETIME = ("highest_rank", "foreverdb_hk", "partial")


def _rank_num(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 14 else None


def _count(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _fdb_partial(snap: dict) -> str | None:
    """Why an armory snapshot is partial ("logout"), None for a whole one.
    The addon takes a snapshot inside PLAYER_LOGOUT (Armory.lua), when the
    game has often dropped part of the player's data already. The mark is
    the Legacy trees being gone: `legacy` holds its track and challenges
    but neither `points` nor `perks`. On one real archive that is 22 of 34
    logout snapshots, and in exactly those GetPVPLifetimeStats answered 0
    kills with a stray `dk` (-119 to 125) where the 12 whole ones read 0, 1,
    2 as Altoholic did; in 8 of the 22 the level read one below the
    Recorder's. The worn items and the talents were right in all 34. A
    snapshot with no `legacy` part can't be judged and counts as whole."""
    leg = snap.get("legacy")
    if snap.get("reason") == "logout" and isinstance(leg, dict) and leg and "points" not in leg and "perks" not in leg:
        return "logout"
    return None


def foreverdb_pvp(acct: Path) -> dict[str, dict]:
    """char -> {pvp_rank, rank_from, renown, highest_rank, foreverdb_hk,
    honor_points, partial, at} from ForeverDB's armory snapshots (the file,
    else the client's .bak). pvp_rank: the game's rank (`rank`), else the
    Forever rank track (`renown`); a snapshot with neither is skipped. From
    a partial snapshot (_fdb_partial) the lifetime stats (`hk`, `highest`)
    are left out, unknown rather than 0, and `partial` says why."""
    db = next((d for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")
               if isinstance((d.get("ForeverDB_DB") or {}).get("armory"), dict)), None)
    out: dict[str, dict] = {}
    for snap in (db["ForeverDB_DB"]["armory"] if db else {}).values():
        if not isinstance(snap, dict) or not isinstance(snap.get("pvp"), dict) or not isinstance(snap.get("name"), str):
            continue
        p = snap["pvp"]
        rank, renown = _rank_num(p.get("rank")), _rank_num(p.get("renown"))
        if rank is None and renown is None:
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        at = snap.get("time") if isinstance(snap.get("time"), (int, float)) else None
        if char in out and (out[char]["at"] or 0) >= (at or 0):
            continue
        partial = _fdb_partial(snap)
        d = {"pvp_rank": rank if rank is not None else renown, "rank_from": "rank" if rank is not None else "renown",
             "renown": renown, "highest_rank": None if partial else _rank_num(p.get("highest")),
             "foreverdb_hk": None if partial else _count(p.get("hk")),
             "honor_points": _count(p.get("honorPoints")), "partial": partial}
        out[char] = {**{k: v for k, v in d.items() if v is not None}, "at": at}
    return out


# The same rank from the addons friends already run (owner, 2026-11-24:
# ForeverDB stays optional). Currency 3473 "Renown - PvP Rank" is the only
# currency read, by id; nothing else of either table leaves the shipper.
# - Syndicator (build 293, Tracking/CurrencyCache.lua:93-161): on Forever
#   (Constants.lua:18 IsForever) ScanAllCurrencies walks the currency list and
#   saves SYNDICATOR_DATA.Characters[<char>].currencies[<currency id>] =
#   quantity for every `discovered` entry with a link (:113-117), a held 0
#   included; an undiscovered currency is absent. The table is replaced at
#   each scan (:159), at login and on CURRENCY_DISPLAY_UPDATE. No time is
#   saved: the character's own folder (its last login or logout) dates it.
# - DataStore_Currencies (Altoholic, 2026.10.14): Forever is "mainline"
#   (AddonFactory Core/Tools.lua:146-148), so ScanCurrencies_Retail
#   (DataStore_Currencies.lua:173-202) runs at login, PLAYER_ALIVE and on
#   CURRENCY_DISPLAY_UPDATE: it wipes Totals (:178), then for every list
#   entry with a link stores DataStore_Currencies_Characters[<character
#   id>].Totals[<currency id>] = quantity + earned this week << 20 (:116-128,
#   :192-195), a 0 included, and sets lastUpdate (:201). Its `Currencies`
#   list keys entries by localized name only: not read.
# The client lists only currencies the character has met, so a missing 3473
# means "not recorded", never rank 0.
PVP_CURRENCY = 3473
PVP_SOURCES = {"foreverdb": "ForeverDB", "altoholic": "Altoholic", "syndicator": "Syndicator"}


def _currency(table, cid: int):
    return table.get(cid, table.get(str(cid))) if isinstance(table, dict) else None


def syndicator_renown(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {renown, at, at_basis} from Syndicator's currencies (only
    currency 3473). at: the character folder's newest file when it is older
    than Syndicator.lua, else the file's own time."""
    f_at, f_basis = observed(acct / "SavedVariables" / "Syndicator.lua")
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    out: dict[str, dict] = {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        v = _rank_num(_currency(c.get("currencies"), PVP_CURRENCY))
        if v is None:
            continue
        char = char_of(str(det["character"]))
        seen = (chars.get(char) or {}).get("seen") or None
        at, basis = (seen, None) if seen and (f_at is None or seen <= f_at) else (f_at, f_basis)
        out[char] = {"renown": v, "at": at, "at_basis": basis}
    return out


def altoholic_renown(acct: Path) -> dict[str, dict]:
    """char -> {renown, at, at_basis} from DataStore_Currencies' Totals (only
    currency 3473; its quantity is bits 0-19). at: the row's lastUpdate."""
    f_at, f_basis = observed(acct / "SavedVariables" / "DataStore_Currencies.lua")
    out: dict[str, dict] = {}
    for char, row in _ds_rows(acct, "DataStore_Currencies.lua", "DataStore_Currencies_Characters",
                              ds_names(acct)).items():
        packed = _currency(row.get("Totals"), PVP_CURRENCY)
        if not isinstance(packed, int) or isinstance(packed, bool) or packed < 0:
            continue
        v = _rank_num(packed & 0xFFFFF)
        if v is None:
            continue
        at = _ds_time(row)
        out[char] = {"renown": v, "at": at or f_at, "at_basis": None if at else f_basis}
    return out


def pvp_ranks(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {pvp_rank, rank_from, renown, highest_rank, foreverdb_hk,
    honor_points, partial, source, at, at_basis}: the newest of ForeverDB's
    armory snapshot, Altoholic's and Syndicator's currency 3473 (a tie goes
    to the one with an exact time: ForeverDB, Altoholic, Syndicator).
    ForeverDB's own counts (highest rank, kills, honor, and `partial` when
    its snapshot was one) ride along whichever wins."""
    f_at, f_basis = observed(acct / "SavedVariables" / "ForeverDB.lua")
    fdb = foreverdb_pvp(acct)
    cands: dict[str, list] = {}
    for char, d in fdb.items():
        cands.setdefault(char, []).append((d.get("at") or f_at or 0, 2, "foreverdb",
                                           {**d, "at": d.get("at") or f_at}, None if d.get("at") else f_basis))
    for prio, source, found in ((1, "altoholic", altoholic_renown(acct)),
                                (0, "syndicator", syndicator_renown(acct, chars))):
        for char, d in found.items():
            cands.setdefault(char, []).append((d["at"] or 0, prio, source,
                                               {"pvp_rank": d["renown"], "rank_from": "renown",
                                                "renown": d["renown"], "at": d["at"]}, d["at_basis"]))
    out: dict[str, dict] = {}
    for char, cs in cands.items():
        _, _, source, d, basis = max(cs, key=lambda c: (c[0], c[1]))
        extra = {k: v for k, v in (fdb.get(char) or {}).items()
                 if k in ("highest_rank", "foreverdb_hk", "honor_points", "partial")}
        out[char] = {**d, **extra, "source": source, "at_basis": basis}
    return out


# Currency 3402 "Merchant's Favor" (the Azeroth Commerce Authority's and Durotar Supply and Logistics' pattern
# price), read the same way as 3473 from the same two tables and nothing else: Syndicator's currencies[3402] and
# DataStore_Currencies' Totals[3402] (quantity in bits 0-19). A missing 3402 is "not recorded", never 0.
FAVOR_CURRENCY = 3402


def favor_held(acct: Path, chars: dict[str, dict]) -> dict[str, dict]:
    """char -> {merchant_favor, at, at_basis, source}: the newest of Altoholic's and Syndicator's currency 3402
    (a tie goes to Altoholic, whose row has its own time)."""
    cands: dict[str, list] = {}
    f_at, f_basis = observed(acct / "SavedVariables" / "DataStore_Currencies.lua")
    for char, row in _ds_rows(acct, "DataStore_Currencies.lua", "DataStore_Currencies_Characters",
                              ds_names(acct)).items():
        packed = _currency(row.get("Totals"), FAVOR_CURRENCY)
        if isinstance(packed, int) and not isinstance(packed, bool) and packed >= 0:
            at = _ds_time(row)
            cands.setdefault(char, []).append((at or f_at or 0, 1, "altoholic", packed & 0xFFFFF, at or f_at,
                                               None if at else f_basis))
    s_at, s_basis = observed(acct / "SavedVariables" / "Syndicator.lua")
    synd = next(iter(read_sv_versions(acct / "SavedVariables" / "Syndicator.lua")), None) or {}
    for c in (((synd.get("SYNDICATOR_DATA") or {}).get("Characters")) or {}).values():
        det = (c or {}).get("details") if isinstance(c, dict) else None
        if not isinstance(det, dict) or not det.get("character"):
            continue
        v = _currency(c.get("currencies"), FAVOR_CURRENCY)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            continue
        char = char_of(str(det["character"]))
        seen = (chars.get(char) or {}).get("seen") or None
        at, basis = (seen, None) if seen and (s_at is None or seen <= s_at) else (s_at, s_basis)
        cands.setdefault(char, []).append((at or 0, 0, "syndicator", v, at, basis))
    out: dict[str, dict] = {}
    for char, cs in cands.items():
        _, _, source, v, at, basis = max(cs, key=lambda c: (c[0], c[1]))
        out[char] = {"merchant_favor": v, "at": at, "at_basis": basis, "source": source}
    return out


def extract_favor(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind favor) per character each time its Merchant's Favor changes (favor_held)."""
    seen = state.setdefault("foreverdb", {})
    for char, d in sorted(favor_held(acct, chars).items()):
        if char not in chars:
            continue
        key = f"favor:{char}"
        if seen.get(key) == d["merchant_favor"]:
            continue
        seen[key] = d["merchant_favor"]
        at, basis = dated(d.get("at"), d.get("at_basis"))
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "favor", "char": char, "source": d["source"],
              "at_basis": basis, "source_id": f"{d['source']}:{key}:{d['merchant_favor']}:{iso(at)}",
              "_msg": f"{char}: {d['merchant_favor']} Merchant's Favor ({PVP_SOURCES[d['source']]})",
              "merchant_favor": d["merchant_favor"]}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


def extract_foreverdb(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind pvp) per character each time its PvP
    rank changes, from whichever of ForeverDB, Altoholic and Syndicator saved
    it last (pvp_ranks). The feed keeps ForeverDB's name, the first source;
    `source` says which addon. Only the roster; only FDB_KEYS."""
    seen = state.setdefault("foreverdb", {})
    for char, d in sorted(pvp_ranks(acct, chars).items()):
        if char not in chars:
            continue
        body = {k: v for k, v in d.items() if k not in ("at", "at_basis", "source")}
        # The rank, not who said it: the same rank from another addon is no news.
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        key = f"pvp:{char}"
        # What a partial snapshot can know: the rank and the honor. It is
        # news only when those moved, never for going quiet on the kills, so
        # a whole and a partial logout in turn send nothing.
        known = hashlib.sha1(json.dumps({k: v for k, v in body.items() if k not in FDB_LIFETIME}, sort_keys=True)
                             .encode()).hexdigest()[:12]
        if seen.get(key) == digest or (body.get("partial") and seen.get(f"pvp_known:{char}") == known):
            seen[f"pvp_known:{char}"] = known  # (a state file from before this had none)
            continue
        seen[key], seen[f"pvp_known:{char}"] = digest, known
        at, basis = dated(d.get("at"), d.get("at_basis"))
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "pvp", "char": char, "source": d["source"],
              "at_basis": basis, "source_id": f"{d['source']}:{key}:{digest}",
              "_msg": f"{char}: PvP rank {body['pvp_rank']} ({body['rank_from']}, {PVP_SOURCES[d['source']]})",
              **body}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


# ForeverDB's quest-kill pace (owner, 2026-11-28): how long a "kill N" quest
# objective takes, for planning quest time. Not kill speed: a sample holds the
# search for the next mob, respawns, taps and drinking (kill speed is the
# combat log's fights, wow-fight). Shippers of 0.13.5 sent it as kind
# kill_speed; the server reads both. Read from the addon's
# PlannerCalib.lua (0.77): ForeverDB_DB.planCalib[<character GUID>].bands
# ["<floor(level / 5)>"] holds, per band of five levels (7 = 35-39, 8 = 40-44),
# the last 9 samples (C.KEEP), oldest first, of each estimate; a sample is added
# only to the band of the level the character is at, so a band stops changing
# when he leaves it (band 7 vs band 8 is a before/after comparison):
#   kill    seconds per kill on a "kill N" objective (the time between two
#           progress ticks, still in the same area), clamped to 3-120
#   item    seconds per kill while farming a drop (seconds per item x drop chance)
#   object  seconds per object used or picked up
# Not read: run (yards a second, not a kill), ride, detour, other, the
# hearth spot, the pooled legacy lists, and obsChar's `pace` samples (the same
# samples again, per level) beyond its `lv`, the level the latest sample was
# made at. The character comes from the armory snapshot under the same GUID
# (name, surname; its level is the fallback); the GUID itself never leaves.
KS_FIELDS = ("kill", "item", "object")


def _samples(v) -> list:
    return [x for x in _lua_list(v) if isinstance(x, int | float) and not isinstance(x, bool) and 0 < x <= 120]


def extract_quest_kill_pace(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind quest_kill_pace) per character each time its
    planCalib samples or level change: `level`, `ks_bands` [[band, kill, item,
    object]] (the samples, oldest first). Dated by the file's own time, so the
    archive's versions replay as the series they were (backfill). Only the
    roster; only the samples above."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("planCalib"), dict)), None)
    if not db:
        return
    at, basis = dated(*observed(acct / "SavedVariables" / "ForeverDB.lua"))
    seen = state.setdefault("foreverdb_ks", {})
    armory = db.get("armory") if isinstance(db.get("armory"), dict) else {}
    obs_char = db.get("obsChar") if isinstance(db.get("obsChar"), dict) else {}
    for guid, calib in sorted(db["planCalib"].items(), key=lambda kv: str(kv[0])):
        snap = armory.get(guid)
        if not isinstance(calib, dict) or not isinstance(snap, dict) or not isinstance(snap.get("name"), str):
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        if char not in chars or not isinstance(calib.get("bands"), dict):
            continue
        bands = []
        for band, d in sorted(calib["bands"].items(), key=lambda kv: str(kv[0])):
            if not (isinstance(band, str) and band.isdigit() and len(band) <= 2 and isinstance(d, dict)):
                continue
            row = [_samples(d.get(k)) for k in KS_FIELDS]
            if any(row):
                bands.append([band, *row])
        if not bands:
            continue
        mine = obs_char.get(guid)
        pace = mine.get("pace") if isinstance(mine, dict) else None
        level = next((v for v in ((pace or {}).get("lv") if isinstance(pace, dict) else None, snap.get("level"))
                      if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 100), None)
        body = {"ks_bands": bands, **({"level": level} if level else {})}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        out.emit({"_time": iso(at), "feed": "wow-foreverdb", "kind": "quest_kill_pace", "char": char,
                  "at_basis": basis, "source_id": f"quest_kill_pace:{char}:{digest}", **body,
                  "_msg": f"{char}: quest-kill pace, {len(bands)} bands" + (f" at level {level}" if level else "")})


# TrainerMap.lua (0.55): ForeverDB_DB.trainerPrices.class[<CLASS>][<spell ID>]
# is the copper a class trainer's window asked for that spell, saved each time
# the window opens or updates, for every rank it lists (the ones the character
# can't train yet too). It is the game's own price as shown to the character
# who opened the window, its reputation discount included; the table is one
# per account and class, so two characters of a class share it. A hidden or
# zero cost is unknown, never free. Not read: `prof` (keyed by name and the
# window's status, no rank on this client), `learn` (profession totals by
# character), and the older `trainers` table (name and status, no spell id).
TRAINER_PRICES_MAX = 600  # spells of one class; the largest list has under 250


def extract_trainer_prices(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind trainer_prices) per roster character
    each time its class's price table changes: `price_class`, `prices`
    [[spell id, copper]]. Dated by the file's own time. Only the roster, only
    this account's own table, only spell ids and copper."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("trainerPrices"), dict)), None)
    by_class = (db or {}).get("trainerPrices", {}).get("class")
    if not isinstance(by_class, dict):
        return
    at, basis = dated(*observed(acct / "SavedVariables" / "ForeverDB.lua"))
    seen = state.setdefault("foreverdb_trainer_prices", {})
    for char, c in sorted(chars.items()):
        cls = str(c.get("class") or "").upper()
        table = by_class.get(cls)
        if not cls or not isinstance(table, dict):
            continue
        prices = sorted([int(k), v] for k, v in table.items()
                        if str(k).isdigit() and isinstance(v, int) and not isinstance(v, bool)
                        and 0 < int(k) < 10_000_000 and 0 < v < 100_000_000)[:TRAINER_PRICES_MAX]
        if not prices:
            continue
        body = {"price_class": cls, "prices": prices}
        digest = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
        if seen.get(char) == digest:
            continue
        seen[char] = digest
        ev = {"_time": iso(at), "feed": "wow-foreverdb", "kind": "trainer_prices", "char": char, "at_basis": basis,
              "source_id": f"trainer_prices:{char}:{digest}", **body,
              "_msg": f"{char}: {len(prices)} class trainer prices seen"}
        out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


# ForeverDB's own records of what this player killed, looted and walked
# (owner, 2026-11-28): ForeverDB_DB.obs, the outbox of Observations.lua
# (contract v1): {id = <12 random characters, made once per account file>,
# seq = <last batch's number, only grows>, out = {[seq] = "<rec>^<rec>^..."},
# cap = 400 (the oldest batch goes past it)}. Records read, each confirmed in
# the addon's Observations.lua header (0.58+); every batch holds the counts
# since the last flush ("noted ... and forgotten": O.collect), so batches add up:
#   K:<creature>:<kills>        kills that gave the whole XP line, solo only
#   k:<creature>:<corpses>      corpses of it the player looted
#   d:<creature>:<item>:<n>     what dropped from those corpses (item count)
# Nothing else of the outbox is read (the quest, item-source, vendor, node,
# census and chat-adjacent records stay out; Relay.lua's `relay`, what other
# players' installs passed on, is another table and is never read). A batch
# goes once: state["foreverdb_obs"][<outbox id>] is the highest seq sent.
# ForeverDB_DB.quests[<quest>] gives the quest's spots: `gs` {i, m, x, y} where
# the game's own quest map drew the quest (i: the first unfinished objective,
# 0 when all were done) and `obs` {i, k, m, x, y, ...} where an objective
# advanced (QuestCapture.lua, QuestData.lua recordObjective); x and y are
# percent of the map with one decimal, m the uiMap id. Sent only when the
# quest's spots changed (state["foreverdb_qpos"][<quest>] = a short digest).
OBS_CHUNK = 400  # entries in one obs event
QPOS_PER_RUN = 300  # quest_pos events in one run; the rest waits for the next
OBS_MAX_ID = 2_000_000_000


def _fdb_int(v) -> int | None:
    return int(v) if isinstance(v, str) and v.isdigit() and len(v) <= 10 and int(v) <= OBS_MAX_ID else None


def decode_obs(batch: str) -> tuple[dict, dict, dict]:
    """(K kills, k looted corpses, d drops) of one outbox batch: {creature: n},
    {creature: n}, {(creature, item): n}. A record that isn't one of the three,
    or isn't whole numbers, is skipped."""
    kills: dict[int, int] = {}
    looted: dict[int, int] = {}
    drops: dict[tuple[int, int], int] = {}
    for rec in batch.split("^"):
        f = rec.split(":")
        if f[0] in ("K", "k") and len(f) == 3:
            npc, n = _fdb_int(f[1]), _fdb_int(f[2])
            if npc is not None and n:
                into = kills if f[0] == "K" else looted
                into[npc] = into.get(npc, 0) + n
        elif f[0] == "d" and len(f) == 4:
            npc, item, n = _fdb_int(f[1]), _fdb_int(f[2]), _fdb_int(f[3])
            if npc is not None and item is not None and n:
                drops[npc, item] = drops.get((npc, item), 0) + n
    return kills, looted, drops


def _spots(e: dict) -> list[list]:
    """[source, objective, map, x, y] for each spot of a quest record: source
    `g` the game's quest map, `o` where an objective advanced."""
    out = []
    for src, key in (("g", "gs"), ("o", "obs")):
        for s in _lua_list(e.get(key)):
            if not isinstance(s, dict):
                continue
            i, m, x, y = s.get("i"), s.get("m"), s.get("x"), s.get("y")
            if (isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= 10
                    and isinstance(m, int) and not isinstance(m, bool) and 0 <= m <= 100000
                    and all(isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 100 for v in (x, y))):
                out.append([src, i, m, round(float(x), 1), round(float(y), 1)])
    return out


# ForeverDB's talents and worn gear (owner, 2026-11-29: "Foreverdb in the
# shipper okay if optional"), for the player's own characters only:
# - ForeverDB_DB.talents[<GUID>] = {seen, class, level, build}: the addon's
#   talent capture (talentCapture), rewritten at each capture, so `seen` is
#   the newest time it read that build. `build` is "<layout>.<tree>-<tree>-
#   <tree>", one digit per talent in the client's order, the same digits as
#   WoWSims Exporter's string (checked on 32 saves of one account: the same
#   talents and ranks as the armory's nodes in every one).
# - ForeverDB_DB.armory[<GUID>]: the snapshot taken at login, level-up and
#   logout. Read: name and surname (whose character), time, level, its
#   talents' trees (points per tree) and nodes ([node, entry, rank, max]) to
#   check the build against, and gear {<inventory slot>: {link, ilvl}, or
#   false for an empty slot}: of a link, the item and enchant ids only.
# Nothing else of either record (guildRoster, guild, realm, pets, mounts,
# reps, stats...) and no other table (peerRoutes, relay, botDays, botCounts,
# knowers, the outbox's c, R, b) is read here. The file is only read: the
# addon's folder and the uploader's ack file are never written.
# The format moves under a fixed version (65 to 77 tables in five days, the
# record's `v` 1 throughout): each part is read only when its shape is the
# one below, never by its version number. A part whose shape differs sends
# nothing for itself and one <part>_format event (source "unread"); the
# first read after it sends one with source "ok". Coverage says which.
FDB_PARTS = ("talents", "gear")
FDB_BUILD = re.compile(r"^([0-9a-z]{1,16})\.([0-9]*(?:-[0-9]*){0,2})$")
FDB_LINK = re.compile(r"\|Hitem:(\d+):(\d*):")


def _int_in(v, lo: int, hi: int) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def _fdb_talents(cap, snap: dict) -> tuple[dict | None, str | None]:
    """(the talents part, None) from a talent capture, checked against the
    armory snapshot's nodes and trees when the snapshot holds the same
    build; (None, why) when the shape is not this reader's; (None, None)
    when there is nothing to read."""
    if cap is None:
        return None, None
    if not isinstance(cap, dict):
        return None, "capture"
    m = FDB_BUILD.match(cap.get("build")) if isinstance(cap.get("build"), str) else None
    seen = cap.get("seen")
    level = _int_in(cap.get("level"), 1, 100)
    cls = cap.get("class") if isinstance(cap.get("class"), str) and cap["class"].isalpha() else None
    if not m or not isinstance(seen, (int, float)) or isinstance(seen, bool) or seen < 1e9 or not level or not cls:
        return None, "capture"
    segs = m.group(2).split("-")
    per_tree = [sum(int(c) for c in seg) for seg in segs]
    tal = snap.get("talents")
    if isinstance(tal, dict) and tal.get("code") == cap["build"]:
        nodes = _lua_list(tal.get("nodes"))
        rows = [_lua_list(n) for n in nodes]
        if not nodes or any(len(r) != 4 or any(_int_in(x, 0, 10**7) is None for x in r) or r[2] > r[3] for r in rows):
            return None, "nodes"
        if sum(r[2] for r in rows) != sum(per_tree):
            return None, "nodes"
        tree = next(iter(_lua_list(tal.get("trees"))), None)
        groups = _lua_list(tree.get("groups")) if isinstance(tree, dict) else []
        spent = [_int_in(g.get("spent", 0), 0, 100) if isinstance(g, dict) else None for g in groups]
        if not groups or None in spent or len(segs) > len(groups) \
                or per_tree + [0] * (len(groups) - len(segs)) != spent:
            return None, "trees"
    return {"talents": m.group(2), "layout": m.group(1), "class": cls.upper(), "level": level, "at": float(seen)}, None


def _fdb_gear(snap: dict) -> tuple[dict | None, str | None]:
    """(the worn items part, None) from the armory snapshot: [[slot, item,
    enchant, ilvl, link details]]; (None, why) when the shape is not this reader's. A
    partial snapshot (_fdb_partial) gives its items, right on every real
    one checked, but no level: `partial` says why."""
    gear, at = snap.get("gear"), snap.get("time")
    if gear is None:
        return None, None
    if not isinstance(gear, dict) or not isinstance(at, (int, float)) or isinstance(at, bool) or at < 1e9:
        return None, "gear"
    items = []
    for slot, it in sorted(gear.items(), key=lambda kv: str(kv[0])):
        if it in (False, None) and _int_in(slot, 1, 19) is not None:
            continue  # the addon's mark for an empty slot
        m = FDB_LINK.search(it.get("link")) if isinstance(it, dict) and isinstance(it.get("link"), str) else None
        if _int_in(slot, 1, 19) is None or not m or (it.get("ilvl") is not None and _int_in(it["ilvl"], 0, 1000) is None):
            return None, "gear"
        link = it["link"]
        details = link_bonuses(link)
        if nm := _LINK_NAME.search(link):
            details["name"] = nm.group(1)
        items.append([slot, int(m.group(1)), int(m.group(2)) if m.group(2) else None, it.get("ilvl"), details])
    if not items:
        return None, None
    items.sort()
    partial = _fdb_partial(snap)
    return {"items": items, "level": None if partial else _int_in(snap.get("level"), 1, 100), "partial": partial,
            "at": float(at)}, None


def foreverdb_armory(acct: Path, chars: dict[str, dict]) -> tuple[dict[str, dict], str | None, int | None]:
    """({char: {part: (body, why)}}, addon version, record version) for the
    roster's characters, from the newest readable copy of ForeverDB.lua
    (the file, else the client's .bak). A character absent from the roster
    is never read."""
    dbs = [d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")]
    db = next((d for d in dbs if isinstance(d, dict) and isinstance(d.get("armory"), dict)), None)
    if not db:
        return {}, None, None
    caps = db.get("talents") if isinstance(db.get("talents"), dict) else {}
    version = db.get("addonVersion") if isinstance(db.get("addonVersion"), str) else None
    out: dict[str, dict] = {}
    rec_v = None
    for guid, snap in sorted(db["armory"].items(), key=lambda kv: str(kv[0])):
        if not isinstance(snap, dict) or not isinstance(snap.get("name"), str):
            continue
        surname = snap.get("surname") if isinstance(snap.get("surname"), str) else ""
        char = char_of(f"{snap['name']} {surname}".strip())
        if char not in chars:
            continue
        rec_v = _int_in(snap.get("v"), 0, 10**6)
        out[char] = {"talents": _fdb_talents(caps.get(guid), snap), "gear": _fdb_gear(snap)}
    return out, version, rec_v


def extract_foreverdb_armory(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """One wow-foreverdb event (kind talents, kind gear) per own character
    each time that part's content changes, dated by ForeverDB's own time
    (the capture's `seen`, the snapshot's `time`); the same content is never
    sent twice. A part this reader can't read sends one <part>_format event
    (source "unread", the run's time) and nothing else; reading it again
    later sends one with source "ok". Optional: no ForeverDB, no event."""
    got, version, rec_v = foreverdb_armory(acct, chars)
    seen = state.setdefault("foreverdb_armory", {})
    for char, parts in sorted(got.items()):
        for part in FDB_PARTS:
            body, why = parts[part]
            if body is None and why is None:
                continue
            fmt_key, fmt = f"{part}_format:{char}", "unread" if why else "ok"
            if seen.get(fmt_key, "ok") != fmt:
                seen[fmt_key] = fmt
                at, basis = dated(None)
                out.emit({"_time": iso(at), "feed": "wow-foreverdb", "kind": f"{part}_format", "char": char,
                          "source": fmt, "at_basis": basis, "addon_version": version, "fdb_v": rec_v, "why": why,
                          "source_id": f"foreverdb:{part}_format:{char}:{int(at)}",
                          "_msg": f"{char}: ForeverDB's {part} " + (f"could not be read ({why})" if why
                                                                     else "read again")})
            if body is None:
                continue
            content = {k: v for k, v in body.items() if k not in ("at", "level", "partial")}
            digest = hashlib.sha1(json.dumps(content, sort_keys=True).encode()).hexdigest()[:12]
            if seen.get(f"{part}:{char}") == digest:
                continue
            seen[f"{part}:{char}"] = digest
            ev = {"_time": iso(body["at"]), "feed": "wow-foreverdb", "kind": part, "char": char,
                  "source": "foreverdb", "addon_version": version, "fdb_v": rec_v,
                  "source_id": f"foreverdb:{part}:{char}:{int(body['at'])}",
                  "_msg": f"{char}: ForeverDB {part}", **{k: v for k, v in body.items() if k != "at"}}
            out.emit({k: v for k, v in ev.items() if k in EVENT_BASE or k in FDB_KEYS})


def extract_foreverdb_own(acct: Path, chars: dict[str, dict], state: dict, out: Out) -> None:
    """wow-foreverdb events from ForeverDB's own records, for the account (no
    `char`: the outbox and the quest table are the account's):
    - kind obs: the K, k and d records of the batches not sent yet, summed
      (obs_kills, obs_looted: [[creature, n]]; obs_drops: [[creature, item, n]];
      obs_from and obs_to the seqs they cover), in chunks of OBS_CHUNK entries.
      obs_box: the hash of the outbox id; obs_numbered, obs_read: the
      outbox's running totals since this shipper started counting (from
      the first batch it saw: earlier ones are no loss), the batches
      numbered after the cursor and those read; obs_since: when that count
      started (a lost state file starts a new one). A batch numbered but
      never read left the outbox before a save: its kills and drops never
      reach us (the server's ForeverDB coverage says so). Every part of a run
      carries the same totals, so the server takes the largest per outbox:
      parts and a line stored twice count once.
      `source_id` is obs:<hash of the outbox id>:<last seq>:<part>.
    - kind quest_pos: one event per quest whose spots changed (`quest_id`,
      `spots`: [[source, objective, map, x, y]]), at most QPOS_PER_RUN a run."""
    db = next((d.get("ForeverDB_DB") for d in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")
               if isinstance(d.get("ForeverDB_DB"), dict)), None)
    if not db:
        return
    now = time.time()
    ob = db.get("obs")
    if isinstance(ob, dict) and isinstance(ob.get("id"), str) and isinstance(ob.get("out"), dict):
        oid = ob["id"]
        sent = state.setdefault("foreverdb_obs", {})
        top = sent.get(oid, 0)
        seqs = sorted(s for s in ob["out"] if isinstance(s, int) and not isinstance(s, bool) and s > top
                      and isinstance(ob["out"][s], str))
        kills: dict[int, int] = {}
        looted: dict[int, int] = {}
        drops: dict[tuple[int, int], int] = {}
        for s in seqs:
            k, c, d = decode_obs(ob["out"][s])
            for into, got in ((kills, k), (looted, c), (drops, d)):
                for key, n in got.items():
                    into[key] = into.get(key, 0) + n
        if seqs:
            sent[oid] = seqs[-1]
            counts = state.setdefault("foreverdb_obs_count", {})
            # A count starts at the first batch this shipper sees: those
            # numbered before (before it was installed, or before a lost
            # state file) left unseen, not lost. Each count carries the time
            # it started (obs_since): the server sums counts, never mixes them.
            if oid not in counts:
                counts[oid] = [0, 0, int(now)]
                top = max(top, seqs[0] - 1)
            numbered, read, since = (counts[oid] + [0])[:3]
            numbered, read = numbered + seqs[-1] - top, read + len(seqs)
            counts[oid] = [numbered, read, since]
            tag = hashlib.sha1(oid.encode()).hexdigest()[:10]
            rows = ([("obs_kills", [[a, n] for a, n in sorted(kills.items())])]
                    + [("obs_looted", [[a, n] for a, n in sorted(looted.items())])]
                    + [("obs_drops", [[a, b, n] for (a, b), n in sorted(drops.items())])])
            entries = [(key, e) for key, lst in rows for e in lst]
            for part, at in enumerate(range(0, len(entries), OBS_CHUNK)):
                body: dict[str, list] = {}
                for key, e in entries[at:at + OBS_CHUNK]:
                    body.setdefault(key, []).append(e)
                out.emit({"_time": iso(now), "feed": "wow-foreverdb", "kind": "obs",
                          "source_id": f"obs:{tag}:{seqs[-1]}:{part}", "obs_from": seqs[0], "obs_to": seqs[-1],
                          "obs_box": tag, "obs_numbered": numbered, "obs_read": read, "obs_since": since,
                          "_msg": f"ForeverDB records {seqs[0]}-{seqs[-1]}: {len(kills)} kills, {len(drops)} drops",
                          **body})
    quests = db.get("quests")
    if isinstance(quests, dict):
        seen = state.setdefault("foreverdb_qpos", {})
        sent_n = 0
        for qid in sorted(q for q in quests if isinstance(q, int) and not isinstance(q, bool) and 0 < q <= OBS_MAX_ID):
            e = quests[qid]
            spots = _spots(e) if isinstance(e, dict) else []
            if not spots:
                continue
            digest = hashlib.sha1(json.dumps(spots).encode()).hexdigest()[:8]
            if seen.get(str(qid)) == digest:
                continue
            if sent_n >= QPOS_PER_RUN:
                break
            seen[str(qid)] = digest
            sent_n += 1
            out.emit({"_time": iso(now), "feed": "wow-foreverdb", "kind": "quest_pos", "quest_id": qid,
                      "spots": spots, "source_id": f"quest_pos:{qid}:{digest}",
                      "_msg": f"ForeverDB quest {qid}: {len(spots)} spots"})


# ---------------------------------------------------------------------------
# Auctionator (account SavedVariables/Auctionator.lua): your own price scans
# ---------------------------------------------------------------------------

# Auctionator counts days from time({year=2020, month=1, day=1, hour=0}): local
# midnight on the player's machine, then whole 86400 s days (Constants/Main.lua).
FACTIONS = ("Alliance", "Horde", "Neutral")


def _text(v) -> str:
    return v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)


def _plain(v):
    """A table read in raw mode, with bytes keys and strings made text."""
    if isinstance(v, dict):
        return {_text(k) if isinstance(k, bytes) else k: _plain(x) for k, x in v.items()}
    return _text(v) if isinstance(v, bytes) else v


def _auctionator_realm(blob, realm: str):
    """A realm is a Lua item table, one CBOR map, or numbered chunks of CBOR."""
    if isinstance(blob, bytes):
        try:
            return cbor_decode(blob)
        except (CborError, TypeError) as e:
            log(f"auctionator: cannot decode {realm}: {e}")
            return None
    if isinstance(blob, dict) and blob.get(b"serialized") is True:
        # Auctionator's PartsSerialize sets this marker beside the numbered
        # CBOR strings. It is metadata, not a price chunk.
        blob = {k: v for k, v in blob.items() if isinstance(k, int) and k > 0}
    if isinstance(blob, dict) and all(isinstance(v, bytes) for v in blob.values()):
        data = {}
        # Numbered chunks precede any named keys in an unfamiliar Lua table.
        for key in sorted(blob, key=lambda k: (0, k) if isinstance(k, (int, float)) else (1, _text(k))):
            try:
                chunk = cbor_decode(blob[key])
            except (CborError, TypeError) as e:
                log(f"auctionator: cannot decode {realm} chunk {_text(key)}: {e}")
                continue
            if isinstance(chunk, dict):
                data.update(chunk)
        return data
    return _plain(blob)


def auctionator_db(acct: Path) -> dict[str, dict]:
    """realm key -> {item key -> {"l": {day: copper}, "h": ..., "a": ..., "m": copper}},
    merged over Auctionator.lua and its .bak."""
    merged: dict[str, dict] = {}
    for db in reversed(read_sv_versions(acct / "SavedVariables" / "Auctionator.lua", raw=True)):
        prices = db.get("AUCTIONATOR_PRICE_DATABASE")
        if not isinstance(prices, dict):
            continue
        for key, blob in prices.items():
            realm = _text(key)
            if realm == "__dbversion":
                continue
            data = _auctionator_realm(blob, realm)
            # A realm Auctionator emptied keeps its bookkeeping alone
            # ({"version": 2}, CBOR bytes): nothing to read, nothing lost
            # (2026-12-08 backfill: the only archived content that warned).
            kept = isinstance(data, dict) and bool(data) and all(_text(k) == "version" for k in data)
            if blob and not kept and (not isinstance(data, dict) or not any(isinstance(v, dict) for v in data.values())):
                log(f"auctionator: {realm} gave 0 items from a non-empty value ({type(blob).__name__})")
            if not isinstance(data, dict):
                continue
            items = merged.setdefault(realm, {})
            for key, rec in data.items():
                if not isinstance(rec, dict):
                    continue
                # A day's numbers only widen while it lasts: lowest low,
                # highest high, most listed, whichever file saw them.
                cur = items.setdefault(str(key), {"l": {}, "h": {}, "a": {}})
                hi = rec.get("h") if isinstance(rec.get("h"), dict) else {}
                lo = rec.get("l") if isinstance(rec.get("l"), dict) else {}
                # Auctionator leaves l out when it equals h: the day's low is h then.
                lows = {**hi, **lo}
                for f, days, pick in (("l", lows, min), ("h", hi, max), ("a", rec.get("a"), max)):
                    for day, v in (days if isinstance(days, dict) else {}).items():
                        v = _num(v)
                        if v is None:
                            continue
                        old = cur[f].get(str(day))
                        cur[f][str(day)] = v if old is None else pick(old, v)
    return merged


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _max(a, b):
    return b if a is None else a if b is None else max(a, b)


def _price_twin(seen: dict, realm: str, realm_name: str, faction: str | None, rest: str, lo, hi, av) -> bool:
    """True when the same item and day was already sent under the realm's
    other Auctionator key (and the numbers are no wider): Auctionator keys
    a realm "Realm Faction" on a faction auction house and "Realm" on a
    shared one, and moves an account's prices from one key to the other
    with the same numbers. On 2026-11-18/19 that sent one account's 1,347
    prices twice, once per key. The twin's record is copied under this key,
    so a later change of the day still counts from it."""
    twins = ([f"price:{realm_name}:{rest}"] if faction else
             [f"price:{realm} {f}:{rest}" for f in FACTIONS])
    for t in twins:
        prev = seen.get(t)
        if prev and [min(lo, prev[0]), _max(hi, prev[1]), _max(av, prev[2])] == prev[:3]:
            seen[f"price:{realm}:{rest}"] = list(prev)
            return True
    return False


def extract_auctionator(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per item and scan day. A day's numbers can still
    move while it lasts (Auctionator keeps the day's lowest and highest
    minimum buyout and the most it saw listed), so a change sends the day
    again with the next `rev`; readers keep the highest rev per source_id."""
    seen = state.setdefault("prices", {})
    day_zero = time.mktime((2020, 1, 1, 0, 0, 0, 0, 0, -1))
    item_names = names("Items")
    for realm, items in auctionator_db(acct).items():
        realm_name, faction = realm, None
        head, _, tail = realm.rpartition(" ")
        if tail in FACTIONS and head:  # the legacy auction house keys "Realm Faction"
            realm_name, faction = head, tail
        for key, rec in items.items():
            if not isinstance(rec, dict):
                continue  # "version" and other bookkeeping
            key = str(key)
            m = re.match(r"^(?:g:)?(\d+)", key)
            item_id = int(m.group(1)) if m else None
            hi_d, lo_d, av_d = (rec.get(f) if isinstance(rec.get(f), dict) else {} for f in ("h", "l", "a"))
            for day in sorted(set(hi_d) | set(lo_d), key=lambda d: int(d) if str(d).isdigit() else 0):
                if not str(day).isdigit():
                    continue
                hi, lo, av = _num(hi_d.get(day)), _num(lo_d.get(day)), _num(av_d.get(day))
                lo = lo if lo is not None else hi
                if lo is None:
                    continue
                sid = f"price:{realm}:{key}:{day}"
                prev = seen.get(sid)
                if prev is None and _price_twin(seen, realm, realm_name, faction, f"{key}:{day}", lo, hi, av):
                    continue
                if prev:  # within a day the numbers only widen: merge, never go back
                    lo, hi, av = min(lo, prev[0]), _max(hi, prev[1]), _max(av, prev[2])
                    if [lo, hi, av] == prev[:3]:
                        continue
                rev = prev[3] + 1 if prev else 1
                seen[sid] = [lo, hi, av, rev]
                t = day_zero + int(day) * 86400
                name = item_names.get(item_id) if item_id is not None else None
                out.emit({"_time": iso(t), "feed": "wow-prices", "char": char, "source_id": sid, "rev": rev,
                          "_msg": f"{name or key}: lowest {round(lo)} copper on {datetime.fromtimestamp(t):%Y-%m-%d}",
                          "item_id": item_id, "item_key": key, "item_name": name,
                          "price_copper": round(lo), "price_high_copper": round(hi) if hi is not None else None,
                          "available": int(av) if av is not None else None,
                          "scan_day": datetime.fromtimestamp(t).strftime("%Y-%m-%d"),
                          "realm": realm_name, "faction": faction})


# ForeverDB 0.24+ (Auctions.lua) scans the auction house it is open at and
# keeps each house apart: ForeverDB_DB.auctions (ahPrivate when "Share prices
# with ForeverDB" is off) ["<realm>|<A|H|N>"] = {r, f, t, b, m, n, i,
# d = {["YYYY-MM-DD" (UTC)] = {["<itemID>[:<suffix>]"] = "min,median,max
# quantity,max auctions,scans"}}}, per unit, the last 14 days. Auctionator
# can't do that on Forever: it keys its prices by the ruleset and the
# player's faction ("PvE Alliance", Source_ModernAH/Variables/Main.lua), so
# a scan at the neutral goblin house (Blackwater) lands under the player's
# own faction. ForeverDB's scans are what makes Blackwater a market of its own.
FDB_HOUSES = {"A": "Alliance", "H": "Horde", "N": "Neutral"}
# The client's realm name on Forever is "<host> Realm <n> <ruleset>";
# Auctionator spells the ruleset alone (wow_forever_coach.ahsource.ruleset_key).
_FDB_REALM = re.compile(r"^.*\bRealm \d+\s+(?=\S)")


def extract_foreverdb_auctions(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per house, item and UTC day of ForeverDB's
    daily summaries, with the house's faction (Neutral for Blackwater). A
    day's numbers only move while it lasts: a change sends the day again
    with the next `rev`."""
    seen = state.setdefault("fdb_prices", {})
    item_names = names("Items")
    for db in read_sv_versions(acct / "SavedVariables" / "ForeverDB.lua")[:1]:
        root = db.get("ForeverDB_DB") if isinstance(db, dict) else None
        if not isinstance(root, dict):
            continue
        for kind in ("auctions", "ahPrivate"):
            houses = root.get(kind)
            for hkey, house in (houses.items() if isinstance(houses, dict) else ()):
                if not isinstance(house, dict):
                    continue
                realm, _, side = str(hkey).rpartition("|")
                faction = FDB_HOUSES.get(str(house.get("f") or side))
                ruleset = _FDB_REALM.sub("", str(house.get("r") or realm).strip())
                days = house.get("d")
                if not faction or not ruleset or not isinstance(days, dict):
                    continue
                for day, items in days.items():
                    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(day)) or not isinstance(items, dict):
                        continue
                    t = calendar.timegm(time.strptime(str(day), "%Y-%m-%d"))
                    for key, rec in items.items():
                        parts = [_num(_to_num(p)) for p in str(rec).split(",")]
                        lo = parts[0] if parts else None
                        if not lo or lo <= 0:
                            continue
                        av = parts[2] if len(parts) > 2 else None
                        key = str(key)
                        m = re.match(r"^(\d+)", key)
                        item_id = int(m.group(1)) if m else None
                        sid = f"price:foreverdb:{ruleset}|{faction}:{key}:{day}"
                        now = [lo, av]
                        prev = seen.get(sid)
                        if prev and prev[:2] == now:
                            continue
                        rev = prev[2] + 1 if prev else 1
                        seen[sid] = [*now, rev]
                        name = item_names.get(item_id) if item_id is not None else None
                        out.emit({"_time": iso(t), "feed": "wow-prices", "char": char, "source_id": sid, "rev": rev,
                                  "_msg": f"{name or key}: lowest {round(lo)} copper on {day} ({faction} house)",
                                  "item_id": item_id, "item_key": key, "item_name": name,
                                  "price_copper": round(lo),
                                  "available": int(av) if av is not None else None,
                                  "scan_day": str(day), "realm": ruleset, "faction": faction,
                                  "house_from": "foreverdb"})


# Forever Profiteer (optional) keeps the player's own scans in
# SavedVariables/ForeverProfiteer.lua: ForeverProfiteerDB.realms["?-<Alliance|
# Horde|Neutral>"].prices[<itemID>] = {min buyout per unit, quantity, scan time}
# per house, the item's newest scan only. The addon spells the realm "?", so
# the ruleset comes from Polestar's characters ("<Name>-<realm>"). Only the
# player's own scans are read: ForeverProfiteer_Data/Data.lua (the addon's
# server data) is never read.
PROFITEER_HOUSES = {"Alliance": "Alliance", "Horde": "Horde", "Neutral": "Neutral"}


def polestar_rulesets(acct: Path) -> dict[str, str]:
    """char -> ruleset (as Auctionator spells it) from Polestar's alts keys "<Name>-<realm>"."""
    out: dict[str, str] = {}
    for db in read_sv_versions(acct / "SavedVariables" / "Polestar.lua")[:1]:
        alts = (((db.get("PolestarDB") or {}).get("alts") or {}).get("chars")) if isinstance(db, dict) else None
        for key, c in (alts.items() if isinstance(alts, dict) else ()):
            name, _, realm = str(key).rpartition("-")
            ruleset = _FDB_REALM.sub("", realm.strip())
            if name and ruleset:
                out[char_of((c.get("name") if isinstance(c, dict) else None) or name)] = ruleset
    return out


def extract_profiteer(acct: Path, char: str | None, state: dict, out: Out) -> None:
    """One wow-prices event per house, item and scan of Forever Profiteer
    (each scan its own event: within a day the latest scan wins, not the
    lowest), with the house's faction (Neutral for Blackwater) and
    `scan_at`, the scan's own time. An item is sent again only when a newer
    scan priced it."""
    path = acct / "SavedVariables" / "ForeverProfiteer.lua"
    if not path.exists():
        return
    rulesets = polestar_rulesets(acct)
    ruleset = (next(iter(set(rulesets.values()))) if len(set(rulesets.values())) == 1
               else rulesets.get(char or ""))
    if not ruleset:
        log("profiteer: no ruleset from Polestar's characters; prices not sent")
        return
    seen = state.setdefault("profiteer_prices", {})
    item_names = names("Items")
    for db in read_sv_versions(path)[:1]:
        realms = (db.get("ForeverProfiteerDB") or {}).get("realms") if isinstance(db, dict) else None
        for hkey, house in (realms.items() if isinstance(realms, dict) else ()):
            faction = PROFITEER_HOUSES.get(str(hkey).rpartition("-")[2])
            prices = house.get("prices") if isinstance(house, dict) else None
            if not faction or not isinstance(prices, dict):
                continue
            for key, rec in prices.items():
                if not isinstance(rec, dict):
                    continue
                lo, qty, at = _num(rec.get(1)), _num(rec.get(2)), _num(rec.get(3))
                key = str(key)
                if not lo or lo <= 0 or not at or not key.isdigit():
                    continue
                at, mark = int(at), f"{ruleset}|{faction}:{key}"
                if at <= seen.get(mark, 0):
                    continue
                seen[mark] = at
                item_id, day = int(key), datetime.fromtimestamp(at).strftime("%Y-%m-%d")
                name = item_names.get(item_id)
                out.emit({"_time": iso(at), "feed": "wow-prices", "char": char,
                          "source_id": f"price:profiteer:{mark}:{at}", "rev": 1,
                          "_msg": f"{name or key}: lowest {round(lo)} copper on {day} ({faction} house)",
                          "item_id": item_id, "item_key": key, "item_name": name, "price_copper": round(lo),
                          "available": int(qty) if qty is not None else None, "scan_day": day, "scan_at": at,
                          "realm": ruleset, "faction": faction, "house_from": "profiteer"})


def _to_num(s: str):
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Combat logs
# ---------------------------------------------------------------------------

# "11/17/2026 15:14:03.1200-5  SPELL_DAMAGE,..." (the year and the UTC offset
# are in newer clients only).
CL_LINE = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))? (\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?([+-]\d{1,4})?\s+([A-Z0-9_]+)(?:,(.*))?$")
CL_GUID = re.compile(r"^(?:[A-Za-z]+-\d|0000000000000000$)")
AFFIL_MINE, AFFIL_GROUP = 0x1, 0x2 | 0x4
TYPE_PLAYER = 0x400
TYPE_PET = 0x1000
# Permanent warlock summons on Forever. A summon names its owner directly,
# even on clients that mark its destination as a Creature rather than a Pet.
DEMON_NPCS = frozenset({416, 417, 1860, 1863, 185317})
CL_PET_GUID = re.compile(r"(Pet|Creature)-\d+-\d+-\d+-\d+-(\d{1,10})-[0-9a-fA-F]+")
CREATURE_CACHE_MAX = 16 * 1024 * 1024
COMPANION_TAIL = 256 * 1024
PLAYER_BUCKET_S = 600
# PLAYER_READER is the sightings reader's rev, kept per log (state "seen"),
# as FIGHT_READER is the fights'. A log read up to some offset by an older
# one is read once more from its start for its sightings alone (cl_reseen:
# from Logs/, else from its kept copy), by itself.
# 1: a shipper up to 0.13.5 cut every name at its first hyphen ("First" for
# "First-Surname-Realm-Region") and filed the rows under the character's
# first name; and up to 0.13.7 a player had one sighting per 10 minutes
# whatever the context, so a groupmate first seen as a stranger in those 10
# minutes was never sent as grouped (the owner's log, 30 Nov 2026: 73
# party-flagged lines of one player, no grouped row).
# 2: whole names, and a groupmate is grouped whatever else was seen (cl_sightings).
PLAYER_READER = 2
# What the combat log sends (security review H1, and the owner on 2026-11-29:
# "what we need is the useful data so raw is not necessary"): the player's
# fights (wow-fight), the sightings of other players (wow-player,
# PLAYER_KEYS), the companions, and one line per log file and run saying what
# was read (wow-combatlog, CL_RUN_KEYS). Never a line of the log: a shipper
# up to 0.13.5 sent one event per line (wow_forever_coach/otherplayers.py still
# screens those). tests/test_otherplayers.py keeps the two copies equal.
CL_RUN_KEYS = frozenset({"kind", "log", "first", "last", "lines", "unread", "version", "advanced"})


def cl_standard(cols: list[str]) -> bool:
    """The standard source/dest prefix: GUID, name, flags, raid flags, twice
    (COMBATANT_INFO also opens with a player's GUID, then numbers)."""
    return len(cols) >= 8 and bool(CL_GUID.match(cols[0])) and cols[2][:2] == cols[6][:2] == "0x"


def cl_player(raw: str, known: set[str], realm: str | None) -> tuple[str | None, str | None]:
    """A player as the combat log names them -> (character key, realm), or
    (None, None) when it can't be told. A name with a space, or with no
    hyphen, ends at the first hyphen ("First Surname-Realm"). Forever's log
    joins every part with a hyphen, the realm's too: "First-Surname-Realm-
    Region" for the folder "First-Surname" (2026-11-28: cut at the first
    hyphen, the owner's fights went to a key no other feed has). There
    `known`, the account's folder keys, gives the key and the realm, and
    `realm`, the one learned so, tells another player's name from it.
    Nothing is guessed: a realm is never sent."""
    name = unicodedata.normalize("NFC", raw.strip())
    if " " in name or "-" not in name:
        head, _, rest = name.partition("-")
        return head.replace(" ", "-"), rest or None
    for key in sorted(known, key=len, reverse=True):
        if name == key or name.startswith(key + "-"):
            return key, name[len(key) + 1:] or None
    if realm and name.endswith("-" + realm) and len(name) > len(realm) + 1:
        return name[:-len(realm) - 1], realm
    return None, None


def cl_sightings(cols: list[str], t: float, char: str | None, zone: str | None, our_chars: set[str],
                 realm: str | None, seen: dict, out, sent=()) -> None:
    """The other players a line names, as wow-player events: one per player
    and PLAYER_BUCKET_S, under the id player:combatlog:<char>:<player>:
    <bucket>, with the context of the first line that names them there
    (`grouped` for a party or raid member, else `combat`). A player first
    seen as a stranger and grouped with inside the same bucket gets a second
    event, the id + ":grouped": a person grouped with is grouped. `seen`:
    the ids taken so far ({id: bucket}); `sent`: ids not to send again."""
    if not cl_standard(cols):
        return
    for guid, name, flags in ((cols[0], cols[1], cols[2]), (cols[4], cols[5], cols[6])):
        if not guid.startswith("Player-"):
            continue
        try:
            fl = int(flags, 16)
        except ValueError:
            continue
        player = cl_player(name, our_chars, realm)[0]
        if fl & AFFIL_MINE or player is None or player in our_chars:
            continue  # ours, or a name that can't be told from its realm
        bucket = int(t // PLAYER_BUCKET_S * PLAYER_BUCKET_S)
        sid = f"player:combatlog:{char or ''}:{player}:{bucket}"
        ctx = "grouped" if fl & AFFIL_GROUP else "combat"
        if ctx == "grouped":
            mark = sid + ":grouped"
            if mark in seen:
                continue
            seen[mark] = bucket
            if sid in seen:
                sid = mark  # the bucket's own event said "combat"
            else:
                seen[sid] = bucket
        elif sid in seen:
            continue
        else:
            seen[sid] = bucket
        if sid in sent:
            continue
        out.emit({"_time": iso(t), "feed": "wow-player", "char": char, "source_id": sid,
                  "_msg": f"{ctx} {player}" + (f" in {zone}" if zone else ""),
                  "player": player, "context": ctx, "source": "combatlog", "zone": zone})


def cl_time(m: re.Match) -> float:
    mon, day, year, hh, mi, ss, frac, tz = m.group(1, 2, 3, 4, 5, 6, 7, 8)
    now = datetime.now()
    y = int(year) if year else now.year
    secs = int(ss) + (float("0." + frac) if frac else 0.0)
    naive = datetime(y, int(mon), int(day), int(hh), int(mi), 0)
    if not year and naive > now + timedelta(days=1):
        naive = naive.replace(year=y - 1)  # a December log read in January
    if tz:
        sign = -1 if tz[0] == "-" else 1
        digits = tz[1:]
        off_min = int(digits) * 60 if len(digits) <= 2 else int(digits[:-2]) * 60 + int(digits[-2:])
        return naive.replace(tzinfo=timezone(timedelta(minutes=sign * off_min))).timestamp() + secs
    return naive.astimezone().timestamp() + secs  # the Mac's local time, DST included


def cl_owner(cols: list[str]) -> str | None:
    """The name of the player the client flags as its own (never its pet),
    as the log writes it: cl_player gives its key."""
    if cl_standard(cols):
        for guid, name, flags in (cols[:3], cols[4:7]):
            if guid.startswith("Player-") and re.fullmatch("0x[0-9a-fA-F]+", flags):
                own = AFFIL_MINE | TYPE_PLAYER
                if int(flags, 16) & own == own:
                    return name
    return None


def cl_companion(event: str, cols: list[str], owner: str | None, t: float, fs: dict, state: dict) -> None:
    """Keep the latest owned combat pet per character. The combat log feed
    can fall back to a folder name. A companion needs a player flagged MINE
    in this session, even on a one-character install."""
    if event == "COMBAT_LOG_VERSION":
        fs.pop("pet_owner", None)
    if owner:
        fs["pet_owner"] = owner if owner != "nil" and valid_char(owner) else None
    char = fs.get("pet_owner")
    if not char or not cl_standard(cols):
        return
    kind = state.get("cl_classes", {}).get(char)
    for index in (0, 4):
        match = CL_PET_GUID.fullmatch(cols[index])
        if not match:
            continue
        npc = int(match[2])
        if npc > 0x7fffffff:
            continue
        if (event == "SPELL_SUMMON" and index == 4 and npc in DEMON_NPCS and owner == char
                and cols[0].startswith("Player-") and kind in (None, "warlock")):
            # cl_owner confirmed the source: the destination is a creature.
            kind = "warlock"
        elif (kind not in ("hunter", "warlock") or match[1] != "Pet"
              or not re.fullmatch("0x[0-9a-fA-F]+", cols[index + 2])
              or int(cols[index + 2], 16) & (AFFIL_MINE | TYPE_PET) != (AFFIL_MINE | TYPE_PET)):
            continue
        seq = fs.get("pet_seq", 0) + 1 if fs.get("pet_tick") == t else 0
        fs.update(pet_tick=t, pet_seq=seq)
        latest = state.setdefault("cl_companions", {})
        previous = latest.get(char, {})
        if previous and [t, seq] <= previous["order"]:
            return  # a rolled or replayed log can contain older sightings
        if previous.get("npc") != npc or previous.get("kind") != kind:
            # WoW can log a swap at the same instant as the old pet's last
            # action. Keep file order on the wire, without changing the time
            # of a later cache correction to this same observation.
            at_us = max(round(t * 1_000_000), previous.get("at_us", 0) + 1)
            latest[char] = {"kind": kind, "npc": npc, "at_us": at_us}
        latest[char]["order"] = [t, seq]
        return


def creature_display(payload: bytes) -> int:
    """The one possible display in a known creature query response. A GUID
    identifies a species, so a list of multiple skins can't identify this pet."""
    if len(payload) < 15 or payload[5:15] != bytes(10) or payload[4] < 2:
        return 0
    start = 15 + payload[4]
    if start + 46 > len(payload) or payload.find(b"\0", 15, start) != start - 1:
        return 0
    count, total, display, scale, weight = struct.unpack_from("<IfIff", payload, start + 26)
    # Some single-model species have no selection weight. A weight chooses
    # between models; there is still only one listed display in this case.
    if count != 1 or not (0 <= total == weight < float("inf") and 0 < scale < float("inf")):
        return 0
    return display if 0 < display <= 0x7fffffff else 0


def creature_displays(data: bytes, wanted: set[int]) -> dict[int, int]:
    """BOMW layout 688/4, observed on Forever 71139. Skip unknown headers, incomplete files
    and conflicting duplicate rows; only the requested numeric IDs leave here."""
    if (len(data) < 24 or data[:4] != b"BOMW" or struct.unpack_from("<I", data, 4)[0] < 71139
            or not re.fullmatch(rb"[A-Z]{2}[a-z]{2}", data[8:12])
            or data[12:24] != struct.pack("<III", 688, 4, 0)):
        return {}
    found = {}
    offset = 24
    while offset + 8 <= len(data):
        npc, size = struct.unpack_from("<II", data, offset)
        offset += 8
        if not npc and not size and offset == len(data):
            return found
        if not npc or not size or size > len(data) - offset:
            return {}
        if npc in wanted:
            display = creature_display(data[offset:offset + size])
            found[npc] = display if found.get(npc, display) == display else 0
        offset += size
    return found if offset == len(data) else {}


def emit_companions(state: dict, out: Out) -> None:
    latest = state.get("cl_companions", {})
    # A resolved observation stays resolved if the player deletes the cache.
    waiting = {char: row for char, row in latest.items() if not row.get("display")}
    if not waiting:
        return
    wanted = {row["npc"] for row in waiting.values() if row["npc"]}
    paths, stamps = [], []
    for path in sorted((WOW / "Cache" / "WDB").glob("*/creaturecache.wdb")):
        try:
            stat = path.stat()
        except OSError:
            continue
        paths.append(path)
        stamps.append([path.parent.name, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
    cache = state.get("cl_pet_cache", {})
    displays = dict(cache.get("displays", {})) if cache.get("stamps") == stamps else {}
    missing = {npc for npc in wanted if str(npc) not in displays}
    if missing:
        options: dict[int, set[int]] = {}
        retry = False
        for path, stamp in zip(paths, stamps, strict=True):
            if stamp[2] > CREATURE_CACHE_MAX:
                continue
            try:
                with path.open("rb") as f:
                    data = f.read(stamp[2] + 1)
                    stat = os.fstat(f.fileno())
            except OSError:
                retry = True
                continue
            if [stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns] != stamp[1:]:
                retry = True
                continue
            for npc, display in creature_displays(data, missing).items():
                options.setdefault(npc, set()).add(display)
        for npc in missing:
            ids = options.get(npc, set())
            displays[str(npc)] = ids.pop() if len(ids) == 1 and not retry else 0
        if not retry:
            state["cl_pet_cache"] = {"stamps": stamps, "displays": displays}
    for char, row in waiting.items():
        display = displays.get(str(row["npc"]), 0)
        if row.get("display") == display:
            continue
        at = datetime.fromtimestamp(row["at_us"] / 1_000_000, UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        kind = row["kind"]
        out.emit({"_time": at, "feed": "wow-companion", "char": char, "kind": kind, "display_id": display,
                  "source_id": f"companion:{char}:{kind}:{at}:{row['npc']}:{display}",
                  "_msg": f"{char}'s last combat companion" + ("" if display else " (appearance unknown)")})
        row["display"] = display


CL_BLOCK = 4 * 1024 * 1024  # bytes read at a time: a log of hundreds of MB is never held whole


def cl_open(path: Path, fs: dict):
    """The file opened at the first byte not read yet: (file, offset, digest,
    version), or None when it hasn't changed since. Verifies the consumed
    bytes on a changed file: copy-truncate can reuse both its inode and all
    its old offsets (then it starts again from 0, `fs` cleared)."""
    fh = path.open("rb")
    stat = os.fstat(fh.fileno())
    version = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    if version == fs.get("version"):
        fh.close()
        return None
    offset = fs.get("offset", 0)
    digest = hashlib.sha256()
    left = offset
    while left > 0:
        block = fh.read(min(left, 1024 * 1024))
        if not block:
            break
        digest.update(block)
        left -= len(block)
    if left or ("prefix" in fs and fs["prefix"] != digest.hexdigest()):
        fs.clear()
        fh.seek(0)
        offset, digest = 0, hashlib.sha256()
    return fh, offset, digest, version


def cl_blocks(opened, fs: dict):
    """The complete new lines of an opened log, CL_BLOCK bytes (plus the end
    of a line cut there) at a time; `fs` moves past them once all are read."""
    fh, offset, digest, version = opened
    consumed, tail = 0, b""
    with fh:
        while chunk := fh.read(CL_BLOCK):
            buf = tail + chunk
            cut = buf.rfind(b"\n") + 1
            tail = buf[cut:]
            if cut:
                digest.update(buf[:cut])
                consumed += cut
                yield buf[:cut]
    fs.update(offset=offset + consumed, prefix=digest.hexdigest(), version=version)


def cl_companion_tail(path: Path, end: int, fs: dict, state: dict) -> None:
    """On upgrade, recover owner/pet evidence from the last 256 KiB of the
    most recently changed checkpointed log without replaying other feeds."""
    start = max(0, end - COMPANION_TAIL)
    try:
        with path.open("rb") as f:
            f.seek(start)
            raw = f.read(end - start)
            stat = os.fstat(f.fileno())
        if [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns] != fs["version"]:
            return  # the client rolled or rewrote the log between the cursor check and the tail read
    except OSError:
        return
    if start:
        raw = raw.partition(b"\n")[2]  # the first line may have started outside our window
    for line in raw.splitlines():
        m = CL_LINE.match(line.decode("utf-8", "replace"))
        if m:
            try:
                cols = next(csv.reader([m.group(10) or ""]), [])
                t = cl_time(m)
            except (ValueError, OverflowError, csv.Error):
                continue
            cl_companion(m.group(9), cols, cl_owner(cols), t, fs, state)


# The player's own fights, summed on the PC (owner, 2026-11-28: kill speed is
# damage, and only the combat log has it). One wow-fight event per fight,
# never a line: the player's own numbers and the creatures' npc ids and
# levels only (security review H1: no other player's name, GUID or numbers).
#
# Own damage: a SWING/RANGE/SPELL/SPELL_PERIODIC_DAMAGE or DAMAGE_SHIELD line
# whose source the client flags as its own (COMBATLOG_OBJECT_AFFILIATION_MINE):
# the player, and the player's pet, guardians and totems (damage_pet is their
# part); a line onto one of its own units is not counted. Damage taken: the
# same lines onto the player (own flags, type player) from anything not its own.
# `damage` is the amount less its overkill (the health it took, so a 900 hit on
# a 40 health mob is 40); the overkill is summed apart. SWING_DAMAGE_LANDED
# adds no damage: the client writes it beside the SWING_DAMAGE of the same
# swing (the same amounts), for every one of the player's and onto the player
# in a real log, so counting both would count melee twice; only its advanced
# parameters are read, which are the target's (a SWING_DAMAGE's are the
# attacker's): an own swing's target level.
#
# A fight: from the first own damage dealt or taken to the last one, closed by
# FIGHT_GAP_S seconds with neither (a chain pull, the next mob hit before the
# gap runs out, is one fight with several kills; DoT ticks are own damage, so
# a mob dying to them dies inside the fight), by a new COMBAT_LOG_VERSION (a
# login) or another character.
#
# It stays open while the player and a living unit of it still act on each
# other (fight_on): the gap is counted from the last damage line or the last
# line that proves that, whichever is later. Those lines: an attack that did
# no damage, either way (a *_MISSED line: missed, dodged, parried, blocked,
# resisted, immune, fully absorbed; never EVADE, a creature going home), a
# SPELL_ABSORBED either way, the player's own cast on that unit, a debuff put
# up, refreshed or stacked either way. "Either way": by the player or a pet
# on a unit of the fight not dead, or by such a unit on the player; a
# creature that attacks the player is a unit of the fight from that line on.
# None of them opens a fight or moves its end: `end_time`, `duration_s` and
# `active_s` are the damage lines' as before. Measured on a real log (30 Nov
# 2026): a priest's shield took every hit of an elite for 6.2 s while three
# casts with no damage in them went out, and one pull of 42.0 s was sent as a
# 6.4 s fight without a kill and a 29.4 s one that opened with the wrong spell.
#
# A fight still open when a run ends stays in
# the state; after FIGHT_IDLE_S seconds of the PC's clock with no line it is
# sent, and kept: a line of it that the client writes later (it writes the
# log with some delay) reopens it, and it is sent again, whole, under the same
# id and a higher rev (the lines it holds), which is what a later full read of
# the file sends too: the server keeps the highest rev of an id. Its kills: the creatures (Creature or
# Vehicle GUIDs) the player or a pet damaged in the fight whose UNIT_DIED
# comes while it is open, whoever landed the blow. A fight with no damage line
# dealt sends nothing. Active seconds: first to last own damage dealt, a pause
# between two of them counted FIGHT_PAUSE_S at most; at least 1 s.
#
# Its source_id is the character and the start to the millisecond, so a log
# read again (a rotated copy, a rewritten file read from 0, --replay) gives
# the same ids.
#
# The layout is the one the log declares in its COMBAT_LOG_VERSION line, read
# only when it is one in CL_LAYOUTS, the layouts seen in a real log: Forever's
# client (build 1.60.1, PROJECT_ID 18) writes version 22, and with advanced
# combat logging on (ADVANCED_LOG_ENABLED 1) a damage line is 8 source/dest
# columns, 3 more for a spell (id, name, school), 19 advanced parameters (the
# GUID of their unit first, its level last), then amount, base amount,
# overkill (-1 for none), school, resisted, blocked, absorbed, critical,
# glancing, crushing, and for a spell ST or AOE: 37 columns for a swing, 41
# for the others, after the event. Their unit is the dest of a spell, range or
# DAMAGE_SHIELD line or a SWING_DAMAGE_LANDED, the source of a SWING_DAMAGE. Its level is a creature's
# level (`target_level`); for a player it is not (a level 42 character's
# lines read 32), so the fight carries no level of the player: the server
# takes it from the Recorder at that time. Any other layout (no advanced
# logging, another version) is not guessed: its damage lines count as
# unparsed, the fight is sent without damage, and the run's log says so.
#
# The 19 advanced parameters, read on the owner's log (30 Nov 2026, build
# 1.60.1): unit GUID, owner GUID (a pet's or guardian's player; zeros
# otherwise), health, max health, attack power, spell power, armor, two
# always 0 (0 on every block of the 5 kept logs), absorb (the priest's own
# Power Word: Shield cast reads "...,armor,0,0,474,0,..." : the shield's
# absorb after the two zeros), power type (0 mana, 1 rage, 2 focus, 3 energy; several
# joined by "|", a rogue's "3|4"), power, max power, the line's power cost,
# x, y, map, facing, level. Written after the line lands: a damage line's
# health is the unit's after the hit. Which unit: the dest of a spell,
# range, DAMAGE_SHIELD line or a SWING_DAMAGE_LANDED, of a heal and an
# energize; the source of a SWING_DAMAGE and of a SPELL_CAST_SUCCESS. So the
# player's own state comes from the player's casts, heals onto the player
# and hits the player takes; a creature's from the player's hits on it and
# its own casts and swings. Creatures carry power too: a caster's mana
# (type 0, "3787,3787"), a melee creature's rage at 0 of 0.
FIGHT_GAP_S = 6.0
FIGHT_PAUSE_S = 3.5
FIGHT_IDLE_S = 300.0
CL_LAYOUTS = {("22", "1"): 19}  # (COMBAT_LOG_VERSION, ADVANCED_LOG_ENABLED) -> advanced parameters
CL_DAMAGE = {"SWING_DAMAGE": 8, "SWING_DAMAGE_LANDED": 8, "RANGE_DAMAGE": 11, "SPELL_DAMAGE": 11,
             "SPELL_PERIODIC_DAMAGE": 11, "DAMAGE_SHIELD": 11}  # columns before the advanced parameters
TYPE_MASK = 0xFC00
CL_MOB = re.compile(r"(?:Creature|Vehicle)-\d+-\d+-\d+-\d+-(\d{1,10})-[0-9A-Fa-f]+")

# The fight's detail (owner, 2026-11-29: "the baseline for the rest": meta,
# survivability, grinding, speed, and who you bump into). Read from the same
# lines, in the same layout, into the same event: nested lists, so a fight
# sent again replaces all of it at once (one source_id, the highest rev).
#
# - spells: the player's damage per spell and unit (the player's own, or the player's pets': `by`):
#   damage less overkill, overkill, hits, crits (the line's critical column),
#   casts (the player's SPELL_CAST_SUCCESS from CAST_LEAD_S before the first damage,
#   when no other fight was open, to the last). Melee is spell 0. A damage
#   shield's hits (DAMAGE_SHIELD: Thorns, Retribution Aura, on the player
#   whoever cast it) are a row of their own, `by` shield, with no casts.
#   `opener`: the first thing the player did, a spell cast onto a unit not
#   friendly, or a swing, a shot, a spell the player cast in the fight, or
#   the first hit after a cast with no target (a trap, Consecration) that
#   landed first (fight_act); never a damage shield, a hit that answers a
#   strike on the player (Lightning Shield, an on-hit proc), a proc of the
#   player's swing or a pet's hit.
# - taken: the damage the player took per source (a creature's npc id and name, a
#   player, a player's pet with no owner known) and spell; its damage sums to
#   damage_taken. absorbed: the SPELL_ABSORBED lines onto the player. heal_taken and
#   heal_done less overheal, the overheal apart. Heals, absorbs, the lowest
#   health and the attackers are read while the fight is open: to FIGHT_GAP_S
#   after its last damage or the last line that kept it open (above), or the
#   next fight.
# - hp_low: the player's lowest health in an advanced block that describes the player (a
#   damage line's, a heal's, the player's own cast's, an ENVIRONMENTAL_DAMAGE's).
# - creatures: one per creature (GUID) the player or a pet damaged or that attacked
#   the player, never its GUID: level and max health from a block that describes it,
#   seconds from the fight's start to the player's first damage and to its death, the player's
#   damage, the others' (any source not the player's, NEAR_S seconds of it kept from
#   before the player touched it), what it did to the player, who landed the kill (the
#   source of the damage line that carries an overkill, else the PARTY_KILL
#   line's; `unknown` when the log has neither).
# - players: the other players in it (owner, 2026-11-29: "this is actually
#   what is going to give a history of who you bump into"), under the key a
#   wow-player sighting has (cl_player; no realm, no GUID), a pet under its
#   owner once a block names the owner (else counted in other_pets). A
#   player the player damaged or who damaged the player is an opponent (`pvp`).
# - auras: seconds up inside the fight, on the player (any source) or by the player on a
#   creature of the fight. One already up when the log began is unknown
#   until a line mentions it; that line's fight lists it in auras_late (up
#   since log_start), so the fights before it are known to have missed it.
#   A log that starts at a login lists the player's auras in its first lines
#   (auras_listed); one that starts on /combatlog or a reload doesn't, and an
#   aura never mentioned in it (a form the player stays in) is in none of its fights.
# - deaths: the player's own, with the fight open: the last hit and the damage of the
#   DEATH_S seconds before, per source (falls and the like included). A death no
#   sent fight carries goes as an event of its own (death_send, `lone_death`).
#
# FIGHT_READER is this reader's rev: a fight's `rev` is FIGHT_READER *
# FIGHT_REV + the lines it holds, so a fight read again by a newer reader
# replaces the older reader's copy whatever its line count. A log read up to
# some offset by an older reader (its state has no `reader`, or a lower one)
# is read once more from its start for the fights alone (cl_reread), and a
# log that is gone from Logs/ from its kept copy (cl_reread_kept).
# 2: the fight's detail. 3: a fight stays open while its units still act on
# each other (fight_on), so a pull the older reader cut in two is one fight;
# its second half, an id no reader sends again, is left out by the server
# (wow_forever_coach.analysis.prep superseded). 4: what makes two fights comparable
# (owner, 2026-11-30: "keep per fight the important things"): the player's
# health and power at the pull and at the end, each creature's health at its
# first line and its power, the player's own pet (fight_state, fight_pets).
# 5: a cast's cost is not the unit's power (a health cost, a warrior's
# Overpower point: POWER_TYPES), and a Pet- unit is the pet over a totem.
# 6: the healing split (on the player, on its pet, the spells, its own
# shields' absorbs, its heals on itself between the fights and their power)
# and the damage of casts that hit 2 or more units at one instant
# (aoe_damage, AOE_INSTANT_S; a DoT tick only when the client tags it AOE).
# 7: the opener is something the player did (fight_act, fight_struck): a
# priest buffed with a druid's Thorns, hit before casting, opened with Thorns
# under 6. A damage shield's hits are their own spell row (`by` shield).
# 8: an enemy player or its pet that attacks the player is an attacker
# (attackers, attackers_peak): a battleground death read 0 attackers.
FIGHT_READER = 8
# One cast's hits on several units: Cleave's and Swipe's share a timestamp,
# a Multi-Shot volley's two hits were 52 ms and 222 ms apart on the owner's
# log (projectile travel): one cast within 0.25 s. A periodic tick counts only
# when the client tags its line AOE (the damage line's last column: AOE for
# Arcane Explosion, Consecration, Flamestrike and Volley ticks; ST for every
# one-target DoT, so a Shadow Word: Pain on 3 creatures is no area damage).
# A damage shield (Thorns hitting each attacker) is no cast: not counted.
AOE_INSTANT_S = 0.25
# A damage shield's or an on-hit proc's line comes with the strike it
# answers, or up to half a second later: on the owner's logs, of 1,802
# damage shield and Lightning Shield lines, 1,382 at the strike's instant
# and 1,800 within 0.5 s of it.
ANSWER_S = 0.5
FIGHT_REV = 1_000_000
CAST_LEAD_S = FIGHT_GAP_S
NEAR_S = 30.0
NEAR_MAX = 300
SEEN_S = 600.0
SEEN_MAX = 2000
DEATH_S = 10.0
AURA_LIST_S = 3.0  # a log that starts at a login lists the player's auras in its first lines
OWN = AFFIL_MINE | TYPE_PLAYER
CONTROL_PLAYER = 0x100
ZERO_GUID = "0000000000000000"
# The other lines read: event -> (first advanced column, columns in all).
CL_BLOCKS = {"SPELL_HEAL": (11, 35), "SPELL_PERIODIC_HEAL": (11, 35), "SPELL_CAST_SUCCESS": (11, 30),
             "ENVIRONMENTAL_DAMAGE": (8, 38)}
CL_AURAS = frozenset({"SPELL_AURA_APPLIED", "SPELL_AURA_REMOVED", "SPELL_AURA_REFRESH", "SPELL_AURA_APPLIED_DOSE",
                      "SPELL_AURA_REMOVED_DOSE"})
FIGHT_KEYS = frozenset({"end_time", "duration_s", "active_s", "zone", "damage", "damage_pet", "overkill",
                        "damage_taken", "hits", "kills", "kill_npcs", "dps_active", "dps_fight", "unparsed",
                        "target_level", "target_level_min", "target_level_max", "layout",
                        "spells", "opener", "taken", "absorbed", "heal_taken", "overheal_taken", "heal_done",
                        "overheal_done", "hp_low", "hp_low_max", "hp_low_time", "attackers", "attackers_peak",
                        "damage_others", "own_share", "others", "other_pets", "players", "creatures", "auras",
                        "auras_late", "auras_listed", "log_start", "deaths", "pvp", "pvp_outcome",
                        "names_dropped", "names_placeholder", "lone_death",
                        "hp_start", "hp_start_max", "power_type", "power_start", "power_start_max", "start_s",
                        "hp_end", "hp_end_max", "power_type_end", "power_end", "power_end_max", "end_s",
                        "pet_npc", "pet_kind", "pet_units", "pet_damage_taken", "pet_hp_start",
                        "pet_hp_start_max", "pet_hp_low", "pet_hp_end", "pet_hp_max", "pet_power_type",
                        "pet_power_start", "pet_power_start_max", "pet_died", "power2_type", "power2_start",
                        "power2_end", "power2_max", "finishers", "finisher_points",
                        "heal_self", "overheal_self", "heal_pet", "heal_spells", "absorb_own", "aoe_damage",
                        "heal_before", "overheal_before", "heal_before_cost"})
# The keys of a nested row, per list: /ingest keeps these only (otherplayers.FIGHT_ROWS, the same).
FIGHT_ROWS = {
    "spells": frozenset({"id", "name", "by", "damage", "overkill", "hits", "crits", "casts", "points"}),
    "opener": frozenset({"id", "name"}),
    "taken": frozenset({"kind", "npc", "name", "player", "spell", "spell_name", "damage", "hits"}),
    "creatures": frozenset({"npc", "name", "level", "hp_max", "hp_first", "power_type", "power_first", "power_max",
                            "first_s", "died_s", "damage", "damage_others", "others", "damage_to_me", "kill_by",
                            "kill_player"}),
    "players": frozenset({"player", "aff", "reaction", "side", "damage", "heal_to_me", "heal_from_me",
                          "damage_to_me", "damage_from_me", "hp_max", "died", "kill_by", "kill_player"}),
    "auras": frozenset({"id", "name", "on", "up_s"}),
    "auras_late": frozenset({"id", "name"}),
    "deaths": frozenset({"s", "last", "taken"}),
    "last": frozenset({"kind", "npc", "name", "player", "spell", "spell_name", "amount"}),
}
# An advanced block's power type: the client's own ids (Enum.PowerType).
# The block's power columns name the unit's power on most lines, and on a
# cast line the powers the cast COSTS, which are not always the unit's
# standing ones. Every shape the owner's logs show (5 logs, 28 Nov to 30 Nov
# 2026, every player's lines):
#   0 mana, 1 rage, 2 focus (a hunter's pet), 3 energy: the unit's power.
#   3|4 energy and combo points: a rogue's or a cat's cast that spends
#     points (Eviscerate 35|4, Ferocious Bite 35|5, Rip 30|3): a finisher.
#   4 alone: a cat's finisher costing no energy, points only (Rip 5|5).
#   1|4 rage and one combo point: a warrior's Overpower (50|1), the dodge
#     window the client keeps as a point. Not a finisher, and no combo points
#     on a warrior: points stand beside energy only.
#   -2: a health cost (Bloodrage, Health Funnel, a self-damage buff). Health
#     is no power: the block says nothing about the unit's power.
# Creatures write 1 rage or 3 energy at 0 of 0 for no power at all (the
# prep reads a 0 max as no power).
POWER_TYPES = {0: "mana", 1: "rage", 2: "focus", 3: "energy", 4: "combo_points"}
POINTS_BESIDE = ("energy",)  # the standing power combo points go with


def _flags(v: str) -> int:
    try:
        return int(v, 16)
    except ValueError:
        return 0


def cl_layout(cols: list[str]) -> int | None:
    """The advanced parameters' count a COMBAT_LOG_VERSION line declares
    ("22,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,..."), None for a layout no
    real log has shown."""
    head = dict(zip(cols[1::2], cols[2::2], strict=False))
    return CL_LAYOUTS.get((cols[0] if cols else "", head.get("ADVANCED_LOG_ENABLED", "")))


def cl_damage(event: str, cols: list[str], advanced: int | None) -> tuple[int, int, str, int | None] | None:
    """(amount, overkill, unit, level) of a damage line in the layout the log
    declared: `unit` the advanced parameters' GUID, `level` their last (a
    creature's level; nothing for a player). None for a line that doesn't
    have that layout's columns, or a layout not known."""
    if advanced is None:
        return None
    base = CL_DAMAGE[event]
    at = base + advanced
    if len(cols) != at + (10 if base == 8 else 11) or not CL_GUID.match(cols[base]):
        return None
    try:
        amount, overkill, level = int(cols[at]), int(cols[at + 2]), int(cols[at - 1])
    except ValueError:
        return None
    if amount < 0 or amount > 10_000_000:
        return None
    return amount, max(0, min(overkill, amount)), cols[base], level if 1 <= level <= 99 else None


def cl_power(cols: list[str], at: int) -> list | None:
    """The powers of an advanced block that starts at column `at`: one
    [type, power, max power, the line's cost] per type it states (POWER_TYPES;
    a rogue's or a cat's energy and combo points: "3|4", "100|4", "100|5",
    "35|4", a finisher spending 4 points), None when they don't read."""
    try:
        parts = [cols[at + i].split("|") for i in (10, 11, 12, 13)]
        rows = [[POWER_TYPES.get(int(k), "other"), int(n), int(m), int(c)] for k, n, m, c in zip(*parts, strict=True)
                if int(k) >= 0]  # a negative type is a health cost, no power
    except (ValueError, IndexError):
        return None
    return rows if rows and all(0 <= r[1] <= max(r[2], 0) for r in rows) else None


def cl_keep(old: list | None, new: list | None) -> list | None:
    """A unit's powers after a block (cl_power): its main power, the block's
    else the last one known (a health cost or a points-only cost doesn't
    state it), then its combo points, only beside energy (POINTS_BESIDE: a
    warrior's Overpower point is no standing power)."""
    if not new:
        return old

    def pick(kind: bool) -> list | None:
        return next((r for rows in (new, old or []) for r in rows if (r[0] == "combo_points") == kind), None)

    main, points = pick(False), pick(True)
    if main and main[0] not in POINTS_BESIDE:
        points = None
    return [r for r in (main, points) if r] or None


def cl_finisher(power: list | None) -> int:
    """The combo points a cast spends as a finisher: a points cost alone or
    beside energy (a rogue's, a cat's); 0 beside any other power (a warrior's
    Overpower spends rage and its dodge point)."""
    if not power or any(r[0] not in ("combo_points", *POINTS_BESIDE) for r in power):
        return 0
    return sum(r[3] for r in power if r[0] == "combo_points" and r[3] > 0)


def cl_unit(cols: list[str], at: int, advanced: int | None) -> tuple[str, str, int, int, list | None] | None:
    """(unit, owner, health, max health, power) of an advanced block that
    starts at column `at`: the unit it describes, its owner's GUID (a pet's;
    zeros otherwise), its power (cl_power), None when the columns aren't a
    block's."""
    if advanced is None or len(cols) < at + advanced or not CL_GUID.match(cols[at]):
        return None
    try:
        hp, top = int(cols[at + 2]), int(cols[at + 3])
    except ValueError:
        return None
    return (cols[at], cols[at + 1], hp, top, cl_power(cols, at)) if 0 <= hp <= top and top > 0 else None


def fight_grew(f: dict) -> None:
    """A line went into the fight: it is (again) to be sent, and its rev,
    the lines it holds, says which of two copies of it is the more complete
    (the server keeps the highest rev of a source_id, docs/contract.md)."""
    f["sent"], f["rev"] = False, f.get("rev", 0) + 1


def _token(guid: str, flags: int) -> str:
    """Who a source is, in the state: a player's or a pet's own GUID (the
    owner is looked up when the fight is sent), `npc` for anything else."""
    return guid if guid.startswith("Player-") or flags & CONTROL_PLAYER or guid.startswith("Pet-") else "npc"


def fight_seen(x: dict, cols: list[str], src: int, dst: int, t: float) -> None:
    """The other players this line names, by GUID (their name as the log
    writes it and their flags), on the PC only: a fight names its players
    from here. Forgotten after SEEN_S seconds without a line."""
    who = x.setdefault("who", {})
    for guid, name, flags in ((cols[0], cols[1], src), (cols[4], cols[5], dst)):
        if guid.startswith("Player-") and not flags & AFFIL_MINE:
            who[guid] = [name, flags, t]
    if x.get("tick") != (tick := int(t // 60)):
        x["tick"] = tick
        for k in [k for k, v in who.items() if t - v[2] > SEEN_S]:
            del who[k]
        for k in list(who)[:max(0, len(who) - SEEN_MAX)]:
            del who[k]
        owners = x.get("owners") or {}
        for k in [k for k, v in owners.items() if t - v[1] > SEEN_S]:
            del owners[k]
        near = x.get("near") or {}
        for k in [k for k, v in near.items() if t - v[0] > NEAR_S]:
            del near[k]
        casts = x.get("casts") or []
        casts[:] = [c for c in casts if t - c[0] <= CAST_LEAD_S]


def fight_block(f: dict | None, x: dict, block, cols: list[str], src: int, dst: int, t: float,
                took: int = 0) -> bool:
    """What an advanced block says: a pet's owner (kept on the PC); the
    player's health and power, kept on the PC as the last seen (x["me"]: the
    pull's, when a fight opens within CAST_LEAD_S of it); and with a fight
    open the player's lowest health, first and last state, a creature's
    health at its first line, its power and max health, an opponent's max
    health. `took`: the damage of a damage line onto the block's unit: the
    block is written after it lands, so the unit's health before the line
    is its health plus that. True when the fight took something from it."""
    if block is None:
        return False
    unit, owner, hp, top, power = block
    if owner != ZERO_GUID and owner.startswith("Player-"):
        x.setdefault("owners", {})[unit] = [owner, t]
    before = min(top, hp + took) if unit == cols[4] else hp
    mine = (unit == cols[0] and src & OWN == OWN) or (unit == cols[4] and dst & OWN == OWN)
    if mine:
        power = cl_keep((x.get("me") or [None] * 4)[3], power)
        x["me"] = [t, hp, top, power]
    pet = (unit == cols[0] and _own_unit(src)) or (unit == cols[4] and _own_unit(dst))
    if pet:
        seen = x.setdefault("pets", {})
        power = cl_keep((seen.pop(unit, None) or [None] * 4)[3], power)
        seen[unit] = [t, hp, top, power]
        for k in list(seen)[:max(0, len(seen) - 8)]:
            del seen[k]
    if f is None:
        return False
    if pet:
        p = fight_pet(f, x, unit, cols[1] if unit == cols[0] else cols[5], t)
        p["s0"] = p["s0"] or [t, before, top, power]
        p["s1"] = [t, hp, top, power]
        p["lo"] = hp if p["lo"] is None else min(p["lo"], hp)
        return True
    if mine:
        if f["hp"] is None or hp < f["hp"][0]:
            f["hp"] = [hp, top, t]
        if f["me0"] is None:
            f["me0"] = [t, before, top, power]
        f["me1"] = [t, hp, top, power]
        return True
    u = f["u"].get(unit)
    if u is None:
        return False
    grew = "h0" not in u or u.get("hp") != top
    u.setdefault("h0", before)
    u.setdefault("pw", power)
    u["hp"] = top
    return grew


def _own_unit(flags: int) -> bool:
    """A unit of the player's that is not the player: a pet, a guardian, a
    totem, a charmed creature (the log's flags: affiliation mine, type not
    player)."""
    return bool(flags & AFFIL_MINE) and flags & TYPE_MASK != TYPE_PLAYER


def fight_pet(f: dict, x: dict, guid: str, name: str, t: float) -> dict:
    """The fight's record of one of the player's own units, by GUID, on the
    PC only: damage dealt and taken, its state at the pull (its last line
    before, CAST_LEAD_S at most, else its first in the fight), its last, its
    lowest health, its death."""
    p = f["pets"].get(guid)
    if p is None:
        before = (x.get("pets") or {}).get(guid)
        p = f["pets"][guid] = {"n": name, "d": 0, "tk": 0, "lo": None, "s1": None, "died": False,
                               "s0": before if before and t - before[0] <= CAST_LEAD_S else None}
    return p


def fight_unit(f: dict, x: dict, guid: str, name: str, flags: int) -> dict:
    """The fight's record of a unit the player fights (a creature, a player, a
    player's pet or guardian: `pc`), by GUID, on the PC only. What others
    did to it in the NEAR_S seconds before comes with it."""
    u = f["u"].get(guid)
    if u is None:
        u = f["u"][guid] = {"n": name, "d": 0, "o": 0, "tk": 0, "by": {}}
        if not CL_MOB.fullmatch(guid) or flags & CONTROL_PLAYER:
            u["pc"] = 1
        near = (x.get("near") or {}).pop(guid, None)
        if near:
            u["o"], u["by"] = near[1], near[2]
    return u


def fight_player(f: dict, x: dict, guid: str) -> dict:
    """The fight's record of another player, by GUID: the name and flags the
    log gave them last."""
    p = f["pl"].get(guid)
    seen = (x.get("who") or {}).get(guid)
    if p is None:
        p = f["pl"][guid] = {"n": None, "fl": 0}
    if seen:
        p["n"], p["fl"] = seen[0], seen[1]
    return p


def fight_casts(f: dict, x: dict, upto: float) -> None:
    """The player's casts not yet in a fight, up to `upto`, into this one: those from
    CAST_LEAD_S before its first damage on."""
    keep = []
    for c in x.get("casts") or []:
        t, spell, name, hostile, points = c[:5]
        if t > upto:
            keep.append(c)
        elif t >= f["start"] - CAST_LEAD_S:
            s = f["sp"].setdefault(f"m{spell}", [name, 0, 0, 0, 0, 0, 0])
            s[5] += 1
            if points:
                s[6] += points
                fin = f.setdefault("fin", [0, 0])
                fin[0], fin[1] = fin[0] + 1, fin[1] + points
            if hostile and f["op"] is None:
                f["op"] = [spell, name]
            if len(c) > 5 and c[5]:
                f["aim"] = 1  # a cast with no target (a trap, Consecration, Volley): its damage has other ids
            fight_grew(f)
    x["casts"] = keep


def fight_aura(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float) -> None:
    """An aura on the player (any source) or by the player on another unit: when it went
    up and down. One the log first mentions by a refresh, a dose or its
    removal was up since the log began (x["seg"])."""
    if len(cols) < 12:
        return
    if dst & OWN == OWN:
        on = "S"
    elif src & OWN == OWN and not dst & AFFIL_MINE:
        on = cols[4]
    else:
        return
    auras = x.setdefault("auras", {})
    key = f"{on}|{cols[8]}"
    if on == "S" and event == "SPELL_AURA_APPLIED" and t - x.get("seg", t - AURA_LIST_S - 1) <= AURA_LIST_S:
        x["listed"] = 1
    if key not in auras:
        if event != "SPELL_AURA_APPLIED":
            since = x.get("seg", t)
            if on == "S":
                (f["late"] if f else x.setdefault("late", [])).append([cols[8], cols[9]])
                if f:
                    fight_grew(f)
        else:
            since = t
        auras[key] = [cols[9], since]
        for k in list(auras)[:max(0, len(auras) - NEAR_MAX)]:
            del auras[k]
    if event == "SPELL_AURA_REMOVED":
        name, since = auras.pop(key)
        if f:
            f["au"].append([on, cols[8], name, since, t])
            fight_grew(f)


def fight_hit(x: dict, hit: list) -> None:
    """A hit on the player, kept DEATH_S seconds whether a fight is open or
    not: what a death says hit the player before it."""
    x["rc"] = [h for h in x.get("rc") or [] if hit[0] - h[0] <= DEATH_S] + [hit]


def fight_on(f: dict, guid: str, t: float) -> None:
    """A line at `t` between the player and the unit `guid` that is no
    damage: when that unit is one of the fight's and not dead, the fight is
    still on at `t` (the rule in the header). Its end stays the last damage."""
    u = f["u"].get(guid)
    if u is not None and "t1" not in u:
        f["live"] = t


def fight_open(fs: dict, x: dict, char: str | None, t: float) -> dict:
    f = fs["fight"] = {"char": char, "start": t, "end": t, "zone": fs.get("zone"), "layout": fs.get("layout"),
                       "damage": 0,
                       "damage_pet": 0, "overkill": 0, "taken": 0, "hits": 0, "active": 0.0, "last_hit": None,
                       "unparsed": 0, "mobs": {}, "kills": {}, "levels": {},
                       # the detail: units fought, spells, damage taken, other players, closed auras, the last
                       # seconds' hits on the player, the player's deaths, the lowest health, the opener
                       "u": {}, "sp": {}, "tk": {}, "pl": {}, "au": [], "dth": [], "late": x.pop("late", []),
                       "abs": 0, "ht": 0, "oht": 0, "hd": 0, "ohd": 0, "hp": None, "op": None,
                       # the player's state: at the pull (the last line before it, CAST_LEAD_S at most), then
                       # the last line of the fight that describes the player
                       "me0": me if (me := x.get("me")) and t - me[0] <= CAST_LEAD_S else None, "me1": None,
                       "pets": {}, "gap": fight_gap(x)}
    return f


def fight_gap(x: dict) -> list:
    """The player's heals on itself since the last fight: [effective, overheal,
    the power its healing casts cost], then forgotten."""
    g = x.pop("gap", None) or [0, 0]
    spent = x.pop("gap_cast", None) or {}
    healed = set(x.pop("gap_heal_spells", None) or [])
    return [g[0], g[1], sum(c for s, c in spent.items() if s in healed)]


def fight_aoe(f: dict, spell: str | None = None, unit: str = "", n: int = 0, t: float = 0.0) -> None:
    """An own hit of `spell` on `unit` at `t`: with the spell's last instant
    when within AOE_INSTANT_S of it, else that instant is done (its damage
    counts in aoe_damage when it hit 2 or more units). No spell: every
    instant is done (the fight is sent)."""
    inst = f.setdefault("inst", {})
    for k in [k for k, v in inst.items() if spell is None or (k == spell and t - v[0] > AOE_INSTANT_S)]:
        v = inst.pop(k)
        if len(v[1]) >= 2:
            f["aoe"] = f.get("aoe", 0) + v[2]
    if spell is None:
        return
    v = inst.setdefault(spell, [t, [], 0])
    if unit not in v[1]:
        v[1].append(unit)
    v[2] += n


def fight_upgrade(f: dict, x: dict) -> None:
    """A fight left open in the state by a shipper before FIGHT_READER 4: the
    keys that reader added, empty, so it closes and sends as a newer one."""
    f.update(me0=None, me1=None, pets={})
    for sp in f.get("sp", {}).values():
        sp.extend([0] * (7 - len(sp)))
    x["casts"] = [c if len(c) >= 5 else [*c, 0] for c in x.get("casts") or []]


def fight_line(fs: dict, char: str | None, event: str, cols: list[str], t: float, out: Out,
               known: frozenset | set = frozenset(), realm: str | None = None) -> None:
    """One combat log line into the open fight (fs["fight"]), closing and
    sending it first when the gap ran out. `known` and `realm`: the account's
    characters and the realm the log writes after them, which name the other
    players of a fight as the sightings do (cl_player)."""
    f = fs.get("fight")
    if f and "pets" not in f:
        fight_upgrade(f, fs.get("x") or {})
    if f and (t - max(f["end"], f.get("live", 0)) > FIGHT_GAP_S or event == "COMBAT_LOG_VERSION"
              or (f["char"] and char != f["char"])):
        fight_close(fs, out, known, realm)
        f = None
    if event == "COMBAT_LOG_VERSION":
        fs["advanced"] = cl_layout(cols)
        fs["layout"] = ",".join(cols[:3])
        fs["x"] = {"seg": t}  # a new log: nothing known of the auras, the pets or who is around
        return
    if not cl_standard(cols):
        return
    x = fs.setdefault("x", {})
    src, dst = _flags(cols[2]), _flags(cols[6])
    fight_seen(x, cols, src, dst, t)
    fight_struck(x, event, cols, src, dst, t)
    if event == "UNIT_DIED":
        if f is None and dst & OWN == OWN and char:  # no fight open: the gap ran out, or nothing but a fall
            lone = fight_open({"zone": fs.get("zone")}, {}, char, t)
            lone["dth"].append([t, [h for h in x.get("rc") or [] if t - h[0] <= DEATH_S]])
            death_send(lone, x, out, known, realm)
        fight_died(f, x, cols, dst, t)
    elif event in CL_DAMAGE:
        fight_damage(fs, f, x, char, event, cols, src, dst, t)
    elif fs.get("advanced") is not None:
        fight_other(f, x, event, cols, src, dst, t, fs["advanced"])


def fight_died(f: dict | None, x: dict, cols: list[str], dst: int, t: float) -> None:
    """A unit died: a creature of the fight is a kill of it, whoever landed
    the blow; the player's own death is kept with what hit the player last."""
    guid = cols[4]
    (x.get("near") or {}).pop(guid, None)
    auras = x.get("auras") or {}
    for key in [k for k in auras if k.startswith(guid + "|")]:
        name, since = auras.pop(key)
        if f:
            f["au"].append([guid, key.rpartition("|")[2], name, since, t])
    if not f:
        return
    grew = False
    if f["mobs"].get(guid) == 1:
        npc = CL_MOB.fullmatch(guid)[1]
        f["mobs"][guid] = 2
        f["kills"][npc] = f["kills"].get(npc, 0) + 1
        grew = True
    u = f["u"].get(guid)
    if u is not None and "t1" not in u:
        u["t1"] = t
        grew = True
    if dst & OWN == OWN:
        f["dth"].append([t, [h for h in x.get("rc") or [] if t - h[0] <= DEATH_S]])
        grew = True
    if _own_unit(dst) and guid in f["pets"]:
        f["pets"][guid]["died"] = True
        grew = True
    if grew:
        fight_grew(f)


def _swing_landed(f: dict | None, x: dict, cols: list[str], src: int, dst: int, t: float, advanced: int | None,
                  dealt: bool, taken: bool) -> None:
    """SWING_DAMAGE_LANDED: an own swing's target level (its damage is the
    SWING_DAMAGE's), and the state of the units it names."""
    event = "SWING_DAMAGE_LANDED"
    d = cl_damage(event, cols, advanced) if f and (dealt or taken) else None
    grew = False
    if d and dealt and d[3] and d[2] == cols[4] and CL_MOB.fullmatch(d[2]):
        f["levels"][str(d[3])] = f["levels"].get(str(d[3]), 0) + d[0] - d[1]
        if cols[4] in f["u"]:
            f["u"][cols[4]]["lv"] = d[3]
        grew = True
    if f and not dealt and not taken and _own_unit(dst) and not src & AFFIL_MINE:  # onto his pet: its state
        d = cl_damage(event, cols, advanced)
        grew = fight_block(f, x, cl_unit(cols, 8, advanced), cols, src, dst, t, d[0] - d[1] if d else 0)
    if f and (dealt or taken) and fight_block(f, x, cl_unit(cols, 8, advanced), cols, src, dst, t,
                                              d[0] - d[1] if d else 0):
        grew = True
    if grew:
        fight_grew(f)


def _onto_pet(f: dict, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
              advanced: int | None) -> None:
    """Someone's damage onto the player's pet: its part of what was taken."""
    d = cl_damage(event, cols, advanced)
    if d is not None:
        p = fight_pet(f, x, cols[4], cols[5], t)
        p["tk"] += d[0] - d[1]
        fight_block(f, x, cl_unit(cols, CL_DAMAGE[event], advanced), cols, src, dst, t, d[0] - d[1])
        fight_on(f, cols[0], t)
        fight_grew(f)


def _others_on_unit(f: dict, x: dict, u: dict, event: str, cols: list[str], token: str, d: tuple,
                    advanced: int | None) -> None:
    """Someone else's damage on a unit of the fight."""
    u["o"] += d[0] - d[1]
    u["by"][token] = u["by"].get(token, 0) + d[0] - d[1]
    if cols[CL_DAMAGE[event] + advanced + 2] != "-1":
        u["kb"] = token
    if token.startswith("Player-"):
        fight_player(f, x, token)
    if d[3] and d[2] == cols[4]:
        u["lv"] = d[3]
    fight_grew(f)


def _near(x: dict, cols: list[str], token: str, d: tuple, t: float) -> None:
    """Damage on a creature the player may fight next: kept NEAR_S seconds,
    the newest NEAR_MAX."""
    near = x.setdefault("near", {})
    n = near.get(cols[4]) or [t, 0, {}]
    n[0], n[1] = t, n[1] + d[0] - d[1]
    n[2][token] = n[2].get(token, 0) + d[0] - d[1]
    near.pop(cols[4], None)
    near[cols[4]] = n
    for k in list(near)[:max(0, len(near) - NEAR_MAX)]:
        del near[k]


def _others_damage(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                   advanced: int | None) -> None:
    """A damage line neither dealt nor taken by the player."""
    if f and _own_unit(dst) and not src & AFFIL_MINE:
        _onto_pet(f, x, event, cols, src, dst, t, advanced)
        return
    if src & AFFIL_MINE or dst & AFFIL_MINE:
        return  # onto one of the player's own units
    d = cl_damage(event, cols, advanced)
    if d is None:
        return
    token = _token(cols[0], src)
    u = f["u"].get(cols[4]) if f else None
    fight_block(f if u is not None else None, x, cl_unit(cols, CL_DAMAGE[event], advanced), cols, src, dst, t,
                d[0] - d[1])
    if u is not None:
        _others_on_unit(f, x, u, event, cols, token, d, advanced)
    elif CL_MOB.fullmatch(cols[4]):
        _near(x, cols, token, d, t)


def _own_line(fs: dict, f: dict | None, x: dict, char: str | None, t: float) -> dict:
    """The fight a line of the player's own opens or extends."""
    if f is None:
        f = fight_open(fs, x, char, t)
    # A pet's line can open a fight before a line names the player (several
    # characters on the account): the fight is the next one named's.
    f["char"] = f["char"] or char
    f["end"] = t
    fight_grew(f)
    fight_casts(f, x, t)
    return f


def _hit_counted(fs: dict, f: dict, cols: list[str], t: float, dealt: bool) -> None:
    fs["damage_lines"] = fs.get("damage_lines", 0) + 1
    if dealt:
        f["hits"] += 1
        if f["last_hit"] is not None:
            f["active"] += min(t - f["last_hit"], FIGHT_PAUSE_S)
        f["last_hit"] = t
        if CL_MOB.fullmatch(cols[4]) and cols[4] not in f["mobs"]:
            f["mobs"][cols[4]] = 1  # a creature's GUID, kept in the state only until the fight closes


def _damage_taken(f: dict, x: dict, cols: list[str], src: int, dst: int, t: float, d: tuple, spell: str,
                  name: str, block) -> None:
    amount, overkill, unit, level = d
    f["taken"] += amount - overkill
    u = fight_unit(f, x, cols[0], cols[1], src)
    u["tk"] += amount - overkill
    u.setdefault("a0", t)
    u["a1"] = t
    if level and unit == cols[0] and CL_MOB.fullmatch(unit):
        u["lv"] = level
    if cols[0].startswith("Player-"):
        fight_player(f, x, cols[0])
    m = None if "pc" in u else CL_MOB.fullmatch(cols[0])
    k = f"{'c' + m[1] if m else cols[0]}|{spell}"
    s = f["tk"].setdefault(k, [cols[1] if m else None, name, 0, 0])
    s[2] += amount - overkill
    s[3] += 1
    fight_hit(x, [t, "c" + m[1] if m else cols[0], cols[1] if m else None, spell, name, amount - overkill])
    fight_block(f, x, block, cols, src, dst, t, amount - overkill)


def _damage_dealt(f: dict, x: dict, event: str, cols: list[str], src: int, dst: int, t: float, d: tuple,
                  spell: str, name: str, block, advanced: int | None) -> None:
    amount, overkill, unit, level = d
    base = CL_DAMAGE[event]
    f["damage"] += amount - overkill
    f["overkill"] += overkill
    own = src & TYPE_MASK == TYPE_PLAYER
    if not own:
        f["damage_pet"] += amount - overkill
        fight_pet(f, x, cols[0], cols[1], t)["d"] += amount - overkill
    if level and unit == cols[4] and CL_MOB.fullmatch(unit):
        f["levels"][str(level)] = f["levels"].get(str(level), 0) + amount - overkill
    u = fight_unit(f, x, cols[4], cols[5], dst)
    u["d"] += amount - overkill
    u.setdefault("t0", t)
    if level and unit == cols[4] and CL_MOB.fullmatch(unit):
        u["lv"] = level
    if cols[base + advanced + 2] != "-1":
        u["kb"] = "me" if own else "pet"
    if cols[4].startswith("Player-"):
        fight_player(f, x, cols[4])
    # A damage shield's hit (Thorns, Retribution Aura, Spiked Shell: an aura
    # on the player or a pet that hits whoever strikes it) is its own row,
    # apart from what the player cast or swung: `by` shield.
    key = "s" if event == "DAMAGE_SHIELD" else "m" if own else "p"
    s = f["sp"].setdefault(f"{key}{spell}", [name, 0, 0, 0, 0, 0, 0])
    s[1] += amount - overkill
    s[2] += overkill
    s[3] += 1
    s[4] += cols[base + advanced + 7] == "1"
    if own and (event in ("SPELL_DAMAGE", "RANGE_DAMAGE") or event == "SPELL_PERIODIC_DAMAGE" and cols[-1] == "AOE"):
        fight_aoe(f, spell, cols[4], amount - overkill, t)
    if own and f["op"] is None and fight_act(f, x, event, spell, cols[4], t):
        f["op"] = [spell, name]
    fight_block(f, x, block, cols, src, dst, t, amount - overkill)


def fight_damage(fs: dict, f: dict | None, x: dict, char: str | None, event: str, cols: list[str],
                 src: int, dst: int, t: float) -> None:
    """A damage line: the player's own (dealt by the player or a pet, or taken)
    opens or extends the fight; anyone else's onto a unit of the fight is the
    others' part of it."""
    advanced = fs.get("advanced")
    dealt = bool(src & AFFIL_MINE) and not dst & AFFIL_MINE
    taken = (dst & OWN) == OWN and not src & AFFIL_MINE
    if event == "SWING_DAMAGE_LANDED":
        _swing_landed(f, x, cols, src, dst, t, advanced, dealt, taken)
        return
    if not (dealt or taken):
        _others_damage(f, x, event, cols, src, dst, t, advanced)
        return
    f = _own_line(fs, f, x, char, t)
    d = cl_damage(event, cols, advanced)
    _hit_counted(fs, f, cols, t, dealt)
    if d is None:
        f["unparsed"] += 1
        fs["unparsed"] = fs.get("unparsed", 0) + 1
        return
    base = CL_DAMAGE[event]
    spell, name = (cols[8], cols[9]) if base == 11 else ("0", "Melee")
    block = cl_unit(cols, base, advanced)
    if taken:
        _damage_taken(f, x, cols, src, dst, t, d, spell, name, block)
    else:
        _damage_dealt(f, x, event, cols, src, dst, t, d, spell, name, block, advanced)


def fight_act(f: dict, x: dict, event: str, spell: str, unit: str, t: float) -> bool:
    """An own damage line that is something the player did: a swing, a
    shot, a spell the player cast in this fight (a SPELL_CAST_SUCCESS read
    into it, fight_casts), or, after a cast with no target in the fight's
    cast window (a trap, Consecration, Volley: their hits carry other spell
    ids), a spell hit that answers no strike. An answer is a hit on a unit
    that struck the player in the ANSWER_S before (fight_struck): a damage
    shield, Lightning Shield, an on-hit proc. Never a DAMAGE_SHIELD line,
    nor a proc of the player's own swing (the swing's line comes first),
    nor a spell cast before the window."""
    if event in ("SWING_DAMAGE", "RANGE_DAMAGE"):
        return True
    if event not in ("SPELL_DAMAGE", "SPELL_PERIODIC_DAMAGE"):
        return False
    if (f["sp"].get(f"m{spell}") or [0] * 6)[5] > 0:
        return True
    struck = (x.get("struck") or {}).get(unit)
    return bool(f.get("aim")) and not (struck is not None and 0 <= t - struck <= ANSWER_S)


def fight_struck(x: dict, event: str, cols: list[str], src: int, dst: int, t: float) -> None:
    """A unit's attack on the player (a hit or a miss), kept ANSWER_S: what
    a damage shield or an on-hit proc answers (fight_act)."""
    if dst & OWN == OWN and not src & AFFIL_MINE and not event.startswith("DAMAGE_SHIELD") and (
            event in CL_DAMAGE or event == "SWING_DAMAGE_LANDED" or event.endswith("_MISSED")):
        struck = x.setdefault("struck", {})
        struck.pop(cols[0], None)
        struck[cols[0]] = t
        for k in [k for k, v in struck.items() if t - v > ANSWER_S]:
            del struck[k]


def _own_cast(f: dict | None, x: dict, cols: list[str], src: int, dst: int, t: float, at: int) -> None:
    """SPELL_CAST_SUCCESS by the player: the cast, and between fights what
    each spell cost, for the heals on the player (fight_gap)."""
    if src & OWN != OWN:
        return
    hostile = cols[4] != ZERO_GUID and not dst & AFFIL_MINE and bool(dst & 0x60)
    # a finisher: a cast whose cost spends combo points (the block's own cost column, cl_finisher)
    points = cl_finisher(cl_power(cols, at))
    x.setdefault("casts", []).append([t, cols[8], cols[9], hostile, points, cols[4] == ZERO_GUID])
    if f:
        fight_on(f, cols[4], t)
    else:
        main = next((r for r in cl_power(cols, at) or [] if r[0] != "combo_points"), None)
        spent = x.setdefault("gap_cast", {})
        spent[cols[8]] = spent.get(cols[8], 0) + (main[3] if main else 0)


def _heal_amounts(cols: list[str]) -> tuple[int, int] | None:
    """(healed, overhealed) of a heal line, None when its columns aren't numbers."""
    try:
        over = max(0, int(cols[32]))
        return max(0, int(cols[30]) - over), over
    except ValueError:
        return None


def _gap_heal(x: dict, heal: int, over: int, spell: str) -> None:
    """A heal on the player between fights."""
    g = x.setdefault("gap", [0, 0])
    g[0] += heal
    g[1] += over
    if spell not in (hs := x.setdefault("gap_heal_spells", [])):
        hs.append(spell)


def _fight_heal(f: dict, x: dict, cols: list[str], src: int, dst: int, heal: int, over: int) -> bool:
    """A heal during the fight, by or on the player; True when it grew the fight."""
    grew = False
    if src & OWN == OWN:
        if dst & OWN == OWN:
            f["hs"] = f.get("hs", 0) + heal
            f["ohs"] = f.get("ohs", 0) + over
        elif _own_unit(dst):
            f["hpet"] = f.get("hpet", 0) + heal
        if cols[8] not in (hsp := f.setdefault("hsp", [])):
            hsp.append(cols[8])
    if dst & OWN == OWN:
        f["ht"] += heal
        f["oht"] += over
        grew = True
        if cols[0].startswith("Player-") and not src & AFFIL_MINE:
            p = fight_player(f, x, cols[0])
            p["h2"] = p.get("h2", 0) + heal
    if src & OWN == OWN:
        f["hd"] += heal
        f["ohd"] += over
        grew = True
        if cols[4].startswith("Player-") and not dst & AFFIL_MINE:
            p = fight_player(f, x, cols[4])
            p["hf"] = p.get("hf", 0) + heal
    return grew


def _block_line(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                advanced: int, at: tuple[int, int]) -> None:
    """A line with an advanced block (CL_BLOCKS): a cast, a fall, a heal."""
    if len(cols) != at[1]:
        return
    grew = fight_block(f, x, cl_unit(cols, at[0], advanced), cols, src, dst, t)
    if event == "SPELL_CAST_SUCCESS":
        _own_cast(f, x, cols, src, dst, t, at[0])
    elif event == "ENVIRONMENTAL_DAMAGE":
        if dst & OWN == OWN and cols[28].isdigit():  # a fall opens no fight, and can still end the player
            fight_hit(x, [t, "env", cols[27], "0", cols[27], int(cols[28])])
            grew = f is not None
    elif f or src & OWN == OWN and dst & OWN == OWN:  # a heal: in the fight, or on the player between fights
        amounts = _heal_amounts(cols)
        if amounts is None:
            return
        if f:
            grew = _fight_heal(f, x, cols, src, dst, *amounts) or grew
        else:
            _gap_heal(x, *amounts, cols[8])
    if grew and f:
        fight_grew(f)


def _absorbed(f: dict, cols: list[str], dst: int, foe: str | None, t: float) -> None:
    if dst & OWN == OWN and len(cols) in (18, 21) and cols[-3].isdigit():
        f["abs"] += int(cols[-3])
        fight_grew(f)
    if len(cols) in (18, 21) and cols[-3].isdigit() and _flags(cols[-8]) & OWN == OWN:
        f["ao"] = f.get("ao", 0) + int(cols[-3])  # the player's own shield, on anyone
        fight_grew(f)
    if foe:
        fight_on(f, foe, t)


def _missed(f: dict, x: dict, cols: list[str], src: int, dst: int, foe: str | None, t: float) -> None:
    if dst & OWN == OWN and not src & AFFIL_MINE:
        u = fight_unit(f, x, cols[0], cols[1], src)  # an attack that did no damage is still an attacker
        u.setdefault("a0", t)
        u["a1"] = t
        if cols[0].startswith("Player-"):
            fight_player(f, x, cols[0])
        fight_grew(f)
    if foe and "EVADE" not in cols[8:12]:
        fight_on(f, foe, t)


def _foe(cols: list[str], src: int, dst: int) -> str | None:
    """The other unit of a line between the player's side and one that isn't."""
    if dst & OWN == OWN and not src & AFFIL_MINE:
        return cols[0]
    return cols[4] if src & AFFIL_MINE and not dst & AFFIL_MINE else None


def _party_kill(f: dict, cols: list[str], src: int) -> None:
    u = f["u"].get(cols[4])
    if u is not None:
        u["pk"] = ("me" if src & TYPE_MASK == TYPE_PLAYER else "pet") if src & AFFIL_MINE else _token(cols[0], src)
        fight_grew(f)


def fight_other(f: dict | None, x: dict, event: str, cols: list[str], src: int, dst: int, t: float,
                advanced: int) -> None:
    """The lines that are no damage: heals, absorbs, casts, auras, misses,
    PARTY_KILL, a summon's owner, a fall. `foe`: the other unit of a line
    between the player's side and one that isn't (fight_on)."""
    foe = _foe(cols, src, dst)
    at = CL_BLOCKS.get(event)
    if at:
        _block_line(f, x, event, cols, src, dst, t, advanced, at)
    elif event in CL_AURAS:
        fight_aura(f, x, event, cols, src, dst, t)
        if f and foe and len(cols) > 11 and cols[11] == "DEBUFF" and not event.startswith("SPELL_AURA_REMOVED"):
            fight_on(f, foe, t)
    elif event == "SPELL_SUMMON":
        if cols[0].startswith("Player-") and not src & AFFIL_MINE:
            x.setdefault("owners", {})[cols[4]] = [cols[0], t]
    elif not f:
        return
    elif event == "SPELL_ABSORBED":
        _absorbed(f, cols, dst, foe, t)
    elif event == "PARTY_KILL":
        _party_kill(f, cols, src)
    elif event.endswith("_MISSED"):
        _missed(f, x, cols, src, dst, foe, t)


def fight_state(f: dict) -> dict:
    """The player's health and power at the pull (`_start`) and at the
    fight's last line that describes the player (`_end`), each with when, in
    seconds from the fight's start (`start_s` below 0: a line before the
    first damage). Nothing when no line of the fight described the player."""
    out: dict = {}
    for key, at in (("start", f.get("me0")), ("end", f.get("me1"))):
        if not at:
            continue
        t, hp, top, power = at
        out.update({f"hp_{key}": hp, f"hp_{key}_max": top, f"{key}_s": round(t - f["start"], 3)})
        if power:
            first = power[0]
            out.update({"power_type" if key == "start" else "power_type_end": first[0], f"power_{key}": first[1],
                        f"power_{key}_max": first[2]})
        if power and len(power) > 1:  # a second power: combo points beside energy
            out.update({"power2_type": power[1][0], f"power2_{key}": power[1][1], "power2_max": power[1][2]})
    if f.get("fin"):
        out.update(finishers=f["fin"][0], finisher_points=f["fin"][1])
    return out


def fight_pets(f: dict) -> dict:
    """The player's own pet in the fight: a Pet- unit before any other (a
    hunter's or warlock's pet over a totem), then the most damage dealt and
    taken, what it is
    (`pet_kind`: pet, a Pet- GUID; guardian, any other owned unit), its
    state at the pull and at its last line, its lowest health, its death;
    and all own units' damage taken. Nothing when no own unit acted."""
    pets = f.get("pets") or {}
    if not pets:
        return {}
    guid, p = max(pets.items(), key=lambda kv: (kv[0].startswith("Pet-"), kv[1]["d"] + kv[1]["tk"]))
    m = CL_PET_GUID.match(guid)
    out = {"pet_npc": int(m[2]) if m else None,
           "pet_kind": "pet" if guid.startswith("Pet-") else "guardian", "pet_units": len(pets),
           "pet_damage_taken": sum(q["tk"] for q in pets.values()), "pet_died": True if p["died"] else None,
           "pet_hp_low": p["lo"]}
    if p["s0"]:
        _t, hp, top, power = p["s0"]
        out.update(pet_hp_start=hp, pet_hp_start_max=top)
        if power:
            out.update(pet_power_type=power[0][0], pet_power_start=power[0][1], pet_power_start_max=power[0][2])
    if p["s1"]:
        out.update(pet_hp_end=p["s1"][1], pet_hp_max=p["s1"][2])
    return {k: v for k, v in out.items() if v is not None}


def _most_at_once(spans: list[tuple[float, float]]) -> int:
    marks = sorted([(a, 0) for a, _b in spans] + [(b, 1) for _a, b in spans])
    most = now = 0
    for _t, end in marks:
        now += -1 if end else 1
        most = max(most, now)
    return most


class _FightPeople:
    """Who the units of a fight are: players by the key the event names them
    by (none for a name refused, name_refused), pets by their owner."""

    def __init__(self, f: dict, x: dict, known: frozenset | set, realm: str | None):
        self.f, self.x, self.known, self.realm = f, x, known, realm
        self.owners = x.get("owners") or {}
        self.refused: dict[str, str] = {}  # player GUID -> why its name isn't sent (name_refused)
        self.players: dict[str, dict] = {}
        self.loose: set[str] = set()  # pets with no owner known

    def player_of_unit(self, guid: str) -> str | None:
        """The player a GUID is or belongs to, None for a pet with no owner known."""
        return guid if guid.startswith("Player-") else (self.owners.get(guid) or [None])[0]

    def key_of(self, guid: str) -> str | None:
        raw = fight_player(self.f, self.x, guid)["n"]
        key = nfc(cl_player(raw, self.known, self.realm)[0]) if raw else None
        if not key or key in self.known:
            return None
        if why := name_refused(key):
            self.refused[guid] = why
            return None
        return key

    def killer(self, u: dict) -> dict:
        if "t1" not in u:
            return {}
        tok = u.get("kb") or u.get("pk")
        if tok in ("me", "pet"):
            return {"kill_by": "self" if tok == "me" else "own pet"}
        if tok == "npc":
            return {"kill_by": "creature"}
        if tok is None:
            return {"kill_by": "unknown"}
        owner = self.player_of_unit(tok)
        return {"kill_by": "player", "kill_player": self.key_of(owner) if owner else None}

    def source(self, tok: str, name) -> dict:
        """Who hit the player, as the event names it."""
        if tok == "env":
            return {"kind": "environment", "name": name}
        if tok[0] == "c" and tok[1:].isdigit():
            return {"kind": "creature", "npc": int(tok[1:]), "name": name}
        owner = self.player_of_unit(tok)
        return {"kind": "player", "player": self.key_of(owner)} if owner else {"kind": "pet"}

    def entry(self, guid: str) -> dict | None:
        owner = self.player_of_unit(guid)
        if owner is None:
            self.loose.add(guid)
            return None
        return self.players.setdefault(owner, {})


def _fight_units(f: dict, who: _FightPeople, start: float) -> tuple[list, list, int]:
    """(the creatures, each attacker's (first, last) attack, the others'
    damage) of the fight's units; the players among them go to who.players."""
    creatures, attacks, others = [], [], 0
    for guid, u in f["u"].items():
        others += u["o"]
        for tok, n in u["by"].items():
            if tok != "npc" and (p := who.entry(tok)) is not None:
                p["damage"] = p.get("damage", 0) + n
        m = None if "pc" in u else CL_MOB.fullmatch(guid)
        if "a0" in u:  # it attacked the player: part of the pull's size (a player or a pet too)
            attacks.append((u["a0"], u["a1"]))
        if not m:  # a player, or a player's pet: an opponent
            _opponent(who, guid, u)
            continue
        pw = (u.get("pw") or [[None, None, None]])[0]
        creatures.append({"npc": int(m[1]), "name": u["n"], "level": u.get("lv"), "hp_max": u.get("hp"),
                          "hp_first": u.get("h0"), "power_type": pw[0], "power_first": pw[1], "power_max": pw[2],
                          "first_s": round(u["t0"] - start, 3) if "t0" in u else None,
                          "died_s": round(u["t1"] - start, 3) if "t1" in u else None,
                          "damage": u["d"], "damage_others": u["o"], "others": len(u["by"]),
                          "damage_to_me": u["tk"], **who.killer(u)})
    return creatures, attacks, others


def _opponent(who: _FightPeople, guid: str, u: dict) -> None:
    p = who.entry(guid)
    if p is None:
        return
    p["side"] = "opponent"
    p["damage_from_me"] = p.get("damage_from_me", 0) + u["d"]
    p["damage_to_me"] = p.get("damage_to_me", 0) + u["tk"]
    if guid.startswith("Player-"):
        p.update(hp_max=u.get("hp"), died="t1" in u or None, **who.killer(u))


def _fight_people(f: dict, x: dict, who: _FightPeople) -> list[dict]:
    """The players of the fight, allies (who healed or was healed) and opponents."""
    for guid, p in f["pl"].items():
        if p.get("h2") or p.get("hf"):
            who.players.setdefault(guid, {}).update(heal_to_me=p.get("h2"), heal_from_me=p.get("hf"))
    people = []
    for guid, p in who.players.items():
        fl = fight_player(f, x, guid)["fl"]
        people.append({"player": who.key_of(guid), "aff": "party" if fl & 0x2 else "raid" if fl & 0x4 else "outsider",
                       "reaction": "hostile" if fl & 0x40 else "neutral" if fl & 0x20 else "friendly"
                       if fl & 0x10 else None, "side": p.get("side", "ally"), **{k: v for k, v in p.items()
                                                                                  if k != "side"}})
    people.sort(key=lambda p: (p["side"], p.get("player") or "~", -(p.get("damage") or 0)))
    return people


def _taken_rows(rows, who: _FightPeople) -> dict[tuple, dict]:
    """Damage taken per source and spell, from (tok, name, spell, spell_name, damage, hits)."""
    taken: dict[tuple, dict] = {}
    for tok, name, spell, spell_name, n, hits in rows:
        src = who.source(tok, name)
        row = taken.setdefault((json.dumps(src, sort_keys=True), spell),
                               {**src, "spell": int(spell), "spell_name": spell_name, "damage": 0, "hits": 0})
        row["damage"] += n
        row["hits"] += hits
    return taken


def _aura_uptime(f: dict, x: dict, start: float, end: float) -> dict[tuple, list]:
    """Seconds each aura was up during the fight, on the player or a unit of
    it (the auras still on count to the end)."""
    up: dict[tuple, list] = {}
    live = [[k.rpartition("|")[0], k.rpartition("|")[2], v[0], v[1], end] for k, v in (x.get("auras") or {}).items()]
    for on, spell, name, a, b in [*f["au"], *live]:
        if on != "S" and on not in f["u"]:
            continue
        secs = min(b, end) - max(a, start)
        if secs > 0:
            row = up.setdefault(("self" if on == "S" else "target", spell), [name, 0.0])
            row[1] += secs
    return up


def _fight_deaths(f: dict, who: _FightPeople, start: float) -> list[dict]:
    deaths = []
    for t, hits in f["dth"]:
        by = _taken_rows(((tok, name, spell, spell_name, n, 1) for _ht, tok, name, spell, spell_name, n in hits), who)
        last = hits[-1] if hits else None
        deaths.append({"s": round(t - start, 3),
                       "last": {**who.source(last[1], last[2]), "spell": int(last[3]), "spell_name": last[4],
                                "amount": last[5]} if last else None,
                       "taken": sorted(by.values(), key=lambda r: -r["damage"])})
    return deaths


def _lean(v):
    """v without its None values, at every depth."""
    if isinstance(v, dict):
        return {k: _lean(w) for k, w in v.items() if w is not None}
    return [_lean(w) for w in v] if isinstance(v, list) else v


def _heal_fields(f: dict) -> dict:
    return {
        "absorbed": f["abs"], "heal_taken": f["ht"], "overheal_taken": f["oht"], "heal_done": f["hd"],
        "overheal_done": f["ohd"], "heal_self": f.get("hs", 0), "overheal_self": f.get("ohs", 0),
        "heal_pet": f.get("hpet", 0), "heal_spells": [int(s) for s in f.get("hsp") or [] if s.isdigit()] or None,
        "absorb_own": f.get("ao", 0), "aoe_damage": f.get("aoe", 0),
        **({"heal_before": f["gap"][0], "overheal_before": f["gap"][1], "heal_before_cost": f["gap"][2]}
           if f.get("gap") else {}),
        "hp_low": f["hp"][0] if f["hp"] else None, "hp_low_max": f["hp"][1] if f["hp"] else None,
        "hp_low_time": iso(f["hp"][2]) if f["hp"] else None,
    }


def _pvp_fields(f: dict, people: list[dict], deaths: list[dict], who: _FightPeople) -> dict:
    pvp = any("pc" in u for u in f["u"].values())
    won = any(p.get("died") and p.get("side") == "opponent" for p in people)
    return {
        "pvp": True if pvp else None,
        "pvp_outcome": (("both" if won else "died") if deaths else "killed" if won else "neither") if pvp else None,
        "names_dropped": len(who.refused) or None,
        "names_placeholder": sum(1 for why in who.refused.values() if why == "placeholder") or None,
    }


def fight_detail(f: dict, x: dict, known: frozenset | set, realm: str | None) -> dict:
    """The fight's nested fields, from its state: see the comment above
    FIGHT_READER for what each one is."""
    fight_aoe(f)  # the last instants of each spell
    start, end, dmg = f["start"], f["end"], f["damage"]
    who = _FightPeople(f, x, known, realm)
    creatures, attacks, others = _fight_units(f, who, start)
    people = _fight_people(f, x, who)
    taken = _taken_rows(((key.rpartition("|")[0], name, key.rpartition("|")[2], spell_name, n, hits)
                         for key, (name, spell_name, n, hits) in f["tk"].items()), who)
    up = _aura_uptime(f, x, start, end)
    deaths = _fight_deaths(f, who, start)
    return {
        "spells": _lean([{"id": int(k[1:]), "name": s[0], "by": {"p": "pet", "s": "shield"}.get(k[0]), "damage": s[1],
                          "overkill": s[2], "hits": s[3], "crits": s[4], "casts": s[5],
                          "points": s[6] or None}
                         for k, s in sorted(f["sp"].items(), key=lambda kv: (-kv[1][1], kv[0]))]),
        "opener": {"id": int(f["op"][0]), "name": f["op"][1]} if f["op"] else None,
        "taken": _lean(sorted(taken.values(), key=lambda r: (-r["damage"], r["spell"]))),
        **_heal_fields(f),
        **fight_state(f), **fight_pets(f),
        "attackers": len(attacks), "attackers_peak": _most_at_once(attacks),
        "damage_others": others, "own_share": round(dmg / (dmg + others), 4) if dmg + others else None,
        "others": len(who.players), "other_pets": len(who.loose),
        "players": _lean(people) or None, "creatures": _lean(creatures) or None,
        "auras": [{"id": int(spell), "name": name, "on": on, "up_s": round(secs, 1)}
                  for (on, spell), (name, secs) in sorted(up.items(), key=lambda kv: (kv[0][0], -kv[1][1], kv[0][1]))
                  if spell.isdigit() and round(secs, 1) > 0] or None,
        "auras_late": [{"id": int(i), "name": n} for i, n in f["late"] if i.isdigit()] or None,
        "log_start": iso(x["seg"]) if x.get("seg") else None,
        "auras_listed": True if x.get("listed") else None,
        "deaths": _lean(deaths) or None,
        **_pvp_fields(f, people, deaths, who),
    }


def fight_send(f: dict, out: Out, fs: dict | None = None, known: frozenset | set = frozenset(),
               realm: str | None = None) -> None:
    """Send a fight (when it dealt damage and has a character). Without
    damage numbers when any of its lines didn't read: never a part sum."""
    x = (fs or {}).get("x") or {}
    fight_casts(f, x, f["end"])  # a cast on the tick of the last damage, written after it
    f["sent"] = True
    if not f["hits"] or not f["char"]:
        if f["char"] and f["dth"]:
            death_send(f, x, out, known, realm)
        return
    dur = max(1.0, f["end"] - f["start"])
    active = max(1.0, f["active"])
    kills = sum(f["kills"].values())
    char = f["char"]
    dmg = None if f["unparsed"] else f["damage"]
    lv = {int(k): v for k, v in f["levels"].items()}
    weight = sum(lv.values())
    out.emit({"_time": iso(f["start"]), "feed": "wow-fight", "char": char,
              "source_id": f"fight:{char}:{round(f['start'] * 1000)}", "rev": FIGHT_READER * FIGHT_REV + f["rev"],
              "_msg": f"{char}: fight, " + (f"{dmg} damage" if dmg is not None else "damage unread")
                      + f" in {dur:.0f} s, {kills} kills" + (f" in {f['zone']}" if f.get("zone") else ""),
              "end_time": iso(f["end"]), "duration_s": round(dur, 3), "active_s": round(active, 3),
              "zone": f.get("zone"), "damage": dmg, "hits": f["hits"], "kills": kills,
              "kill_npcs": [[int(n), c] for n, c in sorted(f["kills"].items(), key=lambda kv: int(kv[0]))],
              **({} if dmg is None else {
                  "damage_pet": f["damage_pet"], "overkill": f["overkill"], "damage_taken": f["taken"],
                  "dps_active": round(dmg / active, 1), "dps_fight": round(dmg / dur, 1),
                  **fight_detail(f, x, known, realm)}),
              "target_level": round(sum(k * v for k, v in lv.items()) / weight, 1) if weight else None,
              "target_level_min": min(lv) if lv else None, "target_level_max": max(lv) if lv else None,
              "unparsed": f["unparsed"] or None, "layout": f.get("layout") if f["unparsed"] else None})


def death_send(f: dict, x: dict, out: Out, known: frozenset | set, realm: str | None) -> None:
    """The player's deaths that no fight carries, each as its own small
    wow-fight event (`lone_death`: the time, the last hit, the DEATH_S
    seconds before by source): a death with no fight open (more than
    FIGHT_GAP_S after the last line that kept it open, or after nothing but
    a fall), and those of a fight that isn't sent because the player dealt no damage
    in it. So no death in a logged stretch is lost."""
    d = fight_detail(f, x, known, realm)
    char, zone = f["char"], f.get("zone")
    for row in d["deaths"] or []:
        t = f["start"] + row["s"]
        out.emit({"_time": iso(t), "feed": "wow-fight", "char": char, "source_id": f"death:{char}:{round(t * 1000)}",
                  "rev": FIGHT_READER * FIGHT_REV + 1, "lone_death": True,
                  "_msg": f"{char}: died outside a fight" + (f" in {zone}" if zone else ""), "zone": zone,
                  "deaths": [{**row, "s": 0}], "names_dropped": d["names_dropped"],
                  "names_placeholder": d["names_placeholder"]})


def fight_close(fs: dict, out: Out, known: frozenset | set = frozenset(), realm: str | None = None) -> None:
    """Send the open fight unless it went already, and forget it."""
    f = fs.pop("fight", None)
    if f and not f.get("sent"):
        fight_send(f, out, fs, known, realm)


def cl_turn(event: str, cols: list[str], fs: dict, char: str | None, our_chars: set[str],
            state: dict) -> tuple[str | None, str | None]:
    """Whose log this line makes it: (the character from here on, the owner
    this line names or None). A COMBAT_LOG_VERSION is a login: the character
    is unknown again unless the account has one; a line flagged as the
    client's own player names it (and teaches the realm the log writes)."""
    if event == "COMBAT_LOG_VERSION":
        fs.pop("zone", None)
        fs["char"] = char = next(iter(our_chars)) if len(our_chars) == 1 else None
    owner = cl_owner(cols)
    if owner:
        owner, realm = cl_player(owner, our_chars, state.get("cl_realm"))
        if realm:
            state["cl_realm"] = realm  # the account's realm as the log writes it
    if owner:
        if char and char != owner:
            fs.pop("zone", None)
        fs["char"] = char = owner
    return char, owner


def cl_fights(blocks, fs: dict, our_chars: set[str], fallback_char: str | None, state: dict, out: Out) -> None:
    """The fights of a log's lines and nothing else: no wow-combatlog event,
    no sighting, no companion (a log read again for its fights sends none of
    those twice). `blocks`: its complete lines as bytes; `fs`: this read's
    own state, which ends as a full read's would."""
    char = fs.get("char", fallback_char)
    if not char and len(our_chars) == 1:
        char = next(iter(our_chars))
    for raw in (raw for data in blocks for raw in data.splitlines()):
        m = CL_LINE.match(raw.decode("utf-8", "replace"))
        if not m:
            continue
        try:
            t = cl_time(m)
            cols = next(csv.reader([m.group(10)]), []) if m.group(10) else []
        except (ValueError, OverflowError, csv.Error):
            continue
        event = m.group(9)
        char, _owner = cl_turn(event, cols, fs, char, our_chars, state)
        fight_line(fs, char, event, cols, t, out, our_chars | {char} if char else our_chars, state.get("cl_realm"))
        if event == "ZONE_CHANGE" and len(cols) >= 2:
            fs["zone"] = cols[1]


FIGHT_STATE = ("fight", "advanced", "layout", "x")  # what the fight reader keeps of a log between two runs


def cl_head_blocks(fh, upto: int, digest):
    """The whole lines in the first `upto` bytes of an open log, CL_BLOCK
    at a time; `digest` takes every byte read."""
    left, tail = upto, b""
    while left > 0 and (chunk := fh.read(min(left, CL_BLOCK))):
        left -= len(chunk)
        digest.update(chunk)
        buf = tail + chunk
        cut = buf.rfind(b"\n") + 1
        tail = buf[cut:]
        if cut:
            yield buf[:cut]


def cl_kept_blocks(path: Path):
    """The whole lines of a kept combat log (cl_archive), as far as the
    copy is whole."""
    tail = b""
    try:
        with gzip.open(path, "rb") as fh:
            while chunk := fh.read(CL_BLOCK):
                buf = tail + chunk
                cut = buf.rfind(b"\n") + 1
                tail = buf[cut:]
                if cut:
                    yield buf[:cut]
    except (OSError, EOFError, zlib.error) as e:  # a damaged tail: what read before it stays
        log(f"combat log copy {path.name}: {type(e).__name__}, read as far as it is whole")


def cl_reread(path: Path, fs: dict, our_chars: set[str], fallback_char: str | None, state: dict, out: Out) -> None:
    """A log an older reader read up to fs["offset"]: those bytes again, from
    the start, for the fights alone (cl_fights), so the fights already on
    the disk come with this reader's fields. Their ids are the ones they
    had, their rev higher (FIGHT_READER). The reader's state at that offset
    replaces the older one's, and the normal read goes on from there. Only
    when the bytes are still the ones read (the prefix digest); a failed
    read or other bytes drop the older state (cl_drop_older), as nothing
    of this reader's can go on from it."""
    upto, digest = fs["offset"], hashlib.sha256()
    own: dict = {}
    held = Held()  # nothing leaves before the digest says these were the bytes
    try:
        with path.open("rb") as fh:
            cl_fights(cl_head_blocks(fh, upto, digest), own, our_chars, fallback_char, state, held)
    except OSError as e:
        cl_drop_older(path, fs, f"its start could not be read again ({type(e).__name__})")
        return
    if digest.hexdigest() != fs.get("prefix"):
        cl_drop_older(path, fs, "its bytes changed between two reads")
        return
    events = held.events
    for ev in events:
        out.emit(ev)
    for k in FIGHT_STATE:
        fs.pop(k, None)
        if k in own:
            fs[k] = own[k]
    fs["reader"] = FIGHT_READER
    log(f"combat log {path.name}: read again from its start for its fights ({len(events)} sent again with their "
        "detail); its lines were not sent again")


def cl_drop_older(path: Path, fs: dict, why: str) -> None:
    """An older reader's state of a log that wasn't read again (cl_reread):
    its open fight has another shape (no `u`, no detail), and this reader
    can't go on with it. Dropped; the next lines are read as usual, so only
    that fight's detail is lost, never the feed."""
    dropped = "fight" in fs
    for k in FIGHT_STATE:
        fs.pop(k, None)
    log(f"combat log {path.name}: not read again for its fights: {why}"
        + ("; the fight an older shipper left open is dropped" if dropped else ""))


CL_KEEP = "combatlog"  # in the archive folder: each combat log, gzipped


def cl_archive(path: Path, fs: dict) -> None:
    """Keep a gzipped copy of the log's lines read so far in
    <archive>/combatlog/<name>.gz: the client's Logs folder is the only
    other place they are, and --reextract reads the fights from here. Each
    run appends the bytes it read as gzip members (as sent/ does), whole
    lines only, so a log still being written is copied as far as it was
    read. fs["arch"] is [bytes of the log copied, the copy's size]: a member
    appended by a run whose state was never saved is cut off again (the
    copy is longer than the state says), and a copy the state doesn't know
    (the log was rewritten, the state lost) is kept under another name."""
    dst = ARCHIVE / CL_KEEP / (path.name + ".gz")
    done, size = fs.get("arch") or (0, 0)
    upto = fs.get("offset", 0)
    have = dst.stat().st_size if dst.exists() else 0
    if have and (have < size or not done):
        os.replace(dst, dst.with_name(f"{path.name}.{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.gz"))
        done = size = have = 0
    elif have > size:
        with dst.open("r+b") as fh:
            fh.truncate(size)
            flush_fd(fh.fileno())
    elif not have:
        done = size = 0
    if done >= upto:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    with path.open("rb") as src:
        src.seek(done)
        while done < upto and (block := src.read(min(upto - done, CL_BLOCK))):
            append_durable(dst, block, gz=True)
            done += len(block)
    fs["arch"] = [done, dst.stat().st_size]


def cl_kept_fights(path: Path, our_chars: set[str], fallback_char: str | None, state: dict, out) -> None:
    """The fights of one kept combat log (cl_archive), read from its start
    with a state of its own. Only the fights."""
    fs: dict = {}
    cl_fights(cl_kept_blocks(path), fs, our_chars, fallback_char, state, out)
    known = our_chars | {fs["char"]} if fs.get("char") else our_chars
    fight_close(fs, out, known, state.get("cl_realm"))  # history: its last fight is over


def cl_archived_fights(our_chars: set[str], fallback_char: str | None, state: dict, out: Out) -> None:
    """--reextract: the fights of every archived combat log. The lines
    themselves are in sent/ (--replay)."""
    for path in sorted((ARCHIVE / CL_KEEP).glob("*.gz")):
        cl_kept_fights(path, our_chars, fallback_char, state, out)


def cl_reread_kept(live: set[str], st: dict, our_chars: set[str], fallback_char: str | None, state: dict,
                   out: Out) -> None:
    """A log an older reader read that is gone from Logs/ (the player
    deleted it): its fights once more from the kept copy, as cl_reread does
    for a log still there, so they come with this reader's fields under the
    ids they had. Once per log and reader; a log with no kept copy (no
    archive) has nothing to read again."""
    for name, fs in st.items():
        if name in live or not isinstance(fs, dict) or not fs.get("offset") or fs.get("reader", 1) >= FIGHT_READER:
            continue
        path = ARCHIVE / CL_KEEP / (name + ".gz")
        if not path.is_file():
            continue
        held = Held()
        cl_kept_fights(path, our_chars, fallback_char, state, held)
        for ev in held.events:
            out.emit(ev)
        for k in FIGHT_STATE:
            fs.pop(k, None)
        fs["reader"] = FIGHT_READER
        log(f"combat log {name}: gone from Logs, read again from its kept copy for its fights "
            f"({len(held.events)} sent again)")


def cl_seen(blocks, our_chars: set[str], fallback_char: str | None, state: dict, out, seen: dict, sent) -> None:
    """The sightings of a log's lines and nothing else (cl_sightings), read
    from its start with a state of its own, as cl_fights reads the fights."""
    fs: dict = {}
    char = fallback_char
    if not char and len(our_chars) == 1:
        char = next(iter(our_chars))
    for raw in (raw for data in blocks for raw in data.splitlines()):
        m = CL_LINE.match(raw.decode("utf-8", "replace"))
        if not m:
            continue
        try:
            t = cl_time(m)
            cols = next(csv.reader([m.group(10)]), []) if m.group(10) else []
        except (ValueError, OverflowError, csv.Error):
            continue
        event = m.group(9)
        char, _owner = cl_turn(event, cols, fs, char, our_chars, state)
        if event == "ZONE_CHANGE" and len(cols) >= 2:
            fs["zone"] = cols[1]
        cl_sightings(cols, t, char, fs.get("zone"), our_chars, state.get("cl_realm"), seen, out, sent)


def cl_reseen(name: str, fs: dict, live: Path | None, our_chars: set[str], fallback_char: str | None, state: dict,
              out: Out) -> None:
    """A log an older sightings reader read up to fs["offset"]
    (PLAYER_READER): its sightings once more from its start, from Logs/
    (`live`, when its bytes are still the ones read: the prefix digest),
    else from its kept copy. They come as this reader writes them: the names
    whole, under the character's own key, a groupmate grouped. What this
    reader already sent (the ids in state "cl_players") is not sent again;
    an older event with the same id is the same event to every reader of
    the feed. Once per log and reader; a log with neither its bytes nor a
    copy stays as it was sent."""
    known = state.setdefault("cl_players", {})
    kept = ARCHIVE / CL_KEEP / (name + ".gz")
    seen: dict = {}
    held = Held()  # nothing leaves before the digest says these were the bytes
    where = None
    if live is not None:
        digest = hashlib.sha256()
        try:
            with live.open("rb") as fh:
                cl_seen(cl_head_blocks(fh, fs["offset"], digest), our_chars, fallback_char, state, held, seen, known)
            where = "from its start" if digest.hexdigest() == fs.get("prefix") else None
        except OSError:
            where = None
    if where is None and kept.is_file():
        seen, held = {}, Held()
        cl_seen(cl_kept_blocks(kept), our_chars, fallback_char, state, held, seen, known)
        where = "from its kept copy"
    fs["seen"] = PLAYER_READER
    if where is None:
        if live is None:
            fs.pop("seen")  # no copy yet: asked again when one is there
        else:
            log(f"combat log {name}: not read again for its sightings: its bytes changed and no copy is kept")
        return
    for ev in held.events:
        out.emit(ev)
    known.update(seen)
    log(f"combat log {name}: read again {where} for its sightings ({len(held.events)} sent: whole names, "
        "groupmates as grouped)")


def cl_run(path: Path, fs: dict, char: str, read: int, first: float, last: float, unread: int, out: Out) -> None:
    """What this run read of one log, in one event (wow-combatlog, `kind:
    run`): the log was on from `first` to `last`, `lines` lines, of which
    `unread` damage lines of the player's didn't read, under the header's
    version and advanced flag as they stand at the end. The combat log's
    coverage reads these; nothing of a line is in it. Its id is the digest
    of the bytes read so far: the same bytes read again are the same event."""
    head = (fs.get("layout") or "").split(",")
    out.emit({"_time": iso(last), "feed": "wow-combatlog", "char": char, "source_id": f"cl-run:{fs['prefix'][:32]}",
              "kind": "run", "_msg": f"{char}: combat log {path.name}, {read} lines read", "log": path.name,
              "first": iso(first), "last": iso(last), "lines": read, "unread": unread,
              "version": int(head[0]) if head[0].isdigit() else None,
              "advanced": head[2] == "1" if len(head) > 2 and head[1] == "ADVANCED_LOG_ENABLED" else None})


def _legacy_log(logs: list[Path], st: dict, state: dict) -> Path | None:
    """The log a shipper from before cl_companion_tail read last: its tail
    gives the companions once."""
    if "cl_companion_tail" in state:
        return None
    checked = [p for p in logs if st.get(p.name, {}).get("version") and st[p.name].get("offset")]
    return max(checked, key=lambda p: st[p.name]["version"][3], default=None)


def _log_state(st: dict, path: Path) -> dict:
    """The log's state from the last run, as this run reads it."""
    fs = dict(st.get(path.name) or {})
    for k in ("tick", "copies"):  # a shipper up to 0.13.5 numbered the lines it sent
        fs.pop(k, None)
    for k in ("fight", "x"):  # the fight still open at the last run's end goes on from where it was
        if k in fs:
            fs[k] = json.loads(json.dumps(fs[k]))
    return fs


def _catch_up(path: Path, fs: dict, opened, old: int, legacy: Path | None, our_chars: set[str],
              fallback_char: str | None, state: dict, out: Out) -> None:
    """What an older reader left: the fights and sightings read again from
    the start (cl_reread, cl_reseen), the companions of the legacy log's tail."""
    if fs.get("offset") and fs.get("reader", 1) < FIGHT_READER:
        cl_reread(path, fs, our_chars, fallback_char, state, out)
    fs["reader"] = FIGHT_READER
    if fs.get("offset") and fs.get("seen", 1) < PLAYER_READER:
        cl_reseen(path.name, fs, path, our_chars, fallback_char, state, out)
    fs["seen"] = PLAYER_READER
    if path == legacy and (opened is None or opened[1] == old):
        if opened:
            fs["version"] = opened[3]
        cl_companion_tail(path, old, fs, state)


def _read_new_lines(opened, fs: dict, char: str | None, our_chars: set[str], state: dict, seen_players: dict,
                    out: Out) -> tuple[str | None, int, float | None, float | None]:
    """The log's new lines, each to the readers (the fight, the companions,
    the sightings): (the character at the end, lines read, first and last time)."""
    read, first, last = 0, None, None
    for raw in (raw for data in (cl_blocks(opened, fs) if opened else ()) for raw in data.splitlines()):
        line = raw.decode("utf-8", "replace")
        m = CL_LINE.match(line)
        if not m:
            continue
        t = cl_time(m)
        read, first, last = read + 1, t if first is None else first, t
        event, rest = m.group(9), m.group(10) or ""
        cols = next(csv.reader([rest]), []) if rest else []
        char, owner = cl_turn(event, cols, fs, char, our_chars, state)
        cl_companion(event, cols, owner, t, fs, state)
        fight_line(fs, char, event, cols, t, out, our_chars | {char} if char else our_chars,
                   state.get("cl_realm"))
        if event == "ZONE_CHANGE" and len(cols) >= 2:
            fs["zone"] = cols[1]
        cl_sightings(cols, t, char, fs.get("zone"), our_chars, state.get("cl_realm"), seen_players, out)
    return char, read, first, last


def _keep_copy(path: Path, fs: dict, out: Out) -> None:
    try:
        cl_archive(path, fs)
    except OSError as e:  # a convenience beside the feed: logged and counted, the feed goes on
        out.fail("combat log archive copy")
        log(f"combat log {path.name}: the archive copy failed ({type(e).__name__}: {e}); "
            "its fights and sightings went on, the next run copies it again")


def _log_unread(path: Path, fs: dict, lines: int, unread: int) -> None:
    log(f"combat log {path.name}: {unread} of the {lines} damage lines of yours read in this run didn't "
        + (f"read: a layout this shipper doesn't know (COMBAT_LOG_VERSION {fs.get('layout')}), "
           "so its fights go without damage; turn on Advanced Combat Logging in the game's options"
           if fs.get("advanced") is None else "have the columns of the layout the log declares: "
           "those fights go without damage"))


def _read_log(path: Path, fs: dict, legacy: Path | None, our_chars: set[str], fallback_char: str | None,
              state: dict, seen_players: dict, out: Out, keep: bool) -> None:
    """One log file, from where the last run stopped."""
    old = fs.get("offset", 0)
    opened = cl_open(path, fs)
    _catch_up(path, fs, opened, old, legacy, our_chars, fallback_char, state, out)
    char = fs.get("char", fallback_char)
    if not char and len(our_chars) == 1:
        char = next(iter(our_chars))
    char, read, first, last = _read_new_lines(opened, fs, char, our_chars, state, seen_players, out)
    f = fs.get("fight")
    if f and not f.get("sent") and time.time() - f["end"] > FIGHT_IDLE_S:
        # nothing came for minutes: sent, and kept should more of it come
        fight_send(f, out, fs, our_chars | {char} if char else our_chars, state.get("cl_realm"))
    if keep:
        _keep_copy(path, fs, out)
    lines, unread = fs.pop("damage_lines", 0), fs.pop("unparsed", 0)
    if read and char:
        cl_run(path, fs, char, read, first, last, unread, out)
    if unread:
        _log_unread(path, fs, lines, unread)


def extract_combatlogs(our_chars: set[str], fallback_char: str | None, state: dict, out: Out,
                       keep: bool = False) -> None:
    """Logs/WoWCombatLog*.txt: from the new lines of each, the fights
    (wow-fight), the sightings, the companions, and one event saying what was
    read (cl_run). No line is sent. `keep`: copy what was read into the
    archive too (cl_archive)."""
    logs = sorted((WOW / "Logs").glob("WoWCombatLog*.txt"))
    st = state.setdefault("cl", {})
    seen_players = state.setdefault("cl_players", {})
    legacy = _legacy_log(logs, st, state)
    for path in logs:
        fs = _log_state(st, path)
        _read_log(path, fs, legacy, our_chars, fallback_char, state, seen_players, out, keep)
        st[path.name] = fs
    cl_reread_kept({p.name for p in logs}, st, our_chars, fallback_char, state, out)
    for name, fs in st.items():  # a log gone from Logs/: its sightings from the kept copy, as its fights above
        if (name not in {p.name for p in logs} and isinstance(fs, dict) and fs.get("offset")
                and fs.get("seen", 1) < PLAYER_READER):
            cl_reseen(name, fs, None, our_chars, fallback_char, state, out)
    state["cl_companion_tail"] = True
    emit_companions(state, out)
    cutoff = time.time() - 2 * 86400
    for k in [k for k, b in seen_players.items() if b < cutoff]:
        del seen_players[k]


def extract_tree(wtf: Path, state: dict, out: Out, live: bool = True, only: frozenset | None = None) -> list[dict]:
    """live=False for an archived version whose character folders aren't
    dated (no capture manifest, archived_versions): characters dated by
    their folder (the ones Polestar doesn't track) are left to the current
    tree. `only`: those steps and no other (archive_history); the roster is
    always read, it sends nothing."""
    char_ids = state.setdefault("char_ids", {})

    def run(name: str, fn, *args):
        return step(name, fn, *args) if only is None or name in only else None

    all_sessions = []
    for acct in accounts(wtf):
        cdirs = char_sv_dirs(acct)
        for d in cdirs:
            for db in read_sv_versions(d / "Polestar_Recorder.lua"):
                cid = (db.get("PolestarRecorderCharDB") or {}).get("id") if isinstance(db, dict) else None
                if isinstance(cid, str):
                    char_ids[cid] = char_of(d.parent.name)

        def recorder():
            chunks, map_types = load_chunks([acct / "SavedVariables"])
            merge_chunks(chunks, client_chunks_of(acct))
            found = sessions_of(chunks)
            extract_recorder(found, map_types, char_ids, state, out)
            return found

        sessions = run("recorder", recorder) or []
        chars = step("roster", roster, acct) or {}
        classes = state.setdefault("cl_classes", {})
        classes.update({name: char["class"].lower() for name, char in chars.items()
                        if isinstance(char.get("class"), str) and char["class"]})
        latest = run("polestar", extract_polestar, acct, cdirs, sessions, char_ids, state, out)
        if not live:
            chars = {k: c for k, c in chars.items() if "polestar" in c["sources"]}
        run("roster", extract_roster, chars, state, out)
        run("gear", extract_gear, acct, chars, state, out)
        run("inventory", extract_inventory, acct, chars, state, out)
        run("played", extract_played, acct, chars, state, out)
        run("quests", extract_quests, acct, chars, state, out)
        run("altoholic", extract_altoholic, acct, chars, state, out)
        run("altoholic-gear", extract_altoholic_gear, acct, chars, state, out)
        run("foreverdb", extract_foreverdb, acct, chars, state, out)
        run("favor", extract_favor, acct, chars, state, out)
        run("foreverdb-own", extract_foreverdb_own, acct, chars, state, out)
        run("foreverdb-quest-kill-pace", extract_quest_kill_pace, acct, chars, state, out)
        run("foreverdb-trainer-prices", extract_trainer_prices, acct, chars, state, out)
        run("foreverdb-groups", extract_foreverdb_groups, acct, chars, state, out)
        run("foreverdb-gold", extract_foreverdb_gold, acct, chars, state, out)
        run("foreverdb-armory", extract_foreverdb_armory, acct, chars, state, out)
        run("talents", extract_talents, acct, chars, state, out)
        run("auctionator", extract_auctionator, acct,
             latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        run("foreverdb-auctions", extract_foreverdb_auctions, acct,
            latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        run("profiteer", extract_profiteer, acct,
            latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        all_sessions += sessions
    return all_sessions


def step(name: str, fn, *args):
    """One extraction step: an addon file the parser didn't expect (a string
    where a table should be, a field of another type) skips that step for
    this run, logged, and every other step, the shipping and the update
    check go on (client review 2026-11-20, M1: one bad file stopped them all,
    so not even an update that fixes it could arrive)."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - see above; the log keeps the bug
        tb = traceback.extract_tb(e.__traceback__)
        where = f" at line {tb[-1].lineno}" if tb else ""
        log(f"extract: {name} skipped this run ({type(e).__name__}: {str(e)[:200]}{where})")
        return None


def our_characters(wtf: Path) -> tuple[set[str], str | None]:
    chars, latest = set(), (None, 0.0)
    for acct in accounts(wtf):
        for d in char_sv_dirs(acct):
            chars.add(char_of(d.parent.name))
            t = d.stat().st_mtime
            if t > latest[1]:
                latest = (char_of(d.parent.name), t)
    return chars, latest[0]


# ---------------------------------------------------------------------------
# Ship
# ---------------------------------------------------------------------------

def ship_settings() -> tuple[str, dict] | None:
    """The receiver's URL and headers from [ship], None when not set up."""
    sh = CONFIG.get("ship") or {}
    url = sh.get("url")
    if not url:
        return None
    headers = {"Content-Type": "application/x-ndjson"}
    pw = sh.get("password")
    if sh.get("password_file"):
        pw = Path(os.path.expandvars(sh["password_file"])).expanduser().read_text(encoding="utf-8").strip()
    if sh.get("user"):
        token = base64.b64encode(f"{sh['user']}:{pw or ''}".encode()).decode()
        headers["Authorization"] = "Basic " + token
    return url, headers


def post(url: str, headers: dict, body: bytes) -> int | None:
    """HTTP status of one POST, None when the receiver can't be reached. The
    receiver answers 2xx only once its store has the lines (and 400 after
    30-65 s when that store is down): hence the long timeout. A timeout after
    the write sends the lines twice; queries dedupe on source_id."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        # No redirects: one would carry the upload password to another host,
        # and its 200 would move the spool to sent/ unstored (client review
        # 2026-11-20, L1). A 3xx is an answer like any other: the spool waits.
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=180) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        log(f"ship: {url}: {getattr(e, 'reason', e)}")
        return None


TIME_OK = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def valid(line: bytes) -> bool:
    """The receiver refuses a whole POST (400) for one line that isn't JSON."""
    try:
        ev = json.loads(line)
    except ValueError:
        return False
    return isinstance(ev, dict) and isinstance(ev.get("_time"), str) and bool(TIME_OK.match(ev["_time"]))


def retention_cutoff() -> str | None:
    """`_time` below which the receiver's store drops events on arrival, from
    [ship] retention_days (unset: no limit known, everything goes)."""
    days = (CONFIG.get("ship") or {}).get("retention_days")
    if isinstance(days, bool) or not isinstance(days, (int, float)) or days <= 0:
        return None
    return iso(time.time() - days * 86400)


def rewrite(f: Path, lines: list[bytes]) -> None:
    """The spool file shortened to what is left to send: on the disk
    before the rename, the rename on the disk after it. A power cut that
    kept the rename and not the data lost the events still to send."""
    tmp = f.with_name(f.name + ".rest")
    with tmp.open("wb") as fh:
        fh.write(b"".join(lines))
        fh.flush()
        flush_fd(fh.fileno())
    os.replace(tmp, f)
    fsync_dir(f.parent)


def ship() -> None:
    files = sorted(SPOOL.glob("*.ndjson")) if SPOOL.is_dir() else []
    if not files:
        return
    settings = ship_settings()
    if settings is None:
        log(f"ship: no [ship] url in {config_path()}; {len(files)} spool files wait")
        return
    url, headers = settings
    # urllib has one timeout for connect and reply, and the reply can take
    # minutes: find out quickly when the receiver isn't there at all.
    u = urllib.parse.urlsplit(url)
    try:
        socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=5).close()
    except OSError as e:
        log(f"ship: {u.hostname}:{u.port} unreachable ({e}); {len(files)} spool files wait")
        return
    SENT.mkdir(parents=True, exist_ok=True)
    cutoff = retention_cutoff()
    for f in files:
        lines, bad, old = [], [], []
        for ln in f.read_bytes().splitlines(keepends=True):
            if ln.strip():
                ln = ln if ln.endswith(b"\n") else ln + b"\n"
                if not valid(ln):
                    bad.append(ln)
                elif cutoff and json.loads(ln)["_time"] < cutoff:
                    old.append(ln)
                else:
                    lines.append(ln)
        if bad:
            REJECTED.mkdir(parents=True, exist_ok=True)
            append_durable(REJECTED / f.name, b"".join(bad))
            log(f"ship: {f.name}: {len(bad)} invalid lines moved to {REJECTED}")
        if old:  # VictoriaLogs would answer 2xx and drop them: keep them here instead
            TOO_OLD.mkdir(parents=True, exist_ok=True)
            append_durable(TOO_OLD / f.name, b"".join(old))
            log(f"ship: {f.name}: {len(old)} events older than the receiver's retention "
                f"({CONFIG['ship']['retention_days']} days) kept in {TOO_OLD}, not sent")
        if bad or old:
            rewrite(f, lines)
        sent = 0
        while sent < len(lines):
            part, size = [], 0
            for ln in lines[sent:]:
                if part and size + len(ln) > POST_MAX_BYTES:
                    break
                part.append(ln)
                size += len(ln)
            code = post(url, headers, b"".join(part))
            if code is None or not 200 <= code < 300:
                if code is not None:
                    log(f"ship: {f.name}: HTTP {code}, kept for the next run")
                rewrite(f, lines[sent:])  # keep only what is left
                return
            append_durable(SENT / (f.name + ".gz"), b"".join(part), gz=True)  # one gzip member per POST
            sent += len(part)
            if sent < len(lines):  # a big first run: progress, and a kill resends nothing already stored
                rewrite(f, lines[sent:])
                log(f"ship: {f.name}: {sent}/{len(lines)} events sent")
        f.unlink()
        log(f"ship: {f.name} sent ({len(lines)} events)")


GZIP_MAGIC = b"\x1f\x8b\x08"  # a gzip member's first bytes (deflate)


def sent_lines(f: Path) -> tuple[list[bytes], int]:
    """The lines of one sent/ file (gzip, one member per POST), and how many
    of its bytes are no whole member. A crash in the middle of an append
    cuts that member short, at the end of the file or, once the next run
    sends the same spool file again, before the member that run appended.
    Member by member, each checked whole (its CRC): a cut or damaged one is
    skipped to the next member header, and every whole member is kept. Its
    lines can't be counted (they're in the part that's gone), so the bytes
    are what the caller reports. Reading the file as one stream (one 1 MiB
    read) raised on the cut member and dropped the whole ones before it
    (review 6)."""
    raw = f.read_bytes()
    view = memoryview(raw)
    data: list[bytes] = []
    pos = lost = 0
    while pos < len(raw):
        if raw[pos] == 0 and not raw[pos:].strip(b"\0"):
            break  # zero padding after the last member: gzip itself allows it
        d = zlib.decompressobj(wbits=31)  # one gzip member, trailer checked
        try:
            out, whole = d.decompress(view[pos:]), d.eof
        except zlib.error:
            out, whole = b"", False
        if whole:
            data.append(out)
            pos = len(raw) - len(d.unused_data)
            continue
        nxt = raw.find(GZIP_MAGIC, pos + 1)
        nxt = len(raw) if nxt < 0 else nxt
        lost += nxt - pos
        pos = nxt
    lines = b"".join(data).splitlines(keepends=True)
    if lines and not lines[-1].endswith(b"\n"):
        lines.pop()  # half a line (members end on one; this is belt and braces)
    return lines, lost


def replay() -> int:
    """--replay: send every event in sent/ again, as it went the first time
    (same source_id, same fields): a new or emptied server gets back all
    that was delivered. Reads sent/, never moves or rewrites it, and never
    touches the checkpoint. The server keeps one copy per source_id, so
    what it already has costs nothing. Stops at the first refusal; run it
    again then. A damaged file (sent_lines) still sends its whole members,
    is named in the log with the bytes it lost, and the run exits 1: a
    restore that couldn't read everything never ends in a plain success."""
    files = sorted(SENT.glob("*.gz")) if SENT.is_dir() else []
    if not files:
        log(f"replay: nothing in {SENT}")
        return 0
    settings = ship_settings()
    if settings is None:
        log(f"replay: no [ship] url in {config_path()}")
        return 1
    url, headers = settings
    cutoff = retention_cutoff()
    total = 0
    damaged: dict[str, int] = {}
    for f in files:
        read, lost = sent_lines(f)
        if lost:
            damaged[f.name] = lost
            log(f"replay: {f.name}: damaged, {lost} bytes of {f.stat().st_size} are no whole gzip member "
                "(a crash while it was written, or the disk). Their events are in this replay only if "
                "a later member holds them again (the run after a crash sends the same lines again); "
                "the rest of the file is sent")
        lines = [ln for ln in read if valid(ln) and not (cutoff and json.loads(ln)["_time"] < cutoff)]
        done = 0
        while done < len(lines):
            part, size = [], 0
            for ln in lines[done:]:
                if part and size + len(ln) > POST_MAX_BYTES:
                    break
                part.append(ln)
                size += len(ln)
            code = post(url, headers, b"".join(part))
            if code is None or not 200 <= code < 300:
                log(f"replay: {f.name}: {'unreachable' if code is None else f'HTTP {code}'} after {done}/{len(lines)} "
                    f"events; {total + done} sent in all. Run --replay again: what the server has isn't stored twice")
                return 1
            done += len(part)
        total += done
    log(f"replay: {total} events from {len(files)} files in {SENT} sent again")
    if damaged:
        log(f"replay: incomplete: {len(damaged)} damaged files in {SENT} ({sum(damaged.values())} bytes unreadable: "
            f"{', '.join(damaged)}). --reextract can bring back what the WTF archive holds")
        return 1
    return 0


# ---------------------------------------------------------------------------

def _read_state(path: Path) -> dict:
    state = json.loads(path.read_text())
    if not isinstance(state, dict):
        raise ValueError("not an object")
    return state


def load_state() -> dict:
    """The state, {} when there is none. A corrupt one (a power cut that
    kept the rename and lost the data, a disk error) is kept aside as
    state.json.corrupt and the run goes on from the one before it
    (state.json.prev): it extracts the last run's records again, the same
    events under the same source_id, which queries dedupe. Starting over
    from {} instead sent snapshots the last runs had sent, under their
    ids with a later time (crash points, docs/guarantees.md); that is
    left for when neither file reads (client review 2026-11-20, M1)."""
    prev = STATE.with_name("state.json.prev")
    try:
        return _read_state(STATE)
    except FileNotFoundError:
        pass  # a first run, or a crash between save_state's two renames
    except (OSError, ValueError) as e:
        log(f"state.json unreadable ({type(e).__name__}): kept as state.json.corrupt, going on from the one before")
        with contextlib.suppress(OSError):
            os.replace(STATE, STATE.with_name("state.json.corrupt"))
    try:
        return _read_state(prev)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log(f"state.json.prev unreadable too ({type(e).__name__}): starting over")
        return {}


def save_state(state: dict) -> None:
    """Written whole to a temporary file and flushed to the disk, then put
    in place by rename, the last good state kept as state.json.prev: a
    crash at any point leaves one of them whole (crash points,
    docs/guarantees.md)."""
    tmp = STATE.with_name(".state.json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, indent=1, sort_keys=True))
        fh.flush()
        flush_fd(fh.fileno())
    if STATE.exists():
        os.replace(STATE, STATE.with_name("state.json.prev"))
    os.replace(tmp, STATE)
    fsync_dir(STATE.parent)  # both renames: either order of losing them falls back to a whole state


def rotate_log() -> None:
    try:
        if LOG.stat().st_size > 5 * 1024 * 1024:
            os.replace(LOG, LOG.with_suffix(".log.1"))
    except FileNotFoundError:
        pass


def take_lock(path: Path):
    """An exclusive lock on path, None when another run holds it."""
    fh = open(path, "a+")
    try:
        if WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


# In <archive_dir>/wtf, where the git mirror of a shipper up to 0.13.5 was: the
# one thing in that folder still written and read.
CLIENT_KEEP = "_polestar-client"


def keep_dir() -> Path:
    return REPO / CLIENT_KEEP


def keep_client() -> int:
    """Append the client's chunks not kept yet (by install, charId, seq) to
    our own copy of sent.jsonl: the client prunes its file to 8 days, ours
    only grows. Returns how many."""
    try:
        data = (client_dir() / "sent.jsonl").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    dst = keep_dir() / "sent.jsonl"

    def key(line: str):
        try:
            rec = json.loads(line)
        except ValueError:
            return None
        if not isinstance(rec, dict) or not isinstance(rec.get("text"), str):
            return None
        one: dict = {}
        add_chunk(one, rec["text"])
        return (str(rec.get("install")), *next(iter(one))) if one else None

    try:
        have = {key(ln) for ln in dst.read_text(encoding="utf-8", errors="replace").splitlines()}
    except FileNotFoundError:
        have = set()
    new = []
    for line in data.splitlines():
        k = key(line)
        if k is not None and k not in have:
            have.add(k)
            new.append(line + "\n")
    if new:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("a", encoding="utf-8") as fh:
            fh.writelines(new)
        log(f"polestar client: kept {len(new)} new chunks in {dst}")
    return len(new)


def _last_rec(lines: list[str]) -> int:
    """The index extract_recorder marks done for a chunk: its last record's."""
    for idx in range(len(lines) - 1, 0, -1):
        f = lines[idx].split("\t")
        if len(f) >= 2 and f[1].lstrip("-").isdigit():
            return idx
    return 0


def load_client(state: dict) -> None:
    """CLIENT = the client's live file, plus the kept chunks a run still has
    to send (a fresh state: all of them) and a day before those, so the
    sessions around them come out as they did the first time. Kept chunks
    already sent and older than the live file stay on disk: re-reading every
    one of them each run would grow without end."""
    live = client_chunks()
    kept = client_chunks(keep_dir())
    done = state.get("rec", {})
    todo = [e for k, (e, lines) in kept.items()
            if k not in live and done.get(f"{k[0]}:{k[1]}", 0) < _last_rec(lines)]
    since = min(todo) - 86400 if todo else min((e for e, _ in live.values()), default=float("inf"))
    CLIENT.clear()
    CLIENT.update({k: v for k, v in kept.items() if v[0] >= since})
    merge_chunks(CLIENT, live)
    if CLIENT:
        log(f"polestar client: {len(CLIENT)} chunks ({len(live)} in {client_dir() / 'sent.jsonl'}, "
            f"{len(kept)} kept)")


# ---------------------------------------------------------------------------
# Archive: the versions of the files the readers read
# ---------------------------------------------------------------------------

def wait_quiet(wtf: Path) -> bool:
    """True once no file under WTF changed for QUIET_S seconds."""
    deadline = time.time() + QUIET_MAX_WAIT_S
    while True:
        newest = max((p.stat().st_mtime for p in wtf.rglob("*") if p.is_file()), default=0)
        if time.time() - newest >= QUIET_S:
            return True
        if time.time() > deadline:
            return False
        time.sleep(QUIET_S)


def git(*args: str, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        r = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, **NO_WINDOW)
    except subprocess.TimeoutExpired:  # (git_import, the only caller: a git that hangs never holds a run)
        raise RuntimeError(f"git {args[0]} in {REPO}: no answer in {timeout:.0f} s") from None
    if check and r.returncode:  # git's own words in the log, not just "exit status 128"
        raise RuntimeError(f"git {args[0]} in {REPO}: {r.stderr.strip() or r.returncode}")
    return r


def addon_meta(d: Path) -> dict | None:
    """An AddOns folder's .toc fields (its own-named .toc first), None when
    it has no .toc (not an addon)."""
    tocs = sorted(d.glob("*.toc"), key=lambda p: (p.stem != d.name, p.name)) if d.is_dir() else []
    if not tocs:
        return None
    meta: dict[str, str] = {}
    for line in tocs[0].read_text(encoding="utf-8-sig", errors="replace").splitlines():
        m = re.match(r"^##\s*([A-Za-z-]+)\s*:\s*(.*)$", line)
        if m and m.group(1) not in meta:
            meta[m.group(1)] = m.group(2).strip()
    return meta


def addon_list() -> str:
    rows = []
    base = WOW / "Interface" / "AddOns"
    for d in sorted(base.iterdir() if base.is_dir() else []):
        meta = addon_meta(d)
        if meta is None:
            continue
        title = re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", meta.get("Title", d.name))
        rows.append(f"{d.name}\t{meta.get('Version', '')}\t{meta.get('Interface', '')}\t{title}")
    return "addon\tversion\tinterface\ttitle\n" + "\n".join(rows) + "\n"


def archive_on() -> bool:
    """The file versions (step 1): on unless the config says `wtf_archive = false`."""
    v = CONFIG.get("wtf_archive", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


# The version store (owner, 2026-11-29, on learning that the archive needed
# git: "Whyyyyy ???? Git ???? Wtf"; his friends' gaming PCs have none, and
# without it the shipper kept no version of any file and said so in its own
# log only). The shipper keeps the versions itself now, with the standard
# library, in <archive_dir>/versions:
#   objects/<2 hex>/<62 hex>  one content of a file, named by its SHA-256,
#                             zlib: "F\n" and the content, or "D <base>
#                             <depth>\n", a JSON list of line runs, "\n"
#                             and the bytes of its own (line_delta): the
#                             content as lines of an earlier one
#   list/<ms>-<id>.json.z     one version: which content each file had, its
#                             time and size, each character folder's time,
#                             the addon list (zlib JSON). <ms> orders them.
#   git-import.json           how far an older git archive was taken over
# Only the files a reader reads (ARCHIVED_SOURCES): on the owner's archive
# the git mirror held 244 MB of other files' versions next to 208 MB of
# these. Every file is written under a temp name and renamed, objects before
# the version that names them, so a crash leaves versions that read whole.
#
# Measured on that archive (131 versions over 11 days, 855 distinct contents;
# a .bak is nearly always an earlier save, so it costs a name): git held
# 184 MB as it sat and 34 to 42 MB once packed; one zlib per content is
# 26.7 MB; with line deltas 17.9 MB. Chunks cut at line boundaries and
# stored once (27 to 31 MB) do no better than whole files: ForeverDB's file
# changes 2,376 of its 155,574 lines per save, spread all over, and
# Auctionator's is one 1.76 MB line that differs from its start at each save.
# Hence deltas by line, and for that one file ONCE_A_DAY: it holds its own
# 21 days of prices per day (the addon's price_history_days), so one content
# a day loses a reader of prices nothing: its first save of a day is kept,
# and its .bak (the save before, a second 0.3 MB a day) never. A reader of
# something else in it would lose its states within a day. Nothing is ever
# deleted from the store.
STORE = "versions"
DELTA_CHAIN = 10  # deltas between a content and a whole copy, at most
ONCE_A_DAY = ("Auctionator",)
# The takeover of an older git archive (git_import) and the walk of the
# versions for a new reader (archive_history): a slice a run.
ARCHIVE_HISTORY_S = 20.0  # of one run; the next run goes on from the version it stopped at
ARCHIVE_HISTORY_MAX_S = 60.0  # git_import: no git call of a run goes past this (a commit that slow is a failed try)
ARCHIVE_GIT_S = 10.0  # git_import: one git call (a file of one commit: milliseconds)
ARCHIVE_RETRY_S = 86400.0  # after a failed try, before the next


def store_dir() -> Path:
    return ARCHIVE / STORE


def write_whole(path: Path, data: bytes) -> None:
    """`data` at `path`, whole or not at all: written under a temp name next
    to it, flushed to the disk, then renamed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        flush_fd(fh.fileno())
    os.replace(tmp, path)
    fsync_dir(path.parent)


def line_delta(base: list[bytes], new: list[bytes]) -> tuple[list[list[int]], bytes]:
    """`new` as runs of `base`'s lines ([first, count]) and bytes of its own
    ([count]), with those bytes. One pass: a line is looked for where the
    last run would go on, one line either side of it (a line replaced or
    added), then anywhere. Not the smallest delta, always an exact one."""
    where: dict[bytes, int] = {}
    for i, ln in enumerate(base):
        where.setdefault(ln, i)
    ops: list[list[int]] = []
    own = bytearray()
    at = 0
    for ln in new:
        p = next((i for i in (at, at + 1, at - 1) if 0 <= i < len(base) and base[i] == ln), None)
        if p is None:
            p = where.get(ln)
        if p is None:
            if ops and len(ops[-1]) == 1:
                ops[-1][0] += len(ln)
            else:
                ops.append([len(ln)])
            own += ln
            at += 1
            continue
        if ops and len(ops[-1]) == 2 and ops[-1][0] + ops[-1][1] == p:
            ops[-1][1] += 1
        else:
            ops.append([p, 1])
        at = p + 1
    return ops, bytes(own)


def undelta(base: bytes, ops: list[list[int]], own: bytes) -> bytes:
    lines = base.splitlines(keepends=True)
    out, at = [], 0
    for op in ops:
        if len(op) == 2:
            out += lines[op[0]:op[0] + op[1]]
        else:
            out.append(own[at:at + op[0]])
            at += op[0]
    return b"".join(out)


def obj_path(sha: str) -> Path:
    return store_dir() / "objects" / sha[:2] / sha[2:]


def obj_read(sha: str) -> tuple[bytes, int]:
    """(the content named `sha`, how many deltas it took). Checked against
    its name: a damaged object raises, it never reads as something else."""
    raw = zlib.decompress(obj_path(sha).read_bytes())
    head, _, rest = raw.partition(b"\n")
    if head == b"F":
        data, depth = rest, 0
    else:
        _kind, base, n = head.decode("ascii").split()
        ops, _, own = rest.partition(b"\n")
        data, depth = undelta(obj_read(base)[0], json.loads(ops), own), int(n)
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"version store: object {sha[:12]} doesn't read back as it was written")
    return data, depth


def obj_write(data: bytes, base: str | None = None) -> str:
    """Keeps `data` and returns its name. As a delta of `base` (the same
    file's content before) when that takes under half a whole copy and
    `base` isn't DELTA_CHAIN deltas deep already; checked to read back."""
    sha = hashlib.sha256(data).hexdigest()
    if obj_path(sha).exists():
        return sha
    body = zlib.compress(b"F\n" + data, 6)
    if base and base != sha:
        with contextlib.suppress(OSError, ValueError, zlib.error):  # a base that doesn't read: a whole copy
            old, depth = obj_read(base)
            if depth < DELTA_CHAIN:
                ops, own = line_delta(old.splitlines(keepends=True), data.splitlines(keepends=True))
                delta = zlib.compress(f"D {base} {depth + 1}\n".encode("ascii")
                                      + json.dumps(ops, separators=(",", ":")).encode("ascii") + b"\n" + own, 6)
                if len(delta) * 2 < len(body) and undelta(old, ops, own) == data:
                    body = delta
    write_whole(obj_path(sha), body)
    return sha


def version_files() -> list[Path]:
    """The versions kept, oldest first."""
    d = store_dir() / "list"
    return sorted(d.glob("*.json.z")) if d.is_dir() else []


def version_id(p: Path) -> str:
    return p.name.partition("-")[2].removesuffix(".json.z")


def version_read(p: Path) -> dict:
    man = json.loads(zlib.decompress(p.read_bytes()))
    if not isinstance(man, dict) or not isinstance(man.get("files"), dict):
        raise ValueError(f"version store: {p.name} is not a version")
    return man


def version_write(ms: int, vid: str, man: dict) -> None:
    write_whole(store_dir() / "list" / f"{ms:013d}-{vid}.json.z",
                zlib.compress(json.dumps(man, sort_keys=True, separators=(",", ":")).encode("utf-8"), 6))


def _same_day(a_ns, b_ns) -> bool:
    return (isinstance(a_ns, int) and isinstance(b_ns, int)
            and time.localtime(a_ns / 1e9)[:3] == time.localtime(b_ns / 1e9)[:3])


def archive() -> bool:
    """Keeps a version of the files the readers read (ARCHIVED_SOURCES) when
    the content of one of them changed since the last version, or one came
    or went. True when it wrote one. A version says, per file, which content
    it had, with the time the game wrote it (the observation time the live
    run reads: docs/contract.md, "Times") and its size, and per character
    folder its newest file's time, which dates a character Polestar doesn't
    track (roster). A file rewritten with the same content moves only its
    time: no version for that, the next one carries it. A file whose time
    and size are the last version's isn't read at all. A last version that
    doesn't read (a damaged disk) never stops the next: the one before it
    is compared with."""
    src = WOW / "WTF"
    listed = version_files()
    was: dict = {}
    for p in reversed(listed):
        with contextlib.suppress(OSError, ValueError, zlib.error):
            was = version_read(p)["files"]
            break
    files: dict[str, list] = {}
    changed = 0
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src).as_posix()
        if not ARCHIVED_SOURCES.match(rel) or not p.is_file():
            continue
        st = p.stat()
        old = was.get(rel)
        daily = p.name.removesuffix(".bak").removesuffix(".lua") in ONCE_A_DAY
        if daily and p.name.endswith(".bak"):
            continue
        if old and ((old[1], old[2]) == (st.st_mtime_ns, st.st_size) or (
                daily and _same_day(old[1], st.st_mtime_ns))):
            files[rel] = old
            continue
        data = p.read_bytes()
        sha = obj_write(data, old[0] if old else None)
        files[rel] = [sha, st.st_mtime_ns, len(data)]
        changed += not old or old[0] != sha
    if not changed and set(files) == set(was):
        return False
    folders = {}
    for acct in accounts(src):
        for d in char_folders(acct):
            newest = max((f.stat().st_mtime_ns for f in d.rglob("*") if f.is_file()), default=None)
            if newest is not None:
                folders[d.relative_to(src).as_posix()] = newest
    now = time.time()
    man = {"v": 1, "t": int(now), "files": files, "folders": folders,
           "addons": obj_write(addon_list().encode("utf-8"))}
    ms = max(int(now * 1000), int(listed[-1].name[:13]) + 1 if listed else 0)  # after the last one, whatever the clock
    version_write(ms, hashlib.sha256(json.dumps(man, sort_keys=True).encode("utf-8")).hexdigest()[:20], man)
    log(f"archive: version {len(listed) + 1} kept, {changed} files changed")
    return True


def versions_report() -> dict:
    """Whether this PC keeps versions, for the setup report and the run's
    summary: `versions`, how many it holds, or `versions_off`, why it keeps
    none (the setting, or what stopped this run's)."""
    if not archive_on():
        return {"versions_off": "wtf_archive = false"}
    if ARCHIVE_ERROR:
        return {"versions_off": ARCHIVE_ERROR}
    return {"versions": len(version_files())}


def versions_note() -> str:
    rep = versions_report()
    return (f"; file versions kept: {rep['versions']}" if "versions" in rep
            else f"; file versions NOT kept: {rep['versions_off']}")


def _show(c: str, path: str, timeout: float | None = None) -> bytes | None:
    try:
        r = subprocess.run(["git", "-C", str(REPO), "show", f"{c}:{path}"], capture_output=True, timeout=timeout,
                           **NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"git show in {REPO}: no answer in {timeout:.0f} s") from None
    return r.stdout if r.returncode == 0 else None


def _failed(before, error: Exception, now: float) -> dict:
    """A failed try's mark: how many in a row, why, when, and the next try
    no sooner than ARCHIVE_RETRY_S later."""
    n = int(before.get("n") or 0) + 1 if isinstance(before, dict) else 1
    return {"n": n, "error": f"{type(error).__name__}: {str(error)[:200]}", "at": now, "retry": now + ARCHIVE_RETRY_S}


def _waits(failed, now: float) -> bool:
    """A failed try that waits for its next (a clock that was set back never
    makes it wait longer than ARCHIVE_RETRY_S)."""
    try:
        return 0 < float((failed or {}).get("retry") or 0) - now <= ARCHIVE_RETRY_S
    except (AttributeError, TypeError, ValueError):
        return False


def git_mark() -> dict:
    try:
        mark = json.loads((store_dir() / "git-import.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return mark if isinstance(mark, dict) else {}


def git_import_pending() -> bool:
    """A git archive of a shipper up to 0.13.5 whose versions aren't all in
    the store yet."""
    return REPO.joinpath(".git").is_dir() and not git_mark().get("done")


class _GitClock:
    """The time a run's git calls may take: ARCHIVE_GIT_S each, none past
    ARCHIVE_HISTORY_MAX_S since the start (no bound without a budget)."""

    def __init__(self, budget: float | None):
        self.budget, self.began = budget, time.monotonic()

    def wait(self) -> float | None:
        if self.budget is None:
            return None
        if (left := self.began + ARCHIVE_HISTORY_MAX_S - time.monotonic()) <= 0:
            raise RuntimeError(f"the git archive's commits took more than a run's {ARCHIVE_HISTORY_MAX_S:.0f} s")
        return min(ARCHIVE_GIT_S, left)

    def spent(self) -> bool:
        return self.budget is not None and time.monotonic() - self.began > self.budget


def _git_commits(clock: _GitClock) -> list[list[str]]:
    """[commit, its time] of the old archive, oldest first."""
    if not shutil.which("git"):
        raise RuntimeError("git not found, and the old archive is a git repository")
    if git("rev-parse", "-q", "--verify", "HEAD", check=False, timeout=clock.wait()).returncode:
        return []
    return [ln.split() for ln in git("log", "--reverse", "--format=%H %ct", timeout=clock.wait()).stdout.splitlines()]


def _git_capture(c: str, clock: _GitClock) -> tuple[dict, dict | None]:
    """(path -> mtime ns, the folders) of a commit's capture manifest; none
    for a commit from before it."""
    try:
        capture = json.loads(_show(c, CAPTURE_FILE, clock.wait()) or b"{}")
    except ValueError:
        capture = {}
    capture = capture if isinstance(capture, dict) else {}
    times = capture.get("mtime_ns") if isinstance(capture.get("mtime_ns"), dict) else {}
    return times, capture.get("folders") if isinstance(capture.get("folders"), dict) else None


def _git_files(c: str, times: dict, held: dict, was: dict, clock: _GitClock) -> tuple[dict, dict, str | None]:
    """(the version's files, path -> (git blob, our name, size) for the next
    commit, the addon list's name) of a commit: a blob the commit before
    had is not read again."""
    files, now_held, addons = {}, {}, None
    for row in git("ls-tree", "-r", "-z", c, timeout=clock.wait()).stdout.split("\0"):
        meta, _, path = row.partition("\t")
        if not (ARCHIVED_SOURCES.match(path) or path == ADDONS_FILE):
            continue
        blob = meta.split()[2]
        if held.get(path, ("",))[0] == blob:
            _blob, sha, size = held[path]
        else:
            data = _show(c, path, clock.wait())
            if data is None:  # listed, so it is there: a version without it would be a lie
                raise RuntimeError(f"git show in {REPO}: {Path(path).name} of commit {c[:12]} not read")
            sha, size = obj_write(data, (was.get(path) or [None])[0]), len(data)
        now_held[path] = (blob, sha, size)
        if path == ADDONS_FILE:
            addons = sha
        else:
            ns = times.get(path)
            files[path] = [sha, ns if isinstance(ns, int) and not isinstance(ns, bool) else None, size]
    return files, now_held, addons


class _GitProgress:
    """The git import's mark (git_mark), moved on after each commit taken
    over: what a failure halfway keeps."""

    def __init__(self, mark: dict):
        self.mark = mark


def _git_take_over(progress: _GitProgress, clock: _GitClock) -> bool:
    """The commits after the mark's, each one version, until the budget is
    spent: True when every commit was taken."""
    commits = _git_commits(clock)
    ids = [c for c, _ct in commits]
    after = progress.mark.get("after")
    first = ids.index(after) + 1 if after in ids else 0
    before = next((p for p in version_files() if first and version_id(p) == ids[first - 1]), None)
    was = version_read(before)["files"] if before else {}
    held: dict[str, tuple[str, str, int]] = {}  # path -> its git blob, our name for it, its size, a commit ago
    ms, read = 0, 0
    for i, (c, ct) in enumerate(commits):
        ms = max(int(ct) * 1000, ms + 1)  # the commits' own order, also inside one second
        if i < first:
            continue
        if read and clock.spent():  # one commit a run at least
            return False
        times, folders = _git_capture(c, clock)
        files, held, addons = _git_files(c, times, held, was, clock)
        version_write(ms, c, {"v": 1, "t": int(ct), "files": files, "folders": folders, "addons": addons,
                              "git": True})
        was, read = files, read + 1
        progress.mark = {**progress.mark, "after": c, "read": int(progress.mark.get("read") or 0) + 1}
    return True


def git_import(budget: float | None = ARCHIVE_HISTORY_S, now: float | None = None) -> bool:
    """Takes an older shipper's git archive over into the store, once: each
    commit becomes a version under the commit's own id, with the files the
    readers read, the times its capture manifest gave them (a commit from
    before the manifest: none, and its files are dated at the commit's time,
    archived_versions) and the commit's time for its place in the order, so
    it reads back as git gave it. After the last commit git is never called
    again, and <archive_dir>/wtf can be deleted but for its CLIENT_KEEP
    folder. True when nothing is left to take over.

    Bounded as the history walk is: `budget` seconds a run, then the next
    run goes on after the commit it reached (None, --backfill and
    --reextract: all of it now, whatever a failed try said). Every git call
    has ARCHIVE_GIT_S and none goes past ARCHIVE_HISTORY_MAX_S. A git that
    is missing, fails or hangs is never taken for done: what was taken over
    stays, the count and the error go in the mark, the log and the run's
    summary, and the next try comes ARCHIVE_RETRY_S later at the soonest."""
    if not git_import_pending():
        return True
    now = time.time() if now is None else now
    mark = git_mark()
    if budget is not None and _waits(mark.get("failed"), now):
        return False
    done, error = False, None
    progress = _GitProgress(mark)
    try:
        done = _git_take_over(progress, _GitClock(budget))
    except Exception as e:  # noqa: BLE001 - whatever stopped it, it isn't done; the mark and the log keep it
        error = e
    mark = progress.mark
    said = f"archive: {mark.get('read') or 0} versions of the old git archive taken over"
    if error is not None:
        mark["failed"] = _failed(mark.get("failed"), error, now)
        said += (f" so far; failed (try {mark['failed']['n']}): {mark['failed']['error']}; the next try no sooner "
                 f"than {iso(mark['failed']['retry'])}")
    elif not done:
        mark.pop("failed", None)
        said += " so far; the next run goes on"
    else:
        mark = {"done": now, "read": int(mark.get("read") or 0)}
        said += (f", all of them: git is not used again, and everything in {REPO} can be deleted "
                 f"except {CLIENT_KEEP}")
    write_whole(store_dir() / "git-import.json", json.dumps(mark, sort_keys=True).encode("utf-8"))
    log(said)
    return done and error is None


def archived_versions(after: str | None = None, names: tuple[str, ...] = ()):
    """Each version kept, oldest first, rebuilt in a temp folder: yields
    (its id, that folder's WTF tree, whether its character folders are
    dated). `names`: only the versions that changed one of these account
    files (SavedVariables/<name>.lua); `after`: only those after that
    version, all of them when it isn't among them. Each rebuilt file gets
    back the time it had when it was captured, so the extractors date it as
    the live run did, and each character folder gets a `_captured` file at
    its newest time, so roster dates it as the live run did. A version
    without a file's time (taken over from a git commit older than the
    capture manifest) dates that file at the version's time and lists it in
    APPROX: observed() labels those events `at_basis: "commit"`. A content
    or a version that doesn't read back is left out and logged: the file is
    then absent from that version, never there with other bytes."""
    want = re.compile("Account/[^/]+/SavedVariables/(?:" + "|".join(map(re.escape, names)) + r")\.lua") if names else None
    listed = version_files()
    ids = [version_id(p) for p in listed]
    first = ids.index(after) + 1 if after in ids else 0
    was: dict = {}
    for i, p in enumerate(listed):
        try:
            man = version_read(p)
        except (OSError, ValueError, zlib.error) as e:
            log(f"archive: version {p.name} not read ({type(e).__name__}): left out")
            continue
        files = man["files"]
        moved = want is None or any(want.fullmatch(k) and (was.get(k) or [None])[0] != (files.get(k) or [None])[0]
                                    for k in files.keys() | was.keys())
        was = files
        if i < first or not moved:
            continue
        folders = man.get("folders") if isinstance(man.get("folders"), dict) else None
        with tempfile.TemporaryDirectory() as tmp:
            for rel, (sha, ns, _size) in files.items():
                if not ARCHIVED_SOURCES.match(rel) or ".." in rel.split("/"):
                    continue
                try:
                    data = obj_read(sha)[0]
                except (OSError, ValueError, zlib.error) as e:
                    log(f"archive: {Path(rel).name} of version {ids[i][:12]} not read ({type(e).__name__}): left out")
                    continue
                dst = Path(tmp) / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                if isinstance(ns, int) and not isinstance(ns, bool):
                    os.utime(dst, ns=(ns, ns))
                else:
                    os.utime(dst, (int(man.get("t") or 0), int(man.get("t") or 0)))
                    APPROX.add(dst)
            for rel, ns in (folders or {}).items():
                if isinstance(ns, int) and not isinstance(ns, bool) and re.fullmatch(r"Account/[^/]+/[^/]+/[^/]+", rel) \
                        and ".." not in rel.split("/"):
                    mark = Path(tmp) / rel / "_captured"
                    mark.parent.mkdir(parents=True, exist_ok=True)
                    mark.touch()
                    os.utime(mark, ns=(ns, ns))
            try:
                yield ids[i], Path(tmp), folders is not None
            finally:
                APPROX.clear()


def backfill(state: dict, out: Out) -> None:
    """Re-extract every version kept with `state`: what it doesn't already
    hold. With the normal checkpoint (--backfill), the records a past run
    missed or a new version reads for the first time; with an empty one
    (reextract), everything. An older shipper's git archive is taken over
    first, all of it (git_import)."""
    if not git_import(None):
        log("backfill: the old git archive is not all taken over (the log line above says why): "
            "the versions it still holds are not read")
    if not version_files():
        log("backfill: no version kept yet" if archive_on() else "backfill: no versions (wtf_archive = false)")
        return
    for _id, tree, dated in archived_versions():
        # Without dated folders, a character Polestar doesn't track would read
        # as seen at rebuild time: those are left to the current tree.
        extract_tree(tree, state, out, live=dated)


# The archive's history, sent by itself (owner, 2026-11-29: "it has to be
# automatic when files are detected for my friends and myself"). A reader
# sends a file's state from the day it first runs on a PC; the states the
# file had before are in the archive's versions, and only --backfill read
# those (found 2026-11-29: ForeverDB's talent builds and worn gear went from
# the day the reader arrived and never from before). ARCHIVE_READERS lists
# the readers whose history the archive holds, by extract_tree step:
#   its revision; the account files (SavedVariables/<name>.lua) whose
#   versions hold that history; the ids of the events that are history (a
#   `<part>_format` event says what the reader can't read now, not what
#   was); and those ids as an older shipper wrote them ({today's: then}),
#   so a renamed kind isn't sent a second time.
# state["archive_history"]["readers"] keeps, per reader, the revision that
# last walked this PC's archive. A reader with none there (a PC that gets
# this release, a release that adds a reader) or a lower one (raise the
# revision here when a reader's events change and the past has to go again
# under its new ids) is owed, and archive_history walks the archive for the
# owed readers alone. Each of the five was checked on a real archive
# (2026-11-29): its replayed events carry the addon's own time and the
# file's content of then, and a full --backfill there gave nothing else
# that PC had not sent.
ARCHIVE_READERS: dict[str, tuple[int, tuple[str, ...], tuple[str, ...], dict[str, str]]] = {
    "foreverdb-armory": (1, ("ForeverDB",), ("foreverdb:talents:", "foreverdb:gear:"), {}),
    "foreverdb": (1, ("ForeverDB", "DataStore", "DataStore_Characters", "DataStore_Currencies", "Syndicator"),
                  tuple(f"{source}:pvp:" for source in PVP_SOURCES), {}),
    "foreverdb-quest-kill-pace": (1, ("ForeverDB",), ("quest_kill_pace:",), {"quest_kill_pace:": "kill_speed:"}),
    "altoholic-gear": (1, ("DataStore", "DataStore_Characters", "DataStore_Inventory", "DataStore_Containers"),
                       ("gear:altoholic:", "bags:altoholic:"), {}),
    "altoholic": (1, ("DataStore", "DataStore_Characters", "DataStore_Spells", "DataStore_Reputations",
                      "DataStore_Stats", "DataStore_Agenda"),
                  tuple(f"altoholic:{kind}:" for kind in ("spells", "reps", "stats", "lockouts", "sheet")), {}),
}


def sent_ids(prefixes: tuple[str, ...]) -> set[str]:
    """The source_ids beginning with one of `prefixes` among what this PC
    sent (sent/) or still has to send (spool/)."""
    needles = [b'"source_id":"' + p.encode() for p in prefixes]
    ids: set[str] = set()
    lines: list[bytes] = []
    for f in sorted(SENT.glob("*.gz")) if SENT.is_dir() else []:
        lines += sent_lines(f)[0]
    for f in sorted(SPOOL.glob("*.ndjson")) if SPOOL.is_dir() else []:
        lines += f.read_bytes().splitlines()
    for ln in lines:
        if any(n in ln for n in needles):
            try:
                ids.add(json.loads(ln)["source_id"])
            except (ValueError, KeyError, TypeError):
                continue
    return ids


def _archive_mark(state: dict) -> dict:
    mark = state.get("archive_history")
    return mark if isinstance(mark, dict) else {}


def archive_due(state: dict, now: float | None = None) -> dict[str, int]:
    """The readers whose history in the archive this PC is owed, {step: its
    revision}: no revision marked for it, or a lower one. None while a
    failed try waits for the next (ARCHIVE_RETRY_S after it; a clock that
    was set back never makes it wait longer than that)."""
    mark = _archive_mark(state)
    if _waits(mark.get("failed"), time.time() if now is None else now):
        return {}
    try:
        done = {str(name): int(rev) for name, rev in (mark.get("readers") or {}).items()}
    except (AttributeError, TypeError, ValueError):  # a mark this shipper didn't write: nothing is known done
        done = {}
    return {name: reader[0] for name, reader in ARCHIVE_READERS.items() if done.get(name, 0) < reader[0]}


def archive_note(state: dict) -> str:
    """The failed tries of the archive history and of the old git archive's
    takeover, for the end of a run's summary: said at every run with events
    until a try goes through."""
    out = ""
    for what, failed in (("archive history", _archive_mark(state).get("failed")),
                         ("old git archive", git_mark().get("failed"))):
        if isinstance(failed, dict):
            out += (f"; {what}: failed {failed.get('n')} times in a row, the last at {iso(failed.get('at') or 0)} "
                    f"({failed.get('error')}); the next try no sooner than {iso(failed.get('retry') or 0)}")
    return out


def _history_walk(mark: dict, owed: dict) -> dict:
    """The walk under way, when it reads the readers owed now; else a new one."""
    walk = json.loads(json.dumps(mark.get("walk") or {}))  # a copy: the mark changes at the end, at once
    if not (isinstance(walk.get("readers"), dict) and walk["readers"]
            and all(owed.get(name) == rev for name, rev in walk["readers"].items())):
        walk = {"readers": owed, "after": None, "own": {}, "read": 0, "sent": {}}
    return walk


def _walk_versions(walk: dict, readers: dict, names: tuple[str, ...], held: Held,
                   budget: float) -> tuple[bool, int, Exception | None]:
    """The kept versions after the walk's last one, through the readers'
    steps, into `held`, until the budget is spent: (done, versions read,
    what stopped it)."""
    began, read = time.monotonic(), 0
    try:
        for commit, tree, dated in archived_versions(walk["after"], names):
            if read and time.monotonic() - began > budget:  # one version a run at least: it always ends
                return False, read, None
            extract_tree(tree, walk["own"], held, live=dated, only=frozenset(readers))
            walk["after"], read = commit, read + 1
    except Exception as e:  # noqa: BLE001 - whatever stopped it, it isn't done; the mark and the log keep it
        return True, read, e
    return True, read, None


def _send_unsent(held: Held, prefixes: tuple[str, ...], then: dict, out: Out) -> tuple[list, list]:
    """(the walk's events, those this PC never sent): the latter emitted."""
    events = [e for e in held.events if str(e.get("source_id", "")).startswith(prefixes)]
    known = out.ids | {next((new + i[len(old):] for old, new in then.items() if i.startswith(old)), i)
                       for i in (sent_ids(prefixes + tuple(then)) if events else ())}
    fresh = [e for e in events if e["source_id"] not in known]
    for e in fresh:
        out.emit(e)
    return events, fresh


def _history_mark(mark: dict, walk: dict, done: bool, error: Exception | None,
                  now: float) -> tuple[dict, str]:
    """The state's new archive_history mark, and the end of the log line."""
    new: dict = {"readers": dict(mark.get("readers") or {}) if isinstance(mark.get("readers"), dict) else {}}
    if error is not None:
        new["failed"] = _failed(mark.get("failed"), error, now)
        new["walk"] = walk
        return new, (f"; failed (try {new['failed']['n']}): {new['failed']['error']}; the next try no sooner than "
                     f"{iso(new['failed']['retry'])}")
    if not done:
        new["walk"] = walk
        return new, "; the next run goes on"
    new["readers"].update(walk["readers"])
    new["last"] = {"at": now, "read": walk["read"], "sent": walk["sent"]}
    return new, ""


def archive_history(state: dict, out: Out, budget: float = ARCHIVE_HISTORY_S, now: float | None = None) -> None:
    """The owed readers' history (archive_due), from the versions kept
    (archived_versions), by itself. One walk for all that is owed when it
    starts: only the
    versions that changed one of their files are rebuilt, and only their
    steps run on them, with a checkpoint of the walk's own, so the run's
    checkpoint and every other feed are as they were. A reader owed later
    gets a walk of its own after this one.

    Nothing goes twice: an event whose id this PC already sent, has in the
    spool, or made earlier in this run (`out` remembers those: out.watch) is
    left out, under the id an older shipper gave it too. A PC whose sent/
    was emptied sends them again with the same ids, times and content, and
    the server keeps one (docs/contract.md, `source_id`).

    Bounded: after `budget` seconds it stops at the version it reached and
    the next run goes on. It waits for an older shipper's git archive to be
    taken over whole (git_import), so the walk starts at the oldest version
    there is. A try that failed (an event couldn't be written) is never
    taken for done: what it read before the
    failure is sent and kept, the count and the error go in the mark, the
    log and the run's summary (archive_note), and the next try comes
    ARCHIVE_RETRY_S later at the soonest, at no cost until then. It goes on
    trying, so it ends by itself the day the cause is gone."""
    now = time.time() if now is None else now
    owed = archive_due(state, now)
    if not owed or git_import_pending() or not version_files():
        return  # nothing owed, a failed try that waits, or no versions (yet): asked again when there are
    mark = _archive_mark(state)
    walk = _history_walk(mark, owed)
    was = json.dumps(walk)
    readers = {name: ARCHIVE_READERS[name] for name in walk["readers"]}
    names = tuple(sorted({f for r in readers.values() for f in r[1]}))
    prefixes = tuple(p for r in readers.values() for p in r[2])
    then = {old: new for r in readers.values() for new, old in r[3].items()}
    held, events, fresh = Held(), [], []
    done, read, error = _walk_versions(walk, readers, names, held, budget)
    try:
        events, fresh = _send_unsent(held, prefixes, then, out)
    except Exception as e:  # noqa: BLE001 - not written: this run read nothing, as far as the mark goes
        error, walk, read, fresh = error or e, json.loads(was), 0, []
    walk["read"] += read
    for e in fresh:
        name = next(n for n, r in readers.items() if e["source_id"].startswith(r[2]))
        walk["sent"][name] = walk["sent"].get(name, 0) + 1
    said = (f"archive history ({', '.join(readers)}): {walk['read']} archived versions read"
            + ("" if done and error is None else " so far")
            + f", {len(fresh)} events this PC never sent ({len(events) - len(fresh)} it had); "
            + f"per reader since the walk began {json.dumps(walk['sent'])}")
    state["archive_history"], end = _history_mark(mark, walk, done, error, now)
    log(said + end)


# ---------------------------------------------------------------- Polestar Recorder

# The installers (install and update, Mac and Windows) put Polestar Recorder
# in the AddOns folder: it isn't on CurseForge, and a friend unzipping it by
# hand got the folder depth wrong. The official release zip from its GitHub
# repo, at an exact version, checked against the SHA-256 the release's own
# SHA256SUMS lists. Bumped by hand, not by Dependabot (the checksum moves
# with the version): set both from https://github.com/fitzforge/polestar/releases
# (the Polestar_Recorder-<v>.zip line of SHA256SUMS), then run
# tests/test_recorder_install.py.
RECORDER_VERSION = "0.5.0"
RECORDER_SHA256 = "e8043a23a0ba88b9e629cfa91031333b6a376375d0aa399e7ff8c2ae497bed9f"
RECORDER_URL = ("https://github.com/fitzforge/polestar/releases/download/"
                f"v{RECORDER_VERSION}/Polestar_Recorder-{RECORDER_VERSION}.zip")
RECORDER_DIR = "Polestar_Recorder"


class RecorderError(Exception):
    pass


def _version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def recorder_version(addons: Path) -> str | None:
    """The version in an installed Recorder's .toc; None when there is none."""
    toc = addons / RECORDER_DIR / f"{RECORDER_DIR}.toc"
    try:
        text = toc.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    m = re.search(r"^## Version:\s*(\S+)", text, re.M)
    return m.group(1) if m else ""


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wow-forever-coach installer"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read(20 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RecorderError(f"download failed: {getattr(e, 'reason', e)}") from e


def install_recorder(wow: Path, fetch=_download, url: str | None = None, sha256: str | None = None) -> str:
    """Puts the pinned Polestar Recorder in <wow>/Interface/AddOns, unless
    the same or a newer one is there already. The zip's files land in
    AddOns/Polestar_Recorder/ (its .toc directly inside), replacing the old
    folder in one rename. The game's saved data lives under WTF/, which this
    never touches."""
    if not wow.is_dir():
        raise RecorderError(f"no WoW folder at {wow}")
    addons = wow / "Interface" / "AddOns"
    have = recorder_version(addons)
    if have and _version(have) >= _version(RECORDER_VERSION):
        return f"Polestar Recorder {have} is already there: kept"
    data = fetch(url or RECORDER_URL)
    if hashlib.sha256(data).hexdigest() != (sha256 or RECORDER_SHA256):
        raise RecorderError("the download doesn't match its checksum: nothing changed")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise RecorderError(f"not a zip: {e}") from e
    names = z.namelist()
    for n in names:
        parts = n.replace("\\", "/").split("/")
        if n.startswith(("/", "\\")) or ".." in parts or parts[0] != RECORDER_DIR:
            raise RecorderError(f"unexpected path in the zip: {n}")
    if f"{RECORDER_DIR}/{RECORDER_DIR}.toc" not in names:
        raise RecorderError("no Polestar_Recorder.toc in the zip")
    addons.mkdir(parents=True, exist_ok=True)
    # Unpacked next to its place (one filesystem, so the swap is a rename),
    # under a dot name WoW doesn't list as an addon.
    tmp = Path(tempfile.mkdtemp(prefix=".wow-forever-coach-recorder-", dir=addons))
    try:
        z.extractall(tmp)
        for f in (tmp / RECORDER_DIR).rglob("*"):  # a handful of files, once per install
            if f.is_file():
                fsync_path(f)
        for d in [*(x for x in (tmp / RECORDER_DIR).rglob("*") if x.is_dir()), tmp / RECORDER_DIR, tmp]:
            fsync_dir(d)
        dest, old = addons / RECORDER_DIR, tmp / "old"
        if dest.exists():
            dest.rename(old)
        (tmp / RECORDER_DIR).rename(dest)
        fsync_dir(addons)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"Polestar Recorder {RECORDER_VERSION} installed in {addons}"
            + (f" (was {have})" if have else ""))


# ---------------------------------------------------------------- the preflight

# The addons and what each gives, as docs/videos/steps.json lists them
# ("addons" and "data"): the start page, the help and the pages' "Missing:"
# lines read that file; this copy is for the PC, and tests/test_preflight.py
# keeps it equal. Questie, WoWSims Exporter and Syndicator are still read
# when a player has them, but no longer suggested (owner, 2026-11-29):
# Altoholic's list covers the quests and its DataStore_Inventory and
# _Containers the gear and bags, ForeverDB's capture the talents.
ADDONS = [
    {"id": "polestar", "name": "Polestar", "dir": "Polestar", "required": True,
     "url": "https://www.curseforge.com/wow/addons/polestar",
     "what": "level times, guide steps, dungeon runs, the gear advice"},
    {"id": "recorder", "name": "Polestar Recorder", "dir": "Polestar_Recorder", "required": True,
     "url": "https://github.com/fitzforge/polestar/releases/latest", "what": "your play sessions, zone by zone"},
    {"id": "auctionator", "name": "Auctionator", "dir": "Auctionator", "required": False,
     "url": "https://www.curseforge.com/wow/addons/auctionator", "what": "prices from your own auction house scans"},
    {"id": "altoholic", "name": "Altoholic", "dir": "Altoholic", "required": False,
     "url": "https://www.curseforge.com/wow/addons/altoholic",
     "what": "your worn gear and your bags, your full /played from level 1, the quests you finished before Polestar, "
             "the recipes and spells you know, and the reputations, stats, lockouts, money and XP of every character"},
    {"id": "foreverdb", "name": "ForeverDB", "dir": "ForeverDB", "required": False,
     "url": "https://foreverdb.net",
     "what": "your own kill and drop counts, where quest objectives are, your pace between quest kills, what your class trainer asks per spell, your talents and worn gear, your PvP rank, where your gold came from and went (ForeverDB Helper), and what sold at the auction house"},
]
SETUP_FEED = "wow-setup"
HARD = 2  # the preflight's exit code when the install can't work as it is


def installed_addons(wow: Path) -> dict[str, str]:
    """ADDONS ids found in the AddOns folder, with their .toc version."""
    base = wow / "Interface" / "AddOns"
    out = {}
    for a in ADDONS:
        meta = addon_meta(base / a["dir"])
        if meta is not None:
            out[a["id"]] = meta.get("Version", "")
    return out


def recorder_on(wow: Path) -> bool | None:
    """Polestar Recorder's switch (PolestarRecorderDB.enabled, saved per WoW
    account; /psrec on sets it): True when it is on for any account, None
    when no account saved it yet (the game writes it at logout)."""
    seen = None
    for acct in accounts(wow / "WTF"):
        db = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar_Recorder.lua")), None) or {}
        rdb = db.get("PolestarRecorderDB")
        if isinstance(rdb, dict) and "enabled" in rdb:
            if rdb["enabled"] is True:
                return True
            seen = False
    return seen


def polestar_lite(wow: Path) -> bool | None:
    """Polestar's Lite Mode (v0.5.0: PolestarDB.settings.ui.mode "lite",
    saved per WoW account; /polestar lite and /polestar full switch it).
    Lite Mode stops the character sheets (PolestarDB.alts: level, money,
    zone, profession ranks) and the dungeon runs (instanceRuns); the level
    splits go on. True when any account is in it, False when an account
    saved Polestar's settings without it, None when none saved them yet."""
    seen = None
    for acct in accounts(wow / "WTF"):
        db = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar.lua")), None) or {}
        pdb = db.get("PolestarDB")
        settings = pdb.get("settings") if isinstance(pdb, dict) else None
        if not isinstance(settings, dict):
            continue
        ui = settings.get("ui")
        if isinstance(ui, dict) and ui.get("mode") == "lite":
            return True
        seen = False
    return seen


def saved_chars(wow: Path) -> int:
    """Characters with Polestar's saved data: played and logged out since
    the addons went in."""
    return sum(1 for acct in accounts(wow / "WTF") for d in char_sv_dirs(acct)
               if (d / "Polestar.lua").is_file() or (d / "Polestar_Recorder.lua").is_file())


def addons_off(wow: Path, installed: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Per character, the installed ADDONS ids it doesn't load: unticked in
    AddOns at character select (its AddOns.txt says "disabled"), or not
    listed there and off by default (the .toc's DefaultState). Characters
    with everything ticked are left out. The pages need it to tell "add
    Questie" from "Questie is there, tick it for this character"."""
    installed = installed_addons(wow) if installed is None else installed
    base = wow / "Interface" / "AddOns"
    dirs = {a["dir"]: a["id"] for a in ADDONS if a["id"] in installed}
    default_off = {i for d, i in dirs.items()
                   if str((addon_meta(base / d) or {}).get("DefaultState", "")).strip().lower() == "disabled"}
    out: dict[str, set[str]] = {}
    for acct in accounts(wow / "WTF"):
        for d in sorted(acct.glob("*/*")):
            if not d.is_dir() or d.parent.name == "SavedVariables":
                continue
            state: dict[str, bool] = {}
            f = d / "AddOns.txt"
            for line in (f.read_text(encoding="utf-8-sig", errors="replace").splitlines() if f.is_file() else ()):
                name, _, val = line.partition(":")
                if name.strip() in dirs and val.strip().lower() in ("enabled", "disabled"):
                    state[dirs[name.strip()]] = val.strip().lower() == "enabled"
            off = {i for i in dirs.values() if not state.get(i, i not in default_off)}
            if off:
                out.setdefault(char_of(d.name), set()).update(off)
    return {c: sorted(ids) for c, ids in sorted(out.items())}


def combatlog_report(wow: Path) -> dict:
    """The combat log as this PC has it, for the setup report: whether the
    Logs folder is there, how many WoWCombatLog*.txt it holds, the newest
    one's last write (its UTC day: the report changes at most once a day for
    it), and from that file's first COMBAT_LOG_VERSION line the version, the
    advanced flag and whether this shipper reads that layout (CL_LAYOUTS).
    No line, name or path. A fact not seen is None, never False or 0: an
    empty file says nothing of its layout."""
    logs_dir = wow / "Logs"
    out = {"folder": logs_dir.is_dir(), "files": 0, "newest": None, "version": None, "advanced": None,
           "readable": None}
    if not out["folder"]:
        return out
    stamped = []
    for p in logs_dir.glob("WoWCombatLog*.txt"):
        with contextlib.suppress(OSError):
            stamped.append((p.stat().st_mtime, p))
    out["files"] = len(stamped)
    if not stamped:
        return out
    at, newest = max(stamped)
    out["newest"] = time.strftime("%Y-%m-%d", time.gmtime(at))
    try:
        with newest.open("rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return out
    for raw in head.splitlines():
        m = CL_LINE.match(raw.decode("utf-8", "replace"))
        if m and m.group(9) == "COMBAT_LOG_VERSION":
            cols = next(csv.reader([m.group(10) or ""]), [])
            flags = dict(zip(cols[1::2], cols[2::2], strict=False))
            out["version"] = int(cols[0]) if cols and cols[0].isdigit() else None
            out["advanced"] = {"1": True, "0": False}.get(flags.get("ADVANCED_LOG_ENABLED", ""))
            out["readable"] = cl_layout(cols) is not None
            break
    return out


def setup_report(wow: Path) -> dict:
    """What the preflight saw, as the server gets it (feed wow-setup): the
    addons and their versions, the Recorder's switch, how many characters
    saved data, per character the installed addons it doesn't load, and the
    combat log's state on this PC (combatlog_report). No
    folder or path; the character names are the ones every event carries."""
    have = installed_addons(wow)
    on = recorder_on(wow)
    lite = polestar_lite(wow)
    # "unknown", not None: emit drops None, and the pages read a missing field
    # as an older shipper's report rather than "never switched on".
    return {"addons": have, "recorder_on": "unknown" if on is None else on,
            "polestar_lite": "unknown" if lite is None else lite, "saved_chars": saved_chars(wow),
            "off": addons_off(wow, have), "combatlog": combatlog_report(wow), "shipper": VERSION,
            **versions_report()}


def setup_event(state: dict, out: Out, force: bool) -> None:
    """The setup report with a send (force: other events go), when it
    changed, and once a day: /start and the pages read the newest one."""
    rep = setup_report(WOW)
    refused = (state.get("update") or {}).get("refused")
    if refused:  # the auto-update's last refusal (check_update), for the owner's overview
        rep["update_refused"] = str(refused)
    # The count of versions goes with the report and is no change by itself:
    # a version kept with nothing else to send would send a report alone.
    same = {k: v for k, v in rep.items() if k != "versions"}
    digest = hashlib.sha256(json.dumps(same, sort_keys=True).encode()).hexdigest()[:16]
    last = state.get("setup") or {}
    now = time.time()
    if not (force or last.get("hash") != digest or now - float(last.get("at") or 0) > 86400):
        return
    out.emit({"_time": iso(now), "feed": SETUP_FEED, "_msg": "setup", "source_id": f"setup:{digest}:{int(now)}",
              **rep})
    state["setup"] = {"hash": digest, "at": now}


def server_check() -> tuple[bool, str, bool]:
    """(ok, line, hard): an empty authenticated POST to [ship] url, which
    the receiver answers like any send (2xx: the password works)."""
    settings = ship_settings()
    if settings is None:
        return False, f"No server set yet: fill in [ship] in {config_path()}.", False
    url, headers = settings
    try:
        req = urllib.request.Request(url, data=b"", headers=headers, method="POST")
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as r:  # as post(): no redirects
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        host = urllib.parse.urlsplit(url).hostname
        return False, f"Can't reach {host} right now. Nothing is lost: it sends once you're back online.", False
    who = (CONFIG.get("ship") or {}).get("user")
    if 200 <= code < 300:
        return True, "Server: connected" + (f" as {who}" if who else ""), False
    if code in (401, 403):
        return False, "The server refused your upload password. Get a new install command on your start page.", True
    return False, f"The server answered HTTP {code}. Nothing is lost: it tries again every 5 minutes.", False


def agent_check() -> tuple[bool, str, bool] | None:
    """(ok, line, hard) for the background program (launchd on macOS, Task
    Scheduler on Windows); None elsewhere (no installer there)."""
    if env_value("WOW_FOREVER_COACH_NO_LOAD") == "1":
        return False, "Background program: not started (WOW_FOREVER_COACH_NO_LOAD=1).", False
    if sys.platform == "darwin":
        tool = shutil.which("launchctl")
        cmd = [tool, "print", f"gui/{os.getuid()}/local.wow-forever-coach"] if tool else None
    elif WINDOWS:
        tool = shutil.which("schtasks")
        cmd = [tool, "/Query", "/TN", "wow-forever-coach"] if tool else None
    else:
        return None
    try:
        ok = bool(cmd) and subprocess.run(cmd, capture_output=True, timeout=30, **NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if ok:
        return True, "Background program: sends your data every 5 minutes", False
    return False, "Background program is not registered. Run the install command again.", True


def _marks() -> tuple[str, str]:
    """A check and a cross, or plain ASCII where the console can't show them
    (a pipe on Windows uses the ANSI code page)."""
    try:
        "\u2713\u2717".encode(sys.stdout.encoding or "ascii")
        return "\u2713", "\u2717"
    except (UnicodeEncodeError, LookupError):
        return "[ok]", "[x]"


def preflight() -> int:
    """The installers' last step: one line per check, a check mark or a
    cross with the one thing that fixes it. Exits HARD only when the
    install can't work as it is (no WoW folder, the password refused, no
    background program); a missing addon is a cross, never a failure."""
    good, bad = _marks()
    lines: list[tuple[bool, str]] = []
    hard = False
    if not (WOW / "WTF").is_dir():
        lines.append((False, f"WoW Forever folder not found. Log in to WoW once, or set wow_dir in {config_path()}."))
        hard = True
        have: dict[str, str] = {}
    else:
        lines.append((True, f"WoW Forever folder: {WOW}"))
        have = installed_addons(WOW)
    for a in (a for a in ADDONS if a["required"]):
        if a["id"] in have:
            lines.append((True, f"{a['name']} {have[a['id']]}".rstrip()))
        else:
            lines.append((False, f"{a['name']} is missing. Get it: {a['url']}"))
        if a["id"] == "recorder" and a["id"] in have:
            on = recorder_on(WOW)
            lines.append((True, "Recorder is on") if on else
                         (False, "Recorder is off. Type /psrec on once in game.") if on is False else
                         (False, "Recorder: can't tell yet. Type /psrec on once in game."))
    for a in ADDONS:
        if a["required"]:
            continue
        lines.append((True, f"{a['name']}: {a['what']}") if a["id"] in have else
                     (False, f"{a['name']} (optional) adds {a['what']}. Get it: {a['url']}"))
    if (WOW / "WTF").is_dir():
        n = saved_chars(WOW)
        lines.append((True, f"Saved game data for {n} character{'' if n == 1 else 's'}") if n else
                     (False, "No saved game data yet. Play a bit, then log out."))
    ok, text, h = server_check()
    lines.append((ok, text))
    hard |= h
    ag = agent_check()
    if ag is not None:
        lines.append((ag[0], ag[1]))
        hard |= ag[2]
    print("Checking your setup:")
    for ok, text in lines:
        print(f"  {good if ok else bad} {text}")
    sys.stdout.flush()
    return HARD if hard else 0


# ---------------------------------------------------------------------------
# The 3D view's files, read from this computer's own WoW install (CASC)
# ---------------------------------------------------------------------------
#
# The 3D view draws each character from the game's own files: its models
# (.m2, .skin, .skel, .anim), textures (.blp) and a few client tables (.db2).
# They come from the player's own installed client, read here, and go only to
# the player's own server (docs/model3d.md): nothing comes from a third-party
# site. Read-only: nothing in the WoW folder is ever written, and only the
# files the server asks for are read (plus what those models name: their
# first skin, their textures, their skeleton and its parent, and the
# animations the 3D view plays, CASC_ANIMATIONS; never the other 1,500
# animations of a character model).
#
# The storage format is CASC. This reader follows wow.export's
# (github.com/Kruithne/wow.export, MIT: casc/casc-source-local.js,
# casc-source.js, blte-reader.js): .build.info names the build, its config
# names the encoding and root files, the local indexes (Data/data/*.idx) say
# where each file sits in the data.NNN archives, and every file is BLTE
# (raw or zlib blocks). Encrypted files and files the install hasn't
# downloaded are reported missing: nothing is fetched from Blizzard's CDN.
# Each file's content key is its MD5, checked before it is used.

CASC_PRODUCT = "wowf"  # WoW Forever in .build.info
CASC_LOCALES = {"enUS": 0x2, "koKR": 0x4, "frFR": 0x10, "deDE": 0x20, "zhCN": 0x40, "esES": 0x80,
                "zhTW": 0x100, "enGB": 0x200, "esMX": 0x1000, "ruRU": 0x2000, "ptBR": 0x4000,
                "itIT": 0x8000, "ptPT": 0x10000}
CASC_LOW_VIOLENCE = 0x80
CASC_NO_NAME_HASH = 0x10000000
CASC_WINDOWS, CASC_MACOS, CASC_DO_NOT_LOAD = 0x8, 0x10, 0x100
CASC_ROOT_MAGIC = 0x4D465354  # "TSFM"
CASC_MAX_FILE = 64 * 1024 * 1024  # no model, texture or table of one character is near this
# The storage's own tables (encoding, root) are far larger: a full client's
# encoding table passed 64 MB on the owner's first proof run (2026-11-20).
CASC_MAX_SYSTEM = 1024 * 1024 * 1024
# The AnimationData ids the 3D view plays: Stand (0), HandsClosed (15, on a
# hand that holds a weapon) and the moves it plays now and then (attack,
# cast, channel, roar, emotes), plus the seated rider (91) and its mount's
# walk (4) and run (5). The server's list (wow_forever_coach.assets.ANIMATIONS,
# from web/model3d/m3d/draw.js); a test keeps them equal.
CASC_ANIMATIONS = frozenset({0, 4, 5, 9, 10, 14, 15, 16, 17, 18, 19, 25, 26, 27, 28, 29, 46, 48, 49, 51, 52, 53, 54, 55,
                        60, 64, 65, 66, 68, 70, 91, 95, 105, 106, 107, 108, 109, 110, 111, 112, 124, 125, 159})
# What a file is, by its first four bytes.
CASC_KINDS = {b"MD21": "m2", b"SKIN": "skin", b"SKL1": "skel", b"AFM2": "anim", b"AFSA": "anim",
              b"AFSB": "anim", b"BLP2": "blp", b"WDC3": "db2", b"WDC4": "db2", b"WDC5": "db2"}


class CascError(Exception):
    """The install can't be read at all (no build info, no config)."""


class CascMissing(Exception):
    """One file can't be had from this install (not stored, encrypted)."""


def _rot32(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & 0xFFFFFFFF


def jenkins96(path: str) -> int:
    """The root's name hash of a game path: Bob Jenkins' lookup3 hashlittle2
    of the path in capitals with backslashes, as (c << 32) | b."""
    c, b = hashlittle2(path.upper().replace("/", "\\").encode())
    return (c << 32) | b


def hashlittle2(k: bytes) -> tuple[int, int]:
    """lookup3's hashlittle2 with both seeds 0: (c, b)."""
    m = 0xFFFFFFFF
    n = len(k)
    a = b = c = (0xDEADBEEF + n) & m
    o = 0
    while n > 12:
        a = (a + int.from_bytes(k[o:o + 4], "little")) & m
        b = (b + int.from_bytes(k[o + 4:o + 8], "little")) & m
        c = (c + int.from_bytes(k[o + 8:o + 12], "little")) & m
        a = (a - c) & m; a ^= _rot32(c, 4); c = (c + b) & m  # noqa: E702 - lookup3's mix, line for line
        b = (b - a) & m; b ^= _rot32(a, 6); a = (a + c) & m  # noqa: E702
        c = (c - b) & m; c ^= _rot32(b, 8); b = (b + a) & m  # noqa: E702
        a = (a - c) & m; a ^= _rot32(c, 16); c = (c + b) & m  # noqa: E702
        b = (b - a) & m; b ^= _rot32(a, 19); a = (a + c) & m  # noqa: E702
        c = (c - b) & m; c ^= _rot32(b, 4); b = (b + a) & m  # noqa: E702
        n -= 12
        o += 12
    if n == 0:
        return c, b
    tail = k[o:o + n] + bytes(12 - n)
    a = (a + int.from_bytes(tail[0:4], "little")) & m
    b = (b + int.from_bytes(tail[4:8], "little")) & m
    c = (c + int.from_bytes(tail[8:12], "little")) & m
    c ^= b; c = (c - _rot32(b, 14)) & m  # noqa: E702 - lookup3's final, line for line
    a ^= c; a = (a - _rot32(c, 11)) & m  # noqa: E702
    b ^= a; b = (b - _rot32(a, 25)) & m  # noqa: E702
    c ^= b; c = (c - _rot32(b, 16)) & m  # noqa: E702
    a ^= c; a = (a - _rot32(c, 4)) & m  # noqa: E702
    b ^= a; b = (b - _rot32(a, 14)) & m  # noqa: E702
    c ^= b; c = (c - _rot32(b, 24)) & m  # noqa: E702
    return c, b


def db2_path(table: str) -> str:
    return f"DBFilesClient/{table}.db2"


class Blte:
    """One BLTE-encoded file, its blocks decoded as they are read."""

    def __init__(self, data: bytes, blank_encrypted: bool = False, limit: int = CASC_MAX_SYSTEM, depth: int = 0):
        # Client tables keep their hidden rows in encrypted blocks inside an
        # otherwise plain file (no key here): with `blank_encrypted` those
        # blocks read as zeros, as wow.export does, and the table reader
        # skips their sections. `blanked` says it happened.
        # `limit`: the most the whole file may decode to, checked against the
        # declared sizes before anything is inflated, and each block held to
        # its own declared size (client review 2026-11-20, L3: 81 KB on disk
        # declared 16 bytes and decoded to 80 MB). `depth`: a block that is
        # itself BLTE (mode F) nests once or twice at most.
        self.blank_encrypted, self.blanked, self.limit, self.depth = blank_encrypted, False, limit, depth
        if depth > 2:
            raise CascMissing("BLTE nested too deep")
        if data[:4] != b"BLTE":
            raise CascMissing("not a BLTE file")
        header = struct.unpack_from(">I", data, 4)[0]
        self.data = data
        self.blocks: list[tuple[int, int, int, bytes]] = []  # (raw offset, raw size, decoded size, md5)
        if header == 0:
            self.blocks.append((8, len(data) - 8, -1, b""))
        else:
            if data[8] != 0x0F:
                raise CascMissing("unknown BLTE table")
            n = int.from_bytes(data[9:12], "big")
            if not n or header != 12 + 24 * n:
                raise CascMissing("bad BLTE header")
            pos = header
            for i in range(n):
                comp, dec = struct.unpack_from(">II", data, 12 + 24 * i)
                self.blocks.append((pos, comp, dec, data[20 + 24 * i:36 + 24 * i]))
                pos += comp
            if pos > len(data):
                raise CascMissing("BLTE file cut short")
        self.cache: dict[int, bytes] = {}
        self.starts: list[int] = []
        at = 0
        for _, _, dec, _ in self.blocks:
            self.starts.append(at)
            at += max(dec, 0)
        self.size = at if all(b[2] >= 0 for b in self.blocks) else -1
        if self.size > limit:
            raise CascMissing("too large")

    def block(self, i: int) -> bytes:
        if i not in self.cache:
            off, comp, dec, md5 = self.blocks[i]
            raw = self.data[off:off + comp]
            if md5 and md5 != bytes(16) and hashlib.md5(raw).digest() != md5:
                raise CascMissing("a BLTE block doesn't match its checksum")
            if raw[:1] == b"E" and self.blank_encrypted and dec >= 0:
                self.blanked = True
                self.cache[i] = bytes(dec)
            else:
                self.cache[i] = _blte_block(raw, dec, self.limit, self.depth)
        return self.cache[i]

    def md5(self) -> bytes:
        """The decoded file's MD5 (its content key), block by block, none
        of them kept: the encoding table is 140 MB decoded."""
        h = hashlib.md5()
        if self.size < 0:
            h.update(self.block(0))
            return h.digest()
        for i in range(len(self.blocks)):
            had = i in self.cache
            h.update(self.block(i))
            if not had:
                del self.cache[i]
        return h.digest()

    def read(self, start: int = 0, length: int | None = None) -> bytes:
        """Decoded bytes [start, start + length), only the blocks they touch."""
        if self.size < 0:  # one block of unknown size: decode it whole
            whole = self.block(0)
            return whole[start:] if length is None else whole[start:start + length]
        end = self.size if length is None else min(self.size, start + length)
        out = []
        for i, s in enumerate(self.starts):
            e = s + self.blocks[i][2]
            if e <= start or s >= end:
                continue
            b = self.block(i)
            out.append(b[max(start - s, 0):end - s])
        return b"".join(out)


def _blte_block(raw: bytes, dec: int = -1, limit: int = CASC_MAX_SYSTEM, depth: int = 0) -> bytes:
    """One block, decoded to at most its declared size `dec` (-1: unknown,
    then `limit`); a block that decodes to more, or less, is refused."""
    cap = dec if 0 <= dec <= limit else limit
    mode = raw[:1]
    if mode == b"N":
        out = raw[1:]
    elif mode == b"Z":
        d = zlib.decompressobj()
        out = d.decompress(raw[1:], cap + 1)
        if len(out) > cap or d.unconsumed_tail:
            raise CascMissing("a BLTE block is too large")
    elif mode == b"F":
        out = Blte(raw[1:], limit=cap, depth=depth + 1).read()
    elif mode == b"E":
        raise CascMissing("encrypted")
    else:
        raise CascMissing(f"BLTE mode {mode!r} isn't supported")
    if dec >= 0 and len(out) != dec:
        raise CascMissing("a BLTE block isn't its declared size")
    return out


def _config(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class Casc:
    """The game's storage in one WoW install, read-only. `root` is the folder
    holding `.build.info` (the one above `_forever_`)."""

    def __init__(self, root: Path, product: str = CASC_PRODUCT):
        self.root = Path(root)
        self.data_dir = self.root / "Data"
        try:
            info = (self.root / ".build.info").read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise CascError(f"no .build.info in {self.root} ({e.strerror or e})") from None
        lines = [ln for ln in info.splitlines() if ln.strip()]
        if not lines:
            raise CascError(".build.info is empty")
        cols = [h.split("!")[0] for h in lines[0].split("|")]
        rows = [dict(zip(cols, ln.split("|"), strict=False)) for ln in lines[1:]]
        rows = [r for r in rows if r.get("Product") == product]
        if not rows:
            raise CascError(f"this install has no {product} build")
        row = next((r for r in rows if r.get("Active") == "1"), rows[0])
        self.product = product
        self.build_key = (row.get("Build Key") or "").strip().lower()
        self.version = (row.get("Version") or "").strip()
        m = re.search(r"\b([a-z]{2}[A-Z]{2}) text\?", row.get("Tags") or "")
        self.locale_name = m.group(1) if m and m.group(1) in CASC_LOCALES else "enUS"
        self.locale = CASC_LOCALES[self.locale_name]
        if not re.fullmatch(r"[0-9a-f]{32}", self.build_key):
            raise CascError("no build key in .build.info")
        self.config = _config(self._config_file(self.build_key))
        self.blanked: set[bytes] = set()
        self._idx: dict[int, bytes] | None = None
        self._idx_seen: tuple = ()
        self._enc: tuple | None = None
        self._root: bytes | None = None
        # file id -> every root entry for it: (locale flags, content flags,
        # content key), in the root's order (content_keys fills it).
        self.variants: dict[int, list[tuple[int, int, bytes]]] = {}

    # -- files on disk

    def _config_file(self, key: str) -> str:
        p = self.data_dir / "config" / key[:2] / key[2:4] / key
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise CascError(f"no build config {key} ({e.strerror or e})") from None

    def _index_files(self) -> dict[int, list[tuple[int, Path]]]:
        """bucket -> its .idx files, newest version first."""
        out: dict[int, list[tuple[int, Path]]] = {}
        try:
            names = list((self.data_dir / "data").glob("*.idx"))
        except OSError:
            names = []
        for p in names:
            m = re.fullmatch(r"([0-9a-fA-F]{2})([0-9a-fA-F]{8})\.idx", p.name)
            if m:
                out.setdefault(int(m.group(1), 16), []).append((int(m.group(2), 16), p))
        for v in out.values():
            v.sort(reverse=True)
        return out

    @staticmethod
    def _index_header(raw: bytes) -> dict:
        """One .idx's header: after (header size, hash), version u16,
        bucket u8, extra u8, then the byte counts of an entry's size,
        position and key, the bits of the position that are the offset (the
        rest is the archive number), the segment size u64; the entries
        start at the next 16-byte boundary after (length u32, hash u32)."""
        hsize = struct.unpack_from("<I", raw, 0)[0]
        ver, bucket, extra, slen, olen, klen, bits, seg = struct.unpack_from("<HBBBBBBQ", raw, 8)
        at = (8 + hsize + 0x0F) & ~0x0F
        n = struct.unpack_from("<I", raw, at)[0]
        return {"header_size": hsize, "version": ver, "bucket": bucket, "extra": extra, "size_len": slen,
                "pos_len": olen, "key_len": klen, "offset_bits": bits, "segment": seg, "start": at + 8,
                "length": n}

    @classmethod
    def _index_entries(cls, raw: bytes) -> tuple[bytes, tuple[int, int, int, int]]:
        """(the entries, (key bytes, position bytes, size bytes, offset
        bits)): 9, 5, 4 and 30 in every client seen so far."""
        h = cls._index_header(raw)
        shape = (h["key_len"], h["pos_len"], h["size_len"], h["offset_bits"])
        if not (1 <= shape[0] <= 16 and 1 <= shape[1] <= 8 and 1 <= shape[2] <= 8 and 1 <= shape[3] < 8 * shape[1]):
            shape = (9, 5, 4, 30)
        esz = shape[0] + shape[1] + shape[2]
        n = h["length"]
        return raw[h["start"]:h["start"] + n - n % esz], shape

    def _indexes(self) -> dict[int, list[tuple[bytes, tuple[int, int, int, int]]]]:
        """bucket -> the entries of each of its .idx, newest first: an
        entry the newest one lacks is looked up in the older ones."""
        if self._idx is None:
            self._idx = {}
            self._idx_seen = self._index_stamp()
            for bucket, files in self._index_files().items():
                self._idx[bucket] = [self._index_entries(p.read_bytes()) for _, p in files]
            if not self._idx:
                raise CascError("no local indexes in Data/data")
        return self._idx

    def _index_stamp(self) -> tuple:
        out = []
        for files in self._index_files().values():
            for _, p in files:
                try:
                    st = p.stat()
                except OSError:
                    continue
                out.append((p.name, st.st_size, st.st_mtime_ns))
        return tuple(sorted(out))

    def _reindex(self) -> bool:
        """Read the indexes again if the launcher or the game rewrote them
        since they were read (the game writes the files it downloads while
        it runs): True when they changed."""
        if self._idx is None or self._index_stamp() == self._idx_seen:
            return False
        self._idx = None
        return True

    @staticmethod
    def _bucket(key9: bytes) -> int:
        x = 0
        for byte in key9:
            x ^= byte
        return (x & 0x0F) ^ (x >> 4)

    def _locations(self, ekey: bytes) -> list[tuple[int, int, int]]:
        """Every (archive, offset, size) the local indexes give an encoding
        key, the likeliest first: its bucket's newest .idx, the older ones,
        then the other buckets. A key can have several entries (duplicates
        in one .idx, one per version), and only what is at each one says
        which is current, so `_raw` tries them all."""
        k = ekey[:9]
        idx = self._indexes()
        first = self._bucket(k)
        out: list[tuple[int, int, int]] = []
        for bucket in [first] + [b for b in idx if b != first]:
            for ent, shape in idx.get(bucket, ()):
                for e in self._find(ent, ekey[:shape[0]], shape):
                    at = self._entry(e, shape)
                    if at not in out:
                        out.append(at)
        return out

    def _locate(self, ekey: bytes) -> tuple[int, int, int] | None:
        """The likeliest (archive, offset, size) of an encoding key."""
        at = self._locations(ekey)
        return at[0] if at else None

    @staticmethod
    def _find(ent: bytes, k: bytes, shape: tuple[int, int, int, int]) -> list[bytes]:
        """Every entry for key `k` (the entries are sorted by key, and the
        same key can come more than once)."""
        klen = shape[0]
        esz = klen + shape[1] + shape[2]
        lo, hi = 0, len(ent) // esz
        while lo < hi:  # the first entry not below k
            mid = (lo + hi) // 2
            if ent[mid * esz:mid * esz + klen] < k:
                lo = mid + 1
            else:
                hi = mid
        out = []
        while lo < len(ent) // esz and ent[lo * esz:lo * esz + klen] == k:
            out.append(ent[lo * esz:lo * esz + esz])
            lo += 1
        return out

    @staticmethod
    def _entry(e: bytes, shape: tuple[int, int, int, int] = (9, 5, 4, 30)) -> tuple[int, int, int]:
        """(archive, offset, size): the position big-endian, the archive in
        its top bits and the offset in its low `offset bits`; the size
        little-endian (it counts the archive's 30-byte header)."""
        klen, olen, slen, bits = shape
        pos = int.from_bytes(e[klen:klen + olen], "big")
        size = int.from_bytes(e[klen + olen:klen + olen + slen], "little")
        return pos >> bits, pos & ((1 << bits) - 1), size

    def _raw(self, ekey: bytes, limit: int = CASC_MAX_FILE, accept=None):
        """One encoded file: the first of its index entries that holds a
        BLTE file `accept` takes (it decodes and checks the content key,
        raising CascMissing to refuse; without it, the first BLTE file),
        after reading the indexes again once if none does and they changed
        on disk meanwhile. Returns what `accept` returns, else the bytes."""
        errs: list[CascMissing] = []
        for _ in range(2):
            errs = []
            for archive, offset, size in self._locations(ekey):
                try:
                    data = self._raw_at(ekey, archive, offset, size, limit)
                    return accept(data) if accept else data
                except CascMissing as e:
                    errs.append(e)
            if not self._reindex():
                break
        # The most telling reason: a decoded file that isn't its content
        # key says more than a stale entry next to it.
        errs.sort(key=lambda e: "stale" in str(e) or "not stored" in str(e))
        raise errs[0] if errs else CascMissing("not stored on this computer")

    def _raw_at(self, ekey: bytes, archive: int, offset: int, size: int, limit: int) -> bytes:
        if size <= 30:
            raise CascMissing(f"bad size in the index ({size} bytes)")
        if size > limit + 30:
            raise CascMissing(f"too large ({size} bytes, the limit is {limit})")
        p = self.data_dir / "data" / f"data.{archive:03d}"
        try:
            with p.open("rb") as f:
                f.seek(offset)
                raw = f.read(size)
        except OSError as e:
            raise CascMissing(f"can't read {p.name} ({e.strerror or e})") from None
        # Most entries start with a 30-byte header, then the BLTE file; some
        # point at the BLTE file itself (the owner's install, 2026-11-20:
        # every file the game downloaded on demand had two entries, one
        # with a header whose size field was 0, one 30 bytes on with no
        # header). Neither the header's key bytes nor its size field can be
        # trusted (wow.export skips the header unread). An entry with no
        # BLTE file at either place is stale: its space was reused (the
        # owner's third proof run: 9 of them). What proves a file is its
        # block checksums and its content key, checked once decoded.
        if raw[30:34] == b"BLTE":
            data = raw[30:]
        elif raw[:4] == b"BLTE":
            data = raw
        else:
            raise CascMissing("not stored on this computer (its index entry is stale)")
        if len(raw) != size or not data.strip(b"\0"):
            raise CascMissing("empty in the archive")
        return data

    # -- encoding: content key -> encoding key

    def _encoding(self):
        if self._enc is None:
            keys = (self.config.get("encoding") or "").split()
            if len(keys) < 2:
                raise CascError("the build config names no encoding file")
            def checked(data: bytes) -> Blte:
                b = Blte(data)
                if b.md5() != bytes.fromhex(keys[0]):
                    raise CascMissing("the encoding table doesn't match its content key (the launcher may be updating)")
                return b
            try:
                blte = self._raw(bytes.fromhex(keys[1]), CASC_MAX_SYSTEM, checked)
            except CascMissing as e:
                if "content key" in str(e):
                    raise CascError(str(e)) from None
                raise
            head = blte.read(0, 22)
            if head[:2] != b"EN":
                raise CascError("bad encoding file")
            ck, ek = head[3], head[4]
            page = struct.unpack_from(">H", head, 5)[0] * 1024
            pages = struct.unpack_from(">I", head, 9)[0]
            espec = struct.unpack_from(">I", head, 18)[0]
            if blte.size >= 0 and 22 + espec + pages * (ck + 16) > blte.size:  # client review L3
                raise CascError("bad encoding file (its page count runs past its end)")
            index = blte.read(22 + espec, pages * (ck + 16))
            firsts = [index[i * (ck + 16):i * (ck + 16) + ck] for i in range(pages)]
            self._enc = (blte, ck, ek, page, 22 + espec + pages * (ck + 16), firsts, {})
        return self._enc

    def ekey(self, ckey: bytes) -> bytes:
        blte, ck, ek, page, start, firsts, cache = self._encoding()
        i = bisect.bisect_right(firsts, ckey) - 1
        if i < 0:
            raise CascMissing("not in the encoding table")
        if i not in cache:
            raw = blte.read(start + i * page, page)
            entries, pos = {}, 0
            while pos + 6 + ck <= len(raw):
                count = raw[pos]
                if not count:
                    break
                key = raw[pos + 6:pos + 6 + ck]
                entries[key] = [raw[pos + 6 + ck + j * ek:pos + 6 + ck + (j + 1) * ek] for j in range(count)]
                pos += 6 + ck + count * ek
            cache[i] = entries
        hit = cache[i].get(ckey)
        if not hit:
            raise CascMissing("not in the encoding table")
        return hit[0]

    def ekeys(self, ckey: bytes) -> list[bytes]:
        """Every encoding of a content key (most have one; the install may
        hold any of them)."""
        self.ekey(ckey)
        blte, ck, ek, page, start, firsts, cache = self._encoding()
        return list(cache[bisect.bisect_right(firsts, ckey) - 1][ckey])

    # -- root: file id or name -> content key

    def _root_file(self, ck: str) -> bytes:
        """The root file, read once and checked against its content key."""
        if self._root is None:
            err = CascMissing("not stored on this computer")
            for ek in self.ekeys(bytes.fromhex(ck)):
                def checked(data: bytes) -> bytes:
                    out = Blte(data).read()
                    if hashlib.md5(out).digest() != bytes.fromhex(ck):
                        raise CascMissing("the root file doesn't match its content key (the launcher may be updating)")
                    return out
                try:
                    self._root = self._raw(ek, CASC_MAX_SYSTEM, checked)
                    break
                except CascMissing as e:
                    err = e
            else:
                raise err
        return self._root

    def content_keys(self, fdids: set[int], names: set[str] = frozenset()) -> tuple[dict[int, bytes], dict[str, int]]:
        """(file id -> content key, name -> file id) for the ones this build
        has, in this install's locale (or for every locale), never the
        low-violence copies."""
        ck = (self.config.get("root") or "").split()
        if not ck:
            raise CascError("the build config names no root file")
        scan = _RootScan(self, self._root_file(ck[0]), set(fdids), {jenkins96(n): n for n in names})
        while scan.pos + 12 <= len(scan.root):
            scan.block()
        found, named = scan.found, scan.named
        for f in scan.want - set(found):
            if self.options(f):  # only another locale's copy
                found[f] = self.options(f)[0]
        return found, named

    def _variant(self, fid: int, loc: int, content: int, ckey: bytes) -> None:
        v = self.variants.setdefault(fid, [])
        if (loc, content, ckey) not in v:
            v.append((loc, content, ckey))

    def options(self, fid: int) -> list[bytes]:
        """The content keys worth trying for a file id, best first: this
        locale's, this platform's (then either platform's, then the other
        one's), never a low-violence copy, another locale's only when this
        locale has none. A file can have several root entries, and only
        one of them may be on this computer."""
        plat = CASC_MACOS if sys.platform == "darwin" else CASC_WINDOWS
        def rank(v):
            loc, content, _ = v
            both = CASC_WINDOWS | CASC_MACOS
            return (0 if loc & self.locale else 1,
                    0 if content & plat else 1 if not content & both else 2,
                    1 if content & CASC_DO_NOT_LOAD else 0)
        out: list[bytes] = []
        usable = [v for v in self.variants.get(fid, ()) if not v[1] & CASC_LOW_VIOLENCE]
        mine = [v for v in usable if v[0] & self.locale]
        for v in sorted(mine or usable, key=rank):  # another locale's only when this one has none
            if v[2] not in out:
                out.append(v[2])
        return out

    def read_file(self, fid: int, table: bool = False) -> tuple[bytes, bytes]:
        """(content, its content key): the first of the file id's root
        entries, and of each one's encodings, this computer has."""
        errs: list[CascMissing] = []
        for ck in self.options(fid):
            try:
                return self.read(ck, table), ck
            except CascMissing as e:
                errs.append(e)
        raise errs[0] if errs else CascMissing("not in this build")

    def read(self, ckey: bytes, table: bool = False) -> bytes:
        """One file's content, checked against its content key. `table`: a
        client table, whose encrypted blocks read as zeros (Blte); its
        plain blocks are still checked one by one, and `self.blanked`
        collects the content keys that came out partial."""
        def checked(raw: bytes) -> bytes:
            blte = Blte(raw, blank_encrypted=table, limit=CASC_MAX_FILE)
            data = blte.read()
            if len(data) > CASC_MAX_FILE:
                raise CascMissing("too large")
            if blte.blanked:
                self.blanked.add(ckey)
            elif hashlib.md5(data).digest() != ckey:
                raise CascMissing("doesn't match its content key (the launcher may be updating)")
            return data
        err = CascMissing("not stored on this computer")
        for ek in self.ekeys(ckey):
            try:
                return self._raw(ek, CASC_MAX_FILE, checked)
            except CascMissing as e:
                err = e
        raise err


def model_refs(data: bytes) -> set[int]:
    """The files a model (.m2) or skeleton (.skel) names that the 3D view
    draws with it: the first skin, its textures, its skeleton or parent
    skeleton, and the .anim files of the animations it plays (CASC_ANIMATIONS)."""
    out: set[int] = set()
    pos = 0
    while pos + 8 <= len(data):
        tag, n = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + n]
        if tag == b"SFID" and len(body) >= 4:
            out.add(struct.unpack_from("<I", body, 0)[0])  # the most detailed skin
        elif tag in (b"TXID", b"SKID"):
            out.update(struct.unpack_from(f"<{len(body) // 4}I", body))
        elif tag == b"AFID":
            for k in range(0, len(body) - 7, 8):
                anim, _sub, fid = struct.unpack_from("<HHI", body, k)
                if anim in CASC_ANIMATIONS:
                    out.add(fid)
        elif tag == b"SKPD" and len(body) >= 12:
            out.add(struct.unpack_from("<I", body, 8)[0])  # the parent skeleton
        pos += 8 + n
    out.discard(0)
    return out


class _RootScan:
    """One pass over a CASC root file (Casc.content_keys): its blocks, each a
    run of file ids sharing a locale and content flags, with their content
    keys and, when named, their name hashes. Both layouts: the modern one
    (CASC_ROOT_MAGIC, 8.2 on) and the pre-8.2 (content key, name hash) pairs."""

    def __init__(self, casc: Casc, root: bytes, want: set[int], hashes: dict[int, str]):
        self.casc, self.root, self.want, self.hashes = casc, root, want, hashes
        self.found: dict[int, bytes] = {}
        self.named: dict[str, int] = {}
        self.pos = 0
        self.modern = len(root) >= 4 and struct.unpack_from("<I", root, 0)[0] == CASC_ROOT_MAGIC
        self.version, self.nameless = 0, False
        if self.modern:
            hsize, version = struct.unpack_from("<II", root, 4)
            if hsize == 0x18:
                total, nnamed = struct.unpack_from("<II", root, 12)
            else:
                total, nnamed, hsize, version = hsize, version, 12, 0
            if version not in (0, 1, 2):
                raise CascError(f"unknown root version {version}")
            self.version, self.nameless, self.pos = version, total != nnamed, hsize

    def block(self) -> None:
        root = self.root
        n = struct.unpack_from("<I", root, self.pos)[0]
        if self.modern and self.version == 2:
            loc, c1, c2 = struct.unpack_from("<III", root, self.pos + 4)
            content = c1 | c2 | (root[self.pos + 16] << 17)
            self.pos += 17
        else:
            content, loc = struct.unpack_from("<II", root, self.pos + 4)
            self.pos += 12
        deltas = struct.unpack_from(f"<{n}i", root, self.pos)
        self.pos += 4 * n
        ids, cur = [], 0
        for d in deltas:
            cur += d
            ids.append(cur)
            cur += 1
        use = bool(loc & self.casc.locale) and not content & CASC_LOW_VIOLENCE
        if self.modern:
            self._modern(n, ids, loc, content, use)
        else:
            self._legacy(n, ids, loc, content, use)

    def _modern(self, n: int, ids: list[int], loc: int, content: int, use: bool) -> None:
        root, casc = self.root, self.casc
        keys_at = self.pos
        self.pos += 16 * n
        hashed = not (self.nameless and content & CASC_NO_NAME_HASH)
        hash_at = self.pos
        if hashed:
            self.pos += 8 * n
        for i, f in enumerate(ids):
            if f in self.want:
                casc._variant(f, loc, content, root[keys_at + 16 * i:keys_at + 16 * i + 16])
        if not use:
            return
        for i, f in enumerate(ids):
            if f in self.want and f not in self.found:
                self.found[f] = root[keys_at + 16 * i:keys_at + 16 * i + 16]
        if hashed and self.hashes:
            block = struct.unpack_from(f"<{n}Q", root, hash_at)
            for i, h in enumerate(block):
                name = self.hashes.get(h)
                if name and name not in self.named:
                    self.named[name] = ids[i]
                    self.found.setdefault(ids[i], root[keys_at + 16 * i:keys_at + 16 * i + 16])
                    casc._variant(ids[i], loc, content, root[keys_at + 16 * i:keys_at + 16 * i + 16])

    def _legacy(self, n: int, ids: list[int], loc: int, content: int, use: bool) -> None:
        root, casc = self.root, self.casc
        at = self.pos
        self.pos += 24 * n
        for i, f in enumerate(ids):
            if f in self.want:
                casc._variant(f, loc, content, root[at + 24 * i:at + 24 * i + 16])
        if not use:
            return
        for i, f in enumerate(ids):
            rec = root[at + 24 * i:at + 24 * i + 24]
            if f in self.want and f not in self.found:
                self.found[f] = rec[:16]
            name = self.hashes.get(struct.unpack_from("<Q", rec, 16)[0]) if self.hashes else None
            if name and name not in self.named:
                self.named[name] = f
                self.found.setdefault(f, rec[:16])
                casc._variant(f, loc, content, rec[:16])


def casc_files(casc: Casc, fdids, tables=(), follow: bool = True, max_files: int = 4000,
               max_bytes: int = 512 * 1024 * 1024) -> tuple[dict[int, bytes], dict[str, int], dict[int | str, str]]:
    """Read `fdids` and the client tables `tables` from the install, plus,
    with `follow`, what each model and skeleton names (model_refs). Tables
    are names (ChrModel...) or a mapping name -> file id: Forever's root
    has no names, so only the file id finds them there (the server sends
    it). (file id -> bytes, table -> its file id, what is missing -> why;
    a table with encrypted rows is read with them blank and listed there
    too.)"""
    ids = dict(tables) if isinstance(tables, dict) else {}
    names = {db2_path(t): t for t in tables if not ids.get(t)}
    want = {int(f) for f in fdids if int(f) > 0} | {int(f) for f in ids.values() if f}
    keys, named = casc.content_keys(want, set(names))
    got: dict[int, bytes] = {}
    missing: dict[int | str, str] = {}
    by_table = {names[n]: f for n, f in named.items()}
    by_table.update({t: int(f) for t, f in ids.items() if f and int(f) in keys})
    for t in tables:
        if t not in by_table:
            missing[t] = "not in this build"
    table_ids = set(by_table.values())
    level = sorted(want | set(by_table.values()))
    seen = set(level)
    total = 0
    while level:  # one pass over the root per level of references
        more: set[int] = set()
        for fid in level:
            if len(got) >= max_files or total >= max_bytes:
                missing[fid] = "over the run's limit"
                continue
            if keys.get(fid) is None:
                missing[fid] = "not in this build"
                continue
            try:
                data, key = casc.read_file(fid, table=fid in table_ids)
            except CascMissing as e:
                missing[fid] = str(e)
                continue
            got[fid] = data
            if key in casc.blanked:
                missing[fid] = "partly encrypted: those rows left blank"
            total += len(data)
            if follow and data[:4] in (b"MD21", b"SKL1"):
                more |= model_refs(data) - seen
        seen |= more
        if more:
            keys.update(casc.content_keys(more)[0])
        level = sorted(more)
    return got, by_table, missing


def casc_kind(data: bytes) -> str:
    return CASC_KINDS.get(data[:4], "bin")


def casc_extract(root: Path, out: Path, fdids, tables, follow: bool = True) -> dict:
    """--casc-extract: the files to a folder, one per file id
    (<id>.<kind>, tables as <Name>.db2), and manifest.json. Read-only on the
    install. For a check by hand; the shipper's own run uploads instead."""
    casc = Casc(root)
    got, by_table, missing = casc_files(casc, fdids, tables, follow)
    out.mkdir(parents=True, exist_ok=True)
    table_of = {f: t for t, f in by_table.items()}
    files = {}
    for fid, data in sorted(got.items()):
        kind = casc_kind(data)
        name = f"{table_of[fid]}.db2" if fid in table_of else f"{fid}.{kind}"
        (out / name).write_bytes(data)
        files[str(fid)] = {"name": name, "kind": kind, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest = {"product": casc.product, "version": casc.version, "build_key": casc.build_key,
                "locale": casc.locale_name, "tables": by_table, "files": files,
                "missing": {str(k): v for k, v in sorted(missing.items(), key=lambda kv: str(kv[0]))}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def casc_diagnose(root: Path, fdids=()) -> list[str]:
    """--casc-diagnose: the storage's structure, never a file's contents:
    the local indexes per bucket and their headers, the archives' sizes, and
    where the encoding table is (its key's first 9 bytes, the entries that
    name it in every index version, what the archive header there says)."""
    out: list[str] = []
    try:
        casc = Casc(root)
    except CascError as e:
        return [f"install: {e}"]
    out.append(f"install: {casc.product} {casc.version}, locale {casc.locale_name}, platform {sys.platform}")
    out += _diagnose_folders(casc)
    files = casc._index_files()
    out.append(f"indexes: {sum(len(v) for v in files.values())} .idx files in {len(files)} buckets")
    for bucket in sorted(files):
        vers = [v for v, _ in files[bucket]]
        try:
            raw = files[bucket][0][1].read_bytes()
            h = casc._index_header(raw)
            ent, shape = casc._index_entries(raw)
            esz = shape[0] + shape[1] + shape[2]
            keys = [ent[i:i + shape[0]] for i in range(0, len(ent), esz)]
            out.append(
                f"  bucket {bucket:02x}: versions {', '.join(f'{v:08x}' for v in vers)}; newest: header {h['header_size']}"
                f" v{h['version']} bucket {h['bucket']:02x} extra {h['extra']} size/pos/key bytes {h['size_len']}/"
                f"{h['pos_len']}/{h['key_len']} offset bits {h['offset_bits']} segment {h['segment']};"
                f" {h['length']} entry bytes ({h['length'] % esz} left over), {len(keys)} entries,"
                f" {'sorted' if keys == sorted(keys) else 'NOT sorted'}, file {len(raw)} bytes")
        except (OSError, struct.error) as e:
            out.append(f"  bucket {bucket:02x}: versions {vers}; unreadable ({e})")
    data = sorted((casc.data_dir / "data").glob("data.[0-9][0-9][0-9]"))
    out.append(f"archives: {len(data)} data.NNN files, largest {max((p.stat().st_size for p in data), default=0)} bytes")
    keys = (casc.config.get("encoding") or "").split()
    out.append(f"build config: encoding has {len(keys)} keys, encoding-size {casc.config.get('encoding-size') or '?'}")
    if len(keys) < 2:
        return out
    out += _diagnose_key(casc, files, "encoding", bytes.fromhex(keys[1]))
    try:
        for ek in casc.ekeys(bytes.fromhex((casc.config.get("root") or "").split()[0])):
            out += _diagnose_key(casc, files, "root", ek)
    except (CascError, CascMissing, struct.error, ValueError, IndexError) as e:
        out.append(f"root key: {type(e).__name__}: {e}")
    for what, step in (("encoding table", lambda: casc._encoding()), ("root", lambda: casc.content_keys(set()))):
        try:
            step()
            out.append(f"{what}: reads")
        except (CascError, CascMissing, struct.error, ValueError, IndexError) as e:
            out.append(f"{what}: {type(e).__name__}: {e}")
    try:
        keys, _ = casc.content_keys({int(f) for f in fdids})
    except (CascError, CascMissing) as e:
        return [*out, f"file ids: {e}"]
    for fid in sorted({int(f) for f in fdids}):
        variants = casc.variants.get(fid, [])
        if not variants:
            out.append(f"file {fid}: not in the root")
            continue
        out.append(f"file {fid}: {len(variants)} root entries, {len(casc.options(fid))} worth trying")
        for n, (loc, content, ck) in enumerate(variants):
            tag = f"file {fid} root {n + 1}/{len(variants)} locale 0x{loc:08x} flags 0x{content:08x}"
            try:
                eks = casc.ekeys(ck)
            except CascMissing as e:
                out.append(f"{tag}: {e}")
                continue
            for m, ek in enumerate(eks):
                out.append(f"{tag} encoding {m + 1}/{len(eks)}: {_diagnose_entry(casc, ek)}")
    return out


def _diagnose_folders(casc: Casc) -> list[str]:
    """What the storage folder holds, by folder: file counts, sizes, kinds
    and the newest change (a client that keeps what it downloads somewhere
    else shows there). Names Blizzard gives its folders only."""
    out = []
    base = casc.data_dir
    try:
        dirs = sorted(p for p in base.iterdir() if p.is_dir())
    except OSError as e:
        return [f"storage folder: unreadable ({e.strerror or e})"]
    for d in dirs:
        n = size = newest = 0
        kinds: dict[str, int] = {}
        try:
            for p in d.rglob("*"):
                if p.is_file():
                    st = p.stat()
                    n += 1
                    size += st.st_size
                    newest = max(newest, st.st_mtime)
                    k = "data.NNN" if re.fullmatch(r"data\.\d{3}", p.name) else p.suffix.lower() or "(none)"
                    kinds[k] = kinds.get(k, 0) + 1
        except OSError:
            pass
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(newest)) if newest else "-"
        top = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:6])
        out.append(f"folder Data/{d.name}: {n} files, {size} bytes, newest change {when} UTC; {top}")
    return out


def _diagnose_key(casc: Casc, files: dict, what: str, ek: bytes) -> list[str]:
    """Every entry naming one key in every index version, and what the
    archive header there says."""
    out = [f"{what} key (first 9 bytes) {ek[:9].hex()}, bucket {casc._bucket(ek[:9]):02x}"]
    for bucket in sorted(files):
        for ver, p in files[bucket]:
            try:
                ent, shape = casc._index_entries(p.read_bytes())
            except (OSError, struct.error):
                continue
            for e in casc._find(ent, ek[:shape[0]], shape):
                archive, offset, size = casc._entry(e, shape)
                d = casc.data_dir / "data" / f"data.{archive:03d}"
                dsize = d.stat().st_size if d.is_file() else -1
                line = (f"  in bucket {bucket:02x} version {ver:08x}: position bytes"
                        f" {e[shape[0]:shape[0] + shape[1]].hex()} size bytes {e[shape[0] + shape[1]:].hex()}"
                        f" -> archive {archive} offset {offset} size {size}; data.{archive:03d} is {dsize} bytes,"
                        f" {'fits' if 0 <= offset + size <= dsize else 'DOES NOT FIT'}")
                if 0 <= offset + 30 <= dsize:
                    with d.open("rb") as f:
                        f.seek(offset)
                        head = f.read(34)
                    hsz = struct.unpack_from("<I", head, 16)[0] if len(head) >= 20 else -1
                    line += (f"; archive header: key {'matches' if head[:16] == ek[::-1] else 'differs'} (reversed),"
                             f" size field {hsz} ({'matches' if hsz == size else 'differs'}),"
                             f" BLTE after it: {'yes' if head[30:34] == b'BLTE' else 'no'}")
                out.append(line)
    if len(out) == 1:
        out.append("  in no index")
    return out


def _diagnose_entry(casc: Casc, ek: bytes) -> str:
    """Where one encoded file sits and what its headers say, no contents:
    every entry the indexes have for it."""
    places = casc._locations(ek)
    if not places:
        return "in no index"
    lines = [_diagnose_place(casc, ek, *at) for at in places]
    return lines[0] if len(lines) == 1 else f"{len(lines)} entries: " + " | ".join(lines)


def _diagnose_place(casc: Casc, ek: bytes, archive: int, offset: int, size: int) -> str:
    d = casc.data_dir / "data" / f"data.{archive:03d}"
    dsize = d.stat().st_size if d.is_file() else -1
    line = f"archive {archive} offset {offset} size {size}, {'fits' if 0 <= offset + size <= dsize else 'DOES NOT FIT'}"
    if not 30 < size <= CASC_MAX_FILE + 30 or offset + size > dsize:
        return line
    with d.open("rb") as f:
        f.seek(offset)
        raw = f.read(size)
    hsz = struct.unpack_from("<I", raw, 16)[0]
    body = raw[30:]
    if body[:4] != b"BLTE" and raw[:4] == b"BLTE":  # an entry with no header
        body = raw
        line += "; no header, BLTE at the entry"
    line += (f"; header key {'matches' if raw[:16] == ek[::-1] else 'differs'}, size field"
             f" {'matches' if hsz == size else f'differs ({hsz})'}; body: {body[:4] == b'BLTE' and 'BLTE' or 'not BLTE'},"
             f" {100 * body.count(0) // max(len(body), 1)}% zero bytes")
    if body[:4] == b"BLTE":
        try:
            b = Blte(body)
            modes: dict[str, int] = {}
            for off, _comp, _dec, _md5 in b.blocks:
                m = body[off:off + 1].decode("latin-1")
                modes[m] = modes.get(m, 0) + 1
            line += ", blocks " + " ".join(f"{k}x{v}" for k, v in sorted(modes.items()))
        except CascMissing as e:
            line += f", {e}"
    return line


# ---------------------------------------------------------------- Ed25519 (verify only)

# The update's signature check (check_update). Python's standard library has
# no Ed25519, and the shipper takes no dependency, so this is the reference
# code of RFC 8032 section 6 (Simplified BSD License, IETF Trust), verify
# half, unchanged but for names and two fixes: a wrong-length signature or
# key returns False instead of passing through. Slow (tens of ms) and not
# constant-time, which a check of public data doesn't need. Test vectors:
# tests/test_shipper_signing.py (RFC 8032 section 7.1).
_ED_P = 2 ** 255 - 19
_ED_Q = 2 ** 252 + 27742317777372353535851937790883648493
_ED_D = -121665 * pow(121666, _ED_P - 2, _ED_P) % _ED_P
_ED_SQRT_M1 = pow(2, (_ED_P - 1) // 4, _ED_P)


def _ed_add(P, Q):
    A, B = (P[1] - P[0]) * (Q[1] - Q[0]) % _ED_P, (P[1] + P[0]) * (Q[1] + Q[0]) % _ED_P
    C, D = 2 * P[3] * Q[3] * _ED_D % _ED_P, 2 * P[2] * Q[2] % _ED_P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F, G * H, F * G, E * H)


def _ed_mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _ed_add(Q, P)
        P = _ed_add(P, P)
        s >>= 1
    return Q


def _ed_equal(P, Q) -> bool:
    return (P[0] * Q[2] - Q[0] * P[2]) % _ED_P == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _ED_P == 0


def _ed_recover_x(y: int, sign: int) -> int | None:
    if y >= _ED_P:
        return None
    x2 = (y * y - 1) * pow(_ED_D * y * y + 1, _ED_P - 2, _ED_P)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_ED_P + 3) // 8, _ED_P)
    if (x * x - x2) % _ED_P != 0:
        x = x * _ED_SQRT_M1 % _ED_P
    if (x * x - x2) % _ED_P != 0:
        return None
    if (x & 1) != sign:
        x = _ED_P - x
    return x


_ED_GY = 4 * pow(5, _ED_P - 2, _ED_P) % _ED_P
_ED_GX = _ed_recover_x(_ED_GY, 0)
_ED_G = (_ED_GX, _ED_GY, 1, _ED_GX * _ED_GY % _ED_P)


def _ed_compress(P) -> bytes:
    zinv = pow(P[2], _ED_P - 2, _ED_P)
    x, y = P[0] * zinv % _ED_P, P[1] * zinv % _ED_P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _ed_decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _ed_recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _ED_P)


def _ed_hash_q(b: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b).digest(), "little") % _ED_Q


def ed25519_verify(public: bytes, msg: bytes, signature: bytes) -> bool:
    if len(public) != 32 or len(signature) != 64:
        return False
    A = _ed_decompress(public)
    if not A:
        return False
    Rs = signature[:32]
    R = _ed_decompress(Rs)
    if not R:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _ED_Q:
        return False
    h = _ed_hash_q(Rs + public + msg)
    return _ed_equal(_ed_mul(s, _ED_G), _ed_add(R, _ed_mul(h, A)))


# ---------------------------------------------------------------- auto-update

# Once every 2 hours at most, after the run's own work: the shipper asks the
# server it ships to for the current version (GET <base>/install/update/shipper,
# with the upload password) and, when it is newer, takes the file from the same
# server, checks it against the release's signature, checks that it compiles,
# then replaces itself (the old copy stays as wow_stats.py.prev). The new
# version runs from the next run on.
#
# The signature (security review 2026-11-20, finding 2): each release signs a
# statement of its version and every shipper file's sha256 with the project's
# Ed25519 key (tools/release/shipper_sign.py, in release.yml's sign job), and
# the server serves that statement as it is. The shipper takes only what the
# statement names and checks it with UPDATE_KEY, so whoever takes over a
# server can't push code to the players' computers: no valid signature, no
# update. A failed check keeps the running version and says why in the log
# and in the setup report (the owner's overview shows it); the update line
# on the start page still works by hand. Never a downgrade; any failure keeps
# the running version and logs one line. `auto_update = false` in the config
# pins it.
UPDATE_EVERY_S = 2 * 3600  # owner, 2026-11-20: every 2 hours for now (was 6)
# The public half of the key releases are signed with (Ed25519, hex). A
# self-hoster who builds their own shipper pins their own key here with
# `tools/release/shipper_sign.py sign --key <file> --pin` (docs/self-host/
# upgrade.md, "Signing your own build").
UPDATE_KEY = "b3f7c6004ecadefdbcc43ddcccab28fbe1e17f2910d2b12611bb2b7bd0f11990"
UPDATE_PATH = "/install/update/shipper"
UPDATE_MAX_BYTES = 8 * 1024 * 1024
# The files that define the background program, per platform: when the
# server's differ from the copies the installer left next to the script, the
# installer runs again (detached) to rewrite the agent or the task.
AGENT_FILES = {"darwin": ("install-mac.sh", "wow-stats.plist"), "win32": ("install-windows.ps1",)}
SELF = Path(__file__).resolve()


def _platform() -> str:
    return "win32" if WINDOWS else sys.platform


class UpdateError(Exception):
    pass


def version_tuple(v) -> tuple[int, ...] | None:
    """X.Y.Z or a release candidate X.Y.Z-rc.N, which sorts below X.Y.Z.
    Shippers before 0.7.0 only read X.Y.Z: they wait for the final."""
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?", str(v or "").strip())
    if not m:
        return None
    a, b, c, rc = m.groups()
    return (int(a), int(b), int(c), 0, int(rc)) if rc else (int(a), int(b), int(c), 1, 0)


def auto_update_on() -> bool:
    """On unless the config says `auto_update = false`."""
    v = CONFIG.get("auto_update", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def install_dir() -> Path:
    """Where the installers put the script: only that copy updates itself
    (a git checkout run by hand is never rewritten)."""
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "wow-forever-coach"
    return HOME / ".local" / "share" / "wow-forever-coach"


def update_source() -> tuple[str, dict] | None:
    """(the server's base URL, the Authorization header) from [ship], None
    when the receiver isn't a wow-forever-coach /ingest. Raises UpdateError for a
    plain-HTTP server other than this computer."""
    settings = ship_settings()
    if settings is None:
        return None
    url, headers = settings
    u = urllib.parse.urlsplit(url)
    path = u.path.rstrip("/")
    if not path.endswith("/ingest") or u.scheme not in ("https", "http"):
        return None
    if u.scheme == "http" and u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise UpdateError("only over https (or from this computer)")
    base = urllib.parse.urlunsplit((u.scheme, u.netloc, path[: -len("/ingest")], "", ""))
    return base, {k: v for k, v in headers.items() if k == "Authorization"}


def _fetch(url: str, headers: dict, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={**headers, "User-Agent": f"wow-forever-coach-shipper/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("the server has no update endpoint") from None
        raise UpdateError(f"the server answered HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError(f"server unreachable ({getattr(e, 'reason', e)})") from None
    if len(data) > limit:
        raise UpdateError(f"{url.rsplit('/', 1)[-1]} is over {limit} bytes")
    return data


def signed_release(man: dict) -> dict:
    """The release statement in the manifest's `signature`, once its
    signature checks out with UPDATE_KEY: {"version", "files": {name:
    {"sha256", "size"}}}. UpdateError otherwise."""
    sig = man.get("signature")
    if not isinstance(sig, dict):
        raise UpdateError("the server's update isn't signed (a build without the release signature)")
    statement, signature = sig.get("statement"), sig.get("signature")
    try:
        raw = base64.b64decode(str(signature), validate=True)
        ok = isinstance(statement, str) and ed25519_verify(bytes.fromhex(UPDATE_KEY), statement.encode(), raw)
    except ValueError:
        ok = False
    if not ok:
        raise UpdateError("the update's signature doesn't match this shipper's key")
    try:
        rel = json.loads(statement)
    except ValueError:
        rel = None
    if not isinstance(rel, dict) or not isinstance(rel.get("files"), dict):
        raise UpdateError("the signed statement isn't a release")
    if str(rel.get("version")) != str(man.get("version")):
        raise UpdateError(f"the signed release is {rel.get('version')}, the server announces {man.get('version')}")
    return rel


def _verified(base: str, headers: dict, files: dict, name: str) -> bytes:
    spec = files.get(name) if isinstance(files, dict) else None
    want = spec.get("sha256") if isinstance(spec, dict) else None
    if not isinstance(want, str) or not re.fullmatch(r"[0-9a-f]{64}", want):
        raise UpdateError(f"no sha256 for {name}")
    data = _fetch(f"{base}{UPDATE_PATH}/{name}", headers, UPDATE_MAX_BYTES)
    if hashlib.sha256(data).hexdigest() != want:
        raise UpdateError(f"{name}: sha256 mismatch")
    return data


def _file_sha(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def agent_changed(files: dict) -> tuple[str, ...]:
    """The platform's agent files when the server's differ from the copies
    next to the script; () when they match, or when there are no copies to
    compare (an install made before they were kept: left alone)."""
    names = AGENT_FILES.get(_platform(), ())
    here = [(n, _file_sha(SELF.parent / n)) for n in names]
    if not names or any(h is None for _, h in here):
        return ()
    want = {n: (files.get(n) or {}).get("sha256") if isinstance(files, dict) else None for n in names}
    return names if any(h != want[n] for n, h in here) else ()


def rerun_installer(stage: Path) -> None:
    """The platform's installer from `stage`, detached, after this run ends:
    it rewrites the agent (launchd) or the task, and reloads it. Its own
    session, so launchd's end-of-job cleanup doesn't take it along."""
    logf = open(LOG, "ab") if LOG.parent.is_dir() else subprocess.DEVNULL
    env = {**os.environ, "WOW_FOREVER_COACH_QUIET": "1", "WOW_FOREVER_COACH_CONFIG": str(config_path())}
    if WINDOWS:
        # Re-registering a running task is fine (-Force); MultipleInstances
        # IgnoreNew skips its start while this run is still on.
        ps = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
              "-File", str(stage / "install-windows.ps1")]
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        try:  # out of the task's job, when Task Scheduler allows it
            subprocess.Popen(ps, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                             creationflags=flags | 0x01000000)
        except OSError:
            subprocess.Popen(ps, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                             creationflags=flags)
    else:
        subprocess.Popen(["/bin/sh", "-c", 'sleep 5; exec /bin/bash "$1"', "sh", str(stage / "install-mac.sh")],
                         env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True)


def apply_update(new: bytes) -> None:
    """Writes the new script next to this one, keeps this one as .prev, and
    swaps them in one rename."""
    tmp = SELF.with_name(".wow_stats.py.new")
    with tmp.open("wb") as fh:  # on the disk before the rename: an empty script after a power cut runs nothing again
        fh.write(new)
        fh.flush()
        flush_fd(fh.fileno())
    if not WINDOWS:
        tmp.chmod(0o755)
    prev = SELF.with_name(SELF.name + ".prev")
    shutil.copy2(SELF, prev)
    fsync_path(prev)
    os.replace(tmp, SELF)
    fsync_dir(SELF.parent)


def check_update(state: dict, now: float | None = None) -> str | None:
    """The update check (see UPDATE_EVERY_S): None when skipped, else
    "current", "updated" or "kept" (a failure, logged)."""
    # 0.16's folder too: an install the 1.0.0 installer couldn't move updates where it is.
    if not auto_update_on() or SELF.parent not in (install_dir().resolve(), legacy_install_dir().resolve()):
        return None
    up = state.setdefault("update", {})
    now = time.time() if now is None else now
    try:
        last = float(up["checked"]) if "checked" in up else None
    except (TypeError, ValueError):
        last = None
    if last is not None and 0 <= now - last < UPDATE_EVERY_S:
        return None
    up["checked"] = now
    try:
        src = update_source()
        if src is None:
            return None
        base, headers = src
        try:
            man = json.loads(_fetch(base + UPDATE_PATH, headers, 64 * 1024))
        except ValueError:
            raise UpdateError("the server's answer isn't JSON") from None
        if not isinstance(man, dict):
            raise UpdateError("the server's answer isn't a manifest")
        new_v, cur_v = version_tuple(man.get("version")), version_tuple(VERSION)
        if new_v is None:
            raise UpdateError("the server names no version")
        # Run from 0.16's folder (migrate.py): the same version is still taken, for its installer, which
        # moves the install and replaces the agent. Every check until it did: resumable.
        legacy = SELF.parent == legacy_install_dir().resolve() and bool(AGENT_FILES.get(_platform()))
        if cur_v is not None and (new_v < cur_v or (new_v == cur_v and not legacy)):  # never a downgrade
            up.pop("refused", None)
            return "current"
        files = signed_release(man)["files"]
        new = _verified(base, headers, files, "wow_stats.py")
        try:
            compile(new, str(SELF), "exec")
        except (SyntaxError, ValueError) as e:
            raise UpdateError(f"the new version doesn't compile ({e})") from None
        m = re.search(rb'(?m)^VERSION = "([^"]+)"$', new)
        if not m or version_tuple(m.group(1).decode()) != new_v:
            raise UpdateError("the new file's version isn't the one announced")
        extra = _verified(base, headers, files, "foreverdb_send.py") if "foreverdb_send.py" in files else None
        if extra is not None:
            try:
                compile(extra, "foreverdb_send.py", "exec")
            except (SyntaxError, ValueError) as e:
                raise UpdateError(f"foreverdb_send.py doesn't compile ({e})") from None
        agent = AGENT_FILES[_platform()] if legacy else agent_changed(files)
        stage = SELF.parent / ".update"
        if agent:
            shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir()
            for n in agent:
                (stage / n).write_bytes(_verified(base, headers, files, n))
            (stage / "wow_stats.py").write_bytes(new)
        if extra is not None:  # beside the script, before it: the new version finds it
            side = SELF.with_name("foreverdb_send.py")
            tmp = side.with_name(".foreverdb_send.py.new")
            tmp.write_bytes(extra)
            os.replace(tmp, side)
        if new_v != cur_v:
            apply_update(new)
    except (UpdateError, OSError) as e:
        log(f"auto-update: {e}; keeping {VERSION}")
        up["refused"] = str(e)[:200]
        return "kept"
    up.pop("refused", None)
    if new_v == cur_v:
        log(f"auto-update: {VERSION} from {SELF.parent}: its installer runs again to move it to the new folder")
    else:
        log(f"auto-update: {VERSION} -> {man['version']}, from the next run on"
            + ("; the background program is set up again" if agent else ""))
    if agent:
        rerun_installer(stage)
    return "updated"


# ---------------------------------------------------------------- the 3D view's files: sending

# Sending them: after the events, at most every ASSETS_EVERY_S, the shipper
# asks its server what it still wants (GET <base>/install/assets/need, with
# the upload password) and sends those files from the install, one POST
# each: the client tables first, then the files the characters need with
# what their models name. At most ASSETS_RUN_BYTES a run; the rest goes at
# the next one. `model3d_files = false` in the config turns it off (the 3D
# view then shows Battle.net's picture). Same trust as the auto-update: the
# same server and password, HTTPS (or this computer), no redirects.
ASSETS_PATH = "/install/assets"
ASSETS_EVERY_S = 15 * 60
ASSETS_RUN_BYTES = 96 * 1024 * 1024
ASSETS_ROUNDS = 6  # model, skin and skeleton, parent skeleton, animations, and spare


def assets_on() -> bool:
    """On unless the config says `model3d_files = false`."""
    v = CONFIG.get("model3d_files", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def _assets_call(url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    """(status, body) of one GET (no body) or POST; 0 when unreachable."""
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET",
                                 headers={**headers, "User-Agent": f"wow-forever-coach-shipper/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
            return r.status, r.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096)
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def _assets_due(st: dict, now: float, force: bool) -> bool:
    """Time for a round: forced, more left from the last run, or
    ASSETS_EVERY_S since the last check."""
    try:
        last = float(st.get("checked", 0))
    except (TypeError, ValueError):
        last = 0.0
    return force or bool(st.get("more")) or not 0 <= now - last < ASSETS_EVERY_S


class _AssetSend:
    """One run's sending of the 3D view's files to one server: what it asks
    for (need), and the counts of what went."""

    def __init__(self, base: str, auth: dict, casc: Casc, st: dict):
        self.base, self.auth, self.casc, self.st = base, auth, casc, st
        self.q = urllib.parse.urlencode({"build": casc.version})
        self.sent = self.size = self.refused = 0
        self.limit = 16 * 1024 * 1024

    def need(self) -> dict | None:
        code, body = _assets_call(f"{self.base}{ASSETS_PATH}/need?{self.q}", self.auth)
        if code != 200:
            if code not in (0, 404):  # 404: a server without the 3D files
                log(f"3d files: the server answered HTTP {code}")
            return None
        try:
            d = json.loads(body)
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    def tables(self, tables: dict[str, int]) -> None:
        """The client tables the server asked for."""
        got, by_name, _ = casc_files(self.casc, [], tables, follow=False)
        for name in tables:
            data = got.get(by_name.get(name, -1))
            if data is None or len(data) > self.limit:
                continue
            code, _ = _assets_call(f"{self.base}{ASSETS_PATH}/table/{name}?{self.q}", self.auth, data)
            if code == 200:
                self.sent, self.size = self.sent + 1, self.size + len(data)
            else:
                self.refused += 1

    def files(self, got: dict[int, bytes]) -> bool | None:
        """The files read, within the server's limit and the run's bytes:
        True or False when it stopped early (some left for the next run, or
        none until the server has room), None when it sent them all."""
        for fid, data in got.items():
            if len(data) > self.limit:
                continue
            if self.size + len(data) > ASSETS_RUN_BYTES:
                return True
            headers = {**self.auth, "X-Content-SHA256": hashlib.sha256(data).hexdigest()}
            code, _ = _assets_call(f"{self.base}{ASSETS_PATH}/file/{fid}", headers, data)
            if code == 200:
                self.sent, self.size = self.sent + 1, self.size + len(data)
            elif code in (0, 429, 507):  # unreachable, today's budget, the server's room: next run
                return code != 507
            else:
                self.refused += 1
        return None

    def note_too_big(self, got: dict[int, bytes]) -> None:
        big = sorted(fid for fid, data in got.items() if len(data) > self.limit)
        if big and self.st.get("too_big") != big:  # once, not every run
            log(f"3d files: {len(big)} file(s) over the server's {self.limit // (1024 * 1024)} MB limit, not sent")
        self.st["too_big"] = big

    def rounds(self, n: dict) -> bool:
        """The server names what it still wants, the files its stored models
        name included, so a model's skin, skeleton and animation come in
        the rounds after it and nothing it already has is sent again. True
        when there is more for the next run."""
        more = False
        for _ in range(ASSETS_ROUNDS):
            files = [int(f) for f in n.get("files") or [] if str(f).isdigit()]
            if not files or more:
                break
            got, _, missing = casc_files(self.casc, files, follow=False,
                                         max_bytes=max(1, ASSETS_RUN_BYTES - self.size))
            if "over the run's limit" in missing.values():
                more = True
            before = self.sent
            self.note_too_big(got)
            stopped = self.files(got)
            if stopped is not None:
                more = stopped
            if self.sent == before:
                break
            n = self.need() or {}
        return more

    def add_to(self, tally: dict | None) -> None:
        if tally is not None:
            tally["files"] = tally.get("files", 0) + self.sent
            tally["bytes"] = tally.get("bytes", 0) + self.size
            tally["files_refused"] = tally.get("files_refused", 0) + self.refused

    def log_sent(self) -> None:
        if self.sent or self.refused:
            log(f"3d files: {self.sent} sent ({self.size // 1024} KB)"
                + (f", {self.refused} refused" if self.refused else "")
                + ("; more next run" if self.st.get("more") else ""))

    def run(self, n: dict, tables: dict[str, int]) -> None:
        if tables:
            self.tables(tables)
            n = self.need() or {}
        self.st["more"] = self.rounds(n)


def _open_casc(st: dict) -> Casc | None:
    """The game's own storage, None (logged once per error) when unreadable."""
    try:
        casc = Casc(WOW.parent)
    except CascError as e:
        if st.get("error") != str(e):  # once, not every run
            log(f"3d files: can't read the game's files ({e})")
        st["error"] = str(e)
        return None
    st.pop("error", None)
    return casc


def ship_assets(state: dict, now: float | None = None, force: bool = False,
                tally: dict | None = None) -> str | None:
    """The 3D view's files (above): None when skipped, else what happened.
    force: now, whatever the last run's time (--prefill); tally gets the counts."""
    if not assets_on():
        return None
    st = state.setdefault("assets", {})
    now = time.time() if now is None else now
    if not _assets_due(st, now, force):
        return None
    st["checked"] = now
    try:
        src = update_source()
    except UpdateError as e:
        log(f"3d files: {e}")
        return "refused"
    if src is None:
        return None
    casc = _open_casc(st)
    if casc is None:
        return "no install"
    send = _AssetSend(*src, casc, st)
    n = send.need()
    if n is None:
        return "no server"
    send.limit = int(n.get("max_file") or 0) or 16 * 1024 * 1024
    tables = {str(k): int(v) for k, v in (n.get("tables") or {}).items() if re.fullmatch(r"[A-Za-z]{1,40}", str(k))}
    try:
        send.run(n, tables)
    except CascError as e:
        log(f"3d files: can't read the game's files ({e})")
        return "no install"
    finally:
        send.add_to(tally)
    send.log_sent()
    return "sent" if send.sent else "nothing new"


# ---------------------------------------------------------------- item facts from the game's hotfix cache

# Forever's newest items (a dungeon added in a patch) reach the game client
# as hotfixes, not in its files: the server sends them at login and the
# client keeps them in _forever_/Cache/ADB/<locale>/DBCache.bin. No data
# source we can use has them yet (wago.tools and forever-db read the files,
# where those rows are encrypted), so the server would know a new dungeon's
# drops by name only. This reads that one file, read-only, and sends the
# facts of the weapons and armour the server says it lacks: id, name, slot,
# class and subclass, quality, item level, required level, stat ids with
# their allocations, speed, binding, icon file id, vendor price, which
# classes may use it. Never the
# whole cache, never another table's rows.
#
# Once per change of the file: the shipper sends [id, hash of its facts]
# for every item in the cache (POST <base>/install/items/need), the server
# answers the ids it wants (not in its reference, or stored with another
# hash) and whether it needs the client's RandPropPoints table (the stat
# budget per item level, which turns an allocation into a number: read from
# the game's storage like the 3D view's tables). Same server, password and
# rules as the 3D files; `item_facts = false` in the config turns it off.
ITEMS_PATH = "/install/items"
ITEMS_RETRY_S = 15 * 60          # after a failed try
ITEMS_RECHECK_S = 24 * 3600      # unchanged cache: ask again once a day (the server may have lost its copy)
DBCACHE_MAX = 64 * 1024 * 1024   # the real one is ~8 MB
HOTFIX_ROW_MAX = 64 * 1024
HOTFIX_ENTRIES_MAX = 2_000_000
ITEMS_POST_MAX = 500
HOTFIX_HEADER = {9: 44}          # DBCache.bin version -> header size (magic, version, build, 32-byte hash)
HOTFIX_VALID = 1                 # a row's status: 1 valid, 2 removed, 3 invalid, 4 not public
HOTFIX_QUERIED = 0x1000000       # push ids from here on: rows the client asked the server for
HOTFIX_SPARSE, HOTFIX_ITEM = 0x919BE54E, 0x50238EC2  # ItemSparse, Item (WoWDBDefs' table hashes)
# ItemSparse Flags_4: a caster weapon's lower damage (0x100), its spell
# power or a healing weapon's (0x200, 0x400): wow_forever_coach.itemfacts.
CASTER_FLAGS = 0x100 | 0x200 | 0x400
# The rows as Forever 1.60 writes them (WoWDBDefs, ItemSparse layout
# 6FCC3191 and Item 9A2A4834; the id is the row's record id). A row whose
# length doesn't match is skipped; when most don't, the layout changed and
# nothing is sent until this is updated.
_SPARSE_STRINGS = ("Description_lang", "Display3_lang", "Display2_lang", "Display1_lang", "Display_lang")
_SPARSE_FIELDS = (
    ("ExpansionID", "i", 1), ("DmgVariance", "f", 1), ("LimitCategory", "i", 1), ("DurationInInventory", "I", 1),
    ("QualityModifier", "f", 1), ("BagFamily", "I", 1), ("StartQuestID", "i", 1), ("LanguageID", "i", 1),
    ("ItemRange", "f", 1), ("StatPercentageOfSocket", "f", 10), ("StatPercentEditor", "i", 10),
    ("StatModifier_bonusStat", "i", 10), ("Stackable", "i", 1), ("MaxCount", "i", 1), ("MinReputation", "i", 1),
    ("RequiredAbility", "I", 1), ("AllowableRace", "i", 2), ("SellPrice", "I", 1), ("BuyPrice", "I", 1),
    ("VendorStackCount", "I", 1), ("PriceVariance", "f", 1), ("PriceRandomValue", "f", 1), ("Flags", "i", 5),
    ("OppositeFactionItemID", "i", 1), ("ModifiedCraftingReagentItemID", "i", 1), ("ContentTuningID", "i", 1),
    ("PlayerLevelToItemLevelCurveID", "i", 1), ("ItemLevelOffsetCurveID", "i", 1),
    ("ItemLevelOffsetItemLevel", "i", 1), ("ItemSquishEraID", "i", 1), ("ItemNameDescriptionID", "H", 1),
    ("RequiredTransmogHoliday", "H", 1), ("RequiredHoliday", "H", 1), ("Gem_properties", "H", 1),
    ("Socket_match_enchantment_ID", "H", 1), ("TotemCategoryID", "H", 1), ("InstanceBound", "H", 1),
    ("ZoneBound", "H", 2), ("ItemSet", "H", 1), ("LockID", "H", 1), ("PageID", "H", 1), ("ItemDelay", "H", 1),
    ("MinFactionID", "H", 1), ("RequiredSkillRank", "H", 1), ("RequiredSkill", "H", 1), ("ItemLevel", "H", 1),
    ("AllowableClass", "h", 1), ("ArtifactID", "B", 1), ("SpellWeight", "B", 1), ("SpellWeightCategory", "B", 1),
    ("SocketType", "B", 3), ("SheatheType", "B", 1), ("Material", "B", 1), ("PageMaterialID", "B", 1),
    ("Bonding", "B", 1), ("DamageType", "B", 1), ("ContainerSlots", "B", 1), ("RequiredPVPMedal", "B", 1),
    ("RequiredPVPRank", "b", 1), ("RequiredLevel", "b", 1), ("InventoryType", "b", 1),
    ("OverallQualityID", "b", 1), ("AmmunitionType", "B", 1))
_ITEM_FIELDS = (
    ("ClassID", "i", 1), ("SubclassID", "B", 1), ("Material", "B", 1), ("InventoryType", "b", 1),
    ("SheatheType", "B", 1), ("ItemPetFoodID", "i", 1), ("Sound_override_subclassID", "b", 1),
    ("IconFileDataID", "i", 1), ("ItemGroupSoundsID", "I", 1), ("ContentTuningID", "i", 1),
    ("ModifiedCraftingReagentItemID", "i", 1), ("AmmunitionType", "B", 1), ("CraftingQualityID", "i", 1),
    ("ItemSquishEraID", "i", 1), ("RecraftReagentCountPercentage", "f", 1), ("OrderSource", "B", 1))


def _layout(fields) -> tuple[struct.Struct, list[tuple[str, int, int]]]:
    """One struct for a run of fixed-size fields, and (name, first value, count) for each."""
    fmt, names, at = "<", [], 0
    for name, code, n in fields:
        fmt += f"{n}{code}" if n > 1 else code
        names.append((name, at, n))
        at += n
    return struct.Struct(fmt), names


_SPARSE_TAIL, _SPARSE_NAMES = _layout(_SPARSE_FIELDS)
_ITEM_ROW, _ITEM_NAMES = _layout(_ITEM_FIELDS)


def _fields(values: tuple, names) -> dict:
    return {name: values[at] if n == 1 else list(values[at:at + n]) for name, at, n in names}


def _sparse_row(data: bytes) -> dict | None:
    """One ItemSparse hotfix row, or None when it isn't the length the layout says."""
    pos, row = 0, {}
    for name in _SPARSE_STRINGS:
        end = data.find(b"\0", pos)
        if end < 0 or end - pos > 1024:
            return None
        row[name] = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
    if len(data) - pos != _SPARSE_TAIL.size:
        return None
    row.update(_fields(_SPARSE_TAIL.unpack_from(data, pos), _SPARSE_NAMES))
    return row


def _item_row(data: bytes) -> dict | None:
    if len(data) != _ITEM_ROW.size:
        return None
    return _fields(_ITEM_ROW.unpack_from(data, 0), _ITEM_NAMES)


def facts_hash(f: dict) -> int:
    """What the server compares to know an item's facts changed."""
    return zlib.crc32(json.dumps(f, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def hotfix_items(data: bytes) -> tuple[dict[int, dict], str]:
    """The weapons and armour in a DBCache.bin, as facts: ({item id: facts},
    "" or why there are none). Never raises: a short, damaged or unknown
    file gives what it could read up to the damage, or nothing."""
    if len(data) < 8 or data[:4] != b"XFTH":
        return {}, "not a hotfix cache"
    version = struct.unpack_from("<I", data, 4)[0]
    pos = HOTFIX_HEADER.get(version)
    if pos is None:
        return {}, f"hotfix cache version {version} isn't one this shipper reads"
    newest: dict[tuple[int, int], tuple[tuple, int, int, int]] = {}  # (table, id) -> (rank, status, start, size)
    n = 0
    while pos + 32 <= len(data) and n < HOTFIX_ENTRIES_MAX:
        if data[pos:pos + 4] != b"XFTH":
            break
        _region, push, _uniq, table, rid, size, status = struct.unpack_from("<iiIIIiB", data, pos + 4)
        if size < 0 or size > HOTFIX_ROW_MAX or pos + 32 + size > len(data):
            break
        n += 1
        if table in (HOTFIX_SPARSE, HOTFIX_ITEM):
            # A hotfix the server pushed beats a row the client asked for
            # (push = HOTFIX_QUERIED + the row's id: an item it met that its
            # files lack); the newest push of each kind wins.
            rank = (push < HOTFIX_QUERIED, push, n)
            old = newest.get((table, rid))
            if old is None or rank > old[0]:
                newest[(table, rid)] = (rank, status, pos + 32, size)
        pos += 32 + size
    sparse: dict[int, dict] = {}
    item: dict[int, dict] = {}
    bad = good = 0
    for (table, rid), (_rank, status, start, size) in newest.items():
        if status != HOTFIX_VALID:
            continue
        row = (_sparse_row if table == HOTFIX_SPARSE else _item_row)(data[start:start + size])
        if row is None:
            bad += 1
            continue
        good += 1
        (sparse if table == HOTFIX_SPARSE else item)[rid] = row
    if bad > 20 and bad > good // 20:
        return {}, f"{bad} of {bad + good} item rows don't match the layout this shipper knows (a new client?)"
    out: dict[int, dict] = {}
    for rid, s in sparse.items():
        it = item.get(rid)
        if it is None or it["ClassID"] not in (2, 4) or not 0 < rid < 10_000_000:
            continue
        name = s["Display_lang"].strip()
        if not name:
            continue
        stats = [[sid, a] for sid, a in zip(s["StatModifier_bonusStat"], s["StatPercentEditor"], strict=True)
                 if a and 0 <= sid < 256]
        f = {"id": rid, "name": name[:120], "inv": s["InventoryType"], "class": it["ClassID"],
             "sub": it["SubclassID"], "q": s["OverallQualityID"], "ilvl": s["ItemLevel"],
             "req": max(0, s["RequiredLevel"]), "stats": stats, "speed": s["ItemDelay"], "bond": s["Bonding"],
             "icon": max(0, it["IconFileDataID"]), "sell": s["SellPrice"], "unique": int(s["MaxCount"] == 1),
             "allow": s["AllowableClass"]}
        # A caster weapon's bits of Flags_4: the server adds its spell power
        # (wow_forever_coach.itemfacts.caster_power). Only when set, so no other
        # item's hash changes.
        if s["Flags"][4] & CASTER_FLAGS:
            f["caster"] = s["Flags"][4] & CASTER_FLAGS
        # A weapon's damage spread (the server reads the ItemDamage tables).
        if it["ClassID"] == 2 and 0 <= s["DmgVariance"] <= 2:
            f["var"] = s["DmgVariance"]
        f["h"] = facts_hash(f)
        out[rid] = f
    return out, ""


def item_facts_on() -> bool:
    """On unless the config says `item_facts = false`."""
    v = CONFIG.get("item_facts", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def dbcache_path(wow: Path, locale: str) -> Path:
    """The client's hotfix cache for its text locale (enUS...)."""
    return wow / "Cache" / "ADB" / locale / "DBCache.bin"


def read_dbcache(path: Path) -> bytes | None:
    """The file, or None when it's missing, unreadable or larger than DBCACHE_MAX."""
    try:
        with open(path, "rb") as f:
            data = f.read(DBCACHE_MAX + 1)
    except OSError:
        return None
    return data if len(data) <= DBCACHE_MAX else None


def _hotfix_cache_due(st: dict, now: float, force: bool) -> tuple[Casc, Path, str] | None:
    """(the install, its hotfix cache, the cache's signature) when it is time
    to look: forced, or ITEMS_RECHECK_S after the last try on the same file,
    ITEMS_RETRY_S on a changed one. None without a readable install or a
    cache (the client hasn't been logged in yet)."""
    try:
        casc = Casc(WOW.parent)
    except CascError:
        return None  # no readable install: the 3D files say why, once
    path = dbcache_path(WOW, casc.locale_name)
    try:
        info = path.stat()
    except OSError:
        return None
    sig = f"{casc.version}:{info.st_size}:{info.st_mtime_ns}"
    try:
        ago = now - float(st.get("tried", 0))
    except (TypeError, ValueError):
        ago = now
    if not force and 0 <= ago < (ITEMS_RECHECK_S if st.get("sig") == sig else ITEMS_RETRY_S):
        return None
    return casc, path, sig


class _FactsSend:
    """One run's item facts to one server (ITEMS_PATH)."""

    def __init__(self, base: str, auth: dict, casc: Casc, items: dict):
        self.base, self.auth, self.casc, self.items = base, auth, casc, items
        self.q = urllib.parse.urlencode({"build": casc.version})

    def need(self, st: dict, sig: str) -> tuple[list[int], dict[str, int], int] | str:
        """(the items it wants, the tables it wants, items a post) or, when
        it can't say, what happened."""
        body = json.dumps({"items": [[i, f["h"]] for i, f in sorted(self.items.items())]}).encode()
        code, ans = _assets_call(f"{self.base}{ITEMS_PATH}/need?{self.q}",
                                 {**self.auth, "Content-Type": "application/json"}, body)
        if code == 404:  # a server without item facts
            st["sig"] = sig
            return "no server"
        if code != 200:
            if code:
                log(f"item facts: the server answered HTTP {code}")
            return "no server"
        try:
            need = json.loads(ans)
            want = [int(i) for i in need.get("want") or [] if int(i) in self.items]
            tables = {str(k): int(v) for k, v in (need.get("tables") or {}).items()
                      if re.fullmatch(r"[A-Za-z]{1,40}", str(k))}
            per_post = max(1, min(ITEMS_POST_MAX, int(need.get("max_items") or ITEMS_POST_MAX)))
        except (ValueError, TypeError, AttributeError):
            return "no server"
        return want, tables, per_post

    def tables(self, tables: dict[str, int]) -> bool:
        """The client tables it asked for; False when it refused one."""
        try:
            got, by_name, _ = casc_files(self.casc, [], tables, follow=False)
        except CascError as e:
            log(f"item facts: can't read the game's files ({e})")
            got, by_name = {}, {}
        for name in tables:
            blob = got.get(by_name.get(name, -1))
            if blob is None:
                continue
            headers = {**self.auth, "X-Content-SHA256": hashlib.sha256(blob).hexdigest()}
            code, _ = _assets_call(f"{self.base}{ITEMS_PATH}/table/{name}?{self.q}", headers, blob)
            if code != 200:
                log(f"item facts: the server refused the {name} table (HTTP {code})")
                return False
        return True

    def facts(self, want: list[int], per_post: int, tally: dict | None) -> int | None:
        """The wanted items' facts, per_post a post: how many went, None when
        a post was refused (the rest next run)."""
        sent = 0
        for k in range(0, len(want), per_post):
            part = want[k:k + per_post]
            chunk = json.dumps({"items": [self.items[i] for i in part]}, ensure_ascii=False).encode()
            code, _ = _assets_call(f"{self.base}{ITEMS_PATH}/facts?{self.q}",
                                   {**self.auth, "Content-Type": "application/json"}, chunk)
            if code != 200:
                log(f"item facts: {sent} of {len(want)} sent, then HTTP {code}; the rest next run")
                return None
            sent += len(part)
            if tally is not None:
                tally["items"] = sent
        return sent


def _read_hotfix_items(st: dict, path: Path, sig: str) -> dict | str | None:
    """The cache's items, or "unreadable" (logged once per reason), None
    when the file can't be read."""
    data = read_dbcache(path)
    if data is None:
        return None
    items, why = hotfix_items(data)
    if why:
        if st.get("error") != why:
            log(f"item facts: {why}")
        st["error"] = why
        st["sig"] = sig  # the same file says the same: no retry before it changes
        return "unreadable"
    st.pop("error", None)
    return items


def ship_item_facts(state: dict, now: float | None = None, force: bool = False,
                    tally: dict | None = None) -> str | None:
    """The item facts (above): None when skipped, else what happened.
    force: now, whatever the last try's time (--prefill); tally gets the counts."""
    if not item_facts_on():
        return None
    st = state.setdefault("item_facts", {})
    now = time.time() if now is None else now
    due = _hotfix_cache_due(st, now, force)
    if due is None:
        return None
    casc, path, sig = due
    st["tried"] = now
    try:
        src = update_source()
    except UpdateError as e:
        log(f"item facts: {e}")
        return "refused"
    if src is None:
        return None
    items = _read_hotfix_items(st, path, sig)
    if not isinstance(items, dict):
        return items
    send = _FactsSend(*src, casc, items)
    need = send.need(st, sig)
    if isinstance(need, str):
        return need
    want, tables, per_post = need
    if tally is not None:
        tally["items_known"] = len(items) - len(want)
        tally["items"] = 0
    if tables and not send.tables(tables):
        return "refused"
    sent = send.facts(want, per_post, tally)
    if sent is None:
        return "refused"
    st["sig"] = sig
    if sent:
        log(f"item facts: {sent} item(s) the server didn't have, from the game's hotfix cache")
    return "sent" if sent else "nothing new"


PREFILL_LOCK_WAIT_S = 300   # a background run holds the lock for a minute or two
PREFILL_ROUNDS = 8           # 3D file runs (ASSETS_RUN_BYTES each) before it stops for today


def wait_lock(path: Path, wait_s: float | None = None):
    """A run typed by hand (--prefill, --backfill, --replay, --reextract):
    the lock once the background run lets it go, at most wait_s later; None
    past that. Says once that it waits, on the terminal and in the log."""
    if (lock := take_lock(path)) is not None:
        return lock
    wait_s = PREFILL_LOCK_WAIT_S if wait_s is None else wait_s
    print(f"A background run holds the lock: waiting for it (up to {int(wait_s // 60)} min)...", flush=True)
    log("another run holds the lock; waiting for it")
    end = time.monotonic() + wait_s
    while (lock := take_lock(path)) is None:
        if time.monotonic() > end:
            return None
        time.sleep(2)
    return lock


def prefill() -> int:
    """--prefill: the item facts and 3D files the server still lacks, now,
    in one pass, whatever the last run's time; then a summary and exit. The
    same calls as every run (ship_item_facts, ship_assets): nothing else is
    read or sent, events stay with the normal runs."""
    try:
        src = update_source()
    except UpdateError as e:
        print(f"Not sent: {e}.")
        return 2
    if src is None:
        print(f"Not sent: [ship] url in {config_path()} isn't a wow-forever-coach server's /ingest.")
        return 2
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    if (lock := wait_lock(ARCHIVE / ".lock")) is None:
        print("A background run is still going: try again in a few minutes.")
        return 1
    try:
        state = load_state()
        tally: dict = {}
        items = ship_item_facts(state, force=True, tally=tally)
        files = None
        # Each run sends what the server named, a model's skin and skeleton
        # a few asks later (ASSETS_ROUNDS): again until a run sends nothing.
        for _ in range(PREFILL_ROUNDS):
            files = ship_assets(state, force=True, tally=tally)
            if files != "sent":
                break
        save_state(state)
    finally:
        lock.close()
    if items is None:
        line = "item facts: off (item_facts = false)" if not item_facts_on() else \
            "item facts: no hotfix cache yet (log in once in WoW)"
    elif "items" in tally:
        line = f"item facts: {tally['items']} sent, {tally['items_known']} already on the server"
    else:
        line = f"item facts: {items}"
    print(line)
    if files is None:
        line = "3D files: off (model3d_files = false)"
    elif files in ("sent", "nothing new"):
        line = f"3D files: {tally.get('files', 0)} sent ({tally.get('bytes', 0) // 1024} KB)"
        if tally.get("files_refused"):
            line += f", {tally['files_refused']} refused"
        line += "; more to send: run it again later" if files == "sent" else "; nothing left to send"
    else:
        line = f"3D files: {files}"
    print(line)
    log("prefill: done")
    return 0 if items not in ("refused", "no server") and files not in ("refused", "no server") else 1


def reextract(tree: Path, out: Out) -> None:
    """--reextract: every archived version, then the current files (and
    Polestar Client's chunks), read again from scratch with a checkpoint of
    its own. Everything the archive holds goes to the spool again, with the
    times it had the first time (archived_versions). The normal checkpoint
    (state.json) is never read or written here, so the next normal run goes
    on where it was. Combat logs: the fights of every archived copy
    (cl_archived_fights), which is as far as the normal runs read. The
    lines a shipper up to 0.13.5 sent are in sent/ only (--replay)."""
    own: dict = {}
    if not version_files() and not git_import_pending():
        log("reextract: no versions kept (wtf_archive = false, or a first run): the current files only")
    else:
        backfill(own, out)
    step("Polestar Client", load_client, own)
    extract_tree(tree, own, out)
    ours, latest = our_characters(tree)
    step("combat log fights", cl_archived_fights, ours, latest, own, out)
    log(f"reextract: {sum(out.counts.values())} events from the archive and the current files")


def reextract_run(tree: Path, ship_it: bool) -> int:
    """--reextract as a whole run: the re-read (reextract) with its own
    checkpoint, a setup report, the spool, the send. state.json is neither
    read nor written: it used to end with a normal run that advanced
    it, so the next background run skipped play only the recovery had sent
    (recovery drill, 2026-11-22). The 3D files, item facts and update check
    wait for that background run."""
    out = Out(dry=False)
    try:
        reextract(tree, out)
        setup_event({}, out, force=True)
    except Exception:  # noqa: BLE001 - what is spooled from before still ships
        out.discard()
        log("reextract failed; sending what is spooled:\n" + traceback.format_exc())
        if ship_it:
            ship()
        return 1
    spooled = out.close()
    if spooled:
        log(f"extract: {spooled.name}:", json.dumps(dict(sorted(out.counts.items()))))
        log(f"extract: {spooled.name}:", out.summary())
    if ship_it:
        ship()
    return 0


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="extract from the live files to stdout, write nothing")
    ap.add_argument("--no-ship", action="store_true", help="archive and extract only")
    ap.add_argument("--backfill", action="store_true",
                    help="re-extract every archived version too, for records a past run missed (the normal checkpoint)")
    ap.add_argument("--replay", action="store_true",
                    help="send every event in sent/ again (a new or emptied server), then stop")
    ap.add_argument("--reextract", action="store_true",
                    help="read every archived version again from scratch, with a checkpoint of its own, and send it")
    ap.add_argument("--migrate", action="store_true",
                    help="move a wow-stats (0.16) install's config and logs to the new names, then stop "
                         "(the installers' first step; they move the program's folder after the new agent runs)")
    ap.add_argument("--print-wow-dir", action="store_true", help="print the WoW folder in use (for the installers)")
    ap.add_argument("--talents-check", action="store_true",
                    help="WoWSims Exporter: count its saves and how many match a character, read-only, counts only")
    ap.add_argument("--install-recorder", action="store_true",
                    help="put the pinned Polestar Recorder in the AddOns folder (for the installers)")
    ap.add_argument("--preflight", action="store_true",
                    help="check the setup and print a checklist (the installers' last step)")
    ap.add_argument("--prefill", action="store_true",
                    help="send the server the item facts and 3D files it still lacks, now, and print what went")
    ap.add_argument("--casc-extract", metavar="FOLDER",
                    help="copy the 3D view's files named by --fdids and --tables from the WoW install to FOLDER "
                         "(read-only on the install; a check by hand)")
    ap.add_argument("--casc-diagnose", action="store_true",
                    help="print how the WoW install's storage is laid out (indexes, archives; no file contents)")
    ap.add_argument("--fdids", default="", help="with --casc-extract: file ids, comma-separated, or @file")
    ap.add_argument("--tables", default="", help="with --casc-extract: client tables (ChrModel or ChrModel=3384313,...), "
                                                 "comma-separated, or @file")
    ap.add_argument("--wow-root", default="", help="with --casc-extract: the folder holding .build.info "
                                                   "(default: the one above the configured _forever_)")
    return ap


def _listed(v: str) -> list[str]:
    """"a,b" or "@file" holding the same."""
    v = Path(v[1:]).expanduser().read_text(encoding="utf-8") if v.startswith("@") else v
    return [x for x in re.split(r"[\s,]+", v) if x]


def _casc_diagnose(a: argparse.Namespace) -> int:
    ids = Path(a.fdids[1:]).expanduser().read_text(encoding="utf-8") if a.fdids.startswith("@") else a.fdids
    for line in casc_diagnose(Path(a.wow_root).expanduser() if a.wow_root else WOW.parent,
                              [int(x) for x in re.split(r"[\s,]+", ids) if x]):
        print(line)
    return 0


def _casc_extract(a: argparse.Namespace) -> int:
    root = Path(a.wow_root).expanduser() if a.wow_root else WOW.parent
    try:
        fdids = [int(x) for x in _listed(a.fdids)]
        # Name, or Name=file id (Forever's root has no names: only the id finds a table there).
        tables = {t.split("=", 1)[0]: int(t.split("=", 1)[1]) if "=" in t else 0 for t in _listed(a.tables)}
        man = casc_extract(root, Path(a.casc_extract).expanduser(), fdids, tables)
    except (CascError, ValueError, OSError) as e:
        log(f"casc: {e}")
        return 1
    log(f"casc: {len(man['files'])} files ({sum(f['size'] for f in man['files'].values())} bytes) "
        f"from {man['product']} {man['version']} to {a.casc_extract}; {len(man['missing'])} missing")
    return 0


def _talents_check() -> int:
    # The player's own check, typed in their terminal: never run unattended
    # (a script, an agent) against a real install.
    if not in_temp(WOW) and not (sys.stdin is not None and sys.stdin.isatty()):
        print(f"--talents-check reads your WoW folder ({WOW}): run it yourself, in a terminal.", file=sys.stderr)
        return 2
    for i, acct in enumerate(accounts(WOW / "WTF"), 1):
        print(f"account {i}: " + ", ".join(f"{v} {k}" for k, v in wowsims_counts(acct, roster(acct)).items()))
    return 0


def _install_recorder() -> int:
    try:
        # WOW_FOREVER_COACH_RECORDER_URL + WOW_FOREVER_COACH_RECORDER_SHA256: tests only (the Windows
        # end-to-end serves a fake release from localhost); both or neither, never set in production.
        url, sha = env_value("WOW_FOREVER_COACH_RECORDER_URL"), env_value("WOW_FOREVER_COACH_RECORDER_SHA256")
        said = install_recorder(WOW, url=url, sha256=sha) if url and sha else install_recorder(WOW)
    except RecorderError as e:  # the log line shows in the installer's window too
        log(f"Polestar Recorder was not installed ({e}). Install it by hand: the help page, "
            "Everything else, The addons, step by step.")
        return 1
    log(said)
    return 0


def _print_wow_dir() -> int:
    print(WOW)
    return 0


def _one_shot(a: argparse.Namespace) -> int | None:
    """The modes that do one thing and stop (the installers', the checks by
    hand): their exit code, None for a run."""
    modes = ((a.casc_diagnose, lambda: _casc_diagnose(a)), (a.casc_extract, lambda: _casc_extract(a)),
             (a.print_wow_dir, _print_wow_dir), (a.talents_check, _talents_check), (a.preflight, preflight),
             (a.prefill, prefill), (a.install_recorder, _install_recorder))
    return next((run() for on, run in modes if on), None)


def _dry_run() -> int:
    state: dict = {}
    out = Out(dry=True)
    load_client(state)
    extract_tree(WOW / "WTF", state, out)
    ours, latest = our_characters(WOW / "WTF")
    extract_combatlogs(ours, latest, state, out)
    setup_event(state, out, force=True)
    log("dry run:", json.dumps(dict(sorted(out.counts.items()))))
    log("dry run:", out.summary())
    return 0


def _keep_version() -> None:
    """This run's version of the files (archive), unless the archive is off
    (stats only: the spool and sent/ still keep every event)."""
    if archive_on():
        try:
            archive()
        except Exception as e:  # noqa: BLE001 - no version this run: the events still go, and the summary says so
            set_archive_error(f"{type(e).__name__}: {str(e)[:200]}")
            log(f"archive: no version kept this run ({ARCHIVE_ERROR})")


def _extract(tree: Path, backfill_too: bool) -> tuple[dict, bool]:
    """The run's events into the spool, and the state that counts them:
    (the state, whether the extraction failed). A failure keeps the state
    as it was: the next run extracts it again."""
    state = load_state()
    out = Out(dry=False)
    owed = archive_due(state)  # the readers whose history in the archive this PC never sent: by itself
    out.watch = tuple(p for name in owed for p in ARCHIVE_READERS[name][2])
    try:
        if backfill_too:
            backfill(state, out)
        step("Polestar Client", load_client, state)  # after the backfill: the current tree's pass takes them, once
        extract_tree(tree, state, out)
        ours, latest = our_characters(tree)
        step("combat log", extract_combatlogs, ours, latest, state, out, archive_on())
        if archive_on():
            step("old git archive", git_import)
        if owed:
            step("archive history", archive_history, state, out)
        setup_event(state, out, force=bool(out.counts))
    except Exception:  # noqa: BLE001 - what is spooled still ships, and an update may bring the fix
        out.discard()
        log("extract failed; sending what is spooled:\n" + traceback.format_exc())
        return load_state(), True  # without this run's half-done marks
    spooled = out.close()  # the spool first: a crash before the state only repeats events
    save_state(state)
    if spooled:
        log(f"extract: {spooled.name}:", json.dumps(dict(sorted(out.counts.items()))))
        log(f"extract: {spooled.name}:", out.summary() + versions_note() + archive_note(state))
    return state, False


def _foreverdb_send() -> None:
    """Off unless foreverdb_send = true; a file next to this one (docs/shipper.md)."""
    try:
        import foreverdb_send  # noqa: PLC0415

        foreverdb_send.maybe_send(sys.modules[__name__])
    except ImportError:
        if str(env_value("WOW_FOREVER_COACH_FOREVERDB_SEND", CONFIG.get("foreverdb_send", ""))).strip().lower() in (
                "1", "true", "yes", "on"):
            log("foreverdb send: foreverdb_send = true, but foreverdb_send.py is not next to this script "
                "(run the installer again, or update)")
    except Exception as e:  # noqa: BLE001 - sending to foreverdb.net never stops the shipping
        log(f"foreverdb send: {type(e).__name__}: {e}")


def _ship_all(state: dict) -> None:
    """The spool, then what goes beside it; none of those stops the others."""
    ship()
    try:
        ship_assets(state)
    except Exception as e:  # noqa: BLE001 - the 3D files never stop the shipping
        log(f"3d files: {type(e).__name__}: {e}")
    try:
        ship_item_facts(state)
    except Exception as e:  # noqa: BLE001 - the item facts never stop the shipping
        log(f"item facts: {type(e).__name__}: {e}")
    _foreverdb_send()
    try:
        check_update(state)
    except Exception as e:  # noqa: BLE001 - an update bug never stops the shipping
        log(f"auto-update: {type(e).__name__}: {e}; keeping {VERSION}")
    save_state(state)


def _migrate() -> list[str]:
    """A run's first step: what a 0.16 install still keeps under the old
    names moves (migrate.py), but the program's folder: the installer moves
    that once the new agent runs (check_update reruns it from there), and a
    run from the new folder removes what the installer couldn't."""
    old = legacy_install_dir()
    lines = migrate_legacy(skip=(old,))
    if SELF.parent == old.resolve():
        lines.append(f"running from {old}: the next update check runs the installer that moves it")
    elif SELF.parent == install_dir().resolve():
        lines += drop_legacy_install(SELF.parent)
    return lines


def main() -> int:
    a = _parser().parse_args()
    if a.migrate:
        for line in migrate_legacy(skip=(legacy_install_dir(),)):
            print(f"migrate: {line}")
        return 0
    one_shot = (a.dry_run or a.print_wow_dir or a.talents_check or a.preflight or bool(a.casc_extract)
                or a.casc_diagnose or a.install_recorder or a.prefill)
    moved = [] if one_shot else _migrate()
    set_dry(a.dry_run or a.print_wow_dir or a.talents_check or a.preflight or bool(a.casc_extract) or a.casc_diagnose)
    configure()
    for line in moved:
        log(f"migrate: {line}")
    if old_env_used():
        log(f"deprecated: {', '.join(old_env_used())} read; the next version reads only WOW_FOREVER_COACH_*")
    done = _one_shot(a)
    if done is not None:
        return done
    # --replay reads sent/ only: a PC without the game (not installed yet,
    # moved) still refills the server (recovery drill, 2026-11-22).
    if not a.replay and not (WOW / "WTF").is_dir():
        log(f"no WTF folder in {WOW}: set wow_dir in {config_path()}")
        return 0
    if a.dry_run:
        return _dry_run()

    rotate_log()
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    # The background program runs with no flag and leaves it to the run in
    # hand. --backfill, --replay and --reextract are typed by hand: they wait
    # for it, and say so and fail if it outlasts the wait (2026-12-08: a
    # --backfill typed during a logout's run ended at once, silent, exit 0).
    by_hand = a.backfill or a.replay or a.reextract
    lock = wait_lock(ARCHIVE / ".lock") if by_hand else take_lock(ARCHIVE / ".lock")
    if lock is None:
        log("another run holds the lock")
        if by_hand:
            print("A background run is still going: nothing done, try again in a few minutes.", file=sys.stderr)
            return 1
        return 0
    if a.replay:
        return replay()

    if not wait_quiet(WOW / "WTF"):
        log("the client is still writing its files; next run")
        return 0
    keep_client()
    tree = WOW / "WTF"
    _keep_version()
    if a.reextract:
        return reextract_run(tree, ship_it=not a.no_ship)
    state, failed = _extract(tree, a.backfill)
    if not a.no_ship:
        _ship_all(state)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # pythonw has no console: the log is the only place to see it
        log("failed:\n" + traceback.format_exc())
        sys.exit(1)
