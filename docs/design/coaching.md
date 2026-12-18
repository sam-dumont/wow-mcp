# Coaching design

**For:** contributors working on advice answers, the skills or the KB search.

The numbered rules the coaching code follows. Code cites them by section, step and decision.

## 1. Goal and test

The coaching exam: 13 questions a player at the end of levelling asks, scored on five points (S, P, J, C, K) against online sources (`tools/answer_review/coach_exam.yaml`, `tools/answer_review/exam.py`). It reruns after each step on the same data and clock. Details: [The coaching exam](../development.md#the-coaching-exam).

## 2. Push-in world state

Step 2: one `state` block per character (`wow_forever_coach/state.py`), built in the prep pass, on every advice answer and in the analysis brief, never cut. Each line has its source and date.

- Calendar: dated events with days to go, battleground weeks.
- Rules in force.
- Pace and the date the cap lands.
- Reputation gates; flight paths, attunements, dual spec and riding held.
- Professions, next thresholds, cooldown ready times.
- Gold: purse, income or "unknown", spend by kind.

**Alts not recorded:** the same block from class, race, faction and level, plus what the account shares.

## 3. Options with full cost

- Step 3a: travel and pattern vendor data (decision 4).
- Step 3b: `wow_forever_coach/options/` lists what is within reach and prices each option in full: recipe, reputation, dungeon, flight path, purchase, profession to add. Each carries `time_h`, `gold`, `risk`, `prereqs`, `travel`, `serves`, `sources`. Options sharing a trip merge and are priced once.

**Horizon:** `plan_session` takes a date. Day 1 keeps route detail, later days are blocks at the player's hours per day. No cap.

**Alts:** each enumerator takes the alt's state block; pace and deaths stay "unknown".

## 4. Skills that ask for prescriptions

Step 4, for every skill and the server instructions:

1. Ordered actions, each with amount, place, day, reason and cost.
2. Every number is a tool's, or derived with its formula shown (decision 3).
3. State first: name the rule or dated event that changes the advice.
4. For "what should I do": the pick, the join, the runner-up and its price.
5. No count caps.
6. The analyst for any why, plan past one session, or two-goal question.
7. Alts: build the state from the player's words, say what stays unknown.

## 5. Tools that carry what the KB has

Step 5: tools return the KB facts they used to drop (cooldowns as a cap on crafts a day, endgame builds and gear for a second role, farm sources for mats, the artisan trainer fallback, quests that start outside a dungeon). Conflicting records resolve by authority: client tables, official, datamined, guides, community.

## 6. Retrieval, kept small

Step 6:

1. Kind boost: statements, rules and guides rank above item, NPC and quest rows.
2. Loose `kb_rule`: an unknown name returns the nearest names.
3. The 55-fact recall set runs in CI (`tools/answer_review/kb_recall.yaml`, `tests/test_kb_recall.py`).

Embeddings are fused with BM25; the kind tier still orders the result.

## 7. The analyst

Step 7: the brief's `goals` order the lanes, and a one-lane run is allowed. Every lane gets the state block. A `plan` synthesis section turns options and state into a dated prescription. Why, multi-day and two-goal questions route to wow-analyst (`wow_forever_coach/analysis/routing.py`).

## Decisions

1. **Exam grader:** a subagent with the rubric and online sources, rerun per step.
2. **State block versus the answer cut:** past the 24,000-character cut, the answer's own lists go first, never the block.
3. **Number rule:** derived numbers show their formula, and `check_plan` recomputes them.
4. **Travel source:** the client's taxi tables for flight paths, Polestar Codex vendor rows (`Recipes1.lua`) for pattern vendors.
5. **Hours per day:** the player's last 7 days of sessions, unless the player says otherwise.
6. **Alts:** `character_summary`, `professions`, `plan_session` and `gear` accept class, race, faction and level for a character with no data.
7. **Merge timing:** steps 2 to 4 ship together in one release.
