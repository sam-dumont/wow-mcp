"""Export the Merchant's Favor offers of craft patterns, the standing each asks where ForeverDB gives one,
and the Waylaid Crates that earn Favor and reputation.

    uv run python tools/craft_reference/favor.py /path/to/ForeverDB

ForeverDB's addon data (`Data/Favor.lua`, GPL-3.0 with its notice line): the vendors, what each sells and for
how much (players' data, recorded at the vendor), the side's reputation (`rep`), the standing an offer needs
(`rank`) and the Waylaid Crates with the bundles that fill each one (the Forever client, per the file's
header). The client's ItemSparse gates none of the patterns (1.60.1.71309: of the Favor goods only the two
tabards, Exalted, and the Advertising License Application, Honored), nor does ForeverDB (its `rank` holds
those same items; its item pages give the Favor price alone), so a pattern's standing is "not known". The
reputation per writ or crate isn't in ForeverDB's data either. Blizzard's hotfix for the dungeon drops is
kept with its quote (`turn_ins`).

The runtime also uses the older, individually reviewed observations in learning.json.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "foreverdb_sources"))
import lua  # noqa: E402

HOTFIXES = "https://worldofwarcraft.blizzard.com/en-gb/news/24315281"
FACTION_NAMES = {2586: "Azeroth Commerce Authority", 2587: "Durotar Supply and Logistics"}
# Further reading only (no values copied): a guide that lists standings per recipe.
FURTHER = "https://www.wow-professions.com/forever/merchants-favor-durotar-supply-azeroth-commerce"
TURN_INS = {
    "crate": {"source": "ForeverDB addon Favor.lua", "kind": "foreverdb",
              "quote": "Hand the sealed crate to your faction's trade representative: For Merchant's Favor and "
                       "reputation with %s."},
    "dungeon_drops": {"since": "2026-11-09", "source": HOTFIXES, "kind": "official",
                      "quote": "Fixed a bug that prevented Waylaid Crates and Craftsman's Writs from dropping inside "
                               "dungeons."},
}
RANKS = ("Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted")


def export(addon: Path) -> dict:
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
    crates = [{"item": c[0], "level": c[1], "bundles": [list(b) for b in zip(c[2][::2], c[2][1::2], strict=True)]}
              for c in favor["crates"]]
    rank = {str(item): RANKS[r] for item, r in sorted((favor.get("rank") or {}).items())}
    side = {"A": "Alliance", "H": "Horde"}
    return {"_notice": [comments[0], "Data from ForeverDB.net (https://foreverdb.net)"],
            "version": meta["version"], "build": meta["build"], "sha256": digest,
            "source": f"https://foreverdb.net/downloads/addon-data/Favor.lua?v={digest[:10]}", "vendors": vendors,
            "factions": {side[k]: {"id": v, "name": FACTION_NAMES[v]} for k, v in sorted(favor["rep"].items())},
            "standings": {"source": "ForeverDB addon Favor.lua rank", "kind": "foreverdb",
                          "note": "The standing ForeverDB gives per offered item; a pattern missing here: not known "
                                  "(the client gates none). Further reading, no values copied: " + FURTHER,
                          "further_reading": FURTHER, "items": rank},
            "crates": {"source": "ForeverDB's addon data (the Forever client's items)",
                       "note": "Fill a crate with any one of its bundles [item, count]. The Favor and reputation per "
                               "crate aren't in ForeverDB's data.", "items": crates},
            "turn_ins": TURN_INS}


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from wow_forever_coach.kb import api

    api.put_document("professions/favor.json", export(Path(sys.argv[1])))
