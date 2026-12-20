from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import common
from .archive import addon_meta, versions_report
from .combatlog import CL_LINE, cl_layout
from .common import NO_WINDOW, VERSION, WINDOWS, _NoRedirect, accounts, char_sv_dirs, config_path
from .events import Out, char_of, iso
from .lua import read_sv_versions
from .ship import ship_settings

# ---------------------------------------------------------------- the preflight

# The addons and what each gives, as docs/videos/steps.json lists them
# ("addons" and "data"): the start page, the help and the pages' "Missing:"
# lines read that file; this copy is for the PC, and tests/test_preflight.py
# keeps it equal. Questie, WoWSims Exporter and Syndicator are still read
# when a player has them, but no longer suggested (owner, 2026-11-29):
# Altoholic's list covers the quests and its DataStore_Inventory and
# _Containers the gear and bags, ForeverDB's capture the talents.
ADDONS = [
    {"id": "polestar", "name": "Polestar", "dir": "Polestar", "required": True,
     "url": "https://www.curseforge.com/wow/addons/polestar",
     "what": "level times, guide steps, dungeon runs, the gear advice"},
    {"id": "recorder", "name": "Polestar Recorder", "dir": "Polestar_Recorder", "required": True,
     "url": "https://github.com/fitzforge/polestar/releases/latest", "what": "your play sessions, zone by zone"},
    {"id": "auctionator", "name": "Auctionator", "dir": "Auctionator", "required": False,
     "url": "https://www.curseforge.com/wow/addons/auctionator", "what": "prices from your own auction house scans"},
    {"id": "profiteer", "name": "Forever Profiteer", "dir": "ForeverProfiteer", "required": False,
     "url": "https://www.curseforge.com/wow/addons/forever-profiteer",
     "what": "prices from the auction house scans you make with it"},
    {"id": "altoholic", "name": "Altoholic", "dir": "Altoholic", "required": False,
     "url": "https://www.curseforge.com/wow/addons/altoholic",
     "what": "your worn gear and your bags, your full /played from level 1, the quests you finished before Polestar, "
             "the recipes and spells you know, and the reputations, stats, lockouts, money and XP of every character"},
    {"id": "foreverdb", "name": "ForeverDB", "dir": "ForeverDB", "required": False,
     "url": "https://foreverdb.net",
     "what": "your own kill and drop counts, where quest objectives are, your pace between quest kills, what your class trainer asks per spell, your talents and worn gear, your PvP rank, where your gold came from and went (ForeverDB Helper), and what sold at the auction house"},
]
# Alternatives, as steps.json's "groups" lists them (kept equal by the same
# test): one installed member covers the others, which get no cross.
GROUPS = [
    {"id": "prices", "addons": ["auctionator", "profiteer"], "what": "auction prices",
     "note": "One price scanner is enough: Auctionator or Forever Profiteer.",
     "covered": "not needed, {by} scans your prices"},
]
SETUP_FEED = "wow-setup"
HARD = 2  # the preflight's exit code when the install can't work as it is


def installed_addons(wow: Path) -> dict[str, str]:
    """ADDONS ids found in the AddOns folder, with their .toc version."""
    base = wow / "Interface" / "AddOns"
    out = {}
    for a in ADDONS:
        meta = addon_meta(base / a["dir"])
        if meta is not None:
            out[a["id"]] = meta.get("Version", "")
    return out


def recorder_on(wow: Path) -> bool | None:
    """Polestar Recorder's switch (PolestarRecorderDB.enabled, saved per WoW
    account; /psrec on sets it): True when it is on for any account, None
    when no account saved it yet (the game writes it at logout)."""
    seen = None
    for acct in accounts(wow / "WTF"):
        db = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar_Recorder.lua")), None) or {}
        rdb = db.get("PolestarRecorderDB")
        if isinstance(rdb, dict) and "enabled" in rdb:
            if rdb["enabled"] is True:
                return True
            seen = False
    return seen


def polestar_lite(wow: Path) -> bool | None:
    """Polestar's Lite Mode (v0.5.0: PolestarDB.settings.ui.mode "lite",
    saved per WoW account; /polestar lite and /polestar full switch it).
    Lite Mode stops the character sheets (PolestarDB.alts: level, money,
    zone, profession ranks) and the dungeon runs (instanceRuns); the level
    splits go on. True when any account is in it, False when an account
    saved Polestar's settings without it, None when none saved them yet."""
    seen = None
    for acct in accounts(wow / "WTF"):
        db = next(iter(read_sv_versions(acct / "SavedVariables" / "Polestar.lua")), None) or {}
        pdb = db.get("PolestarDB")
        settings = pdb.get("settings") if isinstance(pdb, dict) else None
        if not isinstance(settings, dict):
            continue
        ui = settings.get("ui")
        if isinstance(ui, dict) and ui.get("mode") == "lite":
            return True
        seen = False
    return seen


def saved_chars(wow: Path) -> int:
    """Characters with Polestar's saved data: played and logged out since
    the addons went in."""
    return sum(1 for acct in accounts(wow / "WTF") for d in char_sv_dirs(acct)
               if (d / "Polestar.lua").is_file() or (d / "Polestar_Recorder.lua").is_file())


def addons_off(wow: Path, installed: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Per character, the installed ADDONS ids it doesn't load: unticked in
    AddOns at character select (its AddOns.txt says "disabled"), or not
    listed there and off by default (the .toc's DefaultState). Characters
    with everything ticked are left out. The pages need it to tell "add
    Questie" from "Questie is there, tick it for this character"."""
    installed = installed_addons(wow) if installed is None else installed
    base = wow / "Interface" / "AddOns"
    dirs = {a["dir"]: a["id"] for a in ADDONS if a["id"] in installed}
    default_off = {i for d, i in dirs.items()
                   if str((addon_meta(base / d) or {}).get("DefaultState", "")).strip().lower() == "disabled"}
    out: dict[str, set[str]] = {}
    for acct in accounts(wow / "WTF"):
        for d in sorted(acct.glob("*/*")):
            if not d.is_dir() or d.parent.name == "SavedVariables":
                continue
            state: dict[str, bool] = {}
            f = d / "AddOns.txt"
            for line in (f.read_text(encoding="utf-8-sig", errors="replace").splitlines() if f.is_file() else ()):
                name, _, val = line.partition(":")
                if name.strip() in dirs and val.strip().lower() in ("enabled", "disabled"):
                    state[dirs[name.strip()]] = val.strip().lower() == "enabled"
            off = {i for i in dirs.values() if not state.get(i, i not in default_off)}
            if off:
                out.setdefault(char_of(d.name), set()).update(off)
    return {c: sorted(ids) for c, ids in sorted(out.items())}


def combatlog_report(wow: Path) -> dict:
    """The combat log as this PC has it, for the setup report: whether the
    Logs folder is there, how many WoWCombatLog*.txt it holds, the newest
    one's last write (its UTC day: the report changes at most once a day for
    it), and from that file's first COMBAT_LOG_VERSION line the version, the
    advanced flag and whether this shipper reads that layout (CL_LAYOUTS).
    No line, name or path. A fact not seen is None, never False or 0: an
    empty file says nothing of its layout."""
    logs_dir = wow / "Logs"
    out = {"folder": logs_dir.is_dir(), "files": 0, "newest": None, "version": None, "advanced": None,
           "readable": None}
    if not out["folder"]:
        return out
    stamped = []
    for p in logs_dir.glob("WoWCombatLog*.txt"):
        with contextlib.suppress(OSError):
            stamped.append((p.stat().st_mtime, p))
    out["files"] = len(stamped)
    if not stamped:
        return out
    at, newest = max(stamped)
    out["newest"] = time.strftime("%Y-%m-%d", time.gmtime(at))
    try:
        with newest.open("rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return out
    for raw in head.splitlines():
        m = CL_LINE.match(raw.decode("utf-8", "replace"))
        if m and m.group(9) == "COMBAT_LOG_VERSION":
            cols = next(csv.reader([m.group(10) or ""]), [])
            flags = dict(zip(cols[1::2], cols[2::2], strict=False))
            out["version"] = int(cols[0]) if cols and cols[0].isdigit() else None
            out["advanced"] = {"1": True, "0": False}.get(flags.get("ADVANCED_LOG_ENABLED", ""))
            out["readable"] = cl_layout(cols) is not None
            break
    return out


def setup_report(wow: Path) -> dict:
    """What the preflight saw, as the server gets it (feed wow-setup): the
    addons and their versions, the Recorder's switch, how many characters
    saved data, per character the installed addons it doesn't load, and the
    combat log's state on this PC (combatlog_report). No
    folder or path; the character names are the ones every event carries."""
    have = installed_addons(wow)
    on = recorder_on(wow)
    lite = polestar_lite(wow)
    # "unknown", not None: emit drops None, and the pages read a missing field
    # as an older shipper's report rather than "never switched on".
    return {"addons": have, "recorder_on": "unknown" if on is None else on,
            "polestar_lite": "unknown" if lite is None else lite, "saved_chars": saved_chars(wow),
            "off": addons_off(wow, have), "combatlog": combatlog_report(wow), "shipper": VERSION,
            **versions_report()}


def setup_event(state: dict, out: Out, force: bool) -> None:
    """The setup report with a send (force: other events go), when it
    changed, and once a day: /start and the pages read the newest one."""
    rep = setup_report(common.WOW)
    refused = (state.get("update") or {}).get("refused")
    if refused:  # the auto-update's last refusal (check_update), for the owner's overview
        rep["update_refused"] = str(refused)
    # The count of versions goes with the report and is no change by itself:
    # a version kept with nothing else to send would send a report alone.
    same = {k: v for k, v in rep.items() if k != "versions"}
    digest = hashlib.sha256(json.dumps(same, sort_keys=True).encode()).hexdigest()[:16]
    last = state.get("setup") or {}
    now = time.time()
    if not (force or last.get("hash") != digest or now - float(last.get("at") or 0) > 86400):
        return
    out.emit({"_time": iso(now), "feed": SETUP_FEED, "_msg": "setup", "source_id": f"setup:{digest}:{int(now)}",
              **rep})
    state["setup"] = {"hash": digest, "at": now}


def server_check() -> tuple[bool, str, bool]:
    """(ok, line, hard): an empty authenticated POST to [ship] url, which
    the receiver answers like any send (2xx: the password works)."""
    settings = ship_settings()
    if settings is None:
        return False, f"No server set yet: fill in [ship] in {config_path()}.", False
    url, headers = settings
    try:
        req = urllib.request.Request(url, data=b"", headers=headers, method="POST")
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as r:  # as post(): no redirects
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        host = urllib.parse.urlsplit(url).hostname
        return False, f"Can't reach {host} right now. Nothing is lost: it sends once you're back online.", False
    who = (common.CONFIG.get("ship") or {}).get("user")
    if 200 <= code < 300:
        return True, "Server: connected" + (f" as {who}" if who else ""), False
    if code in (401, 403):
        return False, "The server refused your upload password. Get a new install command on your start page.", True
    return False, f"The server answered HTTP {code}. Nothing is lost: it tries again every 5 minutes.", False


def agent_check() -> tuple[bool, str, bool] | None:
    """(ok, line, hard) for the background program (launchd on macOS, Task
    Scheduler on Windows); None elsewhere (no installer there)."""
    if os.environ.get("WOW_STATS_NO_LOAD") == "1":
        return False, "Background program: not started (WOW_STATS_NO_LOAD=1).", False
    if sys.platform == "darwin":
        tool = shutil.which("launchctl")
        cmd = [tool, "print", f"gui/{os.getuid()}/local.wow-stats"] if tool else None
    elif WINDOWS:
        tool = shutil.which("schtasks")
        cmd = [tool, "/Query", "/TN", "wow-stats"] if tool else None
    else:
        return None
    try:
        ok = bool(cmd) and subprocess.run(cmd, capture_output=True, timeout=30, **NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if ok:
        return True, "Background program: sends your data every 5 minutes", False
    return False, "Background program is not registered. Run the install command again.", True


def _marks() -> tuple[str, str]:
    """A check and a cross, or plain ASCII where the console can't show them
    (a pipe on Windows uses the ANSI code page)."""
    try:
        "\u2713\u2717".encode(sys.stdout.encoding or "ascii")
        return "\u2713", "\u2717"
    except (UnicodeEncodeError, LookupError):
        return "[ok]", "[x]"


def preflight() -> int:
    """The installers' last step: one line per check, a check mark or a
    cross with the one thing that fixes it. Exits HARD only when the
    install can't work as it is (no WoW folder, the password refused, no
    background program); a missing addon is a cross, never a failure."""
    good, bad = _marks()
    lines: list[tuple[bool, str]] = []
    hard = False
    if not (common.WOW / "WTF").is_dir():
        lines.append((False, f"WoW Forever folder not found. Log in to WoW once, or set wow_dir in {config_path()}."))
        hard = True
        have: dict[str, str] = {}
    else:
        lines.append((True, f"WoW Forever folder: {common.WOW}"))
        have = installed_addons(common.WOW)
    for a in (a for a in ADDONS if a["required"]):
        if a["id"] in have:
            lines.append((True, f"{a['name']} {have[a['id']]}".rstrip()))
        else:
            lines.append((False, f"{a['name']} is missing. Get it: {a['url']}"))
        if a["id"] == "recorder" and a["id"] in have:
            on = recorder_on(common.WOW)
            lines.append((True, "Recorder is on") if on else
                         (False, "Recorder is off. Type /psrec on once in game.") if on is False else
                         (False, "Recorder: can't tell yet. Type /psrec on once in game."))
    names = {a["id"]: a["name"] for a in ADDONS}
    for a in ADDONS:
        if a["required"]:
            continue
        g = next((g for g in GROUPS if a["id"] in g["addons"]), None)
        by = next((i for i in g["addons"] if i in have), None) if g and a["id"] not in have else None
        lines.append((True, f"{a['name']}: {a['what']}") if a["id"] in have else
                     (True, f"{a['name']}: " + g["covered"].format(by=names[by])) if by else
                     (False, f"{a['name']} (optional) adds {a['what']}. Get it: {a['url']}"))
    if (common.WOW / "WTF").is_dir():
        n = saved_chars(common.WOW)
        lines.append((True, f"Saved game data for {n} character{'' if n == 1 else 's'}") if n else
                     (False, "No saved game data yet. Play a bit, then log out."))
    ok, text, h = server_check()
    lines.append((ok, text))
    hard |= h
    ag = agent_check()
    if ag is not None:
        lines.append((ag[0], ag[1]))
        hard |= ag[2]
    print("Checking your setup:")
    for ok, text in lines:
        print(f"  {good if ok else bad} {text}")
    sys.stdout.flush()
    return HARD if hard else 0
