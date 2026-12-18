"""Proc and on-use effects in the gear score (wow_forever_coach.itemeffects, 2026-12-02):
the stored file's schema, the generator's offline --check, and the scorer
with a stored value, without one, and per hand."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from wow_forever_coach import itemeffects
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import rows as gearrows
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("item_effects_export", ROOT / "tools" / "item_effects" / "export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)

THRASH_BLADE = "17705"
FIGHTS = {"level": 40, "fights": 120, "fight_s": 20.0, "cycle_s": 60.0, "melee_hits": 2400,
          "melee_hits_per_s": 1.0, "damage_per_hit": 30.0}


@pytest.fixture(scope="module")
def doc() -> dict:
    return json.loads(ex.OUT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fury() -> dict:
    ref = gearrefdata.reference()
    return gearweights.weights_for(ref, "WARRIOR", "fury", geartables.DEFAULT_MODE, None)[0]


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
    assert gearweights.score_with(info, fury) == pytest.approx(40 * fury["ap"])


def test_score_main_and_off_hand(fury):
    info = {"inv": 13, "class": 2, "stats": {},
            "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 70, "off": 25}}}}
    assert gearweights.score_with(info, fury) == pytest.approx(70 * fury["ap"])
    assert gearweights.score_with(info, fury, True) == pytest.approx(25 * fury["ap"])


def test_no_value_counts_nothing_and_says_so(fury):
    info = {"inv": 12, "stats": {"sta": 5}, "effect": {"not_counted": "the simulator has no code for it"}}
    assert gearweights.score_with(info, fury) == pytest.approx(5 * fury.get("sta", 0))
    line = gearrows.effect_note(info, fury)["effect"]
    assert "not counted" in line and "no code" in line


def test_another_spec_has_no_value(fury):
    w = {**fury, "_spec": "WARRIOR/arms"}
    info = {"inv": 12, "stats": {}, "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 40}}}}
    assert gearweights.score_with(info, w) == 0
    assert "not counted" in gearrows.effect_note(info, w)["effect"]


def test_health_on_use_needs_the_combat_log(fury):
    eff = {"facts": [{"type": "health_on_use", "health": 300, "how": "heal", "cooldown_s": 300}]}
    assert itemeffects.value(eff, "WARRIOR/fury", False, None) == {
        "stats": {}, "parts": [], "missing": [itemeffects.NEEDS_LOG]}
    got = itemeffects.value(eff, "WARRIOR/fury", False, FIGHTS)
    # cycle 60 s, cooldown 300 s: a use every 5 pulls, 60 health a pull, 4 stamina at 15 health a point
    # (Forever's 1 December 2026 patch, the levelling weights' ruleset)
    assert got["stats"] == {"sta": pytest.approx(4.0)}
    assert "needs your combat log" in itemeffects.note(itemeffects.value(eff, "WARRIOR/fury", False, None))


def test_when_struck_rate_and_stats():
    eff = {"facts": [{"type": "when_struck", "trigger_spell": 1, "chance": 0.05, "icd_s": 0, "rate_source": "client",
                      "lands": "health", "health": 100}]}
    # 1 hit a second at 5%: 0.05 procs a second, 1 a 20 s fight, 100 health, 100 / 15 stamina
    assert itemeffects.value(eff, None, False, FIGHTS)["stats"] == {"sta": pytest.approx(100 / 15)}
    assert itemeffects.proc_rate(1.0, 1.0, 9.0) == pytest.approx(0.1)  # the internal cooldown caps it


def test_on_use_stats_and_mana_need_no_fights():
    eff = {"facts": [{"type": "stat_on_use", "stats": {"dodgeRating": 120, "ap": 100}, "duration_s": 20,
                      "cooldown_s": 120},
                     {"type": "mana_on_use", "mana": 600, "how": "cost cut", "cooldown_s": 300, "duration_s": 15}]}
    got = itemeffects.value(eff, "WARRIOR/protection", False, None)
    assert got["stats"] == {"dodgeRating": pytest.approx(20), "ap": pytest.approx(100 / 6), "mp5": pytest.approx(10)}
    assert "whole cut" in itemeffects.note(got)
    # where the simulator values the item for the spec, its value stands alone: no mana, no
    # offensive stats on top; only the defensive stats, which a DPS sim gives 0
    eff["m"] = {"WARRIOR/protection": {"stat": "ap", "main": 7}}
    got = itemeffects.value(eff, "WARRIOR/protection", False, None)
    assert got["stats"] == {"ap": 7, "dodgeRating": pytest.approx(20)}


def test_a_stat_the_weights_ignore_is_not_shown_as_scored():
    """Restoration's healing profile gives attack power zero: a value in it adds nothing, and the card says so."""
    ref = gearrefdata.reference()
    prot = gearweights.weights_for(ref, "DRUID", "restoration", geartables.DEFAULT_MODE, None)[0]
    assert not gearweights.stat_weight(prot, "ap")
    info = {"inv": 13, "class": 2, "stats": {}, "effect": {"m": {"DRUID/restoration": {"stat": "ap", "main": 307}}}}
    assert gearweights.score_with(info, prot) == 0
    line = gearrows.effect_note(info, prot)["effect"]
    assert "adds nothing to this spec's score" in line and "scored as" not in line
    detail = {"stats": {"ap": 307}, "parts": ["simulated"], "missing": ["needs your combat log"]}
    assert "needs your combat log" in itemeffects.note(detail, lambda _: 0)


def test_the_card_shows_the_hand_it_is_scored_in(fury):
    info = {"inv": 13, "class": 2, "stats": {},
            "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": 72.5, "off": 26}}}}
    assert "26 attack power" in gearrows.effect_note(info, fury, True)["effect"]
    assert "72.5 attack power" in gearrows.effect_note(info, fury)["effect"]


def test_measures_from_a_prepared_copy():
    """The prepared build's fight_measures row, read from a real copy: melee swings alone (a spell's
    hits left out), the gap to the next fight in the cycle, the fights it rests on in the note."""
    from tests.analysis.test_semantic_stage2 import CHAR, creature, fight, pull, rec
    from wow_forever_coach.analysis import copies

    melee = {"kind": "creature", "npc": 1, "name": "Fixture 1", "spell": 0, "spell_name": "Melee",
             "damage": 120, "hits": 6}
    bolt = {"kind": "creature", "npc": 1, "name": "Fixture 1", "spell": 8, "spell_name": "Dark Bolt",
            "damage": 500, "hits": 2}
    rows = [rec(0, "session", level=10), rec(1, "xp", xp=100, xp_max=1000)]
    for t in (10, 40, 70):
        rows += pull(t, t + 9, t + 10, xp_reward=20)
        rows.append(fight(t, 10, [creature(1, 10, 1000, 9.0)], taken=[melee] + ([bolt] if t == 70 else [])))
    rows.append(rec(90, "xp", xp=160, xp_max=1000))
    cp = copies.build(rows, CHAR)
    try:
        m = itemeffects.measures(cp)
    finally:
        cp.close()
    # 3 fights of 10 s, 20 s to the next one twice: a fight of 10 s every 10 x 70 / 30 s
    # the player's casts a second of fight: Bolt 3 and Burn 1 a fight, over 30 s
    assert m == {"level": 10, "fights": 3, "fight_s": 10.0, "cycle_s": 23.33, "melee_hits": 18,
                 "melee_hits_per_s": 0.6, "damage_per_hit": 20.0, "cast_rates": {1: 0.3, 2: 0.1}}
    assert itemeffects.measures(None) is None
    eff = {"facts": [{"type": "when_struck", "trigger_spell": 1, "chance": 0.05, "icd_s": 0,
                      "rate_source": "client", "lands": "health", "health": 100}]}
    note = itemeffects.note(itemeffects.value(eff, None, False, m))
    assert "lower bound from melee swings" in note and "3 fights at level 10" in note

    # Ding in the same login. The old level's last gap never becomes the new level's first interval.
    rows += [rec(95, "level", level=11)]
    for t in (110, 140):
        rows.append(fight(t, 10, [creature(1, 11, 1000, 9.0)], taken=[melee]))
    cp = copies.build(rows, CHAR)
    try:
        newest = itemeffects.measures(cp)
        assert (newest["level"], newest["fights"], newest["cycle_s"]) == (11, 2, 20.0)
    finally:
        cp.close()


def test_check_names_what_moved(doc):
    """The generator's own code and settings fail the check; item data that moved is reported only."""
    now = ex.inputs()
    assert {k: doc["source"]["inputs"][k] for k in ex.CODE} == {k: now[k] for k in ex.CODE}
    stale = {**now, "simulator": "0" * 40, "presets": {**now["presets"], "WARRIOR/fury": "x"},
             "gear_items": {"count": now["gear_items"]["count"] - 12, "sha256": "x"}}
    lines = ex.moved(stale, now)
    assert any("simulator pin moved" in x and "full rerun" in x for x in lines)
    assert any(x.startswith("WARRIOR/fury's preset") for x in lines)
    assert not any("gear items" in x for x in lines)
    assert any(f"examined {now['gear_items']['count'] - 12}" in x for x in ex.drifted(stale, now))


def test_item_data_drift_fails_nothing(doc, tmp_path):
    moved = json.loads(json.dumps(doc))
    moved["source"]["inputs"]["gear_items"] = {"count": 1, "sha256": "x"}
    moved["source"]["inputs"]["client"] = {"build": "0.0.0.0"}
    p = tmp_path / "item-effects.json"
    p.write_text(json.dumps(moved), encoding="utf-8")
    assert ex.check(p) == []
    assert len(ex.drift(p)) == 2


def test_an_era_item_with_an_effect_says_it_is_not_counted(doc):
    era = [k for k, e in doc["items"].items() if e.get("not_counted") == ex.ERA_REASON]
    assert era
    info = {"inv": 12, "stats": {}, "effect": itemeffects.for_items()[era[0]]}
    ref = gearrefdata.reference()
    w = gearweights.weights_for(ref, "WARRIOR", "fury", geartables.DEFAULT_MODE, None)[0]
    assert "not counted (an item Forever's own item tables don't list" in gearrows.effect_note(info, w)["effect"]


def test_the_file_is_where_an_installed_package_looks(tmp_path):
    """The wheel puts the file where the installed module reads it (pyproject force-include), so a
    server installed from it, as the image runs, has the values: built here, imported from the wheel."""
    import subprocess
    import sys
    import zipfile

    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(tmp_path)], cwd=ROOT, check=True,
                   capture_output=True)
    (whl,) = tmp_path.glob("*.whl")
    site = tmp_path / "site"
    zipfile.ZipFile(whl).extractall(site)
    got = subprocess.run([sys.executable, "-I", "-c",
                          "import sys; sys.path.insert(0, sys.argv[1]); import wow_forever_coach.itemeffects as m; "
                          "print(m.__file__.startswith(sys.argv[1]), bool(m.for_items()))", str(site)],
                         check=True, capture_output=True, text=True, cwd=tmp_path)
    assert got.stdout.split() == ["True", "True"], got.stderr


def test_a_simulated_loss_is_never_subtracted(fury):
    """The simulator's Ravager is a 9 s channel with no swings: a loss, not counted (null), so the
    sword scores from its stats alone; an on-use loss likewise; a positive value is unchanged."""
    ref = gearrefdata.reference()
    ravager = ref.item(7717)
    assert ravager["effect"]["m"]["WARRIOR/fury"]["main"] < 0
    bare = {k: v for k, v in ravager.items() if k != "effect"}
    assert gearweights.score_with(ravager, fury) == pytest.approx(gearweights.score_with(bare, fury))
    line = gearrows.effect_note(ravager, fury)["effect"]
    assert "not counted" in line and "loss" in line
    use = {"inv": 12, "stats": {}, "effect": {"m": {"WARRIOR/fury": {"stat": "ap", "main": -13}}, "use": True}}
    assert gearweights.score_with(use, fury) == 0
    assert "not pressing it costs nothing" in gearrows.effect_note(use, fury)["effect"]
    thrash = ref.item(17705)
    assert gearweights.score_with(thrash, fury) == pytest.approx(
        gearweights.score_with({**thrash, "effect": None}, fury) + 72.5 * fury["ap"])


def test_a_charged_on_use_is_its_charges_not_a_cooldown():
    """The Manual Crowd Pummeler's haste: 3 uses in the item's life (ItemEffect.Charges), not one
    every 3 minutes. Nothing of it counts in the lasting score, and the card says why."""
    eff = {"m": {"SHAMAN/enhancement": {"stat": "ap", "main": 190}}, "use": True, "charges": 3}
    got = itemeffects.value(eff, "SHAMAN/enhancement", False, None)
    assert got["stats"] == {} and "3 uses in the item's life" in itemeffects.note(got)
    # a charged on-use fact counts nothing either; an uncharged one next to it still counts
    facts = {"facts": [{"type": "stat_on_use", "stats": {"ap": 100}, "duration_s": 20, "cooldown_s": 120,
                        "charges": 5},
                       {"type": "stat_on_use", "stats": {"ap": 60}, "duration_s": 20, "cooldown_s": 120}]}
    got = itemeffects.value(facts, None, False, None)
    assert got["stats"] == {"ap": pytest.approx(10)} and any("5 charges" in m for m in got["missing"])


def test_charges_come_from_the_client_rows(doc):
    """--charges sets each effect's charges from ItemEffect rows without touching a value; an
    unlimited effect (Charges 0) carries none, a used-up one (-1) counts its one use."""
    item = json.loads(json.dumps(doc))
    iid, e = next((k, v) for k, v in item["items"].items()
                  if v.get("measured") and [k["kind"] for k in v["effects"]] == ["use"])
    spell = e["effects"][0]["spell"]
    rows = [{"ID": "1", "SpellID": str(spell), "TriggerType": ex.ON_USE, "Charges": "3"}]
    xs = [{"ItemEffectID": "1", "ItemID": iid}]
    before = json.dumps(e["measured"])
    assert ex.refresh_charges(item, rows, xs) == 1
    assert e["effects"][0]["charges"] == 3 and json.dumps(e["measured"]) == before
    rows[0]["Charges"] = "0"
    ex.refresh_charges(item, rows, xs)
    assert "charges" not in e["effects"][0]
    rows[0]["Charges"] = "-1"
    ex.refresh_charges(item, rows, xs)
    assert e["effects"][0]["charges"] == 1


def test_the_pummeler_carries_its_charges(doc):
    """The committed file has the client's charges on the item the demo misjudged."""
    assert itemeffects.for_items()["9449"]["charges"] == doc["items"]["9449"]["effects"][0]["charges"] > 0


def test_check_refuses_a_charge_that_is_not_a_count(doc, tmp_path):
    bad = json.loads(json.dumps(doc))
    bad["items"]["9449"]["effects"][0]["charges"] = -3
    p = tmp_path / "item-effects.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    assert any("9449" in line and "charges" in line for line in ex.check(p))


def test_a_cost_cut_on_every_spell_is_what_the_casts_save():
    """Robes of Insight (Insight, spell 18820: every spell's mana cost -200 for 12 s, no charge limit)
    for a level-51 Shadow priest: SW:P 385, Mind Blast 265 and Mind Flay 135 at half cost in
    Shadowform, one SW:P, one Mind Blast and three Mind Flays in the window, 527.5 mana a use, scored as
    that mp5 on the levelling weights (the robe against Dreamweave Vest moves with them: 7% better while
    intellect was 0.92 a point, 4% worse since 2026-12-15 on its 24 intellect)."""
    ref = gearrefdata.reference()
    w = gearweights.weights_for(ref, "PRIEST", "shadow", "lvl", 51)[0]
    robe, vest = ref.item(940), ref.item(10021)
    assert robe["effect"]["facts"][0]["aura_charges"] == 0
    got = itemeffects.value(robe["effect"], "PRIEST/shadow", False, None, 51)
    assert got["stats"]["mp5"] == pytest.approx(527.5 * 5 / 600)
    bare = {k: v for k, v in robe.items() if k != "effect"}
    assert gearweights.score_with(robe, w) - gearweights.score_with(bare, w) == pytest.approx(527.5 * 5 / 600 * w["mp5"])
    assert vest["stats"]  # the comparison item stays in the data
    assert "level-51 rotation" in gearrows.effect_note(robe, w)["effect"]
    # the character's own casts, when the log has them: 0.2 Mind Flays (67.5 each) a second for 12 s
    fights = {**FIGHTS, "level": 51, "cast_rates": {17313: 0.2}}
    got = itemeffects.value(robe["effect"], "PRIEST/shadow", False, fights, 51)
    assert got["stats"]["mp5"] == pytest.approx(12 * 0.2 * 67.5 * 5 / 600)
    assert "your casts in 120 fights" in itemeffects.note(got)


def test_a_one_charge_cost_cut_keeps_the_whole_cut_on_one_spell():
    fact = {"type": "mana_on_use", "mana": 200, "how": "cost cut", "cooldown_s": 600, "duration_s": 12,
            "cut": 200, "schools": 126, "aura_charges": 1}
    got = itemeffects.value({"facts": [fact]}, "PRIEST/shadow", False, None, 51)
    assert got["stats"]["mp5"] == pytest.approx(200 * 5 / 600)
    assert "whole cut" in itemeffects.note(got)
