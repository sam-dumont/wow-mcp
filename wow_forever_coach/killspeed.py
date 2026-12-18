"""Kill speed for the page's Fights block: one answer, computed here.

The page draws it and words it; it works out no number (owner, 2026-11-30:
"there's no mention of the kill speed or anything on the dashboard?"). Every
figure is a semantic-layer measure of the character's prepared copy, read as
the MCP's tools read it:

- the combat log's fights (view `fights`): fight seconds per kill
  (fight_seconds_per_kill), damage per active second (dps), the pull size
  (attackers), the mob level against the character's (target_level_vs_char),
  the opener (opener_s_per_kill, unknown under 5 fights);
- without one fight, the Recorder (the required addons): combat seconds per
  paid kill outside instances (kill_speed_combat_s, basis recorder) and its
  pulls (view `pulls`). That basis is said, and it reads slower than the
  fights' (its seconds hold the runs between pulls in combat);
- `unknown` only when both are empty.

One line to do, picked here from rules that have their evidence in the data,
else none (an observation):
- the combat log is off now, or never ran (coverage.combatlog's fix: the same
  rule and sentence the MCP's coverage gives);
- pulls of two or more against single pulls, each side with MIN_FIGHTS fights
  and seconds per kill apart by GAP or more (pull more, only with no death in
  the bigger pulls; or pull one at a time).
Mob level is an observation (mob_level), never a line to do: seconds a kill
against mobs above the character's level don't see the XP those kills pay
(2026-12-01; whether a to-do comes back is the owner's call).

Every kill speed is read beside its mix (owner, 2026-11-30: no kill speed
without its level gap and pull mix): wow_forever_coach.fightmix, when this build has
gives the fights' `mix` from each fight's context (the layer's
fight_context), and Views.fight_builds each build's mix and its
like-for-like index against the build before. A layer without the
context answers without them, and the page says the bare speed alone."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial

from wow_forever_coach import coverage, fightmix

MIN_FIGHTS = 10  # fights on each side before a rule speaks
GAP = 0.10  # seconds per kill apart, as a share of the faster side
PAGE = 500  # the layer's MAX_LIMIT: longer lists are read a page at a time


def _iso(t) -> str | None:
    return None if t is None else datetime.fromtimestamp(float(t), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(x, n: int = 1):
    return None if x is None else round(float(x), n)


def _int(x):
    return None if x is None else int(x)


def history_reader(cp):
    """The dashboard reads the complete fight history. A unique start time
    allows larger pages with exactly the same timestamp cursor. Keep the
    original boundaries if two fights started together."""
    if cp is None:
        return None, PAGE
    if not hasattr(cp, "kept"):
        return cp.run, PAGE

    def unique_starts():
        got = cp.run({"metrics": ["fights"], "group_by": ["fight_t"],
                      "order_by": [{"name": "fights", "dir": "desc"}], "limit": 1})
        return not got["rows"] or got["rows"][0][got["columns"].index("fights")] == 1

    if cp.kept(("unique_fight_starts",), unique_starts):
        size = 8 * PAGE
        return partial(cp.run, max_rows=size), size
    return cp.run, PAGE


def history_rows(run, key: str, *, page_size: int = PAGE, **q):
    """Yield the ordered history one page at a time, advancing by its numeric key."""
    where = list(q.pop("where", None) or [])
    after = []
    while run is not None:
        got = run({**q, "where": where + after, "order_by": [key], "limit": page_size})
        for row in got["rows"]:
            yield dict(zip(got["columns"], row, strict=True))
        if not got["more"] or not got["rows"]:
            return
        last = got["rows"][-1][got["columns"].index(key)]
        after = [{"dimension": key, "op": ">", "value": last}]


def log_coverage(run, setup: dict | None = None, *, page_size: int = PAGE) -> dict:
    """coverage.combatlog over the fights and the Recorder's kill records, as
    tools.combatlog_rows reads them (what the shipper says it read is the
    MCP's alone: here a log that never made a fight reads `unavailable`).
    `setup`: the setup report's `combatlog` (coverage.combatlog_setup)."""
    got = history_rows(run, "fight_t", page_size=page_size, metrics=["fight_s", "fight_lines_unread"],
                 group_by=["fight_t", "log_layout"])
    fights = [(r["fight_t"], r["fight_t"] + (r["fight_s"] or 0), r["fight_lines_unread"] or 0, r["log_layout"])
              for r in got]
    records = history_rows(run, "record_t", page_size=page_size, metrics=["kill_records"], group_by=["record_t"],
                           where=[{"dimension": "kind", "op": "=", "value": "kill"}])
    kills = [r["record_t"] for r in records if r["kill_records"]]
    return coverage.combatlog(fights, kills, setup=setup)


def fight_mix(run, *, page_size: int = PAGE) -> dict | None:
    """The mix of every fight, as wow_forever_coach.fightmix.mix reads it (the fights'
    context, read like Views.fight_builds); None when this layer has no
    fight context."""
    import json

    try:
        rows = list(history_rows(run, "fight_t", page_size=page_size,
                                 metrics=["damage", "fight_s", "fight_active_s", "fight_kills"],
                                 group_by=["fight_t", "fight_context"]))
    except Exception:  # noqa: BLE001 - a layer without fight_context
        return None
    fights = [{**json.loads(r["fight_context"] or "{}"), "dur_s": r["fight_s"], "damage": r["damage"],
               "active_s": r["fight_active_s"], "kills": r["fight_kills"]} for r in rows if r["fight_t"] is not None]
    if not fights:
        return None
    return fightmix.mix(fights)


def _side(rows: list[dict]) -> dict | None:
    """Fights, kills and fight seconds per kill over some groups' rows (sums,
    then the ratio of the sums, as the layer's ratio_of_sums)."""
    fights = sum(int(r["fights"] or 0) for r in rows)
    kills = sum(int(r["fight_kills"] or 0) for r in rows)
    secs = sum(float(r["fight_s"] or 0) for r in rows)
    if not fights:
        return None
    return {"fights": fights, "kills": kills, "s_per_kill": _r(secs / kills) if kills else None,
            "deaths": sum(int(r.get("fight_deaths") or 0) for r in rows)}


def _apart(a: dict | None, b: dict | None) -> float | None:
    """How far apart two sides' seconds per kill are, as a share of the
    faster one; None when either lacks MIN_FIGHTS fights or a kill."""
    if not a or not b or a["fights"] < MIN_FIGHTS or b["fights"] < MIN_FIGHTS:
        return None
    if not a["s_per_kill"] or not b["s_per_kill"]:
        return None
    return abs(a["s_per_kill"] - b["s_per_kill"]) / min(a["s_per_kill"], b["s_per_kill"])


def pick(cov: dict, pulls: dict) -> dict | None:
    """The one line to do: the combat log off first, else the pull-size
    rule, only with its evidence; None when no rule has it. `pulls` {"one",
    "more"}: _side's answers. Mob level is no rule: higher mobs pay more XP
    a kill, which seconds a kill don't see (mob_level says it apart)."""
    if cov.get("fix"):
        return {"rule": "combatlog", "fix": cov["fix"]}
    gap = _apart(pulls.get("one"), pulls.get("more"))
    if gap is None or gap < GAP:
        return None
    if pulls["more"]["s_per_kill"] >= pulls["one"]["s_per_kill"]:
        return {"rule": "pull_one", **pulls, "gap": round(gap, 2)}
    if not pulls["more"]["deaths"]:
        return {"rule": "pull_more", **pulls, "gap": round(gap, 2)}
    return None


def mob_level(by_mob: list[dict]) -> dict | None:
    """An observation, never a line to do: seconds a kill against mobs above
    the character's level and at it or below, on fightmix's band (more than
    CON_AT levels above, the mix's "above"), with each side's fights. None
    when a side has under fightmix.MATCH_MIN_FIGHTS fights or
    CHANGE_MIN_KILLS kills, the like-for-like index's floor."""
    above = _side([r for r in by_mob if (r["target_level_vs_char"] or 0) > fightmix.CON_AT])
    at = _side([r for r in by_mob if (r["target_level_vs_char"] or 0) <= fightmix.CON_AT])
    if any(not x or x["fights"] < fightmix.MATCH_MIN_FIGHTS or x["kills"] < fightmix.CHANGE_MIN_KILLS
           or not x["s_per_kill"] for x in (above, at)):
        return None
    band = fightmix.CON_AT + 1
    said = (f"{above['fights']:,} fights against mobs {band} or more levels above you took "
            f"{above['s_per_kill']:.1f} s a kill; {at['fights']:,} against mobs at your level or below took "
            f"{at['s_per_kill']:.1f} s. Higher mobs also pay more XP a kill.")
    return {"above": above, "at": at, "band": band, "said": said}


# Pulls of PULL_TAIL creatures or more are one row: a handful of fights each
# says nothing next to the hundreds of single pulls (owner, 1 Dec 2026).
PULL_TAIL = 4


def pull_label(n: int, tail: bool = False) -> str:
    """A pull size in words. 0: no creature attacked you (attackers counts
    the creatures that hit or missed you), a kill before it reached you."""
    if tail:
        return f"{n} or more mobs"
    return "none attacked you" if n == 0 else f"{n} mob" if n == 1 else f"{n} mobs"


def pull_rows(rows: list[dict], tail: list[dict]) -> list[dict]:
    """The by-pull rows under PULL_TAIL attackers, then the tail as one row
    (`tail`: the same metrics over attackers >= PULL_TAIL, one row)."""
    def row(r, n, label):
        return {"attackers": n, "label": label, "fights": _int(r["fights"]), "kills": _int(r["fight_kills"]),
                "s_per_kill": _r(r["fight_seconds_per_kill"]), "lowest_health_pct": _r(r["lowest_health_pct"]),
                "deaths": _int(r["fight_deaths"])}
    out = [row(r, _int(r["attackers"]), pull_label(_int(r["attackers"]))) for r in rows
           if r["attackers"] is not None and r["attackers"] < PULL_TAIL]
    if tail and tail[0].get("fights"):
        out.append(row(tail[0], PULL_TAIL, pull_label(PULL_TAIL, True)) | {"or_more": True})
    return out


def answer(run, builds: dict | None = None, setup: dict | None = None, *, page_size: int = PAGE) -> dict:
    """The Fights block's answer for one character's copy (`run`: the copy's
    run(query) -> {columns, rows, more}; None: no events). `builds`:
    Views.fight_builds' answer (the build in force at each fight), or None.

    {"basis": "combatlog" | "recorder" | None, "since", "until", "fights",
    "kills", "s_per_kill", "dps", "multi_share", "do", "by_level",
    "by_pull", "by_mob", "openers", "builds", "recorder", "coverage",
    "min_fights", "gap", "mix"}: `mix` (fightmix's) for all fights, and on
    each build its `mix` and `like_for_like`, absent without the fight
    context. `setup`: the setup report's `combatlog` (missing.setup), which
    names what to do on the PC when the log is off."""
    out: dict = {"basis": None, "min_fights": MIN_FIGHTS, "gap": GAP}
    if run is None:
        return {**out, "coverage": coverage.combatlog([], [], setup=setup), "do": None}

    def ask(**q) -> list[dict]:
        got = run({"limit": PAGE, **q})
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    cov = log_coverage(run, setup, page_size=page_size)
    out["coverage"] = {k: cov[k] for k in ("state", "as_of", "fix", "setup") if cov.get(k)}
    if cov.get("gaps"):
        out["coverage"]["gaps"] = len(cov["gaps"])
    base = ["fights", "fight_kills", "fight_s"]
    tot = (ask(metrics=[*base, "fight_seconds_per_kill", "dps", "fight_deaths"]) or [{}])[0]
    if tot.get("fights"):
        span = (ask(metrics=["fights"], group_by=["fight_t"], order_by=["fight_t"], limit=1)
                + ask(metrics=["fights"], group_by=["fight_t"], order_by=[{"name": "fight_t", "dir": "desc"}],
                      limit=1))
        by_pull = ask(metrics=[*base, "fight_seconds_per_kill", "fight_deaths", "lowest_health_pct"],
                      group_by=["attackers"], where=[{"dimension": "attackers", "op": "is not null"}],
                      order_by=["attackers"])
        by_mob = ask(metrics=[*base, "fight_seconds_per_kill", "dps"], group_by=["target_level_vs_char"],
                     where=[{"dimension": "target_level_vs_char", "op": "is not null"}],
                     order_by=["target_level_vs_char"])
        by_level = ask(metrics=[*base, "fight_seconds_per_kill", "dps"], group_by=["level"],
                       where=[{"dimension": "level", "op": "is not null"}], order_by=["level"])
        openers = ask(metrics=["fights", "fight_kills", "opener_s_per_kill"], group_by=["opener"],
                      where=[{"dimension": "opener", "op": "is not null"}],
                      order_by=[{"name": "fights", "dir": "desc"}], limit=8)
        known = sum(int(r["fights"] or 0) for r in by_pull)
        multi = sum(int(r["fights"] or 0) for r in by_pull if (r["attackers"] or 0) >= 2)
        pulls = {"one": _side([r for r in by_pull if r["attackers"] == 1]),
                 "more": _side([r for r in by_pull if (r["attackers"] or 0) >= 2])}
        out.update({
            "basis": "combatlog", "fights": _int(tot["fights"]), "kills": _int(tot["fight_kills"]),
            "since": _iso(span[0]["fight_t"]) if span else None, "until": _iso(span[-1]["fight_t"]) if span else None,
            "s_per_kill": _r(tot.get("fight_seconds_per_kill")), "dps": _r(tot.get("dps")),
            "multi_share": round(multi / known, 2) if known else None,
            "do": pick(cov, pulls), "mob_level": mob_level(by_mob),
            "by_level": [{"level": _int(r["level"]), "fights": _int(r["fights"]), "kills": _int(r["fight_kills"]),
                          "s_per_kill": _r(r["fight_seconds_per_kill"]), "dps": _r(r["dps"])} for r in by_level],
            "by_pull": pull_rows(by_pull, ask(metrics=[*base, "fight_seconds_per_kill", "fight_deaths",
                                                       "lowest_health_pct"],
                                              where=[{"dimension": "attackers", "op": ">=", "value": PULL_TAIL}])),
            "by_mob": [{"vs": _int(r["target_level_vs_char"]), "fights": _int(r["fights"]),
                        "kills": _int(r["fight_kills"]), "s_per_kill": _r(r["fight_seconds_per_kill"]),
                        "dps": _r(r["dps"])} for r in by_mob],
            "openers": [{"opener": r["opener"], "fights": _int(r["fights"]), "kills": _int(r["fight_kills"]),
                         "s_per_kill": _r(r["opener_s_per_kill"])} for r in openers],
            "builds": [{"build": b.get("build"), "spec": b.get("spec"), "from": b.get("from"),
                        "until": b.get("until"), "fights": b.get("fights"), "kills": b.get("kills"),
                        "s_per_kill": _r(b.get("s_per_kill")), "dps": _r(b.get("dps")),
                        "sources": list(dict.fromkeys(s.get("source") for s in b.get("sources") or [])),
                        **{k: b[k] for k in ("mix", "like_for_like") if b.get(k) is not None}}
                       for b in (builds or {}).get("builds") or [] if b.get("fights")],
        })
        if (fm := fight_mix(run, page_size=page_size)) is not None:
            out["mix"] = fm
        return out
    # No fight: the Recorder's combat seconds per paid kill and its pulls, that basis said.
    ks = (ask(metrics=["kill_speed_combat_s", "kill_speed_paid_kills", "kill_speed_combat_seconds"]) or [{}])[0]
    pl = (ask(metrics=["pulls", "pull_s_median"]) or [{}])[0]
    out["do"] = pick(cov, {})
    if ks.get("kill_speed_paid_kills") or pl.get("pulls"):
        out.update({"basis": "recorder", "s_per_kill": _r(ks.get("kill_speed_combat_s")),
                    "kills": _int(ks.get("kill_speed_paid_kills")),
                    "recorder": {"pulls": _int(pl.get("pulls")), "pull_s_median": _r(pl.get("pull_s_median"))}})
    return out
