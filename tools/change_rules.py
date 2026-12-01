"""What a change can break: the one table that maps a changed path to the
test files it can break, read by `make test-changed` (tools/test_changed.py,
on a laptop) and by CI's scope (tools/ci_scope.py, which jobs a pull request
runs). One table, so the two never disagree. A path no rule knows, or one
that can change every test, selects the full suite: never a silent skip.
Editing this file runs everything in CI (tools/ci_scope.py), so a pull
request can't narrow its own checks by editing the rules.
"""

from __future__ import annotations

import ast
import functools
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FULL = "FULL"  # the whole non-browser suite
OWN = "OWN"  # tests/test_<module>*.py plus every test that reaches the module through imports
BROWSER = "BROWSER"  # every browser test
NONE = "NONE"  # nothing to run
NAMED = "NAMED"  # every test whose source names the file (a script it runs, a file it reads)

# First match wins. (regex on the repo-relative path, what it selects): globs
# are relative to the repo root; FULL, OWN, BROWSER and NONE are above.
RULES: list[tuple[str, list[str]]] = [
    # Can change every test: the safe fallback.
    (r"^(tests/conftest\.py|tests/__init__\.py|pyproject\.toml|uv\.lock|Dockerfile|Makefile)$", [FULL]),
    # A test file: itself.
    (r"^tests/.*\.py$", ["SELF"]),
    # Browser-facing code: the pages, their styles and scripts, what renders them.
    (r"^web/model3d/", ["tests/test_*model3d*.py", "tests/test_m3d*.py", "tests/test_3dcases.py"]),
    (r"^web/", [BROWSER]),
    (r"^wowstats/(ui|views|static|pictures)\.py$", [BROWSER, OWN]),
    (r"^wowstats/mcp/helppage\.(css|js|py)$", ["tests/test_help_full_browser.py", "tests/mcp/test_helppage.py"]),
    (r"^site/", ["tests/test_browser.py", "tests/test_links.py"]),
    # The knowledge base: its tests only.
    (r"^(data/kb/|data/kb-reference|tools/kb/)",
     ["tests/test_kb_*.py", "tests/mcp/test_kb_*.py", "tests/analysis/test_kb_offline.py"]),
    # The shipper (the Windows end-to-end test runs in CI only: ci.yml's windows job).
    (r"^shipper/", ["tests/test_shipper*.py", "tests/test_recorder_install.py", "tests/test_windows_e2e.py"]),
    # The modules that register MCP tools: the registry's checks (description
    # length, schemas) import only tools.py, so a long description in
    # analysistools passed locally and failed CI (PR #40).
    (r"^wowstats/mcp/(analysis|class|plan)tools\.py$", [OWN, "tests/mcp/test_tools.py"]),
    # Package code: the module's own tests plus every test importing it.
    (r"^wowstats/.*\.py$", [OWN]),
    # Dev scripts the tests run as subprocesses (the demo seed behind the page snapshots).
    (r"^dev/", [NAMED]),
    # Data files and their exporters.
    (r"^data/", [FULL]),
    (r"^tools/fixtures/", [FULL]),
    (r"^tools/eval_analysis/", ["tests/test_eval_analysis.py"]),
    (r"^tools/eval_mcp/", ["tests/test_eval_mcp.py"]),
    (r"^tools/", ["tests/test_audit_deps.py", "tests/test_release.py", "tests/test_release_kb.py",
                  "tests/test_workflow_guard.py"]),
    # The install steps are app data too: /start, /help/ and the shipper's
    # preflight read them (a docs-only rule missed test_tenancy, PR #14).
    (r"^docs/videos/steps\.json$", ["tests/test_tenancy.py", "tests/test_addon_lists.py", "tests/test_missing.py",
                                     "tests/test_preflight.py", "tests/test_links.py", "tests/test_manual.py",
                                     "tests/test_start_browser.py"]),
    # Docs and repo text: the tests that read them.
    (r"^(docs/|[^/]+\.md$)", ["tests/test_links.py", "tests/test_public_scan.py", "tests/test_license.py",
                              "tests/test_manual.py", "tests/test_privacy_table.py", "tests/test_release.py"]),
    (r"^(\.github/|deploy/)", ["tests/test_workflow_guard.py", "tests/test_deploy_shapes.py", "tests/test_release.py",
                               "tests/test_release_kb.py"]),
    (r"^(\.gitignore|\.pre-commit-config\.yaml|\.dockerignore|LICENSE)$", [NONE]),
]


def sh(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True).stdout


def is_browser(test: str) -> bool:
    return "browser" in Path(test).name


def all_tests() -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").rglob("test_*.py"))


@functools.lru_cache(maxsize=1)
def module_names() -> frozenset[str]:
    out = set()
    for p in (ROOT / "wowstats").rglob("*.py"):
        parts = p.relative_to(ROOT).with_suffix("").parts
        out.add(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return frozenset(out)


def _imports(node: ast.AST, pkg: list[str], lazy: bool = False):
    """(dotted name, imported inside a function?) for every import under `node`."""
    for child in ast.iter_child_nodes(node):
        inner = lazy or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
        if isinstance(child, ast.Import):
            for a in child.names:
                yield a.name, inner
        elif isinstance(child, ast.ImportFrom):
            base = child.module or ""
            if child.level:
                base = ".".join([*pkg[: len(pkg) - child.level + 1], *([base] if base else [])])
            yield base, inner
            for a in child.names:  # `from pkg import module`
                yield f"{base}.{a.name}", inner
        else:
            yield from _imports(child, pkg, inner)


@functools.cache
def direct_imports(rel: str, own: bool = False) -> frozenset[str]:
    """wowstats modules a file imports. A test's imports all count (a lazy import in a test
    function is how the page tests reach `analysis.pages`). Inside the package (`own=True`) a
    top-level import counts, and one inside a function only when it names a module of the
    same package: analysis.pages imports the semantic layer inside the function that needs
    it, but stores importing `analysis` lazily is an optional hook, and following those ties
    every test to every module."""
    path = ROOT / rel
    try:
        tree = ast.parse(path.read_text(errors="replace"))
    except SyntaxError:
        return frozenset()
    pkg = list(path.relative_to(ROOT).with_suffix("").parts[:-1])
    here = ".".join(pkg)
    return frozenset(n for n, lazy in _imports(tree, pkg)
                     if n in module_names() and not (own and lazy and n.rsplit(".", 1)[0] != here))


@functools.cache
def reach(module: str) -> frozenset[str]:
    """Every wowstats module that importing `module` pulls in, itself included."""
    seen, todo = set(), [module]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        rel = m.replace(".", "/")
        for cand in (f"{rel}.py", f"{rel}/__init__.py"):
            if (ROOT / cand).exists():
                todo.extend(direct_imports(cand, own=True))
    return frozenset(seen)


def importers(path: str) -> list[str]:
    """Test files that reach wowstats/<...>/<module>.py through their imports, however deep:
    a snapshot test imports `ui` and gets the analysis modules from it, never by name."""
    parts = Path(path).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if len(parts) < 2:
        return []
    target = ".".join(parts)
    # Browser files are left out: they reach everything through the server, and run only when a rule names them.
    return [t for t in all_tests() if not is_browser(t)
            and target in set().union(*(reach(m) for m in direct_imports(t))) | direct_imports(t)]


def naming(path: str) -> list[str]:
    """Test files whose source mentions this file's name (a script a test runs)."""
    name = Path(path).name
    return [t for t in all_tests() if name in (ROOT / t).read_text(errors="replace")]


def globs(pattern: str) -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern))


def select(paths: list[str]) -> tuple[bool, set[str], list[str]]:
    """(full non-browser run?, test files, why per path)."""
    full, tests, why = False, set(), []
    for path in paths:
        # An unknown path runs the full suite.
        actions = next((acts for rx, acts in RULES if re.search(rx, path)), [FULL])
        picked: set[str] = set()
        for a in actions:
            if a == FULL:
                full = True
            elif a == "SELF":
                picked.add(path)
            elif a == BROWSER:
                picked |= {t for t in all_tests() if is_browser(t)}
            elif a == OWN:
                mod = Path(path).stem
                picked |= set(globs(f"tests/test_{mod}*.py")) | set(importers(path))
            elif a == NAMED:
                picked |= set(naming(path))
            elif a != NONE:
                picked |= set(globs(a))
        tests |= picked
        why.append(f"{path} -> " + ("FULL non-browser suite" if FULL in actions else f"{len(picked)} test files"))
    return full, tests, why


