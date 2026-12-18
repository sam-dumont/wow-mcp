"""A death's level when the Recorder's first level mark comes after it: the
level marks take Polestar's split dings too (a required source), so the
records' level, and with it deaths, by_level and sanity_check, never read
the level after (state-history PR 2, c)."""

from __future__ import annotations

from datetime import UTC, datetime

from wow_forever_coach.analysis import prep

CHAR = "Hero-Alpha"
T1 = 1794900000  # the ding to 11 (Polestar's split for 10 ends there)
T2 = T1 + 7200  # the ding to 12 (the split for 11 ends there)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def split(t: float, level: int) -> dict:
    return {"_time": iso(t), "feed": "wow-level", "char": CHAR, "level": str(level), "seconds": "3000",
            "xp": "9000", "kills": "40", "quests": "5", "partial": "false", "source_id": f"level:{CHAR}:{level}"}


def rec(t: float, kind: str, idx: int, **f) -> dict:
    return {"_time": iso(t), "feed": "wow-recorder", "char": CHAR, "kind": kind, "source_id": f"rec:abc:1:{idx}",
            **f}


def rows() -> list[dict]:
    # The Recorder starts mid-level: a death during 11, then its first
    # session header after the ding, at 12.
    return [split(T1, 10), split(T2, 11), rec(T1 + 600, "death", 1, zone="Darkshore", npc="Moonstalker"),
            rec(T2 + 100, "session", 2, level="12", zone="Darkshore")]


def test_a_death_before_the_recorders_first_mark_has_the_level_the_splits_say():
    db = prep.build(rows(), CHAR, None)
    got = db.execute("SELECT level FROM records WHERE kind = 'death'").fetchall()
    assert got == [(11,)]

