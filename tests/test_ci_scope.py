"""tools/ci_scope.py: which CI jobs a change runs. Each rule, the fallbacks
to a full run, and a guard that no job of a pull request's workflows runs
outside the scope unless it is declared always-on."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_scope_tool", ROOT / "tools" / "ci_scope.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

WORKFLOWS = ROOT / ".github" / "workflows"
PR_EVENTS = {"pull_request", "pull_request_target"}


def run(*paths: str, event: str = "pull_request", deleted: tuple[str, ...] = ()) -> dict:
    return tool.scope([*paths, *deleted], event, frozenset(deleted))


def ran(found: dict) -> set[str]:
    return {j for j in tool.JOBS if found[j]}


def files(found: dict) -> set[str]:
    return {f for part in found["pytest_parts"] for f in part}


def bfiles(found: dict) -> set[str]:
    return {f for part in found["browser_parts"] for f in part}


@pytest.mark.parametrize("event", ["workflow_dispatch", "workflow_call", "schedule", "no-scope-at-base"])
def test_anything_but_a_pull_request_or_a_push_runs_everything(event):
    found = run("docs/manual.md", event=event)
    assert found["full"] and ran(found) == set(tool.JOBS)
    out = tool.outputs(found)
    assert json.loads(out["pytest_shards"]) == [1, 2, 3, 4] and out["eval_shard"] == "2"
    assert out["pytest_part_files"] == out["browser_part_files"] == "{}"


def test_no_diff_runs_everything():
    assert run()["full"]
    assert tool.changed("0" * 40, "HEAD", "push") == ([], frozenset())


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", ".github/required-checks.txt", "uv.lock", "pyproject.toml", "Makefile",
    "tests/conftest.py", "tests/shard_times.json", "tools/ci/browser_packages.sh",
    # The scope and its rules: a pull request can't narrow its own checks.
    "tools/ci_scope.py", "tools/change_rules.py", "tools/test_changed.py", "tools/kb/allowed.py",
])
def test_what_every_job_reads_runs_everything(path):
    found = run("docs/manual.md", path)
    assert found["full"] and ran(found) == set(tool.JOBS)


def test_an_unknown_path_runs_everything():
    assert run("somewhere/new.txt")["full"]


@pytest.mark.parametrize("path", ["data/kb-changes/2026-12-12-watch-1.jsonl", "data/forever-reference.json", "tests/data/x.json",
                                  "tools/polestar-tag", "THIRD_PARTY.md", "tests/slices/golden.json"])
def test_the_knowledge_base_self_merge_gets_every_check(path):
    """tools/kb/land.py merges its PR only once every check on the head
    passed, a skipped one included: its PRs run everything."""
    assert run(path)["full"]


def test_a_test_file_name_that_is_not_a_plain_path_runs_everything():
    assert run("tests/test_$(x).py")["full"]


# The review of sam-dumont/wow-mcp#473 at 0ce7643f: each case a check the scope left out.

@pytest.mark.parametrize("path", ["wow_forever_coach/dataversions.py", "wow_forever_coach/notice.py", "tests/degraded.py",
                                  "web/app.js", "docs/install.md"])
def test_a_deleted_file_that_isnt_a_test_runs_everything(path):
    """What imported or read it is no longer in the tree to ask."""
    assert run(deleted=(path,))["full"]


def test_a_rename_is_its_old_name_deleted(tmp_path, monkeypatch):
    """git diff's rename detection printed only the new name of
    wow_forever_coach/notice.py; --no-renames gives both, the old one deleted."""
    import subprocess

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "wow_forever_coach").mkdir()
    (tmp_path / "wow_forever_coach" / "notice.py").write_text("x = 1\n" * 50)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    git("mv", "wow_forever_coach/notice.py", "wow_forever_coach/notices.py")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b")
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    paths, deleted = tool.changed("HEAD~1", "HEAD", "push")
    assert paths == ["wow_forever_coach/notice.py", "wow_forever_coach/notices.py"] and deleted == {"wow_forever_coach/notice.py"}
    assert run(*paths[1:], deleted=tuple(deleted))["full"]


@pytest.mark.parametrize("helper, user", [
    ("tests/testchar.py", "tests/test_fight_metrics.py"),
    ("tests/mcp/fakes.py", "tests/mcp/test_tools.py"),
    ("tests/slices/harness.py", "tests/slices/test_slices.py"),
])
def test_a_test_helper_runs_the_tests_that_import_it(helper, user):
    found = run(helper)
    assert found["full"] or (user in files(found) and helper not in files(found))


@pytest.mark.parametrize("helper", ["tests/nodns.py", "tests/sealed.py", "tests/derived.py", "tests/degraded.py"])
def test_a_helper_the_top_conftest_reaches_runs_everything(helper):
    assert run(helper)["full"]


def test_a_sub_conftest_runs_the_tests_under_it():
    found = run("tests/mcp/conftest.py")
    under = {str(p.relative_to(ROOT)) for p in (ROOT / "tests" / "mcp").rglob("test_*.py")}
    assert found["full"] or (under - {t for t in under if "browser" in t}) <= files(found)


def test_web_files_run_the_tests_that_read_them():
    found = run("web/app.js")
    assert "tests/test_bis_tier_node.py" in files(found) and found["pytest"]
    assert "tests/test_dashboard_browser.py" in bfiles(found)
    assert tool.DEMO_TEST not in bfiles(found)  # it needs the built demo: pages.yml


@pytest.mark.parametrize("doc, reader", [
    ("docs/install.md", "tests/test_docs_values.py"),
    ("docs/install.md", "tests/test_addon_lists.py"),
    ("docs/kb.md", "tests/test_kb_verbatim.py"),
])
def test_docs_run_every_test_that_reads_them(doc, reader):
    found = run(doc)
    assert reader in files(found) and not ({"image", "compose", "demo"} & ran(found))


def test_a_deleted_test_file_is_never_handed_to_pytest():
    gone = "tests/test_" + "zz" + "gone.py"  # named by no file, this one included
    found = run(deleted=(gone,))
    assert not found["full"] and not found["pytest"] and files(found) == set()


def test_a_deleted_test_file_another_test_names_runs_everything():
    assert run(deleted=("tests/test_demo_complete_browser.py",))["full"]


def test_a_test_file_runs_itself_and_its_readers():
    found = run("tests/test_gear.py")
    assert "tests/test_gear.py" in files(found) and "tests/test_public_scan.py" in files(found)
    assert not ({"image", "compose", "demo", "browser"} & ran(found))


def test_package_code_runs_its_tests_not_the_demo_or_the_image():
    found = run("wow_forever_coach/crafting.py")
    assert not found["full"] and "tests/test_crafting.py" in files(found)
    assert not ({"image", "compose", "demo"} & ran(found))


@pytest.mark.parametrize("path", ["wow_forever_coach/buildproc.py", "web/app.js", "shipper/wow_stats.py", "README.md"])
def test_a_push_to_main_that_changes_what_the_image_carries_builds_and_smoke_tests_it(path):
    """0.16.14: sam-dumont/wow-mcp#883's builder processes couldn't start on the image's
    read-only root, and main's merge had skipped the image job."""
    assert run(path, event="push")["image"]
    assert not run("tests/test_gear.py", event="push")["image"]


def test_every_path_the_image_carries_builds_it_on_main():
    """.dockerignore's `!` lines are what the image holds: each one, changed
    on main, builds the image (data/ and the lock by running everything)."""
    kept = [ln[1:].rstrip("/") for ln in (ROOT / ".dockerignore").read_text().splitlines() if ln.startswith("!")]
    assert kept
    for entry in kept:
        path = entry if (ROOT / entry).is_file() else f"{entry}/x.py"
        assert run(path, event="push")["image"], entry


def test_a_gear_rule_change_alone_runs_the_demo_check():
    """sam-dumont/wow-mcp#476 changed the badge rules in wow_forever_coach/gear/ and the demo check's
    failures showed only on a later push (sam-dumont/wow-mcp#483)."""
    found = run("wow_forever_coach/gear/bis.py")
    assert found["demo"] and not found["full"] and "tests/test_gear.py" in files(found)
    assert not ({"image", "compose"} & ran(found))


@pytest.mark.parametrize("path", ["wow_forever_coach/publish.py", "wow_forever_coach/pictures.py", "wow_forever_coach/static.py",
                                  "site/pages/demo.md", "tests/test_demo_complete_browser.py",
                                  "web/app.js", "wow_forever_coach/ui.py", "wow_forever_coach/views.py"])
def test_the_code_that_is_the_demo_runs_it(path):
    assert run(path)["demo"]


@pytest.mark.parametrize("path", ["wow_forever_coach/model3d.py", "wow_forever_coach/renderer.py", "web/model3d/view.js"])
def test_the_model_code_runs_the_demo_the_kit_and_the_image(path):
    assert {"demo", "compose", "image"} <= ran(run(path))


@pytest.mark.parametrize("path", ["wow_forever_coach/ui.py", "wow_forever_coach/prebuilt.py", "wow_forever_coach/answerdeps.py",
                                  "wow_forever_coach/upstream.py"])
def test_what_keeps_or_drops_a_served_answer_runs_the_kit_on_a_pull_request(path):
    """sam-dumont/wow-mcp#965 moved the data mark in wow_forever_coach/ui.py and upstream.py; its pull request skipped the kit, and the
    release's nine-model check got 500s for "chars"."""
    assert {"compose", "image"} <= ran(run(path))


def test_the_kits_demo_file_runs_the_image_and_the_kit_not_the_demo():
    found = run("deploy/compose/compose.demo.yaml")
    assert {"image", "compose"} <= ran(found) and not found["demo"]
    assert run("Dockerfile")["full"]  # the rules send it to the whole suite


def test_the_shipper_runs_its_tests_and_windows_only():
    found = run("shipper/wow_stats.py")
    assert {"pytest", "windows"} <= ran(found)
    assert not ({"image", "compose", "demo", "browser"} & ran(found))


def test_the_demo_script_runs_the_demo_not_the_image():
    found = run("site/scripts/demo.py")
    assert found["demo"] and not found["image"] and not found["compose"]


def test_the_compose_file_runs_logsql_and_the_kit():
    found = run("deploy/compose/compose.yaml")
    assert {"logsql", "image", "compose", "demo"} <= ran(found)


def test_the_mcp_answers_run_alone_in_part_one():
    found = run("tools/eval_mcp/answers.py")
    assert found["mcp_eval"] and tool.EVAL not in files(found)
    out = tool.outputs(found)
    assert out["eval_shard"] == "1" and 1 in json.loads(out["pytest_shards"])


def test_each_scoped_part_names_its_files():
    out = tool.outputs(run("wow_forever_coach/gear/bis.py"))
    shards, parts = json.loads(out["pytest_shards"]), json.loads(out["pytest_part_files"])
    assert set(parts) <= {str(k) for k in shards} and all(parts.values())
    bout = tool.outputs(run("web/app.js"))
    assert set(json.loads(bout["browser_part_files"])) == set(json.loads(bout["browser_shards"]))


def tracked_sources() -> list[str]:
    import subprocess

    out = subprocess.run(["git", "ls-files", "wow_forever_coach", "web", "shipper", "tools", "tests", "docs", "site/scripts",
                          "dev"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [f for f in out if f.endswith((".py", ".js", ".css", ".md", ".html", ".json", ".sh", ".mjs"))]


def oracle(path: str) -> set[str]:
    """Test files that read the path (its file name in their source) or
    import it (a wow_forever_coach module in their own imports)."""
    name, mod = Path(path).name, None
    if path.startswith("wow_forever_coach/") and path.endswith(".py"):
        parts = Path(path).with_suffix("").parts
        mod = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    return {t for t in tool.all_tests() if t != path and (
        name in tool.text_of(t) or (mod and mod in tool.direct_imports(t)))}


def test_every_file_reaches_every_test_that_reads_or_imports_it():
    """Each tracked source or test file alone, changed, deleted, or renamed
    (its old name deleted): a full run, or every test that names or imports
    it is selected. About 12 s: one selection per file."""
    missed = []
    for path in tracked_sources():
        want = {t for t in oracle(path) if t != tool.DEMO_TEST}
        for deleted in ((), (path,)):
            found = run(*([] if deleted else [path]), deleted=deleted)
            if found["full"]:
                continue
            got = files(found) | bfiles(found) | ({tool.EVAL} if found["mcp_eval"] else set())
            if not want <= got:
                missed.append(f"{path} {'deleted' if deleted else 'changed'}: {sorted(want - got)[:3]}")
    assert not missed, missed[:20]


# ---------------------------------------------------------------- the guard

def pr_workflows():
    for path in sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")]):
        doc = yaml.safe_load(path.read_text()) or {}
        on = doc.get(True, doc.get("on"))
        events = {on} if isinstance(on, str) else set(on or [])
        if events & PR_EVENTS:
            yield path.name, doc.get("jobs") or {}


def reads_scope(expr: object) -> bool:
    return isinstance(expr, str) and "needs.changes.outputs." in expr


def test_every_pull_request_job_is_always_on_or_scoped():
    """A new heavy job can't be added unscoped: it reads the scope in its
    `if:` or is named in tools/ci_scope.py's ALWAYS_ON."""
    wrong = []
    for wf, jobs in pr_workflows():
        always = tool.ALWAYS_ON.get(wf, set())
        for job_id, job in jobs.items():
            if job_id in always:
                continue
            if not reads_scope(job.get("if")) or "changes" not in ([job.get("needs")] if isinstance(
                    job.get("needs"), str) else job.get("needs") or []):
                wrong.append(f"{wf}: {job_id}")
    assert not wrong, f"read needs.changes.outputs in `if:`, or add to ALWAYS_ON: {wrong}"


def test_always_on_names_only_jobs_that_exist():
    have = dict(pr_workflows())
    stale = [f"{wf}: {j}" for wf, jobs in tool.ALWAYS_ON.items() for j in jobs if j not in have.get(wf, {})]
    assert not stale


HEAVY = ("build-demo.sh", "test_demo_complete_browser", "docker compose", "playwright install")


def test_heavy_steps_in_always_on_jobs_read_the_scope():
    """The demo, its browser check and the compose kit inside jobs that always
    run (pages' build, ci's image) still wait for the scope."""
    wrong = []
    for wf in ("ci.yml", "pages.yml"):
        jobs = dict(pr_workflows())[wf]
        for job_id, job in jobs.items():
            for step in job.get("steps") or []:
                text = str(step.get("run", ""))
                if any(h in text for h in HEAVY) and not (reads_scope(step.get("if")) or reads_scope(job.get("if"))):
                    wrong.append(f"{wf}: {job_id}: {step.get('name') or text[:40]}")
    assert not wrong, wrong


def test_pages_pull_request_filter_is_the_demo_and_the_site():
    """pages.yml starts on a pull request for the demo's code (DEMO) and the
    site's (SITE), and nothing else: one list, written twice, kept equal."""
    doc = yaml.safe_load((WORKFLOWS / "pages.yml").read_text())
    on = doc.get(True, doc.get("on"))
    filt = {p.replace("/**", "/*") for p in on["pull_request"]["paths"]}
    assert filt == set(tool.DEMO) | set(tool.SITE)


def pages_jobs() -> dict:
    return yaml.safe_load((WORKFLOWS / "pages.yml").read_text())["jobs"]


def test_pages_deploys_only_once_every_demo_check_passed():
    """sam-dumont/wow-mcp#724 split the one `build` job into the demo's build, its checks and
    the site: the deploy still waits for the checks, and its `if:` holds no
    status function, so a failed or skipped check skips it."""
    jobs = pages_jobs()
    deploy = jobs["deploy"]
    checks = {j for j, job in jobs.items() if any("pytest" in str(s.get("run", "")) for s in job.get("steps") or [])}
    assert checks == {"demo-check", "local-demo-check"}
    assert checks | {"build"} <= set(deploy["needs"])
    assert not any(f in deploy["if"] for f in ("always()", "cancelled()", "failure()"))


def test_pages_checks_split_by_measured_load():
    """The demo's tests run one engine per job, on the demo job's artifact;
    the local kit (327 s setup, once per process) runs whole beside the
    demo's build: it doesn't wait for it."""
    jobs = pages_jobs()
    check = jobs["demo-check"]
    assert "demo" in check["needs"] and check["strategy"]["matrix"]["engine"] == ["chromium", "webkit"]
    step = next(s for s in check["steps"] if tool.DEMO_TEST in str(s.get("run", "")))
    assert tool.LOCAL_DEMO_TEST not in step["run"] and step["env"]["WOW_DEMO_ENGINES"] == "${{ matrix.engine }}"
    local = jobs["local-demo-check"]
    assert "demo" not in local["needs"]
    assert not any(tool.DEMO_TEST in str(s.get("run", "")) for s in local["steps"])


def test_only_mains_pages_demo_job_saves_the_browser_packages():
    """sam-dumont/wow-mcp#727: one writer of the browser-debs cache, pages.yml's demo job on
    main; every other job only restores."""
    savers = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for job_id, job in (yaml.safe_load(path.read_text()).get("jobs") or {}).items():
            for s in job.get("steps") or []:
                uses = str(s.get("uses", ""))
                if "browser-debs" in str(s.get("with", {}).get("path", "")) and uses.startswith("actions/cache"):
                    assert not uses.startswith("actions/cache@"), f"{path.name}: {job_id} saves on every run"
                    if uses.startswith("actions/cache/save@"):
                        savers.append((path.name, job_id, s.get("if", "")))
    assert len(savers) == 1 and savers[0][:2] == ("pages.yml", "demo")
    assert "github.ref == 'refs/heads/main'" in savers[0][2]


# ------------------------------------------- files the product reads

def test_a_page_file_reaches_the_tests_of_the_modules_that_serve_it():
    """Review of 81d85e89: web/index.html's bar block broke three tests in
    tests/test_bar.py (wow_forever_coach/bar.py fills it through the server), and the
    scope didn't select them."""
    found = run("web/index.html")
    assert found["full"] or "tests/test_bar.py" in files(found)


def grep_reach(path: str) -> set[str]:
    """Independent of the rules: `git grep` for the file's name over the
    product, then one hop to the tests that import a module it found (the
    module's dotted name or `import <stem>` in the test's source)."""
    import re
    import subprocess

    name = Path(path).name
    mods = subprocess.run(["git", "grep", "-l", "-F", name, "--", "wow_forever_coach", "shipper", "tools"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    out = set()
    for m in (m for m in mods if m.endswith(".py")):
        dotted = Path(m).with_suffix("").as_posix().replace("/", ".")
        stem = Path(m).stem
        parent = dotted.rpartition(".")[0]
        pat = re.compile(rf"{re.escape(dotted)}\b|^\s*(from|import)\s+{re.escape(stem)}\b|"
                         rf"^\s*from\s+{re.escape(parent)}\s+import\b[^\n]*\b{re.escape(stem)}\b", re.M)
        out |= {t for t in tool.all_tests() if pat.search(tool.text_of(t))}
    return out


def product_files() -> list[str]:
    import subprocess

    out = subprocess.run(["git", "ls-files", "web", "wow_forever_coach", "deploy"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.split()
    return [f for f in out if not f.endswith(".py")]


def test_every_file_the_product_reads_reaches_the_tests_of_its_readers():
    """Each non-Python file under web/, wow_forever_coach/ and deploy/: a full run, or
    every test the grep finds (a different mechanism from the rules')."""
    missed = []
    for path in product_files():
        found = run(path)
        if found["full"]:
            continue
        got = files(found) | bfiles(found) | ({tool.EVAL} if found["mcp_eval"] else set())
        want = grep_reach(path) - {tool.DEMO_TEST}
        if not want <= got:
            missed.append(f"{path}: {sorted(want - got)[:3]}")
    assert not missed, missed[:20]


# ------------------------------------------- outputs the base script may not write

FULL_TERM = "needs.changes.outputs.full == 'true'"


def scoped_conditions():
    for wf in ("ci.yml", "pages.yml"):
        for job_id, job in dict(pr_workflows())[wf].items():
            yield wf, job_id, "job", job.get("if")
            for step in job.get("steps") or []:
                yield wf, job_id, step.get("name") or str(step.get("run", step.get("uses", "")))[:40], step.get("if")


def test_every_scoped_condition_also_takes_full():
    """A condition on a scope output also accepts `full`, which every
    version of the script writes."""
    wrong = [f"{wf}: {job}: {where}" for wf, job, where, cond in scoped_conditions()
             if reads_scope(cond) and FULL_TERM not in cond]
    assert not wrong, wrong


def test_every_parsed_output_falls_back_on_a_full_run():
    """fromJSON of an output the base script didn't write fails the job: on a
    full run each parse takes this file's own value instead."""
    import re

    for wf in ("ci.yml", "pages.yml"):
        text = (WORKFLOWS / wf).read_text()
        for m in re.finditer(r"fromJSON\(([^)]*)", text):
            if "needs.changes.outputs" in m.group(1):
                assert m.group(1).startswith(f"{FULL_TERM} && "), f"{wf}: fromJSON({m.group(1)}"


def evaluate(expr: str, outputs: dict[str, str], shard: object = None) -> object:
    """GitHub's expression syntax for the shapes these workflows use, as a
    pull request in this repository sees it."""
    import re

    e = expr.strip()
    if e.startswith("${{") and e.endswith("}}"):
        e = e[3:-2]
    e = re.sub(r"needs\.changes\.outputs\.(\w+)", lambda m: repr(outputs.get(m.group(1), "")), e)
    e = (e.replace("vars.PUBLIC_REPOSITORY", "'r'").replace("github.event_name", "'pull_request'")
         .replace("github.event.pull_request.head.repo.full_name", "'r'").replace("github.repository", "'r'")
         .replace("!cancelled()", "True").replace("matrix.shard", repr(shard)).replace("fromJSON(", "json.loads(")
         .replace("format('{0}', ", "str(").replace("&&", " and ").replace("||", " or "))
    e = re.sub(r"!(?!=)", " not ", e)
    return eval(e, {"json": json})  # noqa: S307 - the workflows' own expressions


@pytest.mark.parametrize("missing", [k for k in tool.outputs(tool.everything("x")) if k != "full"])
def test_a_full_run_whose_base_lacks_an_output_still_runs_every_job(missing):
    """The base commit's script may predate an output the pull request's
    workflow reads: on a full run every scoped job and step still runs, and
    every matrix still has all its parts."""
    out = {k: v for k, v in tool.outputs(tool.everything("x")).items() if k != missing}
    for wf in ("ci.yml", "pages.yml"):
        for job_id, job in dict(pr_workflows())[wf].items():
            if reads_scope(job.get("if")):
                assert evaluate(job["if"], out), f"{wf}: {job_id} skipped without {missing}"
            matrix = (job.get("strategy") or {}).get("matrix") or {}
            shards = evaluate(matrix["shard"], out) if "shard" in matrix else [None]
            assert shards in ([1, 2, 3, 4], ["1/3", "2/3", "3/3"], [None]), (job_id, shards)
            for step in job.get("steps") or []:
                cond = step.get("if")
                # The icon cache's save also asks hashFiles: not a check.
                if reads_scope(cond) and "MCP" not in str(step.get("name")) and "hashFiles" not in cond:
                    assert all(evaluate(cond, out, s) for s in shards), f"{wf}: {job_id}: {cond}"


# ------------------------------------------- a new file no module reads

import change_rules  # noqa: E402  on the path through tools/ci_scope.py


def test_the_scopes_own_files_are_not_readers():
    """The rules name every folder; as readers they would read everything."""
    assert not set(change_rules.product_modules()) & {"tools/change_rules.py", "tools/ci_scope.py", "tools/test_changed.py"}


def test_a_new_file_in_deploy_no_module_reads_runs_everything():
    assert run("deploy/zz-unread.conf")["full"]


@pytest.mark.parametrize("path, server", [
    # These folders have a module that serves or ships any file in them, so
    # a new file there is read by it, never unread.
    ("web/zz-unread.css", "wow_forever_coach/ui.py"),             # serves web/<name>
    ("shipper/zz-unread.txt", "wow_forever_coach/account.py"),    # serves shipper/<name> to installers
    ("wow_forever_coach/zz-unread.json", "tools/manual/generate.py"),  # walks wow_forever_coach/
])
def test_a_new_file_in_a_served_folder_reaches_the_module_that_serves_it(path, server):
    assert server in change_rules.product_readers(path)
    found = run(path)
    assert found["full"] or found["pytest"]


def test_a_served_folder_with_no_reader_would_run_everything(monkeypatch):
    """The fallback itself: with no module reading the file, a path in each
    served folder runs everything."""
    monkeypatch.setattr(change_rules, "product_readers", lambda path: ())
    for folder in ("web", "shipper", "deploy", "wow_forever_coach"):
        assert run(f"{folder}/zz-unread.conf")["full"], folder


# ------------------------------------------------------------ the required gate

def test_the_gate_needs_and_reads_every_test_job():
    """Every ci.yml job that runs tests and isn't a required check of its own
    is in the `test` gate's needs, its result checked by a step: sam-dumont/wow-mcp#770 merged
    with `browser (3/3)` red because the gate didn't need the browser parts."""
    jobs = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())["jobs"]
    required = {line.strip() for line in (ROOT / ".github" / "required-checks.txt").read_text().splitlines()
                if line.strip() and not line.startswith("#")}
    gate = jobs["test"]
    runs = " ".join(str(step.get("run", "")) for step in gate["steps"])
    test_jobs = {job_id for job_id, job in jobs.items() if job_id != "test" and job_id not in required
                 and any("pytest" in str(step.get("run", "")) for step in job.get("steps") or [])}
    assert {"pytest", "browser", "logsql"} <= test_jobs
    assert test_jobs <= set(gate["needs"]), f"the gate must need: {sorted(test_jobs - set(gate['needs']))}"
    unread = [j for j in test_jobs if f"needs.{j}.result" not in runs]
    assert not unread, f"the gate must check these results: {unread}"


# ------------------------------------------------------- a release commit (sam-dumont/wow-mcp#751)


@pytest.fixture
def bump(tmp_path, monkeypatch):
    """A repository with the files a release commit writes, at the base; release(version) commits the bump."""
    release = __import__("sys").modules["release"]  # tools/release/release.py, as the scope imported it
    import shutil
    import subprocess

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()

    for rel in tool.RELEASE_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    monkeypatch.setattr(tool, "ROOT", tmp_path)

    def commit(version=None, extra=None):
        if version:
            release.apply(tmp_path, release.Version.parse(version))
            (tmp_path / tool.SIGNATURE).write_text('{"statement": "' + version + '"}\n')
        for path, line in (extra or {}).items():
            with (tmp_path / path).open("a") as f:
                f.write(line)
        git("add", "-A")
        git("commit", "-qm", "release")
        paths = git("diff", "--name-only", "HEAD~1", "HEAD").split()
        return tool.release_bump("HEAD~1", "HEAD", "push", paths), paths
    return commit


def test_a_release_commit_runs_only_its_version_tests(bump):
    ok, paths = bump("99.0.0")
    assert ok and set(paths) == tool.RELEASE_FILES
    found = tool.scope(paths, "pull_request", release=True)
    assert not found["full"] and ran(found) == {"pytest"}
    assert files(found) == set(tool.RELEASE_TESTS) and all((ROOT / t).is_file() for t in tool.RELEASE_TESTS)
    out = tool.outputs(found)
    assert out["windows"] == out["image"] == out["browser"] == out["logsql"] == "false"


@pytest.mark.parametrize("extra", [
    {"pyproject.toml": "\n[tool.x]\ny = 1\n"},  # beside the version line, in a file it writes
    {"uv.lock": "\n# x\n"},
])
def test_anything_beside_the_version_line_is_no_release_commit(bump, extra):
    ok, paths = bump("99.0.0", extra)
    assert not ok
    assert tool.scope(paths, "pull_request", release=ok)["full"]


def test_a_file_a_release_never_writes_is_no_release_commit(bump, tmp_path):
    (tmp_path / "wow_forever_coach").mkdir(exist_ok=True)
    (tmp_path / "wow_forever_coach" / "x.py").write_text("x = 1\n")
    ok, paths = bump("99.0.0")
    assert not ok and "wow_forever_coach/x.py" in paths
    # And the scope never takes the flag for more than the release's files.
    assert tool.scope([*paths], "pull_request", release=True)["full"]


def test_the_signature_alone_is_no_release_commit(bump):
    ok, _ = bump(extra={tool.SIGNATURE: "\n"})
    assert not ok
