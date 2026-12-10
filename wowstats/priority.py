"""Interactive work first: a request someone waits on (a picker click's
variant, an MCP call) runs ahead of the background builds.

A variant clicked while 20 accounts were building took 211 s on the local
demo: it shared the CPU with every build and queued for the one analysis
copy build at a time behind them (#752). Now the builds wait between two
answers while a request runs (build_turn, called by prebuilt.timed), and a
request takes the copy build's lock before any build waiting for it
(Lock). A build's answer already running finishes first: a request waits
for at most that, not for the builds.
"""

from __future__ import annotations

import contextlib
import threading

_COND = threading.Condition()
_RUNNING = 0  # requests running now, in any thread
_LOCAL = threading.local()


@contextlib.contextmanager
def interactive():
    """Marks the work inside as a request someone waits on."""
    global _RUNNING
    if getattr(_LOCAL, "on", False):  # nested: already counted
        yield
        return
    _LOCAL.on = True
    with _COND:
        _RUNNING += 1
    try:
        yield
    finally:
        _LOCAL.on = False
        with _COND:
            _RUNNING -= 1
            _COND.notify_all()


def is_interactive() -> bool:
    return getattr(_LOCAL, "on", False)


def running() -> int:
    return _RUNNING


def build_turn() -> None:
    """A build's next answer: it waits while a request runs (never inside
    a request's own thread)."""
    if is_interactive():
        return
    with _COND:
        _COND.wait_for(lambda: _RUNNING == 0)


class Lock:
    """A lock that a request (interactive) gets before any build waiting
    for it: the analysis copy's one build at a time (copies._BUILD)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._held = False
        self._first = 0  # requests waiting for it

    def acquire(self) -> None:
        first = is_interactive()
        with self._cond:
            if first:
                self._first += 1
            try:
                self._cond.wait_for(lambda: not self._held and (first or self._first == 0))
            finally:
                if first:
                    self._first -= 1
            self._held = True

    def release(self) -> None:
        with self._cond:
            self._held = False
            self._cond.notify_all()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()
