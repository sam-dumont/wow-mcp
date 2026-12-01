"""The refresh job's last step: the change becomes a PR, merged on its own
when the gates passed (tools/kb/gates.py), left open with the reasons when
they refused (owner, 2026-11-20: "the goal is automated refreshes").

    uv run python tools/kb/land.py --mode watch --branch kb-watch --base <sha> \
        --title "..." --body-file body.md --gates gates.json [--kinds "official polestar"]
    uv run python tools/kb/land.py --check-open --branch kb-watch   # an earlier run's PR still open?

What earlier runs left open (their PRs, their issues) is not this script's:
every run starts with tools/kb/reconcile.py, whatever its mode.

Needs GH_TOKEN (contents, pull requests and issues write); it runs no model
and reads no page. In order:

0. `--stopped`: tools/kb/apply.py refused the build job's candidate. Nothing
   is pushed; the stop is kept (outcome `candidate`).
1. Nothing committed since `--base`: nothing to land.
2. main moved since the run started: rebase on it and run the gates again
   (a subprocess without the token), so what merges is what was tested. A
   conflict refuses, except with `--regen` (watch mode: the versions lane is
   deterministic): the outcome is then `moved`, nothing is pushed, and the
   next watch run makes the change again from main (`--last` makes `moved`
   red; since 2026-12-01 nothing makes it again in the job with the key).
   2026-11-22: #140, Polestar v0.4.2.2, was refused because semantic wave 1
   had regenerated the same plan inputs meanwhile; Polestar's numbers are
   never a reason to refuse.
3. Push the branch (one per mode, force-pushed), open or edit its PR, the
   gates' verdict in the body.
4. Gates passed: the job stays with the PR (`shepherd`) and merges it
   itself, `gh pr merge --squash --match-head-commit <sha>`, once every
   check run, commit status and workflow run on that head has read
   completed and green on two polls in a row (a skip only for SKIPS) and
   the head's files are still on tools/kb/allowed.py's list. Never GitHub's
   auto-merge, which waits for the required checks only: `build` (the demo
   pages) isn't one, and on 2026-12-01 a merge with it pending broke main.
   Main's ruleset wants the branch up to date with main, so each time main
   moves the PR goes BEHIND and is rebased on it (`gh pr update-branch
   --rebase`, with the App's token, so its checks run again). Refused or
   red: in watch mode one issue (STOP_TITLE) says why and what a person
   decides; the kinds point at it (PR_STOP) instead of carrying a copy, and
   the next watch run rebuilds the PR from main (`--check-open` never holds
   it back), so a cause fixed on main heals it. With `--regen`, a PR that
   went DIRTY (main moved and conflicts) is `moved` too: made again and
   force-pushed. A watch PR a person pushed to is left alone (`held`).
   An empty rebuild with an open PR means main already holds the update:
   the PR and its issue are closed.
   The rebase and its gates run as their own step before the token is
   minted (`--rebase-out`, then `--prepared` on the landing step).
   2026-11-24 and 11-25: the push and the issues after a rebase failed on
   an expired token.
5. The step ends red unless the PR merged (or there was nothing to land): a
   refusal, a failed check, a conflict, or no merge within
   SHEPHERD_S. The lab's scheduler waits for the run and reports a red one
   (its CronJob fails: CronJobNotSucceeding). Before 2026-11-22 a red PR
   left the run green and nobody saw it (#99).
6. An earlier run's PR still open (this run then committed nothing): nothing
   to land here. The run's reconcile job already stayed with it, made it
   again if it conflicted, and is red if it still waits.
7. What the issues need: in watch mode, `--why-out` ({kind: why it isn't
   merged}) and `--state-out` (the watch.json the issues compare with: the
   merged one, else the base's), for `tools/kb/watch.py --github`; in the
   other modes, one issue per mode (label kb-watch), opened on a refusal and
   closed by the next run that merges.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import web  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
LABEL = "kb-watch"
REFUSED = "kb-refused"
WATCH_BRANCH = "kb-watch"  # the only branch whose change is deterministic (tools/kb/versions.sh)
BOT_EMAIL = "41898+github-actions[bot]@users.noreply.github.com"  # the job's commits (kb-refresh.yaml)
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN")
# How long the job waits for its PR to merge: main's checks take about 6
# minutes, plus a rebase or two when main moves meanwhile.
SHEPHERD_S = 45 * 60
POLL_S = 60
# GitHub allows 60 anonymous calls an hour per address. When the token can't read the checks (the App
# has no checks or actions permission) each poll makes about 3 anonymous calls, so poll every 5
# minutes: about 40 an hour, and the run can still read its checks to the end.
ANON_POLL_S = 5 * 60
ANON = {"used": False}
SAFE = re.compile(r"[^\w ()/.:-]")  # a check name in an issue: no markup


def sh(*cmd: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=check, env=env)


def git(*args: str, check: bool = True) -> str:
    return sh("git", *args, check=check).stdout.strip()


def gh(*args: str, check: bool = True, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], cwd=ROOT, capture_output=True, text=True, check=check, input=stdin)


def open_pr(branch: str) -> int | None:
    # --head matches a branch name in any fork too: only a PR from this repository's own branch,
    # which only someone with write access can push, is the job's.
    out = json.loads(gh("pr", "list", "--head", branch, "--state", "open", "--json",
                        "number,isCrossRepository").stdout or "[]")
    return next((p["number"] for p in out if p.get("isCrossRepository") is False), None)


def regate(base: str, out: str, md: str) -> dict:
    """The gates again, after a rebase, without the token in reach."""
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
    # --no-tests: the PR's own CI runs the suite, and shepherd merges only when it is green.
    sh("uv", "run", "--frozen", "python", "tools/kb/gates.py", "--base", base, "--no-tests", "--out", out,
       "--markdown", md, check=False, env=env)
    return json.loads(Path(out).read_text(encoding="utf-8"))


def rebase(base: str) -> dict:
    """Step 2 on its own, no token needed (the public repository's main is
    read anonymously): {"state": "same" | "rebased" | "conflict", "main": sha,
    and for "rebased" the gates' files}. A conflict leaves the tree as it was."""
    if not git("rev-list", f"{base}..HEAD"):
        return {"state": "same", "main": base}
    git("fetch", "-q", "origin", "main")
    main_now = git("rev-parse", "origin/main")
    if main_now == git("rev-parse", base):
        return {"state": "same", "main": main_now}
    r = sh("git", "rebase", "origin/main", check=False)
    if r.returncode:
        sh("git", "rebase", "--abort", check=False)
        return {"state": "conflict", "main": main_now}
    out = os.environ.get("RUNNER_TEMP", "/tmp") + "/gates-rebased.json"
    md = out.replace(".json", ".md")
    regate(main_now, out, md)
    return {"state": "rebased", "main": main_now, "gates": out, "gates_md": md}


def merge_state(n: int, tries: int = 12) -> str:
    """The PR's mergeStateStatus once GitHub has computed it (UNKNOWN first)."""
    state = "UNKNOWN"
    for _ in range(tries):
        state = json.loads(gh("pr", "view", str(n), "--json", "mergeStateStatus").stdout)["mergeStateStatus"]
        if state != "UNKNOWN":
            break
        time.sleep(5)
    return state


def required_checks() -> set[str]:
    """The checks main's rules require (empty when they can't be read)."""
    r = gh("api", f"repos/{web.repo()}/rules/branches/main", check=False)
    try:
        rules = json.loads(r.stdout or "[]")
    except ValueError:
        return set()
    return {c["context"] for x in rules if x.get("type") == "required_status_checks"
            for c in (x.get("parameters") or {}).get("required_status_checks") or []}


def _get(path: str) -> dict | None:
    """A GET on GitHub's REST API: with GH_TOKEN, else anonymously (the
    repository is public, and the App's token may lack the checks or
    actions permission). None when neither answers."""
    r = gh("api", path, check=False)
    if r.returncode == 0:
        try:
            return json.loads(r.stdout)
        except ValueError:
            pass
    ANON["used"] = True
    try:
        with urllib.request.urlopen(urllib.request.Request(  # noqa: S310 (a fixed https host)
                f"https://api.github.com/{path}", headers={"Accept": "application/vnd.github+json",
                                                          "User-Agent": "kb-refresh"}), timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def head_checks(sha: str) -> tuple[list[dict] | None, list[dict] | None]:
    """Every check run and commit status on `sha`, and every workflow run
    for it: ([{name, status, conclusion, url}], [{name, status, conclusion,
    url}]); None for a list that couldn't be read."""
    repo = web.repo()
    checks: list[dict] | None = []
    page = 1
    while checks is not None:
        got = _get(f"repos/{repo}/commits/{sha}/check-runs?per_page=100&page={page}")
        if got is None:
            checks = None
            break
        checks += [{"name": c.get("name") or "?", "status": c.get("status") or "", "conclusion": c.get("conclusion")
                    or "", "url": c.get("html_url") or ""} for c in got.get("check_runs") or []]
        if len(checks) >= (got.get("total_count") or 0) or not got.get("check_runs"):
            break
        page += 1
    status = _get(f"repos/{repo}/commits/{sha}/status")
    if checks is not None and status is not None:
        for s in status.get("statuses") or []:
            done = s.get("state") != "pending"
            checks.append({"name": s.get("context") or "?", "status": "completed" if done else "in_progress",
                           "conclusion": s.get("state") if done else "", "url": s.get("target_url") or ""})
    elif status is None:
        checks = None
    got = _get(f"repos/{repo}/actions/runs?head_sha={sha}&per_page=100")
    runs = None if got is None else [
        {"name": r.get("name") or "?", "status": r.get("status") or "", "conclusion": r.get("conclusion") or "",
         "url": r.get("html_url") or ""} for r in got.get("workflow_runs") or []]
    return checks, runs


def pr_view(n: int) -> dict:
    """The PR's state, merge state, auto-merge, head commit, and every check
    and workflow run on that commit (head_checks)."""
    v = json.loads(gh("pr", "view", str(n), "--json", "state,mergeStateStatus,autoMergeRequest,headRefOid").stdout)
    v["checks"], v["runs"] = head_checks(v["headRefOid"]) if v.get("headRefOid") else (None, None)
    return v


def update_branch(n: int) -> None:
    gh("pr", "update-branch", str(n), "--rebase", check=False)


def head_paths(sha: str) -> list[str]:
    """tools/kb/allowed.py on what the PR's head `sha` changes against main:
    the last look before a merge, at the very commit that merges (GitHub's
    rebase of the branch made it, not the run)."""
    import allowed

    fetched = sh("git", "fetch", "-q", "origin", "main", sha, check=False).returncode == 0
    base = git("merge-base", "origin/main", sha, check=False) if fetched else ""
    if not base:
        return ["paths: the PR's head couldn't be fetched to check its files"]
    return allowed.problems(base, sha)


def merge_now(n: int, sha: str) -> tuple[bool, str]:
    """Squash-merge PR `n` if its head is still `sha` and every file it
    changes is on tools/kb/allowed.py's list: (merged, why it must not).
    No auto-merge: GitHub's waits for the required checks only, and `build`,
    the demo pages, isn't one (2026-12-01 a merge with it pending broke main)."""
    if bad := head_paths(sha):
        return False, "; ".join(bad)
    return gh("pr", "merge", str(n), "--squash", "--match-head-commit", sha, check=False).returncode == 0, ""


def disarm(n: int) -> None:
    """Turn GitHub's auto-merge off: only merge_now merges (an older run armed it)."""
    gh("pr", "merge", str(n), "--disable-auto", check=False)


# Checks that skip on a pull request by design (the deploy and image jobs
# for main and forks). Any other skipped check stops the merge.
SKIPS = {"deploy", "live-check", "image-fork"}
DONE_OK = {"success", "neutral"}
RUN_OK = {"success", "skipped", "neutral"}


def verdict(v: dict, required: set[str]) -> tuple[str, list[dict]]:
    """('green' | 'pending' | 'red', the checks that make it so) for a PR
    view: green only when every check and workflow run on the head is
    completed and successful (a skip only for SKIPS), every required check
    is among them, and at least one of each was read."""
    checks, runs = v.get("checks"), v.get("runs")
    if checks is None or runs is None:
        return "pending", [{"name": "the head's checks couldn't be read", "url": ""}]
    red = [c for c in checks if (c.get("status") or "").lower() == "completed"
           and (c.get("conclusion") or "").lower() not in DONE_OK
           and not ((c.get("conclusion") or "").lower() == "skipped" and c.get("name") in SKIPS)]
    red += [{**r, "name": f"workflow {r.get('name')}"} for r in runs
            if (r.get("status") or "").lower() == "completed" and (r.get("conclusion") or "").lower() not in RUN_OK]
    if red:
        return "red", red
    waiting = [c for c in [*checks, *runs] if (c.get("status") or "").lower() != "completed"]
    names = {c.get("name") for c in checks}
    waiting += [{"name": f"{r} (not started)", "url": ""} for r in sorted(required - names)]
    if waiting or not checks or not runs:
        return "pending", waiting
    return "green", []


def failed_tests(checks: list[dict]) -> list[str]:
    """The tests a red check's log names (`FAILED tests/...`), when the log
    can be read with GH_TOKEN; [] otherwise (the check's link says where)."""
    out = []
    for c in checks:
        m = re.search(r"/job/(\d+)", c.get("url") or "")
        if not m:
            continue
        r = gh("api", f"repos/{web.repo()}/actions/jobs/{m.group(1)}/logs", check=False)
        for line in (r.stdout or "").splitlines() if r.returncode == 0 else []:
            if t := re.search(r"\b(?:FAILED|ERROR) (tests/\S+)", line):
                name = re.sub(r"[^\w./:\[\]=-]", "", t.group(1))[:200]
                if name not in out:
                    out.append(name)
    return out[:15]


def red_detail(n: int, red: list[dict]) -> str:
    names = ", ".join(f"`{SAFE.sub('', c.get('name') or '?')}`" + (f" ({c['url']})" if c.get("url") else "")
                      for c in red[:8])
    tests = failed_tests(red)
    return (f"PR #{n}: check failed: {names}"
            + (f"; failing tests: {', '.join(f'`{t}`' for t in tests)}" if tests else ""))


def shepherd(n: int, required: set[str], deadline_s: int = SHEPHERD_S, poll_s: int = POLL_S, view=pr_view,
             update=update_branch, merge=merge_now, sleep=time.sleep, now=time.monotonic,
             regen: bool = False, disarm=disarm) -> tuple[str, str]:
    """Stay with PR `n` until it merges: ('merged' | 'red' | 'stuck' | 'moved', why).
    It merges the PR itself, pinned to the head commit, once every check on
    that commit has read green on two polls in a row (a workflow that
    starts late shows up in between). `regen`: a conflict with main is
    `moved` (the change is made again), not red."""
    end = now() + deadline_s
    state, green_at = "UNKNOWN", None
    while True:
        v = view(n)
        if v["state"] == "MERGED":
            return "merged", ""
        if v["state"] == "CLOSED":
            return "red", f"PR #{n} was closed without merging"
        if v.get("autoMergeRequest"):
            disarm(n)
        state = v.get("mergeStateStatus") or "UNKNOWN"
        if state == "DIRTY":
            return ("moved" if regen else "red"), f"PR #{n} conflicts with main"
        sha = v.get("headRefOid") or ""
        got, which = verdict(v, required)
        if got == "red":
            return "red", red_detail(n, which)
        if state == "BEHIND":
            update(n)
            green_at = None
        elif got == "green" and green_at == sha:
            done, refused = merge(n, sha)
            if refused:
                return "red", f"PR #{n}: {refused}"
            if done and view(n)["state"] == "MERGED":
                return "merged", ""
        else:
            green_at = sha if got == "green" else None
        if now() >= end:
            left = ", ".join(SAFE.sub("", c.get("name") or "?") for c in which[:6]) or f"merge state {state}"
            return "stuck", f"PR #{n} didn't merge in {deadline_s // 60} minutes (waiting on: {left})"
        sleep(max(poll_s, ANON_POLL_S) if ANON["used"] else poll_s)


def exit_code(outcome: str, last: bool = True) -> int:
    """The step's status: red unless the PR merged or there was nothing to land,
    or main moved under it and the workflow makes it again (not the last try)."""
    return 0 if outcome in ("merged", "nothing") or (outcome == "moved" and not last) else 1


def why_text(outcome: str, n: int | None, detail: str, gates_md: str) -> str:
    pr = f"PR #{n}" if n else "The PR"
    if outcome == "refused":
        return f"{pr} is open, not merged: the gates refused it.\n\n{gates_md}"
    if outcome == "candidate":
        return ("The build job's update was refused by main's checks (tools/kb/apply.py) before anything was "
                f"pushed; {'PR #' + str(n) + ' is left as it was' if n else 'no PR'}.\n\n{gates_md}")
    if outcome == "moved":
        return (f"{pr} wasn't merged: main kept moving and the change still conflicted after it was made again "
                f"on it; the next watch run makes it again on the current main.")
    if outcome == "held":
        return f"{pr} wasn't touched: {detail}"
    return f"{pr} passed the gates but wasn't merged: {detail}"


# The watch's one issue for a stop of its PR (tools/kb/watch.py leaves the
# kinds' own issues to their own refusals: a licence, a contract, a format).
STOP_KIND = "refused-watch"
STOP_TITLE = "KB watch: the update is stopped"
# Written to --why-out for the kinds a PR-level stop holds back: watch.py
# then keeps no issue of their own for it (2026-11-26 and 12-01: one failing
# test was copied into two to four kind issues, each with a wrong "Next").
PR_STOP = "@pr-stop"

REBUILT = ("The watch rebuilds PR #{n} from main on every run, so once main (or the upstream release) no longer has "
           "the cause, the PR merges itself and this issue closes.")


def decide(outcome: str, n: int | None, refused: list[str]) -> str:
    """What a person decides or fixes, for a stop of the watch's PR."""
    if outcome == "held":
        return (f"A person pushed commits to the bot's branch `kb-watch` (PR #{n}), so the job no longer rewrites "
                f"it. Merge or close PR #{n} yourself; the next run then rebuilds the update from main.")
    if outcome in ("red",):
        return ("Read the failing test above. If it pins a value this update moved for a good reason (a drop rate, "
                "a kill count, a price, a pick), make it read the value from the data or assert an invariant, in a "
                "PR to main. If the update broke an answer, fix the exporter or the code that reads the data on "
                "main. Nothing to do on the PR itself.")
    if outcome in ("stuck", "moved"):
        return ("Nothing to decide yet: the checks or main kept moving. The next run tries again; read the PR if "
                "it repeats.")
    lines = []
    if any(r.startswith("candidate:") for r in refused):
        lines.append("Candidate: the job that builds the update (it runs upstream release code, with no key) handed "
                     "over something main's checks refuse: a file off the list, a link or an executable, a pinned "
                     "line changed beyond its version, a file over its size cap, or a release whose licence moved. "
                     "Read the build job's log of this run. A real upstream change that needs a new path or rule "
                     "goes in a PR to main (tools/kb/allowed.py); anything else is upstream misbehaving: leave it "
                     "stopped and look at the release.")
    if any(r.startswith("paths:") for r in refused):
        lines.append("Paths: the update writes outside the list the job may merge alone. Read those files in the "
                     "PR. If an exporter now writes there on purpose, add the path to `tools/kb/allowed.py` in a "
                     "PR to main and say there whether anything (a player's machine, CI) runs, imports or "
                     "downloads it; if not, fix the exporter on main.")
    if any(r.startswith(("foreverdb", "ForeverDB")) or "emptied" in r or "lost" in r for r in refused):
        lines.append("Shrink guard: a table emptied or lost more than its share. Check the upstream data: if the "
                     "source really dropped it, that is a decision about what we still answer (say it in a PR "
                     "to main that changes the floor in `data/kb/budget.json` or the export); if our exporter "
                     "misread a new format, fix it on main.")
    if any(r.startswith("size:") for r in refused):
        lines.append("Size budget: consolidate the over-budget file (merge repeated statements, drop superseded "
                     "ones) or raise its cap in `data/kb/budget.json` with the reason.")
    if not lines:
        lines.append("Read the gates' reasons above and fix the cause on main (a data check that is wrong) or "
                     "accept that upstream is wrong and wait for its next release.")
    return "\n".join(f"- {x}" for x in lines)


def stop_body(outcome: str, n: int | None, reason: str, refused: list[str], run: str) -> str:
    return (f"The watch's update did not merge ({run}).\n\n## Why\n{reason}\n\n## What a person decides\n"
            f"{decide(outcome, n, refused)}\n\n{REBUILT.format(n=n or '?')}\n")


def foreign_commits(n: int) -> list[str]:
    """The PR's commits a person wrote (any author but the job's bot)."""
    r = gh("pr", "view", str(n), "--json", "commits", check=False)
    if r.returncode:
        return ["(its commits couldn't be read)"]
    commits = json.loads(r.stdout or "{}").get("commits") or []
    return [c.get("oid", "?")[:8] for c in commits
            if any((a.get("email") or "") != BOT_EMAIL for a in c.get("authors") or [{}])]


def close_superseded(n: int, main_sha: str) -> None:
    """Close the watch's PR whose content main already holds (a person
    merged the same update by hand), and its stop issue."""
    gh("pr", "close", str(n), "--delete-branch", "--comment",
       f"Closed by the refresh job: rebuilt on main {main_sha[:12]}, the update changes nothing, so main already "
       "holds everything this PR carried.", check=False)


# GitHub's API refuses (422) a PR or issue body over 65,536 characters.
GITHUB_BODY_MAX = 65_536


def main(argv: list[str] | None = None) -> int:
    """_main, and any exception it raises is the mode's one stop issue with its one-line message, then red:
    a broken land step is never only a red run nobody reads."""
    try:
        return _main(argv)
    except Exception as e:  # noqa: BLE001
        line = SAFE.sub(" ", (str(e).strip().splitlines() or [""])[0])[:300].strip()
        just_mode = argparse.ArgumentParser(add_help=False)
        just_mode.add_argument("--mode", default="watch")
        mode = just_mode.parse_known_args(sys.argv[1:] if argv is None else argv)[0].mode
        why = (f"The land step failed ({type(e).__name__}: {line}). Nothing was merged. Read the run's log; "
               "the next run tries again.")
        try:
            import watch

            title, kind = (STOP_TITLE, STOP_KIND) if mode == "watch" else (f"KB {mode}: a change wasn't merged",
                                                                         f"refused-{mode}")
            print("issue:", web.keep_issue(web.GitHub(web.repo()), kind, LABEL, title,
                                           f"{why}\n\n{watch.run_link()}"))
        except Exception as issue_error:  # noqa: BLE001 - GitHub itself failing: the red run is all there is
            print(f"the stop issue couldn't be kept either: {type(issue_error).__name__}")
        print(f"::error::{why}")
        return 1


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", default="watch")
    ap.add_argument("--branch", required=True)
    ap.add_argument("--base", help="the commit the run started from")
    ap.add_argument("--title", default="")
    ap.add_argument("--body-file")
    ap.add_argument("--gates", help="tools/kb/gates.py --out")
    ap.add_argument("--gates-md", help="tools/kb/gates.py --markdown")
    ap.add_argument("--kinds", default="", help="watch: the change kinds in this PR")
    ap.add_argument("--why-out", help="watch: merge {kind: why it isn't merged} into this file")
    ap.add_argument("--landed-out", help="watch: merge the kinds of a merged PR into this file ([kind]): "
                    "watch.py --landed tells a kind that moved upstream after the run from one never landed")
    ap.add_argument("--state-out", help="watch: write the watch.json the issues compare with here")
    ap.add_argument("--check-open", action="store_true", help="only say whether the branch has an open PR")
    ap.add_argument("--failed", action="store_true", help="the run failed before landing: keep the mode's issue")
    ap.add_argument("--regen", action="store_true",
                    help="deterministic change (watch): a conflict with main is `moved`, made again, not refused")
    ap.add_argument("--last", action="store_true", help="with --regen: the last try, `moved` is red")
    ap.add_argument("--rebase-out", help="only rebase on main and run the gates again (no token); write the "
                    "result here for --prepared")
    ap.add_argument("--prepared", help="a --rebase-out file: the rebase is done, don't fetch or gate again")
    ap.add_argument("--stopped", help="tools/kb/apply.py's stopped.json: the candidate was refused, nothing is "
                    "pushed, the stop is kept")
    a = ap.parse_args(argv)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    watching = a.branch == WATCH_BRANCH

    def output(**kv):
        print(json.dumps(kv))
        if gh_out:
            with open(gh_out, "a", encoding="utf-8") as f:
                f.writelines(f"{k}={v}\n" for k, v in kv.items())

    if a.rebase_out:
        prep = rebase(a.base)
        Path(a.rebase_out).write_text(json.dumps(prep) + "\n", encoding="utf-8")
        print(json.dumps(prep))
        return 0
    if a.check_open:
        # The watch's change is deterministic: every watch run makes it again
        # from the current main and replaces the open PR's branch, so an open
        # PR (refused, red or conflicting) never holds the run back.
        # 2026-11-30: #430 sat refused all day, and each run added nothing.
        n = None if watching else open_pr(a.branch)
        output(pr=n or "")
        return 0
    if a.failed:
        import watch

        print(web.keep_issue(web.GitHub(web.repo()), f"refused-{a.mode}", LABEL,
                             f"KB {a.mode}: a change wasn't merged",
                             f"The {a.mode} run failed before it could land anything ({watch.run_link()}): read its "
                             f"failed step. The next {a.mode} run that merges closes this."))
        return 0

    kinds = a.kinds.split()
    state_rel = "data/kb/watch.json"
    seen = {"main": a.base}  # main as last fetched: what an issue compares with when nothing merged

    def finish(outcome: str, n: int | None = None, detail: str = "", gates_md: str = "",
               refused: list[str] | None = None) -> int:
        landed = outcome == "merged"
        code = exit_code(outcome, a.last or not a.regen)
        if landed:  # main now holds the PR, rebased or not
            git("fetch", "-q", "origin", "main", check=False)
            seen["main"] = git("rev-parse", "origin/main")
        if a.state_out:
            text = git("show", f"{seen['main']}:{state_rel}")
            Path(a.state_out).write_text(text + ("" if text.endswith("\n") else "\n"), encoding="utf-8")
        # Nothing to say when it landed, or when main moved and it's made again.
        reason = "" if not code else why_text(outcome, n, detail, gates_md)
        if a.why_out and reason:
            p = Path(a.why_out)
            why = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            # The watch's PR-level stop has one issue (below); the kinds point there.
            mark = f"{PR_STOP} " + (f"PR #{n}" if n else "the update") if a.mode == "watch" else reason
            why.update({k: mark for k in kinds if k not in why})
            p.write_text(json.dumps(why, indent=1) + "\n", encoding="utf-8")
        if outcome != "nothing" and code == exit_code(outcome):
            if a.mode == "watch":
                import watch

                body = None if landed else stop_body(outcome, n, reason, refused or [], watch.run_link())
                did = web.keep_issue(web.GitHub(web.repo()), STOP_KIND, LABEL, STOP_TITLE, body,
                                     f"PR #{n} merged.")
            else:
                did = web.keep_issue(web.GitHub(web.repo()), f"refused-{a.mode}", LABEL,
                                     f"KB {a.mode}: a change wasn't merged",
                                     None if landed else f"{reason}\n\nThe next {a.mode} run that merges closes this.",
                                     "The next run merged.")
            print(f"issue: {did}")
        if a.landed_out and landed:
            p = Path(a.landed_out)
            done = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
            p.write_text(json.dumps(done + [k for k in kinds if k not in done]) + "\n", encoding="utf-8")
        output(outcome=outcome, pr=n or "", landed=1 if landed else 0)
        if code:  # red: the lab's scheduler waits for this run and reports it
            print(f"::error::{' '.join((detail or reason).split())[:400]}")
        elif outcome == "moved":
            print(f"main moved and the change conflicts with it ({detail}): the workflow makes it again on main")
        return code

    earlier = open_pr(a.branch)
    if a.stopped and Path(a.stopped).is_file():
        refused = [str(r) for r in json.loads(Path(a.stopped).read_text(encoding="utf-8")).get("refused") or []]
        safe = [SAFE.sub("", r)[:400] for r in refused[:20]]
        return finish("candidate", earlier, refused=safe,
                      gates_md="**Refused before anything was pushed.**\n\n" + "".join(f"- {r}\n" for r in safe))
    mine = foreign_commits(earlier) if earlier and watching else []
    if mine:
        return finish("held", earlier, f"a person pushed {len(mine)} commit(s) to `kb-watch` ({', '.join(mine[:5])}): "
                      "the job leaves the branch alone.")
    if not git("rev-list", f"{a.base}..HEAD"):
        why_now = json.loads(Path(a.why_out).read_text(encoding="utf-8") or "{}") \
            if a.why_out and Path(a.why_out).exists() else {}
        if watching and a.mode == "watch" and not why_now:
            # Rebuilt on main, the update is empty: main already has it (a person
            # merged the same update by hand: #452 and #457 on 2026-12-01), so
            # nothing is stopped any more. Not when a kind was refused or a step
            # failed (a reason in --why-out): an empty lane then proves nothing.
            if earlier:
                close_superseded(earlier, a.base)
            print("issue:", web.keep_issue(web.GitHub(web.repo()), STOP_KIND, LABEL, STOP_TITLE, None,
                                           "Rebuilt on main, the update changes nothing: main already holds it."))
            print(f"nothing committed{f': PR #{earlier} closed, main already holds it' if earlier else ''}")
            return finish("nothing")
        print(f"nothing committed; PR #{earlier} from an earlier run is open: the run's reconcile job keeps it "
              "(tools/kb/reconcile.py, red while it waits)" if earlier else "nothing committed: nothing to land")
        return finish("nothing")
    result = json.loads(Path(a.gates).read_text(encoding="utf-8"))
    gates_md = Path(a.gates_md).read_text(encoding="utf-8") if a.gates_md else ""
    sh("gh", "auth", "setup-git")  # the push's credentials, from this step's GH_TOKEN only
    prep = json.loads(Path(a.prepared).read_text(encoding="utf-8")) if a.prepared else rebase(a.base)
    seen["main"] = prep["main"]
    if prep["state"] == "conflict":
        if a.regen:
            return finish("moved", earlier, "the rebase on main conflicts")
        result = {"ok": False, "refused": ["main moved during the run and the change conflicts with it"]}
        gates_md = "**Gates: refused.**\n\n- main moved during the run and the change conflicts with it\n"
    elif prep["state"] == "rebased":
        result = json.loads(Path(prep["gates"]).read_text(encoding="utf-8"))
        gates_md = Path(prep["gates_md"]).read_text(encoding="utf-8")
    git("push", "-f", "origin", f"HEAD:refs/heads/{a.branch}")
    body = (Path(a.body_file).read_text(encoding="utf-8") if a.body_file else "") + "\n\n" + gates_md
    body = body[:GITHUB_BODY_MAX]
    n = earlier or open_pr(a.branch)
    if n:
        gh("pr", "edit", str(n), "--title", a.title, "--body-file", "-", stdin=body)
    else:
        url = gh("pr", "create", "--base", "main", "--head", a.branch, "--title", a.title, "--body-file", "-",
                 "--label", LABEL, stdin=body).stdout.strip()
        n = int(url.rstrip("/").rsplit("/", 1)[-1])
    if not result["ok"]:
        gh("label", "create", REFUSED, "--color", "b60205", "--force",
           "--description", "KB refresh job: the gates refused it, a person decides", check=False)
        gh("pr", "edit", str(n), "--add-label", REFUSED, check=False)
        refused = result.get("refused") or []
        return finish("refused", n, refused=refused,
                      gates_md=gates_md or "**Gates: refused.**\n\n" + "".join(f"- {r}\n" for r in refused))
    gh("pr", "edit", str(n), "--remove-label", REFUSED, check=False)
    outcome, detail = shepherd(n, required_checks(), regen=a.regen)
    if outcome == "merged":
        gh("api", "-X", "DELETE", f"repos/{web.repo() or ''}/git/refs/heads/{a.branch}",
           check=False)
    return finish(outcome, n, detail)


if __name__ == "__main__":
    raise SystemExit(main())
