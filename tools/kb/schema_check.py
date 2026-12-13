"""Before a run's model passes: does the API compile every output schema they constrain the model with?

Each schema goes out once, exactly as the pass sends it (`output_config.format`, the pass's model), with
`max_tokens` 1: the API compiles the schema's grammar before it writes a token, so a schema past its limits
fails here in seconds with the API's own message ("The compiled grammar is too large", 8 Dec 2026), not
after a dollar of calls. Token counting doesn't compile the grammar, so it can't stand in.

The meta pass (tools/kb/meta.py) isn't here: its schema goes in its system prompt and code holds the answer
to it (refresh.call, constrained=False).

It goes through the passes' provider seam (tools/kb/provider.py): on a billing refusal from Anthropic the
check moves to OpenAI like the passes do, so every run exercises the token exchange of the provider that
will answer it, and says which one did.

    uv run python tools/kb/schema_check.py      # in the run job, with the ANTHROPIC_* federation set up
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import hunt  # noqa: E402
import lifecycle  # noqa: E402
import provider  # noqa: E402
import refresh  # noqa: E402

SCHEMAS = {"refresh": refresh.SCHEMA, "reword": refresh.REWORD_SCHEMA, "hunt": hunt.SCHEMA,
           "verify": lifecycle.VERIFY_SCHEMA}


PROMPT = "Answer as the schema says."


def check(client, schemas: dict[str, dict] = SCHEMAS, model: str = refresh.MODEL) -> list[str]:
    """Why each schema the provider refuses was refused, `name: message`; [] when it compiles them all.

    `client` is the passes' own (provider.client()): on a billing refusal from Anthropic it moves to OpenAI
    as they do, so the check runs on the provider that answers this run's passes."""
    out = []
    for name, schema in schemas.items():
        try:
            client.messages.create(model=model, max_tokens=1, system=PROMPT,
                                   output_config={"format": {"type": "json_schema", "schema": schema}},
                                   messages=[{"role": "user", "content": PROMPT}])
        except Exception as e:
            if provider.is_billing_error(e):
                # Refused for billing with no fallback to take it (provider.Fallback said why): the passes
                # will meet the same refusal, and it isn't the schema's.
                print(f"::notice::Schemas not checked: refused for billing ({e.status_code}).")
                return []
            if getattr(e, "status_code", None) != 400:
                raise
            out.append(f"{name}: {getattr(e, 'message', e)}")
    return out


def answered_by(client) -> str:
    return getattr(client, "provider", "anthropic")


def main() -> int:
    client = provider.client()
    bad = check(client)
    for b in bad:
        print(f"::error::The API refuses the {b}", file=sys.stderr)
    if not bad:
        print(f"The API compiles the output schemas of {', '.join(SCHEMAS)}.")
    print(f"Schema check answered by {answered_by(client)}.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
