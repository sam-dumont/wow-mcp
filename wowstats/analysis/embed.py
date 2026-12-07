"""kb_search's vector half: BAAI/bge-small-en-v1.5 (MIT, 384 dimensions) run on NumPy alone.

The pilot of 2026-12-07 measured recall@8 on 88 gold facts: BM25 69, BM25 fused with this model's ranking 77
(reciprocal rank, k=60). ONNX Runtime ran it there; it has no wheel for the image's Python 3.15, so this file is
the same BERT forward pass in NumPy (CLS pooling, L2-normalised, as the model card says), on the model's own
fp32 weights. The model is pinned by revision and SHA-256 (MODEL); `fetch` downloads and checks it.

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
import math
import os
import struct
import sys
import threading
import unicodedata
import urllib.request
from pathlib import Path

REPO = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
# name: (sha256, bytes)
MODEL = {"model.safetensors": ("3c9f31665447c8911517620762200d2245a2518d6e7208acc78cd9db317e21ad", 133466304),
         "vocab.txt": ("07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3", 231508)}
URL = "https://huggingface.co/{repo}/resolve/{revision}/{name}"
DIMS, LAYERS, HEADS, MAX_TOKENS = 384, 12, 12, 512
TEXT_CHARS = 2000  # what of a document is embedded: its title and body, cut here (the model reads 512 tokens)
MAGIC = b"WOWKBVEC1\n"
VECTORS = "kb-embeddings.bin"  # under data/, tools/kb/embed.py's


def fetch(dest: Path) -> Path:
    """The pinned model files into `dest`, each checked against its SHA-256 (a file already there and right is
    kept)."""
    dest.mkdir(parents=True, exist_ok=True)
    for name, (sha, size) in MODEL.items():
        out = dest / name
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
    return all((d / n).is_file() and (d / n).stat().st_size == size for n, (_, size) in MODEL.items())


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


# --- the tokenizer: BERT's, uncased (BasicTokenizer, then WordPiece) ----------------------------------------------

def _is_punct(ch: str) -> bool:
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:
        return True
    return unicodedata.category(ch).startswith("P")


def _is_cjk(cp: int) -> bool:
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF or 0x2A700 <= cp <= 0x2B73F
            or 0x2B740 <= cp <= 0x2B81F or 0x2B820 <= cp <= 0x2CEAF or 0xF900 <= cp <= 0xFAFF
            or 0x2F800 <= cp <= 0x2FA1F)


class Tokenizer:
    def __init__(self, vocab: Path):
        self.vocab = {w: i for i, w in enumerate(vocab.read_text(encoding="utf-8").splitlines())}
        self.cls, self.sep, self.unk = self.vocab["[CLS]"], self.vocab["[SEP]"], self.vocab["[UNK]"]

    def _words(self, text: str) -> list[str]:
        out = []
        for ch in text:
            cp = ord(ch)
            if cp == 0 or cp == 0xFFFD:
                continue
            cat = unicodedata.category(ch)
            if ch in "\t\n\r" or cat == "Zs":
                out.append(" ")
            elif cat in ("Cc", "Cf"):
                continue
            elif _is_cjk(cp):
                out.append(f" {ch} ")
            else:
                out.append(ch)
        words = []
        for w in "".join(out).split():
            w = "".join(c for c in unicodedata.normalize("NFD", w.lower()) if unicodedata.category(c) != "Mn")
            cur = ""
            for c in w:
                if _is_punct(c):
                    if cur:
                        words.append(cur)
                    words.append(c)
                    cur = ""
                else:
                    cur += c
            if cur:
                words.append(cur)
        return words

    def _pieces(self, word: str) -> list[int]:
        if len(word) > 100:
            return [self.unk]
        out, start = [], 0
        while start < len(word):
            end, hit = len(word), None
            while start < end:
                sub = word[start:end] if start == 0 else "##" + word[start:end]
                if sub in self.vocab:
                    hit = self.vocab[sub]
                    break
                end -= 1
            if hit is None:
                return [self.unk]
            out.append(hit)
            start = end
        return out

    def encode(self, text: str) -> list[int]:
        ids = [i for w in self._words(text) for i in self._pieces(w)]
        return [self.cls, *ids[:MAX_TOKENS - 2], self.sep]


# --- the model: BERT's forward pass ---------------------------------------------------------------------------------

def _safetensors(path: Path) -> dict:
    import numpy as np

    raw = np.memmap(path, dtype=np.uint8, mode="r")
    n = struct.unpack("<Q", bytes(raw[:8]))[0]
    head = json.loads(bytes(raw[8:8 + n]))
    out = {}
    for name, t in head.items():
        if name == "__metadata__" or t["dtype"] != "F32":
            continue
        a, b = t["data_offsets"]
        out[name] = raw[8 + n + a:8 + n + b].view("<f4").reshape(t["shape"])
    return out


def _erf(x):
    """erf to about 1e-7 (Abramowitz and Stegun 7.1.26): exact GELU needs it and NumPy has none."""
    import numpy as np

    s = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t \
        * np.exp(-a * a)
    return s * y


class Encoder:
    """Texts to unit vectors (CLS pooling, L2-normalised), as sentence-transformers runs bge-small-en-v1.5."""

    def __init__(self, model_dir: Path):
        import numpy as np

        self.np = np
        self.tok = Tokenizer(model_dir / "vocab.txt")
        w = _safetensors(model_dir / "model.safetensors")
        self.w = {k: np.ascontiguousarray(v, dtype=np.float32) for k, v in w.items()}
        assert self.w["embeddings.word_embeddings.weight"].shape[1] == DIMS

    def _ln(self, x, name):
        np = self.np
        mu = x.mean(-1, keepdims=True)
        var = ((x - mu) ** 2).mean(-1, keepdims=True)
        return (x - mu) / np.sqrt(var + 1e-12) * self.w[name + ".weight"] + self.w[name + ".bias"]

    def _lin(self, x, name):
        return x @ self.w[name + ".weight"].T + self.w[name + ".bias"]

    def _forward(self, ids: list[list[int]]):
        np = self.np
        n, length = len(ids), max(len(i) for i in ids)
        tok = np.zeros((n, length), dtype=np.int64)
        mask = np.zeros((n, length), dtype=np.float32)
        for r, i in enumerate(ids):
            tok[r, :len(i)] = i
            mask[r, :len(i)] = 1
        w = self.w
        x = (w["embeddings.word_embeddings.weight"][tok] + w["embeddings.position_embeddings.weight"][:length]
             + w["embeddings.token_type_embeddings.weight"][0])
        x = self._ln(x, "embeddings.LayerNorm")
        bias = ((1.0 - mask) * np.float32(-1e9))[:, None, None, :]
        hd = DIMS // HEADS
        for layer in range(LAYERS):
            p = f"encoder.layer.{layer}."

            def heads(t):
                return t.reshape(n, length, HEADS, hd).transpose(0, 2, 1, 3)

            q = heads(self._lin(x, p + "attention.self.query"))
            k = heads(self._lin(x, p + "attention.self.key"))
            v = heads(self._lin(x, p + "attention.self.value"))
            s = q @ k.transpose(0, 1, 3, 2) / np.float32(math.sqrt(hd)) + bias
            s = np.exp(s - s.max(-1, keepdims=True))
            s /= s.sum(-1, keepdims=True)
            a = (s @ v).transpose(0, 2, 1, 3).reshape(n, length, DIMS)
            x = self._ln(self._lin(a, p + "attention.output.dense") + x, p + "attention.output.LayerNorm")
            h = self._lin(x, p + "intermediate.dense")
            h = 0.5 * h * (1.0 + _erf(h / np.float32(math.sqrt(2.0))))
            x = self._ln(self._lin(h.astype(np.float32), p + "output.dense") + x, p + "output.LayerNorm")
        cls = x[:, 0]
        return cls / np.linalg.norm(cls, axis=1, keepdims=True)

    def embed(self, texts: list[str], batch: int = 16):
        """Unit vectors, one row per text (batched by length: padding costs time, not results)."""
        np = self.np
        ids = [self.tok.encode(t) for t in texts]
        out = np.zeros((len(ids), DIMS), dtype=np.float32)
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        for s in range(0, len(order), batch):
            part = order[s:s + batch]
            out[part] = self._forward([ids[i] for i in part])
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
            except (ImportError, OSError, ValueError, KeyError):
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
