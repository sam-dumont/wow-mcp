"""The full view's "How you play" says where the analysis stands in every
state, and the person can refresh it from the page, in a real browser
(Chromium and WebKit, 390 and 1280 px, day and night): the status the MCP
carries too (wowstats.analysis.auto, Service.freshness) and the server's own
run started by a click (Service.refresh_now, the worker and run_job the
timer uses). Owner, 2026-11-30: an answer told him the analysis was
"11 h 14 of play old" and the page said nothing, and offered no way to
refresh it.

The model is faked at the runner (no provider, no key that works, no call):
the fake waits for the test, then leaves a new analysis as a finished run
does. Everything before and after it is the real path.

Needs the `browser` group. WOW_SHOTS=<dir> keeps a screenshot per case."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.test_browser import settled  # noqa: E402
from wowstats import analysis, ui  # noqa: E402
from wowstats import plan as planmod  # noqa: E402
from wowstats.analysis import auto, prep  # noqa: E402

FINDING = {"key": "f1", "title": "Stop levelling in Ashenvale", "text": "Ashenvale's quests are grey for you.",
           "action": {"do": "Move to Stranglethorn", "where": "Stranglethorn Vale", "next_step": "Take the boat"},
           "score": 1.0}
OLD, MID, FRESH = "2026-11-10T12:00:00+00:00", "2026-11-13T12:00:00+00:00", "2026-11-18T21:00:00+00:00"


def state(at: str, by: str = "player", prep_version: int | None = None) -> dict:
    run = {"at": at, "kind": "server" if by == "server" else "client", "by": by}
    out = {"schema": analysis.SCHEMA, "char": D.CHAR, "findings": {"f1": FINDING}, "runs": [run]}
    if prep_version is not None:
        run["manifest"] = "m1"
        out["manifests"] = {"m1": {"id": "m1", "prep_version": prep_version}}
    return out


class FakeRunner:
    """The model run, faked where the server would call a provider."""

    go = threading.Event()

    def __init__(self, cfg, client, spend, ctx, char, via="auto"):
        self.env, self.char, self.via = ctx.environ(), char, via
        self.calls, self.usd, self.tokens = 7, 0.42, 90_000

    def at_pass(self) -> str:
        return "the explore pass"

    def run(self) -> dict:
        assert FakeRunner.go.wait(60), "the test never let the run end"
        analysis.save_state(self.env, self.char, state(FRESH, by="server"))
        return {"char": self.char, "status": "done", "why": "", "usd": 1.23, "tokens": 500_000, "calls": 9,
                "nudges": 0}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    planmod._CACHE.clear()
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("refresh")
    key = tmp / "key"
    key.write_text("not-a-real-key\n")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
           "ANALYSIS_STALE_PLAYED_HOURS": "15", "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c"),
           "MCP_AUTH": "none"}
    app = ui.App(env)
    app.port = 0
    srv = ui.serve(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{srv.server_address[1]}/?char={D.CHAR}", "env": app.env, "key": str(key),
           "analysis_env": app.analysis_env, "tmp": tmp}
    FakeRunner.go.set()  # a run still waiting ends with the module
    srv.shutdown()
    srv.server_close()
    vl.close()
    planmod._CACHE.clear()
    mp.undo()


@pytest.fixture
def server(site, monkeypatch):
    """service(**settings): this process' analysis service, with a model
    configured unless the settings take the key away, and the runner faked."""

    def make(**settings) -> auto.Service:
        monkeypatch.setattr(auto, "sdk_installed", lambda module: True)
        monkeypatch.setattr(auto, "Runner", FakeRunner)
        monkeypatch.setattr(auto.Service, "client", lambda self: object())
        s = auto.Service({**site["env"], "ANALYSIS_API_KEY_FILE": site["key"], **settings})
        monkeypatch.setattr(auto, "_SERVICE", s)
        FakeRunner.go.clear()
        for f in (auto.SPEND_FILE, auto.LAST_FILE):
            (site["tmp"] / "a" / f).unlink(missing_ok=True)
        return s

    yield make
    FakeRunner.go.set()


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


def open_page(pw, engine, url, width, scheme="dark"):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # noqa: BLE001 - that browser isn't installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    pg.goto(url)
    pg.click("#tab-overview")
    pg.wait_for_selector("#analysis:not([hidden]) [data-state]", timeout=30000)
    settled(pg)
    return b, pg, errors


def shot(pg, name: str) -> None:
    shots = os.environ.get("WOW_SHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        pg.locator("#analysis").screenshot(path=str(Path(shots) / f"analysis-refresh-{name}.png"))


@pytest.mark.parametrize("engine,width,scheme", [("chromium", 1280, "light"), ("chromium", 390, "dark"),
                                                 ("webkit", 1280, "dark")])
def test_an_old_analysis_is_refreshed_from_the_page_without_a_reload(site, server, pw, engine, width, scheme):
    s = server()
    analysis.save_state(site["analysis_env"], D.CHAR, state(OLD))
    b, pg, errors = open_page(pw, engine, site["url"], width, scheme)
    try:
        line = pg.locator("#analysis [data-state]")
        assert line.get_attribute("data-state") == "out_of_date" and line.inner_text().startswith("Out of date: made ")
        btn = pg.locator("#anarefresh")
        # Before the click: what it costs and on whose credit; the free way beside it.
        assert btn.inner_text() == "Refresh on the server" and btn.is_enabled()
        assert pg.locator("#anarefreshcost").inner_text() == ("About $3.50 on your own credit. "
                                                              "Free: ask your own assistant above.")
        assert pg.locator("#askbox").is_visible()
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, f"before-{engine}-{width}-{scheme}")

        pg.evaluate("window.__same_page = true")
        btn.click()
        out = pg.locator("#anarefreshout")
        sync_api.expect(out).to_have_text(re.compile(r"^Running: the explore pass, 7 model calls, \$0\.42 so far\. "
                                                     r"It takes a few minutes; this page follows it\.$"), timeout=15000)
        assert pg.locator("#anarefresh").is_disabled()
        assert s.refresh_now(site["env"], D.CHAR)["refused"] == "in_progress"  # one run at a time
        # While the server runs it, nothing here says to run it from your own assistant as well
        # (2026-11-30: the owner did both at once, and paid for the one he was avoiding).
        line = pg.locator("#analysis [data-state]")
        sync_api.expect(line).to_contain_text("What follows is from then. The server is refreshing it now.")
        assert "Ask Claude" not in line.inner_text()
        assert pg.locator("#anarefreshcost").inner_text() == "About $3.50 on your own credit."
        sync_api.expect(pg.locator("#nudgebox")).to_be_hidden()
        shot(pg, f"running-{engine}-{width}-{scheme}")

        FakeRunner.go.set()
        sync_api.expect(out).to_have_text("Refreshed. It cost $1.23.", timeout=15000)
        sync_api.expect(pg.locator("#analysis [data-state]")).to_have_attribute("data-state", "current")
        assert pg.locator("#analysis .asof").inner_text().endswith("by the server.")
        assert re.fullmatch(r"Current: \d+[smh][ \dm]* of play since it was made, out of date at 15h\.",
                            pg.locator("#analysis [data-state]").inner_text())
        assert pg.locator("#anarefresh").is_enabled() and pg.evaluate("window.__same_page === true")
        assert analysis.last_refresh(analysis.load_state(site["analysis_env"], D.CHAR))["by"] == "server"
        shot(pg, f"done-{engine}-{width}-{scheme}")
        assert not errors, errors
    finally:
        b.close()


def test_every_state_has_its_line(site, server, pw):
    server()
    env = site["analysis_env"]
    cases = [
        (state(FRESH), "current", r"Current: \S+ of play since it was made, out of date at 15h\."),
        (state(MID), "getting_old", r"Getting old: 13h 2\dm of play since it was made, out of date at 15h\. "
                                    r"Ask Claude or ChatGPT above to refresh it\."),
        (state(FRESH, prep_version=prep.PREP_VERSION - 1), "older_version",
         rf"Made on older analysis data: prepared data {prep.PREP_VERSION - 1}, the server now serves "
         rf"{prep.PREP_VERSION}\. \S+ of play since it was made\. What follows is from then\. "
         r"Ask Claude or ChatGPT above to refresh it\."),
        # A kept file that doesn't read: said, never "no analysis yet".
        ('{"schema": 1, "runs": [{"at": "2026-11-1', "unknown",
         r"The analysis couldn’t be read: its kept file is damaged\."),
        (None, "never_run", r"No analysis yet\. \d+h( \d+m)? of play on record\. "
                            r"Ask Claude or ChatGPT above to run the first one\."),
    ]
    b = pg = None
    try:
        for kept, want, text in cases:
            if kept is None:
                (analysis.char_dir(env, D.CHAR) / analysis.STATE_FILE).unlink()
            elif isinstance(kept, str):
                (analysis.char_dir(env, D.CHAR) / analysis.STATE_FILE).write_text(kept)
            else:
                analysis.save_state(env, D.CHAR, kept)
            if b is not None:
                b.close()
            b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
            line = pg.locator("#analysis [data-state]")
            assert line.get_attribute("data-state") == want
            assert re.fullmatch(text, line.inner_text()), line.inner_text()
            assert pg.locator("#anarefresh").inner_text() == ("Run it on the server" if want == "never_run"
                                                              else "Refresh on the server")
            shot(pg, f"state-{want}")
            assert not errors, errors
    finally:
        if b is not None:
            b.close()


def test_findings_judged_today_come_before_the_ones_to_revalidate(site, server, pw):
    """2026-11-30: forty findings marked "to revalidate", at the weight of
    their old confirmations, headed "Findings to act on" after a finished
    run. A marked one never comes before one judged under today's
    definitions, whatever its score (wowstats.analysis.rank)."""
    server()
    kept = state(FRESH)
    kept["findings"] = {
        "old": {**FINDING, "key": "old", "title": "Farm at level 28", "score": 9.0, "confirmations": 3,
                "revalidate": {"since": OLD, "why": ["prep version 13 -> 25"]}},
        "new": {**FINDING, "key": "new", "title": "Fights take longer in this zone", "score": 1.0}}
    analysis.save_state(site["analysis_env"], D.CHAR, kept)
    b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
    try:
        titles = pg.locator("#analysis ol.findings").first.locator(".ftitle")
        assert pg.locator("#analysis h3", has_text="Findings to act on").count() == 1
        assert titles.nth(0).inner_text() == "Fights take longer in this zone"
        assert titles.nth(1).inner_text().startswith("Farm at level 28") and "to revalidate" in titles.nth(1).inner_text()
        assert not errors, errors
    finally:
        b.close()


def test_without_a_model_there_is_no_button_and_the_line_says_how(site, server, pw):
    server(ANALYSIS_API_KEY_FILE="")
    analysis.save_state(site["analysis_env"], D.CHAR, state(OLD))
    b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
    try:
        assert pg.locator("#anarefresh").count() == 0 and pg.locator(".anarefresh").count() == 0
        assert pg.locator("#analysis [data-state]").inner_text().endswith("Ask Claude or ChatGPT above to refresh it.")
        assert not errors, errors
    finally:
        b.close()


def test_at_the_spend_cap_the_button_says_why_it_cannot_run(site, server, pw):
    server(ANALYSIS_MONTHLY_BUDGET="1")
    analysis.save_state(site["analysis_env"], D.CHAR, state(OLD))
    b, pg, errors = open_page(pw, "webkit", site["url"], 390)
    try:
        assert pg.locator("#anarefresh").is_disabled()
        assert pg.locator("#anarefreshcost").inner_text() == (
            "Not now: a run would likely cross the budget: about $3.50 a run, $1.00 of $1.00 left this month. "
            "Free: ask your own assistant above.")
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, "cap")
        assert not errors, errors
    finally:
        b.close()


def test_a_friends_account_has_no_button_and_its_line_says_when_the_server_runs(site, server, pw, monkeypatch):
    """The button spends the clicker's own credit (ruling of 2026-11-30): on a
    friend's account the run would be on the host's, so there is none."""
    monkeypatch.setitem(site["env"], "WOW_STATE_DIR", site["env"]["ANALYSIS_STATE_DIR"])
    monkeypatch.setitem(site["env"], "OPERATOR_NAME", "Sam")
    server()
    analysis.save_state(site["analysis_env"], D.CHAR, state(MID))
    b, pg, errors = open_page(pw, "chromium", site["url"], 390)
    try:
        assert pg.locator("#anarefresh").count() == 0 and pg.locator(".anarefresh").count() == 0
        line = pg.locator("#analysis [data-state]")
        assert line.get_attribute("data-state") == "getting_old"
        assert re.fullmatch(r"Getting old: 13h 2\dm of play since it was made, out of date at 15h\. "
                            r"Ask Claude or ChatGPT above to refresh it\. The server refreshes it itself in about "
                            r"1h [34]\dm of play, on Sam’s credit\. Asking your own assistant is free\.",
                            line.inner_text()), line.inner_text()
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, "friend")
        assert not errors, errors
    finally:
        b.close()
