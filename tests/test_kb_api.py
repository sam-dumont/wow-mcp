"""The KB's file and its one door (wow_forever_coach/kb): documents in and out unchanged, real deletes, changesets that
rebuild the same file, retrieval under a budget. Run on the committed fixture rows (tests/fixtures/kbdb)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import kbtest
from wow_forever_coach.kb import api, publish, store


@pytest.fixture
def fx(tmp_path):
    p = kbtest.fixture_db(tmp_path)
    with api.use(p):
        yield p


def tree_docs() -> dict[str, object]:
    out = {}
    for p in sorted(kbtest.FIXTURE.rglob("*")):
        if p.suffix in (".json", ".md"):
            text = p.read_text(encoding="utf-8")
            out[p.relative_to(kbtest.FIXTURE).as_posix()] = text if p.suffix == ".md" else json.loads(text)
    return out


def test_every_document_comes_back_as_written(fx):
    want = tree_docs()
    assert api.names() == sorted(want)
    for name, doc in want.items():
        assert json.dumps(api.document(name)) == json.dumps(doc), name  # key order too


def test_a_write_changes_only_its_rows_and_a_delete_deletes(fx):
    doc = api.document("research/levelling.json")
    gone = doc["facts"].pop(0)["id"]
    doc["facts"][0] = {**doc["facts"][0], "new": "changed"}
    assert api.put_document("research/levelling.json", doc) == 2  # one row put, one deleted
    db = store.connect(fx, readonly=True)
    assert db.execute("SELECT COUNT(*) FROM row WHERE key = ?", (gone,)).fetchone()[0] == 0
    assert api.document("research/levelling.json") == doc
    api.delete_document("riding.md")
    assert not api.exists("riding.md") and api.document("riding.md") is None


def test_a_changeset_rebuilds_the_same_file(fx, tmp_path):
    base = tmp_path / "base.sqlite"
    kbtest.build(base, {}, base=fx)
    doc = api.document("balance.json")
    doc["records"] = [doc["records"][2], *doc["records"][:2], {**doc["records"][3], "effect": "new words"}]
    api.put_document("balance.json", doc)
    api.close_row("research/levelling.json", "facts", api.document("research/levelling.json")["facts"][0]["id"],
                  "2026-12-12", "research-history.json")
    api.put_vectors({"k1": [0.5] * 384})
    changes = api.changeset(base)
    ops = [c["op"] for c in changes]
    assert {"put", "del", "order", "vec"} <= set(ops)
    db = store.connect(base)
    store.apply(db, json.loads(json.dumps(changes)))
    db.commit()
    assert store.content_hash(db) == store.content_hash(store.connect(fx, readonly=True))
    with api.use(base):
        assert api.document("balance.json") == doc


def test_by_subject_keeps_to_its_budget_and_its_day(fx):
    every = api.by_subject(["class:DRUID"])["rows"]
    assert every and all(r["subject"].startswith("class:DRUID") for r in every)
    assert {r["subject"] for r in every} >= {"class:DRUID", "class:DRUID/Feral Combat"}
    small = api.by_subject(["class:DRUID"], budget_chars=len(store.dumps(every[0])) + 4)
    assert len(small["rows"]) == 1 and small["left"] == len(every) - 1
    assert api.by_subject(["class:DRUID"], as_of="1999-01-01", colls=("facts",))["rows"] == []  # not in force yet
    assert api.by_subject(["class:DRUID"], as_of="1999-01-01", colls=("notes",))["rows"]  # a note has no day


def test_history_holds_the_closed_rows(fx):
    fid = api.document("research/levelling.json")["facts"][0]["id"]
    subject = api.document("research/levelling.json")["facts"][0]["subject"]
    assert api.close_row("research/levelling.json", "facts", fid, "2026-12-12", "research-history.json", by="x")
    got = api.history(subject)
    assert got[0]["key"] == fid and got[0]["valid_until"] == "2026-12-12" and got[0]["superseded_by"] == "x"
    assert fid not in {r["key"] for r in api.by_subject([subject])["rows"]}


def test_related_is_bounded_by_its_budget_not_by_the_kb():
    words = ["warrior", "rage", "charge", "mage", "frost", "nova", "rogue", "poison", "priest", "shield"]
    cands = [{"id": f"s{i}", "text": f"{words[i % 10]} {words[(i * 3) % 10]} rule number {i}"} for i in range(2000)]
    got = api.related("the warrior's charge now costs less rage", cands, budget_chars=600)
    assert got and sum(len(c["text"]) + len(c["id"]) + 4 for c in got) <= 600
    assert all("warrior" in c["text"] or "charge" in c["text"] or "rage" in c["text"] for c in got)
    bigger = api.related("the warrior's charge now costs less rage", cands * 10, budget_chars=600)
    assert len(bigger) == len(got)


def test_vectors_round_trip_as_float16(fx):
    np = pytest.importorskip("numpy")
    api.put_vectors({"a": [1.0] + [0.0] * 383, "b": [0.0, 1.0] + [0.0] * 382})
    keys, mat = api.vectors()
    assert keys == ["a", "b"] and mat.shape == (2, 384) and mat.dtype == np.float32
    api.put_vectors({"b": [0.0, 1.0] + [0.0] * 382}, keep_only=True)
    assert api.vector_keys() == {"b"}


def test_the_pin_builds_the_file_it_names(tmp_path):
    """data/kb.lock at this commit and its pending changes give the content the lock says (materialize_at reads
    them from git, as the gates' base does)."""
    lk = publish.lock()
    got = publish.materialize_at("HEAD", tmp_path / "head.sqlite")
    assert got["base"] == lk["content"]
    assert got["changes"] == len(publish.change_files())


def test_the_pin_needs_no_history():
    """The base is a published file pinned by its manifest digest: a clone of one commit (the public repository
    is one) builds the KB without any older commit."""
    base = publish.lock()["base"]
    assert set(base) >= {"oci", "digest"} and base["digest"].startswith("sha256:") and "git" not in base


def test_checkpoint_writes_this_runs_changes_only(tmp_path, monkeypatch):
    base = kbtest.fixture_db(tmp_path)
    db = store.connect(base)
    content = store.content_hash(db)
    db.close()
    changes = tmp_path / "changes"
    changes.mkdir()
    (changes / "2026-12-01-watch-1.jsonl").write_text(store.dumps(
        {"op": "put", "doc": "rules.json", "coll": "rules", "key": "x.rule", "row": {"statement": "x"}}) + "\n")
    lock = tmp_path / "kb.lock"
    lock.write_text(json.dumps({"base": {"file": str(base)}, "content": content}))
    work = tmp_path / "work.sqlite"
    publish.materialize(work, lock, changes)
    with api.use(work):
        assert api.document("rules.json")["rules"]["x.rule"] == {"statement": "x"}
        api.delete_document("riding.md")
    monkeypatch.setenv(publish.RUN_CHANGES, "2026-12-02-review-2")
    out = publish.checkpoint(work, lock, changes)
    assert Path(out["path"]).name == "2026-12-02-review-2.jsonl"
    assert store.read_changes(Path(out["path"])) == [{"op": "drop", "doc": "riding.md"}]
    assert publish.materialize(work, lock, changes)["kept"]
