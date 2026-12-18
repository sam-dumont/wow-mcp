"""An upload rebuilds what it changed (sam-dumont/wow-mcp#752): a finished level's snapshot is
kept (wow_forever_coach.frozen) and served again after the upload and a restart, a
gear choice other than the saved one is worked out on its first request and
kept until the next data version (prebuilt.Prebuilt.variant), and the MCP's
next_moves and sanity_check share one Overview. The demo's short history in
a SQLite store; made-up characters only."""

from __future__ import annotations

import json
import time
from datetime import timedelta

import pytest
import time_machine

from tests import degraded as D
from wow_forever_coach import eventstore, prebuilt, ui
from wow_forever_coach.logsql import fmt_time
from wow_forever_coach.stores import parse_t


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


def counted(monkeypatch, app):
    made = []
    real = app.views.snapshot
    monkeypatch.setattr(app.views, "snapshot", lambda c, lv: made.append(lv) or real(c, lv))
    return made


def plain(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "generated_at"}


def test_a_finished_level_is_kept_through_an_upload_and_a_restart(person, monkeypatch):
    env, rows, loc = person
    app = ui.App(env)
    levels = app.timeline(D.CHAR)["levels"]
    now = app.char(D.CHAR)["header"]["level"]
    done = [lv for lv in levels if lv < now]
    assert len(done) >= 2, levels
    made = counted(monkeypatch, app)
    first = {lv: plain(app.snapshot(D.CHAR, lv)) for lv in levels}
    assert sorted(made) == sorted(levels)
    app.frozen.save()

    # An upload: a new session's record, after everything stored.
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    new = {**next(r for r in rows if r.get("char") == D.CHAR and r.get("feed") == "wow-recorder"
                  and r.get("kind") == "zone"), "_time": fmt_time(last + timedelta(minutes=30))}
    eventstore.get(loc).append(0, [json.dumps(new).encode()])
    again = ui.App(env)  # and a restart: the kept levels are read from the state folder
    made = counted(monkeypatch, again)
    second = {lv: plain(again.snapshot(D.CHAR, lv)) for lv in levels}
    assert sorted(made) == [lv for lv in levels if lv not in done]  # only the level in play is worked out
    assert {lv: second[lv] for lv in done} == {lv: first[lv] for lv in done}

    # A backfill inside an early level: that level and every later one again.
    t0 = parse_t(again.snapshot(D.CHAR, done[0])["from"])
    old = {**new, "_time": fmt_time(t0 + timedelta(seconds=1)), "zone": "Somewhere Made Up"}
    eventstore.get(loc).append(0, [json.dumps(old).encode()])
    third = ui.App(env)
    made = counted(monkeypatch, third)
    for lv in levels:
        third.snapshot(D.CHAR, lv)
    assert sorted(made) == sorted(levels)


def test_a_gear_choice_off_the_saved_one_is_worked_out_on_request_then_kept(person, monkeypatch):
    env, _, _ = person
    alone = ui.App(env)
    want = plain(alone.gear(D.CHAR, None, "pve", True))
    app = ui.App(env)
    app.prebuilt.watched = True
    app.warm = lambda: None
    assert app.prebuilt.check() == "first build"
    assert not [k for k in app.prebuilt.answers if k.startswith("gear:") and ":pve:True" in k]
    page = app.page()
    with pytest.raises(prebuilt.Rebuilding) as r:
        page.gear(D.CHAR, None, "pve", True)
    assert r.value.body["line"] == "Working this view out." and r.value.retry == 2
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not app.prebuilt.variants:
        time.sleep(0.05)
    worked = []
    monkeypatch.setattr(app.views, "gear", lambda *a: worked.append(a))
    got = page.gear(D.CHAR, None, "pve", True)
    assert plain(got) == want
    assert plain(app.page().gear(D.CHAR, None, "pve", True)) == want and not worked  # kept: not worked out again
    # Another character's upload moves the write generation: the values the
    # view used are asked again and hold, so it is kept, not worked out again.
    eventstore.changed(app.store.vl_url, app.store.account_id, {("Otherone-Madeup", "wow-recorder", "zone")})
    deadline = time.monotonic() + 60
    while True:
        try:
            got = app.page().gear(D.CHAR, None, "pve", True)
            break
        except prebuilt.Rebuilding:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    assert plain(got) == want and not worked


def test_next_moves_and_sanity_check_share_one_overview(person, monkeypatch):
    from wow_forever_coach.mcp import tools as T
    from wow_forever_coach.mcp.store import Store as MStore
    from wow_forever_coach.views import Views

    env, _, _ = person
    ctx = T.Ctx(store=MStore.from_env(env), default_char=D.CHAR, env=env)
    T._MISSING.clear()
    alone = T.call(ctx, "sanity_check", {"char": D.CHAR})
    T._MISSING.clear()
    calls = []
    real = Views.overview
    monkeypatch.setattr(Views, "overview", lambda self, *a, **k: calls.append(a) or real(self, *a, **k))
    T.call(ctx, "next_moves", {"char": D.CHAR})
    shared = T.call(ctx, "sanity_check", {"char": D.CHAR})
    assert len(calls) == 1
    assert shared == alone


def test_a_character_s_page_data_is_worked_out_once_until_its_rows_change(person, monkeypatch):
    from wow_forever_coach.views import Views

    env, rows, loc = person
    app = ui.App(env)
    calls = []
    real = Views._char
    monkeypatch.setattr(Views, "_char", lambda self, c: calls.append(c) or real(self, c))
    first = app.views.char(D.CHAR)
    first["header"]["level"] = -1  # a caller's change stays its own
    for fn in (app.views.loot, app.views.people):
        fn(D.CHAR)
    assert calls == [D.CHAR]
    assert app.views.char(D.CHAR)["header"]["level"] != -1
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    new = {**next(r for r in rows if r.get("char") == D.CHAR and r.get("feed") == "wow-recorder"
                  and r.get("kind") == "zone"), "_time": fmt_time(last + timedelta(minutes=30))}
    eventstore.get(loc).append(0, [json.dumps(new).encode()])
    app.views.char(D.CHAR)
    assert calls == [D.CHAR, D.CHAR]  # its rows moved: worked out again


def test_a_known_character_s_check_waits_on_its_own_rows_only(person):
    """The account's whole list is read to say yes: noted as the store's
    every row, each MCP answer of each character went stale on any upload."""
    from wow_forever_coach import answerdeps
    from wow_forever_coach.eventcache import norm_char
    from wow_forever_coach.mcp import tools as T
    from wow_forever_coach.mcp.store import Store as MStore

    env, _, _ = person
    ctx = T.Ctx(store=MStore.from_env(env), env=env)
    T._MISSING.clear()
    with answerdeps.capturing() as got:
        assert T.known_char(ctx, D.CHAR) == D.CHAR
    assert [t.rsplit("|", 1)[1] for t in got] == [norm_char(D.CHAR)]
    with answerdeps.capturing() as got, pytest.raises(T.ToolError):
        T.known_char(ctx, "Nobody-Here")
    assert any(t.endswith("|*") for t in got)


def test_the_prep_s_part_before_its_own_inputs_is_worked_out_once_per_build(monkeypatch):
    """The page's lane pack and the MCP's analysis copy each ran the whole
    prep on the same events; inside a build the part before the clock,
    advice and prices is shared (prep.shared_first), each build's tables
    the same as alone."""
    import copy
    from datetime import UTC, datetime

    from wow_forever_coach import route
    from wow_forever_coach.analysis import prep

    rows = D.rows_for("full", short=True)
    ref = route.reference()

    def dump(db):
        names = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: db.execute(f'SELECT * FROM "{t}"').fetchall() for t in names}  # noqa: S608

    one, two = datetime(2026, 11, 18, 20, tzinfo=UTC), datetime(2026, 11, 18, 21, tzinfo=UTC)
    want = [dump(prep.build(copy.deepcopy(rows), D.CHAR, ref, now=n)) for n in (one, two)]
    made = []
    real = prep._first
    monkeypatch.setattr(prep, "_first", lambda *a: made.append(1) or real(*a))
    with prep.shared_first():
        got = [dump(prep.build(copy.deepcopy(rows), D.CHAR, ref, now=n)) for n in (one, two)]
    assert len(made) == 1 and got == want


def test_a_large_prep_skips_the_speculative_backup(monkeypatch):
    from wow_forever_coach.analysis import budget, prep

    monkeypatch.setattr(budget, "current", lambda: {"copy_limit": 4096})
    rows = D.rows_for("full", short=True)
    with prep.shared_first():
        db = prep.build([dict(r) for r in rows], D.CHAR)
        assert not prep._FIRST
        assert db.execute("SELECT COUNT(*) FROM records").fetchone()[0] > 0
        db.close()


def test_live_prep_handoff_requires_the_same_open_store_and_event_snapshot(monkeypatch):
    from wow_forever_coach.analysis import budget, prep

    rows = D.rows_for("full", short=True)
    monkeypatch.setattr(prep, "DISK_HISTORY_ROWS", 1)
    monkeypatch.setattr(budget, "current", lambda: {"copy_limit": 4096})
    cache, other = object(), object()
    made = []
    real = prep._first
    monkeypatch.setattr(prep, "_first", lambda *args: made.append(1) or real(*args))

    def build(cache, stamp, offer=False, prices=None):
        return prep.build(rows, D.CHAR, snapshot=(cache, stamp), offer_first=offer, prices=prices)

    prices = [{"item_id": 10, "item_key": "10", "scan_day": "2026-11-18", "lo": 27}]
    with prep.shared_first(cache), prep.shared_first(other):
        live = build(cache, 7, offer=True, prices=prices)
        assert live.execute("SELECT COUNT(*) FROM ah_prices").fetchone() == (1,)
        live.close()
        build(other, 7).close()
        build(cache, 8).close()
        assert len(made) == 3
        dashboard = build(cache, 7)
        assert dashboard.execute("SELECT COUNT(*) FROM ah_prices").fetchone() == (0,)
        assert dashboard.execute("SELECT COUNT(*) FROM records").fetchone()[0] > 0
        dashboard.close()
        assert len(made) == 3
        build(cache, 7).close()  # the previous reader took sole ownership
        assert len(made) == 4
        build(cache, 9, offer=True).close()
        abandoned = prep._PAGE_BUILDS[cache].stage[0]

    import sqlite3

    with pytest.raises(sqlite3.ProgrammingError):
        abandoned.execute("SELECT 1")


def test_a_live_prep_before_the_page_build_is_left_for_it_until_its_time_is_up(monkeypatch):
    """sam-dumont/wow-mcp#822: a live question, then the dashboard on the same snapshot: the
    dashboard starts from the live reader's first stage, with its own
    prices; another snapshot, a page build after the time is up and a
    quiet build never take one."""
    from wow_forever_coach.analysis import budget, prep

    rows = D.rows_for("full", short=True)
    monkeypatch.setattr(prep, "DISK_HISTORY_ROWS", 1)
    monkeypatch.setattr(budget, "current", lambda: {"copy_limit": 4096})
    cache = object()
    made = []
    real = prep._first
    monkeypatch.setattr(prep, "_first", lambda *args: made.append(1) or real(*args))

    def build(stamp, offer=False, prices=None, keep_s=60):
        return prep.build(rows, D.CHAR, snapshot=(cache, stamp), offer_first=offer, prices=prices, offer_s=keep_s)

    prices = [{"item_id": 10, "item_key": "10", "scan_day": "2026-11-18", "lo": 27}]
    build(7, offer=True, prices=prices).close()  # no page build under way: left
    assert len(made) == 1 and len(prep._LEFT) == 1
    with prep.shared_first(cache):
        assert not prep._LEFT
        dashboard = build(7)
        assert dashboard.execute("SELECT COUNT(*) FROM ah_prices").fetchone() == (0,)
        assert dashboard.execute("SELECT COUNT(*) FROM records").fetchone()[0] > 0
        dashboard.close()
    assert len(made) == 1
    with prep.shared_first(cache):  # quiet: nothing left, nothing kept after
        build(7).close()
    assert len(made) == 2 and not prep._LEFT
    build(7, offer=True).close()
    with prep.shared_first(cache):  # another snapshot: worked out, the left one closed with the build
        build(8).close()
    assert len(made) == 4 and not prep._LEFT
    build(7, offer=True, keep_s=0).close()  # a workspace that keeps nothing leaves nothing
    assert not prep._LEFT
    build(7, offer=True).close()
    stage = prep._LEFT[cache][2][0]
    assert prep.drop_left(prep._LEFT[cache][3]) == 1 and not prep._LEFT
    import sqlite3

    with pytest.raises(sqlite3.ProgrammingError):
        stage.execute("SELECT 1")


ALT = "Otherone-Madeup"


@pytest.fixture
def two(tmp_path, monkeypatch):
    """The short demo twice: its character and a copy under another name."""
    monkeypatch.setenv("WOW_ITEMS", "off")
    monkeypatch.setenv("WOW_BUILD_WORKERS", "0")
    rows = D.rows_for("full", short=True)
    rows = rows + [{**r, "char": ALT} for r in rows if r.get("char") == D.CHAR]
    stores, vl = D.store_env("sqlite", rows, tmp_path)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR,
           "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path / "state"), "WOW_ITEMS": "off"}
    with time_machine.travel(D.now(), tick=False):
        yield env, rows, stores["EVENTS_STORE"]
    vl.close()


def built(env):
    from wow_forever_coach.mcp import context

    app = ui.App(env)
    ctx = context(env)
    ctx.title, ctx.prepared = app.title, app.read_mcp
    app.mcp_context = lambda: ctx
    app.prebuilt.watched = True
    app.warm = lambda: None
    return app, ctx


def test_one_character_s_upload_reworks_its_own_answers_and_the_account_s(two, monkeypatch):
    """The MCP's footnotes (missing, coverage) and the characters' list were
    read from every character's rows: an upload of one made every answer of
    every character stale (99 of 156 on the owner's data). They are now
    answers of their own (tools.splice joins them when served) and the
    answers depend on their own part of the list (answerdeps.note_value):
    the other character's answers are kept, and they are the ones a build
    from scratch makes."""
    from dataclasses import replace

    from wow_forever_coach.mcp import tools as T

    env, rows, loc = two
    app, ctx = built(env)
    assert app.prebuilt.check() == "first build"
    before = dict(app.prebuilt.answers)
    assert any(ALT in k for k in before if k.startswith("mcp:")) and any(k.startswith("mcp:") and ":~" in k
                                                                         for k in before)
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    new = {**next(r for r in rows if r.get("char") == D.CHAR and r.get("feed") == "wow-recorder"
                  and r.get("kind") == "zone"), "_time": fmt_time(last + timedelta(minutes=30))}
    eventstore.get(loc).append(0, [json.dumps(new).encode()])
    worked = []
    real = prebuilt.timed
    monkeypatch.setattr(prebuilt, "timed", lambda key: worked.append(key) or real(key))
    assert app.prebuilt.check() == "new data"
    assert worked and not [k for k in worked if ALT in k], [k for k in worked if ALT in k]
    assert [k for k in worked if D.CHAR in k]

    fresh, fctx = built({**env, "ANALYSIS_STATE_DIR": env["ANALYSIS_STATE_DIR"] + "-fresh"})
    assert fresh.prebuilt.check() == "first build"
    mine = sorted(k for k in fresh.prebuilt.answers if ALT in k)
    assert mine and {k: plain(app.prebuilt.answers[k]) for k in mine} == \
        {k: plain(fresh.prebuilt.answers[k]) for k in mine}
    # As served: each stored MCP answer with its footnotes, the answer worked out live.
    T._MISSING.clear()
    for k in mine:
        if k.startswith("mcp:") and ":~" not in k:
            tool = k.split(":")[-2]
            live = T.call(replace(fctx, prepared=None), tool, {"char": ALT})
            assert T.call(ctx, tool, {"char": ALT}) == live, tool


def test_two_views_with_equal_inputs_share_one_gear_inputs_per_build(monkeypatch):
    """The page's Views and the MCP's are two instances over the same events: inside one build their gear
    inputs are worked out once when everything they read is equal (Views.inputs_key), and apart when a
    setting differs (sam-dumont/wow-mcp#752)."""
    from wow_forever_coach import stores, views

    made = []
    monkeypatch.setattr(views.Views, "_gear_inputs", lambda self, c: made.append(id(self)) or {"available": False})

    def one(weights=None):
        st = stores.Store("sqlite:/nowhere", "", "", "feed:wow-*", 89, profile_vm_url="", account_id=0)
        return views.Views(st, views.Settings(weights=weights or {}))

    page, mcp, other = one(), one(), one({D.CHAR: "holy"})
    with page.build_scope():
        assert page.gear_inputs(D.CHAR) is mcp.gear_inputs(D.CHAR)
        other.gear_inputs(D.CHAR)
    assert made == [id(page), id(other)]
