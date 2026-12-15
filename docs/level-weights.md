# Levelling stat weights by level

**For:** players who want to know why the gear page ranks an item the way it does below 60, and contributors changing the weights. **At the end:** you know where every levelling weight comes from, which ones are judgments, and what the checks say.

Issue #491. The gear score's Leveling weights were ForeverDB's: one table per spec, the same at every level,
made from the raid table by a fixed rule (stamina at least 0.8 x the main stat, spirit x 0.6). For a shadow
priest in the 40s that priced 15 stamina above 18 spirit and 5 intellect plus 3 more spell damage, so Staff
of the Shade (+15 stamina, +37 shadow damage) beat Staff of Lore (+40 spell damage, +5 intellect, +18 spirit).

All 27 specs have six levelling brackets through 59. At 60 the default is PvE, or PvP if selected. Scores, gear history, fit comparisons and addon exports read one generated file, `data/level-weights.json`. Each stat outside the selected profile contributes zero. Item sources and set bonus stats have their own provenance.

## Healing and level 60

- **Dungeon healing, levels 1–59.** The five healer specs use trained direct-heal ranks from the Forever client. The reference is one point of healing. A two-minute pull spends half its time casting and half outside the five-second rule. The calculation prices extra casts from Intellect and regeneration against the casts time and mana allow. It includes the starting class attributes and ranks learned at each level. Holy and Discipline share Priest's trained direct heals in these brackets. Instant spells, downranking, overhealing and the player's talent choices can change the result.
- **PvE damage.** The cap profile uses the measured slopes from each spec's WoWSims Forever preset. Survival Hunter uses the melee preset at cap. Below cap its levelling build uses ranged weapon damage. Spell and weapon stats retain their own units. [WoWSims Forever](https://github.com/wowsims/forever).
- **PvE healing.** We ran 1,200 paired fights per stat and spec with seed 101. The same 180-second preset ran with and without each stat change. The file records effective healing per second, the best ten-second window, and the paired standard error. Positive changes above twice that error count. Discipline uses the 31/20 healing build with Penance. The simulation includes overhealing estimates from dungeon logs. Its fixtures and the current game can differ. [Pinned healing engine](https://github.com/Ltz-lab/forever-engine/tree/2b9a52954044456861edb12eb584e296fd44e40b) · [Priest builds](https://foreverpriests.com/) · [Independent healing simulations](https://swingtimer.com/wow-forever/stat-weights/).
- **Protection.** Two shield tank fixtures measure the change in incoming damage when adding armour, avoidance, block or defence. We convert the increase in time to live to Stamina at the live 15 health per point. We correct the fixture's health for the live Stamina change. A point of damage reduces fight time by its share of total party DPS. The reference party has the tank, one healer and three damage dealers at the median simulated DPS. A percent shorter fight at break-even survival offsets a percent of effective health. The encounter models physical incoming damage. [Simulator fixtures](https://github.com/Ltz-lab/forever-engine/tree/2b9a52954044456861edb12eb584e296fd44e40b/fixtures/forever-gaps).
- **PvP.** Each spec has a sourced gear priority. We start Stamina alongside the strongest attribute or spell stat per item-budget point and adjust the listed stats by the smallest squared change that satisfies their order. Weapon DPS retains its per-hand slope. Healers use burst healing for throughput and sustained healing for regeneration. Damage dealers price hit from the damage a landed attack recovers against an equal-level player, below the hit cap. The linear profile cannot tell how much hit a character already has from gear and talents. Enemy resistance, crowd control, dispels and the player's battleground assignment can change the best choice. A tier-list position gives no bonus to an item's score. [All spec priorities](https://foreverbattlegrounds.com/gearing/) · [Character builder method](https://wowforeverinfo.com/character-builder/) · [Player-written PvP guides](https://mobalytics.gg/wow-forever/pvp-class-guides).
- **Comparison with Forever Leveling BiS.** Its author describes dungeon healing below cap and a raid-healing simulation at 60. We compared methods and rankings. Our files contain measurements from the pinned simulators and calculations from client data. [Addon release notes](https://www.curseforge.com/wow/addons/forever-leveling-bis/files/9971675).

Reproduce the healer and tank measurements with `tools/level_weights/heal60.py` and `tank60.py` against the pinned engine. The exporter's `--check` recomputes all 162 levelling brackets and 54 cap profiles using the committed inputs.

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
     level's base attack power, no gear).
   - Agility's crit part by crit per point at L against 60 (the client's tables' shape, anchored on the
     simulator's 60 value); the rest of agility (attack power) as at 60.
   - Hit counts only below the cap against the creature a levelling kill is: one of the player's level. The
     simulator fights a raid boss three levels up (17% spell miss, 8% melee), where every point of hit
     lands. A same-level creature misses 4% of spells over a 1% floor (3% of hit counts at all) and 5% of
     melee (no floor). The hit the levelling build's talents give at L fills that room first: the class's
     consensus talent path in the knowledge base (`research/classes.json`, `paths`) says when each rank is
     taken, and the client says what a rank gives (the talent's rank curve). What is left, at most the whole
     1%, is what the next point of gear hit buys (`leveleasy.useful_hit`). Shadow Focus is 1% a rank for
     Mind Blast and Mind Flay, taken at 21, 36 and 45-47: from 45 a shadow priest's spells sit on the floor
     against a same-level creature and gear hit is worth 0. The same rule zeroes frost mage hit from 15
     (Precision 2/4/6%), affliction warlock hit from 12 (Suppression) and enhancement shaman hit from 36
     (Tidal Focus, against a two-hander's 5%). Gear hit already worn is not counted: 76 of the 8,956 armour
     and weapon items usable below level 50 carry hit at all, most +1%.
3. **Sourced rules** for what a raid fight at 60 never does (below).
4. **Judgments** from the guides' rankings for what no formula gives (below).
5. A bracket is the mean of its levels' computed weights; the judgments then read the bracket's values.

## The rules, and where each comes from

| Rule | What it does | Source |
|---|---|---|
| Regeneration is drinking time saved (casters' spirit and mp5) | In steady state a kill-and-rest cycle drinks back what it spends, so a mana regenerated is a mana not drunk: one mana a second saves 1/D seconds of rest a second (D: the drink's mana a second at L). A point of spell damage cuts the casts, and so both the casting and the mana to drink back, by coefficient / nuke damage. One mana a second = nuke damage / (coefficient x D) spell damage, whatever the cycle's length. Spirit: 1/8 mana a second outside the five-second rule. mp5: a fifth of a mana a second | Drinks: the Forever client's items with a vendor price whose use is a mana regeneration aura (SpellEffect 6, aura 85: points per 5 s), the usual drink of each required level (Refreshing Spring Water 10.6 mana a second at 1, Moonberry Juice 83.0 at 35, Morning Glory Dew 122.2 at 45, 147 at 55, the 1 December patch included; the lower of the two drinks at 55 on a tie). Spells: Forever client tables at 1.60.1.71427. Spirit's rate: WoWSims Forever `sim/core/mana.go` (6.25 + Spirit/8 a second, every class) |
| A pool is not a rate (intellect and stamina) | Everything spent is drunk or eaten back, so a bigger pool only means fewer sits. A kill takes `drain` from a pool of size `P`: `drain / P` sits a kill. A sit's fixed cost is one regeneration tick (half a tick before the first, half wasted on the last), so a point adding `p` to the pool saves `tick x drain x p / P^2` seconds a kill, a share of the cycle (the kill's 40 s plus the longer of eating and drinking it back) worth that share of the damage at L in the reference stat. A caster's intellect also gets the deaths term below on an add's mana (an add's kill comes inside the fight, with no pull between to regenerate; out of mana a caster has only its wand). Intellect adds its crit part. No mana spent, no intellect: warriors, rogues, a druid in form | the steady-state argument; tick: cMaNGOS `Player::RegenerateAll` (2 s; food and drink auras 84 and 85 add on it) |
| The kill | One same-level open-world creature: the client's expected health, melee DPS and armour constant at L (`ExpectedStat`), the ruleset's open-world damage. Fight length: Polestar's kill-time priors (11 s at 1 to 30 s at 60) times its class factor. Mana: a caster's spells carry the damage the wand doesn't (creature health x spell share / the nuke's damage per mana); a physical spec casts its spender each cooldown (ret: Judgement and the seal it puts back; hunters: Arcane Shot, and Serpent Sting once a kill); less the spirit regeneration of the kill. Health: the creature's DPS for the part of the fight it reaches the character (melee all of it; ranged after its run in from the spender's range at 7 yards a second; once a hunter's or warlock's pet tanks, from level 10, only the adds: the pet holds the kill's creature, not an incidental one), less what the kit's armour stops | client `ExpectedStat`, `SpellCooldowns`, `SpellRange`, `SpellLevels` (Tame Beast, Summon Voidwalker) at 1.60.1.71427; Polestar `params.rs` and `params.js` at the pinned tag |
| The kit | The pools and armour count the character's gear: per slot, the mean uncommon item of its armour type usable from L-5 to L (like the weapons). Plate from 40 for warriors and paladins (mail before), mail from 40 for hunters and shamans (leather before). Base health below 25 follows the client's expected player health curve, anchored on the class's 25 | `data/game-items.json`; wowsims/sod `base_stats.go`; client `ExpectedStat.PlayerHealth` |
| Deaths (stamina) | An incidental creature joins a kill at Polestar's rate (0.043 a kill) and kills the character when the bar can't take its fight on top: first order, the share of the bar the add's fight costs (an add reaches a pet's master too). A death costs Polestar's 300 s. A stamina point saves `0.043 x 300 x add loss x 15 / P^2` seconds a kill on top of the sits; a caster's intellect the same on the add's mana. A caster dies only when both bars run out (out of mana alone it wands and fears, low on health alone it heals or kills first), so each term is weighed by the add's share of the other bar | Polestar `params.js`: `extraKill`, `deathRisk`; both bars: recorded solo same-level add fights of a mana class (combat log, 30 Nov to 15 Dec 2026): 0 deaths in 6 that ran out of mana only, 0 in 7 under 10% health only, 9 in 9 where both ran out |
| The nuke | Priest: Smite, Mind Blast from 10. Mage: Fireball, then Frostbolt (frost, arcane) or Fireball (fire). Warlock: Shadow Bolt. Balance: Wrath. Elemental: Lightning Bolt | the guides' levelling rotations; ranks and trainer levels from `data/class-reference.json` |
| Spirit Tap (shadow) | For 15 s after a kill spirit counts double and half the regeneration goes on while casting | Forever client: talent 15270, aura 15271 (+100% spirit, aura 134 at 50%), 5 ranks at 20% each; 15 s over a 40 s kill (Polestar's route prior) |
| Expertise at 60 | The simulator weighs expertise rating like hit (10 a percent) for every melee spec; Arms gets about half a strength point a rating (1.04 ± 0.17 against 2.2), because its rotation casts Overpower (11585, "Only useable after the target dodges") on the dodges expertise removes: the same run without the Overpower actions gives expertise 4.09 ± 0.21 against hit 4.15 (2026-12-08). ForeverDB's hand weights (expertise 1.0, hit 1.4 a strength point) don't model that, and that is the whole gap on Shoulders of Glory against Truestrike Shoulders: of our 9.25-point swing, hit is 6.72 and expertise 4.76. Each weight carries `se`, the simulator's per-iteration spread (`stdev`) over the square root of its paired samples: Arms hit's 14.65 spread is 4.07 ± 0.19 | `sim60.py` |
| Hit when the preset caps it | Beast mastery, marksmanship and ranged survival wear enough hit to cap; hit's weight comes from a second run of the preset less its gear's hit rating (37 rating each) | `sim60.py --nohit` |
| Base attack power by level | Class base strength and agility at 25/40/50/60, linear between, through the class's formula and its attack power per point | wowsims/sod `base_stats.go`; hunters 2 ranged attack power per agility (WoWSims Forever `hunter.go`) |
| Levelling build | Protection warrior levels as arms, protection paladin as retribution; survival as the simulator's ranged Survival build (`sv.siml`) | `wowstats/levelspecs.py`; Warcraft Tavern's Forever guides for tanks; the owner for ranged survival |
| Talent hit | A talent's hit by rank: SpellEffect aura 54 (melee and ranged), 55 (spell), or a hit-chance spell modifier (aura 107, misc 16) for the spells its class mask names; ranks through TraitDefinitionEffectPoints and CurvePoint. Shadow Focus (15260): aura 107 on Mind Blast's and Mind Flay's mask, not Smite's, curve 1/2/3/4/5% | Forever client tables at 1.60.1.71427; the levels from the knowledge base's consensus levelling paths (one spec a class: shadow, frost, affliction, enhancement, combat, feral, beast mastery, arms, retribution). Other specs count no talent hit |
| Low-level penalty | A rank below 20 loses 3.75% of its coefficient a level under 20 | cMaNGOS CalculateLevelPenalty |

**Assumptions, once.** Mana is what sets the rest for spirit and mp5 (the cycle drinks back what it spends;
health is eaten at the same time); each pool's sits are counted on their own (a shared sit makes the
smaller of the two worth less); no crowd control, shield or kiting beyond the creature's run in; the trade above is first order (small changes, no other downtime); Spirit Tap's 15 s over a
40 s kill (Polestar's route prior). **The one free number**: the share of a kill's time spent outside the five-second rule (drinking, running,
looting, wanding). No public source; 0.5. Each bracket stores the range of spirit (and of what depends on it)
over 0 to 1 (`outside_5sr_range`).

## The judgments

What no formula gives is read from the guides' stat order. Each judgment is a row in
`data/level-weights-judgments.json`: the sentence, its strength, its sources with their game version, its
levels, and the sources against it.

**The source rule** (owner, 2 December): the majority of independent sources wins a row, across game
versions; a Forever-specific guide (Warcraft Tavern's Forever levelling guides) is one voice among them and
breaks a tie; an even split with no Forever guide takes the middle position (a level, a share). Hardcore-only
advice is left out.

- **Judged stats**: armour for every spec, spirit and mp5 for a spender on a cooldown, spirit for a class
  without mana. Intellect and stamina are computed (above) and leave the rankings. A stat the guide leaves off its list ranks last.
- **Armour and spirit's health regeneration stay rankings.** Each has a one-line formula for what it saves
  (armour's damage reduction against a same-level creature; spirit's health a second), but the saved health
  then needs a conversion into damage (eating time saved, against kill time) that is not one line and has no
  source we would stand behind. So both rank last where the guide leaves them off.
- **STRONG**: three or more independent sources agree, none disagrees. **SPLIT**: they disagree; the
  majority wins (the row names who is against). **THIN**: fewer than three, none against, or no source at
  all (then the row says what the number stands for).
- **A ranking becomes a number one way for every row** (`leveleasy.judge`), per item-budget point (cost per
  point: primary stats and stamina 1, attack power 0.5, ranged attack power 0.4, spell damage 0.86, one
  school 0.7, mp5 2.5, armour 0.1, a rating point 1 so 1% crit 14 and 1% hit 10; [Allakhazam's itemization
  page](https://camelot.allakhazam.com/wiki/Itemization_Formulas_(WoW)), stamina at its pre-Burning Crusade
  cost): tied with valued stats, their value; between two, the geometric mean of the nearest above and
  below, never more than the one above; ranked below the last computed stat, half of the lowest computed
  stat above, the same for every stat there (no halving of a halving); ranked first, the one below (the
  least the order allows). Crit and hit never anchor a judgment (a rating moves with level). Judged
  top-down. The hunter melee row never lifts strength over a stat the stamina row ranks above it. The geometric mean because the two neighbours differ by a
  ratio, not a difference; the cap because the guide's order is the judgment.
- **Wand**: a wand DPS is worth the wanded share x the nuke's cast time / its coefficient in spell damage;
  spell damage never raises wand damage. The shares are THIN rows, not computed: main damage 0.75 (the
  middle of "more than half"), filler 0.25 (the middle of "less than half"), finisher 0.04 (one source: the
  last 1-3% of the health at half a spell's DPS). Across their ranges a shadow priest's wand at 31-40 is 1.75
  to 3.5 spell damage per wand DPS (0.75 gives 2.62), a filler 0 to 1.75, a mage's finisher 0.07 to 0.22.
- **Hunter melee**: before the pet (1-10) melee attack power ranks with attack power; after, strength and
  melee attack power rank last (1 strength = 1 melee attack power for hunters; the scorer's `ap` is melee
  plus ranged).

Each SPLIT row also stores what Warcraft Tavern's Forever guide alone would give (`other_side`; the
weights in `split_other_side` of `data/level-weights.json`). At 31-40, per point, majority against Forever
guide alone: retribution spirit 1.96 against 0.28; shadow's wand 2.62 against 0.87. Intellect and stamina
no longer read the rankings, so their sides give the same numbers.

36 rows: 10 STRONG, 21 SPLIT, 5 THIN. Four rest on one source or none: elemental's ranking (Warcraft
Tavern's Forever guide), the finisher share (one Reddit thread), main and filler shares (none).

| Spec | Judgment | Levels | What the guides say | Strength | Sources |
|---|---|---|---|---|---|
| PRIEST/shadow | stamina | 1-59 | Spell damage first, then intellect, spirit, stamina last of what carries weight. | SPLIT (chosen: the majority of independent sources: Spell power above intellect in all three; spirit below intellect in two; stamina last in two; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/priest-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/priest/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-priest-leveling-guide) |
| MAGE/fire | stamina | 1-59 | Spell damage, intellect, mp5, then spirit at least stamina. | SPLIT (chosen: the majority of independent sources: Wowhead has spirit at least stamina; Icy Veins puts stamina aside outside PvP; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/frost | stamina | 1-59 | Spell damage, intellect, mp5, then spirit at least stamina. | SPLIT (chosen: the majority of independent sources: Wowhead has spirit at least stamina; Icy Veins puts stamina aside outside PvP; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide) |
| MAGE/arcane | stamina | 1-59 | Stamina comes last of the stats that carry weight. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/mage/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d5asnk/) |
| WARLOCK/affliction | stamina | 1-59 | Spell damage first, then stamina (Life Tap turns health into mana), intellect, spirit last. | SPLIT (chosen: the majority of independent sources: Wowhead and Reddit put stamina above intellect (Life Tap), spirit last; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/demonology | stamina | 1-59 | Spell damage first, then stamina (Life Tap turns health into mana), intellect, spirit last. | SPLIT (chosen: the majority of independent sources: Wowhead and Reddit put stamina above intellect (Life Tap), spirit last; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| WARLOCK/destruction | stamina | 1-59 | Spell damage first, then stamina (Life Tap turns health into mana), intellect, spirit last. | SPLIT (chosen: the majority of independent sources: Wowhead and Reddit put stamina above intellect (Life Tap), spirit last; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warlock/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/ij79wu/what_armor_specs_should_a_warlock_aim_to_have/) |
| DRUID/balance | stamina | 1-59 | Stamina ranks with spirit, below intellect. | SPLIT (chosen: a tie between two sources, broken by the Forever guide; against: Icy Veins (Classic Era)) | [Forever](https://www.warcrafttavern.com/forever/guides/druid-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-druid-leveling-guide) |
| DRUID/feral | stamina | 1-59 | Strength, agility and attack power first, then spirit, stamina, intellect. | SPLIT (chosen: the majority of independent sources: two of three put stamina below the main stats; Icy Veins spirit above stamina, intellect last; against: Wowhead (Classic Era): stamina with strength and agility) | [Forever](https://www.warcrafttavern.com/forever/guides/druid-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/druid/feral/leveling-tips), [Classic Era](https://www.icy-veins.com/wow-classic/classic-druid-leveling-guide) |
| WARRIOR/arms | stamina | 1-59 | Strength and attack power first, then stamina, agility, armour, spirit. | SPLIT (chosen: the majority of independent sources: two of three: strength above stamina above agility; Wowhead names spirit last; against: Reddit (Classic Era): agility above stamina above strength) | [Forever](https://www.warcrafttavern.com/forever/guides/warrior-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warrior/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/g91abt/question_about_warrior_lvling_agi_vs_str/) |
| WARRIOR/fury | stamina | 1-59 | Strength and attack power first, then stamina, agility, armour, spirit. | SPLIT (chosen: the majority of independent sources: two of three: strength above stamina above agility; Wowhead names spirit last; against: Reddit (Classic Era): agility above stamina above strength) | [Forever](https://www.warcrafttavern.com/forever/guides/warrior-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/warrior/leveling-tips), [Classic Era](https://www.reddit.com/r/classicwow/comments/g91abt/question_about_warrior_lvling_agi_vs_str/) |
| ROGUE/assassination | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| ROGUE/combat | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| ROGUE/subtlety | stamina | 1-59 | Stamina ranks below strength. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/rogue-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/rogue/leveling-tips), [Season of Discovery](https://www.icy-veins.com/wow-classic/assassination-rogue-dps-season-of-discovery-leveling) |
| HUNTER/beastmastery | stamina | 1-59 | Stamina ranks below spirit and above strength. | SPLIT (chosen: an even split of two sources: the Forever guide breaks the tie; against: https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/marksmanship | stamina | 1-59 | Stamina ranks below spirit and above strength. | SPLIT (chosen: an even split of two sources: the Forever guide breaks the tie; against: https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/survival | stamina | 1-59 | Stamina ranks below spirit and above strength. | SPLIT (chosen: an even split of two sources: the Forever guide breaks the tie; against: https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| PALADIN/retribution | stamina | 1-59 | Strength first, then spirit, agility, stamina, spell power, intellect. | SPLIT (chosen: the majority of independent sources: both Classic guides put spirit right after strength and stamina below agility; against: Warcraft Tavern (Forever)) | [Forever](https://www.warcrafttavern.com/forever/guides/paladin-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-paladin-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/paladin/leveling-tips) |
| SHAMAN/enhancement | stamina | 1-59 | Stamina is not on the enhancement list; it ranks last. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/shaman-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/shaman/enhancement/leveling-tips) |
| SHAMAN/elemental | stamina | 1-59 | Stamina ranks below spirit. | THIN | [Forever](https://www.warcrafttavern.com/forever/guides/shaman-leveling/) |
| PRIEST/shadow | wand | 1-59 | The wand is the main damage until the early 40s, then a filler; no wand before level 5. Shares: 5-42 0.75; 43-59 0.25. | SPLIT (chosen: the majority: four of five have the wand as the main damage; the end levels named are 40, 45 and 'all the way' against the Forever guide's 'filler throughout': an even split around 40-45, so the middle, 42; against: Warcraft Tavern (Forever): filler throughout) | [Forever](https://www.warcrafttavern.com/forever/guides/priest-leveling/), [Classic Era](https://us.forums.blizzard.com/en/wow/t/classic-wand-vs-mind-blast/282607), [Classic Era](https://www.reddit.com/r/classicwow/comments/7iieiw/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-priest-leveling-guide), [Classic Era](https://forum.nostalrius.org/viewtopic.php?t=31668) |
| WARLOCK/affliction | wand | 1-59 | After the DoTs the wand does the rest until level 44; from 45 Drain Life takes over and the wand only finishes. Shares: 5-44 0.75; 45-59 0.04. | SPLIT (chosen: the majority of what the sources record: all four have the wand as the main damage early; on when it stops, Warcraft Tavern's Forever guide says 29 and Icy Veins wands to the end, the other two name no level: an even split, so the middle, 44; against: https://www.warcrafttavern.com/forever/guides/warlock-leveling/ (until 29); https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide (to the end)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| WARLOCK/demonology | wand | 1-59 | After the DoTs the wand does the rest until level 44; from 45 Drain Life takes over and the wand only finishes. Shares: 5-44 0.75; 45-59 0.04. | SPLIT (chosen: the majority of what the sources record: all four have the wand as the main damage early; on when it stops, Warcraft Tavern's Forever guide says 29 and Icy Veins wands to the end, the other two name no level: an even split, so the middle, 44; against: https://www.warcrafttavern.com/forever/guides/warlock-leveling/ (until 29); https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide (to the end)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| WARLOCK/destruction | wand | 1-59 | After the DoTs the wand does the rest until level 44; from 45 Drain Life takes over and the wand only finishes. Shares: 5-44 0.75; 45-59 0.04. | SPLIT (chosen: the majority of what the sources record: all four have the wand as the main damage early; on when it stops, Warcraft Tavern's Forever guide says 29 and Icy Veins wands to the end, the other two name no level: an even split, so the middle, 44; against: https://www.warcrafttavern.com/forever/guides/warlock-leveling/ (until 29); https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide (to the end)) | [Forever](https://www.warcrafttavern.com/forever/guides/warlock-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-warlock-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/d0asfc/warlock_wanding_vs_shadow_bolt_vs_drain_life/), [Forever](https://us.forums.blizzard.com/en/wow/t/warlock-base-damage-far-behind-other-classes-wand-only-nearly-optimal/2378400) |
| MAGE/arcane | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the majority: three of four have the wand only finish a creature; against: Blizzard forums: the wand often out-damages spells at low levels) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| MAGE/fire | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the majority: three of four have the wand only finish a creature; against: Blizzard forums: the wand often out-damages spells at low levels) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| MAGE/frost | wand | 1-59 | The wand only finishes a creature (its last few per cent of health) or covers a low-mana moment. Shares: 5-59 0.04. | SPLIT (chosen: the majority: three of four have the wand only finish a creature; against: Blizzard forums: the wand often out-damages spells at low levels) | [Forever](https://www.warcrafttavern.com/forever/guides/mage-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-mage-leveling-guide), [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/), [Classic Era](https://eu.forums.blizzard.com/en/wow/t/mages-when-leveling/161402) |
| HUNTER/beastmastery | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/beastmastery | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |
| HUNTER/marksmanship | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/marksmanship | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |
| HUNTER/survival | hunter melee | 1-10 | Before the pet (level 10) a hunter kites with Auto Shot and finishes in melee with Raptor Strike: melee attack power ranks with attack power. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.icy-veins.com/wow-classic/classic-hunter-leveling-guide), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips) |
| HUNTER/survival | hunter melee | 11-59 | After the pet, melee is a rare finisher (the dead zone makes 5-8 yards unusable): strength and melee attack power rank last. | STRONG | [Forever](https://www.warcrafttavern.com/forever/guides/hunter-leveling/), [Classic Era](https://www.wowhead.com/classic/guide/classes/hunter/leveling-tips), [Classic Era](https://www.wowhead.com/classic/guide/wow-classic-best-hunter-weapons) |
| all wand users | wand role | 1-59 | Main damage: the wand fires more than half of a fight's time. Share 0.75 (range 0.5-1.0): no source gives a share; 0.75 is the middle of 'more than half' (0.5 to 1). | THIN | none |
| all wand users | wand role | 1-59 | Filler: the wand fires between spells, less than half of a fight's time. Share 0.25 (range 0.0-0.5): no source gives a share; 0.25 is the middle of 'less than half' (0 to 0.5). | THIN | none |
| all wand users | wand role | 1-59 | Finisher: the wand takes the last 1-3% of a creature's health, at about half a spell's DPS. Share 0.04 (range 0.02-0.06): one source: 2% of the health (middle of 1-3) at half the DPS is 4% of the time; 1-3% gives 0.02 to 0.06. | THIN | [Classic Era](https://www.reddit.com/r/classicwow/comments/a5sxca/wandheavy_mage_leveling/) |

## Shadow priest

Per point, spell damage = 1; spirit's range is 0 to 1 of the time outside the five-second rule. Intellect
and stamina are computed from the kill (the rules above). Wand per wand DPS.

| Bracket | Int | Spi | Sta | mp5 | 1% crit | 1% hit | Wand DPS |
|---|---|---|---|---|---|---|---|
| 1-10 | 0.43 | 0.79 (0.34-1.24) | 1.11 | 1.45 | 0.8 | 0.7 | 1.57 |
| 11-20 | 0.17 | 0.53 (0.23-0.84) | 0.24 | 0.98 | 1.2 | 1.0 | 2.62 |
| 21-30 | 0.15 | 0.55 (0.23-0.86) | 0.22 | 1.00 | 2.0 | 1.7 | 2.62 |
| 31-40 | 0.19 | 0.66 (0.28-1.04) | 0.29 | 1.21 | 3.2 | 2.7 | 2.62 |
| 41-50 | 0.48 | 0.72 (0.31-1.13) | 0.73 | 1.32 | 5.0 | 1.5 | 1.22 |
| 51-59 | 0.67 | 0.79 (0.34-1.24) | 0.89 | 1.44 | 7.0 | 0 | 0.87 |

At 55 a kill spends about 2,090 mana of a 3,220 pool and a 55 creature takes about 1,530 of a 2,200 health
bar, so an add empties both: intellect and stamina are mostly that add, each weighed by the other bar's
share. Staff of Lore (+40 spell damage, +5 intellect, +18 spirit) against Staff of the Shade (+15 stamina,
+37 shadow damage) at level 45: **55.4 against 48.0**.

## Every computed spec at 31-40

| Spec | Reference = 1 | Top five at 31-40 per point (crit and hit per 1%, weapon and wand per DPS) | Stamina |
|---|---|---|---|
| PRIEST/shadow | Spell dmg | 1% crit 3.23, 1% hit 2.74, Wand DPS 2.62, mp5 1.21, Spell dmg 1.00 | 0.29 |
| MAGE/arcane | Spell dmg | 1% hit 2.18, 1% crit 1.46, Spell dmg 1.00, Arcane dmg 0.90, mp5 0.49 | 0.25 |
| MAGE/fire | Spell dmg | 1% hit 2.33, 1% crit 1.63, Spell dmg 1.00, Fire dmg 0.88, mp5 0.47 | 0.25 |
| MAGE/frost | Spell dmg | 1% crit 1.30, Spell dmg 1.00, Frost dmg 1.00, mp5 0.49, Sta 0.25 | 0.25 |
| WARLOCK/affliction | Spell dmg | Wand DPS 2.63, 1% crit 1.10, Spell dmg 1.00, Shadow dmg 0.91, mp5 0.29 | 0.06 |
| WARLOCK/demonology | Spell dmg | Wand DPS 2.63, 1% hit 1.34, Spell dmg 1.00, 1% crit 0.87, Fire dmg 0.75 | 0.06 |
| WARLOCK/destruction | Spell dmg | Wand DPS 2.63, 1% hit 1.13, 1% crit 1.02, Spell dmg 1.00, Fire dmg 0.65 | 0.06 |
| SHAMAN/elemental | Spell dmg | 1% hit 2.72, 1% crit 1.91, Spell dmg 1.00, Nature dmg 0.88, mp5 0.60 | 0.16 |
| SHAMAN/enhancement | AP | Weapon DPS 14.17, 1% crit 10.42, 1% hit 8.22, Str 2.20, mp5 1.84 | 0.61 |
| PALADIN/retribution | AP | 1% hit 22.13, Weapon DPS 14.14, 1% crit 11.27, mp5 2.84, Str 2.40 | 0.60 |
| PALADIN/protection | AP | 1% hit 22.13, Weapon DPS 14.14, 1% crit 11.27, mp5 2.84, Str 2.40 | 0.60 |
| DRUID/balance | Spell dmg | 1% hit 1.11, Spell dmg 1.00, 1% crit 0.97, Arcane dmg 0.62, Nature dmg 0.38 | 0.08 |
| DRUID/feral | AP | Weapon DPS 8.64, 1% crit 6.17, 1% hit 4.17, Str 2.40, mp5 2.22 | 0.68 |
| WARRIOR/arms | AP | Weapon DPS 16.61, 1% hit 12.25, 1% crit 10.07, Str 2.20, AP 1.00 | 0.57 |
| WARRIOR/fury | AP | 1% crit 11.11, 1% hit 10.09, Weapon DPS 8.88, Str 2.20, Agi 1.11 | 0.49 |
| WARRIOR/protection | AP | Weapon DPS 16.61, 1% hit 12.25, 1% crit 10.07, Str 2.20, AP 1.00 | 0.57 |
| ROGUE/assassination | AP | Weapon DPS 7.33, 1% crit 6.92, 1% hit 5.13, Agi 1.55, Str 1.10 | 0.59 |
| ROGUE/combat | AP | Weapon DPS 10.09, 1% crit 5.37, 1% hit 4.76, Agi 1.47, Str 1.10 | 0.59 |
| ROGUE/subtlety | AP | Weapon DPS 8.24, 1% crit 5.34, 1% hit 4.09, Agi 1.46, Str 1.10 | 0.59 |
| HUNTER/beastmastery | RAP | 1% crit 10.80, 1% hit 10.49, Weapon DPS 8.47, mp5 3.12, Agi 2.63 | 0.38 |
| HUNTER/marksmanship | RAP | Weapon DPS 9.80, 1% crit 9.64, 1% hit 8.79, mp5 3.12, Agi 2.59 | 0.38 |
| HUNTER/survival | RAP | 1% crit 10.32, Weapon DPS 9.46, 1% hit 8.04, mp5 3.12, Agi 3.02 | 0.38 |

## What the checks say

`tools/level_weights/checks.py` checks each table at levels 5, 15, 25, 35, 45 and 55 against the statements
it is built from: the majority's stat order (each tier at least the next, per item-budget point, among the
stats that carry weight; crit and hit left out, as the guides compare them per point), weapon DPS, the wand
and the main stat; and one sanity statement, no ranked stat worth less than a tenth of the main stat per
point. Failures:

- **Arcane mage**: spirit below mp5. Spirit gives 1/8 mana a second only outside the five-second rule, mp5
  1/5 all the time: per budget point spirit beats mp5 only if more than 64% of the time is outside the rule
  (0.5 assumed).
- **Retribution and protection paladins**: the simulator's spell damage (Holy Strike, the seal) is worth
  more per budget point than the spirit, agility and stamina the guides put above it.
- **Rogues**: per budget point attack power (cost 0.5) beats agility; per point the order fails only on the
  simulator's strength (1.1) above attack power (1.0).
- **Fury warrior at 15**: stamina, held under strength, falls just below agility.
- **Warlocks and balance from 25** (the tenth): the computed spirit, the drinking time it saves, is under a
  tenth of spell damage per point.
- **Intellect and stamina** are computed, not read from the guides: where the kill says otherwise
  (stamina above spirit for shadow, a hunter's stamina well under its spirit once the pet tanks, low intellect for every physical mana
  user), the guides' order fails.
- Everything else passes: shadow, fire, frost, elemental, enhancement, feral, arms, protection warrior, the
  hunters.
- **Gaps** (a weight under the check's threshold where ForeverDB and the addon have one): caster crit and
  hit below 30, beast mastery and early hunter stamina, hunter and elemental intellect at 15-25; hit where
  the levelling build's talents already cap it against a same-level creature (enhancement from 36:
  ForeverDB's table has one value for every level).

## The ruleset

The game's rules the tables pass through live in one place, the `ruleset` block of
`data/level-weights-judgments.json`, each with its source, the patch date and Classic's value. Forever's
patch of 1 December 2026 ([notes](https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-december-1-2026)):

- **Health per stamina 15** (was 10, above 20 stamina): the health pool and what a point adds to it. Item
  effects turn health into stamina at the same value.
- **Drinks give 25% more mana**, and food heals 25% more (the same notes: bandages, food and healing
  potions). Casters' spirit and mp5 are worth a fifth less.
- **Enemies hit harder; they do not have more health.** The notes raise the damage of every open-world
  enemy by 20% and of enemies in dungeons of level 50 and up by 10%, and leave lower dungeons alone. They
  say nothing about creature health, so the creature health multiplier stays 1.0 and a kill takes as long
  as before. The kill's health loss reads the open-world value: stamina rises with it.

**A rule is counted once.** Blizzard ships a hotfix in the client tables too, so a build published after
a patch already holds it: the tables at 1.60.1.71427 have the vendor waters at 1.25 times their 71139 values
and the expected creature's melee DPS at 1.2 times. A rule that multiplies a client value names its table
and field (`in_client`) and that field's values at a build before the rule (`baseline`). The export dates
each build (`CLIENT_BUILDS`, the day wago.tools published it) and applies the rule only to a build dated
before the rule's `since`; on a later build the factor is 1 (`shared.rules_in_build`). It also measures the
tables against the baseline and stops unless they moved by the rule's factor (in the build) or by nothing
(not yet): a hotfix the ruleset doesn't date can't be counted twice, or not at all, without a sentence.
Health per stamina reads no table, so it always applies. Food has no rule: 71139 predates the patch and its
food was counted at the old rate; from 71427 the tables carry it. Two drinks the patch left alone in the tables
(Blessed Sunfruit Juice, Bottled Alterac Spring Water, 147 mana a second) stay at 147: at 55 they now tie
with Hyjal Nectar's 175, and the lower of a tie is the usual drink, so D at 55-60 went from 175 (140 x 1.25)
to 147.

`export.py --check` fails with a sentence when the stored tables were built with another ruleset, or when
the KB's `rules.json` carries one of these facts (`kb` names the rule) with another value: a knowledge base
refresh that brings a new patch forces the tables to be built again.

Limits: the 40 s kill is Polestar's route prior and was not re-derived for any creature change; the rest of
the 1 December notes (class fixes, items) was not surveyed beyond what these tables read. The simulator's
level-60 weights use 10 health per stamina (`sim/core/character.go:297`); DPS does not read health, so a
re-pin would change only Life Tap's health cost, which the tables do not use.

Other limits:

- **The seam at 60.** Below 60 the score uses this table, at 60 the selected endgame profile: two items can swap order at the ding.
- **Hunter ranged weapon DPS** comes from the simulator's 60 weight per ranged DPS point over its RAP weight
  (`rdps`), carried down like the rest; melee weapons count for hunters only through the melee row.
- **The simulator is pinned before the 1 December 2026 patch** (WoWSims Forever d7a4d67): its level-60 weights
  do not see the patch; the ruleset carries what the tables read.

## The addon string

The gear page's "copy for Forever Leveling BiS" string (`wowstats.gearexport`) now carries, for a spec our
table covers, in every mode, its six brackets and the selected level-60 profile, in the addon's own bracket
syntax (`10:...`/`20:...`/.../`59:...`/`60:...`): the addon switches bracket as the character levels. The
Pawn scale has one set of weights: the character's level's.

## History

The first two variants, a full model with a per-class rotation (`levelmodel.py`) and a simple one on the
shadow priest only (`levelsimple.py`), were deleted with their tests: the simulator's 60 weights carried
down plus sourced rules reach the same staff order with no rotation code to keep per class.
