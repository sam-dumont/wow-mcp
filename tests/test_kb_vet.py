"""The refresh job checks a model pass's records before its PR
(tools/kb/vet.py): a record a gate would refuse is dropped from the pass's
file, never committed, and named in the PR under "Dropped"; the rest folds
as before. 2026-11-22 (sam-dumont/wow-mcp#99): two flat records replaced shaman class-guide
records, the PR opened red and sat there for hours."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

from tests import kbtest
from wow_forever_coach.kb import api

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools" / "kb"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"kbvet_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


vet, gates, lifecycle = load("vet"), load("gates"), load("lifecycle")

PAGE = "https://worldofwarcraft.blizzard.com/en-us/news/24315281"
PAGE_TEXT = ("Shaman. Stormstrike now deals 100% weapon damage and its cooldown is 8 seconds, down from 150% "
             "weapon damage on a 6 second cooldown. Hunter pets no longer lose happiness while the hunter is dead.")
DAY = "2026-11-22"


def proposal(i: int, text: str, quote: str, **kw) -> dict:
    return {"id": f"refresh-{DAY}:hotfixes-{i}", "topic": "game rules", "text": text, "source_url": PAGE,
            "sources": [{"url": PAGE, "date": DAY, "quote": quote}],
            "source_type": "official", "date": DAY, "confidence": "high", "scope": "forever", "last_verified": DAY,
            "origin": "model proposal from the official page", **kw}


def test_a_record_the_gates_refuse_is_dropped_and_the_rest_folds(tmp_path):
    sources = {PAGE: PAGE_TEXT}
    shipped = api.document("research/classes.json")
    shaman = [r for k in ("facts", "notes") for r in shipped[k] if r["statement"] == "classes:shaman:3"]
    assert shaman
    flat = proposal(1, "Since 10 Nov Stormstrike hits for all of the weapon's damage every eight seconds.",
                    "Stormstrike now deals 100% weapon damage", topic="shaman", supersedes="classes:shaman:3")
    good = proposal(2, "A dead hunter's pet keeps its happiness since the 10 Nov hotfix.",
                    "Hunter pets no longer lose happiness while the hunter is dead.")
    doc = {"schema": 2, "lane": f"refresh-{DAY}", "rules": {}, "statements": [flat, good], "contradictions": [],
           "open_questions": []}
    with kbtest.over_real(tmp_path, {f"research/refresh-{DAY}.json": doc}):
        dropped = vet.vet(sources, date(2026, 11, 22))

        assert [d["id"] for d in dropped] == [flat["id"]]
        assert "class" in dropped[0]["why"]
        kept = api.document(f"research/refresh-{DAY}.json")
        assert [s["id"] for s in kept["statements"]] == [good["id"]]
        # What the job then folds and gates: the guide's record untouched, the good one in.
        before = gates.head_files()
        before.pop(f"research/refresh-{DAY}.json")
        tree = lifecycle.load()
        lifecycle.run(tree, date(2026, 11, 22))
        lifecycle.write(tree)
        after = gates.head_files()
    assert gates.record_problems(before, after, sources, gates.kbschema.load_allow()) == []
    lane = after["research/classes.json"]
    assert "classes:shaman:3" in lane["groups"] and all(r in lane["facts"] + lane["notes"] for r in shaman)
    assert any(good["id"] in (d.get("groups") or {}) for d in after.values())


def test_the_dropped_section_names_each_record_and_why(tmp_path):
    md = vet.markdown([{"id": "refresh-x:1", "file": "research/classes.json",
                        "why": "schema: statement refresh-x:1: class None is not one of the guide's classes"}])
    assert md.startswith("## Dropped\n") and "`refresh-x:1`" in md and "class None" in md
    assert vet.markdown([]) == ""


def test_no_model_pass_nothing_to_vet(tmp_path):
    with kbtest.over_real(tmp_path, {}) as p:
        before = p.read_bytes()
        assert vet.vet({}, date(2026, 11, 22)) == []
        assert p.read_bytes() == before


def test_a_dropped_statement_leaves_its_post_lines_refused_with_the_reason(tmp_path):
    """13 Dec 2026: the class-change post's statements had no class, the check dropped them, and the
    coverage gate then refused the whole PR for the lines they had covered. Each quote of a dropped
    statement becomes a refusal of its post line, with the check's reason."""
    coverage = load("coverage")
    post = "https://us.forums.blizzard.com/en/wow/t/2447984/1"
    line = "Stormstrike now deals 100% weapon damage and its cooldown is 8 seconds."
    flat = proposal(1, "Since 13 Dec Stormstrike hits for all of the weapon's damage every eight seconds.",
                    "Stormstrike now deals 100% weapon damage", topic="shaman", supersedes="classes:shaman:3",
                    source_url=post)
    flat["sources"] = [{"url": post, "date": DAY, "quote": "Stormstrike now deals 100% weapon damage"}]
    doc = {"schema": 2, "lane": f"refresh-{DAY}", "rules": {}, "statements": [flat], "contradictions": [],
           "open_questions": []}
    cov = {**api.document("coverage.json")}
    cov["posts"] = {**cov.get("posts", {}), coverage.post_key(post): {"read": DAY, "lines": 1, "refused": []}}
    with kbtest.over_real(tmp_path, {f"research/refresh-{DAY}.json": doc, "coverage.json": cov}):
        dropped = vet.vet({post: line}, date(2026, 11, 22))
        assert [d["id"] for d in dropped] == [flat["id"]] and "record" not in dropped[0]
        problems, table = coverage.check({post: line})
    assert not [p for p in problems if "Stormstrike" in p]
    row = table[post][0]
    assert "refused by the checks" in row["refused"] and "class" in row["refused"]
