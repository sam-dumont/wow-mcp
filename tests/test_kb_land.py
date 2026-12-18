"""The refresh job stays with its PR until it merges (tools/kb/land.py
shepherd), and merges it itself: only once every check and workflow run on
the PR's head commit has read completed and green on two polls in a row,
pinned to that commit, never through GitHub's auto-merge (which waits for
the required checks only: 2026-12-01 a merge with the non-required `build`
pending broke main). The branch is rebased on main whenever main moves (main's
ruleset wants it up to date), and the run ends red when any check fails or
the PR doesn't merge, so the scheduler reports it. 2026-11-22: sam-dumont/wow-mcp#99 sat
red for hours with nobody watching."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("kbland_land", ROOT / "tools" / "kb" / "land.py")
land = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = land
spec.loader.exec_module(land)

REQUIRED = {"test", "windows", "image"}


def check(name, conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion, "url": f"https://x/job/{len(name)}"}


GREEN = [check("test"), check("windows"), check("image"), check("build"), check("deploy", "skipped")]
RUNS = [check("ci"), check("pages")]


class PR:
    """A PR whose views come from a script, one per poll; the last repeats."""

    def __init__(self, views: list[dict], merges=True, refuse=""):
        self.views, self.calls, self.t, self.merges, self.refuse = views, [], 0.0, merges, refuse
        self.merged = False

    def view(self, n):
        if self.merged:
            return {"state": "MERGED"}
        v = self.views.pop(0) if len(self.views) > 1 else self.views[0]
        return {"state": "OPEN", "mergeStateStatus": "CLEAN", "autoMergeRequest": None, "headRefOid": "abc",
                "checks": GREEN, "runs": RUNS, **v}

    def update(self, n):
        self.calls.append("update")

    def merge(self, n, sha):
        self.calls.append(("merge", sha))
        self.merged = self.merges and not self.refuse
        return self.merged, self.refuse

    def disarm(self, n):
        self.calls.append("disarm")

    def sleep(self, s):
        self.t += s

    def now(self):
        return self.t

    def go(self, deadline=600, regen=False):
        return land.shepherd(7, REQUIRED, deadline_s=deadline, poll_s=60, view=self.view, update=self.update,
                             merge=self.merge, sleep=self.sleep, now=self.now, regen=regen, disarm=self.disarm)


def test_every_check_green_twice_on_one_head_merges_it_pinned_to_that_head():
    pr = PR([{}])
    assert pr.go() == ("merged", "")
    assert pr.calls == [("merge", "abc")]  # the second green poll, not the first


def test_a_pending_check_main_doesnt_require_holds_the_merge():
    """2026-12-01: `build` (the demo pages) isn't required; GitHub's auto-merge fired while it ran."""
    pending = [c if c["name"] != "build" else check("build", "", "in_progress") for c in GREEN]
    pr = PR([{"checks": pending}])
    outcome, detail = pr.go(deadline=300)
    assert outcome == "stuck" and "build" in detail and not any(c[0] == "merge" for c in pr.calls)


def test_a_failed_check_main_doesnt_require_is_red_too():
    pr = PR([{"checks": [*GREEN[:3], check("build", "failure")]}])
    outcome, detail = pr.go()
    assert outcome == "red" and "build" in detail and "https://x/job/5" in detail
    assert not any(c[0] == "merge" for c in pr.calls)


def test_a_skip_is_green_only_for_the_jobs_that_skip_on_a_pr_by_design():
    assert PR([{"checks": [*GREEN, check("image-fork", "skipped"), check("live-check", "skipped")]}]).go()[0] == \
        "merged"
    outcome, detail = PR([{"checks": [*GREEN, check("browser (1/3)", "skipped")]}]).go()
    assert outcome == "red" and "browser (1/3)" in detail


def test_a_failed_or_pending_workflow_run_counts_like_a_check():
    assert PR([{"runs": [check("ci"), check("pages", "cancelled")]}]).go()[0] == "red"
    assert PR([{"runs": [check("ci"), check("pages", "", "queued")]}]).go(deadline=180)[0] == "stuck"


def test_nothing_merges_without_its_required_checks_or_when_the_checks_cant_be_read():
    assert PR([{"checks": [c for c in GREEN if c["name"] != "image"]}]).go(deadline=180)[0] == "stuck"
    assert PR([{"checks": None}]).go(deadline=180)[0] == "stuck"
    assert PR([{"checks": [], "runs": []}]).go(deadline=180)[0] == "stuck"


def test_a_new_head_needs_two_green_polls_of_its_own():
    pr = PR([{"headRefOid": "a1"}, {"headRefOid": "b2"}, {"headRefOid": "b2"}])
    assert pr.go() == ("merged", "") and pr.calls == [("merge", "b2")]


def test_a_behind_pr_is_rebased_then_merges():
    pr = PR([{"mergeStateStatus": "BEHIND"}, {"headRefOid": "new"}])
    assert pr.go()[0] == "merged"
    assert pr.calls == ["update", ("merge", "new")]


def test_auto_merge_an_older_run_armed_is_turned_off():
    pr = PR([{"autoMergeRequest": {"m": 1}}, {}])
    assert pr.go()[0] == "merged" and pr.calls[0] == "disarm"


def test_a_head_whose_files_leave_the_list_is_red_not_merged():
    pr = PR([{}], refuse="paths: the change touches files the job may not merge alone: `wow_forever_coach/gear.py`")
    outcome, detail = pr.go()
    assert outcome == "red" and "wow_forever_coach/gear.py" in detail


def test_a_conflict_or_a_close_is_red():
    assert PR([{"mergeStateStatus": "DIRTY"}]).go()[0] == "red"
    assert PR([{"state": "CLOSED"}]).go()[0] == "red"


def test_a_pr_that_never_goes_green_is_stuck_at_the_deadline():
    outcome, detail = PR([{"checks": [*GREEN, check("pytest (1)", "", "in_progress")]}]).go(deadline=300)
    assert outcome == "stuck" and "5 minutes" in detail and "pytest (1)" in detail


def test_the_run_is_red_unless_the_pr_merged():
    assert [land.exit_code(o) for o in ("merged", "nothing", "refused", "red", "stuck", "failed", "held")] == \
        [0, 0, 1, 1, 1, 1, 1]


# ---------------------------------------------------------------- main moved under a watch PR (2026-11-22)
# sam-dumont/wow-mcp#140, Polestar v0.4.2.2, was refused: semantic wave 1 had regenerated the
# same plan inputs while the run worked, and the rebase conflicted. A watch
# change is deterministic (tools/kb/versions.sh), so a conflict is `moved`:
# nothing pushed, the workflow makes it again on the current main.


def test_a_conflict_is_moved_when_the_change_can_be_made_again():
    assert PR([{"mergeStateStatus": "DIRTY"}]).go()[0] == "red"
    assert PR([{"mergeStateStatus": "DIRTY"}]).go(regen=True)[0] == "moved"


def test_moved_is_green_until_the_last_try():
    assert land.exit_code("moved", last=False) == 0
    assert land.exit_code("moved", last=True) == 1
    assert land.exit_code("moved") == 1


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def moved_main(tmp_path, monkeypatch):
    """An origin whose main moved after the run's base, with a change to the
    same file as the run's commit; the run's clone at its commit; gh faked."""
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _git(work, "config", k, v)
    (work / "plan-inputs.json").write_text('{"48": 9388}\n')
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "base")
    _git(work, "push", "-q", "origin", "HEAD:main")
    base = _git(work, "rev-parse", "HEAD")
    # main moves: another PR regenerates the same fixture
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _git(other, "config", k, v)
    (other / "plan-inputs.json").write_text('{"48": 9390}\n')
    _git(other, "commit", "-qam", "semantic wave 1")
    _git(other, "push", "-q", "origin", "HEAD:main")
    # the run's commit: the bump, on the old base
    _git(work, "switch", "-qc", "kb-watch")
    (work / "plan-inputs.json").write_text('{"48": 9381}\n')
    _git(work, "commit", "-qam", "Polestar v0.4.2.2: the tag, the exports and the test data")
    gates = tmp_path / "gates.json"
    gates.write_text(json.dumps({"ok": True}))
    calls = []

    def fake_gh(*args, check=True, stdin=None):
        calls.append(args)
        out = {("pr", "list"): "[]", ("pr", "create"): "https://github.com/o/r/pull/9"}.get(args[:2], "")
        return subprocess.CompletedProcess(["gh", *args], 0, out, "")

    real_sh = land.sh

    def fake_sh(*cmd, check=True, env=None):
        if cmd[0] == "gh":
            calls.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_sh(*cmd, check=check, env=env)

    monkeypatch.setattr(land, "ROOT", work)
    monkeypatch.setattr(land, "gh", fake_gh)
    monkeypatch.setattr(land.web, "keep_issue",
                        lambda gh, kind, label, title, body, *a: calls.append(("issue", kind, title, body)) or "x")
    monkeypatch.setattr(land, "sh", fake_sh)
    out = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    return {"base": base, "gates": gates, "calls": calls, "out": out, "origin": origin, "work": work,
            "why": tmp_path / "why.json"}


def _land(m, *extra):
    return land.main(["--mode", "watch", "--branch", "kb-watch", "--base", m["base"], "--title", "KB watch",
                      "--gates", str(m["gates"]), "--kinds", "polestar", "--why-out", str(m["why"]), *extra])


def test_a_watch_change_that_conflicts_with_a_moved_main_is_made_again_not_refused(moved_main):
    m = moved_main
    assert _land(m, "--regen") == 0
    assert "outcome=moved" in m["out"].read_text()
    # nothing pushed, no PR opened or labelled kb-refused: the workflow makes it again on main
    assert not _git(m["origin"], "branch", "--list", "kb-watch")
    assert not any(c[:2] in (("pr", "create"), ("pr", "edit")) for c in m["calls"])
    assert not m["why"].exists()
    # the rebase was aborted: the work tree is clean, on the run's commit
    assert _git(m["work"], "status", "--porcelain") == ""


def test_the_last_try_is_red_and_says_why(moved_main):
    m = moved_main
    assert _land(m, "--regen", "--last") == 1
    # The kind points at the one stop issue, which says why (not a copy in the kind's own issue).
    assert json.loads(m["why"].read_text())["polestar"].startswith(land.PR_STOP)
    stop = [c for c in m["calls"] if c[0] == "issue"]
    assert [c[1:3] for c in stop] == [(land.STOP_KIND, land.STOP_TITLE)] and "main kept moving" in stop[0][3]
    assert not any(c[:2] == ("pr", "create") for c in m["calls"])


def test_without_regen_a_conflict_still_refuses(moved_main):
    """The model's modes (review, refresh) can't be made again for free."""
    m = moved_main
    assert _land(m) == 1
    assert any(c[:2] == ("pr", "create") for c in m["calls"])
    assert any(c[:3] == ("pr", "edit", "9") and "kb-refused" in c for c in m["calls"])


def test_upstream_code_runs_only_where_there_is_nothing_to_take():
    """2026-12-01, the review of sam-dumont/wow-mcp#464: a hostile release whose code runs in a
    job with the App's key can rewrite land.py and allowed.py before they run,
    or read the key from the runner. Now the build jobs (upstream code, web
    pages) have no environment, no secret, no App token and no cache; `build`
    has no OIDC either. `land` and `reconcile` run no lane, no export, no
    node, nothing from the artifact, and read no cache."""
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text()
    jobs = yaml.safe_load(text)["jobs"]
    for name in ("build", "run"):
        job = jobs[name]
        blob = json.dumps(job)
        assert "environment" not in job and "secrets." not in blob and "create-github-app-token" not in blob, name
        assert set(job["permissions"]) <= {"contents", "id-token"} and job["permissions"]["contents"] == "read"
    assert jobs["build"]["permissions"] == {"contents": "read"}  # no OIDC where Polestar's code runs
    assert "versions.sh" in json.dumps(jobs["build"]) and "versions.sh" not in json.dumps(jobs["run"])
    for name in ("reconcile", "land"):
        blob = json.dumps(jobs[name])
        for upstream in ("versions.sh", "--remake", "setup-node", "rebuild.py", "bump.py", "checkout.py"):
            assert upstream not in blob, (name, upstream)
    for name, job in jobs.items():
        for s in job["steps"]:
            if "setup-uv" in s.get("uses", ""):
                assert (s.get("with") or {}).get("enable-cache") is False, name
    steps = jobs["land"]["steps"]
    checkout = next(s for s in steps if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["ref"] == "main"
    download = next(s for s in steps if "download-artifact" in s.get("uses", ""))
    assert download["with"]["path"] == "${{ runner.temp }}/candidate"
    for s in steps:
        run = s.get("run", "")
        # Nothing the build job wrote reaches shell text: its values come in through env only.
        assert "${{" not in run, s.get("name")
        if "/candidate" in run:
            assert run.count("/candidate") == 1 and "tools/kb/apply.py apply --candidate" in run, s.get("name")
    order = [s.get("id") or s.get("name") for s in steps]
    assert order.index("apply") < order.index("token")  # checked before any token is minted
    lands = [s for s in steps if "tools/kb/land.py --mode" in s.get("run", "")]
    assert len(lands) == 1 and "--stopped" in lands[0]["run"] and "--last" in lands[0]["run"]


def test_a_rebase_done_in_its_own_step_lands_without_fetching_or_gating_again(moved_main, tmp_path):
    """The rebase and its gates run before the App's token is minted
    (--rebase-out); the landing step reads the result (--prepared) and only
    pushes, opens the PR and stays with it, well inside the token's hour.
    2026-11-24: the push after an hour of gates failed on an expired token."""
    m = moved_main
    prep = tmp_path / "prep.json"
    assert land.main(["--branch", "kb-watch", "--base", m["base"], "--rebase-out", str(prep)]) == 0
    assert json.loads(prep.read_text())["state"] == "conflict"
    assert m["calls"] == []  # no GitHub call: this step holds no token
    assert _land(m, "--prepared", str(prep)) == 1  # without --regen a conflict refuses
    assert any(c[:2] == ("pr", "create") for c in m["calls"])


def test_every_app_token_is_minted_right_before_the_steps_that_use_it():
    """An installation token lasts an hour. No step that can take that long
    (the gates, the lane made again) sits between a token's minting and a
    step that uses it, and no step holding the token runs the gates itself
    (land.py gets --prepared). 2026-11-24 and 11-25: kb-refresh's push and
    issues failed on a token minted before an hour or more of gates."""
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text())["jobs"]
    long = ("tools/kb/gates.py", "tools/kb/apply.py apply", "--rebase-out")
    for job in ("reconcile", "land"):
        steps = jobs[job]["steps"]
        minted = {}
        for i, s in enumerate(steps):
            if "create-github-app-token" in s.get("uses", ""):
                minted[s["id"]] = i
                continue
            text = json.dumps(s)
            for tid, at in minted.items():
                if f"steps.{tid}.outputs.token" in text:
                    between = [x.get("name") for x in steps[at + 1:i] if any(k in x.get("run", "") for k in long)]
                    assert not between, (job, s.get("name"), tid, between)
            if "tools/kb/land.py --mode" in s.get("run", ""):
                assert "--prepared" in s["run"], (job, s.get("name"))
