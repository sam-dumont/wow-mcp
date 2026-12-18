"""The reads the tools share: the semantic layer's metrics for a
character, its level and session rows, the web server's Views, the
talents now, the kept analysis' age, the account's snapshot and the
short-lived answer cache, the other characters, the Recorder's gaps and
the combat log.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime

from wowstats import (
    answerdeps,
    eventcache,
    missing,
    names,
    quests,
    stores,
    talents,
    views,
)
from wowstats import settings as settings_mod
from wowstats.analysis import copies, drive, pages, prep
from wowstats.analysis.semantic import Metrics
from wowstats.durations import dur
from wowstats.eventcache import norm_char
from wowstats.gear import worn as gearworn
from wowstats.mcp.common import Ctx, ToolError, cf, one_row, rec
from wowstats.stores import SourceError as ViewsSourceError
from wowstats.stores import opt_num
from wowstats.views import talent_spells_seen

from ..eventstore import generation_of
from ..stores import (
    pick_sheet,
    sheet_rows,
)
from .store import SourceError, lq, parse_t


def resolve_char(ctx: Ctx, args: dict) -> str:
    c = (args.get("char") or "").strip()
    if c:
        return known_char(ctx, c)
    if ctx.default_char:
        return ctx.default_char
    rows = names.fold_chars(ctx.store.logs("char:* | stats by (char) max(_time) as last_seen"))
    if not rows:
        if ctx.who:
            raise ToolError(f"No character has any events yet for {ctx.who}. If that isn't you, sign in again "
                            "with the account that ships your data.")
        raise ToolError("no character has any events yet: is the shipper sending?")
    return max(rows, key=lambda r: parse_t(r.get("last_seen")))["char"]


def known_char(ctx: Ctx, c: str) -> str:
    """`c` when it is one of the person's characters: events arrived for it,
    the shipper's setup report names it, or it is the server's default.
    Otherwise an error naming the ones on record: an unknown name used to
    answer "Nothing arrived yet", as if the character existed and hadn't
    played (2026-11-23). A store that doesn't answer, or holds no character
    at all, lets it through: the tool's own read says so."""
    want = missing.norm(c)
    if ctx.default_char and missing.norm(ctx.default_char) == want:
        return c
    try:
        # The whole account's list, read for one yes: an upload can't make a
        # known character unknown (only a delete can, which every read's
        # deps see), so a known one's answer doesn't wait on the others'
        # rows. Each MCP answer of each character was stale on any upload
        # through this read (#752).
        with answerdeps.apart():
            snap = _snapshot(ctx)
    except (SourceError, ViewsSourceError):
        return c
    except Exception:  # noqa: BLE001 - the answer matters more than the check; the log keeps the bug
        logging.getLogger(__name__).exception("known_char: no list to check %s against", c)
        return c
    known = set(snap["per"]) | set((snap.get("setup") or {}).get("off") or {})
    ev = getattr(ctx.store, "events", None)
    loc, tenant = getattr(ev, "vl_url", None), getattr(ev, "account_id", 0) or 0
    if want in known and isinstance(loc, str):
        answerdeps.note_events(loc, tenant, norm_char(c))
        return c
    if isinstance(loc, str):
        answerdeps.note_events(loc, tenant, "*")  # unknown, or nothing on record: any row may change it
    if want in known or not known:  # nothing on record at all: unknown and not yet played look the same
        return c
    names = sorted(known)
    raise ToolError(f"unknown character {c!r}: yours are {', '.join(names[:10])}"
                    f"{' and more' if len(names) > 10 else ''} (character_summary lists them). Leave char out for "
                    f"the default one.")


# ---------------------------------------------------------------- the semantic layer

# Every number the stats tools say (levels, zones, sessions, the summary's
# pace and counts, the Recorder's gaps) is a metric of the semantic layer
# (wowstats/analysis/semantic.yaml), read from the character's prep database
# the way query_metric reads it (owner, 2026-11-22: "use the semantic model
# all the time"). The tools only pick, place and word the rows. One copy
# per character in the process, shared with the pages and the planner
# (wowstats.analysis.copies).


def copy_of(ctx: Ctx, char: str):
    """The character's shared copy (wowstats.analysis.copies), None when it
    has no events: the same one the pages and the planner read."""
    from wowstats.plan.facts import store_for

    return copies.of(store_for(ctx.environ(), ctx.store), char)


def metrics(ctx: Ctx, char: str) -> Metrics | None:
    """The character's semantic layer, from the events the analysis reads
    (wowstats.analysis.prep.query), built again when they changed. None when
    the character has no events."""
    cp = copy_of(ctx, char)
    return None if cp is None else Metrics(cp.layer, cp.ro, cp)


def at_utc(t) -> str | None:
    """Unix seconds as the store writes a time (UTC, milliseconds)."""
    if t is None:
        return None
    return datetime.fromtimestamp(float(t), tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def whole(v):
    """A layer number as the tools show it: whole when it is whole (the
    prep's REAL columns: 3754.0 -> 3754)."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


SPLIT = {"dimension": "partial", "op": "is not null"}


def level_rows(m: Metrics | None) -> list[dict]:
    """One row per level with a Polestar split (stores.pick_splits picks it),
    oldest first: the layer's played_s, level_xp, split counts, xp_per_hour,
    planned_s and vs_route, the split's time as `at`. A finished level with
    no split (prep keeps its row since #174) is listed too, its time and
    counts None, never 0 (owner, 2026-11-23); the level in play without one
    isn't. A level timed from the game's /played instead of a split (a
    split lost or partial: the layer's played_from) is whole, its `from`
    altoholic or recorder."""
    if m is None:
        return []
    out = []
    for r in m.ask(metrics=["played_s", "level_xp", "split_quests", "split_kills", "xp_per_hour", "planned_s",
                            "vs_route"], group_by=["level", "partial", "ding_t", "in_play", "played_from"],
                     order_by=["level"]):
        split = r["partial"] is not None
        if not split and r["in_play"]:
            continue
        secs = int(r["played_s"] or 0) if split else None
        out.append({"level": r["level"], "seconds": secs, "dur": dur(secs),
                    "xp": int(r["level_xp"] or 0) if split else None,
                    "quests": opt_num(r["split_quests"], 2), "kills": opt_num(r["split_kills"], 2),
                    "partial": bool(r["partial"]), "at": at_utc(r["ding_t"]),
                    **({"from": r["played_from"]} if r["played_from"] not in (None, "polestar") else {}),
                    "xp_per_hour": None if r["xp_per_hour"] is None else round(r["xp_per_hour"]),
                    "_planned_s": whole(r["planned_s"]), "_vs_route": r["vs_route"]})
    return out


def public_levels(levels: list[dict]) -> list[dict]:
    return [{k: v for k, v in lv.items() if not k.startswith("_")} for lv in levels]


def one_metric(m: Metrics, metric: str, levels: list[int]):
    """`metric` over these levels' splits (None for no level)."""
    if not levels:
        return None
    got = m.ask(metrics=[metric], where=[{"dimension": "level", "op": "in", "values": levels}])
    return got[0][metric] if got else None


def who(ctx: Ctx, char: str) -> dict:
    """Race, class and side from the recorder's latest session record, for
    the route's clock ({} when there is none or the store doesn't answer)."""
    try:
        return who_read(ctx, char)
    except SourceError:
        return {}


def who_read(ctx: Ctx, char: str) -> dict:
    """who(), raising SourceError when the store doesn't answer."""
    rows = ctx.store.logs(f"{rec(char)} kind:=session | fields _time, race, class, faction "
                          f"| sort by (_time desc) | limit 1", limit=1)
    r = (rows or [{}])[0]
    return {k: r[k] for k in ("faction", "race", "class") if r.get(k)}


def sheet_or_record(s: dict, r: dict) -> dict:
    """The newer of the character sheet and the Recorder's latest xp, level
    or zone record: where the level, the XP and the zone are read."""
    return s if parse_t(s.get("_time")) >= parse_t(r.get("_time")) else r


def zone_now(s: dict, r: dict) -> str | None:
    """The zone the character is in now: one rule for character_summary,
    gear and gear_options, so no tool's "current zone" is another's guess."""
    return sheet_or_record(s, r).get("zone") or s.get("zone")


def current_zone(ctx: Ctx, char: str) -> str | None:
    st = ctx.store
    last = st.logs(f"{rec(char)} kind:in(xp, level, zone) | fields _time, zone | sort by (_time desc) | limit 1",
                   limit=1)
    return zone_now(pick_sheet(sheet_rows(one_row(st), cf(char))), (last or [{}])[0])


SESSION_KEYS = ["session_id", "start_t", "end_t"]


def session_spans(m: Metrics | None, where: list | None = None) -> list[dict]:
    """The Recorder's sessions (the layer's per_session grain: 330 s without a
    Recorder record ends one), oldest first: session_id, start_t, end_t and
    the levels at its first and last record."""
    if m is None:
        return []
    return m.every("session_id", metrics=["session_count"], group_by=[*SESSION_KEYS, "level_start", "level_end"],
                   where=[{"dimension": "session_id", "op": "is not null"}, *(where or [])])


def layer_ask(ctx: Ctx, char: str):
    """query_metric's compiler and runner on the character's copy, as the
    pages ask it (wowstats.analysis.pages.asker): the deaths, the levels and
    the dungeon runs, one definition with the pages and query_metric."""
    return pages.asker(char, copy_of(ctx, char))


_VIEWS: dict = {}


def bnet_vm_url(ctx: Ctx) -> str:
    """vm-wow for Battle.net's current profile readings (talents, sex,
    guild, Legacy achievements), or "" when they may not reach the model.
    Owner, 2026-11-20: the MCP reads the current talents from vm-wow, the
    same store and 23 days as the dashboard, read live and never copied.
    On a multi-user install the person's "Battle.net data to my AI" switch
    decides (ctx.bnet, as for `market`); on a single-user install the
    operator who set VM_URL is the person."""
    return ctx.store.vm_url if ctx.bnet is not False else ""


def bnet_worn(ctx: Ctx, char: str) -> list[int]:
    """The item ids Battle.net says the character wears now, read live for
    the planner's quest answer (wowstats.quests.with_battlenet), or [] when
    this person's Battle.net data may not reach the model (bnet_vm_url)."""
    return quests.worn_ids(gearworn.armory_worn(_views(ctx).store, char)) if bnet_vm_url(ctx) else []


def _views(ctx: Ctx):
    """The web server's Views over the same VictoriaLogs: next_moves,
    sanity_check and people share their rules with the Overview page
    (wowstats.insights), so the coach and the page never disagree. Its
    Battle.net reads are the profile series only (bnet_vm_url): no market."""
    s = ctx.store
    bnet = bnet_vm_url(ctx)
    # The page's own Settings (WEIGHTS above all): the MCP's gear answers
    # score the same spec as the page's (review-3).
    settings = settings_mod.settings_from_env(ctx.environ(), "full")
    key = (s.vl_url, s.vl_archive_url, s.logs_filter, s.hot_days, s.account_id, bnet,
           tuple(sorted(settings.weights.items())), settings.default_char, settings.price_days, settings.ah_shared,
           tuple(sorted(settings.state.items())))
    if key not in _VIEWS:
        st = stores.Store(s.vl_url, s.vl_archive_url, "", s.logs_filter, s.hot_days, profile_vm_url=bnet,
                          account_id=s.account_id)
        _VIEWS[key] = views.Views(st, settings)
    return _VIEWS[key]


BNET_OFF = ("Battle.net data to my AI is off in this person's settings: the talents stay on the page, not "
            "in the chat.")


# No whole build from an addon either, said after why Battle.net has none.
NO_ADDON_BUILD = (" No addon that saves the whole build (ForeverDB, WoWSims Exporter) has sent one either; the "
                  "Recorder's learn records, Altoholic's spellbook and the combat log's casts hold talent spells, "
                  "never points per tree, so they are not a build.")


def current_talents(ctx: Ctx, char: str, cls) -> tuple[dict | None, str | None]:
    """The talents now, from whichever source has the whole build: (the
    talents answer, None), or (None, why). The chain is Views.talents_now's,
    the one the page's card and the gear advice read, each link tried
    before the answer says unknown:

    - Battle.net's read, when the person lets it reach the model and it has
      the character (wowstats.talents.from_battlenet: live from vm-wow,
      never kept), `status` current;
    - the newest whole build an addon read (wowstats.views.addon_talents:
      ForeverDB's capture or WoWSims Exporter's save, the player's own
      events), with its `source`, its read time `at`, `status` (outpaced
      when other sources stored talent changes after that read) and
      `learned_since`, the talent spells the Recorder saw learned after it.
      An addon's read newer than Battle.net's is the current one: it wins;
    - neither: none. The Recorder's learn records, Altoholic's spellbook
      and the combat log's casts hold talent spells, never points per
      tree, so no build is made of them: the why lists the talent spells
      they show known (views.talent_spells_seen)."""
    on, v, m = bool(bnet_vm_url(ctx)), _views(ctx), metrics(ctx, char)
    tal, _ = v.talents_now(char, cls, v.bnet_talents(char) if on else None,
                           ask=m.ask if m is not None else (lambda **_: []))
    if tal.get("available"):
        return tal, None
    why = (tal.get("why") or talents.NO_TALENTS) if on else (BNET_OFF if ctx.store.vm_url else talents.NO_TALENTS)
    seen = talent_spells_seen(m.ask, cls) if m is not None else []
    known = "; ".join(f"{s['talent']} ({s['tree']}, {s['source']})" for s in seen)
    return None, why + NO_ADDON_BUILD + (f" Talent spells they show known: {known}. `talent_changes` has when."
                                         if known else "")


def professions_now(ctx: Ctx, char: str) -> dict | None:
    """profession -> (rank, cap) on the newest sheet (the layer's profession_rank and profession_max_rank, as the
    analysis' gold.professions fact reads them); None when it can't be read: a kept finding is then served as
    it was."""
    try:
        # Its own read set: a recheck of the findings' facts isn't the data they were built from (as_of).
        with eventcache.reading():
            rows = layer_ask(ctx, char)(metrics=["profession_rank", "profession_max_rank"],
                                        group_by=["profession"])
    except Exception:  # noqa: BLE001 - the findings matter more than their recheck
        return None
    return {r["profession"]: (r.get("profession_rank"), r.get("profession_max_rank")) for r in rows
            if r.get("profession")} or None


def analysis_age(ctx: Ctx, char: str) -> dict | None:
    """How old the kept analysis is (wowstats.mcp.auto, Service.age),
    for every answer that returns its findings or nudges."""
    from wowstats.mcp import auto

    return auto.service().age(ctx.environ(), char, ctx.store)


def analysis_status(ctx: Ctx, char: str) -> dict:
    """Where the character's analysis stands (wowstats.mcp.auto,
    Service.freshness): current, getting old, out of date, made on older
    analysis data or never run, with the facts and the ways to refresh it.
    On every answer of play_analysis and character_summary, and the page's
    line (owner, 2026-11-30). A read that failed is said in it (state
    `unknown`, or `unknown_why`): never None, never the answer's error."""
    from wowstats.mcp import auto

    # Its own read of the play since: not the data the answer's `as_of`
    # speaks for (a kept analysis says the data it was built on).
    with eventcache.reading():
        return auto.service().freshness(ctx.environ(), char.replace(" ", "-"), ctx.store)


_MISSING: dict[tuple, tuple[float, dict, int]] = {}  # key -> (when, answer, write generation)


def _store_key(ctx: Ctx) -> tuple:
    # Per store and tenant: never one person's list for another.
    return tuple(getattr(ctx.store, k, None) for k in ("vl_url", "vl_archive_url", "account_id", "logs_filter"))


def _cached(ctx: Ctx, key: tuple, fn, ttl: float = 60):
    """`fn()` kept `ttl` seconds (60) under `key` (the missing list, the
    Recorder's gaps), and not past an upload to ctx.store
    (wowstats.eventstore's write generation): a character ingested for the
    first time was "unknown character" here for a minute (testing #239)."""
    gen = generation_of(ctx.store)
    hit = _MISSING.get(key)
    if hit is None or time.time() - hit[0] > ttl or hit[2] != gen or not answerdeps.holds(hit[3]):
        with answerdeps.capturing() as got:  # what it read, declared again by each answer that hits it
            value = fn()
        hit = (time.time(), value, gen, dict(got))
        _MISSING.pop(key, None)
        _MISSING[key] = hit  # stored last: the dict's order is the order of storing
        if len(_MISSING) > 64:
            # The entry stored longest ago goes, by the dict's order, not by its stamp: a clock set back
            # (a test's travel, an NTP step) made the entry just stored the "oldest", and every call
            # evicted and read again what it had just kept.
            _MISSING.pop(next(iter(_MISSING)), None)
    else:
        answerdeps.replay(hit[3])
    return hit[1]


def _snapshot(ctx: Ctx, char: str | None = None) -> dict:
    """missing.snapshot of the account (every character's rows). `char`:
    the answer uses that character's part alone (snap_part), and depends on
    it, not on every upload (answerdeps.note_value, #752)."""
    if char is None:
        return _cached(ctx, _store_key(ctx), lambda: missing.snapshot(ctx.store.logs))
    gen = answerdeps.value_mark(ctx.store)
    with answerdeps.apart():
        snap = _cached(ctx, _store_key(ctx), lambda: missing.snapshot(ctx.store.logs))
    answerdeps.note_value("snap", char, snap_part(snap, char), gen)
    return snap


def snap_part(snap: dict, char: str) -> dict:
    """What a character's missing list and coverage read of the snapshot:
    its own signals and times, the account's, the setup report, the names
    on record. "" for the account's: all of it."""
    if not char:
        return snap
    who = missing.norm(char)
    last = snap.get("last") or {}
    # The account's newest times coverage reads: its account-wide kinds' (prices) and ForeverDB's own.
    shared = {s for k in missing.kinds() if k.get("scope") == "account" for s in k.get("signals") or ()}
    acct = {s: t for s, t in (last.get("") or {}).items() if s in shared or s == missing.FOREVERDB_OWN}
    return {"per": snap["per"].get(who), "names": sorted(snap["per"]), "acct": snap["acct"],
            "setup": snap["setup"], "last": last.get(who), "acct_last": acct, "obs": snap.get("foreverdb_obs")}


def other_characters(ctx: Ctx, char: str, note: bool = True) -> list[str]:
    """The account's other characters by name (character_summary's
    other_characters): the answer depends on the names, not on every
    character's newest row (#752)."""
    gen = answerdeps.value_mark(ctx.store)
    with answerdeps.apart():
        chars = names.fold_chars(ctx.store.logs("char:* | stats by (char) max(_time) as last_seen"))
    out = sorted({c["char"] for c in chars if c.get("char") and c["char"] != char})
    if note:
        answerdeps.note_value("others", char, out, gen)
    return out


def coverage_facts(ctx: Ctx, char: str) -> dict | None:
    """What the coverage footnote reads of the character's events
    (prep.coverage_facts: session spans, levels, fights, kill times), None
    without events. From the events themselves: the footnote of a prices or
    inventory answer never builds the analysis copy (27 s of a 40 s first
    answer after a release, 2026-12-18). An analysis run that pinned a
    workspace reads it from that workspace's layer, as its other answers."""

    def read() -> dict | None:
        from wowstats import answerdeps, eventcache
        from wowstats.plan.facts import store_for

        workspace = drive.held_workspace(ctx.environ(), char, ctx.store)
        if workspace is not None:
            answerdeps.note_events(workspace.store.vl_url, workspace.store.account_id, char)
            eventcache.note(char, workspace.as_of)
            return layer_facts(Metrics(workspace.layer(), workspace.metrics))
        st = store_for(ctx.environ(), ctx.store)
        rows = prep.coverage_events(st, st.stream, char)
        return prep.coverage_facts(rows, char) if rows else None

    return _cached(ctx, (*_store_key(ctx), "coverage_facts", char), read)


def layer_facts(m: Metrics | None) -> dict | None:
    """prep.coverage_facts' answer from a copy's layer (the same tables)."""
    if m is None:
        return None
    lv = m.ask(metrics=["recorder_missed_s"], group_by=["level", "ding_t"], where=[
        {"dimension": "level", "op": "is not null"}], order_by=["level"])
    kills = {r["level"]: r["split_kills"] for r in m.ask(metrics=["split_kills"], group_by=["level"], where=[
        {"dimension": "level", "op": "is not null"}], order_by=["level"])}
    fights, records = combatlog_rows(m)
    return {"spans": [(r["start_t"], r["end_t"]) for r in session_spans(m)],
            "levels": [(r["level"], r["ding_t"], r["recorder_missed_s"], kills.get(r["level"])) for r in lv],
            "fights": fights, "kills": records}


def recorder_gaps(ctx: Ctx, char: str) -> tuple[list[tuple[float, float]], list[dict]]:
    """(the Recorder's sessions over the whole history, its gaps: the
    wowstats.coverage.recorder_gaps shape), from coverage_facts: the
    sessions' spans and each level's recorder_missed_s between its two dings."""
    facts = coverage_facts(ctx, char)
    spans = list(facts["spans"]) if facts else []
    if not spans:
        return [], []
    dings = {lv: ding for lv, ding, _m, _k in facts["levels"]}
    gaps = [{"level": lv, "from": _utc_s(dings.get(lv - 1)), "to": _utc_s(ding), "off_s": int(missed)}
            for lv, ding, missed, _k in facts["levels"] if (missed or 0) > 0]
    return spans, gaps


def combatlog_rows(m: Metrics | None) -> tuple[list[tuple], list[float]]:
    """wowstats.coverage.combatlog's inputs from the layer: each fight
    (start, end, unread lines, the log's layout) and each kill record's time."""
    if m is None:
        return [], []
    got = m.every("fight_t", metrics=["fight_s", "fight_lines_unread"], group_by=["fight_t", "log_layout"])
    fights = [(r["fight_t"], r["fight_t"] + (r["fight_s"] or 0), r["fight_lines_unread"] or 0, r["log_layout"])
              for r in got]
    kills = [r["record_t"] for r in m.every("record_t", metrics=["kill_records"], group_by=["record_t"],
                                             where=[{"dimension": "kind", "op": "=", "value": "kill"}])
             if r["kill_records"]]
    return fights, kills


def setup_combatlog(ctx: Ctx, char: str | None = None) -> dict | None:
    """The combat log on the player's PC, as the shipper's newest setup
    report says (missing.setup `combatlog`), None from a shipper that
    doesn't say."""
    return (_snapshot(ctx, char).get("setup") or {}).get("combatlog")


def combatlog_read(ctx: Ctx, char: str) -> tuple[tuple[int, str | None], dict | None]:
    """What the store holds of the character's combat log besides its
    fights (feed wow-combatlog), for wowstats.coverage.combatlog:
    - (lines, the newest one's time): the lines a shipper up to 0.13.5 sent,
      one event each. History: no shipper sends them since, and this count
      is the one place that still reads them;
    - what the runs since say they read (one event per log file and run,
      `kind: run`): {from, to, lines, unread, logs, advanced, version}, or
      None when there is none.
    Rows under the character's first name alone are its own
    (names.first_name_aliases); a row with no character counts for none."""
    from wowstats.stores import num

    first = char.replace(" ", "-").split("-")[0]
    spell = sorted({char, char.replace("-", " "), first})
    got = ctx.store.logs(f'feed:="wow-combatlog" char:in({", ".join(lq(n) for n in spell)}) '
                         "| stats by (char, kind) count() as n, max(_time) as last, sum(lines) as lines, "
                         "sum(unread) as unread, min(first) as first, count_uniq(log) as logs, "
                         "row_max(_time, advanced, version) as newest")
    keys = {*(r.get("char") for r in got), *_snapshot(ctx, char)["per"], char}
    alias = names.first_name_aliases(keys)
    mine = [r for r in got if r.get("char") and alias.get(r["char"], r["char"]) == char]
    old = [r for r in mine if not r.get("kind")]
    n = sum(int(r.get("n") or 0) for r in old)
    lines = (n, (max(str(r.get("last") or "") for r in old) or None) if n else None)
    runs = [r for r in mine if r.get("kind") == "run" and r.get("first")]
    if not runs:
        return lines, None
    top = max(runs, key=lambda r: str(r.get("last") or ""))
    try:
        newest = json.loads(top.get("newest") or "{}")
    except ValueError:
        newest = {}
    return lines, {"from": min(str(r["first"]) for r in runs), "to": str(top["last"]),
                   "lines": int(sum(num(r.get("lines")) for r in runs)),
                   "unread": int(sum(num(r.get("unread")) for r in runs)),
                   "logs": int(sum(num(r.get("logs")) for r in runs)),
                   "advanced": {"true": True, "false": False}.get(str(newest.get("advanced")).lower()),
                   "version": int(num(newest.get("version"))) or None}


def _utc_s(t) -> str | None:
    return None if t is None else datetime.fromtimestamp(float(t), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
