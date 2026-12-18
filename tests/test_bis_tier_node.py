"""The badge's colour on the page (web/app.js badgeFor), lifted and run
under node: the server decides it (wow_forever_coach/gear bis_tier, the Forever
Leveling BiS addon's tiers, tests/test_gear.py), the page only carries it
to the class. A 99% item is BiS-coloured with its percent as its text, as
the addon writes it (owner, 2026-12-01: "97+ is considered bis"). Needs
node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def badges(items: list) -> list:
    src = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    m = re.search(r"^function badgeFor\(.*?^}\n", src, re.S | re.M)
    assert m, "app.js lost function badgeFor"
    script = m.group(0) + f"process.stdout.write(JSON.stringify({json.dumps(items)}.map(badgeFor)));"
    r = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(r.stdout)


def test_the_colour_is_the_servers():
    got = badges([{"bis_pct": 100, "bis_tier": "bis"}, {"bis_pct": 99, "bis_tier": "bis"},
                  {"bis_pct": 86, "bis_tier": "epic"}, {"bis_pct": 72, "bis_tier": "rare"},
                  {"bis_pct": 40, "bis_tier": None}])
    assert [(b["short"], b["tier"]) for b in got] == [("BiS", "bis"), ("99%", "bis"), ("86%", "epic"),
                                                      ("72%", "rare"), ("40%", None)]


def test_no_tier_computed_on_the_page():
    # An answer without the server's tier gets no colour, whatever its percent.
    assert badges([{"bis_pct": 100}])[0]["tier"] is None
    src = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"pct\s*>=?\s*(97|85|50)\b", src)


def test_no_standing_no_badge():
    assert badges([None, {"bis_pct": None}]) == [None, None]
