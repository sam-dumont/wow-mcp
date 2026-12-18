"""The 0.15.7 demo validation's gear round (2026-12-08): expertise at 60, a
quartermaster's buy behind its standing, school spell power for its own
casters, binding from the client, the weapon type, crafts past level + 3."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.game_items import export as items_export
from tools.level_weights import sim60
from wow_forever_coach import gearfit
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import rows as gearrows
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.mcp import tools as mcp_tools
from wow_forever_coach.plan import estimate as E

ROOT = Path(__file__).resolve().parents[1]
MELEE = ("WARRIOR/arms", "WARRIOR/fury", "WARRIOR/protection", "PALADIN/retribution", "PALADIN/protection",
         "HUNTER/survival", "ROGUE/assassination", "ROGUE/combat", "ROGUE/subtlety", "SHAMAN/enhancement",
         "DRUID/feral")


@pytest.fixture(scope="module")
def ref():
    return gearrefdata.reference()


# ---------------------------------------------------------------- 657: expertise at 60


def test_the_simulator_weighs_expertise_for_every_melee_spec_with_its_standard_error():
    assert sim60.STAT_KEYS[21] == "expertise"
    specs = json.loads((ROOT / "data" / "level-weights-sim60.json").read_text())["specs"]
    for spec in MELEE:
        s = specs[spec]
        assert s["ep"]["expertise"] > 0, spec
        # The per-iteration spread is not the weight's uncertainty: Arms hit's
        # stdev 14.65 is a standard error near 0.2 on 4.07.
        assert 0 < s["se"]["expertise"] < s["ep"]["expertise"] / 3, spec
        assert s["se"]["hitRating"] < s["stdev"]["hitRating"] / 50, spec
        assert "stats60" in s and "weapons60" in s, spec  # a rerun keeps the other runs' keys


def test_shoulders_of_glory_count_their_expertise_at_60(ref):
    w = gearweights.weights_for(ref, "WARRIOR", "arms", "pve", 60)[0]
    assert w["expertise"] > 0
    glory = ref.item(273946)  # str 17, agi 11, expertise 9
    f = gearfit.fit(ref, glory, "WARRIOR", "arms", "set", 60, w, mode="pve")
    assert not f.get("wasted_stats"), f  # read "about half its stats do nothing" with expertise at 10 a point
    assert gearweights.score_with(glory, w) > gearweights.score_with({**glory, "stats": {**glory["stats"], "expertise": 0}}, w)


# ---------------------------------------------------------------- 658: a quartermaster's buy


def _options(sources: list[dict]) -> list[dict]:
    u = {"name": "Rumpled Kilt", "item_id": 274741, "slot_name": "Legs", "level": 20, "now": True, "gain": 3.0,
         "value": 3.0, "sources": sources}
    inp = {"level": 23, "zone": "The Barrens", "upgrades": [u]}
    return E.gear_options(inp, {}, [], {})[0]["options"]


def test_a_vendor_behind_an_unmet_standing_is_no_buy_today():
    vendor = {"kind": "vendor", "name": "Winklespark", "price_copper": 5445, "reputation_id": 470}
    rep = {"kind": "reputation", "faction_id": 470, "name": "Ratchet", "standing": "Friendly", "met": None}
    rows = {o["kind"]: o for o in _options([vendor, rep])}
    assert rows["vendor"]["now"] is False and rows["reputation"]["now"] is False
    assert rows["vendor"]["cost"].startswith("buy it (54s 45c) once you are Friendly with Ratchet")
    assert rows["vendor"]["available"].startswith("once you are Friendly with Ratchet")
    held = {o["kind"]: o for o in _options([vendor, {**rep, "met": True, "your_standing": "Honored"}])}
    assert held["vendor"]["now"] is True and held["vendor"]["cost"] == "buy it (54s 45c)"


# ---------------------------------------------------------------- 659: school spell power


def test_shadow_spell_power_is_built_for_an_affliction_warlock(ref):
    legs = ref.item(253943)  # int 6, Shadow damage 11, spi 4, sta 5
    def label(cls, key, level=23):
        w = gearfit.spec_weights(ref, cls, key, geartables.DEFAULT_MODE, level)
        return gearfit.fit(ref, legs, cls, key, "set", level, w)["for_you"]
    assert label("WARLOCK", "affliction") == "yes"
    assert label("PRIEST", "shadow") == "yes"
    assert label("MAGE", "frost") != "yes"  # a school the spec doesn't cast


# ---------------------------------------------------------------- 660: binding


def test_binding_comes_from_the_clients_bonding():
    assert items_export.bind({"Bonding": "2"}) == {"bind": "equip"}
    assert items_export.bind({"Bonding": "1"}) == {"bind": "pickup"}
    assert items_export.bind({"Bonding": "0"}) == {}
    doc = json.loads((ROOT / "data" / "game-items.json").read_text())
    assert doc["source"]["bind"]["column"] == "Bonding"
    assert doc["items"]["2825"]["bind"] == "equip"  # Bow of Searing Arrows
    assert doc["items"]["6448"]["bind"] == "pickup"  # Tail Spike


def test_a_bind_on_equip_drop_names_the_auction_house_priced_or_not():
    assert gearsources.tradeable({"bind": "equip"}) and not gearsources.tradeable({"bind": "pickup"}) and not gearsources.tradeable({})
    drop = {"kind": "drop", "boss": "Zanzil Hunter", "zone": "Stranglethorn Vale", "auction": "unpriced"}
    assert "auction house" in gearbis.source_text(drop)
    u = {"name": "Bow", "item_id": 2825, "slot_name": "Ranged", "level": 34, "now": True, "gain": 5.0, "value": 5.0,
         "sources": [drop]}
    row = E.gear_options({"level": 34, "zone": None, "upgrades": [u]}, {}, [], {})[0]["options"][0]
    assert row["kind"] == "world drop" and "auction house" in row["cost"]


# ---------------------------------------------------------------- 661: the weapon type


def test_gear_rows_name_the_weapon_and_armour_type(ref):
    assert gearrows.item_type(ref.item(6448)) == "dagger"  # Tail Spike
    assert gearrows.item_type(ref.item(273946)) == "plate"
    assert gearrows.item_type({"class": 4, "subclass": 0}) is None  # a ring
    row = gearrows._item_out(ref, 6448, ref.item(6448))
    assert row["type"] == "dagger"
    assert mcp_tools._gear_item({**row, "sources": []})["type"] == "dagger"


# ---------------------------------------------------------------- 664: crafts past level + 3


def test_craft_until_looks_at_later_crafts_only_in_the_full_list(ref):
    sheet = {"class": "PALADIN", "race": "Human", "faction": "Alliance", "spec": "Retribution", "items": [],
             "professions": [{"name": "Blacksmithing", "skill_id": 164, "rank": 300}]}
    plain = gearadvice.advise(ref, sheet, level=53, every=True)
    wide = gearadvice.advise(ref, sheet, level=53, every=True, craft_until=60)
    late = [u for u in wide["upgrades_all"] if u.get("late")]
    assert late and all(u["level"] > 53 + geartables.SOON_LEVELS and not u["now"] for u in late)
    assert all(any(s["kind"] == "craft" for s in u["sources"]) for u in late)
    assert not any(u.get("late") for u in plain["upgrades_all"])
    assert not any(u.get("late") for u in wide["upgrades"])
    def picks(a):
        return [(s["slot"], (s["best"] or {}).get("item_id"), (s["next"] or {}).get("item_id")) for s in a["slots"]]
    assert picks(wide) == picks(plain)
