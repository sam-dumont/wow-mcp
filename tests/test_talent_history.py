"""The talent history (owner, 2026-11-20): the last 3 weeks of Battle.net's
talent reads (every 2 hours), straight from vm-wow (23 days there), never
copied into a log store, a file, a bundle or a cache. What changed between
two reads: the points per tree before and after, the talents gained or
dropped. And the build in force at a fight, joined when asked (owner,
2026-11-29: a player on the required addons alone has no other build).

vm-wow is faked at the query_range level, shaped as VictoriaMetrics answers
(the exporter's series: wow_character_talent_points per tree,
wow_character_talent_rank per talent spell)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wow_forever_coach import account, redact, talents, views, wowsims
from wow_forever_coach.analysis import copies, pages
from wow_forever_coach.stores import Store

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
DAY, HOUR = 86400, 3600
T0 = int(NOW.timestamp()) - 20 * DAY  # three weeks back, give or take


def pts(tree, order, values):
    return {"metric": {"__name__": "wow_character_talent_points", "tree": tree, "order": str(order)},
            "values": [[t, str(v)] for t, v in values]}


def rank(spell, name, values):
    return {"metric": {"__name__": "wow_character_talent_rank", "spell_id": str(spell), "talent": name},
            "values": [[t, str(v)] for t, v in values]}


class FakeVM(Store):
    def __init__(self, series):
        super().__init__("http://vl.invalid", vm_url="http://vm.invalid", account_id=3)
        self.series, self.queries = series, []

    def profile_range(self, q, start, end, step):
        self.queries.append((q, step, end - start))
        name = q.split("(", 1)[1].split("{", 1)[0]
        return [s for s in self.series if s["metric"]["__name__"] == name]


# A priest levelling: day 0 Shadow 5 (Spirit Tap 5), day 1 the same, day 3
# a level (Improved SW:P 1), day 5 a respec into Discipline. Day 5's first
# sample lands while the read does: the new trees with the old talents too.
d0, d1, d3, d5 = T0, T0 + DAY, T0 + 3 * DAY, T0 + 5 * DAY
SERIES = [
    pts("Discipline", 0, [(d0, 0), (d1, 0), (d3, 0), (d5, 6), (d5 + HOUR, 6)]),
    pts("Shadow Magic", 1, [(d0, 5), (d1, 5), (d3, 6), (d5, 0), (d5 + HOUR, 0)]),
    pts("Holy", 2, [(d0, 0), (d1, 0), (d3, 0), (d5, 0), (d5 + HOUR, 0)]),
    rank(15270, "Spirit Tap", [(d0, 5), (d1, 5), (d3, 5), (d5, 5)]),  # gone with the respec
    rank(15275, "Improved Shadow Word: Pain", [(d3, 1), (d5, 1)]),
    # Classic ranks are spells of their own: rank 2 of Wand Specialization
    # is another series, the same talent.
    rank(14524, "Wand Specialization", [(d5, 1)]),
    rank(14525, "Wand Specialization", [(d5 + HOUR, 2)]),
    rank(14522, "Unbreakable Will", [(d5 + HOUR, 4)]),
]


def read(values):
    """The specializations part's refreshed series: at each sample, the time of the read it shows."""
    return {"metric": {"__name__": "wow_character_part_refreshed_timestamp_seconds", "part": "specializations"},
            "values": [[t, str(v)] for t, v in values]}


def at(t):
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_readings_one_per_change_of_build_for_the_callers_account():
    vm = FakeVM(SERIES)
    got = vm.talent_readings("Testpriest-Fixture", now=NOW)
    # Day 1 shows day 0's build: no reading of its own. Three builds, three readings.
    assert [r["t"] for r in got] == [at(d0), at(d3), at(d5 + HOUR)]
    day5 = got[-1]
    # The mixed sample (new trees, old talents) is passed over for the day's whole one.
    assert {k: v["rank"] for k, v in day5["ranks"].items()} == {"wand specialization": 2, "unbreakable will": 4}
    assert [t["tree"] for t in day5["trees"]] == ["Discipline", "Shadow Magic", "Holy"]
    # Every query names the account, hourly samples, the 3 weeks.
    assert all('account_id="3"' in q and 'character="Testpriest-Fixture"' in q for q, _, _ in vm.queries)
    assert {(step, span.days) for _, step, span in vm.queries} == {("1h", 21)}


def test_history_is_what_moved_newest_first():
    readings = FakeVM(SERIES).talent_readings("Testpriest-Fixture", now=NOW)
    ch = talents.history(None, "PRIEST", readings)
    assert [c["date"] for c in ch] == [readings[2]["t"][:10], readings[1]["t"][:10]]
    respec, level = ch
    assert [(t["tree"], t["points"]) for t in respec["before"]] == [("Discipline", 0), ("Shadow Magic", 6),
                                                                     ("Holy", 0)]
    assert [(t["tree"], t["points"]) for t in respec["after"]] == [("Discipline", 6), ("Shadow Magic", 0),
                                                                   ("Holy", 0)]
    assert {(g["name"], g["from"], g["to"]) for g in respec["gained"]} == {("Unbreakable Will", 0, 4),
                                                                          ("Wand Specialization", 0, 2)}
    assert {(g["name"], g["from"], g["to"]) for g in respec["dropped"]} == {("Spirit Tap", 5, 0),
                                                                           ("Improved Shadow Word: Pain", 1, 0)}
    assert [(g["name"], g["from"], g["to"]) for g in level["gained"]] == [("Improved Shadow Word: Pain", 0, 1)]
    assert level["dropped"] == []


# A read every 2 hours, a sample every hour: each sample shows the read before it.
R = [T0 + i * 2 * HOUR for i in range(12)]


def hourly(build_at_read, down=()):
    """(sample time, the read it shows, the points that read found), a sample
    every hour; none while the exporter is down (the reads of `down`)."""
    out = []
    for s in range(R[0], R[-1] + HOUR, HOUR):
        due = max(r for r in R if r <= s)
        if due not in down:
            out.append((s, due, build_at_read(due)))
    return out


def series(samples):
    return [pts("Discipline", 0, [(s, v) for s, _r, v in samples]),
            pts("Shadow Magic", 1, [(s, 5 - v) for s, _r, v in samples]),
            rank(14522, "Unbreakable Will", [(s, v) for s, _r, v in samples if v]),
            rank(15270, "Spirit Tap", [(s, 5 - v) for s, _r, v in samples if 5 - v]),
            read([(s, r) for s, r, _v in samples])]


def test_a_change_lies_between_two_real_reads():
    """The respec shows at the read of R[4]: it happened after the read of
    R[3], the last one with the old build. Two hours, whatever the hour the
    samples are taken at; not "some time that day"."""
    got = FakeVM(series(hourly(lambda r: 5 if r >= R[4] else 0))).talent_readings("Testpriest-Fixture", now=NOW)
    old, new = got
    assert (old["t"], old["until"], old["window_start"]) == (at(R[0]), at(R[3]), None)
    assert (new["window_start"], new["t"], new["window_s"], new["outage"]) == (at(R[3]), at(R[4]), 7200, False)
    assert new["until"] == at(R[-1]) and [t["points"] for t in new["trees"]] == [5, 0]


def test_an_outage_widens_the_window_and_says_so():
    """The exporter was down over the reads of R[4] to R[6]: the change is
    somewhere in 8 hours, and the reading says reads were missed."""
    down = (R[4], R[5], R[6])
    got = FakeVM(series(hourly(lambda r: 5 if r >= R[4] else 0, down=down))).talent_readings(
        "Testpriest-Fixture", now=NOW)
    new = got[-1]
    assert (new["window_start"], new["t"], new["window_s"], new["outage"]) == (at(R[3]), at(R[7]), 8 * HOUR, True)


def test_a_sample_with_no_read_time_is_dated_no_tighter_than_it_can_be():
    """An exporter without the part's refreshed series: a sample shows a read
    of the 2 hours before it, so the window starts that much earlier."""
    s = [x for x in series(hourly(lambda r: 5 if r >= R[4] else 0)) if "part" not in x["metric"]]
    new = FakeVM(s).talent_readings("Testpriest-Fixture", now=NOW)[-1]
    assert (new["window_start"], new["t"]) == (at(R[4] - HOUR - 2 * HOUR), at(R[4]))


def test_a_build_whose_ranks_never_add_up_is_still_read():
    """Battle.net doesn't list one talent: the ranks never add up to the
    points, sample after sample. That is the build, not a sample taken while
    a read landed, and its change is dated like any other."""
    s = [x for x in series(hourly(lambda r: 5 if r >= R[4] else 0)) if x["metric"].get("talent") != "Spirit Tap"]
    old, new = FakeVM(s).talent_readings("Testpriest-Fixture", now=NOW)
    assert old["ranks"] == {} and [t["points"] for t in old["trees"]] == [0, 5]
    assert (new["window_start"], new["t"], new["outage"]) == (at(R[3]), at(R[4]), False)


def test_asked_often_the_readings_are_worked_out_once_per_read_of_the_exporters(monkeypatch):
    """A private page or a tool may ask many times a minute. vm-wow is the
    only thing read (the exporter alone calls Battle.net), and its three
    range reads run once: again only when it holds a newer read of the
    character's talents, which moves every 2 hours at most. Another
    character, or another account, never gets these readings."""
    from wow_forever_coach import stores

    monkeypatch.setattr(stores, "_TALENT_READINGS", {})

    class Refreshed(FakeVM):
        stamp = R[5]

        def profile_query(self, q):
            self.queries.append((q, "instant", None))
            return [{"metric": {}, "value": [0, str(self.stamp)]}] if "part_refreshed" in q else []

    vm = Refreshed(series(hourly(lambda r: 5 if r >= R[4] else 0)))
    first = vm.talent_readings("Testpriest-Fixture")
    assert [vm.talent_readings("Testpriest-Fixture") for _ in range(5)] == [first] * 5 and len(first) == 2
    ranges = [q for q, step, _ in vm.queries if step == "1h"]
    assert len(ranges) == 3 and len(vm.queries) == 3 + 6  # one instant query a call, the range reads once
    first[0]["trees"].clear()  # a caller's own copy: the next answer is whole
    assert vm.talent_readings("Testpriest-Fixture")[0]["trees"]
    vm.stamp = R[6]  # the exporter read again
    vm.talent_readings("Testpriest-Fixture")
    assert len([q for q, step, _ in vm.queries if step == "1h"]) == 6
    vm.talent_readings("Othermage-Fixture")
    assert len([q for q, step, _ in vm.queries if step == "1h"]) == 9
    assert all("vm.invalid" in k[0] and k[1] == "3" for k in stores._TALENT_READINGS)


def test_a_rank_up_is_gained_and_a_rank_down_dropped():
    r = [{"t": "2026-11-01T23:00:00Z", "trees": [{"tree": "Fire", "points": 2}],
          "ranks": {"x": {"spell": 1, "name": "Ignite", "rank": 2}}},
         {"t": "2026-11-02T23:00:00Z", "trees": [{"tree": "Fire", "points": 3}],
          "ranks": {"x": {"spell": 2, "name": "Ignite", "rank": 3}}},
         {"t": "2026-11-03T23:00:00Z", "trees": [{"tree": "Fire", "points": 1}],
          "ranks": {"x": {"spell": 3, "name": "Ignite", "rank": 1}}}]
    down, up = talents.history(None, "MAGE", r)
    assert (up["gained"][0]["from"], up["gained"][0]["to"]) == (2, 3) and not up["dropped"]
    assert (down["dropped"][0]["from"], down["dropped"][0]["to"]) == (3, 1) and not down["gained"]


class Plain:
    """A Views store stand-in for the degraded cases."""

    TALENT_HISTORY_DAYS = 21

    def __init__(self, url="http://vm.invalid", readings=None, boom=False):
        self.profile_vm_url, self._r, self._boom = url, readings or [], boom

    def talent_readings(self, name, days):
        if self._boom:
            raise OSError("vm-wow down")
        return self._r


def hist(store):
    v = views.Views.__new__(views.Views)
    v.store = store
    # No stored history (no events): these cases are Battle.net's alone.
    v.layer_ask = lambda char: pages.asker(char, None)
    v.layer_copy = lambda char: None
    return v.talent_history("Testpriest-Fixture", "PRIEST")


def bnet(h: dict) -> dict:
    return next(s for s in h["sources"] if s["source"] == "battlenet")


def test_every_missing_source_says_one_honest_thing():
    """Degraded mode: never a blank. No Battle.net client on the site, no
    reading of the character, vm-wow down, or no change: each its own why."""
    assert (bnet(hist(Plain(url="")))["status"], bnet(hist(Plain(url="")))["why"]) == ("unavailable", "no_client")
    h = hist(Plain())
    assert bnet(h)["status"] == "no_events" and not h["available"] and h["why"] == "no_source"
    assert all(s["status"] == "no_events" for s in h["sources"] if s["source"] != "battlenet")
    assert bnet(hist(Plain(boom=True)))["why"] == "unreachable"
    one = [{"t": "2026-11-18T23:00:00Z", "trees": [{"tree": "Holy", "points": 3}], "ranks": {}}]
    h = hist(Plain(readings=one * 2))
    assert h["available"] and h["changes"] == [] and h["since"] == "2026-11-18T23:00:00Z" and h["why"] is None
    assert bnet(h)["status"] == "current"


def test_the_sealed_bundle_tells_the_changes_as_the_full_view_does():
    """The talent changes of a published page follow the full view's chain
    (owner, 2026-11-30): the sealed bundle's answer is talent_history's own,
    Battle.net's readings among its sources, read from vm-wow when the page
    is built, each change with its source and the answer with its build
    time (the page drops the Battle.net part of a bundle older than vm-wow's
    23 days: tests/test_talent_history_browser.py). The public bundle has
    them too, cut down to what its section draws: no builds (what a fight's
    build is read from), no addon hint. No card answer carries a history."""
    assert "talents" in redact.PUBLIC and "talent_history" not in json.dumps(redact.PUBLIC, default=str)
    assert "talents" in redact.ZOGZOG and "talent_history" not in json.dumps(redact.ZOGZOG, default=str)
    d = {"char": "X", "header": {}, "talent_history": {"changes": [{"date": "2026-11-01"}]}}
    for tier in (redact.public, redact.zogzog):
        assert "talent_history" not in json.dumps(tier("char", d))
    h = {**hist(Plain(readings=BNET)), "generated_at": "2026-11-30T08:00:00Z"}
    assert any(c["source"] == "battlenet" for c in h["changes"])
    for tier in (redact.zogzog, redact.public):
        out = tier("talents", h)
        assert out["generated_at"] == h["generated_at"] and "builds" not in out
        # The friends' page has each change's time; the public one its day only.
        when = "t" if tier is redact.zogzog else "date"
        assert [(c[when], c["source"], c["source_name"]) for c in out["changes"]] == [
            (c[when], c["source"], c["source_name"]) for c in h["changes"]]
        assert all(c["source_name"] and c[when] for c in out["changes"])
        if tier is redact.public:
            assert not {"t", "window_start", "window_s"} & {k for c in out["changes"] for k in c}
        said = next(s for s in out["sources"] if s["source"] == "battlenet")
        # The public page gets the source's state, never when it was last read.
        assert said["status"] == "current" and bool(said.get("last_read")) == (tier is redact.zogzog)
    assert "addon" not in redact.PUBLIC["talents"] and "builds" not in redact.PUBLIC["talents"]
    src = (Path(__file__).resolve().parents[1] / "wow_forever_coach" / "publish.py").read_text(encoding="utf-8")
    assert "th = app.talent_history(name)" in src and "live=False" not in src


def test_the_exporter_reads_the_build_daily_and_pushes_it_every_minute():
    """The history is vm-wow's own: it needs one reading a day per character
    (the profile pass) and every minute's push (an hourly sample over 3
    minutes finds one), as the exporter does by default."""
    from wow_forever_coach import exporter

    exporter.configure({"BNET_CLIENT_ID_FILE": "/x", "BNET_CLIENT_SECRET_FILE": "/y"})
    assert exporter.INTERVALS["profile"] <= DAY and exporter.PUSH_INTERVAL <= 60
    assert {"wow_character_talent_points", "wow_character_talent_rank"} <= set(exporter.PROFILE_SERIES)


# ------------------------------------------------------------ WoWSims Exporter


@pytest.fixture
def cat(monkeypatch):
    from tests.test_talents import TABLES

    c = talents.Catalog("http://wago.invalid", "wowf", None)
    c.data, c.checked = talents.catalog_from(lambda name: iter(TABLES.get(name, []))), time.time()
    monkeypatch.setattr(talents, "shared", lambda: c)
    return c.data


def test_the_addons_string_reads_back_to_talents(cat):
    got = wowsims.decode(cat, "PRIEST", "02500420103--00502")
    assert [(t["tree"], t["points"]) for t in got["trees"]] == [("Discipline", 17), ("Holy", 0), ("Shadow", 7)]
    assert got["ranks"]["spirit tap"]["rank"] == 5 and got["ranks"]["wand specialization"]["rank"] == 2
    # Never guessed: a digit past a tree's end, a rank above the talent's
    # maximum, a fourth tree, another shape.
    assert wowsims.decode(cat, "PRIEST", "0" * 18 + "1") is None
    assert wowsims.decode(cat, "PRIEST", "9") is None
    assert wowsims.decode(cat, "PRIEST", "1-1-1-1") is None
    assert wowsims.decode(cat, "PRIEST", "abc") is None
    assert wowsims.unrecorded(cat, "PRIEST") == []


class AddonViews(views.Views):
    """Views over canned wow-talents events (the state history, through the
    semantic layer) and Battle.net's current read."""

    def __init__(self, rows, store=None, bnet=None):
        self.store, self._bnet, self._aliases = store or Plain(url=""), bnet, {}
        ev = [{**r, "feed": "wow-talents", "char": "Testpriest-Fixture", "class": "PRIEST", "source": "wowsims",
               "source_id": f"talents:Testpriest-Fixture:{i}"} for i, r in enumerate(rows)]
        self._ask = pages.asker("Testpriest-Fixture", copies.build(ev, "Testpriest-Fixture") if ev else None)

    def layer_ask(self, char):
        return self._ask

    def layer_copy(self, char):
        return None  # the history worked out at each call: these cases change the Battle.net read under it

    def bnet_talents(self, char):
        return self._bnet


ROWS = [{"_time": "2026-09-01T20:00:00Z", "talents": "0050", "level": 12},
        {"_time": "2026-09-01T21:00:00Z", "talents": "0050", "level": 12},  # a gear save: no change
        {"_time": "2026-09-03T20:00:00Z", "talents": "0250", "level": 14},
        {"_time": "2026-10-10T20:00:00Z", "talents": "zz", "level": 20},  # unreadable: left out
        {"_time": "2026-11-18T20:00:00Z", "talents": "02500420103--00502", "level": 33}]


def test_the_addon_gives_every_change_without_battlenet(cat):
    h = AddonViews(ROWS).talent_history("Testpriest-Fixture", "PRIEST")
    ws = next(s for s in h["sources"] if s["source"] == "wowsims")
    assert h["available"] and ws["status"] == "current" and ws["last_read"] == "2026-11-18T20:00:00Z"
    assert [c["date"] for c in h["changes"]] == ["2026-11-18", "2026-09-03"]
    # 09-03: the old build read twice (reads); 11-18: the 09-03 build read once (first_seen).
    assert [(c["source"], c["basis"]) for c in h["changes"]] == [("wowsims", "first_seen"), ("wowsims", "reads")]
    assert [(g["name"], g["from"], g["to"]) for g in h["changes"][1]["gained"]] == [("Wand Specialization", 0, 2)]
    assert h["not_recorded"] == []


def test_a_talent_the_addon_cant_save_is_named(cat, monkeypatch):
    """The sim's trees miss a talent: the addon's string never has it. When
    Battle.net shows it learned, the page names it instead of dropping it."""
    full = wowsims.table()
    cut = {k: [list(t) for t in v] for k, v in full.items()}
    spirit_tap = next(d for sec in next(tr for tr in cat["trees"] if tr.get("class") == "PRIEST")["sections"]
                      for nd in sec["nodes"] if nd["spells"] and cat["spells"][nd["spells"][0]]["name"] == "Spirit Tap"
                      for d in nd["defs"])
    cut["PRIEST"] = [[d if d != spirit_tap else 1 for d in t] for t in cut["PRIEST"]]
    monkeypatch.setattr(wowsims, "table", lambda: cut)
    for bnet in ({"ranks": [{"spell": 15270, "rank": 5, "name": "Spirit Tap"}]},
                 {"ranks": [{"spell": 15270, "rank": 5, "name": None}]}):  # by spell id when unnamed
        h = AddonViews(ROWS, bnet=bnet).talent_history("Testpriest-Fixture", "PRIEST")
        assert h["not_recorded"] == ["Spirit Tap"], bnet
    # Not learned: nothing to say.
    assert AddonViews(ROWS, bnet={"ranks": []}).talent_history("Testpriest-Fixture", "PRIEST")["not_recorded"] == []


def test_without_the_addon_battlenet_and_the_one_step(cat):
    one = [{"t": "2026-11-18T23:00:00Z", "trees": [{"tree": "Holy", "points": 3}], "ranks": {}}]
    h = AddonViews([], store=Plain(readings=one * 2)).talent_history("Testpriest-Fixture", "PRIEST")
    assert bnet(h)["status"] == "current" and h["days"] == 21
    # The one addon of the suggested list with points per tree: ForeverDB,
    # never WoWSims Exporter (read when there, no longer suggested).
    fdb = next(a for a in account.steps()["addons"] if a["id"] == "foreverdb")
    assert h["addon"] == {"name": "ForeverDB", "url": fdb["url"], "then": fdb["then"]}


# ------------------------------------------------------------ the build at a fight


def reading(t, disc, shadow, until=None, window_start=None):
    w = (parse(t) - parse(window_start)).total_seconds() if window_start else None
    return {"t": t, "until": until or t, "window_start": window_start, "window_s": w and int(w),
            "outage": bool(w and w > 3 * HOUR),
            "trees": [{"tree": "Discipline", "points": disc, "order": 0}, {"tree": "Holy", "points": 0, "order": 1},
                      {"tree": "Shadow", "points": shadow, "order": 2}], "ranks": {}}


def parse(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00"))


def fight(t, dur=20.0, damage=400, kills=1):
    ms = int(parse(t).timestamp() * 1000)
    return {"_time": t, "char": "Testpriest-Fixture", "feed": "wow-fight", "source_id": f"fight:Testpriest-Fixture:{ms}",
            "rev": 2_000_009, "duration_s": dur, "active_s": dur, "damage": damage, "hits": 3, "kills": kills,
            "kill_npcs": [[1, kills]], "absorbed": 0, "creatures": []}


def read_by(source, basis, fights):
    """One line of a fight_builds row's `sources`."""
    return {"source": source, "basis": basis, "fights": fights}


class Counted(Plain):
    """Battle.net's readings, and how many times they were asked for."""

    asked = 0

    def talent_readings(self, name, days):
        self.asked += 1
        return self._r


class FightViews(AddonViews):
    """AddonViews with the combat log's fights in the same prepared copy."""

    def __init__(self, rows, fights, store=None):
        self.store, self._bnet, self._aliases = store or Plain(url=""), None, {}
        ev = [{**r, "feed": "wow-talents", "char": "Testpriest-Fixture", "class": "PRIEST", "source": "wowsims",
               "source_id": f"talents:Testpriest-Fixture:{i}"} for i, r in enumerate(rows)]
        self.copy = copies.build([*ev, *fights], "Testpriest-Fixture")
        self._ask = pages.asker("Testpriest-Fixture", self.copy)

    def layer_copy(self, char):
        return self.copy


# Battle.net: Shadow from the 10th, a respec to Discipline between the reads of the 12th 10:00 and 12:00.
BNET = [reading("2026-11-10T08:00:00Z", 0, 13, until="2026-11-12T10:00:00Z"),
        reading("2026-11-12T12:00:00Z", 13, 0, until="2026-11-14T12:00:00Z", window_start="2026-11-12T10:00:00Z")]
FIGHTS = [fight("2026-11-09T20:00:00Z"),  # before Battle.net's first read
          fight("2026-11-11T20:00:00Z", damage=600), fight("2026-11-11T20:05:00Z", damage=200, kills=0),
          fight("2026-11-12T11:00:00Z"),  # inside the change's window
          fight("2026-11-13T20:00:00Z", dur=10.0, damage=500),
          fight("2026-11-14T13:00:00Z")]  # after the newest read


def test_a_battlenet_change_is_shown_where_no_addon_read_covers_it(cat):
    """WoWSims Exporter saved on 09-01, 09-03 and 11-18. Battle.net's change
    of 09-02 lies between two of its reads (the addon tells that change
    itself, the same respec isn't listed twice); the one of 11-19, after its
    last save (17/0/7), is Battle.net's alone, a build past that save: listed,
    with its two reads."""
    covered = reading("2026-09-02T14:00:00Z", 3, 0, until="2026-11-19T10:00:00Z",
                      window_start="2026-09-02T12:00:00Z")
    after = reading("2026-11-19T12:00:00Z", 19, 7, window_start="2026-11-19T10:00:00Z")
    store = Plain(readings=[reading("2026-09-02T10:00:00Z", 0, 3, until="2026-09-02T12:00:00Z"), covered, after])
    h = AddonViews(ROWS, store=store).talent_history("Testpriest-Fixture", "PRIEST")
    [bn] = [c for c in h["changes"] if c["source"] == "battlenet"]
    assert (bn["t"], bn["basis"], bn["window_start"], bn["window_s"], bn["outage"]) == (
        "2026-11-19T12:00:00Z", "reads", "2026-11-19T10:00:00Z", 7200, False)
    assert h["changes"][0] == bn and {c["source"] for c in h["changes"][1:]} == {"wowsims"}
    assert bnet(h)["cadence"] == "every 2 hours" and "once a day" not in json.dumps(h)


def test_a_fight_gets_the_build_whose_reads_hold_it_whole(cat):
    """Required addons only: Battle.net is the one build source. A fight
    between two reads that showed a build has it, and so has one after the
    newest read (in force until a source says otherwise: 44 fights on the
    current build where the log had 52, A/B 2026-11-30); one inside the
    window the change fell in or before the first read has none, and says
    which. Two builds one after the other are the change's before and
    after."""
    v = FightViews([], FIGHTS, store=Plain(readings=BNET))
    got = v.fight_builds("Testpriest-Fixture", v.talent_history("Testpriest-Fixture", "PRIEST"))
    assert got["fights"] == 6 and got["sources"] == ["battlenet"]
    assert [(b["build"], b["spec"], b["sources"], b["fights"], b["kills"], b["dps"], b["s_per_kill"])
            for b in got["builds"]] == [("0/0/13", "Shadow", [read_by("battlenet", "reads", 2)], 2, 1, 20.0, 40.0),
                                        ("13/0/0", "Discipline", [read_by("battlenet", "reads", 1),
                                                                  read_by("battlenet", "in_force", 1)], 2, 2, 30.0,
                                         15.0)]
    assert {u["why"]: u["fights"] for u in got["unknown"]} == {"before_first_read": 1, "change_window": 1}
    assert all(u["means"] for u in got["unknown"])


def test_an_addons_build_comes_first_and_stands_while_nothing_moved_past_it(cat):
    """WoWSims Exporter read the whole build on 09-01 and 09-03: a fight
    between two saves of one build has it (reads), one after its newest save
    too while no other source stored a talent change since (in_force), and
    one between the saves of two builds has none. Battle.net is not asked."""
    fights = [fight("2026-09-01T20:30:00Z"), fight("2026-09-02T20:00:00Z"), fight("2026-09-04T20:00:00Z")]
    store = Counted(readings=BNET)
    v = FightViews(ROWS[:3], fights, store=store)
    got = v.fight_builds("Testpriest-Fixture", v.talent_history("Testpriest-Fixture", "PRIEST", live=False))
    assert [b["sources"] for b in got["builds"]] == [[read_by("wowsims", "reads", 1)],
                                                     [read_by("wowsims", "in_force", 1)]]
    assert [(u["why"], u["fights"]) for u in got["unknown"]] == [("change_window", 1)]
    assert store.asked == 0 and got["sources"] == ["wowsims"]


def test_asked_without_battlenet_the_history_takes_nothing_from_it(cat):
    """Where Battle.net may not be read (the MCP with the person's "Battle.net
    data to my AI" switch off: live=False), vm-wow is never asked, no change,
    source or build of Battle.net's is in the answer, and no fight gets one.
    No bundle holds the builds per fight."""
    store = Counted(readings=BNET)
    v = FightViews(ROWS, FIGHTS, store=store)
    h = v.talent_history("Testpriest-Fixture", "PRIEST", live=False)
    assert store.asked == 0 and "battlenet" not in json.dumps(h).lower() and h["builds"]
    got = v.fight_builds("Testpriest-Fixture", h)
    assert store.asked == 0 and "battlenet" not in json.dumps(got) and got["sources"] == ["wowsims"]
    src = (Path(__file__).resolve().parents[1] / "wow_forever_coach" / "publish.py").read_text(encoding="utf-8")
    assert "fight_builds" not in src


def test_one_build_is_one_build_whatever_the_source(cat):
    """ForeverDB read Discipline 2, Shadow 31 on the 10th and the 11th.
    Battle.net read the same build from the 10th to the 14th and spells it
    its own way: "Shadow Magic", and no line for Holy (0 points). Told in
    the client's three trees both are 2/0/31, Shadow: one build, no change,
    no disagreement, and the fights each source's read holds are one row
    that says who read it."""
    char = "Testpriest-Fixture"
    fdb = [{"_time": t, "feed": "wow-foreverdb", "kind": "talents", "char": char, "source": "foreverdb",
            "talents": "02--10542001251202051", "layout": "1a2b3c", "class": "PRIEST", "level": 43,
            "addon_version": "0.77.3", "fdb_v": 1, "source_id": f"foreverdb:talents:{char}:{i}"}
           for i, t in enumerate(("2026-11-10T20:00:00Z", "2026-11-11T20:00:00Z"))]
    bn = {"t": "2026-11-10T08:00:00Z", "until": "2026-11-14T12:00:00Z", "window_start": None, "window_s": None,
          "outage": False, "ranks": {}, "trees": [{"tree": "Discipline", "points": 2, "order": 0},
                                                  {"tree": "Shadow Magic", "points": 31, "order": 1}]}
    fights = [fight("2026-11-10T10:00:00Z"),  # before ForeverDB's first read: Battle.net's read holds it
              fight("2026-11-11T10:00:00Z"),  # between ForeverDB's two reads
              fight("2026-11-12T10:00:00Z")]  # after its newest, nothing moved since
    v = FightViews([], [*fdb, *fights], store=Plain(readings=[bn]))
    h = v.talent_history(char, "PRIEST")
    assert wowsims.tabs("PRIEST") == [s["name"] for s in talents.frame(cat, "PRIEST", {})["sections"]]
    assert {(b["source"], b["build"], b["spec"]) for b in h["builds"]} == {("foreverdb", "2/0/31", "Shadow"),
                                                                         ("battlenet", "2/0/31", "Shadow")}
    assert all([t["tree"] for t in b["trees"]] == ["Discipline", "Holy", "Shadow"] for b in h["builds"])
    assert h["disagree"] == [] and not [c for c in h["changes"] if c["source"] == "battlenet"]
    got = v.fight_builds(char, h)
    [row] = got["builds"]
    assert (row["build"], row["spec"], row["fights"], row["from"], row["until"]) == (
        "2/0/31", "Shadow", 3, "2026-11-10T08:00:00Z", "2026-11-14T12:00:00Z")
    assert row["sources"] == [read_by("foreverdb", "reads", 1), read_by("foreverdb", "in_force", 1),
                              read_by("battlenet", "reads", 1)]
    assert got["unknown"] == [] and got["sources"] == ["foreverdb", "battlenet"]


def test_an_addons_newest_build_yields_to_a_later_battlenet_read():
    """A respec in the middle of a session: ForeverDB saves at logout, so its
    newest build (31/0/0, read at 1000, nothing stored since) is the old
    one, while Battle.net read 31/0/0 until 5000 and 0/31/0 from 7200. A
    fight at 10000 was fought with 0/31/0, Battle.net's; one inside the
    window the change fell in has no build; one before Battle.net's last
    read of the old build keeps the addon's."""
    from wow_forever_coach import storemodels

    def span(source, build, t0, t1, **more):
        return {"source": source, "build": build, "from_t": float(t0), "until_t": float(t1), **more}

    builds = [span("foreverdb", "31/0/0", 100, 1000, open=True, status="current"),
              span("battlenet", "31/0/0", 500, 5000), span("battlenet", "0/31/0", 7200, 20000, open=True)]
    order = ("foreverdb", "wowsims", "battlenet")

    def at(a, b):
        x, basis, why = storemodels.build_at(a, b, builds, order)
        return (x or {}).get("source"), (x or {}).get("build"), basis, why

    assert at(10000, 10100) == ("battlenet", "0/31/0", "reads", None)
    assert at(6000, 6100) == (None, None, None, "source_outpaced")
    assert at(3000, 3100) == ("foreverdb", "31/0/0", "in_force", None)
    # After Battle.net's newest read its build stays in force, until a stored source says the talents
    # changed: the Recorder saw a talent spell learned at 20500 (to the second), so a fight before it
    # keeps the build and one after it has none.
    assert at(21000, 21100) == ("battlenet", "0/31/0", "in_force", None)
    learned = [(20500.0, 20500.0)]
    assert storemodels.build_at(20100, 20200, builds, order, learned)[1] == "in_force"
    assert storemodels.build_at(21000, 21100, builds, order, learned) == (None, None, "source_outpaced")
    assert storemodels.build_at(21000, 21100, builds[1:], order, learned) == (None, None, "after_newest_read")
    # No Battle.net at all (the switch off): the addon's build stands, as before.
    assert storemodels.build_at(10000, 10100, builds[:1], order)[1] == "in_force"


def lagging(bnet_readings, extra=()):
    """A production case of 2026-11-30, with placeholder names and days:
    ForeverDB captured 2/0/31 on the 8th and the 9th (10:39:35), then
    4/0/31 on the 10th at 11:51:14 (two points in Discipline). The Recorder
    went on recording after that capture (a weapon skill-up, nothing about
    talents), which is all it takes for ForeverDB's standing to read
    outpaced. Battle.net's profile lags the game."""
    char = "Testpriest-Fixture"
    fdb = [{"_time": t, "feed": "wow-foreverdb", "kind": "talents", "char": char, "source": "foreverdb",
            "talents": f"{disc}--10542001251202051", "layout": "1a2b3c", "class": "PRIEST", "level": 44,
            "addon_version": "0.77.3", "fdb_v": 1, "source_id": f"foreverdb:talents:{char}:{i}"}
           for i, (t, disc) in enumerate((("2026-11-08T08:44:39Z", "02"), ("2026-11-09T10:39:35Z", "02"),
                                          ("2026-11-10T11:51:14Z", "22")))]
    skill = [{"_time": t, "feed": "wow-recorder", "kind": "skill", "char": char, "skill_id": 228, "rank": rank,
              "max_rank": 220, "source_id": f"recorder:{char}:skill:{rank}"}
             for t, rank in (("2026-11-10T08:10:00Z", 200), ("2026-11-10T12:40:00Z", 201))]
    fights = [fight("2026-11-08T20:00:00Z"),  # between ForeverDB's two captures of 2/0/31
              fight("2026-11-09T20:00:00Z"), fight("2026-11-10T09:00:00Z"),  # inside the window the change fell in
              fight("2026-11-10T11:55:00Z"),  # after the capture, before Battle.net's read of 12:00
              fight("2026-11-10T13:00:00Z"), fight("2026-11-10T14:20:00Z")]  # after it
    v = FightViews([], [*fdb, *skill, *extra, *fights], store=Plain(readings=bnet_readings))
    h = v.talent_history(char, "PRIEST")
    return h, v.fight_builds(char, h)


def test_a_battlenet_read_never_puts_back_a_build_an_addon_has_moved_past(cat):
    """Battle.net read 2/0/31 at 12:00, nine minutes after ForeverDB captured
    4/0/31, and all 280 fights of the lab were filed under 2/0/31: the later
    read was taken for the newer truth, and ForeverDB's capture was set
    aside. A read that shows a build an addon's earlier capture
    has grown out of (no tree with more points, fewer in total) is the
    profile running late: no build for a fight, no change, and said. The
    fights after the capture have the addon's build; the ones inside the
    window the change fell in have none, since Battle.net showed the old
    build until after that window had closed and can't say where in it the
    points were spent."""
    h, got = lagging([reading("2026-11-08T08:00:00Z", 2, 31, until="2026-11-10T12:00:00Z")])
    src = {s["source"]: s for s in h["sources"]}
    assert src["foreverdb"]["status"] == "current"  # a skill-up the Recorder stored since says nothing of talents
    assert (src["battlenet"]["status"], src["battlenet"]["behind"]) == (
        "behind", {"source": "foreverdb", "build": "4/0/31", "read": "2026-11-10T11:51:14Z"})
    assert h["disagree"] == [{"kind": "talent_tree", "what": "Discipline", "behind": "battlenet",
                              "values": [{"source": "battlenet", "value": 2}, {"source": "foreverdb", "value": 4}]}]
    assert [(c["source"], c["t"], c["window_start"]) for c in h["changes"]] == [
        ("foreverdb", "2026-11-10T11:51:14Z", "2026-11-09T10:39:35Z")]
    assert [(b["build"], b["sources"], b["fights"]) for b in got["builds"]] == [
        ("2/0/31", [read_by("foreverdb", "reads", 1)], 1), ("4/0/31", [read_by("foreverdb", "in_force", 3)], 3)]
    assert [(u["why"], u["fights"]) for u in got["unknown"]] == [("change_window", 2)]


def test_battlenet_catching_up_is_no_second_change(cat):
    """Two hours later Battle.net reads 4/0/31 too. Between its two reads lies
    the profile catching up with a change ForeverDB already told with its
    own window, not a change at 14:00: not listed, nothing differs any
    more, and the fights are filed as before."""
    h, got = lagging([reading("2026-11-08T08:00:00Z", 2, 31, until="2026-11-10T12:00:00Z"),
                      reading("2026-11-10T14:00:00Z", 4, 31, window_start="2026-11-10T12:00:00Z")])
    assert [c["source"] for c in h["changes"]] == ["foreverdb"] and h["disagree"] == []
    assert bnet(h)["status"] == "current" and "behind" not in bnet(h)
    assert [(b["build"], b["fights"]) for b in got["builds"]] == [("2/0/31", 1), ("4/0/31", 3)]
    assert [(u["why"], u["fights"]) for u in got["unknown"]] == [("change_window", 2)]


def test_a_level_gained_after_the_capture_ends_the_build_in_force(cat):
    """What keeps an addon's newest build in force after its newest read is
    that no stored source says the talents may have moved: a talent change
    seen, or a level gained (a point to spend). The Recorder's ding at 13:30
    ends it: the fight before keeps 4/0/31, the one after has no build."""
    _, got = lagging([reading("2026-11-08T08:00:00Z", 2, 31, until="2026-11-10T12:00:00Z")],
                     extra=dings(("2026-11-10T08:05:00Z", 44), ("2026-11-10T13:30:00Z", 45)))
    assert [(b["build"], b["fights"]) for b in got["builds"]] == [("2/0/31", 1), ("4/0/31", 2)]
    assert {u["why"]: u["fights"] for u in got["unknown"]} == {"change_window": 2, "source_outpaced": 1}


def dings(*levels):
    """The Recorder's level records: the first is where its history starts, the rest are dings."""
    return [{"_time": t, "feed": "wow-recorder", "kind": "level", "char": "Testpriest-Fixture", "level": level,
             "source_id": f"recorder:Testpriest-Fixture:level:{level}"} for t, level in levels]


def test_fights_between_two_captures_are_placed_by_the_level_they_were_fought_at(cat):
    """A production shape: 33 points on the 9th, 35 on the 10th, and most of the
    fights between the two captures. Another stored source has the build
    there: the level at the fight, since a level gives its talent points
    (42: 33, 43: 34, 44: 35). At 42 the fight has the old build (it cannot
    have more); at 44 the new one, taken as spent at the ding; at 43 the
    build between, known because the whole gain is one talent. Basis
    `level`, never a read. None stays unknown."""
    h, got = lagging([reading("2026-11-08T08:00:00Z", 2, 31, until="2026-11-10T12:00:00Z")], extra=dings(
        ("2026-11-08T08:30:00Z", 42), ("2026-11-09T21:00:00Z", 43), ("2026-11-10T08:30:00Z", 44)))
    # 11-08 20:00 at 42 (between two reads of 2/0/31), 11-09 20:00 at 42, 11-10 09:00 at 44, then after the capture.
    assert [(b["build"], b["spec"], b["sources"], b["fights"]) for b in got["builds"]] == [
        ("2/0/31", "Shadow", [read_by("foreverdb", "reads", 1), read_by("foreverdb", "level", 1)], 2),
        ("4/0/31", "Shadow", [read_by("foreverdb", "in_force", 3), read_by("foreverdb", "level", 1)], 4)]
    assert got["unknown"] == []
    # A fight at 43, between the two dings: one more point in the one talent that gained.
    _, got = lagging([reading("2026-11-08T08:00:00Z", 2, 31, until="2026-11-10T12:00:00Z")], extra=[*dings(
        ("2026-11-08T08:30:00Z", 42), ("2026-11-09T21:00:00Z", 43), ("2026-11-10T08:30:00Z", 44)),
        fight("2026-11-09T22:00:00Z")])
    mid = got["builds"][1]
    assert (mid["build"], mid["spec"], mid["sources"], mid["fights"]) == (
        "3/0/31", "Shadow", [read_by("foreverdb", "level", 1)], 1)
    # No read ever showed it: its dates are the two captures around it.
    assert (mid["from"], mid["until"]) == ("2026-11-09T10:39:35Z", "2026-11-10T11:51:14Z")
    assert [b["build"] for b in got["builds"]] == ["2/0/31", "3/0/31", "4/0/31"] and got["unknown"] == []


def test_the_level_places_nothing_it_cannot_tell():
    """What the level can't say stays unknown, with the reason. Points gained
    in several talents: a level in between has no build (which came first
    is not known). A point already there and unspent at the old build's
    last capture: it was spent some other time than its ding. A respec in
    the window (points taken out of a tree). No level on the fight."""
    from wow_forever_coach import storemodels

    def span(source, build, t0, t1, **more):
        return {"source": source, "build": build, "from": str(t0), "until": str(t1), "from_t": float(t0),
                "until_t": float(t1), **more}

    order = ("foreverdb", "wowsims", "battlenet")
    fdb = [span("foreverdb", "2/0/31", 100, 1000), span("foreverdb", "4/0/31", 5000, 5000, open=True)]
    earned = {34: (2000.0, 2000.0), 35: (3000.0, 3000.0)}  # the dings to 43 and 44, inside the window

    def at(allowed, builds=fdb, earned=earned, one=frozenset({("foreverdb", 5000)})):
        x, basis, why = storemodels.build_at(1500, 1600, builds, order, (), earned, allowed, one)
        return (x or {}).get("build"), basis, why

    assert at(33) == ("2/0/31", "level", None) and at(35) == ("4/0/31", "level", None)
    assert at(34) == ("3/0/31", "level", None) and at(36) == ("4/0/31", "level", None)
    assert at(34, one=frozenset()) == (None, None, "talent_order")
    assert at(33, one=frozenset()) == ("2/0/31", "level", None)  # the old build's level needs no order
    assert at(None) == (None, None, "change_window")
    # The 34th point was earned at 500, before the last capture of 2/0/31, and was not in it.
    unspent = {34: (500.0, 500.0), 35: (3000.0, 3000.0)}
    assert at(35, earned=unspent) == (None, None, "change_window")
    assert at(35, earned={}) == (None, None, "change_window")  # no ding on record: not assumed
    respec = [span("foreverdb", "20/0/13", 100, 1000), span("foreverdb", "4/0/31", 5000, 5000, open=True)]
    assert at(35, builds=respec) == (None, None, "change_window")
    # A read comes first: Battle.net's two reads that hold the fight are not overruled by the level.
    held = [*fdb, span("battlenet", "2/0/31", 50, 1800)]
    assert storemodels.build_at(1500, 1600, held, order, (), earned, 35, frozenset())[1] == "reads"


def test_a_later_battlenet_build_with_a_tree_ahead_is_a_change_not_a_late_read():
    """Behind means the addon's build grew out of it. A read with more points
    in some tree than the capture had (a respec) is a change: the addon's
    newest build yields to it, as before."""
    from wow_forever_coach import storemodels

    def span(source, build, t0, t1, **more):
        return {"source": source, "build": build, "from": str(t0), "until": str(t1), "from_t": float(t0),
                "until_t": float(t1), **more}

    order = ("foreverdb", "wowsims", "battlenet")
    fdb = [span("foreverdb", "2/0/31", 100, 1000), span("foreverdb", "4/0/31", 5000, 5000, open=True)]
    late = storemodels.settle([*fdb, span("battlenet", "2/0/31", 50, 6000, open=True)], order[:2])
    assert late[-1]["behind"] == {"source": "foreverdb", "build": "4/0/31", "read": "5000"}
    assert late[-1]["held_until_t"] == 1000.0  # the addon's last read before the capture
    assert storemodels.build_at(5500, 5600, late, order)[:2] == (fdb[1], "in_force")
    assert storemodels.build_at(7000, 7100, late, order)[:2] == (fdb[1], "in_force")
    assert storemodels.build_at(3000, 3100, late, order) == (None, None, "change_window")
    assert storemodels.build_at(500, 600, late, order)[:2] == (fdb[0], "reads")
    respec = storemodels.settle([*fdb, span("battlenet", "2/0/31", 50, 4000),
                                 span("battlenet", "10/0/20", 6000, 8000, open=True)], order[:2])
    assert not any(x.get("behind") for x in respec)
    assert storemodels.build_at(7000, 7100, respec, order)[:2] == (respec[-1], "reads")
    assert storemodels.build_at(5500, 5600, respec, order) == (None, None, "source_outpaced")


def test_with_the_switch_off_the_tool_reads_no_battlenet_build(cat, monkeypatch):
    """"Battle.net data to my AI" off: the tool never asks vm-wow for the
    readings, the fights have no build, and the answer says Battle.net is
    off, not that there is no build. On: the builds, marked not keepable."""
    from types import SimpleNamespace

    from wow_forever_coach.mcp import classtools, reads
    from wow_forever_coach.mcp import tools as T

    store = Counted(readings=BNET)
    v = FightViews([], FIGHTS, store=store)
    monkeypatch.setattr(reads, "resolve_char", lambda ctx, args: "Testpriest-Fixture")
    monkeypatch.setattr(reads, "_views", lambda ctx: v)
    monkeypatch.setattr(classtools, "_who", lambda ctx, char: {"class": "PRIEST"})
    off = classtools.t_talent_changes(SimpleNamespace(bnet=False, store=SimpleNamespace(vm_url="http://vm.invalid")), {})
    assert store.asked == 0 and off["fight_builds"]["builds"] == []
    assert off["fight_builds"]["unknown"] == [{"why": "no_source", "means": "no source has read the whole build",
                                               "fights": 6, "kills": 5}]
    assert off["fight_builds"]["battlenet"] == {"status": "unavailable", "why": T.BNET_OFF}
    on = classtools.t_talent_changes(SimpleNamespace(bnet=True, store=SimpleNamespace(vm_url="http://vm.invalid")), {})
    assert store.asked == 1 and len(on["fight_builds"]["builds"]) == 2
    assert on["fight_builds"]["keepable"] is False and on["fight_builds"]["battlenet"]["status"] == "current"


def test_nothing_of_battlenets_reaches_the_prepared_tables(cat):
    """The standing rule (wow_forever_coach.analysis.prep: nothing from Battle.net):
    the prepared copy holds the same rows, byte for byte, before and after
    an answer that joined Battle.net's builds to its fights, and names
    Battle.net in no table."""
    v = FightViews(ROWS, FIGHTS, store=Plain(readings=BNET))

    def dump():
        names = [r[0] for r in v.copy.execute("SELECT table_name FROM information_schema.tables "
                                              "WHERE table_schema = 'main' ORDER BY 1").fetchall()]
        return json.dumps({n: v.copy.execute(f'SELECT * FROM "{n}"').fetchall() for n in names}, default=str)

    before = dump()
    h = v.talent_history("Testpriest-Fixture", "PRIEST")
    got = v.fight_builds("Testpriest-Fixture", h)
    assert any(s["source"] == "battlenet" for b in got["builds"] for s in b["sources"])  # it was in the answer
    assert dump() == before and "battlenet" not in before.lower().replace("battle.net", "")
    assert "fights" in before and '"sem_fight_builds"' not in before


def test_the_history_is_worked_out_once_per_copy_and_battle_net_read():
    """/api/fights reads the history per request to key its kept answer: on
    an unchanged copy and Battle.net read it is the kept one (no semantic
    question asked); a newer read works it out again; a vm-wow that didn't
    answer is said, and not kept."""
    import threading

    class Cp:
        lock, _kept, kept = threading.RLock(), {}, copies.Copy.kept

    made, read = [], {"at": 1.0}

    class St:
        profile_vm_url = "http://vm"

        def talent_read_at(self, char):
            if read["at"] is None:
                raise OSError("vm-wow down")
            return read["at"]

    class V(views.Views):
        def __init__(self):
            self.store = St()

        def layer_copy(self, char):
            return Cp()

        def _talent_history(self, char, cls, live=True):
            made.append(live)
            return {"sources": [{"source": "battlenet", "why": "unreachable" if len(made) == 2 else None}],
                    "_partial": len(made) == 2}

    v = V()
    assert v.talent_history("X", "PRIEST") == v.talent_history("X", "PRIEST")
    assert len(made) == 1
    read["at"] = 2.0  # the exporter read Battle.net again
    v.talent_history("X", "PRIEST")
    v.talent_history("X", "PRIEST")
    assert len(made) == 3  # the newer read's first answer said unreachable: not kept
    v.talent_history("X", "PRIEST")
    assert len(made) == 3
    read["at"] = None  # talent_read_at itself fails: worked out at each call, never kept
    v.talent_history("X", "PRIEST")
    v.talent_history("X", "PRIEST")
    assert len(made) == 5


def test_a_history_read_while_a_source_failed_is_not_kept(cat):
    """Battle.net's readings answered but its current talents didn't: the
    gap list is unknown, never kept as "nothing missing" until the next
    read. The next request works it out again."""
    import threading

    class Cp:
        lock, _kept, kept = threading.RLock(), {}, copies.Copy.kept

    class St(Plain):
        def talent_read_at(self, name):
            return 1.0

    one = [{"t": "2026-11-18T23:00:00Z", "trees": [{"tree": "Holy", "points": 3}], "ranks": {}}]
    asked = []

    class V(AddonViews):
        def layer_copy(self, char):
            return Cp()

        def bnet_talents(self, char):
            asked.append(1)
            return {"error": True} if len(asked) == 1 else {"ranks": []}

    v = V(ROWS, store=St(readings=one * 2))
    first = v.talent_history("Testpriest-Fixture", "PRIEST")
    assert "_partial" not in first
    v.talent_history("Testpriest-Fixture", "PRIEST")
    v.talent_history("Testpriest-Fixture", "PRIEST")
    assert len(asked) == 2  # worked out again after the failure, then kept
