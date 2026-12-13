"""Which model answers the KB bot's passes: the one seam every pass gets its client from.

    KB_MODEL_PROVIDER=anthropic   # default: the Anthropic API (the workflow's OIDC federation)
    KB_MODEL_PROVIDER=claude-cli  # `claude -p`, locally, on a Claude subscription

`claude-cli` is for a local run outside the workflow: each call shells out
to `claude -p --output-format json` with the pass's system prompt and, for a constrained call, its JSON
schema (`--json-schema`), no tools, no MCP server, no session kept. The answer comes back in the shape the
passes read from the API (stop_reason, usage, content), so it goes through the same parsing, vet and gates.
It costs no API money: the meter counts it at $0 and says "subscription".

    KB_MODEL_PROVIDER=openai      # OpenAI's Responses API (gpt-6.2-sol), GitHub OIDC through OpenAI's federation

`anthropic` falls back to `openai` by itself when Anthropic refuses for money (is_billing_error: a 402
billing_error, a 429 whose error_code is enforced_spend_limit_reached, a 400 saying the credit balance is too
low), never on a plain 429 rate limit, a 529 or a 5xx, which the SDK keeps retrying. The rest of the run stays
on OpenAI. The OpenAI client trades the job's GitHub ID token (audience https://api.openai.com/v1, written by
tools/kb/oidc-mint.sh to OPENAI_IDENTITY_TOKEN_FILE, default $RUNNER_TEMP/openai-oidc) for a short-lived one
through OpenAI's Workload Identity Provider (OPENAI_WIF_PROVIDER_ID, OPENAI_WIF_SERVICE_ACCOUNT_ID). Without
them the fallback is skipped, said once, and the billing error stands. The answer goes through the same
parsing, vet and gates; its cost is counted at OpenAI's prices (refresh.PRICES).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

PROVIDERS = ("anthropic", "openai", "claude-cli")
OPENAI_MODEL = "gpt-6.2-sol"
OPENAI_AUDIENCE = "https://api.openai.com/v1"
BILLING_CODES = ("enforced_spend_limit_reached",)
CREDIT_WORDS = ("credit balance", "billing", "spend limit", "purchase credits")
# OpenAI's max_output_tokens counts the reasoning tokens with the answer: at "high" the reasoning alone used a
# whole 16,000-token call (13 Dec 2026, a 12,440-token dungeons guide page: status incomplete, no answer). The
# call gets the answer's budget again for its reasoning. The meter's worst case counts it (refresh.Meter).
OPENAI_OUTPUT_FACTOR = 2


def openai_output_cap(max_tokens: int | None) -> int | None:
    """max_output_tokens for a call asked for `max_tokens` of answer: room for the reasoning on top. OpenAI's
    floor is 16 (the schema check asks for 1)."""
    return max(max_tokens * OPENAI_OUTPUT_FACTOR, 16) if max_tokens else max_tokens


def name() -> str:
    p = (os.environ.get("KB_MODEL_PROVIDER") or "anthropic").strip()
    if p not in PROVIDERS:
        raise SystemExit(f"KB_MODEL_PROVIDER={p!r}: one of {', '.join(PROVIDERS)}")
    return p


def client():
    """The client the passes call `messages.create` on."""
    p = name()
    if p == "claude-cli":
        return ClaudeCLI()
    if p == "openai":
        if missing := openai_missing():
            raise SystemExit(f"KB_MODEL_PROVIDER=openai but the OpenAI federation isn't set: {', '.join(missing)}")
        return OpenAIResponses()
    import anthropic

    return Fallback(anthropic.Anthropic())


def is_billing_error(e: Exception) -> bool:
    """Anthropic refused for money: out of credit, a billing problem, the spend limit reached. Not a rate
    limit or an overload (the SDK retries those, and they pass)."""
    status = getattr(e, "status_code", None)
    if status is None:
        return False
    body = getattr(e, "body", None)
    err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    kind = err.get("type") or getattr(e, "type", None)
    code = (err.get("details") or {}).get("error_code") if isinstance(err.get("details"), dict) else None
    text = str(err.get("message") or getattr(e, "message", "") or "").lower()
    if status == 402 or kind == "billing_error":
        return True
    if status == 429:
        return code in BILLING_CODES
    if status in (400, 403):
        return any(w in text for w in CREDIT_WORDS)
    return False


def openai_token_file() -> str:
    return os.environ.get("OPENAI_IDENTITY_TOKEN_FILE") or (
        str(Path(os.environ["RUNNER_TEMP"]) / "openai-oidc") if os.environ.get("RUNNER_TEMP") else "")


def openai_missing() -> list[str]:
    """What the OpenAI federation lacks here; [] when it is set."""
    out = [k for k in ("OPENAI_WIF_PROVIDER_ID", "OPENAI_WIF_SERVICE_ACCOUNT_ID") if not os.environ.get(k)]
    if not openai_token_file():
        out.append("OPENAI_IDENTITY_TOKEN_FILE")
    return out


def summary_line(text: str) -> None:
    """One line in the log and in the job summary, when there is one."""
    print(text, file=sys.stderr)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n\n")


class Fallback:
    """Anthropic first; on a billing refusal, OpenAI for this call and every later one of the run."""

    subscription = False

    def __init__(self, primary, secondary=None):
        self.primary, self.secondary, self.switched, self.told = primary, secondary, False, False
        self.messages = SimpleNamespace(create=self.create)

    @property
    def provider(self) -> str:
        return "openai" if self.switched else "anthropic"

    def create(self, **kw):
        if self.switched:
            return self.secondary.messages.create(**kw)
        try:
            return self.primary.messages.create(**kw)
        except Exception as e:
            if not is_billing_error(e):
                raise
            if missing := openai_missing():
                if not self.told:
                    summary_line(f"Anthropic refused for billing ({getattr(e, 'status_code', '?')}); no OpenAI "
                                 f"fallback: {', '.join(missing)} not set.")
                    self.told = True
                raise
            self.secondary = self.secondary or OpenAIResponses()
            self.switched = True
            summary_line(f"Anthropic refused for billing ({getattr(e, 'status_code', '?')}); this pass and the "
                         f"rest of the run are answered by OpenAI {OPENAI_MODEL}.")
            return self.secondary.messages.create(**kw)


class OpenAIResponses:
    """`messages.create` through OpenAI's Responses API: the same system prompt, user text and JSON schema
    (strict), the answer handed back in the Anthropic response's shape."""

    subscription = False
    provider = "openai"

    def __init__(self, sdk=None, model: str = OPENAI_MODEL):
        self.sdk, self.model = sdk, model
        self.messages = SimpleNamespace(create=self.create)

    def _client(self):
        if self.sdk is None:
            import openai

            path = openai_token_file()

            def get_token() -> str:
                # Read again at each exchange: tools/kb/with-oidc.sh writes a fresh one every few minutes.
                token = Path(path).read_text(encoding="utf-8").strip()
                if not token:
                    raise RuntimeError("the GitHub ID token file for OpenAI is empty")
                return token

            # Every credential handed over: a stray OPENAI_API_KEY is never used.
            self.sdk = openai.OpenAI(workload_identity={
                "identity_provider_id": os.environ["OPENAI_WIF_PROVIDER_ID"],
                "service_account_id": os.environ["OPENAI_WIF_SERVICE_ACCOUNT_ID"],
                "provider": {"token_type": "jwt", "get_token": get_token}}, timeout=900, max_retries=2)
        return self.sdk

    def create(self, *, system: str, messages: list[dict], output_config: dict | None = None,
               max_tokens: int | None = None, **_):
        fmt = (output_config or {}).get("format") or {}
        text_cfg = ({"format": {"type": "json_schema", "name": "answer", "schema": fmt["schema"], "strict": True}}
                    if fmt.get("type") == "json_schema" else None)
        prompt = "\n\n".join(_text(m["content"]) for m in messages if m.get("role") == "user")
        r = self._client().responses.create(
            model=self.model, instructions=system,
            input=[{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
            reasoning={"effort": (output_config or {}).get("effort") or "high"},
            **({"text": text_cfg} if text_cfg else {}),
            max_output_tokens=openai_output_cap(max_tokens), store=False)
        u = r.usage  # output_tokens includes the reasoning tokens, billed as output
        cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
        usage = {"input_tokens": (u.input_tokens or 0) - cached, "cache_read_input_tokens": cached,
                 "cache_creation_input_tokens": 0, "output_tokens": u.output_tokens or 0}
        texts, refused = [], False
        for item in r.output or []:
            if getattr(item, "type", "") != "message":
                continue
            for c in item.content:
                if c.type == "output_text":
                    texts.append(c.text)
                elif c.type == "refusal":
                    refused = True
        if r.status == "incomplete":
            why = getattr(getattr(r, "incomplete_details", None), "reason", None)
            stop = "max_tokens" if why == "max_output_tokens" else "refusal"
        else:
            stop = "refusal" if refused else "end_turn"
        return SimpleNamespace(stop_reason=stop, usage=usage, model=self.model,
                               content=[SimpleNamespace(type="text", text="".join(texts))] if texts else [])


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n\n".join(b.get("text", "") for b in content if isinstance(b, dict))


class ClaudeCLI:
    """`messages.create` through `claude -p`. Subscription-billed: `subscription` tells the meter it is $0."""

    subscription = True
    provider = "claude-cli"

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
