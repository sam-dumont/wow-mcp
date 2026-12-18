"""tools/release/ci_reuse.py: a release reuses ci.yml's run on its commit only
when that run tested everything and passed (sam-dumont/wow-mcp#751)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_reuse", ROOT / "tools/release/ci_reuse.py")
reuse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reuse)
yaml = pytest.importorskip("yaml")


def job(name, conclusion="success", status="completed", steps=()):
    return {"name": name, "status": status, "conclusion": conclusion, "steps": list(steps)}


def full_run(full="success", **override):
    changes = job("changes", steps=[{"name": reuse.FULL_STEP, "conclusion": full}])
    jobs = {"changes": changes, **{n: job(n) for n in reuse.NEEDED if n != "changes"},
            **{f"pytest ({i})": job(f"pytest ({i})") for i in range(1, 5)},
            "browser": job("browser", "skipped"), "image-fork": job("image-fork", "skipped")}
    jobs.update(override)
    return list(jobs.values())


def test_a_full_green_run_is_reused():
    assert reuse.verdict(full_run()) == "green"


def test_a_scoped_run_is_never_reused():
    assert reuse.verdict(full_run(full="skipped")) == "unusable"
    assert reuse.verdict([job("changes")] + full_run()[1:]) == "unusable"  # a run from before the mark


@pytest.mark.parametrize("name", ["test", "windows", "image", "audit", "logsql", "pytest (3)"])
def test_a_failed_job_of_a_full_run_stops_the_release(name):
    assert reuse.verdict(full_run(**{name: job(name, "failure")})) == "red"


@pytest.mark.parametrize("name", ["windows", "image"])
def test_a_cancelled_or_missing_job_is_not_green(name):
    assert reuse.verdict(full_run(**{name: job(name, "cancelled")})) == "unusable"
    assert reuse.verdict([j for j in full_run() if j["name"] != name]) == "unusable"


def test_a_run_still_going_is_waited_for():
    assert reuse.verdict(full_run(image=job("image", None, "in_progress"))) == "pending"
    assert reuse.verdict([job("changes", None, "queued")]) == "pending"
    assert reuse.decide(["unusable", "pending"]) is None


def test_green_wins_then_red_then_the_release_runs_it():
    assert reuse.decide(["red", "green"]) == "green"
    assert reuse.decide(["unusable", "red"]) == "red"
    assert reuse.decide(["unusable"]) == reuse.decide([]) == "none"


def test_ci_yml_marks_a_full_run_and_release_yml_reads_it():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    mark = next(s for s in ci["changes"]["steps"] if s.get("name") == reuse.FULL_STEP)
    assert mark["if"] == "steps.scope.outputs.full == 'true'"
    assert set(reuse.NEEDED) <= set(ci)
    rel = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    assert "needs.reuse.outputs.green != 'true'" in rel["ci"]["if"]
    # A skipped ci counts for sign and build only when reuse found it green.
    for name in ("sign", "build"):
        assert "needs.ci.result == 'skipped' && " in rel[name]["if"]
        assert "needs.reuse.outputs.green == 'true'" in rel[name]["if"]
