# Gear upgrades

**For:** players curious about the gear advice, and contributors.

Per slot: what to wear instead and where to get it ("Belt of Arugal, +24% on your waist, drops from
Archmage Arugal in Shadowfang Keep"). Needs Polestar.

## Sources and credits

| Data | File | From | Licence |
|---|---|---|---|
| Items: stats, item level, slot, class mask, binding (17,908 weapons and armour) | `data/game-items.json` | Forever's client tables and hotfix cache; Classic Era for 4,867 old items | game data, used as facts |
| Set bonuses | `data/item-sets.json` | client tables and hotfix cache | game data |
| Where an item comes from (first choice) | `data/foreverdb/` | [ForeverDB.net](https://foreverdb.net) addon data | GPL-3.0 with an attribution term (LICENSE, NOTICE, COPYING beside it) |
| Archived comparison weights, set stats the client lacks | `data/foreverdb-weights.json` | ForeverDB.net | same |
| Drops, crafts, quests (gap filler); who wears what | `data/gear-reference.json` | [Polestar](https://github.com/fitzforge/polestar) by fitzforge and contributors, its Codex | GPL-3.0-only, pfQuest parts MIT |
| Quest rewards, dungeon levels | `data/forever-reference.json` | forever-db ([forever-reference.md](forever-reference.md)) | GPL-3.0 |
| Stat weights | `data/level-weights.json` | our own model ([level-weights.md](level-weights.md)) | GPL-3.0 |

Data from ForeverDB.net (https://foreverdb.net). Each source shown links ForeverDB.net and says how it is
known ("seen in Forever", "Classic data, may differ in Forever"...). Polestar's own weights never reach the
scores. Full notices: [THIRD_PARTY.md](../THIRD_PARTY.md).

## How an item is scored

Score = the sum of each stat times its weight for the class, spec and level. Below 60 the levelling bracket;
at 60 PvE, or PvP when picked on the gear page (the MCP `gear` tool reads the same pick; `mode` overrides it).

- Percent lines read as ratings: 1% hit = 10, crit 14, dodge 12, parry 15, block 5.
- Weapon DPS times the `dps` weight (hunters: the ranged weapon); a wand's DPS times `wand`.
- Each active set bonus counts once in the outfit.
- Random-suffix items use Battle.net's stats or the decoded bonus ID, else "Suffix stats unknown".
- Not scored: procs, cooldowns, resistances.

## What never counts

| Filter | Rule |
|---|---|
| Endgame Forever hasn't opened | raids, world bosses, raid quests and events are shut until the KB's `endgame.json` opens them or ForeverDB.net saw the source in Forever |
| PvP rewards | only with **PvP rewards** ticked, or in PvP mode |
| The other side's reputation gear | a quartermaster sells to its faction's side only (client Faction table) |

## How hard it is to get

| Class | Sources |
|---|---|
| easy | bags or bank, auction house, a simple or soon-on-route quest, a vendor, a craft you can make, a reputation you hold, a drop of 25%+ |
| some effort | a quest chain, a dungeon quest, a foe 3-4 levels up, a drop of 8-25%, a craft to learn, a reputation up to Honored |
| hard | 5+ quests first, an elite above you, a foe 5+ levels up, a drop of 1-8%, a world or raid drop, a reputation above Honored |
| long shot | a drop under 1%, a Classic-only drop with no rate, an unplaced creature, a PvP rank not held |

## Who an item is built for

`wow_forever_coach/gearfit.py` labels an upgrade made for another spec, from the same weights as the score (rules
in the KB's `research/gear-fit.json`). Hybrids get "Fine while levelling" until their 31-point talent.

## Checked against published gear tables

`tools/gearfit_check.py` scores the model against levelling and pre-raid tables for every spec
(`tests/data/gearfit-refs.json`: item IDs, ranks and source URLs only); `tests/test_gearfit_refs.py` runs it
with floors. 721 of 845 reference picks land in our top three for the slot.

```sh
uv run python tools/gearfit_check.py --misses
```

The disagreements and the decision on each (no tuning to match a table):

| Where | Gap | Decision |
|---|---|---|
| All tables | top 3 at 86% | Forever re-itemised some Classic picks (Freezing Band, Hypnotic Blade): they rank lower, as they should. Floor 85% |
| Protection warrior | built 16 of 30 | Adaptive Combat Assistant reads made for melee damage: its tank value is an absorb the stat share doesn't count. Kept, floor 0.5 |
| Retribution paladin | top 3 64%, built 77% | tables favour spell damage and Intellect, the class guide Strength. Kept |
| Hunters, balance, elemental | built 71-80% | tables pick another role's best blue; still top 3 at 88-94%, shown labelled |
| Protection paladin | built 89% | tables pick damage pieces for levelling; same |
| Casters | tables partly Classic Era | flagged `era`, used only for items Forever didn't re-itemise |

## Where it differs from the addon

| Polestar in game | This server |
|---|---|
| quests, drops, crafts | also vendors (from ForeverDB.net) |
| bags only | bags and bank, as of the last logout |
| talent ranks that change weights (Mental Dexterity) | points per tree from Battle.net only |
| trained weapon skills | every weapon type the class can learn |
| ForeverLevelingBiS scores when installed | never |

## Rebuild

```sh
uv run python tools/game_items/export.py --build <client build> --dbcache <DBCache.bin>
uv run python tools/game_items/export.py --check          # offline: shape, build, five known items
git clone --depth 1 --branch v0.5.0.3 https://github.com/fitzforge/polestar /tmp/polestar
node tools/gear_reference/export.mjs --polestar /tmp/polestar
```

The daily KB refresh bumps `tools/polestar-tag` and reruns the exports; CI fails when one differs from the
committed file. `GEAR_REFERENCE_FILE=off` turns gear advice off. Per-item evidence for the reviewed drops: [gear-source review](gear-source-review.md).
