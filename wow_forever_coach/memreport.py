"""What the `ui` process holds in memory, said once after each rebuild of the
prepared answers (wow_forever_coach.prebuilt.ON_BUILD), never on a request.

On 0.15.5 `ui` sat at 4.1-4.5 GiB at idle under a 5 GiB limit and was
OOM-killed twice (2026-12-05), and nothing in the process said so. This
report is one JSON log line, `"event":"memory"`, kept in LAST too:

- process: resident, anonymous and file-backed bytes and the thread count
  (/proc/self/status);
- container: the cgroup's working set, its limit and the headroom left
  (wow_forever_coach.analysis.budget.container);
- allocator: glibc's mallinfo2 (glibc 2.33+). Its `heap`, `in_use` and
  `free` sum every malloc arena (glibc's __libc_mallinfo2 walks the arena
  list; the man page's "main arena only" predates that); `mmapped` is the
  process' blocks mmapped directly, counted once. And CPython's allocated
  blocks;
- caches: an estimate of each large in-process holder's size and its entry
  counts: the per-person event caches, the prepared answer sets, the
  analysis copies (their Python side, and DuckDB's own bytes from
  duckdb_memory()) and workspaces, and the module caches in HOLDERS. An
  answer set shares its equal parts (prebuilt.deduplicated), which a
  sample can't see whole: its figure is an upper bound. Per
  person entries are numbered, never named.

Not on /healthz: that answers anyone who reaches the server, without a
login (docs/install.md, "Reverse proxy").

The sizes are a sampled deep size (`deep_size`): a bounded number of
objects read, never the whole heap. A report that fails says so in the log
and never touches the rebuild that called it.
"""

from __future__ import annotations

import ctypes
import json
import random
import sys
import threading
import time

from wow_forever_coach import eventcache
from wow_forever_coach.analysis import budget
from wow_forever_coach.analysis.duckproc import _rss

# The objects one estimate reads, at most about this many per level of the
# structure: the sample is spread over the containers it meets (`deep_size`).
# Measured on a synthetic 60,000-row history of 43 MiB (2026-12-05): within
# 3 % of the true size from 256 to 16,384, and 4,096 read it in 8 ms (16,384:
# 28 ms). tests/test_memreport.py holds it to 10 %.
SAMPLE = 4096
# Module caches that hold a lot by their code: (module, attribute). Read only
# when the module is already loaded.
HOLDERS = (("wow_forever_coach.analysis.pages", "_memo"), ("wow_forever_coach.plan.planner", "_CACHE"),
           ("wow_forever_coach.mcp.reads", "_VIEWS"), ("wow_forever_coach.mcp.reads", "_MISSING"),
           ("wow_forever_coach.character3d", "_CACHE"), ("wow_forever_coach.gear.refdata", "_CACHE"),
           ("wow_forever_coach.itemfacts", "_READERS"), ("wow_forever_coach.analysis.kb", "_SHARED"),
           # The client tables' catalogs and icons the publisher's bundles read
           # (publish.put_items, copy_icons), kept for the process.
           ("wow_forever_coach.items", "_shared"), ("wow_forever_coach.itemcard", "_shared"),
           ("wow_forever_coach.talents", "_shared"),
           ("wow_forever_coach.clienticons", "_files"))
LAST: dict = {}
_LOCK = threading.Lock()  # one report at a time


# ------------------------------------------------------------ the sizer

_ATOMIC = (str, bytes, bytearray, int, float, complex, bool, type(None))
_SHARED_TEST = getattr(sys, "_is_immortal", None), getattr(sys, "_is_interned", None)


def _shared(o) -> bool:
    """An object the interpreter shares by design (immortal, interned)."""
    immortal, interned = _SHARED_TEST
    if immortal is not None and immortal(o):
        return True
    return interned is not None and isinstance(o, str) and interned(o)


def _ours(o) -> bool:
    return (type(o).__module__ or "").startswith("wow_forever_coach")


def _picks(n: int, m: int, phase: float) -> list[int]:
    """`m` positions spread over `n`, shifted by `phase` (0-1) so that a
    one-pick container doesn't always read its first item."""
    step = n / m
    return [min(int((k + phase) * step), n - 1) for k in range(m)]


def _children(o, m: int, phase: float) -> tuple[list, int]:
    """(up to `m` of its children, how many it has), or ([], 0). Raises
    RuntimeError or IndexError when another thread changes it meanwhile."""
    if isinstance(o, dict):
        n = len(o)
        if n <= m:
            return [x for kv in o.items() for x in kv], n * 2
        want = set(_picks(n, m, phase))
        out = []
        for i, kv in enumerate(o.items()):
            if i in want:
                out.extend(kv)
        return out, n * 2
    if isinstance(o, (list, tuple)):
        n = len(o)
        if n <= m:
            return list(o), n
        return [o[i] for i in _picks(n, m, phase)], n
    if isinstance(o, (set, frozenset)):
        n = len(o)
        if n <= m:
            return list(o), n
        want = set(_picks(n, m, phase))
        return [x for i, x in enumerate(o) if i in want], n
    if _ours(o):
        out = []
        if hasattr(o, "__dict__"):
            out.append(o.__dict__)
        for cls in type(o).__mro__:
            for s in getattr(cls, "__slots__", ()):
                if s not in ("__dict__", "__weakref__") and hasattr(o, s):
                    out.append(getattr(o, s))
        return out, len(out)
    return [], 0


def deep_size(root, sample: int = SAMPLE) -> int:
    """Bytes `root` holds, estimated: its containers (dict, list, tuple, set)
    and instances of wow_forever_coach' classes are followed, each giving its
    children a share of `sample`; a container with more children than its
    share is read at evenly spread positions and scaled up. An object met
    twice (a string the event cache interned, a shared row) counts once,
    unscaled. A container another thread changes under the read is tried
    once more, then counted alone."""
    seen: dict[int, tuple[int, float]] = {}
    total = 0.0
    stack = [(root, 1.0, max(sample, 1))]
    # Each container's offset drawn apart from the walk: one tied to the
    # walk's order favoured the items that are containers (+15 % measured).
    rng = random.Random(0)
    while stack:
        o, w, b = stack.pop()
        i = id(o)
        if i in seen:
            size, was = seen[i]
            if was != 1.0:
                total -= size * (was - 1.0)
                seen[i] = (size, 1.0)
            continue
        if _shared(o):
            w = 1.0
        size = sys.getsizeof(o, 0)
        seen[i] = (size, w)
        total += size * w
        if isinstance(o, _ATOMIC):
            continue
        phase = rng.random()
        kids, n = [], 0
        for _ in range(2):
            try:
                kids, n = _children(o, b, phase)
                break
            except (RuntimeError, IndexError):
                kids, n = [], 0
        if not kids:
            continue
        scale = n / len(kids)
        each = max(b // len(kids), 1)
        stack.extend((k, w * scale, each) for k in kids)
    return int(total)


# ------------------------------------------------------------ the parts


def process() -> dict:
    """Resident, anonymous and file-backed bytes, threads (Linux); resident
    alone elsewhere (duckproc's reading)."""
    out: dict = {"resident": _rss() or None, "anonymous": None, "file": None, "threads": threading.active_count()}
    try:
        with open("/proc/self/status") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    names = {"VmRSS": "resident", "RssAnon": "anonymous", "RssFile": "file"}
    for line in lines:
        k, _, v = line.partition(":")
        if k in names:
            out[names[k]] = int(v.split()[0]) * 1024
        elif k == "Threads":
            out["threads"] = int(v.strip())
    return out


class _Mallinfo2(ctypes.Structure):
    _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks",
                                                "fsmblks", "uordblks", "fordblks", "keepcost")]


def allocator() -> dict:
    from wow_forever_coach.analysis.budget import _libc

    out: dict = {"python_blocks": sys.getallocatedblocks()}
    lib = _libc()
    fn = getattr(lib, "mallinfo2", None) if lib is not None else None
    if fn is not None:
        fn.restype, fn.argtypes = _Mallinfo2, []
        m = fn()
        out.update(heap=m.arena, in_use=m.uordblks, free=m.fordblks, mmapped=m.hblkhd, releasable=m.keepcost)
    return out


def _events() -> list[dict]:
    """Per event cache (one per person): characters, rows, bytes. The rows
    are sized through `rows`: `hours` holds the same row objects, so only
    its lists count there."""
    out = []
    for cache in list(eventcache._SHARED.values()):
        chars = rows = size = 0
        for e in list(cache._entries.values()):
            chars += 1
            rows += len(e.rows)
            size += deep_size(e.rows) + deep_size(e.index) + deep_size(e.counts) + deep_size(e.short)
            hours = e.hours
            size += sys.getsizeof(hours) + sum(sys.getsizeof(v) for v in list(hours.values()))
        out.append({"characters": chars, "rows": rows, "bytes": size})
    return out


def _answers(apps) -> list[dict]:
    out = []
    for app in apps:
        p = getattr(app, "prebuilt", None)
        if p is None:
            continue
        held = [x for x in (p.answers, getattr(p.build, "answers", None) if getattr(p, "build", None) else None)
                if x]
        out.append({"answers": len(p.answers or {}), "bytes": sum(deep_size(x) for x in held)})
    return out


def _analysis() -> dict:
    out: dict = {}
    if "wow_forever_coach.analysis.copies" in sys.modules:
        from wow_forever_coach.analysis import copies

        live = copies.live()
        out["copies"] = {"open": len(live), "bytes": sum(deep_size(cp.held()) for cp in live),
                         "duckdb": sum(cp.memory() for cp in live)}
    if "wow_forever_coach.analysis.drive" in sys.modules:
        from wow_forever_coach.analysis import drive

        out["workspaces"] = {"open": len(drive._WS)}
    return out


def _holders() -> dict:
    out = {}
    for mod, attr in HOLDERS:
        m = sys.modules.get(mod)
        x = getattr(m, attr, None) if m is not None else None
        if x is None:
            continue
        # A catalog object is one entry; a dict or list, its length.
        n = len(x) if hasattr(x, "__len__") else 1
        out[f"{mod.removeprefix('wow_forever_coach.')}.{attr}"] = {"entries": n, "bytes": deep_size(x)}
    return out


def _part(fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001 - one part that failed leaves the others
        return {"error": type(e).__name__}


def _spread(name: str, fn) -> dict:
    """A part whose keys join the caches block: a failure keeps its own name
    (a bare "error" there said nothing of which part, sam-dumont/wow-mcp#825)."""
    got = _part(fn)
    return {name: got} if "error" in got else got


def build(apps=()) -> dict:
    """The report: numbers and counts only."""
    t0 = time.monotonic()
    out = {"process": _part(process), "container": _part(budget.container), "allocator": _part(allocator),
           "caches": {"events": _part(_events), "answers": _part(_answers, list(apps)),
                      **_spread("analysis", _analysis), **_spread("holders", _holders)}}
    out["seconds"] = round(time.monotonic() - t0, 3)
    return out


def _mib(n) -> str:
    return f"{n / 2**20:.0f} MiB" if isinstance(n, int) else "?"


def after_build(apps) -> None:
    """ON_BUILD's hook: one report, logged and kept in LAST. `apps`: a
    callable listing the Apps whose answer sets count. Never raises."""
    try:
        with _LOCK:
            r = build(apps())
            LAST.clear()
            LAST.update(r)
        p, c = r["process"], r["container"]
        line = {"ts": round(time.time(), 3), "level": "info", "event": "memory", "component": "wow",
                "msg": f"memory: resident {_mib(p.get('resident'))}, anonymous {_mib(p.get('anonymous'))}, "
                       f"headroom {_mib(c.get('headroom'))}", **r}
        print(json.dumps(line, separators=(",", ":"), default=str), flush=True)
    except Exception as e:  # noqa: BLE001 - the report never fails the rebuild
        print(json.dumps({"ts": round(time.time(), 3), "level": "warning", "event": "memory", "component": "wow",
                          "msg": f"memory: no report: {type(e).__name__}"}, separators=(",", ":")), flush=True)
