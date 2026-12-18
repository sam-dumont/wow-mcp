"""What happens to findings between analyses: their weight, rank and cap, keeping a new one,
the nightly recheck that runs each again on today's data, binding nudges and pattern lines to
the findings they rest on, and what a nudge waits for.
"""

from __future__ import annotations

import math
import re

from wow_forever_coach import __version__
from wow_forever_coach.analysis import statefiles

MIN_WEIGHT = 0.25
MAX_WEIGHT = 3.0
MAX_KEPT = 40

# Findings kept without a manifest were judged by 0.6 (or a 0.7.0 release
# candidate before the manifest): recheck() carries them over once.
CARRIED_FROM = "0.6"


def carried_note(f: dict) -> str | None:
    """The one line the page and play_analysis show on a carried-over finding."""
    c = f.get("carried_over") or {}
    if not c.get("held"):
        return None
    return f"Numbers recomputed under {c.get('to')}, first judged under {c.get('from')}."


def score(f: dict) -> float:
    """Effect (played minutes concerned), sample size and relevance, times
    the weight earned over runs."""
    eff = math.log1p(float(f.get("effect") or 0) / 60.0) + 1.0
    smp = min(1.0, math.sqrt(float(f.get("sample") or 1) / 5.0))
    return round(float(f.get("weight", 1.0)) * int(f.get("relevance") or 1) * eff * smp, 4)


def rank(findings) -> list[dict]:
    """The order findings are kept in under the cap and shown in: the ones
    judged under today's definitions first, then the ones marked
    `revalidate`, each group by score. A marked finding's weight is frozen
    (the recheck doesn't run it, so it neither fades nor is confirmed): by
    score alone forty of them, at the weight of their old confirmations,
    stood above every finding of a finished run, and the cap cut that run's
    twenty-four (2026-11-30: a run that said "kept 24" changed nothing the
    player saw)."""
    return sorted(findings, key=lambda f: (bool(f.get("revalidate")), -float(f.get("score") or 0)))


def capped(kept: dict) -> tuple[dict, list[str]]:
    """The findings kept, MAX_KEPT at most, scored and in rank's order; and
    the keys the cap cut."""
    for f in kept.values():
        f["score"] = score(f)
    ranked = rank(kept.values())
    return {f["key"]: f for f in ranked[:MAX_KEPT]}, [f["key"] for f in ranked[MAX_KEPT:]]


def data_mark(db) -> str:
    """Which play the build read: the source events (prep.input_mark), never
    what prep, the gear scoring or a setting derived from them. A finding
    gains support only when this moved since its last support: the same
    data checked again is still applicable, not more proven (external review
    of 0.7.0-rc.5: every nightly recheck raised the weight of findings whose
    data hadn't changed). Review 6: it counted the prepared tables' rows, so
    a WEIGHTS change (other upgrade candidates) or a prep change read as new
    play; a definition change is the manifest's, "to revalidate"."""
    return MARK_PREFIX + str((db.execute("SELECT value FROM meta WHERE key='input_mark'").fetchone() or [""])[0])


# A support mark read from the source events. One without it was made from
# the prepared tables (before review 6): comparing the two would read every
# finding's next recheck as new play.
MARK_PREFIX = "src:"


def _support(f: dict, old: dict | None, mark: str | None, now: str, as_of: str | None = None) -> bool:
    """A finding that holds: still applicable now; better supported (weight,
    confirmations) only on data its last support didn't see. True when it
    gained support. `as_of`: the newest event of the build it held on
    (wow_forever_coach.eventcache), left out when unknown, never guessed."""
    f["last_checked"] = now
    if as_of:
        f["as_of"] = as_of
    else:
        f.pop("as_of", None)
    was = (old or {}).get("support_mark")
    if old is not None and mark is not None and (was == mark or (was and not str(was).startswith(MARK_PREFIX))):
        # The same play, or a mark of the old kind: what it saw can't be
        # compared, so today's play counts as seen, with no weight for it.
        for k in ("weight", "confirmations", "last_confirmed"):
            if k in old:
                f[k] = old[k]
        f["support_mark"] = mark
        return False
    f["confirmations"] = int((old or {}).get("confirmations", 0)) + (1 if old else 0)
    f["weight"] = round(min(MAX_WEIGHT, float((old or {}).get("weight", 0.5)) + 0.5), 4)
    f["last_confirmed"] = now
    if mark is not None:
        f["support_mark"] = mark
    return True


def keep(kept: dict, got: dict, now: str, mark: str | None = None, as_of: str | None = None) -> bool:
    """Store a verified finding with its bookkeeping; True when new. `mark`:
    data_mark of the data it was judged on, `as_of` its newest event."""
    old = kept.get(got["key"])
    got["first_seen"] = (old or {}).get("first_seen", now)
    _support(got, old, mark, now, as_of)
    got["misses"] = 0
    for mark in ("doubtful", "reconciles"):  # a clash's verdict stands until a new synthesis
        if old and mark in old and mark not in got:
            got[mark] = old[mark]
    kept[got["key"]] = got
    return old is None


def recheck(kept: dict, ro, now: str, info: dict, duck=None, mark: str | None = None,
            build: dict | None = None, builds: dict | None = None, as_of: str | None = None,
            facts=None) -> None:
    """Every kept finding on today's data, in place: one that holds is still
    applicable, and gains weight only when `mark` (data_mark) moved since
    its last support; one that doesn't fades and goes under MIN_WEIGHT. A finding
    judged on DuckDB (play_sql and query_metric since 0.7) re-runs there
    (`duck()` gives that runner, None when DuckDB isn't installed: the
    finding waits, unchanged); one kept before runs on SQLite, its dialect.

    `build`: today's manifest, `builds` the kept ones by id. A finding judged
    under other definitions (manifest.changed) isn't run: it is marked
    `revalidate` (since when, why), counted apart, and keeps its weight.

    A finding kept before manifests existed (0.6) is carried over once
    instead: its SQL runs on today's build, and if it holds it takes today's
    manifest and `carried_over`, with no weight gained for it (support only
    grows on new data). If it doesn't, it fades like any other. Either way
    it isn't tried again: a later definition change, or a failed carry-over
    still without a manifest, is "to revalidate" like any other finding.
    Without it, a friend who rarely plays would see every old finding "to
    revalidate" for weeks, until the next analysis.

    A finding that cites a lane's fact (engine "fact") re-runs on that
    night's facts: `facts()` gives their runner (lanes.Runner over a pack
    of today's build), None when it can't: the finding waits, unchanged.

    The semantic model counts only through the definitions a finding reads
    (`semantic_reads`, wow_forever_coach.analysis.definitions): a metric it doesn't
    read can be added or changed and it rechecks as before. One kept before
    that adopts its names when its build has today's whole-file hash
    (exact), else the whole file decides, once: it is to revalidate until
    proposed again. One whose definitions hold again (a rollback, an
    adoption) is no longer to revalidate."""
    from . import definitions, manifest, verify

    for key, f in list(kept.items()):
        if f.get("unbound_numbers"):
            # Its text says numbers nothing re-renders: rechecking the query
            # would call stale words checked. It waits for an analysis.
            judged = (builds or {}).get(f.get("manifest") or "") if f.get("manifest") else None
            other = manifest.changed(judged, build, f) if build is not None and f.get("manifest") else []
            statefiles._mark_unbound(f, now, other)
            info["revalidate"] = info.get("revalidate", 0) + 1
            continue
        carry = build is not None and not f.get("manifest") and "carried_over" not in f
        if build is not None and not carry:
            judged = (builds or {}).get(f.get("manifest") or "")
            definitions.adopt(f, judged, build)
            why_not = manifest.changed(judged, build, f)
            if why_not:
                f["revalidate"] = {"since": (f.get("revalidate") or {}).get("since") or now, "why": why_not}
                info["revalidate"] = info.get("revalidate", 0) + 1
                continue
        runner = ro
        if f.get("engine") in ("duckdb", "fact"):
            make = duck if f["engine"] == "duckdb" else facts
            runner = make() if make is not None else None
            if runner is None:
                continue
        upd, why = verify.recheck(f, runner)
        if carry:
            f["carried_over"] = {"from": CARRIED_FROM, "to": __version__, "at": now, "held": upd is not None}
            if upd is not None:
                upd["carried_over"], upd["manifest"], upd["last_checked"] = f["carried_over"], build["id"], now
                if as_of:
                    upd["as_of"] = as_of
                else:
                    upd.pop("as_of", None)
                upd["semantic_reads"] = definitions.of(upd)
                upd.setdefault("support_mark", mark)  # what the old support saw is unknown: count today's as seen
                upd.pop("revalidate", None)
                upd.pop("miss_why", None)
                kept[key] = upd
                info["carried_over"] = info.get("carried_over", 0) + 1
                continue
        if upd is None:
            f["misses"] = int(f.get("misses", 0)) + 1
            f["weight"] = round(float(f.get("weight", 1.0)) * 0.5, 4)
            f["last_miss"], f["miss_why"] = now, why
            info["faded"] += 1
            if f["weight"] < MIN_WEIGHT:
                kept.pop(key)
                info["dropped"].append(f"{key}: faded ({why})")
            continue
        gained = _support(upd, f, mark, now, as_of)
        upd.pop("miss_why", None)
        if build is not None:  # it ran under today's manifest: its definitions hold today
            upd.pop("revalidate", None)
        kept[key] = upd
        k = "confirmed" if gained else "still"
        info[k] = info.get(k, 0) + 1


LINE_PARTS = ("text", "gist", "where", "blocked_by", "next_step")


def bind(lines: list[dict], kept: dict, level: int | None, dropped: list, what: str) -> list[dict]:
    """Nudges and patterns say things about numbers (a level, a count): a
    stored line must not go stale between runs. The client writes them with
    `{column}` placeholders, filled from the re-run row of the findings the
    line cites; the template is kept (`tpl`) and rendered again at every run.
    A line without placeholders that names the level it was written at
    ("well behind level 32") goes once the character is past it. Lines that
    quote nothing stay as they are."""
    from . import verify

    out = []
    for line in lines:
        tpl = line.get("tpl") or {p: str(line[p]) for p in LINE_PARTS if line.get(p)}
        row: dict = {}
        units: dict = {}
        for k in line.get("findings") or []:
            for col, v in ((kept.get(k) or {}).get("row") or {}).items():
                row.setdefault(col, v)
        gone = ""
        if any(verify.PLACEHOLDER.search(t) for t in tpl.values()):
            if any(m.group(1) not in row for t in tpl.values() for m in verify.PLACEHOLDER.finditer(t)):
                gone = "a placeholder has no value in the findings it cites"
            else:
                # Each value's unit from the finding whose row gave it.
                for k in line.get("findings") or []:
                    f = kept.get(k) or {}
                    fu = verify.finding_units(f) if f.get("sql") else {}
                    for col in (f.get("row") or {}):
                        units.setdefault(col, fu.get(col))
                try:
                    line.update({p: verify.render(t, row, None, units) for p, t in tpl.items()})
                    line["tpl"] = tpl
                except verify.UnitError:
                    gone = "a percent placeholder reads a value with no declared unit"
        else:
            written = line.get("written_level")
            if written is None:
                line["written_level"] = level
            elif level is not None and level > written and any(
                    re.search(rf"(?<![\w.]){written}(?![\w.])", t) for t in tpl.values()):
                gone = f"it was written at level {written}"
        if line.get("verdict") == "at_level" and level is not None and (line.get("at_level") or 0) <= level:
            line["verdict"], line["at_level"] = "now", None
        if gone:
            dropped.append(f"{what} \"{str(line.get('text') or '')[:60]}\": {gone}")
        else:
            out.append(line)
    return out


def held_on(line: dict, findings: dict) -> list[str]:
    """The findings a nudge or pattern line cites that can't back it today:
    awaiting revalidation (judged under other definitions), doubtful, or no
    longer kept. [] when the line stands. A line that names no finding
    stands on nothing: held on "(none)". Review 6: a definition change
    marked the finding and left the nudge on it in "What to do"."""
    keys = [k for k in line.get("findings") or [] if isinstance(k, str)]
    if not keys:
        return ["(none)"]
    return [k for k in keys if k not in findings or findings[k].get("revalidate") or findings[k].get("doubtful")]


def standing(state: dict, route: dict | None = None, moved: set | frozenset = frozenset()) -> dict:
    """The kept lines every reader shows, by one rule (held_on): `nudges`
    and `patterns` that stand on findings judged under today's definitions,
    and `on_hold`, the others ({kind, text, waits_on}), which come back
    once an analysis judges their findings again. Read at output time, on
    the findings as they are now: a state saved before a finding was marked
    shows no held line either. The page, the MCP's play_analysis and
    whats_new, the plan's facts and the /zogzog/ bundle all go through it."""
    from . import routeadvice

    findings = state.get("findings") or {}
    past = {k for k, f in findings.items() if routeadvice.past_finding(f, route or {})}
    out: dict = {"nudges": [], "patterns": [], "on_hold": []}
    for kind, lines in (("nudge", state.get("nudges")), ("pattern", state.get("patterns"))):
        for line in lines or []:
            if not isinstance(line, dict):
                continue
            waits = held_on(line, findings)
            if waits:
                out["on_hold"].append({"kind": kind, "text": line.get("text"), "waits_on": waits})
            elif kind == "nudge" and moved.intersection(line.get("findings") or []) \
                    and not past.intersection(line.get("findings") or []):
                # Its finding's facts moved since the run (a profession trained, a level left): held until the
                # next analysis, never served as a to-do.
                out["on_hold"].append({"kind": kind, "text": line.get("text"), "reason": "facts moved",
                                       "waits_on": sorted(moved.intersection(line.get("findings") or []))})
            elif kind == "nudge" and (routeadvice.superseded(line, route or {})
                                      or past.intersection(line.get("findings") or [])):
                out["on_hold"].append({"kind": kind, "text": line.get("text"),
                                       "reason": "route unavailable" if route.get("unavailable") else "earlier route",
                                       "current_route": routeadvice.current(route)})
            else:
                out[kind + "s"].append({k: v for k, v in line.items() if k != "on_hold"})
    return out


def feasible(raw: list, level: int | None, kb_has, dropped: list | None = None) -> tuple[list[dict], dict]:
    """The synthesis' feasibility verdicts, checked: a nudge whose verdict is
    not_relevant goes; at_level at or under the current level is now; a
    constraint's KB ids must exist (unknown ones are dropped, and a nudge
    whose constraints are left with none is unchecked and goes). Returns
    (nudges, counts per verdict); why each one went is added to `dropped`."""
    counts = {"now": 0, "at_level": 0, "not_relevant": 0, "unchecked": 0}
    out = []
    for n in raw:
        if not isinstance(n, dict):
            continue
        verdict = n.get("verdict") if n.get("verdict") in ("now", "at_level", "not_relevant") else "unchecked"
        at = n.get("at_level") if isinstance(n.get("at_level"), int) else None
        cons = []
        for c in n.get("constraints") or []:
            if isinstance(c, dict):
                ids = [str(i) for i in c.get("kb") or [] if kb_has is None or kb_has(str(i))]
                if ids:
                    cons.append({"what": str(c.get("what") or "")[:200], "kb": ids})
        if n.get("constraints") and not cons:
            verdict = "unchecked"
        if verdict == "at_level" and (at is None or (level is not None and at <= level)):
            verdict = "now" if at is not None else "unchecked"
        counts[verdict] += 1
        if verdict in ("not_relevant", "unchecked") or len(out) >= 5:
            if dropped is not None:
                why = {"not_relevant": "its verdict is not_relevant",
                       "unchecked": "no verdict, or none of its constraints' KB ids exist"}.get(
                    verdict, "five nudges at most")
                dropped.append(f"nudge \"{str(n.get('text') or '')[:60]}\": {why}")
            continue
        out.append({"text": str(n.get("text") or "")[:500], "gist": str(n.get("gist") or "")[:200],
                    **{p: str(n.get(p) or "")[:300] for p in ("where", "blocked_by", "next_step")},
                    "findings": [str(k) for k in n.get("findings") or []], "verdict": verdict,
                    "at_level": at if verdict == "at_level" else None, "constraints": cons})
    return out, counts
