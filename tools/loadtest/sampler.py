"""The server's memory and CPU, for the driver: GET /sample answers one JSON
reading of the `wow-forever-coach ui` process. The server has no such endpoint on
purpose (/healthz answers anyone; wow_forever_coach.memreport logs after rebuilds
only), so this runs beside it: in Kubernetes a sidecar in the server's pod
with shareProcessNamespace, locally a process given the server's pid.

    uv run python tools/loadtest/sampler.py [--pid N] [--bind 0.0.0.0] [--port 9465]

Fields: rss and rss_peak (VmRSS, VmHWM, bytes), cpu_seconds (user+system
since the process started, its children's included: the builder processes,
the query processes, live or ended), rss_tree (the live children's RSS
added), threads, and when the process' cgroup is
readable: cgroup_current, cgroup_peak and working_set (current minus
inactive file pages, what the kubelet and the OOM decision count), bytes;
memory_max, oom_kills (memory.events), cpu_nr_throttled and
cpu_throttled_usec (cpu.stat), io_read_bytes and io_write_bytes (io.stat).
On macOS (local runs) ps gives rss and cpu_seconds only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROC = Path("/proc")


def find_ui() -> int | None:
    """The pid whose command line runs `wow-forever-coach ui` (or `-m wow_forever_coach ui`)."""
    for d in PROC.iterdir():
        if not d.name.isdigit() or int(d.name) == os.getpid():
            continue
        try:
            argv = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        words = [a.decode(errors="replace") for a in argv if a]
        if any(w.endswith(("wow-forever-coach", "wow_forever_coach")) for w in words) and "ui" in words:
            return int(d.name)
    return None


def _cgroup(pid: int) -> dict:
    try:
        rel = (PROC / str(pid) / "cgroup").read_text().strip().split("\n")[-1].split(":", 2)[2]
    except (OSError, IndexError):
        return {}
    for base in (PROC / str(pid) / "root" / "sys/fs/cgroup", Path("/sys/fs/cgroup") / rel.lstrip("/")):
        try:
            cur = int((base / "memory.current").read_text())
        except (OSError, ValueError):
            continue
        out = {"cgroup_current": cur}
        with contextlib.suppress(OSError, ValueError):
            out["cgroup_peak"] = int((base / "memory.peak").read_text())
        try:
            stat = dict(line.split() for line in (base / "memory.stat").read_text().splitlines())
            out["working_set"] = max(0, cur - int(stat.get("inactive_file", 0)))
        except (OSError, ValueError):
            pass
        out.update(_cgroup_more(base))
        return out
    return {}


def _kv(path: Path) -> dict[str, int]:
    try:
        return {k: int(v) for k, v in (ln.split() for ln in path.read_text().splitlines() if ln.count(" ") == 1)}
    except (OSError, ValueError):
        return {}


def _cgroup_more(base: Path) -> dict:
    """Throttling, OOM kills, I/O and the limit, from the same cgroup (sam-dumont/wow-mcp#825)."""
    out = {}
    cpu = _kv(base / "cpu.stat")
    for k in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec"):
        if k in cpu:
            out[f"cpu_{k}"] = cpu[k]
    events = _kv(base / "memory.events")
    if "oom_kill" in events:
        out["oom_kills"] = events["oom_kill"]
    with contextlib.suppress(OSError, ValueError):
        raw = (base / "memory.max").read_text().strip()
        out["memory_max"] = None if raw == "max" else int(raw)
    with contextlib.suppress(OSError, ValueError):
        rb = wb = 0
        for ln in (base / "io.stat").read_text().splitlines():
            f = dict(x.split("=", 1) for x in ln.split()[1:] if "=" in x)
            rb, wb = rb + int(f.get("rbytes", 0)), wb + int(f.get("wbytes", 0))
        out["io_read_bytes"], out["io_write_bytes"] = rb, wb
    return out


def _tree(pid: int) -> list[int]:
    """`pid` and its live descendants (/proc/<pid>/task/*/children)."""
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        for t in (PROC / str(p) / "task").glob("*/children"):
            with contextlib.suppress(OSError, ValueError):
                todo.extend(int(x) for x in t.read_text().split())
    return out


def _cpu_and_rss(pid: int) -> tuple[float, int]:
    """User+system seconds of the process with its ended children (cutime, cstime), and its RSS."""
    fields = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
    return sum(int(x) for x in fields[11:15]) / os.sysconf("SC_CLK_TCK"), int(fields[21]) * os.sysconf("SC_PAGE_SIZE")


def read(pid: int) -> dict:
    now = time.time()
    if PROC.is_dir():
        status = dict(line.split(":", 1) for line in (PROC / str(pid) / "status").read_text().splitlines()
                      if ":" in line)
        kib = {k: int(status[k].split()[0]) * 1024 for k in ("VmRSS", "VmHWM") if k in status}
        cpu, rss = 0.0, 0
        for p in _tree(pid):
            with contextlib.suppress(OSError, ValueError, IndexError):  # a child that just ended
                c, r = _cpu_and_rss(p)
                cpu, rss = cpu + c, rss + r
        return {"t": now, "pid": pid, "rss": kib.get("VmRSS"), "rss_peak": kib.get("VmHWM"), "rss_tree": rss,
                "cpu_seconds": cpu, "threads": int(status.get("Threads", "0").strip() or 0), **_cgroup(pid)}
    out = subprocess.run(["ps", "-o", "rss=,time=", "-p", str(pid)], capture_output=True, text=True,
                         check=True).stdout.split()
    parts = [float(x) for x in out[1].replace("-", ":").split(":")]
    secs = 0.0
    for x in parts:
        secs = secs * 60 + x
    return {"t": now, "pid": pid, "rss": int(out[0]) * 1024, "cpu_seconds": secs}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Serve the ui process' memory and CPU readings.")
    ap.add_argument("--pid", type=int, help="the ui's pid (default: found in /proc)")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9465)
    a = ap.parse_args(argv)
    state = {"pid": a.pid}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *x):
            pass

        def do_GET(self):
            try:
                if not state["pid"] or not Path(f"/proc/{state['pid']}").exists() and PROC.is_dir():
                    state["pid"] = a.pid or find_ui()
                body, code = json.dumps(read(state["pid"])).encode(), 200
            except Exception as e:  # noqa: BLE001 - the process restarted or isn't up: say so
                state["pid"] = a.pid
                body, code = json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), 503
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer((a.bind, a.port), H)
    print(f"loadtest sampler on {a.bind}:{a.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
