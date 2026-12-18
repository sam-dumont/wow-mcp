"""What an answer stood on: one small value per source (review 4).

An empty list or a 0 reads as "never happened" unless the answer says the
source behind it was off. Every character answer (the page's /api/char, the
journal, each MCP tool on one character, query_metric and play_sql) carries
one `coverage`:

    {source: {"state": ..., "as_of": iso?, "gaps": [...]?, "fix": str?}}

Sources: `recorder` (Polestar's Recorder: sessions, zones, deaths, loot),
`polestar` (the level splits and logout sheets), `gear` (the worn items
of Altoholic, ForeverDB or Syndicator, and the bags: two kinds of wow_forever_coach.missing's list), `quests`
(Altoholic, or Questie's list when there: quests done before installing),
`prices` (Auctionator, the account's; `scan_day` too, its newest scan's
day, since a scan's time is that day's local midnight), `battlenet` (the exporter's read) and
`combatlog` (the game's own combat log, optional and off by default: the
fights, so damage, dps and the combat log's kill speed; see combatlog()) and
`foreverdb` (the ForeverDB addon's own kill and drop counts, optional; see
foreverdb()) and `foreverdb_armory` (its talents and worn gear, apart: a
player can have them without a kill or drop record; see foreverdb_armory()).

States:
- complete: it arrived, and no hole was found in it (only the Recorder's
  play and Battle.net's read are looked at for one);
- partial: it arrived with a hole: play the Recorder missed (`gaps`), the
  Recorder switched off now, Polestar in Lite Mode (its dungeon runs and
  character sheets stop, `fix` says how to turn it back), Battle.net shown from an older complete read,
  one of a source's kinds without the other (the gear sheet before the
  bags), or a snapshot part with no kind's signal yet (a character sheet
  before the first level split);
- unavailable: nothing arrived (or no exporter here); `fix` is the one
  thing that brings it (wow_forever_coach.missing's list, the same the pages show);
- unknown: the store didn't answer, so nothing can be said; or, for
  ForeverDB, its records arrived and nobody counted the batches lost.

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

from wow_forever_coach import missing, stores
from wow_forever_coach.gear import sheets as gearsheets
from wow_forever_coach.stores import SourceError, opt_num, parse_t

# Source -> the kind in steps.json's list (wow_forever_coach.missing): its signals
# date the source, its fix is the one action that brings it.
# A source made of two kinds (the gear sheet and the bags) is complete with
# both, partial with one.
KINDS = {"recorder": ("play",), "polestar": ("levels",), "gear": ("gear", "bags"), "quests": ("quests",),
         "prices": ("prices",)}
STATES = ("complete", "partial", "unavailable", "unknown")
SOURCES = (*KINDS, "battlenet", "combatlog", "foreverdb", "foreverdb_armory")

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
# Polestar v0.5.0's Lite Mode stops its character sheets (money, zone,
# profession ranks) and dungeon runs; the level splits go on. A notice on
# the polestar source, never a failure: the rest of its data still stands.
POLESTAR_LITE_FIX = ("Polestar is in Lite Mode, which stops its dungeon runs and character sheets (money, zone, "
                     "professions): type /polestar full in game for them, then /reload.")
BNET_NEVER = "Battle.net reads a new character within about 10 minutes of its first upload, then every 2 hours."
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
    pr = out.get("prices")
    if pr and pr.get("as_of"):
        # A price is a scan day's (shipper extract_auctionator): its _time is
        # that day's local midnight, so as_of reads a day old an hour after
        # tonight's scan (2026-12-08: as_of 2026-12-07T23:00:00Z for the
        # 8th's scan). scan_day names the day itself (any UTC-12..+12 midnight
        # plus 12 h lands on it).
        t = _ts(pr["as_of"])
        if t is not None:
            pr["scan_day"] = datetime.fromtimestamp(t + 12 * 3600, tz=UTC).strftime("%Y-%m-%d")
    rec = out.get("recorder")
    if rec and rec["state"] == "complete":
        # The gaps are the past (finished levels only): nothing to do about
        # them in game, and their cause isn't known (a /psrec off, a client
        # that lost its save). The fix is for now: the setup report saying
        # the Recorder is off (ledger A12c, 2026-11-29).
        off_now = rep and rep.get("recorder_on") is False
        if gaps or off_now:
            out["recorder"] = entry("partial", rec.get("as_of"), gaps, RECORDER_OFF_FIX if off_now else None)
    pol = out.get("polestar")
    lite = bool(rep and rep.get("polestar_lite") is True)
    if pol and pol["state"] == "complete" and (splits_missing or lite):
        out["polestar"] = entry("partial", pol.get("as_of"), splits_missing, POLESTAR_LITE_FIX if lite else None)
    out["battlenet"] = battlenet(bnet)
    out["foreverdb"] = foreverdb(acct.get(missing.FOREVERDB_OWN), snap.get("foreverdb_obs") or {})
    out["foreverdb_armory"] = foreverdb_armory(mine.get(missing.FOREVERDB_ARMORY), foreverdb_unread(mine))
    return out


# ForeverDB's talents and worn gear (shipper extract_foreverdb_armory): read
# by their shape, never their version number. A part whose shape the
# shipper doesn't know sends a talents_format or gear_format note (source
# "unread"); the first read after it one with source "ok". The newest says.
# Kept short: coverage rides on every answer within tools.FOOTNOTE_CHARS.
FOREVERDB_FORMAT_FIX = "Nothing to do: the shipper release that reads the new format brings it back."
FOREVERDB_PARTS = {"talents": "talents", "gear": "worn gear"}


def foreverdb_armory(at: str | None, unread: list[dict]) -> dict:
    """ForeverDB's talents and worn gear: complete once either arrived for
    the character, partial while a part's format can't be read (one gap
    per part, the fix says nothing is to do), unavailable with the install
    step otherwise. Its kill and drop records are foreverdb()'s."""
    if unread:
        return entry("partial", at, unread, FOREVERDB_FORMAT_FIX)
    if not at:
        return entry("unavailable", fix=(missing.addons().get("foreverdb") or {}).get("step"))
    return entry("complete", at)


def foreverdb_unread(mine: dict) -> list[dict]:
    """The gaps for ForeverDB's parts whose newest format note says
    unreadable: [{part, line}]."""
    out = []
    for part, what in FOREVERDB_PARTS.items():
        bad, ok = mine.get(f"foreverdb:{part}_format:unread"), mine.get(f"foreverdb:{part}_format:ok")
        if bad and (not ok or parse_t(bad) > parse_t(ok)):
            out.append({"part": part, "line": f"ForeverDB's {what} could not be read: its format changed."})
    return out


# ---------------------------------------------------------------- ForeverDB

# Optional: the player's own kill and drop counts (shipper
# extract_foreverdb_own). Its outbox loses batches when the addon passes them
# to other players before the game saves: their kills and drops never reach
# us (one machine: 1,203 of 3,646 batches). A rate loses kills and drops of a
# batch together (both come from the same batches, wow_forever_coach.ownobs), so it
# reads from fewer kills, not a higher chance.
FOREVERDB_PASS_FIX = ("Untick Pass anonymous game facts to other ForeverDB players in ForeverDB's settings "
                      "(Recording and combat log): records passed on that way can leave before they are saved.")
def foreverdb(own_at: str | None, obs: dict) -> dict:
    """ForeverDB's coverage: unavailable when none of its own records
    arrived (missing.FOREVERDB_OWN), with the install step; partial when
    its outboxes numbered more batches than the shipper read (they left
    before a save), one gap {batches_lost, batches} over every outbox;
    complete when the outboxes counted and lost nothing (`loss` "none").
    When no run carried a count (a shipper before it, 0.13.5 and before)
    nobody measured the loss, so the state itself is unknown (owner,
    2026-11-29: unknown reads unknown), `loss` "unknown" saying what is
    not known, with no gap and no fix: until a shipper release there is
    nothing to do about it. `obs`: missing.snapshot's {boxes}."""
    if not own_at:
        return entry("unavailable", fix=(missing.addons().get("foreverdb") or {}).get("step"))
    boxes = obs.get("boxes") or []
    if not boxes:
        return {**entry("unknown", own_at), "loss": "unknown"}
    numbered = int(sum(b["numbered"] for b in boxes))
    if (lost := numbered - int(sum(b["read"] for b in boxes))) > 0:
        return entry("partial", own_at, [{"batches_lost": lost, "batches": numbered}], FOREVERDB_PASS_FIX)
    return {**entry("complete", own_at), "loss": "none"}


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
    "unknown". Never {} (never read) for an error (sam-dumont/wow-mcp#92)."""
    if not getattr(store, "profile_vm_url", None):
        return None
    try:
        return store.bnet_state(char) or {}
    except (SourceError, OSError, ValueError):
        last = store.bnet_last_read(char) if hasattr(store, "bnet_last_read") else None
        return {"error": True, "as_of": last} if last is not None else "unknown"


# ---------------------------------------------------------------- the combat log

# The game writes Logs/WoWCombatLog*.txt only while combat logging is on (off
# by default, no addon needed: /combatlog), and the damage only with Advanced
# Combat Logging on (the advancedCombatLogging setting, which the real client
# keeps in WTF/Config.wtf). The shipper reads every layout a real log has
# shown and sends a fight it can't read without damage (`unparsed`, and the
# log's `layout` header).
# Two ways keep it on by themselves, offered as alternatives, never both (at
# its defaults AutoCombatLogger turns off what Live mode turned on), owner
# 2026-11-29. Both read from the addons' code, not run on this client. The
# line stays this short: coverage rides on every answer within
# tools.FOOTNOTE_CHARS, and a longer one cut class_meta's news in one
# scenario and not the other; the FAQ has each way's settings.
# - ForeverDB 0.77.3: Settings, "Live on your realm", the checkbox "Live mode:
#   keep the combat log on in the open world" (off by default); it sets
#   Advanced Combat Logging itself and re-applies it at every zone change.
# - AutoCombatLogger 12.1.7 (24 Nov 2026, lists the Forever flavor, TOC
#   16001; curseforge.com/wow/addons/autocombatlogger, source
#   github.com/Talryn/AutoCombatLogger): "Log World Zones" and "Log
#   Instances" in /acl default to No, and at its defaults it turns
#   open-world logging off, even after a /combatlog; it doesn't set Advanced
#   Combat Logging.
COMBATLOG_FIX = ("Type /combatlog in game to turn the combat log on, and /console advancedCombatLogging 1 once "
                 "for the damage numbers. ForeverDB's Live mode or AutoCombatLogger keep it on (FAQ).")
ADVANCED_FIX = ("The combat log has no damage numbers: type /console advancedCombatLogging 1 once in game "
                "(Advanced Combat Logging).")
# The log is on and its lines are stored (wow-combatlog, one event a line),
# yet no fight came: a shipper up to 0.13.5 sent the lines, without damage
# amounts, and never summed a fight. Nothing for the player to turn on
# (2026-11-29). The shipper since sums the fights on the PC, reads the logs
# it had read again for them by itself, and sends no line.
LINES_FIX = ("Nothing to do in game: the combat log is on and an older shipper stored its lines, but no fights "
             "are summed from them, so damage, dps and the combat log's kill speed aren't measured. They come "
             "when the shipper updates itself.")
LAYOUT_FIX = "The combat log's layout is one this shipper doesn't read: update the shipper."
# What the shipper's setup report says of the combat log on the player's PC
# (feed wow-setup `combatlog`, shipper combatlog_report; decision
# 2026-12-02): it turns "no fight" into what to do there. A shipper before
# it says nothing, and the line stays COMBATLOG_FIX: never a guess.
NO_LOG_FIX = ("No combat log on your PC: the game writes one only while logging is on. Type /combatlog in game, "
              "and /console advancedCombatLogging 1 once. ForeverDB's Live mode or AutoCombatLogger keep it on (FAQ).")
SETUP_ADVANCED_FIX = ("Your PC's newest combat log has Advanced Combat Logging off, so no damage numbers: type "
                      "/console advancedCombatLogging 1 once in game.")
SETUP_LAYOUT_FIX = ("Your PC's newest combat log is COMBAT_LOG_VERSION {version}, a layout this shipper doesn't "
                    "read: update the shipper.")
STOPPED_FIX = ("Your PC's newest combat log is from {day}, and you played after it: type /combatlog in game to "
               "turn it on again. ForeverDB's Live mode or AutoCombatLogger keep it on (FAQ).")
# The same stop, from a file whose header had Advanced Combat Logging off:
# both steps, in the order to type them (review 2026-12-02: the console
# command alone writes no new file, so the advice never moved).
STOPPED_ADVANCED_FIX = ("Your PC's newest combat log is from {day}, and you played after it: type /combatlog in game, "
                        "then /console advancedCombatLogging 1 once. ForeverDB's Live mode or AutoCombatLogger keep "
                        "it on (FAQ).")


def combatlog_setup(cl: dict | None, last_kill: float | None = None) -> tuple[str, str] | None:
    """(state, fix) from the setup report's `combatlog` (missing.setup), or
    None when it says nothing more than COMBATLOG_FIX does: an older shipper
    (no `combatlog`), or a log that looks right. A fact the shipper didn't
    see is None and decides nothing. In the order the player must act:
    - no_log: no Logs folder, or no WoWCombatLog*.txt in it;
    - stopped: the newest file's day is before the day of the Recorder's
      newest kill (`last_kill`, unix seconds): logging is off now. That
      file's header is the past: its layout says nothing of the next file;
    - stopped_not_advanced: the same, and that file had Advanced Combat
      Logging off: /combatlog, then the console line, in one line;
    - not_advanced: the newest file is current and has Advanced Combat
      Logging off;
    - layout: the newest file is current, in a COMBAT_LOG_VERSION the
      shipper can't read."""
    if not isinstance(cl, dict):
        return None
    if cl.get("folder") is False or cl.get("files") == 0:
        return "no_log", NO_LOG_FIX
    day = cl.get("newest")
    if isinstance(day, str) and last_kill is not None and day < _iso(last_kill)[:10]:
        if cl.get("advanced") is False:
            return "stopped_not_advanced", STOPPED_ADVANCED_FIX.format(day=day)
        return "stopped", STOPPED_FIX.format(day=day)
    if cl.get("advanced") is False:
        return "not_advanced", SETUP_ADVANCED_FIX
    if cl.get("readable") is False:
        return "layout", SETUP_LAYOUT_FIX.format(version=cl.get("version") if cl.get("version") is not None else "?")
    return None


# A Recorder kill is the combat log's when it falls in a fight: from a few
# seconds before its first hit to the gap (6 s) and a few more after its last.
KILL_BEFORE_S, KILL_AFTER_S = 5.0, 11.0


def combatlog(fights: list[tuple], kills: list[float], lines: tuple[int, str | None] = (0, None),
              logged: dict | None = None, setup: dict | None = None) -> dict:
    """The combat log's coverage from the fights (t_start, t_end, unparsed,
    layout), the Recorder's kill times (unix seconds) and what the shipper
    says it read. `logged`: the runs' own account, one event per log file
    and run ({from, to, lines, unread, logs, advanced, version}): the log
    was on between those times; the entry carries it as `logged` whenever
    there is one. `lines`: the lines a shipper up to 0.13.5 stored and the
    newest one's time, read only when nothing newer says the log is on.
    - unavailable: no fight, nothing read, no stored line, with COMBATLOG_FIX;
    - partial with no fight and nothing read: lines stored by an older
      shipper, none summed into a fight, with `lines` and LINES_FIX (the
      log is on: no /combatlog);
    - partial: kills the Recorder saw outside every fight (logging off then:
      turned on late, or on some days only), each run of them one gap
      {from, to, kills} when it spans a_gap's GAP_MIN_S (a shorter run is a
      kill the log missed, as the Recorder's own rounding: no share applies,
      the run's span is observed, not a difference of two clocks); and
      fights whose damage didn't read (each one certain), each run one
      gap {from, to, fights_without_damage}. The fix is for now: the newest
      fight unread (ADVANCED_FIX or LAYOUT_FIX), or with no fight a log read
      without advanced logging (ADVANCED_FIX), else kills after the newest
      fight and after the last line read (COMBATLOG_FIX), else none (the
      gaps are the past);
    - complete: every Recorder kill inside a fight, every fight read.
    `as_of` is the newest fight's end, or the last line read when later.
    `setup`: the setup report's `combatlog` (combatlog_setup); where the fix
    would be COMBATLOG_FIX, its line takes the place and `setup` names the
    state."""
    found = _combatlog(fights, kills, lines, logged)
    if found.get("fix") == COMBATLOG_FIX and (said := combatlog_setup(setup, max(kills, default=None))):
        found = {**found, "fix": said[1], "setup": said[0]}
    return found


def _combatlog(fights: list[tuple], kills: list[float], lines: tuple[int, str | None],
               logged: dict | None) -> dict:
    fights = sorted(fights)
    read_to = _ts(logged.get("to")) if logged else None
    if read_to is None:
        logged = None
    facts = {"logged": {**logged, "from": _iso(_ts(logged.get("from")) or read_to), "to": _iso(read_to)}} \
        if logged else {}
    if not fights and not logged:
        if lines[0]:
            newest = _ts(lines[1])
            return {**entry("partial", _iso(newest) if newest else None), "lines": lines[0], "fix": LINES_FIX}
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
    newest = fights[-1] if fights else None
    ends = [b for _a, b, *_ in fights] + ([read_to] if read_to else [])
    fix = None
    if newest and newest[2]:
        fix = ADVANCED_FIX if ",ADVANCED_LOG_ENABLED,0" in f",{newest[3] or ''}" else LAYOUT_FIX
    elif not newest and logged and logged.get("advanced") is False:
        fix = ADVANCED_FIX
    elif unlogged and unlogged[-1][-1] > max(ends):
        fix = COMBATLOG_FIX
    return {**entry("partial" if gaps or (fix and not fights) else "complete", _iso(max(ends)), gaps, fix), **facts}


# ---------------------------------------------------------------- snapshot parts


def parts_of(rows: list[dict]) -> dict[str, dict[str, str]]:
    """{source: {part: iso}}: each snapshot part's own observation time
    (stores.part_rows) among wow-gear, wow-bags and wow-character rows."""
    def times(feed: str, parts: tuple[str, ...]) -> dict[str, str]:
        mine = [r for r in rows if r.get("feed") == feed and r.get("kind") != "played"]
        return {p: _iso(parse_t(r.get("_time")).timestamp()) for p, r in stores.part_rows(mine, parts).items()}

    return {"gear": {**times("wow-gear", gearsheets.SHEET_PARTS), **times("wow-bags", gearsheets.BAGS_PARTS)},
            "polestar": times("wow-character", stores.SHEET_PARTS)}


def read_parts(read, cf: str) -> dict[str, dict[str, str]]:
    """parts_of() from a store: `read(query)` answers LogsQL after the
    stream filter, `cf` the character filter (the rows in force only,
    stores.in_force)."""
    rows = [{**r, "feed": "wow-gear"} for r in gearsheets.sheet_rows(read, cf, "_time, at_basis, source_id, items")]
    rows += [{**r, "feed": "wow-character"} for r in stores.sheet_rows(read, cf)]
    return parts_of(rows + gearsheets.held_rows(read, cf))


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
