"""shipper/wow_stats.py is built from shipper/parts/ (tools/shipper_bundle.py):
the committed file is the build, and each part imports on its own."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import shipper_bundle  # noqa: E402


def test_the_shipped_file_is_the_build_of_the_parts():
    assert shipper_bundle.main(["--check"]) == 0, "run: uv run python tools/shipper_bundle.py"


def test_every_part_imports_alone():
    """One interpreter per part (~40 ms each): a part that needs another
    imported first, or a cycle, fails here, not in the next reader."""
    bad = {}
    for name in shipper_bundle.ORDER:
        code = f"import sys; sys.path.insert(0, {str(ROOT / 'shipper')!r}); import parts.{name}"
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                           env={**os.environ, "NO_REAL_WOW": "1"})
        if r.returncode:
            bad[name] = r.stderr.strip().splitlines()[-1:]
    assert not bad


@pytest.mark.parametrize("change, why", [
    ("WOW_X = common\n", "used other than"),
    ("def f():\n    common.DRY = True\n", "assigns common.DRY"),
    ("from .main import main\n", "only parts before it"),
    ("def f():\n    from .cbor import cbor_decode\n", "below the imports"),
    ("def log():\n    pass\n", "defined in both"),
])
def test_a_part_that_breaks_a_rule_stops_the_build(monkeypatch, tmp_path, change, why):
    for p in shipper_bundle.PARTS.glob("*.py"):
        (tmp_path / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    lua = tmp_path / "lua.py"
    text = lua.read_text(encoding="utf-8")
    if change.startswith("from"):  # with the part's own imports
        text, change = text.replace("from .common import log\n", "from .common import log\n" + change), ""
    lua.write_text(text + "\n\n" + change, encoding="utf-8")
    monkeypatch.setattr(shipper_bundle, "PARTS", tmp_path)
    with pytest.raises(shipper_bundle.BuildError, match=why):
        shipper_bundle.build()
