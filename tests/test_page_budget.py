"""The page's work on the demo (wow_forever_coach.prebuilt, the answers kept on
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

import functools
import json
import math
import threading
import time
import urllib.parse
import warnings
from datetime import timedelta

import pytest
import time_machine

from tests import degraded as D
from tests.conftest import build_whole
from wow_forever_coach import eventcache, eventstore, prebuilt, stores, ui
from wow_forever_coach.analysis import copies, semantic
from wow_forever_coach.mcp import reads
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore

# A module fixture here builds a whole set (31.5 s on CI's runner for the
# one-character demo, 1 Dec 2026): pytest-timeout's func_only keeps that
# setup out of the per-test --timeout (ci.yml), so the bound on it is the
# job's timeout-minutes.
# It needs every answer: the walk compares each one from the set with the one worked out when asked.
pytestmark = [pytest.mark.usefixtures("demo_clock"), pytest.mark.timeout(func_only=True)]

# A warm MCP call's store reads: the MCP works its answers out at every
# call (not served from the set; its own cut is the owner's to decide). The
# reads are the roster's and the character's realm and faction lookups.
# next_moves: none, its Overview is the one the first call worked out (sam-dumont/wow-mcp#752).
TOOLS = {"character_summary": 1, "gear": 1, "next_moves": 0}


BUILDER = "prebuilt"  # the builder's thread (prebuilt.start; screenshots.full_view)


class Work:
    """What the requests did while it is open, in any thread (a route's own
    pool included): App builds (the keys), event-store reads (the store
    client: wow_forever_coach.eventstore's backends), vm-wow and other HTTP store
    reads (stores.http_get), copies of the events made, semantic-layer
    questions. The builder's own work is not counted: its thread, and what
    it hands a pool (the submitter's thread passed on with the task), so a
    test can count while the set is still being built."""

    def __init__(self, monkeypatch):
        import concurrent.futures as cf

        self.built, self.reads, self.vm, self.copies, self.questions = [], [], [], 0, 0
        self.origin = threading.local()
        submit = cf.ThreadPoolExecutor.submit

        def passed_on(pool, fn, *a, **k):
            by = self.by()

            def run(*a, **k):
                was, self.origin.by = getattr(self.origin, "by", None), by
                try:
                    return fn(*a, **k)
                finally:
                    self.origin.by = was
            return submit(pool, run, *a, **k)

        monkeypatch.setattr(cf.ThreadPoolExecutor, "submit", passed_on)
        build = ui.App._build
        monkeypatch.setattr(ui.App, "_build", lambda app, key, fn, lock: self.mine() and self.built.append(key)
                            or build(app, key, fn, lock))
        for cls in (eventstore.SQLiteEvents, eventstore.VictoriaLogs):
            query = cls.query
            monkeypatch.setattr(cls, "query", lambda s, t, q, *a, f=query: self.mine() and self.reads.append(q)
                                or f(s, t, q, *a))
        get = stores.http_get
        monkeypatch.setattr(stores, "http_get", lambda url, *a, f=get, **k: self.mine() and self.vm.append(url)
                            or f(url, *a, **k))
        for name in ("run", "rows"):
            fn = getattr(semantic, name)
            monkeypatch.setattr(semantic, name, lambda *a, f=fn, **k: self.note("questions") or f(*a, **k))
        made = copies.build
        monkeypatch.setattr(copies, "build", lambda *a, **k: self.note("copies") or made(*a, **k))

    def by(self) -> str:
        return getattr(self.origin, "by", None) or threading.current_thread().name

    def mine(self) -> bool:
        return self.by() != BUILDER

    def note(self, what) -> None:
        if self.mine():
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
    """What the page asks for on open and per tab (web/app.js), but the
    analysis, read from its run file per request, and the gear page's other
    modes (variants: worked out on their first request, sam-dumont/wow-mcp#752)."""
    q = urllib.parse.quote(name)
    return ["/api/config", "/api/chars", f"/api/char?name={q}", "/api/market", "/api/prices",
            f"/api/gear?name={q}", f"/api/loot?name={q}", f"/api/dungeons?name={q}", f"/api/meta?name={q}",
            f"/api/plan?char={q}", f"/api/people?name={q}", f"/api/overview?name={q}",
            f"/api/timeline?name={q}", f"/api/journal?name={q}", f"/api/news?name={q}", f"/api/fights?name={q}",
            f"/api/talents?name={q}", *[f"/api/snapshot?name={q}&level={lv}" for lv in levels]]


def variants(name: str) -> list[str]:
    """The gear page's other modes: in no set, worked out on request."""
    q = urllib.parse.quote(name)
    return [f"/api/gear?name={q}&mode=pvp", f"/api/gear?name={q}&mode=pve&pvp=1"]


def settled(srv, path) -> tuple[int, dict]:
    """A variant's answer once worked out: "Working this view out" (503,
    why variant) until then, as the page retries it."""
    for _ in range(1200):
        code, _, body = srv.get(path)
        if code != 503 or json.loads(body).get("why") != "variant":
            break
        time.sleep(0.05)
    assert code == 200, (path, code, body[:200])
    return code, json.loads(body)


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
    why = build_whole(app)  # a failure names the stage and /healthz, not a timeout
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
    for path in walk(D.CHAR, levels) + variants(D.CHAR):
        out[path] = timed(srv, path)
    return out


def test_a_gear_variant_is_worked_out_on_its_first_request_then_served(built, cold, run_app_module, monkeypatch):
    """Not in the set: the first request says it is being worked out (no
    wait on a build), the answer is the one worked out when asked, and the
    next request is served with no work."""
    srv = run_app_module(built[0])
    for path in variants(D.CHAR):
        code, _, body = srv.get(path)
        assert code == 503 and json.loads(body)["line"] == "Working this view out.", (path, code)
        assert same(settled(srv, path)[1]) == same(cold[path][1]), path
        work = Work(monkeypatch)
        assert same(timed(srv, path)[1]) == same(cold[path][1]), path
        assert work.done() == NONE, work.done()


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
        if path not in variants(D.CHAR):
            assert same(timed(srv, path)[1]) == same(fresh), path
    assert work.done() == NONE, work.done()


def test_every_answer_from_the_set_is_the_one_worked_out_when_asked(built, cold, run_app_module, monkeypatch):
    app = built[0]
    srv = run_app_module(app)
    work = Work(monkeypatch)
    total = 0.0
    for path, (_, fresh) in cold.items():
        if path in variants(D.CHAR):
            continue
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
        if path in variants(D.CHAR):
            continue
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
    made again, and only its lookups read the store.

    The two calls are compared inside one freshness window, whatever the
    machine's load: the event cache counts the hours again once its rows are
    eventcache.FRESH_S (30 s) old, and the prices are read again after as
    long (views.py). In a full parallel run the warm call came after the
    window and read the store 8 times, not 1 (sam-dumont/wow-mcp#490); with the window shrunk
    to 0.2 s it does so every time. That refresh is
    tests/test_bounded_reads.py's to check.

    The module-wide answer caches start empty: an entry an earlier test in
    the same worker left (the plan's inputs, 120 s; the shared Views' and the
    missing lists', 60 s) served the first call and ran out before the warm
    one, which then read the store again (9 reads, not 4, on main after sam-dumont/wow-mcp#621
    reshuffled the shards)."""
    from wow_forever_coach.plan import planner

    monkeypatch.setattr(planner, "_CACHE", {})
    monkeypatch.setattr(reads, "_VIEWS", {})
    monkeypatch.setattr(reads, "_MISSING", {})
    monkeypatch.setattr(eventcache, "FRESH_S", math.inf)
    monkeypatch.setattr(eventcache, "EventCache", functools.partial(eventcache.EventCache, fresh_s=math.inf))
    for cache in list(eventcache._SHARED.values()):  # the caches the module's set already made
        monkeypatch.setattr(cache, "fresh_s", math.inf)
    ctx = T.Ctx(store=MStore.from_env(demo), default_char=D.CHAR, env=demo)
    first = T.call(ctx, name, {})  # the copy and the caches warm
    work = Work(monkeypatch)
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
            if path in variants(D.CHAR):
                continue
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


def _route_work(kind, app):
    """Work a route could be made to do again: each must show in Work."""
    name_ok = {
        "build": lambda n: app.cached("probe:" + n, lambda: app.views.loot(n)),  # an answer built in the request
        "chars": lambda n: app.views.chars(),  # store reads in the Views' own pool threads (review of sam-dumont/wow-mcp#474)
        "timeline": lambda n: app.views.timeline(n),
        "talents": lambda n: app.talent_history(n),  # the live talent history: event and vm-wow reads
        "copy": lambda n: (copies.clear(), app.talent_history(n, live=False)),  # a copy of the events made
    }[kind]

    def run(n):
        watched = app.prebuilt.watched
        app.prebuilt.watched = False  # past the guard in App.cached: the route computes
        try:
            name_ok(n)
        finally:
            app.prebuilt.watched = watched
    return run


@pytest.mark.parametrize("kind", ["build", "chars", "timeline", "talents", "copy"])
def test_the_count_sees_a_route_that_works_again(kind, built, run_app_module, monkeypatch):
    """The counting tests above are only worth their zeros if a route that
    works something out again turns them red: five such breakages."""
    app = built[0]
    srv = run_app_module(app)
    loot, side = ui.Page.loot, _route_work(kind, app)
    monkeypatch.setattr(ui.Page, "loot", lambda self, n: (side(n), loot(self, n))[1])
    eventcache.shared(app.store).expire()  # nothing kept from the build answers it
    work = Work(monkeypatch)
    assert srv.get(f"/api/loot?name={urllib.parse.quote(D.CHAR)}")[0] == 200
    assert work.done() != NONE, kind


def test_the_builder_stores_the_fact_pack_and_a_run_reads_it_without_computing(built, monkeypatch):
    """The play analysis' facts are built with the page's answers, once per
    data change, with their hash (lanes.build, prebuilt.facts): a run opens
    on the stored pack and works none of it out, counted like the page's
    work above. The workspace a run opens for its own questions (play_sql)
    is not the pack's and not counted here."""
    from wow_forever_coach.analysis import drive, lanes

    app = built[0]
    build_whole(app)  # the module's earlier tests change choices the pack is built under: brought up to date
    stored = prebuilt.facts(app.analysis_env, D.CHAR)
    assert stored is not None and stored["hash"] == lanes.digest(stored["pack"])
    assert len(stored["pack"]["lanes"]) == len(lanes.LANES)
    counted = {"build": 0, "pack": 0}
    for name in counted:
        fn = getattr(lanes, name)

        def count(*a, _n=name, _f=fn, **k):
            counted[_n] += 1
            return _f(*a, **k)
        monkeypatch.setattr(lanes, name, count)
    drive._WS.clear()
    out = drive.brief(app.analysis_env, D.CHAR, store=app.store)
    assert out["next"]["pass"] == "lane"
    run = json.loads(drive._run_path(app.analysis_env, D.CHAR).read_text())
    assert run["pack_hash"] == stored["hash"] and counted == {"build": 0, "pack": 0}


def test_a_fact_pack_that_fails_to_build_keeps_the_builders_error(built, monkeypatch):
    """What the run's last try and /admin say (prebuilt.facts' NotBuilt):
    the error of the pack's last build, gone once one succeeds."""
    from wow_forever_coach.analysis import lanes

    app = built[0]
    key = prebuilt.facts_key(D.CHAR)
    real = lanes.build
    monkeypatch.setattr(lanes, "build", lambda *a, **k: (_ for _ in ()).throw(ValueError("no level rows")))
    app._building.answers = {}
    try:
        with pytest.raises(ValueError):
            app.facts(D.CHAR)
        assert app.prebuilt.fact_errors[key] == "ValueError: no level rows"
        monkeypatch.setattr(lanes, "build", real)
        app._building.answers = {}
        assert app.facts(D.CHAR)["hash"] and key not in app.prebuilt.fact_errors
    finally:
        app._building.answers = None


def test_a_kept_analysis_written_leaves_the_facts_served_and_carried(built, monkeypatch):
    """The review of sam-dumont/wow-mcp#480: one character's run writes its analysis, and the
    next character's facts read as being prepared, so its run didn't start.
    The facts read the data and the gear choices only: an analysis written
    leaves them served, and the rebuild it starts carries them as they were
    worked out (their own time); any other trigger of the builder works them
    out again (the delta review: a day roll carried them under a new time);
    a gear choice makes them stale."""

    from pathlib import Path

    from wow_forever_coach import gearmode
    from wow_forever_coach.analysis import lanes

    app = built[0]
    build_whole(app)
    key = prebuilt.facts_key(D.CHAR)
    before = prebuilt.facts(app.analysis_env, D.CHAR)
    from wow_forever_coach.analysis import statefiles

    # Where the set's answers read it (their recorded inputs): the module's
    # cold App shares the event store and its caches, so that may be its folder.
    name = statefiles.char_dir(app.analysis_env, D.CHAR).name
    read = sorted({t[5:] for d in app.prebuilt.deps.values() for t in d
                   if t.startswith("file:") and t.endswith(f"/{name}/{statefiles.STATE_FILE}")})
    kept = Path(read[0]) if read else statefiles.char_dir(app.analysis_env, D.CHAR) / statefiles.STATE_FILE
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps({"char": D.CHAR, "findings": {}, "written": time.time()}))
    assert app.prebuilt.why_not(None) == "changed"  # the answers that show findings wait for the rebuild
    assert app.prebuilt.why_not(key) is None and prebuilt.facts(app.analysis_env, D.CHAR)["hash"] == before["hash"]
    built_ = []
    real = lanes.build
    monkeypatch.setattr(lanes, "build", lambda *a, **k: built_.append(1) or real(*a, **k))
    made_at = app.prebuilt.answers[key]["generated_at"]
    build_whole(app)
    assert built_ == [] and prebuilt.facts(app.analysis_env, D.CHAR)["hash"] == before["hash"]
    assert app.prebuilt.answers[key]["generated_at"] == made_at  # when it was worked out, not carried

    # Every trigger of the builder's own list, a new one included, works the
    # facts out again, but a state file written (Prebuilt.carries; an upload
    # this process took carries too, tests/test_answer_deps.py).
    p = app.prebuilt
    triggers = p.due(time.time(), p.mark, p.gen, p.inputs, p.hide)
    assert "changed" in triggers
    for trigger in triggers:
        alone = {r: r == trigger for r in triggers}
        assert p.carries(trigger, alone, p.mark, p.gen, p.hide) == (trigger == "changed"), trigger
    with monkeypatch.context() as mp:  # the day moved: "new data" with the same events
        mp.setattr(p, "due", lambda *a: {"new data": True})
        assert build_whole(app) == "new data"
    assert built_ and app.prebuilt.answers[key]["generated_at"] > made_at
    gearmode.save_pvp(app.analysis_env, D.CHAR, not gearmode.pvp(app.analysis_env, D.CHAR))
    assert app.prebuilt.why_not(key) == "changed"
