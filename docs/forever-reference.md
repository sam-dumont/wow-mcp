# Forever reference (quest and item names, dungeons)

**For:** contributors.

`data/forever-reference.json` ships in the image and gives the server a name for every quest and item it
shows, which areas are dungeons, and their levels. `wow_forever_coach/forever.py` reads it. Without it the journal
would print "quest 631".

A quest's name comes from, in order: the record itself, forever-db, a Recorder `text` record in the store,
else "Unknown quest (631)". Chains that share a title get their part ("· 6 of 17"). Items work the same way.

## What it holds and where it comes from

| Key | What | From | Licence |
|---|---|---|---|
| `quests`, `parts`, `pre`, `items` | quest titles, levels, zones, chain order, prerequisites; item names | forever-db, Polestar's quest database, at `tools/forever-db-tag` | GPL-3.0, with CC BY 4.0 and MIT parts |
| `rewards`, `gear_quests`, `quest_work` | gear one quest gives (holding it proves the hand-in); every gear quest; what each quest asks | forever-db, Polestar's gear data, ForeverDB.net (`npcs`) | GPL-3.0, with CC BY 4.0 and MIT parts; ForeverDB.net's data with its attribution term |
| `areas`, `maps` | every area and map; dungeons with Map id, bosses, levels | client AreaTable, Map, DungeonEncounter, GroupFinderActivity | Game data © Blizzard Entertainment, used as facts |
| `ui_maps`, `ui_continents`, `factions`, `holidays` | world map names, continents, reputation sides, Call to Arms weeks | client tables | same |
| `writs` | each Craftsman's Writ: item asked, count, turn-in NPC, reputation | client quests, Polestar's Merchant's Favor guide | GPL-3.0 |
| `dungeon_drops`, `recorded_loot` | fallback drops for otherwise unsourced gear | Polestar's recorded loot, forever-db, ForeverDB.net placements, reviewed rows from Efficient Games | see THIRD_PARTY.md; reviewed rows CC BY 4.0 |

Full notices: [THIRD_PARTY.md](../THIRD_PARTY.md). Hand-reviewed drops:
[gear source review](gear-source-review.md).

Client tables are read whole at the client build in the KB's `watch.json`, so a new zone or dungeon has a
name before Polestar's addon carries it.

## Dungeon levels

| Field | What | Source |
|---|---|---|
| `can_enter` | lowest level the Group Finder lists | GroupFinderActivity `MinLevel` |
| `levels` | recommended range | the KB for Forever's new dungeons, else the client's suggestion, capped by Polestar |
| `ideal` | when players actually go (25th percentile entry level, 5+ players with a boss kill) | Polestar's recorded runs |

The advice says "go now" from `ideal`: the Deadmines opens at 17 and players go from about 20.

## The publish check

`publish.check_names` fails a publish when a page shows a quest by id that forever-db names. An item icon
the catalogue can't name shows the slot glyph and "Icon not known", never an empty frame.

## Rebuild

```sh
uv run python tools/forever_reference/export.py --polestar <polestar checkout>            # at the pins
uv run python tools/forever_reference/export.py --polestar <polestar checkout> --latest   # newest forever-db first
```

The pins (`tools/forever-db-tag`, the client build) are recorded in the file's `source`; the daily KB refresh
moves the client build and reruns this export. CI (`route-reference.yml`) fails when the committed file
differs. `tests/test_forever.py` fails when a quest, giver or dungeon has no zone name.
