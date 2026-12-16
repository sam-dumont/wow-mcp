# Gear source review

**For:** contributors maintaining gear sources.

31 items had no route in the normal gear sources. 27 now have one (two of them summons), three have no
verified route, and one is a quest item you hand back. The exporter
(`tools/forever_reference/reviewed-loot.json`) uses these rows only when the normal sources have nothing.
A loot window proves a drop, not a rate: every recovered drop counts as hard and the planner never makes it a
next move.

| Item | Route | Evidence |
|---|---|---|
| 5387 Enchanted Moonstalker Cloak | Quest supply: keep it for Volcor | [Quest cache][quest-cache]: start item and objective of quest 993, no reward |
| 6593 Battleforge Cloak | Highland Tortoise, Wetlands | EG Link group loot, [build 70862][eg-70862] |
| 9428 Unearthed Bands | Shadowforge Surveyor, Badlands | forever-db spawns; [observations](https://foreverchanges.pro/item/9428/unearthed-bands), [item record](https://db.icy-veins.com/wow-forever/items/9428) |
| 9455 Emissary Cuffs | Dark Iron Ambassador, Gnomeregan | 2 Polestar voters; [drop table](https://db.icy-veins.com/wow-forever/npcs/6228) |
| 10131 Revenant Boots | Bloodhound, Blackrock Depths | Polestar; [item record](https://db.icy-veins.com/wow-forever/items/10131); [seen in the dungeon](https://foreverchanges.pro/item/10131/revenant-boots) |
| 10238 Heavy Lamellar Boots | Random drop, Sunken Temple | 1 Polestar voter; [loot log](https://foreverchanges.pro/item/10238/heavy-lamellar-boots) confirms the instance |
| 10243 Heavy Lamellar Girdle | World drop | Polestar, several creatures; [live world drops](https://foreverchanges.pro/item/10243/heavy-lamellar-girdle) |
| 10387 Hyperion Girdle | Overlord Wyrmthalak, Lower Blackrock Spire | old ForeverDB.net and Polestar; [NPC record](https://db.icy-veins.com/wow-forever/npcs/9568) |
| 12582 Keris of Zul'Serak | War Master Voone, Lower Blackrock Spire | old ForeverDB.net, 2 Polestar voters; [item record](https://db.icy-veins.com/wow-forever/items/12582) |
| 13051 Witchfury | Barbed Lasher, Maraudon | 1 Polestar voter; [item record](https://db.icy-veins.com/wow-forever/items/13051) |
| 13164 Heart of the Scale | None verified | old row named the wrong wing; [ForeverChanges](https://foreverchanges.pro/item/13164/heart-of-the-scale) labels it Classic; no live window |
| 13206 Wolfshear Leggings | Gizrul the Slavener, Lower Blackrock Spire | old ForeverDB.net, Polestar; [item record](https://db.icy-veins.com/wow-forever/items/13206) |
| 13258 Slaghide Gauntlets | Urok Doomhowl, with the Roughshod Pike and Omokk's Head | old ForeverDB.net, Polestar; [item record](https://db.icy-veins.com/wow-forever/items/13258); [summon](https://questing.wiki/wow-forever/quests/4867/) |
| 13953 Silent Fang | Darkmaster Gandling, Scholomance | old ForeverDB.net; [item record](https://db.icy-veins.com/wow-forever/items/13953); [loot windows](https://foreverchanges.pro/item/13953/silent-fang) |
| 14179 Watcher's Cape | Blackfathom Sea Witch, Blackfathom Deeps | EG Link group loot, [build 70862][eg-70862]; 2 Polestar voters |
| 14425 Silksand Wraps | Scarab, Zul'Farrak | EG Link group loot, [build 70938][eg-70938] |
| 14434 Windchaser Robes | Alcaz Jailer, Alcaz Prison | forever-db; [NPC table](https://db.icy-veins.com/wow-forever/npcs/255377); [observations](https://foreverchanges.pro/item/14434/windchaser-robes) |
| 14444 Venomshroud Leggings | None verified | Classic lead only; [item page](https://foreverchanges.pro/item/14444/venomshroud-leggings) has no route |
| 14487 Bonechill Hammer | Ras Frostwhisper, Scholomance | [item record](https://db.icy-veins.com/wow-forever/items/14487); [observed instance](https://foreverchanges.pro/item/14487/bonechill-hammer) |
| 14756 Slayer's Slippers | Highperch Wyvern, Thousand Needles | Polestar; [item record](https://db.icy-veins.com/wow-forever/items/14756); [loot windows](https://foreverchanges.pro/item/14756/slayers-slippers) |
| 14833 Tyrant's Gauntlets | Sandfury Blood Drinker, Zul'Farrak | old ForeverDB.net, Polestar; [item record](https://db.icy-veins.com/wow-forever/items/14833) |
| 14919 Jade Circlet | Tar Creeper, Un'Goro Crater | EG Link, [build 71037][eg-71037]; not quest-only |
| 14922 Lofty Sabatons | Frenzied Pterrordax, Un'Goro Crater | old ForeverDB.net; [item record](https://db.icy-veins.com/wow-forever/items/14922) |
| 14952 Bloodforged Helmet | Alcaz Jailer, Alcaz Prison | 1 Polestar voter; [NPC record](https://db.icy-veins.com/wow-forever/npcs/255377) |
| 14957 High Chief's Sabatons | World drop | Polestar; [live observations](https://foreverchanges.pro/item/14957/high-chiefs-sabatons) on another creature |
| 14960 High Chief's Belt | Pterrordax, Un'Goro Crater | Polestar; [item record](https://db.icy-veins.com/wow-forever/items/14960) |
| 15255 Gallant Flamberge | Firebrand Invoker, Blackrock Spire | old ForeverDB.net; [item record](https://db.icy-veins.com/wow-forever/items/15255) |
| 18374 Flamescarred Shoulders | Magister Kalendris, Dire Maul West | old ForeverDB.net; [item record](https://db.icy-veins.com/wow-forever/items/18374) |
| 18462 Jagged Bone Fist | Guard Mol'dar, Dire Maul North | old ForeverDB.net sighting; [NPC record](https://db.icy-veins.com/wow-forever/npcs/14326) |
| 18760 Necromantic Band | Death Knight Darkreaver, with the Divination Scryer | [item record](https://db.icy-veins.com/wow-forever/items/18760); [seen in Scholomance](https://foreverchanges.pro/item/18760/necromantic-band); [summon](https://questing.wiki/wow-forever/quests/7647/) |
| 22206 Bouquet of Red Roses | Seasonal lead only | [holiday rows][tdb-holiday] from VMaNGOS 1.12; no live window |

## What counts as evidence

| Source | Used for |
|---|---|
| [EG Link][eg] loot files, builds 70790-71091 | a live creature loot window (4 items) |
| [Polestar Codex][polestar] | NPC sightings; one voter alone is not a farming target |
| [ForeverChanges](https://foreverchanges.pro/about) | live loot and location; its Classic entries ignored |
| [Icy Veins](https://db.icy-veins.com/wow-forever/) | item and NPC together; rates ignored |
| [Archived ForeverDB.net rows][old-fdb] | only when another source agrees |
| [QuestieDB][questie], [WoWForever.ninja][ninja], [ForeverTDB][tdb], [its fork][fork] | checked, Classic data only: no new pair |

Data from Efficient Games (https://efficient.games), licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Reduced to NPC and item IDs.
Data from ForeverDB.net (https://foreverdb.net).

[quest-cache]: https://github.com/JIVESCORP/eg-link-output-wowf/blob/f25e0efde0c8490e4e6f356a68f7a81a703fa21c/data/wowf/1.60.1.70862/quests.enUS.json
[eg]: https://github.com/JIVESCORP/eg-link-output-wowf/tree/f25e0efde0c8490e4e6f356a68f7a81a703fa21c/data/wowf
[eg-70862]: https://github.com/JIVESCORP/eg-link-output-wowf/blob/f25e0efde0c8490e4e6f356a68f7a81a703fa21c/data/wowf/1.60.1.70862/loot.json
[eg-70938]: https://github.com/JIVESCORP/eg-link-output-wowf/blob/f25e0efde0c8490e4e6f356a68f7a81a703fa21c/data/wowf/1.60.1.70938/loot.json
[eg-71037]: https://github.com/JIVESCORP/eg-link-output-wowf/blob/f25e0efde0c8490e4e6f356a68f7a81a703fa21c/data/wowf/1.60.1.71037/loot.json
[polestar]: https://github.com/fitzforge/polestar/blob/3cf9e32bb38b8d73164acea249039d010e03d2c5/data/codex/recorded.json
[old-fdb]: https://github.com/sam-dumont/wow-mcp/blob/6a1f768b5aaa6fc709a287a528211442e42210c3/data/foreverdb/item-sources.json
[questie]: https://github.com/Questie/QuestieDB/blob/6c9c71280e1295e96985825bcc49c79d470f01ea/data/Forever/foreverItemDB.lua
[ninja]: https://wowforever.ninja/sitemap-world-0.xml
[tdb]: https://github.com/advocaite/TrinityCore/tree/25be61f58f48b6e7bc8eda1146af8e1c73c82470/sql/custom/world
[fork]: https://github.com/Sakhwoow/WoWForever/tree/b54d56666fdcc9a804ab286d2c1b5de14cddf520/sql/custom/world
[tdb-holiday]: https://github.com/advocaite/TrinityCore/blob/25be61f58f48b6e7bc8eda1146af8e1c73c82470/sql/custom/world/2026_10_11_17_world_classic_loot_conditions.sql
