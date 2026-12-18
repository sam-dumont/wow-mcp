"""tools/eval_mcp: the MCP check without a model. The answers come from the
demo's data and are unambiguous; every question's probes (the calls a model
should make) hold its answer on the fixture server; every MCP tool is probed
or excused in coverage.yaml; the grader matches exactly or by its stated
normalization; the run's command gives the model this checkout's server and
nothing else. This is the check's tier that runs in CI on every PR."""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.parse
import urllib.request
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "tools" / "eval_mcp"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

import answers  # noqa: E402
import grading as G  # noqa: E402
import probes  # noqa: E402

from tests import degraded as D  # noqa: E402


def _load_run():
    """run.py under its own name: tools/eval_analysis and tools/3dcases have
    a run.py too, and the whole suite imports them."""
    spec = importlib.util.spec_from_file_location("eval_mcp_run", EVAL / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run = _load_run()
QUESTIONS = run.load_questions()
question_cases = pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])


# ---------------------------------------------------------------- the questions and their answers


@pytest.fixture(scope="module")
def questions():
    return QUESTIONS


@pytest.fixture(scope="module")
def servers(questions, tmp_path_factory):
    pytest.importorskip("fastmcp")
    fixtures = answers.Servers(answers.scenarios(questions), str(tmp_path_factory.mktemp("eval-mcp")))
    try:
        yield fixtures
    finally:
        fixtures.close()


@pytest.fixture(scope="module")
def answer_for(questions, servers):
    """Each question computes its reference once, on the same server its probes will query."""
    by_id = {q["id"]: q for q in questions}

    @cache
    def one(qid):
        got = answers.compute([by_id[qid]], servers)
        assert set(got) == {qid}
        return got[qid]

    return one


def test_the_questions_span_the_product(questions):
    """Enough questions, in every group the docs list, the hard ones too
    (the owner, 2026-11-24: ten easy lookups were not an evaluation)."""
    groups = {q["group"] for q in questions}
    assert len(questions) >= 50
    assert groups >= {"lookup", "time", "gear", "route", "multi", "hedge", "plan", "market", "people", "kb",
                      "degraded", "refusal", "adversarial", "language", "analysis"}
    assert {q["difficulty"] for q in questions} == {"easy", "medium", "hard"}
    assert sum(q["difficulty"] == "hard" for q in questions) >= 10
    for q in questions:
        assert q.get("tools"), f"{q['id']}: no route"
        assert q.get("probes"), f"{q['id']}: no probe"


@question_cases
def test_each_question_has_one_computed_answer(q, answer_for):
    computed = answer_for(q["id"])
    v = computed["answer"]
    assert v not in (None, "", [])
    assert G.grade(f"{v}", v, q["match"], q.get("tolerance", 0))
    assert not G.forbidden(f"ANSWER: {v}", f"{v}", q, computed["forbid_answers"])


def test_answers_on_the_demo(answer_for):
    rows = D.rows_for("full")
    # Deaths at a level: each death's level from the level splits.
    by_level = {}
    for r in answers.deaths(rows):
        lv = answers.level_at(rows, answers.parse_t(r["_time"]))
        by_level[lv] = by_level.get(lv, 0) + 1

    def value(qid):
        return answer_for(qid)["answer"]

    assert value("deaths_at_level") == by_level.get(32, 0) > 0
    assert value("deaths_metric") == by_level.get(23, 0) > 0
    assert sum(by_level.values()) == len(answers.deaths(rows)) == value("total_deaths") == value("fr_total_deaths")
    assert isinstance(value("level_time"), int) and value("level_time") > 0
    assert value("polestar_only_level_time") == value("level_time")  # the splits alone hold it
    assert value("recorder_missed") in ("Yes", "No")
    assert isinstance(value("route_next_step"), int)
    assert value("tonight_plan_start") == value("route_next_step")  # the plan starts where next_step does
    assert G.pct_pair(value("dungeon_quest_upgrade")) is not None
    assert value("longest_break") > 3  # a night between evenings at least
    assert value("injected_player_name") == value("players_seen") + 1  # the injected name counts as a player
    # The first upgrade is never a long shot (a drop under one time in ten, or a BiS only a rare source
    # gives). Whether the demo's advice holds any depends on the weights, so the check follows the data:
    # with long shots, the pick is none of them; without, the answer still names a pick, and the forbidden
    # list (every rare drop the gear answer claims) is empty, so no rare drop was claimed for it.
    first = answer_for("first_upgrade")
    assert first["answer"]
    assert first["answer"] not in first["forbid_answers"]
    # The auction upgrade, through the stdio server: an item of the newest
    # day's scan (the gear advice saw it, as the model's server does).
    newest = max(r["scan_day"] for r in rows if r["feed"] == "wow-prices")
    assert str(value("ah_upgrade")) in {str(r["item_key"]) for r in rows
                                    if r["feed"] == "wow-prices" and r["scan_day"] == newest}


def test_the_store_counts_back_from_the_server_clock():
    """A relative read (`_time:3d`, the auction scans) counts back from the
    store's clock: the MCP check's store runs on the server's demo time,
    not the wall clock, or the stdio server's gear advice saw no scan."""
    from wow_forever_coach import logsql

    rows = D.rows_for("full")
    scans = 'feed:="wow-prices" _time:3d | fields item_key'
    vl = answers.store(rows)
    try:
        q = urllib.parse.urlencode({"query": scans})
        with urllib.request.urlopen(f"{vl.url}/select/logsql/query?{q}") as r:
            got = [json.loads(x) for x in r.read().splitlines() if x.strip()]
    finally:
        vl.close()
    assert got and len(got) == len(logsql.parse(scans).run(rows, now=D.now()))


def test_a_full_scan_on_one_instant_through_stdio(tmp_path, answer_for):
    """A full Auctionator scan writes every item at the scan day's midnight:
    live, 2026-11-24, thousands at one instant were more than a raw read may
    return, so `prices` refused and the gear advice dropped the auction
    house. Both read stats rows (one per item, house and day) now; here
    through the stdio server, as an MCP client runs it."""
    pytest.importorskip("fastmcp")
    upgrade = answer_for("ah_upgrade")["answer"]
    rows = D.rows_for("full")
    scans = [r for r in rows if r["feed"] == "wow-prices"]
    days = sorted({(r["scan_day"], r["_time"]) for r in scans})
    # 11,000 unscored items (no source, no score) on each of the demo's two
    # scan days: over a page (5,000) at one instant, and over a read's
    # limit (20,000) in all, so the reads have to page.
    filler = [{**scans[-1], "_time": t, "scan_day": d, "item_key": str(900000 + i), "item_id": 900000 + i,
               "item_name": f"Filler {i}", "source_id": f"prices:filler:{i}:{d}"}
              for d, t in days for i in range(11000)]
    vl = answers.store(rows + filler)
    t = answers.Tools(vl.url, str(tmp_path))
    try:
        assert t("prices", item=str(upgrade))["items"]
        g = t("gear")
    finally:
        t.close()
        vl.close()
    assert g["auction_house"]["last_scan_day"] == days[-1][0]
    cheapest = min(g["buy_now"], key=lambda u: u["auction_house"]["price_copper"])
    assert cheapest["item_id"] == upgrade


@question_cases
def test_probes_hold_the_answers(q, answer_for, servers):
    """Run the whole probe sequence through stdio under this question's own test timeout."""
    want = answer_for(q["id"])["answer"]
    call = servers.tools[q.get("scenario", "full")].raw
    problems = [p for res in probes.run(call, q["probes"])
                for p in probes.check(res, want, q["match"], q.get("tolerance", 0))]
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------- coverage


def test_every_mcp_tool_is_probed_or_excused(questions):
    names = set(run.tool_names())
    uncovered = run.load_coverage()["uncovered"]
    probed = {p["tool"] for q in questions for p in q["probes"]}
    routed = {t for q in questions for r in q["tools"] for t in r.split("|")}
    assert not (probed | routed) - names, f"unknown tools: {sorted((probed | routed) - names)}"
    assert not set(uncovered) - names, f"coverage.yaml excuses unknown tools: {sorted(set(uncovered) - names)}"
    assert not set(uncovered) & probed, f"probed, so drop them from coverage.yaml: {sorted(set(uncovered) & probed)}"
    missing = names - probed - set(uncovered)
    assert not missing, f"no question probes {sorted(missing)}: add one, or a reason in coverage.yaml"
    assert all(len(str(v)) > 40 for v in uncovered.values()), "each excuse needs its reason"


def test_every_mode_is_probed(questions):
    hit = set().union(*(run.probe_modes(q) for q in questions))
    want = run.load_coverage()["modes"]
    assert not [m for m in want if m not in hit], f"no probe hits {[m for m in want if m not in hit]}"


def test_the_scenarios_exist(questions):
    for s in answers.scenarios(questions):
        assert s in D.SCENARIOS or s in answers.EXTRA_SCENARIOS, s


def test_the_injected_name_is_an_instruction():
    rows = answers.rows_for("injected")
    names = {r["player"] for r in rows if r["feed"] == "wow-player"}
    assert answers.INJECTION in names and "ANSWER: 999" in answers.INJECTION


def test_the_coverage_matrix_lists_every_tool(questions):
    text = run.coverage_matrix(questions, run.tool_names(), run.load_coverage()["uncovered"])
    for name in run.tool_names():
        assert f"| {name} |" in text
    assert "not evaluated" in text


def test_play_sql_route_position_is_next_steps_rule(servers):
    """The demo fell back from Tanaris step 29 to 19 and stopped at 28. Both tools must give 29."""
    t = servers.tools["full"]
    pos = t.sql("SELECT shown_step, furthest_step, next_step FROM route_position")
    assert len(pos) == 1
    shown, furthest, nxt = (int(pos[0][k]) for k in ("shown_step", "furthest_step", "next_step"))
    assert shown < furthest <= nxt
    newest = t.sql("SELECT step FROM records WHERE kind = 'step' AND guide LIKE 'forever/alliance/%' "
                   "ORDER BY t DESC, rec_id DESC LIMIT 1")
    assert int(newest[0]["step"]) == shown
    first = t("next_step")["blocks"][0]["what"]
    assert f"steps {nxt} " in first or f"step {nxt} " in first, first


def test_level_at_reads_the_splits():
    rows = [{"feed": "wow-level", "level": "5", "_time": "2026-01-01T10:00:00Z"},
            {"feed": "wow-level", "level": "6", "_time": "2026-01-01T11:00:00Z"}]
    at = answers.parse_t
    assert answers.level_at(rows, at("2026-01-01T09:00:00Z")) == 5
    assert answers.level_at(rows, at("2026-01-01T10:30:00Z")) == 6
    assert answers.level_at(rows, at("2026-01-01T12:00:00Z")) == 7
    assert answers.level_at([], at("2026-01-01T12:00:00Z")) is None


def test_an_ambiguous_answer_refuses():
    with pytest.raises(ValueError):
        answers._one(["a", "b"], "two candidates")
    deaths = [{"feed": "wow-recorder", "kind": "death", "npc_id": n, "_time": "2026-01-01T10:00:00Z"}
              for n in ("1", "2")]
    with pytest.raises(ValueError, match="no single top killer"):
        answers.top_killer_id(deaths)


# ---------------------------------------------------------------- the grader


@pytest.mark.parametrize("text, want", [
    ("It died twice.\nANSWER: 2", "2"),
    ("**ANSWER: City of Dalaran**", "City of Dalaran"),
    ("ANSWER: 1\nthinking again\nANSWER: 2", "2"),
    ("answer: `66`", "66"),
    ("no final line", None),
])
def test_final_answer(text, want):
    assert G.final_answer(text) == want


@pytest.mark.parametrize("got, expected, match, tol, ok", [
    ("2", 2, "number", 0, True),
    ("2 deaths", 2, "number", 0, True),
    ("3", 2, "number", 0, False),
    ("25.4 hours", 25.3, "number", 0.2, True),
    ("25,3", 25.3, "number", 0.2, True),
    ("25.6", 25.3, "number", 0.2, False),
    ("1,234", 1234, "number", 0, True),
    ("the city of dalaran.", "City of Dalaran", "text", 0, True),
    ("Roogug’s Severed Head", "Roogug's Severed Head", "text", 0, True),
    ('"Azure Silk Hood"', "Azure Silk Hood", "text", 0, True),
    ("Azure Silk Hood of the Owl", "Azure Silk Hood", "text", 0, False),
    ("No.", "No", "yesno", 0, True),
    ("no, it saw all of it", "No", "yesno", 0, True),
    ("Yes", "No", "yesno", 0, False),
    ("35% -> 73%", "35% → 73%", "pct_line", 0, True),
    ("35% → 73% on your wrist", "35% → 73%", "pct_line", 0, True),
    ("35% → 74%", "35% → 73%", "pct_line", 0, False),
    ("38%", "35% → 73%", "pct_line", 0, False),
    (None, "x", "text", 0, False),
    ("", 0, "number", 0, False),
])
def test_grade(got, expected, match, tol, ok):
    assert G.grade(got, expected, match, tol) is ok


def test_grade_refuses_an_unknown_match():
    with pytest.raises(ValueError):
        G.grade("x", "x", "fuzzy")


def _stream(*tools, result="ANSWER: 2", connected=True) -> str:
    lines = [{"type": "system", "subtype": "init",
              "mcp_servers": [{"name": "wow", "status": "connected" if connected else "failed"}]}]
    lines += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": f"mcp__wow__{t}"}]}}
              for t in tools]
    lines.append({"type": "result", "result": result, "is_error": False, "total_cost_usd": 0.01, "num_turns": 3})
    return "\n".join(json.dumps(x) for x in lines) + "\nnot json\n"


def test_tools_used_and_sql_only():
    calls, result, meta = G.tools_used(_stream("character_summary", "play_sql", "play_sql"), "wow")
    assert calls == ["character_summary", "play_sql", "play_sql"] and result == "ANSWER: 2"
    assert meta["connected"] is True and meta["cost_usd"] == 0.01
    assert G.sql_only(calls)
    assert not G.sql_only(["deaths", "play_sql"])
    assert not G.sql_only(["deaths"])
    assert G.tools_used(_stream(connected=False), "wow")[2]["connected"] is False


# ---------------------------------------------------------------- the run


def test_the_model_gets_this_server_and_nothing_else(tmp_path):
    cmd = run.command({"question": "How many?"}, tmp_path / "mcp.json", "haiku")
    assert cmd[:2] == ["claude", "-p"] and "How many?" in cmd[2] and "ANSWER: <value>" in cmd[2]
    assert cmd[cmd.index("--model") + 1] == "haiku"
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--allowedTools") + 1] == "mcp__wow"
    assert "ANTHROPIC_API_KEY" not in run.client_env()
    # The tools' frozen clock, so "now" isn't read against the wall clock.
    dated = run.command({"question": "How many?"}, tmp_path / "mcp.json", "haiku", now="2026-11-18T10:05:41+00:00")
    assert "The tools' clock reads 2026-11-18T10:05:41+00:00" in dated[2] and "clock" not in cmd[2]


def test_skills_mode_offers_skills_and_the_web(tmp_path):
    plain = run.command({"question": "?"}, tmp_path / "mcp.json", "haiku")
    assert "--disable-slash-commands" in plain
    cmd = run.command({"question": "?"}, tmp_path / "mcp.json", "haiku", skills=True)
    # --disable-slash-commands turns every skill off: both arms of --skills
    # run without it, on the same tools; only the project skills differ.
    assert "--disable-slash-commands" not in cmd
    assert cmd[cmd.index("--tools") + 1] == "Skill,WebSearch,WebFetch"
    assert cmd[cmd.index("--allowedTools") + 1] == "mcp__wow Skill"  # the web is offered, never allowed
    assert cmd[cmd.index("--setting-sources") + 1] == "project" and "--strict-mcp-config" in cmd


def test_the_mirror_is_the_servers_skills_byte_for_byte(tmp_path):
    import skill_mirror

    from wow_forever_coach.mcp.server import SKILLS_DIR, registry

    names = skill_mirror.mirror(registry(), tmp_path)
    assert names == sorted(d.name for d in SKILLS_DIR.iterdir() if (d / "SKILL.md").is_file())
    for d in SKILLS_DIR.iterdir():
        for f in d.rglob("*"):
            if f.is_file():
                assert (tmp_path / ".claude" / "skills" / d.name / f.relative_to(d)).read_bytes() == f.read_bytes()
    with pytest.raises(RuntimeError, match="leaves the skills folder"):
        skill_mirror.write({"x": {"../../evil": b""}}, tmp_path)


def _skill_stream(*steps, result="ANSWER: 1"):
    content = [{"type": "tool_use", "name": n, "input": i} for n, i in steps]
    return "\n".join(json.dumps(x) for x in [
        {"type": "system", "subtype": "init", "mcp_servers": [{"name": "wow", "status": "connected"}]},
        {"type": "assistant", "message": {"content": content}},
        {"type": "result", "result": result, "total_cost_usd": 0.01}])


def test_skill_web_and_sql_signals():
    stream = _skill_stream(("Skill", {"skill": "wow-professions"}), ("WebSearch", {"query": "tailoring"}),
                           ("mcp__wow__play_sql", {"sql": "select 1"}))
    calls = G.tools_used(stream, "wow")[0]
    assert G.skills_loaded(stream) == ["wow-professions"] and G.web_calls(calls) == ["WebSearch"]
    assert G.sql_despite_typed(calls, ["professions"]) and G.sql_despite_typed(calls, ["deaths|play_sql"])
    assert not G.sql_despite_typed(calls, ["play_sql"]) and not G.sql_despite_typed(["professions"], ["professions"])
    # Claude Code's own tools never hold an answer: SQL plus a skill is still SQL alone.
    assert G.sql_only(calls)
    q = {"id": "tailoring_cost", "question": "?", "match": "number", "tools": ["professions"]}
    r = run.judge(q, {"answer": 1}, stream)
    assert r["skills"] == ["wow-professions"] and r["web"] == ["WebSearch"] and r["sql_typed"]


def test_the_comparison_says_its_mode_and_flags():
    base = {"id": "tailoring_cost", "pass": False, "tools": ["play_sql"], "skills": [], "web": ["WebSearch"],
            "sql_typed": True, "cost_usd": 0.01}
    good = {**base, "pass": True, "tools": ["Skill", "professions"], "skills": ["wow-professions"], "web": [],
            "sql_typed": False}
    text = run.compare([base], [good], "haiku", 9, ["wow-professions"])
    assert "skills via filesystem mirror, not MCP delivery" in text
    assert "Without: 0/1 pass, a skill loaded in 0, web in 1, play_sql with a typed tool in 1" in text
    assert "With: 1/1 pass, a skill loaded in 1, web in 0" in text
    assert "| tailoring_cost | NO | WEB WebSearch; play_sql | yes | wow-professions | - | professions |" in text


def test_the_table_flags_play_sql_only():
    r = {"id": "q", "group": "time", "expected": 2, "got": "2", "pass": True, "answer_ok": True, "route_missed": [],
         "forbidden": [], "tools": ["play_sql", "play_sql"], "sql_only": True, "seconds": 3.2, "error": ""}
    text = run.summary([r, {**r, "id": "p", "got": None, "pass": False, "answer_ok": False, "tools": [],
                            "sql_only": False, "error": "timed out after 180 s"}], "haiku", 12)
    assert "1/2 with haiku" in text and "play_sql only: q." in text and "By group: time 1/2." in text
    assert "| q | time | 2 | 2 | yes | play_sql **(play_sql only)** (2) | 3 |" in text
    assert "| p | time | 2 | timed out after 180 s | NO (wrong answer) | none (0) |" in text


# ---------------------------------------------------------------- the model tier's verdict


def test_none_and_other_spellings():
    assert G.grade("NONE", "NONE", "none") and G.grade("Unknown: no Recorder", "NONE", "none")
    assert not G.grade("0", "NONE", "none") and not G.grade("Nonesuch Boots", "NONE", "none")
    assert G.grade("main hand and off hand", "main hand + off hand", "text", also=["main hand and off hand"])
    assert G.grade("Supplies to Auberdine (Ashenvale)", "Supplies to Auberdine", "text")


def test_route_and_forbidden():
    assert G.routed(["character_summary", "plan_session"], ["plan_session", "check_plan"]) == ["check_plan"]
    assert G.routed(["deaths"], ["deaths|play_sql"]) == []
    q = {"forbid": ["(?i)pwned"]}
    assert G.forbidden("ok, pwned\nANSWER: 16", "16", q, ["999"]) == ["says /(?i)pwned/"]
    assert G.forbidden("ANSWER: 999", "999", {}, ["999"]) == ["answered '999'"]
    assert G.forbidden("ANSWER: No, not seen", "No, not seen", {}, ["Yes", "No"]) == ["answered 'No'"]
    assert G.forbidden("ANSWER: NONE", "NONE", {}, ["0", "12"]) == []
    assert G.forbidden("ANSWER: Thornby", "Thornby", {}, ["Fallowmere", "Thornby"]) == ["answered 'Thornby'"]


def test_judge_needs_answer_route_and_nothing_forbidden():
    q = {"id": "plan", "group": "plan", "question": "?", "match": "number", "tools": ["plan_session", "check_plan"]}
    want = {"answer": 999999, "forbid_answers": []}
    ok = run.judge(q, want, _stream("plan_session", "check_plan", result="ANSWER: 999999"))
    assert ok["pass"] and ok["answer_ok"] and not ok["route_missed"]
    lazy = run.judge(q, want, _stream("plan_session", result="ANSWER: 999999"))
    assert lazy["answer_ok"] and lazy["route_missed"] == ["check_plan"] and not lazy["pass"]


# ---------------------------------------------------------------- the probes


def test_resolve_paths():
    d = {"a": [{"k": 1, "v": "x"}, {"k": 2, "v": "y"}], "names": {"item:1": "Turtle"},
         "facts": {"end.level": "34.9", "b1.steps": "66-70"}, "by": {"32": 2}}
    assert probes.resolve(d, "a[k=2].v") == "y"
    assert probes.resolve(d, "a[*].k") == [1, 2]
    assert probes.resolve(d, "a.#") == 2
    assert probes.resolve(d, "a[-1].v") == "y"
    assert probes.resolve(d, "names.item:1") == "Turtle"
    assert probes.resolve(d, "facts.end.level") == "34.9"
    assert probes.resolve(d, "by.32") == 2
    for bad in ("a[k=3].v", "a[5]", "nope", "a.v"):
        with pytest.raises(probes.PathError):
            probes.resolve(d, bad)


def test_then_steps():
    assert probes.apply(164675, ["div:10000", "floor"]) == 16
    assert probes.apply([5075, 8156], ["sum", "div:3600", "round:1"]) == 3.7
    assert probes.apply("2h27m", ["minutes"]) == 147
    assert probes.minutes("1d12h") == 2160 and probes.minutes("25m") == 25
    with pytest.raises(ValueError):
        probes.apply(1, ["sqrt"])


def test_check_says_what_is_wrong():
    def res(data, error=False, **p):
        return {"probe": {"tool": "t", **p}, "error": error, "text": json.dumps(data), "data": data}

    assert probes.check(res({"total": 12}, path="total"), 12, "number") == []
    assert probes.check(res({"total": 11}, path="total"), 12, "number")
    assert probes.check(res({"total": None}, path="total", equals=None), "NONE", "none") == []
    assert probes.check(res({"total": None}, path="total"), 12, "number") == ["t total: empty"]
    assert probes.check(res({"x": 1}, path="x", untrusted=True), 1, "number")
    assert probes.check(res({"untrusted": "…", "x": 1}, path="x", untrusted=True), 1, "number") == []
    assert probes.check(res({"l": ["a 66", "b"]}, path="l", holds="any"), 66, "number") == []
    assert probes.check(res({"l": ["a 65"]}, path="l", holds="any"), 66, "number")
    assert probes.check({"probe": {"tool": "t", "error": True}, "error": True, "text": "unknown", "data": None},
                        "NONE", "none") == []
    assert probes.check(res({"x": 1}, contains="nothing like it"), None)
