"""The page's own speed on the demo character's full view (Chromium): the
Overview's first content and its last answer, cold (a new server: the
placeholder until its set is built, then the set's answers) and warm.
Measured and said in the run's warnings summary, never a limit (owner,
2026-12-01: a request reads the set and works nothing out). The warm
load is counted instead: no answer built, no store read, no copy made,
no semantic question. A tab not shown asks for
nothing: Leveling's dungeons and Character's gear advice wait for their
tab. The first tab asks for each of its answers once."""

import json
import sys
import time
import urllib.parse
import urllib.request
import warnings
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site" / "scripts"))
import screenshots  # noqa: E402

from tests.test_page_budget import NONE, Work  # noqa: E402


def set_ready(url: str) -> None:
    """Until the server's /healthz says its set is whole. No bound of its
    own: the browser step's timeout-minutes (.github/workflows/ci.yml)."""
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
    while True:
        with urllib.request.urlopen(base + "/healthz") as r:  # noqa: S310 - the test's own server
            if json.loads(r.read()).get("answers") == "ready":
                return
        time.sleep(0.2)


# Per request by design (docs/architecture.md): how old the kept analysis
# is and the refresh nudge count the play since it, through the event cache.
PER_REQUEST = ("/api/analysis", "/api/nudge")


def served(body: bytes):
    """A route handler answering `body` (one argument: Playwright passes the
    request too to a handler that takes two)."""
    return lambda route: route.fulfill(status=200, body=body, content_type="application/json")


def load(b, url, kept=None):
    """Seconds to the Overview settled, the last answer (ms), the API paths
    asked. `kept`: the per-request answers, served as they were (their own
    reads are theirs, not the page's set)."""
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    for path, body in (kept or {}).items():
        ctx.route(f"**{path}?*", served(body))
    pg = ctx.new_page()
    t0 = time.monotonic()
    pg.goto(url, wait_until="commit")
    pg.locator("#home .ovcards").first.wait_for(state="attached", timeout=0)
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
        set_ready(url)  # the builder idle: whatever is counted below is the requests'
        base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
        name = json.loads(urllib.request.urlopen(base + "/api/chars").read())["chars"][0]["char"]  # noqa: S310
        kept = {path: urllib.request.urlopen(f"{base}{path}?name={name}").read()  # noqa: S310
                for path in PER_REQUEST}
        work = Work(monkeypatch)
        warm, warm_last, paths = load(b, url, kept)
        assert work.done() == NONE, work.done()
        # In the run's warnings summary: measured, never a limit.
        warnings.warn(f"page speed: cold {cold:.2f} s (last answer {cold_last:.2f} s), "
                      f"warm {warm:.3f} s (last answer {warm_last:.3f} s)", stacklevel=1)
        assert paths.count("/api/overview") == 1 and "/api/fights" in paths, paths  # each answer asked once
        # The price list (900 KB on a real account) waits for its own tab too.
        assert not set(paths) & {"/api/dungeons", "/api/gear", "/api/meta", "/api/people", "/api/loot", "/api/talents",
                                 "/api/prices"}, paths
        b.close()
