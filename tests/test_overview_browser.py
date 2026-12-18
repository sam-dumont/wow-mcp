"""Owner landing and session navigation, including partial saves and the level cap."""

import re

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.test_browser import settled  # noqa: E402
from tests.test_dungeon_lines_browser import site  # noqa: E402, F401
from tests.test_page_blocks_browser import browser  # noqa: E402, F401


@pytest.mark.parametrize("width", [390, 1280])
def test_current_guide_leads_to_its_step_and_session_is_one_click_away(browser, site, width):  # noqa: F811
    page = browser.new_page(viewport={"width": width, "height": 844})
    try:
        # The real Overview and UI must agree even when other suggestions are ranked first.
        with page.expect_response(re.compile(r"/api/overview\?")) as answer:
            page.goto(site)
        canonical = answer.value.json()["current_route"]
        home = page.locator("#home")
        primary = home.get_by_role("region", name="Next step")
        primary.get_by_role("heading", name="Resume your guide").wait_for()
        assert canonical["anchor_title"] in primary.inner_text()
        assert str(canonical["anchor_step"]) in primary.inner_text()
        assert home.get_by_role("progressbar", name="Experience this level").is_visible()
        assert home.get_by_role("heading", name="Pace").count() == 0
        assert home.get_by_role("heading", name="Kill speed").count() == 0
        route_link = primary.get_by_role("link")
        assert route_link.bounding_box()["y"] < 844
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        route_link.click()
        route = page.get_by_role("tabpanel", name="Route & travel")
        objective = route.get_by_text(canonical["anchor_title"], exact=True).first
        playwright.expect(objective).to_be_visible()
        page.reload()
        playwright.expect(objective).to_be_visible()
        page.get_by_role("tab", name="Overview").click()
        home.get_by_role("link", name="Plan a session").click()
        session = page.locator("#session")
        session.get_by_role("heading", name="Session suggestions").wait_for()
        assert session.locator(".smoves > li").count() in (1, 2, 3)
        playwright.expect(session.get_by_role("button", name="Plan it")).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        page.close()


@pytest.mark.parametrize("level", [None, 48, 60], ids=["unrecorded", "no-guide", "at-cap"])
def test_missing_route_and_level_cap_keep_one_honest_next_step(browser, site, level):  # noqa: F811
    page = browser.new_page(viewport={"width": 390, "height": 844})
    upgrade = {"kind": "enchant", "title": "Enchant the equipped chest", "link": "#advice"}

    def overview(request):
        # Capped characters can still have a saved levelling route.
        response = {"header": {"level": level, "at_level_cap": level == 60}, "moves": []}
        if level == 60:
            response.update(current_route={"guide_title": "Earlier guide", "anchor_step": 12},
                            moves=[{"kind": "deaths_zone", "link": "#deaths", "title": "Past deaths"}, upgrade])
        request.fulfill(json=response)

    page.route("**/api/overview?*", overview)
    try:
        page.goto(site)
        home = page.locator("#home")
        next_step = home.get_by_role("region", name="Next step")
        next_step.wait_for()
        settled(page, folds=True)
        assert home.get_by_role("link", name="Plan a session").is_visible()
        assert home.get_by_role("heading", name="Resume your guide").count() == 0
        if level == 60:
            assert "Level cap reached" in home.inner_text()
            assert home.get_by_role("progressbar").count() == 0
            assert upgrade["title"] in next_step.inner_text()
            assert "Past deaths" not in next_step.inner_text()
            assert "Earlier guide" not in next_step.inner_text()
        elif level:
            assert "No confirmed guide step or upgrade" in next_step.inner_text()
        else:
            assert "No character progress recorded yet" in next_step.inner_text()
            assert "/reload" in next_step.inner_text()
    finally:
        page.close()


def test_the_pace_and_next_level_tiles_read_one_leveling_pace(browser, site):  # noqa: F811
    """The Pace tile is the leveling time a level (flights in), its played
    time with professions and town apart under it, and Next level runs on
    the same leveling XP an hour: two paces side by side read as a
    contradiction (review of sam-dumont/wow-mcp#606)."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(site)
        page.locator(".tabs button", has_text="Character").first.click()
        facts = page.locator("#hero .facts")
        playwright.expect(facts).to_be_visible()
        pace = facts.locator("div", has=page.locator("dt", has_text="Pace")).inner_text()
        nxt = facts.locator("div", has=page.locator("dt", has_text="Next level")).inner_text()
        assert "a level leveling, over the last 3" in pace, pace
        assert re.search(r"\d+h \d+m played", pace), pace
        assert "XP an hour leveling" in nxt, nxt
        assert "over the last 5" not in pace and "+ " not in nxt
    finally:
        page.close()
