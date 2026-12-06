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

from wowstats import ingest, otherplayers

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
