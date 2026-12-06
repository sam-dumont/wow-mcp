"""Writes data/wowhead-drops.json: the boss and drop chance Wowhead's
Forever database gives for each item ForeverDB.net only saw drop, for the
gear advice (wowstats.gear) to put over ForeverDB's sighting.

Why: ForeverDB's observed loot (label `s`) is a count of looted kills, often
12 to 30 of them, and in Forever's new dungeons it credits loot to the wrong
boss (Fang of Magmatus to Infurnus, Meathook Slicer to The Butcher,
Mograine's Might to Whitemane, whose kill ends the shared encounter). In the
KB's authority order (docs/kb.md: client data, official, datamined, guide,
observed) Wowhead's datamined "Dropped by" wins over an observation, so the
gear advice names Wowhead's boss and rate and keeps ForeverDB's sighting,
with its kills, next to it when the two differ.

The source is Wowhead's public tooltip endpoint for the Forever database,
https://nether.wowhead.com/forever/tooltip/item/<id> (JSON, made for
embedding; the host has no robots.txt), one request per item, spaced out.
Only two facts per item are kept: the "Dropped by" name (when it names one
creature) and the "Drop Chance" percent. Items asked: every gear item
ForeverDB lists with an observed boss drop (data/foreverdb/item-sources.json).

    uv run python tools/wowhead_drops/export.py            # fetch, write
    uv run python tools/wowhead_drops/export.py --check    # offline: the committed file

Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "data" / "foreverdb" / "item-sources.json"
OUT = ROOT / "data" / "wowhead-drops.json"
URL = "https://nether.wowhead.com/forever/tooltip/item/{}"
UA = "Mozilla/5.0 (compatible; wow-stats export)"
DROPPED = re.compile(r'whtt-droppedby[^>]*>\s*Dropped by:\s*([^<]+)<')
CHANCE = re.compile(r'whtt-dropchance[^>]*>\s*Drop Chance:\s*([\d.]+)%')
# "Dropped by: 12 NPCs" names no one creature.
MANY = re.compile(r"^\d+\s+NPCs?$")


def wanted(sources: dict) -> list[str]:
    """Items ForeverDB only knows from observed boss drops (label s)."""
    return sorted((iid for iid, e in (sources.get("items") or {}).items()
                   if any(s.get("kind") == "drop" and s.get("label") == "s" and s.get("boss")
                          for s in e.get("sources") or [])), key=int)


def parse(tooltip: str) -> dict | None:
    """A tooltip's HTML -> {"boss", "pct"} or None when it names no one boss."""
    m = DROPPED.search(tooltip or "")
    if not m:
        return None
    boss = html.unescape(m.group(1)).strip()
    if not boss or MANY.match(boss):
        return None
    c = CHANCE.search(tooltip)
    return {"boss": boss, **({"pct": float(c.group(1))} if c else {})}


def fetch(iid: str) -> dict | None:
    req = urllib.request.Request(URL.format(iid), headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(5 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError, ValueError):
            time.sleep(5 * (attempt + 1))
    raise SystemExit(f"{URL.format(iid)}: no answer after 3 tries")


def check(doc: dict) -> list[str]:
    bad = []
    if doc.get("schema") != 1:
        bad.append("schema isn't 1")
    for iid, row in (doc.get("items") or {}).items():
        if not iid.isdigit() or not isinstance(row.get("boss"), str) or not row["boss"]:
            bad.append(f"item {iid}: no boss")
        if "pct" in row and not 0 < row["pct"] <= 100:
            bad.append(f"item {iid}: chance {row['pct']} out of range")
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="check the committed file, offline")
    ap.add_argument("--delay", type=float, default=0.3, help="seconds between requests")
    a = ap.parse_args(argv)
    if a.check:
        bad = check(json.loads(a.out.read_text(encoding="utf-8")))
        for b in bad:
            print(b, file=sys.stderr)
        return 1 if bad else 0
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    items: dict[str, dict] = {}
    ids = wanted(sources)
    for n, iid in enumerate(ids, 1):
        got = fetch(iid)
        row = parse((got or {}).get("tooltip") or "")
        if row:
            items[iid] = row
        if n % 100 == 0:
            print(f"{n}/{len(ids)}", file=sys.stderr)
        time.sleep(a.delay)
    doc = {"_notice": ["Drop facts from Wowhead's Forever database (https://www.wowhead.com/forever), "
                       "its public tooltip endpoint; game data (c) Blizzard Entertainment, used as facts."],
           "schema": 1,
           "source": {"via": "nether.wowhead.com/forever/tooltip/item", "fetched": dt.date.today().isoformat(),
                      "asked": len(ids), "foreverdb_data_version": (sources.get("source") or {}).get("data_version")},
           "items": items}
    bad = check(doc)
    if bad:
        raise SystemExit("\n".join(bad))
    a.out.write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    print(f"{a.out}: {len(items)} of {len(ids)} items name one boss")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
