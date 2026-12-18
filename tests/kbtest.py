"""Tests' KB files (wow_forever_coach/kb): a small one from given documents, or the committed fixture rows.

    with kbtest.use(tmp_path, {"sources.json": {...}, "research/levelling.json": {...}}):
        ...   # every reader and writer of this process reads that file (wow_forever_coach.kb.api.use)

    kbtest.fixture_db(tmp_path)   # tests/fixtures/kbdb: a few rows of each document, for the api's own tests
"""

from __future__ import annotations

import contextlib
import json
import shutil
from pathlib import Path

from wow_forever_coach.kb import api, store

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "kbdb"


def build(path: Path, docs: dict[str, object], base: Path | None = None) -> Path:
    """A KB file at `path`: `base`'s documents (a KB file) if given, then `docs` written over them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    if base is not None:
        shutil.copy(base, path)
    db = store.connect(path)
    for name, doc in docs.items():
        if doc is None:
            store.drop(db, name)
        else:
            store.put(db, name, json.loads(json.dumps(doc)) if not isinstance(doc, str) else doc)
    db.commit()
    db.close()
    return path


@contextlib.contextmanager
def use(tmp_path: Path, docs: dict[str, object], base: Path | None = None, name: str = "kb.sqlite"):
    """A KB file from `docs` (over a copy of `base`), in use for the block."""
    p = build(tmp_path / name, docs, base)
    with api.use(p):
        yield p


def real() -> Path:
    """The repository's KB file (built from data/kb.lock when missing or stale)."""
    p = api.default_path()
    api._materialized(p)
    return p


@contextlib.contextmanager
def over_real(tmp_path: Path, docs: dict[str, object]):
    """The repository's KB with `docs` written over it (None drops one), in use for the block."""
    with use(tmp_path, docs, base=real()) as p:
        yield p


def fixture_db(tmp_path: Path) -> Path:
    """tests/fixtures/kbdb's documents as a KB file."""
    p = tmp_path / "fixture-kb.sqlite"
    p.unlink(missing_ok=True)
    db = store.connect(p)
    store.from_tree(db, FIXTURE)
    db.commit()
    db.close()
    return p
