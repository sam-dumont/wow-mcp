"""Check the full dashboard when dev/seed.py sends the nine demo histories to /ingest.

This test runs the UI against a VictoriaLogs stand-in. It leaves out VictoriaMetrics,
the client model store (the 3D files and, since #600, the item and talent icons: both come
from a player's own client) and the portrait renderer so it can check exactly what a player
sees with event data alone. KIT_LACKS lists the expected messages for those inputs.
The image CI smoke runs the Compose overlay with the real model store. The hosted
browser suite checks both published pages with models and portraits.
"""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.conftest import HEALTHZ_TIMEOUT, answers_at  # noqa: E402
from tests.test_browser import settled  # noqa: E402
from tests.test_demo_complete_browser import ENGINES, FALLBACK, WIDTHS, dashboard_sections, gaps, icon_gaps  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "demo-password-only"
# The page's own lines for the parts the kit doesn't run, word for word.
# Battle.net: the exporter and its VictoriaMetrics need your own API client.
# The 3D view: drawn from the game files a player's computer sends.
KIT_LACKS = (
    "No talents yet. They show once Battle.net has read this character: it reads every 2 hours.",
    "Talents: not known yet",
    "Talents\n–\nnot known yet",  # the class meta card's row
    "Legacy points: unknown until Battle.net reads this account.",
    "No 3D model yet: the shipper sends the game files from your computer on its next run.",
)
# The icons come with the 3D files (wowstats.clienticons): without a shipper, an
# item's frame keeps its slot glyph or the drawn "?", and a talent its letter.
# Never a broken image or the game's question mark.
ICON_LACKS = ("icon missing: ", 'icon "?": ', "talent letter: ")
# The kit's own start: seeding the nine histories and building their 572
# answers took 152 s on the Mac and 200 to 477 s on CI runners (Dec 2026).
# It runs once per module, so it is timed here, not in the first test's
# --timeout (pytest-timeout counts fixture setup by default: on a slow
# runner the setup alone ate 477 of the 480 s, #626). The limit has to fire
# before ci.yml's 20-minute step does, with the rest of the kit's part
# after it: 900 s could not (the part's other files add 190 to 300 s), so
# the step ran out first and its log named nothing (#703). Nine CI runs
# measured 280 to 467 s, a busy Mac 489 s; 720 s fails a slower start
# with its log and leaves the part's other files about 400 s on the
# slowest runner seen (1.5 times a fast one).
SETUP_LIMIT = 720


def kit_gaps(page) -> list[str]:
    """gaps() without the kit's lines and the pictures' silhouettes (the
    renderer draws the pictures, from the same game files): the page's text
    once those lines are taken out still has to be free of every fallback
    phrase."""
    out = [g for g in gaps(page) if not (g.startswith("empty: ") and g[len("empty: "):] in KIT_LACKS)
           and not g.startswith(("text: ", "silhouette: "))]
    body = page.inner_text("body")
    for line in KIT_LACKS:
        body = body.replace(line, "")
    return out + [f"text: {f}" for f in FALLBACK if f.lower() in body.lower()]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str) -> bytes:
    # A request reads the set and answers at once (the placeholder while it
    # is built): a hung server fails it after HEALTHZ_TIMEOUT, and until()
    # tries again within SETUP_LIMIT.
    with urllib.request.urlopen(url, timeout=HEALTHZ_TIMEOUT) as r:  # noqa: S310 - the test's own ui
        return r.read()


def until(proc, ready, log: Path, end: float) -> None:
    """Poll `ready()` until it holds; the server dying, or `end`
    (time.monotonic()) passing, fails at once, with its log."""
    while True:
        assert proc.poll() is None, log.read_text(errors="replace")[-3000:]
        assert time.monotonic() < end, (f"local kit not ready in its {SETUP_LIMIT} s setup limit (seed and answer build,"
                                        " 280-467 s on CI)\n" + log.read_text(errors="replace")[-3000:])
        with contextlib.suppress(OSError):
            if ready():
                return
        time.sleep(0.5)


def set_ready(url: str) -> bool:
    """The server serves every tab under the saved choices (/healthz
    `answers_stage`: the test opens each tab, never another gear choice,
    news week or level), and the demo character is in it."""
    return answers_at(url, "default choices") and b"Nibbet-Gearholt" in get(url + "/api/chars")


def _slow_wago() -> str:
    import threading as _t
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if "/api/builds/" in self.path:
                body = b'{"version": "1.60.1.71427"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            time.sleep(900)

    srv = type("S", (ThreadingHTTPServer,), {"daemon_threads": True})(("127.0.0.1", 0), H)
    _t.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The ui in its own process, as the kit runs it: the suite turns the
    item tables off in this one (conftest.py, no_item_tables), the kit
    doesn't."""
    home = tmp_path_factory.mktemp("local-demo")
    store = D.VL([])
    wago = _slow_wago()  # TEMP: wago.tools answering its builds, never its tables
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "VIEW": "full", "AUTH": "open", "BIND": "127.0.0.1", "PORT": str(port),
           "VL_URL": store.url, "INGEST_PASSWORD": PASSWORD, "MODEL3D": "on", "WOW_ITEMS": "on",
           "HOME": str(home), "MODEL3D_WAGO_URL": wago, "ANALYSIS_STATE_DIR": str(home / "analysis"), "MCP_STATE_DIR": ""}
    log = (home / "ui.log").open("wb")
    proc = subprocess.Popen([sys.executable, "-m", "wowstats", "ui"], env=env, stdout=log, stderr=subprocess.STDOUT)
    end = time.monotonic() + SETUP_LIMIT
    try:
        until(proc, lambda: bool(get(url + "/healthz")), home / "ui.log", end)
        r = subprocess.run([sys.executable, str(ROOT / "dev" / "seed.py"), "--ingest", url + "/ingest"],
                           capture_output=True, text=True, timeout=max(1.0, end - time.monotonic()), env={**os.environ, "INGEST_PASSWORD": PASSWORD})
        assert r.returncode == 0, r.stderr[-3000:]
        until(proc, lambda: set_ready(url), home / "ui.log", end)
        print(served(home / "ui.log"))  # the start's builds, shown by -rA
        yield url, home / "ui.log"
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        log.close()
        store.close()


@pytest.fixture(scope="module", params=ENGINES)
def browser(request):
    with sync_api.sync_playwright() as p:
        try:
            b = getattr(p, request.param).launch()
        except Exception as e:  # noqa: BLE001 - Playwright's own error: the browser isn't installed
            pytest.skip(f"{request.param}: {e}")
        yield b
        b.close()


@pytest.mark.timeout(func_only=True)
@pytest.mark.parametrize("width", WIDTHS)
def test_local_demo_has_no_gap_but_what_the_kit_lacks(browser, base, width):
    base, log = base
    ctx = browser.new_context(viewport={"width": width, "height": 844 if width < 600 else 900})
    page = ctx.new_page()
    errors: list[str] = []
    console: list[str] = []
    page.on("pageerror", lambda e: None if "ResizeObserver loop" in str(e) else errors.append(str(e)))
    page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
    # Every request still open, with when it left: a page held busy names the answer it waits for.
    pending: dict = {}
    page.on("request", lambda r: pending.__setitem__(r, time.monotonic()))
    page.on("requestfinished", lambda r: pending.pop(r, None))
    page.on("requestfailed", lambda r: pending.pop(r, None))
    # A lazy answer the page waits on comes back 503 (rebuilding) until it is built: the page asks again.
    waits: dict[str, int] = {}
    page.on("response", lambda r: waits.__setitem__(r.url, waits.get(r.url, 0) + 1) if r.status == 503 else None)
    start = log.stat().st_size
    try:
        visit_dashboard(page, base, log, pending, waits, errors, console)
    finally:
        # What the server worked out while this page was open, and how long each took (shown by -rA).
        print(served(log, start))
    ctx.close()
    assert not errors, errors


def served(log: Path, start: int = 0) -> str:
    """The server's log from `start` (a byte offset), less the icons' 404s
    (no shipper: every icon is missing, hundreds of lines a page)."""
    with log.open("rb") as f:
        f.seek(start)
        text = f.read().decode(errors="replace")
    return "\n".join(line for line in text.splitlines() if not line.startswith("GET /icons/"))[-20000:]


def visit_dashboard(page, base, log, pending, waits, errors, console) -> None:
    page.goto(base + "/")
    try:
        # The set is built (set_ready): the list comes with the first answers.
        page.wait_for_selector(".tabs [role=tab]", timeout=30_000)
        page.wait_for_selector("#char option:nth-child(9)", state="attached", timeout=30_000)
    except sync_api.TimeoutError:
        pytest.fail(f"no 9 characters: page errors {errors}, console {console}\n"
                    + log.read_text(errors="replace")[-3000:])
    assert page.locator("#char").input_value() == "Nibbet-Gearholt"
    assert page.locator("#char option").count() == 9
    where = ["first draw"]
    try:
        settled(page, timeout=90)
        assert "Nibbet" in page.inner_text("body")
        found: dict[str, list[str]] = {}
        tabs = page.eval_on_selector_all(".tabs [role=tab]", "els => els.map(e => e.id)")
        assert len(tabs) >= 4, tabs
        for section in dashboard_sections(page, tabs, timeout=90, visit=where.append):
            check_section(page, section, found)
    except sync_api.TimeoutError:
        pytest.fail(still_busy(page, where[-1], pending, waits, errors, console, log))
    assert not found, found


def still_busy(page, where: str, pending: dict, waits: dict[str, int], errors: list[str], console: list[str],
               log: Path) -> str:
    """What a page still busy waits for: the requests still open (oldest
    first, with their age), the answers still coming back 503 (with how
    often), the page's own state, its errors and the server's log tail."""
    now = time.monotonic()
    open_ = sorted(((now - t, r.method, r.url) for r, t in pending.items()), reverse=True)
    state = page.evaluate("() => ({busy: document.documentElement.hasAttribute('data-busy'),"
                          " fonts: document.fonts.status, rebuilding: document.body.classList.contains('rebuilding')})")
    return (f"still busy after {where}: open requests {[f'{a:.0f} s {m} {u}' for a, m, u in open_]},"
            f" 503 answers {waits}, page state {state}, page errors {errors}, console {console}\n"
            + served(log)[-4000:])


def check_section(page, section: str, found: dict[str, list[str]]) -> None:
    # No icon will come (no shipper): no wait for one. Waiting 90 s a
    # section for icons that never arrive ran browser (2/3) past its
    # 20 minutes once #600 took the icons off Wowhead's host.
    icons = [g for g in icon_gaps(page, wait=False) if not g.startswith(ICON_LACKS)]
    got = kit_gaps(page) + icons
    if got:
        found[section] = sorted(set(got))
