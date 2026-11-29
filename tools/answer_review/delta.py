"""Answer review: the Forever delta sheet (where Forever differs from Classic, from the repo's own KB). No model.

  tools/answer_review/py tools/answer_review/delta.py > delta.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KB = REPO / "data" / "kb"
RULE_NEWS = ("hotfix", "patch", "class", "balance", "pvp", "dungeon")
WARN = ("This is the product's own knowledge base. It tells you where Forever differs. It is not independent "
        "evidence that an answer is right, because the answer was built from it.")


def short(s: str, n: int = 220) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def main() -> int:
    out = [f"# Forever delta sheet\n\n**Warning:** {WARN}\n", "## Rules the code reads (data/kb/rules.json)\n"]
    for k, r in json.loads((KB / "rules.json").read_text())["rules"].items():
        out.append(f"- `{k}` ({r.get('date', '?')}, {r.get('confidence', '?')}): {short(r['statement'], 300)} "
                   f"Scope {r.get('scope', '?')}. "
                   f"Source: {r.get('source_url', '')}")
    # Each lane: its size and where it falls back to Classic, by title. Cut on purpose (about 28 kB, the smoke run's
    # sheet was 43 kB): each lane's contradictions and open questions (the judge reads them in the KB record a claim
    # came from, through sources.json) and the news before the last two weeks.
    out.append("\n## Lanes (data/kb/research): statements, and the subjects that fall back to Classic\n")
    for p in sorted((KB / "research").glob("*.json")):
        d = json.loads(p.read_text())
        st = d.get("statements") or []
        fb = sorted({short(s.get("title", ""), 50) for s in st if s.get("scope") == "classic_fallback"})
        out.append(f"- {p.stem}: {len(st)} statements, {len(fb)} Classic-fallback subjects"
                   + (": " + "; ".join(fb[:12]) + ("; ..." if len(fb) > 12 else "") if fb else ""))
    out.append("\n## News that changed a rule (data/kb/news.json, last 2 weeks: hotfixes, patches, class changes)\n")
    for w in json.loads((KB / "news.json").read_text())["digests"][:2]:
        for it in w.get("items") or []:
            if it.get("category") not in RULE_NEWS:
                continue
            out.append(f"- {it.get('date')} [{it.get('category')}] {short(it.get('title', ''), 80)}: "
                       f"{short(it.get('text', ''), 120)} ({it.get('source_url', '')})")
    sys.path.insert(0, str(REPO))
    try:
        from wowstats import talent_hotfixes as th

        out.append(f"\n## Talent hotfixes (client {th.BUILD}, source {th.SOURCE})\n")
        out.append(short((REPO / "wowstats" / "talent_hotfixes.py").read_text().split('"""')[1], 600))
    except Exception as e:  # noqa: BLE001
        out.append(f"\n(talent hotfixes not read: {e})")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
