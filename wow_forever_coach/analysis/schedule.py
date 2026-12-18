"""The nightly recheck: when it is due, the refresh policy shown with the answer, and the pass
over every person on the server, each in a child process with a time cap.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime

from wow_forever_coach import timebounds as tb
from wow_forever_coach.analysis import statefiles

SCHEDULE_FILE = "recheck.json"


def due(env: dict, last_at: str | None, now: datetime | None = None) -> bool:
    """Nightly: once a local day, from ANALYSIS_HOUR on (local time, WOW_TIMEZONE);
    never run before: at once."""
    from .prep.base import TZ

    now = tb.local(now or datetime.now(UTC), TZ)
    if not last_at:
        return True
    last_day = tb.local_day(datetime.fromisoformat(last_at), TZ)
    return last_day < now.date() and now.hour >= int(env.get("ANALYSIS_HOUR", "4"))


# A person's recheck runs in its own child process, killed past this: one
# person's history can't hold the night up for everyone after them.
RECHECK_TIMEOUT_S = 1800


def refresh_policy(env: dict) -> dict:
    """How the kept findings stay current, for the page and play_analysis:
    when the deterministic recheck runs, what it does, and when it last ran
    for this person (their state folder's recheck.json)."""
    from .prep.base import TZ

    hour = int(env.get("ANALYSIS_HOUR", "4"))
    last = {}
    d = statefiles.state_dir(env)
    if d is not None:
        with contextlib.suppress(OSError, ValueError):
            last = json.loads((d / SCHEDULE_FILE).read_text(encoding="utf-8"))
    return {"recheck": "nightly", "hour": hour, "timezone": str(getattr(TZ, "key", TZ)),
            "how": (f"Every night from {hour:02d}:00 ({getattr(TZ, 'key', TZ)}), once new play has arrived, each "
                    "kept finding's query runs again on the latest data, without a model, and its text is "
                    "rendered again from the result. A finding marked to revalidate isn't rechecked: the next "
                    "analysis judges it again, and retires it when it ends without proposing it again."),
            "last_recheck": last.get("at") if isinstance(last, dict) else None}


def _child_recheck(env: dict) -> int:
    """`wow-forever-coach analyse` for one person, in a child process with their
    environment and a time cap. No model runs there (runner.main)."""
    try:
        p = subprocess.run([sys.executable, "-m", "wow_forever_coach", "analyse"], env={**os.environ, **env},
                           timeout=RECHECK_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        statefiles.log(f"recheck stopped after {RECHECK_TIMEOUT_S} s")
        return -9
    return p.returncode


def recheck_pass(targets, run_one=None, now: datetime | None = None) -> list[dict]:
    """One look at every person (`targets`: [(env, newest_event)], the owner
    first), one after another: a person whose recheck is due (once a local
    day, from ANALYSIS_HOUR) and who has played since their last one is
    rechecked by `run_one(env)` (default: a child process, _child_recheck),
    and their own recheck.json records it, failed or not. A person with no
    kept analysis (and no DEFAULT_CHAR) is skipped. Returns what ran.
    The friends' were never rechecked before 2026-11-22: the schedule ran on
    the owner's environment only (external review, 2026-11-22)."""
    run_one = run_one or _child_recheck
    ran = []
    for env, newest_event in targets:
        d = statefiles.state_dir(env)
        if d is None:
            continue
        mark = d / SCHEDULE_FILE
        try:
            last = {}
            with contextlib.suppress(OSError, ValueError):
                last = json.loads(mark.read_text(encoding="utf-8"))
            if not due(env, last.get("at"), now):
                continue
            if not statefiles.characters(env) and not (env.get("DEFAULT_CHAR") or "").strip():
                continue
            newest = newest_event() if last and newest_event is not None else None
            if last and not (newest and newest > last.get("at", "")):
                continue
            statefiles.log(f"starting the nightly recheck in {d}")
            code = run_one(env)
            statefiles.log(f"recheck ended ({code}) in {d}")
            # Failed or not, the day is done: no retry loop.
            d.mkdir(parents=True, exist_ok=True)
            mark.write_text(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), "exit": code}),
                            encoding="utf-8")
            ran.append({"state": str(d), "exit": code})
        except Exception as e:  # noqa: BLE001 - one person's failure never stops the others
            statefiles.log(f"schedule: {d}: {e!r}")
    return ran


def start_schedule(targets) -> threading.Thread | None:
    """A daemon thread in the full view: every 10 minutes, recheck_pass over
    `targets()`, every person the server holds (the owner first), one at a
    time. None when the analysis is off for the first of them (the owner,
    or the only person)."""
    first = next(iter(targets()), None)
    if first is None or statefiles.state_dir(first[0]) is None:
        return None

    def loop():
        time.sleep(120)
        while True:
            try:
                recheck_pass(targets())
            except Exception as e:  # noqa: BLE001 - the UI must stay up
                statefiles.log(f"schedule: {e!r}")
            time.sleep(600)

    t = threading.Thread(target=loop, name="analysis", daemon=True)
    t.start()
    return t
