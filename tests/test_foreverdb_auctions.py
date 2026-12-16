"""Each auction house apart, from ForeverDB's own scans (Auctions.lua).

Auctionator keys its prices by ruleset and the player's faction on Forever
("PvE Alliance"), whichever auctioneer the scan ran at, so a scan at the
neutral goblin house (Blackwater) can't be told from the faction's own.
ForeverDB keys each house apart ("<realm>|A", "|H", "|N") with a daily
summary per UTC day. Made-up prices in the layout ForeverDB 0.91 saves.
"""

import contextlib
import io

FOREVERDB = """ForeverDB_DB = {
["auctions"] = {
["Madeup Realm 3 PvE|N"] = {
["i"] = { ["14048"] = "3000,3100,600,40" },
["f"] = "N",
["d"] = {
["2026-12-03"] = { ["14048"] = "2800,3175,282,75,2", ["8170"] = "1844,2149,3382,188,2" },
},
["r"] = "Madeup Realm 3 PvE",
["m"] = "replicate",
["t"] = 1796309145,
["b"] = "1.60.1.71139",
["n"] = 52482,
},
["Madeup Realm 3 PvE|A"] = {
["f"] = "A",
["r"] = "Madeup Realm 3 PvE",
["d"] = {
["2026-12-03"] = { ["14048"] = "2850,2944,2318,120,1", ["14048:1179"] = "900,900,1,1,1" },
["not a day"] = { ["14048"] = "1,1,1,1,1" },
},
},
},
["ahPrivate"] = {
["Madeup Realm 3 PvE|H"] = { ["f"] = "H", ["r"] = "Madeup Realm 3 PvE",
  ["d"] = { ["2026-12-05"] = { ["8170"] = "0,0,0,0,1" } } },
},
}
"""


def account(tmp_path, text=FOREVERDB):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    (acct / "SavedVariables" / "ForeverDB.lua").write_text(text, encoding="utf-8")
    return acct


def run(shipper, acct, state) -> list[dict]:
    out = shipper.Out(dry=True)
    got: list[dict] = []
    out.emit = got.append
    with contextlib.redirect_stderr(io.StringIO()):
        shipper.extract_foreverdb_auctions(acct, "Hero-Test", state, out)
    return got


def test_each_house_is_its_own_market(shipper, tmp_path):
    got = run(shipper, account(tmp_path), {})
    by = {(e["faction"], e["item_key"]): e for e in got}
    # Blackwater is Neutral; the ruleset as Auctionator spells it; the day's lowest per unit.
    assert {k: by[("Neutral", "14048")][k] for k in ("realm", "scan_day", "price_copper", "available", "item_id")} == {
        "realm": "PvE", "scan_day": "2026-12-03", "price_copper": 2800, "available": 282, "item_id": 14048}
    assert by[("Neutral", "8170")]["price_copper"] == 1844
    assert by[("Alliance", "14048")]["price_copper"] == 2850
    assert by[("Alliance", "14048:1179")]["item_id"] == 14048  # a random suffix keeps its own key
    assert by[("Neutral", "14048")]["_time"] == "2026-12-03T00:00:00.000Z"  # the UTC day ForeverDB names
    # A zero price (no buyout seen) and a key that isn't a day send nothing.
    assert len(got) == 4 and all(e["feed"] == "wow-prices" and e["char"] == "Hero-Test" for e in got)
    assert all(e["house_from"] == "foreverdb" for e in got)


def test_sent_once_then_only_a_day_that_moved(shipper, tmp_path):
    acct, state = account(tmp_path), {}
    assert len(run(shipper, acct, state)) == 4
    assert run(shipper, acct, state) == []
    account(tmp_path, FOREVERDB.replace('"2800,3175,282', '"2700,3175,300'))
    again = run(shipper, acct, state)
    assert [(e["faction"], e["price_copper"], e["rev"]) for e in again] == [("Neutral", 2700, 2)]
