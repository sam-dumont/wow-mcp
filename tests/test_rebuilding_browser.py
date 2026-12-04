"""The page while its set is being built (wowstats.prebuilt.Rebuilding, a
decision of 2026-12-01): one placeholder with the server's line in place
of the tabs' content, the header and the tabs kept, then the page drawn
once the set is in, with no reload. The builder is held by the test: the
build runs when the test says, never on a timer."""

import contextlib
import sys
import tempfile
import threading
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
            page.goto(url + "&tab=overview", wait_until="domcontentloaded")
            page.get_by_text("Building the selected answer.", exact=True).wait_for()
            assert page.locator("#rebuilding").count() == 0
            page.get_by_text("Building the selected answer.", exact=True).wait_for(state="detached", timeout=60000)
            assert counts["/api/gear"] == 3 and counts["/api/meta"] == 0
            page.click("#cat-talents")
            page.get_by_text("Building the selected answer.", exact=True).wait_for()
            page.get_by_text("Building the selected answer.", exact=True).wait_for(state="detached", timeout=60000)
            assert counts["/api/meta"] == 3
            assert counts["/api/chars"] == 1 and counts["/api/char"] == 1
        finally:
            b.close()


def test_the_page_waits_for_its_rebuild_then_draws_without_a_reload():
    """At phone width (two builds of the demo character: 25 to 50 s, so one width)."""
    from wowstats import eventstore

    with demo_app() as (app, url), sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - browsers not installed
            pytest.skip(f"no chromium: {e}")
        assert app.prebuilt.check() == "first build"
        app.prebuilt.watched = True  # as the builder lists it (prebuilt.start)
        eventstore.changed(app.store.vl_url, app.store.account_id)  # an upload: the set must wait for its build
        pg = b.new_page(viewport={"width": 390, "height": 900})
        pg.goto(url)
        box = pg.locator("#rebuilding")
        box.wait_for(timeout=30000)
        text = box.inner_text()
        assert "New data arrived. Rebuilding the page" in text and "Started at" in text, text
        assert pg.locator(".tabs").is_visible()  # the header and the tabs stay
        assert not pg.locator("#home").is_visible()
        pg.evaluate("window.notReloaded = true")
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")  # phone width: no sideways scroll
        assert app.prebuilt.check() == "new data"  # the held build, now
        pg.locator("#home .ovcards > .ovcard").first.wait_for(timeout=30000)  # the Overview's cards (#467)
        assert pg.locator("#rebuilding").count() == 0
        assert pg.evaluate("window.notReloaded === true")
        b.close()
