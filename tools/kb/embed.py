#!/usr/bin/env python3
"""The vectors of kb_search's hybrid ranking (wow_forever_coach/analysis/embed.py), stored in the KB itself
(wow_forever_coach.kb.api.put_vectors): one per document the KB index loads (kb.build, client tables off) whose kind
isn't a
bulk one (kb.UNEMBEDDED_KINDS), keyed by the SHA-1 of the text embedded.

Once per KB rebuild (tools/kb/rebuild.py, daily) and after every refresh mode's writes: a text the KB already has a
vector for keeps it, only new texts are embedded (the whole KB, 3,900 documents, about 20 s on a laptop CPU), and
texts the KB no longer has lose theirs. So the same KB gives the same vectors, whatever machine ran it, and the
run's changes file carries only the vectors that moved. The model's pinned files are downloaded into --model
(checked against their SHA-256) when they aren't there.

    uv run --extra embeddings python tools/kb/embed.py [--model DIR]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wow_forever_coach.analysis import embed, kb  # noqa: E402
from wow_forever_coach.kb import api  # noqa: E402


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
    ap.add_argument("--model", type=Path, default=Path("/tmp/wow-forever-coach-mcp-rebuild/kb-model"))
    a = ap.parse_args(argv)
    want = documents()
    vecs = {}
    if api.vector_keys() & set(want):
        have = api.vectors()
        vecs.update((k, v) for k, v in zip(have[0], have[1], strict=True) if k in want)
    new = [k for k in want if k not in vecs]
    if new:
        enc = embed.Encoder(embed.fetch(a.model))
        t = time.time()
        for k, v in zip(new, enc.embed([want[k] for k in new]), strict=True):
            vecs[k] = v
        print(f"embedded {len(new)} new texts in {time.time() - t:.0f}s", flush=True)
    gone = len(api.vector_keys() - set(want))
    if new or gone:
        api.put_vectors(vecs, keep_only=True)
    print(f"the KB's vectors: {len(vecs)} ({len(new)} new, {gone} dropped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
