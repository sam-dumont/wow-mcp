"""Talent builds from the game's own rules (wow_forever_coach.talentgen): the legal
space (points by level, row gates, arrows, max ranks) read from the client's
tables, and the effects table of what each rank does."""

import json
from pathlib import Path

import pytest

from wow_forever_coach import classguide as cg
from wow_forever_coach import talent_hotfixes, talentgen, talents

TABLES = json.loads((Path(__file__).parent / "data" / "wowf-talents-1.60.1.70959.json").read_text())

# A level 41 Shadow priest's 1/0/31 (Discipline 1, Shadow 31): the first 31
# Shadow points of the class path and one Wand Specialization, the split a
# player at that level really had (32 points at 41).
GRIMBLE = {"Spirit Tap": 5, "Improved Shadow Word: Pain": 2, "Shadow Reach": 2, "Shadow Focus": 2, "Mind Flay": 1,
           "Improved Mind Flay": 2, "Improved Mind Blast": 4, "Vampiric Embrace": 1, "Dark Inspiration": 2,
           "Shadow Weaving": 2, "Devouring Contagion": 2, "Early Demise": 2, "Darkness": 4,
           "Wand Specialization": 1}


def test_points_come_from_the_clients_level_table():
    # One a level from 10 to 60 (TraitCurrencySource, SourcedMax 51).
    assert [talentgen.points_at(n) for n in (9, 10, 41, 60, 70)] == [0, 1, 32, 51, 51]
    assert talentgen.points_at(41, extra_points=5) == 37


def test_grimbles_one_zero_thirty_one_is_valid_at_41_with_no_points_left():
    s = talentgen.legal_space("PRIEST", 41, GRIMBLE)
    assert s["valid"] and s["problems"] == []
    assert s["by_tree"] == {"Discipline": 1, "Holy": 0, "Shadow": 31}
    assert s["points"] == {"earned": 32, "spent": 32, "available": 0}
    # Nothing is takeable with no points left; every talent says so.
    assert not any(t["can_take"] for t in s["talents"].values())
    assert all(any(w["code"] in ("no_points", "max_rank") for w in t["why_not"]) for t in s["talents"].values())
    # A level earlier it is one point over.
    over = talentgen.legal_space("PRIEST", 40, GRIMBLE)
    assert not over["valid"] and "32 points spent, level 40 has earned 31" in over["problems"]


def test_vampiric_embrace_opens_after_fifteen_points_in_shadow():
    # The KB calls it a "16-point talent": row 4, so its point is the 16th (15 spent before it).
    ve = cg.reference()["classes"]["PRIEST"]["talents"]["Vampiric Embrace"]
    assert (ve["row"], ve["gate"]) == (3, 15)
    fresh = talentgen.legal_space("PRIEST", 60, {})["talents"]["Vampiric Embrace"]
    assert not fresh["can_take"]
    assert fresh["why_not"] == [{"code": "row_gate", "need": 15, "have": 0, "tree": "Shadow",
                                 "text": "needs 15 points in Shadow, has 0"}]
    s14 = talentgen.legal_space("PRIEST", 60, {"Spirit Tap": 5, "Improved Shadow Word: Pain": 2, "Shadow Reach": 2,
                                               "Mind Flay": 1, "Improved Mind Flay": 2, "Blackout": 2})
    assert s14["talents"]["Vampiric Embrace"]["why_not"][0]["have"] == 14
    s15 = talentgen.legal_space("PRIEST", 60, {**GRIMBLE_FIRST_15})
    assert s15["by_tree"]["Shadow"] == 15 and s15["talents"]["Vampiric Embrace"]["can_take"]


GRIMBLE_FIRST_15 = {"Spirit Tap": 5, "Improved Shadow Word: Pain": 2, "Shadow Reach": 2, "Mind Flay": 1,
                    "Improved Mind Flay": 2, "Shadow Focus": 2, "Blackout": 1}


def test_an_arrow_needs_its_source_maxed():
    ref = cg.reference()["classes"]["PRIEST"]["talents"]
    child = next(n for n, t in ref.items() if t["needs"])
    src = ref[child]["needs"]
    s = talentgen.legal_space("PRIEST", 60, {src: ref[src]["max"] - 1})["talents"][child]
    assert any(w["code"] == "prerequisite" and w["talent"] == src for w in s["why_not"])
    # A rank the arrow's source never reaches cannot be bought in any order.
    bad = talentgen.legal_space("PRIEST", 60, {child: 1, src: 1} if ref[src]["max"] > 1 else {child: 1})
    assert not bad["valid"]


def test_a_rank_past_the_max_or_an_unknown_talent_is_a_problem():
    s = talentgen.legal_space("PRIEST", 60, {"Spirit Tap": 6, "Nonsense": 1})
    assert not s["valid"]
    assert any("Spirit Tap has 6 ranks" in p for p in s["problems"])
    assert any("Nonsense" in p for p in s["problems"])


def test_the_rules_say_what_the_client_gave_and_what_is_assumed():
    r = talentgen.legal_space("MAGE", 30, {})["rules"]
    assert r["points"]["status"] == "client" and r["points"]["max"] == 51
    assert r["gate"]["status"] == "client" and r["gate"]["scope_status"] == "assumed"
    assert r["prerequisite"]["status"] == "assumed"


@pytest.mark.parametrize("cls", cg.CLASSES)
def test_every_class_tree_has_no_orphan_edges_and_client_gates(cls):
    tal = cg.reference()["classes"][cls]["talents"]
    assert len(tal) >= 45
    for name, t in tal.items():
        if t["needs"]:
            assert t["needs"] in tal and tal[t["needs"]]["tree"] == t["tree"], (cls, name)
            assert tal[t["needs"]]["row"] <= t["row"], (cls, name)
        assert t["gate"] % 5 == 0 and 0 <= t["gate"] <= 30, (cls, name)
        # The client's gate is 5 a row; one Hunter node the game draws a row off is the exception.
        assert t["gate"] == 5 * t["row"] or name == "Improved Serpent Sting", (cls, name, t["gate"], t["row"])


def test_the_catalog_reads_the_gates_from_the_conditions():
    t = {"TraitCond": [{"ID": "1", "TraitCurrencyID": "3820", "SpentAmountRequired": "5"},
                       {"ID": "2", "TraitCurrencyID": "3820", "SpentAmountRequired": "10"},
                       {"ID": "3", "TraitCurrencyID": "4225", "SpentAmountRequired": "40"}],
         "TraitNodeGroupXTraitCond": [{"TraitCondID": "1", "TraitNodeGroupID": "a"},
                                      {"TraitCondID": "2", "TraitNodeGroupID": "b"},
                                      {"TraitCondID": "3", "TraitNodeGroupID": "c"}],
         "TraitNodeGroupXTraitNode": [{"TraitNodeGroupID": "a", "TraitNodeID": "10"},
                                      {"TraitNodeGroupID": "b", "TraitNodeID": "10"},
                                      {"TraitNodeGroupID": "b", "TraitNodeID": "11"},
                                      {"TraitNodeGroupID": "c", "TraitNodeID": "12"}],
         "TraitCurrency": [{"ID": "3820", "SourcedMax": "2"}],
         "TraitCurrencySource": [{"TraitCurrencyID": "3820", "PlayerLevel": "10", "Amount": "1", "TraitNodeEntryID": "0"},
                                 {"TraitCurrencyID": "3820", "PlayerLevel": "11", "Amount": "1", "TraitNodeEntryID": "0"},
                                 {"TraitCurrencyID": "3820", "PlayerLevel": "9", "Amount": "1", "TraitNodeEntryID": "7",
                                  "Requirement_lang": "Talented Rank 1 (Level 9)"}]}
    # A node in groups 5 and 10 opens at 5; Legacy's currency is no class gate; no group: free.
    assert talents.node_gates(t) == {10: 5, 11: 10}
    assert talents.class_points(t) == {"levels": [10, 11], "max": 2, "bonus": ["Talented Rank 1 (Level 9)"]}


def test_the_fixture_catalog_edges_all_land_on_nodes():
    cat = talents.catalog_from(lambda name: iter(TABLES.get(name, [])))
    n = 0
    for tr in cat["trees"]:
        for sec in tr["sections"]:
            at = {(nd["col"], nd["row"]) for nd in sec["nodes"]}
            for e in sec["edges"]:
                n += 1
                assert (e["fc"], e["fr"]) in at and (e["tc"], e["tr"]) in at, (tr["id"], e)
    assert n > 10


# ------------------------------------------------------------------ the KB paths


@pytest.mark.parametrize("cls", cg.CLASSES)
def test_check_path_agrees_with_legal_space_on_the_kb_paths(cls):
    """The path is checked one point a level by legal_space alone: every pick
    can be taken when its level comes, and check_path says the same."""
    ranks: dict[str, int] = {}
    for p in sorted(cg.path(cls)["picks"], key=lambda p: p["level"]):
        s = talentgen.legal_space(cls, p["level"], ranks)
        assert s["valid"], (cls, p["level"], s["problems"])
        assert s["points"]["available"] == 1
        assert s["talents"][p["talent"]]["can_take"], (cls, p["level"], p["talent"], s["talents"][p["talent"]])
        ranks[p["talent"]] = ranks.get(p["talent"], 0) + 1
    assert talentgen.legal_space(cls, 60, ranks)["valid"]
    assert cg.check_path(cls) == []


def test_check_path_and_legal_space_both_refuse_a_pick_too_early():
    p = json.loads(json.dumps(cg.path("PRIEST")))
    picks = sorted(p["picks"], key=lambda x: x["level"])
    ve = next(x for x in picks if x["talent"] == "Vampiric Embrace")
    early = picks[1]  # level 11
    ve["level"], early["level"] = early["level"], ve["level"]
    errs = cg.check_path("PRIEST", p)
    assert any("Vampiric Embrace" in e and "needs 15 points in Shadow, has" in e for e in errs), errs
    s = talentgen.legal_space("PRIEST", 11, {picks[0]["talent"]: 1})["talents"]["Vampiric Embrace"]
    assert not s["can_take"] and s["why_not"][0]["code"] == "row_gate"


# ------------------------------------------------------------------ effects


def _cat(desc: str, values=None, hotfix=None, name="Test Talent", cls="PRIEST", extra=None):
    node = {"id": 1, "col": 0, "row": 0, "spells": ["100"], "defs": [1], "max": 2, "gate": 0, "ranks": []}
    if hotfix:
        node["hotfix"] = hotfix
    spells = {"100": {"name": name, "desc": desc, "values": values or [5.0, 0.0, 0.0], "icon": None}, **(extra or {})}
    return {"trees": [{"kind": "class", "class": cls, "sections": [{"name": "Shadow", "order": 0, "nodes": [node],
                                                                    "edges": []}]}], "spells": spells, "curves": {}}


def test_effects_parse_the_numbers_and_classify_them():
    cat = _cat("Increases your Shadow damage by $s1%. Reduces the mana cost of Mind Blast by $s1%. "
               "Increases your critical strike chance by $s1%.")
    e = talentgen.effects("priest", cat)["talents"]["Test Talent"]
    rank2 = e["ranks"][1]
    assert rank2["status"] == "parsed" and rank2["unparsed"] == []
    # The rank scales the effect (a trait spell whose rank is the same at every rank).
    assert [(n["value"], n["unit"], n["kind"]) for n in rank2["numbers"]] == [
        (10.0, "%", "damage_pct"), (10.0, "%", "mana_cost"), (10.0, "%", "hit_crit")]
    assert rank2["raw"].startswith("Increases your Shadow damage by $s1%")  # the raw text is kept


def test_effects_classify_cast_time_regen_and_survival():
    cat = _cat("Your Smite casts $s1 seconds faster. Regenerates $s1% of your mana every 5 sec. "
               "Reduces damage taken by $s1%.")
    nums = talentgen.effects("PRIEST", cat)["talents"]["Test Talent"]["ranks"][0]["numbers"]
    assert [(n["value"], n["kind"]) for n in nums] == [(5.0, "cast_time"), (5.0, "regen"), (5.0, "regen"),
                                                        (5.0, "survival")]


def test_unresolved_variables_are_flagged_never_guessed():
    cat = _cat("Deals $SPFR damage, $s1% more, and heals for $99999s1 more.")
    r = talentgen.effects("PRIEST", cat)["talents"]["Test Talent"]["ranks"][0]
    assert r["status"] == "unparsed"
    assert r["unparsed"] == ["$SPFR", "$99999s1"] and r["other_spells"] == ["99999"]
    assert "?" not in r["text"] and "SPFR" not in r["text"]
    cv = talentgen.coverage(talentgen.effects("PRIEST", cat))
    assert cv["unparsed"] == 2 and cv["parsed"] == 0 and cv["pct_parsed"] == 0.0


def test_another_spells_value_the_client_has_is_read_from_it():
    cat = _cat("Gives $77s1% more.", extra={"77": {"name": None, "desc": "", "values": [12.0, 0, 0], "icon": None}})
    r = talentgen.effects("PRIEST", cat)["talents"]["Test Talent"]["ranks"][0]
    assert r["status"] == "parsed" and r["numbers"][0]["value"] == 12.0 and r["other_spells"] == ["77"]


def test_a_hotfixed_rank_shows_the_hotfix_number():
    # Starlight Wrath (134384): 0.1 s and 10% a rank on the public tables' old numbers, hotfixed in 1.60.1.71139.
    cat = _cat("Wrath casts $s1 faster.", values=[99.0, 0, 0], hotfix=134384, name="Improved Wrath", cls="DRUID")
    e = talentgen.effects("DRUID", {**cat, "trees": [{**cat["trees"][0], "sections": [
        {**cat["trees"][0]["sections"][0], "nodes": [{**cat["trees"][0]["sections"][0]["nodes"][0], "max": 5}]}]}]})
    t = e["talents"]["Starlight Wrath"]  # the hotfix's name, not the table's
    assert [r["source"] for r in t["ranks"]] == ["hotfix"] * 5
    r3 = t["ranks"][2]
    assert r3["text"] == "Wrath and Starfire cast 0.3 seconds faster. Wrath costs 30% less mana."
    assert [(n["value"], n["kind"]) for n in r3["numbers"]] == [(0.3, "cast_time"), (30.0, "mana_cost")]
    assert talent_hotfixes.BALANCE[134384].description(3) == r3["text"]
    assert "99" not in r3["text"]


def test_a_class_with_no_catalog_says_so():
    out = talentgen.effects("PRIEST", {"trees": [], "spells": {}})
    assert out["talents"] == {} and out["why"] is None


def test_the_real_priest_tables_parse_with_their_numbers():
    cat = talents.catalog_from(lambda name: iter(TABLES.get(name, [])))
    e = talentgen.effects("PRIEST", cat)
    assert len(e["talents"]) >= 40
    st = e["talents"]["Spirit Tap"]
    # Spirit Tap's chance grows with its rank (a rank curve, not its spell's own effect).
    chances = [st["ranks"][i]["numbers"][0]["value"] for i in range(5)]
    assert chances == [20.0, 40.0, 60.0, 80.0, 100.0]
    cv = talentgen.coverage(e)
    assert cv["entries"] > 100 and cv["pct_parsed"] >= 90, cv
