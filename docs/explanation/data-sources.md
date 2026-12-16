# Where the data comes from

**For:** anyone who wonders why an addon is on the list.

Each fact has a chain: the best addon first, then the next addon that has it, then Battle.net,
then "unknown". Answers name the source they used. An addon's value always beats the API's.
Polestar and its Recorder alone answer everything they record.

Battle.net comes last because its Classic profile API has no professions, quests, bags, gold,
played time or zone, and Blizzard's terms cap its data at 30 days (wow-stats keeps it 23). Your
gear at level 24 or last month's Wool Cloth price only survive in your own addon files.

## Who feeds what

| What | From | Battle.net API |
|---|---|---|
| Level splits, time and XP per level, dungeon runs, profession ranks | Polestar | no |
| Sessions, zones, deaths, loot, flights, trainer visits, reputation changes | Polestar Recorder | no |
| Talent spells learned, to the second | Polestar Recorder | no |
| Talent builds, points per tree | ForeverDB's capture at logout | yes, last 3 weeks |
| Worn gear | Altoholic, ForeverDB's armory snapshot; newest wins, both shown when they differ | yes |
| Bags, bank, keyring, XP and rested XP of every character | Altoholic | no |
| Gold | Polestar, Altoholic | no |
| `/played` since level 1, recipes, spellbook, stats, lockouts | Altoholic | no |
| Profession caps, riding | Altoholic and the Recorder's skill records: the higher wins | no |
| Quests done | Recorder hand-ins, Altoholic, quest-only rewards you wore or held, prerequisites of done quests | read live, never kept |
| PvP rank | Altoholic ("Renown - PvP Rank"), ForeverDB's armory | not read |
| Auction prices | Auctionator scans of your own house; ForeverDB's and Forever Profiteer's scans, each house apart, so the neutral Blackwater house is a market of its own (Auctionator files a Blackwater scan under your faction). Per item, house and day the latest scan wins, and each price names its source | no |
| Your drop rates, quest spots, quest-kill pace, trainer prices, money ledger, auction mail ledger | ForeverDB and ForeverDB Helper | no |
| Kill speed, damage per second, mob levels | The game's combat log, summed on your computer; without it, the Recorder's combat time | no |
| Stats of items newer than the reference | The game's hotfix cache | no |
| 3D look, sex, guild, Legacy points | Battle.net only | yes |
| Your character's picture | Our own renderer, from your game files | not used |
| Item stats, gear weights, class spell prices | Forever's client tables and public references, shipped in the image | no |
| Where an item comes from | ForeverDB.net data (weekly at most), Polestar's item table | no |
| WoW Token price | Battle.net | yes |

Without a Battle.net client: no sex, guild or Legacy points ("unknown"), 3D models wear the
race's default look, talents come from the addons. Everything else works.
[Battle.net data](../install.md#battlenet-data).

## Talent history

Every source shows side by side. The Recorder catches each talent spell you learn, but not
points per tree or passives. ForeverDB captures the whole build at logout. Battle.net adds its
last 3 weeks of reads. A read that shows a build an addon had already moved past is marked
`behind`; a source that stopped saving is marked possibly out of date, never current.

## Credits and licences

Every outside source, its licence and what we take from it: [THIRD_PARTY.md](../../THIRD_PARTY.md).
Every addon and what it adds: [Addons it reads](../reference/addons.md).
