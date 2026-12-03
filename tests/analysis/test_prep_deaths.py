from tests.test_fight_detail import CHAR, T0, creature, fight, rec
from wowstats import forever, insights
from wowstats.analysis import copies, pages, prep


def dungeon_records():
    rows = [rec(0, "session", 0, level=30, zone="Blackfathom Deeps")]
    for t, pack in [(100, [4802, 4803, 4805, 4823, 4798]), (200, [4802, 4887, 4803, 4823]),
                    (300, [99999999, 4802, 4805])]:
        mobs = [creature(i, 1000, level=32, name=forever.npc_name(i) or "Unknown",
                         damage_to_me=45) for i in pack]
        last = {"kind": "creature", "npc": pack[0], "name": mobs[0]["name"]}
        rows.extend([fight(t, mobs, deaths=[{"s": 15, "last": last, "taken": [{**last, "damage": 45}]}]),
                     rec(t + 17, "death", t, zone="Blackfathom Deeps")])
    return rows


def test_a_dungeon_death_gets_the_combat_logs_killer_and_its_fight():
    rows = dungeon_records()
    cp = copies.build(rows, CHAR)
    ask = pages.asker(CHAR, cp)
    ds = insights.deaths(lambda query: [r for r in rows if r.get("kind") == "death"] if "kind:=death" in query
                         else [], "", ask)
    assert [d["fight"]["kind"] for d in ds] == ["trash", "boss", "unknown"]
    assert [d["attackers"] for d in ds] == [5, 4, 3]
    assert ds[1]["fight"]["boss"] == {"npc_id": 4887, "name": "Ghamoo-ra"}
    assert ds[1]["killer"]["npc_id"] == 4802 and not ds[1]["killer"]["likely"]
    assert ds[1]["killer"]["how"] == "the combat log's last hit" and ds[1]["level_gap"] == 2
    counts = ask(metrics=["cl_deaths"], group_by=["death_t", "cl_t", "attackers_10s"])
    assert len(counts) == 3 and all(c["death_t"] - c["cl_t"] == 2 and c["attackers_10s"] == 1 for c in counts)


def test_the_nearest_record_gets_the_log_row_and_an_outdoor_death_has_no_pack():
    session, log, death = dungeon_records()[:3]
    db = prep.build([{**session, "zone": "Darkshore"}, log, {**death, "zone": "Darkshore"}, rec(120, "death", 99),
                     rec(500, "death", 101)], CHAR)
    assert db.execute("SELECT rec_t, cl_t, dungeon_area, fight_kind FROM death_fights").fetchall() == [
        (T0 + 117, T0 + 115, None, None)]
    keep = insights.fight_before({**death, "npc_id": "4823", "npc_level": "28"}, [], 30,
                                 {"last_kind": "creature", "last_npc_id": 4802, "last_level": 32})
    assert keep["killer"]["npc_id"] == 4823 and keep["level_gap"] == -2


def test_a_death_with_no_combat_log_has_no_match():
    db = prep.build([rec(0, "session", 0, level=30), rec(100, "death", 1, zone="Blackfathom Deeps")], CHAR)
    assert db.execute("SELECT * FROM death_fights").fetchall() == []
