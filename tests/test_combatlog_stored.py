"""The combat log's coverage on the rows a player has stored (2026-11-29).

A shipper up to 0.13.5 sends the combat log's lines (wow-combatlog, no
damage amounts, under the first name alone) and never a fight (wow-fight).
With only those rows, coverage said "unavailable: type /combatlog", on a
character whose log was on and stored. The lines say the log is on: the
coverage is partial, no fights summed yet, and its fix asks for no
/combatlog. Rows with no character (the old shipper's lines before it knew
the log's owner) count for nobody.

The shipper since sends no line: one event per log file and run says what
it read (`kind: run`), and the coverage states that: the log was on from
when to when, with advanced logging or not. The old lines stay stored and
are read here alone, for a character nothing newer speaks for."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import degraded as D
from wow_forever_coach import coverage
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.stores import parse_t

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


def runs(rows, char, spans, **f):
    """What each run read: (minutes after the character's last row, minutes it lasted, lines)."""
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)

    def iso(m):
        return (last + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return [{"_time": iso(a + d), "feed": "wow-combatlog", "kind": "run", "char": char, "source_id": f"cl-run:fixture{i}",
             "_msg": "combat log read", "log": f"WoWCombatLog-fixture{i // 2}.txt", "first": iso(a), "last": iso(a + d),
             "lines": n, "unread": 0, "version": 22, "advanced": True, **f} for i, (a, d, n) in enumerate(spans)]


def test_what_the_runs_read_says_when_the_log_was_on(tmp_path):
    """No fight yet and no line stored: the runs' own account is the fact,
    whatever lines an older shipper left."""
    rows = [r for r in D.rows_for("full", short=True) if r.get("feed") != "wow-fight"]
    mine = runs(rows, D.CHAR, [(-50, 10, 400), (-40, 5, 300), (-20, 15, 900)])
    got = cov(tmp_path, rows + mine + lines(rows, FIRST, 3, 5) + runs(rows, "Someone-Else", [(-300, 300, 5)]))
    assert got["logged"] == {"from": mine[0]["first"].replace(".000Z", "Z"), "to": mine[2]["last"].replace(".000Z", "Z"),
                             "lines": 1600, "unread": 0, "logs": 2, "advanced": True, "version": 22}
    assert got["as_of"] == got["logged"]["to"] and "lines" not in got and "fix" not in got


def test_fights_keep_their_coverage_and_gain_what_was_read(tmp_path):
    rows = D.rows_for("full", short=True)
    before = cov(tmp_path / "a", rows)
    got = cov(tmp_path / "b", rows + runs(rows, D.CHAR, [(-30, 20, 5000)], advanced=False, unread=7))
    assert got["logged"]["advanced"] is False and got["logged"]["unread"] == 7
    # as far as the last line read, which is after the newest fight's end
    assert {**got, "as_of": before["as_of"]} == {**before, "logged": got["logged"]}
    assert got["as_of"] == got["logged"]["to"] > before["as_of"]


def test_the_log_read_with_no_fight_in_it():
    on = {"from": "2026-11-28T19:00:00.000Z", "to": "2026-11-28T19:30:00.000Z", "lines": 9, "advanced": True}
    said = {**on, "from": "2026-11-28T19:00:00Z", "to": "2026-11-28T19:30:00Z"}
    assert coverage.combatlog([], [], logged=on) == {"state": "complete", "as_of": said["to"], "logged": said}
    off = coverage.combatlog([], [], logged={**on, "advanced": False})
    assert (off["state"], off["fix"]) == ("partial", coverage.ADVANCED_FIX)
    # A kill after the newest fight and before the last line read is one the log has no fight for, not a log off.
    t = parse_t(on["to"]).timestamp()
    fight = [(t - 1700.0, t - 1690.0, 0, None)]
    late = [t - 1695.0, t - 1000.0, t - 1000.0 + coverage.GAP_MIN_S]
    assert coverage.combatlog(fight, late)["fix"] == coverage.COMBATLOG_FIX
    assert "fix" not in coverage.combatlog(fight, late, logged={**on, "to": "2026-11-28T19:40:00.000Z"})
