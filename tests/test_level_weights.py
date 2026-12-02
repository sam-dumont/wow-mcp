"""Levelling stat weights from our own model (wowstats.levelmodel,
wowstats.levelweights, tools/level_weights/export.py, 2026-12-02): the
stored file follows from its stored inputs (--check), the model's
mechanisms, and the gear scorer's Leveling mode reading it. About 3 s: the
check runs the model once over the stored inputs; the rest are lookups."""

from __future__ import annotations

import functools
import importlib.util
import json
import tomllib
from pathlib import Path

import pytest

from wowstats import gear, levelmodel, levelweights

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("level_weights_export", ROOT / "tools" / "level_weights" / "export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)

SPEC = "PRIEST/shadow"
STAFF_OF_LORE, STAFF_OF_THE_SHADE = 10826, 2549


@pytest.fixture(scope="module")
def doc() -> dict:
    return json.loads(ex.OUT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def checked(doc):
    """compute() once per stored input set: the check and the tamper test share it."""
    real = ex.compute
    memo = functools.lru_cache(maxsize=4)(lambda key: real(json.loads(key)))
    ex.compute = lambda src: json.loads(json.dumps(memo(json.dumps(src, sort_keys=True))))
    yield ex
    ex.compute = real


def test_check_passes_on_the_stored_file(checked):
    assert checked.check() == []


def test_check_catches_a_changed_weight(checked, doc, tmp_path):
    bad = json.loads(json.dumps(doc))
    bad["specs"][SPEC]["brackets"][4]["weights"]["spi"] += 0.5
    p = tmp_path / "level-weights.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    assert any("brackets" in b for b in checked.check(p))


def test_every_bracket_is_normalised_to_spell_damage(doc):
    br = doc["specs"][SPEC]["brackets"]
    assert [(b["from"], b["to"]) for b in br] == ex.BRACKETS
    assert all(b["weights"]["sp"] == 1.0 and b["weights"]["dmgheal"] == 1.0 for b in br)


def _level(doc, L: int) -> tuple[dict, dict]:
    src = doc["inputs"][SPEC]
    return ex.level_inputs(src, L), doc["specs"][SPEC]["levels"][str(L)]["talents"]


def test_spirit_tap_raises_spirit_and_nothing_left_to_drink_prices_it_zero(doc):
    inp, tal = _level(doc, 45)
    with_tap = levelmodel.weights(levelmodel.Stats(), inp, tal, ex.RULES)["weights"]["spi"]
    without = levelmodel.weights(levelmodel.Stats(), inp, {k: v for k, v in tal.items() if k != "Spirit Tap"},
                                 ex.RULES)["weights"]["spi"]
    assert with_tap > without > 0
    long_gap = {**inp, "gap_s": 600.0}  # the gap's regeneration refills everything: no drinking
    assert levelmodel.weights(levelmodel.Stats(), long_gap, tal, ex.RULES)["weights"]["spi"] == 0


def test_spirit_tap_counts_only_on_the_players_killing_blows(doc):
    inp, tal = _level(doc, 45)
    solo = levelmodel.weights(levelmodel.Stats(), inp, tal, ex.RULES)["weights"]["spi"]
    tagged = levelmodel.weights(levelmodel.Stats(), {**inp, "killing_blow_share": 0.0}, tal, ex.RULES)
    assert ex.RULES["reference_killing_blow_share"] == 1.0 and tagged["weights"]["spi"] < solo


def test_a_rest_sessions_overhead_prices_the_pools(doc):
    """A bigger pool means fewer sessions per kill: with an overhead,
    stamina or intellect gains; without one (the reference), the pools
    save nothing."""
    inp, tal = _level(doc, 45)
    assert inp["session_s"] == ex.RULES["reference_session_s"] == 0.0
    none = levelmodel.weights(levelmodel.Stats(), inp, tal, ex.RULES)["weights"]
    some = levelmodel.weights(levelmodel.Stats(), {**inp, "session_s": 20.0}, tal, ex.RULES)["weights"]
    assert none["sta"] == 0 and some["sta"] + some["int"] > none["sta"] + none["int"]


def test_each_weight_splits_into_kill_speed_and_downtime(doc):
    for b in doc["specs"][SPEC]["brackets"]:
        kill, down, w = b["split"]["kill"], b["split"]["downtime"], b["weights"]
        assert abs(kill["spi"] + down["spi"] - w["spi"]) < 0.002
        assert kill["spi"] == 0 and kill["mp5"] == 0  # regeneration never shortens a fight


def test_the_wand_is_priced_while_it_is_the_filler(doc):
    br = {(b["from"], b["to"]): b["weights"] for b in doc["specs"][SPEC]["brackets"]}
    assert br[(21, 30)]["wand"] > 1 and br[(51, 59)]["wand"] == 0


def test_hit_is_worth_nothing_at_the_spell_miss_floor(doc):
    inp, tal = _level(doc, 45)
    assert tal.get("Shadow Focus", 0) >= ex.RULES["spell_miss_same_level_pct"] - ex.RULES["spell_miss_floor_pct"]
    assert levelmodel.weights(levelmodel.Stats(), inp, tal, ex.RULES)["weights"]["hit"] == 0


def test_leveling_mode_reads_the_model_for_a_covered_level():
    ref = gear.reference()
    flat, _ = gear.weights_for(ref, "PRIEST", "shadow", "lvl")
    w, info = gear.weights_for(ref, "PRIEST", "shadow", "lvl", 45)
    model = levelweights.for_level("PRIEST", "shadow", 45)
    assert info["model"]["levels"] == [41, 50]
    assert all(w[k] == v for k, v in model["weights"].items())
    assert w["haste"] == flat["haste"]  # a stat the model doesn't price keeps ForeverDB's weight
    assert gear.score_source(info)["text"].startswith("Weights: our levelling model (levels 41-50")
    assert gear.score_source(info)["url"] == gear.CREDIT["url"]


@pytest.mark.parametrize("cls,key,mode,level", [("PRIEST", "shadow", "lvl", 60), ("PRIEST", "shadow", "pve", 45),
                                                ("WARRIOR", "fury", "lvl", 45), ("PRIEST", "shadow", "lvl", None)])
def test_everything_else_keeps_foreverdb(cls, key, mode, level):
    ref = gear.reference()
    w, info = gear.weights_for(ref, cls, key, mode, level)
    assert (w, info) == gear.weights_for(ref, cls, key, mode)
    assert "model" not in info and gear.score_source(info) == gear.CREDIT


def test_the_staves_in_the_forties():
    """The issue's example (#491), scored with the 41-50 bracket: the
    candidate's spell damage, intellect and spirit beat 37 shadow damage
    and 15 stamina. Recorded, not tuned to."""
    ref = gear.reference()
    w, _ = gear.weights_for(ref, "PRIEST", "shadow", "lvl", 45)
    assert gear.score_with(ref.item(STAFF_OF_LORE), w) > gear.score_with(ref.item(STAFF_OF_THE_SHADE), w)


def test_the_installed_package_reads_its_own_copy(tmp_path):
    """The wheel force-includes the file at wowstats/data/, the first place
    the module looks (the item effects' lesson: a path the wheel doesn't
    put the file at reads nothing once installed)."""
    inc = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]["wheel"][
        "force-include"]
    assert inc["data/level-weights.json"] == "wowstats/data/level-weights.json"
    pkg = tmp_path / "wowstats"
    assert levelweights.files(pkg)[0] == pkg / "data" / "level-weights.json"
    assert levelweights.FILES[1] == ROOT / "data" / "level-weights.json"


def test_every_spec_says_whether_it_is_modelled(doc):
    """27 specs, each modelled or not modelled yet; only a modelled one
    reaches the scorer, the rest keep ForeverDB's Leveling table."""
    from wowstats import levelspecs

    specs = doc["specs"]
    assert set(specs) == set(levelspecs.DECLARED) and len(specs) == 27
    assert {s["status"] for s in specs.values()} == {levelspecs.MODELLED, levelspecs.NOT_YET}
    assert specs["PRIEST/holy"]["build"] == "PRIEST/shadow" and "brackets" not in specs["PRIEST/holy"]
    assert levelweights.for_level("MAGE", "frost", 45) is None


def test_the_simple_variant_stands_alone(doc):
    """Variant 2 reads the stored game tables, never variant 1's results,
    and still ranks Staff of Lore over Staff of the Shade in the 40s."""
    import ast

    from wowstats import levelsimple

    tree = ast.parse((ROOT / "wowstats" / "levelsimple.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not names & {"levelmodel", "levelweights", "wowstats.levelmodel"}
    ref = gear.reference()
    flat, _ = gear.weights_for(ref, "PRIEST", "shadow", "lvl")
    b = next(b for b in levelsimple.brackets(doc["inputs"][SPEC], "PRIEST", ex.RULES) if b["from"] == 41)
    w = {**flat, **b["weights"]}
    assert gear.score_with(ref.item(10826), w) > gear.score_with(ref.item(2549), w)


def test_the_easy_variant_is_the_simulators_60_weights_carried_down(doc):
    """Variant 3: the level-60 EP from WoWSims Forever, the mana stats from
    one line each; at a full share outside the five-second rule, spirit is
    the guides' 0.625 mp5 (priest: 1/8 mana a second a
    point against mp5's 1/5)."""
    from wowstats import leveleasy

    ref = gear.reference()
    pve = ref.spec_weights("PRIEST", "shadow")["pve"]
    b = leveleasy.brackets(doc["inputs"][SPEC], pve, ex.RULES, outside=1.0)[4]["weights"]
    assert abs(b["spi"] / b["mp5"] - 0.625) < 0.01 and b["sta"] == pve["sta"]


def test_the_simulators_60_weights_cover_its_22_specs():
    """data/level-weights-sim60.json: WoWSims Forever's own EP for each preset
    tools/item_effects sims (tools/level_weights/sim60.py), the reference at 1."""
    sim = json.loads((ROOT / "data" / "level-weights-sim60.json").read_text(encoding="utf-8"))["specs"]
    assert len(sim) == 22
    for spec, s in sim.items():
        ref = {"StatSpellDamage": "sp", "StatAttackPower": "ap", "StatRangedAttackPower": "rap"}[s["reference"]]
        assert abs(s["ep"][ref] - 1) < 1e-9, spec
