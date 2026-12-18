"""An exclusive lock on an open file, across processes: flock, or its
Windows twin. The users file (wow_forever_coach.tenancy), a character's analysis
folder (wow_forever_coach.analysis.statefiles.folder_lock) and the knowledge base build (wow_forever_coach/kb)
lock with it."""

from __future__ import annotations

import os


def lock_fd(fd: int, on: bool) -> None:
    """flock, or its Windows twin: the app also runs outside Docker, and
    the Windows CI job runs it on Windows (tests/test_windows_e2e.py)."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        if not on:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            return
        while True:  # LK_LOCK gives up after 10 tries, a second apart
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                return
            except OSError:
                continue
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_EX if on else fcntl.LOCK_UN)
