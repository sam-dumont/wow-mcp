"""Each prepared answer declares what it reads (wowstats.answerdeps, #689),
and a person's MCP calls are served the answer a rebuild replaces, marked,
instead of waiting for it.

No real build: a stand-in person whose few answers read through the real
readers (the plan store, the gear modes file, the kept analysis, the SQLite
event store) and record what they read as App.cached does. The page's
real-build behaviour stays with tests/test_rebuilding.py and
tests/test_stored_answers.py."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from wowstats import analysis, answerdeps, eventstore, gearmode, prebuilt, ui
from wowstats.mcp import tools
from wowstats.plan import store as plans

A, B = "Aaa-Realm", "Bbb-Realm"
CTX = SimpleNamespace(bnet=False, who="fixture")
PREFIX = tools.stored_prefix(CTX)


def _events(person, char: str) -> int:
    answerdeps.note_events(person.store.vl_url, 0, char)  # as the event cache records a character's rows
    rows = eventstore.get(person.store.vl_url).query(0, f'char:="{char}"', datetime(2000, 1, 1, tzinfo=UTC),
                                                     datetime(2100, 1, 1, tzinfo=UTC), 1000)
    return len(rows)


READS = {
    PREFIX + "roster": lambda p: {"chars": [A, B], "default": A},
    PREFIX + "plan_tool:" + A: lambda p: {"answer": {"plan": plans.latest(p.env, A)}},
    PREFIX + "plan_tool:" + B: lambda p: {"answer": {"plan": plans.latest(p.env, B)}},
    PREFIX + "gear_tool:" + A: lambda p: {"answer": {"pvp": gearmode.pvp(p.env, A)}},
    PREFIX + "kept_tool:" + A: lambda p: {"answer": {"kept": bool(analysis.load_state(p.env, A))}},
    PREFIX + "events_tool:" + A: lambda p: {"answer": {"n": _events(p, A)}},
    PREFIX + "events_tool:" + B: lambda p: {"answer": {"n": _events(p, B)}},
    PREFIX + "static_tool:" + A: lambda p: {"answer": {"x": 1}},
}


class Person:
    """An App as the builder and read_mcp see it, its answers from READS."""

    view, mcp_only = "full", True
    read_mcp = ui.App.read_mcp

    def __init__(self, env: dict):
        self.env = env
        self.store = SimpleNamespace(vl_url=eventstore.events_location(env), account_id=0)
        self._building = threading.local()
        self.prebuilt = prebuilt.Prebuilt(self)

    def generation(self) -> int:
        return eventstore.generation_of(self.store)

    def data_mark(self, before=None) -> tuple:
        return str(self.generation()), "n", "fp", "facts", "day"

    def hidden(self):
        return []

    def warm(self) -> None:
        pass

    def answers_now(self) -> dict:
        return {k: fn(self) for k, fn in READS.items()}

    def page_answers(self, only="", keep=None, retry=None, deps=None) -> dict:
        b = self.prebuilt.build
        for key, fn in READS.items():
            if key not in b.answers:
                with answerdeps.capturing() as got:
                    b.answers[key] = {**fn(self), "generated_at": "2026-12-08T00:00:00Z"}
                b.deps[key] = dict(got)
        return b.answers


@pytest.fixture
def person(tmp_path, monkeypatch):
    for name, value in (("ON_BUILD", []), ("store_views", lambda: None)):
        monkeypatch.setattr(prebuilt, name, value)
    monkeypatch.setattr(prebuilt.Prebuilt, "save", lambda self: None)
    env = {"ANALYSIS_STATE_DIR": str(tmp_path / "state"), "EVENTS_STORE": f"sqlite:{tmp_path / 'events'}"}
    (tmp_path / "state").mkdir()
    p = Person(env)
    for char in (A, B):
        upload(p, char)
    assert p.prebuilt.check() == "first build"
    return p


def upload(p, char: str) -> None:
    row = {"_time": datetime.now(UTC).isoformat(), "char": char, "feed": "wow-recorder", "kind": "xp",
           "xp": str(datetime.now(UTC).timestamp())}
    eventstore.get(p.store.vl_url).append(0, [json.dumps(row).encode()])


def plan_for(p, char: str) -> None:
    f = plans.path(p.env)
    doc = json.loads(f.read_text()) if f.is_file() else {"schema": plans.SCHEMA, "plans": {}}
    doc["plans"].setdefault(char, []).append({"made_t": len(doc["plans"].get(char, [])) + 1})
    f.write_text(json.dumps(doc))


def stale(p) -> set[str]:
    s = p.prebuilt
    return {k for k in s.answers if s._stale(s.stamp, k, s.stamp_now()) is not None}


def test_a_plan_makes_stale_only_the_answers_that_read_that_character_s_plans(person):
    plan_for(person, A)  # the plan store's first file: no plan was there at the build
    assert stale(person) == {PREFIX + "plan_tool:" + A}
    assert person.prebuilt.check() == "changed" and not stale(person)


def test_an_upload_makes_stale_only_the_answers_that_read_its_rows(person):
    upload(person, B)
    assert stale(person) == {PREFIX + "events_tool:" + B}
    assert person.prebuilt.check() == "new data" and not stale(person)


def test_every_answer_whose_output_moved_declared_the_input(person):
    """The completeness check: write each input, work every answer out again,
    and every answer that came out different must be one its recorded
    inputs said was stale."""
    before = person.answers_now()
    plan_for(person, A)
    gearmode.save_pvp(person.env, A, True)
    analysis.save_state(person.env, A, {"schema": analysis.SCHEMA, "char": A, "findings": {}})
    upload(person, A)
    got = stale(person)
    after = person.answers_now()
    moved = {k for k in before if before[k] != after[k]}
    assert moved == {PREFIX + t + ":" + A for t in ("plan_tool", "gear_tool", "kept_tool", "events_tool")}
    assert moved <= got, "an answer read an input it didn't declare"


@pytest.mark.parametrize("change", ["plan", "upload"])
def test_a_call_during_the_person_s_rebuild_is_served_the_answer_it_replaces(person, change):
    person.prebuilt.watched = True
    tool = "plan_tool" if change == "plan" else "events_tool"
    expected = person.read_mcp(CTX, tool, {"char": A})
    (plan_for if change == "plan" else upload)(person, A)
    got = person.read_mcp(CTX, tool, {"char": A})  # no build ran: the old answer, at once, never the wait
    assert got == {**expected, "refreshing": True, "built_at": "2026-12-08T00:00:00Z"}
    assert "refreshing" not in person.read_mcp(CTX, "static_tool", {"char": A})  # what the change doesn't feed
    person.prebuilt.answers = None  # no set to fall back on: the wait (the first build)
    with pytest.raises(tools.AnswerBuildingError):
        person.read_mcp(CTX, tool, {"char": A})


class Newcomer(Person):
    """A person whose first build ran before their first upload: the data
    mark's count is the store's, 0 then."""

    def data_mark(self, before=None) -> tuple:
        n = len(eventstore.get(self.store.vl_url).query(0, "*", datetime(2000, 1, 1, tzinfo=UTC),
                                                         datetime(2100, 1, 1, tzinfo=UTC), 1000))
        return str(self.generation()), str(n), "fp", "facts", "day"

    def page_answers(self, only="", keep=None, retry=None, deps=None) -> dict:
        b = self.prebuilt.build
        b.answers[PREFIX + "roster"] = {"chars": [], "default": "", "generated_at": "2026-12-08T00:00:00Z"}
        b.deps[PREFIX + "roster"] = {}  # read no row: there was none
        b.answers[PREFIX + "character_summary:"] = {"tool_error": "No character has any events yet",
                                                    "generated_at": "2026-12-08T00:00:00Z"}
        b.deps[PREFIX + "character_summary:"] = {}
        return b.answers


def test_a_first_upload_while_the_empty_set_is_in_hand_waits_never_says_no_events(tmp_path, monkeypatch):
    """0.16.1's load test: from a person's first upload until its build was in
    (minutes, queued behind 49 others), character_summary answered at once
    from the set built before any event: "No character has any events yet".
    That set is never served once an upload is in: the call says Rebuilding,
    before the build starts and while it runs."""
    for name, value in (("ON_BUILD", []), ("store_views", lambda: None)):
        monkeypatch.setattr(prebuilt, name, value)
    monkeypatch.setattr(prebuilt.Prebuilt, "save", lambda self: None)
    env = {"ANALYSIS_STATE_DIR": str(tmp_path / "state"), "EVENTS_STORE": f"sqlite:{tmp_path / 'events'}"}
    (tmp_path / "state").mkdir()
    p = Newcomer(env)
    assert p.prebuilt.check() == "first build" and p.prebuilt.built_empty()
    p.prebuilt.watched = True
    with pytest.raises(tools.ToolError, match="No character"):
        p.read_mcp(CTX, "character_summary", {})  # nothing uploaded yet: the line is right
    upload(p, A)
    with pytest.raises(tools.AnswerBuildingError):  # due, not started (another person's build holds the slot)
        p.read_mcp(CTX, "character_summary", {})
    seen = []
    page_answers = Newcomer.page_answers

    def during(self, **k):
        with pytest.raises(tools.AnswerBuildingError):
            self.read_mcp(CTX, "character_summary", {})
        seen.append(1)
        return page_answers(self, **k)

    monkeypatch.setattr(Newcomer, "page_answers", during)
    assert p.prebuilt.check() == "new data" and seen == [1]
    assert not p.prebuilt.built_empty()


def test_the_compiled_views_cache_is_no_answer_s_input(tmp_path, monkeypatch):
    """The views cache is named by what the compile reads: written after the
    first build (store_views), it must not make that build's answers stale."""
    from wowstats.analysis import semantic

    kept = tmp_path / "state" / "cache" / "views-x.json"
    monkeypatch.setattr(semantic, "views_kept", lambda sig: kept)
    monkeypatch.setattr(semantic, "_compile_views", lambda sig: (("v", "select 1"),))
    monkeypatch.setattr(semantic, "_SEEN", {})
    answerdeps.add_root(str(tmp_path / "state"))
    for _ in range(2):  # compiled (no file yet), then read from the file
        with answerdeps.capturing() as got:
            assert semantic._view_sql(("views-cache-test", str(tmp_path))) == (("v", "select 1"),)
        semantic._view_sql.cache_clear()
        assert got == {}, got
        semantic.store_views()
    assert kept.is_file()


def test_listing_a_state_folder_is_recorded_once_without_recursing(tmp_path):
    """0.16.0 on the lab: the 3D store's file list (os.scandir under the
    person's state folder) made the hook list the folder for its digest, which
    raised the hook again, until RecursionError on every 3D answer."""
    import os

    root = tmp_path / "state"
    (root / "files").mkdir(parents=True)
    (root / "files" / "1.m2").write_bytes(b"")
    answerdeps.add_root(str(root))
    with answerdeps.capturing() as got:
        assert [p.name for p in (root / "files").iterdir()] == ["1.m2"]
        assert os.listdir(root / "files") == ["1.m2"]
    assert got == {"dir:" + str(root / "files"): answerdeps.dir_digest(str(root / "files"))}
