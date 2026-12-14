"""Metrics.every reads a long history in one query (#825): it read 500 rows a
page, each page the whole grouped query again, 70 pages of the same fights
twice per rebuild on the 703,150-event history."""

from __future__ import annotations

from tests.test_fight_detail import CHAR, rec
from wowstats.analysis import copies, semantic
from wowstats.mcp import tools as T

N = 1_234  # past MAX_LIMIT twice


def test_every_reads_each_row_once_in_one_query(monkeypatch):
    cp = copies.build([rec(i * 60, "kill", i, level=30) for i in range(N)], CHAR)
    try:
        calls = []
        real = semantic.run
        monkeypatch.setattr(semantic, "run", lambda *a, **k: calls.append(a[2]) or real(*a, **k))
        m = T.Metrics(cp.layer, cp.ro, cp)
        got = m.every("record_t", metrics=["kill_records"], group_by=["record_t"],
                      where=[{"dimension": "kind", "op": "=", "value": "kill"}])
        assert len(calls) == 1
        assert len(got) == N and all(r["kill_records"] == 1 for r in got)
        ts = [r["record_t"] for r in got]
        assert ts == sorted(set(ts))
        # Past the bound it goes on from the last key, every row still once.
        calls.clear()
        monkeypatch.setattr(T, "EVERY_ROWS", 500)
        assert m.every("record_t", metrics=["kill_records"], group_by=["record_t"],
                       where=[{"dimension": "kind", "op": "=", "value": "kill"}]) == got
        assert len(calls) == 3
    finally:
        cp.close()
