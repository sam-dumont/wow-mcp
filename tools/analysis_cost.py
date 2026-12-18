"""What one server-side analysis run costs, without spending anything.

Measures the run's fixed parts on the synthetic priest
(tests/data/analysis-events.jsonl.gz): the system prompt with the allowed
tools, and each lane's first message (the shared rules and the lane's
brief, as wow_forever_coach.mcp.auto.Runner sends it). With Anthropic
credentials configured (wow_forever_coach.mcp.auto: ANALYSIS_WIF_* or
ANALYSIS_API_KEY_FILE) it counts the system and tools with
`messages.count_tokens`, which is free; else it estimates from characters
(CHARS_PER_TOKEN) and says so. The rest of the run is a model of its turns
(LANE_TURNS and SYNTH_TURNS below: about three queries and one or two
findings a lane, then the synthesis on what the lanes handed in), one
conversation per lane and one for the synthesis, priced with auto.PRICES
and prompt caching.

    uv run --extra analysis python tools/analysis_cost.py
"""

from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHAR = "Testpriest-Fixture"
CHARS_PER_TOKEN = 3.3  # Claude 4.7 and later count about 30% more tokens than the old ~4.2 chars a token
# A lane's turns after its first message: (calls, tool result characters per call, output tokens per call).
LANE_TURNS = {"queries": (3, 1500, 400), "findings": (1.5, 900, 700), "hand_in": (1, 300, 500)}
# The synthesis: its first message (the shared rules and every lane distilled), then its calls.
SYNTH_CHARS = 12_000
SYNTH_TURNS = {"submit": (2, 1500, 4000)}
USD_EUR = 0.86  # approximate, for the report only


def fixed_part() -> tuple[dict, dict[str, int], int]:
    """The system prompt and tools as one request's head, each lane's first
    message in characters, and the shared rules' characters (the synthesis'
    first message carries them too)."""
    from wow_forever_coach.analysis import drive, prep, runner
    from wow_forever_coach.mcp import auto
    from wow_forever_coach.mcp import tools as T

    with gzip.open(ROOT / "tests" / "data" / "analysis-events.jsonl.gz") as f:
        rows = [json.loads(x) for x in f]
    prep.query = lambda store, stream, char: [dict(r) for r in rows]
    runner.other_players = lambda *a: set()
    env = {"ANALYSIS_STATE_DIR": tempfile.mkdtemp(), "KB_GAME_TABLES": "off", "VL_URL": "http://unused"}

    class Store:
        vl_url, vl_archive_url, logs_filter, stream, hot_days, account_id = ("http://unused", "", "feed:wow-*",
                                                                             "feed:wow-*", 89, 0)

    ctx = T.Ctx(store=Store(), default_char=CHAR, env=env)
    reg = tuple(T.BY_NAME[n] for n in auto.ALLOWED)
    head = {"system": auto.SYSTEM, "tools": [{"name": t.name, "description": t.description,
                                              "input_schema": t.input_schema} for t in reg],
            "messages": [{"role": "user", "content": "x"}]}
    opened = T.call(ctx, "analysis_brief", {"char": CHAR, "section": "start"}, reg)
    shared = {k: opened[k] for k in ("goals", "intro", "finding_rules", "finding_shape", "lane_answer_shape")
              if k in opened}
    lanes = {lid: len(auto.LANE_PROMPT.format(lane=lid, title=b.get("title") or lid))
             + len(json.dumps({"char": CHAR, **shared, "lane": b}, ensure_ascii=False))
             for lid, b in drive.lane_briefs(env, CHAR).items()}
    return head, lanes, len(json.dumps(shared, ensure_ascii=False))


def count_head(head: dict) -> tuple[int, str]:
    from wow_forever_coach.mcp import auto

    cfg = auto.Config.from_env(dict(os.environ))
    if cfg.provider == "anthropic" and cfg.on:
        client = cfg.make_client()
        n = client.messages.count_tokens(model=cfg.model, **head).input_tokens
        return n, f"messages.count_tokens on {cfg.model}"
    chars = len(json.dumps(head, ensure_ascii=False))
    return round(chars / CHARS_PER_TOKEN), f"estimated: {chars:,} characters / {CHARS_PER_TOKEN} (no count_tokens)"


def conversation(t: dict, head: int, first_chars: int, turns: dict) -> None:
    """One conversation added to the totals `t`: each call reads the
    conversation so far from the cache, writes what's new to it, and writes
    its own output."""
    ctx = head + round(first_chars / CHARS_PER_TOKEN)
    t["cache_write"] += ctx
    t["conversations"] += 1
    for n, chars, out in turns.values():
        for _ in range(round(n)):
            t["calls"] += 1
            t["cache_read"] += ctx
            t["long_calls"] += ctx > 100_000
            t["output"] += out
            new = round(chars / CHARS_PER_TOKEN) + out  # the tool result in, the model's turn out
            t["cache_write"] += new
            ctx += new


def model_run(head: int, lanes: dict[str, int], shared: int) -> tuple[dict, dict]:
    """Token totals for the lanes (on the lane model) and the synthesis (on
    the main model)."""
    zero = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "calls": 0, "conversations": 0,
            "long_calls": 0}
    ln, syn = dict(zero), dict(zero)
    for chars in lanes.values():
        conversation(ln, head, chars, LANE_TURNS)
    conversation(syn, head, shared + SYNTH_CHARS, SYNTH_TURNS)
    return ln, syn


def price(model: str, t: dict) -> float:
    from wow_forever_coach.mcp import auto

    i, o, w, r = auto.PRICES[model]
    base = (t["input"] * i + t["output"] * o + t["cache_write"] * w + t["cache_read"] * r) / 1e6
    if model in auto.LONG:  # the calls over 100k tokens of prompt pay the long prices: approximated by their share
        li, lo, lw, lr = auto.LONG[model][1]
        share = t["long_calls"] / t["calls"]
        base = base * (1 - share) + share * (t["output"] * lo + t["cache_write"] * lw + t["cache_read"] * lr) / 1e6
    return base


def main() -> int:
    head, lanes, shared = fixed_part()
    n, how = count_head(head)
    ln, syn = model_run(n, lanes, shared)
    print(f"system and tools: {n:,} tokens ({how})")
    print(f"lane first messages: {min(lanes.values()):,} to {max(lanes.values()):,} characters, {len(lanes)} lanes")
    for what, t in (("lanes", ln), ("synthesis", syn)):
        print(f"modelled {what}: {t['calls']} calls, {t['conversations']} conversations, "
              f"{t['cache_read']:,} cache reads, {t['cache_write']:,} cache writes, {t['output']:,} output tokens")
    for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"):
        usd = price(model, ln) + price(model, syn)
        print(f"{model}: ${usd:.2f} a run (about EUR {usd * USD_EUR:.2f}); "
              f"$50 a month buys about {int(50 // usd)} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
