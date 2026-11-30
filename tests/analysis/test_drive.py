"""The analysis tools over MCP: the prompt as a tool, the brief, the judge."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from wowstats.analysis import drive, load_state, prep
from wowstats.mcp import prompts, tools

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


def test_the_tools_drive_a_run(env):
    a = call("analyse", {"goals": "Gear for dungeons."})
    assert "analysis_brief" in a["instructions"] and "Gear for dungeons." in a["instructions"]
    b = call("analysis_brief", {"goals": "Gear for dungeons."})
    assert b["goals"] == "Gear for dungeons." and b["next"]["pass"] == "survey"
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
    assert pr["kb_calls"] == 1 and "levels" not in pr["untouched"] and pr["untouched"]
    # A run's tools name the character every time: no silent default.
    with pytest.raises(tools.ToolError, match="char is required"):
        call("play_sql", {"query": "SELECT 1"}, char=None)
    few = call("analysis_submit", {"pass": "survey", "answer": {"questions": ["Only one?"]}})
    assert not few["accepted"] and "at least" in few["why"]
    # The kept analysis is the character's own.
    assert {f["key"] for f in call("play_analysis", {})["findings"]} == {"levels-count", "levels-wrong"}
    assert {f["key"] for f in call("whats_new", {})["new"]} == {"levels-count", "levels-wrong"}


def test_query_metric_counts_like_play_sql(env):
    """External review of 0.7.0-rc.5: a table read only through query_metric
    stayed "untouched" and the call counted as no query at all."""
    call("analysis_brief", {})
    before = call("analysis_progress", {})["run"]
    assert "records" in before["untouched"] and before["queries"] == 0
    got = call("query_metric", {"metrics": ["deaths"]})
    assert got["rows"] == 1
    after = call("analysis_progress", {})["run"]
    assert after["queries"] == 1 and "records" not in after["untouched"]
    # The view's own columns land on the prep table under it.
    assert any(c.startswith("records.") for c in drive.current(env, CHAR)["columns"])
    assert all(not c.startswith("sem_") for c in drive.current(env, CHAR)["columns"])
    # A refused one counts as a query, like play_sql's, and touches nothing.
    with pytest.raises(tools.ToolError, match="no_such_metric"):  # an error the client sees as one (isError)
        call("query_metric", {"metrics": ["no_such_metric"]})
    assert call("analysis_progress", {})["run"]["queries"] == 2


def test_the_prompt_and_the_ask_links_carry_no_data():
    text = prompts.analyse_text(CHAR, "")
    assert CHAR in text and "analysis_progress" in text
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

    from wowstats.analysis import duckproc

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
    from wowstats.analysis import verify

    w = drive.workspace(env, CHAR)
    stored = {"key": "deaths-count", "sql": "SELECT 3 AS n", "sql_params": None, "holds": None,
              "title_template": "Deaths", "claim_template": "You died {n} times."}
    upd, why = verify.recheck(stored, w.judge)
    assert upd is None and "no play history" in why


def test_money_in_copper_gets_a_gold_column(env):
    """2026-11-24: an analysis divided 167210 copper by 1000 and wrote
    "167.2g" for 16g 72s. Every metric counted in copper carries its gold text."""
    got = call("query_metric", {"metrics": ["quest_money_copper"]})
    head, first = got["result"].split("\n")[:2]
    cols, cells = head.split("\t"), first.split("\t")
    assert cols[-1] == "quest_money_copper_gold"
    copper, text = cells[cols.index("quest_money_copper")], cells[-1]
    assert text == tools.gold(int(copper)) and "g " in text or "s " in text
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
    from wowstats.analysis import verify

    assert verify.fmt(167210, "gold") == "16g 72s 10c"
    assert verify.units_why({"claim": "{money_copper:gold}"}, {"money_copper": "copper"}) == ""
    assert "money" in verify.units_why({"claim": "{n:gold}"}, {"n": "seconds"})
