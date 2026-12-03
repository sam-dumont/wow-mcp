"""Check saved directions against the same Polestar position the session plan uses."""

from __future__ import annotations

import re

from wowstats.stores import parse_t

UNVERIFIED = "Historical route advice. The current Polestar step could not be verified."

STEP = re.compile(r"\bstep\s+#?(\d+)\b", re.I)


def context(db, position: dict, state: dict) -> dict:
    if not position or not position.get("anchor_step"):
        return {}
    from . import explored

    route = {k: position.get(k) for k in ("guide", "guide_title", "anchor_step", "anchor_title", "zone", "subzone")}
    # Older saved actions have free-form locations. Recover where the player
    # actually was on the data the author could see. A nightly recomputation
    # of combat numbers does not re-author the directions based on them.
    run = explored(state.get("runs") or []) or {}
    dates = [parse_t(v) for v in (run.get("as_of") or state.get("as_of"), run.get("at")) if v]
    if dates and min(dates).year > 1:
        cutoff = min(dates).timestamp()
        # The last record might be at the inn after the quest circuit.
        # Include subzones visited in that former zone, e.g. Wild Shore
        # before returning to Booty Bay, once the player has left the zone.
        rows = db.execute(
            "WITH last_place AS (SELECT zone, subzone FROM records WHERE (zone IS NOT NULL OR subzone IS NOT NULL) "
            f"AND t <= {cutoff} ORDER BY t DESC, rec_id DESC LIMIT 1) "
            "SELECT DISTINCT p.zone, p.subzone, r.subzone FROM last_place p "
            f"LEFT JOIN records r ON r.zone = p.zone AND r.t <= {cutoff} AND r.subzone IS NOT NULL").fetchall()
        places = set()
        if rows:
            zone, subzone, _ = rows[0]
            places.update((zone, subzone))
            if zone != route["zone"]:
                places.update(r[2] for r in rows)
        # A step names its objective even when the last zone record is
        # at the inn: "Wild Shore: kill these as you meet them".
        step = db.execute(
            "SELECT r.guide, r.step, s.title FROM records r LEFT JOIN route_steps s "
            "ON s.guide=r.guide AND s.step=r.step WHERE r.kind='step' AND r.guide LIKE 'forever/%' "
            f"AND r.guide NOT LIKE 'forever/professions/%' AND r.t <= {cutoff} "
            "ORDER BY r.t DESC, r.rec_id DESC LIMIT 1").fetchone()
        if step and step[2] and (step[0], step[1]) != (route["guide"], route["anchor_step"]):
            places.add(step[2].partition(":")[0].strip())
        route["previous_places"] = sorted(p for p in places if p)
    return route


def current(route: dict) -> str | None:
    if not route or not route.get("anchor_step"):
        return None
    guide = route.get("guide_title") or route.get("zone") or route.get("guide") or "Polestar"
    title = route.get("anchor_title")
    return f"{guide}, step {route['anchor_step']}" + (f" ({title})" if title else "")


def superseded(action: dict, route: dict) -> str | None:
    """Only retire instructions that use an earlier guide step or put the
    player at a place they have left. A trip to a trainer can still stand."""
    if not action or not route:
        return None
    fields = ("do", "where", "next_step", "text", "gist")
    text = " ".join(str(action.get(k) or "") for k in fields).lower()
    directions = " ".join(str(action.get(k) or "") for k in ("where", "next_step")).lower()
    if route.get("unavailable"):
        return UNVERIFIED if any(word in text for word in ("route", "polestar", "quest loop", "guide step")) else None
    steps = STEP.findall(text)
    anchored = any(word in text for word in ("guide", "route", "polestar")) and any(
        word in text for word in ("resume", "open", "start", "continue", "next step", "current step"))
    wrong_step = anchored and steps and all(int(s) != route["anchor_step"] for s in steps)
    current_places = {str(route.get(k) or "").lower() for k in ("zone", "subzone", "guide_title")}
    left = [p for p in route.get("previous_places") or [] if p.lower() not in current_places]
    previous_route = any(re.search(rf"\b{re.escape(p.lower())}\b", directions) for p in left) and any(
        word in text for word in ("route", "quest loop", "questing", "current ", " now", "next planned"))
    if wrong_step or previous_route:
        return f"Earlier route advice. Polestar now points to {current(route)}."
    return None


def past_finding(finding: dict, route: dict) -> str | None:
    if not finding.get("action") or not route:
        return None
    row = finding.get("row") or {}
    if "route_position" in (finding.get("sql") or "") or "route_next_step" in row:
        if route.get("unavailable"):
            return UNVERIFIED
        step = row.get("route_next_step") or row.get("next_step")
        guide = row.get("route_guide") or row.get("guide")
        if (step is not None and str(step) != str(route["anchor_step"])) or (guide and guide != route.get("guide")):
            return f"Earlier route advice. Polestar now points to {current(route)}."
    return superseded(finding["action"], route)


def live(store, char: str, state: dict) -> dict:
    from wowstats.plan import facts
    from wowstats.stores import SourceError

    from . import copies

    if store is None:
        return {}
    try:
        with copies.holding():
            cp = copies.of(store, char)
            return context(cp, facts.position(cp, cp.sem), state) if cp is not None else {}
    except SourceError:
        return {"unavailable": True}
