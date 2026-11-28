# North Star

**For:** anyone building on wow-stats, people and agents alike. **At the end:** you know what
the project is aiming at, how the pieces fit, and which order to build them in. Owner,
2026-11-28: "a self learning loop and improvements based on the player is where this project
would become more interesting".

## What we're building

A coach that thinks like an expert WoW Forever player who has watched you play. It knows the
game's rules, it knows the current meta, and it knows how *you* play, measured rather than
assumed. From those it works out advice, says how sure it is, and then checks whether the
advice worked. When it was wrong, it learns, and the next advice is better for you
specifically.

Two things make this different from a guide. A guide copies an answer that was right for
someone else on another server at another time. Forever's meta moves, and players differ, so
here the answer is *derived* every time from the rules and your play. And a guide never
finds out whether it helped. This one keeps score.

## The loop

Everything hangs off one loop:

1. **Observe.** The shipper records what happened: XP, kills, quests, deaths, sessions, gear,
   loot, prices, kill speed and damage per fight, and every change you make.
2. **Model.** The server turns those records into a picture of the game state and of you.
3. **Advise.** Code builds the options with their numbers. The AI ranks and explains them.
4. **Act.** You play, follow the advice or not.
5. **Measure.** Each piece of advice was a prediction ("this trip: about 1h40 for 52k XP"),
   so we compare it with what happened.
6. **Learn.** The error calibrates the player model (how long things take you). Crediting a
   change ("the respec helped") is a separate, stricter step, below. The next turn of the
   loop starts from there.

Most of steps 1 to 3 exist today. Steps 5 and 6 exist in a small form: `how_did_my_plan_go`
scores plan calibration and dungeon forecast error. The rest of this document is about
closing the loop for every piece of advice.

## The four inputs

Every piece of advice comes from four inputs, never from a pre-made answer (owner,
2026-11-28: "understanding the rules to generate results").

**Game rules.** XP by mob level and group size, rested XP, quest XP, regen and drinking, kill
time against mob level, drop mechanics, talent rules, skill-ups, riding costs. Today most
of these are KB records (about 216, sourced and dated), but code reads only about 20, and the
rest reach the AI through search. The target is one rules module that code and the AI both
call: each rule returns its value with its source (client table, KB record or measurement)
and the date it took effect. Forever changes are new KB records that supersede old ones by
date, so when Forever changes dungeon kill XP, every number that depends on it changes the
same day.

**The meta.** What Forever changed and when: patch notes, class changes, hotfixes, drop
table fixes. It's the input that goes stale first. It needs to stay fresh (the daily KB
refresh, landing without a false red), structured (a change names the rule or talent it
touches, not just prose), and complete for every class, since Gorin's class matters as
much as Grimble's.

**Game data.** The client tables (talents, spells, items, creatures), ForeverDB.net, the
player's own ForeverDB records, the Polestar route and prices. These are facts, not advice.

**The player.** How you actually play: solo or grouped, how often you run dungeons, how long
your sessions are, how much risk you take (deaths, the mob levels you fight), downtime, kill
speed, questing or grinding, how you make and spend gold. Today the session planner measures
some of this, the other surfaces ignore it, and the analysis rebuilds its own picture on every
run. The target is **one player profile**, computed from measurements, that every surface and
the AI read. Each field carries its sample size and confidence. Below a minimum sample it
falls back to a stated default and says so.

The profile lives at two levels. The **player** level holds what's about you and carries over
to your next character: pace against the route, risk, appetite for dungeons, session habits.
The **character** level holds what's about the class and this run: kill speed and damage by level,
talents, gear. That split is what lets Grimble's run make Gorin's plan better.

## Changes are events

The question that matters most is "did that change help?": a talent build, Shadowform, a wand,
a new zone, playing in a group. Today nothing records those changes as events. The switch to
Shadow wasn't logged at all; we inferred it from a Battle.net read. ForeverDB's quest-kill pace
comes as rolling samples with no timestamps, and it times quest objectives, not kills: Disc and
Shadow read the same there while the damage meter went from about 30 to 120. Kill speed now
comes from the combat log, one dated event per fight, when combat logging is on. Still, nothing
can honestly credit a change yet.

Every change becomes an event with a time: talents and spec, gear in the main slots, zone,
group or solo, addons. Next to them sits one before/after method that controls for what else
moved (level, zone, mob levels, group play), states its sample sizes, and is allowed to say
"can't tell yet". It's used everywhere: by the analysis, by the talent advice, by the
learning step.

## One engine, two voices

The page's next moves and the AI's analysis must never disagree about the same question. So
there's one place that builds the options (quest here, run this dungeon, buy this upgrade,
train riding, respec) and computes their numbers from rules, data and profile. Each option
cites the rule and profile fields it used. The page shows them as cards. The AI reads the
same options, ranks them, explains the trade-offs and tells the story. It doesn't recompute
them. The existing rule that the AI can't state a number the facts don't hold stays.

This is also what makes it work for smaller models and keeps it testable. The hard parts
(formulas, joins, benchmarks) are deterministic code in the semantic layer, checked by the
eval. The model reads answers and reasons about them. It doesn't rebuild the game in its head.

## The analysis: an expert's questions, not a tour of tables

The analysis asks the questions an expert asks first: where did the hours go, which levels
cost the most against the route, what is the single biggest lever and what is it worth, did
the last change help, is the dungeon worth it once group search and travel count, what did
the deaths cost. Each question has an answer computed in the semantic layer and a benchmark
(the route, the player's own median, a measured before), and each must be able to come back
"no effect" or "not enough data". A question that always finds a culprit is a bias, not
an insight.

It reads the class first. Downtime means drinking for a mage, health for a warrior, and
Spirit Tap for a shadow priest. So every interpretation goes through the class's mechanics
from the KB, never through wording baked in for one class.

## Learning without a model on the server

No model runs on the server (owner, 2026-11-18), and that stays. Learning here is
bookkeeping, not training. And it is two different things that must not be mixed up.

**Calibration** corrects an estimate from observations of the same thing. A dungeon trip
forecast at 1h40 that took 2h10 moves your trip-duration estimate. The observation and the
estimate measure the same quantity, so this is safe to learn from with enough samples.

**Credit** says an action caused a change: "the respec made you kill faster". That is much
harder. It needs observations on either side of the change that are comparable (same level
band, similar zones and mob levels, solo or group alike), that don't overlap, and timing
evidence that places them before or after. Quest-kill pace shows the trap: each save holds a rolling
window of up to nine samples per level band, so two saves around a respec share most of their
kills. Until the before/after method can show that, the answer is "can't tell yet", and
nothing gets credited.

How a prediction is kept:

- **Each issued prediction has an id**, its expected value and window, and the rule and
  profile versions it was computed with.
- **It states what counts as evidence** that the player started it and finished it (entered
  the instance, handed in the quests, bought the item). Seeing three options and taking one
  must not score all three just because XP arrived inside each window.
- **Outcomes stay distinct:** completed, skipped, interrupted, unknown. Each measured quantity
  is scored on its own as soon as its own evidence is complete. A trip whose timing is
  complete gets its duration scored even while its XP is still unknown, as the dungeon matcher
  already does (`wowstats/plan/forecast.py`, the `incomplete` status with `error_s`). The share
  that could be scored is reported per quantity.
- **Each quantity is scored once**, including after a replay or late data, under the same
  replay guarantees as the events themselves. A late XP upload fills in the XP error and
  leaves the duration sample count where it was.
- **A baseline goes with every prediction.** The default forecast (no personalization) is
  saved beside the personalized one when it's issued. Both are scored on the same outcomes,
  so we can tell whether personalization helps, and a patch that makes everything easier
  doesn't look like learning.

Then:

- **Calibration adjusts the player model** (pace factors, trip duration, group wait). Rules
  aren't touched: a rule only changes through the KB.
- **Shrink toward the defaults** while samples are small, so a few lucky runs don't move
  things. Keep minimum counts (like the 5 kills behind a drop rate). Keep the judge that
  refuses unsupported numbers.
- **Credit only through the before/after method**, never from forecast error alone.
- **Show the record.** The page can say "dungeon trips have run 20% longer than planned for
  you, so they're now planned that way", with the sample count. That's how trust is earned
  and how overfitting gets caught.

The AI in the player's own client (or the server's own analysis run, which has a budget)
reasons over this record. The learning itself is deterministic and reproducible.

## What must not break

- The guarantees in [guarantees.md](guarantees.md): placeholders, the judge, the nightly
  recheck, held advice, privacy and consent.
- Everything an AI reads goes through the semantic layer and the MCP tools, and stays within
  their size budgets.
- The eval stays green, and works with smaller models.
- One release per batch of work.
- The unattended chain: KB refresh, release, Renovate, lab.

## Where we are

| Piece | State |
|---|---|
| Observe: XP, quests, sessions, gear, loot, prices | done |
| Observe: own kills, drops, quest positions (ForeverDB) | done (0.13.4) |
| Observe: quest-kill pace by level band (ForeverDB), with history from the archive | done (0.13.5, as "kill speed") |
| Observe: kill speed and damage per fight (combat log) | merged, not released |
| Changes as events | **missing** (talents partly, through Battle.net reads) |
| Rules callable from code | **mostly missing** (about 20 of 216 read by code) |
| Talent rules from the client | merged, not released |
| One player profile | **missing** (pieces in the planner) |
| One options engine for page and AI | **missing** (two engines today) |
| Meta: dated, structured, every class | partial (dated news, thin class coverage) |
| Analysis: expert questions | **missing**: PR #382 closed unmerged after a dry run on real data (8 of 12 query shapes named columns the views lack, the lever question ran before its inputs) |
| Predictions and outcomes | partial (plans and dungeon forecasts only) |
| Learning from outcomes | partial (plan calibration only) |

## The path

Each step is useful on its own, and each one makes the next one possible.

**First, one domain end to end: dungeon trip duration.** It already has forecasts and outcome
matching. Take one trip forecast through the shared engine to the page and the MCP, record
whether the trip happened (the evidence rule above), score it once after replay, and compare
the personalized estimate with the default on that same trip. That exercises the engine, the
profile and calibration in one place, before they spread to harder questions. Its acceptance
includes a replay test: the trip ends with its XP unknown, the duration is scored exactly
once, a late XP upload fills in the XP, and the duration sample count stays at one.

Then, in order:

1. **Changes as events, and the player profile.** Record talent, gear, zone and group changes
   with their time. Build one profile (player and character levels) with confidence. Point the
   planner at it.
2. **Rules as functions.** The rules module, starting with XP per kill, dungeon kill XP (read
   from the KB's dated records), rested, regen and kill time against mob level.
3. **One options engine.** Next moves, dungeons, gear and riding build their options there,
   with the profile and rules. The page and the AI read the same list.
4. **Predictions everywhere.** Every option carries its prediction, with its id, evidence rule
   and baseline. Outcomes get matched for all of them, not only plans and dungeons.
5. **Calibration.** Forecast errors adjust the profile, with shrinkage and the record shown on
   the page. No crediting yet.
6. **Before/after as a method.** One function that refuses overlapping or incomparable
   observations and returns "can't tell yet" when the timing is unclear. Only from here does
   anything get credited to an action.
7. **The analysis on top.** The expert questions read the profile, the rules and the
   before/after method, instead of carrying their own logic in prompt text. Acceptance: each
   question runs against the real semantic views on a full history and a sparse one, a test
   checks that every column it uses exists, the final ranking consumes those results, and it
   can return "not enough data".
8. **The meta kept fresh.** Structured changes that name what they touch, class coverage for
   all nine classes, and the refresh landing cleanly every day.
9. **Generated advice per domain.** Talent builds scored from rules and profile, gear weights
   checked against measured kill speed and role, professions and gold from how the player
   actually plays.

## How we'll know it's working

- On the same scored outcomes, the personalized forecast beats the default one, per kind of
  advice and per player, with the sample count and the share of predictions that could be
  scored. Falling error alone doesn't count: it could be easier sessions or a patch.
- Advice that was followed (by the evidence rule, not by a window) paid off more often than
  not, and the page can show it.
- The page and the AI never contradict each other on the same question.
- A Forever change in the KB changes the affected numbers the same day.
- A new character (Gorin) gets a plan from day one built on what the player's last character
  taught. From Gorin's first trip, both forecasts are saved and scored, which checks the
  machinery. The claim that Grimble's history helped Gorin waits for evidence: for duration,
  the mean absolute error in minutes of both forecasts on the same trips, with the sample
  count and coverage. With too few trips the result is "inconclusive", never a win from one
  lucky run.
