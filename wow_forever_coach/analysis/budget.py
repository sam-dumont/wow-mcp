"""How the `ui` process shares its memory: one number, the container's
limit, split between the process, the characters' analytical copies
(wow_forever_coach.analysis.copies) and the play analysis' query processes
(wow_forever_coach.analysis.drive, duckproc).

The limit is the cgroup's (`/sys/fs/cgroup/memory.max`, cgroup v1's
`memory.limit_in_bytes`): the compose kit's `UI_MEM_LIMIT`, a Kubernetes
pod's limit. Without one (a laptop, `wow-forever-coach ui` outside a container)
the defaults are the ones the code had before it read a limit, 6
workspaces and 512 MiB a query, with the split's most copies (8).

The split, for a limit L (docs/install.md, "Memory"):

- PROCESS: a planning figure, measured once in the image on the demo
  (25,655 events, three characters, two copies open): `ui` at 550-600 MiB
  once every page and tool ran, the copies' data about 20 MiB each of that.
  It is not what the process uses on real data: three people's histories
  took `ui` to 4.1-4.5 GiB at idle under a 5 GiB limit (0.15.5,
  2026-12-05). Under 1 GiB the split can't fit a query process beside it:
  1 GiB is the floor.
- The copies: one DuckDB copy per character the page or the MCP asked for,
  each under `memory_limit` = COPY_SHARE of what's left, at most
  COPY_LIMIT_MAX. A copy holds the prep's tables (about 20 MiB on the demo:
  `duckdb_memory()`), and building one takes a transient few times that,
  which `copies` serialises (one build at a time) and gives back
  (malloc_trim) before the next.
- The workspaces: what's left, one query process each (DuckDB's interpreter
  and the copy, about 120 MiB, plus QUERY_MEMORY a query may add, a quarter
  of what's left, at least 128 and at most 512 MiB; measured 190-210 MiB
  each after the 11 tools). 1 GiB: 2 copies, 1 workspace; 2 GiB: 5 copies,
  2 workspaces.

The split's counts are upper bounds, read once at the start. What is let in
follows the container's live headroom (`headroom`: the limit less the
cgroup's working set), read when memory is committed: a new copy
(copies.of) or workspace (drive.workspace) first closes the least recently
used ones, as past their cap, until what it may take (`copy_cost`,
`workspace_cost`) fits; a query process (duckproc.Worker) that doesn't fit
isn't started, and the query is refused as when one fails to start.
Without a limit nothing changes.

Everything here is a default: ANALYSIS_WORKSPACES_MAX still sets the cap
of workspaces, ANALYSIS_COPIES_MAX the cap of copies.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
from pathlib import Path

MiB = 1 << 20
PROCESS = 448 * MiB
COPY_SHARE = 0.25
COPY_LIMIT_MIN = 128 * MiB
COPY_LIMIT_MAX = 256 * MiB
# What one open copy costs past its DuckDB data: the semantic layer's
# compiled models and the read-only runner (measured: under 10 MiB).
COPY_OVERHEAD = 16 * MiB
COPIES_MIN, COPIES_MAX = 2, 8
WORKSPACE_BASE = 120 * MiB  # a query process before its query: the interpreter, DuckDB and the copy
QUERY_MIN, QUERY_MAX = 128 * MiB, 512 * MiB
# Without a limit: what the code did before it read one, except the copies:
# the split's own most (any limit from 4 GiB up). Four made five people's
# characters take turns closing each other's copy: a third of plan_session's
# calls at five callers built one again, its slowest 4.7 to 9.6 s (sam-dumont/wow-mcp#823).
UNLIMITED = {"copies": COPIES_MAX, "copy_limit": COPY_LIMIT_MAX, "threads": 2, "workspaces": 6, "query": QUERY_MAX}

def own_cgroup(proc: str = "/proc/self/cgroup", fs: str = "/sys/fs/cgroup") -> str:
    """This process' cgroup v2 folder: the root in a container (its
    namespace shows "/"), the service's or the slice's outside one (a
    systemd MemoryMax, a cgroup a benchmark moves the server into: the CI
    perf job's 2 GiB went unseen and every run took the unlimited split)."""
    try:
        for line in Path(proc).read_text().splitlines():
            hier, _, path = line.partition("::")
            if hier == "0" and path.startswith("/") and path != "/" and (Path(fs + path) / "memory.max").exists():
                return fs + path
    except OSError:
        pass
    return fs


CGROUP = own_cgroup()
CGROUP_FILES = (f"{CGROUP}/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")


def cgroup_limit(files=CGROUP_FILES) -> int | None:
    """The container's memory limit in bytes, None when there is none
    ("max", cgroup v1's huge sentinel, no cgroup file)."""
    for f in files:
        try:
            raw = Path(f).read_text().strip()
        except OSError:
            continue
        if not raw.isdigit():
            return None  # "max": no limit
        n = int(raw)
        return n if n < 1 << 60 else None
    return None


def split(limit: int | None) -> dict:
    """The budget for a memory limit in bytes (None: none): how many
    copies, each copy's DuckDB memory_limit and threads, how many
    workspaces and how much one query may add."""
    if limit is None:
        return dict(UNLIMITED, limit=None)
    rest = max(limit - PROCESS, 0)
    copy_limit = int(min(max(rest * COPY_SHARE, COPY_LIMIT_MIN), COPY_LIMIT_MAX))
    copies_room = rest * COPY_SHARE
    # A copy's data stays far under its memory_limit on a real history (20
    # MiB on the demo): count it at a quarter of the limit, plus overhead.
    copies = int(min(max(copies_room // (copy_limit // 4 + COPY_OVERHEAD), COPIES_MIN), COPIES_MAX))
    left = rest - copies_room
    query = int(min(max(left / 4, QUERY_MIN), QUERY_MAX))
    workspaces = max(1, int(left // (WORKSPACE_BASE + query)))
    return {"limit": limit, "copies": copies, "copy_limit": copy_limit, "threads": 1 if limit < 2048 * MiB else 2,
            "workspaces": workspaces, "query": query}


@functools.cache
def current() -> dict:
    """This process' budget, from its container's limit (read once)."""
    return split(cgroup_limit())


# (limit, usage, stat file, the stat's inactive file line) for cgroup v2,
# then v1: the working set is usage less inactive file pages, as the
# kubelet counts it for an eviction or the OOM killer's view.
CGROUP_USAGE = (("memory.max", "memory.current", "memory.stat", "inactive_file"),
                ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes", "memory/memory.stat",
                 "total_inactive_file"))


def _stat(path: Path, key: str) -> int:
    try:
        for line in path.read_text().splitlines():
            k, _, v = line.partition(" ")
            if k == key:
                return int(v)
    except (OSError, ValueError):
        pass
    return 0


def container(root: str = CGROUP) -> dict:
    """{limit, working_set, headroom} of this container now, in bytes, each
    None when unknown (no cgroup file, no limit). Read each time: a few
    small files."""
    base = Path(root)
    for limit_f, usage_f, stat_f, key in CGROUP_USAGE:
        if not (base / limit_f).exists():
            continue
        limit = cgroup_limit([str(base / limit_f)])
        try:
            used = int((base / usage_f).read_text().strip())
        except (OSError, ValueError):
            return {"limit": limit, "working_set": None, "headroom": None}
        ws = max(used - _stat(base / stat_f, key), 0)
        return {"limit": limit, "working_set": ws, "headroom": None if limit is None else max(limit - ws, 0)}
    return {"limit": None, "working_set": None, "headroom": None}


def headroom(root: str = CGROUP) -> int | None:
    """Bytes left under the container's limit now (limit less working set);
    None without a limit."""
    return container(root)["headroom"]


def copy_cost(b: dict | None = None) -> int:
    """What one more copy may take, as `split` counts it."""
    b = current() if b is None else b
    return b["copy_limit"] // 4 + COPY_OVERHEAD


def workspace_cost(query: int | None = None) -> int:
    """What one more query process may take, as `split` counts it."""
    return WORKSPACE_BASE + (current()["query"] if query is None else query)


def short(need: int) -> int:
    """Bytes `need` lacks under the limit now: 0 when it fits or there is no limit."""
    room = headroom()
    return 0 if room is None else max(need - room, 0)


def to_close(need: int) -> int:
    """How many things that each take `need` must close for one more to fit now."""
    lack = short(need)
    return -(-lack // need) if lack and need > 0 else 0


def duckdb_size(n: int) -> str:
    """Bytes as DuckDB's memory_limit setting reads them."""
    return f"{max(n // MiB, 1)}MB"


@functools.cache
def _libc():
    name = ctypes.util.find_library("c")
    if not name:
        return None
    try:
        lib = ctypes.CDLL(name)
        return lib if hasattr(lib, "malloc_trim") else None
    except OSError:
        return None


def trim() -> None:
    """Give the heap's free pages back to the system (glibc's malloc_trim):
    a copy's build parses its rows as JSON and leaves megabytes free in the
    heap, which glibc otherwise keeps for the process. A no-op elsewhere."""
    lib = _libc()
    if lib is not None:
        lib.malloc_trim(0)


M_ARENA_MAX = -8  # glibc's mallopt parameter (malloc.h)


def cap_arenas(n: int = 2) -> bool:
    """At most `n` malloc arenas in this process (glibc's mallopt, what
    MALLOC_ARENA_MAX does), before its threads start. glibc gives each thread
    that meets a locked arena a new one, up to 8 per core of the host (not
    of the container's CPU limit), and each keeps what was freed in it: on
    `ui`, MALLOC_ARENA_MAX=2 took idle memory from 3.9 to 2.9 GiB (sam-dumont/wow-mcp#538).
    MALLOC_ARENA_MAX in the environment wins. True when set; a no-op
    elsewhere (macOS)."""
    import os

    if str(os.environ.get("MALLOC_ARENA_MAX") or "").strip():
        return False
    lib = _libc()
    if lib is None or not hasattr(lib, "mallopt"):
        return False
    return bool(lib.mallopt(M_ARENA_MAX, n))
