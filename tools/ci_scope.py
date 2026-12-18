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

A release commit (release.yml's pull request, and its push to main) runs only
the tests of what it moves: when every changed file is one `release.py apply`
writes or the shipper's signature, and each of those differs from the base on
its version line alone (release_bump), the version and signature tests run
and nothing else. release.yml ran the whole suite and the browsers on the
same tree before it opened the pull request (sam-dumont/wow-mcp#751).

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
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Appended, not first: a file in tools/ named like a standard module can't
# stand in for it. CI runs this file from the base commit's tools/ with
# `python3 -I` (ci.yml's changes job), and the pull request's tree is only read.
sys.path.append(str(HERE))
sys.path.append(str(HERE / "kb"))
sys.path.append(str(HERE / "release"))

import allowed  # noqa: E402  tools/kb/allowed.py: what the KB job may merge by itself
from change_rules import ROOT, all_tests, direct_imports, is_browser, select, text_of  # noqa: E402, F401
from release import TARGETS as RELEASE_LINES  # noqa: E402  the files and lines a release commit rewrites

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
# The renderer and the 3D model code: the demo's pictures and 3D view, the
# compose kit's nine dressed models, the renderer image.
MODELS = (
    "wow_forever_coach/renderer.py",
    "wow_forever_coach/model3d.py",
    "wow_forever_coach/character3d.py",
    "wow_forever_coach/assets.py",
    "web/model3d/*",
)
# The code that is the demo, not everything it imports (the publisher's
# imports reach 125 of the package's 133 modules): the site and its scripts
# (build-demo.sh, demo.py, the roster pins), the generator, the publisher and
# the one module only it uses (wow_forever_coach/pictures.py), the static build
# (wow_forever_coach/static.py), the stores' images build-demo.sh reads from the
# compose file, and the demo check's own test files. Also the page code and
# the gear rules the demo check reads (web/, wow_forever_coach/ui.py, views.py,
# gear/): sam-dumont/wow-mcp#476 changed the badge rules there and the check's failures
# showed only once a later push built the demo (sam-dumont/wow-mcp#483; owner, 2026-12-02).
# A change elsewhere in wow_forever_coach/ runs its tests and the browser tests the
# rules map to it; the demo's own check runs at release.
DEMO = (
    *MODELS,
    "site/*",
    "web/*",
    "wow_forever_coach/gear/*",
    "wow_forever_coach/ui.py",
    "wow_forever_coach/views.py",
    "tools/fixtures/*",
    "wow_forever_coach/publish.py",
    "wow_forever_coach/pictures.py",
    "wow_forever_coach/static.py",
    "deploy/compose/compose.yaml",
    DEMO_TEST,
    LOCAL_DEMO_TEST,
    "tests/demo_models.py",
    "tests/degraded.py",
    "tests/test_browser.py",
    "tests/test_model3d_browser.py",
)
# What pages.yml's pull request filter names beyond DEMO: the site itself
# (built and link-checked without the demo when DEMO isn't reached).
SITE = (
    "README.md",
    "docs/*",
    "tools/docs_values.py",
    "tools/polestar-tag",
    "data/route-reference.json",
    ".github/workflows/pages.yml",
)
# The compose kit's nine-model step: its compose files, the seed it runs
# (deploy/compose/compose.demo.yaml mounts it), the roster pin, the check,
# and the model code. Also what decides whether a served answer is kept or
# dropped (the data mark, the lazy set, what each answer read, the tables
# fetched beside the requests): sam-dumont/wow-mcp#965 changed the data mark, its pull request
# skipped this step, and the release's run got 500s for "chars".
COMPOSE = (
    *MODELS,
    "wow_forever_coach/ui.py",
    "wow_forever_coach/prebuilt.py",
    "wow_forever_coach/answerdeps.py",
    "wow_forever_coach/upstream.py",
    "Dockerfile",
    ".dockerignore",
    "deploy/compose/*",
    "dev/seed.py",
    "tools/fixtures/*",
    "site/demo3d-roster.sha256",
    "tests/demo_models.py",
)
# The image job: the image's own build files and the checks it runs, and
# the compose step inside it. A change to the package's code runs its tests;
# the image is built in full at release (and for the lock, pyproject.toml
# and data/, which run everything).
IMAGE = (
    *COMPOSE,
    "deploy/*",
    "tools/image_layout_check.py",
    "tests/mcp/oidc_standin.py",
)
# What the image carries (.dockerignore's `!` lines; data/ and the lock run
# everything already). A push to main that changes one builds the image and
# runs its smoke test (read-only root, uid 10001, /tmp the one place to
# write): 0.16.14's release found that sam-dumont/wow-mcp#883's builder processes couldn't
# start there, after main's merge had skipped the image. Pull requests still
# build it for IMAGE alone; their package changes run their tests.
IMAGE_CONTENT = (
    "wow_forever_coach/*",
    "web/*",
    "shipper/*",
    "README.md",
    "THIRD_PARTY.md",
    "LICENSE",
    "docs/videos/steps.json",
    "docs/videos/media/*",
)
# A release commit: the files `release.py apply` writes, and the signature
# release.yml's sign job makes. The tests that read them (the version lines
# agree, the server announces the shipper, the signature checks).
SIGNATURE = "shipper/update-signature.json"
RELEASE_FILES = frozenset({*(rel for rel, *_ in RELEASE_LINES), SIGNATURE})
RELEASE_TESTS = ("tests/test_release.py", "tests/test_shipper_signing.py", "tests/test_shipper_update.py")
SAFE = re.compile(r"^[A-Za-z0-9_./-]+$")
SHARD_TIMES = ROOT / "tests" / "shard_times.json"
PARTS = 4  # ci.yml's pytest parts for the whole suite
BROWSER_PARTS = 3  # ci.yml's browser parts
JOBS = ("pytest", "mcp_eval", "browser", "logsql", "windows", "image", "compose", "demo")

# Jobs of the workflows a pull request runs that run whatever it changes
# (tests/test_ci_scope.py: every other job reads a scope output in its `if:`).
ALWAYS_ON = {
    "ci.yml": {"changes", "test", "audit", "image-fork"},
    # build always builds the site; the demo's jobs read the scope.
    "pages.yml": {"changes", "visibility", "build", "deploy", "live-check"},
    "codeql.yml": {"analyze"},
    "dependency-review.yml": {"review"},
    # A pull request runs these only when its path filter names the change.
    "release.yml": {"plan", "reuse", "ci", "browser", "sign", "prepare", "land", "build", "merge", "publish", "pages"},
    "route-reference.yml": {"check"},
    # Deletes a closed pull request's own caches: nothing to scope.
    "pr-cache-cleanup.yml": {"delete"},
}


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def _kb_merges(path: str) -> bool:
    return (allowed.is_data(path) or allowed.is_changes(path) or path in allowed.LINES or path in allowed.JSON_KEYS
            or path in allowed.VERSION_LINES)


def everything(why: str) -> dict:
    return {"full": True, **dict.fromkeys(JOBS, True), "pytest_parts": [], "browser_parts": [], "why": [why]}


def _pool(browser: bool) -> dict[str, float]:
    """The table's browser files, or its other files: each pool runs in its
    own job, so its parts and its default weigh only its own times."""
    times = json.loads(SHARD_TIMES.read_text())
    return {f: t for f, t in times.items() if is_browser(f) == browser}


def split(files: list[str], k: int, first_load: float = 0.0) -> list[list[str]]:
    """tests/conftest.py's split, on the scope's files: the slowest first,
    each to the part with the fewest measured seconds so far (a file the
    table doesn't know weighs its median). `first_load`: the MCP file, run
    alone before part 1's run. Browser files are weighed against the browser
    files' times, the others against theirs."""
    times = _pool(any(is_browser(f) for f in files))
    default = statistics.median(times.values())
    load, parts = [0.0] * k, [[] for _ in range(k)]
    load[0] += first_load
    for f in sorted(files, key=lambda f: (-float(times.get(f, default)), f)):
        i = min(range(k), key=lambda i: load[i])
        load[i] += float(times.get(f, default))
        parts[i].append(f)
    return [sorted(p) for p in parts]


def pytest_parts(files: list[str], with_eval: bool) -> list[list[str]]:
    """The scope's files in as many parts as their measured seconds need for
    each to stay within a part of the whole suite (tests/shard_times.json),
    PARTS at most. The MCP file runs alone in part 1 and counts once per
    runner core, as conftest's split counts it. A part left with no file is
    dropped, except part 1 when it runs the MCP file."""
    times = _pool(False)
    default = statistics.median(times.values())
    eval_load = times.get(EVAL, 0) * 4 if with_eval else 0
    whole = sum(times.values()) + times.get(EVAL, 0) * 3
    need = sum(times.get(f, default) for f in files) + eval_load
    k = max(1, min(PARTS, math.ceil(need / (whole / PARTS)), max(1, len(files))))
    parts = split(files, k, eval_load)
    return [p for i, p in enumerate(parts) if p or (i == 0 and with_eval)]


def scope(paths: list[str], event: str, deleted: frozenset[str] = frozenset(), release: bool = False) -> dict:
    """{full, one bool per job in JOBS, pytest_parts, browser_parts, why}:
    the parts' test files, empty lists on a full run (each part then takes
    its share of the whole suite with --shard). A test file or a job is left
    out only when the rules show the change can't reach it. `release`: the
    diff is a release commit's (release_bump)."""
    if event not in ("pull_request", "push"):
        return everything(f"{event}: everything runs")
    if not paths:
        return everything("no diff to read: everything runs")
    if release and set(paths) <= RELEASE_FILES and not deleted:
        found = {"full": False, **dict.fromkeys(JOBS, False), "browser_parts": []}
        return {**found, "pytest": True, "pytest_parts": pytest_parts(list(RELEASE_TESTS), False),
                "why": ["a release commit (version lines and the shipper's signature): their tests only"]}
    for p in paths:
        if _matches(p, EVERY_JOB):
            return everything(f"{p}: every job reads it, everything runs")
        if _kb_merges(p):
            return everything(f"{p}: on the knowledge base's self-merge list, everything runs")
    full, tests, why = select(paths, deleted)
    if full:
        return everything("; ".join(w for w in why if "FULL" in w) or "the rules ask for the whole suite")
    bad = sorted(t for t in {*tests, *paths} if not SAFE.match(t))
    if bad:
        return everything(f"file names that are not plain paths: {bad[:3]}")
    fast = sorted(t for t in tests if not is_browser(t))
    browser = sorted(t for t in tests if is_browser(t) and t != DEMO_TEST)
    files = [t for t in fast if t != EVAL]
    return {
        "full": False,
        "pytest": bool(files),
        "pytest_parts": pytest_parts(files, EVAL in fast),
        "mcp_eval": EVAL in fast,
        "browser": bool(browser),
        # As many parts as files, BROWSER_PARTS at most.
        "browser_parts": [p for p in split(browser, max(1, min(BROWSER_PARTS, len(browser)))) if p],
        "logsql": any(t in fast for t in LOGSQL) or "deploy/compose/compose.yaml" in paths,
        "windows": WINDOWS in fast,
        "image": any(_matches(p, IMAGE) or (event == "push" and _matches(p, IMAGE_CONTENT)) for p in paths),
        "compose": any(_matches(p, COMPOSE) for p in paths),
        "demo": any(_matches(p, DEMO) for p in paths),
        "why": why,
    }


def outputs(found: dict) -> dict[str, str]:
    """What the workflows read. On a full run the parts are 1 to 4 and 1/3
    to 3/3 with no files (--shard splits the whole suite) and the MCP file
    runs in part 2 (tests/conftest.py's RUN_ALONE); a scoped run names each
    part's files and runs the MCP file in part 1."""
    out = {k: str(found[k]).lower() for k in ("full", *JOBS)}
    if found["full"]:
        shards, files = list(range(1, PARTS + 1)), {}
        bshards, bfiles = [f"{k}/{BROWSER_PARTS}" for k in range(1, BROWSER_PARTS + 1)], {}
        out["eval_shard"] = "2"
    else:
        parts, bparts = found["pytest_parts"] or [[]], found["browser_parts"] or [[]]
        shards = list(range(1, len(parts) + 1))
        files = {str(i): " ".join(p) for i, p in zip(shards, parts, strict=True) if p}
        bshards = [f"{k}/{len(bparts)}" for k in range(1, len(bparts) + 1)]
        bfiles = {k: " ".join(p) for k, p in zip(bshards, bparts, strict=True) if p}
        out["eval_shard"] = "1"
    out["pytest_shards"] = json.dumps(shards)
    out["pytest_part_files"] = json.dumps(files, separators=(",", ":"))
    out["browser_shards"] = json.dumps(bshards)
    out["browser_part_files"] = json.dumps(bfiles, separators=(",", ":"))
    return out


def changed(base: str, head: str, event: str) -> tuple[list[str], frozenset[str]]:
    """(changed paths, those deleted at the head). --no-renames: a rename is
    its old name deleted and its new one added, so what used the old name is
    reached."""
    if not base or set(base) == {"0"}:
        return [], frozenset()
    # A pull request: what its branch changed since it left the base. A push:
    # what the pushed commits changed.
    rng = f"{base}...{head}" if event == "pull_request" else f"{base}..{head}"
    r = subprocess.run(["git", "diff", "--name-status", "--no-renames", rng], cwd=ROOT, capture_output=True,
                       text=True)
    if r.returncode:
        print(f"ci_scope: git diff {rng} failed, everything runs: {r.stderr.strip()}", file=sys.stderr)
        return [], frozenset()
    rows = [line.split("\t", 1) for line in r.stdout.splitlines() if "\t" in line]
    return sorted({p for _, p in rows}), frozenset(p for st, p in rows if st.startswith("D"))


def _show(rev: str, path: str) -> str | None:
    r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return None if r.returncode else r.stdout


def _unversioned(path: str, text: str) -> str | None:
    """TEXT with its version line blanked, None if it hasn't exactly one."""
    pattern = next(p for rel, p, _ in RELEASE_LINES if rel == path)
    out, n = re.subn(pattern, lambda m: f"{m.group(1)}{m.group(2)}", text, count=1, flags=re.M)
    return out if n == 1 else None


def release_bump(base: str, head: str, event: str, paths: list[str]) -> bool:
    """Whether base..head is a release commit: it moves the version in
    pyproject.toml, touches no file but RELEASE_FILES, and each versioned file
    differs from the base on its version line only (the signature is checked
    by its own tests, and by every shipper that reads it)."""
    if not paths or "pyproject.toml" not in paths or not set(paths) <= RELEASE_FILES:
        return False
    if event == "pull_request":
        r = subprocess.run(["git", "merge-base", base, head], cwd=ROOT, capture_output=True, text=True)
        if r.returncode:
            return False
        base = r.stdout.strip()
    for path in sorted(set(paths) - {SIGNATURE}):
        old, new = _show(base, path), _show(head, path)
        if old is None or new is None or old == new:
            return False
        a, b = _unversioned(path, old), _unversioned(path, new)
        if a is None or a != b:
            return False
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event", required=True)
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--paths", nargs="*", help="pretend these are the changed paths")
    args = ap.parse_args(argv)
    if args.paths is not None:
        # A path not in the tree counts as deleted.
        paths, deleted = args.paths, frozenset(p for p in args.paths if not (ROOT / p).exists())
    elif args.event in ("pull_request", "push"):
        paths, deleted = changed(args.base, args.head, args.event)
    else:
        paths, deleted = [], frozenset()
    bump = args.paths is None and release_bump(args.base, args.head, args.event, paths)
    found = scope(paths, args.event, deleted, release=bump)
    print("\n".join(found["why"]))
    lines = [f"{k}={v}" for k, v in outputs(found).items()]
    print("\n".join(lines))
    if sink := os.environ.get("GITHUB_OUTPUT"):
        with open(sink, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            lines_md = "\n".join(f"- `{k}`: {v}" for k, v in outputs(found).items())
            f.write(f"### What this change runs\n\n{lines_md}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
