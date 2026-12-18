"""The Leveling tab's Pace card on the owner's shape (tests/test_pace_verdict.py):
the last 5 levels at 1.4× Polestar's route time. The page prints the
server's verdict and dot: slower than the route, amber, never "On track"
beside 1.4×. About 15 s on one worker."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests import test_page_blocks_browser as P  # noqa: E402
from tests.test_pace_verdict import SAID, slower_rows  # noqa: E402

browser = P.browser  # the module's one Chromium


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    r, vl, mp = P._serve(tmp_path_factory.mktemp("slower"), slower_rows())
    yield r
    r.close()
    vl.close()
    mp.undo()


def test_the_headline_says_the_servers_verdict_and_its_band(site, browser):
    pg, errors = P._open(browser, site, "home", 390)
    try:
        pg.get_by_role("tab", name="Leveling", exact=True).click()
        # The Pace card says it (the plate no longer repeats it, review of sam-dumont/wow-mcp#467): the ratio, the
        # server's verdict for those levels, and the newest level's bar in the server's tone.
        card = pg.locator("#panel-progress .ovpace")
        text = card.locator(".kpis").inner_text()
        assert "1.4×" in text and f"{SAID[0].upper()}{SAID[1:]}, levels" in text, text
        assert "track" not in card.inner_text().lower()
        card.locator("svg path.mk.c1").first.wait_for()  # mid: amber
        assert not errors, errors
    finally:
        pg.close()
