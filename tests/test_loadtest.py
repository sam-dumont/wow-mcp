"""tools/loadtest: the accounts' names stay distinct and invented, and the
report's verdict reads the levels the way its docstring says."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "loadtest"))

import accounts  # noqa: E402
import report  # noqa: E402

ROSTER = ("Nibbet-Gearholt", "Brakka-Ironvale", "Hesta-Bellforge", "Mossbranch-Fernshade", "Flintwick-Bearhide",
          "Flintstep-Thunderhoof", "Duskwick-Cinderbell", "Valeleaf-Quickwing", "Sleetpin-Rimefang")


def test_names_are_distinct_across_every_account():
    seen = [n for i in range(1, accounts.MAX_ACCOUNTS + 1) for n in accounts.names(i, ROSTER).values()]
    assert len(seen) == len(set(seen)) == accounts.MAX_ACCOUNTS * 9
    assert not set(seen) & set(ROSTER)
    assert accounts.friends(2) == {"loadtest-0001": "lt0001", "loadtest-0002": "lt0002"}


def level(conc, per_second, mem, cpu=0.5, failed=0, restarts=0):
    return {"label": str(conc), "concurrency": conc, "per_second": per_second, "mem_peak": mem, "cpu_avg": cpu,
            "failed": failed, "restarts": restarts, "p50": 1.0, "outcomes": {}}


def test_verdict_memory_and_gil():
    g = report.GIB
    v = report.verdict([level(5, 1.0, 3 * g), level(10, 1.5, 5 * g), level(15, 1.6, 6.9 * g, restarts=1)], 7 * g)
    assert v["safe"] == 10 and v["bottleneck"] == "memory"
    v = report.verdict([level(5, 1.0, 2 * g, cpu=0.95), level(10, 1.1, 2.5 * g, cpu=1.0)], 7 * g)
    assert v["safe"] == 10 and v["bottleneck"] == "GIL/CPU"
    assert round(v["mem_at_target"] / g, 2) == 3.0
    v = report.verdict([level(5, 1.0, 2 * g, cpu=0.3), level(10, 1.05, 2 * g, cpu=0.35)], 7 * g)
    assert v["bottleneck"] == "the store or a lock"
    busy = {**level(10, 1.0, 2 * g, failed=3), "outcomes": {"building": 3, "ok": 20}}
    v = report.verdict([level(5, 1.0, 2 * g), busy], 7 * g)
    assert v["safe"] == 5 and v["bottleneck"] == "rebuilds"
