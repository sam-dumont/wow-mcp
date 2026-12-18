"""One analysis run: the character's inputs (advice, prices, scoring), the prep database, the
recheck of every kept finding, and what is saved (finish). `wow-forever-coach analyse` is main.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from datetime import UTC, datetime

from wow_forever_coach import dataversions, route
from wow_forever_coach.analysis import keeping, readable, statefiles
from wow_forever_coach.eventstore import events_location
from wow_forever_coach.stores import SourceError, env_account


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
    (WEIGHTS: Name-Realm:spec,...), read by settings.settings_from_env, the
    one reader the page and the MCP use."""
    from wow_forever_coach.settings import settings_from_env

    return settings_from_env(env).weights.get(char)


def advice_for(rows: list[dict], char: str, env: dict) -> dict | None:
    """The gear advice with every upgrade, for prep's upgrade_candidates and
    the worn items' fit (None without a sheet)."""
    from wow_forever_coach import gearmode
    from wow_forever_coach.gear import advice as gearadvice
    from wow_forever_coach.gear import tables as geartables

    try:
        # The PvP rewards toggle the page and the MCP keep (wow_forever_coach.gearmode).
        return gearadvice.advise_rows(rows, weights_for(env, char), mode=gearmode.saved(env, char),
                                      pvp=gearmode.pvp(env, char))
    except geartables.GearError as e:
        statefiles.log(f"no gear advice for the prep: {e}")
        return None


def prices_for(store, env: dict, char: str | None = None) -> list[dict]:
    """The Auctionator scans for prep's ah_prices and ah_upgrades: the price
    list's own read (wow_forever_coach.ahshared.price_rows, one row per item, house
    and scan day; on an install with several people the shared scans of this
    person's houses), over PRICE_DAYS. No row says who scanned. A store that
    can't answer leaves the tables empty, never the analysis."""
    from datetime import UTC, datetime, timedelta

    from wow_forever_coach import ahshared

    if store is None:
        return []
    try:
        days = int(env.get("PRICE_DAYS") or ahshared.PRICE_DAYS)
        rows = ahshared.price_rows(store, ahshared.location(env), start=datetime.now(UTC) - timedelta(days=days))
        return ahshared.for_character(store, char, rows)[1] if char else rows
    except Exception as e:  # noqa: BLE001 - prices are optional: the analysis runs without them
        statefiles.log(f"no auction scans for the prep: {e}")
        return []


def scoring_for(advice: dict | None) -> dict:
    """Record the rules used for the very candidates written to this build."""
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
            from wow_forever_coach.plan import dungeonview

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
    kept, cut = keeping.capped(kept)
    if cut:  # on the run's record, by key: never cut in silence
        info["cut"] = [*info.get("cut", []), *cut]
    # A line on a finding to revalidate is kept (it comes back once the
    # finding is judged again) but held: out of every "do now" list.
    info["on_hold"] = 0
    for line in (*nudges, *patterns):
        waits = keeping.held_on(line, kept)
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

    # as_of: the newest event of the build this run read (wow_forever_coach.eventcache),
    # the data every answer from this state stands on; none when unknown.
    state = {k: v for k, v in state.items() if k != "as_of"} | ({"as_of": as_of} if as_of else {})
    out = {**state, "schema": statefiles.SCHEMA, "char": char, "updated": now, "newest_event": newest, "findings": kept,
           "manifests": manifest.kept(state.get("manifests"), kept, build),
           "nudges": nudges, "patterns": patterns, "runs": runs,
           "kb": {"docs": len(knowledge), "kinds": knowledge.kinds(), "game_build": knowledge.meta.get("game_build"),
                  "polestar": (knowledge.meta.get("polestar") or {}).get("tag")},
           "time_budget": time_budget(db, *sem),
           # The character's level on this build: a finding about a level it has left reads as an observation.
           "level": current_level(db, *sem)}
    statefiles.save_state(env, char, out)
    return out


def store_of(env: dict):
    from wow_forever_coach.stores import Store

    return Store(events_location(env), env.get("VL_ARCHIVE_URL", ""), "",
                 env.get("LOGS_FILTER", "feed:wow-*"), int(env.get("VL_ARCHIVE_AFTER_DAYS", "89")),
                 profile_vm_url="",  # no vm-wow: Battle.net data never enters the analysis
                 account_id=env_account(env))  # the person's tenant (wow_forever_coach.tenancy)


def _duck_runner(db):
    """The DuckDB runner for the recheck, built on first use (None without DuckDB)."""
    made: list = []

    def get():
        from . import duck, duckproc, semantic

        if not duck.available():
            return None
        if not made:
            con = duck.mirror(db, readable.TABLES, rows=False)
            views = semantic.prepare(con)
            made.append(duck.ReadOnlyDuck(con, worker=duckproc.Worker(db, readable.TABLES, views=views)))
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
        from wow_forever_coach import eventcache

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
    state = statefiles.load_state(env, char)
    kept: dict[str, dict] = dict(state.get("findings") or {})
    info = {"at": now, "kind": "recheck", "char": char, "manifest": build["id"], "confirmed": 0, "still": 0,
            "faded": 0, "revalidate": 0, "carried_over": 0, "dropped": []}
    keeping.recheck(kept, ReadOnly(db), now, info, duck=_duck_runner(db), mark=keeping.data_mark(db), build=build,
                    builds=state.get("manifests"), as_of=as_of, facts=_fact_runner(db))
    info["seconds_total"] = round(time.time() - t0, 1)
    from . import semantic

    sem = semantic.local(db)  # one copy for the level now and the time budget
    level = current_level(db, *sem)
    nudges = keeping.bind([n for n in state.get("nudges") or [] if isinstance(n, dict)], kept, level,
                          info["dropped"], "nudge")
    patterns = keeping.bind([p for p in state.get("patterns") or [] if isinstance(p, dict)], kept, level,
                            info["dropped"], "pattern")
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
    env = dict(os.environ if env is None else env)
    chars = statefiles.characters(env)
    dc = (env.get("DEFAULT_CHAR") or "").strip().replace(" ", "-")
    if dc and dc.lower() not in {c.lower() for c in chars}:
        chars.append(dc)
    done = []
    for c in chars:
        try:
            run(env, c)
            done.append(c)
        except LookupError as e:
            statefiles.log(f"{c}: {e}")
        except SourceError as e:
            statefiles.log(f"{c}: not rechecked, the store didn't answer whole: {e}")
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


def main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="wow-forever-coach analyse",
                                 description="the nightly recheck: every kept finding's SQL re-run on today's data")
    ap.add_argument("--char", help="one character (default: every character with a kept analysis)")
    a = ap.parse_args(argv)
    if a.char:
        run(char=a.char)
        return 0
    failed: list[str] = []
    run_all(failed=failed)
    return 1 if failed else 0
