# Questions and answers

**For:** anyone with a quick question.

## About wow-stats

### Is it allowed? Does it touch the game?

It reads files the game already wrote (addon SavedVariables, the combat log). No memory
reading, no injected code, no automation. WoW Forever only.

### Which addons do I need?

Polestar and Polestar Recorder. Each optional one fills one more part of the page.

<!-- generated:addon-list -->
<!-- From docs/videos/steps.json: edit it there, then run tools/manual/generate.py. -->

- **[Polestar](https://www.curseforge.com/wow/addons/polestar)** (required): level times, guide steps, dungeon runs, the gear advice. Install it, then tick it in AddOns at character select.
- **[Polestar Recorder](https://github.com/fitzforge/polestar/releases/latest)** (required): your play sessions, zone by zone. The install command adds it: type `/psrec on` once in game.
- **[Auctionator](https://www.curseforge.com/wow/addons/auctionator)** (optional): prices from your own auction house scans. Install it, then scan the auction house once.
- **[Forever Profiteer](https://www.curseforge.com/wow/addons/forever-profiteer)** (optional): prices from the auction house scans you make with it. Install it, then scan the auction house once.
- **[Altoholic](https://www.curseforge.com/wow/addons/altoholic)** (optional): your worn gear and your bags, your full /played from level 1, the quests you finished before Polestar, the recipes and spells you know, and the reputations, stats, lockouts, money and XP of every character. Install it, then log in once with each character.
- **[ForeverDB](https://foreverdb.net)** (optional): your own kill and drop counts, where quest objectives are, your pace between quest kills, what your class trainer asks per spell, your talents and worn gear, your PvP rank, where your gold came from and went (ForeverDB Helper), and what sold at the auction house. Install it, log in once with each character, and untick Pass anonymous game facts to other ForeverDB players in its settings (Recording and combat log): records passed on that way can leave before they are saved. For what sold at the auction house, tick Keep a profit and loss ledger from my mail (in its Settings, search mail). It is off by default and records only from then on, each time you open the mailbox: sale mails still unopened count, mail already collected does not.

One price scanner is enough: Auctionator or Forever Profiteer.

<!-- /generated:addon-list -->

More: [Addons it reads](reference/addons.md).

### Do I need the combat log?

No, but it adds damage per second and a sharper kill speed. Type `/combatlog` in game, and
`/console advancedCombatLogging 1` once for the damage numbers. To keep it on by itself, pick
ONE of these:

- ForeverDB: Settings, "Live on your realm", tick "Live mode: keep the combat log on in the open
  world". It sets Advanced Combat Logging itself.
- [AutoCombatLogger](https://www.curseforge.com/wow/addons/autocombatlogger): in `/acl` set
  "Log World Zones" and "Log Instances" to Yes (both default to No). You still need the console
  line above.

Without it, kill speed comes from the Recorder's time in combat.
[Fights and kill speed](players/fights.md).

### What does it cost?

Nothing: GPL-3.0, your own hardware ([Sizing](install.md#sizing)) and your own AI plan. A host
who turns on [server-side analysis](install.md#server-side-analysis) pays its provider.

### Who sees my data?

You see everything. Friends see your zogzog link, anyone sees your public page if you switch it
on. Neither shows other players, what killed you or where you are now.
[What's shared](explanation/privacy.md).

## My page

### My page is empty after I played

The game writes addon files only on `/reload`, logout or a character switch, and the shipper
runs every 5 minutes. `/reload`, wait 5 minutes, refresh. Still empty: `/psrec on` once, then
`/reload`. [Something's wrong](players/troubleshooting.md).

### My last session is missing

A crash or Alt+F4 loses everything since the last save. `/reload` after a dungeon or a scan.

### One of my characters is missing

Addons are on per character. At character select, AddOns, tick Polestar and Polestar Recorder
for that one, log in, `/reload`, wait 5 minutes.

### Do I have to update anything?

Your addons (Update all in CurseForge). The shipper updates itself every 2 hours. Polestar
Recorder updates when you run the command from your start page again.

### What does "2.0×" mean on the Overview?

Your last 5 levels took twice Polestar's route time. 1.0× is route pace.

### What are "points" in the upgrades?

What an item's stats are worth to your spec. The badge is its share of the best item for that
slot at your level. Polestar's weight settings aren't read. [Gear and upgrades](players/gear.md).

### Why does a move say "if not done yet"?

No addon saw you train it. With Altoholic the move clears at the next login; without it,
ignore it if you already trained.

## Your AI

### Which assistants work?

Any that takes a custom MCP server: Claude, ChatGPT, Codex, Cursor, VS Code, Gemini CLI, Zed and
more. [Connect your AI](ai/connect.md).

### Does the server run an AI on my data?

Only if the host turned it on, after {{analysis_hours}} hours of play since the last analysis.
Run it from your own assistant first and the timer resets. wow-stats never sees your chats.

### "Client Not Registered" in Claude

Remove the wow-stats connector, add it again with the same address, connect.
[When it doesn't work](ai/connect.md#when-it-doesnt-work).

## Running a server

Docker and a computer that stays on; a domain and HTTPS for friends, claude.ai or ChatGPT:
[Host it](install.md). Try it first without the game: [Quick start](quickstart.md). Security
problem: [the security policy](../SECURITY.md), not a public issue.
