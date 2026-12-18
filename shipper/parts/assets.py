from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import common
from .casc import Casc, CascError, casc_files
from .common import VERSION, _NoRedirect, log
from .update import UpdateError, update_source

# ---------------------------------------------------------------- the 3D view's files: sending

# Sending them: after the events, at most every ASSETS_EVERY_S, the shipper
# asks its server what it still wants (GET <base>/install/assets/need, with
# the upload password) and sends those files from the install, one POST
# each: the client tables first, then the files the characters need with
# what their models name. At most ASSETS_RUN_BYTES a run; the rest goes at
# the next one. `model3d_files = false` in the config turns it off (the 3D
# view then shows Battle.net's picture). Same trust as the auto-update: the
# same server and password, HTTPS (or this computer), no redirects.
ASSETS_PATH = "/install/assets"
ASSETS_EVERY_S = 15 * 60
ASSETS_RUN_BYTES = 96 * 1024 * 1024
ASSETS_ROUNDS = 6  # model, skin and skeleton, parent skeleton, animations, and spare


def assets_on() -> bool:
    """On unless the config says `model3d_files = false`."""
    v = common.CONFIG.get("model3d_files", True)
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "off", "no", "0")
    return bool(v)


def _assets_call(url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    """(status, body) of one GET (no body) or POST; 0 when unreachable."""
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET",
                                 headers={**headers, "User-Agent": f"wow-forever-coach-shipper/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
            return r.status, r.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096)
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def _assets_due(st: dict, now: float, force: bool) -> bool:
    """Time for a round: forced, more left from the last run, or
    ASSETS_EVERY_S since the last check."""
    try:
        last = float(st.get("checked", 0))
    except (TypeError, ValueError):
        last = 0.0
    return force or bool(st.get("more")) or not 0 <= now - last < ASSETS_EVERY_S


class _AssetSend:
    """One run's sending of the 3D view's files to one server: what it asks
    for (need), and the counts of what went."""

    def __init__(self, base: str, auth: dict, casc: Casc, st: dict):
        self.base, self.auth, self.casc, self.st = base, auth, casc, st
        self.q = urllib.parse.urlencode({"build": casc.version})
        self.sent = self.size = self.refused = 0
        self.limit = 16 * 1024 * 1024

    def need(self) -> dict | None:
        code, body = _assets_call(f"{self.base}{ASSETS_PATH}/need?{self.q}", self.auth)
        if code != 200:
            if code not in (0, 404):  # 404: a server without the 3D files
                log(f"3d files: the server answered HTTP {code}")
            return None
        try:
            d = json.loads(body)
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    def tables(self, tables: dict[str, int]) -> None:
        """The client tables the server asked for."""
        got, by_name, _ = casc_files(self.casc, [], tables, follow=False)
        for name in tables:
            data = got.get(by_name.get(name, -1))
            if data is None or len(data) > self.limit:
                continue
            code, _ = _assets_call(f"{self.base}{ASSETS_PATH}/table/{name}?{self.q}", self.auth, data)
            if code == 200:
                self.sent, self.size = self.sent + 1, self.size + len(data)
            else:
                self.refused += 1

    def files(self, got: dict[int, bytes]) -> bool | None:
        """The files read, within the server's limit and the run's bytes:
        True or False when it stopped early (some left for the next run, or
        none until the server has room), None when it sent them all."""
        for fid, data in got.items():
            if len(data) > self.limit:
                continue
            if self.size + len(data) > ASSETS_RUN_BYTES:
                return True
            headers = {**self.auth, "X-Content-SHA256": hashlib.sha256(data).hexdigest()}
            code, _ = _assets_call(f"{self.base}{ASSETS_PATH}/file/{fid}", headers, data)
            if code == 200:
                self.sent, self.size = self.sent + 1, self.size + len(data)
            elif code in (0, 429, 507):  # unreachable, today's budget, the server's room: next run
                return code != 507
            else:
                self.refused += 1
        return None

    def note_too_big(self, got: dict[int, bytes]) -> None:
        big = sorted(fid for fid, data in got.items() if len(data) > self.limit)
        if big and self.st.get("too_big") != big:  # once, not every run
            log(f"3d files: {len(big)} file(s) over the server's {self.limit // (1024 * 1024)} MB limit, not sent")
        self.st["too_big"] = big

    def rounds(self, n: dict) -> bool:
        """The server names what it still wants, the files its stored models
        name included, so a model's skin, skeleton and animation come in
        the rounds after it and nothing it already has is sent again. True
        when there is more for the next run."""
        more = False
        for _ in range(ASSETS_ROUNDS):
            files = [int(f) for f in n.get("files") or [] if str(f).isdigit()]
            if not files or more:
                break
            got, _, missing = casc_files(self.casc, files, follow=False,
                                         max_bytes=max(1, ASSETS_RUN_BYTES - self.size))
            if "over the run's limit" in missing.values():
                more = True
            before = self.sent
            self.note_too_big(got)
            stopped = self.files(got)
            if stopped is not None:
                more = stopped
            if self.sent == before:
                break
            n = self.need() or {}
        return more

    def add_to(self, tally: dict | None) -> None:
        if tally is not None:
            tally["files"] = tally.get("files", 0) + self.sent
            tally["bytes"] = tally.get("bytes", 0) + self.size
            tally["files_refused"] = tally.get("files_refused", 0) + self.refused

    def log_sent(self) -> None:
        if self.sent or self.refused:
            log(f"3d files: {self.sent} sent ({self.size // 1024} KB)"
                + (f", {self.refused} refused" if self.refused else "")
                + ("; more next run" if self.st.get("more") else ""))

    def run(self, n: dict, tables: dict[str, int]) -> None:
        if tables:
            self.tables(tables)
            n = self.need() or {}
        self.st["more"] = self.rounds(n)


def _open_casc(st: dict) -> Casc | None:
    """The game's own storage, None (logged once per error) when unreadable."""
    try:
        casc = Casc(common.WOW.parent)
    except CascError as e:
        if st.get("error") != str(e):  # once, not every run
            log(f"3d files: can't read the game's files ({e})")
        st["error"] = str(e)
        return None
    st.pop("error", None)
    return casc


def ship_assets(state: dict, now: float | None = None, force: bool = False,
                tally: dict | None = None) -> str | None:
    """The 3D view's files (above): None when skipped, else what happened.
    force: now, whatever the last run's time (--prefill); tally gets the counts."""
    if not assets_on():
        return None
    st = state.setdefault("assets", {})
    now = time.time() if now is None else now
    if not _assets_due(st, now, force):
        return None
    st["checked"] = now
    try:
        src = update_source()
    except UpdateError as e:
        log(f"3d files: {e}")
        return "refused"
    if src is None:
        return None
    casc = _open_casc(st)
    if casc is None:
        return "no install"
    send = _AssetSend(*src, casc, st)
    n = send.need()
    if n is None:
        return "no server"
    send.limit = int(n.get("max_file") or 0) or 16 * 1024 * 1024
    tables = {str(k): int(v) for k, v in (n.get("tables") or {}).items() if re.fullmatch(r"[A-Za-z]{1,40}", str(k))}
    try:
        send.run(n, tables)
    except CascError as e:
        log(f"3d files: can't read the game's files ({e})")
        return "no install"
    finally:
        send.add_to(tally)
    send.log_sent()
    return "sent" if send.sent else "nothing new"
