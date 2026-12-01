"""The page's own speed on the demo character's full view (Chromium): the
Overview's first content and its last answer, cold (a new server, its
answers prepared at start since #448) and warm. Measured on 1 Dec 2026 on
the dev Mac, after #448: cold, the page settled in 5.3 s when the Python
process had served a page before, 15.9 s in a new process (main the same);
warm, in 0.2 s, its last answer at 0.16-0.17 s. On the CI runner (run
46566565209): cold 13.4 s, warm 0.35 s. The limits: cold 30 s (about 2x
a new process, which a test worker can be), warm 1.05 s (3x the runner),
each scaled by how slow the machine is (tests/runner_speed.py, 1 to 3),
so a load that turns slow fails here, not on a player's screen. A tab
not shown asks for nothing: Leveling's dungeons and Character's gear
advice wait for their tab. The first tab asks for
each of its answers once."""

import sys
import time
import warnings
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "scripts"))
import screenshots  # noqa: E402

from tests.runner_speed import factor, limit, measured, said  # noqa: E402

COLD_S, WARM_S = 30.0, 1.05


def load(b, url):
    """Seconds to the Overview settled, the last answer (ms), the API paths asked."""
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    t0 = time.monotonic()
    pg.goto(url, wait_until="commit")
    pg.locator("#home .ovtiles").first.wait_for(state="attached", timeout=limit(COLD_S) * 2000)
    pg.locator("html:not([data-busy])").wait_for(state="attached", timeout=limit(COLD_S) * 2000)
    settled = time.monotonic() - t0
    last, paths = pg.evaluate("""() => {
      const res = performance.getEntriesByType('resource');
      return [Math.max(performance.getEntriesByType('navigation')[0].responseEnd, ...res.map((r) => r.responseEnd)),
              res.filter((r) => r.name.includes('/api/')).map((r) => new URL(r.name).pathname)];
    }""")
    ctx.close()
    return settled, last / 1000, paths


def test_the_overview_comes_in_time_and_asks_only_for_its_own():
    # This machine's speed, before the page loads it (tests/runner_speed.py).
    warnings.warn(f"runner speed: reference workload {measured():.3f} s, limits x {factor():.2f}", stacklevel=1)
    with screenshots.full_view() as url, sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"no chromium: {e}")
        cold, cold_last, _ = load(b, url)
        assert cold < limit(COLD_S), said("cold, the Overview settled", cold, COLD_S)
        assert cold_last < limit(COLD_S), said("cold, its last answer", cold_last, COLD_S)
        warm, warm_last, paths = load(b, url)
        # In the run's warnings summary: what the limits are set from on CI.
        warnings.warn(f"page speed: cold {cold:.2f} s (last answer {cold_last:.2f} s), "
                      f"warm {warm:.3f} s (last answer {warm_last:.3f} s)", stacklevel=1)
        assert warm < limit(WARM_S), said("warm, the Overview settled", warm, WARM_S)
        assert warm_last < limit(WARM_S), said("warm, its last answer", warm_last, WARM_S)
        assert paths.count("/api/overview") == 1 and "/api/fights" in paths, paths  # each answer asked once
        # The price list (900 KB on a real account) waits for its own tab too.
        assert not set(paths) & {"/api/dungeons", "/api/gear", "/api/meta", "/api/people", "/api/loot", "/api/talents",
                                 "/api/prices"}, paths
        b.close()
