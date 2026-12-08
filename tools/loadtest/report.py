"""The load test's numbers and its short report (drive.py writes both;
`uv run python tools/loadtest/report.py results.json` renders it again).

A level holds when no call failed (a tool's own refusal, `tool_error`, is
an answer), the server didn't restart and its peak memory stayed under the
limit. The safe concurrency is the highest level that held with every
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


def failed(c: dict) -> bool:
    return c["outcome"] not in ("ok", "tool_error")


def window(samples: list[dict], start: float, end: float) -> list[dict]:
    return [s for s in samples if start <= s.get("t", 0) <= end]


def mem_of(s: dict) -> int:
    """What counts against the limit: the cgroup's working set when the
    sampler could read it, else the process' resident set."""
    return s.get("working_set") or s.get("rss") or 0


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
    # Seconds with no reading (the process gone) count too.
    restarts = max(0, len(pids) - 1) + (1 if len(pids) <= 1 and sum("error" in s for s in ws) >= 5 else 0)
    tools = {}
    for c in calls:
        tools.setdefault(c["tool"], []).append(c)
    return {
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


def gib(b) -> str:
    return "n/a" if not b else f"{b / GIB:.2f}"


def level_line(run: dict, samples: list[dict]) -> str:
    s = level_stats(run, samples)
    cpu = "n/a" if s["cpu_avg"] is None else f"{s['cpu_avg']:.2f}"
    return (f"level {s['label']:>6}: {s['calls']} calls, {s['per_second']:.2f}/s, failed {s['failed']}, "
            f"p50 {s['p50']:.2f} s, p95 {s['p95']:.2f} s, max {s['max']:.2f} s, "
            f"peak mem {gib(s['mem_peak'])} GiB, CPU {cpu} cores, restarts {s['restarts']}")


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
        "Bound what one call can hold: the answer size of the heavy tools (prices first, #680) and a cap on "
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
        "person (wowstats/prebuilt.py, \"changed\"); their other calls wait up to 55 s, then fail. Serve the "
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


def render(meta: dict, runs: list[dict], samples: list[dict]) -> str:
    limit = meta["limit_bytes"]
    all_levels = [level_stats(r, samples) for r in runs]
    levels = [lv for lv in all_levels if lv["label"] != "warmup"]
    v = verdict(levels, limit)
    lines = [
        "# MCP load test",
        "",
        f"{meta['accounts']} synthetic accounts, one OAuth login and one MCP session each; levels "
        f"{', '.join(map(str, meta['levels']))} calls at once, {meta['duration']:.0f} s each; memory limit "
        f"{gib(limit)} GiB. Tool mix: " + ", ".join(f"{t} {w}" for t, w in meta["mix"].items()) + ".",
        "",
        "## Verdict",
        "",
        f"- **Safe concurrency at the {gib(limit)} GiB limit: {v['safe'] or 'none of the levels'}**"
        + (f" (the first level that didn't hold: {v['top']})" if v["top"] and v["safe"] != levels[-1]["concurrency"]
           else " (every level held: the real limit is higher)"),
        f"- **First bottleneck: {v['bottleneck']}**" + (f": {v['why']}" if v["why"] else ""),
    ]
    if "mem_at_target" in v:
        lines.append(f"- Memory grows {v['mem_per_caller'] / 2**20:.0f} MiB per caller; projected peak at "
                     f"{TARGET} at once: {gib(v['mem_at_target'])} GiB"
                     + (f"; the limit is reached near {v['callers_at_limit']:.0f} at once"
                        if v.get("callers_at_limit") else ""))
    if not meta.get("sampler"):
        lines.append("- No sampler: no memory or CPU readings, the verdict rests on failed calls only.")
    lines += ["", f"## What to change for {TARGET}", ""]
    lines += [f"- {c}" for c in CHANGES.get(v["bottleneck"], ["Nothing measured stops it yet: run higher levels "
                                                              "(--levels) or longer (--duration)."])]
    lines += ["", "## Levels", "",
              "| at once | calls | calls/s | failed | tool errors | p50 s | p95 s | max s | peak mem GiB | "
              "CPU avg | CPU peak | restarts |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for lv in all_levels:
        cpu = "n/a" if lv["cpu_avg"] is None else f"{lv['cpu_avg']:.2f}"
        cpk = "n/a" if lv["cpu_peak"] is None else f"{lv['cpu_peak']:.2f}"
        lines.append(f"| {lv['label']} | {lv['calls']} | {lv['per_second']:.2f} | {lv['failed']} | "
                     f"{lv['tool_errors']} | {lv['p50']:.2f} | {lv['p95']:.2f} | {lv['max']:.2f} | "
                     f"{gib(lv['mem_peak'])} | {cpu} | {cpk} | {lv['restarts']} |")
    lines += ["", "## Per tool", "", "| at once | tool | calls | p50 s | p95 s | max s | failed |",
              "|---|---|---|---|---|---|---|"]
    for lv in all_levels:
        for t, s in lv["tools"].items():
            lines.append(f"| {lv['label']} | {t} | {s['n']} | {s['p50']:.2f} | {s['p95']:.2f} | {s['max']:.2f} | "
                         f"{s['failed']} |")
    fails = {o: n for lv in all_levels for o, n in lv["outcomes"].items() if o not in ("ok", "tool_error")}
    if fails:
        lines += ["", "Failed calls by kind: " + ", ".join(f"{o} {n}" for o, n in sorted(fails.items())) + "."]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    d = json.loads(Path(argv[0]).read_text())
    sys.stdout.write(render(d["meta"], d["runs"], d["samples"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
