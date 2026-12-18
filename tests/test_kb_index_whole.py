"""Every record in the research files reaches the search index (a KB row search can't find is a defect: the
holy priest raid build sat in class-meta `builds`, a collection the index builder never read). Counted from the
files, never pinned (sam-dumont/wow-mcp#547). Deliberate exclusions, named: a statement retired by a refresh (superseded or
expired, kbschema.retired_ids) and a record the schema refuses (listed in meta rules_refused)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from wow_forever_coach.analysis import kb
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.kb import schema as kbschema


@pytest.fixture(scope="module")
def index():
    return kb.build({"KB_GAME_TABLES": "off"})


def lane_files():
    return [(Path(n), d) for n, d in kbrules.lanes()]


def test_every_record_collection_in_the_research_files_is_indexed():
    for p, f in lane_files():
        collections = {k for k, v in f.items() if isinstance(v, (list, dict)) and v}
        assert collections <= set(kb.RESEARCH_COLLECTIONS), (p.name, collections - set(kb.RESEARCH_COLLECTIONS))


def test_the_index_holds_every_research_record(index):
    files = lane_files()
    retired = kbschema.retired_ids([r for _, f in files for r in f.get("statements") or []],
                                   datetime.now(UTC).date())
    refused = " ".join(index.meta.get("rules_refused") or [])
    expected = []
    for p, f in files:
        lane = f.get("lane") or p.stem
        for key in ("statements", "contradictions", "builds"):
            expected += [r["id"] for r in f.get(key) or [] if r["id"] not in retired]
        expected += [kb.open_question_id(lane, i, q) for i, q in enumerate(f.get("open_questions") or [], 1)]
        expected += [r.get("id") or f"{lane}:paths:{c.lower()}" for c, r in (f.get("paths") or {}).items()]
        expected += [f"static-rule:{n}" for n in f.get("rules") or {}]
    assert len(expected) == len(set(expected)), "two records share an id: the index keeps only one"
    have = {r[0] for r in index.db.execute("SELECT id FROM docs")}
    missing = [i for i in expected if i not in have and i.removeprefix("static-rule:") not in refused]
    assert not missing, missing[:20]
