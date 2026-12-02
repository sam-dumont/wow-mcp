# Levelling stat weights by level (our model)

Issue #491. The gear score's Leveling weights were ForeverDB's: one table per spec, the same at every level,
made from the raid table by a fixed rule (stamina at least 0.8 x the main stat, spirit x 0.6). For a shadow
priest in the 40s that prices 15 stamina above 18 spirit and 5 intellect plus 3 more spell damage, so Staff
of the Shade (+15 stamina, +37 shadow damage) beat Staff of Lore (+40 spell damage, +5 intellect, +18 spirit).

This page is the method behind `data/level-weights.json`. Shadow priest only so far, levels 1-59; level 60
keeps the existing table.

## What a weight means

A weight is the kills per hour one point of a stat adds, over what one point of spell damage adds (spell
damage = 1.0). One point is +1 of a stat, +1% crit or hit, +1 armour, +1 wand DPS.

Kills per hour = 3600 / seconds per kill. Seconds per kill = the fight + the rest after it + the rest
sessions' overhead + the gap to the next pull (running, looting). The gap is the same with or without a stat
point, so it doesn't change a weight directly; it matters because spirit regenerates during it.

Each weight splits into a **kill-speed part** (the seconds the fight loses) and a **downtime part** (the
seconds the rest and the sessions lose), stored per level and per bracket (`split`). Spirit and mp5 are all
downtime; crit is mostly kill speed.

A bracket's weight is the share of a kill's time one step saves, averaged over the bracket's levels, over
the same for spell damage (1-10, 11-20, 21-30, 31-40, 41-50, 51-59). A ratio of means: at a level where the
wand does most of the damage, spell damage saves little and a per-level ratio would explode. The gear scorer
reads its own keys: `critRating` = (+1% crit) / 14, `hitRating` = (+1% hit) / 10 (its `PCT_RATING`),
`dmgheal` = `sp`, `wand` per wand DPS. Stats the model doesn't price (haste, spell penetration) keep the
spec's ForeverDB Leveling weight.

## One kill, step by step (`wowstats/levelmodel.py`)

1. **The fight.** One creature of the character's level. Shadow Word: Pain at the pull, Mind Blast whenever
   its cooldown is ready, a filler in between: Mind Flay (once the talent is taken), Smite, or the wand. The
   model keeps the filler that gives the shortest kill **including the rest it costs**, so the wand wins when
   its damage beats a spell's once that spell's mana is paid back in drinking. A spell's expected damage is
   `hit x (base + coefficient x spell damage) x talent multipliers x (1 + crit x crit bonus)`; periodic
   damage doesn't crit. The wand: its DPS x Wand Specialization x spell hit, no crit, no spell damage.
2. **Mana.** The mana of the spells cast by then. During the fight mp5 regenerates, and spirit too wherever
   five seconds have passed since the last spell: wand shots cost no mana, so a fight that wands between
   Mind Blasts regenerates (warcraft.wiki.gg "Wand", "Mana regeneration").
3. **Damage taken.** The creature's melee damage per second x (1 - armour cut) x the fight's length
   (x 0.85 in Shadowform).
4. **The rest.** After the kill the character sits, drinking and eating at once, as long as needed so that
   the sitting plus the regeneration over the sitting and the gap refill both mana and health. Spirit's mana
   regeneration starts five seconds after the last spell; Spirit Tap raises spirit for 15 s after a kill
   **on the player's own killing blows only** (the reference: solo, every kill); Dark Inspiration for 10 s;
   health regenerates 1.5x sitting. The rest is whichever of drinking and eating takes longer.
5. **Sessions.** Each rest is a session with a fixed overhead (sit, start eating and drinking, stand,
   rebuff, re-pull). A session refills the pool, so sessions per kill = what sitting restores per kill / the
   pool, mana or health, whichever needs more sessions. This is where intellect (15 mana a point past 20) and
   stamina (10 health a point past 20) save time: a bigger pool, fewer sessions, the same rest per point of
   mana.

**Talents.** The shadow tree and Wand Specialization (Discipline's first row, the one levelling guides name),
a point a level from 10 (`wowstats.talentgen`). The reference build is picked by the model: each new point
goes to the talent that saves the most seconds per kill at that level; a talent that only opens another
(Vampiric Embrace before Shadowform) counts for half of what it opens; a point no priced talent can take goes
to the first open shadow talent. The result takes Spirit Tap, then Wand Specialization, wands until about 44,
Shadowform at 40-41 and Mind Flay with it. The player's own talents replace it when known.

## Every input and where it comes from

| Input | Source | Kind |
|---|---|---|
| Spells by rank: base points, points per level, bonus coefficient, ticks, cast time, cooldown, mana cost, level | Forever client tables (SpellEffect, SpellLevels, SpellMisc, SpellDuration, SpellCastTimes, SpellCooldowns, SpellPower) at 1.60.1.71139; trainer levels from `data/class-reference.json` | game table |
| Talents per rank: Spirit Tap 20% a rank, +100% spirit 15 s; Wand Specialization 13% / 25%; Shadow Focus 1% hit; Darkness 2%; Dark Inspiration 3% spirit 10 s; Shadowform +10% shadow damage, -50% mana, +100% crit bonus, -15% physical taken; Improved Mind Blast, Shadow Word: Pain, Mind Flay | Forever client: TraitDefinitionEffectPoints rank curves, the aura spells' SpellEffect | game table |
| Global cooldown 1.5 s; water and food have none | client SpellCooldowns.StartRecoveryTime | game table |
| Spell crit per intellect by level, base spell crit | the client's `chancetospellcrit`, `chancetospellcritbase` as wowsims/sod ships them (MIT) | game table (Classic client) |
| Spell miss 4% against a same-level target, 1% floor | Classic rule (warcraft.wiki.gg "Hit"; cMaNGOS MagicSpellHitResult) | formula |
| Spell crit does 150% | Classic rule (cMaNGOS SpellCriticalDamageBonus) | formula |
| Low-level penalty: 3.75% of the coefficient a level below 20 | Classic rule (cMaNGOS CalculateLevelPenalty; wowpedia "Spell power coefficient") | formula |
| Mana from spirit (spirit / 4 + 12.5 per 2 s, priest), the five-second rule from the end of the cast | cMaNGOS OCTRegenMPPerSpirit, Player::Regenerate; wowsims/sod priest.go; warcraft.wiki.gg "Mana regeneration" | formula |
| Health from spirit (spirit x 0.15 + 1.4 a second, priest), x1.5 sitting | cMaNGOS OCTRegenHPPerSpirit, RegenerateHealth | formula (the research found the coefficients disputed for warriors; measure) |
| Mana and health per intellect and stamina: 1 each for the first 20, then 15 and 10 | cMaNGOS GetManaBonusFromIntellect, GetHealthBonusFromStamina | formula |
| Base mana and health by level | cMaNGOS classic-db player_classlevelstats (Forever's basemp table matches Classic's) | reference (Classic data) |
| Armour cut: armour / (armour + 400 + 85 x attacker level) | warcraft.wiki.gg "Armor" | formula |
| Wand damage: no spell damage, no mana, doesn't trigger the five-second rule | warcraft.wiki.gg "Wand" | rule |
| Water and food: the vendor tier the level can use | Forever client ItemSparse, ItemEffect, SpellEffect (auras 85 and 84) | game table |
| Reference creature: median health and melee DPS of the open-world normal creatures placed at the level | cMaNGOS classic-db (GPL-3.0) | reference (Classic data) |
| Priest base intellect, spirit, stamina | classic-db player_levelstats, mean over the priest races | reference (Classic data) |
| Reference wand: median DPS and speed of the white, green and blue wands usable from L-5 to L | Forever's item table (`data/game-items.json`; usable level as `gear.available_level`) | reference (game data) |
| Gap between pulls: a kill's whole time (40 s) less the reference fight | Polestar's route planner prior KILL_SECONDS (`data/route-reference.json` rules.kill_s), uncalibrated | reference (prior) |
| Session overhead | **none**: no public source, and the client gives drinking and eating no cooldown. The file stores how each weight moves per second of overhead (`per_session_second`) | reference: 0 |
| Killing-blow share (Spirit Tap) | 1.0: solo, every kill is the player's own | reference |
| Gear | none: a character with no gear | reference |

The rules and their sources are stored in the data file (`rules`, `rule_sources`), with every input, so
`tools/level_weights/export.py --check` runs the model again over them and fails when a weight doesn't follow.

## Reference estimate and the player's own data

Without fights, every table is a **reference estimate** (`"estimate": "reference"`; the answer's
`score_source` says it). The player's stored data replaces the reference inputs:

| Reference input | Measured from (prepared build) | Exists today |
|---|---|---|
| creature health | `kill_speed.hp_sum / hp_n` | yes |
| creature melee damage per second | `fight_measures.melee_hits_per_s x damage_per_hit` | yes |
| gap between pulls | `fight_measures.cycle_s - fight_s`, less the rests | yes (cycle), rests separately |
| session overhead, sessions per kill | the timeline's `rest` segments (eat or drink aura, its seconds) against the fights around them | the segments yes, the overhead no |
| mana spent per fight | `fights.power_start - power_end` | yes |
| killing-blow share | the fights' own damage share (`own_share`, `damage_others`) | yes, as a share of damage |
| deaths per kill, the health left before each | `deaths` (`taken_10s`), `fights.hp_low` | yes |
| talents, gear, wand | the character's talents and worn items | yes |

A table computed from them is the player's, not a reference: phase 2, computed once per rebuild.

## Deaths

No public model gives the chance of dying as a function of health or armour, and the model doesn't invent
one. Stamina and armour get only what the session term and eating time give them. The death risk is not
priced without the player's own death data. With it, it would enter as `deaths per kill x a death's cost in
seconds` (both measured), and stamina's share of it from the player's own deaths: how many of them a given
amount of extra health would have survived (the damage taken in the 10 s before each death against the health
the character had), measured, not a curve.

## Consensus check (shadow priest, levelling)

Sources read: [Warcraft Tavern's priest levelling guide](https://www.warcrafttavern.com/wow-classic/guides/priest-leveling-guide/)
ranks Spirit > Spell Power > Intellect > Stamina ("Spirit is extremely strong for priests due to the Spirit
Tap talent"; "Wands are a major part of your DPS, especially in the first 40 levels"; Spirit Tap "only works
after you land the killing blow"). [Pawn's Classic scale](https://github.com/VgerMods/Pawn) (ClassicHawsJon.lua,
shadow priest): spell damage 1, spirit 0.21, intellect 0.19, mp5 1, stamina 0.1, level 60 rating conversions,
no Spirit Tap. Icy Veins' levelling page (Spell Power > Mp5 > Intellect > Spirit, per the research report)
refused our fetch: not checked.

Per item budget. An item's points cost differently per stat (Hyzenthlei's 2006 item-budget analysis, matched
later by Blizzard's own numbers, as [Allakhazam's itemization page](https://camelot.allakhazam.com/wiki/Itemization_Formulas_(WoW))
gives it): primary stats 1, stamina 1 before The Burning Crusade (0.67 after), spell damage and healing 0.86,
one school's spell damage 0.7, mp5 2.5. Value per budget point = weight / cost, 41-50 bracket:
shadow damage 1.43, spell damage 1.16, spirit 0.96, mp5 0.68, intellect 0.03, stamina 0. 21-30: spirit 2.70,
shadow damage 1.43, spell damage 1.16, mp5 0.42, intellect 0.03, stamina 0.

- **Agrees** with Warcraft Tavern on Spirit first while wanding (21-40) and Spirit just behind spell damage
  per budget point after Shadowform; on the wand being worth a lot before 40 (4-9 spell damage per wand DPS)
  and next to nothing after Mind Flay and Shadowform take over (41+); on Spirit Tap needing the killing blow.
- **The sources disagree with each other** on spirit against mp5: Pawn's 1 mp5 = 4.8 spirit is a raid number
  (inside the five-second rule); levelling spends most of the downtime outside it, where the model gives
  1 mp5 = 1.4 to 2.4 spirit, and 0.4 in 21-30, where Spirit Tap and the wand's free regeneration make
  spirit worth more than mp5.
- **Departs: intellect.** Every source puts it third; the model gives 0.03. Its two channels: crit (about 41
  intellect per 1% crit at level 40, from the client's table; 1% crit is worth about 1.6 spell damage in
  41-50, so 0.038 a point) and the pool (fewer sessions). The pool's term is zero at the reference's zero
  overhead, and stays near zero in 41-50 even with one, because health, not mana, decides the sessions there
  (each second of overhead adds 0.09 to stamina, 0.00 to intellect). Reaching Pawn's 0.19 would need the
  mana pool to decide the sessions and an overhead of tens of seconds a session: measure it (rest segments)
  before believing either.
- **Departs: stamina** is 0 against "last" (Warcraft Tavern) and 0.1 (Pawn): no death term, no overhead in
  the reference. Each second of measured overhead adds about 0.09.

## What the model leaves out

- Deaths (above), pulls of several creatures, creatures above or below the character's level, partial
  resists.
- Devouring Plague and Shadow Word: Death (Forever trains both), Shadow Weaving, Spirit Tap's regeneration
  while casting carried into the next pull, wand crit.
- Level 60: the existing table until WoWSims Forever's.

## Where each mechanism's basis comes from

| Mechanism | Game formula / table | Addon's method (our words) | Community | Agree? |
|---|---|---|---|---|
| Optimise kills per hour | - | yes ("kills per hour per point") | the research report's cycle (its section c) | yes |
| One reference stat at 1.0 | - | yes | Pawn | yes |
| Crit from intellect by level | client table | the same table family | - | yes |
| Hit worthless past the floor | Classic miss rules, Shadow Focus from the client | prices hit up to caps | levelling guides ignore hit | yes |
| Spirit through downtime, Spirit Tap | regen formulas, talent from the client | prices spirit below 60 | Warcraft Tavern: spirit first | yes |
| Wand | wand rules (wiki), Wand Specialization from the client | its shadow table weighs wand DPS | Warcraft Tavern: major before 40 | yes |
| Pools through rest sessions | pool formulas (cMaNGOS) | not shipped | the research report's derivation | overhead unmeasured |
| Stamina through deaths | none | not shipped | opinion only | not priced |
| Level 60 is a raid sim | - | wowsims at 60 | Pawn is a level-60 scale | 60 keeps the existing table |

## Two variants compared (shadow priest)

The full model (above) against a simple one, `wowstats/levelsimple.py`: spell damage 1; crit, hit, school
damage and the wand from one-line conversions per level over a damage mix per bracket the file states (not
derived); the rest arithmetic only for spirit, intellect, stamina, mp5 and armour, after one declared rotation
per class, with the talents a levelling build has at each level listed, not searched. It reads the same
stored game tables and none of the full model's results.

| Bracket | spi full / simple | mp5 | crit (1%) | hit (1%) | wand (1 DPS) | int | sta |
|---|---|---|---|---|---|---|---|
| 1-10 | 0.11 / 0 | 0.19 / 0 | 0.47 / 0.35 | 1.12 / 1.47 | 0 / 5.7 | 0.07 / 0.05 | 0 / 0 |
| 11-20 | 0.40 / 0 | 0.56 / 0 | 0.43 / 0.34 | 1.57 / 3.25 | 5.0 / 11.3 | 0.03 / 0.03 | 0 / 0 |
| 21-30 | 2.70 / 0.72 | 1.06 / 0 | 0.66 / 0.68 | 1.77 / 2.83 | 8.9 / 9.2 | 0.03 / 0.03 | 0 / 0 |
| 31-40 | 1.24 / 0.84 | 1.68 / 0 | 1.08 / 1.16 | 1.46 / 3.83 | 4.4 / 9.0 | 0.03 / 0.03 | 0 / 0 |
| 41-50 | 0.96 / 0.35 | 1.71 / 0 | 1.59 / 2.30 | 0.22 / 0.80 | 0.7 / 1.5 | 0.03 / 0.05 | 0 / 0 |
| 51-59 | 0.84 / 0.44 | 2.03 / 0 | 2.10 / 2.93 | 0 / 0 | 0 / 0 | 0.04 / 0.05 | 0 / 0 |

Pairs of items a priest can use in the same slot within 5 item levels, scored with the repo's scorer
(effects left out); the share where two tables pick a different item:

| Level | Pairs | full vs simple | full vs ForeverDB | simple vs ForeverDB |
|---|---|---|---|---|
| 15 | 13,749 | 64.5% | 15.5% | 71.1% |
| 25 | 29,060 | 4.4% | 25.2% | 21.7% |
| 35 | 47,950 | 3.0% | 25.0% | 24.1% |
| 45 | 68,685 | 3.8% | 25.0% | 23.0% |
| 55 | 102,962 | 20.0% | 40.6% | 24.6% |

Staff of Lore against Staff of the Shade: the simple variant agrees with the full one (45: 46.5 to 37.0;
full 57.5 to 37.0).

Where they split, the cause is one thing: **which pool binds the rest**. A rest is max(drinking, eating), so
the stat that refills the binding pool takes the whole downtime value and the other none. The simple variant's
declared rotation (one Shadow Word: Pain, two Mind Blasts, then the filler) spends less mana than the full
model's best rotation, so health binds: mp5 drops to 0 and armour gets a little. At 55 the ten widest splits
are all mp5 against armour pieces; the full model's own cycle sides with the full table on nine (the tenth a
tie), which says the two disagree on the mana spent per kill, not which is right: the player's fights decide
that (`fights.power_start - power_end`, the `rest` segments). At 15 the simple variant's stated mix puts a
fifth of the damage on a wand the full model's rotation doesn't fire yet.

Size: full 376 lines (model) + about 330 of the generator's spec part; per spec it needs its spell families,
the meaning of each priced talent (about 10 numbers from the client a talent, coded in a hook), its
rotation as a timeline hook. Simple 233 lines; per class a damage mix (6 brackets x 4 numbers), a rotation
(6 rows) and a talent order (9 entries), all stated by hand.

Consensus (Warcraft Tavern's Spirit > Spell Power > Intellect > Stamina while wanding): per budget point,
21-30, full gives spirit 2.70 against spell damage 1.16 (spirit first, as the guide); simple 0.72 against 1.16
(spell damage first). Both put intellect near 0 and stamina at 0, against every guide.

## Variant 3, "easy": the simulator's level-60 weights carried down

`wowstats/leveleasy.py` (74 lines) needs no per-spec code and no player data. The damage stats are WoWSims
Forever's own stat weights (its `core.StatWeights`, EP over spell damage) for the spec's preset at 60:
`tools/level_weights/harness/priest/zz_levelweights_test.go`, 12,500 iterations, seed 101, stored in
`data/level-weights-sim60.json`. Per 1%: crit 13.8, hit 11.7 spell damage; spirit 0.007, mp5 0.01 (a raid
fight never leaves the five-second rule); wand 0: the preset never wands, so the simulator has nothing to
weigh, and the variant gives the wand nothing.

Carried to level L, one line each: crit and hit per 1% as at 60 (a same-level creature's 4% miss is above
the 1% floor at every level without talents); intellect's crit by crit per intellect at L; mana by "mana is
damage": one mana a second = Mind Blast's (Smite's before 10) damage per mana at L over its coefficient per
cast second. Spirit: 1/8 mana a second a point x the share of time outside the five-second rule, the one
assumption (no source; 0.5 in the table, spirit 0 to 0.58 over 0 to 1; at 1 a spirit is 0.625 mp5, the
guides' own conversion). Intellect's mana: 15 a point, its pool spent once a 40 s kill (Polestar's prior).
Stamina 0.1 and armour 0 from ForeverDB's raid table, as they are: no formula and no published number exists.

Three-way: Staff of Lore against the Shade at 45: full 57.5-37.0, simple 46.5-37.0, easy 54.1-38.5, today's
lvl 43.7-49.0. Easy disagrees with ForeverDB's raid table on 3-8% of item pairs (it is that table with the
mana stats redone), with full on 26-55%. No easy weight moves more than 2x between brackets; full's spirit,
wand and hit do (the max() of drinking and eating hands the downtime to whichever pool binds; the filler
changes from wand to Mind Flay at 41).

## Easy, every spec: what the checks find

`tools/level_weights/sim60.py` asks WoWSims Forever for its own stat weights for the 22 presets the item-effects
run sims (one spec per process, 12,500 iterations, seed 101; 13 to 70 s each), stored in
`data/level-weights-sim60.json`. `tools/level_weights/checks.py` checks the easy table of each against three
references and prints flags only: a stat easy gives under a tenth of the main stat while both today's Leveling
table and the Forever Leveling BiS addon's defaults (read at run time from an installed copy) give it real
weight; the guides' agreed points as assertions; and the share of same-slot item pairs each ranks differently.

The gaps come in kinds, each something a raid preset at 60 never does:

| Kind | Specs | One-line sourced rule? |
|---|---|---|
| Never wands | shadow priest, 3 mages, 3 warlocks | half: a wand DPS = cast time / coefficient of the main nuke (client tables); how much of a fight is wanded is a judgment |
| Never runs out of mana (spirit, mp5, intellect's pool, Life Tap's stamina) | shadow priest, balance, 3 mages, 3 warlocks | yes: "mana is damage" from the regeneration formulas and the main nuke's damage per mana; one stated share outside the five-second rule |
| Never dies (stamina) | arms, fury, retribution, 3 hunters, assassination, combat, enhancement | no: needs the player's deaths or a judgment |
| Hit already capped in the preset | beast mastery, marksmanship, protection warrior | yes: the same-level miss chance (Classic rules), with one extra run of the preset without its hit |
| Not the levelling build | protection paladin (spell-power tank: intellect), survival (melee preset), the two tank presets | yes: the build `levelspecs` declares (Retribution, Arms...) instead of the preset |
| Hunter melee attack power | beast mastery, marksmanship | no: how much a levelling hunter fights in melee is a judgment |

## Every class

`wowstats/levelspecs.py` declares all 27 specs: family, resource, pet, the build a healer or tank levels in
(its class's damage build: solo kills are what the model prices, and the class guides level them so), and
`status`: "modelled" or "not modelled yet: ForeverDB table". The data file carries every spec with its status;
only a modelled one reaches the scorer. The cycle, the finite differences, the bracket averaging, the split
and `weights_for` don't know the class. A spec supplies its generator inputs (`SUPPLIES` in
tools/level_weights/export.py) and its model hooks (`HOOKS` in wowstats/levelmodel.py: resource, stats,
timeline, damage, fillers, and the talents that change hit, crit bonus, spirit and damage taken).

## Generalising

Per class: its rotation (spells, talents that change it), its resource (mana as here; rage and energy have no
drinking), its crit table (`chancetomeleecrit` for physical specs), and for physical specs the creature's
armour, weapon damage and speed, white swings with miss, dodge and glancing. Then level 60 from WoWSims
Forever, as the item effects do.
