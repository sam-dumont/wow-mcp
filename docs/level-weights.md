# Levelling stat weights by level (our model)

Issue #491. The gear score's Leveling weights were ForeverDB's: one table per spec, the same at every level,
made from the raid table by a fixed rule (stamina at least 0.8 x the main stat, spirit x 0.6). For a shadow
priest in the 40s that prices 15 stamina above 18 spirit and 5 intellect plus 3 more spell damage, so Staff
of the Shade (+15 stamina, +37 shadow damage) beat Staff of Lore (+40 spell damage, +5 intellect, +18 spirit).

This page is the method behind `data/level-weights.json`. Shadow priest only so far, levels 1-59; level 60
keeps the existing table.

## What a weight means

A weight is the kills per hour one point of a stat adds, divided by what one point of spell damage adds
(spell damage = 1.0; attack power for physical specs later). One point is +1 of a stat, +1% crit or hit, +1 armour.

Kills per hour = 3600 / (seconds per kill). Seconds per kill = the fight, plus the rest after it, plus the
time between pulls that the stats don't change (running, looting). A weight is a ratio of two derivatives of
the same total, so the part no stat changes cancels out: the weights don't need it. It still matters for
spirit, because spirit regenerates during it (below).

The table holds the mean of each level's weights over the bracket: 1-10, 11-20, 21-30, 31-40, 41-50, 51-59.
The gear scorer converts to its own keys: `critRating` = (+1% crit) / 14 and `hitRating` = (+1% hit) / 10
(its `PCT_RATING`), `dmgheal` = `sp`. Stats the model doesn't price (wand DPS, haste, spell penetration) keep
the spec's ForeverDB Leveling weight.

## One kill, step by step (`wowstats/levelmodel.py`)

1. **The fight.** One creature of the character's level. The rotation: Shadow Word: Pain at the pull, Mind
   Blast whenever its cooldown is ready, a filler in between: Mind Flay once the talent is taken, else
   Smite; the model keeps the filler that gives the shorter kill. Each spell's expected damage is
   `hit x (base + coefficient x spell damage) x talent multipliers x (1 + crit x crit bonus)`; periodic damage
   doesn't crit. Damage accumulates along the spell timeline until the creature's health.
2. **Mana.** The mana of the spells cast by then. During the fight only mp5 regenerates: casting keeps the
   five-second rule on all fight.
3. **Damage taken.** The creature's melee damage per second x (1 - armour cut) x the fight's length
   (x 0.85 in Shadowform).
4. **The rest.** After the kill the character sits, drinking and eating at once, as long as needed so that
   the sitting plus the regeneration over the sitting and the gap to the next pull refill both mana and
   health. Spirit's mana regeneration starts five seconds after the last cast; Spirit Tap (talent) and Dark
   Inspiration (talent) raise spirit in their windows after the kill; health regenerates 1.5x sitting.
   The rest is whichever of drinking and eating takes longer.

So spell damage, crit and hit shorten the fight and cut the mana and damage taken per kill. Intellect acts
through crit. Spirit and mp5 shorten drinking. Armour shortens eating, and counts only when eating takes
longer than drinking. Stamina changes none of these (see "What the model leaves out").

**Talents.** The shadow tree, a point a level from 10 (Forever's 51 points, `wowstats.talentgen`). The
reference build is picked by the model itself: each new point goes to the talent that saves the most seconds
per kill at that level; a talent that only opens another (Vampiric Embrace before Shadowform) counts for half
of what it opens; a point no priced talent can take goes to the first open one. The player's own talents
replace it when known.

## Every input and where it comes from

| Input | Source | Kind |
|---|---|---|
| Spells by rank: base points, points per level, bonus coefficient, ticks, cast time, cooldown, mana cost, level learned | Forever client tables (SpellEffect, SpellLevels, SpellMisc, SpellDuration, SpellCastTimes, SpellCooldowns, SpellPower) at 1.60.1.71139; trainer levels from `data/class-reference.json` | game table |
| Talents: per-rank numbers (Spirit Tap 20% a rank, +100% spirit for 15 s; Shadow Focus 1% hit; Darkness 2%; Dark Inspiration 3% spirit for 10 s; Shadowform +10% shadow damage, -50% mana cost, +100% crit bonus, -15% physical taken; Improved Mind Blast, Shadow Word: Pain, Mind Flay) | Forever client: TraitDefinitionEffectPoints rank curves, the aura spells' SpellEffect | game table |
| Global cooldown 1.5 s | client SpellCooldowns.StartRecoveryTime | game table |
| Spell crit per intellect by level, base spell crit | the client's `chancetospellcrit`, `chancetospellcritbase` as wowsims/sod ships them (MIT, commit in the data file) | game table (Classic client) |
| Spell miss 4% against a same-level target, 1% floor | Classic rule (warcraft.wiki.gg "Hit"; cMaNGOS MagicSpellHitResult) | formula, public source |
| Spell crit does 150% | Classic rule (cMaNGOS SpellCriticalDamageBonus) | formula |
| Low-level penalty: a rank below level 20 loses 3.75% of its coefficient a level | Classic rule (cMaNGOS CalculateLevelPenalty; wowpedia "Spell power coefficient") | formula |
| Mana from spirit: (spirit / 4 + 12.5) per 2 s for a priest; the five-second rule | cMaNGOS OCTRegenMPPerSpirit and Player::Regenerate; wowsims/sod priest.go has the same | formula |
| Health from spirit: spirit x 0.15 + 1.4 a second for a priest, x1.5 sitting | cMaNGOS OCTRegenHPPerSpirit, RegenerateHealth | formula |
| Armour cut: armour / (armour + 400 + 85 x attacker level) | warcraft.wiki.gg "Armor" | formula |
| Water and food: the vendor tier the level can use (mana or health per 5 s) | Forever client ItemSparse, ItemEffect, SpellEffect (auras 85 and 84) | game table |
| Reference creature at level L: median health and melee damage per second of the open-world normal creatures placed at L | cMaNGOS classic-db (GPL-3.0), already used by `tools/dungeon_xp` | reference (Classic data) |
| Priest base intellect and spirit at L | cMaNGOS classic-db player_levelstats, mean over the priest races | reference (Classic data) |
| Gap between pulls: a kill's whole time (40 s) less the reference fight | Polestar's route planner prior KILL_SECONDS (`data/route-reference.json` rules.kill_s), uncalibrated | reference (prior) |
| Gear | none: a character with no gear | reference |

The rules and their sources are stored in the data file (`rules`, `rule_sources`), with every input, so
`tools/level_weights/export.py --check` runs the model again over them and fails when a weight doesn't follow.

## Reference estimate and the player's own data

Without fights, every table is a **reference estimate** (the data file says `"estimate": "reference"`, the
answer's `score_source` says it). The player's stored fights replace the reference inputs, measured:

| Reference input | Measured from (prepared build) | Exists today |
|---|---|---|
| creature health | `kill_speed.hp_sum / hp_n` (the creatures' max health per fight) | yes |
| creature melee damage per second | `fight_measures.melee_hits_per_s x damage_per_hit` | yes |
| gap between pulls | `fight_measures.cycle_s - fight_s`, less the rest below | yes (cycle), rest separately |
| time spent eating and drinking | the timeline's `rest` segments (eat or drink aura, its seconds) | yes |
| mana spent per fight | `fights.power_start - power_end` | yes |
| hit, crit and miss rates against the creatures fought | the combat log's spell results per fight | partly (fights hold hits, not misses per spell) |
| talents | the character's talents (Battle.net, the gear addons) | yes |
| gear | the worn items | yes |

A table computed from them is the player's, not a reference: that is phase 2 (computed once per rebuild in
the prepared build, not per request).

## Where each mechanism's basis comes from

Three possible bases: a game formula with a public source; a method the Forever Leveling BiS addon's author
also uses (read from its shipped files as text: method only, none of its numbers); a community rule of thumb
with its source. The community sources (theorycrafting guides) are being collected separately; this column
is filled in when that report lands.

| Mechanism | Game formula / table | Addon's method (our words) | Community | Agree? |
|---|---|---|---|---|
| Optimise kills per hour, not boss DPS | - | yes: its weights carry "kills per hour per point" | pending | yes with the addon |
| One reference stat at 1.0 | - | yes (spell power for casters) | common practice (Pawn scales) | yes |
| Brackets by level | - | 5-level brackets, 60 separate | pending | we use 10-level brackets for now |
| Crit from intellect by level | client table | the same table family (inferred for agility) | - | yes |
| Hit: worthless past the floor | Classic miss rules, Shadow Focus from the client | prices hit up to caps, talent hit from the client's rank curves | pending | yes |
| Stamina, spirit, armour through downtime | regen formulas (cMaNGOS) | priced below 60, method not shipped | pending | ours prices stamina at 0 (below) |
| Level 60 is a raid sim | - | wowsims at 60, spliced on | - | yes: 60 keeps the existing table |
| Wand in the rotation | - | its shadow table weighs wand DPS | pending (wanding is common advice) | **not modelled here** |
| Holy spells early (Smite) | client spells | its shadow table has a holy power key | - | yes |

## What the model leaves out (phase 1)

- **Stamina.** It changes neither the damage taken nor the regeneration, so its only effect on kills per
  hour is deaths (and bigger pulls). Deaths need the player's death rate and how much health would have
  prevented them; no public reference gives that. Stamina is priced 0 in the reference, said in the answer.
- **The mana pool.** The model refills after every kill, so a bigger pool (intellect) saves nothing beyond
  its crit. In play a bigger pool lets the gap's regeneration cover several kills and spares rests; that
  needs the player's rests per kill (the timeline has them).
- **The wand.** Wanding instead of a filler spell trades kill speed for mana; the wand's DPS isn't a stat
  the model prices, so `wand` keeps ForeverDB's weight.
- Devouring Plague and Shadow Word: Death (Forever trains both), Shadow Weaving, Spirit Tap's casting regen
  carried into the next pull, creatures above or below the character's level, several creatures at once,
  partial resists.

## Generalising

Per class: its rotation (spells, talents that change it), its resource (mana as here; rage and energy have no
downtime of their own), its crit table (agility for physical specs: the client's `chancetomeleecrit`), and
for physical specs the creature's armour against the character's damage, weapon damage and speed, white
swings with miss, dodge and glancing. Then level 60 from WoWSims Forever, as the item effects do.
