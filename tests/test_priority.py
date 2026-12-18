"""sam-dumont/wow-mcp#752: a request someone waits on (a variant, an MCP call) runs ahead of
the background builds: a gear click took 211 s while 20 accounts built."""

from __future__ import annotations

import threading
import time

from wow_forever_coach import prebuilt, priority


def _busy(s: float) -> None:
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        pass


def test_builds_wait_between_answers_while_a_request_runs():
    starts: list[float] = []
    stop = threading.Event()

    def build():
        with prebuilt.stages():
            i = 0
            while not stop.is_set():
                with prebuilt.timed(f"overview:x{i}"):
                    starts.append(time.monotonic())
                    _busy(0.02)
                i += 1

    builds = [threading.Thread(target=build, daemon=True) for _ in range(20)]
    for b in builds:
        b.start()
    time.sleep(0.2)
    alone = time.perf_counter()
    _busy(0.3)
    alone = time.perf_counter() - alone
    with priority.interactive():
        t0 = time.monotonic()
        _busy(0.3)
        t1 = time.monotonic()
    stop.set()
    for b in builds:
        b.join(5)
    # No build began an answer while the request ran (the ones under way
    # when it came in end within their own 0.02 s).
    assert not [s for s in starts if t0 + 0.1 < s < t1]
    assert t1 - t0 < 3 * alone + 0.2
    assert priority.running() == 0


def test_a_request_gets_the_copy_lock_before_waiting_builds():
    lock = priority.Lock()
    order: list[str] = []
    lock.acquire()  # a build holds it

    def take(name: str, first: bool):
        def run():
            if first:
                with priority.interactive(), lock:
                    order.append(name)
            else:
                with lock:
                    order.append(name)
        return threading.Thread(target=run)

    waiting = [take(f"build{i}", False) for i in range(5)]
    for t in waiting:
        t.start()
    time.sleep(0.1)
    req = take("request", True)
    req.start()
    time.sleep(0.1)
    lock.release()
    for t in [*waiting, req]:
        t.join(5)
    assert order[0] == "request" and len(order) == 6


def test_a_stream_of_requests_never_holds_a_build_forever():
    """A build waits for the requests running when it reached its turn, not
    for the ones after: the evaluation's MCP calls back to back starved the
    page build that their answers waited for."""
    stop = threading.Event()

    def stream():
        while not stop.is_set():
            with priority.interactive():
                time.sleep(0.01)

    callers = [threading.Thread(target=stream, daemon=True) for _ in range(4)]
    for c in callers:
        c.start()
    time.sleep(0.05)
    done = threading.Event()

    def build():
        with prebuilt.stages():
            for i in range(5):
                with prebuilt.timed(f"overview:y{i}"):
                    pass
        done.set()

    threading.Thread(target=build, daemon=True).start()
    assert done.wait(5)
    stop.set()
    for c in callers:
        c.join(5)
