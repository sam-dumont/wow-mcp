from __future__ import annotations

import base64
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from . import common
from .common import POST_MAX_BYTES, _NoRedirect, append_durable, config_path, flush_fd, fsync_dir, log
from .events import iso

# ---------------------------------------------------------------------------
# Ship
# ---------------------------------------------------------------------------

def ship_settings() -> tuple[str, dict] | None:
    """The receiver's URL and headers from [ship], None when not set up."""
    sh = common.CONFIG.get("ship") or {}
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
    days = (common.CONFIG.get("ship") or {}).get("retention_days")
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
    files = sorted(common.SPOOL.glob("*.ndjson")) if common.SPOOL.is_dir() else []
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
    common.SENT.mkdir(parents=True, exist_ok=True)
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
            common.REJECTED.mkdir(parents=True, exist_ok=True)
            append_durable(common.REJECTED / f.name, b"".join(bad))
            log(f"ship: {f.name}: {len(bad)} invalid lines moved to {common.REJECTED}")
        if old:  # VictoriaLogs would answer 2xx and drop them: keep them here instead
            common.TOO_OLD.mkdir(parents=True, exist_ok=True)
            append_durable(common.TOO_OLD / f.name, b"".join(old))
            log(f"ship: {f.name}: {len(old)} events older than the receiver's retention "
                f"({common.CONFIG['ship']['retention_days']} days) kept in {common.TOO_OLD}, not sent")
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
            append_durable(common.SENT / (f.name + ".gz"), b"".join(part), gz=True)  # one gzip member per POST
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
    files = sorted(common.SENT.glob("*.gz")) if common.SENT.is_dir() else []
    if not files:
        log(f"replay: nothing in {common.SENT}")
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
    log(f"replay: {total} events from {len(files)} files in {common.SENT} sent again")
    if damaged:
        log(f"replay: incomplete: {len(damaged)} damaged files in {common.SENT} ({sum(damaged.values())} bytes unreadable: "
            f"{', '.join(damaged)}). --reextract can bring back what the WTF archive holds")
        return 1
    return 0
