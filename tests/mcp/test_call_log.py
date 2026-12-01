"""The MCP call log (docs/self-host/monitoring.md, "What the logs show"):
one `mcp_call` line per tool call with its time, result and size, and the
counters on /healthz. Never an argument's value or the answer."""

from __future__ import annotations

import json

import pytest

from tests.mcp import fakes, inmem
from wowstats.mcp import server, tools
from wowstats.mcp.store import Store

SECRET = "ghp_" + "Zq9" * 12  # a token-shaped argument


@pytest.fixture(scope="module")
def stores():
    s = fakes.FakeStores()
    yield s
    s.close()


@pytest.fixture
def ctx(stores):
    return tools.Ctx(store=Store(vl_url=stores.url))


def calls(out: str) -> list[dict]:
    return [d for d in (json.loads(x) for x in out.splitlines() if x.startswith("{")) if d["event"] == "mcp_call"]


def test_a_call_logs_one_line_with_time_and_size_and_no_argument(ctx, capsys):
    before = server.health()["mcp_calls"].get("levels", {}).get("ok", 0)
    r = inmem.call(ctx, "levels", {"char": SECRET})
    assert not r.is_error and SECRET in r.content[0].text  # the answer has it, the log doesn't
    out = capsys.readouterr()
    [line] = calls(out.out)
    assert line["level"] == "info" and line["tool"] == "levels" and line["result"] == "ok"
    assert isinstance(line["seconds"], float) and line["bytes"] == len(r.content[0].text.encode())
    assert set(line) == {"ts", "level", "event", "msg", "tool", "result", "seconds", "bytes"}
    assert SECRET not in out.out + out.err
    h = server.health()
    assert h["mcp_calls"]["levels"]["ok"] == before + 1
    sec = h["mcp_call_seconds"]["levels"]
    assert list(sec["le"])[-2:] == ["60.0", "+Inf"] and sec["le"]["+Inf"] == sec["count"] >= 1


def test_a_tool_error_logs_its_class_and_message(ctx, capsys):
    before = server.health()["mcp_calls"].get("play_sql", {}).get("tool_error", 0)
    r = inmem.call(ctx, "play_sql", {"query": f"select '{SECRET}'"})
    assert r.is_error and "char is required" in r.content[0].text
    out = capsys.readouterr()
    [line] = calls(out.out)
    assert line["result"] == "tool_error" and line["error"] == "ToolError" and line["level"] == "info"
    assert line["message"] == r.content[0].text[:server.MESSAGE_CHARS]
    assert SECRET not in out.out + out.err  # nor the query's text
    assert server.health()["mcp_calls"]["play_sql"]["tool_error"] == before + 1


def test_a_crash_still_logs_an_error_line(ctx, capsys, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError(f"broke on {SECRET}")

    monkeypatch.setattr(tools, "call", boom)
    r = inmem.call(ctx, "kb_search", {"query": SECRET})
    assert r.is_error and "failed inside the server" in r.content[0].text
    [line] = calls(capsys.readouterr().out)
    assert line["level"] == "error" and line["result"] == "error" and line["tool"] == "kb_search"
    assert line["error"] == "RuntimeError" and line["message"] == r.content[0].text
    assert SECRET not in json.dumps(line)  # the exception's own words stay in the traceback
