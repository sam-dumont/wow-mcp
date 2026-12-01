#!/usr/bin/env python3
"""Run only the tests a change can break (`make test-changed`).

A full run was 20-40 minutes on the owner's Mac, mostly the browser suites
(2026-11-20). This diffs against the merge-base with origin/main (committed,
staged, unstaged and untracked files) and maps each path to test files with
the RULES table below. A path no rule knows, or one that can change every
test (conftest, pyproject, the lock), runs the full non-browser suite: never
a silent skip.

Browser tests (files named *browser*, marked `browser` in tests/conftest.py)
run only when a rule names them. Run the whole browser suite once before a
release: `make test-browser`.

    uv run python tools/test_changed.py            # run
    uv run python tools/test_changed.py --list     # show the selection only
    uv run python tools/test_changed.py --paths web/app.css shipper/wow_stats.py
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from change_rules import (  # noqa: E402  the table and the selection: tools/change_rules.py
    ROOT,
    is_browser,
    select,
    sh,
)

# Half the cores, like a laptop with other agents running (CI uses `-n auto`).
WORKERS = os.environ.get("TEST_WORKERS") or str(max(1, (os.cpu_count() or 2) // 2))
BROWSER_WORKERS = os.environ.get("BROWSER_WORKERS") or str(min(4, int(WORKERS)))


def changed_paths(base: str) -> list[str]:
    try:
        mb = sh("git", "merge-base", base, "HEAD").strip()
    except subprocess.CalledProcessError:
        sys.exit(f"no merge-base with {base}: run `git fetch origin main`, or pass --paths")
    out = sh("git", "diff", "--name-only", mb) + sh("git", "ls-files", "--others", "--exclude-standard")
    return sorted({p for p in out.splitlines() if p})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--paths", nargs="+", help="pretend these are the changed paths")
    ap.add_argument("--list", action="store_true", help="print the selection, run nothing")
    args = ap.parse_args()

    paths = args.paths or changed_paths(args.base)
    if not paths:
        print("no changes against", args.base)
        return 0
    full, tests, why = select(paths, {p for p in paths if not (ROOT / p).exists()})
    print("\n".join(why))
    fast = sorted(t for t in tests if not is_browser(t))
    browser = sorted(t for t in tests if is_browser(t))
    print(f"non-browser: {'the whole suite' if full else f'{len(fast)} files'}; browser: {len(browser)} files")
    for t in (*fast, *browser):
        print("  ", t)
    if args.list:
        return 0

    rc = 0
    eval_file = "tests/test_eval_mcp.py"
    if full or eval_file in fast:
        # Its questions share real stdio servers, one per scenario.
        rc |= subprocess.run(["uv", "run", "pytest", "-q", "-rs", eval_file], cwd=ROOT).returncode
        fast = [t for t in fast if t != eval_file]
    if full or fast:
        # pyproject's addopts keep browser and ci_only tests out of this run.
        cmd = ["uv", "run", "pytest", "-q", "-rs", "-n", WORKERS, *([f"--ignore={eval_file}"] if full else fast)]
        rc |= subprocess.run(cmd, cwd=ROOT).returncode
    if browser:
        # A whole file per worker: each file shares one server and one browser per engine.
        cmd = ["uv", "run", "pytest", "-q", "-rs", "-m", "browser", "-n", BROWSER_WORKERS,
               "--dist", "loadfile", *browser]
        rc |= subprocess.run(cmd, cwd=ROOT).returncode
    return rc


if __name__ == "__main__":
    sys.exit(main())
