"""The full view's "How you play" on a real kept state, in a real browser
(Chromium and WebKit): a finding kept before the placeholder rule whose text
types a number nothing binds is held (its marker in the player's words, the
reasons on hover, its action waiting), a finding rechecked says when it was, and the section says how the nightly recheck
works (external review, 2026-11-22). The state goes through the real
wow_forever_coach.analysis.served.answer, migration included.

Needs the `browser` group."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.test_browser import show  # noqa: E402
from wow_forever_coach import ui  # noqa: E402
from wow_forever_coach.analysis import served, statefiles, verify  # noqa: E402
from wow_forever_coach.plan import planner  # noqa: E402


def _state() -> dict:
    checked = (datetime.now(UTC) - timedelta(hours=3)).isoformat(timespec="seconds")
    base = {"sql": "SELECT COUNT(*) AS n FROM records WHERE kind='death'", "sql_params": None, "engine": "sqlite",
            "expect": {"n": 5}, "row": {"n": 5}, "kb": [], "action": None, "action_template": None,
            "observation": False, "relevance": 1, "weight": 1.0, "score": 1.0, "last_checked": checked,
            "first_seen": checked, "title_template": "Deaths", "title": "Deaths"}
    act = {"do": "Rest before each pull in the Wetlands", "where": "Wetlands", "blocked_by": "",
           "next_step": "Sit down after every fight"}
    return {"schema": statefiles.SCHEMA, "char": D.CHAR, "nudges": [], "patterns": [],
            "runs": [{"at": checked, "kind": "client", "new": 2}],
            "findings": {
                "typed": {**base, "key": "typed", "text": "You died 3 times.", "claim_template": "You died 3 times.",
                          "action": act, "action_template": act},
                "bound": {**base, "key": "bound", "text": "You died 5 times.", "score": 0.9,
                          "claim_template": "You died {n} times.", "action": act, "action_template": act},
                # As the live page showed it (2026-12-01): the reasons glued to the title, version tags and all.
                "old": {**base, "key": "old", "title": "Level 28 ran furthest over plan, with little fighting",
                        "text": "You died 5 times.", "claim_template": "You died {n} times.", "score": 0.5,
                        "action": act, "action_template": act,
                        "revalidate": {"since": checked, "why": ["prep version 13 -> 33",
                                                                 "forever_db 2026.11.1 -> 2026.11.2"]}}}}


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("numbers")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
           "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c")}
    statefiles.save_state(env, D.CHAR, _state())
    planner._CACHE.clear()
    app = ui.App(env)
    app.port = 0
    srv = ui.serve(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/?char={D.CHAR}"
    srv.shutdown()
    srv.server_close()
    vl.close()
    planner._CACHE.clear()
    mp.undo()


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_unbound_numbers_say_to_revalidate_and_each_finding_says_when_checked(url, pw, engine):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # noqa: BLE001 - that browser isn't installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    try:
        pg.goto(url)
        show(pg, "session")
        pg.wait_for_selector("#analysis:not([hidden]) ol.todos", timeout=30000)
        # The finding still judged is a to-do; the held ones wait apart (keeping.rank).
        bound = pg.locator("#analysis ol.todos:not(.held) > li").first.inner_text()
        held = pg.locator("#analysis ol.held > li")
        assert held.count() == 2
        typed = held.filter(has_text="You died 3 times.")
        # A held finding says so in the player's words; the reasons are the marker's hover, its action waits.
        assert served.HELD in typed.inner_text() and "Sit down" not in typed.inner_text()
        assert "Sit down after every fight" in bound and "You died 5 times." in bound
        assert typed.locator(".ftitle .tag").get_attribute("title") == f"{verify.UNBOUND_WHY} (3)"
        assert pg.locator("#analysis h3", has_text="On hold until the next analysis").count() == 1
        # The live finding of 2026-12-01: its title and the marker are two elements, a space between.
        old = held.filter(has_text="Level 28 ran furthest").locator(".ftitle")
        assert old.locator(".fname").inner_text() == "Level 28 ran furthest over plan, with little fighting"
        assert old.locator(".tag").inner_text() == served.HELD
        # A space between them in the text (copied, read aloud); WebKit's innerText drops it beside an inline-block.
        assert old.text_content().startswith("Level 28 ran furthest over plan, with little fighting " + served.HELD)
        shown = pg.locator("#analysis").inner_text()
        assert "prep version" not in shown and "->" not in shown and "forever_db" not in shown
        # Only the finding rechecked says it was: a held one isn't.
        checked = pg.locator("#analysis .todo .checked").all_inner_texts()
        assert checked == ["Numbers recomputed from your data 3 h ago."], checked
        refresh = pg.locator("#analysis .refresh").inner_text()
        assert refresh.startswith("Every night from 04:00") and "No nightly recheck yet." in refresh
        assert not errors, errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_a_tab_clicked_while_the_page_loads_stays_open(url, pw, engine):
    """The 0.7.0 release gate: on a loaded runner the test above clicked
    Session before the page's config came back, when the tabs had no
    click handler yet, and the page stayed on Overview. The config is held
    here so the click always lands first."""
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # noqa: BLE001 - that browser isn't installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    held = []
    pg.route("**/api/config*", lambda r: held.append(r))
    try:
        pg.goto(url)
        while not held:
            pg.wait_for_timeout(50)
        pg.click("#tab-session")
        held[0].continue_()
        pg.wait_for_selector("#analysis:not([hidden]) ol.todos", state="attached", timeout=15000)
        assert pg.locator("#tab-session").get_attribute("aria-selected") == "true"
        assert pg.locator("#home").is_hidden()
    finally:
        b.close()
