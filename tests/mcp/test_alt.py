"""An alt with no data (docs/design/coaching.md decision 6): character_summary,
professions, plan_session and gear take `alt` and answer from public
reference data, with the state block, the class's rules and what stays
unknown. No store is read: the store's URL goes nowhere. Every expected
number is read back from the reference data, never pinned."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from wowstats import alt as A
from wowstats import farm
from wowstats.mcp import route, tools
from wowstats.mcp.store import Store

ROOT = Path(__file__).resolve().parents[2]
ORC = {"class": "Warrior", "race": "Orc", "level": 1, "professions": ["Leatherworking", "Skinning"]}


@pytest.fixture(scope="module")
def ctx():
    return tools.Ctx(store=Store(vl_url="http://127.0.0.1:9"))


@pytest.fixture(scope="module")
def answers(ctx):
    return {name: tools.call(ctx, name, {"alt": ORC, **extra}) for name, extra in (
        ("character_summary", {}), ("professions", {}), ("plan_session", {"days": 3, "hours_per_day": 2}),
        ("gear", {"limit": 3}))}


def test_each_tool_carries_the_alts_state_and_says_what_is_unknown(answers):
    for name, out in answers.items():
        assert out["state"]["for"]["alt"] is True, name
        assert out["state"]["for"]["class"] == "WARRIOR" and out["state"]["for"]["faction"] == "Horde", name
        assert set(A.UNKNOWN) <= set(out["unknown"]), name
        assert out["state"]["gold"]["purse_copper"] is None, name
        assert "rules_in_force" not in out or out["rules_in_force"]["for"]["class"] == "WARRIOR", name


def test_pace_is_polestars_route_for_the_side_and_class_with_its_n(answers):
    p = answers["character_summary"]["state"]["pace"]
    ref = route.reference()
    routes = [r for r in ref.routes if r["faction"] == "Horde" and r["class"] == "WARRIOR"]
    assert p["n_routes"] == len(routes) > 0
    # A level the side's routes never reach has no time (Polestar v0.5.0's Horde routes end at 58 on the
    # planner's priors): summed without it, and named.
    per = {lv: (ref.level(lv, "Horde", "WARRIOR") or {}).get("expected_s") for lv in range(1, 60)}
    assert p["hours_to_cap"] == round(sum(s for s in per.values() if s) / 3600, 1)
    assert p.get("levels_untimed", []) == [lv for lv, s in per.items() if not s]
    assert str(p["xp_per_hour"]).startswith("unknown")


def test_the_start_flight_path_is_named_never_claimed_known(answers):
    st = answers["character_summary"]["start"]
    fp = st["flight_path"]
    assert fp["name"].rsplit(",", 1)[1].strip().lower() in st["zone"].lower()
    assert fp["known"].startswith("unknown")


def test_professions_route_from_one_and_gathering_has_no_route(answers):
    rows = {p["profession"]: p for p in answers["professions"]["professions"]}
    lw = rows["Leatherworking"]
    assert lw["skill"] is None and lw["route"]["from"] == 1 and lw["target"] <= lw["can_train_to"]
    assert lw["gold"]["why_unpriced"]
    assert isinstance(rows["Skinning"]["route"], str)


def test_the_plan_levels_never_drop_and_fit_the_hours(answers):
    c = answers["plan_session"]["coach"]
    days = c["horizon"]["days"]
    levels = [d["level_at_end"]["v"] for d in days]
    assert levels == sorted(levels) and levels[0] >= 1
    assert all(d["levelling_h"]["v"] <= 2 for d in days)
    assert any(g["id"] == "dual_spec" for g in c["goals"]) or not c["goals"]


def test_gear_counts_every_slot_empty(answers):
    g = answers["gear"]
    assert g["class"] == "WARRIOR" and g["slots"]
    assert all(set(s) == {"slot", "best_now", "next_within_3_levels"} for s in g["slots"])


@pytest.mark.parametrize("bad, says", [
    ({**ORC, "race": "Human", "faction": "Horde"}, "alt.faction"),
    ({"class": "Mage", "race": "Skyborne", "level": 5}, "say which"),
    ({**ORC, "level": 61}, "alt.level"),
    ({**ORC, "class": "Monk"}, "alt.class"),
    ({**ORC, "professions": ["Jewelcrafting"]}, "alt.professions"),
])
def test_a_wrong_alt_is_refused_with_what_to_send(ctx, bad, says):
    with pytest.raises(tools.ToolError, match=says):
        tools.call(ctx, "character_summary", {"alt": bad})


def test_alt_only_on_the_four_tools(ctx):
    with pytest.raises(tools.ToolError):
        tools.call(ctx, "deaths", {"alt": ORC})


FAKE = {"zones": {"1": "Marsh", "2": "Hills"},
        "npcs": {"10": {"name": "Whelp", "level": [5, 6], "maps": {"1": 3}},
                 "11": {"name": "Guard", "level": [5, 5], "side": "H", "maps": {"1": 1}},
                 "12": {"name": "Drake", "level": [40, 41], "maps": {"2": 2}},
                 "13": {"name": "Rumour", "level": [5, 5], "maps": {"1": 1}}},
        "reagents": {"100": {"name": "Scale", "lines": [165], "drops": [[10, 12.5, "", "lq"], [11, 5, "", "l"],
                                                                         [12, 30, "", "e"], [13, 50, "", "qp"]]},
                     "101": {"name": "Cloth", "lines": [197], "drops": [[10, 40, "", "l"]]}}}


def test_farm_shows_only_drops_seen_on_forever_nearest_level_first(monkeypatch):
    monkeypatch.setattr(farm, "_ref", FAKE)
    got = farm.spots(165, 5, side="Horde")
    zones = [z["zone"] for z in got["zones"]]
    assert zones == ["Marsh", "Hills"]
    marsh = got["zones"][0]
    assert [c["name"] for c in marsh["creatures"]] == ["Whelp"]  # the Horde guard is friendly, the rumour unseen
    assert marsh["creatures_only_in_classic_data"] == 1
    assert [d["item"] for d in marsh["creatures"][0]["drops"]] == ["Scale"]  # another line's reagent stays out
    assert farm.spots(165, 5, zone="hills")["zones_total"] == 1


def test_the_committed_farm_reference_checks():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "farm_reference" / "export.py"), "--check"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
