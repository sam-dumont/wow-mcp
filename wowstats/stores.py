"""Read-only clients for the two stores, and the small helpers every view uses.

VictoriaLogs holds the game events (the player's own data, kept as long as
they like). VictoriaMetrics holds the Battle.net API gauges, which Blizzard's
terms cap at 30 days: that one runs with a short retention of its own.
"""

from __future__ import annotations

import bisect
import copy
import functools
import hashlib
import http.client
import itertools
import json
import math
import os
import secrets
import sys
import threading
import time
import urllib.parse
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from operator import itemgetter

from wowstats import timebounds as _timebounds

QUERY_TIMEOUT = 20
ROW_LIMIT = 20000
# Rows per request when reading events themselves (wowstats.eventcache, and
# any raw query that fills ROW_LIMIT). A VictoriaLogs with a 1 GiB limit was
# OOM-killed three times on 2026-11-18; a page this size is a few MB there.
VL_PAGE = 5000
# Game data is kept for good (the owner, 2026-11-18): every query reads the
# whole history. Nothing in the game is older than its release.
HISTORY_START = datetime(2004, 11, 23, tzinfo=UTC)
# At most this many VictoriaLogs requests at once from this process, whatever
# asks (the page's parallel calls, the planner, the MCP, the publisher).
VL_GATE = threading.BoundedSemaphore(max(1, int(os.environ.get("VL_CONCURRENCY", "2") or 2)))
HOUR = 3600
# Recorder kinds whose `level` is the player's (docs/contract.md, shipper
# KINDS): a ding and a chunk's session record. A kill's, a unit's or a
# rare's `level` is the creature's, an accept's or turn-in's the quest's.
PLAYER_LEVEL_KINDS = frozenset({"level", "session"})


class SourceError(Exception):
    pass


class IncompleteRead(SourceError):
    """A bounded read that couldn't hold its whole range: more records at one
    instant than one request may return. Raised instead of handing back part
    of the evidence (review 4, G); a SourceError, so every caller that shows
    a store failure shows this one too."""

    def __init__(self, gaps: dict[str, int], page: int):
        self.gaps, self.page = dict(gaps), page
        where = ", ".join(f"{n} at {t}" for t, n in sorted(self.gaps.items()))
        super().__init__(f"more records in one second than a page of {page} holds: {where}")


class StoreOutOfMemory(SourceError):
    """VictoriaLogs refused a query for its memory budget ("not enough
    memory", answered 400): a stats read over too wide a range at once
    (the house's 30-day prices by item, day, source and scan, 17 Dec).
    paged_read reads such a stats query again in halves of its range."""


class ArchiveUnavailable(SourceError):
    """A read whose range reaches the archive's days (older than
    VL_ARCHIVE_AFTER_DAYS) while the archive doesn't answer. Raised rather
    than answering from the recent store alone: a history without its
    older days reads as fewer deaths, and the event cache took the missing
    hours for retention and dropped them (review 6). A SourceError, so
    every caller shows it as the store failing."""

    def __init__(self, detail: str):
        super().__init__(f"the archive of older days didn't answer: {detail}")


class SemanticError(SourceError):
    """The semantic layer couldn't compute a page's numbers
    (wowstats.analysis.pages). The page's numbers have one computation path
    (owner, 2026-11-22: "use the semantic model all the time"): a failure is
    an answer that failed, never numbers counted another way. A SourceError,
    so the prebuilt answers keep the last good set marked stale, a route
    answers 502 and the publisher keeps the previous sites."""


# How long the archive's answer to "do you hold older days?" is kept; a
# failed check is asked again sooner, so a read works again soon after the
# archive is back.
ARCHIVE_RECHECK_S = 600
ARCHIVE_RETRY_S = 30


# Blizzard's Developer API Terms: API data is kept 30 days at most.
BNET_KEEP_S = 30 * 86400
# Battle.net's class and race ids as the addons name them (the profile
# carries ids; its names follow BNET_LOCALE).
BNET_CLASSES = {"1": "WARRIOR", "2": "PALADIN", "3": "HUNTER", "4": "ROGUE", "5": "PRIEST", "7": "SHAMAN",
                "8": "MAGE", "9": "WARLOCK", "11": "DRUID"}
BNET_RACES = {"1": "Human", "2": "Orc", "3": "Dwarf", "4": "Night Elf", "5": "Undead", "6": "Tauren", "7": "Gnome",
              "8": "Troll", "10": "Blood Elf", "11": "Draenei"}


def public_error(e: BaseException, where: str = "") -> str:
    """What a page, the shipper or an AI client is told when a store fails:
    no host name, no store message (2026-11-20 server review, info 2: the
    VictoriaLogs host and its error text reached all three). The detail goes
    to this server's log under the same request id. An incomplete read is
    not a store that didn't answer: retrying won't help, so it says so."""
    rid = secrets.token_hex(4)
    print(f"store error [{rid}]{f' on {where}' if where else ''}: {e}", file=sys.stderr, flush=True)
    if isinstance(e, IncompleteRead):
        return (f"no answer rather than a partial one: one second holds more records than a read can return "
                f"({e.page}) (request {rid} in the server's log)")
    if isinstance(e, SemanticError):
        return (f"no answer rather than numbers counted another way: the page's numbers couldn't be computed "
                f"(request {rid} in the server's log)")
    if isinstance(e, ArchiveUnavailable):
        return (f"no answer rather than one without the older days: the archive that holds them didn't answer; "
                f"try again in a minute (request {rid} in the server's log)")
    return f"the data store didn't answer; try again in a minute (request {rid} in the server's log)"


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_us(t: datetime) -> str:
    """To the microsecond: range bounds that split a query must not lose
    the records inside a second."""
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def lq(s: str) -> str:
    """A LogsQL quoted string (Go-style escapes, which JSON's are a subset of)."""
    return json.dumps(s, ensure_ascii=False)


def num(v, default=0.0) -> float:
    """A number from a store row; `default` when there is none. VictoriaLogs
    answers sum() or max() over rows without the field as "NaN": no number
    (recovery drill, 2026-11-22: `zones` failed on it)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def opt_num(v, digits: int | None = None):
    """A number from a store row or an argument, None when there is none.
    A whole number comes back an int; `digits` rounds the rest (the MCP
    answers print 2)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):  # "NaN" from the store: no number, and no JSON for one either
        return None
    if f.is_integer():
        return int(f)
    return f if digits is None else round(f, digits)


def parse_t(s) -> datetime:
    if not s:
        return datetime.min.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def event_seconds(row: dict) -> float:
    """The event clock in unix seconds, or the clock of an already timed record."""
    if "_time" in row or "_t" not in row:
        return parse_t(row.get("_time")).timestamp()
    return row["_t"]


def jlist(s) -> list:
    if isinstance(s, list):
        return s
    try:
        v = json.loads(s or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def truthy(v) -> bool:
    return str(v).lower() in ("true", "1", "yes")


# A play session ends when the Recorder writes nothing for more than this. It
# writes a record at least every 5 minutes while the game runs (its chunk
# header), so 330 s of silence means the game was closed or the client hung.
# One definition (wowstats.timebounds): the journal, the Overview and
# timeline, and the semantic layer's sessions (wowstats.analysis.prep).
SESSION_GAP_S = _timebounds.SESSION_GAP_S
# What split_sessions reads: the Recorder's records per minute, with the first
# and last record's time in each minute, so a gap is measured to the second.
SESSION_BUCKETS = "| stats by (_time:1m) count() as n, min(_time) as t0, max(_time) as t1"
SESSION_BUCKET_OPS = {"n": "sum", "t0": "mintime", "t1": "maxtime"}


def split_sessions(rows: list[dict], gap: float = SESSION_GAP_S) -> list[tuple[float, float]]:
    """(start, end) unix seconds of each session, from SESSION_BUCKETS rows:
    a silence over `gap` between two records ends one."""
    spans = []
    for r in rows:
        if num(r.get("n")) > 0:
            start, end = parse_t(r.get("t0")), parse_t(r.get("t1"))
            if start.year > 1 and end.year > 1:
                spans.append((start.timestamp(), end.timestamp()))
    spans.sort()
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if out and a - out[-1][1] <= gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def record_order(r: dict) -> tuple:
    """How records with the same _time follow each other: a Recorder record
    (rec:<char id>:<chunk>:<index>) by its chunk sequence, then its index,
    as numbers; any other id as text. Sorted as text, rec:aa:1:10 came
    before rec:aa:1:2 and the earlier of two zone records at one time took
    the time of the later (second review of review 3)."""
    sid = r.get("source_id") or ""
    if sid.startswith("rec:"):
        cid, seq, idx = (sid[4:].rsplit(":", 2) + ["", ""])[:3]
        if seq.isdigit() and idx.isdigit():
            return ("rec:" + cid, int(seq), int(idx))
    return (sid, -1, -1)


def write_order(r: dict) -> tuple:
    """Where a row stands among a character's rows: its time, then
    record_order. A reader that walks rows in time sorts by this, never by
    the time alone: the Recorder's clock moves in tenths of a second, so two
    step records or two group records often share a `_time`, and which of
    them a store hands back first is its own business (VictoriaLogs keeps
    no order inside a page: the party of a run was 4 or 0 from one process
    start to the next, 2026-11-29)."""
    return (parse_t(r.get("_time")), *record_order(r))


def in_write_order(rows: list[dict]) -> list[dict]:
    """`rows` in the one order every store and every start gives: time,
    then the record's id (record_order), then its revision, and two rows
    still level (no id, or two copies under one id) by their content. Every
    shipper since 0.5.0 writes `source_id` on every row; a row without one
    is placed by its content, so the order never depends on the input's."""
    timed = [(parse_t(r.get("_time")), r) for r in rows]
    timed.sort(key=itemgetter(0))
    out = []
    end = 0
    while end < len(timed):
        start = end
        stamp, first = timed[start]
        end += 1
        while end < len(timed) and timed[end][0] == stamp:
            end += 1
        if end == start + 1:
            out.append(first)
            continue
        keyed = [((*record_order(r), num(r.get("rev"))), r) for _, r in timed[start:end]]
        keyed.sort(key=itemgetter(0))
        for _, same in itertools.groupby(keyed, key=itemgetter(0)):
            copies = [r for _, r in same]
            if len(copies) > 1:
                copies.sort(key=lambda r: json.dumps(r, sort_keys=True, default=str))
            out.extend(copies)
    return out


# The records zone_time reads, after the Recorder's feed and character: the
# zone records, and the flights (taxi, land) whose time it cuts out.
ZONE_RECORDS = "kind:in(zone, taxi, land) | fields _time, kind, zone, subzone, seconds, source_id, rev"

# A zone record that the next one undoes within this many seconds, back to
# the zone before it, is the game's text flickering (a subzone or indoor
# change, a loading screen's empty zone), not a visit: the owner's history
# had Stranglethorn Vale -> "" -> Stranglethorn Vale 2 s apart (2026-11-24).
FLICKER_S = 3.0


def zone_time(zones: list[dict], spans: list[tuple[float, float]], whole: bool = False) -> list[dict]:
    """Each zone record once (dedupe), oldest first, with `secs`, `visit`
    and `flicker`.

    `secs`: from it to the next zone record of its session, else to that
    session's last record, minus the time in the air (a taxi record to its
    flight's end, stores.taxi_time): the zones a flight crosses are flown
    over, not played in, and the flight's time is taxi_s on its own.
    `visit`: False
    for a zone record that is no arrival, one a flight crossed (all its
    time in the air) or a flicker (`flicker`): a record the next one undoes within
    FLICKER_S, back to the zone before it, whose time goes to that zone (the
    record after it, the same zone again, is no new visit either). `zones`
    may hold the flights too (ZONE_RECORDS): taxi and land rows are read for
    their times, never returned; a row without `kind` is a zone record.
    `spans` are split_sessions' (start, end); a record outside them gets 0.
    `whole`: `zones` is every Recorder record of those sessions (the prep),
    so a flight whose landing was lost ends where taxi_time says it does
    with the sessions in hand; else only a stored landing ends one.

    Worked out here from the records' own times, never from the shipper's
    duration_s: the shipper set that from the chunks it had read so far and
    never sent the record again, so a session read in two goes kept the
    first go's 5 s where one read gave 306 s (external review 3). Nothing of
    it is stored: an old store with the short values reads right as it is."""
    rows = dedupe(zones)
    flights = taxi_time(rows, spans) if whole else taxi_time([r for r in rows if r.get("kind") in ("taxi", "land")])
    visits = sorted(({**r, "_t": parse_t(r.get("_time")).timestamp()} for r in rows
                     if r.get("kind") in (None, "", "zone")), key=lambda r: (r["_t"], *record_order(r)))
    return _zone_visits(visits, spans, flights)


def _zone_visits(rows, spans, flights):
    air = [(parse_t(f.get("_time")).timestamp(), f["end"]) for f in flights if f["end"] is not None]
    spans = sorted(spans)
    span_of, j = [], 0
    for r in rows:
        while j < len(spans) and spans[j][1] < r["_t"]:
            j += 1
        span_of.append(j if j < len(spans) and spans[j][0] <= r["_t"] else None)

    def same(i: int, k: int) -> bool:
        return 0 <= i < len(rows) and 0 <= k < len(rows) and span_of[i] is not None and span_of[i] == span_of[k]

    flicker = set()
    for i in range(1, len(rows) - 1):
        if (i - 1 not in flicker and same(i - 1, i) and same(i, i + 1)
                and rows[i + 1]["_t"] - rows[i]["_t"] <= FLICKER_S
                and (rows[i].get("zone") or "") != (rows[i - 1].get("zone") or "")
                and (rows[i + 1].get("zone") or "") == (rows[i - 1].get("zone") or "")):
            flicker.add(i)
    out = []
    first_air = 0
    for i, r in enumerate(rows):
        t = r.pop("_t")
        r["flicker"] = i in flicker
        if span_of[i] is None:
            r["secs"], r["visit"] = 0.0, i not in flicker and i - 1 not in flicker
            out.append(r)
            continue
        end = spans[span_of[i]][1]
        # The record's own interval, a flicker's going to the record before it.
        k = i + 1
        while k in flicker:
            k += 1
        nxt = rows[k]["_t"] if k < len(rows) else end
        b = min(nxt, end) if i not in flicker else t
        whole = max(0.0, b - t)
        while first_air < len(air) and air[first_air][1] <= t:
            first_air += 1
        last_air = first_air
        while last_air < len(air) and air[last_air][0] < b:
            last_air += 1
        flown = sum(max(0.0, min(b, f1) - max(t, f0)) for f0, f1 in air[first_air:last_air])
        r["secs"] = round(max(0.0, whole - flown), 1)
        r["visit"] = i not in flicker and i - 1 not in flicker and not (whole > 0 and flown >= whole)
        out.append(r)
    return out


# The flight records taxi_time reads, after the Recorder's feed and character.
FLIGHT_RECORDS = "kind:in(taxi, land) | fields _time, kind, zone, seconds, source_id, rev"


# What can't happen in the air, beside a combat start: a position (the
# Recorder writes none on a flight path: none in 48 landed flights on real
# data), a kill, loot, a quest, a death, another take-off.
GROUNDED = frozenset({"pos", "kill", "loot", "accept", "turnin", "death", "taxi"})


def taxi_time(rows: list[dict], sessions: list[tuple[float, float]] | None = None) -> list[dict]:
    """Each taxi record once (dedupe), oldest first, with `secs`, the `land`
    record that ends it (the first land before the next take-off) and `end`,
    when the flight ended (unix seconds). `secs` is the land record's own
    `seconds` (the game's time in the air), else the two records' times;
    None while no land is stored.

    Where a flight ends, the one rule (the timeline's taxi flag, the taxi
    spans and the air time zone_time cuts all read `end`): at its land
    record. `sessions` (split_sessions' (start, end)) says `rows` are every
    Recorder record of those sessions, not the flights alone: a flight whose
    landing the Recorder lost then ends at the first record that can't
    happen in the air (GROUNDED, a combat start), and none outlasts its
    session's last record. A flight whose land record is stored ends at it,
    whatever came in between. Without `sessions` such a flight has no `end`:
    the flight records alone can't tell, and the next take-off may be hours
    of play later. 8 take-offs with no landing counted 1,640.6 s as air
    time and as zone time on real data (ETL check 2026-11-29, B2).

    Worked out here, never from the taxi's duration_s: the shipper set that
    only when the land record came in the same run, so a flight across a
    chunk roll read in two runs had none (pipeline invariants, #86)."""
    whole = sessions is not None

    recs = sorted(({**r, "_t": parse_t(r.get("_time")).timestamp()} for r in dedupe(rows)
                   if r.get("kind") in ("taxi", "land") or (whole and _grounded(r))),
                  key=lambda r: (r["_t"], *record_order(r)))
    return _flights(recs, sessions)


def _grounded(r: dict) -> bool:
    return r.get("kind") in GROUNDED or (r.get("kind") == "combat" and str(r.get("on")).lower() in ("true", "1"))


def prepared_travel(rec: list[dict], spans: list[tuple]) -> tuple[list[dict], list[dict]]:
    """Visits and flights from prep's unique Recorder rows in (_t, record_order) order."""
    zones, flight_rows = [], []
    awaiting_ground = False
    for r in rec:
        kind = r.get("kind")
        if kind == "zone":
            zones.append(dict(r, _t=event_seconds(r)))
        if kind in ("taxi", "land"):
            flight_rows.append(dict(r, _t=event_seconds(r)))
            awaiting_ground = kind == "taxi"
        elif awaiting_ground and _grounded(r):
            flight_rows.append(dict(r, _t=event_seconds(r)))
            awaiting_ground = False
    flights = _flights(flight_rows, spans)
    return _zone_visits(zones, spans, flights), flights


def _flights(recs, sessions):
    whole = sessions is not None
    ends = sorted(sessions or [])

    def session_end(t: float) -> float | None:
        return next((b for a, b in ends if a <= t <= b), t) if whole else None

    # The take-offs whose landing is stored (before the next take-off, in
    # the same session): those end at it, whatever came in between (a quest
    # a party member shares in the air is an accept). Only a lost landing
    # ends at a grounded record (review of #409, E1).
    landed: set[int] = set()
    up: tuple[int, float | None] | None = None
    for i, r in enumerate(recs):
        if r["kind"] == "taxi":
            up = (i, session_end(r["_t"]))
        elif r["kind"] == "land" and up is not None:
            if up[1] is None or r["_t"] <= up[1]:
                landed.add(up[0])
            up = None
    out: list[dict] = []
    flying: dict | None = None  # the flight in the air
    for i, r in enumerate(recs):
        t = r["_t"]
        if flying is not None and whole and t > flying["_last"]:
            flying["end"], flying = flying["_last"], None  # logged out in the air
        if flying is not None and (r["kind"] == "land" or whole and not flying["_landed"]):
            if r["kind"] == "land":
                secs = num(r.get("seconds"))
                flying["land"] = {k: v for k, v in r.items() if k != "_t"}
                flying["secs"] = round(secs if secs and secs > 0 else max(0.0, t - flying["_t"]), 1)
            flying["end"], flying = t, None
        if r["kind"] == "taxi":
            flying = {**r, "_t": t, "_last": session_end(t), "_landed": i in landed, "secs": None, "land": None,
                      "end": None}
            out.append(flying)
    if flying is not None and whole:
        flying["end"] = flying["_last"]
    for f in out:
        f.pop("_t")
        f.pop("_last")
        f.pop("_landed")
    return out


def whole_secs(total: float | None) -> int:
    """A sum of zone_time's seconds as the whole seconds shown, on the page and
    the MCP alike. The parts are tenths, which floats don't hold exactly: the
    same records add up to 16072.999999999998 in one order and 16073.0 in
    another, and a bare int() shows a second less for the first. The sum's
    noise goes first, then the fraction."""
    return int(round(total or 0, 3))


def zone_totals(visits: list[dict]) -> list[dict]:
    """zone_time's rows summed per zone, the most time first: {zone, secs, visits}
    (the records that are arrivals: zone_time's `visit`)."""
    by: dict[str, dict] = {}
    for r in visits:
        if r.get("zone"):
            d = by.setdefault(r["zone"], {"zone": r["zone"], "secs": 0.0, "visits": 0})
            d["secs"] += r["secs"]
            d["visits"] += 1 if r.get("visit", True) else 0
    # A zone only flown over (no time, no visit) isn't a place the character was.
    return sorted(({**d, "secs": whole_secs(d["secs"])} for d in by.values() if d["secs"] or d["visits"]),
                  key=lambda d: -d["secs"])


def pick_splits(rows: list[dict]) -> dict[int, dict]:
    """Polestar's level split per level, from its wow-level events: a
    finished split beats a partial one, otherwise the newest wins. One rule
    for the pages and the analysis' `levels` table (the semantic layer)."""
    best: dict[int, dict] = {}
    for r in dedupe(rows):
        lvl = opt_num(r.get("level"))
        if lvl is None:
            continue
        cur = best.get(lvl)
        partial, cur_partial = truthy(r.get("partial")), cur is not None and truthy(cur.get("partial"))
        if cur is None or (cur_partial and not partial) or (
                cur_partial == partial and parse_t(r.get("_time")) >= parse_t(cur.get("_time"))):
            best[lvl] = r
    return best


def record_id(r: dict) -> str:
    """Which record a row is: its source_id. Shippers up to 0.7.0-rc.5 named
    a gear sheet by its content alone (gear:<char>:<digest>), so a sheet worn
    again later reused the id of its first occurrence; their capture time
    (_time) tells those apart, and a retry of the same line still has the
    same time. Newer shippers put the capture time in the id."""
    sid = r.get("source_id")
    if not sid:
        return json.dumps(r, sort_keys=True)
    if sid.startswith("gear:") and sid.count(":") == 2 or _content_id(sid):
        return f"{sid}:{r.get('_time')}"
    return sid


def _content_id(sid: str) -> bool:
    """A snapshot id made of its content alone, no time: the bags
    (bags:<char>:<digest>), a quest set (quests:<char>:<source>:<digest>)
    and the roster's sheet (character:<char>:<digest>; Polestar's own is
    character:<char>:<logout epoch>). The same content seen again later (the
    game rewrote the file at logout, a run after a lost state.json) came
    under the same id, and the newest copy erased when it was first seen:
    quest evidence then dated a reward from the later copy (evidence
    property (a), tests/invariants/test_evidence.py). Keyed by `_time` too,
    each observation stays; a resend of one line still has its time. The
    same for every id of that form: Altoholic's modules and sheet
    (altoholic:<kind>:<char>:<digest>), the PvP rank (<source>:pvp:<char>:
    <digest>) and ForeverDB's quest kill pace (quest_kill_pace:<char>:
    <digest>, kill_speed:<char>:<digest> from the shippers of 0.13.5) and
    its trainer prices (trainer_prices:<char>:<digest>): a
    state seen again later (A, B, A) erased its first sighting (9 PvP rank
    observations of a real history read as 5)."""
    if sid.startswith(("bags:", "quests:", "altoholic:", "quest_kill_pace:", "kill_speed:", "trainer_prices:")):
        return True
    if ":pvp" in sid and sid.split(":", 2)[1:2] == ["pvp"]:
        return True
    if sid.startswith("character:"):
        return not sid.rpartition(":")[2].isdigit()
    return False


def stands_over(a: dict, b: dict) -> bool:
    """Whether copy `a` of a record stands over copy `b` of it. Decided by
    the two copies alone, never by which of them a store handed back first:

    1. the newer `_time`;
    2. on one time, the higher `rev`;
    3. on one time and rev, the copy that knows more: the one with more
       fields that hold a value (None and "" hold none). A copy that fills
       every field the other fills, and one more, always has the higher
       count, so a name present beats the same name absent;
    4. still level, the greater canonical JSON of the whole row (keys
       sorted, the form stores order two level rows by).

    Two copies level on all four are the same row. Until 2026-11-29 a tie on
    (time, rev) went to the copy read last: after a fresh install sent its
    history over rows the store already held (same ids and times, no rev,
    names the older shipper left out), 4,368 `records` rows, 26 `quests`
    rows and 1 `state` value changed with the load order, and VictoriaLogs
    (no order inside a page) gave a third answer."""
    ta, tb = (parse_t(a.get("_time")), num(a.get("rev"))), (parse_t(b.get("_time")), num(b.get("rev")))
    if ta != tb:
        return ta > tb
    return _knows(a) > _knows(b)


def _knows(r: dict) -> tuple:
    return sum(1 for v in r.values() if v is not None and v != ""), json.dumps(r, sort_keys=True, default=str)


def dedupe(rows: list[dict]) -> list[dict]:
    """One row per record (record_id), the copy that stands over the others
    (stands_over: the newest, then the highest rev, then the one that knows
    more, then by content): a timeout after the store wrote makes the
    shipper send lines twice, a growing record (the current level's split)
    comes again under the same key, and a fresh install sends its history
    again over the rows of the install before it."""
    best: dict[str, dict] = {}
    for r in rows:
        k = record_id(r)
        cur = best.get(k)
        if cur is None or stands_over(r, cur):
            best[k] = r
    return list(best.values())


# Which snapshot (a gear sheet, the bags, a character sheet) is the one in
# force, as LogsQL and as Python (snapshot_rank): one with an exact
# observation time before one whose time is only an upper bound or the
# run's clock (`at_basis`: its real time could be any time before, so it
# can't be shown newer than an exact one), then the newest, then the id, so
# two snapshots on one time give the same answer in either arrival order.
# Evidence properties (b) and (c), tests/invariants/test_evidence.py.
SNAPSHOT_SORT = "sort by (at_basis, _time desc, source_id desc)"


def snapshot_rank(r: dict) -> tuple:
    return (not r.get("at_basis"), parse_t(r.get("_time")), str(r.get("source_id") or ""))


def newest(rows: list[dict]) -> dict:
    """The row in force (snapshot_rank): the archive and the recent store
    each answer their own `limit 1`."""
    return max(rows, key=snapshot_rank, default={})


def part_rows(rows: list[dict], parts: tuple[str, ...]) -> dict[str, dict]:
    """{part: the row in force among those that carry it}: where each part
    of a snapshot source was last observed. A part no row carries is left
    out."""
    out: dict[str, dict] = {}
    for r in sorted(rows, key=snapshot_rank, reverse=True):
        for p in parts:
            if p not in out and r.get(p) not in (None, ""):
                out[p] = r
    return out


def newest_with(rows: list[dict], parts: tuple[str, ...]) -> dict:
    """newest(), with each of `parts` it doesn't carry taken from the newest
    row that does: a snapshot that lacks one (Syndicator's bank cache lost,
    a sheet without its money) doesn't erase it from an earlier complete
    one (evidence property (d)). A part no row carries stays absent:
    unknown, never empty (e). `part_at` is each part's own observation
    time ({part: _time}): a part taken from an older snapshot keeps that
    snapshot's time, never the newer row's (review 6)."""
    top = newest(rows)
    if not top:
        return {}
    out = dict(top)
    got = part_rows(rows, parts)
    for p, r in got.items():
        out[p] = r[p]
    out["part_at"] = {p: r.get("_time") for p, r in got.items()}
    return out


def in_force(read, head: str, fields: str, parts: tuple[str, ...]) -> list[dict]:
    """The rows that decide a snapshot source: the one in force
    (SNAPSHOT_SORT) and, for each part, the one in force among those that
    carry it (`part:*`). newest_with over these gives the same answer as
    over every snapshot ever sent.

    `read(query)` answers a LogsQL query (after the stream filter, if the
    reader adds it); `head` is the filter, `fields` the fields to keep (the
    parts among them). Review 6: the readers took a fixed window of the 10
    newest snapshots, so an eleventh partial one hid the last complete one:
    the page and the MCP lost the equipment, the bank and the money while
    the analysis, which reads every event, still had them. One query per
    part instead, however many partial snapshots came after."""
    tail = f"| fields {fields} | {SNAPSHOT_SORT} | limit 1"
    rows = list(read(f"{head} {tail}"))
    for p in parts:
        rows += read(f"{head} {p}:* {tail}")
    return rows


# The character sheet (wow-character, Polestar's logout sheet or the
# roster's) the hero line and the MCP read, after the character filter.
SHEET_FIELDS = ("_time, at_basis, source_id, level, xp, xp_max, money_copper, zone, race, class, faction, "
                "realm, resting, source")
SHEET_PARTS = ("money_copper",)
# Who the character is, from the newest sheet that says it: Altoholic's
# sheet (DataStore_Characters, source altoholic) carries the purse and XP
# but no class, race or side, and saves the same logout as Polestar's, often
# a second later; as the newest row it must not blank them (the hero line
# would then take Battle.net's, or none).
SHEET_IDENTITY = ("class", "race", "faction")


def sheet_rows(read, cf: str) -> list[dict]:
    """The character sheet's rows in force (in_force) for pick_sheet."""
    return in_force(read, f'feed:="wow-character" {cf} -kind:=played', SHEET_FIELDS, SHEET_PARTS + SHEET_IDENTITY)


def pick_sheet(rows: list[dict]) -> dict:
    """The character sheet in force; the money, class, race and side each
    from the newest sheet that has it."""
    return newest_with(rows, SHEET_PARTS + SHEET_IDENTITY)


def merge_rows(rows: list[dict], keys: tuple, ops: dict) -> list[dict]:
    """Stats rows from two stores (recent and archive) merged by `keys`."""
    out: dict[tuple, dict] = {}
    for r in rows:
        k = tuple(r.get(f, "") for f in keys)
        cur = out.get(k)
        if cur is None:
            out[k] = dict(r)
            continue
        for f, op in ops.items():
            a, b = cur.get(f), r.get(f)
            if b in (None, ""):
                continue
            if a in (None, ""):
                cur[f] = b
            elif op == "sum":
                cur[f] = str(num(a) + num(b))
            elif op == "max":
                cur[f] = a if num(a) >= num(b) else b
            elif op == "min":
                cur[f] = a if num(a) <= num(b) else b
            elif op == "maxtime":
                cur[f] = a if parse_t(a) >= parse_t(b) else b
            elif op == "mintime":
                cur[f] = a if parse_t(a) <= parse_t(b) else b
            elif op == "union":
                cur[f] = json.dumps(sorted(set(jlist(a)) | set(jlist(b))))
            elif op.startswith("row_max:"):  # row_max's JSON rows: the one with the higher field
                k = op.partition(":")[2]
                cur[f] = a if num(_jfield(a, k)) >= num(_jfield(b, k)) else b
    return list(out.values())


def _jfield(row: str, field: str):
    """One field of a row_max answer (a JSON object), None when it has none."""
    try:
        d = json.loads(row)
    except (TypeError, ValueError):
        return None
    return d.get(field) if isinstance(d, dict) else None


def tenant_headers(account_id: int) -> dict:
    """VictoriaLogs' tenant (AccountID, ProjectID 0) on every request to it:
    the store, not the query text, keeps one person's events from another's
    (wowstats.tenancy). Tenant 0 is the store's default, so a single-person
    install sees no difference."""
    return {"AccountID": str(int(account_id)), "ProjectID": "0"}


def env_account(env: dict) -> int:
    v = str(env.get("VL_ACCOUNT_ID", "0") or "0").strip()
    if not v.isdigit():
        raise ValueError(f"VL_ACCOUNT_ID={v!r}: a whole number (the VictoriaLogs tenant)")
    return int(v)


def tenant_of(env: dict, store=None) -> int:
    """The tenant a cache entry belongs to: the store's when one is given,
    else the settings'. Caches of player data key on it, so two people's
    characters of the same name never share an answer."""
    if store is not None and getattr(store, "account_id", None) is not None:
        return int(store.account_id)
    return env_account(env)


class Pool:
    """Keep-alive HTTP connections, one idle stack per origin, shared by every
    thread: each VictoriaMetrics and VictoriaLogs read borrows one, sends its
    GET and gives it back once the body is read. urlopen opened a connection
    and resolved the host name for every query: a build's ~350 queries a
    second were as many new connections and DNS lookups, and under that load
    the resolver flooded (2026-12-12). A reused connection resolves nothing.

    A server may close an idle connection at any time (VictoriaMetrics after
    a minute idle, its -http.idleConnTimeout): a borrowed connection that
    fails before any answer came back is dropped and the GET is sent once more
    on a new one. GETs only, so sending one twice is safe."""

    STALE = (http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionResetError,
             ConnectionAbortedError, BrokenPipeError)

    def __init__(self):
        self._idle: dict[tuple[str, str], list[http.client.HTTPConnection]] = {}
        self._lock = threading.Lock()
        self.opened = 0  # connections made, for the tests and the log

    def _new(self, scheme: str, netloc: str, timeout: float) -> http.client.HTTPConnection:
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        with self._lock:
            self.opened += 1
        return cls(netloc, timeout=timeout)

    def _take(self, key: tuple[str, str]) -> http.client.HTTPConnection | None:
        with self._lock:
            idle = self._idle.get(key)
            return idle.pop() if idle else None

    def _give(self, key: tuple[str, str], conn: http.client.HTTPConnection) -> None:
        with self._lock:
            self._idle.setdefault(key, []).append(conn)

    def get(self, url: str, timeout: float, headers: dict) -> tuple[int, bytes]:
        """(status, body) of a GET to `url`. Raises OSError (or
        http.client.HTTPException) when no answer came."""
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.netloc:
            raise ValueError(f"not an http(s) address: {url!r}")
        key = (u.scheme, u.netloc)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        hdrs = {"Host": u.netloc, "Connection": "keep-alive", **headers}
        reused = self._take(key)
        for conn in ([reused] if reused else []) + [None]:
            fresh = conn is None
            conn = conn or self._new(u.scheme, u.netloc, timeout)
            conn.timeout = timeout
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            try:
                conn.request("GET", path, headers=hdrs)
                r = conn.getresponse()
                body = r.read()
            except self.STALE:
                conn.close()
                if fresh:
                    raise
                continue  # the server closed it while idle: once more on a new one
            except BaseException:
                conn.close()
                raise
            if r.will_close:
                conn.close()
            else:
                self._give(key, conn)
            return r.status, body
        raise AssertionError("unreachable")

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, {}
        for conns in idle.values():
            for c in conns:
                c.close()


# The process' one pool: every store read goes through it (http_get).
POOL = Pool()
_ONCE_LOCK = threading.Lock()  # Store.read_once's depth count


def http_get(url: str, params: dict, timeout: int = QUERY_TIMEOUT, headers: dict | None = None) -> bytes:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    host = urllib.parse.urlsplit(url).hostname
    try:
        status, body = POOL.get(full, timeout, {"Accept": "application/json", **(headers or {})})
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise SourceError(f"{host}: {e}") from None
    if status >= 400:
        text = body.decode("utf-8", "replace")
        detail = text[:300].strip()
        if "not enough memory" in text:
            raise StoreOutOfMemory(f"{status} from {host}: not enough memory for {detail}")
        raise SourceError(f"{status} from {host}: {detail}")
    return body


@functools.lru_cache(maxsize=4096)
def read_scope(query: str) -> tuple[tuple[str, ...], ...]:
    """Which writes can change a read's rows, as eventstore.touched_after
    takes them: its top-level characters and feeds, ("*", feed) for a feed
    of every character, ("*",) for any row. A read the subset can't parse is
    ("*",). Every read past the event cache said ("*",), so the house's
    prices and the characters' list made 111 of 156 answers stale on any
    upload, a session's recorder rows included (#752)."""
    from .eventcache import norm_char
    from .logsql import Term, Unsupported, parse, top_terms

    try:
        where = parse(query).where
    except Unsupported:
        return (("*",),)
    chars = feeds = kinds = None
    for t in top_terms(where):
        if isinstance(t, Term) and t.op in ("eq", "in") and t.field in ("char", "feed", "kind"):
            vals = set(t.values[:1] if t.op == "eq" else t.values)
            if t.field == "char":
                vals = {norm_char(v) for v in vals}
                chars = vals if chars is None else chars & vals
            elif t.field == "feed":
                feeds = vals if feeds is None else feeds & vals
            else:
                kinds = vals if kinds is None else kinds & vals
    if chars is None and feeds is None:
        return (("*",),)
    if chars is None:
        if kinds is not None:  # one kind of a feed, every character's (ForeverDB's gear table, not its favor)
            return tuple(("*", f, k) for f in sorted(feeds) for k in sorted(kinds))
        return tuple(("*", f) for f in sorted(feeds))
    if feeds is None:
        return tuple((c,) for c in sorted(chars))
    if kinds is None:
        return tuple((c, f) for c in sorted(chars) for f in sorted(feeds))
    return tuple((c, f, k) for c in sorted(chars) for f in sorted(feeds) for k in sorted(kinds))


def paged_read(fetch, query: str, start: datetime, end: datetime, limit: int, depth: int = 0) -> list[dict]:
    """fetch(query, start, end, limit) is one VictoriaLogs request. When its
    answer fills `limit`, the range is read again in pages: for a filter
    (with at most a `fields` pipe), pages of VL_PAGE rows planned from the
    hourly count, each hour read once; for anything else (stats, sort), the
    range split in two and the halves merged by the caller, as before.

    The old way split every full answer in two from 2004 on: with the events
    in the last days, each split re-read the same full page, 243k rows for
    the 23k events of one character (2026-11-18).

    A full answer that can't be split further (under 2 s, or 24 halvings
    deep) raises IncompleteRead: a bounded read is whole or says it isn't.

    A stats read the store refuses for memory (StoreOutOfMemory) is read
    again in halves of its range the same way, the caller merging the
    halves' groups; past the same depth the refusal stands."""
    from .logsql import split_pipes

    try:
        rows = fetch(query, start, end, limit)
    except StoreOutOfMemory:
        parts = split_pipes(query)
        if not (len(parts) == 2 and parts[1].startswith("stats ")) or depth >= 24 \
                or end - start < timedelta(seconds=2):
            raise
        # A safety net, not the plan: a stats read that needs it has too
        # many groups for the store (the price reads did, grouped per scan).
        print(f"store: out of query memory over {iso(start)}..{iso(end)}, reading it in halves: "
              f"{parts[1][:200]}", file=sys.stderr, flush=True)
        mid = start + (end - start) / 2
        return (paged_read(fetch, query, start, mid, limit, depth + 1)
                + paged_read(fetch, query, mid + timedelta(microseconds=1), end, limit, depth + 1))
    if len(rows) < limit:
        return rows
    if depth >= 24 or end - start < timedelta(seconds=2):
        raise IncompleteRead({iso(start): len(rows)}, limit)
    del rows  # let the full page go before the next reads

    parts = split_pipes(query)
    rows_ = all(p.startswith("fields ") for p in parts[1:])
    # One stats pipe: its groups are at most its events, so a page of at
    # most `limit` events never fills either, and the caller merges the
    # pages' groups as it merged the halves. Halving re-read the dense
    # recent days at every depth: the house's 30-day prices (200,000 groups
    # over 20,000-row answers) were 1.8 million rows for 0.3 million, 7
    # reads of the same scans each (#752).
    stats_ = len(parts) == 2 and parts[1].startswith("stats ")
    if depth == 0 and (rows_ or stats_):
        page = VL_PAGE if rows_ else limit
        hist = {int(parse_t(r.get("_time")).timestamp()): int(num(r.get("n")))
                for r in fetch(f"{parts[0]} | stats by (_time:1h) count() as n", start, end, 100_000)
                if r.get("_time")}
        out: list[dict] = []
        for lo, hi, n in hour_pages(sorted(hist), hist, HOUR, page):
            a = max(start, datetime.fromtimestamp(lo, UTC))
            z = min(end, datetime.fromtimestamp(hi, UTC) - timedelta(microseconds=1))
            out += paged_read(fetch, query, a, z, page + 1 if n <= page else page, depth + 1)
        return out
    mid = start + (end - start) / 2
    return (paged_read(fetch, query, start, mid, limit, depth + 1)
            + paged_read(fetch, query, mid + timedelta(microseconds=1), end, limit, depth + 1))


def hour_pages(buckets: list[int], counts: dict[int, int], step: int, page: int) -> list[tuple[int, int, int]]:
    """Contiguous runs of `buckets` (start seconds, sorted) in ranges of at
    most `page` rows: [(lo, hi, rows)], hi exclusive. A range covers the
    buckets between its ends too, so their rows count. A bucket alone over
    `page` is its own range (the caller splits it finer)."""
    allb = sorted(counts)
    out: list[list[int]] = []
    for b in buckets:
        n = counts.get(b, 0)
        if out:
            lo, hi, rows = out[-1]
            between = sum(counts[x] for x in allb[bisect.bisect_left(allb, hi):bisect.bisect_left(allb, b)])
            if rows + between + n <= page:
                out[-1] = [lo, b + step, rows + between + n]
                continue
        out.append([b, b + step, n])
    return [(lo, hi, n) for lo, hi, n in out]


# Store.talent_readings' answers, per vm-wow, account and character: (the
# read of the exporter's they were worked out from and the UTC day, the
# readings). In memory only, replaced when vm-wow holds a newer read.
_TALENT_READINGS: dict[tuple, tuple] = {}
TALENT_READINGS_MAX = 512


class Store:
    """The events (VictoriaLogs, plus optionally an archive VictoriaLogs for
    older days, or the SQLite files: wowstats.eventstore; `vl_url` is
    either's location) and VictoriaMetrics, read only. Without
    VL_ARCHIVE_URL there is one store and it holds the whole history."""

    def __init__(self, vl_url: str, vl_archive_url: str = "", vm_url: str = "", logs_filter: str = "feed:wow-*",
                 hot_days: int = 89, profile_vm_url: str | None = None, account_id: int = 0):
        self.vl_url = vl_url.rstrip("/")
        # The VictoriaLogs tenant every logs request carries (tenant_headers).
        self.account_id = int(account_id)
        self.vl_archive_url = vl_archive_url.rstrip("/")
        if self.vl_archive_url and self.vl_url.startswith("sqlite:"):
            raise ValueError("VL_ARCHIVE_URL is VictoriaLogs' archive: the SQLite event store keeps every day in "
                             "its files (unset it)")
        self.vm_url = vm_url.rstrip("/")
        # Battle.net's character profile only (the look, the item level,
        # the talents): the owner allowed it in public (2026-11-18), so the
        # public view reads these from vm-wow and nothing else (no market).
        self.profile_vm_url = (vm_url if profile_vm_url is None else profile_vm_url).rstrip("/")
        self.stream = logs_filter
        self.hot_days = hot_days
        self._archive = {"checked": 0.0, "has_old": False, "error": None}
        self._archive_lock = threading.Lock()
        # A test's fake store answers vl() itself; the real one reads through the cache.
        self.use_cache = True
        # {character: when the exporter last read it}, as this process last
        # saw vm-wow answer (bnet_read_at): a time, no Battle.net data. When
        # vm-wow then fails, the answer is "as of" that read, never "not read".
        self._bnet_seen: dict[str, float] = {}
        # read_once's reuse of instant queries: None outside one.
        self._once: dict | None = None
        self._once_depth = 0

    # ------------------------------------------------------------ logs

    def vl_raw(self, base: str, query: str, start: datetime, end: datetime, limit: int = ROW_LIMIT) -> list[dict]:
        """One request to the event store at `base` (wowstats.eventstore:
        VictoriaLogs through the process' gate, VL_GATE, or a SQLite file),
        in this person's tenant."""
        from . import answerdeps, eventstore

        if answerdeps.active():
            # A read past the event cache: the rows its filter can hold
            # (read_scope; the archive's rows are the recent store's, older).
            loc = self.vl_url if base in (self.vl_url, getattr(self, "vl_archive_url", None)) else base
            for parts in read_scope(query):
                answerdeps.note_events(loc, self.account_id or 0, *parts)
        return eventstore.get(base).query(self.account_id, query, start, end, limit)

    def vl_paged(self, base: str, query: str, start: datetime, end: datetime, limit: int = ROW_LIMIT) -> list[dict]:
        """Like vl_raw, but an answer that fills the row limit is read again
        in pages, so years of history come back whole: no answer is ever
        silently cut at `limit` rows (paged_read)."""
        from . import eventstore

        if eventstore.get(base).kind == "sqlite":
            # The SQLite store works the whole answer out in one pass whatever
            # the limit: pages only read it again, each a pass of its own (#752).
            return self.vl_raw(base, query, start, end, sys.maxsize)
        return paged_read(lambda q, a, b, n: self.vl_raw(base, q, a, b, n), query, start, end, limit)

    def archive_status(self) -> tuple[bool, str | None]:
        """Whether the archive holds events older than the recent store's
        window, and the error when it didn't answer; checked every
        ARCHIVE_RECHECK_S, every ARCHIVE_RETRY_S after a failure."""
        if not self.vl_archive_url:
            return False, None
        st = self._archive
        with self._archive_lock:
            if time.time() - st["checked"] < (ARCHIVE_RETRY_S if st["error"] else ARCHIVE_RECHECK_S):
                return st["has_old"], st["error"]
            now = datetime.now(UTC)
            try:
                rows = self.vl_raw(self.vl_archive_url, f"{self.stream} | limit 1",
                                   HISTORY_START, now - timedelta(days=self.hot_days), 1)
                st.update(has_old=bool(rows), error=None)
            except SourceError as e:
                st.update(has_old=False, error=str(e))
            st["checked"] = time.time()
            return st["has_old"], st["error"]

    @property
    def cache(self):
        """The process' event cache for these stores (wowstats.eventcache)."""
        from . import eventcache

        return eventcache.shared(self)

    def vl(self, query: str, keys: tuple = (), ops: dict | None = None, limit: int = ROW_LIMIT) -> list[dict]:
        """A LogsQL query over the whole history. One character's queries
        are answered from the event cache (wowstats.eventcache), read once
        and then only what changed; the rest goes to VictoriaLogs
        (vl_direct)."""
        rows = self.cache.answer(query) if self.use_cache else None
        if rows is not None:
            return rows
        return self.vl_direct(query, keys, ops, limit)

    def vl_direct(self, query: str, keys: tuple = (), ops: dict | None = None, limit: int = ROW_LIMIT,
                  start: datetime | None = None, end: datetime | None = None) -> list[dict]:
        """A LogsQL query to VictoriaLogs over [start, end] (default the whole
        history). Raw rows are concatenated; stats rows (ops given) are
        merged by `keys` with each field's op (which is also what makes a
        split range add up)."""
        rows = self._split(lambda b, a, z: self.vl_paged(b, query, a, z, limit), start, end)
        if ops is None:
            return rows
        return merge_rows(rows, keys, ops)

    def vl_range(self, query: str, start: datetime, end: datetime, limit: int) -> list[dict]:
        """One page: the rows of [start, end], at most `limit` (one request
        per store the range reaches)."""
        return self._split(lambda b, a, z: self.vl_raw(b, query, a, z, limit), start, end)

    def _split(self, read, start: datetime | None, end: datetime | None) -> list[dict]:
        """read(base, start, end) on the recent store, and on the archive for
        the part of the range older than hot_days when it holds any.

        A range that reaches the archive's days while the archive doesn't
        answer (its check or its read) raises ArchiveUnavailable: never the
        recent store's rows alone as if they were the whole history
        (review 6). A range inside the recent days doesn't need it."""
        now = datetime.now(UTC)
        start, end = start or HISTORY_START, end or now
        cutoff = now - timedelta(days=self.hot_days)
        use_archive, err = self.archive_status()
        if err and start < cutoff:
            raise ArchiveUnavailable(err)
        if not use_archive:
            return read(self.vl_url, start, end)
        rows = read(self.vl_url, max(start, cutoff), end) if end >= cutoff else []
        if start < cutoff:
            try:
                rows = read(self.vl_archive_url, start, min(end, cutoff - timedelta(microseconds=1))) + rows
            except IncompleteRead:
                raise
            except SourceError as e:
                with self._archive_lock:
                    self._archive.update(error=str(e), checked=time.time())
                raise ArchiveUnavailable(str(e)) from None
        return rows

    def sources(self) -> dict:
        has_old, err = self.archive_status()
        archive = "off" if not self.vl_archive_url else (
            "unreachable" if err else ("used" if has_old else "not needed"))
        return {"archive": archive, "archive_after_days": self.hot_days}

    # ------------------------------------------------------------ metrics

    @contextmanager
    def read_once(self):
        """Inside it, each distinct instant query is sent to VictoriaMetrics
        once and its rows reused: a build of every answer (wowstats.prebuilt)
        asks the same few things per answer (the character's snapshot marker,
        its read time), so the set it makes sees one Battle.net read, and
        vm-wow gets one query per distinct read instead of one per answer.
        Nests; the reuse ends when the outermost one does."""
        with _ONCE_LOCK:
            self._once_depth = getattr(self, "_once_depth", 0) + 1
            if getattr(self, "_once", None) is None:
                self._once = {}
        try:
            yield self
        finally:
            with _ONCE_LOCK:
                self._once_depth -= 1
                if not self._once_depth:
                    self._once = None

    def _instant(self, base: str, q: str) -> list[dict]:
        from . import answerdeps

        memo = getattr(self, "_once", None)
        if memo is not None and (base, q) in memo:
            rows = copy.deepcopy(memo[(base, q)])
        else:
            body = json.loads(http_get(f"{base}/api/v1/query", {"query": q}))
            rows = body.get("data", {}).get("result", [])
            if memo is not None:
                memo[(base, q)] = copy.deepcopy(rows)
        # The answer being worked out read this: stale when it reads otherwise (prebuilt._vm_moved).
        answerdeps.note_vm(base, q, rows)
        return rows

    def vm_again(self, token: str) -> str:
        """A "vm:" token's digest now: its query asked again, past read_once."""
        from . import answerdeps

        base, _, q = token[3:].partition("|")
        body = json.loads(http_get(f"{base}/api/v1/query", {"query": q}))
        return answerdeps.vm_digest(body.get("data", {}).get("result", []))

    def vm_query(self, q: str) -> list[dict]:
        return self._instant(self.vm_url, q)

    def profile_query(self, q: str) -> list[dict]:
        """vm-wow for the character profile series (profile_vm_url)."""
        return self._instant(self.profile_vm_url, q)

    def vm_range(self, q: str, start: datetime, end: datetime, step: str) -> list[dict]:
        from . import answerdeps

        answerdeps.note_vm_range(self.vm_url)
        body = json.loads(http_get(f"{self.vm_url}/api/v1/query_range",
                                   {"query": q, "start": str(int(start.timestamp())),
                                    "end": str(int(end.timestamp())), "step": step}))
        return body.get("data", {}).get("result", [])

    # The exporter's per-character series (wowstats.exporter.PROFILE_SERIES
    # and the found flag): everything of Battle.net's the static sites carry.
    PROFILE_SERIES = ("wow_character_profile", "wow_character_customization", "wow_character_equipped",
                      "wow_character_profile_refreshed_timestamp_seconds", "wow_character_profile_found",
                      "wow_character_item_level", "wow_character_equipped_stat",
                      "wow_character_talent_points", "wow_character_talent_rank", "wow_character_achievement",
                      "wow_character_snapshot")

    def profile_sel(self, name: str = "") -> str:
        """The selector of this person's profile series: the exporter labels
        each with the account whose character it is (wowstats.exporter), so
        a friend reads their own characters' Battle.net data only, never a
        series another person's character name happens to match (security
        review 0.6.0 S1)."""
        acct = f"account_id={json.dumps(str(self.account_id))}"
        return f"{{character={json.dumps(name)},{acct}}}" if name else f"{{{acct}}}"

    def snapshot_info(self, name: str = "", query=None) -> dict[tuple, tuple[str, bool]]:
        """{(account_id, character): (snapshot, fallback)}: the exporter's
        newest complete read of each character (wowstats.exporter.SNAPSHOT,
        the marker whose value is the latest, among the snapshots that carry
        a refreshed time). The readers' 2-day window rides out an exporter
        restart, but it also keeps a series the exporter dropped (a talent
        gone in a respec, an emptied slot) for 2 days: `latest` keeps one
        snapshot's series only (review 3).

        Complete: the exporter writes the refreshed time only once every
        part has answered since it started. After a restart, a first read
        that fails half way makes a newer snapshot with some parts and no
        refreshed time; reading it would show no Battle.net data at all
        until the next full read. The last complete one (still in the
        window, older than 30 days never: bnet_read_at) is read instead,
        `fallback` True so the answer says how old it is. No complete one at
        all: the newest, as before (bnet_read_at is then None)."""
        query = query or self.profile_query
        sel = self.profile_sel(name)
        marks: dict[tuple, list[tuple[float, str]]] = {}
        for r in query(f"last_over_time(wow_character_snapshot{sel}[2d])"):
            m = r.get("metric") or {}
            if m.get("snapshot"):
                marks.setdefault((m.get("account_id"), m.get("character")), []).append(
                    (float((r.get("value") or [0, 0])[1]), m["snapshot"]))
        if not marks:
            return {}
        done = {((m := r.get("metric") or {}).get("account_id"), m.get("character"), m.get("snapshot"))
                for r in query(f"last_over_time(wow_character_profile_refreshed_timestamp_seconds{sel}[2d])")}
        out = {}
        for k, cands in marks.items():
            newest = max(cands)
            whole = [c for c in cands if (*k, c[1]) in done]
            pick = max(whole) if whole else newest
            out[k] = (pick[1], pick != newest)
        return out

    def snapshots(self, name: str = "", query=None) -> dict[tuple, str]:
        """{(account_id, character): snapshot} to read (snapshot_info)."""
        return {k: sid for k, (sid, _f) in self.snapshot_info(name, query).items()}

    def bnet_state(self, name: str) -> dict | None:
        """{as_of: the read shown (epoch s), fallback: True when a newer
        read is incomplete and the last complete one is shown} or None when
        there is no Battle.net read to show (bnet_read_at)."""
        at = self.bnet_read_at(name)
        if at is None:
            return None
        info = self.snapshot_info(name)
        return {"as_of": at, "fallback": any(f for (_a, c), (_s, f) in info.items() if c == name)}

    @staticmethod
    def latest(rows: list[dict], snaps: dict[tuple, str]) -> list[dict]:
        """The rows of each character's newest snapshot (Store.snapshots). A
        character with no marker (an exporter older than the marker) keeps
        every row, as before."""
        out = []
        for r in rows:
            m = r.get("metric") or {}
            k = (m.get("account_id"), m.get("character"))
            if k not in snaps or m.get("snapshot") == snaps[k]:
                out.append(r)
        return out

    def profile_now(self, q: str, name: str = "", query=None) -> list[dict]:
        """`q` (a last_over_time over the profile series) on the exporter's
        newest snapshot only."""
        query = query or self.profile_query
        return self.latest(query(q), self.snapshots(name, query))

    def bnet_read_at(self, name: str) -> float | None:
        """When the exporter last read this character from Battle.net (its
        refreshed series), or None when it never did or that was 30 days ago
        or more: Blizzard's terms cap API data at 30 days, so a value older
        than that is never shown, whatever a store still holds."""
        rows = self.profile_now(
            f"last_over_time(wow_character_profile_refreshed_timestamp_seconds{self.profile_sel(name)}[2d])", name)
        if not rows:
            return None
        at = max(float((r.get("value") or [0, 0])[1]) for r in rows)
        if time.time() - at >= BNET_KEEP_S:
            return None
        self._bnet_seen[name] = at
        return at

    def bnet_last_read(self, name: str) -> float | None:
        """The last read bnet_read_at saw while vm-wow answered, for an
        answer made while it doesn't: a failed read is stale or an error,
        never "Battle.net hasn't read this character" (#92). None when this
        process never saw one (or it is 30 days old: Blizzard's cap)."""
        at = getattr(self, "_bnet_seen", {}).get(name)
        return at if at is not None and time.time() - at < BNET_KEEP_S else None

    def profile_fingerprint(self) -> str:
        """A hash of every profile, appearance and equipment value vm-wow
        holds now, as character_look reads them (last value over 2 days).
        It moves when the exporter's daily refresh changes or drops one, so
        the publisher rebuilds then: game events alone don't say so. "" when
        there is no vm-wow; raises SourceError when it doesn't answer."""
        if not self.profile_vm_url:
            return ""
        rows = []
        for name in self.PROFILE_SERIES:
            for r in self.profile_query(f"last_over_time({name}{self.profile_sel()}[2d])"):
                rows.append([name, sorted((r.get("metric") or {}).items()), (r.get("value") or [None, None])[1]])
        rows.sort(key=lambda r: json.dumps(r))
        return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]

    def character_armory(self, name: str) -> dict:
        """What else the armory shows, from the exporter's gauges (gone with
        the rest of Battle.net's after 30 days): {"item_level": Blizzard's
        equipped item level or None}. Empty without vm-wow. No render: the
        page's picture is our own (wowstats.armory)."""
        out: dict = {"item_level": None}
        if not self.profile_vm_url:
            return out
        for r in self.profile_now(f"last_over_time(wow_character_item_level{self.profile_sel(name)}[2d])", name):
            if (r.get("metric") or {}).get("kind") == "equipped":
                out["item_level"] = float(r["value"][1])
        return out

    def character_equipment(self, name: str) -> dict:
        """What Battle.net says a character wears, from the exporter's gauges
        (read live, never kept: 23 days in vm-wow): {slot type ("back"):
        {"item_id", "stats": {"INTELLECT": 5, ...}}}, for scoring a worn
        random-suffix item on its real stats (wowstats.gear.worn.worn_stats).
        Empty without vm-wow."""
        if not self.profile_vm_url or self.bnet_read_at(name) is None:
            return {}
        sel = self.profile_sel(name)
        snaps = self.snapshots(name)
        out: dict = {}
        for r in self.latest(self.profile_query(f"last_over_time(wow_character_equipped{sel}[2d])"), snaps):
            slot = (r.get("metric") or {}).get("slot")
            if slot:
                out[slot] = {"item_id": int(float(r["value"][1])), "stats": {}}
        for r in self.latest(self.profile_query(f"last_over_time(wow_character_equipped_stat{sel}[2d])"), snaps):
            m = r.get("metric") or {}
            if m.get("slot") in out and m.get("stat"):
                out[m["slot"]]["stats"][m["stat"]] = float(r["value"][1])
        return out

    def character_talents(self, name: str) -> dict | None:
        """Battle.net's talents for a character, from the exporter's gauges in
        vm-wow (23 days there, read every 2 hours; never copied into a store
        that keeps them longer): {"trees": [{tree, points}] in the game's
        order, "ranks": [{spell, rank, name}], "refreshed"}, or None when
        vm-wow holds none."""
        if not self.profile_vm_url:
            return None
        snaps = self.snapshots(name)

        def q(query: str) -> list[dict]:
            return self.latest(self.profile_query(query), snaps)

        sel = self.profile_sel(name)
        pts = q(f"last_over_time(wow_character_talent_points{sel}[2d])")
        if not pts:
            return None
        rows = q(f"last_over_time(wow_character_talent_rank{sel}[2d])")
        when = q(f"last_over_time(wow_character_profile_refreshed_timestamp_seconds{sel}[2d])")
        trees = sorted(({"tree": r["metric"].get("tree"), "points": int(float(r["value"][1])),
                         "order": int(r["metric"].get("order") or 0)} for r in pts if r.get("metric", {}).get("tree")),
                       key=lambda t: t["order"])
        ranks = sorted(({"spell": int(r["metric"]["spell_id"]), "rank": int(float(r["value"][1])),
                         "name": r["metric"].get("talent") or None}
                        for r in rows if str(r.get("metric", {}).get("spell_id", "")).isdigit()),
                       key=lambda x: x["spell"])
        return {"trees": [{"tree": t["tree"], "points": t["points"]} for t in trees], "ranks": ranks,
                "refreshed": iso(datetime.fromtimestamp(float(when[0]["value"][1]), UTC)) if when else None}

    def profile_range(self, q: str, start: datetime, end: datetime, step: str) -> list[dict]:
        """vm-wow over time (query_range) for the character profile series."""
        from . import answerdeps

        answerdeps.note_vm_range(self.profile_vm_url)
        body = json.loads(http_get(f"{self.profile_vm_url}/api/v1/query_range",
                                   {"query": q, "start": str(int(start.timestamp())),
                                    "end": str(int(end.timestamp())), "step": step}))
        return body.get("data", {}).get("result", [])

    # The talent history's window: vm-wow keeps 23 days (Blizzard's 30-day
    # cap, less VictoriaMetrics' merge delay), so 3 weeks are always whole.
    TALENT_HISTORY_DAYS = 21

    def talent_reads_mark(self) -> str:
        """When the exporter last read each character's talents (the
        specializations part's refreshed series, as talent_read_at), as one
        digest: the page's set holds the talent history, built again when
        a read comes in (ui.App.data_mark). "" without vm-wow; raises
        SourceError when it doesn't answer."""
        if not self.profile_vm_url:
            return ""
        sel = self.profile_sel()
        rows = self.profile_query("last_over_time(wow_character_part_refreshed_timestamp_seconds"
                                  + sel[:-1] + ',part="specializations"}[2d])')
        out = sorted([(r.get("metric") or {}).get("character"), (r.get("value") or [None, None])[1]] for r in rows)
        return hashlib.sha256(json.dumps(out).encode()).hexdigest()[:16]

    def talent_read_at(self, name: str) -> float | None:
        """When the exporter last read the character's talents from
        Battle.net, as vm-wow holds it (the specializations part's refreshed
        series; the character's own for an exporter before it had one), or
        None when it holds neither. One instant query: what talent_readings
        keys its reuse on."""
        sel = self.profile_sel(name)
        for series in ("wow_character_part_refreshed_timestamp_seconds" + sel[:-1] + ',part="specializations"}',
                       "wow_character_profile_refreshed_timestamp_seconds" + sel):
            rows = self.profile_query(f"last_over_time({series}[2d])")
            if rows:
                return max(float((r.get("value") or [0, 0])[1]) for r in rows)
        return None

    # The exporter reads a character's /specializations every 2 hours
    # (wowstats.exporter INTERVALS["profile"]): a window between two reads
    # wider than that plus a late read means reads were missed (the exporter,
    # Battle.net or vm-wow was down), and the reading says so.
    TALENT_READ_S = 7200
    TALENT_OUTAGE_S = 3 * 3600

    def talent_readings(self, name: str, days: int = TALENT_HISTORY_DAYS,
                        now: datetime | None = None) -> list[dict]:
        """The builds vm-wow held over the last `days`, one reading per
        change of build, oldest first: [{"t", "window_start", "window_s",
        "outage", "until", "trees": [{tree, points, order}], "ranks": {key:
        {spell, name, rank}}}]. `t` is the first Battle.net read that showed
        the build and `until` the last one that still did: the build was in
        force from `t` to `until`. It was changed into somewhere between
        `window_start` (the last read that showed the build before; None on
        the oldest reading: already there) and `t`: 2 hours apart while the
        exporter is up, wider across an outage (`outage`, over 3 hours).
        Read from the exporter's own series in vm-wow, the server's own
        store of Battle.net's data (23 days, under Blizzard's 30), and never
        from Battle.net: the exporter alone calls it, every 2 hours, and
        pushes the build every minute, so the series themselves are the
        history (owner, 2026-11-20). Copied to no log store and no file but
        the sealed bundle, which is rebuilt from here every day at least
        (wowstats.publish; its page drops them when older than the 23 days).

        Asked often (a private page, a tool), worked out once: the readings
        of a character are reused in this process until vm-wow holds a newer
        read of its talents (talent_read_at, one instant query a call; it
        moves every 2 hours at most) or the UTC day turns (the window
        slides), so the three range reads run once per read of the
        exporter's. With no read time in vm-wow, or with `now` given,
        nothing is reused.

        Sampled hourly over a 3-minute window (the push is every minute): a
        respec's dropped talents leave their series at once, so a sample is
        the build of the read before it. Each sample is dated by the read it
        shows, the specializations part's own refreshed series; one without
        that series (an exporter before it had one) was read at most 2 hours
        before the sample, and its window is that much wider. A sample taken
        while a read lands can hold both builds: one whose ranks don't add up
        to its points (Classic: every point is one rank) and that is like
        neither the sample before it nor the one after is passed over. An
        hour with nothing (the exporter or vm-wow down) is no reading, never
        an empty build."""
        if not self.profile_vm_url:
            return []
        end = now or datetime.now(UTC)
        start = end - timedelta(days=days)
        sel = self.profile_sel(name)
        memo = (self.profile_vm_url, str(self.account_id), name, days)
        stamp = (self.talent_read_at(name), end.strftime("%Y-%m-%d")) if now is None else (None, "")
        have = _TALENT_READINGS.get(memo)
        if stamp[0] is not None and have is not None and have[0] == stamp:
            from . import answerdeps

            answerdeps.note_vm_range(self.profile_vm_url)  # the reads it stands for, as when read
            return copy.deepcopy(have[1])
        pts = self.profile_range(f"last_over_time(wow_character_talent_points{sel}[3m])", start, end, "1h")
        if not pts:
            return []
        rks = self.profile_range(f"last_over_time(wow_character_talent_rank{sel}[3m])", start, end, "1h")
        part = sel[:-1] + ',part="specializations"}'
        read_at = {int(float(ts)): float(v)
                   for r in self.profile_range(
                       f"last_over_time(wow_character_part_refreshed_timestamp_seconds{part}[3m])", start, end, "1h")
                   for ts, v in r.get("values") or []}
        at: dict[int, dict] = {}
        for r in pts:
            m = r.get("metric") or {}
            if not m.get("tree"):
                continue
            for ts, v in r.get("values") or []:
                s = at.setdefault(int(float(ts)), {"trees": {}, "ranks": {}})
                s["trees"][m["tree"]] = {"tree": m["tree"], "points": int(float(v)),
                                         "order": int(m.get("order") or 0)}
        for r in rks:
            m = r.get("metric") or {}
            spell = str(m.get("spell_id") or "")
            if not spell.isdigit():
                continue
            # By the talent's name: a classic talent's ranks are different
            # spells, so a rank gained can change the series' spell id.
            key = (m.get("talent") or "").strip().lower() or spell
            for ts, v in r.get("values") or []:
                s = at.get(int(float(ts)))
                if s is None:
                    continue  # no points then: not a whole read
                rank = int(float(v))
                if rank > s["ranks"].get(key, {}).get("rank", 0):
                    s["ranks"][key] = {"spell": int(spell), "name": m.get("talent") or None, "rank": rank}

        def whole(s: dict) -> bool:
            return sum(t["points"] for t in s["trees"].values()) == sum(x["rank"] for x in s["ranks"].values())

        def build_of(s: dict) -> tuple:
            return (tuple(sorted((t["tree"], t["points"]) for t in s["trees"].values())),
                    tuple(sorted((k, x["rank"]) for k, x in s["ranks"].items())))

        # A sample in the 3 minutes after a read holds both builds (the new
        # trees, the old talents too): its ranks don't add up, and it is like
        # neither the sample before nor the one after. A build whose ranks
        # never add up (a talent Battle.net doesn't list) is seen sample
        # after sample, and stays.
        times, samples = sorted(at), []
        for i, ts in enumerate(times):
            if not whole(at[ts]) and len(times) > 1:
                mine = build_of(at[ts])
                before = build_of(at[samples[-1]]) if samples else None
                after = build_of(at[times[i + 1]]) if i + 1 < len(times) else None
                just_read = read_at.get(ts) is not None and 0 <= ts - read_at[ts] <= 180
                if mine != before and (mine != after if after is not None else just_read):
                    continue
            samples.append(ts)
        spans: list[dict] = []  # one per run of samples showing the same build
        for ts in samples:
            s = at[ts]
            build = build_of(s)
            # The read the sample shows: no later than the sample, no earlier than one interval before it.
            read = read_at.get(ts)
            lo, hi = (read, read) if read is not None and read <= ts else (ts - self.TALENT_READ_S, float(ts))
            if spans and spans[-1]["build"] == build:
                spans[-1]["until"] = max(spans[-1]["until"], lo)
            else:
                spans.append({"build": build, "from": hi, "until": max(lo, hi), "s": s})
        out = []
        for prev, sp in zip([None, *spans], spans, strict=False):
            # A build read again after another one starts no earlier than that one's last read.
            w0 = min(prev["until"], sp["from"]) if prev else None
            out.append({"t": iso(datetime.fromtimestamp(sp["from"], UTC)),
                        "window_start": iso(datetime.fromtimestamp(w0, UTC)) if prev else None,
                        "window_s": int(sp["from"] - w0) if prev else None,
                        "outage": bool(prev) and sp["from"] - w0 > self.TALENT_OUTAGE_S,
                        "until": iso(datetime.fromtimestamp(sp["until"], UTC)),
                        "trees": sorted(sp["s"]["trees"].values(), key=lambda t: t["order"]),
                        "ranks": sp["s"]["ranks"]})
        if stamp[0] is not None:
            if len(_TALENT_READINGS) >= TALENT_READINGS_MAX:
                _TALENT_READINGS.clear()
            _TALENT_READINGS[memo] = (stamp, copy.deepcopy(out))
        return out

    def character_profile(self, name: str) -> dict | None:
        """Sex and guild as Battle.net's profile gives them (owner,
        2026-11-20: the API, not an addon), from the exporter's gauges in
        vm-wow (23 days, refreshed every 2 hours): {"sex": "male"|"female"|None,
        "guild": name or None, "guild_known": whether Battle.net said (a
        name, or no guild), "class", "race", "faction", "level" (for what
        the addons didn't send), "refreshed"}, or None when vm-wow holds no
        profile for the character read in the last 30 days (no Battle.net
        client, or the API doesn't know it): the page then says neither. A
        profile series from an exporter older than `in_guild` leaves the
        guild unknown, one older than `class_id` the class."""
        if not self.profile_vm_url:
            return None
        sel = self.profile_sel(name)
        prof = self.profile_now(f"last_over_time(wow_character_profile{sel}[2d])", name)
        if not prof:
            return None
        best = max(prof, key=lambda r: float((r.get("value") or [0, 0])[1]))
        m = best.get("metric") or {}
        when = self.bnet_read_at(name)
        if when is None:
            return None  # never read, or 30 days ago: Blizzard's cap
        sex = m.get("gender") if m.get("gender") in ("male", "female") else None
        guild = m.get("guild") or None
        level = float((best.get("value") or [0, 0])[1])
        return {"sex": sex, "guild": guild, "guild_known": bool(guild) or m.get("in_guild") == "false",
                # For what the addons didn't send (wowstats.views.fill_from_battlenet).
                "class": BNET_CLASSES.get(m.get("class_id") or ""), "race": BNET_RACES.get(m.get("race_id") or ""),
                "faction": (m.get("faction") or "").title() or None, "level": int(level) if level > 0 else None,
                "refreshed": iso(datetime.fromtimestamp(when, UTC))}

    def account_achievements(self) -> dict[int, str] | None:
        """Every achievement any of this person's characters completed, as
        Battle.net's /achievements gives them (the exporter's gauges in
        vm-wow, 23 days): {achievement id: when}, the earliest of the
        characters'. None without vm-wow, or when the exporter never read
        /achievements for the account (no wow_character_achievements_read:
        an older exporter, or the API failed): Legacy points then read
        "unknown", never 0. {} only when Battle.net answered with none."""
        if not self.profile_vm_url:
            return None
        sel = self.profile_sel()
        snaps = self.snapshots()
        if not self.latest(self.profile_query(f"last_over_time(wow_character_achievements_read{sel}[2d])"), snaps):
            return None
        out: dict[int, float] = {}
        for r in self.latest(self.profile_query(f"last_over_time(wow_character_achievement{sel}[2d])"), snaps):
            aid = str((r.get("metric") or {}).get("achievement_id") or "")
            if aid.isdigit():
                t = float(r["value"][1])
                out[int(aid)] = min(out.get(int(aid), t), t)
        return {k: iso(datetime.fromtimestamp(v, UTC)) for k, v in out.items()}

    def character_look(self, name: str) -> dict | None:
        """The look Battle.net's profile API gives for a character, from the
        exporter's gauges in vm-wow (kept 23 days there, refreshed daily):
        {"options": [{optionId, choiceId}], "gender", "refreshed"}, or None
        when the API doesn't know the character (or there is no vm-wow)."""
        if not self.vm_url:
            return None
        sel = self.profile_sel(name)
        snaps = self.snapshots(name, self.vm_query)

        def q(query: str) -> list[dict]:
            return self.latest(self.vm_query(query), snaps)

        opts = q(f"last_over_time(wow_character_customization{sel}[2d])")
        if not opts:
            return None
        prof = q(f"last_over_time(wow_character_profile{sel}[2d])")
        when = q(f"last_over_time(wow_character_profile_refreshed_timestamp_seconds{sel}[2d])")
        out = {"source": "battle.net", "gender": None, "refreshed": None,
               "options": sorted(({"optionId": int(r["metric"]["option_id"]), "choiceId": int(float(r["value"][1]))}
                                  for r in opts if r.get("metric", {}).get("option_id")),
                                 key=lambda o: o["optionId"])}
        if prof:
            out["gender"] = prof[0].get("metric", {}).get("gender") or None
        if when:
            out["refreshed"] = iso(datetime.fromtimestamp(float(when[0]["value"][1]), UTC))
        return out
