"""The MCP's tool surface after the 2026-11-23 consolidation: one tool per
question (gear, dungeons, players carry what gear_options, dungeon_options
and people answered), a list_metrics index that fits a client's output
limit, errors that say they are errors, and lookups annotated as reads."""

from __future__ import annotations

import json

import pytest

from tests.mcp import fakes, inmem
from tests.mcp.test_annotations import lab  # noqa: F401 - the fixture
from wowstats.analysis import semantic
from wowstats.durations import dur
from wowstats.mcp import analysistools, auto, geartools, server, tools, wowhead
from wowstats.mcp.store import Store

CHAR = fakes.CHAR
# The index is read whole only if it fits where it goes: the server's own
# analysis runner cuts a tool result at auto.RESULT_CHARS (40,000), counted
# on json.dumps with its default separators, as the runner sends it. Claude
# Code's limits are looser (code.claude.com/docs/en/mcp, "MCP output limits
# and warnings": a text result over 50,000 characters goes to a file, 25,000
# tokens at most by default). 22,143 characters on 2026-12-02: a model's one
# line with its metrics' names; a metric's own text comes with model, names
# or search.
INDEX_BUDGET = auto.RESULT_CHARS


def size(v) -> int:
    """A result's characters as the analysis runner counts them (auto.py)."""
    return len(json.dumps(v, ensure_ascii=False, default=str))


def test_the_paired_tools_are_one_each():
    names = {t.name for t in tools.TOOLS}
    assert not names & {"gear_options", "dungeon_options", "people"}
    assert {"gear", "dungeons", "players"} <= names
    props = {n: tools.BY_NAME[n].input_schema["properties"] for n in ("gear", "dungeons", "players")}
    assert props["gear"]["options"]["type"] == "boolean"
    assert props["dungeons"]["options"]["type"] == "boolean"
    assert props["players"]["groups"]["type"] == "boolean"


def test_options_and_groups_answer_what_the_old_tools_did(lab):  # noqa: F811
    ctx, _ = lab
    g = tools.call(ctx, "gear", {"char": CHAR, "options": True, "limit": 20})
    assert g["slots"] and all("options" in s for s in g["slots"]) and "kinds" in g and "zone" in g
    d = tools.call(ctx, "dungeons", {"char": CHAR, "options": True})
    assert d["dungeons"] and {"rank", "fits_now", "gain"} <= set(d["dungeons"][0])
    assert "pace_xp_per_hour" in d
    runs = tools.call(ctx, "dungeons", {"char": CHAR})
    assert "runs" in runs and "total" in runs
    p = tools.call(ctx, "players", {"char": CHAR, "groups": True})
    assert {"players", "dungeon_runs", "rosters", "sources", "group_sources"} <= set(p) and p["untrusted"]
    plain = tools.call(ctx, "players", {"char": CHAR})
    assert "dungeon_runs" not in plain and "group_sources" not in plain
    # `groups` adds to the answer: what named the players is the same list with it, and what each addon keeps
    # of a group stands beside it (it used to replace it).
    assert p["sources"] == plain["sources"] and isinstance(p["sources"], list)
    assert isinstance(p["group_sources"], dict) and p["group_sources"]
    # Who was in each run: the same party on both tools, marked as other people's text.
    run = p["dungeon_runs"][0]
    assert run["party"] and {"player", "level", "class", "role"} <= set(run["party"][0])
    assert runs["runs"][0]["party"] == run["party"] and runs["untrusted"]


def test_upgrades_and_how_to_get_each_is_one_call(lab):  # noqa: F811
    """#709: every slot with its standing, BiS and ways, bounded; a slot asked gets all its ways. #712: dungeons
    ranked by the gear they hold for the character, one asked by name with all its loot."""
    ctx, _ = lab
    plain = tools.call(ctx, "gear", {"char": CHAR})
    g = tools.call(ctx, "gear", {"char": CHAR, "options": True})
    assert [s["slot"] for s in g["slots"]] and {s["slot"] for s in plain["slots"]} <= {s["slot"] for s in g["slots"]}
    by = {s["slot"]: s for s in plain["slots"]}
    for s in g["slots"]:
        assert s["worn_standing"] == by[s["slot"]]["worn_standing"]
        if by[s["slot"]].get("detail") != "compact":  # a compact row past the limit names no BiS
            assert (s.get("bis") or {}).get("item_id") == (by[s["slot"]].get("bis") or {}).get("item_id")
    assert "buy_now" in g and size({k: v for k, v in g.items() if k in plantools_keys(g)}) <= tools.ANSWER_CHARS
    cut = max(g["slots"], key=lambda s: s.get("options_left_out", 0))
    one = tools.call(ctx, "gear", {"char": CHAR, "options": True, "slot": cut["slot"]})
    assert [s["slot"] for s in one["slots"]] == [cut["slot"]]
    assert len(one["slots"][0]["options"]) + one["slots"][0].get("options_left_out", 0) == \
        len(cut["options"]) + cut.get("options_left_out", 0)
    item = one["slots"][0]["options"][0]["item"]
    it = tools.call(ctx, "gear", {"char": CHAR, "options": True, "item": item})
    assert all(o["item"] == item for s in it["slots"] for o in s["options"]) and it["slots"]

    d = tools.call(ctx, "dungeons", {"char": CHAR, "options": True, "sort": "gear"})
    gains = [x["expected_gain_per_clear"] for x in d["dungeons"] if x["expected_gain_per_clear"] is not None]
    assert d["sorted_by"] == "gear" and gains == sorted(gains, reverse=True)
    assert all(len(x["top_items"]) <= 4 for x in d["dungeons"])
    top = d["dungeons"][0]["name"]
    f = tools.call(ctx, "dungeons", {"char": CHAR, "options": True, "dungeon": top})
    assert [x["name"] for x in f["dungeons"]] == [top]
    assert len(f["dungeons"][0]["top_items"]) >= len(d["dungeons"][0]["top_items"])


# The gear answer's own part (the footnotes every advice tool carries left out): geartools.fit_own holds it
# under geartools.GEAR_OWN_CHARS whatever the data adds.
GEAR_OWN_CHARS = geartools.GEAR_OWN_CHARS
FOOTNOTES = ("state", "rules_in_force", "official_changes", "coverage", "missing", "as_of")


def test_a_gear_answer_past_its_budget_makes_the_slots_that_gain_least_compact_first():
    """The gear answer's own part grows with the data (each source a line, each link a URL): fit_own takes it
    back under GEAR_OWN_CHARS by the slots' own rank, the least gain made compact first, counted in `trimmed`
    inside the budget; past every slot compact, tools.fit cuts the longest lists."""
    def slot(name, gain):
        best = {"item": f"{name} item", "item_id": gain, "gain_points": gain, "line": "x",
                "where": ["a long way " * 40] * 5}
        return {"slot": name, "worn": "w", "worn_standing": "50% of BiS", "best_now": best,
                "next_within_3_levels": None, "bis": {**best, "effort": "e"}, "pick": None}

    out = {"char": CHAR, "slots": [slot(f"s{g}", g) for g in (5, 1, 9, 3, 7)], "next_upgrades": [], "how": "h"}
    whole = size(out)
    cap = whole - 2 * size(out["slots"][0]) // 3
    got = geartools.fit_own(out, cap)
    assert size(got) <= cap and out["slots"][1].get("detail") is None  # the answer given is left as it was
    compact = [s["slot"] for s in got["slots"] if s.get("detail") == "compact"]
    assert compact and set(compact) == {f"s{g}" for g in (1, 3, 5, 7, 9)[:len(compact)]}
    assert got["trimmed"]["cut"] == {geartools.COMPACT_CUT: len(compact)}
    tiny = geartools.fit_own({**out, "next_upgrades": [{"item": "u", "where": ["y" * 300]}] * 30}, 3000)
    assert size(tiny) <= 3000 and tiny["trimmed"]["cut"][geartools.COMPACT_CUT] == 5
    assert geartools.fit_own(out, whole) is out


def test_gear_lists_the_limit_in_full_and_the_other_slots_in_a_line(lab):  # noqa: F811
    ctx, _ = lab
    g = tools.call(ctx, "gear", {"char": CHAR, "limit": 3})
    full = [s for s in g["slots"] if s.get("detail") != "compact"]
    assert 0 < len(full) <= 3 and len(g["slots"]) > len(full)
    for s in g["slots"]:
        if s.get("detail") == "compact":
            assert "worn_fit" in s  # an off-spec worn item is said on every slot (eval off_spec_weapon)
        if s.get("detail") == "compact" and s.get("best_now"):
            assert set(s["best_now"]) <= {*tools.SLIM_ITEM, "wowhead"}
            assert s["best_now"]["line"]
    listed = {u["item_id"] for u in g["next_upgrades"]}
    for s in full:  # an item next_upgrades holds whole is named here, never repeated
        best = s.get("best_now") or {}
        assert best.get("line") and (best.get("detail_in") == "next_upgrades") == (best.get("item_id") in listed)
    plain = tools.call(ctx, "gear", {"char": CHAR})
    assert size({k: v for k, v in plain.items() if k not in FOOTNOTES}) <= GEAR_OWN_CHARS


def plantools_keys(g: dict) -> set[str]:
    """The keys the gear options answer sets itself, without the footnotes every answer gets."""
    return {"char", "level", "zone", "spec", "mode", "mode_from", "pvp_rewards", "slot", "item", "slots", "why",
            "kinds", "buy_now", "auction_house", "standing_against", "favor_plan", "note", "options_cut"} & set(g)


def test_options_score_in_the_mode_asked(lab, monkeypatch):  # noqa: F811
    """A requested endgame mode reaches the planner but uses levelling weights below 60."""
    from wowstats.plan import planner

    ctx, _ = lab
    original, seen = planner.inputs, []

    def recording(*args, mode=None, **kwargs):
        seen.append(mode)
        return original(*args, mode=mode, **kwargs)

    monkeypatch.setattr(planner, "inputs", recording)
    lvl = tools.call(ctx, "gear", {"char": CHAR, "options": True})
    pve = tools.call(ctx, "gear", {"char": CHAR, "options": True, "mode": "pve"})
    assert seen == ["lvl", "pve"]
    assert pve["mode_from"] == "levelling until 60"
    assert lvl["mode"] == pve["mode"] and lvl["mode"]["key"] == "lvl"
    assert lvl["slots"] == pve["slots"]


@pytest.mark.parametrize("tool, args, says", [
    ("gear", {"options": True, "spec": "holy"}, "spec"),
    ("dungeons", {"options": True, "since": "7d"}, "since"),
])
def test_arguments_that_dont_go_with_options_are_refused(lab, tool, args, says):  # noqa: F811
    with pytest.raises(tools.ToolError, match=says):
        tools.call(lab[0], tool, {"char": CHAR, **args})


def test_list_metrics_without_a_filter_is_a_compact_index():
    out = analysistools.t_list_metrics(None, {})
    assert size(out) <= INDEX_BUDGET, size(out)
    cat = semantic.catalogue()["metrics"]
    listed = [n for m in out["models"].values() for n in m["metrics"]]
    assert sorted(listed) == sorted(m["name"] for m in cat)
    assert set(out["models"]) == {m["model"] for m in cat}
    # First level: a model in one line. Second: its metrics in full, every one of the index.
    assert all(m["about"] for m in out["models"].values())
    for model in ("change_kills", "gold_spend"):
        full = analysistools.t_list_metrics(None, {"model": model})
        assert [x["name"] for x in full["metrics"]] == out["models"][model]["metrics"] and "more" not in full
        assert all(x["caveats"] and x["group_by"] for x in full["metrics"])
    assert "names" in out["how"] and "model" in out["how"]


def test_list_metrics_filters_return_full_definitions():
    got = analysistools.t_list_metrics(None, {"names": ["played_s", "per_level"]})
    m = {x["name"]: x for x in got["metrics"]}
    assert set(m) == {"played_s"} and {"caveats", "group_by", "aggregation"} <= set(m["played_s"])
    assert [v["name"] for v in got["views"]] == ["per_level"] and got["views"][0]["columns"]
    by_model = analysistools.t_list_metrics(None, {"model": "levels"})
    assert by_model["metrics"] and {x["model"] for x in by_model["metrics"]} == {"levels"}
    assert size(by_model) <= INDEX_BUDGET
    found = analysistools.t_list_metrics(None, {"search": "death"})
    assert found["metrics"] and all("death" in (x["name"] + x["description"]).lower() for x in found["metrics"])
    store = analysistools.t_list_metrics(None, {"model": "players"})
    assert store["tool_metrics"] and not store["metrics"]


@pytest.mark.parametrize("args", [{"names": ["no_such_metric"]}, {"model": "no_such_model"}])
def test_list_metrics_refuses_an_unknown_name(args):
    with pytest.raises(tools.ToolError, match="list_metrics"):
        analysistools.t_list_metrics(None, args)


@pytest.fixture()
def fake_ctx():
    # What arrived per character (wowstats.missing.ARRIVED_Q): both fixture characters.
    arrived = [{"char": c, "feed": "wow-level", "n": 3, "last": "2026-11-17T21:40:00Z"} for c in (CHAR, fakes.ALT)]
    fake = fakes.FakeStores(logs=[("feed:* | stats by (char, feed", arrived)] + fakes.PREP + fakes.LOGS)
    yield tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url))
    fake.close()


def test_an_unknown_character_is_an_error(fake_ctx):
    r = inmem.call(fake_ctx, "levels", {"char": "Nobody-Nowhere"})
    assert r.is_error
    text = r.content[0].text
    assert "Nobody-Nowhere" in text and CHAR in text
    # Known, spelled with a space: still that character.
    assert not inmem.call(fake_ctx, "levels", {"char": CHAR.replace("-", " ")}).is_error


def test_a_new_store_on_a_port_another_used_is_read_afresh():
    """19 Dec, CI: `levels` for an unknown character answered as if known, once. A store that closed (no
    character on record: anyone passes) left its account list cached under its address, and the next store
    the OS gave the same port took it for its own."""
    empty = fakes.FakeStores(logs=list(fakes.PREP + fakes.LOGS))
    port = empty.httpd.server_address[1]
    assert not inmem.call(tools.Ctx(store=Store(vl_url=empty.url, vm_url=empty.url)), "levels",
                          {"char": "Nobody-Nowhere"}).is_error  # nothing on record: unknown and new look the same
    empty.close()
    arrived = [{"char": CHAR, "feed": "wow-level", "n": 3, "last": "2026-11-17T21:40:00Z"}]
    fake = fakes.FakeStores(logs=[("feed:* | stats by (char, feed", arrived)] + fakes.PREP + fakes.LOGS, port=port)
    try:
        assert fake.url == empty.url
        assert inmem.call(tools.Ctx(store=Store(vl_url=fake.url, vm_url=fake.url)), "levels",
                          {"char": "Nobody-Nowhere"}).is_error
    finally:
        fake.close()


def test_a_known_character_with_no_data_yet_is_not_an_error(fake_ctx):
    ctx = tools.Ctx(store=fake_ctx.store, default_char="Newbie-Fixture")
    r = inmem.call(ctx, "character_summary", {"char": "Newbie-Fixture"})
    assert not r.is_error, r.content[0].text


def test_an_unknown_metric_is_an_error(lab):  # noqa: F811
    r = inmem.call(lab[0], "query_metric", {"char": CHAR, "metrics": ["no_such_metric"]})
    assert r.is_error and "list_metrics" in r.content[0].text


def test_lookups_are_annotated_as_reads():
    for name in ("kb_get", "kb_lookup", "kb_search", "play_sql", "query_metric"):
        a = server.annotations(tools.BY_NAME[name])
        assert a.read_only_hint is True, name


def test_pve_asked_before_60_says_it_scores_the_set_to_keep(lab):  # noqa: F811
    """gear with mode pve below 60: the level-60 PvE weights, labelled as the set to keep (coaching step 5)."""
    ctx, _ = lab
    lvl = tools.call(ctx, "gear", {"char": CHAR, "spec": "holy"})
    pve = tools.call(ctx, "gear", {"char": CHAR, "spec": "holy", "mode": "pve"})
    assert "mode_bank" not in lvl and pve["mode_bank"] and pve["mode_from"] == "asked"
    assert pve["mode"] != lvl["mode"] and pve["weights_from"]["note"] != lvl["weights_from"]["note"]


BIG_TOOLS = [("plan_session", {"days": 1, "hours_per_day": 2}), ("dungeons", {"options": True}),
             ("play_analysis", {}), ("talent_changes", {}), ("professions", {}), ("list_metrics", {}),
             ("gear", {"options": True}), ("character_summary", {})]


def test_every_answer_stays_under_the_cap_and_the_full_state_rides_on_the_summary_only(lab):  # noqa: F811
    """The eval of 2026-12-09: plan_session 114k characters, dungeons, play_analysis, talent_changes, professions
    and list_metrics 57-140k, each with the ~10k state and rules block; only the knowledge-base tools were cut."""
    ctx, _ = lab
    sizes = {}
    for name, args in BIG_TOOLS:
        out = tools.call(ctx, name, {"char": CHAR, **args}) if name != "list_metrics" else tools.call(ctx, name, {})
        # Measured as the client gets it: the links are in (the local check of 2026-12-09 found gear and
        # professions 2-3k over the cap, the links added after the cut).
        assert wowhead.annotate(out) == out, name
        sizes[name] = size(out)
        if name != "character_summary" and isinstance(out.get("state"), dict):
            assert out["state"] == tools.STATE_POINTER, name
    assert all(n <= tools.ANSWER_CHARS for n in sizes.values()), sizes


def test_a_long_answer_is_cut_in_its_entries_and_a_page_pages():
    """fit_body: the footnotes kept, each entry's own lists cut before whole entries; a paged list pages."""
    blocks = [{"block": i, "steps": [{"say": "x" * 300} for _ in range(40)]} for i in range(10)]
    out = tools.fit_body({"char": CHAR, "blocks": blocks, "coverage": {"recorder": "complete"}}, 40_000)
    assert size(out) <= 40_000 and len(out["blocks"]) == 10 and out["coverage"] == {"recorder": "complete"}
    page = {"char": CHAR, "offset": 0, "total": 300, "rows": [{"say": "y" * 400} for _ in range(300)]}
    got = tools.fit_body(page, 40_000)
    assert size(got) <= 40_000 and got["next_offset"] == len(got["rows"]) < 300


def test_the_footnotes_cut_never_moves_with_the_coverage():
    """18 Dec 2026: footnotes past a third of the cap were cut with the coverage in their share, so a shorter
    coverage (an unreadable ForeverDB) kept more coming rules in character_summary."""
    rules = {"rules_in_force": {"coming": [{"effect": "z" * 400} for _ in range(40)]}, "state": {"pace": "p"}}

    def cut(coverage: dict) -> dict:
        got = tools.fit_body({"char": CHAR, "body": "b", **rules, "coverage": coverage}, 40_000)
        assert size(got) <= 40_000
        return {k: v for k, v in got.items() if k != "coverage"}

    short, long = cut({"recorder": "complete"}), cut({f"source{i}": "x" * 100 for i in range(20)})
    assert short == long and len(short["rules_in_force"]["coming"]) < 40


def test_an_options_badge_is_on_its_slots_own_standing():
    """The eval of 2026-12-09: one gear answer said the main hand stood at 54% of BiS and, in its options, "70% ->
    100%": the options read the plan's advice, the slot the gear answer's, at two moments of a rebuild."""
    from wowstats.mcp import plantools

    opt = {"item": "Staff of Fixtures", "item_id": 1, "bis_pct": 100, "bis_pct_worn": 70, "delta_pct": 30,
           "bis_tier": "bis", "bis_tier_worn": None, "line": "70% → 100% on your weapons"}
    plain = {"slots": [{"slot": "Main hand", "worn": "Staff of Lore", "worn_standing": "54% of BiS"}]}
    got = plantools._join_slots([{"slot": "Main hand", "options": [opt]}], plain, "", "")[0]
    o = got["options"][0]
    assert got["worn_standing"] == "54% of BiS" and o["bis_pct_worn"] == 54 and o["bis_pct"] == 77
    assert o["line"] == "54% → 77% on your weapons" and o["delta_pct"] == 23
    same = plantools._join_slots([{"slot": "Main hand", "options": [{**opt, "bis_pct_worn": 54}]}], plain, "", "")
    assert same[0]["options"][0]["bis_pct"] == 100  # they agree: untouched
    # A ring's option replaces one of the pair, the slot's standing may be the other's: left as it is.
    ring = {"slots": [{"slot": "Finger", "worn": "Band of Fixtures", "worn_standing": "87% of BiS"}]}
    got = plantools._join_slots([{"slot": "Finger", "options": [{**opt, "bis_pct_worn": 34}]}], ring, "", "")
    assert got[0]["options"][0]["bis_pct_worn"] == 34 and got[0]["options"][0]["bis_pct"] == 100


def test_a_login_of_seconds_is_left_out_of_the_recent_pace():
    """The eval of 2026-12-09: the newest "session" was an 18-second login with no XP, counted in "the last 3
    sessions" unless skipped by hand."""
    def s(start, end, xp, short=False):
        return {"start": start, "end": end, "xp_gained": xp, **({"short": tools.SHORT_SESSION_WHY} if short else {})}

    got = tools.recent_pace([s("2026-12-09T05:14:00Z", "2026-12-09T05:14:18Z", None, short=True),
                             s("2026-12-08T18:00:00Z", "2026-12-08T20:00:00Z", 50_000),
                             s("2026-12-07T18:00:00Z", "2026-12-07T19:00:00Z", 20_000),
                             s("2026-12-06T18:00:00Z", "2026-12-06T19:00:00Z", 23_000),
                             s("2026-12-05T18:00:00Z", "2026-12-05T23:00:00Z", 1)])
    assert got == {"sessions": 3, "xp": 93_000, "dur": dur(4 * 3600), "xp_per_hour": 23_250,
                   "short_left_out": 1}
