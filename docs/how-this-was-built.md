# How this was built

**For:** anyone curious how a levelling log ended up with an MCP server and signed releases.

I started levelling in WoW Forever and wanted numbers: am I slow, and where did the hours go?
[Polestar](https://github.com/fitzforge/polestar) had the route and a clock, but not my history.
wow-forever-coach is that history: time per level against the route, which dungeon is worth the trip,
what to wear next.

## Built with AI, on purpose

I wrote very little of the code by hand. That was the experiment: how far can you get building
something clean when Claude Code writes the code, often four or five agents in parallel, and
I read the plans, make the calls and play the game that produces the test data?

The work ran as small pull requests, each through the same checks before merging: about 370 in
the first six days. That count says how the work was cut, not whether it's good. What says more:

- **Review rounds.** Six in two days, fixes merged the same day. One found that a server
  refilled from backup got back 0 of 21 Recorder records; `--replay` and `--reextract` exist
  because of it.
- **One way to count.** The page said 1,188 kills and 94 quests, the MCP said 1,262 and 99, for
  the same character. Two code paths counted differently. The fix was a semantic layer: named
  metrics compiled to SQL, read by the page, the tools and the analysis alike.
- **Integration tests on made-up characters**, sent through the real upload path and read back
  through the page and the tools. Their first run caught four bugs the other tests missed.
- **Real data finds load problems.** One cache per character took a page load from 132 queries
  to 15.
- **Checked against outside numbers.** Gear scores use [ForeverDB.net](https://foreverdb.net)'s
  weights: 36,674 of 36,746 scores equal theirs. Dungeon kill XP was checked against recorded
  clears (+3% on one, −10% on two others).

## The choices that stuck

**No addon of my own.** Every addon is something a friend has to install, trust and update
after a game patch. wow-forever-coach reads addons people already run. What they don't save, it can't
know, and the page says so instead of guessing.

**Code computes, the model talks.** Every number on the page and in the AI tools comes from
code. When your assistant writes a finding, the server re-runs its query and writes the
numbers into the text itself; a number typed by the model is refused.

**Your AI, your bill.** Your assistant runs in your own account. The server's own analysis is
the host's choice, off by default, with a monthly cap.

**Polestar owns the route.** wow-forever-coach follows each Polestar release, even when it moves route
times. Gear scores are ForeverDB.net's, and every score links there.

**Each friend's data apart.** One store, one key and one site per person. Tests with two people
check that one never sees the other's names on any page, tool or built site.

**Battle.net data lives 23 days.** Blizzard's terms allow 30.

Yes, signed images and an OAuth server are a lot for levelling stats. Those are old work habits;
the rest of the code is about the game.

More: [How it works](explanation/how-it-works.md), [Architecture](development.md#architecture),
[release notes](https://github.com/sam-dumont/wow-forever-coach-mcp/releases).
