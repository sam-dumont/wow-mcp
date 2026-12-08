"""Each prepared answer declares what it reads (wowstats.answerdeps, #689):
a plan, a gear choice or an upload makes stale only the answers that read
it, and an answer whose output moves with an input it didn't declare fails
here. The person's MCP calls are served the answer a rebuild replaces,
marked, instead of waiting for it.

One MCP-only person (the production shape: the stored MCP reads and the
analysis' facts), two characters, on the SQLite event store."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import time_machine

from tests import degraded as D
from tests.mcp import fakes
from wowstats import answerdeps, eventstore, gearmode, prebuilt, ui
from wowstats.mcp import tools
from wowstats.mcp.store import Store as McpStore

CHAR = fakes.CHAR
OTHER = "Otherling-Fixture"


def _rows(char: str) -> list[dict]:
    return [{**r, "char": char, "component": "wow",
             **({"source_id": r["source_id"].replace(fakes.CHAR, char)} if r.get("source_id") else {})}
            for r in fakes.RAW]


def _newest() -> datetime:
    return max(datetime.fromisoformat(r["_time"].replace("Z", "+00:00")) for r in fakes.RAW)


AT = _newest() + timedelta(hours=6)  # every build and read at one instant: nothing moves with the clock


@pytest.fixture
def person(tmp_path, monkeypatch):
    monkeypatch.setattr(prebuilt, "store_views", lambda: None)
    monkeypatch.setattr(prebuilt, "ON_BUILD", [])
    env = {"VIEW": "full", "BIND": "127.0.0.1", "MODEL3D": "off", "WOW_ITEMS": "off", "DEFAULT_CHAR": CHAR,
           "HOME": str(tmp_path / "home"), "ANALYSIS_STATE_DIR": str(tmp_path / "state")}
    store_env, stand_in = D.store_env("sqlite", _rows(CHAR) + _rows(OTHER), tmp_path)
    env |= store_env
    app = ui.App(env, mcp_only=True)
    ctx = tools.Ctx(store=McpStore.from_env(env), default_char=CHAR, bnet=False, who="fixture", env=app.env,
                    prepared=app.read_mcp)
    app.mcp_context = lambda: ctx
    with time_machine.travel(AT, tick=False):
        assert app.prebuilt.check() == "first build"
    yield app, ctx
    stand_in.close()


def key(ctx, tool: str, char: str = CHAR) -> str:
    return tools.stored_prefix(ctx) + tool + ":" + char


def stale(app) -> set[str]:
    p = app.prebuilt
    now = p.stamp_now()
    return {k for k in p.answers if p._stale(p.stamp, k, now) is not None}


def plan_for(app, char: str) -> None:
    from wowstats.plan import store as plans

    f = plans.path(app.env)
    doc = json.loads(f.read_text()) if f.is_file() else {"schema": plans.SCHEMA, "plans": {}}
    doc["plans"].setdefault(char, []).append({"made_t": AT.timestamp() - 3600})
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(doc))


def upload(app, char: str) -> None:
    row = {**fakes.RAW[-1], "char": char, "component": "wow",
           "_time": (_newest() + timedelta(minutes=5)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    row.pop("source_id", None)
    eventstore.get(app.store.vl_url).append(app.store.account_id, [json.dumps(row).encode()])


def test_a_plan_makes_stale_only_the_answers_that_read_that_character_s_plans(person):
    app, ctx = person
    assert all(k in app.prebuilt.deps for k in app.prebuilt.answers)
    plan_for(app, CHAR)
    got = stale(app)
    assert key(ctx, "how_did_my_plan_go") in got
    for tool in ("gear", "dungeons", "character_summary", "deaths", "levels"):
        assert key(ctx, tool) not in got, tool
    assert not [k for k in got if k.endswith(":" + OTHER)], "another character's answers"
    # The build after it works out those alone; the rest are carried.
    with time_machine.travel(AT, tick=False):
        assert app.prebuilt.check() == "changed"
    assert not stale(app)


def test_an_upload_makes_stale_only_the_answers_that_read_its_rows(person):
    app, ctx = person
    upload(app, OTHER)
    got = stale(app)
    assert key(ctx, "character_summary", OTHER) in got
    # Every stored MCP read also reads the character list, over every row
    # (the store answers it, not the per-character cache): an upload makes
    # those stale whoever it was for. The scoping holds where nothing read it.
    assert all("|*" in t or OTHER in t for k in got for t in app.prebuilt.deps[k] if t.startswith("ev:")
               and eventstore.touched_after(*answerdeps.parse_events(t)[:2], answerdeps.parse_events(t)[2],
                                            int(app.prebuilt.deps[k][t])))
    with time_machine.travel(AT, tick=False):
        assert app.prebuilt.check() == "new data"
    assert not stale(app)


def test_every_answer_whose_output_moved_declared_the_input(person):
    """The completeness check: rewrite a plan, a gear choice and upload rows,
    work every answer out again from scratch, and every answer that came out
    different must be one its recorded inputs said was stale."""
    app, ctx = person
    before = dict(app.prebuilt.answers)
    plan_for(app, CHAR)
    gearmode.save(app.env, CHAR, "pvp")
    gearmode.save_pvp(app.env, OTHER, True)
    upload(app, CHAR)
    got = stale(app)
    with time_machine.travel(AT, tick=False):
        fresh = app.page_answers()

    def same(a: dict, b: dict) -> bool:
        return {k: v for k, v in a.items() if k != "generated_at"} == \
            {k: v for k, v in b.items() if k != "generated_at"}

    moved = [k for k in before if k in fresh and not same(before[k], fresh[k])]
    assert moved, "the inputs written moved no answer: the test checks nothing"
    assert [k for k in moved if k not in got] == [], "an answer read an input it didn't declare"


def test_a_call_during_the_person_s_rebuild_is_served_the_answer_it_replaces(person):
    app, ctx = person
    app.prebuilt.watched = True
    expected = tools.call(ctx, "how_did_my_plan_go", {})
    plan_for(app, CHAR)
    with time_machine.travel(AT, tick=False):
        got = tools.call(ctx, "how_did_my_plan_go", {})
    assert got["refreshing"] is True and got["built_at"]
    assert {k: v for k, v in got.items() if k not in ("refreshing", "built_at")} == expected
    assert "refreshing" not in tools.call(ctx, "gear", {})  # what the plan doesn't feed: served as is
