"""Which rows each degraded scenario (tests/degraded.py) keeps, on the
shipper's own events: the demo has fights but no combat-log line, and a
scenario that kept those lines passed every sweep (owner's archive, 29 Nov:
7,905 wow-combatlog rows served in `required-only`). Made-up names only."""

from __future__ import annotations

import contextlib
import io
import json
import re
from pathlib import Path

import pytest

from tests import degraded as D
from tests import test_shipper_fights as F

SHIPPER = Path(__file__).resolve().parents[1] / "shipper" / "wow_stats.py"


@pytest.fixture
def logs(shipper, tmp_path, monkeypatch):
    monkeypatch.setattr(shipper, "WOW", tmp_path)
    monkeypatch.setattr(shipper, "LOG", tmp_path / "wow-forever-coach.log")
    (tmp_path / "Logs").mkdir()
    return tmp_path / "Logs"


def combatlog_events(shipper, logs) -> list[dict]:
    """Everything extract_combatlogs sends for a log with the player's
    fights, a grouped player and strangers."""
    party = 'Player-9999-0DDDDDDD,"Partyfoo-Bar-Homerealm-EU",0x514,0x0'  # the player's realm: told apart
    F.write(logs / "WoWCombatLog.txt", [*F.LOG, F.spell(90, party, F.WOLF3, 10)])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_combatlogs({"Testchar-Demo"}, None, {}, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_everything_the_combat_log_sends_is_from_combatlog(shipper, logs):
    sent = combatlog_events(shipper, logs)
    assert {e["feed"] for e in sent} >= {"wow-combatlog", "wow-fight", "wow-player"}
    assert all(D.from_combatlog(e) for e in sent), [e for e in sent if not D.from_combatlog(e)]


def test_no_combat_log_scenario_keeps_a_row_of_it(shipper, logs):
    late = combatlog_events(shipper, logs)  # 17 Nov, after the switch-on day
    sent = [{**e, "_time": "2026-11-01T00:00:00Z", "source_id": e["source_id"] + ":early"} for e in late]
    other = [{"_time": "2026-11-01T00:00:00Z", "feed": "wow-recorder", "kind": "kill", "char": "Testchar-Demo"},
             {"_time": "2026-11-01T00:00:00Z", "feed": "wow-player", "source": "polestar-probe", "player": "Seen"}]
    rows = sent + late + other
    for sc in ("required-only", "no-combatlog"):
        got = D.SCENARIOS[sc](rows)
        assert not [r for r in got if D.from_combatlog(r)], sc
        assert other[0] in got and other[1] in got, sc
    assert D.SCENARIOS["combatlog-later"](rows) == [r for r in rows if r not in sent]


def test_required_only_keeps_the_required_rows_alone():
    """Every feed the shipper sends (and every wow-player source): kept by
    required-only only when REQUIRED_ROWS says the required addons or the
    shipper sent it; a feed this file doesn't name is dropped."""
    text = SHIPPER.read_text(encoding="utf-8")
    feeds = (set(re.findall(r'feed(?:"\s*:\s*|=)"(wow-[a-z-]+)"', text))
             | set(re.findall(r'^[A-Z_]*FEED = "(wow-[a-z-]+)"', text, re.M)))
    assert {"wow-combatlog", "wow-companion", "wow-fight", "wow-foreverdb", "wow-altoholic"} <= feeds
    players = set(re.findall(r'"feed": "wow-player".{0,400}?"source": "([a-z-]+)"', text, re.S))
    assert players == {"polestar-probe", "foreverdb-helper", "combatlog"}
    rows = ([{"_time": "2026-11-01T00:00:00Z", "feed": f, "char": "Testchar-Demo", "addons": "{}"} for f in sorted(feeds)]
            + [{"_time": "2026-11-01T00:00:00Z", "feed": "wow-player", "source": s} for s in sorted(players)]
            + [{"_time": "2026-11-01T00:00:00Z", "feed": "wow-character", "source": s}
               for s in ("altoholic", "folder", "folder,polestar", "folder,syndicator")])
    kept = {(r["feed"], r.get("source")) for r in D.SCENARIOS["required-only"](rows)}
    assert kept == {("wow-setup", None), ("wow-recorder", None), ("wow-level", None), ("wow-dungeon", None),
                    ("wow-character", None), ("wow-character", "folder"), ("wow-character", "folder,polestar"),
                    ("wow-player", "polestar-probe")}
