from __future__ import annotations

import traceback
from pathlib import Path

from .altoholic import extract_altoholic, extract_altoholic_gear, extract_played
from .auctionator import extract_auctionator, extract_foreverdb_auctions, extract_profiteer
from .common import accounts, char_sv_dirs, log
from .events import Out, char_of
from .foreverdb import (
    extract_favor,
    extract_foreverdb,
    extract_foreverdb_armory,
    extract_foreverdb_own,
    extract_quest_kill_pace,
    extract_trainer_prices,
)
from .foreverdb_helper import extract_foreverdb_gold, extract_foreverdb_groups
from .gear import extract_gear, extract_inventory
from .lua import read_sv_versions
from .polestar import extract_polestar
from .quests import extract_quests
from .recorder import client_chunks_of, extract_recorder, load_chunks, merge_chunks, sessions_of
from .roster import extract_roster, roster
from .wowsims import extract_talents


def extract_tree(wtf: Path, state: dict, out: Out, live: bool = True, only: frozenset | None = None) -> list[dict]:
    """live=False for an archived version whose character folders aren't
    dated (no capture manifest, archived_versions): characters dated by
    their folder (the ones Polestar doesn't track) are left to the current
    tree. `only`: those steps and no other (archive_history); the roster is
    always read, it sends nothing."""
    char_ids = state.setdefault("char_ids", {})

    def run(name: str, fn, *args):
        return step(name, fn, *args) if only is None or name in only else None

    all_sessions = []
    for acct in accounts(wtf):
        cdirs = char_sv_dirs(acct)
        for d in cdirs:
            for db in read_sv_versions(d / "Polestar_Recorder.lua"):
                cid = (db.get("PolestarRecorderCharDB") or {}).get("id") if isinstance(db, dict) else None
                if isinstance(cid, str):
                    char_ids[cid] = char_of(d.parent.name)

        def recorder():
            chunks, map_types = load_chunks([acct / "SavedVariables"])
            merge_chunks(chunks, client_chunks_of(acct))
            found = sessions_of(chunks)
            extract_recorder(found, map_types, char_ids, state, out)
            return found

        sessions = run("recorder", recorder) or []
        chars = step("roster", roster, acct) or {}
        classes = state.setdefault("cl_classes", {})
        classes.update({name: char["class"].lower() for name, char in chars.items()
                        if isinstance(char.get("class"), str) and char["class"]})
        latest = run("polestar", extract_polestar, acct, cdirs, sessions, char_ids, state, out)
        if not live:
            chars = {k: c for k, c in chars.items() if "polestar" in c["sources"]}
        run("roster", extract_roster, chars, state, out)
        run("gear", extract_gear, acct, chars, state, out)
        run("inventory", extract_inventory, acct, chars, state, out)
        run("played", extract_played, acct, chars, state, out)
        run("quests", extract_quests, acct, chars, state, out)
        run("altoholic", extract_altoholic, acct, chars, state, out)
        run("altoholic-gear", extract_altoholic_gear, acct, chars, state, out)
        run("foreverdb", extract_foreverdb, acct, chars, state, out)
        run("favor", extract_favor, acct, chars, state, out)
        run("foreverdb-own", extract_foreverdb_own, acct, chars, state, out)
        run("foreverdb-quest-kill-pace", extract_quest_kill_pace, acct, chars, state, out)
        run("foreverdb-trainer-prices", extract_trainer_prices, acct, chars, state, out)
        run("foreverdb-groups", extract_foreverdb_groups, acct, chars, state, out)
        run("foreverdb-gold", extract_foreverdb_gold, acct, chars, state, out)
        run("foreverdb-armory", extract_foreverdb_armory, acct, chars, state, out)
        run("talents", extract_talents, acct, chars, state, out)
        run("auctionator", extract_auctionator, acct,
             latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        run("foreverdb-auctions", extract_foreverdb_auctions, acct,
            latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        run("profiteer", extract_profiteer, acct,
            latest or (char_of(cdirs[-1].parent.name) if cdirs else None), state, out)
        all_sessions += sessions
    return all_sessions


def step(name: str, fn, *args):
    """One extraction step: an addon file the parser didn't expect (a string
    where a table should be, a field of another type) skips that step for
    this run, logged, and every other step, the shipping and the update
    check go on (client review 2026-11-20, M1: one bad file stopped them all,
    so not even an update that fixes it could arrive)."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - see above; the log keeps the bug
        tb = traceback.extract_tb(e.__traceback__)
        where = f" at line {tb[-1].lineno}" if tb else ""
        log(f"extract: {name} skipped this run ({type(e).__name__}: {str(e)[:200]}{where})")
        return None


def our_characters(wtf: Path) -> tuple[set[str], str | None]:
    chars, latest = set(), (None, 0.0)
    for acct in accounts(wtf):
        for d in char_sv_dirs(acct):
            chars.add(char_of(d.parent.name))
            t = d.stat().st_mtime
            if t > latest[1]:
                latest = (char_of(d.parent.name), t)
    return chars, latest[0]
