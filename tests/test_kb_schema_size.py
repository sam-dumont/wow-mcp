"""The KB bot's output schemas and the API's grammar compiler.

The API compiles each `output_config.format` schema into a grammar. Its documented limits per request
(platform.claude.com, structured outputs, "Schema complexity limits"): 24 optional parameters, 16 parameters
with union types; past them, an internal limit on the grammar's size with no published number, which answers
400 "The compiled grammar is too large". Neither the schema's bytes nor its enums predict that one: the meta
pass's schema was refused at 4,404 bytes and 82 enum values (8 Dec 2026, after sam-dumont/wow-mcp#627) where it had compiled at
4,090 and 91; what had grown was its structure (a fact object nested in each statement).

So the meta pass isn't constrained by the API any more: its schema goes in the system prompt and code holds
the answer to it (refresh.call, constrained=False; refresh.conform). The schemas still sent constrained are
checked against the API itself at the start of every run (tools/kb/schema_check.py, max_tokens 1); here, only
the documented limits and that the check covers every one of them."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import meta  # noqa: E402
import refresh  # noqa: E402
import schema_check  # noqa: E402

OPTIONAL_MAX, UNION_MAX = 24, 16  # the API's documented limits


def counts(schema: dict) -> dict[str, int]:
    out = {"optional": 0, "union": 0}

    def walk(o):
        if isinstance(o, dict):
            props = o.get("properties")
            if isinstance(props, dict):
                req = set(o.get("required") or [])
                for k, v in props.items():
                    out["optional"] += k not in req
                    out["union"] += isinstance(v, dict) and ("anyOf" in v or isinstance(v.get("type"), list))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(schema)
    return out


@pytest.mark.parametrize("name", schema_check.SCHEMAS)
def test_each_constrained_schema_is_within_the_documented_limits(name):
    c = counts(schema_check.SCHEMAS[name])
    assert c["optional"] <= OPTIONAL_MAX and c["union"] <= UNION_MAX, (name, c)


class Client:
    """A stand-in API: records each request; answers `text`, or refuses a schema it's told to."""

    def __init__(self, text="{}", refuse=()):
        self.sent, self.text, self.refuse = [], text, set(refuse)
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        import anthropic
        import httpx2 as httpx

        self.sent.append(kw)
        fmt = (kw.get("output_config") or {}).get("format")
        if fmt and json.dumps(fmt["schema"], sort_keys=True) in self.refuse:
            req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.BadRequestError("The compiled grammar is too large", response=httpx.Response(
                400, request=req), body=None)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.text)],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))


def test_the_check_sends_every_constrained_schema_once_and_names_a_refused_one():
    c = Client(refuse={json.dumps(schema_check.SCHEMAS["hunt"], sort_keys=True)})
    bad = schema_check.check(c)
    assert [kw["output_config"]["format"]["schema"] for kw in c.sent] == list(schema_check.SCHEMAS.values())
    assert all(kw["max_tokens"] == 1 for kw in c.sent)
    assert bad == ["hunt: The compiled grammar is too large"]


def test_the_meta_pass_sends_its_schema_in_the_prompt_and_code_holds_the_answer_to_it():
    def sample(s):  # a value the schema allows: an enum's first word, else the type's empty one
        if s.get("type") == "object":
            return {k: sample(v) for k, v in s["properties"].items()}
        return s["enum"][0] if "enum" in s else refresh._default(s)

    statement = sample(meta.SCHEMA["properties"]["statements"]["items"])
    answer = {"statements": [{**statement, "text": "kept", "confidence": "HIGH", "stray": 1},
                             {**statement, "confidence": "certain"}, "not an object"],
              "digest": [], "endgame": []}
    c = Client(text="Here it is:\n```json\n" + json.dumps(answer) + "\n```")
    got = refresh.call(c, refresh.Meter(1.0), "sys", meta.SCHEMA, "page", "meta", whole=True, constrained=False)
    assert "format" not in c.sent[0]["output_config"] and json.dumps(meta.SCHEMA, separators=(",", ":")) in \
        c.sent[0]["system"]
    # Its listed keys, the enum's own spelling; an item outside the schema leaves (and says why on stderr).
    assert [s["text"] for s in got["statements"]] == ["kept"] and got["statements"][0]["confidence"] == "high"
    assert "stray" not in got["statements"][0] and got["digest"] == [] and got["endgame"] == []


def test_no_json_in_the_answer_is_no_answer():
    got = refresh.call(Client(text="I can't."), refresh.Meter(1.0), "sys", meta.SCHEMA, "page", "meta",
                       whole=True, constrained=False)
    assert got == {}
