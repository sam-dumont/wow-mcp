"""The reputation a quest pays, as the Recorder saw it: the gap forever-db
leaves for most of Forever's own NPCs (no faction_template), filled from
play instead of the client's API.

No Classic-era API names a creature's reputation faction (UnitReaction is
the reaction to the player, UnitFactionGroup the side, the tooltip data has
no faction line). The Recorder does write each hand-in (`turnin`: quest_id,
npc_id) and each reputation change (`rep`: faction_id, rep_gained), so a
gain that lands with a hand-in says which reputation that quest pays.

The rule, over every character of the store:

- each positive gain goes to the same character's nearest hand-in, when
  that hand-in is at most WINDOW_S away (a gain about 3 s after one
  hand-in is the next one's);
- only an independent reputation counts (the quest-places export's
  `rep_factions`, the rule of its `rep`): a city or a Steamwheedle town
  paid beside it drops out;
- a hand-in with exactly one such gain is one observation; with two or
  more it says nothing;
- Craftsman's Writs are left out by their quest ids (wowstats.favor): any
  NPC may take one, so they would tie the commerce reputation to it;
- a quest (or an NPC) is linked to a faction when MIN_HANDINS hand-ins or
  more saw it and none saw another.

Worked out once per upload (wowstats.mcp.reads' cache, by write
generation), never per request.
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from collections.abc import Iterable

WINDOW_S = 1.5
MIN_HANDINS = 2
# Only hand-ins and changes with a gain, seven fields: the store's whole answer, read in pages past its
# first full one (wowstats.stores.paged_read), never cut at a row count.
QUERY = ('feed:="wow-recorder" (kind:=turnin or (kind:=rep rep_gained:*)) '
         "| fields _time, char, kind, npc_id, quest_id, faction_id, rep_gained")


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def links(rows: Iterable[dict], kept: set[int], skip_quests: set[int], t_of) -> dict:
    """{"quest": {quest_id: [faction, hand-ins]}, "npc": {npc_id: [faction,
    hand-ins]}} from the Recorder's turnin and rep rows; `t_of` reads a
    row's time in seconds."""
    turnins: dict[str, list[tuple[float, int, int | None]]] = defaultdict(list)
    gains: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for r in rows:
        char, t = r.get("char"), t_of(r)
        if not char or t is None:
            continue
        if r.get("kind") == "turnin" and (q := _int(r.get("quest_id"))):
            turnins[char].append((t, q, _int(r.get("npc_id"))))
        elif r.get("kind") == "rep" and (f := _int(r.get("faction_id"))) and (_int(r.get("rep_gained")) or 0) > 0:
            gains[char].append((t, f))
    by_quest: dict[int, Counter] = defaultdict(Counter)
    by_npc: dict[int, Counter] = defaultdict(Counter)
    for char, tis in turnins.items():
        tis = sorted(set(tis))
        times = [t for t, _, _ in tis]
        paid: dict[int, set[int]] = defaultdict(set)
        for t, f in gains.get(char, ()):
            i = bisect.bisect_left(times, t)
            near = min((j for j in (i - 1, i) if 0 <= j < len(times)), key=lambda j: abs(times[j] - t), default=None)
            if near is not None and abs(times[near] - t) <= WINDOW_S:
                paid[near].add(f)
        for j, (_, q, npc) in enumerate(tis):
            fs = paid.get(j, set()) & kept
            if q in skip_quests or len(fs) != 1:
                continue
            f = next(iter(fs))
            by_quest[q][f] += 1
            if npc:
                by_npc[npc][f] += 1

    def keep(counts: dict[int, Counter]) -> dict[int, list[int]]:
        return {k: [f, n] for k, c in counts.items() if len(c) == 1 for f, n in c.items() if n >= MIN_HANDINS}

    return {"quest": keep(by_quest), "npc": keep(by_npc)}
