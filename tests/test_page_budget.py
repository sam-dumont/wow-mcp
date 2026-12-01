"""The page's and the MCP's time budget on the demo (wowstats.prebuilt, the
answers kept on disk), and the acceptance test: every answer served from the
set equals the one worked out when asked.

Limits are about 3x what CI's runner measured on 30 Nov 2026 (the owner's
Mac is about twice as fast), each scaled by how slow the machine is when the
module starts (tests/runner_speed.py: 1 on a normal runner, at most 3): a slow runner holds them, a set that stopped
serving does not (the computed == [] counts say that on any machine). A failure names the endpoint,
its time and its limit. The demo here is one character, so SET_BUILD_S is
one character's set: the kit's nine-character demo (dev/seed.py) took 144 s,
16 s a character. The module costs about 40 s: one set build, one cold walk,
the MCP answers twice."""

from __future__ import annotations

import json
import time
import urllib.parse
import warnings
from datetime import timedelta

import pytest
import time_machine

from tests import degraded as D
from tests.runner_speed import factor, limit, measured, said
from wowstats import prebuilt, ui
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("runner_speed", "demo_clock")

SET_BUILD_S = 60.0  # one character's set: 18 s first build, 8.5 s again, on the owner's Mac
FROM_SET_MS = 250.0  # each endpoint served from the set: up to 63 ms on the runner, 2 ms here
WALK_FROM_SET_S = 3.0  # 1.02 s on the runner
COLD_CHAR_S = 30.0  # /api/char on a fresh process, before any set
COLD_WALK_S = 60.0
TOOL_S = {"next_moves": 8.0, "character_summary": 6.0, "gear": 3.0}  # warm, the runner: about 2.5, 1.5, 0.8 s


@pytest.fixture(scope="module")
def runner_speed():
    """This machine's speed, timed before the module's fixtures load it, and
    said in the run's warnings summary."""
    warnings.warn(f"runner speed: reference workload {measured():.3f} s, limits x {factor():.2f}", stacklevel=1)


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
    talent history, read from vm-wow per request (ui.App.talent_history),
    and the analysis, read from its run file per request."""
    q = urllib.parse.quote(name)
    return ["/api/config", "/api/chars", f"/api/char?name={q}", "/api/market", "/api/prices",
            f"/api/gear?name={q}", f"/api/loot?name={q}", f"/api/dungeons?name={q}", f"/api/meta?name={q}",
            f"/api/plan?char={q}", f"/api/people?name={q}", f"/api/overview?name={q}",
            f"/api/timeline?name={q}", f"/api/journal?name={q}", f"/api/news?name={q}", f"/api/fights?name={q}",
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


def test_the_set_builds_under_its_budget(built):
    _, why, took = built
    assert why == "first build"
    assert took < limit(SET_BUILD_S), said("the page's set build", took, SET_BUILD_S)


def test_the_cold_path_stays_under_its_budget(cold):
    char_ms = cold[f"/api/char?name={urllib.parse.quote(D.CHAR)}"][0]
    assert char_ms / 1000 < limit(COLD_CHAR_S), said("/api/char before any set", char_ms / 1000, COLD_CHAR_S)
    total = sum(ms for ms, _ in cold.values()) / 1000
    assert total < limit(COLD_WALK_S), said("the walk before any set", total, COLD_WALK_S)


def test_every_answer_from_the_set_is_fast_and_the_one_worked_out_when_asked(built, cold, run_app_module):
    app = built[0]
    srv = run_app_module(app)
    computed = []
    build = app._build
    app._build = lambda key, fn, lock: computed.append(key) or build(key, fn, lock)
    total = 0.0
    for path, (_, fresh) in cold.items():
        ms, got = timed(srv, path)
        total += ms
        assert ms < limit(FROM_SET_MS), said(f"{path} from the set", ms, FROM_SET_MS, "ms")
        assert same(got) == same(fresh), f"{path}: the set's answer differs from the one worked out when asked"
    assert total / 1000 < limit(WALK_FROM_SET_S), said("the walk from the set", total / 1000, WALK_FROM_SET_S)
    assert computed == [], f"a request on an unchanged store worked out: {computed}"


def test_a_restart_serves_from_disk_without_building(demo, built, cold, run_app_module):
    again = ui.App(demo)
    computed = []
    build = again._build
    again._build = lambda key, fn, lock: computed.append(key) or build(key, fn, lock)
    srv = run_app_module(again)
    took = {}
    for path, (_, fresh) in cold.items():
        ms, got = timed(srv, path)
        took[path.split("?")[0]] = max(round(ms), took.get(path.split("?")[0], 0))
        assert ms < limit(FROM_SET_MS), said(f"{path} after a restart", ms, FROM_SET_MS, "ms") + f"; so far: {took}"
        assert same(got) == same(fresh), path
    # Each answer's time in the run's log, passed or not (the warnings summary).
    warnings.warn(f"after a restart, ms per answer: {took}", stacklevel=1)
    assert computed == [], f"worked out after a restart: {computed}"
    # Nothing moved while it was down: the first check builds nothing but
    # the market's two answers, on their own clock (a full rebuild then held
    # the first page's per-request answers 15 s on real data).
    assert again.prebuilt.check() == "market"


@pytest.mark.parametrize("name", sorted(TOOL_S))
def test_a_costly_tool_answer_is_under_its_budget(demo, built, name):
    """Worked out at every call, as on main: each carries the clock
    (rested XP, time to the next level, the price scans' days ago)."""
    ctx = T.Ctx(store=MStore.from_env(demo), default_char=D.CHAR, env=demo)
    first = T.call(ctx, name, {})  # the copy and the caches warm
    t = time.perf_counter()
    again = T.call(ctx, name, {})
    took = time.perf_counter() - t
    assert took < limit(TOOL_S[name]), said(f"{name} warm", took, TOOL_S[name])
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
            ms, got = timed(srv, path)
            want = timed(fsrv, path)[1]
            paths = [p for p in moved(same(got), same(want)) if check or p.rsplit("/", 1)[-1] not in WINDOWED]
            if paths:
                diffs[path] = paths[:8]
            if why in ("market", "not checked"):
                assert ms < limit(FROM_SET_MS), said(f"{path} from the set, moved on", ms, FROM_SET_MS, "ms")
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
