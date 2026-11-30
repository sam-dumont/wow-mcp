"""How the player plays, in one read: character_summary's `play`.

The first A/B of the analyst stage (2026-11-29) saw each answer rebuild the
same picture in 37 to 569 calls: the solo share, where the XP comes from,
the time on foot, the downtime between pulls, the deaths, the gold an hour.
`profile` reads it once from the semantic layer's own metrics (each field
names them under `metrics`: query_metric gives the same numbers and cuts them
by level, zone or week). A share nobody defined as a metric is its two sides
divided here, both sides shown.

Every field carries `n` and `n_of` (what the number rests on) and `basis`
(the source), or `unknown` with what is missing. Polestar and the Recorder
alone fill everything but the logged fights (pull size, damage make-up) and
the profession sheet.
"""

from __future__ import annotations

NO_RECORDER = "the Recorder sent nothing for this character (/psrec on, then /reload)"
NO_FIGHTS = "no fight logged: the combat log isn't shipped or Advanced Combat Logging is off (coverage.combatlog)"
SPELLS = 4
RECORDER = "Recorder"


def _one(m, *names, **q) -> dict:
    return (m.ask(metrics=list(names), **q) or [{}])[0]


def _share(part, whole) -> float | None:
    return round(part / whole, 2) if part is not None and whole else None


def _n(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _unknown(why: str, *metrics: str) -> dict:
    return {"unknown": why, "metrics": list(metrics)}


def _group(t: dict, dur) -> dict:
    names = ("solo_s", "grouped_s", "group_unknown_s", "group_share", "dungeon_s", "dungeon_share")
    if t.get("group_share") is None:
        return _unknown("no group record: " + NO_RECORDER, *names)
    return {"solo": dur(t["solo_s"]), "grouped": dur(t["grouped_s"]), "group_share": t["group_share"],
            "group_state_unknown": dur(t.get("group_unknown_s") or 0),
            "in_dungeons": dur(t.get("dungeon_s") or 0), "dungeon_share": t.get("dungeon_share"),
            "n": round(t["online_s"]), "n_of": "online seconds",
            "basis": f"{RECORDER}: group records over the timeline", "metrics": list(names)}


def _xp(m) -> dict:
    names = ("xp_gained", "quest_xp", "kill_xp", "explore_xp", "unattributed_xp", "quest_xp_share")
    x = _one(m, *names)
    total = x.get("xp_gained")
    if not total:
        return _unknown("no XP reading: " + NO_RECORDER, *names)
    def part(key, share=None):
        return {"xp": _n(x.get(key)), "share": share if share is not None else _share(x.get(key), total)}

    return {"quests": part("quest_xp", x.get("quest_xp_share")), "kills": part("kill_xp"),
            "discovery": part("explore_xp"), "unattributed": part("unattributed_xp"),
            "n": _n(total), "n_of": "XP the bar gained",
            "basis": f"{RECORDER}: the XP line of each hand-in, kill and discovery against the bar's readings; "
                     "unattributed is mostly group kills whose line wasn't matched",
            "metrics": list(names)}


def _travel(m, online, dur) -> dict:
    # No ride_s (boats, trams): its flag fires at stops in a fight (parked, 2026-11-29).
    names = ("unmounted_move_s", "mounted_move_s", "taxi_s")
    v = _one(m, *names)
    if not online:
        return _unknown("no position record: " + NO_RECORDER, *names)
    return {"on_foot": dur(v.get("unmounted_move_s") or 0), "on_foot_share": _share(v.get("unmounted_move_s"), online),
            "mounted": dur(v.get("mounted_move_s") or 0), "mounted_share": _share(v.get("mounted_move_s"), online),
            "flight_paths": dur(v.get("taxi_s") or 0), "n": round(online), "n_of": "online seconds",
            "basis": f"{RECORDER}: positions with a speed (a stop past 20 s isn't moving) and flight records",
            "metrics": [*names, "online_s"]}


def _downtime(m) -> dict:
    names = ("pulls", "pull_down_share", "pull_gap_s_median", "pull_s_median")
    p = _one(m, *names)
    if not p.get("pulls"):
        return _unknown("no combat record: " + NO_RECORDER, *names)
    return {"between_pulls_share": p.get("pull_down_share"), "median_gap_s": p.get("pull_gap_s_median"),
            "median_pull_s": p.get("pull_s_median"), "n": _n(p["pulls"]), "n_of": "pulls",
            "basis": f"{RECORDER}: combat spans; the gaps of 300 s or less over those gaps plus the combat time, so a "
                     "short questing walk counts as downtime",
            "metrics": list(names)}


def _deaths(m, recorded: bool) -> dict:
    names = ("deaths", "deaths_per_online_hour", "deaths_per_100_kills", "fight_deaths", "fights")
    if not recorded:
        return _unknown("unknown, not 0: " + NO_RECORDER, *names)
    d = _one(m, "deaths", "deaths_per_online_hour", "deaths_per_100_kills")
    by = m.ask(metrics=["deaths"], group_by=["attackers"], where=[{"dimension": "kind", "op": "=", "value": "death"}])
    f = _one(m, "fights", "fight_deaths")
    return {"deaths": _n(d.get("deaths") or 0), "per_online_hour": d.get("deaths_per_online_hour"),
            "per_100_kills": d.get("deaths_per_100_kills"),
            # The Recorder's count, which every death has or lacks: never
            # the logged fights' pull size stretched over them.
            "by_creatures_around": [{"creatures": _n(r["attackers"]) if r["attackers"] is not None else "no count",
                                     "deaths": _n(r["deaths"])} for r in by if r.get("deaths")],
            "in_logged_fights": {"deaths": _n(f["fight_deaths"]), "fights": _n(f["fights"])}
            if f.get("fights") else {"unknown": NO_FIGHTS},
            "n": _n(d.get("deaths") or 0), "n_of": "death records",
            "basis": f"{RECORDER}: death records. creatures: the hostile ones seen in the 15 s before the death "
                     "plus its likely killer (seen around, not measured attacking). in_logged_fights: the combat "
                     "log's own deaths, over the fights it read only",
            "metrics": [*names, "attackers"]}


def _gold(m, gold) -> dict:
    names = ("gold_per_online_hour", "gold_moved_copper", "gold_move_online_s", "gold_changes")
    g = _one(m, *names)
    if g.get("gold_per_online_hour") is None:
        return _unknown("no purse move with online time: two character sheets and the Recorder between them", *names)
    rate = round(g["gold_per_online_hour"])
    return {"net_per_hour": gold(rate), "net_copper_per_hour": rate,
            "net": gold(g.get("gold_moved_copper")), "n": _n(g.get("gold_changes")), "n_of": "purse changes",
            "basis": "the sheets' money (earned less spent) over the Recorder's online time between them",
            "metrics": list(names)}


def _professions(m) -> dict:
    names = ("profession_rank", "profession_max_rank")
    rows = [r for r in m.ask(metrics=list(names), group_by=["profession"]) if r.get("profession")]
    if not rows:
        return _unknown("no profession sheet in the data; the Recorder's skill-ups are skill_rank by skill_id",
                        *names, "skill_rank")
    return {"list": [{"profession": r["profession"], "rank": _n(r["profession_rank"]),
                      "max_rank": _n(r["profession_max_rank"])} for r in rows],
            "n": len(rows), "n_of": "professions", "basis": "the newest character sheet", "metrics": list(names)}


def _pull_size(m) -> dict:
    names = ("fights", "damage_taken_per_fight", "lowest_health_pct", "fight_deaths")
    rows = [r for r in m.ask(metrics=list(names), group_by=["attackers"],
                             where=[{"dimension": "attackers", "op": "is not null"}]) if r.get("fights")]
    if not rows:
        return _unknown(NO_FIGHTS, *names)
    return {"by_attackers": [{"attackers": _n(r["attackers"]), "fights": _n(r["fights"]),
                              "lowest_health_pct": r.get("lowest_health_pct"),
                              "damage_taken_per_fight": r.get("damage_taken_per_fight"),
                              "deaths_in_them": _n(r.get("fight_deaths"))} for r in rows],
            "n": sum(int(r["fights"]) for r in rows), "n_of": "logged fights",
            "basis": "combat log: the most attackers at once in each fight it read; the deaths outside them are "
                     "under deaths.by_creatures_around (view per_pull_size holds both)",
            "metrics": [*names, "attackers"]}


def _damage(m) -> dict:
    names = ("spell_damage_share", "spell_damage", "spell_casts")
    rows = [r for r in m.ask(metrics=list(names), group_by=["fight_spell"],
                             order_by=[{"name": "spell_damage", "dir": "desc"}], limit=SPELLS) if r.get("spell_damage")]
    if not rows:
        return _unknown(NO_FIGHTS, *names)
    return {"top": [{"spell": r["fight_spell"], "share": r.get("spell_damage_share"), "casts": _n(r.get("spell_casts"))}
                    for r in rows],
            "n": sum(int(r["spell_damage"]) for r in rows), "n_of": f"damage dealt by the top {len(rows)} spells",
            "basis": "combat log: the damage the player and pets dealt in the fights it read, by spell",
            "metrics": [*names, "fight_spell"]}


def profile(m, recorded: bool, dur, gold) -> dict:
    """`m`: the character's Metrics (wowstats.mcp.tools); `recorded`: a
    Recorder record exists (else the deaths are unknown, never 0); `dur` and
    `gold`: the tools' own formats."""
    t = _one(m, "online_s", "solo_s", "grouped_s", "group_unknown_s", "group_share", "dungeon_s", "dungeon_share")
    online = t.get("online_s")
    return {"group": _group(t, dur), "xp_by_source": _xp(m), "travel": _travel(m, online, dur),
            "downtime": _downtime(m), "deaths": _deaths(m, recorded), "gold": _gold(m, gold),
            "professions": _professions(m), "pull_size": _pull_size(m), "damage_make_up": _damage(m)}
