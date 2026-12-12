"""The knowledge base's one door (owner, 2026-12-12: "we really need some kind of RAG / internal DB / internal
API"). Every reader (the MCP tools, the analysis briefs and lanes, the pages, the guides) and every writer (the
refresh job's tools under tools/kb) goes through these functions; nothing else opens the KB's file
(tests/test_kb_door.py checks the imports and paths).

In-process, no service: the server and the bot each open the SQLite file themselves. Every function takes and
returns plain JSON values, so an HTTP layer could wrap them one to one later.

Where the file is: KB_DB when set, else wowstats/kb/kb.sqlite (the wheel's copy in the image, the
repository's in a checkout: `python -m wowstats.kb materialize` builds it from the pin in data/kb.lock and the
pending changes in data/kb-changes/). `use(path)` points this process elsewhere (tests, the bot's working copy).

Read side:
- document(name) / names(prefix): a whole document as the files held it (`research/levelling.json`,
  `balance.json`, `riding.md`...), for the code that reads a document by name;
- search(query, ...) / get(ids): kb_search's hybrid ranking (SQLite FTS5 BM25 fused with the stored vectors,
  wowstats.analysis.kb) and kb_get;
- by_subject(subjects, as_of, budget_chars): the open fact, note and balance rows on those subjects, newest
  first, under a budget;
- history(subject): the closed rows of a subject;
- rules_in_force(cls, spec, level, ...): the balance rows in force for a character (wowstats.balance.block);
- related(text, candidates, budget_chars): retrieval for a model prompt: the candidates closest to a text
  (BM25 on its rarest words, fused with vectors when the model is loaded), under a budget. A prompt never
  carries the whole KB.

Write side (the bot and the build tools; a read-only file refuses them): put_document, delete_document,
upsert_row, close_row, delete_row, put_vectors, changeset(base).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

from . import store

_HERE = Path(__file__).resolve().parent
FILE = "kb.sqlite"

_LOCK = threading.RLock()
_OVERRIDE: list[Path] = []
_CONN: dict[tuple[str, bool], sqlite3.Connection] = {}


# --- the file -----------------------------------------------------------------------------------------------------

def path() -> Path | None:
    """The KB file this process reads: use()'s, KB_DB's, or wowstats/kb/kb.sqlite; None when there is none."""
    if _OVERRIDE:
        return _OVERRIDE[-1]
    env = (os.environ.get("KB_DB") or "").strip()
    if env:
        return Path(env)
    p = default_path()
    _materialized(p)
    return p if p.is_file() else None


_BUILT: list[bool] = []


def _materialized(p: Path) -> None:
    """In a checkout (data/kb.lock next to the package), the file is built or brought up to date from the pin
    and the pending changes once per process: a pull that moved them is never read stale. An installed
    package has no lock: its file is the one the wheel carries."""
    if _BUILT:
        return
    with _LOCK:
        if _BUILT:
            return
        from . import publish  # noqa: PLC0415

        if publish.LOCK.is_file() and (os.environ.get("KB_MATERIALIZE") or "on").lower() not in ("off", "0", "no"):
            publish.materialize(p)
        _BUILT.append(True)


def default_path() -> Path:
    """wowstats/kb/kb.sqlite: where materialize writes in a checkout, where the wheel takes it from (an
    artifact in pyproject.toml) and where the installed package finds it."""
    return _HERE / FILE


@contextlib.contextmanager
def use(p: Path | str) -> Iterator[Path]:
    """Point this process at another KB file for the block (tests, the bot's working copy)."""
    p = Path(p)
    with _LOCK:
        _OVERRIDE.append(p)
        _reset()
    try:
        yield p
    finally:
        with _LOCK:
            _OVERRIDE.remove(p)
            _reset()


def _reset() -> None:
    for c in _CONN.values():
        with contextlib.suppress(Exception):
            c.close()
    _CONN.clear()
    _changed()


def _changed() -> None:
    """Drops what the readers built from the KB (the search index, the guides' caches): the next read rebuilds."""
    from wowstats.analysis import kb as kbindex  # noqa: PLC0415 - kb imports this module

    kbindex.reset_shared()


def _conn(write: bool = False) -> sqlite3.Connection | None:
    p = path()
    if p is None:
        return None
    key = (str(p), write)
    with _LOCK:
        c = _CONN.get(key)
        if c is None:
            if not write and not p.is_file():
                return None
            c = _CONN[key] = store.connect(p, readonly=not write)
        return c


def writable() -> sqlite3.Connection:
    """The KB file opened for writing (created when missing): the bot's and the build tools' side."""
    if path() is None:
        os.environ.setdefault("KB_DB", str(default_path()))
    c = _conn(write=True)
    assert c is not None
    return c


# --- documents ----------------------------------------------------------------------------------------------------

def document(name: str):
    """A document by name (a JSON object, or a Markdown document's text); None when the KB has no such
    document or there is no KB file."""
    c = _conn()
    if c is None:
        return None
    with _LOCK:
        return store.get(c, name)


def names(prefix: str = "") -> list[str]:
    c = _conn()
    if c is None:
        return []
    with _LOCK:
        return store.names(c, prefix)


def exists(name: str) -> bool:
    c = _conn()
    if c is None:
        return False
    with _LOCK:
        return c.execute("SELECT 1 FROM doc WHERE name = ?", (name,)).fetchone() is not None


def version() -> str | None:
    """The KB's content hash (store.content_hash) as materialize recorded it: what a page or brief was built on."""
    c = _conn()
    if c is None:
        return None
    with _LOCK:
        r = c.execute("SELECT value FROM meta WHERE key = 'content'").fetchone()
    return r[0] if r else None


def put_document(name: str, doc) -> int:
    """Write a document; only its changed rows are written and the rows it no longer has are deleted."""
    c = writable()
    with _LOCK:
        n = store.put(c, name, doc)
        c.execute("DELETE FROM meta WHERE key = 'content'")
        c.commit()
    _changed()
    return n


def delete_document(name: str) -> None:
    c = writable()
    with _LOCK:
        store.drop(c, name)
        c.execute("DELETE FROM meta WHERE key = 'content'")
        c.commit()
    _changed()


# --- rows ---------------------------------------------------------------------------------------------------------

ROW_COLLS = ("facts", "notes", "records")  # the dated rows: research lanes' facts and notes, balance.json's records
HISTORY = ("research-history.json", "balance-history.json")


def _rows(sql: str, args: list) -> list[dict]:
    c = _conn()
    if c is None:
        return []
    with _LOCK:
        got = c.execute(sql, args).fetchall()
    return [{"doc": d, "coll": coll, "key": k, **json.loads(b)} for d, coll, k, b in got]


def by_subject(subjects: list[str], as_of: str | None = None, budget_chars: int | None = None,
               colls: tuple[str, ...] = ROW_COLLS) -> dict:
    """The open rows on these subjects (a subject `class:PRIEST` also takes `class:PRIEST/<spec>`), newest
    valid_from first, then their order in their document; `as_of` (YYYY-MM-DD) leaves out the rows that only
    start later and those already closed. Under `budget_chars` of JSON the newest rows stay; `left` counts what
    didn't fit."""
    if not subjects:
        return {"rows": [], "left": 0}
    want, like = [], []
    for s in subjects:
        want.append(s)
        like.append(s + "/%")
    where = ("(subject IN (" + ",".join("?" * len(want)) + ") OR " + " OR ".join(["subject LIKE ?"] * len(like))
             + ") AND coll IN (" + ",".join("?" * len(colls)) + ") AND doc NOT IN ("
             + ",".join("?" * len(HISTORY)) + ")")
    args: list = [*want, *like, *colls, *HISTORY]
    if as_of:
        where += " AND (valid_from IS NULL OR valid_from <= ?) AND (valid_until IS NULL OR valid_until > ?)"
        args += [as_of, as_of]
    rows = _rows("SELECT doc, coll, key, body FROM row WHERE " + where
                 + " ORDER BY COALESCE(valid_from, '') DESC, doc, coll, pos", args)
    return _budget(rows, budget_chars)


def _budget(rows: list[dict], budget_chars: int | None) -> dict:
    if budget_chars is None:
        return {"rows": rows, "left": 0}
    out, used = [], 2
    for r in rows:
        n = len(store.dumps(r)) + 1
        if used + n > budget_chars:
            break
        out.append(r)
        used += n
    return {"rows": out, "left": len(rows) - len(out)}


def history(subject: str) -> list[dict]:
    """The closed rows of a subject (research-history.json, balance-history.json), newest closing first."""
    rows = _rows("SELECT doc, coll, key, body FROM row WHERE doc IN (" + ",".join("?" * len(HISTORY))
                 + ") AND (subject = ? OR subject LIKE ?)", [*HISTORY, subject, subject + "/%"])
    return sorted(rows, key=lambda r: str(r.get("valid_until") or ""), reverse=True)


def upsert_row(doc: str, coll: str, key: str, row: dict) -> None:
    """One row put (appended when new); its document must exist with that collection."""
    c = writable()
    with _LOCK:
        store.apply(c, [{"op": "put", "doc": doc, "coll": coll, "key": key, "row": row}])
        c.commit()
    _changed()


def delete_row(doc: str, coll: str, key: str) -> None:
    c = writable()
    with _LOCK:
        store.apply(c, [{"op": "del", "doc": doc, "coll": coll, "key": key}])
        c.commit()
    _changed()


def close_row(doc: str, coll: str, key: str, valid_until: str, history_doc: str, by: str | None = None) -> bool:
    """A dated row closed: it gets valid_until (and `superseded_by`) and moves to its history document. False when
    there is no such row."""
    c = writable()
    with _LOCK:
        r = c.execute("SELECT body FROM row WHERE doc = ? AND coll = ? AND key = ?", (doc, coll, key)).fetchone()
        if r is None:
            return False
        body = {**json.loads(r[0]), "valid_until": valid_until, **({"superseded_by": by} if by else {})}
        store.apply(c, [{"op": "del", "doc": doc, "coll": coll, "key": key},
                        {"op": "put", "doc": history_doc, "coll": coll, "key": key, "row": body}])
        c.commit()
    _changed()
    return True


# --- vectors ------------------------------------------------------------------------------------------------------

def vectors():
    """(text keys, float32 matrix) of every stored vector; None when there is none."""
    import numpy as np

    c = _conn()
    if c is None:
        return None
    with _LOCK:
        got = c.execute("SELECT key, v FROM vec ORDER BY key").fetchall()
    if not got:
        return None
    mat = np.frombuffer(b"".join(v for _, v in got), dtype="<f2").reshape(len(got), -1).astype(np.float32)
    return [k for k, _ in got], mat


def vector_keys() -> set[str]:
    c = _conn()
    if c is None:
        return set()
    with _LOCK:
        return {k for (k,) in c.execute("SELECT key FROM vec")}


def put_vectors(vecs: dict, keep_only: bool = False) -> None:
    """{text key: vector (floats)} stored as float16; keep_only drops the vectors of texts no longer in vecs."""
    import struct

    c = writable()
    with _LOCK:
        store.put_vectors(c, {k: struct.pack(f"<{len(v)}e", *(float(x) for x in v)) for k, v in vecs.items()},
                          keep_only)
        c.execute("DELETE FROM meta WHERE key = 'content'")
        c.commit()
    _changed()


# --- changesets ---------------------------------------------------------------------------------------------------

def changeset(base: Path | str) -> list[dict]:
    """What this process's KB file changed against another (the run's starting copy): the PR's changes."""
    c = _conn()
    other = store.connect(base, readonly=True)
    try:
        with _LOCK:
            return list(store.diff(other, c)) if c is not None else []
    finally:
        other.close()


# --- retrieval ----------------------------------------------------------------------------------------------------

def search(query: str, kind: str | None = None, k: int = 8, scope: str | None = None, offset: int = 0,
           full: bool = False) -> dict:
    """kb_search: {results, total, matched_terms} (wowstats.analysis.kb.KB.search_page)."""
    from wowstats.analysis import kb as kbindex  # noqa: PLC0415

    return kbindex.shared().search_page(query, kind, k, scope, offset, full)


def get(ids: list[str]) -> list[dict]:
    """kb_get: the documents (or research groups) by id, cut like kb_get's."""
    from wowstats.analysis import kb as kbindex  # noqa: PLC0415

    return kbindex.shared().get([str(i) for i in ids])


def rules_in_force(cls: str | None = None, spec: str | None = None, level: int | None = None, **kw) -> dict:
    """The balance rows in force for a character and those coming (wowstats.balance.block)."""
    from wowstats import balance  # noqa: PLC0415

    return balance.block(cls, spec, level, **kw)


_WORD = re.compile(r"[a-z0-9][a-z0-9']+")
STOP = frozenset((
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "will", "have", "has", "had", "not",
    "but", "you", "your", "its", "their", "they", "them", "can", "all", "any", "per", "now", "one", "two", "more",
    "less", "than", "when", "then", "also", "into", "out", "over", "each",
))


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in STOP]


_EMBEDDED: dict[str, object] = {}


def related(text: str, candidates: list[dict], budget_chars: int, field: str = "text", terms: int = 32,
            encoder=None) -> list[dict]:
    """The candidates (dicts with `id` and `field`) a model call about `text` needs, best first, under
    `budget_chars` of their text: BM25 (SQLite FTS5) on the text's `terms` rarest words among the candidates,
    fused by reciprocal rank (k=60) with the closest by vector when an encoder is given. The budget is the
    prompt's size, whatever the KB's: a KB ten times bigger gives a prompt of the same size."""
    if not candidates or budget_chars <= 0:
        return []
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE c USING fts5(body, tokenize='unicode61 remove_diacritics 2')")
    db.executemany("INSERT INTO c(rowid, body) VALUES (?, ?)",
                   ((i, str(x.get(field) or "")) for i, x in enumerate(candidates)))
    df: dict[str, int] = {}
    db.execute("CREATE VIRTUAL TABLE v USING fts5vocab(c, 'row')")
    mine = set(_words(text))
    for term, n in db.execute("SELECT term, doc FROM v"):
        if term in mine:
            df[term] = n
    rare = sorted(df, key=lambda w: (df[w], w))[:terms]
    ranked: list[list[int]] = []
    if rare:
        q = " OR ".join('"' + w.replace('"', "") + '"' for w in rare)
        ranked.append([r[0] for r in db.execute("SELECT rowid FROM c WHERE c MATCH ? ORDER BY bm25(c), rowid "
                                                "LIMIT 200", (q,))])
    db.close()
    if encoder is not None:
        with contextlib.suppress(Exception):  # the vector half is a bonus: any failure there is BM25 alone
            import numpy as np

            texts = [str(x.get(field) or "")[:2000] for x in candidates]
            new = [t for t in dict.fromkeys(texts) if t not in _EMBEDDED]
            if new:  # each text embedded once per process: a run asks about many pieces with the same candidates
                for t, v in zip(new, encoder.embed(new), strict=True):
                    _EMBEDDED[t] = v
            qv = encoder.embed([text[:2000]])[0]
            mat = np.stack([_EMBEDDED[t] for t in texts])
            ranked.append([int(i) for i in (-(mat @ qv)).argsort(kind="stable")[:200]])
    score: dict[int, float] = {}
    for lst in ranked:
        for rank, i in enumerate(lst):
            score[i] = score.get(i, 0.0) + 1.0 / (60 + rank)
    out, used = [], 0
    for i in sorted(score, key=lambda i: (-score[i], i)):
        n = len(str(candidates[i].get(field) or "")) + len(str(candidates[i].get("id") or "")) + 4
        if used + n > budget_chars:
            break
        out.append(candidates[i])
        used += n
    return out


def tokens(chars: int, per_token: float = 4.0) -> int:
    return math.ceil(chars / per_token)
