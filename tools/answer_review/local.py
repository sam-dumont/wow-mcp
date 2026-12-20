"""Answer review on your own data, locally: this checkout's MCP tools over a SQLite copy of what your shipper sent.

  tools/answer_review/py tools/answer_review/local.py snapshot [--sent DIR] [--snap DIR]
  tools/answer_review/py tools/answer_review/local.py run CALLS.yaml OUT [--snap DIR] [--now ISO] [--char NAME]

`snapshot` rebuilds the store from the shipper's sent files (<archive_dir>/sent/*.ndjson.gz, ~/WoWArchive/sent by
default): every file screened by wowstats.ingest and appended to a SQLite event store (EVENTS_STORE=sqlite:...), as
the server's /ingest does. It is your own data: the snapshot folder (~/.cache/wow-mcp-review by default) is refused
inside the repo, and so is OUT.

`run` serves the tools in this process (the server `wow-stats mcp-stdio` builds, in memory, no network port) on the
snapshot and calls each entry of CALLS.yaml in one session:

  - tool: class_guide
    args: {char: Name-Realm, alt: {class: Warrior}}
    name: warrior          # optional: the answer's file name

Each answer goes to OUT/NN-name.json (JSON pretty-printed when it is JSON), with OUT/index.json listing tool, args,
seconds, bytes and errors. The clock is the wall clock unless --now; item tables are fetched (WOW_ITEMS) and cached in
the snapshot folder, like a server's. Rerun `run` after each edit: it uses this checkout's code every time.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import re
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SNAP = Path.home() / ".cache" / "wow-mcp-review"
SENT = Path.home() / "WoWArchive" / "sent"
TENANT = 0  # the single-person server's account (VL_ACCOUNT_ID's default)


def outside_repo(p: Path, what: str) -> Path:
    p = p.expanduser().resolve()
    if p == REPO or REPO in p.parents:
        sys.exit(f"local.py: {what} {p} is inside the repo; your data never goes in git, use a folder outside it")
    return p


def snapshot(sent: Path, snap: Path) -> int:
    sys.path.insert(0, str(REPO))
    from wowstats import eventstore, ingest

    files = sorted(sent.glob("*.ndjson.gz")) + sorted(sent.glob("*.ndjson"))
    if not files:
        sys.exit(f"local.py: no sent files in {sent} (the shipper's <archive_dir>/sent)")
    t0 = time.monotonic()
    tmp = snap / "events.new"
    shutil.rmtree(tmp, ignore_errors=True)
    store = eventstore.SQLiteEvents(str(tmp))
    kept = refused = new = 0
    dropped: dict[str, int] = {}
    for f in files:
        body = gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_bytes()
        lines, bad = ingest.parse(body, dropped=dropped)
        refused += bad
        kept += len(lines)
        if lines:
            new += store.append(TENANT, lines)
    final = snap / "events"
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    info = {"made": datetime.now(UTC).isoformat(timespec="seconds"), "files": len(files), "lines": kept,
            "stored": new, "refused": refused, "dropped": dropped, "seconds": round(time.monotonic() - t0, 1)}
    (snap / "snapshot.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(info))
    return 0


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", s).strip("-")[:60] or "call"


async def calls(server, steps: list[dict], out: Path) -> list[dict]:
    from fastmcp import Client

    index = []
    async with Client(server) as c:
        for i, step in enumerate(steps, 1):
            tool, args = step["tool"], step.get("args") or {}
            t0 = time.monotonic()
            r = await c.call_tool(tool, dict(args), raise_on_error=False)
            secs = round(time.monotonic() - t0, 2)
            text = "".join(getattr(x, "text", "") for x in r.content)
            try:
                body = json.dumps(json.loads(text), indent=1, ensure_ascii=False)
            except ValueError:
                body = text
            name = f"{i:02d}-{slug(step.get('name') or tool)}.json"
            (out / name).write_text(body + "\n", encoding="utf-8")
            rec = {"file": name, "tool": tool, "args": args, "seconds": secs, "bytes": len(text.encode("utf-8")),
                   "is_error": bool(r.is_error)}
            index.append(rec)
            print(json.dumps(rec, ensure_ascii=False), flush=True)
    return index


def run(calls_file: Path, out: Path, snap: Path, now: str | None, char: str | None, warm: str = "start") -> int:
    import yaml

    if not (snap / "events").is_dir():
        sys.exit(f"local.py: no snapshot in {snap}; run `local.py snapshot` first")
    steps = yaml.safe_load(calls_file.read_text(encoding="utf-8")) or []
    out.mkdir(parents=True, exist_ok=True)
    (snap / "state").mkdir(exist_ok=True)
    env = {"VIEW": "full", "EVENTS_STORE": f"sqlite:{snap / 'events'}", "ANALYSIS_STATE_DIR": str(snap / "state"),
           "MODEL3D_CACHE_DIR": str(snap / "cache"), "MODEL3D": "off", "WOW_TIMEZONE": "Europe/Brussels",
           "FASTMCP_CHECK_FOR_UPDATES": "off", "MCP_PUBLIC_URL": "", "MCP_AUTH": ""}
    if char:
        env["DEFAULT_CHAR"] = char
    for k in [k for k in os.environ if k.startswith(("VL_", "VM_", "WOW_", "EVENTS_", "MCP_", "KB_"))]:
        del os.environ[k]  # nothing from the shell reaches a store or a service: the snapshot only
    os.environ.update(env)
    sys.path.insert(0, str(REPO))
    t0 = time.monotonic()

    def go() -> list[dict]:
        from wowstats import prebuilt, ui
        from wowstats.mcp import context
        from wowstats.mcp.server import Who, build_server

        app = ui.App(dict(os.environ), mcp_only=True)  # as `wow-stats mcp-stdio` (wowstats.mcp.stdio)
        ctx = context(os.environ)
        ctx.title, ctx.prepared = app.title, app.read_mcp
        app.mcp_context = lambda: ctx
        prebuilt.start(lambda: [app])
        if warm != "off":  # as mcp-stdio: the startup warm-up in the background (wowstats.warmup)
            from wowstats import warmup

            t = warmup.start(dict(os.environ), lambda: [app], "single", out=sys.stdout)
            if warm == "wait" and t is not None:
                t.join()  # its `warm-up:` line printed: the first call after a finished warm-up
        server = build_server(Who(base=ctx), auth=None)
        print(json.dumps({"ready_s": round(time.monotonic() - t0, 2)}), flush=True)
        return asyncio.run(calls(server, steps, out))

    if now:
        import time_machine

        with time_machine.travel(datetime.fromisoformat(now), tick=True):
            index = go()
    else:
        index = go()
    meta = json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))
    (out / "index.json").write_text(json.dumps({"snapshot": meta["made"], "now": now or "wall", "calls": index},
                                               indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"total_s": round(time.monotonic() - t0, 2), "out": str(out)}))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--sent", default=str(SENT))
    s.add_argument("--snap", default=str(SNAP))
    r = sub.add_parser("run")
    r.add_argument("calls")
    r.add_argument("out")
    r.add_argument("--snap", default=str(SNAP))
    r.add_argument("--now")
    r.add_argument("--char")
    r.add_argument("--warm", choices=("start", "wait", "off"), default="start",
                   help="the startup warm-up: start it as mcp-stdio does (default), wait for it before the first "
                        "call, or none")
    a = ap.parse_args(argv)
    snap = outside_repo(Path(a.snap), "the snapshot folder")
    snap.mkdir(parents=True, exist_ok=True)
    if a.cmd == "snapshot":
        return snapshot(Path(a.sent).expanduser(), snap)
    return run(Path(a.calls), outside_repo(Path(a.out), "the answers folder"), snap, a.now, a.char, a.warm)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
