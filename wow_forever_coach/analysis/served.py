"""What the views and tools show from the kept state: the full answer, the shared page's part,
and when the last analysis ran.
"""

from __future__ import annotations

from wow_forever_coach.analysis import keeping, schedule, statefiles

RUN_KEYS = ("at", "kind", "by", "via", "driver", "passes", "coverage", "lanes", "findings", "clashes",
            "feasibility", "new", "confirmed", "faded", "revalidate", "carried_over", "manifest", "dropped",
            "retired", "cut", "resumed", "refused", "seconds_total")


def explored(runs: list[dict]) -> dict | None:
    """The last run that explored: a client's run or the server's own
    (wow_forever_coach.mcp.auto). Runs kept before `kind` existed carry none: one
    that found something new and isn't a recheck is a client run."""
    return next((r for r in reversed(runs or []) if r.get("kind") in ("client", "server")
                 or (r.get("new") is not None and r.get("kind") not in ("recheck",))), None)


def last_refresh(state: dict) -> dict | None:
    """When the character's analysis was last refreshed, and by whom: its
    last finished run that explored (a nightly recheck isn't one). None:
    no refresh on record. The server's timer counts from it."""
    r = explored(state.get("runs") or [])
    if r is None:
        return None
    by = r.get("by") or ("server" if r.get("kind") == "server" else "player")
    return {"at": r.get("at"), "by": by, "via": r.get("via") or ("auto" if by == "server" else "client")}


def made_on(state: dict) -> int | None:
    """The prepared data's version the character's last analysis was made
    on: prep_version in the manifest of its last run that explored. None:
    no such run, or one kept before a run recorded its manifest (never
    guessed)."""
    r = explored(state.get("runs") or [])
    m = (state.get("manifests") or {}).get((r or {}).get("manifest") or "") or {}
    v = m.get("prep_version")
    return v if isinstance(v, int) else None


def names_mark(finding: dict) -> dict:
    """The `untrusted` field of a finding whose text may hold another
    player's name: its evidence reads a table with a name column
    (prep.NAME_COLUMNS), itself, under a view, or through a metric of a
    model on one, so a placeholder ({player}) renders the name into the
    text. By table, as a query's answer is marked (drive.names_note): the
    text is rendered again at every run, and the mark doesn't depend on
    what it holds today. A finding's SQL was read by no runner here, so
    its relations are the ones its text names (semantic.relations_in)."""
    from . import prep, semantic

    read = semantic.relations_in((finding or {}).get("sql") or "")
    mq = (finding or {}).get("metric_query")
    if isinstance(mq, dict):
        by = {m["name"]: m for m in semantic.catalogue()["metrics"]}
        models = semantic.spec()
        for n in mq.get("metrics") or []:
            m = by.get(semantic.kept_name(n)) if isinstance(n, str) else None
            read |= {models[mo]["table"] for mo in ((m.get("models") or [m["model"]]) if m else [])}
    return {"untrusted": prep.NAMES_NOTE} if semantic.reads(read) & set(prep.NAME_COLUMNS) else {}


# What the page says on a finding marked to revalidate, in the player's
# words: its reasons (version tags) stay in `revalidate.why`, for the detail.
HELD = "From an earlier analysis: not checked again since the data changed"


def _now_or_past(f: dict, level: int | None, professions: dict | None = None) -> dict:
    """A kept finding as a reader shows it: one marked to revalidate is
    held (its action waits, like its nudges: HELD); one on a fact about a
    level the character has left, or on a profession whose rank or cap has
    moved since (lanes.moved), is an observation (lanes.past)."""
    from . import lanes

    sql = str(f.get("sql") or "")
    fid = sql[len(lanes.PREFIX):] if sql.startswith(lanes.PREFIX) else None
    gone = lanes.past(fid, [f.get("row")], level) if fid else None
    if fid and not gone and (why := lanes.moved(fid, [f.get("row"), *(f.get("rows") or [])], professions)):
        f = {**f, "action": None, "observation": True, "past": why, "moved": True}
    if gone:
        f = {**f, "action": None, "observation": True, "past": gone}
    if f.get("revalidate"):
        f = {**f, "held": HELD}
    return f


def answer(env: dict, char: str, tier: str = "full", *, route_for=None, professions: dict | None = None) -> dict:
    """GET /api/analysis: one character's kept state for the full view, or
    the server-built cards and the time per level (tier "zogzog")."""
    from . import routeadvice

    s = statefiles.load_state(env, char) if char else {}
    if not s:
        return {"available": False, "why": "no analysis yet" if statefiles.state_dir(env) else "analysis off"}
    route = (route_for(s) or {}) if route_for and s.get("findings") else {}
    if tier == "zogzog" and not route:
        # The share port reads saved text alone. Only share actionable
        # directions when their guide position can be checked.
        route = {"unavailable": True}
    findings = []
    past_route = False
    moved = set()
    for f in keeping.rank((s.get("findings") or {}).values()):
        f = _now_or_past(f, s.get("level"), professions)
        if f.get("moved"):
            moved.add(f.get("key"))
        if why := routeadvice.past_finding(f, route):
            past_route = True
            f = {**f, "action": None, "observation": True, "past": why}
        findings.append(f)
    runs = s.get("runs") or []
    last = runs[-1] if runs else {}
    # Pattern lines describe: never shared (a state kept by an older run
    # may still mark some). Nudges are screened again with today's rules: one
    # kept by an older run (that called the character "he", or was shared as
    # a short gist) stops being shared without a rerun.
    # A line resting on a finding that awaits revalidation (or is doubtful,
    # or gone) is held on every tier, from the findings as they are now.
    lines = keeping.standing(s, route, moved)
    patterns = [{**p, "shareable": False} for p in lines["patterns"]]
    nudges = lines["nudges"]
    if tier == "zogzog":
        # No model-written text: the server-built cards (module docstring).
        return {"available": True, "char": s.get("char"),
                "nudges": [n["share_card"] for n in nudges
                           if n.get("screen") == "card" and n.get("share_card")][:4],
                "time_budget": [{k: r.get(k) for k in ("level", "online_s", "instance_s", "taxi_s", "dead_s",
                                                       "afk_s", "planned_s")} for r in s.get("time_budget") or []]}
    explored_run = explored(runs)
    # A finding that may hold another player's name says so, and so does a
    # line that quotes its row and the answer that carries them: first, as
    # the People list's answers do.
    named = {f.get("key"): names_mark(f) for f in findings}
    note = next((m for m in named.values() if m), {})

    def quoted(line: dict) -> dict:
        return note if any(named.get(k) for k in line.get("findings") or []) else {}

    return {**note, "available": True, "char": s.get("char"), "updated": s.get("updated"),
            **({"current_route": routeadvice.current(route),
                "route_changed": past_route or any(n.get("reason") == "earlier route" for n in lines["on_hold"])}
               if route else {}),
            **({"as_of": s["as_of"]} if s.get("as_of") else {}),
            "newest_event": s.get("newest_event"),
            "findings": [named[f.get("key")] |
                         {k: f.get(k) for k in ("key", "title", "text", "action", "observation", "sql", "kb", "row",
                                                "rows", "constants", "doubtful", "reconciles", "relevance", "effect",
                                                "sample", "weight", "score", "confirmations", "first_seen",
                                                "last_confirmed", "last_checked", "misses", "manifest",
                                                "revalidate", "unbound_numbers", "unrendered", "carried_over",
                                                "past", "held")}
                         # The data it last held on; absent on one kept before that was recorded.
                         | ({"as_of": f["as_of"]} if f.get("as_of") else {})
                         | ({"carried_note": keeping.carried_note(f)} if keeping.carried_note(f) else {})
                         for f in findings],
            # Checked: rechecked under the definitions they were judged
            # with. The rest wait for an analysis to judge them again.
            "checked": sum(1 for f in findings if not f.get("revalidate")),
            "to_revalidate": sum(1 for f in findings if f.get("revalidate")),
            "nudges": [quoted(n) | {k: n.get(k) for k in ("text", "gist", "where", "blocked_by", "next_step",
                                                          "findings", "shareable", "verdict", "at_level",
                                                          "constraints")}
                       for n in nudges],
            "patterns": [quoted(p) | p for p in patterns], "on_hold": lines["on_hold"],
            "time_budget": s.get("time_budget") or [],
            "refresh": schedule.refresh_policy(env),
            # `build`: the manifest of that run, under the run it belongs to. It names the prepared
            # data's version that run had, which an upgrade since has moved: what the server serves
            # now is analysis_status.version.now and the "now" side of every finding's `revalidate`.
            "last_run": {k: last.get(k) for k in RUN_KEYS}
            | {"build": (s.get("manifests") or {}).get(last.get("manifest") or "")},
            "last_analysis": {k: explored_run.get(k) for k in RUN_KEYS} if explored_run else None,
            "runs": [{k: r.get(k) for k in ("at", "kind", "driver", "new", "confirmed", "faded", "revalidate",
                                            "carried_over", "seconds_total")}
                     for r in runs[-14:]], "kb": s.get("kb")}


def shared(env: dict) -> dict:
    """The /zogzog/ shape of every character with a kept analysis."""
    chars = {}
    for c in statefiles.characters(env):
        a = answer(env, c, "zogzog")
        if a.get("available"):
            chars[a["char"]] = a
    return {"available": bool(chars), "chars": chars}
