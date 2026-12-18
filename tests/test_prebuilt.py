"""The page's answers built once per new data (wow_forever_coach.prebuilt): a plain
open reads no store once they are in, they are the routes' own answers, a
check without new data builds nothing, and with several people each set is
its owner's alone, behind the same login checks."""

from __future__ import annotations

import base64
import json
import time
import urllib.parse
from datetime import datetime

import pytest
import time_machine

from tests.test_public_view import CHAR, PoisonStore
from tests.test_tenancy import A_CHAR, B_CHAR, FRIEND, OWNER, env, friend_ready, leaks, vl  # noqa: F401
from wow_forever_coach import prebuilt, ui
from wow_forever_coach.stores import SourceError


class CountingStore(PoisonStore):
    """The poisoned store, counting every read it answers."""

    def __init__(self):
        super().__init__()
        self.reads: list[str] = []
        self.mark = ("2026-11-17T15:11:00Z", "12")
        self.down = False

    def _count(self, what, q):
        if self.down:
            raise SourceError("VictoriaLogs unreachable")
        self.reads.append(f"{what} {q}")

    def vl(self, query, keys=(), ops=None, limit=0):
        self._count("vl", query)
        if "count() as n" in query:
            return [{"t": self.mark[0], "n": self.mark[1]}]
        return super().vl(query, keys, ops, limit)

    def vl_raw(self, base, query, start, end, limit=0):
        self._count("vl_raw", query)
        return super().vl_raw(base, query, start, end, limit)

    def vm_query(self, q):
        self._count("vm", q)
        return super().vm_query(q)

    def vm_range(self, q, start, end, step):
        self._count("vm_range", q)
        return super().vm_range(q, start, end, step)

    def profile_query(self, q):
        self._count("profile", q)
        return super().profile_query(q)


@pytest.fixture
def full(monkeypatch):
    # The Dungeons panel reads the planner's inputs from a store of its own
    # (no vm-wow): here, the same counting one.
    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    store = CountingStore()
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off"}, store=store)
    return app, store


def page_open(name: str, spec: str = "") -> list[str]:
    """What web/app.js asks for when the page opens on a character, plus the
    Journal and Timeline tabs."""
    q = urllib.parse.quote(name)
    return ["/", "/api/config", "/api/chars", f"/api/char?name={q}", "/api/market", "/api/prices",
            f"/api/gear?name={q}" + (f"&spec={spec}" if spec else ""), f"/api/loot?name={q}",
            f"/api/analysis?name={q}", f"/api/nudge?name={q}", f"/api/dungeons?name={q}", f"/api/plan?char={q}",
            f"/api/overview?name={q}", f"/api/people?name={q}", f"/api/journal?name={q}",
            f"/api/timeline?name={q}"]


def body_of(srv, path, headers=None) -> dict:
    code, _, body = srv.get(path, headers=headers)
    assert code == 200, (path, code, body[:200])
    return json.loads(body) if body.startswith(b"{") else {}


def without_clock(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("generated_at", "stale", "error")}


def before_a_rested_step(store: CountingStore) -> float:
    """5 s before the fixture's rested XP takes its next step. Rested XP
    grows by whole hours away from the last record (plan.facts.rested_after),
    so a build here and a read 15 s on straddle a step: two answers compared
    across it differ unless each is worked out at its request's instant."""
    at = datetime.fromisoformat(store.mark[0]).timestamp()  # the fixture's last record
    return at + ((time.time() - at) // 3600 + 1) * 3600 - 5


@pytest.mark.parametrize("mcp_only", [False, True])
def test_prepared_mcp_reads_no_events_and_is_scoped_to_consent(full, monkeypatch, tmp_path, mcp_only):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    from tests.mcp import fakes
    from wow_forever_coach.mcp import tools
    from wow_forever_coach.mcp.store import Store
    from wow_forever_coach.plan import facts

    app, page_store = full
    app.mcp_only = mcp_only
    with monkeypatch.context() as patch:
        patch.setitem(app.env, "ANALYSIS_STATE_DIR", str(tmp_path))
        assert app.prebuilt.path().name == ("answers-mcp-0.sqlite" if mcp_only else "answers-full-0.sqlite")
    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: page_store)
    upstream = fakes.FakeStores()
    try:
        ctx = tools.Ctx(store=Store(vl_url=upstream.url), default_char=CHAR, bnet=False, who="fixture",
                        env=app.env, prepared=app.read_mcp)
        app.mcp_context = lambda: ctx
        monkeypatch.setattr(tools, "STORED", ("levels", "gear", "deaths", "character_summary"))
        mcp_answer = app.mcp_answer
        during_build = []

        def observe(tool, char):
            if tool == "levels" and char == CHAR:
                with ThreadPoolExecutor(max_workers=1) as request:
                    for early in ("character_summary", "deaths"):
                        during_build.append((early, request.submit(tools.call, ctx, early, {}).result(timeout=30)))
            return mcp_answer(tool, char)

        monkeypatch.setattr(app, "mcp_answer", observe)
        app.prebuilt.watched = True
        # No set yet (a first build, or the first after a release with nothing carried): worked out live, never
        # "try again in 5 seconds" for the whole build (eval of 2026-12-09).
        before = tools.call(ctx, "levels", {})
        assert app.prebuilt.check() == "first build"
        assert any(k.startswith("overview:") for k in app.prebuilt.answers) is (not mcp_only)
        assert [tool for tool, _ in during_build] == ["character_summary", "deaths"]
        for tool, answer in during_build:
            assert answer == tools.call(ctx, tool, {})
        expected = tools.call(replace(ctx, prepared=None), "levels", {"char": CHAR})
        assert before == expected
        page_store.reads.clear()
        monkeypatch.setattr(ctx.store, "logs", lambda *a, **kw: pytest.fail("an MCP call read events"))
        assert tools.call(ctx, "levels", {}) == expected
        assert tools.call(ctx, "levels", {"char": CHAR}) == expected
        assert tools.call(ctx, "gear", {"char": CHAR})
        with pytest.raises(tools.ToolError, match="unknown character"):
            tools.call(ctx, "levels", {"char": "Wrong-Realm"})
        with pytest.raises(tools.ToolError, match="rebuild"):
            tools.call(replace(ctx, bnet=True), "levels", {})
        assert not page_store.reads
        app.prebuilt.changed()
        # sam-dumont/wow-mcp#689: while the person's rebuild is due, the answer it replaces,
        # marked, never a wait.
        stale = tools.call(ctx, "levels", {})
        assert stale["refreshing"] is True and stale["built_at"]
        assert {k: v for k, v in stale.items() if k not in ("refreshing", "built_at")} == expected
    finally:
        upstream.close()


def test_a_plain_open_reads_no_store_once_built(full, run_app):
    app, store = full
    assert app.prebuilt.check() == "first build"
    srv = run_app(app)
    store.reads.clear()
    paths = page_open(CHAR)
    levels = body_of(srv, f"/api/timeline?name={CHAR}")["levels"]
    assert levels, "the test needs a level to open"
    paths += [f"/api/snapshot?name={CHAR}&level={lv}" for lv in levels]
    specs = [c["key"] for c in body_of(srv, f"/api/gear?name={CHAR}")["spec"]["choices"]]
    paths += [f"/api/gear?name={CHAR}&spec={s}" for s in specs]
    for path in paths:
        body_of(srv, path)
    assert store.reads == [], f"a plain open read the stores: {store.reads[:5]}"


def test_prebuilt_answers_are_the_routes_own(full, run_app, monkeypatch):
    """Same bytes as the answer worked out when asked, at the same instant."""
    from wow_forever_coach.plan import facts

    app, store = full
    t = before_a_rested_step(store)
    with time_machine.travel(t, tick=False):
        app.prebuilt.check()
    built = run_app(app)
    live_app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off"}, store=CountingStore())
    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    live = run_app(live_app)
    assert live_app.prebuilt.answers is None
    # One instant for both reads, past the step: the kept answer is moved to
    # it, and the one worked out when asked, from the planner's inputs the
    # build gathered 15 s before (kept 120 s, planner.CACHE_S), is too.
    # The live side's first read of each path is the one compared: a second
    # comes from its own cache, moved to the clock like a kept answer.
    with time_machine.travel(t + 15, tick=False):
        for path in page_open(CHAR) + [f"/api/snapshot?name={CHAR}&level=12"]:
            if path == "/":
                continue
            assert without_clock(body_of(built, path)) == without_clock(body_of(live, path)), path
    basis = body_of(built, f"/api/dungeons?name={CHAR}")["rested_basis"]
    assert basis["at"] == datetime.fromisoformat(store.mark[0]).timestamp()  # the step the test straddles


def test_a_check_without_new_data_builds_nothing(full):
    app, store = full
    assert app.prebuilt.check(now=1000.0) == "first build"
    first = app.prebuilt.answers
    store.reads.clear()
    assert app.prebuilt.check(now=1001.0) is None
    assert app.prebuilt.answers is first
    # One stats query, vm-wow's fingerprint and its talent reads' times:
    # nothing a character's answers read.
    assert len(store.reads) == 2 + len(store.PROFILE_SERIES), store.reads
    store.mark = ("2026-11-17T15:11:00Z", "13")  # an old session sent late: same newest time, one more event
    assert app.prebuilt.check(now=1002.0) == "new data"
    assert app.prebuilt.answers is not first


def test_an_answer_that_fails_the_same_way_is_retried_once_not_every_pass(full, monkeypatch):
    # 0.16.0 on the lab: the 3D answers' RecursionError failed the same calls
    # on every pass, a few seconds each, all night with no new data.
    app, store = full
    calls = []

    def broken(name):
        calls.append(name)
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(app, "timeline", broken)
    assert app.prebuilt.check(now=1000.0) == "first build" and app.prebuilt.failed
    assert app.prebuilt.check(now=1001.0) == "retry"
    n = len(calls)
    assert app.prebuilt.check(now=1002.0) is None and len(calls) == n
    store.mark = ("2026-11-17T15:11:00Z", "13")
    assert app.prebuilt.check(now=1003.0) == "new data" and len(calls) > n
    assert app.prebuilt.check(now=1004.0) == "retry"


def test_market_on_its_own_clock_and_a_daily_rebuild(full):
    app, store = full
    app.prebuilt.check(now=1000.0)
    first = app.prebuilt.answers
    assert app.prebuilt.check(now=1000.0 + prebuilt.MARKET_S) == "market"
    assert app.prebuilt.answers["market:api"] is not first["market:api"]
    assert app.prebuilt.answers[f"api:char:{CHAR}"] is first[f"api:char:{CHAR}"]
    assert app.prebuilt.check(now=1000.0 + prebuilt.MAX_AGE_S) == "daily rebuild"


def test_profile_only_change_updates_the_prebuilt_public_card(monkeypatch, run_app):
    from tests import test_bnet_scoping as profiles

    store = CountingStore()
    store.vm_url = ""
    monkeypatch.setattr(store, "profile_query", profiles.FakeVM(0).profile_query)
    rows = profiles._series("0", CHAR, 21, 1101, "Holy")
    monkeypatch.setattr(profiles, "VM", rows)
    app = ui.App({"VIEW": "public", "BIND": "127.0.0.1", "MODEL3D": "off"}, store=store)
    srv = run_app(app)
    path = f"/api/char?name={CHAR}"
    assert app.prebuilt.check() == "first build"
    assert body_of(srv, path)["gear"]["armory_item_level"] == 21
    n, labels, _ = rows[0]
    assert n == "wow_character_item_level"
    rows[0] = n, labels, 29
    assert app.prebuilt.check() == "new data"
    assert body_of(srv, path)["gear"]["armory_item_level"] == 29
    assert app.prebuilt.check() is None


def test_a_store_down_keeps_the_last_answers_marked_stale(full, run_app):
    app, store = full
    app.prebuilt.check()
    srv = run_app(app)
    store.down = True
    assert app.prebuilt.check() is None
    d = body_of(srv, f"/api/char?name={CHAR}")
    # The reader gets a request id, never the store's own text (review info 2);
    # the owner's overview keeps the detail.
    assert d["stale"] is True and "request" in d["error"] and "unreachable" not in d["error"] and d["header"]
    assert "unreachable" in app.prebuilt.error
    # /healthz stays 200 (a restart wouldn't bring the store back) and says
    # so in a field to alert on, like `semantic`; no store text, no name.
    h = body_of(srv, "/healthz")
    assert (h["status"], h["store"]) == ("ok", "failing") and h["store_failed_at"]
    assert "unreachable" not in json.dumps(h) and CHAR not in json.dumps(h)
    store.down = False
    app.prebuilt.check()
    assert "stale" not in body_of(srv, f"/api/char?name={CHAR}")
    h = body_of(srv, "/healthz")
    assert h["store"] == "ok" and "store_failed_at" not in h


def test_healthz_says_idle_before_the_first_check(full, run_app):
    app, _ = full
    assert body_of(run_app(app), "/healthz")["store"] == "idle"


def test_before_the_first_build_answers_are_worked_out_when_asked(full, run_app):
    app, store = full
    srv = run_app(app)
    assert app.prebuilt.answers is None
    assert body_of(srv, f"/api/char?name={CHAR}")["header"]
    assert store.reads  # read now, as before


def test_an_answer_built_between_the_read_and_the_check_is_served(full, monkeypatch):
    """The builder adds an answer between a request's read (not in yet) and its check of why
    (in, fresh: nothing to wait for). The request was refused NotBuilt, "unavailable until the
    next rebuild", for an answer the set held (the A/B check's replay on CI, inventory)."""
    app, _ = full
    pb = app.prebuilt
    pb.watched = True
    pb.build = b = prebuilt.Build(pb.stamp_now(), "first build")
    key, answer = "mcp:x:inventory:Somechar", {"answer": {"char": "Somechar"}, "generated_at": "2026-12-10T00:00:00Z"}
    get = pb.get

    def read_then_built(k):
        hit = get(k)
        if k == key and k not in b.answers:  # the builder's turn, right after this read
            b.deps[k], b.answers[k] = {}, answer
        return hit

    monkeypatch.setattr(pb, "get", read_then_built)
    assert prebuilt.Shelf(pb).read(key) == answer


def test_the_public_view_builds_its_own_answers_only(run_app):
    store = CountingStore()
    app = ui.App({"VIEW": "public", "BIND": "127.0.0.1", "MODEL3D": "off"}, store=store)
    app.prebuilt.check()
    assert not any(k.startswith(("market:", "prices", "people:", "plan:", "api:journal:")) for k in app.prebuilt.answers)
    srv = run_app(app)
    store.reads.clear()
    for path in ("/api/chars", f"/api/char?name={CHAR}", f"/api/timeline?name={CHAR}"):
        body_of(srv, path)
    assert srv.get(f"/api/people?name={CHAR}")[0] == 404
    assert store.reads == []


# ---------------------------------------------------------------- several people

@pytest.fixture
def server(env, run_app, vl):  # noqa: F811
    app = ui.App(env)
    t = ui.tenancy_of(env, app)
    r = run_app(app)
    r.srv.RequestHandlerClass = ui.make_handler(app, t)
    r.t, r.app = t, app
    return r


def test_each_persons_answers_are_their_own(server, vl):  # noqa: F811
    h = friend_ready(server)
    apps = ui.prebuilt_apps(server.app, server.t)
    assert len(apps) == 2 and apps[0] is server.t.app_for(server.t.registry.get(OWNER))
    for a in apps:
        assert a.prebuilt.check() == "first build"
    owner, friend = (a.prebuilt.answers for a in apps)
    assert A_CHAR in json.dumps(owner) and B_CHAR not in json.dumps(owner)
    assert not leaks(json.dumps(friend).encode())
    # Served behind the same checks: the friend gets theirs, never the owner's.
    for path in page_open(B_CHAR) + page_open(A_CHAR):
        code, _, body = server.get(path, headers=h)
        assert not leaks(body, path), (path, body[:200])
    assert server.get(f"/api/char?name={A_CHAR}", headers=h)[0] == 404
    assert b"Testfriend" in server.get(f"/api/char?name={B_CHAR}", headers=h)[2]
    # No login, no answers: prebuilt or not.
    assert server.get("/api/chars")[0] in (401, 403)
    assert server.get(f"/api/char?name={A_CHAR}", headers={"X-Forwarded-User": "stranger"})[0] in (401, 403)


def test_the_share_port_serves_no_page_answer(server, env, tmp_path):  # noqa: F811
    """The share port (the publisher's) answers its own few files and
    nothing of the page, with or without its token."""
    import urllib.error
    import urllib.request

    from wow_forever_coach import guard, shareport

    for a in ui.prebuilt_apps(server.app, server.t):
        a.prebuilt.check()
    e = {**env, "ANALYSIS_SHARE_PORT": "0", "ANALYSIS_SHARE_TOKEN_FILE": str(tmp_path / "share-token")}
    srv = shareport.share_server(e, server.t)
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        token = guard.share_token(e)
        for path in page_open(A_CHAR) + page_open(B_CHAR):
            for auth in (None, f"Bearer {token}"):
                req = urllib.request.Request(base + path, headers={"Authorization": auth} if auth else {})
                with pytest.raises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(req, timeout=10)
                assert err.value.code in (401, 404), (path, auth, err.value.code)
    finally:
        srv.shutdown()
        srv.server_close()


def test_vm_wow_down_alone_is_not_a_stale_page(full, monkeypatch):
    """The publisher's rule: without vm-wow, judge on the events alone. One
    build when it goes down, so the set's talent history says Battle.net's
    reads are missing, never a stale page."""
    app, store = full
    app.prebuilt.check(now=1000.0)
    monkeypatch.setattr(store, "profile_fingerprint", lambda: (_ for _ in ()).throw(SourceError("vm-wow down")))
    assert app.prebuilt.check(now=1001.0) == "new data"
    assert app.prebuilt.check(now=1002.0) is None
    assert app.prebuilt.error is None and "stale" not in app.prebuilt.get(f"api:char:{CHAR}")


def test_an_upload_wakes_the_builder_once_after_the_burst(server, vl, monkeypatch):  # noqa: F811
    """/start says "It works" as soon as events land; the page's answers
    must not wait for the next minute's check (they said "No character
    yet" meanwhile). Several uploads in a row: one wake, after the last."""
    monkeypatch.setattr(prebuilt, "INGEST_WAKE_S", 0.3)
    friend_ready(server)
    t = server.t
    u = t.registry.get(FRIEND)
    _, token = t.registry.redeem(t.registry.new_code(u.sub))
    auth = "Basic " + base64.b64encode(f"mira:{token}".encode()).decode()
    line = json.dumps({"_time": "2026-11-17T15:14:03Z", "feed": "wow-level", "char": B_CHAR, "level": 3}).encode()
    prebuilt.WAKE.clear()
    for _ in range(3):
        assert server.get("/ingest", headers={"Authorization": auth}, method="POST", data=line)[0] == 200
        assert not prebuilt.WAKE.is_set()  # not per upload
    assert prebuilt.WAKE.wait(2.0)  # once the burst is over


def test_new_item_facts_rebuild_the_answers(monkeypatch, tmp_path, shipper):
    """The shipper sends its item facts after its events: a build those
    events started must not keep the Drowned City's bare names for a day."""
    from tests.test_itemfacts import facts_of
    from wow_forever_coach import itemfacts
    from wow_forever_coach.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "ITEM_FACTS_DIR": str(tmp_path)},
                 store=CountingStore())
    assert app.prebuilt.check(now=1000.0) == "first build"
    assert app.prebuilt.check(now=1001.0) is None
    app.item_facts.store.put_items(list(facts_of(shipper).values()), itemfacts.has_reference)
    assert app.prebuilt.check(now=1002.0) == "new data"
    assert app.prebuilt.check(now=1003.0) is None


def test_the_demo_seed_wakes_the_page(run_app, monkeypatch, tmp_path):
    """The quick start's demo seeds through /ingest, so the page lists the
    characters right after, not at the next minute's check (the seed wrote
    to VictoriaLogs directly and the page said "No character yet" ~80 s)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from tests import degraded as D

    monkeypatch.setattr(prebuilt, "INGEST_WAKE_S", 0.3)
    store = D.VL([])
    try:
        pw = "demo-password-only"
        app = ui.App({"VIEW": "full", "BIND": "127.0.0.1", "VL_URL": store.url, "INGEST_PASSWORD": pw,
                      "MODEL3D": "off", "WOW_ITEMS": "off", "HOME": str(tmp_path)})
        srv = run_app(app)
        assert app.prebuilt.check() == "first build"
        assert body_of(srv, "/api/chars")["chars"] == []
        prebuilt.WAKE.clear()
        seed = Path(__file__).resolve().parents[1] / "dev" / "seed.py"
        r = subprocess.run([sys.executable, str(seed), "--ingest", srv.base + "/ingest"], capture_output=True,
                           text=True, timeout=120, env={**os.environ, "INGEST_PASSWORD": pw})
        assert r.returncode == 0, r.stderr
        assert prebuilt.WAKE.wait(10), "the seed didn't wake the builder"
        # A player opening the page before the background rebuild finishes
        # must already see the roster. The completed rebuild has its own tests.
        assert app.prebuilt.get("api:chars") is None
        chars = [c["char"] for c in body_of(srv, "/api/chars")["chars"]]
        assert chars[0] == "Nibbet-Gearholt" and len(set(chars)) == 9, chars
    finally:
        store.close()
