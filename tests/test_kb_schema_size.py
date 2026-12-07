"""Every structured-output schema the KB bot sends (tools/kb: the refresh pass, its reword call, the official
meta pass of review and watch, the hunt, the lifecycle's verify call) stays small enough for the API to compile.

The API compiles each `output_config.format` schema into a grammar. Its documented limits per request
(platform.claude.com, structured outputs, "Schema complexity limits"): 24 optional parameters, 16 parameters
with union types (anyOf or a type array), 20 strict tools; past them, an internal limit on the compiled
grammar's size with no published number, which answers 400 "The compiled grammar is too large".

That one we measured: the meta pass's schema compiled at 4,090 bytes of JSON with 91 enum values (before the
research facts, 7 Dec 2026), and was refused at 5,047 bytes with 117 (the facts' attribute and modes enums, the
watch run of 8 Dec). The bounds below sit under the refused size; the vocabulary goes in the prompt and in code
(tools/kb/researchfacts.PROPERTIES), never in an enum here."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import hunt  # noqa: E402
import lifecycle  # noqa: E402
import meta  # noqa: E402
import refresh  # noqa: E402

SCHEMAS = {"refresh": refresh.SCHEMA, "reword": refresh.REWORD_SCHEMA, "meta (review, watch)": meta.SCHEMA,
           "hunt": hunt.SCHEMA, "verify": lifecycle.VERIFY_SCHEMA}
OPTIONAL_MAX, UNION_MAX = 24, 16  # the API's documented limits
BYTES_MAX, ENUM_VALUES_MAX = 4_500, 91  # measured: compiled at 4,090 B / 91 values, refused at 5,047 B / 117


def counts(schema: dict) -> dict[str, int]:
    out = {"optional": 0, "union": 0, "enum_values": 0}

    def walk(o):
        if isinstance(o, dict):
            out["enum_values"] += len(o.get("enum") or [])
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


@pytest.mark.parametrize("name", SCHEMAS)
def test_each_schema_the_bot_sends_stays_under_the_grammar_limits(name):
    s = SCHEMAS[name]
    c = counts(s)
    size = len(json.dumps(s))
    assert c["optional"] <= OPTIONAL_MAX and c["union"] <= UNION_MAX, (name, c)
    assert size <= BYTES_MAX and c["enum_values"] <= ENUM_VALUES_MAX, (name, size, c)
