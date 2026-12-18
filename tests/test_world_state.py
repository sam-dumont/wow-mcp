"""The world and character state block (wow_forever_coach.state, docs/design/coaching.md
step 2): computed from the character's data and the knowledge base, every
item with its source and date, on every advice answer and in the analysis
brief, never cut. KB facts here are fixtures or read from the data, never
pinned (sam-dumont/wow-mcp#547)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from tests import degraded as D
from tests.mcp import fakes
from wow_forever_coach import news, route, state
from wow_forever_coach.analysis import prep, semantic
from wow_forever_coach.kb import rules as kbrules
from wow_forever_coach.mcp import tools
from wow_forever_coach.mcp.store import Store
from wow_forever_coach.plan import facts


@pytest.fixture(scope="module")
def demo():
    """The demo's short history at the demo clock: (block, sem, today)."""
    with D.clock():
        db = prep.build(D.rows_for("full", short=True), D.CHAR, route.reference())
        sem = semantic.local(db)
        today = date.today()
        yield state.build(sem, facts.header(db), today), sem, today


def sourced(item: dict) -> bool:
    return bool(item.get("src")) and "on" in item


def test_every_part_is_there_and_says_where_it_comes_from(demo):
    block, _sem, today = demo
    assert block["as_of"] == today.isoformat() and block["for"]["char"] == D.CHAR
    for part in ("calendar", "pace", "reputations", "unlocks", "professions", "gold"):
        assert part in block, part
    assert sourced(block["pace"]) and sourced(block["reputations"]) and sourced(block["gold"])
    assert sourced(block["unlocks"]["flight_paths"])
    for p in block["professions"]["professions"]:
        assert sourced(p)
        for c in p["cooldowns"]:
            assert c["src"] and c["cooldown_h"] >= 1 and c["last_craft"]
    for day in block["calendar"]:
        assert day["date"] >= today.isoformat() and day["in_days"] == (date.fromisoformat(day["date"]) - today).days
        assert all(e["src"] for e in day["events"])
    json.dumps(block)  # served as it is


def test_the_calendar_holds_every_dated_event_and_every_dated_kb_fact(monkeypatch):
    """Relevance is "does it change a decision": a dated event far above the
    level band is in; an announcement with no day is not; a KB fact whose
    value changes on a known day is listed on that day."""
    today = date(2026, 12, 6)
    ahead = (today + timedelta(days=3)).isoformat()
    monkeypatch.setattr(news, "events", lambda day=None: [
        {"name": "Raids open", "starts": ahead, "levels": [60, 60], "source_url": "https://example.org/a",
         "date": "2026-11-04", "source_type": "official"},
        {"name": "Some update", "starts": None, "when": "announced, no date", "source_url": "https://example.org/b"}])
    rule = {"name": "raids_open", "source_url": "https://example.org/a", "date": "2026-11-04",
            "dated": [{"until": ahead, "value": False}, {"from": ahead, "value": True, "event": "raids open"}]}
    monkeypatch.setattr(kbrules, "static_rules", lambda: {"raids_open": rule})
    got = state.calendar(today, reset_day=2)  # Tuesday
    days = {d["date"]: d for d in got}
    assert [e["what"] for e in days[ahead]["events"]][0] == "Raids open"
    assert any(e.get("rule") == "raids_open" and "raids open" in e["what"] for e in days[ahead]["events"])
    assert days[ahead]["in_days"] == 3
    assert not any(e["what"] == "Some update" for d in got for e in d["events"])
    assert "2026-12-08" in days and any(e["what"] == "weekly raid reset" for e in days["2026-12-08"]["events"])
    assert [d["date"] for d in got] == sorted(d["date"] for d in got)


def test_the_calendar_and_the_pvp_answer_carry_the_call_to_arms_weeks(monkeypatch):
    """sam-dumont/wow-mcp#593: each battleground's holiday week, from the client's Holidays
    table: one running today on today's row with its start and end, the next
    ones on their start day; the PvP guidance lists the same weeks."""
    from wow_forever_coach import forever, pvpguide
    from wow_forever_coach.kb import facts as kbfacts

    weeks = [{"battleground": "Warsong Gulch", "start": "2026-12-01", "end": "2026-12-08", "holiday": 1842},
             {"battleground": "Darkspear Islands", "start": "2026-12-08", "end": "2026-12-15", "holiday": 1840}]
    monkeypatch.setattr(forever, "call_to_arms", lambda today: weeks)
    monkeypatch.setattr(news, "events", lambda day=None: [])
    monkeypatch.setattr(kbrules, "static_rules", lambda: {})
    days = {d["date"]: d for d in state.calendar(date(2026, 12, 7))}
    now = days["2026-12-07"]["events"][0]
    assert (now["what"], now["start"], now["end"]) == ("Call to Arms: Warsong Gulch", "2026-12-01", "2026-12-08")
    assert now["src"] == "client Holidays 1842"
    nxt = days["2026-12-08"]["events"][0]
    assert nxt == {"what": "Call to Arms: Darkspear Islands", "end": "2026-12-15", "src": "client Holidays 1840"}
    monkeypatch.setattr(kbfacts, "today", lambda: date(2026, 12, 7))
    guide = pvpguide.guidance("Someone-Realm", 40)
    if guide:  # an install without the KB's battleground rule has no guidance
        assert guide["battlegrounds"]["call_to_arms"][0] == {k: weeks[0][k] for k in ("battleground", "start", "end")}


def test_a_lanes_share_of_the_calendar_leaves_the_battleground_weeks_out():
    """The lanes' questions don't turn on the Call to Arms weeks: a lane's
    share drops them (and a day left empty); the whole block keeps them."""
    from wow_forever_coach.analysis import drive

    cal = [{"date": "2026-12-07", "in_days": 0, "events": [{"what": "CtA", "src": "client Holidays 1842"}]},
           {"date": "2026-12-09", "in_days": 2, "events": [{"what": "Raids open", "src": "x"},
                                                           {"what": "CtA", "src": "client Holidays 1841"}]}]
    got = drive.lane_state({"as_of": "2026-12-07", "calendar": cal, "pace": {"level": 40}}, "route")
    assert got["calendar"] == [{"date": "2026-12-09", "in_days": 2, "events": [{"what": "Raids open", "src": "x"}]}]
    assert len(cal[0]["events"]) == 1  # the block itself is untouched


def test_a_standing_gate_is_met_or_says_how_far():
    widths = {"neutral": 3000, "friendly": 6000, "honored": 12000, "revered": 21000}
    assert state._points_to(-1200, 3, 4, widths) == 1200  # Unfriendly to Neutral
    assert state._points_to(500, 4, 5, widths) == 2500  # Neutral to Friendly
    assert state._points_to(9500, 6, 6, widths) == 0
    assert state._points_to(500, 4, 6, {"neutral": 3000}) is None  # a width unknown: no guess


def test_every_kb_rule_naming_a_standing_is_a_gate(demo):
    block, _sem, _today = demo
    want = {g["rule"] for g in state._gates()}
    got = {g["rule"]: g for g in block["reputations"]["gates"]}
    assert set(got) == want
    for g in got.values():
        assert g["state"] and g["src"] and g["on"]


def test_hours_a_day_are_the_last_seven_days_of_play(demo):
    block, sem, _today = demo
    with D.clock():
        import time

        since = prep._local(time.time() - 7 * 86400).replace(tzinfo=None).isoformat(timespec="seconds")
        online = facts.ask(sem, metrics=["online_s"], since=since)[0]["online_s"] or 0
    assert block["pace"]["hours_per_day"] == round(online / 3600 / 7, 1)


def test_the_gold_rate_follows_the_five_hour_rule(demo):
    block, sem, _today = demo
    with D.clock():
        import time

        gr = facts.gold_rate(None, time.time(), sem)
    if gr.get("copper_per_hour") is None:
        assert block["gold"]["net_per_hour"].startswith("unknown: ")
    else:
        assert block["gold"]["net_per_hour_copper"] == gr["copper_per_hour"]


def test_a_part_that_fails_says_so_and_the_rest_goes_out(demo, monkeypatch):
    _block, sem, today = demo

    def boom(*a):
        raise RuntimeError("x")

    monkeypatch.setattr(state, "professions", boom)
    got = state.build(sem, {"char": D.CHAR}, today)
    assert got["professions"]["unknown"].startswith("could not be read") and "unknown" not in got["unlocks"]


def test_advice_answers_carry_the_block_and_a_cut_answer_makes_room_for_it(monkeypatch):
    """character_summary carries the whole `state`, first; every other advice answer a pointer to it (the eval
    of 2026-12-09: the block on every answer took plan_session to 114k characters), and every answer stays
    under the cap with its footnotes."""
    big = {"as_of": "2026-12-06", "how": "x" * 6000}
    monkeypatch.setattr(tools, "state_for", lambda ctx, char: dict(big))
    fake = fakes.FakeStores(logs=fakes.PREP + fakes.LOGS)
    try:
        ctx = tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
        summary = tools.call(ctx, "character_summary", {"char": fakes.CHAR})
        assert summary["state"] == big
        # First, after the reference-data notes: a client truncating a long answer cuts its end, not the block.
        assert [k for k in summary if k not in (tools.KB_TEXT_FIELD, tools.OUTSIDER_FIELD)][0] == "state"
        meta = tools.call(ctx, "class_meta", {"char": fakes.CHAR})
        assert meta["state"] == tools.STATE_POINTER
        assert tools._size(meta) <= tools.ANSWER_CHARS
        # Not an advice answer: no block.
        assert "state" not in tools.call(ctx, "kb_topics", {})
    finally:
        fake.close()


def test_the_shared_copy_computes_it_once(monkeypatch):
    calls = []

    class Copy:
        sem = None
        _kept: dict = {}

        def kept(self, key, make):
            if key not in self._kept:
                self._kept[key] = make()
            return self._kept[key]

        def execute(self, sql):
            class R:
                def fetchall(self):
                    return [("char", D.CHAR)]
            return R()

    monkeypatch.setattr(state, "build", lambda sem, head, day: calls.append(head) or {"for": head})
    cp = Copy()
    assert state.of_copy(cp) == state.of_copy(cp) and len(calls) == 1


def test_a_pattern_taught_cooldown_recipe_has_its_learn_skill(monkeypatch):
    """The skill comes from the pattern item that teaches it (the client's
    RequiredSkillRank), read from the bundled data, not pinned."""
    from wow_forever_coach import craftdata

    ref = craftdata.reference()
    spell, (item, skill) = next((int(sp), (p, ref["patterns"][str(p)][1])) for sp, r in ref["recipes"].items()
                                if (r.get("cd") or 0) >= state.LONG_COOLDOWN_MS
                                for p in ref["_teaches"].get(int(sp), []))
    line = ref["recipes"][str(spell)]["p"]
    rows = state._cooldowns(lambda **q: [], line, ref["recipes"], {spell: skill}, 0.0)
    row = next(r for r in rows if r["spell_id"] == spell)
    assert row["learn_skill"] == skill and row["last_craft"] == "none recorded"
    # And professions() builds that map from the patterns.
    monkeypatch.setattr(state, "_cooldowns", lambda ask, ln, recipes, skill_of, now: [skill_of.get(spell)])
    got = state.professions(lambda **q: [{"profession": craftdata.NAMES[line], "profession_rank": 1,
                                          "profession_max_rank": 75}] if "group_by" in q else [], None, 0.0)
    assert got["professions"][0]["cooldowns"] == [skill]


def test_flight_paths_known_carry_their_client_names(demo):
    """Each known node by its client name (data/travel-reference.json); the measured times stay with the
    routes that use them, out of a block every advice answer carries uncut."""
    from wow_forever_coach import travel

    block, sem, _today = demo
    fp = block["unlocks"]["flight_paths"]
    ids = state.known_nodes(lambda **q: facts.ask(sem, **q))
    assert fp["known"] == len(ids) and sorted(n["id"] for n in fp["nodes"]) == ids
    assert all(n["name"] == travel.node(n["id"])["name"] for n in fp["nodes"])
    assert "flight_times" not in fp
    # The measured times (the professions route's) are the layer's flights: the prep's taxi spans.
    _, rows, _ = sem[1].run("SELECT detail, count(*), median(dur_s) FROM spans WHERE kind = 'taxi' AND dur_s > 0 "
                            "GROUP BY detail", 10_000)
    want = {tuple(int(x) for x in d.split(">")): {"median_s": round(s), "n": n} for d, n, s in rows
            if all(x.isdigit() for x in d.split(">"))}
    assert travel.measured(lambda **q: facts.ask(sem, **q)) == want
