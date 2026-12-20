"""tools/answer_review: the kit's parts that need no model (docs/development.md, "The answer review"). One stack on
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
    r = _kit("demo_exam.py", "run", str(inside), "--only", "Sleetpin")
    assert r.returncode != 0 and "inside the repo" in r.stderr
    r = _kit("local.py", "snapshot", "--snap", str(inside))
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
        # Every call runs without --alt (the 6 Dec rerun skipped q11-q13's): an alt is described, and parses.
        for c in q["calls"]:
            assert exam.fill(c.get("args") or {}, {"char": "A", "alt": None}) is not None, (q["id"], c)
            if "alt" in (c.get("args") or {}):
                from wowstats import alt as A

                A.parse(c["args"]["alt"])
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


def test_the_demo_validation_fits_the_roster_and_calls_what_the_server_serves():
    # demo_exam.yaml: one entry per roster character (tools/fixtures/roster.py), its level, class and spec; every
    # call a served tool with arguments its input schema takes once the runner adds `char`. No stack: the
    # registry is what the server serves.
    import demo_exam

    from wowstats.mcp import server

    sys.path.insert(0, str(ROOT / "tools" / "fixtures"))
    import roster

    data = demo_exam.load()
    want = {c.name: (c.level, c.cls, c.spec, c.faction, c.race) for c in roster.CHARACTERS}
    got = {c["name"]: (c["level"], c["class"], c["spec"], c["faction"], c["race"]) for c in data["characters"]}
    assert got == want
    schemas = {}
    for t in server.listing()[0]:
        d = t.model_dump(mode="json", by_alias=True, exclude_none=True)
        schemas[d["name"]] = set((d.get("parameters") or {}).get("properties", {}))
    ids = [q["id"] for _c, q in demo_exam.questions(data)]
    assert len(ids) == len(set(ids))
    for c, q in demo_exam.questions(data):
        assert q["id"].startswith(c["short"].lower() + ".") and q["q"] and q["expect"] and q["calls"], q["id"]
        assert q["topic"] != "raid" or c["level"] == 60, q["id"]
        for step in q["calls"]:
            assert step["tool"] in schemas, (q["id"], step["tool"])
            assert set(step["args"]) <= schemas[step["tool"]], (q["id"], step["tool"], step["args"])
            assert ("char" in step["args"]) == ("char" in schemas[step["tool"]]), (q["id"], step["tool"])


def test_the_demo_sheet_puts_both_sides_together_and_the_score_sums_the_grades(tmp_path):
    import demo_exam

    data = demo_exam.load()
    c = data["characters"][0]
    q = c["questions"][0]
    stack = tmp_path / "stack"
    for d in ("transcripts", "results"):
        (stack / d).mkdir(parents=True)
    (stack / "stack.json").write_text(json.dumps({"now": data["clock"]}))
    call.log(stack, "a", {"kind": "question", "qid": q["id"], "text": q["q"]})
    call.log(stack, "a", {"kind": "call", "tool": "next_step", "args": {"char": c["name"]}, "is_error": False,
                          **call.kept(stack, '{"step": 1}')})
    call.log(stack, "a", {"kind": "answer", "qid": q["id"], "text": "With the tools: go to the Barrens."})
    (tmp_path / "nomcp" / c["short"]).mkdir(parents=True)
    (tmp_path / "nomcp" / c["short"] / f"{q['id']}.md").write_text("From the events: stay in Durotar.")
    demo_exam.sheet(tmp_path, data)
    text = (tmp_path / "sheets" / f"{c['short']}.md").read_text()
    part = text.split(f"## {q['id']} ", 1)[1].split("\n## ", 1)[0]
    assert "go to the Barrens" in part and "stay in Durotar" in part and "| next_step |" in part
    gp = tmp_path / "grades" / f"{c['short']}.json"
    grades = json.loads(gp.read_text())
    assert set(grades) == {x["id"] for x in c["questions"]}
    grades[q["id"]]["mcp"] = dict.fromkeys(demo_exam.POINTS, 2)
    grades[q["id"]]["nomcp"] = dict.fromkeys(demo_exam.POINTS, 1)
    grades[q["id"]]["better"] = "mcp"
    gp.write_text(json.dumps(grades))
    demo_exam.sheet(tmp_path, data)  # never overwrites a grader's file
    row = demo_exam.score(tmp_path, data)[c["short"]]
    assert (row["mcp"], row["nomcp"], row["of"], row["better"]) == (10, 5, 10, {"mcp": 1})
    assert len(row["ungraded"]) == len(c["questions"]) - 1
    grades[q["id"]]["mcp"]["S"] = 3
    gp.write_text(json.dumps(grades))
    with pytest.raises(SystemExit, match="0, 1 or 2"):
        demo_exam.score(tmp_path, data)


def test_a_kept_stack_still_gets_its_run_record(tmp_path, monkeypatch):
    """#670: `run --keep` leaves the stack up and still writes run.json, with the stack's peak so far (stack.py's
    peak.json)."""
    import demo_exam

    data = demo_exam.load()
    c = data["characters"][0]
    out = tmp_path / "out"
    (out / "stack" / "transcripts").mkdir(parents=True)
    (out / "roster.ndjson").write_text("")

    class Up:  # the stack, still running
        def wait(self, timeout=None):
            raise AssertionError("a kept stack is never stopped")

    def start(stack, _a):
        (stack / "stack.json").write_text(json.dumps({"now": data["clock"]}))
        (stack / "peak.json").write_text(json.dumps({"peak_rss_mb": 1234}))
        return Up()

    async def ask(*_a, **_k):
        return None

    monkeypatch.setattr(demo_exam.exam, "start", start)
    monkeypatch.setattr(demo_exam.exam, "ask", ask)
    assert demo_exam.main(["run", str(out), "--only", c["short"], "--keep"]) == 0
    run = json.loads((out / "run.json").read_text())
    assert run["stack_peak_rss_mb"] == 1234 and run["stack_kept"] is True and run["questions"] == len(c["questions"])
    assert not (out / "stack" / "stop").exists()
