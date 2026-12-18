"""The build's worker processes (wow_forever_coach.workers): what a worker works out
is what the build thread would have, and the build thread never waits
behind a queue it could work through itself."""

from __future__ import annotations

import concurrent.futures as cf

import pytest

from tests.test_prebuilt import CountingStore
from tests.test_public_view import CHAR
from tests.test_stored_answers import app_on
from wow_forever_coach import insights, workers
from wow_forever_coach.gear import tables as geartables


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setenv("WOW_BUILD_WORKERS", "1")
    workers.drop()
    yield
    workers.drop()


def test_a_level_s_advice_from_a_worker_is_the_build_thread_s(tmp_path, monkeypatch, pool):
    app, _ = app_on(tmp_path, monkeypatch, CountingStore())
    v = app.views
    data, wins, _, gh, _ = v.snapshot_inputs(CHAR)
    levels = [(lv, g) for lv, span in wins.items() if (g := insights.snapshot_gear(span, gh))]
    assert levels
    here = {lv: v._bis_at(CHAR, lv, g, data) for lv, g in levels}  # no build: worked out here
    with v.build_scope():
        v.prefetch_bis(CHAR)
        sent = dict(v._hold()["bis"])
        assert set(sent) == {(CHAR, lv) for lv, _ in levels}
        cf.wait(sent.values())
        got = {lv: v._bis_at(CHAR, lv, g, data) for lv, g in levels}
    assert got == here and any(x and x["upgrades"] for x in got.values())


def test_a_task_no_worker_started_is_the_caller_s():
    f = cf.Future()
    assert workers.taken(f) == (False, None) and f.cancelled()
    done = cf.Future()
    done.set_running_or_notify_cancel()
    done.set_result(1)
    assert workers.taken(done) == (True, 1)
    failed = cf.Future()
    failed.set_running_or_notify_cancel()
    failed.set_exception(geartables.GearError("no class"))
    assert workers.taken(failed) == (False, None)  # worked out again where it is said


def test_no_workers_when_set_off(monkeypatch):
    monkeypatch.setenv("WOW_BUILD_WORKERS", "0")
    workers.drop()
    assert workers.submit(workers.bis_part, {}) is None


def test_cpus_is_the_pod_s_quota_not_the_host_s(tmp_path, monkeypatch):
    """A 2-CPU pod on a bigger node: cpu.max says 2, the host has more (sam-dumont/wow-mcp#752)."""
    from wow_forever_coach import prebuilt

    cap = tmp_path / "cpu.max"
    monkeypatch.setattr(prebuilt, "CPU_MAX", cap)
    monkeypatch.setattr(prebuilt.os, "sched_getaffinity", lambda _pid: set(range(16)), raising=False)
    cap.write_text("200000 100000\n")
    assert prebuilt.cpus() == 2
    cap.write_text("150000 100000\n")
    assert prebuilt.cpus() == 2  # rounded up
    cap.write_text("max 100000\n")
    assert prebuilt.cpus() == 16
    monkeypatch.setattr(prebuilt.os, "sched_getaffinity", lambda _pid: {0, 1, 2}, raising=False)
    cap.write_text("800000 100000\n")
    assert prebuilt.cpus() == 3  # pinned to fewer CPUs than the quota
    monkeypatch.delenv("WOW_BUILD_WORKERS", raising=False)
    assert workers.size() == 2
