"""1.0.0 renamed wow-stats to wow-forever-coach: the move of a 0.16 install's
folders, logs and environment to the new names."""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

from .common import HOME, NEW_NAME, OLD_NAME, SANDBOX, WINDOWS, in_temp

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
