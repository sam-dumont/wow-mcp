# Monitor it

**For:** self-hosters who want to know it's working without opening the page. **At the
end:** you can check each service's health, read its logs and see the disk it uses.

## Health checks

From `deploy/compose`:

```sh
docker compose ps
```

Every service should say `running`. Each server answers `GET /healthz` with `200`, with no
login, so an uptime checker (Uptime Kuma, Gatus, your router's) can poll it:

| Service | Health check |
|---|---|
| The full view (`ui`) | `http://127.0.0.1:8080/livez` for liveness and readiness probes. `/healthz` also reports build and store diagnostics. |
| The static sites (`site`) | `http://127.0.0.1:8081/healthz` for liveness, `/readyz` for readiness (`503` while no build is live) |
| The exporter | `http://127.0.0.1:9464/healthz` inside its container |
| The renderer | `/healthz` on its port: `200` once Chromium runs |

```sh
curl -s http://127.0.0.1:8080/healthz
```

prints `{"status": "ok", "semantic": "ok", "store": "ok", ...}` on the full view, `ok` on the others.

`semantic` is the one to alert on. Every number on the page comes from one place, the semantic
layer, with no second way to count them. When it fails for a character, the page keeps showing
the last good answers, marked out of date, `semantic` reads `"failing"` (with
`semantic_failing_chars` and `semantic_failed_at`, never a name), and the `ui` log gets one JSON
line per failure: `"event": "semantic_failed"` with the character and the error. The status
stays `200`: the process still serves, so a restart wouldn't help. In Gatus, for example:
`[BODY].semantic != failing`.

`store` is the other one. It reads `"failing"` (with `store_failed_at`) while the event store
doesn't answer (VictoriaLogs, or the SQLite files): uploads get a `502` and the page keeps its
last answers, marked out of date. The `ui` checks once a minute, so it turns within a minute
of the store going down or coming back. Same `200`, for the same reason: restarting `ui`
doesn't bring VictoriaLogs back.
In Gatus: `[BODY].store != failing`.

## Data arriving

The page itself: the newest session in the Journal tab. Or ask VictoriaLogs for the newest
event, through the `ui` container (VictoriaLogs has no published port):

```sh
docker compose exec ui python -c "import urllib.request;print(urllib.request.urlopen('http://victorialogs:9428/select/logsql/query?query=*%20%7C%20sort%20by%20(_time)%20desc%20%7C%20limit%201').read().decode())"
```

It prints the newest event as one line of JSON, with its `_time`. On the SQLite store there's
no VictoriaLogs to ask: the Journal tab, or the page's query box with
`* | sort by (_time) desc | limit 1`: it answers with the newest event, like VictoriaLogs.

The shipper logs each run on the player's computer: `~/Library/Logs/wow-stats.log` (Mac),
`%LOCALAPPDATA%\wow-stats\wow-stats.log` (Windows). A good run ends in
`ship: ... sent (N events)`.

## Logs

```sh
docker compose logs --tail 50 ui
docker compose logs --tail 50 publish
```

`ui` writes one line per request (method, path, status) and never prices or secrets.
`publish` writes one line per build with its time and file counts; a failed build says why and
leaves the previous sites in place. On a shared install, friends list changes are lines with
`"event": "friends"`.

## What the logs show

`ui` also writes one JSON line per MCP call and per step of an analysis run, each with `ts`,
`level`, `event` and `msg`:

| `event` | When | Fields |
|---|---|---|
| `mcp_call` | every tool call, as it returns | `tool`, `result` (`ok`, `tool_error`, `error`), `caller`, `seconds` (one decimal), `bytes` (the answer's size). An error adds `error` (the exception's class) and `message` (what the model got, cut at 200 characters). `level` is `error` for `error`, `info` otherwise. `stages`, when the call waited or worked on something shared: `{stage: [seconds, times]}`, such as `wait:workspace_build_lock`, `workspace_build`, `wait:copy_build_lock`, `copy_build`, `plan_gather`, `event_refresh`, and hits and misses (`workspace_hit`, `plan_inputs_miss`, `stored`) with 0 seconds |
| `analysis_run` | a run changes state; `what` says how | `run opened`: `run` (its id), `char`, `by` (`client` or `server`), `pass`, `lanes`, and `caller` when it came through the MCP. `finding accepted` or `finding refused`: `run`, `char`, `pass`, `lane`, `key`, `title_chars`, `claim_chars`, and for a refusal `message`, the judge's reason as the model got it, cut at 200. `pass handed in`: `char`, `pass`, `lane`, `accepted`, `was`, `now`, `lanes`, `lanes_left`. `run finished`, or `run left` when a new run replaced one that never finished (`why`): `queries`, `proposed`, `accepted`, `refused`, `seconds`. `run resumed`: someone went on with a run that sat (`char`) |
| `analysis_workspace` | a character's analysis database is built or closed | `opened`: `char`, `seconds` to build, `tables`, `open`. `closed`: `char`, `why` (`idle`, `cap`, `replaced`), `open_s` |

Never in a line: a tool's arguments, an answer, a query's SQL, a finding's sentences (its key and
lengths only), a token, a cookie or a header. Every run line names the character, like
`analysis_server` does. `caller` tells one MCP client from another: 10 hex characters of a hash of
the login and the client, under a key made at each start and never written down. It is the same
for one client until the server restarts, then changes, and nothing leads from it back to a
person; a call without a login says `local`. It is on no counter. There is no switch: the call log is always on,
and the start-up says so (`mcp: call log on`).

```json
{"ts":1796111134.1,"level":"info","event":"mcp_call","msg":"mcp: call tool=play_sql result=ok","tool":"play_sql","result":"ok","caller":"3f9a07c21e","seconds":14.8,"bytes":4180}
{"ts":1796111140.2,"level":"info","event":"analysis_run","component":"wow","msg":"analysis: finding refused","what":"finding refused","run":"20261201T081502Z","char":"Examplechar","pass":"lanes","lane":"L3","key":"deaths-by-zone","title_chars":31,"claim_chars":88,"message":"deaths-by-zone: n is 12 on re-run, the proposal said 14"}
```

To follow a run:

```sh
docker compose logs ui | grep -E '"event":"(mcp_call|analysis_run|analysis_workspace)"'
```

`run opened` gives the run's id and its `caller`, which picks out that client's `mcp_call` lines; every `finding` and `pass handed in` line after it carries it,
and `run finished` closes it with its counts. A run that ends on neither `run finished` nor a
later line stopped mid-way; the next run's start says `run left`. The `mcp_call` lines in
between say which tools it called, how long each took and which ones failed.

`/healthz` counts the same since the process started, without names: `mcp_calls` (per tool,
per result), `mcp_call_seconds` (per tool: cumulative buckets `le` from 0.1 s to 300 s and
`+Inf`, with `sum` and `count`), `analysis_findings_accepted` and `analysis_findings_refused`.

## Disk and memory

```sh
docker system df -v
docker stats --no-stream
```

The first lists each volume's size (`wow-stats_vl-data` holds the events); the second each
container's memory against its limit. What's normal: [Sizing](sizing.md).

`ui` says what it holds after each rebuild of the page answers, in bytes and counts, no names:

```sh
docker compose logs ui | grep '"event":"memory"' | tail -1
```

`process` (resident, anonymous, file-backed, threads), `container` (working set, limit,
headroom), `allocator` (glibc's heap, in use, free and mmapped bytes over every arena) and
`caches` (an estimated size per event cache, answer set and module cache).

## The exporter

The exporter's `/metrics` gives its own health: `wow_api_up` (1 when Blizzard's API answers),
`wow_api_paused` and `wow_exporter_*`. Scrape that for alerts if you like. It never holds
Blizzard's data, so it's safe to keep.
