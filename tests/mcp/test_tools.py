import json
import os
import re
import tempfile
import unittest
from datetime import UTC, datetime
from unittest import mock

from tests.mcp import fakes
from wowstats import route
from wowstats.mcp import tools
from wowstats.mcp.store import Store, parse_when


class ToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from wowstats.analysis import drive

        drive._WS.clear()  # the prep of another test's fixture character
        cls.fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
        cls.ctx = tools.Ctx(store=Store(vl_url=cls.fake.url, vm_url=cls.fake.url))

    @classmethod
    def tearDownClass(cls):
        cls.fake.close()

    def call(self, name, **args):
        return tools.call(self.ctx, name, args)

    def test_every_query_keeps_the_stream_filter_and_the_char(self):
        # The account-wide missing-sources read (wowstats.missing, every
        # character on purpose: `feed:*` and the shipper's setup) is left out; the character's events
        # (the semantic layer's prep) are read once and kept, so this reads
        # what the first call of a fresh fake sends.
        fake = fakes.FakeStores()
        self.addCleanup(fake.close)
        tools.call(tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url)), "zones", {"char": fakes.CHAR})
        qs = [q for q in fake.log_queries() if " feed:* " not in q and 'feed:="wow-setup"' not in q]
        self.assertTrue(qs)
        for q in qs:
            self.assertTrue(q.startswith("feed:wow-* "), q)
            # The prep's reads (the semantic layer) name both spellings of the character.
            self.assertTrue(f'char:="{fakes.CHAR}"' in q or f'"{fakes.CHAR}")' in q, q)

    def test_char_defaults_to_the_one_seen_last(self):
        out = self.call("character_summary")
        self.assertEqual(out["char"], fakes.CHAR)
        self.assertEqual(out["other_characters"], [fakes.ALT])

    def test_character_summary(self):
        out = self.call("character_summary", char=fakes.CHAR)
        self.assertIsNone(out["title"])  # no page behind this context
        self.assertEqual(out["level"], 14)
        self.assertEqual(out["xp"], 5200)  # the snapshot is newer than the recorder row
        self.assertEqual(out["xp_pct"], 42.3)
        self.assertEqual(out["gold"], "12g 34s 56c")
        self.assertEqual(out["time_in_level"], "25m")
        self.assertEqual(out["deaths"], 2)  # the rows `deaths` counts (fakes.DEATHS)
        # pace over levels 11-13: 30300 xp in 11100 s
        self.assertEqual(out["xp_per_hour_last_3_levels"], 9827)
        self.assertIsNotNone(out["eta_next_level"])

    def test_character_summary_of_every_character(self):
        # #714: one call, one row a character, the same numbers as each one's summary.
        out = self.call("character_summary", chars="all")
        rows = {r["char"]: r for r in out["characters"]}
        self.assertEqual(set(rows), {fakes.CHAR, fakes.ALT})
        one = self.call("character_summary", char=fakes.CHAR)
        self.assertEqual({k: rows[fakes.CHAR][k] for k in tools.SUMMARY_ROW}, {k: one[k] for k in tools.SUMMARY_ROW})
        # Each row says how old it is, from last_seen: the fixture's are weeks old, so stale, and the answer
        # says what that means.
        seen = next(c["last_seen"] for c in fakes.CHARS if c["char"] == fakes.ALT)
        days = (datetime.now(UTC) - datetime.fromisoformat(seen.replace("Z", "+00:00"))).days
        self.assertEqual((rows[fakes.ALT]["seen_days_ago"], rows[fakes.ALT]["stale"]), (days, days >= 7))
        self.assertTrue(out["stale_note"].startswith("stale:"))

    def test_levels(self):
        out = self.call("levels", char=fakes.CHAR, from_level=11)
        self.assertEqual([lv["level"] for lv in out["levels"]], [11, 12, 13, 14])
        self.assertTrue(out["levels"][-1]["partial"])
        self.assertEqual(out["levels"][-1]["seconds"], 1500)  # newest copy of the growing split
        self.assertEqual(out["slowest"], 12)
        self.assertEqual(out["median"], "55m")
        # #718: against the route, the level furthest over its plan.
        routed = [lv for lv in out["levels"] if "vs_route" in lv and not lv.get("partial")]
        if routed:
            worst = max(routed, key=lambda lv: float(lv["vs_route"][:-1]))
            self.assertEqual(out["slowest_vs_route"], {"level": worst["level"], "vs_route": worst["vs_route"]})
        else:
            self.assertNotIn("slowest_vs_route", out)

    def test_sessions(self):
        out = self.call("sessions", char=fakes.CHAR, since="2026-11-01")
        s = out["sessions"]
        # The 15th's death is a session of one record (fakes.DEATHS).
        self.assertEqual(len(s), 3)
        newest, older, _ = s
        self.assertTrue(newest["start"].startswith("2026-11-17T20:00"))
        self.assertEqual(newest["dungeons"], [{"name": "Ragefire Chasm", "dur": "30m"}])
        self.assertEqual(newest["grouped_with"], ["Thrall-Fixture"])
        self.assertEqual(newest["guide_steps"], 3)
        self.assertEqual(older["deaths"], 1)
        self.assertEqual(older["xp_gained"], 970)
        self.assertEqual(older["quests_turned_in"], 1)
        self.assertEqual(older["flights"], 1)
        self.assertEqual(older["levels"], "12->12")
        # #711: the range's totals in the same call, every session, not the page.
        t = out["totals"]
        self.assertEqual(t["sessions"], 3)
        self.assertEqual(t["deaths"], sum(x["deaths"] for x in s))
        self.assertEqual(t["xp_gained"], sum(x["xp_gained"] or 0 for x in s))
        page = self.call("sessions", char=fakes.CHAR, since="2026-11-01", limit=1, offset=1)
        self.assertEqual([x["start"] for x in page["sessions"]], [older["start"]])
        self.assertEqual((page["total"], page["next_offset"], page["totals"]), (3, 2, t))

    def test_zones(self):
        out = self.call("zones", char=fakes.CHAR)
        self.assertEqual(out["zones"][0]["zone"], "The Barrens")
        d = out["zones"][1]
        # 970 XP over 4980 s in Durotar (fakes.ZONE_RECS): 701.2 an hour; both
        # deaths there (fakes.DEATHS, as `deaths` counts them).
        self.assertEqual((d["zone"], d["xp"], d["deaths"], d["questing_xp_per_hour"]), ("Durotar", 970, 2, 701))

    def test_guide_steps(self):
        out = self.call("guide_steps", char=fakes.CHAR, guide="barrens")
        self.assertEqual([g["guide"] for g in out["guides"]], ["Barrens 12-15"])
        # The time on a step is the timeline's while the pointer showed it: step 6, shown from 20:50 to the
        # session's end. The shipper's timer put step 1's 20 minutes on step 2, the step it moved to.
        self.assertEqual(out["slowest_steps"][0]["step"], 6)
        how = {(s["how"], tuple(s["steps"])) for s in out["skipped"]}
        self.assertIn(("jumped", (3, 4, 5)), how)
        self.assertIn(("skipped", (7,)), how)
        self.assertEqual(out["guides"][0]["skipped"], 4)

    def test_deaths_dungeons_players(self):
        d = self.call("deaths", char=fakes.CHAR)
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["by_zone"], [{"zone": "Durotar", "n": 2}])
        r = self.call("dungeons", char=fakes.CHAR)
        self.assertEqual(r["runs"][0]["xp_per_hour"], 9000)
        p = self.call("players", char=fakes.CHAR)
        self.assertEqual(p["players"][0]["player"], "Thrall-Fixture")
        self.assertEqual(p["players"][0]["days"], 2)
        self.assertEqual(p["players"][0]["class"], "Shaman")
        self.assertNotIn(fakes.CHAR, [x["player"] for x in p["players"]])

    def test_prices(self):
        out = self.call("prices", item="linen")
        self.assertEqual(len(out["items"]), 1)
        i = out["items"][0]
        self.assertEqual((i["latest"], i["latest_high"], i["min"], i["scan_days"], i["change_vs_first"]),
                         ("0s 22c", "0s 40c", "0s 15c", 2, "0s 7c"))

    def test_prices_history_gives_an_items_every_scan_day_in_one_call(self):
        out = self.call("prices", item="linen", history=True)
        days = out["items"][0]["days"]
        self.assertEqual(len(days), out["items"][0]["scan_days"])
        self.assertEqual([d["day"] for d in days], sorted(d["day"] for d in days))
        self.assertEqual(days[-1]["low_copper"], out["items"][0]["latest_copper"])
        self.assertIn("days_are", out)
        with self.assertRaises(tools.ToolError):
            self.call("prices", history=True)  # the whole house's history: refused, an item first

    def test_prices_keep_the_scan_day_at_local_midnight(self):
        row = {"item_key": "4338", "item_id": "4338", "item_name": "Mageweave Cloth", "ruleset": "PvE",
               "faction": "Alliance", "t": "2026-12-02T23:00:00Z", "price_copper": 500}
        for field, expected in [({"scan_day": "2026-12-03"}, "2026-12-03"), ({}, "2026-12-02")]:
            with self.subTest(field=field), mock.patch("wowstats.ahshared.scans", return_value=[row | field]):
                item = self.call("prices", item="4338", ruleset="PvE", faction="Alliance")["items"][0]
                self.assertEqual((item["latest_day"], item["latest_copper"]), (expected, 500))

    def test_market_is_not_an_mcp_tool(self):
        self.assertNotIn("market", [t.name for t in tools.TOOLS])
        with self.assertRaises(KeyError):
            self.call("market")

    def test_market(self):
        before = len(self.fake.queries)
        out = tools.call(self.ctx, "market", {}, (tools.MARKET,))
        self.assertEqual(out["retail_token_gold"], 251235)
        self.assertEqual(out["retail_token_change_7d"], 1235)
        self.assertEqual(out["rulesets"], [{"name": "Forever", "up": True}])
        self.assertNotIn("items", out)  # no Auction House API (owner's rule, 2026-11-20)
        self.assertFalse(any("auction" in q.get("query", "") for q in self.fake.queries[before:]))

    def test_route_reference_off_says_what_instead(self):
        with mock.patch.dict(os.environ, {"ROUTE_REFERENCE_FILE": "off"}):
            out = self.call("route_reference")
        self.assertFalse(out["available"])
        self.assertIn("own previous levels", out["instead"])

    def test_route_reference_from_a_players_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"schema": 1, "source": "forge judge",
                       "guides": {"Barrens 12-15": {"seconds": 1200, "start_level": 12, "end_level": 15}},
                       "levels": {"Alliance": {"12": {"seconds": 2400, "min_s": 2000, "max_s": 2800}}}}, f)
        try:
            with mock.patch.dict(os.environ, {"ROUTE_REFERENCE_FILE": f.name}):
                out = self.call("route_reference", level=12, guide="barrens")
                steps = self.call("guide_steps", char=fakes.CHAR, guide="barrens")
        finally:
            os.unlink(f.name)
        self.assertEqual(out["level"]["expected_s"], 2400)
        self.assertEqual(out["guide"]["seconds"], 1200)
        self.assertEqual(steps["guides"][0]["expected"], "20m")
        self.assertEqual(steps["guides"][0]["vs_expected"], "275%")  # the timeline's time on its steps
        route._cached = None

    def test_bad_arguments(self):
        with self.assertRaises(tools.ToolError):
            self.call("zones", nope=1)
        with self.assertRaises(tools.ToolError):
            self.call("sessions", since="last tuesday")
        with self.assertRaises(KeyError):
            tools.call(self.ctx, "drop_tables", {})

    def test_store_down_is_a_tool_error(self):
        ctx = tools.Ctx(store=Store(vl_url="http://127.0.0.1:9", timeout=2))
        with self.assertRaises(tools.ToolError) as e:
            tools.call(ctx, "levels", {"char": "X-Y"})
        # A request id, never the store's address (2026-11-20 server review, info 2)
        self.assertNotIn("127.0.0.1", str(e.exception))
        self.assertIn("request", str(e.exception))

    def test_parse_when(self):
        now = datetime(2026, 11, 18, 12, tzinfo=UTC)
        self.assertEqual(parse_when("36h", now, now).isoformat(), "2026-11-17T00:00:00+00:00")
        self.assertEqual(parse_when("2026-11-01", now, now).isoformat(), "2026-11-01T00:00:00+00:00")
        self.assertIs(parse_when("", now, now), now)


class GearToolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = fakes.FakeStores()
        cls.ctx = tools.Ctx(store=Store(vl_url=cls.fake.url))

    @classmethod
    def tearDownClass(cls):
        cls.fake.close()

    def test_gear(self):
        out = tools.call(self.ctx, "gear", {"char": fakes.CHAR})
        self.assertEqual((out["level"], out["class"], out["spec"]), (14, "PRIEST", "Shadow"))
        self.assertEqual(out["source"]["name"], "wow-stats gear weights")
        # The default and PvP below 60 score with the levelling weights; PvE asked below 60 with the
        # spec's level-60 PvE weights, said to be the set to keep (coaching step 5, F41).
        self.assertNotIn("mode_bank", out)
        for mode in ("pve", "pvp"):
            result = tools.call(self.ctx, "gear", {"char": fakes.CHAR, "mode": mode})
            self.assertEqual(result["score_source"], result["source"])
            if mode == "pvp":
                self.assertEqual(result["source"], out["source"])
            else:
                self.assertNotEqual(result["source"], out["source"])
                self.assertTrue(result["mode_bank"])
        self.assertIn("because you picked Shadow in", out["spec_from"])
        self.assertEqual(len(out["slots"]), 17)
        chest = next(s for s in out["slots"] if s["slot"] == "Chest")
        self.assertEqual(chest["worn"], "Neophyte's Robe")
        ups = out["next_upgrades"]
        self.assertTrue(ups and len(ups) <= 10)
        for u in ups:
            self.assertTrue(u["where"] and (u["gain_points"] or 0) > 0, u)
            self.assertLessEqual(u["level"], 17)
        # Horde quests only; the quest handed in gives nothing any more.
        self.assertFalse(any("1884" in w for u in ups for w in u["where"]))
        # What the bags and the bank hold comes first, an equip away (fakes.BAGS),
        # in the advice's order (the slot furthest from BiS first).
        self.assertEqual(sorted((u["item"], u["where"]) for u in ups[:2]),
                         [("Adept's Gloves", ["in your bags: equip it"]),
                          ("Seer's Cuffs", ["in your bank: take it out at a banker and equip it"])])
        # The badge: the item's share of BiS and the change from the worn one
        # (so the worn one's share is the difference).
        held = [u["bis_pct"] - u["delta_pct"] for u in ups[:2]]
        self.assertEqual(held, sorted(held))
        self.assertTrue(all(s["worn_standing"] is None or s["worn_standing"] == "BiS"
                            or re.fullmatch(r"\d+% of BiS(, 2nd best)?", s["worn_standing"]) for s in out["slots"]))
        # The colour goes by the share, as the page's: never by "2nd".
        self.assertTrue(all(s["worn_tier"] in (None, "bis", "epic", "rare") for s in out["slots"]))
        self.assertTrue(out["standing_against"].startswith("Best you can get at your level"))
        # Each weapon setup's best on its own, and where the weights come from.
        self.assertTrue(out["weapon_setups"])
        self.assertTrue({x["setup"] for x in out["weapon_setups"]} <= {"two-hander", "main hand + off hand"})
        self.assertTrue(out["weights_from"]["label"])
        # Every upgrade says who it's built for, the same label as the page
        # (wowstats.gearfit), and the list is ranked on rank_points.
        self.assertEqual(out["role"], "caster")
        for u in ups:
            self.assertIn(u["fit"]["for_you"], ("yes", "any", "spec", "class"), u)
            self.assertTrue(u["fit"]["says"], u)
            self.assertLessEqual(u["rank_points"], u["gain_points"] + 0.01)
        holy = tools.call(self.ctx, "gear", {"char": fakes.CHAR, "spec": "holy", "limit": 3})
        self.assertEqual(holy["spec"], "Holy (healer)")
        self.assertIn("you picked it on this page", holy["spec_from"])
        self.assertLessEqual(len(holy["next_upgrades"]), 3)

    def test_gear_without_a_sheet_says_so(self):
        # No Syndicator sheet: an answer, never an error (degraded mode,
        # tests/test_degraded.py): the best for the level when the class is
        # known, else why and what unlocks it.
        fake = fakes.FakeStores(raw=fakes.raw_but("wow-gear"), logs=[r for r in fakes.LOGS if r[1] is not fakes.GEAR])
        try:
            out = tools.call(tools.Ctx(store=Store(vl_url=fake.url)), "gear", {"char": fakes.CHAR})
            self.assertIn("Altoholic", out["unlock"])
            self.assertTrue(out.get("estimated") or "no character sheet" in out.get("why", ""))
        finally:
            fake.close()


class SchemaTest(unittest.TestCase):
    def test_schemas_are_closed_objects_and_names_unique(self):
        names = [t.name for t in tools.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for t in tools.TOOLS:
            s = t.input_schema
            self.assertEqual(s["type"], "object")
            self.assertFalse(s["additionalProperties"])


if __name__ == "__main__":
    unittest.main()


class TitleTest(unittest.TestCase):
    def test_the_summary_says_what_the_page_says(self):
        """character_summary's title is the page's own line (ui.App.title),
        not a second rendering of it."""
        fake = fakes.FakeStores()
        try:
            asked = []
            ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url),
                            title=lambda c: asked.append(c) or "Priest · Discipline 16/7/0 (levelling Shadow)")
            out = tools.call(ctx, "character_summary", {"char": fakes.CHAR})
            self.assertEqual(out["title"], "Priest · Discipline 16/7/0 (levelling Shadow)")
            self.assertEqual(asked, [fakes.CHAR])
        finally:
            fake.close()


class EmptyAccountTest(unittest.TestCase):
    """A session signed in as an account with no data says which account."""

    class Empty:
        def logs(self, query, start=None, end=None, limit=None):
            return []

    def test_the_message_names_who_is_signed_in(self):
        ctx = tools.Ctx(store=self.Empty(), who="sample-slug")
        with self.assertRaises(tools.ToolError) as e:
            tools.resolve_char(ctx, {})
        self.assertEqual(str(e.exception), "No character has any events yet for sample-slug. If that isn't you, "
                                           "sign in again with the account that ships your data.")

    def test_a_one_person_install_keeps_the_shipper_hint(self):
        with self.assertRaises(tools.ToolError) as e:
            tools.resolve_char(tools.Ctx(store=self.Empty()), {})
        self.assertIn("is the shipper sending?", str(e.exception))


def test_deaths_say_the_level_the_layer_places_them_at():
    """A death record without a level of its own (the Recorder's current
    records: live 0.13.5 listed level null on every recent death while
    by_level counted them): each row's level is the layer's, the one
    by_level counts."""
    from wowstats.analysis import drive

    bare = [{k: v for k, v in r.items() if k != "level"} for r in fakes.DEATHS]
    layer = [r for r in fakes.LAYER if r.get("kind") != "death"] + [
        {**r, "feed": "wow-recorder", "kind": "death", "char": fakes.CHAR} for r in bare]
    logs = [(q, layer if rows is fakes.LAYER else bare if rows is fakes.DEATHS else rows) for q, rows in fakes.LOGS]
    drive._WS.clear()
    fake = fakes.FakeStores(logs=fakes.PREP + logs)
    try:
        d = tools.call(tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url)), "deaths", {"char": fakes.CHAR})
    finally:
        fake.close()
        drive._WS.clear()
    levels = [r["level"] for r in d["recent"]]
    assert levels and None not in levels
    counted: dict[str, int] = {}
    for lv in levels:
        counted[str(lv)] = counted.get(str(lv), 0) + 1
    assert counted == d["by_level"]


def test_gear_scores_a_worn_random_suffix_on_battlenet_stats_like_the_page():
    """One item, one gain: `gear` and the page read the same inputs
    (Views.gear_inputs). Live 0.13.5 gave a belt +8.2 in `gear` and 5.7 in
    the options: the MCP's own builder read Battle.net's worn stats from a
    store that has no equipment read, so a worn random-suffix item fell to
    its likely suffix there and its real stats on the page. A Battle.net
    read that fails says so (`worn_stats`) instead of silently guessing."""
    import json as _json

    from wowstats.analysis import drive

    robe = {"slot": 5, "item_id": 9748, "name": "Simple Robe of the Owl"}
    gear_rows = [{**g, "items": _json.dumps([robe, {"slot": 16, "item_id": 36, "name": "Worn Mace"}])}
                 for g in fakes.GEAR]
    raw = [({**r, "items": gear_rows[0]["items"]} if r.get("feed") == "wow-gear" else r) for r in fakes.RAW]
    logs = [(q, gear_rows if rows is fakes.GEAR else rows) for q, rows in fakes.LOGS]
    now = __import__("time").time()
    metrics = [("refreshed_timestamp", [fakes._vec({"character": fakes.CHAR}, now - 3600)]),
               ("wow_character_equipped_stat", [fakes._vec({"slot": "chest", "stat": "INTELLECT"}, 9),
                                                fakes._vec({"slot": "chest", "stat": "SPIRIT"}, 9)]),
               ("wow_character_equipped{", [fakes._vec({"slot": "chest"}, 9748)]), *fakes.METRICS]
    drive._WS.clear()
    fake = fakes.FakeStores(logs=fakes.PREP + logs, metrics=metrics, raw=raw)
    try:
        ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
        mcp = tools.call(ctx, "gear", {"char": fakes.CHAR, "limit": 40})
        page = tools._views(ctx).gear(fakes.CHAR)
    finally:
        fake.close()
        drive._WS.clear()
    chest = next(s for s in mcp["slots"] if s["slot"] == "Chest")
    assert chest["worn"] == "Simple Robe of the Owl" and chest["worn_standing"] is not None
    assert mcp["worn_stats"]["state"] == "complete"
    on_page = next(x for x in page["slots"] if x["slot"] == 5)
    assert chest["worn_standing"] == (on_page.get("standing") or {}).get("label")
    # The robe's real 9 intellect and 9 spirit on both sides: the same best item now and the same gain
    # (whether one beats it moves with the levelling weights: read, not pinned).
    mine, theirs = chest["best_now"], on_page["best"]
    assert (mine is None) == (theirs is None)
    if mine:
        assert mine["item_id"] == theirs["item_id"] and mine["gain_points"] == theirs["gain"]


def test_route_reference_is_per_class_without_a_level():
    """With a class and no level the table was the side's median under the
    class's name, the same for all nine. It is the class's own (what a
    `level` lookup answers), and class_totals has every class's whole route
    in the one answer, each the sum of its own levels."""
    ref = route._load(next(p for p in route.BUNDLED if p.exists()))
    hunter = ref.lookup({"class": "Hunter", "faction": "Alliance"})
    warrior = ref.lookup({"class": "Warrior", "faction": "Alliance"})
    assert hunter["levels_basis"].startswith("Hunter") and hunter["levels"] != warrior["levels"]
    assert hunter["levels"]["Alliance"]["30"]["expected"] == ref.level(30, "Alliance", "Hunter")["expected"]
    totals = warrior["class_totals"]["Alliance"]
    assert len(totals) == 9 and list(totals)[0] == "HUNTER" and list(totals)[-1] == "WARRIOR"
    assert totals["WARRIOR"]["expected_s"] == sum(
        ref.level(int(lv), "Alliance", "Warrior")["expected_s"] for lv in ref.levels["Alliance"])
    assert ref.lookup({})["levels_basis"] == "median over races and classes"
