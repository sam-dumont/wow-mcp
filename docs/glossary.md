# Glossary

**For:** anyone who hit a word they don't know.

| Term | Meaning |
|---|---|
| Polestar | The levelling addon wow-forever-coach is built around: a route with a time for every step. [Addons it reads](reference/addons.md) |
| Polestar Recorder | Polestar's companion addon: sessions, zones, deaths, loot. Starts off: `/psrec on` once. |
| SavedVariables, `WTF` | Where addons keep their data. WoW writes them only on `/reload`, logout or a character switch. |
| `/reload` | Reloads the interface and saves every addon's files. A crash or Alt+F4 loses everything since the last save. |
| `_forever_` | WoW Forever's folder inside the World of Warcraft folder. `WTF` and `Interface/AddOns` live in it. |
| Shipper | The small program on your computer. Every 5 minutes it sends what changed and keeps a copy in `WoWArchive`. [What's shared](explanation/privacy.md#what-leaves-your-computer) |
| Start page | `/start` on the server: your install command, and a tick per step once it works. |
| Install command | The one line you paste in PowerShell or Terminal. Works once, for 15 minutes. |
| Upload password | What the shipper sends with. Settings can reset it; the old one stops at once. |
| Your page, full view | Everything about your characters, behind your login. [Your page at a glance](players/your-page.md) |
| Pace | Played time per level against Polestar's route, over your last 5 levels. 1.0× is route pace. |
| Next moves | Up to 3 things to do now: an upgrade, a dungeon, a talent point or profession rank. [Overview](players/overview.md) |
| Points | An item's score for your spec: levelling weights to 59, PvE (or PvP) at 60. [Gear and upgrades](players/gear.md) |
| BiS, the badge | Best in slot at your level. The badge shows an item's share of it ("84%"); "70% → 91%" is before and after. |
| Rested | Bonus XP banked while logged out in an inn or a city. |
| Fight | One pull in the combat log, closed after 6 seconds without damage. A chain pull is one fight. [Fights and kill speed](players/fights.md) |
| Kill speed | Fight seconds per kill. Without a combat log, the Recorder's combat time per kill. |
| Quest-kill pace | ForeverDB's seconds between quest kills, finding the mob and drinking included. For planning, not kill speed. |
| How you play | The analysis of your recorded play: what slows you, what to do. [How you play](players/how-you-play.md) |
| Finding | One claim of the analysis, kept only if the server re-runs its query to the same numbers. |
| To revalidate | A finding judged under definitions that changed since. The next analysis keeps it or retires it. |
| People | Players you saw on two different days. Your full view only. [People](players/people.md) |
| Net, income, spent | Gold rate parts: net is what your purse gained per hour, spent what the records price, income both added. [Gold](players/gold.md) |
| "Missing:" line | Under an empty part of your page: the addon that would fill it, and the fix. |
| Zogzog link | Your page for chosen friends at `/zogzog/`. Encrypted; the key is in the link after `#`. |
| Public page | A cut-down card for anyone with the address. Off until you switch it on. |
| MCP, connector | The protocol assistants use to call outside tools. You add wow-forever-coach once as a connector. [Connect your AI](ai/connect.md) |
| Owner, host | Whoever runs the server. |
| Friends list | A JSON file mapping each friend's login to their page. Not on it, not in. [Friends](install.md#friends) |
| Events | What the shipper sends: one line per thing that happened. [The event contract](contract.md) |
| Event store | Where events live: VictoriaLogs (default) or one SQLite file per person. [Where your events live](install.md#where-your-events-live) |
| Battle.net data | Optional: look, gear, talents and WoW Token price from Blizzard's API, kept 23 days. [Battle.net data](install.md#battlenet-data) |
| Server-side analysis | Optional: the host's AI provider writes "How you play" after {{analysis_hours}} hours of play. [Server-side analysis](install.md#server-side-analysis) |
