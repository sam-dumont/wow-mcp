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


def _acct(i=1):
    import drive

    net, drive.Net = drive.Net, lambda maps, timeout: None  # no HTTP: judge reads answers only
    try:
        a = drive.Account(i, "http://127.0.0.1:1/mcp", "http://127.0.0.1:2", {}, 5)
    finally:
        drive.Net = net
    a.char = sorted(accounts.first_names(i))[0] + "-Gearholt"
    a.as_of = "2026-11-06T20:00:00Z"
    return a


def _res(payload):
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload}


def test_judge_fails_what_a_successful_transport_hides():
    """#825: a payload error, a refusal, a part that failed, another
    account's character and an isError answer all fail the call."""
    import drive

    a = _acct()
    ok = {"char": a.char, "level": 30, "as_of": a.as_of}
    assert drive.judge(a, "character_summary", {}, "ok", _res(ok), 0) == ("ok", "")
    assert drive.judge(a, "character_summary", {}, "tool_error", None, 0)[0] == "tool_error"
    assert drive.judge(a, "play_sql", {}, "ok", _res({"error": "worker admission: 183 MiB available"}), 0)[0] == \
        "payload_error"
    assert drive.judge(a, "analysis_brief", {}, "ok", _res({"refused": "second_driver"}), 0)[0] == "refused"
    got = drive.judge(a, "analysis_brief", {}, "ok", _res({"lanes": [{"id": "route", "error": "DuckDB limit"}]}), 0)
    assert got == ("partial", ".lanes[0].error")
    other = sorted(accounts.first_names(2))[0] + "-Gearholt"
    assert drive.judge(a, "gear", {}, "ok", _res({"char": other}), 0)[0] == "wrong"
    assert drive.judge(a, "character_summary", {}, "ok", _res({"char": a.char, "as_of": a.as_of}), 0)[0] == "wrong"
    assert drive.judge(a, "query_metric", {"key": "k"}, "ok", _res({"char": a.char, "rows": 1, "result": "x"}),
                       0) == ("ok", "no as_of")
    assert report.failed({"outcome": "tool_error"}) and not report.failed({"outcome": "ok"})


def test_fresh_sql_and_metrics_must_agree_on_the_same_data():
    import random

    import drive

    a, rng = _acct(), random.Random(3)
    one, two = drive.args_for("play_sql", rng, a.char), drive.args_for("play_sql", rng, a.char)
    assert one["query"] != two["query"] and "key" not in drive.sent(one) and drive.sent(one)["char"] == a.char
    two = {**one, "probe": one["probe"] + 1, "query": one["query"].replace(str(one["probe"]), str(one["probe"] + 1))}
    row = "n|d|top|probe\n12|3|20|{}"
    first = {"rows": 1, "result": row.format(one["probe"]), "as_of": a.as_of}
    assert drive.judge(a, "play_sql", one, "ok", _res(first), 0) == ("ok", "")
    assert drive.judge(a, "play_sql", two, "ok", _res({**first, "result": row.format(two["probe"])}), 0)[0] == "ok"
    moved = {**first, "result": "n|d|top|probe\n11|3|20|" + str(two["probe"])}
    assert drive.judge(a, "play_sql", two, "ok", _res(moved), 0)[0] == "wrong"
    assert drive.judge(a, "play_sql", two, "ok", _res(first), 0)[0] == "wrong"  # not this query's probe
    qm = drive.args_for("query_metric", rng, a.char)
    assert qm["metrics"] and qm["where"][0]["dimension"] == "level" and qm["limit"] > 100


def test_an_upload_must_show_within_the_freshness_budget():
    import drive

    a = _acct()
    rec = {"start": 100.0, "ack_s": 1.0, "newest": "2026-11-06T21:00:00Z"}
    a.pending = (101.0, a.as_of, [rec])
    old = {"char": a.char, "level": 30, "as_of": a.as_of}
    assert drive.judge(a, "character_summary", {}, "ok", _res(old), 150.0)[0] == "ok"  # within budget
    assert drive.judge(a, "character_summary", {}, "ok", _res(old), 101.0 + drive.FRESH_S + 1)[0] == "stale"
    new = {**old, "as_of": "2026-11-06T21:00:00Z"}
    assert drive.judge(a, "character_summary", {}, "ok", _res(new), 400.0)[0] == "ok"
    assert a.pending is None and a.as_of == new["as_of"] and "visible_s" in rec


def test_judge_level_holds_the_budgets_and_the_headroom():
    g = report.GIB
    run = {"label": "browse:4", "workload": "browse", "concurrency": 4, "accounts": [1, 2, 3, 4], "start": 0,
           "end": 10, "calls": [{"tool": "gear", "account": 1, "seconds": 0.5, "outcome": "ok", "detail": ""}] * 20,
           "large": [1]}
    samples = [{"t": t, "pid": 1, "cpu_seconds": t * 0.5, "working_set": 3 * g, "memory_max": 7 * g,
                "cgroup_peak": 3 * g, "cpu_throttled_usec": t * 1000, "oom_kills": 0, "io_read_bytes": 0}
               for t in range(11)]
    lv = report.level_stats(run, samples)
    assert report.limit_of(samples, 1) == 7 * g and lv["by_history"]["large"]["n"] == 20
    assert report.judge_level(lv, "browse", 7 * g) == {"pass": True, "why": []}
    assert lv["throttled_s"] == 0.01 and not lv["missing"]
    slow = report.level_stats({**run, "calls": run["calls"] + [{**run["calls"][0], "seconds": 40.0}]}, samples)
    assert not report.judge_level(slow, "browse", 7 * g)["pass"]
    plan = report.level_stats({**run, "calls": run["calls"] + [{**run["calls"][0], "tool": "plan_session",
                                                                "seconds": 12.0}]}, samples)
    assert report.judge_level(plan, "browse", 7 * g)["pass"]  # plan_session is judged on its own budget
    full = [{**s, "working_set": 6.5 * g} for s in samples]
    assert "of 7.00 GiB" in report.judge_level(report.level_stats(run, full), "browse", 7 * g)["why"][0]
    blind = report.level_stats(run, [])
    assert blind["missing"] == ["no sampler readings"]
    assert "| browse:4 | 4 |" in report.render({"accounts": 4, "levels": [4], "duration": 10, "mix": {"gear": 1},
                                                 "limit_bytes": 7 * g, "sampler": True,
                                                 "sweep": {"browse": {"passed": [4], "failed": None}}}, [run], samples)


def test_a_long_history_puts_older_copies_first():
    short = accounts.account_lines(9, alts=0, end_day="2026-11-06")
    long = accounts.account_lines(9, alts=0, end_day="2026-11-06", histories=3)
    assert long[-len(short):] == short  # the held-back tail is the same with or without the copies
    extra = [json.loads(x) for x in long[:-len(short)]]
    assert extra and {e["feed"] for e in extra} <= set(accounts.HISTORY_FEEDS)
    assert len({e["source_id"] for e in extra}) == len(extra) and extra[0]["_time"] < json.loads(short[0])["_time"]
