"""Local replay: uv run python -m tools.loadtest.rebuild_perf [uploads|prices].

Uploads time Prebuilt.check after seeding the full fixture, then after each
of four one-position uploads. Prices time the planner starting from an
already-read auction house (5,000 items x 30 days). Run each case in a fresh
process per revision. Compare the output hashes as well as the wall times.
"""

import argparse
import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import time_machine

from tests import degraded
from wowstats import ahshared, eventstore, ingest, ui
from wowstats.logsql import fmt_time
from wowstats.plan import facts


def report(label: str, elapsed: float, answer: dict) -> None:
    digest = hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()
    print(f"{label}: {elapsed:.3f}s, {len(answer)} results, sha256 {digest}", flush=True)


def uploads() -> None:
    os.environ.update(WOW_BUILD_WORKERS="0", WOW_ITEMS="off")
    threading.current_thread().name = "prebuilt"
    rows = degraded.rows_for("full")
    now = degraded.now()
    template = next(r for r in reversed(rows) if r.get("char") == degraded.CHAR and
                    r.get("feed") == "wow-recorder" and r.get("kind") == "pos")
    with tempfile.TemporaryDirectory() as tmp, time_machine.travel(now, tick=False):
        loc = f"sqlite:{tmp}/events"
        store = eventstore.get(loc)
        store.append(0, rows)
        app = ui.App({"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "EVENTS_STORE": loc,
                      "VM_URL": "", "MODEL3D": "off", "DEFAULT_CHAR": degraded.CHAR, "HOME": tmp,
                      "ANALYSIS_STATE_DIR": f"{tmp}/state", "WOW_ITEMS": "off"})
        for i in range(5):
            if i:
                event = dict(template, source_id=f"rec:study:9000:{i}", _time=fmt_time(now - timedelta(minutes=4 - i)))
                lines, bad = ingest.parse(json.dumps(event).encode())
                if bad or store.append(0, lines) != 1:
                    raise RuntimeError(f"fixture upload {i} failed")
            start = time.perf_counter()
            why = app.prebuilt.check()
            elapsed = time.perf_counter() - start
            if not why or not app.prebuilt.answers or app.prebuilt.failed:
                raise RuntimeError(f"incomplete build: {why}, {app.prebuilt.failed}")
            report(f"{i} {why}", elapsed, app.prebuilt.answers)


def prices() -> None:
    rows = []
    for day in range(30):
        t = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=day)
        stamp = t.isoformat()
        for i in range(1, 5001):
            rows.append({"item_key": str(i), "item_id": str(i), "scan_day": stamp[:10], "name": f"Item {i}",
                         "lo": str(i + len(stamp) + t.day), "hi": str(i + 5000), "t": stamp,
                         "ruleset": "", "faction": ""})
    rows = ahshared.compact(rows)
    with patch.object(ahshared, "price_rows", return_value=rows):
        for i in range(4):
            start = time.perf_counter()
            answer = facts.prices(None)
            report(f"price read {i}", time.perf_counter() - start, answer)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["uploads", "prices"], default="uploads", nargs="?")
    if parser.parse_args().case == "uploads":
        uploads()
    else:
        prices()
