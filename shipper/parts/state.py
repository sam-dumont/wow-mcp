from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

from . import common
from .common import WINDOWS, flush_fd, fsync_dir, log
from .recorder import CLIENT, add_chunk, client_chunks, client_dir, merge_chunks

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
    prev = common.STATE.with_name("state.json.prev")
    try:
        return _read_state(common.STATE)
    except FileNotFoundError:
        pass  # a first run, or a crash between save_state's two renames
    except (OSError, ValueError) as e:
        log(f"state.json unreadable ({type(e).__name__}): kept as state.json.corrupt, going on from the one before")
        with contextlib.suppress(OSError):
            os.replace(common.STATE, common.STATE.with_name("state.json.corrupt"))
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
    tmp = common.STATE.with_name(".state.json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, indent=1, sort_keys=True))
        fh.flush()
        flush_fd(fh.fileno())
    if common.STATE.exists():
        os.replace(common.STATE, common.STATE.with_name("state.json.prev"))
    os.replace(tmp, common.STATE)
    fsync_dir(common.STATE.parent)  # both renames: either order of losing them falls back to a whole state


def rotate_log() -> None:
    try:
        if common.LOG.stat().st_size > 5 * 1024 * 1024:
            os.replace(common.LOG, common.LOG.with_suffix(".log.1"))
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
    return common.REPO / CLIENT_KEEP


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
