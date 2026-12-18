from __future__ import annotations

import contextlib
import gzip
import os
import re
import sys
import tempfile
import tomllib
import urllib.request
from datetime import datetime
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
