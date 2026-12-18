"""The research lanes as fact rows (wow_forever_coach.kbrows): what a row needs, one open row per key, the groups the
guides read, and the rows a character's brief gets. Synthetic rows, no KB build."""
from __future__ import annotations

from datetime import date

from wow_forever_coach import kbrows
from wow_forever_coach.kb import schema as kbschema
from wow_forever_coach.kb import statements as kbstatements

ALLOW = kbschema.load_allow()
SRC = {"source_url": "https://worldofwarcraft.blizzard.com/news/24301514", "source_type": "official",
       "confidence": "high", "scope": "forever", "last_verified": "2026-12-07", "date": "2026-09-30"}
EVERYONE = {"classes": [], "specs": [], "levels": None, "modes": ["pve", "pvp"]}


def fact(i: str, **kw) -> dict:
    return {"id": i, "subject": "game:dual_spec", "attribute": "level_required", "applies_to": EVERYONE,
            "valid_from": "2026-09-30", "valid_until": None, "old": None, "new": "40", "unit": "level",
            "effect": "Dual spec opens at level 40", "quote": "Dual specialization is available at level 40",
            "statement": "g:1", **SRC, **kw}


def note(i: str, **kw) -> dict:
    return {"id": i, "subject": "class:WARRIOR/Arms", "aspect": "how_to_play", "text": "Arms levels well.",
            "applies_to": {**EVERYONE, "classes": ["WARRIOR"]}, "statement": "g:2", **SRC, **kw}


def lane(facts, notes=()) -> dict:
    return {"groups": {"g:1": {"title": "Dual spec"}, "g:2": {"class": "WARRIOR", "spec": "Arms", "topic": "spec",
                                                               "sources": ["https://www.icy-veins.com/forever/x"]}},
            "facts": list(facts), "notes": list(notes)}


def test_a_row_needs_a_resolved_subject_a_vocabulary_word_and_a_short_quote():
    assert kbrows.fact_problems(fact("a"), ALLOW) == []
    assert kbrows.note_problems(note("n"), ALLOW) == []
    bad = kbrows.fact_problems(fact("b", subject="spell:999999999", attribute="speed",
                                    quote=" ".join(["word"] * 16)), ALLOW)
    assert any("doesn't resolve" in e for e in bad) and any("vocabulary" in e for e in bad)
    assert any("16 words" in e for e in bad)
    # The subject is of the row's classes; a spell it names besides may be another class's.
    rogue = {**EVERYONE, "classes": ["WARRIOR"]}
    assert any("ROGUE" in e for e in kbrows.fact_problems(fact("c", subject="spell:2070", applies_to=rogue), ALLOW))
    assert kbrows.fact_problems(fact("d", subject="class:WARRIOR", also=["spell:2070"], applies_to=rogue),
                                ALLOW) == []


def test_one_open_row_per_key_and_only_supersedes_closes_one():
    two = lane([fact("a"), fact("b", new="42")])
    assert any("second open row" in e for e in kbrows.file_problems(two, ALLOW))
    closed = lane([fact("a", valid_until="2026-12-01")])
    assert any("belongs in research-history.json" in e for e in kbrows.file_problems(closed, ALLOW))
    # Another applies_to is another key; a row naming an open one in supersedes is refused until it moves.
    pvp = fact("c", applies_to={**EVERYONE, "modes": ["pvp"]}, supersedes="a")
    assert any("still open" in e for e in kbrows.file_problems(lane([fact("a"), pvp]), ALLOW))
    assert kbrows.file_problems({"closed": True, "facts": [fact("a", valid_until="2026-12-01")]}, ALLOW) == []
    assert any("group" in e for e in kbrows.file_problems(lane([fact("a", statement="nowhere")]), ALLOW))


def test_the_guides_read_one_entry_per_group_with_its_rows_and_sources():
    got = {g["id"]: g for g in kbstatements.statements(lane([fact("a")], [note("n"), note("m", text="Use Overpower")]))}
    arms = got["g:2"]
    assert (arms["class"], arms["spec"], arms["topic"]) == ("WARRIOR", "Arms", "spec")
    assert arms["text"] == "Arms levels well. Use Overpower." and arms["rows"] == ["n", "m"]
    assert arms["sources"] == [SRC["source_url"], "https://www.icy-veins.com/forever/x"]
    assert got["g:1"]["text"] == "Dual spec opens at level 40."
    gone = {**lane([fact("a")]), "groups": {"g:1": {"expires": "2026-10-01"}, "g:2": {}}}
    assert kbstatements.statements(gone, date(2026, 12, 7)) == []


def test_a_brief_carries_the_characters_own_rows_and_everyones():
    # A game rule comes from the game-rules lane; another lane's row on a game system, a boss's loot reached
    # through its dungeon and a hunter-only system stay out (kb_search finds them).
    rows = [fact("game-rules:all"), fact("pvp:aside"), fact("game-rules:pets", subject="game:hunter_pets"),
            fact("dungeons:loot", subject="item:1", attribute="obtained_from", also=["dungeon:1"]),
            fact("game-rules:lvl", attribute="xp", applies_to={**EVERYONE, "levels": [50, 60]}),
            fact("war", subject="class:WARRIOR", attribute="effect", effect="Warriors only",
                 applies_to={**EVERYONE, "classes": ["WARRIOR"]}),
            fact("mage", subject="class:MAGE", attribute="effect", effect="Mages only",
                 applies_to={**EVERYONE, "classes": ["MAGE"]}),
            fact("game-rules:later", attribute="cost", valid_from="2027-01-01")]
    ids = {r["id"] for r in kbrows.mine("WARRIOR", "Arms", 20, rows=rows)}
    assert ids == {"game-rules:all", "war", "game-rules:later"}
    # The class's and the game rules' rows whole, by statement; the other lanes' as an index by subject.
    b = kbrows.block("WARRIOR", "Arms", 20, today=date(2026, 12, 7)) or {}
    assert b["columns"] == list(kbrows.COLUMNS) and b["rows"] and b["index"]
    assert {g[0].split(":")[0] for g in b["rows"] + (b.get("coming") or [])} <= set(kbrows.FULL_LANES)
    rid = f"{b['rows'][0][0]}:{b['rows'][0][3][0][0]}"
    assert rid in {r["id"] for r in kbrows.facts()}  # a row's id rebuilds from its group
    assert all(len(c) >= 3 for g in b["rows"] for c in g[3])
    assert all(g[2] <= "2026-12-07" for g in b["rows"]) and all(g[2] > "2026-12-07" for g in b.get("coming") or [])
    # One call reads an indexed subject's rows whole, with their quotes, paged.
    subject = b["index"][0][0]
    got = kbrows.subject_page(subject)
    assert got["rows"] and len(got["rows"]) >= b["index"][0][3] and all("quote" in r or "text" in r
                                                                       for r in got["rows"])
    assert kbrows.subject_page("game:realm_rules")["pages"] > 1 and "next_page" in kbrows.subject_page(
        "game:realm_rules")
