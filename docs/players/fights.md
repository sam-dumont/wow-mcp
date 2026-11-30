# Fights and kill speed

**For:** players with a wow-stats page who want to know how fast they kill. **At the end:** you
have the combat log on, and you know what a fight is and what kill speed counts.

## Turn the combat log on

WoW writes its combat log only while combat logging is on, and it's off by default. No addon
is needed. Pick one way:

- Type `/combatlog` in game. It lasts until you log out.
- ForeverDB's Live mode keeps it on in the open world: in ForeverDB's settings, "Live on your
  realm", tick "Live mode: keep the combat log on in the open world".
- AutoCombatLogger keeps it on: in `/acl`, set "Log World Zones" and "Log Instances" to Yes.

Use one of the two addons, never both. Then type `/console advancedCombatLogging 1` once: without
it the log has no damage numbers. [The FAQ](../faq.md) has each way in detail.

## What a fight is

The program on your computer reads the log there and sends what it read, never a line of it.
A fight runs from the first damage you deal or take to the last, and ends after 6 seconds with
neither. A chain pull is one fight with several kills. A fight stays open while you and a mob of
it still act on each other with no damage: misses, dodges, absorbed hits, your casts on it,
debuffs. Each fight carries its kills, the mobs' levels, your damage per spell, the damage and
heals you took, and the other players in it (privacy: [What's shared](privacy.md)).

A newer program reads the combat logs it kept again by itself, so an old fight gets what the
new reader sees.

## Kill speed

Kill speed is fight seconds per kill, from the combat log. Without the log, the page and your
AI fall back to the Recorder's time in combat per kill and say so: that one counts the runs
between pulls too, so it reads slower and hides a damage change.

The Fights block sits in the Leveling tab, and Kill speed is one of the Overview's four
numbers. Your AI gets the same from the semantic layer (`kill_speed`, `fight_seconds_per_kill`,
`dps`), per level, per talent build, per pull size and per opener.

Quest-kill pace is something else: ForeverDB's seconds between two quest kills, finding the mob
and drinking included. It plans quest time; it doesn't measure kill speed.
