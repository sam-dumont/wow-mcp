# The knowledge base

**For:** contributors checking where a game rule comes from.

## Where the KB lives

One SQLite file, out of git, read and written only through `wow_forever_coach/kb/api.py`.

| Path | What |
|---|---|
| `data/kb.lock` | The pin: base file digest and hash |
| `data/kb-changes/*.jsonl` | Changes since the pin, one file per KB PR |

`python -m wow_forever_coach.kb materialize` builds `wow_forever_coach/kb/kb.sqlite`. `kb-publish.yml` pushes it to `ghcr.io/sam-dumont/wow-forever-coach-mcp-kb`. The weekly `export` run folds the changes into a new pin. The pin is an OCI digest, so a clone with no history builds the same file. `python -m wow_forever_coach.kb export --out DIR` writes it as readable files.

## Sources and licensing

Facts in our own words, each linking its page.

- `wow_forever_coach/analysis/verbatim.py` refuses 12 words in a row from the source, or 20% of its 8-word phrases.
- Quotes: 15 words max (`tests/test_kb_verbatim.py`).
- List items and builds need two sources, or `single_source` at low confidence.
- Authority: client tables, official, datamined, guide, press, community, commercial.
- Bulk data comes from open projects ([`THIRD_PARTY.md`](../THIRD_PARTY.md)).

## The refresh job

`.github/workflows/kb-refresh.yaml`, by `workflow_dispatch`. Each mode ends in one PR that merges itself when the gates pass; a refusal opens a `kb-watch` issue.

| Mode | When | Model |
|---|---|---|
| `watch` | daily | new official text only |
| `review` | Mondays | on what free checks flagged |
| `refresh` | by hand | yes |
| `sweep` | monthly | no |
| `export` | weekly | no |

The model pass needs the `ANTHROPIC_*` repository variables (federation rule, organization, service account, workspace IDs). Without them it skips and the run stays green. `KB_REFRESH_MAX_USD` caps a run.

### The daily rebuild

`tools/kb/rebuild.py list`:

| Export | Writes | Moves with | Daily |
|---|---|---|---|
| forever-reference | `data/forever-reference.json` | polestar, forever-db, client-build, foreverdb | yes |
| dungeon-quests | `data/dungeons/quests.json` | polestar, forever-db, client-build | yes |
| route-reference | `data/route-reference.json` | polestar, client-build | yes |
| quest-places | `data/quest-places.json.gz` | polestar, forever-db, client-build | yes |
| gear-reference | `data/gear-reference.json` | polestar | yes |
| kb-reference | `data/kb-reference.json.gz` | polestar, forever-db | yes |
| class-reference | `data/class-reference.json` | polestar, client-build | yes |
| spell-cooldowns | `data/spell-cooldowns.json` | client-build | yes |
| spell-costs | `data/spell-costs.json` | client-build | yes |
| trainers | `data/trainers-reference.json` | polestar | yes |
| craft-reference | `data/craft-reference.json` | polestar, client-build | yes |
| travel-reference | `data/travel-reference.json` | polestar, client-build | yes |
| codex-drops | `data/codex-drops.json` | polestar, foreverdb | yes |
| farm-reference | `data/farm-reference.json` | polestar, foreverdb | yes |
| dungeon-wings | `data/dungeons/wings.json` | polestar, forever-db | yes |
| wowsims-talents | `data/wowsims-talents.json` | addons | yes |
| foreverdb-sources | `data/foreverdb/item-sources.json` | foreverdb | with its kind (tools/kb/bump.py foreverdb) |
| foreverdb-weights | `data/foreverdb-weights.json` | foreverdb | with its kind (tools/kb/bump.py foreverdb) |
| game-items | `data/game-items.json` | client-build | no: needs a Forever client's hotfix cache (DBCache.bin, same build): without it about half of Forever's changed items keep their old numbers |
| item-sets | `data/item-sets.json` | client-build | no: needs a Forever client's hotfix cache (DBCache.bin, same build): set bonuses are hotfixed |
| client-hotfixes | `data/client-hotfixes.json` | client-build | no: needs a Forever client's hotfix cache (DBCache.bin, same build): the hotfixed rows the daily exports lay over wago.tools' tables (recipe reagents) |
| battlenet-look | `data/battlenet-look.json` | - | no: pinned at a retail and a Forever build named in the file; Battle.net's look ids only move with the retail game |
| dungeon-xp | `data/dungeons/kill-xp.json`, `data/dungeons/forever-spawns/forever-spawns.json` | - | no: reads research rosters that aren't in the repository |
| model3d-dbd | `data/dbd/` | - | no: table layouts for the 3D view, from a WoWDBDefs checkout; they only move with a new client layout, which the 3D tests catch |

### What merges by itself

A watch update merges when the gates and checks pass. It stops in an issue for: a licence change GPL-3.0 can't carry, a dropped addon table, a shrunk export, a failed exporter, a file outside `tools/kb/allowed.py`, or a red check. One kind's refusal never blocks the others; rows whose subject stops resolving move to `quarantine.json`. The next run retries from main.

### The gates

`tools/kb/gates.py`: schema, licence (copy check, quote length), multi-source, labels, instruction-shaped text, sweep format.

### Two jobs, two trust levels

- `build` and `run` handle upstream code and web pages, with no secrets. They hand over one tar.
- `land` runs main's code, checks the tar (`tools/kb/apply.py`), runs the gates, then mints the App token.

### The source hunt

`tools/kb/hunt.py` looks for a better source for weakly sourced facts: client tables first (daily, no model), then pages (weekly, model, quotes checked by code).

### Running it locally

```bash
uv run python tools/kb/watch.py
uv run python tools/kb/refresh.py --dry-run hotfixes
uv run python tools/kb/gates.py --base origin/main --no-tests
uv run python -m wow_forever_coach.kb checkpoint           # set KB_CHANGES_NAME first
uv run python -m wow_forever_coach.kb materialize --force
```
