"""Reference vectors for wow_forever_coach/analysis/embed.py's encoder: sentence-transformers' own run of
bge-small-en-v1.5 at the pinned revision, on a sample of real KB documents and tokenizer edge cases, written to
tests/data/kb_embed_reference.json (tests/test_kb_hybrid.py compares the ONNX Runtime encoder with it: cosine
>= 0.999 for every text, identical token ids for the edge cases).

sentence-transformers and PyTorch stay out of the project: they run in a throwaway environment, and the pin is
read from embed.py's source, not imported. The texts come from the KB as the project builds it:

    uv run --extra embeddings python tools/kb/embed_reference.py texts > /tmp/kb-ref-texts.json
    uv run --no-project --python 3.14 --with sentence-transformers==6.3.0 --with torch \\
        python -I tools/kb/embed_reference.py vectors /tmp/kb-ref-texts.json tests/data/kb_embed_reference.json

Rerun it when the pin in wow_forever_coach/analysis/embed.py moves.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = 180  # KB documents, spread evenly over the embedded ones

# What a BERT tokenizer gets wrong first: accents, apostrophes and colons in names, money, punctuation runs,
# CJK, control and zero-width characters, whitespace only, empty, and texts past 512 tokens.
EDGE = [
    "",
    "   ",
    "\t\n\r ",
    "Café naïve résumé Señor Zoë Ångström",
    "Thunderfury, Blessed Blade of the Windseeker",
    "Gnomeregan: Rig Wars - the Mekgineer's Chopper",
    "Hand of Ragnaros: 'Sulfuras' (item 17182)",
    "Kel'Thuzad's Phylactery: Naxxramas",
    "riding costs 1g 40s 25c at level 40; epic 900g",
    "x--y...z!!!??? (a)[b]{c} <d> \"e\" `f` ~g~ #h $i %j &k *l",
    "1.60.1.71309 build; 3,516 docs; 12.5% crit; -2 levels; +10 Stamina",
    "你好 世界 dungeon 地下城",
    "zero​width and soft­hyphen and nbsp space",
    "control\x00char\x07bell\x1bescape",
    "ＦＵＬＬＷＩＤＴＨ ｔｅｘｔ",
    "emoji 🐉 dragon ⚔️ swords",
    "UPPER lower MiXeD",
    "supercalifragilisticexpialidocious antidisestablishmentarianism",
    "a" * 120,
    "Onyxia's Lair needs the Drakefire Amulet. " * 120,
]


def texts() -> int:
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tools" / "kb"))
    import embed as tool  # tools/kb/embed.py

    docs = sorted(tool.documents().values())
    step = max(1, len(docs) // SAMPLE)
    json.dump({"kb": docs[::step][:SAMPLE], "edge": EDGE}, sys.stdout, ensure_ascii=False)
    return 0


def vectors(src: str, out: str) -> int:
    import ast
    import types

    import numpy as np
    from sentence_transformers import SentenceTransformer

    # The pin, read without importing the package (its imports need the project's environment).
    tree = ast.parse((ROOT / "wow_forever_coach" / "analysis" / "embed.py").read_text(encoding="utf-8"))
    embed = types.SimpleNamespace(**{t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                                     and isinstance(n.value, ast.Constant) for t in n.targets
                                     if isinstance(t, ast.Name)})
    t = json.loads(Path(src).read_text(encoding="utf-8"))
    model = SentenceTransformer(embed.REPO, revision=embed.REVISION, device="cpu")
    allt = t["kb"] + t["edge"]
    vecs = model.encode(allt, batch_size=16, normalize_embeddings=True, convert_to_numpy=True)
    ids = [model.tokenizer(x, truncation=True, max_length=embed.MAX_TOKENS)["input_ids"] for x in t["edge"]]
    Path(out).write_text(json.dumps({
        "about": "tools/kb/embed_reference.py: sentence-transformers' bge-small-en-v1.5 at the pinned revision",
        "model": embed.REPO, "revision": embed.REVISION,
        "texts": allt, "edge_token_ids": ids,
        "vectors_f16": base64.b64encode(np.asarray(vecs, dtype="<f2").tobytes()).decode(),
    }, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{out}: {len(allt)} texts")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    raise SystemExit(texts() if a[:1] == ["texts"] else vectors(a[1], a[2]) if a[:1] == ["vectors"] else 2)
