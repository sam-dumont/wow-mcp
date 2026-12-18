# wow-forever-coach

A levelling log for World of Warcraft: Forever. It reads what the game and your addons already
save and tells you what to do with your next hour: the upgrade worth chasing and who drops it,
the dungeon worth the trip, where your hours went. Your own AI assistant can read all of it
over MCP.

**[Live demo](https://sam-dumont.github.io/wow-forever-coach-mcp/demo/friends/)** · **[Docs](https://sam-dumont.github.io/wow-forever-coach-mcp/)** ·
**[Quick start](https://sam-dumont.github.io/wow-forever-coach-mcp/quick-start/)** · **[How this was built](docs/how-this-was-built.md)**

![The Overview of the demo character Nibbet: the pace against Polestar's route, the hours to the next level, the guide steps done in order, the next moves, and time per level against the route](docs/images/overview.webp)

## What you get

- **Your pace against the route**: time per level against [Polestar](https://github.com/fitzforge/polestar)'s
  route ("2.0×" is twice its time) and the hours to your next level.
- **Your next upgrade and where it drops**: every slot against its best in slot, with the boss,
  quest or auction listing that gets you there.
- **The dungeon worth running**: the whole trip, at your own pace, against your recent XP rate.
- **A plan for tonight**: a few hours of guide steps with checkpoints.
- **Your history**: every level, one journal entry per session, your gear at each level.
- **Your AI, if you want it**: Claude, ChatGPT or any MCP client reads the same numbers.

The demo character, Nibbet, is made up: [the full page](https://sam-dumont.github.io/wow-forever-coach-mcp/demo/friends/)
and [the public one](https://sam-dumont.github.io/wow-forever-coach-mcp/demo/).

## Start here

| You are | Read | Time |
|---|---|---|
| A player a friend invited | [Install](docs/players/getting-started.md) | 5 minutes |
| Using an AI assistant | [Connect your AI](docs/ai/connect.md), then [ask](docs/ai/asking.md) | 5 minutes |
| Hosting it | [Quick start](docs/quickstart.md), then [Host it](docs/install.md) | 10 minutes, then an hour |

Hobby project, GPL-3.0, no warranty. On a friend's server you trust that friend: they hold your
data and the install command comes from their server. (Yes, a hardened image, signed releases and
OIDC is overkill for levelling stats.)

## The tools compute, the AI is optional

The MCP tools work out every answer in code from your data: no model in the loop, same data,
same answer. The ones you'll call most: `character_summary`, `levels`, `sessions`, `dungeons`,
`gear`, `next_step`, `plan_session`, `query_metric`. All of them:
[MCP tools and prompts](docs/reference/mcp-tools.md). A real session on the demo:
[A session, recorded](site/pages/mcp-session.md).

Two optional layers on top: your own assistant writing the reply
([Ask about your character](docs/ai/asking.md)), and the server running the play analysis itself
with an AI provider the host sets up ([Server-side analysis](docs/install.md#server-side-analysis)).

## How it fits together

```
 the PC you play on                      your server (docker compose)
 the shipper  ---POST over HTTPS--->  ui :8080  ---> VictoriaLogs, or SQLite files
   every 5 min, reads WTF/ and Logs/     |            (your events, kept)
                                         |  your page (the full view, behind your login)
                                         |  /mcp for your AI assistant
                                         +-- publish + site :8081: static copies for friends
                                         +-- optional: exporter ---> VictoriaMetrics
                                             (Battle.net data, 23 days)
```

Your page shows everything, behind your login. Friends get a sealed copy with a key in the link,
anyone else a public copy cut to an allow list: [What's shared](docs/explanation/privacy.md).
It only reads well-known addons and never ships one of its own: [Addons](docs/reference/addons.md).
The default kit runs four containers: [Sizing](docs/install.md#sizing).

Every page: [the manual](docs/README.md). Changes: [the releases](https://github.com/sam-dumont/wow-forever-coach-mcp/releases).
Contributing: [CONTRIBUTING.md](CONTRIBUTING.md), [Development](docs/development.md), [SECURITY.md](SECURITY.md).

## Similar projects

- [Polestar](https://github.com/fitzforge/polestar) (GPL-3.0): the guide addon this kit stands on.
  Its Recorder logs your play; the route clock and the gear data are its work.
- [WoW Character Intelligence](https://github.com/bkhouser/WoW4EMCP) (MIT): addon and Windows
  companion, quests, gear and bags in SQLite, read-only MCP.
- [WoW Eye](https://github.com/TravinDSO/woweye) (MIT): addon and MCP; the agent puts markers and a
  compass in the game.
- [wow-coach](https://github.com/RayanBayat/wow-coach) (MIT): addon, desktop coach app and MCP.
- [LevelTrail](https://github.com/Bencepo/LevelTrail) (all rights reserved, source on GitHub): level
  splits, deaths, gold and zones in a browser viewer.
- [wcl-mcp](https://github.com/webmakersteve/wcl-mcp) (no license file): Warcraft Logs reports in
  DuckDB, read-only SQL over MCP.
- [WowCoach Forever](https://forever.wowcoach.gg/) (hosted service): combat log reviews, AI on paid plans.
- [WoWthing](https://github.com/ThingEngineering/wowthing-again) (GPL-3.0): characters and
  collections through the Battle.net API and an addon.

This one is a self-hosted levelling history, with metric definitions shared by the page and the AI.

## Upgrading from wow-mcp / wow-stats

Same project, new name at 1.0.0. The old repository, [sam-dumont/wow-mcp](https://github.com/sam-dumont/wow-mcp),
stays up as the archive: `sam-dumont/wow-mcp#123` in a comment is an issue or PR there.

- **Players**: nothing to do. The shipper updates itself, moves `~/.config/wow-stats` and
  `~/.local/share/wow-stats` (`%APPDATA%` and `%LOCALAPPDATA%` on Windows) and its log to
  `wow-forever-coach`, and swaps the background job (`local.wow-stats` becomes
  `local.wow-forever-coach`; the `wow-stats` task becomes `wow-forever-coach`). Your archive stays in `~/WoWArchive`.
- **Hosts**: pull `ghcr.io/sam-dumont/wow-forever-coach-mcp` (and `-render`). The command is
  `wow-forever-coach`; `wow-stats` still works for 1.0. The compose project keeps its name, so your volumes stay.
- **Environment**: `WOW_STATS_*` becomes `WOW_FOREVER_COACH_*`. The old names are read for one more version,
  with a warning.
- **AI clients**: the MCP server now calls itself `wow-forever-coach`. The address and the tools are the same.

## License

GPL-3.0-only ([LICENSE](LICENSE)). The kit ships route times and gear data made from
[Polestar](https://github.com/fitzforge/polestar) (GPL-3.0-only) and its quest database forever-db
(GPL-3.0), so it is GPL too. Thanks to fitzforge and Polestar's contributors: the route clock and the
gear data are theirs. ForeverDB.net supplies additional item sources and set bonus stats (GPL-3.0 with
an attribution term, [data/foreverdb/](data/foreverdb/README.md)): Data from ForeverDB.net (https://foreverdb.net).
Credits for every source: [THIRD_PARTY.md](THIRD_PARTY.md).

The images (`/app/LICENSE`) and the installed shipper (`LICENSE` next to it) carry the license and
the source they were built from. The page's fonts (Cinzel, Alegreya, Alegreya Sans) are under the
SIL Open Font License, in `web/fonts/`.

World of Warcraft is a trademark of Blizzard Entertainment. The reference files include game names
and numbers. Blizzard owns the icons and models the server reads at run time and the artwork in the
separate 3D demo.
