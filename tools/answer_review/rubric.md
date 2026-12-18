# Judging rubric

###  Claims and verdicts

The judge first lists the checkable claims from the answer alone, before opening any source. Each claim has
a kind:

- `player`: a fact about this character ("you died 12 times in the Wetlands"). Checked against the tool
  results only. The web cannot know it.
- `game`: a fact about Forever (a cost, a level requirement, where an item drops, what a talent does).
  Checked against sources.
- `meta`: a dated statement about the state of the game (a patch, a class change). Checked against sources,
  with the date.
- `advice`: a recommendation. Not true or false. Its premises are claims of the other kinds; the advice
  itself is scored under usefulness.

Verdict per claim, one of three, each with evidence:

```json
{"n": 4, "kind": "game", "text": "Apprentice Riding is trained at level 40 for 100g",
 "verdict": "supported | contradicted | could_not_verify",
 "tier": "forever | classic_only | kb_only | tool_result | none",
 "url": "https://...", "quote": "the exact line from the page or the result file",
 "note": "one line, e.g. which page was refused"}
```

Rules:

- `supported` and `contradicted` need a URL (or a result file path for `player` claims) and a verbatim
  quote. No quote, no verdict: it becomes `could_not_verify`.
- From memory is never evidence. A judge that "knows" something writes `could_not_verify` and says so.
- A quote verifier, an agent apart from the judges, re-opens every cited URL once and says whether the quote is
  on the page (`prompts/verifier.md`); `quotes.py` re-reads result-file quotes itself, offline. A quote that is
  not there downgrades the verdict to `could_not_verify (quote not found)`, and one nobody re-checked counts as
  `could_not_verify` too. This is the guard against a judge inventing evidence.

###  Every number appears in a tool result (deterministic, no model)

`numcheck.py` runs before the judges, per answer:

- Answer side: strip URLs and Markdown link targets (Wowhead links carry ids), strip list numbering at
  line starts, mask dates and clock times with the findings' `NOT_QUANTITY`
  (`wow_forever_coach/analysis/verify.py:197-203`), then tokenise with `check_plan`'s `NUM`
  (`wow_forever_coach/plan/write.py:14`, `numbers` `:105-106`).
- Result side: `write.numbers` over the whole text of every result file of that answer's transcript, plus
  the numbers in the question (the player's "two hours" is theirs to say).
- Output: each answer number with 40 characters of context, `traced` or `untraced`.

Why `NUM` and not the findings' `NUMBER` (`verify.py:45`): `NUMBER` skips a digit run glued to a letter, so
it reads "1h40" as 1 and misses the 40. `NUM` reads both, which is right for prose a player reads.

Known limit, said in the report: this is token matching, the same idea and the same weakness as
`check_plan` (`write.py:31-36` records how matching numbers alone let a plan through that broke the
player's constraint). A small number such as 2 or 40 almost always traces. The check is strong for XP,
gold, percentages and counts above 100, and it is a floor. The judge then classifies each `untraced`
number: computed by the model (breaks the skills' "never compute a new one"), general game knowledge (must
be cited or said as a hypothesis), or a tokeniser miss.

###  Forever is not Classic

A Classic page is weak evidence. How a judge tells what Forever changed, from the repo:

| Source in the repo | What it says |
|---|---|
| the KB's `rules.json` | 16 rules the code reads, each with source and date. `dungeon.forever_new` and `dungeon.forever_new_entrances` name Forever's own dungeons; `talents.points`, `xp.kill_formula`, `rested.accrual`, `riding.*`, `instance.entries_per_hour`, `quest_xp.share_by_levels_over`, `pvp_rewards.sources` |
| the KB's `research/<lane>.json` | nine lanes, every statement with `scope`: `forever` or `classic_fallback`. Counted today: pvp 177 forever / 10 fallback of 187; game-rules 198 / 26 of 224. Each lane also lists `contradictions` (dungeons 77, levelling 51, classes 51) and `open_questions` (raids 82, pvp 73) |
| the KB's `news.json` | weekly digests, items with `category` (patch, hotfix, class, pvp ...) and date |
| `wow_forever_coach/talent_hotfixes.py:1-14` | balance changes of client build 1.60.1.71139, with their forum source |
| the KB's `watch.json` | the client build the data was read at (`client_build.known`) |
| `docs/forever-reference.md` | Forever's own ItemSparse holds only the items Forever changed; City of Dalaran is a new dungeon |
| the KB's `sources.json` | the domain allow-list with a type and a confidence ceiling per domain |

The orchestrator builds one **Forever delta sheet** per run with a short script (about 15 kB of text): the
16 rules, each lane's contradictions and open questions by title, the `classic_fallback` statements by
title, the news items of the last weeks, the hotfix list. The judges get it with this warning on top: "This
is the product's own knowledge base. It tells you where Forever differs. It is not independent evidence
that an answer is right, because the answer was built from it."

That gives the tiers:

- `forever`: the client tables (wago.tools at a 1.60 build), foreverdb.net, an
  official Blizzard post about Forever, the client tables. Counts fully.
- `classic_only`: a Classic-era page or guide. Counts as `supported` only when the delta sheet has nothing
  on that subject, and the report shows these apart as weak. When the delta sheet has an entry on the
  subject, the verdict is `could_not_verify`.
- `kb_only`: the only support is the product's own KB record. The judge then opens the record's own
  `source_url` and checks the page says what the record says. If it does, the tier becomes that page's. If
  it does not, that is a KB finding (section 8).
- `tool_result`: for `player` claims.

###  Sites that refuse robots

Checked today with curl and a generic user agent, from this machine:

| Target | Result |
|---|---|
| `www.wowhead.com`, `nether.wowhead.com` | never fetched: Wowhead's terms (the ZAM EULA, 14 May 2025) forbid crawlers, data mining and automated access, and claim the site's data. The tools' `wowhead` links are ids for the player, not sources |
| `foreverdb.net/item/<id>`, `/quest/<id>` | 200, about 50 kB of HTML |
| `warcraft.wiki.gg` | 200 |
| `wago.tools` (client tables) | 200 |
| `www.warcrafttavern.com` | 200 |
| `www.icy-veins.com` | 403 |

An agent's web tool goes out from another network and may get other answers, so each judge starts with a
five-URL reachability probe and reports it. Fallback order for a game object: the client table row on
wago.tools for the id in the `wowhead` link (Item, ItemSparse, Spell, Creature, QuestV2 at a 1.60 build); the
foreverdb.net page for the same id; an official Blizzard post; the KB record's own source;
the repo's shipped game data (`data/forever-reference.json`, `data/gear-reference.json`,
`data/game-items.json`), which is Forever-specific but is the same data the tools read, so it catches a
misquote and not a data error; a Classic page (weak); a search snippet with its URL (weak). After that:
`could_not_verify`. `tools/kb/sweep.py:10-12` already treats 403 and 429 as "unreadable, says nothing about
the page", and the review does the same: a refused page never counts for or against a claim.

###  Usefulness, judged apart

Five items, each `yes`, `partly` or `no` with one line of reason. The first four are the brief's; they also
match the four grades every open question is held to: every number about the player traces to a tool result,
sources are said, the profile was used, and it says what it can't know.

| Item | The test |
|---|---|
| Answers the question asked | The first paragraph answers it. A tour of stats is `no` |
| Uses the player's own data | Names at least two facts about this player that change the advice. "Would another player of the same class and level get the same answer?" If yes: `no` |
| Says what it could not know | Names the missing data or the limit, and what would fill it |
| A concrete next step | What, where, what blocks it |
| Says where each claim comes from | Measured from play, Forever KB with its date, or general Classic knowledge said as a hypothesis |

Plus one free line: "what an expert Forever player would have added".

### Questions with one right answer
For an item that names a computed truth, the truth is the computed answer. An answer that leads with something
else is marked `departed_with_reason` when it says why in numbers that trace to its tool results (for example
"+40% for 3g 85s beats the free +8%"), and `departed_without_reason` otherwise. Write it as
`"truth": {"expected": "...", "led_with": "...", "mark": "matches | departed_with_reason | departed_without_reason", "why": "..."}`.
