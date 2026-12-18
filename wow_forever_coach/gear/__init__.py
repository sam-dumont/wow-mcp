"""Gear advice using the game's item data and the generated per-spec profiles.

What each slot holds now, the best item the character can get at its level
(and the next one coming within a few levels), the gain in percent, and where
to get it: the quest and zone, the dungeon and boss, the craft and profession.

Three data files. data/game-items.json, written by tools/game_items/ from the
Forever client's tables (docs/gear-reference.md): every weapon's and armour
piece's stats, level, slot and class rules, worked out the way the game does
(owner, 2026-11-24: "can we get them from the game data instead? We do that
already for 3D"). data/gear-reference.json, exported from a Polestar release
by tools/gear_reference/: where gear comes from (its quests, drops and
crafts; Polestar's release Codex) and the class rules (who wears what); its own item table
isn't read. The quest rewards it leaves out come from forever-db
(data/forever-reference.json `gear_quests`). Set bonuses are the client's
(data/item-sets.json, tools/game_items/sets.py); data/foreverdb-weights.json
supplies them only for an item the client has no row of its own for.
data/level-weights.json supplies all scoring profiles.
GEAR_REFERENCE_FILE points at another gear file; `off` turns gear advice off.

The score (score_with) sums each stat times its weight, "% hit"
and "% crit" lines as ratings (PCT_RATING), school damage on top of spell
power, weapon DPS for the hands (ranged for hunters), a wand's DPS where the
mode weighs it and armour. Equipped comparisons add the set thresholds
crossed by the swap. A proc or on-use effect counts as the stat
wow_forever_coach.itemeffects prices it (WoWSims Forever's level-60 value, or the
client tables' facts), never a guess: one it can't value counts zero and
says so.
The archived ForeverDB comparison has its own test. Every trainable weapon counts.
Worn random suffixes use the exact roll from the item link when available. The bags and the bank
come from the shipper's wow-bags (Syndicator): an item held there is a
candidate, its only source the bag or the bank (`held`), since getting it
again is no errand.

Nothing of Polestar's scoring is read (owner, 2026-11-24: "Ignore polestar
entirely for bis"): no weights or gear settings of its own, in the data file
or from the player's SavedVariables. Polestar's data gives the sources and
the class rules only.

The package, one module per part (they import one way, top to bottom):
tables (Gear.lua's tables and the fixed rules), refdata (the data files,
Reference), weights (class, spec, mode and the score), worn (what is worn
and compare), sources (where an item comes from, for one character),
rows (an item as the answer shows it, and how it is had), sheets (the
character sheet and the bags from the stored events), weapons (weapon
setups), bis (BiS, standings and the rows' words), advice (advise and its
steps) and dungeons (what each dungeon holds). Callers import the module that
defines a name; this file imports nothing, so reading one part doesn't load
the rest. The two data files crafting and trainers read too (game-items.json
and ForeverDB's item sources) are wow_forever_coach.itemdata's.
"""
