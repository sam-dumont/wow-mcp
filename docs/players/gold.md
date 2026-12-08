# Gold rates

**For:** players with a wow-stats page saving for riding. **At the end:** you know what the gold
rate counts and why there are several.

The plan in **Session** shows your gold, your rate, and how much play each riding tier
still needs at that rate.

## What the rate counts

With only the required addons (Polestar and the Recorder), the rate comes from your purse, read
at each logout and /reload:

- **Net**: what your purse gained per hour online.
- **Spent**: what the records can price. Today that's training: a spell, recipe or riding rank
  the Recorder saw you learn, at what your purse lost then, else the trainer's price.
- **Income**: net plus spent, what came in.
- **Unexplained**: the rest of the purse's moves (vendors, repairs, the auction house, mail).

Without ForeverDB Helper, that's all there is: the net change between two purse readings, and
your page and your AI label it that way.

## Where the gold came from (optional)

ForeverDB Helper, the optional addon from [ForeverDB](https://foreverdb.net), saves each change
of money with where it happened. One of its settings is off by default and worth turning on:

- **Name:** Keep a profit and loss ledger from my mail.
- **Where:** in game, ForeverDB Helper's Settings; type `mail` in its search box.
- **What it adds:** what sold at the auction house, item by item, with the price and the house's
  cut; wins and expired auctions; your money split by source; and an income rate that doesn't
  count auction money as play income.
- **From when:** it records from the moment it's on, each time you open the mailbox. Sale mails
  still waiting in the mailbox are caught; mail you already collected is gone for good. Nothing
  before that is filled in.

Until it's on, your AI says so in its gold answer and tells you how to turn it on.

## Two windows

- **Recent**: your newest sessions, about 5 hours online.
- **All-time**: everything recorded.

The time to a riding tier uses the recent net rate. When your purse fell over that window
(a big purchase), there's no time at that rate: the box gives the all-time one, and the time at
your income rate if nothing more is spent.

Your AI gets the same from `mount_goal`: `rates` names each time's rate, window and count, and
`purse_fell` says when the recent rate can't project.

## Merchant's Favor patterns

The Favor gear plan (Character → Professions) is explained in [gear](gear.md#favor-gear-plan):
which patterns, the crates, the Craftsman's Writs as a count and their gold, and the steps in order.
