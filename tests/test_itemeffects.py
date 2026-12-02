"""Proc and on-use effects in the gear score (wowstats.itemeffects, 2026-12-02):
the stored file's schema, the generator's offline --check, and the scorer
with a stored value, without one, and per hand."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from wowstats import gear, itemeffects

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("item_effects_export", ROOT / "tools" / "item_effects" / "export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)

THRASH_BLADE = "17705"
FIGHTS = {"level": 40, "fights": 120, "fight_s": 20.0, "cycle_s": 60.0, "hits_per_s": 1.0, "damage_per_hit": 30.0}


@pytest.fixture(scope="module")
def doc() -> dict:
    return json.loads(ex.OUT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fury() -> dict:
    ref = gear.reference()
    return gear.weights_for(ref, "WARRIOR", "fury")[0]


def test_check_passes_on_the_stored_file():
    assert ex.check() == []


def test_check_catches_a_changed_value(doc, tmp_path):
    bad = json.loads(json.dumps(doc))
    iid, e = next((k, v) for k, v in bad["items"].items() if v.get("measured"))
    spec = next(iter(e["measured"]))
    hand = next(iter(e["measured"][spec]))
    e["measured"][spec][hand]["value"] += 100
    p = tmp_path / "item-effects.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    assert any(iid in line for line in ex.check(p))


def test_schema(doc):
    src = doc["source"]
    assert doc["schema"] == ex.SCHEMA
    assert src["simulator"]["commit"] == ex.pin()
    assert src["settings"]["iterations"] == ex.ITERATIONS and src["settings"]["seed"] == ex.SEED
    step = src["spread"]["rounding_step"]
    assert step >= src["spread"]["p90"]
    assert set(doc["specs"]) <= set(ex.SIM_SPECS)
    for iid, e in doc["items"].items():
        assert e["effects"], iid
        for spec, hands in (e.get("measured") or {}).items():
            assert spec in doc["specs"] and set(hands) <= {"main", "off"}, iid
            for x in hands.values():
                assert round(x["value"] / step, 6) == round(x["value"] / step), iid  # rounded to the step
        for f in e.get("facts") or []:
            assert f["type"] in {"stat_on_use", "mana_on_use", "health_on_use", "when_struck"}, iid
        # an effect nothing values says why, and is never a 0
        assert bool(e.get("not_counted")) == (not e.get("measured") and not e.get("facts")), iid


def test_thrash_blade_values_both_hands(doc):
    m = doc["items"][THRASH_BLADE]["measured"]["WARRIOR/fury"]
    assert m["main"]["value"] > m["off"]["value"] > 0


def test_score_with_a_stored_value(fury):
    info = {"inv": 12, "stats": {}, "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 40}}}}
    assert gear.score_with(info, fury) == pytest.approx(40 * fury["ap"])


def test_score_main_and_off_hand(fury):
    info = {"inv": 13, "class": 2, "stats": {},
            "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 70, "off": 25}}}}
    assert gear.score_with(info, fury) == pytest.approx(70 * fury["ap"])
    assert gear.score_with(info, fury, True) == pytest.approx(25 * fury["ap"])


def test_no_value_counts_nothing_and_says_so(fury):
    info = {"inv": 12, "stats": {"sta": 5}, "effect": {"not_counted": "the simulator has no code for it"}}
    assert gear.score_with(info, fury) == pytest.approx(5 * fury["sta"])
    line = gear.effect_note(info, fury)["effect"]
    assert "not counted" in line and "no code" in line


def test_another_spec_has_no_value(fury):
    w = {**fury, "_spec": "WARRIOR/arms"}
    info = {"inv": 12, "stats": {}, "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 40}}}}
    assert gear.score_with(info, w) == 0
    assert "not counted" in gear.effect_note(info, w)["effect"]


def test_health_on_use_needs_the_combat_log(fury):
    eff = {"facts": [{"type": "health_on_use", "health": 300, "how": "heal", "cooldown_s": 300}]}
    assert itemeffects.value(eff, "WARRIOR/fury", False, None) == {
        "stats": {}, "parts": [], "missing": [itemeffects.NEEDS_LOG]}
    got = itemeffects.value(eff, "WARRIOR/fury", False, FIGHTS)
    # cycle 60 s, cooldown 300 s: a use every 5 pulls, 60 health a pull, 6 stamina
    assert got["stats"] == {"sta": pytest.approx(6.0)}
    assert "needs your combat log" in itemeffects.note(itemeffects.value(eff, "WARRIOR/fury", False, None))


def test_when_struck_rate_and_stats():
    eff = {"facts": [{"type": "when_struck", "trigger_spell": 1, "chance": 0.05, "icd_s": 0, "rate_source": "client",
                      "lands": "health", "health": 100}]}
    # 1 hit a second at 5%: 0.05 procs a second, 1 a 20 s fight, 100 health, 10 stamina
    assert itemeffects.value(eff, None, False, FIGHTS)["stats"] == {"sta": pytest.approx(10.0)}
    assert itemeffects.proc_rate(1.0, 1.0, 9.0) == pytest.approx(0.1)  # the internal cooldown caps it


def test_on_use_stats_and_mana_need_no_fights():
    eff = {"facts": [{"type": "stat_on_use", "stats": {"dodgeRating": 120, "ap": 100}, "duration_s": 20,
                      "cooldown_s": 120},
                     {"type": "mana_on_use", "mana": 600, "how": "cost cut", "cooldown_s": 300, "duration_s": 15}]}
    got = itemeffects.value(eff, "WARRIOR/protection", False, None)
    assert got["stats"] == {"dodgeRating": pytest.approx(20), "ap": pytest.approx(100 / 6), "mp5": pytest.approx(10)}
    assert "whole cut" in itemeffects.note(got)
    # a simulated spec counts its offensive stats from the sim only: never twice
    eff["m"] = {"WARRIOR/protection": {"stat": "ap", "main": 7}}
    got = itemeffects.value(eff, "WARRIOR/protection", False, None)
    assert got["stats"] == {"ap": 7, "dodgeRating": pytest.approx(20), "mp5": pytest.approx(10)}


def test_measures_from_the_layer():
    answers = {("fights", "fight_s", "damage_taken"): [[39, 10, 150.0, 900.0], [40, 20, 400.0, 3000.0]],
               ("source_hits",): [[40, 100]],
               ("fight_gap_s", "pull_fight_s"): [[40, 600.0, 400.0]]}

    def run(q):
        return {"columns": ["level", *q["metrics"]], "rows": answers[tuple(q["metrics"])], "more": False}

    m = itemeffects.measures(run, 40)
    assert m == {"level": 40, "fights": 20, "fight_s": 20.0, "cycle_s": 50.0, "hits_per_s": 0.25,
                 "damage_per_hit": 30.0}
    assert itemeffects.measures(None, 40) is None


def test_check_names_what_moved(doc):
    now = ex.inputs()
    assert doc["source"]["inputs"] == now  # nothing moved since the file was made
    stale = {**now, "simulator": "0" * 40, "presets": {**now["presets"], "WARRIOR/fury": "x"},
             "gear_items": {"count": now["gear_items"]["count"] - 12, "sha256": "x"}}
    lines = ex.moved(stale, now)
    assert any("simulator pin moved" in x and "full rerun" in x for x in lines)
    assert any(x.startswith("WARRIOR/fury's preset") for x in lines)
    assert any(f"examined {now['gear_items']['count'] - 12}" in x for x in lines)


def test_a_simulated_loss_is_never_subtracted(fury):
    """The simulator's Ravager is a 9 s channel with no swings: a loss, not counted (null), so the
    sword scores from its stats alone; an on-use loss likewise; a positive value is unchanged."""
    ref = gear.reference()
    ravager = ref.item(7717)
    assert ravager["effect"]["m"]["WARRIOR/fury"]["main"] < 0
    bare = {k: v for k, v in ravager.items() if k != "effect"}
    assert gear.score_with(ravager, fury) == pytest.approx(gear.score_with(bare, fury))
    line = gear.effect_note(ravager, fury)["effect"]
    assert "not counted" in line and "loss" in line
    use = {"inv": 12, "stats": {}, "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": -13}}, "use": True}}
    assert gear.score_with(use, fury) == 0
    assert "not pressing it costs nothing" in gear.effect_note(use, fury)["effect"]
    thrash = ref.item(17705)
    assert gear.score_with(thrash, fury) == pytest.approx(
        gear.score_with({**thrash, "effect": None}, fury) + 72.5 * fury["ap"])
