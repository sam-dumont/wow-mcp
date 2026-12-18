# Route times (Polestar)

**For:** players asking "was that level slow?", and contributors.

"Level 28 took you 4h 10m, the route plans 1h 39m": the second number comes from `data/route-reference.json`,
shipped in the image. It holds how long each level, guide and guide step takes on Polestar's route, for every
starting race and class on both sides.

## Where it comes from

[Polestar](https://github.com/fitzforge/polestar), the levelling guide addon for WoW Forever, by fitzforge
and its contributors, GPL-3.0-only. Its own route planner runs its guides on its quest database
(forever-db, GPL-3.0), so the file is GPL-3.0 too. The file records the Polestar tag and commit and the
forever-db version.

`tools/route_reference/export.mjs` runs the planner to 60 for 10 starts times 9 classes. It keeps
medians per side, level, guide and step, and each run's ding times. Same file byte for byte on every run.

## Rebuild

```sh
git clone --depth 1 --branch v0.5.0.3 https://github.com/fitzforge/polestar /tmp/polestar
node tools/route_reference/export.mjs --polestar /tmp/polestar     # Node 24, Lua 5.1+ (--lua lua5.4)
```

CI (`route-reference.yml`) reruns it on every change and fails on a diff. The daily KB refresh moves
`tools/polestar-tag` and reruns every Polestar export.

## What the file holds

| Key | What |
|---|---|
| `levels.<side>.<level>` | median seconds in the level, with `min_s`, `max_s`, `by_class` and the guide it ends in |
| `guides.<id>` | seconds for the guide and each step (`[step, seconds, title]`, counted from 1) |
| `routes[]` | per race and class: total seconds and `dings` |
| `trips` | dungeon trips: quests, stops and travel (below) |
| `turnins.<guide>` | every quest the guide hands in: `[quest, step, level, group]` |
| `places` | quest givers, enders and dungeon entrances as `[uiMap, x, y]` |

`ROUTE_REFERENCE_FILE` points at another file in this shape (`schema: 1`; any other file reads as unavailable), `off` turns the comparison off.

## Dungeon trips

`trips` holds what Polestar's "Pick up the quests" and "Hand in the quests" guides need;
`tools/route_reference/trips.mjs` ports their rules (which quests, stop order, walks, flights, boats) and
`wow_forever_coach/plan/tripcost.py` replays them on the player's own quests from where they were last seen. Dungeons
in wings get a page per wing.

The rules time a straight run. Your own trips set a pace multiplier, between 1x and 4x: each past trip
replayed on the rules, your measured legs over the planned ones. With no trip yet it is 1x.

Not ported: Polestar's quest-log split, the 25-quest cap, follow-ups taken at the hand-in, profession quests.

## How far to trust it

The clock models a quick player who knows the route. Real players are slower (one player's levels 23-31 took
1.3 to 3.3 times as long). Read it for the shape: which levels are slow against your own usual ratio.

| Limit | Effect |
|---|---|
| no navigation grid: walks are distance times a detour factor | clock about 3-4% short |
| planner runs on its priors, uncalibrated | levels can differ from the game |
| forever-db, not Polestar's full data build | mid-route runs sit 1-2 levels low, catch up by 60 |

On Polestar {{polestar_version}}, the runs take {{route_hours_min}} to {{route_hours_max}}
hours to 60: {{route_fastest_class}} fastest ({{route_fastest_hours}} h on average), {{route_slowest_class}}
slowest ({{route_slowest_hours}} h).
