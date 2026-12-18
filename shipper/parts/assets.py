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
                                 headers={**headers, "User-Agent": f"wow-stats-shipper/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
            return r.status, r.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096)
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def ship_assets(state: dict, now: float | None = None, force: bool = False,
                tally: dict | None = None) -> str | None:
    """The 3D view's files (above): None when skipped, else what happened.
    force: now, whatever the last run's time (--prefill); tally gets the counts."""
    if not assets_on():
        return None
    st = state.setdefault("assets", {})
    now = time.time() if now is None else now
    try:
        last = float(st.get("checked", 0))
    except (TypeError, ValueError):
        last = 0.0
    if not force and not st.get("more") and 0 <= now - last < ASSETS_EVERY_S:
        return None
    st["checked"] = now
    try:
        src = update_source()
    except UpdateError as e:
        log(f"3d files: {e}")
        return "refused"
    if src is None:
        return None
    base, auth = src
    try:
        casc = Casc(common.WOW.parent)
    except CascError as e:
        if st.get("error") != str(e):  # once, not every run
            log(f"3d files: can't read the game's files ({e})")
        st["error"] = str(e)
        return "no install"
    st.pop("error", None)
    q = urllib.parse.urlencode({"build": casc.version})

    def need() -> dict | None:
        code, body = _assets_call(f"{base}{ASSETS_PATH}/need?{q}", auth)
        if code != 200:
            if code not in (0, 404):  # 404: a server without the 3D files
                log(f"3d files: the server answered HTTP {code}")
            return None
        try:
            d = json.loads(body)
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    n = need()
    if n is None:
        return "no server"
    sent, size, refused = 0, 0, 0
    limit = int(n.get("max_file") or 0) or 16 * 1024 * 1024
    tables = {str(k): int(v) for k, v in (n.get("tables") or {}).items() if re.fullmatch(r"[A-Za-z]{1,40}", str(k))}
    try:
        if tables:
            got, by_name, _ = casc_files(casc, [], tables, follow=False)
            for name in tables:
                data = got.get(by_name.get(name, -1))
                if data is None or len(data) > limit:
                    continue
                code, _ = _assets_call(f"{base}{ASSETS_PATH}/table/{name}?{q}", auth, data)
                if code == 200:
                    sent, size = sent + 1, size + len(data)
                else:
                    refused += 1
            n = need() or {}
        # The server names what it still wants, the files its stored models
        # name included, so a model's skin, skeleton and animation come in
        # the rounds after it and nothing it already has is sent again.
        more = False
        for _ in range(ASSETS_ROUNDS):
            files = [int(f) for f in n.get("files") or [] if str(f).isdigit()]
            if not files or more:
                break
            got, _, missing = casc_files(casc, files, follow=False, max_bytes=max(1, ASSETS_RUN_BYTES - size))
            if "over the run's limit" in missing.values():
                more = True
            before = sent
            big = sorted(fid for fid, data in got.items() if len(data) > limit)
            if big and st.get("too_big") != big:  # once, not every run
                log(f"3d files: {len(big)} file(s) over the server's {limit // (1024 * 1024)} MB limit, not sent")
            st["too_big"] = big
            for fid, data in got.items():
                if len(data) > limit:
                    continue
                if size + len(data) > ASSETS_RUN_BYTES:
                    more = True
                    break
                headers = {**auth, "X-Content-SHA256": hashlib.sha256(data).hexdigest()}
                code, _ = _assets_call(f"{base}{ASSETS_PATH}/file/{fid}", headers, data)
                if code == 200:
                    sent, size = sent + 1, size + len(data)
                elif code in (0, 429, 507):  # unreachable, today's budget, the server's room: next run
                    more = code != 507
                    break
                else:
                    refused += 1
            if sent == before:
                break
            n = need() or {}
        st["more"] = more
    except CascError as e:
        log(f"3d files: can't read the game's files ({e})")
        return "no install"
    finally:
        if tally is not None:
            tally["files"] = tally.get("files", 0) + sent
            tally["bytes"] = tally.get("bytes", 0) + size
            tally["files_refused"] = tally.get("files_refused", 0) + refused
    if sent or refused:
        log(f"3d files: {sent} sent ({size // 1024} KB)" + (f", {refused} refused" if refused else "")
            + ("; more next run" if st.get("more") else ""))
    return "sent" if sent else "nothing new"
