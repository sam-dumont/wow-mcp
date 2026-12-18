"""Dated facts and corroboration (wow_forever_coach.kb.facts): fixtures only,
no value of the shipped KB pinned (sam-dumont/wow-mcp#547)."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from wow_forever_coach.analysis import kb
from wow_forever_coach.kb import facts as kbfacts
from wow_forever_coach.kb import schema as kbschema

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "kb"))

ALLOW = {
    "official.example": {"type": "official", "max_confidence": "high"},
    "news.official.example": {"type": "official", "max_confidence": "high"},
    "tables.example": {"type": "datamined", "max_confidence": "high",
                       "paths": [{"match": "^/db2/", "type": "client"}]},
    "guide-a.example": {"type": "guide", "max_confidence": "high"},
    "guide-b.example": {"type": "guide", "max_confidence": "high"},
    "guide-c.example": {"type": "guide", "max_confidence": "medium"},
    "wiki.example": {"type": "community", "max_confidence": "high"},
    "shop.example": {"type": "commercial", "max_confidence": "low"},
}
OPEN = "2030-03-10"


def rec(source_url: str, sources=(), **kw) -> dict:
    return {"text": "A fact.", "source_url": source_url, "sources": list(sources),
            "source_type": kbschema.source_type(source_url, ALLOW), "date": "2030-01-01", "confidence": "high",
            "scope": "forever", "last_verified": "2030-01-02", **kw}


DATED = {"dated": [{"until": OPEN, "value": False, "statement": "Shut."},
                   {"from": OPEN, "value": True, "statement": "Open.", "event": "opens", "event_past": "opened"}]}


def test_a_dated_value_flips_on_its_day():
    before = kbfacts.in_force(DATED, date(2030, 3, 7))
    assert (before["value"], before["statement"]) == (False, "Shut.")
    assert before["next_change"] == {"on": OPEN, "value": True, "say": "opens 10 Mar 2030, in 3 days"}
    on = kbfacts.in_force(DATED, date(2030, 3, 10))
    assert on["value"] is True and on["since"]["say"] == "opened 10 Mar 2030, today" and "next_change" not in on
    assert kbfacts.in_force({"value": 1}, date(2030, 3, 7)) == {"value": 1}  # no `dated`: as it is


def test_dated_periods_are_checked():
    assert kbfacts.dated_problems(DATED) == []
    assert kbfacts.dated_problems({"dated": [{"value": 1}]}) == ["dated[0] has neither from nor until"]
    assert kbfacts.dated_problems({"dated": [{"from": "10 March", "value": 1}]})
    assert kbfacts.dated_problems({"dated": [{"until": "2030-03-10", "value": 1},
                                             {"from": "2030-03-01", "value": 2}]}) == ["dated periods overlap"]


def test_the_label_comes_from_the_sources_together():
    one = rec("https://guide-a.example/x")
    assert kbfacts.corroborate(one, ALLOW)["label"] == "single guide"
    assert kbfacts.corroborate(one, ALLOW)["confidence"] == "low"  # one guide is not "high" whatever it says
    three = rec("https://guide-a.example/x", ["https://guide-b.example/y", "https://guide-c.example/z"])
    f = kbfacts.corroborate(three, ALLOW)
    assert (f["label"], f["agree"], f["confidence"]) == ("3 guides agree", 3, "high")
    mixed = rec("https://guide-a.example/x", ["https://wiki.example/w"])
    assert kbfacts.corroborate(mixed, ALLOW)["label"] == "2 sources agree (1 guide, 1 community source)"


def test_one_site_twice_is_one_source():
    twice = rec("https://guide-a.example/x", ["https://guide-a.example/y"])
    assert kbfacts.corroborate(twice, ALLOW)["agree"] == 1
    syndicated = rec("https://official.example/a", ["https://news.official.example/a"])
    assert kbfacts.corroborate(syndicated, ALLOW)["agree"] == 1


def test_official_and_client_labels_need_their_quote():
    bare = rec("https://official.example/a")
    assert kbfacts.corroborate(bare, ALLOW)["label"] == "official, unquoted"
    quoted = rec("https://official.example/a", [{"url": "https://official.example/a", "quote": "It is so."}])
    assert kbfacts.corroborate(quoted, ALLOW)["label"] == "official"
    client = rec("https://tables.example/db2/Spell", [{"url": "https://tables.example/db2/Spell", "query": "q",
                                                       "result": "r"}])
    assert kbfacts.corroborate(client, ALLOW)["label"] == "client data"


def test_a_lower_source_never_overturns_a_higher_one():
    against = {"url": "https://shop.example/s", "stance": "disagree", "says": "Otherwise.", "quote": "Not so."}
    client = rec("https://tables.example/db2/Spell", [{"url": "https://tables.example/db2/Spell", "query": "q",
                                                       "result": "r"}, against])
    f = kbfacts.corroborate(client, ALLOW)
    assert f["label"] == "client data" and f["disagree"] == []
    assert [o["quote"] for o in f["outranked"]] == ["Not so."]
    # At the same rank or above, it is disputed, each side named.
    peers = rec("https://guide-a.example/x", ["https://guide-b.example/y",
                                              {**against, "url": "https://official.example/o"}])
    f = kbfacts.corroborate(peers, ALLOW)
    assert f["label"] == "disputed: 2 guides vs official" and f["confidence"] == "low"
    assert [d["url"] for d in f["disagree"]] == ["https://official.example/o"]


def test_a_source_that_backs_part_of_the_value_labels_that_part():
    r = rec("https://guide-a.example/x",
            ["https://guide-b.example/y",
             {"url": "https://official.example/a", "quote": "Level 40.", "covers": ["level"]}],
            value={"level": 40, "cost": 50})
    f = kbfacts.corroborate(r, ALLOW)
    assert f["labels"] == {"cost": "2 guides agree", "level": "official"}
    assert f["label"] == "2 guides agree"  # the whole fact is as strong as its weakest part


def test_the_source_type_is_never_written_by_hand():
    r = rec("https://guide-a.example/x", [{"url": "https://guide-a.example/x", "type": "official"}])
    assert any("unknown keys ['type']" in e for e in kbschema.check(r, ALLOW))
    assert kbfacts.entries(rec("https://guide-a.example/x"), ALLOW)[0]["type"] == "guide"


def test_a_source_that_says_why_it_has_no_quote():
    gone = {"url": "https://official.example/a", "unquoted": kbfacts.NO_LONGER}
    alone = rec("https://official.example/a", [gone])
    assert kbfacts.corroborate(alone, ALLOW)["label"] == "no source agrees"
    beside = rec("https://official.example/a", [gone, {"url": "https://guide-a.example/x", "quote": "So."}])
    assert kbfacts.corroborate(beside, ALLOW)["label"] == "single guide"
    down = rec("https://official.example/a", [{"url": "https://official.example/a",
                                               "unquoted": kbfacts.UNREACHABLE}])
    f = kbfacts.corroborate(down, ALLOW)
    assert f["label"] == "official, unquoted" and f["sources"][0]["unquoted"] == kbfacts.UNREACHABLE
    assert kbfacts.label_problems(alone, ALLOW) == kbfacts.label_problems(down, ALLOW) == []
    both = rec("https://official.example/a", [{**gone, "quote": "It is so."}])
    assert any("both" in e for e in kbfacts.label_problems(both, ALLOW))
    odd = rec("https://official.example/a", [{**gone, "unquoted": "didn't look"}])
    assert any("unquoted" in e for e in kbschema.source_objects(odd))


def test_no_shipped_statement_is_unquoted_without_saying_why():
    allow = kbschema.load_allow()
    for p in sorted(Path(__file__).resolve().parents[1].joinpath("data", "kb", "research").glob("*.json")):
        for r in json.loads(p.read_text(encoding="utf-8")).get("statements") or []:
            for e in kbfacts.entries(r, allow):
                if e["type"] in kbfacts.TOP:
                    assert e.get("quote") or e.get("result") or e.get("unquoted"), (p.name, r.get("id"), e["url"])


def test_the_gates_refuse_a_label_its_sources_dont_back():
    bare = rec("https://official.example/a")
    assert any("quotes none" in e for e in kbfacts.label_problems(bare, ALLOW))
    assert any("no quote" in e for e in kbfacts.label_problems(bare, ALLOW))
    good = rec("https://official.example/a", [{"url": "https://official.example/a", "quote": "It is so."}])
    assert kbfacts.label_problems(good, ALLOW) == []
    assert kbfacts.label_problems({**good, "label": "official"}, ALLOW) == [
        "label is derived from the sources, never stored"]
    assert any(e.startswith("agree 3") for e in kbfacts.label_problems({**good, "agree": 3}, ALLOW))
    client = rec("https://tables.example/db2/Spell", [{"url": "https://tables.example/db2/Spell"}])
    assert any("query and result" in e for e in kbfacts.label_problems(client, ALLOW))

    import gates

    page = {"https://official.example/a": "Header. It   is so. Footer."}
    assert gates.label_of(good, ALLOW, page) == []
    assert any("not on the page" in e for e in gates.label_of(good, ALLOW, {"https://official.example/a": "No."}))
    assert any("wasn't read" in e for e in gates.label_of(good, ALLOW, {}))


def test_the_refresh_keeps_only_a_quote_found_on_its_page():
    import refresh

    allow = {**ALLOW, "worldofwarcraft.blizzard.com": {"type": "official", "max_confidence": "high"}}
    url = "https://worldofwarcraft.blizzard.com/news/1"
    page = "Patch notes. Mages now learn Blink at level 22. Other things."
    prop = {"topic": "t", "text": "Blink is trained at 22.", "confidence": "high", "supersedes": "",
            "post_number": 0}
    kept, bad = refresh.to_records([{**prop, "quote": "Mages now learn Blink at level 22."}], url, "p", allow,
                                   "2030-01-01", set(), source=page)
    assert [r["sources"][0]["quote"] for r in kept] == ["Mages now learn Blink at level 22."] and not bad
    assert kept[0]["agree"] == 1 and kbfacts.label_problems(kept[0], allow) == []
    kept, bad = refresh.to_records([{**prop, "quote": "Blink at 20."}], url, "p", allow, "2030-01-01", set(),
                                   source=page)
    assert not kept and bad[0]["why"] == "its quote is not on the page"


def test_served_hits_say_what_holds_today():
    r = {**rec("https://guide-a.example/x", ["https://guide-b.example/y"]), **DATED}
    doc = {"id": "static-rule:x", "kind": "static-rule", "title": "Rule x", "body": kb.dated_body(r, "", "value"),
           "source": r["source_url"], "fact": kb.fact_of(r, ALLOW)}
    k = kb.KB([doc])
    hit = k.search("Shut")[0]
    assert hit["label"] == "2 guides agree" and hit["agree"] == 2 and len(hit["sources"]) == 2
    assert hit["now"]["value"] in (True, False) and hit["now"]["as_of"] == kbfacts.today().isoformat()
    got = k.get(["static-rule:x"])[0]
    assert got["now"] == hit["now"] and "Open." in got["body"] and "Shut." in got["body"]
