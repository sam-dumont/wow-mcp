"""The knowledge base's storage: one SQLite file (owner, 2026-12-12: the KB leaves git's JSON files).

Only wow_forever_coach.kb.api opens it; everyone else goes through the api (tests/test_kb_door.py checks).

What the file holds:

- `doc`: one row per KB document (what were the files under data/kb: `research/levelling.json`, `balance.json`,
  `riding.md`...), its `head`: the document's own fields in their order, each row collection replaced by a
  marker ({"$rows": "id"|"pos"|"key"}); a Markdown document's head is {"$text": ...}.
- `row`: the rows of those collections, one per fact, note, group, balance change, rule, coverage post...: the
  document, the collection, the row's key (its `id`, its key in a mapping, or its place in a list without ids),
  its place, the columns the api filters on (subject, attribute, valid_from, valid_until) and its JSON body.
- `vec`: kb_search's document vectors (bge-small-en-v1.5, little-endian float16, 384 values), keyed by the SHA-1
  of the text embedded (wow_forever_coach.analysis.embed.key_of). A plain table read into NumPy once per process, not
  sqlite-vec: at this size (11,000 vectors; 110,000 in the 10x check) a brute-force dot product is a few ms,
  which is what sqlite-vec's vec0 does too, and it would add a native extension that the image's Python must be
  allowed to load (`enable_load_extension`), for nothing measured.
- `meta`: what the file was built from.

A change between two files is a changeset (`diff`, `apply`): JSON lines, one per row put or deleted, a head
changed, a collection's order, a vector added or dropped. That is what a KB pull request carries
(data/kb-changes/*.jsonl), readable in review; a delete deletes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path

# Each entry moves the file one version up (PRAGMA user_version); never edit one that shipped, add the next.
MIGRATIONS = [
    """
    CREATE TABLE doc (name TEXT PRIMARY KEY, head TEXT NOT NULL);
    CREATE TABLE row (doc TEXT NOT NULL, coll TEXT NOT NULL, key TEXT NOT NULL, pos INTEGER NOT NULL,
                      subject TEXT, attribute TEXT, valid_from TEXT, valid_until TEXT, body TEXT NOT NULL,
                      PRIMARY KEY (doc, coll, key)) WITHOUT ROWID;
    CREATE INDEX row_subject ON row (subject) WHERE subject IS NOT NULL;
    CREATE INDEX row_order ON row (doc, coll, pos);
    CREATE TABLE vec (key TEXT PRIMARY KEY, v BLOB NOT NULL) WITHOUT ROWID;
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
]
VERSION = len(MIGRATIONS)
MARK = "$rows"
TEXT = "$text"
TEXT_SUFFIXES = (".md",)


def dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    """The file, migrated to VERSION unless read-only (a read-only file older than the code is refused)."""
    if readonly:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        db = sqlite3.connect(str(path), check_same_thread=False)
    have = db.execute("PRAGMA user_version").fetchone()[0]
    if have > VERSION:
        raise RuntimeError(f"{path}: KB schema {have} is newer than this code's {VERSION}")
    if have < VERSION:
        if readonly:
            raise RuntimeError(f"{path}: KB schema {have}, this code reads {VERSION}: rebuild it "
                               "(python -m wow_forever_coach.kb materialize)")
        for i in range(have, VERSION):
            db.executescript(MIGRATIONS[i])
            db.execute(f"PRAGMA user_version = {i + 1}")
        db.commit()
    return db


# --- documents <-> rows -------------------------------------------------------------------------------------------

def _shape(v) -> str | None:
    """Which kind of row collection a top-level field is, None when it stays in the head."""
    if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
        ids = [x.get("id") for x in v]
        if all(isinstance(i, str) and i for i in ids) and len(set(ids)) == len(ids):
            return "id"
        return "pos"
    if isinstance(v, dict) and v and all(isinstance(x, dict) for x in v.values()):
        return "key"
    return None


def _cols(body: dict) -> tuple:
    def s(k):
        x = body.get(k)
        return x if isinstance(x, str) and x else None
    return s("subject"), s("attribute"), s("valid_from"), s("valid_until")


def encode(name: str, doc) -> tuple[dict, list[tuple]]:
    """(head, [(coll, key, pos, subject, attribute, valid_from, valid_until, body)]) of one document."""
    if isinstance(doc, str):
        return {TEXT: doc}, []
    if not isinstance(doc, dict):
        raise TypeError(f"{name}: a KB document is a JSON object or Markdown text, not {type(doc).__name__}")
    head, rows = {}, []
    for k, v in doc.items():
        shape = _shape(v)
        if shape is None:
            head[k] = v
            continue
        head[k] = {MARK: shape}
        items = (v.items() if shape == "key" else
                 ((x["id"], x) for x in v) if shape == "id" else ((f"{i:06d}", x) for i, x in enumerate(v)))
        for pos, (key, body) in enumerate(items):
            rows.append((k, str(key), pos, *_cols(body), dumps(body)))
    return head, rows


def decode(head: dict, rows: Iterable[tuple[str, str, str]]):
    """A document from its head and its rows (coll, key, body) in their order."""
    if TEXT in head and len(head) == 1:
        return head[TEXT]
    colls: dict[str, list[tuple[str, str]]] = {}
    for coll, key, body in rows:
        colls.setdefault(coll, []).append((key, body))
    out = {}
    for k, v in head.items():
        if isinstance(v, dict) and len(v) == 1 and MARK in v:
            got = colls.get(k, [])
            out[k] = ({key: json.loads(b) for key, b in got} if v[MARK] == "key"
                      else [json.loads(b) for _, b in got])
        else:
            out[k] = v
    return out


def put(db: sqlite3.Connection, name: str, doc) -> int:
    """Write one document, only what changed: rows it no longer has are deleted, rows that only moved get their
    new place. Returns the rows written (new or changed) plus those deleted."""
    head, rows = encode(name, doc)
    db.execute("INSERT INTO doc VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET head = excluded.head "
               "WHERE head != excluded.head", (name, dumps(head)))
    have = {(c, k): (p, b) for c, k, p, b in db.execute("SELECT coll, key, pos, body FROM row WHERE doc = ?",
                                                        (name,))}
    want = {(r[0], r[1]): r for r in rows}
    gone = [(name, c, k) for (c, k) in have if (c, k) not in want]
    db.executemany("DELETE FROM row WHERE doc = ? AND coll = ? AND key = ?", gone)
    new = [(name, *r) for key, r in want.items() if key not in have or have[key][1] != r[7]]
    db.executemany("INSERT OR REPLACE INTO row VALUES (?,?,?,?,?,?,?,?,?)", new)
    moved = [(r[2], name, r[0], r[1]) for key, r in want.items() if key in have and have[key] == (have[key][0], r[7])
             and have[key][0] != r[2]]
    db.executemany("UPDATE row SET pos = ? WHERE doc = ? AND coll = ? AND key = ?", moved)
    return len(new) + len(gone)


def get(db: sqlite3.Connection, name: str):
    r = db.execute("SELECT head FROM doc WHERE name = ?", (name,)).fetchone()
    if r is None:
        return None
    rows = db.execute("SELECT coll, key, body FROM row WHERE doc = ? ORDER BY coll, pos", (name,))
    return decode(json.loads(r[0]), rows)


def drop(db: sqlite3.Connection, name: str) -> None:
    db.execute("DELETE FROM row WHERE doc = ?", (name,))
    db.execute("DELETE FROM doc WHERE name = ?", (name,))


def names(db: sqlite3.Connection, prefix: str = "") -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM doc WHERE name >= ? AND name < ? ORDER BY name",
                                     (prefix, prefix + "\U0010ffff"))]


# --- vectors ------------------------------------------------------------------------------------------------------

def put_vectors(db: sqlite3.Connection, vecs: dict[str, bytes], keep_only: bool = False) -> None:
    """{text key: float16 bytes}; keep_only drops every stored vector not in vecs."""
    if keep_only:
        db.execute("CREATE TEMP TABLE IF NOT EXISTS keep (key TEXT PRIMARY KEY)")
        db.execute("DELETE FROM keep")
        db.executemany("INSERT INTO keep VALUES (?)", ((k,) for k in vecs))
        db.execute("DELETE FROM vec WHERE key NOT IN (SELECT key FROM keep)")
    db.executemany("INSERT OR REPLACE INTO vec VALUES (?, ?)", vecs.items())


# --- whole files: the tree, the hash, changesets -------------------------------------------------------------------

def from_tree(db: sqlite3.Connection, root: Path) -> int:
    """Every document under a data/kb tree (JSON and Markdown; .gitkeep and the like skipped)."""
    n = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file() or not (p.suffix == ".json" or p.suffix in TEXT_SUFFIXES):
            continue
        text = p.read_text(encoding="utf-8")
        put(db, p.relative_to(root).as_posix(), text if p.suffix in TEXT_SUFFIXES else json.loads(text))
        n += 1
    return n


def to_tree(db: sqlite3.Connection, root: Path) -> int:
    """The documents as files again (the weekly readable export): JSON one row per line where it has rows."""
    n = 0
    for name in names(db):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        doc = get(db, name)
        p.write_text(doc if isinstance(doc, str) else pretty(doc), encoding="utf-8")
        n += 1
    return n


def pretty(doc: dict) -> str:
    """A document as readable JSON: its fields indented, each row of a collection on one line."""
    parts = []
    for k, v in doc.items():
        shape = _shape(v)
        if shape is None:
            parts.append(f"  {dumps(k)}: {json.dumps(v, ensure_ascii=False, indent=2)}".replace("\n", "\n  "))
        elif shape == "key":
            inner = ",\n".join(f"    {dumps(kk)}: {dumps(x)}" for kk, x in v.items())
            parts.append(f"  {dumps(k)}: {{\n{inner}\n  }}")
        else:
            inner = ",\n".join(f"    {dumps(x)}" for x in v)
            parts.append(f"  {dumps(k)}: [\n{inner}\n  ]")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def content_hash(db: sqlite3.Connection) -> str:
    """SHA-256 of what the file holds, whatever its pages look like: the same KB gives the same hash."""
    h = hashlib.sha256()
    for name, head in db.execute("SELECT name, head FROM doc ORDER BY name"):
        h.update(b"D\0" + name.encode() + b"\0" + head.encode() + b"\n")
    for doc, coll, key, pos, body in db.execute("SELECT doc, coll, key, pos, body FROM row "
                                                "ORDER BY doc, coll, key"):
        h.update(f"R\0{doc}\0{coll}\0{key}\0{pos}\0".encode() + body.encode() + b"\n")
    for key, v in db.execute("SELECT key, v FROM vec ORDER BY key"):
        h.update(b"V\0" + key.encode() + b"\0" + v + b"\n")
    return h.hexdigest()


def _order(db, doc: str, coll: str) -> list[str]:
    return [r[0] for r in db.execute("SELECT key FROM row WHERE doc = ? AND coll = ? ORDER BY pos", (doc, coll))]


def diff(a: sqlite3.Connection, b: sqlite3.Connection) -> Iterator[dict]:
    """The changeset that turns a into b, smallest first: dropped documents, heads, rows deleted and put, a
    collection's order when appending the new rows doesn't give b's, vectors."""
    an, bn = dict(a.execute("SELECT name, head FROM doc")), dict(b.execute("SELECT name, head FROM doc"))
    for name in sorted(set(an) - set(bn)):
        yield {"op": "drop", "doc": name}
    for name in sorted(bn):
        if an.get(name) != bn[name]:
            yield {"op": "head", "doc": name, "head": json.loads(bn[name])}
        old = {(c, k): body for c, k, body in a.execute("SELECT coll, key, body FROM row WHERE doc = ?", (name,))}
        new = {(c, k): body for c, k, body in b.execute("SELECT coll, key, body FROM row WHERE doc = ?", (name,))}
        for c, k in sorted(set(old) - set(new)):
            yield {"op": "del", "doc": name, "coll": c, "key": k}
        for c, k in sorted(set(new)):
            if old.get((c, k)) != new[(c, k)]:
                yield {"op": "put", "doc": name, "coll": c, "key": k, "row": json.loads(new[(c, k)])}
        for c in sorted({c for c, _ in new}):
            want = _order(b, name, c)
            kept = [k for k in _order(a, name, c) if (c, k) in new]
            if kept + [k for k in want if (c, k) not in old] != want:
                yield {"op": "order", "doc": name, "coll": c, "keys": want}
    av = {k for (k,) in a.execute("SELECT key FROM vec")}
    for k, v in b.execute("SELECT key, v FROM vec ORDER BY key"):
        if k not in av:
            yield {"op": "vec", "key": k, "v": base64.b64encode(v).decode()}
    bv = {k for (k,) in b.execute("SELECT key FROM vec")}
    for k in sorted(av - bv):
        yield {"op": "unvec", "key": k}


def apply(db: sqlite3.Connection, changes: Iterable[dict]) -> int:
    """A changeset onto a file (diff's output, in its order). A put of a row the file lacks appends it."""
    n, touched = 0, set()
    for c in changes:
        op = c["op"]
        if op == "drop":
            drop(db, c["doc"])
        elif op == "head":
            db.execute("INSERT INTO doc VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET head = excluded.head",
                       (c["doc"], dumps(c["head"])))
        elif op == "del":
            db.execute("DELETE FROM row WHERE doc = ? AND coll = ? AND key = ?", (c["doc"], c["coll"], c["key"]))
            touched.add((c["doc"], c["coll"]))
        elif op == "put":
            body = c["row"]
            at = db.execute("SELECT pos FROM row WHERE doc = ? AND coll = ? AND key = ?",
                            (c["doc"], c["coll"], c["key"])).fetchone()
            if at is None:
                at = db.execute("SELECT COALESCE(MAX(pos) + 1, 0) FROM row WHERE doc = ? AND coll = ?",
                                (c["doc"], c["coll"])).fetchone()
            db.execute("INSERT OR REPLACE INTO row VALUES (?,?,?,?,?,?,?,?,?)",
                       (c["doc"], c["coll"], c["key"], at[0], *_cols(body), dumps(body)))
        elif op == "order":
            keys = c["keys"]
            db.executemany("UPDATE row SET pos = ? WHERE doc = ? AND coll = ? AND key = ?",
                           ((i, c["doc"], c["coll"], k) for i, k in enumerate(keys)))
            touched.add((c["doc"], c["coll"]))
        elif op == "vec":
            db.execute("INSERT OR REPLACE INTO vec VALUES (?, ?)", (c["key"], base64.b64decode(c["v"])))
        elif op == "unvec":
            db.execute("DELETE FROM vec WHERE key = ?", (c["key"],))
        else:
            raise ValueError(f"unknown changeset op {op!r}")
        n += 1
    for doc, coll in touched:  # places 0..n-1 again: a delete leaves a gap
        keys = [k for (k,) in db.execute("SELECT key FROM row WHERE doc = ? AND coll = ? ORDER BY pos, key",
                                         (doc, coll))]
        db.executemany("UPDATE row SET pos = ? WHERE doc = ? AND coll = ? AND key = ?",
                       ((i, doc, coll, k) for i, k in enumerate(keys)))
    return n


def read_changes(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_changes(p: Path, changes: Iterable[dict]) -> int:
    lines = [dumps(c) for c in changes]
    p.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
    return len(lines)
