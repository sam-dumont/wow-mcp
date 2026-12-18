"""kb_search's hybrid ranking (wow_forever_coach/analysis/embed.py, kb.KB.attach_vectors): bm25 fused with
bge-small-en-v1.5's ranking must find at least what bm25 alone finds at k=8, on the gold set of 2026-12-07 (the
exam set in tools/answer_review/kb_recall.yaml and the demo-validation questions in tests/data/kb_hybrid_gold.json).

The model's pinned files (134 MB) are fetched once into .cache/kb-model (CI caches the folder); the documents'
vectors are the KB's stored ones (wow_forever_coach.kb.api.vectors, written by tools/kb/embed.py); the encoder is checked
against sentence-transformers' own vectors (tests/data/kb_embed_reference.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

np = pytest.importorskip("numpy")
pytest.importorskip("onnxruntime")  # no wheel past CPython 3.14 (pyproject.toml, `embeddings`)

from wow_forever_coach.analysis import embed, kb  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
K = 8


def gold() -> list[dict]:
    exam = yaml.safe_load((ROOT / "tools" / "answer_review" / "kb_recall.yaml").read_text(encoding="utf-8"))
    demo = json.loads((ROOT / "tests" / "data" / "kb_hybrid_gold.json").read_text(encoding="utf-8"))
    return [f for f in exam["facts"] if f["class"] != "absent"] + demo["facts"]


@pytest.fixture(scope="module")
def index():
    model = Path(os.environ.get("KB_TEST_MODEL_DIR") or ROOT / ".cache" / "kb-model")
    embed.fetch(model)
    k = kb.build({"KB_GAME_TABLES": "off", "KB_EMBED_MODEL_DIR": str(model)})
    assert k.vec is not None and k.meta["embedded"] > 1000
    return k


def hits(index, facts) -> set[str]:
    return {f["id"] for f in facts
            if {r["id"] for r in index.search_page(f["q"], limit=K)["results"]} & set(f["rows"])}


def test_hybrid_finds_at_least_what_bm25_finds(index, capsys):
    facts = gold()
    assert len(facts) == 88
    hybrid = hits(index, facts)
    vec, index.vec = index.vec, None
    try:
        bm25 = hits(index, facts)
    finally:
        index.vec = vec
    with capsys.disabled():
        print(f"\nrecall@{K} on {len(facts)} gold facts: bm25 {len(bm25)}, hybrid {len(hybrid)}; "
              f"hybrid lost {sorted(bm25 - hybrid)}, found {sorted(hybrid - bm25)}")
    assert len(hybrid) >= len(bm25)


REF = json.loads((ROOT / "tests" / "data" / "kb_embed_reference.json").read_text(encoding="utf-8"))


def test_the_encoder_matches_sentence_transformers(index):
    """ONNX Runtime and the tokenizer against sentence-transformers' run of the same revision
    (tools/kb/embed_reference.py): 180 KB documents and 20 tokenizer edge cases (accents, names with apostrophes
    and colons, money, CJK, control characters, empty, past 512 tokens)."""
    import base64

    enc = index.vec[2]
    assert REF["revision"] == embed.REVISION
    edge = REF["texts"][-len(REF["edge_token_ids"]):]
    assert [enc.ids(t) for t in edge] == REF["edge_token_ids"]
    want = np.frombuffer(base64.b64decode(REF["vectors_f16"]), dtype="<f2").reshape(-1, embed.DIMS)
    got = enc.embed(REF["texts"])
    cos = (got * want.astype(np.float32)).sum(1) / np.linalg.norm(want.astype(np.float32), axis=1)
    assert cos.min() >= 0.999, [REF["texts"][i][:60] for i in np.flatnonzero(cos < 0.999)]


def test_the_stored_vectors_are_the_encoders(index):
    ids, mat, enc = index.vec
    rows = index.get([ids[0], ids[len(ids) // 2], ids[-1]])
    got = enc.embed([embed.text_of({"title": r["title"], "body": r["body"]}) for r in rows])
    assert (got * mat[[0, len(ids) // 2, len(ids) - 1]]).sum(1).min() > 0.999


def test_hybrid_pages_neither_repeat_nor_skip(index):
    q = "how much does riding cost"
    seen = []
    for off in range(0, 75, 25):
        seen += [r["id"] for r in index.search_page(q, limit=25, offset=off)["results"]]
    assert len(seen) == len(set(seen)) == 75
    first = index.search_page(q, limit=8)
    assert first["total"] >= 75 and first["results"][0]["kind"] in kb.STATEMENT_KINDS


def test_without_the_model_search_is_bm25_alone():
    k = kb.build({"KB_GAME_TABLES": "off", "KB_EMBED_MODEL_DIR": "/nonexistent"})
    assert k.vec is None and k.search_page("riding", limit=3)["results"]
