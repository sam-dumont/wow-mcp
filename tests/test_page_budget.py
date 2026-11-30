"""The page's and the MCP's time budget on the demo (wowstats.prebuilt, the
answers kept on disk, and wowstats.mcp.tools KEPT), and the acceptance test of
both: every answer served from the set, or kept, equals the one worked out
when asked.

Limits are about 3x what the owner's Mac measured on 30 Nov 2026 with the
whole suite beside it (CI runners are slower). A failure names the endpoint,
its time and its limit. The demo here is one character, so SET_BUILD_S is
one character's set: the kit's nine-character demo (dev/seed.py) took 144 s,
16 s a character. The module costs about 40 s: one set build, one cold walk,
the MCP answers twice."""

from __future__ import annotations

import json
import time
import urllib.parse

import pytest

from tests import degraded as D
from wowstats import prebuilt, ui
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore

pytestmark = pytest.mark.usefixtures("demo_clock")

SET_BUILD_S = 60.0  # one character's set: 18 s first build, 8.5 s again, on the owner's Mac
FROM_SET_MS = 50.0  # each endpoint served from the set
WALK_FROM_SET_S = 1.0
COLD_CHAR_S = 30.0  # /api/char on a fresh process, before any set
COLD_WALK_S = 60.0
TOOL_S = {"next_moves": 3.0, "character_summary": 4.0, "gear": 1.0}  # warm: 1.05 s, 0.3 to 1.4 s, 0.2 s
KEPT_MS = 50.0  # a kept tool answer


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
    """What the page asks for on open and per tab (web/app.js)."""
    q = urllib.parse.quote(name)
    return ["/api/config", "/api/chars", f"/api/char?name={q}", "/api/market", "/api/prices",
            f"/api/gear?name={q}", f"/api/loot?name={q}", f"/api/dungeons?name={q}", f"/api/meta?name={q}",
            f"/api/talents?name={q}", f"/api/plan?char={q}", f"/api/people?name={q}", f"/api/overview?name={q}",
            f"/api/timeline?name={q}", f"/api/journal?name={q}", f"/api/news?name={q}",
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
    assert took < SET_BUILD_S, f"the page's set took {took:.1f} s to build (limit {SET_BUILD_S} s)"


def test_the_cold_path_stays_under_its_budget(cold):
    char_ms = cold[f"/api/char?name={urllib.parse.quote(D.CHAR)}"][0]
    assert char_ms / 1000 < COLD_CHAR_S, f"/api/char before any set: {char_ms / 1000:.1f} s (limit {COLD_CHAR_S} s)"
    total = sum(ms for ms, _ in cold.values()) / 1000
    assert total < COLD_WALK_S, f"the walk before any set: {total:.1f} s (limit {COLD_WALK_S} s)"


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
        assert ms < FROM_SET_MS, f"{path} from the set: {ms:.0f} ms (limit {FROM_SET_MS:.0f} ms)"
        assert same(got) == same(fresh), f"{path}: the set's answer differs from the one worked out when asked"
    assert total / 1000 < WALK_FROM_SET_S, f"the walk from the set: {total:.0f} ms (limit {WALK_FROM_SET_S * 1000:.0f} ms)"
    assert computed == [], f"a request on an unchanged store worked out: {computed}"


def test_a_restart_serves_from_disk_without_building(demo, built, cold, run_app_module):
    again = ui.App(demo)
    computed = []
    build = again._build
    again._build = lambda key, fn, lock: computed.append(key) or build(key, fn, lock)
    srv = run_app_module(again)
    for path, (_, fresh) in cold.items():
        ms, got = timed(srv, path)
        assert ms < FROM_SET_MS, f"{path} after a restart: {ms:.0f} ms (limit {FROM_SET_MS:.0f} ms)"
        assert same(got) == same(fresh), path
    assert computed == [], f"worked out after a restart: {computed}"
    assert again.prebuilt.check() in ("market", None)  # the market on its own clock, nothing else


@pytest.mark.parametrize("name", sorted(TOOL_S))
def test_a_costly_tool_answer_is_under_its_budget_and_kept_equal(demo, built, name):
    ctx = T.Ctx(store=MStore.from_env(demo), default_char=D.CHAR, env=demo)
    T._KEPT.clear()
    saved = prebuilt._EPOCH.pop(prebuilt._store_key(ctx.store), None)
    try:
        T.call(ctx, name, {})  # the copy and the caches warm
        t = time.perf_counter()
        fresh = T.call(ctx, name, {})  # no builder for this store yet: worked out
        took = time.perf_counter() - t
    finally:
        if saved is not None:
            prebuilt._EPOCH[prebuilt._store_key(ctx.store)] = saved
    assert took < TOOL_S[name], f"{name} warm: {took:.2f} s (limit {TOOL_S[name]} s)"
    prebuilt.bump(ctx.store)
    first = T.call(ctx, name, {})
    t = time.perf_counter()
    kept = T.call(ctx, name, {})
    ms = (time.perf_counter() - t) * 1000
    assert ms < KEPT_MS, f"{name} kept: {ms:.0f} ms (limit {KEPT_MS:.0f} ms)"
    assert kept == first == fresh, f"{name}: the kept answer differs from the one worked out when asked"


def test_the_publisher_takes_the_server_s_set_when_it_fits(demo, built):
    """publish.server_set: the full-view bundle's answers come from the
    server's set (gear advice ran 50 times per publish), equal to the ones
    the publisher works out without it; another gear setting, or data that
    moved, and it works them out."""
    from wowstats import gearmode, publish

    def publisher():
        env = {**demo, "BIND": "127.0.0.1", "AUTH": "none", "MCP_PUBLIC_URL": "", "MCP_AUTH": "",
               gearmode.PUBLISHED: gearmode.for_publish(demo)}
        return ui.App({**env, "VIEW": "full"}), env

    app, env = publisher()
    assert publish.server_set(app, env)
    fresh, _ = publisher()
    fresh.prebuilt.answers, fresh.prebuilt._read = None, True
    name = D.CHAR
    for ask in (lambda a: a.char(name), lambda a: a.journal(name), lambda a: a.gear(name, None),
                lambda a: a.overview(name), lambda a: a.timeline(name), lambda a: a.loot(name),
                lambda a: a.dungeons(name), lambda a: a.talent_history(name),
                lambda a: a.snapshot(name, built[0].prebuilt.answers[f"timeline:{name}"]["levels"][0])):
        assert same(ask(app)) == same(ask(fresh))
    other, _ = publisher()
    assert not publish.server_set(other, {**env, "ANALYSIS_STATE_DIR": demo["ANALYSIS_STATE_DIR"] + "-elsewhere",
                                          gearmode.PUBLISHED: {"chars": {name: "pvp"}, "pvp": []}})
