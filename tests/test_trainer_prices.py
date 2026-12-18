"""Trainer prices and how sure they are: a trainer recipe's price is ForeverDB's (Data/Recipes.lua, owner
2026-12-01), labelled seen in Forever or Classic data; a profession rank's price is still the pinned Polestar
v0.4.3.1 guide notes', and says so once the client build moves past the pin's (tools/polestar_notes.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))
sys.path.insert(0, str(ROOT / "tools"))

import polestar_notes as PN  # noqa: E402
import watch  # noqa: E402

from wow_forever_coach import craftdata, crafting, itemdata, trainers  # noqa: E402
from wow_forever_coach.gear import bis as gearbis  # noqa: E402

fdb = watch.foreverdb()


def test_recipeinfo_costs_are_labelled_by_whether_a_forever_trainer_was_seen():
    got = fdb.trainer_costs({3170: {"tc": 50, "tf": 1, "tn": [17, 14]}, 2329: {"tc": 50}, 7183: {"c": "reagents"}})
    assert got == {"2329": {"copper": 50, "label": "k"}, "3170": {"copper": 50, "label": "s"}}
    for bad in ({1: {"tc": "50"}}, {1: {"tc": -1}}, {1: {"tc": 5, "tf": 2}}, {"x": {"tc": 5}}):
        with pytest.raises(fdb.Refused):
            fdb.trainer_costs(bad)


def test_a_trainer_recipe_price_comes_from_foreverdb_with_its_version():
    # Bolt of Silk Cloth: the pin's "from 100", ForeverDB's price, seen at a Forever trainer.
    src = itemdata.sources_data()["source"]
    r = crafting._trainer_recipe(3839)
    assert r["skill"] == 100 and r["source"] == PN.LABEL
    assert r["copper"] == itemdata.sources_data()["trainer_costs"]["3839"]["copper"]
    assert r["copper_source"] == {"via": "foreverdb", "label": "s", "basis": "seen in Forever",
                                  "data_version": src["data_version"], "build": src["build"]}
    assert gearbis.sources_credited(r)  # the answer carries ForeverDB's credit
    # Every pinned trainer recipe has one; the pin itself carries no price any more.
    ref = json.loads((ROOT / "data" / "craft-reference.json").read_text(encoding="utf-8"))
    assert ref["trainer"] and all("copper" not in row for row in ref["trainer"].values())
    assert all(crafting._trainer_recipe(int(s)).get("copper") for s in ref["trainer"])


def test_a_price_not_seen_at_a_forever_trainer_says_it_is_classic_data(monkeypatch):
    d = {**itemdata.sources_data(), "trainer_costs": {"3839": {"copper": 900, "label": "k"}}}
    monkeypatch.setattr(itemdata, "sources_data", lambda: d)
    r = crafting._trainer_recipe(3839)
    assert r["copper"] == 900 and r["copper_source"]["basis"] == "Classic data, may differ in Forever"
    words = crafting._recipe_words({"state": "missing", "where": [{**r, "kind": "trainer"}]})
    assert "A trainer teaches it from 100 for 9s (Classic data, may differ in Forever)." in words


def test_the_pinned_rank_prices_are_at_the_repos_client_build():
    """Fails at a client build bump on purpose: whoever bumps decides about the 31 pinned rank prices
    (re-check them against a newer source, or record the build in tools/polestar_notes.py RECHECKED with what
    was looked at, and keep the flag)."""
    build = json.loads((ROOT / "data" / "game-items.json").read_text(encoding="utf-8"))["source"]["build"]
    assert build == PN.BUILD or build in PN.RECHECKED, (
        f"the client build moved to {build}; the rank prices pinned from Polestar {PN.TAG} were made at "
        f"{PN.BUILD} ({PN.UPSTREAM}). Every one now reads 'not re-checked since build {PN.BUILD}'. Decide: "
        f"re-check the 31 rank prices against a newer source, or record {build} in tools/polestar_notes.py "
        f"RECHECKED with what was looked at, and keep the flag.")
    pin = trainers.data()["source"]["polestar_notes"]
    assert (pin["build"], pin["upstream"], pin["ranks"]) == (PN.BUILD, PN.UPSTREAM, 31)


def test_base_rank_price_applies_only_to_primary_professions():
    assert trainers.rank_price(197, 4, {}) == 50000
    assert trainers.rank_price(197, 4, {"price_copper": 45000}) == 45000
    assert trainers.rank_price(185, 4, {}) is None


def test_a_pinned_rank_price_is_flagged_once_the_build_moves(monkeypatch):
    pinned = next(r for p in trainers.data()["professions"].values() for r in p["ranks"].values()
                  if PN.TAG in (r.get("price_scope") or ""))
    game = itemdata.game_items()
    monkeypatch.setattr(itemdata, "game_items", lambda: {**game, "source": {**game["source"], "build": PN.BUILD}})
    assert trainers.unchecked(pinned) is None
    monkeypatch.setattr(itemdata, "game_items", lambda: {**game, "source": {**game["source"], "build": "1.60.2.1"}})
    assert trainers.unchecked(pinned) == f"not re-checked since build {PN.BUILD}"
    assert trainers.unchecked({"price_copper": 500, "price_scope": "the release's own"}) is None


def test_a_total_that_sums_classic_trainer_prices_says_so(monkeypatch):
    # First Aid 225 -> 300: Heavy Mageweave, Runecloth and Heavy Runecloth Bandages, 37g 50s of trainer prices
    # ForeverDB has only from Classic (k).
    who = craftdata.Who(ranks={129: 225}, caps={129: 300}, known={129: set()}, side="Alliance",
                        held={"bags": {}, "bank": {}}, ids=set(), prices={}, money=0, goal=None)
    rt = crafting.route(129, 225, 300, who, crafting.Ledger(who))
    k = [e for e in rt["learn"] if (e.get("copper_source") or {}).get("label") == "k"]
    assert sorted(e["spell"] for e in k) == [10841, 18629, 18630] and sum(e["copper"] for e in k) == 375000
    assert crafting.price_caveats(rt["learn"], rt["train"]) == [
        "includes 3 trainer prices from Classic data, may differ in Forever"]
    # A pinned rank price past its build says that too.
    train = [{"rank": 4, "copper": 50000, "price_note": f"not re-checked since build {PN.BUILD}"}]
    assert crafting.caveat_words(crafting.price_caveats([], train)) == (
        f" (rank prices not re-checked since build {PN.BUILD})")
    assert crafting.price_caveats([], [{"rank": 4, "copper": None, "price_note": "x"}]) == []
