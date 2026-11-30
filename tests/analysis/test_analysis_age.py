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
from wowstats.analysis import auto, prep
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


# ---------------------------------------------------------------- the status, in every state


def versioned(env: dict, at: str, prep_version: int) -> None:
    """An analysis whose run kept its manifest, as every run since 0.7.0 does."""
    analysis.save_state(env, D.CHAR, {
        "schema": analysis.SCHEMA, "char": D.CHAR, "manifests": {"m1": {"id": "m1", "prep_version": prep_version}},
        "runs": [{"at": at, "kind": "client", "by": "player", "manifest": "m1"}]})


@pytest.mark.parametrize("vl,day,state,said", [
    ("full", None, "never_run", "no play analysis yet"),
    ("full", "2026-11-18T21:00:00Z", "current", "is current (made by your assistant on 2026-11-18, 0 h 00 of play ago"),
    ("full", "2026-11-13T12:00:00Z", "getting_old", "is getting old (made by your assistant on 2026-11-13, 13 h 22"),
    ("full", "2026-11-10T12:00:00Z", "out_of_date", "is out of date (made by your assistant on 2026-11-10, 17 h 07 "
                                                    "of play ago, at level 38 (now 46)"),
    ("gap", "2026-11-12T12:00:00Z", "age_unknown", "may be out of date"),
])
def test_the_status_says_where_the_analysis_stands_in_every_state(stores, tmp_path, monkeypatch, vl, day, state,
                                                                  said):
    """One object for the page's line and the MCP's field (Service.freshness):
    the owner read "11 h 14 of play old" in an answer and found nothing on
    the page until it was out of date (2026-11-30)."""
    env, st = setup(tmp_path, monkeypatch, stores[vl], made(day) if day else None)
    s = auto.service().freshness(env, D.CHAR, st)
    assert s["state"] == state and said in s["said"], s["said"]
    # No model on this server: the one way is the person's own assistant, and it says so.
    assert s["refresh"] == {"assistant": f"Using the wow connector, run the analyse prompt for {D.CHAR}."}
    assert "call dashboard_refresh" in s["said"] and "Refresh button" not in s["said"]
    if state == "never_run":
        assert s["played_s"] > 40 * 3600 and "made_at" not in s
    else:
        # The age's own facts, unchanged: one timer under both.
        g = auto.service().age(env, D.CHAR, st)
        assert {k: s[k] for k in g if k != "ask"} == {k: v for k, v in g.items() if k != "ask"}
        assert (s["getting_old_after"], s["refresh_after"]) == ("10 h 00", "15 h 00")  # the nudge's lead: 5 h before
        assert s["version"] == {"made_on": None, "now": prep.PREP_VERSION, "older": False}


def test_an_analysis_made_on_older_prepared_data_says_so_whatever_its_age(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], None)
    versioned(env, made("2026-11-18T21:00:00Z"), prep.PREP_VERSION - 2)
    s = auto.service().freshness(env, D.CHAR, st)
    assert s["state"] == "older_version" and s["out_of_date"] is False
    assert s["version"] == {"made_on": prep.PREP_VERSION - 2, "now": prep.PREP_VERSION, "older": True}
    assert (f"made on older analysis data (prepared data {prep.PREP_VERSION - 2}, the server now serves "
            f"{prep.PREP_VERSION}") in s["said"]
    versioned(env, made("2026-11-18T21:00:00Z"), prep.PREP_VERSION)
    assert auto.service().freshness(env, D.CHAR, st)["state"] == "current"


def test_every_place_that_names_the_version_the_server_serves_names_the_same_one(stores, tmp_path, monkeypatch):
    """The lab after 0.13.7 (2026-11-30): the status line said "prepared data
    17, the server now serves 30" and the findings under it "to revalidate:
    prep version 13 -> 25" and "17 -> 25". The reasons were the text the
    last nightly recheck wrote, under the version the server had that night;
    the upgrade since had moved it and no recheck had run yet. Every reader
    (play_analysis, the page's chips, analysis_brief's list) compares with
    the running server's, and the last run's build is said as the last
    run's."""
    from wowstats.analysis import drive, manifest

    now = prep.PREP_VERSION
    judged, made_on, rechecked = now - 17, now - 13, now - 5

    def build(v: int, forever_db: str) -> dict:
        return {"id": f"m{v}", "prep_version": v, "semantic_hash": manifest.semantic_hash(),
                "reference": {"forever_db": forever_db}, "settings": {"timezone": prep.TZ_NAME}}

    def kept(key: str, v: int, why: list[str]) -> dict:
        return {"key": key, "title": key, "text": "Nothing counted here.", "sql": "SELECT 1 AS n", "weight": 1.0,
                "manifest": f"m{v}", "revalidate": {"since": made("2026-11-19T03:00:00Z"), "why": why}}

    env, st = setup(tmp_path, monkeypatch, stores["full"], None)
    analysis.save_state(env, D.CHAR, {
        "schema": analysis.SCHEMA, "char": D.CHAR,
        "manifests": {b["id"]: b for b in (build(judged, "2026.11.1"), build(made_on, "2026.11.2"),
                                           build(rechecked, "2026.11.2"), build(now, "2026.11.2"))},
        "findings": {"old": kept("old", judged, [f"prep version {judged} -> {rechecked}",
                                                 "forever_db 2026.11.1 -> 2026.11.2"]),
                     "newer": kept("newer", made_on, [f"prep version {made_on} -> {rechecked}"]),
                     # Judged under what the server serves again (a rollback since the recheck marked it).
                     "back": kept("back", now, [f"prep version {now} -> {rechecked}"])},
        "runs": [{"at": made("2026-11-18T21:00:00Z"), "kind": "client", "by": "player", "manifest": f"m{made_on}"},
                 {"at": made("2026-11-19T03:00:00Z"), "kind": "recheck", "manifest": f"m{rechecked}"}]})
    a = tools.call(ctx(env, st), "play_analysis", {})
    assert a["analysis_status"]["version"] == {"made_on": made_on, "now": now, "older": True}
    why = {f["key"]: f["revalidate"]["why"] for f in a["findings"]}
    back = why.pop("back")
    assert why == {"old": [f"prep version {judged} -> {now}", "forever_db 2026.11.1 -> 2026.11.2"],
                   "newer": [f"prep version {made_on} -> {now}"]}
    assert {f["key"]: f["why"] for f in drive.to_revalidate(env, D.CHAR)} == why
    # "back" is the next recheck's: said so, shown as not checked yet, handed to no run and retired by none.
    assert back == [analysis.HOLDS_AGAIN] and not analysis.awaits_analysis({"revalidate": {"why": back}})
    assert analysis.awaits_analysis({"revalidate": {"why": why["old"]}}) and not analysis.awaits_analysis({})
    # The build of the last run is that run's: no version beside the status that reads as the server's.
    assert "manifest" not in a and a["last_run"]["build"]["prep_version"] == rechecked
    assert a["last_run"]["kind"] == "recheck" and a["to_revalidate"] == 3


def test_play_analysis_and_character_summary_carry_the_same_status_on_every_answer(stores, tmp_path, monkeypatch):
    env, st = setup(tmp_path, monkeypatch, stores["full"], made("2026-11-10T12:00:00Z"))
    want = auto.service().freshness(env, D.CHAR, st)
    assert tools.call(ctx(env, st), "play_analysis", {})["analysis_status"] == want
    assert tools.call(ctx(env, st), "character_summary", {})["analysis_status"] == want
    # With none kept too: never run, not an absent field.
    env, st = setup(tmp_path / "none", monkeypatch, stores["full"], None)
    a = tools.call(ctx(env, st), "play_analysis", {})
    assert not a["available"] and a["analysis_status"]["state"] == "never_run"


def test_a_read_that_failed_is_said_and_never_becomes_a_state(stores, tmp_path, monkeypatch):
    """tests/invariants/test_incomplete.py, 2026-11-30: with the store down
    play_analysis answered never_run and said nothing of the read. "Never
    run" is a state folder that was read and holds no analysis; what
    couldn't be read is in the status, in the store's public words."""
    env, st = setup(tmp_path, monkeypatch, stores["full"], None)
    down = Store(vl_url="http://127.0.0.1:9", vm_url="http://127.0.0.1:9")  # nothing listens
    didnt = "the data store didn't answer"
    # No analysis kept, and the play on record can't be counted: said, not left out.
    s = auto.service().freshness(env, D.CHAR, down)
    assert s["state"] == "never_run" and s["played_s"] is None and didnt in s["unknown_why"]
    assert f"no play analysis yet (its play on record couldn't be counted: {s['unknown_why']})" in s["said"]
    a = tools.call(ctx(env, down), "play_analysis", {})
    assert not a["available"] and didnt in a["analysis_status"]["unknown_why"]
    # One kept: its age is unknown, never current.
    analysis.save_state(env, D.CHAR, {"schema": analysis.SCHEMA, "char": D.CHAR,
                                      "runs": [{"at": made("2026-11-18T21:00:00Z"), "kind": "client", "by": "player"}]})
    assert auto.service().freshness(env, D.CHAR, st)["state"] == "current"
    s = auto.service().freshness(env, D.CHAR, down)
    assert s["state"] == "age_unknown" and s["played_since_s"] is None and didnt in s["unknown_why"]
    assert s["unknown_why"] in s["said"] and "current" not in s["said"]
    # A kept file that doesn't read is not "no analysis".
    (analysis.char_dir(env, D.CHAR) / analysis.STATE_FILE).write_text('{"schema": 1, "runs": [{"at": "2026-11-1')
    s = auto.service().freshness(env, D.CHAR, st)
    assert (s["state"], s["unknown_why"]) == ("unknown", "its kept file is damaged")
    assert s["said"].startswith(f"{D.CHAR}'s play analysis couldn't be read: its kept file is damaged. ")
    assert s["refresh"]["assistant"]
