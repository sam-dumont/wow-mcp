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
   one process per spec (`tools/level_weights/sim60.py`, stored in `data/level-weights-sim60.json` with the
   preset's final stats and weapons at 60, `--stats`).
2. **Carried to level L by the game's tables**, one line each:
   - 1% crit and 1% hit add a per cent of the character's damage, while a point of spell damage or attack
     power adds the same at every level. So they scale by the damage at L over the simulator's damage at 60,
     both counting the character's stats: a caster's nuke as base damage / coefficient + spell damage (at
     60 the preset's final spell damage, at L none), a physical spec's 14 x weapon DPS + attack power (at
     60 the preset's weapon and final attack power, at L the median uncommon weapon usable at L and the
     level's base attack power, no gear). The first version scaled by the weapon or the nuke alone, which
     left the raid gear's damage in and put 1% hit at about 4 strength per budget point for arms, ret and
     enhancement.
   - Agility's crit part by crit per point at L against 60 (the client's tables' shape, anchored on the
     simulator's 60 value); the rest of agility (attack power) as at 60.
   - Hit counts at every level, linearly: a same-level creature misses 4% of spells (5% of melee), above the
     1% floor. A linear weight cannot stop at the cap; it does not need to while levelling: 76 of the 8,956
     armour and weapon items usable below level 50 carry hit at all, most +1%, so the chance that the next
     point of hit is wasted is about 0.
3. **Sourced rules** for what a raid fight at 60 never does (below).
4. **Judgments** from the guides' rankings for what no formula gives (below).
5. A bracket is the mean of its levels' computed weights; the judgments then read the bracket's values.

## The rules, and where each comes from

| Rule | What it does | Source |
|---|---|---|
| Regeneration is drinking time saved (casters' spirit and mp5) | In steady state a kill-and-rest cycle drinks back what it spends, so a mana regenerated is a mana not drunk: one mana a second saves 1/D seconds of rest a second (D: the drink's mana a second at L). A point of spell damage cuts the casts, and so both the casting and the mana to drink back, by coefficient / nuke damage. One mana a second = nuke damage / (coefficient x D) spell damage, whatever the cycle's length. Spirit: 1/8 mana a second outside the five-second rule. mp5: a fifth of a mana a second. The first versions priced a mana as extra casts, which ignored that the casts' mana is drunk back | Drinks: the Forever client's items with a vendor price whose use is a mana regeneration aura (SpellEffect 6, aura 85: points per 5 s), the usual drink of each required level (Refreshing Spring Water 8.4 mana a second at 1, Moonberry Juice 66.4 at 35, Morning Glory Dew 97.8 at 45, 140 at 55). Spells: Forever client tables at 1.60.1.71139. Spirit's rate: WoWSims Forever `sim/core/mana.go` (6.25 + Spirit/8 a second, every class) |
| A pool is not a rate | Intellect's mana (and stamina's health) is a pool: in steady state everything spent is drunk or eaten back, so a bigger pool only delays the next drink. Intellect is priced by the guide's ranking, never below its crit part; Life Tap gives stamina nothing (the health it converts is eaten back). A spender on a cooldown (ret, enhancement, hunters) gets no extra casts from more mana, so their spirit and mp5 are ranked too | the steady-state argument; the first version counted 15 mana an intellect once per 40 s kill, which made intellect a regeneration rate and put it at 1.4 to 3.1 spell damage for a shadow priest |
| The nuke | Priest: Smite, Mind Blast from 10. Mage: Fireball, then Frostbolt (frost, arcane) or Fireball (fire). Warlock: Shadow Bolt. Balance: Wrath. Elemental: Lightning Bolt | the guides' levelling rotations; ranks and trainer levels from `data/class-reference.json` |
| Spirit Tap (shadow) | For 15 s after a kill spirit counts double and half the regeneration goes on while casting | Forever client: talent 15270, aura 15271 (+100% spirit, aura 134 at 50%), 5 ranks at 20% each; 15 s over a 40 s kill (Polestar's route prior) |
| Hit when the preset caps it | Beast mastery, marksmanship and ranged survival wear enough hit to cap; hit's weight comes from a second run of the preset less its gear's hit rating (37 rating each) | `sim60.py --nohit` |
| Base attack power by level | Class base strength and agility at 25/40/50/60, linear between, through the class's formula and its attack power per point | wowsims/sod `base_stats.go`; hunters 2 ranged attack power per agility (WoWSims Forever `hunter.go`) |
| Levelling build | Protection warrior levels as arms, protection paladin as retribution; survival as the simulator's ranged Survival build (`sv.siml`) | `wowstats/levelspecs.py`; Warcraft Tavern's Forever guides for tanks; the owner for ranged survival |
| Low-level penalty | A rank below 20 loses 3.75% of its coefficient a level under 20 | cMaNGOS CalculateLevelPenalty |

**Assumptions, once.** Mana is what sets the rest (the cycle drinks back what it spends; health is eaten at
the same time); the trade above is first order (small changes, no other downtime); Spirit Tap's 15 s over a
40 s kill (Polestar's route prior). **The one free number**: the share of a kill's time spent outside the five-second rule (drinking, running,
looting, wanding). No public source; 0.5. Each bracket stores the range of spirit (and of what depends on it)
over 0 to 1 (`outside_5sr_range`).

## The judgments

What no formula gives is read from the guides' stat order. Each judgment is a row in
`data/level-weights-judgments.json`: the sentence, its strength, its sources with their game version, its
levels. Forever-specific guides (Warcraft Tavern's Forever levelling guides) outrank Classic Era ones;
Hardcore-only advice is left out.

- **Judged stats**: stamina and armour for every spec, intellect for every mana user, spirit and mp5 for a
  spender on a cooldown, spirit for a class without mana. A stat the guide leaves off its list ranks last.
- **Armour and spirit's health regeneration stay rankings.** Each has a one-line formula for what it saves
  (armour's damage reduction against a same-level creature; spirit's health a second), but the saved health
  then needs a conversion into damage (eating time saved, against kill time) that is not one line and has no
  source we would stand behind. So both rank last where the guide leaves them off.
- **STRONG**: three or more independent sources agree, none disagrees. **SPLIT**: they disagree; the
  Forever-specific source wins, else the majority (the row says which). **THIN**: fewer than three, none
  against, or no source at all (then the row says what the number stands for).
- **A ranking becomes a number one way for every row** (`leveleasy.judge`), per item-budget point (cost per
  point: primary stats and stamina 1, attack power 0.5, ranged attack power 0.4, spell damage 0.86, one
  school 0.7, mp5 2.5, armour 0.1, a rating point 1 so 1% crit 14 and 1% hit 10; [Allakhazam's itemization
  page](https://camelot.allakhazam.com/wiki/Itemization_Formulas_(WoW)), stamina at its pre-Burning Crusade
  cost): tied with valued stats, their value; between two, the geometric mean of the nearest above and
  below, never more than the one above; ranked last, half of the one above; ranked first, the one below
  (the least the order allows). Judged top-down. The geometric mean because the two neighbours differ by a
  ratio, not a difference; the cap because the guide's order is the judgment.
- **Wand**: a wand DPS is worth the wanded share x the nuke's cast time / its coefficient in spell damage;
  spell damage never raises wand damage. The shares are THIN rows, not computed: main damage 0.75 (the
  middle of "more than half"), filler 0.25 (the middle of "less than half"), finisher 0.04 (one source: the
  last 1-3% of the health at half a spell's DPS). Across their ranges a shadow priest's wand at 31-40 is 1.75
  to 3.5 spell damage per wand DPS (0.75 gives 2.62), a filler 0 to 1.75, a mage's finisher 0.07 to 0.22.
- **Hunter melee**: before the pet (1-10) melee attack power ranks with attack power; after, strength and
  melee attack power rank last (1 strength = 1 melee attack power for hunters; the scorer's `ap` is melee
  plus ranged).

Each SPLIT row also stores what the other source rule would give (`other_side`; the weights in
`split_other_side` of `data/level-weights.json`). The chosen side stays until the owner decides. At 31-40,
per point: shadow intellect 1.29 -> 0.98 and stamina 0.83 -> 0.41 under the majority; warlock stamina
0.06 -> 0.33-0.37; retribution spirit 0.28 -> 1.96; feral intellect 0.89 -> 0.22; the warlocks' wand
0.14 -> 1.38 (main until 35); shadow's wand 2.62 -> 0.87 under "Forever guide first" (filler). Arms and
fury: the same numbers either way.

36 rows: 10 STRONG, 18 SPLIT, 8 THIN. Four rest on one source or none: elemental's ranking (Warcraft
Tavern's Forever guide), the finisher share (one Reddit thread), main and filler shares (none).

| Spec | Judgment | Levels | What the guides say | Strength | Sources |
|---|---|---|---|---|---|
| PRIEST/shadow | stamina | 1-59 | Stamina ranks with spirit, below intellect and spell damage. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/priest-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/priest/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-priest-leveling-guide) |
| MAGE/fire | stamina | 1-59 | Stamina ranks below mp5 and above spirit. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/frost | stamina | 1-59 | Stamina ranks below mp5 and above spirit. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/arcane | stamina | 1-59 | Stamina comes last of the stats that carry weight. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d5asnk/) |
| WARLOCK/affliction | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/demonology | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/destruction | stamina | 1-59 | Stamina last of the caster stats in Forever; Classic guides put it second because Life Tap turns health into mana. | SPLIT (chosen: the Forever-specific source (Warcraft Tavern's Forever guide)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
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
| all wand users | wand role | 1-59 | Main damage: the wand fires more than half of a fight's time. Share 0.75 (range 0.5-1.0): no source gives a share; 0.75 is the middle of 'more than half' (0.5 to 1). | THIN | none |
| all wand users | wand role | 1-59 | Filler: the wand fires between spells, less than half of a fight's time. Share 0.25 (range 0.0-0.5): no source gives a share; 0.25 is the middle of 'less than half' (0 to 0.5). | THIN | none |
| all wand users | wand role | 1-59 | Finisher: the wand takes the last 1-3% of a creature's health, at about half a spell's DPS. Share 0.04 (range 0.02-0.06): one source: 2% of the health (middle of 1-3) at half the DPS is 4% of the time; 1-3% gives 0.02 to 0.06. | THIN | [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/) |

## Shadow priest, the one table wired

Per point, spell damage = 1; spirit's range is 0 to 1 of the time outside the five-second rule. Intellect
and stamina come from Warcraft Tavern's Forever guide: "Intellect/Spell Damage/Shadow Power >
Stamina/Spirit > Armor", so intellect ties with spell damage per budget point. Wand per wand DPS.

| Bracket | Int | Spi | Sta | mp5 | 1% crit | 1% hit | Wand DPS |
|---|---|---|---|---|---|---|---|
| 1-10 | 1.29 | 0.99 (0.43-1.56) | 0.99 | 1.82 | 0.8 | 0.7 | 1.57 |
| 11-20 | 1.29 | 0.67 (0.29-1.05) | 0.67 | 1.22 | 1.2 | 1.0 | 2.62 |
| 21-30 | 1.29 | 0.68 (0.29-1.07) | 0.68 | 1.25 | 2.0 | 1.7 | 2.62 |
| 31-40 | 1.29 | 0.83 (0.35-1.30) | 0.83 | 1.51 | 3.2 | 2.7 | 2.62 |
| 41-50 | 1.29 | 0.90 (0.39-1.42) | 0.90 | 1.65 | 5.0 | 4.2 | 1.22 |
| 51-59 | 1.29 | 0.90 (0.39-1.41) | 0.90 | 1.64 | 7.0 | 6.0 | 0.87 |

Staff of Lore (+40 spell damage, +5 intellect, +18 spirit) against Staff of the Shade (+15 stamina, +37 shadow
damage) at level 45: **62.7 against 50.5**; Lore wins at 15, 25, 35, 45 and 55.

## Every computed spec at 31-40

| Spec | Reference = 1 | Top five at 31-40 per point (crit and hit per 1%, weapon and wand per DPS) | Stamina | Status |
|---|---|---|---|---|
| PRIEST/shadow | Spell dmg | 1% crit 3.23, 1% hit 2.74, Wand DPS 2.62, mp5 1.51, Int 1.29 | 0.83 | wired |
| MAGE/arcane | Spell dmg | 1% hit 2.18, 1% crit 1.46, Int 1.16, Spell dmg 1.00, Arcane dmg 0.90 | 0.12 | not wired |
| MAGE/fire | Spell dmg | 1% hit 2.33, 1% crit 1.63, Spell dmg 1.00, Fire dmg 0.88, mp5 0.59 | 0.21 | not wired |
| MAGE/frost | Spell dmg | 1% hit 2.44, 1% crit 1.30, Spell dmg 1.00, Frost dmg 1.00, mp5 0.61 | 0.22 | not wired |
| WARLOCK/affliction | Spell dmg | 1% crit 1.10, Spell dmg 1.00, 1% hit 0.98, Shadow dmg 0.91, mp5 0.37 | 0.06 | not wired |
| WARLOCK/demonology | Spell dmg | 1% hit 1.34, Spell dmg 1.00, 1% crit 0.87, Fire dmg 0.75, mp5 0.37 | 0.06 | not wired |
| WARLOCK/destruction | Spell dmg | 1% hit 1.13, 1% crit 1.02, Spell dmg 1.00, Fire dmg 0.65, mp5 0.37 | 0.06 | not wired |
| SHAMAN/elemental | Spell dmg | 1% hit 2.72, 1% crit 1.91, Spell dmg 1.00, Nature dmg 0.88, mp5 0.75 | 0.12 | not wired |
| SHAMAN/enhancement | AP | 1% hit 18.11, Weapon DPS 14.17, 1% crit 10.42, Str 2.20, Agi 1.47 | 0.74 | not wired |
| PALADIN/retribution | AP | 1% hit 22.13, Weapon DPS 14.14, 1% crit 11.27, Str 2.40, Sta 2.00 | 2.00 | not wired |
| PALADIN/protection | AP | 1% hit 22.13, Weapon DPS 14.14, 1% crit 11.27, Str 2.40, Sta 2.00 | 2.00 | not wired |
| DRUID/balance | Spell dmg | 1% hit 1.11, Spell dmg 1.00, 1% crit 0.97, Arcane dmg 0.62, Nature dmg 0.38 | 0.09 | not wired |
| DRUID/feral | AP | Weapon DPS 8.64, 1% crit 6.17, 1% hit 4.17, Str 2.40, Agi 1.78 | 0.89 | not wired |
| WARRIOR/arms | AP | Weapon DPS 16.61, 1% hit 12.25, 1% crit 10.07, Str 2.20, Sta 1.39 | 1.39 | not wired |
| WARRIOR/fury | AP | 1% crit 11.11, 1% hit 10.09, Weapon DPS 8.88, Str 2.20, Sta 1.49 | 1.49 | not wired |
| WARRIOR/protection | AP | Weapon DPS 16.61, 1% hit 12.25, 1% crit 10.07, Str 2.20, Sta 1.39 | 1.39 | not wired |
| ROGUE/assassination | AP | Weapon DPS 7.33, 1% crit 6.92, 1% hit 5.13, Agi 1.55, Str 1.10 | 0.55 | not wired |
| ROGUE/combat | AP | Weapon DPS 10.09, 1% crit 5.37, 1% hit 4.76, Agi 1.47, Str 1.10 | 0.55 | not wired |
| ROGUE/subtlety | AP | Weapon DPS 8.24, 1% crit 5.34, 1% hit 4.09, Agi 1.46, Str 1.10 | 0.55 | not wired |
| HUNTER/beastmastery | RAP | 1% crit 10.80, 1% hit 10.49, Weapon DPS 8.47, Agi 2.63, AP 1.05 | 0.10 | not wired |
| HUNTER/marksmanship | RAP | Weapon DPS 9.80, 1% crit 9.64, 1% hit 8.79, Agi 2.59, AP 1.04 | 0.09 | not wired |
| HUNTER/survival | RAP | 1% crit 10.32, Weapon DPS 9.46, 1% hit 8.04, Agi 3.02, AP 1.05 | 0.09 | not wired |

## What the checks say

`tools/level_weights/checks.py` compares each table with what the guides agree on (ForeverDB's Leveling
table fills the stats we do not compute). Still failing, all where Warcraft Tavern's Forever guide differs
from the Classic guides the check was written from:

- **Warlocks** (3): "stamina above spirit and intellect" and "spirit last". Forever's guide ranks
  spirit/intellect above stamina. Reaching the Classic order would need stamina to be worth more than a
  rate: with Life Tap the health is eaten back like mana is drunk back (eating and drinking run at once,
  so Life Tap only moves the cost from one pool to the other), so stamina's case would have to be survival
  (pulling more creatures, fewer deaths), which no formula here prices.
- **Fire and frost mages**: "intellect at least spell damage". Forever's guide has Spell Damage > Intellect
  for them (arcane: Intellect first, and it holds).
- **Balance**: "spell damage >= intellect > spirit > stamina": Forever's guide ties spirit and stamina.
- **Gaps** (a stat a guide names with a weight under the check's threshold): crit and hit for casters
  below 30 (1% of an ungeared nuke is small), warlock and beast mastery stamina, hunter and elemental
  intellect at 15-25.

## History

The first two variants, a full model with a per-class rotation (`levelmodel.py`) and a simple one on the
shadow priest only (`levelsimple.py`), were deleted with their tests: the simulator's 60 weights carried
down plus sourced rules reach the same staff order with no rotation code to keep per class.
