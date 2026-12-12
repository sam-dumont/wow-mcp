# MCP load test

How many people can one `wow-stats ui` serve over the MCP at once? This seeds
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

## The tool mix

`drive.py` MIX: character_summary 20, next_moves 15, gear 12, kb_search 12,
plan_session 10, professions 10, prices 8, dungeons 8, analysis_brief 5. An
estimate: the live counts are in the `mcp_call` log lines
([Monitoring](../../docs/self-host/monitoring.md)), e.g.
`_time:30d event:mcp_call | stats by (tool) count()`. Pass them with
`--mix '{"character_summary": 120, ...}'`.

## What counts

A call fails on a transport error, a non-200, a JSON-RPC error, or the
server's "answer still building, try again" after its 55 s wait. A tool's
own refusal (`isError`, say a second analysis driver) is an answer. Before
the sweep every account must answer one `character_summary`: after an upload
the server rebuilds each person's prepared answers, and the sweep measures
the steady state.

A level holds with no failed call, no restart (an OOM kill restarts the
container) and peak memory under the limit. The safe concurrency is the
highest level that held with every level below it holding.

## On a laptop

```sh
uv run python tools/loadtest/run_local.py --accounts 5 --alts 0 --roster-offset 4 \
    --levels 2,3,5 --duration 30 --out /tmp/lt
```

About five minutes: the five shortest histories, no alts. It checks the tool,
not the capacity: a laptop is not the 7 GiB pod. With the longest history
(Nibbet's, `--roster-offset 0`) one person's prepared answers took 337 s to
rebuild after the upload on a laptop, at about one core, while the other
accounts' calls answered "Rebuilding" for minutes, so the settle phase alone
outlasts five minutes; at 50 accounts in staging,
expect it to take a while (`--settle-timeout`, 6 h).

## Staging (Kubernetes)

```sh
IMAGE=ghcr.io/sam-dumont/wow-mcp:<tag>@sha256:<digest> tools/loadtest/k8s/up.sh
kubectl delete namespace wow-loadtest
```

From a shell with only `kubectl` (the lab MCP: argv only, no stdin, short
argv, no egress from the caller), four short commands; the pod fetches
`k8s/launch.sh` at `REF` and does the rest:

```sh
kubectl create namespace wow-loadtest
kubectl -n wow-loadtest create serviceaccount launcher
kubectl -n wow-loadtest create rolebinding launcher --clusterrole=admin --serviceaccount=wow-loadtest:launcher
kubectl -n wow-loadtest run launch --image=alpine/k8s:1.31.4 --restart=Never \
    --overrides='{"spec":{"serviceAccountName":"launcher"}}' --env=IMAGE=<image> --env=REF=main \
    -- sh -c 'wget -qO- https://raw.githubusercontent.com/sam-dumont/wow-mcp/$REF/tools/loadtest/k8s/launch.sh | sh'
kubectl -n wow-loadtest logs -f launch     # ends with the driver's report
```

Any image with `kubectl`, `sh` and `wget` or `curl` does. `ACCOUNTS`, `LEVELS`
and `DURATION` go in as more `--env`. `up.sh` is the same from a laptop.

`launch.sh` (and `up.sh`) makes test-only secrets in the namespace, the friends list for the
accounts, a throwaway VictoriaLogs (`k8s/victorialogs.yaml`), the
server (`k8s/server.yaml`: production's image, resources and tuning env,
state on an emptyDir; the identity provider and the sampler as sidecars), then runs `k8s/seed-job.yaml` and, once it completed,
`k8s/drive-job.yaml`, whose log ends with the report. The pods fetch
`tools/loadtest` from the repo at `REF` (default `main`), so the namespace
needs egress to codeload.github.com. `ACCOUNTS`, `LEVELS` and `DURATION`
(seconds per level, 180) change the run.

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
