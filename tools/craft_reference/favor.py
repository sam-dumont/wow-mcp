"""Export the recorded Favor prices of craft patterns from an installed ForeverDB addon.

    python3 tools/craft_reference/favor.py /path/to/ForeverDB

The runtime also uses the older, individually reviewed observations in learning.json.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "foreverdb_sources"))
import lua  # noqa: E402


def export(addon: Path) -> dict:
    data = (addon / "Data" / "Favor.lua").read_bytes()
    fields, comments = lua.read(data.decode(), "Favor.lua")
    favor = fields["favor"]
    meta = lua.read((addon / "Data" / "Meta.lua").read_text())[0]["meta"]
    patterns = json.loads((ROOT / "data/craft-reference.json").read_text())["patterns"]
    zones = json.loads((ROOT / "data/trainers-reference.json").read_text())["zones"]
    digest = hashlib.sha256(data).hexdigest()
    vendors = []
    for npc, items in sorted(favor["offers"].items()):
        offers = {item: cost for item, cost in zip(items[::2], items[1::2], strict=True) if str(item) in patterns}
        if offers:
            name, side, area, x, y, _ = favor["vendors"][npc]
            vendors.append({"npc": name, "npc_id": npc, "side": {"H": "Horde", "A": "Alliance"}[side],
                            "area": zones[str(area)], "x": x, "y": y, "offers": offers})
    if not vendors or favor["cur"] != 3402:
        raise ValueError("Expected recorded pattern offers for Merchant's Favor (3402)")
    return {"_notice": [comments[0], "Data from ForeverDB.net (https://foreverdb.net)"],
            "version": meta["version"], "build": meta["build"], "sha256": digest,
            "source": f"https://foreverdb.net/downloads/addon-data/Favor.lua?v={digest[:10]}", "vendors": vendors}


if __name__ == "__main__":
    path = ROOT / "data/kb/professions/favor.json"
    path.write_text(json.dumps(export(Path(sys.argv[1])), indent=2, ensure_ascii=False) + "\n")
