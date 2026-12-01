#!/usr/bin/env python3
"""Which CI jobs a change can break (ci.yml's and pages.yml's `changes` job).

Every job used to run on every pull request and every merge: the demo build
(555 s) and its browser check (929 s), the compose kit's nine client models
(231 s), the image, Windows, the four pytest parts. The owner (2026-12-01):
the demo and the heavy checks run at release, or when the change touches
their code. Modelled on immich-memories' scripts/ci_scope.py.

The paths come from tools/change_rules.py, the table `make test-changed`
reads too, so CI and a laptop pick the same tests. Each job reads one output
in its `if:`; the pytest and browser jobs also get the test files to run.

Everything runs (`full=true`), never a silent skip, when:
- the event is not a pull request or a push (a release calls ci.yml from its
  workflow_dispatch, the button and kb-release.yml press it, a manual run,
  the daily pages build);
- there is no diff to read (a push with no `before`, an empty diff);
- a path no rule knows, or one the rules send to the whole suite (data/,
  tools/fixtures/, the lock, pyproject.toml, conftest);
- a path every job reads: any workflow or .github file, the Makefile, and
  this script and the rules table, so a pull request can't narrow its own
  checks by editing them;
- a path the knowledge base's self-merge may change (tools/kb/allowed.py):
  its PR's CI runs the whole suite, and tools/kb/land.py merges it only once
  every check on the head has passed (a skipped one stops it);
- a selected test file whose name is not a plain path (it goes into a shell
  command).

A push to main is scoped by the merged commit's own diff (`before`..`after`):
main's ruleset takes only an up-to-date branch, so it is the diff its pull
request was scoped by. immich-memories runs everything on main instead.

    python3 tools/ci_scope.py --event pull_request --base <sha> --head <sha>
    python3 tools/ci_scope.py --event pull_request --paths web/app.js
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "kb"))

import allowed  # noqa: E402  tools/kb/allowed.py: what the KB job may merge by itself
from change_rules import ROOT, is_browser, reach, select  # noqa: E402

EVAL = "tests/test_eval_mcp.py"  # ci.yml runs it on its own ("MCP answers and probes")
WINDOWS = "tests/test_windows_e2e.py"
LOGSQL = ("tests/test_logsql.py", "tests/test_ingest_fresh.py")
DEMO_TEST = "tests/test_demo_complete_browser.py"  # needs the built demo: pages.yml, release.yml
LOCAL_DEMO_TEST = "tests/test_local_demo_complete_browser.py"

# Read by every job: any change here runs everything.
EVERY_JOB = (
    ".github/*",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "tests/conftest.py",
    "tests/__init__.py",
    "tests/shard_times.json",
    "tools/ci_scope.py",
    "tools/change_rules.py",
    "tools/test_changed.py",
    "tools/kb/allowed.py",
    "tools/ci/*",
)
# The demo (site/scripts/build-demo.sh and its browser check) beyond the
# package code it imports (demo_modules): its scripts, the roster pin, the
# stores' images in the compose file, the pages, the generator, and the
# check's own files and what they import.
DEMO = (
    "site/scripts/*",
    "site/demo3d-roster.sha256",
    "deploy/compose/compose.yaml",
    "web/*",
    "dev/*",
    "tools/fixtures/*",
    DEMO_TEST,
    LOCAL_DEMO_TEST,
    "tests/demo_models.py",
    "tests/degraded.py",
    "tests/test_browser.py",
    "tests/test_model3d_browser.py",
)
# The image job's own inputs beyond what .dockerignore lets into the build.
IMAGE = (
    "Dockerfile",
    ".dockerignore",
    "deploy/*",
    "tools/image_layout_check.py",
    "tests/mcp/oidc_standin.py",
    "tests/demo_models.py",
)
# The compose kit's demo (deploy/compose/compose.demo.yaml mounts these into
# the seed) beyond the image it runs.
COMPOSE = (
    "deploy/compose/*",
    "dev/seed.py",
    "tools/fixtures/*",
    "site/demo3d-roster.sha256",
    "tests/demo_models.py",
)
SAFE = re.compile(r"^[A-Za-z0-9_./-]+$")
SHARD_TIMES = ROOT / "tests" / "shard_times.json"
PARTS = 4  # ci.yml's pytest parts for the whole suite
BROWSER_PARTS = 3  # ci.yml's browser parts
JOBS = ("pytest", "mcp_eval", "browser", "logsql", "windows", "image", "compose", "demo")

# Jobs of the workflows a pull request runs that run whatever it changes
# (tests/test_ci_scope.py: every other job reads a scope output in its `if:`).
ALWAYS_ON = {
    "ci.yml": {"changes", "test", "audit", "image-fork"},
    # build always builds the site; its demo steps read the scope.
    "pages.yml": {"changes", "visibility", "build", "deploy", "live-check"},
    "codeql.yml": {"analyze"},
    "dependency-review.yml": {"review"},
    # A pull request runs these only when its path filter names the change.
    "release.yml": {"plan", "ci", "browser", "sign", "prepare", "build", "merge", "publish", "pages"},
    "route-reference.yml": {"check"},
}


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def image_inputs() -> tuple[str, ...]:
    """What .dockerignore lets into the build (its `!` lines), as patterns."""
    out = []
    for line in (ROOT / ".dockerignore").read_text().splitlines():
        if line.startswith("!"):
            p = line[1:].strip().rstrip("/")
            out += [p, f"{p}/*"]
    return tuple(out)


def demo_modules() -> frozenset[str]:
    """The package modules the demo runs: the publisher, the UI the local
    demo and the compose kit serve, the renderer."""
    mods: set[str] = set()
    for m in ("wowstats.publish", "wowstats.ui", "wowstats.renderer"):
        mods |= reach(m)
    return frozenset(mods)


def _module(path: str) -> str | None:
    if not (path.startswith("wowstats/") and path.endswith(".py")):
        return None
    parts = Path(path).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _kb_merges(path: str) -> bool:
    return allowed.is_data(path) or path in allowed.LINES or path in allowed.JSON_KEYS or path in allowed.VERSION_LINES


def everything(why: str) -> dict:
    return {"full": True, **dict.fromkeys(JOBS, True), "pytest_files": [], "browser_files": [],
            "pytest_parts": PARTS, "browser_parts": BROWSER_PARTS, "why": [why]}


def pytest_parts(files: list[str], with_eval: bool) -> int:
    """As many parts as the selection's measured seconds need for each to
    stay within a part of the whole suite (tests/shard_times.json; a file it
    doesn't know weighs its median, as tests/conftest.py does), PARTS at most.
    The MCP file counts once per runner core, as conftest's split counts it."""
    import statistics

    times = json.loads(SHARD_TIMES.read_text())
    default = statistics.median(times.values())
    whole = sum(times.values()) + times.get(EVAL, 0) * 3
    need = sum(times.get(f, default) for f in files) + (times.get(EVAL, 0) * 4 if with_eval else 0)
    return max(1, min(PARTS, math.ceil(need / (whole / PARTS)), max(1, len(files))))


def scope(paths: list[str], event: str) -> dict:
    """{full, one bool per job in JOBS, pytest_files, browser_files, why}.
    Empty file lists with the job on mean the whole suite."""
    if event not in ("pull_request", "push"):
        return everything(f"{event}: everything runs")
    if not paths:
        return everything("no diff to read: everything runs")
    for p in paths:
        if _matches(p, EVERY_JOB):
            return everything(f"{p}: every job reads it, everything runs")
        if _kb_merges(p):
            return everything(f"{p}: on the knowledge base's self-merge list, everything runs")
    full, tests, why = select(paths)
    if full:
        return everything("; ".join(w for w in why if "FULL" in w) or "the rules ask for the whole suite")
    bad = sorted(t for t in tests if not SAFE.match(t))
    if bad:
        return everything(f"test file names that are not plain paths: {bad[:3]}")
    fast = sorted(t for t in tests if not is_browser(t))
    browser = sorted(t for t in tests if is_browser(t) and t != DEMO_TEST)
    mods = demo_modules()
    app = image_inputs()
    demo = any(_matches(p, DEMO) or _module(p) in mods for p in paths)
    image = any(_matches(p, app) or _matches(p, IMAGE) for p in paths)
    compose = image and any(_matches(p, COMPOSE) or _module(p) in mods or p.startswith(("web/", "data/"))
                            for p in paths)
    files = [t for t in fast if t != EVAL]
    return {
        "pytest_parts": pytest_parts(files, EVAL in fast),
        # More parts than files would leave a part with nothing to run.
        "browser_parts": max(1, min(BROWSER_PARTS, len(browser))),
        "full": False,
        "pytest": bool(files),
        "pytest_files": files,
        "mcp_eval": EVAL in fast,
        "browser": bool(browser),
        "browser_files": browser,
        "logsql": any(t in fast for t in LOGSQL) or "deploy/compose/compose.yaml" in paths,
        "windows": WINDOWS in fast,
        "image": image,
        "compose": compose,
        "demo": demo,
        "why": why,
    }


def outputs(found: dict) -> dict[str, str]:
    out = {k: str(found[k]).lower() for k in ("full", *JOBS)}
    out["pytest_files"] = " ".join(found["pytest_files"])
    out["pytest_shards"] = json.dumps(list(range(1, found["pytest_parts"] + 1)))
    # tests/conftest.py puts the MCP file's load on part 2 when there is one.
    out["eval_shard"] = "2" if found["pytest_parts"] >= 2 else "1"
    out["browser_shards"] = json.dumps([f"{k}/{found['browser_parts']}" for k in range(1, found["browser_parts"] + 1)])
    out["browser_files"] = " ".join(found["browser_files"])
    return out


def changed(base: str, head: str, event: str) -> list[str]:
    if not base or set(base) == {"0"}:
        return []
    # A pull request: what its branch changed since it left the base. A push:
    # what the pushed commits changed.
    rng = f"{base}...{head}" if event == "pull_request" else f"{base}..{head}"
    r = subprocess.run(["git", "diff", "--name-only", rng], cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        print(f"ci_scope: git diff {rng} failed, everything runs: {r.stderr.strip()}", file=sys.stderr)
        return []
    return sorted({p for p in r.stdout.splitlines() if p})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event", required=True)
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--paths", nargs="*", help="pretend these are the changed paths")
    args = ap.parse_args(argv)
    paths = args.paths if args.paths is not None else (
        changed(args.base, args.head, args.event) if args.event in ("pull_request", "push") else [])
    found = scope(paths, args.event)
    print("\n".join(found["why"]))
    lines = [f"{k}={v}" for k, v in outputs(found).items()]
    print("\n".join(lines))
    if sink := os.environ.get("GITHUB_OUTPUT"):
        with open(sink, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### What this change runs\n\n" + "\n".join(f"- `{k}`: {v}" for k, v in outputs(found).items()
                                                               if not k.endswith("_files")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
