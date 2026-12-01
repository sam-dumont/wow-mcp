# Gold rates

**For:** players with a wow-stats page saving for riding. **At the end:** you know what the gold
rate counts and why there are several.

The plan box on the Overview shows your gold, your rate, and how much play each riding tier
still needs at that rate.

## What the rate counts

No addon saves a payment, so the rate comes from your purse, read at each logout and /reload:

- **Net**: what your purse gained per hour online.
- **Spent**: what the records can price. Today that's training: a spell, recipe or riding rank
  the Recorder saw you learn, at what your purse lost then, else the trainer's price.
- **Income**: net plus spent, what came in.
- **Unexplained**: the rest of the purse's moves (vendors, repairs, the auction house, mail).

## Two windows

- **Recent**: your newest sessions, about 5 hours online.
- **All-time**: everything recorded.

The time to a riding tier uses the recent net rate. When your purse fell over that window
(a big purchase), there's no time at that rate: the box gives the all-time one, and the time at
your income rate if nothing more is spent.

Your AI gets the same from `mount_goal`: `rates` names each time's rate, window and count, and
`purse_fell` says when the recent rate can't project.
