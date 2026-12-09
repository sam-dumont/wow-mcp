# Server-side analysis

**For:** self-hosters whose friends never ask their own AI for an analysis. **At the end:** the
server writes "How you play" itself, with the AI provider you pick, inside a monthly budget.

Optional, and off until you give it a provider. Without it, "How you play" changes only when a
player runs the analysis from their own AI client, as before. `ANALYSIS_AUTO=off` keeps the
provider configured (/admin still shows it), but the server never starts a run.

Experimental. Real runs so far went through the OpenAI-compatible path (OpenAI's gpt-6 models,
z.ai's glm-5.3). Anthropic's path is covered by the test suite; its costs below are estimates. Ollama,
vLLM and LM Studio speak the same API but nobody has tried them yet.

## The server vs the client

| | Who does the analysis | Who pays |
|---|---|---|
| A player's own AI (`analyse`, or `dashboard_refresh`) | their model, through the MCP tools | them (their own AI subscription) |
| The server's automatic refresh (this page) | the provider you configure, after {{analysis_hours}} hours of play (`ANALYSIS_STALE_PLAYED_HOURS`) | you (`ANALYSIS_MONTHLY_BUDGET`) |

A player who refreshes from their own AI never costs you anything. The server's runs are there
for the friends who never do: the timer only starts one once a character has {{analysis_hours}} hours of play
since anyone last refreshed it. Nothing else starts a server run: no MCP call (`dashboard_refresh` included), no button on
the page or in /admin. The page shows the prompt to paste into one's own assistant, with a copy
control: that is the other way to refresh, and it costs you nothing.

## What the server does

The full view plays the MCP client itself: the same analysis tools, the same `analyse` prompt,
the same judge re-running every finding's SQL before it's kept. What it keeps looks like a
client's run, marked `kind: "server"` with the model's name. The page says who wrote it under
"How you play": "As of Thu 19 Nov, by the server.", or "by you." after the player's own AI.
Once the character has played {{analysis_hours}} hours since, the same section says it is out of date,
with or without a provider: when it was made, the play since, the level then and now, and how to
refresh it. The findings stay below it, as they were then. When the Recorder missed play since
(off for an evening), it says the play can't be counted rather than calling it current.
`play_analysis` and `whats_new` carry the same facts as `age`.

The section says where the analysis stands in every state, not only once it is out of date:
**Current**, **Getting old** (from 5 hours of play before the threshold, `ANALYSIS_NUDGE_LEAD`,
and never before half of it), **Out of date**, **Made on older analysis data** (the prepared
data it was made on is not the version this server serves now, whatever its age) and
**No analysis yet**. That last one shows only where there is something to do about it (the MCP
is on, so an assistant can be asked); otherwise the section
stays hidden until the first analysis, as before. A read that failed is said in the same place,
in the store's own words ("the data store didn't answer"), and never shown as current or as no
analysis. `play_analysis` and `character_summary` carry the same object on every answer, as
`analysis_status`, with one sentence (`said`) for the assistant to pass on.

With the timer on, the line also says when the server's own run comes, and on whose credit.

- **When:** once a character has been played {{analysis_hours}} hours (`ANALYSIS_STALE_PLAYED_HOURS`) since its
  analysis was last refreshed. Each character has its own timer. Play time is the journal's
  sessions. A character that was never refreshed counts all its play on record, so the alt you
  logged into once to reserve a name sits at 10 minutes and never costs a run; a main with 40
  hours behind it is due on the first check. The check runs after a page rebuild, at most
  every 5 minutes per player (`REBUILD_CHECK_S`), so a new upload triggers it; the run itself goes on in the background, one player at a time, and never
  holds up the page.
- **What:** that player's due characters, the most recently played first, three at most. When
  their last try stopped (a cap, an error, an incomplete run), their timer waits 6 hours before
  trying again.
- **One driver per run.** A character has one run, whoever drives it. While the player's own AI
  is driving it (its last call under an hour ago), the timer doesn't start the server's run for
  that character: it looks again at the next rebuild (no 6-hour wait). A person paces a client's run, and an
  hour covers a chat that died and is picked up again; waiting costs an automatic refresh
  nothing. While the server's run goes, the player's AI is refused on every tool that drives the
  run (`analyse`, `dashboard_refresh`, `analysis_progress`, `analysis_brief`, `analysis_submit`,
  `propose_finding`): the answer says who runs it, since when and where it is ("its lanes, 3 of
  10 handed in", "the synthesis"),
  and to read `play_analysis` when it is done. `play_sql` and `query_metric` still answer, and
  don't count in the server's run. A run left half-way for an hour is nobody's: whoever goes on
  with it is told what it keeps (the lanes handed in, the verified findings) and
  the take-over is written on the run; one with nothing handed in is replaced by a new run.
- **A finished run retires what it left.** The first run on lanes retires every finding kept
  before it. After that, a kept finding marked "to revalidate" (made under definitions the
  server no longer serves) that the run didn't propose again is gone once its synthesis is
  accepted. A run that never finishes, and the nightly recheck, retire nothing. Under the cap,
  findings judged under today's definitions come first, the marked ones after.
- **A character's timer resets** whenever its analysis is refreshed, by anyone: this server's
  run, or a full analysis from the player's own AI (its synthesis accepted by
  `analysis_submit`). It counts from that refresh, not from the character's first login.
- **Before that, the player is asked to do it themselves.** From 5 hours before the server's
  refresh (`ANALYSIS_NUDGE_LEAD`), on the same timer, their full view shows a card: "Your analysis
  is 10h 12m of play old. In about 4h 48m of play the server refreshes it on Sam's credit. Be nice
  to Sam: ask your own assistant to run it.", with the prompt to copy. Their AI's tool answers say
  the same once in a while (a `notice`, [MCP](../mcp.md)). Your name comes from `OPERATOR_NAME`
  ("the host" when unset); on your own page it reads "your own credit". Past the threshold the
  card says the server refreshes it "after your next /reload or logout" (the timer is checked
  when new play lands) and that it waits while their assistant runs it. No card while the server's
  refresh is off, while it already runs for them, or while their own assistant is running it.
- **Only the analysis tools run** (no plans, no Battle.net data), on the player's own data, with
  `char` forced to the character being analysed. Tool results go back as data.
- **One conversation per lane, all at once, then the synthesis.** A run is ten lanes (kill
  speed, pulls, deaths, gear, talents, route, zones, dungeons, sessions, gold). Each lane gets a
  fresh conversation with the shared rules and its own brief (its question, the time at stake,
  its facts by id), and the ten go at the same time. When they are in, one more conversation
  writes the synthesis from what they handed in. Each conversation stays small: about 14,000
  tokens a lane in a scripted run on the demo's characters, where the one long conversation it
  replaces carried every lane's brief into every later call. `ANALYSIS_LANE_MODEL` puts the lanes on a cheaper model of the same provider; the
  synthesis stays on `ANALYSIS_MODEL`.
- **A player's own assistant can do the same.** One with subagents (Claude Code) hands each lane
  to a subagent that names the lane on its calls (`lane`, [MCP](../mcp.md)), so its run takes as
  long as its slowest lane; one without goes lane by lane. Either way it is the same run file,
  under the same lock, and the same one-driver rule.
- **The facts are prepared once per data change.** The page's builder computes every lane's facts
  with the page's answers and stores them with a hash of their content. A run reads them; it
  never works them out. While new data is being prepared, the timer waits for it (not a try,
  no 6-hour wait). Facts whose build failed make a try that says so with the builder's error
  (`dashboard_refresh`'s last try, /admin), never a run; the next pass tries again. When the
  hash is the one the last finished analysis judged, and judged the same way, the server calls
  no model at all: the run is `unchanged`, costs nothing, and isn't a try either. "The same
  way" is a hash of the first request each conversation would send (the prompts, the rules,
  the shapes and schemas, the player's goals, every tool's description, the models), with the
  facts in it replaced by their hash: a release or a setting that changes any of it reruns
  each character once, at its next due time. A finding written doesn't make any character's
  facts stale: they follow the data and the gear choices only, so the rebuild it starts keeps
  them as they were worked out. Every other rebuild (new data, the day, the daily rebuild)
  works them out again.
- **It runs unattended**: a conversation is done when its hand-in is accepted, not when the
  model stops talking. The same tool call made again gets the same answer once, said to be a
  repeat (the run's data doesn't move while it goes); the next identical call ends that
  conversation as not finished ("repeated the same call"). Calls are compared after the tool's
  own checks: SQL without its comments and extra blanks, and an argument the tool doesn't know
  is refused, whatever its value. A lane whose conversation ends without its hand-in (a question to nobody,
  a refusal, a provider error, the budget) is reported missing and the other lanes finish: the
  synthesis is told which lane is missing, and the page ("Not judged in this analysis: Gold,
  training and professions") and `play_analysis` say it. No nudge, no second try in the run.
  When no lane finished, there is no synthesis and the run stops. A synthesis that ends without
  its hand-in makes the run **incomplete**. A run that doesn't finish changes nothing the player
  sees: their last finished analysis stays. One exception: when the nightly recheck (its own
  process) or a `wow-stats analyse` by hand wrote to the same character while the run was going,
  nothing is put back, so their work isn't erased, and the run's reason ends with "not rolled
  back". The server's partial findings then stay until the next full analysis. Every writer
  takes a lock on the character's folder and moves a revision kept there, so this holds across
  processes on one machine (one state directory, not shared over NFS).
- **The nightly recheck** runs every kept finding again on that night's data. A finding on a
  lane's fact is read by its id from that night's facts and rendered again, even after a
  release that changes the prepared data or the semantic model; a finding on its own SQL is
  marked "to revalidate" then, until the next analysis.
- **The last try** (/admin, `dashboard_refresh`) lists each run's lanes: status, calls, tokens,
  cost, and why one didn't finish.
- **/admin** shows the month's spend for the whole install and, per person, each character's
  play since its last refresh against the threshold ("never refreshed" when it has none), the
  latest refresh and who did it, and their own server runs and cost this month
  ([Admin overview](admin.md)). The spend file splits the month per tenant number.

## What the client does

`dashboard_refresh` (an MCP tool) refreshes the caller's dashboard **on the client**: their own
model runs the analysis, the server holds the run and judges each finding. It starts nothing on
the server and reaches no provider. It picks the character whose analysis is most out of date
(due first, then the most play since its refresh; `char` picks another) and returns what
`analyse` returns for it: the procedure (`instructions`), where the run stands (`progress`) and
`do`, the one line to follow: analysis_brief, the passes, then analysis_submit, whose accepted
synthesis refreshes "How you play" and resets that character's timer. `then` lists the caller's
other characters with play since their refresh.

It also shows the server's side under `server_automatic_refresh`, labelled as the automatic
refreshes only: each character's play against the threshold (`timer.chars`: "0 h 10 of play on
record, never refreshed, due at 10 h 00"), the latest refresh and who did it, whether an
automatic refresh of theirs runs or waits (`state`, `position`), how the last one ended, the
install's budget (`budget`, `scope: "install"`) and the caller's own share (`yours`). While the
server's own run of that character is going, the call is refused like every tool that drives a
run (`refused: "second_driver"`, with who runs it, since when and where it is).

## Where it runs

The run happens in the **full-view process** (`wow-stats ui` with `VIEW=full`): give that
process the credentials and egress to the provider's API, nothing else.

## Pick a provider and a way in

`ANALYSIS_PROVIDER` is `anthropic` (the default) or `openai`, which means any OpenAI-compatible
Chat Completions endpoint: OpenAI, OpenRouter, Ollama, vLLM, LM Studio, z.ai. OpenAI's own API
(`ANALYSIS_BASE_URL` unset, or pointing at `api.openai.com`) goes through the Responses API
instead, because its reasoning models only take tools there; you don't set anything for that. The model has to support tool calling: one that refuses tools fails the run
with that reason on /admin and in `dashboard_refresh` (`last_try`). It never falls back to a run without
tools. Any other failure shows what the provider said.

Credentials, first match wins: workload identity federation, then `ANALYSIS_API_KEY_FILE`, then
(OpenAI-compatible only) no key. Each is handed to the SDK explicitly: a stray
`ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in the environment is never read and can't override
federation.

| Provider | Auth | Set |
|---|---|---|
| `anthropic` | federation (Kubernetes) | `ANALYSIS_WIF_TOKEN_FILE`, `ANALYSIS_WIF_RULE_ID`, `ANALYSIS_WIF_ORGANIZATION_ID`; optional `ANALYSIS_WIF_SERVICE_ACCOUNT_ID`, `ANALYSIS_WIF_WORKSPACE_ID` |
| `anthropic` | key file | `ANALYSIS_API_KEY_FILE` |
| `openai` | federation (Kubernetes) | `ANALYSIS_MODEL`, `ANALYSIS_WIF_TOKEN_FILE`, `ANALYSIS_WIF_PROVIDER_ID`, `ANALYSIS_WIF_SERVICE_ACCOUNT_ID` |
| `openai` | key file | `ANALYSIS_MODEL`, `ANALYSIS_API_KEY_FILE`; `ANALYSIS_BASE_URL` for anything but OpenAI |
| `openai` | none (local server) | `ANALYSIS_MODEL`, `ANALYSIS_BASE_URL` |

Install the matching extra: `analysis` (Anthropic's SDK) or `analysis-openai` (OpenAI's). The
container image has both.

## Money

`ANALYSIS_MONTHLY_BUDGET` is in **US dollars**, what the APIs bill in, per calendar month (UTC).
Default 10. Every response's token usage is priced and added up on the state volume
(`WOW_STATE_DIR`, else `ANALYSIS_STATE_DIR`). A run that would likely cross the budget doesn't
start, and a call that would cross it isn't made. The lanes go at once, so the check counts the
calls in flight at the dearest call of the run so far, and the run's first call goes alone to
measure one: a run passes the budget by at most what its calls in flight cost beyond that.

- **Anthropic:** prices are built in, from
  [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing), cache
  reads and writes included.
- **OpenAI-compatible:** endpoints charge what they like, so set
  `ANALYSIS_PRICE_INPUT_PER_MTOK` and `ANALYSIS_PRICE_OUTPUT_PER_MTOK` (USD per million tokens).
  Without both, tokens are counted, /admin says "cost unknown", and no money cap applies, so
  the endpoint needs `ANALYSIS_MONTHLY_TOKENS`: with neither prices nor a token cap the feature
  stays off and says what to set. A free local server says so on purpose with
  `ANALYSIS_MONTHLY_TOKENS=unlimited`. Set
  `ANALYSIS_PRICE_CACHED_INPUT_PER_MTOK` too: most of a run's prompt is cached, which OpenAI
  bills at a tenth of the input price or less, and without it the meter counts several times
  what you're billed.
- **`ANALYSIS_MONTHLY_TOKENS`** caps tokens instead, or as well: the cap for an endpoint with no
  prices, a local one included if you care about its GPU time.

What the server counts one run at on Anthropic before your install has finished one
(`RUN_GUESS_USD` in `wowstats/analysis/auto.py`, rounded up from `uv run --extra analysis python
tools/analysis_cost.py`: the system prompt and each lane's first message measured on the
synthetic test character, the rest a model of ten lane conversations of about six calls and a
synthesis of two, with prompt caching). With `ANALYSIS_LANE_MODEL` set, the dearer of the two
models counts. An OpenAI-compatible endpoint has no guess: its first run is held by the check
before every call.

| Model | One run | Runs for $50 |
|---|---|---|
| `claude-opus-5-5` (default) | $1.60 | 31 |
| `claude-sonnet-5-5` | $0.80 | 62 |
| `claude-haiku-5-5` | $0.05 | 1,000 |

A real character with months of play has a bigger database and more to ask about: count on the
top of that range until /admin shows your own numbers. The server uses its own average per
finished run for the budget check once it has one.

## Examples

### Docker with an API key

```bash
mkdir -p secrets && printf '%s' 'sk-ant-...' > secrets/analysis-key && chmod 600 secrets/analysis-key
```

Then in the full view's service (`deploy/compose/compose.yaml` already mounts `./secrets` at
`/run/wow-secrets`):

```yaml
      ANALYSIS_API_KEY_FILE: /run/wow-secrets/analysis-key
      ANALYSIS_MONTHLY_BUDGET: "20"
      # ANALYSIS_MODEL: claude-sonnet-5-5   # half the price of the default
      # ANALYSIS_LANE_MODEL: claude-sonnet-5-5   # the ten lanes only; the synthesis stays on ANALYSIS_MODEL
```

OpenAI instead: add `ANALYSIS_PROVIDER: openai` and `ANALYSIS_MODEL: <a model with tool
calling>`, plus the three prices (input, cached input, output) if you want the money cap.

### Ollama on the same host

```yaml
      ANALYSIS_PROVIDER: openai
      ANALYSIS_BASE_URL: http://ollama:11434/v1
      ANALYSIS_MODEL: <a model that supports tools>
      ANALYSIS_MONTHLY_TOKENS: "50000000"
```

No key. A small model tends to hand in findings the judge refuses: the run then keeps less.
What it keeps still had its numbers re-run and written by the server; whether its query
measures the right thing is the model's call, which a small model gets wrong more often
([how numbers get checked](../ai/asking.md#how-numbers-get-checked)).

### Kubernetes with workload identity federation

No key anywhere: the kubelet projects a short-lived service account token into the full view's
pod, and the server exchanges it for an access token. The SDK rereads the file at each exchange,
so rotation needs nothing.

Give the full view its own ServiceAccount and mount the token with the audience your provider
expects:

```yaml
spec:
  serviceAccountName: wow-ui-full
  containers:
    - name: ui
      env:
        - {name: ANALYSIS_WIF_TOKEN_FILE, value: /var/run/secrets/ai-token/token}
      volumeMounts:
        - {name: ai-token, mountPath: /var/run/secrets/ai-token, readOnly: true}
  volumes:
    - name: ai-token
      projected:
        sources:
          - serviceAccountToken:
              path: token
              audience: https://api.anthropic.com   # OpenAI: https://api.openai.com/v1
              expirationSeconds: 3600
```

The server checks the token's `aud` before it calls anyone, so a wrong volume says so on /admin
instead of an opaque 401. If you configured the provider with another audience, set
`ANALYSIS_WIF_AUDIENCE` to it.

**Anthropic** (Claude Console, Workload identity): a service account; a federation issuer with
your cluster's issuer URL (`kubectl get --raw /.well-known/openid-configuration | jq -r
.issuer`); a federation rule matching `sub` = `system:serviceaccount:<namespace>:wow-ui-full`
and audience `https://api.anthropic.com`. Then set `ANALYSIS_WIF_RULE_ID`,
`ANALYSIS_WIF_ORGANIZATION_ID` and, if the rule doesn't name one, `ANALYSIS_WIF_SERVICE_ACCOUNT_ID`.

**OpenAI** (Organization settings, Security, Workload Identity Provider): a provider with your
cluster's issuer URL and audience `https://api.openai.com/v1`; a service account mapping with
key `sub`, value `system:serviceaccount:<namespace>:wow-ui-full`, to a project service account
with only model access. Then set `ANALYSIS_PROVIDER=openai`, `ANALYSIS_MODEL`,
`ANALYSIS_WIF_PROVIDER_ID` and `ANALYSIS_WIF_SERVICE_ACCOUNT_ID`.

**A cluster whose issuer isn't on the internet** (most self-managed ones, k3s and RKE2
included) works with both: neither needs to reach it. Upload the cluster's keys instead,
`kubectl get --raw /openid/v1/jwks`: Anthropic's issuer in `inline` JWKS mode (the `keys`
array), OpenAI's provider with "Use uploaded JWKS for token verification" (the whole object;
OpenAI supports only that mode for self-hosted clusters). Both still compare the issuer URL with
the token's `iss`. When the cluster rotates its signing key (rare, usually an upgrade), upload
the new keys before tokens signed with it arrive, or every exchange fails.

Allow egress from the full view's pod to `api.anthropic.com` or `api.openai.com` on 443.

## Privacy

What the analysis tools answer about a player's characters goes to the provider you configured
when the server refreshes their analysis: their events and the names of other players their
game showed them, never Battle.net data. The in-app Privacy page says so, with your threshold.
With no provider configured it says the server sends nothing. With `ANALYSIS_AUTO=off` it says
nothing goes to it from here. Tell your friends before you turn it on.
