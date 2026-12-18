"""The Dungeons panel (wow_forever_coach.plan.dungeonview) on the planner's real-shaped
inputs: Testpriest (Gnome priest 32, two dungeons run) and Testhunter (Dwarf hunter
1, nothing run, every slot nearly empty), plus the gear and the quests it
reads (wow_forever_coach.gear.dungeons.instance_loot, facts.dungeon_quests)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from wow_forever_coach import route
from wow_forever_coach.analysis import kb
from wow_forever_coach.gear import dungeons as geardungeons
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.plan import dungeonview as V
from wow_forever_coach.plan import facts, vsguide


def load(name):
    """A derived fixture (tests/derived.py), for helpers outside a fixture."""
    from tests.derived import load as derived

    return derived(name)


@pytest.fixture(scope="module")
def priest(derived):
    return derived("plan-inputs.json.gz")


@pytest.fixture(scope="module")
def hunter(derived):
    return derived("plan-inputs-level1.json.gz")


def by_name(view):
    return {b["name"]: b for b in view["dungeons"]}


def test_priest_one_block_per_dungeon_that_matters(priest):
    v = V.build(priest)
    names = by_name(v)
    # Both dungeons he ran, Polestar's names matched to the game's.
    assert {"Blackfathom Deeps", "The Stockade"} <= set(names)
    for n in ("Blackfathom Deeps", "The Stockade"):
        assert names[n]["state"] == "run" and names[n]["history"]
    # In range now, or opening within five levels; nothing far above.
    for b in v["dungeons"]:
        assert b["state"] == "run" or b["min"] <= 32 + V.OPENS_WITHIN
        # opens_at: the door's level where a source gives one, never the Group Finder's minimum (sam-dumont/wow-mcp#663).
        door = vsguide.door(V.areas().get(str(b["area_id"])) or {}) if b["area_id"] else None
        assert b["opens_at"] == (door if door is not None and door > 32 else None)
        # The entrance links the zone page; a Forever dungeon the client's
        # tables don't list (the KB's), a search.
        if b["area_id"] is None:
            assert b["zone_url"] == "https://www.wowhead.com/forever/search?q=" + b["name"].replace(" ", "%20")
        else:
            assert b["zone_url"] == f"https://www.wowhead.com/forever/zone={b['area_id']}"
        # The name links Wowhead's dungeon guide when there is exactly one.
        if len(b["guides"]) == 1:
            assert b["url"] == b["guides"][0]["url"]
            assert b["url"].startswith("https://www.wowhead.com/forever/guide/")
        else:
            assert b["url"] == b["zone_url"]
    json.dumps(v)


def test_drops_obtained_or_missing_with_boss_and_chance(priest):
    for b in V.build(priest)["dungeons"]:
        for d in b["drops"]:
            assert d["state"] in ("obtained", "missing")
            assert (d["state"] == "obtained") == bool(d["where"])
            if d["state"] == "missing":
                assert d["gain"] > 0  # only real upgrades are "missing"
            assert d["url"] == f"https://www.wowhead.com/forever/item={d['item_id']}"
            for src in d["drops"]:
                assert src["npc_id"] is None or src["url"].endswith(f"npc={src['npc_id']}")
        missing = [d for d in b["drops"] if d["state"] == "missing"]
        # The missing ones lead, the ones he can wear now first, by the gain
        # weighed by who the item is built for (wow_forever_coach/gearfit.py).
        assert b["drops"][:len(missing)] == missing
        now = [d["value"] for d in missing if d["now"]]
        assert now == sorted(now, reverse=True)
        assert all(d["value"] <= d["gain"] + 0.01 and d["fit"]["label"] for d in missing)
    bfd = by_name(V.build(priest))["Blackfathom Deeps"]
    # The scepter he wears is a BFD quest reward: obtained, worn.
    assert any(d["state"] == "obtained" and d["where"] == "worn" for d in bfd["drops"])


def test_quests_have_a_state_and_who_gives_them(priest):
    stock = by_name(V.build(priest))["The Stockade"]
    states = {q["state"] for q in stock["quests"]}
    assert "done" in states
    for q in stock["quests"]:
        assert q["state"] in ("done", "open", "new")
        assert q["url"] == f"https://www.wowhead.com/forever/quest={q['quest_id']}"
        assert q["starts"] and all(w["url"] for w in q["starts"] if w["kind"] == "npc")
        assert q["xp_now"] is None if q["state"] == "done" else True


def test_trip_value_is_measured_or_says_not(priest):
    v = by_name(V.build(priest))
    stock = v["The Stockade"]["trip"]
    trip = next(t for t in priest["trips"] if "Stockade" in t["dungeon"])
    assert stock["measured"] and stock["n"] == 1
    assert stock["inside_s"] == round(trip["inside_s"]) and stock["xp_kills"] == trip["xp_inside"]
    # Another run: the shared estimate's, the same number as the line.
    g = v["The Stockade"]["gain"]
    assert (stock["again_s"], stock["again_xp"], stock["again_xp_per_hour"]) == (g["run_s"], g["xp"],
                                                                               g["xp_per_hour"])
    for b in v.values():
        if b["state"] != "run":
            assert "xp_per_run" not in b["trip"]  # Forever's XP isn't Classic's: only his own measure


def test_verdicts_weigh_more_than_xp(priest):
    v = by_name(V.build(priest))
    for b in v.values():
        assert b["value"] in ("high", "some", "none") and b["verdict"] and b["why"]
        assert "questing" not in b["verdict"]
    bfd = v["Blackfathom Deeps"]
    # Its drops decide, not its XP: a loop for gear when a clear is expected to bring HIGH_GAIN_SHARE of what
    # the priest wears, else only with a group. Which side it falls on moves with ForeverDB.net's drop rates
    # (2.4 points a clear on 2026-12-03's data, 6.8 on 12-04's), so it is read from the panel's own figure.
    # The verdict counts only the drops worth farming on this run (gearsources.action_source), a part of the
    # panel's known_gain_per_clear: a loop needs that figure over the line, under it never loops.
    loop = bfd["gain"]["known_gain_per_clear"] >= priest["gear_score"] * V.HIGH_GAIN_SHARE / 100
    assert (bfd["verdict"], bfd["value"]) in (("worth a loop for gear", "high"), ("only if a group is going", "some"))
    assert loop or bfd["verdict"] != "worth a loop for gear"
    assert "missing drop upgrade" in bfd["why"]
    # Nothing left: the plain "done".
    g = copy.deepcopy(priest)
    g["dungeon_loot"] = {}
    g["quests_done"] = sorted({*g["quests_done"], *(q["quest_id"] for d in g["dungeon_quests"].values()
                                                    for q in d["quests"])})
    g["mount"] = {}
    b = by_name(V.build(g))["Blackfathom Deeps"]
    assert (b["verdict"], b["why"], b["value"]) == ("done", "nothing left for you", "none")


def test_hunter_low_level_dwarf_hunter(hunter):
    v = V.build(hunter)
    assert v["class"] == "HUNTER" and v["faction"] == "Alliance"
    blocks = v["dungeons"]
    # Below every dungeon: the first ones that open for his side.
    assert len(blocks) == V.NEXT_UP and all(b["state"] == "soon" for b in blocks)
    assert "Ragefire Chasm" not in by_name(v)  # the Horde's city dungeon
    assert all(b["verdict"].startswith(V.opens_words(V.areas()[str(b["area_id"])], b["min"])) for b in blocks)
    assert not any("opens at" in b["verdict"] or "not open" in b["verdict"] for b in blocks)
    # One that players go to later than it opens says when, and he levels to that.
    for b in blocks:
        go = b["levels"]["ideal"]["from_level"] if b["levels"]["ideal"] else b["min"]
        assert (f"players usually go from {go}" in b["verdict"]) == (go > b["min"]), b["verdict"]
        assert b["next"]["level"] == go
    drops = [d for b in blocks for d in b["drops"]]
    assert drops and all(d["state"] == "missing" for d in drops)
    assert any(d["slot_name"] == "Ranged" for d in drops)  # a hunter's
    quests = [q for b in blocks for q in b["quests"]]
    assert quests and all(q["state"] == "new" for q in quests)


def test_instance_loot_scores_everything_a_dungeon_gives():
    ref = gearrefdata.reference()
    if not ref.available:
        pytest.skip(ref.why)
    sheet = {"class": "HUNTER", "race": "Dwarf", "faction": "Alliance", "items": []}
    loot = geardungeons.instance_loot(ref, sheet, level=1)
    wc = loot["718"]  # Wailing Caverns
    assert wc and all(i["fills_empty"] and i["gain"] == i["score"] for i in wc)
    assert all(i["drops"] or i["quests"] for i in wc)
    # A level-60 dungeon's items too, whatever his level.
    assert "2017" in loot


def test_dungeon_quests_by_side():
    k = kb.build({"KB_GAME_TABLES": "off"})
    ally = facts.dungeon_quests(k, "Alliance", {})
    horde = facts.dungeon_quests(k, "Horde", {})
    assert not ally["2437"]["quests"] and ally["2437"]["other_side"]  # Ragefire Chasm
    assert horde["2437"]["quests"]
    assert all(q["side"] in ("Alliance", "Both", None) for d in ally.values() for q in d["quests"])
    q166 = next(q for q in ally["1581"]["quests"] if q["quest_id"] == 166)  # The Defias Brotherhood
    assert q166["starts"] == [{"kind": "npc", "id": 234, "name": "Gryan Stoutmantle"}] and q166["xp"]


# ---------------------------------------------------------------- actionable: where, what blocks, next


def test_every_block_says_where_and_what_next(priest, hunter):
    for inp in (priest, hunter):
        for b in V.build(inp)["dungeons"]:
            e = b["entrance"]
            # Polestar's curated entrance, with its source, for every dungeon shown here; the KB's
            # for the new ones the client doesn't list (its source stays in the data, off the page).
            assert e and e["zone"] and (e["x"] is not None and e["source"] or b["area_id"] is None)
            assert b["next"]["do"] in ("handin", "pickup", "level", "go", "join", "none")
            if b["state"] == "soon":
                # The level to reach is when players go, not the opening.
                go = b["levels"]["ideal"]["from_level"] if b["levels"]["ideal"] else b["min"]
                assert b["next"] == {"do": "level", "level": go, "to_go": go - inp["level"],
                                     "meanwhile": b["next"]["meanwhile"]}
            for q in b["quests"]:
                assert q["blocked"] == bool(q["needs"] or q.get("prerequisite_unavailable")
                                            or q.get("pickup_unknown") or (q["state"] == "new"
                                                           and (q["min_level"] or 0) > inp["level"]))


def test_places_come_from_the_guides_not_a_guess(priest):
    bfd = by_name(V.build(priest))["Blackfathom Deeps"]
    assert bfd["entrance"]["zone"] == "Ashenvale" and bfd["entrance"]["flight"]["name"] == "Astranaar"
    q = next(q for q in bfd["quests"] if q["quest_id"] == 1275)
    # Gershala Nightwhisper in Auberdine (the Darkshore guide's point): the
    # Felwood map's rectangle holds that spot too, and isn't the answer.
    assert q["starts"][0]["zone"] == "Darkshore"
    # Worth a loop for gear (test_verdicts_weigh_more_than_xp): pick up the open quest before entering. Only if
    # a group is going: join one, at the guides' entrance.
    if bfd["value"] == "high":
        assert bfd["next"] == {"do": "pickup", "quest_id": q["quest_id"], "name": q["name"]}
    else:
        assert bfd["next"] == {"do": "join", "where": bfd["entrance"]["zone"]}


def test_unmet_prerequisites_block_a_quest(priest):
    stock = by_name(V.build(priest))["The Stockade"]
    q = next(q for q in stock["quests"] if q["name"] == "Bazil Thredd")
    assert q["blocked"] and q["needs"] and all(n["state"] != "done" for n in q["needs"])


def test_forevers_new_dungeons_come_from_the_client(priest):
    """The Drowned City was missing from the client tables we read (forever-db's
    build, 1.60.1.70532) and came from the KB's dungeon.forever_new; the
    newest build lists it, so its way in is Polestar's recording, with the
    KB's "what to bring" on top, and its range the KB's curated one
    (tools/forever_reference/export.py curated_ranges). A level 32 sees it
    opening at its bottom, and levels to when players go."""
    names = by_name(V.build(priest))
    d = names["The Drowned City"]
    lo, hi = kbrules.static_rule("dungeon.forever_new")["value"]["The Drowned City"]["levels"]
    # No source gives its door's level: no opens_at, never the range's bottom (sam-dumont/wow-mcp#663).
    assert (d["min"], d["max"], d["state"], d["opens_at"], d["area_id"]) == (lo, hi, "soon", None, 16550)
    assert d["entrance"]["zone"] == "Stranglethorn Vale" and (d["entrance"]["x"], d["entrance"]["y"]) == (21.6, 27.7)
    assert d["entrance"]["flight"]["name"] == "Booty Bay"  # Testpriest is Alliance
    assert "underwater" in d["entrance"]["prep"]
    go = vsguide.from_level(V.areas()[str(d["area_id"])])
    assert d["next"] == {"do": "level", "level": go, "to_go": go - 32, "meanwhile": None}
    assert d["levels"]["can_enter"] == lo and f"Group Finder from {lo}" in d["levels"]["text"]
    # Every dungeon of the KB's list is the client's now: no "kb:" row left.
    assert V.kb_areas() == {}


def test_a_dungeon_the_client_lacks_comes_from_the_kb():
    """The KB's rows for a dungeon no client table lists (the case before
    build 1.60.1.70888): range, zone, the way in, the citation."""
    d = V.kb_areas({})["kb:drownedcity"]
    assert (d["levels"], d["zone"], d["map"]) == ([35, 40], "Stranglethorn Vale", None)
    assert (d["entrance"]["x"], d["entrance"]["y"]) == (21, 28)
    assert d["rule"]["source_url"].startswith("https://worldofwarcraft.blizzard.com/")
    way = V.kb_entrance(d, "Alliance")
    assert way["flight"]["name"] == "Booty Bay" and "underwater" in way["prep"]


def test_no_kb_rule_the_client_still_lists_them(priest, monkeypatch):
    monkeypatch.setattr(kbrules, "static_rule", lambda n: None)
    assert V.kb_areas() == {} and "The Drowned City" in by_name(V.build(priest))


def _stockade_with_pre(priest):
    """The Stockade for Testpriest with the quest facts rebuilt from the KB
    (the saved inputs predate the prerequisites' starters)."""
    inp = copy.deepcopy(priest)
    k = kb.build({"KB_GAME_TABLES": "off"})
    # The saved quests plus the prerequisites' starters the KB gives. Bazil
    # Thredd is in the saved Stockade (Polestar's route picks it up); the
    # KB alone files it under Stormwind, so ask for it through a run.
    fresh = facts.dungeon_quests(k, "Alliance", {"The Stockade": {"pickups": [389]}})
    pre = {q["quest_id"]: q["pre"] for d in fresh.values() for q in d["quests"]}
    for d in inp["dungeon_quests"].values():
        for q in d["quests"]:
            q["pre"] = pre.get(q["quest_id"], {})
    stock = by_name(V.build(inp))["The Stockade"]
    return next(q for q in stock["quests"] if q["name"] == "Bazil Thredd")


def test_a_blocked_quest_says_how_to_get_its_prerequisite(priest):
    q = _stockade_with_pre(priest)
    assert q["blocked"]
    n = next(n for n in q["needs"] if n["name"] == "The Unsent Letter")
    # The letter starts it, and Edwin VanCleef drops the letter.
    assert [(w["kind"], w["name"]) for w in n["starts"]] == [("item", "An Unsent Letter")]
    assert [(w["kind"], w["name"]) for w in n["drops"]] == [("npc", "Edwin VanCleef")]
    assert n["url"].endswith("quest=373")
    assert "found" not in n  # a creature drops the letter: nothing lies in the world


def test_an_item_lying_in_the_world_is_found_not_dropped():
    """Lonebrow's Journal (1100) starts from Henrig Lonebrow's Journal, an
    item whose only source is an object of the same name (the journal on
    the ground): it goes under "found", never under "drops", so no page says
    the journal drops from the journal."""
    k = kb.build({"KB_GAME_TABLES": "off"})
    fresh = facts.dungeon_quests(k, "Alliance", {})
    crone = next(q for d in fresh.values() for q in d["quests"] if q["quest_id"] == 1101)
    how = crone["pre"]["1100"]
    assert [(w["kind"], w["id"]) for w in how["starts"]] == [("item", 5791)]
    assert how["drops"] == []
    assert [(w["kind"], w["id"], w["name"]) for w in how["found"]] == \
        [("object", 19861, "Henrig Lonebrow's Journal")]

def _caster_at_30(priest):
    """Testpriest's inputs at level 30, his own worn gear (the advice answer's
    slots), the dungeon items scored afresh for that sheet, and none of
    City of Dalaran's or the Stockade's quests handed in."""
    ref = gearrefdata.reference()
    if not ref.available:
        pytest.skip(ref.why)
    worn = load("gear-priest.json.gz")
    items = [{"slot": s["slot"], "item_id": s["current"]["item_id"]} for s in worn["slots"] if s.get("current")]
    sheet = {"class": "PRIEST", "race": "Gnome", "faction": "Alliance", "items": items}
    inp = copy.deepcopy(priest)
    inp["level"], inp["upgrades"] = 30, []
    inp["dungeon_loot"] = geardungeons.instance_loot(ref, sheet, level=30)
    theirs = {q["quest_id"] for aid in ("16544", "717") for q in inp["dungeon_quests"].get(aid, {}).get("quests", [])}
    inp["quests_done"] = [q for q in inp["quests_done"] if q not in theirs]
    return inp


def test_dalaran_quest_rewards_for_a_caster_at_30(priest):
    """City of Dalaran's quests are picked up in Stormwind and Silverpine
    (Polestar zones them by their giver); forever-db zones them in the
    dungeon, so their rewards are the dungeon's: the panel lists the ones
    that beat what he wears, with the quest and who gives it."""
    inp = _caster_at_30(priest)
    dal = [i for i in inp["dungeon_loot"]["16544"] if i["quests"]]
    assert {q["quest_id"] for i in dal for q in i["quests"]} & {92456, 92489}
    b = by_name(V.build(inp))["City of Dalaran"]
    rw = b["quest_rewards"]
    assert rw and all(r["gain"] > 0 for r in rw)
    # ForeverDB's Leveling weights (Stamina first): the cloak beats his, the
    # Violet Sash (Intellect and spell power) doesn't.
    cloak = next(r for r in rw if r["name"] == "Vine Pruner's Cloak")
    assert cloak["quest"]["name"] == "A Green Sample" and cloak["quest"]["state"] in ("new", "open")
    assert cloak["quest"]["starts"] and cloak["url"].endswith("item=279835")
    # One per quest, and the quest says it pays an upgrade.
    assert len({r["quest"]["quest_id"] for r in rw}) == len(rw)
    q = next(q for q in b["quests"] if q["quest_id"] == 92456)
    assert q["rewards"] and q["rewards"][0]["state"] == "missing"
    # The Overview's dungeon move gets the same list.
    move = {"kind": "dungeon", "zone": {"name": "City of Dalaran"}, "text": "City of Dalaran drops 2 upgrades."}
    m = V.with_gain([move], V.build(inp))[0]
    assert m["quest_rewards"] == rw and "Vine Pruner's Cloak" in m["text"]


def test_quest_rewards_respect_the_class_and_spec_the_drop_list_does(priest):
    """A reward made for another class is no recommendation (a melee sword
    for a mage); one for another spec of his class stays, saying so."""
    inp = _caster_at_30(priest)
    base = {r["name"]: r for r in by_name(V.build(inp))["City of Dalaran"]["quest_rewards"]}
    cloak = base["Vine Pruner's Cloak"]
    fit = {"for_you": "class", "factor": 0.75, "label": "Made for warriors, not for a priest"}

    def with_fit(f):
        i = copy.deepcopy(inp)
        for it in i["dungeon_loot"]["16544"]:
            if it["item_id"] == cloak["item_id"]:
                it["fit"] = f
        for u in i["upgrades"]:
            if u["item_id"] == cloak["item_id"]:
                u["fit"] = f
        return i

    b = by_name(V.build(with_fit(fit)))["City of Dalaran"]
    assert "Vine Pruner's Cloak" not in {r["name"] for r in b["quest_rewards"]}
    move = {"kind": "dungeon", "zone": {"name": "City of Dalaran"}, "text": "City of Dalaran drops 2 upgrades."}
    assert "Vine Pruner's Cloak" not in V.with_gain([move], V.build(with_fit(fit)))[0]["text"]
    # The quest no longer counts as paying an upgrade.
    assert b["gain"]["upgrades"] < by_name(V.build(inp))["City of Dalaran"]["gain"]["upgrades"]
    # Another spec of his class: listed, with the note.
    spec = {"for_you": "spec", "factor": 0.9, "label": "Not made for your spec"}
    b = by_name(V.build(with_fit(spec)))["City of Dalaran"]
    assert "Vine Pruner's Cloak" in {r["name"] for r in b["quest_rewards"]}
    text = V.with_gain([move], V.build(with_fit(spec)))[0]["text"]
    assert "Vine Pruner's Cloak" in text and "; not made for your spec)" in text


def test_classic_dungeon_quests_given_outside_pay_too(priest):
    """The same for a Classic dungeon whose quests are given in town: the
    Stockade's (Redridge, Duskwood, Wetlands givers). Testpriest wears all
    three rewards, so they are his (worn), and nothing is left to take."""
    b = by_name(V.build(_caster_at_30(priest)))["The Stockade"]
    worn = {q for d in b["drops"] if d["where"] == "worn" for q in d["quests"]}
    assert {377, 378, 386} <= worn and not b["quest_rewards"]
    assert next(q for q in b["quests"] if q["quest_id"] == 377)["rewards"][0]["where"] == "worn"


def test_planner_files_quest_rewards_under_their_dungeon():
    """The MCP's dungeon list (estimate.dungeon_items) files a quest reward
    under the dungeon the quest is done in, not its giver's city."""
    from wow_forever_coach.plan import estimate as E

    up = {"name": "Violet Sash", "item_id": 251962, "gain": 14.5, "sources": [
        {"kind": "quest", "quest_id": 92489, "name": "Power Overwhelming", "zone": "Stormwind City", "dungeon": True}]}
    d = E.dungeon_items({"upgrades": [up]})
    assert list(d) == ["City of Dalaran"] and d["City of Dalaran"]["quests"][0]["quest_id"] == 92489


# Forever's newest dungeons that no item data covers yet: their loot from
# the research notes (data/kb/research/dungeons.json, read as shipped).
KB_ONLY = ("The Drowned City", "Blackmaw Hold", "Krol'dok Stronghold", "Alcaz Prison", "Shaper's Terrace")


def test_a_dungeon_without_loot_data_lists_the_notes_drops(priest, monkeypatch):
    # The notes' words alone: the game's own tables (data/game-items.json)
    # know these drops since 2026-11-24, and this is about a dungeon whose
    # loot no item data covers. The names as they were: forever-db's and
    # Polestar's.
    import json

    from wow_forever_coach import forever, redact
    from wow_forever_coach.plan import kbloot

    root = Path(__file__).resolve().parents[2]
    polestar = json.loads((root / "data" / "gear-reference.json").read_text(encoding="utf-8"))["names"]
    known: dict[str, int] = {}
    for k, v in [*((forever.data() or {}).get("items") or {}).items(), *polestar.items()]:
        known.setdefault(str(v).lower(), int(k))
    # forever-db 2026.11.2 names every one of the dungeon's drops: all but
    # one left out, so both paths (known by name, the notes' word alone) run.
    notes = {d["name"].lower() for d in kbloot.drops("The Drowned City")}
    known = {n: i for n, i in known.items() if n not in notes or n == "briny sash"}
    monkeypatch.setattr(kbloot, "_ids", lambda: known)

    # forever-db 2026.11.2 has the Drowned City's loot: taken out, so the
    # dungeon stands for one no item data covers yet.
    inp = copy.deepcopy(priest)
    inp["dungeon_loot"] = {k: v for k, v in (inp.get("dungeon_loot") or {}).items() if k != "16550"}
    b = by_name(V.build(inp))["The Drowned City"]
    assert b["drops"] == [] and b["state"] == "soon"
    kbd = {d["name"]: d for d in b["kb_drops"]}
    assert len(kbd) == 23 and {d["confidence"] for d in kbd.values()} == {"low"}
    assert [n for n, d in kbd.items() if d["boss"] == "Zul'Alai"] == [
        "Berserker Shackles", "Oathbound Bracers", "Bloodslash Axe"]
    # "The wiki adds" an item to a boss: still that boss's.
    assert kbd["Linken's Boots of Iron"]["boss"] == "Primeval Elemental"
    assert kbd["Gill's Gills"]["boss"] == "Gill"  # "Rare Gill"
    # Known by name: its ID; the rest by name and boss, no ID, not dropped.
    assert kbd["Briny Sash"]["item_id"] == 274605
    assert kbd["Serpentbane Crown"]["item_id"] is None and kbd["Serpentbane Crown"]["boss"] == "Min'loth the Serpent"
    # A shadow priest at 32: cloth and caster pieces are his; mail, a tank
    # shield and the melee ring aren't; a saber the notes say nothing of: unknown.
    assert kbd["Robe of the Drowned"]["fit"] is True and kbd["Priestess Cloak"]["fit"] is True
    assert kbd["Viscera Spaulders"]["fit"] is False and kbd["Maw of Min'loth"]["fit"] is False
    assert kbd["Knucklebone Ring"]["fit"] is False and kbd["Dreadfrost Saber"]["fit"] is None
    fits = [d["fit"] for d in b["kb_drops"]]
    assert fits == sorted(fits, key=lambda f: {True: 0, None: 1, False: 2}[f])
    # 6 since 2026-11-24: Briny Sash, known by its ID, is judged on the game's
    # own stats now (a healer's sash), not the notes' words.
    assert b["kb_fit"] == 6
    assert b["verdict"].startswith(f"Group Finder from {b['min']}") and b["value"] == "some"
    # forever-db 2026.12.1 zones the dungeon's quests there too ("... and 5 quests"): the drops are this test's.
    assert b["why"].startswith("waiting there: 6 drops made for you")
    # The sealed page keeps the list (wow_forever_coach.redact).
    z = redact.zogzog("dungeons", {"dungeons": [b]})["dungeons"][0]
    assert z["kb_fit"] == 6 and z["kb_drops"][0].keys() >= {"name", "boss", "item_id", "fit", "confidence"}


def test_a_dungeon_with_loot_data_never_takes_the_notes(priest):
    view = by_name(V.build(copy.deepcopy(priest)))
    for name in ("City of Dalaran", "Excavation Site: Wetlands"):
        assert view[name]["drops"] and view[name]["kb_drops"] == []


def test_the_notes_drops_for_a_warrior_are_plate_and_tank_pieces(priest):
    inp = copy.deepcopy(priest)
    inp["level"] = 44
    inp["who"] = {**inp["who"], "class": "WARRIOR"}
    inp["gear_spec"] = "Protection"
    inp["dungeon_loot"] = {}
    b = by_name(V.build(inp)).get("Krol'dok Stronghold")
    assert b is not None
    mine = {d["name"] for d in b["kb_drops"] if d["fit"]}
    assert {"Krol'dok Warplate Chest", "Warplate Legplates", "Zarmok's Plated Signet"} <= mine
    assert not mine & {"Shadecaster's Leggings", "Shadowlight Athame", "Chain of Binding"}


@pytest.mark.parametrize("name", KB_ONLY)
def test_every_kb_only_dungeon_reads_as_items(name):
    from wow_forever_coach.plan import kbloot

    got = kbloot.drops(name)
    assert len(got) >= 15
    names = [d["name"] for d in got]
    assert len(names) == len(set(names))
    for d in got:
        # Items, not the notes' headings, recipes or role words.
        assert d["name"][0].isupper() and ":" not in d["name"] and " / " not in d["name"]
        assert d["boss"] is None or d["boss"].lower() not in kbloot.GROUPS | kbloot.RECIPES
        assert d["armour"] in (None, *kbloot.ARMOUR)


@pytest.mark.parametrize("cls,eligible", [("MAGE", True), ("PRIEST", False), (None, False)])
def test_arcane_refreshment_in_the_checklist_and_trip(priest, cls, eligible):
    inp = {**priest, "level": 60, "xp": 0, "xp_max": 0, "who": {**priest["who"], "class": cls},
           "open_quests": [], "quests_done": []}
    east = by_name(V.build(inp))["Dire Maul: East"]
    assert (7463 in {q["quest_id"] for q in east["quests"]}) == eligible
    assert (7463 in {q["quest_id"] for q in east["gain"]["quests"]}) == eligible


@pytest.mark.parametrize("side,own,nearest,pre", [
    ("Alliance", {5144, 5497}, 5497, 7482),
    ("Horde", {4568, 5885}, 4568, 7481),
])
def test_trip_directions_use_this_sides_stop(side, own, nearest, pre):
    from wow_forever_coach import route
    from wow_forever_coach.plan import tripcost

    trips = route.reference().trips
    who = {"faction": side, "race": "Gnome" if side == "Alliance" else "Scourge", "class": "MAGE"}
    data = facts.dungeon_quests(kb.build({"KB_GAME_TABLES": "off"}), side, {})
    inp = {"who": who, "level": 46, "dungeon_quests": data}
    rows = V.quests_for(inp, "1176", [])
    q = next(q for q in rows if q["quest_id"] == 2861)
    assert {w["id"] for w in q["starts"]} == own
    assert [w["name"] for w in q["ends"]] == ["Tabetha"]
    point = next(p[:3] for p in trips["quests"]["2861"]["g"] if p[4] == f"n{nearest}")
    itinerary = tripcost.trip(trips, 209, side=side, race=who["race"], cls="MAGE", level=46, at=point)
    assert 2861 in itinerary["prereqs"]
    assert itinerary["starts"][2861] == f"n{nearest}" and itinerary["ends"][2861] == "n6546"
    shown, = V.routed_contacts([q], itinerary)
    assert [w["id"] for w in shown["starts"]] == [nearest] and shown["xp_now"] == 410

    # For the Libram of Rapidity, the prerequisite Elven Legends has two IDs,
    # two different quest givers and one friendly ID per faction.
    dm = V.quests_for(inp, "2557", [])
    libram = next(q for q in dm if q["quest_id"] == 7483)
    assert [n["quest_id"] for n in libram["needs"]] == [pre]
    assert libram["needs"][0]["starts"]


def test_unknown_contacts_do_not_supply_pickup_or_handin_directions():
    candidates = [{"kind": "npc", "id": 4568, "name": "Anastasia Hartwell"},
                  {"kind": "npc", "id": 999999, "name": "Unknown"}]
    q = {"quest_id": 2861, "level": 46, "xp": 410, "starts": candidates, "ends": candidates}
    who = {"faction": "Alliance", "race": "Gnome", "class": "MAGE"}
    shown, = V.quests_for({"who": who, "level": 46, "dungeon_quests": {"1176": {"quests": [q]}}}, "1176", [])
    assert shown["quest_id"] == 2861 and not shown["starts"] and not shown["ends"]
    assert shown["blocked"] and shown["pickup_unknown"]
    assert V.next_step(46, "now", 44, "high", [shown], None)["do"] != "pickup"
    for faction in ("Alliance", None):
        who["faction"] = faction
        inp = {"who": who, "level": 46, "dungeon_quests": {"other": {"quests": [q]}}}
        rows = V.quests_for(inp, "other", [])
        _, gain = V.quest_plan(inp, "An unmapped dungeon", [], rows, 8000)
        assert gain["quests"] == [] and gain["xp_quests"] == 0

    # An open choice with no applicable alternative must never become an
    # empty prerequisite list that opens the quest or names a hostile trainer.
    q.update(quest_id=7483, starts=[{"kind": "npc", "id": 6546, "name": "Tabetha"}])
    who["faction"] = None
    shown, = V.quests_for(inp, "other", [])
    assert shown["blocked"] and shown["prerequisite_unavailable"] and not shown["needs"]


def test_a_curated_range_is_the_dungeons_range():
    """Forever's new dungeons the client lists take the KB's curated range,
    not the Group Finder's MaxLevelSuggestion. When players go stays apart,
    inside that range (a Codex exception, an in-game floor, still holds)."""
    from wow_forever_coach.plan import vsguide

    curated = kbrules.static_rule("dungeon.forever_new")["value"]
    known = {V.key(a["name"]): a for a in V.areas().values()}
    checked = 0
    for name, row in curated.items():
        a = known.get(V.key(name))
        if not a:
            continue
        checked += 1
        assert a["levels"] == row["levels"], name
        assert row["levels"][0] <= vsguide.floor(a) <= row["levels"][1], name
    assert checked, "no curated dungeon is in the client's tables"


def test_curated_ranges_win_by_map_name():
    from tools.forever_reference.export import curated_for, curated_ranges

    rules = {"rules": {"dungeon.forever_new": {"value": {
        "Alpha Prison": {"levels": [48, 53]}, "Shaper's Rise": {"levels": [58, 60]}, "Odd": {"levels": [1]}}}}}
    cur = curated_ranges(rules)
    assert cur == {"Alpha Prison": [48, 53], "Shaper's Rise": [58, 60]}
    assert curated_for(cur, "The Shaper's Rise") == [58, 60]  # "The" aside, as the client names it
    assert curated_for(cur, "Beta Keep") is None
    assert curated_ranges({}) == {}


def test_each_dungeon_once_per_instance():
    """Every room of an instance is an area with the instance's range
    (Sunken Temple's map also holds The Temple of Atal'Hakkar): the
    planner's dungeon list names each instance map once."""
    from wow_forever_coach import forever

    for level in range(1, 61):
        rows = [r for r in facts.dungeons_near(level) if r["area_id"] is not None]
        maps = [forever.area(r["area_id"])["map"] for r in rows]
        assert len(maps) == len(set(maps)), level
        assert all(forever.area_of_map(m) == r["area_id"] for m, r in zip(maps, rows, strict=True))


def _gain(xph, **kw):
    return {"drop_upgrades": 0, "quests": [{"quest_id": 1}], "xp_quests": 47000,
            "handins": [{"quest_id": 1, "prerequisite": False, "xp": 47000}], "unknown_handin_xp": 0,
            "xp_per_hour": xph, "kills_unknown": xph is None, "known_gain_per_clear": None,
            "expected_gain_per_clear": None, "drop_chance_pct": None, "unknown_drop_rates": 0,
            "pace_from": "last_3_levels", **kw}


def test_quest_xp_counts_only_when_the_whole_trip_keeps_up_with_questing():
    """A trip's quests are a reason to go when the trip that earns them
    (pickups, travel, the run, hand-ins) is at least SLOWER of his questing
    pace; with its kills unknown its XP per hour can't say, the quests count."""
    pace = 18000
    quests = [{"quest_id": 1, "rewards": [], "state": "new"}]

    def judged(xph):
        return V.judge({"level": 48, "gear_score": 100}, "now", 37, [], quests, _gain(xph), pace, {}, {})

    slow, fast, unknown = judged(pace * V.SLOWER * 0.7), judged(pace * 1.5), judged(None)
    assert slow[2] != "high" and "quests" not in slow[3]
    assert fast[2] == "high" and "quests" in fast[3]
    assert unknown[2] == "high" and "quests" in unknown[3]


def test_a_trip_slower_than_questing_ranks_after_the_ones_that_are_not():
    def block(name, value, vs, fits=False):
        return {"name": name, "fits_now": fits, "state": "now", "value": value,
                "gain": {"vs_pace": vs}, "known_gain_per_clear": 5.0}

    slow_gear = block("Slow but geared", "high", V.SLOWER * 0.7)
    faster = block("Faster, waits a level", "some", 1.4)
    unknown = block("Kills unknown", "high", None)
    fits = block("Fits now, slow", "some", 0.5, fits=True)
    order = [b["name"] for b in sorted([slow_gear, faster, unknown, fits], key=V.trip_order)]
    assert order == ["Fits now, slow", "Kills unknown", "Faster, waits a level", "Slow but geared"]
    # At the level cap there is no pace: the value and the gear decide.
    capped = [block("Gear", "high", None), block("Tag-along", "some", None)]
    assert [b["name"] for b in sorted(capped, key=V.trip_order)] == ["Gear", "Tag-along"]


def test_a_dungeon_open_before_players_go_waits_for_them(priest):
    """Opening is not the level to go (owner, 2026-12-06: "DM opening early
    but ideal around 20"): at the Group Finder's minimum, under when
    players usually go, with nothing of his own beating questing there, a
    dungeon is not recommended now, and the answer names both levels."""
    known = V.known_areas()
    early = {aid: a for aid, a in known.items()
             if vsguide.ideal(a) and vsguide.from_level(a) > vsguide.can_enter(a) == a["levels"][0]
             and not V.other_sides(priest, known, aid)}
    assert early, "no dungeon opens before players go"
    checked = 0
    for a in early.values():
        inp = copy.deepcopy(priest)
        inp["level"] = enter = vsguide.can_enter(a)
        b = next(x for x in V.build(inp)["dungeons"] if x["name"] == a["name"])
        if b["value"] == "none" or b["vs_guide"]["reason"]:
            continue
        checked += 1
        go = vsguide.from_level(a)
        assert not b["fits_now"] and b["verdict"] == f"from level {go}", a["name"]
        door = vsguide.door(a)
        assert b["why"].startswith((f"door from {door} (ForeverDB), " if door is not None else "")
                                   + (f"Group Finder from {enter}, " if "can_enter" in a else f"recommended {enter}-"))
        assert f"players usually go from {go}" in b["why"], b["why"]
        assert b["next"] == {**b["next"], "do": "level", "level": go}
        assert b["levels"]["can_enter"] == enter and b["levels"]["ideal"]["from_level"] == go
    assert checked


def test_his_quests_there_do_not_send_him_early_when_questing_beats_the_trip():
    """Quests of his in the log are a reason to go before players do only
    when the whole trip that earns them keeps up with his questing."""
    quests = [{"quest_id": 1, "state": "open", "complete": False, "xp_now": 9000}]
    pace = 18000
    slow = {"xp_per_hour": pace * vsguide.SLOWER * 0.5, "pace_xp_per_hour": pace, "own_runs": 0}
    fast = {**slow, "xp_per_hour": pace * 1.5}
    assert vsguide.measured(quests, slow)[0] is None
    assert "of your quests" in vsguide.measured(quests, fast)[0]
    assert "of your quests" in vsguide.measured(quests, {**slow, "kills_unknown": True})[0]
    # A quest ready to hand in stays a reason: the trip has nothing left to earn it.
    ready = [{**quests[0], "complete": True}]
    assert "ready to hand in" in vsguide.measured(ready, slow)[0]


def test_the_levels_line_names_each_level_or_says_unknown():
    a = {"levels": [17, 26], "levels_from": "client", "can_enter": 17,
         "ideal": {"from": 20.3, "p25": 20.26, "p90": 33.66, "people": 115}}
    out = vsguide.levels(a)
    assert out["text"].startswith("Group Finder from 17, recommended 17-26, players usually go from 21 (")
    assert out["recommended"]["from"] == "group_finder" and out["ideal"]["people"] == 115
    none = vsguide.levels({**a, "ideal": None})
    assert none["ideal"] is None and "unknown" in none["text"]
    # The Group Finder's level isn't the door: a run of the character's under it says the door is open.
    ran = vsguide.levels(a, [a["can_enter"] - 2, a["can_enter"] + 1])
    assert ran["ran_below_at"] == a["can_enter"] - 2 and f"you ran it at {a['can_enter'] - 2}" in ran["text"]
    assert "ran_below_at" not in vsguide.levels(a, [a["can_enter"]])
    assert vsguide.levels({"levels": [17, 26]})["text"].startswith("recommended 17-26")
    assert vsguide.floor({**a, "ideal": None}) == 17.0


@pytest.mark.parametrize("side", ["Alliance", "Horde"])
def test_a_way_in_inside_the_other_sides_capital_is_never_listed(priest, side):
    """The Hall of Thanes' way in is under Ironforge: a level 10 Horde troll
    was sent there first, 21 minutes of travel through an enemy city
    (demo validation, 2026-12-07). A dungeon whose entrance stands in the
    other side's capital is the other side's, like Ragefire Chasm is."""
    from wow_forever_coach.forever import CAPITALS

    places, known = route.places(), V.known_areas()
    letter = side[0]
    theirs = {aid for aid, a in known.items()
              if (e := (places.get("entrances") or {}).get(str(a.get("map"))))
              and CAPITALS.get((e.get(letter) or e).get("zone"), letter) != letter}
    assert theirs, "no dungeon entrance stands in a capital"
    inp = copy.deepcopy(priest)
    inp["who"] = {**(inp.get("who") or {}), "faction": side}
    for aid in theirs:
        assert V.enemy_city(places, known[aid], side) and V.other_sides(inp, known, aid), known[aid]["name"]
        assert not V.enemy_city(places, known[aid], "Horde" if side == "Alliance" else "Alliance")
    # A dungeon he has runs of stays listed: the runs prove he got in.
    ran = {V.key(V.W.trip_name(t)) for t in inp.get("trips") or []}
    listed = {b["name"] for b in V.build({**inp, "level": 15})["dungeons"]}
    assert not listed & {known[aid]["name"] for aid in theirs if V.key(known[aid]["name"]) not in ran}


def test_the_door_level_is_foreverdbs_not_the_group_finders():
    """sam-dumont/wow-mcp#663: Zul'Farrak's door opens at 39 (ForeverDB: "Enter from level 39."), its Group Finder at 44;
    Ragefire Chasm's at 10, the Group Finder's at 13."""
    a = V.areas()
    zf, rfc = a["1176"], a["2437"]
    assert (vsguide.door(zf), vsguide.can_enter(zf)) == (39, 44)
    assert vsguide.levels(zf)["text"].startswith("door from 39 (ForeverDB), Group Finder from 44")
    assert (vsguide.door(rfc), vsguide.levels(rfc)["door"]) == (10, 10)
    assert vsguide.door(a["16919"]) is None  # The Hall of Thanes: no source gives one


def test_a_loop_for_gold_is_weighed_against_income_not_the_net_after_spending():
    """External review of a763b323: the loop's loot (income) was set against the purse's NET change, clamped at
    0, so a character earning 5g/h who spent more than that saw a 1 copper/hour loop as "twice your gold"."""
    gr = {"copper_per_hour": -10000, "window": "recent",
          "recent": {"net_copper_per_hour": -10000, "income_copper_per_hour": 50000}}
    mount = {"behind": True, "gold_rate": gr}
    trip = {"measured": True, "inside_s": 3600, "sale_copper": 1}
    v = V.judge({"level": 30, "gear_score": 100}, "now", 20, [], [], _gain(None, quests=[], xp_quests=0,
                                                                         handins=[]), None, mount, trip)
    assert v[0] != "worth a loop for gold" and "gold" not in v[3]
    trip["sale_copper"] = 2 * 50000 + 1  # more than twice the income an hour: a loop for gold
    v = V.judge({"level": 30, "gear_score": 100}, "now", 20, [], [], _gain(None, quests=[], xp_quests=0,
                                                                         handins=[]), None, mount, trip)
    assert v[0] == "worth a loop for gold"


def test_an_auctionable_drop_counts_once_at_its_better_sale():
    """A drop the house buys is worth its auction price less the house's cut, or its vendor price, whichever is
    more: never both (review of a763b323: vendor 100c + auction 1000c read as 1100c)."""
    cards = {7: {"sell": 100, "q": 2, "b": "Binds when equipped"}, 8: {"sell": 30, "q": 1}}
    got = facts.run_loot({"loot_inside": [(7, 1), (8, 2)]}, cards.get, {7: {"copper": 1000}})
    assert got["sale_copper"] == 950 + 60 and got["sale_ah_copper"] == 950
    assert got["vendor_copper"] == 160
