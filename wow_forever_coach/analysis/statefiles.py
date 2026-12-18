"""A character's kept analysis state on disk: where its folder is, the folder lock and the
writer guard, reading, migrating and saving analysis.json, and the characters that have one.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path

from wow_forever_coach import answerdeps
from wow_forever_coach.filelock import lock_fd

STATE_FILE = "analysis.json"

SCHEMA = 1

# The goals the owner gave the first analysis, in his words (2026-11-18):
# carried over when the single-character state of 0.3.x moves to its
# character's own file. Anyone else's come from the `goals` argument.
LEGACY_GOALS = ("It's not to speed run or minimax, it's to adapt to my playstyle but nudge me a bit when I'm "
                "wandering and losing time on nothing. And guide me for gear / XP.")


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "analysis:", *a, file=sys.stderr, flush=True)


def state_dir(env: dict) -> Path | None:
    d = (env.get("ANALYSIS_STATE_DIR") or "").strip()
    return Path(d) if d else None


def _norm(char: str) -> str:
    """The name as the analysis compares it: spaces as hyphens, lower case,
    one Unicode form (an É typed two ways is the same É)."""
    return unicodedata.normalize("NFC", char.strip().replace(" ", "-")).lower()


def _legacy_key(char: str) -> str:
    """The folder name before 0.7: every other letter became `_`, so Ærin and
    Érin of one realm shared a folder."""
    return re.sub(r"[^a-z0-9-]", "_", char.strip().replace(" ", "-").lower())


def char_key(char: str) -> str:
    """A character's folder name: readable, plus a short hash of the full
    name so two names that fold to the same letters never share one."""
    n = _norm(char)
    slug = re.sub(r"_+", "_", re.sub(r"[^a-z0-9-]", "_", n))[:48]
    return f"{slug}.{hashlib.sha256(n.encode()).hexdigest()[:10]}"


_MOVE_LOCK = threading.Lock()


def _inside(state: Path, name: str) -> Path:
    """state/chars/<name>, refused if it would land anywhere else. The keys
    hold only a-z, 0-9, `-`, `_` and `.` before a hash, so it never does;
    the check says so where the path is made."""
    root = os.path.realpath(os.path.join(state, "chars"))
    p = os.path.normpath(os.path.join(root, name))
    if not p.startswith(root + os.sep):
        raise ValueError(f"not a character folder: {name!r}")
    return Path(p)


def char_dir(env: dict, char: str) -> Path | None:
    """One directory per character under the state dir. A folder from before
    0.7 moves to the new name the first time the character comes up, when
    it is this character's: its analysis names it, or the name had nothing
    to fold (2026-11-20 server review, info 5)."""
    d = state_dir(env)
    if d is None or not char:
        return None
    new, old = _inside(d, char_key(char)), _inside(d, _legacy_key(char))
    with _MOVE_LOCK:
        if not new.exists() and old.is_dir():
            named = str(_read(old / STATE_FILE).get("char") or "")
            folded = _legacy_key(char) != _norm(char)
            if (_norm(named) == _norm(char)) if named else not folded:
                with contextlib.suppress(OSError):
                    old.rename(new)
                    log(f"moved {old.name}/ to {new.name}/")
    return new


# Who writes a character's analysis files (analysis.json, drive.json): a
# server run's token while it runs (wow_forever_coach.mcp.auto), None for anyone
# else (the player's own MCP session, the nightly recheck). A server run that
# doesn't finish puts the files back only when nobody else wrote them since it
# started: the external review of 0.7.0-rc.5 found the rollback overwrote the
# player's own session on the same character. Review 2 of 0.7.0: the nightly
# recheck is a child process (start_schedule), and `wow-forever-coach analyse` can be
# run by hand, so an in-memory watcher alone never saw them. Every write now
# goes through `writing`: an flock on the folder's LOCK_FILE, shared by every
# process, and a revision in REVISION_FILE bumped under it. A run rolls back
# only when the revision is still the one its own last write left.
WRITER: contextvars.ContextVar[str | None] = contextvars.ContextVar("analysis_writer", default=None)
LOCK_FILE = ".lock"
REVISION_FILE = "revision"
_WATCH: dict[str, dict[str, Guard]] = {}  # character folder -> {run token: its guard}
_WATCH_LOCK = threading.Lock()
_FOLDER_LOCKS: dict[str, list] = {}  # character folder -> [RLock, depth, fd]


@contextlib.contextmanager
def folder_lock(folder: Path):
    """The character folder, locked against every thread and process that
    writes it. Re-entrant in one process: the flock is taken once."""
    with _WATCH_LOCK:
        held = _FOLDER_LOCKS.setdefault(str(folder), [threading.RLock(), 0, None])
    with held[0]:
        if held[1] == 0:
            folder.mkdir(parents=True, exist_ok=True)
            held[2] = os.open(folder / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
            lock_fd(held[2], True)
        held[1] += 1
        try:
            yield
        finally:
            held[1] -= 1
            if held[1] == 0:
                lock_fd(held[2], False)
                os.close(held[2])
                held[2] = None


def revision(folder: Path) -> int:
    """How many writes the folder has had (0: none since this file came)."""
    with contextlib.suppress(OSError, ValueError):
        return int((folder / REVISION_FILE).read_text(encoding="ascii").strip() or 0)
    return 0


class Guard:
    """A server run's watch on one character folder: who else wrote it
    in this process (`others`), and the revision its own last write left
    (`seen`), which any other process's write moves."""

    def __init__(self, folder: Path | None):
        self.folder, self.others, self.seen = folder, [], 0

    def other_writer(self) -> str | None:
        """Who else wrote the folder since the run started, None when nobody
        did and a rollback is safe. Call it under folder_lock."""
        if self.others:
            return self.others[0]
        if self.folder is not None and revision(self.folder) != self.seen:
            return "another process"
        return None


@contextlib.contextmanager
def writing(folder: Path):
    """Around every write to a character's analysis files: under the
    folder's lock, then one revision more, noted against every server run
    watching the folder other than the writer's own."""
    with folder_lock(folder):
        yield
        before = revision(folder)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".revision-")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(str(before + 1))
        os.replace(tmp, folder / REVISION_FILE)
        me = WRITER.get()
        with _WATCH_LOCK:
            for token, g in (_WATCH.get(str(folder)) or {}).items():
                if token != me:
                    g.others.append(me or "another session")
                    continue
                if before != g.seen:  # another process wrote between this run's own writes
                    g.others.append("another process")
                g.seen = before + 1


@contextlib.contextmanager
def guard(env: dict, char: str):
    """For a server run on one character: its writes carry its own token,
    and the Guard it yields notes every other writer of the character's
    files while it runs, in this process or another."""
    d = char_dir(env, char)
    token = uuid.uuid4().hex
    g = Guard(d)
    key = str(d) if d is not None else None
    if d is not None:
        with folder_lock(d):
            g.seen = revision(d)
            with _WATCH_LOCK:
                _WATCH.setdefault(key, {})[token] = g
    mark = WRITER.set(token)
    try:
        yield g
    finally:
        WRITER.reset(mark)
        if key is not None:
            with _WATCH_LOCK:
                _WATCH[key].pop(token, None)
                if not _WATCH[key]:
                    del _WATCH[key]


def _read(p: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        s = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(s, dict) and s.get("schema") == SCHEMA:
            return s
    return {}


def state_unreadable(env: dict, char: str) -> bool:
    """The character has a state file that can't be read as one (damaged,
    cut short, not ours to open). load_state gives {} for it, as for no
    file at all: whoever says "no analysis" from that asks here first."""
    d = char_dir(env, char)
    if d is not None:
        answerdeps.note_path(d / STATE_FILE)  # whether it is there decides the answer: an input
    if d is None or not (d / STATE_FILE).is_file():
        return False
    try:
        return not isinstance(json.loads((d / STATE_FILE).read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return True


def load_state(env: dict, char: str) -> dict:
    """The character's kept analysis ({} when none). The single file of
    0.3.x (ANALYSIS_STATE_DIR/analysis.json, one character) is read as its
    character's until the next save moves it."""
    d = char_dir(env, char)
    if d is None:
        return {}
    s = _read(d / STATE_FILE)
    if s:
        migrate(s)
        return s
    legacy = _read(state_dir(env) / STATE_FILE)
    if legacy and str(legacy.get("char") or "").lower() == char.replace(" ", "-").lower():
        legacy.setdefault("goals", LEGACY_GOALS)
        migrate(legacy)
        return legacy
    return {}


def migrate(state: dict, now: str | None = None) -> int:
    """Every kept finding judged again on read by today's rules, one at a
    time: a finding today's rules refuse is marked, never dropped and never
    an exception, so the character's other findings and every answer built
    on them still read (0.11.1: one kept finding with `{:pct}` and no
    declared unit raised from here and took that character's overview, dungeons and
    plan answers down with it). Returns how many are marked; the next save
    keeps the migration.

    Two rules, each a mark to revalidate with its reason first:

    - Findings kept before the prose contract (verify.CONTRACT: every
      measured number a placeholder, every other one declared) keep their
      text; one that types a number its query doesn't fill and nothing
      declares is marked (`unbound_numbers`) until an analysis proposes it
      again, and its nudges and patterns are held meanwhile (standing).
      Before that, a typed number equal to exactly one value of its own
      kept result becomes that value's placeholder (verify.bind_results: the
      text reads the same today, and the recheck renders it again); the
      prose as typed stays in `migrated_templates`.
    - Any finding whose text today's renderer refuses on the row it was
      kept with (verify.kept_why: a percent on a column with no declared
      unit, or any other render error) is marked (`unrendered`). It still
      goes to the nightly recheck, which renders it on today's data and, as
      the docs say, fades it while the renderer refuses it.

    A flag a rule no longer raises is lifted.

    And the reasons of every finding to revalidate are said again against
    the definitions the server has now (_why_now): the recheck that marked
    it wrote them against that night's, and an upgrade since moves the
    prepared data's version without a recheck."""
    from . import manifest, verify

    now = now or datetime.now(UTC).isoformat(timespec="seconds")
    marked = 0
    builds = state.get("manifests") or {}
    runs = state.get("runs") or []
    serving = manifest.serving(builds.get((runs[-1] if runs else {}).get("manifest") or ""))
    for key, f in (state.get("findings") or {}).items():
        if not isinstance(f, dict):
            continue
        try:
            bad = _migrate_numbers(f)
            why = verify.kept_why(f)
        except Exception as e:  # noqa: BLE001  one finding's bug stays that finding's
            log(f"kept finding {key}: {type(e).__name__}: {e}")
            bad, why = f.get("unbound_numbers") or [], f"{verify.UNRENDERED_WHY}: {type(e).__name__}"
        if bad:
            f["unbound_numbers"] = bad
        elif f.pop("unbound_numbers", None) is not None:
            _lift(f, verify.UNBOUND_WHY)
        if why:
            f["unrendered"] = why
        elif f.pop("unrendered", None) is not None:
            _lift(f, verify.UNRENDERED_WHY)
        other = _why_now(key, f, builds, serving)
        if bad or why:
            _mark_unbound(f, now, other)
            marked += 1
        elif other is not None:
            f["revalidate"]["why"] = other or [HOLDS_AGAIN]
    return marked


# A finding marked to revalidate whose definitions are the server's again
# (a rollback): still not rechecked, and the next recheck runs it.
HOLDS_AGAIN = "judged under the definitions the server has again: the next recheck runs it"


def awaits_analysis(f: dict) -> bool:
    """Whether a kept finding waits for an analysis to judge it again: marked
    `revalidate` for a reason that stands. One whose definitions are the
    server's again (HOLDS_AGAIN) is the recheck's: no run is handed it and
    none retires it."""
    mark = f.get("revalidate")
    return bool(mark) and mark.get("why") != [HOLDS_AGAIN]


def _why_now(key: str, f: dict, builds: dict, serving: dict | None) -> list[str] | None:
    """Why a finding marked to revalidate is, against what the server serves
    now (manifest.serving) instead of the build of the recheck that marked
    it. None: nothing to say again (not marked, no build it was judged
    under on record, no last build), the reasons it has stand."""
    from . import manifest

    judged = builds.get(f.get("manifest") or "")
    if serving is None or not judged or not f.get("revalidate"):
        return None
    try:
        return manifest.changed(judged, serving, f)
    except Exception as e:  # noqa: BLE001  one finding's bug stays that finding's
        log(f"kept finding {key}: {type(e).__name__}: {e}")
        return None


def _migrate_numbers(f: dict) -> list[str]:
    """The numbers a finding kept before the prose contract types that can't
    stand after binding what it can to its kept result ([] for one under
    the contract)."""
    from . import verify

    if f.get("contract") == verify.CONTRACT:
        return []
    bad = verify.unbound(f)
    if bad:
        tpls, bound = verify.bind_results(f, bad)
        if bound:
            f.setdefault("migrated_templates", verify.templates(f))
            verify.set_templates(f, tpls)
            f["bound_on_migration"] = [*(f.get("bound_on_migration") or []), *bound]
            bad = verify.unbound(f)
    return bad


def _lift(f: dict, prefix: str) -> None:
    """Drops the revalidate reasons a lifted flag gave."""
    why = [w for w in (f.get("revalidate") or {}).get("why") or [] if not str(w).startswith(prefix)]
    if why:
        f["revalidate"]["why"] = why
    else:
        f.pop("revalidate", None)


def _mark_unbound(f: dict, now: str, other: list[str] | None = None) -> None:
    """Marks a finding migrate refuses to revalidate, with its reasons first
    (unbound numbers, then a text today's renderer refuses), then `other`
    (today's definition changes; None keeps the reasons it already had)."""
    from . import verify

    mine = (verify.UNBOUND_WHY, verify.UNRENDERED_WHY)
    first = []
    if f.get("unbound_numbers"):
        first.append(f"{verify.UNBOUND_WHY} ({', '.join(f['unbound_numbers'])})")
    if f.get("unrendered"):
        first.append(f"{verify.UNRENDERED_WHY} ({f['unrendered']})")
    old = (f.get("revalidate") or {}).get("why") or []
    rest = [w for w in old if not str(w).startswith(mine)] if other is None else other
    f["revalidate"] = {"since": (f.get("revalidate") or {}).get("since") or now, "why": [*first, *rest]}


def save_state(env: dict, char: str, state: dict) -> None:
    d = char_dir(env, char)
    if d is None:
        return
    with writing(d):
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".analysis-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, d / STATE_FILE)
        old = state_dir(env) / STATE_FILE
        if old.exists() and str(_read(old).get("char") or "").lower() == char.replace(" ", "-").lower():
            old.unlink(missing_ok=True)


def characters(env: dict) -> list[str]:
    """Every character with a kept analysis (their own names, from the files)."""
    d = state_dir(env)
    if d is None:
        return []
    out = {str(_read(p).get("char") or "") for p in (d / "chars").glob(f"*/{STATE_FILE}")}
    out.add(str(_read(d / STATE_FILE).get("char") or ""))
    return sorted(c for c in out if c)
