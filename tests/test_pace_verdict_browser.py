"""The Overview's headline on the owner's shape (tests/test_pace_verdict.py):
the last 5 levels at 1.4× Polestar's route time. The page prints the
server's verdict and dot, which name the route and its band, never "On
track" beside 1.4×. About 15 s on one worker."""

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
    pg, errors = P._open(browser, site, "overview", 390)
    try:
        line = pg.locator(".ovbanner .verdict")
        text = line.inner_text()
        assert text.startswith(f"{SAID[0].upper()}{SAID[1:]}: the last 5 levels took 1.4× its time"), text
        assert "track" not in text.lower()
        assert "good" in line.get_attribute("class").split()
        assert not errors, errors
    finally:
        pg.close()
