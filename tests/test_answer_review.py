"""tools/answer_review: the kit's parts that need no model (docs/evaluation.md, "The answer review"). One stack on
the demo for the whole file: the bridge lists the tools and calls a read-only one, and the number check passes an
answer built from that call and flags one with an invented number. The stack and the report refuse an output
folder inside the repo, before they build anything."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "tools" / "answer_review"
if str(KIT) not in sys.path:
    sys.path.insert(0, str(KIT))

import call  # noqa: E402
import numcheck  # noqa: E402

from tests import degraded as D  # noqa: E402


def _kit(script: str, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(KIT / script), *args], capture_output=True, text=True,
                          timeout=timeout, cwd=ROOT)


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    run = tmp_path_factory.mktemp("answer-review") / "full"
    proc = subprocess.Popen([sys.executable, str(KIT / "stack.py"), str(run)], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        # stack.json is written once its server and MCP answer (stack.py; the
        # page's set builds behind, and these tests read the MCP only). A
        # stack that died fails here at once; a hung one at the suite's
        # --timeout 300 (.github/workflows/ci.yml), which counts this setup.
        while not (run / "stack.json").exists():
            if proc.poll() is not None:
                pytest.fail(f"the stack exited: {proc.stderr.read()[-2000:]}")
            time.sleep(0.2)
        info = json.loads((run / "stack.json").read_text())
        # Loopback only, throwaway state in the run folder.
        assert info["mcp"].startswith("http://127.0.0.1:") and info["api"].startswith("http://127.0.0.1:")
        assert info["char"] == D.CHAR
        yield run
    finally:
        (run / "stop").touch()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _call(*args: str) -> int:
    return asyncio.run(call.main([*args]))


def test_the_bridge_lists_the_tools_and_logs_a_call_the_number_check_traces(stack, capsys):
    assert _call(str(stack), "t", "catalogue") == 0
    cat = (stack / "catalogue.md").read_text()
    assert "## Instructions" in cat and "### character_summary" in cat and "### plan_session" in cat
    # The call below is to a tool that writes nothing.
    status = cat.split("### data_status", 1)[1].split("\n### ", 1)[0]
    assert '"readOnlyHint": true' in status, status[-600:]
    assert '"inputSchema"' in status

    assert _call(str(stack), "t", "note", "question", "q1", "How far am I?") == 0
    capsys.readouterr()
    assert _call(str(stack), "t", "call", "data_status", "{}") == 0
    out = capsys.readouterr().out
    assert out.strip() and not out.startswith("ERROR"), out[:500]
    line = json.loads((stack / "transcripts" / "t.jsonl").read_text().splitlines()[-1])
    assert line["kind"] == "call" and line["tool"] == "data_status" and not line["is_error"]
    result = (stack / "results" / f"{line['sha256'][:16]}.json").read_text()
    big = next(n for n in numcheck.write.numbers(result) if re.fullmatch(r"\d{3,}", n))

    def check(text: str) -> dict:
        ans = stack / "answer.md"
        ans.write_text(text)
        assert _call(str(stack), "t", "note", "answer", "q1", f"@{ans}") == 0
        numcheck.main([str(stack), "t", "q1", str(ans)])
        return json.loads(capsys.readouterr().out)

    clean = check(f"The data status says {big}.")
    assert clean["numbers"] == 1 and clean["untraced"] == [], clean
    made_up = check(f"The data status says {big}, and you make 987654 an hour.")
    assert [u["n"] for u in made_up["untraced"]] == ["987654"], made_up


def test_the_kit_refuses_an_output_folder_inside_the_repo(tmp_path):
    inside = ROOT / ".cache" / "answer-review-test-out"
    r = _kit("stack.py", str(inside))
    assert r.returncode != 0 and "inside the repo" in r.stderr
    assert not inside.exists()
    (tmp_path / "meta.json").write_text("{}")
    r = _kit("report.py", str(inside), str(tmp_path / "meta.json"))
    assert r.returncode != 0 and "inside the repo" in r.stderr
    r = _kit("exam.py", "run", str(inside), "--events", "x.ndjson", "--char", "x")
    assert r.returncode != 0 and "inside the repo" in r.stderr
    assert not inside.exists()


def test_the_coaching_exam_calls_only_tools_the_server_serves(stack):
    # coach_exam.yaml replays the 6 Dec client's calls: a renamed tool would turn a question's calls into errors
    # the grader reads as the server's answer.
    import exam

    assert _call(str(stack), "t", "catalogue") == 0
    served = set(re.findall(r"^### (\w+)$", (stack / "catalogue.md").read_text(), re.M))
    data = exam.load()
    assert len(data["questions"]) == 13 and set(data["rubric"]["points"]) == set(exam.POINTS)
    for q in data["questions"]:
        assert set(q["then_6dec"]) == set(exam.POINTS) and q["q"] and q["calls"], q["id"]
        assert {c["tool"] for c in q["calls"]} <= served, (q["id"], {c["tool"] for c in q["calls"]} - served)
    assert exam.fill({"char": "{alt}"}, {"char": "A", "alt": None}) is None
    assert exam.fill({"q": ["{char}"]}, {"char": "A", "alt": None}) == {"q": ["A"]}


def test_every_question_names_a_scenario_the_stack_can_build():
    qs = yaml.safe_load((KIT / "questions.yaml").read_text())
    ids = {q["id"] for q in qs}
    assert len(ids) == len(qs)
    for q in qs:
        assert q["scenario"] in D.SCENARIOS or q["scenario"] == "required-only", q["id"]
        assert q.get("of", q["id"]) in ids and q["q"] and q["must"] and q["wrong_if"]


# What only an optional addon sends (tests/degraded.py's required-only drops it): its own feeds, and the rows other
# addons write into shared feeds. The gear sheet is Polestar's too (its professions, a required addon's): it stays,
# without Syndicator's items.
OPTIONAL_FEEDS = ("wow-bags", "wow-prices", "wow-quests", "wow-foreverdb", "wow-altoholic", "wow-fight")
OPTIONAL_ROWS = (("wow-character", "altoholic"), ("wow-talents", "wowsims"), ("wow-player", "foreverdb-helper"))


def test_a_required_only_stack_serves_no_optional_feed():
    import stack

    if "required-only" not in D.SCENARIOS:
        # The kit keeps no scenario of its own: until the harness defines it, the stack refuses it and says why.
        with pytest.raises(SystemExit, match="no Polestar-and-Recorder-only scenario yet"):
            stack.scenario_rows("required-only")
        return
    rows = stack.scenario_rows("required-only")
    assert rows == D.rows_for("required-only")
    assert not [r for r in rows if r["feed"] in OPTIONAL_FEEDS]
    assert not [r for r in rows if (r["feed"], r.get("source")) in OPTIONAL_ROWS]
    gear = [r for r in rows if r["feed"] == "wow-gear"]
    assert gear and not [r for r in gear if r.get("items") or r.get("item_level") or r.get("bags")]
    setup = [json.loads(r["addons"]) for r in rows if r["feed"] == "wow-setup"]
    assert setup and all(set(a) <= {"polestar", "recorder"} for a in setup), setup[:1]


# Owner, 2026-11-29: "it's the agent that needs to send requests not a static file". The kit runs with the network
# off: its only clients are the MCP bridge (fastmcp) and the page captures (Playwright), both to the stack on
# 127.0.0.1.
NETWORK = {"urllib", "http", "requests", "httpx", "socket", "aiohttp", "urllib3", "websocket", "websockets",
           "ftplib", "smtplib", "telnetlib", "ssl", "pycurl"}


def test_no_module_of_the_kit_imports_a_network_client():
    import ast

    found = []
    for f in sorted(KIT.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            found += [(f.name, n) for n in names if n.split(".")[0] in NETWORK]
    assert not found, found


def test_quotes_read_the_verifiers_file_and_an_unchecked_quote_is_never_found(tmp_path):
    import quotes

    run = tmp_path / "run"
    (run / "results").mkdir(parents=True)
    (run / "results" / "r1.json").write_text('{"level": 22, "zone": "Darkshore"}')
    judge = tmp_path / "a1.json"
    claims = [
        {"n": 1, "verdict": "supported", "url": "results/r1.json", "quote": '"zone": "Darkshore"'},
        {"n": 2, "verdict": "supported", "url": "https://example.org/a", "quote": "Rested XP  doubles"},
        {"n": 3, "verdict": "contradicted", "url": "https://example.org/b", "quote": "not there"},
        {"n": 4, "verdict": "supported", "url": "https://example.org/c", "quote": "nobody opened it"},
        {"n": 5, "verdict": "could_not_verify"},
        {"n": 6, "verdict": "supported", "url": "results/gone.json", "quote": "x"},
    ]
    judge.write_text(json.dumps({"qid": "a1", "claims": claims}))
    verified = tmp_path / "verified.json"
    verified.write_text(json.dumps([
        {"url": "https://example.org/a", "quote": "rested xp doubles", "found": True, "checked_at": "2026-11-29T10:00:00Z"},
        {"url": "https://example.org/b", "quote": "not there", "found": False, "checked_at": "2026-11-29T10:01:00Z"}]))
    r = _kit("quotes.py", str(run), str(verified), str(judge))
    assert r.returncode == 0, r.stderr
    got = {q["n"]: (q["recheck"], q.get("final")) for q in json.loads(r.stdout)}
    assert got == {1: ("quote found", "supported"), 2: ("quote found", "supported"),
                   3: ("quote not found", "could_not_verify"), 4: ("not checked", "could_not_verify"),
                   5: ("n/a", None), 6: ("file missing", "could_not_verify")}
    # No verifier file at all: every web quote is not checked.
    none = {q["n"]: q["recheck"] for q in json.loads(_kit("quotes.py", str(run), str(tmp_path / "absent.json"),
                                                            str(judge)).stdout)}
    assert none[2] == none[3] == none[4] == "not checked" and none[1] == "quote found"
    assert quotes.verified(None) == {}
