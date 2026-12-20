"""The "Missing:" lines (wowstats.missing): what a character's pages can't
show because a source is missing, and the one fix, from steps.json's list
and what arrived. Synthetic stores: a function answering its two queries.
The browser side (web/app.js markMissing) is in tests/test_missing_browser.py."""

from __future__ import annotations

import json

import pytest

from tests.mcp import fakes
from wowstats import missing
from wowstats.mcp import reads, tools
from wowstats.mcp.store import Store

HERO, ALT = "Hero-Realm", "Alt-Realm"
EVERYTHING = ["wow-level", "wow-dungeon", "wow-recorder", "wow-bags", "wow-gear:items", "wow-character", "wow-prices"]


def store(feeds: dict[str, list[str]], quests: dict[str, list[str]] | None = None, setup: dict | None = None,
          account: list[str] = ()):
    """q(query) -> rows, as VictoriaLogs answers each of missing's queries."""
    def q(query: str) -> list[dict]:
        if query == missing.ARRIVED_Q:
            # "wow-gear:items" is a gear sheet with items (Syndicator's): it
            # carries their average item level. A bare "wow-gear" is Polestar's
            # professions-only sheet.
            return ([{"char": c, "feed": f.split(":")[0], "n": "3", **({"ilvl": "40"} if ":" in f else {})}
                     for c, fs in feeds.items() for f in fs]
                    + [{"char": c, "feed": "wow-quests", "source": s, "kind": "completed", "n": "1"}
                       for c, ss in (quests or {}).items() for s in ss]
                    + [{"feed": f, "n": "1"} for f in account]
                    + ([{"feed": missing.SETUP_FEED, "n": "1"}] if setup else []))
        if query == missing.SETUP_Q:
            return [{"_time": "2026-11-19T10:00:00Z", "addons": json.dumps(setup["addons"]),
                     "recorder_on": json.dumps(setup.get("recorder_on")), "saved_chars": "1",
                     **({"off": json.dumps(setup["off"])} if "off" in setup else {}),
                     **({"combatlog": json.dumps(setup["combatlog"])} if "combatlog" in setup else {})}] if setup else []
        raise AssertionError(query)
    return q


def lines(q, char=HERO) -> dict[str, str]:
    return {m["id"]: m["line"] for m in missing.for_char(missing.snapshot(q), char)}


ALL_ADDONS = {"polestar": "0.4.1.1", "recorder": "0.4.1.1", "syndicator": "291", "auctionator": "349",
              "questie": "1", "altoholic": "1.60"}


def test_complete_data_says_nothing():
    q = store({HERO: EVERYTHING}, {HERO: ["questie"]}, {"addons": ALL_ADDONS, "recorder_on": True})
    assert lines(q) == {}


def test_each_missing_source_one_line_with_its_fix():
    # Questie and Syndicator not installed, Auctionator installed but never scanned, the Recorder off.
    rep = {"addons": {"polestar": "1", "recorder": "1", "auctionator": "349"}, "recorder_on": False}
    q = store({HERO: ["wow-level", "wow-dungeon", "wow-gear", "wow-character"]}, setup=rep)
    assert lines(q) == {
        "play": "Missing: play sessions, zones, deaths and loot. Type /psrec on once in game, then /reload.",
        # One addon, one thing to do: Altoholic's three kinds are one line.
        "gear": "Missing: your gear and your bags and quests you did before installing. Add Altoholic.",
        "prices": "Missing: auction prices. Scan the auction house with Auctionator or Forever Profiteer, then log out.",
    }


def test_a_recorder_never_switched_on_gets_the_same_fix_as_off():
    # Installed by the installer, never run in game: the report says "unknown"
    # (a shipper before 0.7.0 left recorder_on out). Not "log in and wait".
    for on in ("unknown", None):
        rep = {"addons": {"polestar": "1", "recorder": "1"}, "recorder_on": on}
        q = store({HERO: ["wow-level", "wow-dungeon", "wow-gear", "wow-character"]}, setup=rep)
        assert lines(q)["play"] == "Missing: play sessions, zones, deaths and loot. Type /psrec on once in game, then /reload."


def test_no_polestar_no_level_times_or_gear_advice():
    rep = {"addons": {"recorder": "1", "syndicator": "1"}, "recorder_on": True}
    q = store({HERO: ["wow-recorder", "wow-bags", "wow-gear:items"]}, {HERO: ["altoholic"]}, rep, account=["wow-prices"])
    assert lines(q) == {"levels": "Missing: level times, dungeon runs and gear advice. Add Polestar."}


def test_installed_and_ticked_but_nothing_yet_says_what_brings_it():
    rep = {"addons": {**ALL_ADDONS}, "recorder_on": True, "off": {}}
    q = store({HERO: ["wow-level", "wow-recorder", "wow-bags", "wow-gear:items"]}, {}, rep, account=["wow-prices"])
    assert lines(q) == {"quests": "Missing: quests you did before installing. Finish a quest with this character, "
                                  "then log out or type /reload once."}


def test_a_fresh_alt_with_polestar_ticked_plays_to_its_next_level():
    """The owner's case (2026-11-19): his main has everything; a level 1 alt
    played 28 seconds has no level split and no quest yet. Questie is
    installed but unticked on both, Altoholic ticked."""
    rep = {"addons": {**ALL_ADDONS}, "recorder_on": True, "off": {HERO: ["questie"], ALT: ["questie"]}}
    q = store({HERO: EVERYTHING, ALT: ["wow-recorder", "wow-bags", "wow-gear:items", "wow-character"]},
              {HERO: ["altoholic"]}, rep)
    assert lines(q, HERO) == {}
    assert lines(q, ALT) == {
        "levels": "Missing: level times, dungeon runs and gear advice. Play to your next level, then log out.",
        "quests": "Missing: quests you did before installing. Finish a quest with this character, "
                  "then log out or type /reload once.",
    }
    # Never "add" or "tick" an addon the report shows installed and loaded.
    assert not any("Add " in v or "Tick" in v for v in lines(q, ALT).values())


def test_installed_but_not_ticked_for_this_character_says_so():
    rep = {"addons": {**ALL_ADDONS}, "recorder_on": True,
           "off": {ALT: ["polestar", "questie", "altoholic", "syndicator"]}}
    q = store({HERO: EVERYTHING, ALT: ["wow-recorder", "wow-gear"]}, {HERO: ["questie"]}, rep)
    assert lines(q, HERO) == {}
    assert lines(q, ALT) == {
        "levels": "Missing: level times, dungeon runs and gear advice. Polestar is installed but not ticked for "
                  "this character: tick it in AddOns at character select, then log in.",
        "gear": "Missing: your gear and your bags and quests you did before installing. Altoholic is installed but not ticked "
                "for this character: tick it in AddOns at character select, then log in.",
    }
    # Questie, no longer suggested, is never named; Altoholic ticked: the wait.
    rep["off"][ALT] = ["questie"]
    assert lines(store({ALT: ["wow-level", "wow-recorder", "wow-bags", "wow-gear:items"]}, {}, rep, account=["wow-prices"]), ALT) == {
        "quests": "Missing: quests you did before installing. Finish a quest with this character, "
                  "then log out or type /reload once."}


def test_not_installed_keeps_the_install_advice():
    rep = {"addons": {"polestar": "1", "recorder": "1"}, "recorder_on": True, "off": {}}
    q = store({HERO: ["wow-level", "wow-recorder"]}, {}, rep)
    got = lines(q)
    assert got["gear"] == "Missing: your gear and your bags and quests you did before installing. Add Altoholic."
    assert "quests" not in got  # in the gear line: the same addon, the same step


def test_prices_are_the_accounts_not_each_characters():
    rep = {"addons": ALL_ADDONS, "recorder_on": True}
    q = store({HERO: EVERYTHING, ALT: ["wow-level", "wow-recorder", "wow-bags", "wow-gear:items"]},
              {HERO: ["questie"], ALT: ["questie"]}, rep)
    assert lines(q, ALT) == {}


def test_an_older_shipper_without_a_setup_report():
    """No report: a gap alone can't tell "not installed" from "not yet", so
    the wait first, then what to check; never a bare "Add X"."""
    q = store({HERO: ["wow-level", "wow-dungeon"]})
    got = lines(q)
    assert got["quests"] == ("Missing: quests you did before installing. Finish a quest with this character, then "
                             "log out or type /reload once. Still nothing after that? Check that Altoholic is installed "
                             "and ticked in AddOns at character select.")
    assert got["play"].endswith("Check that Polestar Recorder is installed and ticked in AddOns at character select.")
    assert not any(" Add " in v for v in got.values())


def test_the_setup_report_carries_the_combat_log_as_sent():
    """The shipper's `combatlog` as it sent it, None from one that doesn't say."""
    cl = {"folder": True, "files": 2, "newest": "2026-11-30", "version": 22, "advanced": True, "readable": True}
    rep = {"addons": ALL_ADDONS, "recorder_on": True, "off": {}}
    assert missing.setup(store({HERO: EVERYTHING}, setup={**rep, "combatlog": cl}))["combatlog"] == cl
    assert missing.setup(store({HERO: EVERYTHING}, setup=rep))["combatlog"] is None


def test_nothing_yet():
    q = store({ALT: EVERYTHING})
    assert lines(q, HERO) == {"nothing": "Nothing arrived yet. Play a bit, then log out."}
    # An account without a character (a test account, a friend before the
    # first log out): one line, no addon named, whatever the report says.
    rep = {"addons": {}, "recorder_on": None, "off": {}}
    for q in (store({}), store({}, setup=rep)):
        assert [m["line"] for m in missing.for_account(missing.snapshot(q))["missing"]] == [
            "Nothing arrived yet. Play a bit, then log out."]


def test_spellings_are_one_character():
    q = store({"Hero Realm": EVERYTHING}, {"Hero Realm": ["questie"]}, {"addons": ALL_ADDONS})
    assert lines(q, "Hero-Realm") == {}


def test_the_lines_carry_their_sections_and_addon_links():
    q = store({HERO: ["wow-level", "wow-recorder", "wow-bags", "wow-gear:items"]}, setup={"addons": {"polestar": "1"}},
              account=["wow-prices"])
    m = {x["id"]: x for x in missing.for_char(missing.snapshot(q), HERO)}["quests"]
    assert m["sections"] == ["dungeons", "moves"] and m["partial"] is True
    assert [a["name"] for a in m["addons"]] == ["Altoholic"]
    assert all(a["url"].startswith("https://www.curseforge.com/") for a in m["addons"])


def test_the_start_page_gets_the_setup_and_each_gap_once():
    rep = {"addons": {"polestar": "0.4.1.1", "recorder": "0.4.1.1"}, "recorder_on": True}
    q = store({HERO: ["wow-level", "wow-recorder"], ALT: ["wow-level", "wow-recorder", "wow-bags", "wow-gear:items"]}, setup=rep)
    out = missing.for_account(missing.snapshot(q))
    assert out["setup"] == {"at": "2026-11-19T10:00:00Z", "addons": rep["addons"], "recorder_on": True,
                            "polestar_lite": None, "saved_chars": 1, "off": None, "combatlog": None,
                            "shipper": None}
    by = {m["id"]: m for m in out["missing"]}
    assert by["gear"]["chars"] == [HERO] and by["quests"]["chars"] == [ALT]
    # The account page names whose gap it is, except the account's own.
    assert by["gear"]["line"] == f"Missing for {HERO}: your gear and your bags and quests you did before installing. Add Altoholic."
    assert by["quests"]["who"] == ALT
    assert by["prices"]["line"] == "Missing: auction prices. Add Auctionator or Forever Profiteer." and by["prices"]["who"] == ""


def test_the_start_page_splits_a_kind_by_fix():
    rep = {"addons": {**ALL_ADDONS}, "recorder_on": True, "off": {ALT: ["altoholic"]}}
    q = store({HERO: ["wow-level", "wow-recorder"], ALT: ["wow-level", "wow-recorder"]},
              {HERO: ["questie"], ALT: ["questie"]}, rep, account=["wow-prices"])
    got = sorted(m["line"] for m in missing.for_account(missing.snapshot(q))["missing"])
    assert got == [
        f"Missing for {ALT}: your gear and your bags. Altoholic is installed but not ticked for this character: "
        "tick it in AddOns at character select, then log in.",
        f"Missing for {HERO}: your gear and your bags. Log in with this character, then log out or type /reload once.",
    ]


def _ticks(arrived_rows: list[dict]) -> dict[str, bool]:
    """The start page's addon ticks (account.Status) on a store whose
    events are `arrived_rows` (ARRIVED_Q's answer)."""
    from wowstats import account

    class Views:
        stream = '{component="wow"}'

        def vl(self, query, *_a):
            if "stats by (char, feed, source, kind, house_from, obs_box, obs_since)" in query:
                return arrived_rows
            if "stats by (feed)" in query:
                return [{"feed": r["feed"], "n": r["n"]} for r in arrived_rows]
            return []

        def chars(self):
            return [{"char": HERO, "level": 20}]

    app = type("App", (), {"views": Views()})()
    return account.Status().of(app, "sub")["addons"]


def test_foreverdb_ticks_on_its_own_records_only():
    """ForeverDB's feed also carries the PvP rank Syndicator or Altoholic
    saved (shipper extract_foreverdb, `source` says whose): that alone is
    no sign of ForeverDB, the way Altoholic ticks on its own /played and
    quests and not on a feed it shares."""
    rank = {"char": HERO, "feed": "wow-foreverdb", "kind": "pvp", "n": "1"}
    assert _ticks([{**rank, "source": "syndicator"}])["foreverdb"] is False
    assert _ticks([{**rank, "source": "altoholic"}])["foreverdb"] is False
    assert _ticks([{**rank, "source": "foreverdb"}])["foreverdb"] is True
    for kind in ("obs", "quest_pos", "kill_speed", "quest_kill_pace"):
        assert _ticks([{"feed": "wow-foreverdb", "kind": kind, "n": "2"}])["foreverdb"] is True, kind


def test_profiteer_ticks_on_its_own_scans_only():
    """Auctionator, ForeverDB and Forever Profiteer all write wow-prices:
    Profiteer ticks on the scans it made (house_from), never on the feed."""
    scan = {"char": HERO, "feed": "wow-prices", "n": "40"}
    assert _ticks([scan])["profiteer"] is False
    assert _ticks([{**scan, "house_from": "foreverdb"}])["profiteer"] is False
    assert _ticks([{**scan, "house_from": "profiteer"}])["profiteer"] is True
    # Altoholic's tick reads the same signals: its /played.
    played = {"char": HERO, "feed": "wow-character", "kind": "played", "source": "altoholic", "n": "1"}
    assert _ticks([played])["altoholic"] is True and _ticks([])["altoholic"] is False


# ---------------------------------------------------------------- the MCP's `missing`


@pytest.fixture
def ctx():
    gap = [("feed:=\"wow-setup\"", [{"_time": "2026-11-19T10:00:00Z", "addons": '{"polestar":"1","recorder":"1"}',
                                     "recorder_on": "true", "saved_chars": "1"}]),
           ("stats by (char, feed, source, kind, house_from, obs_box, obs_since) count() as n", [{"char": fakes.CHAR, "feed": f, "n": "5"}
                                                   for f in ("wow-level", "wow-recorder", "wow-dungeon")])]
    s = fakes.FakeStores(logs=gap + fakes.LOGS)
    reads._MISSING.clear()
    yield tools.Ctx(store=Store(vl_url=s.url, logs_filter='{component="wow"}'))
    s.close()


def test_mcp_answers_say_what_they_cant_see(ctx):
    out = tools.call(ctx, "levels", {"char": fakes.CHAR})
    assert [m["id"] for m in out["missing"]] == ["gear", "prices"]
    assert out["missing"][0] == {"id": "gear", "what": "your gear and your bags and quests you did before installing", "fix": "Add Altoholic.",
                                 "line": "Missing: your gear and your bags and quests you did before installing. Add Altoholic."}
    out = tools.call(ctx, "prices", {})
    assert out["char"] == fakes.CHAR and all("chars" not in m for m in out["missing"])
    # An explicit auction house carries the account's gaps even with a default character.
    out = tools.call(ctx, "prices", {"ruleset": "Normal", "faction": "Alliance"})
    assert out["char"] is None
    assert {m["id"] for m in out["missing"]} >= {"prices"} and all("chars" in m for m in out["missing"])


def test_mcp_answers_stand_when_the_store_cant_say(ctx):
    ctx.store.vl_url = "http://127.0.0.1:9"  # down: no list, the answer's own error as before
    with pytest.raises(tools.ToolError):
        tools.call(ctx, "levels", {"char": fakes.CHAR})


def test_first_name_rows_of_an_older_shipper_are_no_character_of_their_own():
    """A shipper up to 0.13.5 filed the combat log's rows (wow-combatlog, wow-player) under the first name
    alone (#393). The store keeps them; the account's list read them as one more character, without a realm,
    missing everything else. They are the one character of that first name."""
    q = store({HERO: [*EVERYTHING, "wow-combatlog"], "Hero": ["wow-combatlog", "wow-player"],
               "Other-Realm": ["wow-level", "wow-recorder"]},
              {HERO: ["questie"], "Other-Realm": ["questie"]}, {"addons": ALL_ADDONS})
    snap = missing.snapshot(q)
    assert sorted(snap["per"]) == [HERO, "Other-Realm"]
    assert {"wow-combatlog", "wow-player"} <= set(snap["per"][HERO])
    assert all("Hero" not in m["chars"] for m in missing.for_account(snap)["missing"])
    # Two characters of that first name: it can't be told, it stays apart.
    two = missing.snapshot(store({HERO: EVERYTHING, "Hero-Other": EVERYTHING, "Hero": ["wow-combatlog"]}))
    assert "Hero" in two["per"]
