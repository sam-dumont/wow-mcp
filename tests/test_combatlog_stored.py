"""The combat log's coverage on the rows a player has stored (2026-11-29).

A shipper up to 0.13.5 sends the combat log's lines (wow-combatlog, no
damage amounts, under the first name alone) and never a fight (wow-fight).
With only those rows, coverage said "unavailable: type /combatlog", on a
character whose log was on and stored. The lines say the log is on: the
coverage is partial, no fights summed yet, and its fix asks for no
/combatlog. Rows with no character (the old shipper's lines before it knew
the log's owner) count for nobody."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import degraded as D
from wowstats import coverage
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore
from wowstats.stores import parse_t

pytestmark = pytest.mark.usefixtures("demo_clock")
FIRST = D.CHAR.split("-")[0]


def lines(rows, char, n, minutes):
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    at = [(last + timedelta(minutes=minutes, seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z") for i in range(n)]
    return [{"_time": t, "feed": "wow-combatlog", "source_id": f"cl:fixture:{minutes}:{i}", "event": "SWING_DAMAGE",
             "_msg": "SWING_DAMAGE", "zone": "Duskwood", **({"char": char} if char else {})} for i, t in enumerate(at)]


def cov(tmp, rows):
    stores, vl = D.store_env("sqlite", rows, tmp)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "HOME": str(tmp),
           "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    try:
        return T.coverage_for(T.Ctx(store=MStore.from_env(env), env=env), D.CHAR)["combatlog"]
    finally:
        vl.close()


def test_stored_lines_and_no_fight_say_the_log_is_on(tmp_path):
    rows = [r for r in D.rows_for("full", short=True) if r.get("feed") != "wow-fight"]
    got = cov(tmp_path, rows + lines(rows, FIRST, 3, 5))
    assert got["state"] == "partial" and got["fix"] == coverage.LINES_FIX
    assert "/combatlog" not in got["fix"] and got["lines"] == 3 and got["as_of"]


def test_lines_with_no_character_count_for_nobody(tmp_path):
    rows = [r for r in D.rows_for("full", short=True) if r.get("feed") != "wow-fight"]
    assert cov(tmp_path, rows + lines(rows, None, 3, 5)) == {"state": "unavailable", "fix": coverage.COMBATLOG_FIX}


def test_the_lines_alone_never_make_a_fight():
    assert coverage.combatlog([], [100.0], (2, "2026-11-28T19:19:06.737Z")) == {
        "state": "partial", "as_of": "2026-11-28T19:19:06Z", "lines": 2, "fix": coverage.LINES_FIX}
    assert coverage.combatlog([], [100.0]) == {"state": "unavailable", "fix": coverage.COMBATLOG_FIX}
