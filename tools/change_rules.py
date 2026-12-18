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
import os
import re
import subprocess
from pathlib import Path

# WOW_SCOPE_ROOT: the checkout whose tests are read, when CI runs the base
# commit's copy of this file against a pull request's head.
ROOT = Path(os.environ.get("WOW_SCOPE_ROOT") or Path(__file__).resolve().parent.parent).resolve()

FULL = "FULL"  # the whole non-browser suite
OWN = "OWN"  # tests/test_<module>*.py plus every test that reaches the module through imports
BROWSER = "BROWSER"  # every browser test
NONE = "NONE"  # nothing to run
NAMED = "NAMED"  # every test whose source names the file (a script it runs, a file it reads)
HELPER = "HELPER"  # a tests/ module that is not a test file: every test that imports it
CONFTEST = "CONFTEST"  # a conftest below tests/: every test file under its folder

# First match wins. (regex on the repo-relative path, what it selects): globs
# are relative to the repo root; FULL, OWN, BROWSER and NONE are above.
RULES: list[tuple[str, list[str]]] = [
    # Can change every test: the safe fallback.
    (r"^(tests/conftest\.py|tests/__init__\.py|pyproject\.toml|uv\.lock|Dockerfile|Makefile)$", [FULL]),
    # The package itself: every module and test imports it.
    (r"^wow_forever_coach/(__init__|project)\.py$", [FULL]),
    # A test file: itself. A sub-conftest: the tests under it. Any other
    # module under tests/ (a helper, a fake, a fixture builder): the tests
    # that import it, however deep.
    (r"^tests/(.*/)?test_[^/]*\.py$", ["SELF"]),
    (r"^tests/(.*/)?conftest\.py$", [CONFTEST]),
    (r"^tests/.*\.py$", [HELPER]),
    # Browser-facing code: the pages, their styles and scripts, what renders them.
    (r"^web/model3d/", ["tests/test_*model3d*.py", "tests/test_m3d*.py", "tests/test_3dcases.py"]),
    (r"^web/", [BROWSER]),
    (r"^wow_forever_coach/(ui|views|static|pictures)\.py$", [BROWSER, OWN]),
    (r"^wow_forever_coach/mcp/helppage\.(css|js|py)$",
     ["tests/test_help_full_browser.py", "tests/mcp/test_helppage.py", OWN]),
    (r"^site/", ["tests/test_browser.py", "tests/test_links.py"]),
    # The knowledge base: its tests only.
    (r"^(data/kb\.lock|data/kb-changes/|data/kb-reference|tools/kb/)",
     ["tests/test_kb_*.py", "tests/mcp/test_kb_*.py", "tests/analysis/test_kb_offline.py"]),
    # The shipper (the Windows end-to-end test runs in CI only: ci.yml's windows job).
    (r"^shipper/", ["tests/test_shipper*.py", "tests/test_recorder_install.py", "tests/test_windows_e2e.py"]),
    # The modules that register MCP tools: the registry's checks (description
    # length, schemas) import only tools.py, so a long description in
    # analysistools passed locally and failed CI (PR sam-dumont/wow-mcp#40).
    (r"^wow_forever_coach/mcp/(analysis|class|plan)tools\.py$", [OWN, "tests/mcp/test_tools.py"]),
    # Package code: the module's own tests plus every test importing it.
    (r"^wow_forever_coach/.*\.py$", [OWN]),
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
    # preflight read them (a docs-only rule missed test_tenancy, PR sam-dumont/wow-mcp#14).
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


@functools.cache
def all_tests() -> tuple[str, ...]:
    return tuple(sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").rglob("test_*.py")))


@functools.lru_cache(maxsize=1)
def module_names() -> frozenset[str]:
    out = set()
    for p in (ROOT / "wow_forever_coach").rglob("*.py"):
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
    """wow_forever_coach modules a file imports. A test's imports all count (a lazy import in a test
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
    """Every wow_forever_coach module that importing `module` pulls in, itself included."""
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


@functools.cache
def importers(path: str) -> list[str]:
    """Test files that reach wow_forever_coach/<...>/<module>.py through their imports, however deep:
    a snapshot test imports `ui` and gets the analysis modules from it, never by name."""
    parts = Path(path).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if len(parts) < 2:
        return []
    target = ".".join(parts)
    # A browser file counts only when it imports the module itself: through
    # the server it reaches everything, and runs for that only when a rule
    # names it.
    # A test that names the dotted module (`wow_forever_coach.coverage` in a call
    # path or a lazy import string) counts too.
    named = re.compile(rf"{re.escape(target)}\b")
    return [t for t in all_tests() if target in direct_imports(t)
            or (not is_browser(t) and target in _reached_by(t)) or named.search(text_of(t))]


@functools.cache
def _reached_by(test: str) -> frozenset[str]:
    return frozenset().union(*(reach(m) for m in direct_imports(test)))


@functools.cache
def text_of(rel: str) -> str:
    try:
        return (ROOT / rel).read_text(errors="replace")
    except OSError:
        return ""


def naming(path: str) -> list[str]:
    """Test files whose source mentions this file's name (a script a test runs)."""
    name = Path(path).name
    return [t for t in all_tests() if name in text_of(t)]


# A test that lists files (a glob, a walk, git ls-files) reads every file
# under a folder it names; `git ls-files` reads every tracked file.
WALKS = ("glob(", "iterdir(", "os.walk", "listdir(", "scandir(")
EVERY_FILE = "ls-files"


@functools.cache
def readers(path: str) -> frozenset[str]:
    """Test files that can read this file: their source names its path or
    file name, or walks a folder it is in (the folder as a quoted string next
    to a glob or walk), or lists every tracked file. Read from the tests'
    source, as written: a test that builds the name some other way isn't
    seen, so the rules' FULL entries stay for those folders."""
    name = Path(path).name
    dirs = [str(d) for d in Path(path).parents if str(d) != "."]
    quoted = {f"{q}{x}{end}" for d in dirs for x in (d, Path(d).name) for q in "\"'" for end in (q, "/")}
    out = set(_every_file_readers())
    for t in all_tests():
        text = text_of(t)
        if name in text or path in text or (t in _walkers() and any(q in text for q in quoted)):
            out.add(t)
    out.discard(path)
    return frozenset(out)


@functools.cache
def _walkers() -> frozenset[str]:
    return frozenset(t for t in all_tests() if any(w in text_of(t) for w in WALKS))


@functools.cache
def _every_file_readers() -> frozenset[str]:
    return frozenset(t for t in all_tests() if EVERY_FILE in text_of(t))


# Folders whose files the product serves or ships: a file there that no
# module can be shown to read is unproven, so it runs everything.
SERVED = ("web/", "wow_forever_coach/", "deploy/", "shipper/")
PRODUCT = ("wow_forever_coach", "shipper", "tools")


# The scope's own files name every folder in their rules: as readers they
# would read everything, and a file no module reads would never run all.
SCOPE_FILES = frozenset({"tools/change_rules.py", "tools/ci_scope.py", "tools/test_changed.py"})


@functools.cache
def product_modules() -> tuple[str, ...]:
    return tuple(sorted(m for m in (str(p.relative_to(ROOT)) for d in PRODUCT for p in (ROOT / d).rglob("*.py"))
                        if m not in SCOPE_FILES))


@functools.cache
def product_readers(path: str) -> tuple[str, ...]:
    """Modules of the product (wow_forever_coach/, shipper/, tools/) that can read a
    non-Python file: their source names its path or file name; or builds a
    path into its folder from the folder's name and then a name it doesn't
    write out (`WEB = ROOT / "web"`, then `WEB / name`: how a server serves
    a folder); or names a folder it is in and lists files (a glob, a walk)."""
    name = Path(path).name
    by_name = {m for m in product_modules() if name in text_of(m) or path in text_of(m)}
    return tuple(sorted((by_name | _folder_readers(str(Path(path).parent))) - {path}))


@functools.cache
def _folder_readers(folder_s: str) -> frozenset[str]:
    """The modules that read any file of a folder (product_readers)."""
    folder = Path(folder_s)
    if folder_s == ".":
        return frozenset()
    # The folder's full path as a string; a one-word folder ("docs") only as
    # a path below, since the bare word is also a dict key.
    exact = {f"{q}{folder}{q}" for q in "\"'"} if len(folder.parts) > 1 else set()
    seg = re.compile(rf"""/\s*["']{re.escape(folder.name)}["'](?!\s*/\s*["'])""")
    # A folder named as a path, not as a word (`"docs"` is also a dict key):
    # a path segment (`/ "docs"`, `Path("docs")`) or a path string
    # ("docs/..."), and not followed by a literal subfolder other than the
    # one toward this folder (`/ "docs" / "videos"` walks docs/videos only).
    parts = folder.parts
    alts = []
    for i in range(len(parts)):
        here, below = "/".join(parts[:i + 1]), (parts[i + 1] if i + 1 < len(parts) else None)
        nxt = rf"(?!\s*/\s*[\"'](?!{re.escape(below)}[\"']))" if below else r"(?!\s*/\s*[\"'])"
        # The folder itself as a string: only bare ("web/") or built on
        # (f"web/{name}"); "web/app.js" names one file, which the name check sees.
        sub = rf"(?:{re.escape(below)}\b|[\"'])" if below else r"""(?:["']|\{)"""
        alts.append(rf"""(?:/\s*|Path\(\s*)["']{re.escape(parts[i])}["']{nxt}|["']{re.escape(here)}/{sub}""")
    anc = re.compile("|".join(alts))
    out = set()
    for m in product_modules():
        text = text_of(m)
        if (any(e in text for e in exact) or (folder.name in text and seg.search(text))
                or (any(w in text for w in WALKS) and anc.search(text))):
            out.add(m)
    return frozenset(out)


def through_product(path: str) -> tuple[bool, set[str]]:
    """(full?, test files) for a non-Python file: the tests of every module
    that reads it, as for a change to that module. None found inside a
    served or shipped folder is a full run."""
    mods = product_readers(path)
    if not mods:
        return path.startswith(SERVED), set()
    out: set[str] = set()
    for m in mods:
        if m.startswith("wow_forever_coach/"):
            out |= set(globs(f"tests/test_{Path(m).stem}*.py")) | set(importers(m)) | readers(m)
        else:
            out |= _stem_users(m)
    return False, out


@functools.cache
def _stem_users(module: str) -> frozenset[str]:
    """Tests that import or run a tools/ or shipper/ module: their source
    names its file, its dotted path, or imports its name."""
    stem, name = Path(module).stem, Path(module).name
    dotted = Path(module).with_suffix("").as_posix().replace("/", ".")
    parent = dotted.rpartition(".")[0]
    # `import generate` (its folder on sys.path) or `from tools.manual import
    # generate`, never another folder's module of the same name.
    imp = re.compile(rf"^\s*(?:from|import)\s+{re.escape(stem)}\b|"
                     rf"^\s*from\s+{re.escape(parent)}\s+import\b[^\n]*\b{re.escape(stem)}\b", re.M)
    # A file name several modules share (generate.py) counts with its folder's name next to it.
    shared = sum(1 for m in product_modules() if Path(m).name == name) > 1
    folder = Path(module).parent.name

    def names(text: str) -> bool:
        return name in text and (not shared or folder in text)

    return frozenset(t for t in all_tests() if names(text_of(t)) or dotted in text_of(t)
                     or (stem in text_of(t) and imp.search(text_of(t))))


@functools.cache
def tests_dir_modules() -> tuple[str, ...]:
    return tuple(sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").rglob("*.py")))


def helper_users(path: str) -> tuple[bool, set[str]]:
    """(full?, test files) for a module under tests/ that is not a test file:
    every test that imports it, through other helpers and conftests too. Any
    file under tests/ whose source has the module's name as a word counts as
    an importer; the top conftest, or no importer found, is a full run."""
    seen, todo, out = {path}, [path], set()
    while todo:
        stem = Path(todo.pop()).stem
        word = re.compile(rf"\b{re.escape(stem)}\b")
        users = [m for m in tests_dir_modules() if m not in seen and word.search(text_of(m))]
        for m in users:
            seen.add(m)
            if m == "tests/conftest.py":
                return True, set()
            if Path(m).name == "conftest.py":
                out |= under(m)
            elif re.search(r"(^|/)test_[^/]*\.py$", m):
                out.add(m)
            else:
                todo.append(m)
    return (not out), out


def under(conftest: str) -> set[str]:
    folder = str(Path(conftest).parent) + "/"
    return {t for t in all_tests() if t.startswith(folder)}


def is_test_file(path: str) -> bool:
    return bool(re.search(r"^tests/(.*/)?test_[^/]*\.py$", path))


@functools.cache
def globs(pattern: str) -> tuple[str, ...]:
    return tuple(sorted(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern)))


def select(paths: list[str], deleted: frozenset[str] | set[str] = frozenset()) -> tuple[bool, set[str], list[str]]:
    """(full non-browser run?, test files, why per path). A file is left out
    only when nothing shows it can reach it: the rules' tests, every test
    that imports or reads the path, and a full run when that can't be told.
    `deleted`: paths gone at the head (a rename is its old name deleted and
    its new one added). A deleted test file runs nothing unless another file
    under tests/ names it; any other deleted file is a full run, since what
    imported or read it is no longer in the tree to ask."""
    full, tests, why = False, set(), []
    for path in paths:
        if path in deleted:
            if is_test_file(path):
                if _named_anywhere(path):
                    full = True
                    why.append(f"{path} -> deleted, still named under tests/: FULL non-browser suite")
                else:
                    why.append(f"{path} -> deleted, named by no other test: 0 test files")
            else:
                full = True
                why.append(f"{path} -> deleted: FULL non-browser suite")
            continue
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
            elif a == HELPER:
                helper_full, users = helper_users(path)
                full |= helper_full
                picked |= users
            elif a == CONFTEST:
                picked |= under(path)
            elif a != NONE:
                picked |= set(globs(a))
        picked |= readers(path)
        if not path.endswith(".py") and not full:
            product_full, through = through_product(path)
            full |= product_full
            picked |= through
            if product_full:
                why.append(f"{path} -> served or shipped, no module shown to read it: FULL non-browser suite")
        tests |= picked
        was_full = FULL in actions or (HELPER in actions and full)
        why.append(f"{path} -> " + ("FULL non-browser suite" if was_full else f"{len(picked)} test files"))
    # Only files there at the head: a deleted test is never handed to pytest.
    tests = {t for t in tests if (ROOT / t).is_file()}
    return full, tests, why


def _named_anywhere(path: str) -> bool:
    stem = re.compile(rf"\b{re.escape(Path(path).stem)}\b")
    return any(stem.search(text_of(m)) for m in tests_dir_modules() if m != path)
