"""Levelling stat weights (wowstats.leveleasy, wowstats.levelweights,
tools/level_weights/export.py, data/level-weights-judgments.json): the
stored file follows from its stored inputs and judgments (--check), the
rules and the judgment rule, and the gear scorer's Leveling mode reading
the one wired spec. About a second: the check reruns the arithmetic."""

from __future__ import annotations

import importlib.util
import json
import tomllib
from pathlib import Path

import pytest

from wowstats import gear, leveleasy, levelspecs, levelweights

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("level_weights_export", ROOT / "tools" / "level_weights" / "export.py")
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)

SPEC = "PRIEST/shadow"
STAFF_OF_LORE, STAFF_OF_THE_SHADE = 10826, 2549


@pytest.fixture(scope="module")
def doc() -> dict:
    return json.loads(ex.OUT.read_text(encoding="utf-8"))


def _bracket(doc, spec, lo):
    return next(b for b in doc["specs"][spec]["brackets"] if b["from"] == lo)


def test_check_passes_on_the_stored_file():
    assert ex.check() == []


def test_check_catches_a_changed_weight(doc, tmp_path):
    bad = json.loads(json.dumps(doc))
    bad["specs"][SPEC]["brackets"][4]["weights"]["spi"] += 0.5
    p = tmp_path / "level-weights.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    assert any("brackets" in b for b in ex.check(p))


def test_every_bracket_is_normalised_to_its_reference_stat(doc):
    for spec, inp in doc["inputs"].items():
        ref = "sp" if inp["kind"] == "caster" or inp["ep"].get("sp") == 1 else (
            "rap" if inp["ep"].get("rap") == 1 else "ap")
        assert all(b["weights"][ref] == 1.0 for b in doc["specs"][spec]["brackets"]), spec


def test_spirit_tap_raises_spirit_from_the_clients_numbers(doc):
    """Spirit Tap's aura (client spell 15271): +100% spirit and half the
    regeneration while casting, 15 s after a kill."""
    inp, sh = doc["inputs"][SPEC], doc["shared"]
    assert inp["spirit_tap"]["spirit_pct"] == 100 and inp["spirit_tap"]["casting_pct"] == 50
    without = {**inp, "spirit_tap": None}
    assert (leveleasy.weights_at(inp, sh, ex.RULES, 45)["spi"]
            > leveleasy.weights_at(without, sh, ex.RULES, 45)["spi"] > 0)


def test_spirit_is_the_guides_mp5_conversion_outside_the_five_second_rule(doc):
    """At a full share outside the rule, without Spirit Tap, 1 spirit = 0.625
    mp5 (1/8 mana a second against mp5's 1/5)."""
    inp = {**doc["inputs"]["MAGE/frost"]}
    w = leveleasy.weights_at(inp, doc["shared"], ex.RULES, 45, outside=1.0)
    assert abs(w["spi"] / w["mp5"] - 0.625) < 1e-9


def test_a_pool_is_judged_not_counted_as_regeneration(doc):
    """Intellect's pool creates no mana (what is spent is drunk back): every
    mana user's intellect comes from the guide's ranking, never below its
    crit part; warlock stamina has no Life Tap floor."""
    for spec in ("PRIEST/shadow", "WARLOCK/affliction", "PALADIN/retribution", "HUNTER/beastmastery"):
        b = _bracket(doc, spec, 31)
        assert "int" in b["judged"], spec
    assert not _bracket(doc, "WARLOCK/affliction", 31)["judged"]["sta"].startswith("Life Tap")
    assert _bracket(doc, "PRIEST/shadow", 31)["judged"]["int"] == "between sp and spi"  # the majority's order


def test_a_per_cent_of_damage_counts_the_simulators_gear(doc):
    """1% crit or hit at L is a per cent of an ungeared character's damage,
    against the preset's geared damage at 60: well under the weapon ratio."""
    for spec in ("PRIEST/shadow", "WARRIOR/arms", "HUNTER/beastmastery"):
        s = doc["inputs"][spec]["damage_scale"]
        assert 0 < s["35"] < s["55"] < 0.7, spec


def test_wand_shares_are_thin_judgment_rows():
    j = leveleasy.load_judgments()
    roles = {r["role"]: r for r in j["rows"] if r["judgment"] == "wand_role"}
    assert set(roles) == {"main", "filler", "finisher"} and all(r["strength"] == "THIN" for r in roles.values())
    for r in j["rows"]:
        for s in r.get("share", []) if r["judgment"] == "wand" else []:
            assert s["role"] == "none" or s["share"] == roles[s["role"]]["share"], r["id"]


def test_capped_hit_comes_from_the_run_without_hit_gear(doc):
    for spec in ("HUNTER/beastmastery", "HUNTER/marksmanship", "HUNTER/survival"):
        inp = doc["inputs"][spec]
        assert inp["ep_nohit"] and inp["ep_nohit"]["hitRating"] > 10 * inp["ep"].get("hitRating", 0), spec
    assert doc["inputs"]["WARRIOR/arms"]["ep_nohit"] is None


def test_tanks_level_in_their_damage_build(doc):
    assert doc["specs"]["WARRIOR/protection"]["brackets"] == doc["specs"]["WARRIOR/arms"]["brackets"]
    assert doc["specs"]["PALADIN/protection"]["brackets"] == doc["specs"]["PALADIN/retribution"]["brackets"]
    assert doc["inputs"]["HUNTER/survival"]["sim"] == "HUNTER/survival_ranged"


def test_the_wand_follows_its_judged_share(doc):
    assert _bracket(doc, SPEC, 21)["weights"]["wand"] > _bracket(doc, SPEC, 51)["weights"]["wand"] > 0
    assert _bracket(doc, "MAGE/frost", 31)["weights"]["wand"] < 0.3
    assert all(b["weights"]["wand"] == 0 for b in doc["specs"]["WARRIOR/arms"]["brackets"])


def test_hunter_melee_counts_only_before_the_pet(doc):
    early, late = _bracket(doc, "HUNTER/beastmastery", 1), _bracket(doc, "HUNTER/beastmastery", 31)
    assert early["weights"]["str"] == early["weights"]["rap"] == 1.0
    # After the pet, strength is ranked last of the stamina row: never above stamina.
    assert late["weights"]["str"] <= late["weights"]["sta"]


def test_the_ranking_rule():
    """Tied: the tie's value; between: geometric mean per budget point, never
    above the one above; last: half of the one above."""
    inp = {"ep": {}}
    w = {"str": 2.0, "agi": 0.5, "spi": 1.0}
    assert leveleasy.judge(w, [["str"], ["sta"], ["agi"]], "sta", inp, {})[0] == pytest.approx(1.0)
    assert leveleasy.judge(w, [["str"], ["sta", "spi"]], "sta", inp, {})[0] == pytest.approx(1.0)
    assert leveleasy.judge(w, [["str"], ["spi"], ["sta"]], "sta", inp, {})[0] == pytest.approx(0.5)
    assert leveleasy.judge(w, [["sta"], ["spi"]], "sta", inp, {})[0] == pytest.approx(1.0)  # first: the one below
    assert leveleasy.judge({"str": 1.0, "agi": 3.0}, [["str"], ["sta"], ["agi"]], "sta", inp, {})[0] == 1.0


def test_every_judgment_row_is_declared_and_sourced():
    j = leveleasy.load_judgments()
    for r in j["rows"]:
        assert r["strength"] in ("STRONG", "SPLIT", "THIN") and r["sentence"], r["id"]
        assert r["sources"] or (r["strength"] == "THIN" and r.get("basis")), r["id"]
        assert all(s["url"].startswith("https://") and s["version"] for s in r["sources"]), r["id"]
        assert ("chosen" in r) == (r["strength"] == "SPLIT"), r["id"]
        n = len(r["sources"])
        assert r["strength"] != "STRONG" or n >= 3, r["id"]
        assert all("Hardcore" not in s["version"] for s in r["sources"]), r["id"]


@pytest.mark.parametrize("mode", gear.MODES)
def test_every_mode_reads_the_model_for_a_covered_level(mode):
    ref = gear.reference()
    flat, _ = gear.weights_for(ref, "PRIEST", "shadow", "lvl", None)
    w, info = gear.weights_for(ref, "PRIEST", "shadow", mode, 45)
    model = levelweights.for_level("PRIEST", "shadow", 45)
    assert info["model"]["levels"] == [41, 50]
    assert all(w[k] == v for k, v in model["weights"].items())
    assert w["haste"] == flat["haste"]  # Shadow uses the same primary-stat scale in both tables.
    assert gear.score_source(info)["text"].startswith("Weights for levels 41-50: computed from the game simulator")
    assert "levelling weights" in gear.score_source(info)["name"]
    assert "ForeverDB.net" in gear.score_source(info)["name"]
    assert gear.score_source(info)["url"] == gear.CREDIT["url"]


@pytest.mark.parametrize("cls,key,mode,level", [("PRIEST", "shadow", "lvl", 60), ("PRIEST", "shadow", "pve", 60),
                                                ("PRIEST", "holy", "lvl", 45), ("PRIEST", "shadow", "lvl", None)])
def test_everything_else_keeps_foreverdb(cls, key, mode, level):
    ref = gear.reference()
    w, info = gear.weights_for(ref, cls, key, mode, level)
    assert (w, info) == gear.weights_for(ref, cls, key, info["mode"], None)
    assert "model" not in info and gear.score_source(info) == gear.CREDIT


def test_saved_endgame_modes_use_levelling_weights_for_every_spec_before_the_cap(doc):
    ref = gear.reference()
    for pair in doc["specs"]:
        cls, key = pair.split("/")
        for level in (1, 15, 25, 35, 45, 59):
            expected, info = gear.weights_for(ref, cls, key, "lvl", level)
            for mode in ("pvp", "pve"):
                weights, actual = gear.weights_for(ref, cls, key, mode, level)
                assert weights == expected and gear.score_source(actual) == gear.score_source(info), (pair, mode, level)


def test_at_sixty_the_default_is_pve_and_pvp_is_a_separate_choice():
    ref = gear.reference()
    pve = gear.weights_for(ref, "PRIEST", "shadow", "pve", 60)
    pvp = gear.weights_for(ref, "PRIEST", "shadow", "pvp", 60)
    assert gear.weights_for(ref, "PRIEST", "shadow", "lvl", 60) == pve
    assert pve[0] != pvp[0]
    assert gear.modes_out("pvp", 59) == {"key": "lvl", "label": "Leveling",
                                         "choices": [{"key": "lvl", "label": "Leveling"}]}
    assert [v["key"] for v in gear.modes_out("lvl", 60)["choices"]] == ["pve", "pvp"]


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


def test_every_spec_says_whether_it_reaches_the_scorer(doc):
    """27 specs: the 22 the simulator covers score gear below 60, the 5
    healers keep ForeverDB's table."""
    specs = doc["specs"]
    assert set(specs) == set(levelspecs.DECLARED) and len(specs) == 27
    st = [s["status"] for s in specs.values()]
    assert st.count(levelspecs.MODELLED) == 22 and st.count(levelspecs.NOT_YET) == 5
    assert specs["PRIEST/holy"]["build"] == "PRIEST/shadow" and "brackets" not in specs["PRIEST/holy"]
    assert levelweights.for_level("PRIEST", "holy", 45) is None and levelweights.for_level("MAGE", "frost", 45)


def test_the_simulators_60_weights_cover_its_specs():
    """data/level-weights-sim60.json: WoWSims Forever's own EP for each preset
    tools/item_effects sims and the ranged Survival build (tools/level_weights/sim60.py), the reference at 1."""
    sim = json.loads((ROOT / "data" / "level-weights-sim60.json").read_text(encoding="utf-8"))["specs"]
    assert len(sim) == 23 and "HUNTER/survival_ranged" in sim
    for spec, s in sim.items():
        ref = {"StatSpellDamage": "sp", "StatAttackPower": "ap", "StatRangedAttackPower": "rap"}[s["reference"]]
        assert abs(s["ep"][ref] - 1) < 1e-9, spec


def test_regeneration_is_priced_by_the_drinking_time_it_saves(doc):
    """A mana a second saves 1/D seconds of rest; a spell damage point saves
    coefficient/damage of the cycle: their ratio is damage / (coef x D)."""
    inp, sh = doc["inputs"]["PRIEST/shadow"], doc["shared"]
    r = leveleasy._rank(inp["spender"], 35)
    assert sh["drink_mana_s"]["35"] == 66.4  # Moonberry Juice, from the client's items
    v = leveleasy.mana_value(inp, sh, ex.RULES, 35)
    # Forever's 1 December 2026 patch: drinks give 25% more (the ruleset).
    assert sh["ruleset"]["drink_mana"]["value"] == 1.25
    assert v == pytest.approx(leveleasy._damage(r, 35) / (r["coef"] * 66.4 * 1.25))


def test_split_rows_show_the_other_rule_in_numbers(doc):
    j = leveleasy.load_judgments()
    for r in j["rows"]:
        if r["strength"] == "SPLIT":
            assert "dissent" in r and r["chosen"], r["id"]
            if "other_side" in r:
                assert r["id"] in doc["specs"][r["spec"]]["split_other_side"], r["id"]


def _with_health_per_stamina(doc, spec, value):
    sh = json.loads(json.dumps(doc["shared"]))
    sh["ruleset"]["health_per_stamina"]["value"] = value
    return ex.compute(doc["inputs"][spec], sh, leveleasy.load_judgments())["brackets"]


@pytest.mark.parametrize("spec", ["PRIEST/shadow", "WARLOCK/affliction", "WARRIOR/arms", "HUNTER/beastmastery"])
def test_the_tables_follow_the_rulesets_health_per_stamina(doc, spec):
    """The guides ranked stamina when a point gave 10 health; at 15 (Forever,
    1 December 2026) the judged stamina is worth half as much again (held at
    the stat the guide puts above it), and nothing else moves but a hunter's
    melee strength, which the guides rank right under stamina."""
    at10, at15 = (_with_health_per_stamina(doc, spec, v) for v in (10, 15))
    follow = {"sta", "str", "ap"} if spec.startswith("HUNTER") else {"sta"}
    for a, b in zip(at10, at15, strict=True):
        assert a["weights"]["sta"] <= b["weights"]["sta"] <= a["weights"]["sta"] * 1.5 + 1e-4
        assert {k: v for k, v in a["weights"].items() if k not in follow} == \
               {k: v for k, v in b["weights"].items() if k not in follow}
    moved = any(b["weights"]["sta"] > a["weights"]["sta"] for a, b in zip(at10, at15, strict=True))
    # Beast mastery ranks stamina just under spirit and intellect, which share its value: held there.
    assert moved != (spec == "HUNTER/beastmastery")
    assert at15 == doc["specs"][spec]["brackets"]


def test_a_source_written_after_the_change_is_not_scaled():
    rs = leveleasy.load_judgments()["ruleset"]
    old = {"version": "Forever", "date": "2026-11-20"}
    new = {"version": "Forever", "date": "2026-12-05"}
    classic = {"version": "Classic Era", "date": "2026-12-05"}
    assert leveleasy.stamina_scale({"sources": [new]}, rs) == 1
    assert leveleasy.stamina_scale({"sources": [old]}, rs) == 1.5 == leveleasy.stamina_scale({"sources": [classic]}, rs)


def test_check_says_when_the_knowledge_base_disagrees(doc, tmp_path):
    rs = leveleasy.load_judgments()["ruleset"]
    kb = tmp_path / "rules.json"
    kb.write_text(json.dumps({"rules": {"stats.health_per_stamina": {
        "value": {"health_per_point": 20}, "source_url": "https://example.org/patch"}}}), encoding="utf-8")
    bad = ex.ruleset_check(doc["shared"]["ruleset"], rs, kb)
    assert bad == ["The knowledge base's stats.health_per_stamina says health_per_point is 20; the weights' "
                   "ruleset (health_per_stamina) has 15: update the ruleset from https://example.org/patch and "
                   "build the tables again."]
    kb.write_text(json.dumps({"rules": {"stats.health_per_stamina": {"value": {"health_per_point": 15}}}}),
                  encoding="utf-8")
    assert ex.ruleset_check(doc["shared"]["ruleset"], rs, kb) == []
    assert "changed since the tables were built" in ex.ruleset_check({}, rs, kb)[0]


def test_the_history_replay_ranks_a_pair_as_the_page_does():
    """The worn-gear replay (wowstats.history.Scorer) reads the page's weights
    at each level: Staff of Lore over Staff of the Shade at 45 in both, and
    the same scores."""
    from wowstats import history

    ref = gear.reference()
    sc = history.Scorer(ref, "PRIEST", "shadow")
    w, _ = gear.weights_for(ref, "PRIEST", "shadow", gear.DEFAULT_MODE, 45)
    for item in (STAFF_OF_LORE, STAFF_OF_THE_SHADE):
        assert sc.score(item, 45, gear.MAIN) == gear.score_with(ref.item(item), w, False)
    assert sc.score(STAFF_OF_LORE, 45, gear.MAIN) > sc.score(STAFF_OF_THE_SHADE, 45, gear.MAIN)
    assert sc.weights(45) != sc.weights(60)


@pytest.mark.parametrize("cls,key", [("WARRIOR", "arms"), ("HUNTER", "beastmastery")])
def test_stats_the_model_does_not_price_come_on_its_scale(cls, key):
    """Haste and expertise keep ForeverDB's share of its main stat, on the
    model's scale (gear.on_model_scale)."""
    ref = gear.reference()
    fdb = ref.spec_weights(cls, key)["lvl"]
    w, _ = gear.weights_for(ref, cls, key, "lvl", 35)
    main = "str" if cls == "WARRIOR" else "agi"
    assert fdb[main] == 1
    assert w["haste"] == pytest.approx(fdb["haste"] * w[main], abs=1e-3)
