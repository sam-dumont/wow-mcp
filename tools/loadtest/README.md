# MCP load test

How many people can one `wow-forever-coach ui` serve over the MCP at once? This seeds
made-up accounts, logs each in through the real OAuth flow, and sweeps the
number of tool calls in flight while it reads the server's memory and CPU.

| File | Does |
|---|---|
| `accounts.py` | N synthetic accounts from the docs demo roster (`tools/fixtures`): a main and one alt each, renamed with invented names |
| `seed.py` | uploads them the way a friend's install does: proxy login, install code, installer's upload password, `POST /ingest` |
| `idp.py` | test-only OIDC provider; logs in whichever `loadtest-NNNN` the driver names |
| `sampler.py` | the ui process' RSS, peak, CPU and cgroup memory, as JSON (the server has no such endpoint on purpose) |
| `drive.py` | per account: DCR, `/authorize` with PKCE, consent, code exchange, one MCP session; then each level of the sweep for a fixed time |
| `report.py` | per level and per tool p50/p95/max, failures, peak memory, CPU; the verdict and what to change |
| `run_local.py` | all of it on loopback, for a laptop |
| `k8s/` | the staging run in a throwaway `wow-loadtest` namespace |

## The workloads

A level is N distinct accounts active at once, each with its own session and
one call in flight, `--think` seconds between calls (0 by default: the worst
case). `drive.py --workloads`:

| Workload | Accounts at level N | Mix |
|---|---|---|
| `browse` | 1..N, warm | character_summary 20, next_moves 15, gear 12, kb_search 12, plan_session 10, professions 10, prices 8, dungeons 8 |
| `analytics` | 1 and N - 1 no analytics call touched yet: cold | query_metric 45, play_sql 45, analysis_brief 10 |
| `uploads` | 1..N, browse's mix while they upload | one account uploads every `--upload-every` s (20, the publish interval), all of them at once halfway |
| `sessions` | 1..N online, the rest idle | per online account: an upload every `--session-upload-s` (300, the shipper's), one call of browse's mix every ~`--session-call-s` (1,000, random), the private page once |

`query_metric` and `play_sql` are fresh: the limit and a probe literal change
every call, so no answer is the cache of the same text. Account 1 carries the
703,150-event history (`seed.py --large 1 --histories 15`); the report splits
its calls from the typical ones. The browse weights are an estimate: the live
counts are in the `mcp_call` log lines ([What the logs show](../../docs/mcp.md#what-the-logs-show)),
pass them with `--mix`.

### People playing: the think-time profile

`browse`, `uploads` and `analytics` sweep how many callers the server holds
with no pause between calls. `sessions` asks the capacity question instead:
can one server carry 50 registered players with 10 of them online? It runs
one level (`--levels 10`) for `--duration` seconds, the length of a session.
Each online account starts at a random point in its first upload interval,
then:

- uploads its next held-back part every 300 s, as the shipper does;
- makes one MCP call of the browse mix after a random wait of 1,000 s on
  average (6.8 calls a day per account over a 2 h session, the live count
  in the capacity plan);
- opens the private page once in its first 300 s: `/`, then the first tab's
  answers for its character (`drive.PAGE`, `drive.PAGE_CHAR`), recorded as
  one `dashboard` call;
- while an upload isn't in its `character_summary` yet, asks for it every
  15 s (`(probe)` in the per-tool table), which times when the upload shows.

The other 40 accounts are logged in and settled, then left alone: the
server's market pass and daily rebuild are their only load.

    uv run python tools/loadtest/drive.py ... --accounts 50 --workloads sessions --levels 10 \
        --duration 3600 --hold 1200 --parts 100 --ui ... --proxy-secret-file ...

It passes with no failed call and the plan's three criteria
(`report.BUDGETS["sessions"]`): every upload shows within 180 s,
plan_session's p95 is under 20 s, and the server uses under 1.6 of its 2
cores on average over the session. An hour gives each online account 12
uploads and about 4 calls: about 4 plan_session calls in all, so their p95
is near their max. Run 2 h for more.

## What counts

Every answer is judged (`drive.judge`). A call fails on a transport error, a
timeout (`--timeout`, 180 s), a non-200, a JSON-RPC error, an `isError`
answer (a refusal of this valid workload too, and the server's "answer still
building" after its 55 s wait), an `error` or `refused` in a successful
payload, an `error` inside it (a partial answer), a character of another
account, a value that disagrees with the same question's first answer on the
same data (`play_sql` must also return its own probe), and a
`character_summary` still on the old data 180 s after an upload was
acknowledged. Before the sweep every account answers one
`character_summary`; that answer is its baseline.

The report flags missing telemetry: sampler gaps, no cgroup working set,
peak, throttling, OOM or I/O readings, answers without `as_of`.

## Budgets

Set before the staging run ([sam-dumont/wow-mcp#825](https://github.com/sam-dumont/wow-mcp/issues/825)) in `report.BUDGETS`, not moved after it:

| Workload | p95 | p99 | max | other |
|---|---|---|---|---|
| browse (reads) | 2 s | 5 s | 30 s | |
| plan_session, in browse and uploads | 20 s | | 45 s | a compute call: 10-17 s at one account in the smoke |
| analytics | 30 s | | 90 s | a cold call included |
| uploads (reads) | 5 s | 15 s | 55 s | ingest ack p95 10 s; every upload shows in 180 s |
| sessions | | | | plan_session p95 20 s; every upload shows in 180 s; CPU under 1.6 cores on average |

Before each level the driver waits until the server has used under
`--quiet-cpu` cores (0.3) for 30 s, at most `--quiet-max` seconds (120): the
rebuilds after the seed or the last level's uploads are done, so every level
starts from the same state. A level that starts before that reports the
backlog it started with (`backlog_cores`). The
first staging run without this wait failed browse at one account while 64
accounts' answers were still rebuilding (p95 10.8 s, max 44 s); its second
repeat, on a quiet server, passed (p95 1.8 s).

A level passes with no failed call, every budget of its workload held, the
cgroup working set under 85% of the limit (1.05 GiB free of 7 GiB), no
restart and no OOM kill, in every one of its `--repeats` runs. A workload
stops rising at its first level that doesn't pass.

## On a laptop

```sh
uv run python tools/loadtest/run_local.py --accounts 5 --alts 0 --roster-offset 4 \
    --levels 2,3,5 --duration 30 --out /tmp/lt
```

About five minutes: the five shortest histories, no alts, the browse
workload. It checks the tool,
not the capacity: a laptop is not the 7 GiB pod. With the longest history
(Nibbet's, `--roster-offset 0`) one person's prepared answers took 337 s to
rebuild after the upload on a laptop, at about one core, while the other
accounts' calls answered "Rebuilding" for minutes, so the settle phase alone
outlasts five minutes; at 50 accounts in staging,
expect it to take a while (`--settle-timeout`, 6 h).

## Staging (Kubernetes)

```sh
IMAGE=ghcr.io/sam-dumont/wow-forever-coach-mcp:<tag>@sha256:<digest> NODE=<node> tools/loadtest/k8s/up.sh
kubectl delete namespace wow-loadtest
```

`NODE` pins the server to one node with memory headroom; `POOL=key=value`
keeps every test pod on nodes with that label (default: any Linux node). The server gets
production's image, resources (2 CPU, 7 GiB, enforced) and tuning env.

From a shell with only `kubectl`, the launch runs in the namespace as a Job
(`k8s/launch-job.yaml`), so every test pod has a controller and can be
rescheduled. The Job fetches `k8s/launch.sh` at `REF` and does the rest,
with its settings from a ConfigMap:

```sh
kubectl create namespace wow-loadtest
kubectl -n wow-loadtest create serviceaccount launcher
kubectl -n wow-loadtest create rolebinding launcher --clusterrole=admin --serviceaccount=wow-loadtest:launcher
kubectl -n wow-loadtest create configmap wow-loadtest-launch --from-literal=IMAGE=<image> \
    --from-literal=NODE=<node> --from-literal=REF=main
kubectl create -f https://raw.githubusercontent.com/sam-dumont/wow-forever-coach-mcp/main/tools/loadtest/k8s/launch-job.yaml
kubectl -n wow-loadtest logs -f job/wow-loadtest-launch     # ends with the driver's report
```

`ACCOUNTS` (64), `LEVELS` (1,2,4,8,15), `DURATION` (180, whole seconds),
`WORKLOADS`, `REPEATS` (2), `LARGE`, `EXCLUDE`, `END_DAY` and `DEADLINE` go
in as more `--from-literal`. To run again, delete the Job and the ConfigMap
first. `up.sh` is the same from a laptop.

### A short run

The capacity question with 30 minutes of load (`sessions`, see "People
playing" above), with a 30-minute session:

```sh
kubectl -n wow-loadtest create configmap wow-loadtest-launch --from-literal=IMAGE=<image> \
    --from-literal=NODE=<node> --from-literal=ACCOUNTS=50 --from-literal=WORKLOADS=sessions \
    --from-literal=LEVELS=10 --from-literal=REPEATS=1 --from-literal=DURATION=1800
```

The launcher's log starts with the planned load and the driver's cap; the
driver's log starts with its plan and the time it will end by:

    load 1800 s; driver capped at 5400 s, its Job at 6000 s; the seed comes first (up to 3 h)
    plan: 1800 s of load (1 workload(s) x 1 level(s) x 1 x 1800 s); at most 5400 s wall (1.5 h), ending by 15:42 UTC

Two caps keep any run short:

- Before each level the driver waits at most `--quiet-max` (120 s) for the
  server to go quiet. Past it the level starts anyway, and the report lists
  the CPU backlog (cores over the last 30 s) it started with.
- `--deadline` (`DEADLINE`) caps the driver's wall time, logins and settle
  included, at the requested load (workloads x levels x repeats x
  `DURATION`) plus an hour. A level that would end past it is skipped, the
  report still gets written and marks the result a lower bound. The drive
  Job's `activeDeadlineSeconds` is that cap plus 600 s, for the fetch and
  the report.

`launch.sh` (and `up.sh`) makes test-only secrets in the namespace, the friends list for the
accounts, a throwaway VictoriaLogs (`k8s/victorialogs.yaml`), the
server (`k8s/server.yaml`: production's image, resources and tuning env,
state on an emptyDir; the identity provider and the sampler as sidecars), then runs `k8s/seed-job.yaml` and, once it completed,
`k8s/drive-job.yaml`, whose log ends with the report. The pods fetch
`tools/loadtest` from the repo at `REF` (default `main`), so the namespace
needs egress to codeload.github.com.

## Replaying a single upload

Run this from a checkout with the test dependencies installed. It builds the
full dashboard over 15 copies of the Recorder and fight history, then adds a
single position event before each subsequent rebuild.

```sh
uv run python -m tools.loadtest.rebuild_perf uploads --histories 15 --updates 2
```

With the v0.16.7 fixture the first build reads 703,150 events and produces
53 answers. Each line reports wall time and the SHA-256 of the entire answer
set. Compare the same upload number across revisions. The replay also checks
each analysis lane for errors. In v0.16.7 the route lane could hit DuckDB's
query limit inside a successful top-level answer.

Use a fresh process for each revision. The memory readings are high-water
marks since process start, including fixture seeding. To test a Linux hard
cap, run the replay in a container with equal `--memory` and `--memory-swap`
limits and a fixed CPU count. Use disk-backed storage for the fixture, state
folder and SQLite scratch files. The process RSS and the cgroup's memory
peak are separate readings.

The first memory pass (`fb0693e5`) ran single-character SQLite replays with two Linux container
CPUs, swap disabled and a 400 MiB tmpfs at `/tmp`. Times cover the dashboard
rebuild after the event was appended. Fixture setup and HTTP transfer are
outside the timer.

| Events before upload | Container limit | First build | Next uploads | Complete answers |
| ---: | ---: | ---: | ---: | --- |
| 703,150 | 1.25 GiB | 69.69 s | 37.28 s, 35.74 s | 53 on each build |
| 703,150 | 1.125 GiB | 79.69 s | — | 50 on first build |
| 235,850 | 1 GiB | 29.25 s | 11.85 s | 53 on each build |

At 1.125 GiB the long replay lost overview, plan and dungeons. At 1 GiB an
experimental configuration finished the long first build, then the kernel
killed the process on the next upload. For parity we compared each long
build with the same build on v0.16.7 with extra DuckDB query memory so the
reference route calculation could finish. These measurements cover one
character and one upload at a time.

A separate back-to-back run used the same 703,150-event fixture, a 2 GiB
limit and two one-event uploads. Peak RSS covers all three builds.

| Revision | First build | Next uploads | Peak process RSS | Route calculation |
| --- | ---: | ---: | ---: | --- |
| v0.16.7 | 69.30 s | 36.88 s, 36.86 s | 2,096 MiB | Failed all three times |
| `fb0693e5` | 59.88 s | 31.92 s, 32.39 s | 1,203 MiB | Matched reference all three times |

Both cgroups reached 2,048 MiB including file cache. On the changed code,
refreshing the event cache took 0.25 s per subsequent upload. Rebuilding
the analytical copy took 18.1–18.5 s, including 9.3–9.6 s of preparation
and 6.2–6.3 s to populate DuckDB.

## Live MCP questions and dashboard reads

Run a private SQLite fixture with the MCP and test extras installed. Both HTTP
listeners bind to loopback. The run writes its own plans and temporary state.

```sh
uv run python -m tools.loadtest.live_perf --histories 15 --rounds 3 --overlap
```

The replay times the first live metric before the dashboard exists, then builds
the dashboard with MCP enabled. Each round calls eleven MCP tools, reads
five dashboard endpoints, then asks for head-slot gear options. With `--overlap` it appends a position and issues
three requests during the rebuild. Each row reports elapsed seconds, CPU seconds
in the parent process, process peak RSS and, for answers, a payload hash. Wall
time includes HTTP and child work. Parent CPU excludes the SQL worker. Compare
corresponding calls across fresh processes (plans and runs write state).

On the 703,150-event fixture with two CPUs, a 2 GiB limit and swap disabled:

| Operation | Baseline `fb0693e5` | With live-query and planner changes |
| --- | ---: | ---: |
| First live guide metric in a fresh service | Memory error after 34.6 s | Answer in 42.67 s |
| Repeated live guide metric | Memory error on all 3 calls | 40–41 ms on the last 2 calls |
| SQL grouped by level immediately after that metric | 6.56–6.59 s on repeats | 4.8–4.9 ms on repeats |
| Second and third two-hour session plans | 3.04–3.16 s | 109–116 ms |
| Parent CPU for the second and third plans | 3.84–4.02 s | 0.109–0.117 s |
| Highest parent RSS in the HTTP sweep | 1,653 MiB | 1,252 MiB |

All 45 HTTP/MCP payloads that succeeded on both versions had identical hashes.
Full gear advice took 129–133 ms and head-slot acquisition options took
165–191 ms on the changed code. The guide metric exercises active time and
skill-ups grouped by guide. During a separate overlapping upload at 2 GiB,
the stored summary took 13 ms and KB search took 5 ms. The SQL question needed the new character workspace and
took 33 s. The rebuild completed with all 82 dashboard and MCP answers.

The repository's separate Chromium demo (`tests/test_page_speed_browser.py`)
reached the settled Overview in 21.00 s from an empty server and 0.095 s warm.
Its last response arrived at 20.69 s cold and 0.045 s warm. The warm page read
four API paths and triggered zero storage reads, analytical copies or semantic
queries.

### Rebuilds and the memory floor

In a separate paired 2 GiB replay with MCP disabled, all 53 dashboard answers
matched on the cold build and both one-event updates. The times below are
single runs. CPU is for the parent process.

| Operation | Baseline wall | Changed wall | Baseline CPU | Changed CPU |
| --- | ---: | ---: | ---: | ---: |
| Cold rebuild | 69.34 s | 67.92 s | 73.81 s | 70.70 s |
| First one-position update | 35.54 s | 35.52 s | 39.00 s | 38.03 s |
| Second one-position update | 36.53 s | 34.92 s | 40.28 s | 36.16 s |

Rebuild-only peak parent RSS was 1,196 MiB before and 1,206 MiB after. Both
updates recomputed 49 of 53 answers. The character page took 21.6–21.8 s,
including its analytical copy. Both the page and live queries still need
the full character history to prepare a new snapshot.

Ride detection now walks adjacent positions as it reads them. On the fixture's
665,895 Recorder events, its extra peak process RSS in isolation fell from
142 MiB to 4 MiB. CPU fell from 0.498 s to 0.415 s. Both runs found 270 rides.

Use disk-backed scratch for long histories (the image sets `SQLITE_TMPDIR=/data`).
At 1,152 MiB, the final cold build and two updates took 66.14 s, 36.03 s and
37.19 s. All 159 answer hashes matched the 2 GiB control. At 1 GiB, an early
replay completed all three rebuilds, but repeat runs got OOM-killed. Streaming ride detection allowed the first update to finish in the
last run. The second update still hit the cap. Sorting the input fingerprint
on disk and limiting glibc's arenas to two also failed to make the three
builds reliable. The mixed live workload above ran at 2 GiB.

### Sharing work between a fresh SQL question and a dashboard rebuild

This pass uses the same 703,150-event fixture and compares against
`5d3479db`. The mixed run starts two local HTTP listeners, asks a fresh
guide metric, builds all 82 dashboard and MCP answers, appends one Recorder
position and asks three questions while the dashboard rebuilds. The clock
and event stream are fixed. The HTTP client hashes each answer, and the
dashboard replay hashes the entire answer set at each revision.

* The live workspace can hand the ongoing page build one disk-backed SQLite
  copy of the prepared events. A reader must match the store, tenant,
  character, event-cache revision, route and map frames. It still applies
  its own clock, gear and prices. A page that gets no live question creates
  no extra disk copy for this handoff. In the overlap trace the dashboard's
  preparation fell from 11.82 to 2.37 seconds once it could take the live
  reader's work.
* The live SQL validator and worker share the SQLite column types from their
  snapshot. SQLite permits several types in a column, so the first pass
  still checks the values. Both DuckDB connections get the same types.
* The session calculation walks chronological Recorder events once. An
  isolated before/after on 665,895 events produced the same 55,935 minute
  buckets in 4.45 and 0.30 CPU seconds. Splitting those buckets into 510
  sessions took 61 and 42 ms. The character and journal views each reuse
  their session boundaries.
* A cold dashboard previously decoded the bundled knowledge file five times
  (1.47 MB compressed, 13.54 MB of JSON per read). Map frames, NPC names, NPC ranks and item-started quests
  now share compact indexes. The search builder supplies its own decoded
  documents when it runs first. With map frames requested first, search
  reads the bundle a second time.
* At 1 GiB, a diagnostic build initially had 139 MiB of headroom while an
  obsolete DuckDB copy sat idle. Closing it and trimming the allocator
  raised this to 231 MiB. On the next update those figures were 112 and
  199 MiB. Large rebuilds now budget for the new DuckDB while SQLite is
  still open. Requests already using the previous copy keep it until they
  finish.

| 2 GiB mixed workload | Previous wall | Changed wall | Previous parent CPU | Changed parent CPU |
| --- | ---: | ---: | ---: | ---: |
| First live guide metric | 41.11 s | 41.73 s | 38.08 s | 38.69 s |
| Cold dashboard after the first metric | 54.53 s | 53.70 s | 59.13 s | 58.37 s |
| Dashboard rebuilding during live questions | 64.34 s | 54.18 s | 65.46 s | 54.98 s |
| Fresh SQL during that rebuild | 23.40 s | 24.51 s | 20.94 s | 21.55 s |

These are single observations on two CPUs. The table uses the repeated
control taken after the test suite finished. The first control took 66.52 s
for the overlapping rebuild and 25.28 s for SQL. The CPU figures are
process-wide. The overlapping rows include some of the same work and cannot
be added. The stored summary and KB search took 8 and 4 ms on the changed
code. Peak parent RSS was 1,348 MiB in the repeated control and 1,355 MiB
after the change. Both 82-answer dashboard snapshots and all four live MCP
bodies matched both controls. A single position caused 72 answers to be
recomputed. Only 30 response bodies changed. Character-wide dependencies
account for much of the remaining invalidation.

At 1 GiB with swap disabled, two independent dashboard-only containers
completed the cold build and both one-event updates. Each returned 53
answers every time with all analysis lanes present. All 318 individual
hashes matched the 2 GiB reference. The quieter repeat took 63.59, 35.83
and 38.29 seconds. The first run overlapped the host test suite and took
106.51, 60.80 and 57.14 seconds. A separate 1,152 MiB container also
matched the reference on all three builds.

A small live query worker gets a 128 MiB allowance above its startup
address space. On the isolated snapshot the guide metric failed on
three of three fresh workers with glibc's default arenas. With two arenas
it passed three of three, under the same query limits and with the same
SQL. This also avoided keeping a second, hourly guide index, which passed
the isolated query but still occasionally lost coverage on the MCP replay.
The full 1 GiB service returned the same guide metric, including coverage,
as the 2 GiB control in 41.88 s.

The cold metric alone and a full mixed service have different limits. The
1 GiB service was OOM-killed during its next 82-answer dashboard, before
the upload. Sampling found 939–991 MiB of anonymous memory while generating
the character summary, Overview and fights. Evicting a whole idle live
workspace in a diagnostic run recovered just 17 MiB and the process still
died. The 1.5 GiB mixed replay completed both 82-answer snapshots and the
four live questions with the 2 GiB hashes.

At 1.25 GiB the dashboard and the stored live answers were complete, but
fresh SQL during the upload hit worker admission: 183 MiB available,
276 MiB required. The MCP returned a JSON error in a successful transport
response. The load test now checks for that error as well as hashing the
dashboard and tool bodies. A separate prototype closed the matching obsolete
copy before the worker tried again. That left 254 MiB free, still short of
the same 276 MiB reservation. The prototype was dropped. The final 1.5 GiB
replay had 412 MiB available against a 324 MiB reservation and matched all
164 dashboard answer hashes and all four live responses.

Two alternatives made the SQLite-to-DuckDB copy quicker in isolation.
Committing each whole table at once exhausted DuckDB's memory allowance on
the 1,152 MiB replay, leaving 11 of 53 answers. Increasing the Arrow batch
from 2,000 to 32,000 saved about 0.2 s and added 187 MiB of peak process
RSS in the isolated conversion. The service keeps the smaller batches.

### A live question, then the dashboard ([sam-dumont/wow-mcp#822](https://github.com/sam-dumont/wow-mcp/issues/822))

The handoff above only worked when the dashboard build was already running.
With a live question first and the dashboard after it, each did the whole
preparation of the same snapshot, 14.7 to 15.3 s apiece at 2 GiB. A live
workspace now leaves its first stage for the next page build of the same
event cache when no build is running, for as long as the workspace may idle
(900 s). The key is the same as the handoff's: store, tenant, character,
snapshot number, route and map frames. A later write or delete makes a new
snapshot, so the dashboard works its own out and the left stage is closed.
Clock, gear and prices are still applied per consumer.

`live_perf --histories 15 --rounds 1 --overlap`, GitHub runner, 2 CPUs,
swap off, base and head alternated, 3 runs each:

| | Base | Head |
| --- | ---: | ---: |
| 2 GiB: first live metric | 66.7 s (66.1-69.0) | 68.8 s (65.7-69.8) |
| 2 GiB: dashboard after it | 95.2 s (93.9-95.9) | 78.0 s (76.1-78.4) |
| 2 GiB: dashboard parent CPU | 107.4 s | 90.1 s |
| 2 GiB: overlap rebuild | 94.7 s | 93.9 s |
| 1.5 GiB: first live metric | 106.5 s | 109.1 s |
| 1.5 GiB: dashboard after it | 152.1 s (151.1-155.9) | 122.2 s (121.7-122.4) |
| 1.5 GiB: dashboard parent CPU | 169.4 s | 139.8 s |
| 1.5 GiB: overlap rebuild | 147.7 s | 145.5 s |

Medians, ranges in brackets. The dashboard's preparation count went from 1
to 0 in every head run: it took the left stage. Its 17 DuckDB mirrors
stayed. Every run, base and head, gave the same 82 dashboard hashes at
both revisions and the same four live responses (one set at 2 GiB, one at
1.5 GiB). Peak RSS was unchanged: 1,272-1,288 MiB for the 2 GiB
dashboard, 1,336-1,355 MiB at 1.5 GiB, no OOM kill.

The other orders, head only, one run each at 2 GiB:

* Dashboard first: the dashboard prepares (20.4 s) and the live metric
  after it prepares again (20.2 s), then leaves its stage, which expires
  unused. No change from before.
* A quiet dashboard with no live reader: one preparation (16.2 s), nothing
  left, nothing held. No extra work.

The trade-off is disk: a left stage is a temporary SQLite file, 226 MiB on
this fixture, one per store and tenant, held until the next page build
takes it or the workspace's idle time is up. A new left stage replaces and
closes the previous one.

## From a game save to a fresh answer

`save_trace.py` times one save end to end: it writes a Polestar.lua with a
gold amount no earlier trial used, runs the real shipper the way launchd's
WatchPaths does (5 s quiet wait, archive, extract, spool, POST /ingest), lets
the server's scheduled rebuild pick it up, and polls four clients until they
show that gold: an MCP session held open, a new MCP session per poll, a
Chromium page reloaded in one context and a new context per poll. Account 2
calls `character_summary` the whole time. Shipper and server stamp the same
host clock, so there is no skew to correct. It runs in CI, not on a laptop:

    git commit --allow-empty -m "Trace saves" -m "Perf-Bench: save_trace --accounts 5 --idle 8 --concurrent 4" -m "Perf-Runs: 3"
    git push origin HEAD:perf/<name>

`perf.yml` puts the server in a 2 GiB cgroup on CPUs 0-1 with swap off, and
the clients on CPUs 2-3. Each run writes `results.json` (every sample and
trace line) and `summary.md`.

Run 49027996720 (3 runs, `ubuntu-latest`, 4 CPUs, loopback, SQLite store,
5 seeded accounts) pooled 24 idle and 12 concurrent trials per client:

| Trial | Client | n | Median save to visible | p95 | Max |
| --- | --- | ---: | ---: | ---: | ---: |
| idle | browser, warm | 24 | 11.32 s | 12.57 s | 12.74 s |
| idle | browser, cold | 24 | 11.49 s | 12.64 s | 12.76 s |
| idle | MCP, warm | 24 | 20.70 s | 21.93 s | 23.10 s |
| idle | MCP, cold | 24 | 20.77 s | 22.07 s | 23.20 s |
| concurrent publish | browser, warm | 12 | 30.16 s | 49.44 s | 49.44 s |
| concurrent publish | browser, cold | 12 | 30.44 s | 49.60 s | 49.60 s |
| concurrent publish | MCP, warm | 12 | 38.75 s | 58.99 s | 58.99 s |
| concurrent publish | MCP, cold | 12 | 38.86 s | 59.28 s | 59.28 s |

Where an idle save's time goes (medians): 5.20 s is the shipper's own quiet
wait, 0.05 s is archive, spool, upload and acknowledgement, 0.71 s from the
acknowledgement to the build starting, and the rebuild is the rest. The
browser shows the new gold 5.34 s into a 15.31 s build, when the overview
page is written; MCP answers only once the whole build is done (14.62 s in).
So the rebuild dominates for MCP and is half of the browser's wait. With
three other accounts publishing their whole history at the save, the build
waits 16.82 s for the builder before it starts, which becomes the largest
stage. Time not covered by a traced stage was 0.00 s at the median in every
row. Warm and cold clients differ by under 0.3 s.

A duplicate replay of everything account 1 had sent was acknowledged in
0.46-0.55 s, stored 0 new events, started no rebuild and left the answers
unchanged. Account 2 made 1,777 `character_summary` calls during the
trials: median 0.039 s, p95 0.244 s, max 0.798 s, none failed and none
showed account 1's character. The server cgroup peaked at 1,196-1,288 MiB
and used 624-686 CPU seconds per 10-minute run, with no OOM kill.

## The slowest calls at five callers ([sam-dumont/wow-mcp#823](https://github.com/sam-dumont/wow-mcp/issues/823))

`run_local --accounts 5 --alts 0 --roster-offset 4 --levels 2,3,5
--duration 30` on a GitHub runner (2 CPUs for the server), 3 runs per
revision, base and head alternated. Each `mcp_call` log line now carries
`stages`: seconds and counts for the waits and builds a call went
through (thread queue, the workspace and copy build locks, workspace and
copy builds and why, plan inputs, event refresh, waiting on the rebuild).
`tail_report.py` turns a run's server log into per-tool percentiles,
stage medians and the 15 slowest calls with their stages.

Two findings changed the code:

* The CI server never saw its 2 GiB cgroup: the budget read
  `/sys/fs/cgroup/memory.max`, which is the root's outside a container.
  It now reads the process's own cgroup from `/proc/self/cgroup`. Inside
  a container the two are the same, so a deployed server is unchanged.
* With no limit the budget kept 4 analytical copies. Five people's
  characters took turns closing each other's copy, and a third of
  `plan_session`'s calls at five callers built one again (up to 7.3 s).
  With no limit it now keeps the split's most, 8.

No memory limit (the laptop case of the issue):

| | Base | Head |
| --- | ---: | ---: |
| Calls in the 3 levels | 316-468 | 403-495 |
| All calls p95 | 3.3-6.3 s | 2.7-3.7 s |
| All calls p99 | 17.4-21.0 s | 17.0-17.6 s |
| `plan_session` p95 | 7.2-20.9 s | 4.8-5.4 s |
| `plan_session` max | 21.0-25.3 s | 15.9-16.2 s |
| Server CPU | 277-304 s | 273-285 s |
| Failed calls | 0 | 0 |

The same-account control (`--accounts 1`, one copy) did not move: p95
3.4-4.0 s against 3.6-4.0 s, `plan_session` max 11.2-12.7 s against
11.1-12.6 s. The gain is the copies no longer closing each other.

What is left in the tail is `analysis_brief`, 24-35 s at most: 8.6-19.4 s
waiting for the process-wide workspace build lock, and 10-30 s waiting
for the rebuild's facts (`wait:rebuild`). The lock keeps one workspace
build in memory at a time. It is unchanged here.

With a rebuild under the callers (`--rebuild-during`: 600 of account 1's
events sent once each pass settled, no limit, two passes per server, 3
runs): 2,179-2,605 calls, p95 1.1-1.2 s, p99 2.5-3.1 s, max 21.2-24.2 s,
none failed, peak 1,304-1,436 MiB.

At 1.5 GiB and 1.25 GiB (two passes, cold then warm, 3 runs each) the
split allows 3 copies for 5 people. 52-76 copies were built again past
that cap per run, `plan_session` peaked at 10.1-11.8 s (1.5 GiB) and
8.8-11.3 s (1.25 GiB), and no call failed: this workload's tools sent no
fresh SQL during an upload, so the worker admission refusal of the mixed
replay did not come up. Peak 1,261-1,378 MiB at 1.5 GiB, 1,216-1,280 MiB
at 1.25 GiB, no OOM kill.

The 1.5 GiB mixed replay (`live_perf --histories 15 --rounds 1
--overlap`, swap off) gave the same 82 dashboard hashes at both revisions
and the same four live responses as main.

### A rebuild after one upload ([sam-dumont/wow-mcp#765](https://github.com/sam-dumont/wow-mcp/issues/765))

`rebuild_perf answers` builds the dashboard with the MCP's answers over
15 histories (703,150 events), then makes one write of each kind
(`--kinds`, default position, fight, gear, late, delete, unknown) and
reports each rebuild: per answer, whether it was worked out again and its
own wall and CPU seconds, then the build's line with the copy builds,
walks taken and mirrors started from the last one. It ends with a forced
full rebuild in a fresh App and lists the answers that differ from it,
each with the first JSON paths where it differs and both values.

Before [sam-dumont/wow-mcp#765](https://github.com/sam-dumont/wow-mcp/issues/765) the character's analysis copy was a third of every rebuild
after one save, and almost all of it was the same work again: the prep
walked every Recorder record (about 10 s) and DuckDB loaded every table
(about 10 s), where only the last session had new rows. Now:

* The walk keeps its finished sessions (`prep.WalkStage`): their rows in
  a SQLite file and the walk's state where the last session begins. The
  next build takes them while everything the walk read for them is the
  same (those records, map frames, zone maps, level marks and dungeon
  runs up to them, the route, and a session still starting after them),
  and walks the rest.
* The mirror starts from the last build's DuckDB file
  (`duck.mirror_since`). Per table, rows up to the last build's are
  compared with that build's SQLite file, value and storage type; equal,
  only the rows after are loaded, else the table is loaded again whole.
  A column whose DuckDB type would change means a full mirror.

Both are large histories only (`prep.DISK_HISTORY_ROWS`), kept per
character apart from its copy, up to the copy cap.

`rebuild_perf answers --histories 15 --kinds position,fight`, GitHub-hosted
runner, server in a 2 GiB cgroup on 2 CPUs, swap off, base and head
alternated, 3 runs each, medians:

| | Base | Head |
| --- | ---: | ---: |
| First build | 117.8 s | 120.0 s |
| Rebuild after one position | 63.2 s | 50.3 s |
| its parent CPU | 70.8 s | 57.0 s |
| its analysis copy (`character_summary`) | 35.6 s | 21.6 s |
| Rebuild after one fight | 63.4 s | 50.2 s |
| Peak RSS | 1,234 MiB | 1,184 MiB |

Every step gave the same answer set hash at both revisions. The forced
full rebuild differs from the incremental one in the same three MCP
answers at both revisions (inventory, players, route_reference): not this
change. It was their `as_of`, the newest event of the character's
snapshot. A position or fight write moved it, but not what these three
read, so the rebuild kept them with the old time. A stored answer now
takes `as_of` as a footnote of its own, worked out again on every write
to the character (`tools.footer`). The cgroup peak, page cache included, reached the 2 GiB cap on
head (2.01-2.08 GB on base); no OOM kill. Disk: per character, the
kept walk, the last build's SQLite file and a DuckDB file, in
`SQLITE_TMPDIR`.

`live_perf --histories 15 --rounds 1 --overlap`, same setup: all 23 hashed
calls (82 dashboard answers, live responses) equal in all six runs. The
overlap rebuild's parent CPU went from 128.2 s to 118.4 s; its wall stays
at about 129 s, since the live SQL question it overlaps builds its own
workspace prep.

### A typical account's upload, next to the large one

`rebuild_perf answers --account N` seeds the load test's account N instead
of the demo character: its main and one alt of the demo roster, renamed,
as [sam-dumont/wow-mcp#825](https://github.com/sam-dumont/wow-mcp/issues/825)'s typical accounts (`accounts.account_lines`). Account 5's main has
the median history of the nine (23,818 events with its alt). A kind of
write the account has no row of stops the run (the roster's alts carry no
`wow-fight` rows: use `position,gear`).

`perf.yml`, GitHub-hosted runner, the run in a 4 GiB cgroup on 2 CPUs,
swap off, 3 runs each, medians (the three runs within 3% of each other):

| | Typical (`--account 5`) | Large (`--histories 15`) |
| --- | ---: | ---: |
| Events | 23,818 | 703,150 |
| Answers in the set | 120 | 83 |
| First build, cold process | 51.1 s (52.1 CPU-s) | 179.7 s (193.4 CPU-s) |
| Rebuild after one position | 9.9 s, 10.4 CPU-s | 71.5 s, 83.5 CPU-s |
| its answers worked out again | 56 of 120 | 73 of 83 |
| Rebuild after one gear write | 9.1 s, 9.5 CPU-s | 69.0 s, 81.2 CPU-s |
| Forced full rebuild, warm process | 22.5 s, 23.2 CPU-s | 51.7 s, 63.5 CPU-s |
| Peak RSS | 794 MiB | 1,180 MiB |

CPU-s is the parent process' CPU time (DuckDB's threads included; no
worker process: `WOW_BUILD_WORKERS=0`). Parity with the forced full
rebuild held in all six runs (0 mismatched).

At one upload every 300 s (the shipper's interval), an online player costs
0.035 of a core on the typical account and 0.28 on the large one. Ten
typical players online is about 0.35 of a core of rebuilds, not the 1.3
the restart builds (17 to 69 s per full build) suggested: an upload's
rebuild works out about half the answers of a typical set, and the cold
first build includes the process loading its catalogs.

```sh
uv run python -m tools.loadtest.rebuild_perf answers --account 5 --kinds position,gear
```
