"""The install's shared auction scans (wow_forever_coach.ahshared), on the SQLite
store (one file per person, the shared space its own file): a scan serves
every character of its ruleset and faction, whoever scanned it, and carries
nothing about who that was. Made-up characters and prices only."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from wow_forever_coach import ahshared, ahsource, eventstore
from wow_forever_coach.stores import Store

# A day before collection, not yesterday's midnight: a run that collects before
# midnight UTC and tests after it would see a two-day-old scan, past FRESH_DAYS.
DAY = (datetime.now(UTC) - timedelta(days=1)).replace(microsecond=0)
T = DAY.isoformat().replace("+00:00", "Z")
SCAN_DAY = DAY.strftime("%Y-%m-%d")
# Who scans: Ada (Alliance, Normal), Bram (Horde, Normal), Cleo (Alliance, Hardcore).
ADA, BRAM, CLEO, DORA, EZRA = "Ada-Normal", "Bram-Normal", "Cleo-Hardcore", "Dora-Normal", "Ezra-Normal"


def character(char, ruleset, faction=None, race=None) -> dict:
    return {"_time": T, "feed": "wow-character", "char": char, "realm": ruleset, "faction": faction, "race": race,
            "source_id": f"character:{char}:1"}


def price(char, ruleset, item, copper, faction=None) -> dict:
    """A wow-prices event as the shipper sends it; `faction` only when
    Auctionator's key names the house."""
    return {"_time": T, "feed": "wow-prices", "char": char, "source_id": f"price:{ruleset}:{item}:1", "rev": 1,
            "_msg": f"item {item}: lowest {copper} copper", "item_id": item, "item_key": str(item),
            "item_name": f"Item {item}", "price_copper": copper, "available": 4, "scan_day": SCAN_DAY,
            "realm": ruleset, "faction": faction}


def lines(*evs) -> list[bytes]:
    return [json.dumps({k: v for k, v in e.items() if v is not None}).encode() for e in evs]


@pytest.fixture
def lab(tmp_path):
    """Five people on one SQLite folder (tenants 0-4) and the shared space."""
    loc = f"sqlite:{tmp_path}"
    people = {n: Store(loc, account_id=i) for i, n in enumerate((ADA, BRAM, CLEO, DORA, EZRA))}

    def upload(who, *evs):
        ls = lines(*evs)
        eventstore.get(loc).append(people[who].account_id, ls)
        return ahshared.share(loc, ls)

    return loc, people, upload


def shared_rows(loc) -> list[dict]:
    p = eventstore.get(loc).path(ahshared.ACCOUNT)
    with sqlite3.connect(p) as con:
        return [json.loads(r) for (r,) in con.execute("SELECT row FROM events")]


def prices_of(loc, own) -> dict[str, str]:
    rows = ahshared.scans(own, loc, "min(price_copper) as lo, max(_time) as t", {"lo": "min", "t": "maxtime"})
    return {r["item_key"]: (r["ruleset"], r.get("faction"), r["lo"]) for r in rows}


def test_a_scan_serves_its_ruleset_and_faction_and_says_nothing_of_who(lab):
    loc, people, upload = lab
    assert upload(ADA, character(ADA, "Normal", "Alliance"), price(ADA, "Normal", 101, 500, "Alliance")) == 1
    assert upload(BRAM, character(BRAM, "Normal", "Horde"), price(BRAM, "Normal", 202, 700, faction="Horde")) == 1
    assert upload(CLEO, character(CLEO, "Hardcore", "Alliance"), price(CLEO, "Hardcore", 303, 900, "Alliance")) == 1
    upload(DORA, character(DORA, "Normal", "Alliance"))  # never scans
    upload(EZRA, character(EZRA, "Normal", race="Troll"))  # Horde by race, never scans

    stored = shared_rows(loc)
    assert {r["faction"] for r in stored} == {"Alliance", "Horde"}
    for r in stored:  # price fields, the house, nothing about the scanner
        assert set(r) <= {"_time", "feed", "component", "ruleset", "faction", "house_from", "price_from", "_msg",
                          *ahshared.SHARED_FIELDS}  # price_from: the addon that scanned, not who
        assert not any(n.split("-")[0] in json.dumps(r) for n in (ADA, BRAM, CLEO))

    # Dora (Alliance, Normal) gets Ada's scan: not Bram's Horde house, not Cleo's other ruleset.
    assert prices_of(loc, people[DORA]) == {"101": ("Normal", "Alliance", "500")}
    # Ezra (Horde by race, Normal) gets Bram's only.
    assert prices_of(loc, people[EZRA]) == {"202": ("Normal", "Horde", "700")}
    # Cleo sees her ruleset's only.
    assert prices_of(loc, people[CLEO]) == {"303": ("Hardcore", "Alliance", "900")}


def test_a_character_record_names_the_realm_the_long_way_and_still_gets_its_ruleset(lab):
    """Forever's client realm name is "<cluster> Realm <n> <ruleset>"; Auctionator's key is the
    ruleset alone (wow_forever_coach.ahsource.ruleset_key). Dora never scans and gets Ada's scan."""
    loc, people, upload = lab
    upload(ADA, character(ADA, "Fixture Realm 1 Normal", "Alliance"), price(ADA, "Normal", 505, 400, "Alliance"))
    upload(DORA, character(DORA, "Fixture Realm 1 Normal", "Alliance"))
    upload(CLEO, character(CLEO, "Fixture Realm 1 Hardcore", "Alliance"))
    assert prices_of(loc, people[DORA]) == {"505": ("Normal", "Alliance", "400")}
    assert prices_of(loc, people[CLEO]) == {}


def test_the_neutral_house_serves_both_sides_of_its_ruleset(lab):
    loc, people, upload = lab
    upload(ADA, character(ADA, "Normal", "Alliance"), price(ADA, "Normal", 404, 300, faction="Neutral"))
    upload(EZRA, character(EZRA, "Normal", "Horde"))
    upload(CLEO, character(CLEO, "Hardcore", "Alliance"))
    assert prices_of(loc, people[EZRA]) == {"404": ("Normal", "Neutral", "300")}
    assert prices_of(loc, people[CLEO]) == {}


@pytest.mark.parametrize("shared", [False, True])
def test_market_trends_and_planned_loot_stay_in_one_house(lab, shared):
    from types import SimpleNamespace

    from wow_forever_coach.mcp import tools
    from wow_forever_coach.plan import facts

    loc, people, upload = lab
    own = people[ADA]
    upload(ADA, character(ADA, "Normal", "Alliance"), character(CLEO, "Hardcore", "Horde"),
           price(ADA, "Normal", 505, 10000, "Alliance"), price(CLEO, "Hardcore", 505, 99000, "Horde"))
    loc = loc if shared else ""
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=ADA, env={"AH_SHARED_STORE": loc})

    def trend(**kwargs):
        return tools.t_prices(ctx, {"item": "505", **kwargs})

    answer = trend()
    assert answer["house"] == {"ruleset": "Normal", "faction": "Alliance"}
    assert [(r["latest_copper"], r["scan_days"], r["change_vs_first"]) for r in answer["items"]] == [(10000, 1, None)]
    assert trend(ruleset="Hardcore", faction="Horde")["items"][0]["latest_copper"] == 99000
    assert trend(ruleset="Normal", faction="Neutral")["items"] == []
    scans = facts.prices(own, shared=loc, char=ADA)
    assert facts.run_loot({"loot_inside": [(505, 2)]}, None, scans)["ah_copper"] == 20000
    assert facts.prices(own, shared=loc, char=CLEO)[505]["copper"] == 99000
    assert facts.prices(own, shared=loc, char="Unknown-Fixture") == {}


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("alias", [False, True], ids=["same-spelling", "spaced-and-dashed"])
@pytest.mark.parametrize("side_fields", [{"race": "Gnome"}, {"faction": "Alliance"}], ids=["race", "faction"])
@pytest.mark.parametrize("scan_faction", [None, "Alliance"], ids=["ruleset-key", "faction-key"])
def test_scanning_another_house_cannot_change_the_characters_side(lab, shared, alias, side_fields, scan_faction):
    from types import SimpleNamespace

    from wow_forever_coach.mcp import tools
    from wow_forever_coach.plan import facts

    loc, people, upload = lab
    name = ADA.replace("-", " ") if alias else ADA
    upload(ADA, character(ADA, "Fixture Realm 1 Normal"),
           {"_time": (DAY + timedelta(minutes=30)).isoformat(), "char": ADA, "feed": "wow-player", "race": "Orc"},
           {"_time": T, "char": name, "feed": "wow-recorder", "kind": "session", **side_fields},
           price(ADA, "Hardcore", 505, 99000, "Horde") | {"_time": (DAY + timedelta(hours=1)).isoformat()})
    if shared:
        scanner = DORA.replace("-", " ") if alias else DORA
        upload(DORA, {"_time": T, "char": DORA, "feed": "wow-player", "race": "Orc"},
               character(scanner, "Normal", **side_fields), price(DORA, "Normal", 505, 10000, scan_faction))
        assert ahshared.homes(people[ADA]) == {("Normal", "Alliance"), ("Hardcore", "Horde")}
    else:
        upload(ADA, price(ADA, "Normal", 505, 10000, scan_faction))
    own = people[ADA]
    loc = loc if shared else ""
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=ADA, env={"AH_SHARED_STORE": loc})
    result = tools.t_prices(ctx, {"item": "505", "char": name})
    if shared and not scan_faction:
        assert result["house"] is None and result["items"] == []
        assert facts.prices(own, shared=loc, char=name) == {}
    else:
        assert result["house"] == {"ruleset": "Normal", "faction": scan_faction}
        assert result["items"][0]["latest_copper"] == facts.prices(own, shared=loc, char=name)[505]["copper"] == 10000
    hardcore = tools.t_prices(ctx, {"item": "505", "ruleset": "Hardcore", "faction": "Horde"})
    assert hardcore["items"][0]["latest_copper"] == 99000


def test_neutral_market_is_a_fallback_and_never_merged_with_a_side():
    rows = [{"ruleset": "Normal", "faction": s} for s in ("Alliance", "Neutral")]
    assert ahshared.one_house(rows, ("Normal", "Alliance"))[1] == rows[:1]
    assert ahshared.one_house(rows, ("Normal", "Horde"))[1] == rows[1:]
    assert ahshared.one_house(rows, None)[1] == []


@pytest.mark.parametrize("shared", [False, True])
def test_an_unknown_side_still_has_a_known_ruleset(lab, shared):
    from wow_forever_coach.plan import facts

    loc, people, upload = lab
    own = people[ADA]
    loc = loc if shared else ""
    upload(ADA, character(ADA, "Fixture Realm 1 Normal", race="Skyborne"),
           price(ADA, "Hardcore", 505, 99000))
    assert facts.prices(own, shared=loc, char=ADA) == {}
    scanner = DORA if shared else ADA
    upload(scanner, price(scanner, "Normal", 505, 3000, faction="Neutral"))
    assert facts.prices(own, shared=loc, char=ADA)[505]["copper"] == 3000

    legacy = [{"ruleset": "Normal"}]
    assert ahshared.one_house(legacy, ("Normal", None))[1] == legacy
    assert ahshared.one_house(legacy, None)[1] == legacy


def test_realm_only_prices_stay_private_even_with_a_known_race(lab):
    loc, people, upload = lab
    upload(BRAM, character(BRAM, "Normal", race="Orc"))
    assert upload(BRAM, price(BRAM, "Normal", 505, 50)) == 0
    upload(EZRA, character(EZRA, "Normal", "Horde"))
    assert prices_of(loc, people[BRAM]) == {"505": ("Normal", None, "50")}
    assert prices_of(loc, people[EZRA]) == {}


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("label", ["Horde", None])
def test_only_one_of_the_selected_characters_own_keys_sets_the_default(lab, shared, label):
    from types import SimpleNamespace

    from wow_forever_coach.analysis import runner
    from wow_forever_coach.mcp import tools
    from wow_forever_coach.plan import facts

    loc, people, upload = lab
    own = people[BRAM]
    upload(BRAM, price(BRAM.replace("-", " "), "Normal", 505, 55, label),
           price(CLEO, "Hardcore", 505, 777, "Alliance"))
    loc = loc if shared else ""
    env = {"AH_SHARED_STORE": loc}
    ctx = tools.Ctx(store=SimpleNamespace(events=own), default_char=BRAM, env=env)
    trend = tools.t_prices(ctx, {"item": "505"})
    assert trend["house"] == {"ruleset": "Normal", "faction": label} and trend["items"][0]["latest_copper"] == 55
    assert facts.prices(own, shared=loc, char=BRAM)[505]["copper"] == 55
    rows = runner.prices_for(own, env, BRAM)
    assert ahsource.market({"items": rows}, faction=None, money=None)["items"][505]["price_copper"] == 55
    assert facts.prices(own, shared=loc, char="No-Data") == {}

    upload(BRAM, price(BRAM, "Normal", 505, 75, "Neutral"))
    if label:
        # A neutral house's scans beside the side's own (ForeverDB keeps Blackwater apart): still Horde's.
        got = tools.t_prices(ctx, {"item": "505"})
        assert got["house"]["faction"] == "Horde" and got["items"][0]["latest_copper"] == 55
        assert got["items"][0]["blackwater"]["latest_copper"] == 75
    else:
        assert tools.t_prices(ctx, {"item": "505"})["items"] == []
        assert runner.prices_for(own, env, BRAM) == [] and facts.prices(own, shared=loc, char=BRAM) == {}
    def explicit(faction):
        return tools.t_prices(ctx, {"item": "505", "ruleset": "Normal", "faction": faction})
    assert explicit("Neutral")["items"][0]["latest_copper"] == 75
    selected = explicit(label or "Unknown")
    assert selected["items"][0]["latest_copper"] == 55 and selected["house"]["faction"] == label


def test_backfill_copies_older_scans_once(lab):
    loc, people, _ = lab
    # Scans stored before the shared space existed: in Ada's own store only.
    eventstore.get(loc).append(0, lines(character(ADA, "Normal", "Alliance"), price(ADA, "Normal", 707, 70, "Alliance"),
                                        {**price(ADA, "Normal", 707, 90, "Alliance"), "rev": 2, "price_copper": 65},
                                        price(ADA, "Normal", 606, 60)))
    eventstore.get(loc).append(3, lines(character(DORA, "Normal", "Alliance")))
    # Earlier shared rows discarded the scanner and whether the faction was inferred.
    legacy = ahshared.shared_event(price(ADA, "Normal", 606, 60, "Alliance"))
    legacy.pop("house_from")
    eventstore.get(loc).append(ahshared.ACCOUNT, lines(legacy))
    assert prices_of(loc, people[DORA]) == {}
    out = ahshared.backfill(loc, [("ada", people[ADA])], out=open("/dev/null", "w"))  # noqa: SIM115
    assert out["ada"] == {"scans": 2, "shared": 1}
    assert prices_of(loc, people[DORA]) == {"707": ("Normal", "Alliance", "65")}
    ahshared.backfill(loc, [("ada", people[ADA])], out=open("/dev/null", "w"))  # noqa: SIM115
    assert len(shared_rows(loc)) == 2  # the unverified row and one confirmed row
    assert "Ada" not in json.dumps(shared_rows(loc))

    # Only Alliance and Horde could be inferred. Legacy Neutral was explicit.
    eventstore.get(loc).append(ahshared.ACCOUNT, lines({**legacy, "faction": "Neutral"}))
    assert prices_of(loc, people[DORA])["606"] == ("Normal", "Neutral", "60")


def test_one_person_reads_their_own_scans_as_rulesets():
    """No shared space (one person): the own store's `realm` is the ruleset."""
    class Own:
        stream = "feed:wow-*"

        def vl_direct(self, q, keys, ops, limit, start, end):
            assert "realm" in q and "ruleset" not in q
            return [{"item_key": "1", "scan_day": SCAN_DAY, "realm": "Normal", "faction": "Horde", "lo": "5"}]

    assert ahshared.scans(Own(), "", "min(price_copper) as lo", {"lo": "min"}) == [
        {"item_key": "1", "scan_day": SCAN_DAY, "ruleset": "Normal", "faction": "Horde", "lo": "5",
         "source": "auctionator"}]


def test_gear_keeps_to_the_characters_ruleset():
    """Two rulesets in the rows (one person with characters on both): the
    gear advice reads the character's own ruleset, the newest scanned
    elsewhere never shows."""
    now = datetime.now(UTC)
    t = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat().replace("+00:00", "Z")
    d = now.strftime("%Y-%m-%d")
    rows = [{"ruleset": rs, "faction": "Alliance", "item_key": str(i), "scan_day": d, "lo": "10", "av": "1", "t": t}
            for rs, base in (("Normal", 1000), ("Hardcore", 5000)) for i in range(base, base + 60)]
    got = ahsource.market({"items": rows, "money": [{"_time": t, "level": "20", "money_copper": "5", "realm": "Normal"}]}, faction="Alliance",
                          money=None, now=now.timestamp())
    assert got["scan"]["ruleset"] == "Normal" and all(1000 <= i < 1060 for i in got["items"])


def test_prune_drops_scans_older_than_price_days_on_sqlite(lab):
    loc, _, upload = lab
    old = DAY - timedelta(days=ahshared.PRICE_DAYS + 5)
    upload(ADA, character(ADA, "Normal", "Alliance"),
           price(ADA, "Normal", 2589, 15, "Alliance") | {"_time": old.isoformat().replace("+00:00", "Z")},
           price(ADA, "Normal", 2592, 40, "Alliance"))
    assert len(shared_rows(loc)) == 2
    assert eventstore.get(loc).delete(ahshared.ACCOUNT, before=datetime.now(UTC) - timedelta(days=90)) == {
        "deleted_rows": 1}
    (left,) = shared_rows(loc)
    assert left["item_key"] == "2592"
    assert eventstore.get(loc).delete(999, before=datetime.now(UTC)) == {"deleted_rows": 0}


def test_prune_daily_runs_once_a_day_and_a_friends_deletion_leaves_it(lab, monkeypatch):
    loc, people, upload = lab
    upload(ADA, character(ADA, "Normal", "Alliance"), price(ADA, "Normal", 2592, 40, "Alliance"))
    monkeypatch.setattr(ahshared, "_last_prune", 0.0)
    assert ahshared.prune_daily(loc) is True
    assert ahshared.prune_daily(loc) is False  # the same day
    eventstore.get(loc).delete(people[ADA].account_id)  # a friend's deletion
    assert len(shared_rows(loc)) == 1


def test_prune_without_a_delete_api_logs_once_and_skips(monkeypatch):
    from wow_forever_coach.stores import SourceError

    class Refusing:
        def delete(self, *a, **k):
            raise SourceError("VictoriaLogs refused the delete: 400")

    monkeypatch.setattr(eventstore, "get", lambda loc: Refusing())
    monkeypatch.setattr(ahshared, "_warned", False)
    said = []
    for _ in range(2):
        monkeypatch.setattr(ahshared, "_last_prune", 0.0)
        assert ahshared.prune_daily("http://vl:9428", log=said.append) is False
    assert len(said) == 1 and "not pruned" in said[0]


def test_a_name_search_reads_the_matching_items_days_only(lab, monkeypatch):
    """sam-dumont/wow-mcp#680: a search read every day of the whole house and filtered by name
    after, so 16 parallel searches held 16 houses and OOM-killed the
    server. It now reads the house's index (one row per item) and the day
    rows of the matching items only."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import tools

    loc, people, upload = lab
    days = [(DAY - timedelta(days=d)) for d in range(3)]
    evs = [character(ADA, "Normal", "Alliance")]
    for d in days:
        for item in range(100, 150):
            ev = price(ADA, "Normal", item, 1000 + item, "Alliance")
            name = "Linen Cloth" if item == 120 else f"Thing {item}"
            evs.append({**ev, "_time": d.isoformat().replace("+00:00", "Z"), "scan_day": d.strftime("%Y-%m-%d"),
                        "item_name": name, "source_id": f"price:Normal:{item}:{d:%Y-%m-%d}"})
    upload(ADA, *evs)
    read = []
    direct = Store.vl_direct

    def counted(self, query, *a, **k):
        rows = direct(self, query, *a, **k)
        read.extend(r for r in rows if "scan_day" in r)
        return rows

    monkeypatch.setattr(Store, "vl_direct", counted)
    ctx = tools.Ctx(store=SimpleNamespace(events=people[ADA]), default_char=ADA, env={"AH_SHARED_STORE": loc})
    out = tools.t_prices(ctx, {"item": "linen"})
    assert [(i["item"], i["scan_days"]) for i in out["items"]] == [("Linen Cloth", 3)]
    # Linen Cloth's 3 days (from the own store and the shared space), not the house's 150 day rows.
    assert {r["item_key"] for r in read} == {"120"} and len(read) <= 6
    assert tools.t_prices(ctx, {"item": "nothing here"})["note"].startswith("This house has scans")


def test_writ_search_pages_narrows_by_phrase_and_prices_a_list_in_one_call(lab, monkeypatch):
    """sam-dumont/wow-mcp#708: 150 writs could not be paged past 100, "Writ: R" matched every
    writ (each has "writ:" and an r), and pricing a list was one call an item."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import tools

    loc, people, upload = lab
    stems = ["Runecloth Bag", "Wild Leather Helmet", "Wicked Mithril Blade"]
    evs = [character(ADA, "Normal", "Alliance")]
    for i in range(150):
        evs.append({**price(ADA, "Normal", 1000 + i, 500 + i, "Alliance"),
                    "item_name": f"Craftsman's Writ: {stems[i % 3]} {i}"})
    evs.append({**price(ADA, "Normal", 4339, 90, "Alliance"), "item_name": "Bolt of Mageweave"})
    upload(ADA, *evs)
    queries = []
    direct = Store.vl_direct

    def counted(self, query, *a, **k):
        queries.append(query)
        return direct(self, query, *a, **k)

    monkeypatch.setattr(Store, "vl_direct", counted)
    ctx = tools.Ctx(store=SimpleNamespace(events=people[ADA]), default_char=ADA, env={"AH_SHARED_STORE": loc})
    first = tools.t_prices(ctx, {"item": "Craftsman's Writ"})
    assert first["total"] == 150 and first["next_offset"] == 100
    for offset in (100, 100.0, "100"):  # however the client sends next_offset back
        last = tools.t_prices(ctx, {"item": "Craftsman's Writ", "offset": offset})
        assert last["returned"] == 50 and last["next_offset"] is None
    assert {i["item_id"] for i in first["items"] + last["items"]} == set(range(1000, 1150))
    with pytest.raises(tools.ToolError):
        tools.t_prices(ctx, {"item": "writ", "offset": 1.5})
    r = tools.t_prices(ctx, {"item": "Writ: R"})
    assert r["total"] == 50 and all(i["item"].startswith("Craftsman's Writ: Runecloth") for i in r["items"])
    assert tools.t_prices(ctx, {"item": "writ mithril"})["total"] == 50  # every word, any order
    queries.clear()
    names = [f"Craftsman's Writ: {stems[i % 3]} {i}" for i in range(150)]
    bulk = tools.t_prices(ctx, {"items": [*names, "4339", "No Such Item"]})
    assert bulk["returned"] == bulk["total"] == 151 and bulk["next_offset"] is None
    assert bulk["items"][0]["item"] == "Bolt of Mageweave" and bulk["not_found"] == ["No Such Item"]
    # One index read and one read of the listed items' days (own store and shared space each), not one per item.
    assert sum("stats by (item_key" in q and "price_copper" not in q for q in queries) == 2  # the index
    assert sum("item_key:in(" in q for q in queries) == 2
    with pytest.raises(tools.ToolError):
        tools.t_prices(ctx, {"item": "writ", "items": ["4339"]})


def test_reads_asked_together_share_one_answer():
    import threading
    import time

    calls, go = [], threading.Event()

    def read():
        calls.append(1)
        go.wait(5)
        return ["rows"]

    got = []
    ths = [threading.Thread(target=lambda: got.append(ahshared.single_flight(("k",), read))) for _ in range(8)]
    for t in ths:
        t.start()
    time.sleep(0.1)  # every caller waiting on the first one's read
    go.set()
    for t in ths:
        t.join()
    assert calls == [1] and got == [["rows"]] * 8
    assert ahshared.single_flight(("k",), lambda: ["again"]) == ["again"]  # nothing kept after


def test_whole_house_lists_asked_together_read_the_house_once(lab, monkeypatch):
    """sam-dumont/wow-mcp#680: price lists without a name read every day of the house; a
    burst of them now reads it once, and a new scan is read at once."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import common, tools

    loc, people, upload = lab
    upload(ADA, character(ADA, "Normal", "Alliance"), *(price(ADA, "Normal", i, 500 + i, "Alliance")
                                                        for i in range(100, 110)))
    reads = []
    direct = Store.vl_direct

    def counted(self, query, *a, **k):
        rows = direct(self, query, *a, **k)
        reads.extend(1 for r in rows if "scan_day" in r)
        return rows

    monkeypatch.setattr(Store, "vl_direct", counted)
    # The range's start to the minute is in the key (calls a moment apart): three calls that straddle a minute
    # read twice (CI, 12 Dec 2026: 40 reads, not 20). One start for the burst, as a moment apart has.
    real_range, fixed = common.time_range, {}
    monkeypatch.setattr(common, "time_range", lambda args, days: fixed.setdefault(
        (json.dumps(args, sort_keys=True), days), real_range(args, days)))
    ctx = tools.Ctx(store=SimpleNamespace(events=people[ADA]), default_char=ADA, env={"AH_SHARED_STORE": loc})
    first = [tools.t_prices(ctx, {}) for _ in range(3)]
    assert first[0] == first[2] and first[0]["total"] == 10
    assert len(reads) == 20  # one read (own store and shared space, 10 rows each), not three
    upload(ADA, price(ADA, "Normal", 200, 900, "Alliance"))
    assert tools.t_prices(ctx, {})["total"] == 11


def test_planner_latest_price_matches_full_model_on_sparse_and_revised_scans(monkeypatch):
    from wow_forever_coach import storemodels
    from wow_forever_coach.plan import facts

    rows = [
        {"item_key": "7", "item_id": "7", "t": "2026-11-02T12:00:00Z", "lo": "20"},
        {"item_key": "7", "item_id": "7", "t": "2026-11-01T12:00:00Z", "lo": "10", "name": "Ore"},
        {"item_key": "7", "item_id": "7", "t": "2026-11-03T12:00:00Z", "lo": "NaN", "name": "Ignored"},
        {"item_key": "8", "item_id": "8", "t": "2026-11-01T12:00:00Z", "lo": "0", "name": "Dust"},
        {"item_key": "no-id", "t": "2026-11-01T12:00:00Z", "lo": "100"},
    ]
    monkeypatch.setattr(ahshared, "price_rows", lambda *a, **kw: ahshared.compact(rows))
    full = storemodels.prices([{**r, "_time": r["t"], "price_copper": r["lo"], "item_name": r.get("name")}
                               for r in rows])
    assert facts.prices(None) == {r["item_id"]: {"t": r["price_latest_t"], "name": r["price_item"],
                                                  "copper": r["price_latest_copper"]}
                                  for r in full.values() if r["item_id"] is not None}


def test_whole_house_prices_are_summarized_once_per_scan_not_per_character(monkeypatch):
    """Every character of every account asked `prices` of the whole house:
    each split the house's rows, hashed them, deep-copied and sorted the
    whole list for its page (40-57 s of an account's build, 2026-12-14).
    The house is summarized once per scan data, a fresh read of the same
    scans (another build, another account) reuses it, and the answer's rows
    are copies: changing one leaves the next answer as it was."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import markettools, reads, tools

    t = datetime.now(UTC) - timedelta(days=1)
    raw = [{"item_key": str(i), "scan_day": t.date().isoformat(), "ruleset": "PvE", "faction": f,
            "lo": str(100 + i), "hi": str(200 + i), "av": "3", "name": f"Item {i}", "item_id": str(i),
            "t": t.isoformat()} for f in ("Alliance", "Horde") for i in range(1, 40)]
    read = {}
    monkeypatch.setattr(ahshared, "price_rows", lambda *a, **k: read["rows"])
    monkeypatch.setattr(ahshared, "latest_scan", lambda *a, **k: "scan")
    monkeypatch.setattr(ahshared, "character_house", lambda own, char: ("PvE", "Alliance"))
    monkeypatch.setattr(reads, "resolve_char", lambda ctx, args: args.get("char") or ctx.default_char)
    summaries = []
    real = markettools._price_items
    monkeypatch.setattr(markettools, "_price_items", lambda rows, *a: summaries.append(len(rows)) or real(rows, *a))
    answers = []
    for account in (1, 2):
        read["rows"] = ahshared.compact(raw)
        ctx = tools.Ctx(store=SimpleNamespace(events=SimpleNamespace(vl_url="t", account_id=account, stream="s")),
                        default_char="Ada", env={ahshared.ENV: "sqlite:/x"})
        for char in ("", "Ada", "Bram"):
            answers.append(tools.t_prices(ctx, {"char": char} if char else {"sort": "highest_price"}))
            assert answers[-1]["items"][0]["item"] != "changed by a caller"
            answers[-1]["items"][0]["item"] = "changed by a caller"
    assert summaries == [39]
    assert [a["total"] for a in answers] == [39] * 6
    assert answers[1]["items"][1]["item"] == "Item 10"  # by name: Item 1, Item 10, ...
    assert answers[3]["items"][1]["latest_copper"] == 138  # highest first
    assert answers[2]["items"][1:] == answers[4]["items"][1:]


@pytest.mark.parametrize("shared", [False, True])
def test_blackwater_beside_the_factions_house(lab, shared):
    """The house the character trades at answers; Blackwater (the neutral house) shows beside it with its own
    day, buy_there when it costs less there, sell_there when it nets more after its 15% cut (5% at Alliance)."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import tools

    loc, people, upload = lab
    scanner = DORA if shared else ADA
    upload(ADA, character(ADA, "Fixture Realm 1 Normal", "Alliance"),
           *(price(ADA, "Normal", i, 1000, "Alliance") for i in (101, 102, 103, 104)))
    upload(scanner, price(scanner, "Normal", 101, 900, "Neutral"),   # cheaper there: buy there
           price(scanner, "Normal", 102, 1200, "Neutral"),           # 1020 net there > 950 here: sell there
           price(scanner, "Normal", 103, 1100, "Neutral"))           # 935 net there < 950 here: neither
    ctx = tools.Ctx(store=SimpleNamespace(events=people[ADA]), default_char=ADA,
                    env={"AH_SHARED_STORE": loc if shared else ""})
    got = tools.t_prices(ctx, {"items": ["101", "102", "103", "104"]})
    assert got["house"] == {"ruleset": "Normal", "faction": "Alliance"}
    assert got["house_name"] == "Alliance auction house" and "15% cut" in got["blackwater"]
    by = {d["item_id"]: d for d in got["items"]}
    assert all(d["latest_copper"] == 1000 for d in by.values())  # never mixed with Blackwater's
    flags = {i: (d["blackwater"]["latest_copper"], d["blackwater"]["buy_there"], d["blackwater"]["sell_there"])
             for i, d in by.items() if "blackwater" in d}
    assert flags == {101: (900, True, False), 102: (1200, False, True), 103: (1100, False, False)}
    # Blackwater asked for by name: its own prices.
    bw = tools.t_prices(ctx, {"item": "101", "ruleset": "Normal", "faction": "Neutral"})
    assert bw["house_name"] == "Blackwater Auction House" and bw["items"][0]["latest_copper"] == 900
    assert "blackwater" not in bw["items"][0]
