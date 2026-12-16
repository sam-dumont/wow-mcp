# Dungeon kill XP

**For:** players who want to know what a dungeon's kills are worth, and anyone checking the number.

Forever's dungeons pay mostly in quests and gear. The Dungeons panel lists those first and the kill XP after,
labelled for what it is.

## The rules it follows

| Rule | Source |
|---|---|
| Kill XP in a dungeon is 60% of Classic's | [EU hotfix notes](https://eu.forums.blizzard.com/en/wow/t/wow-forever-hotfixes-november-11-2026/639885/1), [community manager's post](https://us.forums.blizzard.com/en/wow/t/the-majority-wants-increased-dungeon-xp/2406555/254) |
| No XP from a mob more than 12 levels under the party's highest player | [Blizzard's post](https://us.forums.blizzard.com/en/wow/t/player-level-dungeon-xp-adjustment-november-14/2416343) |
| Five resets and re-entries per hour per dungeon | [hotfix](https://us.forums.blizzard.com/en/wow/t/2403040/14) |

## How a run's kill XP is estimated

One kill pays each of five players of your level:

```
Classic's kill XP at your level    5 × level + 45 for a mob of your level, less below, 0 for grey
× 2.5 for an elite                 bosses too
× 1.4 / 5                          the group's share
× 0.6                              Forever's dungeon factor
```

Buffs and rested XP are not in it.

| Dungeons | Who a run kills | Label |
|---|---|---|
| The original ones | 85% of the creatures cMaNGOS places; one number per wing for Scarlet Monastery, Dire Maul, Blackrock Spire, Stratholme, Maraudon | estimate |
| Ruins of Lordaeron, The Drowned City | kills per run in players' combat logs | estimate |
| City of Dalaran | two reference runs at 32, carried to your level | estimate |
| Hall of Thanes, Excavation Site, Krol'dok Stronghold, Alcaz Prison, Blackmaw Hold, Shaper's Terrace | too few logged runs | not enough data yet |

Time inside is kills times 13.5 s a kill in the original dungeons, 23 s in the new ones.

**Once you've run a dungeon, your own runs replace the time and kills inside** (label `measured`).
Outside, each leg (pickups, walk there, walk back, hand-ins) comes from your runs that saw it, else
Polestar's rules at your pace ([route reference](route-reference.md#dungeon-trips)), else your other trips.
A leg nothing can time leaves the trip's time unknown, never 0 s.

## How close it gets

| Check | Measured | Model | Off by |
|---|---|---|---|
| The Stockade, full clear at 31, five players | 2,738-2,850 XP | 2,867 | +3% |
| City of Dalaran at 32, every placed creature once | 11,597 XP | 10,465 | −10% |

A single run can land 10-15% either side. Tests: `tests/plan/test_dungeonxp.py`.

## Quests handed in outside

A dungeon quest's hand-in at the door or in a city counts toward the run, when:

- it's the nearest run of that dungeon before the hand-in,
- the hand-in comes within a day of leaving,
- the quest was in the log before the run ended.

Otherwise it stays its zone's quest XP. `zone_quest_xp` and `dungeon_quest_xp` in the analysis keep the two
apart.

Which dungeon a quest belongs to (`data/dungeons/quests.json`): forever-db's zone, a dungeon boss it kills,
Polestar's dungeon journal, or Polestar's dungeon runs. All 28 dungeons on the panel have quests.

## Where the data comes from

| Data | Source | Licence |
|---|---|---|
| Original dungeons | [cMaNGOS classic-db](https://github.com/cmangos/classic-db) | GPL-3.0 |
| New dungeons' levels, kills per run | [EG Link](https://github.com/JIVESCORP/eg-link-output-wowf) | CC BY 4.0 |
| New dungeons' ranks and placed counts | [advocaite/TrinityCore](https://github.com/advocaite/TrinityCore) `forever` branch, in `data/dungeons/forever-spawns/` | GPL-2.0-only |
| Quest to dungeon | forever-db, Polestar | GPL-3.0 |

Data from Efficient Games (https://efficient.games), licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).

## Rebuild

```sh
uv run python tools/dungeon_xp/export.py --cmangos ClassicDB.sql.gz --rosters rosters/
uv run python tools/dungeon_wings/export.py --cmangos ClassicDB.sql.gz --polestar <checkout>
uv run python tools/dungeon_quests/export.py --polestar <checkout>
```

Add `--check` to compare with the committed files. The KB refresh reruns the quest export at each Polestar
tag and client build. Each MCP estimate carries its sources and commit (`gain.kill_xp.provenance`).
