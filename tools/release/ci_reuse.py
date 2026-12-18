#!/usr/bin/env python3
"""Whether ci.yml already ran in full, and green, on the commit a release
starts from (release.yml's `reuse` job, sam-dumont/wow-mcp#751).

A release used to call ci.yml in full on the commit main's own push run was
testing at the same moment. Now it reuses a run of ci.yml on that commit
(its push to main, or a manual run) when that run tested the whole suite:
its `changes` job ran the step FULL_STEP (ci.yml runs it when the scope says
everything runs), and every job a full run starts passed. A scoped run
proves less than the release's own full run, so it is never reused.

Writes `green=true` (reuse it) or `green=false` (release.yml calls ci.yml
itself) to GITHUB_OUTPUT. A full run that failed on this commit stops the release: the same
tree would fail again. A run still going is waited for.

    uv run --no-project python tools/release/ci_reuse.py --sha <commit>
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

FULL_STEP = "the whole suite runs"
# Every job a full push or manual run starts and must pass, beside each
# pytest part. `browser` (pull requests and pushes) is in `test`'s verdict;
# release.yml runs its own.
NEEDED = ("changes", "test", "audit", "windows", "image", "logsql")
FAILED = {"failure", "timed_out"}


def verdict(jobs: list[dict]) -> str:
    """One run's latest jobs: green, red, pending, or unusable (scoped,
    cancelled, or missing a job a full run has)."""
    by = {j["name"]: j for j in jobs}
    changes = by.get("changes")
    if changes is None or changes["status"] != "completed":
        return "pending"
    if changes["conclusion"] != "success":
        return "red" if changes["conclusion"] in FAILED else "unusable"
    step = next((s for s in changes.get("steps") or [] if s["name"] == FULL_STEP), None)
    if step is None or step.get("conclusion") != "success":
        return "unusable"
    if any(j["status"] != "completed" for j in jobs):
        return "pending"
    parts = [j for j in jobs if j["name"].startswith("pytest (")]
    needed = [by.get(n) for n in NEEDED]
    if not parts or None in needed:
        return "unusable"
    conclusions = {j["conclusion"] for j in [*needed, *parts]}
    if conclusions & FAILED:
        return "red"
    return "green" if conclusions == {"success"} else "unusable"


def decide(verdicts: list[str]) -> str | None:
    """green, red or none (run ci.yml here) once every run has a verdict; None while one is pending."""
    if "green" in verdicts:
        return "green"
    if "red" in verdicts:
        return "red"
    return None if "pending" in verdicts else "none"


def gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def runs(repo: str, sha: str) -> list[dict]:
    """ci.yml's push and manual runs on SHA, newest first."""
    found = gh(f"repos/{repo}/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=50")["workflow_runs"]
    return [r for r in found if r["head_sha"] == sha and r["event"] in ("push", "workflow_dispatch")]


def jobs(repo: str, run_id: int) -> list[dict]:
    return gh(f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")["jobs"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    # Main's push run is made with the push: a release pressed at once may
    # look before it exists. A full run takes about 15 minutes.
    ap.add_argument("--appear", type=int, default=120, help="seconds to wait for a first run")
    ap.add_argument("--wait", type=int, default=40 * 60, help="seconds to wait for a run to finish")
    ap.add_argument("--every", type=int, default=30)
    a = ap.parse_args(argv)
    start = time.monotonic()
    while True:
        found = runs(a.repo, a.sha)
        verdicts = [(r, verdict(jobs(a.repo, r["id"]))) for r in found]
        result = decide([v for _, v in verdicts])
        for r, v in verdicts:
            print(f"{r['html_url']} ({r['event']}): {v}")
        waited = time.monotonic() - start
        if (result is None and waited < a.wait) or (not found and waited < a.appear):
            time.sleep(a.every)
            continue
        if result == "red":
            url = next(r["html_url"] for r, v in verdicts if v == "red")
            print(f"::error::ci.yml ran in full on {a.sha[:12]} and failed: {url}. Fix main, then release again.")
            return 1
        if result == "green":
            url = next(r["html_url"] for r, v in verdicts if v == "green")
            print(f"ci.yml passed in full on {a.sha[:12]}: {url}. The release reuses it.")
        else:
            print(f"No full green ci.yml run on {a.sha[:12]}: the release runs it.")
        line = f"green={'true' if result == 'green' else 'false'}"
        print(line)
        if sink := os.environ.get("GITHUB_OUTPUT"):
            with open(sink, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as f:
                line = next((r["html_url"] for r, v in verdicts if v == "green"), "")
                f.write(f"ci.yml on `{a.sha[:12]}`: reused {line}\n" if line else
                        f"ci.yml on `{a.sha[:12]}`: no full green run to reuse, the release runs it\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())
