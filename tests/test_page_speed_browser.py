"""The page's own speed on the demo character's full view (Chromium): the
Overview's first content and its last answer, cold (a new server: the
placeholder until its set is built, then the set's answers) and warm.
Measured and said in the run's warnings summary, never a limit (owner,
2026-12-01: a request reads the set and works nothing out). The warm
load is counted instead: no answer built, no store read, no copy made,
no semantic question. A tab not shown asks for
nothing: Leveling's dungeons and Character's gear advice wait for their
tab. The first tab asks for each of its answers once."""

import sys
import time
import urllib.parse
import warnings
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "scripts"))
import screenshots  # noqa: E402

from tests.conftest import answers_at  # noqa: E402
from tests.test_page_budget import NONE, Work  # noqa: E402


def first_tab(url: str) -> None:
    """Until every character's first tab is in the server's set (the
    Overview's answers, built first): what the warm load reads. No bound
    of its own: the browser step's timeout-minutes (.github/workflows/ci.yml)."""
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
    while not answers_at(base, "first tab"):
        time.sleep(0.2)


def load(b, url):
    """Seconds to the settled Overview, the last answer in ms, and the API paths read."""
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    t0 = time.monotonic()
    pg.goto(url, wait_until="commit")
    pg.locator("#home .ovnext").wait_for(state="visible", timeout=0)
    pg.locator("html:not([data-busy])").wait_for(state="attached", timeout=0)
    settled = time.monotonic() - t0
    last, paths = pg.evaluate("""() => {
      const res = performance.getEntriesByType('resource');
      return [Math.max(performance.getEntriesByType('navigation')[0].responseEnd, ...res.map((r) => r.responseEnd)),
              res.filter((r) => r.name.includes('/api/')).map((r) => new URL(r.name).pathname)];
    }""")
    ctx.close()
    return settled, last / 1000, paths


def test_the_overview_asks_only_for_its_own_and_a_warm_load_works_nothing_out(monkeypatch):
    with screenshots.full_view() as url, sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"no chromium: {e}")
        cold, cold_last, _ = load(b, url)
        first_tab(url)  # the builder goes on with the rest: Work counts the requests' work only
        work = Work(monkeypatch)
        warm, warm_last, paths = load(b, url)
        assert work.done() == NONE, work.done()
        # In the run's warnings summary: measured, never a limit.
        warnings.warn(f"page speed: cold {cold:.2f} s (last answer {cold_last:.2f} s), "
                      f"warm {warm:.3f} s (last answer {warm_last:.3f} s)", stacklevel=1)
        # Session coaching, the 900 KB price list and detailed stats load in their own tabs.
        assert sorted(paths) == sorted(["/api/config", "/api/chars", "/api/char", "/api/overview"]), paths
        b.close()
