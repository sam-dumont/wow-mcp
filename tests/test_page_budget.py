"""The page's work on the demo (wowstats.prebuilt, the answers kept on
disk), and the acceptance test: every answer served from the set equals the
one worked out when asked.

With a builder, a request reads the set and works nothing out (owner,
2026-12-01: "every time data is sent: we recompute, AND ONLY SERVE STATIC
DATA"): the tests count the work a request does, App builds, event-store
reads, copies made, semantic-layer questions, and each must be 0. Times
are measured and said in the run's warnings summary, never a limit
("so we don't give a shit how long it takes"). The demo here is one
character; the module costs about 40 s: one set build, one walk worked out
when asked (an App with no builder, as a static build), the MCP answers
twice."""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import warnings
from datetime import timedelta

import pytest
import time_machine

from tests import degraded as D
from wowstats import eventcache, eventstore, prebuilt, stores, ui
from wowstats.analysis import copies, semantic
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("demo_clock")

# A warm MCP call's store reads: the MCP works its answers out at every
# call (not served from the set; its own cut is the owner's to decide). The
# reads are the roster's and the character's realm and faction lookups.
TOOLS = {"character_summary": 1, "gear": 1, "next_moves": 4}


class Work:
    """What the requests made while it is open, in any App of the process:
    App builds (the keys), event-store reads, vm-wow reads, copies of the
    events made, semantic-layer questions. Only in a request's thread (the
    HTTP server's), so the builder working beside them isn't counted;
    `requests=False`: in any thread (a tool called here)."""

    def __init__(self, monkeypatch, requests: bool = True):
        self.built, self.reads, self.vm, self.copies, self.questions = [], [], [], 0, 0
        self.requests = requests
        build = ui.App._build
        monkeypatch.setattr(ui.App, "_build", lambda app, key, fn, lock: self.note(self.built, key) or build(app, key, fn, lock))
        for cls in (eventstore.SQLiteEvents, eventstore.VictoriaLogs):
            query = cls.query
            monkeypatch.setattr(cls, "query", lambda s, t, q, *a, f=query: self.note(self.reads, q) or f(s, t, q, *a))
        # vm-wow's (the talent reads, the fingerprint): none in a request either.
        query = stores.Store.profile_query
        monkeypatch.setattr(stores.Store, "profile_query", lambda s, q, f=query: self.note(self.vm, q) or f(s, q))
        for name in ("run", "rows"):
            fn = getattr(semantic, name)
            monkeypatch.setattr(semantic, name, lambda *a, f=fn, **k: self.note("questions") or f(*a, **k))
        made = copies.build
        monkeypatch.setattr(copies, "build", lambda *a, **k: self.note("copies") or made(*a, **k))

    def note(self, what, item=None) -> None:
        if self.requests and "process_request_thread" not in threading.current_thread().name:
            return
        if isinstance(what, list):
            what.append(item)
        else:
            setattr(self, what, getattr(self, what) + 1)

    def done(self) -> dict:
        return {"builds": self.built, "store reads": len(self.reads), "vm-wow reads": len(self.vm),
                "copies made": self.copies, "semantic questions": self.questions}


NONE = {"builds": [], "store reads": 0, "vm-wow reads": 0, "copies made": 0, "semantic questions": 0}


def said(what: str, seconds: float) -> None:
    """A time, in the run's warnings summary: measured, never a limit."""
    warnings.warn(f"{what}: {seconds:.2f} s", stacklevel=2)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("budget")
    env, vl = D.store_env("sqlite", D.rows_for("full"), tmp)
    env.update(BIND="127.0.0.1", AUTH="none", VIEW="full", MODEL3D="off", DEFAULT_CHAR=D.CHAR,
               ANALYSIS_STATE_DIR=str(tmp / "state"), WOW_ITEMS="off")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(prebuilt, "released", lambda: True)  # a source checkout reads no set back
        yield env
    vl.close()


def walk(name: str, levels) -> list[str]:
    """What the page asks for on open and per tab (web/app.js), with the
    gear page's other modes, but what is per request by design: the talent
    history (one vm-wow read, ui.App.talent_history) and the analysis (its
    run file)."""
    q = urllib.parse.quote(name)
    return ["/api/config", "/api/chars", f"/api/char?name={q}", "/api/market", "/api/prices",
            f"/api/gear?name={q}", f"/api/loot?name={q}", f"/api/dungeons?name={q}", f"/api/meta?name={q}",
            f"/api/plan?char={q}", f"/api/people?name={q}", f"/api/overview?name={q}",
            f"/api/timeline?name={q}", f"/api/journal?name={q}", f"/api/news?name={q}", f"/api/fights?name={q}",
            f"/api/gear?name={q}&mode=pvp", f"/api/gear?name={q}&mode=pve&pvp=1",
            *[f"/api/snapshot?name={q}&level={lv}" for lv in levels]]


def timed(srv, path) -> tuple[float, dict]:
    t = time.perf_counter()
    code, _, body = srv.get(path)
    ms = (time.perf_counter() - t) * 1000
    assert code == 200, (path, code, body[:200])
    return ms, json.loads(body)


def same(d):
    """An answer as compared: when it was worked out aside."""
    if isinstance(d, dict):
        return {k: same(v) for k, v in d.items() if k not in ("generated_at", "stale")}
    if isinstance(d, list):
        return [same(v) for v in d]
    return d


@pytest.fixture(scope="module")
def built(demo, cold):
    app = ui.App(demo)
    app.prebuilt.watched = True  # the builder lists it (prebuilt.start): its requests read the set
    t = time.perf_counter()
    why = app.prebuilt.check()
    took = time.perf_counter() - t
    return app, why, took


@pytest.fixture(scope="module")
def cold(demo, run_app_module):
    """The first walk of the module, before any set: every answer worked out
    when asked (the copy built by the first)."""
    app = ui.App({**demo, "ANALYSIS_STATE_DIR": demo["ANALYSIS_STATE_DIR"] + "-cold"})  # no set to read
    srv = run_app_module(app)
    levels = json.loads(srv.get(f"/api/timeline?name={urllib.parse.quote(D.CHAR)}")[2])["levels"]
    assert levels
    out = {}
    for path in walk(D.CHAR, levels):
        out[path] = timed(srv, path)
    return out


@pytest.fixture(scope="module")
def run_app_module():
    from tests.conftest import Running

    started = []

    def start(app):
        started.append(Running(app))
        return started[-1]

    yield start
    for r in started:
        r.close()


def test_the_set_builds(built):
    _, why, took = built
    assert why == "first build"
    said("the page's set build", took)


def test_with_a_builder_a_request_waits_for_the_set_and_never_works_it_out(demo, cold, run_app_module, monkeypatch):
    """No set yet (a first start): every answer is the placeholder, with no
    work; once the builder's build is in, every answer is the set's, with
    none either. The walk worked out when asked (an App with no builder)
    is said for comparison."""
    said("the walk worked out when asked", sum(ms for ms, _ in cold.values()) / 1000)
    app = ui.App({**demo, "ANALYSIS_STATE_DIR": demo["ANALYSIS_STATE_DIR"] + "-first"})
    app.prebuilt.watched = True  # the builder lists it (prebuilt.start)
    srv = run_app_module(app)
    work = Work(monkeypatch)
    for path in cold:
        if path == "/api/config":  # the page's settings: no answer of the set
            continue
        code, _, body = srv.get(path)
        assert code == 503 and json.loads(body)["why"] == "first", (path, code, body[:200])
    assert work.done() == NONE, work.done()
    assert app.prebuilt.check() == "first build"
    work = Work(monkeypatch)
    for path, (_, fresh) in cold.items():
        assert same(timed(srv, path)[1]) == same(fresh), path
    assert work.done() == NONE, work.done()


def test_every_answer_from_the_set_is_the_one_worked_out_when_asked(built, cold, run_app_module, monkeypatch):
    app = built[0]
    srv = run_app_module(app)
    work = Work(monkeypatch)
    total = 0.0
    for path, (_, fresh) in cold.items():
        ms, got = timed(srv, path)
        total += ms
        assert same(got) == same(fresh), f"{path}: the set's answer differs from the one worked out when asked"
    said("the walk from the set", total / 1000)
    assert work.done() == NONE, f"a request on an unchanged store worked: {work.done()}"


def test_a_restart_serves_from_disk_without_building(demo, built, cold, run_app_module, monkeypatch):
    """The set read back from disk, with the event cache past its FRESH_S
    (CI's set build alone took 31.5 s): /api/fights then refreshed the
    cache in the request, one count over the whole history (861 ms on CI,
    1 Dec 2026). Now no request reads a store at all."""
    again = ui.App(demo)
    again.prebuilt.watched = True
    eventcache.shared(again.store).expire()
    work = Work(monkeypatch)
    srv = run_app_module(again)
    took = {}
    for path, (_, fresh) in cold.items():
        ms, got = timed(srv, path)
        took[path.split("?")[0]] = max(round(ms), took.get(path.split("?")[0], 0))
        assert same(got) == same(fresh), path
    # Each answer's time in the run's log (the warnings summary).
    warnings.warn(f"after a restart, ms per answer: {took}", stacklevel=1)
    assert work.done() == NONE, f"worked after a restart: {work.done()}"
    # Nothing moved while it was down: the first check builds nothing but
    # the market's two answers, on their own clock (a full rebuild then held
    # the first page's per-request answers 15 s on real data).
    assert again.prebuilt.check() == "market"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_a_costly_tool_answer_reads_no_events_again(demo, built, name, monkeypatch):
    """Worked out at every call, as on main (the MCP is not served from the
    set): each carries the clock (rested XP, time to the next level, the
    price scans' days ago). A warm call reads the copy it made: no copy
    made again, and only its lookups read the store."""
    ctx = T.Ctx(store=MStore.from_env(demo), default_char=D.CHAR, env=demo)
    first = T.call(ctx, name, {})  # the copy and the caches warm
    work = Work(monkeypatch, requests=False)
    t = time.perf_counter()
    again = T.call(ctx, name, {})
    said(f"{name} warm", time.perf_counter() - t)
    done = work.done()
    assert (done["store reads"], done["copies made"]) == (TOOLS[name], 0), (done, work.reads)
    assert again == first


def moved(a, b, path=""):
    """Every leaf path where two answers differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [p for k in sorted(set(a) | set(b)) for p in moved(a.get(k), b.get(k), f"{path}/{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p for i, (x, y) in enumerate(zip(a, b, strict=True)) for p in moved(x, y, f"{path}/{i}")]
    return [] if a == b else [path]


# What a moving window counts, in the answers of the set: served as built
# from `until` (the next instant one drops a row) to the end of the rebuild
# then. Nothing else may differ from a fresh answer at any time.
WINDOWED = {"cheap_under_copper"}


@pytest.mark.parametrize("later,check", [(3600, True), (86400, False), (86400, True)],
                         ids=["an hour later", "a day later, before its rebuild", "a day later"])
def test_a_kept_answer_later_equals_the_one_worked_out_then(demo, built, cold, run_app_module, later, check):
    """The set built at T, read back by a restart and served at T + `later`
    on the same store, against every answer worked out fresh at T + `later`.
    The clock's part (rested XP, auction "days ago" and the words made from
    them, a scan past its window) is applied per request (prebuilt.on_top).
    What a moving window counts (the gold per level over 30 days, the price
    list's days, a listing leaving the sale) is rebuilt at the set's `until`:
    equal at any time except between `until` and the end of that rebuild,
    which is why the builder's check runs first, as it does every minute.
    A failure lists every field that moved."""
    t = D.now() + timedelta(seconds=later)
    with time_machine.travel(t, tick=False):
        fresh = ui.App({**demo, "ANALYSIS_STATE_DIR": demo["ANALYSIS_STATE_DIR"] + f"-fresh-{later}"})
        fsrv = run_app_module(fresh)
        again = ui.App(demo)  # the set built at T, from disk
        assert again.prebuilt.get(f"char:{D.CHAR}") is not None
        why = again.prebuilt.check() if check else "not checked"
        if not check:
            assert again.prebuilt.until <= t.timestamp()  # inside the named window
        elif later < 86400:
            # Nothing but the clock moved, and no window dropped a row yet:
            # the market's two answers alone, on their own clock.
            assert again.prebuilt.until > t.timestamp() and why == "market", (why, again.prebuilt.until)
        else:  # the UTC day moved (data_mark): built again, as every day
            assert why == "new data", why
        computed = []
        build = again._build
        again._build = lambda key, fn, lock: computed.append(key) or build(key, fn, lock)
        srv = run_app_module(again)
        diffs = {}
        for path in cold:
            got = timed(srv, path)[1]
            want = timed(fsrv, path)[1]
            paths = [p for p in moved(same(got), same(want)) if check or p.rsplit("/", 1)[-1] not in WINDOWED]
            if paths:
                diffs[path] = paths[:8]
        assert not diffs, f"kept answers at T + {later} s differ from fresh ones: {diffs}"
        assert computed == [], f"worked out instead of served: {computed}"


def test_the_page_and_the_mcp_say_the_same_rested_xp_later(demo, built):
    """At T + 1 h, the Dungeons panel's rested XP from the set (moved on by
    the clock) is the planner's, as plan_session says it at that instant."""
    with time_machine.travel(D.now() + timedelta(hours=1), tick=False):
        app = built[0]  # its set built at T, in memory
        assert app.prebuilt.get(f"dungeons:{D.CHAR}") is not None
        page = app.dungeons(D.CHAR)["rested_estimate_xp"]
        ctx = T.Ctx(store=MStore.from_env(demo), default_char=D.CHAR, env=demo)
        said = T.call(ctx, "plan_session", {"hours": 2})["facts"]["start.rested"]
    assert page and int(str(said).replace(",", "")) == page, (page, said)
