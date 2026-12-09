"""An upload rebuilds what it changed (#752): a finished level's snapshot is
kept (wowstats.frozen) and served again after the upload and a restart, a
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
from wowstats import eventstore, prebuilt, ui
from wowstats.logsql import fmt_time
from wowstats.stores import parse_t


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


def test_next_moves_and_sanity_check_share_one_overview(person, monkeypatch):
    from wowstats.mcp import tools as T
    from wowstats.mcp.store import Store as MStore
    from wowstats.views import Views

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


def test_a_known_character_s_check_waits_on_its_own_rows_only(person):
    """The account's whole list is read to say yes: noted as the store's
    every row, each MCP answer of each character went stale on any upload."""
    from wowstats import answerdeps
    from wowstats.eventcache import norm_char
    from wowstats.mcp import tools as T
    from wowstats.mcp.store import Store as MStore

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

    from wowstats.analysis import prep
    from wowstats.mcp import route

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
