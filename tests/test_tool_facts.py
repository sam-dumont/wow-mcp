"""Tool sentences written from the data, not from fixed text (the analyst's
first A/B, 2026-11-29): sanity_check said "there is no combat log" with
fights in the store, and class_guide listed every rank of the level as
still to buy."""

from __future__ import annotations

import pytest

from tests.test_foreverdb_armory import call


@pytest.mark.parametrize(("scenario", "has_log"), [("full", True), ("no-combatlog", False)])
def test_sanity_check_says_what_the_combat_log_holds(scenario, has_log, tmp_path, monkeypatch):
    s, g = call(scenario, tmp_path, monkeypatch, "sanity_check", "class_guide", short=True)
    log, lost = s["combatlog"], "what killed you in a dungeon fight blow by blow"
    assert (log["fights"] > 0) is has_log and (log["state"] != "unavailable") is has_log
    assert "there is no combat log" not in s["note"]
    if has_log:
        assert f"The combat log holds {log['fights']} fights" in s["note"]
        assert f"{log['deaths_in_a_fight']} of the {log['deaths_listed']} deaths listed" in s["note"]
        assert not any(x.startswith(lost) for x in s["not_possible_yet"])
    else:
        assert "holds no fight for this character" in s["note"] and log["fix"]
        assert any(x.startswith(lost) for x in s["not_possible_yet"])
    # The same call's class guide: what is left to train comes from the recorded spellbook.
    now = g["train"]["now"]
    assert now["basis"] in ("recorder", "altoholic") and "has not learned" in now["how"]
    assert set(now["sources"]) <= {"Altoholic's spellbook", "the Recorder's learn records", "the combat log's casts"}
    older = (now.get("older") or {}).get("cost_copper", 0)
    assert now["cost_copper"] == sum(x["cost_copper"] or 0 for x in now["spells"]) + older and now["cost"]
    assert now["ranks"] == len(now["spells"]) + (now.get("older") or {}).get("ranks", 0)
    assert all(x["level"] <= g["level"] and x["cost"] for x in now["spells"] if x["cost_copper"])
