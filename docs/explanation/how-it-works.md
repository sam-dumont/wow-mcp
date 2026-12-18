# How it works

**For:** anyone deciding whether wow-forever-coach is for them.

wow-forever-coach never talks to the game. WoW Forever and a few addons already write down what you
do; wow-forever-coach reads those files after the game saves them and turns them into pages and AI
answers.

![How it works: the game and your addons save SavedVariables files, the shipper reads them every 5 minutes and sends new events to the server, which builds your pages and answers your AI](../images/how-it-works.svg)

## The pieces

| Piece | What it does |
|---|---|
| **Addons** | [Polestar](https://github.com/fitzforge/polestar) and its Recorder log route steps, levels, sessions, zones and deaths. Optional ones add bags, prices, older quests, talents. [Addons it reads](../reference/addons.md). |
| **SavedVariables** | The addons' files in `WTF`. WoW writes them only on `/reload`, logout or a character switch: a crash loses everything since the last save. |
| **The shipper** | A small program on your computer. Every 5 minutes it reads what changed (and the combat log, if on) and sends events to your server. It keeps a copy in `WoWArchive` in your home folder. |
| **The server** | One `docker compose up`. Keeps the events and works out pace, upgrades, dungeons and plans each time new ones land. A friend can run it for you. |

What leaves your computer, other players included: [What's shared](privacy.md#what-leaves-your-computer).

## What you get

- **Your page**, behind your login: pace against Polestar's route, the next upgrade per slot and
  where it drops, the dungeon worth running, one journal entry per session.
  [Your page at a glance](../players/your-page.md).
- **Pages for others**, if you want: a sealed copy for friends (the key sits in the link and
  never reaches the server) and a public one. Neither shows other players, what killed you or
  where you are now. [What's shared](privacy.md).
- **Your AI**: the server speaks MCP. Its tools compute each answer in code, the same numbers as
  your page, and your assistant phrases them in your own account. wow-forever-coach never sees the chat.
  [Connect your AI](../ai/connect.md).
- **The play analysis**, optional: your assistant asks its own questions and the server keeps a
  finding only if its query re-runs to the same numbers. A host can also let the server run it
  after {{analysis_hours}} hours of play, on their AI bill. [Ask about your character](../ai/asking.md#how-numbers-get-checked).
- **Battle.net data**, optional: with the host's API client, every 2 hours, your look, talents,
  worn gear and the WoW Token price, kept 23 days (Blizzard allows 30). [Battle.net data](../install.md#battlenet-data).

## Next

- A friend sent you a link: [Join a friend's server](../players/getting-started.md).
- See it first: [Quick start](../quickstart.md), a made-up priest in 10 minutes.
- Run it: [Host it](../install.md). The parts in detail: [Architecture](../development.md#architecture).
