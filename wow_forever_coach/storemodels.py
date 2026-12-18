"""The tools' and pages' reads of the store models (semantic.yaml
`store_models`): other players, the player's price scans, the talent changes
and the groups in a dungeon run, which live in the store rather than the
analysis' prep (owner, 2026-11-22: "use the semantic model all the time").

Each function takes the rows its caller fetched from the store for one answer
(the fetch, its filters and its time range stay the caller's), shapes them
into the model's relation and asks wow_forever_coach.analysis.semantic.read: every
sum, count, latest, low and change is that model's metric, its contract
included. Nothing is kept: the relation lives for the call (read).
"""

from __future__ import annotations

import json
from datetime import UTC

from wow_forever_coach import fightmix, names
from wow_forever_coach.analysis import semantic
from wow_forever_coach.stores import SESSION_GAP_S, num, opt_num, parse_t

GROUPED = ("grouped", "dungeon")
# Everyone a source named, as the People list reads wow-player: one person is
# one row whatever the source, and a day counts whoever saw them. Until
# 2026-11-30 the list dropped the combat log's sightings (MET), which left
# Polestar's version probe (a player once a week, PLAYER_SOURCES) and the
# helper's groupmates: 381 names on the owner's data and nobody on two days,
# with the same faces fighting beside him day after day in the log.
NAMED = "player:*"
# The people met, as a session's list asks for them (the journal's "Players
# around", the sessions tool's groupmates): a name the combat log saw nearby
# (context "combat") is someone in a fight, hundreds a session in a busy
# zone. A shipper up to 0.13.5 filed those under the first name alone; once
# those rows were read as the character's (names.first_name_aliases, sam-dumont/wow-mcp#393)
# the newest session went from 8 names to 130 (2026-11-29).
# The combat log's groupmates (context "grouped") are met and stay.
MET = 'player:* -context:="combat"'
# Two addons saving at one logout land seconds apart: a snapshot's change
# seen within one session gap of another addon's newest read is that same
# save (as wow_forever_coach.analysis.state counts a source's changes_since).
SAME_SAVE_S = SESSION_GAP_S
# What names other players (wow-player `source`), the one that sees a person
# day after day first: (how the answers call it, what it can see).
PLAYER_SOURCES = {
    "combatlog": ("the combat log", "everyone fighting or casting near the character while combat logging is on, "
                                    "once per player per 10 minutes"),
    "foreverdb-helper": ("ForeverDB_Helper's journal", "groupmates only, once a day each"),
    "polestar-probe": ("Polestar's version probe", "a player targeted or moused over out of combat and outside a "
                                                   "group, once a week each and 10 a session at most"),
}


def fold_names(rows: list[dict]) -> list[dict]:
    """wow-player rows with a bare name read as the one player whose name
    starts with it and a realm (names.first_name_aliases): an older shipper
    cut the realm off, and the same person counted twice."""
    alias = names.first_name_aliases(r.get("player") for r in rows)
    return [{**r, "player": alias.get(r.get("player"), r.get("player"))} if r.get("player") in alias else r
            for r in rows]


def _read(model: str, rows: list[dict], q: dict) -> list[dict]:
    return semantic.read(model, rows, q)["rows"]


def _reads(model: str, rows: list[dict], *qs: dict) -> list[list[dict]]:
    """_read of each question over one relation, loaded once."""
    return [a["rows"] for a in semantic.read_many(model, rows, list(qs))]


def _text(v) -> str | None:
    """A list as the relation keeps it (JSON text); a JSON string as is."""
    if v is None or isinstance(v, str):
        return v
    return json.dumps(v)


# ---------------------------------------------------------------- players


def first_key(char: str) -> str | None:
    """The key a shipper up to 0.13.5 filed the combat log's rows under: the
    character's first name alone (names.first_name_aliases). None for a
    character without a surname."""
    c = char.strip().replace(" ", "-")
    return c.split("-")[0] if "-" in c else None


def cut_rows(days: list[dict], char: str) -> tuple[list[dict], list[dict]]:
    """`days` (the store's rows by char, player, context, source and day) as
    (the rows filed under the character's own key, the rows under its first
    name alone that nothing replaces). The second are the combat log's
    sightings from a shipper up to 0.13.5, which cut every name at its first
    hyphen: the first name is left, and on Forever a first name is shared
    (the owner's log, 28 to 30 Nov 2026: of 37 such names with one surnamed
    namesake in the store, 11 were somebody else, and they made 11 of 30
    "regulars"). They are nobody's day: counted apart (uncounted), never
    folded into a namesake. A newer shipper reads those logs again by itself
    and sends the sightings with whole names under the character's own key
    (its PLAYER_READER): a cut row is replaced, and in neither list, once
    the log named a player of that first name on that day there."""
    own, first = char.strip().replace(" ", "-"), first_key(char)
    mine, cut = [], []
    for r in days:
        c = (r.get("char") or own).strip().replace(" ", "-")
        (cut if first and c == first and c != own else mine).append(r)
    whole = {((r.get("player") or "").split("-")[0], (r.get("_time") or "")[:10]) for r in mine
             if r.get("source") == "combatlog" and "-" in (r.get("player") or "")}
    return mine, [r for r in cut if (r.get("player"), (r.get("_time") or "")[:10]) not in whole]


def uncounted(cut: list[dict]) -> dict | None:
    """The sightings cut_rows set apart: {sightings, first_day, last_day,
    why}, None when there are none."""
    rel = _player_rows(cut, [], lambda p: True)
    if not rel:
        return None
    by_day, whole = _reads("players", rel, {"metrics": ["player_sightings"], "group_by": ["day"], "order_by": ["day"]},
                           {"metrics": ["player_sightings"]})
    total = whole[0]["player_sightings"]
    return {"sightings": total or 0, "first_day": by_day[0]["day"], "last_day": by_day[-1]["day"],
            "why": "a shipper up to 0.13.5 kept first names only, and a first name is shared by several players"}


def _player_rows(days: list[dict], info: list[dict], keep) -> list[dict]:
    """The `players` relation: one row per player, context, source and day.
    A name is read as it is stored: one person is one name, surname
    included."""
    meta: dict = {}
    for r in info:
        p = r.get("player")
        if p not in meta or str(r.get("last_seen") or "") > str(meta[p].get("last_seen") or ""):
            meta[p] = r
    rel = []
    for r in days:
        p = r.get("player")
        if not p or not keep(p):
            continue
        m = meta.get(p, {})
        rel.append({"player": p, "context": r.get("context") or "seen", "source": r.get("source") or None,
                    "day": (r.get("_time") or "")[:10],
                    "sightings": int(num(r.get("n"))), "last_seen": m.get("last_seen"),
                    "level": _fact("level", m.get("level")), "classes": _text(m.get("classes")),
                    "races": _text(m.get("races")), "zones": _text(m.get("zones"))})
    return rel


def player_sources(days: list[dict], keep, cut: list[dict] | None = None) -> list[dict]:
    """What named the players of `days` (the store's player, context, source
    and day rows), per source in PLAYER_SOURCES' order and then any other:
    {source, name, sees, players, first_day, last_day}, and on the combat
    log's line `uncounted` for the sightings in `cut` (cut_rows). A row
    without a source (a shipper before 0.5.0) is in no line."""
    def line(source):
        name, sees = PLAYER_SOURCES.get(source, (source, None))
        return {"source": source, "name": name, "sees": sees, "players": 0, "first_day": None, "last_day": None}

    rel = [r for r in _player_rows(days, [], keep) if r["source"]]
    out: dict[str, dict] = {}
    per, by_day = _reads("players", rel, {"metrics": ["player_days"], "group_by": ["source", "player"]},
                         {"metrics": ["player_sightings"], "group_by": ["source", "day"],
                          "order_by": ["source", "day"]})
    for r in per:
        out.setdefault(r["source"], line(r["source"]))["players"] += 1
    for r in by_day:
        d = out[r["source"]]
        d["first_day"] = d["first_day"] or r["day"]
        d["last_day"] = r["day"]
    left = uncounted(cut or [])
    if left:
        out.setdefault("combatlog", line("combatlog"))["uncounted"] = left
    order = list(PLAYER_SOURCES)
    return sorted(out.values(), key=lambda d: (order.index(d["source"]) if d["source"] in order else len(order),
                                               d["source"]))


def players(days: list[dict], info: list[dict], keep) -> dict[str, dict]:
    """Per other player (the `players` model): days seen, days and sightings
    in a group, sightings, the contexts with their sightings, the days seen
    and grouped, last seen and level, and the classes, races and zones as the
    store listed them (JSON text). `days`: the store's (player, context,
    day) rows with their sightings `n`, split by source or not; `info`: its
    per-player summary; `keep(player)`: whether the player counts (not the
    character itself, a name filter)."""
    rel = _player_rows(days, info, keep)
    out: dict[str, dict] = {}
    whole, contexts, by_day = _reads(
        "players", rel,
        {"metrics": ["player_days", "player_group_days", "player_grouped_sightings", "player_sightings",
                     "player_last_seen", "player_level"], "group_by": ["player", "classes", "races", "zones"]},
        {"metrics": ["player_sightings"], "group_by": ["player", "context"], "order_by": ["player", "context"]},
        {"metrics": ["player_grouped_sightings"], "group_by": ["player", "day"], "order_by": ["player", "day"]})
    for r in whole:
        out[r["player"]] = {"days": r["player_days"], "group_days_n": r["player_group_days"],
                            "grouped": r["player_grouped_sightings"] or 0, "sightings": r["player_sightings"] or 0,
                            "last_seen": r["player_last_seen"], "level": r["player_level"],
                            "classes": r["classes"], "races": r["races"], "zones": r["zones"],
                            "contexts": {}, "day_list": [], "group_days": []}
    for r in contexts:
        out[r["player"]]["contexts"][r["context"]] = r["player_sightings"] or 0
    for r in by_day:
        d = out[r["player"]]
        d["day_list"].append(r["day"])
        if r["player_grouped_sightings"]:
            d["group_days"].append(r["day"])
    return out


# ---------------------------------------------------------------- prices


def prices(rows: list[dict], *, calendar_day: bool = False) -> dict[str, dict]:
    """Per item (the `prices` model) over the scans `rows` (one per item and
    scan day, the caller's newest revision: _time, item_key, item_name,
    item_id, price_copper, price_high_copper; a row without a price left
    out): its name, scan days, the newest day's low and high and time, the
    lowest and highest low, and the change from the first day (None with one
    scan day: min_evidence)."""
    rel = []
    for r in rows:
        key = str(r.get("item_id") or r.get("item_key") or "")
        p = opt_num(r.get("price_copper"))
        if not key or p is None:
            continue
        observed = parse_t(r.get("_time"))
        rel.append({"item_key": key, "item": r.get("item_name"), "item_id": opt_num(r.get("item_id")),
                    "scan_day": r.get("scan_day") or observed.astimezone(UTC).date().isoformat(),
                    "t": observed.timestamp(), "price_copper": p,
                    "price_high_copper": opt_num(r.get("price_high_copper"))})
    metrics = ["price_item", "price_scan_days", "price_latest_copper", "price_latest_high_copper",
               "price_latest_day" if calendar_day else "price_latest_t", "price_min_copper",
               "price_max_copper", "price_change_copper"]
    return {r["item_key"]: r for r in price_metrics(rel, metrics)}


def price_metrics(rel: list[dict], metrics: list[str]) -> list[dict]:
    """The requested per-item measures over rows in the prices model's columns."""
    return _read("prices", rel, {"metrics": metrics, "group_by": ["item_key", "item_id"]})


# ---------------------------------------------------------------- talents


def talent_changes(changes: list[dict]) -> list[dict]:
    """wow_forever_coach.talents.history's changes read back through the
    `talent_changes` model, newest first: each change's day, time, trees
    before and after, talents gained and dropped."""
    rel = [{"t": c.get("t"), "date": c.get("date"), "before": json.dumps(c.get("before")),
            "after": json.dumps(c.get("after")), "gained": json.dumps(c.get("gained")),
            "dropped": json.dumps(c.get("dropped")),
            "ranks_gained": sum((g.get("to") or 0) - (g.get("from") or 0) for g in c.get("gained") or []),
            "ranks_dropped": sum((d.get("from") or 0) - (d.get("to") or 0) for d in c.get("dropped") or [])}
           for c in changes]
    got = _read("talent_changes", rel, {"metrics": ["talent_change_count"],
                                        "group_by": ["change", "date", "before", "after", "gained", "dropped"],
                                        "order_by": ["-change"]})
    return [{"date": r["date"], "t": r["change"], "before": json.loads(r["before"]), "after": json.loads(r["after"]),
             "gained": json.loads(r["gained"]), "dropped": json.loads(r["dropped"])} for r in got]


# ---------------------------------------------------------------- the build at a fight

# Why a fight has no build beside it (the `fight_builds` model's
# build_unknown_why), most telling first.
BUILD_WHY = {
    "change_window": "the build changed between two reads and the fight is inside that window",
    "before_first_read": "before the source's first read of the build (Battle.net: 21 days back at most, never "
                         "before its first read of the character)",
    "after_newest_read": "after Battle.net's newest read, and a stored source saw the talents change since (the "
                         "Recorder saw a talent spell learned, or an addon saved another build): Battle.net's next "
                         "read (2 hours apart) settles it",
    "source_outpaced": "after the addon's newest read, and other sources stored a talent change or a level "
                       "gained since",
    "talent_order": "the build gained points in several talents between two reads and the fight is at a level in "
                    "between: which point was spent first is not known",
    "no_source": "no source has read the whole build",
}
# How a fight's build was told, the most certain first (fight_builds' sources).
BASES = ("reads", "in_force", "level")


def _points(z: dict) -> list[int]:
    """A build's points per tree, from its text ("2/0/31")."""
    return [int(n) for n in str(z.get("build") or "").split("/") if n.strip().isdigit()]


def behind(y: dict, x: dict) -> bool:
    """Whether build `y` is one that build `x` grew out of: no tree with more
    points than `x` has there, and fewer in total. Points only ever leave a
    tree by a respec, and a respec shows as a tree with more points than
    before. So a source that shows `y` after another source read `x` is
    running late; it has seen no change."""
    a, b = _points(y), _points(x)
    n = max(len(a), len(b))
    a, b = a + [0] * (n - len(a)), b + [0] * (n - len(b))
    return n > 0 and all(i <= j for i, j in zip(a, b, strict=True)) and sum(a) < sum(b)


def _between(z: dict, x: dict, k: int) -> dict:
    """The build `k` points on from `z` towards `x`, when `x` grew out of `z`
    in one talent: `z` with `k` more points in that talent's tree. No read
    ever showed it: its `from` and `until` are the two reads around it."""
    a, b = _points(z), _points(x)
    a += [0] * (len(b) - len(a))
    i = next(i for i, (m, n) in enumerate(zip(a, b, strict=True)) if n > m)
    pts = [n + (k if j == i else 0) for j, n in enumerate(a)]
    names = [t["tree"] for t in x.get("trees") or []]
    top = max(pts)
    return {**z, "build": "/".join(map(str, pts)), "points": sum(pts), "open": False,
            "trees": [{"tree": t, "points": n} for t, n in zip(names, pts, strict=False)],
            # The tree with the most points; two level trees are no spec (as views._build_span).
            "spec": names[pts.index(top)] if names and pts.count(top) == 1 else None,
            "from": z.get("until"), "until": x.get("from"), "from_t": z["until_t"], "until_t": x["from_t"]}


def by_level(a: float, b: float, allowed: int | None, mine: list[dict], earned: dict,
             one_talent: set | frozenset = frozenset()) -> dict | str | None:
    """The build of a fight from `a` to `b` inside the window between two
    reads of one addon (`mine`, its builds oldest first), placed by the
    character's level at the fight: another stored source has it when no
    read holds the fight. `allowed`: the talent points that level gives
    (talentgen.points_at; None: level unknown). Only when the later build
    grew out of the earlier one (`behind`): a respec in the window, points
    taken out, can't be placed.

    - at a level that gives no more points than the earlier build has, it
      is the earlier build: it cannot be more, and that is certain;
    - above, each point is taken as spent when its level was reached. That
      is an assumption, said with the answer, and one the stored data must
      not contradict: `earned` (points -> (earliest, seen) of the ding that
      gave that many) has to show the first new point earned after the
      earlier build's last read. A point already there and unspent at that
      read was spent some other time, and the level can't say when;
    - at the level of the later build's points or more: the later build;
    - in between: the earlier build plus the points gained so far, when the
      whole gain is in one talent (`one_talent`: the (source, first read)
      of such later builds), else "talent_order": which talent took the
      first point is not known.

    None: not inside such a window, or the level doesn't tell."""
    if allowed is None:
        return None
    for z, x in zip(mine, mine[1:], strict=False):
        if not (z["until_t"] < b and a < x["from_t"]) or not behind(z, x):
            continue
        n, m = sum(_points(z)), sum(_points(x))
        if allowed <= n:
            return z
        ding = earned.get(n + 1)
        if ding is None or ding[1] <= z["until_t"]:
            return None
        if allowed >= m:
            return x
        return _between(z, x, allowed - n) if (x["source"], int(x["from_t"])) in one_talent else "talent_order"
    return None


def settle(builds: list[dict], addons: tuple[str, ...]) -> list[dict]:
    """`builds` with Battle.net's late reads marked. Battle.net's profile
    lags the game: on 2026-11-30 it still read 2/0/31 nine minutes after
    ForeverDB had captured 4/0/31, and build_at took that later read for the
    newer truth (280 fights under the old build). The chain is the addons
    first, Battle.net last, so a Battle.net build whose last read comes
    after an addon's capture of a build it is `behind` gets:

    - `behind`: {source, build, read}, the addon's capture that shows it;
    - `held_until_t`: how far it still holds a fight. Up to the addon's last
      read before that capture, the start of the window the change fell in:
      Battle.net showed the old build until after that window had closed, so
      it can't say where in it the change happened. When the capture is the
      addon's first read there is no window, and it holds up to the capture.

    Such a build is never in force after its newest read and never a move
    past the addon's (build_at). The comparison is with the addon's newest
    capture at that last read, so a respec the addon itself captured since
    is the addon's word. One that only took points out (reset, not yet
    spent again) can't be told from a late read until the next capture: the
    addon's build stands meanwhile."""
    mine = sorted((x for x in builds if x["source"] in addons), key=lambda x: x["from_t"])
    out = []
    for y in builds:
        # Each addon's newest capture made before this build's last read.
        newest = [max(xs, key=lambda x: x["from_t"]) for s in addons
                  if (xs := [x for x in mine if x["source"] == s and x["from_t"] < y["until_t"]])]
        ahead = [x for x in newest if y["source"] == "battlenet" and behind(y, x)]
        if not ahead:
            out.append(y)
            continue
        x = min(ahead, key=lambda x: (x["from_t"], addons.index(x["source"])))
        before = max((z["until_t"] for z in mine if z["source"] == x["source"] and z["until_t"] < x["from_t"]),
                     default=x["from_t"])
        out.append({**y, "behind": {"source": x["source"], "build": x["build"], "read": x["from"]},
                    "held_until_t": max(y["from_t"], min(before, y["until_t"]))})
    return out


def build_at(a: float, b: float, builds: list[dict], order: tuple[str, ...],
             changed: tuple | list = (), earned: dict | None = None, allowed: int | None = None,
             one_talent: set | frozenset = frozenset()) -> tuple[dict | None, str, str | None]:
    """(the build in force over a fight from `a` to `b`, its basis, why not):
    from the first source of `order` (the addons that read the whole build,
    then Battle.net) with a build whose span holds the whole fight: `reads`,
    between two reads that showed it; `in_force`, after the source's newest
    read while nothing was stored after it. No such build: (None, None,
    why), by the last source of `order` that has builds.

    A build in force after the newest read holds until a source says
    otherwise. For Battle.net, whose next read is 2 hours away, that source
    is a stored one: `changed`, the talent changes the stored sources saw as
    (earliest, seen) unix seconds (the Recorder's learned talent spells to
    the second, an addon's save of another build with its window). One seen
    after the newest read that may have happened by the fight's end ends
    it. Without this rule the fights after the newest read had no build:
    44 fights and 68 kills on the current build where the log had 52 and 80
    (A/B, 2026-11-30).

    An addon's newest build holds the same way: until a stored source says
    the talents may have moved, which is `changed` or `earned`, the points
    the levels gained gave as {points: (earliest, seen)}. A snapshot's change seen
    within one session gap of the addon's newest read is the same logout's
    save, not a later change. The source's standing (state_sources) is not
    asked here; it counts the same talent changes (state._same_fact), so a
    weapon skill-up leaves both the build in force and the standing alone.

    An addon's `in_force` build yields to Battle.net's reads. The addons
    save at logout and a fight is sent in the middle of a session, so after
    a respec the addon's newest build is the old one. When Battle.net shows
    another build after the addon's newest read, the addon's build holds
    only up to the last Battle.net read that still showed it (the start of
    the window the change fell in; the addon's own newest read when
    Battle.net has none in between). A later fight gets Battle.net's build
    when its span holds the whole fight, else none (`source_outpaced`).

    The other way round, a Battle.net build an addon's capture shows was
    `behind` (settle) is no move: it holds a fight only up to its
    `held_until_t`, and past that the addons' reason stands.

    Last, when no read of any source holds the fight: `level`, the build
    placed inside an addon's window by the character's level at the fight
    (by_level; `allowed`, `one_talent`: its arguments). Never a read: its
    basis says so."""
    earned = earned or {}
    bnet = sorted((x for x in builds if x["source"] == "battlenet" and not x.get("behind")),
                  key=lambda x: x["from_t"])
    why, outpaced = "no_source", False
    for source in order:
        mine = [x for x in builds if x["source"] == source]
        if not mine:
            continue
        late = False
        for x in mine:
            if x["from_t"] <= a and b <= x.get("held_until_t", x["until_t"]):
                return x, "reads", None
            if x.get("behind"):
                late = late or x["from_t"] <= a
                continue
            if (x["from_t"] <= a and x.get("open") and source == "battlenet"
                    and not any(seen > x["until_t"] and first <= b for first, seen in changed)):
                return x, "in_force", None
            if x["from_t"] <= a and x.get("open") and source != "battlenet":
                # Battle.net's first build after the addon's newest read that isn't the addon's.
                moved = next((y for y in bnet if y["until_t"] > x["until_t"] and y["build"] != x["build"]), None)
                if moved is not None and b > max((y["until_t"] for y in bnet if y["build"] == x["build"]
                                                  and y["from_t"] < moved["from_t"]), default=x["until_t"]):
                    outpaced = True
                elif not any(seen > x["until_t"] + (SAME_SAVE_S if first < seen else 0) and first <= b
                             for first, seen in (*changed, *earned.values())):
                    return x, "in_force", None
        if late:
            continue  # Battle.net's reads there were late: the addons' reason stands
        if a < min(x["from_t"] for x in mine):
            why = "before_first_read"
        elif b > max(x["until_t"] for x in mine):
            why = "after_newest_read" if source == "battlenet" else "source_outpaced"
        else:
            why = "change_window"
    for source in order:
        if source != "battlenet":
            got = by_level(a, b, allowed, sorted((x for x in builds if x["source"] == source),
                                                 key=lambda x: x["from_t"]), earned, one_talent)
            if isinstance(got, dict):
                return got, "level", None
            if got:
                return None, None, got
    return None, None, "source_outpaced" if outpaced else why


def fight_builds(fights: list[dict], builds: list[dict], order: tuple[str, ...],
                 changed: tuple | list = (), earned: dict | None = None,
                 one_talent: set | frozenset = frozenset()) -> dict:
    """Each fight with the build in force (build_at), read back through the
    `fight_builds` model: per build, oldest first, its fights, kills, active
    seconds, damage, damage per second and seconds per kill, then the fights
    with no build by reason. `fights`: {fight_t, t_end, level, zone, damage,
    active_s, kills}, from the prepared copy; `builds`: Views.talent_history's
    spans, Battle.net's among them when the person lets them reach the
    model (its late reads marked: settle); a fight's `allowed`: the talent
    points its level gives; `changed`, `earned`, `one_talent`: build_at's.
    Joined for this one answer: the relation lives for the call, so
    nothing of Battle.net's reaches the prepared tables or the copy.

    One build is one row whatever the source: fights one after the other
    with the same build (the spans' `build`, every source's told in the
    client's trees) are one row, from the first read that showed it to the
    last, with `sources`: who read it for how many of the fights, and on
    what basis. A row ends only where the next fight's build differs, so two
    rows in a row are the before and after of a change.

    Two builds are also two periods: each build row carries its fights'
    `mix` and, from the second build on, its `like_for_like` against the
    build before (wow_forever_coach.fightmix.compare over every build row at once,
    active seconds per kill as s_per_kill): the index compares two builds,
    the all-fights numbers use every fight. `fights` rows carry fightmix's
    context keys for that (Views.fight_builds: the fights model's
    fight_context)."""
    rel, runs = [], []
    for f in sorted(fights, key=lambda f: float(f["fight_t"])):
        x, basis, why = build_at(float(f["fight_t"]), float(f["t_end"]), builds, order, changed, earned,
                                 f.get("allowed"), one_talent)
        rel.append({"fight_t": f["fight_t"], "level": f.get("level"), "zone": f.get("zone"),
                    "damage": f.get("damage"), "active_s": f.get("active_s"), "kills": f.get("kills"),
                    "build_source": (x or {}).get("source"), "build": (x or {}).get("build"),
                    "spec": (x or {}).get("spec"), "points": (x or {}).get("points"), "basis": basis,
                    "build_from": None, "build_until": None, "why": why})
        if x is not None:
            if not runs or runs[-1][0]["build"] != x["build"]:
                runs.append(({"build": x["build"]}, [], []))
            runs[-1][1].append(rel[-1])
            runs[-1][2].append(x)
            runs[-1][0].setdefault("fights", []).append(f)
    by_run: dict[tuple, list[dict]] = {}
    for head, rows, spans in runs:
        first, last = min(spans, key=lambda x: x["from_t"]), max(spans, key=lambda x: x["until_t"])
        for row in rows:
            row["build_from"], row["build_until"] = first["from"], last["until"]
        by_run.setdefault((first["from"], last["until"], head["build"]), []).extend(head["fights"])
    metrics = ["build_fights", "build_kills", "build_active_s", "build_damage", "build_dps", "build_s_per_kill"]
    run = ["build_from", "build_until", "build", "build_spec"]
    is_known = [{"dimension": "build", "op": "is not null"}]
    known, sourced, unknown = _reads(
        "fight_builds", rel,
        {"metrics": metrics, "group_by": run, "where": is_known, "order_by": ["build_from"]},
        {"metrics": ["build_fights"], "where": is_known, "group_by": [*run, "build_source", "build_basis"]},
        {"metrics": ["build_fights", "build_kills"], "group_by": ["build_unknown_why"],
         "where": [{"dimension": "build", "op": "is null"}], "order_by": ["-build_fights"]})
    read_by: dict[tuple, list[dict]] = {}
    for r in sourced:
        read_by.setdefault(tuple(r[k] for k in run), []).append(
            {"source": r["build_source"], "basis": r["build_basis"], "fights": r["build_fights"]})
    for rows in read_by.values():
        rows.sort(key=lambda s: (order.index(s["source"]) if s["source"] in order else len(order),
                                 BASES.index(s["basis"]) if s["basis"] in BASES else len(BASES)))
    sides = fightmix.compare([by_run.get((r["build_from"], r["build_until"], r["build"]), []) for r in known],
                             seconds="active_s")
    return {"fights": len(rel),
            "builds": [{"build": r["build"], "spec": r["build_spec"],
                        "sources": read_by.get(tuple(r[k] for k in run)) or [],
                        "from": r["build_from"], "until": r["build_until"],
                        "fights": r["build_fights"], "kills": r["build_kills"], "active_s": r["build_active_s"],
                        "damage": r["build_damage"], "dps": r["build_dps"], "s_per_kill": r["build_s_per_kill"],
                        **side}
                       for r, side in zip(known, sides, strict=True)],
            "unknown": [{"why": r["build_unknown_why"], "means": BUILD_WHY.get(r["build_unknown_why"]),
                         "fights": r["build_fights"], "kills": r["build_kills"]} for r in unknown]}


# ---------------------------------------------------------------- dungeon runs


def run_groups(runs: list[dict], groups: list[dict], players: list[dict] | None = None,
               own: str | None = None) -> list[dict]:
    """Per dungeon run (the `run_groups` model), newest first: party size,
    bosses won and lost, deaths, and who was in the party. `runs`: wow-dungeon
    rows, oldest first; `groups`: the Recorder's group, encounter and death
    records around them, oldest first; `players`: wow-player rows around
    them (party). A run holds the group record in force when it began, the
    group records inside it and the encounters and deaths inside it (from 5 s
    before its start)."""
    from datetime import timedelta

    rel, spans = [], {}
    for r in runs:
        t0 = parse_t(r.get("_time"))
        t1 = t0 + timedelta(seconds=num(r.get("seconds")))
        spans[r.get("_time")] = (t0, t1)
        base = {"run": r.get("_time"), "dungeon": r.get("name"), "level": opt_num(r.get("level")),
                "seconds": int(num(r.get("seconds"))), "xp": int(num(r.get("xp")))}
        inside = [x for x in groups if t0 - timedelta(seconds=5) <= parse_t(x.get("_time")) <= t1]
        prior = [x for x in groups if x.get("kind") == "group" and parse_t(x.get("_time")) < t0][-1:]
        rel.append({**base, "kind": None, "size": None, "success": None})
        for x in prior + inside:
            if x.get("kind") == "group" and not x.get("size"):
                continue
            rel.append({**base, "kind": x.get("kind"), "size": int(num(x.get("size"))) if x.get("size") else None,
                        "success": x.get("success")})
    got = _read("run_groups", rel, {"metrics": ["run_party_size", "run_bosses", "run_wipes", "run_deaths"],
                                    "group_by": ["run", "dungeon", "level", "seconds", "xp"], "order_by": ["-run"]})
    sizes = [x for x in groups if x.get("kind") == "group"]
    out = []
    for r in got:
        size = r["run_party_size"]
        t0, t1 = spans[r["run"]]
        party = run_party(t0, t1, sizes, players or [], own)
        # A raid's size counts the character too (Polestar_Recorder World.lua recordGroup).
        held = [x for x in sizes if parse_t(x.get("_time")) < t0][-1:] + \
            [x for x in sizes if t0 <= parse_t(x.get("_time")) <= t1]
        raid = any(str(x.get("raid")).lower() in ("true", "1") for x in held)
        others = None if size is None else size - 1 if raid else size
        out.append({"t": r["run"], "name": r["dungeon"], "level": opt_num(r["level"]), "seconds": r["seconds"],
                    "xp": r["xp"], "party_size": size, "bosses": r["run_bosses"], "wipes": r["run_wipes"],
                    "deaths": r["run_deaths"], "party": party, "names_known": party_known(party, others)})
    return out


# A party with no Recorder group record to date it: the names from this long
# before the run on (parties form at the entrance, or in town first).
PARTY_LEAD_S = 1800


def run_party(t0, t1, sizes: list[dict], players: list[dict], own: str | None = None) -> list[dict]:
    """Who was in the party of the run from t0 to t1: the groupmates
    (wow-player, context grouped or dungeon) named from the start of the
    stretch the character stayed grouped in (the Recorder's group records:
    size above 0 without a break) to the run's end. ForeverDB_Helper names
    each groupmate once a day, so a second run with the same party finds the
    names from the first. Without group records, from PARTY_LEAD_S before.
    Each player once (mate): name, level, class, race, role, guildmate,
    each from the best row that has it."""
    from datetime import timedelta

    before = [x for x in sizes if parse_t(x.get("_time")) <= t0]
    start = t0 - timedelta(seconds=PARTY_LEAD_S)
    if before:
        if num(before[-1].get("size")) > 0:
            i = len(before) - 1
            while i > 0 and num(before[i - 1].get("size")) > 0:
                i -= 1
            start = parse_t(before[i].get("_time"))
        else:  # alone when it began: the party formed inside
            start = t0
    rows: dict[str, list[dict]] = {}
    for p in players:
        name = p.get("player")
        if not name or name == own or p.get("context") not in GROUPED:
            continue
        if start - timedelta(seconds=60) <= parse_t(p.get("_time")) <= t1:
            rows.setdefault(name, []).append(p)
    return sorted((mate(name, got) for name, got in rows.items()), key=lambda p: p["player"])


# What a groupmate's row says beyond the name, and the sources that say it,
# best first: ForeverDB_Helper reads the unit itself (level, class, race,
# role, guild); the combat log's rows name the groupmate and nothing more.
MATE_FACTS = ("level", "class", "race", "role", "guildmate")
MATE_SOURCES = ("foreverdb-helper",)


def _fact(k: str, v):
    """One fact of a wow-player row as the answers give it: None when the
    row hasn't it (a level of 0 or less is the game's for a unit it hadn't
    loaded, from a shipper up to 0.13.7)."""
    if k == "level":
        n = opt_num(v)
        return n if n is not None and n > 0 else None
    if k == "guildmate":
        s = str(v).lower()
        return True if v is True or s == "true" else False if v is False or s == "false" else None
    return v or None


def mate(name: str, rows: list[dict]) -> dict:
    """One groupmate from its wow-player rows: each fact from the best row
    that has it (MATE_SOURCES' order, then the newest), so a later row
    without it (the combat log's, every 10 minutes) never erases it.
    `source`: the source of the facts, None when no row had any."""
    def rank(r):
        src = r.get("source")
        return (MATE_SOURCES.index(src) if src in MATE_SOURCES else len(MATE_SOURCES),
                -parse_t(r.get("_time")).timestamp())
    out: dict = {"player": name, **{k: None for k in MATE_FACTS}, "source": None}
    for r in sorted(rows, key=rank):
        for k in MATE_FACTS:
            if out[k] is None and (v := _fact(k, r.get(k))) is not None:
                out[k] = v
                out["source"] = out["source"] or r.get("source") or None
    return out


def merge_mate(a: dict, b: dict) -> dict:
    """One groupmate named in two runs: `b`'s facts, `a`'s where `b` has none."""
    return {**a, **{k: v for k, v in b.items() if v is not None}}


def party_known(party: list[dict], size) -> str | None:
    """"N of M names known" when the Recorder's party size says some are
    missing (`size`: the others in the party). Only beside names: with
    none, every run before ForeverDB_Helper would say "0 of 4"."""
    if not party or size is None or len(party) >= size:
        return None  # no names at all: the roster note says why, once
    return f"{len(party)} of {int(size)} names known"
