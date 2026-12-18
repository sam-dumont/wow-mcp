"""What an option the player's model describes would pay: hours and XP,
each number with where it comes from, and what it gives up against the
route over the same time (North Star, "Any question": it can ask "what if").

`price(inp, hours, options, wish, coverage)` prices up to MAX_OPTIONS
options. An option is {label, parts}: parts run in order, each starting
where the one before ended. Parts:

- `route` {minutes?}: the estimator's own step loop (estimate.Blocks,
  route_blocks, level_blocks) from the level and step the option is at,
  for `minutes` of the budget or what is left of it;
- `dungeon` {name, legs?, group_wait_min?}: one more run's legs, from the
  same estimate the Dungeons panel shows (dungeonview.gain_named), any
  subset of pickup, travel_to, group, inside, travel_back, handin;
- `other` {what, minutes}: the time as given, its gain unpriced.

Any other part (`travel`, `buy`: later steps) comes back with `cant_price`,
never an error. With no options the answer is the server's: `o0`, the
route for the budget (the numbers estimate() gives), and the best dungeon
trip as a runner-up (`runners`: how many; plan_session asks for RUNNERS).
`o0` is always priced and first: `vs_default` is the XP it gives over the
same seconds as each option.

Every number is {v, t, b}: the value, as the page writes it, and a key of
`bases` (kind measured, rule, model, assumed, given or unknown). A basis on
a fallback names the source that would lift it with its coverage state and
fix (wow_forever_coach.coverage). No XP-per-hour rate is quoted: XP over a stretch of
time only. Nothing is stored, and `wish` is echoed, never read.
"""

from __future__ import annotations

import difflib

from wow_forever_coach import classguide, route
from wow_forever_coach.durations import dur
from wow_forever_coach.plan.dungeonview import gain_named, known_areas

from . import dungeongain as G
from . import estimate as E

MAX_OPTIONS = 4
RUNNERS = 2  # plan_session's runners-up beside the route
MAX_PARTS = 6
LABEL_CHARS = 80
WHAT_CHARS = 80
WISH_CHARS = 300
PARTS = ("route", "dungeon", "other")
LATER = ("travel", "buy")  # parts of the design's later steps
LEGS = ("pickup", "travel_to", "group", "inside", "travel_back", "handin")
XP_LEGS = ("pickup", "inside", "handin")  # prerequisites are handed in on the pickup leg
TRIP_KEY = {"pickup": "pickup_s", "travel_to": "travel_to_s", "group": "lfg_s", "inside": "inside_s",
            "travel_back": "travel_back_s", "handin": "handin_s"}
KINDS = ("measured", "rule", "model", "assumed", "given", "unknown")


# ---------------------------------------------------------------- numbers and bases


def _signed(v, fmt) -> str:
    return ("-" if v < 0 else "") + fmt(abs(v))


def num(v, unit: str, b: str, signed: bool = False) -> dict:
    """{v, t, b}: `t` as the page writes it (1h01, 6,330, 46.6; a count is its
    own text); v None is unknown."""
    if v is None:
        return {"v": None, "b": b}
    if unit == "n":
        return {"v": v, "b": b}
    fmt = {"s": lambda x: dur(x, minute=True), "xp": lambda x: f"{round(x):,}", "level": E.flevel,
           "n": lambda x: str(round(x))}[unit]
    t = (("+" if v > 0 else "") + _signed(v, fmt)) if signed else _signed(v, fmt)
    return {"v": v, "t": t, "b": b}


class Bases:
    """The one `bases` map of an answer. `fallback` adds, to a basis on a
    lower rung, the source that would lift it with its state and fix as
    wow_forever_coach.coverage gives them (none when that source is complete)."""

    def __init__(self, coverage: dict | None):
        self.cov = coverage
        self.out: dict[str, dict] = {}

    def add(self, key: str, kind: str, missing: str | None = None, **fields) -> str:
        assert kind in KINDS, kind
        if key not in self.out:
            e = {"kind": kind, **{k: v for k, v in fields.items() if v is not None}}
            m = self.missing(missing) if missing else None
            if m:
                e["missing"] = m
            self.out[key] = e
        return key

    def missing(self, src: str) -> dict | None:
        if self.cov is None:
            return {"source": src}
        c = self.cov.get(src) or {"state": "unknown"}
        if c.get("state") == "complete":
            return None
        return {"source": src, "state": c.get("state"), **({"fix": c["fix"]} if c.get("fix") else {})}


def _cant(what: str, why: str, **more) -> dict:
    return {"what": what, "why": why, **more}


# ---------------------------------------------------------------- the pricing context


class Ctx:
    """The inputs once: the pace, the route's steps, the dungeon list."""

    def __init__(self, inp: dict, coverage: dict | None):
        self.inp = inp
        self.p = E.pace(inp)
        self.bases = Bases(coverage)
        self.by_level = not inp.get("route_ahead")
        self.clock = E.clock_mode(inp, self.p)
        self.stops = self.p["stops"]["share"]
        self.kill_share = E.rested_share(inp)
        self._dl: list[dict] | None = None

    def dl(self) -> list[dict]:
        """estimate.dungeons: the planner's list, the panel's estimate per dungeon."""
        if self._dl is None:
            self._dl = E.dungeons(self.inp, self.p, E.mounts(self.inp, self.p))
        return self._dl

    def dungeon(self, name: str) -> tuple[dict | None, dict | None]:
        """(the list's entry or None, the gain): the list's own gain when it
        has the dungeon, the same estimate by name otherwise."""
        k = E.dkey(name)
        d = next((d for d in self.dl() if E.dkey(d["name"]) == k), None)
        if d is not None and d.get("gain"):
            return d, d["gain"]
        return d, gain_named(self.inp, name, *E.recent_pace(self.inp, self.p))

    def known_dungeons(self) -> list[str]:
        return sorted({a["name"] for a in known_areas().values()} | {d["name"] for d in self.dl()})


class State:
    """Where an option is: seconds used, level and XP, rested pool, next
    route step, and whether a dungeon's kills came before (they spend no
    rested XP here)."""

    def __init__(self, inp: dict):
        self.s: float | None = 0.0
        self.lv, self.x = inp["level"], float(inp["xp"])
        self.start = (self.lv, self.x)
        self.level_known = True
        self.rested = float(inp.get("rested_xp") or 0)
        self.step = 0
        self.after_dungeon = False


# ---------------------------------------------------------------- route


def _route_bases(c: Ctx) -> tuple[str, str]:
    """(played time, XP) basis keys for a route part. The unplanned stops
    the time leaves out and the rested bonus the XP counts ride along as
    `stops` and `rested`, each with its own kind."""
    p, B = c.p, c.bases
    st = p["stops"]
    stops = ({"kind": "measured", "share": st["share"], "n": st["n"], "source": "recorder"} if st["n"] else
             {"kind": "assumed", "share": 0, "why": "no session to measure them", "missing": B.missing("recorder")})
    burn = c.inp.get("rested_burn") or {}
    rested = ({"kind": "measured", "per_kill_xp": burn["per_kill_xp"], "n": burn.get("intervals"),
               "source": "recorder"} if burn.get("per_kill_xp") is not None else
              {"kind": "assumed", "per_kill_xp": 0, "why": "rested use not measured", "missing": B.missing("recorder")})
    stops = {k: v for k, v in stops.items() if v is not None}
    rested = {k: v for k, v in rested.items() if v is not None}
    if c.clock:
        played = B.add("route.clock", "rule", "recorder", what="Polestar's time per level, none of yours timed",
                       source=_route_source(), calibration=p["calibration"]["factor"], stops=stops)
        xp = B.add("route.xp.unknown", "unknown", "recorder", why="no level of yours timed: the route's clock "
                   "gives levels, not XP", would_need="one finished level with Polestar on")
    elif c.by_level:
        xph = p["xp_per_hour"]
        played = xp = B.add("route.levels", "measured", "recorder", what="your XP over your last levels, breaks "
                            "included", n=xph["n"], levels=xph["levels"], source="polestar", stops=stops,
                            rested=rested)
    else:
        o = p["overall"]
        if o["n"] >= E.MIN_STEPS:
            played = B.add("route.pace", "measured", what="your time over Polestar's, per kind of step",
                           factor={k: p[k]["factor"] for k in E.KINDS}, n=o["n"], source="recorder",
                           calibration=p["calibration"] if p["calibration"]["n"] else None, stops=stops)
        else:
            played = B.add("route.times", "rule", "recorder", what="Polestar's time per step, too few of yours "
                           "timed", n=o["n"], source=_route_source(), stops=stops)
        if p["questing"].get("xp_per_hour") is not None:
            xp = B.add("route.xp", "measured", what="your XP per kind of step", n=o["n"], source="recorder",
                       rested=rested)
        elif p["xp_per_hour"]["value"]:
            xp = B.add("route.xp.levels", "measured", "recorder", what="your XP over your last levels on questing "
                       "steps; travel and town pay none unless measured", n=p["xp_per_hour"]["n"],
                       source="polestar", rested=rested)
        else:
            xp = B.add("route.xp.clock", "rule", "recorder", what="a level's XP over Polestar's time for it",
                       source=_route_source(), rested=rested)
    return played, xp


def _route_source() -> str | None:
    ref = route.reference()
    v = (getattr(ref, "polestar", None) or {}).get("version") if ref.available else None
    return f"Polestar {v} route reference" if v else "Polestar's route reference"


def _price_route(c: Ctx, st: State, part: dict, budget: float) -> dict:
    B = c.bases
    out: dict = {"do": "route", "cant_price": []}
    minutes = _given(part.get("minutes"))
    if part.get("minutes") is not None and (minutes is None or minutes < 0):
        out["cant_price"].append(_cant("minutes", "not a number of minutes"))
        minutes = None
    if minutes is not None:
        span = minutes * 60
        s_b = B.add("given", "given", what="your hours and minutes")
    elif st.s is None:
        out["s"] = num(None, "s", B.add("time.unknown", "unknown", why="a part before it has no time",
                                         would_need="a time for each part"))
        out["cant_price"].append(_cant("route", "it fills what is left of the hours, and a part before it has no "
                                                "time"))
        st.level_known = False
        return out
    else:
        span = max(0.0, budget - st.s)
        s_b = B.add("given", "given", what="your hours and minutes")
    if st.lv >= classguide.MAX_LEVEL or E.nothing_to_plan(c.inp, c.p):
        out["s"] = num(round(span), "s", s_b)
        out["xp"] = num(None, "xp", B.add("route.none", "unknown", "polestar", why="nothing to price the route "
                                          "from" if st.lv < classguide.MAX_LEVEL else "the level cap: no XP",
                                          would_need="one finished level with Polestar on"))
        out["cant_price"].append(_cant("route", "no route step, level time or route clock for this level"
                                       if st.lv < classguide.MAX_LEVEL else "the level cap"))
        _advance(st, span)
        return out
    played_b, xp_b = _route_bases(c)
    if st.after_dungeon and st.rested > 0 and not c.clock:
        out["risk"] = [{"rested_before_dungeon": num(round(st.rested), "xp", B.add(
            "rested.kept", "model", what="rested XP before the dungeon, as if its kills spent none"))}]
    play = span * (1 - c.stops)
    here = {**c.inp, "level": st.lv, "xp": st.x}
    ses = E.Blocks(here, c.p, play, route_mode=c.clock, kill_share=c.kill_share, level=st.lv, xp=st.x,
                   rested=st.rested)
    if c.by_level:
        E.level_blocks(here, c.p, play, ses.add, ses.now, c.clock)
    else:
        ahead = (c.inp.get("route_ahead") or [])[st.step:]
        st.step += E.route_blocks(c.p, E.step_groups({**c.inp, "route_ahead": ahead}, c.p)[1], ses)
    bl = ses.blocks
    if bl and not c.by_level:
        out["what"] = f"{bl[0]['title'].split(':')[0]}: steps {bl[0]['step_from']} to {bl[-1]['step_to']}"
    elif bl:
        out["what"] = f"{bl[0]['title']}" + (f" to {bl[-1]['title']}" if len(bl) > 1 else "")
    xp = None if c.clock else round(sum(b["xp"] + b["rested_bonus"] for b in bl))
    # s: the part's share of the budget; played_s: the steps' time in it at
    # your pace (less the unplanned stops; the route stops at a step's end).
    out.update(s=num(round(span), "s", s_b), played_s=num(round(ses.t), "s", played_b), xp=num(xp, "xp", xp_b))
    if c.clock:
        out["cant_price"].append(_cant("XP", "no level of yours timed: the route's clock gives levels, not XP"))
    st.lv, st.x, st.rested = ses.lv, ses.x, ses.rested
    _advance(st, span)
    return out


def _given(v) -> float | None:
    """A number the caller sent, or None (never a guess)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _advance(st: State, s: float | None) -> None:
    st.s = None if st.s is None or s is None else st.s + s


# ---------------------------------------------------------------- dungeon


def _slug(name: str) -> str:
    return G.rule_name(name).split(".", 1)[1]


def _leg_basis(c: Ctx, g: dict, name: str, leg: str, label: str | None) -> str:
    """A leg outside the instance's basis, from the estimate's label."""
    B, trip = c.bases, g["trip"]
    pace = trip.get("pace") or {}
    entrance = trip.get("from") == "entrance"
    if label == "measured":
        if g["own_runs"]:
            return _runs_basis(c, g, name)
        return B.add("legs.trips", "measured", what="your other dungeon trips that saw the leg",
                     n=len(c.inp.get("trips") or []), source="recorder")
    if label == "your pace":
        return B.add("legs.pace" + (".entrance" if entrance else ""), "measured", "recorder" if entrance else None,
                     what="Polestar's trip rules x your trip pace" + (", from the entrance" if entrance else ""),
                     factor=pace.get("factor"), n=pace.get("trips"), source="recorder")
    return B.add("legs.rules" + (".entrance" if entrance else ""), "rule", "recorder",
                 what="Polestar's trip rules, the straight run" + (", from the entrance" if entrance else ""),
                 source=_trip_source())


def _runs_basis(c: Ctx, g: dict, name: str) -> str:
    return c.bases.add(f"runs.{_slug(name)}", "measured", what=f"your runs of {name}, kill XP at your level by the "
                       "kill formula", n=g["own_runs"], source="recorder")


def _trip_source() -> str:
    return "Polestar's Pickup.lua and Handin.lua"


def _inside_basis(c: Ctx, g: dict, name: str) -> str:
    B = c.bases
    if g["basis"] == "runs":
        return _runs_basis(c, g, name)
    if g["basis"] == "kill_model":
        k = g.get("kill_xp") or {}
        return B.add(f"inside.model.{_slug(name)}", "model", what=f"{k.get('party')} players at your level, "
                     f"{k.get('kills')} kills, dungeon factor {k.get('factor')}", rule="xp.kill_formula",
                     date=k.get("as_of"), own_runs=0)
    rule = G.rule_name(name)
    return B.add(f"inside.clear.{_slug(name)}", "rule", rule=rule, what="the knowledge base's clear time",
                 **_cite(rule))


def _cite(rule: str) -> dict:
    from wow_forever_coach.kb import rules as kbrules

    r = kbrules.static_rule(rule) or {}
    return {"source": r.get("source_type"), "date": r.get("last_verified") or r.get("date"),
            "confidence": r.get("confidence")}


def _quest_basis(c: Ctx, g: dict) -> str:
    rule = (c.inp.get("rules") or {}).get("quest_xp_share") or {}
    return c.bases.add("quest.xp", "model", "quests", what="forever-db's quest XP x the hand-in share at your "
                       "level", rule=rule.get("name"), source=rule.get("source_type"),
                       date=rule.get("date"), confidence=rule.get("confidence"))


def _price_dungeon(c: Ctx, st: State, part: dict) -> dict:
    B = c.bases
    name = str(part.get("name") or "").strip()
    out: dict = {"do": "dungeon", "name": name, "cant_price": []}
    asked = part.get("legs")
    legs = [x for x in LEGS if asked is None or x in (asked if isinstance(asked, list) else [])]
    for x in (asked if isinstance(asked, list) else []):
        if x not in LEGS:
            out["cant_price"].append(_cant(f"leg {x}", "no such leg", known=list(LEGS)))
    entry, g = c.dungeon(name) if name else (None, None)
    if not g:
        out["s"] = num(None, "s", B.add("dungeon.unknown", "unknown", why="no dungeon of that name",
                                         would_need="a known dungeon name"))
        close = difflib.get_close_matches(name, c.known_dungeons(), n=3, cutoff=0.5) if name else []
        out["cant_price"].append(_cant(name or "dungeon", "no dungeon of that name", known=close))
        _advance(st, None)
        st.level_known = False
        return out
    name = (entry or {}).get("name") or name
    out["name"] = name
    trip = g["trip"]
    unknown = set(trip.get("unknown_legs") or [])
    wait = _given(part.get("group_wait_min"))
    pre = [h for h in g["handins"] if h.get("prerequisite")]
    rest = [h for h in g["handins"] if not h.get("prerequisite")]
    pre_xp = sum(h["xp"] or 0 for h in pre)
    priced: dict[str, dict] = {}
    for leg in legs:
        k = TRIP_KEY[leg]
        if leg == "group":
            if wait is not None and wait >= 0:
                s = num(round(wait * 60), "s", B.add("given", "given", what="your hours and minutes"))
            else:
                s = num(G.LFG_WAIT_S, "s", B.add("group.wait", "assumed", value=G.LFG_WAIT_S,
                                                  why="nothing in the records times a group wait"))
        elif k in unknown or (leg == "inside" and trip[k]["value"] is None):
            s = num(None, "s", B.add(f"{leg}.unknown", "unknown", why="no run of yours saw it and no rule plans it",
                                     would_need="a run of yours there, or route data for the dungeon"))
            out["cant_price"].append(_cant(f"{leg} time", "no run of yours saw it and no rule plans it"))
        elif trip[k]["value"] is None:
            s = num(0, "s", B.add("legs.none", "model", what="Polestar's rules plan no stop on this leg for your "
                                  "quests now"))
        elif leg == "inside":
            s = num(trip[k]["value"], "s", _inside_basis(c, g, name))
        else:
            s = num(trip[k]["value"], "s", _leg_basis(c, g, name, leg, trip[k]["label"]))
        priced[leg] = {"s": s}
        if leg in XP_LEGS:
            priced[leg]["xp"] = _leg_xp(c, g, leg, pre, rest, pre_xp, out)
    total_s = _sum(v["s"]["v"] for v in priced.values())
    total_xp = _sum(v["xp"]["v"] for v in priced.values() if "xp" in v)
    out["legs"] = priced
    out["s"] = num(total_s, "s", "sum" if total_s is not None else "legs.time.unknown")
    out["xp"] = num(total_xp, "xp", "sum" if total_xp is not None else "legs.xp.unknown")
    if total_s is None:
        B.add("legs.time.unknown", "unknown", why="a leg has no time", would_need="a time for every leg")
    if total_xp is None:
        B.add("legs.xp.unknown", "unknown", why="a leg has no XP", would_need="an XP for every leg")
    counts = {}
    if "pickup" in legs and trip.get("stops"):
        counts["pickup_stops"] = num(trip["stops"]["pickup"], "n", "trip.rules")
    on = (pre if "pickup" in legs else []) + (rest if "handin" in legs else [])
    if on:
        counts["handins"] = num(len(on), "n", "trip.rules")
    if counts:
        B.add("trip.rules", "rule", what="Polestar's trip rules, your quests now",
              source=_trip_source())
        out["counts"] = counts
    if trip.get("from") == "entrance":
        out["from"] = "entrance"
    floor = (((entry or {}).get("vs_guide") or {}).get("numbers") or {}).get("floor")
    lv_now = E.lfloat(c.inp, st.lv, st.x)
    if floor is not None and lv_now < floor:
        out["risk"] = [{"under_guide_floor": {"level": num(round(lv_now, 2), "level", "level.now"),
                                              "floor": num(floor, "level", "guide.floor")}}]
        B.add("level.now", "measured", what="your level and XP now", n=1, as_of=c.inp.get("as_of"), source="polestar")
        B.add("guide.floor", "rule", what="the level players usually go from (a quarter of the players Polestar "
              "recorded start it there), else the recommended range's bottom; it can open earlier",
              source="Polestar's Codex (forever-reference ideal)")
    if (st.lv, st.x) != st.start or not st.level_known:  # an earlier part gained XP
        # priced at the level the option starts at (level.now), not the one the parts before reach
        out.setdefault("risk", []).append({"priced_at_level": num(int(st.start[0]), "level", B.add(
            "level.now", "measured", what="your level and XP now", n=1, as_of=c.inp.get("as_of"),
            source="polestar"))})
    if total_xp is not None and st.level_known:
        st.lv, st.x, _ = E.add_xp(c.inp, st.lv, st.x, total_xp)
    else:
        st.level_known = False
    st.after_dungeon = st.after_dungeon or "inside" in legs
    _advance(st, total_s)
    return out


def _leg_xp(c: Ctx, g: dict, leg: str, pre: list, rest: list, pre_xp: float, out: dict) -> dict:
    B = c.bases
    if leg == "inside":
        if g["xp_kills"] is None:
            out["cant_price"].append(_cant("inside XP", "no run of yours there and no kill estimate"))
            return num(None, "xp", B.add("kills.unknown", "unknown", why="no run of yours there and no kill "
                                         "estimate for it", would_need="a run of yours there"))
        return num(g["xp_kills"], "xp", _inside_basis(c, g, out["name"]))
    if leg in ("pickup", "handin"):
        hs = pre if leg == "pickup" else rest
        if not hs:
            return num(0, "xp", B.add("legs.no_handin", "model", what="the trip hands in no quest on this leg"))
        unknown = sum(h["xp"] is None for h in hs)
        if unknown == len(hs):
            out["cant_price"].append(_cant(f"{leg} XP", f"no XP known for its {unknown} hand-ins"))
            return num(None, "xp", B.add("handin.xp.unknown", "unknown", why="no quest XP and no hand-in share rule",
                                         would_need="the quest's XP in forever-db"))
        if unknown:
            out["cant_price"].append(_cant(f"{leg} XP", f"no XP known for {unknown} of its hand-ins: the known "
                                                        "ones only"))
        # The hand-in leg takes the rest of the trip's quest XP (its level-cap
        # cut included), so the legs add up to the trip's.
        xp = pre_xp if leg == "pickup" else g["xp_quests"] - pre_xp
        return num(round(xp), "xp", _quest_basis(c, g))
    raise ValueError(leg)


def _sum(vals) -> float | None:
    vals = list(vals)
    return None if any(v is None for v in vals) else sum(vals)


# ---------------------------------------------------------------- other and the rest


def _price_other(c: Ctx, st: State, part: dict) -> dict:
    B = c.bases
    what = str(part.get("what") or "")[:WHAT_CHARS]
    out: dict = {"do": "other", "what": what, "cant_price": []}
    m = _given(part.get("minutes"))
    if m is None or m < 0:
        out["s"] = num(None, "s", B.add("other.time", "unknown", why="no minutes given", would_need="minutes"))
        out["cant_price"].append(_cant("time", "no minutes given"))
        _advance(st, None)
    else:
        out["s"] = num(round(m * 60), "s", B.add("given", "given", what="your hours and minutes"))
        _advance(st, m * 60)
    out["xp"] = num(None, "xp", B.add("other.xp", "unknown", why="nothing measures what it pays",
                                       would_need="a part priced here"))
    out["cant_price"].append(_cant("XP", "nothing measures what it pays"))
    st.level_known = False
    return out


def _price_unknown(c: Ctx, st: State, part) -> dict:
    do = str(part.get("do") if isinstance(part, dict) else "")[:40]
    out = {"do": do, "s": num(None, "s", c.bases.add("part.unknown", "unknown", why="a part not priced here",
                                                      would_need="route, dungeon or other")),
           "cant_price": [_cant(do or "part", "priced in a later version") if do in LATER else
                          _cant(do or "part", "not a part kind", known=list(PARTS))]}
    _advance(st, None)
    st.level_known = False
    return out


def price_parts(c: Ctx, parts: list, budget: float, st: State | None = None) -> tuple[list[dict], State]:
    """Each part in order from `st` (the option's start by default), moving it on."""
    st = st or State(c.inp)
    priced = []
    for part in parts:
        do = part.get("do") if isinstance(part, dict) else None
        if do == "route":
            priced.append(_price_route(c, st, part, budget))
        elif do == "dungeon":
            priced.append(_price_dungeon(c, st, part))
        elif do == "other":
            priced.append(_price_other(c, st, part))
        else:
            priced.append(_price_unknown(c, st, part))
    return priced, st


def _clean(p: dict) -> dict:
    """A priced part without its empty lists (its cant_price and risk go up to the option)."""
    return {k: v for k, v in p.items() if k not in ("cant_price", "risk") and v not in (None, [], "")}


def option(c: Ctx, oid: str, label: str, by: str, parts: list, budget: float, o0: dict | None) -> dict:
    priced, st = price_parts(c, parts, budget)
    xp = _sum(p.get("xp", {}).get("v") for p in priced)
    out: dict = {"id": oid, "label": label[:LABEL_CHARS], "by": by, **({"parts": parts} if by == "server" else {}),
                 "priced": [_clean(p) for p in priced],
                 "total": {"s": num(round(st.s) if st.s is not None else None, "s", "sum"),
                           "xp": num(xp, "xp", "sum")}}
    if st.level_known:
        out["total"]["level_to"] = num(round(E.lfloat(c.inp, st.lv, st.x), 2), "level", "sum")
    c.bases.add("sum", "model", what="the parts (or legs) added up, null if one is unknown; "
                "travel and the group wait pay no XP")
    out["fits"] = None if st.s is None else st.s <= budget + 0.5
    out["left_s"] = num(round(budget - st.s) if st.s is not None else None, "s", "sum", signed=True)
    if o0 is not None:
        out["vs_default"] = vs_default(c, st.s, xp, budget, o0)
    risk = [{"part": i, **r} for i, p in enumerate(priced) for r in p.get("risk") or []]
    cant = [{"part": i, **x} for i, p in enumerate(priced) for x in p.get("cant_price") or []]
    if risk:
        out["risk"] = risk
    if cant:
        out["cant_price"] = cant
    return out


def vs_default(c: Ctx, s: float | None, xp: float | None, budget: float, o0: dict) -> dict:
    """The default route's XP over the option's own seconds (its total s),
    and the option's XP less it."""
    if s is None:
        return {"xp": num(None, "xp", c.bases.add("option.time.unknown", "unknown", why="a part has no time",
                                                  would_need="a time for every part"))}
    if abs(s - budget) < 0.5:
        d = o0["total"]["xp"]["v"]
    else:
        pr, _ = price_parts(c, [{"do": "route", "minutes": s / 60}], s)
        d = pr[0].get("xp", {}).get("v")
    b = o0["priced"][0].get("xp", {}).get("b", "sum")
    return {"default_xp": num(d, "xp", b),
            "xp": num(round(xp - d) if xp is not None and d is not None else None, "xp", "sum", signed=True)}


# ---------------------------------------------------------------- the default proposal


def runner_up(c: Ctx, budget: float) -> tuple[list, dict | None] | None:
    """The best dungeon trip (estimate.session_trips' first) as
    [dungeon X, route]; when the best high-priority trip doesn't fit, its
    pickup leg then the route, with the rest of the trip as `continues`."""
    play = budget * (1 - c.stops)
    fitting = E.session_trips(c.dl(), play, None, False)
    if fitting:
        return [{"do": "dungeon", "name": fitting[0]["name"]}, {"do": "route"}], None
    best = next((d for d in c.dl() if d["fits_now"] and d.get("trip") and d["priority"] == "high"), None)
    if not best or not (best["trip"]["phases_s"].get("pickup_s") or 0) > 0:
        return None
    rest = [x for x in LEGS if x != "pickup"]
    return ([{"do": "dungeon", "name": best["name"], "legs": ["pickup"]}, {"do": "route"}],
            {"do": "dungeon", "name": best["name"], "legs": rest})


def runners_up(c: Ctx, budget: float, n: int = 1) -> list[tuple[list, dict | None]]:
    """Up to `n` of them: runner_up's first, then the other trips that fit
    the session (estimate.session_trips' order), then the other
    high-priority trips by their pickup leg."""
    first = runner_up(c, budget)
    if not first or n <= 0:
        return []
    out, seen = [first], {first[0][0]["name"]}
    for d in E.session_trips(c.dl(), budget * (1 - c.stops), None, False):
        if len(out) < n and d["name"] not in seen:
            out.append(([{"do": "dungeon", "name": d["name"]}, {"do": "route"}], None))
            seen.add(d["name"])
    rest = [x for x in LEGS if x != "pickup"]
    for d in c.dl():
        if len(out) >= n:
            break
        if (d["name"] in seen or not (d["fits_now"] and d.get("trip") and d["priority"] == "high")
                or not (d["trip"]["phases_s"].get("pickup_s") or 0) > 0):
            continue
        out.append(([{"do": "dungeon", "name": d["name"], "legs": ["pickup"]}, {"do": "route"}],
                    {"do": "dungeon", "name": d["name"], "legs": rest}))
        seen.add(d["name"])
    return out[:n]


def texts(options: list[dict]) -> dict[str, str]:
    """Every number of priced options as the answer writes it, by its path
    (o1.total.xp -> "26,149"): what check_plan accepts beside the plan's
    facts when a write-up picks a runner-up."""
    out: dict[str, str] = {}

    def walk(o, path: str) -> None:
        if isinstance(o, dict):
            if "b" in o and "v" in o:
                if o["v"] is not None:
                    out[path] = str(o.get("t", o["v"]))
                return
            for k, v in o.items():
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}.{i}")

    for o in options:
        walk({k: v for k, v in o.items() if k not in ("id", "label", "by", "parts")}, str(o.get("id")))
        out[f"{o.get('id')}.label"] = str(o.get("label") or "")
    return out


# ---------------------------------------------------------------- the answer


def price(inp: dict, hours: float, options: list | None = None, wish: str | None = None,
          coverage: dict | None = None, runners: int = 1) -> dict:
    hours = max(0.5, min(float(hours), 8.0))
    budget = hours * 3600
    c = Ctx(inp, coverage)
    c.bases.add("given", "given", what="your hours and minutes")
    o0 = option(c, "o0", "the route", "server", [{"do": "route"}], budget, None)
    out_opts = [o0]
    if options:
        for i, o in enumerate(options[:MAX_OPTIONS], 1):
            parts = (o.get("parts") if isinstance(o, dict) else None) or []
            out_opts.append(option(c, f"o{i}", str((o or {}).get("label") or f"option {i}") if isinstance(o, dict)
                                   else f"option {i}", "you", list(parts)[:MAX_PARTS], budget, o0))
    else:
        for i, (parts, more) in enumerate(runners_up(c, budget, runners), 1):
            o1 = option(c, f"o{i}", f"{parts[0]['name']}" + (": pickups, then the route" if more else
                                                             ", then the route"), "server", parts, budget, o0)
            if more:
                # The second evening: the rest of the trip, from the level the first one ends at.
                _, st = price_parts(c, parts, budget)
                st.s = 0.0
                (rest,), _ = price_parts(c, [more], budget, st)
                o1["continues"] = {"parts": [more], "priced": [_clean(rest)],
                                   **({"cant_price": rest["cant_price"]} if rest["cant_price"] else {})}
            out_opts.append(o1)
    level = E.lfloat(inp, inp["level"], float(inp["xp"]))
    c.bases.add("level.now", "measured", what="your level and XP now", n=1, as_of=inp.get("as_of"), source="polestar")
    res = {"char": (inp.get("who") or {}).get("char"), "hours": hours,
           "budget_s": num(round(budget), "s", "given"), "start": {"level": num(round(level, 2), "level", "level.now")},
           "options": out_opts, "bases": c.bases.out}
    if wish:
        res["wish"] = str(wish)[:WISH_CHARS]
    return res
