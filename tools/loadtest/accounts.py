"""N synthetic accounts for the load test, made from the docs demo roster
(tools/fixtures/generate.py demo_roster): every account gets a main and
`alts` other characters of the nine, each renamed so no two accounts share a
character name. Invented names only (syllables below), no real player.

Account i (1-based): sub `loadtest-<i:04d>`, slug `lt<i:04d>`. The friends
list the server reads (WOW_FRIENDS_FILE) is friends(n).
"""

from __future__ import annotations

import json
import sys
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "tools" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

# Made-up syllables: 24 x 24 = 576 first names, enough for 64 accounts of
# nine characters each, all distinct.
HEADS = ("Bra", "Cor", "Dra", "Fen", "Gor", "Hal", "Ith", "Jor", "Kel", "Lor", "Mar", "Nor",
         "Orl", "Pel", "Quo", "Ras", "Sel", "Tor", "Ul", "Vel", "Wyn", "Xan", "Yor", "Zel")
TAILS = ("bek", "dar", "dun", "fin", "gar", "hild", "ika", "jun", "kas", "lin", "mok", "nar",
         "orn", "pex", "ric", "sar", "tuk", "vax", "wen", "yra", "zik", "bric", "dolm", "thas")
MAX_ACCOUNTS = len(HEADS) * len(TAILS) // 9


def sub(i: int) -> str:
    return f"loadtest-{i:04d}"


def slug(i: int) -> str:
    return f"lt{i:04d}"


def friends(n: int) -> dict[str, str]:
    """WOW_FRIENDS_FILE for accounts 1..n."""
    return {sub(i): slug(i) for i in range(1, n + 1)}


@cache
def roster(end_day: str | None) -> tuple[list[dict], tuple[str, ...]]:
    """The demo roster's events and its nine character names, main first
    (the longest history)."""
    import generate

    rows = generate.demo_roster(end_day)
    counts: dict[str, int] = {}
    for r in rows:
        if r.get("char"):
            counts[r["char"]] = counts.get(r["char"], 0) + 1
    return rows, tuple(sorted(counts, key=lambda c: -counts[c]))


def names(i: int, chars: tuple[str, ...]) -> dict[str, str]:
    """Account i's rename map: each roster character to an invented name,
    surname kept."""
    out = {}
    for j, full in enumerate(chars):
        k = (i - 1) * len(chars) + j
        first = HEADS[k % len(HEADS)] + TAILS[(k // len(HEADS)) % len(TAILS)]
        out[full] = f"{first}-{full.split('-', 1)[1]}"
    return out


def account_lines(i: int, alts: int = 1, end_day: str | None = None, offset: int = 0) -> list[bytes]:
    """Account i's events as NDJSON lines: its main (roster character
    i - 1 + offset, mod 9, by history size, longest first) and `alts` more,
    renamed, plus the rows that belong to no character (setup). offset 4
    with alts 0 gives five accounts the five shortest histories (a quick run)."""
    if not 1 <= i <= MAX_ACCOUNTS:
        raise ValueError(f"account {i}: 1..{MAX_ACCOUNTS}")
    rows, chars = roster(end_day)
    pick = {chars[(i - 1 + offset + k) % len(chars)] for k in range(min(1 + alts, len(chars)))}
    rename = names(i, chars)
    out = []
    for r in rows:
        c = r.get("char")
        if c and c not in pick:
            continue
        line = json.dumps(r, separators=(",", ":"))
        for old, new in rename.items():
            if old in line:
                line = line.replace(old, new)
        out.append(line.encode())
    return out
