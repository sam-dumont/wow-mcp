"""Altoholic's worn gear and bags (owner, 2026-11-29: they replace
Syndicator's on the suggested list): DataStore_Inventory and
DataStore_Containers, read for the account's own characters only, the
newest of a character's two rows, never a guild's tables.

Made-up saves in the shapes the Forever client writes (DataStore
2026.10.14); every name, guild and id is invented.
"""

import contextlib
import io
import json

ROSTER = {"Testpriest-Fixture": {}, "Testhunter-Fixture": {}}
NEW, STALE = 1795300000, 1795100000

DATASTORE = """DataStore_CharacterIDs = {
["Set"] = {
["Default.Fixture Realm.Testpriest Fixture"] = 1,
["Default.Fixture Realm.Testhunter Fixture"] = 2,
["Default..Testpriest Fixture"] = 3,
["Default.Other Realm.Strangerfoo Elsewhere"] = 4,
},
}
"""
# id 3 is the priest's second key, no longer updated: its row is stale and
# lists another outfit. id 4 is not on the account's roster.
INVENTORY = f"""DataStore_Inventory_Characters = {{
[1] = {{
["lastUpdate"] = {NEW},
["Inventory"] = {{
[1] = "|cnIQ3:|Hitem:10001:1503:::::::33:1487::11:::::::|h[Fixture Circlet]|h|r",
[5] = 10002,
[16] = 10003,
}},
}},
[3] = {{
["lastUpdate"] = {STALE},
["Inventory"] = {{
[1] = 20001,
[5] = 20002,
}},
}},
[2] = {{
["lastUpdate"] = {NEW},
["Inventory"] = {{
[18] = 10010,
}},
}},
[4] = {{
["lastUpdate"] = {NEW},
["Inventory"] = {{
[1] = 30001,
}},
}},
}}
DataStore_Inventory_Guilds = {{
["Default.Fixture Realm.Made Up Guild"] = {{
["Members"] = {{
["Guildmatefoo"] = {{ [1] = 40001 }},
}},
}},
}}
"""


def slot(item_id: int, count: int, old: bool = False) -> int:
    """One DataStore container slot: the count in the low 16 bits, the item
    id above (before 10.2.013: 10 bits for the count)."""
    return (item_id << (10 if old else 16)) + count


CONTAINERS = f"""DataStore_Containers_Characters = {{
[1] = {{
["lastUpdate"] = {NEW},
["bankInfo"] = 3197074,
["Containers"] = {{
[0] = {{ ["items"] = {{ [1] = {slot(6948, 1)}, [2] = {slot(2589, 20)}, [3] = {slot(2589, 7)} }} }},
[2] = {{ ["items"] = {{ [4] = {slot(2592, 3, old=True)} }} }},
[5] = {{ ["items"] = {{ [1] = {slot(4338, 2)} }} }},
[-1] = {{ ["items"] = {{ [1] = {slot(5396, 1)} }} }},
[6] = {{ ["items"] = {{ [1] = {slot(2770, 15)} }} }},
[-5] = {{ ["items"] = {{ [1] = {slot(9999, 1)} }} }},
}},
}},
[3] = {{
["lastUpdate"] = {STALE},
["Containers"] = {{
[0] = {{ ["items"] = {{ [1] = {slot(1111, 1)} }} }},
}},
}},
[2] = {{
["lastUpdate"] = {NEW},
["Containers"] = {{
[0] = {{ ["items"] = {{ [1] = {slot(6948, 1)} }} }},
}},
}},
}}
DataStore_Containers_Guilds = {{
["Default.Fixture Realm.Made Up Guild"] = {{ ["Tabs"] = {{ [1] = {{ ["items"] = {{ [1] = {slot(8888, 5)} }} }} }} }},
}}
DataStore_Containers_Banks = {{ [1] = {{ [1] = {slot(7777, 1)} }} }}
"""


def account(tmp_path, inventory=INVENTORY, containers=CONTAINERS):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    sv = acct / "SavedVariables"
    sv.mkdir(parents=True)
    (sv / "DataStore.lua").write_text(DATASTORE)
    if inventory:
        (sv / "DataStore_Inventory.lua").write_text(inventory)
    if containers:
        (sv / "DataStore_Containers.lua").write_text(containers)
    return acct


def run(shipper, acct, state=None) -> list[dict]:
    out = shipper.Out(dry=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_altoholic_gear(acct, ROSTER, {} if state is None else state, out)
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_two_rows_for_one_character_the_newest_wins(shipper, tmp_path):
    """DataStore keeps a second, stale row for one character (one key with
    an empty realm): reading it would give the outfit of days ago (on one
    real archive, 39 of 111 versions against Syndicator, 111 of 111 with the
    newest)."""
    acct = account(tmp_path)
    worn = shipper.altoholic_worn(acct, shipper.ds_names(acct))
    assert [i["item_id"] for i in worn["Testpriest-Fixture"]["items"]] == [10001, 10002, 10003]
    assert worn["Testpriest-Fixture"]["at"] == NEW
    held = shipper.altoholic_held(acct, shipper.ds_names(acct))
    assert 1111 not in held["Testpriest-Fixture"]["bags"]
    # The same rule for every DataStore module (_ds_rows), whichever id comes last.
    rows = shipper._ds_rows(acct, "DataStore_Inventory.lua", "DataStore_Inventory_Characters", {3: "A", 1: "A"})
    assert rows["A"]["lastUpdate"] == NEW


def test_worn_items_in_the_gear_sheet_shape(shipper, tmp_path):
    acct = account(tmp_path)
    got = shipper.altoholic_worn(acct, shipper.ds_names(acct))["Testpriest-Fixture"]["items"]
    head, chest, main = got
    assert (head["slot"], head["slot_name"], head["name"], head["enchant_id"]) == (1, "Head", "Fixture Circlet", 1503)
    # An id alone is an item without an enchant: known none, 0.
    assert (chest["slot"], chest["slot_name"], chest["enchant_id"]) == (5, "Chest", 0)
    assert "bonus_ids" not in chest
    assert main["slot_name"] == "Main hand"


def test_bags_keyring_and_bank_decoded(shipper, tmp_path):
    acct = account(tmp_path)
    held = shipper.altoholic_held(acct, shipper.ds_names(acct))
    p = held["Testpriest-Fixture"]
    # Bags 0-5 and the keyring (bag -1 on Forever) with their counts summed
    # over stacks; an old 10-bit slot read as such; void storage (-5) never.
    assert p["bags_n"] == [[2589, 27], [2592, 3], [4338, 2], [5396, 1], [6948, 1]]
    assert p["bank_n"] == [[2770, 15]] and p["bank"] == [2770]
    # The hunter never opened the bank: unknown, never empty.
    assert held["Testhunter-Fixture"]["bank"] is None and held["Testhunter-Fixture"]["bank_n"] is None


def test_own_characters_only_never_a_guild(shipper, tmp_path):
    events = run(shipper, account(tmp_path))
    text = json.dumps(events)
    assert {e["char"] for e in events} == set(ROSTER)
    for never in ("Strangerfoo", "30001", "Guildmatefoo", "40001", "Made Up Guild", "8888", "7777", "9999"):
        assert never not in text, never
    gear = [e for e in events if e["feed"] == "wow-gear"]
    bags = [e for e in events if e["feed"] == "wow-bags"]
    assert len(gear) == 2 and len(bags) == 2
    assert all(e["source"] == "altoholic" for e in events)
    priest = next(e for e in gear if e["char"] == "Testpriest-Fixture")
    # The worn items alone: the professions and spec stay on Polestar's sheet.
    # (None is left out: no item level without Polestar's item tables; the
    # time is DataStore's lastUpdate, exact, so no at_basis.)
    assert set(priest) - set(shipper.EVENT_BASE) <= {"source", "at_basis", "items", "item_level"}
    assert "at_basis" not in priest and priest["_time"] == shipper.iso(NEW)
    hb = next(e for e in bags if e["char"] == "Testhunter-Fixture")
    assert "bank" not in hb and "bank_n" not in hb


def test_sent_once_until_it_changes(shipper, tmp_path):
    acct = account(tmp_path)
    state: dict = {}
    assert len(run(shipper, acct, state)) == 4
    assert run(shipper, acct, state) == []
    inv = (acct / "SavedVariables" / "DataStore_Inventory.lua")
    inv.write_text(inv.read_text().replace("[5] = 10002,", "[5] = 10004,"))
    again = run(shipper, acct, state)
    assert [(e["feed"], e["char"]) for e in again] == [("wow-gear", "Testpriest-Fixture")]


def test_without_the_files_nothing(shipper, tmp_path):
    assert run(shipper, account(tmp_path, inventory=None, containers=None)) == []


def test_its_gear_counts_as_worn_items_without_an_item_level():
    """Without Polestar's item tables the event has no item_level (Out drops
    None); the items arrived all the same (missing.GEAR_ITEMS)."""
    from wow_forever_coach import missing

    row = {"char": "Testpriest-Fixture", "feed": "wow-gear", "source": "altoholic", "n": "1"}
    assert missing.GEAR_ITEMS in missing.signals_of(row)
    assert missing.GEAR_ITEMS not in missing.signals_of({**row, "source": None})  # Polestar's professions only
