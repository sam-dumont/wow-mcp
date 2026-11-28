# North Star

**For:** anyone building on wow-stats, people and agents alike. **At the end:** you know what
the project is aiming at, who does what between the code and the model, and which order to
build in. Owner, 2026-11-28: "a self learning loop and improvements based on the player is
where this project would become more interesting".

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

The test is an open question. "Seeing my playstyle and how I progress, which class should I
choose for an alt" and "I am on a PvE server but want to do some PvP, advice" have no tool
written for them and never will. A coach that repeats prepared sentences can't answer them.
One that reasons over clean data can (owner, 2026-11-28: "for that only a creative analyst
can win").

## Who does what

Owner, 2026-11-28: "deterministic things when it is deterministic (BiS, talent tree more or
less, numbers and compute) and MODEL with GOOD formatted input for the creative analyst".

**Code computes.** Anything with one right answer given the data: XP rates, times, prices,
drop rates, forecast errors, best in slot for a spec, which talent builds are legal and what
each point does. Same input, same output, covered by tests and the eval.

**The model judges.** Anything that depends on what the player wants, or on weighing things
that share no unit: what to do tonight, the ring or the mount, which class for an alt,
whether the respec was worth it for the way you play. The model runs in the player's own
client, reads what the code computed, and does the thinking. It may propose options the code
never listed and ask the code to price them.

**The page shows both and says which is which.** Computed parts are always current. Parts a
model wrote (findings, nudges) carry their date and who wrote them. They're refreshed after
15 hours of play on the lab (`ANALYSIS_STALE_PLAYED_HOURS`, 10 by default) or when the
player asks, and once the player has played since, the page says they may be out of date.

One rule stays where it is: the model never states a number about the player that a tool
didn't give it. That rule is about numbers. Today it also decides the choices, the order and
the wording: the tools return finished sentences, the skills say to repeat them, the ranking
is a table of hand-set weights (`wowstats/insights.py`), and a wish typed by the player goes
through six patterns (`wowstats/plan/estimate.py`). Two players with the same class, level,
gear, gold and quest log get the same next moves and the same gear advice. That part goes.

## The loop

Everything hangs off one loop:

1. **Observe.** The shipper records what happened: XP, kills, quests, deaths, sessions, gear,
   loot, prices, fights, and every change you make.
2. **Model.** The server turns those records into a picture of the game state and of you.
3. **Advise.** Code computes the options it knows and prices any option it's asked about. The
   model proposes, weighs and explains.
4. **Act.** You play, follow the advice or not.
5. **Measure.** Each piece of advice was a prediction ("this trip: about 1h40 for 52k XP"),
   so we compare it with what happened.
6. **Learn.** The error calibrates the player model (how long things take you). Crediting a
   change ("the respec helped") is a separate, stricter step, below. The next turn of the
   loop starts from there.

Most of steps 1 and 2 exist today. Step 3 exists with the code doing both halves. Steps 5 and
6 exist in a small form: `how_did_my_plan_go` scores plan calibration and dungeon forecast
error.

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
touches, not just prose), and complete for every class, since the next character's class
matters as much as this one's.

**Game data.** The client tables (talents, spells, items, creatures), ForeverDB.net, the
player's own ForeverDB records, the Polestar route and prices. These are facts, not advice.

**The player.** How you actually play: solo or grouped, how often you run dungeons, how long
your sessions are, how much risk you take (deaths, the mob levels you fight), downtime, kill
speed, questing or grinding, how you make and spend gold. Today the session planner measures
some of this, the other surfaces ignore it, and the analysis rebuilds its own picture on every
run. The target is **one player profile**, computed from measurements, that every surface and
the AI read. Each field carries its sample size and confidence. Below a minimum sample it
falls back to a stated default and says so.

What you say you want belongs there too: your goals in your own words, kept as text the
model reads on every question. "Not a speed run, nudge me when I wander" can't be reduced to
switches.

The profile lives at two levels. The **player** level holds what's about you and carries over
to your next character: pace against the route, risk, appetite for dungeons, session habits,
goals. The **character** level holds what's about the class and this run: kill speed by level
band, talents, gear. That split is what lets one character's run make the next one's plan
better.

## Clean data in, in a shape a model can use

The model is only as good as what it reads (owner, 2026-11-28: "strong etl for CLEAN data as
input for an analysis"). Clean means:

- **One definition per quantity.** "Your questing rate" is computed in one place and every
  tool reads it there. When two tools disagree about the same number, the model has to pick,
  and it has nothing to pick with.
- **A basis on every number.** Where it comes from (measured, client table, KB record,
  estimate), how many samples, and from when. Below the minimum sample it's "unknown" on
  every path that reads it.
- **Named for what it measures.** Read how the source computes a field before naming it, and
  check it against what the player sees in game. ForeverDB's planner calibration shipped as
  kill speed in 0.13.5. It times quest-objective ticks and is capped at 120 s, so a respec
  that the player's damage meter put at about four times the damage showed "no faster".
- **Checked on a real file.** A reader isn't done when its fixture passes. The combat-log
  fight reader passed its tests and read 0 of 527 damage lines from a real Forever log: its
  fixture used Classic's layout (17 advanced parameters, then amount and overkill), and
  Forever writes 19, then amount, base amount and overkill.

And shaped for a model:

- **Facts with their reasons.** A tool returns what it found, what it compared it with and
  what it ruled out. The page turns facts into sentences. The tool result doesn't arrive
  already worded.
- **Runners-up.** When the code ranks, it returns the next options too, with the numbers that
  separate them.
- **One unit where possible.** Hours, and gold where gold is the limit, so a ring, a mount, a
  dungeon and a detour can be compared. A hand-set weight has no unit and can't be traded off.
- **Small.** Within the size budgets, and readable by a smaller model.

## Any question

Three things let the model answer a question nobody planned for.

**It reads everything through one layer.** The semantic layer and the MCP tools, with the
player profile, the rules and the KB behind them. A question about an alt needs the profile
(how you play) and the class notes for all nine classes. A question about PvP needs the KB's
Forever notes on it, your gear and your spec.

**It can ask "what if".** One tool prices an option the model describes: a session plan, a
purchase, a detour, a dungeon trip, a respec. It returns hours, XP, gold and risk with their
basis, and "can't price that" when it can't. Today `check_plan` only checks that the numbers
in a write-up exist in the facts. The pricing code already exists for the route, dungeon
trips and gear. It's wired to the server's own choices only.

**It says where each claim comes from.** Measured from your play, from the Forever KB with
its date, or general Classic knowledge, which in Forever is a hypothesis and gets said as
one. The model may use what it knows about the game. It may not make up a number about the
player.

The skills change to match. Today they script the answer: which tool, in which order, which
sentence. They become briefs: what the player is asking, what data exists, and what must stay
true (numbers from tools, sources said, something the player can do next).

## One history, and changes read from it

The question that matters most is "did that change help?": a talent build, Shadowform, a wand,
a new zone, playing in a group. Today most state is kept as "the latest". The switch to
Shadow wasn't logged at all; we inferred it from a Battle.net read. So nothing can honestly
credit a change yet.

Owner, 2026-11-28: "the data should show it, we should expose some kind of history so it's
easy to analyze, for everything". So there is no detector per kind of change. Every piece of
state the shipper or an API reads is kept with its date: talents, known spells, gear,
professions, zone, group or solo, gold, addons. One history in the semantic layer answers two
questions about any of them: what was it at this time, and what changed between these two
times. A respec, a new wand and a first dungeon group are rows of the same table. Each row
carries the two reads that bound it, so the time of a change is a window as wide as the gap
between those reads. When two sources disagree about the same state, both are kept and the
disagreement shows.

It stays cheap. A read that shows the same state as the last one stores nothing new: the
first event of a state is the one kept, a duplicate is ignored, and an existing row is
updated where that does the job. History costs one row per change, however often the state
is read.

Next to the history sits one
before/after method that controls for what else moved (level, zone, mob levels, group play),
states its sample sizes, and is allowed to say "can't tell yet". It's used everywhere: by the
analysis, by the talent advice, by the learning step.

The combat log is what makes this possible for kill speed. It gives one dated fight at a
time, and with advanced logging each hit carries the target's level, so a before and an
after can be compared on the same mob levels.

## The analysis

The model asks its own questions (owner, 2026-11-18). What changes is what it has to ask
them with.

A first version handed it tables and added one question for every table nobody had asked
about (`wowstats/analysis/drive.py`). The result read like a tour of tables. A second version
wrote twelve expert questions into the prompt, and a dry run on real data showed 8 of the 12
named columns the views lack (PR #382, closed unmerged). In both, the expertise sat in prompt
text.

The expertise goes into measures. What an expert reaches for lives in the semantic layer,
each with a benchmark (the route, the player's own median, a measured before), and each able
to come back "no effect" or "not enough data": where the hours went, each level against the
route in hours, time on foot, what the deaths cost, the dungeon against questing once group
search and travel count, a before/after around a dated change. The expert questions stay as
a checklist the model starts from; it can drop one and add its own. Findings rank by hours at
stake. The per-table question goes.

A question that always finds a culprit is a bias, so "nothing here" is a valid finding.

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
evidence that places them before or after. Rolling samples show the trap: a save that holds
the last nine samples per level band shares most of its kills with the save before it, so two
saves around a respec can't be compared. Until the before/after method can show a clean
split, the answer is "can't tell yet", and nothing gets credited.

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

The model in the player's own client reasons over this record. Where the host has set up a
provider, the server can play that same client for the scheduled refresh, within a budget and
through the same tools. The learning itself is deterministic and reproducible.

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
| Observe: fights and kill speed from the combat log | open (PR #386); the reader gets no damage out of a real Forever log yet |
| Quest-kill pace (ForeverDB planner calibration) | released as "kill speed" in 0.13.5, renamed by PR #386 |
| Talent rules from the client | done (0.13.5) |
| One definition per quantity | partial: a live read on 2026-11-28 listed numbers that disagree between tools, each to confirm and fix |
| One history of state, changes read from it | **missing** (talents partly, through Battle.net reads) |
| Rules callable from code | **mostly missing** (about 20 of 216 read by code) |
| One player profile, goals included | **missing** (pieces in the planner; a wish goes through six patterns) |
| Price any option | **missing** (`check_plan` checks numbers only) |
| Tools return facts, the page words them | **missing** (the tools return sentences) |
| Skills as briefs | **missing** (scripts today) |
| Sources said for general game knowledge | **missing** |
| Model-written parts dated on the page | done (the date, and an out-of-date mark from the server's timer) |
| Meta: dated, structured, every class | partial (dated news, thin class coverage) |
| Analysis: expert measures in the semantic layer | **missing**: PR #382 closed unmerged after a dry run on real data |
| Predictions and outcomes | partial (plans and dungeon forecasts only) |
| Learning from outcomes | partial (plan calibration only) |

## The path

Each step is useful on its own, and each one makes the next one possible.

**Before anything else, the numbers agree.** Confirm and fix what the 2026-11-28 live read
listed, and run every reader on a real file. A model can't reason over numbers that
contradict each other.

**Then one slice end to end: tonight's session.** The player says what they want in their own
words. The model proposes two or three plans (the route block, a dungeon trip, a grind, a
town run for an upgrade). The pricing tool returns each in hours, XP and gold with its basis.
The model picks with the player's goals in hand and says why the others lost. The plan the
player takes is saved as a prediction, with its id, its evidence rule and its default
baseline, and is scored once. Sessions happen every day, so samples come fast. Acceptance:

- two different goals for the same evening give two different plans, every number from the
  pricing tool;
- "the ring or the mount" gets an answer that includes the delay in hours;
- a replay test: the session ends with its XP unknown, the duration is scored exactly once, a
  late upload fills in the XP, and the duration sample count stays at one.

Then, in order:

1. **One history, and the player profile.** Keep every piece of state with its date and
   expose one history of it (what it was at a time, what changed between two), and fights
   with the target's level. Build one profile (player and character levels) with confidence
   and the player's goals. Point the planner at it.
2. **Rules as functions.** The rules module, starting with XP per kill, dungeon kill XP (read
   from the KB's dated records), rested, regen and kill time against mob level.
3. **Facts out, sentences on the page.** Every coaching tool returns facts, reasons and
   runners-up. The wording moves to the page. The skills become briefs. Pricing covers
   dungeons, gear, riding and professions, in hours and gold.
4. **Predictions everywhere.** Every priced option the player takes carries its prediction,
   with its id, evidence rule and baseline. Outcomes get matched for all of them, not only
   plans and dungeons.
5. **Calibration.** Forecast errors adjust the profile, with shrinkage and the record shown on
   the page. No crediting yet.
6. **Before/after as a method.** One function that refuses overlapping or incomparable
   observations and returns "can't tell yet" when the timing is unclear. Only from here does
   anything get credited to an action.
7. **The analysis on top.** The expert measures in the semantic layer, read by a model that
   asks its own questions. Acceptance: each measure runs against the real views on a full
   history and a sparse one, a test checks that every column it uses exists, and it can
   return "not enough data".
8. **The meta kept fresh.** Structured changes that name what they touch, class coverage for
   all nine classes (the alt question needs them), and the refresh landing cleanly every day.
9. **Computed advice per domain.** Talent builds scored from rules and profile, gear weights
   checked against measured kill speed and role, professions and gold from how the player
   actually plays.

## How we'll know it's working

- A fixed set of open questions (an alt class, PvP on a PvE server, the ring or the mount,
  was the respec worth it) is answered by a model through the tools alone. Each answer is
  graded on four things: every number about the player traces to a tool result, sources are
  said, the profile was used, and it says what it can't know. A smaller model passes too.
- The same evening with different goals gets different advice.
- The same quantity has the same value in every tool and on the page.
- On the same scored outcomes, the personalized forecast beats the default one, per kind of
  advice and per player, with the sample count and the share of predictions that could be
  scored. Falling error alone doesn't count: it could be easier sessions or a patch.
- Advice that was followed (by the evidence rule, not by a window) paid off more often than
  not, and the page can show it.
- A Forever change in the KB changes the affected numbers the same day.
- A new character gets a plan from day one built on what the player's last character taught.
  From its first session, both forecasts are saved and scored, which checks the machinery.
  The claim that one character's history helped the next waits for evidence: for duration,
  the mean absolute error in minutes of both forecasts on the same sessions, with the sample
  count and coverage. With too few sessions the result is "inconclusive", never a win from
  one lucky run.
