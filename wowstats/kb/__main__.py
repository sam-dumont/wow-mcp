"""python -m wowstats.kb: the KB file's commands (wowstats/kb/publish.py, docs/kb.md "Where the KB lives").

    materialize [--out P] [--force]           wowstats/kb/kb.sqlite from data/kb.lock and data/kb-changes/
    materialize --at REF --out P              the KB as it was at a git ref (the refresh gates' base)
    checkpoint [--db P]                      this run's changes as data/kb-changes/<KB_CHANGES_NAME>.jsonl
    build TREE --out P [--vectors BIN]       a file from a tree of documents (a fixture, the 10x check)
    export --out DIR [--db P]                the documents as readable files (the weekly snapshot)
    diff BASE --out CHANGES.jsonl [--db P]   what the file changed against BASE, as a changeset
    apply CHANGES.jsonl [--db P]             a changeset onto the file
    hash [--db P]                            the content hash
    publish --tag T [--tag T2]               CI only: push the file to GHCR (GHCR_TOKEN)
    compact --tag T --digest D               the weekly fold: pin the published file, drop the changes
    resolve --tag T                          a published tag's manifest digest (empty when not published)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import api, publish, store


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m wowstats.kb", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("materialize")
    m.add_argument("--out", type=Path, default=api.default_path())
    m.add_argument("--force", action="store_true")
    m.add_argument("--at", help="a git ref: the KB as its data/kb.lock and data/kb-changes/ were")
    ck = sub.add_parser("checkpoint")
    ck.add_argument("--db", type=Path, default=api.default_path())
    b = sub.add_parser("build")
    b.add_argument("tree", type=Path)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--vectors", type=Path)
    for name in ("export", "diff", "apply", "hash"):
        p = sub.add_parser(name)
        p.add_argument("--db", type=Path, default=None)
        if name == "export":
            p.add_argument("--out", type=Path, required=True)
        if name == "diff":
            p.add_argument("base", type=Path)
            p.add_argument("--out", type=Path, required=True)
        if name == "apply":
            p.add_argument("changes", type=Path)
    pb = sub.add_parser("publish")
    pb.add_argument("--tag", action="append", required=True)
    pb.add_argument("--db", type=Path, default=api.default_path())
    c = sub.add_parser("compact")
    c.add_argument("--tag", required=True)
    c.add_argument("--digest", required=True)
    c.add_argument("--db", type=Path, default=api.default_path())
    c.add_argument("--export", type=Path, default=publish.ROOT / "data" / "kb-export")
    rs = sub.add_parser("resolve")
    rs.add_argument("--tag", required=True)
    a = ap.parse_args(argv)

    def db_of(p: Path | None, readonly: bool = True):
        p = p or api.path() or api.default_path()
        return store.connect(p, readonly=readonly)

    if a.cmd == "materialize" and a.at:
        print(json.dumps(publish.materialize_at(a.at, a.out)))
    elif a.cmd == "materialize":
        print(json.dumps(publish.materialize(a.out, force=a.force)))
    elif a.cmd == "checkpoint":
        print(json.dumps(publish.checkpoint(a.db)))
    elif a.cmd == "build":
        a.out.unlink(missing_ok=True)
        db = store.connect(a.out)
        n = store.from_tree(db, a.tree)
        if a.vectors:
            store.put_vectors(db, publish.read_vector_file(a.vectors.read_bytes()))
        content = store.content_hash(db)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('content', ?)", (content,))
        db.commit()
        db.execute("VACUUM")
        db.close()
        print(json.dumps({"documents": n, "content": content}))
    elif a.cmd == "export":
        print(store.to_tree(db_of(a.db), a.out), "documents")
    elif a.cmd == "diff":
        base = store.connect(a.base, readonly=True)
        print(store.write_changes(a.out, store.diff(base, db_of(a.db))), "changes")
    elif a.cmd == "apply":
        db = db_of(a.db, readonly=False)
        n = store.apply(db, store.read_changes(a.changes))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('content', ?)", (store.content_hash(db),))
        db.commit()
        print(n, "changes")
    elif a.cmd == "hash":
        print(store.content_hash(db_of(a.db)))
    elif a.cmd == "publish":
        secret = os.environ.get("GHCR_TOKEN")
        if not secret:
            print("GHCR_TOKEN is not set (CI only)", file=sys.stderr)
            return 2
        lk = publish.lock()
        ref = lk.get("publish_to") or f"{publish.REGISTRY}/{publish.REPOSITORY}"
        content = store.content_hash(db_of(a.db))
        digest = publish.push(ref, a.tag, a.db, content, secret)
        print(json.dumps({"ref": ref, "tags": a.tag, "digest": digest, "content": content}))
    elif a.cmd == "resolve":
        lk = publish.lock()
        print(publish.resolve(lk.get("publish_to") or f"{publish.REGISTRY}/{publish.REPOSITORY}", a.tag) or "")
    elif a.cmd == "compact":
        lk = publish.lock()
        ref = lk.get("publish_to") or f"{publish.REGISTRY}/{publish.REPOSITORY}"
        db = db_of(a.db)
        content = store.content_hash(db)
        db.close()
        print(json.dumps(publish.compact(a.db, ref, a.tag, a.digest, content, export=a.export)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
