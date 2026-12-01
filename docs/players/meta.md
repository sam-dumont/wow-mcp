# Your class's meta

**For:** players with a wow-stats page. **At the end:** you know what your class and spec run
on Forever right now, how close your character is, and what to change first.

## The short version

The Character tab has a **State of the meta** box: what's strong right now for your spec
(the talent tree with the most points), the build in a phrase, the stats that matter, and the
newest change to the class.

"as of 20 Nov" is the last day that knowledge was checked. Past three weeks it adds "may be out
of date": read it as a hint. Your zogzog link shows this box too: it's the same for everyone of
that class and spec.

## How close you are

On your own page the box adds a score out of 100: 90 and up is on the meta, 70 to 89 close,
40 to 69 partway, under 40 far from it.

1. Read **What to change**: the gaps that cost you the most, each with what to do and where
   (talent points outside the build, free points, an upgrade, a missing enchant). An event
   coming up for you, like a raid opening, comes first with its prep.
2. Do the first one.
3. **Coming up** lists what's on its way to Forever, yours first. **The meta in full** opens
   the rest: every spec, talents, stats, enchants, consumables, professions.

<details>
<summary>How the score is counted</summary>

| Part | Counts for | What it measures |
|---|---|---|
| Talents | 40 | Your points that sit where the build puts them: the levelling build, or at 60 for a tank or healer, that role's endgame build |
| Gear | 40 | What you wear against the best you could wear now, slot by slot, scored like [Gear and upgrades](gear.md) |
| Enchants | 20 | The slots the meta enchants at your level that have an enchant |

A part with nothing to measure is left out, never counted as zero.

</details>

## Train now

The class guide on the Character tab lists **Train now**: the trainer ranks you haven't learned
yet, newest level first, and what they cost together. What you know comes from Altoholic's
spellbook, the Recorder's learn records and the ranks the combat log saw you cast; with the
Recorder alone it's an estimate, and a rank learned while it was off reads as still to buy.

Each price comes from the first of these that has it:

1. what your trainer's window asked your character (ForeverDB or the Recorder saw it),
   reputation discount included;
2. Forever's list price, times the discount your window showed on other ranks;
3. Forever's list price ([Method's class spell pages](https://www.method.gg/wow-forever), shipped in the
   image);
4. Classic's price, an upper bound, marked as such.

Your AI gets the same list from `class_guide` (`train.now`), with `cost_from` per row and
`cost_basis` counting the ranks on each price.

## This week on Forever

The Overview tab has a **This week on Forever** panel: the week's patches, hotfixes, class
changes and openings, one line each, yours first. **What players are saying**, under it, is
the week's busiest threads: opinion, not news.

Your AI gets the same score and gaps: ask "how close am I to the meta?" ([Connect your
AI](../ai/connect.md)).
