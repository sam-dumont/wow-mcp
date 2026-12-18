"""Flight paths and pattern vendors (wow_forever_coach.travel, tools/travel_reference/export.py:
docs/design/coaching.md decision 4). The export runs on a fixture zip and
fixture client rows; the reader on a fixture reference; the committed file
is checked for its shape only. No game value is pinned (sam-dumont/wow-mcp#547)."""

from __future__ import annotations

import zipfile

import pytest

from tools.travel_reference import export as X
from wow_forever_coach import craftdata, crafting, travel

CODEX = {
    "Polestar_Codex/Recipes1.lua": r'C.Register("recipe", "\n500\t1\tPattern: Fixture Cloth\n501\t1\tTome of X'
                                   r'\n502\t1\tPattern: Unpriced\n503\t1\tPattern: Friendly", '
                                   r'"\n500\t1;;9000;;;197;230;v900,20000,,lqp;v901,15000,1,qp'
                                   r'\n501\t1;;9001;;;;;v900,100,,q\n502\t1;;9002;;;197;100;v902,,,q'
                                   r'\n503\t1;;9003;77;5;165;250;v903,5000,,q", 500, 503)',
    "Polestar_Codex/Npcs1.lua": r'C.Register("npc", "\n900\t\tNeutral Seller\n901\t\tAlly Seller\n902\t\tHorde '
                                r'Seller\n903\t\tRep Seller", "\n900\t51;;;;;vendor;;1452,,612,372;z724;tTrade%20Goods'
                                r'\n901\t30;;A;;;vendor;;1453,,417.3,500,510,510\n902\t30;;H;;;vendor;;1454,,100,100'
                                r'\n903\t40;;AH;;;vendor;;1452,,100,900", 900, 903)',
    "Polestar_Codex/Zones1.lua": r'C.Register("zone", "\n1452\t\tSnowland\n1453\t\tAlly City\n1454\t\tHorde City",'
                                 r' nil, 1452, 1454)',
    "Polestar_Codex/Factions1.lua": r'C.Register("faction", "\n77\t\tFixture Kin", "\n77\t", 77, 77)',
    X.TRAVEL: 'N.RegisterTravelData({\n\ttaxi = {\n\t\t{52,1,1,1,1452,62.3,36.6,1,"Snowtown, Snowland"},\n'
              '\t\t{53,1,1,1,1452,60.5,36.3,2,"Snowtown, Snowland"},\n\t\t{2,0,1,1,1453,66.3,62.7,1,"Ally City"},\n'
              '\t},\n})\n',
}
NODES = [{"ID": "52", "Name_lang": "Snowtown, Snowland", "ContinentID": "1", "Flags": "1025"},
         {"ID": "53", "Name_lang": "Snowtown, Snowland", "ContinentID": "1", "Flags": "1026"},
         {"ID": "2", "Name_lang": "Ally City", "ContinentID": "0", "Flags": "1025"},
         {"ID": "9", "Name_lang": "Hub, Middle", "ContinentID": "1", "Flags": "1025"},
         {"ID": "1", "Name_lang": "Nowhere", "ContinentID": "0", "Flags": "1024"}]
PATHS = [{"FromTaxiNode": a, "ToTaxiNode": b, "Cost": c}
         for a, b, c in (("2", "9", "300"), ("9", "52", "200"), ("2", "52", "900"), ("2", "77", "5"))]


@pytest.fixture
def zipped(tmp_path):
    z = tmp_path / "Polestar-0.0.0.zip"
    with zipfile.ZipFile(z, "w") as w:
        for name, text in CODEX.items():
            w.writestr(name, text)
    return z


@pytest.fixture
def ref(zipped, monkeypatch):
    """The reference the export builds from the fixture, loaded as the server's."""
    recipes, npcs, zones, _ = X.vendors(zipped)
    nodes, legs = X.taxi(NODES, PATHS, X.placed_nodes(zipped), zones)
    doc = {"schema": 1, "taxi_nodes": nodes, "taxi_paths": legs, "recipe_vendors": recipes, "npcs": npcs}
    monkeypatch.setattr(travel, "_ref", doc)
    return doc


def test_the_export_reads_vendors_their_spots_and_the_taxi_tables(ref):
    rv = ref["recipe_vendors"]
    # A class book (no skill line) is no pattern; a vendor without a price stays, its price unknown.
    assert set(rv) == {"500", "502", "503"}
    # The vendor Polestar's recordings saw on Forever (provenance l) comes first, even at a higher price.
    assert rv["500"]["vendors"] == [{"npc": 900, "copper": 20000, "recorded": True},
                                    {"npc": 901, "copper": 15000, "limited": True}]
    assert rv["502"]["vendors"] == [{"npc": 902}]
    assert rv["503"]["rep"] == {"faction": 77, "name": "Fixture Kin", "standing": 5}
    assert ref["npcs"]["900"] == {"name": "Neutral Seller", "title": "Trade Goods", "map": 1452, "zone": "Snowland",
                                  "x": 61.2, "y": 37.2}
    assert (ref["npcs"]["901"]["x"], ref["npcs"]["901"]["y"]) == (41.73, 50.0)  # v0.4.5.2: decimal spots
    assert ref["npcs"]["901"]["side"] == "Alliance" and ref["npcs"]["903"]["side"] == "both"
    # Flags bits 1 and 2 give the side; Polestar's map spot where it places the node, the name's zone else.
    n = ref["taxi_nodes"]
    assert (n["52"]["side"], n["53"]["side"], n["1"]["side"]) == ("Alliance", "Horde", None)
    assert n["52"]["map"] == 1452 and n["52"]["zone"] == "Snowland" and n["9"]["zone"] == "Middle"
    # A path to a node the client doesn't list is dropped.
    assert ref["taxi_paths"] == [[2, 9, 300], [2, 52, 900], [9, 52, 200]]


def test_a_codex_without_the_group_stops_the_export_by_name(tmp_path):
    z = tmp_path / "Polestar-0.0.0.zip"
    with zipfile.ZipFile(z, "w") as w:
        w.writestr("Polestar_Codex/Recipes1.lua", "-- no C.Register line\n")
    with pytest.raises(SystemExit, match="recipe"):
        X.vendors(z)


def test_the_committed_file_is_whole():
    assert X.check(X.OUT) == []


def test_the_vendor_route_flies_only_through_known_paths(ref):
    # Known: the city and the hub. The cheapest known chain to Snowtown goes through the hub.
    got = travel.pattern_vendors(500, "Alliance", {2, 9, 52}, {(2, 52): {"median_s": 240, "n": 3}})
    assert [v["npc"] for v in got] == ["Neutral Seller", "Ally Seller"]
    assert got[0]["seen"] == travel.RECORDED and got[1]["seen"] == travel.UNRECORDED
    r = got[0]["route"]
    assert r["flight_path"] == {"id": 52, "name": "Snowtown, Snowland", "zone": "Snowland", "known": True}
    assert r["fly_from"][0] == {"from": "Hub, Middle", "from_id": 9, "copper": 200, "legs": 1}
    assert r["fly_from"][1] == {"from": "Ally City", "from_id": 2, "copper": 500, "legs": 2, "measured_s": 240,
                                "flights": 3}
    # Without the hub known, the direct flight is the only way.
    assert travel.pattern_vendors(500, "Alliance", {2, 52})[0]["route"]["fly_from"][0]["copper"] == 900


def test_the_route_says_what_isnt_known(ref):
    horde = travel.pattern_vendors(500, "Horde", None)
    assert [v["npc"] for v in horde] == ["Neutral Seller"]  # the Alliance seller is left out
    assert horde[0]["route"]["flight_path"]["id"] == 53 and horde[0]["route"]["unknown"]
    learn = travel.pattern_vendors(500, "Alliance", {2})[0]["route"]
    assert learn["flight_path"]["known"] is False and "Snowtown" in learn["learn"]
    assert travel.pattern_vendors(502, "Horde", {2})[0]["route"]["flight_path"] is None  # no node in that zone
    assert travel.pattern_vendors(503, "Horde", None)[0]["needs"] == {"faction": "Fixture Kin",
                                                                       "faction_id": 77, "standing": "Friendly"}


def test_measured_times_come_from_the_characters_flights():
    def ask(**q):
        assert q == {"metrics": ["flights_landed", "flight_s_median"], "group_by": ["from_node", "to_node"]}
        return [{"from_node": 2, "to_node": 52, "flights_landed": 3, "flight_s_median": 240.4},
                {"from_node": None, "to_node": 52, "flights_landed": 1, "flight_s_median": 9.0},
                {"from_node": 9, "to_node": 2, "flights_landed": 1, "flight_s_median": None}]

    assert travel.measured(ask) == {(2, 52): {"median_s": 240, "n": 3}}
    assert travel.measured(None) == {}


def test_the_professions_answer_names_the_vendor_and_the_way_there(ref, monkeypatch):
    """A pattern the craft data has: the item answer says who sells it, where, and the flight path."""
    cref = craftdata.reference()
    item, (spell, _skill) = next(iter(cref["patterns"].items()))
    monkeypatch.setitem(ref["recipe_vendors"], item, {"vendors": [{"npc": 900, "copper": 20000}]})
    monkeypatch.setitem(cref, "pattern_vendor", {})
    line = cref["recipes"][str(spell)]["p"]
    who = craftdata.Who(ranks={line: 300}, caps={line: 300}, known={line: set()}, side="Alliance",
                        flight_nodes={2, 9, 52})
    rs = crafting.recipe_state(line, spell, who)
    way = next(w for w in rs["where"] if w["kind"] == "vendor")
    assert way["copper"] == 20000 and way["vendors"][0]["npc"] == "Neutral Seller"
    words = crafting.vendor_words(way["vendors"][0])
    assert words.startswith("Neutral Seller in Snowland (61.2, 37.2) for ") and "Snowtown, Snowland (known)" in words
    # The route and money-pick builders weigh the guides' learning paths only.
    assert not any(w["kind"] == "vendor" for w in crafting.recipe_state(line, spell, who, codex=False)["where"])
