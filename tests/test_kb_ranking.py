"""KB search order and kb_rule's near names (docs/design/coaching.md, section 6, step 6), on a small fixture KB:
behaviour only (sam-dumont/wow-mcp#547), never the packaged KB's rows or counts. The packaged KB's recall is tests/test_kb_recall.py."""

from __future__ import annotations

from wow_forever_coach.analysis import kb


def doc(i: str, kind: str, title: str, body: str = "") -> dict:
    return {"id": i, "kind": kind, "title": title, "body": body or title}


def ids(k: kb.KB, q: str, **kw) -> list[str]:
    return [r["id"] for r in k.search(q, **kw)]


def test_a_sourced_statement_ranks_above_rows_that_only_carry_the_name():
    k = kb.KB([doc(f"item:{n}", "item", f"Darkspear Islands Ration {n}") for n in range(6)]
              + [doc("npc:1", "npc", "Darkspear Islands Battlemaster"),
                 doc("q:1", "kb-open-question", "pvp: open question", "Darkspear Islands queue size?"),
                 doc("s:1", "kb-statement", "pvp Battle for the Darkspear Islands", "Darkspear Islands is a battleground.")])
    got = ids(k, "Darkspear Islands")
    assert got[0] == "s:1" and got[1] == "q:1"
    # Asking for a kind still gets that kind; a row named exactly as the query still comes first.
    assert set(ids(k, "Darkspear Islands", kind="item")) == {f"item:{n}" for n in range(6)}
    k2 = kb.KB([doc("item:9", "item", "Magician's Cord"), doc("s:2", "kb-statement", "hotfixes", "Magician's Cord")])
    assert ids(k2, "Magician's Cord")[0] == "item:9"


def test_a_thin_all_words_set_is_followed_by_rows_with_most_of_the_words():
    k = kb.KB([doc("quest:1", "quest", "Felcloth farm circlet"),
               doc("s:1", "static-rule", "Rule econ.cloth_by_mob_level", "Felcloth drops from demons of level 50 and up"),
               doc("s:2", "kb-statement", "economy", "where to farm"),
               doc("item:1", "item", "Bolt of Felcloth")])
    page = k.search_page("Felcloth farm")
    got = [r["id"] for r in page["results"]]
    assert page["matched_terms"] == "all_then_some" and page["total"] == 4
    assert got[0] == "quest:1" and set(got[1:3]) == {"s:1", "s:2"} and got[3] == "item:1"
    # Paging the same query keeps the same set and order: each page continues the last.
    pages = [k.search_page("Felcloth farm", limit=2, offset=n)["results"] for n in (0, 2)]
    assert [r["id"] for p in pages for r in p] == got


def test_a_full_page_of_rows_with_every_word_stays_all_words():
    k = kb.KB([doc(f"s:{n}", "kb-statement", f"dual spec note {n}", "dual spec cost") for n in range(10)]
              + [doc("s:x", "kb-statement", "cost", "cost only")])
    page = k.search_page("dual spec cost", limit=8)
    assert page["matched_terms"] == "all" and page["total"] == 10
    assert "s:x" not in [r["id"] for r in page["results"]]
    nothing = k.search_page("dual nonexistentxyz")
    assert nothing["matched_terms"] == "any" and nothing["total"] == 10


def test_kb_rule_offers_the_nearest_names_for_an_unknown_one():
    rules = {"creature.damage": {"value": 1}, "econ.dual_spec": {"value": 2}, "talents.dual_spec": {"value": 3},
             "riding.apprentice": {"value": 4}, "talents.dual_spec@levelling": {"value": 5}}
    k = kb.KB([], {"rules": rules})
    assert "creature.damage" in k.nearest_rules("mobs.outdoor_damage")
    near = k.nearest_rules("dual spec")
    assert set(near[:2]) == {"econ.dual_spec", "talents.dual_spec"} and not any("@" in n for n in near)
    assert k.nearest_rules("zzzz") == []
