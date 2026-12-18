"""What each dungeon holds for one character (instance_loot), the
reputations it stands at and the turn-ins that raise them.
"""

from __future__ import annotations

from datetime import datetime

from wow_forever_coach import (
    forever,
)
from wow_forever_coach.gear.advice import _context
from wow_forever_coach.gear.bis import NO_BADGE, bis_badge
from wow_forever_coach.gear.refdata import Reference, reference
from wow_forever_coach.gear.rows import _item_out, _r
from wow_forever_coach.gear.sheets import _int_or_none, _when, held_where, newest_bags, newest_sheet
from wow_forever_coach.gear.sources import _basis, _source, _source_level, _wing_area
from wow_forever_coach.gear.tables import OFF, SLOT_NAMES
from wow_forever_coach.gear.weights import usability
from wow_forever_coach.gear.worn import compare, item_for

# --- what each dungeon holds for one character -------------------------------


def instance_loot(ref: Reference, sheet: dict, *, level: int, spec: str | None = None,
                  weights: str | None = None, bis: dict | None = None,
                  mode: str | None = None, held: dict | None = None,
                  fights: dict | None = None) -> dict[str, list[dict]]:
    """Every item a dungeon gives this character, by the dungeon's area ID:
    its bosses' drops (with the chance) and the rewards of its own quests
    (the quests whose zone is the dungeon), each scored with the character's
    weights and set against what it wears (Gear.lua compare). Unlike
    advise(), whatever the item's level, whether it is an upgrade or worn
    already, and whether the quest was handed in: the dungeon panel marks
    each one obtained or missing (wow_forever_coach.plan.dungeonview). Weapons are
    compared one by one here; the advice's setups (WeaponSetups) give the
    gain for the ones it lists, which the panel prefers. bis: the advice's
    `bis_by_slot` (advise()), so each row carries the same badge
    (bis_badge); a one-hander, scored alone here, has none."""
    from wow_forever_coach import gearfit

    cx = _context(ref, sheet, level, None, None, spec, weights, mode, fights=fights)
    cx.who.bags = {i for i, where in held_where(held).items() if where == "bags"}
    summons = forever.data().get("summons") or {}
    quests = ref.data.get("quests") or {}
    out: dict[str, list[dict]] = {}
    for sid, srcs in (ref.data.get("sources") or {}).items():
        item_id = int(sid)
        info = item_for(ref, item_id, cx.w)
        if not info:
            continue
        usable, _, min_level = usability(ref, info, cx.cls, cx.level, cx.who)
        if not usable:
            continue
        by_area: dict[str, dict] = {}
        for s in srcs:
            if s.get("kind") == "drop":
                summon = summons.get(str(s.get("npc")))
                if summon and not cx.who.bags.issuperset(summon["items"]):
                    continue
                a = forever.area(s.get("zone")) or {}
                if a.get("instance") != "dungeon":
                    continue
                d = by_area.setdefault(str(s["zone"]), {"drops": [], "quests": []})
                # A boss ForeverDB names without its creature id (Infurnus,
                # Durgen Dirgehammer in the Hall of Thanes) is still that boss.
                drop = {"boss": s.get("npc_name"), "npc_id": s.get("npc") or None,
                        **({"uncertain": _basis(s)["basis"]} if s.get("uncertain") else {}),
                        **({"source": "Polestar's Codex"} if s.get("rate_from") == "codex" else {}),
                        "chance_pct": s.get("pct"), **({"kills": s["kills"]} if s.get("kills") else {}),
                        "wing": (_wing_area(a, s.get("npc")) or {}).get("name") or s.get("zone_name") or a.get("name")}
                if summon:
                    drop["summon"] = summon["note"]
                if drop not in d["drops"]:
                    d["drops"].append(drop)
            elif s.get("kind") == "quest":
                # The dungeon is forever-db's zone of the quest, where it is
                # done; Polestar's zone is where its giver stands (a city
                # for most dungeon quests), so it only names the dungeon for
                # a quest picked up inside.
                q = quests.get(str(s.get("quest"))) or {}
                zone = forever.quest_dungeon(s.get("quest"))
                if zone is None and (forever.area(q.get("zone")) or {}).get("instance") == "dungeon":
                    zone = q["zone"]
                if zone is None:
                    continue
                src = _source(ref, s, cx.who, info, item_id)  # who.done is empty: handed-in quests stay
                if src:
                    d = by_area.setdefault(str(zone), {"drops": [], "quests": []})
                    if all(x["quest_id"] != src["quest_id"] for x in d["quests"]):
                        d["quests"].append({k: src.get(k) for k in ("quest_id", "name", "level", "req_level",
                                                                    "choices")})
        if not by_area:
            continue
        r = compare(info, item_id, cx.worn, cx.w, cx.dual)
        at = max([min_level] + [_source_level({"kind": "quest", **q}) for d in by_area.values() for q in d["quests"]])
        # A dungeon item its quests don't give is a group drop: the factor
        # for an item others usually roll for first (wow_forever_coach.gearfit).
        group = [{"kind": "drop", "dungeon": True}] if not any(d["quests"] for d in by_area.values()) else \
            [{"kind": "quest"}]
        f = gearfit.fit(ref, info, cx.cls, cx.key, cx.how, cx.level, cx.w, group, cx.points, cx.mode)
        # A two-hander is a whole setup; any other weapon alone isn't one.
        rb = {**r, "setup_score": r["new"]} if info["inv"] == 17 else r
        unknown = cx.worn.unranked(r["slot"])
        badge = dict(NO_BADGE) if unknown else bis_badge((bis or {}).get(str(r["slot"])), rb)
        row = {**_item_out(ref, item_id, info, w=cx.w, as_offhand=r["slot"] == OFF), "level": at,
               "slot": r["slot"], **badge,
               "slot_name": SLOT_NAMES.get(r["slot"]), "score": _r(r["score"], 2),
               "gain": None if unknown else _r(r["delta"], 2),
               "gain_pct": None if unknown else _r(r.get("pct")), "fills_empty": bool(r["empty"]),
               "equipped": bool(r.get("equipped")), "fit": f,
               **({"set_changes": r["set_changes"]} if r.get("set_changes") else {}),
               "value": None if unknown else _r(r["delta"] * f["factor"], 2)}
        for area_id, d in by_area.items():
            d["drops"].sort(key=lambda x: -(x["chance_pct"] or 0))
            out.setdefault(area_id, []).append({**row, **d})
    for items in out.values():
        items.sort(key=lambda x: (-(x["score"] or 0), x["item_id"]))
    return out


# The Merchant's Favor camps (Azeroth Commerce Authority, Durotar Supply and Logistics): the reputation a
# hand-in gave them is measured from the character's own readings (turn_in_gains), as no source the
# product may use gives it (sam-dumont/wow-mcp#622: not the client's tables or hotfix cache, not ForeverDB, not
# Blizzard).
CAMP_FACTIONS = (2586, 2587)
TURN_IN_PAIR_S = 600  # a reading this long after the hand-in, with nothing else handed in between, is its


def turn_in_gains(rows: list[dict], factions=CAMP_FACTIONS) -> dict[int, dict]:
    """The reputation each hand-in gave a faction, from the character's own records: two consecutive
    Recorder rep readings of the faction with exactly one quest handed in between them (the second within
    TURN_IN_PAIR_S of it), the difference of their points; a reading's own rep_gained when it carries one
    and one hand-in came just before it. {faction id: {gains: [[quest id, rep]], n, median, low, high}},
    only factions with at least one measured hand-in. Never an estimate: a hand-in with no reading before
    it, or two hand-ins between two readings, is left out."""
    want = {int(f) for f in factions}
    reads: dict[int, list[tuple[str, int | None, int | None]]] = {}
    turnins: list[tuple[str, int | None]] = []
    samples = (r for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") in ("rep", "turnin"))
    for r in sorted(samples, key=_when):
        if r.get("kind") == "rep" and _int_or_none(r.get("faction_id")) in want:
            reads.setdefault(_int_or_none(r["faction_id"]), []).append(
                (_when(r), _int_or_none(r.get("standing")), _int_or_none(r.get("rep_gained"))))
        elif r.get("kind") == "turnin":
            turnins.append((_when(r), _int_or_none(r.get("quest_id"))))

    def secs(a: str, b: str) -> float | None:
        try:
            return (datetime.fromisoformat(b.replace("Z", "+00:00"))
                    - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()
        except ValueError:
            return None

    out: dict[int, dict] = {}
    for fid, rs in reads.items():
        gains = []
        for i, (t, pts, gained) in enumerate(rs):
            prev = rs[i - 1] if i else None
            between = [(tt, q) for tt, q in turnins if (prev is None or tt > prev[0]) and tt <= t]
            if len(between) != 1 or between[0][1] is None:
                continue
            gap = secs(between[0][0], t)
            if gap is None or not 0 <= gap <= TURN_IN_PAIR_S:
                continue
            if gained and gained > 0:
                gains.append([between[0][1], gained])
            elif prev is not None and pts is not None and prev[1] is not None and pts > prev[1]:
                gains.append([between[0][1], pts - prev[1]])
        if gains:
            vals = sorted(g for _q, g in gains)
            out[fid] = {"gains": gains, "n": len(gains), "median": vals[len(vals) // 2], "low": vals[0],
                        "high": vals[-1]}
    return out


def standing_rows(q, cf: str) -> list[dict]:
    """The events standings_of() and turn_in_gains() read, for one character: the Recorder's
    rep records and quest hand-ins, Altoholic's newest reputation snapshot and stats."""
    return [*q(f'feed:="wow-recorder" kind:="rep" {cf} | fields _time, feed, kind, faction_id, reaction, standing, '
               f'rep_gained'),
            *q(f'feed:="wow-recorder" kind:="turnin" {cf} | fields _time, feed, kind, quest_id'),
            *q(f'feed:="wow-altoholic" kind:="reps" {cf} | fields _time, feed, kind, factions '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-altoholic" kind:="stats" {cf} | fields _time, feed, kind, honorable_kills '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-foreverdb" kind:="pvp" {cf} | fields _time, feed, kind, pvp_rank '
               f'| sort by (_time desc) | limit 1'),
            *q(f'feed:="wow-foreverdb" kind:="favor" {cf} | fields _time, feed, kind, merchant_favor '
               f'| sort by (_time desc) | limit 1')]


def instance_loot_rows(rows: list[dict], weights: str | None = None, bis: dict | None = None,
                       mode: str | None = None) -> dict[str, list[dict]]:
    """instance_loot() from stored events; {} without a sheet or a level.
    bis: the advice's `bis_by_slot`, for the badges."""
    got = newest_sheet(rows)
    if got is None:
        return {}
    sh, level, _, _ = got
    return instance_loot(reference(), sh, level=level, weights=weights, bis=bis, mode=mode, held=newest_bags(rows))


def gear_args(gi: dict) -> dict:
    """advise()'s keyword arguments from Views.gear_inputs (the sheet apart)."""
    return ({k: gi[k] for k in ("level", "zone", "done", "weights", "held", "market")}
            | {"pvp": bool(gi.get("pvp")), "log": gi.get("log"), "route": gi.get("route"),
               "fights": gi.get("fights"), "writ_turnins": gi.get("writ_turnins")})
