"""Answer review: a throwaway local stack (real UI + real MCP endpoint, loopback, no login).

  tools/answer_review/py tools/answer_review/stack.py RUN_DIR [--scenario full|required-only|<tests/degraded.py name>]
        [--until ISO] [--now ISO|wall] [--events FILE.ndjson --char NAME] [--env K=V ...]

Writes RUN_DIR/stack.json; stops when RUN_DIR/stop exists. A scenario is one of tests/degraded.py's SCENARIOS and
nothing else: the kit keeps no definition of its own. `required-only` (Polestar and its Recorder alone) is refused
until that file defines it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KEEP = ("PATH", "TMPDIR", "LANG", "LC_ALL")


def peak_rss_mb() -> int:
    """This process' peak resident memory, in MiB (ru_maxrss: bytes on macOS, kilobytes on Linux)."""
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / 2**20 if sys.platform == "darwin" else peak / 2**10)


def scenario_rows(scenario: str) -> list[dict]:
    """The demo's events for one scenario of the degraded harness, or an exit that says why not."""
    sys.path.insert(0, str(REPO))
    from tests import degraded as D

    if scenario not in D.SCENARIOS:
        why = (" The harness has no Polestar-and-Recorder-only scenario yet; required-addons questions wait for it."
               if scenario == "required-only" else "")
        sys.exit(f"stack.py: tests/degraded.py has no scenario {scenario!r}.{why} It has: {', '.join(D.SCENARIOS)}")
    return D.rows_for(scenario)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--scenario", default="full")
    ap.add_argument("--until")
    ap.add_argument("--now")
    ap.add_argument("--events")
    ap.add_argument("--char")
    ap.add_argument("--env", action="append", default=[])
    a = ap.parse_args(argv)
    run = Path(a.run_dir).resolve()
    if run == REPO.resolve() or REPO.resolve() in run.parents:
        sys.exit("stack.py: the run folder is inside the repo; transcripts and answers never go in git, "
                 "use a folder outside it")
    for d in ("state", "home", "m3d", "transcripts", "results"):
        (run / d).mkdir(parents=True, exist_ok=True)
    (run / "stop").unlink(missing_ok=True)
    keep = {k: os.environ[k] for k in KEEP if k in os.environ}
    os.environ.clear()
    os.environ.update(keep)
    os.environ["HOME"] = str(run / "home")
    sys.path.insert(0, str(REPO))
    import time_machine

    from tests import degraded as D
    from wow_forever_coach.stores import parse_t

    if a.events:
        if not a.char:
            sys.exit("--events needs --char")
        rows = [json.loads(ln) for ln in Path(a.events).read_text(encoding="utf-8").splitlines() if ln.strip()]
        char = a.char
    else:
        rows = scenario_rows(a.scenario)
        char = D.CHAR
    if a.until:
        cut = parse_t(a.until)
        played = [r for r in rows if r["feed"] != "wow-setup" and parse_t(r["_time"]) < cut]
        if not played:
            sys.exit(f"stack.py: no event before --until {a.until}")
        last = max(played, key=lambda r: parse_t(r["_time"]))["_time"]
        # The setup report is kept (as tests/degraded.py _before does), dated inside the cut.
        rows = played + [{**r, "_time": last} for r in rows if r["feed"] == "wow-setup"]
    if a.now == "wall":
        now = datetime.now(UTC)
    elif a.now:
        now = datetime.fromisoformat(a.now)
    else:
        now = max(parse_t(r["_time"]) for r in rows) + timedelta(hours=1)
    with time_machine.travel(now, tick=True):
        vl = D.VL(rows)
        env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "PORT": "0", "VL_URL": vl.url, "VM_URL": vl.url,
               "MODEL3D": "off", "MODEL3D_CACHE_DIR": str(run / "m3d"), "DEFAULT_CHAR": char,
               "ANALYSIS_STATE_DIR": str(run / "state"), "WOW_ITEMS": "off", "KB_GAME_TABLES": "off",
               "WOW_TIMEZONE": "Europe/Brussels", "MCP_AUTH": "none", "MCP_PORT": "0",
               "FASTMCP_CHECK_FOR_UPDATES": "off"}
        env.update(dict(kv.split("=", 1) for kv in a.env))
        os.environ.update(env)
        from wow_forever_coach import ui

        app = ui.App(dict(os.environ))
        app.port = 0
        srv = ui.serve(app)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        if app.mcp is None:
            sys.exit("no MCP endpoint: the `mcp` extra is missing from this environment")
        mcp = app.mcp.start()
        # The page's answers built as a server builds them (wow_forever_coach.prebuilt,
        # ui.main), in the background: the MCP never reads them, and what
        # opens the page (shot.py) waits for /healthz to say they are in.
        from wow_forever_coach import prebuilt

        prebuilt.start(lambda: [app])
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        info = {"page": f"{base}/?char={char}", "api": base, "mcp": mcp.url, "char": char, "now": now.isoformat(),
                "rows": len(rows), "scenario": a.scenario, "until": a.until, "pid": os.getpid()}
        (run / "stack.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        print(json.dumps(info), flush=True)
        try:
            peak = 0
            while not (run / "stop").exists():
                # The stack's peak memory so far, for a runner that leaves it up (demo_exam.py run --keep).
                now_peak = peak_rss_mb()
                if now_peak > peak:
                    peak = now_peak
                    (run / "peak.json").write_text(json.dumps({"peak_rss_mb": peak}) + "\n", encoding="utf-8")
                time.sleep(1)
        finally:
            mcp.stop()
            srv.shutdown()
            vl.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
