"""Who was in each run, in a real browser (Chromium and WebKit, phone and
desktop width) on the demo character: the Dungeons panel's "Your runs" list
each run's party under it (owner, 2026-11-24: "seeing who I grouped with is
kinda important"). The demo's first runs name the groupmates from the combat
log, the later ones from ForeverDB_Helper (level, class, role).

Needs the `browser` group."""

from __future__ import annotations

import os
import re

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser import show  # noqa: E402
from tests.test_dungeon_lines_browser import open_page, pw, site  # noqa: E402, F401


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_party_under_each_run(site, pw, engine, width):  # noqa: F811
    b, pg, errors = open_page(pw, engine, site, width)
    try:
        show(pg, category="dungeons")
        pg.wait_for_selector(".dghist .party", state="attached", timeout=30000)
        hist = pg.locator(".dghist:has(.party)").first
        hist.locator("summary").click()
        party = hist.locator(".party").first
        text = party.text_content()
        assert text.startswith("With: ") and len(party.locator("li").all()) >= 1, text
        shot = os.environ.get("PARTY_SHOTS")
        if shot:
            hist.screenshot(path=f"{shot}/party-{engine}-{width}.png")
        over = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert over <= 1, f"{over}px sideways at {width}"
        assert not errors, errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
def test_people_says_who_came_back_and_what_named_them(site, pw, engine, width):  # noqa: F811
    """The People section: how many crossed the path, how many came back,
    a row for each of those, and under the count what named them and why a
    second day may not show (owner, 2026-11-30, on a section with a count
    and no row: "shows nothing ???")."""
    b, pg, errors = open_page(pw, engine, site, width)
    try:
        show(pg, category="loot")
        pg.wait_for_selector("#people .headline", timeout=30000)
        lede = pg.locator("#people .headline").text_content()
        back = re.search(r"players crossed your path\. (\d+) of them more than once", lede)
        assert back, lede
        assert pg.locator("#people table.people tbody tr").count() == min(int(back.group(1)), 30)
        said = pg.locator("#people .sources").text_content()
        assert said.startswith("Named by ") and "Polestar's version probe since " in said, said
        assert "a second day" in said and "Polestar names a player once a week" in said, said
        over = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert over <= 1, f"{over}px sideways at {width}"
        assert not errors, errors
    finally:
        b.close()
