"""Where the gold went, from the addons that already save it (owner,
2026-12-06: "sold vs bought plus a ledger of where the gold went").

Made-up SavedVariables in the shapes ForeverDB_Helper 1.11 (Journal.lua: the
journal's money `ledger`) and ForeverDB 0.86 (Market.lua: `myLedger`, the
auction house's mail) write. The house's realm and the private note must
never leave the shipper.
"""

import contextlib
import io
import json

from wow_forever_coach import ingest, otherplayers

HELPER = """ForeverDBHelperDB = {
["schema"] = 1,
["journal"] = {
["Testpriest-"] = {
["entries"] = {
{ ["k"] = "note", ["id"] = 1, ["t"] = 1795600100, ["text"] = "a private note" },
},
["ledger"] = {
{ ["id"] = 4, ["t"] = 1795600000, ["delta"] = 2500, ["before"] = 1000, ["after"] = 3500, ["k"] = "gold",
  ["lv"] = 34, ["where"] = "quest", ["sourceKnown"] = true },
{ ["id"] = 5, ["t"] = 1795600010, ["delta"] = -300, ["before"] = 3500, ["after"] = 3200, ["k"] = "gold",
  ["lv"] = 34, ["where"] = "vendor", ["sourceKnown"] = true },
{ ["id"] = 6, ["t"] = 1795600020, ["delta"] = 41, ["before"] = 3200, ["after"] = 3241, ["k"] = "gold",
  ["lv"] = 34, ["where"] = "other", ["sourceKnown"] = false },
{ ["id"] = 7, ["t"] = 1795600030, ["delta"] = 7, ["before"] = 3241, ["after"] = 3248, ["k"] = "gold",
  ["lv"] = 34, ["where"] = "somewhere new", ["sourceKnown"] = true },
},
},
},
}
"""

FOREVERDB = """ForeverDB_DB = {
["mkLedger"] = true,
["myLedger"] = {
{ ["t"] = 1795600500, ["type"] = "sale", ["item"] = 10051, ["name"] = "Red Mageweave Bag", ["q"] = 1,
  ["price"] = 40000, ["deposit"] = 600, ["cut"] = 2000, ["house"] = "Madeup Realm|A" },
{ ["t"] = 1795600600, ["type"] = "expired", ["item"] = 4306, ["name"] = "Silk Cloth", ["q"] = 20,
  ["price"] = 0, ["deposit"] = 0, ["cut"] = 0, ["house"] = "Madeup Realm|A" },
{ ["t"] = 1795600700, ["type"] = "secret", ["item"] = 1, ["name"] = "x", ["q"] = 1, ["price"] = 1 },
},
}
"""

ROSTER = {"Testpriest-Fixture": {"faction": "Alliance", "level": 40}, "Testhunter-Fixture": {"faction": "Alliance",
                                                                                              "level": 1}}


def account(tmp_path, foreverdb=FOREVERDB):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True)
    (acct / "SavedVariables" / "ForeverDB_Helper.lua").write_text(HELPER, encoding="utf-8")
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(foreverdb, encoding="utf-8")
    return acct


def run(shipper, acct, state) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_foreverdb_gold(acct, ROSTER, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_each_change_of_money_and_each_auction_mail(shipper, tmp_path):
    sent = run(shipper, account(tmp_path), {})
    moves = [e for e in sent if e["kind"] == "move"]
    auctions = [e for e in sent if e["kind"] == "auction"]
    assert [(e["delta_copper"], e["where"], e["source_known"]) for e in moves] == [
        (2500, "quest", True), (-300, "vendor", True), (41, "other", False), (7, "other", True)]
    # The chain holds: each change starts where the last ended.
    assert all(a["after_copper"] == b["before_copper"] for a, b in zip(moves, moves[1:], strict=False))
    assert {e["char"] for e in moves} == {"Testpriest-Fixture"}
    # An unknown outcome is left out; the account's ledger goes to the house's highest-level character.
    assert [(e["outcome"], e["item_name"], e["qty"]) for e in auctions] == [
        ("sale", "Red Mageweave Bag", 1), ("expired", "Silk Cloth", 20)]
    assert {e["char"] for e in auctions} == {"Testpriest-Fixture"}
    for e in sent:
        assert set(e) <= shipper.EVENT_BASE | shipper.GOLD_KEYS[e["kind"]]
        assert otherplayers.allowed(e) == e and ingest.screen(e)["feed"] == "wow-gold"
    assert "Madeup Realm" not in json.dumps(sent) and "private note" not in json.dumps(sent)


def test_sent_once_then_only_what_is_new(shipper, tmp_path):
    acct, state = account(tmp_path), {}
    assert len(run(shipper, acct, state)) == 6
    assert run(shipper, acct, state) == []
    (acct / "SavedVariables" / "ForeverDB_Helper.lua").write_text(HELPER.replace(
        '["sourceKnown"] = true },\n},', '["sourceKnown"] = true },\n{ ["id"] = 8, ["t"] = 1795600040, '
        '["delta"] = -9, ["before"] = 3248, ["after"] = 3239, ["k"] = "gold", ["where"] = "flight", '
        '["sourceKnown"] = true },\n},'), encoding="utf-8")
    assert [(e["delta_copper"], e["where"]) for e in run(shipper, acct, state)] == [(-9, "flight")]


def test_the_mail_ledger_off_sends_no_auction(shipper, tmp_path):
    sent = run(shipper, account(tmp_path, 'ForeverDB_DB = {\n["mkLedger"] = false,\n}\n'), {})
    assert sent and {e["kind"] for e in sent} == {"move"}


def test_ingest_drops_what_the_kind_does_not_carry():
    ev = {"_time": "2026-11-24T14:07:43.000Z", "feed": "wow-gold", "kind": "auction", "char": "Testpriest-Fixture",
          "source_id": "x", "outcome": "sale", "price_copper": 1, "buyer": "Strangerfoo", "house": "Madeup Realm|A"}
    kept = otherplayers.allowed(ev)
    assert "buyer" not in kept and "house" not in kept and kept["price_copper"] == 1


# The Helper keys a book "<first name>-<realm>" and kept the older "<first name>-" one: its rows
# are the character's too (2026-12-06: 989 rows of 24-26 Nov never sent).
OLD_BOOK = """["Testpriest-MadeupRealm"] = {
["ledger"] = {
{ ["id"] = 1, ["t"] = 1795500000, ["delta"] = -90, ["before"] = 1090, ["after"] = 1000, ["k"] = "gold",
  ["lv"] = 33, ["where"] = "trainer", ["sourceKnown"] = true },
{ ["id"] = 2, ["t"] = 1795500100, ["delta"] = -110, ["before"] = 1000, ["after"] = 890, ["k"] = "gold",
  ["lv"] = 33, ["where"] = "flight", ["sourceKnown"] = true },
},
},
"""

# Two of the same item sold in the same second at the same price (the real
# ledger, 2026-12-06): two sales.
TWIN_SALE = ('{ ["t"] = 1795600800, ["type"] = "sale", ["item"] = 13856, ["name"] = "Runecloth Belt", ["q"] = 1,'
             ' ["price"] = 9089, ["deposit"] = 3067, ["cut"] = 454, ["house"] = "Madeup Realm|A" },\n')


def history(tmp_path):
    acct = account(tmp_path, FOREVERDB.replace('["myLedger"] = {\n', '["myLedger"] = {\n' + TWIN_SALE * 2))
    path = acct / "SavedVariables" / "ForeverDB_Helper.lua"
    # The older book after the newer one, as the real file has them.
    text = path.read_text(encoding="utf-8")
    path.write_text(text[:text.rindex("},\n}\n")] + OLD_BOOK + "},\n}\n", encoding="utf-8")
    return acct


def test_every_book_of_a_character_and_alike_auction_rows(shipper, tmp_path):
    sent = run(shipper, history(tmp_path), {})
    moves = [e for e in sent if e["kind"] == "move"]
    assert [e["delta_copper"] for e in moves] == [-90, -110, 2500, -300, 41, 7]
    belts = [e for e in sent if e["kind"] == "auction" and e["item_id"] == 13856]
    assert len(belts) == 2 and len({e["source_id"] for e in belts}) == 2
    assert "Madeup Realm" not in json.dumps(sent)


def test_an_older_state_backfills_the_history_once(shipper, tmp_path):
    acct = history(tmp_path)
    # What a shipper before GOLD_READER left: the newer book's mark, the auction ids it sent.
    state = {"fdbh_gold": {"Testpriest-Fixture": [1795600030, 7]},
             "fdb_auctions": ["auction:foreverdb:1795600500:sale:10051:1:40000",
                              "auction:foreverdb:1795600800:sale:13856:1:9089"]}
    first = run(shipper, acct, state)
    # Its whole history once more, the rows already sent under the same ids (the server keeps one).
    assert [e["delta_copper"] for e in first if e["kind"] == "move"] == [-90, -110, 2500, -300, 41, 7]
    ids = [e["source_id"] for e in first]
    assert len(ids) == len(set(ids)) and "auction:foreverdb:1795600800:sale:13856:1:9089:2" in ids
    assert "gold:foreverdb-helper:Testpriest-Fixture:1795600030:7" in ids
    assert state["gold_reader"] == shipper.GOLD_READER
    assert run(shipper, acct, state) == []
