"""The demo coaching validation (demo_exam.yaml; docs/development.md, "The demo validation"): the eight demo
characters' questions answered WITH the MCP (one local stack on the whole roster, every call through the bridge)
and WITHOUT it (an agent with only that character's raw events and the web), then one grade sheet per character
that puts both sides next to each other for the grader. No model here.

  tools/answer_review/py tools/answer_review/demo_exam.py export OUT
  tools/answer_review/py tools/answer_review/demo_exam.py run OUT [--only Brakka,Hesta] [--keep]
  tools/answer_review/py tools/answer_review/demo_exam.py sheet OUT
  tools/answer_review/py tools/answer_review/demo_exam.py score OUT

`export` writes OUT/roster.ndjson (the roster the stack reads, tools/fixtures/generate.py demo_roster on the
YAML's end_day), OUT/raw/<Name>/ (one character's events, for the no-MCP side) and OUT/briefs/ (the three agent
briefs, filled). `run` exports when needed, starts stack.py on the roster in OUT/stack, runs every question's
calls with `char` set (agent `mcp-<qid>`), writes the sheets and OUT/run.json (seconds, peak memory of the stack:
so far, when --keep leaves it up) and stops the stack unless --keep. `sheet` rebuilds the sheets from the
transcripts and OUT/nomcp/. `score` sums the filled grades per character and side.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import resource
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import yaml

KIT = Path(__file__).resolve().parent
REPO = KIT.parents[1]
DEMO = KIT / "demo_exam.yaml"
PROMPTS = KIT / "prompts"
sys.path.insert(0, str(KIT))

import exam  # noqa: E402

POINTS = exam.POINTS
SIDES = ("mcp", "nomcp")
# Rows every character of the account has besides its own: the setup report (no char) and the auction scans
# (Auctionator's are the account's, whichever character scanned).
SHARED_FEEDS = ("wow-setup", "wow-prices")
# The tools with no `char` argument (their input schemas; tests/test_answer_review.py checks every call's
# arguments against the served schemas).
NO_CHAR = frozenset({"kb_rule", "kb_topics", "list_metrics", "skills", "data_status"})


def load() -> dict:
    return yaml.safe_load(DEMO.read_text(encoding="utf-8"))


def questions(data: dict, only: set[str] | None = None) -> list[tuple[dict, dict]]:
    """(character, question) pairs, each question's calls with the character's name in `char`."""
    out = []
    for c in data["characters"]:
        if only and c["short"] not in only:
            continue
        for q in c["questions"]:
            calls = [{**s, "args": ({} if s["tool"] in NO_CHAR else {"char": c["name"]}) | (s.get("args") or {})}
                     for s in q.get("calls") or []]
            out.append((c, {**q, "calls": calls}))
    return out


def export(out: Path, data: dict) -> list[dict]:
    """The roster the stack reads, each character's own events and the briefs. Returns the roster's rows."""
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / "tools" / "fixtures"))
    import generate

    rows = generate.demo_roster(data["end_day"])
    (out / "roster.ndjson").write_bytes(generate.jsonl(rows))
    for c in data["characters"]:
        mine = [r for r in rows if r.get("char") == c["name"] or r["feed"] in SHARED_FEEDS]
        if not any(r.get("char") == c["name"] for r in mine):
            sys.exit(f"demo_exam.py: the roster has no events for {c['name']}")
        d = out / "raw" / c["short"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "events.ndjson").write_bytes(generate.jsonl(mine))
        feeds = Counter(r["feed"] for r in mine)
        fields = {f: sorted({k for r in mine if r["feed"] == f for k in r}) for f in sorted(feeds)}
        (d / "index.json").write_text(json.dumps(
            {"character": c["name"], "events": len(mine), "first": mine[0]["_time"], "last": mine[-1]["_time"],
             "clock": data["clock"], "feeds": dict(sorted(feeds.items())), "fields": fields}, indent=1) + "\n",
            encoding="utf-8")
    briefs(out, data)
    return rows


def _fill(text: str, fields: dict) -> str:
    for k, v in fields.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def briefs(out: Path, data: dict) -> None:
    """One MCP answerer, one no-MCP answerer and one grader brief per character, with the paths filled."""
    b = out / "briefs"
    b.mkdir(parents=True, exist_ok=True)
    for c in data["characters"]:
        qs = "\n".join(f"- {q['id']} ({q['topic']}): {q['q']}" for q in c["questions"])
        who = (f"{c['short']} ({c['name']}), level {c['level']} {c['race']} {c['spec']} {c['class'].lower()}, "
               f"{c['faction']}, {', '.join(c['professions'])}")
        common = {"KIT": KIT, "OUT": out, "CHAR": c["name"], "WHO": who, "CLOCK": data["clock"], "QUESTIONS": qs,
                  "SHORT": c["short"]}
        mcp = _fill((PROMPTS / "answerer.md").read_text(encoding="utf-8"),
                    {**common, "AGENT": f"ans-{c['short']}", "STACK": "stack"})
        mcp += (f"\nThe player is {who}. Pass \"char\": \"{c['name']}\" on every call that takes one: the stack "
                "holds nine characters.\n")
        (b / f"mcp-{c['short']}.md").write_text(mcp, encoding="utf-8")
        (b / f"nomcp-{c['short']}.md").write_text(
            _fill((PROMPTS / "demo_nomcp.md").read_text(encoding="utf-8"), common), encoding="utf-8")
        (b / f"grader-{c['short']}.md").write_text(
            _fill((PROMPTS / "demo_grader.md").read_text(encoding="utf-8"), common), encoding="utf-8")


def sheet(out: Path, data: dict) -> list[Path]:
    """OUT/sheets/<Name>.md (per question: both answers, the MCP calls with their result files, the rubric) and
    OUT/grades/<Name>.json for the grader to fill; a filled grades file is never overwritten."""
    rub = exam.load()["rubric"]
    stack = out / "stack"
    got = exam.by_question(stack) if (stack / "transcripts").exists() else {}
    info = json.loads((stack / "stack.json").read_text(encoding="utf-8")) if (stack / "stack.json").exists() else {}
    (out / "sheets").mkdir(exist_ok=True)
    (out / "grades").mkdir(exist_ok=True)
    rubric = ["## Rubric", "", "Each point 0, 1 or 2; each side of a question scores out of 10.", ""]
    rubric += [f"- **{p} {d['name']}**: 0 {d['0']} 1 {d['1']} 2 {d['2']}" for p, d in rub["points"].items()]
    written = []
    for c in data["characters"]:
        lines = [f"# Demo validation: {c['short']}", "",
                 f"{c['name']}, level {c['level']} {c['race']} {c['spec']} {c['class'].lower()}, {c['faction']}, "
                 f"{', '.join(c['professions'])}. Stack clock {info.get('now', data['clock'])}. MCP results: "
                 f"`{stack / 'results'}`. Raw events (the no-MCP side's only data): `{out / 'raw' / c['short']}`.",
                 "", "Grade both sides of each question on the same rubric, with the same sources. Fill "
                 f"`{out / 'grades' / (c['short'] + '.json')}`.", "", *rubric, ""]
        grades = {}
        for q in c["questions"]:
            g = got.get(q["id"], {"calls": [], "answers": []})
            lines += [f"## {q['id']} ({q['topic']}). {q['q']}", "", f"Expect: {q['expect']}", "", "### With the MCP",
                      ""]
            for a in g["answers"]:
                lines += [f"Answer ({a['agent']}):", "", a["text"].strip(), ""]
            if not g["answers"]:
                lines += ["No answer logged: grade the tool results as what a client would have had.", ""]
            lines += ["| agent | tool | args | result |", "|---|---|---|---|"]
            for call in g["calls"]:
                if call.get("kind") == "skipped":
                    res = f"skipped: {call['why']}"
                else:
                    res = f"{'ERROR ' if call['is_error'] else ''}{call['bytes']} B, results/{call['sha256'][:16]}.json"
                lines.append(f"| {call['agent']} | {call['tool']} | `{json.dumps(call.get('args') or {})}` | {res} |")
            nomcp = out / "nomcp" / c["short"] / f"{q['id']}.md"
            lines += ["", "### Without the MCP", "",
                      nomcp.read_text(encoding="utf-8").strip() if nomcp.exists() else "No answer written.", ""]
            grades[q["id"]] = {**{s: {p: None for p in POINTS} for s in SIDES},
                               "why": {s: {p: "" for p in POINTS} for s in SIDES},
                               "claims": [], "better": None, "missed_facts": []}
        path = out / "sheets" / f"{c['short']}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(path)
        gp = out / "grades" / f"{c['short']}.json"
        if not gp.exists():  # never overwrite a grader's work
            gp.write_text(json.dumps(grades, indent=1) + "\n", encoding="utf-8")
    return written


def score(out: Path, data: dict) -> dict:
    """Per character and side: points scored of points possible, the questions each side won, and what is
    left ungraded. A point outside 0-2 is refused."""
    res = {}
    for c in data["characters"]:
        gp = out / "grades" / f"{c['short']}.json"
        if not gp.exists():
            continue
        grades = json.loads(gp.read_text(encoding="utf-8"))
        row = {s: 0 for s in SIDES} | {"of": 0, "ungraded": [], "better": Counter()}
        for qid, g in grades.items():
            vals = [g[s][p] for s in SIDES for p in POINTS]
            if any(v is None for v in vals):
                row["ungraded"].append(qid)
                continue
            if any(v not in (0, 1, 2) for v in vals):
                sys.exit(f"demo_exam.py: {c['short']} {qid}: a point is 0, 1 or 2")
            for s in SIDES:
                row[s] += sum(g[s][p] for p in POINTS)
            row["of"] += 2 * len(POINTS)
            row["better"][g.get("better") or "unsaid"] += 1
        row["better"] = dict(row["better"])
        res[c["short"]] = row
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("export", "run", "sheet", "score"))
    ap.add_argument("out")
    ap.add_argument("--only", help="short names, comma separated (Brakka,Hesta)")
    ap.add_argument("--now", help="the stack's clock (default: the YAML's)")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--wait", type=float, default=900, help="seconds a call is retried while the page builds")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if out == REPO.resolve() or REPO.resolve() in out.parents:
        sys.exit("demo_exam.py: the run folder is inside the repo; run results never go in git")
    data = load()
    out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "export":
        rows = export(out, data)
        print(f"{len(rows)} events in {out / 'roster.ndjson'}; raw folders in {out / 'raw'}; briefs in "
              f"{out / 'briefs'}")
        return 0
    if a.cmd == "sheet":
        for p in sheet(out, data):
            print(p)
        return 0
    if a.cmd == "score":
        print(json.dumps(score(out, data), indent=1))
        return 0
    t0 = time.monotonic()
    if not (out / "roster.ndjson").exists():
        export(out, data)
    only = set(a.only.split(",")) if a.only else None
    qs = questions(data, only)
    if not qs:
        sys.exit(f"demo_exam.py: no character named {a.only}")
    stack = out / "stack"
    stack.mkdir(parents=True, exist_ok=True)
    (stack / "stack.json").unlink(missing_ok=True)  # a previous run's: the start waits for this run's
    (stack / "peak.json").unlink(missing_ok=True)  # a previous run's peak is never this one's
    first = qs[0][0]["name"]
    proc = exam.start(stack, SimpleNamespace(events=str(out / "roster.ndjson"), char=first,
                                             now=a.now or data["clock"]))
    up = time.monotonic() - t0
    try:
        asyncio.run(exam.ask(stack, [q for _c, q in qs], {}, a.wait, prefix="mcp-"))
        sheet(out, data)
    finally:
        if not a.keep:
            (stack / "stop").touch()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    if a.keep:
        # Still up: its own peak so far (stack.py writes it while it runs, sam-dumont/wow-mcp#670).
        try:
            peak_mb = json.loads((stack / "peak.json").read_text(encoding="utf-8"))["peak_rss_mb"]
        except (OSError, ValueError, KeyError):
            peak_mb = None
    else:
        # ru_maxrss: the largest waited-for child, the stack (bytes on macOS, kilobytes on Linux).
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        peak_mb = round(peak / 2**20 if sys.platform == "darwin" else peak / 2**10)
    run = {"characters": sorted({c["short"] for c, _q in qs}), "questions": len(qs),
           "calls": sum(len(q["calls"]) for _c, q in qs), "stack_up_s": round(up, 1),
           "seconds": round(time.monotonic() - t0, 1), "stack_peak_rss_mb": peak_mb,
           **({"stack_kept": True} if a.keep else {})}
    (out / "run.json").write_text(json.dumps(run, indent=1) + "\n", encoding="utf-8")
    if a.keep:
        print(f"stack left running for answerers: {stack}; stop it with: touch {stack / 'stop'}")
    print(json.dumps(run))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
