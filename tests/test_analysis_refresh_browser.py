"""The full view's "How you play" says where the analysis stands in every
state, and gives the words to paste in your own assistant with a copy
control, in a real browser (Chromium and WebKit, 390 and 1280 px, day and
night): the status the MCP carries too (wow_forever_coach.mcp.auto,
Service.freshness). Owner, 2026-11-30: no Refresh button on the page (it
went with its endpoint); the server's own timer still runs, and the line
says when.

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
from wow_forever_coach import ui  # noqa: E402
from wow_forever_coach.analysis import prep, served, statefiles  # noqa: E402
from wow_forever_coach.mcp import auto  # noqa: E402
from wow_forever_coach.plan import planner  # noqa: E402

FINDING = {"key": "f1", "title": "Stop levelling in Ashenvale", "text": "Ashenvale's quests are grey for you.",
           "action": {"do": "Move to Stranglethorn", "where": "Stranglethorn Vale", "next_step": "Take the boat"},
           "score": 1.0}
OLD, MID, FRESH = "2026-11-10T12:00:00+00:00", "2026-11-13T12:00:00+00:00", "2026-11-18T21:00:00+00:00"


def state(at: str, by: str = "player", prep_version: int | None = None) -> dict:
    run = {"at": at, "kind": "server" if by == "server" else "client", "by": by}
    out = {"schema": statefiles.SCHEMA, "char": D.CHAR, "findings": {"f1": FINDING}, "runs": [run]}
    if prep_version is not None:
        run["manifest"] = "m1"
        out["manifests"] = {"m1": {"id": "m1", "prep_version": prep_version}}
    return out


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    planner._CACHE.clear()
    vl = D.VL(D.rows_for("full"))
    tmp = tmp_path_factory.mktemp("refresh")
    key = tmp / "key"
    key.write_text("not-a-real-key\n")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
           "ANALYSIS_STALE_PLAYED_HOURS": "15", "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c"),
           "MCP_AUTH": "none"}
    app = ui.App(env)
    # The plan the page asks first, made before the first case: the server
    # serves it from its set (wow_forever_coach.prebuilt, kind "plan"), built before a
    # player gets the page. Made by the first request instead, it compiled
    # the semantic layer in that request (26 s on a laptop, 30 to 36 s on a
    # CI runner) and the first case's 30 s wait for the Session tab timed out.
    app.page().plan(D.CHAR)
    app.port = 0
    srv = ui.serve(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{srv.server_address[1]}/?char={D.CHAR}", "env": app.env, "key": str(key),
           "analysis_env": app.analysis_env, "tmp": tmp}
    srv.shutdown()
    srv.server_close()
    vl.close()
    planner._CACHE.clear()
    mp.undo()


@pytest.fixture
def server(site, monkeypatch):
    """service(**settings): this process' analysis service, with a model
    configured unless the settings take the key away."""

    def make(**settings) -> auto.Service:
        monkeypatch.setattr(auto, "sdk_installed", lambda module: True)
        monkeypatch.setattr(auto.Service, "client", lambda self: object())
        s = auto.Service({**site["env"], "ANALYSIS_API_KEY_FILE": site["key"], **settings})
        monkeypatch.setattr(auto, "_SERVICE", s)
        for f in (auto.SPEND_FILE, auto.LAST_FILE):
            (site["tmp"] / "a" / f).unlink(missing_ok=True)
        return s

    return make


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
    pg.get_by_role("tab", name="Session", exact=True).click()
    # "Current" sits in the closed Sources and method line: attached, not visible.
    pg.wait_for_selector("#analysis:not([hidden]) [data-state]", state="attached", timeout=30000)
    settled(pg, folds=True)
    return b, pg, errors


def shot(pg, name: str) -> None:
    shots = os.environ.get("WOW_SHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        pg.locator("#analysis").screenshot(path=str(Path(shots) / f"analysis-refresh-{name}.png"))


def assistant_words(pg) -> str:
    """The server's words for your own assistant (analysis_status.refresh.assistant)."""
    a = pg.request.get(pg.url.split("?")[0] + f"api/analysis?name={D.CHAR}").json()
    return a["analysis_status"]["refresh"]["assistant"]


@pytest.mark.parametrize("engine,width,scheme", [("chromium", 1280, "light"), ("chromium", 390, "dark"),
                                                 ("webkit", 1280, "dark")])
def test_the_prompt_for_your_own_assistant_sits_under_the_status_line_with_a_copy_control(
        site, server, pw, engine, width, scheme):
    """Owner, 2026-11-30: no Refresh button on the page; the words to paste
    into your own assistant, from the server (never typed in web/), with a
    copy control. Copied when the clipboard takes it, selected when not."""
    server()
    statefiles.save_state(site["analysis_env"], D.CHAR, state(OLD))
    b, pg, errors = open_page(pw, engine, site["url"], width, scheme)
    try:
        line = pg.locator("#analysis [data-state]")
        assert line.get_attribute("data-state") == "out_of_date"
        assert pg.locator("#anarefresh, .anarefresh, #anarefreshcost").count() == 0
        # One copy control in the block: under the status line, or in the card that says the
        # analysis is getting old (loadNudge) when that one shows.
        box = pg.locator("#analysis .nudgecmd")
        assert box.count() == 1
        words = assistant_words(pg)
        assert words and box.locator("code").inner_text() == words
        # The clipboard refuses (no permission here): the words are selected instead.
        pg.evaluate("() => { if (navigator.clipboard) navigator.clipboard.writeText = () => Promise.reject(new Error('no')); }")
        box.get_by_role("button", name="Copy").click()
        sync_api.expect(box.locator("button")).to_have_text(re.compile("^Selected"))
        assert pg.evaluate("String(window.getSelection())") == words
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, f"prompt-{engine}-{width}-{scheme}")
        assert not errors, errors
    finally:
        b.close()


def test_copy_puts_the_servers_words_on_the_clipboard(site, server, pw):
    server()
    statefiles.save_state(site["analysis_env"], D.CHAR, state(OLD))
    b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
    try:
        pg.context.grant_permissions(["clipboard-read", "clipboard-write"])
        box = pg.locator("#analysis .nudgecmd")
        box.get_by_role("button", name="Copy").click()
        sync_api.expect(box.locator("button")).to_have_text("Copied")
        assert pg.evaluate("navigator.clipboard.readText()") == assistant_words(pg)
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
                (statefiles.char_dir(env, D.CHAR) / statefiles.STATE_FILE).unlink()
            elif isinstance(kept, str):
                (statefiles.char_dir(env, D.CHAR) / statefiles.STATE_FILE).write_text(kept)
            else:
                statefiles.save_state(env, D.CHAR, kept)
            if b is not None:
                b.close()
            b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
            line = pg.locator("#analysis [data-state]")
            assert line.get_attribute("data-state") == want
            # A status line under the title only when there is something to do:
            # "Current" sits in the closed Sources and method line.
            assert line.is_visible() == (want != "current")
            # The one who pays reads when the server's own run comes, too (no button since 30 Nov).
            timer = r"( The server (refreshes it|runs the first one) itself [^.]+\. Asking your own assistant is free\.)?"
            assert re.fullmatch(text + timer, line.text_content()), line.text_content()
            shot(pg, f"state-{want}")
            assert not errors, errors
    finally:
        if b is not None:
            b.close()


def test_findings_judged_today_come_before_the_ones_to_revalidate(site, server, pw):
    """2026-11-30: forty findings marked "to revalidate", at the weight of
    their old confirmations, headed "Findings to act on" after a finished
    run. A marked one never comes before one judged under today's
    definitions, whatever its score (wow_forever_coach.analysis.keeping.rank)."""
    server()
    kept = state(FRESH)
    kept["findings"] = {
        "old": {**FINDING, "key": "old", "title": "Farm at level 28", "score": 9.0, "confirmations": 3,
                "revalidate": {"since": OLD, "why": ["prep version 13 -> 25"]}},
        "new": {**FINDING, "key": "new", "title": "Fights take longer in this zone", "score": 1.0}}
    statefiles.save_state(site["analysis_env"], D.CHAR, kept)
    b, pg, errors = open_page(pw, "chromium", site["url"], 1280)
    try:
        # The one judged today is a to-do; the marked one waits apart, under its own heading, in the player's words.
        pg.wait_for_selector("#analysis ol.todos .ftitle", timeout=30000)
        assert pg.locator("#analysis ol.todos:not(.held) .fname").first.inner_text() == "Fights take longer in this zone"
        assert pg.locator("#analysis h3", has_text="On hold until the next analysis").count() == 1
        held = pg.locator("#analysis ol.held .ftitle").first
        assert held.locator(".fname").inner_text().startswith("Farm at level 28") and served.HELD in held.inner_text()
        assert not errors, errors
    finally:
        b.close()


def test_a_friends_account_line_says_when_the_server_runs(site, server, pw, monkeypatch):
    """On a friend's account the server's run is on the host's credit: the
    status line says when it comes by itself, and the prompt is there."""
    monkeypatch.setitem(site["env"], "WOW_STATE_DIR", site["env"]["ANALYSIS_STATE_DIR"])
    monkeypatch.setitem(site["env"], "OPERATOR_NAME", "Sam")
    server()
    statefiles.save_state(site["analysis_env"], D.CHAR, state(MID))
    b, pg, errors = open_page(pw, "chromium", site["url"], 390)
    try:
        line = pg.locator("#analysis [data-state]")
        assert line.get_attribute("data-state") == "getting_old"
        assert re.fullmatch(r"Getting old: 13h 2\dm of play since it was made, out of date at 15h\. "
                            r"Ask Claude or ChatGPT above to refresh it\. The server refreshes it itself in about "
                            r"1h [34]\dm of play, on Sam’s credit\. Asking your own assistant is free\.",
                            line.inner_text()), line.inner_text()
        assert pg.locator("#analysis .nudgecmd code").is_visible()
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(pg, "friend")
        assert not errors, errors
    finally:
        b.close()
