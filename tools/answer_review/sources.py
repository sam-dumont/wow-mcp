"""Answer review: the source list of one answer (every wowhead URL and KB citation in its tool results). No model.

  tools/answer_review/py tools/answer_review/sources.py RUN_DIR AGENT QID > sources.json
"""
from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from numcheck import results_for  # noqa: E402

KEYS = ("source_url", "scope", "date", "confidence")


def walk(x, wowhead: set, cites: dict) -> None:
    if isinstance(x, dict):
        w = x.get("wowhead")
        if isinstance(w, str) and w.startswith("http"):
            wowhead.add(w)
        if isinstance(x.get("source_url"), str):
            c = {k: x.get(k) for k in KEYS}
            c["title"] = x.get("title") or x.get("id") or x.get("statement", "")[:80]
            cites.setdefault(c["source_url"], c)
        for v in x.values():
            walk(v, wowhead, cites)
    elif isinstance(x, list):
        for v in x:
            walk(v, wowhead, cites)


def main(argv: list[str]) -> int:
    run, agent, qid = Path(argv[0]), argv[1], argv[2]
    files, _ = results_for(run, agent, qid)
    wowhead: set = set()
    cites: dict = {}
    for f in files:
        text = (run / f).read_text(encoding="utf-8")
        with contextlib.suppress(json.JSONDecodeError):
            walk(json.loads(text), wowhead, cites)
    print(json.dumps({"qid": qid, "result_files": sorted(set(files)), "wowhead": sorted(wowhead),
                      "kb_citations": list(cites.values())}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
