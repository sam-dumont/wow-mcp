"""Every refresh run starts by reconciling what earlier runs left open
(tools/kb/reconcile.py), whatever its mode: a stale PR is rebased or made
again with its own kinds, and an issue whose condition holds on main closes.
2026-11-25: sam-dumont/wow-mcp#249 sat CONFLICTING until a person rebased it, and sam-dumont/wow-mcp#212 and sam-dumont/wow-mcp#171
stayed open a day after their PRs merged: only the same mode's next run
looked again, and only the run that opened a PR could make it again."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools" / "kb"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"kbrec_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


reconcile, watch, land = load("reconcile"), load("watch"), load("land")
SETTLE = reconcile.settle
REQUIRED = {"test", "windows", "image"}


@pytest.fixture
def state():
    return watch.load_state()


def later(tag: str, n: int = 1) -> str:
    m = list(re.finditer(r"\d+", tag))[-1]
    return f"{tag[:m.start()]}{int(m.group()) + n}{tag[m.end():]}"


def questie(state) -> dict:
    return next(a for a in state["addons"] if a.get("repo"))


class GH:
    """Open PRs and issues in memory; every write is a call."""

    def __init__(self, prs=(), views=None, issues=(), states=None, merged=None, foreign=None):
        self._prs, self.views, self._issues = list(prs), views or {}, list(issues)
        self.states, self.merged, self.calls = states or {}, merged or {}, []
        self._foreign = foreign or {}

    def prs(self):
        return [dict(p) for p in self._prs]

    def view(self, n):
        # Checks still running: nothing to merge yet.
        return {"state": "OPEN", "mergeStateStatus": "BLOCKED", "autoMergeRequest": None, "headRefOid": "h",
                "checks": [{"name": "test", "status": "in_progress", "conclusion": ""}], "runs": [],
                **self.views.get(n, {})}

    def update(self, n):
        self.calls.append(("update", n))

    def merge(self, n, sha):
        self.calls.append(("merge", n))
        return False, ""

    def disarm(self, n):
        self.calls.append(("disarm", n))

    def foreign(self, n):
        return self._foreign.get(n, [])

    def pr_state(self, n):
        return self.states.get(n, "OPEN")

    def merged_since(self, branch, since):
        return next((n for n, (b, at) in self.merged.items() if b == branch and at > since), None)

    def issues(self):
        return list(self._issues)

    def close(self, n, why):
        self.calls.append(("close", n, why))


def pr(n, branch, *labels):
    return {"number": n, "headRefName": branch, "labels": [{"name": x} for x in labels], "title": f"PR {n}"}


def clock():
    t = [0.0]
    return (lambda s: t.__setitem__(0, t[0] + s)), (lambda: t[0])


# ---------------------------------------------------------------- a stale watch PR, made again with its own kinds


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_a_dirty_watch_pr_waits_for_the_next_watch_run_and_nothing_here_makes_it_again():
    """Making the watch's change again runs Polestar's code: never in a job
    that holds the App's key (2026-12-01, the review of sam-dumont/wow-mcp#464). reconcile takes
    no mode and runs before every mode's work; the watch's build job rebuilds
    the PR from main."""
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text())["jobs"]
    assert "inputs.mode" not in json.dumps(jobs["reconcile"])
    assert "versions.sh" not in json.dumps(jobs["reconcile"]) and "--remake" not in json.dumps(jobs)
    for job in ("run", "build"):
        assert jobs[job]["needs"] == "reconcile" and "always()" in jobs[job]["if"]

    gh = GH(prs=[pr(249, "kb-watch", "kb-watch")], views={249: {"mergeStateStatus": "DIRTY"}})
    got = reconcile.triage(gh, REQUIRED)
    assert gh.calls == [] and len(got["waiting"]) == 1
    assert "conflicts with main" in got["waiting"][0] and "next watch run makes it again" in got["waiting"][0]


def test_open_prs_are_rebased_or_replaced_by_their_modes_next_run_never_left_to_a_person():
    """2026-11-30 to 12-05: "PR sam-dumont/wow-mcp#488 is labelled kb-refused: a person merges or closes it" kept every run red."""
    failed = {"checks": [{"name": "test", "status": "completed", "conclusion": "failure"}]}
    gh = GH(prs=[pr(1, "kb-watch"), pr(2, "kb-review"), pr(3, "kb-sweep", "kb-refused"), pr(4, "kb-review--8")],
            views={1: {"mergeStateStatus": "BEHIND", "autoMergeRequest": {"m": 1}},
                   2: {"mergeStateStatus": "DIRTY"}, 4: failed})
    got = reconcile.triage(gh, REQUIRED)
    # Only land.shepherd merges: an older run's auto-merge goes off, nothing arms it again.
    assert gh.calls == [("disarm", 1), ("update", 1)]
    assert [w.split(" ")[1] for w in got["waiting"]] == ["#2", "#3", "#4"]
    assert not any("a person" in w for w in got["waiting"])
    assert [re.search(r"the next (\w+) run closes it", w)[1] for w in got["waiting"]] == ["review", "sweep", "review"]


def test_reconcile_is_never_red_for_what_an_earlier_run_left(state, monkeypatch, capsys):
    """A refused PR, a stuck one and a person's: warnings and a notice, exit 0. The run is red for its own PR only
    (land.py); 2026-12-03 to 12-05 every run was red on "Waits for a person or the next run"."""
    gh = GH(prs=[pr(3, "kb-sweep", "kb-refused"), pr(5, "kb-official"), pr(6, "kb-review")],
            foreign={6: ["abc12345"]})
    monkeypatch.setattr(reconcile, "Live", lambda: gh)
    monkeypatch.setattr(reconcile.land, "required_checks", lambda: REQUIRED)
    # main's watch.json from the fixture, not a fetch; no time to wait on the PRs.
    monkeypatch.setattr(reconcile, "settle", lambda g, r, _main: SETTLE(g, r, lambda: state, deadline_s=0))
    assert reconcile.main(["--settle"]) == 0
    out = capsys.readouterr().out
    assert "::error::" not in out and "Waits for a person" not in out
    assert out.count("::warning::") == 2 and out.count("::notice::") == 1 and "abc12345" in out
    assert ("merge", 6) not in gh.calls  # a person's PR, in any mode, is never merged by the job


def test_a_refused_or_red_watch_pr_is_rebuilt_by_the_next_watch_run_not_left_to_a_person():
    """2026-11-30: sam-dumont/wow-mcp#430 (kb-refused) waited all day for a person after main
    had fixed the tests that refused it (sam-dumont/wow-mcp#444)."""
    failed = {"checks": [{"name": "test", "status": "completed", "conclusion": "failure"}]}
    for p, views in ((pr(430, "kb-watch", "kb-watch", "kb-refused"), {}), (pr(455, "kb-watch"), {455: failed})):
        got = reconcile.triage(GH(prs=[p], views=views), REQUIRED)
        assert len(got["waiting"]) == 1
        assert "next watch run makes it again" in got["waiting"][0] and "a person" not in got["waiting"][0]


def test_a_watch_pr_a_person_pushed_to_is_left_alone():
    gh = GH(prs=[pr(9, "kb-watch")], views={9: {"mergeStateStatus": "DIRTY"}}, foreign={9: ["1a2b3c4d"]})
    got = reconcile.triage(gh, REQUIRED)
    assert "1a2b3c4d" in got["waiting"][0] and "leaves it alone" in got["waiting"][0]
    assert gh.calls == []


# ---------------------------------------------------------------- issues main settled


def change_issue(n, state, kind, now):
    body = watch.report(state, now, watch.known(state), {kind: "PR #211 is open, not merged."}, [kind])[kind]
    return {"number": n, "body": f"<!-- kb-watch:{kind} -->\n{body}", "updatedAt": "2026-11-24T06:23:20Z"}


def test_issues_close_when_main_matches_with_a_one_line_why(state):
    now = watch.known(state)
    q = questie(state)["name"]
    now["addons"][q] = later(questie(state)["known"])
    addons = change_issue(212, state, "addons", now)  # sam-dumont/wow-mcp#212: an addon release, its PR merged since
    ps = watch.known(state)
    ps["polestar"]["release"] = "v9.9.9"
    polestar = change_issue(300, state, "polestar", ps)  # main doesn't know it yet: stays
    review = {"number": 171, "updatedAt": "2026-11-23T12:30:00Z",
              "body": "<!-- kb-watch:refused-review -->\nPR #189 is open, not merged: the gates refused it."}
    watch_refused = {"number": 172, "updatedAt": "2026-11-23T12:30:00Z",
                     "body": "<!-- kb-watch:refused-sweep -->\nThe sweep run failed before it could land anything."}
    failed_watch = {"number": 173, "updatedAt": "2026-11-23T12:30:00Z",
                    "body": "<!-- kb-watch:refused-refresh -->\nPR #190 is open, not merged: the gates refused it."}
    sweep = {"number": 174, "updatedAt": "2026-11-01T00:00:00Z", "body": "<!-- kb-watch:sweep -->\nGone (3)"}
    budget = {"number": 175, "updatedAt": "2026-11-01T00:00:00Z", "body": "<!-- kb-watch:budget -->\nOver"}
    gh = GH(issues=[addons, polestar, review, watch_refused, failed_watch, sweep, budget],
            states={189: "MERGED"}, merged={180: ("kb-sweep", "2026-11-24T00:00:00Z")})

    main = copy.deepcopy(state)
    questie(main)["known"] = later(questie(state)["known"], 2)  # main moved past the issue's release
    reconcile.close_settled(gh, main, open_branches={"kb-refresh"})
    closed = {c[1]: c[2] for c in gh.calls if c[0] == "close"}
    assert set(closed) == {212, 171, 172, 175}
    assert q in closed[212] and "at or past" in closed[212]
    assert "PR #189 merged" in closed[171] and "PR #180" in closed[172]
    assert all("\n" not in why for why in closed.values())


def test_an_addon_that_moved_back_settles_when_main_knows_the_older_release(state):
    a = questie(state)
    now = watch.known(state)
    now["addons"][a["name"]] = "v0.0.1"
    body = change_issue(1, state, "addons", now)["body"]
    assert reconcile.change_settled("addons", body, watch.known(state)) is None
    main = copy.deepcopy(state)
    questie(main)["known"] = "v0.0.1"
    assert reconcile.change_settled("addons", body, watch.known(main))


# ---------------------------------------------------------------- nothing stale, nothing done


def test_nothing_is_done_when_nothing_is_stale(state):
    pending = watch.known(state)
    pending["client-build"]["build"] = later(state["client_build"]["known"])
    issues = [change_issue(1, state, "client-build", pending),
              {"number": 2, "updatedAt": "2026-11-25T00:00:00Z",
               "body": "<!-- kb-watch:refused-watch -->\nPR #9 is open, not merged: the gates refused it."},
]
    gh = GH(prs=[pr(9, "kb-watch")], issues=issues)  # up to date, auto-merge on, checks running
    assert reconcile.triage(gh, REQUIRED) == {"waiting": []}
    assert gh.calls == []
    sleep, now = clock()
    waiting = reconcile.settle(gh, REQUIRED, lambda: state, deadline_s=120,
                               sleep=sleep, now=now)
    assert gh.calls == [] and waiting and "kb-watch" in waiting[0]

    quiet = GH()
    assert reconcile.triage(quiet, REQUIRED) == {"waiting": []}
    assert reconcile.settle(quiet, REQUIRED, lambda: state, deadline_s=60) == []
    assert quiet.calls == []


def test_settle_stays_with_the_prs_then_closes_what_merged(state):
    gh = GH(prs=[pr(7, "kb-review")], views={7: {"state": "MERGED"}},
            issues=[{"number": 8, "updatedAt": "2026-11-23T12:30:00Z",
                     "body": "<!-- kb-watch:refused-review -->\nPR #7 is open, not merged."}],
            states={7: "MERGED"})
    sleep, now = clock()
    assert reconcile.settle(gh, REQUIRED, lambda: state, sleep=sleep, now=now) == []
    assert [c[:2] for c in gh.calls] == [("close", 8)]


def test_settle_never_merges_a_watch_pr_a_person_pushed_to(state):
    green = {"mergeStateStatus": "CLEAN", "headRefOid": "h",
             "checks": [{"name": c, "status": "completed", "conclusion": "success"} for c in REQUIRED],
             "runs": [{"name": "ci", "status": "completed", "conclusion": "success"}]}
    gh = GH(prs=[pr(9, "kb-watch")], views={9: green}, foreign={9: ["abc12345"]})
    sleep, now = clock()
    waiting = reconcile.settle(gh, REQUIRED, lambda: state, deadline_s=600, sleep=sleep, now=now)
    assert gh.calls == [] and "abc12345" in waiting[0]
    # The same PR without a person's commit: the job merges it.
    gh = GH(prs=[pr(9, "kb-watch")], views={9: green})
    reconcile.settle(gh, REQUIRED, lambda: state, deadline_s=600, sleep=sleep, now=now)
    assert ("merge", 9) in gh.calls
