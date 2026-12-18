"""The class guide (wow_forever_coach.classguide): every class has a sourced guide and
a talent path that Forever's current trees allow, and the character page's
block works for any race, side, class and level, saying nothing about where
the character is."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wow_forever_coach import classguide as cg
from wow_forever_coach import spending
from wow_forever_coach.kb import schema as kbschema

DATA = Path(__file__).resolve().parent.parent / "data"
ALLOW = kbschema.load_allow()
# What every class's guide answers (the owner's list, 2026-11-19).
NEEDED = {"spec", "talents", "stats", "spells", "solo", "dungeon", "quests", "mistakes", "respec", "habit"}
ALLIANCE_MAPS = {1453, 1455, 1457}
HORDE_MAPS = {1454, 1456, 1458}
ZONE = {1453: "Stormwind City", 1455: "Ironforge", 1457: "Darnassus", 1454: "Orgrimmar", 1456: "Thunder Bluff",
        1458: "Undercity"}

# Characters of every class, both sides, several races and levels: Testpriest
# (Gnome priest 32) and Testhunter (Dwarf hunter, low level) among them.
PEOPLE = [
    ("Priest", "Gnome", "Alliance", 32), ("Hunter", "Dwarf", "Alliance", 5), ("Warrior", "Orc", "Horde", 20),
    ("Paladin", "Undead", "Horde", 24), ("Paladin", "Human", "Alliance", 41), ("Rogue", "Night Elf", "Alliance", 13),
    ("Shaman", "Dwarf", "Alliance", 30), ("Shaman", "Tauren", "Horde", 47), ("Mage", "Troll", "Horde", 58),
    ("Warlock", "Undead", "Horde", 9), ("Druid", "Skyborne", "Horde", 14), ("Druid", "Night Elf", "Alliance", 60),
]


def test_the_reference_has_every_class():
    ref = cg.reference()
    assert set(ref["classes"]) == set(cg.CLASSES)
    for c, v in ref["classes"].items():
        assert v["trainers"] and v["spells"] and len(v["talents"]) >= 45, c
        assert all(r["name"] for rows in v["spells"].values() for r in rows), c
        # Every even level from 4 to 60 trains something: a level the sniffed
        # lists miss (Druid 8 to 14) comes from the client, without a price.
        assert [n for n in range(4, 61, 2) if str(n) not in v["spells"]] == [], c
        for rows in v["spells"].values():
            assert all((r.get("from") == "client") == (r.get("classic_copper") is None) for r in rows), c


def test_ranks_are_the_clients():
    """sam-dumont/wow-mcp#666: Forever renumbered some ranks; the client's Spell NameSubtext
    says Ferocious Bite 22827 is Rank 3 (22568 Rank 2), not Classic's 2."""
    rows = {r["id"]: r for lv in cg.reference()["classes"]["DRUID"]["spells"].values() for r in lv}
    assert (rows[22568]["rank"], rows[22827]["rank"]) == (2, 3)


@pytest.mark.parametrize("cls", cg.CLASSES)
def test_every_class_has_a_playable_sourced_path(cls):
    p = cg.path(cls)
    assert p, f"{cls}: no talent path"
    assert kbschema.check(p, ALLOW) == [], cls
    assert cg.check_path(cls) == [], cls
    assert p["spec"] and p["based_on"]


@pytest.mark.parametrize("cls", cg.CLASSES)
def test_every_class_covers_the_topics(cls):
    st = cg.statements(cls)
    assert {s["topic"] for s in st} >= NEEDED, NEEDED - {s["topic"] for s in st}
    for s in st:
        assert s["topic"] in cg.TOPICS and s["text"].strip(), s["id"]
        lo, hi = s["levels"]
        assert 1 <= lo <= hi <= 60, s["id"]
        assert "—" not in s["text"] + (s.get("action") or ""), s["id"]  # no em dashes
    habits = [s for s in st if s["topic"] == "habit"]
    assert len(habits) >= 2 and all(0 < len(s["action"]) <= 90 for s in habits), cls
    assert any(s["scope"] == "forever" for s in st if s["topic"] == "stats"), cls


def test_lane_records_name_their_class():
    lane = cg.lane()
    assert lane["lane"] == "classes"
    for k in ("statements", "contradictions"):
        assert all(r.get("class") in cg.CLASSES for r in lane[k]), k
    assert set(lane["paths"]) == set(cg.CLASSES)


@pytest.mark.parametrize("cls,race,side,level", PEOPLE, ids=lambda x: str(x))
def test_block_for_any_character(cls, race, side, level):
    b = cg.block({"class": cls, "race": race, "faction": side, "level": level})
    assert b and b["class"] == cls.upper() and b["level"] == level
    # Trainers: the capitals of the character's side (Zephras Isle for a
    # Skyborne), its race's capital first; never the other side's.
    ts = b["trainers"]
    assert ts, (cls, race)
    other = HORDE_MAPS if side == "Alliance" else ALLIANCE_MAPS
    assert not {t["zone"]["name"] for t in ts} & {ZONE[m] for m in other}
    home = cg.RACE_HOME[cg._letters(race)]
    has_home = any(t["map"] == home for t in cg.reference()["classes"][cls.upper()]["trainers"])
    if has_home:
        first = next(t for t in cg.reference()["classes"][cls.upper()]["trainers"] if t["map"] == home)
        assert ts[0]["npc"] == first["npc"]
    for t in ts:
        assert t["url"].startswith("https://www.wowhead.com/forever/npc=")
    tr = b["train"]
    if tr["now"]:
        assert tr["now"]["level"] <= level and tr["now"]["spells"]
    if tr["next"]:
        assert tr["next"]["level"] > level
    assert tr["now"] or tr["next"]
    for sp in (tr["now"] or {"spells": []})["spells"] + (tr["next"] or {"spells": []})["spells"]:
        assert sp["name"] and sp["url"].startswith("https://www.wowhead.com/forever/spell=")
    assert len(b["talents"]) <= 3 and len(b["habits"]) <= 2
    if level < 60:
        assert b["talents"] and all(p["level"] >= min(level, 10) for p in b["talents"])
    # Nothing about where the character is or what it did.
    assert set(b) == {"class", "level", "spec", "train", "trainers", "talents", "habits", "respec"}


def test_racial_spells_follow_the_race():
    def names(race):
        return {s["name"] for s in cg.taught("PRIEST", 40, race, "Alliance")}

    human, gnome = names("Human"), names("Gnome")
    assert "Feedback" in human and "Feedback" not in gnome


def test_a_talents_higher_ranks_need_the_talent():
    with_it = {s["name"] for s in cg.taught("PRIEST", 28, "Human", "Alliance", have={"Mind Flay"})}
    without = {s["name"] for s in cg.taught("PRIEST", 28, "Human", "Alliance", have=set())}
    assert "Mind Flay" in with_it and "Mind Flay" not in without


def test_known_talents_say_what_to_spend_now():
    picks = cg.picks("PRIEST")
    ranks: dict[str, int] = {}
    for p in picks[:2]:
        ranks[p["talent"]] = ranks.get(p["talent"], 0) + 1
    # Level 14 with the path's first 2 points spent: 3 points to spend now.
    nxt = cg.next_talents("PRIEST", 14, ranks, n=5)
    assert [p["now"] for p in nxt] == [True, True, True, False, False]
    assert nxt[0]["level"] == picks[2]["level"]


def test_ranks_from_the_page_talents():
    tal = {"available": True, "sections": [{"nodes": [{"name": "Spirit Tap", "rank": 3}, {"name": "X", "rank": 0}]}]}
    assert cg.ranks_of(tal) == {"Spirit Tap": 3}
    assert cg.ranks_of({"available": False}) is None


@pytest.mark.parametrize("cls", cg.CLASSES)
@pytest.mark.parametrize("level", [8, 27, 52])
def test_mcp_guide_for_every_class_at_three_levels(cls, level):
    g = cg.guide(cls.lower(), level, None, None)
    assert g["class"] == cls.title() and g["level"] == level and g["spec"]
    lo, hi = g["now"]["levels"]
    assert lo <= level <= hi
    if hi < 60:
        assert g["next"] and g["next"]["levels"][0] == hi + 1
    else:
        assert g["next"] is None
    cited = [s for t in cg.TOPICS if t not in ("talents", "spells") for s in g["now"][t]] + g["stats"]
    assert cited and all(s["source_url"].startswith("https://") and s["confidence"] and s["scope"] for s in cited)
    assert g["now"]["talent_picks"] or level < 10
    assert g["train"]["now"] or g["train"]["next"]
    assert g["talent_path_source"]["source_url"]
    json.dumps(g)


def test_unknown_class_is_refused():
    with pytest.raises(ValueError, match="unknown class"):
        cg.guide("death knight", 20)
    assert cg.block({"class": "Monk", "level": 20}) is None


def test_train_now_lists_only_what_the_spellbook_lacks():
    """A level 42 priest who trained everything but Holy Fire rank 5: the
    level's other ranks were read as still to buy, and 22000 copper as
    "22s". With the spellbook (the semantic layer's class_spells) only the
    missing rank is listed, priced as the trainer says it: 2g 20s."""
    ranks = [r for lv in range(1, 43) for r in cg.taught("PRIEST", lv, "Human", "Alliance")]
    status = {r["id"]: "learned" for r in ranks} | {15265: "missing", 10957: "unknown"}
    now = cg.train("PRIEST", 42, "Human", "Alliance", book={"status": status, "basis": "recorder"})["now"]
    assert [(r["name"], r["rank"], r["cost"]) for r in now["spells"]] == [("Holy Fire", 5, "1g 40s")]
    assert (now["cost"], now["cost_copper"], now["unknown_ranks"], now["basis"]) == ("1g 40s", 14000, 1, "recorder")
    # Forever's list price, before a discount; with the trainer's own window, what it asked: the rank itself,
    # or the list at the share the window asked on other ranks (Mind Blast rank 6: 1g 17s of 1g 30s, 0.90).
    book = {"status": status, "basis": "recorder"}
    assert cg.train("PRIEST", 42, "Human", "Alliance", book=book)["cost_basis"] == (
        "1 at Forever's list price, before a reputation discount (no trainer window of this character seen)")
    seen = cg.train("PRIEST", 42, "Human", "Alliance", book=book, prices=spending.rank_prices("PRIEST", {15265: 12345}, None))
    assert (seen["now"]["cost"], seen["cost_basis"].split(";")[0]) == (
        "1g 23s", "1 at the price the trainer's window asked this character, its reputation discount included")
    off = cg.train("PRIEST", 42, "Human", "Alliance", book=book, prices=spending.rank_prices("PRIEST", {8106: 11700}, None))
    assert off["now"]["cost"] == "1g 26s" and "times 0.90, what the window asked of the list on 1 rank " in off["cost_basis"]
    # A rank only Classic's table prices (a Warrior's Dual Wield): no cost counted, its upper bound said, until
    # the character's measured trainer visits give a share of Classic's to scale it by.
    dual = {r["id"]: "learned" for lv in range(1, 21) for r in cg.taught("WARRIOR", lv, "Human", "Alliance")} | {674: "missing"}
    old = cg.train("WARRIOR", 20, "Human", "Alliance", book={"status": dual})
    row = old["now"]["spells"][0]
    assert (row["name"], row["cost_from"], row["upper_bound_copper"], "cost" in row) == (
        "Dual Wield", "classic table (upper bound)", 4000, False)
    assert old["now"]["cost_copper"] == 0 and "upper bound" in old["cost_basis"]
    est = cg.train("WARRIOR", 20, "Human", "Alliance", book={"status": dual}, prices=spending.rank_prices("WARRIOR", {}, 0.5))
    assert (est["now"]["spells"][0]["cost_copper"], est["now"]["spells"][0]["cost_from"]) == (2000, "estimated")
    # A character that skipped dozens of ranks: the newest ten one by one, the rest counted and priced.
    none = cg.train("PRIEST", 42, "Human", "Alliance", book={"status": {r["id"]: "missing" for r in ranks}})["now"]
    assert len(none["spells"]) == cg.TRAIN_ROWS and none["spells"][0]["level"] == 42
    assert none["ranks"] == len(none["spells"]) + none["older"]["ranks"] == len(ranks)
    assert none["cost_copper"] == sum(r["cost_copper"] or 0 for r in ranks) > none["older"]["cost_copper"]


def test_the_reference_talents_come_with_each_guide_not_a_verdict():
    """The reference path is a median over the guides. Each guide is there
    with its URL, its build and what it takes instead, and the talents they
    split on, so a reader can judge: Method is one of the two that leave
    Wand Specialization out, which the label alone never said."""
    g = cg.guide("Priest", 42)
    ref = g["reference_guides"]
    assert len(ref["guides"]) == 4 and all(x["url"].startswith("https://") and x["build"] for x in ref["guides"])
    method = next(x for x in ref["guides"] if x["site"] == "Method")
    assert method["build"] == "16/0/35" and "Wand Specialization" in method["differs"]
    assert method["differs"].startswith("adds ") and ref["build"] == "13/0/38"
    assert "They split on" in g["talent_path_source"]["based_on"]
    assert "no single guide's order" in g["reference_label"] and "consensus" not in g["reference_label"]


def test_a_rank_the_client_does_not_teach_leaves_the_trainer_list():
    """The sniffed trainer lists still hold Binding Heal 2 to 6, which Forever
    replaced with the Holy Binding talent: no class ability row in the
    client, no trainer window, no price list has it. The builder keeps an
    entry only when the client teaches it to the class, and takes the
    client's id for a lone spell the lists know by an older one (Judgement)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("class_reference_export",
                                                  Path(__file__).resolve().parents[1] / "tools/class_reference/export.py")
    exp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exp)
    lists = {"PRIEST": {"32": [{"id": 1240770, "rank": 2, "prev": 401937, "name": "Binding Heal"},
                               {"id": 2061, "rank": 1, "prev": None, "name": "Flash Heal"}]},
             "PALADIN": {"4": [{"id": 10321, "rank": 0, "prev": None, "name": "Judgement"}]}}
    sla = [{"Spell": "2061", "ClassMask": "16"}, {"Spell": "20271", "ClassMask": "2"}]
    gone = exp.not_taught(lists, sla, {"20271": "Judgement", "2061": "Flash Heal"})
    assert [r["id"] for r in lists["PRIEST"]["32"]] == [2061] and lists["PALADIN"]["4"][0]["id"] == 20271
    assert len(gone) == 1 and "1240770" in gone[0]
    ref = cg.reference()["classes"]
    assert not any(r["name"] == "Binding Heal" for rows in ref["PRIEST"]["spells"].values() for r in rows)
