# Fights and kill speed

**For:** players who want to know how fast they kill.

## Turn the combat log on

WoW's combat log is off by default. No addon needed. Pick one way:

- Type `/combatlog` in game. It lasts until you log out.
- ForeverDB's Live mode: in its settings, "Live on your realm", tick "Live mode: keep the combat
  log on in the open world".
- AutoCombatLogger: in `/acl`, set "Log World Zones" and "Log Instances" to Yes.

Use one of the two addons, never both. Then type `/console advancedCombatLogging 1` once, or the
log has no damage numbers. [The FAQ](../faq.md) has each way in detail.

The program on your computer reads the log there and sends what it found, never the log itself
([Privacy](../explanation/privacy.md)).

## What counts

A **fight** runs from the first damage you deal or take to the last, and ends after 6 seconds
with neither. A chain pull is one fight with several kills.

**Kill speed** is fight seconds per kill. Without the log, the page falls back to the
Recorder's time in combat per kill and says so. That one counts the walk between pulls, so it
reads slower and hides a damage change.

Quest-kill pace is a different number: ForeverDB's seconds between two quest kills, finding the
mob and drinking included. It plans quest time. It doesn't measure kill speed.

## The Fights block

Open **Leveling → Combat & deaths**. Closed, the block shows:

| Number | Means |
|---|---|
| Seconds a kill | your kill speed over all logged fights |
| Level gap | how far above or below you the mobs were, and the share above |
| Mobs a pull | your mobs per pull, and the share of pulls of 2 or more |

The line under them names one change your fights back, like pulling one mob at a time. Another
counts your chain pulls (fights 20 s or less after the one before) and how often you stopped with
health and power already back (a stop can also be travel).

With enough fights on both sides, it also compares mobs 3+ levels above you with mobs at your
level or below. That one is an observation: higher mobs also pay more XP a kill.

## After a talent change

A faster kill can mean a better build or easier mobs. So the block compares like with like:
fights of the same level gap, pull size and elite or not, on both sides of the change. You get
"0.99× the build before: flat" (within 0.03 is flat), "more" or "less". Too few like fights on a
side, it says so, with the counts. **Details** has a row per build.

Ask your AI "how fast do I kill since my respec?": it reads the same numbers
([Ask about your character](../ai/asking.md)).
