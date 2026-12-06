# Privacy tiers

**For:** self-hosters, and anyone who wants the exact rules for who sees what. **At the
end:** you know what wow-stats collects, the three tiers of the same data, and what never
leaves the full view.

## What it collects

Everything comes from files in the World of Warcraft folder (the `_forever_` folder, its cache,
and the game's storage beside it) and from the Polestar Client's own folder, read by the shipper
on the computer you play on:

- **Polestar** and **Polestar Recorder**: level times, XP, zones, quests accepted and handed
  in, kills, deaths, flights, guide steps, dungeon runs, gold at logout, and the players you
  crossed paths with.
- **Auctionator**: your own auction house scans, one price per item and day. On a shared
  install, a scan with a faction label shares its item, price, quantity, scan day, ruleset
  and faction. Realm-only scans stay private. See
  [Shared auction scans](../self-host/friends.md#shared-auction-scans).
- **The combat log** (`Logs/WoWCombatLog*.txt`), when you turn it on in game. No line of the
  log leaves your computer: the shipper reads it there and sends what it read. Your fights,
  one event each: when, how long, the zone, your damage and your pet's per spell, the damage
  and heals you took, your lowest health, your auras, which creatures died (ids and levels),
  and the other players in the fight. Each of them goes with their in-game name and their
  numbers: grouped with you or not, their damage, the heals and damage between them and you,
  their health, whether they died and who landed the kill. The players the log named also go
  as sightings (name, when, zone, grouped or nearby): the People section counts them. Your
  pets and demons, and one line per log saying what was read. Never a realm or a game id.
- **Other players**, everywhere: their in-game name, when, the zone or dungeon, how you met
  (grouped or nearby), and their level, class, race and role when the source has them (the
  shipper's `PLAYER_KEYS`); in a logged fight, their numbers in it (above). The People section
  counts them. No realm, no game id, and nothing a Recorder version records beyond what the
  shipper knows ([The event contract](../contract.md), `wow-player`).
- **Syndicator** (when you have it; no longer suggested) and the `WTF` character folders: every character of the account with its
  race, class, gold and the gear it wears, and its PvP rank (one currency, "Renown - PvP Rank";
  no other currency). Sex and guild come from Battle.net, when you set it
  up.
- **Altoholic**, and **Questie** when you have it (no longer suggested): your `/played` from level 1, the quests
  finished before Polestar.
- **Altoholic** also: the recipes and spells each character knows (and the spells still to come),
  its reputations, its character sheet stats and lifetime honorable kills, its PvP rank (the same
  one currency), its raid and dungeon
  lockouts, its money, XP, rested XP and hearthstone at each logout, and the items each character
  wears and holds in its bags, keyring and bank. Never its friends list,
  calendar, guild tables (name, rank, bank, members' gear), mail or auction bidders: the shipper
  doesn't read them, and the server drops any of it an older or modified shipper sends.
- **ForeverDB** (optional) also: how many of each creature you killed and looted and what
  dropped (creature and item ids and counts), and where the game's quest map and your own
  objectives put each quest (map, x, y). No names, no GUIDs, nothing from other players' installs
  (its `relay` table is never read); and its planner's seconds per quest kill, per band of
  levels (no names, no hearth spot), and not the rest of its outbox (vendors, nodes, census);
  and what your class trainer's window asked per spell (spell id and copper, not its
  profession part or its trainer names);
  and your own characters' talents (its talent capture) and worn items (item and enchant ids
  from its armory snapshot), nothing else of the snapshot: never its guild roster, guild,
  realm, pets or mounts, and no other player's record.
- **ForeverDB_Helper** (optional): the players its journal names when they join your group,
  each once a day: name, level, class, race, role, and the zone or dungeon. Never their realm
  or guild. And its money ledger: each change of your money, the window open then (vendor,
  trainer, auction house, mail, flight master, loot, quest) and your level. Nothing else of
  its journal (notes, sessions).
- **ForeverDB's auction mail ledger**, only when its "Keep a profit and loss ledger from my
  mail" setting is on: each sale, win, expired or cancelled auction with the item, count,
  price, deposit and the house's cut. Never the buyer or seller, never the house's realm.
- **WoWSims Exporter**, when you have it (no longer suggested): your own characters' talent builds, each time one is saved (by itself at the level cap only). Never the
  other players it keeps in its file (the people you inspected or grouped with).
- **Polestar Client's `sent.jsonl`**, read only: the Recorder chunks it uploaded in the last 8
  days.
- **The game's own files** for the 3D view, read only from the install's `Data/` storage: a
  few client tables and the models and textures for your characters, gear, companions and learned mounts. Game data, nothing
  about you; they go to your own server only and stay in your folder there
  ([The 3D view's files](../shipper.md#the-3d-views-files)). Your character's picture is drawn
  from the same files by the server's own renderer, never downloaded from Blizzard.
- **The game's hotfix cache**: for an item the server's reference data doesn't have yet (a
  dungeon added in a patch), its facts: name, slot, item level, stats. Game data again, kept
  in your folder on the server ([Item facts](../shipper.md#item-facts)).
- **Battle.net**, when the host set up an API client: every 2 hours, each character's look,
  talents, sex, guild, worn gear and achievements, in a store that keeps 23 days (Blizzard's terms allow 30).
  What it says the character wears also proves quests done (by their rewards): that reading is
  live only, never stored and never in the analysis' database.

What ForeverDB does on its own (version 0.77.3): it turns combat logging on inside dungeons, raids,
battlegrounds and arenas and off when you leave, and sets Advanced Combat Logging, which stays on after;
both "Log combat automatically" settings are on by default, and its Live mode, which keeps the log on in
the open world, is off by default. It also passes anonymous game facts (quest, creature and item numbers
and counts) to other ForeverDB players over a hidden addon channel, so a player running ForeverDB's
uploader can send them on. That is the setting "Pass anonymous game facts to other ForeverDB players"
(`relayShare`, on by default), under Recording and combat log in its settings; a second one, "When my
Uploader runs: collect other players' anonymous facts" (`relayCollect`), is also on by default. The relay
is the addon's way to contribute without an uploader. When you use wow-stats, untick "Pass anonymous game
facts to other ForeverDB players": once another player's uploader acknowledges a batch, the addon drops
it from memory, so it may never be written to the saved file wow-stats reads, and records passed on that
way can leave before wow-stats sees them (in our own measurement on one machine, about a third of
the batches). With it off nothing goes over the channel, and your records still reach foreverdb.net
through the shipper's [foreverdb.net sending](../shipper.md#sending-to-foreverdbnet), if you turned that on.

Never collected: your Battle.net account id or account folder name, or anything outside the
World of Warcraft folder and the Polestar Client's folder.

Kept on the computer you play on, in `WoWArchive` in your home folder: a copy of every event
sent (`sent/`), every version of the addon files the shipper reads (`versions/`), and each
combat log as far as it was read, gzipped (`combatlog/`). Every addon: [Addons](../reference/addons.md). Every event and field:
[The event contract](../contract.md).

## Three tiers

- **You**: the live full view, behind your login.
- **Friends**: `/zogzog/#<key>`, a static, sealed copy. The key is the part after `#`, which
  browsers never send to a server.
- **Anyone**: `/`, the public static site.

Each tier is a strict allow list in [`wowstats/redact.py`](../../wowstats/redact.py) (`PUBLIC`
and `ZOGZOG`): a field the code adds to an answer stays out of both static sites until someone
adds it to that tier's list. This table follows those lists; a test fails when they drift
apart.

<!-- privacy-table -->
| What | Answer | You | Friends | Anyone |
|---|---|---|---|---|
| Which sections the page turns on | `config` | yes | yes | yes |
| The character list | `chars` | yes | yes | yes: names and levels |
| The character card and the climb: level, race, class, item level, equipment, professions, talents, your class at this level, played time per level against Polestar's route, dungeons cleared | `char` | yes | yes, plus gold, guild, zones, guide steps, flights and deaths as counts per zone and level, and a short state of the meta for your class and spec (plus one line when an event for your class and level is under two weeks away) | yes: the card, the climb, and which dungeon, when, at what level. No zones, gold or guild |
| BiS standing per worn slot: the paperdoll's badge (BiS, 2nd or its share of BiS) and the badge legend, without the advice behind it | `char.gear.standing` | yes | yes, with the gear advice | yes |
| The level slider and timeline | `timeline` | yes | yes, deaths without their killer | the level stops only |
| A past level: its gear and picture | `snapshot` | yes | yes, plus time, zones and where each item came from | its gear and picture |
| Item tooltips | `items` | yes | yes | yes |
| The 3D character | `model3d` | yes | yes | yes |
| The journal, one entry per play session | `journal` | yes | yes, no other players | no |
| Gear advice and upgrades | `gear` | yes | yes | no |
| The Overview's next moves | `overview` | yes | items, dungeons, professions and zones; no creatures | no |
| The Dungeons panel | `dungeons` | yes | yes, without the party | no |
| Loot history | `loot` | yes | yes | no |
| Talent changes | `talents` | yes | yes: each change with when and who read it, from your addons (the Recorder, WoWSims Exporter, Altoholic, ForeverDB) and from Battle.net's readings of the last 3 weeks, taken from the server's own store when the page is built; a page not rebuilt for 23 days drops the Battle.net part (its 30-day rule) | yes: the same changes with their day and who read them, and each source's name and state; never a time of day, not when a source last read or what it can show, not the builds per fight |
| The play analysis' nudges | `analysis` | yes | screened nudges and time per level | no |
| WoW Token, realm status (Battle.net, with the exporter) | `market` | yes | yes | no |
| Your own Auctionator prices | `prices` | yes | yes | no |
| Other players: the People view, groups, who you crossed | `people` | yes | no | no |
| Your class's meta in full and how close you are to it | `meta` | yes | no | no |
| This week on Forever: the news digest, what concerns your characters first, and what players are saying (forum and r/wowforever threads: titles, links, counts, our own line; no names) | `news` | yes | no | no |
<!-- /privacy-table -->

Never on either static site: where the character is right now (zone, last seen, the guide step
in progress) and what killed it.

Other players show up in your full view because the game showed them to you. Don't publish
the full view.

## Checked by tests

- Every file of both built sites (the sealed one decrypted) is walked, and any key outside its
  tier's list fails the build's test.
- A public server runs against a store where every row carries other players' names, gold,
  positions and prices; a single byte of them in any public answer fails the test.

## What the owner sees

On a shared install the owner has an overview page, `/admin`
([Admin overview](../self-host/admin.md)). Per person it shows times, counts and versions: the
last visit to the full view, the last AI use, the last upload (how many events, the shipper's
version, macOS or Windows), how many characters (a number), the public page on or off and its
last build, and whether the required addons are installed. Never a character's name, a zone,
gold or anything else from the game. Friends read the same on their privacy page.

The privacy page in the app (`/privacy`) also tells your friends what you can see beyond their
game data: the free text they or their AI store (analysis goals up to 600 characters, plan
constraints up to 300, findings), your reverse proxy's access log (time, IP, user agent, path,
login), the app's own log (MCP logins with the login id, failed tool names, installs, updates
and offboarding with the account number), your login provider, and what the MCP server
receives (tool names and arguments, never the conversation). It can't know how long you keep
things, so you tell it:

- `PRIVACY_LOG_DAYS`: what your log store really keeps, for the access log and the app's log
  alike. Unset, the page tells friends to ask you.
- `PRIVACY_BACKUP_DAYS`: what your backups really keep, counted from the deletion.
- `FRIENDS_PURGE_DAYS` (7): how long a friend's data waits after you take them off the
  list. The page quotes it and the deletion reads it, so the two can't disagree.
- Keep query strings out of your access log: the page's API calls carry character names there
  (`/api/loot?name=...`). The app's own log already drops them.

## Your AI

Your AI assistant reads your game data, including other players your game showed you and your
addon's auction scans. On a shared install, each person has to turn on "Battle.net data to my AI"
in Settings to share their characters' profile data, the WoW Token price and ruleset status.
New accounts start with it off. Accounts made before 0.13.2 keep the setting they had. Switching
it off takes effect on the next call. The AI provider can keep answers already in the chat.
On a one-person install, setting `VM_URL` lets the owner's AI read character profiles.
The `market` tool is available only on shared installs.
Your AI never starts a run of the server's own analysis (below).
[Ask about your character](../ai/asking.md#what-the-assistant-can-see).

## The server's own analysis

Off unless the host configures an AI provider (`ANALYSIS_PROVIDER`: Anthropic, OpenAI or any
OpenAI-compatible endpoint) and leaves `ANALYSIS_AUTO` on. Then the server runs the play
analysis itself for a character with `ANALYSIS_STALE_PLAYED_HOURS` of play (10 by default; the
host picks) since its analysis was last refreshed, by the person's own AI or the server. That
provider receives what the analysis tools answer about that character: its events and the
names of other players its game showed, never Battle.net data. The host pays for it. Nothing
else starts a server run: no MCP call (`dashboard_refresh` included: it hands the work to your
own AI), no button. A character's analysis has one driver at a time: while the person's own AI
runs it (its last call under 60 minutes old), the timer waits; while the server runs it, the
AI's analysis calls for that character are refused and say who runs it and where it stands.
The app's Privacy page gives the host's hours when it's on, and says so when a provider is
configured but `ANALYSIS_AUTO=off`: then nothing goes to it.
[Server-side analysis](../self-host/server-analysis.md).

## Visitor counts

Optional (`PLAUSIBLE_DOMAIN`): one pageview per page on the static sites and, with it set on
the ui too, the full view, through your own address. Plausible gets the path alone (`/`,
`/zogzog/`, `/settings`), never the `/zogzog/` key or the query; the site that sent the
visitor when their browser says; their browser, device type and country. No cookies. The
privacy page tells friends the same. [Share your page, visitor counts](../self-host/sharing.md#visitor-counts-optional).

This documentation site counts page views with the maintainer's self-hosted Plausible: no
cookies, no personal data.
