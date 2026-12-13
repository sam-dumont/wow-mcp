"""Which model answers the KB bot's passes: the one seam every pass gets its client from.

    KB_MODEL_PROVIDER=anthropic   # default: the Anthropic API (the workflow's OIDC federation)
    KB_MODEL_PROVIDER=claude-cli  # `claude -p`, locally, on a Claude subscription

`claude-cli` is for a local run outside the workflow: each call shells out
to `claude -p --output-format json` with the pass's system prompt and, for a constrained call, its JSON
schema (`--json-schema`), no tools, no MCP server, no session kept. The answer comes back in the shape the
passes read from the API (stop_reason, usage, content), so it goes through the same parsing, vet and gates.
It costs no API money: the meter counts it at $0 and says "subscription".
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from types import SimpleNamespace

PROVIDERS = ("anthropic", "claude-cli")


def name() -> str:
    p = (os.environ.get("KB_MODEL_PROVIDER") or "anthropic").strip()
    if p not in PROVIDERS:
        raise SystemExit(f"KB_MODEL_PROVIDER={p!r}: one of {', '.join(PROVIDERS)}")
    return p


def client():
    """The client the passes call `messages.create` on."""
    if name() == "claude-cli":
        return ClaudeCLI()
    import anthropic

    return anthropic.Anthropic()


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n\n".join(b.get("text", "") for b in content if isinstance(b, dict))


class ClaudeCLI:
    """`messages.create` through `claude -p`. Subscription-billed: `subscription` tells the meter it is $0."""

    subscription = True

    def __init__(self, binary: str = "claude", run=subprocess.run, timeout: int = 1800):
        self.binary, self.run, self.timeout = binary, run, timeout
        self.messages = SimpleNamespace(create=self.create)

    def argv(self, model: str, system: str, schema: dict | None, effort: str | None) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "json", "--model", model, "--system-prompt", system,
               "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "project"]
        if effort:
            cmd += ["--effort", effort]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
        return cmd

    def create(self, *, model: str, system: str, messages: list[dict], output_config: dict | None = None,
               max_tokens: int | None = None, **_):
        fmt = (output_config or {}).get("format") or {}
        schema = fmt.get("schema") if fmt.get("type") == "json_schema" else None
        prompt = "\n\n".join(_text(m["content"]) for m in messages if m.get("role") == "user")
        # An empty folder of its own: no project settings, CLAUDE.md or memory of this repository reach it.
        with tempfile.TemporaryDirectory(prefix="kb-claude-cli-") as cwd:
            done = self.run(self.argv(model, system, schema, (output_config or {}).get("effort")), input=prompt,
                            capture_output=True, text=True, cwd=cwd, timeout=self.timeout)
        try:
            out = json.loads(done.stdout)
        except ValueError:
            raise RuntimeError(f"claude -p exited {done.returncode} without a JSON result: "
                               f"{(done.stderr or done.stdout or '').strip()[-300:]}") from None
        if out.get("is_error") or done.returncode:
            raise RuntimeError(f"claude -p failed ({out.get('subtype')}): {str(out.get('result'))[:300]}")
        u = out.get("usage") or {}
        usage = {k: u.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                             "cache_creation_input_tokens")}
        if schema is not None:
            got = out.get("structured_output")
            if got is None:  # no answer in the schema: the passes take nothing from it, as from a refusal
                return SimpleNamespace(stop_reason="refusal", usage=usage, content=[])
            body = json.dumps(got, ensure_ascii=False)
        else:
            body = out.get("result") or ""
        return SimpleNamespace(stop_reason="end_turn", usage=usage,
                               content=[SimpleNamespace(type="text", text=body)])
