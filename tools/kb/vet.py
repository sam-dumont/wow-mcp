"""The refresh job's check of a model pass's records, before they are folded
and committed (.github/workflows/kb-refresh.yaml; docs/kb.md, "The refresh
job").

    uv run python tools/kb/vet.py --dropped dropped.md   # KB_SOURCES: the texts the pass read

A pass (tools/kb/refresh.py, tools/kb/meta.py) writes a dated file
(research/refresh-<date>.json, meta-<date>.json) that the lifecycle folds
into the lanes. This folds a copy of the KB the same way (no network, no
model), runs the gates' per-record checks (tools/kb/gates.py
record_problems: the schema with its lane's shape, the licence rules, the
multi-source rule, instruction-shaped text) on every record the fold added
or changed, and drops from the dated file each of the pass's records that
fails, until none does. What it dropped is never committed; it is listed in
the PR under "Dropped". Why: on 2026-11-22 (sam-dumont/wow-mcp#99) the pass replaced two
shaman class-guide records with flat ones (no class), the PR opened red and
sat there for hours.

A record the pass didn't write (a merge's result, say) isn't dropped here:
the gates refuse it over the whole tree, as before.

A dropped statement no longer covers the staff-post lines it quoted, so each
of its quotes goes into the KB's coverage.json as a refusal with the check's
reason (tools/kb/coverage.py: "a proposal the code refused, with why"). On
13 Dec 2026 the class-change post's statements were dropped for having no
class, and the coverage gate then refused the whole PR for the lines they had
covered.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import coverage  # noqa: E402, I001 (tools/kb, beside this file)
import gates  # noqa: E402
import lifecycle  # noqa: E402
import web  # noqa: E402

from wow_forever_coach.kb import schema as kbschema  # noqa: E402
from wow_forever_coach.kb import api  # noqa: E402

ROUNDS = 10  # a drop can only uncover a record that leans on it; never more rounds than that


def _ids(doc: dict) -> set[str]:
    return {str(r.get("id")) for _, _, r in gates.records({"x": doc}) if r.get("id")}


def _drop(doc: dict, ids: set[str]) -> None:
    for key in ("statements", "contradictions", "builds", "endgame", "facts", "notes"):
        if isinstance(doc.get(key), list):
            doc[key] = [r for r in doc[key] if not (isinstance(r, dict) and str(r.get("id")) in ids)]
    for w in [doc.get("digest")] + list(doc.get("digests") or []):
        if isinstance(w, dict) and isinstance(w.get("items"), list):
            w["items"] = [it for it in w["items"] if not (isinstance(it, dict) and str(it.get("id")) in ids)]


def _folded(dated: dict[str, dict], today: date) -> dict[str, dict]:
    """The KB documents as the lifecycle's fold would leave them, from a copy of the KB file."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "folded.db"
        shutil.copy(api.path(), tmp)
        with api.use(tmp):
            for name, doc in dated.items():
                api.put_document(f"research/{name}.json", doc)
            tree = lifecycle.load()
            lifecycle.run(tree, today)
            lifecycle.write(tree)
            return gates.head_files()


def vet(sources: dict[str, str], today: date) -> list[dict]:
    """Drop the pass's failing records from its dated documents in the KB;
    [{"id", "file", "why"}] of what went."""
    dated = {Path(n).stem: api.document(n) for n in api.names("research/")
             if n.endswith(".json") and n.count("/") == 1 and lifecycle.DATED.match(Path(n).stem)}
    if not dated:
        return []
    allow = kbschema.load_allow()
    before = {k: v for k, v in gates.head_files().items() if Path(k).stem not in dated}
    dropped: list[dict] = []
    for _ in range(ROUNDS):
        ours = set().union(*(_ids(d) for d in dated.values()))
        bad: dict[str, tuple[str, str]] = {}
        for name, rid, why in gates.record_problems(before, _folded(dated, today), sources, allow):
            # A fact row or note the fold made of a pass's statement: "<lane>:<statement id>:<n>".
            rid = rid if rid in ours else rid.partition(":")[2].rpartition(":")[0] or rid
            if rid in ours:
                bad.setdefault(rid, (name, why))
            else:
                print(f"not the pass's record, left to the gates: {name} {rid}: {why}", file=sys.stderr)
        if not bad:
            break
        by_id = {str(r.get("id")): r for d in dated.values() for _, _, r in gates.records({"x": d})}
        for doc in dated.values():
            _drop(doc, set(bad))
        dropped += [{"id": rid, "file": name, "why": why, "record": by_id.get(rid) or {}}
                    for rid, (name, why) in bad.items()]
    for name, doc in dated.items():
        if api.document(f"research/{name}.json") != doc:
            api.put_document(f"research/{name}.json", doc)
    refuse_in_coverage(dropped)
    return [{k: v for k, v in d.items() if k != "record"} for d in dropped]


def refuse_in_coverage(dropped: list[dict]) -> None:
    """Each dropped statement's quotes of a staff post, as refusals of that post's lines in coverage.json."""
    cov = coverage.load()
    changed = False
    for d in dropped:
        r = d.get("record") or {}
        cites = [(s.get("url"), s.get("quote")) for s in r.get("sources") or [] if isinstance(s, dict)]
        cites.append((r.get("source_url"), r.get("quote")))
        why = f"proposed, then refused by the checks (tools/kb/vet.py): {_safe(d['why'])}"
        for url, quote in cites:
            post = cov["posts"].get(coverage.post_key(url) or str(url or ""))
            q = " ".join(str(quote or "").split()[:coverage.QUOTE_KEEP])
            if post is None or len(q.split()) < 2:
                continue
            refused = post.setdefault("refused", [])
            if not any(x.get("quote") == q for x in refused):
                refused.append({"quote": q, "why": why[:300]})
                changed = True
    if changed:
        coverage.save(cov)


def _safe(t: str) -> str:  # a reason can carry a model's words: no link syntax, no @mention
    return re.sub(r"[\[\]<>`]", "", " ".join(str(t).split())[:240]).replace("@", "@​")


def markdown(dropped: list[dict]) -> str:
    if not dropped:
        return ""
    return ("## Dropped\n\nThe model pass proposed these; the checks this PR must pass refused them, so they are "
            "not in it (tools/kb/vet.py). Their page is still marked read: a person re-proposes one with mode "
            "`refresh` once the cause is fixed.\n\n"
            + "\n".join(f"- `{_safe(d['id'])}` (`{_safe(d['file'])}`): {_safe(d['why'])}" for d in dropped) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sources", default=os.environ.get("KB_SOURCES"), help="the texts the model passes read")
    ap.add_argument("--dropped", help="append the PR body's Dropped section here")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today, UTC)")
    a = ap.parse_args(argv)
    today = date.fromisoformat(a.today) if a.today else datetime.now(UTC).date()
    dropped = vet(web.remembered(a.sources), today)
    print(json.dumps({"dropped": dropped}, indent=1, ensure_ascii=False))
    if a.dropped and dropped:
        with open(a.dropped, "a", encoding="utf-8") as f:
            f.write("\n" + markdown(dropped))
    if gh_out := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"dropped={len(dropped)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
