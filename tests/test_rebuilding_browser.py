"""The page while its set is being built (wowstats.prebuilt.Rebuilding, a
decision of 2026-12-01): one placeholder with the server's line in place
of the tabs' content, the header and the tabs kept, then the page drawn
once the set is in, with no reload. Since 2026-12-14 the full view's
answers are worked out on their first request: the box says "Loading"
while one takes longer than the request waits. The builder is held by the
test: its check runs when the test says, never on a timer."""

import contextlib
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]


@contextlib.contextmanager
def demo_app():
    """The docs site's demo history over tests/degraded.py's VictoriaLogs
    stand-in (site/scripts/screenshots.full_view), keeping the App."""
    for p in (ROOT, ROOT / "dev"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import seed

    from tests import degraded as D
    from wowstats import ui

    tmp = Path(tempfile.mkdtemp())
    # The demo character alone: the set of nine takes minutes to build.
    vl = D.VL([{**r, "demo": "true"} for r in seed.demo_rows() if r.get("char") in (D.CHAR, None)])
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
           "MODEL3D_CACHE_DIR": str(tmp / "c")}
    app = ui.App(env)
    app.port = 0
    srv = ui.serve(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield app, f"http://127.0.0.1:{srv.server_address[1]}/?char={D.CHAR}"
    finally:
        srv.shutdown()
        srv.server_close()
        vl.close()


def test_rebuilding_gear_and_meta_retry_in_place():
    from collections import Counter
    from urllib.parse import urlsplit

    with demo_app() as (_app, url), sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        try:
            page = b.new_page()
            counts = Counter()

            def responses(route):
                path = urlsplit(route.request.url).path
                counts[path] += 1
                if path in {"/api/gear", "/api/meta"} and counts[path] <= 2:
                    route.fulfill(status=503, headers={"Retry-After": "1"},
                                  json={"rebuilding": True, "line": "Building the selected answer."})
                else:
                    route.continue_()

            page.route("**/api/**", responses)
            page.goto(url + "&tab=overview&category=upgrades", wait_until="domcontentloaded")
            page.get_by_text("Building the selected answer.", exact=True).wait_for()
            assert page.locator("#rebuilding").count() == 0
            page.get_by_text("Building the selected answer.", exact=True).wait_for(state="detached", timeout=60000)
            assert counts["/api/gear"] == 3 and counts["/api/meta"] == 0
            with page.expect_response(lambda r: urlsplit(r.url).path == "/api/meta" and r.ok):
                page.click("#cat-talents")
            assert page.locator("#rebuilding").count() == 0
            assert counts["/api/meta"] == 3
            assert counts["/api/chars"] == 1 and counts["/api/char"] == 1
        finally:
            b.close()


def test_submitted_plan_stays_visible_while_its_status_rebuilds():
    with demo_app() as (_app, url), sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        try:
            page = b.new_page()
            reads = []
            saved = []

            def plan(route):
                if route.request.method == "POST":
                    saved.append(route.request.post_data_json["hours"])
                    route.fulfill(json={"markdown": "## Return to the guide"})
                    return
                reads.append(route.request.url)
                if len(reads) == 2:
                    route.fulfill(status=503, headers={"Retry-After": "1"},
                                  json={"rebuilding": True, "line": "Updating your last plan."})
                else:
                    route.fulfill(json={"available": False, "why": f"Status read {len(reads)}"})

            page.route("**/api/plan*", plan)
            page.goto(url + "&tab=session", wait_until="domcontentloaded")
            page.get_by_text("No plan data yet: Status read 1.").wait_for()
            page.select_option("#planhours", "2")
            page.click("#planbtn")
            page.get_by_text("Updating your last plan.", exact=True).wait_for()
            result = page.locator("#planout").get_by_role("heading", name="Return to the guide")
            assert result.is_visible() and page.locator("#rebuilding").count() == 0
            page.get_by_text("No plan data yet: Status read 3.").wait_for()
            assert saved == [2] and result.is_visible()
        finally:
            b.close()


@pytest.mark.lazy
def test_a_lazy_answer_shows_the_loading_box_then_the_page():
    """At phone width. The full view's answers are worked out on their first
    request (prebuilt.Prebuilt.lazy, 2026-12-14): while one takes longer
    than the request waits, the page shows its loading box with the server's
    line, the header and tabs kept, then draws the answers once they are in,
    with no reload. Then an upload: the answers it made stale are worked out
    again on the page's next read, and it never goes blank."""
    import os
    from urllib.parse import urlsplit

    from wowstats import eventstore, prebuilt

    with demo_app() as (app, url), sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - browsers not installed
            pytest.skip(f"no chromium: {e}")
        app.prebuilt.watched = True  # as the builder lists it (prebuilt.start)
        assert app.prebuilt.lazy and app.prebuilt.check() == "first build" and app.prebuilt.answers == {}
        gate = threading.Event()
        real = app.views.char
        app.views.char = lambda name: gate.wait(60) and real(name)  # the character's answer, held by the test
        waits = prebuilt.LAZY_WAIT_S
        prebuilt.LAZY_WAIT_S = 1.0
        try:
            pg = b.new_page(viewport={"width": 390, "height": 900})
            pg.clock.install()
            chars = []
            pg.on("response", lambda r: chars.append(r.status) if urlsplit(r.url).path == "/api/char" else None)
            # No error on a first open (owner, 2026-12-21): the browser logs
            # an error status of a fetch, a failed panel says "Couldn't".
            api = []
            pg.on("response", lambda r: api.append((urlsplit(r.url).path, r.status))
                  if urlsplit(r.url).path.startswith("/api/") else None)
            errors = []
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(url)
            box = pg.locator("#rebuilding")
            box.wait_for(timeout=30000)
            text = box.inner_text()
            assert "Loading" in text and "Working this out." in text, text
            assert pg.locator(".tabs").is_visible()  # the header and the tabs stay
            pg.evaluate("window.notReloaded = true")
            assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            shots = os.environ.get("WOW_SHOTS") or os.environ.get("WOW_LOADING_SHOTS")
            if shots:
                Path(shots).mkdir(parents=True, exist_ok=True)
                pg.screenshot(path=str(Path(shots) / "lazy-loading.png"))
            # The rest waits as a server does (the request gets its answer), so no other box comes and goes.
            prebuilt.LAZY_WAIT_S = waits
            gate.set()
            pg.locator("#home .progression h1").wait_for(timeout=60000)
            assert pg.locator("#rebuilding").count() == 0
            assert 202 in chars and not [a for a in api if a[1] >= 400], api
            assert errors == [] and pg.locator(".err").count() == 0, errors
            if shots:
                pg.screenshot(path=str(Path(shots) / "lazy-loaded.png"))

            # An upload: the check drops what it made stale, the next read works it out again.
            eventstore.changed(app.store.vl_url, app.store.account_id)
            assert app.prebuilt.check() == "new data"
            polled = len(chars)
            pg.clock.fast_forward("03:01")  # the freshness check (NEWS_EVERY_MS)
            until = time.monotonic() + 60
            while len(chars) == polled or chars[-1] != 200:
                assert time.monotonic() < until, f"no fresh answer: {chars[polled:]}"
                pg.wait_for_timeout(200)
            # The fresh character answer can be followed by the overview's, also stale after the upload: its
            # request waits for it (CI, 16 Dec 2026: a 1 s wait put /api/overview on the box right after).
            pg.locator("#home .progression h1").wait_for(timeout=60000)
            assert pg.locator(".tabs").is_visible()
            assert pg.evaluate("window.notReloaded === true")
            assert not [a for a in api if a[1] >= 400] and errors == [], (api, errors)
        finally:
            prebuilt.LAZY_WAIT_S = waits
            gate.set()
            b.close()


def test_a_slow_first_open_shows_each_panel_loading_then_its_content(monkeypatch):
    """Owner, 2026-12-21: a first open left Session on a bare "Reading…"
    line for 20 s and Timeline blank for 14 s, and a blank page looks
    broken. Answers held by the server: every tab shows a Loading box
    within two seconds (or its content), each box goes once its answer is
    in, and nothing logs an error."""
    import os

    from wowstats import ui

    with demo_app() as (app, url), sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - browsers not installed
            pytest.skip(f"no chromium: {e}")
        gate = threading.Event()

        def held(fn):
            return lambda *a, **k: gate.wait(60) and fn(*a, **k)

        for m in ("overview", "timeline", "news", "plan"):
            setattr(app, m, held(getattr(app, m)))
        monkeypatch.setattr(ui.served, "answer", held(ui.served.answer))
        shots = os.environ.get("WOW_SHOTS") or os.environ.get("WOW_LOADING_SHOTS")
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(url + "&tab=session")
            # Within two seconds a Loading box, then the session's own, saying what it works out.
            pg.locator("#session .panelwait >> visible=true").first.wait_for(timeout=2000)
            box = pg.locator("#sessionmoves .panelwait")
            box.wait_for(state="visible", timeout=30000)
            assert "Loading" in box.inner_text() and "session suggestions" in box.inner_text()
            if shots:
                pg.screenshot(path=str(Path(shots) / "session-loading.png"))
            # Every tab, the answers still held: its box or its content, never blank.
            for tab in ("Overview", "Character", "Leveling", "Timeline", "Journal"):
                pg.get_by_role("tab", name=tab, exact=True).click()
                panel = pg.locator(":is(#home, #main, #leveling, #session, #timeline, #journal):not([hidden])")
                pg.wait_for_function(
                    """() => {
                      const t = document.querySelector(':is(#home, #main, #leveling, #session, #timeline, #journal):not([hidden])');
                      const box = [...t.querySelectorAll('.panelwait')].some((b) => getComputedStyle(b).visibility === 'visible' && b.offsetParent);
                      return box || t.innerText.replace(/\\s+/g, ' ').trim().length > 40;
                    }""", timeout=2000)
                assert panel.is_visible(), tab
                if tab == "Timeline":
                    assert "your timeline" in pg.locator("#timeline .panelwait").inner_text()
            gate.set()
            pg.get_by_role("tab", name="Session", exact=True).click()
            pg.locator("#sessionmoves").get_by_role("heading", name="Session suggestions").wait_for(timeout=60000)
            pg.get_by_role("tab", name="Timeline", exact=True).click()
            pg.locator("#timeline").get_by_role("group", name="Show").wait_for(timeout=60000)
            pg.get_by_role("tab", name="Session", exact=True).click()
            assert pg.locator(".panelwait:visible").count() == 0
            assert pg.locator("#rebuilding").count() == 0 and pg.locator(".err").count() == 0
            assert errors == [], errors
            if shots:
                pg.screenshot(path=str(Path(shots) / "session-loaded.png"))
        finally:
            gate.set()
            b.close()
