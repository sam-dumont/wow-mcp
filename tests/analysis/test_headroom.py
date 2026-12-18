"""Admission by the container's live headroom (wow_forever_coach.analysis.budget):
fake cgroup files only, never real memory pressure."""

from __future__ import annotations

import pytest

from wow_forever_coach.analysis import budget, drive, duckproc
from wow_forever_coach.analysis.sql import QueryError

MiB = 1 << 20


def cgroup(root, v: int, limit: str, usage: int, inactive: int) -> str:
    base = root if v == 2 else root / "memory"
    base.mkdir(parents=True, exist_ok=True)
    names = (("memory.max", "memory.current", "inactive_file") if v == 2
             else ("memory.limit_in_bytes", "memory.usage_in_bytes", "total_inactive_file"))
    (base / names[0]).write_text(limit + "\n")
    (base / names[1]).write_text(f"{usage}\n")
    (base / "memory.stat").write_text(f"anon {usage}\nactive_file 1\n{names[2]} {inactive}\n")
    return str(root)


def test_headroom_cgroup_v2(tmp_path):
    root = cgroup(tmp_path, 2, str(5 << 30), 4 << 30, 512 * MiB)
    assert budget.container(root) == {"limit": 5 << 30, "working_set": (4 << 30) - 512 * MiB,
                                      "headroom": (1 << 30) + 512 * MiB}
    assert budget.headroom(root) == (1 << 30) + 512 * MiB


def test_headroom_cgroup_v1(tmp_path):
    root = cgroup(tmp_path, 1, str(2 << 30), 1 << 30, 0)
    assert budget.headroom(root) == 1 << 30
    # Over the limit (inactive file pages not counted): no room, never negative.
    cgroup(tmp_path, 1, str(1 << 30), 2 << 30, 0)
    assert budget.headroom(root) == 0


@pytest.mark.parametrize("v,limit", [(2, "max"), (1, "9223372036854771712")])
def test_no_limit_no_headroom(tmp_path, v, limit):
    root = cgroup(tmp_path, v, limit, 4 << 30, 0)
    assert budget.headroom(root) is None and budget.container(root)["working_set"] == 4 << 30
    assert budget.headroom(str(tmp_path / "none")) is None


def test_how_many_close_follows_the_headroom(monkeypatch):
    need = budget.workspace_cost(128 * MiB)
    for room, n in ((None, 0), (10 * need, 0), (need, 0), (need - 1, 1), (0, 1), (-need, 2)):
        monkeypatch.setattr(budget, "headroom", lambda room=room: room)
        assert budget.to_close(need) == n, room


class FakeWorkspace:
    def __init__(self, used: float, users: int = 0):
        self.used, self.users, self.char, self.at, self.closed = used, users, "x", 0.0, False
        self.worker = self

    def close(self):
        self.closed = True


def test_a_workspace_short_of_headroom_closes_the_least_recently_used(monkeypatch):
    ws = {k: FakeWorkspace(used) for k, used in (("a", 1.0), ("b", 2.0), ("c", 3.0))}
    ws["held"] = FakeWorkspace(0.5, users=1)
    monkeypatch.setattr(drive, "_WS", dict(ws))
    monkeypatch.setattr(drive, "_limits", [10, 0])
    assert drive.sweep(now=10.0) == 0  # under the cap, room enough: nothing closes
    assert drive.sweep(now=10.0, more=2) == 2
    assert ws["a"].closed and ws["b"].closed and not ws["c"].closed and not ws["held"].closed
    assert drive.sweep(now=10.0, more=5) == 1  # a held one never closes
    assert set(drive._WS) == {"held"}


def test_a_query_process_short_of_headroom_is_not_started(monkeypatch):
    import sqlite3

    started = []
    monkeypatch.setattr(duckproc.subprocess, "Popen", lambda *a, **k: started.append(a) or 1 / 0)
    w = duckproc.Worker(sqlite3.connect(":memory:"), memory=128 * MiB)
    monkeypatch.setattr(budget, "headroom", lambda: budget.workspace_cost(128 * MiB) - 1)
    with pytest.raises(QueryError, match="didn't start"):
        w._proc()
    assert started == [] and w.starts == 0
    # Room again: the start goes ahead (here into the fake Popen).
    monkeypatch.setattr(budget, "headroom", lambda: budget.workspace_cost(128 * MiB))
    with pytest.raises(ZeroDivisionError):
        w._proc()
    assert len(started) == 1


def test_the_limit_is_the_process_own_cgroup_s(tmp_path):
    """Outside a container's namespace the process sits in a cgroup below
    the root (a systemd service, the CI perf job's): its limit is that one's."""
    fs = tmp_path / "cgroup"
    (fs / "wow-perf-head-1").mkdir(parents=True)
    (fs / "wow-perf-head-1" / "memory.max").write_text("2147483648\n")
    proc = tmp_path / "cgroup.txt"
    proc.write_text("0::/wow-perf-head-1\n")
    assert budget.own_cgroup(str(proc), str(fs)) == f"{fs}/wow-perf-head-1"
    proc.write_text("0::/\n")  # a container: its own root
    assert budget.own_cgroup(str(proc), str(fs)) == str(fs)
    assert budget.own_cgroup(str(tmp_path / "none"), str(fs)) == str(fs)
