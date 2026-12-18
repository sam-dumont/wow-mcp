"""Where the slow MCP calls of a load test waited (sam-dumont/wow-mcp#823), as Markdown.

    uv run python tools/loadtest/tail_report.py DIR [DIR...]

DIR: a run_local.py output (results.json, the driver's calls; server.log,
the server's `mcp_call` lines: wow_forever_coach.calltrace). Several DIRs pool their
calls. Per tool and level: calls, p50/p95/p99/max and refusals. Per tool,
server side: each stage's median and p95 seconds over the calls that had it,
how often; then the slowest calls with every stage they spent time in.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import report  # noqa: E402 - run as a script from tools/loadtest
from report import pct  # noqa: E402


def server_calls(log: Path) -> list[dict]:
    out = []
    for ln in log.read_text(errors="replace").splitlines():
        if '"event":"mcp_call"' in ln:
            try:
                out.append(json.loads(ln[ln.index("{"):]))
            except ValueError:
                continue
    return out


def f(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def main(dirs: list[str]) -> str:
    calls, server = [], []
    for d in map(Path, dirs):
        res = json.loads((d / "results.json").read_text())
        for run in res["runs"]:
            for c in run["calls"]:
                calls.append({**c, "level": run.get("label") or run.get("concurrency")})
        # The server's log is the run folder's; a pass of run_local --repeat
        # sits in a subfolder and takes the lines of its own time span.
        log = d / "server.log" if (d / "server.log").exists() else d.parent / "server.log"
        lo, hi = min(r["start"] for r in res["runs"]), max(r["end"] for r in res["runs"])
        server += [c for c in server_calls(log) if lo <= c.get("ts", 0) <= hi + 1]
    lines = ["| Tool | Level | n | p50 | p95 | p99 | max | not ok |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    by = defaultdict(list)
    for c in calls:
        by[(c["tool"], str(c["level"]))].append(c)
    for (tool, level), cs in sorted(by.items()):
        s = [c["seconds"] for c in cs]
        bad = sum(report.failed(c) for c in cs)
        lines.append(f"| {tool} | {level} | {len(s)} | {f(pct(s, 50))} | {f(pct(s, 95))} | {f(pct(s, 99))} | "
                     f"{f(max(s))} | {bad} |")
    lines += ["", "Server side, per tool: each stage's median and p95 seconds over the calls that ran it "
              "(times: how many calls had it, and how often in all).", ""]
    tools = defaultdict(list)
    for c in server:
        tools[c["tool"]].append(c)
    for tool, cs in sorted(tools.items()):
        secs = [c["seconds"] for c in cs]
        lines.append(f"**{tool}**: {len(cs)} calls, median {f(statistics.median(secs))} s, p95 {f(pct(secs, 95))} s, "
                     f"max {f(max(secs))} s")
        st = defaultdict(list)
        times = defaultdict(int)
        for c in cs:
            for k, (sec, n) in c.get("stages", {}).items():
                st[k].append(sec)
                times[k] += n
        for k in sorted(st, key=lambda k: -sum(st[k])):
            v = st[k]
            lines.append(f"- {k}: {len(v)} calls ({times[k]} times), median {f(statistics.median(v))} s, "
                         f"p95 {f(pct(v, 95))} s, total {f(sum(v))} s")
        lines.append("")
    lines += ["Slowest calls (server side):", ""]
    for c in sorted(server, key=lambda c: -c["seconds"])[:15]:
        stages = sorted(c.get("stages", {}).items(), key=lambda kv: -kv[1][0])
        parts = ", ".join(f"{k} {v[0]:.2f} s" + (f" x{v[1]}" if v[1] > 1 else "")
                          for k, v in stages if v[0] >= 0.01 or not v[0])
        lines.append(f"- {c['tool']} {c['seconds']:.2f} s: {parts}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(main(sys.argv[1:]))
