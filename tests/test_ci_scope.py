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


@pytest.mark.parametrize("path", ["data/kb/news.json", "data/forever-reference.json", "tests/data/x.json",
                                  "tools/polestar-tag", "THIRD_PARTY.md", "tests/slices/golden.json"])
def test_the_knowledge_base_self_merge_gets_every_check(path):
    """tools/kb/land.py merges its PR only once every check on the head
    passed, a skipped one included: its PRs run everything."""
    assert run(path)["full"]


def test_a_test_file_name_that_is_not_a_plain_path_runs_everything():
    assert run("tests/test_$(x).py")["full"]


# The review of #473 at 0ce7643f: each case a check the scope left out.

@pytest.mark.parametrize("path", ["wowstats/dataversions.py", "wowstats/notice.py", "tests/degraded.py",
                                  "web/app.js", "docs/install.md"])
def test_a_deleted_file_that_isnt_a_test_runs_everything(path):
    """What imported or read it is no longer in the tree to ask."""
    assert run(deleted=(path,))["full"]


def test_a_rename_is_its_old_name_deleted(tmp_path, monkeypatch):
    """git diff's rename detection printed only the new name of
    wowstats/notice.py; --no-renames gives both, the old one deleted."""
    import subprocess

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "wowstats").mkdir()
    (tmp_path / "wowstats" / "notice.py").write_text("x = 1\n" * 50)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    git("mv", "wowstats/notice.py", "wowstats/notices.py")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b")
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    paths, deleted = tool.changed("HEAD~1", "HEAD", "push")
    assert paths == ["wowstats/notice.py", "wowstats/notices.py"] and deleted == {"wowstats/notice.py"}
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
    ("docs/self-host/how-i-run-it.md", "tests/test_docs_values.py"),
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
    found = run("wowstats/gear.py")
    assert not found["full"] and "tests/test_gear.py" in files(found)
    assert not ({"image", "compose", "demo"} & ran(found))


@pytest.mark.parametrize("path", ["wowstats/publish.py", "wowstats/pictures.py", "wowstats/static.py",
                                  "site/pages/demo.md", "tests/test_demo_complete_browser.py"])
def test_the_code_that_is_the_demo_runs_it(path):
    assert run(path)["demo"]


@pytest.mark.parametrize("path", ["wowstats/model3d.py", "wowstats/renderer.py", "web/model3d/view.js"])
def test_the_model_code_runs_the_demo_the_kit_and_the_image(path):
    assert {"demo", "compose", "image"} <= ran(run(path))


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
    out = tool.outputs(run("wowstats/gear.py"))
    shards, parts = json.loads(out["pytest_shards"]), json.loads(out["pytest_part_files"])
    assert set(parts) <= {str(k) for k in shards} and all(parts.values())
    bout = tool.outputs(run("web/app.js"))
    assert set(json.loads(bout["browser_part_files"])) == set(json.loads(bout["browser_shards"]))


def tracked_sources() -> list[str]:
    import subprocess

    out = subprocess.run(["git", "ls-files", "wowstats", "web", "shipper", "tools", "tests", "docs", "site/scripts",
                          "dev"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [f for f in out if f.endswith((".py", ".js", ".css", ".md", ".html", ".json", ".sh", ".mjs"))]


def oracle(path: str) -> set[str]:
    """Test files that read the path (its file name in their source) or
    import it (a wowstats module in their own imports)."""
    name, mod = Path(path).name, None
    if path.startswith("wowstats/") and path.endswith(".py"):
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
