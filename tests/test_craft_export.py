"""The craft export on Polestar's pack format 12 (v0.4.4), and the guard that
stops an export losing rows without a word (tools/shrink_guard.py)."""

from __future__ import annotations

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
    # One trainer as `npc`, several as `candidates`; a recipe item's learn (bought, not trained) is no trainer.
    assert teachers == {3337: [2836], 2331: [3009, 3347]}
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
