"""Writes data/class-prices-forever.json: what a class trainer asks for each
spell and rank on Forever, before any reputation discount.

Why a second file: data/class-reference.json's prices come from Polestar's
class training lists, which hold Classic's. Blizzard's launch notes (3 Nov
2026) changed every class's training costs on the server, and neither the
client's tables nor Polestar's data have them. On the owner's rows six ranks
priced 11g 60s by that table cost 6g 78s 97c (analyst A/B, 2026-11-30).

One source, a website's pages, used as facts: Method's "all class spells by
level" pages, one per class, where every card links the spell's Wowhead
Forever page (the spell id), its training level and its cost. Checked on
2026-11-30 against the game itself: the 83 priest ranks whose price the
ForeverDB addon saw at the owner's trainers are each 0.9 times Method's
price, to the copper (the character is Honored: 10% off), and the nine
classes' totals are 191 to 222 gold where Blizzard said 206 to 207 for
every class but Warlock.

Run by hand, never by the server and never by the daily rebuild: save the
nine pages with a generic client, then parse them here. The same pages give
the same bytes:

    mkdir /tmp/method && cd /tmp/method
    for c in warrior paladin hunter rogue priest shaman mage warlock druid; do
      curl -sSL -o $c.html https://www.method.gg/wow-forever/all-class-spells/$c; sleep 2; done
    uv run python tools/class_prices/export.py --pages /tmp/method --read 2026-11-30

Kept: a card with a spell id and a cost. Left out: what a quest, a tome or a
talent gives (no cost on the page).

Where Wowhead Forever's datamined trainer cost (its spell data's
`trainingcost`) differs from Method's, the datamined one is the price
(`datamined`, higher in the authority order than a guide's page) and
Method's is kept beside it. Listed by hand with the quote, as found:
Dire Bear Form, Method 1g, Wowhead Forever 1g 40s (demo validation,
2026-12-07; the Classic table says 1g, so Method's matches the old price).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "class-prices-forever.json"
URL = "https://www.method.gg/wow-forever/all-class-spells/{class}"
CLASSES = ("WARRIOR", "PALADIN", "HUNTER", "ROGUE", "PRIEST", "SHAMAN", "MAGE", "WARLOCK", "DRUID")
SECTION = re.compile(r'<section data-level="(\d+)"')
CARD = re.compile(r'class="class-skills-card[ "]')
SPELL = re.compile(r'wowhead\.com/forever/spell=(\d+)"')
COST = re.compile(r'class="class-skills-cost"[^>]*>(.*?)</div>', re.S)
COIN = re.compile(r'<span>\s*(\d+)\s*<img[^>]*alt="(gold|silver|copper)"')
COPPER = {"gold": 10000, "silver": 100, "copper": 1}
# {class: {spell id: {copper, url, quote}}}: Wowhead Forever's datamined trainer cost where it differs from Method's.
DATAMINED = {"DRUID": {"9634": {"copper": 14000, "url": "https://www.wowhead.com/forever/search?q=dire+bear+form",
                                "read": "2026-12-07",
                                "quote": '"id":9634,"level":40,"name":"Dire Bear Form",...,"trainingcost":14000'}}}


def parse(html: str) -> dict[int, int]:
    """{spell id: copper} of one class page: every card with a spell link and a cost."""
    out: dict[int, int] = {}
    parts = SECTION.split(html)
    for body in parts[2::2]:
        for card in CARD.split(body)[1:]:
            spell, cost = SPELL.search(card), COST.search(card)
            copper = sum(int(n) * COPPER[u] for n, u in COIN.findall(cost.group(1))) if cost else 0
            if spell and copper:
                out[int(spell.group(1))] = copper
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pages", required=True, type=Path, help="folder with <class>.html, saved from Method")
    ap.add_argument("--read", required=True, help="the day the pages were saved, YYYY-MM-DD")
    args = ap.parse_args()
    classes = {}
    for cls in CLASSES:
        prices = parse((args.pages / f"{cls.lower()}.html").read_text(encoding="utf-8", errors="replace"))
        if len(prices) < 80:
            raise SystemExit(f"{cls}: {len(prices)} priced spells on the page, the layout may have changed")
        classes[cls] = {str(k): prices[k] for k in sorted(prices)}
    doc = {"_source": {"site": "Method", "url": URL, "read": args.read, "scope": "forever",
                       "what": "class trainer price per spell id, copper, before a reputation discount",
                       "built_by": "tools/class_prices/export.py"},
           "classes": classes, "datamined": DATAMINED}
    OUT.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: " + ", ".join(f"{c} {len(v)}" for c, v in classes.items()))


if __name__ == "__main__":
    main()
