"""All gear consumers use the same quest and equip restrictions."""

from wow_forever_coach import dungeonquests, forever, insights, quests
from wow_forever_coach.gear import advice as gearadvice
from wow_forever_coach.gear import bis as gearbis
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import rows as gearrows
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables


def test_supplementary_quest_restrictions_are_only_shipped_for_consumers():
    ref = forever.data()
    gear_ids = set(ref["quest_gates"])
    dungeon_ids = set(dungeonquests.data()["quest_gates"])
    assert gear_ids and gear_ids <= gearrefdata.reference().data["quests"].keys()
    dungeon = dungeonquests.data()["quests"].keys()
    prereqs = {str(p) for q in dungeon for group in ref["pre"].get(q, []) for p in group}
    assert dungeon_ids and dungeon_ids <= dungeon | prereqs
    assert gear_ids.isdisjoint(dungeon_ids)
    assert (gear_ids | dungeon_ids).isdisjoint(ref["gear_quests"])


def test_all_sourced_quests_preserve_known_requirements():
    ref = gearrefdata.reference()
    for qid, quest in ref.data["quests"].items():
        source = forever.quest(qid)
        if not source:
            continue
        side, race, cls = forever.quest_gates(qid)
        if side in (1, 2):
            assert quest["side"] == side, qid
        if race:
            assert quest["race"] == race, qid
        if cls:
            assert quest["class"] == cls, qid
        if source["min_level"]:
            assert quest["req"] == source["min_level"], qid


def test_shared_class_and_side_specific_quests():
    ref = gearrefdata.reference()
    for side, own, other in (("Horde", 1048, 6), ("Alliance", 6, 1048)):
        sheet = {"class": "PRIEST", "race": "Skyborne", "faction": side}
        who = gearadvice._context(ref, sheet, 60, None, None, "shadow", None).who

        def source(qid):
            return gearsources._source(ref, {"kind": "quest", "quest": qid}, who, {})

        assert source(own) and not source(other)
        assert bool(source(95063)) == (side == "Horde")
        assert not source(1792)  # Whirlwind Weapon is Warrior-only
        assert source(338)  # The Green Hills of Stranglethorn
        if side == "Alliance":
            assert gearsources._source_level(source(971)) == 18


def test_wolfsbane_keeps_its_confirmed_quest_and_drops_the_unidentified_chain():
    ref = gearrefdata.reference()
    sources = ref.data["sources"]["267369"]
    assert {s["quest"] for s in sources if s["kind"] == "quest"} == {95140}
    assert "0" not in ref.data["quests"]
    for side, race in (("Alliance", "Human"), ("Horde", "Undead")):
        sheet = {"class": "PALADIN", "race": race, "faction": side}
        who = gearadvice._context(ref, sheet, 30, None, None, "holy", None).who
        assert any(gearsources._source(ref, s, who, ref.item(267369)) for s in sources) == (side == "Horde")


def test_placeholder_and_withdrawn_quests_offer_no_gear_or_completion_credit():
    ref = gearrefdata.reference()
    # Sentiments of the Lost (88758): the historical Codex record kept its Alliance race mask; Polestar
    # v0.4.5.2's Codex drops the quest. Either way it gives nothing and credits nothing.
    withdrawn = ref.data["quests"].get("88758")
    assert withdrawn is None or (withdrawn["side"], withdrawn["race"]) == (1, 4294967373)
    assert ref.data["quests"]["5532"]["name"].startswith("<NYI>")
    for iid, qid in ((13812, 5532), (281258, 88758)):
        assert all(s.get("quest") != qid for s in ref.data["sources"].get(str(iid), []))
    assert quests.with_battlenet({}, [13812, 281258]) == {}
    a = gearadvice.advise(ref, {"class": "PRIEST", "race": "Human", "faction": "Alliance"},
                          level=53, spec="holy", every=True)
    assert not {13812, 281258}.intersection(u["item_id"] for u in a["upgrades_all"])


def test_heroes_of_old_keeps_its_prerequisite_and_the_trinkets_equip_level():
    ref = gearrefdata.reference()
    assert forever.quest(2701)["min_level"] == 45
    assert quests.with_battlenet({}, [10659]) == {2701: "battlenet", 2702: "inferred"}
    for level in (50, 52):
        a = gearadvice.advise(ref, {"class": "PRIEST", "race": "Human", "faction": "Alliance"},
                              level=level, spec="holy", every=True)
        shard = next(u for u in a["upgrades_all"] if u["item_id"] == 10659)
        source = next(s for s in shard["sources"] if s.get("quest_id") == 2701)
        assert (source["req_level"], source["work"]["chain"]["next"]["quest_id"]) == (45, 2702)
        assert shard["level"] == 52 and shard["now"] == (level >= 52)


def test_item_side_applies_to_held_and_full_advice():
    iid = 272603  # Premier High Warlord's War Staff, an unsided vendor
    ref = gearrefdata.reference()
    for side in ("Alliance", "Horde", None):
        sheet = {"class": "PRIEST", "race": "Skyborne", "faction": side}
        for held in (None, {"bags": [iid]}):
            a = gearadvice.advise(ref, sheet, level=60, spec="shadow", pvp=True, every=True, held=held)
            all_ids = {u["item_id"] for u in a["upgrades_all"]}
            assert (iid in all_ids) == (side == "Horde")
            if side == "Alliance":
                assert all(u["item_id"] != iid for u, s in insights.in_reach(a, 60))


def test_flying_tiger_goggles_require_engineering_on_every_route():
    iid = 4368
    ref = gearrefdata.reference()
    item = ref.item(iid)
    assert (item["required_skill"], item["required_skill_rank"]) == (202, 100)
    assert (ref.item(10504)["required_skill"], ref.item(10504)["required_skill_rank"]) == (202, 245)
    market = {"items": {iid: {"price_copper": 50, "seen_days_ago": 0}}}
    sheet = {"class": "PRIEST", "race": "Human", "faction": "Alliance"}
    for prof in (None, [], [{"skill_id": 202, "rank": 99}], [{"name": "Engineering", "rank": 100}]):
        for held in (None, {"bags": [iid]}, {"bank": [iid]}):
            a = gearadvice.advise(ref, {**sheet, "professions": prof}, level=46, spec="shadow",
                                  held=held, market=market, every=True)
            assert any(u["item_id"] == iid for u in a["upgrades_all"]) == bool(prof and prof[0]["rank"] == 100)


def test_a_client_reputation_gate_makes_a_bare_vendor_its_quartermaster():
    """ForeverDB lists battleground and Darkspear gear as a bare vendor; the
    client's ItemSparse gate (game-items `rep`) adds the reputation, so an
    unknown standing is a gate, never an immediate buy (2026-12-07)."""
    ref = gearrefdata.reference()
    gated = [iid for iid, e in ref.data["items"].items() if e.get("rep") and e["rep"][0]
             and any(s.get("kind") == "vendor" for s in ref.data["sources"].get(iid, ()))]
    assert gated
    for iid in gated[:50]:
        fid, std = ref.data["items"][iid]["rep"]
        rep = [s for s in ref.data["sources"][iid] if s["kind"] == "reputation" and s["faction"] == fid]
        assert rep and rep[0]["standing"] == geartables.STANDING_NAMES[std + 1], iid
    iid = gated[0]
    row = {"now": True, "level": 1, "sources": [
        {"kind": "vendor", "price_copper": 1}, {"kind": "reputation", "met": None}]}
    assert gearrows.acquisition(row, 60, money=10**9) == {"kind": "plan", "immediate": False}, iid


def test_warsong_gate_follows_the_side_and_pvp_vendor_without_rank_is_gated():
    info = {"rep": [0, 5], "side": 2}
    out = gearrefdata.client_gates(info, [{"kind": "vendor", "npc": 1, "side": "Horde"}])
    assert [s["faction"] for s in out if s["kind"] == "reputation"] == [gearrefdata.WSG_REPUTATION[2]]
    assert out[0]["reputation"] == gearrefdata.WSG_REPUTATION[2]
    both = gearrefdata.client_gates({"rep": [0, 5]}, [{"kind": "vendor", "npc": 1}])
    assert {s["side"] for s in both if s["kind"] == "reputation"} == {"Alliance", "Horde"}
    vendor = next(iter(gearrefdata._rule_value(geartables.PVP_RULE)["vendors"]))
    ranked = gearrefdata.client_gates({}, [{"kind": "vendor", "npc": int(vendor)}])
    pvp = [s for s in ranked if s["kind"] == "pvp"]
    assert pvp == [{"via": "client", "kind": "pvp", "rank": None}]
    assert "isn't in the data" in gearbis.source_text({**pvp[0], "met": None})
    assert gearrefdata.client_gates({"pvp_rank": 3}, [{"kind": "vendor", "npc": 1}])[-1]["rank"] == 3
    assert gearrefdata.client_gates({"rep": [0, 5]}, [{"kind": "quest", "quest": 1}]) == [{"kind": "quest", "quest": 1}]


def test_a_classic_reputation_sides_a_vendor_that_has_no_side():
    """Don Julio's Band: Stormpike (Classic data, k) at an Alliance
    quartermaster ForeverDB gives no side: the reputation's side holds."""
    alliance = next(k for k, f in forever.data()["factions"].items() if f.get("side") == "Alliance")
    data = {"items": {"1": {"sources": [{"kind": "vendor", "npc": 5, "label": "s"},
                                        {"kind": "reputation", "faction": int(alliance), "standing": "Exalted",
                                         "label": "k"}]}}, "npcs": {}}
    out, _ = gearrefdata.foreverdb_sources({"1": {}}, {}, {}, data)
    assert {s["side"] for s in out["1"]} == {"Alliance"}
    data["items"]["1"]["sources"][0]["side"] = "Horde"  # a vendor side of its own stays (Rune of Duty)
    out, _ = gearrefdata.foreverdb_sources({"1": {}}, {}, {}, data)
    assert out["1"][0]["side"] == "Horde"


def test_a_craft_that_cannot_be_made_is_not_within_reach():
    gated = {"recipe": {"selected": {"kind": "reputation_vendor", "reputation": {"faction_id": 59}}}}
    bis = {"item_id": 1, "name": "x", "effort": "some", "acquisition": {"kind": "plan", "immediate": False},
           "sources": [{"kind": "craft", "can_make": False, "plan": gated}]}
    pick = {"item_id": 1, "name": "x"}
    assert gearbis.pair_why(bis, pick, 60)["within_reach"] is False
    bis["sources"][0]["plan"] = {"recipe": {"selected": {"kind": "trainer"}}}
    assert gearbis.pair_why(bis, pick, 60)["within_reach"] is True
