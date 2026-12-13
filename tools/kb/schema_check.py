"""Before a run's model passes: does the API compile every output schema they constrain the model with?

Each schema goes out once, exactly as the pass sends it (`output_config.format`, the pass's model), with
`max_tokens` 1: the API compiles the schema's grammar before it writes a token, so a schema past its limits
fails here in seconds with the API's own message ("The compiled grammar is too large", 8 Dec 2026), not
after a dollar of calls. Token counting doesn't compile the grammar, so it can't stand in.

The meta pass (tools/kb/meta.py) isn't here: its schema goes in its system prompt and code holds the answer
to it (refresh.call, constrained=False).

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


def check(client, schemas: dict[str, dict] = SCHEMAS, model: str = refresh.MODEL) -> list[str]:
    """Why each schema the API refuses was refused, `name: message`; [] when it compiles them all."""
    import anthropic

    out = []
    for name, schema in schemas.items():
        try:
            client.messages.create(model=model, max_tokens=1,
                                   output_config={"format": {"type": "json_schema", "schema": schema}},
                                   messages=[{"role": "user", "content": "Answer as the schema says."}])
        except anthropic.BadRequestError as e:
            if provider.is_billing_error(e):
                # Not the schema: the account. The passes fall back to OpenAI (tools/kb/provider.py).
                print(f"::notice::Schemas not checked: Anthropic refused for billing ({e.status_code}).")
                return []
            out.append(f"{name}: {getattr(e, 'message', e)}")
        except anthropic.APIStatusError as e:
            if not provider.is_billing_error(e):
                raise
            print(f"::notice::Schemas not checked: Anthropic refused for billing ({e.status_code}).")
            return []
    return out


def main() -> int:
    import anthropic

    bad = check(anthropic.Anthropic())
    for b in bad:
        print(f"::error::The API refuses the {b}", file=sys.stderr)
    if not bad:
        print(f"The API compiles the output schemas of {', '.join(SCHEMAS)}.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
