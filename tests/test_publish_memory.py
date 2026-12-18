"""What one publish pass reads and keeps (issue sam-dumont/wow-mcp#540: wow-publish near its
memory limit). A build of the bundles reads the auction scans once and works
out each character's gear inputs once, like the server's rebuild
(Views.build_scope, sam-dumont/wow-mcp#544), however long it takes; and once the pass is done,
the planner's inputs it gathered are let go, as the server's builder does
(planner.prune). Made-up data only (tests.test_public_view's store)."""

from __future__ import annotations

import itertools
import json
import time

from tests.test_publish import _publish, own_planner_inputs  # noqa: F401 - the fixture, used by name
from wow_forever_coach import ahshared, publish
from wow_forever_coach.eventcache import FRESH_S
from wow_forever_coach.plan import planner
from wow_forever_coach.views import Views


def counting(monkeypatch):
    """Each scan read and each gear-inputs computation, on a clock that moves
    past the scans' freshness (eventcache.FRESH_S) at every look: a real
    build takes minutes (240 s for the owner's on 2026-12-06), the fixture's
    a second."""
    reads, worked = [], []
    scans, gear_inputs = ahshared.scans, Views._gear_inputs

    def read(store, loc, agg, ops, start=None, end=None, where="", **k):
        # A read of the whole house's scans, by store and window (sam-dumont/wow-mcp#752: every
        # reader of a build shares one per window, ahshared.build_scope).
        if not where and agg == ahshared.PRICE_AGG:
            reads.append((ahshared.store_key(store), loc, start and round(time.time() - start.timestamp(), -2)))
        return scans(store, loc, agg, ops, start=start, end=end, where=where, **k)

    monkeypatch.setattr(ahshared, "scans", read)
    monkeypatch.setattr(Views, "_gear_inputs", lambda self, c: worked.append((id(self), c)) or gear_inputs(self, c))
    clock = itertools.count(time.monotonic(), FRESH_S + 1)
    monkeypatch.setattr("wow_forever_coach.views.time.monotonic", lambda: next(clock))
    return reads, worked


def test_a_publish_reads_the_scans_once_and_each_characters_gear_inputs_once(tmp_path, monkeypatch):
    reads, worked = counting(monkeypatch)
    env, res, _, _ = _publish(tmp_path, monkeypatch, WOW_ITEMS="off")
    assert res["built"]
    # Once per store and window in the build, whichever view or tool asks.
    assert reads and len(reads) == len(set(reads)), f"{len(reads)} reads of the scans for {len(set(reads))} windows"
    assert worked and len(worked) == len(set(worked)), worked
    assert len({c for _, c in worked}) == res["chars"]


def test_a_pass_lets_go_of_the_planner_inputs_and_says_what_it_holds(tmp_path, monkeypatch, capsys):
    env, res, _, _ = _publish(tmp_path, monkeypatch, WOW_ITEMS="off")
    assert res["built"]
    assert planner._CACHE, "the build gathered the planner's inputs (the Dungeons panel)"
    capsys.readouterr()
    publish.after_pass()
    assert planner._CACHE == {}
    # One memory line, the server's own report (wow_forever_coach.memreport), after the prune.
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"event":"memory"' in x]
    assert len(lines) == 1 and lines[0]["level"] == "info"
    caches = lines[0]["caches"]
    assert caches["answers"] == [] and isinstance(caches["events"], list)
    assert caches["plan.planner._CACHE"]["entries"] == 0
    # Names only: nothing of the person in it.
    assert res["build"] not in json.dumps(lines[0]) and str(tmp_path) not in json.dumps(lines[0])


def test_the_publisher_caps_malloc_arenas_unless_the_environment_does(monkeypatch):
    """sam-dumont/wow-mcp#540: the builds' threads each got a glibc arena that kept what was
    freed in it. Two, as MALLOC_ARENA_MAX=2 on `ui`; the environment wins."""
    from wow_forever_coach.analysis import budget

    calls = []

    class Libc:
        def mallopt(self, param, value):
            calls.append((param, value))
            return 1

    monkeypatch.setattr(budget, "_libc", lambda: Libc())
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)
    assert budget.cap_arenas(2) and calls == [(budget.M_ARENA_MAX, 2)]
    monkeypatch.setenv("MALLOC_ARENA_MAX", "4")
    assert not budget.cap_arenas(2) and len(calls) == 1
