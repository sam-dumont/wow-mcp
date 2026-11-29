"""All gear consumers use the same quest and equip restrictions."""

from wowstats import dungeonquests, forever, gear, insights, quests


def test_supplementary_quest_restrictions_are_only_shipped_for_consumers():
    ref = forever.data()
    gear_ids = set(ref["quest_gates"])
    dungeon_ids = set(dungeonquests.data()["quest_gates"])
    assert gear_ids and gear_ids <= gear.reference().data["quests"].keys()
    dungeon = dungeonquests.data()["quests"].keys()
    prereqs = {str(p) for q in dungeon for group in ref["pre"].get(q, []) for p in group}
    assert dungeon_ids and dungeon_ids <= dungeon | prereqs
    assert gear_ids.isdisjoint(dungeon_ids)
    assert (gear_ids | dungeon_ids).isdisjoint(ref["gear_quests"])


def test_all_sourced_quests_preserve_known_requirements():
    ref = gear.reference()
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
    ref = gear.reference()
    for side, own, other in (("Horde", 1048, 6), ("Alliance", 6, 1048)):
        sheet = {"class": "PRIEST", "race": "Skyborne", "faction": side}
        who = gear._context(ref, sheet, 60, None, None, "shadow", None).who

        def source(qid):
            return gear._source(ref, {"kind": "quest", "quest": qid}, who, {})

        assert source(own) and not source(other)
        assert bool(source(95063)) == (side == "Horde")
        assert not source(1792)  # Whirlwind Weapon is Warrior-only
        assert source(338)  # The Green Hills of Stranglethorn
        if side == "Alliance":
            assert gear._source_level(source(971)) == 18


def test_wolfsbane_keeps_its_confirmed_quest_and_drops_the_unidentified_chain():
    ref = gear.reference()
    sources = ref.data["sources"]["267369"]
    assert {s["quest"] for s in sources if s["kind"] == "quest"} == {95140}
    assert "0" not in ref.data["quests"]
    for side, race in (("Alliance", "Human"), ("Horde", "Undead")):
        sheet = {"class": "PALADIN", "race": race, "faction": side}
        who = gear._context(ref, sheet, 30, None, None, "holy", None).who
        assert any(gear._source(ref, s, who, ref.item(267369)) for s in sources) == (side == "Horde")


def test_placeholder_and_withdrawn_quests_offer_no_gear_or_completion_credit():
    ref = gear.reference()
    withdrawn = ref.data["quests"]["88758"]  # The historical Codex record keeps its Alliance race mask.
    assert (withdrawn["side"], withdrawn["race"]) == (1, 4294967373)
    assert ref.data["quests"]["5532"]["name"].startswith("<NYI>")
    for iid, qid in ((13812, 5532), (281258, 88758)):
        assert all(s.get("quest") != qid for s in ref.data["sources"].get(str(iid), []))
    assert quests.with_battlenet({}, [13812, 281258]) == {}
    a = gear.advise(ref, {"class": "PRIEST", "race": "Human", "faction": "Alliance"},
                    level=53, spec="holy", every=True)
    assert not {13812, 281258}.intersection(u["item_id"] for u in a["upgrades_all"])


def test_heroes_of_old_keeps_its_prerequisite_and_the_trinkets_equip_level():
    ref = gear.reference()
    assert forever.quest(2701)["min_level"] == 45
    assert quests.with_battlenet({}, [10659]) == {2701: "battlenet", 2702: "inferred"}
    for level in (50, 52):
        a = gear.advise(ref, {"class": "PRIEST", "race": "Human", "faction": "Alliance"},
                        level=level, spec="holy", every=True)
        shard = next(u for u in a["upgrades_all"] if u["item_id"] == 10659)
        source = next(s for s in shard["sources"] if s.get("quest_id") == 2701)
        assert (source["req_level"], source["work"]["chain"]["next"]["quest_id"]) == (45, 2702)
        assert shard["level"] == 52 and shard["now"] == (level >= 52)


def test_item_side_applies_to_held_and_full_advice():
    iid = 272603  # Premier High Warlord's War Staff, an unsided vendor
    ref = gear.reference()
    for side in ("Alliance", "Horde", None):
        sheet = {"class": "PRIEST", "race": "Skyborne", "faction": side}
        for held in (None, {"bags": [iid]}):
            a = gear.advise(ref, sheet, level=60, spec="shadow", pvp=True, every=True, held=held)
            all_ids = {u["item_id"] for u in a["upgrades_all"]}
            assert (iid in all_ids) == (side == "Horde")
            if side == "Alliance":
                assert all(u["item_id"] != iid for u, s in insights.in_reach(a, 60))


def test_flying_tiger_goggles_require_engineering_on_every_route():
    iid = 4368
    ref = gear.reference()
    item = ref.item(iid)
    assert (item["required_skill"], item["required_skill_rank"]) == (202, 100)
    assert (ref.item(10504)["required_skill"], ref.item(10504)["required_skill_rank"]) == (202, 245)
    market = {"items": {iid: {"price_copper": 50, "seen_days_ago": 0}}}
    sheet = {"class": "PRIEST", "race": "Human", "faction": "Alliance"}
    for prof in (None, [], [{"skill_id": 202, "rank": 99}], [{"name": "Engineering", "rank": 100}]):
        for held in (None, {"bags": [iid]}, {"bank": [iid]}):
            a = gear.advise(ref, {**sheet, "professions": prof}, level=46, spec="shadow",
                            held=held, market=market, every=True)
            assert any(u["item_id"] == iid for u in a["upgrades_all"]) == bool(prof and prof[0]["rank"] == 100)


def test_a_quest_given_in_town_for_a_dungeon_is_a_dungeon_quest():
    """Answer review 29 Nov (R11): Vine Pruner's Cloak read as a cheap
    hand-in in Stormwind ("bring Fel Infused Blossom", in_current_zone),
    while the blossom is in City of Dalaran. ForeverDB's quest table zones
    A Green Sample by its giver and doesn't flag it; the game's dungeon
    quest catalogue places it in City of Dalaran."""
    ref = gear.reference()
    sheet = {"class": "PRIEST", "race": "Human", "faction": "Alliance"}
    who = gear._context(ref, sheet, 46, None, None, "shadow", None).who
    src = gear._source(ref, {"kind": "quest", "quest": 92456}, who, {})
    assert src["dungeon"] and src["work"]["dungeon"] == "City of Dalaran"
    assert "a dungeon quest: City of Dalaran" in src["work_says"]
    assert src["work_effort"] >= gear.EFFORT.index("some effort")


def test_a_drop_with_no_known_rate_is_a_fact_never_advice():
    """The owner, V392b: "Make it unknown but it should be gated anyway".
    Robe of the Magi (1716) beats every chest a level-35 holy priest can get
    from a known rate, but no source has its rate: it is the slot's best
    possible with effort unknown, never an upgrade, and the advice picks the
    best known chest."""
    ref = gear.reference()
    a = gear.advise(ref, {"class": "PRIEST", "race": "Human", "faction": "Alliance"},
                    level=35, spec="holy", every=True)
    assert 1716 not in {u["item_id"] for u in a["upgrades_all"] + a["upgrades"]}
    chest = next(s for s in a["slots"] if s["slot_name"] == "Chest")
    assert chest["bis_unknown"]["item_id"] == 1716 and chest["bis_unknown"]["effort"] == "unknown"
    assert chest["bis_unknown"]["sources"][0]["effort_basis"] == "drop rate unknown: no kills counted"
    assert chest["bis"]["item_id"] != 1716 and chest["bis"]["effort"] in gear.EFFORT
    assert chest["bis_unknown"]["score"] > chest["bis"]["score"]


def test_a_dungeon_drop_with_no_known_rate_counts_in_no_gain():
    from wowstats.plan import dungeonview

    drop = {"boss": "Boss", "npc_id": 1, "chance_pct": None, "kills": 3}
    inp = {"level": 30, "owned": {}, "upgrades": [], "dungeon_loot": {"1": [
        {"item_id": 10, "name": "Unknown", "gain": 9.0, "level": 30, "drops": [drop]},
        {"item_id": 11, "name": "Known", "gain": 2.0, "level": 30, "drops": [{**drop, "chance_pct": 12.0}]}]}}
    facts: list = []
    drops = dungeonview.drops_for(inp, "1", 35, None, facts)
    assert [d["item_id"] for d in drops] == [11]
    assert [(f["item_id"], f["effort"], f["why"]) for f in facts] == [
        (10, "unknown", "drop rate unknown: 3 kills counted, under the 5-kill floor")]
