"""tools/gear_reference/dump.lua on Polestar v0.5.0's layout: the data addon registers packed text chunks
(RegisterChunks, RegisterLevelingChunks: a flat { lo, hi, text, ... }, one "<id>\\t<entry>" line each) and the
class rules sit in Gear/Gear.lua (Weights.lua went with the built-in weights). The real files are checked
end to end by route-reference.yml's rebuild; this pins the dump's own reading of that shape."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

DUMP = Path(__file__).resolve().parents[2] / "tools/gear_reference/dump.lua"

# A stand-in for Polestar's ItemDB.lua with v0.5.0's registration API: it keeps what it is given and
# answers Get/Sources/Quest from the chunk text, as the addon's own reader does.
ITEMDB = r'''
local ADDON, ns = ...
local DB = {}
ns.ItemDB = DB
local items, lev = {}, nil
local function find(c, id)
	for i = 3, #c, 3 do
		local v = c[i]:match("\n" .. id .. "\t([^\n]*)")
		if v then return v end
	end
end
function DB.RegisterChunks(m, list) items[#items + 1] = list end
function DB.RegisterLevelingChunks(m, data) lev = data end
function DB.Get(id)
	for i = #items, 1, -1 do
		local s = find(items[i], id)
		if s then return { inv = tonumber(s:match("^(%d+)")), ilvl = 1 } end
	end
end
function DB.Sources(id) local s = lev and find(lev.src, id) return s and { { kind = s } } end
function DB.Quest(id) local s = lev and find(lev.quests, id) return s and { name = s } end
'''

ITEMS = '''local DB = Polestar and Polestar.ItemDB
if not (DB and DB.RegisterChunks) then return end
DB.RegisterChunks({ schema = 1, build = "1.15.9.70576", count = 2 }, {
25, 2092, [[

25\t13
2092\t21
]],
})
'''

FOREVER = '''local DB = Polestar and Polestar.ItemDB
if not (DB and DB.RegisterChunks and DB.RegisterLevelingChunks) then return end
DB.RegisterChunks(nil, {
40, 40, [[

40\t5
]],
})
DB.RegisterLevelingChunks({ source = "Codex", version = "1.60.1.70888", items = 1, quests = 1 }, {
professions = { "Alchemy" },
names = {
60, 60, [[

60\tLayered Tunic
]],
},
src = {
60, 60, [[

60\tquest
]],
},
quests = {
7, 7, [[

7\tKobold Camp Cleanup
]],
},
npcs = {
1934, 1934, [[

1934\tTirisfal Farmer
]],
},
zones = {
1, 3, [[

1\tDun Morogh
3\tBadlands
]],
},
})
'''

GEAR = '''local ADDON, ns = ...
local Gear = ns.Gear or {}
ns.Gear = Gear
ns.RegisterDefaults("gear", { minUpgrade = 0 })
Gear.CLASSES = { DRUID = { bit = 1024, specs = { { key = "feral", label = "Feral" } } } }
Gear.PROFICIENCY = { DRUID = { armor = 2, relic = 8 } }
'''


def test_the_gear_dump_reads_v050_chunks_and_gear_lua(tmp_path):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("no Lua")
    for rel, text in {"Polestar/Gear/ItemDB.lua": ITEMDB, "Polestar/Gear/Gear.lua": GEAR,
                      "Polestar_ItemDB/Items.lua": ITEMS, "Polestar_ItemDB/Forever.lua": FOREVER}.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    r = subprocess.run([lua, str(DUMP), str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert sorted(d["items"]) == ["2092", "25", "40"] and d["items"]["40"]["inv"] == 5
    assert d["meta"] == [{"build": "1.15.9.70576", "count": 2, "schema": 1}]
    assert d["leveling"]["version"] == "1.60.1.70888"
    assert d["names"] == {"60": "Layered Tunic"} and d["npcs"] == {"1934": "Tirisfal Farmer"}
    assert d["zones"] == {"1": "Dun Morogh", "3": "Badlands"}
    assert d["sources"] == {"60": [{"kind": "quest"}]} and d["quests"]["7"]["name"] == "Kobold Camp Cleanup"
    assert d["gear"]["CLASSES"]["DRUID"]["bit"] == 1024 and d["gear"]["PROFICIENCY"]["DRUID"]["armor"] == 2
