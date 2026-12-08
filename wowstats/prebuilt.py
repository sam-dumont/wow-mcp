"""The page's answers, built once per new data and served as they are.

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
(wowstats.eventstore): the set built before it is not served from then on,
the answers are worked out when asked until the builder, woken by the
upload, has the next one in. A page never shows less than /ingest said 200 to.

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

On disk (2026-11-30): each full build writes the set to the person's state
folder (ANALYSIS_STATE_DIR, else WOW_STATE_DIR: answers-<view>-<account>.json,
0600, written to a temp file then renamed, one set kept), so a restart serves
it at once instead of working every answer out again (119 s on the owner's
data). It is read back only by a released build (released: a source checkout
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
import sys
import tempfile
import threading
import time
import weakref
from datetime import UTC, datetime
from pathlib import Path

from wowstats import timebounds
from wowstats.stores import SourceError, iso, public_error

CHECK_S = 60  # the builder's pass; no source written (wow-mcp 0.6.0, 3c66c106)
MARKET_S = 300
MAX_AGE_S = 86400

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
# there (wowstats.analysis.auto, registered by ui.main). A hook must return
# at once: the run itself goes to its own thread. The memory report
# (wowstats.memreport, registered by ui.main) runs here, in the build thread
# after the set is in: a bounded sample of the process' caches.
ON_BUILD: list = []
_soon_lock = threading.Lock()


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


def released() -> bool:
    """Running a released build, not a source checkout: a checkout keeps its
    release number across code changes, so a set it wrote may have another
    shape than its code makes now (the image has no .git)."""
    return not (Path(__file__).resolve().parent.parent / ".git").exists()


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


class NotBuilt(Exception):  # noqa: N818 - a state the route reports
    """Raised for a request whose answer a finished set doesn't hold: a
    page that asks for something the build doesn't make, or an answer whose
    build failed (the builder's log says why). Never worked out instead."""

    def __init__(self, key: str, error: str = ""):
        super().__init__(f"not in the page's answers: {key}")
        self.key, self.error = key, error  # error: why its build failed, when the builder said (fact_errors)


# A builder runs in this process (start): every App's requests read its set
# and work nothing out (Shelf). False in a static build, a script and a test
# that doesn't start one: those Apps work their answers out when asked.
BUILDER = False


# The answers the state folder's choices shape (a plan, the gear mode and
# PvP toggle, a kept analysis: Prebuilt.inputs_now): served only while the
# choices they were built from are the saved ones. The gear page's own
# answers carry their mode and toggle in their key. `facts`: the analysis'
# fact pack, whose gear facts are scored under the saved mode and toggle.
CHOICE = ("overview", "dungeons", "plan", "meta", "facts", "mcp")
# The state files the analysis' facts read (wowstats.gearmode: the gear mode
# and PvP toggle the gear advice is scored under): the facts' stamp is these,
# not the kept analyses or plans (Prebuilt.inputs_now, _stale).
FACT_INPUTS = ("gear-modes.json",)
# The builder's triggers (Prebuilt.due) whose build may keep the set in
# hand's fact packs instead of working them out again (Prebuilt.carried):
# "changed" alone, a state file written (a kept analysis, a plan), and only
# while a pack's own stamp holds (_stale: the events, the hidden names, the
# gear choices). Any other trigger, a new one included, builds the facts: the
# day moves the prices they read, a window's edge or the daily rebuild what
# "recent" means, an upload the events.
FACTS_CARRIED_ON = frozenset({"changed"})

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
        return Shelf(s).read(key)
    except NotBuilt:
        raise NotBuilt(key, s.fact_errors.get(key, "")) from None


def kind_of(key: str) -> str:
    """A key's kind: "overview" for overview:<name>, "char" for api:char:<name>."""
    return key.split(":", 2)[1] if key.startswith("api:") else key.split(":", 1)[0]


def char_of(key: str) -> str:
    """The character a CHOICE answer is for (missing.norm), "" for one of
    the account's own (an MCP read with no character): overview:<name>,
    mcp:<who>:<tool>:<name> (the who part is JSON, the name is last)."""
    from wowstats import missing

    kind = kind_of(key)
    return missing.norm(key.rsplit(":", 1)[1] if kind == "mcp" else key.split(":", 1)[1] if ":" in key else "")


def _inputs_parts(inputs: str | None) -> tuple[str, str, dict]:
    """A stamp's state-folder digest (Prebuilt.inputs_now) as (the facts'
    files, the rest, {character: its plans' digest})."""
    a, b, c = ((inputs or "").split(".", 2) + ["", "", ""])[:3]
    try:
        per = json.loads(c) if c else {}
    except ValueError:
        per = {}
    return a, b, per if isinstance(per, dict) else {}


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


def store_views() -> None:
    """The semantic views this process compiled, stored for the next one
    (semantic.store_views): the builder is the one place that writes them, a
    request never does. Nothing when no build compiled them."""
    sem = sys.modules.get("wowstats.analysis.semantic")
    if sem is not None:
        try:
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


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "prebuilt:", *a, flush=True)


class Superseded(Exception):
    """An upload arrived after this build started. Its remaining work cannot be served."""


class Build:
    """One build under way, as one record swapped in one assignment: its
    answers so far (each served as soon as it is in, ui.App.page_answers),
    what it is built from (the stamp read at its start), why it runs (a
    REBUILDING_LINES key) and its last whole stage (STAGES). Nothing of it
    outlives it: the next build is a new record."""

    __slots__ = ("answers", "stamp", "why", "trigger", "stage")

    def __init__(self, stamp: tuple, why: str, trigger: str = ""):
        self.answers: dict = {}
        self.stamp, self.why, self.trigger = stamp, why, trigger  # trigger: Prebuilt.due's key
        self.stage: str | None = None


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
        self.inputs: str | None = None  # inputs() when the set was built
        self._plans_seen: tuple | None = None  # ((size, mtime), digests): plans.json's last read (_plans_digest)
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
        self.fact_errors: dict[str, str] = {}  # a fact pack's key -> why its last build failed (ui.App.facts)
        self.expected: int | None = None  # how many answers the last full build made (/healthz progress)
        self._since: float | None = None  # when the page started waiting

    @property
    def watched(self) -> bool:
        """A builder makes this App's answers: its requests only read them
        (Shelf). True for every App of a process that started the builder
        (start), one made later too (a friend's, on their first visit)."""
        return BUILDER if self._watched is None else self._watched

    @watched.setter
    def watched(self, on: bool) -> None:
        self._watched = on

    def path(self) -> Path | None:
        """Where this App's set is kept: the person's state folder, the view
        and the account in the name; None: the install keeps no state."""
        env = self.app.env
        d = (env.get("ANALYSIS_STATE_DIR") or env.get("WOW_STATE_DIR") or "").strip()
        account = getattr(self.app.store, "account_id", 0) or 0
        view = "mcp" if getattr(self.app, "mcp_only", False) else self.app.view
        return Path(d) / f"answers-{view}-{account}.json" if d else None

    def version(self) -> list:
        """What a set read back must have been built with: the release, the
        prepared-data version, this App's view and its stores (the account
        too: a file never answers for another person)."""
        from wowstats import __version__
        from wowstats.analysis.prep import PREP_VERSION

        st = self.app.store
        # The App's settings (PRICE_DAYS, WEIGHTS, the shared AH store...) as
        # a digest: a set built under others is never served.
        settings = hashlib.sha256(json.dumps(dataclasses.asdict(self.app.settings), sort_keys=True,
                                             default=str).encode()).hexdigest()[:16]
        # The gear advice's data (gear.reference) is set outside Settings: its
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

    def inputs_now(self) -> str:
        """A digest of what the answers read from the person's state folder
        besides the stores: the gear modes and PvP toggles, the plans, the
        kept analyses (the plan's inputs). A change while the process was
        down (another process, a hand edit) shows here at the next start."""
        d = (self.app.env.get("ANALYSIS_STATE_DIR") or self.app.env.get("WOW_STATE_DIR") or "").strip()
        if not d:
            return ""
        root = Path(d)

        def digest(files: list[Path]) -> str:
            h = hashlib.sha256()
            for f in files:
                with contextlib.suppress(OSError):
                    st = f.stat()
                    h.update(f"{f.relative_to(root)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
            return h.hexdigest()[:16]

        # Three parts: what the analysis' facts read (the gear modes and PvP
        # toggles: FACT_INPUTS), the rest, then each character's plans. A kept
        # analysis written (every finding a run accepts) shapes the answers
        # that show findings, never the facts they are judged on. A plan is
        # one character's: it makes that character's answers stale, never
        # every character's (#652: one plan_session put all of them behind a
        # 3-minute rebuild).
        return (digest([root / f for f in FACT_INPUTS]) + "."
                + digest([root / "analysis.json", *sorted(root.glob("chars/*/analysis.json"))]) + "."
                + json.dumps(self._plans_digest(root / "plans.json"), sort_keys=True, separators=(",", ":")))

    def _plans_digest(self, f: Path) -> dict[str, str]:
        """{character: a digest of its kept plans} from plans.json, read
        again only when the file's size or time moved (every request reads
        the stamp)."""
        from wowstats import missing

        try:
            st = f.stat()
        except OSError:
            return {}
        sig = (st.st_size, st.st_mtime_ns)
        if self._plans_seen is not None and self._plans_seen[0] == sig:
            return self._plans_seen[1]
        try:
            plans = json.loads(f.read_text(encoding="utf-8")).get("plans") or {}
        except (OSError, ValueError, AttributeError):
            plans = {}
        out = {}
        if isinstance(plans, dict):
            for char, kept in plans.items():
                out[missing.norm(char)] = hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:16]
        self._plans_seen = (sig, out)
        return out

    def hide_now(self) -> str:
        """The names the view hides (the public view's page settings), as a
        digest: a change shapes every answer (the roster, who is built)."""
        hidden = getattr(self.app, "hidden", None)
        names = sorted(hidden()) if callable(hidden) else []
        return hashlib.sha256(json.dumps(names).encode()).hexdigest()[:16] if names else ""

    def stamp_now(self) -> tuple:
        """What a build starting now is built from (see `stamp`)."""
        return (self.app.generation(), self.inputs_now(), self.hide_now())

    def _stale(self, stamp: tuple | None, key: str | None, now: tuple) -> str | None:
        """Why an answer built from `stamp` can't be served now (a
        REBUILDING_LINES key), or None. The arrival counter: an upload
        /ingest said 200 to since (#239), unless the last build failed (the
        set in hand is served marked stale); the hidden names: every
        answer; the state files' choices: the answers they shape (CHOICE)."""
        if stamp is None:
            return "first"
        gen, inputs, hide = stamp
        if gen != now[0] and not self.error:
            return "new data"
        if hide != now[2]:
            return "changed"
        if key is not None and kind_of(key) == "facts":
            # The facts read the gear modes and toggles only: an analysis or a
            # plan written doesn't make them stale (a gear choice moves its file).
            if (inputs or "").split(".")[0] != (now[1] or "").split(".")[0]:
                return "changed"
            return None
        if key is not None and kind_of(key) not in CHOICE:
            return None
        if self.dirty:
            return "changed"  # a choice changed() since the last build started, file or not
        if inputs == now[1]:
            return None
        was, is_ = _inputs_parts(inputs), _inputs_parts(now[1])
        if was[:2] != is_[:2]:
            return "changed"
        char = char_of(key) if key is not None else ""
        if not char:  # the page as a whole, or an answer of the account's own: any character's plan
            return "changed" if was[2] != is_[2] else None
        return "changed" if was[2].get(char) != is_[2].get(char) else None

    def load(self) -> None:
        """The set the last build wrote, once per App, when it is still good
        (same release and prepared-data version, younger than MAX_AGE_S);
        else the file goes."""
        if self._read:
            return
        with self._lock:
            if self._read:
                return
            self._read = True
            p = self.path()
            if p is None or self.answers is not None or not released():
                return
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            ok = (isinstance(doc, dict) and doc.get("version") == self.version()
                  and isinstance(doc.get("answers"), dict) and isinstance(doc.get("mark"), list)
                  and 0 <= time.time() - float(doc.get("built_at") or 0) < MAX_AGE_S)
            if not ok:
                if isinstance(doc, dict) and isinstance(doc.get("answers"), dict):
                    self.dropped = "version"  # the placeholder says a new version is in
                with contextlib.suppress(OSError):
                    p.unlink()
                return
            self.answers = deduplicated(doc["answers"])
            self.mark = tuple(doc["mark"])
            self.built_at = float(doc["built_at"])
            self.checked_at = doc.get("checked_at") or ""
            self.until = float(doc.get("until") or math.inf)
            self.inputs = doc.get("inputs")
            self.gen = self.app.generation()
            self.hide = doc.get("hide") or ""
            self.stamp = (self.gen, self.inputs, self.hide)
            self.expected = len(self.answers)
            # Served now. The first check builds it again only when something
            # moved: the data (data_mark), what the answers read from the state
            # folder (inputs_now: a PvP toggle, a plan made while the process
            # was down), a change this process had not built yet (dirty).
            self.dirty = bool(doc.get("dirty"))
            self._cold = True
            if isinstance(doc.get("build_s"), (int, float)):
                self.build_s = float(doc["build_s"])  # what the page is told to expect
            # A choice made while the process was down: the stamp says which
            # answers it shapes (get), and the first check builds them again.

    def save(self) -> None:
        """The set, for the next start (load); its market answers are built
        again at the first check (market_at is 0 then). A write that fails
        leaves the old file or none, never half of one."""
        p = self.path()
        if p is None or self.answers is None:
            return
        doc = {"version": self.version(), "mark": list(self.mark or ()), "built_at": self.built_at,
               "checked_at": self.checked_at, "until": None if self.until == math.inf else self.until,
               "inputs": self.inputs, "hide": self.hide, "dirty": self.dirty, "build_s": self.build_s,
               "answers": self.answers}
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".answers-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(doc, f, separators=(",", ":"))
                os.replace(tmp, p)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        except OSError as e:
            log(f"the set wasn't written: {e!r}")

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
            if self.watched:
                WAKE.set()  # built from inputs that moved: the builder catches up now
            return None
        out = {**hit, "generated_at": self.checked_at or hit.get("generated_at")}
        if self.error:  # the detail stays in self.error, for the owner's overview (wowstats.admin)
            out.update(stale=True, error=self.public_error or "the data store didn't answer")
        return out

    def carried(self, key: str) -> dict | None:
        """The set in hand's fact pack for `key` as it was worked out (its own
        generated_at), for the build under way to keep: only when that
        build's trigger can't change a fact (FACTS_CARRIED_ON), the pack's
        stamp holds against what the build reads, and the stores answered."""
        b = self.build
        if (b is None or b.trigger not in FACTS_CARRIED_ON or kind_of(key) != "facts" or self.answers is None
                or self.error):
            return None
        hit = self.answers.get(key)
        return hit if hit is not None and self._stale(self.stamp, key, b.stamp) is None else None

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
        left = None
        if r["expected_s"]:
            left = r["expected_s"] - (time.time() - (self._since or time.time()))
        raise Rebuilding(r, 5 if left is None else int(min(10, max(2, left))))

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

    def changed(self, prefix: str = "") -> None:
        """Something the answers read besides the events changed (a plan was
        made, a gear choice saved): the answers it shapes are no longer
        served (their stamp says so: get), and the builder runs now.
        "plan:" (a plan saved): the plans file's own digest says whose
        answers it shapes (inputs_now), so only the builder is woken; any
        other change makes every answer a choice shapes wait (dirty)."""
        if prefix == "plan:":
            WAKE.set()
            return
        self.dirty = True
        if self.answers is not None:
            self.save()  # a restart before the rebuild never serves what it shapes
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
                "retry": bool(self.failed),
                "market": self.app.view == "full" and now - self.market_at >= MARKET_S}

    def check(self, now: float | None = None) -> str | None:
        """Rebuild when the data moved; returns why it did, or None."""
        before = self.built_at
        why = self._check(now)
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

    def _check(self, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        self.load()
        with self._lock:
            gen = self.app.generation()  # before the build's reads, like the cache's (ui.App._build)
            try:
                mark = self.app.data_mark(self.mark)
            except SourceError as e:
                self.error, self.public_error = str(e), public_error(e, "the answers' check")
                self.failed_at = now
                return None
            inputs, hide = self.inputs_now(), self.hide_now()
            due = self.due(now, mark, gen, inputs, hide)
            why = next((r for r, yes in due.items() if yes), None)
            if why is None:
                self.checked_at, self.error = iso(datetime.now(UTC)), None
                return None
            t0 = time.monotonic()
            stamp = (gen, inputs, hide)
            # Only the state files moved (a plan, a kept analysis): the build
            # starts with every answer of the set in hand they leave good, and
            # works out the others alone (#652: a plan is one character's
            # answers, not 3 minutes of everyone's). Anything else due with it
            # (the day, a window's edge, the market) builds it all.
            carry = (why == "changed" and not self.dirty and hide == self.hide and self.answers is not None
                     and not self.error and not any(due[r] for r in ("daily rebuild", "window", "market")))
            self.dirty = False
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
                    self.answers = deduplicated(self.app.page_answers(only="market:", keep=self.answers))
                elif why == "retry":
                    self.answers = deduplicated(self.app.page_answers(retry=self.failed, keep=self.answers))
                else:
                    b = Build(stamp, BUILD_LINE.get(why, "changed"), why)
                    if carry:
                        b.answers.update({k: v for k, v in self.answers.items()
                                          if self._stale(self.stamp, k, stamp) is None})
                    self.build = b  # one assignment: a new record
                    until = self.until if carry else math.inf  # a kept answer's window edge stays
                    with timebounds.windows() as edge:
                        answers = self.app.page_answers()
                    if gen != self.app.generation():
                        raise Superseded
                    self.answers = deduplicated(answers)
                    self.mark, self.built_at, self.gen, self.inputs, self.hide = mark, now, gen, inputs, hide
                    self.stamp, self.expected = stamp, len(self.answers)
                    self._since = None  # the next upload starts its own wait, even if nobody polled this set
                    self.build = None  # the set is in: served from here
                    # The next UTC day too: news' coming-up days and the other
                    # dated parts (data_mark carries the day).
                    self.until = min(edge[0], until, (now // 86400 + 1) * 86400)
            except Superseded:
                self.build, self.replacing, self.error = None, None, None
                WAKE.set()
                return why
            except Exception as e:
                # A store down mid-build (or a bug): the last set stays, marked
                # stale, and the page stops waiting for this build (rebuilding).
                self.error = str(e) if isinstance(e, SourceError) else repr(e)
                self.public_error = (public_error(e, f"the answers' build ({why})") if isinstance(e, SourceError)
                                     else "the answers' build failed; see the server's log")
                self.failed_at = now
                self.dirty = self.dirty or why == "changed"
                self.replacing, self.build = None, None
                log(f"{why}: kept the last answers: {e!r}")
                if not isinstance(e, SourceError):
                    raise
                return None
            self.market_at = now
            self.checked_at, self.error = iso(datetime.now(UTC)), None
            self.seconds = round(time.monotonic() - t0, 1)
            if why not in ("market", "retry"):
                self.build_s, self.replacing = self.seconds, None
                self.save()
                store_views()
                # The file save() just wrote is the set's size: no second serialization.
                p = self.path()
                try:
                    size = p.stat().st_size / 2**20 if p is not None else None
                except OSError:
                    size = None
                if size is None:
                    size = len(json.dumps(self.answers, separators=(",", ":"), default=str)) / 2**20
                log(f"{why}" + (f" ({', '.join(parts)})" if parts else "")
                    + f": {len(self.answers)} answers, {size:.1f} MiB, in {self.seconds} s"
                    + (f", {len(self.failed)} failed (retried at the next pass)" if self.failed else ""))
                # What the build worked with and let go goes back to the system
                # (glibc's malloc_trim; a no-op elsewhere), the set already served.
                from wowstats.analysis import budget

                budget.trim()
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


def start(apps, every: float = CHECK_S, chore=None) -> threading.Thread:
    """The builder: every `every` seconds (or when woken), each App that
    apps() lists, one after the other, so a process never builds two sets
    at once. From here every App of the process reads its set (BUILDER),
    before the first pass lists it."""
    global BUILDER
    BUILDER = True

    def loop():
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
                try:
                    app.prebuilt.check()
                except Exception as e:  # noqa: BLE001 - one person's bug doesn't stop the others
                    log(f"build failed: {e!r}")
            # Woken at the next window edge too, not up to CHECK_S after it.
            due = min((a.prebuilt.until for a in todo), default=math.inf) - time.time()
            WAKE.wait(max(1.0, min(every, due)))

    t = threading.Thread(target=loop, name="prebuilt", daemon=True)
    t.start()
    return t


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
    from wowstats.plan.facts import rested_after

    r = round(rested_after(b.get("then") or 0, b.get("xp_max"), max(0.0, now - float(b.get("at") or now)),
                           b.get("resting"), b.get("rule")))
    est = r if r else None
    return d if est == d["rested_estimate_xp"] else {**d, "rested_estimate_xp": est}


def _ages(x, now: float):
    """Every auction house "days ago" in `x` from its scan time (`seen_t`),
    and the words made from it: "seen today", "(yesterday)". A new object
    where something moved, `x` itself where nothing did."""
    from wowstats import ahsource, crafting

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
                if words is not None:  # the sentences made with it (gear.source_text, the Overview's moves)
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
    from wowstats import ahsource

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
    """What a request may do with one App's set: read an answer, never make
    one (the owner, 2026-12-01: "every time data is sent: we recompute, AND
    ONLY SERVE STATIC DATA"). It holds the set's read and miss and nothing
    else: no App, no store, no compute function. A miss is the placeholder
    while a build is due (Rebuilding), else NotBuilt naming the key
    (Prebuilt.miss)."""

    __slots__ = ("__get", "__miss", "__held")

    def __init__(self, s: Prebuilt):
        self.__get, self.__miss = s.get, s.miss
        self.__held = lambda key: (s.answers or {}).get(key)

    def held(self, key: str) -> dict | None:
        """The set in hand's answer, served or not (one being replaced): for
        what a rebuild doesn't change, a name the roster had."""
        return self.__held(key)

    def read(self, key: str) -> dict:
        """The answer, the clock's part applied at this request's time."""
        hit = self.__get(key)
        if hit is None:
            self.__miss(key)  # raises
            raise NotBuilt(key)
        return on_top(key, hit)
