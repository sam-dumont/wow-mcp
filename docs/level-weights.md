# Levelling stat weights by level

**For:** players asking why the gear page ranks an item the way it does, and contributors changing the weights.

Every gear score reads one generated file, `data/level-weights.json`: 27 specs, six levelling brackets
through 59, then a PvE or PvP profile at 60. A stat a profile doesn't list adds zero.

## How to read a weight

A weight is what one point of a stat adds, against one point of the spec's reference stat (= 1):

| Spec type | Reference | One point of... |
|---|---|---|
| Casters, healers | spell damage (healers: healing) | +1 stat, +1% crit or hit, +1 wand DPS |
| Melee | attack power | +1 stat, +1% crit or hit, +1 weapon DPS |
| Hunters | ranged attack power | same |

Ratings convert: `critRating` = 1% crit / 14, `hitRating` = 1% hit / 10.

Example, shadow priest (spirit in brackets: its range, below):

| Bracket | Int | Spi | Sta | mp5 | 1% crit | 1% hit | Wand DPS |
|---|---|---|---|---|---|---|---|
| 1-10 | 0.43 | 0.79 (0.34-1.24) | 1.11 | 1.45 | 0.8 | 0.7 | 1.57 |
| 11-20 | 0.17 | 0.53 (0.23-0.84) | 0.24 | 0.98 | 1.2 | 1.0 | 2.62 |
| 21-30 | 0.15 | 0.55 (0.23-0.86) | 0.22 | 1.00 | 2.0 | 1.7 | 2.62 |
| 31-40 | 0.19 | 0.66 (0.28-1.04) | 0.29 | 1.21 | 3.2 | 2.7 | 2.62 |
| 41-50 | 0.48 | 0.72 (0.31-1.13) | 0.73 | 1.32 | 5.0 | 1.5 | 1.22 |
| 51-59 | 0.67 | 0.79 (0.34-1.24) | 0.89 | 1.44 | 7.0 | 0 | 0.87 |

At 45, Staff of Lore scores 55.4 and Staff of the Shade 48.0. Hit falls to 0 from 45: Shadow Focus already
puts the spells on the miss floor against a same-level creature.

## Where each weight comes from

| Piece | Method | Source |
|---|---|---|
| Damage at 60 | the simulator's stat weights for the spec's levelling build, 12,500 iterations, seed 101 (`sim60.py`) | [WoWSims Forever](https://github.com/wowsims/forever), pinned |
| Crit, hit at level L | scaled by the character's damage at L over damage at 60 | Forever client tables |
| Hit cap | only the hit left below a same-level creature's miss floor, after the levelling talents | client talent data; the KB's talent paths |
| Spirit, mp5 | drinking time saved: mana regenerated is mana not drunk, priced with the level's usual vendor drink | client items and spells; spirit rate from WoWSims |
| Intellect, stamina | a bigger pool means fewer sits; stamina also survives an add (0.043 a kill, 300 s a death) | client expected creature stats; Polestar's kill-time priors |
| Armour, some spirit | judgments: the majority of independent guides' stat orders, one Forever guide breaks a tie | `data/level-weights-judgments.json` |
| Dungeon healing, 1-59 | extra casts from intellect and regeneration in a 2-minute pull | Forever client heal ranks |
| Healing at 60 | 1,200 paired simulated fights per stat, seed 101 | [pinned healing engine](https://github.com/Ltz-lab/forever-engine/tree/2b9a52954044456861edb12eb584e296fd44e40b) |
| Tanks at 60 | incoming damage saved per stat, as stamina | simulator fixtures |
| PvP | each spec's sourced stat priority, stamina next to the main stat | the guides, per spec |
| Low-level spells | a rank below 20 loses 3.75% of its coefficient per level under 20 | cMaNGOS |

A bracket is the mean of its levels. Protection warriors level as Arms, protection paladins as Retribution,
Survival at range (`wow_forever_coach/levelspecs.py`).

**The one free number:** the share of a kill spent outside the five-second rule (drinking, running, looting,
wanding). No public source, so 0.5, and each bracket stores spirit's range over 0 to 1.

## Game rules applied

The `ruleset` block of `data/level-weights-judgments.json` holds each rule with its source and date. From
the [1 December patch notes](https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-december-1-2026):

| Rule | Effect on weights |
|---|---|
| 15 health per stamina (was 10) | stamina's pool grows |
| Drinks +25% mana | spirit and mp5 worth a fifth less |
| Open-world enemies +20% damage, same health | kills take as long, stamina rises |

A rule already in the client build is counted once.

## Where the checks disagree

`tools/level_weights/checks.py` compares each table at levels 5 to 55 with the guides' stat orders:

| Spec | Disagreement |
|---|---|
| Arcane mage | spirit below mp5 (spirit only wins past 64% of time outside the five-second rule) |
| Retribution, protection paladin | spell damage above spirit, agility and stamina |
| Rogues | attack power beats agility per budget point |
| Fury warrior at 15 | stamina just below agility |
| Warlocks, balance from 25 | spirit under a tenth of spell damage |
| Shadow, hunters, physical mana users | computed intellect and stamina differ from the guides' order |

Everything else passes. Items can swap order at 60, where the endgame profile takes over.

## Rebuild and use

```sh
uv run python tools/level_weights/export.py --wago DIR --sod DIR   # rebuild from client CSVs and wowsims/sod
uv run python tools/level_weights/export.py --check                # recompute every bracket offline
uv run python tools/level_weights/checks.py OUT.json
```

The gear page's "copy for Forever Leveling BiS" string carries all six brackets and the level-60 profile in
the addon's bracket syntax; the Pawn scale holds the current level's weights.
