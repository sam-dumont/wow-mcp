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
# Appended, never first: an installed wow_forever_coach wins over the checkout's. In
# the staging pods the checkout is a /work tarball whose KB would have to be
# built from git (sam-dumont/wow-mcp#825); the image's package carries its own KB file.
for p in (ROOT, ROOT / "tools" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.append(str(p))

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
    import importlib

    # The installed wow_forever_coach, bound before generate puts the checkout first on sys.path.
    importlib.import_module("wow_forever_coach")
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


def first_names(i: int, n: int = 9) -> set[str]:
    """The invented first names account i's characters can have (names):
    an answer naming any other character is another account's."""
    return {HEADS[k % len(HEADS)] + TAILS[(k // len(HEADS)) % len(TAILS)] for k in range((i - 1) * n, i * n)}


# A long history (sam-dumont/wow-mcp#825): the Recorder and fight rows again, each copy 90 days
# older with its own source_id, as rebuild_perf.seed makes its fixture. The
# longest roster main (Nibbet, 48,929 events) with 15 histories is 703,150.
HISTORY_FEEDS = ("wow-fight", "wow-recorder")


def _older(t: str, days: int) -> str:
    from datetime import datetime, timedelta

    out = (datetime.fromisoformat(t.replace("Z", "+00:00")) - timedelta(days=days)).isoformat()
    return out.replace("+00:00", "Z") if t.endswith("Z") else out


def account_lines(i: int, alts: int = 1, end_day: str | None = None, offset: int = 0,
                  histories: int = 1) -> list[bytes]:
    """Account i's events as NDJSON lines: its main (roster character
    i - 1 + offset, mod 9, by history size, longest first) and `alts` more,
    renamed, plus the rows that belong to no character (setup). offset 4
    with alts 0 gives five accounts the five shortest histories (a quick run).
    histories > 1 puts histories - 1 older copies of the Recorder and fight
    rows first (HISTORY_FEEDS), so the last lines stay the newest."""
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
    if histories <= 1:
        return out
    older = []
    for k in range(histories - 1, 0, -1):
        for r in rows:
            c = r.get("char")
            if not c or c not in pick or r.get("feed") not in HISTORY_FEEDS or not r.get("source_id"):
                continue
            line = json.dumps(dict(r, _time=_older(r["_time"], k * 90), source_id=f"{r['source_id']}:history{k}"),
                              separators=(",", ":"))
            for old, new in rename.items():
                if old in line:
                    line = line.replace(old, new)
            older.append(line.encode())
    return older + out
