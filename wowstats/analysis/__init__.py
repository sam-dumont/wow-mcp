"""The play analysis (full view only): prep, recheck, judge, keep.

1. prep: the character's events from VictoriaLogs into an in-memory SQLite
   database, facts and neutral sums only (wowstats.analysis.prep);
2. explore: the user's own MCP client reads ten lanes, one at a time,
   each a question with facts measured in code (wowstats.analysis.lanes),
   judges them, asks its own questions with query_metric, read-only SQL
   and the knowledge base, then writes the synthesis
   (wowstats.analysis.passes), through the MCP tools
   (wowstats.mcp.analysistools). No model runs on the server
   (owner, 2026-11-18): the server holds the run's state and judges
   (wowstats.analysis.drive);
3. judge: each finding's evidence (a fact, a metric query or SQL) runs
   again and must give the numbers the model saw; the text is rendered from the re-run (wowstats.analysis.verify);
   the synthesis' clashes, nudges' feasibility and shared lines are checked
   the same way, in code;
4. recheck, nightly: every kept finding runs its SQL again on today's data;
   one that doesn't hold fades and is dropped once its weight is under
   MIN_WEIGHT. One that holds is still applicable (`last_checked`); it is
   better supported (weight, `confirmations`) only when there is play the
   last support didn't see (`data_mark`). No model. Only under the
   definitions it was judged with: a finding whose build (its `manifest`,
   wowstats.analysis.manifest) had another prep version, semantic model or
   reference data is "to revalidate" instead, until an analysis proposes
   it again.
5. keep: findings, nudges and the shared page's pattern lines go to
   ANALYSIS_STATE_DIR/chars/<char>/analysis.json, ranked, one file per
   character.

The knowledge base (kb.py, SQLite FTS5, every document with its source):
the Forever client's spell, zone, talent and class tables from wago.tools
(daily, cached); Polestar's forever-db quests, NPCs and items, its guides'
notes, dungeon runs, route model and rested constants, quoted
(data/kb-reference.json.gz, rebuilt with tools/kb/export.py from a Polestar
checkout); short levelling notes in data/kb/, written by an LLM from the
sources each names and labelled so. Forever first, Classic Era labelled
where it is the only source; no Wowhead, Icy Veins, Reddit or armory pages.

Where it shows: public, nothing. /zogzog/: the nudges as cards the server
builds from structured fields (verify.shared_card: what to do, the quests,
items and dungeons the nudge's KB ids name, the level it waits for), and
time per level. No text a model wrote goes there: a wording screen can't
promise free text never says where the character is now (review of 9 Dec
2026: "leave your present location in Duskwood" passed it). A nudge with
nothing allowed to name has no card; pattern lines stay in the full view.
Served by the full view on ANALYSIS_SHARE_PORT (that and nothing else) to
the publisher (ANALYSIS_SHARE_URL), which rebuilds each card's words
(verify.recheck_card) and seals them. Full view: everything, /api/analysis, the "How you play" section and
the MCP tool play_analysis.

Nothing from Battle.net enters the database, so the kept file holds only
the player's own game data (kept forever, like the events themselves). The recheck runs
nightly inside the full view's process group (start_schedule), for every
person on the server one after another, each in a child process with a time
cap, or `wow-stats analyse`, and logs one JSON line per character (event
analysis_recheck).

Environment: VL_URL, VL_ARCHIVE_URL, LOGS_FILTER, DEFAULT_CHAR (as the UI),
ANALYSIS_STATE_DIR (unset: off), ANALYSIS_HOUR (4, local: WOW_TIMEZONE, Europe/Brussels),
ANALYSIS_SHARE_PORT, and the KB's MODEL3D_CACHE_DIR / KB_GAME_TABLES.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path

from wowstats import __version__

STATE_FILE = "analysis.json"
MIN_WEIGHT = 0.25
MAX_WEIGHT = 3.0
MAX_KEPT = 40
SCHEMA = 1
# Findings kept without a manifest were judged by 0.6 (or a 0.7.0 release
# candidate before the manifest): recheck() carries them over once.
CARRIED_FROM = "0.6"


def carried_note(f: dict) -> str | None:
    """The one line the page and play_analysis show on a carried-over finding."""
    c = f.get("carried_over") or {}
    if not c.get("held"):
        return None
    return f"Numbers recomputed under {c.get('to')}, first judged under {c.get('from')}."

# What a driver's SQL may read, each with where its data comes from: the
# player's own game files (VictoriaLogs) or what the prep derives from them
# ("game", the only evidence a finding stands on: verify.history_read), the
# game's quest text ("text": play_sql reads it, no finding quotes it), the
# game client's item prices ("reference") and the prep's own documentation.
# Nothing from Battle.net (vm-wow) is in the database at all.
TABLES = {
    "records": "game", "positions": "game", "loot_items": "game", "xp": "game", "timeline": "game", "activity": "game",
    "spans": "game", "sessions": "game", "levels": "game", "route_steps": "game", "route_position": "game",
    "dungeon_runs": "game",
    "dungeon_trips": "game", "quests": "game", "quests_done": "game", "gold_moves": "game", "gold_spend": "game",
    "gold_ledger": "game", "auction_ledger": "game",
    "trainer_prices": "game", "class_rank_prices": "game",
    "gear": "game", "gear_sheets": "game", "professions": "game", "snapshots": "game",
    "upgrade_candidates": "game", "reps": "game", "offers": "game", "quest_rewards": "game",
    "spells_known": "game", "flight_nodes": "game", "attunement_steps": "game", "achievements_seen": "game",
    "char_stats": "game", "quest_kill_pace": "game", "fights": "game", "fight_measures": "game", "kill_speed": "game",
    "lockouts": "game",
    # A fight's detail. Some of its columns are other players' names (prep.NAME_COLUMNS).
    "fight_spells": "game", "fight_damage_sources": "game", "fight_creatures": "game", "fight_players": "game",
    "fight_auras": "game", "fight_deaths": "game", "death_fights": "game",
    "quest_text": "text", "item_values": "reference",
    "inventory": "game", "ah_prices": "game", "ah_upgrades": "game", "agg_session": "game",
    "agg_level": "game", "agg_zone": "game", "agg_hour": "game", "dictionary": "doc", "record_kinds": "doc",
    "meta": "doc",
    # The state history (wowstats.analysis.state).
    "state": "game", "state_changes": "game", "state_now": "game", "state_one": "game", "state_sources": "game",
    "state_by_session": "game", "spec_now": "game",
}
# The goals the owner gave the first analysis, in his words (2026-11-18):
# carried over when the single-character state of 0.3.x moves to its
# character's own file. Anyone else's come from the `goals` argument.
LEGACY_GOALS = ("It's not to speed run or minimax, it's to adapt to my playstyle but nudge me a bit when I'm "
                "wandering and losing time on nothing. And guide me for gear / XP.")


def log(*a) -> None:
    print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "analysis:", *a, file=sys.stderr, flush=True)


def state_dir(env: dict) -> Path | None:
    d = (env.get("ANALYSIS_STATE_DIR") or "").strip()
    return Path(d) if d else None


def _norm(char: str) -> str:
    """The name as the analysis compares it: spaces as hyphens, lower case,
    one Unicode form (an É typed two ways is the same É)."""
    return unicodedata.normalize("NFC", char.strip().replace(" ", "-")).lower()


def _legacy_key(char: str) -> str:
    """The folder name before 0.7: every other letter became `_`, so Ærin and
    Érin of one realm shared a folder."""
    return re.sub(r"[^a-z0-9-]", "_", char.strip().replace(" ", "-").lower())


def char_key(char: str) -> str:
    """A character's folder name: readable, plus a short hash of the full
    name so two names that fold to the same letters never share one."""
    n = _norm(char)
    slug = re.sub(r"_+", "_", re.sub(r"[^a-z0-9-]", "_", n))[:48]
    return f"{slug}.{hashlib.sha256(n.encode()).hexdigest()[:10]}"


_MOVE_LOCK = threading.Lock()


def _inside(state: Path, name: str) -> Path:
    """state/chars/<name>, refused if it would land anywhere else. The keys
    hold only a-z, 0-9, `-`, `_` and `.` before a hash, so it never does;
    the check says so where the path is made."""
    root = os.path.realpath(os.path.join(state, "chars"))
    p = os.path.normpath(os.path.join(root, name))
    if not p.startswith(root + os.sep):
        raise ValueError(f"not a character folder: {name!r}")
    return Path(p)


def char_dir(env: dict, char: str) -> Path | None:
    """One directory per character under the state dir. A folder from before
    0.7 moves to the new name the first time the character comes up, when
    it is this character's: its analysis names it, or the name had nothing
    to fold (2026-11-20 server review, info 5)."""
    d = state_dir(env)
    if d is None or not char:
        return None
    new, old = _inside(d, char_key(char)), _inside(d, _legacy_key(char))
    with _MOVE_LOCK:
        if not new.exists() and old.is_dir():
            named = str(_read(old / STATE_FILE).get("char") or "")
            folded = _legacy_key(char) != _norm(char)
            if (_norm(named) == _norm(char)) if named else not folded:
                with contextlib.suppress(OSError):
                    old.rename(new)
                    log(f"moved {old.name}/ to {new.name}/")
    return new


# Who writes a character's analysis files (analysis.json, drive.json): a
# server run's token while it runs (wowstats.analysis.auto), None for anyone
# else (the player's own MCP session, the nightly recheck). A server run that
# doesn't finish puts the files back only when nobody else wrote them since it
# started: the external review of 0.7.0-rc.5 found the rollback overwrote the
# player's own session on the same character. Review 2 of 0.7.0: the nightly
# recheck is a child process (start_schedule), and `wow-stats analyse` can be
# run by hand, so an in-memory watcher alone never saw them. Every write now
# goes through `writing`: an flock on the folder's LOCK_FILE, shared by every
# process, and a revision in REVISION_FILE bumped under it. A run rolls back
# only when the revision is still the one its own last write left.
WRITER: contextvars.ContextVar[str | None] = contextvars.ContextVar("analysis_writer", default=None)
LOCK_FILE = ".lock"
REVISION_FILE = "revision"
_WATCH: dict[str, dict[str, Guard]] = {}  # character folder -> {run token: its guard}
_WATCH_LOCK = threading.Lock()
_FOLDER_LOCKS: dict[str, list] = {}  # character folder -> [RLock, depth, fd]


@contextlib.contextmanager
def folder_lock(folder: Path):
    """The character folder, locked against every thread and process that
    writes it. Re-entrant in one process: the flock is taken once."""
    from wowstats.tenancy import _lock_fd

    with _WATCH_LOCK:
        held = _FOLDER_LOCKS.setdefault(str(folder), [threading.RLock(), 0, None])
    with held[0]:
        if held[1] == 0:
            folder.mkdir(parents=True, exist_ok=True)
            held[2] = os.open(folder / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
            _lock_fd(held[2], True)
        held[1] += 1
        try:
            yield
        finally:
            held[1] -= 1
            if held[1] == 0:
                _lock_fd(held[2], False)
                os.close(held[2])
                held[2] = None


def revision(folder: Path) -> int:
    """How many writes the folder has had (0: none since this file came)."""
    with contextlib.suppress(OSError, ValueError):
        return int((folder / REVISION_FILE).read_text(encoding="ascii").strip() or 0)
    return 0


class Guard:
    """A server run's watch on one character folder: who else wrote it
    in this process (`others`), and the revision its own last write left
    (`seen`), which any other process's write moves."""

    def __init__(self, folder: Path | None):
        self.folder, self.others, self.seen = folder, [], 0

    def other_writer(self) -> str | None:
        """Who else wrote the folder since the run started, None when nobody
        did and a rollback is safe. Call it under folder_lock."""
        if self.others:
            return self.others[0]
        if self.folder is not None and revision(self.folder) != self.seen:
            return "another process"
        return None


@contextlib.contextmanager
def writing(folder: Path):
    """Around every write to a character's analysis files: under the
    folder's lock, then one revision more, noted against every server run
    watching the folder other than the writer's own."""
    with folder_lock(folder):
        yield
        before = revision(folder)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".revision-")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(str(before + 1))
        os.replace(tmp, folder / REVISION_FILE)
        me = WRITER.get()
        with _WATCH_LOCK:
            for token, g in (_WATCH.get(str(folder)) or {}).items():
                if token != me:
                    g.others.append(me or "another session")
                    continue
                if before != g.seen:  # another process wrote between this run's own writes
                    g.others.append("another process")
                g.seen = before + 1


@contextlib.contextmanager
def guard(env: dict, char: str):
    """For a server run on one character: its writes carry its own token,
    and the Guard it yields notes every other writer of the character's
    files while it runs, in this process or another."""
    d = char_dir(env, char)
    token = uuid.uuid4().hex
    g = Guard(d)
    key = str(d) if d is not None else None
    if d is not None:
        with folder_lock(d):
            g.seen = revision(d)
            with _WATCH_LOCK:
                _WATCH.setdefault(key, {})[token] = g
    mark = WRITER.set(token)
    try:
        yield g
    finally:
        WRITER.reset(mark)
        if key is not None:
            with _WATCH_LOCK:
                _WATCH[key].pop(token, None)
                if not _WATCH[key]:
                    del _WATCH[key]


def _read(p: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        s = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(s, dict) and s.get("schema") == SCHEMA:
            return s
    return {}


def state_unreadable(env: dict, char: str) -> bool:
    """The character has a state file that can't be read as one (damaged,
    cut short, not ours to open). load_state gives {} for it, as for no
    file at all: whoever says "no analysis" from that asks here first."""
    from wowstats import answerdeps

    d = char_dir(env, char)
    if d is not None:
        answerdeps.note_path(d / STATE_FILE)  # whether it is there decides the answer: an input
    if d is None or not (d / STATE_FILE).is_file():
        return False
    try:
        return not isinstance(json.loads((d / STATE_FILE).read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return True


def load_state(env: dict, char: str) -> dict:
    """The character's kept analysis ({} when none). The single file of
    0.3.x (ANALYSIS_STATE_DIR/analysis.json, one character) is read as its
    character's until the next save moves it."""
    d = char_dir(env, char)
    if d is None:
        return {}
    s = _read(d / STATE_FILE)
    if s:
        migrate(s)
        return s
    legacy = _read(state_dir(env) / STATE_FILE)
    if legacy and str(legacy.get("char") or "").lower() == char.replace(" ", "-").lower():
        legacy.setdefault("goals", LEGACY_GOALS)
        migrate(legacy)
        return legacy
    return {}


def migrate(state: dict, now: str | None = None) -> int:
    """Every kept finding judged again on read by today's rules, one at a
    time: a finding today's rules refuse is marked, never dropped and never
    an exception, so the character's other findings and every answer built
    on them still read (0.11.1: one kept finding with `{:pct}` and no
    declared unit raised from here and took that character's overview, dungeons and
    plan answers down with it). Returns how many are marked; the next save
    keeps the migration.

    Two rules, each a mark to revalidate with its reason first:

    - Findings kept before the prose contract (verify.CONTRACT: every
      measured number a placeholder, every other one declared) keep their
      text; one that types a number its query doesn't fill and nothing
      declares is marked (`unbound_numbers`) until an analysis proposes it
      again, and its nudges and patterns are held meanwhile (standing).
      Before that, a typed number equal to exactly one value of its own
      kept result becomes that value's placeholder (verify.bind_results: the
      text reads the same today, and the recheck renders it again); the
      prose as typed stays in `migrated_templates`.
    - Any finding whose text today's renderer refuses on the row it was
      kept with (verify.kept_why: a percent on a column with no declared
      unit, or any other render error) is marked (`unrendered`). It still
      goes to the nightly recheck, which renders it on today's data and, as
      the docs say, fades it while the renderer refuses it.

    A flag a rule no longer raises is lifted.

    And the reasons of every finding to revalidate are said again against
    the definitions the server has now (_why_now): the recheck that marked
    it wrote them against that night's, and an upgrade since moves the
    prepared data's version without a recheck."""
    from . import manifest, verify

    now = now or datetime.now(UTC).isoformat(timespec="seconds")
    marked = 0
    builds = state.get("manifests") or {}
    runs = state.get("runs") or []
    serving = manifest.serving(builds.get((runs[-1] if runs else {}).get("manifest") or ""))
    for key, f in (state.get("findings") or {}).items():
        if not isinstance(f, dict):
            continue
        try:
            bad = _migrate_numbers(f)
            why = verify.kept_why(f)
        except Exception as e:  # noqa: BLE001  one finding's bug stays that finding's
            log(f"kept finding {key}: {type(e).__name__}: {e}")
            bad, why = f.get("unbound_numbers") or [], f"{verify.UNRENDERED_WHY}: {type(e).__name__}"
        if bad:
            f["unbound_numbers"] = bad
        elif f.pop("unbound_numbers", None) is not None:
            _lift(f, verify.UNBOUND_WHY)
        if why:
            f["unrendered"] = why
        elif f.pop("unrendered", None) is not None:
            _lift(f, verify.UNRENDERED_WHY)
        other = _why_now(key, f, builds, serving)
        if bad or why:
            _mark_unbound(f, now, other)
            marked += 1
        elif other is not None:
            f["revalidate"]["why"] = other or [HOLDS_AGAIN]
    return marked


# A finding marked to revalidate whose definitions are the server's again
# (a rollback): still not rechecked, and the next recheck runs it.
HOLDS_AGAIN = "judged under the definitions the server has again: the next recheck runs it"


def awaits_analysis(f: dict) -> bool:
    """Whether a kept finding waits for an analysis to judge it again: marked
    `revalidate` for a reason that stands. One whose definitions are the
    server's again (HOLDS_AGAIN) is the recheck's: no run is handed it and
    none retires it."""
    mark = f.get("revalidate")
    return bool(mark) and mark.get("why") != [HOLDS_AGAIN]


def _why_now(key: str, f: dict, builds: dict, serving: dict | None) -> list[str] | None:
    """Why a finding marked to revalidate is, against what the server serves
    now (manifest.serving) instead of the build of the recheck that marked
    it. None: nothing to say again (not marked, no build it was judged
    under on record, no last build), the reasons it has stand."""
    from . import manifest

    judged = builds.get(f.get("manifest") or "")
    if serving is None or not judged or not f.get("revalidate"):
        return None
    try:
        return manifest.changed(judged, serving, f)
    except Exception as e:  # noqa: BLE001  one finding's bug stays that finding's
        log(f"kept finding {key}: {type(e).__name__}: {e}")
        return None


def _migrate_numbers(f: dict) -> list[str]:
    """The numbers a finding kept before the prose contract types that can't
    stand after binding what it can to its kept result ([] for one under
    the contract)."""
    from . import verify

    if f.get("contract") == verify.CONTRACT:
        return []
    bad = verify.unbound(f)
    if bad:
        tpls, bound = verify.bind_results(f, bad)
        if bound:
            f.setdefault("migrated_templates", verify.templates(f))
            verify.set_templates(f, tpls)
            f["bound_on_migration"] = [*(f.get("bound_on_migration") or []), *bound]
            bad = verify.unbound(f)
    return bad


def _lift(f: dict, prefix: str) -> None:
    """Drops the revalidate reasons a lifted flag gave."""
    why = [w for w in (f.get("revalidate") or {}).get("why") or [] if not str(w).startswith(prefix)]
    if why:
        f["revalidate"]["why"] = why
    else:
        f.pop("revalidate", None)


def _mark_unbound(f: dict, now: str, other: list[str] | None = None) -> None:
    """Marks a finding migrate refuses to revalidate, with its reasons first
    (unbound numbers, then a text today's renderer refuses), then `other`
    (today's definition changes; None keeps the reasons it already had)."""
    from . import verify

    mine = (verify.UNBOUND_WHY, verify.UNRENDERED_WHY)
    first = []
    if f.get("unbound_numbers"):
        first.append(f"{verify.UNBOUND_WHY} ({', '.join(f['unbound_numbers'])})")
    if f.get("unrendered"):
        first.append(f"{verify.UNRENDERED_WHY} ({f['unrendered']})")
    old = (f.get("revalidate") or {}).get("why") or []
    rest = [w for w in old if not str(w).startswith(mine)] if other is None else other
    f["revalidate"] = {"since": (f.get("revalidate") or {}).get("since") or now, "why": [*first, *rest]}


def save_state(env: dict, char: str, state: dict) -> None:
    d = char_dir(env, char)
    if d is None:
        return
    with writing(d):
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".analysis-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, d / STATE_FILE)
        old = state_dir(env) / STATE_FILE
        if old.exists() and str(_read(old).get("char") or "").lower() == char.replace(" ", "-").lower():
            old.unlink(missing_ok=True)


def characters(env: dict) -> list[str]:
    """Every character with a kept analysis (their own names, from the files)."""
    d = state_dir(env)
    if d is None:
        return []
    out = {str(_read(p).get("char") or "") for p in (d / "chars").glob(f"*/{STATE_FILE}")}
    out.add(str(_read(d / STATE_FILE).get("char") or ""))
    return sorted(c for c in out if c)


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


def other_players(store, stream: str, char: str) -> set[str]:
    """Names of other players this character met: kept out of the database,
    used only to screen the shared page's lines."""
    names = sorted({char, char.replace("-", " ")})
    cf = "char:in(" + ", ".join(json.dumps(n) for n in names) + ")"
    out = set()
    with contextlib.suppress(Exception):
        for r in store.vl(f"{stream} {cf} feed:wow-player | stats by (player) count() n"):
            p = str(r.get("player") or "")
            if p:
                out.add(p)
                out.add(p.split("-")[0])
    return out


def weights_for(env: dict, char: str) -> str | None:
    """The spec the player chose to score this character's gear for
    (WEIGHTS: Name-Realm:spec,...), read by views.settings_from_env, the
    one reader the page and the MCP use."""
    from wowstats.views import settings_from_env

    return settings_from_env(env).weights.get(char)


def advice_for(rows: list[dict], char: str, env: dict) -> dict | None:
    """The gear advice with every upgrade, for prep's upgrade_candidates and
    the worn items' fit (None without a sheet)."""
    from wowstats import gear, gearmode

    try:
        # The PvP rewards toggle the page and the MCP keep (wowstats.gearmode).
        return gear.advise_rows(rows, weights_for(env, char), mode=gearmode.saved(env, char),
                               pvp=gearmode.pvp(env, char))
    except gear.GearError as e:
        log(f"no gear advice for the prep: {e}")
        return None


def prices_for(store, env: dict, char: str | None = None) -> list[dict]:
    """The Auctionator scans for prep's ah_prices and ah_upgrades: the price
    list's own read (wowstats.ahshared.price_rows, one row per item, house
    and scan day; on an install with several people the shared scans of this
    person's houses), over PRICE_DAYS. No row says who scanned. A store that
    can't answer leaves the tables empty, never the analysis."""
    from datetime import UTC, datetime, timedelta

    from wowstats import ahshared

    if store is None:
        return []
    try:
        days = int(env.get("PRICE_DAYS") or ahshared.PRICE_DAYS)
        rows = ahshared.price_rows(store, ahshared.location(env), start=datetime.now(UTC) - timedelta(days=days))
        return ahshared.for_character(store, char, rows)[1] if char else rows
    except Exception as e:  # noqa: BLE001 - prices are optional: the analysis runs without them
        log(f"no auction scans for the prep: {e}")
        return []


def scoring_for(advice: dict | None) -> dict:
    """Record the rules used for the very candidates written to this build."""
    from wowstats import dataversions

    if not advice:
        return {"spec": None}
    versions = dataversions.versions()
    fdb = versions.get("foreverdb", {})
    client = versions.get("client_build", {})
    return {"spec": advice["spec"]["key"], "mode": (advice.get("mode") or {}).get("key"),
            "pvp_rewards": advice["pvp_rewards"]["on"],
            "gear_model": versions.get("gear_weights", {}).get("revision"),
            "item_sources": fdb.get("data_version"), "set_bonuses": fdb.get("weights_data_version"),
            "client_items": client.get("items"), "client_crafting": client.get("crafting")}


def tables_of(db) -> tuple[list[str], int]:
    """The tables a run should look at (those with rows), and their column
    count: the run's coverage is measured against these."""
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid")
             if r[0] not in ("dictionary", "meta", "record_kinds")]
    names = [t for t in names if db.execute(f'SELECT EXISTS (SELECT 1 FROM "{t}")').fetchone()[0]]
    cols = sum(len(db.execute(f'PRAGMA table_info("{t}")').fetchall()) for t in names)
    return names, cols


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
    (wowstats.eventcache), left out when unknown, never guessed."""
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
    (`semantic_reads`, wowstats.analysis.definitions): a metric it doesn't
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
            _mark_unbound(f, now, other)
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


def finish(env: dict, char: str, state: dict, kept: dict, nudges: list, patterns: list, db, knowledge,
           players: set[str], info: dict, now: str, build: dict | None = None, sem: tuple = (None, None),
           as_of: str | None = None) -> dict:
    """Screen, rank and save: shared by the nightly recheck and a driver's
    synthesis. `sem` is the caller's semantic layer and its runner, when it
    has them (else time_budget makes its own copy). A nudge or pattern stands only on findings still kept and not
    doubtful; a line with a number nobody re-ran goes; the shared page's
    lines are screened for numbers, times, dates and names."""
    from . import verify

    dropped = info.setdefault("dropped", [])

    def unsound(keys) -> str:
        if not keys:
            return "names no finding"
        bad = [k for k in keys if k not in kept or kept[k].get("doubtful")]
        return ("rests on " + ", ".join(f"{k} ({'doubtful' if k in kept else 'not kept'})" for k in bad)) if bad else ""

    def screen(lines, what):
        out = []
        for line in lines:
            why = unsound(line.get("findings"))
            if why:
                dropped.append(f"{what} \"{str(line.get('text') or '')[:60]}\": {why}")
            else:
                out.append(line)
        return out

    nudges = screen(nudges, "nudge")
    patterns = screen(patterns, "pattern")
    for what, lines in (("nudge", nudges), ("pattern", patterns)):
        said = [x for x in lines if any(verify.gendered(str(x.get(p) or "")) for p in ("text", "gist", "next_step"))]
        for line in said:
            dropped.append(f"{what} \"{str(line.get('text') or '')[:60]}\": says he or she")
            lines.remove(line)
    for n in nudges:
        for part in ("text", "gist"):
            if verify.literal_numbers((n.get("tpl") or {}).get(part) or n.get(part, "")):
                if part == "text":
                    dropped.append(f"nudge \"{n['text'][:60]}\": a number above 100 typed into its text")
                n[part] = ""
    nudges = [n for n in nudges if n["text"]]
    # Owner, 2026-11-18: everything shown is actionable. A pattern line
    # describes; it stays in the full view and the MCP. /zogzog/ gets each
    # nudge as a card the server builds from structured fields
    # (verify.shared_card: its quests, items and dungeons, its level), never
    # the model's words (owner, 9 Dec 2026), and no card when nothing
    # allowed is left. Its words are checked against this character's other
    # players, which the share port can't do again.
    people = verify.banned_people(db, knowledge, players)
    for line in patterns:
        line["shareable"], line["why_not"] = False, "a description, not an action: full view only"

    def title_of(i: str) -> str | None:
        if i.startswith("dungeon:"):  # the dungeon list's own name (kbrows: dungeon:<area id>[:wing])
            from wowstats.plan import dungeonview

            return (dungeonview.known_areas().get(i.split(":")[1]) or {}).get("name")
        d = (knowledge.get([i]) or [{}])[0] if knowledge is not None else {}
        return None if d.get("missing") else d.get("title")

    for n in nudges:
        card = verify.shared_card(n, title_of)
        low = (card or {}).get("text", "").lower()
        if card and any(re.search(r"(?<!\w)" + re.escape(p.strip().lower()) + r"(?!\w)", low)
                        for p in people[0] if p.strip()):
            card = None
        n["share_card"] = card
        n["shareable"], n["why_not"] = (True, "") if card else (False, "no quest, item or dungeon to name")
        # A state from before (a nudge screened as words) is never shared until a run builds its card.
        n["screen"] = "card"
    kept, cut = capped(kept)
    if cut:  # on the run's record, by key: never cut in silence
        info["cut"] = [*info.get("cut", []), *cut]
    # A line on a finding to revalidate is kept (it comes back once the
    # finding is judged again) but held: out of every "do now" list.
    info["on_hold"] = 0
    for line in (*nudges, *patterns):
        waits = held_on(line, kept)
        if waits:
            line["on_hold"] = waits
            info["on_hold"] += 1
        else:
            line.pop("on_hold", None)
    newest = db.execute("SELECT value FROM meta WHERE key='last_record'").fetchone()[0]
    if as_of:
        info["as_of"] = as_of
    runs = (state.get("runs") or [])[-29:] + [info]
    from . import manifest

    # as_of: the newest event of the build this run read (wowstats.eventcache),
    # the data every answer from this state stands on; none when unknown.
    state = {k: v for k, v in state.items() if k != "as_of"} | ({"as_of": as_of} if as_of else {})
    out = {**state, "schema": SCHEMA, "char": char, "updated": now, "newest_event": newest, "findings": kept,
           "manifests": manifest.kept(state.get("manifests"), kept, build),
           "nudges": nudges, "patterns": patterns, "runs": runs,
           "kb": {"docs": len(knowledge), "kinds": knowledge.kinds(), "game_build": knowledge.meta.get("game_build"),
                  "polestar": (knowledge.meta.get("polestar") or {}).get("tag")},
           "time_budget": time_budget(db, *sem),
           # The character's level on this build: a finding about a level it has left reads as an observation.
           "level": current_level(db, *sem)}
    save_state(env, char, out)
    return out


def store_of(env: dict):
    from wowstats.eventstore import events_location
    from wowstats.stores import Store, env_account

    return Store(events_location(env), env.get("VL_ARCHIVE_URL", ""), "",
                 env.get("LOGS_FILTER", "feed:wow-*"), int(env.get("VL_ARCHIVE_AFTER_DAYS", "89")),
                 profile_vm_url="",  # no vm-wow: Battle.net data never enters the analysis
                 account_id=env_account(env))  # the person's tenant (wowstats.tenancy)


def _duck_runner(db):
    """The DuckDB runner for the recheck, built on first use (None without DuckDB)."""
    made: list = []

    def get():
        from . import duck, duckproc, semantic

        if not duck.available():
            return None
        if not made:
            con = duck.mirror(db, TABLES, rows=False)
            views = semantic.prepare(con)
            made.append(duck.ReadOnlyDuck(con, worker=duckproc.Worker(db, TABLES, views=views)))
        return made[0]

    return get


def _fact_runner(db):
    """The lanes' facts on this build for the recheck, computed on first use
    (lanes.pack): only when a kept finding cites one."""
    made: list = []

    def get():
        from . import lanes

        if not made:
            made.append(lanes.Runner(lanes.facts_of(lanes.pack(db))))
        return made[0]

    return get


def run(env: dict | None = None, char: str | None = None, rows: list[dict] | None = None,
        players: set[str] | None = None, knowledge=None) -> dict:
    """The nightly recheck of one character: prep, re-run every kept
    finding, screen and rank, save. No model. `rows`, `players` and
    `knowledge` are for tests and local runs; the defaults read the stores
    and the KB."""
    from wowstats.mcp import route

    from . import kb, manifest, prep
    from .sql import ReadOnly

    env = dict(os.environ if env is None else env)
    t0 = time.time()
    char = prep.norm(char or env.get("DEFAULT_CHAR", ""))
    if not char:
        raise SystemExit("analysis: no character (DEFAULT_CHAR or --char)")
    store = None
    if rows is None or players is None:
        store = store_of(env)
    as_of = None
    if rows is None:
        from wowstats import eventcache

        with eventcache.reading() as seen:
            rows = prep.source_events(store, store.stream, char)
        as_of = eventcache.as_of(seen, char)
    if players is None:
        players = other_players(store, store.stream, char)
    knowledge = knowledge if knowledge is not None else kb.shared(env)
    ref = route.reference()
    advice = advice_for(rows, char, env)
    db = prep.build(rows, char, ref, map_sizes=knowledge.meta.get("ui_map"),
                    advice=advice, prices=prices_for(store, env, char))
    build = manifest.build(db, rows, knowledge, ref, scoring=scoring_for(advice))
    now = datetime.now(UTC).isoformat(timespec="seconds")
    state = load_state(env, char)
    kept: dict[str, dict] = dict(state.get("findings") or {})
    info = {"at": now, "kind": "recheck", "char": char, "manifest": build["id"], "confirmed": 0, "still": 0,
            "faded": 0, "revalidate": 0, "carried_over": 0, "dropped": []}
    recheck(kept, ReadOnly(db), now, info, duck=_duck_runner(db), mark=data_mark(db), build=build,
            builds=state.get("manifests"), as_of=as_of, facts=_fact_runner(db))
    info["seconds_total"] = round(time.time() - t0, 1)
    from . import semantic

    sem = semantic.local(db)  # one copy for the level now and the time budget
    level = current_level(db, *sem)
    nudges = bind([n for n in state.get("nudges") or [] if isinstance(n, dict)], kept, level, info["dropped"], "nudge")
    patterns = bind([p for p in state.get("patterns") or [] if isinstance(p, dict)], kept, level, info["dropped"],
                    "pattern")
    out = finish(env, char, state, kept, nudges, patterns, db, knowledge,
                 players, info, now, build, sem, as_of)
    print(json.dumps({"event": "analysis_recheck", "component": "wow", "findings": len(out["findings"]),
                      **{k: info[k] for k in ("confirmed", "still", "faded", "revalidate", "carried_over",
                                                 "seconds_total")},
                      "dropped": len(info["dropped"])}, separators=(",", ":")), file=sys.stderr, flush=True)
    return out


def run_all(env: dict | None = None, failed: list[str] | None = None) -> list[str]:
    """The recheck of every character with a kept analysis (and
    DEFAULT_CHAR, so its time per level is there from the first night).
    A character whose store read fails (stores.SourceError, IncompleteRead
    included) keeps its last answer, is named in `failed`, and the others
    are still rechecked: one person's store never holds up the rest."""
    from wowstats.stores import SourceError

    env = dict(os.environ if env is None else env)
    chars = characters(env)
    dc = (env.get("DEFAULT_CHAR") or "").strip().replace(" ", "-")
    if dc and dc.lower() not in {c.lower() for c in chars}:
        chars.append(dc)
    done = []
    for c in chars:
        try:
            run(env, c)
            done.append(c)
        except LookupError as e:
            log(f"{c}: {e}")
        except SourceError as e:
            log(f"{c}: not rechecked, the store didn't answer whole: {e}")
            if failed is not None:
                failed.append(c)
    return done


def current_level(db, layer=None, ro=None) -> int | None:
    """The level on the newest record that carries one (the layer's level_now)."""
    from . import semantic

    if layer is None:
        layer, ro = semantic.local(db)
    got = semantic.run(layer, ro, {"metrics": ["level_now"]})
    return got["rows"][0][0] if got["rows"] else None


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


TIME_BUDGET = (("online_s", "online_s"), ("instance_s", "dungeon_s"), ("taxi_s", "taxi_s"), ("ride_s", "ride_s"),
               ("dead_s", "dead_s"), ("afk_s", "afk_s"), ("combat_s", "combat_s"), ("xp_gained", "xp_gained"),
               ("played_s", "played_s"), ("planned_s", "class_planned_s"))


def time_budget(db, layer=None, ro=None) -> list[dict]:
    """Per level the Recorder saw (online time or a record): online time and
    the neutral splits the prep keeps (no category of its own), next to the
    route planner's time for the class. All metrics of the semantic layer
    (`layer` and `ro`, else a copy of `db` of its own: semantic.local)."""
    from . import semantic

    if layer is None:
        layer, ro = semantic.local(db)
    # kill_records marks a level the records have (0, never NULL, there).
    names = [m for _, m in TIME_BUDGET] + ["kill_records"]
    by: dict = {}
    for part in (names[:7], names[7:]):  # a question holds 8 metrics at most
        got = semantic.run(layer, ro, {"metrics": part, "group_by": ["level"], "limit": semantic.MAX_LIMIT})
        if got["more"]:
            raise RuntimeError(f"more than {semantic.MAX_LIMIT} levels")
        for v in got["rows"]:
            r = dict(zip(got["columns"], v, strict=True))
            by.setdefault(r["level"], {}).update(r)
    out = []
    for _, r in sorted(by.items(), key=lambda x: (x[0] is not None, x[0] or 0)):
        r = {n: r.get(n) for n in ("level", *names)}
        if r["online_s"] is None and r["kill_records"] is None:
            continue  # a level with a split or a plan only: nothing the Recorder saw
        row = {"level": r["level"]}
        for k, metric in TIME_BUDGET:
            v = r[metric]
            v = 0 if v is None and k not in ("played_s", "planned_s") else v
            row[k] = round(v) if isinstance(v, float) else v
        out.append(row)
    return out


# ---------------------------------------------------------------- answers

RUN_KEYS = ("at", "kind", "by", "via", "driver", "passes", "coverage", "lanes", "findings", "clashes",
            "feasibility", "new", "confirmed", "faded", "revalidate", "carried_over", "manifest", "dropped",
            "retired", "cut", "resumed", "refused", "seconds_total")


def explored(runs: list[dict]) -> dict | None:
    """The last run that explored: a client's run or the server's own
    (wowstats.analysis.auto). Runs kept before `kind` existed carry none: one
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

    s = load_state(env, char) if char else {}
    if not s:
        return {"available": False, "why": "no analysis yet" if state_dir(env) else "analysis off"}
    route = (route_for(s) or {}) if route_for and s.get("findings") else {}
    if tier == "zogzog" and not route:
        # The share port reads saved text alone. Only share actionable
        # directions when their guide position can be checked.
        route = {"unavailable": True}
    findings = []
    past_route = False
    moved = set()
    for f in rank((s.get("findings") or {}).values()):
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
    lines = standing(s, route, moved)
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
                         | ({"carried_note": carried_note(f)} if carried_note(f) else {})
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
            "refresh": refresh_policy(env),
            # `build`: the manifest of that run, under the run it belongs to. It names the prepared
            # data's version that run had, which an upgrade since has moved: what the server serves
            # now is analysis_status.version.now and the "now" side of every finding's `revalidate`.
            "last_run": {k: last.get(k) for k in RUN_KEYS}
            | {"build": (s.get("manifests") or {}).get(last.get("manifest") or "")},
            "last_analysis": {k: explored_run.get(k) for k in RUN_KEYS} if explored_run else None,
            "runs": [{k: r.get(k) for k in ("at", "kind", "driver", "new", "confirmed", "faded", "revalidate",
                                            "carried_over", "seconds_total")}
                     for r in runs[-14:]], "kb": s.get("kb")}


# ---------------------------------------------------------------- schedule

SCHEDULE_FILE = "recheck.json"


def due(env: dict, last_at: str | None, now: datetime | None = None) -> bool:
    """Nightly: once a local day, from ANALYSIS_HOUR on (local time, WOW_TIMEZONE);
    never run before: at once."""
    from wowstats import timebounds as tb

    from .prep import TZ

    now = tb.local(now or datetime.now(UTC), TZ)
    if not last_at:
        return True
    last_day = tb.local_day(datetime.fromisoformat(last_at), TZ)
    return last_day < now.date() and now.hour >= int(env.get("ANALYSIS_HOUR", "4"))


# A person's recheck runs in its own child process, killed past this: one
# person's history can't hold the night up for everyone after them.
RECHECK_TIMEOUT_S = 1800


def refresh_policy(env: dict) -> dict:
    """How the kept findings stay current, for the page and play_analysis:
    when the deterministic recheck runs, what it does, and when it last ran
    for this person (their state folder's recheck.json)."""
    from .prep import TZ

    hour = int(env.get("ANALYSIS_HOUR", "4"))
    last = {}
    d = state_dir(env)
    if d is not None:
        with contextlib.suppress(OSError, ValueError):
            last = json.loads((d / SCHEDULE_FILE).read_text(encoding="utf-8"))
    return {"recheck": "nightly", "hour": hour, "timezone": str(getattr(TZ, "key", TZ)),
            "how": (f"Every night from {hour:02d}:00 ({getattr(TZ, 'key', TZ)}), once new play has arrived, each "
                    "kept finding's query runs again on the latest data, without a model, and its text is "
                    "rendered again from the result. A finding marked to revalidate isn't rechecked: the next "
                    "analysis judges it again, and retires it when it ends without proposing it again."),
            "last_recheck": last.get("at") if isinstance(last, dict) else None}


def _child_recheck(env: dict) -> int:
    """`wow-stats analyse` for one person, in a child process with their
    environment and a time cap. No model runs there (analysis.main)."""
    try:
        p = subprocess.run([sys.executable, "-m", "wowstats", "analyse"], env={**os.environ, **env},
                           timeout=RECHECK_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        log(f"recheck stopped after {RECHECK_TIMEOUT_S} s")
        return -9
    return p.returncode


def recheck_pass(targets, run_one=None, now: datetime | None = None) -> list[dict]:
    """One look at every person (`targets`: [(env, newest_event)], the owner
    first), one after another: a person whose recheck is due (once a local
    day, from ANALYSIS_HOUR) and who has played since their last one is
    rechecked by `run_one(env)` (default: a child process, _child_recheck),
    and their own recheck.json records it, failed or not. A person with no
    kept analysis (and no DEFAULT_CHAR) is skipped. Returns what ran.
    The friends' were never rechecked before 2026-11-22: the schedule ran on
    the owner's environment only (external review, 2026-11-22)."""
    run_one = run_one or _child_recheck
    ran = []
    for env, newest_event in targets:
        d = state_dir(env)
        if d is None:
            continue
        mark = d / SCHEDULE_FILE
        try:
            last = {}
            with contextlib.suppress(OSError, ValueError):
                last = json.loads(mark.read_text(encoding="utf-8"))
            if not due(env, last.get("at"), now):
                continue
            if not characters(env) and not (env.get("DEFAULT_CHAR") or "").strip():
                continue
            newest = newest_event() if last and newest_event is not None else None
            if last and not (newest and newest > last.get("at", "")):
                continue
            log(f"starting the nightly recheck in {d}")
            code = run_one(env)
            log(f"recheck ended ({code}) in {d}")
            # Failed or not, the day is done: no retry loop.
            d.mkdir(parents=True, exist_ok=True)
            mark.write_text(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), "exit": code}),
                            encoding="utf-8")
            ran.append({"state": str(d), "exit": code})
        except Exception as e:  # noqa: BLE001 - one person's failure never stops the others
            log(f"schedule: {d}: {e!r}")
    return ran


def start_schedule(targets) -> threading.Thread | None:
    """A daemon thread in the full view: every 10 minutes, recheck_pass over
    `targets()`, every person the server holds (the owner first), one at a
    time. None when the analysis is off for the first of them (the owner,
    or the only person)."""
    first = next(iter(targets()), None)
    if first is None or state_dir(first[0]) is None:
        return None

    def loop():
        time.sleep(120)
        while True:
            try:
                recheck_pass(targets())
            except Exception as e:  # noqa: BLE001 - the UI must stay up
                log(f"schedule: {e!r}")
            time.sleep(600)

    t = threading.Thread(target=loop, name="analysis", daemon=True)
    t.start()
    return t


def shared(env: dict) -> dict:
    """The /zogzog/ shape of every character with a kept analysis."""
    chars = {}
    for c in characters(env):
        a = answer(env, c, "zogzog")
        if a.get("available"):
            chars[a["char"]] = a
    return {"available": bool(chars), "chars": chars}


def share_server(env: dict, tenancy=None):
    """ANALYSIS_SHARE_PORT: a second listener for the publisher and the
    exporter next to the full view: GET /analysis.json with the /zogzog/
    shape (screened lines and time per level) for the publisher. Never
    routed from outside.

    Every request carries `Authorization: Bearer <token>` from
    ANALYSIS_SHARE_TOKEN_FILE (made on first start when missing: 0600, in
    the state dir by default), whatever the network: a network policy is
    one deployment's luck, and on a flat Docker network or a published port
    the sealed tier's lines and the users list were anyone's (pre-publication
    review M3). It binds to ANALYSIS_SHARE_BIND, BIND by default.

    The lines are per character ({available, chars: {...}}, shared()).
    With several people (wowstats.tenancy) it also answers
    /analysis.json?slug=<slug> (that person's lines), /users.json (who has a
    site and what is on: no hashes, no keys) for the publisher,
    /profile-characters (every person's characters, "<account_id>\t<name>"
    per line) for the exporter, /hosts.json (each site's host) for the host's DNS automation, and
    /assets/<slug>/{build,table/<Name>,file/<id>} (that person's 3D files, wowstats.assets.RemoteStore)
    and /items/<slug>/facts (that person's item facts, wowstats.itemfacts.RemoteFacts)
    for the publisher; the publisher POSTs its pass to /publisher.json (the owner's overview)."""
    port = (env.get("ANALYSIS_SHARE_PORT") or "").strip()
    if not port or (state_dir(env) is None and tenancy is None):
        return None
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    from wowstats import guard

    token = guard.share_token(env)

    def analysis_of(slug: str) -> dict:
        if tenancy is None or not slug:
            return shared(env) if state_dir(env) else {"available": False, "chars": {}}
        u = tenancy.registry.by_slug(slug)
        if u is None or not u.active:
            return {"available": False, "chars": {}}
        return shared(tenancy.env_for(u))

    class H(BaseHTTPRequestHandler):
        timeout = 30  # a slow client holds one thread, not one forever

        def do_GET(self):  # noqa: N802
            if not guard.bearer_ok(self.headers, token):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Bearer realm="wow-stats share"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            u = urlsplit(self.path)
            qs = parse_qs(u.query)
            m = re.fullmatch(r"/assets/([a-z0-9]{2,20})/(.{1,60})", u.path) if tenancy is not None else None
            if m:
                from wowstats import assets

                person = tenancy.registry.by_slug(m.group(1))
                if person is None or not person.active:
                    return self.reply(404, b"")
                return assets.share_route(self, Path(tenancy.env_for(person)["MODEL3D_ASSETS_DIR"]), m.group(2))
            m = re.fullmatch(r"/items/([a-z0-9]{2,20})/facts", u.path) if tenancy is not None else None
            if m:
                from wowstats import itemfacts

                person = tenancy.registry.by_slug(m.group(1))
                if person is None or not person.active:
                    return self.reply(404, b"")
                return itemfacts.share_route(self, itemfacts.default_dir(tenancy.env_for(person)))
            if u.path == "/analysis.json":
                body, ctype = json.dumps(analysis_of(qs.get("slug", [""])[0])).encode(), "application/json"
            elif tenancy is not None and u.path == "/users.json":
                body, ctype = json.dumps(tenancy.users_json()).encode(), "application/json"
            elif tenancy is not None and u.path == "/hosts.json":
                body, ctype = json.dumps({"hosts": tenancy.host_list()}).encode(), "application/json"
            elif tenancy is not None and u.path == "/profile-characters":
                body = "".join(f"{a}\t{c}\n" for a, c in tenancy.profile_characters()).encode()
                ctype = "text/plain"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def reply(self, code: int, body: bytes, ctype: str = "application/octet-stream") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            """POST /publisher.json: the publisher's report of its last pass
            (wowstats.admin.take_report), for the owner's overview."""
            if not guard.bearer_ok(self.headers, token):
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if tenancy is None or urlsplit(self.path).path != "/publisher.json":
                self.send_error(404)
                return
            from wowstats import admin

            try:
                n = int(self.headers.get("Content-Length") or "-1")
            except ValueError:
                n = -1
            ok = 0 <= n <= admin.REPORT_MAX_BYTES and admin.take_report(tenancy, self.rfile.read(n))
            self.send_response(204 if ok else 400)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    bind = (env.get("ANALYSIS_SHARE_BIND") or env.get("BIND") or "127.0.0.1").strip()
    srv = ThreadingHTTPServer((bind, int(port)), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="analysis-share", daemon=True).start()
    return srv


def main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="wow-stats analyse",
                                 description="the nightly recheck: every kept finding's SQL re-run on today's data")
    ap.add_argument("--char", help="one character (default: every character with a kept analysis)")
    a = ap.parse_args(argv)
    if a.char:
        run(char=a.char)
        return 0
    failed: list[str] = []
    run_all(failed=failed)
    return 1 if failed else 0
