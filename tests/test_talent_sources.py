"""The talent history from the state history (views.talent_history, the MCP's
talent_changes and the page's /api/talents), on the demo and its degraded
scenarios (tests/degraded.py): every source shown, none hidden, each change
with its source, basis and window; a source that went quiet while others
moved on is outpaced, never current; with the required addons alone the
Recorder's learned talent spells still give the changes. And the class
meta's talents gap: its move is the coverage's fix, or none."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wow_forever_coach.analysis import drive
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore

SHADOWFORM = 15473  # a Priest talent's own spell (data/class-reference.json, from the client's tables)
LEARNED = "2026-11-16T19:00:00.000Z"


def _learn(rows: list[dict]) -> list[dict]:
    """The demo with one Recorder learn record of a talent spell."""
    return [*rows, {"_time": LEARNED, "feed": "wow-recorder", "char": D.CHAR, "kind": "learn",
                    "spell_id": str(SHADOWFORM), "source_id": "rec:test:9:1", "component": "wow", "layer": "app"}]


def call(rows: list[dict], tmp_path, monkeypatch, *tools: str) -> list[dict]:
    monkeypatch.setenv("WOW_ITEMS", "off")
    vl = D.VL(rows)
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
    drive._WS.clear()
    T._MISSING.clear()
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            return [T.call(ctx, t, {"char": D.CHAR}) for t in tools]
    finally:
        vl.close()
        drive._WS.clear()
        T._MISSING.clear()


def by_source(a: dict) -> dict:
    return {s["source"]: s for s in a["sources"]}


def test_every_source_is_shown_and_the_quiet_one_stays_current(tmp_path, monkeypatch):
    """The demo's WoWSims Exporter last saved days before the Recorder's and
    the gear sheets' newer reads: its changes are listed. No talent change
    was stored after its newest read, so it reads current: newer reads of
    other things never outpace it (parked 134). The Recorder, seen to the
    end, is current."""
    (a,) = call(D.rows_for("full", short=True), tmp_path, monkeypatch, "talent_changes")
    src = by_source(a)
    assert set(src) >= {"recorder", "wowsims", "altoholic"}
    assert src["wowsims"]["status"] == "current" and src["wowsims"]["last_read"]
    assert src["recorder"]["status"] == "current"
    assert src["altoholic"]["status"] == "no_events"
    assert all(s["shows"] and s["cannot_show"] for s in a["sources"] if s["source"] != "battlenet")
    assert a["changes"] and {c["source"] for c in a["changes"]} == {"wowsims"}
    for c in a["changes"]:
        assert c["basis"] in ("event", "reads", "first_seen", "approx")
        assert c["window_start"] <= c["t"] and c["window_s"] >= 0
    assert [c["t"] for c in a["changes"]] == sorted((c["t"] for c in a["changes"]), reverse=True)
    trees = [t["tree"] for t in a["changes"][0]["after"]]
    assert len(trees) == len(set(trees))


def test_the_required_addons_alone_date_a_talent_spell_to_the_second(tmp_path, monkeypatch):
    (a,) = call(_learn(D.rows_for("required-only", short=True)), tmp_path, monkeypatch, "talent_changes")
    src = by_source(a)
    assert src["wowsims"]["status"] == "no_events" and src["recorder"]["status"] == "current"
    assert "points per tree" in src["recorder"]["cannot_show"]
    (c,) = a["changes"]
    assert (c["source"], c["basis"], c["window_s"], c["t"]) == ("recorder", "event", 0, LEARNED[:19] + "Z")
    assert c["gained"] == [{"name": "Shadowform", "spell": SHADOWFORM, "from": None, "to": None}]
    assert c["before"] == c["after"] == []


def test_without_wowsims_its_source_says_nothing_came(tmp_path, monkeypatch):
    (a,) = call(D.rows_for("no-wowsims", short=True), tmp_path, monkeypatch, "talent_changes")
    assert by_source(a)["wowsims"]["status"] == "no_events"
    assert not any(c["source"] == "wowsims" for c in a["changes"])


@pytest.mark.parametrize("sc", ["full", "required-only", "no-wowsims"])
def test_the_talents_gap_never_asks_for_a_wowsims_save(sc, tmp_path, monkeypatch):
    """No Battle.net client on the demo's site: nothing to do, so the gap
    shows without a move, and never "Save a WoWSims Exporter build"."""
    (m,) = call(D.rows_for(sc), tmp_path, monkeypatch, "class_meta")
    gaps = [g for g in (m.get("adherence") or {}).get("gaps") or [] if g.get("kind") == "talents"]
    assert "WoWSims" not in str(gaps)
    for g in gaps:
        if "aren't on your page" in g["title"]:
            assert "action" not in g
