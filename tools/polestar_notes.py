"""Polestar's guide notes at a pinned release: the prices and "from" skills
its profession guides no longer carry.

Polestar v0.4.4 (2026-11-30) regenerated its profession guides from route
files, and their step notes lost the text the exports read: a trainer
recipe's skill and price ("{spell:3866} (from 85, 2s 50c)"), a pattern's
vendor price ("teaches ... for 15s"), vendor goods' prices ("44 {item:2321}
(44s)"), a profession rank's price and character level. Re-checked on
v0.4.4.1 (2026-12-01, a code-only point release: its data files are byte for
byte v0.4.4's), every file of the release zip and of the source tree at the
tag: the trainer recipe prices and "from" skills and the rank prices are in
neither (Polestar builds them from a local ForeverTDB it never ships); each
rank's character level is in the release's Train steps (their `level` goal),
which tools/trainers/export.py reads first. The patterns' and vendor
goods' prices are in the release's Codex, which the craft export now reads
first (tools/polestar_codex.py), for every item a guide buys. A trainer
recipe's price is ForeverDB's (data/foreverdb/item-sources.json
`trainer_costs`, owner 2026-12-01): the pin's prices for them are dropped.
The craft and trainer exports read the rest from the compiled guide packs of
TAG (owner, 2026-11-30): the trainer recipes' "from" skills, the rank prices,
the levels the release's steps lack, and the few patterns and goods v0.4.4's
guides no longer buy. The pin can go when a Polestar release carries them
again, or another first source does.

Only the three compiled packs and the travel table dump.lua loads are fetched (raw.githubusercontent.com at the
tag), each checked against its SHA-256 below; nothing in them runs outside
tools/route_reference/dump.lua's empty environment.

    python3 tools/polestar_notes.py /tmp/notes      # -> /tmp/notes/polestar-notes-v0.4.3.1 (an addon tree)

Stdlib only.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

TAG = "v0.4.3.1"
COMMIT = "efccd3c027327537746819a6e60ec689ca2e6a71"
LABEL = f"Polestar {TAG} guide notes"
# What the pinned rank prices were made from: Polestar built them from ForeverTDB's release of 2026-10-14
# (trainer_spell), at this client build. A client build past it marks them "not re-checked since build N"
# (wowstats.trainers.unchecked), and tests/test_trainer_prices.py fails until whoever bumps the build decides.
BUILD = "1.60.1.71139"
UPSTREAM = "ForeverTDB forever-tdb-2026-10-14"
# Client builds past BUILD at which the 31 rank prices were looked for in a newer source and none had them, so
# they stay pinned at BUILD and keep reading "not re-checked since build BUILD". A build bump past the last one
# here fails tests/test_trainer_prices.py again, for the next look.
RECHECKED = {
    "1.60.1.71346": "2026-12-10: Polestar v0.4.4.2 ships no rank prices (its compiled guides, Codex and "
                    "forever-db 2026.11.2 data; only tools/lib/professions/specs.js's Classic rankCost, not "
                    "shipped), ForeverDB's Recipes.lua (data 2026-12-10, build 71346) prices recipes only, no "
                    "rank spell, and the client tables carry no trainer price. None verified: none moved.",
    "1.60.1.71427": "2026-12-15: Polestar v0.5.0.2 ships no rank prices: its Codex profession record holds each "
                    "rank's minSkill, cap and trainers only, and its compiled Guides.lua has no rank price; only "
                    "the source-tree headers of seven .guide files (not shipped) say 'Expert from level 20 "
                    "(50s)' for Alchemy, Blacksmithing, Leatherworking and Tailoring, the pinned price. "
                    "ForeverDB's Recipes.lua (data 2026-12-15.5390b00d, build 71346) has none of the 48 rank "
                    "spells in recipes or recipeInfo (475 trainer costs, recipes only). The 71427 client tables "
                    "have no Trainer or TrainerSpell table (wago.tools) and SkillLineAbility no cost column. "
                    "None verified: none moved.",
    "1.60.1.71542": "2026-12-19: Polestar v0.5.0.3 (Polestar, Codex, Guides and the forever-professions pack) "
                    "ships no rank price field (no rankCost or price per rank anywhere). ForeverDB 0.91.1's "
                    "Recipes.lua (build 71346) has no rank spell: its only Journeyman and Expert rows are the "
                    "camp's campfire recipes. The 71542 hotfix cache carries recipe reagents only, no trainer "
                    "price. None verified: none moved.",
}
FILES = {
    "addon/Polestar_Guides/Guides.lua": "e2de421e9f11c334f085e615c1b73b5e89831266fe38656f912bd9525ee922d4",
    "addon/Polestar_Guides_Alliance/Guides.lua": "da1a849d5b87790c9d4f56ad9f86cf13cc6cde03bebfad0602c631c7626f65ed",
    "addon/Polestar_Guides_Horde/Guides.lua": "729a5f994cceba85e718704d39741f022b477973b6d6c31999ff198e380806c3",
    # dump.lua's guides mode loads it too (the travel table its guides name).
    "addon/Polestar/Nav/TravelData.lua": "e6f99b71a149eb36717240b31dbce247ac4d6095bb297f260f5dcf522eb2b08c",
}
URL = "https://raw.githubusercontent.com/fitzforge/polestar/{commit}/{path}"
WHY = ("Polestar v0.4.4's regenerated profession guides (and v0.4.4.1's, re-checked 2026-12-01) no longer carry "
       "the trainer recipes' \"from\" skills, the rank prices, or the levels the release's steps lack, "
       "and its Codex prices only "
       "the patterns and goods the guides still buy (the trainer recipes' prices are ForeverDB's): these come from "
       f"{TAG}'s guide notes (tools/polestar_notes.py), until a Polestar release or another first source "
       "carries them again.")


def fetch(work: Path) -> Path:
    """A checkout-shaped tree with the pinned packs (`<dir>/addon/...`), fetched once."""
    out = Path(work) / f"polestar-notes-{TAG}"
    for rel, sha in FILES.items():
        p = out / rel
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha:
            continue
        req = urllib.request.Request(URL.format(commit=COMMIT, path=rel), headers={"User-Agent": "wow-mcp data export"})
        with urllib.request.urlopen(req, timeout=300) as r:
            body = r.read(64 << 20)
        if hashlib.sha256(body).hexdigest() != sha:
            raise SystemExit(f"{rel} at {TAG} doesn't match its SHA-256: nothing written")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    return out


if __name__ == "__main__":
    print(fetch(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
