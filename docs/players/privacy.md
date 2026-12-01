# What's shared, and with whom

**For:** players on a friend's server. **At the end:** you know what leaves your computer, who
can read it, and how to take it back.

## What leaves your computer

The program on your computer sends what WoW and your addons save to your friend's server,
with your own upload password.

- **Sent:** your addons' saved files (every character); what it read in WoW's combat log if
  you turned it on (your fights and the players it named, never a line of the log); the
  Polestar Client's record of what it sent, if you use the Client; the game's 3D files your
  page's 3D view needs, and the stats of Forever's newest items from the game's cache.
- **About other players:** a player you grouped with, saw nearby or targeted goes with their
  in-game name, when, the zone or dungeon, and their level, class, race and role when the
  source has them: what the People section shows. In a logged fight, the other players in
  it go with their numbers too (damage, heals, deaths).
- **Never sent:** your WoW or Battle.net password, your account name, anything outside the
  World of Warcraft folder and the Polestar Client's folder.
- **Kept on your computer:** a copy of everything it sent, every version of the addon files
  it reads, and each combat log, gzipped, all in `WoWArchive` in your home folder.

When the owner set it up, the server also reads your characters' look, gear, talents and
achievements from Battle.net every 2 hours. The details, file by file: [The shipper](../shipper.md).

## Who sees what

| Who | What they see |
|---|---|
| You, logged in | Everything: every tab, every character, the players your game showed you. |
| The owner | Everything you send ([the full list](../explanation/privacy.md#what-the-owner-sees)). Trust them like anyone holding your files. |
| Friends with your zogzog link | Your page minus the private parts: never other players, what killed you, or where you are now. |
| Anyone, once you switch your public page on | Your characters' card, climb, dungeons and talent changes (the day and the source). No gold, zones, journal or other players. |
| Your AI, once you connect it | Your game data, including addon auction scans. Battle.net data stays off until you turn on "Battle.net data to my AI" in Settings. |
| The AI provider the host picked, if they turned it on | A character's play data, other players' names in it included (never Battle.net data), once it has {{analysis_hours}} hours of play since its last analysis (the host's number). Your AI never starts that. The app's Privacy page says whether it's on. |

Older versions enabled Battle.net sharing at signup. An account that had it on keeps it on:
Settings shows where you stand. Switching it off stops future reads. Your chat can keep earlier answers.

Your zogzog link works like a password. Sent to the wrong person: Settings, **Make a new
link**; the old one stops at the next update. To hide a character: Settings, Characters,
tick "Hide from public page", "Hide from zogzog link", or both.

## Delete your data

1. Ask the owner to take you off their friends list. Your access stops at once and your
   pages go offline within a minute or two. Your events, settings, goals, plans and upload
   password are deleted 7 days later (the app's Privacy page gives this server's number),
   so a removal by mistake can be undone. If you want it gone sooner, say so: the owner
   can delete it right away. Backups and logs expire on their own (the Privacy page says when). Ask
   them to delete your login account too.
2. [Uninstall the program](getting-started.md#uninstall).
3. Delete `WoWArchive` in your home folder if you don't want the local copy either.

The rules in full, for whoever runs a server: [Privacy tiers](../explanation/privacy.md).
