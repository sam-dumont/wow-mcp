from tests.test_fight_detail import CHAR, T0, creature, fight, rec
from wow_forever_coach import forever, insights
from wow_forever_coach.analysis import copies, pages, prep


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


def test_a_swarm_of_one_creature_kind_counts_each_attacker():
    """The eval of 2026-12-09: an Uldaman death to 11 scorpids of two kinds read as 2 attackers, distinct ids."""
    pack = [4802] * 6 + [4803] * 5
    mobs = [creature(i, 1000, level=40, name=forever.npc_name(i) or "Unknown", damage_to_me=45) for i in pack]
    mobs.append(creature(4805, 1000, level=40, name="Unknown", damage_to_me=0))  # seen, never hit the player
    last = {"kind": "creature", "npc": 4802, "name": mobs[0]["name"]}
    rows = [rec(0, "session", 0, level=40, zone="Darkshore"),
            fight(100, mobs, deaths=[{"s": 15, "last": last, "taken": [{**last, "damage": 45}]}]),
            rec(117, "death", 100, zone="Darkshore")]
    db = prep.build(rows, CHAR)
    assert db.execute("SELECT attackers FROM death_fights").fetchall() == [(11,)]


def test_the_deaths_tool_decodes_each_death_from_the_combat_log():
    """deaths.recent carried the Recorder's raw tab-separated line (`record`): no killer, level or pack size."""
    from wow_forever_coach.mcp import tools as T

    rows = dungeon_records()
    ask = pages.asker(CHAR, copies.build(rows, CHAR))
    deaths = [{"_time": r["_time"], "zone": r.get("zone"),
               "_msg": "raw"} for r in rows if r.get("kind") == "death"]
    logged = T.death_details(ask, deaths)
    lines = [T.death_line(d, {}, logged) for d in deaths]
    assert [x["attackers"] for x in lines] == [5, 4, 3]
    assert lines[0]["killer"]["name"] == forever.npc_name(4802) and lines[1]["boss"] == "Ghamoo-ra"
    assert all("record" not in x for x in lines)
    assert T.death_line({"_time": "2026-01-01T00:00:00Z"}, {}, logged)["killer"] is None


def test_gear_says_an_item_the_character_just_sold():
    """The eval of 2026-12-09: gear named Robes of Insight the chest BiS ("91% -> 100%") a day after the
    character sold it for 39g 43s (ForeverDB's mail ledger). The item now says the sale wherever it shows."""
    from datetime import UTC, datetime, timedelta

    from wow_forever_coach.mcp import reads
    from wow_forever_coach.mcp import tools as T

    when = datetime.now(UTC) - timedelta(days=1)
    t = when.isoformat().replace("+00:00", "Z")
    rows = [rec(0, "session", 0, level=51),
            {"_time": t, "char": CHAR, "feed": "wow-gold", "kind": "auction", "source_id": "auction:1",
             "outcome": "sale", "item_id": "9999001", "item_name": "Robe of Fixtures", "qty": "1",
             "price_copper": "394300", "cut_copper": "19715", "deposit_copper": "0"},
            # As the real ledger mails it: the name, no id.
            {"_time": t, "char": CHAR, "feed": "wow-gold", "kind": "auction", "source_id": "auction:2",
             "outcome": "sale", "item_name": "Robes of Insight", "qty": "1",
             "price_copper": "394300", "cut_copper": "19715", "deposit_copper": "7539"}]
    cp = copies.build(rows, CHAR)
    m = T.Metrics(cp.layer, cp.ro, cp)
    import pytest

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(reads, "metrics", lambda ctx, char: m)
        sold = T.recent_sales(None, CHAR)
    assert sold[9999001]["copper"] == 394300 and sold[9999001]["day"] == when.astimezone(prep.TZ).date().isoformat()
    out = T.mark_sold({"char": CHAR, "slots": [{"slot": "Chest", "bis": {"item": "Robe of Fixtures",
                                                                         "item_id": 9999001}}]}, sold)
    assert out["slots"][0]["bis"]["you_sold"].startswith("you sold it on ") and "39g 43s" in \
        out["slots"][0]["bis"]["you_sold"]
    assert out["sold_recently"]["items"][0]["item_id"] == 9999001
    named = T.mark_sold({"char": CHAR, "options": [{"item": "Robes of Insight", "item_id": 9999002}]}, sold)
    assert "39g 43s" in named["options"][0]["you_sold"]


def test_a_creature_seen_but_never_hitting_is_no_attacker_in_any_tool():
    """The eval of 2026-12-09: deaths said 3 attackers and sanity_check 4 for one death, because sanity_check (and
    the layer's death_attackers) took the larger of the Recorder's hostiles seen in 15 s and the combat log's
    hitters. One rule (insights.death_attackers): the combat log's count when it has the fight."""
    mobs = [creature(4802, 1000, level=40, damage_to_me=45), creature(4803, 1000, level=40, damage_to_me=45),
            creature(4805, 1000, level=40, damage_to_me=0)]
    last = {"kind": "creature", "npc": 4802, "name": "Fixture 4802"}
    seen = [rec(110 + i, "unit", 10 + i, npc_id=n, level=40, reaction="h") for i, n in enumerate((4802, 4803, 4805,
                                                                                                    4806))]
    death = rec(117, "death", 100, zone="Darkshore")
    rows = [rec(0, "session", 0, level=40, zone="Darkshore"),
            fight(100, mobs, deaths=[{"s": 15, "last": last, "taken": [{**last, "damage": 45}]}]), *seen, death]
    ask = pages.asker(CHAR, copies.build(rows, CHAR))
    ds = insights.deaths(lambda query: [death] if "kind:=death" in query else seen, "", ask)
    assert [d["attackers"] for d in ds] == [2]  # sanity_check's read: the log's two hitters, not the four seen
    by = ask(metrics=["deaths"], group_by=["attackers"], where=[{"dimension": "kind", "op": "=", "value": "death"}])
    assert [r["attackers"] for r in by] == [2]  # the layer's deaths by attackers: the same count
    # No combat log for the death: the Recorder's hostiles seen are all there is.
    assert insights.death_attackers(4, None) == 4 and insights.death_attackers(4, {"attackers": 2}) == 2
