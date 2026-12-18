"""Levelling stat weights (wow_forever_coach.leveleasy, wow_forever_coach.levelweights,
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

from tests import kbtest
from wow_forever_coach import leveleasy, levelspecs, levelweights
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights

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
        ref = "heal" if inp["kind"] == "healer" else "sp" if inp["kind"] == "caster" or inp["ep"].get("sp") == 1 else (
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


def _rebuilt(doc, spec, **ruleset):
    """The spec's brackets again with ruleset values changed (dotted keys: "enemy_damage.open_world")."""
    sh = json.loads(json.dumps(doc["shared"]))
    for k, v in ruleset.items():
        grp, key = k.split(".")
        sh["ruleset"][grp][key] = v
    return ex.compute(doc["inputs"][spec], sh, leveleasy.load_judgments())["brackets"]


@pytest.mark.parametrize("spec", ["WARRIOR/arms", "ROGUE/combat", "DRUID/feral"])
def test_no_mana_no_intellect(doc, spec):
    """A spec that spends no mana (warrior, rogue, a druid in form) has no pool to drink back: intellect 0."""
    assert all(b["weights"]["int"] == 0 for b in doc["specs"][spec]["brackets"])


def test_intellect_falls_as_regeneration_between_pulls_covers_the_pool(doc):
    """A pool only saves sits: the more of a kill's mana the regeneration between pulls gives back, the less
    a point of intellect is worth, and once it gives it all back only the add's part is left: the add's kill
    comes inside the fight, with no pull between to regenerate, so its mana still has to be in the bar."""
    inp, rules = doc["inputs"][SPEC], ex.RULES
    vals, adds = [], []
    for spi in (50, 150, 400, 5000):
        sh = json.loads(json.dumps(doc["shared"]))
        sh["base_attack"]["PRIEST"]["55"]["spi"] = spi
        vals.append(leveleasy.pool_weights(inp, sh, rules, 55)["int_pool"])
        c = leveleasy.rest_cycle(inp, sh, rules, 55)
        # The add's death term, weighed by the add's share of the health bar (a caster dies when both run out).
        death = rules["death"]["add_rate"] * rules["death"]["cost_s"] * min(1.0, c["add_lost"] / c["health"])
        adds.append(leveleasy.pool_value(c["add_mana"], c["mana"], 15, c["cycle_s"], death, inp["damage_ref"]["55"]))
    assert vals[0] > vals[1] > vals[2] > vals[3] > 0 and vals[3] == pytest.approx(adds[3])


def test_a_caster_dies_to_an_add_it_cannot_pay_for(doc):
    """A caster's intellect also prices the add its bar can't pay for (it has only its wand left); a physical
    spec out of mana still swings, so its intellect has no such part."""
    rules = ex.RULES
    for spec, has in (("MAGE/frost", True), ("PRIEST/shadow", True), ("PALADIN/retribution", False)):
        c = leveleasy.rest_cycle(doc["inputs"][spec], doc["shared"], rules, 45)
        assert (c["add_mana"] > 0) == has, spec


def _before_patch(doc, *names):
    """The stored shared inputs as a build before the named rules would give them: the client values the rules
    multiply divided back by the measured factor, and the rules no longer in the build (so applied once)."""
    sh = json.loads(json.dumps(doc["shared"]))
    for name in names:
        held = sh["rules_in_build"].pop(name)
        if name == "drink_mana":
            sh["drink_mana_s"] = {L: v / held["factor"] for L, v in sh["drink_mana_s"].items()}
        if name == "enemy_damage":
            for c in sh["creature"].values():
                c["dps"] /= held["factor"]
    return sh


@pytest.mark.parametrize("spec", ["PRIEST/shadow", "WARRIOR/arms", "SHAMAN/enhancement"])
def test_stamina_rises_with_the_creatures_damage(doc, spec):
    """Forever's 1 December 2026 open-world damage (+20%) raises stamina in every bracket; only the two pools
    move (a longer sit to eat back the health makes the cycle, and so a drink saved, a little longer)."""
    sh = _before_patch(doc, "enemy_damage")
    sh["ruleset"]["enemy_damage"]["open_world"] = 1.0
    before = ex.compute(doc["inputs"][spec], sh, leveleasy.load_judgments())["brackets"]
    now = doc["specs"][spec]["brackets"]
    for a, b in zip(before, now, strict=True):
        assert b["weights"]["sta"] > a["weights"]["sta"]
        assert {k: v for k, v in a["weights"].items() if k not in ("sta", "int")} == \
               {k: v for k, v in b["weights"].items() if k not in ("sta", "int")}


def test_melee_takes_more_than_ranged(doc):
    """A melee spec is hit the whole fight, a ranged one after the creature's run in, a pet's master only by
    the adds once the pet tanks: at equal level the melee stamina is at least the ranged one's, and the same
    spec in melee at least itself at range. (Before the pet, a hunter's smaller pool makes its point worth
    more than a warrior's: a point is a bigger share of it.)"""
    pet = doc["inputs"]["HUNTER/beastmastery"]["pet_from"]
    arms, bm, enh = ([b for b in doc["specs"][s]["brackets"] if b["from"] >= pet]
                     for s in ("WARRIOR/arms", "HUNTER/beastmastery", "SHAMAN/enhancement"))
    for a, h, e in zip(arms, bm, enh, strict=True):
        assert a["weights"]["sta"] >= h["weights"]["sta"] and e["weights"]["sta"] >= h["weights"]["sta"]
    inp = {**doc["inputs"][SPEC], "reach": "melee"}
    melee = ex.compute(inp, doc["shared"], leveleasy.load_judgments())["brackets"]
    for m, r in zip(melee, doc["specs"][SPEC]["brackets"], strict=True):
        assert m["weights"]["sta"] > r["weights"]["sta"]
    # The pet holds the kill's creature, not the add: the master takes less a kill than without it, but
    # still pays for adds, so its stamina is never 0.
    inp, sh = doc["inputs"]["HUNTER/beastmastery"], doc["shared"]
    for L in range(pet, 60):
        with_pet = leveleasy.rest_cycle(inp, sh, ex.RULES, L)["health_lost"]
        assert 0 < with_pet < leveleasy.rest_cycle({**inp, "pet_from": None}, sh, ex.RULES, L)["health_lost"]
    assert all(b["weights"]["sta"] > 0 for b in doc["specs"]["HUNTER/beastmastery"]["brackets"])


@pytest.mark.parametrize("cls", ["WARRIOR", "PALADIN", "HUNTER", "SHAMAN"])
def test_the_kit_changes_armour_type_at_forty(doc, cls):
    """Plate from 40 for warriors and paladins, mail from 40 for hunters and shamans: the kit's armour jumps
    there, and the creature then takes less of the character's health."""
    spec = next(s for s, i in doc["inputs"].items() if i.get("class") == cls and i.get("kit"))
    kit = doc["inputs"][spec]["kit"]
    assert kit["40"]["armor"] > 1.3 * kit["39"]["armor"]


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


def _hit(inp, sh, L, **over):
    return leveleasy.weights_at({**inp, **over}, sh, ex.RULES, L)["hit"]


def test_hit_against_a_same_level_creature_is_worth_less_than_against_the_simulators_boss(doc):
    """The simulator's boss is three levels up, where every point of hit lands; a same-level creature leaves
    room for 3% of spell hit (5% melee), so no level's hit is above the boss's value at that level's damage."""
    sh = doc["shared"]
    for spec, inp in doc["inputs"].items():
        if inp["kind"] == "healer":
            continue
        for L in (15, 35, 55):
            boss = (inp.get("ep_nohit") or inp["ep"]).get("hitRating", 0) * 10 * leveleasy.damage_scale(inp, L)
            assert 0 <= _hit(inp, sh, L) <= boss + 1e-12, (spec, L)
    shadow = doc["inputs"][SPEC]
    boss55 = shadow["ep"]["hitRating"] * 10 * leveleasy.damage_scale(shadow, 55)
    assert _hit(shadow, sh, 55) < boss55


def test_talent_hit_fills_the_room_before_gear_hit(doc):
    """More hit from talents never raises gear hit's value; talent hit at or past the room zeroes it, and
    a spell's room (miss over its floor) is smaller than melee's."""
    sh, inp = doc["shared"], doc["inputs"][SPEC]
    room = ex.RULES["miss_same_level_pct"] - ex.RULES["miss_floor_pct"]
    assert room < ex.RULES["melee_miss_same_level_pct"] - ex.RULES["melee_miss_floor_pct"]
    vals = [_hit(inp, sh, 55, talent_hit={"kind": "spell", "by_level": {"55": t}}) for t in (0, 1, room - 0.5, room, 5)]
    assert vals == sorted(vals, reverse=True) and vals[0] > 0 and vals[-2] == vals[-1] == 0


def test_the_levelling_builds_talent_hit_grows_with_level(doc):
    """Where a class's levelling path takes a hit talent, its hit by level never falls, and the spec's hit
    weight is lower once the talent is in than before it."""
    found = 0
    for spec, inp in doc["inputs"].items():
        th = inp.get("talent_hit")
        if not th:
            continue
        found += 1
        by = [th["by_level"][str(L)] for L in range(1, 61)]
        assert by == sorted(by) and by[-1] > 0, spec
        first = next(L for L in range(1, 61) if by[L - 1] > 0)
        assert _hit(inp, doc["shared"], first) <= _hit({**inp, "talent_hit": None}, doc["shared"], first), spec
    assert found and doc["inputs"][SPEC].get("talent_hit"), "shadow's path takes Shadow Focus"
    late = _bracket(doc, SPEC, 51)["weights"]
    assert late["hitRating"] * 10 < late["critRating"] * 14  # capped hit below crit, per 1%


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
    # After the pet, strength is ranked last of the stamina row: never above spirit.
    assert late["weights"]["str"] <= late["weights"]["spi"]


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


@pytest.mark.parametrize("mode", geartables.MODES)
def test_every_mode_reads_the_model_for_a_covered_level(mode):
    ref = gearrefdata.reference()
    w, info = gearweights.weights_for(ref, "PRIEST", "shadow", mode, 45)
    model = levelweights.for_level("PRIEST", "shadow", 45)
    assert info["model"]["levels"] == [41, 50]
    assert all(w[k] == v for k, v in model["weights"].items())
    assert gearweights.score_source(info)["url"] == geartables.CREDIT["url"]


def test_all_profiles_score_independently_of_foreverdb(doc):
    from dataclasses import replace

    from wow_forever_coach import gearexport
    ref = replace(gearrefdata.reference(), weights={})
    for name in doc["specs"]:
        cls, spec = name.split("/")
        for level in (1, 10, 11, 40, 59, 60):
            for mode in geartables.MODES:
                w, info = gearweights.weights_for(ref, cls, spec, mode, level)
                assert info["mode"] == gearweights.mode_at_level(mode, level)
                assert info["model"]["levels"][0] <= level <= info["model"]["levels"][1]
                assert {k: v for k, v in w.items() if not k.startswith("_")} == (
                    gearexport.bracket_weights(cls, spec, mode, level))
        assert gearweights.weights_for(ref, cls, spec, "pve", 60)[0] != gearweights.weights_for(ref, cls, spec, "pvp", 60)[0]


def test_saved_endgame_modes_use_levelling_weights_for_every_spec_before_the_cap(doc):
    ref = gearrefdata.reference()
    for pair in doc["specs"]:
        cls, key = pair.split("/")
        for level in (1, 15, 25, 35, 45, 59):
            expected, info = gearweights.weights_for(ref, cls, key, "lvl", level)
            for mode in ("pvp", "pve"):
                weights, actual = gearweights.weights_for(ref, cls, key, mode, level)
                assert weights == expected and gearweights.score_source(actual) == gearweights.score_source(info), (pair, mode, level)


def test_at_sixty_the_default_is_pve_and_pvp_is_a_separate_choice():
    ref = gearrefdata.reference()
    pve = gearweights.weights_for(ref, "PRIEST", "shadow", "pve", 60)
    pvp = gearweights.weights_for(ref, "PRIEST", "shadow", "pvp", 60)
    assert gearweights.weights_for(ref, "PRIEST", "shadow", "lvl", 60) == pve
    assert pve[0] != pvp[0]
    assert gearweights.modes_out("pvp", 59) == {"key": "lvl", "label": "Leveling",
                                                "choices": [{"key": "lvl", "label": "Leveling"}]}
    assert [v["key"] for v in gearweights.modes_out("lvl", 60)["choices"]] == ["pve", "pvp"]


def test_the_installed_package_reads_its_own_copy(tmp_path):
    """The wheel force-includes the file at wow_forever_coach/data/, the first place
    the module looks (the item effects' lesson: a path the wheel doesn't
    put the file at reads nothing once installed)."""
    inc = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]["wheel"][
        "force-include"]
    assert inc["data/level-weights.json"] == "wow_forever_coach/data/level-weights.json"
    pkg = tmp_path / "wow_forever_coach"
    assert levelweights.files(pkg)[0] == pkg / "data" / "level-weights.json"
    assert levelweights.FILES[1] == ROOT / "data" / "level-weights.json"


def test_every_spec_says_whether_it_reaches_the_scorer(doc):
    specs = doc["specs"]
    assert set(specs) == set(levelspecs.DECLARED) and len(specs) == 27
    assert all(s["status"] == levelspecs.MODELLED and len(s["brackets"]) == 6 for s in specs.values())
    for name in ex.HEALERS:
        assert specs[name]["build"] == name and all(b["weights"]["heal"] == 1 for b in specs[name]["brackets"])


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
    d = leveleasy.drink_rate(sh, 35)
    v = leveleasy.mana_value(inp, sh, ex.RULES, 35)
    assert v == pytest.approx(leveleasy._damage(r, 35) / (r["coef"] * d))


def test_split_rows_show_the_other_rule_in_numbers(doc):
    j = leveleasy.load_judgments()
    for r in j["rows"]:
        if r["strength"] == "SPLIT":
            assert "dissent" in r and r["chosen"], r["id"]
            if "other_side" in r:
                assert r["id"] in doc["specs"][r["spec"]]["split_other_side"], r["id"]


@pytest.mark.parametrize("spec", ["PRIEST/shadow", "WARRIOR/arms", "HUNTER/beastmastery"])
def test_the_tables_read_the_rulesets_health_per_stamina(doc, spec):
    """Stamina's health is the ruleset's (15 a point since Forever's 1 December 2026 patch): building with
    Classic's 10 moves the two pools and nothing else (a caster's intellect reads the health bar: it dies
    when both run out), and the stored tables are the build at 15."""
    at10, at15 = (_rebuilt(doc, spec, **{"health_per_stamina.value": v}) for v in (10, 15))
    for a, b in zip(at10, at15, strict=True):
        assert {k: v for k, v in a["weights"].items() if k not in ("sta", "int")} == \
               {k: v for k, v in b["weights"].items() if k not in ("sta", "int")}
    assert (at10 != at15) == (spec != "HUNTER/beastmastery" or at10[0] != at15[0])
    assert at15 == doc["specs"][spec]["brackets"]


def test_check_says_when_the_knowledge_base_disagrees(doc, tmp_path):
    rs = leveleasy.load_judgments()["ruleset"]
    rule = {"value": {"health_per_point": 20}, "source_url": "https://example.org/patch"}
    with kbtest.use(tmp_path, {"rules.json": {"rules": {"stats.health_per_stamina": rule}}}):
        bad = ex.ruleset_check(doc["shared"]["ruleset"], rs)
    assert bad == ["The knowledge base's stats.health_per_stamina says health_per_point is 20; the weights' "
                   "ruleset (health_per_stamina) has 15: update the ruleset from https://example.org/patch and "
                   "build the tables again."]
    with kbtest.use(tmp_path, {"rules.json": {"rules": {"stats.health_per_stamina": {
            "value": {"health_per_point": 15}}}}}):
        assert ex.ruleset_check(doc["shared"]["ruleset"], rs) == []
        assert "changed since the tables were built" in ex.ruleset_check({}, rs)[0]


def test_the_history_replay_ranks_a_pair_as_the_page_does():
    """The worn-gear replay (wow_forever_coach.history.Scorer) reads the page's weights
    at each level: the same scores for Staff of Lore and Staff of the Shade
    at 45, so the same order."""
    from wow_forever_coach import history

    ref = gearrefdata.reference()
    sc = history.Scorer(ref, "PRIEST", "shadow")
    w, _ = gearweights.weights_for(ref, "PRIEST", "shadow", geartables.DEFAULT_MODE, 45)
    for item in (STAFF_OF_LORE, STAFF_OF_THE_SHADE):
        assert sc.score(item, 45, geartables.MAIN) == gearweights.score_with(ref.item(item), w, False)
    assert sc.weights(45) != sc.weights(60)


@pytest.mark.parametrize("cls,key", [("WARRIOR", "arms"), ("HUNTER", "beastmastery")])
def test_only_measured_or_judged_stats_are_priced(cls, key):
    w, _ = gearweights.weights_for(gearrefdata.reference(), cls, key, "lvl", 35)
    assert "expertise" not in w
    assert w["haste"] == levelweights.for_level(cls, key, 35)["weights"]["haste"]

def test_the_active_reference_and_status_identify_the_model():
    from wow_forever_coach import dataversions

    assert "specs" not in gearrefdata.reference().weights
    status = dataversions.build(ROOT / "data")
    model = status["gear_weights"].copy()
    assert len(model.pop("revision")) == 16
    assert model == {"schema": 1, "specs": 27, "client_build": ex.CLIENT_BUILD}


# A rule in force multiplies a client value only when the tables predate it (export.rules_in_build).
OLD, NEW = "1.60.1.71139", "1.60.1.71427"


def _client(factor: dict) -> dict:
    """Client inputs whose probed rows are the ruleset's baseline values times `factor` per rule."""
    rs = leveleasy.load_judgments()["ruleset"]
    drinks = rs["drink_mana"]["in_client"]["baseline"]["values"]
    dps = rs["enemy_damage"]["in_client"]["baseline"]["values"]
    return {"drinks": [{"item": int(k), "mana_s": v * factor.get("drink_mana", 1.0)} for k, v in drinks.items()],
            "creature": {k: {"dps": v * factor.get("enemy_damage", 1.0)} for k, v in dps.items()}}


def _shared(doc, held: dict) -> dict:
    sh = json.loads(json.dumps(doc["shared"]))
    sh["rules_in_build"] = held
    return sh


def test_a_rule_the_build_already_holds_is_applied_zero_times(doc):
    rs = leveleasy.load_judgments()["ruleset"]
    factors = {n: rs[n][rs[n]["in_client"]["key"]] for n in ("drink_mana", "enemy_damage")}
    held = ex.rules_in_build(rs, NEW, _client(factors))
    assert set(held) == set(factors) and all(held[n]["measured"] == pytest.approx(f) for n, f in factors.items())
    sh = _shared(doc, held)
    assert leveleasy.drink_rate(sh, 35) == sh["drink_mana_s"]["35"]
    assert leveleasy.rule(sh, "enemy_damage", "open_world") == 1.0


def test_a_rule_newer_than_the_build_is_applied_once(doc):
    rs = leveleasy.load_judgments()["ruleset"]
    held = ex.rules_in_build(rs, OLD, _client({}))
    assert held == {}
    sh = _shared(doc, held)
    assert leveleasy.drink_rate(sh, 35) == sh["drink_mana_s"]["35"] * rs["drink_mana"]["value"]
    assert leveleasy.rule(sh, "enemy_damage", "open_world") == rs["enemy_damage"]["open_world"]


@pytest.mark.parametrize("build,factor", [(OLD, 1.25), (NEW, 1.0)])
def test_tables_that_disagree_with_the_dates_stop_the_export(build, factor):
    """An old build whose drinks already moved (a hotfix the ruleset doesn't date: counted twice), or a new
    build whose drinks didn't (a date that is wrong: counted not at all)."""
    rs = leveleasy.load_judgments()["ruleset"]
    other = rs["enemy_damage"]["open_world"] if build == NEW else 1.0
    with pytest.raises(SystemExit, match="drink_mana"):
        ex.rules_in_build(rs, build, _client({"drink_mana": factor, "enemy_damage": other}))


def test_the_patch_counts_once_whichever_build_the_tables_come_from(doc):
    """The stored tables (the patch in the client values) and the same tables before the patch with the rules
    applied give the same weights."""
    sh = _before_patch(doc, *doc["shared"]["rules_in_build"])
    for spec in ("PRIEST/shadow", "MAGE/frost", "WARRIOR/arms"):
        again = ex.compute(doc["inputs"][spec], sh, leveleasy.load_judgments())["brackets"]
        for a, b in zip(again, doc["specs"][spec]["brackets"], strict=True):
            assert a["weights"] == pytest.approx(b["weights"], abs=1e-4), spec


def test_check_redoes_the_dating(doc, tmp_path):
    bad = json.loads(json.dumps(doc))
    bad["shared"]["rules_in_build"].pop("drink_mana")
    path = tmp_path / "w.json"
    path.write_text(json.dumps(bad))
    assert any("the dates say" in b for b in ex.check(path))
