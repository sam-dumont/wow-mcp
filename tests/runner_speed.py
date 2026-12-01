"""How slow this machine is right now, for the wall-clock limits of the page's
time budget (tests/test_page_budget.py, tests/test_page_speed_browser.py).

Those limits were set from CI's runner on a normal day. A shared runner is
sometimes much slower: on 1 Dec 2026 a `pytest (1)` part took 694 s where it
usually takes about 490 (1.4x), and four limits went red with nothing changed
(the cold walk 68.2, 69.8 and 76.8 s against 60, next_moves 9.4 s against 8).
Here a fixed workload of the same kind as the product's (pure Python, JSON,
SQLite) is timed once per process, before the limits are read, and every
limit is scaled by measured / REFERENCE_S, never below 1 (a quiet or faster
machine keeps today's limits exactly) and at most MAX_FACTOR (a runner more
than 3x slow fails loudly instead of passing anything)."""

from __future__ import annotations

import functools
import json
import sqlite3
import statistics
import time

# The workload's median on CI's runner on a normal day: 0.177 s in `pytest (1)`
# of run 46657659681 (1 Dec 2026, ubuntu-latest, 4 cores, the part in its
# usual 417 s). The dev Mac: 0.058 s at a load of 7, 0.18 s at 15, 0.31 to
# 0.39 s at 20 (other agents' suites): the workload follows the load.
REFERENCE_S = 0.18
MAX_FACTOR = 3.0


def workload() -> None:
    """Deterministic: 30,000 rows built as dicts, through JSON, into SQLite,
    grouped and sorted back."""
    rows = [{"id": i, "char": f"c{i % 7}", "zone": f"z{i % 53}", "xp": (i * 7919) % 1000, "t": i * 1.5}
            for i in range(30_000)]
    rows = json.loads(json.dumps(rows))
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE e (id INTEGER, char TEXT, zone TEXT, xp INTEGER, t REAL)")
    con.executemany("INSERT INTO e VALUES (:id, :char, :zone, :xp, :t)", rows)
    got = con.execute("SELECT char, zone, SUM(xp), COUNT(*), MAX(t) FROM e GROUP BY char, zone ORDER BY 3 DESC").fetchall()
    con.close()
    sorted(rows, key=lambda r: (r["zone"], -r["xp"]))
    assert len(got) == 7 * 53


@functools.cache
def measured() -> float:
    """The workload's median time over 3 runs here, in seconds (once per process)."""
    times = []
    for _ in range(3):
        t = time.perf_counter()
        workload()
        times.append(time.perf_counter() - t)
    return statistics.median(times)


def factor() -> float:
    return min(max(1.0, measured() / REFERENCE_S), MAX_FACTOR)


def limit(base: float) -> float:
    """`base` as this machine's limit now."""
    return base * factor()


def said(what: str, value: float, base: float, unit: str = "s") -> str:
    """An assertion's message: the value, the base limit, the factor and the
    limit it was held to."""
    return (f"{what}: {value:.2f} {unit} (limit {limit(base):.2f} {unit} = {base:g} {unit} x {factor():.2f}, "
            f"this machine's reference workload {measured():.3f} s against {REFERENCE_S} s)")
