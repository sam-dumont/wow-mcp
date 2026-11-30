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
from wowstats import prebuilt, ui
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore


def app_on(tmp_path, monkeypatch, store=None):
    from wowstats.plan import facts

    monkeypatch.setattr(facts, "store_for", lambda _env, like=None: like)
    env = {"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "ANALYSIS_STATE_DIR": str(tmp_path / "state")}
    store = store or CountingStore()
    return ui.App(env, store=store), store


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
    for path in page_open(CHAR)[1:] + [f"/api/snapshot?name={CHAR}&level=12"]:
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
    env = {"EVENTS_STORE": "sqlite:" + str(tmp_path / "ev"), "VL_URL": "", "VM_URL": ""}
    return T.Ctx(store=MStore.from_env(env), default_char=CHAR, env=env)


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
    T.call(ctx, "sessions", {})  # not kept
    T.call(ctx, "sessions", {})
    assert calls.count("sessions") == 2
