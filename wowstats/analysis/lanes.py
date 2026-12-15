"""The play analysis' lanes: ten questions a player asks about their play,
each answered with facts measured here, in code, before a model reads them.

Owner, 2026-12-01: "what i did in the past was to have one smaller prompt
for each lane and then aggregate them". A lane is one question (kill speed,
pulls, deaths, gear...), its facts (measured, with their sample, basis and
what they can't see) and nothing else; the model reads one lane at a time,
judges what it means and cites the facts by id, so it never types a
measured number. A number it derives shows its formula (decision 3,
docs/design/coaching.md): a finding's query computes it, and the synthesis'
plan (wowstats.analysis.synthesis) takes a prescription's `derived` formulas
over its computed items and computes them in code. The last step (the
synthesis) reads every lane's kept findings, distilled, and connects them.

A fact is {id, about, columns, rows, units, n, source, basis, cannot_see,
query} or {id, about, unknown: why}. Its rows are what a finding's
placeholders read ({col}, {rows[1].col}); `query` is the query_metric call
behind it when there is one, for the model to cut further. A fact that
carries a caveat (a drop's sample and the chance of nothing, what blocks a
source) has it in a `caveat` column: every finding on that row says it
(verify.fact_check adds it), so a model can't leave it out.

`pack` computes every lane once per run, from the character's prepared data
only (the semantic layer, the play profile, the gear advice the prep holds):
nothing from Battle.net. A lane whose computation fails is one error line
with its reason; the others stand. Kill speed goes first (owner, 2026-12-02);
the other lanes go in order of the time at stake for this player (`stake_s`:
the seconds the lane's subject took), the lanes with no time measure keeping
their place in LANES.
"""

from __future__ import annotations

import json

ROWS = 10  # rows a fact shows; its query has the rest

LANES = (
    ("kill_speed", "Kill speed",
     "How fast does the character kill, like for like: by level and around each dated change (gear, spells, "
     "talents), with the mix of fights beside every speed?"),
    ("pulls", "Pulls and fights",
     "How do fights follow each other: chains of pulls and why they end, area pulls, pull size, the time between "
     "pulls?"),
    ("deaths", "Deaths and risk",
     "Where and how does the character die, against which pulls and mob levels, and what do deaths cost?"),
    ("gear", "Gear",
     "Which worn items do least for the spec, and which upgrades are in reach, at what cost and odds?"),
    ("talents", "Talents and spec",
     "What spec is the character playing, what changed (talents, spells) and when?"),
    ("route", "Route pace and guide steps",
     "Which levels took longest against the route's plan, and where did the guide's steps go over or get skipped?"),
    ("zones", "Zones and travel",
     "Which zones pay, where does the time go, and how much of it is flight paths and rides?"),
    ("dungeons", "Dungeons against questing",
     "Do dungeon trips pay more XP an hour than questing at the same level, travel included?"),
    ("sessions", "Sessions, idle time and rested XP",
     "How long are sessions, at what hours, how much is away from the keyboard, and is rested XP used?"),
    ("gold", "Gold, training and professions",
     "Where does gold come from and go, what training is due, how far is riding, where do professions stand?"),
)
LANE_IDS = tuple(lane[0] for lane in LANES)


def _r(v):
    if isinstance(v, float):
        return int(v) if v.is_integer() else round(v, 2)
    return v


def fact(fid: str, about: str, rows: list[dict], units: dict | None = None, *, n=None, n_of: str | None = None,
         source: str | None = None, basis: str | None = None, cannot_see: str | None = None,
         query: dict | None = None, empty: str = "nothing on record", reads=()) -> dict:
    """A fact from rows (dicts, one shape). No row: unknown with `empty`.
    `reads`: the tables or views its rows came from (the judge's
    history_read): a finding citing it reads play history."""
    if not rows:
        return unknown(fid, about, empty)
    cols = list(dict.fromkeys(k for r in rows for k in r))  # one shape: a key a row lacks is None there
    rows = [{c: _r(r.get(c)) for c in cols} for r in rows]
    out = {"id": fid, "about": about, "columns": cols, "rows": rows[:ROWS],
           "units": {c: u for c, u in (units or {}).items() if c in cols and u}, "reads": sorted(reads)}
    if len(rows) > ROWS:
        out["more_rows"] = len(rows) - ROWS
    for k, v in (("n", n), ("n_of", n_of), ("source", source), ("basis", basis), ("cannot_see", cannot_see),
                 ("query", query)):
        if v is not None:
            out[k] = v
    return out


def unknown(fid: str, about: str, why: str) -> dict:
    return {"id": fid, "about": about, "unknown": why}


def _units(names, catalogue: dict) -> dict:
    return {n: catalogue.get(n) for n in names}


class _Ask:
    """query_metric's compiler and runner over the character's copy, the
    rows as dicts, and each metric's unit."""

    def read(self) -> set:
        return set(getattr(self.ro, "last_read", ()) or ())

    def __init__(self, layer, ro):
        from wowstats.analysis import semantic

        self.layer, self.ro = layer, ro
        self.unit = {m["name"]: m.get("unit") for m in semantic.catalogue()["metrics"]}

    def __call__(self, **q) -> list[dict]:
        from wowstats.analysis import semantic

        got = semantic.run(self.layer, self.ro, {"limit": semantic.MAX_LIMIT, **q})
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    def fact(self, fid: str, about: str, q: dict, *, keep=None, sort=None, extra_units: dict | None = None,
             **kw) -> dict:
        rows = self(**q)
        kw.setdefault("reads", self.read())
        if keep:
            rows = [r for r in rows if keep(r)]
        if sort:
            rows.sort(key=sort)
        units = {**_units(q.get("metrics") or [], self.unit), **(extra_units or {})}
        return fact(fid, about, rows, units, query=q, **kw)


# ---------------------------------------------------------------- the lanes


def _kill_speed(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    from wowstats import fightmix
    from wowstats.mcp import playstyle

    k = playstyle._kill_speed(ctx["metrics"])
    reads = ask.read()
    facts = []
    if "unknown" in k:
        facts.append(unknown("kill_speed.by_level", "kill speed from the combat log's fights", k["unknown"]))
        rec = ask.fact("kill_speed.recorder", "the Recorder's seconds in combat per paid kill, by level: no mix of "
                       "pulls, so a change between levels may be the mix", {
                           "metrics": ["kill_speed_combat_s", "kill_speed_paid_kills", "kill_speed_combat_seconds"],
                           "group_by": ["level"], "order_by": ["-level"]},
                       keep=lambda r: r.get("kill_speed_paid_kills"), source="Recorder",
                       basis="combat spans over paid kill records", cannot_see="the mix of pulls (level gap, "
                       "creatures a pull, elites, grouped)", empty="no paid kill recorded")
        facts.append(rec)
        stake = sum(r.get("kill_speed_combat_seconds") or 0 for r in rec.get("rows") or []) or None
        return facts, stake, "seconds in combat"

    def lfl(x: dict | None, mix: dict, fights) -> dict:
        x = x or {}
        # The row says its fights already: the mix line doesn't say them again.
        line = playstyle._mix_line({**mix, "n": None} if mix.get("n") == fights else mix)
        used = x.get("fights_used") or [None, None]
        return {"index": x.get("index"), "index_says": x.get("word"), "dps_index": x.get("dps_index"),
                "fights_used_before": used[0], "fights_used_after": used[1],
                # Said with every finding on the row, in the player's words: a kill speed is never read
                # bare. The whole mix stays in `mix`, for the model.
                "caveat": said(x, used, mix), "mix": line}

    def said(x: dict, used: list, mix: dict) -> str:
        if x.get("index") is not None:
            pct = round(abs(x["index"] - 1) * 100)
            head = (f"like for like, {pct}% {x.get('word') or ('slower' if x['index'] > 1 else 'faster')}"
                    if pct else "like for like, the same speed") + f" (over {used[0]} and {used[1]} similar fights)"
        else:
            head = "no like-for-like comparison: too few similar fights on both sides" if x else \
                "no level before it to compare with"
        gap, per = mix.get("level_gap"), mix.get("pull_creatures")
        parts = [head, f"creatures {gap:+} levels on average" if isinstance(gap, int | float) else None,
                 f"{per} creatures a pull" if per is not None else None]
        return "; ".join(p for p in parts if p)

    lv_rows = [{"level": lv["level"], "against_level": lv["against"], "fights": lv["fights"], "kills": lv["kills"],
                "s_per_kill": lv["s_per_kill"], "dps": lv["dps"],
                "level_gap": lv["mix"].get("level_gap"), **lfl(lv["like_for_like"], lv["mix"], lv["fights"])}
               for lv in reversed(k["by_level"])]
    units = {"s_per_kill": "seconds", "dps": "damage/second", "level_gap": "levels", "creature_hp": "health",
             "fights": "fights", "kills": "kills", "index": "index", "dps_index": "index",
             "fights_used_before": "fights", "fights_used_after": "fights"}
    how = ("all fights kept; index: seconds a kill after over before on the same mix of fights (under 1 is "
           "faster), NULL when the sides share too few fights; caveat: what a finding says with it, in the "
           "player's words; mix: the whole mix of fights, for you (" + fightmix.__name__ + ")")
    facts.append(fact("kill_speed.by_level", "seconds a kill and damage a second at each level, the mix of its "
                      "fights, and the like-for-like index against the level before", lv_rows, units, n=k["n"],
                      n_of=k["n_of"], source=k["source"],
                      # Its own basis; a change's sides are kill_speed.changes' basis, said there.
                      basis="fight seconds over kills, every logged fight; " + how, cannot_see=k["cannot_see"],
                      reads=reads))
    ch_rows = []
    for c in k["changes"]:
        b, a = c["before"], c["after"]
        ch_rows.append({"change": c["change"], "kind": c["kind"], "what": c["what"], "level": c["level"],
                        "changes": c.get("changes", 1), "fights_before": b["fights"], "fights_after": a["fights"],
                        "s_per_kill_before": b["s_per_kill"], "s_per_kill_after": a["s_per_kill"],
                        "dps_before": b["dps"], "dps_after": a["dps"],
                        "level_gap_before": b["mix"].get("level_gap"), "level_gap_after": a["mix"].get("level_gap"),
                        **lfl(c["like_for_like"], a["mix"], a["fights"])})
    cu = {"changes": "changes", "s_per_kill_before": "seconds", "s_per_kill_after": "seconds",
          "dps_before": "damage/second", "dps_after": "damage/second", "level_gap_before": "levels",
          "level_gap_after": "levels",
          "fights_before": "fights", "fights_after": "fights", "index": "index", "dps_index": "index",
          "fights_used_before": "fights", "fights_used_after": "fights"}
    facts.append(fact("kill_speed.changes", "the newest dated changes with fights on both sides at their level: "
                      "each side's speed and the like-for-like index. Changes inside one window are one row: "
                      "the index can't tell them apart", ch_rows, cu, n=k["changes_with_fights"],
                      n_of="changes with fights on both sides (one row per window)", source=k["source"],
                      basis="the fights at the change's level before its window and after it", reads=reads,
                      empty="no dated change has logged fights on both sides at its level"))
    stake = sum(lv["s_per_kill"] * lv["kills"] for lv in k["by_level"] if lv["s_per_kill"] and lv["kills"]) or None
    # Its window: the online time since the combat log's first fight, not the whole history.
    first = ask(metrics=["fights"], group_by=["time"], grain="day", order_by=["time"], limit=1)
    day = str(first[0].get("day") or first[0].get("time") or "")[:10] if first else ""
    if day:
        online = (ask(metrics=["online_s"], since=day) or [{}])[0].get("online_s")
        if online:
            ctx["window"]["kill_speed"] = (online, f"online time since the combat log's first fight ({day})")
    return facts, stake, "seconds in logged fights"


def _pulls(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    from wowstats.mcp import playstyle

    facts = []
    gap = ask.fact("pulls.downtime", "the time between pulls against the time in them (Recorder combat spans)", {
        "metrics": ["pulls", "pull_gap_s_median", "pull_s_median", "pull_down_share", "pull_gap_s"]},
        keep=lambda r: r.get("pulls"), source="Recorder",
        basis="combat spans: the gaps of 300 s or less between pulls", cannot_see="what a gap was spent on "
        "(drinking, looting, walking)", empty="no combat span recorded")
    facts.append(gap)
    logged = (ask(metrics=["fights"]) or [{}])[0].get("fights")

    def none_with(what: str) -> str:  # an unknown says the true why: no fight, or fights without that reading
        return f"the {logged} logged fights carry no {what}" if logged else playstyle.NO_FIGHTS
    # Every speed here has the level gap beside it: a kill speed is never said bare (the mix and the
    # like-for-like index are the kill_speed lane's).
    q = {"metrics": ["fights", "fight_kills", "fight_seconds_per_kill", "fight_level_gap", "fight_deaths"],
         "group_by": ["chain_end_why"], "where": [{"dimension": "chain_end_why", "op": "is not null"}],
         "order_by": ["-fights"]}
    facts.append(ask.fact("pulls.chain_ends", "how chains of pulls ended (fights at most 20 s apart): died, low "
                          "health, low power, ready, end of the session", q, source="combat log",
                          empty=none_with("chain end")))
    q = {"metrics": ["fights", "fight_kills", "fight_seconds_per_kill", "fight_level_gap", "damage_taken_per_fight",
                     "lowest_health_pct", "fight_deaths"], "group_by": ["pull_band"], "order_by": ["pull_band"]}
    facts.append(ask.fact("pulls.by_size", "fights by creatures in the pull: kills, speed, damage taken, lowest "
                          "health, deaths", q, keep=lambda r: r.get("pull_band") is not None, source="combat log",
                          empty=none_with("pull size")))
    q = {"metrics": ["fights", "fight_kills", "fight_seconds_per_kill", "fight_level_gap"], "group_by": ["aoe_pull"]}
    facts.append(ask.fact("pulls.area", "area pulls (half or more of the damage hit 2+ creatures at once) against "
                          "the others", q, keep=lambda r: r.get("aoe_pull") is not None, source="combat log",
                          empty=none_with("area-pull reading")))
    stake = (gap.get("rows") or [{}])[0].get("pull_gap_s")
    return facts, stake, "seconds between pulls"


def _deaths(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    facts = []
    q = {"metrics": ["deaths", "deaths_per_online_hour", "deaths_per_100_kills", "dead_s", "corpse_runs",
                     "avg_corpse_run_s"]}
    s = ask.fact("deaths.summary", "deaths, their rate and the time dead (death to revive)", q,
                 keep=lambda r: r.get("deaths") is not None, source="Recorder", basis="death and revive records",
                 cannot_see="a death with the Recorder off", empty="no Recorder record: deaths unknown")
    facts.append(s)
    q = {"metrics": ["deaths", "level_gap_max"], "group_by": ["zone"], "order_by": ["-deaths"]}
    facts.append(ask.fact("deaths.by_zone", "deaths by zone, with the highest mob level above the character's", q,
                          keep=lambda r: r.get("deaths"), source="Recorder", empty="no death recorded"))
    q = {"metrics": ["fights", "fight_deaths", "lowest_health_pct", "damage_taken_per_fight"],
         "group_by": ["attackers"], "order_by": ["attackers"]}
    facts.append(ask.fact("deaths.by_attackers", "logged fights by attackers at once: deaths and lowest health", q,
                          keep=lambda r: r.get("attackers") is not None, source="combat log",
                          empty="no fight logged: the combat log isn't shipped or Advanced Combat Logging is off"))
    stake = (s.get("rows") or [{}])[0].get("dead_s")
    return facts, stake, "seconds dead"


GEAR_ROWS = 6


def _odds(chance_pct, kills) -> dict:
    """A drop's chance in the words a player plans with: about how many runs
    on average (1 / p), and the chance of none after that many."""
    from wowstats import gear

    runs = gear.runs_for(chance_pct) if chance_pct else None
    none = round(100 * (1 - chance_pct / 100) ** runs, 1) if runs and chance_pct < 100 else None
    return {"drop_chance_pct": chance_pct, "drop_kills_seen": kills, "runs_on_average": runs,
            "none_after_those_runs_pct": none}


def _gear(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    from wowstats.plan import wings

    from . import drive

    spec, worn, _ = drive.gear_fit(ask.layer, ask.ro)
    reads = ask.read() | {"upgrade_candidates", "gear"}
    ah = ask.fact("gear.auction_house", "upgrades on sale at the auction house now, cheapest first",
                  drive.AH_QUERY, source="Auctionator scans",
                  empty="no Auctionator scan of the character's auction houses in the price window")
    if not spec:
        return [unknown("gear.weak_slots", "worn items against the spec", "no gear sheet: the worn gear is unknown"),
                ah], None, "an upgrade's worth isn't measured in time"
    level = ctx.get("level")
    rank = {"easy": 0, "some effort": 1, "hard": 2}
    # Each item's easiest source, from the upgrades model: two reads (six names a query), joined on the source.
    odds = {(r["item_id"], r["source"]): r for r in ask(metrics=["upgrade_sources"], group_by=[
        "item_id", "source", "instance_min_level", "instance_max_level", "drop_chance_pct", "drop_kills"])}
    easiest = {}
    srcs = [{**odds.get((r["item_id"], r["source"]), {}), **r} for r in ask(metrics=["upgrade_sources"], group_by=[
        "item_id", "source", "source_kind", "effort", "instance", "npc_id"])]
    # The easiest effort first; on a tie the likeliest drop, then the source's words (never the rows' order).
    for r in sorted(srcs, key=lambda r: (rank.get(r["effort"], 3), -(r.get("drop_chance_pct") or 0),
                                         r["source"] or "")):
        easiest.setdefault(r["item_id"], r)
    reads |= ask.read()
    rows = []
    for w in worn:
        ups = w["upgrades"] if isinstance(w["upgrades"], list) else []
        if not ups:
            rows.append({"slot": w["slot"], "worn": w["item"], "worn_bis_pct": w["bis_pct"],
                         "worn_built_for": w["built_for"], "upgrade": None, "gain": None, "line": None,
                         "source": "none wearable now in the gear advice", "effort": None, "caveat": None})
            continue
        # An item worn for another spec gets its best upgrade alone, the runner-up named in its line: the
        # finding is the slot, and two rows a slot for each such item ran the lane past its budget (a Shadow
        # priest in three healer pieces, 2026-12-15). A slot of the spec's own keeps its two.
        off = w.get("fit") in ("spec", "class")
        for u in ups[:1] if off else ups[:2]:
            src = easiest.get(u["item_id"]) or {}
            kind, inst, lo, hi, npc, chance, kills, text = (src.get(k) for k in (
                "source_kind", "instance", "instance_min_level", "instance_max_level", "npc_id", "drop_chance_pct",
                "drop_kills", "source"))
            caveat = []
            odds = _odds(chance, kills) if kind in ("drop", "container") else {}
            if odds.get("drop_chance_pct"):
                caveat.append(f"{odds['drop_chance_pct']}% a kill" + (
                    f", seen over {kills} kills" if kills else ", sample size unknown")
                    + (f": about {odds['runs_on_average']} runs on average, {odds['none_after_those_runs_pct']}% "
                       f"chance of none after {odds['runs_on_average']}" if odds.get("runs_on_average") else ""))
            elif kind in ("drop", "container"):
                caveat.append("no drop rate known: a lucky find, not a plan")
            if inst:
                caveat.append("a dungeon: a group needed")
                for wing in wings.npc(inst, npc) if npc else []:
                    d = wings.dungeon(inst) or {}
                    key = wings.key_rule({"name": (d.get("wings") or {}).get(wing, {}).get("name") or "",
                                          "wing": wing})
                    if key:
                        caveat.append(f"needs {key}")
                if lo and hi and level:
                    caveat.append(f"dungeon levels {lo}-{hi}, the character is {level}"
                                  + (": past its range" if level > hi else ""))
            rows.append({"slot": w["slot"], "worn": w["item"], "worn_bis_pct": w["bis_pct"],
                         "worn_built_for": w["built_for"], "upgrade": u["item"], "gain": u["gain_points"],
                         "line": u["line"] + (f"; runner-up {ups[1]['item']} +{ups[1]['gain_points']}"
                                              if off and len(ups) > 1 else ""),
                         "source": text or (u["where"] or [None])[0], "effort": u.get("effort"),
                         **odds, "caveat": "; ".join(caveat) or None})
    units = {"worn_bis_pct": "percent", "gain": "points", "drop_chance_pct": "percent", "drop_kills_seen": "kills",
             "runs_on_average": "runs", "none_after_those_runs_pct": "percent"}
    facts = [fact("gear.weak_slots", f"worn items built for another spec or under {drive.WEAK_PCT}% of the slot's "
                  f"best for {spec}, each with its best upgrades wearable now, the easiest source, and its odds and "
                  "blockers (caveat: said with every finding on that row)", rows[:GEAR_ROWS * 2], units,
                  source="gear advice", basis=f"scored for {spec}", reads=reads,
                  empty="no worn item is under the weak mark or built for another spec")]
    facts.append(ah)
    return facts, None, "an upgrade's worth isn't measured in time"


def _talents(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = {"metrics": ["spec_fights_read", "spec_talent_spells_since"], "group_by": ["spec_source", "spec", "spec_read"]}
    facts = [ask.fact("talents.spec_now", "the spec each source of the prepared data reads now", q,
                      keep=lambda r: r.get("spec"), source="Recorder and combat log",
                      empty="no source of the prepared data reads a spec")]
    # No speed here: a change's kill speed, with its mix and its like-for-like index, is kill_speed.changes'.
    q = {"metrics": ["change_kills_before", "change_kills_after", "change_level_gap_before",
                     "change_level_gap_after"],
         "group_by": ["change_id", "change_t", "change_kind", "change_what", "change_text", "comparable"],
         "where": [{"dimension": "change_kind", "op": "in", "values": ["talent", "talent_spec", "spell"]}],
         "order_by": ["-change_t"]}
    facts.append(ask.fact("talents.changes", "dated talent and spell changes, newest first, with the Recorder's "
                          "paid kills each side at that level (comparable: enough kills both sides); what each did "
                          "to kill speed is kill_speed.changes'", q, source="Recorder",
                          basis="kills that paid XP and combat seconds at the change's level, outside instances",
                          extra_units={"change_t": "unix seconds"},
                          empty="no talent or spell change dated in the prepared data"))
    return facts, None, "a spec's worth is read in the kill_speed lane"


def _route(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = q_levels = {"metrics": ["played_s", "planned_s", "vs_route", "over_route_s", "offline_s"],
                    "group_by": ["level"], "where": [{"dimension": "partial", "op": "=", "value": 0}],
                    "order_by": ["-vs_route"]}
    lv = ask.fact("route.levels", "whole levels against the route's plan (Polestar), slowest first; played time, "
                  "not calendar", q, keep=lambda r: r.get("vs_route") is not None, source="Polestar",
                  basis="Polestar's level splits against its route planner",
                  empty="no whole level with a route plan")
    q = {"metrics": ["steps_done", "steps_skipped", "steps_jumped", "step_active_s"], "group_by": ["guide"],
         "order_by": ["-step_active_s"]}
    gd = ask.fact("route.guides", "Polestar guides: steps done, skipped and jumped, and their active time", q,
                  keep=lambda r: r.get("guide"), source="Recorder", empty="no guide step recorded")
    from .drive import BREAK_S

    q = {"metrics": ["played_s", "planned_s", "calendar_s", "offline_s", "longest_gap_s", "longest_gap_from",
                     "longest_gap_to", "recorder_missed_s"], "group_by": ["level"], "order_by": ["-longest_gap_s"]}
    br = ask.fact("route.breaks", f"levels with a silence of {BREAK_S // 86400} days or more between two "
                  "sessions: calendar time that isn't play, unless recorder_missed_s says the Recorder missed some; "
                  "a slow level's calendar is read beside it", q,
                  keep=lambda r: (r.get("longest_gap_s") or 0) >= BREAK_S, source="Polestar and Recorder",
                  empty="no break of that length inside a level")
    every = ask(**{**q_levels, "order_by": ["level"]})  # every whole level, not the fact's first rows
    over = sum(max(0, r.get("over_route_s") or 0) for r in every if r.get("vs_route") is not None) or None
    played = sum(r.get("played_s") or 0 for r in every if r.get("vs_route") is not None)
    if played:
        ctx["window"]["route"] = (played, "played time of the whole levels with a route plan")
    return [lv, br, gd], over, "seconds over the route's plan"


def _zones(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = {"metrics": ["zone_s", "xp_per_zone_hour", "zone_visits", "quests_done", "deaths"], "group_by": ["zone"],
         "order_by": ["-zone_s"]}
    z = ask.fact("zones.by_zone", "time and XP an hour by zone, most time first", q,
                 keep=lambda r: r.get("zone") and r.get("zone_s"), source="Recorder", empty="no zone record")
    q = {"metrics": ["online_s", "unmounted_move_s", "mounted_move_s", "taxi_s", "ride_s", "flights"]}
    t = ask.fact("zones.travel", "time moving on foot and mounted, on flight paths and rides, against online time",
                 q, keep=lambda r: r.get("online_s"), source="Recorder",
                 basis="positions with a speed, flight and ride records",
                 cannot_see="a stop under 20 s (it counts as moving)", empty="no Recorder time")
    row = (t.get("rows") or [{}])[0]
    stake = ((row.get("taxi_s") or 0) + (row.get("ride_s") or 0)) or None
    return [z, t], stake, "seconds on flight paths and rides"


def _dungeons(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = {"metrics": ["trip_count", "trip_s", "trip_travel_s", "trip_xp_per_hour", "trip_inside_share"],
         "group_by": ["dungeon"], "order_by": ["-trip_s"]}
    d = ask.fact("dungeons.trips", "dungeon trips by dungeon: whole-trip time with travel, XP an hour", q,
                 keep=lambda r: r.get("dungeon") and r.get("trip_count"), source="Polestar and Recorder",
                 basis="from the dungeon's quests picked up to the first hand-in after",
                 empty="no dungeon trip on record")
    q = {"metrics": ["trip_xp", "trip_rate_s", "questing_xp", "questing_level_s", "dungeon_vs_quest_xp_ratio"],
         "group_by": ["level"], "order_by": ["-level"]}
    rows = []
    for r in ask(**q):
        if not r.get("trip_xp"):
            continue
        why = None
        if r.get("dungeon_vs_quest_xp_ratio") is None:
            why = ("no ratio: " + ("under 10 minutes of trips started at this level" if r.get("trip_rate_s") is None
                                   else "under an hour outside the trips at this level, or records missing"
                                   if r.get("questing_level_s") is None else "no whole split for this level"))
        rows.append({**r, "caveat": why})
    v = fact("dungeons.vs_questing", "at each level with trip XP: whole trips' XP an hour (each trip at the level it "
             "started) over questing's XP an hour at that level", rows,
             _units(q["metrics"], ask.unit), query=q, reads=ask.read(), source="Polestar and Recorder",
             empty="no level with dungeon trip XP")
    stake = sum(r.get("trip_s") or 0 for r in d.get("rows") or []) or None
    return [d, v], stake, "seconds on dungeon trips"


def _sessions(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = {"metrics": ["session_count", "avg_session_s", "online_s", "afk_s", "afk_share", "xp_per_session_hour"]}
    s = ask.fact("sessions.summary", "sessions: how many, their average length, online and away time", q,
                 keep=lambda r: r.get("session_count"), source="Recorder", empty="no login span recorded")
    q = {"metrics": ["session_count", "xp_per_session_hour", "avg_session_s"], "group_by": ["start_hour"],
         "order_by": ["start_hour"]}
    h = ask.fact("sessions.by_hour", "sessions by the hour they started (local time): their XP an hour", q,
                 keep=lambda r: r.get("start_hour") is not None, source="Recorder", empty="no login span recorded")
    q = {"metrics": ["rested_used_xp", "rested_kill_xp", "rested_intervals"]}
    r = ask.fact("sessions.rested", "rested XP the kills used", q, keep=lambda x: x.get("rested_intervals"),
                 source="Recorder and Polestar", empty="no rested reading on record")
    stake = (s.get("rows") or [{}])[0].get("afk_s")
    return [s, h, r], stake, "seconds away from the keyboard"


def _gold(ask: _Ask, ctx: dict) -> tuple[list[dict], float | None, str]:
    q = {"metrics": ["gold_income_copper", "gold_spent_copper", "gold_quest_copper", "unexplained_gold_delta",
                     "gold_income_per_online_hour", "gold_per_online_hour"]}
    p = ask.fact("gold.purse", "gold in and out between purse readings, and the rates an online hour", q,
                 keep=lambda r: r.get("gold_income_copper") is not None, source="character sheets and Recorder",
                 cannot_see="a repair, a purchase, a sale or a fare (in unexplained)",
                 empty="no two purse readings")
    q = {"metrics": ["spells_trainable_now", "training_cost_copper"]}
    t = ask.fact("gold.training", "class ranks trainable now and their cost", q,
                 keep=lambda r: r.get("spells_trainable_now") is not None, source="class reference",
                 empty="no class spell list for the character")
    q = {"metrics": ["riding_cost_copper", "riding_gold_gap_copper"], "group_by": ["tier", "tier_level"],
         "order_by": ["tier_level"]}
    rd = ask.fact("gold.riding", "riding tiers: cost and the gold still missing", q,
                  keep=lambda r: r.get("tier"), source="knowledge base and sheets", empty="no riding tier known")
    q = {"metrics": ["profession_rank", "profession_max_rank"], "group_by": ["profession"]}
    pr = ask.fact("gold.professions", "professions: rank against the current cap", q,
                  keep=lambda r: r.get("profession"), source="character sheet", empty="no profession on the sheet")
    return [p, t, rd, pr], None, "gold isn't time"


COMPUTE = {"kill_speed": _kill_speed, "pulls": _pulls, "deaths": _deaths, "gear": _gear, "talents": _talents,
           "route": _route, "zones": _zones, "dungeons": _dungeons, "sessions": _sessions, "gold": _gold}


def pack(db, layer=None, ro=None, level: int | None = None) -> dict:
    """Every lane's facts for the character, once: {lanes: [...] in order}.
    Each lane: id, title, question, facts, stake_s and stake (what it
    counts) or stake_unknown (why), or error (why its facts failed)."""
    from wowstats.mcp.tools import Metrics

    from . import current_level, semantic

    if layer is None:
        layer, ro = semantic.local(db)
    if level is None:
        level = current_level(db, layer, ro)
    ask = _Ask(layer, ro)
    ctx = {"metrics": Metrics(layer, ro), "level": level, "window": {}}
    lanes = []
    for lid, title, question in LANES:
        lane = {"id": lid, "title": title, "question": question}
        try:
            facts, stake, what = COMPUTE[lid](ask, ctx)
        except Exception as e:  # noqa: BLE001 - one lane's failure is that lane's line; the run goes on
            lane["error"] = f"its facts couldn't be computed: {type(e).__name__}: {str(e)[:200]}"
            lanes.append(lane)
            continue
        lane["facts"] = facts
        if stake:
            lane["stake_s"], lane["stake"] = round(float(stake)), what
        else:
            lane["stake_unknown"] = what or "no time on record for it"
        lanes.append(lane)
    # Each stake as a share of the time its data covers (owner via the coordinator, 2026-12-01): a lane read
    # over three weeks isn't outranked by one over three months for that alone.
    online = None
    for ln in lanes:
        if not ln.get("stake_s"):
            continue
        if ln["id"] in ctx["window"]:
            secs, said = ctx["window"][ln["id"]]
        else:
            if online is None:
                online = (ask(metrics=["online_s"]) or [{}])[0].get("online_s") or 0
            secs, said = online, "online time the Recorder saw"
        if secs:
            ln["window_s"], ln["window"] = round(float(secs)), said
            ln["share"] = round(ln["stake_s"] / secs, 3)
    out = {"level": level, "lanes": order(lanes)}
    # The balance changes in force for this character (wowstats.balance): every lane and the synthesis read
    # them, and the pack's hash covers them, so a new hotfix judges the facts again once.
    rules = rules_in_force(db, level, layer, ro)
    out = {**out, "rules_in_force": rules} if rules else out
    # The research lanes' fact rows on the character's own subjects (wowstats.kbrows.block): the start reads
    # them once.
    kbf = kb_facts(db, level, layer, ro)
    out = {**out, "kb_facts": kbf} if kbf else out
    # The character's world and state today (wowstats.state): the brief's start and the synthesis carry it.
    return {**out, "state": world_state(db, layer, ro)}


def world_state(db, layer, ro) -> dict:
    from wowstats import state
    from wowstats.plan import facts

    try:
        head = facts.header(db)
    except Exception:  # noqa: BLE001 - a workspace without its meta table: the block without who it is for
        head = {}
    return state.build((layer, ro), head)


def rules_in_force(db, level: int | None, layer=None, ro=None) -> dict | None:
    """The balance changes in force that are the character's own (wowstats.balance.block): its class, the spec
    and talents the prepared data reads now (talent_build), the spells its trainer has taught by its level."""
    from wowstats import balance
    from wowstats.plan import facts

    try:
        cls = facts.header(db).get("class")  # the build's own header, as the layer's class column reads it
    except Exception:  # noqa: BLE001 - a workspace without its meta table: no class, the changes for everyone
        cls = None
    spec, build = talent_build(layer, ro, cls) if layer is not None else (None, None)
    return balance.block(cls, spec, level, build=build)


def kb_facts(db, level: int | None, layer=None, ro=None) -> dict | None:
    """The research facts that are the character's own (wowstats.kbrows.block): its class and spec, the spells
    and talents it has, the dungeons and raids in its level range, its professions, and the game rules in force."""
    from wowstats import kbrows
    from wowstats.plan import facts

    from . import semantic

    try:
        cls = facts.header(db).get("class")
    except Exception:  # noqa: BLE001 - a workspace without its meta table: no class, the rows for everyone
        cls = None
    spec, build = talent_build(layer, ro, cls) if layer is not None else (None, None)
    profs: list[str] = []
    if layer is not None:
        try:
            profs = [r["profession"] for r in semantic.rows(layer, ro, {"metrics": ["profession_rank"],
                                                                        "group_by": ["profession"]})
                     if r.get("profession")]
        except Exception:  # noqa: BLE001 - a workspace without a character sheet: no profession read
            profs = []
    return kbrows.block(cls, spec, level, build=build, professions=profs)


def talent_build(layer, ro, cls) -> tuple[str | None, dict | None]:
    """The spec and the talents the build reads in force say (the semantic layer's `state`: talent_spec and
    talent, in_force), the talents as balance.build_of gives them: {name: (rank, max)} over every talent of the
    class, 0 where it has none; a talent two sources read differently counts at its higher rank. The spec only
    when the sources agree. (None, None) when no source read a build: the rules then keep every talent's
    change of the class."""
    from wowstats import balance, classguide

    from . import semantic

    token = balance.who(cls)["class"] if cls else None
    if not token:
        return None, None
    try:
        got = semantic.rows(layer, ro, {
            "metrics": ["state_value"], "group_by": ["state_kind", "what", "value"],
            "where": [{"dimension": "state_kind", "op": "in", "values": ["talent", "talent_spec"]},
                      {"dimension": "in_force", "op": "=", "value": 1}]})
    except Exception:  # noqa: BLE001 - a workspace without the state history: no build read
        return None, None
    talents = ((classguide.reference().get("classes") or {}).get(token) or {}).get("talents") or {}
    build = {n: (0, int(t["max"])) for n, t in talents.items() if isinstance(t.get("max"), int)}
    for r in got:
        name, rank = r.get("what"), r.get("state_value")
        if r.get("state_kind") == "talent" and name in build and isinstance(rank, int | float):
            build[name] = (max(int(rank), build[name][0]), build[name][1])
    specs = {r["value"] for r in got if r.get("state_kind") == "talent_spec" and r.get("value")}
    return (specs.pop() if len(specs) == 1 else None), (build if any(r for r, _ in build.values()) else None)


def digest(p: dict) -> str:
    """The pack's hash: sha256 over its content in one stable form (keys
    sorted, no spaces, the JSON the run file holds), so the same facts hash
    the same in any process, whatever the dicts' order. Nothing else goes
    in: no time, no version string. 16 hex characters."""
    import hashlib

    text = json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def build(env: dict, char: str, store=None) -> dict:
    """A character's pack as a run's workspace makes it
    (wowstats.analysis.drive.Workspace): its events, the gear advice and the
    auction scans in a prep build, then every lane. No Battle.net: the
    stores without vm-wow (plan.facts.store_for). {"pack", "hash"}. The page
    builder calls it once per data change (wowstats.ui.App.facts); a run and
    the server's runner read what it stored."""
    from wowstats import eventcache
    from wowstats.mcp import route
    from wowstats.plan.facts import store_for

    from . import advice_for, copies, kb, prep, prices_for, semantic

    st = store_for(env, store)
    c = prep.norm(char)
    with eventcache.reading():
        rows = prep.source_events(st, st.stream, c)
    if not rows:
        raise LookupError(f"no events for {c}")
    advice, prices = advice_for(rows, c, env), prices_for(st, env, c)
    sizes = kb.shared(env).meta.get("ui_map")
    # The character's analysis copy is the same build but for the advice and
    # the prices: they are swapped in for the pack (copies.Copy.priced), no
    # second prep build and DuckDB mirror of the same events (#752).
    if sizes == copies.map_sizes():
        with copies.holding():
            cp = copies.of(st, c, rows)
            if cp is not None:
                try:
                    with cp.priced(advice, prices, c, prep.ruleset_of(rows, c)) as (layer, ro):
                        p = pack(cp, layer, ro)
                    return {"pack": p, "hash": digest(p)}
                except copies.Unlike:
                    pass
    db = prep.build(rows, c, route.reference(), map_sizes=sizes, advice=advice, prices=prices)
    layer, ro = semantic.local(db)
    try:
        p = pack(db, layer, ro)
    finally:
        ro.con.close()
        db.close()
    return {"pack": p, "hash": digest(p)}


# The lane that goes first whatever its share (owner, 2026-12-02: kill speed is the first analysis lane).
FIRST = "kill_speed"


def order(lanes: list[dict]) -> list[dict]:
    """FIRST, then the others by the share of its window's time at stake,
    most first, in the places of the lanes that have one; a lane without
    (gear, gold, a failed one) keeps its place."""
    timed = sorted((ln for ln in lanes if ln.get("share") is not None), key=lambda ln: -ln["share"])
    it = iter(timed)
    ranked = [next(it) if ln.get("share") is not None else ln for ln in lanes]
    return [ln for ln in ranked if ln.get("id") == FIRST] + [ln for ln in ranked if ln.get("id") != FIRST]


def facts_of(p: dict) -> dict[str, dict]:
    return {f["id"]: f for ln in p.get("lanes") or [] for f in ln.get("facts") or []}


def compact(f: dict) -> dict:
    """A fact as a lane's brief shows it: rows as lists under `columns`. A
    column with one value on every row (a caveat said ten times, a column
    of nulls) is said once, under `every_row`, and a unit that says nothing
    goes: the same table, fewer bytes for a lane's budget. The judge still
    reads the full rows."""
    if "unknown" in f:
        return f
    out = {k: v for k, v in f.items() if k not in ("rows", "query", "reads")}
    rows = f["rows"]
    same = {c: rows[0].get(c) for c in f["columns"]
            if len(rows) > 1 and all(r.get(c) == rows[0].get(c) for r in rows)}
    cols = [c for c in f["columns"] if c not in same]
    if same and cols:
        out["columns"], out["every_row"] = cols, same
    else:
        cols = f["columns"]
    out["rows"] = [[r.get(c) for c in cols] for r in rows]
    # A unit that only repeats its column's name (fights: fights) says nothing; one of a column said once
    # under `every_row` (a null, a 0 of everything) is no number to read.
    if isinstance(f.get("units"), dict):
        out["units"] = {c: u for c, u in f["units"].items() if u != c and c not in same}
    if f.get("query"):
        out["query"] = json.dumps(f["query"], separators=(",", ":"))
    return out


PREFIX = "fact:"

# Facts whose rows are finished levels, each row's subject its `level`: a
# finding on rows of levels the character has left is about the past, so it
# is kept as an observation, never a to-do (coordinator, 2026-12-01: a level
# 28 finding told a level 45 character "when a level drags...").
SUBJECT_LEVEL = {"route.levels", "route.breaks"}


def past(fid: str, rows: list[dict], level: int | None) -> str | None:
    """Why a finding on `rows` of fact `fid` is about the past, or None:
    every cited row is a level under the character's current one."""
    lv = [r.get("level") for r in rows if isinstance(r, dict)]
    if fid not in SUBJECT_LEVEL or not level or not lv or any(not isinstance(x, int) or x >= level for x in lv):
        return None
    return (f"about level {', '.join(str(x) for x in sorted(set(lv)))}, which the character has left (level "
            f"{level} now): kept as what the data showed, not as a to-do")


PROFESSION_FACT = "gold.professions"


def moved(fid: str, rows: list, now: dict | None) -> str | None:
    """Why a finding on the professions' ranks and caps (fact gold.professions) no longer holds, or None: a
    profession it cites has another rank or cap on the sheet now (`now`: profession -> (rank, cap)). The eval of
    2026-12-09: "Enchanting blocked until the next rank" served a day after Artisan was trained (225/300)."""
    if not now or PROFESSION_FACT not in fid.split("+"):
        return None
    pre = "" if fid == PROFESSION_FACT else alias(PROFESSION_FACT)
    for r in rows or []:
        if not isinstance(r, dict) or not r.get(pre + "profession"):
            continue
        name = r[pre + "profession"]
        then = (r.get(pre + "profession_rank"), r.get(pre + "profession_max_rank"))
        cur = now.get(name)
        if cur and tuple(cur) != then and then[1] is not None:
            return (f"{name} is at {cur[0]}/{cur[1]} now ({then[0]}/{then[1]} when the analysis ran): kept as what "
                    f"the data showed, not as a to-do")
    return None


def alias(fid: str) -> str:
    """A fact's prefix in a finding that cites several: kill_speed.by_level
    gives kill_speed_by_level__ (its columns kill_speed_by_level__s_per_kill)."""
    return fid.replace(".", "_") + "__"


def combine(facts: dict[str, dict], ids: list[str]) -> dict:
    """Several facts as one, for a finding that connects them: each column
    under its fact's alias, row i of each fact side by side (None past a
    fact's last row), the units and the tables read of them all."""
    parts = [facts[i] for i in ids]
    cols = [alias(i) + c for i, f in zip(ids, parts, strict=True) for c in f["columns"]]
    rows = [{alias(i) + c: (f["rows"][n].get(c) if n < len(f["rows"]) else None)
             for i, f in zip(ids, parts, strict=True) for c in f["columns"]}
            for n in range(max(len(f["rows"]) for f in parts))]
    return {"id": "+".join(ids), "columns": cols, "rows": rows,
            "units": {alias(i) + c: u for i, f in zip(ids, parts, strict=True)
                      for c, u in (f.get("units") or {}).items()},
            "reads": sorted({t for f in parts for t in f.get("reads") or ()})}


class Runner:
    """The judge's runner for a finding that cites a fact: its evidence is
    `fact:<id>`, its rows the fact's rows, its columns' units the fact's.
    The nightly recheck builds one over the pack of that night's data."""

    engine = "fact"

    def __init__(self, facts: dict[str, dict]):
        self.facts = facts
        self.last_read: set[str] = set()

    def fact(self, sql: str) -> dict:
        from .sql import QueryError

        ids = (sql or "").removeprefix(PREFIX).split("+")
        for fid in ids:
            f = self.facts.get(fid)
            if f is None:
                raise QueryError(f"no fact {fid!r} in this run")
            if "unknown" in f:
                raise QueryError(f"fact {fid!r} is unknown: {f['unknown']}")
        f = self.facts[ids[0]] if len(ids) == 1 else combine(self.facts, ids)
        self.last_read = set(f.get("reads") or ())
        return f

    def units(self, sql: str) -> dict:
        return dict(self.fact(sql).get("units") or {})

    def first_row(self, sql: str, params: dict | None = None) -> dict:
        return dict(self.fact(sql)["rows"][0])

    def run(self, sql: str, max_rows: int = ROWS, params: dict | None = None) -> tuple[list, list, bool]:
        f = self.fact(sql)
        return f["columns"], [tuple(r.get(c) for c in f["columns"]) for r in f["rows"][:max_rows]], False
