"""Replay a first live question, a full build and HTTP reads on a private SQLite fixture."""

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from unittest.mock import patch
from urllib.request import urlopen

import time_machine
from fastmcp import Client

from tests import degraded
from tools.answer_review.stack import peak_rss_mb
from tools.loadtest import rebuild_perf
from wow_forever_coach import eventstore, ingest, ui
from wow_forever_coach.logsql import fmt_time

GUIDE = {"char": degraded.CHAR, "metrics": ["active_s", "skill_ups"], "group_by": ["guide"]}
QUESTIONS = {
    "character_summary": {},
    "levels": {"from_level": 30, "to_level": 40},
    "sessions": {"limit": 3},
    "gear": {"limit": 10},
    "prices": {},
    "plan_session": {"hours": 2},
    "professions": {},
    "dungeons": {},
    "kb_search": {"query": "Scarlet Monastery quests"},
    "query_metric": GUIDE,
    "play_sql": {"char": degraded.CHAR,
                 "query": "SELECT level, count(*) AS n FROM records GROUP BY level ORDER BY level"},
}


def work_done() -> dict:
    """The process's preparations and mirrors so far (prep.STATS, duck.STATS)."""
    from wow_forever_coach.analysis import duck, prep

    def size(db) -> int:
        return db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]

    held = sum(size(left[2][0]) for left in list(prep._LEFT.values()))
    return {**{f"prep_{k}": v for k, v in prep.STATS.items()}, **duck.STATS, "left_held": len(prep._LEFT),
            "left_bytes": held}


@contextmanager
def measure(label):
    start, cpu, done = time.perf_counter(), time.process_time(), work_done()
    result = {}
    yield result
    elapsed, parent_cpu = time.perf_counter() - start, time.process_time() - cpu
    now = work_done()
    work = {k: round(v - done[k], 3) if k not in ("left_held", "left_bytes") else v for k, v in now.items()}
    print(json.dumps({"call": label, "wall_s": round(elapsed, 4), "parent_cpu_s": round(parent_cpu, 4),
                      "peak_rss_mib": peak_rss_mb(), **result, "work": work}), flush=True)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def build(app, label):
    with measure(label) as result:
        why = app.prebuilt.check()
        if not why or not app.prebuilt.answers or app.prebuilt.failed:
            raise RuntimeError(f"incomplete build: {why}, {app.prebuilt.failed}")
        pack = app.prebuilt.answers[f"facts:{degraded.CHAR}"]["pack"]
        if any(lane.get("error") for lane in pack["lanes"]):
            raise RuntimeError("incomplete analysis lanes")
        result["answers"] = len(app.prebuilt.answers)
        result["sha256"] = digest(app.prebuilt.answers)


async def calls(app, mcp_url, api_url, rounds, upload, order="metric-first"):
    async with Client(mcp_url, timeout=180) as client:
        async def ask(label, name, args):
            with measure(label) as result:
                reply = await client.call_tool(name, args)
                body = json.loads(reply.content[0].text)
                if isinstance(body, dict) and body.get("error"):
                    raise RuntimeError(f"{name} returned an error: {body['error']}")
                result["sha256"] = digest(body)

        # metric-first: a live question, then the dashboard on the same events;
        # dashboard-first the other way round; quiet: the dashboard alone.
        if order == "metric-first":
            await ask("first live metric", "query_metric", GUIDE)
        build(app, "dashboard build")
        if order == "dashboard-first":
            await ask("first live metric", "query_metric", GUIDE)
        app.prebuilt.watched = True
        for n in range(rounds):
            for name, args in QUESTIONS.items():
                await ask(f"{n + 1} {name}", name, args)
            for page in ("chars", "char", "overview", "dungeons", "fights"):
                url = f"{api_url}/api/{page}?name={degraded.CHAR}"
                with measure(f"{n + 1} /api/{page}") as result, urlopen(url, timeout=60) as response:
                    result["sha256"] = digest(json.load(response))

            await ask(f"{n + 1} head-slot options", "gear", {"options": True, "slot": "head"})

        if upload:
            upload()
            rebuilding = asyncio.create_task(asyncio.to_thread(build, app, "overlap rebuild"))
            try:
                while app.prebuilt.partial is None and not rebuilding.done():
                    await asyncio.sleep(.05)
                if app.prebuilt.partial is None:
                    raise RuntimeError("rebuild finished before the overlap calls")
                for name in ("character_summary", "kb_search", "play_sql"):
                    await ask(f"during rebuild {name}", name, QUESTIONS[name])
            finally:
                await rebuilding


def run(histories, rounds, overlap, order="metric-first"):
    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(time_machine.travel(degraded.now(), tick=False))
        loc = f"sqlite:{tmp}/events"
        state = f"{tmp}/state"
        stack.enter_context(patch.dict(os.environ, WOW_BUILD_WORKERS="0", WOW_ITEMS="off",
                                      ANALYSIS_STATE_DIR=state, WOW_STATE_DIR=state))
        rows = degraded.rows_for("full")
        store = eventstore.get(loc)
        with measure("fixture seed") as result:
            result["events"] = rebuild_perf.seed(store, rows, histories)
        position = next(r for r in reversed(rows) if r.get("char") == degraded.CHAR and r.get("kind") == "pos"
                        and r.get("feed") == "wow-recorder")
        del rows

        def upload():
            row = dict(position, source_id="rec:study:9000:1", _time=fmt_time(degraded.now() - timedelta(minutes=3)))
            with measure("one position ingest"):
                lines, bad = ingest.parse(json.dumps(row).encode())
                if bad or store.append(0, lines) != 1:
                    raise RuntimeError("fixture upload failed")

        with measure("app and listeners"):
            app = ui.App({"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "PORT": "0", "EVENTS_STORE": loc,
                          "DEFAULT_CHAR": degraded.CHAR, "MCP_AUTH": "none", "MCP_PORT": "0", "MODEL3D": "off",
                          "ANALYSIS_STATE_DIR": state, "HOME": tmp, "VM_URL": "", "WOW_ITEMS": "off"})
            app.prebuilt.lazy = False  # the whole set's build is what this measures (run_local runs the lazy one)
            server = stack.enter_context(ui.serve(app))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            listener = app.mcp.start()
            stack.callback(listener.stop)
        url = f"http://127.0.0.1:{server.server_port}"
        asyncio.run(calls(app, listener.url, url, rounds, upload if overlap else None, order))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--histories", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--overlap", action="store_true", help="read from the service during a one-event rebuild")
    parser.add_argument("--order", choices=["metric-first", "dashboard-first", "quiet"], default="metric-first",
                        help="the first live metric before the dashboard build, after it, or none")
    args = parser.parse_args()
    if min(args.histories, args.rounds) < 1:
        parser.error("histories and rounds must be positive")
    run(args.histories, args.rounds, args.overlap, args.order)
