"""KB rows held back because their subject stopped resolving (owner,
2026-12-10: "land what passes, quarantine what fails").

A research fact or note, or a balance rule, names its subject by a typed id
(`quest:7848`) that has to resolve against the client tables and the data
the exports wrote (wowstats.kbrows.subject_info, wowstats.balance.subject_info).
When an upstream release drops that id (forever-db 2026.12.1 removed
Attunement to the Core, 7848, and the Classic copies of Saving the Best for
Last and An Earnest Proposition that Forever replaced with its own), the
row no longer passes the schema, and before this file the whole update was
refused for it (#757, #758).

Now the row moves to data/kb/quarantine.json, whole, with its group, the
day it stopped resolving and why. Nothing serves that file: the MCP, the
guides and kb_search read the lanes only. A held row whose subject resolves
again (a release brings the quest back) goes back to its lane on the next
run, unchanged. The refresh's issue lists what is held, for a person to
rewrite on the replacing subject or drop (tools/kb/watch.py
quarantine_issue). The gates check that every held row was on main as it is
(moved, never written here) and still doesn't resolve (tools/kb/gates.py
quarantine_gate).

    uv run python tools/kb/quarantine.py                       # hold and restore, in data/kb
    uv run python tools/kb/quarantine.py --summary out.md --base origin/main   # what moved, for the PR text
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

KB = ROOT / "data" / "kb"
NAME = "quarantine.json"
ABOUT = ("KB rows held back: their subject stopped resolving against the client tables and the exported data "
         "(an upstream release dropped the id). Nothing serves this file. tools/kb/quarantine.py moves a row here "
         "whole, with its group, and back to its lane once its subject resolves again; a person rewrites a held "
         "row on the subject that replaced it, or drops it.")
# (file under data/kb, its row lists): research lanes are research/*.json.
BALANCE_FILES = ("balance.json", "balance-history.json")
RESEARCH_FILES = ("research-history.json",)
KEYS = {"facts", "notes", "records"}


def resolver(name: str):
    """The function that resolves a subject for rows of the file `name`: None when the subject doesn't."""
    if name in BALANCE_FILES:
        from wowstats import balance

        return balance.subject_info
    from wowstats import kbrows

    return kbrows.subject_info


def subjects(row: dict) -> list[str]:
    return [s for s in [row.get("subject"), *(row.get("also") or [])] if s]


def unresolved(name: str, row: dict) -> list[str]:
    """The subjects of `row` (in file `name`) that don't resolve."""
    info = resolver(name)
    return [s for s in subjects(row) if info(str(s)) is None]


def files(kb_dir: Path) -> dict[str, Path]:
    out = {f"research/{p.name}": p for p in sorted((kb_dir / "research").glob("*.json"))}
    for n in RESEARCH_FILES + BALANCE_FILES:
        if (kb_dir / n).exists():
            out[n] = kb_dir / n
    return out


def load(kb_dir: Path = KB) -> dict:
    p = kb_dir / NAME
    doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {"about": ABOUT, "rows": [e for e in doc.get("rows") or [] if isinstance(e, dict)]}


def dumps(doc: dict) -> str:
    import lifecycle  # tools/kb, beside this file

    return lifecycle.dumps(doc) + "\n"


def run(kb_dir: Path = KB, today: str | None = None) -> dict:
    """Hold every row whose subject doesn't resolve, restore every held row whose subject does. Writes the
    files that changed; returns {"held": [entries moved now], "restored": [...], "kept": [...]}."""
    day = today or datetime.now(UTC).date().isoformat()
    paths = files(kb_dir)
    docs = {n: json.loads(p.read_text(encoding="utf-8")) for n, p in paths.items()}
    q = load(kb_dir)
    changed: set[str] = set()
    held, restored, kept = [], [], []
    # Back first: a row that resolves again returns to its lane as it was.
    for e in q["rows"]:
        name, key, row = e.get("file"), e.get("key"), e.get("row")
        doc = docs.get(name)
        if doc is None or key not in KEYS or not isinstance(row, dict) or unresolved(name, row):
            kept.append(e)
            continue
        doc.setdefault(key, []).append(row)
        if e.get("group") and isinstance(doc.get("groups"), dict):
            doc["groups"].setdefault(row.get("statement"), e["group"])
        changed.add(name)
        restored.append(e)
    for name, doc in docs.items():
        for key in sorted(KEYS):
            rows = doc.get(key)
            if not isinstance(rows, list):
                continue
            stay = []
            for r in rows:
                bad = unresolved(name, r) if isinstance(r, dict) else []
                if not bad:
                    stay.append(r)
                    continue
                groups = doc.get("groups") if isinstance(doc.get("groups"), dict) else {}
                e = {"file": name, "key": key, "id": r.get("id"), "since": day,
                     "why": "subject " + ", ".join(repr(s) for s in bad) + " doesn't resolve against the client "
                            "tables or the exported data",
                     "row": r, **({"group": groups[r["statement"]]} if r.get("statement") in groups else {})}
                held.append(e)
                changed.add(name)
            doc[key] = stay
    for name in changed:
        text = dumps(docs[name])
        if paths[name].read_text(encoding="utf-8") != text:
            paths[name].write_text(text, encoding="utf-8")
    rows = sorted(kept + held, key=lambda e: (str(e.get("file")), str(e.get("id"))))
    p = kb_dir / NAME
    if rows or p.exists():
        doc = {"about": ABOUT, "rows": rows}
        if not p.exists() or p.read_text(encoding="utf-8") != dumps(doc):
            p.write_text(dumps(doc), encoding="utf-8")
    return {"held": held, "restored": restored, "kept": kept}


def line(e: dict) -> str:
    row = e.get("row") or {}
    what = row.get("effect") or row.get("text") or ""
    what = " ".join(str(what).split())[:120].replace("@", "")
    return f"`{e.get('file')}` {e.get('key')} `{e.get('id')}` (since {e.get('since')}): {e.get('why')}. {what}"


def summary(kb_dir: Path, base: str | None) -> str:
    """Markdown for the PR: the rows this change holds or restores against `base`, and how many stay held."""
    now = {e.get("id"): e for e in load(kb_dir)["rows"]}
    was: dict = {}
    if base:
        r = subprocess.run(["git", "-C", str(ROOT), "show", f"{base}:data/kb/{NAME}"], capture_output=True,
                           text=True)
        if r.returncode == 0:
            was = {e.get("id"): e for e in json.loads(r.stdout).get("rows") or [] if isinstance(e, dict)}
    new = [e for i, e in now.items() if i not in was]
    back = [e for i, e in was.items() if i not in now]
    if not new and not back:
        return ""
    out = ["", "## KB rows held back (`data/kb/quarantine.json`)", ""]
    if new:
        out += [f"Held now: their subject stopped resolving, so they are no longer served ({len(new)}):", ""]
        out += [f"- {line(e)}" for e in new] + [""]
    if back:
        out += [f"Back in their lane, their subject resolves again ({len(back)}):", ""]
        out += [f"- {line(e)}" for e in back] + [""]
    out.append(f"Held in all: {len(now)}. A person rewrites a held row on the subject that replaced it, or drops "
               "it (the issue \"KB rows held back\" lists them).")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--kb", type=Path, default=KB)
    ap.add_argument("--summary", help="write the PR text of what moved against --base here, and change nothing")
    ap.add_argument("--base", help="--summary: the git ref the run started from")
    a = ap.parse_args(argv)
    if a.summary:
        Path(a.summary).write_text(summary(a.kb, a.base), encoding="utf-8")
        return 0
    got = run(a.kb)
    for e in got["held"]:
        print(f"held: {line(e)}", file=sys.stderr)
    for e in got["restored"]:
        print(f"restored: {e.get('file')} {e.get('id')}", file=sys.stderr)
    print(json.dumps({k: len(v) for k, v in got.items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
