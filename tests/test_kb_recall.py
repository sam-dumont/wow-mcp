"""The KB recall set (docs/design/coaching.md, section 6): 55 facts a coach needs, each the question a player
would ask and the KB rows that answer it (tools/answer_review/kb_recall.yaml). Each question goes through the
KB's real search path (kb.build, KB.search_page: FTS5 and bm25, what kb_search serves), with no model and no
private data. The test reads row ids, never row text (sam-dumont/wow-mcp#547), and guards recall at the recorded baseline: it
fails when fewer facts are found in the first page, so a ranking change that loses a fact is seen, and a change
that finds more raises the baseline."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from wow_forever_coach.analysis import kb

SET = Path(__file__).resolve().parents[1] / "tools" / "answer_review" / "kb_recall.yaml"
DATA = yaml.safe_load(SET.read_text(encoding="utf-8"))
IN_KB = [f for f in DATA["facts"] if f["class"] != "absent"]
ABSENT = [f for f in DATA["facts"] if f["class"] == "absent"]


@pytest.fixture(scope="module")
def index():
    # The stack's and CI's KB: no download of the client tables (stack.py sets the same).
    return kb.build({"KB_GAME_TABLES": "off"})


def ranks(index, f: dict) -> list[int]:
    page = index.search_page(f["q"], limit=DATA["k"])["results"]
    return [i + 1 for i, r in enumerate(page) if r["id"] in f["rows"]]


def indexed(index, f: dict) -> bool:
    return any(index.db.execute("SELECT 1 FROM docs WHERE id = ?", (r,)).fetchone() for r in f["rows"])


def test_the_set_is_whole_and_well_formed():
    ids = [f["id"] for f in DATA["facts"]]
    assert len(ids) == len(set(ids)) == 55
    assert all(f["q"].strip() and f["fact"].strip() for f in DATA["facts"])
    assert all(f["rows"] for f in IN_KB), [f["id"] for f in IN_KB if not f["rows"]]
    assert all(f["why"].strip() for f in ABSENT)
    assert DATA["baseline"] == sum(f["at_baseline"] == "hit" for f in IN_KB)

def test_recall_does_not_drop_below_the_baseline(index, capsys):
    found = {f["id"]: ranks(index, f) for f in IN_KB}
    hits = [i for i, r in found.items() if r]
    # A fact found at the baseline whose rows all left the index (a refresh renamed or dropped them) is a stale
    # entry, not a ranking regression: it is named below, and the set gets the new row ids.
    gone = [f["id"] for f in IN_KB if f["at_baseline"] == "hit" and not found[f["id"]] and not indexed(index, f)]
    with capsys.disabled():
        print(f"\nKB recall@{DATA['k']}: {len(hits)}/{len(IN_KB)} facts in the KB "
              f"({len(hits)}/{len(DATA['facts'])} of all 55), baseline {DATA['baseline']}")
        print("  missed:", ", ".join(f["id"] for f in IN_KB if not found[f["id"]]) or "none")
        if gone:
            print("  rows no longer in the index (update the set):", ", ".join(gone))
    assert len(hits) >= DATA["baseline"] - len(gone), (
        f"recall@{DATA['k']} fell to {len(hits)} below the baseline {DATA['baseline']}; "
        f"missed: {[i for i, r in found.items() if not r]}")
    # A change that finds new facts may not lose one it found before, even when the count holds.
    lost = [f["id"] for f in IN_KB if f["at_baseline"] == "hit" and not found[f["id"]] and f["id"] not in gone]
    assert not lost, f"found at the baseline, missed now: {lost}"


@pytest.mark.parametrize("f", ABSENT, ids=[f["id"] for f in ABSENT])
@pytest.mark.xfail(reason="not in the KB (each fact's `why` in the set); it passes once its rows are named",
                   strict=True)
def test_an_absent_fact_is_found_once_the_kb_has_it(index, f):
    assert f["rows"], f["why"]
    assert ranks(index, f)
