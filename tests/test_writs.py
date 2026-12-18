"""The Craftsman's Writs view (wow_forever_coach.writs, sam-dumont/wow-mcp#708) over the real writ data (forever-reference `writs`) and turn-in
places (route-reference `places.npc`), with a made-up house."""
from wow_forever_coach import craftdata, quests, writs

BOMB_QUEST, BOMB_WRIT, BOMB, RAZZERIC = 94236, 264036, 4380, 4706


def who(**kw) -> craftdata.Who:
    base = {"ranks": {202: 200}, "known": {202: set()}, "side": "Alliance", "held": {"bags": {}, "bank": {}},
            "ids": set(), "reps": {}, "prices": {}}
    return craftdata.Who(**{**base, **kw})


def test_a_writ_names_its_item_its_turn_in_and_where_that_npc_stands():
    w = writs.table()[BOMB_QUEST]
    # forever-db's objectives and ender; the 75 rep is Polestar's Merchant's Favor guide's.
    assert (w["writ"], w["item"], w["count"], w["ends"], w["rep"]) == (BOMB_WRIT, BOMB, 1, [RAZZERIC], 75)
    # The two NPCs sam-dumont/wow-mcp#708 found with no place: a continent frame (Swamp of Sorrows) and two overlapping zone
    # rectangles (Thousand Needles, Tanaris) left them out; the client's map overlays place them.
    rizzle, bullets = writs.turn_in(4720), writs.turn_in(262379)
    assert (rizzle["zone"], rizzle["continent"]) == ("Thousand Needles", "Kalimdor")
    assert (bullets["zone"], bullets["continent"]) == ("Swamp of Sorrows", "Eastern Kingdoms")
    placed = {e for x in writs.table().values() for e in x["ends"]}
    assert all(writs.turn_in(n)["zone"] for n in placed)


def test_one_view_prices_sorts_marks_held_and_groups_the_set_by_turn_in():
    ws = list(writs.table().values())
    sale = ws[:8]
    prices = {w["writ"]: {"price_copper": 1000 * (i + 1), "listed": 2} for i, w in enumerate(sale)}
    prices.update({w["item"]: {"price_copper": 500} for w in sale})
    bag, log = ws[20], ws[30]
    v = writs.view(who(prices=prices, held={"bags": {bag["writ"]: 1}, "bank": {}}, ids={bag["writ"]}),
                   {log["quest"]})
    assert next(iter(v)) == "model" and v["model"] == writs.MODEL
    assert v["standing"]["next_standing"] == "Friendly" and v["standing"]["rep_to_go"] == 3000
    assert {h["have"] for h in v["held_writs"]} == {"in your bags or bank", "in your quest log"}
    assert all(h["turn_in"] for h in v["held_writs"])
    priced = [r for r in v["writs"] if not r.get("have")]
    assert len(priced) == 8 and all(r["total_copper"] == r["writ_copper"] + 500 for r in priced)
    per = [r.get("copper_per_rep") or r["copper_per_rep_range"][1] for r in priced]
    assert per == sorted(per)
    s = v["cheapest_set"]
    assert s["writs"] == 8 and s["short_rep"] > 0 and s["copper"] == sum(r["total_copper"] for r in priced)
    # Grouped by continent, then zone: each continent's stops together, the travel said as zones and continents.
    conts = [x["continent"] for x in s["stops"]]
    runs = [c for i, c in enumerate(conts) if i == 0 or conts[i - 1] != c]
    assert runs == list(dict.fromkeys(conts)) and "continent" in s["travel"]
    assert len(s["order"]) == 8


def test_the_item_comes_from_the_bags_or_a_known_recipe_when_cheaper():
    sp, r = next((int(k), r) for k, r in craftdata.reference()["recipes"].items() if r.get("i") == BOMB)
    mats = {i: {"price_copper": 1} for i, _n in r["r"]}
    w = who(ranks={202: 125}, known={202: {sp}}, prices={BOMB: {"price_copper": 99999}, **mats})
    got = writs.item_cost(BOMB, 1, w)
    assert got["via"] == "craft" and got["spell_id"] == sp and got["copper"] < 99999
    held = who(held={"bags": {BOMB: 1}, "bank": {}})
    assert writs.item_cost(BOMB, 1, held) == {"copper": 0, "via": "held", "held": 1}


def test_a_writ_taken_again_after_its_hand_in_is_in_the_log():
    rows = [{"quest_id": BOMB_QUEST, "kind": "accept", "t": "2026-12-07T10:00"},
            {"quest_id": BOMB_QUEST, "kind": "turnin", "t": "2026-12-07T11:00"},
            {"quest_id": BOMB_QUEST, "kind": "accept", "t": "2026-12-08T10:00"}]
    assert quests.in_log(rows, {BOMB_QUEST}) == {BOMB_QUEST}
    assert quests.in_log(rows[:2], {BOMB_QUEST}) == set()



def test_the_characters_own_hand_in_gives_the_writs_exact_reputation():
    """Measured in game, 2026-12-08: the Recorder logs the hand-in and the camp's rep reading at the same second
    (`turnin ... 94230 c 257304 ...` then `rep ... 2586 4 2150 75`). Parsed as the shipper parses them and joined
    by wow_forever_coach.gear.dungeons.turn_in_gains, Explosive Sheep is 75 exact; a writ not handed in keeps the rules' range."""
    from shipper import wow_stats as S
    from wow_forever_coach.gear import dungeons as geardungeons

    t = "2026-12-08T20:00:00Z"
    turnin = S.parse_record("turnin", ["94230", "c", "257304", "1417", "3405", "2327", "50", "0", "0"])
    rep = S.parse_record("rep", ["2586", "4", "2150", "75"])
    rows = [{"_time": t, "feed": "wow-recorder", "kind": "turnin", **turnin},
            {"_time": t, "feed": "wow-recorder", "kind": "rep", **rep}]
    w = who(turn_in_rep=geardungeons.turn_in_gains(rows))
    assert writs.measured(w) == {94230: 75}
    got = writs._rep(writs.table()[94230], writs.measured(w))
    assert got["rep"] == 75 and got["rep_from"].startswith("measured")
    other = next(x for x in writs.table().values() if not x["rep"])
    assert writs._rep(other, writs.measured(w))["rep_range"] == [175, 300]  # by rank since 2026-12-08
