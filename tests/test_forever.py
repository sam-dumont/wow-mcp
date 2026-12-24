"""Forever's quest and item names and its instances (wowstats.forever,
data/forever-reference.json), and where the page uses them."""

from wowstats import forever, questwork
from wowstats.gear import bis as gearbis
from wowstats.gear import dungeons as geardungeons
from wowstats.gear import refdata as gearrefdata
from wowstats.gear import sources as gearsources
from wowstats.gear import tables as geartables
from wowstats.gear import weights as gearweights


def test_quests_forever_only_ids_included():
    # 98245 and 78146 are Forever's own quests, 631 the original game's.
    assert forever.quest(631) == {"name": "The Thandol Span", "level": 31, "min_level": 26, "zone": "Wetlands",
                                  "part": [1, 3]}
    assert forever.quest(98245)["name"] == "Razormaw Needling"
    assert forever.quest(78146)["name"] == "Goaz Scrolls" and forever.quest(78146)["zone"] is None
    assert forever.quest(0) is None and forever.quest("x") is None and forever.quest(None) is None


def test_shared_quest_lookup_keeps_the_library_guides_faction_requirements():
    assert forever.quest_gates(78150) == (0, 0, 0)
    # Polestar v0.5.0's Library Books guide documents both Greater Friend quests for both sides ("neutral in
    # data/forever", one hand-in line per librarian, each `only` its side); v0.4.5.2 had Alliance only.
    for quest_id in (79536, 82208):
        assert forever.quest_gates(quest_id) == (0, 0, 0)


def test_spyglass_has_a_recorded_dungeon_source_without_a_measured_percentage():
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="PRIEST", level=24, side=1, race_id=7, professions={}, done=set(), zone=None)
    sources = [gearsources._source(ref, s, who, ref.item(273298)) for s in ref.data["sources"]["273298"]]
    cookie = next(s for s in sources if s and s["npc_id"] == 645)
    assert cookie["dungeon"] and cookie["zone"] == "The Deadmines"
    assert cookie["basis"] == "seen in Polestar recordings" and cookie["voters"] >= 3
    assert cookie["chance_pct"] is None


def test_designed_dungeon_loot_preserves_its_source_and_zone():
    ref = gearrefdata.reference()
    source = ref.data["sources"]["16668"][0]
    assert source["via"] == "forever-db" and source["npc"] == 10440
    who = gearsources.Who(cls="SHAMAN", level=60, side=2, race_id=2, professions={}, done=set(), zone=None)
    drop = gearsources._source(ref, source, who, ref.item(16668))
    assert drop["basis"] == "forever-db loot table" and drop["chance_pct"] == 11.1
    assert drop["dungeon"] and "Stratholme" in drop["zone"]


def test_missing_roster_bosses_keep_separate_evidence_for_location_and_loot():
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="DRUID", level=60, side=2, race_id=6, professions={}, done=set(), zone=None)
    for item, npc, zone, via, rate in (
        (9445, 7361, "Gnomeregan", "polestar-recording", None),
        (9475, 7275, "Zul'Farrak", "polestar-recording", None),
        (10777, 7355, "Razorfen Downs", "polestar-recording", None),
        (16720, 1853, "Scholomance", "forever-db", 11.1),
    ):
        raw = next(s for s in ref.data["sources"][str(item)] if s.get("npc") == npc)
        source = gearsources._source(ref, raw, who, ref.item(item))
        assert (source["zone"], source["via"], source["chance_pct"]) == (zone, via, rate)
        assert source["placement"] == "foreverdb" and gearbis.sources_credited(source)
        if via == "polestar-recording":
            assert source["voters"] >= 3


def test_stockade_trash_has_observed_loot_without_claiming_a_per_run_rate():
    sources = gearrefdata.reference().data["sources"]["274092"]
    observed = {s["npc"]: s for s in sources if s.get("via") == "polestar-recording"}
    assert {1706, 1707, 1708, 1711, 1715} <= observed.keys()
    for s in observed.values():
        assert s["zone"] == 717 and s["voters"] >= 3 and s["pct"] is None


def test_encounter_placements_need_a_seen_npc_and_one_matching_dungeon():
    from tools.forever_reference.export import observed_encounters

    maps = {"90": {"type": "dungeon", "area": 721}, "129": {"type": "dungeon", "area": 722}}
    encounters = {"90": {"Grubbis"}, "129": {"Grubbis"}}
    seen = {"kind": "drop", "npc": 7361, "instance": 90, "boss": "Grubbis", "label": "s"}
    assert observed_encounters({"gear": {"sources": [seen]}}, encounters, maps) == {"7361": ("Grubbis", 721)}
    for rows in ([{**seen, "label": "k"}], [{**seen, "boss": "Other"}], [seen, {**seen, "instance": 129}]):
        assert not observed_encounters({"gear": {"sources": rows}}, encounters, maps)


def test_an_unplaced_sighting_keeps_a_world_drop_out_of_the_dungeon_loot(tmp_path):
    from tools.forever_reference.export import dungeon_creatures, dungeon_drops

    rosters = {"mob_columns": {"spawns": ["id", "name", "boss"]}, "dungeons": {
        "The Stockade": {"map": 34, "basis": "spawns", "mobs": [[1706, "Defias Prisoner", False]]}}}
    maps = {"34": {"name": "The Stockade", "type": "dungeon", "area": 717}}
    seen = {"voters": 5, "trusted": True, "chance": 10}
    drops = {"1706": {"items": {"1": seen, "2": seen}}, "other": {"items": {"2": {"trusted": False}}}}
    designed = tmp_path / "item_source.jsonl"
    designed.touch()
    got = dungeon_drops(drops, designed, *dungeon_creatures(rosters, maps, {}), {"1", "2"}, {"1", "2"}, {})
    assert set(got) == {"1"} and got["1"][0]["pct"] is None


def test_trusted_creature_and_chest_sightings_keep_their_identity_and_effort():
    """A creature and a chest picked from the data, not by id: each upstream release moves
    single sightings (the update to Polestar 0.4.4.2 drops one once ForeverDB has measured its item's drops),
    and a pinned pair blocked the knowledge base's update (#486). The creature is one the
    reference places in a zone, and the answer names that zone."""
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="ROGUE", level=40, side=1, race_id=1, professions={}, done=set(), zone=None)
    seen = sorted(((int(item), raw) for item, rows in ref.data["sources"].items() for raw in rows
                   if raw.get("via") == "polestar-recording"), key=lambda p: (p[0], p[1].get("npc") or 0))

    def placed(raw: dict) -> str | None:  # the zone the reference gives the sighting, read apart from gear
        if raw.get("zone_name") or raw.get("zone"):
            return raw.get("zone_name") or (forever.area(raw["zone"]) or {}).get("name")
        return questwork.creature(raw["npc"]).get("zone") if raw.get("npc") else None

    for field, kind, name_of in (("npc", "npc", "npc_name"), ("object_id", "object", "name")):
        picked = next(((item, raw) for item, raw in seen if raw.get(field) and (field != "npc" or placed(raw))),
                      None)
        assert picked, f"no trusted recorded sighting by {field} (a placed one, for a creature) in the gear data"
        item, raw = picked
        source = gearsources._source(ref, raw, who, ref.item(item))
        name = raw[name_of]
        assert (source.get("boss") or source.get("name")) == name
        assert source.get("zone") == placed(raw)
        assert name in gearbis.source_text(source)
        assert gearbis.source_link(source).endswith(f"/{kind}={raw[field]}")
        assert source["chance_pct"] is None and source["voters"] >= 3
        assert source["basis"] == "seen in Polestar recordings"
        assert gearsources.source_effort(source) == geartables.HARD and gearsources.action_source([source], who.level) is None


def test_recorded_routes_require_a_named_entity_and_a_trusted_item_sighting(tmp_path):
    from tools.forever_reference.export import recorded_loot

    (tmp_path / "npc.jsonl").write_text('{"id":1,"name":"Brute"}\n')
    (tmp_path / "object.jsonl").write_text('{"id":1,"name":"Chest"}\n')
    sighting = {"items": {"10": {"voters": 1, "trusted": False}, "11": {"voters": 4, "trusted": True}}}
    records = {"drops": {"1": sighting, "2": sighting}, "objects": {"2": sighting}}
    assert recorded_loot(records, tmp_path, {}, {}, {"10", "11"}, {}) == {
        "11": [{"kind": "drop", "npc": 1, "npc_name": "Brute", "via": "polestar-recording", "voters": 4, "pct": None}]}


def test_name_quests_keeps_the_shipped_name_then_forever_db_then_the_recorder(capsys):
    rows = [{"quest_id": 631, "name": "Shipped"}, {"quest_id": 98246, "name": None},
            {"quest_id": 9999999, "name": None}, {"quest_id": 9999998, "name": None}]
    forever.name_quests(rows, {9999999: "From a text record"})
    assert [r["name"] for r in rows] == ["Shipped", "Trying Times", "From a text record", None]
    assert rows[1]["level"] == 29 and rows[1]["zone"] == "Wetlands"
    assert "9999998" in capsys.readouterr().err, "a quest no source names is logged"


def test_item_names_for_items_forevers_itemsparse_leaves_out():
    assert forever.item_name(15488) == "Bloodspattered Surcoat"
    assert forever.item_name(273034) == "Ephemeral Grips"


def test_city_of_dalaran_is_a_dungeon_with_its_group_finder_range():
    """Forever's new dungeon (owner, 2026-11-18): its drops are valid
    leveling gear, labelled as a dungeon's, levels from GroupFinderActivity."""
    dal = forever.area(16544)
    assert {k: dal[k] for k in ("name", "instance", "map", "levels")} == {
        "name": "City of Dalaran", "instance": "dungeon", "map": 2959, "levels": [28, 35]}
    # When players go is Polestar's, from players' recordings: it moves with
    # every data build (31.6 at v0.4.1.1, 31.7 at v0.4.2.1), the range doesn't.
    assert 28 <= dal["ideal"]["from"] <= 35 and dal["can_enter"] == 28
    assert forever.area(209)["instance"] == "dungeon"
    assert "instance" not in forever.area(11), "Wetlands is no instance"


def test_each_dungeon_keeps_entry_range_and_ideal_apart():
    """Three levels per dungeon, apart (owner, 2026-12-06: "Dungeons opening
    does not mean it's ideal to go"): the Group Finder's minimum, the
    recommended range and when players go (Polestar's recorded 25th
    percentile entry level, never under the range's bottom), the last
    absent when too few were recorded. The rule, not the numbers: they
    move with every data build."""
    rows = [a for a in (forever.data().get("areas") or {}).values()
            if a.get("instance") == "dungeon" and a.get("levels")]
    assert rows
    for a in rows:
        lo, hi = a["levels"]
        assert a["levels_from"] in ("kb", "client") and isinstance(a["can_enter"], int), a
        assert a["can_enter"] <= lo, a
        if "ideal" in a:
            i = a["ideal"]
            assert lo <= i["from"] <= hi + 10, a
            assert i.get("codex") or i["people"] >= 5, a
    # Some dungeon opens before players go, and some has no ideal yet.
    assert any(a.get("ideal", {}).get("from", 0) > a["can_enter"] + 1 for a in rows)
    assert any("ideal" not in a for a in rows)


def test_ideal_of_follows_polestars_rule():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "tools" / "forever_reference" / "export.py"
    spec = importlib.util.spec_from_file_location("forever_reference_export", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def frm(*a):
        return (mod.ideal_of(*a) or {}).get("from")

    assert frm([30, 38], {"people": 76, "p25": 35.14}, None) == 35.1
    assert frm([29, 38], {"people": 102, "p25": 31.05}, None) == 31.1  # half away from zero, as Rust
    assert mod.ideal_of([30, 38], {"people": 4, "p25": 35.14}, None) is None  # too few recorded: unknown
    assert frm([30, 38], {"people": 76, "p25": 22.0}, None) == 30.0  # never under the bottom
    named = mod.ideal_of([40, 47], {"people": 9, "p25": 43.5}, {"floor": 43})
    assert named["from"] == 43.0 and named["codex"] and named["people"] == 9  # the named exception


def test_drop_sources_say_dungeon_and_levels():
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="PRIEST", level=32, side=1, race_id=7, professions={}, done=set(), zone=None)
    src = next(s for s in ref.data["sources"]["273034"] if s["kind"] == "drop")
    out = gearsources._source(ref, src, who, ref.item(273034))
    assert out["boss"] == "Arcane Anomaly" and out["zone"] == "City of Dalaran"
    assert out["instance"] == "dungeon" and out["levels"] == [28, 35] and out["dungeon"] is True


def test_chain_parts_tell_quests_with_one_title_apart():
    """The journal listed "The Missing Diplomat" four times in a row."""
    assert forever.quest(631)["part"] == [1, 3] and forever.quest(633)["part"] == [3, 3]
    assert forever.quest(1274)["part"] == [1, 17] and forever.quest(1242)["part"] == [3, 17]
    assert forever.quest(98245)["part"] is None
    rows = forever.name_quests([{"quest_id": 632, "name": None}, {"quest_id": 632, "name": "Renamed by hand"}])
    assert rows[0]["part"] == [2, 3] and "part" not in rows[1], "a part only for forever-db's own title"


def test_a_dungeons_quests_found_under_either_of_its_ids():
    """Razorfen Kraul is 491 as an instance and 1717 as its quests' zone
    (Gnomeregan 721/133, Uldaman 1337/1517, Zul'Farrak 1176/978): matching
    the instance ID alone found none of their quests (2026-11-19)."""
    assert forever.dungeon_area(1717) == "491" and forever.dungeon_area(491) == "491"
    assert forever.dungeon_area(133) == "721" and forever.dungeon_area(1517) == "1337"
    assert forever.dungeon_area(11) is None  # Wetlands, no dungeon
    assert forever.quest_dungeon(1101) == 491  # The Crone of the Kraul
    assert forever.quest_dungeon(2841) == 721  # Rig Wars


def test_factions_carry_their_side_from_the_client_table():
    """Each reputation's side from Faction's parents (Alliance Forces and Horde
    Forces for the battleground ones); a neutral town has none."""
    assert forever.faction(2799) == {"name": "Theramore Expeditionary Force", "side": "Alliance"}
    assert forever.faction(2798) == {"name": "Darkspear Raiders", "side": "Horde"}
    assert forever.faction(509)["side"] == "Alliance" and forever.faction(510)["side"] == "Horde"
    assert forever.faction(72)["side"] == "Alliance"  # Stormwind, under Alliance
    assert forever.faction(21) == {"name": "Booty Bay"} and "side" not in forever.faction(470)
    assert forever.faction(None) is None and forever.faction(999999) is None


def test_forevers_new_zones_and_dungeons_have_names():
    """Forever adds zones and dungeons faster than forever-db is published:
    the areas come from the newest client build we know, every zone and
    every Group Finder instance, named by a quest yet or not."""
    assert forever.area(16591) == {"name": "Riverglades"}
    drowned = forever.area(16550)
    assert {k: drowned[k] for k in ("name", "instance", "map")} == {
        "name": "The Drowned City", "instance": "dungeon", "map": 2970}
    assert len(drowned["levels"]) == 2  # the KB's curated range (tests/plan/test_dungeonview.py)
    assert forever.area_of_map(2970) == 16550 and forever.area_id("The Drowned City") == 16550
    assert forever.area(16842)["name"] == "Krol'dok Stronghold" and len(forever.area(16620)["levels"]) == 2
    # An event's instanced copy of a zone never takes the zone's name.
    assert forever.area_id("Deadwind Pass") == 41 and forever.area_id("Stranglethorn Vale") == 33
    assert forever.area_of_map(109) == 1417, "Sunken Temple keeps the area its quests name"
    assert forever.ui_map(2548) == "Riverglades" and forever.ui_map(1434) == "Stranglethorn Vale"
    assert forever.ui_map(None) is None and forever.ui_map(999999) is None


def test_every_zone_our_data_names_has_a_name():
    """The check that fails when a quest, a giver or a dungeon in the bundled
    data points at a zone no table names (it used to read "Quests in an
    unknown zone" on the gear page)."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "data"
    ref = forever.data()
    bad = sorted({v[3] for v in ref["quests"].values() if v[3] and not forever.area(v[3])})
    assert not bad, f"forever-db zones with no name: {bad}"
    fdb = json.loads((root / "foreverdb" / "item-sources.json").read_text(encoding="utf-8"))
    no_zone = sorted({s["quest"] for e in fdb["items"].values() for s in e.get("sources") or []
                      if s.get("kind") == "quest"
                      and not ((forever.quest(s["quest"]) or {}).get("zone")
                               or forever.ui_map((s.get("giver") or {}).get("map")))
                      and (s.get("giver") or {}).get("map")})
    assert not no_zone, f"ForeverDB quests whose giver's map has no name: {no_zone}"
    no_inst = sorted(k for k in fdb["instances"] if not forever.area_of_map(k))
    assert not no_inst, f"ForeverDB instances with no area: {no_inst}"
    dq = json.loads((root / "dungeons" / "quests.json").read_text(encoding="utf-8"))["dungeons"]
    no_area = sorted(f"{m} {d['name']}" for m, d in dq.items() if not forever.area(d.get("area")))
    assert not no_area, f"dungeons with no area: {no_area}"


def test_the_reference_is_at_its_pins():
    """forever-db at its own release pin and the client tables at the build
    the watch knows, not Polestar's bundled copy: the file says which, and
    they are the pins (a rerun at the pins gives the same bytes:
    route-reference.yml). Every area and every instance map is there,
    named by a quest yet or not."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "tools" / "forever_reference" / "upstream.py"
    spec = importlib.util.spec_from_file_location("forever_upstream", path)
    up = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(up)
    ref = forever.data()
    src = ref["source"]
    assert up.pinned() == {"forever_db": src["forever_db"]["version"], "client_build": src["client_tables"]["build"]}
    assert len(ref["areas"]) > 1000
    # Instance maps by their own area: Riverglades' neighbours and the
    # dungeons no quest names (Blackmaw Hold, Map 2974), Deadmines by its
    # own area, not the Westfall area the client also puts on its map.
    assert forever.area_of_map(2974) == 16554 and forever.area_of_map(36) == 1581
    assert ref["maps"]["2970"] == {"name": "The Drowned City", "type": "dungeon", "area": 16550}


def test_a_quest_forever_db_lacks_is_zoned_where_its_giver_stands():
    """Saving Sunnyglade (94877) and The Saltseer Captain (95791) came after
    forever-db 2026.11.1 (Polestar v0.4.2.2's copy), and the gear page
    grouped them under "an unknown zone". forever-db zones the first in
    Riverglades; the second is The Drowned City's (forever-db 2026.12.1
    zones it there, 2026.11.2 gave it no zone and its boss put it there),
    never Booty Bay where ForeverDB.net placed its giver."""
    r = gearrefdata.reference()
    assert r.available, r.why
    qs = r.data["quests"]
    assert qs["94877"]["zone_name"] == "Riverglades"
    # Polestar v0.4.5.2 has the second in its own quest table, zoned by its giver (Stranglethorn Vale):
    # the dungeon still names it, and it stays a dungeon quest.
    assert qs["95791"]["zone_name"] == forever.quest_zone(95791, 1434) == "The Drowned City"
    assert qs["95791"]["dungeon"]


def test_a_quest_forever_db_zones_nowhere_takes_its_dungeon(monkeypatch):
    """The Drowned City (95775): with no zone of forever-db's (2026.11.2
    gave it none), Polestar's journal puts it in the dungeon, so the gear
    page and the plan say where it is done, and it counts as a dungeon
    quest. A quest forever-db doesn't have is zoned by its giver's map."""
    assert forever.quest_dungeon(95775) == 16550
    assert forever.quest_zone(95775) == "The Drowned City"
    assert forever.quest_zone(631) == "Wetlands", "forever-db's zone first"
    real = forever.quest
    monkeypatch.setattr(forever, "quest", lambda q: {**(real(q) or {}), "zone": None})
    assert forever.quest_zone(95775) == "The Drowned City", "else its dungeon"
    monkeypatch.setattr(forever, "quest", lambda q: None)
    monkeypatch.setattr(forever, "quest_dungeon", lambda q: None)
    assert forever.quest_zone(94877, 2548) == "Riverglades", "else the giver's map"
    assert forever.quest_zone(9999999) is None


def test_a_quest_that_kills_a_dungeon_boss_is_the_dungeons():
    """tools/dungeon_quests/export.py `boss`: The Saltseer Captain (95791,
    handed in at Booty Bay) kills Captain Dreadrise (260042), and The Only
    Good Brinescale... (95776) kills Var'Taka (258924): encounters of The
    Drowned City in the client's DungeonEncounter, so both quests are the
    dungeon's."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert {"Captain Dreadrise", "Var'Taka"} <= set(forever.area(16550)["bosses"])
    got = json.loads((root / "data" / "dungeons" / "quests.json").read_text())["quests"]
    for q in ("95791", "95776"):
        assert [2970, ["boss"]] in [[m, [w for w in why if w == "boss"]] for m, why in got[q]], (q, got[q])


def test_reviewed_drops_have_no_farming_rate_and_quest_supplies_never_prove_a_hand_in():
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="WARRIOR", level=60, side=1, race_id=1, professions={}, done=set(), zone=None)
    for item, npc, expected in ((6593, 260809, "Wetlands"), (9428, 4844, "Badlands"), (14425, 7269, "Zul'Farrak")):
        raw = next(s for s in ref.data["sources"][str(item)] if s.get("npc") == npc)
        drop = gearsources._source(ref, raw, who, ref.item(item))
        assert drop["zone"] == expected and drop["chance_pct"] is None
        assert gearsources.source_effort(drop) == geartables.HARD and gearsources.action_source([drop], 60) is None
    assert ref.item(5387)["quest_supply"] == 993
    assert gearweights.usability(ref, ref.item(5387), who.cls, who.level, who)[:2] == (False, "quest supply")
    assert "5387" not in forever.data()["rewards"]
    assert not ref.data["sources"].get("5387")


def test_summoned_loot_only_counts_when_the_character_can_start_the_encounter():
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="SHAMAN", level=60, side=2, race_id=2, professions={}, done=set(), zone=None)
    for item, npc, supplies in ((13258, 10584, {12533, 12534}), (18760, 14516, {18746})):
        raw = next(s for s in ref.data["sources"][str(item)] if s.get("npc") == npc)
        who.bags = supplies - {min(supplies)}
        assert gearsources._source(ref, raw, who, ref.item(item)) is None
        who.bags = supplies
        drop = gearsources._source(ref, raw, who, ref.item(item))
        assert drop["npc_id"] == npc and drop["chance_pct"] is None
        assert drop["zone"] == ("Blackrock Spire: Lower" if npc == 10584 else "Scholomance")
        assert ("Tribute Pile" if npc == 10584 else "Divination Scryer") in gearbis.source_text(drop)
        assert gearsources.action_source([drop], 60) is None

    # Check the dungeon view's separate entry point with real bundled data.
    from dataclasses import replace

    only_band = replace(ref, data={**ref.data, "sources": {"18760": ref.data["sources"]["18760"]}})
    sheet = {"class": "SHAMAN", "faction": "Horde"}
    assert not geardungeons.instance_loot(only_band, sheet, level=60, held={"bank": [18746]})
    loot = geardungeons.instance_loot(only_band, sheet, level=60, held={"bags": [18746]})
    assert loot["2057"][0]["drops"][0]["npc_id"] == 14516
    assert "Divination Scryer" in loot["2057"][0]["drops"][0]["summon"]


def _in_krol(ref, who, raw, info):
    assert raw["zone_name"] == "Krol'dok Stronghold" and raw["npc_name"] == "Twilight Commander Zarmok"
    out = gearsources._source(ref, raw, who, info)
    assert out["instance"] == "dungeon" and not out.get("unplaced")
    assert out["levels"] == forever.area(forever.area_id("Krol'dok Stronghold"))["levels"]
    assert gearsources.source_effort(out) != geartables.LONG_SHOT
    assert "Twilight Commander Zarmok in Krol'dok Stronghold" in gearbis.source_text(out)


def test_krol_dok_drops_are_the_dungeons():
    """Shadecaster's Leggings, which the owner looted there on 2026-12-01, and
    Shadowlight Athame are the dungeon boss's drops, whichever way ForeverDB.net
    names him: an unnamed creature up to 2026-12-21, the dungeon's boss with
    his kills since 2026-12-24."""
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="PRIEST", level=46, side=1, race_id=1, professions={}, done=set(), zone=None)
    for item in (274999, 274998):
        raws = [s for s in ref.data["sources"][str(item)] if s["kind"] == "drop"]
        assert raws, item
        for raw in raws:
            _in_krol(ref, who, raw, ref.item(item))


def test_a_boss_placed_nowhere_takes_the_dungeon_its_encounter_list_names(monkeypatch):
    """A creature ForeverDB.net calls "NPC 258972" and nothing places (Krol'dok
    Stronghold's boss, up to its data of 2026-12-21) read as a long shot. The
    client's DungeonEncounter list names the boss, so the drop is the dungeon's."""
    monkeypatch.setattr(questwork, "creature", lambda npc: {"name": "Twilight Commander Zarmok"})
    ref = gearrefdata.reference()
    who = gearsources.Who(cls="PRIEST", level=46, side=1, race_id=1, professions={}, done=set(), zone=None)
    data = {"items": {"1": {"sources": [{"kind": "creature", "npc": 258972, "name": "NPC 258972", "label": "s"}]}}}
    out, _ = gearrefdata.foreverdb_sources({"1": {}}, {}, {}, data)
    (raw,) = out["1"]
    assert raw["npc"] == 258972
    _in_krol(ref, who, raw, ref.item(274999))


def test_encounter_area_is_one_instance_or_none():
    krol = forever.encounter_area("Twilight Commander Zarmok")
    assert forever.area(krol)["name"] == "Krol'dok Stronghold"
    assert forever.encounter_area("Viktor the Vile") is not None  # Ruins of Lordaeron, Forever's own
    assert forever.encounter_area("Hogger") is None  # an open-world creature
    assert forever.encounter_area(None) is None


def test_call_to_arms_weekends_come_from_the_clients_holidays_table(monkeypatch):
    """#593: the battleground weekends are the client's looping Holidays
    rows (7 days on, 14 off), decoded from the packed date and served as the
    week running today or the next one per battleground."""
    from tools.forever_reference.export import holidays, packed_date

    assert packed_date("439695872") == "2026-04-21T08:00" and packed_date("0") is None
    row = {"ID": "1840", "Looping": "1", "HolidayNameID": "462", "Duration_0": "168", "Duration_1": "336",
           "Date_0": "439695872"}
    other = {"ID": "1", "Looping": "0", "HolidayNameID": "1", "Duration_0": "168", "Date_0": "439695872"}
    got = holidays([row, other], [{"ID": "462", "Name_lang": "Call to Arms: Darkspear Islands"},
                                  {"ID": "1", "Name_lang": "Darkmoon Faire"}])
    assert got == {"1840": {"name": "Call to Arms: Darkspear Islands", "battleground": "Darkspear Islands",
                            "looping": True, "dates": ["2026-04-21T08:00"], "durations_h": [168, 336]}}
    monkeypatch.setattr(forever, "data", lambda: {"holidays": got})
    from datetime import date

    wk = {"battleground": "Darkspear Islands", "start": "2026-12-08", "end": "2026-12-15", "holiday": 1840}
    assert forever.call_to_arms(date(2026, 12, 7)) == [wk]  # 11 rotations of 21 days after 21 Apr
    assert forever.call_to_arms(date(2026, 12, 15)) == [wk]  # its last day still counts
    assert forever.call_to_arms(date(2026, 12, 16))[0]["start"] == "2026-12-29"
    assert forever.call_to_arms(date(2026, 4, 1))[0]["start"] == "2026-04-21"


def test_map_frames_and_creature_queries_share_the_bundled_documents(monkeypatch):
    from wowstats.kb import rules as kbrules

    reads = []

    def packaged():
        reads.append(True)
        return [{"kind": "npc", "id": "npc:7", "title": "Seven", "body": "Level 50, elite."}], {"ui_map": {2: (3, 5)}}

    monkeypatch.setattr(forever, "_game_lookups", None)
    monkeypatch.setattr(kbrules, "packaged", packaged)
    assert forever.game_lookups().map_sizes == {2: (3, 5)}
    assert forever.npc_name(7) == "Seven" and forever.npc_rank(7) == ("50", "elite")
    assert forever.item_starters(42) == [] and forever.npc_id("Seven") == 7
    assert len(reads) == 1
