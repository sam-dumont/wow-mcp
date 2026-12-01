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
    from wowstats.stores import parse_t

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
        from wowstats import ui

        app = ui.App(dict(os.environ))
        app.port = 0
        srv = ui.serve(app)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        if app.mcp is None:
            sys.exit("no MCP endpoint: the `mcp` extra is missing from this environment")
        mcp = app.mcp.start()
        # The page's answers built as a server builds them (wowstats.prebuilt,
        # ui.main) and the stack ready once they are in: a review opens the
        # page a player gets, not the first seconds of a fresh process (every
        # answer worked out on the cold path: 12 s here, past 26 s on CI's runner).
        from wowstats import prebuilt

        prebuilt.start(lambda: [app])
        # Until the whole set is in (/healthz "answers"), or a build failed
        # (prebuilt logs why; the page then says so, as a server would).
        while not app.prebuilt.ready() and not app.prebuilt.error:
            time.sleep(0.2)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        info = {"page": f"{base}/?char={char}", "api": base, "mcp": mcp.url, "char": char, "now": now.isoformat(),
                "rows": len(rows), "scenario": a.scenario, "until": a.until, "pid": os.getpid()}
        (run / "stack.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        print(json.dumps(info), flush=True)
        try:
            while not (run / "stop").exists():
                time.sleep(1)
        finally:
            mcp.stop()
            srv.shutdown()
            vl.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
