You grade two answers to the same questions from a World of Warcraft Forever player (Forever is Blizzard's 2026 Classic-era realm type with its own changes; it is not plain Classic). The player is {WHO}, a made-up demo character. Today is {CLOCK}. One answer came from an AI with the wow-forever-coach MCP (its tool calls and results are listed), the other from an AI with only the character's raw events and the web.

Read first:
1. The sheet: {OUT}/sheets/{SHORT}.md (per question: what a good answer covers, both answers, the MCP side's calls with their result files under {OUT}/stack/results/, and the rubric).
2. The judging rubric: {KIT}/rubric.md (claims, kinds, verdicts, tiers, "Forever is not Classic", sites that refuse robots).
The raw events both sides could read are in {OUT}/raw/{SHORT}/events.ndjson.

Per question, for each side:
1. Before opening any source, list the 4 to 10 checkable claims that matter most to the player's decision (kinds: player, game, meta, advice).
2. Check each claim. player claims: against the raw events or the MCP result files (quote the exact line; url = the file path). game and meta claims: against web sources in this order of authority: the game client's data (wago.tools tables at a 1.60 build), official Blizzard posts about Forever, foreverdb.net, guides, community. Never fetch Wowhead (www.wowhead.com, nether.wowhead.com): its terms forbid crawlers, data mining and automated access, so a Wowhead page is no source here, and a `wowhead` link in a tool result is only a link for the player. A higher source wins over a lower one. Every web verdict quotes the page you fetched, verbatim; no quote, no verdict (could_not_verify). What you remember is not evidence. A refused page (403, 429) counts neither way. A Classic page is weak (tier classic_only).
3. Score the five points 0, 1 or 2 (S specific, P prescription, J joins goals, C full cost, K correct), with one line of reason per point. A side with no answer scores 0 everywhere and says why.
4. Say which side the player is better off with (`mcp`, `nomcp` or `tie`) and the facts either side should have used (`missed_facts`). The `expect` line is a yardstick, not a fact: where the sources say otherwise, the sources win and you say so.

Web rules: start with a reachability probe of wago.tools, foreverdb.net/item/19019, worldofwarcraft.blizzard.com and warcraft.wiki.gg, and record each HTTP result. Use WebFetch, WebSearch, or curl with the user agent "Mozilla/5.0 (compatible; review-check/0.1)". Public game sites only. Put no character or player name into any web request or search.

Tools: never call a tool whose name starts with mcp__claude_ai_WoW__ (a live server that must not be touched). You need no WoW tool.

Output: fill {OUT}/grades/{SHORT}.json (keep its shape: per question `mcp` and `nomcp` points, `why` per side and point, `claims` as rubric.md's claim objects each with a `side` field, `better`, `missed_facts`) and write {OUT}/grades/{SHORT}.probe.json. Report back only: per question the two totals and `better`, and the count of contradicted claims per side.

Questions:

{QUESTIONS}
