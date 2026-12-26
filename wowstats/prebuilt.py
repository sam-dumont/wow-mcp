"""The page's answers, built once per new data and served as they are.

Since 2026-12-14 (owner: "the public dashboard is static by design...
every other answer is computed on its first request after a change, then
cached until its own data changes"), only the public view's set is built
whole on every change. The full view's set, the private tabs and the MCP's
stored reads, is lazy (Prebuilt.lazy): the builder's check drops the
answers what moved makes stale (each by what it read, wowstats.answerdeps)
and works nothing out; the first request for one has the builder work it
out (Prebuilt.work_out, once however many ask) and it is kept until what it
read moves. The request waits for it (LAZY_WAIT_S, under the proxy's
timeout); one that takes longer is answered 202 "working", and the page
keeps its loading state and asks again. What follows describes the whole build, which the
public view and a lazy set's parity check still run.

A plain open of the page asks for a dozen answers (the character, its
gear, overview, dungeons, loot, people, plan, the market...). Each used to
be worked out when asked, from the stores, and kept CACHE_TTL seconds, so
nearly every open waited on VictoriaLogs ("Reading the logs"). Now one
background thread per process builds every answer a plain open asks for
(ui.App.page_answers: the routes' own methods, so nothing is shaped twice)
when the data changed, and the routes serve that set until the next one is
complete. Opening the page never waits on a store once the first build is
in; before it (the process just started), answers are worked out as before.

An upload this process takes (/ingest) moves the events' write generation
(wowstats.eventstore) and wakes the builder. Until the next set is in, the
page is served the set in hand, each answer marked `refreshing` with when it
was built (Prebuilt.kept_while_rebuilding; 2026-12-08: an upload or a saved
choice never puts the page on a 503 placeholder; only no set at all does). A build overtaken by another upload still
goes in, and the next starts at once.

"Changed" is what the publisher checks too: the newest event's time, plus
here the number of events (a late upload of an old session moves no
newest time), and the Battle.net fingerprint in vm-wow. One small stats
query and one vm-wow read per check, every CHECK_S, per person. The
token and the ruleset status come from VictoriaMetrics on their own clock:
those answers alone are rebuilt every MARKET_S. Everything is rebuilt at
least every MAX_AGE_S (Battle.net data in an answer stays far inside the
API terms' 30 days).

Per person: with several people (wowstats.tenancy) each App holds its own
set, built from its own stores, and the routes answer it only after their
usual login checks; never on the share port.

On disk (2026-11-30): the set is kept in the person's state folder
(ANALYSIS_STATE_DIR, else WOW_STATE_DIR: answers-<view>-<account>.sqlite,
0600, wowstats.answertable; a JSON file up to 0.16.12, moved in once), so a
restart serves it at once instead of working every answer out again (119 s
on the owner's data). Each answer goes in as the build makes it, and the
build's end swaps the build's rows in as the set in one transaction: a
reader in another process (Mirror) serves from that file exactly what this
one serves from memory. It is read back only by a released build (released: a source checkout
keeps its number across code changes), from the same release and
prepared-data version, view, stores and account, and only while younger than
MAX_AGE_S: Battle.net's part stays far inside the store's 23 days. It goes
with the person's state folder (tenancy.delete_tenant). Read back, it is
served like a set of this process' own; the builder's first check rebuilds
only when the data or the state folder's inputs (inputs_now) moved since it
was built: built_at is kept, so the daily rebuild comes when it would have.

The clock (2026-12-01): an answer kept is served as worked out at the
request's time. What one stored timestamp says against now (rested XP, an
auction's days ago, a scan past its window, the days to an event) is
applied on top per request (on_top, one function per answer, no store read).
What a moving window counts (the gold per level, the price list's days, a
listing leaving the sale) is built again at `until`, the next instant one
drops a row (wowstats.timebounds.window_edge), and served as built until
that build is in.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import math
import os
import secrets
import sqlite3
import sys
import threading
import time
import weakref
from collections.abc import Mapping
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from pathlib import Path

from wowstats import (
    __version__,
    ahshared,
    ahsource,
    answerdeps,
    answertable,
    bus,
    crafting,
    eventstore,
    missing,
    pricehistory,
    priority,
    timebounds,
)
from wowstats import bus as busmod
from wowstats.analysis import budget
from wowstats.answertable import BUILD, SET, VARIANT
from wowstats.plan.facts import rested_after
from wowstats.stores import SourceError, iso, public_error

CHECK_S = 60  # the builder's pass; no source written (wow-mcp 0.6.0, 3c66c106)
MARKET_S = 300
MAX_AGE_S = 86400
# A request that asks for an answer the lazy set doesn't hold (Prebuilt.lazy)
# waits this long for it, joining the one computation of it (_flight), and
# is answered 200 when it is in. The bound is the reverse proxy's: nginx's
# proxy_read_timeout (60 s by default; deploy/compose/nginx sets none) is the
# shortest of the proxies the repo ships (Caddy has none, Traefik's
# entrypoint write timeout is longer). An answer past it is "working" (202,
# ui.py): the page keeps its loading state and asks again, the work goes on.
# An MCP call waits for it whole. Was 15 s until 21 Dec 2026: a cold
# character answer took 18 s, so every first open met a 503.
# The full view's set is lazy (Prebuilt.lazy). Off in the tests of the
# whole build's mechanics (tests/conftest.py: those not marked `lazy`).
LAZY = True
LAZY_WAIT_S = 50.0
# What a request may ask to be worked out (Prebuilt.work_out): the App
# methods the page and the MCP read their answers through, nothing else.
LAZY_CALLS = frozenset({"chars", "api_chars", "char", "api_char", "api_journal", "journal", "news", "gear",
                        "standing_advice", "timeline", "snapshot", "talents", "fights", "overview", "loot",
                        "dungeons", "meta", "people", "plan", "market", "prices", "facts", "mcp_roster", "mcp_answer"})

# Wakes the builder early: a plan was made, the next build shouldn't wait.
WAKE = threading.Event()
# New events came in through /ingest: the builder checks INGEST_WAKE_S after
# the last upload of a burst (VictoriaLogs makes rows searchable within a
# second or so). Without it /start turned green with the character while "My
# page" still said "No character yet" until the next CHECK_S pass.
INGEST_WAKE_S = 3.0
_soon: threading.Timer | None = None
# Called with the App after each full rebuild (new data, a change, the daily
# one): the server's own analysis checks the person's played-time timer
# there (wowstats.mcp.auto, registered by ui.main). A hook must return
# at once: the run itself goes to its own thread. The memory report
# (wowstats.memreport, registered by ui.main) runs here, in the build thread
# after the set is in: a bounded sample of the process' caches.
ON_BUILD: list = []
_soon_lock = threading.Lock()
_WHO_KEY = secrets.token_bytes(16)  # Prebuilt.who's key: this process only


def soon(delay: float | None = None) -> None:
    """Wake the builder `delay` seconds after the last call (a shipper sends
    its events in several uploads: one check after the burst, not one per
    upload)."""
    global _soon
    with _soon_lock:
        if _soon is not None:
            _soon.cancel()
        _soon = threading.Timer(INGEST_WAKE_S if delay is None else delay, WAKE.set)
        _soon.daemon = True
        _soon.start()


def forward_wakes(bus, stop: threading.Event | None = None) -> threading.Thread:
    """In a process that serves the page but builds nothing (the builders
    run in their own, wowstats.bus): every WAKE here (a burst of uploads
    ended, a plan or a gear choice saved, a stale answer read) wakes them."""
    halt = stop or threading.Event()

    def run():
        while not halt.is_set():
            if not WAKE.wait(1.0):
                continue
            WAKE.clear()
            try:
                bus.wake()
            except Exception as e:  # noqa: BLE001 - the builders' own pass (CHECK_S) still comes
                log(f"wake not passed on: {e!r}")

    t = threading.Thread(target=run, name="prebuilt-wake-out", daemon=True)
    t.start()
    return t


def watch_wakes(bus, every: float | None = None, stop: threading.Event | None = None) -> threading.Thread:
    """In a builder's process: another process' wake (forward_wakes) sets
    WAKE here, within `every` seconds (bus.WATCH_S)."""
    every = busmod.WATCH_S if every is None else every
    halt = stop or threading.Event()

    def run():
        last = bus.last_wake()
        while not halt.wait(every):
            try:
                now = bus.last_wake()
            except Exception as e:  # noqa: BLE001 - looked at again next time
                log(f"wakes unreadable: {e!r}")
                continue
            if now != last:
                last = now
                WAKE.set()

    t = threading.Thread(target=run, name="prebuilt-wake-in", daemon=True)
    t.start()
    return t


def released() -> bool:
    """Running a released build, not a source checkout: a checkout keeps its
    release number across code changes, so a set it wrote may have another
    shape than its code makes now (the image has no .git)."""
    return not (Path(__file__).resolve().parent.parent / ".git").exists()


def read_once(app):
    """The app's store reusing each distinct VictoriaMetrics read for one
    build (stores.Store.read_once); nothing for a store without it."""
    st = getattr(app, "store", None)
    return st.read_once() if hasattr(st, "read_once") else contextlib.nullcontext()


class Rebuilding(Exception):  # noqa: N818 - a state, not a failure
    """Raised for a request while this App's set is being built and none
    can be served (no set yet, another release, new events, a choice
    changed): the answer is the set's, once it is in, never worked out in
    the request (owner, 2026-12-01: "every time data is sent: we recompute,
    AND ONLY SERVE STATIC DATA"). The HTTP side answers 503 with `body` and
    Retry-After `retry` (wowstats.ui)."""

    def __init__(self, body: dict, retry: int):
        super().__init__(body.get("line"))
        self.body, self.retry = body, retry

    def __reduce__(self):  # raised in the builder process, raised again in the serving one (buildproc)
        return Rebuilding, (self.body, self.retry)


class NotBuilt(Exception):  # noqa: N818 - a state the route reports
    """Raised for a request whose answer a finished set doesn't hold: a
    page that asks for something the build doesn't make, or an answer whose
    build failed (the builder's log says why). Never worked out instead."""

    def __init__(self, key: str, error: str = ""):
        super().__init__(f"not in the page's answers: {key}")
        self.key, self.error = key, error  # error: why its build failed, when the builder said (fact_errors)

    def __reduce__(self):
        return NotBuilt, (self.key, self.error)


# The run's bus (wowstats.bus) when this process serves and another builds
# (wowstats.buildproc): every App's set is then read from its file (Mirror).
READER = None


class Unavailable(Exception):
    """A builder process (wowstats.buildproc) couldn't be reached or didn't answer in time."""


# The builder processes this serving process asks, filled by
# buildproc.start_front: empty in a builder itself and in one process.
BUILDERS: list = []


def owner(account: int, of: int) -> int:
    """Which of `of` builders makes `account`'s sets: always the same one."""
    return int(account or 0) % max(1, of)


def builder(account: int = 0):
    """The builder (buildproc.Builder) of `account`, when this process serves and builders run elsewhere
    (buildproc.start_front); None otherwise."""
    if not BUILDERS:
        return None
    return BUILDERS[owner(account, len(BUILDERS))]


def for_app(app) -> Prebuilt:
    """An App's set: built here (Prebuilt), or read from the file a builder
    in another process writes (Mirror, when READER is set)."""
    return Prebuilt(app) if READER is None else Mirror(app, READER)


# A builder runs in this process (start): every App's requests read its set
# and work nothing out (Shelf). False in a static build, a script and a test
# that doesn't start one: those Apps work their answers out when asked.
BUILDER = False


# The answers a choice with no file behind it shapes (changed() with no
# prefix: an account setting, a consent the stored MCP reads predate): they
# wait for the next build (dirty). A choice kept in a file (a plan, a gear
# mode, a kept analysis) makes stale only the answers that read that file
# (each answer's inputs, wowstats.answerdeps, #689).
CHOICE = ("overview", "dungeons", "plan", "meta", "facts", "mcp")

# The full views' sets by their person's analysis folder (ANALYSIS_STATE_DIR,
# resolved): where the analysis reads the fact pack the builder stored with
# the page's answers (facts). Weak: an App gone takes its entry with it. A
# set: a second App on the same folder (a restart in one process, a test)
# doesn't hide the one the builder watches.
_BY_FOLDER: dict[str, weakref.WeakSet] = {}


def facts_key(char: str) -> str:
    """The set's key of a character's fact pack (wowstats.ui.App.facts)."""
    return "facts:" + (char or "").strip().replace(" ", "-")


def register(folder: str, s: Prebuilt) -> None:
    """The full view `s` belongs to keeps the analysis of this folder."""
    with contextlib.suppress(OSError):
        _BY_FOLDER.setdefault(str(Path(folder).resolve()), weakref.WeakSet()).add(s)


def facts(env: dict, char: str) -> dict | None:
    """The fact pack the builder stored for this person's character
    ({"pack", "hash", "generated_at"}), read like any answer of the set:
    only while what it was built from holds. None when no builder makes this
    person's set (a script, `wow-stats mcp-stdio`, a test): the caller works
    it out. With a builder, never worked out here: Rebuilding while its build
    is due or under way, NotBuilt when the set holds none (its build failed:
    retried at the builder's next pass)."""
    d = (env.get("ANALYSIS_STATE_DIR") or "").strip()
    if not d:
        return None
    try:
        sets = list(_BY_FOLDER.get(str(Path(d).resolve())) or ())
    except OSError:
        sets = []
    watched = [x for x in sets if x.watched]
    if not watched:
        return None
    s = max(watched, key=lambda x: x.built_at)  # two on one folder: the one built last
    key = facts_key(char)
    try:
        return Shelf(s).read(key, ("facts", ((char or "").strip().replace(" ", "-"),)), None)
    except NotBuilt:
        raise NotBuilt(key, s.fact_errors.get(key, "")) from None


def revalue(token: str, digest: str) -> str:
    """A value token's digest read back from disk: as of the events' write
    generation now (it restarts with the process, as an events token's)."""
    _, _, loc, tenant, _, dig = answerdeps.parse_value(token, digest)
    return f"{eventstore.generation(loc, tenant)}:{dig}"


def kind_of(key: str) -> str:
    """A key's kind: "overview" for overview:<name>, "char" for api:char:<name>."""
    return key.split(":", 2)[1] if key.startswith("api:") else key.split(":", 1)[0]


def char_of(key: str) -> str:
    """The character a CHOICE answer is for (missing.norm), "" for one of
    the account's own (an MCP read with no character): overview:<name>,
    mcp:<who>:<tool>:<name> (the who part is JSON, the name is last)."""
    kind = kind_of(key)
    return missing.norm(key.rsplit(":", 1)[1] if kind == "mcp" else key.split(":", 1)[1] if ":" in key else "")


# The stages a build makes whole, in order (ui.App.page_answers): every
# character's first tab; every tab under the saved choices; then every
# other gear spec, mode and PvP toggle, news week and level snapshot.
STAGES = ("first tab", "default choices", "whole")

# A build's reason, as the page says it (REBUILDING_LINES).
BUILD_LINE = {"first build": "first", "new data": "new data", "changed": "changed"}

# What the page says while it waits (Prebuilt.rebuilding), per reason.
REBUILDING_LINES = {
    "first": "Building the page for the first time",
    "version": "A new version is in. Building the page again",
    "new data": "New data arrived. Rebuilding the page",
    "changed": "A setting changed. Rebuilding the page",
}


def about(s: float) -> str:
    """A build's length as the placeholder says it: seconds under a minute,
    else the nearest minute (98 s is "2m", as the page's dur() rounds)."""
    s = round(s)
    if s < 60:
        return f"{s}s"
    h, m = divmod(round(s / 60), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def events_of(mark) -> tuple:
    """The part of a data mark (ui.App.data_mark) that new events move: the
    newest event, the count and the item facts; not the day, not Battle.net's
    fingerprint."""
    m = tuple(mark or ())
    return (*m[:-3], m[-2]) if len(m) >= 3 else m


# The parts of a data mark (ui.App.data_mark), in its order, by name.
MARK_PARTS = ("newest event", "event count", "Battle.net", "item facts", "day")


def moved(before, after, gen_moved: bool = False) -> list[str]:
    """The names of the parts of a data mark that differ between two marks
    (the build's log line says why it ran): never a value, a name or a time.
    The item facts' suffix tables (itemsuffix.mark) are named on their own."""
    b, a = tuple(before or ()), tuple(after or ())
    if len(b) != len(a) or len(a) != len(MARK_PARTS):
        return ["mark shape"] if b != a else []
    out = []
    for name, x, y in zip(MARK_PARTS, b, a, strict=True):
        if x == y:
            continue
        if name == "item facts":
            xf, _, xs = str(x).partition(":suffixes-")
            yf, _, ys = str(y).partition(":suffixes-")
            out += [n for n, p, q in (("item facts", xf, yf), ("suffix tables", xs, ys)) if p != q]
        else:
            out.append(name)
    return out + (["upload"] if gen_moved else [])


_VIEWS_LOCK = threading.Lock()


def store_views() -> None:
    """The semantic views this process compiled, stored for the next one
    (semantic.store_views): the builder is the one place that writes them, a
    request never does. Nothing when no build compiled them."""
    sem = sys.modules.get("wowstats.analysis.semantic")
    if sem is not None:
        try:
            with _VIEWS_LOCK:  # two people's builds end together (start: several at once)
                sem.store_views()
        except Exception as e:  # noqa: BLE001 - a cache the next process can rebuild never fails the build
            log(f"the semantic views weren't stored: {e!r}")


def deduplicated(answers: dict) -> dict:
    """The set with every equal part held once: equal strings, numbers,
    lists and dicts, within an answer and across answers, become one object.
    A set repeats itself: each gear mode, PvP toggle and spec is a whole
    answer, most of them alike. On the demo the set's Python objects went
    from 16 MiB to 2 MiB in 0.06 s, against a 29 s build (2026-12-05).

    Safe because nothing changes an answer in place: a request copies what
    it changes (Prebuilt.get, on_top's copy on write). An object kept is
    one of the set's own: nothing is copied that was already the shared one."""
    memo: dict = {}

    def one(x):
        if isinstance(x, str):
            return sys.intern(x)
        if isinstance(x, dict):
            items = [(sys.intern(k) if isinstance(k, str) else k, one(v)) for k, v in x.items()]
            key = (dict, tuple((k, id(v)) for k, v in items))
            got = memo.get(key)
            if got is None:
                same = all(v is x[k] for k, v in items)
                got = memo[key] = (x if same else dict(items), items)  # items: the ids in the key stay alive
            return got[0]
        if isinstance(x, list):
            items = [one(v) for v in x]
            key = (list, tuple(id(v) for v in items))
            got = memo.get(key)
            if got is None:
                got = memo[key] = (x if all(a is b for a, b in zip(items, x, strict=True)) else items, items)
            return got[0]
        if type(x) in (int, float):
            key = (type(x), repr(x))  # repr: -0.0 and 0.0 stay apart
            got = memo.get(key)
            if got is None:
                got = memo[key] = (x, None)
            return got[0]
        return x

    try:
        return {k: one(v) for k, v in answers.items()}
    finally:
        memo.clear()


_VARIANT_SLOT = threading.Lock()  # Prebuilt.variant: one worked out at a time
_STAGE: threading.local = threading.local()


@contextlib.contextmanager
def timed(key: str):
    """The build's seconds per kind of answer (kind_of: gear, snapshot, mcp,
    overview...), each answer's own time, without the answers it asked for
    inside (they count to their own kind): the build's log line says where
    the time went (#752). Nothing outside a build (no record)."""
    box = getattr(_STAGE, "box", None)
    if box is None:
        yield
        return
    stack = _STAGE.stack
    if not stack:
        priority.build_turn()  # a request someone waits on goes first (wowstats.priority)
    t0 = time.monotonic()
    stack.append(0.0)
    try:
        yield
    finally:
        inner = stack.pop()
        took = time.monotonic() - t0
        kind = "mcp " + key.split(":")[-2] if kind_of(key) == "mcp" and key.count(":") >= 3 else kind_of(key)
        box[kind] = box.get(kind, 0.0) + took - inner
        if stack:
            stack[-1] += took


def building() -> bool:
    """Inside a build (its thread): what only the builder writes to the
    state folder (the kept analysis copies) is written; a request, a
    read-only tool's, writes nothing (tests/mcp/test_annotations.py)."""
    return getattr(_STAGE, "box", None) is not None


@contextlib.contextmanager
def stages():
    """Collects timed()'s seconds per kind inside, as a dict."""
    box: dict[str, float] = {}
    _STAGE.box, _STAGE.stack = box, []
    try:
        yield box
    finally:
        _STAGE.box = None


def stage_line(box: dict, top: int = 8) -> str:
    """The slowest kinds of answers of a build, as its log line says them."""
    got = sorted(((s, k) for k, s in box.items() if s >= 0.05), reverse=True)[:top]
    return ", ".join(f"{k} {s:.1f} s" for s, k in got)


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "prebuilt:", *a, flush=True)


class _Recorded(dict):
    """A build's answers, or their inputs: each one also goes to the set's
    file as it is put in (`sink(key, value)`: answertable's "build" slot),
    where the page's process reads it (Mirror)."""

    __slots__ = ("sink",)

    def __init__(self):
        super().__init__()
        self.sink = None

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if self.sink is not None:
            self.sink(key, value)


class Build:
    """One build under way, as one record swapped in one assignment: its
    answers so far (each served as soon as it is in, ui.App.page_answers),
    what it is built from (the stamp read at its start), why it runs (a
    REBUILDING_LINES key) and its last whole stage (STAGES). Nothing of it
    outlives it: the next build is a new record. `on_stage()`: the set's
    file is told (Prebuilt._publish); its answers and inputs are written as
    they go in once Prebuilt sets their sinks (Prebuilt._record)."""

    __slots__ = ("answers", "deps", "stamp", "why", "trigger", "_stage", "on_stage")

    def __init__(self, stamp: tuple, why: str, trigger: str = "", on_stage=None):
        self.answers: dict = _Recorded()
        self.deps: dict[str, dict] = _Recorded()  # each answer's inputs (wowstats.answerdeps), as it read them
        self.stamp, self.why, self.trigger = stamp, why, trigger  # trigger: Prebuilt.due's key
        self._stage: str | None = None
        self.on_stage = on_stage

    @property
    def stage(self) -> str | None:
        return self._stage

    @stage.setter
    def stage(self, value: str | None) -> None:
        self._stage = value
        if self.on_stage is not None:
            self.on_stage()


class _Working(dict):
    """A lazy answer's work (Prebuilt.work_out), as ui.App.cached's build
    path reads it: an answer the set holds while what it read holds is
    taken from it, with its inputs; one worked out goes into the set as
    soon as it is made (Prebuilt._put), its inputs with it."""

    __slots__ = ("s", "now", "deps", "made")

    def __init__(self, s: Prebuilt, now: tuple):
        super().__init__()
        self.s, self.now, self.made = s, now, set()
        self.deps: dict = {}

    def __contains__(self, key) -> bool:
        if dict.__contains__(self, key):
            return True
        hit = self.s._fresh(key, self.now)
        if hit is None:
            return False
        dict.__setitem__(self, key, hit)
        self.deps[key] = self.s.deps.get(key)
        return True

    def __setitem__(self, key, value) -> None:
        dict.__setitem__(self, key, value)
        self.made.add(key)
        self.s._put(key, value, self.deps.get(key))


class Prebuilt:
    """One App's set of answers (None until the first build)."""

    def __init__(self, app):
        self.app = app
        self.answers: dict[str, dict] | None = None
        self.mark: tuple | None = None
        self.gen = -1  # the events' write generation the set was built at (wowstats.eventstore)
        self.built_at = 0.0
        self.market_at = 0.0
        self.checked_at = ""
        self.error: str | None = None
        self.public_error: str | None = None  # what readers see: no host, no store text (stores.public_error)
        self.failed_at: float | None = None  # when a check last found a store down (health)
        self.dirty = False
        self.seconds = 0.0
        self._lock = threading.Lock()  # one build at a time per App
        self._read = False  # the set on disk was looked for (load)
        self.until = math.inf  # the next instant a moving window drops a row the set counted (timebounds)
        self.inputs: str | None = None  # inputs_now() as the set's answers read them (_recorded)
        # Each answer's inputs as it read them ({key: {token: digest}},
        # wowstats.answerdeps): what makes it stale, and nothing else does
        # but the hidden names and a choice with no file (dirty).
        self.deps: dict[str, dict] = {}
        self._plans_seen: dict = {}  # plans.json path -> ((size, mtime), answerdeps.plans_now)
        env = app.env
        for d in (env.get("ANALYSIS_STATE_DIR"), env.get("WOW_STATE_DIR")):
            answerdeps.add_root((d or "").strip())
        self.hide = ""  # hide_now() when the set was built
        self._cold = False  # read back from disk, this process' copy of the events not made yet
        # None: as the process (BUILDER); a test or a script sets it.
        self._watched: bool | None = None
        # Why the set in hand can't be served until the next build is in
        # (REBUILDING_LINES' keys); None: it can, or there is none.
        self.replacing: str | None = None
        self.build_s: float | None = None  # how long the last full build took, kept with the set
        self.dropped: str | None = None  # "version": the set on disk was another release's (load)
        # What the set was built FROM (Stamp: the arrival counter, the state
        # files' choices, the hidden names), read at its build's start: an
        # answer is served only while that still holds (fresh).
        self.stamp: tuple | None = None
        # The build under way: its answers so far (ui.App.page_answers), each
        # served as soon as it is in when its stamp holds, and why it runs.
        self.build: Build | None = None
        # The answers the last build failed on, as (method, args): retried at
        # the builder's next pass ("retry"), said by /healthz.
        self.failed: list = []
        # A retry that failed on exactly the same calls: the failures are the
        # code's, not the moment's, so the next try waits for something to
        # move (a build of any other reason clears it). 0.16.0's 3D answers
        # failed the same 17-32 calls every pass, a few seconds each, all
        # night (RecursionError, fixed in #736).
        self.retry_spent = False
        self.fact_errors: dict[str, str] = {}  # a fact pack's key -> why its last build failed (ui.App.facts)
        self.expected: int | None = None  # how many answers the last full build made (/healthz progress)
        # The set another release (or prepared-data version) wrote, read back at start: never served as the
        # set, only as the answer a call gets while the first build of this release runs (Shelf.previous,
        # marked refreshing), so a deploy doesn't refuse every stored tool for the whole first build.
        self.carried: dict[str, dict] | None = None
        self._since: float | None = None  # when the page started waiting
        self.stage_s: dict[str, float] = {}  # the last full build's seconds per kind of answer (timed)
        # The gear page's other choices (a spec, a mode or the PvP toggle
        # other than the saved ones), worked out on first request and kept
        # until the next set is in (variant, #752): {key: (answer, inputs)}.
        self.variants: dict[str, tuple[dict, dict]] = {}
        self._variants_lock = threading.Lock()
        self._variants_busy: dict[str, str | None] = {}  # key -> None while worked out, else why it failed
        self._table: answertable.Table | None = None
        # The readers' asks for a rebuild of what a choice shapes (Mirror.changed), as the
        # set's file counts them: the last one a build started after.
        self.dirty_seen = 0
        self._dirty_ask = 0
        self._wrote_error: str | None = None  # the last failed write of the set's file, said once
        # The lazy set (lazy): one answer worked out at a time per person,
        # each asked for once however many requests wait on it (_flight).
        self._lazy: bool | None = None
        self._work_lock = threading.Lock()
        self._flights: dict[str, Future] = {}
        self._flights_lock = threading.Lock()
        self._expired: tuple | None = None  # the (write generation, data mark) the views were last expired at

    @property
    def lazy(self) -> bool:
        """The answers are worked out on their first request after a change
        and kept until what they read moves (owner, 2026-12-14: "every other
        answer is computed on its first request after a change, then cached
        until its own data changes"): the full view's, the MCP's stored reads
        with it. A check only says which answers what moved makes stale
        (_invalidate). The public view's set stays built whole on each
        change (the public dashboard is precomputed, never computed when
        asked). A test sets it to build a full view's set whole."""
        if self._lazy is not None:
            return self._lazy
        return LAZY and getattr(self.app, "view", "") == "full"

    @lazy.setter
    def lazy(self, on: bool) -> None:
        self._lazy = on

    @property
    def watched(self) -> bool:
        """A builder makes this App's answers: its requests only read them
        (Shelf). True for every App of a process that started the builder
        (start), one made later too (a friend's, on their first visit)."""
        return BUILDER if self._watched is None else self._watched

    @watched.setter
    def watched(self, on: bool) -> None:
        self._watched = on

    def path(self, suffix: str = ".sqlite") -> Path | None:
        """Where this App's set is kept (wowstats.answertable): the person's
        state folder, the view and the account in the name; None: the
        install keeps no state. `suffix` ".json": the one file 0.16.12 and
        older wrote, read back once (load)."""
        env = self.app.env
        d = (env.get("ANALYSIS_STATE_DIR") or env.get("WOW_STATE_DIR") or "").strip()
        account = getattr(self.app.store, "account_id", 0) or 0
        view = "mcp" if getattr(self.app, "mcp_only", False) else self.app.view
        return Path(d) / f"answers-{view}-{account}{suffix}" if d else None

    def table(self) -> answertable.Table | None:
        """The set's file, or None where the install keeps no state. With the
        builds in other processes (wowstats.bus) and no state folder, the
        run's folder holds it: kept for the run only, as the set in memory was."""
        p = self.path()
        if p is None:
            from wowstats import bus

            run = bus.current()
            if run is None:
                return None
            view = "mcp" if getattr(self.app, "mcp_only", False) else self.app.view
            p = run.path.parent / f"answers-{view}-{getattr(self.app.store, 'account_id', 0) or 0}.sqlite"
        t = self._table
        if t is None or t.path != p:
            t = self._table = answertable.Table(p)
        return t

    def _folder(self) -> str:
        return (self.app.env.get("ANALYSIS_STATE_DIR") or self.app.env.get("WOW_STATE_DIR") or "").strip()

    def _out(self, deps: dict | None) -> dict | None:
        """One answer's inputs with the state folder's paths written from it
        ("@state/..."): a set read back from a folder mounted elsewhere still
        watches its own files."""
        d = self._folder()
        if not d or deps is None:
            return deps
        roots = sorted({os.path.join(os.path.abspath(d), ""), os.path.join(os.path.realpath(d), "")}, key=len,
                       reverse=True)

        def rel(t: str) -> str:
            kind, _, rest = t.partition(":")
            if kind in ("file", "dir", "plan"):
                for r in roots:
                    if rest.startswith(r) or rest + os.sep == r:
                        return f"{kind}:@state/{rest[len(r):]}"
            return t
        return {rel(t): v for t, v in deps.items()}

    def _in(self, deps: dict) -> dict:
        """_out read back: the paths in this folder."""
        root = os.path.join(os.path.abspath(self._folder() or "."), "")

        def back(t: str) -> str:
            kind, _, rest = t.partition(":")
            if rest.startswith("@state/"):
                full = root + rest[len("@state/"):]
                return f"{kind}:{full.rstrip(os.sep) if kind == 'dir' else full}"
            return t
        return {back(t): v for t, v in deps.items()}

    def _deps_in(self, deps: dict) -> dict:
        return {k: self._in(d) for k, d in deps.items() if isinstance(d, dict)}

    def version(self) -> list:
        """What a set read back must have been built with: the release, the
        prepared-data version, this App's view and its stores (the account
        too: a file never answers for another person)."""
        from wowstats.analysis.prep import PREP_VERSION

        st = self.app.store
        # The App's settings (PRICE_DAYS, WEIGHTS, the shared AH store...) as
        # a digest: a set built under others is never served.
        settings = hashlib.sha256(json.dumps(dataclasses.asdict(self.app.settings), sort_keys=True,
                                             default=str).encode()).hexdigest()[:16]
        # The gear advice's data (gearrefdata.reference) is set outside Settings: its
        # value, and the file's size and time when it names one.
        ref = os.environ.get("GEAR_REFERENCE_FILE", "").strip()
        try:
            st_ref = os.stat(ref) if ref and ref.lower() != "off" else None
        except OSError:
            st_ref = None
        gear_ref = [ref, st_ref.st_size, st_ref.st_mtime_ns] if st_ref else [ref]
        return [__version__, PREP_VERSION, self.app.view, getattr(st, "vl_url", None),
                getattr(st, "vl_archive_url", None), getattr(st, "account_id", 0) or 0,
                getattr(st, "vm_url", None), getattr(st, "logs_filter", None), settings, gear_ref]

    def _now(self, token: str, memo: dict) -> str:
        """`token`'s digest now (wowstats.answerdeps), once per `memo`."""
        got = memo.get(token)
        if got is None:
            if token.startswith("file:"):
                got = answerdeps.file_digest(token[5:])
            elif token.startswith("dir:"):
                got = answerdeps.dir_digest(token[4:])
            elif token.startswith("plan:"):
                path, _, char = token[5:].rpartition("|")
                got = self._plans_now(path).get(char, "")
            else:
                got = ""
            memo[token] = got
        return got

    def confirm_values(self, deps: dict) -> None:
        """The builder's check after a write, before it decides what to
        keep: each account-wide value an answer read (answerdeps.note_value)
        asked of the store again, once per value; one that holds is as of
        now, so the answer stays (#752: the characters' list and the
        missing list's snapshot made every answer stale on any upload)."""
        memo: dict = {}
        for d in list(deps.values()):
            for tok, dig in list(d.items()):
                if not tok.startswith("val:"):
                    continue
                name, arg, loc, tenant, was_gen, was = answerdeps.parse_value(tok, dig)
                gen = eventstore.generation(loc, tenant)
                if was_gen < gen and self._value_now(name, arg, memo) == was:
                    d[tok] = f"{gen}:{was}"

    def _value_now(self, name: str, arg: str, memo: dict) -> str | None:
        """A value token's digest now (ui.App.value_now), once per `memo`;
        None when the store doesn't answer (the answer is then stale)."""
        key = ("val", name, arg)
        if key not in memo:
            try:
                memo[key] = answerdeps.value_digest(self.app.value_now(name, arg, memo))
            except Exception:  # noqa: BLE001 - a read that failed: worked out again, as a write it can't scope
                memo[key] = None
        return memo[key]

    def _plans_now(self, path: str) -> dict:
        """answerdeps.plans_now, read again only when the file's size or time
        moved (every check reads it)."""
        sig = answerdeps.file_digest(path)
        seen = self._plans_seen.get(path)
        if seen is not None and seen[0] == sig:
            return seen[1]
        out = answerdeps.plans_now(path)
        self._plans_seen[path] = (sig, out)
        return out

    def _moved(self, deps: dict | None, memo: dict) -> str | None:
        """Why an answer that read `deps` is out of date ("new data": a write
        since touched rows it read; "changed": a state file it read), or
        None. None for deps: an answer of a set that kept no inputs."""
        if deps is None:
            return "changed"
        for tok, dig in deps.items():
            if tok.startswith("ev:"):
                loc, tenant, parts = answerdeps.parse_events(tok)
                if eventstore.touched_after(loc, tenant, parts, int(dig or 0)):
                    return "new data"
            elif tok.startswith("val:"):
                # The part of an account-wide read the answer used, as of a
                # write's generation: a write since waits for the builder's
                # check (confirm_values), which asks the store again; no
                # request reads it.
                _, _, loc, tenant, gen, _ = answerdeps.parse_value(tok, dig)
                if eventstore.generation(loc, tenant) > gen:
                    return "new data"
            elif tok.startswith(("vm:", "vmr:")):
                continue  # asked again when Battle.net's fingerprint moves (_vm_moved), never per read
            elif tok == "until:":
                # A row it counted left its window: the lazy set's answer alone is
                # out of date (a built set has the whole set's edge: due's "window").
                if self.lazy and time.time() >= float(dig or "inf"):
                    return "changed"
            elif self._now(tok, memo) != dig:
                return "changed"
        return None

    def _tokens(self) -> dict[str, str]:
        """Every state-file input the set's answers read, with the digest
        they read ("!" where two answers read it at different digests)."""
        out: dict[str, str] = {}
        for deps in list(self.deps.values()):  # a copy: a market build adds to it meanwhile
            for tok, dig in list(deps.items()):
                if not tok.startswith(answerdeps.NOT_FILES):
                    out[tok] = dig if out.get(tok, dig) == dig else "!"
        return out

    def _recorded(self) -> str:
        return hashlib.sha256(json.dumps(sorted(self._tokens().items())).encode()).hexdigest()[:16]

    def inputs_now(self) -> str:
        """A digest of the state-folder inputs the set's answers read, as
        they are now (the builder's check: one stat per file, plans.json read
        again only when it moved). A change while the process was down (a
        hand edit, another process) shows here at the next start."""
        memo: dict = {}
        now = {tok: self._now(tok, memo) for tok in self._tokens()}
        return hashlib.sha256(json.dumps(sorted(now.items())).encode()).hexdigest()[:16]

    def hide_now(self) -> str:
        """The names the view hides (the public view's page settings), as a
        digest: a change shapes every answer (the roster, who is built)."""
        hidden = getattr(self.app, "hidden", None)
        names = sorted(hidden()) if callable(hidden) else []
        return hashlib.sha256(json.dumps(names).encode()).hexdigest()[:16] if names else ""

    def stamp_now(self) -> tuple:
        """What a build starting now is built from (see `stamp`). The state
        files are each answer's own (deps), checked per answer: not here."""
        return (self.app.generation(), "", self.hide_now())

    def _deps_of(self, stamp: tuple | None, key: str) -> dict | None:
        b = self.build
        if b is not None and stamp is b.stamp:
            return b.deps.get(key)
        return self.deps.get(key)

    def _stale(self, stamp: tuple | None, key: str | None, now: tuple) -> str | None:
        """Why an answer built from `stamp` can't be served now (a
        REBUILDING_LINES key), or None. The hidden names: every answer; a
        choice with no file (dirty): the answers it shapes (CHOICE); then
        what the answer itself read (deps, wowstats.answerdeps): an upload
        /ingest said 200 to since that touched its rows (#239), unless the
        last build failed (the set in hand is served marked stale), a state
        file or a character's plans it read that moved. `key` None: the page
        as a whole, which any upload or moved input makes wait."""
        if stamp is None:
            return "first"
        gen, _, hide = stamp
        if hide != now[2]:
            return "changed"
        if gen != now[0] and stamp is self.stamp and not self.error and self.built_empty():
            # A set built from no event, then an upload: none of its answers
            # read a row, so none says it moved, yet every one of them is the
            # "no events yet" line. All wait for the build (built_empty).
            return "new data"
        if key is None:
            if gen != now[0] and not self.error:
                return "new data"
            if self.dirty:
                return "changed"
            b = self.build
            deps = b.deps if b is not None and stamp is b.stamp else self.deps
            memo: dict = {}
            # A copy (one C call, atomic): the builder adds to the record meanwhile.
            return next((w for w in (self._moved(d, memo) for d in list(deps.values())) if w == "changed"), None)
        if self.dirty and kind_of(key) in CHOICE:
            return "changed"  # a choice changed() since the last build started, file or not
        deps = self._deps_of(stamp, key)
        if deps is None:
            b = self.build
            held = b.answers if b is not None and stamp is b.stamp else (self.answers or {})
            if key in held:
                return "changed"  # in hand with no inputs kept: built again
            return self._stale(stamp, None, now)  # not in it: a new character after an upload waits for it
        why = self._moved(deps, {})
        if why == "new data" and self.error:
            return None
        return why

    def _stored(self) -> tuple[dict | None, bool]:
        """The set the last build kept, as one document (answertable.Table.
        document), and whether it came from 0.16.12's JSON file (read once,
        then moved into the table)."""
        t = self.table()
        try:
            doc = t.document() if t is not None else None
        except (sqlite3.Error, ValueError) as e:
            log(f"the kept set is unreadable: {e!r}")
            return None, False
        if doc is not None:
            return doc, False
        legacy = self.path(".json")
        try:
            got = json.loads(legacy.read_text(encoding="utf-8")) if legacy is not None else None
        except (OSError, ValueError):
            return None, False
        return (got, True) if isinstance(got, dict) else (None, False)

    def _forget_stored(self, legacy: bool) -> None:
        """The kept set, gone (another person's, too old, other settings)."""
        if legacy:
            with contextlib.suppress(OSError):
                self.path(".json").unlink()
            return
        try:
            self.table().forget()
        except sqlite3.Error as e:
            log(f"the kept set wasn't cleared: {e!r}")

    def _move_in(self, doc: dict) -> None:
        """0.16.12's JSON file into the table, as it is, then gone."""
        try:
            self.table().write_document(doc)
        except (sqlite3.Error, TypeError, ValueError) as e:
            log(f"the kept set wasn't moved into its table: {e!r}")
            return
        with contextlib.suppress(OSError):
            self.path(".json").unlink()

    def load(self) -> None:
        """The set the last build wrote, once per App, when it is still good
        (same release and prepared-data version, younger than MAX_AGE_S);
        else it goes."""
        if self._read:
            return
        with self._lock:
            if self._read:
                return
            self._read = True
            if self.path() is None or self.answers is not None or not released():
                return
            doc, legacy = self._stored()
            if doc is None:
                return
            ok = (isinstance(doc, dict) and doc.get("version") == self.version()
                  and isinstance(doc.get("answers"), dict) and isinstance(doc.get("mark"), list)
                  and isinstance(doc.get("deps"), dict)
                  and 0 <= time.time() - float(doc.get("built_at") or 0) < MAX_AGE_S)
            if not ok:
                if isinstance(doc, dict) and isinstance(doc.get("answers"), dict):
                    self.dropped = "version"  # the placeholder says a new version is in
                    old = doc.get("version")
                    # The same person's and view's set (view, stores, account, settings, gear reference) from
                    # another release or prepared-data version, young enough and not built empty: kept for
                    # Shelf.previous until this release's first build is in. Other settings: never.
                    same = isinstance(old, list) and old[2:] == self.version()[2:]
                    young = 0 <= time.time() - float(doc.get("built_at") or 0) < MAX_AGE_S
                    mark = doc.get("mark") if isinstance(doc.get("mark"), list) else []
                    if same and young and not (len(mark) >= 2 and str(mark[1]) in ("", "0")):
                        self.carried = deduplicated(doc["answers"])
                        if legacy:
                            self._move_in(doc)
                        self._publish()
                        return  # kept until this release's first set replaces it (_build_now)
                self._forget_stored(legacy)
                return
            if legacy:
                self._move_in(doc)
            self.answers = deduplicated(doc["answers"])
            self.deps = self._deps_in(doc["deps"])
            self.mark = tuple(doc["mark"])
            self.built_at = float(doc["built_at"])
            self.checked_at = doc.get("checked_at") or ""
            self.until = float(doc.get("until") or math.inf)
            self.inputs = doc.get("inputs")
            self.gen = self.app.generation()
            # The events' write generations restart with the process: what an
            # answer read of the events is from the generation the set is
            # read back at (an upload since the save is the data mark's).
            self.deps = {k: {t: (str(self.gen) if t.startswith("ev:")
                                 else revalue(t, d) if t.startswith("val:")
                                 else d) for t, d in v.items()}
                         for k, v in self.deps.items() if isinstance(v, dict)}
            self.inputs = self._recorded()  # over the paths as this folder spells them
            self.hide = doc.get("hide") or ""
            self.stamp = (self.gen, self.inputs, self.hide)
            self.expected = len(self.answers)
            # Served now. The first check builds it again only when something
            # moved: the data (data_mark), what the answers read from the state
            # folder (inputs_now: a PvP toggle, a plan made while the process
            # was down), a change this process had not built yet (dirty).
            self.dirty = bool(doc.get("dirty"))
            self.dirty_seen = int(doc.get("dirty_seen") or 0)
            self._cold = True
            if isinstance(doc.get("build_s"), (int, float)):
                self.build_s = float(doc["build_s"])  # what the page is told to expect
            # A choice made while the process was down: the stamp says which
            # answers it shapes (get), and the first check builds them again.
            # The inputs as of now go back to the table: another process reads them there (Mirror).
            self._commit(deps=list(self.answers))

    # ------------------------------------------------------------ the set's file

    def _set_doc(self) -> dict:
        """What the "set" slot was built from (answertable): load's document, less the answers."""
        run = bus.current()
        return {"version": self.version(), "mark": list(self.mark or ()), "built_at": self.built_at,
                "checked_at": self.checked_at, "until": None if self.until == math.inf else self.until,
                "inputs": self.inputs, "hide": self.hide, "dirty": self.dirty, "dirty_seen": self.dirty_seen,
                "build_s": self.build_s, "run": run.run_id if run is not None else None}

    def _live_doc(self) -> dict:
        """The builder's state now, for a reader in another process (Mirror)."""
        run = bus.current()
        b = self.build
        return {"run": run.run_id if run is not None else None,
                "set": self.answers is not None, "carried": self.carried is not None, "dropped": self.dropped,
                "mark": list(self.mark) if self.mark is not None else None, "gen": self.gen,
                "built_at": self.built_at, "checked_at": self.checked_at, "hide": self.hide,
                "stamp": list(self.stamp) if self.stamp is not None else None, "replacing": self.replacing,
                "dirty": self.dirty, "dirty_seen": self.dirty_seen, "error": self.error,
                "public_error": self.public_error, "failed_at": self.failed_at, "failed": self.failed,
                "expected": self.expected, "build_s": self.build_s, "fact_errors": dict(self.fact_errors),
                "build": None if b is None else {"stamp": list(b.stamp), "why": b.why, "trigger": b.trigger,
                                                 "stage": b.stage}}

    def _commit(self, *, promote: bool = False, start: list | None = None, upsert=(), drop=(),
                deps: list | None = None, end_build: bool = False, set_doc: bool = False,
                clear: bool = False) -> None:
        """One change of the set's file, whole: `start`, a build's start with
        the answers it keeps from the set (their inputs as now); `promote`,
        the build's answers become the set; `upsert`/`drop`, set answers
        worked out again or gone (market, retry); `deps`, set answers' inputs
        as now; `end_build`, a failed build's answers gone. Then the set's
        document (`set_doc`, or with any change of the set's rows) and the
        live state. A failure is
        said once in the log: the set in memory still serves this process."""
        t = self.table()
        if t is None:
            return
        try:
            with t.writing():
                if clear:  # the lazy set's start: nothing kept from another release or the last run's build
                    for slot in (SET, BUILD, VARIANT):
                        t.drop(slot)
                if start is not None:
                    t.drop(BUILD)
                    t.copy(SET, BUILD, start)
                    t.set_deps(BUILD, {k: self._out(self.build.deps.get(k)) for k in start})
                if end_build:
                    t.drop(BUILD)
                if promote:
                    t.promote(BUILD, SET, keep=list(self.answers or ()))
                    t.drop(VARIANT)  # the next data version: worked out again when asked
                if upsert:
                    t.put_many(SET, [(k, self.answers[k], self._out(self.deps.get(k))) for k in upsert])
                if drop:
                    t.drop(SET, list(drop))
                if deps:
                    t.set_deps(SET, {k: self._out(self.deps.get(k)) for k in deps})
                if self.answers is not None and (set_doc or promote or upsert or drop or deps or clear):
                    t.put_state("set", self._set_doc())
                t.put_state("live", self._live_doc())
            self._wrote_error = None
        except (sqlite3.Error, OSError, TypeError, ValueError) as e:
            if repr(e) != self._wrote_error:
                log(f"the set's file wasn't written: {e!r}")
            self._wrote_error = repr(e)

    def _publish(self) -> None:
        """The live state alone (a check, a stage, an error)."""
        self._commit()

    def _record(self, b: Build, key: str, answer) -> None:
        """A build's answer, into the set's file as it goes in (Build.sink)."""
        t = self.table()
        if t is None:
            return
        try:
            t.put(BUILD, key, answer, self._out(b.deps.get(key)))
        except (sqlite3.Error, OSError, TypeError, ValueError) as e:
            if repr(e) != self._wrote_error:
                log(f"an answer wasn't written to the set's file: {e!r}")
            self._wrote_error = repr(e)

    def _record_deps(self, b: Build, key: str, deps: dict) -> None:
        """An answer's inputs put in after it (Build.deps' sink): its row says them."""
        t = self.table()
        if t is None or key not in b.answers:
            return
        try:
            t.set_deps(BUILD, {key: self._out(deps)})
        except sqlite3.Error as e:
            if repr(e) != self._wrote_error:
                log(f"an answer's inputs weren't written to the set's file: {e!r}")
            self._wrote_error = repr(e)

    def save(self) -> None:
        """The set's document and the live state, for the next start (load)
        and the readers of other processes (Mirror); the answers' rows are
        written as they are built (_record, _commit)."""
        if self.answers is None:
            return
        self._commit(set_doc=True)

    @property
    def partial(self) -> dict | None:
        """The build under way's answers so far (Build), None between builds."""
        b = self.build
        return None if b is None else b.answers

    def _source(self, now: tuple, key: str | None = None) -> tuple[dict | None, tuple | None, bool]:
        """Where a page reads from: one generation, never a mix of two.

        The set in hand, WHOLE, while nothing a reader can know of has made
        it wrong (the same arrival counter, choices and hidden names, no
        upload it was replaced for): a build that no such change drove (the
        day, a window edge, the daily rebuild, Battle.net's fingerprint, a
        talent read, item facts, a retry, the market) is swapped in at its
        end, as one (check). Otherwise the build under way, each answer as
        soon as it is made, and what it hasn't made yet waits for it. With
        neither (a choice changed, no build started yet): the set in hand,
        less the answers the change shapes (_stale). The third value says
        whether it is the build under way.

        The analysis' facts (`key` of kind "facts") are no page answer: the
        set in hand serves them while their own stamp holds (the same data,
        the same gear choices), whatever else a kept analysis or a plan
        made stale meanwhile. A build after a plan starts with every answer
        the plan leaves good (_check's carry, #652): another character's
        answers are in it from its first moment."""
        whole = None if key is None or kind_of(key) != "facts" else key
        if self.answers is not None and not self.replacing and self._stale(self.stamp, whole, now) is None:
            return self.answers, self.stamp, False
        b = self.build  # read once: the builder swaps the record whole
        if b is not None:
            return b.answers, b.stamp, True
        return (None if self.replacing else self.answers), self.stamp, False

    def get(self, key: str) -> dict | None:
        """The answer as a plain open gets it, from the one generation the
        page reads (_source), only when what it was built from still holds
        (_stale); an answer that doesn't wakes the builder. "As of" the
        last check that found nothing new, and marked stale while the
        stores don't answer."""
        self.load()
        now = self.stamp_now()
        answers, stamp, _ = self._source(now, key)
        hit = answers.get(key) if answers is not None else None
        if hit is None:
            return None
        if self._stale(stamp, key, now) is not None:
            if self.watched and not self.lazy:
                WAKE.set()  # built from inputs that moved: the builder catches up now
            return None
        return self._served(hit)

    def _served(self, hit: dict) -> dict:
        """An answer of the set as a reader gets it: "as of" the last check
        that found nothing new, and marked stale while the stores don't answer."""
        out = {**hit, "generated_at": self.checked_at or hit.get("generated_at")}
        if self.error:  # the detail stays in self.error, for the owner's overview (wowstats.admin)
            out.update(stale=True, error=self.public_error or "the data store didn't answer")
        return out

    def variant(self, key: str, work, call: tuple | None = None) -> dict:
        """An answer the build doesn't make, worked out on its first request
        (a gear spec, mode or PvP toggle other than the saved ones, #752):
        `work()` gives (answer, its inputs) in a thread of its own, one at a
        time per person; meanwhile the request is answered Rebuilding with
        a short wait (the page shows "Working this view out" and asks
        again). Kept until the next set is in, or until an input it read
        moves (_moved); a failure is said once (NotBuilt with why), then
        worked out again on the next request. Kept in the set's file too
        (its "variant" slot), where a process that serves without building
        reads it (Mirror.variant); `call` is how that process asks for it:
        (App method, its arguments)."""
        with self._variants_lock:
            hit = self.variants.get(key)
            if hit is not None and self._moved(hit[1], {}) is None:
                return on_top(key, hit[0])
            busy = key in self._variants_busy
            failed = self._variants_busy.get(key) if busy else None
            if failed is not None:
                del self._variants_busy[key]
                raise NotBuilt(key, failed)
            if not busy:
                self._variants_busy[key] = None
                old = self.variants.pop(key, None)
                threading.Thread(target=self._variant_run, args=(key, work, old), daemon=True,
                                 name="variant").start()
        raise Rebuilding({"rebuilding": True, "why": "variant", "since": iso(datetime.now(UTC)), "expected_s": None,
                          "line": "Working this view out."}, 2)

    def _variant_run(self, key: str, work, old: tuple | None = None) -> None:
        with _VARIANT_SLOT:  # one at a time in the process: the pod's CPUs are the builds' too
            t0 = time.monotonic()
            try:
                # Out of date by a write's generation only (val: tokens): the
                # values it used asked again, as the builder does for the set
                # (confirm_values), and kept when they hold. Without it, a
                # store written to every few seconds had the view worked out
                # again on every request, never served.
                kept = None
                if old is not None:
                    deps = {key: dict(old[1])}
                    self.confirm_values(deps)
                    if self._moved(deps[key], {}) is None:
                        kept = (old[0], deps[key])
                with priority.interactive():
                    answer, deps = kept or work()
            except Exception as e:  # noqa: BLE001 - said to the request that asks next
                log(f"variant {kind_of(key)}: {e!r}")
                with self._variants_lock:
                    self._variants_busy[key] = public_error(e, "this view") if isinstance(e, SourceError) \
                        else "this view's answer failed; see the server's log"
                return
        with self._variants_lock:
            self.variants[key] = (answer, deps)
            self._variants_busy.pop(key, None)
        t = self.table()
        if t is not None:
            try:
                t.put(VARIANT, key, answer, self._out(deps))
            except (sqlite3.Error, TypeError, ValueError) as e:
                log(f"a variant wasn't written to the set's file: {e!r}")
        log(f"variant {kind_of(key)} worked out in {time.monotonic() - t0:.1f} s, account {self.who()}")

    def why_not(self, key: str | None = None) -> str | None:
        """Why `key` (None: the page as a whole) waits for a build, as a
        REBUILDING_LINES key; None when it doesn't (it is served, or it is
        missing from a set that is in: NotBuilt). Never with no builder or
        when the last build failed (the failure's own path). No store read,
        no lock the builder holds."""
        building = getattr(getattr(self.app, "_building", None), "answers", None) is not None
        if not self.watched or building:  # the builder's own thread never waits
            return None
        self.load()
        if self.answers is None and self.partial is None:
            return None if self.error else (self.dropped or "first")
        now = self.stamp_now()
        answers, stamp, under_way = self._source(now, key)
        if under_way:
            why = self._stale(stamp, key, now)
            if why is None and (key is None or key not in answers):
                b = self.build
                why = (self.dropped or "first") if self.answers is None else ((b and b.why) or "changed")
            return why
        if self.replacing:
            return self.replacing
        return self._stale(stamp, key, now)

    def done(self) -> str | None:
        """How much of the page a reader is served now (STAGES): "whole"
        when the set in hand serves it, else the build under way's last
        whole stage; None before its first."""
        if not self.watched:
            return "whole"
        self.load()
        if self.answers is None and self.partial is None:
            return None
        now = self.stamp_now()
        b = self.build  # one record: its answers, stamp and stage together
        _, _, under_way = self._source(now)
        if under_way and b is not None:
            # The build's own stage, only while what it is built from holds
            # (an upload since: every answer of it is the placeholder).
            return b.stage if self._stale(b.stamp, None, now) is None else None
        return "whole" if self.answers is not None and self.why_not() is None else None

    def kept_while_rebuilding(self, key: str) -> dict | None:
        """The set in hand's answer while its rebuild runs (stale while
        revalidate, as the MCP reads have had since #689): marked
        `refreshing`, with `built_at` when it was worked out. A page never
        goes blank or 503 because the shipper sent something or a choice was
        saved (0.16.0 on the lab: a backfill held the owner's page on the
        placeholder through whole 8 to 12-minute builds). None when no set
        holds the key (a first build, a new release, a first upload's
        character), the set in hand was built before the person had any
        event (built_empty) or the hidden names changed (the set in hand may
        show a name hidden since)."""
        if not self.watched or self.answers is None or self.hide != self.hide_now() or self.built_empty():
            return None
        hit = self.answers.get(key)
        if hit is None or self.why_not(key) is None:
            return None
        out = {**on_top(key, hit), "refreshing": True, "built_at": hit.get("generated_at")}
        if self.error:
            out.update(stale=True, error=self.public_error or "the data store didn't answer")
        return out

    def who(self) -> str:
        """The account on the build's log line, as an opaque value (10 hex: a
        keyed BLAKE2b of the account id under a key made at start and never
        written, like the MCP's `caller`): one person's builds pair with their
        event counts, and nothing leads back to the person."""
        account = getattr(self.app.store, "account_id", 0) or 0
        return hashlib.blake2b(str(account).encode(), key=_WHO_KEY, digest_size=5).hexdigest()

    def built_empty(self) -> bool:
        """The set in hand was built from no event at all (its data mark's
        count is 0): its answers say "no character has any events yet". Never
        served while a rebuild runs (kept_while_rebuilding, Shelf.previous):
        0.16.1's load test served that line for whole first builds, in 0.0 s,
        to people whose first upload was in. The wait says "Rebuilding"."""
        m = tuple(self.mark or ())
        return len(m) >= 2 and str(m[1]) in ("", "0")

    def rebuilding(self) -> dict | None:
        """While this App's page waits for a build: why, since when, and how
        long the last full build took (None when unknown, never a guess)."""
        return self._body(self.why_not())

    def _body(self, why: str | None) -> dict | None:
        if why is None:
            self._since = None
            return None
        now = time.time()
        if self._since is None:
            self._since = now
        expected = round(self.build_s) if self.build_s else None
        return {"rebuilding": True, "why": why, "since": iso(datetime.fromtimestamp(self._since, UTC)),
                "expected_s": expected,
                "line": REBUILDING_LINES.get(why, REBUILDING_LINES["changed"])
                + (f": about {about(expected)}." if expected else ".")}

    def ready(self) -> bool:
        """The whole set is in and served: no build due or under way, every
        answer built from the present, none failed. An App no builder lists
        is always ready."""
        if not self.watched:
            return True
        return (self.answers is not None and self.partial is None and not self.dirty and not self.failed
                and not self.replacing and self._stale(self.stamp, None, self.stamp_now()) is None)

    def _raise(self, r: dict) -> None:
        raise Rebuilding(r, self.retry_s(r))

    def retry_s(self, r: dict) -> int:
        """Seconds to the next try, 2 to 10: the last build's time left, else the build under way's own pace
        (answers made so far against the last full set's count), else 10. A flat 5 told a caller to come back
        every 5 seconds through a 25-minute first build after a release (eval of 2026-12-09)."""
        elapsed = time.time() - (self._since or time.time())
        left = None
        if r["expected_s"]:
            left = r["expected_s"] - elapsed
        else:
            b, total = self.build, self.expected
            done = len(b.answers) if b is not None else 0
            if total and done and elapsed > 0:
                left = elapsed * max(0, total - done) / done
        return 10 if left is None else int(min(10, max(2, left)))

    def wait(self) -> None:
        """Raises Rebuilding while the page as a whole waits for a build;
        Retry-After from the last build's time left, 2 to 10 s (5 when
        unknown)."""
        r = self.rebuilding()
        if r is not None:
            self._raise(r)

    def miss(self, key: str) -> None:
        """A request whose answer the set doesn't serve, with a builder: it
        is never worked out in the request. Raises Rebuilding while its
        build is due or under way, the store's error when the first build
        failed on it, else NotBuilt naming the key (a build that failed on
        it: retried at the builder's next pass)."""
        r = self._body(self.why_not(key))
        if r is not None:
            self._raise(r)
        if self.answers is None and self.error:
            from wowstats.stores import SourceError

            raise SourceError(self.public_error or "the data store didn't answer")
        raise NotBuilt(key)

    def _asks(self) -> None:
        """A reader in another process saved a choice since the last build
        started (Mirror.changed): the answers it shapes are built again."""
        t = self.table()
        if t is None or not t.exists():
            return
        try:
            asked = t.asked("dirty")
        except sqlite3.Error:
            return
        if asked > self.dirty_seen:
            self.dirty, self._dirty_ask = True, asked

    def changed(self, prefix: str = "") -> None:
        """Something the answers read besides the events changed (a plan was
        made, a gear choice saved): the answers it shapes are no longer
        served (their stamp says so: get), and the builder runs now.
        "plan:" (a plan saved): the answers that read that character's plans
        say so themselves (deps, wowstats.answerdeps), so only the builder is
        woken; any other change (a gear choice: the page reads one generation
        through its rebuild) makes every answer a choice shapes wait (dirty)."""
        if prefix == "plan:":
            WAKE.set()
            return
        self.dirty = True
        # A restart before the rebuild never serves what it shapes; a reader elsewhere waits for it.
        self._commit(set_doc=True)
        WAKE.set()

    def due(self, now: float, mark, gen: int, inputs: str, hide: str) -> dict[str, bool]:
        """The builder's triggers, first match wins (check): every reason a
        build runs, and whether it is due now. "new data" is the events
        (gen) or anything else in data_mark (the day, Battle.net's
        fingerprint and talent reads, item facts)."""
        return {"first build": self.answers is None,
                "new data": mark != self.mark or gen != self.gen,
                "changed": self.dirty or inputs != self.inputs or hide != self.hide,
                "daily rebuild": now - self.built_at >= MAX_AGE_S,
                "window": now >= self.until,
                "retry": bool(self.failed) and not self.retry_spent,
                "market": self.app.view == "full" and now - self.market_at >= MARKET_S}

    def check(self, now: float | None = None) -> str | None:
        """Rebuild when the data moved; returns why it did, or None."""
        before = self.built_at
        why = self._check(now)
        if self.lazy:
            # Nothing is built here: the scans' count is read once per check that found something,
            # and the copies of the events are made by the first answer that reads them.
            if why is not None or getattr(self.app, "price_history", None) is not None \
                    and self.app.price_history.mark is None:
                self.price_history()
            self._cold = False
            return why
        if self.built_at != before or (self._cold and why in (None, "market")):
            # A new set, or one read back with nothing to build: the reads it
            # doesn't serve (an MCP call with arguments, the talent history,
            # the analysis) need this process's copies of the events, 15 to
            # 68 s each on real data (#609). Made now, once per build or
            # restart, instead of by the first such read.
            self._cold = False
            try:
                self.app.warm()
            except Exception as e:  # noqa: BLE001 - the first request makes it then
                log(f"warm-up: {e!r}")
        return why

    def price_history(self) -> None:
        """The full page's price history store (wowstats.pricehistory): the scan days it doesn't have yet
        when a new scan came in, else one count read (and the characters' houses after an upload). Never
        inside a build. Once it has read, the person's price reads are answered from it
        (ahshared.prepare)."""
        ph = getattr(self.app, "price_history", None)
        if ph is None or self.app.view != "full" or self.app.mcp_only:
            return
        from wowstats import warmup

        try:
            loc = self.app.views.settings.ah_shared
            # Prepared before its first read: the price reads that come meanwhile wait for it
            # (ahshared.prepared), never reading the whole house beside it.
            ahshared.prepare(self.app.store, loc, ph)
            # Never beside a warm-up step (warmup.TURNS): both are CPU-bound Python in this process.
            with ph.reading(), warmup.TURNS.refresh():
                fresh = ph.refresh(self.app.store, loc)
            if fresh:
                sz = ph.size()
                log(f"price history: {sz['items']} items, {sz['points']} item-days, "
                    f"{sz['bytes'] / 1048576:.1f} MiB, read in {sz['read_s']} s{pricehistory.phases_text(sz)}")
            if ph.mark is not None:
                ahshared.prepare(self.app.store, loc, ph)
        except Exception as e:  # noqa: BLE001 - kept as it was; the next pass reads again
            log(f"price history: {e!r}")

    def _check(self, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        self.load()
        with self._lock:
            gen = self.app.generation()  # before the build's reads, like the cache's (ui.App._build)
            self._asks()
            try:
                mark = self.app.data_mark(self.mark)
            except SourceError as e:
                self.error, self.public_error = str(e), public_error(e, "the answers' check")
                self.failed_at = now
                self._publish()
                return None
            inputs, hide = self.inputs_now(), self.hide_now()
            due = self.due(now, mark, gen, inputs, hide)
            why = next((r for r, yes in due.items() if yes), None)
            if why is None:
                was = (self.checked_at[:16], self.error)
                self.checked_at, self.error = iso(datetime.now(UTC)), None
                if (self.checked_at[:16], self.error) != was:
                    self._publish()  # "as of" moves by the minute: the readers' copy with it
                return None
            if self.lazy:
                return self._invalidate(now, why, due, mark, gen, hide)
            # Before the build: its price reads are answered from the price history store
            # (ahshared.prepare), so it reads a new scan first; one count read when none came.
            self.price_history()
            # Several people build at once, within the memory headroom; fresh data first (Memory).
            slot = MEMORY.acquire(lambda: self.lane(why), self.build_s)
            try:
                return self._build_now(now, why, due, mark, gen, inputs, hide)
            finally:
                MEMORY.release(slot)

    # ------------------------------------------------------------ the lazy set

    def _invalidate(self, now: float, why: str, due: dict, mark, gen: int, hide: str) -> str:
        """The lazy set's check (lazy), under _lock: the answers what moved
        makes stale leave the set, nothing is worked out. Each answer goes
        by what it read (wowstats.answerdeps): an upload, the rows it read;
        a plan or a gear choice, its file; Battle.net's daily refresh, the
        vm-wow reads it made, asked again (_vm_moved); a window's edge, its
        own. The market every MARKET_S, as its pass did. Everything goes at
        a first check, a new day or new item facts (dated parts and names in
        every answer), the daily rebuild and a change of the hidden names."""
        t0 = time.monotonic()
        first = self.answers is None or self.mark is None
        parts = moved(self.mark, mark, gen != self.gen) if why == "new data" and not first else []
        every = (first or hide != self.hide or bool(due.get("daily rebuild"))
                 or bool({"item facts", "suffix tables", "day", "mark shape"} & set(parts)))
        answers = self.answers if self.answers is not None else {}
        keys = list(answers)
        if every:
            gone = set(keys)
        else:
            self.confirm_values(self.deps)
            memo: dict = {}
            gone = {k for k in keys if self.deps.get(k) is None or self._moved(self.deps[k], memo) is not None}
            if self.dirty:
                gone |= {k for k in keys if kind_of(k) in CHOICE}
            if due.get("market"):
                gone |= {k for k in keys if k.startswith("market:")}
            if MARK_PARTS[2] in parts:  # Battle.net's fingerprint
                vm: dict = {}
                gone |= {k for k in keys if k not in gone and self._vm_moved(self.deps.get(k), vm)}
        with self._variants_lock:
            if every:
                self.variants = {}
        if first:
            self.answers, self.deps = {}, {}
        else:
            for k in gone:
                answers.pop(k, None)
                self.deps.pop(k, None)
        self.mark, self.gen, self.hide = mark, gen, hide
        self.carried, self.replacing, self.build, self.failed = None, None, None, []
        if every:
            self.built_at = now
        if first or due.get("market"):
            self.market_at = now
        self.until = math.inf  # each answer has its own window edge ("until:")
        self.dirty = False
        self.dirty_seen = max(self.dirty_seen, self._dirty_ask)
        self.inputs = self._recorded()
        self.stamp = (gen, self.inputs, hide)
        self.expected = len(self.answers)
        self.checked_at, self.error = iso(datetime.now(UTC)), None
        self._since = None
        self._commit(drop=sorted(gone), clear=first, set_doc=True)
        self.seconds = round(time.monotonic() - t0, 1)
        log(f"{why}" + (f" ({', '.join(parts)})" if parts else "")
            + f": {len(gone)} answers stale, {len(self.answers)} kept, worked out when asked; "
            + f"account {self.who()}, {(tuple(mark) + ('?', '?'))[1]} events")
        if why != "market":
            for hook in ON_BUILD:
                try:
                    hook(self.app)
                except Exception as e:  # noqa: BLE001 - a hook's bug never fails the check
                    log(f"after the check: {e!r}")
        return why

    def _vm_moved(self, deps: dict | None, memo: dict) -> bool:
        """Whether a vm-wow read the answer made reads otherwise now: each
        instant query asked again once per check (memo), any range read
        stale (the talent history: Battle.net's refresh moves it)."""
        for tok, dig in (deps or {}).items():
            if tok.startswith("vmr:"):
                return True
            if not tok.startswith("vm:"):
                continue
            if tok not in memo:
                try:
                    memo[tok] = self.app.store.vm_again(tok)
                except Exception:  # noqa: BLE001 - vm-wow down: worked out again when asked
                    memo[tok] = None
            if memo[tok] != dig:
                return True
        return False

    def _fresh(self, key: str, now: tuple) -> dict | None:
        """The set's answer for `key` while what it read holds, else None."""
        answers = self.answers
        hit = answers.get(key) if answers is not None else None
        if hit is None or self._stale(self.stamp, key, now) is not None:
            return None
        return hit

    def _put(self, key: str, value: dict, deps: dict | None) -> None:
        """An answer worked out on request, into the set and its file at once."""
        with self._lock:
            new = self.answers is None
            if new:
                self.answers = {}
            self.answers[key] = value
            self.deps[key] = dict(deps or {})
            self.expected = len(self.answers)
        t = self.table()
        if t is None:
            return
        try:
            t.put(SET, key, value, self._out(self.deps[key]))
            if new:
                self._publish()
        except (sqlite3.Error, OSError, TypeError, ValueError) as e:
            if repr(e) != self._wrote_error:
                log(f"an answer wasn't written to the set's file: {e!r}")
            self._wrote_error = repr(e)

    def _flight(self, key: str, fn, wait: float | None) -> dict:
        """fn()'s answer for `key`, worked out once however many ask at once:
        the others wait on the first. `wait` None: until it is in; else that
        many seconds, then Rebuilding ("working"): the page shows its loading
        state and asks again, the work goes on."""
        with self._flights_lock:
            fut = self._flights.get(key)
            lead = fut is None
            if lead:
                fut = self._flights[key] = Future()

        def run():
            try:
                fut.set_result(fn())
            except BaseException as e:  # noqa: BLE001 - every waiter gets it
                fut.set_exception(e)
            finally:
                with self._flights_lock:
                    if self._flights.get(key) is fut:
                        del self._flights[key]

        if lead:
            if wait is None:
                run()
            else:
                threading.Thread(target=run, name="lazy-answer", daemon=True).start()
        try:
            return fut.result(timeout=wait)
        except FutureTimeout:
            raise Rebuilding({"rebuilding": True, "why": "working", "since": iso(datetime.now(UTC)),
                              "expected_s": None, "line": "Working this out."}, 2) from None

    def work_out(self, key: str, call: tuple, wait: float | None = None) -> dict:
        """The answer `key` of the lazy set (lazy), worked out now when the
        set doesn't hold it or what it read moved: `call` is the App method
        that makes it and its arguments (LAZY_CALLS), run as a build runs it,
        each answer it makes going into the set as it is made, with what it
        read. Once per key however many ask (_flight); one at a time per
        person. Raises NotBuilt when the call doesn't make `key`."""
        method, args = call[0], tuple(call[1])
        if method not in LAZY_CALLS:
            raise NotBuilt(key, "not an answer of the page")
        return self._flight(key, lambda: self._worked(key, method, args), wait)

    def _worked(self, key: str, method: str, args: tuple) -> dict:
        self.load()
        with self._work_lock:
            self._catch_up()
            now = self.stamp_now()
            hit = self._fresh(key, now)
            if hit is None:
                slot = MEMORY.acquire(lambda: FRESH, None)
                try:
                    hit = self._work(key, method, args, now)
                finally:
                    MEMORY.release(slot)
        if hit is None:
            raise NotBuilt(key, "this answer wasn't made by the call that names it")
        return self._served(hit)

    def _catch_up(self) -> None:
        """A choice saved in another process since the last check (Mirror's
        ask): the answers it shapes leave the set before one is worked out."""
        self._asks()
        if not self.dirty:
            return
        with self._lock:
            if not self.dirty or self.answers is None:
                return
            gone = [k for k in self.answers if kind_of(k) in CHOICE]
            for k in gone:
                self.answers.pop(k, None)
                self.deps.pop(k, None)
            self.dirty = False
            self.dirty_seen = max(self.dirty_seen, self._dirty_ask)
            self._commit(drop=gone, set_doc=True)

    def _work(self, key: str, method: str, args: tuple, now: tuple) -> dict | None:
        """`method(*args)` run on the App as the build runs its answers
        (ui.App.cached's build path): what the set holds fresh is read, the
        rest worked out and put in (_Working). Returns `key`'s answer."""
        app = self.app
        t0 = time.monotonic()
        at = (app.generation(), tuple(self.mark or ()))
        if self._expired != at:
            app.views.expire()  # nothing read before this data version is reused
            self._expired = at
        working = _Working(self, now)
        local = app._building
        local.answers, local.deps = working, working.deps
        try:
            with stages() as took, read_once(app), app.views.build_scope(), priority.interactive():
                getattr(app, method)(*args)
        finally:
            local.answers = local.deps = None
        made = working.made
        fz = getattr(app, "frozen", None)
        if fz is not None:
            fz.save()
        store_views()
        log(f"worked out {kind_of(key)} when asked: {len(made)} answers in {time.monotonic() - t0:.1f} s, "
            f"account {self.who()}" + (f"; slowest: {stage_line(took)}" if took else ""))
        return dict.get(working, key)

    def lane(self, why: str) -> int:
        """Which builds go first (Memory.acquire): an upload of this run or a
        choice on a person whose set is in hand (FRESH, the build that keeps
        what still holds), then one on a person with none yet (FIRST: the
        seed's, a new release's with an upload since), then the rest
        (BACKLOG: a new release's or the day's rebuild of everyone, the
        market, a window's edge). Read again while the build waits: an
        upload during the wait moves it up."""
        fresh = why == "changed" or self.dirty or self.app.generation() != max(self.gen, 0)
        if not fresh:
            return BACKLOG
        return FRESH if self.answers is not None else FIRST

    def carries(self, why: str, due: dict, mark, gen: int, hide: str) -> bool:
        """Whether a build for `why` starts with the set in hand's answers
        that are still good. Only when nothing moved but what the answers
        record reading (a state file: a plan, a kept analysis, a gear choice;
        or events this process took, whose characters, feeds and kinds it
        knows): then the build works out the others alone (#652, #689: a
        plan is the answers that read that character's plans, not 3 minutes
        of everyone's). The market due with it works its own answers out
        again, as its pass does (the kept ones leave them out): it is due
        every MARKET_S, the shipper's interval, so it came with nearly every
        upload and made each one a whole rebuild (#825's sessions, 2 of 38
        uploads kept anything). Anything else due with it (the day,
        Battle.net, item facts, a window's edge, a write from elsewhere)
        builds it all."""
        if why not in ("changed", "new data") or self.dirty or hide != self.hide or self.answers is None \
                or self.error or any(due.get(r) for r in ("daily rebuild", "window")):
            return False
        if why == "changed":
            return True
        st = self.app.store
        loc, tenant = getattr(st, "vl_url", None), getattr(st, "account_id", 0) or 0
        return (gen != self.gen and self.mark is not None and len(mark) == len(self.mark)
                and tuple(mark)[2:] == tuple(self.mark)[2:] and isinstance(loc, str)
                and eventstore.known_since(loc, tenant, self.gen))

    def _build_now(self, now: float, why: str, due: dict, mark, gen: int, inputs: str, hide: str) -> str | None:
        """_check's build, its memory slot held (MEMORY), under _lock."""
        t0 = time.monotonic()
        stamp = (gen, inputs, hide)
        carry = self.carries(why, due, mark, gen, hide)
        self.dirty = False
        self.dirty_seen = max(self.dirty_seen, self._dirty_ask)  # the asks this build covers
        # Which parts of the mark moved, by name: the build's log line says it.
        parts = moved(self.mark, mark, gen != self.gen) if why == "new data" else []
        if why == "new data" and (gen != self.gen or events_of(mark) != events_of(self.mark)):
            # New events: the set no longer says what the store holds, and
            # the page waits for the next one (decision 2026-12-01). A move
            # of the day or of Battle.net's fingerprint alone (vm-wow
            # rewrites it every refresh) rebuilds while the set is served:
            # the clock is applied on top, the talents are per request.
            self.replacing = "new data"
        try:
            if why == "market":
                old = self.answers or {}
                with read_once(self.app):
                    self.answers = deduplicated(self.app.page_answers(only="market:", keep=self.answers,
                                                                      deps=self.deps))
                self._commit(upsert=[k for k in self.answers if self.answers[k] is not old.get(k)],
                             drop=[k for k in old if k not in self.answers])
            elif why == "retry":
                tried = list(self.failed)
                old = self.answers or {}
                with read_once(self.app):
                    self.answers = deduplicated(self.app.page_answers(retry=self.failed, keep=self.answers,
                                                                      deps=self.deps))
                self.retry_spent = self.failed == tried
                self._commit(upsert=[k for k in self.answers if self.answers[k] is not old.get(k)],
                             drop=[k for k in old if k not in self.answers])
            else:
                self.retry_spent = False
                b = Build(stamp, BUILD_LINE.get(why, "changed"), why, on_stage=self._publish)
                kept = []
                if carry:
                    self.confirm_values(self.deps)
                    kept = [k for k in self.answers if k in self.deps and not (due.get("market") and k.startswith(
                        "market:")) and self._stale(self.stamp, k, stamp) is None]
                    b.answers.update({k: self.answers[k] for k in kept})  # dict.update: not written again
                    b.deps.update({k: self.deps[k] for k in kept})
                self.build = b  # one assignment: a new record
                self._commit(start=kept)  # the readers elsewhere: the build, with what it keeps
                b.answers.sink = lambda key, answer, b=b: self._record(b, key, answer)
                b.deps.sink = lambda key, deps, b=b: self._record_deps(b, key, deps)
                until = self.until if carry else math.inf  # a kept answer's window edge stays
                with timebounds.windows() as edge, stages() as took, read_once(self.app):
                    answers = self.app.page_answers()
                self.stage_s = took
                # An upload during the build: the build is still newer than
                # the set in hand, so it goes in (served as that, marked
                # refreshing: kept_while_rebuilding) and the next starts at
                # once. Dropping it instead never let a set in while a
                # backfill kept sending: each build was overtaken by the
                # next upload, for as long as the backfill ran.
                self.answers = deduplicated(answers)
                with self._variants_lock:
                    self.variants = {}  # the next data version: worked out again when asked
                self.carried = None
                self.deps = {k: b.deps[k] for k in self.answers if k in b.deps}
                self.mark, self.built_at, self.gen, self.hide = mark, now, gen, hide
                self.inputs = self._recorded()
                self.stamp, self.expected = stamp, len(self.answers)
                self._since = None  # the next upload starts its own wait, even if nobody polled this set
                self.build = None  # the set is in: served from here
                # The next UTC day too: news' coming-up days and the other
                # dated parts (data_mark carries the day).
                self.until = min(edge[0], until, (now // 86400 + 1) * 86400)
        except Exception as e:
            # A store down mid-build (or a bug): the last set stays, marked
            # stale, and the page stops waiting for this build (rebuilding).
            self.error = str(e) if isinstance(e, SourceError) else repr(e)
            self.public_error = (public_error(e, f"the answers' build ({why})") if isinstance(e, SourceError)
                                 else "the answers' build failed; see the server's log")
            self.failed_at = now
            self.dirty = self.dirty or why == "changed"
            self.replacing, self.build = None, None
            self._commit(end_build=True)
            log(f"{why}: kept the last answers: {e!r}")
            if not isinstance(e, SourceError):
                raise
            return None
        self.market_at = now
        self.checked_at, self.error = iso(datetime.now(UTC)), None
        if gen != self.app.generation():
            WAKE.set()  # uploads came in during it: the next build starts now
        self.seconds = round(time.monotonic() - t0, 1)
        if why in ("market", "retry"):
            self._publish()
        else:
            self.build_s, self.replacing = self.seconds, None
            self._commit(promote=True)  # the set in, for the next start and the readers elsewhere
            fz = getattr(self.app, "frozen", None)
            if fz is not None:
                fz.save()  # the finished levels this build worked out (wowstats.frozen)
            store_views()
            # The rows _commit just wrote are the set's size: no second serialization.
            t = self.table()
            try:
                size = t.bytes(SET) / 2**20 if t is not None else None
            except sqlite3.Error:
                size = None
            if size is None:
                size = len(json.dumps(self.answers, separators=(",", ":"), default=str)) / 2**20
            m = tuple(self.mark or ())
            count = m[1] if len(m) > 1 else "?"  # the data mark's event count (ui.App.event_mark)
            log(f"{why}" + (f" ({', '.join(parts)})" if parts else "")
                + f": {len(self.answers)} answers"
                + (f" ({len(self.answers) - len(kept)} worked out, {len(kept)} kept)" if kept else "")
                + f", {size:.1f} MiB, in {self.seconds} s"
                + (f", {len(self.failed)} failed (retried at the next pass)" if self.failed else "")
                + f", account {self.who()}, {count} events"
                + (f"; slowest: {stage_line(self.stage_s)}" if self.stage_s else ""))
            # What the build worked with and let go goes back to the system
            # (glibc's malloc_trim; a no-op elsewhere), the set already served.
            from wowstats.analysis import budget

            budget.trim()
            # The stores' kept stats answers to disk, for the first answers
            # after a restart (eventstore.save_folds, #752).
            eventstore.save_folds()
            for hook in ON_BUILD:
                try:
                    hook(self.app)
                except Exception as e:  # noqa: BLE001 - a hook's bug never fails the build
                    log(f"after the build: {e!r}")
        return why


def health(apps) -> dict:
    """The stores' state for /healthz, from the builder's last check of each
    App (one small read every CHECK_S, none per probe): "failing" while a
    store didn't answer it (VictoriaLogs down: uploads and fresh reads fail,
    the page serves its last answers marked stale), "ok" once one answered,
    "idle" before the first. A time, never the store's text or a name."""
    apps = list(apps)
    # "ready" once every App's page is served whole from its set, "building"
    # while one waits for a build (a first start, new data, a choice):
    # what a smoke or a test waits on instead of a slow first answer.
    sets = [a.prebuilt for a in apps]
    failing = sorted({f[0] for p in sets for f in p.failed})
    out = {"answers": "ready" if all(p.ready() for p in sets) else "incomplete" if failing and not any(
               p.partial is not None or p.why_not() for p in sets) else "building",
           # Progress: answers built so far, of the last full build's count
           # (None before the first: unknown, never a guess).
           "answers_built": sum(len(p.partial if p.partial is not None else p.answers or {}) for p in sets),
           "answers_expected": sum(p.expected for p in sets) if all(p.expected for p in sets) else None,
           # The stage every set serves whole (STAGES): what a test waits for.
           "answers_stage": min((p.done() for p in sets), key=lambda d: STAGES.index(d) if d else -1,
                                default="whole"),
           **({"answers_failing": failing} if failing else {})}
    failed = [a.prebuilt.failed_at for a in apps if a.prebuilt.error]
    if failed:
        return {**out, "store": "failing", "store_failed_at": iso(datetime.fromtimestamp(max(failed), UTC))}
    return {**out, "store": "ok" if any(a.prebuilt.checked_at for a in apps) else "idle"}


def rss() -> int | None:
    """This process' resident bytes now: /proc on Linux, the Mach task's
    on macOS; None elsewhere (the builds then go one at a time)."""
    try:
        with open("/proc/self/statm", "rb") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        pass
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        import ctypes.util

        class Info(ctypes.Structure):  # mach_task_basic_info
            _fields_ = [("virtual_size", ctypes.c_uint64), ("resident_size", ctypes.c_uint64),
                        ("resident_size_max", ctypes.c_uint64), ("user_time", ctypes.c_int32 * 2),
                        ("system_time", ctypes.c_int32 * 2), ("policy", ctypes.c_int32),
                        ("suspend_count", ctypes.c_int32)]

        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        task = ctypes.c_uint32.in_dll(libc, "mach_task_self_")
        info, count = Info(), ctypes.c_uint32(ctypes.sizeof(Info) // 4)
        if libc.task_info(task, 20, ctypes.byref(info), ctypes.byref(count)) != 0:  # MACH_TASK_BASIC_INFO
            return None
        return int(info.resident_size)
    except (OSError, AttributeError, ValueError):
        return None


def headroom() -> int | None:
    """Bytes the process may still take: the container's limit less its
    working set (wowstats.analysis.budget), else, with no limit (a laptop,
    compose without one), the machine's memory less this process' RSS.
    None when neither is known."""
    room = budget.headroom()
    if room is not None:
        return room
    now = rss()
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return None
    return None if now is None else max(total - now, 0)


CPU_MAX = Path("/sys/fs/cgroup/cpu.max")


def cpus() -> int:
    """The CPUs this process may use: the fewer of the container's quota
    (cgroup v2 cpu.max, rounded up) and the CPUs it may run on
    (sched_getaffinity; the host's count where there is none, macOS). A
    2-CPU pod on a 16-CPU node is 2, never 16 (#752)."""
    try:
        have = len(os.sched_getaffinity(0))
    except AttributeError:  # macOS
        have = os.cpu_count() or 1
    try:
        quota, period = CPU_MAX.read_text().split()[:2]
        if quota != "max":
            have = min(have, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return max(1, have)


FRESH, FIRST, BACKLOG = 0, 1, 2  # a build's lane (Prebuilt.lane, Memory)


class Memory:
    """How many people's sets are built at once (#689): one more while the
    headroom covers what each build under way and the new one may add, at
    the most one build was measured to add (`peak`: the RSS a build took the
    process up from its start, over builds that ran alone), and never more
    than the CPUs (cpus). One at a time until a build alone was measured,
    and wherever the RSS can't be read.

    Measured on the load test's demo accounts (macOS, 2026-12-08): a first
    build in a fresh process +454 MiB (the catalogs and copies it loads),
    the later ones +11 to +57 MiB.

    Which build goes next (#825: after a restart or a seed, every person's
    whole-history rebuild queued ahead of the uploads of the people
    playing, and an upload took up to 1,114 s to show): the lane of each
    (Prebuilt.lane), FRESH before FIRST, the older wait first within one.
    The BACKLOG lane runs while no other build waits, one build of it at a
    time below the CPUs: the other slot stays free for an upload. An upload
    may start one build past the CPUs, the person whose last build was the
    shortest first: on the load test's sessions a typical upload's build
    took 12.5 s (median) and waited minutes behind the long history's
    (230 s) and the first builds."""

    SAMPLE_S = 0.25

    def __init__(self):
        self.peak: int | None = None
        self._cond = threading.Condition()
        self._active: dict[int, list] = {}  # slot -> [RSS at its start, the highest RSS seen, overlapped]
        self._next = 0
        self._sampler: threading.Thread | None = None
        self._waiting: dict[int, object] = {}  # ticket -> its lane (a function: read again while it waits)
        self._costs: dict[int, float] = {}  # ticket -> its person's last build's seconds
        self._tickets = 0

    def room(self, active: int) -> bool:
        if active == 0:
            return True
        if active >= cpus():
            # The builds are Python under one GIL: past the CPUs there is no
            # more work done, only each build stretched. 0.16.1's load test
            # let the memory alone decide: dozens at once on a 2-CPU pod, one
            # process at 1.1-1.3 cores, and every person waited 455 to 1297 s
            # for a build that takes about a minute alone.
            return False
        if self.peak is None:
            return False
        room = headroom()
        return room is not None and room >= self.peak * (active + 1)

    def _lanes(self) -> dict[int, int]:
        out = {}
        for ticket, lane in self._waiting.items():
            try:
                out[ticket] = lane()
            except Exception:  # noqa: BLE001 - a lane unreadable now: last, like a rebuild
                out[ticket] = BACKLOG
        return out

    def _admits(self, ticket: int) -> bool:
        active = len(self._active)
        lanes = self._lanes()
        mine = lanes[ticket]
        if mine == FRESH:
            # One more than the CPUs: an upload starts beside two long builds (a first build, the long
            # history's upload) instead of waiting minutes for one to end. The shorter first (`cost`).
            if active > cpus() or (active and not self._memory(active)):
                return False
            order = {t: (lane, self._costs.get(t, 0.0) if lane == FRESH else 0.0, t) for t, lane in lanes.items()}
            return all(o >= order[ticket] for o in order.values())
        if not self.room(active):
            return False
        if mine == BACKLOG:
            # Behind every other lane, the older first, and never in the slot an upload may need.
            backlog = sum(1 for rec in self._active.values() if rec[3] == BACKLOG)
            return (all(lane == BACKLOG and t >= ticket for t, lane in lanes.items())
                    and backlog < max(1, cpus() - 1))
        return all((lane, t) >= (mine, ticket) for t, lane in lanes.items())

    def _memory(self, active: int) -> bool:
        room = headroom()
        return self.peak is not None and room is not None and room >= self.peak * (active + 1)

    def acquire(self, lane=None, cost: float | None = None) -> int:
        """A build's slot, in its turn (the class' docstring). `lane`: a
        function giving the build's lane now (Prebuilt.lane); none: FRESH.
        `cost`: the seconds the person's last build took, for the order of
        the uploads."""
        lane = lane or (lambda: FRESH)
        with self._cond:
            self._tickets += 1
            ticket = self._tickets
            self._waiting[ticket] = lane
            self._costs[ticket] = cost or 0.0
            try:
                while not self._admits(ticket):
                    self._cond.wait(timeout=5)  # a build ends, or the headroom moves
                got = self._lanes()[ticket]
            finally:
                del self._waiting[ticket]
                self._costs.pop(ticket, None)
                self._cond.notify_all()  # the next in line looks again
            now = rss()
            alone = not self._active
            for rec in self._active.values():
                rec[2] = True
            self._next += 1
            slot = self._next
            self._active[slot] = [now, now, not alone, got]
            if now is not None and (self._sampler is None or not self._sampler.is_alive()):
                self._sampler = threading.Thread(target=self._sample, name="prebuilt-memory", daemon=True)
                self._sampler.start()
            return slot

    def release(self, slot: int) -> None:
        now = rss()
        with self._cond:
            start, high, overlapped, _ = self._active.pop(slot)
            if start is not None and now is not None and not overlapped:
                rise = max(high or now, now) - start
                self.peak = max(self.peak or 0, rise, 1)
            self._cond.notify_all()

    def busy(self) -> int:
        with self._cond:
            return len(self._active)

    def _sample(self) -> None:
        while True:
            time.sleep(self.SAMPLE_S)
            now = rss()
            with self._cond:
                if not self._active:
                    return
                for rec in self._active.values():
                    if now is not None and rec[1] is not None:
                        rec[1] = max(rec[1], now)


MEMORY = Memory()
# The checks under way (start): a person is checked by one thread at a time.
_RUNNING: dict[int, threading.Thread] = {}
_RUNNING_LOCK = threading.Lock()


def busy() -> int:
    """How many people's checks are under way (tests wait for none)."""
    with _RUNNING_LOCK:
        return sum(1 for t in _RUNNING.values() if t.is_alive())


def start(apps, every: float = CHECK_S, chore=None) -> threading.Thread:
    """The builder: every `every` seconds (or when woken), each App that
    apps() lists is checked in its own thread, so a person's long build
    (337 s on the longest demo history) doesn't hold the others' behind it;
    the builds themselves start only while the memory allows (MEMORY). From
    here every App of the process reads its set (BUILDER), before the first
    pass lists it."""
    global BUILDER
    BUILDER = True
    again: set[int] = set()  # woken while their check ran: checked again when it ends

    def one(app) -> None:
        # Woken during its check: checked again here, in its own thread. It
        # used to set WAKE instead, and that wake marked every other person
        # whose check was under way for another check, whose end woke the
        # pass again: on an idle server with a few people the checks ran back
        # to back for good, over a core of CPU with nothing to build
        # (tools/loadtest/save_trace.py, #824: 14 checks a second, 5 people).
        while True:
            try:
                app.prebuilt.check()
            except Exception as e:  # noqa: BLE001 - one person's bug doesn't stop the others
                log(f"build failed: {e!r}")
            with _RUNNING_LOCK:
                if id(app) not in again:
                    _RUNNING.pop(id(app), None)
                    return
                again.discard(id(app))

    def loop():
        woken = True  # the first pass, or one WAKE started: a check under way is run again after it
        while True:
            WAKE.clear()
            # The chore first: it fetches what the answers read (the suffix
            # tables, itemsuffix.refresh), and run after the pass it fetched
            # them after a start's first builds, whose marks then moved at the
            # next pass: every person's set built a second time (2026-12-05).
            if chore is not None:
                try:
                    chore()
                except Exception as e:  # noqa: BLE001 - housekeeping never stops the builds
                    log(f"chore failed: {e!r}")
            try:
                todo = list(apps())
            except Exception as e:  # noqa: BLE001 - the list comes back at the next pass
                log(f"no list of people: {e!r}")
                todo = []
            for app in todo:
                with _RUNNING_LOCK:
                    if id(app) in _RUNNING:
                        if woken:  # a plan or an upload since its check began
                            again.add(id(app))
                        continue
                    t = _RUNNING[id(app)] = threading.Thread(target=one, args=(app,), name="prebuilt-check",
                                                             daemon=True)
                t.start()
            # Woken at the next window edge too, not up to CHECK_S after it.
            due = min((a.prebuilt.until for a in todo), default=math.inf) - time.time()
            woken = bool(WAKE.wait(max(1.0, min(every, due))))

    t = threading.Thread(target=loop, name="prebuilt", daemon=True)
    t.start()
    return t


# ------------------------------------------------------------ a set built in another process

_NONE = object()


class _Rows(Mapping):
    """A slot of a set's file (answertable) as a dict of answers, each one
    decoded when first asked, for as long as the file doesn't move (Mirror)."""

    def __init__(self, table: answertable.Table, slot: str):
        self._t, self._slot, self._got = table, slot, {}

    def get(self, key, default=None):
        hit = self._got.get(key, _NONE)
        if hit is _NONE:
            body = self._t.body(self._slot, key)
            hit = self._got[key] = None if body is None else json.loads(body)
        return default if hit is None else hit

    def __getitem__(self, key):
        hit = self.get(key)
        if hit is None:
            raise KeyError(key)
        return hit

    def __contains__(self, key) -> bool:
        return self.get(key) is not None

    def __iter__(self):
        return iter(self._t.keys(self._slot))

    def __len__(self) -> int:
        return self._t.count(self._slot)


class _Deps(Mapping):
    """A slot's answers' inputs (wowstats.answerdeps), in this process'
    paths (Prebuilt._in); a row kept with none reads as missing, as a key
    the builder's dict lacks."""

    def __init__(self, table: answertable.Table, slot: str, back):
        self._t, self._slot, self._back, self._got = table, slot, back, {}
        self._all: list | None = None

    def get(self, key, default=None):
        hit = self._got.get(key, _NONE)
        if hit is _NONE:
            _, dj = self._t.deps(self._slot, key)
            hit = self._got[key] = None if dj is None else self._back(json.loads(dj))
        return default if hit is None else hit

    def __getitem__(self, key):
        hit = self.get(key)
        if hit is None:
            raise KeyError(key)
        return hit

    def __contains__(self, key) -> bool:
        return self.get(key) is not None

    def __iter__(self):
        return iter(k for k, d in self._t.all_deps(self._slot).items() if d is not None)

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def values(self) -> list[dict]:
        """Every answer's inputs at once (one read: _stale's whole-page look)."""
        if self._all is None:
            self._all = [self._back(json.loads(d)) for d in self._t.all_deps(self._slot).values() if d is not None]
        return self._all


class Mirror(Prebuilt):
    """The set of an App whose builder runs in another process of the
    server (wowstats.bus): read from the set's file (wowstats.answertable)
    as that builder writes it, each answer as soon as it is in, and served
    by the same rules as a set held in memory (get, why_not,
    kept_while_rebuilding, Shelf). Builds nothing: a choice saved here is
    asked of the builder (the "dirty" ask, read at its next check), and a
    stale answer wakes it (WAKE, passed on by forward_wakes).

    The file is read again only when another process wrote to it (PRAGMA
    data_version), and whole state in one go: a request never sees half of
    the builder's change (answertable: one transaction per change). Before
    the builder wrote in this run (its start reads the set back), the set is
    read as its load would: same release, younger than a day, the events'
    inputs as of now."""

    def __init__(self, app, bus):
        super().__init__(app)
        self.bus = bus
        self._watched = True
        self._seen: object = _NONE
        self._sync_lock = threading.Lock()

    # Never built here.
    def check(self, now: float | None = None) -> str | None:
        raise RuntimeError("a Mirror is built by its builder's process")

    def _commit(self, **_) -> None:
        return None

    def load(self) -> None:
        self.sync()

    def sync(self) -> None:
        """The builder's state and set as its file says now."""
        t = self.table()
        if t is None:
            return
        try:
            v = t.version()
            if v is not None and v == self._seen:
                return
            with self._sync_lock:
                v = t.version()
                if v is not None and v == self._seen:
                    return
                new = self._state(t)
                self.__dict__.update(new)  # one C call: a request reads the old state or the new
                self._seen = v
        except (sqlite3.Error, ValueError) as e:
            log(f"the set's file is unreadable: {e!r}")

    def _state(self, t: answertable.Table) -> dict:
        live = t.state("live")
        asked = t.asked("dirty")
        empty = {"answers": None, "carried": None, "deps": {}, "build": None, "mark": None, "gen": -1,
                 "built_at": 0.0, "checked_at": "", "hide": "", "stamp": None, "replacing": None, "dirty": False,
                 "dirty_seen": 0, "error": None, "public_error": None, "failed_at": None, "failed": [],
                 "expected": None, "build_s": None, "fact_errors": {}, "dropped": None}
        if live is None or live.get("run") != self.bus.run_id:
            return {**empty, **self._as_loaded(t, asked)}
        b = live.get("build")
        build = None
        if b:
            build = Build(tuple(b["stamp"]), b.get("why") or "changed", b.get("trigger") or "")
            build.answers, build.deps, build._stage = _Rows(t, BUILD), _Deps(t, BUILD, self._in), b.get("stage")
        stamp = live.get("stamp")
        return {**empty, "answers": _Rows(t, SET) if live.get("set") else None,
                "carried": _Rows(t, SET) if live.get("carried") and not live.get("set") else None,
                "deps": _Deps(t, SET, self._in), "build": build,
                "mark": tuple(live["mark"]) if live.get("mark") is not None else None,
                "gen": live.get("gen", -1), "built_at": float(live.get("built_at") or 0.0),
                "checked_at": live.get("checked_at") or "", "hide": live.get("hide") or "",
                "stamp": tuple(stamp) if stamp is not None else None, "replacing": live.get("replacing"),
                "dirty": bool(live.get("dirty")) or asked > int(live.get("dirty_seen") or 0),
                "dirty_seen": int(live.get("dirty_seen") or 0), "error": live.get("error"),
                "public_error": live.get("public_error"), "failed_at": live.get("failed_at"),
                "failed": [tuple(f) if isinstance(f, list) else f for f in live.get("failed") or []],
                "expected": live.get("expected"), "build_s": live.get("build_s"),
                "fact_errors": dict(live.get("fact_errors") or {}), "dropped": live.get("dropped")}

    def _as_loaded(self, t: answertable.Table, asked: int) -> dict:
        """The kept set as Prebuilt.load reads it back at a start (its builder hasn't yet, in this run)."""
        doc = t.state(SET)
        if doc is None or not released():
            return {}
        version = self.version()
        built_at = float(doc.get("built_at") or 0)
        young = 0 <= time.time() - built_at < MAX_AGE_S
        mark = doc.get("mark") if isinstance(doc.get("mark"), list) else []
        if doc.get("version") != version or not young or not isinstance(doc.get("mark"), list):
            old = doc.get("version")
            same = isinstance(old, list) and old[2:] == version[2:]
            if same and young and not (len(mark) >= 2 and str(mark[1]) in ("", "0")):
                return {"carried": _Rows(t, SET), "dropped": "version"}
            return {"dropped": "version"}
        gen = self.app.generation()  # the events' inputs as of now, as load's
        deps = {}
        for k, dj in t.all_deps(SET).items():
            if dj is None:
                continue
            deps[k] = {tok: (str(gen) if tok.startswith("ev:") else revalue(tok, d) if tok.startswith("val:") else d)
                       for tok, d in self._in(json.loads(dj)).items()}
        hide = doc.get("hide") or ""
        return {"answers": _Rows(t, SET), "deps": deps, "mark": tuple(mark), "gen": gen, "built_at": built_at,
                "checked_at": doc.get("checked_at") or "", "hide": hide, "stamp": (gen, "", hide),
                "dirty": bool(doc.get("dirty")) or asked > int(doc.get("dirty_seen") or 0),
                "expected": t.count(SET),
                "build_s": float(doc["build_s"]) if isinstance(doc.get("build_s"), (int, float)) else None}

    def changed(self, prefix: str = "") -> None:
        """A choice saved in this process: the builder rebuilds what it
        shapes (Prebuilt.changed); a plan wakes it alone, the answers that
        read it say so themselves."""
        if prefix != "plan:":
            t = self.table()
            if t is not None:
                try:
                    t.ask("dirty")
                except sqlite3.Error as e:
                    log(f"a change wasn't passed on to the builder: {e!r}")
                self._seen = _NONE  # this process' own write doesn't move PRAGMA data_version
        WAKE.set()

    @property
    def partial(self) -> dict | None:
        self.sync()
        b = self.build
        return None if b is None else b.answers

    def ready(self) -> bool:
        self.sync()
        return super().ready()

    def variant(self, key: str, work, call: tuple | None = None) -> dict:
        """A choice the set doesn't make: from the set's file once the builder
        worked it out (its "variant" slot) while what it read holds; else
        asked of the builder (`call` there: it starts it and answers
        Rebuilding meanwhile, or NotBuilt once for a failure)."""
        self.sync()
        t = self.table()
        if t is not None:
            try:
                body = t.body(VARIANT, key)
                found, dj = t.deps(VARIANT, key)
            except sqlite3.Error:
                body = None
            if body is not None and found and self._moved(self._in(json.loads(dj)) if dj else {}, {}) is None:
                return on_top(key, json.loads(body))
        account = getattr(self.app.store, "account_id", 0) or 0
        b = builder(account)
        if b is None or call is None:
            raise NotBuilt(key, "no builder to work this view out")
        try:
            return b.call("app", account, call[0], list(call[1]))
        except Unavailable as e:
            raise NotBuilt(key, str(e)) from None

    def work_out(self, key: str, call: tuple, wait: float | None = None) -> dict:
        """The lazy set's answer worked out by the person's builder (its
        work_out there, over the socket): the heavy work never runs in the
        serving process, and this process' requests for one key send one
        call (_flight). The answer comes back and is in the set's file."""
        method, args = call[0], list(call[1])
        if method not in LAZY_CALLS:
            raise NotBuilt(key, "not an answer of the page")
        account = getattr(self.app.store, "account_id", 0) or 0
        b = builder(account)
        if b is None:
            raise NotBuilt(key, "no builder to work this answer out")

        def ask():
            try:
                return b.call("app", account, "lazy_answer", [key, method, args])
            except Unavailable as e:
                raise Rebuilding({"rebuilding": True, "why": "working", "since": iso(datetime.now(UTC)),
                                  "expected_s": None, "line": str(e)}, 5) from None

        return self._flight(key, ask, wait)

    def kept_while_rebuilding(self, key: str) -> dict | None:
        self.sync()
        return super().kept_while_rebuilding(key)

    def built_empty(self) -> bool:
        self.sync()
        return super().built_empty()


# ------------------------------------------------------------ the clock, on top

def on_top(key: str, answer: dict, now: float | None = None) -> dict:
    """`answer` as worked out at `now`, when it was worked out earlier (the
    set, the answer cache): what one stored timestamp says against the clock
    is applied again, from that timestamp, with no store read. A kept answer
    otherwise shows its build's clock until the next build (rested XP 10
    hours old). What a moving window counts is the set's rebuild at `until`."""
    fn = CLOCKED.get(kind_of(key))
    if fn is None or not isinstance(answer, dict):
        return answer
    return fn(answer, time.time() if now is None else now)


def _rested(d: dict, now: float) -> dict:
    """rested_estimate_xp from its basis (plan.facts.extract): the last
    reading plus what the time logged out since added."""
    b = d.get("rested_basis")
    if not isinstance(b, dict) or "rested_estimate_xp" not in d:
        return d
    r = round(rested_after(b.get("then") or 0, b.get("xp_max"), max(0.0, now - float(b.get("at") or now)),
                           b.get("resting"), b.get("rule")))
    est = r if r else None
    return d if est == d["rested_estimate_xp"] else {**d, "rested_estimate_xp": est}


def _ages(x, now: float):
    """Every auction house "days ago" in `x` from its scan time (`seen_t`),
    and the words made from it: "seen today", "(yesterday)". A new object
    where something moved, `x` itself where nothing did."""
    if isinstance(x, list):
        new = [_ages(v, now) for v in x]
        return new if any(a is not b for a, b in zip(new, x, strict=True)) else x
    if not isinstance(x, dict):
        return x
    out = x
    for k, v in x.items():
        nv = _ages(v, now)
        if nv is not v:
            out = dict(out) if out is x else out
            out[k] = nv
    if out.get("seen_t"):
        age = ahsource._age_days(out["seen_t"], now)
        for k, words in (("seen_days_ago", ahsource.seen_text), ("days_ago", None)):
            if k in out and out[k] != age:
                old = out[k]
                out = dict(out) if out is x else out
                out[k] = age
                if words is not None:  # the sentences made with it (gearbis.source_text, the Overview's moves)
                    for f, v in out.items():
                        if isinstance(v, str) and words(old) in v:
                            out[f] = v.replace(words(old), words(age))
    # An Overview move quotes the listing in its text and keeps the scan timestamp in its source.
    source = x.get("source")
    if (isinstance(source, dict) and source.get("kind") == "ah" and out["source"] is not source
            and isinstance(out.get("text"), str) and "seen_days_ago" in source):
        out["text"] = out["text"].replace(ahsource.seen_text(source["seen_days_ago"]),
                                          ahsource.seen_text(out["source"]["seen_days_ago"]))
    # A craft's plan (crafting.gear_plan): its "buy it" quote and its line.
    for q in ("buy", "estimate"):
        was, now_q = x.get(q), out.get(q)
        if out is not x and isinstance(was, dict) and isinstance(now_q, dict) and was is not now_q:
            old, new = was.get("days_ago"), now_q.get("days_ago")
            if isinstance(out.get("line"), str) and (q == "buy" or not now_q.get("seen_day")):
                out["line"] = out["line"].replace(f"({crafting.days_words(old)})", f"({crafting.days_words(new)})")
            if q == "buy" and "buy_days_ago" in out:
                out["buy_days_ago"] = new
    return out


def _gear(d: dict, now: float) -> dict:
    d = _ages(d, now)
    if isinstance(d.get("ah"), dict):
        ah = ahsource.summary_now(d["ah"], now)
        if ah is not d["ah"]:
            d = {**d, "ah": ah}
    return d


def _panel(d: dict, now: float) -> dict:
    return _rested(_ages(d, now), now)


def _overview(d: dict, now: float) -> dict:
    d = _ages(d, now)
    if isinstance(d.get("header"), dict):
        hd = _rested(d["header"], now)
        if hd is not d["header"]:
            d = {**d, "header": hd}
    return d


def _days_to(d: dict, now: float, *where: str) -> dict:
    """News' coming-up `in_days` (wowstats.news.events) from its start day,
    counted in UTC days as news counts them. Which events are listed moves at
    the UTC day change only: the set is built again then (data_mark)."""
    from datetime import date

    today = datetime.fromtimestamp(now, UTC).date()

    def one(e):
        if not isinstance(e, dict) or not e.get("starts") or e.get("in_days") is None:
            return e
        n = (date.fromisoformat(e["starts"]) - today).days
        return e if n == e["in_days"] else {**e, "in_days": n}

    def at(x, keys):  # x with x[keys...] moved on; x itself when nothing moved
        if not isinstance(x, dict) or not isinstance(x.get(keys[0]), list if len(keys) == 1 else dict):
            return x
        if len(keys) > 1:
            inner = at(x[keys[0]], keys[1:])
            return x if inner is x[keys[0]] else {**x, keys[0]: inner}
        new = [one(e) for e in x[keys[0]]]
        return x if all(a is b for a, b in zip(new, x[keys[0]], strict=True)) else {**x, keys[0]: new}

    return at(d, where)


def _meta(d: dict, now: float) -> dict:
    return _days_to(_ages(d, now), now, "meta", "coming_up")


def _news(d: dict, now: float) -> dict:
    return _days_to(d, now, "upcoming")


# The answers with a clock part (the T, T+1 h, T+1 day check of
# tests/test_page_budget.py lists them), each with its one function.
CLOCKED = {"dungeons": _panel, "overview": _overview, "gear": _gear, "meta": _meta, "news": _news}


class Shelf:
    """What a request may do with one App's set: read an answer. A built set
    is never made here (the owner, 2026-12-01: "every time data is sent: we
    recompute, AND ONLY SERVE STATIC DATA"): a miss is the placeholder while
    a build is due (Rebuilding), else NotBuilt naming the key
    (Prebuilt.miss). A lazy set's answer (2026-12-14) is asked of the builder
    by the call that makes it (read's `call`, Prebuilt.work_out). It holds no
    App, no store and no compute function."""

    __slots__ = ("__get", "__miss", "__held", "__kept", "__empty", "__work", "__lazy")

    def __init__(self, s: Prebuilt, keep_while_rebuilding: bool = False):
        """`keep_while_rebuilding`: the page's reads, which are served the set
        in hand while its rebuild runs (Prebuilt.kept_while_rebuilding); the
        analysis' fact pack waits for its build instead."""
        self.__get, self.__miss = s.get, s.miss
        self.__held = lambda key: (s.answers if s.answers is not None else s.carried or {}).get(key)
        self.__kept = s.kept_while_rebuilding if keep_while_rebuilding else (lambda key: None)
        self.__empty = s.built_empty
        # The lazy set (Prebuilt.lazy, decision of 2026-12-14): an answer it
        # doesn't hold fresh is worked out on this request, by the builder.
        self.__lazy = lambda: s.watched and s.lazy
        self.__work = s.work_out

    @property
    def lazy(self) -> bool:
        """Answers are worked out when first asked for (Prebuilt.lazy)."""
        return self.__lazy()

    def previous(self, key: str) -> dict | None:
        """The set in hand's answer while its rebuild runs (stale while
        revalidate, #689): the clock's part applied, `built_at` when it was
        worked out and `refreshing`. None when no set holds it (a first
        build, a new character, a set built before any event:
        Prebuilt.built_empty): the caller waits for the build then."""
        hit = self.__held(key)
        if hit is None or self.__empty():
            return None
        return {**on_top(key, hit), "refreshing": True, "built_at": hit.get("generated_at")}

    def held(self, key: str) -> dict | None:
        """The set in hand's answer, served or not (one being replaced): for
        what a rebuild doesn't change, a name the roster had."""
        return self.__held(key)

    def wait(self, key: str) -> None:
        """Raises what a miss of `key` raises now (Rebuilding while its build
        is due or under way): for a reader that needs the set being built."""
        self.__miss(key)

    def read(self, key: str, call: tuple | None = None, wait: float | None | str = "page") -> dict:
        """The answer, the clock's part applied at this request's time. In a
        lazy set, `call` (the App method that makes it and its arguments,
        LAZY_CALLS) works it out when the set doesn't hold it fresh, waiting
        `wait` seconds (None: until it is in; "page": LAZY_WAIT_S) before
        Rebuilding."""
        hit = self.__get(key)
        if hit is None and call is not None and self.__lazy():
            return on_top(key, self.__work(key, call, LAZY_WAIT_S if wait == "page" else wait))
        if hit is None:
            kept = self.__kept(key)
            if kept is not None:
                return kept  # the clock's part already applied
            try:
                self.__miss(key)  # raises
            except NotBuilt:
                # The builder may have added it between the read above and
                # miss's look (nothing to wait for: it is in). Read once more
                # before refusing it (the A/B replay on CI, 2026-12-10).
                hit = self.__get(key)
                if hit is None:
                    raise
                return on_top(key, hit)
            raise NotBuilt(key)
        return on_top(key, hit)
