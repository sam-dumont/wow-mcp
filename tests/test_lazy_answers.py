"""The full view's answers are worked out on their first request after a
change and kept until what they read moves (owner, 2026-12-14); the public
view's set is still built whole on every change (prebuilt.Prebuilt.lazy).
The demo's short history in a SQLite store; made-up characters only."""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta

import pytest
import time_machine

from tests import degraded as D
from wowstats import answerdeps, eventstore, prebuilt, ui
from wowstats.logsql import fmt_time
from wowstats.stores import parse_t

pytestmark = pytest.mark.lazy


@pytest.fixture
def person(tmp_path, monkeypatch):
    monkeypatch.setenv("WOW_ITEMS", "off")
    monkeypatch.setenv("WOW_BUILD_WORKERS", "0")
    rows = D.rows_for("full", short=True)
    stores, vl = D.store_env("sqlite", rows, tmp_path)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR,
           "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path / "state"), "WOW_ITEMS": "off"}
    with time_machine.travel(D.now(), tick=False):
        yield env, rows, stores["EVENTS_STORE"]
    vl.close()


def watched(env: dict, lazy: bool | None = None) -> ui.App:
    app = ui.App(env)
    app.prebuilt.watched = True
    app.warm = lambda: None
    if lazy is not None:
        app.prebuilt.lazy = lazy
    return app


def plain(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "generated_at"}


def upload(rows: list, loc: str, feed: str, kind: str | None, minutes: int = 30) -> None:
    """One new event of D.CHAR's, a copy of its newest of `feed`/`kind`, after everything stored."""
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    like = next(r for r in reversed(rows) if r.get("char") == D.CHAR and r.get("feed") == feed
                and (kind is None or r.get("kind") == kind))
    new = {**like, "_time": fmt_time(last + timedelta(minutes=minutes)), "source_id": f"lazy:{feed}:{minutes}"}
    assert eventstore.get(loc).append(0, [json.dumps(new).encode()]) == 1


def test_the_full_view_waits_for_requests_and_the_public_view_is_built_whole(person):
    env, _, _ = person
    app = watched(env)
    assert app.prebuilt.lazy
    assert app.prebuilt.check() == "first build"
    assert app.prebuilt.answers == {}  # nothing worked out until it is asked for
    pub = watched({**env, "VIEW": "public"})
    assert not pub.prebuilt.lazy
    assert pub.prebuilt.check() == "first build"
    assert "chars" in pub.prebuilt.answers
    assert any(k.startswith("char:") for k in pub.prebuilt.answers), sorted(pub.prebuilt.answers)


def test_an_answer_is_worked_out_on_its_first_request_then_kept(person, monkeypatch):
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    made = []
    real = app.views.loot
    monkeypatch.setattr(app.views, "loot", lambda c: made.append(c) or real(c))
    first = app.page().loot(D.CHAR)
    assert made == [D.CHAR] and f"loot:{D.CHAR}" in app.prebuilt.answers
    assert plain(app.page().loot(D.CHAR)) == plain(first) and made == [D.CHAR]  # kept: not worked out again
    # In the set's file, for the serving process (Mirror).
    assert f"loot:{D.CHAR}" in app.prebuilt.table().keys(prebuilt.SET)


def test_one_computation_however_many_ask_at_once(person, monkeypatch):
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    made = []
    real = app.views.loot

    def slow(c):
        made.append(c)
        time.sleep(0.5)
        return real(c)

    monkeypatch.setattr(app.views, "loot", slow)
    got: list = []
    threads = [threading.Thread(target=lambda: got.append(app.page().loot(D.CHAR))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == 4 and made == [D.CHAR]
    assert all(plain(g) == plain(got[0]) for g in got)


def test_the_page_shows_its_loading_state_while_a_slow_answer_is_worked_out(person, monkeypatch):
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    gate = threading.Event()
    real = app.views.loot
    monkeypatch.setattr(app.views, "loot", lambda c: gate.wait(30) and real(c))
    monkeypatch.setattr(prebuilt, "LAZY_WAIT_S", 0.2)
    with pytest.raises(prebuilt.Rebuilding) as r:
        app.page()._shelf.read(f"loot:{D.CHAR}", ("loot", (D.CHAR,)), 0.2)
    assert r.value.body["why"] == "working" and r.value.body["rebuilding"] and r.value.retry == 2
    gate.set()
    deadline = time.monotonic() + 30
    while f"loot:{D.CHAR}" not in (app.prebuilt.answers or {}):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert app.page().loot(D.CHAR)["char"] == D.CHAR


def test_a_cold_first_request_waits_for_its_answer_and_a_second_joins_it(person, monkeypatch, run_app):
    """The first open after a change: /api/char is worked out in the request,
    which waits for it and gets 200 (owner, 2026-12-21: a slow first open,
    never a 503). A request for the same answer meanwhile joins the one
    computation."""
    # The wait covers the slowest cold answer measured (the character's,
    # 18.3 s on 21 Dec 2026) and stays under nginx's 60 s proxy default.
    assert 18.3 < prebuilt.LAZY_WAIT_S < 60
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    srv = run_app(app)
    made = []
    real = app.views.char

    def slow(name):
        made.append(name)
        time.sleep(1.0)  # longer than a plain request, far under LAZY_WAIT_S
        return real(name)

    monkeypatch.setattr(app.views, "char", slow)
    got: list = []
    threads = [threading.Thread(target=lambda: got.append(srv.get(f"/api/char?name={D.CHAR}"))) for _ in range(2)]
    for t in threads:
        t.start()
        time.sleep(0.2)
    for t in threads:
        t.join(60)
    assert [g[0] for g in got] == [200, 200] and made == [D.CHAR], ([g[0] for g in got], made)
    assert all(json.loads(g[2])["header"]["name"] for g in got)


def test_an_answer_past_the_wait_is_accepted_not_an_error(person, monkeypatch, run_app):
    """Past LAZY_WAIT_S (the proxy's bound), 202 "working" with Retry-After:
    no error status for the browser to log; the page asks again."""
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    srv = run_app(app)
    gate = threading.Event()
    real = app.views.char
    monkeypatch.setattr(app.views, "char", lambda name: gate.wait(30) and real(name))
    monkeypatch.setattr(prebuilt, "LAZY_WAIT_S", 0.2)
    status, headers, body = srv.get(f"/api/char?name={D.CHAR}")
    assert status == 202 and json.loads(body)["why"] == "working" and headers["Retry-After"] == "2"
    gate.set()
    deadline = time.monotonic() + 30
    while status != 200:
        assert time.monotonic() < deadline
        time.sleep(0.05)
        status, _, body = srv.get(f"/api/char?name={D.CHAR}")
    assert json.loads(body)["header"]["name"]


def test_an_upload_makes_stale_only_what_read_its_rows(person, monkeypatch):
    env, rows, loc = person
    app = watched(env)
    app.prebuilt.check()
    page = app.page()
    page.loot(D.CHAR)
    page.prices()
    assert {f"loot:{D.CHAR}", "prices"} <= set(app.prebuilt.answers)
    upload(rows, loc, "wow-recorder", "zone")
    assert app.prebuilt.check() == "new data"
    assert f"loot:{D.CHAR}" not in app.prebuilt.answers  # read the character's rows: worked out when next asked
    assert "prices" in app.prebuilt.answers  # read the scans only: kept


def test_battle_net_moving_makes_stale_only_the_answers_that_read_it(person, monkeypatch):
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    page = app.page()
    page.loot(D.CHAR)
    page.prices()
    loot = f"loot:{D.CHAR}"
    app.prebuilt.deps[loot]["vm:http://vm.invalid|last_over_time(wow_character_equipped[2d])"] = "before"
    monkeypatch.setattr(app.store, "vm_again", lambda tok: "after", raising=False)
    mark = app.data_mark()
    monkeypatch.setattr(app, "data_mark", lambda before=None: (*mark[:2], "gear moved", *mark[3:]))
    assert app.prebuilt.check() == "new data"
    assert loot not in app.prebuilt.answers  # read the gear from vm-wow: stale
    assert "prices" in app.prebuilt.answers  # never read vm-wow: kept


def test_a_late_wago_table_keeps_the_roster_and_remakes_only_what_went_without_it(person, tmp_path, monkeypatch):
    """17 Dec 2026: the demo seed wrote a talent table into the cache folder after the roster was worked out;
    the table moved the data mark, every answer left the set, and the 3D viewer's roster check (App.known)
    got "not in the page's answers: chars" for two minutes. A table is an input only of the answers made
    without it (upstream.note_table)."""
    from wowstats import upstream

    env, _, _ = person
    cache = tmp_path / "cache"
    cache.mkdir()
    env = {**env, "MODEL3D_CACHE_DIR": str(cache)}
    monkeypatch.setenv("MODEL3D_CACHE_DIR", str(cache))
    monkeypatch.setenv(upstream.LATER_ENV, "1")
    table = cache / "talent-catalog.json"
    app = watched(env)
    app.prebuilt.check()
    real = app.views.loot
    owner = object()  # a catalog whose table is on its way, never sent here
    monkeypatch.setattr(app.views, "loot",
                        lambda c: (upstream.fetch_later(owner, lambda: threading.Event().wait(30), table), real(c))[1])
    shelf = app.page()._shelf
    loot = f"loot:{D.CHAR}"
    for key, call in (("chars", ui.CHARS), (loot, ("loot", (D.CHAR,)))):
        shelf.read(key, call, None)  # however long a cold runner takes
    assert {"chars", loot} <= set(app.prebuilt.answers)
    mark = app.data_mark(app.prebuilt.mark)
    table.write_text("{}")
    assert app.data_mark(app.prebuilt.mark) == mark  # a table is no new data
    assert app.prebuilt.check() == "changed"
    assert loot not in app.prebuilt.answers  # made without the table: again when next asked
    assert "chars" in app.prebuilt.answers
    assert app.known(D.CHAR)  # the 3D viewer's check, through App.cached: no NotBuilt


def test_vm_reads_are_recorded_without_their_evaluation_time(monkeypatch):
    from wowstats import stores

    st = stores.Store("sqlite:/nonexistent", vm_url="http://vm.invalid")
    t = [1.0]

    def get(url, params):
        t[0] += 1
        return json.dumps({"data": {"result": [{"metric": {"character": "X"}, "value": [t[0], "7"]}]}})

    monkeypatch.setattr(stores, "http_get", get)
    with answerdeps.capturing() as one:
        st.vm_query("q")
    with answerdeps.capturing() as two:
        st.vm_query("q")
    assert one == two and list(one) == ["vm:http://vm.invalid|q"]
    assert st.vm_again("vm:http://vm.invalid|q") == one["vm:http://vm.invalid|q"]


def test_a_window_edge_makes_that_answer_alone_stale(person):
    env, _, _ = person
    app = watched(env)
    app.prebuilt.check()
    page = app.page()
    page.loot(D.CHAR)
    page.prices()
    app.prebuilt.deps["prices"]["until:"] = repr(time.time() - 1)
    now = app.prebuilt.stamp_now()
    assert app.prebuilt._stale(app.prebuilt.stamp, "prices", now) == "changed"
    assert app.prebuilt._stale(app.prebuilt.stamp, f"loot:{D.CHAR}", now) is None


def test_every_answer_worked_out_lazily_equals_a_whole_build(person):
    env, _, _ = person
    whole = watched(env, lazy=False)
    assert whole.prebuilt.check() == "first build" and not whole.prebuilt.failed
    ref = {k: plain(v) for k, v in whole.prebuilt.answers.items()}
    app = watched(env)
    app.prebuilt.check()
    for k in ref:
        call = ui.call_of(k)
        if call is not None and k not in app.prebuilt.answers:
            app.prebuilt.work_out(k, call, None)
    got = {k: plain(v) for k, v in app.prebuilt.answers.items()}
    missing = sorted(set(ref) - set(got))
    assert not missing, missing
    assert [k for k in ref if got[k] != ref[k]] == []


def test_an_mcp_read_is_worked_out_once_then_served(person, monkeypatch):
    from wowstats.mcp import tools

    env, _, _ = person
    env = {**env, "MCP_AUTH": "none", "MCP_PORT": "0"}
    app = watched(env)
    app.prebuilt.check()
    ctx = app.mcp_context()
    first = tools.call(ctx, "character_summary", {"char": D.CHAR})
    assert any(k.endswith(f":character_summary:{D.CHAR}") for k in app.prebuilt.answers)
    calls = []
    monkeypatch.setattr(app, "mcp_answer", lambda *a: calls.append(a))
    again = tools.call(ctx, "character_summary", {"char": D.CHAR})
    assert not calls and again.get("level") == first.get("level")


def test_the_serving_process_asks_the_builder_and_serves_from_the_file(person, tmp_path, monkeypatch):
    from wowstats import bus

    env, _, _ = person
    monkeypatch.setattr(prebuilt, "released", lambda: True)
    run = bus.attach(tmp_path / "run")
    try:
        builder = watched(env)
        builder.prebuilt.check()
        reader = ui.App(env)
        reader.prebuilt = prebuilt.Mirror(reader, run)
        asked = []

        class Builder:
            def call(self, op, account, method, args, timeout=None):
                asked.append((op, method, args))
                return getattr(builder, method)(*args)

        monkeypatch.setattr(prebuilt, "builder", lambda account=0: Builder())
        got = reader.page().loot(D.CHAR)
        assert got["char"] == D.CHAR
        assert ("app", "lazy_answer", [f"loot:{D.CHAR}", "loot", [D.CHAR]]) in asked
        n = len(asked)
        assert plain(reader.page().loot(D.CHAR)) == plain(got) and len(asked) == n  # read from the file now
    finally:
        bus.detach()
