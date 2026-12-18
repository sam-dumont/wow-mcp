"""How hard an item is to get, weighed against a few points (owner,
2026-11-24: "Convenience and easiness before a quarter of a point"): the
effort classes, the pick per slot, long shots kept apart while levelling
(at level 60 the score alone decides), the auction house
lifting a rare drop to a purchase, reputations against the recorded
standings, and the weekly ForeverDB watch."""

from __future__ import annotations

import dataclasses
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from tests.test_advice_truth import advise, caster
from tests.test_ahsource import market, sale
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "kb"))
import watch  # noqa: E402

EARTHEN_ROD = 9381  # wand: Shadowforge Relic Hunter, 0.01% in Classic's data, never seen in Forever
NECROTIC_WAND = 7708  # wand: an easy dungeon drop
STAR_BELT = 4329  # waist: a Tailoring craft the fixture can't make yet


def drop(pct, label="s", **kw):
    return {"kind": "drop", "chance_pct": pct, "label": label, **kw}


def test_each_source_has_its_class():
    e = gearsources.source_effort
    assert [geartables.EFFORT[e({"kind": k})] for k in ("quest", "vendor", "ah", "bags")] == ["easy"] * 4
    assert geartables.EFFORT[e(drop(30))] == "easy"
    assert geartables.EFFORT[e(drop(10))] == "some effort"
    assert geartables.EFFORT[e(drop(10, "k"))] == "hard"  # Classic's rate, never seen in Forever: one class harder
    assert geartables.EFFORT[e(drop(3))] == "hard"
    assert geartables.EFFORT[e(drop(None))] == "hard"  # seen dropping, no rate measured
    assert geartables.EFFORT[e(drop(None, "k", world=True))] == "long shot"  # Classic's alone, no rate
    assert geartables.EFFORT[e(drop(30, world=True))] == "hard"
    assert geartables.EFFORT[e(drop(0.5))] == "long shot"
    assert geartables.EFFORT[e(drop(0.03, "k"))] == "long shot"
    assert geartables.EFFORT[e({"kind": "reputation", "standing": "Honored", "met": True})] == "easy"
    assert geartables.EFFORT[e({"kind": "reputation", "standing": "Friendly", "met": False})] == "some effort"
    assert geartables.EFFORT[e({"kind": "reputation", "standing": "Revered", "met": False})] == "hard"
    assert geartables.EFFORT[e({"kind": "pvp", "rank": 3, "met": True})] == "some effort"
    assert geartables.EFFORT[e({"kind": "pvp", "rank": 3, "met": None})] == "long shot"
    # The auction house makes anything a purchase.
    assert gearsources.item_effort([drop(0.03, "k"), {"kind": "ah"}]) == geartables.EASY
    assert gearsources.runs_for(0.03) == 3333
    assert "about 3,333 runs" in gearsources.chance_words({"chance_pct": 0.03, "instance": "dungeon"})


def test_an_easier_item_wins_a_near_tie():
    # A harder item scoring under 5% more (the smallest step between two efforts' penalties) than an easier
    # one that fits the spec as well is worth less: read from the answer's own near ties at 35 rather than
    # one pinned pair (the scores move with the levelling weights; the waist's Star Belt over Belt of Arugal
    # was one until 2026-12-15).
    a = advise(caster(), level=35)
    ups = a["upgrades_all"]
    ties = [(x, y) for x in ups for y in ups if x["slot"] == y["slot"] and 0 < x["score"] - y["score"] < 0.05 * x["score"]
            and geartables.EFFORT.index(y["effort"]) < geartables.EFFORT.index(x["effort"])
            and x["fit"].get("factor") == y["fit"].get("factor") and x["now"] and y["now"]
            and abs((x["gain"] - y["gain"]) - (x["score"] - y["score"])) < 0.02]
    # (Against the same worn item only: a ring's or a weapon setup's gain isn't its score less the worn's.)
    assert ties
    for harder, easier in ties:
        # Worth less, or equal once both are rounded to 0.01 (a gap under 5% by less than that: Onu's Patience
        # over Strength of Will, 2026-12-16), and then ranked after it all the same.
        assert harder["value"] <= easier["value"], (harder["name"], easier["name"])
        assert ups.index(easier) < ups.index(harder), (harder["name"], easier["name"])
        best = next(s for s in a["slots"] if s["slot"] == easier["slot"])["best"]
        assert best is None or best["value"] >= easier["value"]  # None: a weapon, picked as a setup
    craft_belt = next(u for u in ups if u["item_id"] == STAR_BELT)
    # The fixture has neither the pattern nor a recipe list, and no trainer offer is recorded.
    craft = next(s for s in craft_belt["sources"] if s["kind"] == "craft")
    learn = craft["plan"]["learn"]
    assert craft["your_rank"] == 119 and learn["pattern_id"] == 4356
    assert learn["kind"] is None and learn["trainer_skill"] is None
    assert [g["kind"] for g in craft_belt["gates"]] == ["check_recipe"] and craft_belt["effort"] == "hard"


def test_a_long_shot_is_never_an_upgrade_while_levelling():
    a = advise(caster(), level=34)
    assert all(u["effort"] != "long shot" for u in a["upgrades_all"])
    assert EARTHEN_ROD not in {u["item_id"] for u in a["upgrades_all"]}
    ranged = next(s for s in a["slots"] if s["slot_name"] == "Ranged")
    best = ranged["bis_unknown"]
    assert best["item_id"] == EARTHEN_ROD and best["effort"] == "long shot"
    assert "0.01%" in best["where"] and "about 10,000 runs" in best["where"]
    # The standing measures against what can be got: the easy wand (Kodo
    # Brander's quest is 4 levels over, some effort, for 0.16 more).
    assert ranged["best"]["item_id"] == NECROTIC_WAND
    assert ranged["standing"]["pct"] == gearbis._share(ranged["current"]["score"], ranged["best"]["score"])


EASY_CHEST = 220535  # Garments of the Atal'ai Prophet, built for a shadow priest
RARE_CHEST = 13314  # Alanna's Embrace, about 2% more for a shadow priest


def two_chests() -> gearrefdata.Reference:
    """The real items and weights with two sources only: the easy chest at a
    vendor, the slightly better one a 0.03% drop (a long shot)."""
    ref = gearrefdata.reference()
    vendor = {"via": "foreverdb", "label": "s", "kind": "vendor", "npc": 1, "npc_name": "A Vendor",
              "zone_name": "Stormwind City", "map": 1453, "x": 50.0, "y": 50.0, "price": 100}
    rare = {"via": "foreverdb", "label": "s", "kind": "drop", "npc": None, "npc_name": "A Rare", "pct": 0.03,
            "kills": 20000, "zone": 139, "zone_name": "Eastern Plaguelands", "raid": False}
    items = dict(ref.data["items"])
    rare_item = items[str(RARE_CHEST)]
    # One extra Intellect keeps the intended near-tie independent of the old spell penetration weight.
    items[str(RARE_CHEST)] = {**rare_item, "stats": {**rare_item["stats"], "int": rare_item["stats"]["int"] + 1}}
    return dataclasses.replace(ref, data={**ref.data, "items": items, "sources": {str(EASY_CHEST): [vendor], str(RARE_CHEST): [rare]}},
                               peers=None, nowhere=None)


def test_at_60_the_score_alone_decides():
    """Owner, 2026-11-24: the effort ranking holds "only during end game at
    lvl 60 where marginal gains are the norm", read as everywhere but there.
    At 59 the easy chest is the pick and the drop stays the slot's BiS, a
    long shot (the best possible there is an unsourced robe with 18 spirit,
    which our 51-59 weights price); at 60 the drop is the pick and an
    upgrade, its odds on it."""
    ref = two_chests()

    def chest(level, mode=None):
        a = gearadvice.advise(ref, caster(), level=level, mode=mode, every=True, held={"bags": [], "bank": []})
        return a, next(s for s in a["slots"] if s["slot_name"] == "Chest")

    a, s = chest(59)
    assert s["best"]["item_id"] == EASY_CHEST and s["best"]["effort"] == "easy"
    assert s["bis"]["item_id"] == RARE_CHEST and s["bis"]["effort"] == "long shot"
    assert s["bis_unknown"]["item_id"] != RARE_CHEST and not s["bis_unknown"]["sources"]
    assert RARE_CHEST not in {u["item_id"] for u in a["upgrades_all"]}

    assert chest(60)[1]["best"]["item_id"] == EASY_CHEST
    a, s = chest(60, mode="pvp")
    assert s["best"]["item_id"] == RARE_CHEST and s["best"]["effort"] == "long shot"
    rare = next(u for u in a["upgrades_all"] if u["item_id"] == RARE_CHEST)
    easy = next(u for u in a["upgrades_all"] if u["item_id"] == EASY_CHEST)
    assert rare["value"] > easy["value"] and rare["effort"] == "long shot"
    src = rare["sources"][0]
    assert src["chance_pct"] == 0.03 and src["expected_runs"] == 3333
    assert "0.03% over 20000 kills, about 3,333 kills" in gearbis.source_text(src)
    assert (s["bis_unknown"] or {}).get("item_id") != RARE_CHEST
    assert gearsources.effort_penalty(geartables.HARD, 59) == geartables.EFFORT_PENALTY[geartables.HARD]
    assert gearsources.effort_penalty(geartables.HARD, 60) == 0.0


def test_the_auction_house_lifts_a_long_shot():
    a = gearadvice.advise(gearrefdata.reference(), caster(), level=33, every=True, held={"bags": [], "bank": []},
                          market=market({EARTHEN_ROD: sale(25000)}))
    rod = next(u for u in a["upgrades_all"] if u["item_id"] == EARTHEN_ROD)
    assert rod["effort"] == "easy" and rod["sources"][0]["kind"] == "ah"
    assert rod["sources"][0]["price_copper"] == 25000
    assert rod["now"] and rod["value"] > 0
    # No longer out of reach: the slot's best possible is gone.
    assert (next(s for s in a["slots"] if s["slot_name"] == "Ranged")["bis_unknown"] or {}).get("item_id") != EARTHEN_ROD


# --- reputations and PvP


def who(reps=None, pvp=None) -> gearsources.Who:
    return gearsources.Who(cls="PRIEST", level=33, side=2, race_id=8, professions={}, done=set(), zone=None,
                           reps=reps, pvp_rank=pvp)


def test_a_reputation_against_the_standing():
    timbermaw = 576
    assert gearsources.rep_check(who(), timbermaw, "Friendly") == {"met": None}
    assert gearsources.rep_check(who({}), timbermaw, "Friendly") == {"met": False, "your_standing": None}
    assert gearsources.rep_check(who({timbermaw: (6, 10000)}), timbermaw, "Honored") == {"met": True,
                                                                                         "your_standing": "Honored"}
    got = gearsources.rep_check(who({timbermaw: (5, 4500)}), timbermaw, "Revered")
    assert got == {"met": False, "your_standing": "Friendly", "rep_to_go": 16500}
    words = gearbis.source_text({"kind": "reputation", "name": "Timbermaw Hold", "standing": "Revered", **got})
    assert words == "reputation: Timbermaw Hold Revered (you're Friendly: 16,500 rep to go)"
    honored = gearbis.source_text({"kind": "reputation", "name": "Timbermaw Hold", "standing": "Honored",
                                   "met": True, "your_standing": "Honored"})
    assert honored == "reputation: Timbermaw Hold Honored (you're Honored)"


def test_standings_come_from_the_recorder_and_altoholic():
    rows = [
        {"feed": "wow-altoholic", "kind": "reps", "_time": "2026-11-20T10:00:00Z",
         "factions": json.dumps([[54, 6, 10171], [576, 5, 3200]])},
        {"feed": "wow-recorder", "kind": "rep", "_time": "2026-11-21T10:00:00Z", "faction_id": "576",
         "reaction": "5", "standing": "4100"},
        {"feed": "wow-altoholic", "kind": "stats", "_time": "2026-11-21T10:00:00Z", "honorable_kills": "0"},
    ]
    reps, rank = gearsheets.standings_of(rows)
    assert reps == {54: (6, 10171), 576: (5, 4100)} and rank == 0
    assert gearsheets.standings_of([]) == (None, None)
    pvp = {"kind": "pvp", "rank": 3, "your_rank": 0, "met": False}
    assert gearbis.source_text(pvp) == "PvP: rank 3 reward (rank 3 needed, you have no PvP rank)"


# --- the weekly watch


class Fetch:
    def __init__(self):
        self.calls = 0

    def get(self, url):
        self.calls += 1
        return 503, b""


def test_foreverdb_is_read_every_day(monkeypatch):
    """No weekly hold since 2026-11-25: taken yesterday, read again today."""
    state = watch.load_state()
    known = state["foreverdb"]["known"]
    today = date(2026, 12, 1)
    monkeypatch.setattr(watch, "today", lambda: today)
    state["foreverdb"]["taken"] = (today - timedelta(days=1)).isoformat()
    f = Fetch()
    assert watch.current(state, f, None, ["foreverdb"])["foreverdb"]["data"] is None and f.calls == 1
    # `taken` still records the day new data was accepted.
    watch.accept(state, {k: {} for k in watch.TITLES} | {"foreverdb": {"data": known}}, ["foreverdb"])
    assert state["foreverdb"]["taken"] == (today - timedelta(days=1)).isoformat()
    watch.accept(state, {k: {} for k in watch.TITLES} | {"foreverdb": {"data": "0" * 16}}, ["foreverdb"])
    assert state["foreverdb"]["taken"] == today.isoformat()
