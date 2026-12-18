"""Coaching step 5 (docs/design/coaching.md, section 5): the tools carry
what the knowledge base has, and facts that disagree are resolved by source
authority. Fixtures only, no value of the shipped data pinned (sam-dumont/wow-mcp#547): each
test plants its own fact and checks it reaches the tool's answer."""

from __future__ import annotations

from wow_forever_coach import classmeta, craftdata, crafting, forever, trainers
from wow_forever_coach.gear import refdata as gearrefdata
from wow_forever_coach.gear import weights as gearweights
from wow_forever_coach.kb import facts as kbfacts
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.kb import schema as kbschema
from wow_forever_coach.mcp import proftools
from wow_forever_coach.plan import dungeonxp, facts

ALLOW = {
    "tables.example": {"type": "datamined", "max_confidence": "high",
                       "paths": [{"match": "^/db2/", "type": "client"}]},
    "official.example": {"type": "official", "max_confidence": "high"},
    "guide-a.example": {"type": "guide", "max_confidence": "high"},
    "guide-b.example": {"type": "guide", "max_confidence": "high"},
    "shop.example": {"type": "commercial", "max_confidence": "low"},
}


def rec(url: str, quote: str, **kw) -> dict:
    return {"source_url": url, "sources": [{"url": url, "date": "2030-01-01", "quote": quote}],
            "source_type": kbschema.source_type(url, ALLOW), "date": "2030-01-01", "confidence": "high",
            "scope": "forever", **kw}


# ------------------------------------------------------------ the resolver


def test_a_contradiction_resolves_to_the_higher_source_with_the_lower_quoted():
    official = rec("https://official.example/a", "It costs 10 gold.", value=10, lane="rules", name="fee")
    guide = rec("https://guide-a.example/b", "the fee is 50 gold", value=50, lane="levelling", name="fee@levelling")
    out = kbfacts.resolve([guide, official], ALLOW)
    assert out["value"] == 10 and out["label"].startswith("official")
    (low,) = [o for o in out["outranked"] if o.get("lane") == "levelling"]
    assert low["says"] == 50 and low["quote"] == "the fee is 50 gold" and low["type"] == "guide"
    assert "conflicts" not in out


def test_client_tables_outrank_an_official_page():
    client = {"source_url": "https://tables.example/db2/ItemSparse", "value": True,
              "sources": [{"url": "https://tables.example/db2/ItemSparse", "date": "2030-01-01",
                           "query": "Bonding of item 1", "result": "1 (bind on pickup)"}],
              "source_type": "client", "date": "2030-01-01", "confidence": "high", "scope": "forever"}
    official = rec("https://official.example/a", "sold at the auction house", value=False)
    out = kbfacts.resolve([official, client], ALLOW)
    assert out["value"] is True and out["label"] == "client data"
    assert [o["says"] for o in out["outranked"]] == [False]


def test_the_same_authority_saying_otherwise_stays_a_dispute():
    a = rec("https://guide-a.example/x", "three a day", value=3)
    b = rec("https://guide-b.example/y", "four a day", value=4, date="2030-02-01")
    out = kbfacts.resolve([a, b], ALLOW)
    assert out["label"].startswith("disputed:") and len(out["conflicts"]) == 1
    assert out["outranked"] == []


def test_versions_that_agree_are_counted_not_listed_as_conflicts():
    a = rec("https://official.example/a", "level 40", value=40, lane="rules")
    b = rec("https://guide-a.example/b", "at 40", value=40, lane="levelling")
    out = kbfacts.resolve([a, b], ALLOW)
    assert out["value"] == 40 and out["also"] == [{"lane": "levelling", "label": "single guide"}]
    assert out["outranked"] == [] and "conflicts" not in out


def test_static_rule_resolves_its_lanes(monkeypatch):
    rules = {"fee": rec("https://guide-a.example/b", "50 gold", value=50, lane="levelling"),
             "fee@rules": rec("https://official.example/a", "10 gold", value=10, lane="rules", name="fee@rules")}
    monkeypatch.setattr(kbrules, "_RULES", {"rules": rules, "allow": ALLOW})
    out = kbrules.static_rule("fee")
    assert out["value"] == 10 and [o["says"] for o in out["outranked"]] == [50]


# ------------------------------------------------------------ the six facts


def test_a_craft_cooldown_reaches_the_answer_and_caps_money_picks(monkeypatch):
    spell, item, cd_h = 900001, 900002, 7
    r = {"p": 197, "name": "Fixture Cloth", "y": 1, "g": 2, "r": [[900003, 2]], "i": item, "n": 1, "c": 1000,
         "cd": cd_h * 3_600_000}
    monkeypatch.setattr(craftdata, "recipe", lambda s: r if int(s) == spell else None)
    got = crafting.cooldown(spell)
    assert got["cooldown_h"] == cd_h and str(cd_h) in got["cooldown"]["say"]
    assert crafting.cooldown(1) == {}
    # money_picks: the house would take 20 a day, the cooldown allows 24/cd_h.
    ref = {"recipes": {str(spell): r}, "_bop": set()}
    monkeypatch.setattr(craftdata, "reference", lambda: ref)
    monkeypatch.setattr(crafting, "_makers", lambda line, who: {})
    monkeypatch.setattr(crafting, "_reagent_unit", lambda i, who, m: (100, None, 100))
    monkeypatch.setattr(crafting, "sale_value", lambda i, who: {"proceeds_copper": 10_000, "ah_room": 20,
                                                               "median_copper": 11_000})
    who = craftdata.Who(ranks={197: 300}, known={197: {spell}}, money=None,
                        prices={item: {"gone_pairs": 3, "gone_per_day": 20, "gone_days": 3}})
    (pick,) = crafting.money_picks(197, 300, who)["picks"]
    assert pick["crafts_per_day"] == round(24 / cd_h, 2) and pick["cooldown_h"] == cd_h


def test_the_item_answer_says_the_cooldown(monkeypatch):
    real = craftdata.recipe
    spell = 3866  # any known recipe of the fixture character in tests/test_crafting.py; its cd is planted
    monkeypatch.setattr(craftdata, "recipe", lambda s: {**(real(s) or {}), "cd": 9 * 3_600_000}
                        if int(s) == spell else real(s))
    who = craftdata.Who(ranks={197: 150}, caps={197: 150}, known={197: {spell}}, side="Alliance")
    p = crafting.plan({"profession": "Tailoring", "spell_id": spell}, real(spell)["i"], who)
    assert p["cooldown_h"] == 9 and "9-hour cooldown" in p["line"]


def test_a_bind_on_pickup_pattern_says_the_client_fact_not_unverified():
    words = crafting._recipe_words({"state": "missing", "pattern": "Pattern: Fixture", "pattern_bop": True,
                                    "where": []})
    assert "binds on pickup" in words and "client" in words and "unverified" not in words


def test_a_cloth_material_carries_where_it_drops(monkeypatch):
    rule = {"value": [{"cloth": "Fixture Felt", "mob_type": "demon", "mob_level": [11, 12]}],
            "label": "single guide", "scope": "forever", "source_url": "https://guide-a.example/c"}
    monkeypatch.setattr(kbrules, "static_rule", lambda n: rule if n == crafting.FARM_RULE else None)
    row = {"item_id": 1, "name": "Fixture Felt", "need": 2, "bags": 0, "bank": 0, "buy": 2, "buy_up_to": 2,
           "unit_copper": 5, "cost_copper": 10, "price_from": "vendor"}
    (out,) = proftools._mats_out([row])
    assert out["farm"]["from"] == "demons of level 11 to 12" and out["farm"]["label"] == "single guide"
    (plain,) = proftools._mats_out([{**row, "name": "Fixture Thread"}])
    assert "farm" not in plain


def test_an_artisan_trainer_missing_from_the_table_comes_from_the_kb(monkeypatch):
    real = trainers.rank
    monkeypatch.setattr(trainers, "rank", lambda line, n: None if (line, n) == (333, 4) else real(line, n))
    rule = {"value": {"Enchanting": {"both": "Fixture Trainer, Fixture Place"}}, "label": "2 guides agree",
            "source_url": "https://guide-a.example/t"}
    monkeypatch.setattr(kbrules, "static_rule", lambda n: rule if n == proftools.ARTISAN_RULE else None)
    artisan = next(r for r in proftools._trainers(333, "Alliance") if r["rank"] == 4)
    assert [(t["name"], t["zone"]) for t in artisan["trainers"]] == [("Fixture Trainer", "Fixture Place")]
    assert artisan["from_kb"]["label"] == "2 guides agree" and artisan["cap"] == 300


def test_a_healer_spec_asked_before_60_gets_its_endgame_build(monkeypatch):
    build = {"spec": "Holy", "split": "1/2/3", "note": "fixture build"}
    monkeypatch.setattr(classmeta, "role_build", lambda cls, spec: build if spec == "Holy" else None)
    d = classmeta.describe("Priest", "Holy", 40)
    t = d["build"]["target"]
    assert (t["spec"], t["split"], t["level"]) == ("Holy", "1/2/3", 60) and t["beside_levelling"]
    assert classmeta.describe("Priest", None, 40)["build"]["target"] is None  # no role spec asked: nothing new


def test_pve_asked_before_60_scores_with_the_endgame_weights():
    ref = gearrefdata.reference()
    w, info = gearweights.bank_scoring(ref, "PRIEST", "holy")
    w60, _ = gearweights.weights_for(ref, "PRIEST", "holy", "pve", 60)
    w40, _ = gearweights.weights_for(ref, "PRIEST", "holy", "pve", 40)  # the saved mode: levelling weights below 60
    assert w == w60 and w != w40
    assert info["bank"] and "before 60" in info["note"]
    assert gearweights._bank_mode(info)["key"] == "pve" and gearweights._bank_mode({"mode": "lvl"}) is None


def test_a_class_quest_whose_foe_is_inside_a_dungeon_joins_that_dungeon(monkeypatch):
    data = {"areas": {"500": {"name": "Fixture Depths", "instance": "dungeon"},
                      "12": {"name": "Fixture Fields"}},
            "quests": {"700": ["Fixture Blood", 52, 50, 0], "701": ["Outdoor Errand", 30, 25, 12]},
            "quest_work": {"700": [facts.DUNGEON_QUEST, 9001, [], 1], "701": [facts.DUNGEON_QUEST, 9001, [], 1]},
            "pre": {}}
    monkeypatch.setattr(forever, "data", lambda: data)
    monkeypatch.setattr(dungeonxp, "_load", lambda: ({"dungeons": {"Fixture Depths": {
        "mobs": [[9001, "Fixture Boss", 52, 52, 1, 1, 1.0]]}}}, {}))
    facts.objective_dungeons.cache_clear()
    try:
        assert facts.objective_dungeons() == {700: "500"}  # 701 has a zone: placed by it, not by its foe
        out = facts.dungeon_quests(None, "Alliance", {})
        assert [q["quest_id"] for q in out["500"]["quests"]] == [700]
    finally:
        facts.objective_dungeons.cache_clear()
