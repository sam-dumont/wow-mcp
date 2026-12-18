"""The class trainer's own prices, from ForeverDB (owner, 2026-11-30, on
Classic's table standing in for Forever's prices: "we need to find that").

Meaning, from the addon's TrainerMap.lua (0.55): ForeverDB_DB.trainerPrices
.class[<CLASS>][<spell ID>] is the copper the trainer's window asked for that
spell the last time it listed it, the character's reputation discount
included; one table per account and class. `prof` is keyed by name and the
window's status, `learn` by character: neither is read, nor the older
`trainers` table, nor anything of the armory.

Everything here is made up: invented names, no real realm.
"""

import contextlib
import io
import json
import os

from wow_forever_coach import ingest

CHAR, ALT, OTHER = "Testpriest-Fixture", "Testmage-Fixture", "Testrogue-Fixture"
LUA = """ForeverDB_DB = {
["trainerPrices"] = {
  ["class"] = {
    ["PRIEST"] = {[8106] = 11700, [996] = 11700, [600] = 5040, [10957] = 0, [15265] = -1, ["Placeholder Spell"] = 900},
    ["MAGE"] = {[10] = 1800},
  },
  ["prof"] = {["Tailoring"] = {["Placeholder Shirt|available"] = 450}},
  ["learn"] = {["Secretalt-Fixture"] = {["Tailoring"] = {["n"] = 2, ["c"] = 900, ["at"] = 1795857000}}},
},
["trainers"] = {[376] = {["n"] = "Secret Trainer", ["seen"] = 1795857000,
  ["services"] = {["Placeholder Spell (available)"] = 777}}},
["armory"] = {["Player-0000-00000001"] = {["name"] = "Testpriest", ["guildRoster"] = {["Secretmate"] = 1}}},
}
"""


def account(tmp_path, text=LUA, mtime=1795857700):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    f = acct / "SavedVariables" / "ForeverDB.lua"
    f.write_text(text, encoding="utf-8")
    os.utime(f, (mtime, mtime))
    return acct


def run(shipper, acct, state, chars) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_trainer_prices(acct, chars, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_one_event_per_character_with_its_class_prices(shipper, tmp_path):
    chars = {CHAR: {"class": "PRIEST"}, ALT: {"class": "Mage"}, OTHER: {"class": "ROGUE"}, "Noclass-Fixture": {}}
    state: dict = {}
    mage, priest = run(shipper, account(tmp_path), state, chars)
    assert (priest["feed"], priest["kind"], priest["char"], priest["price_class"]) == (
        "wow-foreverdb", "trainer_prices", CHAR, "PRIEST")
    assert priest["_time"] == shipper.iso(1795857700)  # the file's own time, not the run's
    # Spell id and copper. A cost of 0 is one the addon could not read, never free: left out, as is a key
    # that is no spell id.
    assert priest["prices"] == [[600, 5040], [996, 11700], [8106, 11700]]
    assert (mage["char"], mage["prices"]) == (ALT, [[10, 1800]])  # a class with no table sends nothing
    for ev in (mage, priest):
        assert set(ev) <= shipper.EVENT_BASE | shipper.FDB_KEYS
        text = json.dumps(ev)
        for never in ("Secret", "Placeholder", "Tailoring", "777", "450", "guildRoster", "Player-0000"):
            assert never not in text
        assert ingest.screen(ev)["kind"] == "trainer_prices" and ev["source_id"].startswith("trainer_prices:")
    # The same table again sends nothing; a price that moved sends the character's table again.
    assert run(shipper, account(tmp_path), state, chars) == []
    [again] = run(shipper, account(tmp_path, LUA.replace("[600] = 5040", "[600] = 5320")), state, chars)
    assert again["char"] == CHAR and [600, 5320] in again["prices"]


def test_no_table_no_event(shipper, tmp_path):
    assert run(shipper, account(tmp_path, 'ForeverDB_DB = {["planCalib"] = {}}\n'), {}, {CHAR: {"class": "PRIEST"}}) == []
    assert run(shipper, tmp_path / "nowhere", {}, {CHAR: {"class": "PRIEST"}}) == []
