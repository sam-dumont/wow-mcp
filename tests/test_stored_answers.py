"""The page's answer set kept on disk (wowstats.prebuilt: save, load) and the
MCP's costly answers kept with it (wowstats.mcp.tools.call, KEPT): a restart
serves the last set without working anything out, an old release's set is
never served, and a kept tool answer goes when the set moves."""

from __future__ import annotations

import json
import os
import stat

import pytest

from tests.test_prebuilt import CHAR, CountingStore, body_of, page_open, without_clock
from tests.test_tenancy import FRIEND, OWNER, env, friend_ready, server, vl  # noqa: F401
from wowstats import prebuilt, tenancy, ui
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore


@pytest.fixture(autouse=True)
def released(monkeypatch):
    """A released build: a source checkout never reads a set back (prebuilt.released)."""
    monkeypatch.setattr(prebuilt, "released", lambda: True)


def app_on(tmp_path, monkeypatch, store=None):
    from wowstats.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    e = {"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "ANALYSIS_STATE_DIR": str(tmp_path / "state")}
    store = store or CountingStore()
    return ui.App(e, store=store), store


def test_a_restart_serves_the_set_from_disk_without_rebuilding(tmp_path, monkeypatch, run_app):
    first, _ = app_on(tmp_path, monkeypatch)
    assert first.prebuilt.check() == "first build"
    kept = first.prebuilt.path()
    assert kept.is_file() and stat.S_IMODE(os.stat(kept).st_mode) == 0o600
    assert not [p for p in kept.parent.iterdir() if p.name.startswith(".answers-")]  # no temp file left
    built = run_app(first)

    again, store = app_on(tmp_path, monkeypatch)
    computed = []
    monkeypatch.setattr(again, "_build", lambda key, fn, lock: computed.append(key) or fn())
    srv = run_app(again)
    store.reads.clear()
    for path in page_open(CHAR)[1:] + [f"/api/snapshot?name={CHAR}&level=12", f"/api/talents?name={CHAR}",
                                       f"/api/news?name={CHAR}"]:
        if path.startswith(("/api/analysis", "/api/nudge")):  # not in the set: read per request
            continue
        assert without_clock(body_of(srv, path)) == without_clock(body_of(built, path)), path
    assert computed == [], f"worked out after a restart: {computed[:5]}"
    assert store.reads == [], f"read the stores after a restart: {store.reads[:5]}"
    assert again.prebuilt.check() == "market"  # same data: only the market, on its own clock
    assert again.prebuilt.check() is None


def test_an_old_release_set_is_never_served(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    kept = first.prebuilt.path()
    doc = json.loads(kept.read_text())
    doc["version"][0] = "0.0.1"
    kept.write_text(json.dumps(doc))
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None
    assert not kept.exists()
    assert again.prebuilt.check() == "first build"


def test_a_set_past_a_day_is_not_read_back(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    kept = first.prebuilt.path()
    doc = json.loads(kept.read_text())
    doc["built_at"] -= prebuilt.MAX_AGE_S
    kept.write_text(json.dumps(doc))
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None and not kept.exists()


def test_new_data_after_a_restart_serves_the_old_set_until_the_new_one(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    again, store = app_on(tmp_path, monkeypatch)
    old = again.prebuilt.get(f"char:{CHAR}")
    assert old is not None
    store.mark = ("2026-11-17T16:00:00Z", "13")
    assert again.prebuilt.check() == "new data"
    assert again.prebuilt.get(f"char:{CHAR}") is not None


@pytest.fixture
def ctx(tmp_path):
    e = {"EVENTS_STORE": "sqlite:" + str(tmp_path / "ev"), "VL_URL": "", "VM_URL": ""}
    return T.Ctx(store=MStore.from_env(e), default_char=CHAR, env=e)


def test_a_kept_tool_answer_is_worked_out_once_per_set(ctx, monkeypatch):
    calls = []
    monkeypatch.setattr(T, "_call", lambda c, name, args, reg: calls.append(name) or {"char": CHAR, "n": len(calls)})
    T._KEPT.clear()
    monkeypatch.delitem(prebuilt._EPOCH, prebuilt._store_key(ctx.store), raising=False)
    T.call(ctx, "next_moves", {})
    T.call(ctx, "next_moves", {})
    assert calls == ["next_moves", "next_moves"], "no builder here: nothing is kept"
    prebuilt.bump(ctx.store)
    first = T.call(ctx, "next_moves", {})
    assert T.call(ctx, "next_moves", {}) == first and len(calls) == 3
    T.call(ctx, "next_moves", {"char": "Other-Realm"})  # other arguments: their own answer
    assert len(calls) == 4
    T.call(ctx, "plan_session", {"hours": 1})  # a tool that writes: the kept answers go
    T.call(ctx, "next_moves", {})
    assert len(calls) == 6
    from wowstats import eventcache

    T.call(ctx, "next_moves", {})
    assert len(calls) == 6
    # New events: the character's copy is built again (copies.of), and the
    # kept answer goes with it, whatever the set's number says.
    monkeypatch.setattr(eventcache.EventCache, "read_mark", lambda self, char: 99)
    T.call(ctx, "next_moves", {})
    assert len(calls) == 7
    T.call(ctx, "sessions", {})  # not kept
    T.call(ctx, "sessions", {})
    assert calls.count("sessions") == 2


def test_a_source_checkout_never_reads_a_set_back(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    monkeypatch.undo()
    assert not prebuilt.released()  # these tests run from a checkout
    again, _ = app_on(tmp_path, monkeypatch)
    assert again.prebuilt.get(f"char:{CHAR}") is None


def test_one_account_never_reads_another_s_set(tmp_path, monkeypatch):
    first, _ = app_on(tmp_path, monkeypatch)
    first.prebuilt.check()
    other = CountingStore()
    other.account_id = 7
    second, _ = app_on(tmp_path, monkeypatch, other)
    assert second.prebuilt.path() != first.prebuilt.path()
    assert second.prebuilt.get(f"char:{CHAR}") is None
    # Even under its name, another account's file is refused, and goes.
    second.prebuilt.path().write_bytes(first.prebuilt.path().read_bytes())
    third, _ = app_on(tmp_path, monkeypatch, other)
    assert third.prebuilt.get(f"char:{CHAR}") is None and not third.prebuilt.path().exists()


def test_a_friend_s_set_is_in_their_folder_and_goes_with_them(server):  # noqa: F811
    friend_ready(server)
    t = server.t
    u = t.registry.get(FRIEND)
    mine, theirs = t.app_for(t.registry.get(OWNER)).prebuilt.path(), t.app_for(u).prebuilt.path()
    assert mine != theirs and theirs.is_relative_to(t.user_dir(u))
    theirs.parent.mkdir(parents=True, exist_ok=True)
    theirs.write_text("{}")
    tenancy.delete_tenant(t, u)
    assert not theirs.exists()


def test_the_page_s_html_never_waits_on_the_cold_path(tmp_path, monkeypatch, run_app):
    """The link preview's tags only from answers already worked out: a fresh
    process sends the HTML at once (the local demo's first page took 16 to
    25 s, past the browser tests' 30 s on slow runners), with its tags once
    the set is in."""
    app, _ = app_on(tmp_path, monkeypatch)
    computed = []
    build = app._build
    monkeypatch.setattr(app, "_build", lambda key, fn, lock: computed.append(key) or build(key, fn, lock))
    srv = run_app(app)
    html = srv.get("/")[2].decode()
    assert computed == [] and "og:title" not in html
    app.prebuilt.check()
    assert "og:title" in srv.get("/")[2].decode()
