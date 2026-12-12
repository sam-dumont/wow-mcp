"""A start builds each person's set once (wowstats.prebuilt.start). On
2026-12-05 every person's set was built a second time a minute after the
start's first builds, with no upload between: the builder's chore fetched
the suffix tables (itemsuffix.refresh) after the first pass, so the mark
each first build recorded lacked them and the next pass found it moved.
Made-up tables only (tests.test_gear's)."""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest

from wowstats import itemsuffix, prebuilt, upstream

TABLES = {"ItemBonus": "ParentItemBonusListID,Type,Value_0,Value_1\n12746,2,5,7266\n12746,5,14326,0\n",
          "ItemNameDescription": "ID,Description_lang\n14326,of the Elder\n",
          "RandPropPoints": "ID," + ",".join(f"{q}_{n}" for q in ("Good", "Superior", "Epic") for n in range(5))
                            + "\n30," + ",".join(["1"] * 15) + "\n"}


class Person:
    """An App as the builder sees it: its data mark carries the suffix
    tables' part as ui.App.data_mark does (itemsuffix.mark), the rest fixed
    (no upload, the same day, Battle.net and item facts unchanged)."""

    view = "public"  # no market pass

    def __init__(self, env: dict, n: int):
        self.env, self.n, self.builds = env, n, []
        self.store = SimpleNamespace(account_id=n)
        self.prebuilt = prebuilt.Prebuilt(self)

    def generation(self) -> int:
        return 0

    def data_mark(self, before=None) -> tuple:
        facts = "0:0:0" + (f":suffixes-{b}" if (b := itemsuffix.mark(self.env)) else "")
        return "2026-12-05T10:00:00Z", str(self.n), "fp", facts, "2026-12-05"

    def page_answers(self, **kw) -> dict:
        # What a build reads: the suffix tables as they are now.
        self.builds.append(itemsuffix.mark(self.env))
        return {f"char:{self.n}": {"n": self.n}}


@pytest.fixture
def tables(tmp_path, monkeypatch):
    for k in ("KB_GAME_TABLES", "WOW_ITEMS"):
        monkeypatch.setenv(k, "on")
    monkeypatch.setenv("MODEL3D_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(upstream, "fetch", lambda url, timeout: TABLES[url.split("/")[-2]].encode())
    monkeypatch.setattr(itemsuffix, "_retry", {})
    env = dict(os.environ)
    assert itemsuffix.mark(env) == "", "no tables before the first pass (a new pod's empty /tmp)"
    return env


def passes(monkeypatch, apps, chore, n: int) -> None:
    """Run the builder for `n` passes, then hold it."""
    monkeypatch.setattr(prebuilt, "BUILDER", False)
    monkeypatch.setattr(prebuilt, "ON_BUILD", [])
    monkeypatch.setattr(prebuilt, "store_views", lambda: None)
    done, count = threading.Event(), [0]
    hold = threading.Event()

    def wait(_t=None):
        count[0] += 1
        if count[0] >= n:
            done.set()
            hold.wait()

    monkeypatch.setattr(prebuilt.WAKE, "wait", wait)
    prebuilt.start(lambda: apps, chore=chore)
    assert done.wait(30)
    deadline = time.monotonic() + 30
    while prebuilt.busy() and time.monotonic() < deadline:  # each person's check runs in its own thread
        time.sleep(0.05)


def test_a_start_builds_each_person_once_with_the_tables_the_chore_fetches(tables, monkeypatch):
    people = [Person(tables, n) for n in range(4)]
    passes(monkeypatch, people, lambda: itemsuffix.refresh(tables), 3)
    build = itemsuffix.mark(tables)
    assert build, "the chore fetched the tables"
    for p in people:
        # One build, the first, and it read the tables: its recorded mark is
        # the one the later passes find.
        assert p.builds == [build], p.builds
        assert p.prebuilt.mark == p.data_mark()


def test_a_build_says_which_parts_of_the_mark_moved():
    before = ("2026-12-05T10:00:00Z", "10", "fp1", "3:1:7", "2026-12-05")
    assert prebuilt.moved(before, before) == []
    names = dict(zip(prebuilt.MARK_PARTS, range(len(before)), strict=True))
    for name, i in names.items():
        after = tuple(v + "x" if j == i else v for j, v in enumerate(before))
        assert prebuilt.moved(before, after) == [name]
    with_tables = (*before[:3], before[3] + ":suffixes-1.60.1.71139", before[4])
    assert prebuilt.moved(before, with_tables) == ["suffix tables"]
    assert prebuilt.moved(before, before, gen_moved=True) == ["upload"]
    # Names only: no value of either mark in what it says.
    said = " ".join(prebuilt.moved(before, tuple(v + "x" for v in before)))
    assert not any(v in said for v in before)


class Slow(Person):
    """A person whose check takes a while and finds nothing to build."""

    def __init__(self, env: dict, n: int):
        super().__init__(env, n)
        self.checks = 0
        real = self.prebuilt.check

        def check(now=None):
            self.checks += 1
            time.sleep(0.07 * (n + 1))  # unequal: they end one after another
            return real(now)

        self.prebuilt.check = check


def test_one_wake_checks_each_person_a_bounded_number_of_times(tables, monkeypatch):
    """A wake during a person's check checks that person again, once; it
    used to wake the whole pass, which marked the others still checking,
    whose ends woke it again: checks back to back for good (#824)."""
    monkeypatch.setattr(prebuilt, "BUILDER", False)
    monkeypatch.setattr(prebuilt, "ON_BUILD", [])
    monkeypatch.setattr(prebuilt, "store_views", lambda: None)
    people = [Slow(tables, n) for n in range(4)]
    real, stop, hold = prebuilt.WAKE.wait, threading.Event(), threading.Event()

    def wait(t=None):
        if stop.is_set():
            hold.wait()  # the builder thread outlives the test: parked here for good
        return real(t)

    monkeypatch.setattr(prebuilt.WAKE, "wait", wait)
    prebuilt.start(lambda: people, every=3600)
    time.sleep(0.05)
    prebuilt.WAKE.set()  # an upload while the first checks run
    time.sleep(3.0)
    stop.set()
    prebuilt.WAKE.set()
    time.sleep(0.5)
    assert all(p.checks <= 3 for p in people), [p.checks for p in people]
    assert all(p.checks >= 2 for p in people), [p.checks for p in people]  # the first pass and the one woken for
