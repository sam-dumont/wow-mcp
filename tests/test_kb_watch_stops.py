"""The watch's update merges itself unless a person really must decide
(owner, 2026-12-01: "the kb review gets stuck EACH day so my 'let's auto
update stuff' process is not working as it should"). Three things are
checked here, without the scheduler:

- what may merge alone is a fixed list of files (tools/kb/allowed.py): data,
  plus pins and docs where only a version line moves; one character more on
  such a line, or any other file, stops it;
- a stop is one issue for one cause, updated by the next run rather than
  opened again, and closed by the job when main no longer has the cause
  (tools/kb/land.py); the change kinds it holds back keep no copy of it
  (tools/kb/watch.py);
- no PR is left to a person: the next run rebuilds it from main, closes it
  when main already holds the update, and leaves it alone only when a
  person pushed to it, then lands its own change on a new branch next to
  it (2026-12-05: sam-dumont/wow-mcp#484, a person's commits, and sam-dumont/wow-mcp#488, refused, had stopped
  the job for days).

2026-11-30 and 12-01: sam-dumont/wow-mcp#430 and sam-dumont/wow-mcp#455 sat refused on tests that pinned
ForeverDB.net's values, the same failure was copied into two kind issues
each, and both PRs were closed by hand after the same update merged by hand.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import kbtest
from wow_forever_coach.kb import api

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools" / "kb"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"kbstop_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


allowed, land, watch, rebuild = load("allowed"), load("land"), load("watch"), load("rebuild")


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


# ---------------------------------------------------------------- the list of what merges alone


CLONE_OLD = "    git clone --depth 1 --branch v0.4.4.1 https://github.com/fitzforge/polestar /tmp/polestar"
CLONE_NEW = "    git clone --depth 1 --branch v0.4.5 https://github.com/fitzforge/polestar /tmp/polestar"


def doc(*lines: str) -> str:
    return "\n".join(['"""An exporter.', "", *lines, '"""', "import json", ""]) + "\n"


def test_a_clone_line_may_move_its_tag_and_nothing_else():
    p = "tools/kb/export.py"
    assert allowed.line_problems(p, doc(CLONE_OLD), doc(CLONE_NEW)) == []
    # One character more on the very line: a different host, an extra flag, a trailing space.
    for bad in (CLONE_NEW.replace("github.com", "github.co"), CLONE_NEW + " ", CLONE_NEW.replace("1 --", "2 --"),
                CLONE_NEW.replace("v0.4.5", "v0.4.5; curl x")):
        assert allowed.line_problems(p, doc(CLONE_OLD), doc(bad)), bad
    # A line added next to it, or another line changed, is refused too.
    assert allowed.line_problems(p, doc(CLONE_OLD), doc(CLONE_NEW, "import os"))
    assert allowed.line_problems(p, doc(CLONE_OLD), doc(CLONE_NEW).replace("import json", "import jsom"))
    assert allowed.line_problems(p, None, doc(CLONE_NEW))  # a new file


def test_the_tag_files_hold_one_plain_version():
    assert allowed.line_problems("tools/polestar-tag", "v0.4.4.1\n", "v0.4.5\n") == []
    assert allowed.line_problems("tools/forever-db-tag", "data-v2026.11.2\n", "data-v2026.12.1\n") == []
    for bad in ("v0.4.5 \n", "main\n", "v0.4.5\nv0.4.6\n", "v0.4.5", "data-v2026.12.1\n"):
        assert allowed.line_problems("tools/polestar-tag", "v0.4.4.1\n", bad), bad


def test_third_party_may_move_its_version_mentions_only():
    old = "| forever-db (Polestar v0.4.4, release 2026.11.2, client build 1.60.1.70888) | GPL-3.0 |\n"
    assert allowed.line_problems("THIRD_PARTY.md", old, old.replace("v0.4.4", "v0.4.5")) == []
    assert allowed.line_problems("THIRD_PARTY.md", old, old.replace("1.60.1.70888", "1.60.2.71200")) == []
    assert allowed.line_problems("THIRD_PARTY.md", old, old.replace("GPL-3.0", "GPL-3.1"))
    assert allowed.line_problems("THIRD_PARTY.md", old, old.replace("v0.4.4,", "v0.4.5;"))


def test_watch_json_may_move_what_it_accepted_never_where_it_fetches_from():
    d = api.document("watch.json")
    old = json.dumps(d)
    moved = json.loads(old)
    moved["polestar"]["known"], moved["checked"] = "v9.9.9", "2026-12-02"
    moved["foreverdb"]["known"], moved["addons"][0]["known"] = "0d0c1bb878495dbc", "bundle/v99"
    assert allowed.json_problems("watch.json", old, json.dumps(moved)) == []
    for change in (lambda x: x["polestar"].update(repo="someone/polestar"),
                   lambda x: x["foreverdb"].update(manifest="https://example.org/m.json"),
                   lambda x: x["addons"].append({"name": "x", "repo": "a/b", "known": "v1"}),
                   lambda x: x["addons"][0]["contract"].update(toc="Other.toc"),
                   lambda x: x["polestar"].update(extra=1)):
        bad = json.loads(json.dumps(d))
        change(bad)
        assert allowed.json_problems("watch.json", old, json.dumps(bad)), bad
    assert allowed.json_problems("watch.json", old, "not json")


@pytest.mark.parametrize("path", [
    "shipper/wow_stats.py",  # the Recorder's version and checksum, downloaded by players' machines
    ".github/workflows/ci.yml", "wow_forever_coach/gear.py", "web/app.js", "site/package.json", "uv.lock",
    "tests/data/fake_client.py", "tests/data/Polestar.lua", "tests/test_gear.py",
    "data/kb.lock", "data/kb/news.json", "tools/kb/allowed.py",
    "tools/craft_reference/export.py", "data/game-items.json"])
def test_anything_else_is_not_the_jobs_to_merge(path):
    assert not allowed.is_data(path) and path not in allowed.LINES and path not in allowed.VERSION_LINES
    assert not allowed.may_change(path)  # the pin: the weekly export mode's alone


def test_the_kb_documents_a_run_may_change_are_the_data_ones():
    """The KB documents a changes file may name: the data the modes write, the lanes, watch.json and
    forum-staff.json under their own rules; never the allow list, the code's rules or the professions data."""
    for name in ("news.json", "sweep.json", "research/classes.json", "research/refresh-2026-12-12.json",
                 "watch.json", "forum-staff.json", "quarantine.json"):
        assert allowed.kb_document(name), name
    for name in ("sources.json", "rules.json", "budget.json", "riding.md", "professions/favor.json",
                 "research/a/b.json", "research/../rules.json", "research/X.json"):
        assert not allowed.kb_document(name), name
    assert allowed.may_change("data/kb-changes/2026-12-12-watch-1-1.jsonl")
    assert not allowed.may_change("data/kb-changes/../kb.lock") and not allowed.may_change("data/kb-changes/x.json")
    assert allowed.may_change("data/kb.lock", "export") and not allowed.may_change("data/kb-export/rules.json", "export")


def test_every_export_the_job_runs_writes_on_the_list():
    """A new export in tools/kb/rebuild.py fails here until its output is listed (and the PR adding it says
    what reads that file)."""
    written = {o for e in rebuild.EXPORTS if e.daily or "{files}" in e.cmd for o in e.outputs}
    assert written and not [o for o in written if not allowed.is_data(o)]


def test_every_fixture_the_regen_can_move_is_on_the_list():
    """11 Dec 2026: Polestar v0.4.5.2's regen moved tests/analysis/stockade_trip.jsonl.gz, which wasn't listed,
    and the gate refused the bump. Every tracked data fixture under bump.py's DERIVED folders is listed; code
    (.py, .lua) and the hand-written quest truth are not."""
    import bump

    files = subprocess.run(["git", "ls-files", *bump.DERIVED], capture_output=True, text=True, check=True,
                           cwd=allowed.ROOT).stdout.split()
    left = [f for f in files if not allowed.is_data(f) and not f.endswith((".py", ".lua"))]
    assert "tests/analysis/stockade_trip.jsonl.gz" in files and left == ["tests/data/quests-forever/truth.txt"]


def test_every_file_a_model_mode_writes_is_on_the_list(tmp_path):
    """2026-12-04: the official run's candidate was refused before its push, `data/kb/forum-staff.json` "not on
    the list the job may merge alone", while that mode writes it. Each writer of the official, review, refresh
    and sweep modes is run into an empty KB here, and every document it writes must be one a run's changes file
    may name (tools/kb/allowed.py kb_document)."""
    from wow_forever_coach.kb import schema as kbschema

    lifecycle, community, sweep = load("lifecycle"), load("community"), load("sweep")
    tree = lifecycle.load()
    tree["history"]["weeks"] = tree["history"].get("weeks") or [{"week": "2026-01-05", "titles": ["x"]}]
    tree["community"] = tree["community"] or {"weeks": []}
    tree["endgame"] = tree["endgame"] or {"sections": []}
    with kbtest.use(tmp_path, {"sources.json": api.document("sources.json")}):
        written = set(lifecycle.write(tree))  # official, review: the lanes and digests
        assert {"news.json", "endgame.json", "community.json"} <= written
        kbschema.save_staff_posts(["https://us.forums.blizzard.com/en/wow/t/2403040/18"])
        assert api.exists("forum-staff.json")  # official and refresh: a staff post the model cited
        written |= {"forum-staff.json"}
    written |= {community.OUT, sweep.NAME, lifecycle.STATE, watch.STATE}  # review, sweep, all
    assert [p for p in sorted(written) if not allowed.kb_document(p)] == []


def test_every_file_whose_clone_line_the_bump_moves_is_line_pinned():
    """tools/kb/bump.py move_tag rewrites each clone line that names the tag: each such file is in LINES, so
    the bump never stops on its own files, and only that line may move."""
    names = _git(ROOT, "grep", "-l", "-E", "-e", r"--branch v[0-9.]+ https://github\.com/fitzforge/polestar",
                 "--", ":!tests").split()
    assert names and sorted(names) == sorted(p for p, pat in allowed.LINES.items() if pat == allowed.CLONE)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository at a main with an export, its pin and its data."""
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _git(r, "config", k, v)
    files = {"tools/polestar-tag": "v0.4.4.1\n", "tools/kb/export.py": doc(CLONE_OLD),
             "data/route-reference.json": '{"polestar": "v0.4.4.1", "steps": 120}\n',
             "shipper/wow_stats.py": 'RECORDER_VERSION = "0.4.4.1"\n'}
    for p, t in files.items():
        (r / p).parent.mkdir(parents=True, exist_ok=True)
        (r / p).write_text(t)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "main")
    monkeypatch.setattr(allowed, "ROOT", r)
    return r


def test_a_simulated_release_changes_only_listed_files(repo):
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools/polestar-tag").write_text("v0.4.5\n")
    (repo / "tools/kb/export.py").write_text(doc(CLONE_NEW))
    (repo / "data/route-reference.json").write_text('{"polestar": "v0.4.5", "steps": 131}\n')
    (repo / "tests/data").mkdir(parents=True)
    (repo / "tests/data/plan-inputs.json.gz").write_bytes(b"\x1f\x8b fixture")
    assert allowed.problems(base) == []
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Polestar v0.4.5")
    assert allowed.problems(base, "HEAD") == []
    # The same release, but it also moved the Recorder's pin: a person's call.
    (repo / "shipper/wow_stats.py").write_text('RECORDER_VERSION = "0.4.5"\n')
    got = allowed.problems(base)
    assert len(got) == 1 and "shipper/wow_stats.py" in got[0] and got[0].startswith("paths:")


# ---------------------------------------------------------------- one issue per cause, the PR rebuilt from main


class Issues:
    """web.GitHub's issue calls, in memory."""

    def __init__(self):
        self.issues, self.n = {}, 0

    def find_issue(self, marker, label):
        return next((n for n, i in self.issues.items() if i["open"] and marker in i["body"]), None)

    def create_issue(self, title, body, labels):
        self.n += 1
        self.issues[self.n] = {"title": title, "body": body, "open": True, "edits": 0}

    def edit_issue(self, number, title, body):
        self.issues[number].update(title=title, body=body, edits=self.issues[number]["edits"] + 1)

    def close_issue(self, number, comment):
        self.issues[number].update(open=False, closing=comment)

    def open(self):
        return {n: i for n, i in self.issues.items() if i["open"]}


class Hub:
    """The PR calls land.py makes through gh, in memory: PRs numbered from 9, each on its branch."""

    def __init__(self):
        self.prs, self.calls, self.commits, self.next = {}, [], {}, 9

    @property
    def pr(self):
        """The newest PR's state, None before any."""
        return self.prs[max(self.prs)]["state"] if self.prs else None

    def open_ones(self, branch=None):
        return [n for n, p in sorted(self.prs.items()) if p["state"] == "open" and branch in (None, p["branch"])]

    def __call__(self, *args, check=True, stdin=None):
        self.calls.append(args)
        out = ""
        if args[:2] == ("pr", "list"):
            if "--head" in args:
                out = json.dumps([{"number": n, "isCrossRepository": False}
                                  for n in self.open_ones(args[args.index("--head") + 1])])
            else:
                out = json.dumps([{"number": n, "headRefName": self.prs[n]["branch"], "isCrossRepository": False}
                                  for n in self.open_ones()])
        elif args[:2] == ("pr", "create"):
            n, self.next = self.next, self.next + 1
            self.prs[n] = {"branch": args[args.index("--head") + 1], "state": "open"}
            out = f"https://github.com/o/r/pull/{n}"
        elif args[:2] == ("pr", "close"):
            self.prs[int(args[2])]["state"] = "closed"
        elif args[:2] == ("pr", "view") and "commits" in args:
            out = json.dumps({"commits": self.commits.get(int(args[2]), [])})
        return subprocess.CompletedProcess(["gh", *args], 0, out, "")


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """origin with main; the run's clone with the lane's commit (a ForeverDB.net refresh) on top of it."""
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _git(work, "config", k, v)
    (work / "data/foreverdb").mkdir(parents=True)
    (work / "data/foreverdb/item-sources.json").write_text('{"rows": 7731}\n')
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "main")
    _git(work, "push", "-q", "origin", "HEAD:main")
    base = _git(work, "rev-parse", "HEAD")
    hub, issues = Hub(), Issues()
    real_sh = land.sh

    def sh(*cmd, check=True, env=None):
        if cmd[0] == "gh":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_sh(*cmd, check=check, env=env)

    monkeypatch.setattr(land, "ROOT", work)
    monkeypatch.setattr(land, "gh", hub)
    monkeypatch.setattr(land, "sh", sh)
    monkeypatch.setattr(land.web, "GitHub", lambda *a: issues)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/kb-jobs")
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    monkeypatch.delenv("KB_ISSUES_OUT", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    gates = tmp_path / "gates.json"
    state = {"base": base, "work": work, "origin": origin, "hub": hub, "issues": issues, "gates": gates,
             "why": tmp_path / "why.json", "tmp": tmp_path}

    def commit(rows: int):
        _git(work, "checkout", "-q", "-B", "kb-watch", base)
        (work / "data/foreverdb/item-sources.json").write_text(f'{{"rows": {rows}}}\n')
        _git(work, "commit", "-qam", "ForeverDB.net data: item sources and stat weights")

    def run(gates_ok=True, refused=(), shepherd=("merged", ""), committed=True):
        state["why"].unlink(missing_ok=True)
        if committed:
            commit(7758)
        else:
            _git(work, "checkout", "-q", "-B", "kb-watch", base)
        gates.write_text(json.dumps({"ok": gates_ok, "refused": list(refused)}))
        monkeypatch.setattr(land, "shepherd", lambda *a, **k: shepherd)
        return land.main(["--mode", "watch", "--branch", "kb-watch", "--base", base, "--title", "KB watch",
                          "--gates", str(gates), "--kinds", "foreverdb", "--why-out", str(state["why"])])

    state["run"] = run
    return state


def test_a_clean_update_merges_and_opens_nothing(lane):
    assert lane["run"]() == 0
    assert lane["issues"].issues == {}
    assert _git(lane["origin"], "rev-parse", "kb-watch") == _git(lane["work"], "rev-parse", "HEAD")


def test_a_stop_is_one_issue_that_says_what_to_decide_and_the_next_run_edits_it(lane):
    cause = "paths: the change touches files the job may not merge alone (tools/kb/allowed.py): `wow_forever_coach/gear.py`"
    assert lane["run"](gates_ok=False, refused=[cause]) == 1
    assert lane["run"](gates_ok=False, refused=[cause]) == 1
    (n, i), = lane["issues"].issues.items()
    assert i["open"] and i["edits"] == 1 and i["title"] == land.STOP_TITLE
    assert "wow_forever_coach/gear.py" in i["body"] and "add the path to `tools/kb/allowed.py`" in i["body"]
    assert "https://github.com/o/kb-jobs/actions/runs/77" in i["body"]
    # The kind points at that issue instead of carrying a copy of it.
    assert json.loads(lane["why"].read_text())["foreverdb"].startswith(land.PR_STOP)


def test_a_red_check_names_the_check_the_test_and_its_log(lane):
    red = ("red", "PR #9: check failed: `pytest (2)` (https://github.com/o/r/actions/runs/1/job/2); failing tests: "
                  "`tests/test_questwork.py::test_a_creature_drop_says_who_and_the_rate[287008]`")
    assert lane["run"](shepherd=red) == 1
    (n, i), = lane["issues"].issues.items()
    assert "`pytest (2)`" in i["body"] and "job/2" in i["body"] and "test_questwork.py" in i["body"]
    assert "read the value from the data or assert an invariant" in i["body"]


def test_when_main_already_holds_the_update_the_job_closes_the_pr_and_its_issue(lane):
    """2026-12-01: sam-dumont/wow-mcp#452 and sam-dumont/wow-mcp#457 merged by hand what sam-dumont/wow-mcp#455 carried; a person closed sam-dumont/wow-mcp#455 and its issues."""
    lane["run"](gates_ok=False, refused=["tests: pytest failed: `tests/test_eval_mcp.py::x`"])
    assert lane["hub"].pr == "open" and len(lane["issues"].open()) == 1
    assert lane["run"](committed=False) == 0
    assert lane["hub"].pr == "closed" and lane["issues"].open() == {}
    close = next(c for c in lane["hub"].calls if c[:2] == ("pr", "close"))
    assert "--delete-branch" in close and "main already holds" in " ".join(close)


def test_an_empty_lane_closes_nothing_when_a_kind_was_refused(lane):
    lane["run"](gates_ok=False, refused=["size: x"])
    lane["why"].write_text(json.dumps({"polestar": "licence or notice files changed"}))
    lane["gates"].write_text(json.dumps({"ok": True}))
    _git(lane["work"], "checkout", "-q", "-B", "kb-watch", lane["base"])
    assert land.main(["--mode", "watch", "--branch", "kb-watch", "--base", lane["base"], "--gates",
                      str(lane["gates"]), "--why-out", str(lane["why"])]) == 0
    assert lane["hub"].pr == "open" and len(lane["issues"].open()) == 1


PERSON = [{"oid": "1a2b3c4d5e", "authors": [{"email": land.BOT_EMAIL}]},
          {"oid": "9f8e7d6c5b", "authors": [{"email": "someone@example.org"}]}]


def test_a_pr_a_person_pushed_to_stays_theirs_and_the_run_lands_next_to_it(lane):
    """2026-12-03 and 12-04: "PR sam-dumont/wow-mcp#484 has commits a person pushed: left to them" stopped every watch run."""
    lane["run"](gates_ok=False, refused=["size: x"])
    pushed = _git(lane["origin"], "rev-parse", "kb-watch")
    lane["hub"].commits = {9: PERSON}
    assert lane["run"](gates_ok=False, refused=["size: y"]) == 1  # this run's own refusal: red, and said
    assert _git(lane["origin"], "rev-parse", "kb-watch") == pushed  # nothing force-pushed over it
    assert lane["hub"].prs[9]["state"] == "open"  # nor closed
    assert lane["hub"].prs[10] == {"branch": "kb-watch--77", "state": "open"}
    assert _git(lane["origin"], "rev-parse", "kb-watch--77") == _git(lane["work"], "rev-parse", "HEAD")
    (n, i), = lane["issues"].issues.items()
    assert "9f8e7d6c" in i["body"] and "PR #9" in i["body"] and "leaves it open for them" in i["body"]
    assert "size: y" in i["body"]
    # The next run replaces its own PR next to the person's, and merges.
    lane["hub"].commits = {9: PERSON}
    assert lane["run"]() == 0
    assert lane["hub"].prs[9]["state"] == "open" and lane["hub"].prs[10]["state"] == "closed"
    assert lane["hub"].prs[11]["branch"] == "kb-watch--77"
    assert not lane["issues"].open() and "leaves it open for them" in lane["issues"].issues[n]["closing"]


def test_a_refused_pr_is_replaced_by_the_next_run_of_its_mode(lane, monkeypatch):
    """2026-11-30 to 12-05: "PR sam-dumont/wow-mcp#488 is labelled kb-refused: a person merges or closes it" kept every run red and
    no sweep landed. Each mode's next run closes the earlier PR, says which replaces it, and opens its own."""
    work, hub = lane["work"], lane["hub"]
    monkeypatch.setattr(land, "shepherd", lambda *a, **k: ("merged", ""))

    def run(ok, refused=()):
        _git(work, "checkout", "-q", "-B", "kb-sweep", lane["base"])
        (work / "data/foreverdb/item-sources.json").write_text(f'{{"rows": {len(hub.prs)}}}\n')
        _git(work, "commit", "-qam", "kb-refresh sweep")
        lane["gates"].write_text(json.dumps({"ok": ok, "refused": list(refused)}))
        return land.main(["--mode", "sweep", "--branch", "kb-sweep", "--base", lane["base"], "--title", "KB sweep",
                          "--gates", str(lane["gates"])])

    assert run(False, ["churn: x"]) == 1
    (n, i), = lane["issues"].open().items()
    assert "churn: x" in i["body"] and i["title"] == "KB sweep: a change wasn't merged"
    assert run(False, ["churn: y"]) == 1
    assert hub.prs[9]["state"] == "closed" and hub.open_ones() == [10]
    close = next(c for c in hub.calls if c[:3] == ("pr", "close", "9"))
    assert "--delete-branch" not in close  # its branch is the one this run pushes
    said = next(c for c in hub.calls if c[:3] == ("pr", "comment", "9"))
    assert "replaced by #10" in " ".join(said)
    body = lane["issues"].issues[n]["body"]  # the same issue, edited
    assert "churn: y" in body and "closed PR #9 and replaced it with PR #10" in body
    assert run(True) == 0
    assert hub.open_ones() == [11]  # (the merge itself is shepherd's, faked here)
    assert not lane["issues"].open()


def test_no_run_waits_for_an_earlier_pr():
    """The run job no longer asks whether an earlier PR is open: every mode does its work from main."""
    text = (ROOT / ".github" / "workflows" / "kb-refresh.yaml").read_text()
    assert "--check-open" not in text and "steps.open" not in text
    assert "--check-open" not in (ROOT / "tools" / "kb" / "land.py").read_text()


# ---------------------------------------------------------------- the kinds' own issues


@pytest.fixture
def state():
    return api.document("watch.json")


class Fetch:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        v = self.pages.get(url)
        return (200, v) if v is not None else (404, b"")


class Releases(Issues):
    def __init__(self, releases):
        super().__init__()
        self.releases = releases

    def latest_release(self, repo):
        return self.releases.get(repo)

    def list_releases(self, repo):
        return []


def watch_run(state, gh, why):
    pages = {state["client_build"]["url"]: json.dumps({"version": state["client_build"]["known"]}).encode()}
    rel = {state["polestar"]["repo"]: "v9.9.9"} | {a["repo"]: a["known"] for a in state["addons"] if a.get("repo")}
    gh.releases = rel
    return watch.run(state, Fetch(pages), gh, github=True, why=why, kinds=["polestar"])


def test_a_kind_held_by_the_prs_stop_keeps_no_issue_of_its_own(state):
    gh = Releases({})
    out = watch_run(state, gh, {"polestar": "licence or notice files changed: `LICENSE-NODES.txt`"})
    assert out["did"]["polestar"] == "opened" and out["red"] == []
    out = watch_run(state, gh, {"polestar": f"{land.PR_STOP} PR #9"})
    # The kind's issue (the licence, an earlier cause) closes and points at the one stop issue.
    assert out["did"]["polestar"] == "closed" and out["red"] == ["polestar"]
    assert land.STOP_TITLE in gh.issues[1]["closing"] and gh.open() == {}
    assert watch_run(state, gh, {"polestar": f"{land.PR_STOP} PR #9"})["did"]["polestar"] == "none"


def test_a_licence_refusal_says_what_a_person_decides_once_and_the_next_run_edits_it(state):
    gh = Releases({})
    why = {"polestar": "licence or notice files changed beyond source revisions and counts: `LICENSE-NODES.txt`"}
    watch_run(state, gh, why)
    watch_run(state, gh, why)
    (n, i), = gh.issues.items()
    assert i["edits"] == 1 and "## What a person decides\nWhether the new licence or notice terms" in i["body"]
    shrink = {"polestar": "The exports failed at v9.9.9: data/craft-reference.json: tables lost rows, nothing written"}
    watch_run(state, gh, shrink)
    assert "Whether upstream really dropped those rows" in gh.issues[n]["body"] and len(gh.issues) == 1


# ---------------------------------------------------------------- what the review of sam-dumont/wow-mcp#464 found


def test_a_symlink_or_an_executable_at_a_data_path_is_not_the_jobs(repo):
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "data/kb-changes").mkdir(parents=True)
    (repo / "data/kb-changes/2026-12-12-watch-1-1.jsonl").symlink_to("../../shipper/wow_stats.py")
    (repo / "data/route-reference.json").chmod(0o755)
    got = allowed.problems(base)
    assert len(got) == 1 and "2026-12-12-watch-1-1.jsonl" in got[0] and "route-reference.json" in got[0], got
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a link and an executable")
    got = allowed.problems(base, "HEAD")
    assert len(got) == 1 and "2026-12-12-watch-1-1.jsonl" in got[0] and "route-reference.json" in got[0], got


def test_a_data_glob_stays_inside_its_folder(repo):
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tests/data/deep").mkdir(parents=True)
    (repo / "tests/data/deep/x.json").write_text("{}\n")
    (repo / "tests/data/x.json").write_text("{}\n")
    got = allowed.problems(base)
    assert len(got) == 1 and "tests/data/deep/x.json" in got[0] and "`tests/data/x.json`" not in got[0]


def test_a_fork_pr_on_a_branch_named_kb_watch_is_never_the_jobs(monkeypatch):
    """--head matches a fork's branch of the same name, and a commit's author email is anyone's to set."""
    listed = [{"number": 66, "isCrossRepository": True}, {"number": 12, "isCrossRepository": False}]
    monkeypatch.setattr(land, "gh", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(listed), ""))
    assert land.open_pr("kb-watch") == 12
    listed[:] = listed[:1]
    assert land.open_pr("kb-watch") is None


def test_the_shepherd_polls_slowly_once_its_reads_go_anonymous(monkeypatch):
    slept = []
    view = {"state": "OPEN", "mergeStateStatus": "BLOCKED", "headRefOid": "h", "runs": [],
            "checks": [{"name": "test", "status": "in_progress", "conclusion": ""}]}
    t = [0.0]

    def sleep(s):
        slept.append(s)
        t[0] += s

    monkeypatch.setitem(land.ANON, "used", True)
    out, _ = land.shepherd(5, {"test"}, deadline_s=600, view=lambda n: view, sleep=sleep, now=lambda: t[0],
                           disarm=lambda n: None)
    assert out == "stuck" and set(slept) == {land.ANON_POLL_S}
    # About three calls a poll: under the 60 an hour GitHub allows an address without a token.
    assert 3 * 3600 / land.ANON_POLL_S < 60


def test_the_exporters_words_reach_the_stop_on_any_tr(tmp_path):
    """GNU tr read the old set's `=-\\n` as a reversed range and failed, so the reason was lost."""
    sh = (TOOLS / "versions.sh").read_text()
    body = re.search(r"^said\(\) \{\n.*?^\}\n", sh, re.M | re.S).group(0)
    assert re.search(r"tr -cd '[^']*-'", body), "a '-' inside a tr set reads as a range unless it comes last"
    (tmp_path / "exports.err").write_text("craft-reference: tables lost rows: recipes 1203 -> 640 <x>\n")
    got = subprocess.run(["bash", "-c", body + 'said'], capture_output=True, text=True,
                         env={"tmp": str(tmp_path), "PATH": "/usr/bin:/bin"}, check=True).stdout
    assert "tables lost rows" in got and "1203 -" in got and "640" in got
    assert "<" not in got and ">" not in got
