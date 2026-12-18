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

from wow_forever_coach import alt as A
from wow_forever_coach import farm, route
from wow_forever_coach.mcp import tools
from wow_forever_coach.mcp.store import Store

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
        "reagents": {"100": {"name": "Scale", "lines": [165], "drops": [
                        {"npc": 10, "src": "codex", "pct": 12.5, "from": "lq"}, {"npc": 11, "src": "codex", "pct": 5,
                                                                                  "from": "l"},
                        {"npc": 12, "src": "codex", "pct": 30, "from": "e"}, {"npc": 13, "src": "codex", "pct": 50,
                                                                              "from": "qp"}]},
                     "101": {"name": "Cloth", "lines": [197], "drops": [{"npc": 10, "src": "codex", "pct": 40,
                                                                         "from": "l"}]}}}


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


def test_farm_counts_recordings_boss_loot_and_the_players_own_loot_as_sources(monkeypatch):
    """A drop the Codex leaves out is still a farm spot when another source saw it on Forever: Polestar's loot
    recordings, ForeverDB's boss loot, or the player's own loot, each row with its source and rate."""
    ref = {**FAKE, "npcs": {**FAKE["npcs"], "14": {"name": "Lurker", "level": [54, 55], "maps": {"2": 5}},
                            "15": {"name": "Matron", "level": [59, 59], "instance": "spire"}},
           "reagents": {**FAKE["reagents"], "102": {"name": "Silk", "lines": [197], "drops": [
               {"npc": 14, "src": "polestar", "voters": 4, "windows": 13, "trusted": True},
               {"npc": 15, "src": "foreverdb", "pct": 85.71, "instance": "spire", "kills": 14}]}}}
    monkeypatch.setattr(farm, "_ref", ref)
    loot = [{"npc_id": 14, "zone": "Hills", "item_id": 102, "trip_id": None, "loot_windows": 4, "looted_items": 7},
            {"npc_id": 16, "zone": "Elsewhere", "item_id": 102, "trip_id": None, "loot_windows": 1, "looted_items": 1},
            {"npc_id": 10, "zone": "Marsh", "item_id": 999, "trip_id": None, "loot_windows": 9, "looted_items": 9}]
    kills = [{"npc_id": 14, "zone": "Hills", "npc_level": 54, "kill_records": 7},  # the Lurker: 4 of 12 kills
             {"npc_id": 14, "zone": "Hills", "npc_level": 55, "kill_records": 5},
             {"npc_id": 16, "zone": "Elsewhere", "npc_level": 50, "kill_records": 3}]  # no bundled source names it
    own = farm.own_rows(loot, kills)  # the third: an item of no reagent of the line
    got = farm.spots(197, 54, own=own)
    hills = next(z for z in got["zones"] if z["zone"] == "Hills")
    lurker = next(c for c in hills["creatures"] if c["name"] == "Lurker")
    assert [(d["src"], d.get("pct"), d.get("also")) for d in lurker["drops"]] == [("you", 33.3, ["polestar"])]
    assert lurker["drops"][0]["items"] == 7 and lurker["drops"][0]["kills"] == 12
    assert any(z["zone"] == "Elsewhere" and z["creatures"][0]["drops"][0]["src"] == "you" for z in got["zones"])
    assert got["dungeons"] == [{"dungeon": "spire", "items": ["Silk: 85.71% from Matron (foreverdb)"]}]


def test_every_forever_drop_of_the_committed_farm_data_reaches_its_zone():
    """Derived from the committed file: every open-world drop a source saw on Forever (the Codex's `l`/`e` rows,
    Polestar's recordings, ForeverDB) is listed under each zone its creature spawns in, for every line that uses
    the reagent; none is lost between the export and the answer."""
    farm._ref = None
    ref = farm.reference()
    npcs = ref["npcs"]
    want: dict[int, set] = {}
    for item, r in ref["reagents"].items():
        for d in r["drops"]:
            n = npcs[str(d["npc"])]
            if farm._seen(d) and not d.get("instance") and not n.get("instance") and n.get("maps") \
                    and not n.get("side"):
                for ln in r["lines"]:
                    want.setdefault(ln, set()).update((m, d["npc"], int(item), d["src"]) for m in n["maps"])
    assert want, "no drop seen on Forever in the committed farm data"
    for ln, rows in want.items():
        got = {"zones": [z for name in {farm.reference()["zones"].get(m) for m, *_ in rows} if name
                         for z in farm.spots(ln, 30, zone=name, limit=10_000)["zones"]]}
        have = {(str(z["ui_map"]), c["npc"], d["item_id"], src)
                for z in got["zones"] for c in z["creatures"] for d in c["drops"] for src in [d["src"], *d.get("also", [])]}
        assert rows <= have, sorted(rows - have)[:5]


def test_the_committed_farm_reference_checks():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "farm_reference" / "export.py"), "--check"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_the_farm_export_keeps_every_sources_rows(monkeypatch):
    """The export drops no row of a source: a recorded drop the Codex leaves out (no chance, untrusted too) and
    ForeverDB's boss loot land beside the Codex's rows, each with its source and its rate or counts."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("farm_export", ROOT / "tools" / "farm_reference" / "export.py")
    fx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fx)

    codex = {"item": ({102: ["", "", "", "", "", "", "", "d15,39.3,spire,lqpw"]}, {102: "Silk"}),
             "npc": ({14: ["54", "55", "", "", "", "", "", "1422,0,1,2"], 15: ["59", "", "", "e", "spire"],
                      16: ["53", "53", "", "", "", "", "", "1422,0,1,2"]},
                     {14: "Lurker", 15: "Matron", 16: "Mist"}),
             "zone": ({}, {1422: "Western Plaguelands"})}
    monkeypatch.setattr(fx.PC, "member", lambda _z, _p, groups: codex[groups[0]])
    monkeypatch.setattr(fx, "reagents", lambda: {102: {197}})
    recorded = {"drops": {"14": {"windows": 13, "items": {"102": {"voters": 4, "chance": None, "trusted": True}}},
                          "16": {"windows": 73, "items": {"102": {"voters": 2, "chance": None, "trusted": False}}}}}
    fdb = {"boss_loot": {"102": [[229, 15, 85.71, 14, None]]}, "boss_loot_instances": {"229": "Spire"}}
    got = fx.build(Path("x.zip"), recorded, fdb)
    rows = {(d["npc"], d["src"]): d for d in got["reagents"]["102"]["drops"]}
    assert set(rows) == {(15, "codex"), (14, "polestar"), (16, "polestar"), (15, "foreverdb")}
    assert rows[16, "polestar"] == {"npc": 16, "src": "polestar", "voters": 2, "windows": 73, "trusted": False}
    assert rows[15, "foreverdb"] == {"npc": 15, "src": "foreverdb", "pct": 85.71, "instance": "spire", "kills": 14}
    assert got["npcs"]["14"]["maps"] == {"1422": 1} and got["zones"] == {"1422": "Western Plaguelands"}
