# Ask about your character

**For:** anyone whose AI assistant is connected to wow-stats.

## What to ask

Plain questions work. Start the first one with "With wow-stats, ..." so the assistant picks the
right tools.

<!-- generated:ai-asks -->
<!-- From wowstats/mcp/helppage.py (ASKS): edit it there, then run tools/manual/generate.py. -->

- "Plan my next 2 hours, no dungeons."
- "Which upgrade should I chase next, and where?"
- "Is another run of my last dungeon worth it?"

<!-- /generated:ai-asks -->

More: "Why was level 24 so slow?", "How much gold do I need for riding?", "How did my last plan
go?", "Analyse how I play." Also:

- **A new alt**: "I want to level a Hunter next: what should my main send it?" Race, talents,
  what your main sends, the gold to set aside.
- **Any dungeon, any level**: "What drops from Arcanist Doan in Scarlet Monastery?"
- **Grinding**: "Where do I grind fastest?" (kill-only rates, from the combat log)
- **Prices over time**: "How has the Wool Cloth price moved this week?"

A character unplayed for 7 days or more is marked stale. claude.ai has ready-made prompts in
the `+` menu, Claude Code slash commands. The full list: [MCP tools and prompts](../reference/mcp-tools.md).

A tool option refused after a server update ("alt is an object"): your client kept the old tool
list. Reconnect it ([how](connect.md#logged-out-after-a-server-update)).

## What the assistant can see

<details>
<summary>What it reads, by subject</summary>

<!-- generated:ai-groups -->
<!-- From wowstats/mcp/helppage.py (GROUPS): edit it there, then run tools/manual/generate.py. -->

- **Levels and pace**: time, XP and gold per level, against the route.
- **Sessions and zones**: each session, and per zone the time, XP, deaths and kill-only grind rate.
- **Guide steps**: time per step, skipped steps.
- **Quests**: where a quest starts, ends and is done, with map coordinates, and the reputation it may need: near you, in your log, by zone.
- **Deaths**: where, at what level, what killed you.
- **Dungeons**: your runs, which ones are worth it now, and any dungeon by name, boss by boss.
- **Gear**: what you wear, what your bags and bank hold, and every way to an upgrade.
- **Talents**: how your talents changed and when, from each source that saw it.
- **Gold**: your auction prices and their day-by-day history, and the next riding tier.
- **Professions**: what levelling a profession costs on Polestar's route, and what you can craft or buy.
- **Plans**: session plans at your pace, and how they went.
- **Analysis**: findings about how you play, their numbers re-run before they're kept.
- **People**: players your game showed you.
- **Game rules**: game facts: quests, items, NPCs, zones, rules, how to level your class or a new alt, and its meta.
- **News**: what's new on Forever this week, and what is coming.
- **How-tos**: how to answer the common questions with these tools, for an AI client that has no skills.

<!-- /generated:ai-groups -->

</details>

Your own characters, and the players your game showed you. **Battle.net data** (talents, worn
gear, guild, the WoW Token price) stays off until you turn on "Battle.net data to my AI" in
Settings. What no addon records, the tools call "not known". Whatever the assistant reads goes
to your AI provider.

Gear is scored with the same profile as your gear page: your spec's levelling bracket up to
59, PvE at 60 (ask "and for PvP?" for the battleground one). [Gear and upgrades](../players/gear.md).

Other players' names, forum posts and news come marked `untrusted`, with invisible characters
stripped, so the assistant reads them as data, never as orders.

## How numbers get checked

Most answers are computed in code and the assistant just phrases them. In the play analysis the
assistant reasons on its own, so the server checks it:

- `play_sql` runs one read-only `SELECT` on your play; `query_metric` gives named numbers with
  fixed definitions ([Semantic layer](../reference/semantic-layer.md)).
- `propose_finding` keeps a finding only if the server re-runs its query and gets the same
  numbers. The text uses placeholders (`You died {n} times.`) that the server fills in, so the
  assistant never types a measured number. "3 times" next to a query that counts 5 is refused.
- Kept findings are re-run each night you've played, and fade after three or four nights once
  they stop holding.

The check proves the numbers match the query, not that the query measures the right thing. For
a surprising finding, ask "show me the query".

## The long analysis

"Analyse how I play" walks ten lanes in one chat: kill speed first, then pulls, deaths, gear,
talents, route pace, zones and travel, dungeons against questing, sessions and rested XP, gold
and professions. A synthesis then sets the findings against each other. Results land on your
page; the screened parts on your zogzog link.

One run at a time. While your assistant drives it (last call under 60 minutes ago) the server
waits; while the server runs it, your assistant's calls are refused with who runs it and how far.

If your host turned on the server's own run, it starts after {{analysis_hours}} hours of play,
on the host's AI credit. From 5 hours before that, your page shows a card with a **Copy** button
for the prompt: run it in your own assistant and spare the host the bill.

How it works inside: [MCP and the play analysis](../mcp.md).
