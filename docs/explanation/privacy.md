# What's shared

**For:** players and hosts.

## What leaves your computer

Addon files, combat-log fights (never a log line), 3D game files. Players you met go with
name, when, where, level, class, race and role. Never passwords, your account name or anything
outside the WoW and Polestar Client folders. Copy kept in `WoWArchive`. Fields:
[The event contract](../contract.md).

With ForeverDB, untick "Pass anonymous game facts to other ForeverDB players".

## Who sees what

You: everything. The owner: everything you send. Friends: your zogzog link. Anyone: your
public page, if on.

<!-- privacy-table -->
| What | Answer | You | Friends | Anyone |
|---|---|---|---|---|
| Page sections | `config` | yes | yes | yes |
| Character list | `chars` | yes | yes | yes: names and levels |
| Card and climb | `char` | yes | yes, plus gold, guild, zones, guide steps, flights and deaths as counts per zone and level, and a short state of the meta for your class and spec (plus one line when an event for your class and level is under two weeks away) | yes: the card, the climb, and which dungeon, when, at what level. No zones, gold or guild |
| BiS badge per slot | `char.gear.standing` | yes | yes, with the gear advice | yes |
| Level slider | `timeline` | yes | yes, deaths without their killer | the level stops only |
| A past level | `snapshot` | yes | yes, plus time, zones and where each item came from | its gear and picture |
| Item tooltips | `items` | yes | yes | yes |
| 3D character | `model3d` | yes | yes | yes |
| Journal | `journal` | yes | yes, no other players | no |
| Gear advice | `gear` | yes | yes | no |
| Next moves | `overview` | yes | items, dungeons, professions and zones; no creatures | no |
| Dungeons panel | `dungeons` | yes | yes, without the party | no |
| Loot history | `loot` | yes | yes | no |
| Talent changes | `talents` | yes | yes: each change with when and who read it, from your addons (the Recorder, WoWSims Exporter, Altoholic, ForeverDB) and from Battle.net's readings of the last 3 weeks, taken from the server's own store when the page is built; a page not rebuilt for 23 days drops the Battle.net part (its 30-day rule) | yes: the same changes with their day and who read them, and each source's name and state; never a time of day, not when a source last read or what it can show, not the builds per fight |
| Analysis nudges | `analysis` | yes | screened nudges and time per level | no |
| WoW Token, realm status | `market` | yes | yes | no |
| Your prices | `prices` | yes | yes | no |
| Other players | `people` | yes | no | no |
| Class meta in full | `meta` | yes | no | no |
| Weekly news | `news` | yes | no | no |
<!-- /privacy-table -->

## Your AI

Gets your game data; Battle.net data only with "Battle.net data to my AI" on. Server-side
analysis, if on, sends play data to the host's AI provider.

## Delete your data

Ask the owner to remove you: your data goes 7 days later (`FRIENDS_PURGE_DAYS`). Then
[uninstall](../players/getting-started.md).
