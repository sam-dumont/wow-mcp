"""A run's own lines (`analysis_run`, `analysis_workspace`;
docs/mcp.md, "What the logs show"): opened, each verdict of the judge with its
key and, for a refusal, the message the model got, a pass handed in; the
findings counters on /healthz. A finding's sentences are the player's data:
never in the log."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from wow_forever_coach.analysis import drive, prep
from wow_forever_coach.mcp import tools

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


def call(name, args):
    return tools.call(tools.Ctx(store=FakeStore(), default_char=CHAR), name, {"char": CHAR, **args})


def lines(err: str) -> list[dict]:
    return [json.loads(x) for x in err.splitlines() if x.startswith('{"ts"')]


def test_a_run_says_what_it_does_and_never_a_findings_words(env, capsys):
    before = drive.health()
    first = call("analysis_brief", {})["next"]["lane"]
    sql = "SELECT COUNT(*) AS n FROM levels"
    n = drive.workspace(env, CHAR).judge.first_row(sql)["n"]
    good = {"key": "levels-count", "title": "Marmalade otters: {n}", "claim": "The marmalade otters counted {n}.",
            "sql": sql, "expect": {"n": n}, "relevance": 1}
    assert call("propose_finding", {"finding": good})["stored"]
    bad = call("propose_finding", {"finding": {**good, "key": "levels-wrong", "expect": {"n": n + 5}}})
    assert not bad["stored"]
    assert not call("analysis_submit", {"pass": "survey", "answer": {"questions": ["Only one?"]}})["accepted"]
    assert call("analysis_submit", {"pass": "lane", "answer": {"lane": first, "read": "r",
                                                               "findings": ["levels-count"]}})["accepted"]
    err = capsys.readouterr().err
    assert "marmalade" not in err.lower()
    got = lines(err)
    ws = [x for x in got if x["event"] == "analysis_workspace"]
    assert ws[0]["what"] == "opened" and ws[0]["tables"] > 0 and isinstance(ws[0]["seconds"], float)
    run = [x for x in got if x["event"] == "analysis_run"]
    assert [x["what"] for x in run] == ["run opened", "lanes computed", "lane opened", "finding accepted",
                                        "finding refused", "pass handed in", "pass handed in", "lane opened"]
    assert all(x["char"] == CHAR for x in run)  # run ids are to the second: the character tells two apart
    opened, computed, lane1, ok, no, handed, lane_in, lane2 = run
    assert opened["pass"] == "lanes" and opened["by"] == "client" and opened["run"] == ok["run"] == no["run"]
    assert computed["lanes"] == 10 and "failed" not in computed and lane1["lane"] == first and lane1["facts"] > 0
    assert ok["lane"] == first and lane_in["lane"] == first and lane_in["accepted"] is True
    assert lane2["lanes_left"] == 9 and lane2["lane"] != first
    assert ok["key"] == "levels-count" and ok["claim_chars"] == len(good["claim"]) and "message" not in ok
    assert no["key"] == "levels-wrong" and no["message"] == bad["why"][:drive.MESSAGE_CHARS]
    assert handed["pass"] == "survey" and handed["accepted"] is False and handed["now"] == "lanes"
    after = drive.health()
    assert after["analysis_findings_accepted"] == before["analysis_findings_accepted"] + 1
    assert after["analysis_findings_refused"] == before["analysis_findings_refused"] + 1


def test_run_opened_names_the_mcp_caller_of_its_calls(env, capsys, monkeypatch):
    """A run's mcp_call lines join to its "run opened" line by `caller`."""
    from tests.mcp import inmem
    from wow_forever_coach.mcp import server

    class Token:
        claims, client_id = {"sub": "person-alpha-7731"}, "client-one"

    monkeypatch.setattr(server, "get_access_token", lambda: Token())
    r = inmem.call(tools.Ctx(store=FakeStore(), default_char=CHAR), "analysis_brief", {"char": CHAR})
    assert not r.is_error
    cap = capsys.readouterr()
    [call_line] = [x for x in lines(cap.out) if x["event"] == "mcp_call"]
    [opened] = [x for x in lines(cap.err) if x.get("what") == "run opened"]
    assert opened["caller"] == call_line["caller"] != server.CALLER_LOCAL
    assert "person-alpha" not in cap.out + cap.err
