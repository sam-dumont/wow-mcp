"""The coverage lines on the full view, in a real browser (wow_forever_coach.coverage):
one short line where a missing stretch of a source changes what a number
means, nowhere else.

The docs demo (tests/degraded.py) with the Recorder off for an hour of one
evening and no Syndicator sheet, so the worn items come from Battle.net,
read 5 hours ago from the last complete read:
- Deaths: "The Recorder missed about 1h 10m of play (level 28) ...";
- the journal, on the newest session of level 28 only;
- Equipment: "Equipment last read 5 h ago ...".
The full demo (no gap, a fresh read) shows none of them.

The static sites the publisher builds from the same store (owner,
2026-11-22): /zogzog/ says the same lines, word for word; the public site
says "Equipment may be out of date." under the equipment and nothing with a
time, a length or a level (it has no Deaths or journal).

COVERAGE_SHOTS=<dir> also saves each line's section at 390 and 1280 px, light
and dark, per engine."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.conftest import Running  # noqa: E402
from tests.test_browser import settled, show, wait_count  # noqa: E402
from tests.test_coverage_static import Built, gap_rows, stale_read  # noqa: E402
from wow_forever_coach import coverage, static, ui  # noqa: E402
from wow_forever_coach.gear import worn as gearworn  # noqa: E402
from wow_forever_coach.mcp import tools as T  # noqa: E402

SHOTS = os.environ.get("COVERAGE_SHOTS")
WORN = {"head": {"item_id": 10504, "stats": {}}, "chest": {"item_id": 14152, "stats": {}}}


def _serve(tmp, rows, bnet):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    mp.setattr(gearworn, "armory_worn", lambda store, char: gearworn.worn_stats(WORN))
    mp.setattr(coverage, "bnet_of", lambda store, char: bnet())
    vl = D.VL(rows)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "MODEL3D": "off",
           "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    T._MISSING.clear()
    r = Running(ui.App(env))
    return r, vl, mp


@pytest.fixture(scope="module")
def gap(tmp_path_factory):
    rows = [r for r in D.rows_for("recorder-gap") if r["feed"] not in ("wow-gear", "wow-bags")]
    r, vl, mp = _serve(tmp_path_factory.mktemp("cov"), rows,
                       lambda: {"as_of": time.time() - 5 * 3600, "fallback": True})
    yield r
    r.close()
    vl.close()
    mp.undo()


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    rows = [r for r in D.base_rows() if r["feed"] not in ("wow-gear", "wow-bags")]
    r, vl, mp = _serve(tmp_path_factory.mktemp("full"), rows, lambda: {"as_of": time.time() - 1800, "fallback": False})
    yield r
    r.close()
    vl.close()
    mp.undo()


def _page(engine, width, scheme="light"):
    with sync_api.sync_playwright() as p:
        try:
            b = getattr(p, engine).launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"no {engine}: {e}")
        try:
            yield b.new_page(viewport={"width": width, "height": 1000}, color_scheme=scheme)
        finally:
            b.close()


def _open_live(pg, server, tab, category=None):
    url = f"{server.base}/?char={D.CHAR}&tab={tab}"
    pg.goto(f"{url}&category={category}" if category else url, wait_until="domcontentloaded")
    settled(pg, timeout=60)


def _shot(pg, sel: str, name: str, until: str | None = None) -> None:
    """`sel` (down to the bottom of `until`, inside it, when given)."""
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        el = pg.locator(sel).first
        el.scroll_into_view_if_needed()
        path = str(Path(SHOTS) / f"{name}.png")
        if until is None:
            el.screenshot(path=path)
            return
        a, b = el.bounding_box(), pg.locator(until).first.bounding_box()
        y = pg.evaluate("() => scrollY")  # the boxes are the viewport's, the clip the page's
        pg.screenshot(path=path, full_page=True, clip={"x": a["x"], "y": a["y"] + y, "width": a["width"],
                                                       "height": b["y"] + b["height"] - a["y"]})


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("scheme", ["light", "dark"] if SHOTS else ["light"])
def test_the_lines_where_they_change_the_meaning(gap, engine, width, scheme):
    for pg in _page(engine, width, scheme):
        _open_live(pg, gap, "leveling", "combat")
        wait_count(pg, "#deaths p.covnote", 1)
        assert pg.locator("#deaths p.covnote").inner_text().startswith("The Recorder missed about 1h 1")
        assert "(level 28)" in pg.locator("#deaths p.covnote").inner_text()
        # Per level over the levels the Recorder saw whole: 28 out of both sides (review 6).
        per = pg.locator("#deaths .perlevel").inner_text()  # in the block's Sources and method
        assert per == "0.9 a level, over 22 levels recorded whole by Polestar Recorder.", per
        tag = f"{engine}-{width}-{scheme}"
        _shot(pg, "#deaths", f"deaths-{tag}")
        show(pg, "overview", category="equipment")
        wait_count(pg, "#gear p.covnote", 1)
        assert pg.locator("#gear p.covnote").inner_text() == "Equipment last read 5 h ago: what you wear now may differ."
        over = pg.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        assert over <= 0, over
        _shot(pg, "#gear", f"equipment-{tag}", until="#gear .dollfoot")
        _open_live(pg, gap, "journal")
        wait_count(pg, "#journal .jentry", None)
        # The journal is drawn twice on a load (the tab, then the character):
        # open a session only once both are in, or the second closes it.
        pg.wait_for_load_state("networkidle")
        # Once, on the newest session of level 28: open it to read it.
        pg.locator("#journal .jentry details:has(p.covnote) summary").first.click()
        note = pg.locator("#journal p.covnote:visible")
        wait_count(pg, "#journal p.covnote:visible", 1)
        assert pg.locator("#journal p.covnote").count() == 1
        assert note.inner_text().startswith("The Recorder missed about 1h 1") and "level 28" in note.inner_text()
        _shot(pg, "#journal .jentry:has(p.covnote)", f"journal-{tag}")


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_no_line_with_nothing_missed(full, engine):
    for pg in _page(engine, 1280):
        _open_live(pg, full, "leveling", "combat")
        wait_count(pg, "#deaths .body > *")
        show(pg, "overview", category="equipment")
        wait_count(pg, "#gear .dollfoot")  # and settled: nothing more to draw
        assert pg.locator("p.covnote").count() == 0
        _open_live(pg, full, "journal")
        wait_count(pg, "#journal .jentry")
        assert pg.locator("#journal p.covnote").count() == 0


# ---------------------------------------------------------------- the static sites


@pytest.fixture(scope="module")
def sites(tmp_path_factory):
    """The publisher's two bundles over the `gap` store, served by the pod's
    own static server; the zogzog key is a throwaway one (Built)."""
    b = Built(tmp_path_factory.mktemp("covsites"), gap_rows(), stale_read())
    site = static.Site({"SITE_DIR": b.env["PUBLISH_DIR"], "ZOGZOG_PATH": "/zogzog/", "BIND": "127.0.0.1", "PORT": "0"})
    srv = static.Server(("127.0.0.1", 0), static.make_handler(site))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    yield {"public": f"{base}/?char={D.CHAR}", "zogzog": f"{base}/zogzog/?char={D.CHAR}&tab=overview#{b.key}"}
    srv.shutdown()
    srv.server_close()
    b.close()


def _lines(pg, shot_tag=None) -> dict[str, str]:
    show(pg, "leveling", category="combat")
    wait_count(pg, "#deaths p.covnote", 1)
    deaths = pg.locator("#deaths p.covnote").inner_text()
    if shot_tag:
        _shot(pg, "#deaths", f"zogzog-deaths-{shot_tag}")
    show(pg, "overview", category="equipment")
    wait_count(pg, "#gear p.covnote", 1)
    if shot_tag:
        _shot(pg, "#gear", f"zogzog-equipment-{shot_tag}", until="#gear .dollfoot")
    return {"#deaths": deaths, "#gear": pg.locator("#gear p.covnote").inner_text()}


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("scheme", ["light", "dark"] if SHOTS else ["light"])
def test_zogzog_says_the_full_views_lines(gap, sites, engine, width, scheme):
    for pg in _page(engine, width, scheme):
        _open_live(pg, gap, "overview")
        full = _lines(pg)
        # One page per address: WebKit's driver crashes when a page swaps
        # its process (another origin, or another query before the same #key).
        pg = pg.context.browser.new_page(viewport={"width": width, "height": 1000}, color_scheme=scheme)
        pg.goto(sites["zogzog"], wait_until="domcontentloaded")
        zz = _lines(pg, f"{engine}-{width}-{scheme}")
        assert zz == full and "(level 28)" in zz["#deaths"] and "5 h ago" in zz["#gear"], zz
        assert pg.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") <= 0
        # The journal's line, on the same session as the full view's.
        pg = pg.context.browser.new_page(viewport={"width": width, "height": 1000}, color_scheme=scheme)
        pg.goto(sites["zogzog"].replace("tab=overview", "tab=journal"), wait_until="domcontentloaded")
        wait_count(pg, "#journal .jentry details:has(p.covnote)")  # and the page settled: no second draw to come
        pg.locator("#journal .jentry details:has(p.covnote) summary").first.click()
        wait_count(pg, "#journal p.covnote:visible", 1)
        note = pg.locator("#journal p.covnote").inner_text()
        assert note.startswith("The Recorder missed about 1h 1") and "level 28" in note


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("scheme", ["light", "dark"] if SHOTS else ["light"])
def test_public_says_it_without_a_time(sites, engine, width, scheme):
    for pg in _page(engine, width, scheme):
        # wait_count waits for the gear and the app's final draw, including fonts.
        pg.goto(sites["public"], wait_until="domcontentloaded")
        show(pg, "overview", category="equipment")
        wait_count(pg, "#gear p.covnote", 1)
        assert pg.locator("p.covnote").all_inner_texts() == ["Equipment may be out of date."]
        assert pg.locator("#deaths").count() == 0 and pg.locator("#journal").count() == 0
        text = pg.locator("body").inner_text()
        assert not re.search(r"\bago\b|last read|missed", text), text
        _shot(pg, "#gear", f"public-equipment-{engine}-{width}-{scheme}", until="#gear .dollfoot")
        show(pg, "overview", category="talents")
        # The Recorder is named only as a source of the talent changes (its name and state, each
        # change's source: owner, 2026-11-30), never for what it recorded or missed.
        wait_count(pg, "#talents .thistory .tsources", 1)
        talents = pg.locator("#talents").inner_text()
        assert pg.locator("body").inner_text().count("Recorder") == talents.count("Recorder"), text
        assert not re.search(r"\b\d{1,2}:\d{2}\b|\bago\b|last read|missed|Shows ", talents), talents
        assert pg.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") <= 0
