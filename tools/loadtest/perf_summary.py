"""The job summary of .github/workflows/perf.yml, as Markdown on stdout.

    uv run python tools/loadtest/perf_summary.py perf-out

Reads each run's run.json (perf_runs.sh: wall, the cgroup's CPU and memory
peak, OOM kills) and stdout.log: live_perf's JSON lines (per call: wall,
parent CPU, payload hash) and rebuild_perf's lines (per build: wall, answer
count, hash of the whole set). Per call and ref: the median over the runs,
the range, and whether every run of every ref returned the same hash (the
parity check). save_trace runs add their own summary.md.
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

REBUILD = re.compile(r"^(?P<call>.+?): (?P<wall>[\d.]+)s, (?P<n>\d+) results, sha256 (?P<sha>[0-9a-f]{64})$")


def calls(log: str) -> list[dict]:
    out = []
    for ln in log.splitlines():
        if ln.startswith("{"):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if "call" in r and "wall_s" in r:
                out.append(r)
        elif m := REBUILD.match(ln):
            out.append({"call": m["call"], "wall_s": float(m["wall"]), "answers": int(m["n"]), "sha256": m["sha"]})
    return out


def fmt(xs: list[float], unit: str = " s") -> str:
    if not xs:
        return "n/a"
    med = statistics.median(xs)
    return f"{med:.3f}{unit}" + (f" ({min(xs):.3f}–{max(xs):.3f})" if len(xs) > 1 else "")


def render(root: Path) -> str:
    runs = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        meta = json.loads((d / "run.json").read_text()) if (d / "run.json").exists() else {"label": d.name}
        log = (d / "stdout.log").read_text(errors="replace") if (d / "stdout.log").exists() else ""
        runs.append({**meta, "calls": calls(log), "dir": d})
    if not runs:
        return "No runs.\n"
    lines = ["## Runs", "", "| Run | Commit | Exit | Wall | cgroup CPU | cgroup peak | OOM kills | Cap |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for r in runs:
        peak = r.get("cgroup_peak")
        lines.append(f"| {r['label']} | {str(r.get('commit', ''))[:8]} | {r.get('status', '?')} | "
                     f"{r.get('wall_s', 0):.1f} s | {r.get('cgroup_cpu_s', 0):.1f} s | "
                     f"{peak / 2**20:.0f} MiB | {r.get('oom_kill', 0)} | "
                     f"{r.get('memory_max', '')}, CPUs {r.get('cpus', '')} |" if peak else
                     f"| {r['label']} | | {r.get('status', '?')} | | | | | |")
    refs = sorted({r.get("ref", "") for r in runs}, key=lambda x: (x != "base", x))
    names = list(dict.fromkeys(c["call"] for r in runs for c in r["calls"]))
    if names:
        head = " | ".join(f"{ref} wall (median, range)" for ref in refs)
        cpu = " | ".join(f"{ref} parent CPU" for ref in refs)
        lines += ["", "## Calls", "", f"| Call | {head} | {cpu} | Same hash in every run |",
                  "| --- |" + " ---: |" * (2 * len(refs)) + " --- |"]
        for name in names:
            got = {ref: [c for r in runs if r.get("ref", "") == ref for c in r["calls"] if c["call"] == name]
                   for ref in refs}
            walls = " | ".join(fmt([c["wall_s"] for c in got[ref]]) for ref in refs)
            cpus = " | ".join(fmt([c["parent_cpu_s"] for c in got[ref] if "parent_cpu_s" in c]) for ref in refs)
            hashes = {c["sha256"] for cs in got.values() for c in cs if c.get("sha256")}
            same = "n/a" if not hashes else ("yes" if len(hashes) == 1 else f"no: {len(hashes)} hashes")
            lines.append(f"| {name} | {walls} | {cpus} | {same} |")
    for r in runs:
        s = r["dir"] / "run" / "summary.md"
        if s.exists():
            lines += ["", f"## {r['label']}", "", s.read_text()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(render(Path(sys.argv[1] if len(sys.argv) > 1 else "perf-out")), end="")
