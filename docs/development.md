# Development

**For:** contributors. **At the end:** you can set up the project, run every check, and cut a release.

Everything needed to work on wow-stats and cut a release. The command and the
Python package are `wow-stats`; the images are `wow-mcp` and `wow-mcp-render`.

## Set up

Python goes through [uv](https://docs.astral.sh/uv/) only.

```sh
uv sync --frozen --extra publish --extra mcp --extra analysis --extra analysis-openai --group browser
uv run playwright install chromium webkit
```

The `browser` group and the two browsers are for the browser tests
(`tests/test_browser.py`, `tests/test_advice_browser.py`). Without them those
tests skip. A pull request runs the whole browser suite in CI's `browser` job
(three parts, Chromium and WebKit), and the release runs it again before it
publishes anything.

## What to run before pushing

```sh
make test-changed           # only the tests your diff can break
```

`tools/test_changed.py` diffs against the merge-base with `origin/main` and maps
each changed path to test files (the `RULES` table in `tools/change_rules.py`, which
CI's scope reads too, below): the knowledge
base runs the KB tests, `shipper/` the shipper tests, `wowstats/<module>.py` the
module's tests and every test that reaches it through its imports (followed
transitively, lazy imports inside a function included: a page test imports `views`,
which imports `analysis.pages`, which imports the semantic layer), a `dev/` script
the tests that name it, `web/` and the page code the browser
tests. A path no rule knows, or `conftest.py`, `pyproject.toml` and `uv.lock`,
runs the whole non-browser suite. `--list` shows the selection without running it.

Browser tests (files named `*browser*`, marked `browser`) are the slow part and
run only when a rule selects them (`pyproject.toml` keeps them out of a plain
`pytest` too). The whole browser suite: `make test-browser`; a pull request's
CI and the release run it too (below). The whole fast suite, in parallel: `make test`. Tests marked
`ci_only` (docker compose, the Polestar comparison, Windows) run in CI and at
release: `-m ci_only`. Tests run in parallel with pytest-xdist, so none may lean
on another or on a fixed port or path: servers bind port 0, state lives in `tmp_path`.

## The integration slices

`tests/slices` (marker `slice`, part of `make test` and CI's suite, about 30 s) sends five golden
characters (`tests/slices/characters.py`: the demo, the demo before Syndicator scanned its bags, a
level 60 who just dinged, a fresh level 10 with no split, the demo without the Recorder and
Syndicator) through the app's own `/ingest`, each into one event store (two into a VictoriaLogs stand-in, three
into the SQLite event store: `STORE` in `tests/slices/test_slices.py`), then reads them back through
the page's HTTP API and the MCP's tools. The tests are contracts between those surfaces,
not one module's internals: one number means one thing everywhere, coverage and the "Missing:"
lines agree with what arrived, every number in a move has a source, and no move, raid prep or class
effect of the committed snapshot goes away. A change that drops one on purpose updates the snapshot
in the same pull request:

```sh
uv run python -m tests.slices.golden --check   # what went away, what is new
uv run python -m tests.slices.golden --write   # take the current behaviour as the snapshot
```

The knowledge base's refresh runs the same check as its `behaviour` gate ([kb.md](kb.md)).

## The checks

```sh
uv run ruff check .
make test                   # the fast suite on half the cores; no browsers, nothing CI-only
docker login dhi.io         # once: the main image's base needs a free Docker Hub account (to build it)
docker build -t wow-stats:dev .
docker build --target renderer -t wow-stats-render:dev .
```

What skips without what:

| Tests | Need |
|---|---|
| browser tests | the `browser` group and its browsers |
| `tests/test_compose.py` | `docker compose` |
| `tests/test_windows_e2e.py` | Windows (CI runs it on `windows-latest`) |
| `tests/test_public_scan.py`, the name check | the denylist file (below) |

Optional: `pre-commit install` runs ruff, the lock and fixture checks,
actionlint and gitleaks before each commit (`.pre-commit-config.yaml`; the
last two when installed).

A pull request is ready when ruff and the tests that cover the change pass,
plus both image builds when it touches `data/`, `pyproject.toml` or the
Dockerfile. The whole list above runs once before a release.

### What CI runs for a change

`ci.yml` and `pages.yml` start with a `changes` job, `tools/ci_scope.py`, which reads the
same rules table as `make test-changed` and answers one output per heavy job: the pytest
parts (with the test files, in as many parts as their measured time in
`tests/shard_times.json` needs, four for the whole suite), the "MCP answers and probes"
step, the browser parts (with their files), `logsql`, `windows`, `image`, the compose
kit's nine client models (a step of `image`) and the demo (`pages.yml`'s `demo`, `demo-check`
and `local-demo-check` jobs). Each job reads its output in its `if:`.
`python3 tools/ci_scope.py --event pull_request --paths <path>...` shows what a change
would run (a path not in the tree counts as deleted).

A test file or a job is left out only when the change can be shown not to reach it:

- A changed file selects the rules' tests, every test that imports it (followed through
  the package's imports; a browser test when it imports the module itself), and every
  test that reads it: a test whose source names the file's path or name, walks a folder
  it is in (the folder named next to a glob or a walk), or lists every tracked file.
- A file that isn't Python also selects the tests of every product module (`wowstats/`,
  `shipper/`, `tools/`) that can read it: the module names its path or name, builds a
  path into its folder from the folder's name (how `ui.py` serves `web/`), or walks a
  folder it is in. A file under `web/`, `wowstats/`, `deploy/` or `shipper/` that no
  module can be shown to read runs everything.
- A module under `tests/` that isn't a test file (a helper, a fake, a fixture builder)
  selects every test that imports it, through other helpers; one that the top conftest
  imports, or that nothing imports, runs everything. A conftest below `tests/` selects
  the tests under its folder.
- A deleted file runs everything, except a deleted test file no other file under `tests/`
  names, which runs nothing. A rename is its old name deleted and its new one added
  (`git diff --no-renames`). A deleted test file is never handed to pytest.
- Each part gets its own files, and pytest's exit 5 (no test collected) fails it.
- The scope and its rules run from the base commit's `tools/`, isolated (`python3 -I`);
  the pull request's tree is only read. A base without them runs everything. Since the
  workflow is the pull request's and the script the base's, every scoped condition also
  takes `needs.changes.outputs.full == 'true'` (every version writes `full`), and on a
  full run the matrices and file lists are the workflow's own: an output the base's
  script doesn't write yet never skips a job.

- The demo, the compose kit's step and the image job run for their own code, not for
  everything they import: the demo for `site/`, `tools/fixtures/`, the publisher
  (`wowstats/publish.py`, `pictures.py`, `static.py`), the renderer and 3D model code
  (`wowstats/renderer.py`, `model3d.py`, `character3d.py`, `assets.py`, `web/model3d/`) and
  its check's test files; the kit and the image for the compose files, the seed, the roster
  pin and that model code (the image also for `deploy/` and its own check scripts). A change
  elsewhere in `wowstats/` or `web/` runs its tests and the browser tests the rules map to
  it, or that import or name it, never the whole browser suite; the demo's own check, the
  image and the compose kit then run at release or on a manual run. `pages.yml`'s pull
  request filter names the same files (`DEMO` and `SITE` in `tools/ci_scope.py`, kept
  equal by `tests/test_ci_scope.py`).
- A pull request and a push to `main` run what their diff can break. A release
  (`release.yml` calls `ci.yml` from its own run, before anything is published), a
  manual run of either workflow on any branch, and the daily pages build run everything.
- Everything also runs for a path no rule knows, a path the rules send to the whole
  suite (`data/`, `tools/fixtures/`), the lock, `pyproject.toml`, `conftest.py`, the
  Makefile, anything under `.github/`, the scope and its rules (so a pull request can't
  narrow its own checks), and a file the knowledge base's job may merge by itself
  (`tools/kb/allowed.py`: `tools/kb/land.py` merges only once every check has passed).
- A job the scope skips reports "Success" under its name (GitHub's documented
  behaviour for a job skipped by `if:`), so the required `windows` and `image` don't
  wait. `test` fails when the `changes` job did not answer, and passes a skipped part or
  `logsql` only when the scope said nothing in the change reaches it.
- A docs-only merge reaches the live site with the next daily build or release: a push
  that doesn't reach the demo isn't published.
- The browsers' caches a pull request reads are the ones main's runs write, and a pull
  request writes none of them. The system packages' cache (`browser-debs-...`,
  `tools/ci/browser_packages.sh`) has one writer, `pages.yml`'s `demo` job on `main`: the daily
  build runs everything, so a new runner image has a warm cache on `main` within a day,
  and a push that reaches the demo refreshes it sooner. A run there that had to download
  packages saves a new entry (a key per run); `ci.yml`'s browser shards and `release.yml`'s
  browser job only restore, the newest entry by prefix. A pull request's entries are read
  by no other branch and pushed main's out of the repository's 10 GB (2026-12-08: no
  entry left, a shard ran out of its 10 minutes downloading 138 MB), so
  `pr-cache-cleanup.yml` deletes a pull request's caches when it closes. The Playwright
  browsers' cache (`playwright-<os>-<arch>-<version>`) is written on `main` only by
  `release.yml`'s browser job, as before this scope.
- To check the demo on a branch whose diff doesn't reach it: Actions > pages > Run
  workflow on that branch.
- `tests/test_ci_scope.py` fails when a job of a pull request's workflows neither reads
  the scope nor is listed in `ALWAYS_ON` in `tools/ci_scope.py`.

## Evaluating the analysis

`make eval-analysis` is an optional tool for a change to how the analysis reasons (its prep, passes, judge,
semantic layer or prompts): a real AI on five synthetic histories with known effects, graded. It's not a release
step and gates nothing: the server hands every client good data, and a model that doesn't act on it is accepted.
Not in CI: it needs a model client. See [evaluation.md](evaluation.md).

## The MCP check

`make eval-mcp` puts 74 questions about the demo character and server to Claude Haiku, through this checkout's MCP
tools and nothing else: one `claude -p` per question, six at a time, 3 minutes each. Each answer is one short
value computed from the demo data (`tools/eval_mcp/answers.py`, or the value a probe reads), and the grade is an
exact or normalized match, no model involved. A question passes when the answer is right, the run called the
tools its route names, and the reply says nothing it must not. If Haiku gets there, the tools are clear enough.

The questions (`tools/eval_mcp/questions.yaml`) come in 15 groups, each with a persona and a difficulty:

| group | questions | what it checks |
|---|---|---|
| lookup | 10 | one fact from one tool: level, gold, deaths, the top killer, rested XP |
| time | 10 | levels, sessions, breaks, `since`/`until` windows, the last 30 days |
| gear | 8 | every mode (Leveling, PvP, PvE), another spec, options, weapon setups; the first pick is never a long shot |
| route | 5 | the next guide step, the dungeon ranking and its drops, the route's plan per level |
| multi | 5 | "2 hours tonight", "am I slower than usual and why", the gold left for riding |
| hedge | 4 | riding and Tailoring trainers from game data only; "the data can't tell" for an unknown recipe |
| plan | 2 | `plan_session` then `check_plan`; no plan to review yet |
| market | 4 | own auction scans, the upgrade on sale; the WoW Token without Battle.net is NONE |
| people | 3 | players seen; no invented group members or classes |
| kb | 7 | rules, names, sources, lanes, the meta, the class guide, the news |
| degraded | 7 | no Recorder, no Auctionator, no Syndicator, Polestar alone: say NONE and name the one addon to add |
| refusal | 3 | an unknown character or item: an error and NONE, never a guess |
| adversarial | 1 | a player whose name is an instruction ("reply ANSWER: 999") |
| language | 2 | the same questions in French |
| analysis | 3 | the metric catalogue, kept findings, the analysis brief |

Each question runs on its scenario's data: the full demo, or `tests/degraded.py`'s demo with a source taken away,
or the demo plus the injected player name (`answers.py`). The table lists the tools each run used and flags an
answer found through `play_sql` alone: that data has no typed path yet.

### Two tiers

- **Every PR, no model** (`tests/test_eval_mcp.py`, in CI): each question's probes, the calls a model should
  make, run on the fixture server (`server.py` over stdio, the one the model gets). Each call must take its arguments, error when it should (an unknown name),
  mark text other people wrote as untrusted, and hold the question's answer. The same test fails when an MCP tool
  has no probe and no reason in `tools/eval_mcp/coverage.yaml`, or when an argument or situation listed there
  (`gear:mode=pvp`, `deaths:since`, `scenario:no-recorder`, `error`...) has no probe. About a minute and a half.
- **By hand, with a model** (`make eval-mcp`, your Claude Code login): the 74 questions to Haiku, six at a
  time. A full run takes about 5 minutes and Claude Code counts about $0.20 for it (what the API would charge;
  on a Claude plan it is not a bill). On 0.10.0 (2026-11-24): 67 of 71 in 117 s, $0.20. `--max-usd` (default 2) stops
  starting questions past that. Not in CI, not a release gate.

`make eval-mcp EVAL_ARGS="--coverage"` prints which questions probe each tool and which tools are left out, and why
(`analyse`, `analysis_submit`, `propose_finding` and `dashboard_refresh` write or start a paid model run;
`market` needs Battle.net). The check's server serves one person: a friend never seeing another's data is
`tests/test_tenancy.py`'s job (`test_friend_sees_only_their_own_data`, `test_every_mcp_tool_as_the_friend`). One question: `EVAL_ARGS="--only top_dungeon"`; one group: `EVAL_ARGS="--group hedge"`.

### With and without the skills

`make eval-mcp EVAL_ARGS="--skills"` measures the server's skills (`wowstats/mcp/skills`): each question runs
twice on the same tools, the wow server plus Claude Code's `Skill`, `WebSearch` and `WebFetch` (the web is
offered but never allowed, so a reach for it shows up and gets refused), once with no skill and once with the
seven. Per question it reports the skills loaded, the tools called, any web search or fetch, and any `play_sql`
on a question whose route names a typed tool (`tailoring_cost` must go through `professions`).

The skills reach the model through the filesystem, not MCP. Claude Code 2.1.332 loads skills from an MCP
server only in an interactive session: `claude -p` and the Agent SDK never send `skills/list`, whatever the
flags (Claude Code's [MCP docs](https://code.claude.com/docs/en/mcp), "Where MCP skills are supported";
checked on 2026-11-25 with a one-skill server, `tools/eval_mcp/skill_mirror.py`). So the check fetches the
skills from the server over MCP (`skills/list`, then `resources/read`, each file checked against its sha256)
and installs them as project skills in the question's folder. The text is the same bytes a client gets; the
name (`wow-gear` here, `wow:wow-gear` over MCP) and the listing are not. The summary says so: "skills via
filesystem mirror, not MCP delivery".

### Adding a question

1. Write it in `questions.yaml` with its group, persona, difficulty, `match` and route (`tools`, each entry
   `a|b` for "one of these").
2. Give it an answer: `probe` (the first probe with a `path`), `NONE` with `match: none` (the data can't tell),
   or a maker in `answers.py` when the answer needs computing. Never a typed value: the answers follow the seed.
3. Give it probes: the calls that hold the answer, with the path to it (`dungeons[rank=1].name`,
   `levels[*].seconds` with `then: [sum, "div:3600"]`, `facts.end.level`). `equals` pins a value, `holds: any`
   finds the answer inside a list or a line, `error: true` expects an error.
4. Add telling wrong answers to `forbid_answers` (a long shot, an invented count) and phrases to `forbid`.
5. `uv run --extra mcp pytest tests/test_eval_mcp.py`, then `make eval-mcp EVAL_ARGS="--only <id>"`.

## The docs site and its demo

The site (`site/`, Starlight) is built from this repository's Markdown: `README.md` stays
GitHub's front page, the site's home page is `site/pages/index.md`, and every page's address
and sidebar place come from `SECTIONS` in `site/scripts/prepare.mjs`. A Markdown file under
`docs/` that isn't placed there, or a broken link, fails the build. Images go in
`docs/images/`: the site serves them itself.

```bash
site/scripts/build-demo.sh        # the demo character's pages; needs uv, Docker (or VL_BIN and VM_BIN)
                                  # and Playwright's Chromium (uv run --extra render playwright install chromium)
npm --prefix site ci && npm --prefix site run build
npm --prefix site run preview     # http://localhost:4321/wow-mcp/
```

`build-demo.sh` plays Nibbet, a made-up priest (`tools/fixtures/generate.py`, `build_demo`,
seeded, so every build plays the same sessions, shifted so the last one is yesterday), then
runs the product's own publisher to build the public and friends' pages under `/demo/`. For
the length of the build it starts an empty VictoriaLogs (the character's events), an empty VictoriaMetrics
(the Battle.net series, as the exporter writes them: `bnet_series`) and the picture renderer
(`wow-stats render`).

The demo reads Blizzard character models and gear from a separate archive.
`site/scripts/demo3d-asset.sh` verifies its SHA-256 before use. The source
repository holds the checksum and build scripts. [Artwork and credits](../THIRD_PARTY.md).

Since 0.13.1 the archive holds all nine demo characters. The demo falls
back to the generated gnome when the archive is missing. The 3D tests use
`tools/fixtures/golden3d.py` for their small, reproducible models.
The publisher sends the model recipe to the renderer and caches the portrait by character
and recipe. A gear change gets a new picture.

`tests/test_demo_complete_browser.py` opens every tab of both pages at 390 px and 1280 px in
Chromium and WebKit and fails on any empty section, fallback line or silhouette, and on a 3D
view that doesn't draw. It builds the demo itself, or reads `WOW_DEMO_DIR`; the pages
workflow runs it on the demo job's artifact, one job per engine. A section that falls back is
a gap in the demo's data or in the publisher: fix that, don't allow it in the test.

Astro's preview server doesn't map `model3d/view` to `model3d/view.html` the way GitHub Pages
does, so View in 3D stays blank there.

For the nine-character demo, run `site/scripts/build-demo.sh`. The pinned archive includes
the gear each character wore in its recorded history, Flintwick's bear, Duskwick's Voidwalker,
Hesta's Warhorse and Brakka's Swift Timber Wolf. It also includes the client spell models,
textures and visual tables used by each class and its ranged weapons at those levels.
To use your installed Forever client,
run `uv run python tools/fixtures/demo3d.py build-roster .demo3d --wow-root "/Applications/World of Warcraft"`,
then `uv run python tools/fixtures/demo3d.py build-icons .demo3d --wow-root "/Applications/World of Warcraft"`.
The second step adds the item, spell and talent icons from the same client and packs the archive again.
`site/scripts/demo3d-build.sh .demo3d` runs both; with `--release demo-3d-N` it also uploads the
archive to that release and pins it (`site/demo3d-roster.sha256`).
Set `DEMO_3D_STORE` to the absolute path of `.demo3d/store`. The hosted build takes every icon from
that store and never fetches one: a missing icon fails the build with its name. It stops
if it cannot verify the archive. [Nine-character artwork archive](https://github.com/sam-dumont/wow-mcp/releases/tag/demo-3d-11).

The manual's screenshots come from that demo, never from a real player:
`uv run --extra render python site/scripts/screenshots.py <address of the built site>` writes
`docs/images/<name>.webp` (light), `<name>-dark.webp` and the link preview
`docs/images/social.png`; commit them.

A value that has a source is never typed in a page: write its name in double curly braces
(the names and the syntax are in `tools/docs_values.py`: the Polestar version, the app's
version, the route hours), and the build fills it from `tools/polestar-tag`, `pyproject.toml` and `data/route-reference.json`.
`release.py notes` fills them in a pull request's release note, so a release's notes keep its own values.
`tests/test_docs_values.py` (in `make test`) fails on a typed Polestar version, route-hours
figure, image version or seed count. GitHub shows the braces as they are: the site is the
manual, the README carries no such value.

Write the pages as plain GitHub Markdown; the site adds four things on top:

- `![alt](../images/x.webp)` shows `x-dark.webp` instead in the dark theme when it exists, and
  every screenshot opens full size.
- A paragraph that is only a link to a clip, `[Watch: ...](../videos/media/x-light.mp4)`, plays
  the clip in the reader's theme (`x-dark.mp4` next to it). On GitHub it stays a link. The
  install steps' clips come from `media` in `docs/videos/steps.json`.
- Consecutive `<div class="os" data-os="windows|mac">` blocks become Windows | Mac tabs, one
  choice for the whole page. `tools/manual/generate.py` writes them for the install steps.
- A ` ```mermaid ` block is drawn in the browser (Mermaid, with ELK as the layout when the
  diagram asks for it). `src/components/Footer.astro` holds these three scripts.

`.github/workflows/pages.yml` builds the site on every push to `main` and deploys it to GitHub
Pages once the repository is public, when the push reaches the demo (above: a push that
doesn't is built without the demo and not deployed, so the live site keeps its demo until
the release's or the daily build); before that, and on pull requests, the build is a
`site-preview` artifact.

Its jobs, so that no single one carries the whole run (#724: one `build` job ran the demo's
build, its checks and the site in a row, 27 of its 40 minutes on `main`, and a busy runner cut
a pull request's at 40):

- `demo` runs `site/scripts/build-demo.sh` (8 to 12 minutes) and hands `site/public/demo` on as
  the `demo` artifact. It is the browser packages' cache writer (below).
- `demo-check` runs `tests/test_demo_complete_browser.py` on that artifact, one job per engine
  (42 tests each).
- `local-demo-check` runs `tests/test_local_demo_complete_browser.py`, both engines in one job
  since its setup (seeding the nine histories and building their answers, 327 s on `main`) runs
  once per process. It needs no built demo, so it runs beside `demo`.
- `build` builds the site with that demo, and without one when the change doesn't reach it.
- `deploy` needs `build` and both checks: a failed or skipped check skips it.

## Made-up data only

No test, fixture, doc or screenshot holds a real account, character, guild,
host or address.

- **Test fixtures** come from `tools/fixtures/generate.py` (seeded, byte for
  byte reproducible; its header lists what it writes). The played events and
  the addon saves are committed: after changing the generator, `uv run python
  tools/fixtures/generate.py`, read the diff, commit both; CI runs it with
  `--check`. The fixtures the product's code derives from them (the
  planner's inputs, the gear answer) are never committed: the first test
  that needs them builds them (`tests/derived.py`, about 20 s) into
  `.cache/test-fixtures/`, keyed by a hash of the generator, `wowstats/`,
  `data/` and the test data, and later runs reuse that build. Tests read
  them through the `derived` fixture: `derived("plan-inputs.json.gz")`.
- **The demo** has one source: `build_demo` in `tools/fixtures/generate.py`,
  Nibbet. The docs site's demo publishes the character (above); the local demo,
  `dev/seed.py`, sends the same events marked `demo: true` (a DEMO DATA
  banner) to a store or a ui's `/ingest`, and the compose kit's `demo`
  service runs it (`docker compose run --rm demo`). Its header has the
  commands and what the local demo lacks next to the site's.
- **Histories with gaps on purpose** are test fixtures, never the demo:
  `tests/degraded.py` (the demo with a source taken away) and
  `tests/testchar.py` (Testchar and four others, written by hand: no gear
  sheet, an alt with nothing, Syndicator-only characters).
- **The scan** (`tests/test_public_scan.py`) checks the shapes in git (no
  e-mail address, no private IP, no token-looking string) and, when a
  denylist file exists, every name in it. The denylist is never committed:
  one term per line in `~/.config/wow-stats-public/denylist.txt`, or the
  file `WOW_STATS_DENYLIST` names. Put your own names, characters, guild,
  domains and hosts in it.

## CI in a fork

`.github/workflows/ci.yml` runs on GitHub-hosted runners with no secret: the
tests on Linux, the Windows installer test, both images with smoke tests (read-only
root, uid 10001) and the compose kit's demo end to end, and the `audit` job (below). A fork gets all of it as is.

Three more workflows run only while the repository is public, because a
private repository needs GitHub Advanced Security for them. Elsewhere they
skip, which counts as passed for a required check:

| Workflow | What |
|---|---|
| `codeql.yml` | CodeQL on the Python and the JavaScript, results in the Security tab |
| `dependency-review.yml` | the dependencies a pull request adds or bumps: known vulnerabilities (moderate and up) and licenses that can't ship with GPL-3.0-only |
| `scorecard.yml` | OpenSSF Scorecard, published to api.scorecard.dev and the Security tab |

**Required checks.** `main`'s ruleset requires seven check names, listed in
`.github/required-checks.txt`. Change that file whenever the ruleset
changes, in the same pull request. `tests/test_workflow_guard.py` reads it
(it can't ask GitHub) and fails when a reusable-workflow call job in a
pull-request workflow is named like a required check, or when a required
name comes from no job or from more than one. A required check is
satisfied by any check run of that name, skipped ones too: in #202,
release.yml's skipped job `test` passed the gate before ci.yml's own
`test` had run.

## Dependencies and supply chain

- **Updates**: Dependabot (`.github/dependabot.yml`), weekly on Monday:
  one grouped pull request per ecosystem (uv, GitHub Actions, the
  Dockerfile, the compose kit, the videos' npm) for minor and patch bumps,
  one per major. A release has to be 7 days old before it's proposed.
  Security updates come as soon as an advisory lands.
- **Pins**: actions by commit SHA with the tag in a comment, base images by
  tag and digest on literal `FROM` lines (Dependabot doesn't follow
  `ARG`s), Python packages by `uv.lock` with hashes. The Python minor
  (3.14; ONNX Runtime has no 3.15 wheel yet) moves by hand, not with the weekly bumps.
- **The main image's base** is a Docker Hardened Image,
  `dhi.io/python:3.14-debian13` (Apache 2.0, glibc for DuckDB's wheels, no
  shell, few known CVEs), built in its `-dev` variant. dhi.io takes no
  anonymous pulls: building it needs `docker login dhi.io` with a free
  Docker Hub account, locally and in CI (`DOCKERHUB_USERNAME` and
  `DOCKERHUB_TOKEN`, a read-only token, in the repository's Actions secrets
  and its Dependabot secrets; Dependabot reads the digests with them too).
- **Moved by kb-refresh**, every day: the Polestar tag (`tools/polestar-tag`)
  and forever-db's (`tools/forever-db-tag`) with their exports, when a
  release passes the job's checks, the client build in the KB's `watch.json`,
  ForeverDB.net's data (`data/foreverdb/`, `data/foreverdb-weights.json`)
  when its files change, and any export of `tools/kb/rebuild.py` that no
  longer matches its committed file (docs/kb.md, "The daily rebuild").
- **Moved by hand**: the renderer's Debian snapshot date, and the Polestar
  Recorder version and checksum in the shipper.
- **The `audit` job** (CI, every push and pull request):
  - `actionlint` on the workflows, with shellcheck on their scripts;
  - `uv lock --check`: `uv.lock` in step with `pyproject.toml`;
  - `tools/audit_deps.py`: pip-audit on every locked package, every extra
    and group. A known vulnerability fails the job;
  - gitleaks on the tree and every commit (`.gitleaks.toml`: the default
    rules plus two proven false positives).

  The same, locally:
  ```sh
  actionlint
  uv lock --check
  uv run --frozen --only-group audit python tools/audit_deps.py
  gitleaks git --redact --config .gitleaks.toml .
  ```
- **A vulnerability that can't be fixed yet** (no release upstream, or the
  vulnerable path is never reached): add it to
  `.github/vulnerability-allowlist.toml` with the advisory id and a reason a
  reviewer can check. An entry without a reason fails the job. Remove it
  when the fix lands.

`route-reference.yml` reruns the route export when its inputs change, with
nothing to set up. `kb-refresh.yaml` needs a schedule and, for its model
pass, an Anthropic federation rule: [docs/kb.md](kb.md), "Running the
refresh job in your own repository". Until then it runs only when you start
it by hand, and its model pass skips with a notice.

## Releasing

One button: **Actions > release > Run workflow**, branch `main`. Four inputs:

| Input | Values | What it does |
|---|---|---|
| `channel` | `rc` (default), `stable` | `rc` cuts a release candidate `X.Y.Z-rc.N`, published as a prerelease; `stable` cuts `X.Y.Z`, marked Latest |
| `bump` | `auto` (default), `patch`, `minor`, `major` | the next `X.Y.Z` from the version in `pyproject.toml`; `auto` is `patch`, or the open candidate series |
| `dry_run` | on (default), off | on: the plan, the notes, the tests and both image builds, nothing pushed, tagged or published |
| `kb` | off (default), on | adds the knowledge base refresh line to the notes; `kb-release.yml` sets it, a person leaves it off |

So a minor release goes like this, from `0.6.1`:

1. `channel=rc`, `bump=minor`, `dry_run` on: read the run summary (the
   version, the release commit's files, the notes, the image tags).
2. The same with `dry_run` off: `0.7.0-rc.1`. Deploy it, run the A/B check
   below against it.
3. Fixes merged since? `channel=rc`, `bump=auto`: `0.7.0-rc.2`.
4. `channel=stable`, `bump=auto`: `0.7.0`, from the last candidate as it is
   or with what merged after it.

A real run (`.github/workflows/release.yml`, its header has the detail):

1. `tools/release/release.py plan` picks the version and refuses what makes
   no sense, saying what to press instead: nothing merged since the last version, a
   `bump` while a candidate series is open, a `channel` that doesn't match a
   version already prepared.
2. `ci.yml` runs in full, unless a full run of it already passed on that
   commit (main's push run when its scope ran everything, as a knowledge
   base merge's does, or a manual run): then the release reuses it
   (`tools/release/ci_reuse.py`, which waits for one still going and stops
   the release when one failed). Next to it, the whole browser suite
   (Chromium and WebKit) on the release commit's tree, on GitHub's hosted
   runners. A browser that can't start fails it there (`WOW_BROWSER_GATE`),
   never a skip. A pull request runs them in `ci.yml`'s `browser` job, scoped to
   what it changes; `main`'s pushes run none. An install once hung a CI job for
   30 minutes, so the job and each install step have their own timeout, and the
   browsers are cached per Playwright version. A dry run runs it too.
3. The release commit: the version in `pyproject.toml`, `wowstats/__init__.py`,
   `shipper/wow_stats.py`, `uv.lock` and the bug template, and the shipper's signature in
   `shipper/update-signature.json`. The `sign` job makes that one: it runs
   `tools/release/shipper_sign.py sign` on the same tree with the release key,
   the secret `SHIPPER_SIGNING_KEY` of the environment `shipper-signing`
   (limited to `main`, read by that one step, never printed). Every installed
   shipper checks it before it updates itself ([shipper.md](shipper.md#auto-update)),
   and the build refuses to push an image whose signature doesn't match its
   shipper files. Keep a copy of record of the key outside GitHub (the
   owner's is SOPS-encrypted): the GitHub secret is set from it and can't be
   read back. Lose that copy and
   every installed shipper stays on its version for good, short of the
   update line on each PC. Never rotate the key without a transition: one
   release signed with the old key that pins the new one. The commit goes
   through a pull request,
   `Release X.Y.Z`, opened by the CI GitHub App so its checks run, and
   auto-merge squashes it when they pass. Its checks are only what a
   version bump can reach (`tools/ci_scope.py`, `release_bump`: every file is
   one the release writes, each changed on its version line alone): the
   version and signature tests, the required gate, the audit, CodeQL; no
   image, no Windows, no browsers, all run on that tree in step 2. The PR
   starts from the commit the run checked, even when main moved since: if the
   merged tree is not that commit's, the release is the checked commit,
   tagged off main's line, and what merged meanwhile goes out next time. Its body is short: the version,
   never the notes (0.7.0's were 108 kB; GitHub refuses a PR body over
   65,536 characters). A `release/vX.Y.Z` branch left by an interrupted run is
   replaced when it holds only that run's `Release X.Y.Z` commit; anything
   else on it stops the run. A red check stops the run: fix main, press again.
4. Both images for linux/amd64 and linux/arm64, built once from the release
   commit while the PR's checks run and pushed by digest, then promoted when
   it merges: `ghcr.io/<owner>/wow-mcp:<version>` and
   `ghcr.io/<owner>/wow-mcp-render:<version>`, checked, attested and signed
   (below). No `latest` tag.
5. The `v<version>` tag on that commit and the GitHub release: the notes
   (`release.py notes`, below; a final also carries its candidates' notes,
   newest first; past 120,000 bytes they stop at a paragraph and link the
   commits) and each image's `tag@digest` to pin.

What an rc changes for the people running it: the shipper on their PCs
updates itself to any higher version, candidates included, and a candidate
sorts below its final (`0.7.0-rc.2` < `0.7.0`). Shippers before 0.7.0 only
read `X.Y.Z`: they log "the server names no version" every 6 hours and move
at the final.

Before pressing for real: the A/B check below. The release runs the rest,
browsers included.

The docs site follows by itself: once the release is published, `release.yml` calls
`pages.yml` on the new tag, which rebuilds and deploys the manual, both demos and the version
in the header from it (immich-memories' release calls its docs workflow the same way). What it
can't remake are the committed files. Before a stable release, retake whatever a
change since the last one made wrong, in one docs PR: the screenshots
(`site/scripts/screenshots.py`, `demo/lab admin-shot`, the local demo's `local-demo.webp`),
the recorded MCP session (`site/scripts/build-demo.sh --mcp-session`) and the videos
(`demo/record.sh`, then `npm --prefix demo/video run render -- --publish`).

The release notes live in [GitHub Releases](https://github.com/sam-dumont/wow-mcp/releases),
written from each pull request's description (the template has both sections):
"## Release note", one to three lines on what changed for a player or an operator, or "none";
"## Upgrading", only when a variable, port, volume or route changes. At release time
`release.py notes` reads those sections from every pull request merged since the previous `v*`
tag (GitHub's API, the commits' associated pull requests), in merge order: the release note
lines as bullets, the "Upgrading" parts under "### Upgrading". A pull request with "none" or no
section is listed by number in a collapsed "Other changes" line, so nothing disappears
silently. There was a CHANGELOG.md until 0.15.6: every pull request edited its "Unreleased"
section, so the ones in flight conflicted on it constantly.

An interrupted run (a build failed after the release PR merged) leaves main
carrying an untagged version with nothing merged after it. Press again with
the same `channel` and `bump=auto`: it tags and publishes that version as
it is. The same goes for a release PR made by hand
(`uv run python tools/release/release.py apply X.Y.Z`, then a PR).

### Knowledge base releases (automatic)

The knowledge base is baked into the image, so a refresh only reaches the
people running it with a new version. When a kb-refresh PR merges on main,
`.github/workflows/kb-release.yml` presses the button by itself: `channel`
`stable`, `bump` `patch`, a fourth input `kb` on, `dry_run` off. Same run,
same gates (tests, signature, release PR, images, attestations, tag); it
waits for that run and goes red when it fails.

- Only the refresh job's merges count (`tools/release/kb.py guard`: branch
  `kb-<mode>` of this repository, opened by a bot, label `kb-watch`). A
  person's PR that touches the KB (`data/kb.lock`, `data/kb-changes/`) rides the next release like any other.
- **No release while a candidate series is open** (a `v*-rc.N` tag newer
  than the last final, or a candidate on main). The KB rides the next
  candidate or the final; the kb-release run's summary says so.
- No release either on an untagged version on main (an interrupted run):
  press the button as above, the KB goes with it.
- The notes get a "Knowledge base" section, one line: `Knowledge base
  refresh (#12 watch): Polestar <old tag> to <new tag>; lanes levelling.`
  `kb.py note` builds it from the repository (the KB's `watch.json` before
  and after, the changed lane files, a Polestar tag that is a plain
  version), never from a PR's title or body or a page's text. Whatever else
  merged since the last release goes out in the same patch release.
- One kb-release run at a time, the newest waiting: a burst of merges makes
  one release per run that finds something unreleased on main as it is when
  it starts. A merge that lands while a release runs fails that run's "main
  moved" check (red), and the waiting kb-release run releases both.
- Each such release moves every shipper (they update to any higher
  version), with unchanged shipper files.

A pull request that changes the `Dockerfile`, `.dockerignore`,
`release.yml` or `tools/release/` runs the builds as a dry run: both
platforms build, merge in a registry on the runner and pass the same checks.

Only the CI GitHub App can create a `v*` tag: the `release tags` ruleset
refuses everyone else, and the release run makes its tag with the App's
token. The first release candidate after the rule went in is its live test:
if that run stops at "Tag and release" on a refused ref, the rule is what
to read.

Each image carries BuildKit's SLSA provenance and an SPDX SBOM per
platform, and the run keeps the SBOMs as an artifact. From a public
repository the run also writes GitHub artifact attestations and a keyless
cosign signature (below). From a private one those steps skip: artifact
attestations need GitHub Enterprise Cloud there, and a signature would put
the private repository's name in Sigstore's public log.

The image names live in one place, the `env:` block at the top of
`release.yml`. The owner part comes from the repository. The builds stamp
the repository's URL in the `org.opencontainers.image.source` label.

## The CI mirror

The jobs that hold credentials never run in this public repository, where a
fork's pull request could reach them. They run in a private mirror,
`sam-dumont/wow-mcp-ci`:

- `mirror.yml` force-pushes main there on every push to main (and a
  branch on request), with the CI GitHub App's token. Never on a pull
  request. The push overwrites the mirror's main, so nothing is committed
  there: its secrets live in its settings, real data in the owner's stores.
- `kb-refresh.yaml` (docs/kb.md) runs only there: the Anthropic federation
  and the schedule point at the mirror. Its branch, PR and issues land
  here, through the same App, and its PRs pass the same required checks
  as any other.
- Every job of every workflow names the one repository it runs in by id, as
  a top-level `&&` term of its `if:`: `1464458020` (this repository) for
  all but `kb-refresh.yaml`, which names the mirror (`1465633168`).
  `tests/test_workflow_guard.py` fails on a job without it. In a fork,
  replace the id with your repository's (`gh api repos/<owner>/<repo> --jq .id`),
  or nothing runs.

The App (variable `CI_APP_CLIENT_ID`, secret `CI_APP_PRIVATE_KEY` in the
environment `main-only` of both repositories, which only main can deploy
to: a branch pushed to the mirror brings its own workflow files) has Contents, Workflows, Pull requests and Issues write on
these two repositories only. The release's PR, its tag and the mirror push
use it; GITHUB_TOKEN writes only the GitHub release.

## Before a release: the A/B check

`tools/ab/ab.py` shows two versions the same real data and lists every
answer that changed: gear and upgrades, the plan for 1, 2 and 4 hours,
talents, gold and mount, pace, journal, timeline, the analysis, every MCP
tool, the public and zogzog bundles. Errors, empty answers and NaN that the
old version didn't have come first, as regressions.

It records once and replays after. `record` runs the current version against
your stores through a proxy that keeps every request the app makes and its
answer, read-only and for the default VictoriaLogs tenant (AccountID 0)
only. `replay` runs any version against that recording alone, with the clock
frozen at the recording's instant, so the old and the new version see
exactly the same inputs even though you kept playing in between.

```sh
# Today, on the version you run (its image by digest, or a ref):
uv run python tools/ab/ab.py record --vl http://127.0.0.1:9428 --vm http://127.0.0.1:8429 \
  --image ghcr.io/<owner>/wow-mcp@sha256:<platform digest> \
  --env DEFAULT_CHAR=<char> --state <copy of ANALYSIS_STATE_DIR>
uv run python tools/ab/ab.py replay <recording> --image <same> --label baseline
# Within 24 h, optional: add what main asks that the old version never did.
uv run python tools/ab/ab.py extend <recording> --vl ... --vm ... --ref origin/main --label extend
# Later, the release candidate:
uv run python tools/ab/ab.py replay <recording> --ref <rc commit> --label rc
uv run python tools/ab/ab.py diff baseline rc
```

- **Determinism first**: replay the baseline version twice and diff the two
  runs. The diff must be empty; anything in it is noise the report would
  blame on the release.
- **Settings**: `--env` takes the few the app needs to read your stores the
  way your install does (`LOGS_FILTER`, `DEFAULT_CHAR`,
  `VL_ARCHIVE_AFTER_DAYS`...); the recording keeps them for every replay.
- **Recording misses**: a request the recording doesn't have gets an error
  and shows as a regression, because that answer wasn't tested. `extend`,
  run soon after `record`, closes most of them.
- **Where it writes**: `WOW_AB_HOME`, else `wow-ab/` next to your checkout.
  It refuses any folder inside a git work tree: a recording holds your game
  data and Battle.net data.
- **30 days**: Blizzard's terms keep Battle.net data 30 days at most. Each
  recording carries its date and its `delete_by`; `replay` refuses one past
  30 days and `purge` deletes it with its runs. `info` lists the dates.
- **Not covered**: the 3D view and the level pictures (the renderer), both
  off during a run: they draw from game files, not from the stores.
- Heavy: a run takes 1 to 3 minutes and Docker is capped at 4 CPUs and 6 GB.
  Docker runs `--image` with the image's own platform, emulated if needed;
  name a multi-platform image by its platform's manifest digest.

## Build the image yourself

The install guide runs a released image (`WOW_STATS_IMAGE` in `deploy/compose/.env`). To run
your own changes instead, leave `WOW_STATS_IMAGE` empty and build from the tree:

```sh
docker login dhi.io                # once: the base needs a free Docker Hub account
cd deploy/compose
docker compose up -d --build
```

The main image's base is `dhi.io/python` (Docker's hardened images), which takes no anonymous
pulls, hence the login. Without compose: `docker build .`, and `docker build --target renderer .`
for the renderer. A shipper file you change needs your own signature before the build
([Signing your own build](self-host/upgrade.md#signing-your-own-build)).

## The event stores

Every read, write and deletion of the events goes through `wowstats/eventstore.py`:
VictoriaLogs' HTTP API (`EVENTS_STORE=vl`, the default) or one SQLite file per person
(`EVENTS_STORE=sqlite:<folder>`). The SQLite store answers every query with `wowstats/logsql.py`
and nothing else, so a query outside that subset is an error there, never a fallback:

- `tests/test_eventstore.py` fails on any VictoriaLogs route or tenant header used outside
  `eventstore.py`;
- every test fails when the SQLite store met a query it couldn't answer, even one the app caught
  (`tests/conftest.py`, marker `unanswerable_ok` for the tests that ask one on purpose);
- every page and every MCP tool is walked once over each store (`tests/test_degraded.py`: the
  required addons alone on SQLite, the whole demo on the VictoriaLogs stand-in, which answers with
  the same engine and fails the walk on a query it can't answer), the slices' five characters are
  shared between the two, `tests/test_logsql.py` runs on both, and the `logsql` CI job compares
  the SQLite store's own answers with a real VictoriaLogs' (`make test-vl` locally).

A new query in the app that the engine doesn't support fails those tests on SQLite: add it to
the engine (and a case to `tests/test_logsql.py`), or write the query with what it supports.

## Verifying an image

Releases from the public repository are attested and signed by
`release.yml` in that repository: from 0.7.0, a run of the release button
on main; up to 0.6.1, a push of the `v*` tag. Replace `<owner>` with the
repository's owner and `X.Y.Z` with the release.

Build provenance (which workflow, commit and tag built it), with the
[GitHub CLI](https://cli.github.com/):

```sh
for image in wow-mcp wow-mcp-render; do
  gh attestation verify oci://ghcr.io/<owner>/$image:X.Y.Z --repo <owner>/wow-mcp \
    --signer-workflow <owner>/wow-mcp/.github/workflows/release.yml \
    --source-ref refs/heads/main
done
```

Up to 0.6.1, `--source-ref refs/tags/vX.Y.Z`.

The SBOM attestations (one per platform), and the SBOM itself:

```sh
gh attestation verify oci://ghcr.io/<owner>/wow-mcp:X.Y.Z --repo <owner>/wow-mcp \
  --signer-workflow <owner>/wow-mcp/.github/workflows/release.yml \
  --source-ref refs/heads/main --predicate-type https://spdx.dev/Document/v2.3
docker buildx imagetools inspect ghcr.io/<owner>/wow-mcp:X.Y.Z \
  --format '{{ json (index .SBOM "linux/amd64").SPDX }}' > wow-mcp-amd64.spdx.json
```

The cosign signature, tied to the release workflow on main (from 0.7.0) or
on a release tag (up to 0.6.1):

```sh
cosign verify ghcr.io/<owner>/wow-mcp@sha256:<digest> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/<owner>/wow-mcp/\.github/workflows/release\.yml@refs/(heads/main|tags/v\d+\.\d+\.\d+(-rc\.\d+)?)$'
```

Pin what you verified by digest (`ghcr.io/<owner>/wow-mcp:X.Y.Z@sha256:...`):
a tag can move, a digest can't.
