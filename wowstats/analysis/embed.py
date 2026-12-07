"""kb_search's vector half: BAAI/bge-small-en-v1.5 (MIT, 384 dimensions) on ONNX Runtime, CPU only.

The pilot of 2026-12-07 measured recall@8 on 88 gold facts: BM25 69, BM25 fused with this model's ranking 77
(reciprocal rank, k=60). The model is the repository's own ONNX export and tokenizer (Hugging Face `tokenizers`),
pinned by revision and SHA-256 (MODEL); `fetch` downloads and checks them. CLS pooling, L2-normalised, as the
model card says. ONNX Runtime has wheels up to CPython 3.14, so the image runs 3.14.

Prep once, serve static: the documents' vectors are computed by tools/kb/embed.py, once per KB rebuild, into
data/kb-embeddings.bin (VECTORS), keyed by the SHA-1 of the text embedded, so a document whose text changed has
no vector until the next rebuild and is ranked by BM25 alone. At query time only the query is embedded
(a few ms on a CPU). The model is used only where KB_EMBED_MODEL_DIR names a folder holding it (the image sets
it); anywhere else kb_search is BM25 as before, with no download.

    python -m wowstats.analysis.embed fetch DIR     # the pinned files into DIR, checked
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import threading
import urllib.request
from pathlib import Path

REPO = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
# name: (sha256, bytes)
# repository path: (sha256, bytes); each is saved under its file name
MODEL = {"onnx/model.onnx": ("828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35", 133093490),
         "tokenizer.json": ("d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66", 711396)}
URL = "https://huggingface.co/{repo}/resolve/{revision}/{name}"
DIMS = 384
MAX_TOKENS = 512
TEXT_CHARS = 2000  # what of a document is embedded: its title and body, cut here (the model reads 512 tokens)
MAGIC = b"WOWKBVEC1\n"
VECTORS = "kb-embeddings.bin"  # under data/, tools/kb/embed.py's


def fetch(dest: Path) -> Path:
    """The pinned model files into `dest`, each checked against its SHA-256 (a file already there and right is
    kept)."""
    dest.mkdir(parents=True, exist_ok=True)
    for name, (sha, size) in MODEL.items():
        out = dest / Path(name).name
        if out.exists() and out.stat().st_size == size and _sha256(out) == sha:
            continue
        tmp = out.with_suffix(out.suffix + ".part")
        req = urllib.request.Request(URL.format(repo=REPO, revision=REVISION, name=name),
                                     headers={"User-Agent": "wow-mcp model fetch"})
        with urllib.request.urlopen(req, timeout=300) as r, tmp.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        got = _sha256(tmp)
        if got != sha:
            tmp.unlink()
            raise ValueError(f"{name}: SHA-256 {got}, the pin says {sha}")
        tmp.replace(out)
    return dest


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def present(d: Path) -> bool:
    return all((d / Path(n).name).is_file() and (d / Path(n).name).stat().st_size == size
               for n, (_, size) in MODEL.items())


def text_of(doc: dict) -> str:
    """What of a KB document is embedded."""
    return f"{doc['title']}. {doc['body']}"[:TEXT_CHARS]


def key_of(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# --- the stored vectors -------------------------------------------------------------------------------------------

def write_vectors(path: Path, vecs: dict[str, list[float]] | dict) -> None:
    """{text key: vector} as one file: a header line (JSON: model, revision, dims, the keys in order), then the
    vectors as little-endian float16. Sorted by key: the same vectors give the same bytes."""
    import numpy as np

    keys = sorted(vecs)
    head = json.dumps({"model": REPO, "revision": REVISION, "dims": DIMS, "keys": keys}, separators=(",", ":"))
    mat = np.array([vecs[k] for k in keys], dtype="<f2").reshape(len(keys), DIMS)
    path.write_bytes(MAGIC + struct.pack("<I", len(head)) + head.encode() + mat.tobytes())


def read_vectors(path: Path) -> tuple[list[str], object] | None:
    """(keys, float32 matrix) from write_vectors' file; None when it is missing or for another model."""
    import numpy as np

    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw.startswith(MAGIC):
        return None
    n = struct.unpack_from("<I", raw, len(MAGIC))[0]
    start = len(MAGIC) + 4
    head = json.loads(raw[start:start + n])
    if head.get("model") != REPO or head.get("revision") != REVISION or head.get("dims") != DIMS:
        return None
    mat = np.frombuffer(raw, dtype="<f2", offset=start + n).reshape(len(head["keys"]), DIMS).astype(np.float32)
    return head["keys"], mat


# --- the model: ONNX Runtime on the official ONNX export, the HF tokenizer ------------------------------------------

class Encoder:
    """Texts to unit vectors (CLS pooling, L2-normalised), as sentence-transformers runs bge-small-en-v1.5
    (tests/test_kb_hybrid.py checks both against its run: tests/data/kb_embed_reference.json)."""

    def __init__(self, model_dir: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.no_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("KB_EMBED_THREADS") or 0)  # 0: ONNX Runtime's default
        self.sess = ort.InferenceSession(str(model_dir / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def ids(self, text: str) -> list[int]:
        return self.tok.encode(text).ids

    def embed(self, texts: list[str], batch: int = 16):
        """Unit vectors, one row per text (batched by length: padding costs time, not results)."""
        np = self.np
        ids = [self.ids(t) for t in texts]
        out = np.zeros((len(ids), DIMS), dtype=np.float32)
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        for s in range(0, len(order), batch):
            part = order[s:s + batch]
            length = max(len(ids[i]) for i in part)
            tok = np.zeros((len(part), length), dtype=np.int64)
            mask = np.zeros((len(part), length), dtype=np.int64)
            for r, i in enumerate(part):
                tok[r, :len(ids[i])] = ids[i]
                mask[r, :len(ids[i])] = 1
            feed = {"input_ids": tok, "attention_mask": mask, "token_type_ids": np.zeros_like(tok)}
            cls = self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0][:, 0]
            out[part] = cls / np.linalg.norm(cls, axis=1, keepdims=True)
        return out


_LOADED: dict = {}
_LOCK = threading.Lock()


def encoder(env: dict | None = None) -> Encoder | None:
    """The model from KB_EMBED_MODEL_DIR, loaded once per process; None when it is unset, off or incomplete."""
    env = os.environ if env is None else env
    d = (env.get("KB_EMBED_MODEL_DIR") or "").strip()
    if not d or (env.get("KB_EMBEDDINGS") or "on").strip().lower() in ("off", "0", "false", "no"):
        return None
    path = Path(d)
    with _LOCK:
        if d not in _LOADED:
            try:
                _LOADED[d] = Encoder(path) if present(path) else None
            except Exception:  # noqa: BLE001 - ONNX Runtime's own errors too: any failure is BM25 alone
                _LOADED[d] = None
        return _LOADED[d]


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "fetch":
        print(fetch(Path(argv[1])))
        return 0
    print(__doc__.strip().splitlines()[-1].strip())
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
