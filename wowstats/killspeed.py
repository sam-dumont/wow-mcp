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
  the bigger pulls; or pull one at a time);
- mobs above the character's level against mobs at or below it, the same
  evidence (mobs above slower: fight mobs at or below your level).
When two rules speak, the one with the wider gap wins.

Every kill speed is read beside its mix (owner, 2026-11-30: no kill speed
without its level gap and pull mix): wowstats.fightmix, when this build has
it, gives the fights' `mix` and the like-for-like `matched` number from each
fight's context (the layer's fight_context). An older copy or layer without
it answers without them, and the page says the bare speed alone."""

from __future__ import annotations

from datetime import UTC, datetime

from wowstats import coverage

try:  # the fights' context and the matching rule (feat/fight-context)
    from wowstats import fightmix
except ImportError:  # pragma: no cover - a build before it
    fightmix = None

MIN_FIGHTS = 10  # fights on each side before a rule speaks
GAP = 0.10  # seconds per kill apart, as a share of the faster side
PAGE = 500  # the layer's MAX_LIMIT: longer lists are read a page at a time


def _iso(t) -> str | None:
    return None if t is None else datetime.fromtimestamp(float(t), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(x, n: int = 1):
    return None if x is None else round(float(x), n)


def _int(x):
    return None if x is None else int(x)


def _every(run, key: str, **q) -> list[dict]:
    """Every row of a question grouped by the numeric dimension `key`, page by
    page (tools.Metrics.every, on the copy's own `run`)."""
    out: list[dict] = []
    where = list(q.pop("where", None) or [])
    while True:
        after = [{"dimension": key, "op": ">", "value": out[-1][key]}] if out else []
        got = run({**q, "where": where + after, "order_by": [key], "limit": PAGE})
        out += [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]
        if not got["more"] or not got["rows"]:
            return out


def log_coverage(run) -> dict:
    """coverage.combatlog over the fights and the Recorder's kill records, as
    tools.combatlog_rows reads them (what the shipper says it read is the
    MCP's alone: here a log that never made a fight reads `unavailable`)."""
    got = _every(run, "fight_t", metrics=["fight_s", "fight_lines_unread"], group_by=["fight_t", "log_layout"])
    fights = [(r["fight_t"], r["fight_t"] + (r["fight_s"] or 0), r["fight_lines_unread"] or 0, r["log_layout"])
              for r in got]
    kills = [r["record_t"] for r in _every(run, "record_t", metrics=["kill_records"], group_by=["record_t"],
                                          where=[{"dimension": "kind", "op": "=", "value": "kill"}])
             if r["kill_records"]]
    return coverage.combatlog(fights, kills)


def fight_mix(run) -> dict | None:
    """{"mix", "matched"} over every fight, as wowstats.fightmix.compare reads
    them (the fights' context, read like Views.fight_builds); None when this
    build or this copy has no fight context."""
    if fightmix is None:
        return None
    import json

    try:
        rows = _every(run, "fight_t", metrics=["damage", "fight_s", "fight_active_s", "fight_kills"],
                      group_by=["fight_t", "fight_context"])
    except Exception:  # noqa: BLE001 - a layer without fight_context
        return None
    fights = [{**json.loads(r["fight_context"] or "{}"), "dur_s": r["fight_s"], "damage": r["damage"],
               "active_s": r["fight_active_s"], "kills": r["fight_kills"]} for r in rows if r["fight_t"] is not None]
    if not fights:
        return None
    return fightmix.compare([fights])[0]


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


def pick(cov: dict, pulls: dict, mobs: dict) -> dict | None:
    """The one line to do: the combat log off first, else the pull-size or
    mob-level rule with the wider gap, each only with its evidence; None
    when no rule has it. `pulls` {"one", "more"} and `mobs` {"above",
    "at"}: _side's answers."""
    if cov.get("fix"):
        return {"rule": "combatlog", "fix": cov["fix"]}
    tips = []
    gap = _apart(pulls.get("one"), pulls.get("more"))
    if gap is not None and gap >= GAP:
        faster_more = pulls["more"]["s_per_kill"] < pulls["one"]["s_per_kill"]
        if not faster_more:
            tips.append((gap, {"rule": "pull_one", **pulls}))
        elif not pulls["more"]["deaths"]:
            tips.append((gap, {"rule": "pull_more", **pulls}))
    gap = _apart(mobs.get("above"), mobs.get("at"))
    if gap is not None and gap >= GAP and mobs["above"]["s_per_kill"] > mobs["at"]["s_per_kill"]:
        tips.append((gap, {"rule": "mobs_at_level", **mobs}))
    if not tips:
        return None
    gap, tip = max(tips, key=lambda x: x[0])
    return {**tip, "gap": round(gap, 2)}


def answer(run, builds: dict | None = None) -> dict:
    """The Fights block's answer for one character's copy (`run`: the copy's
    run(query) -> {columns, rows, more}; None: no events). `builds`:
    Views.fight_builds' answer (the build in force at each fight), or None.

    {"basis": "combatlog" | "recorder" | None, "since", "until", "fights",
    "kills", "s_per_kill", "dps", "multi_share", "do", "by_level",
    "by_pull", "by_mob", "openers", "builds", "recorder", "coverage",
    "min_fights", "gap", "mix", "matched"}: `mix` and `matched` (fightmix's)
    for all fights and on each build, absent before the fight context."""
    out: dict = {"basis": None, "min_fights": MIN_FIGHTS, "gap": GAP}
    if run is None:
        return {**out, "coverage": coverage.entry("unavailable", fix=coverage.COMBATLOG_FIX), "do": None}

    def ask(**q) -> list[dict]:
        got = run({"limit": PAGE, **q})
        return [dict(zip(got["columns"], r, strict=True)) for r in got["rows"]]

    cov = log_coverage(run)
    out["coverage"] = {k: cov[k] for k in ("state", "as_of", "fix") if cov.get(k)}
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
        mobs = {"above": _side([r for r in by_mob if (r["target_level_vs_char"] or 0) >= 1]),
                "at": _side([r for r in by_mob if (r["target_level_vs_char"] or 0) <= 0])}
        out.update({
            "basis": "combatlog", "fights": _int(tot["fights"]), "kills": _int(tot["fight_kills"]),
            "since": _iso(span[0]["fight_t"]) if span else None, "until": _iso(span[-1]["fight_t"]) if span else None,
            "s_per_kill": _r(tot.get("fight_seconds_per_kill")), "dps": _r(tot.get("dps")),
            "multi_share": round(multi / known, 2) if known else None,
            "do": pick(cov, pulls, mobs),
            "by_level": [{"level": _int(r["level"]), "fights": _int(r["fights"]), "kills": _int(r["fight_kills"]),
                          "s_per_kill": _r(r["fight_seconds_per_kill"]), "dps": _r(r["dps"])} for r in by_level],
            "by_pull": [{"attackers": _int(r["attackers"]), "fights": _int(r["fights"]),
                         "kills": _int(r["fight_kills"]), "s_per_kill": _r(r["fight_seconds_per_kill"]),
                         "lowest_health_pct": _r(r["lowest_health_pct"]), "deaths": _int(r["fight_deaths"])}
                        for r in by_pull],
            "by_mob": [{"vs": _int(r["target_level_vs_char"]), "fights": _int(r["fights"]),
                        "kills": _int(r["fight_kills"]), "s_per_kill": _r(r["fight_seconds_per_kill"]),
                        "dps": _r(r["dps"])} for r in by_mob],
            "openers": [{"opener": r["opener"], "fights": _int(r["fights"]), "kills": _int(r["fight_kills"]),
                         "s_per_kill": _r(r["opener_s_per_kill"])} for r in openers],
            "builds": [{"build": b.get("build"), "spec": b.get("spec"), "from": b.get("from"),
                        "until": b.get("until"), "fights": b.get("fights"), "kills": b.get("kills"),
                        "s_per_kill": _r(b.get("s_per_kill")), "dps": _r(b.get("dps")),
                        "sources": list(dict.fromkeys(s.get("source") for s in b.get("sources") or [])),
                        **{k: b[k] for k in ("mix", "matched", "like_for_like") if b.get(k) is not None}}
                       for b in (builds or {}).get("builds") or [] if b.get("fights")],
        })
        if (fm := fight_mix(run)) is not None:
            out.update(mix=fm["mix"], matched=fm["matched"])
        return out
    # No fight: the Recorder's combat seconds per paid kill and its pulls, that basis said.
    ks = (ask(metrics=["kill_speed_combat_s", "kill_speed_paid_kills", "kill_speed_combat_seconds"]) or [{}])[0]
    pl = (ask(metrics=["pulls", "pull_s_median"]) or [{}])[0]
    out["do"] = pick(cov, {}, {})
    if ks.get("kill_speed_paid_kills") or pl.get("pulls"):
        out.update({"basis": "recorder", "s_per_kill": _r(ks.get("kill_speed_combat_s")),
                    "kills": _int(ks.get("kill_speed_paid_kills")),
                    "recorder": {"pulls": _int(pl.get("pulls")), "pull_s_median": _r(pl.get("pull_s_median"))}})
    return out
