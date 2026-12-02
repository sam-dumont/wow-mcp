# Levelling stat weights by level

Issue #491. The gear score's Leveling weights were ForeverDB's: one table per spec, the same at every level,
made from the raid table by a fixed rule (stamina at least 0.8 x the main stat, spirit x 0.6). For a shadow
priest in the 40s that priced 15 stamina above 18 spirit and 5 intellect plus 3 more spell damage, so Staff
of the Shade (+15 stamina, +37 shadow damage) beat Staff of Lore (+40 spell damage, +5 intellect, +18 spirit).

This page is the method behind `data/level-weights.json` (`wowstats/leveleasy.py`, built by
`tools/level_weights/export.py`, judgments in `data/level-weights-judgments.json`). 22 specs are computed,
levels 1-59 in six brackets; level 60 keeps the existing table. **Only the shadow priest reaches the gear
scorer**; the other 21 are stored as "computed, not wired" until the owner has seen them, and the five healer
specs stay "not modelled yet: ForeverDB table".

## What a weight means

How much one point of a stat adds to damage, over what one point of the spec's reference stat adds (spell
damage for casters, attack power for melee, ranged attack power for hunters = 1). One point is +1 of a stat,
+1% crit or hit, +1 wand or weapon DPS. The gear scorer reads ratings: `critRating` = (+1% crit) / 14,
`hitRating` = (+1% hit) / 10.

## How a table is made

1. **Level 60, from the simulator.** WoWSims Forever's own stat-weight calculation (`core.StatWeights`: DPS
   with +N of each stat against the baseline) for the spec's levelling build, 12,500 iterations, seed 101,
   one process per spec (`tools/level_weights/sim60.py`, stored in `data/level-weights-sim60.json`).
2. **Carried to level L by the game's tables**, one line each:
   - 1% crit and 1% hit are worth a per cent of the damage, and the damage grows with level, while a point of
     spell damage or attack power adds the same at every level. So they scale by the damage at L against 60:
     a caster's main nuke's damage over its coefficient (client tables), a physical spec's weapon DPS (the
     median uncommon weapon of its kind usable at L, from Forever's item table).
   - Agility's and intellect's crit part by crit per point at L against 60 (the client's tables' shape,
     anchored on the simulator's own 60 value); the rest of agility (attack power) as at 60.
   - Hit counts at every level: a same-level creature misses 4% of spells (5% of melee), above the 1% floor.
3. **Sourced rules** for what a raid fight at 60 never does (below).
4. **Judgments** for the three things no formula gives: stamina, how much of a fight is wanded, hunter melee.
5. A bracket is the mean of its levels' computed weights; the judgments then read the bracket's values.

## The rules, and where each comes from

| Rule | What it does | Source |
|---|---|---|
| Mana is damage (casters) | A caster spams a nuke with no cooldown, so one mana a second is worth the nuke's damage per mana, over what one spell damage adds a second (coefficient / cast time). Intellect: 15 mana spent once per kill of 40 s. Spirit: 1/8 mana a second outside the five-second rule. mp5: a fifth of a mana a second | Spells: Forever client tables (SpellEffect, SpellLevels, SpellMisc, SpellCastTimes, SpellPower) at 1.60.1.71139. Spirit's rate: WoWSims Forever `sim/core/mana.go` (6.25 + Spirit/8 a second, every class). 15 mana / 10 health a point: cMaNGOS StatSystem. 40 s a kill: Polestar's route prior |
| The nuke | Priest: Smite, Mind Blast from 10. Mage: Fireball, then Frostbolt (frost, arcane) or Fireball (fire). Warlock: Shadow Bolt. Balance: Wrath. Elemental: Lightning Bolt | the guides' levelling rotations; ranks and trainer levels from `data/class-reference.json` |
| Mana is damage (physical: ret, enhancement, hunters) | Their spender has a cooldown, so the simulator's rotation already caps what mana buys: intellect is the simulator's, carried by the spender's damage per mana at L against 60 (Holy Strike, Earth Shock, Arcane Shot); read as 15 mana a kill, it prices spirit and mp5 the caster way | client tables; base mana by level (wowsims/sod `octbasempbyclass.txt`, Classic's table) for Arcane Shot's per-cent cost |
| Spirit Tap (shadow) | For 15 s after a kill spirit counts double and half the regeneration goes on while casting | Forever client: talent 15270, aura 15271 (+100% spirit, aura 134 at 50%), 5 ranks at 20% each |
| Life Tap (warlocks) | Health is mana one for one, so a stamina's 10 health are 10 mana a kill: a floor under the stamina judgment | Forever client: Life Tap converts $m1 health into $m1 mana (spell 1454) |
| Hit when the preset caps it | Beast mastery, marksmanship and ranged survival wear enough hit to cap; hit's weight comes from a second run of the preset less its gear's hit rating (37 rating each) | `sim60.py --nohit` |
| Levelling build | Protection warrior levels as arms, protection paladin as retribution (their tables are the same); survival as the simulator's ranged Survival build (`sv.siml`), not the melee preset | `wowstats/levelspecs.py`; Warcraft Tavern's Forever guides for tanks; the owner for ranged survival |
| Low-level penalty | A rank below 20 loses 3.75% of its coefficient a level under 20 | cMaNGOS CalculateLevelPenalty |
| Armour | ForeverDB's raid table, as it is | no formula or published number |

**The one assumption**: the share of a kill's time spent outside the five-second rule (drinking, running,
looting, wanding). No public source; 0.5. Each bracket stores the range of spirit (and of what depends on it)
over 0 to 1 (`outside_5sr_range`).

## The judgments

Stamina has no formula (no public model prices deaths or rests per point), the wanded share of a fight is a
play style, and hunter melee is a play style. Each is a row in `data/level-weights-judgments.json`: the
sentence, its strength, its sources with their game version, its levels. Forever-specific guides (Warcraft
Tavern's Forever levelling guides) outrank Classic Era ones; Hardcore-only advice is left out.

- **STRONG**: three or more independent sources agree, none disagrees. **SPLIT**: they disagree; the
  Forever-specific source wins, else the majority (the row says which). **THIN**: fewer than three, none
  against.
- **A ranking becomes a number one way for every row** (`leveleasy.judge`), per item-budget point (cost per
  point: primary stats and stamina 1, attack power 0.5, ranged attack power 0.4, spell damage 0.86, one
  school 0.7, mp5 2.5, armour 0.1, a rating point 1 so 1% crit 14 and 1% hit 10; [Allakhazam's itemization
  page](https://camelot.allakhazam.com/wiki/Itemization_Formulas_(WoW)), stamina at its pre-Burning Crusade
  cost): tied with computed stats, it takes their value; between two, the geometric mean of the nearest
  above and below, never more than the one above (a computed stat the guide ranks lower can be worth more:
  then it takes the one above's); ranked last, half of the one above. A stat the guide leaves off its list
  ranks last. The geometric mean because the two neighbours differ by a ratio, not a difference; the cap
  because the guide's order is the judgment.
- **Wand**: a wand DPS is worth the wanded share x the nuke's cast time / its coefficient in spell damage;
  spell damage never raises wand damage. The share by role: main damage 0.75 (more than half the fight: the
  middle of 0.5 to 1), filler 0.25, finisher 0.04 (the last 1-3% of a creature's health at a wand doing
  about half a spell's DPS). Forever's wands are read from Forever's item table, not Classic's.
- **Hunter melee**: before the pet (1-10) melee attack power ranks with attack power; after, strength and
  melee attack power rank last (1 strength = 1 melee attack power for hunters; the scorer's `ap` is melee
  plus ranged).

33 rows: 10 STRONG, 18 SPLIT, 5 THIN.

| Spec | Judgment | Levels | What the guides say | Strength | Sources |
|---|---|---|---|---|---|
| PRIEST/shadow | stamina | 1-59 | Stamina ranks with spirit, below intellect and spell damage. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/priest-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/priest/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-priest-leveling-guide) |
| MAGE/fire | stamina | 1-59 | Stamina ranks below mp5 and above spirit. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/frost | stamina | 1-59 | Stamina ranks below mp5 and above spirit. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/arcane | stamina | 1-59 | Stamina comes last of the stats that carry weight. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d5asnk/) |
| WARLOCK/affliction | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. Life Tap's own mana is the floor. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/demonology | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. Life Tap's own mana is the floor. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/destruction | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. Life Tap's own mana is the floor. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| DRUID/balance | stamina | 1-59 | Stamina ranks with spirit, below intellect. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/druid-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-druid-leveling-guide) |
| DRUID/feral | stamina | 1-59 | Stamina ranks below strength and agility. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/druid-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/druid/feral/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-druid-leveling-guide) |
| WARRIOR/arms | stamina | 1-59 | Stamina ranks between strength and agility. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warrior-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warrior/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/g91abt/question_about_warrior_lvling_agi_vs_str/) |
| WARRIOR/fury | stamina | 1-59 | Stamina ranks between strength and agility. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warrior-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warrior/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/g91abt/question_about_warrior_lvling_agi_vs_str/) |
| ROGUE/assassination | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| ROGUE/combat | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| ROGUE/subtlety | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| HUNTER/beastmastery | stamina | 1-59 | Stamina ranks below spirit and above strength. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/marksmanship | stamina | 1-59 | Stamina ranks below spirit and above strength. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/survival | stamina | 1-59 | Stamina ranks below spirit and above strength. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| PALADIN/retribution | stamina | 1-59 | Stamina ranks between strength and spell power. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/paladin-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-paladin-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/paladin/leveling-tips) |
| SHAMAN/enhancement | stamina | 1-59 | Stamina is not on the enhancement list; it ranks last. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/shaman-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/shaman/enhancement/leveling-tips) |
| SHAMAN/elemental | stamina | 1-59 | Stamina ranks below spirit. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/shaman-leveling/) |
| PRIEST/shadow | wand | 1-59 | The wand is the main damage until the early 40s, then a filler; no wand before level 5. Shares: 5-42 0.75; 43-59 0.25. | SPLIT (chosen: the majority (main until 40 to 45; 42 is the middle); Warcraft Tavern's Forever shadow build uses the wand as its filler) | [Forever](https://www.warcrafttavern.com/forever/guides/priest-leveling/), [Classic Era](https://us.forums.blizzard.com/en/wow/t/classic-wand-vs-mind-blast/282607), [Classic Era](https://www.reddit.com/r/classicwow/comments/7iieiw/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-priest-leveling-guide), [Classic Era](https://forum.nostalrius.org/viewtopic.php?t=31668) |
| WARLOCK/affliction | wand | 1-59 | After the DoTs the wand does the rest until level 29; from 30 Drain Life takes over and the wand only finishes. Shares: 5-29 0.75; 30-59 0.04. | SPLIT (chosen: the Forever-specific source (until 29); Classic sources say 30 to 40) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| WARLOCK/demonology | wand | 1-59 | After the DoTs the wand does the rest until level 29; from 30 Drain Life takes over and the wand only finishes. Shares: 5-29 0.75; 30-59 0.04. | SPLIT (chosen: the Forever-specific source (until 29); Classic sources say 30 to 40) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| WARLOCK/destruction | wand | 1-59 | After the DoTs the wand does the rest until level 29; from 30 Drain Life takes over and the wand only finishes. Shares: 5-29 0.75; 30-59 0.04. | SPLIT (chosen: the Forever-specific source (until 29); Classic sources say 30 to 40) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| MAGE/arcane | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the Forever-specific source and the majority) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| MAGE/fire | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the Forever-specific source and the majority) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| MAGE/frost | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the Forever-specific source and the majority) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| HUNTER/beastmastery | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/beastmastery | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |
| HUNTER/marksmanship | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/marksmanship | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |
| HUNTER/survival | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/survival | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |

## Shadow priest, the one table wired

Per point, spell damage = 1; spirit's range is 0 to 1 of the time outside the five-second rule. Stamina is
tied with spirit (Warcraft Tavern's Forever guide). Wand per wand DPS.

| Bracket | Int | Spi | Sta | mp5 | 1% crit | 1% hit | Wand DPS |
|---|---|---|---|---|---|---|---|
| 1-10 | 3.13 | 0.85 (0.36-1.33) | 0.85 | 1.55 | 1.4 | 1.2 | 1.57 |
| 11-20 | 1.69 | 0.45 (0.19-0.70) | 0.45 | 0.82 | 2.1 | 1.8 | 2.62 |
| 21-30 | 1.43 | 0.37 (0.16-0.59) | 0.37 | 0.68 | 3.3 | 2.8 | 2.62 |
| 31-40 | 1.58 | 0.41 (0.18-0.65) | 0.41 | 0.75 | 5.4 | 4.6 | 2.62 |
| 41-50 | 1.77 | 0.46 (0.20-0.72) | 0.46 | 0.84 | 8.3 | 7.1 | 1.22 |
| 51-59 | 1.97 | 0.51 (0.22-0.80) | 0.51 | 0.93 | 11.8 | 10.0 | 0.87 |

Staff of Lore (+40 spell damage, +5 intellect, +18 spirit) against Staff of the Shade (+15 stamina, +37 shadow
damage) at level 45: **57.2 against 43.9**. Lore wins at every level from 15 to 55.

## Every computed spec at 31-40

| Spec | Reference = 1 | Top five at 31-40, ordered by value per item-budget point (weight per point; crit and hit per 1%) | Stamina | Status |
|---|---|---|---|---|
| PRIEST/shadow | Spell dmg | Int 1.58, Shadow dmg 1.00, Spell dmg 1.00, 1% hit 4.60, Spi 0.41 | 0.41 | wired |
| MAGE/arcane | Spell dmg | Int 1.62, Arcane dmg 0.90, Spell dmg 1.00, 1% hit 5.32, mp5 0.80 | 0.16 | not wired |
| MAGE/fire | Spell dmg | Int 1.26, Fire dmg 0.88, Spell dmg 1.00, 1% hit 5.86, 1% crit 4.10 | 0.21 | not wired |
| MAGE/frost | Spell dmg | Int 1.60, Frost dmg 1.00, Spell dmg 1.00, 1% hit 5.84, mp5 0.80 | 0.28 | not wired |
| WARLOCK/affliction | Spell dmg | Shadow dmg 0.91, Spell dmg 1.00, Int 0.79, Sta 0.44, 1% hit 3.59 | 0.44 | not wired |
| WARLOCK/demonology | Spell dmg | Spell dmg 1.00, Fire dmg 0.75, Int 0.76, 1% hit 4.91, Sta 0.44 | 0.44 | not wired |
| WARLOCK/destruction | Spell dmg | Spell dmg 1.00, Fire dmg 0.65, Int 0.78, Shadow dmg 0.35, Sta 0.44 | 0.44 | not wired |
| SHAMAN/elemental | Spell dmg | Int 1.96, Nature dmg 0.88, Spell dmg 1.00, 1% hit 6.81, mp5 0.97 | 0.15 | not wired |
| SHAMAN/enhancement | AP | 1% hit 39.91, Str 2.20, AP 1.00, 1% crit 22.97, Spell dmg 1.40 | 0.74 | not wired |
| PALADIN/retribution | AP | 1% hit 42.83, Str 2.40, Holy dmg 1.60, Spell dmg 1.95, AP 1.00 | 2.00 | not wired |
| PALADIN/protection | AP | 1% hit 42.83, Str 2.40, Holy dmg 1.60, Spell dmg 1.95, AP 1.00 | 2.00 | not wired |
| DRUID/balance | Spell dmg | Spell dmg 1.00, Int 1.05, Arcane dmg 0.62, 1% hit 5.96, Nature dmg 0.38 | 0.15 | not wired |
| DRUID/feral | AP | Agi 2.64, Str 2.40, AP 1.00, 1% crit 16.82, 1% hit 11.36 | 1.00 | not wired |
| WARRIOR/arms | AP | 1% hit 22.99, Str 2.20, AP 1.00, Sta 1.85, Agi 1.70 | 1.85 | not wired |
| WARRIOR/fury | AP | Str 2.20, AP 1.00, Sta 1.96, Agi 1.92, 1% hit 18.94 | 1.96 | not wired |
| WARRIOR/protection | AP | 1% hit 22.99, Str 2.20, AP 1.00, Sta 1.85, Agi 1.70 | 1.85 | not wired |
| ROGUE/assassination | AP | Agi 2.00, AP 1.00, Str 1.10, 1% hit 10.40, 1% crit 14.02 | 0.55 | not wired |
| ROGUE/combat | AP | AP 1.00, Agi 1.86, Str 1.10, 1% hit 10.26, 1% crit 11.57 | 0.55 | not wired |
| ROGUE/subtlety | AP | AP 1.00, Agi 1.85, Str 1.10, 1% hit 8.82, 1% crit 11.50 | 0.55 | not wired |
| HUNTER/beastmastery | RAP | Agi 3.07, RAP 1.00, 1% hit 23.04, AP 1.03, 1% crit 23.71 | 0.06 | not wired |
| HUNTER/marksmanship | RAP | Agi 2.98, RAP 1.00, AP 1.03, 1% hit 19.31, 1% crit 21.16 | 0.06 | not wired |
| HUNTER/survival | RAP | Agi 3.50, RAP 1.00, AP 1.09, Int 2.11, 1% hit 18.76 | 0.18 | not wired |

## What the checks say

`tools/level_weights/checks.py` compares each table with what the guides agree on (ForeverDB's Leveling
table fills the stats we do not compute). Still failing:

- **Warlocks** (3): "stamina above spirit and intellect". The Classic guides say so; Warcraft Tavern's
  Forever guide ranks stamina last, and the Forever source wins. A judgment, not a bug.
- **Balance**: "spell damage >= intellect > spirit > stamina": intellect comes out just above spell damage
  (1.05) from mana is damage.
- **Gaps** (a stat a guide names that has no weight): arcane and elemental stamina at every level (the
  judgment ranks it last of what carries weight and the stat above is small), beast mastery stamina, early
  hunter stamina, the mages' wand at 15 (finisher share), frost crit at 21-30 (Frostbolt's damage per
  coefficient is low at that rank).

## History

The first two variants, a full model with a per-class rotation (`levelmodel.py`) and a simple one on the
shadow priest only (`levelsimple.py`), were deleted with their tests: the simulator's 60 weights carried
down plus sourced rules reach the same staff order with no rotation code to keep per class.
