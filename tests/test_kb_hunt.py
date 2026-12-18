"""The source hunt (tools/kb/hunt.py): fixtures only, no value of the shipped
KB or of the client tables pinned (sam-dumont/wow-mcp#547)."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

from wow_forever_coach.kb import facts as kbfacts
from wow_forever_coach.kb import schema as kbschema

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "kb"))

import hunt  # noqa: E402

ALLOW = {
    "official.example": {"type": "official", "max_confidence": "high"},
    "news.official.example": {"type": "official", "max_confidence": "high"},
    "wago.tools": {"type": "datamined", "max_confidence": "high",
                   "paths": [{"match": "^/db2/[A-Za-z0-9]+(/csv)?\\?build=", "type": "client"}]},
    "guide-a.example": {"type": "guide", "max_confidence": "high"},
}
BUILD = "9.9.9.1"
DAY = date(2030, 1, 10)
GONE = "https://official.example/gone"
GUIDE = "https://guide-a.example/page"
NEWS = "https://news.official.example/article"

# A made-up talent with made-up ranks, and a made-up class spell learned at a made-up level.
TABLES = {
    "SpellName": [{"ID": "901", "Name_lang": "Glimmer Focus"}, {"ID": "902", "Name_lang": "Glimmer Focus"},
                  {"ID": "950", "Name_lang": "Summon Dusksteed"}, {"ID": "951", "Name_lang": "Summon Dawnsteed"}],
    "Talent": [{"ID": "70", "TabID": "5", "SpellRank_0": "901", "SpellRank_1": "902"}],
    "TalentTab": [{"ID": "5", "ClassMask": "16"}],
    "TraitDefinition": [{"ID": "3001", "SpellID": "901"}],
    "TraitNodeEntry": [{"ID": "4001", "TraitDefinitionID": "3001", "MaxRanks": "3"}],
    "SkillLine": [{"ID": "777", "CategoryID": "7"}],
    "SkillLineAbility": [{"ID": "8001", "SkillLine": "777", "Spell": "950"},
                         {"ID": "8002", "SkillLine": "777", "Spell": "951"}],
    "SpellLevels": [{"ID": "6001", "DifficultyID": "0", "SpellLevel": "33", "SpellID": "950"},
                    {"ID": "6002", "DifficultyID": "0", "SpellLevel": "33", "SpellID": "951"}],
}


def statement(sid: str, text: str, sources: list, **kw) -> dict:
    first = sources[0]["url"] if isinstance(sources[0], dict) else sources[0]
    return {"id": sid, "text": text, "source_url": first, "sources": sources,
            "source_type": kbschema.source_type(first, ALLOW), "date": "2030-01-01", "confidence": "medium",
            "scope": "forever", "last_verified": "2030-01-02", **kw}


def tree(*recs: dict) -> dict:
    return {"lanes": {"lane": {"lane": "lane", "statements": list(recs)}}}


class Pages:
    """{url: text}; any other URL is a 404. Counts the fetches."""

    def __init__(self, pages: dict[str, str]):
        self.pages, self.got = pages, []

    def get(self, url: str):
        self.got.append(url)
        return (200, f"<article>{self.pages[url]}</article>".encode()) if url in self.pages else (404, b"")


def silent(url, text, items):
    return {i["id"]: {"verdict": "silent", "quote": "", "says": ""} for i in items}


def test_a_statement_with_only_a_dead_source_gains_the_client_table_that_decides_it():
    rec = statement("s1", "Glimmer Focus is 3 points for priests now.",
                    [{"url": GONE, "unquoted": kbfacts.NO_LONGER}], **{"class": "PRIEST"})
    assert kbfacts.corroborate(rec, ALLOW)["label"] == "no source agrees"
    t = tree(rec)
    report = hunt.run(t, ALLOW, DAY, BUILD, Pages({}), TABLES)  # no model: the daily run
    got = t["lanes"]["lane"]["statements"][0]
    client = [s for s in got["sources"] if isinstance(s, dict) and s.get("result")]
    assert len(client) == 1 and "4001" in client[0]["query"] and client[0]["result"] == "MaxRanks 3"
    assert kbschema.source_type(client[0]["url"], ALLOW) == "client"
    facts = kbfacts.corroborate(got, ALLOW)
    assert facts["labels"][client[0]["covers"][0]] == "client data"
    # The page that no longer said it stays uncounted, even though it can't be fetched now.
    assert {"url": GONE, "unquoted": kbfacts.NO_LONGER} in got["sources"]
    assert got["hunt"]["found"] == ["client"] and got["hunt"]["date"] == DAY.isoformat()
    assert kbschema.check(got, ALLOW) == [] and kbfacts.label_problems(got, ALLOW) == []
    assert report["regained"]["s1"]["parts"][client[0]["covers"][0]] == "client data"


def test_class_mounts_named_by_their_class_read_each_spell_level_as_its_own_source():
    hunt.CLASS_MOUNTS["PRIEST"], hunt.CLASS_MOUNTS["MAGE"] = ("Summon Dusksteed",), ("Summon Dawnsteed",)
    try:
        rec = statement("m1", "Priests and Mages get a free level-33 mount.",
                        [{"url": GONE, "unquoted": kbfacts.NO_LONGER}])
        got = hunt.client_sources(rec, "m1", hunt.client_index(TABLES), BUILD)
        assert [s["result"] for s in got] == ["SpellLevel 33", "SpellLevel 33"]
        # Two facts of one table stay two sources (a record holds one source per URL).
        labels = kbfacts.corroborate({**rec, "sources": rec["sources"] + got}, ALLOW)["labels"]
        assert [labels[s["covers"][0]] for s in got] == ["client data", "client data"]
        wrong = statement("m2", "Priests get a free level-34 mount.", [GONE])
        assert hunt.client_sources(wrong, "m2", hunt.client_index(TABLES), BUILD) == []
    finally:
        del hunt.CLASS_MOUNTS["PRIEST"], hunt.CLASS_MOUNTS["MAGE"]


def test_a_cap_the_tables_deny_is_a_disagreeing_client_source():
    rec = statement("s2", "Glimmer Focus is 2 points.", [{"url": GUIDE, "quote": "two points"}],
                    **{"class": "PRIEST"})
    got = hunt.client_sources(rec, "s2", hunt.client_index(TABLES), BUILD)
    assert got[0]["stance"] == "disagree" and got[0]["says"]
    # Classic wording around it is no claim about Forever's cap.
    old = statement("s3", "Classic had Glimmer Focus at 2 points.", [GUIDE], **{"class": "PRIEST"})
    assert hunt.client_sources(old, "s3", hunt.client_index(TABLES), BUILD) == []


def test_an_unsupported_statement_keeps_its_label_and_a_hunt_record_that_waits_for_its_retry():
    rec = statement("u1", "Fog rolls in at dawn over the marsh.", [{"url": GUIDE, "quote": "Fog rolls in at dawn"}])
    other = statement("o1", "The marsh fog article.", [{"url": NEWS, "quote": "marsh fog"}])
    t = tree(rec, other)
    label = kbfacts.corroborate(rec, ALLOW)["label"]
    fetch = Pages({GUIDE: "Fog rolls in at dawn over the marsh.", NEWS: "An article about marsh fog and boats."})
    asked = []

    def judge(url, text, items):
        asked.append(url)
        return silent(url, text, items)

    report = hunt.run(t, ALLOW, DAY, BUILD, fetch, {}, judge=judge)
    got = t["lanes"]["lane"]["statements"][0]
    assert kbfacts.corroborate(got, ALLOW)["label"] == label
    assert NEWS in asked and got["hunt"]["searched"] == [GUIDE, NEWS] and got["hunt"]["found"] == []
    assert "u1" in report["unsupported"] and kbschema.check(got, ALLOW) == []
    # Hunted: not again the next day, again once the re-verification cadence has passed or the build moved.
    assert "u1" not in [rid for _, rid, _ in hunt.targets(t, ALLOW, DAY + timedelta(days=1), BUILD)]
    later = DAY + timedelta(days=hunt.RETRY_DAYS + 1)
    assert "u1" in [rid for _, rid, _ in hunt.targets(t, ALLOW, later, BUILD)]
    assert "u1" in [rid for _, rid, _ in hunt.targets(t, ALLOW, DAY + timedelta(days=1), "9.9.9.2")]


def test_a_page_that_says_otherwise_makes_it_disputed_with_both_quoted():
    rec = statement("d1", "The ferry leaves every 5 minutes.", [{"url": GUIDE, "quote": "every 5 minutes"}])
    other = statement("o2", "Ferry timetable news.", [{"url": NEWS, "quote": "ferry"}])
    t = tree(rec, other)
    fetch = Pages({GUIDE: "The ferry leaves every 5 minutes.", NEWS: "The ferry now leaves every 9 minutes."})

    def judge(url, text, items):
        if url == NEWS:
            return {"d1": {"verdict": "contradicts", "quote": "now leaves every 9 minutes", "says": "every 9"},
                    "o2": {"verdict": "supports", "quote": "The ferry", "says": ""}}
        return silent(url, text, items)

    hunt.run(t, ALLOW, DAY, BUILD, fetch, {}, judge=judge)
    facts = kbfacts.corroborate(t["lanes"]["lane"]["statements"][0], ALLOW)
    assert facts["label"].startswith("disputed") and facts["disagree"][0]["quote"] == "now leaves every 9 minutes"


def test_a_quote_not_on_the_page_is_dropped_and_an_own_page_that_says_nothing_is_marked():
    rec = statement("q1", "Bridges close at night.", [GUIDE])
    t = tree(rec)

    def judge(url, text, items):
        return {"q1": {"verdict": "supports", "quote": "bridges close at night", "says": ""}}

    hunt.run(t, ALLOW, DAY, BUILD, Pages({GUIDE: "Nothing about it here."}), {}, judge=judge)
    got = t["lanes"]["lane"]["statements"][0]
    assert got["sources"] == [{"url": GUIDE, "unquoted": kbfacts.NO_LONGER}]


def test_without_a_model_only_what_needs_no_call_changes():
    rec = statement("n1", "Glimmer Focus is 3 points.", [GUIDE], **{"class": "PRIEST"})
    t = tree(rec)
    report = hunt.run(t, ALLOW, DAY, BUILD, Pages({GUIDE: "Glimmer Focus guide."}), TABLES)
    # Its own page needs the model: the record waits whole, its client source with it.
    assert report["left"] == ["n1"] and report["changed"] == []
    assert "hunt" not in t["lanes"]["lane"]["statements"][0]
