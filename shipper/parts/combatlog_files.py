from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path

from . import common
from .combatlog import (
    CL_BLOCK,
    CL_LINE,
    FIGHT_IDLE_S,
    FIGHT_READER,
    PLAYER_READER,
    cl_blocks,
    cl_companion,
    cl_companion_tail,
    cl_open,
    cl_owner,
    cl_player,
    cl_sightings,
    cl_time,
    emit_companions,
)
from .common import append_durable, flush_fd, log
from .events import Held, Out, iso
from .fights import fight_close, fight_line, fight_send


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
    dst = common.ARCHIVE / CL_KEEP / (path.name + ".gz")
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
    for path in sorted((common.ARCHIVE / CL_KEEP).glob("*.gz")):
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
        path = common.ARCHIVE / CL_KEEP / (name + ".gz")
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
    kept = common.ARCHIVE / CL_KEEP / (name + ".gz")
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
    logs = sorted((common.WOW / "Logs").glob("WoWCombatLog*.txt"))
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
