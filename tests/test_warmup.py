"""The start's warm-up (wowstats.warmup): shared steps once, a call during it
joins the same work, the budget stops it."""

import io
import threading
import time
import types
from datetime import UTC, datetime, timedelta

import pytest

from wowstats import warmup
from wowstats.analysis import kb


@pytest.fixture(autouse=True)
def _fresh():
    warmup._reset()
    kb.reset_shared()
    yield
    warmup._reset()
    kb.reset_shared()


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class App:
    """What the warm-up reads of a ui.App: its characters and its default."""

    def __init__(self, rows, default=None):
        self.rows = rows
        self.settings = types.SimpleNamespace(default_char=default)

    def chars(self):
        return {"chars": self.rows}

    @staticmethod
    def valid_char(name):
        return "-" in name


def ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def test_the_shared_steps_run_once_per_process():
    calls = []
    steps = [("kb", lambda b: calls.append("kb") or "built"), ("cards", lambda b: calls.append("cards") or "1 on disk")]
    t1 = warmup.start({}, list, "single", steps=steps, out=io.StringIO())
    t2 = warmup.start({}, list, "single", steps=steps)
    assert t1 is t2
    t1.join(5)
    assert calls == ["kb", "cards"]
    rep = warmup.report()
    assert [s["name"] for s in rep["steps"]] == ["kb", "cards"] and rep["budget"] == warmup.BUDGET_S
    assert "kb" in warmup.line(rep) and "cards" in warmup.line(rep)


def test_off_when_the_budget_is_zero():
    assert warmup.start({"WOW_WARMUP_S": "0"}, list, "single", steps=[("kb", lambda b: 1 / 0)]) is None


def test_a_call_during_the_warm_up_waits_for_its_kb_build_never_a_second(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    builds = []

    def slow_build(env=None, game=None, tables_now=False):
        builds.append(tables_now)
        entered.set()
        release.wait(5)
        return types.SimpleNamespace(meta={"game_build": "test"})

    monkeypatch.setattr(kb, "build", slow_build)
    env = {"KB_GAME_TABLES": "off"}
    t = warmup.start(env, list, "single", steps=[("kb", warmup.kb_step(env))], out=io.StringIO())
    assert entered.wait(5)
    got = []
    caller = threading.Thread(target=lambda: got.append(kb.shared(env)))
    caller.start()
    caller.join(0.2)
    assert caller.is_alive()  # waiting on the warm-up's build
    release.set()
    caller.join(5)
    t.join(5)
    assert builds == [True] and got[0] is kb._SHARED["kb"]  # the warm-up's build, its game tables fetched first


def test_the_budget_stops_the_characters_and_the_steps_after_them():
    clock = Clock()
    apps = [App([{"char": "Old-Realm", "last_seen": ago(30)}, {"char": "A-Realm", "last_seen": ago(0.1)},
                 {"char": "B-Realm", "last_seen": ago(1)}, {"char": "C-Realm", "last_seen": ago(2)}])]
    built = []

    def work(app, name):
        built.append(name)
        clock.t += 20  # a copy build of 20 s

    steps = [("copies", warmup.chars_step(lambda: apps, 7, work)), ("sql views", lambda b: "stored")]
    rep = warmup.run(steps, warmup.Budget(30, clock))
    assert built == ["A-Realm", "B-Realm"]  # B starts at 20 s, under 30; C would start at 40
    copies = rep["steps"][0]
    assert copies["warmed"]["left (budget)"] == 1 and len(copies["warmed"]["each"]) == 2
    assert rep["steps"][1] == {"name": "sql views", "skipped": "budget"}
    assert "skipped (budget)" in warmup.line({**rep, "budget": 30})


def test_active_characters_newest_first_one_of_each_person_before_the_second():
    owner = App([{"char": "Alt-Realm", "last_seen": ago(0.5)}, {"char": "Main-Realm", "last_seen": ago(3)},
                 {"char": "Gone-Realm", "last_seen": ago(9)}], default="Main-Realm")
    friend = App([{"char": "One-Realm", "last_seen": ago(1)}, {"char": "Two-Realm", "last_seen": ago(2)}])
    got = [(a is owner, n) for a, n in warmup.active([owner, friend], 7)]
    assert got == [(True, "Main-Realm"), (False, "One-Realm"), (True, "Alt-Realm"), (False, "Two-Realm")]


def test_the_cap_keeps_the_copies_that_stay_open():
    apps = [App([{"char": f"C{i}-Realm", "last_seen": ago(i * 0.1)} for i in range(5)])]
    built = []
    rep = warmup.run([("copies", warmup.chars_step(lambda: apps, 7, lambda a, n: built.append(n), cap=lambda: 2))],
                     warmup.Budget(30, Clock()))
    assert built == ["C0-Realm", "C1-Realm"] and "left (budget)" not in rep["steps"][0]["warmed"]


def test_the_copies_wait_for_the_rosters_first_build(monkeypatch):
    # Started with the process, the warm-up met every roster mid first build (prebuilt.Rebuilding) and warmed no
    # copy; it now looks again until the roster reads, within its budget.
    from wowstats import prebuilt

    class Building(App):
        reads = 0

        def chars(self):
            Building.reads += 1
            if Building.reads < 4:
                raise prebuilt.Rebuilding({"line": "Building the page for the first time."}, 2)
            return super().chars()

    monkeypatch.setattr(warmup, "REBUILD_POLL_S", 0)
    apps, built = [Building([{"char": "Main-Realm", "last_seen": ago(1)}])], []
    rep = warmup.run([("copies", warmup.chars_step(lambda: apps, 7, lambda a, n: built.append(n)))],
                     warmup.Budget(30, Clock()))
    assert built == ["Main-Realm"] and rep["steps"][0]["warmed"]["each"]


def test_a_failed_step_is_said_and_the_next_runs():
    rep = warmup.run([("kb", lambda b: 1 / 0), ("cards", lambda b: "off")], warmup.Budget(30, Clock()))
    assert "ZeroDivisionError" in rep["steps"][0]["error"] and rep["steps"][1]["warmed"] == "off"


def test_a_builder_warms_the_copies_first_and_the_kb_last():
    assert [n for n, _ in warmup.steps_for({}, list, "builder")] == ["copies", "sql views", "cards", "kb"]
    assert [n for n, _ in warmup.steps_for({}, list, "front")] == ["events"]


def test_a_step_waits_for_the_price_history_refreshes_and_the_wait_is_not_budget():
    # The builder at a start read three people's price history beside the warm-up's KB build: 64 s for a 2 to
    # 6 s build (2026-12-20). A step now starts once the refreshes under way are done; a refresh that starts
    # during a step waits for it.
    clock, turns = Clock(), warmup.Turns()
    in_refresh, release, order = threading.Event(), threading.Event(), []

    def refresh():
        with turns.refresh():
            in_refresh.set()
            release.wait(5)
            clock.t += 40  # the refreshes' 40 s
            order.append("refresh")

    r = threading.Thread(target=refresh)
    r.start()
    assert in_refresh.wait(5)

    def kb_step(b):
        order.append("kb")
        clock.t += 5
        return "built"

    got = []
    w = threading.Thread(target=lambda: got.append(warmup.run([("kb", kb_step)], warmup.Budget(30, clock), turns)))
    w.start()
    w.join(0.2)
    assert w.is_alive() and order == []  # waiting for the refresh
    release.set()
    w.join(5)
    r.join(5)
    rep = got[0]
    assert order == ["refresh", "kb"]
    assert rep["steps"][0]["seconds"] == 5 and rep["steps"][0]["waited"] == 40 and rep["seconds"] == 5
    assert "waited 40.0 s for the price history" in warmup.line({**rep, "budget": 30})


def test_a_refresh_waits_for_the_step_under_way():
    turns, order = warmup.Turns(), []
    in_step, release = threading.Event(), threading.Event()

    def step(b):
        in_step.set()
        release.wait(5)
        order.append("step")

    w = threading.Thread(target=lambda: warmup.run([("copies", step)], warmup.Budget(30), turns))
    w.start()
    assert in_step.wait(5)

    def refresh():
        with turns.refresh():
            order.append("refresh")

    r = threading.Thread(target=refresh)
    r.start()
    r.join(0.2)
    assert r.is_alive()
    release.set()
    r.join(5)
    w.join(5)
    assert order == ["step", "refresh"]


def test_the_next_step_waits_for_a_refresh_waiting_for_its_turn():
    # A first call reads its prices from the store a refresh fills (ahshared.prepared): a refresh that
    # waited for the step under way goes before the warm-up's next step.
    turns, order = warmup.Turns(), []
    in_step, release = threading.Event(), threading.Event()

    def first(b):
        in_step.set()
        release.wait(5)
        order.append("copy 1")

    def second(b):
        order.append("copy 2")

    w = threading.Thread(target=lambda: warmup.run([("one", first), ("two", second)], warmup.Budget(30), turns))
    w.start()
    assert in_step.wait(5)

    def refresh():
        with turns.refresh():
            time.sleep(0.1)
            order.append("refresh")

    r = threading.Thread(target=refresh)
    r.start()
    time.sleep(0.1)
    release.set()
    r.join(5)
    w.join(5)
    assert order == ["copy 1", "refresh", "copy 2"]
