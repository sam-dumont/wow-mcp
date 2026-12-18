"""What makes one fight comparable with another (owner, 2026-11-30: "pulling
3 vs 1 is not the same", "don't forget to have some kind of ratio (levels
below / above)"): the prepared columns of a fight's context, the mix of a
set of fights and the matched comparison (wow_forever_coach.fightmix). Real-shaped
wow-fight rows as the shipper sends them; every name and number made up.
"""

from __future__ import annotations

from tests.test_fight_detail import CHAR, creature, fight, rec
from wow_forever_coach import fightmix
from wow_forever_coach.analysis import prep

STATE = {"hp_start": 2000, "hp_start_max": 2368, "start_s": -1.5, "hp_end": 1500, "hp_end_max": 2368,
         "end_s": 19.0}


def cols(db, table, where="1 = 1"):
    cur = db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY 1")
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def test_the_players_state_at_the_pull_and_the_end_per_power_type():
    """A rage, an energy and a mana fight: each power reads as its own type,
    never as mana and never as unknown or 0 when the line stated it."""
    rows = [rec(0, "session", 0, level=32), rec(1, "group", 1, size=0),
            fight(100, [creature(501, 1000, level=32)], **STATE, power_type="rage", power_start=12,
                  power_start_max=100, power_type_end="rage", power_end=40, power_end_max=100),
            fight(200, [creature(502, 1000, level=32)], **STATE, power_type="energy", power_start=100,
                  power_start_max=100, power2_type="combo_points", power2_start=0, power2_end=3, power2_max=5,
                  finishers=2, finisher_points=8),
            fight(300, [creature(503, 1000, level=32)], **STATE, power_type="mana", power_start=900,
                  power_start_max=1000, power_type_end="mana", power_end=300, power_end_max=1000)]
    got = cols(prep.build(rows, CHAR, None), "fights")
    assert [(f["power_type"], f["power_start"], f["power_start_pct"]) for f in got] == [
        ("rage", 12, 12.0), ("energy", 100, 100.0), ("mana", 900, 90.0)]
    assert got[0]["power_type_end"] == "rage" and got[0]["power_end_pct"] == 40.0
    assert (got[1]["power2_type"], got[1]["finishers"], got[1]["finisher_points"]) == ("combo_points", 2, 8)
    assert got[2]["finishers"] is None  # no combo points: none, not 0
    assert (got[0]["hp_start_pct"], got[0]["hp_end_pct"], got[0]["start_s"], got[0]["start_basis"]) == (
        84.5, 63.3, -1.5, "combatlog")
    assert got[1]["gap_before_s"] == 80.0 and got[0]["gap_before_s"] is None
    m = fightmix.mix(got)
    power = {p["type"]: p for p in m["power"]}
    assert power["mana"]["start_pct"] == 90.0
    assert power["rage"]["start_pct"] is None and "not a reserve" in power["rage"]["means"]
    assert power["energy"]["start_pct"] is None and power["energy"]["ready"] == fightmix.NOT_READY
    assert (m["finishers_per_fight"], m["points_per_finisher"]) == (2.0, 4.0)


def test_an_older_readers_fight_still_preps_with_null_and_why():
    rows = [rec(0, "session", 0, level=32), fight(100, [creature(501, 1000, level=32)])]
    db = prep.build(rows, CHAR, None)
    f = cols(db, "fights")[0]
    assert f["hp_start"] is None and f["start_basis"] == prep.OLDER_READER and f["pet_present"] is None
    assert (f["matched"], f["matched_why"]) == (0, "grouped or solo unknown") or f["matched_why"]
    c = cols(db, "fight_creatures")[0]
    assert (c["power"], c["power_unknown"]) == (None, prep.OLDER_READER)
    old = {k: v for k, v in fight(100, []).items() if k not in ("absorbed", "creatures")}
    f = cols(prep.build([rec(0, "session", 0, level=32), old], CHAR, None), "fights")[0]
    assert (f["elites"], f["level_gap"], f["level_gap_why"]) == (None, None, "older reader: no creature rows")


def test_a_creatures_health_and_power_at_its_first_line():
    """The real shape of a caster's block (power type 0, 3787 of 3787) and a
    rage creature: the power is its type's, and a creature already under
    its max health at its first line was hurt by someone else."""
    rows = [rec(0, "session", 0, level=41),
            fight(100, [creature(1, 2473, level=41, hp_first=1996, power_type="mana", power_first=3787,
                                 power_max=3787),
                        creature(2, 2000, level=43, died_s=None, hp_first=2000, power_type="rage", power_first=0,
                                 power_max=1000),
                        creature(3, 2000, level=40, died_s=None, damage=0)], **STATE)]
    db = prep.build(rows, CHAR, None)
    got = [(c["hp_first_pct"], c["power_type"], c["power"], c["power_unknown"]) for c in cols(db, "fight_creatures")]
    assert got == [(80.7, "mana", 3787, None), (100.0, "rage", 0, None),
                   (None, None, None, "no line of the fight described this creature")]
    f = cols(db, "fights")[0]
    # The gap over the creatures that died (one, at +0), the range over all of them.
    assert (f["level_gap"], f["level_gap_min"], f["level_gap_max"], f["level_gap_band"]) == (0.0, -1, 2, "at")
    assert f["creatures_hurt"] == 1 and f["matched_why"] == "3 creatures in the pull"


def test_level_gap_bands_are_the_con_colours():
    assert [fightmix.band(g) for g in (-3, -2.5, -2.4, 0, 2, 2.4, 2.5, 3, None)] == [
        "below", "below", "at", "at", "at", "at", "above", "above", None]


def test_grouped_by_the_combat_log_then_the_recorder():
    """A party member in the fight: grouped by the combat log. None there: the
    Recorder's group record in force. A raid's size counts the player."""
    rows = [rec(0, "session", 0, level=32), rec(1, "group", 1, size=2),
            fight(100, [creature(501, 1000, level=32)], **STATE,
                  players=[{"player": "Helper-Alpha", "aff": "party", "reaction": "friendly", "side": "ally"}]),
            fight(200, [creature(502, 1000, level=32)], **STATE),
            rec(250, "group", 2, size=0),
            fight(300, [creature(503, 1000, level=32)], **STATE)]
    got = [(f["grouped"], f["grouped_basis"]) for f in cols(prep.build(rows, CHAR, None), "fights")]
    assert got == [(1, "combatlog"), (1, "recorder"), (0, "recorder")]


def test_a_hunters_pet_is_no_other_player():
    """The own pet's damage and the hits it took are the player's side: the
    fight stays solo, the share stays the player's, and the pet must be at
    80% at the pull for the fight to be matched."""
    pet = {"pet_npc": 1234, "pet_kind": "pet", "pet_units": 1, "pet_damage_taken": 300, "pet_hp_start": 900,
           "pet_hp_start_max": 1000, "pet_hp_end": 600, "pet_hp_max": 1000}
    rows = [rec(0, "session", 0, level=32), rec(1, "group", 1, size=0),
            fight(100, [creature(501, 1000, level=32)], **STATE, **pet, damage=1000, damage_pet=400,
                  damage_taken=100, damage_others=0),
            fight(200, [creature(502, 1000, level=32)], **STATE, **{**pet, "pet_hp_start": 500}, damage=1000,
                  damage_pet=400, damage_taken=100, damage_others=0)]
    got = cols(prep.build(rows, CHAR, None), "fights")
    f = got[0]
    assert (f["grouped"], f["own_share"], f["other_pets"], f["pet_present"]) == (0, 1.0, 0, 1)
    assert (f["pet_damage_share"], f["pet_taken_share"], f["pet_hp_start_pct"]) == (0.4, 0.75, 90.0)
    assert (f["matched"], got[1]["matched_why"]) == (1, "the pet under 80% health at the pull")


def test_the_recorder_alone_gives_the_mix_it_can():
    """No combat log: kill_speed's recorder row counts the paid kills' level
    gap, elites and group from the kill and group records; no pull size and
    no health, which the Recorder doesn't see."""
    rows = [rec(0, "session", 0, level=30), rec(1, "group", 1, size=0),
            rec(10, "combat", 2, on="true"), rec(40, "combat", 3, on="false"),
            rec(20, "kill", 4, npc_id=1, level=30, npc_level=33, classification="n", xp_reward=300),
            rec(30, "kill", 5, npc_id=2, level=30, npc_level=30, classification="e", xp_reward=600),
            rec(50, "pos", 6)]
    k = cols(prep.build(rows, CHAR, None), "kill_speed")[0]
    assert (k["basis"], k["mix_basis"], k["mix_n"]) == ("recorder", "recorder", 2)
    assert (k["gap_n"], k["gap_sum"], k["above_n"], k["at_n"]) == (2, 3.0, 1, 1)
    assert (k["elite_known_n"], k["elite_n"], k["grouped_known_n"], k["grouped_n"]) == (2, 1, 2, 0)
    assert (k["pull_n"], k["hp_n"]) == (0, 0)


def matched_fight(**f):
    return {"grouped": 0, "creatures": 1, "elites": 0, "ranks_unknown": 0, "level_gap": 0.0, "hp_start_pct": 95.0,
            "pet_present": 0, "dur_s": 15.0, "active_s": 14.0, "damage": 1400, "kills": 1, **f}


def test_the_strict_rule_is_a_detail_with_its_counts_and_one_pet_stratum():
    a = [matched_fight() for _ in range(6)] + [matched_fight(creatures=3, dur_s=40.0, kills=3)]
    b = [matched_fight(dur_s=12.0, active_s=10.0) for _ in range(4)] + [matched_fight(level_gap=4.0)]
    left, right = fightmix.compare([a, b])
    assert left["like_for_like"] is None  # the first period has no before
    assert right["like_for_like"]["strict"] == {"n": [6, 4], "pet": False, "s_per_kill": [15.0, None]}
    assert (left["mix"]["n"], left["mix"]["multi_pull"], right["mix"]["above"]) == (7, 0.14, 0.2)
    # Never a side with its pet up against one without: both read the stratum most fights are in.
    pets = [matched_fight(pet_present=1, pet_hp_start_pct=100.0) for _ in range(9)]
    _, right = fightmix.compare([pets, a])
    assert right["like_for_like"]["strict"]["pet"] is True and right["like_for_like"]["strict"]["n"] == [9, 0]
    assert fightmix.unmatched_why(matched_fight(hp_start_pct=None)) == "health at the pull unknown"


def test_same_speed_per_cell_and_another_mix_is_index_one():
    """The owner's three builds read 15.0 / 16.6 / 18.5 s bare. Two periods
    whose fights are as fast cell for cell, the later one with more 3-pulls
    and more fights at the character's level: the bare speeds differ, the
    index is 1.00, and every fight is used."""
    one = matched_fight(level_gap=-3.0)                            # a grey-green single: 15 s a kill
    at = matched_fight(level_gap=0.0, dur_s=20.0)                   # a yellow single: 20 s a kill
    three = matched_fight(creatures=3, level_gap=0.0, dur_s=45.0, kills=3)  # a 3-pull: 15 s a kill
    before = [one] * 8 + [at] * 2 + [three] * 2
    after = [one] * 2 + [at] * 8 + [three] * 2
    _, right = fightmix.compare([before, after])
    lfl = right["like_for_like"]
    bare = [round(sum(f["dur_s"] for f in s) / sum(f["kills"] for f in s), 1) for s in (before, after)]
    assert bare[0] != bare[1]
    assert (lfl["index"], lfl["cells"], lfl["fights_used"], lfl["coverage"], lfl["why"]) == (
        1.0, 3, [12, 12], [1.0, 1.0], None)
    assert lfl["s_per_kill"][0] == lfl["s_per_kill"][1] and lfl["dps_index"] == 1.0


def test_a_cell_on_one_side_only_is_left_out_and_lowers_the_coverage():
    before = [matched_fight()] * 12 + [matched_fight(elites=1, dur_s=60.0)] * 4
    after = [matched_fight(dur_s=12.0)] * 10
    lfl = fightmix.like_for_like(before, after)
    assert (lfl["cells"], lfl["fights_used"], lfl["coverage"], lfl["index"]) == (1, [12, 10], [0.75, 1.0], 0.8)


def test_a_side_too_small_gives_no_index_and_says_why():
    """The level-44 change on the owner's archive with one fight after it:
    72 before, 1 after, full coverage, and still no index (the floors of the
    strict rule and of a change's kills)."""
    before = [matched_fight(level_gap=-3.0)] * 34 + [matched_fight()] * 38
    for after in ([matched_fight(dur_s=12.0)], [matched_fight(dur_s=12.0)] * 6):
        lfl = fightmix.like_for_like(before, after)
        assert lfl["index"] is None and lfl["coverage"] == [0.53, 1.0] and lfl["dps_index"] is None
        assert lfl["why"].startswith(f"too few like fights: under {fightmix.MATCH_MIN_FIGHTS} fights or "
                                     f"{fightmix.CHANGE_MIN_KILLS} kills")
    assert fightmix.like_for_like(before, [matched_fight(dur_s=12.0)] * 10)["index"] == 0.8


def test_a_totem_is_no_pet_in_the_cells():
    assert fightmix.cell(matched_fight(pet_present=1, pet_kind="guardian"))[-1] is False
    assert fightmix.cell(matched_fight(pet_present=1, pet_kind="pet"))[-1] is True
    assert fightmix.cell(matched_fight(pet_present=1))[-1] is True  # an older reader: the pet's damage


def test_a_creature_at_0_of_0_has_no_power():
    rows = [rec(0, "session", 0, level=32),
            fight(100, [creature(501, 1000, level=32, hp_first=1000, power_type="rage", power_first=0, power_max=0)])]
    c = cols(prep.build(rows, CHAR, None), "fight_creatures")[0]
    assert (c["power_type"], c["power"], c["power_unknown"]) == (None, None, "no power")


def test_too_little_coverage_gives_no_index_and_says_why():
    before = [matched_fight()] * 2 + [matched_fight(creatures=3, kills=3, dur_s=45.0)] * 8
    after = [matched_fight(dur_s=12.0)] * 6
    lfl = fightmix.like_for_like(before, after)
    assert lfl["index"] is None and lfl["coverage"] == [0.2, 1.0]
    assert lfl["why"] == ("too few like fights: under 50% of the fights before or after have one like it on the "
                          "other side (same level gap, pull size, elites, group and pet; 2 of 10 before, 6 of 6 after)")


def test_the_semantic_layer_slices_kill_speed_by_the_context():
    """matched_s_per_kill reads the matched fights only, per pet stratum;
    the kill_speed model's mix sits beside its seconds per kill."""
    from wow_forever_coach.analysis import duck, semantic
    from wow_forever_coach.analysis.readable import TABLES

    one = {**STATE, "damage": 1400, "active_s": 14.0, "duration_s": 15.0}
    rows = [rec(0, "session", 0, level=32), rec(1, "group", 1, size=0),
            *(fight(100 + 30 * i, [creature(500 + i, 1000, level=32)], **one, pet_units=0) for i in range(5)),
            fight(400, [creature(600, 1000, level=32), creature(601, 1000, level=38)],
                  **{**one, "kills": 2, "duration_s": 40.0})]
    con = duck.mirror(prep.build(rows, CHAR, None), TABLES)
    semantic.prepare(con)
    lay, ro = semantic.Layer(con), duck.ReadOnlyDuck(con)

    def ask(**q):
        got = semantic.run(lay, ro, q)
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    [row] = ask(metrics=["fight_seconds_per_kill", "matched_s_per_kill", "matched_fights", "fight_pull_creatures"],
                group_by=["with_pet"])
    assert (row["with_pet"], row["matched_fights"], row["matched_s_per_kill"]) == (0, 5, 15.0)
    assert row["fight_seconds_per_kill"] == round(115 / 7, 2) and row["fight_pull_creatures"] == 1.17
    [k] = ask(metrics=["kill_speed_fight_s", "kill_speed_mix_n", "kill_speed_level_gap", "kill_speed_above_share",
                       "kill_speed_grouped_share"], group_by=["level"])
    assert (k["kill_speed_mix_n"], k["kill_speed_level_gap"], k["kill_speed_grouped_share"]) == (6, 0.5, 0.0)
    assert k["kill_speed_above_share"] == round(1 / 6, 2)


def test_no_kill_speed_comparison_surface_returns_a_speed_without_its_mix():
    """Every surface where two kill speeds sit side by side: each row with
    s_per_kill or dps also has its mix, and from the second period on its
    like-for-like index against the one before. fight_builds
    (the talent tool's), and every semantic model with a kill speed has the
    level gap beside it (the mix measures)."""
    from wow_forever_coach import storemodels
    from wow_forever_coach.analysis import semantic

    def span(build, t0, t1):
        return {"source": "foreverdb", "build": build, "from": str(t0), "until": str(t1), "from_t": float(t0),
                "until_t": float(t1), "points": 31, "spec": None, "trees": []}

    fights = [{**matched_fight(), "fight_t": t, "t_end": t + 15, "level": 32, "zone": "Fixture Vale"}
              for t in (*range(100, 700, 50), *range(2100, 2700, 50))]
    out = storemodels.fight_builds(fights, [span("0/0/31", 0, 1000), span("0/5/26", 2000, 3000)], ("foreverdb",))
    assert len(out["builds"]) == 2
    for row in out["builds"]:
        assert {"s_per_kill", "dps"} & set(row)
        assert {"n", "level_gap", "above", "elite", "grouped", "pull_creatures"} <= set(row["mix"]), row
    first, second = out["builds"]
    assert first["like_for_like"] is None
    assert {"index", "s_per_kill", "dps", "coverage", "fights_used", "cells", "why", "strict"} <= set(
        second["like_for_like"]), second
    assert (second["like_for_like"]["index"], second["like_for_like"]["s_per_kill"]) == (1.0, [14.0, 14.0])
    # The semantic models: a model with a kill speed carries the level gap beside it; the cross-model ratio
    # reads the Recorder's kills, whose mix is the kill_speed model's.
    by: dict[str, set] = {}
    for m in semantic.catalogue()["metrics"]:
        by.setdefault(m["model"], set()).add(m["name"])
    speed = {mod for mod, names in by.items()
             if any(("s_per_kill" in n or "seconds_per_kill" in n or n.endswith("dps") or n == "kill_speed_fight_s")
                    for n in names)}
    assert {"fights", "kill_speed", "change_kills"} <= speed
    for mod in speed - {"cross"}:
        assert any("level_gap" in n for n in by[mod]), mod
    assert "kill_speed_level_gap" in by["kill_speed"]


def test_a_change_carries_its_matched_kill_speed_each_side():
    """A spell learned between six matched fights at 15 s and six at 12 s:
    change_kills' matched number each side; the grouped kills beside it."""
    from wow_forever_coach.analysis import semantic

    one = {**STATE, "damage": 1400, "active_s": 14.0}
    rows = [rec(0, "session", 0, level=32), rec(1, "group", 1, size=0), rec(1000, "learn", 2, spell_id=990001),
            *(fight(100 + 40 * i, [creature(500 + i, 1000, level=32)], **one, duration_s=15.0) for i in range(6)),
            *(fight(1100 + 40 * i, [creature(600 + i, 1000, level=32)], **one, duration_s=12.0) for i in range(4)),
            *(rec(1105 + 40 * i, "kill", 10 + i, npc_id=600 + i, level=32, npc_level=32, classification="n",
                  xp_reward=100) for i in range(4))]
    layer, ro = semantic.local(prep.build(rows, CHAR, None))
    got = semantic.run(layer, ro, {"metrics": ["change_matched_s_per_kill_before", "change_matched_s_per_kill_after",
                                               "change_grouped_kills_after"], "group_by": ["change_id"]})
    [row] = [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]
    # After: 4 matched fights, under 5: unknown, with the count beside it.
    assert (row["change_matched_s_per_kill_before"], row["change_matched_s_per_kill_after"]) == (15.0, None)
    assert row["change_matched_s_per_kill_after_evidence"] == 4 and row["change_grouped_kills_after"] == 0


def _speed_with(events):
    from wow_forever_coach.analysis import copies, playstyle
    from wow_forever_coach.mcp import tools as T

    fights = [fight(t, [creature(500, 1000, level=32)], **STATE) for t in (100, 550, 1200)]
    cp = copies.build([rec(0, "session", 0, level=32, **{"class": "PRIEST"}), *fights, *events], CHAR)
    return playstyle.kill_speed(T.Metrics(cp.layer, cp.ro, cp))


def _gear_read(t, source, items):
    from wow_forever_coach import forever
    from wow_forever_coach.analysis.state import SLOT_NAMES

    row = {**rec(t, "gear", t), "source_id": f"{source}:{t}", "source": source, "feed": "wow-gear"}
    if source == "foreverdb":
        return {**row, "feed": "wow-foreverdb", "items": [[slot, iid, 0, 0] for slot, iid in items]}
    return {**row, "items": [{"slot": slot, "slot_name": SLOT_NAMES[slot], "item_id": iid,
                               "name": forever.item_name(iid)} for slot, iid in items]}


def test_one_swap_seen_by_three_addons_is_one_change():
    from tests.test_fight_detail import T0

    reads = [_gear_read(t, source, [(16, iid)]) for source, start, end in
             (("syndicator", 300, 900), ("altoholic", 590, 750), ("foreverdb", 400, 850))
             for t, iid in ((start, 1317), (end, 1155))]
    result = _speed_with(reads)
    [swap] = result["changes"]
    assert swap["changes"] == result["changes_with_fights"] == 1
    assert swap["t"] == T0 + 750 and swap["before"]["fights"] == 2 and "item " not in swap["change"]


def test_swaps_with_the_same_fights_share_one_comparison():
    old = [(15, 7356), (2, 12019), (7, 12987)]
    new = [(15, 6424), (2, 12022), (7, 12965)]
    result = _speed_with([_gear_read(300, "syndicator", old), _gear_read(500, "syndicator", new)])
    [one] = result["changes"]
    assert one["changes"] == 3 and one["kind"] == "gear" and len(one["what"].split(", ")) == 3
    result = _speed_with([_gear_read(300, "syndicator", old), _gear_read(500, "syndicator", [new[0], *old[1:]]),
                          _gear_read(600, "syndicator", [new[0], *old[1:]]), _gear_read(900, "syndicator", new)])
    assert [c["changes"] for c in result["changes"]] == [2, 1]


def test_a_riding_spell_and_an_unknown_item_are_dropped():
    result = _speed_with([rec(700, "learn", 1, spell_id=990002), _gear_read(300, "foreverdb", [(16, 1317)]),
                          _gear_read(500, "foreverdb", [(16, 98765432)])])
    assert result["changes"] == [] and result["changes_with_fights"] == 0
    assert result["unnamed_dropped"] == 1


def test_the_index_is_computed_once_per_copy_of_the_events(monkeypatch):
    """kill_speed (character_summary's play) and fight_builds (talent_changes)
    are functions of the store: a second answer on an unchanged copy computes
    no index again; fight_builds again only for another talent history."""
    from wow_forever_coach import views as V
    from wow_forever_coach.analysis import copies, playstyle
    from wow_forever_coach.mcp import tools as T

    one = {**STATE, "damage": 1400, "active_s": 14.0}
    rows = [rec(0, "session", 0, level=32, **{"class": "PRIEST"}), rec(1, "group", 1, size=0),
            rec(1000, "learn", 2, spell_id=591), rec(1010, "learn", 3, spell_id=990002),
            *(fight(100 + 40 * i, [creature(500 + i, 1000, level=32)], **one, duration_s=15.0) for i in range(6)),
            *(fight(1100 + 40 * i, [creature(600 + i, 1000, level=32)], **one, duration_s=12.0) for i in range(6))]
    cp = copies.build(rows, CHAR)
    calls = []
    real = fightmix.like_for_like
    monkeypatch.setattr(fightmix, "like_for_like", lambda *a, **k: calls.append(1) or real(*a, **k))
    m = T.Metrics(cp.layer, cp.ro, cp)
    first = playstyle.kill_speed(m)
    n = len(calls)
    assert n and first["changes_with_fights"] == 1
    assert first["changes"][0]["what"] == "Smite" and first["changes"][0]["changes"] == 1
    second = playstyle.kill_speed(m)
    assert len(calls) == n and second == first
    brief = playstyle.kill_speed_brief(second)
    assert brief["latest_change"]["like_for_like"].keys() == {"index", "dps_index", "coverage", "fights_used", "why"}
    assert "full" in brief["more"] and len(calls) == n

    made = []

    class Views(V.Views):
        def __init__(self):
            pass

        def layer_copy(self, char):
            return cp

        def _fight_builds(self, char, history):
            made.append(history)
            return {"builds": [], "history": history}

    v = Views()
    assert v.fight_builds(CHAR, {"builds": [1]}) == v.fight_builds(CHAR, {"builds": [1]})
    assert len(made) == 1
    v.fight_builds(CHAR, {"builds": [1], "read": "newer"})  # a newer Battle.net read: computed again
    assert len(made) == 2


def spell(sid, name, casts=1):
    return {"id": sid, "name": name, "damage": 100, "overkill": 0, "hits": 1, "crits": 0, "casts": casts}


def test_a_long_cooldown_per_fight_from_the_clients_table(monkeypatch):
    """Bolt has a 2-minute cooldown, Burn 6 s, Shoot none; Fixture Charm is
    in no table (an item's use spell): unknown, never "no cooldown"."""
    monkeypatch.setattr(fightmix, "_COOLDOWNS", {11: 120.0, 12: 6.0, 13: 0.0})
    rows = [rec(0, "session", 0, level=32),
            fight(100, [creature(501, 1000, level=32)], spells=[spell(11, "Bolt"), spell(12, "Burn")]),
            fight(200, [creature(502, 1000, level=32)], spells=[spell(12, "Burn"), spell(13, "Shoot")]),
            fight(300, [creature(503, 1000, level=32)], spells=[spell(12, "Burn"), spell(14, "Fixture Charm")]),
            fight(400, [creature(504, 1000, level=32)], spells=[spell(14, "Fixture Charm"), spell(11, "Bolt")])]
    got = cols(prep.build(rows, CHAR, None), "fights")
    assert [(f["long_cooldown"], f["long_cooldowns"]) for f in got] == [
        (1, '["Bolt"]'), (0, None), (None, None), (1, '["Bolt"]')]
    assert got[2]["long_cooldown_why"] == "no cooldown known for Fixture Charm"
    assert fightmix.mix(got)["long_cooldown"] == fightmix._share(2, 3)


def test_the_cooldown_generator_and_its_check():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "cooldowns", Path(__file__).resolve().parents[1] / "tools/class_reference/cooldowns.py")
    cd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cd)
    ref = {"source": {"client": {"build": "1.0.0.1"}},
           "classes": {"MAGE": {"spells": {"1": [{"id": 11}, {"id": 12}]}, "talents": {"T": {"spell": 15}}}}}
    rows = [{"SpellID": "11", "DifficultyID": "0", "RecoveryTime": "120000", "CategoryRecoveryTime": "0"},
            {"SpellID": "12", "DifficultyID": "0", "RecoveryTime": "0", "CategoryRecoveryTime": "6000"},
            {"SpellID": "13", "DifficultyID": "0", "RecoveryTime": "0", "CategoryRecoveryTime": "0"},
            {"SpellID": "99", "DifficultyID": "0", "RecoveryTime": "300000", "CategoryRecoveryTime": "0"}]
    doc = cd.build_doc(ref, rows, {13}, None)
    assert doc["spells"] == {"11": [120000, 0], "12": [0, 6000]}  # 99: no one learns it, left out
    # An item's on-use spell: ItemEffect's longest cooldown, over SpellCooldowns' row for the spell.
    items = cd.item_cooldowns([
        {"SpellID": "441", "TriggerType": "0", "CoolDownMSec": "0", "CategoryCoolDownMSec": "120000"},
        {"SpellID": "6262", "TriggerType": "0", "CoolDownMSec": "0", "CategoryCoolDownMSec": "0"},
        {"SpellID": "6262", "TriggerType": "0", "CoolDownMSec": "0", "CategoryCoolDownMSec": "120000"},
        {"SpellID": "7000", "TriggerType": "1", "CoolDownMSec": "90000", "CategoryCoolDownMSec": "0"}])
    assert items == {441: [0, 120000], 6262: [0, 120000]}
    potion = [*rows, {"SpellID": "441", "DifficultyID": "0", "RecoveryTime": "10000", "CategoryRecoveryTime": "0"}]
    assert cd.build_doc(ref, potion, {13}, None, items)["spells"]["441"] == [0, 120000]
    assert (doc["none"], doc["missing"]) == ([13], [15])
    assert cd.build_doc(ref, rows, {13}, {**doc, "date": "2026-01-01"})["date"] == "2026-01-01"
    assert cd.check(ref, doc) == []
    ref["classes"]["MAGE"]["spells"]["2"] = [{"id": 16}]
    assert cd.check(ref, doc) and cd.check({**ref, "source": {"client": {"build": "1.0.0.2"}}}, doc)
    assert cd.main(["--check"]) == 0  # the bundled file matches data/class-reference.json
