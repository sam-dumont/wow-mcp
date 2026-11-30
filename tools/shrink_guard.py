"""An export that lost rows says so, and fails, before it writes.

Polestar v0.4.4 regenerated its profession guides, and the craft export,
rerun on them, wrote its trainer, pattern-vendor and vendor tables empty
(100 rows) with exit 0: the notes it parsed were gone. Every export that
reads text it doesn't own counts the rows of its named tables against the
committed file and refuses a table that came out empty or lost more than
SHARE of its rows, naming the table and both counts. A person's answer is
explicit: another input (tools/polestar_notes.py) or `--allow-shrink
<table>` with the reason in the commit.

Stdlib only.
"""

from __future__ import annotations

import json
from pathlib import Path

SHARE = 0.2  # a fifth of a table's rows gone at once is never a release's normal churn here


def count(doc: dict, path: str) -> int:
    """Rows at a dotted path ("trainer", "professions.*.ranks"): a dict's or list's length, `*` summing
    over every key; a path ending at a field ("professions.*.ranks.*.price_copper") counts those set."""
    nodes = [doc]
    for part in path.split("."):
        nxt = []
        for n in nodes:
            if not isinstance(n, dict):
                continue
            nxt += list(n.values()) if part == "*" else ([n[part]] if part in n else [])
        nodes = nxt
    return sum(len(n) if isinstance(n, dict | list) else n is not None for n in nodes)


def shrunk(old: dict | None, new: dict, tables: list[str], allow: set[str] = frozenset(),
           share: float = SHARE) -> list[str]:
    """What lost rows between the committed doc and the new one, in words; [] when nothing did."""
    if not old:
        return []
    out = []
    for t in tables:
        if t in allow:
            continue
        a, b = count(old, t), count(new, t)
        if a and (b == 0 or b < a * (1 - share)):
            out.append(f"{t}: {a} rows in the committed file, {b} now")
    return out


def committed(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
