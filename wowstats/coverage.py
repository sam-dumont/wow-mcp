"""What an answer stood on: one small value per source (review 4).

An empty list or a 0 reads as "never happened" unless the answer says the
source behind it was off. Every character answer (the page's /api/char, the
journal, each MCP tool on one character, query_metric and play_sql) carries
one `coverage`:

    {source: {"state": ..., "as_of": iso?, "gaps": [...]?, "fix": str?}}

Sources: `recorder` (Polestar's Recorder: sessions, zones, deaths, loot),
`polestar` (the level splits and logout sheets), `gear` (Syndicator's gear
sheet and bags: two kinds of wowstats.missing's list), `quests` (Questie or Altoholic: quests done before installing),
`prices` (Auctionator, the account's), `battlenet` (the exporter's read) and
`combatlog` (the game's own combat log, optional and off by default: the
fights, so damage, dps and the combat log's kill speed; see combatlog()).

States:
- complete: it arrived, and no hole was found in it (only the Recorder's
  play and Battle.net's read are looked at for one);
- partial: it arrived with a hole: play the Recorder missed (`gaps`), the
  Recorder switched off now, Battle.net shown from an older complete read,
  one of a source's kinds without the other (the gear sheet before the
  bags), or a snapshot part with no kind's signal yet (a character sheet
  before the first level split);
- unavailable: nothing arrived (or no exporter here); `fix` is the one
  thing that brings it (wowstats.missing's list, the same the pages show);
- unknown: the store didn't answer, so nothing can be said.

`gear` and `polestar` also carry `parts`: {part: iso} for each part of
their snapshots (the equipped `items`, the `bags`, the `bank`; the logout
sheet's `money_copper`), each the time of the snapshot it was read from.
A newer snapshot that lacks a part leaves it to an older one, and the part
keeps that older time, so an answer can say "the bank as of a week ago"
(review 6). A part no snapshot carries is left out: unknown.

Everything is derived from what is stored, never assumed: `as_of` is the
newest record, a gap is a finished level whose Polestar split (the game's
played time) is longer than the Recorder's sessions in it (without Polestar
the Recorder reads complete, as far as anyone can tell). Polestar's own gap
is a finished level after its first split with no split at all
(polestar_gaps): `partial`, its `gaps` [{level}]. Nothing new is stored.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from wowstats import missing
from wowstats.stores import opt_num, parse_t, split_sessions

# Source -> the kind in steps.json's list (wowstats.missing): its signals
# date the source, its fix is the one action that brings it.
# A source made of two kinds (the gear sheet and the bags) is complete with
# both, partial with one.
KINDS = {"recorder": ("play",), "polestar": ("levels",), "gear": ("gear", "bags"), "quests": ("quests",),
         "prices": ("prices",)}
STATES = ("complete", "partial", "unavailable", "unknown")
SOURCES = (*KINDS, "battlenet", "combatlog")

# Smaller differences between a level's played time and the Recorder's are
# its own rounding (a chunk's last seconds, a crash before the logout).
GAP_MIN_S = 15 * 60
GAP_SHARE = 0.10  # nor under a tenth of the level's time


def a_gap(off_s: float, of_s: float | None = None) -> bool:
    """Play a source missed that is a hole, not its rounding: GAP_MIN_S at
    least and, when it is a share of a span (`of_s`: the Recorder's off time
    is the level's played time less what it saw, so its rounding grows with
    the level), GAP_SHARE of it too."""
    return off_s >= GAP_MIN_S and (of_s is None or off_s >= GAP_SHARE * of_s)
RECORDER_OFF_FIX = "Type /psrec on once in game, then /reload."
BNET_NEVER = "Battle.net reads each character within 2 hours of its first upload."
BNET_DOWN = "Battle.net's store didn't answer: this is its last read. It comes back on its own."


def entry(state: str, as_of=None, gaps: list | None = None, fix: str | None = None) -> dict:
    out: dict = {"state": state}
    if as_of:
        out["as_of"] = as_of
    if gaps:
        out["gaps"] = gaps
    if fix:
        out["fix"] = fix
    return out


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(v) -> float | None:
    t = parse_t(v)
    return None if t.year == 1 else t.timestamp()


# ---------------------------------------------------------------- Recorder gaps


def recorder_gaps(spans: list[tuple[float, float]], levels: list[dict]) -> list[dict]:
    """Play the Recorder missed, oldest first: [{level, from, to, off_s}].

    Polestar's split for a level is the game's own played time in it, and
    its `_time` the ding that ended it (docs/contract.md), so the level ran
    from the previous split's ding to this one's. The Recorder's sessions
    (`spans`, unix seconds) cover part of that window; the rest, when it is
    over GAP_MIN_S and GAP_SHARE of the level's time, is play with the
    Recorder off: an evening it never saw, or the part of one after a
    /psrec off. Exact, no estimate: both times come from the game. Only
    whole levels the Recorder was already on for (a `partial` split, or a
    level that began before its first record, is the journal's "Recorder on
    since" already); the level in play has no split yet."""
    if not spans:
        return []
    first = spans[0][0]
    rows = sorted(((t, n, r) for r in levels if (t := _ts(r.get("_time"))) is not None
                   and (n := opt_num(r.get("level"))) is not None), key=lambda x: x[0])
    out = []
    for (t0, n0, _a), (t1, n1, b) in zip(rows, rows[1:], strict=False):
        if n1 != n0 + 1 or t0 < first or str(b.get("partial")).lower() == "true":
            continue
        played = opt_num(b.get("seconds")) or 0
        seen = sum(max(0.0, min(e, t1) - max(s, t0)) for s, e in spans)
        off = played - seen
        if a_gap(off, played):
            out.append({"level": int(n1), "from": _iso(t0), "to": _iso(t1), "off_s": int(off)})
    return out


def polestar_gaps(split_levels, reached) -> list[dict]:
    """Finished levels Polestar has no split for, oldest first: [{level}].

    Polestar writes a split at each ding (docs/contract.md), so every level
    after its first split and before `reached` (the highest level known, the
    one in play) has one once Polestar was on; one without it was lost, and
    any count over the climb misses that level. The levels before its first
    split are before it was installed, and the level in play has none yet."""
    have = {int(n) for n in split_levels if n is not None}
    if not have or reached is None:
        return []
    return [{"level": lv} for lv in range(min(have) + 1, int(reached)) if lv not in have]


def attach(gaps: list[dict], spans: list[tuple[float, float]]) -> dict[int, dict]:
    """{index of a span: {off_s, levels}}: each gap goes to the newest
    Recorder session inside its level's window (the one a player reads
    first), so a gap is said once, never on every session of a long level;
    two levels' gaps on one session add up."""
    out: dict[int, dict] = {}
    for g in gaps:
        a, b = _ts(g["from"]) or 0, _ts(g["to"]) or 0
        inside = [i for i, (s, e) in enumerate(spans) if s < b and a < e]
        if inside:
            m = out.setdefault(max(inside, key=lambda i: spans[i][0]), {"off_s": 0, "levels": []})
            m["off_s"] += g["off_s"]
            m["levels"].append(g["level"])
    return out


# ---------------------------------------------------------------- the value


def _newest(times: dict, sigs) -> str | None:
    got = [times[s] for s in sigs if times.get(s)]
    return max(got, key=parse_t) if got else None


def build(snap: dict, char: str, gaps: list[dict] | None = None, bnet: dict | str | None = None,
          splits_missing: list[dict] | None = None) -> dict:
    """The coverage of one character from missing.snapshot (what arrived,
    when, the setup report), the Recorder's gaps (recorder_gaps), the
    finished levels without a Polestar split (polestar_gaps) and the
    Battle.net state: a dict from Store.bnet_state ({as_of epoch, fallback}),
    {} when the exporter never read the character, None when this server has
    no exporter, {error, as_of} or "unknown" when vm-wow didn't answer
    (bnet_of)."""
    who = missing.norm(char)
    gone = {i: m for m in missing.for_char(snap, char) for i in m.get("ids") or [m["id"]]}
    last = snap.get("last") or {}
    mine, acct = last.get(who) or {}, last.get("") or {}
    rep = snap.get("setup")
    out: dict = {}
    by_id = {k["id"]: k for k in missing.kinds()}
    for src, kids in KINDS.items():
        known = [by_id[k] for k in kids if k in by_id]
        if not known:
            continue
        if "nothing" in gone:
            out[src] = entry("unavailable", fix=gone["nothing"]["fix"])
            continue
        lacking = [k for k in known if k["id"] in gone]
        here = [k for k in known if k["id"] not in gone]
        if not here:
            out[src] = entry("unavailable", fix=gone[lacking[0]["id"]]["fix"])
            continue
        at = _newest(acct if here[0].get("scope") == "account" else mine, [s for k in here for s in k["signals"]])
        out[src] = entry("partial", at, fix=gone[lacking[0]["id"]]["fix"]) if lacking else entry("complete", at)
    rec = out.get("recorder")
    if rec and rec["state"] == "complete":
        if gaps:
            out["recorder"] = entry("partial", rec.get("as_of"), gaps, RECORDER_OFF_FIX)
        elif rep and rep.get("recorder_on") is False:
            out["recorder"] = entry("partial", rec.get("as_of"), fix=RECORDER_OFF_FIX)
    pol = out.get("polestar")
    if pol and pol["state"] == "complete" and splits_missing:
        out["polestar"] = entry("partial", pol.get("as_of"), splits_missing)
    out["battlenet"] = battlenet(bnet)
    return out


def battlenet(bnet: dict | str | None) -> dict:
    if bnet == "unknown":
        return entry("unknown")
    if isinstance(bnet, dict) and bnet.get("error"):  # vm-wow failed after a read this process saw
        return entry("unavailable", _iso(float(bnet["as_of"])), fix=BNET_DOWN)
    if bnet is None:
        return entry("unavailable")  # no exporter here: nothing a player can do about it
    if not bnet:
        return entry("unavailable", fix=BNET_NEVER)
    at = _iso(float(bnet["as_of"]))
    return entry("partial" if bnet.get("fallback") else "complete", at)


# The Equipment line's threshold: one Battle.net refresh (2 h) and a bit,
# the same as the full view's bnetStale (web/app.js).
BNET_STALE_S = 3 * 3600


def public(cov: dict | None, now: float | None = None) -> dict:
    """The public view's coverage (owner, 2026-11-22): a state per source its
    page draws a line for, never a time, a gap or a level. That is
    Battle.net alone: the public page shows its equipment, and no count the
    Recorder makes (no deaths, journal, kills or quests), so the Recorder's
    state stays on the server. `partial` here is the full view's Equipment
    line (an older complete read, or one read over BNET_STALE_S ago), judged
    when the bundle is built: the public page can't age a time it doesn't
    have."""
    b = (cov or {}).get("battlenet") or {}
    state = b.get("state") if b.get("state") in STATES else "unknown"
    if state == "complete" and b.get("as_of"):
        t = _ts(b["as_of"])
        if t is not None and (time.time() if now is None else now) - t > BNET_STALE_S:
            state = "partial"
    return {"battlenet": state}


def unknown() -> dict:
    """The store didn't answer: nothing can be said about any source."""
    return {s: entry("unknown") for s in SOURCES}


def bnet_of(store, char: str) -> dict | str | None:
    """build()'s `bnet` from a Store: None without vm-wow; when it doesn't
    answer, {error, as_of} of the last read this process saw, else
    "unknown". Never {} (never read) for an error (#92)."""
    from wowstats.stores import SourceError

    if not getattr(store, "profile_vm_url", None):
        return None
    try:
        return store.bnet_state(char) or {}
    except (SourceError, OSError, ValueError):
        last = store.bnet_last_read(char) if hasattr(store, "bnet_last_read") else None
        return {"error": True, "as_of": last} if last is not None else "unknown"


# ---------------------------------------------------------------- the combat log

# The game writes Logs/WoWCombatLog*.txt only while combat logging is on (off
# by default, no addon needed: /combatlog; ForeverDB's Live mode is one
# optional way), and the damage only with Advanced Combat Logging on (the
# advancedCombatLogging setting, which the real client keeps in
# WTF/Config.wtf). The shipper reads every layout a real log has shown and
# sends a fight it can't read without damage (`unparsed`, and the log's
# `layout` header).
COMBATLOG_FIX = ("Type /combatlog in game to turn the combat log on, and /console advancedCombatLogging 1 once "
                 "for the damage numbers; no addon needed (ForeverDB's Live mode is one optional way).")
ADVANCED_FIX = ("The combat log has no damage numbers: type /console advancedCombatLogging 1 once in game "
                "(Advanced Combat Logging).")
LAYOUT_FIX = "The combat log's layout is one this shipper doesn't read: update the shipper."
# A Recorder kill is the combat log's when it falls in a fight: from a few
# seconds before its first hit to the gap (6 s) and a few more after its last.
KILL_BEFORE_S, KILL_AFTER_S = 5.0, 11.0


def combatlog(fights: list[tuple], kills: list[float]) -> dict:
    """The combat log's coverage from the fights (t_start, t_end, unparsed,
    layout) and the Recorder's kill times (unix seconds):
    - unavailable: no fight at all (logging never on, or no shipper that
      reads it), with COMBATLOG_FIX;
    - partial: kills the Recorder saw outside every fight (logging off then:
      turned on late, or on some days only), each run of them one gap
      {from, to, kills} when it spans a_gap's GAP_MIN_S (a shorter run is a
      kill the log missed, as the Recorder's own rounding: no share applies,
      the run's span is observed, not a difference of two clocks); and
      fights whose damage didn't read (each one certain), each run one
      gap {from, to, fights_without_damage}. The fix is for now: the newest
      fight unread (ADVANCED_FIX or LAYOUT_FIX), else kills after the newest
      fight (COMBATLOG_FIX), else none (the gaps are the past);
    - complete: every Recorder kill inside a fight, every fight read.
    `as_of` is the newest fight's end."""
    fights = sorted(fights)
    if not fights:
        return entry("unavailable", fix=COMBATLOG_FIX)
    gaps: list[dict] = []
    spans = [(a - KILL_BEFORE_S, b + KILL_AFTER_S) for a, b, *_ in fights]
    runs: list[list[float]] = [[]]
    i = 0
    for t in sorted(kills):
        while i < len(spans) and spans[i][1] < t:
            i += 1
        if i < len(spans) and spans[i][0] <= t:
            runs.append([])
        else:
            runs[-1].append(t)
    unlogged = [r for r in runs if r and a_gap(r[-1] - r[0])]
    gaps += [{"from": _iso(r[0]), "to": _iso(r[-1]), "kills": len(r)} for r in unlogged]
    unread: list[tuple] = []
    for f in [*fights, None]:
        if f is not None and f[2]:
            unread.append(f)
            continue
        if unread:
            gaps.append({"from": _iso(unread[0][0]), "to": _iso(unread[-1][1]), "fights_without_damage": len(unread)})
        unread = []
    gaps.sort(key=lambda g: g["from"])
    newest = fights[-1]
    fix = None
    if newest[2]:
        fix = ADVANCED_FIX if ",ADVANCED_LOG_ENABLED,0" in f",{newest[3] or ''}" else LAYOUT_FIX
    elif unlogged and unlogged[-1][-1] > newest[1]:
        fix = COMBATLOG_FIX
    return entry("partial" if gaps else "complete", _iso(max(b for _a, b, *_ in fights)), gaps, fix)


def combatlog_rows(rows: list[dict]) -> dict:
    """combatlog() from raw events: the wow-fight events (one per
    source_id, the highest rev: stores.dedupe) and the Recorder's kills."""
    from wowstats.stores import dedupe

    fights = []
    for r in dedupe([r for r in rows if r.get("feed") == "wow-fight"]):
        t, dur = _ts(r.get("_time")), opt_num(r.get("duration_s"))
        if t is not None and dur is not None:
            fights.append((t, t + dur, opt_num(r.get("unparsed")) or 0, r.get("layout")))
    kills = [t for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") == "kill"
             and (t := _ts(r.get("_time"))) is not None]
    return combatlog(fights, kills)


def combatlog_db(execute) -> dict:
    """combatlog() from a prepared copy (`execute(sql)` gives a cursor):
    its fights table and the Recorder's kill records."""
    fights = [tuple(r) for r in execute("SELECT t, t_end, unparsed, layout FROM fights").fetchall()]
    kills = [r[0] for r in execute("SELECT t FROM records WHERE kind = 'kill' AND t IS NOT NULL").fetchall()]
    return combatlog(fights, kills)


# ---------------------------------------------------------------- snapshot parts


def parts_of(rows: list[dict]) -> dict[str, dict[str, str]]:
    """{source: {part: iso}}: each snapshot part's own observation time
    (stores.part_rows) among wow-gear, wow-bags and wow-character rows."""
    from wowstats import gear, stores

    def times(feed: str, parts: tuple[str, ...]) -> dict[str, str]:
        mine = [r for r in rows if r.get("feed") == feed and r.get("kind") != "played"]
        return {p: _iso(parse_t(r.get("_time")).timestamp()) for p, r in stores.part_rows(mine, parts).items()}

    return {"gear": {**times("wow-gear", gear.SHEET_PARTS), **times("wow-bags", gear.BAGS_PARTS)},
            "polestar": times("wow-character", stores.SHEET_PARTS)}


def read_parts(read, cf: str) -> dict[str, dict[str, str]]:
    """parts_of() from a store: `read(query)` answers LogsQL after the
    stream filter, `cf` the character filter (the rows in force only,
    stores.in_force)."""
    from wowstats import gear, stores

    rows = [{**r, "feed": "wow-gear"} for r in gear.sheet_rows(read, cf, "_time, at_basis, source_id, items")]
    rows += [{**r, "feed": "wow-character"} for r in stores.sheet_rows(read, cf)]
    return parts_of(rows + gear.held_rows(read, cf))


def with_parts(cov: dict, parts: dict[str, dict[str, str]]) -> dict:
    """`cov` with each source's `parts` (parts_of), where it has any. A
    source with a part is never unavailable: something of it arrived, so
    it is partial, as of that part, with the fix for the rest."""
    for src, got in parts.items():
        if got and src in cov:
            e = {**cov[src], "parts": got}
            if e["state"] == "unavailable":
                e["state"] = "partial"
                e["as_of"] = max(got.values(), key=parse_t)
            cov[src] = e
    return cov


# ---------------------------------------------------------------- from raw events


def from_rows(rows: list[dict], char: str) -> dict:
    """The coverage of one character's raw events (the analysis's prep
    input: every feed but other players, prices and combat log lines). The
    same rules as build(), without a setup report (prep doesn't read it),
    and without `battlenet` or `prices`: the prepared tables hold neither."""
    agg: dict[tuple, dict] = {}
    for r in rows:
        k = (r.get("char"), r.get("feed"), r.get("source"), r.get("kind") if r.get("kind") == "played" else None)
        a = agg.setdefault(k, {"char": k[0], "feed": k[1], "source": k[2], "kind": k[3], "n": 0, "last": None})
        a["n"] += 1
        t = r.get("_time")
        if t and (a["last"] is None or parse_t(t) > parse_t(a["last"])):
            a["last"] = t
    last: dict = {}
    per, acct = missing.arrived(lambda _q: list(agg.values()), last)
    snap = {"per": {c: sorted(s) for c, s in per.items()}, "acct": sorted(acct), "setup": None, "last": last}
    rec = [{"n": 1, "t0": r["_time"], "t1": r["_time"]} for r in rows if r.get("feed") == "wow-recorder"
           and r.get("_time")]
    levels = [r for r in rows if r.get("feed") == "wow-level"]
    # The highest level known, as the prep reads it: the Recorder's session
    # and ding records (a kill's `level` is the creature's), and the splits.
    reached = max((n for r in rows if r.get("feed") == "wow-recorder" and r.get("kind") in ("session", "level")
                   and (n := opt_num(r.get("level"))) is not None), default=None)
    split_lv = [opt_num(r.get("level")) for r in levels]
    reached = max((n for n in [reached, *split_lv] if n is not None), default=None)
    out = with_parts(build(snap, char, recorder_gaps(split_sessions(rec), levels),
                           splits_missing=polestar_gaps(split_lv, reached)), parts_of(rows))
    out["combatlog"] = combatlog_rows([r for r in rows if missing.norm(r.get("char", "")) == missing.norm(char)])
    out.pop("battlenet", None)
    out.pop("prices", None)
    return out

