"""The builds in their own processes (wow_forever_coach.buildproc): which builder
makes whose set, which build goes first (prebuilt.Memory's lanes), the
calls `ui` sends a builder, and the server run as `ui` plus a builder on
the demo's data."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from wow_forever_coach import buildproc, prebuilt
from wow_forever_coach.mcp.tools import AnswerBuildingError
from wow_forever_coach.prebuilt import BACKLOG, FIRST, FRESH


def test_the_builders_are_the_cpus_less_one(monkeypatch):
    monkeypatch.setattr(prebuilt, "cpus", lambda: 2)
    assert buildproc.workers({}) == 1
    monkeypatch.setattr(prebuilt, "cpus", lambda: 1)
    assert buildproc.workers({}) == 1  # one core: still out of the serving process
    monkeypatch.setattr(prebuilt, "cpus", lambda: 8)
    assert buildproc.workers({}) == 7
    assert buildproc.workers({"WOW_BUILDERS": "0"}) == 0
    with pytest.raises(ValueError):
        buildproc.workers({"WOW_BUILDERS": "two"})


def test_the_run_folder_is_in_the_temp_folder_not_sqlite_tmpdir(tmp_path, monkeypatch):
    """The image's root is read-only and /data is writable only with a
    volume: the run's folder goes where /tmp is (0.16.14's smoke test)."""
    ro = tmp_path / "data"
    ro.mkdir(mode=0o555)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))  # what TMPDIR sets
    d = buildproc.run_dir({"SQLITE_TMPDIR": str(ro)})
    assert d == tmp_path / "tmp" / "wow-run" / f"run-{os.getpid()}" and d.is_dir()
    assert not any(ro.iterdir())


def test_one_person_has_one_builder():
    assert {buildproc.owner(a, 3) for a in (4, 4, 4)} == {1}
    assert [buildproc.owner(a, 2) for a in range(1, 7)] == [1, 0, 1, 0, 1, 0]
    assert buildproc.owner(0, 1) == 0


@pytest.fixture
def memory(monkeypatch):
    monkeypatch.setattr(prebuilt, "cpus", lambda: 2)
    monkeypatch.setattr(prebuilt, "headroom", lambda: 1 << 40)
    m = prebuilt.Memory()
    m.peak = 1
    return m


def lanes(m: prebuilt.Memory, waiting: dict[int, int], running: list[int]) -> dict[int, bool]:
    m._waiting = {t: (lambda lane=lane: lane) for t, lane in waiting.items()}
    m._active = {i: [None, None, False, lane] for i, lane in enumerate(running)}
    return {t: m._admits(t) for t in waiting}


def test_an_upload_goes_before_the_backlog(memory):
    # A restart's rebuilds queued first (tickets 1, 2), a seed's first build, then an upload.
    assert lanes(memory, {1: BACKLOG, 2: BACKLOG, 3: FIRST, 4: FRESH}, []) == {
        1: False, 2: False, 3: False, 4: True}
    # A rebuild of the backlog under way: the upload still starts, in the slot kept for it.
    assert lanes(memory, {1: BACKLOG, 4: FRESH}, [BACKLOG]) == {1: False, 4: True}
    # The backlog alone: one build of it at a time, the older first.
    assert lanes(memory, {1: BACKLOG, 2: BACKLOG}, []) == {1: True, 2: False}
    assert lanes(memory, {2: BACKLOG}, [BACKLOG]) == {2: False}
    # Two uploads: both run, the older first; past the CPUs nothing more starts.
    assert lanes(memory, {5: FRESH, 6: FRESH}, []) == {5: True, 6: False}
    assert lanes(memory, {6: FRESH}, [FRESH]) == {6: True}
    # An upload starts one past the CPUs, beside two long builds; never two past.
    assert lanes(memory, {6: FRESH}, [FRESH, BACKLOG]) == {6: True}
    assert lanes(memory, {6: FRESH}, [FRESH, FIRST, BACKLOG]) == {6: False}
    assert lanes(memory, {1: BACKLOG}, [FRESH, FRESH]) == {1: False}


def test_the_shorter_upload_goes_first(memory):
    memory._costs = {5: 230.0, 6: 12.5}  # the long history's last build, a typical one's
    assert lanes(memory, {5: FRESH, 6: FRESH}, []) == {5: False, 6: True}


def test_a_waiting_build_moves_up_when_an_upload_comes(memory):
    order, lane = [], {"x": BACKLOG}
    slot = memory.acquire(lambda: BACKLOG)  # a rebuild of the backlog under way

    def wait(name, fn):
        s = memory.acquire(fn)
        order.append(name)
        memory.release(s)

    rebuild = threading.Thread(target=wait, args=("rebuild", lambda: BACKLOG))
    person = threading.Thread(target=wait, args=("person", lambda: lane["x"]))
    rebuild.start()
    time.sleep(0.1)
    person.start()
    time.sleep(0.1)
    assert order == []  # both wait: one backlog build at a time
    lane["x"] = FRESH  # that person uploaded meanwhile
    with memory._cond:
        memory._cond.notify_all()
    person.join(5)
    assert order == ["person"]
    memory.release(slot)
    rebuild.join(5)
    assert order == ["person", "rebuild"]


class Person:
    def __init__(self, gen: int):
        self.gen = gen
        self.store = SimpleNamespace(account_id=1)
        self.env, self.view = {}, "public"

    def generation(self) -> int:
        return self.gen


def test_the_lane_of_a_build():
    app = Person(0)
    p = prebuilt.Prebuilt(app)
    assert p.lane("first build") == BACKLOG  # a start with nothing uploaded: the backlog
    app.gen = 1
    assert p.lane("first build") == FIRST  # the seed's upload, no set yet
    p.answers, p.gen = {"x": {}}, 1
    assert p.lane("daily rebuild") == BACKLOG
    app.gen = 2
    assert p.lane("new data") == FRESH
    app.gen = 1
    assert p.lane("changed") == FRESH  # a choice saved


def test_a_call_comes_back_with_its_answer_or_its_error():
    folder = Path(tempfile.mkdtemp(prefix="wb", dir="/tmp"))
    key = os.urandom(32)

    class Odd(Exception):
        def __init__(self, a, b):
            super().__init__(f"{a}{b}")

    def odd():
        raise Odd(1, 2)

    ops = {"echo": lambda x: {"x": x}, "wait": lambda: (_ for _ in ()).throw(AnswerBuildingError("busy", retry=7)),
           "odd": odd}
    buildproc.Serve(str(folder / buildproc.SOCKET.format(0)), key, ops).start()
    b = buildproc.Builder({}, folder, key)
    assert b.call("echo", 3) == {"x": 3}
    with pytest.raises(AnswerBuildingError) as e:
        b.call("wait")
    assert e.value.retry == 7 and "busy" in str(e.value)
    with pytest.raises(RuntimeError, match="in the builder"):  # an error that can't be made again: its text
        b.call("odd")


def test_the_server_serves_while_its_builder_builds():
    """`wow-forever-coach ui` with one builder process on the demo's events: the
    builder makes the set, `ui` serves it from the set's file, and /healthz
    answers within the readiness probe's second throughout. SQLITE_TMPDIR
    is read-only, as the image's /data is with no volume mounted there
    (its smoke test): the run's folder goes to the temp folder (TMPDIR)."""
    from tests import degraded
    from wow_forever_coach import eventstore

    tmp = tempfile.mkdtemp(prefix="wowsplit", dir="/tmp")
    ro = Path(tmp, "read-only")
    ro.mkdir(mode=0o555)
    loc = f"sqlite:{tmp}/events"
    eventstore.get(loc).append(0, degraded.rows_for("full"))
    port = 18000 + os.getpid() % 1000
    env = {**os.environ, "VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "PORT": str(port),
           "EVENTS_STORE": loc, "VM_URL": "", "MODEL3D": "off", "DEFAULT_CHAR": degraded.CHAR, "HOME": tmp,
           "ANALYSIS_STATE_DIR": f"{tmp}/state", "WOW_ITEMS": "off", "SQLITE_TMPDIR": str(ro), "TMPDIR": tmp,
           "WOW_BUILDERS": "1"}
    with open(f"{tmp}/server.log", "w") as log:
        p = subprocess.Popen([sys.executable, "-m", "wow_forever_coach", "ui"], env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        took, health = [], None
        end = time.monotonic() + 240
        while time.monotonic() < end:
            t0 = time.monotonic()
            try:
                health = json.load(urllib.request.urlopen(url + "/healthz", timeout=5))
            except OSError:
                time.sleep(0.5)
                continue
            took.append(time.monotonic() - t0)
            if health.get("answers") == "ready":
                break
            time.sleep(0.5)
        log_text = Path(f"{tmp}/server.log").read_text()
        assert health and health.get("answers") == "ready", log_text[-3000:]
        # The set is served the moment it's in; its log line comes after the
        # set's size is measured, a moment later on a slow runner.
        end = time.monotonic() + 30
        while "first build:" not in log_text and time.monotonic() < end:
            time.sleep(0.5)
            log_text = Path(f"{tmp}/server.log").read_text()
        assert health["builders"] == health["builders_running"] == 1
        assert max(took) < 1.0, took
        assert "first build:" in log_text and "builder 0 of 1 running" in log_text
        assert Path(tmp, "wow-run").is_dir() and not any(ro.iterdir())
        # The full view's answer is worked out by the builder on its first
        # request (prebuilt.Prebuilt.lazy): the page's loading state (503,
        # Retry-After) while it takes longer than the request waits, then it.
        end = time.monotonic() + 120
        while True:
            try:
                with urllib.request.urlopen(f"{url}/api/char?name={degraded.CHAR}", timeout=30) as r:
                    assert r.status == 200 and isinstance(json.load(r), dict)
                    break
            except urllib.error.HTTPError as e:
                body = json.load(e)
                assert e.code == 503 and body.get("why") == "working" and time.monotonic() < end, body
                time.sleep(float(e.headers.get("Retry-After") or 2))
        health = json.load(urllib.request.urlopen(url + "/healthz", timeout=5))
        assert health.get("answers") == "ready"
    finally:
        p.terminate()
        p.wait(30)
