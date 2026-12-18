"""The coaching exam (coach_exam.yaml; docs/development.md, "The coaching exam"): one local stack on a player's
events at the exam's clock, every question's 6 Dec calls through the bridge (call.py, so each call and its whole
result are logged), then a grade sheet for the grader. No model here; the grading is a subagent's.

  tools/answer_review/py tools/answer_review/exam.py run OUT --events FILE.ndjson --char NAME [--alt NAME]
        [--now ISO] [--only q1,q4] [--keep]
  tools/answer_review/py tools/answer_review/exam.py sheet OUT

`run` starts stack.py in OUT/stack, logs each question (agent `exam-<qid>`), runs its calls, writes OUT/sheet.md
and OUT/grades.json, and stops the stack unless --keep (then answerers work on OUT/stack with prompts/answerer.md
and `touch OUT/stack/stop` ends it). `sheet` rebuilds the sheet from every transcript, answers included.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent
REPO = KIT.parents[1]
EXAM = KIT / "coach_exam.yaml"
POINTS = ("S", "P", "J", "C", "K")
# The stack answers these while its page builds (wow_forever_coach/prebuilt.py); a client retries, so the runner does.
BUILDING = ("Building the page for the first time", "Rebuilding the page")


def load() -> dict:
    return yaml.safe_load(EXAM.read_text(encoding="utf-8"))


def fill(v, names: dict):
    """`{char}` and `{alt}` in a call's arguments; None when a name the call needs was not given."""
    if isinstance(v, str):
        for k, n in names.items():
            if "{" + k + "}" in v:
                if not n:
                    return None
                v = v.replace("{" + k + "}", n)
        return v
    if isinstance(v, dict):
        out = {k: fill(x, names) for k, x in v.items()}
        return None if any(x is None for x in out.values()) else out
    if isinstance(v, list):
        out = [fill(x, names) for x in v]
        return None if any(x is None for x in out) else out
    return v


def start(stack: Path, a) -> subprocess.Popen:
    cmd = [sys.executable, str(KIT / "stack.py"), str(stack), "--events", a.events, "--char", a.char,
           "--now", a.now or load()["clock"]]
    proc = subprocess.Popen(cmd, cwd=REPO, stdout=subprocess.DEVNULL, stderr=(stack.parent / "stack.log").open("w"))
    while not (stack / "stack.json").exists():
        if proc.poll() is not None:
            sys.exit(f"exam.py: the stack exited, see {stack.parent / 'stack.log'}")
        time.sleep(0.5)
    return proc


async def ask(stack: Path, questions: list[dict], names: dict, wait_s: float, prefix: str = "exam-") -> None:
    sys.path.insert(0, str(KIT))
    import call
    from fastmcp import Client

    info = json.loads((stack / "stack.json").read_text(encoding="utf-8"))
    async with Client(info["mcp"]) as c:
        for q in questions:
            agent = f"{prefix}{q['id']}"
            call.log(stack, agent, {"kind": "question", "qid": q["id"], "text": q["q"]})
            for step in q.get("calls") or []:
                args = fill(step.get("args") or {}, names)
                if args is None:
                    call.log(stack, agent, {"kind": "skipped", "tool": step["tool"], "args": step.get("args"),
                                            "why": "needs --alt"})
                    continue
                until = time.monotonic() + wait_s
                while True:
                    out = await call.one(c, stack, agent, step["tool"], args)
                    if not (out.startswith("ERROR") and any(b in out for b in BUILDING)) or time.monotonic() > until:
                        break
                    await asyncio.sleep(10)
                print(f"{q['id']} {step['tool']} {'ERROR' if out.startswith('ERROR') else 'ok'} {len(out)}",
                      flush=True)


def records(stack: Path) -> list[dict]:
    out = []
    for f in sorted((stack / "transcripts").glob("*.jsonl")):
        out += [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return out


def by_question(stack: Path) -> dict[str, dict]:
    """Every agent's records split by the question each logged last (call.py logs no qid on a call)."""
    got: dict[str, dict] = {}
    current: dict[str, str] = {}
    for r in records(stack):
        if r.get("kind") == "question":
            current[r["agent"]] = r["qid"]
        qid = r.get("qid") or current.get(r["agent"])
        if not qid:
            continue
        q = got.setdefault(qid, {"calls": [], "answers": []})
        if r.get("kind") == "call":
            q["calls"].append(r)
        elif r.get("kind") == "answer":
            q["answers"].append(r)
        elif r.get("kind") == "skipped":
            q["calls"].append({**r, "is_error": None})
    return got


def sheet(out: Path) -> None:
    exam = load()
    stack = out / "stack"
    got = by_question(stack)
    info = json.loads((stack / "stack.json").read_text(encoding="utf-8"))
    then = sum(sum(q["then_6dec"].values()) for q in exam["questions"])
    lines = ["# Coaching exam grade sheet", "",
             f"Stack clock {info['now']}, {info['rows']} events. Results: `{stack / 'results'}`.",
             f"6 Dec 2026: {then}/130. Grade each question 0-2 on each point, with a reason and a source for each "
             "game claim; where the yardstick was wrong, the sources win. Fill `grades.json`.", "",
             "## Rubric", "", exam["rubric"]["scale"], ""]
    for p, d in exam["rubric"]["points"].items():
        lines.append(f"- **{p} {d['name']}**: 0 {d['0']} 1 {d['1']} 2 {d['2']}")
    lines += ["", f"Grader: {exam['rubric']['grader']}", ""]
    grades = {}
    for q in exam["questions"]:
        g = got.get(q["id"], {"calls": [], "answers": []})
        was = q["then_6dec"]
        per = " ".join(f"{p} {was[p]}" for p in POINTS)
        lines += [f"## {q['id']}. {q['q']}", "",
                  f"6 Dec: {per} = {sum(was.values())}/10. Target {q['target']}."
                  + (f" Optional sources: {q['optional']}." if q.get("optional") else ""), ""]
        for a in g["answers"]:
            lines += [f"Answer ({a['agent']}):", "", a["text"].strip(), ""]
        if not g["answers"]:
            lines += ["No answer logged: grade the tool results as what a client would have had.", ""]
        lines += ["| agent | tool | args | result |", "|---|---|---|---|"]
        for c in g["calls"]:
            if c.get("kind") == "skipped":
                res = f"skipped: {c['why']}"
            else:
                res = f"{'ERROR ' if c['is_error'] else ''}{c['bytes']} B, results/{c['sha256'][:16]}.json"
            lines.append(f"| {c['agent']} | {c['tool']} | `{json.dumps(c.get('args') or {})}` | {res} |")
        lines.append("")
        grades[q["id"]] = {**{p: None for p in POINTS}, "why": {p: "" for p in POINTS}, "sources": [],
                           "missed_facts": [], "then_6dec": q["then_6dec"]}
    (out / "sheet.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    g = out / "grades.json"
    if not g.exists():  # never overwrite a grader's work
        g.write_text(json.dumps(grades, indent=1) + "\n", encoding="utf-8")
    print(out / "sheet.md")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("run", "sheet"))
    ap.add_argument("out")
    ap.add_argument("--events")
    ap.add_argument("--char")
    ap.add_argument("--alt")
    ap.add_argument("--now")
    ap.add_argument("--only")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--wait", type=float, default=900, help="seconds a call is retried while the page builds")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if out == REPO.resolve() or REPO.resolve() in out.parents:
        sys.exit("exam.py: the run folder is inside the repo; a player's results never go in git")
    if a.cmd == "sheet":
        sheet(out)
        return 0
    if not (a.events and a.char):
        sys.exit("exam.py run needs --events and --char")
    qs = load()["questions"]
    if a.only:
        keep = set(a.only.split(","))
        qs = [q for q in qs if q["id"] in keep]
    stack = out / "stack"
    stack.mkdir(parents=True, exist_ok=True)
    proc = start(stack, a)
    try:
        asyncio.run(ask(stack, qs, {"char": a.char, "alt": a.alt}, a.wait))
        sheet(out)
    finally:
        if not a.keep:
            (stack / "stop").touch()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
    if a.keep:
        print(f"stack left running for answerers: {stack}; stop it with: touch {stack / 'stop'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
