from __future__ import annotations

import hashlib
import io
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .common import fsync_dir, fsync_path

# ---------------------------------------------------------------- Polestar Recorder

# The installers (install and update, Mac and Windows) put Polestar Recorder
# in the AddOns folder: it isn't on CurseForge, and a friend unzipping it by
# hand got the folder depth wrong. The official release zip from its GitHub
# repo, at an exact version, checked against the SHA-256 the release's own
# SHA256SUMS lists. Bumped by hand, not by Dependabot (the checksum moves
# with the version): set both from https://github.com/fitzforge/polestar/releases
# (the Polestar_Recorder-<v>.zip line of SHA256SUMS), then run
# tests/test_recorder_install.py.
RECORDER_VERSION = "0.5.0"
RECORDER_SHA256 = "e8043a23a0ba88b9e629cfa91031333b6a376375d0aa399e7ff8c2ae497bed9f"
RECORDER_URL = ("https://github.com/fitzforge/polestar/releases/download/"
                f"v{RECORDER_VERSION}/Polestar_Recorder-{RECORDER_VERSION}.zip")
RECORDER_DIR = "Polestar_Recorder"


class RecorderError(Exception):
    pass


def _version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def recorder_version(addons: Path) -> str | None:
    """The version in an installed Recorder's .toc; None when there is none."""
    toc = addons / RECORDER_DIR / f"{RECORDER_DIR}.toc"
    try:
        text = toc.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    m = re.search(r"^## Version:\s*(\S+)", text, re.M)
    return m.group(1) if m else ""


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wow-forever-coach installer"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read(20 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RecorderError(f"download failed: {getattr(e, 'reason', e)}") from e


def install_recorder(wow: Path, fetch=_download, url: str | None = None, sha256: str | None = None) -> str:
    """Puts the pinned Polestar Recorder in <wow>/Interface/AddOns, unless
    the same or a newer one is there already. The zip's files land in
    AddOns/Polestar_Recorder/ (its .toc directly inside), replacing the old
    folder in one rename. The game's saved data lives under WTF/, which this
    never touches."""
    if not wow.is_dir():
        raise RecorderError(f"no WoW folder at {wow}")
    addons = wow / "Interface" / "AddOns"
    have = recorder_version(addons)
    if have and _version(have) >= _version(RECORDER_VERSION):
        return f"Polestar Recorder {have} is already there: kept"
    data = fetch(url or RECORDER_URL)
    if hashlib.sha256(data).hexdigest() != (sha256 or RECORDER_SHA256):
        raise RecorderError("the download doesn't match its checksum: nothing changed")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise RecorderError(f"not a zip: {e}") from e
    names = z.namelist()
    for n in names:
        parts = n.replace("\\", "/").split("/")
        if n.startswith(("/", "\\")) or ".." in parts or parts[0] != RECORDER_DIR:
            raise RecorderError(f"unexpected path in the zip: {n}")
    if f"{RECORDER_DIR}/{RECORDER_DIR}.toc" not in names:
        raise RecorderError("no Polestar_Recorder.toc in the zip")
    addons.mkdir(parents=True, exist_ok=True)
    # Unpacked next to its place (one filesystem, so the swap is a rename),
    # under a dot name WoW doesn't list as an addon.
    tmp = Path(tempfile.mkdtemp(prefix=".wow-forever-coach-recorder-", dir=addons))
    try:
        z.extractall(tmp)
        for f in (tmp / RECORDER_DIR).rglob("*"):  # a handful of files, once per install
            if f.is_file():
                fsync_path(f)
        for d in [*(x for x in (tmp / RECORDER_DIR).rglob("*") if x.is_dir()), tmp / RECORDER_DIR, tmp]:
            fsync_dir(d)
        dest, old = addons / RECORDER_DIR, tmp / "old"
        if dest.exists():
            dest.rename(old)
        (tmp / RECORDER_DIR).rename(dest)
        fsync_dir(addons)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"Polestar Recorder {RECORDER_VERSION} installed in {addons}"
            + (f" (was {have})" if have else ""))
