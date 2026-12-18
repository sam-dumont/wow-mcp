"""The live full view's "How you play" says when the analysis is out of
date, in a real browser (Chromium and WebKit, 390 and 1280 px): the
server's own timer (wow_forever_coach.mcp.auto, Service.age) over the demo
character's stored events, no model and no provider configured. The
review's flow (2026-11-28): an analysis made at level 38, then 17 h 07 of
play; the page kept saying "As of ..., by you." with nothing else. Now it
marks it, the findings stay below as they were then; a fresh one has no
mark; with the Recorder off since, it says the play can't be counted.

Needs the `browser` group. WOW_SHOTS=<dir> keeps a screenshot per case."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.test_browser import settled, show  # noqa: E402
from wow_forever_coach import ui  # noqa: E402
from wow_forever_coach.analysis import statefiles  # noqa: E402
from wow_forever_coach.mcp import auto  # noqa: E402
from wow_forever_coach.plan import planner  # noqa: E402
from wow_forever_coach.stores import parse_t  # noqa: E402

OFF = ("2026-11-13T00:00:00Z", "2026-11-14T00:00:00Z")  # /psrec off for that day
FINDING = {"key": "f1", "title": "Stop levelling in Ashenvale", "text": "Ashenvale's quests are grey for you.",
           "action": {"do": "Move to Stranglethorn", "where": "Stranglethorn Vale", "next_step": "Take the boat"},
           "score": 1.0}


def state(at: str) -> dict:
    return {"schema": statefiles.SCHEMA, "char": D.CHAR, "findings": {"f1": FINDING},
            "runs": [{"at": at, "kind": "client", "by": "player"}]}


@pytest.fixture(scope="module")
def sites(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    mp.setenv("ANALYSIS_STALE_PLAYED_HOURS", "15")
    mp.setattr(auto, "_SERVICE", None)  # made again from this environment
    planner._CACHE.clear()
    out, close = {}, []
    # The full one with its MCP (the Ask links), the other without.
    for name, rows in (("full", D.rows_for("full")),
                       ("gap", [r for r in D.rows_for("full") if r["feed"] != "wow-recorder"
                                or not parse_t(OFF[0]) <= parse_t(r["_time"]) < parse_t(OFF[1])])):
        vl = D.VL(rows)
        tmp = tmp_path_factory.mktemp(name)
        env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
               "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
               "ANALYSIS_STALE_PLAYED_HOURS": "15", "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c"),
               **({"MCP_AUTH": "none"} if name == "full" else {})}
        app = ui.App(env)
        app.port = 0
        srv = ui.serve(app)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        out[name] = (f"http://127.0.0.1:{srv.server_address[1]}/?char={D.CHAR}", app.analysis_env)
        close.append((srv, vl))
    yield out
    for srv, vl in close:
        srv.shutdown()
        srv.server_close()
        vl.close()
    planner._CACHE.clear()
    mp.undo()


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


def open_page(pw, engine, url, width):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # noqa: BLE001 - that browser isn't installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    pg.goto(url)
    show(pg, "session")
    pg.wait_for_selector("#analysis:not([hidden]) .asof", timeout=30000)
    settled(pg)
    return b, pg, errors


def shot(pg, name: str) -> None:
    shots = os.environ.get("WOW_SHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        pg.locator("#analysis").screenshot(path=str(Path(shots) / f"analysis-age-{name}.png"))


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [390, 1280])
def test_17_hours_of_play_later_it_says_out_of_date_and_keeps_the_findings(sites, pw, engine, width):
    url, env = sites["full"]
    statefiles.save_state(env, D.CHAR, state("2026-11-10T12:00:00+00:00"))
    b, pg, errors = open_page(pw, engine, url, width)
    try:
        text = pg.locator("#analysis .stale").inner_text()
        assert re.fullmatch(r"Out of date: made \w{3},? 10 Nov, 17h 08m of play ago \(it counts as current for "
                            r"15h\)\. You were level 38 then, 46 now\. What follows is from then\. "
                            r"Ask Claude or ChatGPT above to refresh it\.",
                            text), text
        # The status line first in the block (a status line only when there is something to do),
        # the findings still there.
        assert pg.locator("#analysis .body > .stale:first-child").count() == 1
        assert "Stop levelling in Ashenvale" in pg.locator("#analysis .findings").inner_text()
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, f"due-{engine}-{width}")
        assert not errors, errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_a_fresh_analysis_has_no_mark(sites, pw, engine):
    url, env = sites["full"]
    statefiles.save_state(env, D.CHAR, state("2026-11-18T21:00:00+00:00"))
    b, pg, errors = open_page(pw, engine, url, 1280)
    try:
        assert pg.locator("#analysis .stale").count() == 0
        assert "Stop levelling in Ashenvale" in pg.locator("#analysis .findings").inner_text()
        assert not errors, errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_recorder_off_since_says_it_cant_be_counted(sites, pw, engine):
    url, env = sites["gap"]
    statefiles.save_state(env, D.CHAR, state("2026-11-10T12:00:00+00:00"))
    b, pg, errors = open_page(pw, engine, url, 1280)
    try:
        text = pg.locator("#analysis .stale").inner_text()
        assert re.match(r"May be out of date: made \w{3},? 10 Nov, and the play since can’t be counted: the "
                        r"Recorder missed \d+ h \d\d of play since then \(levels [\d, ]+\)\. What follows is from "
                        r"then\. The next analysis refreshes it\.", text), text
        shot(pg, f"unknown-{engine}")
        assert not errors, errors
    finally:
        b.close()
