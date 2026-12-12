"""Where the KB file comes from: the pin in data/kb.lock, the pending changes in data/kb-changes/, and the
published files on GHCR.

data/kb.lock names the base, the way an image is pinned:

- {"oci": "ghcr.io/sam-dumont/wow-mcp-kb", "tag": ..., "digest": "sha256:...", "content": ...}: a file
  published by .github/workflows/kb-publish.yml, pulled by its manifest digest (anonymous: the package is
  public), its layer checked against the manifest and its content against `content` (store.content_hash);
- {"file": "<path>", "content": ...}: a KB file on disk (offline work, a fork's own base);
- {"git": "<commit>", "content": ...}: the migration's starting point, the last commit whose data/kb was
  still JSON files (with data/kb-embeddings.bin), read with `git show`, until the first published file is
  pinned.

Then every data/kb-changes/*.jsonl is applied in name order: a KB pull request adds one (its rows put and
deleted, readable in review), the weekly export folds them into a new pinned base and removes them
(`compact`). Two KB pull requests never touch the same file: each adds its own.

    python -m wowstats.kb materialize          # wowstats/kb/kb.sqlite from the pin and the changes (kept when current)
    python -m wowstats.kb publish --tag kb-...  # CI only (GHCR_TOKEN): push wowstats/kb/kb.sqlite
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import store

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "data" / "kb.lock"
CHANGES = ROOT / "data" / "kb-changes"
REGISTRY = "ghcr.io"
REPOSITORY = "sam-dumont/wow-mcp-kb"
MEDIA = "application/vnd.wow-mcp.kb.sqlite.v1"
CONFIG = "application/vnd.wow-mcp.kb.config.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
UA = {"User-Agent": "wow-mcp kb"}
MAX_BYTES = 512 << 20


def lock(p: Path = LOCK) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def change_files(d: Path = CHANGES) -> list[Path]:
    return sorted(d.glob("*.jsonl")) if d.is_dir() else []


def stamp(lk: dict, changes: list[Path]) -> str:
    """What a materialized file was built from: the base's content and the changes' bytes."""
    h = hashlib.sha256(str(lk.get("content")).encode())
    for p in changes:
        h.update(p.name.encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _meta(db, key: str) -> str | None:
    r = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else None


class _held:
    """An exclusive lock on a file next to what it guards, across processes (wowstats.tenancy's flock or its
    Windows twin): the server and the seeder of a fresh checkout both build the KB on first read, and two
    `git fetch` in one repository fail on its shallow.lock (local-demo-check, 2026-12-12)."""

    def __init__(self, p: Path):
        self.p = p

    def __enter__(self):
        from wowstats.tenancy import _lock_fd  # noqa: PLC0415

        self.p.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.p, os.O_RDWR | os.O_CREAT, 0o644)
        _lock_fd(self.fd, True)
        return self

    def __exit__(self, *a):
        from wowstats.tenancy import _lock_fd  # noqa: PLC0415

        _lock_fd(self.fd, False)
        os.close(self.fd)


def materialize(out: Path, lock_path: Path = LOCK, changes_dir: Path = CHANGES, force: bool = False) -> dict:
    """The KB file at `out` from the pin and the pending changes; an `out` already built from the same is kept.
    One builder per `out` at a time: a second waits, then keeps the first's file."""
    with _held(out.with_name(f".{out.name}.lock")):
        return _materialize(out, lock_path, changes_dir, force)


def _materialize(out: Path, lock_path: Path, changes_dir: Path, force: bool) -> dict:
    lk = lock(lock_path)
    changes = change_files(changes_dir)
    want = stamp(lk, changes)
    if out.is_file() and not force:
        with _quiet_connect(out) as db:
            if db is not None and _meta(db, "stamp") == want:
                return {"path": str(out), "kept": True, "content": _meta(db, "content")}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.building")  # parallel test workers each build their own
    tmp.unlink(missing_ok=True)
    base = lk["base"]
    if "oci" in base:
        pull(base["oci"], base["digest"], tmp)
        db = store.connect(tmp)
    elif "file" in base:  # a KB file on disk (offline work, a fork's own base)
        shutil.copy(base["file"], tmp)
        db = store.connect(tmp)
    else:
        db = store.connect(tmp)
        from_git(db, base["git"], base.get("kb", "data/kb"), base.get("vectors", "data/kb-embeddings.bin"))
    got = store.content_hash(db)
    if lk.get("content") and got != lk["content"]:
        db.close()
        tmp.unlink()
        raise ValueError(f"the pinned KB's content is {got}, data/kb.lock says {lk['content']}")
    n = 0
    for p in changes:
        n += store.apply(db, store.read_changes(p))
    content = store.content_hash(db)
    db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                   [("stamp", want), ("content", content), ("base", got), ("changes", str(len(changes)))])
    db.commit()
    db.execute("VACUUM")
    db.close()
    tmp.replace(out)
    return {"path": str(out), "kept": False, "base": got, "content": content, "changes": len(changes), "ops": n}


def materialize_at(ref: str, out: Path) -> dict:
    """The KB as it was at a git ref (its data/kb.lock and data/kb-changes/): the gates' base."""
    with tempfile.TemporaryDirectory() as t:
        tree = Path(t)
        lk = tree / "kb.lock"
        lk.write_bytes(_git_show(ref, "data/kb.lock"))
        changes = tree / "changes"
        changes.mkdir()
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", ref, "data/kb-changes"],
                                check=True, capture_output=True, text=True).stdout.split()
        for f in listed:
            if f.endswith(".jsonl"):
                (changes / Path(f).name).write_bytes(_git_show(ref, f))
        return materialize(out, lk, changes, force=True)


def _git_show(ref: str, path: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"], check=True,
                          capture_output=True).stdout


RUN_CHANGES = "KB_CHANGES_NAME"


def run_changes_path(changes_dir: Path = CHANGES) -> Path:
    """This run's own changes file: KB_CHANGES_NAME (the refresh job sets <day>-<mode>-<run id>), else
    <day>-local."""
    from datetime import UTC, datetime

    name = os.environ.get(RUN_CHANGES) or f"{datetime.now(UTC):%Y-%m-%d}-local"
    if not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise ValueError(f"{RUN_CHANGES}: {name!r} is not a plain name")
    return changes_dir / f"{name}.jsonl"


def checkpoint(db_path: Path, lock_path: Path = LOCK, changes_dir: Path = CHANGES) -> dict:
    """The run's changes so far as its own file in data/kb-changes/: what the working KB file holds against the
    pin and every other pending change. Run before each commit of a refresh job (the file is what its PR
    carries); a run that changed nothing leaves no file."""
    mine = run_changes_path(changes_dir)
    with tempfile.TemporaryDirectory() as t:
        others = Path(t) / "changes"
        others.mkdir()
        for p in change_files(changes_dir):
            if p != mine:
                shutil.copy(p, others / p.name)
        start = Path(t) / "start.sqlite"
        materialize(start, lock_path, others, force=True)
        a = store.connect(start, readonly=True)
        b = store.connect(db_path, readonly=True)
        try:
            changes = list(store.diff(a, b))
        finally:
            a.close()
            b.close()
    if not changes:
        mine.unlink(missing_ok=True)
        return {"path": None, "changes": 0}
    changes_dir.mkdir(parents=True, exist_ok=True)
    store.write_changes(mine, changes)
    # The working file now is the pin plus every change file: record it so materialize keeps it.
    db = store.connect(db_path)
    try:
        db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                       [("stamp", stamp(lock(lock_path), change_files(changes_dir))),
                        ("content", store.content_hash(db))])
        db.commit()
    finally:
        db.close()
    return {"path": str(mine), "changes": len(changes)}


class _quiet_connect:
    def __init__(self, p: Path):
        self.p = p
        self.db = None

    def __enter__(self):
        try:
            self.db = store.connect(self.p, readonly=True)
        except Exception:  # noqa: BLE001 - an unreadable or older file is rebuilt
            self.db = None
        return self.db

    def __exit__(self, *a):
        if self.db is not None:
            self.db.close()


def from_git(db, commit: str, kb_dir: str, vectors: str) -> None:
    """The migration's base: data/kb and data/kb-embeddings.bin as they were at `commit`."""
    with _held(Path(__file__).resolve().parent / ".kb.sqlite.fetch.lock"):  # one fetch per checkout at a time
        if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{commit}^{{commit}}"],
                          capture_output=True).returncode != 0:
            subprocess.run(["git", "-C", str(ROOT), "fetch", "--quiet", "--depth", "1", "origin", commit],
                           check=True)
    with tempfile.TemporaryDirectory() as t:
        tree = Path(t)
        files = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", commit, kb_dir],
                               check=True, capture_output=True, text=True).stdout.split()
        for f in files:
            p = tree / Path(f).relative_to(kb_dir)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{f}"], check=True,
                                         capture_output=True).stdout)
        store.from_tree(db, tree)
        raw = subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{vectors}"], check=True,
                             capture_output=True).stdout
    store.put_vectors(db, read_vector_file(raw))
    db.commit()


def read_vector_file(raw: bytes) -> dict[str, bytes]:
    """kb-embeddings.bin's vectors (wowstats.analysis.embed's old file format) as {text key: float16 bytes}."""
    import struct

    magic = b"WOWKBVEC1\n"
    if not raw.startswith(magic):
        raise ValueError("not a kb-embeddings.bin file")
    n = struct.unpack_from("<I", raw, len(magic))[0]
    start = len(magic) + 4
    head = json.loads(raw[start:start + n])
    dims, keys = head["dims"], head["keys"]
    body = raw[start + n:]
    size = dims * 2
    return {k: body[i * size:(i + 1) * size] for i, k in enumerate(keys)}


# --- GHCR ---------------------------------------------------------------------------------------------------------

def _token(repo: str, scope: str, secret: str | None = None) -> str:
    req = urllib.request.Request(f"https://{REGISTRY}/token?service={REGISTRY}&scope=repository:{repo}:{scope}",
                                 headers=dict(UA))
    secret = secret or os.environ.get("GHCR_TOKEN")  # CI's GITHUB_TOKEN; without it, anonymous (a public package)
    if secret:
        user = os.environ.get("GHCR_USER") or "github-actions"
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode())
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["token"]


def _split(ref: str) -> str:
    return ref.removeprefix(f"{REGISTRY}/")


def pull(ref: str, digest: str, out: Path) -> None:
    """The KB file of manifest `digest` into `out`, every hash checked."""
    repo = _split(ref)
    tok = _token(repo, "pull")
    auth = {**UA, "Authorization": f"Bearer {tok}"}
    req = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/manifests/{digest}", headers={**auth,
                                 "Accept": MANIFEST})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"{ref}@{digest}: the manifest's bytes don't match its digest")
    layer = next(x for x in json.loads(raw)["layers"] if x["mediaType"] == MEDIA)
    req = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/blobs/{layer['digest']}", headers=auth)
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=300) as r, out.open("wb") as f:
        while chunk := r.read(1 << 20):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError(f"{ref}: the KB layer is over {MAX_BYTES} bytes")
            h.update(chunk)
            f.write(chunk)
    if "sha256:" + h.hexdigest() != layer["digest"]:
        out.unlink()
        raise ValueError(f"{ref}: the KB layer doesn't match its digest")


def resolve(ref: str, tag: str) -> str | None:
    """A tag's manifest digest, None when the tag isn't there."""
    repo = _split(ref)
    req = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/manifests/{tag}", method="HEAD",
                                 headers={**UA, "Authorization": f"Bearer {_token(repo, 'pull')}",
                                          "Accept": MANIFEST})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("Docker-Content-Digest")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def push(ref: str, tags: list[str], db_path: Path, content: str, secret: str) -> str:
    """CI only (kb-publish.yml, GITHUB_TOKEN with packages: write): the file as a one-layer OCI artifact under
    each tag; returns the manifest digest."""
    repo = _split(ref)
    tok = _token(repo, "push,pull", secret)
    auth = {**UA, "Authorization": f"Bearer {tok}"}

    def blob(data: bytes) -> str:
        d = "sha256:" + hashlib.sha256(data).hexdigest()
        head = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/blobs/{d}", method="HEAD", headers=auth)
        try:
            with urllib.request.urlopen(head, timeout=60):
                return d
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        start = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/blobs/uploads/", method="POST",
                                       headers={**auth, "Content-Length": "0"})
        with urllib.request.urlopen(start, timeout=60) as r:
            loc = r.headers["Location"]
        url = (loc if loc.startswith("http") else f"https://{REGISTRY}{loc}")
        url += ("&" if "?" in url else "?") + f"digest={d}"
        put = urllib.request.Request(url, data=data, method="PUT",
                                     headers={**auth, "Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(put, timeout=600):
            return d

    data = db_path.read_bytes()
    config = store.dumps({"content": content}).encode()
    manifest = store.dumps({
        "schemaVersion": 2, "mediaType": MANIFEST, "artifactType": MEDIA,
        "config": {"mediaType": CONFIG, "digest": blob(config), "size": len(config)},
        "layers": [{"mediaType": MEDIA, "digest": blob(data), "size": len(data),
                    "annotations": {"org.opencontainers.image.title": "kb.sqlite"}}],
        "annotations": {"org.opencontainers.image.source": "https://github.com/sam-dumont/wow-mcp",
                        "org.opencontainers.image.licenses": "GPL-3.0-only",
                        "org.opencontainers.image.description": f"wow-mcp knowledge base, content {content}"},
    }).encode()
    digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
    for tag in tags:
        req = urllib.request.Request(f"https://{REGISTRY}/v2/{repo}/manifests/{tag}", data=manifest, method="PUT",
                                     headers={**auth, "Content-Type": MANIFEST})
        with urllib.request.urlopen(req, timeout=60):
            pass
    return digest


def compact(db_path: Path, ref: str, tag: str, digest: str, content: str, lock_path: Path = LOCK,
            changes_dir: Path = CHANGES, export: Path | None = None) -> dict:
    """The weekly fold: the lock pins the published file holding every pending change, the change files go, and
    the readable export (one snapshot) is rewritten from that file."""
    db = store.connect(db_path, readonly=True)
    try:
        if store.content_hash(db) != content:
            raise ValueError(f"{db_path} doesn't hold content {content}")
        if export is not None:
            readme = (export / "README.md").read_bytes() if (export / "README.md").is_file() else None
            if export.exists():
                shutil.rmtree(export)
            store.to_tree(db, export)
            if readme is not None:
                (export / "README.md").write_bytes(readme)
    finally:
        db.close()
    lk = lock(lock_path)
    lk["base"] = {"oci": ref, "tag": tag, "digest": digest}
    lk["content"] = content
    lock_path.write_text(json.dumps(lk, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    gone = change_files(changes_dir)
    for p in gone:
        p.unlink()
    return {"lock": lk, "removed": [p.name for p in gone]}
