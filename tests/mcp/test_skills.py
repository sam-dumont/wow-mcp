"""The skills the MCP serves (wowstats/mcp/skills, the MCP Skills extension
io.modelcontextprotocol/skills, SEP-2640): listed and fetched the way a
client that opts in gets them, readable as skill:// resources by any client,
through the login too, and written against what the server really has: every
tool, view, metric and argument a skill names exists."""

from __future__ import annotations

import asyncio
import hashlib
import re

import pytest
import yaml
from fastmcp import Client
from fastmcp.skills import SkillsClientExtension

from tests.mcp import inmem
from tests.mcp.test_server import ctx, lab, lab_env, stores  # noqa: F401 - the fixtures
from wowstats.analysis import semantic
from wowstats.mcp import server, tools

SKILLS = sorted(p.parent for p in server.SKILLS_DIR.glob("*/SKILL.md"))
# A skill is loaded whole into the model's context when it is picked. The
# Agent Skills spec (agentskills.io/specification, "Progressive disclosure")
# recommends, without requiring it: "Keep your main SKILL.md under 500 lines."
# Kept as the guard on a skill's size because it is the only outside number
# there is; the owner's to change. The longest here is 46 (2026-12-02).
MAX_LINES = 500
# What a host shows the model to pick a skill from. The same spec, `description`:
# "Must be 1-1024 characters." The longest here is 388 (2026-12-02).
MAX_DESCRIPTION = 1024
# Answer fields the skills name, besides tools, arguments, views and metrics.
FIELDS = {"line", "source", "wowhead", "may_need_rep", "untrusted", "untrusted_reference_data", "in_current_zone", "trip", "turn_in",
          "party", "next", "note", "constants", "pve", "pvp", "flb", "pawn", "level",
          # professions (farm: wowstats.farm)
          "creatures_only_in_classic_data", "not_covered", "farms", "src", "item_mats", "in_bags", "in_bank",
          "resolved",
          "gold", "unpriced", "route", "why_incomplete", "mats", "trainer_ranks", "crafted_gear", "unlock",
          "margin_after_cut_copper", "cash_for_materials_copper", "unverified_access", "matches",
          "ah_can_take", "buy_at", "count_expected", "deposit_copper", "median_unit_copper", "resale_copper",
          "sell_ah", "sell_vendor", "vendor_unit_copper", "craft_hours", "time_copper", "gold_per_hour_copper",
          "gold_per_hour_window", "time_ignored", "cash_first_step_copper", "cash_peak_copper", "cash_fit",
          "cash_short_copper", "vendor_copper", "ah_note", "ah_could_copper", "money_picks",
          "profit_per_craft_copper", "crafts_per_day", "gold_per_day_copper", "dropped_sparse", "demand_from",
          "cash_up_front_copper", "ready", "vendor", "zone", "quest", "tools", "days_at_least",
          # pagination
          "next_offset",
          # levels, talent_changes (#718)
          "over_your_pace", "vs_meta",
          # zones' two rates: questing and the kill-only one
          "grind", "questing_xp_per_hour",
          # gear, class_guide, analysis_progress
          "buy_now", "train", "cost_from", "cost_basis", "resumes", "mode_bank",
          # gear with options, one call (#709); dungeons by gear (#712)
          "worn_standing", "standing_against", "bis", "pick", "best_now", "next_within_3_levels", "favor_pattern",
          "options_left_out", "gear_score", "weapon_setups", "next_upgrades", "expected_gain_per_clear", "top_items",
          # gear's slots past its limit, in a line; an item listed whole in next_upgrades
          "detail", "detail_in",
          # the state block (wowstats.state), rules_in_force's coming, yours and live, the KB's corroboration
          "state", "calendar", "cap_lands", "in_days", "cooldowns", "coming", "yours", "live", "label",
          "conflicts",
          # what the bags and bank hold, valued (wowstats.holdings): inventory, mount_goal, professions
          "value", "value_copper", "price_from", "holdings", "sell_now", "materials", "copper_now", "held_inputs",
          "best_use", "mostly", "sometimes", "thin_market",
          # route.learn of an auction house pattern and route.runner_up (wowstats.crafting ah_pattern, _payoffs)
          "seen_day", "on_sale_now", "pays_off", "break_even_crafts", "formula", "pays_off_below_copper",
          # Merchant's Favor (wowstats.favor.buy_lines): professions, next_moves
          "favor_buy", "lines", "gold_per_favor", "crate",
          # the Favor gear plan (wowstats.favorplan.brief): professions, next_moves, plan_session
          "favor_plan", "steps", "gold_only", "free_route", "buy", "writs",
          # writs in one call, trainers with their reach (#708): professions
          "held_writs", "cheapest_set", "order", "travel", "one_continent_set", "extra_gold", "rep_range",
          "quest_chain", "status", "writs_done", "may_be_again",
          "train_next", "say", "hard", "why", "reach", "continent", "x", "y",
          # class_guide's twink part (wowstats.twink)
          "twink", "xp_lock"}


def frontmatter(path) -> dict:
    text = (path / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    return yaml.safe_load(text.split("---\n", 2)[1])


def body(path) -> str:
    return (path / "SKILL.md").read_text(encoding="utf-8").split("---\n", 2)[2]


def known_names() -> set[str]:
    specs = tools.TOOLS + (tools.MARKET,)
    names = {t.name for t in specs}
    names |= {a for t in specs for a in (t.input_schema.get("properties") or {})}
    names |= set(semantic.views())
    names |= {m["name"] for m in semantic.catalogue()["metrics"]}
    return names | FIELDS


def test_there_are_skills_and_each_is_valid():
    assert len(SKILLS) >= 6
    for p in SKILLS:
        fm = frontmatter(p)
        assert fm["name"] == p.name and re.fullmatch(r"wow-[a-z0-9-]+", p.name)
        assert 1 <= len(fm["description"]) <= MAX_DESCRIPTION, p.name
        assert (p / "SKILL.md").read_text(encoding="utf-8").count("\n") < MAX_LINES, p.name
        assert "—" not in (p / "SKILL.md").read_text(encoding="utf-8")


def test_skills_name_only_what_the_server_has():
    known = known_names()
    tool_names = {t.name for t in tools.TOOLS + (tools.MARKET,)}
    skill_names = {p.name for p in SKILLS}
    for p in SKILLS:
        text = body(p)
        ticked = set(re.findall(r"`([a-z][a-z0-9_]*)`", text))
        assert ticked <= known, f"{p.name} names {sorted(ticked - known)}"
        assert ticked & tool_names, p.name
        views = set(re.findall(r"\bper_[a-z_]+\b", text))
        assert views <= set(semantic.views()), f"{p.name}: {sorted(views - set(semantic.views()))}"
        others = set(re.findall(r"\b(wow-[a-z0-9-]+) skill\b", text))
        assert others <= skill_names, p.name


def test_skills_ask_for_prescriptions():
    """Coaching design, section 4: no skill forbids a derived number or caps
    the answer at a count of our own; each asks for the formula, the state
    first and the source's authority, and routes a why to the analyst."""
    for p in SKILLS:
        text = body(p)
        assert "never compute" not in text and "never to make a new one" not in text, p.name
        assert not re.search(r"\b(at most|up to) (three|five)\b", text), p.name
        assert "formula" in text and "`derived`" in text and "`check_plan`" in text, p.name
        assert "`state`" in text and "`rules_in_force`" in text and "`coming`" in text, p.name
        # flintstep.talents dropped the Stormstrike change its four results carried: the build's own come first.
        assert "`yours`" in text and "within 3 days" in text, p.name
        assert "authority" in text and "not in the data" in text and "every ruleset" in text, p.name
        if p.name != "wow-analyst":
            assert "wow-analyst skill" in text, p.name
    assert "formula" in server.INSTRUCTIONS and "check_plan" in server.INSTRUCTIONS
    # The MCP prompts say the same rule.
    from wowstats.mcp import prompts
    said = prompts.PHONE + " ".join(str(c) for c in prompts.COMMANDS.values())
    assert "never compute" not in said and "formula" in prompts.PHONE and "`derived`" in said
    assert not re.search(r"\b(at most|up to) (three|five)\b", said)


def test_skills_keep_the_servers_rules():
    for p in SKILLS:
        text = body(p)
        assert "never he or she" in text and "`untrusted`" in text, p.name
        assert "from a tool result" in text, p.name
        bare = re.sub(r"never he or she", "", text)
        assert not re.search(r"\b(he|she|him|his|her|hers)\b", bare, re.I), p.name
        # The web is never the first stop.
        for m in re.finditer(r"[^.\n]*\bweb\b[^.\n]*", text):
            assert re.search(r"\b(never|don't|no)\b", m.group(0), re.I), f"{p.name}: {m.group(0)}"


async def _listed(mcp):
    async with Client(mcp, extensions=[SkillsClientExtension()]) as c:
        listed = await c.list_skills()
        got = {}
        for s in listed:
            entry = (await c.get_skill_mcp(s.uri)).skill
            read = await c.read_resource(s.uri)
            got[s.uri] = (s, entry, read[0].text)
        try:
            await c.get_skill_mcp("skill://wow-nothing/SKILL.md")
            unknown = None
        except Exception as e:  # noqa: BLE001 - the protocol error, whatever FastMCP wraps it in
            unknown = e
        return got, unknown


def test_skills_list_get_and_read(ctx):  # noqa: F811
    got, unknown = asyncio.run(_listed(inmem.build(ctx)))
    assert sorted(got) == [f"skill://{p.name}/SKILL.md" for p in SKILLS]
    for uri, (listed, entry, text) in got.items():
        name = uri.split("/")[2]
        assert entry.model_dump() == listed.model_dump()
        assert listed.frontmatter.root == frontmatter(server.SKILLS_DIR / name)
        raw = text.encode("utf-8")
        assert raw == (server.SKILLS_DIR / name / "SKILL.md").read_bytes()
        files = {r.uri.rsplit("/", 1)[1]: r for r in listed.resources}
        assert set(files) == {f.name for f in (server.SKILLS_DIR / name).iterdir()}
        res = files["SKILL.md"]
        assert res.size == len(raw) and res.digest == "sha256:" + hashlib.sha256(raw).hexdigest()
    assert unknown is not None


def test_a_client_without_skills_still_works(ctx):  # noqa: F811
    async def go():
        async with Client(inmem.build(ctx)) as c:
            tools_ = await c.list_tools()
            resources = [str(r.uri) for r in await c.list_resources()]
            with pytest.raises(RuntimeError):
                await c.list_skills()
            return tools_, resources

    tools_, resources = asyncio.run(go())
    assert len(tools_) == len(tools.TOOLS)
    assert {f"skill://{p.name}/SKILL.md" for p in SKILLS} <= set(resources)


def test_a_client_with_tools_only_gets_the_skills_from_the_skills_tool(ctx):  # noqa: F811
    """A host that shows the model tools only (no skills, no resources):
    the `skills` tool lists what skills/list lists, and hands each file,
    byte for byte the one skills/list gives the digest of."""

    async def extension():
        async with Client(inmem.build(ctx), extensions=[SkillsClientExtension()]) as c:
            return {s.frontmatter.root["name"]: (s.frontmatter.root["description"],
                                                 {r.uri.rsplit("/", 1)[1]: r.digest for r in s.resources})
                    for s in await c.list_skills()}

    async def tool_only():
        async with Client(inmem.build(ctx)) as c:
            listed = (await c.call_tool("skills", {})).structured_content
            files = {}
            for s in listed["skills"]:
                for f in ["SKILL.md", *s.get("files", [])]:
                    files[s["name"], f] = (await c.call_tool("skills", {"name": s["name"], "file": f}))\
                        .structured_content
            unknown = (await c.call_tool("skills", {"name": "wow-plan"})).structured_content
            return listed, files, unknown

    want = asyncio.run(extension())
    listed, files, unknown = asyncio.run(tool_only())
    assert {s["name"]: s["description"] for s in listed["skills"]} == {n: d for n, (d, _) in want.items()}
    assert {(n, f) for n, (_, fs) in want.items() for f in fs} == set(files)
    assert ("wow-analyst", "failures.md") in files
    for (n, f), got in files.items():
        raw = got["text"].encode("utf-8")
        assert want[n][1][f] == "sha256:" + hashlib.sha256(raw).hexdigest() == "sha256:" + got["sha256"]
        assert raw == (server.SKILLS_DIR / n / f).read_bytes()
    # An unknown name is never guessed at (wow-plan is not wow-plan-session): the list again, and why.
    assert "wow-plan" in unknown["error"] and unknown["skills"] == listed["skills"] and "text" not in unknown


def test_the_skills_tool_reads_no_player_data():
    from wowstats.mcp import tools as t

    out = t.call(t.Ctx(store=None), "skills", {"name": "wow-gold"})
    assert out["text"].startswith("---\nname: wow-gold") and "source" not in out
    assert t.BY_NAME["skills"].read_only


def test_skills_through_the_login(lab):  # noqa: F811
    _, run, lg = lab
    lg.login()

    async def go():
        async with Client(run.url, auth=lg.tokens["access_token"], extensions=[SkillsClientExtension()]) as c:
            return [s.uri for s in await c.list_skills()]

    assert sorted(asyncio.run(go())) == [f"skill://{p.name}/SKILL.md" for p in SKILLS]
