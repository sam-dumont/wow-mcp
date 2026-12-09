"""The builder's CPU work beside the GIL: worker processes for the parts of
a build that are pure functions of plain data and the release's reference
files (wowstats.prebuilt).

A person's build is Python under one GIL; the server's process used 1.1 to
1.3 of the pod's 2 CPUs through 0.16.1's load test. The gear advice of each
past level (the level slider's "best upgrades then", Views._bis_at) is a
third of a build and reads nothing but the sheet then, the level, the
weights and the release's gear data: it goes to these workers while the
build thread works out the rest.

- Spawned, never forked: the server has hundreds of threads, and a fork
  copies whatever lock one of them holds.
- cpus() - 1 workers (the build thread is the other CPU), started at the
  first use and kept: each reads the gear data once. None on one CPU: the
  work runs in the build thread as before.
- Byte-identical answers: a worker runs the same function on the same
  values; what it reads under a person's state folder comes back with the
  answer and is recorded where it is used (wowstats.answerdeps), as if read
  there.
- A worker that dies takes its answers with it: the build works them out in
  its own thread (bis_at's caller), and the pool starts again next time.
"""

from __future__ import annotations

import concurrent.futures as cf
import multiprocessing
import os
import threading

_POOL: cf.ProcessPoolExecutor | None = None
_LOCK = threading.Lock()


def size() -> int:
    """How many workers: the CPUs less the build thread's (prebuilt.cpus),
    WOW_BUILD_WORKERS when set (0: none)."""
    from wowstats import prebuilt

    raw = os.environ.get("WOW_BUILD_WORKERS", "").strip()
    if raw.isdigit():
        return int(raw)
    return max(0, prebuilt.cpus() - 1)


def pool() -> cf.ProcessPoolExecutor | None:
    """The workers, started at the first call; None with none to start."""
    global _POOL
    with _LOCK:
        if _POOL is None:
            n = size()
            if n < 1:
                return None
            _POOL = cf.ProcessPoolExecutor(n, mp_context=multiprocessing.get_context("spawn"))
        return _POOL


def drop() -> None:
    """A broken pool (a worker died): the next call starts another."""
    global _POOL
    with _LOCK:
        p, _POOL = _POOL, None
    if p is not None:
        p.shutdown(wait=False, cancel_futures=True)


def submit(fn, *args):
    """fn(*args) in a worker, as a future; None without workers."""
    p = pool()
    if p is None:
        return None
    try:
        return p.submit(fn, *args)
    except (cf.BrokenExecutor, RuntimeError):
        drop()
        return None


def taken(fut):
    """A future's (ok, value): (False, None) when the caller should work it
    out itself: not started yet (cancelled here, so the build thread never
    waits behind a queue it could do itself) or its worker died (the pool
    starts again next time). Its own error (a GearError): worked out again
    in the build thread, which says it as before."""
    if fut is None or fut.cancel():
        return False, None
    try:
        return True, fut.result()
    except cf.BrokenExecutor:
        drop()
        return False, None
    except Exception:  # noqa: BLE001 - the answer's own error: raised again where it is worked out
        return False, None


def advise(sheet: dict, kw: dict, roots: list[str]) -> tuple[dict, dict]:
    """gear.advise(reference, sheet, **kw) in a worker, with what it read
    under `roots`. A GearError is raised to the caller as is."""
    from wowstats import answerdeps
    from wowstats import gear as gearmod

    for r in roots:
        answerdeps.add_root(r)
    with answerdeps.capturing() as deps:
        a = gearmod.advise(gearmod.reference(), sheet, **kw)
    return a, dict(deps)


def bis_at(sheet: dict, level: int, weights: str | None, roots: list[str]) -> tuple[str, dict | None, dict]:
    """Views._bis_at's advice in a worker: ("ok", the answer's part) or
    ("none", None) where it gives none, with what it read under `roots`
    (the person's state folders: wowstats.answerdeps)."""
    from wowstats import answerdeps
    from wowstats import gear as gearmod

    for r in roots:
        answerdeps.add_root(r)
    with answerdeps.capturing() as deps:
        try:
            a = gearmod.advise(gearmod.reference(), sheet, level=level, weights=weights)
        except (gearmod.GearError, ValueError, TypeError):
            return "none", None, dict(deps)
    return "ok", bis_part(a), dict(deps)


def bis_part(a: dict) -> dict:
    """What a level's snapshot keeps of the advice."""
    return {"gear_score": a.get("gear_score"), "upgrades": a.get("upgrades", [])[:5], "spec": a.get("spec")}
