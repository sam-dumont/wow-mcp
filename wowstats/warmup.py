"""The shared setup a process' first MCP call would otherwise pay, done in
the background as the process starts (owner, 2026-12-20: "you can warm up
if it's only 30 seconds of work"; it amends the 2026-12-14 lazy rule).

Measured before it: the first call after a start took ~35 s locally and 50
to 60 s on the hosted server (a data_status of 10.8 s, 9.3 of them the
event refresh; a class_guide of 50 s, 26 of them one analysis copy). What
is warmed is shared by every answer, never an answer itself (those stay
lazy and cached, wowstats.prebuilt):

* events: the event cache of the active characters (wowstats.eventcache),
  in a process that serves while builders build (its data_status reads);
* copies: the analysis copy of each active character
  (wowstats.analysis.copies), the event refresh and the semantic layer's
  SQL compile with it, in the process that answers from them: what a
  first plan or dungeon call spent most on (2026-12-20: a 27.9 s copy
  build and a 5.6 s compile of a 64.3 s `dungeons`). First, then the
  compiled views and parts stored for the next process
  (prebuilt.store_views);
* cards: the item cards (wowstats.itemcard), read from disk, downloaded
  when a day old. Cards landing after a copy reprice it in place
  (copies.reprice), never a second build;
* kb: the process' KB index (wowstats.analysis.kb.shared), 2 to 6 s, the
  game tables fetched first so a request never builds it again once they
  land. Last: a plan's gathering reads it, a copy doesn't.

Active: a character with an event in the last ACTIVE_DAYS days. A week
holds someone who plays on weekends; the hosted server's accounts showed
one or two such characters each (the event cache after a start held 1, 1
and 2), so a week adds no copy nobody asks for. Each person's newest
character first, the owner's first, then the second ones: a budget that
runs out has covered one character of each person.

Never in the way of a player:
* one warm-up per process (start), in its own thread, started after the
  server listens; readiness never waits on it;
* a call that needs what is being warmed waits for that same work, never a
  second one: the KB's build, each character's event refresh and copy
  build are single-flight already (their locks), and a request takes the
  copy build's lock before the warm-up's next build (priority.Lock);
* a character's build waits for the requests running (priority.build_turn);
* one copy build at a time, in the process (copies' own lock) and across
  the builders (a file lock in the run's folder): memory, as the builds';
* never beside the price-history refreshes (TURNS): CPU-bound Python in
  one process shares one core. The builder at a start read three people's
  price history (51 to 54 s each) while the warm-up built the KB: 64 s for
  a 2 to 6 s build, and no time left for the copies (2026-12-20; locally
  2.6 s alone, 11.1 s beside three refreshes). A step waits for the
  refreshes under way or waiting, a refresh for the step under way only: a
  first call's prices wait for the store a refresh fills (ahshared.prepared);
* BUDGET_S of the warm-up's own work per process: no step starts past it,
  the time spent waiting for the refreshes not counted. A step under way
  finishes (a copy half built is thrown away). One log line says what
  was warmed, how long each part took and how long it waited.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

BUDGET_S = 30.0  # WOW_WARMUP_S; 0: no warm-up
ACTIVE_DAYS = 7  # WOW_WARMUP_DAYS
LOCK_FILE = "warm-copy.lock"
REBUILD_POLL_S = 0.5  # how often the copies step looks again at a roster whose first build is under way

_START_LOCK = threading.Lock()
_STARTED: dict = {}  # "thread", "report": this process' one warm-up


def budget_s(env: dict) -> float:
    raw = (env.get("WOW_WARMUP_S") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else BUDGET_S
    except ValueError:
        return BUDGET_S


def active_days(env: dict) -> float:
    raw = (env.get("WOW_WARMUP_DAYS") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else ACTIVE_DAYS
    except ValueError:
        return ACTIVE_DAYS


class Budget:
    """Seconds left of `total` from now (`clock`: tests move it), the time
    spent waiting (waited) not counted."""

    def __init__(self, total: float, clock: Callable[[], float] = time.monotonic):
        self.clock, self.t0, self.total = clock, clock(), total
        self.waited = 0.0

    def spent(self) -> float:
        return self.clock() - self.t0 - self.waited

    def left(self) -> float:
        return self.total - self.spent()


class Turns:
    """A process' heavy start-up work one kind at a time: the price-history
    refreshes (together: they share their houses' reads,
    pricehistory.HouseDays) or one warm-up step, never both. A refresh
    waits for the step under way only: the next step waits for the
    refreshes waiting. A first call reads its prices from the store a
    refresh fills and waits for it (ahshared.prepared), while the warm-up
    only gets ahead of a call that may never come."""

    def __init__(self):
        self._cv = threading.Condition()
        self._refreshing = 0
        self._queued = 0
        self._step: int | None = None  # the thread running a step

    @contextlib.contextmanager
    def refresh(self):
        with self._cv:
            self._queued += 1
            try:
                self._cv.wait_for(lambda: self._step is None)
            finally:
                self._queued -= 1
            self._refreshing += 1
        try:
            yield
        finally:
            with self._cv:
                self._refreshing -= 1
                self._cv.notify_all()

    @contextlib.contextmanager
    def step(self, clock: Callable[[], float] = time.monotonic):
        """Yields the seconds it waited for the refreshes under way or waiting."""
        t0 = clock()
        with self._cv:
            self._cv.wait_for(lambda: not self._refreshing and not self._queued and self._step is None)
            self._step = threading.get_ident()
        try:
            yield clock() - t0
        finally:
            with self._cv:
                self._step = None
                self._cv.notify_all()

    def stepping(self) -> bool:
        """This thread runs a warm-up step: a refresh waits for it, so it never waits for a refresh."""
        return self._step == threading.get_ident()


TURNS = Turns()


def run(steps: list[tuple[str, Callable]], budget: Budget, turns: Turns | None = None) -> dict:
    """Each step `fn(budget)` in order, none started past the budget, each
    in its turn (Turns: after the price-history refreshes under way, the
    wait not counted in the budget; a step marked `own_turns` takes them
    itself, around its work only). A step returns what it warmed (a word,
    a count, or a list of (what, seconds) pairs) or raises (said in the
    report, the next step runs).
    {"steps": [{name, seconds, warmed | error | skipped, waited?}], "seconds", "waited"}."""
    turns = turns or TURNS
    out = []
    for name, fn in steps:
        if budget.left() <= 0:
            out.append({"name": name, "skipped": "budget"})
            continue
        before = budget.waited
        with contextlib.nullcontext() if getattr(fn, "own_turns", False) else turn(budget, turns):
            t0, w0 = budget.clock(), budget.waited
            rec = {"name": name}
            try:
                rec["warmed"] = fn(budget)
            except Exception as e:  # noqa: BLE001 - a warm-up that failed leaves the work to the first call
                rec["error"] = repr(e)[:200]
        rec = {"name": name, "seconds": round(budget.clock() - t0 - (budget.waited - w0), 1), **rec}
        if budget.waited - before >= 0.05:
            rec["waited"] = round(budget.waited - before, 1)
        out.append(rec)
    return {"steps": out, "seconds": round(budget.spent(), 1), "waited": round(budget.waited, 1)}


@contextlib.contextmanager
def turn(budget: Budget, turns: Turns | None = None):
    """A warm-up's turn (Turns), its wait added to the budget's `waited`."""
    with (turns or TURNS).step(budget.clock) as waited:
        budget.waited += waited
        yield


def line(report: dict) -> str:
    """The report as one log line: `warm-up: 31.2 s (budget 30 s): kb 2.1 s; copies 27.0 s (A 20.1 s, B 6.9 s,
    1 left: budget)`."""
    parts = []
    for s in report["steps"]:
        if s.get("waited"):
            parts.append(f"waited {s['waited']} s for the price history")
        if "skipped" in s:
            parts.append(f"{s['name']} skipped ({s['skipped']})")
        elif "error" in s:
            parts.append(f"{s['name']} failed after {s['seconds']} s: {s['error']}")
        else:
            w = s["warmed"]
            if isinstance(w, dict):
                each = ", ".join(f"{k} {v:.1f} s" for k, v in w.get("each", {}).items())
                more = ", ".join(f"{k} {v}" for k, v in w.items() if k != "each")
                detail = "; ".join(x for x in (each, more) if x)
                parts.append(f"{s['name']} {s['seconds']} s" + (f" ({detail})" if detail else ""))
            else:
                parts.append(f"{s['name']} {s['seconds']} s ({w})")
    return f"warm-up: {report['seconds']} s (budget {report.get('budget', 0):g} s): " + "; ".join(parts)


# ------------------------------------------------------------ the steps


def _roster(app) -> list[dict]:
    """A person's characters. In a process whose builder makes the answers (prebuilt's `watched`: mcp-stdio, a
    single process) App.chars only reads the set, and an MCP-only set holds no roster until a page asks
    (NotBuilt: the warm-up warmed no copy, 2026-12-20): read it as a page does, worked out when the set is lazy."""
    from wowstats import prebuilt

    if getattr(getattr(app, "prebuilt", None), "watched", False):
        return prebuilt.Shelf(app.prebuilt).read("chars", ("chars", ()), wait=None)["chars"]
    return app.chars()["chars"]


def _rebuilding(apps: list) -> bool:
    """Whether a person's roster can't be read yet because its first page build is under way
    (prebuilt.Rebuilding): started with the process, as the warm-up is."""
    from wowstats import prebuilt

    for app in apps:
        try:
            _roster(app)
        except prebuilt.Rebuilding:
            return True
        except Exception:  # noqa: BLE001, S112 - a list that doesn't read for another reason: active() skips it
            continue
    return False


def active(apps: list, days: float, now: datetime | None = None) -> list[tuple[object, str]]:
    """(app, character) of the characters with an event in the last `days`:
    each person's newest first (the default character ahead), the people in
    `apps`' order (the owner first), then each person's second, and so on."""
    from wowstats.stores import parse_t

    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    per = []
    for app in apps:
        try:
            rows = _roster(app)
        except Exception:  # noqa: BLE001 - a person whose list doesn't read: warmed by their first call
            continue
        first = getattr(getattr(app, "settings", None), "default_char", None)
        mine = []
        for r in rows:
            name = r.get("char")
            if not isinstance(name, str):
                continue
            seen = parse_t(r.get("last_seen"))
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=UTC)
            if seen >= since and app.valid_char(name):
                mine.append((name != first, -seen.timestamp(), name))
        per.append([(app, n) for *_, n in sorted(mine)])
    out = []
    for rank in range(max((len(p) for p in per), default=0)):
        out += [p[rank] for p in per if rank < len(p)]
    return out


def kb_step(env: dict) -> Callable:
    """The KB index, the game tables fetched first when the cache has none of
    today (kb.shared's tables_now): built once, never again by a request
    once a background download lands."""
    def step(budget: Budget):
        from wowstats.analysis import kb

        k = kb.shared(env, tables_now=True)
        return "built" if k.meta.get("game_build") or kb.game_cache(env) is None else "built, no game tables"
    return step


def cards_step(download: bool) -> Callable:
    """The item cards: those on disk, else (`download`: one process does it)
    wago.tools' tables, waited for up to the budget left."""
    def step(budget: Budget):
        from wowstats import itemcard, upstream

        cat = itemcard.shared()
        if not cat.on:
            return "off"
        cat.read_kept()
        if cat.cards and time.time() - cat.checked < itemcard.DAY:
            return f"{len(cat.cards)} on disk"
        if not download:
            return "left to the downloading process"
        t = threading.Thread(target=upstream.fetch_now, args=(cat, cat.refresh), name="warm-cards", daemon=True)
        t.start()
        t.join(max(0.0, budget.left()))
        return f"{len(cat.cards)} downloaded" if not t.is_alive() else "still downloading"
    return step


def chars_step(apps: Callable[[], list], days: float, work: Callable[[object, str], None],
               one_at_a_time: Callable = contextlib.nullcontext, cap: Callable[[], int] | None = None) -> Callable:
    """`work(app, char)` for each active character (active), newest first,
    at most `cap()` of them (the copies that stay open: none built only to
    be evicted), while the budget lasts, each after the requests running
    now (priority.build_turn), under `one_at_a_time`. Its stages
    (wowstats.calltrace: event_refresh, copy_build, sql_compile) say where
    the time went."""
    def step(budget: Budget):
        from wowstats import calltrace, priority

        # The page set's first build starts with the process: its roster reads once that build is out
        # (2026-12-20: right after a start every roster was Rebuilding, the copies step warmed none).
        while True:
            building = _rebuilding(apps())
            todo = active(apps(), days)
            if todo or not building or budget.left() <= 0:
                break
            time.sleep(REBUILD_POLL_S)
        if cap is not None:
            todo = todo[:cap()]
        each: dict[str, float] = {}
        rank: dict[int, int] = {}
        out: dict = {"each": each}
        with calltrace.tracing() as got:
            for i, (app, name) in enumerate(todo):
                priority.build_turn()
                if budget.left() <= 0:
                    out["left (budget)"] = len(todo) - i
                    break
                with turn(budget), one_at_a_time():
                    t0 = budget.clock()
                    work(app, name)
                    rank[id(app)] = rank.get(id(app), 0) + 1
                    each[_label(app, rank[id(app)])] = budget.clock() - t0
        out.update({k: f"{v[0]:.1f} s" for k, v in sorted(got.items()) if not k.startswith("wait:") and v[0] >= 0.05})
        return out if each else "no active character"
    step.own_turns = True  # the roster's wait outside them: its first build may wait for a refresh
    return step


def _label(app, n: int) -> str:
    """A character in the log, never by name: the person's opaque account
    value (prebuilt's `who`, as on the build lines) and its rank, 1 the
    newest."""
    try:
        who = app.prebuilt.who()
    except Exception:  # noqa: BLE001 - an App without a set (a test's)
        who = "char"
    return f"{who} #{n}"


def refresh_events(app, name: str) -> None:
    app.store.cache.mark(name)


def build_copy(app, name: str) -> None:
    from wowstats.analysis import copies

    with copies.holding():
        app.views.layer_copy(name)


@contextlib.contextmanager
def across_builders():
    """One warm-up copy build at a time across this server's builders: a file
    lock in the run's folder (wowstats.bus); in one process, nothing more
    than copies' own lock."""
    from wowstats import bus, filelock

    b = bus.current()
    if b is None:
        yield
        return
    fd = os.open(b.path.parent / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        filelock.lock_fd(fd, True)
        try:
            yield
        finally:
            filelock.lock_fd(fd, False)
    finally:
        os.close(fd)


def _copies_cap() -> int:
    from wowstats.analysis import copies

    return copies.cap()


def stored_views(budget: Budget) -> str:
    from wowstats import prebuilt

    prebuilt.store_views()
    return "stored"


def steps_for(env: dict, apps: Callable[[], list], role: str) -> list[tuple[str, Callable]]:
    """The steps of a process by its role: "front" (serves while builders
    build: the event caches its own reads use), "builder" (the copies of the
    people it owns and their compiled SQL, the cards, the KB),
    "builder-other" (the same, the cards read from disk only: the first
    builder downloads them), or "single" (one process does it all)."""
    days = active_days(env)
    if role == "front":
        return [("events", chars_step(apps, days, refresh_events))]
    download = role != "builder-other"
    # What a first call needs first: its character's copy and the compiled SQL, then the cards, then the KB.
    return [("copies", chars_step(apps, days, build_copy, across_builders, _copies_cap)),
            ("sql views", stored_views), ("cards", cards_step(download)), ("kb", kb_step(env))]


def start(env: dict, apps: Callable[[], list], role: str, *, out=None,
          steps: list[tuple[str, Callable]] | None = None, clock: Callable[[], float] = time.monotonic):
    """This process' warm-up in its own thread, once: a second start returns
    the first one's thread. None when WOW_WARMUP_S is 0."""
    total = budget_s(env)
    with _START_LOCK:
        if "thread" in _STARTED:
            return _STARTED["thread"]
        if total <= 0:
            return None
        todo = steps if steps is not None else steps_for(env, apps, role)

        def go():
            report = run(todo, Budget(total, clock))
            report["budget"] = total
            _STARTED["report"] = report
            stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            print(stamp, line(report), file=out or sys.stdout, flush=True)

        t = threading.Thread(target=go, name="warm-up", daemon=True)
        _STARTED["thread"] = t
        t.start()
        return t


def report() -> dict | None:
    """The finished warm-up's report (its steps and seconds), None before."""
    return _STARTED.get("report")


def _reset() -> None:
    """Tests: forget this process' warm-up."""
    with _START_LOCK:
        _STARTED.clear()
