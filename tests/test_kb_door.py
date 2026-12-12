"""The KB has one door (wowstats/kb/api.py, owner 2026-12-12): no module outside wowstats/kb opens the KB's
file, imports its storage, or reads the old JSON tree or the readable export."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# What only wowstats/kb may name: the storage module, the file, the old tree and vector file, the export.
FORBIDDEN = [
    (re.compile(r"\bfrom wowstats\.kb import [^\n]*\b(store|publish)\b|\bwowstats\.kb\.(store|publish)\b"
                r"|from \.kb import [^\n]*\b(store|publish)\b"), "imports the KB's storage, not its api"),
    (re.compile(r"kb\.sqlite"), "names the KB file (api.path() says where it is)"),
    (re.compile(r"""["']data/kb/|["']kb/research|["']kb["'] */ *["'](research|[\w-]+\.json)["']"""
                r"""|["']data["'] */ *["']kb["']|\b(DATA|data|DATA_DIR|d) */ *["']kb["']"""),
     "reads the old data/kb tree"),
    (re.compile(r"kb-embeddings\.bin"), "reads the old vectors file"),
    (re.compile(r"""["']data/kb-export|kb-export["']"""), "reads the readable export, which nothing reads"),
]
# The KB's own package, and the tools that move the file itself (they call python -m wowstats.kb).
OWN = ("wowstats/kb/",)
ALLOWED = {
    # Each: the one place it may, and why.
    "tests/test_kb_door.py": "this test",
    "tests/kbtest.py": "builds the tests' KB files with the storage module",
    "tests/test_kb_api.py": "the storage module's own tests",
    "tools/kb/allowed.py": "lists the readable export's path as one only the weekly export mode may write",
    "tests/test_client_builds.py": "leaves the readable export out when it scans data/ for files naming a build",
    "tests/test_kb_watch_stops.py": "names the old tree's and the export's paths to check a run may not write them",
}


def offenders() -> list[str]:
    out = []
    for p in sorted([*ROOT.glob("wowstats/**/*.py"), *ROOT.glob("tools/**/*.py"), *ROOT.glob("shipper/**/*.py"),
                     *ROOT.glob("tests/**/*.py")]):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith(OWN) or rel in ALLOWED:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            for rx, why in FORBIDDEN:
                if rx.search(code) and '"""' not in line:
                    out.append(f"{rel}:{n}: {why}: {line.strip()[:100]}")
    return out


def test_only_the_api_opens_the_kb():
    assert offenders() == []


def test_the_guard_sees_a_direct_read(tmp_path):
    for line, hit in (('json.loads((ROOT / "data/kb/rules.json").read_text())', True),
                      ('p = d / "kb" / "research"', True),
                      ('spec = ROOT / "tools" / "kb" / "bump.py"', False),
                      ('KB = ROOT / "data" / "kb"', True),
                      ('p = DATA / "kb"', True),
                      ("from wowstats.kb import store", True),
                      ("from wowstats.kb import api", False),
                      ('api.document("research/levelling.json")', False)):
        assert any(rx.search(line) for rx, _ in FORBIDDEN) is hit, line
