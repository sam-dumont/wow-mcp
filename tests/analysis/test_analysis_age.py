"""How old the kept analysis is (wowstats.analysis.auto, Service.age): the
server's own timer (timer_of, the one definition of "out of date": play
since the analysis against ANALYSIS_STALE_PLAYED_HOURS), computed from the
stored events with no model and no provider, for the page's mark and the
MCP's `age` field. The demo character on tests/degraded.py's VictoriaLogs
stand-in, read through the real store; an analysis "made" at a date of the
demo, the rest of the demo the play since (the review's flow, 2026-11-28:
analysed at level 38, then 17 h 07 of play)."""

from __future__ import annotations

from datetime import datetime

import pytest

from tests import degraded as D
from wowstats import analysis
from wowstats.analysis import auto
from wowstats.mcp import tools
from wowstats.mcp.store import Store
from wowstats.stores import SourceError, parse_t

LAB = {"ANALYSIS_STALE_PLAYED_HOURS": "15"}  # the lab's; no provider: none is needed
OFF = ("2026-11-13T00:00:00Z", "2026-11-14T00:00:00Z")  # /psrec off for that day: levels 40 to 43


@pytest.fixture(scope="module")
def stores():
    full = D.VL(D.rows_for("full"))
    gap = D.VL([r for r in D.rows_for("full") if r["feed"] != "wow-recorder"
                or not parse_t(OFF[0]) <= parse_t(r["_time"]) < parse_t(OFF[1])])
    yield {"full": full, "gap": gap}
    full.close()
    gap.close()


def setup(tmp_path, monkeypatch, vl, made_at: str | None) -> tuple[dict, Store]:
    env = {"ANALYSIS_STATE_DIR": str(tmp_path / "a"), "VL_URL": vl.url, "VM_URL": vl.url, **LAB}
    monkeypatch.setattr(auto, "_SERVICE", auto.Service(env))
    if made_at:
        analysis.save_state(env, D.CHAR, {"schema": analysis.SCHEMA, "char": D.CHAR,
                                          "runs": [{"at": made_at, "kind": "client", "by": "player"}]})
    return env, Store.from_env(env)


def made(day: str) -> str:
    return datetime.fromisoformat(day.replace("Z", "+00:00")).isoformat()


def test_17_hours_of_play_since_is_out_of_date_with_the_level_then_and_now(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made("2026-11-10T12:00:00Z"))
    g = auto.service().age(env, D.CHAR, st)
    assert g["out_of_date"] is True and "unknown_why" not in g
    assert (g["played_since"], g["refresh_after"], g["refresh_after_s"]) == ("17 h 07", "15 h 00", 15 * 3600)
    assert (g["level_then"], g["level_now"]) == (38, 46)
    assert g["made_at"].startswith("2026-11-10T12:00") and g["by"] == "player"
    assert g["ask"] == f"Using the wow connector, run the analyse prompt for {D.CHAR}."
    # The same timer dashboard_refresh reads: one definition.
    t = auto.service().timer_of(env, D.CHAR, st)
    assert t["due"] and t["played_since_s"] == g["played_since_s"]
    assert auto.service().timers(env, st, only=D.CHAR) == [t]


@pytest.mark.parametrize("day,played", [("2026-11-13T12:00:00Z", "13 h 22"), ("2026-11-18T21:00:00Z", "0 h 00")])
def test_under_the_threshold_it_is_current(stores, tmp_path, monkeypatch, day, played):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made(day))
    g = auto.service().age(env, D.CHAR, st)
    assert g["out_of_date"] is False and g["played_since"] == played and "unknown_why" not in g


def test_the_recorder_off_since_then_is_unknown_never_current(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["gap"], made("2026-11-12T12:00:00Z"))
    g = auto.service().age(env, D.CHAR, st)
    assert g["out_of_date"] is None and g["played_since_s"] < 15 * 3600
    assert g["unknown_why"].startswith("the Recorder missed ") and "since then (levels 40, 41, 42" in g["unknown_why"]


def test_enough_play_seen_is_out_of_date_whatever_the_recorder_missed(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["gap"], made("2026-11-01T12:00:00Z"))
    g = auto.service().age(env, D.CHAR, st)
    assert g["out_of_date"] is True and "unknown_why" not in g


def test_the_store_down_is_unknown(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made("2026-11-10T12:00:00Z"))

    def down(*a, **k):
        raise SourceError("connection refused")

    monkeypatch.setattr(st, "logs", down)
    g = auto.service().age(env, D.CHAR, st)
    assert g["out_of_date"] is None and g["played_since_s"] is None and g["unknown_why"]
    assert "refused" not in g["unknown_why"]  # the store's own text stays in the log


def test_no_analysis_no_age(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], None)
    assert auto.service().age(env, D.CHAR, st) is None


# ---------------------------------------------------------------- the MCP


def ctx(env: dict, st: Store) -> tools.Ctx:
    return tools.Ctx(store=st, default_char=D.CHAR, env=env)


def test_play_analysis_and_whats_new_carry_the_age(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made("2026-11-10T12:00:00Z"))
    a = tools.call(ctx(env, st), "play_analysis", {})
    assert a["age"]["out_of_date"] is True and a["age"]["played_since"] == "17 h 07"
    assert a["age"]["refresh_after"] == "15 h 00" and a["age"]["made_at"].startswith("2026-11-10")
    w = tools.call(ctx(env, st), "whats_new", {})
    assert w["age"] == a["age"]


def test_a_fresh_one_says_current_and_none_has_no_age(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made("2026-11-18T21:00:00Z"))
    assert tools.call(ctx(env, st), "play_analysis", {})["age"]["out_of_date"] is False
    env, st = setup(tmp_path / "none", monkeypatch, stores["full"], None)
    a = tools.call(ctx(env, st), "play_analysis", {})
    assert not a["available"] and "age" not in a
