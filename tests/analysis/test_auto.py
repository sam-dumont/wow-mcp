"""The server's own analysis (wow_forever_coach.mcp.auto): the server plays the
MCP client through a provider adapter, on a fake client for each provider,
no network. One scripted model drives a whole run through either adapter;
the findings it leaves are the same. The per-character played-time timer, the
money and token caps, tenant isolation, "not configured" and a model
without tool calling. The timer is the one way in (the page's own button
went on 30 Nov 2026): `dashboard_refresh` hands the analysis to the
caller's own model and never reaches a provider."""

from __future__ import annotations

import gzip
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tests.analysis.test_analysis import FINDINGS, SYNTH
from wow_forever_coach.analysis import drive, lanes, prep, providers, runner, served, statefiles
from wow_forever_coach.analysis.statefiles import load_state
from wow_forever_coach.mcp import auto, tools

DATA = Path(__file__).resolve().parent.parent / "data" / "analysis-events.jsonl.gz"
CHAR = "Testpriest-Fixture"
H = 3600.0
USAGE = {"input": 2000, "output": 300, "cache_read": 8000, "cache_write": 500}


class FakeStore:
    vl_url, vl_archive_url, logs_filter, hot_days, stream = "http://unused", "", "feed:wow-*", 89, "feed:wow-*"

    def __init__(self, account_id: str = "0"):
        self.account_id = account_id


@pytest.fixture(scope="module")
def rows():
    with gzip.open(DATA) as f:
        return [json.loads(x) for x in f]


@pytest.fixture()
def lab(rows, tmp_path, monkeypatch):
    """prep reads the fixture's events whatever the store, and notes which
    store and character it was asked for (tenant isolation)."""
    asked: list[tuple[str, str]] = []

    def query(store, stream, char):
        asked.append((getattr(store, "account_id", "?"), char))
        return [dict(r) for r in rows]

    monkeypatch.setattr(prep, "query", query)
    monkeypatch.setattr(runner, "other_players", lambda store, stream, char: set())
    monkeypatch.setattr(auto, "sdk_installed", lambda module: True)
    monkeypatch.setattr(auto, "RUN_GUESS_USD", {"claude-opus-5-5": 0.5})
    drive._WS.clear()
    key = tmp_path / "key"
    key.write_text("not-a-real-key\n")
    return SimpleLab(tmp_path, str(key), asked)


class SimpleLab:
    def __init__(self, root: Path, key: str, asked: list):
        self.root, self.key, self.asked = root, key, asked

    @staticmethod
    def acct(who: str) -> str:
        return str(100 + ord(who))  # VictoriaLogs tenants are numbers

    def env(self, who: str = "a", **extra) -> dict:
        return {"ANALYSIS_STATE_DIR": str(self.root / who), "WOW_STATE_DIR": str(self.root),
                "KB_GAME_TABLES": "off", "VL_URL": "http://unused", "VL_ACCOUNT_ID": self.acct(who),
                "ANALYSIS_API_KEY_FILE": self.key, "ANALYSIS_MONTHLY_BUDGET": "50",
                # The test endpoints are fakes: no cap needed (an unpriced endpoint must say so, Config.why_off).
                "ANALYSIS_MONTHLY_TOKENS": "unlimited", **extra}

    def ctx(self, env: dict) -> tools.Ctx:
        return tools.Ctx(store=FakeStore(env["VL_ACCOUNT_ID"]), default_char=CHAR, env=env)


# ---------------------------------------------------------------- the scripted model

# The lane whose conversation proposes the test's findings (test_analysis.FINDINGS).
FIND_LANE = "sessions"
LANE_RE = re.compile(r"one lane of the run: (\w+) \(")
CHAR_RE = re.compile(r'"char": "([^"]+)"')


def lane_brain(lane: str, char_arg: str = CHAR, findings=None):
    """One lane's conversation as a model drives it: a query, the findings
    when it is FIND_LANE (or `findings`), the hand-in."""
    found = FINDINGS if (findings is None and lane == FIND_LANE) else (findings or [])
    yield "play_sql", {"char": char_arg, "query": "SELECT COUNT(*) AS n FROM levels"}
    for f in found:
        yield "propose_finding", {"char": char_arg, "finding": f}
    yield "analysis_submit", {"char": char_arg, "pass": "lane",
                              "answer": {"lane": lane, "read": "r", "findings": [f["key"] for f in found]}}


def synth_brain(char_arg: str = CHAR):
    yield "analysis_submit", {"char": char_arg, "pass": "synthesis", "answer": SYNTH}


def brain(char_arg: str = CHAR):
    """A whole run as the player's own client drives it, in one conversation
    (test_analysis.walk, over tool calls): each step gets the last tool
    result, gives the next call."""
    r = yield "analysis_brief", {"char": char_arg, "section": "start"}
    first = True
    while r["next"]["pass"] == "lane":
        lane = r["next"]["lane"]
        yield "play_sql", {"char": char_arg, "query": "SELECT COUNT(*) AS n FROM levels"}
        if first:
            for f in FINDINGS:
                yield "propose_finding", {"char": char_arg, "finding": f}
        cited = [f["key"] for f in FINDINGS] if first else []
        first = False
        r = yield "analysis_submit", {"char": char_arg, "pass": "lane",
                                      "answer": {"lane": lane, "read": "r", "findings": cited}}
    assert r["next"]["pass"] == "synthesis"
    yield "analysis_submit", {"char": char_arg, "pass": "synthesis", "answer": SYNTH}


def conversation_of(first: str) -> str:
    """Which conversation a request belongs to, from its first message: the
    lane's id, or "synthesis"."""
    m = LANE_RE.search(first)
    return m.group(1) if m else "synthesis"


class Script:
    """The model behind the fakes: one generator per conversation, made by
    `lane(lane_id)` or `synthesis()` on its first request, one tool call a
    turn; a step that is a string is a turn that ends in those words. Lanes
    run in threads: the shared counts are under a lock, and each
    conversation's generator is driven by its own thread only. `usage` is
    the counts every call reports, or a function of the request."""

    def __init__(self, lane=lane_brain, synthesis=synth_brain, usage=USAGE):
        self.lane, self.synthesis, self.usage = lane, synthesis, usage
        self._lock = threading.Lock()
        self.calls = 0
        self.per: dict[str, int] = {}  # calls per conversation
        self.gens: dict[str, object] = {}
        self.seen_tools: list[str] = []
        self.order: list[str] = []  # conversations, in the order they first called

    def next(self, first: str, last_result: str | None, tools_: list[str]):
        key = conversation_of(first)
        who = CHAR_RE.search(first)
        conv = (who.group(1) if who else "", key)  # a run per character: each its own conversations
        with self._lock:
            self.calls += 1
            self.per[key] = self.per.get(key, 0) + 1
            self.seen_tools = tools_
            new = conv not in self.gens
            if new:
                self.order.append(key)
                self.gens[conv] = self.synthesis() if key == "synthesis" else self.lane(key)
            gen, n = self.gens[conv], self.calls
        try:
            if new:
                return next(gen), n
            try:
                got = json.loads(last_result) if last_result else {}
            except ValueError:
                got = {"error": last_result}  # a tool error comes back as text
            return gen.send(got), n
        except StopIteration:
            return None, n

    def usage_of(self, request) -> dict:
        return self.usage(request) if callable(self.usage) else self.usage


class FakeAnthropic:
    """client.beta.messages.stream(**kw) as a context manager whose
    get_final_message() is the next scripted turn."""

    def __init__(self, script: Script):
        self.script, self.requests = script, []
        self.beta = NS(messages=NS(stream=self.stream))

    def stream(self, **kw):
        kw = {**kw, "messages": list(kw["messages"])}
        self.requests.append(kw)
        last = kw["messages"][-1]["content"]
        result = last[0]["content"] if isinstance(last, list) else None
        step, n = self.script.next(kw["messages"][0]["content"], result, [t["name"] for t in kw["tools"]])
        u = self.script.usage_of(kw)
        usage = NS(input_tokens=u["input"], output_tokens=u["output"], cache_read_input_tokens=u["cache_read"],
                   cache_creation_input_tokens=u["cache_write"])
        if step is None or isinstance(step, str):  # a turn that ends in words
            msg = NS(content=[NS(type="thinking", thinking="...", signature="s"), NS(type="text", text=step or "Done.")],
                     stop_reason="end_turn", usage=usage, model=kw["model"])
        else:
            name, args = step
            msg = NS(content=[NS(type="thinking", thinking="...", signature="s"),
                              NS(type="tool_use", id=f"tu_{n}", name=name, input=args)],
                     stop_reason="tool_use", usage=usage, model=kw["model"])

        class Ctx:
            def __enter__(self_):
                return NS(get_final_message=lambda: msg)

            def __exit__(self_, *a):
                return False

        return Ctx()


OLLAMA = "http://ollama:11434/v1"


class FakeOpenAI:
    """client.chat.completions.create(...) (any OpenAI-compatible endpoint)
    and client.responses.create(...) (OpenAI itself) answering the next
    scripted turn. `error` is raised by either, as the SDK raises an API error."""

    def __init__(self, script: Script, refuse_tools: bool = False, error: Exception | None = None):
        self.script, self.requests, self.refuse_tools, self.error = script, [], refuse_tools, error
        self.chat = NS(completions=NS(create=self.create))
        self.responses = NS(create=self.respond)

    def respond(self, model, instructions, input, tools, **kw):
        self.requests.append({"model": model, "instructions": instructions, "input": list(input), "tools": tools,
                              **kw})
        if self.error:
            raise self.error
        last = input[-1]
        step, n = self.script.next(input[0]["content"],
                                   last["output"] if last.get("type") == "function_call_output" else None,
                                   [t["name"] for t in tools])
        u = self.script.usage_of(self.requests[-1])
        usage = NS(input_tokens=u["input"] + u["cache_read"], output_tokens=u["output"],
                   input_tokens_details=NS(cached_tokens=u["cache_read"]))
        reasoning = NS(type="reasoning", model_dump=lambda **k: {"type": "reasoning", "encrypted_content": "x"})
        if step is None or isinstance(step, str):
            out = [reasoning, NS(type="message", content=[NS(type="output_text", text=step or "Done.")],
                                 model_dump=lambda **k: {"type": "message", "role": "assistant"})]
        else:
            name, args = step
            cid = f"call_{n}"
            out = [reasoning, NS(type="function_call", call_id=cid, name=name, arguments=json.dumps(args),
                                 model_dump=lambda **k: {"type": "function_call", "call_id": cid})]
        return NS(output=out, usage=usage, model=model, incomplete_details=None)

    def create(self, model, messages, tools):
        self.requests.append({"model": model, "messages": list(messages), "tools": tools})
        if self.error:
            raise self.error
        if self.refuse_tools:
            err = Exception("registry.ollama.ai/library/tiny does not support tools")
            err.status_code = 400
            raise err
        last = messages[-1]
        step, n = self.script.next(messages[1]["content"], last["content"] if last["role"] == "tool" else None,
                                   [t["function"]["name"] for t in tools])
        u = self.script.usage_of(self.requests[-1])
        usage = NS(prompt_tokens=u["input"] + u["cache_read"], completion_tokens=u["output"],
                   prompt_tokens_details=NS(cached_tokens=u["cache_read"]))
        if step is None or isinstance(step, str):
            msg, reason = NS(content=step or "Done.", tool_calls=None, refusal=None), "stop"
        else:
            name, args = step
            tc = NS(id=f"call_{n}", type="function",
                    function=NS(name=name, arguments=json.dumps(args)))
            msg, reason = NS(content=None, tool_calls=[tc], refusal=None), "tool_calls"
        return NS(choices=[NS(message=msg, finish_reason=reason)], usage=usage, model=model)


def service(env: dict, client, played=10 * H, chars=(CHAR,)) -> auto.Service:
    """Every character has `played` seconds on its timer, whatever its last
    refresh: due by default, so run_job runs."""
    return auto.Service(env, client=client, played=lambda e, char, since, store=None: played,
                        chars=lambda e, store=None: list(chars))


def refreshed(env: dict, char: str = CHAR) -> dict | None:
    return served.last_refresh(load_state(env, char))


def forget_last_try(env: dict) -> None:
    """Takes the timer's wait after a run that stopped (RETRY_S) out of a
    test that runs again straight away."""
    (auto.person_dir(env) / auto.LAST_FILE).unlink(missing_ok=True)


def kept(env: dict) -> dict:
    s = load_state(env, CHAR)
    return {k: (f["text"], f.get("sql")) for k, f in (s.get("findings") or {}).items()}


# ---------------------------------------------------------------- one run, both adapters


def test_the_same_script_records_the_same_findings_through_both_adapters(lab):
    ea = lab.env("a")
    eo = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="some-local-model",
                 ANALYSIS_BASE_URL=OLLAMA)
    sa, so = Script(), Script()
    ant, oai = FakeAnthropic(sa), FakeOpenAI(so)
    ra = service(ea, ant).run_job(ea, lab.ctx(ea))
    drive._WS.clear()
    ro = service(eo, oai).run_job(eo, lab.ctx(eo))
    assert [r["status"] for r in ra["runs"]] == ["done"] == [r["status"] for r in ro["runs"]], (ra, ro)
    assert kept(ea) == kept(eo) and sorted(kept(ea)) == ["sessions-online", "xp-by-level"]
    run_a, run_o = load_state(ea, CHAR)["runs"][-1], load_state(eo, CHAR)["runs"][-1]
    # Shaped like a client's run, marked as the server's, naming the model.
    assert run_a["kind"] == "server" == run_o["kind"]
    assert run_a["driver"] == "anthropic:claude-opus-5-5" and run_o["driver"] == "openai:some-local-model"
    assert {k: v for k, v in run_a.items() if k not in ("at", "driver", "seconds_total", "run", "judge")} == \
        {k: v for k, v in run_o.items() if k not in ("at", "driver", "seconds_total", "run", "judge")}
    # The page and the MCP read a server run like a client's.
    assert served.answer(ea, CHAR, "full")["last_analysis"]["kind"] == "server"
    assert drive.progress(ea, CHAR)["last_analysis"]["kind"] == "server"
    # Only the analysis tools were offered, in each provider's shape.
    assert set(sa.seen_tools) == set(auto.ALLOWED) == set(so.seen_tools)
    req = ant.requests[0]
    assert req["thinking"] == {"type": "adaptive"} and req["cache_control"] == {"type": "ephemeral"}
    assert req["output_config"]["task_budget"]["type"] == "tokens" and "fallbacks" in req
    assert oai.requests[0]["messages"][0]["role"] == "system"
    # Thinking blocks go back to Anthropic unchanged; OpenAI's tool results as `tool` messages.
    assert any(getattr(b, "type", "") == "thinking" for q in ant.requests for m in q["messages"]
               if m["role"] == "assistant" for b in m["content"])
    assert any(m["role"] == "tool" for q in oai.requests for m in q["messages"])


def test_a_run_is_ten_lane_conversations_then_the_synthesis_each_counted(lab):
    """One fresh conversation per lane, all at once, then one for the
    synthesis: 10 + 1, each with its own calls and tokens, merged in the
    run's lane order."""
    e = lab.env("a")
    script = Script()
    r = service(e, FakeAnthropic(script)).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done" and r["conversations"] == 11, r
    assert len(r["lanes"]) == 10 and all(x["status"] == "done" for x in r["lanes"])
    assert sorted(script.per) == sorted([*(k for k, *_ in lanes.LANES), "synthesis"])
    per_call = sum(USAGE.values())
    for x in r["lanes"]:  # a query, the findings in FIND_LANE, the hand-in
        assert x["calls"] == script.per[x["lane"]] == (2 + len(FINDINGS) if x["lane"] == FIND_LANE else 2), x
        assert x["tokens"] == x["calls"] * per_call and x["model"] == "claude-opus-5-5"
    assert r["synthesis"]["calls"] == 1 and r["synthesis"]["tokens"] == per_call
    assert r["tokens"] == sum(x["tokens"] for x in r["lanes"]) + r["synthesis"]["tokens"]
    assert r["calls"] == script.calls == sum(script.per.values())
    run = json.loads(drive._run_path(e, CHAR).read_text())
    assert [x["lane"] for x in r["lanes"]] == [x["id"] for x in run["lanes"]]  # the run's order, not the finish
    assert r["pack"] == run["pack_hash"] == load_state(e, CHAR)["runs"][-1]["pack"]


def test_the_lanes_can_run_on_a_cheaper_model_and_the_synthesis_stays(lab):
    e = lab.env("a", ANALYSIS_LANE_MODEL="claude-haiku-5-5")
    client = FakeAnthropic(Script())
    r = service(e, client).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done", r
    models = {conversation_of(first_message(q)): q["model"] for q in client.requests}
    assert models.pop("synthesis") == "claude-opus-5-5" and set(models.values()) == {"claude-haiku-5-5"}
    assert {x["model"] for x in r["lanes"]} == {"claude-haiku-5-5"} and r["synthesis"]["model"] == "claude-opus-5-5"
    per = {x["lane"]: x for x in r["lanes"]}
    assert per["gold"]["usd"] == pytest.approx(2 * auto.anthropic_cost("claude-haiku-5-5", USAGE), abs=1e-4)
    assert r["model"] == "anthropic:claude-opus-5-5 (lanes: claude-haiku-5-5)"
    # Unset, the lanes are on the main model; the first-run guess takes the dearer of the two.
    assert auto.Config.from_env(lab.env("a")).lane_model == "claude-opus-5-5"
    assert auto.Config.from_env(e).run_guess() == auto.RUN_GUESS_USD["claude-opus-5-5"]


def test_a_run_on_facts_already_judged_calls_nothing(lab, monkeypatch):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()))
    assert s.run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    before = files(e)
    again = Script()
    s = service(e, FakeAnthropic(again))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "unchanged" and again.calls == 0 and r["calls"] == 0 and r["conversations"] == 0, r
    assert r["why"].startswith("the facts and the judging are the ones of the last analysis (pack ")
    assert files(e) == before and s.spend.this_month()["runs"] == 1  # nothing written, not a run
    assert s.last_try(e)["status"] == "unchanged"
    # Not a stop: the timer doesn't wait RETRY_S after it.
    assert s.run_job(e, lab.ctx(e))["runs"][0]["status"] == "unchanged"
    # With a builder, the stored pack's hash is read before the run opens: nothing opened, nothing called.
    h = load_state(e, CHAR)["runs"][-1]["pack"]
    monkeypatch.setattr(drive, "stored_pack", lambda env, char: {"pack": {}, "hash": h})
    opened = []
    monkeypatch.setattr(auto.Runner, "run", lambda self: opened.append(1))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "unchanged" and opened == [] and again.calls == 0
    # The facts change: a run again.
    monkeypatch.setattr(drive, "stored_pack", lambda env, char: {"pack": {}, "hash": "f" * 16})
    assert auto.unchanged(e, CHAR, s.cfg) == ""


def test_lanes_finishing_in_any_order_leave_the_same_bytes(lab):
    """The lanes go at once and finish in whatever order: the run's files
    are the same bytes, clock values aside, whichever came in first."""
    import time as clock

    order = [k for k, *_ in lanes.LANES]
    finished: dict[str, list] = {"a": [], "b": []}

    def lanes_in(who, delays):
        def lane(lid):
            steps = lane_brain(lid)
            step = next(steps)
            while True:
                got = yield step
                if step[0] == "analysis_submit":
                    return
                try:
                    step = steps.send(got)
                except StopIteration:
                    return
                if step[0] == "analysis_submit":
                    clock.sleep(delays[lid])
                    finished[who].append(lid)
        return lane

    forward = {k: 0.03 * i for i, k in enumerate(order)}
    backward = {k: 0.03 * (len(order) - i) for i, k in enumerate(order)}
    got = {}
    for who, delays in (("a", forward), ("b", backward)):
        e = lab.env(who)
        drive._WS.clear()
        r = service(e, FakeAnthropic(Script(lane=lanes_in(who, delays)))).run_job(e, lab.ctx(e))["runs"][0]
        assert r["status"] == "done", r
        got[who] = (unclocked(files(e)["kept"]), unclocked(files(e)["run"]),
                    json.dumps(r["lanes"], sort_keys=True).encode())
    assert finished["a"] != finished["b"] and sorted(finished["a"]) == sorted(finished["b"])
    import difflib

    for i in range(3):
        d = list(difflib.unified_diff(got["a"][i].decode().splitlines(), got["b"][i].decode().splitlines(), lineterm="",
                                      n=1))
        assert not d, (i, "\n".join(d[:60]))


CLOCK = re.compile(rb'"(at|since|started|run|id|last|seen|lanes_run|until|checked|generated_at|seconds_total|'
                   rb'seconds|lag_s)": ("[^"]*"|[0-9.]+)')


def unclocked(data: bytes) -> bytes:
    """A file's bytes with the values the clock writes (when, how long, the
    run's id from its start time) blanked."""
    return CLOCK.sub(rb'"\1": "-"', re.sub(rb"20\d\d-\d\d-\d\dT[0-9:.+Z]+|20\d{6}T\d{6}Z", b"T", data))


def test_the_last_try_shows_each_lane_of_the_run(lab, monkeypatch):
    """What /admin and dashboard_refresh read of the server's last try: each
    run's lanes, their counts, and which one didn't finish and why."""
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script(lane=asks("gold"))))
    s.run_job(e, lab.ctx(e))
    monkeypatch.setattr(auto, "_SERVICE", s)
    seen = tools.call(lab.ctx(e), "dashboard_refresh", {})["server_automatic_refresh"]["last_try"]
    (run,) = seen["runs"]
    assert run["status"] == "done" and len(run["lanes"]) == 10 and run["synthesis"]["calls"] == 1
    gold = next(x for x in run["lanes"] if x["lane"] == "gold")
    assert gold["status"] == "failed" and gold["calls"] == 2 and "without analysis_submit" in gold["why"]
    assert all(set(x) == {"lane", "status", "why", "model", "calls", "tokens", "usd"} for x in run["lanes"])
    from wow_forever_coach import admin

    assert admin.last_try_line(s.last_try(e)) == "server analysis finished without lane gold"


UNPRICED = {"ANALYSIS_PROVIDER": "openai", "ANALYSIS_MODEL": "some-local-model", "ANALYSIS_BASE_URL": OLLAMA}


# The same play_sql, made to look new on each call (the review of sam-dumont/wow-mcp#480's dodges).
NOISE = {
    "blanks": lambda i: {"query": "SELECT COUNT(*) AS n" + " " * (1 + i % 3) + "FROM levels"},
    "a comment": lambda i: {"query": f"SELECT COUNT(*) AS n FROM levels -- try {i}\n"},
    "a block comment": lambda i: {"query": f"SELECT /* {i} */ COUNT(*) AS n FROM levels"},
    "an unknown argument": lambda i: {"query": "SELECT COUNT(*) AS n FROM levels", "zz": i},
}


def repeats(lane_id: str | None = None, times: int = 400, noise: str = "blanks"):
    """Lanes as `lane_brain`, but `lane_id` (every lane when None) asks the
    same play_sql `times` times, with `noise`, and never hands in."""
    def lane(lid):
        if lane_id is not None and lid != lane_id:
            yield from lane_brain(lid)
            return
        for i in range(times):
            yield "play_sql", {"char": CHAR, **NOISE[noise](i)}
    return lane


@pytest.mark.parametrize("noise", list(NOISE))
def test_a_lane_that_repeats_the_same_call_is_ended_not_left_to_loop(lab, noise):
    """The review of sam-dumont/wow-mcp#480: on an endpoint with no prices and no token cap, a
    lane repeated the identical play_sql 400 times and nothing refused it,
    holding the server's one worker and the character's run. The same call
    again (compared after the tool's own checks: SQL without its comments,
    an argument the schema doesn't know refused whatever its value) is
    answered once with the earlier result, said to be a repeat; the next one
    ends the lane as missing."""
    e = lab.env("o", **UNPRICED)
    script = Script(lane=repeats("gold", noise=noise))
    client = FakeOpenAI(script)
    r = service(e, client).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done", r
    gold = next(x for x in r["lanes"] if x["lane"] == "gold")
    assert (gold["status"], gold["why"], gold["calls"]) == ("failed", "repeated the same call (play_sql)", 3)
    assert script.per["gold"] == 3
    last = [q for q in client.requests if conversation_of(first_message(q)) == "gold"][-1]
    said = [m["content"].removeprefix("Error: ") for m in last["messages"] if m.get("role") == "tool"]
    assert said[0].startswith("unknown argument(s): zz" if noise == "an unknown argument" else "{"), said[0]
    assert json.loads(said[1])["repeat"] == auto.REPEAT_NOTE
    assert json.loads(said[1])["result"] == said[0]
    assert next(x for x in served.answer(e, CHAR, "full")["last_analysis"]["lanes"]["missing"]
                if x["id"] == "gold")["why"].endswith("repeated the same call (play_sql)")


def test_ten_lanes_repeating_themselves_end_and_the_run_stops(lab):
    e = lab.env("o", **UNPRICED)
    script = Script(lane=repeats())
    r = service(e, FakeOpenAI(script)).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and r["why"] == "no lane finished: repeated the same call (play_sql)", r
    assert len(r["lanes"]) == 10 and all(x["status"] == "failed" and x["calls"] == 3 for x in r["lanes"])
    assert r["calls"] == 30 and "synthesis" not in r and "synthesis" not in script.per


def test_a_lane_whose_conversation_cant_be_made_is_counted_and_the_others_finish(lab, monkeypatch):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()))
    made = auto.Config.adapter

    def adapter(cfg, client, tools_, model=None):
        if threading.current_thread().name.startswith("analysis-lane") and drive.LANE.get() == "gold":
            raise RuntimeError("no adapter")
        return made(cfg, client, tools_, model)

    monkeypatch.setattr(auto.Config, "adapter", adapter)
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done", r
    gold = next(x for x in r["lanes"] if x["lane"] == "gold")
    assert gold["status"] == "failed" and gold["calls"] == 0 and gold["tokens"] == 0 and gold["usd"] == 0.0
    assert r["tokens"] == sum(x["tokens"] for x in r["lanes"]) + r["synthesis"]["tokens"] > 0


def _more(v):
    """The same input, a little different: text gets a sentence, a schema a note."""
    return v + " Be brief." if isinstance(v, str) else {**v, "description": "be brief"}


def _passes(name):
    from wow_forever_coach.analysis import passes

    return lambda mp, e: mp.setattr(passes, name, _more(getattr(passes, name))) or e


def _tool_said(mp, e):
    import dataclasses

    t = tools.BY_NAME["play_sql"]
    mp.setitem(tools.BY_NAME, "play_sql", dataclasses.replace(t, description=t.description + " Be brief."))
    return e


def _goals(mp, e):
    drive._keep_goals(e, prep.norm(CHAR), "Reach level 40 before the weekend.")
    return e


# Every input that reaches a conversation's first request, changed one at a time.
JUDGED = {
    "system": lambda mp, e: mp.setattr(auto, "SYSTEM", _more(auto.SYSTEM)) or e,
    "lane prompt": lambda mp, e: mp.setattr(auto, "LANE_PROMPT", _more(auto.LANE_PROMPT)) or e,
    "synthesis prompt": lambda mp, e: mp.setattr(auto, "SYNTH_PROMPT", _more(auto.SYNTH_PROMPT)) or e,
    "intro": _passes("INTRO"),
    "finding rules": _passes("FINDING_RULES"),
    "finding shape": _passes("FINDING"),
    "lane schema": _passes("LANE_SCHEMA"),
    "synthesis schema": _passes("SYNTH_SCHEMA"),
    "lane task": _passes("LANE_TASK"),
    "synthesis task": _passes("SYNTH_TASK"),
    "a tool's description": _tool_said,
    "goals": _goals,
    "model": lambda mp, e: {**e, "ANALYSIS_MODEL": "claude-sonnet-5-5"},
    "lane model": lambda mp, e: {**e, "ANALYSIS_LANE_MODEL": "claude-haiku-5-5"},
}


def test_a_change_to_what_judges_runs_again_on_the_same_facts(lab, monkeypatch):
    """"Nothing to do" is the facts and what judges them: after a release that
    changes anything a conversation reads at its start, or a host that
    changes a model or the player their goals, the next due run calls the
    model on the same facts; a restart with nothing changed doesn't. One
    built run: each change is checked against it the way the runner checks
    before calling a model (judge_key, same_judging), then undone; the last
    one runs end to end, and its stored judge is judge_key's."""
    from wow_forever_coach.analysis.served import explored

    def judged_same(env: dict) -> bool:
        judge = auto.judge_key(auto.Config.from_env(env), CHAR, drive.shared(drive.goals_now(env, CHAR)), pack)
        return auto.same_judging(explored(load_state(env, CHAR)["runs"]), pack, judge)

    e = lab.env("a")
    assert service(e, FakeAnthropic(Script())).run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    pack = load_state(e, CHAR)["runs"][-1]["pack"]
    again = Script()
    assert service(e, FakeAnthropic(again)).run_job(e, lab.ctx(e))["runs"][0]["status"] == "unchanged"
    assert again.calls == 0
    assert judged_same(e)
    # "goals" writes the player's goals to the state: last, and the one run end to end.
    order = [c for c in JUDGED if c != "goals"] + ["goals"]
    for change in order[:-1]:
        with monkeypatch.context() as mp:
            moved = JUDGED[change](mp, e)
            drive._WS.clear()
            assert not judged_same(moved), change
        drive._WS.clear()
        assert judged_same(e), f"{change} was not undone"
    e = JUDGED["goals"](monkeypatch, e)
    drive._WS.clear()
    moved = Script()
    r = service(e, FakeAnthropic(moved)).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done" and moved.calls > 0, r
    last = load_state(e, CHAR)["runs"][-1]
    assert last["pack"] == pack  # the same facts: the judging moved
    assert last["judge"] == auto.judge_key(auto.Config.from_env(e), CHAR, drive.shared(drive.goals_now(e, CHAR)),
                                           pack)


def test_a_lanes_first_request_is_its_builders_and_every_input_moves_the_key(lab):
    """The guard: what a lane and the synthesis are sent first is exactly
    what judge_key builds (lane_text, synth_text, the adapter's request) with
    the pack's part as it is, and every input of that builder besides the
    pack (each shared text and shape, the lane's fixed part, each tool's
    every field) moves the key. Something new sent at a conversation's start
    is either the pack's or judged."""
    e = lab.env("a")
    client = FakeAnthropic(Script())
    assert service(e, client).run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    cfg = auto.Config.from_env(e)
    with drive._LOCK:
        run = drive._load_run(e, prep.norm(CHAR))
    shared = drive.shared(run.get("goals"))
    firsts = [r for r in client.requests if len(r["messages"]) == 1]
    lanes_sent = {LANE_RE.search(r["messages"][0]["content"]).group(1): r for r in firsts
                  if not r["messages"][0]["content"].startswith(auto.SYNTH_PROMPT)}
    assert len(lanes_sent) == 10
    for lid, sent in lanes_sent.items():
        built = auto.first_request(cfg, cfg.lane_model, auto.lane_text(CHAR, shared, drive.lane_brief(run, lid)))
        assert sent == built, lid
    synth = next(r for r in firsts if r["messages"][0]["content"].startswith(auto.SYNTH_PROMPT))
    assert {k: v for k, v in synth.items() if k != "messages"} == {
        k: v for k, v in auto.first_request(cfg, cfg.model, "").items() if k != "messages"}
    said = json.loads(synth["messages"][0]["content"][len(auto.SYNTH_PROMPT):])
    stand = drive.aggregate(run, data={})
    assert {k: v for k, v in said["synthesis"].items() if k in stand} == stand
    assert {k: v for k, v in said.items() if k != "synthesis"} == {"char": CHAR, **shared}

    key = auto.judge_key(cfg, CHAR, shared, "p" * 16)
    assert auto.judge_key(cfg, CHAR, shared, "q" * 16) != key  # the pack's part is its hash
    for k in shared:
        assert auto.judge_key(cfg, CHAR, {**shared, k: _more(shared[k])}, "p" * 16) != key, k
    defs = auto.tool_defs()
    for i, t in enumerate(defs):
        for f in t:
            moved = [*defs[:i], {**t, f: _more(t[f])}, *defs[i + 1:]]
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(auto, "tool_defs", lambda moved=moved: moved)
                assert auto.judge_key(cfg, CHAR, shared, "p" * 16) != key, (t["name"], f)
    for k, v in drive.lane_brief(None, None, data={}).items():
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(drive, "lane_brief", lambda run_, lid, data=None, k=k, v=v: {**(data or {}), k: _more(v)})
            assert auto.judge_key(cfg, CHAR, shared, "p" * 16) != key, k
    for k, v in drive.aggregate({"goals": shared["goals"]}, data={}).items():
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(drive, "aggregate", lambda run_, data=None, k=k, v=v: {**(data or {}), k: _more(v or "")})
            assert auto.judge_key(cfg, CHAR, shared, "p" * 16) != key, k


@pytest.mark.parametrize("order", [(CHAR, "Namekeeper-Fixture"), ("Namekeeper-Fixture", CHAR)])
def test_two_characters_due_both_run_in_either_order(lab, order):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()), chars=order)
    out = s.run_job(e, lab.ctx(e))
    assert [(r["char"], r["status"]) for r in out["runs"]] == [(c, "done") for c in order], out
    assert s.spend.this_month()["runs"] == 2 and s.last_try(e)["status"] == "done"


def test_a_character_whose_facts_are_being_prepared_waits_and_is_no_run(lab, monkeypatch):
    other = "Namekeeper-Fixture"
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()), chars=(CHAR, other))
    real = drive.stored_pack

    def pending(env, char):
        if char == other and load_state(env, CHAR).get("runs"):  # the first character's run has written
            raise drive.FactsPending(f"the server is preparing {char}'s facts")
        return real(env, char)

    monkeypatch.setattr(drive, "stored_pack", pending)
    out = s.run_job(e, lab.ctx(e))
    assert [(r["char"], r["status"]) for r in out["runs"]] == [(CHAR, "done"), (other, "waiting")], out
    assert s.spend.this_month()["runs"] == 1 and s.last_try(e)["status"] == "done"
    from wow_forever_coach import admin

    assert admin.last_try_line(s.last_try(e)) == ""


def test_a_character_whose_facts_cant_be_built_has_a_try_that_says_why_and_is_no_run(lab, monkeypatch):
    """The delta review of sam-dumont/wow-mcp#480: facts that never build left the last try
    empty and /admin silent, the run waiting for ever. The builder's error is
    the try's, /admin says it, no run is counted, and the next pass tries
    again (no RETRY_S wait)."""
    from wow_forever_coach import admin, prebuilt

    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()))

    broken = [True]

    def failed(env, char):
        if broken[0]:
            raise prebuilt.NotBuilt(prebuilt.facts_key(char), "ValueError: no level rows")

    monkeypatch.setattr(prebuilt, "facts", failed)
    out = s.run_job(e, lab.ctx(e))
    assert [(r["char"], r["status"]) for r in out["runs"]] == [(CHAR, "waiting")], out
    last = s.last_try(e)
    assert last["status"] == "waiting" and "ValueError: no level rows" in last["why"]
    assert last["runs"][0]["facts_failed"] == "ValueError: no level rows"
    assert admin.last_try_line(last) == (f"server analysis waits: facts couldn't be prepared for {CHAR} "
                                         "(ValueError: no level rows)")
    assert s.spend.this_month().get("runs", 0) == 0
    broken[0] = False  # the next build makes them: the run goes at once
    assert s.run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"


def test_money_is_counted_from_usage(lab):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    per_call = auto.anthropic_cost("claude-opus-5-5", USAGE)
    assert per_call == pytest.approx((2000 * 4 + 300 * 20 + 500 * 5 + 8000 * 0.2) / 1e6)
    assert r["usd"] == pytest.approx(per_call * r["calls"], rel=1e-3)
    b = auto.budget(e, s.spend)
    assert b["spent"] == pytest.approx(r["usd"], abs=0.01) and b["cap"] == 50 and b["runs"] == 1
    assert b["tokens"] == sum(USAGE.values()) * r["calls"] and b["cost_known"]


def test_openai_without_prices_needs_a_token_cap_or_says_unlimited(lab):
    """Review of a763b323: a paid endpoint with no prices and no token cap had no monthly cap at all. Now it
    stays off and says what to set; a free local server says so on purpose (ANALYSIS_MONTHLY_TOKENS=unlimited)."""
    bare = lab.env("n", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_MONTHLY_BUDGET="0",
                   ANALYSIS_MONTHLY_TOKENS="")
    why = auto.Config.from_env(bare).why_off()
    assert "needs a monthly cap" in why and "ANALYSIS_MONTHLY_TOKENS=unlimited" in why
    assert not auto.Config.from_env({**bare, "ANALYSIS_MONTHLY_TOKENS": "unlimited"}).why_off()
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_MONTHLY_BUDGET="0",
                ANALYSIS_MONTHLY_TOKENS="10000000")
    s = service(e, FakeOpenAI(Script()))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    # No prices: the token cap holds it (a 0 money budget would refuse everything), the cost unknown.
    assert r["status"] == "done" and r["usd"] is None
    b = auto.budget(e, s.spend)
    assert b["spent"] is None and b["left"] is None and not b["cost_known"] and b["tokens"] > 0
    priced = lab.env("p", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_PRICE_INPUT_PER_MTOK="1",
                     ANALYSIS_PRICE_OUTPUT_PER_MTOK="2")
    assert auto.Config.from_env(priced).cost("m", USAGE) == pytest.approx(((2000 + 8000 + 500) * 1 + 300 * 2) / 1e6)
    # Cached prompt tokens at their own price when it's set (OpenAI: a tenth of the input's).
    cached = lab.env("c", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_PRICE_INPUT_PER_MTOK="1",
                     ANALYSIS_PRICE_OUTPUT_PER_MTOK="2", ANALYSIS_PRICE_CACHED_INPUT_PER_MTOK="0.1")
    assert auto.Config.from_env(cached).cost("m", USAGE) == pytest.approx(
        ((2000 + 500) * 1 + 8000 * 0.1 + 300 * 2) / 1e6)


def test_a_token_cap_stops_a_run(lab):
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_MONTHLY_TOKENS="60000")
    r = service(e, FakeOpenAI(Script())).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and "token cap" in r["why"] and r["calls"] < 10


# ---------------------------------------------------------------- the timer


def test_nine_hours_59_of_play_is_not_due_ten_is(lab):
    e = lab.env("a")
    script = Script()
    s = service(e, FakeAnthropic(script), played=9 * H + 59 * 60)
    out = s.run_job(e, lab.ctx(e))
    assert not out["started"] and script.calls == 0
    assert out["skipped"] == f"not due: {CHAR}: 9 h 59 of play on record, never refreshed, due at 10 h 00"
    s = service(e, FakeAnthropic(script), played=10 * H)
    out = s.run_job(e, lab.ctx(e))
    assert out["started"] and out["runs"][0]["status"] == "done"
    m = refreshed(e)
    assert m["by"] == "server" and m["via"] == "auto"


def test_the_rebuild_hook_never_blocks_and_never_doubles(lab, monkeypatch):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()), played=10 * H)
    queued = []
    monkeypatch.setattr(s, "_enqueue", queued.append)
    assert s.on_rebuild(e) is None and queued == [s.key(e)] and s._queued[s.key(e)] == (e, None)
    assert s.on_rebuild(e) == "busy"  # its check hasn't run yet
    s._queued.clear()
    assert s.on_rebuild(e) == "checked recently"
    assert service(lab.env("a", ANALYSIS_AUTO="off"), None).on_rebuild(e) == "off"


def test_a_full_analysis_from_the_players_own_client_resets_the_timer(lab):
    from tests.analysis.test_analysis import walk

    e = lab.env("a")
    walk(e, drive)
    m = refreshed(e)
    assert m["by"] == "player" and m["via"] == "client" and m["at"] == load_state(e, CHAR)["runs"][-1]["at"]
    assert load_state(e, CHAR)["runs"][-1]["kind"] == "client"


def test_the_last_try_waits_before_the_timer_tries_again(lab):
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="tiny", ANALYSIS_BASE_URL=OLLAMA)
    s = service(e, FakeOpenAI(Script(), refuse_tools=True), played=12 * H)
    out = s.run_job(e, lab.ctx(e))
    assert out["runs"][0]["status"] == "stopped"
    again = s.run_job(e, lab.ctx(e))
    assert not again["started"] and "stopped recently" in again["skipped"]


# ---------------------------------------------------------------- each character's own timer

ALT = "Namekeeper-Fixture"


class PlayStore(FakeStore):
    """The Recorder as the timer's two queries read it (wow_forever_coach.mcp.auto:
    played_chars, played_since), from synthetic sessions: {char: [(start,
    seconds)]}, one minute bucket per minute played."""

    def __init__(self, account_id: str, play: dict[str, list[tuple[float, float]]]):
        super().__init__(account_id)
        self.play = play

    @staticmethod
    def iso(t: float) -> str:
        from datetime import UTC, datetime

        return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")

    def logs(self, query: str, start=None, end=None, limit=None) -> list[dict]:
        assert 'feed:="wow-recorder"' in query
        if "stats by (char)" in query:
            return [{"char": c, "last": self.iso(max(a + n for a, n in ss))} for c, ss in self.play.items()]
        (char,) = [c for c in self.play if json.dumps(c) in query]
        lo = start.timestamp() if start else 0.0
        return [{"n": "1", "t0": self.iso(a + m), "t1": self.iso(a + min(m + 60, n))}
                for a, n in self.play[char] for m in range(0, int(n), 60) if a + min(m + 60, n) > lo]


def played(lab, who: str, play: dict) -> tuple[dict, tools.Ctx]:
    e = lab.env(who)
    return e, tools.Ctx(store=PlayStore(e["VL_ACCOUNT_ID"], play), default_char=CHAR, env=e)


T0 = 1_790_000_000.0  # 2026-09: long before any refresh in these tests


def test_a_never_refreshed_alt_with_10_minutes_played_isnt_due(lab):
    """The first production server run (2026-11-21) analysed every character
    with no refresh on record, an alt logged into once to reserve a name
    included. A character with none counts all its play on record."""
    e, ctx = played(lab, "a", {ALT: [(T0, 10 * 60)]})
    script = Script()
    s = auto.Service(e, client=FakeAnthropic(script))
    out = s.run_job(e, ctx)
    assert not out["started"] and script.calls == 0
    assert out["skipped"] == f"not due: {ALT}: 0 h 10 of play on record, never refreshed, due at 10 h 00"
    (alt,) = s.timer(e, ctx.store)["chars"]
    assert alt["last_refresh"] is None and alt["played_since"] == "0 h 10" and not alt["due"]


def test_a_never_refreshed_main_with_40_hours_played_is_due_and_runs_alone(lab):
    main = [(T0 + d * 86400, 10 * H) for d in range(4)]
    e, ctx = played(lab, "a", {CHAR: main, ALT: [(T0 + 5 * 86400, 10 * 60)]})
    s = auto.Service(e, client=FakeAnthropic(Script()))
    tm = s.timer(e, ctx.store)
    assert tm["due"] and [(c["char"], c["played_since"], c["due"]) for c in tm["chars"]] == [
        (ALT, "0 h 10", False), (CHAR, "40 h 00", True)]  # the latest played first
    assert tm["chars"][1]["said"] == f"{CHAR}: 40 h 00 of play on record, never refreshed, due at 10 h 00"
    out = s.run_job(e, ctx)
    assert [(r["char"], r["status"]) for r in out["runs"]] == [(CHAR, "done")]
    assert refreshed(e)["by"] == "server" and refreshed(e, ALT) is None


def test_after_a_refresh_the_timer_counts_from_that_refresh(lab):
    play = {CHAR: [(T0 + d * 86400, 10 * H) for d in range(4)]}
    e, ctx = played(lab, "a", play)
    s = auto.Service(e, client=FakeAnthropic(Script()))
    assert s.run_job(e, ctx)["runs"][0]["status"] == "done"
    at = auto._epoch(refreshed(e)["at"])
    # 40 h before the refresh, none since: not due, however much came before.
    (c,) = s.timer(e, ctx.store)["chars"]
    assert c["played_since"] == "0 h 00" and c["last_refresh"]["at"] == refreshed(e)["at"] and not c["due"]
    assert "since its last refresh" in c["said"]
    play[CHAR].append((at + 3600, 9 * H + 59 * 60))
    assert "not due: " + f"{CHAR}: 9 h 59 of play since its last refresh" in s.run_job(e, ctx)["skipped"]
    play[CHAR].append((at + 86400, 60))
    assert s.timer(e, ctx.store)["chars"][0]["due"]


# ---------------------------------------------------------------- money


def test_no_run_starts_past_the_budget(lab):
    e = lab.env("a", ANALYSIS_MONTHLY_BUDGET="1")
    script = Script()
    s = service(e, FakeAnthropic(script), played=20 * H)
    s.spend.add(0.9, {"input": 1})
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "skipped" and script.calls == 0
    assert r["why"] == "a run would likely cross the budget: about $0.50 a run, $0.10 of $1.00 left this month"
    s.spend.add(0.2, {"input": 1})  # over the cap: said as spent
    forget_last_try(e)
    assert s.run_job(e, lab.ctx(e))["runs"][0]["why"].startswith("budget spent: $1.10 of $1.00")


def test_a_first_run_on_an_openai_compatible_model_is_checked_call_by_call(lab):
    """The guess for a model with no runs yet came from the priciest Claude
    run ($3.50): a $2 budget never started glm-5.3, whose runs cost cents
    to a dollar (2026-11-21). An OpenAI-compatible endpoint has no guess
    now: its first run goes, held by the check before every call, and the
    next run's estimate is this install's own average."""
    prices = {"ANALYSIS_PROVIDER": "openai", "ANALYSIS_MODEL": "glm-5.3", "ANALYSIS_BASE_URL": OLLAMA,
              "ANALYSIS_PRICE_INPUT_PER_MTOK": "1.4", "ANALYSIS_PRICE_CACHED_INPUT_PER_MTOK": "0.26",
              "ANALYSIS_PRICE_OUTPUT_PER_MTOK": "4.4"}
    e = lab.env("o", ANALYSIS_MONTHLY_BUDGET="2", **prices)
    assert auto.Config.from_env(e).run_guess() == 0.0
    r = service(e, FakeOpenAI(Script())).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done", r
    assert auto.Spend(auto.spend_path(e)).run_estimate("glm-5.3", 0.0)[0] == pytest.approx(r["usd"], abs=1e-3)


def test_a_run_stops_before_the_call_that_would_cross_the_budget(lab, monkeypatch):
    monkeypatch.setattr(auto, "RUN_GUESS_USD", {"claude-opus-5-5": 0.01})
    monkeypatch.setattr(auto, "FIRST_CALL_USD", 0.01)  # the guess for a first call is low
    e = lab.env("a", ANALYSIS_MONTHLY_BUDGET="0.1")
    big = {"input": 10000, "output": 1000, "cache_read": 0, "cache_write": 0}  # $0.06 a call on Opus 5.5
    s = service(e, FakeAnthropic(Script(usage=big)))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    # Ten lanes start at once: the run's first call goes alone and measures a call; then
    # the calls in flight count at that measure, so the rest are refused.
    assert r["status"] == "stopped" and r["why"].startswith("no lane finished: budget spent") and r["calls"] == 1
    assert all(x["why"].startswith("budget spent") for x in r["lanes"])
    assert s.spend.spent() <= 0.1


# ---------------------------------------------------------------- isolation and safety


def test_a_run_reads_and_writes_only_its_own_tenant(lab):
    ea, eb = lab.env("a"), lab.env("b")
    # A model that asks for someone else's character: the server forces the run's own.
    other = "Someoneelse-Realm"
    s = service(ea, FakeAnthropic(Script(lane=lambda lid: lane_brain(lid, other),
                                         synthesis=lambda: synth_brain(other))))
    r = s.run_job(ea, lab.ctx(ea))["runs"][0]
    assert r["status"] == "done"
    assert {str(a) for a, _ in lab.asked} == {lab.acct("a")} and {c for _, c in lab.asked} == {CHAR}
    assert (lab.root / "a").exists() and not (lab.root / "b").exists()
    assert not load_state(eb, CHAR).get("findings")
    assert refreshed(eb) is None


def test_only_the_analysis_tools_run(lab):
    e = lab.env("a")
    answers = []

    def sneaky():
        for name, args in (("plan_session", {"hours": 2}), ("market", {}), ("dashboard_refresh", {})):
            answers.append((yield name, args))

    fake = FakeAnthropic(Script(lane=lambda lid: sneaky() if lid == FIND_LANE else lane_brain(lid)))
    service(e, fake).run_job(e, lab.ctx(e))
    results = {b["tool_use_id"]: b for r in fake.requests for m in r["messages"]
               if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"]}.values()
    refused = [r for r in results if "isn't available" in r["content"]]
    assert len(refused) == 3 and all(r.get("is_error") for r in refused)
    assert not (lab.root / "a" / "plans").exists()


def test_not_configured_means_off(lab, monkeypatch):
    e = {k: v for k, v in lab.env("a").items() if k != "ANALYSIS_API_KEY_FILE"}
    s = service(e, None)
    out = s.status(lab.ctx(e))
    assert out["off"].startswith("analysis not configured") and not out["configured"] and not out["automatic"]
    assert s.on_rebuild(e) == "off"
    assert not auto.configured(lab.env("o", ANALYSIS_PROVIDER="openai"))  # openai needs a model
    assert auto.configured(lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="m", ANALYSIS_API_KEY_FILE=""))
    # The SDKs' own variables configure nothing: only ours do.
    assert not auto.configured({**e, "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_x", "ANTHROPIC_ORGANIZATION_ID": "org",
                                "ANTHROPIC_IDENTITY_TOKEN_FILE": "/t", "ANTHROPIC_API_KEY": "k"})
    fed = {**e, "ANALYSIS_WIF_RULE_ID": "fdrl_x", "ANALYSIS_WIF_ORGANIZATION_ID": "org",
           "ANALYSIS_WIF_TOKEN_FILE": "/var/run/secrets/ai-token/token"}
    assert auto.configured(fed) and auto.Config.from_env(fed).auth == "wif"
    half = {**e, "ANALYSIS_WIF_TOKEN_FILE": "/t", "ANALYSIS_WIF_RULE_ID": "fdrl_x"}
    assert "needs ANALYSIS_WIF_ORGANIZATION_ID" in auto.Config.from_env(half).why_off()
    monkeypatch.setattr(auto, "sdk_installed", lambda module: False)
    assert "`analysis` extra" in auto.Config.from_env(fed).why_off()


def test_a_model_without_tool_calling_fails_the_run_plainly(lab):
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="tiny", ANALYSIS_BASE_URL=OLLAMA)
    s = service(e, FakeOpenAI(Script(), refuse_tools=True))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and r["why"].startswith("no lane finished: tool calling is required")
    assert s.last_try(e)["why"].startswith("no lane finished: tool calling is required")
    forget_last_try(e)
    # A model that answers in words instead of calling a tool: the same.
    words = Script(lane=lambda lid: iter(()))
    r = service(e, FakeOpenAI(words)).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and "without calling a tool" in r["why"]


def api_error(status: int, message: str) -> Exception:
    """Shaped like the openai SDK's APIStatusError: status, body, message."""
    e = Exception(f"Error code: {status} - {message}")
    e.status_code, e.body, e.message = status, {"error": {"message": message}}, f"Error code: {status} - {message}"
    return e


def test_openai_itself_runs_through_responses_and_keeps_its_reasoning(lab):
    """OpenAI's reasoning models take function tools on Responses only (gpt-6
    on Chat Completions: 400 "use /v1/responses", 2026-11-21)."""
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="gpt-6-luna", ANALYSIS_PRICE_INPUT_PER_MTOK="0.1",
                ANALYSIS_PRICE_OUTPUT_PER_MTOK="0.5", ANALYSIS_PRICE_CACHED_INPUT_PER_MTOK="0.01")
    script = Script()
    oai = FakeOpenAI(script)
    r = service(e, oai).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done", r
    assert sorted(kept(e)) == ["sessions-online", "xp-by-level"] and set(script.seen_tools) == set(auto.ALLOWED)
    first, last = oai.requests[0], max(oai.requests, key=lambda q: len(q["input"]))
    assert first["store"] is False and first["include"] == ["reasoning.encrypted_content"] and first["instructions"]
    # Stateless: each turn's reasoning and calls go back with the tool results.
    kinds = [i.get("type") for i in last["input"]]
    assert "reasoning" in kinds and "function_call" in kinds and "function_call_output" in kinds
    # Responses has no cache writes: the uncached prompt, the cached one at its price, the output.
    per_call = (USAGE["input"] * 0.1 + USAGE["cache_read"] * 0.01 + USAGE["output"] * 0.5) / 1e6
    assert r["usd"] == pytest.approx(r["calls"] * per_call, abs=1e-4)  # usd is rounded to 4 places
    # The same host named outright is OpenAI too; any other host is Chat Completions.
    assert auto.Config.from_env({**e, "ANALYSIS_BASE_URL": "https://api.openai.com/v1"}).openai_itself
    assert not auto.Config.from_env({**e, "ANALYSIS_BASE_URL": OLLAMA}).openai_itself


def test_an_api_error_is_reported_as_itself_not_as_a_tool_refusal(lab):
    """A 400 that names function tools without saying the model has none is
    the endpoint's own words, not "refused tool calling" (gpt-6-luna on Chat
    Completions, 2026-11-21); a quota 429 isn't a rate limit to wait out."""
    e = lab.env("o", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="gpt-6-luna", ANALYSIS_BASE_URL=OLLAMA)
    route = ("Function tools with reasoning_effort are not supported for gpt-6-luna in /v1/chat/completions. "
             "To use function tools, use /v1/responses or set reasoning_effort to 'none'.")
    r = service(e, FakeOpenAI(Script(), error=api_error(400, route))).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and "tool calling is required" not in r["why"]
    assert r["why"].startswith("no lane finished: the AI provider answered 400: Function tools with "
                               "reasoning_effort") and \
        "use /v1/responses" in r["why"]
    forget_last_try(e)
    quota = api_error(429, "Insufficient balance or no resource package. Please recharge.")
    r = service(e, FakeOpenAI(Script(), error=quota)).run_job(e, lab.ctx(e))["runs"][0]
    assert "quota" in r["why"] and "Insufficient balance" in r["why"]
    # A real refusal still is one, with what the endpoint said.
    forget_last_try(e)
    no = api_error(400, "registry.ollama.ai/library/tiny does not support tools")
    r = service(e, FakeOpenAI(Script(), error=no)).run_job(e, lab.ctx(e))["runs"][0]
    assert r["why"].startswith("no lane finished: tool calling is required") and "does not support tools" in r["why"]
    # Nothing key-shaped from an error message reaches the run's record.
    # Built at run time from a filler, so no key-shaped literal sits in the source.
    fake = "sk" + "-" + "Z" * 40
    forget_last_try(e)
    leak = api_error(400, f"Incorrect API key provided: {fake}.")
    r = service(e, FakeOpenAI(Script(), error=leak)).run_job(e, lab.ctx(e))["runs"][0]
    assert "ZZZZZZZZ" not in r["why"] and "[masked]" in r["why"]


class NoProvider:
    """A provider client that fails the test the moment anything touches it."""

    def __getattr__(self, name):
        raise AssertionError(f"dashboard_refresh reached the AI provider ({name})")


def test_dashboard_refresh_never_calls_a_provider_and_hands_the_client_the_brief(lab, monkeypatch):
    """The owner's own AI called dashboard_refresh and the server's run spent
    the host's OpenAI money (2026-11-21). It now starts the client-side flow:
    the caller's model runs `analyse`'s procedure, nothing runs on the server."""
    from wow_forever_coach.mcp import prompts

    e = lab.env("a", ANALYSIS_PROVIDER="openai", ANALYSIS_MODEL="gpt-6.1-sol", ANALYSIS_PRICE_INPUT_PER_MTOK="1",
                ANALYSIS_PRICE_OUTPUT_PER_MTOK="2")
    s = service(e, NoProvider(), played=40 * H)  # due: the old tool would have run the server's model
    monkeypatch.setattr(auto, "_SERVICE", s)

    def no_run(*a, **kw):
        raise AssertionError("dashboard_refresh started a server run")

    monkeypatch.setattr(s, "_enqueue", no_run)
    monkeypatch.setattr(s, "run_job", no_run)
    monkeypatch.setattr(auto, "Runner", no_run)
    out = tools.call(lab.ctx(e), "dashboard_refresh", {})
    assert out["runs_on"] == "client" and out["server_cost"].startswith("none")
    # The brief's entry: the same procedure as `analyse`, for the most out-of-date character.
    assert out["char"] == CHAR and out["instructions"] == prompts.analyse_text(CHAR, "")
    assert out == {**out, **tools.call(lab.ctx(e), "analyse", {"char": CHAR})}
    assert "analysis_brief" in out["do"] and "analysis_submit" in out["do"] and "resets" in out["do"]
    # The server's own refreshes, labelled as the automatic ones only.
    auto_part = out["server_automatic_refresh"]
    assert auto_part["scope"].startswith("the server's automatic refreshes only") and auto_part["automatic"]
    assert auto_part["budget"]["scope"] == "install" and auto_part["yours"]["scope"] == "you"
    assert auto_part["timer"]["chars"][0]["due"] and "state" not in auto_part
    assert s.spend.this_month().get("runs", 0) == 0 and s.last_try(e) == {}
    # Nothing to set: it reads only, and reaches nothing outside the server.
    spec = tools.BY_NAME["dashboard_refresh"]
    assert not spec.writes and not spec.open_world
    assert "costs the server nothing" in spec.description and "on the client" in spec.description
    # `char` picks another character of the caller's; still the caller's own store.
    assert tools.call(lab.ctx(e), "dashboard_refresh", {"char": "Other-Fixture"})["char"] == "Other-Fixture"


def test_dashboard_refresh_picks_the_most_out_of_date_character_first(lab, monkeypatch):
    main = [(T0 + d * 86400, 10 * H) for d in range(2)]
    e, ctx = played(lab, "a", {ALT: [(T0 + 5 * 86400, 10 * 60)], CHAR: main})
    s = auto.Service(e, client=NoProvider())
    monkeypatch.setattr(auto, "_SERVICE", s)
    out = tools.call(ctx, "dashboard_refresh", {})
    assert out["char"] == CHAR and out["then"] == [ALT]
    said = [c["said"] for c in out["server_automatic_refresh"]["timer"]["chars"]]
    assert said == [f"{ALT}: 0 h 10 of play on record, never refreshed, due at 10 h 00",
                    f"{CHAR}: 20 h 00 of play on record, never refreshed, due at 10 h 00"]


def client_run(ctx: tools.Ctx, char: str = CHAR) -> dict:
    """A whole run as the caller's own model drives it, through the MCP tools."""
    g = brain(char)
    step, out = next(g), None
    while True:
        out = tools.call(ctx, *step)
        try:
            step = g.send(out)
        except StopIteration:
            return out


def test_analysis_submit_from_the_client_resets_the_callers_timer(lab, monkeypatch):
    """The client's accepted synthesis is a refresh: the character's timer
    starts over, so the server's automatic run has nothing to do."""
    e, ctx = played(lab, "a", {CHAR: [(T0 + d * 86400, 10 * H) for d in range(3)]})
    s = auto.Service(e, client=NoProvider())
    monkeypatch.setattr(auto, "_SERVICE", s)
    start = tools.call(ctx, "dashboard_refresh", {})
    assert start["server_automatic_refresh"]["timer"]["chars"][0]["due"]
    assert client_run(ctx)["next"]["pass"] == "done"
    m = refreshed(e)
    assert m["by"] == "player" and m["via"] == "client" and load_state(e, CHAR)["runs"][-1]["kind"] == "client"
    (c,) = s.timer(e, ctx.store)["chars"]
    assert not c["due"] and c["played_since"] == "0 h 00" and c["last_refresh"] == m
    assert "not due" in s.run_job(e, ctx)["skipped"]  # and the timer's run spends nothing


def jwt(aud) -> str:
    import base64

    def b(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    return f"{b({'alg': 'RS256', 'kid': 'k'})}.{b({'aud': aud, 'sub': 'system:serviceaccount:wow:wow-ui'})}.sig"


def test_auth_order_and_explicit_credentials(lab, monkeypatch):
    """Federation first, then the key file, then (OpenAI-compatible only)
    none; whichever wins is passed to the SDK, so a stray ANTHROPIC_API_KEY
    or OPENAI_API_KEY in the environment changes nothing."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stray-anthropic")
    monkeypatch.setenv("OPENAI_API_KEY", "stray-openai")
    tok = lab.root / "token"
    oai = {"ANALYSIS_PROVIDER": "openai", "ANALYSIS_MODEL": "m"}
    wif_o = {"ANALYSIS_WIF_TOKEN_FILE": str(tok), "ANALYSIS_WIF_PROVIDER_ID": "idp",
             "ANALYSIS_WIF_SERVICE_ACCOUNT_ID": "svc"}
    wif_a = {"ANALYSIS_WIF_TOKEN_FILE": str(tok), "ANALYSIS_WIF_RULE_ID": "fdrl_x",
             "ANALYSIS_WIF_ORGANIZATION_ID": "org"}
    assert auto.Config.from_env(lab.env("o", **oai, **wif_o)).auth == "wif"
    assert auto.Config.from_env(lab.env("o", **oai)).auth == "key"
    assert auto.Config.from_env(lab.env("o", **oai, ANALYSIS_API_KEY_FILE="")).auth == "none"
    assert auto.Config.from_env(lab.env("a", **wif_a)).auth == "wif"
    assert auto.Config.from_env(lab.env("a")).auth == "key"

    assert auto.Config.from_env(lab.env("a")).make_client().api_key == "not-a-real-key"
    local = auto.Config.from_env(lab.env("o", **oai, ANALYSIS_API_KEY_FILE="",
                                         ANALYSIS_BASE_URL=OLLAMA)).make_client()
    assert local.api_key == "none" and str(local.base_url).startswith("http://ollama:11434/v1")

    tok.write_text(jwt(["https://api.anthropic.com"]))
    a = auto.Config.from_env(lab.env("a", **wif_a)).make_client()
    assert a.api_key is None and a.credentials is not None
    with pytest.raises(auto.AuthError, match="audience is https://api.anthropic.com, not https://api.openai.com/v1"):
        auto.Config.from_env(lab.env("o", **oai, **wif_o)).make_client()
    tok.write_text(jwt("https://api.openai.com/v1"))
    o = auto.Config.from_env(lab.env("o", **oai, **wif_o)).make_client()
    assert o.workload_identity["identity_provider_id"] == "idp"
    assert o.workload_identity["provider"]["get_token"]() == jwt("https://api.openai.com/v1")
    # A provider configured with another audience: ANALYSIS_WIF_AUDIENCE says so.
    tok.write_text(jwt("wow-forever-coach"))
    auto.Config.from_env(lab.env("o", **oai, **wif_o, ANALYSIS_WIF_AUDIENCE="wow-forever-coach")).make_client()


def test_a_wrong_token_fails_the_run_plainly(lab):
    tok = lab.root / "token"
    tok.write_text(jwt("https://cluster.internal"))
    e = lab.env("a", ANALYSIS_WIF_TOKEN_FILE=str(tok), ANALYSIS_WIF_RULE_ID="fdrl_x",
                ANALYSIS_WIF_ORGANIZATION_ID="org")
    s = auto.Service(e, played=lambda e, char, since, store=None: 10 * H, chars=lambda e, store=None: [CHAR])
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and "audience is https://cluster.internal" in r["why"]
    assert "audience" in s.last_try(e)["why"]


def test_the_api_key_never_leaves_the_key_file(lab, capsys):
    e = lab.env("a")
    cfg = auto.Config.from_env(e)
    client = cfg.make_client()
    assert client.api_key == "not-a-real-key"
    s = service(e, FakeAnthropic(Script()))
    s.run_job(e, lab.ctx(e))
    out = capsys.readouterr()
    assert "not-a-real-key" not in out.out + out.err
    assert "not-a-real-key" not in json.dumps(auto.budget(e, s.spend))


def test_adapters_map_tool_results_back(lab):
    a = providers.Anthropic(None, "claude-opus-5-5", "sys", [])
    a.start("hi")
    a.results([("tu_1", "ok", False), ("tu_2", "bad", True)])
    assert a.messages[-1]["content"][1] == {"type": "tool_result", "tool_use_id": "tu_2", "content": "bad",
                                            "is_error": True}
    o = providers.OpenAI(None, "m", "sys", [{"name": "x", "description": "d", "input_schema": {"type": "object"}}])
    assert o.tools[0]["function"]["parameters"] == {"type": "object"}
    o.start("hi")
    o.results([("call_1", "ok", False), ("call_2", "bad", True)])
    assert o.messages[-2:] == [{"role": "tool", "tool_call_id": "call_1", "content": "ok"},
                               {"role": "tool", "tool_call_id": "call_2", "content": "Error: bad"}]
    # A nudge after a turn that ended in words: a user message, appended.
    for ad in (a, o):
        ad.say("go on")
        assert ad.messages[-1] == {"role": "user", "content": "go on"}
    r = providers.OpenAIResponses(None, "m", "sys", [])
    r.start("hi")
    r.say("go on")
    assert r.input[-1] == {"role": "user", "content": "go on"}


def test_admin_shows_the_month_and_each_players_timer():
    from wow_forever_coach import admin

    now = 1_800_000_000.0
    person = {"slug": "friend", "owner": False, "status": "active", "admitted": True, "full": None, "mcp": None,
              "upload": {}, "os": None, "version": None, "chars": 1, "public_on": False, "build": None,
              "addons": None, "stale": ["server analysis stopped: budget spent"], "error": "",
              "name_conflict": None,
              "analysis": {"chars": [{"char": "Alt-Realm", "played_since": "0 h 10", "due": False,
                                     "refreshed": False},
                                    {"char": "Main-Realm", "played_since": "10 h 05", "due": True,
                                     "refreshed": True}],
                           "refresh_after": "10 h 00", "due": True, "at": now - 7200, "by": "server",
                           "last_try": None}}
    o = {"checked_at": now, "version": "0.7.0", "answers": {"built_at": None, "error": ""}, "publisher": None,
         "exporter": None, "disk": {"bytes": 0, "capped": False}, "checks": [], "people": [person],
         "analysis": {"cost_known": True, "spent": 50.0, "cap": 50.0, "left": 0.0, "tokens": 1, "tokens_cap": None,
                      "runs": 16, "month": "2026-11"}}
    page = admin.page_body(o)
    assert "AI analysis" in page and "$50.00 of $50, $0.00 left" in page and "16 runs" in page
    assert "Main-Realm: 10 h 05 of 10 h 00 since its refresh" in page and "by the server" in page
    assert page.index("Main-Realm") < page.index("Alt-Realm")  # the due ones first
    assert 'Alt-Realm: 0 h 10 of 10 h 00 <span class="dim">never refreshed</span>' in page
    assert "server analysis stopped" in page
    o["analysis"] = {**o["analysis"], "cost_known": False, "spent": None, "cap": None, "left": None,
                     "tokens": 1234}
    assert "cost unknown, 1,234 tokens" in admin.page_body(o)
    o["analysis"] = None
    assert "AI analysis" not in admin.page_body(o)


def test_the_privacy_page_says_whether_a_provider_gets_the_data(lab):
    from wow_forever_coach import account

    on = account.privacy_page(False, lab.env("a")).decode()
    assert "with the AI provider the host configured" in on and "never Battle.net data" in on
    off = account.privacy_page(False, {}).decode()
    assert "hasn't configured an AI provider" in off
    # Review 2 of 0.7.0: a provider configured with ANALYSIS_AUTO=off never runs
    # (no MCP call starts a server run either): the page says so, not "runs it itself".
    paused = account.privacy_page(False, lab.env("a", ANALYSIS_AUTO="off")).decode()
    assert "runs the play analysis itself" not in paused and "never Battle.net data" not in paused
    assert "configured an AI provider but turned the server's own analysis off" in paused
    assert "nothing goes to it from here" in paused


# ---------------------------------------------------------------- unattended: done is the protocol's

# gpt-6.1-terra on 2026-11-21 ended its turn twice asking for "continue" in a
# new chat (the MCP prompt's own step 4). Nobody answers a server run: a
# conversation that ends its turn without its hand-in is over. No nudge.
ASKS = 'The analysis is in progress and saved on the server. Say "continue" in a new chat to pick up from the next lane.'

ADAPTER_ENVS = {
    "anthropic": {},
    "openai-chat": {"ANALYSIS_PROVIDER": "openai", "ANALYSIS_MODEL": "some-local-model", "ANALYSIS_BASE_URL": OLLAMA},
    "openai-responses": {"ANALYSIS_PROVIDER": "openai", "ANALYSIS_MODEL": "gpt-6.1-terra"},
}


def fake(kind: str, script: Script):
    return FakeAnthropic(script) if kind == "anthropic" else FakeOpenAI(script)


def asks(lane_id: str = "gold"):
    """Lanes as `lane_brain`, but `lane_id` queries once, then ends its
    turn asking to continue."""
    def lane(lid):
        if lid != lane_id:
            yield from lane_brain(lid)
            return
        yield "play_sql", {"char": CHAR, "query": "SELECT COUNT(*) AS n FROM levels"}
        yield ASKS
    return lane


def stalls(meanwhile=lambda: None):
    """A synthesis that runs `meanwhile`, then ends its turn asking to continue."""
    meanwhile()
    yield ASKS


def files(env: dict) -> dict:
    """The character's analysis, its run state and the 0.3.x file: their bytes, None when absent."""
    ps = drive.run_files(env, CHAR)
    assert [p.name for p in ps] == ["analysis.json", "drive.json", "analysis.json"]
    return {k: (p.read_bytes() if p.exists() else None) for k, p in zip(("kept", "run", "legacy"), ps, strict=True)}


@pytest.mark.parametrize("kind", ADAPTER_ENVS)
def test_a_lane_that_ends_in_words_is_missing_and_the_others_finish(lab, kind):
    e = lab.env("a", **ADAPTER_ENVS[kind])
    script = Script(lane=asks("gold"))
    client = fake(kind, script)
    s = service(e, client)
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "done" and r["why"] == "" and r["conversations"] == 11, r
    gold = next(x for x in r["lanes"] if x["lane"] == "gold")
    assert gold["status"] == "failed" and gold["calls"] == 2 and script.per["gold"] == 2  # no nudge, no restart
    assert gold["why"] == 'the model ended its turn without analysis_submit(pass="lane") for lane gold'
    assert all(x["status"] == "done" for x in r["lanes"] if x["lane"] != "gold")
    assert sorted(kept(e)) == ["sessions-online", "xp-by-level"]
    # The synthesis was told; the page and the MCP say which lane is missing, and why.
    synth = next(q for q in client.requests if conversation_of(first_message(q)) == "synthesis")
    assert "gold" in first_message(synth) and "its conversation didn't finish" in first_message(synth)
    missing = served.answer(e, CHAR, "full")["last_analysis"]["lanes"]["missing"]
    assert missing == [{"id": "gold", "title": {k: t for k, t, *_ in lanes.LANES}["gold"],
                        "why": "its conversation didn't finish: " + gold["why"]}]
    last = s.last_try(e)
    assert last["status"] == "done" and [(x["lane"], x["status"]) for x in last["runs"][0]["lanes"]
                                         if x["status"] != "done"] == [("gold", "failed")]


def first_message(req: dict) -> str:
    msgs = req.get("input") or req["messages"]
    return next(m["content"] for m in msgs if m.get("role") == "user")


@pytest.mark.parametrize("kind", ADAPTER_ENVS)
def test_a_synthesis_that_never_finishes_is_incomplete_and_the_old_text_stays(lab, kind):
    e = lab.env("a", **ADAPTER_ENVS[kind])
    # No analysis yet: an incomplete run leaves none, not its partial findings.
    r = service(e, fake(kind, Script(synthesis=stalls))).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "incomplete" and r["synthesis"]["calls"] == 1, r
    assert r["why"] == 'the model ended its turn without analysis_submit(pass="synthesis")'
    assert kept(e) == {} and set(files(e).values()) == {None}
    # A finished run publishes; the next run starts clean, not on gone findings.
    drive._WS.clear()
    forget_last_try(e)
    assert service(e, fake(kind, Script())).run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    before, shown = files(e), served.answer(e, CHAR, "full")
    assert before["kept"] and before["run"] and before["legacy"] is None
    new_facts(e)
    before, shown = files(e), served.answer(e, CHAR, "full")
    # Then one that never finishes, on new facts: what the player sees stays byte for byte.
    s = service(e, fake(kind, Script(synthesis=stalls)))
    r = s.run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "incomplete", r
    assert files(e) == before and served.answer(e, CHAR, "full") == shown
    last = s.last_try(e)
    assert last["status"] == "incomplete" and "without analysis_submit" in last["why"]
    from wow_forever_coach import admin

    assert admin.last_try_line(last).startswith("server analysis incomplete: the model ended its turn without")
    # The timer waits before trying again, as after any run that didn't finish.
    again = service(e, fake(kind, Script()), played=12 * H).run_job(e, lab.ctx(e))
    assert not again["started"] and "stopped recently" in again["skipped"]


def new_facts(env: dict) -> None:
    """The facts change, as after a new session: the last finished
    analysis' pack hash is no longer the current one."""
    state = load_state(env, CHAR)
    for r in state.get("runs") or []:
        if r.get("pack"):
            r["pack"] = "0" * 16
    statefiles.save_state(env, CHAR, state)


def test_a_rollback_never_erases_a_write_from_this_process(lab):
    """External review of 0.7.0-rc.5: a server run that didn't finish put
    back the files it found at its start, over whatever was written to the
    same character meanwhile. It was the player's own MCP session then; that
    one is refused while the server's run goes (one driver per run, below),
    so the other writer here is one that isn't a driver: the kept analysis
    saved from another thread of this process while the server's model stalls."""
    import contextvars

    e = lab.env("a")
    said: list = []

    def player():
        state = load_state(e, CHAR)
        statefiles.save_state(e, CHAR, {"schema": statefiles.SCHEMA, "char": CHAR, "findings": {}, **state,
                                        "own_mark": "written meanwhile"})
        said.append({"stored": True})

    def meanwhile():  # the server's run has stalled: the player works meanwhile
        t = threading.Thread(target=contextvars.Context().run, args=(player,))
        t.start()
        t.join()

    r = service(e, FakeAnthropic(Script(synthesis=lambda: stalls(meanwhile)))).run_job(e, lab.ctx(e))["runs"][0]
    assert said and said[0]["stored"], said
    assert load_state(e, CHAR).get("own_mark") == "written meanwhile"  # it survives the server's failed run
    assert r["status"] == "incomplete" and "not rolled back" in r["why"], r
    # Nobody else wrote: the rollback runs as before (the old text stays).
    drive._WS.clear()
    forget_last_try(e)
    before = files(e)
    r = service(e, FakeAnthropic(Script(synthesis=stalls))).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "incomplete" and "not rolled back" not in r["why"]
    assert files(e) == before


CHILD_WRITE = """
import json, os, sys
from wow_forever_coach.analysis import statefiles
env, char = json.loads(os.environ["CHILD_ENV"]), sys.argv[1]
state = statefiles.load_state(env, char)
state["child_mark"] = "the recheck's own write"
statefiles.save_state(env, char, state)
"""


def fails(meanwhile=lambda: None):
    """A synthesis that runs `meanwhile`, then the provider fails."""
    meanwhile()
    raise api_error(503, "the provider is overloaded")
    yield  # a generator, like every conversation's script


def test_a_rollback_never_erases_another_processs_write(lab):
    """Review 2 of 0.7.0: the nightly recheck runs in its own Python process
    (schedule.start_schedule), so an in-memory watcher never saw its writes
    and a failed server run put the old files back over them. The server's
    run snapshots, a real child process writes through save_state, the
    provider fails: the child's write stays and the reason says so."""
    import os
    import subprocess
    import sys

    e = lab.env("a")
    assert service(e, FakeAnthropic(Script())).run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    drive._WS.clear()
    forget_last_try(e)

    def child():
        p = subprocess.run([sys.executable, "-c", CHILD_WRITE, CHAR], env={**os.environ, "CHILD_ENV": json.dumps(e)},
                           capture_output=True, text=True, timeout=120, check=False)
        assert p.returncode == 0, p.stderr

    new_facts(e)
    r = service(e, FakeAnthropic(Script(synthesis=lambda: fails(child)))).run_job(e, lab.ctx(e))["runs"][0]
    assert load_state(e, CHAR).get("child_mark") == "the recheck's own write"
    assert r["status"] == "stopped" and "not rolled back" in r["why"], r
    # Nobody else wrote: the same failure rolls back as before.
    drive._WS.clear()
    forget_last_try(e)
    before = files(e)
    r = service(e, FakeAnthropic(Script(synthesis=fails))).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and "not rolled back" not in r["why"], r
    assert files(e) == before


def test_a_stopped_run_keeps_the_old_text_too(lab):
    e = lab.env("a")
    assert service(e, FakeAnthropic(Script())).run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    new_facts(e)
    before = files(e)
    forget_last_try(e)

    def down(lid):  # the provider fails every lane after its first call
        yield "play_sql", {"char": CHAR, "query": "SELECT COUNT(*) AS n FROM levels"}
        raise api_error(503, "the provider is overloaded")

    r = service(e, FakeAnthropic(Script(lane=down))).run_job(e, lab.ctx(e))["runs"][0]
    assert r["status"] == "stopped" and r["why"].startswith("no lane finished: the AI provider answered 503"), r
    assert r["conversations"] == 10 and "synthesis" not in r  # no synthesis on nothing
    assert files(e) == before


def test_the_unattended_wording_is_in_the_server_prompt_only(lab):
    from wow_forever_coach.mcp import prompts

    e = lab.env("a")
    ant = FakeAnthropic(Script())
    service(e, ant).run_job(e, lab.ctx(e))
    firsts = {conversation_of(first_message(q)): q for q in ant.requests}
    assert len(firsts) == 11
    for key, req in firsts.items():
        assert "unattended" in req["system"] and "no one will reply" in req["system"]
        assert "never ask a question" in req["system"].lower()
        head = first_message(req).split("\n\n", 1)[0]
        assert head == (auto.SYNTH_PROMPT if key == "synthesis"
                        else auto.LANE_PROMPT.format(lane=key, title={k: t for k, t, *_ in lanes.LANES}[key]))
    for kind in ("openai-chat", "openai-responses"):
        eo = lab.env(kind[7], **ADAPTER_ENVS[kind])
        oai = FakeOpenAI(Script())
        drive._WS.clear()
        service(eo, oai).run_job(eo, lab.ctx(eo))
        first = oai.requests[0]
        system = first.get("instructions") or first["messages"][0]["content"]
        assert system == auto.SYSTEM and first_message(first).startswith("This conversation is ")
    # The MCP client's prompt says nothing of the server's run, and nothing of stopping either
    # (2026-12-01: a run goes through every lane in one chat; test_lanes scans for it).
    mcp = prompts.analyse_messages(CHAR)[0]["content"]["text"]
    assert mcp == prompts.analyse_text(CHAR, "")
    assert "unattended" not in mcp and "no one will reply" not in mcp.lower() and "new chat" not in mcp


# ---------------------------------------------------------------- queued vs running, per person


def test_an_automatic_refresh_waiting_behind_another_is_queued_not_running(lab, monkeypatch):
    """One worker: a's automatic refresh runs, b's waits. dashboard_refresh
    tells b "queued behind another refresh (position 1)", never "running"."""
    ea, eb, ec = lab.env("a"), lab.env("b"), lab.env("c")
    s = service(ea, FakeAnthropic(Script()))
    put = []
    monkeypatch.setattr(s, "_enqueue", put.append)  # the worker is played by hand below
    ka, kb = s.key(ea), s.key(eb)
    assert s.on_rebuild(ea) is None and s.on_rebuild(eb) is None and s.on_rebuild(ec) is None
    job_a = s._next(ka)  # the worker takes a's job
    assert ka in s._running
    a = s.status(lab.ctx(ea))
    assert a["state"] == "running" and a["said"] == "the server's automatic refresh is running for you now"
    b = s.status(lab.ctx(eb))
    assert b["state"] == "queued" and b["position"] == 1
    assert "queued behind another refresh (position 1)" in b["said"] and "running" not in json.dumps(b["said"])
    assert "queued behind 2 other refreshes (position 2)" in s.status(lab.ctx(ec))["said"]
    # While the server's run of that character goes, the client isn't handed
    # the procedure to run beside it: refused, with who runs it.
    monkeypatch.setattr(auto, "_SERVICE", s)
    with drive.serving(ea, CHAR):
        no = tools.call(lab.ctx(ea), "dashboard_refresh", {})
    assert no["refused"] == "second_driver" and "do" not in no and "instructions" not in no
    assert no["why"].startswith(f"The server is running {CHAR}'s analysis itself (its automatic refresh, started ")
    # a finishes; b's job is next.
    assert s._run_job(ka, job_a)["runs"][0]["status"] == "done"
    assert s.status(lab.ctx(eb))["position"] == 1 and s.status(lab.ctx(eb))["ahead"] == 0
    s._next(kb)
    assert s.status(lab.ctx(eb))["state"] == "running" and "state" not in s.status(lab.ctx(ea))
    assert put == [ka, kb, s.key(ec)]


def test_the_auto_timer_still_starts_server_runs(lab):
    """The server's own runs stay, for players who don't refresh themselves:
    the rebuild's timer check runs the due characters on the worker."""
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()), played=12 * H)
    assert s.on_rebuild(e) is None
    drain(s)
    assert refreshed(e) == {**refreshed(e), "by": "server", "via": "auto"}
    assert s.last_try(e)["status"] == "done" and s.spend.this_month()["runs"] == 1


def drain(s: auto.Service, timeout: float = 60.0) -> None:
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with s._lock:
            if not s._queued and not s._running:
                return
        time.sleep(0.05)
    raise AssertionError("the worker never finished")


# ---------------------------------------------------------------- install-wide vs per person


def test_the_budget_is_the_install_and_yours_is_your_own(lab, monkeypatch):
    ea, eb = lab.env("a"), lab.env("b")
    s = service(ea, FakeAnthropic(Script()))
    ra = s.run_job(ea, lab.ctx(ea))["runs"][0]
    drive._WS.clear()
    s2 = service(eb, FakeAnthropic(Script()))
    s2.run_job(eb, lab.ctx(eb))
    same = s2.run_job(eb, lab.ctx(eb))["runs"][0]  # the same facts: no model called, not a run
    assert same["status"] == "unchanged" and same["calls"] == 0 and same["usd"] == 0.0
    out = s.status(lab.ctx(ea))
    b, mine = out["budget"], out["yours"]
    assert b["scope"] == "install" and "whole install" in b["said"] and b["runs"] == 2
    assert mine["scope"] == "you" and mine["said"] == "this month, your own runs only" and mine["runs"] == 1
    assert mine["spent"] == pytest.approx(ra["usd"], abs=0.01) and mine["tokens"] == ra["tokens"]
    assert b["spent"] > mine["spent"] and "note" not in mine
    assert auto.mine(eb, s.spend)["runs"] == 1
    # The split is per tenant number, never a name.
    tenants = s.spend.this_month()["tenants"]
    assert set(tenants) == {lab.acct("a"), lab.acct("b")}
    # A month recorded before the split says so instead of undercounting silently.
    d = s.spend.read()
    d["months"][auto.month()]["runs"] += 4
    auto._write_json(s.spend.path, d)
    assert "4 of the install's runs this month predate" in auto.mine(ea, s.spend)["note"]


def test_admin_labels_the_install_and_shows_each_persons_runs():
    from wow_forever_coach import admin

    now = 1_800_000_000.0
    person = {"slug": "friend", "owner": False, "status": "active", "admitted": True, "full": None, "mcp": None,
              "upload": {}, "os": None, "version": None, "chars": 1, "public_on": False, "build": None,
              "addons": None, "stale": [], "error": "", "name_conflict": None,
              "analysis": {"chars": [], "refresh_after": "10 h 00", "due": False, "at": now - 60, "by": "server",
                           "last_try": None,
                           "month": {"runs": 2, "spent": 3.1, "cost_known": True}}}
    o = {"checked_at": now, "version": "0.7.0", "answers": {"built_at": None, "error": ""}, "publisher": None,
         "exporter": None, "disk": {"bytes": 0, "capped": False}, "checks": [], "people": [person],
         "analysis": {"cost_known": True, "spent": 5.0, "cap": 50.0, "left": 45.0, "tokens": 1, "tokens_cap": None,
                      "runs": 3, "month": "2026-11"}}
    page = admin.page_body(o)
    assert "3 runs this month (2026-11), whole install" in page
    assert "2 server runs, $3.10 this month" in page


# ---------------------------------------------------------------- last refresh and last try, per person


def test_a_server_run_sets_last_refresh_and_last_try_for_its_player(lab, monkeypatch):
    """The page rebuild's timer runs the job on the worker; the player's
    next dashboard_refresh shows both, and another player's shows neither."""
    ea, eb = lab.env("a"), lab.env("b")
    s = service(ea, FakeAnthropic(Script()), played=11 * H)
    assert s.on_rebuild(ea) is None
    drain(s)
    m, lt = refreshed(ea), s.last_try(ea)
    assert m["by"] == "server" and m["via"] == "auto" and lt["by"] == "server" and lt["status"] == "done"
    monkeypatch.setattr(auto, "_SERVICE", s)
    seen = tools.call(lab.ctx(ea), "dashboard_refresh", {})["server_automatic_refresh"]
    assert seen["timer"]["last_refresh"]["by"] == "server" and seen["timer"]["last_refresh"]["at"] == m["at"]
    assert seen["timer"]["chars"][0]["last_refresh"] == m
    assert seen["last_try"]["status"] == "done" and seen["last_try"]["by"] == "server"
    other = tools.call(lab.ctx(eb), "dashboard_refresh", {})["server_automatic_refresh"]
    assert other["timer"]["last_refresh"] is None and other["last_try"] is None


def test_the_run_log_names_the_character(lab, capsys):
    e = lab.env("a")
    service(e, FakeAnthropic(Script())).run_job(e, lab.ctx(e))
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"what": "run"' in x]
    assert lines and lines[-1]["char"] == CHAR and lines[-1]["tenant"] == lab.acct("a")


# ---------------------------------------------------------------- the page's own refresh


def test_the_timers_own_run_still_says_auto(lab):
    e = lab.env("a")
    s = service(e, FakeAnthropic(Script()), played=12 * H)
    assert s.run_job(e, lab.ctx(e))["runs"][0]["status"] == "done"
    assert refreshed(e)["via"] == "auto" and s.last_try(e)["via"] == "auto"


# ---------------------------------------------------------------- one driver per run
#
# 2026-11-30, the live server. The owner's analysis was past its threshold; the
# page and the MCP notice said the server would refresh it on his credit and
# that running it from his own assistant was cheaper. He did. The timer's run
# started on the same character meanwhile, resumed the same run file (a run
# open since 28 Nov), and both drove it: his assistant saw a lane handed in
# and findings it had not proposed, he paid for the server's run, and neither
# side was told about the other.


def mid_run(meanwhile, calls: list) -> Script:
    """The scripted lanes and synthesis, with `meanwhile()` called once
    when the synthesis starts: every lane is in, the run is still the
    server's. `calls`: the tools they called."""
    def lane(lid):
        for step in lane_brain(lid):
            calls.append(step[0])
            yield step

    def synthesis():
        meanwhile()
        for step in synth_brain():
            calls.append(step[0])
            yield step

    return Script(lane=lane, synthesis=synthesis)


def test_while_the_servers_run_goes_the_players_assistant_is_refused_and_everything_says_so(lab, monkeypatch):
    import contextvars
    import threading

    e = lab.env("a", **{auto.OWNER_MARK: "1"})
    ctx = lab.ctx(e)
    seen: dict = {}
    s = service(e, None, played=16 * H)
    monkeypatch.setattr(auto, "_SERVICE", s)

    def assistant():  # an MCP request of the player's own client: its own thread and context
        seen["progress"] = tools.call(ctx, "analysis_progress", {"char": CHAR})
        seen["propose"] = tools.call(ctx, "propose_finding", {"char": CHAR,
                                                             "finding": {**FINDINGS[0], "key": "players-own"}})
        seen["refresh"] = tools.call(ctx, "dashboard_refresh", {"char": CHAR})
        seen["sql"] = tools.call(ctx, "play_sql", {"char": CHAR, "query": "SELECT COUNT(*) AS n FROM levels"})
        seen["status"] = s.freshness(e, CHAR, ctx.store)
        seen["nudge"] = s.nudge(e, ctx.store)

    def meanwhile():
        t = threading.Thread(target=contextvars.Context().run, args=(assistant,))
        t.start()
        t.join()

    calls: list = []
    s._client = FakeAnthropic(mid_run(meanwhile, calls))
    k = s.key(e)
    s._queued[k] = (e, ctx)
    out = s._run_job(k, s._next(k))  # the timer's job, as the worker runs it
    assert out["runs"][0]["status"] == "done", out
    for name in ("progress", "propose", "refresh"):
        got = seen[name]
        assert got["refused"] == "second_driver", (name, got)
        assert got["why"].startswith(f"The server is running {CHAR}'s analysis itself (its automatic refresh, started ")
        assert "UTC, now at the synthesis" in got["why"] and "wait for the server's" in got["why"]
    assert seen["sql"]["result"].startswith("n\n")  # a question of the player's own is still answered
    # What the page and the MCP read meanwhile: the server is doing it, never "run it yourself".
    st = seen["status"]
    assert (st["run"]["by"], st["run"]["via"]) == ("server", "auto") and st["run"]["at"] == "the synthesis"
    assert "The server is running one itself right now (started " in st["said"]
    assert "don't run it from the assistant" in st["said"] and "dashboard_refresh" not in st["said"]
    assert seen["nudge"] is None
    # And the run is the server's alone: its own findings, its own counts, nothing of the assistant's.
    last = load_state(e, CHAR)["runs"][-1]
    assert sorted(kept(e)) == ["sessions-online", "xp-by-level"]
    assert (last["kind"], last["findings"]["proposed"]) == ("server", len(FINDINGS))
    assert last["coverage"]["sql_calls"] == calls.count("play_sql") > 0
    assert drive.holder(e, CHAR) is None and "run" not in s.freshness(e, CHAR, ctx.store)


def test_the_timer_waits_while_the_players_assistant_drives_the_run(lab):
    from tests.analysis.test_drive import aged

    e = lab.env("a", **{auto.OWNER_MARK: "1"})
    ctx = lab.ctx(e)
    s = service(e, NoProvider(), played=16 * H)  # past the threshold: the timer would run it now
    assert s.nudge(e, ctx.store)["server_in_s"] == 0
    # Past the threshold the status says when the server starts as something the player does, never "any time now".
    assert s.freshness(e, CHAR, ctx.store)["said"].endswith(
        "Otherwise the server runs one itself after the player's next /reload or logout (it waits while an "
        "assistant runs one), on your credit.")
    # He does what the notice asks: his assistant opens the run and hands in its first lane.
    first = tools.call(ctx, "analysis_brief", {"char": CHAR})["next"]
    assert first["pass"] == "lane"
    assert tools.call(ctx, "analysis_submit", {"char": CHAR, "pass": "lane", "answer": {
        "lane": first["lane"], "read": "r", "findings": []}})["accepted"]
    why = s.run_job(e, ctx)
    assert not why["started"] and why["skipped"].startswith(
        f"your assistant is running {CHAR}'s analysis (at lane 2 of "), why
    assert why["skipped"].endswith("the server's own run waits until 60 min after its last call")
    assert s.last_try(e) == {}  # not a try: the next rebuild's check looks again, no 6 h wait
    assert s.freshness(e, CHAR, ctx.store)["run"]["by"] == "client"
    assert s.nudge(e, ctx.store) is None  # nothing to ask for: it is being done
    # The assistant never comes back (the 28 Nov run sat for two days). An hour after its last call the
    # run is nobody's: the timer's run starts, takes it over on the record, and keeps what was handed in.
    aged(e, 1.5)
    s = service(e, FakeAnthropic(Script()), played=16 * H)
    out = s.run_job(e, ctx)
    assert out["started"] and out["runs"][0]["status"] == "done", out
    run = json.loads(drive._run_path(e, CHAR).read_text())
    (r,) = run["resumed"]
    assert (r["by"], r["from"]) == ("server", "client") and r["idle_s"] >= 5400
    assert r["kept"]["lanes_done"] == 1 and r["kept"]["lanes"] == 10  # the lane handed in, kept
    # And the finished run's record says it was one: never a resumed run shown as if it were fresh.
    last = load_state(e, CHAR)["runs"][-1]
    assert last["kind"] == "server" and last["resumed"] == run["resumed"]
    assert served.answer(e, CHAR)["last_run"]["resumed"] == run["resumed"]


def test_the_server_s_lanes_read_none_of_the_client_only_arguments():
    """Review of sam-dumont/wow-mcp#481: `lane`, `run` and `missing` are a client's subagents'
    and say how to run lanes at once. The server's lane conversations are
    one lane each already: their tools are the MCP's without those
    arguments, every other byte the same, so nothing a client is told moves
    what judges a run (judge_key). Checked once against main 01ba10ea: the
    lane and synthesis requests and the judge key are the same bytes."""
    from wow_forever_coach.mcp import analysistools
    from wow_forever_coach.mcp import tools as T

    sent = {t["name"]: t for t in auto.tool_defs()}
    for name in auto.ALLOWED:
        full = T.BY_NAME[name]
        props = sent[name]["input_schema"]["properties"]
        assert not set(props) & set(analysistools.CLIENT_ONLY), name
        assert sent[name]["description"] == full.description and "subagent" not in full.description
        assert props == {k: v for k, v in full.input_schema["properties"].items()
                         if k not in analysistools.CLIENT_ONLY}, name
    assert "lane" in T.BY_NAME["analysis_submit"].input_schema["properties"]
