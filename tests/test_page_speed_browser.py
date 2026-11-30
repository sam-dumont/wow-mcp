"""The page's own speed on the demo character's full view (Chromium): the
Overview's first content and its last answer, cold (the server prepares
on the first ask) and warm. Measured on 30 Nov 2026 on the dev Mac, this
branch and main alike: cold, the page settled in 16.5 s (/api/overview
10 s, /api/dungeons 8 s); warm, in 0.2 s, its last answer at 0.17 s. The
limits are about 3x that, so a load that turns slow fails here, not on a
player's screen. A tab not shown asks for nothing: Leveling's dungeons
and Character's gear advice wait for their tab. The first tab asks for
each of its answers once."""

import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "scripts"))
import screenshots  # noqa: E402

COLD_S, WARM_S = 50.0, 0.75


def load(b, url):
    """Seconds to the Overview settled, the last answer (ms), the API paths asked."""
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    t0 = time.monotonic()
    pg.goto(url, wait_until="commit")
    pg.locator("#home .ovtiles").first.wait_for(state="attached", timeout=COLD_S * 2000)
    pg.locator("html:not([data-busy])").wait_for(state="attached", timeout=COLD_S * 2000)
    settled = time.monotonic() - t0
    last, paths = pg.evaluate("""() => {
      const res = performance.getEntriesByType('resource');
      return [Math.max(performance.getEntriesByType('navigation')[0].responseEnd, ...res.map((r) => r.responseEnd)),
              res.filter((r) => r.name.includes('/api/')).map((r) => new URL(r.name).pathname)];
    }""")
    ctx.close()
    return settled, last / 1000, paths


def test_the_overview_comes_in_time_and_asks_only_for_its_own():
    with screenshots.full_view() as url, sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"no chromium: {e}")
        cold, cold_last, _ = load(b, url)
        assert cold < COLD_S and cold_last < COLD_S, (cold, cold_last)
        warm, warm_last, paths = load(b, url)
        assert warm < WARM_S and warm_last < WARM_S, (warm, warm_last)
        assert paths.count("/api/overview") == 1 and "/api/fights" in paths, paths  # each answer asked once
        assert not set(paths) & {"/api/dungeons", "/api/gear", "/api/meta", "/api/people", "/api/loot", "/api/talents"}, paths
        b.close()
