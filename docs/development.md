# Development

**For:** contributors.

The command and the Python package are `wow-stats`; the images are `wow-mcp` and `wow-mcp-render`.
Python goes through [uv](https://docs.astral.sh/uv/) only.

## Set up

```sh
uv sync --frozen --extra publish --extra mcp --extra analysis --extra analysis-openai --group browser
uv run playwright install chromium webkit      # only for the browser tests; they skip without it
```

## Before pushing

```sh
uv run ruff check .
make test-changed       # the tests your diff can break (--list shows them)
make test               # the fast suite, in parallel
make test-browser       # the browser suite (Chromium and WebKit)
```

`tools/change_rules.py` maps paths to tests, for `make test-changed` and CI alike. Tests run in parallel:
bind port 0, keep state in `tmp_path`. `-m ci_only` holds what needs Docker compose or Windows.

`tests/slices` sends five golden characters through `/ingest` and reads them back through the page and the
MCP. A change that drops a move on purpose updates the snapshot in the same PR:

```sh
uv run python -m tests.slices.golden --check   # what went away, what is new
uv run python -m tests.slices.golden --write   # take the current behaviour as the snapshot
```

Every event read and write goes through `wowstats/eventstore.py` (VictoriaLogs or SQLite). A query
`wowstats/logsql.py` can't answer fails the tests on SQLite: add it to the engine, with a case in
`tests/test_logsql.py`.

## Architecture

```
 PC                              server (one image)
 shipper (wow_stats.py) ──POST──► wow-stats ui :8080  ── /ingest ──► VictoriaLogs (events)
   reads WTF/, Logs/               page + /api/*      ◄── VictoriaLogs, VictoriaMetrics
                                   FastMCP :8090 /mcp + OAuth (full view only)
                                   builders: each person's answers, prebuilt per upload
                                 wow-stats exporter :9464 ── Battle.net every 2 h ──► VictoriaMetrics
                                 wow-stats render (own image): headless Chromium draws the pictures
```

| Process | Does |
|---|---|
| `ui` | logins, routing, `/ingest`, serves prebuilt answers; one view per process (`VIEW`: full or public) |
| builders (`WOW_BUILDERS`) | build each person's answers once per new data; answer live MCP calls |
| `exporter` | reads Battle.net into VictoriaMetrics |
| `render` | draws the paperdoll and each past level's picture |
| MCP endpoint | the tools in `wowstats/mcp/`; full view only |

The shipper is written as modules in `shipper/parts/` and shipped as one file, `shipper/wow_stats.py`, built
from them by `tools/shipper_bundle.py`: installed shippers update themselves by fetching that one file, and
the installers carry it. Edit the parts, then run `uv run python tools/shipper_bundle.py`; a stale build fails
`tests/test_shipper_bundle.py`. The tests load the built file.

The public view copies only allow-listed fields (`wowstats/redact.py`), has no full-only routes and no MCP.
Every number goes through the [semantic layer](reference/semantic-layer.md).

A past level's picture: the publisher sends the 3D model's recipe to `wow-stats render`, a headless Chromium
in its own container with no keys or store, and keeps the WebP. Two levels in the same gear share one picture.

## The MCP check

```sh
make eval-mcp                              # 74 questions to Claude Haiku, about 5 minutes
make eval-mcp EVAL_ARGS="--only top_dungeon"
make eval-mcp EVAL_ARGS="--skills"         # with and without the server's skills
make eval-mcp EVAL_ARGS="--coverage"
```

Questions live in `tools/eval_mcp/questions.yaml`, answers are computed from the demo
(`tools/eval_mcp/answers.py`), grading is an exact match. The no-model half, every question's probes, runs in
CI (`tests/test_eval_mcp.py`). To add a question: write it, give it a probe or an answer maker (never a typed
value), add `forbid_answers`, run that test and then `--only <id>`.

`make eval-analysis` grades a real AI's play analysis on five synthetic histories with known effects.

## The answer review

Agents answer questions about the demo through a local stack and a logging bridge; judges with web access
check every claim against Forever sources, with planted false claims to test the judges. Run once before a
release, never in CI. The no-model kit is `tools/answer_review/` (`stack.py`, `call.py`, `numcheck.py`,
`quotes.py`, `report.py`); questions in `questions.yaml`, prompts in `prompts/`. Run folders stay outside the
repo and nothing from a run is committed.

## Your own data, locally

To read what this checkout's tools answer on your real data, without a release and a deploy:

```sh
make review-snapshot                                  # ~/WoWArchive/sent -> ~/.cache/wow-mcp-review (REVIEW_ARGS="--sent DIR --snap DIR")
make review-local CALLS=calls.yaml OUT=~/review/run1  # REVIEW_ARGS="--now 2026-12-18T15:00:00+00:00" pins the clock
```

The snapshot replays the shipper's sent files (`<archive_dir>/sent`) through the server's own ingest screen into
a SQLite event store (`EVENTS_STORE=sqlite:...`). `calls.yaml` is a list of `{tool, args, name}`; each answer
lands in `OUT/NN-name.json`, with `OUT/index.json` listing seconds, bytes and errors per call. The tools run in
process, as `wow-stats mcp-stdio` builds them, on the wall clock. What the snapshot lacks: Battle.net (an
exporter's metrics) and the friends' shared store. Both folders are refused inside the repo: it is your data.

## The coaching exam

13 end-of-levelling questions on a player's archive, each scored 0-2 on five points (`coach_exam.yaml`).
Needs a real archive and a model.

```sh
tools/answer_review/py tools/answer_review/exam.py run $OUT --events ARCHIVE.ndjson --char NAME --keep
tools/answer_review/py tools/answer_review/exam.py sheet $OUT    # then one grader fills grades.json
```

## The demo validation

The eight demo characters, 7 or 8 questions each, answered with the MCP and without it (raw events plus the
web); a grader compares the two (`demo_exam.yaml`).

```sh
tools/answer_review/py tools/answer_review/demo_exam.py run $OUT --keep   # --only Brakka,Hesta
tools/answer_review/py tools/answer_review/demo_exam.py sheet $OUT
tools/answer_review/py tools/answer_review/demo_exam.py score $OUT
```

## The docs site and its demo

The site (`site/`, Starlight) is built from `docs/`; `SECTIONS` in `site/scripts/prepare.mjs` places every
page. An unplaced page or a broken link fails the build.

```sh
site/scripts/build-demo.sh        # Nibbet's pages; needs uv, Docker and Playwright's Chromium
npm --prefix site ci && npm --prefix site run build
npm --prefix site run preview     # http://localhost:4321/wow-mcp/
uv run --extra render python site/scripts/screenshots.py <built site address>   # docs/images/*.webp
```

The demo is seeded, so every build plays the same sessions. Values with a source go in double curly braces
(`tools/docs_values.py`); `tests/test_docs_values.py` fails on a typed one. A ` ```mermaid ` block is drawn
on the site, and `x.webp` swaps to `x-dark.webp` in the dark theme.

## Made-up data only

No test, fixture, doc or screenshot holds a real account, character, guild, host or address. Fixtures come
from `tools/fixtures/generate.py` (seeded; CI runs `--check`). `tests/test_public_scan.py` also checks the
names in your own denylist, `~/.config/wow-stats-public/denylist.txt`, never committed.

## Required checks

`main` requires the checks named in `.github/required-checks.txt`. Change it in the same PR as the
ruleset; `tests/test_workflow_guard.py` reads it. A fork runs `ci.yml` as is, with no secret.

## Releasing

**Actions > release > Run workflow**, branch `main`.

| Input | Values |
|---|---|
| `channel` | `rc` (default) or `stable` |
| `bump` | `auto` (default), `patch`, `minor`, `major` |
| `dry_run` | on (default): plan, notes, tests and builds, nothing published |
| `kb` | set by `kb-release.yml` only |

A minor release: dry run, then `rc` with `bump=minor`, deploy, more `rc`s with
`bump=auto` if fixes land, then `stable` with `bump=auto`. The run tests, opens and merges the
`Release X.Y.Z` PR, signs the shipper, builds and signs both images, tags and publishes. Notes come from each
PR's "## Release note" and "## Upgrading" sections. An interrupted run: press again with `bump=auto`.

A merged knowledge base refresh releases a patch by itself, unless a candidate series is open.

## Where each workflow runs

Jobs holding credentials run in a second repository (`mirror.yml` pushes there; `kb-refresh.yaml` runs only
there). Each job's `if:` names its repository variable, `PUBLIC_REPOSITORY` or `KB_JOBS_REPOSITORY` (`owner/name`,
set in both); a fork runs nothing without them.

## Build the image yourself

Leave `WOW_STATS_IMAGE` empty in `deploy/compose/.env`, then:

```sh
docker login dhi.io                # once: the base needs a free Docker Hub account
cd deploy/compose && docker compose up -d --build
docker build . && docker build --target renderer .   # without compose
```

A changed shipper file needs your own signature first, or installed shippers keep their version:

```sh
uv run --no-project python tools/release/shipper_sign.py keygen --out ~/wow-update-key.pem
uv run --no-project python tools/release/shipper_sign.py sign --key ~/wow-update-key.pem --pin
```

## Verifying an image

```sh
gh attestation verify oci://ghcr.io/<owner>/wow-mcp:X.Y.Z --repo <owner>/wow-mcp \
  --signer-workflow <owner>/wow-mcp/.github/workflows/release.yml --source-ref refs/heads/main
gh attestation verify oci://ghcr.io/<owner>/wow-mcp:X.Y.Z --repo <owner>/wow-mcp \
  --signer-workflow <owner>/wow-mcp/.github/workflows/release.yml \
  --source-ref refs/heads/main --predicate-type https://spdx.dev/Document/v2.3
cosign verify ghcr.io/<owner>/wow-mcp@sha256:<digest> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/<owner>/wow-mcp/\.github/workflows/release\.yml@refs/(heads/main|tags/v\d+\.\d+\.\d+(-rc\.\d+)?)$'
```

Same for `wow-mcp-render`. Pin what you verified by digest: a tag can move, a digest can't.
