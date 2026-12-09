"""The page while its set is being built (wowstats.prebuilt.Rebuilding, a
decision of 2026-12-01): one placeholder with the server's line in place
of the tabs' content, the header and the tabs kept, then the page drawn
once the set is in, with no reload. Since #736 that is when no set holds
the answer (the first build); new data keeps the set in hand on the page,
marked refreshing. The builder is held by the test: the build runs when the
test says, never on a timer."""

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


def test_the_first_build_shows_the_box_and_new_data_keeps_the_page():
    """At phone width (two builds of the demo character: 25 to 50 s, so one width).

    No set holds the answer yet (the first build): the placeholder with the
    server's line, the header and tabs kept, then the page drawn once the set
    is in, with no reload. Then an upload (#736): the page keeps drawing from
    the set in hand, marked refreshing, never the placeholder; its freshness
    check reads the held set while the build waits and the new set once it
    lands, still with no reload."""
    from urllib.parse import urlsplit

    from wowstats import eventstore, prebuilt

    with demo_app() as (app, url), sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - browsers not installed
            pytest.skip(f"no chromium: {e}")
        app.prebuilt.watched = True  # as the builder lists it (prebuilt.start), before its first build
        pg = b.new_page(viewport={"width": 390, "height": 900})
        pg.clock.install()  # time flows; the freshness check's 3 minutes are skipped below
        chars = []
        pg.on("response", lambda r: chars.append(r.status) if urlsplit(r.url).path == "/api/char" else None)
        pg.goto(url)
        box = pg.locator("#rebuilding")
        box.wait_for(timeout=30000)
        text = box.inner_text()
        assert prebuilt.REBUILDING_LINES["first"] in text and "Started at" in text, text
        assert pg.locator(".tabs").is_visible()  # the header and the tabs stay
        assert not pg.locator("#home").is_visible()
        pg.evaluate("window.notReloaded = true")
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")  # phone width: no sideways scroll
        assert app.prebuilt.check() == "first build"
        pg.locator("#home .progression h1").wait_for(timeout=30000)
        assert pg.locator("#rebuilding").count() == 0

        # An upload: the build waits, the page keeps the set in hand.
        eventstore.changed(app.store.vl_url, app.store.account_id)
        assert app.prebuilt.why_not() == "new data"
        polled = len(chars)
        pg.clock.fast_forward("03:01")  # the freshness check (NEWS_EVERY_MS)
        until = time.monotonic() + 30
        while len(chars) == polled:
            assert time.monotonic() < until, "no freshness check"
            pg.wait_for_timeout(200)
        assert chars[-1] == 200 and pg.locator("#rebuilding").count() == 0
        assert pg.locator("#home .progression h1").is_visible() and pg.locator(".tabs").is_visible()
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        # The held build lands: the next check reads the new set, the page stays as it is.
        assert app.prebuilt.check() == "new data"
        polled = len(chars)
        pg.clock.fast_forward("03:01")
        until = time.monotonic() + 30
        while len(chars) == polled:
            assert time.monotonic() < until, "no freshness check"
            pg.wait_for_timeout(200)
        assert chars[-1] == 200 and pg.locator("#rebuilding").count() == 0
        assert pg.locator("#home .progression h1").is_visible()
        assert pg.evaluate("window.notReloaded === true")
        b.close()
