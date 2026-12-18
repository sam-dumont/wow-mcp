"""A stretch nothing recorded, as the owner's levels 32 and 33 (ledger A12c,
2026-11-29): the game client lost level 32's split and the Recorder's ding
out of it, and level 33 has a partial split with most of its play
unrecorded. The game's /played at each level's start (Altoholic's saves)
still times both levels whole. Coverage said Recorder complete and Polestar
complete; v0.13.5 flagged it. Now it names the past gap, the levels and
the unrecorded time, with no fix line and no cause: there is nothing to do
in game. On the demo: level 44 is the lost split, level 45 the partial one."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wow_forever_coach.analysis import drive
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.stores import parse_t

pytestmark = pytest.mark.usefixtures("demo_clock")
OFF = ("2026-11-16T00:00:00Z", "2026-11-17T12:00:00Z")  # inside level 45 (from the 44 ding to the 46 one)
SAVES = [(44, "2026-11-15T20:30:00Z", 500_600, 600), (44, "2026-11-15T21:00:00Z", 501_200, 1_200),
         (45, "2026-11-17T15:00:00Z", 510_300, 300), (45, "2026-11-17T16:00:00Z", 510_900, 900),
         (46, "2026-11-17T19:30:00Z", 522_485, 100), (46, "2026-11-17T20:00:00Z", 522_585, 200)]


def lost_rows():
    rows = []
    for r in D.rows_for("split-missing", short=True):
        if r["feed"] == "wow-recorder" and parse_t(OFF[0]) <= parse_t(r["_time"]) < parse_t(OFF[1]):
            continue
        if r["feed"] == "wow-level" and str(r.get("level")) == "45":
            r = {**r, "seconds": "1900", "partial": "true"}
        rows.append(r)
    rows += [{"_time": t, "feed": "wow-character", "kind": "played", "char": D.CHAR, "level": str(lv),
              "played_total_s": str(total), "played_level_s": str(lvl), "source_id": f"played:{t}",
              "_msg": "played"} for lv, t, total, lvl in SAVES]
    return rows


def test_a_lost_stretch_is_a_past_gap_with_nothing_to_do(monkeypatch, tmp_path):
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(lost_rows())
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
    drive._WS.clear()
    T._MISSING.clear()
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            cov = T.call(ctx, "query_metric", {"char": D.CHAR, "metrics": ["deaths"]})["coverage"]
    finally:
        vl.close()
        drive._WS.clear()
        T._MISSING.clear()
    assert cov["polestar"]["state"] == "partial" and cov["polestar"]["gaps"] == [{"level": 44}]
    rec = cov["recorder"]
    assert rec["state"] == "partial" and [g["level"] for g in rec["gaps"]] == [45]
    assert 2 * 3600 < rec["gaps"][0]["off_s"] < 12_385 and "fix" not in rec  # most of the level, never more
