from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import common
from .common import HOME, VERSION, WINDOWS, _NoRedirect, config_path, flush_fd, fsync_dir, fsync_path, log
from .ed25519 import ed25519_verify
from .migrate import legacy_install_dir
from .ship import ship_settings

# ---------------------------------------------------------------- auto-update

# Once every 2 hours at most, after the run's own work: the shipper asks the
# server it ships to for the current version (GET <base>/install/update/shipper,
# with the upload password) and, when it is newer, takes the file from the same
# server, checks it against the release's signature, checks that it compiles,
# then replaces itself (the old copy stays as wow_stats.py.prev). The new
# version runs from the next run on.
#
# The signature (security review 2026-11-20, finding 2): each release signs a
# statement of its version and every shipper file's sha256 with the project's
# Ed25519 key (tools/release/shipper_sign.py, in release.yml's sign job), and
# the server serves that statement as it is. The shipper takes only what the
# statement names and checks it with UPDATE_KEY, so whoever takes over a
# server can't push code to the players' computers: no valid signature, no
# update. A failed check keeps the running version and says why in the log
# and in the setup report (the owner's overview shows it); the update line
# on the start page still works by hand. Never a downgrade; any failure keeps
# the running version and logs one line. `auto_update = false` in the config
# pins it.
UPDATE_EVERY_S = 2 * 3600  # owner, 2026-11-20: every 2 hours for now (was 6)
# The public half of the key releases are signed with (Ed25519, hex). A
# self-hoster who builds their own shipper pins their own key here with
# `tools/release/shipper_sign.py sign --key <file> --pin` (docs/self-host/
# upgrade.md, "Signing your own build").
UPDATE_KEY = "b3f7c6004ecadefdbcc43ddcccab28fbe1e17f2910d2b12611bb2b7bd0f11990"
UPDATE_PATH = "/install/update/shipper"
UPDATE_MAX_BYTES = 8 * 1024 * 1024
# The files that define the background program, per platform: when the
# server's differ from the copies the installer left next to the script, the
# installer runs again (detached) to rewrite the agent or the task.
AGENT_FILES = {"darwin": ("install-mac.sh", "wow-stats.plist"), "win32": ("install-windows.ps1",)}
SELF = Path(__file__).resolve()


def _platform() -> str:
    return "win32" if WINDOWS else sys.platform


class UpdateError(Exception):
    pass


def version_tuple(v) -> tuple[int, ...] | None:
    """X.Y.Z or a release candidate X.Y.Z-rc.N, which sorts below X.Y.Z.
    Shippers before 0.7.0 only read X.Y.Z: they wait for the final."""
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?", str(v or "").strip())
    if not m:
        return None
    a, b, c, rc = m.groups()
    return (int(a), int(b), int(c), 0, int(rc)) if rc else (int(a), int(b), int(c), 1, 0)


def auto_update_on() -> bool:
    """On unless the config says `auto_update = false`."""
    v = common.CONFIG.get("auto_update", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def install_dir() -> Path:
    """Where the installers put the script: only that copy updates itself
    (a git checkout run by hand is never rewritten)."""
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "wow-forever-coach"
    return HOME / ".local" / "share" / "wow-forever-coach"


def update_source() -> tuple[str, dict] | None:
    """(the server's base URL, the Authorization header) from [ship], None
    when the receiver isn't a wow-forever-coach /ingest. Raises UpdateError for a
    plain-HTTP server other than this computer."""
    settings = ship_settings()
    if settings is None:
        return None
    url, headers = settings
    u = urllib.parse.urlsplit(url)
    path = u.path.rstrip("/")
    if not path.endswith("/ingest") or u.scheme not in ("https", "http"):
        return None
    if u.scheme == "http" and u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise UpdateError("only over https (or from this computer)")
    base = urllib.parse.urlunsplit((u.scheme, u.netloc, path[: -len("/ingest")], "", ""))
    return base, {k: v for k, v in headers.items() if k == "Authorization"}


def _fetch(url: str, headers: dict, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={**headers, "User-Agent": f"wow-forever-coach-shipper/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("the server has no update endpoint") from None
        raise UpdateError(f"the server answered HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError(f"server unreachable ({getattr(e, 'reason', e)})") from None
    if len(data) > limit:
        raise UpdateError(f"{url.rsplit('/', 1)[-1]} is over {limit} bytes")
    return data


def signed_release(man: dict) -> dict:
    """The release statement in the manifest's `signature`, once its
    signature checks out with UPDATE_KEY: {"version", "files": {name:
    {"sha256", "size"}}}. UpdateError otherwise."""
    sig = man.get("signature")
    if not isinstance(sig, dict):
        raise UpdateError("the server's update isn't signed (a build without the release signature)")
    statement, signature = sig.get("statement"), sig.get("signature")
    try:
        raw = base64.b64decode(str(signature), validate=True)
        ok = isinstance(statement, str) and ed25519_verify(bytes.fromhex(UPDATE_KEY), statement.encode(), raw)
    except ValueError:
        ok = False
    if not ok:
        raise UpdateError("the update's signature doesn't match this shipper's key")
    try:
        rel = json.loads(statement)
    except ValueError:
        rel = None
    if not isinstance(rel, dict) or not isinstance(rel.get("files"), dict):
        raise UpdateError("the signed statement isn't a release")
    if str(rel.get("version")) != str(man.get("version")):
        raise UpdateError(f"the signed release is {rel.get('version')}, the server announces {man.get('version')}")
    return rel


def _verified(base: str, headers: dict, files: dict, name: str) -> bytes:
    spec = files.get(name) if isinstance(files, dict) else None
    want = spec.get("sha256") if isinstance(spec, dict) else None
    if not isinstance(want, str) or not re.fullmatch(r"[0-9a-f]{64}", want):
        raise UpdateError(f"no sha256 for {name}")
    data = _fetch(f"{base}{UPDATE_PATH}/{name}", headers, UPDATE_MAX_BYTES)
    if hashlib.sha256(data).hexdigest() != want:
        raise UpdateError(f"{name}: sha256 mismatch")
    return data


def _file_sha(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def agent_changed(files: dict) -> tuple[str, ...]:
    """The platform's agent files when the server's differ from the copies
    next to the script; () when they match, or when there are no copies to
    compare (an install made before they were kept: left alone)."""
    names = AGENT_FILES.get(_platform(), ())
    here = [(n, _file_sha(SELF.parent / n)) for n in names]
    if not names or any(h is None for _, h in here):
        return ()
    want = {n: (files.get(n) or {}).get("sha256") if isinstance(files, dict) else None for n in names}
    return names if any(h != want[n] for n, h in here) else ()


def rerun_installer(stage: Path) -> None:
    """The platform's installer from `stage`, detached, after this run ends:
    it rewrites the agent (launchd) or the task, and reloads it. Its own
    session, so launchd's end-of-job cleanup doesn't take it along."""
    logf = open(common.LOG, "ab") if common.LOG.parent.is_dir() else subprocess.DEVNULL
    env = {**os.environ, "WOW_FOREVER_COACH_QUIET": "1", "WOW_FOREVER_COACH_CONFIG": str(config_path())}
    if WINDOWS:
        # Re-registering a running task is fine (-Force); MultipleInstances
        # IgnoreNew skips its start while this run is still on.
        ps = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
              "-File", str(stage / "install-windows.ps1")]
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        try:  # out of the task's job, when Task Scheduler allows it
            subprocess.Popen(ps, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                             creationflags=flags | 0x01000000)
        except OSError:
            subprocess.Popen(ps, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                             creationflags=flags)
    else:
        subprocess.Popen(["/bin/sh", "-c", 'sleep 5; exec /bin/bash "$1"', "sh", str(stage / "install-mac.sh")],
                         env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True)


def apply_update(new: bytes) -> None:
    """Writes the new script next to this one, keeps this one as .prev, and
    swaps them in one rename."""
    tmp = SELF.with_name(".wow_stats.py.new")
    with tmp.open("wb") as fh:  # on the disk before the rename: an empty script after a power cut runs nothing again
        fh.write(new)
        fh.flush()
        flush_fd(fh.fileno())
    if not WINDOWS:
        tmp.chmod(0o755)
    prev = SELF.with_name(SELF.name + ".prev")
    shutil.copy2(SELF, prev)
    fsync_path(prev)
    os.replace(tmp, SELF)
    fsync_dir(SELF.parent)


def check_update(state: dict, now: float | None = None) -> str | None:
    """The update check (see UPDATE_EVERY_S): None when skipped, else
    "current", "updated" or "kept" (a failure, logged)."""
    # 0.16's folder too: an install the 1.0.0 installer couldn't move updates where it is.
    if not auto_update_on() or SELF.parent not in (install_dir().resolve(), legacy_install_dir().resolve()):
        return None
    up = state.setdefault("update", {})
    now = time.time() if now is None else now
    try:
        last = float(up["checked"]) if "checked" in up else None
    except (TypeError, ValueError):
        last = None
    if last is not None and 0 <= now - last < UPDATE_EVERY_S:
        return None
    up["checked"] = now
    try:
        src = update_source()
        if src is None:
            return None
        base, headers = src
        try:
            man = json.loads(_fetch(base + UPDATE_PATH, headers, 64 * 1024))
        except ValueError:
            raise UpdateError("the server's answer isn't JSON") from None
        if not isinstance(man, dict):
            raise UpdateError("the server's answer isn't a manifest")
        new_v, cur_v = version_tuple(man.get("version")), version_tuple(VERSION)
        if new_v is None:
            raise UpdateError("the server names no version")
        # Run from 0.16's folder (migrate.py): the same version is still taken, for its installer, which
        # moves the install and replaces the agent. Every check until it did: resumable.
        legacy = SELF.parent == legacy_install_dir().resolve() and bool(AGENT_FILES.get(_platform()))
        if cur_v is not None and (new_v < cur_v or (new_v == cur_v and not legacy)):  # never a downgrade
            up.pop("refused", None)
            return "current"
        files = signed_release(man)["files"]
        new = _verified(base, headers, files, "wow_stats.py")
        try:
            compile(new, str(SELF), "exec")
        except (SyntaxError, ValueError) as e:
            raise UpdateError(f"the new version doesn't compile ({e})") from None
        m = re.search(rb'(?m)^VERSION = "([^"]+)"$', new)
        if not m or version_tuple(m.group(1).decode()) != new_v:
            raise UpdateError("the new file's version isn't the one announced")
        extra = _verified(base, headers, files, "foreverdb_send.py") if "foreverdb_send.py" in files else None
        if extra is not None:
            try:
                compile(extra, "foreverdb_send.py", "exec")
            except (SyntaxError, ValueError) as e:
                raise UpdateError(f"foreverdb_send.py doesn't compile ({e})") from None
        agent = AGENT_FILES[_platform()] if legacy else agent_changed(files)
        stage = SELF.parent / ".update"
        if agent:
            shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir()
            for n in agent:
                (stage / n).write_bytes(_verified(base, headers, files, n))
            (stage / "wow_stats.py").write_bytes(new)
        if extra is not None:  # beside the script, before it: the new version finds it
            side = SELF.with_name("foreverdb_send.py")
            tmp = side.with_name(".foreverdb_send.py.new")
            tmp.write_bytes(extra)
            os.replace(tmp, side)
        if new_v != cur_v:
            apply_update(new)
    except (UpdateError, OSError) as e:
        log(f"auto-update: {e}; keeping {VERSION}")
        up["refused"] = str(e)[:200]
        return "kept"
    up.pop("refused", None)
    if new_v == cur_v:
        log(f"auto-update: {VERSION} from {SELF.parent}: its installer runs again to move it to the new folder")
    else:
        log(f"auto-update: {VERSION} -> {man['version']}, from the next run on"
            + ("; the background program is set up again" if agent else ""))
    if agent:
        rerun_installer(stage)
    return "updated"
