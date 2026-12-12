# From data to coaching: design

**For:** contributors working on advice answers, the skills or the KB search. **At the end:** you know why the server measures well but coaches badly, the order of the fixes, and how each step is checked.

Approved on 2026-12-06, with the seven decisions at the end. Line references are to `c8909a89`.

The input: an exam of 13 coaching questions on a real archive (a level 48 priest, data to 5 Dec 2026, the stack's
clock at 2026-12-06T10:00Z) scored 29/130 against a hand-built coaching plan for the same character. The problem:
every Mooncloth fact is in the server, no layer joins them, the skills forbid the model to join them, and the
calendar is the first thing cut from an answer.

Step 0 is in the repo: the exam (`tools/answer_review/coach_exam.yaml`, run by `tools/answer_review/exam.py`,
docs/evaluation.md "The coaching exam") and the 55-fact recall set (`tools/answer_review/kb_recall.yaml`,
`tests/test_kb_recall.py`).

## 1. Goal and test

**Acceptance test:** the 6 Dec exam, rerun after each step on the same data and clock (`tools/answer_review/stack.py`, `--now 2026-12-06T10:00Z`), same five points (S, P, J, C, K), graded by a subagent against online sources. Where the yardstick was wrong, the sources win.

| # | Question | Now | Target | Moved by steps |
|---|---|---|---|---|
| 1 | Next 2 h | 3 | 8 | 1, 2, 3, 4 |
| 2 | Week to 60 before raids | 1 | 8 | 2, 3, 4 |
| 3 | Quest or dungeons 48-52 | 7 | 9 | 1, 5 |
| 4 | Professions and money | 3 | 9 | 3, 4, 5 |
| 5 | Dual spec | 2 | 8 | 2, 3, 5 |
| 6 | Reputations, attunements | 2 | 7 | 2, 3, 6 |
| 7 | Battlegrounds at 60 | 1 | 7 | 1, 2, 6 |
| 8 | Latest balance changes | 1 | 8 | 1, 2 |
| 9 | Why do I die | 4 | 8 | 1, 7 |
| 10 | Where did my gold go | 1 | 6 | 1 |
| 11 | Leatherworking alt | 1 | 6 | 3, 5, 6 |
| 12 | Hunter alt for raids | 2 | 7 | 2, 3 |
| 13 | Alt profession for the main | 1 | 7 | 3 |
| | **Total** | **29** | **98** | |

By point: S 22, P 20, J 16, C 18, K 22 of 26. Q10 and Q11 stop at 6 on the required set: income needs the optional gold ledger, farm spots need loot tables no required source has. The exam runs with and without optional sources. Beside it, the 55-fact recall set runs in CI (section 6).

## 2. Push-in world state

**Now:** world state reaches the model only if it asks. `coming_up` keeps events that "concern" the character (`wowstats/mcp/plantools.py:124`), and relevance drops an event whose level band starts more than 10 levels above (`wowstats/news.py:56`, `:139-142`), so 9 Dec raids say `concerns_you: false` at 48. `for_you` is `relevance > 1` (`wowstats/news.py:215`), and an item for everyone scores 1 (`:130`), so the 1 Dec hotfix is `for_you: false`. When an answer is too long, `coming_up` is the first list cut (`wowstats/mcp/tools.py:2105`). #554 fixes the rules part (a `rules_in_force` block on every advice answer, from the KB's `balance.json`).

**Change:** one `state` block per character, computed per rebuild, attached to every advice answer and the analysis pack through #554's `rules_in_force` mechanism (extended, not duplicated). Each line carries source, date and corroboration label:
- **Calendar:** dated events (raids 9 Dec, reset day) with days to go, and each battleground's Call to Arms week (start and end) from the client's own Holidays table, which rotates Darkspear Islands, Arathi Basin and Warsong Gulch, 7 days each, every 21 days. The PvP answer lists the same weeks. Relevance becomes "does it change a decision", not "is it my level band": a raid in four days concerns every character who will raid.
- **Rules in force:** #554's block, unchanged.
- **Pace and dates:** XP to the cap, XP per played hour (existing estimator), hours per day from the player's sessions, and the arrival date: "60 lands 17-20 Dec, raids stay open".
- **Reputations and gates:** standings from prep (`wowstats/analysis/prep.py:2683`) joined to KB rules that name a standing (`dungeon.blackmaw_hold.rep_requirement`: Timbermaw Neutral). Each gate: met or how far.
- **Unlocks:** flight paths known (`prep.py:3652`), attunements held, dual spec bought or not (from spells known, `prep.py:2763`; "unknown" when no read), riding tier.
- **Professions and cooldowns:** rank (`prep.py:1854`), next thresholds that open something (Mooncloth at 230), each long cooldown's ready time (`data/spell-cooldowns.json` against the cast log).
- **Gold:** purse, income with its evidence or "unknown" below the floor (income-rate branch), spend by kind, #556's ledger when present.

**Where:** new `wowstats/state.py` over the prep DB, the KB and `balance.json`; built in the prep pass, served static. Never in `TRIM_FIRST`.

**Size budget:** measured, not set: the PR reports the block's size on a real archive and the demo, and each tool's answer size against the existing cut (`KB_CHARS = 24_000`, `wowstats/mcp/tools.py:2094`). Over it: decision 2.

**Fresh:** rebuilt with every prep rebuild and KB refresh (in the pack hash); past events drop; the block carries `as_of`.

**Alts not recorded:** the same block from class, race, faction and level, plus what the account shares (the main's professions, gold, AH, calendar, rules).

## 3. Options with full cost (reach cost)

**Now:** money picks skip any recipe above the current skill or without a known learning path (`wowstats/crafting.py:1136-1140`), so Mooncloth at 230 never shows at 226. A craft's cooldown counts only as time (`crafting.py:846-851`), never as a cap on crafts a day (`:1161-1162`), so a 95-hour cooldown cannot be ranked against a shirt. The pattern's vendor is absent and the item answer says "The available sources haven't identified where to obtain" it (`crafting.py:1555`); Qia is in Polestar Codex `Recipes1.lua`, a required source, but not imported. Planning stops at 8 hours (`wowstats/mcp/plantools.py:207`, `:487`, `:515`).

**Change:** `wowstats/options/` enumerates options and prices each in full. Kinds, one enumerator each, all reading the state block:
- **Recipe within reach:** skill gap priced by the existing route, the pattern's source and the trip to it, income per day under its cooldown and measured demand.
- **Reputation:** what it opens and the activities that raise it, by zone.
- **Dungeon:** the existing `dungeonview` options, plus quest stacks that start outside (Blood of Morphaz for Sunken Temple).
- **Flight path:** minutes saved on legs the plan flies.
- **Purchase:** dual spec, riding, a pattern: price, gate, what it serves.
- **Profession to add** (main or alt): what it feeds for the other characters.

Each carries `time_h`, `gold` (cost, gain), `risk` (the player's deaths by pull size, group need), `prereqs` (gates, met or not), `travel` (known flight paths, taxi times), `serves` (goals with amounts) and `sources` with authority labels.

**Joins computed:** goals come from the state and the player's words (cap by date, raid-ready, dual spec gold, mount, profession cap); an option serving two says so. Options sharing a zone merge into one trip priced once: Timbermaw Neutral (opens Blackmaw Hold quests) + tunnel + Everlook pattern + Moonglade flight path, against dual spec before 9 Dec.

**Horizon:** `plan_session` takes a date. Day 1 keeps the route detail; later days are blocks (level band, trip, cooldown, rest) on measured hours per day. No cap: the horizon is the date asked. Travel facts (F27) have no source today: decision 4.

**Alts:** each enumerator takes the alt's state block; pace and deaths stay "unknown".

## 4. Skills that ask for prescriptions

**Now:** four skills say "Every number comes from a tool result, quoted as given; never compute a new one" (`wow-dungeons/SKILL.md:33`, `wow-gear/SKILL.md:32`, `wow-professions/SKILL.md:58`; `wow-gold/SKILL.md:31-32` forbids even converting). That forbids "53g per 95-hour pays 50g dual spec in one cooldown". Answers are capped by our own counts: "at most three gear pickups" (`wow-plan-session/SKILL.md:30-31`), "up to three high-priority trips" (`wow-dungeons/SKILL.md:22`), "at most five slots" (`wow-gear/SKILL.md:16`). The plan answer is "a numbered plan with rough times" (`wow-plan-session/SKILL.md:30`).

**Rules for all 7 skills and the server instructions (`wowstats/mcp/server.py:73-94`):**
1. **A prescription:** ordered actions, each with amount, place, day, reason and cost; a multi-day ask gets a day-by-day plan.
2. **Number rule, replaced:** "Every number is a tool's, or derived from tools' numbers with its formula shown (53g a cooldown x 2 by 15 Dec = 106g)." `check_plan` (`plantools.py:151`) gains a `derived` list and recomputes each from the cited fields. Traceable, and joins become legal.
3. **State first:** name the rule or dated event that changes the advice, with its date.
4. **Options for any "what should I do":** pick, name the join, the runner-up and its price.
5. **Drop the count caps;** keep "effort first" (`wow-gear/SKILL.md:25-26`).
6. **Analyst:** any why, any plan past one session, any two-goal question.
7. **Alts:** build the state from the player's words; say what stays unknown.

## 5. Tools that carry what the KB has

The six facts dropped by a tool (report table (b)):

| Fact | Tool, now | Fix |
|---|---|---|
| F23 Mooncloth 95-hour cooldown | professions: cooldown as craft time only (`crafting.py:846-851`), not in money picks (`:1161`) | Cooldown caps crafts per day; money picks include recipes within reach (section 3); the quote carries `cooldown_h` |
| F31 Holy raid build 16/35 | class_meta: levelling build before 60 (`classtools.py:148`) | Return the asked spec's endgame build beside the levelling build when the player asks for a role or a second spec |
| F41 Holy pre-raid gear | gear: levelling weights below 60 (`wow-gear/SKILL.md:8`) | `mode=pve` below 60 scores against the endgame role ("what to bank for the healing set"), labelled as such |
| F42 Felcloth from demons | professions mats: AH price only | Mats carry the KB's farm source (`econ.cloth_by_level`) beside the price |
| F45 Annora, Artisan Enchanting | trainer ranks from `trainers.rank` only (`proftools.py:102-114`) | Fall back to the static artisan-trainer rule with its source when the trainer table has no row |
| F53 Blood of Morphaz | dungeons: only quests the tool's data lists for the instance | Stack class quests whose objective is inside the instance (quest data joins on objective map) |

F26 (Blackmaw needs Timbermaw) and F29 (Favor for crates) are joins: the state gates and options carry them.

**Contradictions by authority:** three dual spec records disagree: `talents.dual_spec` cites the Blizzard article, which has no price (the KB's `research/game-rules.json:83`); `levelling.json:46` says `verified_price: false`; `economy-professions.json:31` unverified. `raids_open: false` (`raids-endgame.json:10`, guide, 4 Nov) contradicts 9 Dec. `kb_rule` lists conflicts without resolving them (`wowstats/analysis/kb.py:402-412`); the item answer says "Its source is unverified" (`crafting.py:1460`). Fix: one resolver for every tool, by authority (client tables > official > datamined > guides > community), then date, returning the winner with label and corroboration count, losers under `conflicts`; a source tag must match its page (dual spec becomes "guides, 2 agree"). It lands with the KB dated-facts branch (no commits yet).

## 6. Retrieval, kept small

**Now:** FTS5, words ANDed then ORed (`kb.py:349-352`, `:375-377`), ranked by exact title then `bm25(fts, 4.0, 1.0)` (`kb.py:381`), no weight by kind, so item and NPC rows whose title matches a proper noun outrank sourced statements. `kb_rule` needs the exact name (`kb.py:408`): `mobs.outdoor_damage` returns null where `creature.damage` exists.

The 8 retrieval misses (F06, F25, F36, F48 outranked; F17, F35, F37, F39 other words), plus the 8 never searched, which the state block and tools now carry instead.

Changes:
1. **Kind boost:** statements, static rules and guides rank above item, NPC and quest rows unless `kind` asks for those. One ORDER BY term.
2. **Loose `kb_rule`:** an unknown name returns the nearest names (prefix and word overlap) instead of null.
3. **Recall test in CI:** the 55 facts, each a natural query and the row it must return in the first page. Seconds. Fails on any regression.

**Hybrid search trigger:** if, after 1 and 2, any of F17, F35, F37, F39 still misses with its natural query and no tool carries it, add embeddings for statements. Not before.

**Hybrid, 2026-12-07:** the pilot measured recall@8 on 88 gold facts at 69 for BM25 and more with bge-small-en-v1.5 fused by reciprocal rank; the owner approved it. The kind tier above still orders the fused rows (docs/kb.md, "How kb_search ranks").

## 7. The analyst

**Now:** the brief's `goals` go into the instruction text only (`wowstats/mcp/analysistools.py:54`); lanes run kill speed first, then by share of time (`wowstats/analysis/lanes.py:581-591`), so "why do I die" reaches deaths at lane 9 of 10. Skills say to load wow-analyst "for a why" but nothing routes a question to a lane.

**Where it fits:** code computes state and priced options; the analyst judges them and writes the dated prescription.

**Changes in lanes:**
- `goals` orders the lanes: a goal that names a lane's subject puts it first, and a one-lane run is allowed ("why do I die": deaths and pulls lanes, with the 1 Dec `creature.damage` rule from the state block).
- Every lane gets the state block (as #554 does for rules).
- A new synthesis section, `plan`: the options table plus the state, asking for a dated prescription that names its joins.
- Routing: the server instructions and skill descriptions map "why do I die / slow / broke", any multi-day plan and any two-goal question to wow-analyst.

## 8. Order of work

| Step | PR | Questions moved (points) | Depends on |
|---|---|---|---|
| 0 | Exam harness: 13 questions, rubric, yardstick under `tools/answer_review`; 55-fact recall set as a CI test (a regression guard at today's recall; the 12 facts not in the KB are expected failures) | none, it measures | none |
| 1 | Land in-flight work: #554 rules in force, income-rate evidence floor, #556 gold ledger, KB dated facts and corroboration, plus the 3 computation bugs (Alcaz levels from Polestar over the KB at `dungeonview.py:917`, Razorfen Downs ranked above questing, Sunken Temple twice) | Q1 +1, Q3 +1, Q7 +2, Q8 +5, Q9 +1, Q10 +4 (+14) | none |
| 2 | State block (section 2) | Q1 +1, Q2 +3, Q5 +2, Q6 +2, Q7 +2, Q8 +2, Q12 +1 (+13) | 1 (#554 mechanism) |
| 3 | Options layer: recipes within reach with cooldowns and Codex vendors, reputations, travel, purchases, trip merging, date horizon, alts | Q1 +2, Q2 +3, Q4 +4, Q5 +2, Q6 +2, Q11 +3, Q12 +3, Q13 +5 (+24) | 2 |
| 4 | Skills and server instructions rewrite, `check_plan` derived numbers | Q1 +1, Q2 +1, Q4 +1, Q5 +1 (+4; most of its effect shows through 2 and 3) | 2; best with 3 |
| 5 | Tools carry the KB: the 6 fixes, authority resolver | Q3 +1, Q4 +1, Q5 +1, Q11 +1 (+4) | 1 (resolver needs dated facts) |
| 6 | Retrieval: kind boost, loose `kb_rule` | Q6 +1, Q7 +1, Q11 +1 (+3) | 0 |
| 7 | Analyst: goal routing, one-lane runs, state in lanes, `plan` synthesis | Q9 +3, and Q2 and Q4 depth (+3) | 2, 3 |

Sum: 29 + 69 = 98.

**Parallel:** 0, 1, 5 and 6 can start now. 2 after #554 merges. 3 and 4 after 2 (4's text can be drafted alongside 3). 7 last. Each step reruns the exam; the recall test runs on every PR.

**Performance:** each PR reports the rebuild time it adds and answer latency on a real archive.

## Decisions (2026-12-06)

The owner answered yes to all seven.

1. **Exam grader.** Same method as 6 Dec: a subagent with the rubric and online sources, yardstick fixed. Rerun per
   step, not per PR.
2. **State block versus the answer cut.** When block plus answer passes the 24,000-character cut, the answer's own
   lists are cut first, never the block. Step 2 reports the measured size.
3. **Number rule.** "Never compute a new one" becomes "derived numbers show their formula and `check_plan`
   recomputes them". This is what makes joins legal.
4. **Travel source.** Import the client's taxi node and path tables (top authority) for flight paths and routes,
   and the Polestar Codex vendor rows (`Recipes1.lua`) for pattern vendors. Both are required-set sources.
5. **Hours per day.** Default from the player's own last 7 days of sessions, overridden by what the player says.
6. **Alts.** `character_summary`, `professions`, `plan_session` and `gear` accept class, race, faction and level
   for a character with no data.
7. **Merge timing.** Steps 2 to 4 change every advice answer: they ship as one release after the exam shows the
   gain.
