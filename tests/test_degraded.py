"""What is lost without each data source, and what the coach says instead
(owner, 2026-11-29: "The goal is not to say every combination works. The
goal is to identify what we lose if we don't have the full data").

LOSSES is the statement, one row per source that can be missing or late:
the coverage entry and Missing line that say so, the answers' fields that
go unknown or become an estimate, and the answers that must not move. One
test reads each row, on the short history (tests/degraded.py SHORT_FROM)
and one event store: a row reads the fields it names, never the whole
product.

The whole product is walked twice only (every page's API, every MCP tool):
with the two required addons alone, the sum of the losses, and with
everything installed, on the whole demo.

The plan's and the price's rungs are tests/test_degraded_plan.py and
tests/test_degraded_price.py; which rows a scenario keeps is
tests/test_degraded_feeds.py."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests import degraded as D
from wow_forever_coach import coverage, ui
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import planner

# The demo days are fixed: read them on the demo's clock, not the wall clock.
pytestmark = pytest.mark.usefixtures("demo_clock")

# Tools that take no character or need a free-form input of their own.
SKIP_TOOLS = {"propose_finding", "analysis_submit", "check_plan", "kb_get", "kb_lookup", "kb_rule", "kb_topics",
              "kb_search", "route_reference", "play_sql", "query_metric"}


# ---------------------------------------------------------------- the loss table


class _Want:
    """A named check of one field, so a row reads as a sentence."""

    def __init__(self, name: str, ok):
        self.name, self.ok = name, ok

    def __repr__(self) -> str:
        return self.name


ABSENT = _Want("no such key", lambda v: v is ABSENT)
UNKNOWN = _Want("unknown (None, never a 0)", lambda v: v is None)
NOTHING = _Want("an empty list", lambda v: v == [])
SOMETHING = _Want("something", lambda v: v is not ABSENT and bool(v))
# Without scans the one gold option left is selling what the bags and bank hold (when read), at vendor prices.
HELD_AT_VENDOR = _Want("nothing, or only the held stacks at vendor prices",
                       lambda v: [o.get("from") for o in v or []] in ([], ["your bags and bank: at vendor prices"]))


def says(*words: str, never: tuple[str, ...] = ()) -> _Want:
    return _Want(f"says {words}" + (f", never {never}" if never else ""),
                 lambda v: isinstance(v, str) and all(w in v for w in words) and not any(w in v for w in never))


def every(key: str) -> _Want:
    return _Want(f"entries, every one {key}", lambda v: bool(v) and all(x.get(key) for x in v))


@dataclass(frozen=True)
class Loss:
    """One source missing: `coverage` {source: (state, fix)} for each entry
    that differs from `against`'s (every other entry must equal it), with
    `gaps` {source: how many}; `missing`, the page's Missing lines, whole;
    `lost` (answer, field, what it reads now), each differing from
    `against`'s value; `kept` (answer, field), each equal to it. An answer is
    an MCP tool by name, or `page:` and a page's API."""

    what: str
    coverage: dict
    missing: dict
    lost: tuple = ()
    kept: tuple = ()
    gaps: dict | None = None
    against: str = "full"


ADD_RECORDER = "Add Polestar Recorder."
ADD_ALTOHOLIC = "Add Altoholic."
ADD_AUCTIONATOR = "Add Auctionator."
TICK_ALTOHOLIC = "Tick Altoholic in AddOns at character select, log in with this character, then log out."
RELOAD = "Log in with this character, then log out or type /reload once."
A_QUEST = "Finish a quest with this character, then log out or type /reload once."
# No setup report (a shipper from before it): the wait first, then what to check.
CHECK = " Still nothing after that? Check that {} is installed and ticked in AddOns at character select."
NO_PLAY_LINE = "Missing: play sessions, zones, deaths and loot. "
NO_QUESTS_LINE = "Missing: quests you did before installing. "
NO_PRICES_LINE = "Missing: auction prices. "
UNLOCK_ADD = "Add Polestar's Recorder, then switch it on (/psrec on, then /reload) for a step-by-step plan."
UNLOCK_ON = "Switch on Polestar's Recorder (/psrec on, then /reload) for a step-by-step plan."
NO_BAGS = (("inventory", "items", NOTHING), ("inventory", "bags_at", UNKNOWN), ("inventory", "total_items", UNKNOWN),
           ("inventory", "note", says("no bags read yet")))
NO_WORN = (("page:gear", "estimated", True), ("page:gear", "unlock", says("Altoholic", never=("Syndicator",))),
           ("gear", "estimated", True), ("gear", "worn_items_from", ABSENT), ("gear", "note", says("isn't known")),
           ("gear", "gear_score", UNKNOWN),
           ("gear", "unlock", TICK_ALTOHOLIC))
NO_PRICES = (("prices", "items", NOTHING), ("prices", "house", UNKNOWN), ("prices", "total", UNKNOWN),
             ("prices", "note", says("No scan available", "selected house and time range")), ("gear", "buy_now", NOTHING),
             ("mount_goal", "gold_options", HELD_AT_VENDOR))
# next_step's auction house errand left this list with Polestar v0.5.0: it shows only when the plan's next
# hours pass a town with an auction house, and the rebuilt route no longer does at the demo's position.
# What only the Recorder gives: deaths, zones, guide steps, sessions, the time in the level.
# The gear score's part the combat log gives: an effect priced from your own fights (wow_forever_coach.itemeffects;
# the demo priest's Talisman of Arathor, a 308 absorb on use, is 11.1 stamina from them, 8.86 points).
FROM_FIGHTS = _Want("another score: an effect priced from the combat log's fights moved",
                    lambda v: isinstance(v, int | float) and v > 0)
NO_PLAY = (("deaths", "total", UNKNOWN), ("deaths", "note", says("unknown, not 0")), ("deaths", "recent", NOTHING),
           ("character_summary", "deaths", UNKNOWN), ("character_summary", "time_in_level", UNKNOWN),
           ("zones", "zones", NOTHING), ("zones", "zones_total", UNKNOWN), ("guide_steps", "guides", NOTHING), ("guide_steps", "median_step", UNKNOWN),
           ("sessions", "estimated", True), ("sessions", "unlock", says("/psrec on")),
           ("page:journal", "sessions", every("estimated")),
           ("plan_session", "estimated", True), ("next_step", "estimated", True))

LOSSES = {
    # ---- the Recorder (required; its switch is off until /psrec on)
    "no-recorder": Loss(
        "Polestar's Recorder never installed",
        {"recorder": ("unavailable", ADD_RECORDER)}, {"play": NO_PLAY_LINE + ADD_RECORDER},
        # Without the Recorder 3 of the level's fights have no level: the absorb's pull cycle reads
        # 64.55 s, not 64.73 (fight_measures), so the score moves by 0.03.
        lost=(*NO_PLAY, ("plan_session", "unlock", UNLOCK_ADD), ("gear", "gear_score", FROM_FIGHTS)),
        kept=(("character_summary", "level"), ("levels", "median"))),
    "recorder-off": Loss(
        "the Recorder installed, its switch never turned on: what no-recorder loses, another fix",
        {"recorder": ("unavailable", coverage.RECORDER_OFF_FIX)}, {"play": NO_PLAY_LINE + coverage.RECORDER_OFF_FIX},
        lost=(("deaths", "total", UNKNOWN), ("plan_session", "unlock", UNLOCK_ON), ("next_step", "unlock", UNLOCK_ON)),
        kept=(("character_summary", "level"),)),
    "recorder-gap": Loss(
        "the Recorder off for an hour of one evening",
        {"recorder": ("partial", None)}, {}, gaps={"recorder": 1},
        kept=(("character_summary", "level"), ("levels", "median"))),
    # ---- Polestar's level splits (required)
    "split-missing": Loss(
        "one finished level without Polestar's split",
        {"polestar": ("partial", None)}, {}, gaps={"polestar": 1},
        lost=(("character_summary", "xp_per_hour_last_3_levels", UNKNOWN),
              ("character_summary", "eta_next_level", UNKNOWN), ("character_summary", "avg_last_5_levels", UNKNOWN),
              ("levels", "no_split", SOMETHING)),
        kept=(("deaths", "total"), ("gear", "gear_score"))),
    # ---- the worn items and the bags (Altoholic, ForeverDB or Syndicator)
    "no-syndicator": Loss(
        "no addon saved the worn items or the bags (Altoholic installed: it has not read the character yet)",
        {"gear": ("unavailable", RELOAD)}, {"gear,bags": "Missing: your gear and your bags. " + RELOAD},
        lost=(*NO_WORN, *NO_BAGS, ("gear", "next_upgrades", SOMETHING)),
        kept=(("deaths", "total"), ("character_summary", "level"))),
    "foreverdb": Loss(
        "ForeverDB beside the required addons: its worn items end the estimate, the bags stay missing",
        {"foreverdb_armory": ("complete", None), "gear": ("partial", ADD_ALTOHOLIC)},
        {"bags,quests": "Missing: your bags and quests you did before installing. " + ADD_ALTOHOLIC,
         "prices": NO_PRICES_LINE + ADD_AUCTIONATOR},
        lost=(("gear", "worn_items_from", "ForeverDB"), ("gear", "estimated", ABSENT), ("gear", "unlock", ABSENT),
              ("page:gear", "estimated", ABSENT)),
        kept=(("inventory", "items"), ("deaths", "total")), against="required-only"),
    "foreverdb-unread": Loss(
        "a ForeverDB whose format the shipper cannot read: coverage says so, no answer moves",
        {"foreverdb_armory": ("partial", coverage.FOREVERDB_FORMAT_FIX)},
        {"gear,bags,quests": "Missing: your gear and your bags and quests you did before installing. "
         + ADD_ALTOHOLIC, "prices": NO_PRICES_LINE + ADD_AUCTIONATOR},
        gaps={"foreverdb_armory": 2},
        kept=(("gear", "estimated"), ("gear", "gear_score"), ("talent_changes", "changes"),
              ("character_summary", "level")), against="required-only"),
    "suggested": Loss(
        "the suggested set (Altoholic, ForeverDB, Auctionator; no Syndicator, Questie or WoWSims)",
        {"foreverdb_armory": ("complete", None), "quests": ("unavailable", A_QUEST)},
        {"quests": NO_QUESTS_LINE + A_QUEST},
        # No combat log in the suggested set: the absorb on use isn't counted (test_an_effect_needs_the_log).
        lost=(("gear", "worn_items_from", "Altoholic"), ("gear", "gear_score", FROM_FIGHTS)),
        kept=(("inventory", "total_items"),)),
    "no-altoholic": Loss(
        "Altoholic alone removed from the suggested set: the gear stays (ForeverDB's), the bags go, one line",
        {"gear": ("partial", ADD_ALTOHOLIC), "quests": ("unavailable", ADD_ALTOHOLIC)},
        {"bags,quests": "Missing: your bags and quests you did before installing. " + ADD_ALTOHOLIC},
        lost=(("gear", "worn_items_from", "ForeverDB"), *NO_BAGS),
        kept=(("gear", "gear_score"),), against="suggested"),
    # ---- the auction scans (Auctionator)
    "no-auctionator": Loss(
        "no auction scan",
        {"prices": ("unavailable", ADD_AUCTIONATOR)}, {"prices": NO_PRICES_LINE + ADD_AUCTIONATOR},
        lost=NO_PRICES, kept=(("gear", "gear_score"), ("deaths", "total"))),
    # ---- the quests done before installing (Altoholic, or Questie's list)
    "no-quests-addon": Loss(
        "no list of the quests done before installing (price_options names it: tests/test_degraded_price.py)",
        {"quests": ("unavailable", ADD_ALTOHOLIC)}, {"quests": NO_QUESTS_LINE + ADD_ALTOHOLIC},
        kept=(("character_summary", "level"), ("gear", "gear_score"), ("deaths", "total"))),
    # ---- the talents' history (WoWSims Exporter's builds)
    "no-wowsims": Loss(
        "no talent build from WoWSims Exporter: no coverage entry of its own (tests/test_talent_sources.py)",
        {}, {},
        lost=(("talent_changes", "changes", NOTHING), ("talent_changes", "why", says("No talent change"))),
        kept=(("gear", "gear_score"), ("character_summary", "level"))),
    # ---- the shipper's setup report (a shipper from before it, the quest and bag feeds)
    "old-shipper": Loss(
        "a shipper from before the setup report: a gap can't tell not installed from not yet, so both are said",
        {"gear": ("partial", RELOAD + CHECK.format("Altoholic")),
         "quests": ("unavailable", A_QUEST + CHECK.format("Altoholic"))},
        {"bags": "Missing: your bags. " + RELOAD + CHECK.format("Altoholic"),
         "quests": NO_QUESTS_LINE + A_QUEST + CHECK.format("Altoholic")},
        lost=(*NO_BAGS, ("players", "players", NOTHING), ("players", "total", UNKNOWN)),
        kept=(("deaths", "total"), ("gear", "gear_score"))),
    # ---- the two required addons alone: the sum of the losses
    "required-only": Loss(
        "Polestar and its Recorder alone",
        {"gear": ("unavailable", ADD_ALTOHOLIC), "quests": ("unavailable", ADD_ALTOHOLIC),
         "prices": ("unavailable", ADD_AUCTIONATOR)},
        {"gear,bags,quests": "Missing: your gear and your bags and quests you did before installing. "
         + ADD_ALTOHOLIC, "prices": NO_PRICES_LINE + ADD_AUCTIONATOR},
        lost=(*NO_WORN, *NO_BAGS, *NO_PRICES, ("talent_changes", "changes", NOTHING)),
        kept=(("deaths", "total"), ("character_summary", "level"), ("levels", "median"), ("zones", "zones_total"),
              ("guide_steps", "median_step"), ("plan_session", "estimated"))),
    # ---- Polestar's level splits and nothing else: no sheet, so no class
    "only-level-splits": Loss(
        "Polestar's level splits alone: no character sheet, no setup report",
        {"recorder": ("unavailable", RELOAD + CHECK.format("Polestar Recorder")),
         "gear": ("unavailable", RELOAD + CHECK.format("Altoholic")),
         "quests": ("unavailable", A_QUEST + CHECK.format("Altoholic")),
         "prices": ("unavailable", "Scan the auction house with Auctionator, then log out."
                    + CHECK.format("Auctionator"))},
        {"play": NO_PLAY_LINE + RELOAD + CHECK.format("Polestar Recorder"),
         "gear,bags": "Missing: your gear and your bags. " + RELOAD + CHECK.format("Altoholic"),
         "quests": NO_QUESTS_LINE + A_QUEST + CHECK.format("Altoholic"),
         "prices": NO_PRICES_LINE + "Scan the auction house with Auctionator, then log out."
                   + CHECK.format("Auctionator")},
        lost=(("character_summary", "from_level_splits", _Want("names the level", lambda v: "level" in v)),
              ("character_summary", "money_copper", UNKNOWN), ("character_summary", "zone", UNKNOWN),
              ("character_summary", "deaths", UNKNOWN),
              ("class_guide", "answer", UNKNOWN), ("class_guide", "why", SOMETHING), ("class_guide", "unlock", SOMETHING),
              ("class_meta", "answer", UNKNOWN), ("class_meta", "why", SOMETHING), ("class_meta", "unlock", SOMETHING),
              ("gear", "answer", UNKNOWN), ("gear", "why", SOMETHING), ("gear", "unlock", SOMETHING),
              ("page:gear", "available", False), ("page:gear", "why", "no character sheet yet"),
              ("page:meta", "why", says("class isn't known"))),
        kept=(("character_summary", "level"), ("character_summary", "counts.completed_levels.kills"),
              ("character_summary", "counts.completed_levels.quests"))),
}

# Scenarios of tests/degraded.py with no row: where each one's test is.
ELSEWHERE = {
    "full": "the reference every row is read against; walked whole below",
    "polestar-only": "the sum of recorder-off, no-syndicator, no-auctionator and no-quests-addon: no reader of its "
                     "own (its plan from the sheets: tests/test_degraded_plan.py)",
    "recorder-later-before": "the Recorder switched on later (below)", "recorder-later": "the same",
    "syndicator-later-before": "the gear addon installed later (below)", "syndicator-later": "the same",
    "no-combatlog": "the combat log (below): its coverage rides on the analysis answers",
    "combatlog-no-advanced": "the same", "combatlog-later": "the same",
}


def test_every_scenario_is_a_row_or_named():
    assert set(LOSSES) | set(ELSEWHERE) == set(D.SCENARIOS) and not set(LOSSES) & set(ELSEWHERE)


# ---------------------------------------------------------------- one set-up at a time


def reset() -> None:
    """The answers kept per person and name (the plan's inputs, the missing
    list, the analysis workspace): every set-up here is the same character."""
    from wow_forever_coach.analysis import drive

    planner._CACHE.clear()
    T._MISSING.clear()
    T._HELD.clear()
    for w in list(drive._WS.values()):
        drive._close(w)
    drive._WS.clear()


class Stack:
    """One scenario's events in a store, its pages (ui.App) and its MCP tools."""

    def __init__(self, sc: str, tmp: Path, short: bool = True, backend: str = D.BACKENDS[0]):
        reset()
        tmp.mkdir(parents=True, exist_ok=True)
        stores, self.vl = D.store_env(backend, D.rows_for(sc, short=short), tmp)
        self.sc = sc
        self.env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off",
                    "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
        self.app = ui.App(self.env)
        self.ctx = T.Ctx(store=MStore.from_env(self.env), default_char=D.CHAR, env=self.env)
        self._got: dict = {}

    def tool(self, name: str, **args) -> dict:
        return T.call(self.ctx, name, {"char": D.CHAR, **args})

    def answer(self, name: str) -> dict:
        """An MCP tool's answer by its name, or `page:<api>`; asked once."""
        if name not in self._got:
            c = D.CHAR
            pages = {"page:gear": lambda: self.app.gear(c, None), "page:journal": lambda: self.app.api_journal(c),
                     "page:meta": lambda: self.app.meta(c), "page:coverage": lambda: self.app.coverage(c),
                     "page:missing": lambda: {",".join(m["ids"]): m["line"] for m in self.app.missing(c)}}
            hours = {"hours": 2} if name in ("plan_session", "price_options") else {}
            self._got[name] = pages[name]() if name in pages else self.tool(name, **hours)
        return self._got[name]

    def close(self) -> None:
        self.vl.close()
        reset()


@pytest.fixture
def stack(tmp_path, monkeypatch):
    """stack(scenario): that set-up, the only one open (the one before it is
    closed: read what a test needs of it first)."""
    monkeypatch.setenv("WOW_ITEMS", "off")
    opened: list[Stack] = []
    made = [0]

    def make(sc: str, short: bool = True, backend: str = D.BACKENDS[0]) -> Stack:
        for s in opened:
            s.close()
        made[0] += 1
        opened[:] = [Stack(sc, tmp_path / f"{made[0]}-{sc}", short, backend)]
        return opened[0]

    yield make
    for s in opened:
        s.close()


def dig(answer: dict, path: str):
    v = answer
    for key in path.split("."):
        if not isinstance(v, dict) or key not in v:
            return ABSENT
        v = v[key]
    return v


def _entry(e: dict) -> tuple:
    return e["state"], e.get("fix")


@pytest.fixture(scope="module")
def reference():
    """reference(stack, scenario, names): {name: answer} of the set-up a row
    is read against, asked once per module."""
    kept: dict[tuple[str, str], dict] = {}

    def read(stack, sc: str, names: set[str]) -> dict[str, dict]:
        want = sorted(n for n in names if (sc, n) not in kept)
        if want:
            s = stack(sc)
            for n in want:
                kept[sc, n] = s.answer(n)
        return {n: kept[sc, n] for n in names}

    return read


@pytest.mark.parametrize("sc", list(LOSSES))
def test_what_is_lost_without(stack, reference, sc):
    row = LOSSES[sc]
    names = {a for a, *_ in (*row.lost, *row.kept)} | {"page:coverage"}
    ref = reference(stack, row.against, names)
    s = stack(sc)
    # What says so: the coverage entries, and nothing else moved.
    cov = s.answer("page:coverage")
    assert set(cov) == set(coverage.SOURCES) - {"combatlog"}  # the combat log's rides on the analysis answers
    for source, e in cov.items():
        if source in row.coverage:
            assert _entry(e) == row.coverage[source], f"{sc}: coverage.{source}"
            assert _entry(e) != _entry(ref["page:coverage"][source]), f"{sc}: coverage.{source} is {row.against}'s"
        else:
            assert _entry(e) == _entry(ref["page:coverage"][source]), f"{sc}: coverage.{source} moved"
        assert len(e.get("gaps") or []) == (row.gaps or {}).get(source, 0), f"{sc}: coverage.{source}.gaps"
    assert s.answer("page:missing") == row.missing, sc
    # What is lost: each field reads what the row says, and that is not what `against` reads.
    for name, path, want in row.lost:
        got = dig(s.answer(name), path)
        assert want.ok(got) if isinstance(want, _Want) else got == want, f"{sc}: {name}.{path} is {got!r}, not {want!r}"
        assert dig(ref[name], path) != got, f"{sc}: {name}.{path} reads the same with {row.against}"
    # What must not move.
    for name, path in row.kept:
        got = dig(s.answer(name), path)
        assert got is not ABSENT and got == dig(ref[name], path), f"{sc}: {name}.{path} moved"
    # Every tool answer read here says what it stood on (a tool that writes, the plan, carries none).
    writes = {t.name for t in T.TOOLS if t.writes}
    for name in names - writes:
        if not name.startswith("page:"):
            assert s.answer(name)["coverage"]["recorder"]["state"] == cov["recorder"]["state"], f"{sc}: {name}"


# ---------------------------------------------------------------- the whole product, twice


# The two required addons alone (the short history, in the SQLite event
# store) and everything installed (the whole demo, in the VictoriaLogs
# stand-in): every query the product asks goes through each store once.
# Both answer with wow_forever_coach.logsql; a query it can't answer fails the test
# on SQLite (tests/conftest.py) and is asserted on the stand-in here.
WALKS = {"required-only": {"short": True, "backend": "sqlite"}, "full": {"short": False, "backend": "vl"}}


@pytest.mark.parametrize("sc", list(WALKS))
def test_every_page_answers(stack, sc):
    s = stack(sc, **WALKS[sc])
    app, c = s.app, D.CHAR
    pub = ui.App({**app.env, "VIEW": "public", "HOME": app.env["HOME"] + "/p"})
    for name, fn in [("char", lambda: app.api_char(c)), ("timeline", lambda: app.timeline(c)),
                     ("snapshot", lambda: app.snapshot(c, 30)), ("overview", lambda: app.overview(c)),
                     ("journal", lambda: app.api_journal(c)), ("dungeons", lambda: app.dungeons(c)),
                     ("loot", lambda: app.loot(c)), ("people", lambda: app.people(c)), ("plan", lambda: app.plan(c)),
                     ("meta", lambda: app.meta(c)), ("gear", lambda: app.gear(c, None)), ("news", lambda: app.news(c)),
                     ("public char", lambda: pub.api_char(c)), ("public timeline", lambda: pub.timeline(c))]:
        out = fn()
        assert isinstance(out, dict) and out, f"{sc}: {name} answered nothing"
    assert not s.vl.unsupported, s.vl.unsupported


@pytest.mark.parametrize("sc", list(WALKS))
def test_every_mcp_tool_answers(stack, sc):
    """Every MCP tool answers, and every answer that shows a gear score,
    standing, BiS or upgrade gain (wow_forever_coach.gear.bis.scored) links ForeverDB.net
    (owner, 2026-11-24: "Their link every time as we reverse engineered the
    tables"); the gear page's answer carries the link it shows
    (tests/test_credit_surfaces.py checks the page's code)."""
    from wow_forever_coach.gear import bis as gearbis

    s = stack(sc, **WALKS[sc])
    seen = []
    for t in T.TOOLS:
        if t.name in SKIP_TOOLS:
            continue
        args = {"char": D.CHAR} if "char" in t.input_schema["properties"] else {}
        if t.name in ("plan_session", "price_options"):
            args["hours"] = 2
        out = T.call(s.ctx, t.name, args)  # a ToolError fails the test
        assert out, f"{sc}: {t.name} answered nothing"
        if gearbis.scored({k: v for k, v in out.items() if k != "score_source"}):
            seen.append(t.name)
            assert out["score_source"]["url"] == "https://github.com/sam-dumont/wow-forever-coach-mcp/blob/main/docs/level-weights.md", f"{sc}: {t.name}"
        # Where an item comes from, when ForeverDB's data says it, links it too.
        if gearbis.sources_credited(out):
            assert out["where_source"]["url"] == "https://foreverdb.net", f"{sc}: {t.name}"
    if sc == "full":
        assert {"gear", "next_moves", "plan_session"} <= set(seen), seen
    g = s.app.gear(D.CHAR, None)
    if g.get("available"):
        assert g["source"]["url"] == "https://github.com/sam-dumont/wow-forever-coach-mcp/blob/main/docs/level-weights.md"
    assert not s.vl.unsupported, s.vl.unsupported


# ---------------------------------------------------------------- the worn items


def test_an_effect_needs_the_log(stack):
    """Without the combat log (the suggested set), the worn trinket priced from your fights says why it
    counts nothing."""
    slots = stack("suggested").answer("page:gear")["slots"]
    (cur,) = [s["current"] for s in slots if (s.get("current") or {}).get("name") == "Talisman of Arathor"]
    assert "needs your combat log" in cur["effect"]


def test_gear_without_a_worn_item_is_the_best_for_the_level(stack):
    """No addon saved the worn items: the best items for the level, said to
    be an estimate, with the one action that turns it into upgrades, the
    same on the page and in the MCP."""
    s = stack("no-syndicator")
    g = s.app.gear(D.CHAR, None)
    assert g["available"] and g["estimated"] and g["worn_from"] is None
    assert any(sl.get("best") for sl in g["slots"])
    assert s.tool("gear")["unlock"] == g["unlock"]


def test_polestars_sheet_stays_without_syndicator(stack):
    """V391a: without Syndicator the gear sheet still carries Polestar's own
    professions (the scenario used to drop the whole wow-gear feed)."""
    g = stack("no-syndicator").app.char(D.CHAR)["gear"]
    assert g and g["professions"] and not g["items"]


@pytest.mark.parametrize("sc, whose", [("suggested", "Altoholic"), ("foreverdb", "ForeverDB")])
def test_gear_known_from_another_addon_is_no_estimate(stack, sc, whose):
    """O2: worn items from Altoholic or ForeverDB with no Syndicator: upgrades
    over what is worn, never "estimated" or "Add Syndicator"; the answer
    names whose read it is."""
    s = stack(sc)
    g = s.app.views.gear(D.CHAR, None)
    assert g["available"] and not g.get("estimated") and not g.get("unlock"), g.get("unlock")
    page = s.app.char(D.CHAR)["gear"]
    # The page's items_from is Battle.net's alone (views.battlenet_gear): the addon is the answer's.
    assert page["items"] and page.get("items_from") is None
    m = s.tool("gear")
    assert not m.get("estimated") and m["worn_items_from"] == whose
    assert "Syndicator" not in json.dumps(m)
    # The demo's Syndicator saves equal the copies: nothing to show as differing.
    assert not m.get("worn_sources_differ")


def test_battlenet_linked_later(stack, monkeypatch):
    """No Syndicator sheet: before Battle.net, the best for the level
    (estimated); once linked, upgrades over what it says is worn."""
    from wow_forever_coach.gear import worn as gearworn

    s = stack("no-syndicator")
    g0 = s.app.gear(D.CHAR, None)
    assert g0["estimated"] and g0["worn_from"] is None
    worn = {"head": {"item_id": 10504, "stats": {}}, "chest": {"item_id": 14152, "stats": {}}}
    monkeypatch.setattr(gearworn, "armory_worn", lambda store, char: gearworn.worn_stats(worn))
    g1 = s.app.views.gear(D.CHAR, None)  # the page's answer is cached a while; the view underneath
    assert g1["worn_from"] == "battle.net" and not g1["estimated"]
    m = s.tool("gear")
    assert m["worn_from"] == "battle.net" and not m["estimated"]


# ---------------------------------------------------------------- switched on later
#
# Owner, 2026-11-20: a player runs degraded for a while, then switches the
# Recorder on (or installs Syndicator, or links Battle.net). Each period
# uses the best data it has: the history before stays, the hints go once the
# data arrives, the plan becomes the step-by-step one.


@pytest.fixture(scope="module")
def switch(tmp_path_factory):
    """What each side of a switch-on day answers (D.SHORT_SWITCH), read one
    set-up at a time."""
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    out = {}
    for sc in ("recorder-later-before", "recorder-later", "syndicator-later-before", "syndicator-later"):
        s = Stack(sc, tmp_path_factory.mktemp(sc))
        try:
            got = {"gear": s.app.gear(D.CHAR, None)}
            if sc.startswith("recorder"):
                got |= {"journal": s.app.api_journal(D.CHAR)["sessions"], "timeline": s.app.timeline(D.CHAR)["events"],
                        "missing": " ".join(str(m) for m in (s.app.api_char(D.CHAR).get("missing") or [])),
                        "sessions": s.tool("sessions", limit=50), "summary": s.tool("character_summary")}
                planner._CACHE.clear()
                got["plan"] = planner.plan(s.env, D.CHAR, 2)
            out[sc] = got
        finally:
            s.close()
    yield out
    mp.undo()


def test_recorder_switched_on_later_journal(switch):
    """Before: logouts only. After: the Recorder's sessions from the switch,
    the logouts before it still there, nothing counted twice."""
    b, a = switch["recorder-later-before"]["journal"], switch["recorder-later"]["journal"]
    assert b and all(s["estimated"] for s in b)
    rec = [s for s in a if not s.get("estimated")]
    early = [s for s in a if s.get("estimated")]
    assert rec and early, "both periods show"
    first = min(s["start"] for s in rec)
    assert first >= D.SHORT_SWITCH[:10] and all(s["end"] <= first for s in early), "no overlap"
    assert a == sorted(a, key=lambda s: s["start"], reverse=True), "newest first, one order"
    # The logouts before the switch are the same ones the player saw before it.
    assert [s["end"] for s in early] == [s["end"] for s in b if s["end"] <= first]


def test_recorder_switched_on_later_timeline_and_sessions(switch):
    tb, ta = switch["recorder-later-before"]["timeline"], switch["recorder-later"]["timeline"]
    lv_b = [e["t"] for e in tb if e["type"] == "level"]
    lv_a = [e["t"] for e in ta if e["type"] == "level"]
    assert lv_b and set(lv_b) <= set(lv_a), "the levels before the switch stay"
    marks = [e for e in ta if e.get("marker") == "tracking"]
    assert len(marks) == 1 and not any(e.get("marker") for e in tb)
    s = switch["recorder-later"]["sessions"]
    est = [x for x in s["sessions"] if x.get("estimated")]
    assert est and s["tracking_from"] and all(x["logout"] <= s["tracking_from"] for x in est)


def test_recorder_switched_on_later_hints_and_plan(switch):
    """The Recorder hint goes once its data arrived; the plan becomes the
    step-by-step one; the pace blends the splits before and the Recorder
    after, one time per level."""
    before, after = switch["recorder-later-before"], switch["recorder-later"]
    assert "psrec" in before["missing"] and "psrec" not in after["missing"]
    pb, pa = before["plan"], after["plan"]
    eb, ea = pb["estimate"], pa["estimate"]
    assert eb["supported"] and eb["estimated"] and "/psrec on" in pb["markdown"]
    assert ea["supported"] and not ea["estimated"] and ea["mode"] == "route"
    assert "/psrec" not in pa["markdown"] and not ea.get("unlock")
    lf = ea["pace"]["level_factor"]
    assert lf["n"] == len(set(lf["levels"])) and lf["factor"]


def test_recorder_on_without_a_step_yet_says_what_is_next():
    """Data arrived but no guide step: never the stale "switch it on"."""
    from wow_forever_coach.plan import estimate

    assert estimate.unlock({"recorder": "on"}) == estimate.UNLOCK_STEP and "psrec on" not in estimate.UNLOCK_STEP
    assert estimate.unlock({"recorder": "waiting"}) == estimate.UNLOCK_WAIT
    assert estimate.unlock({"recorder": "off"}) == estimate.UNLOCK


def test_summary_counts_span_the_switch(switch):
    cs = switch["recorder-later"]["summary"]
    splits = D.rows_for("only-level-splits", short=True)
    # Polestar's per-level counts, the whole history (the Recorder's own
    # would start at the switch).
    before = sum(int(float(r.get("kills") or 0)) for r in splits if r["_time"] < D.SHORT_SWITCH)
    assert before and cs["counts"]["completed_levels"]["kills"] >= before


def test_syndicator_installed_later(switch):
    gb, ga = switch["syndicator-later-before"]["gear"], switch["syndicator-later"]["gear"]
    assert gb["available"] and gb["estimated"] and gb["unlock"]
    assert ga["available"] and not ga.get("estimated") and not ga.get("unlock")
    assert "Altoholic" in gb["unlock"] and "Syndicator" not in gb["unlock"]


# ---------------------------------------------------------------- the combat log
#
# Optional and off by default (/combatlog, or ForeverDB's Live mode), and so
# is its damage (Advanced Combat Logging). Kill speed falls back to the
# Recorder and every row says its basis; damage has no value; the answer's
# coverage says which case it is and what brings the rest.


@pytest.fixture(scope="module")
def combatlog_cases(tmp_path_factory):
    """Each case on one store (D.VL): the coverage is the one every answer
    carries (tools.coverage_for), read from that store."""
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    mp.setenv("KB_GAME_TABLES", "off")
    out = {}
    for sc in ("full", "no-combatlog", "combatlog-no-advanced", "combatlog-later"):
        reset()
        vl = D.VL(D.rows_for(sc, short=True))
        tmp = tmp_path_factory.mktemp(sc)
        env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp),
               "WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}
        try:
            ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
            ask = lambda **q: T.call(ctx, "query_metric", {"char": D.CHAR, **q})  # noqa: E731
            with D.clock():
                m = ask(metrics=["fights", "dps", "dps_fight", "fight_seconds_per_kill", "combat_seconds_per_kill"])
                ks = ask(metrics=["kill_speed_fight_s", "kill_speed_combat_s"], group_by=["kill_speed_basis"])
                sql = T.call(ctx, "play_sql", {"char": D.CHAR, "query": "SELECT COUNT(*) AS n, COUNT(damage) AS d, "
                                                                        "MIN(t) AS t0 FROM fights"})
        finally:
            vl.close()
        out[sc] = (m, ks, sql)
    reset()
    yield out
    mp.undo()


def _table(answer: dict) -> list[dict]:
    head, *lines = answer["result"].split("\n")
    cols = head.split("\t")
    return [dict(zip(cols, line.split("\t"), strict=True)) for line in lines]


def test_without_a_combat_log(combatlog_cases):
    m, ks, sql = combatlog_cases["no-combatlog"]
    [row] = _table(m)
    # No fight table row: the count is unknown too, never a 0 that says a log was read and held none.
    assert row["fights"] == row["dps"] == row["dps_fight"] == row["fight_seconds_per_kill"] == ""
    assert float(row["combat_seconds_per_kill"]) > 0  # the Recorder's kill speed stands
    assert [r["kill_speed_basis"] for r in _table(ks)] == ["recorder"]
    cov = m["coverage"]["combatlog"]
    assert cov == {"state": "unavailable", "fix": coverage.COMBATLOG_FIX} and sql["coverage"]["combatlog"] == cov
    # The command first, standing alone; then the two ways that keep it on, whose settings the FAQ gives
    # (owner 2026-11-29): the line stays short, coverage rides on every answer (tools.FOOTNOTE_CHARS).
    fix = cov["fix"]
    assert fix.index("/combatlog") < fix.index("advancedCombatLogging") < fix.index("ForeverDB") < fix.index(
        "AutoCombatLogger")
    faq = (Path(__file__).parents[1] / "docs" / "faq.md").read_text()
    assert all(s in faq for s in ('"Log World Zones"', '"Log Instances"', "Live mode: keep the combat log on"))


def test_a_combat_log_without_damage(combatlog_cases):
    m, ks, sql = combatlog_cases["combatlog-no-advanced"]
    [row] = _table(m)
    assert int(row["fights"]) > 0 and row["dps"] == row["dps_fight"] == "" and float(row["fight_seconds_per_kill"]) > 0
    assert "combatlog" in {r["kill_speed_basis"] for r in _table(ks)}  # time and kills read without damage
    [counts] = _table(sql)
    assert counts["d"] == "0" and int(counts["n"]) == int(row["fights"])
    cov = m["coverage"]["combatlog"]
    assert cov["state"] == "partial" and cov["fix"] == coverage.ADVANCED_FIX
    assert [g["fights_without_damage"] for g in cov["gaps"]] == [int(row["fights"])]


def test_a_combat_log_turned_on_later(combatlog_cases):
    """The kills before the switch are one gap, from when to when: a model
    reads the logged weeks as logged, never the whole climb."""
    m, ks, sql = combatlog_cases["combatlog-later"]
    full, _, full_sql = combatlog_cases["full"]
    assert 0 < int(_table(m)[0]["fights"]) < int(_table(full)[0]["fights"])
    assert {r["kill_speed_basis"] for r in _table(ks)} == {"combatlog", "recorder"}
    # Two quantities, two names: the fights' seconds and the Recorder's combat
    # seconds never come out under one name, in any row of the tool's answer.
    for r in _table(ks):
        own = "kill_speed_fight_s" if r["kill_speed_basis"] == "combatlog" else "kill_speed_combat_s"
        other = ({"kill_speed_fight_s", "kill_speed_combat_s"} - {own}).pop()
        assert r[own] and not r[other], r
    cov = m["coverage"]["combatlog"]
    [gap] = cov["gaps"]
    assert cov["state"] == "partial" and "fix" not in cov  # on since: nothing to do now
    assert gap["to"] < D.SHORT_SWITCH <= cov["as_of"] and gap["kills"] > 0
    assert full["coverage"]["combatlog"]["state"] == "complete" and "gaps" not in full["coverage"]["combatlog"]
