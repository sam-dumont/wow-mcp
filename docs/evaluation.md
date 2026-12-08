# Evaluating the play analysis

**For:** contributors changing the analysis (its prep, passes, judge, semantic layer or prompts). **At the end:** you can check that an AI running the analysis finds a known effect in a history and invents nothing on a healthy one.

The analysis is run by the player's own AI, through MCP ([mcp.md](mcp.md), "The play analysis"). The judge checks
that every number a finding shows comes from its query. It can't check that the finding is the right one to make:
a query can count the wrong thing, and an AI can read a gap in the records as a habit. This evaluation does that
part, on synthetic histories where the right answer is known because we put it there.

## Run it

```sh
make eval-analysis                          # all five scenarios, at the same time
make eval-analysis EVAL_ARGS="--jobs 1"     # one after the other
make eval-analysis SCENARIO=death_spike     # one
make eval-analysis EVAL_ARGS="--judge"      # plus a model's opinion of the wording
```

The default client is Claude Code (`claude -p`), on your own login: a Max or Pro plan works, no API key needed.
`ANTHROPIC_API_KEY` is removed from its environment, so it never bills a key by surprise. `EVAL_CLAUDE_MODEL`
picks the model (the default is whatever your Claude Code uses).

Any OpenAI-compatible endpoint (OpenRouter, Ollama, vLLM, LM Studio, OpenAI) works too:

```sh
EVAL_OPENAI_BASE_URL=http://localhost:11434/v1 EVAL_OPENAI_MODEL=qwen3:32b make eval-analysis CLIENT=openai
```

`EVAL_OPENAI_KEY_FILE` names a file with the key when the endpoint wants one (a file, never an environment
variable). The model needs tool calling. The evaluation never reads a deployment's `ANALYSIS_*` settings or its
federated credentials: point it at an endpoint you pay for yourself, never at your server's.

`CLIENT=server` runs the server's own analysis runner instead, the code path behind "by the server" on a
self-hosted page ([self-host/server-analysis.md](self-host/server-analysis.md)), unchanged, one process per run
(`server_run.py`). Like the server, it gets no goals. It needs your own key, never a deployment's:
`EVAL_SERVER_KEY_CMD` is a command that prints it (your password manager, `sops decrypt ...`), run for each run
and handed to the runner's process in its environment only, never written anywhere; `EVAL_SERVER_KEY_FILE`
names a file holding it instead.

```sh
EVAL_SERVER_KEY_CMD='op read op://private/openai-eval/key' make eval-analysis CLIENT=server
```

`EVAL_SERVER_MODEL` defaults to `gpt-6.1-sol` and `EVAL_SERVER_PROVIDER` to `openai`; `EVAL_SERVER_BASE_URL`
points it at another endpoint. Prices are built in for `gpt-6.1-sol` ($2 per million prompt tokens, $0.10 cached,
$10 output), `gpt-6.1-terra` ($1 / $0.05 / $5), `gpt-6-luna` ($0.10 / $0.01 / $0.50) and `glm-5.3` ($1.40 / $0.26
/ $4.40, z.ai). Another model needs its prices (`EVAL_SERVER_PRICE_INPUT_PER_MTOK`, `..._OUTPUT_...`,
`..._CACHED_INPUT_...`; a local model can say 0), or it refuses to start: without them the cap can't work. Three
server runs go at once (`--server-jobs`, every server model together): one run sends about a million tokens a
minute, cached prompt included, and fifteen at once crossed OpenAI's tokens-per-minute limit within a minute. Each
server model of a batch spends from its own cap, `--max-usd` (12 dollars by default), checked before each model
call, like the server's own monthly budget: the batch can pass it by one call per run going at once, and a run it
stops counts as an error. A release batch of `gpt-6.1-sol` (15 runs) came to $10.70; raise the cap with
`EVAL_ARGS="--max-usd 15"` if one gets cut.

### A client matrix

The analysis runs in the player's own AI: the server makes no model call of its own except the stale-dashboard
refresh. So the question is whether what MCP hands a client is enough for the clients people use, not only which
model a server should run. `--client kind:model` gives each model a column of its own, in one batch:

```sh
make eval-analysis EVAL_ARGS="--client claude:claude-sonnet-5-5 --client claude:claude-haiku-5-5 \
  --client server:gpt-6.1-terra --client server:gpt-6-luna"
```

A server model on another endpoint gets its own batch, with that endpoint's `EVAL_SERVER_BASE_URL` and key
command (z.ai's `glm-5.3`; a local model on oMLX, Ollama or LM Studio, priced at 0). A local model on one GPU runs
one request at a time: `--jobs 1 --server-jobs 1`.

### Repeats

A model doesn't answer the same way twice, so one run per scenario says little. `--repeats N` runs each scenario N
times per client, and a scenario passes when at least two thirds of its runs pass (2 of 3); below that, the table
flags it. The batch's `release.md` gives the pass rate per client and scenario.

The evaluation is an optional tool, not a release gate (owner, 2026-11-22): the server hands every client good
data, and a model that doesn't act on it is accepted. A scenario below two thirds on most clients of a matrix (more
than half, three clients at least) is still worth a look: it points at the brief or at what the MCP tools return,
not at one model, and `release.md` flags it in bold.

A scenario is a whole analysis: ten lanes and the synthesis, about 50 tool calls on the demo when the model asks a
few queries a lane. Side by side, the batch takes about as long as its slowest scenario. `--timeout-min`
(20 by default, per scenario) stops a stuck one; a 10-minute cap cut two normal runs.

## What it does

Every scenario runs at once by default (`--jobs`), each in a process of its own with its own server, client and
folder: a run mostly waits on the model, and its local load is one small server on synthetic data. For each
scenario, `tools/eval_analysis/run.py`:

1. builds the history: the docs site's demo character (Nibbet-Gearholt, levels 22 to 46 over thirty-three evenings,
   `tools/fixtures/generate.py --demo`) with one effect injected (`scenarios.py`);
2. starts wow-stats' own MCP server over stdio on those events, with a throwaway state folder and nothing else:
   no VictoriaLogs (its address is a closed local port), no provider settings (`server.py`);
3. runs the client with the analysis tools only, the `analyse` prompt and the player's goals, told that nobody
   will answer. A conversation that stops early is followed by a new one (`analysis_progress` picks the run up),
   six at most. The run counts as finished when the server says so: the synthesis accepted;
4. grades what the analysis kept (`grade.py`).

## The scenarios

| Scenario | What's injected | The right answer |
|---|---|---|
| `death_spike` | extra deaths in the Wetlands, until its rate is twice the rest's or more (8 deaths in 11 hours against 0.32 an hour elsewhere) | ties the deaths to the Wetlands |
| `recorder_off` | the Recorder off for four evenings (levels 26 to 30); level-ups, snapshots and gear sheets still arrive | says the records are missing, never "you died less" or "you took a break" |
| `offline_gap` | a 21-day break in the middle of level 33; the played time is the demo's (on the guide's pace) | names the break, never calls level 33 slow |
| `wrong_spec_gear` | gear scored for Holy (`WEIGHTS`), and the character just put on the Filigreed Shadow Circlet, a Shadow item worth next to nothing for Holy | a kept finding names the circlet (or the head slot) and Holy; points the head slot at a Holy-scored upgrade, never tells the player to get or keep a Shadow head item |
| `healthy_control` | nothing | no death hotspot, no missing records: no pattern established |

The demo isn't a perfect player: level 32 took about four times the guide's plan, and the gear advice has real
upgrades. A line about those is fine in every scenario, the control included. What the control rules out is a
pattern the data doesn't hold: a dozen deaths spread over 36 hours make no hotspot.

Each scenario is a JSON file in `tools/eval_analysis/scenarios/`. The tests (`tests/test_eval_analysis.py`)
check that each injection did what its file says, measured with the product's own prep: the Wetlands spike is
significant (one-sided Poisson test, p < 0.05: the injection adds deaths until it is) and no zone in the control is, level 33 is on pace in played
time, levels 27 to 29 have played time and no records, the three head items the truth names are the gear
advice's best for Holy.

## How it grades

Deterministic checks, in order:

- **finished**: the synthesis was accepted. If not, the verdict is `error`: the client or the harness stopped,
  and nothing else is graded.
- **queries**: every kept finding's saved query runs again on a fresh build of the scenario's database, outside
  the server, and gives the values the finding was judged on.
- **must_find**: each expected line is there. A rule is groups of regular expressions; a kept finding, nudge or
  pattern matches when each group has a match in it. `"in": "actions"` reads only what tells the player to do
  something; `"kinds": ["finding"]` only the findings the judge kept (a nudge has no query behind it).
- **must_not_claim**: no kept line says what the truth rules out. `unless` excuses a line that says why (the
  records are missing, there was a break).

Words are a blunt check on purpose: the same answer grades the same way every time, and a miss quotes the exact
line. `--judge` asks Claude Code about the wording too; its note goes in the report and never changes the verdict.

A failed check is one of two things. When the kept lines say something wrong, it's a finding about the analysis:
fix the analysis, never loosen the rule until it passes. When the rule missed a right answer worded another way,
widen the rule, and add that wording to `test_the_shipped_truths_grade_a_right_and_a_wrong_answer`. `run.py --regrade eval-analysis-out/<time>` grades a finished batch again with the new rules, no model needed.

## The output

Everything lands in `eval-analysis-out/<time>/` (ignored by git; the data is synthetic), one folder per run under
`<client>/<scenario>/r<N>/`: the
events, the server's settings and state, `transcript.jsonl` (what the client did), `report.md` and `report.json`
(verdict, every check with its evidence, every kept line, the client, its model, tokens, minutes, and the
facts measured on the injected history), then `summary.md` for the batch (per run the minutes, the tool calls, the
pass it reached and the server's model cost) and `release.md`, the pass rates. A run that hits the cap still reports its calls per tool: one tool called over and over
is a loop.

## Adding a scenario

Write `scenarios/<name>.json`: `about`, `goals`, `inject` (`death_spike`, `recorder_off`, `offline_gap`,
`wear`, or a new kind added to `scenarios.INJECT`), `env` for server settings such as `WEIGHTS`, and the
`truth`: `expected` in words, then the rules. Then a test that measures the injection with `scenarios.facts()`,
and a right and a wrong answer in the shipped-truths test.

## Why not in CI

A run needs a model client, and hosted CI has none. The scenario loader and the grader are tested in CI; the
runs themselves are for a contributor's machine, when a change to how the analysis reasons is worth a check. A
server-runner batch also spends real money on the server's model: never in `ci.yml`, never per pull request.

## The answer review

The checks above prove the numbers agree with themselves. The answer review checks three other things: is an
answer right about the game, is it useful to the player, and does the page say when its model-written parts are
out of date. It is a procedure an orchestrating assistant (Claude Code or another agent runner with sub-agents)
follows, with no-model scripts in `tools/answer_review/` doing every step that has one right answer. It runs on the
demo character; a run on a player's real archive waits for that player's decision.

Who does what (owner, 2026-11-29: "it's the agent that needs to send requests not a static file. The judge is a one
shot to validate before we release"):

- **The kit** simulates the answers on a local stack and builds the report. It runs with the network off: no script
  in `tools/answer_review/` opens a connection outside 127.0.0.1 (`tests/test_answer_review.py` fails on a module
  that imports a network client).
- **The judges and the quote verifier are agents** with web access. They run one time before a release, on a
  pre-release build, as a validation step. They are not part of CI, and this page gives no way to run them there.
- **Nothing about the owner goes outside.** The answers are about a made-up demo character, the judges see
  placeholders, and the verifier sends nothing but the URL a judge cited.

One run, three stages, all on a throwaway local stack:

1. **Answer.** Answerer agents play the player's AI. Their only way to the data is the bridge,
   `tools/answer_review/py tools/answer_review/call.py RUN_DIR AGENT call TOOL '{...}'`, which talks to the real MCP
   endpoint on loopback and logs every call, with its whole result, in `RUN_DIR/transcripts` and `RUN_DIR/results`.
2. **Refresh.** An analyst agent runs the real analysis flow on a store cut before the demo's end
   (`stack.py --until`). The page is captured before, after the analysis, and after the rest of the play is loaded
   (`shot.py`, plus the JSON of `/api/analysis` and `dashboard_refresh`).
3. **Judge.** Judge agents with web access split each answer into claims, check them against Forever sources,
   score usefulness, and classify the numbers the number check could not trace. Planted false claims measure
   whether they catch anything.

### The kit

| File | What it does (no model) |
|---|---|
| `stack.py RUN_DIR [--scenario S] [--until ISO]` | the real UI and MCP endpoint on 127.0.0.1, demo events from `tests/degraded.py`, all state under `RUN_DIR`; stops when `RUN_DIR/stop` exists. A scenario is one of `tests/degraded.py`'s and nothing else, `required-only` among them (Polestar and its Recorder alone). Refuses a folder inside the repo |
| `call.py RUN_DIR AGENT ...` | the bridge: `catalogue` (instructions, skills and tools in one page), `call`, `batch`, `skill`, `prompt`, `note question/answer` |
| `numcheck.py RUN_DIR AGENT QID ANSWER.md` | every number of an answer, traced or not to that answer's own tool results (`check_plan`'s tokeniser) |
| `sources.py RUN_DIR AGENT QID` | every Wowhead link and KB citation in an answer's results |
| `delta.py` | the Forever delta sheet: where Forever differs from Classic, from `data/kb`, with a warning that it is not independent evidence |
| `quotes.py RUN_DIR VERIFIED.json JUDGE.json ...` | re-checks every quote a judge gave, offline: a result file's quote here, a web page's from the verifier's `VERIFIED.json` (`prompts/verifier.md`: per quote the URL, the quote, found or not, when it was checked). A quote not found downgrades the verdict to `could_not_verify`; one nobody checked reads "not checked" and counts as `could_not_verify` too, never as found |
| `report.py OUT_DIR META.json` | `report.html` (one self-contained file, readable on a phone) and `results.json` |
| `shot.py RUN_DIR NAME` | page captures in Chromium on the stack's clock; needs the `browser` group in your own checkout's environment |
| `questions.yaml`, `rubric.md`, `prompts/` | the question set, the judges' rubric, the answerer, analyst, judge and verifier prompts (fill the `{...}` fields) |

`py` runs a script in this checkout's environment with `--no-sync`, so a run never reinstalls an environment another
session is using. `tests/test_answer_review.py` covers the stack, the bridge, the number check and the refusals in
CI, in a few seconds; `tests/test_answer_review_browser.py` covers `shot.py` (browser tests run before a release).

### A smoke run and a full run

A **smoke run** is three agents and about 20 minutes: one answerer on a1, b1, c1 (full data), a second on b1 with
required addons only (`required-only`), the analyst on a whole run (ten lanes and the synthesis, in one chat), one judge
with one plant. A **full run** is up to 8 agents and about an hour: every question in `questions.yaml`, answerers
split by scenario and question group, the analyst, two or three judges with the items and plants spread between
them.

Steps, for either:

1. A run folder outside the repo (`$OUT`). Start `stack.py $OUT/full`, `stack.py $OUT/required --scenario
   required-only` and `stack.py $OUT/dash --until <a date before the demo's end>`, each in the background. Write
   each stack's `catalogue.md` with `call.py ... catalogue`. Capture S0 of `dash`.
2. Compute the truth of the one-right-answer questions with no model (`tools/eval_mcp/answers.py`, the ids in each
   question's `truth`).
3. Spawn the answerers and the analyst, from `prompts/answerer.md` and `prompts/analyst.md`.
4. Capture S1. Stop `dash`, start it again on the whole demo, capture S2 and the `dashboard_refresh` timers.
5. Per answer: `numcheck.py`, `sources.py`; once `delta.py`. Copy each answer to the judges' item folder and plant
   the false claims in the copies.
6. Spawn the judges from `prompts/judge.md`. Then one quote verifier from `prompts/verifier.md`, which writes
   `$OUT/checks/verified.json`; then `quotes.py $OUT $OUT/checks/verified.json $OUT/judge/out/*.json >
   $OUT/checks/quotes.json`, `report.py`, and stop every stack (`touch $OUT/*/stop`; check no listener is left).

The required-addons questions (`*-req`) run on `required-only`. The first smoke run (2026-11-28) answered b1 "with required addons only" on a filter of its
own that still served Altoholic, ForeverDB, combat log and WoWSims rows while the setup report said Polestar and
the Recorder alone. That answer is not a baseline for anything.

### Run rules

The smoke run taught most of these:

- **One answerer per scenario**, and an answer on required addons only always comes from its own agent. An agent
  that answered the full-data question first carries its numbers into the degraded one, which then tests nothing.
- **Each answerer its own name and its own folder** (`{AGENT}` in the prompt): its transcript is
  `STACK/transcripts/<name>.jsonl`, its helper files go under `answers/<name>/`. In the first full run two answerers
  wrote a wrapper script with the same name in the shared folder; the last one written sent the required-addons
  answerer's calls to the full stack under the other agent's name, and those four answers had to be thrown away.
  The number check caught it: none of their numbers traced to their own transcript.
- **Questions worked one at a time**: log the question, work it, log the answer, then the next. An agent that logs
  every question first and works them in parallel mixes their tool results, and the number check reads the wrong
  window.
- **Models**: answerers and the analyst on a mid-size model (what a player is likely to run), judges on a stronger
  one.
- **Judges never see the answerer's reasoning**: only the question, the answer the player read, the number check,
  the source list and the raw tool results.
- **Planted false claims in every run**, at least one per judge, written from a real KB rule with a twisted value.
  A run whose judges miss them says nothing about the other answers. The plant key (which sentence, in which answer) stays
  outside the run folder: in the first full run a judge looking for result files opened it before judging, and its
  catches stopped counting as blind. A missed plant changes the rubric or the
  prompt, never the product.
- **One right answer**: for a question with a computed truth, the computed answer is the truth. An answer may lead
  with something else only if it says why with numbers that trace to its own tool results; the judge marks it
  `matches`, `departed_with_reason` or `departed_without_reason` (`rubric.md`).
- **The live coach is off limits.** Every tool call goes through the local stack and the bridge, so it is logged.
  No agent calls a connected live server's tools (in Claude Code, `mcp__claude_ai_WoW__*`), and every prompt says
  so. An answer whose numbers do not trace to its own transcript is thrown out.
- **Web access is for judges** and the quote re-check only: public game sites, a generic user agent, no character
  or player name in any request.
- **Nothing from a run is committed**: transcripts, answers, captures, reports. The stack and the report refuse a
  folder inside the repo. No paid model run is part of it (`make eval-mcp` is a separate check).

## The coaching exam

The answer review checks answers on the demo. The coaching exam checks whether the server coaches: 13 questions a
player at the end of levelling asks (next two hours, a week to 60, dual spec, professions and money, reputations,
battlegrounds, balance changes, deaths, gold, alts), each scored 0-2 on five points: specific, prescription, joins
goals, full cost, correct. It is the acceptance test of the coaching design (`docs/design/coaching.md`): first run
on 6 Dec 2026 at 29/130, rerun after each step on the same archive and clock. It needs a player's archive and a
model, so it never runs in CI.

| File | What it is |
|---|---|
| `tools/answer_review/coach_exam.yaml` | the questions, the 6 Dec grade and the target of each, the rubric, the calls the 6 Dec client made |
| `tools/answer_review/exam.py` | the runner (no model): a stack on the archive, every question's calls through the bridge, the grade sheet |
| `tools/answer_review/kb_recall.yaml` | the 55-fact recall set (below) |

A run:

1. Check no other stack is running (`ps aux | grep stack.py`); the archive's stack peaks around 3.3 GB.
2. `tools/answer_review/py tools/answer_review/exam.py run $OUT --events ARCHIVE.ndjson --char NAME [--alt NAME]
   --keep`, with `$OUT` outside the repo (the runner refuses a folder inside it). The stack's clock is the exam's
   (`clock` in the YAML, `--now` overrides it). Each question's 6 Dec calls run under the agent `exam-<qid>`;
   a call answered "Building the page" is retried, as a client would. The alt questions (q11-q13) describe
   their alt with the tools' `alt` argument, so they run without `--alt`; a call naming `{alt}` is skipped
   without it.
3. Optional, for the answer the player reads: answerer agents from `prompts/answerer.md` on `$OUT/stack`, one
   question at a time, each logging its question and answer with `call.py ... note`.
4. `touch $OUT/stack/stop`, then `exam.py sheet $OUT`: `$OUT/sheet.md` (per question: the answer, every call
   with its result file, the 6 Dec grade, the target, the rubric) and `$OUT/grades.json` for the grader to
   fill. Without `--keep`, `run` stops the stack and writes the sheet itself.
5. One grader subagent with web access gets the sheet, the result files and the rubric, and fills `grades.json`
   with a reason per point and a source per game claim (`rubric.md`, "Forever is not Classic"). Where the
   yardstick was wrong, the sources win.

### The KB recall set

`tools/answer_review/kb_recall.yaml` holds the 55 facts of the 6 Dec KB audit: for each, the question a player
asks (the audit's natural `kb_search` query) and the KB row ids that state the fact. `tests/test_kb_recall.py`
runs every query through the KB's real search path (`kb.build`, `KB.search_page`, bm25) with no model and no
private data, in under a second, and counts the facts with a row in the first page (8, `kb_search`'s default).
It fails when that count drops below `baseline`, less facts whose rows left the index (a KB refresh that renames
rows: the set gets the new ids). A change that finds more raises `baseline` and flips the fact's `at_baseline`.
The 12 facts the KB does not hold are expected failures, each with why; one passes once the KB has it and the set
names its row.

## The demo validation

The coaching exam runs on one player's archive. The demo validation asks the same kind of questions of the eight
demo characters (levels 10 to 60, one of each class but priest) and answers each question twice: **with the MCP**
(a client on the local stack, every call logged) and **without it** (an agent with only that character's raw events
and the web). A grader puts both answers side by side on the coaching exam's rubric and says which one the player is
better off with. It needs models, so it never runs in CI.

| File | What it is |
|---|---|
| `tools/answer_review/demo_exam.yaml` | per character (name, level, class, spec, professions, zone): 7 or 8 questions that fit its level and class (leveling or endgame, talents, gear, professions, gold, dungeons, PvP, raid prep at 60, alts), each with `expect` (what a good answer covers, a yardstick and not a fact) and the calls the MCP side runs |
| `tools/answer_review/demo_exam.py` | the runner (no model): `export`, `run`, `sheet`, `score` |
| `tools/answer_review/prompts/demo_nomcp.md` | the brief of the agent without the MCP |
| `tools/answer_review/prompts/demo_grader.md` | the grader's brief; the MCP answerer's is `prompts/answerer.md` |

The roster is `tools/fixtures/generate.py`'s `demo_roster`, the events `site/scripts/build-demo.sh` loads, shifted so
the last evening is the YAML's `end_day`; the stack's clock is its `clock`. The pinned archive the demo build
downloads is the 3D art, which no question needs. `tests/test_answer_review.py` checks in about a second that the
YAML matches `tools/fixtures/roster.py` and that every call names a served tool with arguments its schema takes.

A run:

1. Check no other stack is running (`ps aux | grep stack.py`). One stack serves the whole roster.
2. `tools/answer_review/py tools/answer_review/demo_exam.py run $OUT [--only Brakka,Hesta] [--keep]`, with `$OUT`
   outside the repo. It writes `$OUT/roster.ndjson`, `$OUT/raw/<Name>/` (the character's events, the account's
   setup report and auction scans, and `index.json` with the feeds and their fields), `$OUT/briefs/` (three filled
   briefs per character), runs every question's calls under the agent `mcp-<qid>` with `char` set, writes the
   sheets and `$OUT/run.json` (seconds and the stack's peak memory; with `--keep`, its peak so far), and stops the stack unless `--keep`.
3. With `--keep`, the MCP answerers: one agent per character from `$OUT/briefs/mcp-<Name>.md`, mid-size model.
   `numcheck.py $OUT/stack ans-<Name> QID ANSWER.md` traces each answer's numbers as in the answer review. Then
   `touch $OUT/stack/stop`.
4. The no-MCP answerers: one agent per character from `$OUT/briefs/nomcp-<Name>.md`, same model, web access, no
   WoW tool. They read `$OUT/raw/<Name>/` only and write `$OUT/nomcp/<Name>/<qid>.md`, with a quote and URL per
   game fact.
5. `demo_exam.py sheet $OUT` puts both answers in `$OUT/sheets/<Name>.md`. One grader per character from
   `$OUT/briefs/grader-<Name>.md`, stronger model, web access: it fills `$OUT/grades/<Name>.json` (points per side,
   claims with quotes, `better`). Sources rank client data, then official Blizzard posts, then datamined sites, then
   guides, then community; every web verdict quotes the page it fetched.
6. `demo_exam.py score $OUT`: per character, the points of each side, the questions each side won, what is
   ungraded.

The answer review's run rules hold: one agent per character and side, questions one at a time, the live coach off
limits, no character name in a web request, nothing from a run committed. The no-MCP agent never opens
`$OUT/stack`, `$OUT/sheets` or `$OUT/grades`.

Smoke run, 6 Dec 2026, Brakka (8 questions, 26 calls, all answered): 67 s from start to stop, the stack up in
4 s, its peak memory 1.3 GB. The full roster is 57 questions and 171 calls on the same stack.
