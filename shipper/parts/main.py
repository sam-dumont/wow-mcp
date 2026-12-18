from __future__ import annotations

import argparse
import json
import re
import sys
import traceback
from pathlib import Path

from . import common
from .archive import (
    ARCHIVE_READERS,
    archive,
    archive_due,
    archive_history,
    archive_note,
    archive_on,
    backfill,
    git_import,
    git_import_pending,
    version_files,
    versions_note,
    wait_quiet,
)
from .assets import ship_assets
from .casc import CascError, casc_diagnose, casc_extract
from .combatlog_files import cl_archived_fights, extract_combatlogs
from .common import (
    VERSION,
    accounts,
    config_path,
    configure,
    env_value,
    in_temp,
    log,
    old_env_used,
    set_archive_error,
    set_dry,
)
from .events import Out
from .extract import extract_tree, our_characters, step
from .itemfacts import prefill, ship_item_facts, wait_lock
from .migrate import drop_legacy_install, legacy_install_dir, migrate_legacy
from .preflight import preflight, setup_event
from .recorder_install import RecorderError, install_recorder
from .roster import roster
from .ship import replay, ship
from .state import keep_client, load_client, load_state, rotate_log, save_state, take_lock
from .update import SELF, check_update, install_dir
from .wowsims import wowsims_counts


def reextract(tree: Path, out: Out) -> None:
    """--reextract: every archived version, then the current files (and
    Polestar Client's chunks), read again from scratch with a checkpoint of
    its own. Everything the archive holds goes to the spool again, with the
    times it had the first time (archived_versions). The normal checkpoint
    (state.json) is never read or written here, so the next normal run goes
    on where it was. Combat logs: the fights of every archived copy
    (cl_archived_fights), which is as far as the normal runs read. The
    lines a shipper up to 0.13.5 sent are in sent/ only (--replay)."""
    own: dict = {}
    if not version_files() and not git_import_pending():
        log("reextract: no versions kept (wtf_archive = false, or a first run): the current files only")
    else:
        backfill(own, out)
    step("Polestar Client", load_client, own)
    extract_tree(tree, own, out)
    ours, latest = our_characters(tree)
    step("combat log fights", cl_archived_fights, ours, latest, own, out)
    log(f"reextract: {sum(out.counts.values())} events from the archive and the current files")


def reextract_run(tree: Path, ship_it: bool) -> int:
    """--reextract as a whole run: the re-read (reextract) with its own
    checkpoint, a setup report, the spool, the send. state.json is neither
    read nor written (sam-dumont/wow-mcp#77): it used to end with a normal run that advanced
    it, so the next background run skipped play only the recovery had sent
    (recovery drill, 2026-11-22). The 3D files, item facts and update check
    wait for that background run."""
    out = Out(dry=False)
    try:
        reextract(tree, out)
        setup_event({}, out, force=True)
    except Exception:  # noqa: BLE001 - what is spooled from before still ships
        out.discard()
        log("reextract failed; sending what is spooled:\n" + traceback.format_exc())
        if ship_it:
            ship()
        return 1
    spooled = out.close()
    if spooled:
        log(f"extract: {spooled.name}:", json.dumps(dict(sorted(out.counts.items()))))
        log(f"extract: {spooled.name}:", out.summary())
    if ship_it:
        ship()
    return 0


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="extract from the live files to stdout, write nothing")
    ap.add_argument("--no-ship", action="store_true", help="archive and extract only")
    ap.add_argument("--backfill", action="store_true",
                    help="re-extract every archived version too, for records a past run missed (the normal checkpoint)")
    ap.add_argument("--replay", action="store_true",
                    help="send every event in sent/ again (a new or emptied server), then stop")
    ap.add_argument("--reextract", action="store_true",
                    help="read every archived version again from scratch, with a checkpoint of its own, and send it")
    ap.add_argument("--migrate", action="store_true",
                    help="move a wow-stats (0.16) install's config and logs to the new names, then stop "
                         "(the installers' first step; they move the program's folder after the new agent runs)")
    ap.add_argument("--print-wow-dir", action="store_true", help="print the WoW folder in use (for the installers)")
    ap.add_argument("--talents-check", action="store_true",
                    help="WoWSims Exporter: count its saves and how many match a character, read-only, counts only")
    ap.add_argument("--install-recorder", action="store_true",
                    help="put the pinned Polestar Recorder in the AddOns folder (for the installers)")
    ap.add_argument("--preflight", action="store_true",
                    help="check the setup and print a checklist (the installers' last step)")
    ap.add_argument("--prefill", action="store_true",
                    help="send the server the item facts and 3D files it still lacks, now, and print what went")
    ap.add_argument("--casc-extract", metavar="FOLDER",
                    help="copy the 3D view's files named by --fdids and --tables from the WoW install to FOLDER "
                         "(read-only on the install; a check by hand)")
    ap.add_argument("--casc-diagnose", action="store_true",
                    help="print how the WoW install's storage is laid out (indexes, archives; no file contents)")
    ap.add_argument("--fdids", default="", help="with --casc-extract: file ids, comma-separated, or @file")
    ap.add_argument("--tables", default="", help="with --casc-extract: client tables (ChrModel or ChrModel=3384313,...), "
                                                 "comma-separated, or @file")
    ap.add_argument("--wow-root", default="", help="with --casc-extract: the folder holding .build.info "
                                                   "(default: the one above the configured _forever_)")
    return ap


def _listed(v: str) -> list[str]:
    """"a,b" or "@file" holding the same."""
    v = Path(v[1:]).expanduser().read_text(encoding="utf-8") if v.startswith("@") else v
    return [x for x in re.split(r"[\s,]+", v) if x]


def _casc_diagnose(a: argparse.Namespace) -> int:
    ids = Path(a.fdids[1:]).expanduser().read_text(encoding="utf-8") if a.fdids.startswith("@") else a.fdids
    for line in casc_diagnose(Path(a.wow_root).expanduser() if a.wow_root else common.WOW.parent,
                              [int(x) for x in re.split(r"[\s,]+", ids) if x]):
        print(line)
    return 0


def _casc_extract(a: argparse.Namespace) -> int:
    root = Path(a.wow_root).expanduser() if a.wow_root else common.WOW.parent
    try:
        fdids = [int(x) for x in _listed(a.fdids)]
        # Name, or Name=file id (Forever's root has no names: only the id finds a table there).
        tables = {t.split("=", 1)[0]: int(t.split("=", 1)[1]) if "=" in t else 0 for t in _listed(a.tables)}
        man = casc_extract(root, Path(a.casc_extract).expanduser(), fdids, tables)
    except (CascError, ValueError, OSError) as e:
        log(f"casc: {e}")
        return 1
    log(f"casc: {len(man['files'])} files ({sum(f['size'] for f in man['files'].values())} bytes) "
        f"from {man['product']} {man['version']} to {a.casc_extract}; {len(man['missing'])} missing")
    return 0


def _talents_check() -> int:
    # The player's own check, typed in their terminal: never run unattended
    # (a script, an agent) against a real install.
    if not in_temp(common.WOW) and not (sys.stdin is not None and sys.stdin.isatty()):
        print(f"--talents-check reads your WoW folder ({common.WOW}): run it yourself, in a terminal.", file=sys.stderr)
        return 2
    for i, acct in enumerate(accounts(common.WOW / "WTF"), 1):
        print(f"account {i}: " + ", ".join(f"{v} {k}" for k, v in wowsims_counts(acct, roster(acct)).items()))
    return 0


def _install_recorder() -> int:
    try:
        # WOW_FOREVER_COACH_RECORDER_URL + WOW_FOREVER_COACH_RECORDER_SHA256: tests only (the Windows
        # end-to-end serves a fake release from localhost); both or neither, never set in production.
        url, sha = env_value("WOW_FOREVER_COACH_RECORDER_URL"), env_value("WOW_FOREVER_COACH_RECORDER_SHA256")
        said = install_recorder(common.WOW, url=url, sha256=sha) if url and sha else install_recorder(common.WOW)
    except RecorderError as e:  # the log line shows in the installer's window too
        log(f"Polestar Recorder was not installed ({e}). Install it by hand: the help page, "
            "Everything else, The addons, step by step.")
        return 1
    log(said)
    return 0


def _print_wow_dir() -> int:
    print(common.WOW)
    return 0


def _one_shot(a: argparse.Namespace) -> int | None:
    """The modes that do one thing and stop (the installers', the checks by
    hand): their exit code, None for a run."""
    modes = ((a.casc_diagnose, lambda: _casc_diagnose(a)), (a.casc_extract, lambda: _casc_extract(a)),
             (a.print_wow_dir, _print_wow_dir), (a.talents_check, _talents_check), (a.preflight, preflight),
             (a.prefill, prefill), (a.install_recorder, _install_recorder))
    return next((run() for on, run in modes if on), None)


def _dry_run() -> int:
    state: dict = {}
    out = Out(dry=True)
    load_client(state)
    extract_tree(common.WOW / "WTF", state, out)
    ours, latest = our_characters(common.WOW / "WTF")
    extract_combatlogs(ours, latest, state, out)
    setup_event(state, out, force=True)
    log("dry run:", json.dumps(dict(sorted(out.counts.items()))))
    log("dry run:", out.summary())
    return 0


def _keep_version() -> None:
    """This run's version of the files (archive), unless the archive is off
    (stats only: the spool and sent/ still keep every event)."""
    if archive_on():
        try:
            archive()
        except Exception as e:  # noqa: BLE001 - no version this run: the events still go, and the summary says so
            set_archive_error(f"{type(e).__name__}: {str(e)[:200]}")
            log(f"archive: no version kept this run ({common.ARCHIVE_ERROR})")


def _extract(tree: Path, backfill_too: bool) -> tuple[dict, bool]:
    """The run's events into the spool, and the state that counts them:
    (the state, whether the extraction failed). A failure keeps the state
    as it was: the next run extracts it again."""
    state = load_state()
    out = Out(dry=False)
    owed = archive_due(state)  # the readers whose history in the archive this PC never sent: by itself
    out.watch = tuple(p for name in owed for p in ARCHIVE_READERS[name][2])
    try:
        if backfill_too:
            backfill(state, out)
        step("Polestar Client", load_client, state)  # after the backfill: the current tree's pass takes them, once
        extract_tree(tree, state, out)
        ours, latest = our_characters(tree)
        step("combat log", extract_combatlogs, ours, latest, state, out, archive_on())
        if archive_on():
            step("old git archive", git_import)
        if owed:
            step("archive history", archive_history, state, out)
        setup_event(state, out, force=bool(out.counts))
    except Exception:  # noqa: BLE001 - what is spooled still ships, and an update may bring the fix
        out.discard()
        log("extract failed; sending what is spooled:\n" + traceback.format_exc())
        return load_state(), True  # without this run's half-done marks
    spooled = out.close()  # the spool first: a crash before the state only repeats events
    save_state(state)
    if spooled:
        log(f"extract: {spooled.name}:", json.dumps(dict(sorted(out.counts.items()))))
        log(f"extract: {spooled.name}:", out.summary() + versions_note() + archive_note(state))
    return state, False


def _foreverdb_send() -> None:
    """Off unless foreverdb_send = true; a file next to this one (docs/shipper.md)."""
    try:
        import foreverdb_send  # noqa: PLC0415

        foreverdb_send.maybe_send(sys.modules[__name__])
    except ImportError:
        if str(env_value("WOW_FOREVER_COACH_FOREVERDB_SEND", common.CONFIG.get("foreverdb_send", ""))).strip().lower() in (
                "1", "true", "yes", "on"):
            log("foreverdb send: foreverdb_send = true, but foreverdb_send.py is not next to this script "
                "(run the installer again, or update)")
    except Exception as e:  # noqa: BLE001 - sending to foreverdb.net never stops the shipping
        log(f"foreverdb send: {type(e).__name__}: {e}")


def _ship_all(state: dict) -> None:
    """The spool, then what goes beside it; none of those stops the others."""
    ship()
    try:
        ship_assets(state)
    except Exception as e:  # noqa: BLE001 - the 3D files never stop the shipping
        log(f"3d files: {type(e).__name__}: {e}")
    try:
        ship_item_facts(state)
    except Exception as e:  # noqa: BLE001 - the item facts never stop the shipping
        log(f"item facts: {type(e).__name__}: {e}")
    _foreverdb_send()
    try:
        check_update(state)
    except Exception as e:  # noqa: BLE001 - an update bug never stops the shipping
        log(f"auto-update: {type(e).__name__}: {e}; keeping {VERSION}")
    save_state(state)


def _migrate() -> list[str]:
    """A run's first step: what a 0.16 install still keeps under the old
    names moves (migrate.py), but the program's folder: the installer moves
    that once the new agent runs (check_update reruns it from there), and a
    run from the new folder removes what the installer couldn't."""
    old = legacy_install_dir()
    lines = migrate_legacy(skip=(old,))
    if SELF.parent == old.resolve():
        lines.append(f"running from {old}: the next update check runs the installer that moves it")
    elif SELF.parent == install_dir().resolve():
        lines += drop_legacy_install(SELF.parent)
    return lines


def main() -> int:
    a = _parser().parse_args()
    if a.migrate:
        for line in migrate_legacy(skip=(legacy_install_dir(),)):
            print(f"migrate: {line}")
        return 0
    one_shot = (a.dry_run or a.print_wow_dir or a.talents_check or a.preflight or bool(a.casc_extract)
                or a.casc_diagnose or a.install_recorder or a.prefill)
    moved = [] if one_shot else _migrate()
    set_dry(a.dry_run or a.print_wow_dir or a.talents_check or a.preflight or bool(a.casc_extract) or a.casc_diagnose)
    configure()
    for line in moved:
        log(f"migrate: {line}")
    if old_env_used():
        log(f"deprecated: {', '.join(old_env_used())} read; the next version reads only WOW_FOREVER_COACH_*")
    done = _one_shot(a)
    if done is not None:
        return done
    # --replay reads sent/ only: a PC without the game (not installed yet,
    # moved) still refills the server (recovery drill, 2026-11-22).
    if not a.replay and not (common.WOW / "WTF").is_dir():
        log(f"no WTF folder in {common.WOW}: set wow_dir in {config_path()}")
        return 0
    if a.dry_run:
        return _dry_run()

    rotate_log()
    common.ARCHIVE.mkdir(parents=True, exist_ok=True)
    # The background program runs with no flag and leaves it to the run in
    # hand. --backfill, --replay and --reextract are typed by hand: they wait
    # for it, and say so and fail if it outlasts the wait (2026-12-08: a
    # --backfill typed during a logout's run ended at once, silent, exit 0).
    by_hand = a.backfill or a.replay or a.reextract
    lock = wait_lock(common.ARCHIVE / ".lock") if by_hand else take_lock(common.ARCHIVE / ".lock")
    if lock is None:
        log("another run holds the lock")
        if by_hand:
            print("A background run is still going: nothing done, try again in a few minutes.", file=sys.stderr)
            return 1
        return 0
    if a.replay:
        return replay()

    if not wait_quiet(common.WOW / "WTF"):
        log("the client is still writing its files; next run")
        return 0
    keep_client()
    tree = common.WOW / "WTF"
    _keep_version()
    if a.reextract:
        return reextract_run(tree, ship_it=not a.no_ship)
    state, failed = _extract(tree, a.backfill)
    if not a.no_ship:
        _ship_all(state)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # pythonw has no console: the log is the only place to see it
        log("failed:\n" + traceback.format_exc())
        sys.exit(1)
