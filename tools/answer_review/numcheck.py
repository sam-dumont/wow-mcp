"""Answer review number check: every number in an answer should appear in a tool result of that answer (no model).

  tools/answer_review/py tools/answer_review/numcheck.py RUN_DIR AGENT QID ANSWER.md > out.json

Results are the transcript's `call` lines between `note question QID` and `note answer QID` (or the next
question), each read whole from RUN_DIR/results/<sha16>.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from wow_forever_coach.analysis.verify import NOT_QUANTITY  # noqa: E402
from wow_forever_coach.plan import write  # noqa: E402

URL = re.compile(r"https?://\S+|\]\([^)]*\)")
LISTNUM = re.compile(r"(?m)^\s*\d+[.)]\s+")
# A month-day date in brackets ("Scarlet Monastery (11-09)"), which verify.NOT_QUANTITY does not cover. Only in
# brackets: a bare "11-14" is as often a level range, and a range is a number.
MONTH_DAY = re.compile(r"(?<=\()(?:0?[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?=\))")


def answer_numbers(text: str) -> list[tuple[str, str]]:
    t = URL.sub(lambda m: " " * len(m.group(0)), text)
    t = LISTNUM.sub(lambda m: " " * len(m.group(0)), t)
    t = NOT_QUANTITY.sub(lambda m: " " * len(m.group(0)), t)
    t = MONTH_DAY.sub(lambda m: " " * len(m.group(0)), t)
    out = []
    for m in write.NUM.finditer(t):
        ctx = text[max(0, m.start() - 20):m.end() + 20].replace("\n", " ")
        out.append((m.group(0).replace(",", ""), ctx))
    return out


def results_for(run: Path, agent: str, qid: str) -> tuple[list[str], str]:
    lines = [json.loads(ln) for ln in (run / "transcripts" / f"{agent}.jsonl").read_text().splitlines() if ln.strip()]
    # An answer's calls: after its question note and after any other question's answer note, up to its own last
    # answer note (an agent may log every question first, or rewrite an answer after one more call).
    q_at = [i for i, r in enumerate(lines) if r.get("kind") == "question" and r.get("qid") == qid]
    a_at = [i for i, r in enumerate(lines) if r.get("kind") == "answer" and r.get("qid") == qid]
    if not q_at or not a_at:
        return [], ""
    end = a_at[-1]
    start = max([q_at[0]] + [i for i, r in enumerate(lines[:end]) if r.get("kind") == "answer" and r.get("qid") != qid])
    files = [f"results/{r['sha256'][:16]}.json" for r in lines[start + 1:end] if r.get("kind") == "call"]
    return files, lines[q_at[0]].get("text", "")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("agent")
    ap.add_argument("qid")
    ap.add_argument("answer")
    a = ap.parse_args(argv)
    run = Path(a.run_dir)
    files, question = results_for(run, a.agent, a.qid)
    pool: set[str] = set(write.numbers(question))
    for f in files:
        pool |= write.numbers((run / f).read_text(encoding="utf-8"))
    nums = answer_numbers(Path(a.answer).read_text(encoding="utf-8"))
    rows = [{"n": n, "context": c, "traced": n in pool} for n, c in nums]
    out = {"qid": a.qid, "agent": a.agent, "result_files": sorted(set(files)), "numbers": len(rows),
           "traced": sum(r["traced"] for r in rows), "untraced": [r for r in rows if not r["traced"]], "all": rows}
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
