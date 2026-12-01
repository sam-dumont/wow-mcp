"""tools/answer_review/shot.py in Chromium: the page's captures on the stack's clock, written in the run folder."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "tools" / "answer_review"


def test_shot_writes_the_captures_in_the_run_folder(tmp_path):
    run = tmp_path / "full"
    proc = subprocess.Popen([sys.executable, str(KIT / "stack.py"), str(run)], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        # Up once its server and MCP answer (stack.py); shot.py then waits for
        # the page's set. A stack that died fails here, a hung one at the
        # browser suite step's timeout-minutes (ci.yml).
        while not (run / "stack.json").exists():
            assert proc.poll() is None, proc.stderr.read()[-2000:]
            time.sleep(0.2)
        r = subprocess.run([sys.executable, str(KIT / "shot.py"), str(run), "S0"], capture_output=True, text=True,
                           cwd=tmp_path)
        assert r.returncode == 0, r.stderr[-2000:]
    finally:
        (run / "stop").touch()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    cap = run / "captures"
    assert (cap / "S0-page.png").stat().st_size > 10_000
    # No analysis yet on a fresh stack. Its MCP is on, so the section says where the analysis stands and
    # what to do (since 2026-11-30; before, the section was absent and the capture said so).
    said = (cap / "S0-analysis.txt").read_text()
    assert said.startswith("How you play\n"), said
    assert re.search(r"No analysis yet\. \d+h( \d+m)? of play on record\. "
                     r"Ask Claude or ChatGPT above to run the first one\.", said), said
    assert "run the analyse prompt for Nibbet-Gearholt" in said, said  # the prompt, with its copy control
    assert (cap / "S0-console.txt").exists()
    # Nothing written where shot.py ran (the smoke run's browser tool left a console log in the repo).
    assert list(tmp_path.iterdir()) == [run]
