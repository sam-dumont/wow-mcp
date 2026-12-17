"""What the pages show, built from the stores. Everything here is the FULL
view; wowstats.redact makes the public one out of it by allow-listing.

The MCP server (wowstats.mcp, optional) gets a
Views instance too, and uses the same methods.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import contextvars
import copy
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from wowstats import (
    ahshared,
    ahsource,
    answerdeps,
    classguide,
    classmeta,
    coverage,
    eventcache,
    forever,
    gearmode,
    insights,
    itemeffects,
    journal,
    leveltime,
    missing,
    names,
    pricehistory,
    profcaps,
    quests,
    riding,
    storemodels,
    talents,
    timebounds,
)
from wowstats import gear as gearmod
from wowstats.analysis import pages, prep
from wowstats.eventstore import generation_of
from wowstats.plan import facts as planfacts
from wowstats.stores import (
    FLIGHT_RECORDS,
    HISTORY_START,
    SESSION_BUCKET_OPS,
    SESSION_BUCKETS,
    ZONE_RECORDS,
    SourceError,
    Store,
    dedupe,
    iso,
    jlist,
    lq,
    newest,
    num,
    opt_num,
    parse_t,
    pick_sheet,
    pick_splits,
    sheet_rows,
    split_sessions,
    taxi_time,
    truthy,
    write_order,
    zone_time,
    zone_totals,
)

GROUPED = {"grouped", "dungeon"}

_log = logging.getLogger(__name__)


@dataclass
class Settings:
    """What the UI server was started with (wowstats.ui reads the environment)."""

    view: str = "full"  # "full" or "public"
    default_char: str = ""
    price_days: int = 90
    weights: dict = field(default_factory=dict)  # WEIGHTS: character -> spec the gear is scored for
    ah_shared: str = ""  # AH_SHARED_STORE: the install's shared auction scans (wowstats.ahshared)
    # Where the person's per-character choices are kept (ANALYSIS_STATE_DIR,
    # WOW_STATE_DIR: wowstats.gearmode), for the PvP rewards toggle every
    # gear answer reads (gear_inputs).
    state: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)


class ConfigError(SystemExit):
    """A setting the server can't start with (wowstats.ui stops on it)."""


def parse_weights(raw: str) -> dict[str, str]:
    """WEIGHTS=Testpriest-Fixture:shadow,Other-Name:holy -> {character: spec}:
    the spec each character's gear is scored for, over what its add-ons say
    (owner, 2026-11-18: the weights are the player's choice, the talents are
    shown as they are)."""
    out = {}
    for pair in (p.strip() for p in raw.split(",")):
        if not pair:
            continue
        char, sep, spec = pair.partition(":")
        if not sep or not char.strip() or not spec.strip():
            raise ConfigError(f"WEIGHTS: {pair!r} is not Character-Name:spec")
        out[char.strip().replace(" ", "-")] = spec.strip().lower()
    return out


def settings_from_env(env: dict, view: str = "full") -> Settings:
    """The one place Settings are read from the environment: the page
    (wowstats.ui) and the MCP (wowstats.mcp.tools._views) both call it, so
    both score the gear for the same WEIGHTS. Review-3: the MCP built a bare
    Settings, its `weights` stayed empty, and its gear_options scored the
    add-on's spec while the page scored the configured one."""
    return Settings(view=view, default_char=env.get("DEFAULT_CHAR", ""),
                    price_days=int(env.get("PRICE_DAYS", str(ahshared.PRICE_DAYS))),
                    weights=parse_weights(env.get("WEIGHTS", "")),
                    ah_shared=ahshared.location(env),
                    state={k: env[k] for k in ("ANALYSIS_STATE_DIR", "WOW_STATE_DIR", gearmode.PUBLISHED)
                           if env.get(k)})


def norm_char(c: str) -> str:
    """The character-folder form: 'Testpriest Fixture' and 'Testpriest-Fixture' are one character."""
    return c.strip().replace(" ", "-")


def card_title(cls, spec: dict | None) -> str | None:
    """The character's one title line (owner, 2026-11-18), the same in the
    hero, the window title, the og tags and the MCP summary:
    "Priest · Discipline 16/0/7 (levelling Shadow)". The class; then the tree
    with the most points and the split in the game's tab order, every tree
    shown (talents.in_tab_order); then what the gear is scored for, only when that
    isn't the same tree. No talents known: the class alone."""
    if not isinstance(cls, str) or not cls.strip():
        return None
    cls = cls.strip().title()
    spec = spec or {}
    name, split = spec.get("name"), spec.get("split")
    if not name:
        return cls
    out = f"{cls} · {name}" + (f" {split}" if split else "")
    w = spec.get("scored_for") or {}
    if w.get("key") and w.get("label"):
        ref = gearmod.reference()
        token = gearmod.class_token(cls)
        # Battle.net names some trees longer than the specs ("Shadow Magic",
        # "Feral Combat"): a spec key the tree's name starts with is that tree.
        letters = "".join(c for c in name.lower() if c.isalpha())
        key = gearmod.spec_key(ref, token, name) or next(
            (s["key"] for s in gearmod.specs_of(ref, token) if letters.startswith(s["key"])), None)
        if key != w["key"]:
            out += f" (levelling {str(w['label']).split(' (')[0]})"
    return out


# The build under way in this context (Views.build_scope): its one read of
# the scans and its gear_inputs per character. The pool's tasks see it too
# (ContextPool copies the context); a request in another thread never does.
_BUILD: contextvars.ContextVar[dict | None] = contextvars.ContextVar("views_build", default=None)
# The same build's gear_inputs shared between Views instances whose inputs are
# equal (Views.inputs_key): the page's and the MCP's are two instances over
# the same events, and each worked them out (#752).
_SHARED_GEAR: contextvars.ContextVar[dict | None] = contextvars.ContextVar("views_shared_gear", default=None)


class ContextPool(concurrent.futures.ThreadPoolExecutor):
    """A pool whose tasks run in the submitter's context: the reads they make
    count for the answer that asked (wowstats.eventcache.reading, `as_of`)."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)



# The talent history's sources (Views.talent_history): what each can and
# can't show, said with every answer so a quiet source is never read as
# "no change".
TALENT_SOURCES = {
    "recorder": {"name": "Polestar Recorder", "shows": "talent spells learned, to the second (Shadowform, "
                                                       "Vampiric Embrace)",
                 "cannot_show": "points per tree, passive talents, a talent unlearned (a respec's removals)"},
    "wowsims": {"name": "WoWSims Exporter", "shows": "points per tree and each talent's rank",
                "cannot_show": "anything between its saves: it saves by itself only at the level cap, below it "
                               "only when you export by hand"},
    "altoholic": {"name": "Altoholic", "shows": "talent spells added and removed from the spellbook, at each "
                                                "scan", "cannot_show": "points per tree, passive talents"},
    "foreverdb": {"name": "ForeverDB", "shows": "points per tree and each talent's rank, at each capture of the "
                                                "build (saved at logout)",
                  "cannot_show": "the moment of a change: it shows between the two captures around it"},
    "battlenet": {"name": "Battle.net", "shows": "points per tree and each talent's rank, read every 2 hours",
                  "cannot_show": "anything older than 3 weeks or before its first read of the character, and when "
                                 "between two reads a change happened (2 hours apart, wider when reads were "
                                 "missed)"},
}


# From the most certain to the least (wowstats.analysis.state's basis).
BASIS_ORDER = ("event", "reads", "first_seen", "approx", "open_start")


# The addons that read the whole build (points per tree), in the order a
# build is taken from them: the player's own client first, Battle.net last.
BUILD_SOURCES = ("foreverdb", "wowsims")


def _build_span(source: str, trees: list[dict], t0: float, t1: float, **more) -> dict:
    """One build in force from `t0` to `t1` (its first and last read)."""
    pts = [int(t.get("points") or 0) for t in trees]
    top = max(pts, default=0)
    return {"source": source, "from": _utc(t0), "until": _utc(t1), "from_t": float(t0), "until_t": float(t1),
            "trees": [{"tree": t["tree"], "points": n} for t, n in zip(trees, pts, strict=True)],
            "build": "/".join(map(str, pts)), "points": sum(pts),
            # The tree with the most points; two level trees are no spec.
            "spec": trees[pts.index(top)]["tree"] if top and pts.count(top) == 1 else None, **more}


def _held(spans: list[dict], sp: dict) -> None:
    """`sp` after `spans`, one source's builds oldest first: a build equal to
    the one before it is that span held longer, never a second build."""
    if spans and spans[-1]["build"] == sp["build"]:
        spans[-1]["until"], spans[-1]["until_t"] = sp["until"], sp["until_t"]
    else:
        spans.append(sp)


def addon_builds(ask, trees: list[str]) -> list[dict]:
    """The whole builds the addons read (the state history's points per
    tree, ForeverDB's and WoWSims Exporter's), as spans oldest first: each
    held from its first read to the last read that still showed it, told in
    `trees` (the class's tabs, all of them, in the client's order). `open`:
    the source's newest build; `status`: the source's standing (outpaced:
    other sources stored talent changes after its newest read, so its newest
    build may be old)."""
    rows = ask(metrics=["state_value", "state_last_t"],
               group_by=["what", "state_source", "held_from_t", "source_status"],
               where=[{"dimension": "state_kind", "op": "=", "value": "talent_tree"},
                      {"dimension": "state_source", "op": "in", "values": list(BUILD_SOURCES)}])
    out = []
    for source in BUILD_SOURCES:
        mine = [r for r in rows if r["state_source"] == source and r["held_from_t"] is not None]
        names = [*trees, *sorted({r["what"] for r in mine} - set(trees))]
        spans: list[dict] = []
        for f in sorted({float(r["held_from_t"]) for r in mine}):
            # Every tree's value at this read: the one first seen at or before it and still read at or after it.
            held = {r["what"]: r for r in mine
                    if float(r["held_from_t"]) <= f <= float(r["state_last_t"] or r["held_from_t"])}
            if not held:
                continue
            _held(spans, _build_span(
                source, [{"tree": t, "points": (held.get(t) or {}).get("state_value")} for t in names],
                f, min(float(r["state_last_t"] or r["held_from_t"]) for r in held.values()),
                status=next(iter(held.values()))["source_status"], open=False))
        if spans:
            spans[-1]["open"] = True
        out += spans
    return out


def addon_talents(ask, cls) -> dict | None:
    """The build now as the addon that read the whole build last has it
    (ForeverDB's capture, WoWSims Exporter's save: the state history's
    values in force, the readings talent_history's spans are made of):
    {available, source, source_key, at: its newest read, status: current or
    outpaced (other sources stored talent changes after that read, so the
    build may be older than the character), spec, points per tree in the
    client's trees (wowsims.tabs), sections: each tree with every talent on
    the client's grid ({col, row, name, icon, rank, max, spell}, from
    data/class-reference.json)}. talents.from_addon makes the card's answer
    of it. None when no addon read a whole build: the Recorder's learned
    spells alone are not one, and nothing is guessed from them
    (talent_spells_seen lists them)."""
    from wowstats import classguide, wowsims

    tok = classguide.token(cls)
    ref = ((classguide.reference().get("classes") or {}).get(tok) or {}).get("talents") or {}
    if not tok or not ref:
        return None
    rows = ask(metrics=["state_value", "state_last_t"],
               group_by=["state_kind", "state_key", "what", "state_source", "source_status"],
               where=[{"dimension": "state_kind", "op": "in", "values": ["talent", "talent_tree"]},
                      {"dimension": "in_force", "op": "=", "value": 1},
                      {"dimension": "state_source", "op": "in", "values": list(BUILD_SOURCES)}])
    whole = [r for r in rows if r["state_kind"] == "talent_tree" and r["state_last_t"] is not None]
    if not whole:
        return None
    # The source whose newest read of the whole build is the latest; on a tie, BUILD_SOURCES' order.
    read = {s: max(float(r["state_last_t"]) for r in whole if r["state_source"] == s)
            for s in {r["state_source"] for r in whole}}
    source = max(read, key=lambda s: (read[s], -BUILD_SOURCES.index(s)))
    mine = [r for r in rows if r["state_source"] == source]
    tabs = wowsims.tabs(tok) or list(dict.fromkeys(t.get("tree") for t in ref.values() if t.get("tree")))
    points = talents.in_tabs([{"tree": r["what"], "points": int(r["state_value"] or 0)} for r in mine
                              if r["state_kind"] == "talent_tree"], tabs)
    rank = {r["what"]: int(r["state_value"] or 0) for r in mine if r["state_kind"] == "talent"}
    nodes: dict[str, list[dict]] = {}
    for name, t in sorted(ref.items(), key=lambda kv: (kv[1].get("row") or 0, kv[1].get("col") or 0, kv[0])):
        nodes.setdefault(t.get("tree"), []).append({
            "col": t.get("col") or 0, "row": t.get("row") or 0, "name": name, "icon": t.get("icon"),
            "rank": rank.get(name, 0), "max": t.get("max"), "spell": t.get("spell")})
    top = max((p["points"] for p in points), default=0)
    return {"available": True, "source": TALENT_SOURCES[source]["name"], "source_key": source,
            "at": _utc(read[source]), "status": next(r["source_status"] for r in mine if r in whole), "level": None,
            # The tree with the most points; two level trees are no spec (as a build span's).
            "spec": next(p["tree"] for p in points if p["points"] == top)
            if top and sum(p["points"] == top for p in points) == 1 else None,
            "points": points, "sections": [{"name": p["tree"], "points": p["points"], "nodes": nodes.get(p["tree"], []),
                                           "edges": []} for p in points], "unmatched": 0, "why": None}


def learned_since(ask, source: str) -> list[str]:
    """The talent spells the Recorder saw learned after an addon's newest
    read of the build (spec_now), by name: the next source's word on what
    that build lacks."""
    rows = ask(metrics=["spec_talent_spells_since"], group_by=["spec_source", "spec_spells_since"],
               where=[{"dimension": "spec_source", "op": "=", "value": source}])
    return sorted({n.strip() for r in rows for n in (r["spec_spells_since"] or "").split(",") if n.strip()})


def talent_spells_seen(ask, cls) -> list[dict]:
    """What the sources with no whole build show of the talents: each talent
    whose spell a source shows known now, [{talent, tree, source}], by tree
    then name. The Recorder's learn records and Altoholic's spellbook hold
    spells, and the combat log the ones the player cast in a fight
    (Shadowform, Inner Focus), never points per tree: this is what they
    can say, and no build."""
    from wowstats import classguide

    ref = ((classguide.reference().get("classes") or {}).get(classguide.token(cls)) or {}).get("talents") or {}
    of = {str(t["spell"]): (name, t.get("tree")) for name, t in ref.items() if t.get("spell")}
    rows = ask(metrics=["state_value"], group_by=["state_key", "state_source"],
               where=[{"dimension": "state_kind", "op": "=", "value": "spell"},
                      {"dimension": "in_force", "op": "=", "value": 1}]) if of else []
    seen = {(str(r["state_key"]), (TALENT_SOURCES.get(r["state_source"]) or {}).get("name") or r["state_source"])
            for r in rows}
    cast = ask(metrics=["spell_casts"], group_by=["fight_spell_id"],
               where=[{"dimension": "damage_by", "op": "=", "value": "player"}]) if of else []
    seen |= {(str(r["fight_spell_id"]), "the combat log's casts") for r in cast if r["spell_casts"]}
    return sorted(({"talent": of[k][0], "tree": of[k][1], "source": s} for k, s in seen if k in of),
                  key=lambda x: (x["tree"] or "", x["talent"], x["source"]))


def _with_battlenet(found: list[dict], builds: list[dict]) -> list[dict]:
    """`found` (the stored sources' disagreements) with Battle.net's newest
    read where its points in a tree differ from an addon's newest build
    (the builds' open spans; none of Battle.net's without `live`): its
    value beside theirs, points per tree first. `behind`: "battlenet" when
    an addon's capture shows that read was late (storemodels.settle), so
    its build is not the one the fights are filed under. Said, never
    dropped: a late read is still what Battle.net shows."""
    newest = {b["source"]: b for b in builds if b.get("open")}
    bn = newest.pop("battlenet", None)
    if bn is None or not newest:
        return found
    trees = {(d["kind"], d["what"]): dict(d) for d in found if d["kind"] == "talent_tree"}
    for t in bn["trees"]:
        theirs = {s: next((x["points"] for x in b["trees"] if x["tree"] == t["tree"]), 0)
                  for s, b in sorted(newest.items())}
        if all(n == t["points"] for n in theirs.values()):
            continue
        d = trees.setdefault(("talent_tree", t["tree"]), {"kind": "talent_tree", "what": t["tree"]})
        d["values"] = [{"source": "battlenet", "value": t["points"]},
                       *({"source": s, "value": n} for s, n in theirs.items())]
        if bn.get("behind"):
            d["behind"] = "battlenet"
    return [*trees.values(), *(d for d in found if d["kind"] != "talent_tree")]


def _talent_disagreements(ask) -> list[dict]:
    """Where the stored sources that hold the whole build (WoWSims Exporter,
    ForeverDB) show different values now: [{kind, what, values: [{source,
    value}]}], points per tree first. A talent a source doesn't list is 0 to
    it; a source with no build stored says nothing. Both values shown, none
    preferred: a source behind the other is `outpaced` in its sources line."""
    rows = ask(metrics=["state_value"], group_by=["state_kind", "state_key", "what", "state_source"],
               where=[{"dimension": "state_kind", "op": "in", "values": ["talent", "talent_tree"]},
                      {"dimension": "in_force", "op": "=", "value": 1},
                      {"dimension": "state_source", "op": "in", "values": ["wowsims", "foreverdb"]}])
    have = {(r["state_kind"], r["state_source"]) for r in rows}
    keys: dict[tuple, dict] = {}
    for r in rows:
        keys.setdefault((r["state_kind"], str(r["state_key"])), {"what": r["what"], "values": {}})["values"][
            r["state_source"]] = int(r["state_value"] or 0)
    out = []
    for (kind, _key), v in sorted(keys.items(), key=lambda kv: (kv[0][0] != "talent_tree", kv[1]["what"] or "")):
        srcs = sorted(s for k, s in have if k == kind)
        vals = {s: v["values"].get(s, 0) for s in srcs}
        if len(vals) > 1 and len(set(vals.values())) > 1:
            out.append({"kind": kind, "what": v["what"],
                        "values": [{"source": s, "value": n} for s, n in vals.items()]})
    return out


def talent_rows(changes: list[dict]) -> list[dict]:
    """One row per talent change, whoever saw it (the page's Talents block
    lists a change once, owner's call of 30 Nov 2026): each change gets
    `row`, the same number for the changes that tell the same move, newest
    row first. Two changes are the same when their windows meet (an instant
    inside a window counts) and either their talents and ranks match, or one
    only names spells learned and removed (the Recorder, Altoholic: no rank)
    and every name it has is among the other's. Ranks keep a 1 -> 2 apart
    from a 0 -> 1 of the same talent whose windows only touch."""
    def span(c: dict) -> tuple[float, float]:
        hi = parse_t(c["t"]).timestamp()
        # No start (Battle.net's first read already showed it): placed at its read alone.
        lo = parse_t(c["window_start"]).timestamp() if c.get("window_start") else hi
        return lo, hi

    def ranked(c: dict) -> tuple[frozenset, frozenset]:
        return (frozenset((x["name"], x["from"], x["to"]) for x in c.get("gained") or []),
                frozenset((x["name"], x["from"], x["to"]) for x in c.get("dropped") or []))

    def names(c: dict) -> tuple[frozenset, frozenset]:
        return (frozenset(x["name"] for x in c.get("gained") or []),
                frozenset(x["name"] for x in c.get("dropped") or []))

    def spells_only(c: dict) -> bool:
        xs = [*(c.get("gained") or []), *(c.get("dropped") or [])]
        return bool(xs) and all(x["from"] is None and x["to"] is None for x in xs) and not c.get("after")

    def meet(a: dict, b: dict) -> bool:
        (lo1, hi1), (lo2, hi2) = span(a), span(b)
        lo, hi = max(lo1, lo2), min(hi1, hi2)
        return lo < hi or (lo == hi and (lo1 == hi1 or lo2 == hi2))

    def same(a: dict, b: dict) -> bool:
        if not meet(a, b) or not (a.get("gained") or a.get("dropped")) or not (b.get("gained") or b.get("dropped")):
            return False
        if ranked(a) == ranked(b):
            return True
        for x, y in ((a, b), (b, a)):
            if spells_only(x):
                (g1, d1), (g2, d2) = names(x), names(y)
                if g1 <= g2 and d1 <= d2:
                    return True
        return False

    parent = list(range(len(changes)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(changes)):
        for j in range(i + 1, len(changes)):
            if same(changes[i], changes[j]):
                parent[root(j)] = root(i)
    newest: dict[int, str] = {}
    for i, c in enumerate(changes):
        r = root(i)
        newest[r] = max(newest.get(r, ""), c["t"])
    order = {r: n for n, r in enumerate(sorted(newest, key=lambda r: newest[r], reverse=True))}
    # A row's changes together, the one that says the most first (points per tree, then the narrowest window).
    out = [{**c, "row": order[root(i)]} for i, c in enumerate(changes)]
    out.sort(key=lambda c: (c["row"], not c.get("after"), c.get("window_s") or 0))
    return out


def _whole(h: dict) -> dict:
    """A talent history as answered: without _talent_history's mark."""
    h.pop("_partial", None)
    return h


def no_level(char: str, level: int) -> dict:
    """The snapshot of a level the character has no record of."""
    return {"char": char, "level": level, "available": False,
            "why": "no record of that level (the recording started later)"}


def _utc(t: float) -> str:
    return datetime.fromtimestamp(float(t), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

class Views:
    def __init__(self, store: Store, settings: Settings | None = None):
        self.store = store
        self.settings = settings or Settings()
        self.pool = ContextPool(max_workers=8)
        self._aliases: dict[str, list[str]] = {}
        # The gear replay per character (wowstats.history): one per minute at
        # most, as every level's snapshot reads it.
        self._recon: dict[str, tuple[float, object]] = {}
        self._snap_in: dict[str, tuple[float, tuple]] = {}
        self._chars: dict[str, tuple] = {}  # char's answer per character, kept a minute (char)
        # The quests each character's history says are done (quests_history,
        # never Battle.net's): worked out once a minute at most.
        self._done: dict[str, tuple[float, dict[int, str]]] = {}
        # The account's Auctionator scans: /api/prices and the advice's
        # Auction House source read them once (price_rows).
        self._prices: tuple[float, list] | None = None
        self._prices_lock = threading.Lock()
        # The last build's gear_inputs per character, with the events'
        # write generation they were read at (build_scope, gear_inputs).
        self._built_gear: tuple[int, dict] | None = None

    def expire(self) -> None:
        """Forget what the views kept a minute (the replay, the snapshots'
        inputs, the prices) and make the event cache ask again:
        the next answers are worked out from the stores as they are now."""
        self._recon.clear()
        self._snap_in.clear()
        self._chars.clear()
        self._done.clear()
        with self._prices_lock:
            self._prices = None
        if getattr(self.store, "use_cache", False):
            self.store.cache.expire()

    @staticmethod
    def _minute(cache: dict, char: str, fn):
        """fn() kept a minute in `cache` per character, with the event
        snapshots it read: a hit says the data it was built from (`as_of`,
        wowstats.eventcache.computed), not the data of the moment."""
        hit = cache.get(char)
        if hit and time.time() - hit[0] < 60 and answerdeps.holds(getattr(hit[2], "deps", None)):
            eventcache.replay(hit[2])
            return hit[1]
        out, seen = eventcache.computed(fn)
        cache[char] = (time.time(), out, seen)
        return out

    @property
    def stream(self) -> str:
        return self.store.stream

    def vl(self, query: str, keys: tuple = (), ops: dict | None = None, **kw):
        return self.store.vl(query, keys, ops, **kw)

    # ------------------------------------------------------------ characters

    def chars(self) -> list[dict]:
        """Every character with events, newest first (DEFAULT_CHAR on top)."""
        st = self.stream
        seen = self.pool.submit(self.vl, f"{st} char:* | stats by (char) count() as events, max(_time) as last_seen",
                                ("char",), {"events": "sum", "last_seen": "maxtime"})
        snap = self.pool.submit(self.vl, f'{st} feed:="wow-character" -kind:=played | stats by (char) '
                                         f"max(_time) as seen, row_max(_time, level, zone) as latest",
                                ("char",), {"seen": "maxtime"})
        demo = self.pool.submit(self.vl, f"{st} demo:=true | stats by (char) count() as n", ("char",), {"n": "sum"})
        snaps: dict[str, dict] = {}
        for r in snap.result():
            c = norm_char(r.get("char") or "")
            if c and (c not in snaps or parse_t(r.get("seen")) >= parse_t(snaps[c].get("seen"))):
                snaps[c] = r
        demo_chars = {norm_char(r.get("char") or "") for r in demo.result()}
        merged: dict[str, dict] = {}
        aliases: dict[str, list[str]] = {}
        seen_rows = seen.result()
        alias = names.first_name_aliases(r.get("char") for r in seen_rows)
        for r in seen_rows:
            raw = r.get("char")
            if not raw:
                continue
            c = norm_char(raw)
            c = alias.get(c, c)
            aliases.setdefault(c, []).append(raw)
            m = merged.setdefault(c, {"char": c, "events": 0, "last_seen": None})
            m["events"] += int(num(r.get("events")))
            if parse_t(r.get("last_seen")) > parse_t(m["last_seen"]):
                m["last_seen"] = r.get("last_seen")
        out = []
        for c, m in merged.items():
            latest = {}
            if c in snaps:
                try:
                    latest = json.loads(snaps[c].get("latest") or "{}")
                except ValueError:
                    latest = {}
            out.append({**m, "level": opt_num(latest.get("level")), "zone": latest.get("zone"),
                        "demo": c in demo_chars})
        self._aliases = aliases
        dc = self.settings.default_char
        out.sort(key=lambda r: (r["char"] != dc, -parse_t(r["last_seen"]).timestamp()))
        return out

    def own_aliases(self, char: str) -> list[str]:
        """The spellings `char`'s rows carry (Name-Realm, Name Realm, the
        first name an older shipper wrote), from the characters' list: an
        answer reading through them (char_filter) depends on them, not on
        every character's count (answerdeps.note_value, #752)."""
        from wowstats import answerdeps

        gen = answerdeps.value_mark(self.store)
        with answerdeps.apart():
            self.chars()
        got = sorted(self._aliases.get(char) or [])
        answerdeps.note_value("aliases", char, got, gen)
        return got

    @contextlib.contextmanager
    def build_scope(self):
        """One build of the page's answers (wowstats.ui.App.page_answers):
        inside, each Views the build reads through (the page's, and the
        MCP's for the stored tool answers) reads the scans (price_rows)
        once and works out each character's gear_inputs once, for every
        answer and gear variant of the build, while the events' write
        generation stays the one it read at. All of it is let go when the
        build ends: nothing stays held between builds (memory profile,
        2026-12-05: the scans read 26 times a build and kept at idle,
        gear_inputs worked out again for each of the 50 gear variants).
        The gear inputs alone outlive it, until the next build or an upload
        (gear_inputs): what a gear read the set doesn't serve starts from."""
        if _BUILD.get() is not None:  # already inside one: that build's
            yield
            return
        hold: dict = {}
        tok = _BUILD.set(hold)
        stok = _SHARED_GEAR.set({})
        try:
            cache = self.store.cache if getattr(self.store, "use_cache", False) else None
            with gearmod.source_memo(), ahshared.build_scope(self.store), prep.shared_first(cache):
                yield
        finally:
            _SHARED_GEAR.reset(stok)
            _BUILD.reset(tok)
            for views, mine in hold.items():
                views._built_gear = (mine["gen"], mine["gear"])
            hold.clear()

    def _hold(self) -> dict | None:
        """This Views' reads in the build under way in this context
        (build_scope), started again when an upload moved the events."""
        hold = _BUILD.get()
        if hold is None:
            return None
        gen = generation_of(self.store)
        mine = hold.get(self)
        if mine is None or mine["gen"] != gen:
            mine = hold[self] = {"gen": gen, "prices": None, "gear": {}}
        return mine

    def price_rows(self) -> list[dict]:
        """The Auctionator scans (wow-prices), one row per item, auction
        house (ruleset, faction) and scan day over price_days, at least the
        Auction House source's window: the price list and the gear advice
        share this one read per eventcache.FRESH_S, or per build inside
        build_scope (prices are the account's, not one character's, so not
        in the event cache). With several people on the install, the shared
        scans of this person's own houses (wowstats.ahshared): anyone's
        newest scan counts."""
        from wowstats.eventcache import FRESH_S

        with self._prices_lock:
            hold = self._hold()
            if hold is not None and hold["prices"] is not None:
                return hold["prices"]
            if hold is None and self._prices and time.monotonic() - self._prices[0] < FRESH_S:
                return self._prices[1]
            days = max(self.settings.price_days, ahsource.WINDOW_DAYS)
            rows = ahshared.price_rows(self.store, self.settings.ah_shared,
                                       start=datetime.now(UTC) - timedelta(days=days))
            if hold is not None:
                hold["prices"] = rows  # the build's: let go with it, not kept in _prices
            else:
                self._prices = (time.monotonic(), rows)
            return rows

    def character_price_rows(self, char: str) -> list[dict]:
        return ahshared.for_character(self.store, char, self.price_rows())[1]

    def char_filter(self, char: str) -> str:
        names = sorted(set(self._aliases.get(char) or [char]) | {char})
        if len(names) == 1:
            return f"char:={lq(char)}"
        return "char:in(" + ", ".join(lq(n) for n in names) + ")"

    def char(self, char: str) -> dict:
        """The character's page data (_char), worked out once a minute per
        character while its reads hold (_minute): the char tab, loot, people,
        the snapshots' inputs and class_meta each worked it out again over the
        whole history, 5 times a build (#752). Kept while the events' write
        generation holds too; a copy each time: callers may change what they
        get."""
        gen = generation_of(self.store)
        hit = self._chars.get(char)
        cache = {char: hit[1]} if hit and hit[0] == gen else {}
        out = self._minute(cache, char, lambda: self._char(char))
        self._chars[char] = (gen, cache[char])
        return copy.deepcopy(out)

    def _char(self, char: str) -> dict:
        cf = self.char_filter(char)
        st = self.stream
        rec = f'{st} feed:="wow-recorder" {cf}'
        sub = self.pool.submit
        vl, own = self.vl, self.q
        jobs = {
            "levels": sub(vl, f'{st} feed:="wow-level" {cf} | fields _time, level, seconds, xp, quests, '
                              f"kills, partial, source_id"),
            "snap": sub(sheet_rows, own, cf),
            "xp": sub(vl, f"{rec} kind:in(xp, level) | fields _time, kind, level, xp, xp_max, rested_xp, zone "
                          f"| sort by (_time desc) | limit 1"),
            "dings": sub(vl, f"{rec} kind:=level | fields _time, level, source_id"),
            # Altoholic's /played (optional): the shipper's kind=played events.
            "played": sub(vl, f'{st} feed:="wow-character" {cf} kind:=played | fields _time, played_total_s, '
                              f"played_level_s, level | sort by (_time desc) | limit 50"),
            "gear": sub(gearmod.sheet_rows, own, cf, "_time, at_basis, source_id, items, ammo_item_id, item_level, "
                                                   "professions, recipes, wanted, spec, spec_from, class, race, "
                                                   "faction"),
            # The Recorder's skill records: each profession's cap (wowstats.profcaps).
            "skills": sub(vl, f"{rec} kind:=skill | fields _time, skill_id, rank, max_rank"),
            # Time per zone from the records' own times (stores.zone_time).
            "zones": sub(vl, f"{rec} {ZONE_RECORDS}"),
            "minutes": sub(vl, f"{rec} {SESSION_BUCKETS}", ("_time",), SESSION_BUCKET_OPS),
            "steps": sub(vl, f"{rec} kind:in(step, skip) | fields _time, kind, guide, step, reason, duration_s, "
                             f"zone, source_id"),
            "dungeons": sub(vl, f'{st} feed:="wow-dungeon" {cf} | fields _time, name, dungeon_id, level, '
                                f"seconds, xp, source_id"),
            "deaths": sub(vl, f"{rec} kind:=death | fields _time, zone, level, source_id"),
            "flights": sub(vl, f"{rec} {FLIGHT_RECORDS}"),
            # By char too: the rows under the first name alone are set apart (storemodels.cut_rows).
            "player_days": sub(vl, f'{st} feed:="wow-player" {cf} {storemodels.NAMED} | stats by (char, player, '
                                   f"context, source, _time:1d) count_uniq(source_id) as n",
                               ("char", "player", "context", "source", "_time"), {"n": "sum"}),
            "players": sub(vl, f'{st} feed:="wow-player" {cf} {storemodels.NAMED} | stats by (player) max(_time) as '
                               f"last_seen, max(level) as level, uniq_values(class) limit 3 as classes, "
                               f"uniq_values(race) limit 3 as races, uniq_values(zone) limit 12 as zones",
                           ("player",), {"last_seen": "maxtime", "level": "max", "classes": "union",
                                         "races": "union", "zones": "union"}),
            # The character's analytical copy, the semantic layer's (wowstats.analysis.copies).
            "layer": sub(self.layer_copy, char),
        }
        res = {k: f.result() for k, f in jobs.items()}
        levels = build_levels(res["levels"])
        dungeons = build_dungeons(dedupe(res["dungeons"]))
        death_rows = dedupe(res["deaths"])
        deaths = build_deaths(death_rows)  # sorts death_rows newest first
        # The numbers come from the semantic layer, one definition with the
        # MCP's query_metric; the rows above keep the facts around them. Its
        # failure is this answer's failure (SemanticError: the last good
        # answer stays, marked stale), never numbers counted here instead.
        layer = pages.numbers(char, res["layer"])
        pages.apply_rows(levels, dungeons, layer)
        pages.apply_deaths(deaths, layer, death_rows)
        if not death_rows and not res["minutes"]:
            # Nothing of the Recorder, which is what counts deaths: unknown,
            # never 0 (the MCP's deaths says the same).
            deaths["total"] = None
        sheet = gearmod.pick_sheet(res["gear"]) or {}
        gear = build_gear(sheet)
        if not (gear and gear["items"]):
            # Syndicator's items win; without them (no gear event, or one
            # with the professions only), Battle.net's whole set.
            gear = with_battlenet_items(gear, gearmod.armory_worn(self.store, char),
                                        bool(getattr(self.store, "profile_vm_url", "")))
        if gear:
            skills = profcaps.newest_skills(res["skills"])
            gear["professions"] = profcaps.fill(gear["professions"], skills)
            from wowstats import crafting

            crafting.describe_professions(gear, jlist(sheet.get("recipes")), skills, side=sheet.get("faction"))
            try:  # vm-wow down or absent: the item level computed, the silhouette
                arm = self.store.character_armory(char)
            except Exception:  # noqa: BLE001
                arm = {}
            add_armory(gear, arm)
        climb = build_climb(levels, res["dings"])
        # "Per level" over the levels the Recorder saw whole, the same ones
        # on both sides (review 6). The same gaps as the coverage note.
        spans = split_sessions(res["minutes"])
        deaths["per_level"] = (None if deaths["total"] is None else
                               deaths_per_level(deaths["by_level"], climb, spans,
                                                coverage.recorder_gaps(spans, res["levels"])))
        header = build_header(char, levels, res, gear, pages.header(layer))
        header.update(played_total(res["played"], levels, header))
        if header.get("level") is not None and not any(
                lv["level"] == header["level"] for lv in levels):
            # The level in play has no row of the table: its purse so far.
            header["gold_in_level"] = pages.gold_cell(header["level"], layer["gold"])
        fill_from_battlenet(header, self.bnet_profile(char))
        cat = talents.shared().get()
        bnet = self.bnet_talents(char)
        cls = header.get("class") or (gear or {}).get("class")
        # The card's talents: Battle.net's read, or the newest whole build an addon read (talents_now).
        tal, spec = self.talents_now(char, cls, bnet, cat,
                                     pages.asker(char, res["layer"]) if res.get("layer") is not None else None)
        spec["scored_for"] = self.scored_for(char, gearmod.pick_sheet(res["gear"]), header, cat, tal)
        if spec.get("name"):
            header["spec"] = spec["name"]  # the hero line says what the talents are
        header["title"] = card_title(header.get("class") or (gear or {}).get("class"), spec)
        ref = self.route_ref()
        for split in levels:
            if split.get("route_s") is None and ref and ref.available:
                plan = ref.level(split["level"], header.get("faction"), header.get("class"))
                split["route_s"] = plan.get("expected_s") if plan else None
        # The pace against the route: the Overview's figure and span (insights.route_pace).
        pace = insights.route_pace(pages.asker(char, res["layer"])) if res.get("layer") is not None else {}
        return {
            "char": char,
            "header": header,
            "levels": levels,
            "route_pace": pace or None,
            "gold_activity": layer["gold_activity"],
            # Where the money comes from and goes, by source (ForeverDB_Helper's ledger): pages.gold_ledger.
            "gold_ledger": layer.get("gold_ledger"),
            # Where each level's time went (wowstats.leveltime): the climb's slow levels explained.
            "time_use": leveltime.time_use(pages.asker(char, res["layer"]), levels) if res.get("layer") is not None
            else None,
            "route_source": ref.source if ref and ref.available else None,
            "climb": climb,
            "zones": zone_totals(zone_time(res["zones"], spans)),
            "steps": build_steps(dedupe(res["steps"]), ref, (layer or {}).get("step_s")),
            "dungeons": dungeons,
            "deaths": deaths,
            "players": build_players(char, res["players"], res["player_days"]),
            "flights": build_flights(dedupe(res["flights"])),
            "gear": gear,
            "spec": spec,
            "talents": tal,
            "legacy": talents.legacy(cat, self.bnet_achievements()),
            # "Your class at level N" (wowstats.classguide): from the class,
            # race, side, level and talents only, never where the character is.
            "class_guide": classguide.block(header, tal),
            # "State of the meta" for the class and spec (wowstats.classmeta):
            # the knowledge base's words, from the class, spec and level only.
            "meta": classmeta.paragraph(header.get("class") or (gear or {}).get("class"),
                                        spec.get("name") or header.get("spec"), header.get("level"), cite=True),
        }

    # ------------------------------------------------------------ gear advice

    def scored_for(self, char: str, row: dict, header: dict, cat, tal: dict) -> dict | None:
        """What the gear advice scores this character for (the player's
        choice: WEIGHTS, else the add-ons' settings), and, when the talents
        are known and level 40 is near, whether that tree's 31-point talent
        needs a respec (sanity_check; the full view only, redact drops it)."""
        if not row:
            return None
        ref = gearmod.reference()
        sheet = gearmod.sheet(row, header)
        self.sheet_talents(sheet, tal)
        w = gearmod.scored_for(ref, sheet.get("class"), sheet, self.settings.weights.get(char))
        if not w:
            return None
        pts = {t["tree"]: t["points"] for t in tal.get("points") or [] if t.get("tree")} if tal.get("available") \
            else {}
        cap = talents.capstone(cat, sheet.get("class"))
        tree = next((t for t in pts if gearmod.spec_key(ref, gearmod.class_token(sheet.get("class")), t) == w["key"]),
                    None)
        w["sanity_check"] = gearmod.capstone_check(ref, sheet.get("class"), w["key"], header.get("level"), pts,
                                                   cap.get(tree) if tree else None)
        return w

    def bnet_talents(self, char: str) -> dict | None:
        """Battle.net's talents (stores.character_talents, from vm-wow), the
        only source of talents since 2026-11-20. None when vm-wow is absent
        or the API doesn't know the character; {"error": True} when vm-wow
        didn't answer, so the card says so rather than "not read yet" (#92)."""
        try:
            return self.store.character_talents(char)
        except Exception:  # noqa: BLE001
            return {"error": True}

    def addon_talents(self, char: str, cls) -> list[dict]:
        """The builds WoWSims Exporter saved (the shipper's wow-talents
        events: the player's own client data, kept like any other event),
        oldest first, as talents.history() reads them; one per change, an
        unreadable string left out (wowstats.wowsims)."""
        from wowstats import wowsims

        rows = self.q(f'feed:="wow-talents" {self.char_filter(char)} | fields _time, talents, level, class '
                      f"| sort by (_time) | limit 5000")
        cat = talents.shared().get()
        out: list[dict] = []
        for r in sorted(rows, key=lambda r: parse_t(r.get("_time"))):
            got = wowsims.decode(cat, cls or r.get("class"), r.get("talents"))  # the addon saves the class too
            if got is None or (out and {k: out[-1][k] for k in ("trees", "ranks")} == got):
                continue
            out.append({"t": r.get("_time"), **got})
        return out

    def talent_history(self, char: str, cls, live: bool = True) -> dict:
        """_talent_history, once per copy of the character's events and
        Battle.net read: kept with the copy (copies.Copy.kept, as
        fight_builds), outside the prepared tables, gone with it. A request
        then costs one instant query to vm-wow (talent_read_at, what
        stores.talent_readings keys its own reuse on, with the UTC day:
        its window slides) instead of the semantic layer's questions:
        /api/fights reads it per request to key its kept answer. vm-wow not
        answering, or the talent catalog missing while it was needed, at
        any of its reads: handed out that once and kept nowhere, never an
        "unknown" kept as "none"."""
        cp = self.layer_copy(char)
        if cp is None or not hasattr(cp, "kept"):
            return _whole(self._talent_history(char, cls, live))
        read_at = None
        if live and getattr(self.store, "profile_vm_url", ""):
            try:
                read_at = self.store.talent_read_at(char)
            except Exception:  # noqa: BLE001 - vm-wow down: the answer says so, and is not kept
                return _whole(self._talent_history(char, cls, live))
        stamp = (live, read_at, datetime.now(UTC).strftime("%Y-%m-%d"))
        return _whole(cp.kept(("talent_history", cls, stamp), lambda: self._talent_history(char, cls, live),
                              keep=lambda h: not h.get("_partial")))

    def _talent_history(self, char: str, cls, live: bool = True) -> dict:
        """How the talents changed, from the state history (wowstats.analysis.
        state, read through the semantic layer's state and state_changes
        models), every source it holds and none hidden: WoWSims Exporter's
        saves (points per tree and talent ranks), the Recorder's learned
        talent spells (to the second; no points per tree, no passive
        talent), Altoholic's spellbook (talent spells added and removed);
        with `live`, Battle.net's reads of the last 3 weeks too (every 2
        hours), read from vm-wow per call and kept nowhere (Blizzard's 30-day
        cap: never a bundle). The addons' builds come first: a Battle.net
        change is listed only where no addon that reads the whole build
        (ForeverDB, then WoWSims Exporter) has a read on both sides of its
        window, so one respec isn't told twice. Each change names its source, its basis (event: the change
        itself; reads, first_seen: between two stored reads) and its window;
        each source says what it can and can't show and its standing
        (current, outpaced: other sources moved past its newest read, so its
        newest value may be old; no_events: nothing from it for this
        character). Which spell is a talent comes from the client's talent
        tables (data/class-reference.json), for any class.

        `builds`: each build source's builds as spans, oldest first (build_spans),
        what a fight's build is read from (fight_builds). Every source's build
        is told in the class's three trees, in the client's tab order and by
        its names (wowsims.tabs, talents.in_tabs), so one build is the same
        text whoever read it: ForeverDB's Shadow 31 and Battle.net's "Shadow
        Magic" 31 with no Holy line are both 2/0/31.

        Battle.net's profile lags the game. A read of its that shows a build
        an addon's earlier capture has grown out of is a late read
        (storemodels.settle): its span says so (`behind`), it is no change
        (nor is the profile catching up afterwards), Battle.net's source
        line reads `behind` with the capture that shows it, and `disagree`
        lists its value beside the addon's.

        {"char", "available", "why", "sources": [...], "changes": [...] newest
        first, "builds", "days", "since", "not_recorded", "addon"}."""
        from wowstats import classguide, missing, storemodels, wowsims
        from wowstats.analysis import state

        days = getattr(self.store, "TALENT_HISTORY_DAYS", 21)
        tok = classguide.token(cls)
        ref = ((classguide.reference().get("classes") or {}).get(tok) or {}).get("talents") or {}
        by_spell = {str(t["spell"]): (name, t.get("tree"), int(t.get("max") or 1)) for name, t in ref.items()
                    if t.get("spell")}
        # The class's trees as the client orders and names them; a class the build table doesn't
        # hold: the trees its talents name.
        trees = wowsims.tabs(tok) or list(dict.fromkeys(t.get("tree") for t in ref.values() if t.get("tree")))
        ask = self.layer_ask(char)
        kinds = {"dimension": "state_kind", "op": "in", "values": ["talent", "talent_tree"]}
        rows = ask(metrics=["change_from", "change_to", "window_s_max"],
                   group_by=["state_kind", "state_key", "what", "state_source", "basis", "seen_t"], where=[kinds])
        spells = [r for r in ask(metrics=["window_s_max"], group_by=["state_key", "state_source", "basis", "seen_t",
                                                                      "op"],
                                 where=[{"dimension": "state_kind", "op": "=", "value": "spell"}])
                  if str(r["state_key"]) in by_spell]
        changes: dict[tuple, dict] = {}

        def change(source: str, seen: float, basis: str, window: float | None) -> dict:
            # One save changes several keys, each with its own basis: the
            # change is as uncertain as its least certain key, as wide as
            # its widest window.
            c = changes.get((source, seen))
            if c is not None:
                if BASIS_ORDER.index(basis) > BASIS_ORDER.index(c["basis"]):
                    c["basis"] = basis
                if float(window or 0) > c["window_s"]:
                    c["window_s"] = int(window)
                    c["window_start"] = _utc(seen - float(window))
            else:
                w = float(window or 0)
                c = changes[(source, seen)] = {
                    "t": _utc(seen), "date": _utc(seen)[:10], "source": source,
                    "source_name": TALENT_SOURCES.get(source, {}).get("name", source), "basis": basis,
                    "window_start": _utc(seen - w) if w else _utc(seen), "window_s": int(w),
                    "before": {}, "after": {}, "gained": [], "dropped": []}
            return c

        for r in rows:
            c = change(r["state_source"], float(r["seen_t"]), r["basis"], r["window_s_max"])
            old, new = r["change_from"], r["change_to"]
            if r["state_kind"] == "talent_tree":
                c["before"][r["what"]] = int(old or 0)
                c["after"][r["what"]] = int(new or 0)
            elif (new or 0) != (old or 0):
                spell = int(r["state_key"])
                x = {"name": r["what"], "spell": spell, "from": int(old or 0), "to": int(new or 0)}
                (c["gained"] if (new or 0) > (old or 0) else c["dropped"]).append(x)
        for r in spells:
            name, _tree, _max = by_spell[str(r["state_key"])]
            c = change(r["state_source"], float(r["seen_t"]), r["basis"], r["window_s_max"])
            x = {"name": name, "spell": int(r["state_key"]), "from": None, "to": None}  # learned: its rank unknown
            (c["dropped"] if r["op"] == "remove" else c["gained"]).append(x)
        out = []
        for c in changes.values():
            if c["before"] or c["after"]:
                names = [t for t in trees if t in c["before"] or t in c["after"]] + sorted(
                    (set(c["before"]) | set(c["after"])) - set(trees))
                c["before"] = [{"tree": t, "points": c["before"].get(t, 0)} for t in names]
                c["after"] = [{"tree": t, "points": c["after"].get(t, 0)} for t in names]
            else:
                c["before"] = c["after"] = []
            if c["before"] != c["after"] or c["gained"] or c["dropped"]:
                out.append(c)
        # Each source's standing for its talent kinds (state_sources.status, through the layer).
        seen = {}
        for r in ask(metrics=["state_last_t"], group_by=["state_kind", "state_source", "source_status"],
                     where=[{"dimension": "state_kind", "op": "in", "values": ["talent", "talent_tree", "spell"]}]):
            if r["state_source"] in TALENT_SOURCES and (r["state_kind"] != "spell" or r["state_source"] != "wowsims"):
                prev = seen.get(r["state_source"])
                if prev is None or float(r["state_last_t"] or 0) > float(prev["state_last_t"] or 0):
                    seen[r["state_source"]] = r
        sources = []
        for key, info in TALENT_SOURCES.items():
            if key == "battlenet":
                continue
            r = seen.get(key)
            sources.append({"source": key, "name": info["name"], "status": (r or {}).get("source_status") or
                            "no_events", "last_read": _utc(float(r["state_last_t"])) if r and r["state_last_t"]
                            else None, "cadence": state.SOURCES.get(key, ("",))[0], "shows": info["shows"],
                            "cannot_show": info["cannot_show"]})
        res = {"char": char, "days": days, "available": bool(out) or any(x["status"] != "no_events" for x in sources),
               "why": None, "sources": sources, "changes": [], "since": None, "not_recorded": []}
        # The one addon that gives points per tree, from the suggested list
        # (ForeverDB; WoWSims Exporter is read when there, never suggested,
        # owner 2026-11-29), named only while no build source sent anything.
        a = missing.addons().get("foreverdb") or {}
        if not any(x["source"] in ("wowsims", "foreverdb") and x["status"] != "no_events" for x in sources) and a:
            res["addon"] = {"name": a.get("name"), "url": a.get("url"), "then": a.get("then")}
        cat, partial = None, False
        builds = addon_builds(ask, trees)
        if live:
            info = TALENT_SOURCES["battlenet"]
            bn = {"source": "battlenet", "name": info["name"], "status": "no_events", "last_read": None,
                  "cadence": "every 2 hours", "shows": info["shows"], "cannot_show": info["cannot_show"]}
            if not getattr(self.store, "profile_vm_url", ""):
                bn["status"], bn["why"] = "unavailable", "no_client"
            else:
                try:
                    readings = self.store.talent_readings(char, days)
                except Exception:  # noqa: BLE001 - vm-wow didn't answer: said so on the source
                    bn["status"], bn["why"], readings = "unavailable", "unreachable", []
                    partial = True
                if readings:
                    cat = talents.shared().get()
                    partial = partial or (cat is None and talents.shared().on)
                    # Each reading with the one before it: a change lies between the last read
                    # that showed the build before and the first that showed this one.
                    by_t = {x["t"]: (x, prev) for prev, x in zip(readings, readings[1:], strict=False)}
                    bn["status"] = "current"
                    bn["first_read"] = _utc(parse_t(readings[0]["t"]).timestamp())
                    bn["last_read"] = _utc(max(parse_t(x.get("until") or x["t"]).timestamp() for x in readings))
                    mine: list[dict] = []
                    for x in readings:
                        _held(mine, _build_span(
                            "battlenet", talents.in_tabs(x.get("trees") or [], trees), parse_t(x["t"]).timestamp(),
                            parse_t(x.get("until") or x["t"]).timestamp(), status="current", open=False))
                    mine[-1]["open"] = True
                    # The addons first: a read that shows a build an addon's capture already grew out
                    # of is the profile running late (storemodels.settle), no build and no change.
                    builds = storemodels.settle(builds + mine, BUILD_SOURCES)
                    late = {b["until_t"]: b["behind"] for b in builds if b.get("behind")}
                    if builds[-1].get("behind"):
                        bn["status"], bn["behind"] = "behind", builds[-1]["behind"]
                    # The addons first: an addon that read the whole build before the window and after it
                    # tells this change itself, between its own two reads.
                    reads = {}
                    for b in builds:
                        if b["source"] in BUILD_SOURCES:
                            lo, hi = reads.get(b["source"], (b["from_t"], b["until_t"]))
                            reads[b["source"]] = (min(lo, b["from_t"]), max(hi, b["until_t"]))
                    for c in storemodels.talent_changes(talents.history(cat, cls, readings)):
                        x, prev = by_t.get(c["t"]) or ({}, None)
                        t = parse_t(c["t"]).timestamp()
                        w0 = parse_t(prev.get("until") or prev["t"]).timestamp() if prev else None
                        if w0 is not None and any(lo <= w0 and hi >= t for lo, hi in reads.values()):
                            continue
                        c["before"] = talents.in_tabs(c["before"], trees)
                        c["after"] = talents.in_tabs(c["after"], trees)
                        if c["before"] == c["after"] and not c["gained"] and not c["dropped"]:
                            continue  # the same build, spelled another way by two reads
                        # From a late read to no more than the addon had captured: the profile
                        # catching up with a change the addon told with its own window.
                        told = late.get(w0)
                        now = "/".join(str(x["points"]) for x in c["after"])
                        if told and (now == told["build"] or storemodels.behind({"build": now}, told)):
                            continue
                        out.append({**c, "t": _utc(t), "source": "battlenet", "source_name": info["name"],
                                    "basis": "reads" if w0 is not None else "open_start",
                                    "window_start": _utc(w0) if w0 is not None else None,
                                    "window_s": int(t - w0) if w0 is not None else None,
                                    # Reads were missed inside the window: wider than the 2 hours between two reads.
                                    "outage": bool(x.get("outage"))})
            sources.append(bn)
            res["available"] = res["available"] or bn["status"] in ("current", "behind")
            if any(x["source"] == "wowsims" and x["status"] != "no_events" for x in sources):
                cat = cat or talents.shared().get()
                now = self.bnet_talents(char)
                partial = partial or (cat is None and talents.shared().on) or bool((now or {}).get("error"))
                try:
                    res["not_recorded"] = wowsims.missing_from(cat, cls, now)
                except Exception:  # noqa: BLE001 - the gap list is a footnote: without it, no list
                    res["not_recorded"], partial = [], True
        out.sort(key=lambda c: c["t"], reverse=True)
        res["changes"] = talent_rows(out)
        res["builds"] = sorted(builds, key=lambda b: (b["from_t"], b["source"]))
        res["since"] = min((x["last_read"] for x in sources if x["last_read"]), default=None)
        res["disagree"] = _with_battlenet(_talent_disagreements(ask), res["builds"])
        if not res["available"]:
            res["why"] = "no_source"
        # A source that failed under this answer (talent_history keeps none such).
        res["_partial"] = partial
        return res

    def fight_builds(self, char: str, history: dict) -> dict:
        """_fight_builds, once per copy of the character's events and talent
        history (the newest Battle.net read included): kept with the copy
        (copies.Copy.kept), outside the prepared tables, gone with it."""
        import hashlib

        cp = self.layer_copy(char)
        if cp is None or not hasattr(cp, "kept"):
            return self._fight_builds(char, history)
        key = ("fight_builds", hashlib.sha256(json.dumps(history, sort_keys=True, default=str).encode()).hexdigest())
        return cp.kept(key, lambda: self._fight_builds(char, history))

    def _fight_builds(self, char: str, history: dict) -> dict:
        """The talent build in force at each of the character's fights (the
        combat log's, from the prepared copy), from the best source whose
        build holds the whole fight: an addon's read of the whole build
        (ForeverDB, then WoWSims Exporter), else Battle.net's (in `history`,
        talent_history's answer, only when it was asked with `live`). A
        source's newest build stays in force after its newest read until a
        stored source says the talents changed (`history`'s changes; for an
        addon's build a level gained too, a point to spend). A Battle.net
        read an addon's capture shows was late holds no fight past the start
        of the window that change fell in (storemodels.settle). A fight no
        read holds, between two reads of an addon, is placed by the level
        the character had then, the next source that has it (basis `level`,
        storemodels.by_level: certain at the earlier build's level, above
        it on the assumption that each point was spent at its ding). Joined
        for this one answer through the `fight_builds` store model
        (wowstats.storemodels.fight_builds): Battle.net's builds are read
        from vm-wow per call and reach no prepared table, no copy on disk
        and no kept finding (wowstats.analysis.prep: nothing from Battle.net).

        {"fights", "builds": [...] oldest first, one per build whatever the
        source ({build, spec, sources: [{source, basis, fights}], from, until,
        fights, kills, active_s, damage, dps, s_per_kill, mix, like_for_like}), "unknown": [{why,
        means, fights, kills}], "sources": the build sources in the order
        tried}."""
        from wowstats import killspeed, storemodels, talentgen

        run, size = killspeed.history_reader(self.layer_copy(char))
        rows = killspeed.history_rows(run, "fight_t", page_size=size,
                                      metrics=["damage", "fight_s", "fight_active_s", "fight_kills"],
                                      group_by=["fight_t", "level", "zone", "fight_context"])
        fights = [{**json.loads(r["fight_context"] or "{}"), "fight_t": r["fight_t"],
                   "t_end": float(r["fight_t"]) + float(r["fight_s"] or 0),
                   "level": r["level"], "zone": r["zone"], "damage": r["damage"],
                   "active_s": r["fight_active_s"], "kills": r["fight_kills"]}
                  for r in rows if r["fight_t"] is not None]
        order = (*BUILD_SOURCES, "battlenet")
        # What the stored sources saw of the talents changing, as (earliest, seen): what ends a
        # build in force after Battle.net's newest read (storemodels.build_at).
        changed = [(t - float(c.get("window_s") or 0), t) for c in history.get("changes") or []
                 if c.get("source") != "battlenet" for t in [parse_t(c["t"]).timestamp()]]
        # The levels gained, each by its most exact source, as the talent points they gave
        # (talentgen.points_at: the client's rule): what ends an addon's newest build in force
        # besides a talent change, and what places a fight between two of its reads (by_level).
        dings: dict = {}
        for r in self.layer_ask(char)(metrics=["change_to", "window_s_max"], group_by=["state_source", "seen_t"],
                                      where=[{"dimension": "state_kind", "op": "=", "value": "level"}]):
            level, t, w = opt_num(r["change_to"]), float(r["seen_t"]), float(r["window_s_max"] or 0)
            if level is not None and (level not in dings or w < dings[level][1] - dings[level][0]):
                dings[level] = (t - w, t)
        earned: dict = {}
        for level in sorted(dings):
            earned.setdefault(talentgen.points_at(int(level)), dings[level])
        for f in fights:
            f["allowed"] = talentgen.points_at(int(f["level"])) if f["level"] is not None else None
        # The addons' changes whose whole gain is one talent: the builds between are known.
        one = {(c["source"], int(parse_t(c["t"]).timestamp())) for c in history.get("changes") or []
               if c.get("source") in BUILD_SOURCES and len(c.get("gained") or []) == 1 and not c.get("dropped")}
        out = storemodels.fight_builds(fights, history.get("builds") or [], order, changed, earned, one)
        have = {b["source"] for b in history.get("builds") or []}
        return {**out, "sources": [s for s in order if s in have]}

    def fights(self, char: str, history: dict | None = None) -> dict:
        """The page's Fights block (wowstats.killspeed): kill speed from the
        combat log, else the Recorder's combat seconds per paid kill with that
        basis said, and the one line to do a rule has evidence for. `history`:
        talent_history's answer, for the build in force at each fight
        (fight_builds); None leaves the builds out."""
        from wowstats import killspeed

        cp = self.layer_copy(char)
        builds = None
        if history is not None and cp is not None:
            try:
                builds = self.fight_builds(char, history)
            except Exception:  # noqa: BLE001 - the builds are a detail: without them, the rest
                builds = None
        try:
            setup = (missing.setup(self.q) or {}).get("combatlog")
        except Exception:  # noqa: BLE001 - the setup report is a detail: without it, today's line
            setup = None
        run, size = killspeed.history_reader(cp)
        return {"char": char, **killspeed.answer(run, builds, setup, page_size=size)}

    def bnet_profile(self, char: str) -> dict:
        """Battle.net's profile (stores.character_profile), {} when vm-wow
        is down, absent, or holds nothing read in the last 30 days."""
        try:
            return self.store.character_profile(char) or {}
        except Exception:  # noqa: BLE001
            return {}

    def bnet_achievements(self) -> dict | None:
        """The account's completed achievements on Battle.net (the Legacy
        points); None when vm-wow is absent, {"error": True} when it didn't
        answer (talents.legacy says so, #92)."""
        try:
            return self.store.account_achievements()
        except Exception:  # noqa: BLE001
            return {"error": True}

    def talents_now(self, char: str, cls, bnet: dict | None, cat: dict | None = None, ask=None) -> tuple[dict, dict]:
        """The talents now and the spec line, from whichever source has the
        whole build: the one chain the card, the gear advice's spec
        detection and the MCP read (tools.current_talents), each link tried
        before the answer says there are none.

        - Battle.net's read (`bnet`: bnet_talents' answer; None where it
          may not be read, the MCP with the person's switch off);
        - the newest whole build an addon read (addon_talents: ForeverDB's
          capture, WoWSims Exporter's save), when Battle.net has none or
          that read is the newer one. It carries its source, its read time,
          `status` (outpaced: other sources stored talent changes after it)
          and `learned_since`, the talent spells the Recorder saw learned
          after it;
        - neither: Battle.net's answer with its why. No build is made of
          learned spells (talent_spells_seen lists them).

        `ask`: the character's semantic asker, layer_ask's by default; a
        layer that doesn't answer leaves Battle.net's word alone."""
        cat = cat if cat is not None else talents.shared().get()
        tal, spec = talents.from_battlenet(cat, cls, bnet)
        if tal.get("available"):
            tal = {**tal, "source_key": "battlenet", "status": "current"}
        try:
            ask = ask or self.layer_ask(char)
            build = addon_talents(ask, cls)
        except Exception:  # noqa: BLE001 - no layer for this character: no addon build to read
            build = None
        if not build or (tal.get("available") and not (tal.get("at") and parse_t(build["at"]) > parse_t(tal["at"]))):
            return tal, spec
        return talents.from_addon(cat, cls, {**build, "learned_since": learned_since(ask, build["source_key"])})

    @staticmethod
    def sheet_talents(sheet: dict, tal: dict) -> None:
        """The gear advice's spec detection on a sheet: the points per tree
        in the game's tab order and who read them (talents_now's answer:
        Battle.net, or the newest whole build an addon read). None when no
        source has the build."""
        known = bool(tal.get("available"))
        sheet["talents"] = (tal.get("points") or None) if known else None
        sheet["talents_from"] = tal.get("source") if known else None

    def quests_done(self, char: str, worn: dict | None = None) -> dict[int, str]:
        """Every quest the character has done -> what says so: the history
        (quests_history), plus what Battle.net says it wears now
        (wowstats.quests.with_battlenet; `worn`: gear.armory_worn's answer
        when the caller has it, else read here, live). The one answer Gear,
        the Overview and the MCP read."""
        if worn is None:
            worn = gearmod.armory_worn(self.store, char)
        return quests.with_battlenet(self.quests_history(char), quests.worn_ids(worn))

    def quests_history(self, char: str) -> dict[int, str]:
        """wowstats.quests.history: the Recorder, the quest addons and every
        gear and bags sheet it ever sent, so a reward sold or replaced since
        still counts. No Battle.net data, so it may be cached a minute."""

        st = self.stream
        cf = self.char_filter(char)
        return self._minute(self._done, char, lambda: quests.history(lambda q: self.vl(f"{st} {q}"),
                                                                     f'feed:="wow-recorder" {cf}', cf))

    def writ_turnins(self, char: str) -> dict[int, float]:
        """Craftsman's Writ quest id -> the Recorder's last hand-in (unix s): since 2026-12-08 a writ handed in
        is gone for good, one done before may be available again (wowstats.favor.writs_done)."""
        from wowstats import favor
        from wowstats.stores import parse_t

        ids = sorted(favor.writ_quest_ids())
        if not ids:
            return {}
        q = (f'{self.stream} feed:="wow-recorder" {self.char_filter(char)} kind:=turnin '
             f'quest_id:in({", ".join(map(str, ids))}) | stats by (quest_id) max(_time) as t')
        out = {}
        for r in self.vl(q):
            try:
                out[int(float(r["quest_id"]))] = parse_t(r.get("t")).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def gear(self, char: str, spec: str | None = None, mode: str | None = None, pvp: bool | None = None) -> dict:
        """Gear advice (wowstats.gear): per slot what is worn, the best item
        at this level and the next one coming, and the upgrades in order.
        spec: the page's choice, else Polestar's setting or the player's pick.
        mode: the endgame preference. Leveling applies through 59.
        pvp: whether PvP rewards count, else the character's saved toggle."""
        gi = self.gear_inputs(char)
        if not gi["available"]:
            return gi
        if mode is None:
            mode = gearmode.saved(self.settings.state, char)
        if pvp is not None:
            gi = {**gi, "pvp": pvp}
        try:
            advice = self._advice(char, gi, spec, mode)
        except gearmod.GearError as e:
            return {**gi["base"], "available": False, "why": str(e)}
        return {**gi["base"], "available": True, "at": gi["at"], "talents": gi["sheet"].get("talents"),
                "worn_stats": gi["worn_stats"], **advice,
                **({} if gi["worn_from"] == "sheet" else gearmod.unknown_worn(gi["worn_from"]))}

    def _advice(self, char: str, gi: dict, spec: str | None, mode: str | None) -> dict:
        """gear.advise for one gear variant, once per build for the variants
        it can't tell apart: below 60 every mode scores with the Leveling
        weights (gear.mode_at_level), so a level-30 character's PvE and PvP
        modes are its Leveling answer (2026-12-09: 48 gear variants a build,
        16 of them different). A reuse records the first one's reads again
        (eventcache.computed)."""
        def work():
            return gearmod.advise(gearmod.reference(), gi["sheet"], spec=spec, mode=mode, **gear_args(gi))

        hold = self._hold()
        if hold is None:
            return work()
        key = (char, spec, gearmod.mode_at_level(mode, gi.get("level")), bool(gi.get("pvp")))
        memo = hold.setdefault("advice", {})
        hit = memo.get(key)
        if hit is None or not answerdeps.holds(getattr(hit[1], "deps", None)):
            hit = memo[key] = eventcache.computed(work)
            return hit[0]
        eventcache.replay(hit[1])
        return hit[0]

    def gear_inputs(self, char: str) -> dict:
        """_gear_inputs, once per character in a build (build_scope): every
        gear variant (spec, mode, PvP) and the planner score from the same
        inputs. A reuse records the reads of the first again
        (eventcache.computed), so each answer says the data it stands on.
        Outside a build (a gear read the set doesn't serve: the MCP's `gear`
        with a spec or a mode), the last build's, while no upload moved the
        events since; the saved weights and PvP toggle read now. Before, each
        such read worked them out again: 10 to 12 s on a real account's
        first call after a build, the scans and the copy read cold (#615)."""
        hold = self._hold()
        if hold is None:
            built = self._built_gear
            hit = built[1].get(char) if built and built[0] == generation_of(self.store) else None
            if hit is None or not answerdeps.holds(getattr(hit[1], "deps", None)):
                return self._gear_inputs(char)
            eventcache.replay(hit[1])
            gi = hit[0]
            if not gi.get("available"):
                return gi
            return {**gi, "weights": self.settings.weights.get(char), "pvp": gearmode.pvp(self.settings.state, char)}
        hit = hold["gear"].get(char)
        if hit is None or not answerdeps.holds(getattr(hit[1], "deps", None)):
            shared = _SHARED_GEAR.get()
            key = (hold["gen"], self.inputs_key(char))
            hit = None if shared is None else shared.get(key)
            if hit is None or not answerdeps.holds(getattr(hit[1], "deps", None)):
                hit = hold["gear"][char] = eventcache.computed(lambda: self._gear_inputs(char))
                if shared is not None:
                    shared[key] = hit
                return hit[0]
            hold["gear"][char] = hit
        eventcache.replay(hit[1])
        return hit[0]

    def inputs_key(self, char: str) -> tuple:
        """Everything _gear_inputs reads besides the events' generation: the
        stores it asks (the events, the archive, the person, and vm-wow's
        profile series for Battle.net; the market's vm_url is never read
        there) and the settings, whole. Two Views with equal keys work out
        equal gear inputs: the page's and the MCP's share one."""
        s = self.store
        return (char, type(s).__name__, id(s) if not isinstance(getattr(s, "vl_url", None), str) else None,
                *(getattr(s, a, None) for a in ("vl_url", "vl_archive_url", "stream", "logs_filter", "hot_days",
                                                "account_id", "profile_vm_url")), repr(self.settings))

    def _gear_inputs(self, char: str) -> dict:
        """What the doll's advice is scored from: the newest sheet with
        Battle.net's talents and worn stats, the level, the quests done, the
        bags and the auction house. The planner scores the Dungeons panel and
        the Overview's dungeon moves from these same inputs (wowstats.plan
        inputs `gear_inputs`), so every item line's BiS share starts from the
        doll's badge (owner, 2026-11-21: one number per slot). {"available":
        False, "why"} without a sheet to score."""
        cf = self.char_filter(char)
        st = self.stream
        rec = f'{st} feed:="wow-recorder" {cf}'
        sub = self.pool.submit
        vl, own = self.vl, self.q
        jobs = {
            "gear": sub(gearmod.sheet_rows, own, cf),
            "snap": sub(sheet_rows, own, cf),
            "xp": sub(vl, f"{rec} kind:in(xp, level, zone) | fields _time, kind, level, zone "
                          f"| sort by (_time desc) | limit 1"),
            # Quests already done (wowstats.quests): their rewards are gone.
            "done": sub(self.quests_history, char),
            # The writs handed in since the one-time rule (crafting.crafter_of): gear and professions alike.
            "turnins": sub(self.writ_turnins, char),
            # What the bags and the bank hold: those upgrades are an equip away.
            "held": sub(gearmod.held_rows, own, cf),
            # The quest log and the guide step: a quest source's work
            # (wowstats.questwork) reads both.
            "log": sub(vl, f"{rec} {quests.Q_LOG}"),
            "step": sub(vl, f"{rec} {quests.Q_STEP}"),
        }
        # Reputations and the PvP rank: a quartermaster's item is an upgrade
        # once the standing is held (wowstats.gear rep_check). Optional, like
        # the prices: a read that fails leaves them unknown, never the advice.
        standings = sub(gearmod.standing_rows, own, cf)
        # What is on sale on the auction house (wowstats.ahsource): the
        # scans are the price list's own read.
        ah = {k: sub(vl, f"{st} {q}", keys, ops)
              for k, (q, keys, ops) in ahsource.queries(cf, f'feed:="wow-recorder" {cf}').items()}
        ah["items"] = sub(self.character_price_rows, char)
        res = {k: f.result() for k, f in jobs.items()}
        row = gearmod.pick_sheet(res["gear"])
        header = build_header(char, [], res)
        fill_from_battlenet(header, self.bnet_profile(char))
        base = {"char": char, "name": header["name"], "polestar": header["polestar"]}
        worn = gearmod.armory_worn(self.store, char)
        worn_read = gearmod.worn_read(coverage.battlenet(coverage.bnet_of(self.store, char)), worn)
        worn_from = "sheet"
        if not gearmod.sheet_has_items(row):
            # No items from Syndicator (no gear event, or one with the
            # professions only): Battle.net's equipment, else every slot
            # open (the best items for the level), said to be an estimate.
            if not (header.get("class") or (row or {}).get("class")):
                return {**base, "available": False, "why": "no character sheet yet"}
            row, worn_from = gearmod.no_sheet(header, worn, row)
        sheet = gearmod.sheet(row, header)
        self.sheet_talents(sheet, self.talents_now(char, sheet.get("class"), self.bnet_talents(char))[0])
        sheet["worn_stats"] = worn
        try:
            rep_rows = standings.result()
            sheet["reps"], sheet["pvp_rank"] = gearmod.standings_of(rep_rows)
            sheet["turn_in_rep"] = gearmod.turn_in_gains(rep_rows)
            sheet["favor_held"] = gearmod.favor_of(rep_rows)
        except SourceError:
            sheet["reps"], sheet["pvp_rank"], sheet["turn_in_rep"] = None, None, None
        done = set(quests.with_battlenet(res["done"], quests.worn_ids(worn)))
        log = quests.in_log(res["log"], done)
        try:
            sheet["professions"] = profcaps.fill(sheet["professions"], profcaps.newest_skills(ah["skills"].result()))
            market = ahsource.market({k: f.result() for k, f in ah.items()}, faction=sheet.get("faction"),
                                     money=header.get("money_copper"), who=sheet, done=done, log=log)
            market_error = None
        except SourceError as e:
            # No prices is no reason to lose the advice, but the cause is said: in the log and the answer.
            _log.warning("gear: market inputs of %s unread: %s: %s", char, type(e).__name__, e)
            market, market_error = None, type(e).__name__  # the class only: the message names hosts
        # The character's own fights from the combat log, for the effects
        # priced by the hits it takes: the prepared build's fight_measures
        # row (wowstats.itemeffects.measures). Optional: None leaves those
        # effects not counted ("needs your combat log"), never the advice.
        try:
            fights = itemeffects.measures(self.layer_copy(char))
        except Exception as e:  # noqa: BLE001 - logged with its cause; those effects then not counted
            _log.warning("gear: fight measures of %s unread: %s: %s", char, type(e).__name__, e)
            fights = None
        return {"available": True, "base": base, "at": row.get("_time"), "worn_from": worn_from,
                # Whose read the worn items are, and where two addons differ (gear.pick_sheet).
                "items_from": row.get("items_from") if worn_from == "sheet" else None,
                "items_differ": row.get("items_differ") or [] if worn_from == "sheet" else [],
                "worn_stats": worn_read, "sheet": sheet,
                "level": header.get("level"), "zone": header.get("zone"), "done": done,
                "writ_turnins": res["turnins"],
                "log": log, "route": quests.position(res["step"]),
                "weights": self.settings.weights.get(char), "held": gearmod.newest_bags(res["held"]),
                "market": market, "market_error": market_error,
                # The PvP rewards toggle (wowstats.gearmode): off unless saved.
                "pvp": gearmode.pvp(self.settings.state, char), "fights": fights}

    def meta(self, char: str, data: dict | None = None, advice: dict | None = None, cite: bool = False,
             cov: dict | None = None) -> dict:
        """The class's meta for this character and how close it is to it
        (wowstats.classmeta): the character page's answer and the gear
        advice, as the page has them. cov: the caller's coverage (the page's,
        the MCP's coverage_for), the one the talents gap's fix comes from."""
        data = data if data is not None else self.char(char)
        if advice is None:
            try:
                advice = self.gear(char)
            except Exception:  # noqa: BLE001 - no gear advice: the other parts still count
                advice = None
        return classmeta.answer(data, advice, cite=cite, cov=cov)

    # ------------------------------------------------------------ insights

    def q(self, query: str) -> list[dict]:
        """A LogsQL query after the stream filter (insights.Q)."""
        return self.vl(f"{self.stream} {query}")

    @staticmethod
    def route_ref():
        try:
            from wowstats.mcp import route
        except ImportError:
            return None
        return route.reference()

    @staticmethod
    def who(data: dict) -> dict:
        hd = data.get("header") or {}
        return {"faction": hd.get("faction"), "race": hd.get("race"), "class": hd.get("class")}

    def insights(self, char: str, data: dict | None = None, advice: dict | None = None) -> dict:
        """Everything the Overview, next_moves and sanity_check read, in one
        pass: the character page's data, gear advice, deaths with their
        likely killer, dungeon runs, sessions, skills and guide steps."""
        cf = self.char_filter(char)
        rec = insights.rec(cf)
        sub = self.pool.submit
        jobs = {
            "data": sub(self.char, char) if data is None else None,
            "advice": sub(self.gear, char) if advice is None else None,
            "steps": sub(self.q, f"{rec} kind:=step | fields _time, guide, step, reason, source_id"),
            "sessions": sub(insights.sessions, self.q, cf),
            "skills": sub(self.q, f"{rec} kind:=skill | fields _time, skill_id, rank, max_rank, source_id"),
            "runs": sub(insights.dungeon_runs, self.q, cf),
            **{k: sub(self.q, q) for k, q in riding.queries(cf, rec).items()},
        }
        res = {k: (f.result() if f else None) for k, f in jobs.items()}
        data = data if data is not None else res["data"]
        advice = advice if advice is not None else res["advice"]
        ds = insights.deaths(self.q, cf, self.layer_ask(char))
        steps_rows = sorted(dedupe(res["steps"]), key=write_order)
        skills = profcaps.newest_skills(dedupe(res["skills"]))
        # Riding from the spellbook too: the Recorder misses a training it didn't see.
        skills = riding.merge(skills, res["riding_book"], res["riding_learn"])
        return {"data": data, "advice": advice if (advice or {}).get("available") else None, "deaths": ds,
                "runs": res["runs"], "sessions": res["sessions"], "steps_rows": steps_rows, "skills": skills,
                "skill_rows": sorted(dedupe(res["skills"]), key=lambda r: parse_t(r.get("_time")))}

    def layer_copy(self, char: str):
        """The character's analytical copy (wowstats.analysis.copies), the
        one the MCP's tools and the planner read too; None: no events."""
        from wowstats.analysis import copies

        # The view's own store: the same key as the MCP's (copies.key_of reads
        # the stores' addresses and tenant, not the object).
        return copies.of(self.store, char)

    def layer_ask(self, char: str):
        """The semantic layer on the character's copy (the one the character
        page's numbers read: wowstats.analysis.pages.asker), for the
        Overview's pace and death counts. A failure raises SemanticError:
        the Overview fails like any answer, never shows its lines without
        the layer's counts."""
        return pages.asker(char, self.layer_copy(char))

    def overview(self, char: str, *, dungeon_panel: dict | None = None) -> dict:
        """The home page of a character: on track or not, what's happening
        now, how the guide is followed, the top upgrades, deaths, the two
        questions (next moves, sanity check) and the Overview's one list of
        moves made from both. Every line links its section."""
        x = self.insights(char)
        data, advice, ref = x["data"], x["advice"], self.route_ref()
        who = self.who(data)
        hd = data.get("header") or {}
        gear = data.get("gear") or {}
        ask = self.layer_ask(char)
        ov = insights.overview(data, advice, x["deaths"], ref, who, x["steps_rows"], x["sessions"], ask,
                               dungeon_panel=dungeon_panel)
        profs = gear.get("professions") or []
        talents = (advice or {}).get("talents") if advice else None
        done = self.quests_history(char) if (hd.get("class") or "").upper() in {"PALADIN", "WARLOCK"} else ()
        ov["next_moves"] = insights.next_moves(hd.get("level"), advice, hd, ov["on_track"], ov["guide"], profs,
                                               x["skills"], done=done, dungeon_panel=dungeon_panel)
        ov["sanity_check"] = insights.sanity_check(hd.get("level"), x["deaths"], ov["guide"], ov["on_track"],
                                                   advice, profs, x["skills"], talents, gear.get("items"), hd,
                                                   ask=ask, dungeon_panel=dungeon_panel)
        ov["moves"] = insights.overview_moves(ov["next_moves"], ov["sanity_check"])
        ov["deaths_detail"] = x["deaths"][::-1][:15]
        ov["clusters"] = insights.death_clusters(ask, x["deaths"])
        ov["runs"] = x["runs"]
        ov["roster_note"] = insights.ROSTER_NOTE
        ov["char"] = char
        ov["header"] = with_rested_estimate(hd, dungeon_panel)
        route = ask(metrics=list(planfacts.ANCHOR))[0] if hd.get("at_level_cap") is False else {}
        ov["current_route"] = ({key: route[metric] for metric, key in planfacts.ANCHOR.items()}
                               if route.get("route_guide") and route.get("route_next_step") else None)
        last = next(iter(x["sessions"]), None)
        ov["last_session"] = {k: last[k] for k in ("end", "seconds")} if last else None
        ov["route_source"] = ref.source if ref and ref.available else None
        return ov

    def gear_history(self, char: str) -> list[dict]:
        rows = self.q(f'feed:="wow-gear" {self.char_filter(char)} | fields _time, items, ammo_item_id, item_level, '
                      "professions, spec, class, race, faction, source_id")
        out = []
        for r in sorted(dedupe(rows), key=lambda r: parse_t(r.get("_time"))):
            g = build_gear(r) or {}
            out.append({**g, "_time": r.get("_time")})
        return out

    def timeline(self, char: str) -> dict:
        x = self.insights(char, advice={})
        gh = self.gear_history(char)
        ev = insights.timeline(x["data"], x["deaths"], x["runs"], x["sessions"], gh, x["skill_rows"],
                               x["steps_rows"], self.route_ref())
        levels = sorted(insights.windows(x["data"]))
        return {"char": char, "events": ev, "kinds": list(insights.TIMELINE_KINDS), "levels": levels,
                "gear_history_since": gh[0]["_time"] if gh else None}

    def skill_records(self, char: str) -> list[dict]:
        """The Recorder's skill records (rank and cap, each time the skill
        list changed): the professions' caps (wowstats.profcaps)."""
        rec = f'{self.stream} feed:="wow-recorder" {self.char_filter(char)}'
        return self.vl(f"{rec} kind:=skill | fields _time, skill_id, rank, max_rank")

    def snapshot_inputs(self, char: str) -> tuple[dict, dict, list[dict], list[dict], list[dict]]:
        """What every level's snapshot reads and no level changes: the
        character's data, its level windows, its deaths (each with a fight
        lookup) and its gear history; cached a minute, like reconstruction.
        The publisher asks for every level in a row: rebuilt per level, these
        made a long history's build quadratic in its deaths."""

        def build():
            data = self.char(char)
            ds = list(insights.deaths(self.q, self.char_filter(char), self.layer_ask(char)))
            return data, insights.windows(data), ds, self.gear_history(char), self.skill_records(char)

        return self._minute(self._snap_in, char, build)

    def finished_span(self, char: str, level: int) -> tuple[str, str, int] | None:
        """A finished level's span (its ding, the next ding) and how many of
        the character's events fall up to the next ding's second: what its
        snapshot reads (wowstats.frozen). None for the level in play or one
        the timeline doesn't have."""
        import bisect

        _, wins, _, _, _ = self.snapshot_inputs(char)
        span = wins.get(level)
        if span is None or span[1] is None:
            return None
        try:
            rows = self.store.cache.rows(char) if getattr(self.store, "use_cache", False) else None
        except SourceError:  # a store the snapshot doesn't read through (a publish's stand-in): not kept
            return None
        if rows is None:
            return None
        # EventCache stores rows in parsed-time order, including ties.
        n = bisect.bisect_right(rows, span[1].timestamp(), key=lambda r: parse_t(r.get("_time")).timestamp())
        return (iso(span[0]) if span[0] else "", iso(span[1]), n)

    def snapshot(self, char: str, level: int) -> dict:
        """The character as it was at `level` (the level slider)."""
        data, wins, ds, gh, skills = self.snapshot_inputs(char)
        if level not in wins:
            return no_level(char, level)
        cf = self.char_filter(char)
        snap = insights.snapshot(level, data, wins[level], gh, self.q, cf, self.route_ref(), self.who(data), ds)
        g = snap.pop("gear")
        snap.update(char=char, available=True, levels=sorted(wins))
        end = insights.snapshot_as_of(wins[level][1])
        if g:
            snap["gear"] = {k: g.get(k) for k in ("items", "item_level", "professions")}
            if g.get("ammo_item_id"):
                snap["gear"]["ammo_item_id"] = g["ammo_item_id"]
            # The caps as they were at the end of that level: the Recorder's
            # records up to then, else the trainer tier (the same rule as
            # the page's current caps).
            snap["gear"]["professions"] = profcaps.fill(snap["gear"]["professions"] or [],
                                                        profcaps.newest_skills(skills, until=end.timestamp()))
            snap["gear"]["items"] = [{**i, "certainty": "exact"} for i in snap["gear"]["items"] or []]
            snap["bis"] = self._bis_at(char, level, g, data)
        else:
            # No sheet from then: the replay of what the Recorder saw it get
            # (wowstats.history), every slot "likely", never a fact; slots it
            # has nothing for stay out (unknown), and so does any level that
            # ended before the first record.
            recon = self.reconstruction(char, data, gh)
            if recon is not None and end >= recon[0].start:
                from wowstats import history

                items = history.items_at(gearmod.reference(), recon[0], end, recon[2])
                if items:
                    snap["gear"] = {"items": items, "item_level": None}
                    snap["gear_reconstructed"] = True
                    snap["gear_records_from"] = iso(recon[0].start)
                    snap["gear_check"] = recon[1]
        if not g:
            from wowstats import gear as gm
            ref = gm.reference()
            looted = []
            for iid in snap.pop("looted_item_ids", []):
                info = ref.item(iid)
                if info and info.get("inv") and (info.get("quality") or 0) >= 2:
                    looted.append({"item_id": iid, "name": (ref.data.get("names") or {}).get(str(iid))
                                   or forever.item_name(iid),
                                   "inv": info.get("inv"), "item_level": info.get("ilvl")})
            snap["looted_gear"] = looted[:20]
        return snap

    def reconstruction(self, char: str, data: dict, gh: list[dict]):
        """(the anchored replay, its agreement with the first sheet, the
        shipped item names) or None, cached a minute."""
        return self._minute(self._recon, char, lambda: self._reconstruct(char, data, gh))

    def _reconstruct(self, char: str, data: dict, gh: list[dict]):
        from wowstats import history
        from wowstats import items as itemsmod

        base = insights.rec(self.char_filter(char))
        turnins, loots, crafts, lvls = self.pool.map(lambda q: dedupe(self.q(f"{base} {q}")), (
            history.Q_TURNIN, history.Q_LOOT, history.Q_CRAFT, "kind:=level | fields _time, level"))
        dings = insights.dings_from(data.get("levels") or [], lvls)
        hd = data.get("header") or {}
        last = gh[-1] if gh else {}
        sheet = {"class": (hd.get("class") or last.get("class") or "").upper(),
                 "race": hd.get("race") or last.get("race"), "faction": hd.get("faction"), "spec": last.get("spec")}
        try:
            out = history.build(gearmod.reference(), sheet, turnins, loots, crafts, dings, gh)
        except (gearmod.GearError, ValueError, TypeError, KeyError):
            out = None
        if out is not None:
            names = itemsmod.shared()
            for sp in (x for spans in out[0].slots.values() for x in spans):
                key = str(sp.item_id)
                if sp.item_id and key not in out[2]:
                    nm = names.get(sp.item_id)[0]
                    if nm:
                        out[2][key] = nm
        return out

    def _bis_sheet(self, g: dict, data: dict) -> dict:
        hd = data.get("header") or {}
        row = {"items": json.dumps(g.get("items") or []), "class": (hd.get("class") or "").upper(),
               "race": hd.get("race"), "faction": hd.get("faction"), "spec": g.get("spec"),
               "professions": json.dumps(g.get("professions") or [])}
        return gearmod.sheet(row, hd)

    def prefetch_bis(self, char: str, skip=None) -> None:
        """Every level snapshot's advice (_bis_at) sent to the build's worker
        processes (wowstats.workers) at once, inside a build: the build
        thread reads each when its snapshot comes, and works out meanwhile
        what isn't gear advice. Nothing without workers or outside a build."""
        from wowstats import answerdeps, workers

        hold = self._hold()
        if hold is None or workers.size() < 1:
            return
        data, wins, _, gh, _ = self.snapshot_inputs(char)
        sent = hold.setdefault("bis", {})
        roots = sorted(answerdeps.ROOTS)
        weights = self.settings.weights.get(char)
        for level, span in wins.items():
            g = insights.snapshot_gear(span, gh)
            if g is None or (char, level) in sent or (skip is not None and skip(level)):
                continue  # `skip`: a level kept from an earlier build (wowstats.frozen)
            try:
                sheet = self._bis_sheet(g, data)
            except (gearmod.GearError, ValueError, TypeError):
                continue
            fut = workers.submit(workers.bis_at, sheet, level, weights, roots)
            if fut is None:
                return
            sent[(char, level)] = fut

    def _bis_at(self, char: str, level: int, g: dict, data: dict) -> dict | None:
        """The gear advice of that time: the sheet then, at that level. The
        worker's, when the build sent it there (prefetch_bis)."""
        from wowstats import answerdeps, workers

        hold = self._hold()
        ok, got = workers.taken((hold or {}).get("bis", {}).pop((char, level), None))
        if ok:
            answerdeps.replay(got[2])
            return got[1]
        try:
            sheet = self._bis_sheet(g, data)
            a = gearmod.advise(gearmod.reference(), sheet, level=level, weights=self.settings.weights.get(char))
        except (gearmod.GearError, ValueError, TypeError):
            return None
        return workers.bis_part(a)

    def loot(self, char: str) -> dict:
        """What the character looted (Polestar_Recorder's loot records), one
        group per dungeon run and one per level for the rest, newest first.
        Green and better items are the notable ones; the rest are summed per
        item. No creature names, no positions: item, quality, when, where,
        at what level."""
        from wowstats import items as itemsmod

        cf = self.char_filter(char)
        rows = dedupe(self.q(f'{insights.rec(cf)} kind:=loot items:* | fields _time, items, item_names, zone, '
                             "source_id"))
        runs = sorted(dedupe(self.q(f'feed:="wow-dungeon" {cf} | fields _time, left, seconds, name, level, '
                                    "source_id")), key=lambda r: parse_t(r.get("_time")))
        data = self.char(char)
        dings = insights.dings_from(data.get("levels") or [], [])
        cur = (data.get("header") or {}).get("level")
        names = itemsmod.shared()
        wins = []
        for r in runs:
            t0 = parse_t(r.get("_time"))
            t1 = parse_t(r["left"]) if r.get("left") else t0 + timedelta(seconds=num(r.get("seconds")))
            wins.append((t0, t1, r))
        groups: dict[str, dict] = {}
        total = 0
        for r in sorted(rows, key=write_order):  # two loots in one tick: as they were written
            t = parse_t(r.get("_time"))
            run = next((w[2] for w in wins if w[0] <= t <= w[1]), None)
            lvl = insights.level_at(dings, t, cur)
            if run:
                key = "run:" + (run.get("source_id") or run.get("_time") or "")
                g = groups.setdefault(key, {"kind": "dungeon", "name": run.get("name"),
                                            "level": opt_num(run.get("level")), "t": run.get("_time"), "items": {}})
            else:
                key = f"level:{lvl}"
                g = groups.setdefault(key, {"kind": "level", "name": None, "level": lvl, "t": r.get("_time"),
                                            "items": {}})
            try:
                shipped = json.loads(r.get("item_names") or "{}")  # the shipper's names (LibForeverData)
            except ValueError:
                shipped = {}
            for part in str(r.get("items") or "").split(";"):
                iid, _, n = part.partition(":")
                if not iid.isdigit():
                    continue
                total += 1
                it = g["items"].get(iid)
                if it is None:
                    name, quality = names.get(int(iid))
                    name = name or (shipped.get(iid) if isinstance(shipped, dict) else None)
                    it = g["items"][iid] = {"item_id": int(iid), "name": name, "quality": quality, "count": 0,
                                            "t": r.get("_time"), "zone": r.get("zone")}
                it["count"] += int(n) if n.isdigit() else 1
        out = []
        for g in groups.values():
            its = sorted(g["items"].values(), key=lambda i: (-(i["quality"] or 0), i["t"] or ""))
            notable = [i for i in its if (i["quality"] or 0) >= 2]
            out.append({**g, "items": its, "notable": len(notable)})
        out.sort(key=lambda g: parse_t(g["t"]), reverse=True)
        return {"char": char, "groups": out, "total": total,
                "notable": sum(g["notable"] for g in out), "quality_known": names.table != {}}

    def people(self, char: str) -> dict:
        """FULL view only: other players seen (every source's sightings,
        build_players) and the dungeon runs with what the addons saved about
        each group."""
        data = self.char(char)
        runs = insights.dungeon_runs(self.q, self.char_filter(char))
        players = data.get("players") or {}
        return {"char": char, "players": players, "runs": runs, "roster_note": insights.ROSTER_NOTE,
                "sources": insights.GROUP_SOURCES}

    # ------------------------------------------------------------ journal

    def journal(self, char: str) -> dict:
        cf = self.char_filter(char)
        st = self.stream
        rec = f'{st} feed:="wow-recorder" {cf}'
        sub = self.pool.submit
        vl = self.vl
        jobs = {
            # Activity per minute: the session boundaries (stores.split_sessions).
            "minutes": sub(vl, f"{rec} {SESSION_BUCKETS}", ("_time",), SESSION_BUCKET_OPS),
            # The bar's readings, not the shipper's xp_gained: a chunk recovered
            # late left that short (prep.xp_gains, the analysis' own rule).
            "xp": sub(vl, f"{rec} kind:=xp | fields _time, xp, xp_max, source_id, rev"),
            "events": sub(vl, f"{rec} kind:in(session, level, zone, turnin, death, taxi, land) "
                              f"| fields _time, kind, login, level, zone, quest_id, quest_name, seconds, "
                              f"source_id"),
            "dungeons": sub(vl, f'{st} feed:="wow-dungeon" {cf} | fields _time, name, level, seconds, xp, '
                                f"source_id"),
            "players": sub(vl, f'{st} feed:="wow-player" {cf} {storemodels.MET} | fields _time, player, context, '
                               f"source_id"),
            "snaps": sub(vl, f'{st} feed:="wow-character" {cf} -kind:=played | fields _time, money_copper, level, '
                             f"xp, source_id"),
        }
        res = {k: f.result() for k, f in jobs.items()}
        xp = [{"_time": r.get("_time"), "xp": gained} for r, gained in prep.xp_gains(res["xp"])]
        spans = split_sessions(res["minutes"])
        sessions = journal.from_spans(
            spans=spans, xp=xp, events=dedupe(res["events"]),
            dungeons=dedupe(res["dungeons"]), players=storemodels.fold_names(dedupe(res["players"])),
            snaps=dedupe(res["snaps"]), own=char)
        # Before the Recorder's first record (or without it): one entry per
        # logout sheet, the time played from the level splits (estimated).
        levels = self.vl(f'{st} feed:="wow-level" {cf} | fields _time, level, seconds, xp, partial')
        sessions = journal.with_history(sessions, dedupe(res["snaps"]), levels, dedupe(res["dungeons"]))
        # Play the Recorder missed (wowstats.coverage): the session it cuts
        # into says so, or its 0 deaths reads as none.
        gaps = coverage.recorder_gaps(spans, levels)
        journal.mark_gaps(sessions, gaps, spans)
        quests = [q for s in sessions for q in s["quests"]]
        missing = {q["quest_id"] for q in quests if not q.get("name") and not forever.quest(q.get("quest_id"))}
        forever.name_quests(quests, self.quest_titles(cf, missing))
        return {"char": char, "sessions": sessions, "gap_s": journal.GAP_S, "recorder_gaps": gaps}

    def quest_titles(self, cf: str, ids) -> dict[int, str]:
        """The Recorder's own quest titles (`text` records: the quest's page
        as the game showed it), for quests forever-db doesn't have."""
        ids = sorted({int(i) for i in ids if isinstance(i, int)})
        if not ids:
            return {}
        rows = self.vl(f'{self.stream} feed:="wow-recorder" {cf} kind:=text quest_id:in({",".join(map(str, ids))}) '
                       f"title:* | stats by (quest_id) max(title) as title", ("quest_id",), {"title": "first"})
        return {n: r["title"] for r in rows if (n := opt_num(r.get("quest_id"))) is not None and r.get("title")}

    # ------------------------------------------------------------ prices

    def prices(self) -> dict:
        """The player's own Auctionator scans (wow-prices): the latest price per
        item and its daily lows over the last price_days."""
        rows = self.price_rows()
        if self.settings.price_days < ahsource.WINDOW_DAYS:  # the shared read went further back
            since = (datetime.now(UTC) - timedelta(days=self.settings.price_days)).timestamp()
            rows = [r for r in rows if parse_t(r.get("t")).timestamp() >= since]
        # Daily lows over the last price_days: a scan day drops out then.
        for r in rows:
            timebounds.window_edge(parse_t(r.get("t")).timestamp() + self.settings.price_days * 86400)
        return build_prices(rows)

    # ------------------------------------------------------------ market (Battle.net API)

    def market(self) -> dict:
        """WoW Forever has no token and no realms (Battle.net API): the token
        is Retail's (game="retail") and wow_realm_up is one series per
        ruleset. No auction house: the project reads no Auction House API
        (prices are the player's own Auctionator scans, prices())."""
        if not self.store.vm_url:
            return {"token": None, "realms": [], "configured": False, "reason": "no-exporter"}
        now = datetime.now(UTC)
        sub = self.pool.submit
        s = self.store
        jobs = {
            "token": sub(s.vm_range, 'wow_token_price_gold{game="retail"}', now - timedelta(days=7), now, "1h"),
            "realm": sub(s.vm_query, "last_over_time(wow_realm_up[15m])"),
            "realm_day": sub(s.vm_query, "min_over_time(wow_realm_up[24h])"),
        }
        res = {k: f.result() for k, f in jobs.items()}
        return build_market(res)

    # ------------------------------------------------------------ debug

    def logsql(self, query: str, limit: int = 200) -> list[dict]:
        """A LogsQL query after the events filter, for the full view's debug box.
        Not a boundary: `or *` widens it to the whole store it reads. The
        tenant (AccountID, stores.tenant_headers) is what keeps a person to
        their own events (security review info 6)."""
        q = query.strip()
        if not q or len(q) > 2000:
            raise ValueError("a LogsQL query of at most 2000 characters")
        from wowstats.eventstore import Unanswerable

        try:
            return self.store.vl_raw(self.store.vl_url, f"{self.stream} {q} | limit {int(limit)}",
                                     HISTORY_START, datetime.now(UTC), limit)
        except Unanswerable as e:  # the SQLite store: say what it can't answer, it's the asker's query
            raise ValueError(str(e)) from None


# ---------------------------------------------------------------- builders


def build_levels(rows: list[dict]) -> list[dict]:
    """The level splits as the MCP's level tools list them (stores.pick_splits
    picks one per level): the facts (which level, partial, when). Its
    numbers are the semantic layer's alone (wowstats.analysis.pages.apply_rows)."""
    return [{"level": lvl, "seconds": None, "xp": None, "quests": None, "kills": None,
             "partial": truthy(r.get("partial")), "at": r.get("_time"), "xp_per_hour": None}
            for lvl, r in sorted(pick_splits(rows).items())]


def gear_args(gi: dict) -> dict:
    """advise()'s keyword arguments from Views.gear_inputs (the sheet apart)."""
    return ({k: gi[k] for k in ("level", "zone", "done", "weights", "held", "market")}
            | {"pvp": bool(gi.get("pvp")), "log": gi.get("log"), "route": gi.get("route"),
               "fights": gi.get("fights"), "writ_turnins": gi.get("writ_turnins")})


def with_rested_estimate(header: dict, panel: dict | None) -> dict:
    """The header with the planner's rested XP (`rested_estimate_xp`, an
    estimate from the last reading and the logged-out time) when no record
    says what is banked now; the reading itself is never replaced."""
    est = (panel or {}).get("rested_estimate_xp")
    if header.get("rested_state") == "unread" and est:
        return {**header, "rested_estimate_xp": est, "rested_basis": (panel or {}).get("rested_basis")}
    return header


def build_header(char: str, levels: list[dict], res: dict, gear: dict | None = None,
                 layer: dict | None = None) -> dict:
    """The hero line. `layer`: the semantic layer's numbers for it
    (wowstats.analysis.pages.header), used as they are: the only way the
    pace, the averages and the counts are computed."""
    snap, xp = pick_sheet(res["snap"]), newest(res["xp"])
    # The newest of the account snapshot and the recorder wins for each value.
    top = snap if parse_t(snap.get("_time")) >= parse_t(xp.get("_time")) else xp
    # The recorder's xp records name no level: without a snapshot, the
    # level is the newest ding's, else one past the newest finished split.
    ding = newest(res.get("dings") or [])
    done_split = max((lv["level"] for lv in levels if not lv["partial"]), default=None)
    level = (opt_num(top.get("level")) or opt_num(snap.get("level")) or opt_num(xp.get("level"))
             or opt_num(ding.get("level")) or (done_split + 1 if done_split else None))
    gear = gear or {}
    # Rested XP is only in the Recorder's xp records: shown while that record
    # is for the current level (a ding or a newer snapshot makes it stale).
    read_now = xp.get("kind") == "xp" and opt_num(xp.get("level")) in (None, level)
    rested = opt_num(xp.get("rested_xp")) if read_now else None
    # What the reading says: "read" (a value), "none" (a current record
    # without one: the Recorder leaves out a 0), "unread" (no record for this
    # level: a ding or nothing since, so nobody knows). The level the last
    # record was for, when the page says "not read since level 40".
    rested_state = None if not read_now else ("read" if rested else "none")
    rested_state = rested_state or "unread"
    rested_seen = opt_num(xp.get("level")) if xp.get("kind") == "xp" else None
    if top is xp and xp.get("kind") == "level":
        cur_xp, xp_max = 0, None
    else:
        cur_xp, xp_max = opt_num(top.get("xp")), opt_num(top.get("xp_max"))
    if xp_max is None:
        xp_max = opt_num(snap.get("xp_max")) if opt_num(snap.get("level")) == level else None
    capped = level >= classguide.MAX_LEVEL if level is not None else None
    if capped:
        # A saved XP-bar denominator at the cap is not an attainable next level.
        xp_max = rested = rested_state = rested_seen = None
    layer = layer or {}
    xph = layer.get("xp_per_hour")
    avg_s, avg_n = layer.get("avg_level_s"), layer.get("avg_levels") or 0
    splits_s = layer.get("splits_played_s")
    # The level in play has no split yet: its time so far is the layer's
    # in_level_s (its Recorder sessions since the ding), the MCP's own.
    current_s = layer.get("in_level_s")
    # Polestar writes a split when a level ends, so the level being played has
    # none yet; `partial` means the recording started partway into that level.
    current = next((lv for lv in levels if lv["level"] == level), None)
    eta = int((xp_max - cur_xp) / xph * 3600) if (xph and xp_max and cur_xp is not None and xp_max > cur_xp) else None
    cls = snap.get("class") or gear.get("class")
    return {
        "char": char,
        # Forever names are "First Surname": the folder form is First-Surname.
        "name": char.split("-", 1)[0],
        "full_name": char.replace("-", " "),
        "race": snap.get("race") or gear.get("race"),
        "class": cls.title() if isinstance(cls, str) else None,
        "faction": snap.get("faction") or gear.get("faction"),
        # Battle.net's (Views.bnet_profile sets them): unknown until then.
        "guild": None,
        "guild_known": False,
        "spec": gear.get("spec"),
        # Full view only (redact.HEADER leaves it out); for the 3D model.
        "sex": None,
        # Which addons know this character: the page says what fills the
        # sections that stay empty (a character Polestar doesn't track).
        "sources": [x for x in str(snap.get("source") or "").split(",") if x],
        "polestar": bool(levels) or (bool(snap) and not snap.get("source")),
        "rested_xp": rested,
        "rested_state": rested_state,
        "rested_seen_level": rested_seen if rested_state == "unread" else None,
        "resting": truthy(snap.get("resting")) if top is snap and snap.get("resting") is not None else None,
        "level": level,
        "at_level_cap": capped,
        "xp": cur_xp,
        "xp_max": xp_max,
        # Gold comes from the account snapshot (PolestarDB.alts.chars, saved at
        # logout): the Recorder's money fields are quest rewards, not the purse.
        "money_copper": opt_num(snap.get("money_copper")),
        # The money's own time: from an older sheet when the newest has none
        # (stores.newest_with), never the newer sheet's (review 6).
        "money_at": (snap.get("part_at") or {}).get("money_copper"),
        "zone": top.get("zone") or snap.get("zone"),
        "seen": max(snap.get("_time") or "", xp.get("_time") or "", key=lambda s: parse_t(s)) or None,
        "time_in_level_s": current["seconds"] if current else current_s,
        # Played since tracking began: the splits, plus the level in play.
        "played_s": ((splits_s or 0) + (0 if current else current_s or 0)) if levels else None,
        # The first tracked level started before tracking did: its split (and
        # so played_s) misses the part before.
        "first_partial": bool(levels and levels[0]["partial"]),
        "first_level": levels[0]["level"] if levels else None,
        "avg_level_s": avg_s,
        "avg_levels": avg_n,
        # XP per hour of leveling, flights in (wowstats.analysis.pages.pace);
        # pace_level: a level's leveling and played time over those levels,
        # the Pace tile's (one pace with Next level's).
        "xp_per_hour": xph,
        "pace_level": layer.get("pace_level"),
        "eta_s": eta,
        # The kills and quests, each with its population (pages.climb): the
        # completed levels (Polestar's splits) and the current level so far,
        # never one bare total a reader could take for the other (external
        # review, 2026-11-22).
        "counts": layer.get("counts"),
    }


# A first /played snapshot has no earlier one to bound its session: assume
# the session started at most this long before the save.
PLAYED_SESSION_S = 12 * 3600


def played_total(snaps: list[dict], levels: list[dict], header: dict) -> dict:
    """Total played since level 1, from Altoholic's /played (DataStore saves
    `played` and `playedThisLevel` as the game answered at the last login or
    /reload). played - playedThisLevel is /played when that level began, a
    fixed point: add the splits of that level and the ones after, plus the
    level in play, and the total is current. The level is the one saved
    with it, which is the level of the answer only if no ding came between
    the login and the save: a snapshot with a ding since the one before it
    is skipped. No usable snapshot: {} (the page keeps "played since
    tracking began")."""
    rows = sorted((r for r in snaps if opt_num(r.get("played_total_s"))), key=lambda r: parse_t(r.get("_time")),
                  reverse=True)
    if not rows:
        return {}
    level = header.get("level")
    # A total below what the Recorder and Polestar already prove (the level
    # splits plus the level in play) is a fresh or broken save: never shown,
    # so it can't pull the climb back (owner, 2026-11-18).
    proven = sum(lv["seconds"] or 0 for lv in levels) + (header.get("time_in_level_s") or 0)
    if not levels:  # no Polestar splits to carry it forward: the answer as saved, if it is this level's
        for r in rows:
            lvl, total = opt_num(r.get("level")), opt_num(r.get("played_total_s"))
            if level is not None and lvl is not None and lvl != level:
                continue
            if total < proven:
                continue
            return {"played_total_s": int(total), "played_total_from": "altoholic",
                    "played_total_at": r.get("_time")}
        return {}
    dings = [parse_t(lv["at"]).timestamp() for lv in levels if lv.get("at")]
    by_level = {lv["level"]: lv for lv in levels}
    first = levels[0]["level"] if levels else None
    for i, r in enumerate(rows):
        lvl, total, in_level = opt_num(r.get("level")), opt_num(r.get("played_total_s")), opt_num(
            r.get("played_level_s"))
        if lvl is None or in_level is None or level is None or lvl > level:
            continue
        t = parse_t(r.get("_time")).timestamp()
        start = parse_t(rows[i + 1].get("_time")).timestamp() if i + 1 < len(rows) else t - PLAYED_SESSION_S
        if any(start < d <= t for d in dings):
            continue  # a ding in that session: the answer may be from the level before
        # Every level from lvl on must be tracked in full, or the sum misses time.
        if lvl != level and (first is None or lvl < first or (lvl in by_level and by_level[lvl]["partial"])):
            continue
        after = sum(lv["seconds"] for lv in levels if lv["level"] >= lvl)
        if level not in by_level:
            after += header.get("time_in_level_s") or 0
        if total - in_level + after < proven:
            continue
        return {"played_total_s": int(total - in_level + after), "played_total_from": "altoholic",
                "played_total_at": r.get("_time")}
    return {}


def build_gear(row: dict) -> dict | None:
    """The newest wow-gear event (the shipper's character sheet). Its lists
    arrive as JSON strings (VictoriaLogs stores arrays that way)."""
    if not row:
        return None

    def clean(r: dict, nums: tuple, texts: tuple) -> dict:
        return {**{k: opt_num(r.get(k)) for k in nums}, **{k: r.get(k) for k in texts}}

    nums = ("slot", "item_id", "quality", "item_level", "req_level", "enchant_id")
    items = [{**clean(i, nums, ("slot_name", "name")),
              **({"bonus_ids": i["bonus_ids"]} if isinstance(i.get("bonus_ids"), list) else {})}
             for i in jlist(row.get("items")) if isinstance(i, dict)]
    # The enchant from the item's link (shipper 0.2.2 on): 0 none, a number
    # the enchant, absent (an older shipper) unknown. Named from Forever's
    # SpellItemEnchantment (wowstats.itemcard).
    from wowstats import itemcard

    for i in items:
        i["enchant"] = itemcard.shared().enchant(i["enchant_id"]) if i.get("enchant_id") else None
    fill_item_levels(items)
    mark_two_hander(items)
    # The rank, and the cap DataStore_Crafts read in game (`cap`, `cap_at`);
    # preserve an older shipper's dated cap for reconciliation in profcaps.
    profs = [{**clean(p, ("skill_id", "rank"), ("name",)),
              **{k: opt_num(p[k]) for k in ("cap", "cap_at", "max_rank") if p.get(k) is not None},
              **({"max_rank_at": p["max_rank_at"]} if p.get("max_rank_at") else {})}
             for p in jlist(row.get("professions")) if isinstance(p, dict)]
    wanted = [clean(w, ("item_id", "item_level", "req_level", "level"), ("slot_name", "name"))
              for w in jlist(row.get("wanted")) if isinstance(w, dict)]
    from wowstats import crafting

    known = crafting.who_from({"recipes": jlist(row.get("recipes"))}, None, None).known.get(333)
    ammo = opt_num(row.get("ammo_item_id"))
    return {"at": row.get("_time"), "items": sorted(items, key=lambda i: i["slot"] or 0),
            **({"known_enchants": sorted(known)} if known is not None else {}),
            **({"ammo_item_id": ammo} if isinstance(ammo, int) and ammo > 0 else {}),
            "item_level": average_item_level(items), "professions": profs, "wanted": wanted,
            "spec": row.get("spec") or None,
            "class": row.get("class") or None, "race": row.get("race") or None,
            "faction": row.get("faction") or None,
            # The slots where the addons' newest worn items differ (gear.pick_sheet:
            # Syndicator's, Altoholic's, ForeverDB's), each with both items. The
            # page's items_from stays Battle.net's alone (battlenet_gear).
            "items_differ": [{"slot": d["slot"], "slot_name": d["slot_name"],
                              "values": [{"source": v["source"], "name": v["name"], "item_id": v["item_id"],
                                          "item": forever.item_name(v["item_id"]) if v["item_id"] else None}
                                         for v in d["values"]]} for d in row.get("items_differ") or []]}


# Shirt and tabard: cosmetic, left out of the average (the shipper's
# NO_ITEM_LEVEL, Blizzard's sheet).
NO_ITEM_LEVEL = (4, 19)


def fill_item_levels(items: list[dict]) -> None:
    """Each item's level and required level from the item tables where the
    sheet has none. The shipper reads them from an addon's data file, whose
    layout can change under it (Polestar 0.5.0.2's chunked tables left every
    upload of 15 Dec without them); the server's own tables always have them."""
    ref = gearmod.reference()
    for i in items:
        if i.get("item_id") and (i.get("item_level") is None or i.get("req_level") is None):
            info = ref.item(int(i["item_id"])) or {}
            if i.get("item_level") is None:
                i["item_level"] = info.get("ilvl")
            if i.get("req_level") is None:
                i["req_level"] = info.get("req") or None


def mark_two_hander(items: list[dict]) -> None:
    """`two_hand` on a main hand that is a two-hander (inventory type 17 in
    the server's own item tables): the page draws the off hand as held by it,
    as the game's character pane does. The page used to ask the item's
    tooltip card for it, and a card the catalog didn't have yet (its tables
    still downloading) left an "Empty" off hand under a staff."""
    ref = gearmod.reference()
    for i in items:
        if i.get("slot") == 16 and i.get("item_id") and (ref.item(int(i["item_id"])) or {}).get("inv") == 17:
            i["two_hand"] = True


def average_item_level(items: list[dict]) -> float | None:
    """The sheet's item level: the mean of the worn items' levels, shirt and
    tabard left out, from the items the page shows (never a figure sent
    beside them, which can lag or lack them)."""
    rated = [i["item_level"] for i in items if i.get("slot") not in NO_ITEM_LEVEL and i.get("item_level")]
    return round(sum(rated) / len(rated), 1) if rated else None


# What the page takes from Battle.net only when the addons sent nothing for
# it; the addon's value wins (owner, 2026-11-20). Gear is with_battlenet_items.
BNET_FILLS = ("class", "race", "faction", "level")


def fill_from_battlenet(header: dict, prof: dict) -> None:
    """Battle.net's profile into the hero line: sex and guild always (no
    addon has them), class, race, faction and level only where the addons
    sent none (`from_battlenet` lists which). `prof` is {} without one read
    in the last 30 days: those stay unknown."""
    header.update(sex=prof.get("sex"), guild=prof.get("guild"), guild_known=bool(prof.get("guild_known")))
    used = []
    for k in BNET_FILLS:
        if header.get(k) in (None, "") and prof.get(k):
            header[k] = prof[k].title() if k == "class" else prof[k]
            used.append(k)
    if used:  # absent when the addons sent everything
        header["from_battlenet"] = used
        header["battlenet_read"] = prof.get("refreshed")


def with_battlenet_items(gear: dict | None, worn: dict, exporter_on: bool) -> dict | None:
    """The page's gear when the shipper sent no equipped item: Battle.net's
    (items_from "battle.net"), else what fills it and when (items_note),
    never an empty paperdoll that says nothing."""
    items = gearmod.battlenet_items(worn)
    if not items and gear is None and not exporter_on:
        return None  # the page's own empty panel says which addon fills it
    gear = gear or {"at": None, "items": [], "item_level": None, "professions": [], "wanted": [], "spec": None,
                    "class": None, "race": None, "faction": None}
    if items:
        mark_two_hander(items)
        return {**gear, "items": items, "item_level": average_item_level(items), "items_from": "battle.net",
                "items_note": "Gear from Battle.net, read every 2 hours. Altoholic shows it right away: turn it "
                              "on in AddOns, log in, then /reload."}
    when = ("Battle.net's copy comes within about 10 minutes of a character's first upload, and within 2 "
            "hours after that. " if exporter_on else "")
    return {**gear,
            "items_note": f"No equipped items saved yet. {when}Altoholic shows them right away: turn it on in "
                          "AddOns, log in, then /reload."}


# The armory's item level: every slot but the shirt and tabard, an empty
# one counting 0, a two-hander counted again for the off hand (Blizzard's
# own rule; Battle.net's figure wins when the exporter has it). The ranged
# slot counts: Classic's sheet has it.
ARMORY_SLOTS = (1, 2, 3, 15, 5, 9, 10, 6, 7, 8, 11, 12, 13, 14, 16, 17, 18)


def armory_item_level(items: list[dict]) -> float | None:
    by = {i.get("slot"): i for i in items or [] if i.get("item_id")}
    if not by:
        return None
    from wowstats import itemcard

    main = by.get(16)
    if main and 17 not in by and (itemcard.shared().card(main["item_id"]) or {}).get("s") == "Two-Hand":
        by[17] = main
    return sum(int(by[s].get("item_level") or 0) for s in ARMORY_SLOTS if s in by) / len(ARMORY_SLOTS)


def add_armory(gear: dict, armory: dict) -> None:
    """The armory's item level. gear.render (the picture: our own still of
    the 3D model, wowstats.armory) is filled where it exists: by the
    publisher in a bundle, by the live view when it reads the static site."""
    bnet = armory.get("item_level")
    mine = armory_item_level(gear.get("items") or [])
    gear["armory_item_level"] = int(bnet) if bnet is not None else (int(mine) if mine is not None else None)
    gear["armory_item_level_source"] = "battle.net" if bnet is not None else "computed" if mine is not None else None
    gear["render"] = None


def build_climb(levels: list[dict], dings: list[dict]) -> list[dict]:
    """Level over calendar time: one point per ding (the split's own time,
    or the recorder's level record when the split is missing)."""
    pts: dict[int, str] = {}
    for lv in levels:
        # A partial split still ends on a real ding: only its played time is short.
        if lv["at"]:
            pts[lv["level"] + 1] = lv["at"]
    for d in dedupe(dings):
        lvl = opt_num(d.get("level"))
        if lvl is not None and lvl not in pts:
            pts[lvl] = d.get("_time")
    return [{"level": k, "t": pts[k]} for k in sorted(pts)]


def build_steps(rows: list[dict], ref=None, step_s: dict | None = None) -> dict:
    """Guide steps from Polestar_Recorder. A `step` record is written when
    the guide moves to a step. The time on a step is the semantic layer's
    (`step_s`: step_active_s by "guide#step", pages._compute), the planner's
    and guide_steps' clock; without the layer, none (never the shipper's
    duration_s, a second clock). `reason` says why: auto (a step completed), next/back (clicked),
    done, or pick: the player picked or switched guide, which isn't a step
    done (its step index is often empty) and is listed apart. Walked in
    the order the records were written (stores.write_order): the guide
    moves two steps in one tick often enough, and read the other way round
    the first of them counted as passed over."""
    rows.sort(key=write_order)
    agg: dict[tuple, dict] = {}
    skipped, picks = [], []
    last: dict[str, tuple] = {}
    total = 0
    for r in rows:
        guide = r.get("guide") or "guide"
        step = r.get("step")
        s = opt_num(step)
        if r.get("kind") == "skip":
            if isinstance(s, int):
                skipped.append({"guide": guide, "steps": [s], "t": r.get("_time"), "zone": r.get("zone"),
                                "how": "skipped"})
            continue
        if r.get("reason") == "pick":
            picks.append({"guide": guide, "title": insights.guide_title(guide, ref), "step": s, "t": r.get("_time")})
            if isinstance(s, int):
                last[guide] = (s, r.get("_time"))  # jumps count from where the pick landed
            continue
        if not isinstance(s, int):
            continue  # a guide finished or emptied: no step to time
        total += 1
        k = (guide, s)
        a = agg.setdefault(k, {"guide": guide, "step": s, "secs": 0, "n": 0, "zone": r.get("zone"),
                               "title": ref.step_title(guide, s) if ref is not None and getattr(
                                   ref, "available", False) else None,
                               "guide_title": insights.guide_title(guide, ref)})
        a["n"] += 1
        prev = last.get(guide)
        # A jump forward by more than one step: the ones in between were
        # never reached (clicked past, or done out of order).
        if prev and prev[0] + 1 < s <= prev[0] + 25:
            skipped.append({"guide": guide, "steps": list(range(prev[0] + 1, s)), "t": r.get("_time"),
                            "zone": r.get("zone"), "how": "jumped"})
        last[guide] = (s, r.get("_time"))
    for a in agg.values():
        a["secs"] = int((step_s or {}).get(f"{a['guide']}#{a['step']}") or 0)
    for sk in skipped:
        sk["guide_title"] = insights.guide_title(sk["guide"], ref)
    slow = sorted(agg.values(), key=lambda a: -a["secs"])[:12]
    secs = sorted(a["secs"] for a in agg.values() if a["secs"] > 0)
    median = secs[len(secs) // 2] if secs else None
    # The counts over every skip and jump: the list itself is cut to the last 30.
    return {"slowest": slow, "skipped": skipped[-30:][::-1], "skipped_total": sum(len(s["steps"]) for s in skipped),
            "clicked_total": sum(len(s["steps"]) for s in skipped if s["how"] == "skipped"),
            "jumped_total": sum(len(s["steps"]) for s in skipped if s["how"] == "jumped"),
            "total": total, "median_s": median, "picks": picks[-12:][::-1], "picks_total": len(picks),
            "guides": sorted({a["guide"] for a in agg.values()})}


def build_dungeons(rows: list[dict]) -> list[dict]:
    """The dungeon runs' facts (name, level, when), newest first; each run's
    time, XP and XP an hour are the semantic layer's (pages.apply_rows)."""
    out = [{"name": r.get("name") or f"Dungeon {r.get('dungeon_id', '?')}", "level": opt_num(r.get("level")),
            "seconds": None, "xp": None, "t": r.get("_time"), "xp_per_hour": None} for r in rows]
    out.sort(key=lambda d: parse_t(d["t"]), reverse=True)
    return out


def build_deaths(rows: list[dict]) -> dict:
    """The newest deaths (facts: when, where, at what level); the counts are
    the semantic layer's (pages.apply_deaths). Sorts `rows` newest first."""
    rows.sort(key=lambda r: parse_t(r.get("_time")), reverse=True)
    return {"total": None,
            "recent": [{"t": r.get("_time"), "zone": r.get("zone"), "level": opt_num(r.get("level"))}
                       for r in rows[:15]],
            "by_zone": [], "by_level": {}}


def deaths_per_level(by_level: dict, climb: list[dict], spans: list[tuple], gaps: list[dict]) -> dict | None:
    """The Deaths section's "Per level": deaths over levels, both read over
    the same levels, the ones the Recorder saw whole. A level counts when
    the ding into it and the ding out of it are both known (`climb`: the
    splits' and the Recorder's dings), the Recorder's first record (`spans`,
    unix seconds) is at or before the ding into it, and the Recorder missed
    none of it (`gaps`, coverage.recorder_gaps: Polestar's split longer than
    what the Recorder saw). The level in play, the levels before the Recorder
    and a level with a gap leave both sides. {value, deaths, n, levels} or
    None when no level qualifies (never 0).

    Review 6: the page divided every Recorder death by Polestar's level
    count, so a Recorder switched on late read 3 deaths / 12 levels = 0.25
    for a character that died once in the one level it saw whole."""
    if not spans:
        return None
    first = spans[0][0]
    ding = {int(c["level"]): parse_t(c["t"]).timestamp() for c in climb if c.get("t") and c.get("level") is not None}
    missed = {int(g["level"]) for g in gaps or [] if g.get("level") is not None}
    levels = [lv for lv in sorted(ding) if lv + 1 in ding and ding[lv] >= first and lv not in missed]
    if not levels:
        return None
    n = sum(int((by_level or {}).get(str(lv), 0)) for lv in levels)
    return {"value": round(n / len(levels), 2), "deaths": n, "n": len(levels), "levels": levels}


def build_players(char: str, summary: list[dict], days: list[dict]) -> dict:
    """The People tab's players: the `players` store model's metrics per
    player (wowstats.storemodels.players), the regulars first: everyone a
    source named, a day counted whichever source saw them. `days`: the
    store's rows by char, player, context, source and day. `recurring`: the
    30 seen on the most days; `recurring_total`: how many there are;
    `sources`: what named them, what each can see and what isn't counted
    (storemodels.player_sources)."""
    def keep(p):
        return norm_char(p) != char

    days, cut = storemodels.cut_rows(days, char)
    per = storemodels.players(days, summary, keep)
    out = []
    for p, d in per.items():
        out.append({"player": p, "days": d["days"], "day_list": d["day_list"], "group_days": d["group_days"],
                    "grouped": d["grouped"], "sightings": d["sightings"], "contexts": d["contexts"],
                    "last_seen": d["last_seen"], "level": opt_num(d["level"]),
                    "class": (jlist(d["classes"]) or [None])[0], "race": (jlist(d["races"]) or [None])[0],
                    "zones": jlist(d["zones"])})
    # Ties as the players tool breaks them (the one seen last, then by name):
    # the store's stats rows come in no set order, and only 30 are shown.
    out.sort(key=lambda r: r["player"])
    out.sort(key=lambda r: parse_t(r["last_seen"]), reverse=True)
    out.sort(key=lambda r: (-r["days"], -r["grouped"], -r["sightings"]))
    # Seen on two days. Not "grouped twice" by sightings: the combat log names a groupmate every 10 minutes
    # and ForeverDB_Helper once a day, so one group is several sightings; two groups are two days or can't be told.
    recurring = [r for r in out if r["days"] >= 2]
    last_day = max((day for d in per.values() for day in d["day_list"] if day), default=None)
    return {"recurring": recurring[:30], "recurring_total": len(recurring), "total": len(out),
            "once": len(out) - len(recurring), "last_day": last_day,
            "sources": storemodels.player_sources(days, keep, cut)}


def build_flights(rows: list[dict]) -> dict:
    """The flights from the stored taxi and land records (stores.taxi_time):
    a flight still in the air, or whose land record isn't stored, has no time."""
    flights = [{"t": f.get("_time"), "from_zone": f.get("zone"), "to_zone": (f["land"] or {}).get("zone"),
                "secs": None if f["secs"] is None else int(f["secs"])} for f in taxi_time(rows)]
    total = sum(f["secs"] or 0 for f in flights)
    return {"count": len(flights), "total_s": total, "recent": flights[::-1][:15],
            "longest": max(flights, key=lambda f: f["secs"] or 0) if flights else None}


def build_prices(rows: list[dict]) -> dict:
    items: dict[tuple, dict] = {}
    days: set[str] = set()
    for r in rows:
        key, day = r.get("item_key"), r.get("scan_day")
        lo = opt_num(r.get("lo"))
        if not key or not day or lo is None:
            continue
        days.add(day)
        it = items.setdefault((r.get("ruleset") or "", key), {
            "item_key": key, "item_id": opt_num(r.get("item_id")), "name": r.get("name") or None,
            "ruleset": r.get("ruleset") or None, "series": []})
        if r.get("name") and not it["name"]:
            it["name"] = r["name"]
        # One point a day: a ruleset's houses (its faction's and the
        # neutral one) are one ruleset here, the lowest of them.
        pt = next((p for p in it["series"] if p["day"] == day), None)
        if pt is None:
            it["series"].append({"day": day, "lo": lo, "hi": opt_num(r.get("hi")), "available": opt_num(r.get("av"))})
        else:
            pt["lo"] = min(pt["lo"], lo)
            pt["hi"] = max((v for v in (pt["hi"], opt_num(r.get("hi"))) if v is not None), default=None)
            pt["available"] = max((v for v in (pt["available"], opt_num(r.get("av"))) if v is not None), default=None)
    out = []
    for it in items.values():
        it["name"] = it["name"] or pricehistory.catalog_name(it["item_key"], it["item_id"])
        it["series"].sort(key=lambda p: p["day"])
        last = it["series"][-1]
        prev = it["series"][-2] if len(it["series"]) > 1 else None
        lows = [p["lo"] for p in it["series"]]
        out.append({**it, "price": last["lo"], "day": last["day"], "available": last["available"],
                    "change": (last["lo"] - prev["lo"]) if prev else None, "min": min(lows), "max": max(lows),
                    "scans": len(it["series"])})
    out.sort(key=lambda i: ((i["name"] or "~").lower(), i["item_key"]))
    return {"items": out[:3000], "total": len(out), "scan_days": sorted(days),
            "last_scan": max(days) if days else None}


def build_market(res: dict) -> dict:
    def key(metric: dict) -> str:
        return json.dumps({k: v for k, v in metric.items() if k != "__name__"}, sort_keys=True)

    token = None
    if res["token"]:
        s = res["token"][0]
        series = [[int(t), float(v)] for t, v in s.get("values", [])]
        if series:
            token = {"label": "Retail token", "gold": series[-1][1], "series": series,
                     "change_7d": series[-1][1] - series[0][1], "at": series[-1][0]}
    day_min = {key(r["metric"]): float(r["value"][1]) for r in res["realm_day"]}
    realms = [{"name": r["metric"].get("realm") or f"ruleset {r['metric'].get('ruleset_id', '?')}",
               "up": float(r["value"][1]) >= 1, "dipped_24h": day_min.get(key(r["metric"]), 1) < 1}
              for r in res["realm"]]
    configured = bool(token or realms)
    return {"token": token, "realms": sorted(realms, key=lambda r: r["name"]), "configured": configured,
            "reason": None if configured else "no-data"}


__all__ = ["SourceError", "Settings", "Views", "norm_char"]
