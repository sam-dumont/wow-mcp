"""The play analysis for any driver: the server holds the run and judges.

No model runs on the server. The user's own MCP client drives a run lane
by lane (wow_forever_coach.analysis.passes, wow_forever_coach.analysis.lanes) through the
tools in wow_forever_coach.mcp.analysistools:

  brief()     the rules and the lane to do now: its question and the facts
              measured for it, computed once at the run's start (lanes.pack),
              a few KB a lane; then the synthesis (every lane distilled);
  sql()       one read-only SELECT on the character's prep database, paged;
  propose()   the judge: verify.check re-runs the finding's evidence (a lane's
              fact, a query_metric call or SQL), checks every number
              (placeholders bound to the result, declared constants,
              `expect`, `holds`) and the KB ids, then stores it in the
              character's analysis or refuses it with why;
  submit()    a lane (what the driver read in it, its findings), answered
              with the next lane, then the synthesis, checked in code: each
              clash's reconciling query runs, a merge stands only on a
              verified finding, nudges' verdicts go through
              keeping.feasible, the shared lines through verify.shareable;
  progress()  where the run stands and what to do next.

The run lives in ANALYSIS_STATE_DIR/chars/<char>/drive.json, the kept
analysis next to it (analysis.json). Game data only: the prep database,
never vm-wow.

One driver per run. A character has one run file, whoever drives: a
player's MCP client or the server's own runner (wow_forever_coach.mcp.auto),
which plays the same tools. The run's record names its driver (`driver`:
kind, via, since, last call), and the other kind is refused while the run
is held (SecondDriver, `holder`): the server's for as long as its runner
runs it (`serving`), a client's for ACTIVE_S after its last call. A run
nobody holds can be taken over: the take-over is written on the run
(`resumed`) and said to whoever goes on (`progress`), with what it keeps.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime

from wow_forever_coach import calltrace, eventcache, prebuilt, route
from wow_forever_coach.analysis import (
    definitions,
    kb,
    keeping,
    lanes,
    manifest,
    prep,
    routing,
    semantic,
    statefiles,
    synthesis,
    verify,
)
from wow_forever_coach.analysis.duck import ReadOnlyDuck
from wow_forever_coach.analysis.duckproc import Worker
from wow_forever_coach.analysis.keeping import feasible, keep, score
from wow_forever_coach.analysis.lanes import LANE_IDS, PREFIX
from wow_forever_coach.analysis.lineage import units
from wow_forever_coach.analysis.readable import TABLES
from wow_forever_coach.analysis.runner import current_level, finish, scoring_for, tables_of
from wow_forever_coach.analysis.served import names_mark
from wow_forever_coach.analysis.sql import QueryError, as_text_cut
from wow_forever_coach.analysis.statefiles import SCHEMA, STATE_FILE, awaits_analysis, char_dir, state_dir, writing
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.links import wowhead_url
from wow_forever_coach.money import price_text
from wow_forever_coach.stores import SourceError, tenant_of

from . import budget, passes

# Who drives the analysis: a player's MCP client unless the server's own
# runner (wow_forever_coach.mcp.auto) set it for its run. Kept on the run's
# record as `kind` ("client" or "server") and `driver`.
DRIVER: contextvars.ContextVar[dict | None] = contextvars.ContextVar("analysis_driver", default=None)
CLIENT_KINDS = ("client", "server")
# The MCP caller of this call, opaque (wow_forever_coach.mcp.server.caller_of), for the
# "run opened" line: a run's mcp_call lines join to it. None off the MCP.
CALLER: contextvars.ContextVar[str | None] = contextvars.ContextVar("analysis_caller", default=None)
# The lane a call belongs to, when lanes run at once: the server's runner
# (wow_forever_coach.mcp.auto: one conversation per lane, each in its own thread)
# or a client that names the lane on its calls (`lane`, lane_scope: one
# subagent per lane). Unset: the first open lane, as a client hands them in
# in order.
LANE: contextvars.ContextVar[str | None] = contextvars.ContextVar("analysis_lane", default=None)


class LaneRefused(LookupError):
    """A call for a lane that isn't open in the character's run (handed in,
    unknown, the run finished or another one), or for another lane than the
    conversation's: the message names the lane and why; nothing changed."""


@contextlib.contextmanager
def lane_scope(lane):
    """Around one call that names its lane (`lane` on the analysis tools):
    the call is that lane's (LANE), whichever lane comes first. No lane: the
    call is as it always was. Inside a lane already (the server's runner),
    another lane's name is refused."""
    lid = str(lane or "").strip()
    mine = LANE.get()
    if lid and mine and lid != mine:
        raise LaneRefused(f"this conversation is lane {mine}: its calls are lane {mine}'s, not lane {lid}'s")
    token = LANE.set(lid) if lid and not mine else None
    try:
        yield
    finally:
        if token is not None:
            LANE.reset(token)

# One database for a whole run, and few reads of the store. The upper bound:
# a build is replaced sooner when the character's events change (`mark`).
CACHE_S = 1800
# Open workspaces are bounded (load estimate for the lab, 2026-11-22: about 20
# characters on one 5 GiB pod, each workspace kept until a restart was 4-5 GB).
# One holds the prep in SQLite here plus a child process with its DuckDB copy
# (wow_forever_coach.analysis.duckproc): about 120 MB for the child's interpreter and
# DuckDB, the copy, and the SQLite build, plus what one query may add
# (duckproc.QUERY_MEMORY). How many fit is the memory budget's
# (wow_forever_coach.analysis.budget: the container's limit, less the process and the
# characters' copies; 6 without a limit). An idle one closes after 15
# minutes: a run's passes come back within that even on a slow local model,
# and a rebuild costs seconds.
WORKSPACES_MAX = budget.current()["workspaces"]  # ANALYSIS_WORKSPACES_MAX
WORKSPACE_IDLE_S = 900  # ANALYSIS_WORKSPACE_IDLE_S; 0: only the cap closes them
SWEEP_EVERY_S = 60
PAGE_CHARS = 12000
SQL_PAGE = 40
SQL_MAX_ROWS = 1000
SQL_CHARS = 6000
RUN_FILE = "drive.json"
# How long after its last call a client still holds its run. A client's run is
# paced by a person: its calls come seconds to minutes apart, and a chat that
# died is picked up by the next call. An hour covers that pause. Erring long costs
# nothing: the server's refresh of an analysis already hours of play old comes
# an hour later. Erring short costs the player the server's run on top of
# their own (2026-11-30: both drove one run, and the owner paid for the
# server's while running his own to avoid that).
ACTIVE_S = 3600
TOUCH_S = 60  # the driver's last call is written at most this often
# The runs the server's runner drives now, in this process (`serving`): the
# run file's path -> {via, since}. The MCP's calls are answered by this same
# process, so this is exact; a run file left claimed by a server run that died
# with its process is held by nobody.
_SERVING: dict[str, dict] = {}
_LOCK = threading.RLock()
_BUILD_LOCK = threading.Lock()  # bound concurrent cold builds without blocking health or warm reads
_WS: dict = {}
# The workspaces the current request opened (tools.call's scope, `holding`):
# none of them closes before the request ends.
_HELD: contextvars.ContextVar[list | None] = contextvars.ContextVar("analysis_held", default=None)
_limits = [WORKSPACES_MAX, WORKSPACE_IDLE_S]
_sweeper: list = []
# The judge's verdicts since the process started, for /healthz (health).
_FINDINGS = {"accepted": 0, "refused": 0}
# A refusal's message in the log is cut here, a finding's key too: the log
# names a finding, it never carries its sentences (the player's data).
MESSAGE_CHARS = 200
KEY_CHARS = 64


def say(event: str, what: str, **kw) -> None:
    """One line of a run's or a workspace's life (`analysis_run`,
    `analysis_workspace`; docs/mcp.md, "What the logs show"), said where the state
    changes. Counts, ids, keys and lengths; never a finding's text, a
    query or an answer. A keyword ending in _ (pass_) is written without it.
    stderr, like `analysis_recheck`: under `mcp-stdio`,
    stdout is the protocol's."""
    line = {"ts": round(time.time(), 3), "level": "info", "event": event, "component": "wow",
            "msg": f"analysis: {what}", "what": what, **{k.rstrip("_"): v for k, v in kw.items() if v is not None}}
    print(json.dumps(line, ensure_ascii=False, separators=(",", ":"), default=str), file=sys.stderr, flush=True)


class Workspace:
    """One character's prep database (in memory, read-only for drivers)."""

    def __init__(self, env: dict, char: str, store=None):
        from wow_forever_coach.analysis.runner import advice_for, prices_for
        from wow_forever_coach.plan.facts import store_for

        st = store_for(env, store)
        self.store = st
        self.char = prep.norm(char)
        # Before the read: an event landing in between makes the next
        # request build again, never keeps a build that lacks it. A store
        # that doesn't answer leaves it None: CACHE_S alone bounds this build.
        try:
            self.mark = mark(st, self.char)
        except SourceError:
            self.mark = None
        with eventcache.reading() as seen, eventcache.marking() as marks:
            rows = prep.source_events(st, st.stream, self.char)
        if not rows:
            raise LookupError(f"no events for {self.char}")
        # The newest event this build stands on: every answer read from it
        # says it (`as_of`, wow_forever_coach.mcp.tools.call), even when it's reused.
        self.as_of = eventcache.as_of(seen, self.char)
        self.kb = kb.shared(env)
        ref = route.reference()
        advice = advice_for(rows, self.char, env)
        self.catalog = prep.catalog_mark()  # read before the build: a catalog loaded meanwhile builds it once more
        stamp = marks.get(eventcache.norm_char(self.char))
        snapshot = (st.cache, stamp) if stamp and getattr(st, "use_cache", False) else None
        self.db = prep.build(rows, self.char, ref, map_sizes=self.kb.meta.get("ui_map"),
                             advice=advice, prices=prices_for(st, env, self.char), snapshot=snapshot, offer_first=True,
                             # Left for the next page build as long as this workspace may idle.
                             offer_s=_limits[1] or WORKSPACE_IDLE_S)
        # What this build was computed with: each finding judged here keeps its id.
        self.manifest = manifest.build(self.db, rows, self.kb, ref, scoring=scoring_for(advice))
        # play_sql, the judge and the semantic layer read a locked-down DuckDB
        # copy (wow_forever_coach.analysis.duck); the plan and the synthesis's checks
        # keep reading the SQLite build (self.db). The copy with the rows sits
        # in a child process with a memory cap (wow_forever_coach.analysis.duckproc),
        # so a query that builds a huge value takes down only that child; this
        # process keeps the empty tables to check and compile queries.
        from . import semantic
        from .duck import mirror, mirror_schema
        schema = mirror_schema(self.db, TABLES)
        self.duck = mirror(self.db, rows=False, schema=schema)
        self.worker = Worker(self.db, TABLES, views=semantic.prepare(self.duck),
                             keep_snapshot=len(rows) >= prep.DISK_HISTORY_ROWS, schema=schema)
        # play_sql and the judge read the views per grain (per_level...) and
        # the prep's tables; the model views (sem_*) stay query_metric's.
        readable = {*TABLES, *semantic.views()}
        self.ro = ReadOnlyDuck(self.duck, tables=readable, worker=self.worker)
        # A finding can cite the generated SQL of a metric, which reads a named semantic view.
        self.judge = ReadOnlyDuck(self.duck, tables=readable | semantic.VIEWS.keys(), worker=self.worker)
        self.metrics = ReadOnlyDuck(self.duck, tables=None, worker=self.worker)
        self._layer = None
        self._layer_lock = threading.Lock()
        self.tables = tables_of(self.db)[0]
        self.at = time.time()
        self.used = time.monotonic()
        self.users = 0  # requests holding it (`holding`)
        self._text: dict[str, str] = {}

    def text(self, name: str) -> str:
        if name not in self._text:
            self._text[name] = {"schema": self._schema}[name]()
        return self._text[name]

    def _schema(self) -> str:
        """The governed views per grain first, then the prep's tables as the
        fallback for what no view has (owner, 2026-11-22: "use the semantic
        model all the time")."""
        return (semantic.views_text() + "\n\n# Raw tables (fallback: read a view above when it has the "
                "column)\n\n" + prep.schema_text(self.db))

    def layer(self):
        """The semantic layer compiled against this copy (once, on first use)."""
        with self._layer_lock:
            if self._layer is None:
                self._layer = semantic.Layer(self.duck)
            return self._layer

    def kb_has(self, i: str) -> bool:
        return not self.kb.get([i])[0].get("missing")


def mark(store, char: str) -> int | None:
    """Which snapshot of the character's events the store's event cache
    holds (wow_forever_coach.eventcache.EventCache.mark: it moves when the hourly
    counts do); None for a store that reads without the cache."""
    if not getattr(store, "use_cache", False):
        return None
    return store.cache.mark(char)


def _outdated(w: Workspace) -> bool:
    """The character's events changed since `w` was built: the page already
    shows them (it reads the same cache), so the analysis must too. Or the
    item catalog its item_values were read from did (prep.catalog_mark)."""
    if prep.catalog_mark() != w.catalog:
        return True
    if w.mark is None:
        return False
    try:
        return mark(w.store, w.char) != w.mark
    except SourceError:  # the store didn't answer: a rebuild couldn't read either; CACHE_S still bounds it
        return False


def _ws_key(env: dict, char: str, store=None) -> tuple:
    """A workspace's key: the character, the tenant, and the store its events
    come from. A workspace is one store's snapshot, and its freshness is read
    from that store (_outdated): a call on another store (another URL, archive
    or stream) never answers from it."""
    where = tuple(getattr(store, k, None) for k in ("vl_url", "vl_archive_url", "logs_filter"))
    return (tenant_of(env, store), where, char.lower())


def held_workspace(env: dict, char: str, store) -> Workspace | None:
    """The matching workspace already pinned by this request, without opening one."""
    held = _HELD.get()
    if not held:
        return None
    with _LOCK:
        current = _WS.get(_ws_key(env, char, store))
        return current if any(w is current for w in held) else None


def workspace(env: dict, char: str, store=None) -> Workspace:
    """The character's workspace, built when none is open, the open one is
    older than CACHE_S, or the character's events changed since it was built
    (the event cache's mark). Inside `holding` it stays open until the
    request ends and is never swapped under it: the request keeps one
    snapshot, the next one gets the new data. Past the cap or idle, `sweep`
    closes it, and the next call builds it again from the same events: the
    same answers, only slower."""
    key = _ws_key(env, char, store)
    _limits[:] = read_limits(env)
    held = _HELD.get()

    def hold(w):
        w.used = time.monotonic()
        if held is not None and not any(x is w for x in held):
            held.append(w)
            w.users += 1
        return w

    def cached():
        with _LOCK:
            current = _WS.get(key)
            if current is None or time.time() - current.at > CACHE_S:
                return None
        # The store mark can take a network request. Check the actual candidate,
        # including one another builder published while this request waited.
        if not (held and any(x is current for x in held)) and _outdated(current):
            return None
        with _LOCK:
            return hold(current) if _WS.get(key) is current else None

    w = cached()
    calltrace.count("workspace_hit" if w is not None else "workspace_miss")
    if w is None:
        with calltrace.held(_BUILD_LOCK, "workspace_build_lock"):
            # Another caller may have finished this same workspace while we waited.
            w = cached()
            if w is None:
                # Short of the container's headroom for one more: the least
                # recently used close first, as past the cap (budget's docstring).
                from .duckproc import QUERY_MEMORY

                lack = budget.to_close(budget.workspace_cost(QUERY_MEMORY))
                if lack:
                    sweep(more=lack)
                t0 = time.monotonic()
                with calltrace.stage("workspace_build"):
                    w = Workspace(env, char, store)
                with _LOCK:
                    old = _WS.get(key)
                    _WS[key] = hold(w)
                    count = len(_WS)
                say("analysis_workspace", "opened", char=w.char, seconds=round(time.monotonic() - t0, 1),
                    tables=len(w.tables), replaces="older build" if old is not None else None, open=count)
                if old is not None:
                    _close(old, "replaced")
    sweep(keep=key)
    _start_sweeper()
    eventcache.note(w.char, w.as_of)
    return w


def warm(env: dict, char: str, store=None) -> bool:
    """The character's workspace is open and not past CACHE_S: the next call
    on it answers without a build. Reads nothing (the MCP's task decision,
    wow_forever_coach.mcp.tasks): a change in the events since is the call's to find."""
    with _LOCK:
        w = _WS.get(_ws_key(env, char, store))
    return w is not None and time.time() - w.at <= CACHE_S


def read_limits(env: dict) -> list[int]:
    """[the cap, the idle seconds]; ValueError on a value that isn't a whole number."""
    def num(name: str, raw, default: int, low: int) -> int:
        raw = str(raw or "").strip()
        try:
            return max(low, int(raw)) if raw else default
        except ValueError:
            raise ValueError(f"{name}={raw!r}: a whole number") from None

    return [num("ANALYSIS_WORKSPACES_MAX", env.get("ANALYSIS_WORKSPACES_MAX"), WORKSPACES_MAX, 1),
            num("ANALYSIS_WORKSPACE_IDLE_S", env.get("ANALYSIS_WORKSPACE_IDLE_S"), WORKSPACE_IDLE_S, 0)]


@contextlib.contextmanager
def holding():
    """One request's scope (tools.call): every workspace it opens stays open
    until it ends, whatever the cap or the idle time say meanwhile."""
    held: list = []
    token = _HELD.set(held)
    try:
        yield
    finally:
        _HELD.reset(token)
        with _LOCK:
            now = time.monotonic()
            for w in held:
                w.users -= 1
                w.used = now
            # One CACHE_S replaced while this request held it: nobody can ask for it again.
            orphans = [w for w in held if w.users <= 0 and not any(x is w for x in _WS.values())]
        for w in orphans:
            _close(w, "replaced")
        if held:
            sweep()


def _close(w: Workspace, why: str = "closed") -> None:
    """Its child process (the DuckDB copy with the rows) ends now when no
    request holds it; the rest goes with the last reference. A holder keeps
    working: its next query starts a new child."""
    if w.users <= 0:
        w.worker.close()
        say("analysis_workspace", "closed", char=w.char, why=why, open_s=round(time.time() - w.at),
            open=len(_WS))


def sweep(now: float | None = None, keep=None, more: int = 0) -> int:
    """Close the idle workspaces, then the least recently used past the cap,
    and `more` of them besides (the container short of headroom for a new
    one), never one a request holds (nor `keep`, the one just handed out).
    Returns how many it closed."""
    cap, idle = _limits
    with _LOCK:
        now = time.monotonic() if now is None else now
        free = sorted(((w.used, k) for k, w in _WS.items() if w.users <= 0 and k != keep), key=lambda x: x[0])
        gone = [k for used, k in free if idle and now - used > idle]
        over = max(len(_WS) - len(gone) - cap, more - len(gone))
        idled = set(gone)
        gone += [k for _, k in free if k not in gone][:max(0, over)]
        closing = [(_WS.pop(k), "idle" if k in idled else "cap") for k in gone]
    for w, why in closing:  # outside the lock: a query running on it finishes first
        _close(w, why)
    prep.drop_left(now)
    return len(closing)


def _start_sweeper() -> None:
    """A daemon thread that sweeps every SWEEP_EVERY_S: idle workspaces close
    even when nobody asks for another one."""
    with _LOCK:
        if _sweeper and _sweeper[0].is_alive():
            return

        def loop() -> None:
            while True:
                time.sleep(SWEEP_EVERY_S)
                with contextlib.suppress(Exception):  # a sweep that failed is tried again next time
                    sweep()

        t = threading.Thread(target=loop, name="analysis-sweep", daemon=True)
        _sweeper[:] = [t]
        t.start()


def health() -> dict:
    """For /healthz: counts only, no names."""
    with _LOCK:
        return {"analysis_workspaces": len(_WS), "analysis_workspaces_held": sum(w.users > 0 for w in _WS.values()),
                "analysis_workspaces_max": _limits[0],
                **{f"analysis_findings_{k}": n for k, n in _FINDINGS.items()}}


# ---------------------------------------------------------------- the run's state


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _run_path(env: dict, char: str):
    d = char_dir(env, char)
    return (d / RUN_FILE) if d else None


def _load_run(env: dict, char: str) -> dict | None:
    p = _run_path(env, char)
    if p is not None:
        with contextlib.suppress(OSError, ValueError):
            r = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(r, dict) and r.get("id") and not _old_passes(r):
                for k in DEAD:  # gone from the file at the next save
                    r.pop(k, None)
                return r
    return None


# A run's fields of the passes before the lanes and of the coverage they fed
# (the tables and columns its queries read): nothing reads them since the
# lanes, and a run file that still has them loses them when it is next saved.
DEAD = ("touched", "columns", "ask_next", "picks", "coverage_done")


def _old_passes(run: dict) -> bool:
    """A run of the passes before the lanes (survey, per-table lanes, picks):
    never resumed, never read. The next brief opens a new run over it, and
    its findings, judged then, are retired with the rest of the old ones
    when the first lanes run ends (a review: the owner's 30 Nov run
    sat after 3 of 31 lanes)."""
    return "questions" in run or run.get("pass") in ("survey", "pick", "coverage") or any(
        isinstance(x, dict) and "title" not in x for x in run.get("lanes") or [])


def _save_run(env: dict, char: str, run: dict) -> None:
    p = _run_path(env, char)
    if p is None:
        raise LookupError("the analysis is off here (ANALYSIS_STATE_DIR unset)")
    if "updated" not in run:  # its first save: the run starts to exist
        say("analysis_run", "run opened", run=run["id"], char=char, by=_me()["kind"], pass_=run["pass"],
            lanes=len(run["lanes"]), caller=CALLER.get())
    run["updated"] = _now()
    with writing(p.parent):
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".drive-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(run, f, ensure_ascii=False)
        os.replace(tmp, p)


class SecondDriver(LookupError):
    """The character's run is someone else's now: `holder` says whose, since
    when and where it is; the message is for the one refused."""

    def __init__(self, char: str, holder: dict):
        super().__init__(held_said(char, holder))
        self.char, self.holder = char, holder


WAIT = {"pass": "wait", "do": "Don't start or continue a run of your own. Tell the player the server is "
        "refreshing the analysis itself; when it is done (a few minutes), read play_analysis."}


def _me() -> dict:
    d = DRIVER.get() or {}
    return {"kind": d.get("kind") or "client", "via": d.get("via") or "client"}


def _age_s(at) -> float | None:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(at)).total_seconds()
    except (TypeError, ValueError):
        return None


def _when(at) -> str:
    return f"{str(at or '')[:16].replace('T', ' ')} UTC"


def _where(run: dict | None, server: bool = False) -> str:
    """Where a run is, in words: "lane 3 of 10"; the server's runner, whose
    lanes go at once: "its lanes, 2 of 10 handed in"."""
    p = (run or {}).get("pass")
    if p == "lanes" and run.get("lanes"):
        done = sum(1 for x in run["lanes"] if x.get("done"))
        if server:
            return f"its lanes, {done} of {len(run['lanes'])} handed in"
        return f"lane {min(done + 1, len(run['lanes']))} of {len(run['lanes'])}"
    return {"synthesis": "the synthesis"}.get(p, "its start")


def _last(run: dict) -> str | None:
    """The run's last call by its driver; a run from before drivers were
    recorded, or one a stray query opened, has its last write."""
    return (run.get("driver") or {}).get("last") or run.get("updated") or run.get("started")


def _stale(run: dict) -> bool:
    idle = _age_s(_last(run))
    return idle is not None and idle >= ACTIVE_S


def _holder(env: dict, char: str, run: dict | None) -> dict | None:
    p = _run_path(env, char)
    live = _SERVING.get(str(p)) if p is not None else None
    d = (run or {}).get("driver") or {}
    if live is not None:
        # Until its first call the file still holds the run it found.
        return {"by": "server", **live, "at": _where(run if d.get("kind") == "server" else None, server=True)}
    if run and run.get("pass") != "done" and d.get("kind") == "client" and not _stale(run):
        return {"by": "client", "via": "client", "since": d.get("since"), "last": d.get("last"), "at": _where(run)}
    return None


def holder(env: dict, char: str) -> dict | None:
    """Who drives the character's run now: {by: "server" or "client", via,
    since, at: where it is, last: a client's last call}. None: nobody (no
    open run, or one whose client hasn't called for ACTIVE_S)."""
    c = prep.norm(char)
    return _holder(env, c, _load_run(env, c))  # no lock: a read, and a query may hold it for seconds


def held_said(char: str, h: dict) -> str:
    """The holder in words, for the one it keeps out: a client's call while
    the server runs (a tool answer), or the server's own run while a client
    drives (a reason after "Not now:", so no capital and no full stop)."""
    if h["by"] == "server":
        what = "the refresh asked from the full page" if h.get("via") == "page" else "its automatic refresh"
        return (f"The server is running {char}'s analysis itself ({what}, started {_when(h.get('since'))}, now at "
                f"{h['at']}). A run has one driver: this call was refused and changed nothing. Don't start or "
                "continue a run of your own: wait for the server's (a few minutes), then read play_analysis.")
    return (f"your assistant is running {char}'s analysis (at {h['at']}, last call {_when(h.get('last'))}); the "
            f"server's own run waits until {ACTIVE_S // 60} min after its last call")


def _only_driver(env: dict, char: str, run: dict | None) -> None:
    """Refuses the caller when the other kind of driver holds the run."""
    h = _holder(env, char, run)
    if h is not None and h["by"] != _me()["kind"]:
        raise SecondDriver(char, h)


def _gate(env: dict, char: str) -> None:
    """Before a driving call does any work (a workspace to build, a finding
    to judge): SecondDriver when the run is the other kind's. No lock:
    `current` checks again under it before any write."""
    c = prep.norm(char)
    _only_driver(env, c, _load_run(env, c))


@contextlib.contextmanager
def serving(env: dict, char: str, via: str = "auto"):
    """Around the server's own run of one character: it holds the run from
    here to its end, whatever the file says, and every client call that
    drives it is refused meanwhile. SecondDriver, before anything is spent,
    when a client holds the run (or another server run does)."""
    c = prep.norm(char)
    p = _run_path(env, c)
    with _LOCK:
        h = _holder(env, c, _load_run(env, c))
        if h is not None:
            raise SecondDriver(c, h)
        if p is not None:
            _SERVING[str(p)] = {"via": via, "since": _now()}
    try:
        yield
    finally:
        with _LOCK:
            _SERVING.pop(str(p), None)


def _kept(run: dict) -> dict | None:
    """What going on with an open run keeps, None when nothing was handed in."""
    if not (run.get("submits") or run.get("verified")):
        return None
    return {"lanes": len(run["lanes"]), "lanes_done": sum(1 for x in run["lanes"] if x.get("done")),
            "findings": len(run["verified"])}


def _taken_over(run: dict) -> bool:
    """The caller going on with this run would not be continuing its own
    work in progress: it has no driver on record, another kind's, or sat
    for ACTIVE_S."""
    d = run.get("driver") or {}
    return d.get("kind") != _me()["kind"] or _stale(run)


def _resume_said(run: dict) -> str | None:
    """For whoever is about to go on with a run that sat, or was someone
    else's: never resumed as if it were fresh."""
    if run.get("pass") == "done" or not _taken_over(run):
        return None
    who = {"client": "an assistant", "server": "the server"}.get((run.get("driver") or {}).get("kind"),
                                                                 "a driver that isn't on record")
    head = f"This run was opened on {_when(run.get('started'))} by {who}, last call {_when(_last(run))}"
    k = _kept(run)
    if k is None:  # `current` drops it for a new one once it sat; before that there is nothing to say
        return f"{head}, and nothing was handed in: analysis_brief opens a new run in its place." if _stale(run) \
            else None
    return (f"{head}. Going on resumes it: it keeps the {k['lanes_done']} of {k['lanes']} lanes handed in and "
            f"its {k['findings']} verified findings, judged on the data of then. analysis_brief(restart=true) "
            "starts a new run instead.")


def _claim(run: dict, char: str) -> bool:
    """The caller is the run's driver from here, and this is its last call.
    A take-over of a run with work in it is written on the run (`resumed`).
    True when the record changed. Call with _LOCK held, after _only_driver."""
    me, now, d = _me(), _now(), run.get("driver") or {}
    if _taken_over(run):
        if _kept(run):
            run.setdefault("resumed", []).append({"at": now, "by": me["kind"], "from": d.get("kind"),
                                                  "idle_s": round(_age_s(_last(run)) or 0), "kept": _kept(run)})
            say("analysis_run", "run resumed", run=run["id"], char=char, by=me["kind"], from_=d.get("kind"),
                idle_s=run["resumed"][-1]["idle_s"], pass_=run["pass"])
        run["driver"] = {**me, "since": now, "last": now}
        return True
    idle = _age_s(d.get("last"))
    if idle is None or idle >= TOUCH_S:
        d["last"] = now
        return True
    return False


def _tally(run: dict) -> dict:
    """A run's counts for the log: queries, findings proposed, accepted
    (distinct keys the judge kept), refusals still standing, its age."""
    return {"queries": run["queries"], "proposed": run["proposed"], "accepted": len(run["verified"]),
            "refused": len(_refusals(run)), "seconds": round(_age_s(run.get("started")) or 0)}


def _judged(run: dict, char: str, finding, got: dict | None, why: str) -> None:
    """One verdict of the judge, counted and logged: the key, the pass and
    lane it came in, the lengths of its words; a refusal's message as the
    model got it, cut. Never the finding's sentences."""
    outcome = "accepted" if got is not None else "refused"
    with _LOCK:
        _FINDINGS[outcome] += 1
    f = finding if isinstance(finding, dict) else {}
    lane = _lane_now(run) if run["pass"] == "lanes" else None
    say("analysis_run", f"finding {outcome}", run=run["id"], char=char, pass_=run["pass"], lane=lane,
        key=str((got or f).get("key") or "")[:KEY_CHARS] or None,
        title_chars=len(str(f.get("title") or "")), claim_chars=len(str(f.get("claim") or "")),
        message=why[:MESSAGE_CHARS] if got is None else None)


def _new_run(goals: str, only: list[str] | None = None) -> dict:
    return {"id": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"), "started": _now(), "goals": goals,
            "pass": "lanes", "lanes": [], "submits": 0, "queries": 0, "lane_queries": 0, "kb_calls": 0,
            "proposed": 0, "verified": {}, "new_keys": [], "refused": [], **({"only": only} if only else {})}


def only_lanes(lanes) -> list[str] | None:
    """The lanes a focused run holds, as asked (`lanes` on analysis_brief):
    known ids, each once, in the order given. ValueError on an unknown id."""
    if not lanes:
        return None
    asked = [str(x).strip() for x in (lanes if isinstance(lanes, list | tuple) else [lanes])]
    bad = [x for x in asked if x not in LANE_IDS]
    if bad:
        raise ValueError(f"no lane {', '.join(map(repr, bad))}: the lanes are {', '.join(LANE_IDS)}")
    return list(dict.fromkeys(asked))


def _goals(env: dict, char: str, given: str | None) -> str:
    g = (given or "").strip()[:600]
    return g or str(statefiles.load_state(env, char).get("goals") or "")


def goals_now(env: dict, char: str) -> str:
    """The goals a run started now would have: the character's last ones."""
    return _goals(env, prep.norm(char), None)


def _keep_goals(env: dict, char: str, goals: str) -> None:
    """The player's words stay with the character for the next runs."""
    state = statefiles.load_state(env, char)
    if state.get("goals") != goals:
        statefiles.save_state(env, char, {"schema": SCHEMA, "char": char, "findings": {}, **state, "goals": goals})


def current(env: dict, char: str, goals: str | None = None, restart: bool = False,
            only: list[str] | None = None) -> dict:
    """The caller's run: the open one, or a new one (none yet, the last one
    finished, `restart`, or the open one sat for ACTIVE_S with nothing
    handed in). The caller drives it from here (_claim); SecondDriver when
    the other kind of driver holds it. Goals given now replace the run's
    and the character's. A lane's call (LANE) never opens a run: its lane
    is in the open one or nowhere (LaneRefused). `only`: the lanes of a
    focused run, for a new run; the open run covering others is a
    ValueError naming restart."""
    with _LOCK:
        run = _load_run(env, char)
        _only_driver(env, char, run)
        fresh = run is None or restart or run.get("pass") == "done" or (_stale(run) and not _kept(run))
        if only and not fresh and (run.get("only") or None) != only:
            raise ValueError(f"the open run {run['id']} covers "
                             + (", ".join(run["only"]) if run.get("only") else "every lane")
                             + f", not only {', '.join(only)}: pass restart=true to start a run on those")
        if fresh and LANE.get():
            raise LaneRefused(f"lane {LANE.get()}: {char} has no open run to hand it in to"
                              + (" (restart is the whole run's, never a lane's)" if restart else
                                 " (the last one is finished, or sat an hour with nothing in it)")
                              + "; analysis_brief without a lane opens a new one")
        if goals and goals.strip():
            _keep_goals(env, char, goals.strip()[:600])
        changed = False
        if fresh:
            if run is not None and run.get("pass") != "done":
                say("analysis_run", "run left", run=run["id"], char=char, pass_=run["pass"],
                    why="restart" if restart else "sat idle", **_tally(run))
            run, changed = _new_run(_goals(env, char, goals), only), True
        elif goals and goals.strip() and goals.strip()[:600] != run.get("goals"):
            run["goals"], changed = goals.strip()[:600], True
        if _claim(run, char) or changed:
            _save_run(env, char, run)
        return run


def _open(env: dict, char: str) -> dict:
    """The open run or a new one, for a call that only counts in it (a
    query, a KB read): no driver claimed. Call with _LOCK held."""
    run = _load_run(env, char)
    return _new_run(_goals(env, char, None)) if run is None or run.get("pass") == "done" else run


def _counts(env: dict, char: str, run: dict) -> bool:
    """Whether the caller's query or KB read counts in this run: not in a
    run the other kind of driver holds (play_sql and query_metric answer
    any question, also while the server runs; its coverage is its own
    queries'). The driver's own is a call of its run, unless the run sat for
    ACTIVE_S: a stray query never makes an abandoned run look alive. Call
    with _LOCK held."""
    h = _holder(env, char, run)
    if h is not None and h["by"] != _me()["kind"]:
        return False
    d = run.get("driver") or {}
    if d.get("kind") == _me()["kind"] and not _stale(run):
        d["last"] = _now()
    return True


def _open_lanes(run: dict) -> list[dict]:
    return [ln for ln in run["lanes"] if not ln.get("done")]


def _lane_now(run: dict) -> str | None:
    """The lane this call is about: the one the call names (LANE: a client's
    `lane`, the server runner's conversation), else the first open one."""
    return LANE.get() or next((x["id"] for x in _open_lanes(run)), None)


def _lane_shut(run: dict, char: str, run_id: str | None = None) -> str | None:
    """Why this call's lane (LANE) can't be worked in this run, naming the
    lane; or why `run_id` (the run a lane's brief came from) isn't the
    character's open run. None: go on."""
    if run_id and run_id != run.get("id"):
        return (f"this call is for run {run_id}, and {char}'s open run is "
                f"{run.get('id')} (started {_when(run.get('started'))}): a lane of run {run_id} can't go into it")
    lid = LANE.get()
    if not lid:
        return None
    ln = next((x for x in run.get("lanes") or [] if x["id"] == lid), None)
    if ln is None:
        known = ", ".join(x["id"] for x in run["lanes"]) or "none yet"
        return f"no lane {lid!r} in run {run['id']}; its lanes: {known}"
    if ln.get("error"):
        return f"lane {lid} is reported missing in run {run['id']} ({ln['error']}): nothing more goes into it"
    if ln.get("done"):
        return (f"lane {lid} is handed in already in run {run['id']}: a lane is handed in once, and this call "
                "changed nothing")
    return None


def _in_lane_order(run: dict) -> None:
    """Once every lane is in: the findings of a run whose lanes came in at
    once (`at_once`) in the run's lane order, each lane's in the order it
    proposed them, whatever order the lanes arrived in. A run handed in lane
    by lane is in that order already."""
    if not run.get("at_once"):
        return
    pos = {x["id"]: i for i, x in enumerate(run["lanes"])}
    keys = sorted(run["verified"], key=lambda k: pos.get(run["verified"][k].get("lane"), len(pos)))
    run["verified"] = {k: run["verified"][k] for k in keys}
    new = set(run["new_keys"])
    run["new_keys"] = [k for k in keys if k in new]


class FactsPending(LookupError):
    """The character's facts aren't in the page's set right now: the builder
    is making them (new data, a choice changed), or their build failed and
    is retried at its next pass (`failed`: why, or "not built"). A run
    opens once they are in."""

    def __init__(self, why: str, failed: str = "", retry: int = 0):
        super().__init__(why)
        self.failed = failed
        self.retry = retry  # seconds until the builder may have them (a build under way), else 0


def stored_pack(env: dict, char: str) -> dict | None:
    """The fact pack the page builder stored for the character with the
    page's answers ({"pack", "hash"}: wow_forever_coach.ui.App.facts, prebuilt.facts),
    None when no builder makes this person's set (`wow-forever-coach mcp-stdio`, a
    script). FactsPending while it isn't servable: never worked out here."""
    try:
        got = prebuilt.facts(env, char)
    except prebuilt.Rebuilding as e:
        left = e.body.get("expected_s")
        raise FactsPending(
            f"the server is preparing {char}'s facts after new data or a changed setting"
            + (f" (the last build took about {prebuilt.about(left)})" if left else "")
            + f": call again in about {e.retry} s", retry=int(e.retry or 0)) from None
    except prebuilt.NotBuilt as e:
        raise FactsPending(f"{char}'s facts couldn't be prepared at the last build"
                           + (f" ({e.error})" if e.error else "") + "; the server tries again at its next pass "
                           f"(every {prebuilt.CHECK_S} s): call again then", e.error or "not built") from None
    return None if got is None else {"pack": got["pack"], "hash": got["hash"]}


def _with_lanes(env: dict, w: Workspace, run: dict) -> bool:
    """The run's lanes, from the facts the page builder stored for the
    character with the page's answers (stored_pack: once per data change),
    kept in the run from its start so every lane reads the same facts. Where
    no builder makes the person's set, worked out here from the workspace
    (lanes.pack, the same build). A lane whose facts failed is handed in
    already, with its error: one line in the synthesis, and the run goes on.
    True when the run changed."""
    if run.get("pack") is not None:
        return False
    t0 = time.monotonic()
    got = stored_pack(env, w.char)
    stored = got is not None
    if got is None:
        p = lanes.pack(w.db, w.layer(), w.metrics)
        got = {"pack": p, "hash": lanes.digest(p)}
    run["pack"], run["pack_hash"] = got["pack"], got["hash"]
    # The lanes the goals name first (routing); a focused run holds only the lanes it was opened on.
    picked = routing.order(run["pack"]["lanes"], run.get("goals"))
    if run.get("only"):
        picked = [ln for ln in picked if ln["id"] in run["only"]]
    run["lanes"] = [{"id": ln["id"], "title": ln["title"], "done": "error" in ln,
                     **({"error": ln["error"]} if "error" in ln else {})} for ln in picked]
    # The log names a failed lane and its error's kind, never the error's words (they may quote data).
    say("analysis_run", "lanes computed", run=run["id"], char=w.char, seconds=round(time.monotonic() - t0, 1),
        lanes=len(run["lanes"]), failed=[x["id"] for x in run["lanes"] if x.get("error")] or None,
        pack=run["pack_hash"], stored=stored)
    if not _open_lanes(run):
        run["pass"] = "synthesis"
    else:
        _lane_opened(run, w.char)
    return True


def _lane_opened(run: dict, char: str) -> None:
    lid = _open_lanes(run)[0]["id"]
    say("analysis_run", "lane opened", run=run["id"], char=char, lane=lid,
        facts=len(_pack_lane(run, lid).get("facts") or []), lanes_left=len(_open_lanes(run)))


def _pack_lane(run: dict, lid: str) -> dict:
    return next(ln for ln in run["pack"]["lanes"] if ln["id"] == lid)


def _share_said(run: dict, lid: str) -> str:
    ln = next((x for x in (run.get("pack") or {}).get("lanes") or [] if x["id"] == lid), {})
    if ln.get("share") is None:
        return ""
    pct = ln["share"] * 100
    return f", {pct:.0f}% of the {ln['window']}" if pct >= 1 else f", under 1% of the {ln['window']}"


def shared(goals: str | None) -> dict:
    """What every conversation of a run reads first, besides its own part:
    the analysis' intro, the player's goals, the finding rules and shapes."""
    return {"intro": passes.INTRO, "goals": goals or passes.GOALS_UNKNOWN, "finding_rules": passes.FINDING_RULES,
            "finding_shape": passes.FINDING, "lane_answer_shape": passes.LANE_SCHEMA}


TASK_SAID = 'the first lane\'s, unchanged: analysis_brief(section="lane") gives it again'


def lane_brief(run: dict | None, lid: str | None, data: dict | None = None, rules: bool = True,
               task_said: bool = False) -> dict:
    """One lane as the driver reads it: its part of the facts (lane_data,
    or `data` in its place: auto.judge_key's stand-in) and the task. A lane
    in a conversation of its own carries the rules in force; the lanes of
    one chat don't (`rules` False): its start section gave them once. `task_said`: the chat already read the
    task with its first lane (analysis_submit's next lane), so it is named, not re-sent."""
    return fit_rules({**(lane_data(run, lid, rules) if data is None else data),
                      "task": TASK_SAID if task_said else passes.LANE_TASK})


# Bytes of one lane's brief as JSON, the text one lane sends a model: the owner's decision of 2026-12-02
# (tests/analysis/test_lanes.py checks it on the demo for every class).
LANE_MAX = 8000
# Characters of one tool result the server's own analysis runner passes to its model (wow_forever_coach.mcp.auto cuts
# there, since the runner came in on 2026-11-21); the start brief is held under it, rules in force cut first.
RESULT_CHARS = 40_000


def _bytes(x) -> int:
    return len(json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str))


def _chars(x) -> int:
    """Characters of `x` as JSON with non-ASCII escaped: never fewer than any client's own serialization."""
    return len(json.dumps(x, default=str))


def fit_rules(brief: dict, most: int = LANE_MAX, size=_bytes) -> dict:
    """The brief under `most` bytes by its rules in force: the furthest of those coming leave first, counted
    under `not_here.later`, then the oldest in force, counted under `not_here.older` (the synthesis' full block
    applies them all): a lane judges play under the rules in force. The list grows with every hotfix, and each
    lane that crossed the budget was patched by hand (7 Dec: by mechanic; 11 Dec: by subject; 12 Dec: three
    raid-loot notes put a shaman's gear lane at 8,027 bytes); on 16 Dec 2026 the Paladin healing changes, still
    coming at the demo's clock, put a gold lane at 8,077 bytes, and only the rules in force could be cut.
    Past every rule, the facts' rows go (fit_facts). Each cut is measured with the counts it adds: on 17 Dec
    2026 a shaman's route lane fitted at 7,997 bytes before its `later` count and went out at 8,007. The start
    brief goes through here too, under RESULT_CHARS by `size` _chars: on 18 Dec 2026 the official changes
    announced for later put it at 40,748 characters, 15,916 of them `coming`."""
    if size(brief) <= most:
        return brief
    return fit_facts(_fit_rules_only(brief, most, size), most, size)


def fit_facts(brief: dict, most: int = LANE_MAX, size=_bytes) -> dict:
    """The brief under `most` by its facts' rows, once its rules in force are cut as far as they go: the last
    fact loses its last row first (a lane lists its facts and each fact its rows most telling first), down to
    one row a fact, then the fact before it. Each fact cut says `rows_left_out`, counted in the budget; its
    `query` reads them all. The facts grow with the data (more sources, more fights): a lane's brief past the
    budget had only its rules to give until 18 Dec 2026."""
    facts = brief.get("facts")
    if size(brief) <= most or not isinstance(facts, list):
        return brief
    facts = [dict(f) for f in facts]
    out = {**brief, "facts": facts}
    for f in reversed(facts):
        if not isinstance(f.get("rows"), list):
            continue
        f["rows"] = list(f["rows"])
        while len(f["rows"]) > 1 and size(out) > most:
            f["rows"].pop()
            f["rows_left_out"] = f.get("rows_left_out", 0) + 1
        if size(out) <= most:
            break
    return out


def _fit_rules_only(brief: dict, most: int, size) -> dict:
    r = brief.get("rules_in_force")
    if not r:
        return brief
    parts = {part: [dict(d) for d in r.get(part) or []] for part in ("rules", "coming")}
    dropped = {"rules": 0, "coming": 0}

    def now() -> dict:
        left = dict(r.get("not_here") or {})
        if dropped["rules"] or not dropped["coming"]:
            left["older"] = left.get("older", 0) + dropped["rules"]
        if dropped["coming"]:
            left["later"] = left.get("later", 0) + dropped["coming"]
        return {**r, **{p: d for p, d in parts.items() if p == "rules" or p in r}, "not_here": left}

    for part in ("coming", "rules"):  # the furthest coming, then the oldest in force (both: last in the list)
        days = parts[part]
        while days and size({**brief, "rules_in_force": now()}) > most:
            d = days[-1]
            key = next((k for k in ("effects", "pve_only", "pvp_only") if d.get(k)), None)
            if key is None:
                days.pop()
                continue
            d[key] = d[key][:-1]
            dropped[part] += 1
            if not d[key]:
                del d[key]
            if not any(d.get(k) for k in ("effects", "pve_only", "pvp_only")):
                days.pop()
    return {**brief, "rules_in_force": now()}


# The balance mechanics (wow_forever_coach.balance.MECHANICS) each lane's question turns on. A lane carries the
# changes on these; the synthesis carries every one. A change with no mechanic (`other`) goes by its
# subject: on a class's own kit (a talent, a spell) to the lanes on the character's fights (`other`), on
# the world (a boss, a dungeon's loot, a world buff: balance.row's `world`) to the world's lanes (`world`).
# Before the mechanics, each lane carried every change for the class (Alterac Valley's Honor in
# kill_speed: a druid's lane at 8,298 bytes on 7 Dec 2026, against LANE_MAX 8,000); before the subject,
# each hotfix to a boss or a dungeon went to every lane (a hunter's kill_speed at 8,049 on 11 Dec 2026).
_FIGHT = ("damage", "crit", "procs", "cooldowns", "talents", "pets", "mana", "enemy_health", "other")
_RISK = ("health", "healing", "armor", "enemy_damage", "enemy_health", "crowd_control", "pets", "other")
LANE_MECHANICS = {
    "kill_speed": _FIGHT,
    "pulls": tuple(dict.fromkeys(_FIGHT + _RISK)),
    "deaths": _RISK,
    "gear": ("damage", "crit", "procs", "armor", "health", "healing", "mana", "other", "world"),
    "talents": _FIGHT + ("healing", "armor"),
    "route": ("enemy_damage", "enemy_health", "health", "healing", "mana", "reputation", "lockouts", "world"),
    "zones": ("enemy_damage", "enemy_health", "reputation", "world"),
    "dungeons": ("enemy_damage", "enemy_health", "lockouts", "reputation", "honor", "world"),
    "sessions": ("lockouts", "honor", "reputation", "world"),
    "gold": ("mana", "healing", "health", "reputation", "honor", "world"),
}


def lane_rules(rules: dict | None, lid: str | None = None) -> dict | None:
    """The rules in force, and those coming, as each lane reads them: every
    change's effect (it states the numbers), grouped by its day (a coming
    day only in words, `when`), a change for one mode only under `pve_only`
    / `pvp_only`; the old -> new values and the sources stay in the
    synthesis' full block. Every lane is a conversation of its own, so
    each carries them, and the list grows with every hotfix: lane `lid`
    keeps the changes on its mechanics (LANE_MECHANICS) and counts the
    others under `not_here` (the synthesis applies them). What to do with
    them is said once, in the intro every lane reads (passes.INTRO), so the
    block's `how` stays out."""
    if not rules:
        return None
    keep = LANE_MECHANICS.get(lid or "")
    left: dict[str, int] = {}

    def mine(r: dict) -> bool:
        on = "world" if r.get("world") else r.get("mechanic")
        if keep is None or on in keep:
            return True
        left[on] = left.get(on, 0) + 1
        return False

    def by_day(rows: list[dict]) -> list[dict]:
        days: dict[str, dict] = {}
        for r in rows:
            # A coming day is said in words (its year when not this one): the ISO date would say it twice.
            d = days.setdefault(r["date"], {"when": r["when"]} if r.get("when") else {"date": r["date"]})
            d.setdefault(f"{r['mode']}_only" if r.get("mode") else "effects", []).append(r["effect"])
        return list(days.values())

    parts = {part: [r for r in rules.get(part) or [] if mine(r)] for part in ("rules", "coming")}
    return {**{k: v for k, v in rules.items() if k not in ("rules", "coming", "how")},
            **{part: by_day(rows) for part, rows in parts.items() if part == "rules" or rows},
            **({"not_here": dict(sorted(left.items()))} if left else {})}


def lane_data(run: dict, lid: str, rules: bool = True) -> dict:
    """A lane's part of the fact pack: its question, the time at stake, its
    facts. Everything here is the pack's (its hash covers it)."""
    ln = _pack_lane(run, lid)
    order = [x["id"] for x in run["lanes"]]
    stake = ({"stake": {"seconds": ln["stake_s"], "of": ln["stake"],
                        **({"share": ln["share"], "window_s": ln["window_s"], "window": ln["window"]}
                           if ln.get("share") is not None else {})}} if ln.get("stake_s")
             else {"stake": {"unknown": ln.get("stake_unknown")}})
    world = lane_state((run.get("pack") or {}).get("state"), lid) if rules else None
    rules = lane_rules((run.get("pack") or {}).get("rules_in_force"), lid) if rules else None
    return {"lane": lid, "title": ln["title"], "position": f"{order.index(lid) + 1} of {len(order)}",
            "question": ln["question"], **stake, **({"rules_in_force": rules} if rules else {}),
            **({"state": world} if world else {}), "facts": [lanes.compact(f) for f in ln.get("facts") or []]}


# The parts of the state block (wow_forever_coach.state) each lane reads, as paths:
# the whole block is the start's and the synthesis' (about 5 KB on the demo),
# a lane's share is what its question turns on, under the lane budget.
LANE_STATE = {
    "kill_speed": ("pace.level",),
    "pulls": ("pace.level",),
    "deaths": ("pace.level", "calendar"),
    "gear": ("pace.level", "gold.purse_copper", "calendar"),
    "talents": ("pace.level", "unlocks.dual_spec", "calendar"),
    "route": ("pace", "calendar"),
    "zones": ("pace.level", "unlocks.flight_paths.known"),
    "dungeons": ("pace.level", "reputations.gates", "unlocks.attunements", "calendar"),
    "sessions": ("pace.hours_per_day", "pace.hours_per_day_basis", "pace.cap_lands"),
    "gold": ("gold", "professions", "unlocks.dual_spec", "unlocks.riding_rank", "calendar"),
}
# Parts whose words a model wrote from web pages: the block's untrusted note goes with them.
_WEB_TEXT = ("calendar", "reputations", "unlocks.dual_spec")


def lane_state(state: dict | None, lid: str) -> dict | None:
    """The lane's share of the state block (LANE_STATE), with the block's
    as_of and, when web text is in it, its untrusted note. What to do with
    it is said in the block's `how`, which the start and the synthesis
    carry; a lane of its own reads it here."""
    if not state or lid not in LANE_STATE:
        return None
    out: dict = {"as_of": state.get("as_of")}
    for path in LANE_STATE[lid]:
        keys = path.split(".")
        v = state
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        if v is None or v == []:
            continue
        at = out
        for k in keys[:-1]:
            at = at.setdefault(k, {})
        at[keys[-1]] = v
    if isinstance(out.get("calendar"), list):
        # The Call to Arms weeks (state.CTA_SRC) turn no lane's question: the whole block keeps
        # them for the start, the synthesis and the PvP answer. With them the route lane went 625 bytes
        # over the budget for a druid on the demo (7 Dec 2026).
        from wow_forever_coach.state import CTA_SRC

        days = [{**d, "events": [e for e in d.get("events") or []
                                 if not str(e.get("src") or "").startswith(CTA_SRC)]}
                for d in out["calendar"] if isinstance(d, dict)]
        out["calendar"] = [d for d in days if d["events"]]
        if not out["calendar"]:
            del out["calendar"]
    profs = (out.get("professions") or {}).get("professions")
    if isinstance(profs, list):
        # The skill that opens the next recipes, not their names (the professions tool lists them): the gold
        # lane went 516 bytes over the budget with the lists, for a druid, on the demo (6 Dec 2026).
        out["professions"] = {"src": "polestar sheet", "professions": [
            {**{k: v for k, v in p.items() if k not in ("src", "on", "next_recipes")},
             **({"next_recipes_at": p["next_recipes"].get("skill")} if isinstance(p.get("next_recipes"), dict)
                else {})} for p in profs]}
    if any(p.startswith(_WEB_TEXT) for p in LANE_STATE[lid]) and set(out) - {"as_of", "pace", "gold"}:
        out["untrusted_reference_data"] = state.get("untrusted_reference_data")
    return out if len(out) > 1 else None


def aggregate(run: dict, data: dict | None = None) -> dict:
    """The synthesis' part: what the lanes handed in (aggregate_data, or
    `data` in its place: auto.judge_key's stand-in), the goals, the task and
    the answer's shape."""
    # The plan section: its task and shape, and the computed numbers a dated prescription is made of
    # (synthesis.items, `plan_items`), which are the pack's: a stand-in (`data`) has none.
    items = {"plan_items": synthesis.items(run.get("pack") or {})} if data is None else {}
    return {**(aggregate_data(run) if data is None else data), "goals": run.get("goals") or None,
            "task": passes.SYNTH_TASK, "answer_shape": passes.SYNTH_SCHEMA,
            "plan": synthesis.section(run.get("goals")), **items}


def aggregate_data(run: dict) -> dict:
    """Every lane distilled for the synthesis: its question, the time at
    stake, the driver's read and the findings the judge kept from it
    (rendered), or the lane's error; never a lane's transcript."""
    out = []
    for x in run["lanes"]:
        ln = _pack_lane(run, x["id"])
        if x.get("error"):
            out.append({"lane": x["id"], "title": x["title"], "error": x["error"]})
            continue
        keys = list(dict.fromkeys([*(x.get("findings") or []),
                                   *(k for k, f in run["verified"].items() if f.get("lane") == x["id"])]))
        out.append({"lane": x["id"], "title": x["title"], "question": ln["question"],
                    **({"stake_s": ln["stake_s"], "stake": ln["stake"]} if ln.get("stake_s") else {}),
                    "read": x.get("read"),
                    "findings": [{k: v for k, v in run["verified"][key].items() if k in DISTILLED and v is not None}
                                 for key in keys if key in run["verified"]]})
    note = next((m for m in map(names_mark, run["verified"].values()) if m), {})
    # The rules in force and the character's state are the brief's start's, once for the chat: named, not re-sent.
    pack = run.get("pack") or {}
    said = [k for k in ("rules_in_force", "state") if pack.get(k)]
    return {**note, **({"see_brief": {"fields": said, "read": 'analysis_brief(section="start")'}} if said else {}),
            "lanes": out}


DISTILLED = ("key", "title", "text", "fact", "action", "observation")


def next_step(run: dict, lane: str | None = None) -> dict:
    """What the driver does now, in words and with what it needs; for a
    call that names its lane (`lane`), what that lane does now."""
    p = run["pass"]
    if lane:
        return _lane_next(run, lane)
    if run.get("stopped"):
        return {"pass": "done", "stopped": run["stopped"], "do": "No lane finished, so no synthesis ran and the "
                "page is as it was: tell the player why. analysis_brief opens a new run."}
    if p == "lanes":
        ln = _open_lanes(run)
        if not ln:
            return {"pass": "lane", "do": "Call analysis_brief: it brings the first lane."}
        first = ln[0]
        return {"pass": "lane", "lane": first["id"], "lanes_left": len(ln),
                "do": f"Judge lane {first['id']} ({first['title']}): propose its findings, then "
                      f"analysis_submit(pass=\"lane\", answer={{\"lane\": \"{first['id']}\", \"read\": ..., "
                      "\"findings\": [...]}) brings the next lane."}
    if p == "synthesis":
        return {"pass": "synthesis", "do": "Compare every lane's findings (the aggregate: analysis_brief section "
                "`synthesis`), reconcile, rank, write the nudges, then analysis_submit(pass=\"synthesis\")."}
    return {"pass": "done", "do": "The run is finished. Report to the player what was kept, the nudges and the "
            "refusals; a new run starts with analysis_brief(restart=true)."}


def _lane_next(run: dict, lane: str) -> dict:
    """The next step of one lane worked on its own (a subagent's, a
    conversation of the server's runner): its own work while it is open,
    then nothing more, and when every lane is in, the synthesis, which is
    the run's (called without a lane)."""
    left = [x["id"] for x in _open_lanes(run)]
    if run["pass"] == "lanes" and lane in left:
        return {"pass": "lane", "lane": lane, "lanes_left": len(left),
                "do": f"Judge lane {lane}: propose its findings with lane=\"{lane}\", then "
                      f"analysis_submit(pass=\"lane\", lane=\"{lane}\", answer={{\"lane\": \"{lane}\", "
                      "\"read\": ..., \"findings\": [...]}). That hand-in ends this lane's part."}
    if left:
        return {"pass": "lane", "lane": lane, "handed_in": True, "lanes_left": len(left), "open": left,
                "do": f"Lane {lane} is in: this lane's part is done. The run waits for {', '.join(left)}."}
    if run.get("stopped"):
        return {**next_step(run), "lane": lane, "handed_in": True, "lanes_left": 0}
    return {"pass": run["pass"] if run["pass"] != "lanes" else "lane", "lane": lane, "handed_in": True,
            "lanes_left": 0, "do": f"Lane {lane} is in, and every lane is: the synthesis is next, "
                                   "analysis_brief(section=\"synthesis\") without a lane."}


def run_files(env: dict, char: str) -> list:
    """The character's files a run writes: its kept analysis and the run's
    state, and the single file of 0.3.x that the first save removes. The
    server's runner puts them back when its run doesn't finish."""
    d = char_dir(env, char)
    return [d / STATE_FILE, d / RUN_FILE, state_dir(env) / STATE_FILE] if d else []


# ---------------------------------------------------------------- the brief


def _pages(text: str, size: int = PAGE_CHARS) -> list[str]:
    """Cut at headings and blank lines, a page at most `size` characters."""
    blocks, cur = [], []
    for line in text.split("\n"):
        if (line.startswith("## ") or not line.strip()) and cur:
            blocks.append("\n".join(cur))
            cur = []
        if line.strip() or cur:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    pages, page = [], ""
    for b in blocks:
        while len(b) > size:  # one block over a page: cut it
            if page:
                pages.append(page)
                page = ""
            pages.append(b[:size])
            b = b[size:]
        if page and len(page) + len(b) + 2 > size:
            pages.append(page)
            page = ""
        page = f"{page}\n\n{b}" if page else b
    if page:
        pages.append(page)
    return pages or [""]


def _paged(name: str, text: str, page: int) -> dict:
    ps = _pages(text)
    page = max(1, min(int(page or 1), len(ps)))
    out = {"section": name, "page": page, "pages": len(ps), "text": ps[page - 1]}
    if page < len(ps):
        out["next_page"] = f"analysis_brief(section=\"{name}\", page={page + 1})"
    return out


SECTIONS = {
    "start": "the procedure, the goals, the finding rules and the lane to do now (or the synthesis)",
    "lane": "the lane to do now: its question, the time at stake and its facts",
    "synthesis": "every lane distilled, the synthesis task and its answer shape",
    "schema": "every table and column play_sql reads, with their descriptions (paged; query_metric needs none)",
    "kb_facts": "the knowledge base's research facts on the character's own subjects, as a table (paged)",
}
KB_FACTS_PAGE = 36_000  # characters of kb_facts rows a page carries, under auto.RESULT_CHARS with its header


def kb_facts_pages(block: dict | None) -> list[dict]:
    """The research facts (wow_forever_coach.kbrows.block): its whole rows (the coming ones after, marked), then its
    index
    of the other lanes' subjects, cut into pages of at most KB_FACTS_PAGE characters of JSON, in order; each
    page {rows, index}, either one empty when the page has none."""
    rows = list((block or {}).get("rows") or []) + [[*r, "coming"] for r in (block or {}).get("coming") or []]
    items = [("rows", r) for r in rows] + [("index", r) for r in (block or {}).get("index") or []]
    pages: list[dict] = []
    cur: dict = {"rows": [], "index": []}
    used = 0
    for key, r in items:
        n = len(json.dumps(r, ensure_ascii=False, separators=(",", ":"))) + 1
        if (cur["rows"] or cur["index"]) and used + n > KB_FACTS_PAGE:
            pages.append(cur)
            cur, used = {"rows": [], "index": []}, 0
        cur[key].append(r)
        used += n
    return pages + ([cur] if cur["rows"] or cur["index"] else [])


def kb_facts_said(block: dict | None) -> dict | None:
    """What the start says of the research facts: who they are for, how to read them, how many, and the call
    that reads them (section kb_facts, paged)."""
    pages = kb_facts_pages(block)
    if not pages:
        return None
    # The pages carry untrusted_reference_data with the rows; the start only announces them.
    return {**{k: block[k] for k in ("for", "how", "columns", "index_columns") if k in block},
            "rows": len(block.get("rows") or []), **({"coming": len(block["coming"])} if block.get("coming") else {}),
            **({"index": len(block["index"])} if block.get("index") else {}),
            "pages": len(pages), "read": 'analysis_brief(section="kb_facts", page=1)',
            **({"subject": 'kb_get(subject="<an index subject id>")'} if block.get("index") else {})}


def brief(env: dict, char: str, section: str | None = "start", page: int = 1, goals: str | None = None,
          restart: bool = False, store=None, *, run_id: str | None = None, lanes=None) -> dict:
    """The brief's `section`. `lanes`: a focused run on those lanes only
    (a new run; the open one covering others asks for restart)."""
    lid = LANE.get()
    if lid and str(section or "lane").strip().lower() not in ("lane", "schema"):
        raise ValueError(f"with a lane, the brief is section lane (or schema): {section} is the whole run's, "
                         "asked without a lane")
    if lid and lanes:
        raise ValueError("lanes opens a focused run: the whole run's, asked without a lane")
    only = only_lanes(lanes)
    _gate(env, char)
    w = workspace(env, char, store)
    section = (section or ("lane" if lid else "start")).strip().lower()
    if section not in SECTIONS:
        raise ValueError(f"unknown section {section!r}: {', '.join(SECTIONS)}")
    with _LOCK:
        if lid and run_id and (shut := _lane_refusal(env, w.char, run_id)):
            raise LaneRefused(shut)
        run = current(env, w.char, goals, restart, only)
        if section == "schema":
            return {"char": w.char, **_paged(section, w.text(section), page)}
        if section == "kb_facts":
            from wow_forever_coach import kbrows

            block = (run.get("pack") or {}).get("kb_facts")
            pages = kb_facts_pages(block)
            if not pages:
                return {"char": w.char, "section": section, "kb_facts": None,
                        "why": "no research fact is on this character's subjects"}
            n = max(1, min(int(page or 1), len(pages)))
            return {"char": w.char, "section": section, "page": n, "pages": len(pages),
                    "kb_facts": {**({"columns": block.get("columns"), "rows": pages[n - 1]["rows"]}
                                    if pages[n - 1]["rows"] else {}),
                                 **({"index_columns": block.get("index_columns"),
                                     "index": kbrows.index_by_kind(pages[n - 1]["index"]),
                                     "subject": 'kb_get(subject="<id>")'} if pages[n - 1]["index"] else {})},
                    **({"next_page": f'analysis_brief(section="kb_facts", page={n + 1})'} if n < len(pages) else {})}
        if _with_lanes(env, w, run):
            _save_run(env, w.char, run)
        if lid:
            shut = _lane_shut(run, w.char, run_id)
            if shut:
                raise LaneRefused(shut)
            # One lane, whole, for a conversation of its own (a subagent): what
            # the server's runner gives each of its lanes, and the run it is of.
            return {"char": w.char, "run": run["id"], **shared(run.get("goals")), "lane": lane_brief(run, lid),
                    "next": next_step(run, lid)}
    now = _now_part(run)
    if section == "start":
        failed = [f"{x['id']}: {x['error']}" for x in run["lanes"] if x.get("error")]
        return fit_rules({"char": w.char, "run": {k: run[k] for k in ("id", "started", "pass", "resumed") if k in run},
                **shared(run.get("goals")), "procedure": passes.PROCEDURE,
                # The balance changes in force, once for the whole chat (its lanes don't repeat them).
                **({"rules_in_force": r} if (r := (run.get("pack") or {}).get("rules_in_force")) else {}),
                # The research facts on the character's own subjects (wow_forever_coach.kbrows), once for the chat.
                **({"kb_facts": f} if (f := kb_facts_said((run.get("pack") or {}).get("kb_facts"))) else {}),
                # The character's world and state today (wow_forever_coach.state), once for the whole chat too.
                **({"state": st} if (st := (run.get("pack") or {}).get("state")) else {}),
                # Why the order is what it is: each lane's time at stake as a share of the time its data covers.
                "lanes": [f"{x['id']}: {x['title']}" + _share_said(run, x["id"])
                          + (" (handed in)" if x.get("done") else "") for x in run["lanes"]],
                **({"failed_lanes": failed} if failed else {}),
                # The lanes the goals name, and the call that runs only them (routing).
                **({"routing": rt} if (rt := routing.said(run.get("goals"), [x["id"] for x in run["lanes"]]))
                   and not run.get("only") else {}),
                **({"focused_on": run["only"]} if run.get("only") else {}),
                "sections": {k: v for k, v in SECTIONS.items() if k != "start"}, **now, "next": next_step(run)},
                         RESULT_CHARS, _chars)
    if section == "lane" and run["pass"] != "lanes":
        return {"char": w.char, "why": f"the run is at {run['pass']}: no lane is open", "next": next_step(run)}
    if section == "synthesis" and run["pass"] != "synthesis":
        return {"char": w.char, "why": f"the run is at {run['pass']}: the synthesis comes after the last lane",
                "next": next_step(run)}
    return {"char": w.char, **now, "next": next_step(run)}


def _now_part(run: dict, task_said: bool = False) -> dict:
    """What the run is at, whole: the open lane's brief, or the aggregate."""
    if run["pass"] == "lanes" and _open_lanes(run):
        return {"lane": lane_brief(run, _open_lanes(run)[0]["id"], rules=False, task_said=task_said)}
    if run["pass"] == "synthesis":
        return {"synthesis": aggregate(run)}
    return {}


# A silence this long inside a level is a break worth naming beside its pace:
# the demo's evenings leave at most about a day between sessions.
BREAK_S = 3 * 86400
# Worn items listed against the spec they're scored for: built for someone
# else, or under this share of the slot's best.
WEAK_PCT = 25
# 6 since the BiS counts gear with no known source (2026-11-24): more worn
# items read under WEAK_PCT, and 8 of them pushed the brief's first page
# past what a small context takes. 5 since ForeverDB's sources (2026-11-24):
# each upgrade's source says where, how sure and the odds, twice as long
# as Polestar's; the rest are a query_metric call away (gear_fit's query).
# 4 since each quest source says what it takes (2026-11-25: the route's
# hand-in, the chain, the foe): five worn items went 146 bytes past the page.
FACTS_ROWS = 4


# The best upgrades listed under each worn item of gear_fit, wearable now.
UPGRADES_PER_SLOT = 3


# The upgrades on sale now, cheapest first: the brief's one line on the
# auction house points at it, the rest is a query away (owner, 2026-11-24:
# "which upgrades are cheapest on the AH" went unanswered).
AH_QUERY = {"metrics": ["ah_upgrade_price_copper", "ah_upgrade_gain", "ah_upgrade_gain_per_gold"],
            "group_by": ["item", "item_id", "slot", "effort_elsewhere"],
            "where": [{"dimension": "on_sale", "op": "=", "value": 1}], "order_by": ["ah_upgrade_price_copper"]}


def _num(v):
    """A whole number as an int (the prep's REAL columns: 17.0 -> 17)."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


# Among sources as easy as each other, the surest first: what is held, then
# a purchase or a hand-in, then a craft, then a chance; a rate seen in
# Forever before another's (owner, 2026-11-24).
KIND_ORDER = ("bags", "bank", "ah", "vendor", "quest", "craft", "reputation", "drop", "container", "pvp")


def _kind_rank(kind) -> int:
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


def _effort_rank(effort) -> int:
    return geartables.EFFORT.index(effort) if effort in geartables.EFFORT else len(geartables.EFFORT)


def gear_fit(layer, ro) -> tuple[str | None, list[dict], dict | None]:
    """The scored spec, the worn items that fit it least with their slots'
    best upgrades, and the upgrades' query_metric call (None when no item
    is listed), all from the semantic layer."""
    def ask(**q) -> list[dict]:
        got = semantic.run(layer, ro, {"limit": semantic.MAX_LIMIT, **q})
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    rows = ask(metrics=["worn_bis_pct"], group_by=["slot", "item_id", "item", "fit", "built_for", "scored_for"])
    spec = next((r["scored_for"] for r in rows if r["scored_for"]), None)
    order = {name: n for n, name in geartables.SLOT_NAMES.items()}
    weak = sorted((r for r in rows if r["fit"] in ("spec", "class")
                   or (r["worn_bis_pct"] is not None and r["worn_bis_pct"] < WEAK_PCT)),
                  # Built for someone else first (the wrong_spec_gear finding),
                  # then the furthest from the slot's best.
                  key=lambda r: (r["fit"] not in ("spec", "class"), r["worn_bis_pct"] is None,
                                 r["worn_bis_pct"] or 0, order.get(r["slot"], 99), r["item_id"]))[:FACTS_ROWS]
    # A worn item the scoring has no slot for can't be compared: no upgrades
    # to ask about (a sheet without the Recorder's history, 2026-11-23).
    slots = sorted({r["slot"] for r in weak if r["slot"] is not None})
    if not weak or not slots:
        return spec, [], None
    query = {"metrics": ["upgrade_gain", "upgrade_bis_pct", "upgrade_bis_pct_worn"],
             "group_by": ["slot", "item_id", "item", "fit"],
             "where": [{"dimension": "slot", "op": "in", "values": slots},
                       {"dimension": "rank_now", "op": "<=", "value": UPGRADES_PER_SLOT + 1}],
             "order_by": ["slot", "-upgrade_gain", "item_id"]}
    ups = ask(**query)
    where: dict[int, list[tuple]] = {}
    if ups:
        for r in ask(metrics=["upgrade_sources"],
                     group_by=["item_id", "effort", "source_kind", "source", "source_wowhead"],
                     where=[{"dimension": "item_id", "op": "in", "values": sorted({u["item_id"] for u in ups})}],
                     order_by=["item_id", "source"]):
            where.setdefault(r["item_id"], []).append((r["source"], r["source_wowhead"], r["effort"],
                                                       r["source_kind"]))
    by_slot: dict[str, list[dict]] = {}
    for u in ups:
        line = gearbis.gain_words({"slot_name": u["slot"], "gain": u["upgrade_gain"],
                                   "bis_pct": _num(u["upgrade_bis_pct"]),
                                   "bis_pct_worn": _num(u["upgrade_bis_pct_worn"])})
        # The easiest source only (geartables.EFFORT): every source of every
        # upgrade, in ForeverDB's longer words, took the brief past its size
        # (2026-11-24); upgrade_sources by item_id lists the others.
        src = sorted(where.get(u["item_id"]) or [], key=lambda x: (_effort_rank(x[2]), _kind_rank(x[3]),
                                                                  "seen in Forever" not in x[0], x[0]))
        by_slot.setdefault(u["slot"], []).append({
            "item": u["item"], "item_id": u["item_id"], "wowhead": wowhead_url("item", u["item_id"]),
            "gain_points": u["upgrade_gain"], "line": line, "fit": u["fit"],
            "where": [x[0] for x in src[:1]], "where_wowhead": [x[1] for x in src[:1]],
            "effort": src[0][2] if src else None})
    worn = []
    for r in weak:
        got = by_slot.get(r["slot"]) or []
        worn.append({"slot": r["slot"], "item": r["item"], "item_id": r["item_id"],
                     "wowhead": wowhead_url("item", r["item_id"]), "bis_pct": _num(r["worn_bis_pct"]),
                     "fit": r["fit"], "built_for": r["built_for"],
                     "upgrades": got[:UPGRADES_PER_SLOT] or "none wearable now in the gear advice",
                     "more": len(got) > UPGRADES_PER_SLOT})
    return spec, worn, query


# ---------------------------------------------------------------- SQL


def sql(env: dict, char: str, query: str, page: int = 1, page_size: int = SQL_PAGE, store=None,
        *, run_id: str | None = None) -> dict:
    w = workspace(env, char, store)
    size = max(1, min(int(page_size or SQL_PAGE), 60))
    page = max(1, int(page or 1))
    skip = (page - 1) * size
    if skip + size > SQL_MAX_ROWS:
        return {"error": f"past row {SQL_MAX_ROWS}: aggregate or add a WHERE instead of paging further"}
    with _LOCK:
        shut = _lane_refusal(env, w.char, run_id)
    if shut:
        return {"error": shut}
    # The query outside the run's lock: lanes at once wait for no one's query
    # but their own (their DuckDB child still runs one at a time).
    try:
        cols, rows, cut = w.ro.run(query, skip + size)
        err = None
    except QueryError as e:
        cols, rows, cut, err = [], [], False, str(e)
    read = _read_by(w.ro)
    with _LOCK:
        if run_id and (shut := _lane_refusal(env, w.char, run_id)):
            return {"error": shut}
        run = _count_query(env, w)
    if err is not None:
        return {"error": err}
    cols, got = with_gold(cols, rows[skip:], {c: {"unit": u} for c, u in units(query).items()})
    text, short = as_text_cut(cols, got, False, SQL_CHARS)
    out = {**names_note(read), "result": text, "page": page, "rows": len(got),
           "more": bool(cut) or short}
    if cut:
        out["next"] = f"play_sql with page={page + 1} (or aggregate)"
    if run["pass"] == "lanes":
        mine = next((x for x in run["lanes"] if x["id"] == LANE.get()), None) if LANE.get() else None
        out["lane_queries"] = int(mine.get("queries") or 0) if mine is not None else run["lane_queries"]
    return out


def names_note(read: set[str]) -> dict:
    """The `untrusted` field of an answer that may hold another player's
    name, as the People list's answers carry it (wow_forever_coach.mcp.tools
    OUTSIDER_NOTE): the query read a table with a name column
    (prep.NAME_COLUMNS), itself or under a view. By table, never by the
    columns its text names: a struct of the row, COLUMNS(...), a quoted or
    upper-case name or a JSON path returns a name without naming its column
    (a review). `read` is the engine's own account of the tables a
    query read: the runner's `last_read` (DuckDB's plan, SQLite's
    authorizer)."""
    from .semantic import reads

    return {"untrusted": prep.NAMES_NOTE} if (read | reads(read)) & set(prep.NAME_COLUMNS) else {}


def _read_by(runner) -> set[str]:
    """The tables this thread's last query on the runner read, by the
    engine's account (its plan)."""
    return set(getattr(runner, "last_read", ()) or ())


def _count_query(env: dict, w: Workspace) -> dict:
    """One query of the run, play_sql's or query_metric's: the run's count,
    and its lane's (the lane the call names, else the lane handed in next).
    Call with _LOCK held."""
    run = _open(env, w.char)
    if not _counts(env, w.char, run):
        return {"pass": None}
    run["queries"] += 1
    mine = next((x for x in run["lanes"] if x["id"] == LANE.get()), None) if LANE.get() else None
    if mine is not None:  # a lane named by the call counts its own queries
        mine["queries"] = int(mine.get("queries") or 0) + 1
    else:
        run["lane_queries"] += 1
    _save_run(env, w.char, run)
    return run


def _lane_refusal(env: dict, char: str, run_id: str | None = None) -> str | None:
    """Why the lane this call names can't take it (_lane_shut), None when
    the call names none or its lane is open. Call with _LOCK held."""
    if not LANE.get():
        return None
    run = _load_run(env, char)
    if run is None or run.get("pass") == "done":
        return (f"lane {LANE.get()}: {char} has no open run (the last one is finished); analysis_brief without "
                "a lane opens a new one")
    return _lane_shut(run, char, run_id)


def note_kb(env: dict, char: str) -> None:
    """A knowledge base call, for the run's coverage."""
    with _LOCK, contextlib.suppress(LookupError, OSError):
        run = _load_run(env, char)
        if run and run.get("pass") != "done" and _counts(env, char, run):
            run["kb_calls"] += 1
            _save_run(env, char, run)


# ---------------------------------------------------------------- the judge


def _store_finding(env: dict, w: Workspace, run: dict, got: dict) -> bool:

    now = _now()
    state = statefiles.load_state(env, w.char)
    kept = dict(state.get("findings") or {})
    # Judged under this build's definitions: a "to revalidate" mark from an
    # older build goes (keep replaces the finding with this one).
    # And tied to the semantic definitions its evidence reads, not the whole
    # semantic.yaml: an unrelated metric added later leaves it valid.
    got = {**got, "manifest": w.manifest["id"], "semantic_reads": definitions.of(got)}
    new = keep(kept, got, now, keeping.data_mark(w.db), w.as_of)
    kept[got["key"]]["score"] = score(kept[got["key"]])
    statefiles.save_state(env, w.char, {**state, "schema": SCHEMA, "char": w.char, "findings": kept, "updated": now,
                                        "manifests": manifest.kept(state.get("manifests"), kept, w.manifest),
                                        "goals": run.get("goals") or state.get("goals") or ""})
    lane = _lane_now(run)
    run["verified"][got["key"]] = {**{k: got.get(k) for k in ("key", "title", "text", "sql", "row", "kb",
                                                              "metric_query", "observation")},
                                   "fact": _fact_id(got), "action": (got.get("action") or {}).get("do"),
                                   "lane": lane}
    if new and got["key"] not in run["new_keys"]:
        run["new_keys"].append(got["key"])
    return new


def _judge(w: Workspace, finding, runner=None) -> tuple[dict | None, str, list[str]]:
    if not isinstance(finding, dict):
        return None, "a finding is an object (analysis_brief's finding_shape)", []
    cited = [str(c) for c in finding.get("kb") or [] if isinstance(c, str)]
    # A metric query reads the layer's views (sem_*), which play_sql can't.
    runner = runner or (w.metrics if finding.get("metric_query") else w.judge)
    got, why = verify.check(finding, runner, kb_ids=w.kb_has)
    unknown = [c for c in cited if got is not None and c not in got["kb"]]
    return got, why, unknown


def _fact_id(got: dict) -> str | None:
    sql_text = str(got.get("sql") or "")
    return sql_text.removeprefix(PREFIX) if got.get("engine") == "fact" and sql_text.startswith(PREFIX) else None


# A kill speed read bare (a review): these columns are seconds a kill
# with no mix and no like-for-like index beside them. A finding on one cites
# kill_speed.by_level or kill_speed.changes, whose caveat carries both.
BARE_SPEED = re.compile(r"(s_per_kill|seconds_per_kill|kill_s|kill_speed_(combat|fight)_s)(_|$)")
# SQL that reads time per kill whatever the alias: a duration divided by a kills count
# (sum(dur_s) / sum(kills), fight_s / NULLIF(kills, 0)...).
_TIME = re.compile(r"\b\w*(dur|seconds|_s|time|elapsed)\w*\b", re.I)
_PER_KILL = re.compile(r"/\s*(?:\(\s*|\w+\s*\(\s*)*[\w\".]*kills?\b", re.I)


def _time_per_kill(sql: str) -> bool:
    for m in _PER_KILL.finditer(sql):
        left = sql[max(0, m.start() - 80):m.start()]
        left = left[max(left.rfind(","), left.lower().rfind("select")) + 1:]  # this expression only
        if _TIME.search(left):
            return True
    return False


def _bare_speed(finding) -> str | None:
    """Why a finding that reads a kill speed outside the kill_speed facts is
    refused, or None."""
    if not isinstance(finding, dict) or finding.get("fact"):
        return None
    texts = [str(finding.get(k) or "") for k in ("title", "claim")]
    if isinstance(finding.get("action"), dict):
        texts += [str(v) for v in finding["action"].values() if isinstance(v, str)]
    cols = {m.group(1).split(".")[-1] for t in texts for m in verify.PLACEHOLDER.finditer(t)}
    bare = sorted(c for c in cols if BARE_SPEED.search(c))
    mq = finding.get("metric_query")
    if isinstance(mq, dict):
        bare += sorted(m for m in mq.get("metrics") or () if isinstance(m, str) and BARE_SPEED.search(m))
    if not bare and not mq and _time_per_kill(str(finding.get("sql") or "")):
        bare = ["time divided by kills"]
    if not bare:
        return None
    return (f"{', '.join(sorted(set(bare)))} is a kill speed with no mix of fights and no like-for-like index "
            "beside it: cite kill_speed.by_level or kill_speed.changes (fact), whose caveat says both")


def _with_fact(run: dict, finding):
    """A finding that cites lanes' facts: its evidence is the facts
    (lanes.Runner), `expect` is the cited rows' values (the model types no
    number), and the claim says each cited fact's caveat once (a drop's odds
    and sample, what blocks a source, a kill speed's index and mix) unless it
    already names it. One fact: its columns by name. Several, from any lanes
    (a connection between them): each column under its fact's alias
    (lanes.alias: {gold_riding__riding_gold_gap_copper}). (finding, runner,
    None) or (None, None, why with the fix)."""
    if not isinstance(finding, dict) or not finding.get("fact"):
        return finding, None, None
    if str(finding.get("sql") or "").strip() or finding.get("metric_query"):
        return None, None, "give one piece of evidence: fact (one id or a list), metric_query or sql"
    facts = lanes.facts_of(run.get("pack") or {})
    given = finding["fact"] if isinstance(finding["fact"], list) else [finding["fact"]]
    ids = list(dict.fromkeys(str(x).strip() for x in given if str(x).strip()))
    missing = [x for x in ids if x not in facts]
    if missing or not ids or len(ids) > 4:
        lane = _lane_now(run) if run.get("pass") == "lanes" else None
        known = [f["id"] for f in (_pack_lane(run, lane).get("facts") or [])] if lane else [
            k for k, v in facts.items() if "unknown" not in v]
        what = (f"no fact {', '.join(repr(x) for x in missing)} in this run" if missing
                else "cite one fact id, or a list of up to 4")
        return None, None, (f"{what}: cite one of {', '.join(known) or 'none'} (the ids in "
                            f"{'the lane' + chr(39) + 's' if lane else 'the lanes' + chr(39)} facts), or give "
                            "metric_query or sql for what no fact holds")
    for x in ids:
        if "unknown" in facts[x]:
            return None, None, (f"fact {x} is unknown ({facts[x]['unknown']}): there is nothing to cite. Say so in "
                                "the lane's read, or measure it another way with metric_query or sql")
    f = facts[ids[0]] if len(ids) == 1 else lanes.combine(facts, ids)
    parts = {k: str(finding.get(k) or "") for k in ("title", "claim")}
    parts.update({f"action.{k}": str(v) for k, v in (finding.get("action") or {}).items()
                  if isinstance(v, str)} if isinstance(finding.get("action"), dict) else {})
    cited: dict[int, set] = {}
    for text in parts.values():
        for m in verify.PLACEHOLDER.finditer(text):
            c = verify.CELL.fullmatch(m.group(1))
            i, col = (int(c.group(1)), c.group(2)) if c else (0, m.group(1))
            cited.setdefault(i, set()).add(col)
    if len(ids) > 1:
        loose = sorted({c for cs in cited.values() for c in cs} - set(f["columns"]))
        if loose:
            names = ", ".join(lanes.alias(x) for x in ids)
            return None, None, (f"{', '.join(loose)}: a finding that cites several facts names each column under "
                                f"its fact's alias, {lanes.alias(ids[0])}<column> ({names})")
    rows = f["rows"]
    expect = {c: rows[0][c] for c in sorted(cited.get(0, ())) if c in rows[0]} or {f["columns"][0]: rows[0][
        f["columns"][0]]}
    claim = parts["claim"]
    # Each cited fact's caveat once: the first row the finding cites of it.
    for x in ids:
        col = "caveat" if len(ids) == 1 else lanes.alias(x) + "caveat"
        mine = sorted(i for i, cs in cited.items() if len(ids) == 1 or any(c.startswith(lanes.alias(x)) for c in cs))
        i = next((i for i in mine if i < len(rows) and rows[i].get(col)), None)
        ref = col if i == 0 else f"rows[{i}].{col}"
        if i is not None and "{" + ref + "}" not in claim:
            claim = f"{claim.rstrip()} ({{{ref}}})"
    out = {**finding, "fact": ids[0] if len(ids) == 1 else ids, "sql": lanes.PREFIX + "+".join(ids),
           "expect": expect, "claim": claim}
    level = (run.get("pack") or {}).get("level")
    said = []
    for x in ids:
        pre = "" if len(ids) == 1 else lanes.alias(x)
        mine = [i for i, cs in cited.items() if any(c.startswith(pre) for c in cs)] if pre else list(cited)
        if mine:
            said.append(lanes.past(x, [{"level": rows[i].get(pre + "level")} for i in mine if i < len(rows)], level))
    gone = said[0] if said and all(said) else None
    if gone and finding.get("action"):
        out["action"], out["past"] = None, gone
    return out, lanes.Runner(facts), None


def _with_metric_query(w: Workspace, finding):
    """A finding whose evidence is a query_metric call: compiled here, so the
    judge re-runs the same SQL with the same bound values, and the recheck
    keeps both."""
    if not isinstance(finding, dict) or not finding.get("metric_query"):
        return finding, None
    if str(finding.get("sql") or "").strip():
        return None, "give sql or metric_query, not both: the judge re-runs one piece of evidence"
    try:
        c = w.layer().compile(finding["metric_query"])
    except QueryError as e:
        return None, f"metric_query: {e}"
    return {**finding, "sql": c["sql"], "sql_params": c["params"], "metric_query": c["query"]}, None


GOLD_UNITS = {"copper": "", "copper/hour": "/hour"}


def with_gold(cols: list[str], rows: list[tuple], definitions: dict) -> tuple[list[str], list[tuple]]:
    """A `<metric>_gold` text column, at the end, for each metric counted in copper
    (16g 72s 10c), so no reader converts by hand: an analysis divided
    167210 copper by 1000 and wrote "167.2g" for 16g 72s (2026-11-24).
    `definitions`: {column: {"unit": ...}} (query_metric's definitions, or
    play_sql's units from lineage). Shown only: the SQL, the judge and a
    finding's placeholders keep the copper (`{col:gold}` writes it the same
    way)."""
    money = {i: GOLD_UNITS[(definitions.get(c) or {}).get("unit")] for i, c in enumerate(cols)
             if (definitions.get(c) or {}).get("unit") in GOLD_UNITS}
    if not money:
        return cols, rows

    def gold_of(i, v):
        g = price_text(v, "exact")
        return None if g is None else g + money[i]

    # Appended, so every column keeps its place: a reader counting columns
    # (the `_evidence` beside its metric) reads the same row.
    return cols + [f"{cols[i]}_gold" for i in money], [tuple(r) + tuple(gold_of(i, r[i]) for i in money)
                                                       for r in rows]


def metric(env: dict, char: str, query: dict, store=None, *, run_id: str | None = None) -> dict:
    """query_metric: the semantic layer's answer, with its SQL and definitions."""
    w = workspace(env, char, store)
    with _LOCK:
        shut = _lane_refusal(env, w.char, run_id)
    if shut:
        return {"error": shut, "refused": "lane"}
    try:  # outside the run's lock, as play_sql's
        got = semantic.run(w.layer(), w.metrics, query)
        err = None
    except QueryError as e:
        got, err = None, str(e)
    read = _read_by(w.metrics)
    with _LOCK:
        if run_id and (shut := _lane_refusal(env, w.char, run_id)):
            return {"error": shut, "refused": "lane"}
        _count_query(env, w)
    if err is not None:
        return {"error": err}
    cols, rows = with_gold(got["columns"], [tuple(r) for r in got["rows"]], got["definitions"])
    text, short = as_text_cut(cols, rows, got["more"], SQL_CHARS)
    out = {**names_note(read), "char": w.char, "result": text, "rows": len(got["rows"]),
           "more": got["more"] or short, "query": got["query"], "definitions": got["definitions"],
           "sql": got["sql"], "params": got["params"],
           "evidence": "propose_finding takes this call as evidence: finding.metric_query = query"}
    if got.get("evidence"):
        # An empty cell is unknown or unavailable, never a zero: say which, per metric.
        out["min_evidence"] = got["evidence"]
    return out


# A refusal before the judge ran (the evidence's shape): not counted as proposed.
_BEFORE = "\0"


def _judge_in_run(w: Workspace, run: dict, finding) -> tuple[dict | None, str, list, str | None]:
    """One finding through the judge, the same for a lane's propose_finding
    and the synthesis' findings: its metric query compiled, its facts cited
    (_with_fact), a bare kill speed refused, then the judge; logged.
    (finding kept, why, unknown KB ids, why it is about the past)."""
    asked = finding
    finding, why = _with_metric_query(w, finding)
    runner = gone = None
    if not why:
        finding, runner, why = _with_fact(run, finding)
    if not why:
        gone = finding.pop("past", None) if isinstance(finding, dict) else None
        why = _bare_speed(finding)
    if why:
        _judged(run, w.char, asked, None, why)
        return None, _BEFORE + why, [], None
    got, why, unknown = _judge(w, finding, runner)
    run["proposed"] += 1
    _judged(run, w.char, finding, got, why)
    return got, why, unknown, gone


def propose(env: dict, char: str, finding: dict, store=None, run_id: str | None = None) -> dict:
    """Judge one finding and store it in the character's analysis, or
    refuse it with the reason. A finding for a lane (LANE) goes into that
    lane while it is open, under a key no other lane of the run holds;
    `run_id`: the run it is for."""
    _gate(env, char)
    w = workspace(env, char, store)
    with _LOCK:
        try:
            run = current(env, w.char)
        except LaneRefused as e:
            return {"stored": False, "lane": LANE.get(), "why": str(e)}
        _with_lanes(env, w, run)
        shut = _lane_shut(run, w.char, run_id) or _key_held(run, finding)
        if shut:
            _save_run(env, w.char, run)
            return {"stored": False, **({"lane": LANE.get()} if LANE.get() else {}), "why": shut}
        got, why, unknown, gone = _judge_in_run(w, run, finding)
        if got is None and why.startswith(_BEFORE):
            _save_run(env, w.char, run)
            return {"stored": False, "why": why.removeprefix(_BEFORE), "do": "fix it and propose it once more"}
        if got is None:
            run["refused"] = (run["refused"] + [why])[-100:]
            _save_run(env, w.char, run)
            return {"stored": False, "why": why, "do": "fix it and propose it once more"}
        new = _store_finding(env, w, run, got)
        _save_run(env, w.char, run)
    out = {**names_mark(got), "stored": True, "new": new,
           "finding": {k: got[k] for k in ("key", "title", "text", "action", "row", "constants")
                       if got.get(k) is not None},
           "checked_at": _now()}
    if gone:
        out["kept_as"] = (f"an observation: {gone}. Put what it teaches for now in a nudge at the synthesis")
    elif got["observation"]:  # why, and what to do instead: finding_rules, said once in the brief
        out["kept_as"] = "observation"
    if unknown:
        out["kb_unknown"] = unknown
        out["note"] = "these KB ids don't exist and were left out: cite ids from kb_search or kb_get"
    return out


def _key_held(run: dict, finding) -> str | None:
    """A lane's finding (LANE) under a key another lane of this run stored:
    lanes that go at once never replace each other's findings. None: the
    key is free, or this lane's own (proposed again, it replaces it)."""
    lid = LANE.get()
    # The key as the judge stores it (verify.check).
    key = str(finding.get("key") or "").strip().lower() if lid and isinstance(finding, dict) else ""
    other = (run["verified"].get(key) or {}).get("lane") if key else None
    if other and other != lid:
        return (f"key {key!r} is lane {other}'s finding in this run: lane {lid} gives its own finding a key of its "
                "own, and this call stored nothing")
    return None


# ---------------------------------------------------------------- the passes


def submit(env: dict, char: str, pass_: str, answer: dict, store=None, run_id: str | None = None,
           missing: str | None = None) -> dict:
    """A lane or the synthesis handed in. A lane named by the call (LANE)
    is handed in once, into the run it came from (`run_id`), while it is
    open; under the lock, so of two hand-ins of one lane at once, one is
    taken whole and the other refused. `missing`: why the named lane
    couldn't be done; it is handed in missing, as the server's runner hands
    in a lane whose conversation didn't finish (lane_failed)."""
    _gate(env, char)
    w = workspace(env, char, store)
    pass_ = (pass_ or "").strip().lower()
    lid = LANE.get()
    if missing and not (lid and pass_ == "lane"):
        return {"accepted": False, "why": "missing is one lane's: pass=\"lane\" with lane=<its id>"}
    if not isinstance(answer, dict) and not missing:
        return {"accepted": False, "why": "answer must be an object (analysis_brief has each pass's answer shape)"}
    if lid and pass_ != "lane":
        return {"accepted": False, "lane": lid, "why": f"a call for lane {lid} hands in that lane only "
                "(pass=\"lane\"): the synthesis is the run's, handed in without a lane"}
    with _LOCK:
        try:
            run = current(env, w.char)
        except LaneRefused as e:
            return {"accepted": False, "lane": lid, "why": str(e)}
        _with_lanes(env, w, run)
        shut = _lane_shut(run, w.char, run_id)
        if shut:
            say("analysis_run", "pass handed in", run=run["id"], char=w.char, pass_=pass_,
                lane=lid[:KEY_CHARS] if lid else None, accepted=False,
                was=run["pass"], now=run["pass"], why="lane not open" if lid else "another run")
            _save_run(env, w.char, run)
            return {"accepted": False, **({"lane": lid} if lid else {}), "why": shut,
                    "next": next_step(run, lid)}
        want = {"lanes": "lane", "synthesis": "synthesis"}.get(run["pass"])
        if pass_ != want:
            say("analysis_run", "pass handed in", run=run["id"], char=w.char, pass_=pass_ or None, accepted=False,
                was=run["pass"], now=run["pass"], why="not this pass")
            _save_run(env, w.char, run)
            return {"accepted": False, "why": f"the run is at {run['pass']}, not {pass_}", "next": next_step(run)}
        if missing:
            ln = next(x for x in run["lanes"] if x["id"] == lid)
            _missing(run, ln, missing, w.char)
            _save_run(env, w.char, run)
            return {"accepted": True, "handed_in": lid, "missing": ln["error"],
                    "lanes_left": len(_open_lanes(run)), "next": next_step(run, lid)}
        at, lane = run["pass"], str(answer.get("lane") or "")[:KEY_CHARS] if pass_ == "lane" else None
        out = (_submit_lane if pass_ == "lane" else _submit_synthesis)(env, w, run, answer)
        if out.get("accepted"):
            run["submits"] += 1
        say("analysis_run", "pass handed in", run=run["id"], char=w.char, pass_=pass_, lane=lane or None,
            accepted=bool(out.get("accepted")), was=at, now=run["pass"], lanes=len(run["lanes"]),
            lanes_left=len(_open_lanes(run)))
        if pass_ == "lane" and out.get("accepted") and run["pass"] == "lanes" and not lid:
            _lane_opened(run, w.char)
        if run["pass"] == "done":
            say("analysis_run", "run finished", run=run["id"], char=w.char, **_tally(run))
        _save_run(env, w.char, run)
        # A lane named by the call (a subagent's, a conversation of the
        # server's runner) ends its part here: no other lane's brief.
        return {**out, **({} if lid else _now_part(run, task_said=True)), "next": next_step(run, lid)}


def _submit_lane(env, w, run, answer):
    lid = str(answer.get("lane") or "")
    mine = LANE.get()
    if mine and lid != mine:  # a call for a lane hands in that lane only
        return {"accepted": False, "lane": mine, "why": f"this call is for lane {mine!r}: its answer hands in "
                f"{mine!r}, not {lid!r}"}
    ln = next((x for x in run["lanes"] if x["id"] == lid), None)
    if ln is None or ln.get("done"):
        open_ = [x["id"] for x in _open_lanes(run)]
        return {"accepted": False, "why": f"no open lane {lid!r}; open lanes: {', '.join(open_) or 'none'}"}
    named = [k for k in answer.get("findings") or [] if isinstance(k, str)]
    counted = int(ln.pop("queries", 0) or 0)  # written last, wherever the lane's first query put it
    ln.update(done=True, read=str(answer.get("read") or "")[:600],
              findings=[k for k in named if k in run["verified"]][:20],
              queries=counted + (0 if mine else run["lane_queries"]))
    if mine:
        run["at_once"] = True
    else:
        run["lane_queries"] = 0
    if not _open_lanes(run):
        run["pass"] = "synthesis"
        _in_lane_order(run)
    out = {"accepted": True, "handed_in": lid, "findings": ln["findings"], "lanes_left": len(_open_lanes(run))}
    missing = [k for k in named if k not in run["verified"]]
    if missing:
        out["not_stored"] = {"keys": missing, "why": "no finding of this run has these keys: the judge never "
                             "stored them (propose_finding says why), so the synthesis won't see them"}
    return out


def _submit_synthesis(env, w, run, answer):
    from wow_forever_coach.analysis.runner import other_players

    from .verify import history_read

    # New or merged findings handed in with the synthesis: judged like any,
    # and kept with the ones it names.
    handed = []
    for f in answer.get("findings") or []:
        got, why, _, _ = _judge_in_run(w, run, f)
        if got is None:
            run["refused"] = (run["refused"] + [why.removeprefix(_BEFORE)])[-100:]
        else:
            _store_finding(env, w, run, got)
            handed.append(got["key"])
    state = statefiles.load_state(env, w.char)
    kept = dict(state.get("findings") or {})
    if run.get("at_once"):
        # This run's new findings were written as they came, lanes at once:
        # in their places, in the run's lane order (_in_lane_order).
        new = [k for k in run["new_keys"] if k in kept]
        order, mine = iter(new), set(new)
        kept = {x: kept[x] for x in (next(order) if k in mine else k for k in list(kept))}
    verified = run["verified"]
    clashes = {"found": 0, "merged": 0, "doubtful": 0}
    replaced: set[str] = set()
    into: dict[str, str] = {}  # a merged finding replaces the ones it reconciles, for the lines citing them too
    for c in answer.get("clashes") or []:
        if not isinstance(c, dict):
            continue
        keys = [k for k in c.get("findings") or [] if k in verified]
        if len(keys) < 2:
            continue
        clashes["found"] += 1
        try:
            w.ro.run(str(c.get("query") or ""), 1)
            ran = bool(history_read(w.ro))  # a constant reconciles nothing
        except QueryError:
            ran = False
        mk = str(c.get("merged_key") or "")
        if c.get("outcome") == "merged" and ran and mk in verified and mk in kept and mk not in keys:
            clashes["merged"] += 1
            replaced.update(keys)
            into.update(dict.fromkeys(keys, mk))
            kept[mk]["reconciles"] = keys
            continue
        clashes["doubtful"] += 1
        for k in keys:
            if k in kept:
                kept[k]["doubtful"] = str(c.get("subject") or "")[:120] or True
    keep_keys = [k for k in answer.get("keep") or [] if k in verified and k not in replaced]
    keep_keys += [k for k in handed if k not in keep_keys and k not in replaced]
    keep_keys += [k for k in verified if k in kept and kept[k].get("doubtful") and k not in keep_keys]
    # A finding leaves only when the synthesis says why (`drop`): one it names
    # nowhere stays. claude-sonnet-5-5 left "Almost half the deaths are in
    # Wetlands" out of keep with no reason, and the deaths went unsaid
    # (2026-11-22).
    drops = {str(d.get("key")): str(d.get("why") or "no reason given")[:160]
             for d in answer.get("drop") or [] if isinstance(d, dict) and d.get("key") in verified}
    unlisted = [k for k in verified if k not in keep_keys and k not in drops and k not in replaced]
    keep_keys += unlisted
    dropped = []
    for k in list(verified):
        gone = k in replaced or (k not in keep_keys and k in run["new_keys"])
        if gone and kept.pop(k, None) is not None:
            dropped.append(f"{k}: " + ("merged after a clash" if k in replaced else f"dropped ({drops[k]})"))
    # A finished run is what the player sees. The first run on lanes
    # retires every finding kept before (owner, 2026-12-01: "The first
    # finished new run retires the old findings"); after it, a kept finding
    # marked `revalidate` that this run didn't propose again is retired: the
    # run measured its lanes on today's definitions. Not one whose
    # definitions are the server's again: the recheck runs it.
    # Only here: a run that never reaches its synthesis, and the nightly
    # recheck, retire nothing. Then the cap, on what is left, before the
    # record is written: its counts are of the list as it is kept.
    first = not state.get("lanes_run") and not run.get("only")
    # A focused run measured its own lanes only: a kept finding on another lane's facts stays.
    ours = {x["id"] for x in run["lanes"]}

    def in_run(f: dict) -> bool:
        if not run.get("only"):
            return True
        ids = str(f.get("sql") or "").removeprefix("fact:").split("+") if str(f.get("sql") or "").startswith(
            "fact:") else []
        return bool(ids) and all(i.split(".")[0] in ours for i in ids)
    retired = sorted(k for k, f in kept.items() if k not in verified and in_run(f)
                     and (first or awaits_analysis(f)))
    for k in retired:
        kept.pop(k)
    kept, cut = keeping.capped(kept)

    def cites(line):
        return list(dict.fromkeys(into.get(str(k), str(k)) for k in line.get("findings") or []))

    raw = []
    for n in answer.get("nudges") or []:
        if not isinstance(n, dict):
            continue
        if len(str(n.get("next_step") or "").split()) < 3:
            dropped.append(f"nudge \"{str(n.get('text') or '')[:60]}\": no next_step (the first thing to do, where)")
            continue
        raw.append({**n, "findings": cites(n)})
    lvl = current_level(w.db, w.layer(), w.metrics)
    nudges, feas = feasible(raw, lvl, w.kb_has, dropped)
    # The prescription: each step's numbers rendered from the plan's computed items, a typed one refused.
    from . import synthesis

    steps, wrong = synthesis.check(answer.get("prescription"), synthesis.items(run.get("pack") or {}),
                                   set(verified) | set(kept))
    dropped += [f"prescription {w_}" for w_ in wrong]
    patterns = [{"text": str(p.get("text") or "")[:240], "findings": cites(p)}
                for p in (answer.get("patterns") or [])[:6] if isinstance(p, dict)]
    nudges = keeping.bind(nudges, kept, lvl, dropped, "nudge")
    patterns = keeping.bind(patterns, kept, lvl, dropped, "pattern")
    drv = DRIVER.get() or {}
    # Who refreshed it and through what: the server's timer for this
    # character starts over from here (wow_forever_coach.mcp.auto, last_refresh).
    info = {"at": _now(), "kind": drv.get("kind") or "client", "by": drv.get("by") or "player",
            "via": drv.get("via") or "client",
            "driver": str(drv.get("driver") or answer.get("driver") or "")[:80] or None,
            "run": run["id"], "manifest": w.manifest["id"], "passes": run["submits"] + 1,
            "lanes": {"total": len(run["lanes"]), "failed": [x["id"] for x in run["lanes"] if x.get("error")],
                      "with_findings": sum(1 for x in run["lanes"] if x.get("findings")),
                      # Which lane is missing from this analysis, and why: the page and the MCP say it.
                      "missing": [{"id": x["id"], "title": x["title"], "why": x["error"]}
                                  for x in run["lanes"] if x.get("error")]},
            # The facts it judged (lanes.digest): the server's runner calls no model on the same pack again.
            "pack": run.get("pack_hash"),
            # How it was judged (auto.judge_key: the server's texts and models); none from a client.
            "judge": drv.get("judge"),
            "coverage": {"sql_calls": run["queries"], "kb_calls": run["kb_calls"]},
            "findings": {"proposed": run["proposed"], "verified": len(verified),
                         "kept": len([k for k in keep_keys if k in kept]), "cut": len(cut), "retired": len(retired)},
            "retired": retired, "cut": cut,
            "clashes": clashes, "feasibility": feas, "new": len([k for k in run["new_keys"] if k in kept]),
            "confirmed": 0, "faded": 0, "dropped": dropped, "refused": len(_refusals(run)),
            "seconds_total": round((datetime.now(UTC) - datetime.fromisoformat(run["started"])).total_seconds())}
    if run.get("resumed"):  # a run someone went on with after it sat: on its record, with what it kept from then
        info["resumed"] = run["resumed"]
    if run.get("only"):
        info["focused_on"] = run["only"]
    if steps:
        info["prescription"] = steps
    # A focused run isn't the first run on lanes: the next whole run still retires what is left before.
    lanes_run = state.get("lanes_run") if run.get("only") else run["id"]
    out = finish(env, w.char, {**state, "goals": run.get("goals") or state.get("goals") or "",
                               **({"lanes_run": lanes_run} if lanes_run else {})}, kept, nudges,
                 patterns, w.db, w.kb, other_players(w.store, w.store.stream, w.char), info, info["at"],
                 w.manifest, (w.layer(), w.metrics), w.as_of)
    run["pass"] = "done"
    run["result"] = info
    return {"accepted": True, "kept": sorted(out["findings"]),
            "nudges": [{k: n.get(k) for k in ("text", "verdict", "at_level", "shareable", "why_not")}
                       for n in out["nudges"]],
            "patterns": [{k: p.get(k) for k in ("text", "shareable", "why_not")} for p in out["patterns"]],
            "clashes": clashes, "feasibility": feas, "dropped": out["runs"][-1]["dropped"],
            "retired": retired, "cut": cut, "kept_unlisted": unlisted, "refused": _refusals(run)[-20:],
            **({"prescription": steps} if steps else {}), **({"prescription_refused": wrong} if wrong else {})}


# ---------------------------------------------------------------- the server's lanes


def lane_briefs(env: dict, char: str) -> dict[str, dict]:
    """Every open lane's brief, by lane, for the server's runner: one
    conversation each (wow_forever_coach.mcp.auto). The run is open already."""
    c = prep.norm(char)
    with _LOCK:
        run = _load_run(env, c)
        if run is None or run.get("pass") != "lanes":
            return {}
        return {x["id"]: lane_brief(run, x["id"]) for x in _open_lanes(run)}


def lane_failed(env: dict, char: str, lid: str, why: str) -> bool:
    """A lane of the server's runner whose conversation ended without
    handing it in (a provider error, a refusal, a turn that ended in words):
    handed in with its error, like a lane whose facts failed, so the
    synthesis lists it as missing and the run goes on. The log names the
    lane, never the error's words. False when the lane was no longer open."""
    c = prep.norm(char)
    with _LOCK:
        run = _load_run(env, c)
        ln = next((x for x in (run or {}).get("lanes") or [] if x["id"] == lid and not x.get("done")), None)
        if run is None or ln is None:
            return False
        _missing(run, ln, why, c, stop=False)  # the runner stops a run with no lane itself (auto.Runner.drive)
        _save_run(env, c, run)
        return True


def _missing(run: dict, ln: dict, why: str, char: str, stop: bool = True) -> None:
    """A lane handed in missing: its conversation (the server's, a client's
    subagent) didn't finish, for `why`. The synthesis, the page and
    play_analysis name it (its `error`). When it was the last open lane and
    no lane finished, the run stops (`stop`): no synthesis on nothing, as
    the server's runner stops one (auto.Runner.drive). The log names the
    lane, never why. Call with _LOCK held."""
    ln.update(done=True, error=f"its conversation didn't finish: {why}"[:400], unfinished=True)
    run["at_once"] = True
    if not _open_lanes(run) and run["pass"] == "lanes":
        if stop and all(x.get("error") for x in run["lanes"]):
            run["pass"] = "done"
            run["stopped"] = ("no lane finished: " + "; ".join(dict.fromkeys(
                x["error"].removeprefix("its conversation didn't finish: ") for x in run["lanes"])))[:400]
        else:
            run["pass"] = "synthesis"
            _in_lane_order(run)
    say("analysis_run", "lane not finished", run=run["id"], char=char, lane=ln["id"],
        lanes_left=len(_open_lanes(run)))
    if run.get("stopped"):
        say("analysis_run", "run stopped", run=run["id"], char=char, why="no lane finished", **_tally(run))


# ---------------------------------------------------------------- progress


def _refusals(run: dict) -> list[str]:
    """Refusals still standing: one whose key a later proposal got verified
    was fixed on the retry."""
    return [r for r in run["refused"] if r.split(":", 1)[0] not in run["verified"]]


def _lane_state(run: dict, x: dict) -> dict:
    """One lane of the run as progress shows it: open, handed in or missing
    (with why), its queries (the first open lane also has the queries that
    named no lane since the last hand-in that named none: its hand-in
    without a lane takes them) and the findings the judge stored for it."""
    state = "missing" if x.get("error") else "handed in" if x.get("done") else "open"
    unnamed = run["lane_queries"] if x is next(iter(_open_lanes(run)), None) else 0
    return {"lane": x["id"], "state": state, "queries": int(x.get("queries") or 0) + unnamed,
            "findings": sum(1 for f in run["verified"].values() if f.get("lane") == x["id"]),
            **({"why": x["error"]} if x.get("error") else {})}


def progress(env: dict, char: str, store=None) -> dict:
    _gate(env, char)
    w = workspace(env, char, store)
    run = _load_run(env, w.char)
    state = statefiles.load_state(env, w.char)
    runs = state.get("runs") or []
    recheck = next((r for r in reversed(runs) if r.get("kind") == "recheck"), None)
    last = next((r for r in reversed(runs) if r.get("kind") in CLIENT_KINDS), None)
    kept = (state.get("findings") or {}).values()
    out = {"char": w.char, "kept_findings": len(state.get("findings") or {}),
           "to_revalidate": sum(1 for f in kept if f.get("revalidate")),
           "last_recheck": {k: recheck.get(k) for k in ("at", "confirmed", "still", "faded", "revalidate")}
           if recheck else None,
           "last_analysis": last}
    if run is None:
        return {**out, "run": None, "next": {"pass": "lane", "do": "No run yet: call analysis_brief to start one."}}
    return {**out, "run": {
        "id": run["id"], "started": run["started"], "pass": run["pass"], "goals": run.get("goals") or None,
        "lanes": {"total": len(run["lanes"]), "done": sum(1 for x in run["lanes"] if x.get("done")),
                  "open": [x["id"] for x in _open_lanes(run)],
                  "failed": [f"{x['id']}: {x['error']}" for x in run["lanes"] if x.get("error")],
                  "each": [_lane_state(run, x) for x in run["lanes"]]},
        "queries": run["queries"], "kb_calls": run["kb_calls"],
        "proposed": run["proposed"], "verified": len(run["verified"]), "refused": _refusals(run)[-20:],
        "fixed_on_retry": len(run["refused"]) - len(_refusals(run)),
        **({"stopped": run["stopped"]} if run.get("stopped") else {}),
        **({"driver": run["driver"]} if run.get("driver") else {}),
        **({"resumed": run["resumed"]} if run.get("resumed") else {})},
        **({"resumes": said} if (said := _resume_said(run)) else {}),
        "next": next_step(run)}
