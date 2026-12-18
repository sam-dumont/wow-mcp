"""The load test's numbers and its short report (drive.py writes both;
`uv run python tools/loadtest/report.py results.json` renders it again).

A level passes (judge_level, sam-dumont/wow-mcp#825) when no call failed (anything but "ok":
drive.judge says why, a refusal of the valid workload included), every
budget of its workload held (BUDGETS, set before the staging run), the
working set kept HEADROOM of the limit free, and the server neither
restarted nor had an OOM kill. The older verdict below (one workload, the
first bottleneck) still reads the levels the same way for failures.

In verdict, the safe concurrency is the highest level that held with every
level below it holding too. The bottleneck is read from the first level
that didn't hold, else the last one:
- memory: a restart (an OOM kill restarts the container) or a peak at 90%
  of the limit or more;
- rebuilds: most failed calls waited on a rebuild of the person's prepared
  answers ("building"); other failures: failed calls;
- otherwise, when throughput stopped growing with concurrency (under 1.2x
  for 2x the callers): CPU near one core is the GIL (one Python process),
  well above one core is CPU, and an idle CPU means calls wait on something
  else: the store or a lock.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

GIB = 2**30
TARGET = 15  # the owner's working figure: MCP queries at once


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(p / 100 * len(s) + 0.5) - 1))]


# Per workload, set before the staging run of sam-dumont/wow-mcp#825 and not moved after it.
# Seconds per call, over every call of the level (a cold analytics call
# included), and for uploads the acknowledgement and how long until the
# upload shows in the person's character_summary. Why these numbers:
# - browse reads prepared answers: the 5-caller laptop replay had p95
#   1.8-2.5 s, and an assistant waits on each call in a conversation;
# - analytics builds a character's workspace on its first call: 42-69 s on
#   the 703,150-event history at 2 CPUs (README), so a cold call may take
#   90 s, under the 120 s many MCP clients wait before they give up;
# - uploads: readers keep browse's p95 within 2.5x while rebuilds run, and
#   no call reaches the server's own 55 s wait on a rebuild; the ingest
#   acknowledges within INGEST_WAIT_S (10 s); an upload shows within 180 s
#   (the save trace's concurrent publish was 59 s at most on 5 accounts).
# - plan_session computes and stores a new plan (it rebuilds the person's
#   answers): 10-17 s at one account in the hosted-runner smoke, so it has
#   its own class (PLAN_TOOLS) inside browse and uploads, judged on its own.
BUDGETS = {
    "browse": {"p95": 2.0, "p99": 5.0, "max": 30.0},
    "plan": {"p95": 20.0, "max": 45.0},
    "analytics": {"p95": 30.0, "max": 90.0},
    "uploads": {"p95": 5.0, "p99": 15.0, "max": 55.0, "ack_p95": 10.0, "fresh_max": 180.0},
    # The capacity plan's pass criteria for 50 accounts, 10 online (2026-12-14): every upload shows
    # within 180 s, plan_session's p95 stays under 20 s, the server uses under 1.6 of its 2 cores on
    # average over the session. No call fails, as everywhere.
    "sessions": {"plan_p95": 20.0, "fresh_max": 180.0, "cpu_avg": 1.6},
}
# The working set's peak leaves this share of the container's limit free
# (1.05 GiB of production's 7 GiB): one more cold workspace on the long
# history (~1.2 GiB parent RSS, README) must not be an OOM kill.
HEADROOM = 0.15
PLAN_TOOLS = ("plan_session",)


def failed(c: dict) -> bool:
    return c["outcome"] != "ok"


def window(samples: list[dict], start: float, end: float) -> list[dict]:
    return [s for s in samples if start <= s.get("t", 0) <= end]


def mem_of(s: dict) -> int:
    """What counts against the limit: the cgroup's working set when the
    sampler could read it, else the process' resident set."""
    return s.get("working_set") or s.get("rss") or 0


def health_stats(probes: list[dict] | None) -> dict:
    """drive.Health's probes in a level: /healthz latency, and the probes that failed (1 s timeout)."""
    if not probes:
        return {}
    ok = [p["s"] for p in probes if p.get("s") is not None]
    return {"healthz_n": len(probes), "healthz_failed": len(probes) - len(ok),
            "healthz_p50": pct(ok, 50) if ok else None, "healthz_p95": pct(ok, 95) if ok else None,
            "healthz_max": max(ok) if ok else None,
            "livez_p50": pct(live, 50) if (live := [p["live_s"] for p in probes if p.get("live_s") is not None])
            else None, "livez_p95": pct(live, 95) if live else None}


def level_stats(run: dict, samples: list[dict]) -> dict:
    calls = run["calls"]
    secs = [c["seconds"] for c in calls]
    span = max(1e-9, run["end"] - run["start"])
    ws = window(samples, run["start"], run["end"])
    good = [s for s in ws if "error" not in s]
    pids = {s.get("pid") for s in good}
    cores = []
    for a, b in zip(good, good[1:], strict=False):
        if a.get("pid") == b.get("pid") and b["t"] > a["t"] and b.get("cpu_seconds") is not None:
            cores.append((b["cpu_seconds"] - a["cpu_seconds"]) / (b["t"] - a["t"]))
    # Peak CPU over ~5 s windows: one-second readings are noisy.
    peak5 = max((sum(cores[i:i + 5]) / len(cores[i:i + 5]) for i in range(len(cores))), default=None)
    # An OOM kill restarts the container: the ui comes back with another pid.
    # Only a new pid is a restart. Sampler errors alone are missing telemetry: the staging run of sam-dumont/wow-mcp#825
    # had
    # 5 failed readings and no restart (the container's restartCount stayed 0).
    restarts = max(0, len(pids) - 1)
    tools = {}
    for c in calls:  # sessions' freshness probes apart from the person's own calls
        tools.setdefault(c["tool"] + (" (probe)" if c.get("probe") else ""), []).append(c)
    first, last = (good[0], good[-1]) if good else ({}, {})

    def grew(k):
        return (last[k] - first[k]) if k in first and k in last and first.get("pid") == last.get("pid") else None

    thr = grew("cpu_throttled_usec")
    ok = [c for c in calls if not failed(c)]
    ups = run.get("uploads") or []
    acks = [u["ack_s"] for u in ups if u.get("status") == 200]
    vis = [u["visible_s"] for u in ups if "visible_s" in u]
    expected = max(1, int(span))  # one reading a second
    gaps = [b["t"] - a["t"] for a, b in zip(ws, ws[1:], strict=False)]
    missing = []
    if not ws:
        missing.append("no sampler readings")
    elif (errs := sum("error" in x for x in ws)):
        missing.append(f"{errs} sampler errors")
    else:
        if len(good) < 0.8 * expected:
            missing.append(f"{len(good)} sampler readings for {span:.0f} s")
        if gaps and max(gaps) > 5:
            missing.append(f"sampler gap {max(gaps):.0f} s")
        for k in ("working_set", "cgroup_peak", "cpu_throttled_usec", "oom_kills", "io_read_bytes"):
            if good and not any(k in x for x in good):
                missing.append(f"no {k}")
    no_as_of = sum(1 for c in calls if c.get("detail") == "no as_of")
    if no_as_of:
        missing.append(f"{no_as_of} answers without as_of")
    large = set(run.get("large") or ())
    by_hist = {}
    for name, sel in (("large", [c for c in calls if c["account"] in large]),
                      ("typical", [c for c in calls if c["account"] not in large])):
        if sel:
            xs = [c["seconds"] for c in sel]
            by_hist[name] = {"n": len(sel), "p95": pct(xs, 95), "max": max(xs), "failed": sum(map(failed, sel))}
    cold = [c["seconds"] for c in calls if c.get("cold")]
    classes = {}
    for name, sel in (("plan", [c["seconds"] for c in calls if c["tool"] in PLAN_TOOLS]),
                      ("read", [c["seconds"] for c in calls if c["tool"] not in PLAN_TOOLS])):
        if sel:
            classes[name] = {"n": len(sel), "p95": pct(sel, 95), "p99": pct(sel, 99), "max": max(sel)}
    return {
        "classes": classes,
        "workload": run.get("workload"), "accounts": len(run.get("accounts") or ()), "think": run.get("think", 0),
        "inflight_max": run.get("inflight_max"), "inflight_avg": run.get("inflight_avg"),
        "correct_per_second": len(ok) / span, "p99": pct(secs, 99),
        "cold": {"n": len(cold), "p95": pct(cold, 95), "max": max(cold, default=0.0)} if cold else None,
        "by_history": by_hist, "throttled_s": thr / 1e6 if thr is not None else None,
        "throttled_periods": grew("cpu_nr_throttled"), "oom_kills": grew("oom_kills"),
        "io_read": grew("io_read_bytes"), "io_write": grew("io_write_bytes"),
        "limit": next((x["memory_max"] for x in good if x.get("memory_max")), None),
        "uploads": len(ups), "uploads_failed": sum(1 for u in ups if u.get("status") != 200),
        "ack_p95": pct(acks, 95) if acks else None, "fresh_p50": pct(vis, 50) if vis else None,
        "fresh_p95": pct(vis, 95) if vis else None, "fresh_max": max(vis) if vis else None,
        **health_stats(run.get("healthz")),
        "not_visible": sum(1 for u in ups if u.get("status") == 200 and "visible_s" not in u),
        "drain_s": run.get("drain_s"), "drained": "drain_s" not in run or run.get("drain_s") is not None,
        "missing": missing, "details": sorted({f"{c['outcome']}: {c['detail']}" for c in calls
                                               if failed(c) and c.get("detail")})[:8],
        "label": run["label"], "concurrency": run["concurrency"], "calls": len(calls),
        "per_second": len(calls) / span, "failed": sum(1 for c in calls if failed(c)),
        "tool_errors": sum(1 for c in calls if c["outcome"] == "tool_error"),
        "p50": pct(secs, 50), "p95": pct(secs, 95), "max": max(secs, default=0.0),
        "mem_peak": max((mem_of(s) for s in good), default=None),
        "rss_peak": max((s.get("rss") or 0 for s in good), default=None),
        "cgroup_peak": max((s.get("cgroup_peak") or 0 for s in good), default=None) or None,
        "cpu_avg": sum(cores) / len(cores) if cores else None, "cpu_peak": peak5, "restarts": restarts,
        "outcomes": {o: sum(1 for c in calls if c["outcome"] == o) for o in sorted({c["outcome"] for c in calls})},
        "tools": {t: {"n": len(cs), "p50": pct([c["seconds"] for c in cs], 50),
                      "p95": pct([c["seconds"] for c in cs], 95), "max": max(c["seconds"] for c in cs),
                      "failed": sum(1 for c in cs if failed(c))} for t, cs in sorted(tools.items())},
    }


def limit_of(samples: list[dict], default: int) -> int:
    """The container's memory limit as its cgroup says, else `default`."""
    return next((s["memory_max"] for s in samples if s.get("memory_max")), default)


def judge_level(lv: dict, workload: str, limit: int) -> dict:
    """Pass or fail, and every reason it failed (BUDGETS, HEADROOM)."""
    b, why = BUDGETS.get(workload, BUDGETS["browse"]), []
    if lv["failed"]:
        why.append(f"{lv['failed']} failed calls " + str({k: n for k, n in lv["outcomes"].items() if k != "ok"}))
    # browse and uploads: the reads against the workload's budget, plan_session against "plan".
    if "plan_p95" in b and (plan := (lv.get("classes") or {}).get("plan")) and plan["p95"] > b["plan_p95"]:
        why.append(f"plan_session p95 {plan['p95']:.2f} s > {b['plan_p95']:.0f} s")
    if "cpu_avg" in b:
        if lv["cpu_avg"] is None:
            why.append("no CPU reading")
        elif lv["cpu_avg"] > b["cpu_avg"]:
            why.append(f"CPU {lv['cpu_avg']:.2f} cores on average > {b['cpu_avg']:g}")
    split = workload in ("browse", "uploads") and lv.get("classes")
    checks = [] if workload == "sessions" else [("", lv, b)] if not split else [
        (f"{name} ", lv["classes"][name], BUDGETS["plan"] if name == "plan" else b)
        for name in ("read", "plan") if name in lv["classes"]]
    for tag, st, bud in checks:
        for k in ("p95", "p99", "max"):
            if k in bud and st[k] > bud[k]:
                why.append(f"{tag}{k} {st[k]:.2f} s > {bud[k]:.0f} s")
    if "ack_p95" in b and lv["ack_p95"] is not None and lv["ack_p95"] > b["ack_p95"]:
        why.append(f"ingest ack p95 {lv['ack_p95']:.1f} s > {b['ack_p95']:.0f} s")
    if "fresh_max" in b:
        if lv["fresh_max"] is not None and lv["fresh_max"] > b["fresh_max"]:
            why.append(f"an upload took {lv['fresh_max']:.0f} s to show > {b['fresh_max']:.0f} s")
        if lv["uploads_failed"]:
            why.append(f"{lv['uploads_failed']} uploads failed")
        if not lv["drained"]:
            why.append("uploads still not visible 600 s after the level")
    if lv["restarts"]:
        why.append(f"{lv['restarts']} restart(s)")
    if lv["oom_kills"]:
        why.append(f"{lv['oom_kills']} OOM kill(s)")
    if lv["mem_peak"] and lv["mem_peak"] > (1 - HEADROOM) * limit:
        why.append(f"working set {gib(lv['mem_peak'])} GiB > {1 - HEADROOM:.0%} of {gib(limit)} GiB")
    return {"pass": not why, "why": why}


def gib(b) -> str:
    return "n/a" if not b else f"{b / GIB:.2f}"


def level_line(run: dict, samples: list[dict]) -> str:
    s = level_stats(run, samples)
    cpu = "n/a" if s["cpu_avg"] is None else f"{s['cpu_avg']:.2f}"
    return (f"level {s['label']:>6}: {s['calls']} calls, {s['per_second']:.2f}/s, failed {s['failed']}, "
            f"p50 {s['p50']:.2f} s, p95 {s['p95']:.2f} s, max {s['max']:.2f} s, "
            f"peak mem {gib(s['mem_peak'])} GiB, CPU {cpu} cores, restarts {s['restarts']}"
            + (f", uploads visible p50/p95/max {_n(s['fresh_p50'], '{:.0f}')}/{_n(s['fresh_p95'], '{:.0f}')}/"
               f"{_n(s['fresh_max'], '{:.0f}')} s ({s['not_visible']} never)" if s.get("uploads") else "")
            + (f", /healthz p50/p95/max {_ms(s['healthz_p50'])}/{_ms(s['healthz_p95'])}/{_ms(s['healthz_max'])} ms, "
               f"{s['healthz_failed']} of {s['healthz_n']} failed" if s.get("healthz_n") else "")
            + (f", /livez p50/p95 {_ms(s['livez_p50'])}/{_ms(s['livez_p95'])} ms" if s.get("livez_p50") else ""))


def _ms(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 1000:.0f}"


def verdict(levels: list[dict], limit: int) -> dict:
    holds = [lv["failed"] == 0 and lv["restarts"] == 0 and (lv["mem_peak"] or 0) < limit for lv in levels]
    safe = 0
    for lv, ok in zip(levels, holds, strict=True):
        if not ok:
            break
        safe = lv["concurrency"]
    top = next((lv for lv, ok in zip(levels, holds, strict=True) if not ok), levels[-1] if levels else None)
    out = {"safe": safe, "top": top["label"] if top else None, "bottleneck": "none", "why": ""}
    if top is None:
        return out
    # Memory against concurrency, least squares over the levels without a restart.
    pts = [(lv["concurrency"], lv["mem_peak"]) for lv in levels if lv["mem_peak"] and not lv["restarts"]]
    if len(pts) >= 2:
        n = len(pts)
        mx, my = sum(x for x, _ in pts) / n, sum(y for _, y in pts) / n
        den = sum((x - mx) ** 2 for x, _ in pts)
        slope = sum((x - mx) * (y - my) for x, y in pts) / den if den else 0.0
        out["mem_per_caller"] = slope
        out["mem_at_target"] = my + slope * (TARGET - mx)
        out["callers_at_limit"] = (mx + (limit - my) / slope) if slope > 0 else None
    first = levels[0]
    if top["restarts"] or (top["mem_peak"] or 0) >= 0.9 * limit:
        out["bottleneck"] = "memory"
        out["why"] = (f"at {top['label']} at once: {top['restarts']} restart(s), peak {gib(top['mem_peak'])} GiB "
                      f"of {gib(limit)} GiB")
        return out
    if top["failed"]:
        building = top["outcomes"].get("building", 0)
        if building * 2 >= top["failed"]:
            out["bottleneck"] = "rebuilds"
            out["why"] = (f"at {top['label']} at once, {building} of {top['failed']} failed calls waited on a rebuild "
                          "of the person's prepared answers (a plan or a kept analysis written rebuilds them all)")
        else:
            out["bottleneck"] = "failed calls"
            out["why"] = f"at {top['label']} at once: {top['outcomes']}"
        return out
    grew = top["per_second"] / first["per_second"] if first["per_second"] else 0
    more = top["concurrency"] / first["concurrency"] if first["concurrency"] else 1
    cpu = top["cpu_avg"]
    if more >= 2 and grew < 1.2:
        if cpu is None:
            out["bottleneck"], out["why"] = "saturated (no CPU reading)", ""
        elif cpu >= 1.3:
            out["bottleneck"] = "CPU"
        elif cpu >= 0.85:
            out["bottleneck"] = "GIL/CPU"
        else:
            out["bottleneck"] = "the store or a lock"
        out["why"] = (f"{more:.0f}x the callers gave {grew:.2f}x the calls/s; p50 went {first['p50']:.2f} s -> "
                      f"{top['p50']:.2f} s" + (f"; CPU {cpu:.2f} cores" if cpu is not None else ""))
    else:
        out["why"] = f"throughput still grew ({grew:.2f}x for {more:.0f}x the callers): the sweep didn't find a limit"
    return out


CHANGES = {
    "memory": [
        "Bound what one call can hold: the answer size of the heavy tools (prices first, sam-dumont/wow-mcp#680) and a "
        "cap on "
        "rows a tool reads into Python per call.",
        "Admit heavy calls through a semaphore sized to the headroom (limit minus idle memory, divided by the "
        "measured per-call cost), so the 15th caller waits instead of OOM-killing the other 14.",
        "Evict per-person event caches and prepared answers by memory, not count (LRU over the tenants): with "
        "50 accounts the idle set grows with every person who logged in.",
    ],
    "GIL/CPU": [
        "One Python process tops out near one core: more CPU limit won't help. Run tool calls in a process "
        "pool (or several ui workers, accounts sharded by sub) to use more cores.",
        "Serve more from the prepared answers (built once per new data) and less per call.",
    ],
    "CPU": [
        "CPU-bound across cores (DuckDB, NumPy): raise the CPU limit, or move the slowest tool's work into "
        "the prepared answers.",
    ],
    "rebuilds": [
        "A plan_session or a kept analysis writes a state file, and that rebuilds every prepared answer of the "
        "person (wow_forever_coach/prebuilt.py, \"changed\"); their other calls wait up to 55 s, then fail. Serve the "
        "previous answers while the rebuild runs, and rebuild only the answers the written file feeds.",
        "Uploads do the same with \"new data\", one person after another: 50 people uploading queue behind one "
        "builder. Build several people at once, within the memory headroom.",
    ],
    "the store or a lock": [
        "Calls wait with the CPU idle: check VL_CONCURRENCY (2 by default, every caller together) or the "
        "SQLite store's per-person lock, and the analysis workspace cap.",
        "Raise that limit, or cache the store's answers per person for CACHE_TTL.",
    ],
}


def _n(x, f="{:.2f}") -> str:
    return "n/a" if x is None else f.format(x)


def render(meta: dict, runs: list[dict], samples: list[dict]) -> str:
    limit = meta["limit_bytes"]
    all_levels = [level_stats(r, samples) for r in runs]
    levels = [lv for lv in all_levels if lv["label"] != "warmup"]
    sweep = meta.get("sweep") or {}
    lines = [
        "# MCP load test",
        "",
        f"{meta['accounts']} accounts logged in (one OAuth login and one MCP session each); levels "
        f"{', '.join(map(str, meta['levels']))} accounts active at once, one call in flight each, think "
        f"{meta.get('think', 0):g} s; {meta['duration']:.0f} s a level, {meta.get('repeats', 1)} run(s) each; call "
        f"timeout {meta.get('timeout', 180):.0f} s; memory limit {gib(limit)} GiB; long history on accounts "
        f"{meta.get('large') or 'none'}"
        + (f", kept out of the levels: {meta['excluded']}" if meta.get("excluded") else "")
        + f"; staggered upload every {meta.get('upload_every', 0):g} s.",
        "",
        "Mixes: " + "; ".join(f"{w}: " + ", ".join(f"{t} {n}" for t, n in m.items())
                              for w, m in (meta.get("mixes") or {"browse": meta["mix"]}).items()) + ".",
        "",
        "Budgets (set before the run): " + "; ".join(
            f"{w} " + ", ".join(f"{k} {v:g} s" for k, v in b.items()) for w, b in BUDGETS.items())
        + f"; working set under {1 - HEADROOM:.0%} of the limit; no restart, no OOM kill, no failed call.",
        "",
        "## Result",
        "",
        "| Workload | Highest passing level (accounts) | First failing level |",
        "|---|---|---|",
    ]
    for wl, sw in sweep.items():
        top = max(sw["passed"], default=None)
        fail = sw["failed"]
        note = ("" if fail is not None else " (cut by the run's deadline: a lower bound)" if sw.get("deadline")
                else " (not reached: a lower bound)")
        lines.append(f"| {wl} | {top if top is not None else 'none'}{note} | {fail if fail is not None else '-'} |")
    if not meta.get("sampler"):
        lines.append("\nNo sampler: no memory or CPU readings, the verdict rests on failed calls only.")
    if meta.get("wall_s") is not None:
        lines.append(f"\nWall time {meta['wall_s']:.0f} s of a {meta.get('deadline', 0):.0f} s deadline.")
    busy = [r for r in runs if r.get("label") != "warmup" and "quiet_wait_s" in r and r["quiet_wait_s"] is None]
    if busy:
        lines.append(f"\nStarted before the server was quiet (the wait's {meta.get('quiet_max', 0):.0f} s cap): "
                     + ", ".join(f"{r['label']} at {_n(r.get('backlog_cores'))} cores" for r in busy) + ".")
    lines += ["", "## Levels", "",
              "| level | active | in flight max/avg | calls | correct/s | failed | p50 | p95 | p99 | max "
              "| cold p95/max | long history p95/max | CPU avg/peak | throttled s | peak working set GiB "
              "| cgroup peak GiB | I/O r/w MiB | restarts/OOM | uploads (ack p95, visible p50/max, drain) | verdict |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for lv in all_levels:
        v = judge_level(lv, lv.get("workload") or "browse", limit) if lv["label"] != "warmup" else None
        cold = lv.get("cold")
        lh = (lv.get("by_history") or {}).get("large")
        up = (f"{lv['uploads']} ({_n(lv['ack_p95'], '{:.1f}')} s, {_n(lv['fresh_p50'], '{:.0f}')}/"
              f"{_n(lv['fresh_max'], '{:.0f}')} s, {_n(lv['drain_s'], '{:.0f}')} s)") if lv.get("uploads") else "-"
        io = (f"{_n(lv['io_read'] and lv['io_read'] / 2**20, '{:.0f}')}/"
              f"{_n(lv['io_write'] and lv['io_write'] / 2**20, '{:.0f}')}") if lv.get("io_read") is not None else "n/a"
        bad = ", ".join(f"{k} {n}" for k, n in lv["outcomes"].items() if k != "ok") or "0"
        lines.append(
            f"| {lv['label']} | {lv.get('accounts') or '-'} | {lv.get('inflight_max') or 0}/"
            f"{_n(lv.get('inflight_avg'), '{:.1f}')} | {lv['calls']} | {lv['correct_per_second']:.2f} | {bad} | "
            f"{lv['p50']:.2f} | {lv['p95']:.2f} | {lv['p99']:.2f} | {lv['max']:.2f} | "
            f"{_n(cold and cold['p95'])}/{_n(cold and cold['max'])} | {_n(lh and lh['p95'])}/{_n(lh and lh['max'])} | "
            f"{_n(lv['cpu_avg'])}/{_n(lv['cpu_peak'])} | {_n(lv['throttled_s'], '{:.0f}')} | {gib(lv['mem_peak'])} | "
            f"{gib(lv['cgroup_peak'])} | {io} | {lv['restarts']}/{lv['oom_kills'] or 0} | {up} | "
            f"{'-' if v is None else 'pass' if v['pass'] else 'FAIL: ' + '; '.join(v['why'])} |")
    lines += ["", "## Per tool", "", "| level | tool | calls | p50 s | p95 s | max s | failed |",
              "|---|---|---|---|---|---|---|"]
    for lv in levels:
        for t, st in lv["tools"].items():
            lines.append(f"| {lv['label']} | {t} | {st['n']} | {st['p50']:.2f} | {st['p95']:.2f} | {st['max']:.2f} | "
                         f"{st['failed']} |")
    gaps = [f"- {lv['label']}: " + "; ".join(lv["missing"]) for lv in all_levels if lv.get("missing")]
    if gaps:
        lines += ["", "## Missing telemetry", "", *gaps]
    det = [f"- {lv['label']}: " + "; ".join(lv["details"]) for lv in levels if lv.get("details")]
    if det:
        lines += ["", "## Failed calls, first reasons", "", *det]
    if meta.get("relogins"):
        lines += ["", f"Sessions lost and logged in again: {meta['relogins']}."]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    d = json.loads(Path(argv[0]).read_text())
    sys.stdout.write(render(d["meta"], d["runs"], d["samples"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
