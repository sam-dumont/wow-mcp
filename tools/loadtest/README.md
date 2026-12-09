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
kubectl -n wow-loadtest run launch --image=alpine/k8s:1.31.0 --restart=Never \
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
