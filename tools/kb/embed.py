#!/usr/bin/env python3
"""Builds data/kb-embeddings.bin: the vectors of kb_search's hybrid ranking (wowstats/analysis/embed.py), one per
document the KB loads (kb.build, client tables off) whose kind isn't a bulk one (kb.UNEMBEDDED_KINDS), keyed by
the SHA-1 of the text embedded.

Once per KB rebuild (tools/kb/rebuild.py, daily): a text already in the file keeps its vector, only new texts are
embedded (the whole KB, 3,900 documents, about 20 s on a laptop CPU), and texts the KB no
longer has leave. So the same KB gives the same bytes, whatever machine ran it. The model's pinned files are
downloaded into --model (checked against their SHA-256) when they aren't there.

    uv run --extra embeddings python tools/kb/embed.py [--model DIR]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wowstats.analysis import embed, kb  # noqa: E402


def documents() -> dict[str, str]:
    """{text key: text} for every document to embed."""
    index = kb.build({"KB_GAME_TABLES": "off"})
    marks = ",".join("?" * len(kb.UNEMBEDDED_KINDS))
    out = {}
    for title, body in index.db.execute(f"SELECT title, body FROM docs WHERE kind NOT IN ({marks})",
                                        kb.UNEMBEDDED_KINDS):
        text = embed.text_of({"title": title, "body": body})
        out[embed.key_of(text)] = text
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", type=Path, default=Path("/tmp/wow-mcp-rebuild/kb-model"))
    ap.add_argument("--out", type=Path, default=ROOT / "data" / embed.VECTORS)
    ap.add_argument("--also", type=Path, action="append", default=[],
                    help="another vectors file whose vectors are kept too (the refresh job's land: main's, when "
                         "main moved it while the build ran; tools/kb/apply.py DERIVED)")
    a = ap.parse_args(argv)
    want = documents()
    vecs = {}
    for f in [*a.also, a.out]:  # the same text gives the same vector: which file it comes from doesn't matter
        have = embed.read_vectors(f)
        vecs.update(zip(have[0], have[1], strict=True) if have else ())
    vecs = {k: v for k, v in vecs.items() if k in want}
    new = [k for k in want if k not in vecs]
    if new:
        enc = embed.Encoder(embed.fetch(a.model))
        t = time.time()
        for k, v in zip(new, enc.embed([want[k] for k in new]), strict=True):
            vecs[k] = v
        print(f"embedded {len(new)} new texts in {time.time() - t:.0f}s", flush=True)
    embed.write_vectors(a.out, vecs)
    print(f"{a.out.relative_to(ROOT) if a.out.is_relative_to(ROOT) else a.out}: {len(vecs)} vectors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
