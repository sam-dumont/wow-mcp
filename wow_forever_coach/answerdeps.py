"""What each prepared answer read, recorded while it is worked out (sam-dumont/wow-mcp#689).

A plan written used to make every answer of the character wait for a
rebuild of all of them (prebuilt.CHOICE: the overview, the dungeons, every
stored MCP read...), and an upload all of the person's answers. Now each
answer carries the inputs it read, as {token: digest at the read}, and only
the answers whose inputs moved are built again. Nothing here is a list to
keep in step with the code: the reads are caught where they happen.

- A file under a person's state folder (ROOTS: ANALYSIS_STATE_DIR, else
  WOW_STATE_DIR): any open for reading, through an audit hook
  (sys.addaudithook's "open"), even one that fails because the file isn't
  there yet. Token "file:<path>", digest its size and time.
- The kept plans (plans.json, wow_forever_coach.plan.store.load): per character, as
  the store's dict is read ("plan:<path>|<char>", "|*" for a read of all),
  digest the plans' own hash: a plan for one character never makes another
  character's answers stale (sam-dumont/wow-mcp#652).
- Events (wow_forever_coach.eventcache): per character, and per feed and kind when a
  query names them ("ev:<store>|<char>[|<feed>[|<kind>]]"); "ev:<store>|*"
  for a read the cache can't scope (the character list). The upload side
  is wow_forever_coach.eventstore.touched_after.
- Battle.net's data in vm-wow (wow_forever_coach.stores.Store._instant): each
  instant query ("vm:<base>|<query>", digest its rows' labels and values,
  never their evaluation time), and any range read ("vmr:<base>", the
  talent history's three weeks): asked again only when the data mark's
  Battle.net fingerprint moves (prebuilt.Prebuilt._vm_moved), so a gear
  refresh makes stale the answers that read the gear, not the prices.
- The clock: the next instant a moving window drops a row the answer
  counted ("until:", wow_forever_coach.timebounds.window_edge): the answer alone is
  out of date then, not the whole set.

Caches that hand one answer's work to another (eventcache.computed and
replay, the MCP's _cached, the build's own answers) record what they read
with the value and replay it on a hit, so the second reader declares it too.
tests/test_answer_deps.py rewrites each input and checks that every answer
whose output moved had declared it.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import sys
import threading

from wow_forever_coach import eventstore

# The state folders whose files are an answer's inputs (prebuilt.Prebuilt
# adds its person's): each with a trailing separator.
ROOTS: set[str] = set()
_ROOTS_T: tuple[str, ...] = ()
_ROOTS_LOCK = threading.Lock()

_REC: contextvars.ContextVar[dict | None] = contextvars.ContextVar("answerdeps", default=None)
# Inside the plan store's own read (plan.store.load): plans.json is recorded
# per character from its dict, not as one file.
_QUIET: contextvars.ContextVar[bool] = contextvars.ContextVar("answerdeps_quiet", default=False)


def add_root(folder: str) -> None:
    global _ROOTS_T
    if not folder:
        return
    # As given and resolved: a reader may open it by either spelling.
    roots = {os.path.join(os.path.abspath(folder), ""), os.path.join(os.path.realpath(folder), "")}
    with _ROOTS_LOCK:
        if not roots <= ROOTS:
            ROOTS.update(roots)
            _ROOTS_T = tuple(ROOTS)
    _install()


@contextlib.contextmanager
def capturing():
    """{token: digest} of what the code inside read; merged into the
    recording around it on the way out (an answer that asked another holds
    its inputs too)."""
    got: dict[str, str] = {}
    tok = _REC.set(got)
    try:
        yield got
    finally:
        _REC.reset(tok)
        outer = _REC.get()
        if outer is not None:
            _merge(outer, got)


@contextlib.contextmanager
def apart():
    """What the code inside reads is not the answer's input: recorded, so a
    cache inside keeps its own (capturing), then dropped. The caller notes
    what the answer does depend on."""
    tok = _REC.set({})
    try:
        yield
    finally:
        _REC.reset(tok)


def note(token: str, digest: str = "") -> None:
    got = _REC.get()
    if got is not None and not _QUIET.get():
        got.setdefault(token, digest)


def replay(got: dict | None) -> None:
    """Record again what a cached value read (`capturing`)."""
    rec = _REC.get()
    if rec is not None and got:
        _merge(rec, got)


def _merge(into: dict, got: dict) -> None:
    """`got`'s tokens into `into`: the first digest read wins, the clock's
    earliest edge."""
    for k, v in got.items():
        if k == "until:" and k in into:
            if float(v) < float(into[k]):
                into[k] = v
        else:
            into.setdefault(k, v)


def active() -> bool:
    return _REC.get() is not None


@contextlib.contextmanager
def quiet():
    tok = _QUIET.set(True)
    try:
        yield
    finally:
        _QUIET.reset(tok)


# ---------------------------------------------------------------- files

def file_digest(path: str) -> str:
    try:
        st = os.stat(path)
    except OSError:
        return "-"
    return f"{st.st_size}:{st.st_mtime_ns}"


def _reading(mode, flags) -> bool:
    if isinstance(mode, str):
        return not any(c in mode for c in "wax")
    if isinstance(flags, int):
        return flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND) == 0
    return True


def dir_digest(path: str) -> str:
    """A folder's entries by name, its temp files (a leading dot) left out:
    a reader that lists it reads which files are there."""
    try:
        names = sorted(n for n in os.listdir(path) if not n.startswith("."))
    except OSError:
        return "-"
    return hashlib.sha256("\n".join(names).encode()).hexdigest()[:16]


def _under(path) -> str | None:
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if isinstance(path, os.PathLike):
        path = os.fspath(path)
    if not isinstance(path, str) or not _ROOTS_T:
        return None
    if not os.path.isabs(path):
        path = os.path.abspath(path)
    return path if path.startswith(_ROOTS_T) or os.path.join(path, "") in _ROOTS_T else None


def note_path(path) -> None:
    """A read the open hook can't see (an exists() or is_file() check that
    decides what an answer says): recorded like an open."""
    got = _REC.get()
    p = _under(path) if got is not None and not _QUIET.get() else None
    if p is not None:
        got.setdefault("file:" + p, file_digest(p))


def _hook(event: str, args: tuple) -> None:
    if event not in ("open", "os.scandir", "os.listdir"):
        return
    got = _REC.get()
    if got is None or not _ROOTS_T or _QUIET.get():
        return
    path = _under(args[0] if args else None)
    if path is None:
        return
    if event != "open":
        key = "dir:" + path
        if key not in got:
            # dir_digest lists the folder itself: that listing raises this
            # same event, and without quiet() each one listed it again until
            # RecursionError (0.16.0 on the lab: every 3D answer of a person
            # whose 3D files sit in their state folder).
            tok = _QUIET.set(True)
            try:
                got[key] = dir_digest(path)
            finally:
                _QUIET.reset(tok)
        return
    if not _reading(args[1] if len(args) > 1 else None, args[2] if len(args) > 2 else None):
        return
    key = "file:" + path
    if key not in got:
        got[key] = file_digest(path)


_INSTALLED = False


def _install() -> None:
    global _INSTALLED
    if not _INSTALLED:
        _INSTALLED = True
        sys.addaudithook(_hook)


# ---------------------------------------------------------------- plans

def plans_hash(kept) -> str:
    """One character's kept plans, as prebuilt reads them back."""
    if kept is None:
        return ""
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:16]


class Plans(dict):
    """plans.json's {character: plans}, recording each character it is read
    for ("plan:<path>|<char>"), "*" for a read of every character."""

    __slots__ = ("_path",)

    def __init__(self, path: str, data: dict):
        super().__init__(data)
        self._path = path

    def _one(self, char) -> None:
        if _REC.get() is not None:
            note(f"plan:{self._path}|{char}", plans_hash(dict.get(self, char)))

    def _all(self) -> None:
        if _REC.get() is not None:
            # dict(self) would call self.keys() back (a subclass that
            # overrides __iter__ takes the slow path), and so on until
            # RecursionError: the items as stored, read past the overrides.
            note(f"plan:{self._path}|*", plans_hash(dict(dict.items(self))))

    def __getitem__(self, k):
        self._one(k)
        return dict.__getitem__(self, k)

    def get(self, k, default=None):
        self._one(k)
        return dict.get(self, k, default)

    def __contains__(self, k):
        self._one(k)
        return dict.__contains__(self, k)

    def setdefault(self, k, default=None):
        self._one(k)
        return dict.setdefault(self, k, default)

    def pop(self, k, *default):
        self._one(k)
        return dict.pop(self, k, *default)

    def __iter__(self):
        self._all()
        return dict.__iter__(self)

    def __len__(self):
        self._all()
        return dict.__len__(self)

    def __bool__(self):
        # Always true: the store's readers write `(s.get("plans") or {}).get(char)`,
        # and an empty one taken for {} there would read the character's plans
        # unrecorded (no plan yet: the first plan then made nothing stale).
        return True

    def keys(self):
        self._all()
        return dict.keys(self)

    def values(self):
        self._all()
        return dict.values(self)

    def items(self):
        self._all()
        return dict.items(self)

    def copy(self):
        self._all()
        return dict(dict.items(self))

    def __reduce__(self):  # pickled or deep-copied: a plain dict, read whole
        self._all()
        return dict, (dict(dict.items(self)),)


_PLANS_NOW: dict[str, tuple[str, dict]] = {}


def plans_now(path: str) -> dict[str, str]:
    """{character: plans_hash, "*": the whole file's} of plans.json now,
    read again only when its size or time moved."""
    sig = file_digest(path)
    got = _PLANS_NOW.get(path)
    if got is not None and got[0] == sig:
        return got[1]
    out = _plans_read(path)
    _PLANS_NOW[path] = (sig, out)
    return out


def _plans_read(path: str) -> dict[str, str]:
    try:
        with quiet():
            doc = json.loads(open(path, encoding="utf-8").read())  # noqa: SIM115 - read once, closed by GC
        plans = doc.get("plans") if isinstance(doc, dict) else None
    except (OSError, ValueError):
        plans = None
    plans = plans if isinstance(plans, dict) else {}
    out = {k: plans_hash(v) for k, v in plans.items()}
    out["*"] = plans_hash(plans)
    return out


# ---------------------------------------------------------------- events

def events_token(location: str, tenant: int, *parts: str) -> str:
    return f"ev:{location.rstrip('/')}#{int(tenant)}|" + "|".join(parts)


def note_events(location: str, tenant: int, *parts: str) -> None:
    """A read of the store's rows (`parts`: a character, its feed, its kind,
    or "*"), stamped with the store's write generation before the read:
    a write after it makes the answer stale (eventstore.touched_after)."""
    if _REC.get() is None or _QUIET.get():
        return
    note(events_token(location, tenant, *parts), str(eventstore.generation(location, tenant)))


# ---------------------------------------------------------------- values

def value_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()[:16]


def value_mark(store) -> tuple[str, int, int]:
    """(location, tenant, write generation) of `store`'s events, taken
    before a read whose value an answer notes (note_value)."""
    loc = getattr(store, "vl_url", None)
    loc = loc.rstrip("/") if isinstance(loc, str) else ""
    tenant = int(getattr(store, "account_id", 0) or 0)
    return loc, tenant, eventstore.generation(loc, tenant) if loc else 0


def note_value(name: str, arg: str, value, mark: tuple[str, int, int]) -> None:
    """An answer read `value`, the part it uses of an account-wide read (its
    own character's aliases, its row of the missing list's snapshot, the
    other characters' names): it is out of date when a write since `mark`
    (value_mark, taken before the read) changed that part, not on every
    upload (prebuilt.Prebuilt.confirm_values asks the App, ui.App.value_now).
    The read itself is made apart (apart): its rows are every character's
    (sam-dumont/wow-mcp#752)."""
    if _REC.get() is None or _QUIET.get():
        return
    loc, tenant, gen = mark
    note(f"val:{name}|{arg}|{loc}#{tenant}", f"{int(gen)}:{value_digest(value)}")


def parse_value(token: str, digest: str) -> tuple[str, str, str, int, int, str]:
    """(name, arg, location, tenant, the generation it was read at, the
    value's digest)."""
    name, _, rest = token[4:].partition("|")
    arg, _, where = rest.rpartition("|")
    loc, _, tenant = where.rpartition("#")
    gen, _, dig = (digest or "").partition(":")
    return name, arg, loc, int(tenant or 0), int(gen or 0), dig


def current(token: str) -> str:
    """A state-file token's digest now ("" for an events token: a cache
    keeps the write generation for those)."""
    if token.startswith("file:"):
        return file_digest(token[5:])
    if token.startswith("dir:"):
        return dir_digest(token[4:])
    if token.startswith("plan:"):
        path, _, char = token[5:].rpartition("|")
        return plans_now(path).get(char, "")
    return ""


# Tokens no state file stands behind: the events' write generations, the
# account-wide values, vm-wow's reads and the clock, each checked its own way.
NOT_FILES = ("ev:", "val:", "vm:", "vmr:", "until:")


def holds(deps: dict | None) -> bool:
    """Every state-file input `deps` recorded is as it was read: a cached
    value made before a plan, a gear choice or a kept analysis is worked
    out again, not handed to the answer that reads it after (sam-dumont/wow-mcp#689)."""
    return not deps or all(current(t) == d for t, d in deps.items() if not t.startswith(NOT_FILES))


# ---------------------------------------------------------------- vm-wow and the clock

def vm_digest(rows) -> str:
    """An instant query's rows as their labels and values: the evaluation
    time each value carries moves with every read and says nothing."""
    out = sorted(json.dumps([sorted((r.get("metric") or {}).items()), (r.get("value") or [None, None])[1]],
                            default=str) for r in rows or () if isinstance(r, dict))
    return hashlib.sha256("\n".join(out).encode()).hexdigest()[:16]


def note_vm(base: str, query: str, rows) -> None:
    """An instant read of vm-wow (wow_forever_coach.stores.Store._instant)."""
    if _REC.get() is not None and not _QUIET.get() and base:
        note(f"vm:{base}|{query}", vm_digest(rows))


def note_vm_range(base: str) -> None:
    """A range read of vm-wow: stale whenever Battle.net's data moves."""
    if _REC.get() is not None and not _QUIET.get() and base:
        note(f"vmr:{base}", "")


def note_until(t: float) -> None:
    """The answer counts a row that leaves its window at `t` (Unix seconds)."""
    got = _REC.get()
    if got is not None and t != float("inf"):
        key = "until:"
        if key not in got or float(got[key]) > t:
            got[key] = repr(float(t))


def parse_events(token: str) -> tuple[str, int, tuple[str, ...]]:
    head, _, rest = token[3:].partition("|")
    loc, _, tenant = head.rpartition("#")
    return loc, int(tenant or 0), tuple(rest.split("|"))
