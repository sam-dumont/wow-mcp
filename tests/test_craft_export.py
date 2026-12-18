"""The craft export on Polestar's pack format 12 (v0.4.4), and the guard that
stops an export losing rows without a word (tools/shrink_guard.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import shrink_guard  # noqa: E402

from tools.craft_reference import export as craft  # noqa: E402

# Two steps of v0.4.4's blacksmithing guide, as tools/route_reference/dump.lua reads them.
GUIDE = {
    "id": "forever/professions/blacksmithing", "title": "Blacksmithing", "names": {},
    "sections": [{"from": 1, "to": 75, "skillLine": 164}],
    "steps": [
        {"title": "Choose your specialisation", "section": 1, "goals": [
            {"t": "spec", "spell": 9788, "specs": [9787, 9788], "npc": 5164, "either": True,
             "only": {"factions": ["Alliance"]}},
            {"t": "spec", "spell": 9787, "specs": [9787, 9788], "npc": 5164, "either": True}]},
        {"title": "Learn Heavy Grinding Stone", "section": 1,
         "when": [{"k": "spec", "specs": [9787, 9788], "spell": 9788}, {"k": "knows", "neg": True, "spell": 9788}],
         "goals": [{"t": "learn", "spell": 3337, "npc": 2836},
                   {"t": "learn", "spell": 2331, "candidates": [{"npc": 3347}, {"npc": 3009}]},
                   {"t": "learn", "spell": 9999, "item": 12163, "npc": 2482}]},
    ],
}


def test_a_spec_choice_and_its_branch_are_kept():
    _, out, *_ = craft.guide_out(GUIDE)
    choose, branch = out["steps"]
    assert [g["t"] for g in choose["goals"]] == ["spec", "spec"]
    assert choose["goals"][0] == {"t": "spec", "spell": 9788, "choices": [9787, 9788], "npc": 5164,
                                  "only": {"factions": ["Alliance"]}}
    assert "spec" not in choose and branch["spec"] == 9788


def test_learn_npc_names_the_trainers_who_teach_the_recipe():
    *_, teachers = craft.guide_out(GUIDE)
    # One trainer as `npc`, several as `candidates`; a learn naming an item and trainers is still taught by them
    # (sam-dumont/wow-mcp#665: Polestar's Enchanting step 27 names the formula and six trainers).
    assert teachers == {3337: [2836], 2331: [3009, 3347], 9999: [2482]}
    _, out, *_ = craft.guide_out(GUIDE)
    assert out["steps"][1]["goals"][0]["npcs"] == [2836]


def test_a_table_that_lost_rows_is_refused_with_its_counts():
    old = {"trainer": {str(i): {} for i in range(67)}, "vendor": {str(i): 1 for i in range(23)},
           "professions": {"164": {"ranks": {"1": {"price_copper": 10}, "2": {"price_copper": 500}}}}}
    new = {"trainer": {}, "vendor": {str(i): 1 for i in range(20)},
           "professions": {"164": {"ranks": {"1": {"price_copper": None}, "2": {"price_copper": 500}}}}}
    tables = ["trainer", "vendor", "professions.*.ranks", "professions.*.ranks.*.price_copper"]
    assert shrink_guard.shrunk(old, new, tables) == [
        "trainer: 67 rows in the committed file, 0 now",
        "professions.*.ranks.*.price_copper: 2 rows in the committed file, 1 now"]
    # 23 to 20 is within the share; a first export has no baseline.
    assert shrink_guard.shrunk(None, new, tables) == []


def test_the_professions_own_guide_wins_over_a_paired_one_in_either_order():
    """v0.4.4's tailoring-enchanting starts on Tailoring's line: it replaced tailoring in the export."""
    own = {"id": "forever/professions/tailoring", "sections": [{"skillLine": 197, "skill": "Tailoring"}]}
    pair = {"id": "forever/professions/tailoring-enchanting", "sections": [{"skillLine": 197, "skill": "Tailoring"},
                                                                         {"skillLine": 333, "skill": "Enchanting"}]}
    for order in ((own, pair), (pair, own)):
        by_line: dict = {}
        for g in order:
            craft.keep_guide(by_line, 197, g, {"id": g["id"]})
        assert by_line == {"197": {"id": "forever/professions/tailoring"}}


def test_the_trainers_export_reads_a_train_goals_own_trainer():
    """v0.4.4 names Expert and Artisan Blacksmithing's trainer as the goal's own `npc`, one step per faction,
    where earlier packs listed `candidates`: the export skipped those ranks."""
    from tools.trainers import export as trainers

    def step(npc, name, side):
        return {"note": "", "goals": [{"t": "train", "rank": 3, "rankMax": 225, "skill": "Blacksmithing",
                                       "skillLine": 164, "npc": npc, "npcName": name, "map": 1453, "x": 1.0,
                                       "y": 2.0, "only": {"factions": [side]}}]}
    compiled = [{"steps": [step(4258, "Bengus Deepforge", "Alliance"), step(3355, "Saru Steelfury", "Horde")]}]
    rank = trainers.professions(compiled, {1453: "Stormwind City"})["164"]["ranks"]["3"]
    assert [(t["npc"], t["side"]) for t in rank["trainers"]] == [(4258, "A"), (3355, "H")]


# Polestar_Codex records as the release zip ships them (Polestar/Lookup/Codex.lua decodes them): v0.4.4.1's
# Pattern: Azure Silk Cloak (a recipe item: skill line 197 at 140, three vendors) and Fine Thread, Simple
# Flour (5 to a vendor stack), Silverleaf (a Classic supply vendor's herb) as items.
CODEX = {
    "Polestar_Codex/Recipes1.lua": r'C.Register("recipe", "\n7089\t\tPattern", '
                                   r'"\n7089\t1;;8786;;;197;140;v6574,1500,,lqp;v6576,1500,,lqp", 7089, 7089)',
    "Polestar_Codex/Items1.lua": r'C.Register("item", "\n2321\t\tFine Thread", "\n2321\t1;;;;;;;v777,100,,lqp;'
                                 r'v843,100,,lqp\n2678\t1;;;;;;;v66,10,,lqp\n765\t1;;;;;;;v1313,40,,lqp;'
                                 r'd3725,99.97,,qp\n4536\t1;;;;;;;v1,30,1,l", 2321, 4536)',
    "Polestar_Codex/Npcs1.lua": r'C.Register("npc", "\n2321\t\tNot an item", "\n2321\t1;;;;;;v9,5,,l", 1, 1)',
}


def _codex(tmp_path):
    import zipfile

    from tools import polestar_codex

    z = tmp_path / "Polestar-0.4.4.1.zip"
    with zipfile.ZipFile(z, "w") as w:
        for name, text in CODEX.items():
            w.writestr(name, text)
    return polestar_codex.records(z)


def _buying(*items):
    return [{"id": "forever/professions/tailoring", "steps": [
        {"goals": [{"t": "buy", "item": i, "count": 3} for i in items]
         + [{"t": "craft", "spell": 2963, "reagents": [{"item": 765, "count": 1}]}]}]}]


def test_pattern_vendor_comes_from_the_codex_for_a_pattern_a_guide_buys(tmp_path):
    codex = _codex(tmp_path)
    assert 2321 in codex and codex[2321][7] == "v777,100,,lqp"  # an NPC record of the same id is not read
    pats, _ = craft.codex_tables(_buying(7089, 2321), codex, {}, {"7089": [8786, 140]}, "Polestar v0.4.4.1 Codex")
    assert pats == {7089: {"skill": 140, "copper": 1500, "source": "Polestar v0.4.4.1 Codex"}}
    # A pattern no guide buys isn't priced (the pinned notes keep the rows the guides dropped).
    assert craft.codex_tables(_buying(2321), codex, {}, {"7089": [8786, 140]}, "x")[0] == {}


def test_vendor_goods_from_the_codex_are_per_unit_and_only_what_a_guide_buys(tmp_path):
    codex = _codex(tmp_path)
    _, goods = craft.codex_tables(_buying(2321, 2678, 4536), codex, {2678: 5}, {}, "x")
    # Fine Thread 1s; Simple Flour 10c a stack of 5 is 2c each; a limited-stock vendor's item isn't a vendor
    # good; Silverleaf, a reagent with a supply vendor in the Codex but no `buy` goal, isn't either.
    assert goods == {2321: 100, 2678: 2}


def test_a_codex_file_without_records_stops_the_export_by_name(tmp_path):
    import zipfile

    import pytest

    from tools import polestar_codex

    z = tmp_path / "Polestar-0.4.4.1.zip"
    with zipfile.ZipFile(z, "w") as w:
        w.writestr("Polestar_Codex/Recipes1.lua", CODEX["Polestar_Codex/Recipes1.lua"])
        w.writestr("Polestar_Codex/Items1.lua", "-- Generated by `forge data codex`; no C.Register line\n")
    with pytest.raises(SystemExit, match="Polestar_Codex/Items1.lua"):
        polestar_codex.records(z)


def test_client_only_writes_the_client_tables_in_the_full_builds_order(tmp_path, monkeypatch):
    out = tmp_path / "craft-reference.json"
    out.write_text('{"schema": 1, "source": {"client_tables": {"build": "1.15"}}, "guides": {}, '
                   '"recipes": {}, "patterns": {}, "bop": [], "sell": {}, "tools": {}}', encoding="utf-8")
    monkeypatch.setattr(craft, "client", lambda build: {
        "recipes": {}, "patterns": {}, "pattern_gates": {"12": [59, 6]}, "bop": [], "sell": {}, "tools": {},
        "_stack": {}, "_buy": {}})
    assert craft.main(["--client-only", "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert list(doc) == ["schema", "source", "guides", "recipes", "patterns", "pattern_gates", "bop", "sell",
                         "tools"]


def test_client_only_reprices_the_vendor_goods_at_the_new_build(tmp_path, monkeypatch):
    # 1.60.1.71346 cut a rep-recipe reagent's BuyPrice 100000 -> 20000: the vendor table follows the client.
    out = tmp_path / "craft-reference.json"
    out.write_text(json.dumps({"schema": 1, "source": {"client_tables": {"build": "1.60.1.71139"}},
                               "pattern_vendor": {"6057": {"skill": 190, "copper": 2000, "source": "Codex"}},
                               "vendor": {"273127": 100000, "159": 5}, "recipes": {}}), encoding="utf-8")
    seen = []
    monkeypatch.setattr(craft, "client", lambda build: seen.append(build) or {
        "recipes": {}, "patterns": {}, "pattern_gates": {}, "bop": [], "sell": {}, "tools": {}, "_stack": {},
        "_buy": {273127: 20000, 159: 5, 6057: 1800}})
    assert craft.main(["--client-only", "--build", "1.60.1.71346", "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert seen == ["1.60.1.71346"] and doc["source"]["client_tables"]["build"] == "1.60.1.71346"
    assert doc["vendor"] == {"273127": 20000, "159": 5}
    assert doc["pattern_vendor"]["6057"] == {"skill": 190, "copper": 1800, "source": "Codex"}
