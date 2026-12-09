"""What the numbers say: the Overview, the two questions the coach answers
first (`next_moves`, `sanity_check`), deaths with their likely killer,
dungeon runs, the timeline and the level snapshots.

Pure functions over rows from VictoriaLogs: `Q` is any callable that takes a
LogsQL query (after the stream filter) and returns rows, so the web server
(Views) and the MCP server (its own Store) share every rule here.

Every claim carries `cite` (what it was computed from) and `link` (the
section of the page that holds that data), so the page links each line and
the coach can quote its source.
"""

from __future__ import annotations

import bisect
import json
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from . import forever, logsql, profcaps, riding, trainers
from . import gear as gearmod
from . import timebounds as tb
from .analysis import kb
from .links import dungeon_url, wowhead_url
from .stores import (
    SESSION_BUCKETS,
    ZONE_RECORDS,
    in_write_order,
    iso,
    iso_us,
    lq,
    num,
    opt_num,
    parse_t,
    split_sessions,
    write_order,
    zone_time,
    zone_totals,
)

Q = Callable[[str], list[dict]]
# query_metric's arguments -> rows as dicts: the semantic layer on the
# character's narrow prep (wowstats.analysis.pages.asker).
Ask = Callable[..., list[dict]]

# Seconds before a death that count as its fight. Polestar_Recorder's own
# killer guess is the last hostile creature that targeted the player within
# 10 s (World.lua); the fight around it is read over a wider window.
FIGHT_S = 30
# Two deaths in a zone, to the same creature, or to creatures this many
# levels above the player, make a cluster worth a line.
CLUSTER_MIN = 2
LEVEL_GAP = 3
COMBAT_S = 300
# A guide step that took this many times the route's plan.
SLOW_STEP = 3.0
# The rank a skill cap leads to, its level and skill gate and its price come
# from the knowledge base (data/kb/rules.json: profession.tiers,
# profession.training_cost); the trainers, and a level or price their guide
# gives, from Polestar's guides (wowstats.trainers).
PRICE_NOTE = "before a reputation discount"
# Riding: from this many levels before the tier's level, a riding move says
# where and what it costs, so the gold can be put by.
RIDING_AHEAD = 8
RIDING_SKILL = 762
# A source is in reach when its quest or its dungeon is at most this many
# levels above the character: an item it could wear now from a level-42
# quest is no move for a level 32.
REACH_LEVELS = 3
SECONDARY = {129: "First Aid", 185: "Cooking", 356: "Fishing"}


def rec(cf: str) -> str:
    return f'feed:="wow-recorder" {cf}'


def claim(text: str, link: str, cite: str, **kw) -> dict:
    return {"text": text, "link": link, "cite": cite, **kw}


def _n(x) -> str:
    """A count with thousands separators (17,398), as the page writes it."""
    return "?" if x is None else f"{round(x):,}"


def ratio_text(r: float) -> str:
    """A pace ratio, the one way the page and the claims write it: 2.0×."""
    return f"{r:.1f}×"


def zone_ref(name: str | None, levels=None) -> dict | None:
    """A zone or dungeon the page can name and link (Wowhead Forever): a
    dungeon its guide, when Wowhead has one."""
    if not name:
        return None
    zid = forever.area_id(name)
    out = {"name": name, "id": zid, "url": dungeon_url(name, zid)}
    if levels and len(levels) == 2:
        out["levels"] = [int(levels[0]), int(levels[1])]
    return out


def item_ref(u: dict) -> dict:
    """An upgrade as the Overview shows it: the item, its slot, its gain,
    its badge (gear.bis_badge)."""
    w = u.get("with") or {}
    ws = next(iter(w.get("sources") or []), {})
    sale_keys = ("price_copper", "seen_day", "seen_days_ago", "seen_t")
    partner_sale = {k: ws.get(k) for k in sale_keys} if ws.get("kind") == "ah" else {}
    return {**{k: u.get(k) for k in ("item_id", "name", "quality", "slot", "slot_name", "gain", "gain_share_pct",
                                     *gearmod.BADGE)},
            "url": wowhead_url("item", u["item_id"]) if u.get("item_id") else None,
            # A weapon setup's gain is both hands': the other one goes with it
            # (an off hand alone against a two-hander is no upgrade).
            **({"with": {"item_id": w["item_id"], "name": w.get("name"), "slot_name": w.get("slot_name"),
                         "kind": _partner_have(w), "url": wowhead_url("item", w["item_id"]), **partner_sale}}
               if w.get("item_id") else {})}


def _partner_have(w: dict) -> str | None:
    """worn, bags, bank, or get: where the other hand of a setup is."""
    kinds = {x.get("kind") for x in w.get("sources") or []}
    if w.get("kind") == "get" and kinds and kinds <= set(gearmod.HELD):
        return "bags" if "bags" in kinds else "bank"
    return w.get("kind")


def source_ref(s: dict, level: int | None = None) -> dict:
    """Where an upgrade comes from, with its quest and zone linkable, and
    what stands in the way at `level`, if anything."""
    qid = s.get("quest_id")
    out = {"kind": s.get("kind"), "boss": s.get("boss"), "profession": s.get("profession"),
           "quest": {"id": qid, "name": s.get("name"), "url": wowhead_url("quest", qid)} if qid else None,
           "zone": zone_ref(s.get("zone"), s.get("levels")), "blocker": blocker(s, level)}
    if s.get("kind") == "ah":
        out.update(price_copper=s["price_copper"], seen_day=s.get("seen_day"), seen_days_ago=s.get("seen_days_ago"),
                   seen_t=s.get("seen_t"))
    if s.get("via"):  # ForeverDB's data: how sure, and the words for the kinds the page has none for
        out.update(via=s["via"], basis=s.get("basis"))
        if s.get("kind") not in ("quest", "drop", "craft"):
            out["text"] = gearmod.source_text(s)
    return out


def blocker(s: dict, level: int | None) -> str | None:
    """What keeps a source from being done right now at `level`: a quest
    that needs a higher level, or a chain still to do before it; a dungeon
    whose range starts higher. None when nothing does."""
    if level is None:
        return None
    if s.get("kind") == "quest":
        # The level that lets you take the quest, never the quest's own level:
        # a level 40 quest can be taken at 30. Unknown: no level to claim, and
        # the chain before it is the blocker when it has one.
        need = s.get("req_level")
        if need and need > level:
            return f"the quest needs level {need}"
        starters = (s.get("work") or {}).get("starters") or []
        if starters and not any(w["state"] in gearmod.HELD for w in starters):
            return "the quest starts from " + " or ".join(w["name"] for w in starters)
        chain = (s.get("work") or {}).get("chain") or {}
        left = (chain.get("before") or 0) - (chain.get("done") or 0)
        if left > 0:
            return f"{left} quest{'s' if left != 1 else ''} of its chain to do first"
    if s.get("kind") == "drop":
        lv = s.get("levels") or []
        if lv and lv[0] > level:
            return f"the dungeon starts at level {lv[0]}"
    return None


def in_reach(advice: dict | None, level: int | None, *, dungeon_panel: dict | None = None) -> list[tuple[dict, dict]]:
    """Upgrades the character could wear now, with the first source it can
    reach at its level, best first (the gear advice's order)."""
    from .plan import dungeonview

    allowed = None if dungeon_panel is None else {dungeonview.key(b["name"]) for b in dungeon_panel.get("dungeons", [])
                                                  if b["fits_now"] and b["value"] == "high"}

    def source(sources):
        if allowed is not None:
            sources = [s for s in sources if not (s.get("kind") == "drop" and s.get("dungeon"))
                       or dungeonview.key(s.get("zone") or "") in allowed]
        return gearmod.action_source(sources, level)

    out = []
    for u in (advice or {}).get("upgrades") or []:
        if not u.get("now") or u.get("vs_unknown"):
            continue
        acquisition = u.get("acquisition") or gearmod.acquisition(u, level)
        if acquisition["kind"] == "pair":
            continue
        sources = u.get("sources") or []
        s = (next((s for s in sources if s["kind"] == acquisition["kind"]), None)
             if acquisition["immediate"] else source(sources))
        if s is not None:
            out.append((u, s))
    return sorted(out, key=lambda us: gearmod.action_order(us[0]))


def dur(s) -> str | None:
    """As the page writes it (wowstats.durations, app.js dur)."""
    from wowstats.durations import dur as _dur

    return _dur(s)


def _dedupe(rows: list[dict]) -> list[dict]:
    """One row per record; a record sent twice (a backfill after a shipper
    update) keeps the fields of both copies."""
    seen: dict = {}
    for r in rows:
        k = r.get("source_id") or (r.get("_time"), r.get("kind"), r.get("_msg"))
        if k in seen:
            seen[k].update({f: v for f, v in r.items() if v not in (None, "") and not seen[k].get(f)})
        else:
            seen[k] = dict(r)
    return list(seen.values())


def _sorted(rows: list[dict]) -> list[dict]:
    """One row per record, in the order they were written (stores.
    in_write_order), whatever order `rows` came in: "the last group record
    before the run" is the last one written, also when two share a time."""
    return _dedupe(in_write_order(rows))


# ------------------------------------------------------------------- deaths


def level_at(dings: list[tuple[datetime, int]], t: datetime, default: int | None = None) -> int | None:
    """The character's level at `t`, from the dings before it (levels)."""
    i = tb.at_or_before([at for at, _ in dings], t)  # a ding at t already holds at t
    if i >= 0:
        return dings[i][1]
    return dings[0][1] - 1 if dings else default


def dings_from(levels: list[dict], recorder_levels: list[dict]) -> list[tuple[datetime, int]]:
    """(time, level reached) from wow-level splits (a split for level L ends
    with the ding to L+1) and the recorder's own level records."""
    pts: dict[int, datetime] = {}
    for lv in levels:
        if lv.get("at") and lv.get("level") is not None:
            pts[int(lv["level"]) + 1] = parse_t(lv["at"])
    for r in recorder_levels:
        lv = opt_num(r.get("level"))
        if lv is not None and lv not in pts:
            pts[int(lv)] = parse_t(r.get("_time"))
    return sorted(((t, lv) for lv, t in pts.items()), key=lambda x: x[0])


RANKS = {"elite": "an elite", "rareelite": "a rare elite", "rare": "a rare", "worldboss": "a world boss"}


def unnamed_creature(classification: str | None) -> str:
    """A creature no source names (not in the records, not in forever-db):
    what the recorder saw of it, never its id. The records carry no creature
    type or family, only the unit's classification."""
    rank = RANKS.get((classification or "").lower())
    if rank == "a world boss":
        return "a world boss"
    return f"{rank} creature" if rank else "an unnamed creature"


def death_attackers(seen: int, logged: dict | None) -> int | None:
    """A death's attacker count, one definition for deaths and sanity_check: the combat log's when it matched
    the death (death_fights.attackers: each creature that damaged the player, prep._death_fights), else the
    Recorder's hostile creatures of the 15 s before (`seen`). A creature seen but never hitting doesn't count
    once the log has the fight (9 Dec eval: 4 beside the log's 3). The semantic layer's sem_records
    death_attackers says the same in SQL."""
    if logged:
        return logged.get("attackers") or None
    return seen or None


def fight_before(death: dict, rows: list[dict], level: int | None, logged: dict | None = None) -> dict:
    """The likely killer of one death, from Polestar_Recorder alone (no
    combat log): the death record's own npc_id/npc_level (the last hostile
    creature that targeted the player within 10 s), else the hostile unit
    seen last before it; plus the fight around it from the combat, unit and
    kill records of the FIGHT_S seconds before."""
    t = parse_t(death.get("_time"))
    before = [r for r in rows if t - timedelta(seconds=FIGHT_S) <= parse_t(r.get("_time")) <= t]
    hostile = [r for r in before if r.get("kind") == "unit" and r.get("reaction") in ("h", "n")
               and r.get("npc_id")]
    # Combat can start well before the last 30 s: its start is read over
    # COMBAT_S, the last "on" with no "off" after it.
    combat = [r for r in rows if r.get("kind") == "combat" and parse_t(r.get("_time")) <= t]
    combat_on = [r for r in combat if r.get("on") == "true"]
    if combat and combat[-1].get("on") != "true" and parse_t(combat[-1]["_time"]) < t - timedelta(seconds=2):
        combat_on = []  # out of combat before the death: a fall, drowning, or a dot after the fight
    # The fight started at the last combat start before the death (or the
    # first record in the window, when combat began earlier).
    start = parse_t(combat_on[-1]["_time"]) if combat_on else None
    npc = opt_num(death.get("npc_id"))
    npc_level = opt_num(death.get("npc_level"))
    name = death.get("npc_name")
    how = "the recorder's own pick: the last hostile creature that targeted you within 10 s"
    logged = logged or {}
    confirmed = not npc and logged.get("last_kind") == "creature" and logged.get("last_npc_id")
    if confirmed:
        npc, npc_level, name = logged["last_npc_id"], logged.get("last_level"), logged.get("last_name")
        how = "the combat log's last hit"
    elif not npc and hostile:
        last = hostile[-1]
        npc, npc_level, name = opt_num(last.get("npc_id")), opt_num(last.get("level")), last.get("npc_name")
        how = "the last hostile creature seen before the death"
    if npc and not name:
        name = next((r.get("npc_name") for r in rows if opt_num(r.get("npc_id")) == npc and r.get("npc_name")),
                    None) or forever.npc_name(npc)
    rank = next((r.get("classification") for r in reversed(hostile) if opt_num(r.get("npc_id")) == npc
                 and r.get("classification")), None)
    attackers = {opt_num(r.get("npc_id")) for r in hostile if parse_t(r.get("_time")) >= t - timedelta(seconds=15)}
    if npc:
        attackers.add(npc)
    killed = [r for r in before if r.get("kind") == "kill"]
    out = {
        "t": death.get("_time"), "zone": death.get("zone"), "level": level,
        "killer": ({"npc_id": npc, "name": name or unnamed_creature(rank), "named": bool(name), "level": npc_level,
                    "likely": not confirmed, "how": how} if npc else None),
        "attackers": death_attackers(len(attackers), logged),
        "fight_s": int((t - start).total_seconds()) if start else None,
        "killed_in_fight": len(killed),
        "level_gap": (npc_level - level) if (npc_level and level) else None,
        "in_dungeon": bool(death.get("instance")),
    }
    if logged.get("fight_kind"):
        out["in_dungeon"] = True
        out["zone"] = (forever.area(logged["dungeon_area"]) or {}).get("name") or out["zone"]
        out["fight"] = {"kind": logged["fight_kind"], "creatures": out["attackers"],
                        "boss": {"npc_id": logged["boss_npc_id"], "name": logged["boss_name"]}
                        if logged.get("boss_name") else None}
    return out


def death_levels(ask: Ask) -> dict[float, int]:
    """Each death's level as the semantic layer places it (by_level counts
    it there): the death's time, to the millisecond, -> its level. The
    Recorder's death records carry none of their own; the layer's comes
    from the Recorder's marks and Polestar's split dings (prep)."""
    return {round(float(r["death_t"]), 3): int(r["level"]) for r in ask(
        metrics=["deaths"], group_by=["death_t", "level"], where=[DEATH])
        if r.get("death_t") is not None and r.get("level") is not None}


def deaths(q: Q, cf: str, ask: Ask) -> list[dict]:
    """Every death at its recorded level, with the best available evidence for the killer."""
    rows = _sorted(q(f"{rec(cf)} kind:=death | fields _time, kind, zone, level, npc_id, npc_level, "
                     f"npc_name, source_id"))
    ds = [r for r in rows if r.get("kind") == "death"]
    at = death_levels(ask)
    logged = {round(float(r["death_t"]), 3): json.loads(r["death_detail"]) for r in
              ask(metrics=["cl_deaths"], group_by=["death_t", "death_detail"]) if r.get("death_detail")} if ds else {}
    out = []
    # One read of the fights for every death, each cut to its window with
    # the bounds `_time:[lo, hi]` gives (logsql): a read per death walked
    # every fight row once per death (34 reads, 2 s on the owner's data).
    every = in_write_order(q(f"{rec(cf)} kind:in(combat, unit, kill) | fields _time, kind, on, npc_id, npc_name, "
                             f"level, reaction, classification, source_id")) if ds else []
    times = [parse_t(r.get("_time")) for r in every]
    for d in ds:
        t = parse_t(d.get("_time"))
        lo, hi = iso(t - timedelta(seconds=COMBAT_S)), iso(t + timedelta(seconds=1))
        window = logsql.parse(f"_time:[{lo}, {hi}]").where
        fight = _dedupe(every[bisect.bisect_left(times, window.lo):bisect.bisect_right(times, window.hi)])
        key = round(t.timestamp(), 3)
        out.append(fight_before(d, fight, at.get(key), logged.get(key)))
    return out


DEATH = {"dimension": "kind", "op": "=", "value": "death"}


def death_counts(ask: Ask, *where: dict) -> dict:
    """The deaths metric and its killer-level companions for the deaths
    `where` picks (the semantic layer): how many, how many to a creature
    LEVEL_GAP+ levels above (deaths_above), the largest gap, and the level
    to come back at (the highest of those creatures)."""
    r = (ask(metrics=["deaths", "deaths_above", "level_gap_max", "come_back_level"], where=[DEATH, *where])
         or [{}])[0]
    return {"n": int(r.get("deaths") or 0), "above": int(r.get("deaths_above") or 0),
            "gap": r.get("level_gap_max"), "back": r.get("come_back_level")}


def death_clusters(ask: Ask, ds: list[dict]) -> list[dict]:
    """Deaths that repeat: the same zone, the same creature, or creatures
    well above the player's level. Counted by the semantic layer (deaths by
    zone, by likely killer and zone, deaths_above); `ds` (deaths()) names
    the creatures and orders a tie by the earliest death."""
    first: dict = {}
    for i, d in enumerate(ds):
        first.setdefault(("zone", d.get("zone")), i)
        if d.get("killer"):
            first.setdefault(("npc", d["killer"]["npc_id"], d.get("zone")), i)
    names = {d["killer"]["npc_id"]: d["killer"]["name"] for d in reversed(ds) if d.get("killer")}
    out = []
    packs = defaultdict(int)
    for d in ds:
        f = d.get("fight") or {}
        if f.get("kind") in ("boss", "trash"):
            packs[d.get("zone"), (f.get("boss") or {}).get("name")] += 1
    for (zone, boss), n in packs.items():
        if n >= CLUSTER_MIN:
            out.append({"zone": zone, "n": n, **({"by": "boss", "boss": boss} if boss else {"by": "pack"})})
    zones = [r for r in ask(metrics=["deaths"], group_by=["zone"], where=[DEATH]) if r["zone"]]
    for r in sorted(zones, key=lambda r: (-r["deaths"], first.get(("zone", r["zone"]), len(ds)))):
        if r["deaths"] >= CLUSTER_MIN:
            out.append({"by": "zone", "zone": r["zone"], "n": int(r["deaths"])})
    mobs = [r for r in ask(metrics=["deaths"], group_by=["npc_id", "zone"], where=[DEATH]) if r["npc_id"]]
    for r in sorted(mobs, key=lambda r: (-r["deaths"], first.get(("npc", r["npc_id"], r["zone"]), len(ds)))):
        if r["deaths"] >= CLUSTER_MIN:
            npc = int(r["npc_id"])
            out.append({"by": "creature", "npc_id": npc, "name": names.get(npc) or forever.npc_name(npc)
                        or unnamed_creature(None), "zone": r["zone"], "n": int(r["deaths"])})
    high = death_counts(ask)
    if high["above"]:
        out.append({"by": "level gap", "n": high["above"], "gap": high["gap"]})
    return out


# ----------------------------------------------------------------- dungeons


def dungeon_runs(q: Q, cf: str) -> list[dict]:
    """Each dungeon run (wow-dungeon) joined to the recorder records inside
    it: party size (group records), boss fights and wipes (encounter), and
    deaths; and who was in the party, from the groupmates ForeverDB_Helper's
    journal or the combat log named (wow-player, storemodels.run_party)."""
    runs = _sorted(q(f'feed:="wow-dungeon" {cf} | fields _time, name, dungeon_id, level, seconds, xp, '
                     f"source_id"))
    if not runs:
        return []
    lo = min(parse_t(r.get("_time")) for r in runs) - timedelta(minutes=1)
    hi = max(parse_t(r.get("_time")) + timedelta(seconds=num(r.get("seconds"))) for r in runs) + timedelta(minutes=1)
    # Group records are written on change: the party in a run is the last
    # one before it plus any change inside.
    rows = _sorted(q(f"{rec(cf)} kind:in(group, encounter, death) _time:[{iso(lo - timedelta(hours=6))}, {iso(hi)}] "
                     f"| fields _time, kind, size, raid, encounter_id, success, npc_id, npc_name, source_id"))
    players = _sorted(q(f'feed:="wow-player" {cf} player:* context:in(grouped, dungeon) '
                        f"_time:[{iso(lo - timedelta(hours=6))}, {iso(hi)}] "
                        f"| fields _time, player, context, level, class, race, role, guildmate, source, source_id"))
    from wowstats import storemodels

    return storemodels.run_groups(runs, rows, players)


def with_parties(panel: dict, runs: list[dict]) -> dict:
    """The Dungeons panel (wowstats.plan.dungeonview) with each past trip's
    party: the parties of the runs (dungeon_runs) that began inside the
    trip, from its start to its end (`total_s`, else `inside_s`). Full view
    only: the friends' and public tiers list no `party` (wowstats.redact)."""
    if not runs:
        return panel
    from wowstats import storemodels

    spans = [(parse_t(r["t"]), r) for r in runs if r.get("party")]
    for d in panel.get("dungeons") or []:
        for h in d.get("history") or []:
            t0 = parse_t(h.get("t"))
            t1 = t0 + timedelta(seconds=max(num(h.get("total_s")), num(h.get("inside_s"))) + 60)
            mates: dict[str, dict] = {}
            known = None
            for t, r in spans:
                if t0 - timedelta(seconds=60) <= t <= t1:
                    for p in r["party"]:
                        mates[p["player"]] = storemodels.merge_mate(mates.get(p["player"], {}), p)
                    known = known or r.get("names_known")
            if mates:
                h["party"] = sorted(mates.values(), key=lambda p: p["player"])
                h["names_known"] = known
    return panel


ROSTER_NOTE = ("Who was in the group comes from ForeverDB_Helper (optional, from ForeverDB.net), whose journal "
               "names each groupmate once a day, and from the combat log when it was on. Without either, no addon "
               "the kit reads saves names: Polestar_Recorder keeps the party size, Polestar's instance runs the "
               "dungeon and the time. \"N of M names known\": the Recorder counted more players than were named. "
               "A groupmate's level, class, race, role and `guildmate` come from ForeverDB_Helper alone: null when "
               "only the combat log named them, a level null when the game hadn't loaded the unit, `guildmate` "
               "null when the journal doesn't give both guilds.")
# What each addon keeps about other players and groups (`players` with groups).
GROUP_SOURCES = {
    "ForeverDB_Helper journal (wow-player, optional)": "each groupmate's name, level, class, race and role, "
                                                       "once a day; the zone or dungeon; whether they were "
                                                       "in the character's guild",
    "Combat log (wow-player, when it's on)": "groupmates' names, once per player per 10 minutes",
    "Polestar update.probed (wow-player)": "names, last seen, zone; no class or level, never group members",
    "Polestar_Recorder group records": "party size and raid flag, no names",
    "Polestar_Recorder encounter records": "boss fights and wipes, no names",
    "Polestar instanceRuns (wow-dungeon)": "dungeon, level, time, XP; no party",
    "DungeonMaster": "the last run's kills only",
    "Details": "no saved segments",
}


# ----------------------------------------------------------------- overview


def route_levels(ask: Ask) -> list[dict]:
    """Each level's split and the route planner's time for it, from the
    semantic layer (played_s, planned_s by level and partial): the level in
    play has no split (partial NULL), a whole split partial 0."""
    return [{"level": int(r["level"]), "partial": r["partial"], "seconds": None if r["played_s"] is None else int(
        r["played_s"]), "route_s": None if not r["planned_s"] else round(r["planned_s"])}
        for r in ask(metrics=["played_s", "planned_s"], group_by=["level", "partial"])
        if r["level"] is not None]


# The verdict on the pace against Polestar's route, on the ratio as it is
# shown (one decimal): (highest ratio, words, tone). The words name the
# route and the band, so the verdict can't read against the ratio beside it:
# on the owner's data "On track" stood beside "the last 5 levels took 1.4×
# Polestar's route time" (1 Dec 2026), the band up to 1.5× (since 0.5.0)
# said nowhere on the page. Above 1.0× the words say slower and the dot is
# not green (the reviewer of #450: a green dot beside 1.4× is the same
# reassurance in colour). The cut-offs are the ones since 0.5.0. The tone is
# the page's dot, which has three: good (green), mid (amber), bad (red).
PACE_BANDS = ((1.0, "at or ahead of Polestar's route", "good"),
              (1.5, "slower than Polestar's route", "mid"),
              (3.0, "behind Polestar's route", "bad"),
              (None, "well behind Polestar's route", "bad"))


def pace_verdict(ratio: float | None, why: str | None = None) -> dict:
    """{verdict, verdict_tone, verdict_why} for a ratio of played over route
    time; without one, verdict and tone None and `why` says why. The one
    wording of the pace verdict: the Overview's headline, its MCP twin
    (next_moves) and /api/char's route_pace read it."""
    if ratio is None:
        return {"verdict": None, "verdict_tone": None, "verdict_why": why}
    shown = round(ratio, 1)
    _top, words, tone = next(b for b in PACE_BANDS if b[0] is None or shown <= b[0])
    return {"verdict": words, "verdict_tone": tone, "verdict_why": None}


def no_pace_why(levels: list[dict], header: dict) -> str:
    """Why there is no pace against the route (route_pace came back empty)."""
    if header.get("at_level_cap"):
        return "level cap reached: no level left to time against the route"
    if not any(lv["partial"] == 0 for lv in levels):
        return "no finished level yet: finish a level with Polestar on to see your pace against its route"
    return ("none of the last 5 finished levels has a planned time on Polestar's route (the route reference "
            "is off, or has no time for them)")


def route_pace(ask: Ask, levels: list[dict] | None = None) -> dict:
    """The pace against Polestar's route: the last 5 finished levels with a
    planned time, played over planned (the layer's vs_route), and its
    verdict (pace_verdict). {} without one. The Overview's verdict and the
    Leveling climb say this one figure, with its levels."""
    done = [lv for lv in (route_levels(ask) if levels is None else levels) if lv["partial"] == 0]
    vs_route = [lv for lv in done[-5:] if lv["route_s"]]
    if not vs_route:
        return {}
    pace = ask(metrics=["vs_route", "played_s", "planned_s"],
               where=[{"dimension": "level", "op": "in", "values": [r["level"] for r in vs_route]}])[0]
    ratio = round(pace["vs_route"], 2)
    return {"route_ratio": ratio, "route_levels": [r["level"] for r in vs_route],
            "played_s": int(pace["played_s"]), "route_s": round(pace["planned_s"]), **pace_verdict(ratio)}


def on_track(ask: Ask, header: dict) -> dict:
    """Pace against Polestar's route clock and against the player's own
    previous levels, plus the time to the next level. The split times, the
    route planner's and their ratio are the semantic layer's (played_s,
    planned_s, vs_route: whole splits with a planned time on both sides)."""
    levels = route_levels(ask)
    done = [lv for lv in levels if lv["partial"] == 0]
    # The last 10 finished levels, played next to the route (the Overview's
    # chart); the pace is the last 5 of them (route_pace).
    recent = [lv for lv in done[-10:] if lv["route_s"]]
    # Each level's played over planned (the layer's vs_route, route_pace's
    # definition): the Overview's pace trend draws it, never divides.
    ratio = {int(r["level"]): round(r["vs_route"], 2) for r in ask(
        metrics=["vs_route"], group_by=["level"],
        where=[{"dimension": "level", "op": "in", "values": [r["level"] for r in recent]}])
        if r.get("vs_route") is not None} if recent else {}
    out: dict = {"claims": [], "per_level": [{**{k: r[k] for k in ("level", "seconds", "route_s")},
                                              "ratio": ratio.get(r["level"]),
                                              "verdict": pace_verdict(ratio.get(r["level"]))["verdict"],
                                              "tone": pace_verdict(ratio.get(r["level"]))["verdict_tone"]}
                              for r in recent],
                 **pace_verdict(None, no_pace_why(levels, header))}
    out.update(route_pace(ask, levels))
    if out.get("route_ratio") is not None:
        vs_route = [r for r in recent if r["level"] in out["route_levels"]]
        played, planned, ratio = out["played_s"], out["route_s"], out["route_ratio"]
        last = (f"The last {len(vs_route)} levels (levels {vs_route[0]['level']}-{vs_route[-1]['level']})"
                if len(vs_route) > 1 else f"Level {vs_route[0]['level']}")
        out["claims"].append(claim(
            f"{last} took {dur(played)}; Polestar's route plans "
            f"{dur(planned)} for {'them' if len(vs_route) > 1 else 'it'} ({ratio_text(ratio)}).", "#levels",
            "wow-level splits vs data/route-reference.json"))
    own = [lv["seconds"] for lv in done[:-1][-5:]]
    if done and own:
        med = sorted(own)[len(own) // 2]
        last = done[-1]
        out.update(last_level=last["level"], last_s=last["seconds"], own_median_s=med,
                   own_ratio=round(last["seconds"] / med, 2) if med else None)
        word = "faster than" if last["seconds"] < med * 0.9 else "slower than" if last["seconds"] > med * 1.1 \
            else "about the same as"
        out["claims"].append(claim(
            f"Level {last['level']} took {dur(last['seconds'])}, {word} your median of the 5 before "
            f"({dur(med)}).", "#levels", "wow-level splits", kind="slow_level",
            detail=f"{dur(last['seconds'])}, against a median of {dur(med)} over the 5 levels before.",
            title=f"Level {last['level']} went {word.split()[0]} than your own pace" if word != "about the same as"
            else f"Level {last['level']} went at your usual pace"))
    cur = next((lv for lv in levels if lv["partial"] == 1 and lv["level"] == header.get("level")), None)
    in_play = next((lv for lv in levels if lv["level"] == header.get("level")), None)
    if header.get("eta_s"):
        out["eta_s"] = header["eta_s"]
        out["claims"].append(claim(
            # The Next level tile's pace: per hour of leveling when the
            # Recorder saw those levels (header.pace_level), else played.
            f"Level {(header.get('level') or 0) + 1} in about {dur(header['eta_s'])} of "
            + (f"leveling at your leveling pace ({_n(header.get('xp_per_hour'))} XP an hour, flights in)."
               if header.get("pace_level") else
               f"play at your recent XP rate ({_n(header.get('xp_per_hour'))} XP an hour)."),
            "#levels", "XP left / XP an hour of leveling, last 3 levels" if header.get("pace_level")
            else "XP left / XP an hour, last 3 levels", kind="eta"))
    t_in = header.get("time_in_level_s")
    # No level anywhere (no snapshot, no ding, no split): nothing to say
    # about the level in play.
    if t_in and header.get("level") and header.get("xp_max") and header.get("xp") is not None:
        plan = (in_play or {}).get("route_s")
        out["level_played_s"] = t_in
        share = header["xp"] / header["xp_max"]
        way = f"{share:.0%} of the way" if share >= 0.01 else "under 1% of the way"
        tail = f"; the route plans {dur(plan)} for the whole level." if plan else "."
        out["claims"].append(claim(
            f"{dur(t_in)} played at level {header.get('level')} so far, {way}{tail}",
            "#levels", "Polestar_Recorder logged-in time since the ding"))
    if cur and cur["route_s"] and header.get("xp_pct") is not None:
        out["current_route_s"] = cur["route_s"]
    return out


def guide_following(steps: dict, ref, rows: list[dict]) -> dict:
    """Steps done in order, skipped or jumped, and the time spent on steps
    that took far longer than the route plans for them."""
    total = steps.get("total") or 0
    skipped = steps.get("skipped") or []
    # Over every skip and jump (build_steps' totals; its list holds the last 30 only).
    jumped = steps.get("jumped_total", sum(len(s["steps"]) for s in skipped if s["how"] == "jumped"))
    clicked = steps.get("clicked_total", sum(len(s["steps"]) for s in skipped if s["how"] == "skipped"))
    over, over_s = [], 0
    if ref and ref.available:
        for a in steps.get("slowest") or []:
            plan = ref.step_seconds(a["guide"], a["step"])
            if plan and a["secs"] > plan * SLOW_STEP and a["secs"] - plan > 300:
                over.append({**a, "route_s": plan})
                over_s += a["secs"] - plan
    claims = [] if not total else [claim(
        f"{total} guide steps recorded; {clicked} skipped by hand, {jumped} passed over (the guide jumped ahead).",
        "#guide", "Polestar_Recorder step and skip records", kind="guide_steps",
        title=f"{clicked + jumped} of {total} guide steps skipped or passed over")]
    if over:
        worst = over[0]
        what = f"step {worst['step']}" + (f" ({worst['title']})" if worst.get("title") else "")
        claims.append(claim(
            f"{len(over)} steps took over {SLOW_STEP:.0f}× their planned time, {dur(over_s)} more than planned. "
            f"The worst: {what} of {guide_title(worst['guide'], ref)}, {dur(worst['secs'])} against "
            f"{dur(worst['route_s'])}.", "#guide", "step durations vs the route's per-step plan", kind="slow_steps",
            title=f"{len(over)} guide steps took over {SLOW_STEP:.0f}× their plan",
            detail=f"{dur(over_s)} more than planned in all. The worst: {what} of {guide_title(worst['guide'], ref)}, "
                   f"{dur(worst['secs'])} against {dur(worst['route_s'])}.",
            action=f"Once a step runs past {SLOW_STEP:.0f}× its plan, look at what holds it up: "
                   "skip it only if no later step needs it.",
            zone=zone_ref(worst.get("zone")), over_s=over_s))
    # The last one written, whatever order the rows came in: picking a
    # guide writes the pick and its first step on one tick.
    last = max(rows, key=write_order) if rows else None
    cur = None
    if last:
        g, st = last.get("guide"), opt_num(last.get("step"))
        picked = last.get("reason") == "pick" or not isinstance(st, int)
        cur = {"guide": g, "step": None if picked else st, "t": last.get("_time"), "picked": picked,
               "guide_title": guide_title(g, ref),
               "title": None if picked or not (ref and ref.available) else ref.step_title(g, st)}
    return {"total": total, "skipped": clicked, "jumped": jumped, "in_order": max(0, total - clicked - jumped),
            "over_plan": over[:5], "over_plan_s": over_s,
            "current": cur, "claims": claims}


def short_guide(g: str | None) -> str:
    return (g or "the guide").rsplit("/", 1)[-1].split("-", 1)[-1].replace("-", " ").title()


def guide_title(guide: str | None, ref=None) -> str:
    """The guide's title from the route reference, else its id made
    readable (forever/lookup/pickup/stormwind-stockade: Pickup: Stormwind
    Stockade)."""
    t = ref.title(guide) if ref is not None and getattr(ref, "available", False) else None
    if t:
        return t
    parts = [x for x in (guide or "guide").split("/") if x not in ("forever", "alliance", "horde", "lookup")]
    parts = [re.sub(r"^\d+-", "", x) for x in parts if not re.fullmatch(r"\d+-\d+", x)]
    words = [x.replace("-", " ").title() for x in parts if x]
    return ": ".join(words[-2:]) if len(words) > 1 else (words[0] if words else "the guide")


def overview(data: dict, advice: dict | None, ds: list[dict], ref, who: dict, steps_rows: list[dict],
             sessions: list[dict], ask: Ask, *, dungeon_panel: dict | None = None) -> dict:
    """The Overview's lines. `ask`: the semantic layer on the character's
    data (wowstats.analysis.pages.asker), for the pace and the death counts.
    `dungeon_panel`: the dungeons worth running now, which the upgrades from
    a dungeon are limited to, as next_moves limits them (in_reach)."""
    hd = data.get("header") or {}
    track = on_track(ask, hd)
    follow = guide_following(data.get("steps") or {}, ref, steps_rows)
    now_claims = []
    if hd.get("zone"):
        at = f" at level {hd['level']}" if hd.get("level") else ""
        now_claims.append(claim(f"In {hd['zone']}{at}.", "#zones", "the newest snapshot",
                                zone=zone_ref(hd["zone"])))
    cur = follow.get("current")
    if cur and cur["picked"]:
        now_claims.append(claim(f"Picked guide {cur['guide_title']}.", "#guide", "the last step record"))
    elif cur:
        now_claims.append(claim(f"On step {cur['step']} of {cur['guide_title']}"
                                + (f": {cur['title']}." if cur.get("title") else "."), "#guide",
                                "the last step record"))
    if sessions:
        s = sessions[0]
        now_claims.append(claim(f"Last session: {dur(s['seconds'])}, {s['when']}.", "#timeline",
                                "recorder session and activity records"))
    up_claims = [claim(f"{u['name']}: {gearmod.gain_words(u)}, {_where(s)}.", f"#up-{u.get('slot')}",
                       "gear advice on your worn gear: our levelling weights below 60, "
                       "PvE or PvP weights at 60 (see `score_source`)",
                       # A listing's scan time: its "seen today" moves on per request (prebuilt.on_top).
                       **({k: s.get(k) for k in ("seen_t", "seen_days_ago")} if s.get("kind") == "ah" else {}))
                 for u, s in in_reach(advice, hd.get("level"), dungeon_panel=dungeon_panel)[:3]]
    death_claims = []
    if ds:
        last = ds[-1]
        k = last.get("killer")
        n = death_counts(ask)["n"]
        death_claims.append(claim(
            (f"{n} deaths recorded. " if n else "") + f"The last, in {last.get('zone') or 'an unknown zone'}"
            + (f": likely {k['name']} (level {k.get('level') or '?'})" if k else "") + ".",
            "#deaths", "Polestar_Recorder death record and the fight before it"))
    return {"on_track": track, "now": now_claims, "guide": follow, "upgrades": up_claims, "deaths": death_claims,
            "levels_seen": len(data.get("levels") or [])}


HELD_WHERE = {"bags": "in your bags: equip it", "bank": "in your bank: take it out at a banker and equip it"}


def _pick_text(u: dict, s: dict) -> str:
    gain = gearmod.gain_words(u)
    w = u.get("with") or {}
    if w.get("kind") == "get":  # a weapon setup: both hands, the gain is the pair's
        other = next(iter(w.get("sources") or []), {})
        gain += f", worn with {w.get('name')} ({(w.get('slot_name') or '').lower()}: {_where(other)})"
    if s.get("kind") == "bags":
        return f"Equip {u['name']} from your bags ({gain})."
    if s.get("kind") == "bank":
        return f"Take {u['name']} out of your bank at a banker and equip it ({gain})."
    if s.get("kind") == "ah":
        return f"Buy {u['name']} ({gain}) on the {gearmod.source_text(s)}."
    return f"Pick up {u['name']} ({gain}): {_where(s)}."


def _bis_text(advice: dict | None, u: dict) -> str:
    """When the move names the slot's pick and the slot's BiS is another
    item (wowstats.gear pair_why): the BiS too, with what it takes."""
    if u.get("bis_pct") is None:
        return ""
    slot = gearmod.MAIN if u.get("slot") in (gearmod.MAIN, gearmod.OFF) else u.get("slot")
    sl = next((x for x in (advice or {}).get("slots") or [] if x.get("slot") == slot), None) or {}
    b, p = sl.get("bis") or {}, sl.get("pick") or {}
    if not b or b.get("worn") or p.get("same") or p.get("item_id") != u.get("item_id"):
        return ""
    cost = b.get("cost") or {}
    how = cost.get("says", "").rstrip(".") if cost.get("short_copper") else gearmod.effort_detail(b)
    return f" BiS: {b.get('name')}, {how}."


def _where(s: dict) -> str:
    if s.get("kind") in HELD_WHERE:
        return HELD_WHERE[s["kind"]]
    if s.get("kind") == "quest":
        return gearmod.source_text(s) if (s.get("work") or {}).get("starters") else (
            f"quest {s.get('name')}" + (f" ({s['zone']})" if s.get("zone") else ""))
    basis = f" ({s['basis']})" if s.get("basis") else ""
    if s.get("kind") == "drop":
        chance = f", {gearmod.chance_words(s)}" if s.get("chance_pct") else ""
        zone = f" in {s['zone']}" if s.get("zone") else ""
        return f"drops from {s.get('boss') or s.get('name') or 'creatures'}{zone}{chance}{basis}"
    if s.get("kind") == "craft":
        # The plan's next step, not its whole line: the brief has a size cap,
        # and the professions tool has the rest.
        what = (s.get("plan") or {}).get("action") or gearmod.craft_status(s)
        return f"crafted ({s.get('profession') or 'a profession'}; {what})"
    if s.get("kind") in ("ah", "vendor", "reputation", "pvp", "container"):
        return gearmod.source_text(s)
    return s.get("kind") or "source unknown"


# ------------------------------------------------------------------ sessions


def sessions(q: Q, cf: str) -> list[dict]:
    """Play sessions, newest first: the journal's and the semantic layer's
    rule (wowstats.stores.split_sessions)."""
    spans = split_sessions(q(f"{rec(cf)} {SESSION_BUCKETS}"))
    out = [(datetime.fromtimestamp(a, tz=UTC), datetime.fromtimestamp(b, tz=UTC)) for a, b in spans]
    return [{"start": iso(a), "end": iso(b), "seconds": int((b - a).total_seconds()),
             "when": a.strftime("%Y-%m-%d %H:%M UTC")} for a, b in reversed(out)]


# ------------------------------------------------------------- the 2 questions


IMPLEMENTED_SANITY = [
    "death clusters: the same zone, the same creature, or creatures 3+ levels above you (likely killer from "
    "Polestar_Recorder)",
    "guide steps far over the route's plan (3x and 5+ minutes)",
    "guide steps skipped or passed over",
    "upgrades you could wear now and haven't picked up",
    "profession capped at its trainer tier while the next tier is open",
    "unspent talent points (from the newest whole build: ForeverDB, WoWSims Exporter, then Battle.net)",
    "enchantable slots with no enchant (from the item links, shipper 0.2.2 on)",
    "levels much slower than your own usual pace",
]
# True only while the combat log holds no fight for the character: the MCP's
# sanity_check leaves it out when coverage says fights are stored.
NO_COMBATLOG = "what killed you in a dungeon fight blow by blow: no combat log, only the recorder's likely killer"
UNSUPPORTED_SANITY = [
    "bags full and vendor trash not sold: the shipper sends which items the bags hold (Altoholic or "
    "Syndicator), not how full they are or what each sells for",
    NO_COMBATLOG,
]
IMPLEMENTED_NEXT = [
    "upgrades in reach now, best first, with where to get them",
    "dungeons at your level that drop upgrades for you",
    "profession trainer visits due",
    "rested XP banked",
    "time to the next level and to the end of the current guide",
]
# Nothing today: the auction house's line went once the gear advice priced
# what's on sale (the MCP's gear `buy_now`, the market). The slices check
# that no line here names what a registered tool computes
# (tests/slices/test_slices.py).
UNSUPPORTED_NEXT: list[str] = []


def _skills(q: Q, cf: str) -> dict[int, dict]:
    rows = _sorted(q(f"{rec(cf)} kind:=skill | fields _time, skill_id, rank, max_rank, source_id"))
    out: dict[int, dict] = {}
    for r in rows:
        sid = opt_num(r.get("skill_id"))
        if sid is not None:
            out[int(sid)] = {"rank": int(num(r.get("rank"))), "max_rank": int(num(r.get("max_rank"))),
                             "t": r.get("_time")}
    return out


def _trainer_text(ts: list[dict]) -> str:
    one = ts[0]
    at = f" ({one['x']:.1f}, {one['y']:.1f})" if one.get("x") is not None else ""
    more = f", or {len(ts) - 1} other trainer{'s' if len(ts) > 2 else ''}" if len(ts) > 1 else ""
    return f"{one['name']}, {one['zone']['name']}{at}{more}"


def next_tiers() -> dict[int, tuple[int, str, int | None, int]]:
    """{cap: (rank, name, level, skill)} of the rank each cap leads to, from
    the KB's profession.tiers; {} when the KB has no such rule (no move)."""
    r = kb.static_rule("profession.tiers")
    ts = sorted((r or {}).get("value") or [], key=lambda t: t["cap"])
    return {a["cap"]: (b["rank"], b["name"], b.get("need_level"), b.get("need_skill") or 0)
            for a, b in zip(ts, ts[1:], strict=False)}


def profession_claims(level: int | None, gear_profs: list[dict], skills: dict[int, dict],
                      header: dict | None = None, *, nearby: bool = False) -> list[dict]:
    """A profession near its cap, or trainable in the owner's current zone
    with nearby enabled: the next rank, who trains it for the
    character's side and where, what it needs (each requirement met or not)
    and what it costs, with whose price it is. The cap is the game's skill
    list (DataStore_Crafts) or the Recorder's record, else the trainer tier
    the rank sits under (wowstats.profcaps). Only the game's list says what
    the character has now: the Recorder misses a training it didn't see and
    a tier cap is a floor, so those moves say "if" and what they last saw."""
    out = []
    header = header or {}
    faction = header.get("faction")
    zone = header.get("zone") if nearby and trainers.side(faction) else None
    profs = {int(p["skill_id"]): p for p in gear_profs or [] if p.get("skill_id")}
    tiers = next_tiers()
    for sid, p in profs.items():
        rec = (skills or {}).get(sid)
        rank, cap, src = profcaps.cap_of(opt_num(p.get("rank")), rec, p)
        stale = src != "game"
        tier = tiers.get(cap)
        if not tier or level is None or (rank < cap - 5 and not zone):
            continue
        rank_no, name, need_level, need_rank = tier
        ref = trainers.rank(sid, rank_no)
        if ref and ref.get("level") is not None:
            need_level = ref["level"]
        prof = p.get("name") or trainers.PRIMARY.get(sid) or SECONDARY.get(sid) or f"skill {sid}"
        ts = trainers.for_side((ref or {}).get("trainers") or [], faction)
        level_ok, skill_ok = level >= (need_level or 0), rank >= need_rank
        local = [t for t in ts if zone and t["zone"]["name"] == zone and level_ok and skill_ok]
        if rank < cap - 5 and not local:
            continue
        cost = trainers.rank_price(sid, rank_no, ref)
        scope = PRICE_NOTE if cost else None
        needs = (f"needs level {need_level} ({'met' if level_ok else f'you are {level}'})" if need_level
                 else "needs no character level")
        where = _trainer_text(local or ts) if ts else "trainer location not in our data"
        seen = parse_t((rec or {}).get("t")) if src == "recorder" else None
        seen = seen if seen and seen.year > 2000 else None
        head = (f"Capped at {cap}: skill-ups are wasted until you train {name} {prof}." if not stale and rank >= cap
                else f"{prof} is at {rank}/{cap}. Skill-ups stop at {cap} until you train {name}." if not stale
                else f"{prof} {rank}/{cap} when Polestar Recorder last saw it ({seen:%-d %b}): if you haven't "
                     f"trained {name} since, skill-ups stop at {cap} until you do." if seen
                else f"{prof} {rank}/{cap} if you haven't trained {name} yet: skill-ups stop at {cap} until you do.")
        text = (f"{head} {where}; {needs}"
                + (f"; {_coins(cost)} ({scope})" if cost else "; price not in our data") + ".")
        money = opt_num(header.get("money_copper")) if local else None
        if local:
            text += " The trainer is in your current zone."
            if cost and money is not None:
                text += (f" You need {_coins(cost - money)} more at the base price." if money < cost
                         else " You have enough to pay the base price.")
        refresh = (f"Trained {name} already? With Altoholic installed the cap is read at each login; else it "
                   f"shows at your next {prof} skill-up.") if stale else None
        out.append(claim(text + (f" {refresh}" if refresh else ""), "#gear",
                         "the rank in wow-gear (Polestar), the cap from the game's skill list (DataStore_Crafts), "
                         "else the Recorder's skill records, else the trainer tier; ranks, gates and price: the "
                         "knowledge base's profession.tiers and profession.training_cost; trainers: "
                         "Polestar's profession guides (data/trainers-reference.json)",
                         kind="profession", title=f"Train {name} {prof}" + (", if not done yet" if stale else ""),
                         weight=3 if level_ok else 1.5, skill_id=sid, action=refresh, detail=head if stale else None,
                         **({"owner_only": True} if local else {}),
                         skill={"skill_id": sid, "name": prof, "rank": rank, "max_rank": cap, "next": name,
                                "need_level": need_level, "level_ok": level_ok, "need_skill": need_rank,
                                "skill_ok": skill_ok, "cost_copper": cost, "cost_scope": scope, "trainers": ts,
                                "may_be_stale": stale, **({"money_copper": money} if money is not None else {}),
                                "search_url": None if ts else trainers.search_url(f"{name} {prof} trainer")}))
    return out


def riding_claims(level: int | None, header: dict | None, skills: dict[int, dict], done=()) -> list[dict]:
    """Riding, from RIDING_AHEAD levels before its tier: the race's trainer,
    the level, and the price against the gold the character holds. Riding's
    entry in `skills` is wowstats.riding.merge's (the spellbook, the
    Recorder's learn and skill records): no read saw a rank. That proves
    nothing past the tier's level (the Recorder misses a training it didn't
    see), so the move then says "if not trained yet" and what was read when."""
    hd = header or {}
    rd = (skills or {}).get(RIDING_SKILL) or {}
    if level is None:
        return []
    rank = rd.get("rank") or 0
    for skill, name in ((75, "riding.apprentice"), (150, "riding.journeyman")):
        if rank >= skill:
            continue
        quest = riding.class_route(skill, hd, done)
        if not quest:
            break
        if quest["fulfilled"]:
            continue
        rule = kb.static_rule(name)
        if not rule or level < rule["value"]["level"] - RIDING_AHEAD:
            return []
        tier = rule["value"]
        title = quest["name"]
        alternative = tier["training_copper"]
        return [claim(f"{title} at level {tier['level']}. {quest['action']} "
                      f"The riding trainer is an alternative at {_coins(alternative)}.", "#gear",
                      quest["source_url"], kind="riding", title=title, weight=2.5,
                      skill={"name": "Riding", "next": title, "need_level": tier["level"],
                             "level_ok": level >= tier["level"], "quest": quest, "trainers": [],
                             "cost_copper": quest["remaining_copper"], "trainer_alternative_copper": alternative})]
    if rank:
        return []
    r = trainers.riding(hd.get("race"), hd.get("faction"))
    rule = kb.static_rule("riding.apprentice")
    if not r or not rule:
        return []
    tier = {"level": rule["value"]["level"], "price_copper": rule["value"]["training_copper"]}
    if level < tier["level"] - RIDING_AHEAD:
        return []
    cost, money = tier["price_copper"], opt_num(hd.get("money_copper"))
    t = r["trainer"]
    lv_ok = level >= tier["level"]
    # Counted as a player reads the bag: silver down, and what's left to put
    # by is the price less that, so the two always add up to the price.
    have = None if money is None else int(money) // 100 * 100
    gold = ("" if have is None else f"; you have {_coins(have)}"
            + ("" if have >= cost else f"; {_coins(cost - have)} to go"))
    # Under the tier's level it can't have been trained: no hedge needed.
    stale = lv_ok
    book = parse_t(rd["book_t"]) if rd.get("book_t") else None
    book = book if book and book.year > 2000 else None
    seen = (f"your spellbook as Altoholic last read it ({book:%-d %b}) nor in Polestar Recorder's records" if book
            else "Polestar Recorder's records")
    head = (f"No riding in {seen}: if you haven't trained Apprentice Riding yet, it's trained from level "
            f"{tier['level']}.")
    where = f"{t['name']}, {t['zone']['name']} ({t['x']:.1f}, {t['y']:.1f}); {_coins(cost)} ({PRICE_NOTE}){gold}."
    text = f"{head} {where[0].upper()}{where[1:]}" if stale else f"Riding at level {tier['level']}" + (
        "" if lv_ok else f" (you are {level})") + f": {where}"
    refresh = ("Trained it already? With Altoholic installed your spellbook is read at each login; else Polestar "
               "Recorder sees it at your next riding skill-up.") if stale else None
    return [claim(text + (f" {refresh}" if refresh else ""), "#gear",
                  "Polestar's riding reminder (QoL/Riding.lua): trainer per race; level and cost: the "
                  f"knowledge base's riding.apprentice ({rule['source_url']}, as of {rule['last_verified']}); "
                  "riding known: Altoholic's spellbook (DataStore_Spells), else Polestar Recorder's learn and "
                  "skill records",
                  kind="riding", title=f"Riding at level {tier['level']}" + (", if not trained yet" if stale else ""),
                  weight=2.5 if lv_ok else 1.8, action=refresh, detail=head if stale else None,
                  skill={"name": "Riding", "next": "Apprentice Riding", "need_level": tier["level"],
                         "level_ok": lv_ok, "cost_copper": cost, "cost_scope": PRICE_NOTE,
                         "money_copper": have, "trainers": [t], "may_be_stale": stale})]


def _coins(copper: int) -> str:
    """Every coin, with its unit: 3 gold 40 silver. The caller rounds."""
    g, rest = divmod(int(copper), 10000)
    s, c = divmod(rest, 100)
    return " ".join(x for x in (f"{g} gold" if g else "", f"{s} silver" if s else "",
                                f"{c} copper" if c else "") if x) or "0 copper"


# The slots Enchanting reaches in Forever: the equipped-item rules of its
# ENCHANT_ITEM spells (SkillLine 333 -> SpellEffect 53 -> SpellEquippedItems,
# wago.tools wowf 1.60.1.70959): boots, bracers, chest and robes, cloaks,
# gloves, necklaces (new in Forever), shields and held off-hands, weapons.
# Ranged weapons, rings, trinkets, head, legs, shoulders and waist: no
# Enchanting recipe. Character slot ids (the shipper's `slot`).
ENCHANTABLE = {2: "Neck", 5: "Chest", 8: "Feet", 9: "Wrist", 10: "Hands", 15: "Back", 16: "Main hand",
               17: "Off hand"}


def enchant_claims(items: list[dict] | None, profs: list[dict] | None) -> list[dict]:
    """Enchantable slots holding an item without an enchant. Only from a
    sheet whose links said so (enchant_id 0); an older shipper's (no
    enchant_id at all) proves nothing. Which recipes the character knows
    isn't recorded anywhere we read, and Forever's SkillLineAbility gives
    every Enchanting recipe rank 1, so no recipe is named.

    An Enchanter's own slots are the ones its skill reaches: the lowest
    skill at which a recipe for the slot can be learned
    (crafting.enchant_skill: the trainer's, or a formula's). A slot above
    its skill is said with the skill it needs, never as its to do; a slot
    with no known skill is in neither list."""
    items = [i for i in items or [] if i.get("slot") in ENCHANTABLE and i.get("item_id")]
    if not items or any(i.get("enchant_id") is None for i in items):
        return []
    bare = [i for i in items if not i.get("enchant_id")]
    if not bare:
        return []
    ench = next((p for p in profs or [] if p.get("skill_id") == 333 and p.get("rank")), None)
    names = ", ".join(f"{ENCHANTABLE[i['slot']]} ({i.get('name') or 'item ' + str(i['item_id'])})" for i in bare)
    text = f"No enchant on {len(bare)} slot{'s' if len(bare) > 1 else ''} that can take one: {names}."
    need: dict[int, int] = {}
    if ench:
        from . import crafting

        need = crafting.enchant_skill()
        mine = [ENCHANTABLE[i["slot"]] for i in bare if need.get(i["slot"], 10**6) <= ench["rank"]]
        later = [f"{ENCHANTABLE[i['slot']]} needs {need[i['slot']]}" for i in bare
                 if need.get(i["slot"], 0) > ench["rank"]]
        text += f" You're an Enchanter ({ench['rank']})."
        if mine:
            text += f" Check your recipe book for {', '.join(mine)} enchants at your skill."
        if later:
            text += f" Not yet at your skill: {', '.join(later)} at the least."
    return [claim(text, "#gear", "the worn items' enchant ids (Altoholic, ForeverDB or Syndicator), Enchanting's "
                  "slots from Forever's DB2", kind="enchant", weight=2, item_id=bare[0]["item_id"],
                  title=f"No enchant on {len(bare)} slot{'s' if len(bare) > 1 else ''} that can take one",
                  items=[{**{k: i.get(k) for k in ("item_id", "name", "quality", "slot")},
                          "slot_name": ENCHANTABLE[i["slot"]], "url": wowhead_url("item", i["item_id"]),
                          **({"enchanting_needed": need.get(i["slot"])} if ench else {})}
                         for i in bare])]


def _upgrade_claim(u: dict, s: dict, text: str, cite: str, level: int | None = None) -> dict:
    share = u.get("gain_share_pct") or 0
    src = source_ref(s, level)
    if src["blocker"]:
        text = text.rstrip(".") + f" ({src['blocker']})."
    # One already in the bags or the bank costs nothing to take: it outweighs a trip.
    return claim(text, f"#up-{u.get('slot')}", cite, kind="upgrade", title=u["name"], item_id=u["item_id"],
                 weight=(3 if share >= 10 else 2) - (0.5 if src["blocker"] else 0)
                 + (1 if s.get("kind") in HELD_WHERE else 0), item=item_ref(u), source=src)


# A dungeon is the player's choice, never the headline (owner, 2026-11-28):
# its text starts with this and it ranks under the upgrades, the professions
# and riding (whose weights are all above this one).
OPT_IN_DUNGEON = "If you like dungeons:"
DUNGEON_WEIGHT = 1.2


def _per_clear(pairs: list[tuple[dict, float | None]]) -> float:
    """The gear points one clear is expected to bring: per slot, the
    chance-weighted best of the items that can drop for it (a better one
    dropping makes a worse one moot), as wowstats.plan.estimate.expected_best."""
    by_slot: dict = defaultdict(list)
    for u, pct in pairs:
        if pct:
            # The ranking's value (wowstats.gearfit): another role's piece counts less.
            by_slot[u.get("slot")].append((u.get("value", u.get("gain")) or 0, min(100.0, pct) / 100))
    total = 0.0
    for its in by_slot.values():
        miss = 1.0
        for gain, p in sorted(its, key=lambda x: -x[0]):
            total += gain * p * miss
            miss *= 1 - p
    return total


def dungeon_claims(level: int | None, reach: list[tuple[dict, dict]], panel: dict | None = None) -> list[dict]:
    """Dungeons at the character's level that drop upgrades it could wear
    now: the two with the most to gain per clear (drop chances counted).
    Polestar's list comes first (wowstats.plan.vsguide: from a dungeon's
    floor, where players start it, to its top); one Polestar lists only from
    a later level, up to REACH_LEVELS later, comes after, saying from which
    level. Gear alone never puts a dungeon ahead of Polestar's (owner,
    2026-11-19: Scarlet Monastery's Library at 32, Polestar's from 36)."""
    from .plan import vsguide

    by: dict[str, list] = defaultdict(list)
    lv_of: dict[str, list] = {}
    start_of: dict[str, int] = {}
    for u, _ in reach:
        for s in u.get("sources") or []:
            lv = s.get("levels") or []
            if s.get("kind") != "drop" or not s.get("dungeon") or not s.get("zone") or len(lv) != 2:
                continue
            if not gearmod.action_source([s], level):
                continue
            start = vsguide.from_level(s)
            if level is not None and not start - REACH_LEVELS <= level <= lv[1]:
                continue
            by[s["zone"]].append((u, s.get("chance_pct")))
            lv_of[s["zone"]] = lv
            start_of[s["zone"]] = start

    def later(z: str) -> bool:
        return level is not None and start_of[z] > level

    def rank(kv):
        z, pairs = kv
        return (later(z), -_per_clear(pairs), -sum(u.get("value", u["gain"]) or 0 for u, _ in pairs))

    out = []
    if panel is not None:
        from .plan import dungeonview

        by_key = {dungeonview.key(z): pairs for z, pairs in by.items()}
        for b in [b for b in panel.get("dungeons", []) if b["fits_now"] and b["value"] == "high"][:2]:
            name = b["name"]
            pairs = by_key.get(dungeonview.key(name), [])
            items = {id(u): item_ref(u) for u, _ in pairs}
            why = f"{b['verdict']} with a group. {b['why'][:1].upper()}{b['why'][1:]}."
            detail = f"{OPT_IN_DUNGEON} {why}"
            out.append(claim(f"{OPT_IN_DUNGEON} {name}. {why[:1].upper()}{why[1:]}",
                             "#dungeons", "dungeon quests, gear sources and whole-trip forecast",
                             kind="dungeon", title=name, detail=detail, weight=DUNGEON_WEIGHT,
                             zone=zone_ref(name, [b["min"], b["max"]]), items=list(items.values())))
        return dungeonview.with_gain(out, panel)
    for z, pairs in sorted(by.items(), key=rank)[:2]:
        lo, hi = lv_of[z]
        us = list({id(u): u for u, _ in pairs}.values())
        n = len(us)
        block = None
        if later(z):
            go = start_of[z] > lo
            block = (f"recommended from level {lo}" + (f", players usually go from {start_of[z]}" if go else "")
                     if lo > level else f"players usually go from level {start_of[z]}")
        out.append(claim(f"{OPT_IN_DUNGEON} {z} (levels {lo}-{hi}) drops {n} upgrade{'s' if n > 1 else ''} for you ("
                         + ", ".join(f"{u['name']} ({gearmod.gain_words(u)})" for u in us[:3]) + ")"
                         + (f"; {block}" if block else "") + ".",
                         "#advice", "gear advice drop sources", kind="dungeon", title=z,
                         weight=DUNGEON_WEIGHT, detail=f"{OPT_IN_DUNGEON} it drops upgrades for you.",
                         zone=zone_ref(z, lv_of[z]), items=[item_ref(u) for u in us], blocker=block))
    return out


# A purchase this small (a share of what riding still costs) never delays
# riding in a way worth a word.
RIDING_SPARE_SHARE = 0.05


def _price(u: dict, s: dict) -> int:
    """The gold an upgrade costs: the auction price of the item and of the
    other hand of its setup; 0 for what is held, a quest's or a drop."""
    w = u.get("with") or {}
    other = next(iter(w.get("sources") or []), {}) if w.get("kind") == "get" else {}
    return sum(int(x.get("price_copper") or 0) for x in (s, other) if x.get("kind") in ("ah", "vendor"))


def _purchase_moves(picks: list[tuple[dict, dict]], advice: dict | None, header: dict, riding: list[dict],
                    level: int | None, show: int = 3) -> list[dict]:
    """The upgrade moves, in the order that pays: what costs no gold first
    (held, then by points), then the purchases by points per gold. While
    riding's price is still to be put by, a purchase over RIDING_SPARE_SHARE
    of it that leaves less than riding costs goes after the others, ranks
    under the riding move, and says what it does to riding."""
    money = opt_num(header.get("money_copper"))
    goal = next((m["skill"] for m in riding if (m.get("skill") or {}).get("cost_copper")), None)
    need = goal["cost_copper"] if goal else 0
    have = None if money is None else int(money) // 100 * 100  # as the riding move counts it

    def delays(price: int) -> bool:
        return bool(need and have is not None and price > need * RIDING_SPARE_SHARE and have - price < need)

    def order(us):
        u, s = us
        price = _price(u, s)
        gain = u.get("gain") or 0
        return (delays(price), gearmod.action_order(u), price > 0, s.get("kind") not in HELD_WHERE,
                -(gain / price if price else gain))

    out: list[dict] = []
    for u, s in sorted(picks, key=order)[:show]:
        text = _pick_text(u, s) + _bis_text(advice, u)
        price = _price(u, s)
        late = delays(price)
        if late and have < need:
            share = round(price / have * 100) if have else None
            uses = f"uses {share}% of your gold" if share and share <= 100 else "costs more than the gold you have"
            text = f"{text.rstrip('.')}. It {uses}; riding is {_coins(need - have)} away."
        elif late:
            text = f"{text.rstrip('.')}. It leaves you {_coins(need - (have - price))} short of riding."
        c = _upgrade_claim(u, s, text, "gear advice: our levelling weights below 60, "
                           "PvE or PvP weights at 60 (see `score_source`)", level)
        # Strictly in the order shown; one that delays riding under riding's move.
        caps = [out[-1]["weight"] - 0.01] if out else []
        if late and riding:
            caps.append(riding[0]["weight"] - 0.01)
        c["weight"] = min([c["weight"], *caps])
        out.append(c)
    return out


def next_moves(level: int | None, advice: dict | None, header: dict, track: dict, follow: dict,
               gear_profs: list[dict], skills: dict[int, dict], *, done=(), dungeon_panel=None) -> dict:
    """Besides following Polestar: what pays now."""
    reach = in_reach(advice, level, dungeon_panel=dungeon_panel)
    riding = riding_claims(level, header, skills, done)
    # The best for each slot: two pairs of trousers for the same legs are one
    # move, not two.
    # Held ones first: equipping one is a move that costs nothing.
    best: dict = {}
    for u, s in sorted(reach, key=lambda us: us[1].get("kind") not in HELD_WHERE):
        best.setdefault(u.get("slot"), (u, s))
    moves = _purchase_moves(list(best.values()), advice, header, riding, level)
    moves += profession_claims(level, gear_profs, skills, header, nearby=True)
    moves += riding
    moves += dungeon_claims(level, reach, dungeon_panel)
    rested = opt_num(header.get("rested_xp"))
    if rested:
        of = f" ({rested / header['xp_max']:.2f} of level {level})" if header.get("xp_max") else ""
        moves.append(claim(f"{_n(rested)} rested XP banked{of}: kills give double XP until it's spent.", "#levels",
                           "the recorder's XP record", kind="rested"))
    if track.get("eta_s"):
        moves.append(claim(f"Level {(level or 0) + 1} in about {dur(track['eta_s'])} at your pace.", "#levels",
                           "XP left / XP an hour", kind="eta"))
    return {"moves": moves, "checks": IMPLEMENTED_NEXT, "not_possible_yet": UNSUPPORTED_NEXT}


def death_steps(c: dict, crowd: int, level: int | None) -> tuple[list[str], list[str], int | None]:
    """What a group of deaths had in common and what to change, from counts
    only (no creature is named: /zogzog/ shows the zone's): creatures
    LEVEL_GAP+ levels above (come back at the highest one's level, while the
    character is under it), more than one attacker in most fights (pull one
    at a time). `c`: the group's death_counts; `crowd`: how many of its
    fights had several attackers (the fight before each death, deaths()).
    ([why], [next steps], come-back level)."""
    back = c["back"] if c["above"] else None
    why, todo = [], []
    if c["above"]:
        why.append(f"{c['above']} to creatures {LEVEL_GAP}+ levels above you (up to {c['gap']} above)")
        if back and (level is None or level < back):
            todo.append(f"come back at level {back}" + (f" (you are {level})" if level else ""))
    if crowd and crowd * 2 >= c["n"]:
        why.append(f"{crowd} with more than one attacker")
        todo.append("pull one at a time")
    return why, todo, back


def crowded(ds: list[dict]) -> int:
    """Deaths whose fight had more than one attacker (the unit records
    before each death: no metric holds them)."""
    return sum(1 for d in ds if (d.get("attackers") or 0) >= 2)


def deaths_zone_claim(zone: str, ds: list[dict], level: int | None, ask: Ask) -> dict | None:
    """Deaths that pile up in one zone, with what they had in common and
    what to change (death_steps). None when there is nothing to change any
    more (the character outgrew the zone and no fight was against several):
    a death count with nothing to do is not a move. The counts are the
    layer's; `ds` are the zone's deaths with their fights."""
    here = {"dimension": "zone", "op": "=", "value": zone}
    c = death_counts(ask, here)
    n, crowd = c["n"], crowded(ds)
    lvls = sorted(int(r["level"]) for r in ask(metrics=["deaths"], group_by=["level"], where=[DEATH, here])
                  if r["level"])
    why, todo, back = death_steps(c, crowd, level)
    if not todo:
        return None
    at = (f" at level {min(lvls)}" + (f"-{max(lvls)}" if max(lvls) != min(lvls) else "")) if lvls else ""
    text = f"{n} deaths in {zone}{at}: {'; '.join(why)}. Next time: {' and '.join(todo)}."
    return claim(text, "#deaths", "death records by zone, the likely killer's level and the attackers in the "
                                  "fight (counts only)", kind="deaths_zone", title=f"{n} deaths in {zone}",
                 detail=f"{'; '.join(why).capitalize()}.", action=" and ".join(todo).capitalize() + ".",
                 weight=1 + n / 3, zone=zone_ref(zone),
                 last_level=max(lvls) if lvls else None,
                 deaths={"n": n, "levels": [min(lvls), max(lvls)] if lvls else None,
                         "above": c["above"], "crowd": crowd, "come_back_at": back})


def sanity_check(level: int | None, ds: list[dict], follow: dict, track: dict, advice: dict | None,
                 gear_profs: list[dict], skills: dict[int, dict], talents: list[dict] | None,
                 gear_items: list[dict] | None = None, header: dict | None = None, *, ask: Ask,
                 dungeon_panel=None) -> dict:
    """What looks like a mistake in the recorded play, worst first. The
    death counts are the semantic layer's (`ask`, death_clusters)."""
    found = []
    for c in death_clusters(ask, ds):
        if c["by"] == "zone":
            z = deaths_zone_claim(c["zone"], [d for d in ds if d.get("zone") == c["zone"]], level, ask)
            if z:
                found.append(z)
        elif c["by"] in ("boss", "pack"):
            zone = c["zone"]
            boss = c.get("boss")
            subject = boss or f"trash packs in {zone}"
            action = f"Pull fewer at a time in {zone}."
            cite = "the combat log and the dungeon's encounter list"
            if boss:
                docs = kb.shared().search(boss, limit=1)
                doc = docs[0] if docs else {}
                snippet = (doc.get("snippet") or "").replace("[", "").replace("]", "")
                if boss.casefold() in snippet.casefold() and doc.get("url"):
                    action = f"{boss}: {snippet}"
                    cite = f"{cite}; {doc['title']} ({doc['url']})"
                else:
                    action = f"No mechanic in the knowledge base for {boss}."
            found.append(claim(f"{c['n']} deaths fighting {subject}. {action}", "#deaths", cite,
                               kind=f"deaths_{c['by']}", title=f"{c['n']} deaths fighting {subject}",
                               weight=1.5 + c["n"] / 3, action=action))
        elif c["by"] == "creature":
            mine = [d for d in ds if (d.get("killer") or {}).get("npc_id") == c["npc_id"]]
            why, todo, _ = death_steps(death_counts(ask, {"dimension": "npc_id", "op": "=", "value": c["npc_id"]}),
                                       crowded(mine), level)
            found.append(claim(f"{c['n']} deaths to {c['name']} in {c.get('zone') or '?'} (likely killer)"
                               + (f": next time, {' and '.join(todo)}." if todo else "."),
                               "#deaths", "death records + the fight before each", kind="deaths_creature",
                               title=f"{c['n']} deaths to {c['name']}", weight=1.5 + c["n"] / 3,
                               last_level=max((d["level"] for d in mine if d.get("level")), default=None),
                               detail=f"{'; '.join(why).capitalize()}." if why else None,
                               action=" and ".join(todo).capitalize() + "." if todo else None))
        else:
            deaths = f"{c['n']} death{'s' if c['n'] > 1 else ''}"
            high = [d for d in ds if (d.get("level_gap") or 0) >= LEVEL_GAP]
            _, todo, _ = death_steps(death_counts(ask), crowded(high), level)
            todo = [x for x in todo if x.startswith("come back")]
            found.append(claim(f"{deaths} to creatures {LEVEL_GAP}+ levels above you (up to {c['gap']})"
                               + (f": {todo[0]} for that zone." if todo else "."),
                               "#deaths", "likely killer's level vs yours", kind="deaths_level_gap",
                               title=f"{deaths} to creatures {LEVEL_GAP}+ levels above you",
                               weight=1.5 + c["n"] / 3,
                               last_level=max((d["level"] for d in high if d.get("level")), default=None),
                               action=f"Check a creature's level before you pull; {todo[0]}." if todo else None))
    for c in (follow.get("claims") or [])[1:]:
        found.append({**c, "weight": 2})
    if follow.get("skipped", 0) + follow.get("jumped", 0) >= 10 and follow.get("claims"):
        found.append({**follow["claims"][0], "weight": 1})
    big = [(u, s) for u, s in in_reach(advice, level, dungeon_panel=dungeon_panel)
           if (u.get("gain_share_pct") or 0) >= 10]
    if big:
        u, s = big[0]
        found.append(_upgrade_claim(u, s, f"You could wear {u['name']} now: {gearmod.gain_words(u)} "
                                          f"({_where(s)}).",
                                    "gear advice", level))
    found += profession_claims(level, gear_profs, skills, header)
    if talents and level and level >= 10:
        spent = sum(int(t.get("points") or 0) for t in talents)
        if spent < level - 9:
            n = level - 9 - spent
            found.append(claim(f"{n} talent point{'s' if n > 1 else ''} unspent: spend {'them' if n > 1 else 'it'} "
                               f"in the talent pane (N), anywhere.",
                               "#talents",
                               "the newest whole talent build (ForeverDB, WoWSims Exporter, then Battle.net)",
                               kind="talents", title=f"{n} talent point{'s' if n > 1 else ''} unspent", weight=4))
    found += enchant_claims(gear_items, gear_profs)
    if (track.get("own_ratio") or 0) >= 1.5:
        found.append({**track["claims"][1 if track.get("route_ratio") is not None else 0], "weight": 1})
    mark_past(found, level)
    found.sort(key=lambda c: -c.get("weight", 0))
    return {"findings": found, "checks": IMPLEMENTED_SANITY, "not_possible_yet": UNSUPPORTED_SANITY}


# What the Overview leaves to its tiles (the ETA, rested XP, guide steps in
# order) rather than repeating as a move, and what it leaves out for having
# nothing to do about it (a slow level against the character's own pace:
# the MCP's sanity check keeps it).
TILE_KINDS = frozenset({"eta", "rested", "guide_steps"})
NO_ACTION = frozenset({"slow_level"})
DEATH_KINDS = frozenset({"deaths_zone", "deaths_creature", "deaths_level_gap"})
# Deaths whose newest is this many levels back are past (sanity_check sets
# `past`): the MCP's sanity check keeps them, the moves leave them out, as
# the analysis does with findings about levels already left.
PAST_LEVELS = 5


def mark_past(claims: list[dict], level: int | None) -> None:
    """A death claim whose newest death is PAST_LEVELS or more levels back
    gets `past` (its when, in words): an observation, no move. A claim
    without a level is never past."""
    for c in claims:
        if c.get("kind") in DEATH_KINDS and level and c.get("last_level") is not None \
                and c["last_level"] <= level - PAST_LEVELS:
            c["past"] = f"About level {c['last_level']}, {level - c['last_level']} levels ago."


def merge_deaths(cs: list[dict]) -> list[dict]:
    """Death moves of one kind giving the same advice, as one move: the
    counts added, the places named in one title ("4 deaths in A and B")."""
    out, by = [], {}
    for c in cs:
        k = (c.get("kind"), c.get("action"))
        if c.get("kind") not in DEATH_KINDS or k not in by:
            out.append(c)
            if c.get("kind") in DEATH_KINDS:
                by[k] = len(out) - 1
            continue
        first = out[by[k]]
        n1 = (first.get("deaths") or {}).get("n") or _lead_n(first.get("title"))
        n2 = (c.get("deaths") or {}).get("n") or _lead_n(c.get("title"))
        if n1 is None or n2 is None:
            out.append(c)
            continue
        tail = lambda t: re.sub(r"^\d+ deaths? ", "", t or "")  # noqa: E731
        places = [*(first.get("merged") or [tail(first.get("title"))]), tail(c.get("title"))]
        n = n1 + n2
        head = {p.split(" ", 1)[0] for p in places}
        names = [p.split(" ", 1)[1] for p in places] if len(head) == 1 and all(" " in p for p in places) else places
        said = " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]
        said = f"{head.pop()} {said}" if names is not places else said
        out[by[k]] = {**first, "merged": places, "title": f"{n} deaths {said}", "zone": None,
            "deaths": {**(first.get("deaths") or {}), "n": n}}
    return out


def _lead_n(title: str | None) -> int | None:
    m = re.match(r"(\d+) deaths?", title or "")
    return int(m.group(1)) if m else None


def _coins_short(copper: int) -> str:
    """26g 92s: the Gold card's own wording (plan.estimate.fgold, the mount
    goal's "to go"), so a move's figure and the card print one string for
    one quantity (review of #467: "17g 69s" against "17g 68s")."""
    from wowstats.plan.estimate import fgold

    return fgold(copper)


def move_figure(c: dict) -> dict | None:
    """The one number an Overview move leads with: {value, label}, both
    words the page prints as they are (owner, 1 Dec 2026: each thing to do
    backed by ONE number). None when the move has no number worth leading
    with (the page shows its title alone)."""
    k = c.get("kind")
    if k == "upgrade" and c.get("item"):
        it = c["item"]
        slot = gearmod.slot_words(it)
        if it.get("bis_pct") is not None:
            return {"value": gearmod.share_words(it), "label": f"of best in slot on your {slot}"}
        if it.get("gain"):
            return {"value": f"+{round(it['gain'], 1)}", "label": f"points on your {slot}"}
    if k in ("riding", "profession"):
        sk = c.get("skill") or {}
        cost, have = sk.get("cost_copper"), sk.get("money_copper")
        if cost and have is not None and have < cost:
            return {"value": _coins_short(cost - have), "label": f"still to save of {_coins_short(cost)}"}
        if cost:
            return {"value": _coins_short(cost),
                    "label": "to train" + (", in your bags" if have and have >= cost else "")}
        if sk.get("need_level") and not sk.get("level_ok"):
            return {"value": f"level {sk['need_level']}", "label": "to train it"}
    if k in DEATH_KINDS:
        n = (c.get("deaths") or {}).get("n")
        m = re.match(r"(\d+) deaths?", c.get("title") or "")
        n = n if n is not None else int(m.group(1)) if m else None
        if n is not None:
            return {"value": str(n), "label": "deaths" if n != 1 else "death"}
    if k == "dungeon":
        xp = (c.get("gain") or {}).get("xp")
        if xp:
            return {"value": f"{round(xp / 1000, 1):g}k XP", "label": "one run, quests in"}
        if c.get("items"):
            n = len(c["items"])
            return {"value": str(n), "label": "upgrades drop there" if n != 1 else "upgrade drops there"}
    if k == "talents":
        m = re.match(r"(\d+) talent point", c.get("title") or "")
        if m:
            return {"value": m.group(1), "label": "points to spend"}
    if k == "slow_steps" and c.get("over_s"):
        return {"value": dur(c["over_s"]), "label": "over plan on slow guide steps"}
    if k == "enchant" and c.get("items"):
        n = len(c["items"])
        return {"value": str(n), "label": "slots to enchant" if n != 1 else "slot to enchant"}
    return None


def overview_moves(nm: dict, sc: dict) -> list[dict]:
    """The Overview's one list: the next moves and the sanity check's
    findings together, each thing once, heaviest first, and the first of
    each kind ahead of a second of any kind, so the few lines on show
    differ (an upgrade, a profession, riding) rather than repeat. A dungeon
    is optional (OPT_IN_DUNGEON): it comes after everything else.

    One item, one move: an upgrade that a listed dungeon's move already
    names (its items carry the slot and the gain) goes into that move."""
    allc = [*nm.get("moves", []), *sc.get("findings", [])]
    in_dungeon = {i.get("item_id") for c in allc if c.get("kind") == "dungeon" for i in c.get("items") or []}
    kept = [c for c in allc
            if not (c.get("kind") == "upgrade" and c.get("item_id") in in_dungeon
                    and (c.get("source") or {}).get("kind") == "drop")]
    seen, ranked = set(), []
    for c in sorted(kept, key=lambda c: -c.get("weight", 1)):
        k = c.get("kind")
        key = (k, c.get("item_id"), c.get("skill_id"), (c.get("zone") or {}).get("name"))
        # A death line with nothing left to change (outgrown) stays in the
        # sanity check (the MCP) and out of the moves.
        if not k or k in TILE_KINDS or k in NO_ACTION or key in seen \
                or (k in DEATH_KINDS and (not c.get("action") or c.get("past"))):
            continue
        seen.add(key)
        ranked.append(c)
    ranked = merge_deaths(ranked)
    kinds: set = set()
    first, rest = [], []
    for c in ranked:
        (rest if c["kind"] in kinds else first).append(c)
        kinds.add(c["kind"])
    out = [{**c, "figure": move_figure(c)} for c in first + rest]
    return [c for c in out if c["kind"] != "dungeon"] + [c for c in out if c["kind"] == "dungeon"]


# ----------------------------------------------------------------- timeline

LEVELING = re.compile(r"/\d+-\d+/")
TIMELINE_KINDS = ("level", "session", "dungeon", "death", "gear", "profession", "guide")


def timeline(data: dict, ds: list[dict], runs: list[dict], sess: list[dict], gear_rows: list[dict],
             skill_rows: list[dict], steps_rows: list[dict], ref=None) -> list[dict]:
    ev = []
    for p in data.get("climb") or []:
        ev.append({"t": p["t"], "type": "level", "text": f"Level {p['level']}", "link": "#levels"})
    for s in sess:
        ev.append({"t": s["start"], "type": "session", "text": f"Session, {dur(s['seconds'])}",
                   "seconds": s["seconds"], "link": "#timeline"})
    first = min((s["start"] for s in sess), default=None)
    if first is not None and any(p["t"] < first for p in data.get("climb") or []):
        # The Recorder switched on after some play: one marker where its
        # detail starts; the levels and dungeons before it stay.
        ev.append({"t": first, "type": "session", "text": "Recorder on: zones, quests and deaths from here",
                   "marker": "tracking", "link": "#timeline"})
    for r in runs:
        ev.append({"t": r["t"], "type": "dungeon", "text": f"{r['name']} at level {r['level']}, "
                   f"{dur(r['seconds'])}" + (f", {r['bosses']} bosses" if r.get("bosses") else ""),
                   "link": "#dungeons"})
    for d in ds:
        k = d.get("killer")
        ev.append({"t": d["t"], "type": "death", "text": f"Died in {d.get('zone') or '?'}"
                   + (f", likely to {k['name']}" if k else ""), "link": "#deaths"})
    prev = None
    prev_ench: dict = {}
    for g in sorted(gear_rows, key=lambda r: parse_t(r.get("_time"))):
        items = {str(i.get("slot")): i.get("item_id") for i in g.get("items") or []}
        if prev is not None:
            changed = [i for i in g.get("items") or [] if prev.get(str(i.get("slot"))) != i.get("item_id")]
            if changed:
                ev.append({"t": g["_time"], "type": "gear", "text": "Put on " + ", ".join(
                    i.get("name") or str(i.get("item_id")) for i in changed[:4]), "link": "#advice"})
        # An enchant added or changed on the same item: only between two
        # sheets that both carry enchant ids (shipper 0.2.2 on).
        for i in g.get("items") or []:
            key, e = (i.get("slot"), i.get("item_id")), i.get("enchant_id")
            before = prev_ench.get(key, "unseen")
            if e and before not in ("unseen", None) and before != e:
                ev.append({"t": g["_time"], "type": "gear", "link": "#gear",
                           "text": f"Enchanted {i.get('name') or i.get('item_id')}"
                                   + (f": {i['enchant']}" if i.get("enchant") else "")})
            prev_ench[key] = e
        prev = items
    last: dict = {}
    for r in skill_rows:
        sid, rank = opt_num(r.get("skill_id")), int(num(r.get("rank")))
        if sid not in trainers.PRIMARY and sid not in SECONDARY:
            continue
        name = trainers.PRIMARY.get(sid) or SECONDARY.get(sid)
        if sid in last and rank // 25 > last[sid] // 25:
            ev.append({"t": r["_time"], "type": "profession", "text": f"{name} {rank}", "link": "#advice"})
        last[sid] = rank
    started = set()
    for r in steps_rows:
        # Leveling guides only (their id holds the level band); the
        # profession and lookup guides come and go within a minute.
        g = r.get("guide") or ""
        if LEVELING.search(g) and g not in started:
            started.add(g)
            ev.append({"t": r["_time"], "type": "guide", "text": f"Started {guide_title(g, ref)}", "link": "#guide"})
    ev.sort(key=lambda e: parse_t(e["t"]), reverse=True)
    return ev


# ---------------------------------------------------------- level snapshots


def windows(data: dict) -> dict[int, tuple[datetime | None, datetime | None]]:
    """Each level's span of calendar time, from one ding to the next."""
    climb = [(p["level"], parse_t(p["t"])) for p in data.get("climb") or []]
    out = {}
    for i, (lv, t) in enumerate(climb):
        out[lv] = (t, climb[i + 1][1] if i + 1 < len(climb) else None)
    for lv in data.get("levels") or []:
        if lv["level"] not in out and lv.get("at"):
            end = parse_t(lv["at"])
            out[lv["level"]] = (end - timedelta(seconds=lv["seconds"]), end)
    return out


ITEM_RE = re.compile(r"(\d+):(\d+)")


def snapshot_as_of(end: datetime | None) -> datetime:
    """Last representable moment in a finished level, or now for the level in play."""
    return end - timedelta.resolution if end else datetime.now(UTC)


def snapshot_gear(span: tuple, gear_rows: list[dict]) -> dict | None:
    """The wow-gear event in force at the end of a level's window `span`,
    None when none was sent within two days before it began."""
    t0, t1 = span
    # The next ding and anything captured with it belong to the next level.
    worn = gear_rows[:tb.at_or_before([parse_t(g.get("_time")) for g in gear_rows], snapshot_as_of(t1)) + 1]
    if worn and t0 and parse_t(worn[-1].get("_time")) >= t0 - timedelta(days=2):
        return worn[-1]
    return None


def snapshot(level: int, data: dict, span: tuple, gear_rows: list[dict], q: Q, cf: str, ref, who: dict,
             ds: list[dict]) -> dict:
    """The character at `level`: its gear then (the wow-gear event in force
    at the level's end, else partial: what the recorder saw it loot), time,
    zones, quests, deaths and the route's plan for that level."""
    t0, t1 = span
    lv = next((x for x in data.get("levels") or [] if x["level"] == level), None)
    out: dict = {"level": level, "from": iso(t0) if t0 else None, "to": iso(t1) if t1 else None,
                 "seconds": lv["seconds"] if lv else None, "partial_time": bool(lv and lv["partial"])}
    hd = data.get("header") or {}
    if lv is None and t1 is None and hd.get("level") == level and hd.get("time_in_level_s"):
        out.update(seconds=hd["time_in_level_s"], so_far=True)  # the level in play, from the Recorder
    end = snapshot_as_of(t1)
    g = snapshot_gear(span, gear_rows)
    if g is not None:
        out.update(gear=g, gear_partial=False, gear_at=g.get("_time"))
    else:
        out.update(gear=None, gear_partial=True)
    if t0:
        rng = f"_time:[{iso_us(t0)}, {iso_us(t1)})" if t1 else f"_time:[{iso_us(t0)}, {iso_us(end)}]"
        stats = q(f"{rec(cf)} kind:in(turnin, kill, loot) {rng} | stats by (kind) count_uniq(source_id) as n")
        out["counts"] = {r.get("kind"): int(num(r.get("n"))) for r in stats}
        # A landing at the ending ding closes a flight. Keep the closing
        # records for duration, then leave the new level's visits to that level.
        duration_rng = f"_time:[{iso_us(t0)}, {iso_us(t1)}]" if t1 else rng
        visits = zone_time(q(f"{rec(cf)} {duration_rng} {ZONE_RECORDS}"),
                           split_sessions(q(f"{rec(cf)} {duration_rng} {SESSION_BUCKETS}")))
        if t1:
            visits = [v for v in visits if parse_t(v["_time"]) < t1]
        out["zones"] = [{"zone": z["zone"], "secs": z["secs"]} for z in zone_totals(visits)][:6]
        if out["gear_partial"]:
            loot = q(f"{rec(cf)} kind:in(loot, turnin) {rng} | fields _time, items, item")
            got = set()
            for r in loot:
                got |= {int(m.group(1)) for m in ITEM_RE.finditer(r.get("items") or "")}
                if r.get("item"):
                    got.add(int(num(r["item"])))
            out["looted_item_ids"] = sorted(got)
        # The Recorder counts deaths: with nothing of it in the level, the
        # count is unknown (None), never 0.
        # The level is [its ding, the next ding): a death on the ding's own
        # second is the new level's, as level_at and the page's by_level say.
        died = [d for d in ds if tb.within(parse_t(d["t"]), t0, t1)]
        out["deaths"] = died if died or stats or out["zones"] else None
    if lv:
        # Polestar's completed split can distinguish the kill that earned the
        # ding from another record at the same timestamp. Use the same count
        # as the climb; without a split field, keep the Recorder's count.
        split = {k: int(lv[f]) for k, f in (("turnin", "quests"), ("kill", "kills")) if lv.get(f) is not None}
        if split:
            counts = out.setdefault("counts", {})
            if t0 and counts.get("loot") and not lv["partial"] and not q(
                    f"{rec(cf)} _time:[2000-01-01T00:00:00Z, {iso_us(t0)}] | limit 1"):
                counts.pop("loot")  # the Recorder only saw part of the level
            counts.update(split)
    if ref and ref.available:
        r = ref.level(level, who.get("faction"), who.get("class"))
        out["route_s"] = r.get("expected_s") if r else None
    return out


def lq_char(c: str) -> str:
    return f"char:={lq(c)}"
