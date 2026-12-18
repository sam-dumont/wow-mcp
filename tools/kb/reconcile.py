"""What earlier refresh runs left open, brought up to date: the first job of
every run, whatever its mode, before the run does its own work.

    uv run python tools/kb/reconcile.py --prs       # rebase the open PRs, say which wait
    uv run python tools/kb/reconcile.py --settle    # stay with the PRs, close what main settled

Needs GH_TOKEN (the App's: pull requests and issues write). It runs no
upstream code: since 2026-12-01 nothing here makes the watch's change again
(that ran Polestar's code in the job that holds the App's key); the next
watch run's build job does, from main (docs/kb.md, "Two jobs, two trust
levels").

Why (2026-11-25): a run only ever looked at its own mode's PR and issues, and
only the run that opened a PR could make it again. sam-dumont/wow-mcp#249 (watch) went
CONFLICTING after its run's 45 minutes with it ran out, and sat there until a
person rebased it: the next watch run was a day away. sam-dumont/wow-mcp#212 (addons) and sam-dumont/wow-mcp#171
(a refused review) stayed open a day after their PRs merged, waiting for "the
next run of that mode that merges".

1. `--prs`: every open PR of the job (label kb-watch, a `kb-*` branch of this
   repository); GitHub's auto-merge is turned off where an older run armed it
   (only land.shepherd merges, once every check on the head is green):
   - a PR with a commit a person pushed: left alone, for that person (any
     mode: the job never merges or pushes over a person's work);
   - labelled kb-refused, a check failed, or DIRTY: the next run of its mode
     replaces it (land.py closes it and opens its own from the current main);
     nothing waits for a person;
   - BEHIND: rebased on main (`gh pr update-branch --rebase`).
2. `--settle`: the job stays with every open PR until it merges (land.py
   shepherd, one deadline for all), then closes every open kb-watch issue
   whose condition holds on main, with a one-line why:
   - a change kind's (client-build, polestar, addons, foreverdb, official):
     main's watch.json knows each value of the issue's table, or moved past it;
   - `refused-<mode>`: the PR it names merged, or one of that mode merged
     since the issue last changed, and none of that mode is open;
   - `budget`: always: the KB has no size budget since sam-dumont/wow-mcp#493, so a budget
     issue left open is closed.
   The sweep's issue stays the sweep's: its condition needs every cited page
   fetched.
   Never red for what an earlier run left (2026-12-05: one refused sweep PR,
   sam-dumont/wow-mcp#488, and a person's commits on sam-dumont/wow-mcp#484 turned every run red for days,
   "Waits for a person or the next run"): a PR the next run of its mode
   replaces is a warning, a person's PR a notice. A run is red for its own
   PR only (land.py).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import land  # noqa: E402
import watch  # noqa: E402

import web  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
LABEL = "kb-watch"
REMAKE = "kb-watch"  # the only branch whose change is deterministic (the versions lane)
STATE = "watch.json"  # the KB document (wow_forever_coach.kb.api)
ROW = re.compile(r"^\| (.+?) \| `(.*)` \| `(.*)` \| .*\|$", re.M)
# Kinds whose values are release numbers: a later one on main settles the issue.
VERSIONED = {"client-build", "polestar", "addons"}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def state_at(ref: str) -> dict:
    """watch.json as the KB held it at a git ref (web.kb_at)."""
    from wow_forever_coach.kb import api  # noqa: PLC0415

    with web.kb_at(ref):
        return api.document(STATE)


# ------------------------------------------------------------------ 1. the open PRs


class Live:
    """The PR and issue calls, through gh (GH_TOKEN, GH_REPO)."""

    def prs(self) -> list[dict]:
        out = json.loads(land.gh("pr", "list", "--state", "open", "--label", LABEL, "--limit", "50", "--json",
                                 "number,headRefName,isCrossRepository,labels,title").stdout or "[]")
        return [p for p in out if p["headRefName"].startswith("kb-") and not p.get("isCrossRepository")]

    def view(self, n: int) -> dict:
        v = land.pr_view(n)
        if v.get("mergeStateStatus") == "UNKNOWN":
            v["mergeStateStatus"] = land.merge_state(n)
        return v

    def update(self, n: int) -> None:
        land.update_branch(n)

    def merge(self, n: int, sha: str) -> tuple[bool, str]:
        return land.merge_now(n, sha)

    def disarm(self, n: int) -> None:
        land.disarm(n)

    def foreign(self, n: int) -> list[str]:
        return land.foreign_commits(n)

    def pr_state(self, n: int) -> str:
        return json.loads(land.gh("pr", "view", str(n), "--json", "state").stdout)["state"]

    def merged_since(self, branch: str, since: str) -> int | None:
        out = json.loads(land.gh("pr", "list", "--head", branch, "--state", "merged", "--limit", "20", "--json",
                                 "number,mergedAt,isCrossRepository").stdout or "[]")
        return next((p["number"] for p in out if p.get("isCrossRepository") is False
                     and (p.get("mergedAt") or "") > since), None)

    def issues(self) -> list[dict]:
        return json.loads(land.gh("issue", "list", "--state", "open", "--label", LABEL, "--limit", "100", "--json",
                                  "number,body,updatedAt").stdout or "[]")

    def close(self, n: int, why: str) -> None:
        land.gh("issue", "close", str(n), "--comment", why)


def refused(p: dict) -> bool:
    return any(lb.get("name") == land.REFUSED for lb in p.get("labels") or [])


REBUILT = ("the next watch run makes it again from the current main (its issue \"KB watch: the update is stopped\" "
           "says why it stopped)")


def replaced(branch: str) -> str:
    if branch == REMAKE:
        return REBUILT
    mode = land.branch_mode(branch)
    return f"the next {mode} run closes it and opens its own from the current main (issue \"KB {mode}: a change " \
           "wasn't merged\" says why)"


PERSON = "has commits a person pushed"


def triage(gh, required: set[str]) -> dict:
    """{'waiting': [why, one per PR this run leaves open]}.

    No PR is left to a person unless a person pushed to it: refused, red or
    conflicting, the next run of its mode replaces it with its own from the
    current main (2026-11-30: sam-dumont/wow-mcp#430 waited all day labelled kb-refused, "a
    person merges or closes it", after main had fixed the cause; 2026-12-05:
    sam-dumont/wow-mcp#488 the same for days)."""
    waiting = []
    for p in gh.prs():
        n, branch = p["number"], p["headRefName"]
        if mine := gh.foreign(n):
            waiting.append(f"PR #{n} ({branch}) {PERSON} ({', '.join(mine[:5])}): the job leaves "
                           "it alone for them and pushes its own changes to a new branch")
            continue
        if refused(p):
            waiting.append(f"PR #{n} ({branch}) is labelled {land.REFUSED}: {replaced(branch)}")
            continue
        v = gh.view(n)
        if v.get("state") != "OPEN":
            continue
        if v.get("autoMergeRequest"):
            gh.disarm(n)  # only land.shepherd merges, once every check is green
        got, which = land.verdict(v, required)
        if got == "red":
            names = ", ".join(c.get("name") or "?" for c in which[:6])
            waiting.append(f"PR #{n} ({branch}): checks failed: {names}; {replaced(branch)}")
            continue
        state = v.get("mergeStateStatus")
        if state == "BEHIND":
            gh.update(n)
        elif state == "DIRTY":
            waiting.append(f"PR #{n} ({branch}) conflicts with main: {replaced(branch)}")
    return {"waiting": waiting}


# ------------------------------------------------------------------ 2. issues main settled


def change_settled(kind: str, body: str, main: dict) -> str | None:
    """Why a change kind's issue is settled on main (watch.known(main)), or None."""
    rows = ROW.findall(body)
    if not rows:
        return None
    have = main.get(kind) or {}
    said = []
    for key, old, new in rows:
        cur = have.get(key)
        if cur is None or str(cur) == old or (kind in VERSIONED and watch.older(str(cur), new)):
            return None
        said.append(f"{key} `{cur}`")
    return f"`{STATE}` on main knows {', '.join(said)}, at or past this issue's."


def refused_settled(kind: str, issue: dict, gh, open_branches: set[str]) -> str | None:
    mode = kind.removeprefix("refused-")
    mode = "review" if mode == "meta" else mode
    branch = f"kb-{mode}"
    if any(land.branch_mode(b) == mode for b in open_branches):
        return None
    m = re.search(r"PR #(\d+)", issue.get("body") or "")
    if m and gh.pr_state(int(m.group(1))) == "MERGED":
        return f"PR #{m.group(1)} merged and no {mode} PR is open."
    if n := gh.merged_since(branch, issue.get("updatedAt") or ""):
        return f"PR #{n} of the {mode} run merged since, and no {mode} PR is open."
    return None


def settled(issue: dict, gh, main: dict, open_branches: set[str]) -> str | None:
    """Why an open kb-watch issue's condition holds on main, or None (it stays)."""
    m = re.search(r"<!-- kb-watch:([\w-]+) -->", issue.get("body") or "")
    kind = m.group(1) if m else ""
    if kind in watch.TITLES:
        return change_settled(kind, issue["body"], main)
    if kind.startswith("refused-"):
        return refused_settled(kind, issue, gh, open_branches)
    if kind == "budget":
        return "the knowledge base has no size budget any more (sam-dumont/wow-mcp#493)."
    return None


def close_settled(gh, main_state: dict, open_branches: set[str]) -> list[str]:
    done = []
    for issue in gh.issues():
        why = settled(issue, gh, watch.known(main_state), open_branches)
        if why:
            gh.close(issue["number"], f"Closed by the refresh job ({watch.run_link()}): {why}")
            done.append(f"#{issue['number']}: {why}")
    return done


def settle(gh, required: set[str], main_state, deadline_s: int = land.SHEPHERD_S,
           sleep=time.sleep, now=time.monotonic) -> list[str]:
    """Stay with each open PR until it merges, then close what main settled.
    `main_state`: a callable, read once the PRs are done. What still waits."""
    end = now() + deadline_s
    waiting, open_branches = [], set()
    for p in gh.prs():
        n, branch = p["number"], p["headRefName"]
        if who := gh.foreign(n):
            outcome, detail = "held", f"PR #{n} {PERSON} ({', '.join(who[:5])}): left to them"
        elif refused(p):
            outcome, detail = "refused", f"PR #{n} is labelled {land.REFUSED}: {replaced(branch)}"
        else:
            outcome, detail = land.shepherd(n, required, deadline_s=max(0, int(end - now())), view=gh.view,
                                            update=gh.update, merge=gh.merge, disarm=gh.disarm, sleep=sleep,
                                            now=now)
        if outcome != "merged":
            open_branches.add(branch)
            waiting.append(f"{branch}: {detail}" + ("" if outcome in ("held", "refused") else f"; {replaced(branch)}"))
    for line in close_settled(gh, main_state(), open_branches):
        print(f"closed {line}")
    return waiting


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--prs", action="store_true", help="rebase the open PRs, say which wait")
    g.add_argument("--settle", action="store_true", help="stay with the open PRs, close the settled issues")
    a = ap.parse_args(argv)
    gh = Live()
    if a.prs:
        got = triage(gh, land.required_checks())
        print(json.dumps(got, indent=1))
        return 0

    def main_state() -> dict:
        git("fetch", "-q", "origin", "main")
        return state_at("origin/main")

    waiting = settle(gh, land.required_checks(), main_state)
    for w in waiting:
        # Never red: nothing here blocks a run (module doc). A person's PR is theirs; the rest is replaced.
        level = "notice" if PERSON in w else "warning"
        print(f"::{level}::Left open: {' '.join(w.split())[:400]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
