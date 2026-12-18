"""Where one MCP call's time went (sam-dumont/wow-mcp#823): the waits for a lock another call
holds, the cache hits and misses, the builds it ran. The MCP server opens a
trace per tool call and puts it on the call's `mcp_call` line as `stages`
(docs/mcp.md, "What the logs show"): per stage, its seconds and how many times
it ran. Counts and seconds only, never an argument or answer.

Stages nest (a copy build inside the planner's gather): each one's seconds
are its own wall time, the enclosing stage's include them."""

from __future__ import annotations

import contextlib
import contextvars
import time

_CUR: contextvars.ContextVar[dict | None] = contextvars.ContextVar("calltrace", default=None)


@contextlib.contextmanager
def tracing():
    """{stage: [seconds, times]} of the code inside (this context)."""
    got: dict[str, list] = {}
    tok = _CUR.set(got)
    try:
        yield got
    finally:
        _CUR.reset(tok)


@contextlib.contextmanager
def stage(name: str):
    got = _CUR.get()
    if got is None:
        yield
        return
    t0 = time.monotonic()
    try:
        yield
    finally:
        entry = got.setdefault(name, [0.0, 0])
        entry[0] += time.monotonic() - t0
        entry[1] += 1


def add(name: str, seconds: float) -> None:
    """A stage timed by the caller."""
    got = _CUR.get()
    if got is not None:
        entry = got.setdefault(name, [0.0, 0])
        entry[0] += seconds
        entry[1] += 1


def merge(stages: dict) -> None:
    """Another trace's stages ({stage: [seconds, times]}), added to this one: the
    builder's part of a call it worked out for the serving process (wow_forever_coach.buildproc)."""
    got = _CUR.get()
    if got is not None:
        for name, (seconds, times) in stages.items():
            entry = got.setdefault(name, [0.0, 0])
            entry[0] += seconds
            entry[1] += times


def count(name: str) -> None:
    """A stage that takes no time of its own: a cache hit or miss."""
    got = _CUR.get()
    if got is not None:
        got.setdefault(name, [0.0, 0])[1] += 1


@contextlib.contextmanager
def held(lock, name: str):
    """`lock` held for the block, the wait for it timed as `wait:<name>`.
    Entered as a context manager, as `with lock:` would: any lock-like
    object works, not only one with acquire/release."""
    with contextlib.ExitStack() as stack:
        with stage("wait:" + name):
            stack.enter_context(lock)
        yield
