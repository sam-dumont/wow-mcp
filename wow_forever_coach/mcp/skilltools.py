"""The skills for a client that gives the model tools only.

The server serves its skills (wow_forever_coach/mcp/skills) through the MCP Skills
extension (io.modelcontextprotocol/skills, SEP-2640) and as skill://
resources. A host that shows the model neither never passed them on, and
its model answered how-to questions without the method. The
`skills` tool hands the same files over a tool call: the list first (name
and description, so the model picks one), a skill's file only when asked.

One provider serves both ways (provider(): the server adds it, the tool reads
its catalog), so the tool's bytes are the extension's bytes, never a copy.
FastMCP's ResourcesAsTools would also reach the files, as a generic
list_resources and read_resource over every resource the server has: a
named tool scoped to the skills says what it is for in its own name and
description, which is what a model picks a tool by.
"""

from __future__ import annotations

import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

SKILLS_DIR = Path(__file__).with_name("skills")

HOW = ("Call again with `name` for a skill's SKILL.md, and with `file` for one of its other files. Load the one "
       "that matches the question before answering it, and follow it.")


@cache
def provider():
    """Only callers serving skills need the optional MCP transport package."""
    from fastmcp.skills.provider import SkillsDirectoryProvider

    return SkillsDirectoryProvider(SKILLS_DIR)


def catalog() -> dict:
    """The skills the extension serves, by name: the provider's own catalog."""

    async def load():
        return dict(await provider().load_skills())

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(load())
    with ThreadPoolExecutor(1) as pool:  # called from a loop's own thread: run it beside
        return pool.submit(asyncio.run, load()).result()


def listing(cat: dict) -> list[dict]:
    return [{"name": s.name, "description": s.description,
             **({"files": sorted(f for f in s.files if f != "SKILL.md")} if len(s.files) > 1 else {})}
            for _, s in sorted(cat.items())]


def t_skills(ctx, args: dict) -> dict:
    """The list, or one file of one skill, byte for byte the extension's."""
    cat = catalog()
    name = args.get("name")
    if not name:
        return {"skills": listing(cat), "how": HOW}
    skill = cat.get(name)
    if skill is None:  # never a guess at the nearest name: the list, to pick from
        return {"error": f"no skill named {name!r}", "skills": listing(cat), "how": HOW}
    file = args.get("file") or "SKILL.md"
    if file not in skill.files:
        return {"error": f"{name} has no file {file!r}", "files": sorted(skill.files)}
    raw = skill.files[file]
    return {"name": name, "file": file, "text": raw.decode("utf-8"),
            "sha256": hashlib.sha256(raw).hexdigest(), "files": sorted(skill.files)}
