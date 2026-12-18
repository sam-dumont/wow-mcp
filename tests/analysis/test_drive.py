"""The analysis tools over MCP: the prompt as a tool, the brief, the judge."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from wow_forever_coach.analysis import drive, prep
from wow_forever_coach.analysis.statefiles import load_state
from wow_forever_coach.mcp import prompts, tools
from wow_forever_coach.money import price_text

DATA = Path(__file__).resolve().parent.parent / "data" / "analysis-events.jsonl.gz"
CHAR = "Testpriest-Fixture"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    with gzip.open(DATA) as f:
        rows = [json.loads(x) for x in f]
    monkeypatch.setattr(prep, "query", lambda store, stream, char: [dict(r) for r in rows])
    drive._WS.clear()
    e = {"ANALYSIS_STATE_DIR": str(tmp_path), "KB_GAME_TABLES": "off", "VL_URL": "http://unused"}
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    return e


class FakeStore:
    vl_url, vl_archive_url, logs_filter, hot_days, stream = "http://unused", "", "feed:wow-*", 89, "feed:wow-*"


def call(name, args, char=CHAR):
    return tools.call(tools.Ctx(store=FakeStore(), default_char=CHAR), name, {"char": char, **args} if char else args)


def measured(metric: str) -> float:
    """The fixture's value of `metric` as query_metric says it: it moves when the fixture is rebuilt from
    new Polestar data, so a test reads it rather than pinning it."""
    return float(call("query_metric", {"metrics": [metric]})["result"].split("\n")[1])


def test_the_tools_drive_a_run(env):
    a = call("analyse", {"goals": "Gear for dungeons."})
    assert "analysis_brief" in a["instructions"] and "Gear for dungeons." in a["instructions"]
    b = call("analysis_brief", {"goals": "Gear for dungeons."})
    assert b["goals"] == "Gear for dungeons." and b["next"]["pass"] == "lane" and b["lane"]["facts"]
    schema = call("analysis_brief", {"section": "schema"})
    assert schema["text"].startswith("# Views per grain") and "## per_level" in schema["text"]  # the views first
    pages = [call("analysis_brief", {"section": "schema", "page": p})["text"] for p in range(1, schema["pages"] + 1)]
    # The raw tables after them. A heading that opens a page has no line before it.
    assert any(("\n" + t).count("\n## levels (") for t in pages)
    q = call("play_sql", {"query": "SELECT level, played_s FROM levels ORDER BY level LIMIT 3"})
    assert q["result"].startswith("level\tplayed_s") and not q["more"]
    sql = "SELECT COUNT(*) AS n FROM levels"
    n = drive.workspace(env, CHAR).judge.first_row(sql)["n"]
    good = {"key": "levels-count", "title": "{n} levels", "claim": "You have {n} levels on record.", "sql": sql,
            "expect": {"n": n}, "relevance": 1, "kb": ["note:nothing-here"]}
    ok = call("propose_finding", {"finding": json.dumps(good)})  # JSON text, as some clients send it
    assert ok["stored"] and ok["new"] and str(n) in ok["finding"]["text"] and ok["kb_unknown"] == ["note:nothing-here"]
    bad = call("propose_finding", {"finding": {**good, "key": "levels-wrong", "expect": {"n": n + 5}}})
    assert not bad["stored"] and "re-run" in bad["why"]
    typed = call("propose_finding", {"finding": {**good, "key": "levels-typed", "claim": "You have 4210 levels."}})
    assert not typed["stored"] and "neither a placeholder" in typed["why"]
    assert list(load_state(env, CHAR)["findings"]) == ["levels-count"]
    # A refusal fixed on the retry stops counting as one.
    fixed = call("propose_finding", {"finding": {**good, "key": "levels-wrong"}})
    assert fixed["stored"]
    call("kb_lookup", {"ids": ["quest:0"]})
    pr = call("analysis_progress", {})["run"]
    assert pr["queries"] == 1 and pr["proposed"] == 4 and pr["verified"] == 2 and len(pr["refused"]) == 1
    assert pr["fixed_on_retry"] == 1
    assert pr["kb_calls"] == 1
    # A run's tools name the character every time: no silent default.
    with pytest.raises(tools.ToolError, match="char is required"):
        call("play_sql", {"query": "SELECT 1", "run": pr["id"]}, char=None)
    # An ad-hoc question (no run, no lane) defaults the character like every other tool (9 Dec eval: three
    # refused calls).
    assert call("play_sql", {"query": "SELECT 1 AS one"}, char=None)["rows"] == 1
    assert call("query_metric", {"metrics": ["deaths"]}, char=None)["rows"]
    old = call("analysis_submit", {"pass": "survey", "answer": {"questions": ["Only one?"]}})
    assert not old["accepted"] and old["why"] == "the run is at lanes, not survey"
    # The kept analysis is the character's own.
    assert {f["key"] for f in call("play_analysis", {})["findings"]} == {"levels-count", "levels-wrong"}
    assert {f["key"] for f in call("whats_new", {})["new"]} == {"levels-count", "levels-wrong"}


def test_query_metric_counts_like_play_sql(env):
    """External review of 0.7.0-rc.5: a query_metric call counted as no
    query at all."""
    call("analysis_brief", {})
    assert call("analysis_progress", {})["run"]["queries"] == 0
    got = call("query_metric", {"metrics": ["deaths"]})
    assert got["rows"] == 1
    assert call("analysis_progress", {})["run"]["queries"] == 1
    # A refused one counts as a query, like play_sql's, and touches nothing.
    with pytest.raises(tools.ToolError, match="no_such_metric"):  # an error the client sees as one (isError)
        call("query_metric", {"metrics": ["no_such_metric"]})
    assert call("analysis_progress", {})["run"]["queries"] == 2


def test_the_prompt_and_the_ask_links_carry_no_data():
    text = prompts.analyse_text(CHAR, "")
    assert CHAR in text and "analysis_brief" in text
    msg = prompts.analyse_messages(CHAR, "be quick")[0]["content"]["text"]
    assert "be quick" in msg
    assert "analyse" in {p["name"] for p in prompts.PROMPTS}


def test_the_store_is_read_in_small_pages():
    """The events' VictoriaLogs may run with a 1 GiB limit: one character, small pages, nothing cut."""
    seen = []

    class Store:
        def vl(self, query, keys=(), ops=None, limit=0):
            seen.append((query, limit))
            return []

    prep.query(Store(), "feed:wow-*", CHAR)
    assert seen == [(f'feed:wow-* char:in("Testpriest Fixture", "{CHAR}") -feed:wow-player -feed:wow-prices '
                     '-feed:wow-combatlog', prep.VL_PAGE)] and prep.VL_PAGE <= 5000


# The review's proof (2026-11-20): `||` over a string_agg builds one value
# DuckDB's memory_limit doesn't count; 64 of them took 3 GB containers down.
BOMB = ("WITH a AS (SELECT string_agg('xxxxxxxxxxxxxxxx','') AS x FROM range(1000000)) "
        "SELECT length(" + " || ".join(["x"] * 64) + ") FROM a")


def test_play_sql_value_bomb_stops_only_the_query(env, monkeypatch):
    """The query dies with a plain answer; this process (the server) keeps
    its memory, and the next query runs in a fresh child."""
    import resource
    import sys

    from wow_forever_coach.analysis import duckproc

    monkeypatch.setattr(duckproc, "QUERY_MEMORY", 300 << 20)
    unit = 1 if sys.platform == "darwin" else 1024
    assert call("play_sql", {"query": "SELECT COUNT(*) AS n FROM levels"})["result"].startswith("n\n")
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit
    got = call("play_sql", {"query": BOMB})
    assert "more memory than a query may use" in got["error"]
    assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit - before < 200 << 20
    again = call("play_sql", {"query": "SELECT level FROM levels ORDER BY level LIMIT 1"})
    assert again["result"].startswith("level\n") and "error" not in again
    # every function stays available: the same operators on a small value answer
    small = call("play_sql", {"query": "SELECT length(string_agg('ab', '') || 'x') AS n FROM range(10)"})
    assert small["result"] == "n\n21"


# External review of 0.7.0-rc.5: "You died {n} times." with `SELECT 3 AS n`
# was kept through the real MCP path (five deaths in the fixture), because a
# constant re-runs to the same value every time.
CONSTANTS = ["SELECT 3 AS n", "WITH c AS (SELECT 3 AS n) SELECT n FROM c",
             "SELECT COUNT(*) AS n FROM range(3)", "SELECT 3 AS n FROM meta LIMIT 1"]


@pytest.mark.parametrize("sql", CONSTANTS)
def test_a_constant_is_not_evidence(env, sql):
    deaths = "SELECT COUNT(*) AS n FROM records WHERE kind = 'death'"
    assert drive.workspace(env, CHAR).judge.first_row(deaths)["n"] == 5
    f = {"key": "deaths-count", "title": "Deaths", "claim": "You died {n} times.", "sql": sql, "expect": {"n": 3},
         "relevance": 1, "action": None}
    got = call("propose_finding", {"finding": f})
    assert not got["stored"] and "reads none of the character's tables" in got["why"]
    assert "deaths-count" not in (load_state(env, CHAR).get("findings") or {})
    # The same claim from the records, or from the named metric, stands.
    assert call("propose_finding", {"finding": {**f, "sql": deaths, "expect": {"n": 5}}})["stored"]
    mq = call("propose_finding", {"finding": {**f, "key": "deaths-metric", "sql": "", "claim": "You died {deaths} "
                                              "times.", "expect": {"deaths": 5}}, "metric_query": {"metrics": ["deaths"]}})
    assert mq["stored"], mq


def test_a_kept_constant_fades_on_the_recheck(env):
    from wow_forever_coach.analysis import verify

    w = drive.workspace(env, CHAR)
    stored = {"key": "deaths-count", "sql": "SELECT 3 AS n", "sql_params": None, "holds": None,
              "title_template": "Deaths", "claim_template": "You died {n} times."}
    upd, why = verify.recheck(stored, w.judge)
    assert upd is None and "no play history" in why


def test_money_in_copper_gets_a_gold_column(env):
    """2026-11-24: an analysis divided 167210 copper by 1000 and wrote
    "167.2g" for 16g 72s. Every metric counted in copper carries its gold text."""
    got = call("query_metric", {"metrics": ["quest_money_copper"], "show_sql": True})
    head, first = got["result"].split("\n")[:2]
    cols, cells = head.split("\t"), first.split("\t")
    assert cols[-1] == "quest_money_copper_gold"
    copper, text = cells[cols.index("quest_money_copper")], cells[-1]
    assert text == price_text(int(copper), "exact") and "g " in text or "s " in text
    q = call("play_sql", {"query": "SELECT money_copper FROM records WHERE money_copper > 0 LIMIT 1"})
    assert q["result"].split("\n")[0] == "money_copper\tmoney_copper_gold"
    # The SQL and the finding keep the copper; `{col:gold}` writes it as the game does.
    assert "_gold" not in got["sql"]


def test_gold_columns_shape():
    cols, rows = drive.with_gold(["day", "m", "r"], [("d1", 167210, 1.5), ("d2", None, 2)],
                                 {"m": {"unit": "copper"}, "r": {"unit": "copper/hour"}})
    assert cols == ["day", "m", "r", "m_gold", "r_gold"]
    assert rows == [("d1", 167210, 1.5, "16g 72s 10c", "0s 1c/hour"), ("d2", None, 2, None, "0s 2c/hour")]
    assert drive.with_gold(["n"], [(1,)], {"n": {"unit": "kills"}}) == (["n"], [(1,)])
    from wow_forever_coach.analysis import verify

    assert verify.fmt(167210, "gold") == "16g 72s 10c"
    assert verify.units_why({"claim": "{money_copper:gold}"}, {"money_copper": "copper"}) == ""
    assert "money" in verify.units_why({"claim": "{n:gold}"}, {"n": "seconds"})


# ---------------------------------------------------------------- one driver per run
#
# 2026-11-30, the live server: the timer's run and the owner's own assistant
# both drove one run (one drive.json per character, whoever calls), each
# going on from what the other handed in; he paid for the server's run while
# running his own to avoid that, and neither side was told.


def run_file(env) -> Path:
    return drive._run_path(env, CHAR)


def aged(env, hours: float, **over) -> dict:
    """The run on file as if its driver's last call was `hours` ago."""
    from datetime import UTC, datetime, timedelta

    then = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
    run = json.loads(run_file(env).read_text())
    if run.get("driver"):
        run["driver"]["last"] = then
    run.update(updated=then, **over)
    run_file(env).write_text(json.dumps(run))
    return run


def as_server(fn, *a):
    """One call as the server's runner makes it (auto.Runner sets the driver)."""
    mark = drive.DRIVER.set({"kind": "server", "by": "server", "via": "auto"})
    try:
        return fn(*a)
    finally:
        drive.DRIVER.reset(mark)


def hand_in_first_lane(submit, *args) -> dict:
    """Hand in the open lane, empty: the run moves to the next one."""
    lane = drive.next_step(drive._load_run(*args[:2]))["lane"]
    return submit(*args, "lane", {"lane": lane, "read": "r", "findings": []})

DRIVING = [("analysis_progress", {}), ("analysis_brief", {}), ("analysis_brief", {"restart": True}), ("analyse", {}),
           ("analysis_submit", {"pass": "lane", "answer": {"lane": "L1", "answers": []}}),
           ("propose_finding", {"finding": {"key": "k", "title": "{n}", "claim": "{n} levels.", "relevance": 1,
                                            "sql": "SELECT COUNT(*) AS n FROM levels"}})]


def test_while_the_server_runs_a_run_a_client_is_refused_and_told(env):
    with drive.serving(env, CHAR, "auto"):
        # The server's own calls go through, and open its run.
        as_server(drive.brief, env, CHAR)
        assert as_server(hand_in_first_lane, drive.submit, env, CHAR)["accepted"]
        before = run_file(env).read_bytes()
        assert json.loads(before)["driver"]["kind"] == "server"
        for name, args in DRIVING:
            got = call(name, args)
            assert got["refused"] == "second_driver" and not got["accepted"] and not got["stored"], (name, got)
            # Who runs it, since when, where it is, and what to do.
            assert got["why"].startswith(f"The server is running {CHAR}'s analysis itself (its automatic refresh, "
                                         "started 20"), got["why"]
            assert "UTC, now at its lanes, 1 of " in got["why"] and "this call was refused and changed nothing" in got["why"]
            assert "wait for the server's (a few minutes), then read play_analysis" in got["why"]
            assert got["driver"]["by"] == "server" and got["next"]["pass"] == "wait"
        # A question of the player's own still gets its answer; it isn't the run's query.
        assert call("play_sql", {"query": "SELECT COUNT(*) AS n FROM levels"})["result"].startswith("n\n")
        call("kb_lookup", {"ids": ["quest:0"]})
        assert run_file(env).read_bytes() == before  # nothing a client did reached the run
        assert drive.holder(env, CHAR)["at"].startswith("its lanes, 1 of ")
    # The server's run over: the same call is the client's again.
    assert drive.holder(env, CHAR) is None
    assert call("analysis_progress", {})["run"]["pass"] == "lanes"


def test_the_servers_run_waits_for_a_client_that_called_within_the_hour(env):
    assert call("analysis_brief", {})["next"]["pass"] == "lane"
    h = drive.holder(env, CHAR)
    assert (h["by"], h["at"]) == ("client", "lane 1 of 10")
    with pytest.raises(drive.SecondDriver) as e, drive.serving(env, CHAR):
        raise AssertionError("the server's run started beside the client's")
    assert str(e.value).startswith(f"your assistant is running {CHAR}'s analysis (at lane 1 of 10, last call 20")
    assert str(e.value).endswith("the server's own run waits until 60 min after its last call")
    # The lane's queries are calls of the run too: 59 minutes of them keep it held.
    aged(env, 59 / 60)
    assert drive.holder(env, CHAR)["by"] == "client"
    # An hour without a call: abandoned, and the server's run may start.
    aged(env, 1.1)
    assert drive.holder(env, CHAR) is None
    with drive.serving(env, CHAR, "page"):
        assert drive.holder(env, CHAR) == {**drive.holder(env, CHAR), "by": "server", "via": "page",
                                            "at": "its start"}
    # A question asked two days later doesn't bring the abandoned run back to life.
    call("play_sql", {"query": "SELECT COUNT(*) AS n FROM levels"})
    assert drive.holder(env, CHAR) is None


def test_an_abandoned_run_is_resumed_in_words_never_as_if_fresh(env):
    call("analysis_brief", {})
    assert hand_in_first_lane(lambda e, c, *a: call("analysis_submit", {"pass": a[0], "answer": a[1]}), env,
                              CHAR)["accepted"]
    fresh = call("analysis_progress", {})
    assert "resumes" not in fresh and fresh["run"]["driver"]["kind"] == "client"
    # It sat for two days (the 28 Nov run did), then someone says "continue".
    old = aged(env, 49, id="then")
    p = call("analysis_progress", {})
    lanes = len(old["lanes"])
    assert p["resumes"].startswith("This run was opened on 20") and " by an assistant, last call 20" in p["resumes"]
    assert (f"Going on resumes it: it keeps the 1 of {lanes} lanes handed in and its 0 verified findings, judged "
            "on the data of then. analysis_brief(restart=true) starts a new run instead.") in p["resumes"]
    assert json.loads(run_file(env).read_text())["id"] == "then"  # reading where it stands resumed nothing
    b = call("analysis_brief", {})
    (r,) = b["run"]["resumed"]
    assert b["run"]["id"] == "then" and (r["by"], r["from"]) == ("client", "client") and r["idle_s"] >= 49 * 3600
    assert r["kept"] == {"lanes": lanes, "lanes_done": 1, "findings": 0}
    assert "resumes" not in call("analysis_progress", {})  # going on now is its driver continuing
    # The server taking over a run its player left: the same words, the same record.
    aged(env, 3)
    with drive.serving(env, CHAR):
        assert " by an assistant" in as_server(drive.progress, env, CHAR)["resumes"]
        got = as_server(drive.brief, env, CHAR)["run"]["resumed"]
        assert [(x["by"], x["from"]) for x in got] == [("client", "client"), ("server", "client")]
    # A run from before drivers were recorded (no `driver`): said so.
    run = aged(env, 49)
    run_file(env).write_text(json.dumps({k: v for k, v in run.items() if k != "driver"}))
    assert " by a driver that isn't on record, last call 20" in call("analysis_progress", {})["resumes"]


def test_a_run_that_sat_with_nothing_handed_in_gives_way_to_a_new_one(env):
    call("analysis_brief", {})
    aged(env, 49, id="then", started="2026-11-28T10:00:00+00:00")
    p = call("analysis_progress", {})
    assert p["resumes"] == ("This run was opened on 2026-11-28 10:00 UTC by an assistant, last call "
                            f"{p['resumes'].split('last call ')[1][:20]}, and nothing was handed in: analysis_brief "
                            "opens a new run in its place.")
    b = call("analysis_brief", {})
    assert b["run"]["id"] != "then" and b["run"]["started"] != "2026-11-28T10:00:00+00:00" and "resumed" not in b["run"]


def test_a_run_file_with_the_dead_fields_loads_and_goes_on_without_them(env):
    """A run stored before analyst PR 3 still has `touched` and `columns`
    (and a run of before the lanes `ask_next`, `picks`, `coverage_done`):
    it loads, goes on where it was, and its next save drops them."""
    run_id = call("analysis_brief", {})["run"]["id"]
    old = json.loads(run_file(env).read_text())
    old.update(touched=["levels"], columns=["levels.level"], ask_next=[], picks=[], coverage_done=False)
    run_file(env).write_text(json.dumps(old))
    assert call("play_sql", {"query": "SELECT 1 AS n"})["result"]
    now = json.loads(run_file(env).read_text())
    assert now["id"] == run_id and now["queries"] == 1 and not set(drive.DEAD) & set(now)
    assert call("analysis_progress", {})["run"]["id"] == run_id


def test_a_lane_scope_is_one_call_s_and_never_another_conversation_s():
    """`lane` on a call makes it that lane's for the call only; inside a
    lane already (a conversation of the server's runner) another lane's
    name is refused and its own is the same lane."""
    with drive.lane_scope("gold"):
        assert drive.LANE.get() == "gold"
    assert drive.LANE.get() is None
    with drive.lane_scope(None):
        assert drive.LANE.get() is None
    token = drive.LANE.set("gear")
    try:
        with drive.lane_scope("gear"):
            assert drive.LANE.get() == "gear"
        with pytest.raises(drive.LaneRefused, match="lane gear's, not lane gold's"), drive.lane_scope("gold"):
            pass
        assert drive.LANE.get() == "gear"
    finally:
        drive.LANE.reset(token)
