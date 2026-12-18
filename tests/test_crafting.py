"""What a craft takes, priced (wow_forever_coach.crafting), on the committed craft
data (data/craft-reference.json): Polestar's Tailoring guide and Forever's
client tables. Real ids: Filigreed Shadow Circlet (253981, recipe 1257416,
Pattern 253982), its cousin the Filigreed Silky Circlet's pattern (253978),
Shadoweave Pants (10002, recipe 12052), Stylish Red Shirt (3866)."""

import pytest

from wow_forever_coach import craftdata, crafting, favor
from wow_forever_coach.gear import dungeons as geardungeons
from wow_forever_coach.gear import sources as gearsources
from wow_forever_coach.gear import tables as geartables
from wow_forever_coach.money import price_text

TAILORING = 197
CIRCLET = {"profession": "Tailoring", "skill": 125, "spell_id": 1257416}
PANTS = {"profession": "Tailoring", "skill": 190, "spell_id": 12052}
KNOWN = {2963, 2387, 8776, 2964, 2402, 3866, 3839, 3852}


def who(**kw) -> craftdata.Who:
    base = {"ranks": {TAILORING: 121}, "caps": {TAILORING: 150}, "known": {TAILORING: set(KNOWN)},
            "side": "Alliance", "held": {"bags": {2997: 6, 2321: 3}, "bank": {}}, "ids": {2997, 2321},
            "prices": {4305: {"price_copper": 875, "days_ago": 2}, 2604: {"price_copper": 50, "days_ago": 2},
                       2592: {"price_copper": 60, "days_ago": 2}, 1210: {"price_copper": 3000, "days_ago": 2},
                       249409: {"price_copper": 200, "days_ago": 2}},
            "money": 296965, "goal": {"level": 40, "left_copper": 703035}}
    return craftdata.Who(**{**base, **kw})


def test_the_data_says_what_the_client_says():
    assert craftdata.reference()["patterns"]["253982"] == [1257416, 125]
    r = craftdata.recipe(1257416)
    assert (r["y"], r["g"], r["i"]) == (130, 130, 253981)
    assert [4305, 8] in r["r"]  # eight Bolts of Silk Cloth
    assert 253981 in craftdata.reference()["bop"] and 10002 not in craftdata.reference()["bop"]
    assert crafting.guide(TAILORING)["id"] == "forever/professions/tailoring"


def test_chance_follows_the_colours():
    assert crafting.chance(104, 110, 145) == 1.0
    assert crafting.chance(145, 110, 145) == 0.0
    assert crafting.chance(127, 110, 145) == pytest.approx(18 / 35)
    assert crafting.crafts_between(121, 125, 110, 145) == pytest.approx(sum(35 / (145 - s) for s in range(121, 125)))
    assert crafting.crafts_between(140, 150, 110, 145) is None  # grey before 150


def test_headband_at_200_and_artisan_only_past_225():
    w = who(ranks={TAILORING: 197}, caps={TAILORING: 225})
    assert crafting.recipe_state(TAILORING, 12072, w)["trainer_skill"] == 200
    route = crafting.route(TAILORING, 197, 225, w)
    # Polestar 0.4.4's route: Runecloth bolts are the 205-215 bracket's skill-up, the bags take 215-225 (it
    # trains Artisan in its 200-205 section, a rank ahead of its cap).
    assert [(s["spell"], s["from"], s["to"]) for s in route["steps"]] == [(12049, 197, 200), (12074, 200, 205),
                                                                          (18401, 205, 215), (12079, 215, 225)]
    assert route["train"] == []  # Artisan opens past Expert's 225, wherever the guide trains it
    artisan, = crafting.route(TAILORING, 197, 226, w)["train"]
    assert (artisan["from"], artisan["max"]) == (225, 300)


def test_four_points_on_polestars_route_with_the_bolts_first():
    w = who()
    led = crafting.Ledger(w)
    rt = crafting.route(TAILORING, 121, 125, w, led)
    (step,) = rt["steps"]
    # Polestar 0.4.4's route: Azure Silk Hoods from 121 (0.4.3.1 made Stylish Red Shirts there), at the
    # guide's own step for them (the step numbers move between Polestar releases).
    hoods = next(st["n"] for st in crafting.guide(TAILORING)["steps"]
                 if any(x["t"] == "craft" and x.get("until") and x["spell"] == 8760 for x in st.get("goals") or []))
    assert (step["spell"], step["from"], step["to"], step["step"]) == (8760, 121, 125, hoods)
    assert step["crafts"] == 4
    # 4 hoods take 8 Bolts of Silk Cloth, made from 32 Silk Cloth: the guide's bolts are a step of their own
    # before it; then 8 Blue Dye and 4 Fine Thread (3 in the bags) from a vendor.
    assert step["also"] == [{"spell": 3839, "item": 4305, "count": 8, "name": "Bolt of Silk Cloth"}]
    rows = {r["item_id"]: r for r in led.rows()}
    assert rows[4306]["need"] == 32 and 4305 not in rows
    assert rows[6260]["need"] == 8 and rows[6260]["price_from"] == "vendor"
    assert rows[2321]["need"] == 4 and rows[2321]["bags"] == 3 and rows[2321]["price_from"] == "vendor"
    # The hood is a trainer recipe the character doesn't know: learnt on the way, at ForeverDB's price (6s, seen
    # at a Forever trainer; the pinned v0.4.3.1 notes never priced it).
    assert not rt["train"]
    (learn,) = rt["learn"]
    assert (learn["spell"], learn["trainer"], learn["copper"]) == (8760, True, 600)
    assert learn["copper_source"]["label"] == "s"


def test_the_circlet_says_which_pattern_is_held_and_that_it_cant_be_bought():
    w = who(ids={2997, 2321, 253978},
            listings={253982: {"price_copper": 7500, "seen_day": "2026-11-26", "seen_days_ago": 0}})
    p = crafting.plan(CIRCLET, 253981, w)
    assert p["recipe"]["state"] == "missing"
    assert p["recipe"]["sibling"]["pattern_item_id"] == 253978
    assert p["pattern_copper"] == 7500
    assert p["bind_on_pickup"] is True and p["buy"] is None
    line = p["line"]
    assert "You don't have Pattern: Filigreed Shadow Circlet." in line
    assert "75s" in line
    assert "4 Tailoring points to go: ~4 Azure Silk Hood; learn 1 recipe on the way" in line
    assert "binds when picked up" in line
    assert f"of your {price_text(296965)}" in line
    assert p["effort"] == crafting.SOME
    assert p["action"] == "Craft ~4 Azure Silk Hood (Tailoring 121 → 125)."


def test_a_pattern_in_the_bank_is_learnt_and_a_known_recipe_is_made():
    p = crafting.plan(CIRCLET, 253981, who(ranks={TAILORING: 125}, ids={253982},
                                           held={"bags": {}, "bank": {253982: 1}}))
    assert p["recipe"]["state"] == "in_bags" and p["recipe"]["pattern_item_id"] == 253982
    assert p["action"] == "Take Pattern: Filigreed Shadow Circlet out of the bank and learn it."
    known = crafting.plan(CIRCLET, 253981, who(ranks={TAILORING: 130}, known={TAILORING: KNOWN | {1257416}}))
    assert known["can_make"] and known["complete_cost"] and known["effort"] == crafting.EASY
    assert known["action"].startswith("Make it")


def test_a_boe_craft_can_be_bought_instead():
    w = who(listings={10002: {"price_copper": 45000, "seen_day": "2026-11-25", "seen_days_ago": 1}})
    p = crafting.plan(PANTS, 10002, w)
    assert p["bind_on_pickup"] is False and p["buy"]["copper"] == 45000
    assert "Or buy it: 4g 50s on the auction house (yesterday)." in p["line"]
    assert p["effort"] == crafting.EASY  # listed and affordable
    # The generic gear record's 190 is this recipe's yellow rank. No verified learning path.
    assert p["skill"]["need"] is None and p["route"] is None
    assert "unverified" in p["line"] and "incomplete estimate" in p["line"]
    assert p["craft_effort"] == crafting.HARD and not p["can_make"]


def test_nothing_known_degrades_to_an_estimate_and_the_action():
    w = craftdata.Who(ranks={TAILORING: 121}, caps={TAILORING: None}, side="Alliance")
    p = crafting.plan(CIRCLET, 253981, w)
    assert p["recipe"]["state"] == "unknown"
    assert "no recipe list" in p["line"]
    assert "Bag counts unknown: update the shipper." in p["line"]
    assert "scan the auction house with Auctionator" in p["line"]


def test_the_gear_advice_carries_the_plan_and_its_effort():
    s = {"kind": "craft", "profession": "Tailoring", "skill": 125, "spell_id": 1257416,
         "plan": crafting.brief(crafting.plan(CIRCLET, 253981, who()))}
    assert gearsources.craft_status(s) == s["plan"]["line"]
    # No price nor vendor for the pattern in this data: where it comes from is
    # unknown, so hard (with the auction house price above, some effort).
    assert gearsources.source_effort(s) == geartables.HARD == crafting.HARD


def test_dated_export_and_recorder_cap_survive_a_zero_and_an_unlearn():
    from wow_forever_coach import profcaps

    before = {"skill_id": TAILORING, "name": "Tailoring", "rank": 143,
              "max_rank": 225, "max_rank_at": "2026-11-25T12:00:00Z", "cap": 0}
    empty = {TAILORING: {"t": "2026-11-26T12:00:00Z", "rank": 0, "max_rank": 0}}
    sheet = {"professions": profcaps.fill([before], empty)}
    who = crafting.who_from(sheet, None, None)
    assert who.ranks[TAILORING] == 143 and who.caps[TAILORING] == 225
    assert not crafting.route(TAILORING, 143, 190, who)["train"]
    reset = {TAILORING: {"t": "2026-11-26T12:00:00Z", "rank": 1, "max_rank": 75}}
    assert profcaps.cap_of(143, reset[TAILORING], before) == (1, 75, "recorder")
    # A later return past the old rank must not restore the old Expert cap.
    readings = profcaps.newest_skills([
        {"_time": "2026-11-26T12:00:00Z", "skill_id": TAILORING, "rank": 1, "max_rank": 75},
        {"_time": "2026-11-27T12:00:00Z", "skill_id": TAILORING, "rank": 146, "max_rank": 150},
    ])
    assert profcaps.cap_of(143, readings[TAILORING], before) == (146, 150, "recorder")
    assert profcaps.cap_of(143, readings[TAILORING], sheet["professions"][0]) == (146, 150, "recorder")


@pytest.mark.parametrize("source", ["game", "recorder"])
@pytest.mark.parametrize("later_cap", [0, 150, 225])
def test_a_later_rank_two_points_behind_does_not_repeat_expert_training(source, later_cap):
    from wow_forever_coach import profcaps

    p = {"skill_id": TAILORING, "name": "Tailoring"}
    rows = [{"skill_id": TAILORING, "_time": 1, "rank": 143, "max_rank": 225}]
    if source == "game":
        p.update(rank=141, cap=later_cap, cap_at=2)
    else:
        rows.append({"skill_id": TAILORING, "_time": 2, "rank": 141, "max_rank": later_cap})
    skills = profcaps.newest_skills(rows)
    sheet = {"professions": profcaps.fill([p], skills)}
    w = crafting.who_from(sheet, None, None)
    assert (w.ranks[TAILORING], w.caps[TAILORING]) == (143, 225)
    assert not crafting.route(TAILORING, w.ranks[TAILORING], 190, w)["train"]


def test_a_new_apprentice_grows_towards_expert_again():
    from wow_forever_coach import insights, profcaps

    p = {"skill_id": TAILORING, "rank": 143, "cap": 225, "cap_at": 1}
    rows = [{"_time": 2, "skill_id": TAILORING, "rank": 5, "max_rank": 75},
            {"_time": 3, "skill_id": TAILORING, "rank": 148, "max_rank": 150}]
    skills = profcaps.newest_skills(rows)
    apprentice = profcaps.fill([p], profcaps.newest_skills(rows, until=2))[0]
    assert (apprentice["rank"], apprentice["max_rank"]) == (5, 75)
    profs = profcaps.fill([p], skills)
    w = crafting.who_from({"professions": profs}, None, None)
    assert [t["max"] for t in crafting.route(TAILORING, w.ranks[TAILORING], 190, w)["train"]] == [225]
    (move,) = insights.profession_claims(32, profs, skills)
    assert (move["skill"]["rank"], move["skill"]["max_rank"]) == (148, 150)


def test_dated_id_only_bank_preserves_counted_bags_and_marks_unknown_shortage():
    from wow_forever_coach.mcp.proftools import _inventory

    held = {"bags": [2324, 2321], "bank": [2592], "counts": {"bags": {2324: 34, 2321: 27}, "bank": None},
            "at": {"bank": "2026-11-22T12:00:00Z"}}
    who = crafting.who_from({}, held, None)
    inv = _inventory(who)
    assert inv["containers"] == {"bags": "counted", "bank": "ids_only"} and inv["bank_at"] == held["at"]["bank"]
    led = crafting.Ledger(who)
    for i, n in [(2324, 18), (2321, 9), (2592, 12)]:
        led.add(i, n)
    bleach, thread, wool = led.rows()
    assert bleach["buy"] == thread["buy"] == 0
    assert wool["bank"] is None and wool["bags"] == 0 and wool["buy"] is None and wool["buy_up_to"] == 11
    assert not crafting.mats_summary(led.rows(), who)["counts_known"]


def test_trainer_and_pattern_are_distinct_learning_paths():
    spell, item, pat = 1257429, 254007, 254008  # Black Slippers
    s = {"profession": "Tailoring", "spell_id": spell, "skill": 140}
    for rank, held, listings, kind, need in (
        (143, {}, {}, "trainer", 150),
        (143, {pat: 1}, {}, "held", 140),
        (143, {}, {pat: {"price_copper": 500, "seen_day": "2026-11-26"}}, "ah", 140),
        (143, {}, {pat: {"price_copper": 5000000, "seen_day": "2026-11-26"}}, "trainer", 150),
        (150, {}, {}, "trainer", 150),
    ):
        w = who(ranks={TAILORING: rank}, held={"bags": held, "bank": {}}, listings=listings)
        p = crafting.plan(s, item, w)
        assert p["skill"]["need"] == need and p["recipe"]["selected"]["kind"] == kind
        assert p["recipe"]["trainer_skill"] == 150 and p["recipe"]["pattern_skill"] == 140
        assert not p["can_make"]
        if rank >= need:
            assert p["route"] is None and p["action"].startswith(("Learn", "Buy"))
        else:
            assert p["route"]["to"] == 150


def test_known_recipe_needs_no_acquisition_and_observed_trainer_beats_gear_rank():
    src = {"profession": "Blacksmithing", "spell_id": 2662, "skill": 40}
    w = craftdata.Who(ranks={164: 15}, known={164: set()})
    p = crafting.plan(src, 2852, w)
    assert p["skill"]["need"] == 15 and p["recipe"]["selected"]["kind"] == "trainer"
    w.known[164].add(2662)
    p = crafting.plan(src, 2852, w)
    assert p["can_make"] and p["skill"]["need"] is None and p["route"] is None


def test_recorded_pattern_drop_and_currency_price_remain_separate_from_gold():
    src = {"profession": "Blacksmithing", "spell_id": 1252250}
    w = craftdata.Who(side="Horde", ranks={164: 250}, known={164: set()})
    p = crafting.plan(src, None, w)
    assert p["recipe"]["selected"]["kind"] == "drop" and "Charlga Razorflank" in p["action"]
    src["spell_id"] = 1252323
    p = crafting.plan(src, None, w)
    assert p["recipe"]["selected"]["price"] == "90 Merchant's Favor" and "Gor'mak" in p["action"]
    assert not p["complete_cost"] and p["pattern_copper"] is None
    w.side = "Alliance"
    p = crafting.plan(src, None, w)
    assert "Gor'mak" not in p["line"] and "Stondry Darkhammer" in p["action"]
    assert crafting.brief(p)["learn"]["via"] == "foreverdb"


def test_trainer_visit_without_a_recorded_rank_does_not_supply_a_gate():
    w = craftdata.Who(ranks={TAILORING: 275}, known={TAILORING: set()})
    p = crafting.plan({"profession": "Tailoring", "spell_id": 12073, "skill": 245}, None, w)
    assert p["recipe"]["selected"]["kind"] == "trainer" and p["skill"]["need"] is None
    assert not p["route"] and p["action"] == "Check the skill requirement at a Tailoring trainer."
    assert crafting.brief(p)["learn"]["via"] == "foreverdb"


def test_only_a_current_finished_listing_can_lower_effort():
    pattern = 249487
    spell = craftdata.reference()["patterns"][str(pattern)][0]
    item = craftdata.recipe(spell)["i"]
    src = {"profession": "Enchanting", "spell_id": spell, "skill": 185}
    latest = {i: {"price_copper": 200, "seen_day": "2026-11-24", "days_ago": 2} for i in (pattern, item)}
    fake_pat_sale = {pattern: {"price_copper": 99, "seen_day": "2026-11-26", "seen_days_ago": 0}}
    who = craftdata.Who(ranks={333: 185}, known={333: set()}, prices=latest, listings=fake_pat_sale, money=2000)
    p = crafting.plan(src, item, who)
    assert p["recipe"]["pattern_bop"] and p["bind_on_pickup"] is False
    assert p["effort"] == crafting.HARD and p["buy"] is None and p["estimate"]["copper"] == 200
    assert "Boulderfist Magus" in p["action"] and "auction" not in p["action"]
    assert "auction" not in crafting._recipe_words(p["recipe"])
    # Yesterday's historical price can also be absent from a newer full scan.
    latest[item].update(seen_day="2026-11-25", days_ago=1)
    assert crafting.plan(src, item, who)["buy"] is None
    who.listings[item] = {"price_copper": 500, "seen_day": "2026-11-26", "seen_days_ago": 0}
    p = crafting.plan(src, item, who)
    assert p["effort"] == crafting.EASY and p["craft_effort"] == crafting.HARD
    assert p["buy"]["copper"] == 500
    assert not crafting.brief(p)["cost_complete"]


def test_client_recipe_alone_cannot_make_a_gear_upgrade_available():
    # Admiral's Hat is made by 12081; the client names its pattern, not how to get it.
    item, spell, pattern = "10030", 12081, 10318
    assert item not in crafting.gear_sources()
    missing = craftdata.Who(known={197: set()}, prices={pattern: {"price_copper": 100}})
    assert item not in crafting.gear_sources(missing)
    for evidence in (craftdata.Who(known={197: {spell}}), craftdata.Who(ids={pattern}),
                     craftdata.Who(listings={pattern: {"price_copper": 100}})):
        assert crafting.gear_sources(evidence)[item][0]["spell"] == spell
    assert item not in crafting.gear_sources(craftdata.Who(known={333: {spell}}))


def test_a_crafted_item_ForeverDB_stops_listing_stays_live_by_its_client_recipe(monkeypatch):
    # KB watch 2026-12-08: ForeverDB.net dropped Green Linen Bracers (4308, spell 3841) from
    # its item list; the client still makes it and ForeverDB still sees its trainer in Forever.
    from tools.fixtures import generate
    from wow_forever_coach import itemdata

    data = itemdata.sources_data()
    dropped = {**data, "items": {k: v for k, v in data["items"].items() if k != "4308"}}
    monkeypatch.setattr(itemdata, "sources_data", lambda: dropped)
    row = {"feed": "wow-gear", "items": [{"item_id": 4308, "name": "Green Linen Bracers", "slot": 9}]}
    assert crafting.gear_sources()["4308"][0] == {"kind": "craft", "profession": "Tailoring", "spell": 3841,
                                                  "skill": None, "via": "client-recipe"}
    generate.in_forever([row])
    # The recipe alone, with no way to learn it, is not a source.
    untaught = {**dropped, "trainer_costs": {k: v for k, v in data["trainer_costs"].items() if k != "3841"}}
    monkeypatch.setattr(itemdata, "sources_data", lambda: untaught)
    with pytest.raises(ValueError, match="Green Linen Bracers"):
        generate.in_forever([row])


def test_a_counted_craft_levels_its_bracket_tailoring_starts_with_linen_bolts():
    """Polestar 0.4.4 levels whole brackets with a counted craft ("Craft 30 Bolts of Linen Cloth", 1-30, no
    `until`). The route took only `until` crafts, so it started Linen Belts at 1 and Woolen Capes at 55 (the
    cape is learnt at 75). The bolts it makes are the later crafts' bolts, not made twice."""
    w = who(ranks={TAILORING: 1}, caps={TAILORING: 75})
    led = crafting.Ledger(w)
    rt = crafting.route(TAILORING, 1, 75, w, led)
    assert [(s["name"], s["from"], s["to"]) for s in rt["steps"]][:2] == [("Bolt of Linen Cloth", 1, 30),
                                                                          ("Linen Belt", 30, 55)]
    bolts, belts = rt["steps"][:2]
    assert belts["also"] == []  # the belts' bolts are the ones the 1-30 step made
    assert bolts["crafts"] >= belts["crafts"]
    w = who(ranks={TAILORING: 55}, caps={TAILORING: 150})
    caps = [s for s in crafting.route(TAILORING, 55, 100, w)["steps"] if s["name"] == "Woolen Cape"]
    assert caps and all(s["from"] >= 75 for s in caps)


def _learnt_at(spell: int) -> int | None:
    """The skill a recipe is learnt at, from every source the server has: the trainer row (guide notes, EG
    Link's trainers) and the patterns that teach it."""
    ref = craftdata.reference()
    tr = crafting._trainer_recipe(spell)
    pats = [ref["patterns"][str(p)][1] for p in ref.get("_teaches", {}).get(int(spell), [])]
    got = [v for v in (tr.get("skill"), *pats) if isinstance(v, int) and v > 0]
    return min(got) if got else None


@pytest.mark.parametrize("line", [129, 164, 165, 171, 185, 197, 202, 333])
def test_every_crafting_route_covers_its_guide_without_a_gap_or_an_unlearnable_start(line):
    """From the guide's first skill to its last: each step starts where the one before ended, none starts a
    craft below the skill its recipe is learnt at, and the route reaches the end."""
    g = crafting.guide(line)
    start, end = g["sections"][0][0], g["sections"][-1][1]
    rt = crafting.route(line, start, end, who(ranks={line: start}, caps={line: 300}))
    at = start
    for s in rt["steps"]:
        assert s["from"] == at, (s["name"], s["from"], at)
        need = _learnt_at(s["spell"])
        assert need is None or s["from"] >= need, (s["name"], s["from"], need)
        at = s["to"]
    assert at == end and rt["complete"], rt.get("why")


def test_a_pattern_behind_a_reputation_is_its_quartermasters_and_not_to_hand():
    """The client's ItemSparse gate on a pattern (craft-reference `pattern_gates`):
    a recipe with no other seller is a reputation's quartermaster's, at that
    standing, and the craft is no easy make (Plans: Blackfury, 2026-12-07)."""
    gates = craftdata.reference()["pattern_gates"]
    teaches = craftdata.reference()["patterns"]
    item = next(k for k in gates if not craftdata.reference().get("pattern_vendor", {}).get(k)
                and len(craftdata.reference()["_teaches"][teaches[k][0]]) == 1)
    spell = teaches[item][0]
    line = craftdata.recipe(spell)["p"]
    w = craftdata.Who(ranks={line: 300}, known={line: set()}, side="Horde")
    p = crafting.plan({"profession": craftdata.NAMES[line], "spell_id": spell}, None, w)
    gate = crafting.pattern_gate(int(item))
    assert gate["standing"] == crafting.STANDINGS[gates[item][1]]
    assert all(x.get("reputation") == gate for x in p["recipe"]["where"] if x.get("pattern_item_id") == int(item))
    assert p["craft_effort"] == geartables.HARD
    assert gate["standing"] in p["line"]


def test_a_recipe_only_a_specialisation_learns_names_it():
    """Hesta crafted Enchanted Battlehammer: its plans need Master Hammersmith
    (client ItemSparse RequiredAbility), so the specialisation is known, not
    "the data can't tell" (demo validation 2026-12-07)."""
    from wow_forever_coach import forever, state

    plans = forever.data()["spec_plans"]["plans"]
    patterns = craftdata.reference()["patterns"]
    by_spec: dict[int, list[int]] = {}
    for item, spec in plans.items():
        if item in patterns and (craftdata.recipe(patterns[item][0]) or {}).get("p"):
            by_spec.setdefault(spec, []).append(patterns[item][0])
    assert len(by_spec) > 1
    for spec, spells in by_spec.items():
        line = craftdata.recipe(spells[0])["p"]
        got = crafting.specialisation(line, spells[:1])
        assert got["spell"] == spec and got["name"] and got["from"]
    plain = next(int(sp) for sp, r in craftdata.reference()["recipes"].items()
                 if r.get("p") == line and not any(int(sp) in v for v in by_spec.values()))
    assert crafting.specialisation(line, [plain]) is None
    # Crafted, not known: the Recorder's craft records by the item made.
    spell = by_spec[spec][0]
    made = craftdata.recipe(spell)["i"]
    ask = lambda **q: [{"item_id": made, "last_record_t": 1.0}]  # noqa: E731
    assert state.specialisation(ask, line)["spell"] == spec
    assert state.specialisation(lambda **q: [], line) is None


# Merchant's Favor (issue 618): Pattern: Mageweave Reagent Bag (254036, recipe 1257443, 60 Favor; neither the
# client nor ForeverDB gives its standing), Waylaid Crate: Apprentice Textiles (248684: 40 Linen Cloth 2589 or
# 20 Light Leather 2318).
ACA = 2586
BAG = 1257443
TEXTILES_CRATE = 248684  # the empty crate: an item of its own on the house (or looted)


def test_offers_with_no_price_still_serve_favor_in_gold_and_the_way_from_zero():
    """sam-dumont/wow-mcp#653, sam-dumont/wow-mcp#654 as the demo has them: a house that prices a crate's materials but none of the offers' results,
    no standing recorded, no recipe list. The offers are served with what has no price named, Favor's gold
    price stays, and both the offer block and the pattern's plan give the climb from 0 reputation."""
    w = who(ranks={TAILORING: 200}, caps={TAILORING: 225}, known={}, reps=None, held={"bags": {}, "bank": {}},
            ids=set(), prices={2318: {"price_copper": 12, "days_ago": 1},
                               TEXTILES_CRATE: {"price_copper": 8000, "days_ago": 0}})
    fb = favor.buy_lines(w)
    assert fb["lines"] and all("no price for " in ln for ln in fb["lines"])
    assert fb["unpriced_offers"] == fb["offers_total"] and "per Favor" in fb["gold_per_favor"]
    assert fb["standing"]["from_zero"] and fb["standing"]["needs"] == "Friendly"
    assert "Friendly from 0 reputation (3,000 rep" in fb["standing"]["path"]
    # The empty crate is part of the cost: 80s + 20 Light Leather at 12c, and the line says both.
    assert fb["crate"].endswith("cheapest to buy whole: Waylaid Crate: Apprentice Textiles ~82s 40c "
                                "(empty crate ~80s at your house, 20 Light Leather ~2s 40c)")
    assert "empty crate ~80s" in fb["gold_per_favor"]
    looted = favor.buy_lines(who(ranks={TAILORING: 200}, caps={TAILORING: 225}, known={}, reps=None,
                                 held={"bags": {}, "bank": {}}, ids=set(),
                                 prices={2318: {"price_copper": 12, "days_ago": 1}}))
    assert "an unlisted crate is looted" in looted["gold_per_favor"]
    p = crafting.plan({"profession": "Tailoring", "spell_id": BAG}, None, w)
    assert p["recipe"]["state"] == "unknown"
    assert crafting.standing_path(p["recipe"], w)["from_zero"]
    assert p["action"].startswith("If you don't know it yet: Buy the plans at Mivin Shadowweave")
    assert "from 0 reputation" in p["action"]


def test_a_favor_pattern_takes_its_standing_from_its_price_tier_beside_yours():
    """sam-dumont/wow-mcp#622: no source gives a pattern's standing; its Favor price does (60: Friendly), labelled as derived."""
    w = who(ranks={TAILORING: 200}, caps={TAILORING: 225}, reps={ACA: (4, 1200)},
            held={"bags": {2318: 20}, "bank": {}}, ids={2318})
    p = crafting.plan({"profession": "Tailoring", "spell_id": BAG}, None, w)
    sel = p["recipe"]["selected"]
    assert sel["kind"] == "currency_vendor" and sel["price"] == "60 Merchant's Favor"
    assert sel["standing_words"] == ("needs Friendly with Azeroth Commerce Authority (its 60-Favor price tier); "
                                     "you are Neutral 1,200/3,000")
    assert sel["reputation"]["source"] == "derived from the Merchant's Favor price tier"
    assert sel["reputation"]["checked"] == "2026-12-07" and sel["standing"]["rep_to_go"] == 1800
    assert "Mivin Shadowweave" in p["action"] and "Waylaid Crate: Apprentice Textiles: you hold enough" in p["action"]
    friendly = crafting.recipe_state(TAILORING, BAG, who(reps={ACA: (5, 4200)}))["selected"]
    assert friendly["standing"]["met"] is True


def test_the_way_up_from_nothing_and_what_favor_costs_in_gold_come_from_the_rules_file():
    """0 rep: the first crate's one-time 2,000, then writs by rank (the rules file), never an invented number;
    Favor's gold price is the cheapest crate's materials at the house's prices over its Favor."""
    w = who(ranks={TAILORING: 200}, caps={TAILORING: 225}, reps={ACA: (4, 0)},
            held={"bags": {2318: 20}, "bank": {}}, ids={2318},
            prices={2318: {"price_copper": 12, "days_ago": 1}, TEXTILES_CRATE: {"price_copper": 8000, "days_ago": 0}})
    p = favor.path(w, ACA, favor.check(w.reps, ACA, "Friendly"))
    assert ("Friendly (3,000 rep to go): your first Waylaid Crate once for 2,000 rep, if not handed in yet "
            "(Waylaid Crate: Apprentice Textiles: you hold enough, empty crate ~80s at your house); then 1,000 rep from Craftsman's Writs: "
            "4 Artisan (300) or 5 Expert (225) or 6 Journeyman (175), each writ once (one-time quests since 2026-12-08)"
            ) in p["text"]
    gpf = p["gold_per_favor"]
    assert gpf["crate_copper"] == 8000
    assert gpf["copper"] * gpf["crate_favor"] == pytest.approx(gpf["fill_copper"] + gpf["crate_copper"],
                                                               abs=gpf["crate_favor"])
    v = favor.offer_value(next(int(i) for i, (sp, _r) in craftdata.reference()["patterns"].items()
                               if sp == BAG and favor.price_of(int(i), "Alliance")), "Alliance", w)
    assert v["favor"] == 60 and v["favor_copper"] == 60 * gpf["copper"]
    assert v["unpriced"]  # the bag's own price isn't in this fixture: said, not guessed


def test_the_price_tiers_two_sources_split_on_stay_open():
    """120 and 180 Favor ask Friendly for one profession and Honored for another: said as either."""
    g = favor.gate(250369, "Alliance")  # a 120-Favor alchemy recipe
    assert g["unknown"] and g["either"] == ["Friendly", "Honored"] and g["price"] == 120
    assert favor.words(g, {}, {ACA: (5, 4200)}) == ("Azeroth Commerce Authority: Friendly or Honored (the vendor "
                                                    "shows which); you are Friendly 1,200/6,000")
    assert favor.gate(250367, "Alliance")["standing"] == "Neutral"  # 45 Favor: no standing
    assert favor.gate(270888, "Alliance")["source"] == "ForeverDB addon Favor.lua rank"  # ForeverDB's own wins


def test_a_camp_standing_foreverdb_gives_is_checked_against_yours():
    """ForeverDB's `rank`: the Advertising License Application (270888) needs Honored."""
    g = favor.gate(270888, "Alliance")
    chk = favor.check({ACA: (5, 4200)}, g["faction_id"], g["standing"])
    assert favor.words(g, chk) == "needs Honored with Azeroth Commerce Authority; you are Friendly 1,200/6,000"
    assert chk["met"] is False and chk["rep_to_go"] == 4800


def test_the_reputation_a_hand_in_gave_is_measured_from_your_own_readings():
    """sam-dumont/wow-mcp#622: no source gives the camps' reputation per writ or crate, so it is the character's own: a
    reading before and after exactly one hand-in. A hand-in with no reading before it, two hand-ins between
    two readings, or a reading long after, measure nothing."""
    def rep(t, pts, gained=None):
        return {"_time": t, "feed": "wow-recorder", "kind": "rep", "faction_id": ACA, "reaction": 4,
                "standing": pts, **({"rep_gained": gained} if gained is not None else {})}

    def hand_in(t, q):
        return {"_time": t, "feed": "wow-recorder", "kind": "turnin", "quest_id": q}

    rows = [hand_in("2026-12-01T10:00:00Z", 94232), rep("2026-12-01T10:00:02Z", 75),  # no reading before
            hand_in("2026-12-01T11:00:00Z", 94252), rep("2026-12-01T11:00:01Z", 150),  # +75
            hand_in("2026-12-01T12:00:00Z", 94260), hand_in("2026-12-01T12:01:00Z", 94261),
            rep("2026-12-01T12:01:01Z", 400),  # two hand-ins: which gave what is unknown
            hand_in("2026-12-01T13:00:00Z", 94262), rep("2026-12-01T13:00:01Z", 525),  # +125
            hand_in("2026-12-01T14:00:00Z", 94263), rep("2026-12-01T15:00:00Z", 600),  # an hour later: not its
            hand_in("2026-12-01T16:00:00Z", 94264), rep("2026-12-01T16:00:01Z", 675, gained=75)]
    got = geardungeons.turn_in_gains(rows)
    assert got == {ACA: {"gains": [[94252, 75], [94262, 125], [94264, 75]], "n": 3, "median": 75, "low": 75,
                         "high": 125}}
    assert geardungeons.turn_in_gains([hand_in("2026-12-01T10:00:00Z", 94232), rep("2026-12-01T10:00:02Z", 75)]) == {}

    w = who(reps={ACA: (5, 4200)}, held={"bags": {}, "bank": {}})
    chk = favor.check({ACA: (5, 4200)}, ACA, "Honored")
    w.turn_in_rep = got
    p = favor.path(w, ACA, chk)
    assert p["rep_per_turn_in"] == {"n": 3, "median": 75, "low": 75, "high": 125}
    assert "75 rep per hand-in (median of your 3, 75-125)" in p["text"]
    w.turn_in_rep = None
    p = favor.path(w, ACA, chk)
    assert p["rep_per_turn_in"] is None and "rep from Craftsman's Writs" in p["text"]  # the rules file's


def test_a_classic_gate_held_is_no_block():
    gates, teaches = craftdata.reference()["pattern_gates"], craftdata.reference()["patterns"]
    item = next(k for k in gates if len(craftdata.reference()["_teaches"][teaches[k][0]]) == 1)
    faction, standing = gates[item]
    spell = teaches[item][0]
    line = craftdata.recipe(spell)["p"]
    exalted = craftdata.Who(ranks={line: 300}, known={line: set()}, side="Horde", reps={faction: (8, 42000)})
    w = next(x for x in crafting.recipe_state(line, spell, exalted)["where"] if x.get("reputation"))
    assert w["standing"]["met"] and "you are Exalted" in w["standing_words"]


def test_the_offer_to_buy_first_says_its_sale_materials_favor_in_gold_and_net():
    """A camp pattern worth buying: what its craft sells for, its materials, its Favor in gold at the cheapest
    crate's price, the net a craft and the crafts to repay; a missing price is named, never guessed."""
    r = craftdata.recipe(BAG)
    prices = {r["i"]: {"price_copper": 50000, "days_ago": 1}, 2318: {"price_copper": 12, "days_ago": 1},
              TEXTILES_CRATE: {"price_copper": 100, "days_ago": 0},
              **{m: {"price_copper": 1000, "days_ago": 1} for m, _n in r["r"]}}
    w = who(ranks={TAILORING: 200}, caps={TAILORING: 225}, reps={ACA: (5, 3500)},
            held={"bags": {2318: 20}, "bank": {}}, ids={2318}, prices=prices)
    item = next(int(i) for i, (sp, _r) in craftdata.reference()["patterns"].items()
                if sp == BAG and favor.price_of(int(i), "Alliance"))
    line = favor.offer_line(favor.offer_value(item, "Alliance", w))
    assert line.startswith("Mageweave Reagent Bag (60 Favor = ~") and line.split(":")[0].endswith(", Friendly)")
    assert "sells 5g" in line and "net " in line and "repays in 1 craft" in line
    del prices[r["r"][0][0]]
    assert "no price for " in favor.offer_line(favor.offer_value(item, "Alliance", w))


def test_a_learn_step_with_trainers_is_a_trainer_recipe_even_when_it_names_an_item():
    """sam-dumont/wow-mcp#665: Polestar's Enchanting step 27 learns Enchant Boots - Minor Stamina
    (7863) from six trainers and also names the formula item (6376): taught
    by a trainer, priced as one, never "a formula you do not hold"."""
    w = who(ranks={333: 1}, caps={333: 300}, known={333: set()})
    entry, = (e for e in crafting.route(333, 1, 300, w)["learn"] if e["spell"] == 7863)
    assert entry["trainer"] is True and entry["copper"] == 1400 and "pattern" not in entry


def test_the_page_card_says_where_to_train_next_and_when_that_trainer_is_hard_to_reach():
    """The page's Professions card carries the professions tool's train_next (0.16.0 had it in the MCP only):
    Artisan Enchanting's only Alliance trainer is Annora, inside Uldaman."""
    gear = {"professions": [{"skill_id": 333, "name": "Enchanting", "rank": 230, "max_rank": 225},
                            {"skill_id": 197, "name": "Tailoring", "rank": 140, "max_rank": 150}]}
    crafting.describe_professions(gear, [], {}, side="Alliance")
    ench, tail = (p["train_next"] for p in gear["professions"])
    assert ench["hard"] and ench["trainer"]["name"] == "Annora" and "Uldaman" in ench["say"]
    assert not tail["hard"] and tail["name"] == "Expert" and tail["trainer"]["zone"]
