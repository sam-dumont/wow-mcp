"""tools/loadtest: the accounts' names stay distinct and invented, and the
report's verdict reads the levels the way its docstring says."""

from __future__ import annotations

import json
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


def test_a_save_becomes_the_snapshot_the_trace_keys_on(shipper, tmp_path):
    """save_trace's disposable save: the shipper reads it as a wow-character
    event with the gold and the source_id the server trace looks for."""
    import save_trace

    wtf = tmp_path / "WTF"
    save_trace.save(wtf, "Gorbek-Bearhide", 12_344_321, 1_800_000_000)
    got = []
    out = shipper.Out(dry=True)
    out.emit = got.append
    shipper.extract_tree(wtf, {}, out)
    snap = [e for e in got if e["feed"] == "wow-character"]
    assert [(e["char"], e["money_copper"], e["source_id"]) for e in snap] == [
        ("Gorbek-Bearhide", 12_344_321, "character:Gorbek-Bearhide:1800000000")]
    assert save_trace.coins("1,234 gold, 43 silver, 21 copper".replace(",", "", 1)) == 12_344_321


def test_the_trace_splits_save_to_visible_into_stages():
    import save_trace

    t0 = 1000.0
    tr = {"save": t0, "launch": t0 + 0.01, "shipper_exit": t0 + 6.0, "expected": 5, "marker": "character:X:1",
          "shipper": [{"ev": "quiet", "t": t0 + 5.0, "start": t0 + 0.1}, {"ev": "extract", "t": t0 + 5.3},
                      {"ev": "post", "start": t0 + 5.4, "t": t0 + 5.5}],
          "server": [{"ev": "append", "start": t0 + 5.42, "t": t0 + 5.45, "tenant": 7, "sids": ["character:X:1"]},
                     {"ev": "build", "start": t0 + 1.0, "t": t0 + 6.0, "tenant": 7},  # began before: not ours
                     {"ev": "soon", "start": t0 + 5.46, "t": t0 + 5.46},
                     {"ev": "build_start", "t": t0 + 8.5, "tenant": 7},
                     {"ev": "build", "start": t0 + 8.5, "t": t0 + 12.0, "tenant": 7, "why": "new data"}],
          "clients": {"mcp_warm": [{"end": t0 + 11.0, "value": 4}, {"end": t0 + 12.2, "value": 5}]}}
    s = save_trace.stages(tr)
    assert (s["quiet_end"], s["ack"], s["durable"], s["build_start"], s["build_end"], s["visible_mcp_warm"]) == (
        5.0, 5.5, 5.45, 8.5, 12.0, 12.2)
    seg = save_trace.segments(s, "mcp_warm")
    assert seg["quiet wait"] == 4.99 and seg["ack to build start"] == 3.0 and seg["build start to visible"] == 3.7
    assert seg["unaccounted"] == 0.0
    early = save_trace.segments({**s, "visible_mcp_warm": 7.0}, "mcp_warm")  # worked out live, before the build
    assert early["ack to visible (live read)"] == 1.5 and "ack to build start" not in early
    assert early["unaccounted"] == 0.0
    assert save_trace.pct([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    trial = {"scenario": "idle", "stages": s, "other_account": []}
    assert "| idle | mcp_warm | 1/1 | 12.20 s |" in save_trace.summarize([trial])


def test_the_perf_summary_pairs_refs_and_checks_the_hashes(tmp_path):
    import perf_summary

    for label, wall, sha in (("base-1", 2.0, "a" * 64), ("head-1", 1.0, "a" * 64), ("head-2", 1.5, "b" * 64)):
        d = tmp_path / label
        d.mkdir()
        (d / "run.json").write_text(json.dumps({"label": label, "ref": label.split("-")[0], "status": 0,
                                                "wall_s": 9.0, "cgroup_cpu_s": 8.0, "cgroup_peak": 2**30}))
        (d / "stdout.log").write_text(json.dumps({"call": "dashboard build", "wall_s": wall, "parent_cpu_s": wall,
                                                  "sha256": sha}) + f"\n1 new data: {wall}s, 82 results, sha256 {sha}\n")
    text = perf_summary.render(tmp_path)
    assert "| dashboard build | 2.000 s | 1.250 s (1.000–1.500) | 2.000 s | 1.250 s (1.000–1.500) | no: 2 hashes |" in text
    assert "| 1 new data | 2.000 s | 1.250 s (1.000–1.500) | n/a | n/a | no: 2 hashes |" in text
    assert "| base-1 |  | 0 | 9.0 s | 8.0 s | 1024 MiB | 0 |" in text
