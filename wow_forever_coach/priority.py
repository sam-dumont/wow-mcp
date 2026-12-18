"""Interactive work first: a request someone waits on (a picker click's
variant, an MCP call) runs ahead of the background builds.

A variant clicked while 20 accounts were building took 211 s on the local
demo: it shared the CPU with every build and queued for the one analysis
copy build at a time behind them (sam-dumont/wow-mcp#752). Now the builds wait between two
answers while a request runs (build_turn, called by prebuilt.timed), and a
request takes the copy build's lock before any build waiting for it
(Lock). A build's answer already running finishes first: a request waits
for at most that, not for the builds. A build waits for the requests
running when it reached its turn, never for later ones: a steady stream of
MCP calls (the evaluation's, 50 people's) would otherwise hold it forever.
"""

from __future__ import annotations

import contextlib
import itertools
import threading

_COND = threading.Condition()
_RUNNING: set[int] = set()  # the requests running now, in any thread
_NEXT = itertools.count(1)
_LOCAL = threading.local()


@contextlib.contextmanager
def interactive():
    """Marks the work inside as a request someone waits on."""
    if getattr(_LOCAL, "on", False):  # nested: already counted
        yield
        return
    _LOCAL.on = True
    me = next(_NEXT)
    with _COND:
        _RUNNING.add(me)
    try:
        yield
    finally:
        _LOCAL.on = False
        with _COND:
            _RUNNING.discard(me)
            _COND.notify_all()


def is_interactive() -> bool:
    return getattr(_LOCAL, "on", False)


def running() -> int:
    return len(_RUNNING)


def build_turn() -> None:
    """A build's next answer: it waits for the requests running now (never
    inside a request's own thread, nor for requests that start later)."""
    if is_interactive():
        return
    with _COND:
        ahead = set(_RUNNING)
        _COND.wait_for(lambda: not (ahead & _RUNNING))


class Lock:
    """A lock that a request (interactive) gets before any build waiting
    for it: the analysis copy's one build at a time (copies._BUILD). Each
    request holds it for one copy's build, kept after: no stream of them."""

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
