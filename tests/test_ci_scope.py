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


def run(*paths: str, event: str = "pull_request") -> dict:
    return tool.scope(list(paths), event)


def ran(found: dict) -> set[str]:
    return {j for j in tool.JOBS if found[j]}


@pytest.mark.parametrize("event", ["workflow_dispatch", "workflow_call", "schedule"])
def test_anything_but_a_pull_request_or_a_push_runs_everything(event):
    found = run("docs/manual.md", event=event)
    assert found["full"] and ran(found) == set(tool.JOBS)
    assert found["pytest_files"] == [] and found["pytest_parts"] == tool.PARTS


def test_no_diff_runs_everything():
    assert run()["full"]
    assert tool.changed("0000000000000000000000000000000000000000", "HEAD", "push") == []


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
                                  "tools/polestar-tag", "THIRD_PARTY.md"])
def test_the_knowledge_base_self_merge_gets_every_check(path):
    """tools/kb/land.py merges its PR only once every check on the head
    passed, a skipped one included: its PRs run everything."""
    assert run(path)["full"]


def test_a_test_file_name_that_is_not_a_plain_path_runs_everything():
    assert run("tests/test_$(x).py")["full"]


def test_a_test_file_runs_itself_only():
    found = run("tests/test_gear.py")
    assert not found["full"] and ran(found) == {"pytest"}
    assert found["pytest_files"] == ["tests/test_gear.py"] and found["pytest_parts"] == 1


def test_docs_run_the_tests_that_read_them_and_nothing_heavy():
    found = run("docs/manual.md")
    assert ran(found) == {"pytest"}
    assert "tests/test_links.py" in found["pytest_files"]


def test_a_page_script_runs_the_browser_tests_not_the_demo():
    """The browser parts open the page; the demo's own check runs at release."""
    found = run("web/app.js")
    assert ran(found) == {"browser"}
    assert "tests/test_dashboard_browser.py" in found["browser_files"]
    assert tool.DEMO_TEST not in found["browser_files"]  # it needs the built demo: pages.yml


def test_package_code_runs_its_tests_not_the_demo_or_the_image():
    found = run("wowstats/gear.py")
    assert not found["full"] and "pytest" in ran(found)
    assert not ({"image", "compose", "demo", "browser"} & ran(found))
    assert "tests/test_gear.py" in found["pytest_files"]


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


def test_the_mcp_answers_run_alone():
    found = run("tools/eval_mcp/answers.py")
    assert found["mcp_eval"] and not found["pytest"] and tool.EVAL not in found["pytest_files"]
    assert tool.outputs(found)["eval_shard"] == "1"


def test_outputs_are_strings_the_workflow_reads():
    out = tool.outputs(run("web/app.js"))
    assert set(out) >= {"full", "pytest_files", "pytest_shards", "browser_shards", "eval_shard", *tool.JOBS}
    assert json.loads(out["pytest_shards"]) == [1]
    assert all(s.endswith("/3") for s in json.loads(out["browser_shards"]))
    full = tool.outputs(run("uv.lock"))
    assert json.loads(full["pytest_shards"]) == [1, 2, 3, 4] and full["eval_shard"] == "2"
    assert full["pytest_files"] == full["browser_files"] == ""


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
