"""Export the Merchant's Favor offers of craft patterns, the standing each asks, and how Favor and the
standing are earned.

    uv run python tools/craft_reference/favor.py /path/to/ForeverDB [--guide saved-page.html]

Sources, by authority (the KB's order: client > official > datamined > guides > community):

- ForeverDB's addon data (`Data/Favor.lua`, GPL-3.0 with its notice line): the vendors, what each sells and
  for how much (players' data, recorded at the vendor), the side's reputation (`rep`), and the Waylaid
  Crates with the bundles that fill each one (the Forever client, per the file's header).
- The Forever client's ItemSparse (MinFactionID, MinReputation) gates none of these patterns (checked at
  1.60.1.71309: of the Favor goods it gates only the two tabards, Exalted, and the Advertising License
  Application, Honored); a vendor's reputation gate is the server's. So the standing per pattern comes from
  the one source that lists it: wow-professions.com's Merchant's Favor guide (a guide, read as facts: its
  recipe tables' Reputation column, joined by the recipe's spell id; an empty cell is "none listed").
  Its Cost column is checked against ForeverDB's recorded price: a mismatch stops the export.
- The turn-in rewards, each with its page and a verbatim quote (TURN_INS): the guide's numbers, Method's
  contradicting line, and Blizzard's hotfix for the dungeon drops.

The runtime also uses the older, individually reviewed observations in learning.json.
"""
import argparse
import hashlib
import json
import re
import sys
import urllib.request
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "foreverdb_sources"))
import lua  # noqa: E402

GUIDE = "https://www.wow-professions.com/forever/merchants-favor-durotar-supply-azeroth-commerce"
METHOD = "https://www.method.gg/wow-forever/how-to-get-waylaid-crates-and-merchants-favor-in-wow-forever"
HOTFIXES = "https://worldofwarcraft.blizzard.com/en-gb/news/24315281"
FACTION_NAMES = {2586: "Azeroth Commerce Authority", 2587: "Durotar Supply and Logistics"}
# How reputation and Favor are earned, each fact with its page and the page's own words.
TURN_INS = {
    "writs": {"rep": {"Journeyman": 75, "Expert": 125, "Artisan": 200}, "favor": 0,
              "per_day": "each distinct writ once", "source": GUIDE, "kind": "guide",
              "quote": "A Journeyman writ gives 75 reputation, an Expert writ 125 and an Artisan writ 200. You can do "
                       "each writ once a day , and as many different writs a day as you want."},
    "writs_no_favor": {"source": GUIDE, "kind": "guide", "quote": "Writs don't give Merchant's Favor."},
    "filled_crate": {"rep": 0, "source": GUIDE, "kind": "guide",
                     "quote": "Handing in Sealed crates doesn't give reputation."},
    "filled_crate_contradicted": {
        "rep": None, "source": METHOD, "kind": "guide", "date": "2026-11-03",
        "quote": "There are two primary rewards that you get for handing-in a filled Waylaid Crate: Merchant's Favor "
                 "(Currency) and Reputation"},
    "receipt": {"rep": 50, "favor_cost": 15, "needs": "Friendly", "source": GUIDE, "kind": "guide",
                "quote": "Forged Delivery Receipt 15 Friendly Turns an empty Waylaid Crate into 50 reputation"},
    "shipping_label": {"rep": 2000, "favor": 50, "once": True, "source": GUIDE, "kind": "guide",
                       "quote": "The first time you fill a crate or start a writ, you also get a Shipping Label . It "
                                "starts a quest to your camp, which gives 2,000 reputation and 50 Merchant's Favor."},
    "dungeon_drops": {"since": "2026-11-09", "source": HOTFIXES, "kind": "official",
                      "quote": "Fixed a bug that prevented Waylaid Crates and Craftsman's Writs from dropping inside "
                               "dungeons."},
}


class _Tables(HTMLParser):
    """Every table of a page: its heading and rows of (text, link targets) cells."""

    def __init__(self):
        super().__init__()
        self.tables, self.row, self.cell, self.head, self.in_head, self.links = [], None, None, "", False, []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append({"head": self.head.strip(), "rows": []})
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell, self.links = "", []
        elif tag in ("h2", "h3", "h4"):
            self.in_head, self.head = True, ""
        elif tag == "a" and self.cell is not None:
            self.links.append(dict(attrs).get("href") or "")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append((self.cell.strip(), " ".join(self.links)))
            self.cell = None
        elif tag == "tr" and self.row is not None and self.tables:
            self.tables[-1]["rows"].append(self.row)
            self.row = None
        elif tag in ("h2", "h3", "h4"):
            self.in_head = False

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data
        if self.in_head:
            self.head += data


def guide_facts(page: str, recipes: dict, offers: dict[int, set]) -> tuple[dict, dict]:
    """({pattern item: standing or None}, {crate item: Favor}) from the guide's tables, joined by spell id
    (the pattern teaches it: craft-reference `patterns`) and checked against ForeverDB's prices."""
    p = _Tables()
    p.feed(page)
    standings, crates = {}, {}
    for t in p.tables:
        head = [c[0] for c in t["rows"][0]] if t["rows"] else []
        if t["head"] == "Recipes by Profession":
            ri, ci, si = head.index("Recipe"), head.index("Cost"), head.index("Reputation")
            for row in t["rows"][1:]:
                spell = re.search(r"spell=(\d+)", row[ri][1])
                for item in recipes.get(int(spell.group(1)), []) if spell else []:
                    if item not in offers:
                        continue
                    cost = int(row[ci][0].replace(",", ""))
                    if cost not in offers[item]:
                        raise ValueError(f"{row[ri][0]}: the guide's {cost} isn't ForeverDB's {offers[item]}")
                    standings[item] = row[si][0] or None
        elif t["head"] == "Waylaid Crates and Rewards":
            for row in t["rows"][1:]:
                crate = re.search(r"item=(\d+)", row[0][1])
                favor = re.match(r"(\d+) Merchant's Favor", row[-1][0])
                if crate and favor:
                    crates[int(crate.group(1))] = int(favor.group(1))
    if len(standings) < len(offers) // 2 or not crates:
        raise ValueError(f"The guide's tables changed: {len(standings)} standings, {len(crates)} crates")
    return standings, crates


def export(addon: Path, page: str, read_on: str) -> dict:
    data = (addon / "Data" / "Favor.lua").read_bytes()
    fields, comments = lua.read(data.decode(), "Favor.lua")
    favor = fields["favor"]
    meta = lua.read((addon / "Data" / "Meta.lua").read_text())[0]["meta"]
    ref = json.loads((ROOT / "data/craft-reference.json").read_text())
    patterns = ref["patterns"]
    zones = json.loads((ROOT / "data/trainers-reference.json").read_text())["zones"]
    digest = hashlib.sha256(data).hexdigest()
    vendors, offered = [], {}
    for npc, items in sorted(favor["offers"].items()):
        offers = {item: cost for item, cost in zip(items[::2], items[1::2], strict=True) if str(item) in patterns}
        if offers:
            name, side, area, x, y, _ = favor["vendors"][npc]
            vendors.append({"npc": name, "npc_id": npc, "side": {"H": "Horde", "A": "Alliance"}[side],
                            "area": zones[str(area)], "x": x, "y": y, "offers": offers})
            for item, cost in offers.items():
                offered.setdefault(item, set()).add(cost)
    if not vendors or favor["cur"] != 3402:
        raise ValueError("Expected recorded pattern offers for Merchant's Favor (3402)")
    by_spell: dict[int, list[int]] = {}
    for item, (spell, _req) in patterns.items():
        by_spell.setdefault(int(spell), []).append(int(item))
    standings, crate_favor = guide_facts(page, by_spell, offered)
    crates = [{"item": c[0], "level": c[1], "bundles": [list(b) for b in zip(c[2][::2], c[2][1::2], strict=True)],
               "favor": crate_favor.get(c[0])} for c in favor["crates"]]
    side = {"A": "Alliance", "H": "Horde"}
    return {"_notice": [comments[0], "Data from ForeverDB.net (https://foreverdb.net)"],
            "version": meta["version"], "build": meta["build"], "sha256": digest,
            "source": f"https://foreverdb.net/downloads/addon-data/Favor.lua?v={digest[:10]}", "vendors": vendors,
            "factions": {side[k]: {"id": v, "name": FACTION_NAMES[v]} for k, v in sorted(favor["rep"].items())},
            "standings": {"source": GUIDE, "kind": "guide", "read": read_on,
                          "quote": "Many recipes also need reputation with the camp.",
                          "note": "The guide's Reputation column, joined by spell id; null: the guide lists none. "
                                  "An item missing here: no source gives its standing.",
                          "items": {str(k): standings[k] for k in sorted(standings)}},
            "crates": {"source": "ForeverDB's addon data (the Forever client's items); favor: " + GUIDE,
                       "note": "Fill a crate with any one of its bundles [item, count].", "items": crates},
            "turn_ins": TURN_INS}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("addon", type=Path)
    ap.add_argument("--guide", type=Path, help="a saved copy of the guide page (default: fetch it)")
    a = ap.parse_args()
    if a.guide:
        page = a.guide.read_text(encoding="utf-8")
    else:
        req = urllib.request.Request(GUIDE, headers={"User-Agent": "Mozilla/5.0 (compatible; wow-stats export)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            page = r.read().decode("utf-8")
    path = ROOT / "data/kb/professions/favor.json"
    doc = export(a.addon, page, datetime.now(UTC).date().isoformat())
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
