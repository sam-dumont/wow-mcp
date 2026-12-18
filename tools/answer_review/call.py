"""Answer review bridge: one MCP request to the local stack, printed as a client receives it, and logged.

  tools/answer_review/py tools/answer_review/call.py RUN_DIR AGENT instructions
  ... tools                        names, descriptions, input schemas, annotations
  ... skills | skill NAME          the server's skills (the bytes MCP serves)
  ... prompt NAME ['{"char": "..."}']
  ... call TOOL ['{"arg": "..."}']
  ... batch FILE.json              [{"tool": "...", "args": {...}}, ...] in one session
  ... note question|answer QID TEXT_OR_@FILE
  ... catalogue                    instructions, skills and tools as one Markdown page (RUN_DIR/catalogue.md)
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "wow_forever_coach" / "mcp" / "skills"
HEAD = 4000  # characters of a result kept in the transcript line; the whole result is in results/<sha16>.json


def log(run: Path, agent: str, rec: dict) -> None:
    with (run / "transcripts" / f"{agent}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "agent": agent, **rec},
                           ensure_ascii=False) + "\n")


def kept(run: Path, text: str) -> dict:
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    (run / "results" / f"{sha[:16]}.json").write_text(text, encoding="utf-8")
    return {"bytes": len(text.encode("utf-8")), "sha256": sha, "head": text[:HEAD]}


async def one(c, run: Path, agent: str, tool: str, args: dict) -> str:
    r = await c.call_tool(tool, dict(args), raise_on_error=False)
    text = "".join(getattr(x, "text", "") for x in r.content)
    log(run, agent, {"kind": "call", "tool": tool, "args": args, "is_error": bool(r.is_error), **kept(run, text)})
    return ("ERROR: " if r.is_error else "") + text


async def main(argv: list[str]) -> int:
    run, agent, cmd, *rest = argv
    run = Path(run)
    if cmd == "note":
        what, qid, text = rest
        text = Path(text[1:]).read_text(encoding="utf-8") if text.startswith("@") else text
        log(run, agent, {"kind": what, "qid": qid, "text": text})
        return 0
    if cmd == "skills":
        for p in sorted(SKILLS.glob("*/SKILL.md")):
            front = p.read_text(encoding="utf-8").split("---")[1].strip()
            print(front, "\n")
        return 0
    if cmd == "skill":
        text = (SKILLS / rest[0] / "SKILL.md").read_text(encoding="utf-8")
        log(run, agent, {"kind": "skill", "name": rest[0], "bytes": len(text)})
        print(text)
        return 0
    from fastmcp import Client

    info = json.loads((run / "stack.json").read_text(encoding="utf-8"))
    async with Client(info["mcp"]) as c:
        if cmd == "instructions":
            print(c.instructions)
        elif cmd == "catalogue":
            # What the server tells every client, in one page an answerer reads first.
            parts = ["# What this server tells a client", "## Instructions", c.instructions or "(none)", "## Skills"]
            parts += [p.read_text(encoding="utf-8").split("---")[1].strip() for p in sorted(SKILLS.glob("*/SKILL.md"))]
            parts.append("## Tools")
            for t in await c.list_tools():
                d = t.model_dump(mode="json", by_alias=True, exclude_none=True)
                parts.append(f"### {d['name']}\n\n{d.get('description', '')}\n\n```json\n"
                             + json.dumps({k: d[k] for k in ("inputSchema", "annotations") if k in d}, indent=1)
                             + "\n```")
            (run / "catalogue.md").write_text("\n\n".join(parts) + "\n", encoding="utf-8")
            print(run / "catalogue.md")
        elif cmd == "tools":
            tools = await c.list_tools()
            print(json.dumps([t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools], indent=1))
        elif cmd == "prompt":
            r = await c.get_prompt(rest[0], json.loads(rest[1]) if len(rest) > 1 else None)
            text = "\n\n".join(getattr(m.content, "text", "") for m in r.messages)
            log(run, agent, {"kind": "prompt", "name": rest[0], "bytes": len(text)})
            print(text)
        elif cmd == "call":
            print(await one(c, run, agent, rest[0], json.loads(rest[1]) if len(rest) > 1 else {}))
        elif cmd == "batch":
            for step in json.loads(Path(rest[0]).read_text(encoding="utf-8")):
                print(f"=== {step['tool']} {json.dumps(step.get('args') or {})}")
                print(await one(c, run, agent, step["tool"], step.get("args") or {}))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
