from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

from . import common
from .common import (
    ADDONS_FILE,
    ARCHIVED_SOURCES,
    CAPTURE_FILE,
    NO_WINDOW,
    QUIET_MAX_WAIT_S,
    QUIET_S,
    accounts,
    flush_fd,
    fsync_dir,
    log,
)
from .events import APPROX, Held, Out, iso
from .extract import extract_tree
from .foreverdb import PVP_SOURCES
from .roster import char_folders
from .ship import sent_lines
from .state import CLIENT_KEEP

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
        r = subprocess.run(["git", "-C", str(common.REPO), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, **NO_WINDOW)
    except subprocess.TimeoutExpired:  # (git_import, the only caller: a git that hangs never holds a run)
        raise RuntimeError(f"git {args[0]} in {common.REPO}: no answer in {timeout:.0f} s") from None
    if check and r.returncode:  # git's own words in the log, not just "exit status 128"
        raise RuntimeError(f"git {args[0]} in {common.REPO}: {r.stderr.strip() or r.returncode}")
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
    base = common.WOW / "Interface" / "AddOns"
    for d in sorted(base.iterdir() if base.is_dir() else []):
        meta = addon_meta(d)
        if meta is None:
            continue
        title = re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", meta.get("Title", d.name))
        rows.append(f"{d.name}\t{meta.get('Version', '')}\t{meta.get('Interface', '')}\t{title}")
    return "addon\tversion\tinterface\ttitle\n" + "\n".join(rows) + "\n"


def archive_on() -> bool:
    """The file versions (step 1): on unless the config says `wtf_archive = false`."""
    v = common.CONFIG.get("wtf_archive", True)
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
    return common.ARCHIVE / STORE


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
    src = common.WOW / "WTF"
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
    if common.ARCHIVE_ERROR:
        return {"versions_off": common.ARCHIVE_ERROR}
    return {"versions": len(version_files())}


def versions_note() -> str:
    rep = versions_report()
    return (f"; file versions kept: {rep['versions']}" if "versions" in rep
            else f"; file versions NOT kept: {rep['versions_off']}")


def _show(c: str, path: str, timeout: float | None = None) -> bytes | None:
    try:
        r = subprocess.run(["git", "-C", str(common.REPO), "show", f"{c}:{path}"], capture_output=True, timeout=timeout,
                           **NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"git show in {common.REPO}: no answer in {timeout:.0f} s") from None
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
    return common.REPO.joinpath(".git").is_dir() and not git_mark().get("done")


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
                raise RuntimeError(f"git show in {common.REPO}: {Path(path).name} of commit {c[:12]} not read")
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
        said += (f", all of them: git is not used again, and everything in {common.REPO} can be deleted "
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
    for f in sorted(common.SENT.glob("*.gz")) if common.SENT.is_dir() else []:
        lines += sent_lines(f)[0]
    for f in sorted(common.SPOOL.glob("*.ndjson")) if common.SPOOL.is_dir() else []:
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
