"""The page's blocks, closed, in a real browser (owner, 2026-11-30: "the UI
is too busy ... impossible to really understand what is happening", and
"there's no mention of the kill speed or anything on the dashboard?").

The three block rules, on the docs demo (tests/degraded.py):
- closed, a row of key figures holds at most three numbers, the rest
  behind Details (closed);
- sources, coverage and method sit in one closed "Sources and method" line,
  the last thing in the block;
- a status line under a title only where there is something to do.
The Fights block reads one server answer (/api/fights) and says the same
numbers, from the combat log or, without one, from the Recorder with that
basis said. The tab split: Leveling holds the climb, Fights, How you play
and Dungeons; Character does not, at 1280 and 390 px.

Needs the `browser` group. About 40 s on one worker."""

from __future__ import annotations

import json

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.conftest import Running  # noqa: E402
from tests.test_browser import settled  # noqa: E402
from wowstats import ui  # noqa: E402
from wowstats.mcp import tools as T  # noqa: E402

# How you play shows only where the viewer can act on it (an assistant or the
# server's timer): the docs demo has neither, so it is checked in
# tests/test_analysis_refresh_browser.py.
LEVELING = ("levels", "fights", "dungeons")


def _serve(tmp, rows):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(rows)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "MODEL3D": "off",
           "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    T._MISSING.clear()
    return Running(ui.App(env)), vl, mp


def _site(tmp_path_factory, scenario):
    r, vl, mp = _serve(tmp_path_factory.mktemp(scenario), D.rows_for(scenario))
    r.scenario = scenario
    yield r
    r.close()
    vl.close()
    mp.undo()


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The full demo: every test reads it."""
    yield from _site(tmp_path_factory, "full")


@pytest.fixture(scope="module")
def site_no_log(tmp_path_factory):
    """The demo without a combat log: only the Fights test that needs it."""
    yield from _site(tmp_path_factory, "no-combatlog")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - not installed
            pytest.skip(f"no chromium: {e}")
        yield b
        b.close()


def _open(browser, site, tab, width):
    pg = browser.new_page(viewport={"width": width, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    pg.goto(f"{site.base}/?char={D.CHAR}", wait_until="domcontentloaded")
    settled(pg, timeout=60, folds=True)
    pg.click(f"#tab-{tab}")
    pg.wait_for_selector("#fights .body > *", timeout=60000) if tab == "leveling" else None
    settled(pg, timeout=60, folds=True)
    return pg, errors


RULES = """() => {
  const out = [];
  for (const box of document.querySelectorAll('#main section')) {
    if (box.hidden || !box.offsetParent) continue;
    const id = box.id || box.className;
    for (const f of box.querySelectorAll('.figures, dl.kpis')) {
      const n = f.matches('.kpis') ? f.querySelectorAll(':scope > div').length : f.querySelectorAll('dd').length;
      if (n > 3) out.push(`${id}: more than three numbers`);
    }
    for (const d of box.querySelectorAll('details.more, details.srcs')) {
      if (d.open) out.push(`${id}: ${d.className} open at load`);
    }
    for (const s of box.querySelectorAll('details.srcs')) {
      const host = s.parentElement;
      if (host.lastElementChild !== s) out.push(`${id}: Sources and method is not the last thing`);
    }
    const lines = [...box.querySelectorAll('.bstatus')].filter((x) => x.offsetParent);
    if (lines.length > 1) out.push(`${id}: ${lines.length} status lines`);
  }
  return out;
}"""


@pytest.mark.parametrize("tab", ["overview", "leveling"])
@pytest.mark.parametrize("width", [1280, 390])
def test_every_block_follows_the_three_rules(site, browser, tab, width):
    pg, errors = _open(browser, site, tab, width)
    try:
        assert pg.evaluate(RULES) == []
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        # The tab split: the Leveling blocks show in Leveling only.
        shown = pg.evaluate(f"{list(LEVELING)}.filter((id) => {{ const e = document.getElementById(id);"
                            " return e && !e.hidden && e.offsetParent; })")
        assert shown == (list(LEVELING) if tab == "leveling" else [])
        assert not errors, errors
    finally:
        pg.close()


def _fights_page(site, browser):
    status, _, body = site.get(f"/api/fights?name={D.CHAR}")
    assert status == 200
    pg, errors = _open(browser, site, "leveling", 1280)
    box = pg.locator("#fights")
    return json.loads(body), pg, errors, box, *_kpis(box)


def _kpis(box):
    """The block's key figures (kpi(): a value, its label, a note), in order."""
    row = box.locator("dl.kpis").first
    return row.locator(":scope > div > dd:not(.knote)").all_inner_texts(), row.locator(":scope > div > dt").all_inner_texts()


def test_fights_say_the_servers_numbers_with_their_basis(site, browser):
    f, pg, errors, box, figs, labels = _fights_page(site, browser)
    try:
        assert len(figs) <= 3
        assert f["basis"] == "combatlog"
        assert box.locator("dl.kpis .knote").first.inner_text().startswith(f"over {f['fights']:,} fights since ")
        assert figs[0] == f"{f['s_per_kill']:.1f} s" and figs[1] == f"{f['dps']:,.0f}"
        assert labels[:2] == ["a kill", "damage a second"]
        # Every number above is the server's: nothing is worked out on the page.
        assert pg.locator("#fights details.srcs").count() == 1
        assert not errors, errors
    finally:
        pg.close()


def test_fights_without_a_combat_log_say_the_recorders_basis(site_no_log, browser):
    """No fight: the Recorder's seconds in combat, that basis said, and the
    do-line turns the combat log on."""
    f, pg, errors, box, figs, labels = _fights_page(site_no_log, browser)
    try:
        assert len(figs) <= 3
        assert f["basis"] == "recorder"
        assert labels[0] == "in combat a kill" and "counted by Polestar Recorder" in box.inner_text()
        assert "No fight in the combat log yet" in box.inner_text()
        assert figs[0] == f"{f['s_per_kill']:.1f} s"
        assert f["do"]["rule"] == "combatlog"
        assert box.locator(".doline").count() == 1
        assert pg.locator("#fights details.srcs").count() == 1
        assert not errors, errors
    finally:
        pg.close()


def test_the_overview_leads_with_the_next_session_and_the_kill_speed_card(site, browser):
    """Owner, 1 Dec 2026: the top of the page is the few things to do next
    session, each with one number; kill speed is a card under it."""
    pg, errors = _open(browser, site, "home", 1280)
    try:
        pg.wait_for_selector(".ovkill dl.kpis", timeout=60000)
        assert pg.locator(".ovbanner .session h2").inner_text().startswith("Next session")
        assert 1 <= pg.locator(".ovbanner .smoves > li").count() <= 3
        assert pg.locator(".ovkill h2").inner_text() == "Kill speed"
        assert not errors, errors
    finally:
        pg.close()


MIX = {"n": 120, "level_gap": 1.4, "below": 0.1, "at": 0.6, "above": 0.3, "pull_creatures": 1.35, "multi_pull": 0.22,
       "elite": 0.05, "grouped": 0.1, "hp_start_pct": 91.0, "gap_before_s": 14.0, "pet": None,
       "power": [{"type": "mana", "fights": 120, "start_pct": 72.0}], "finishers_per_fight": None,
       "points_per_finisher": None}


def fights_answer(lf: dict | None) -> dict:
    """The server's Fights answer with the fights' mix (wowstats.fightmix)
    and the newest build's like-for-like comparison, as killspeed.answer
    passes them through."""
    newest = {"build": "4/0/31", "spec": "Shadow", "from": "2026-11-29T10:00:00Z", "until": None, "fights": 99,
              "kills": 110, "s_per_kill": 18.5, "dps": 130.0, "sources": ["foreverdb"]}
    # With a comparison, a build before it; without, the one build alone.
    before = {"build": "3/0/31", "spec": "Shadow", "from": "2026-11-28T10:00:00Z", "until": "2026-11-29T10:00:00Z",
              "fights": 106, "kills": 120, "s_per_kill": 16.5, "dps": 131.0, "sources": ["foreverdb"]}
    builds = [before, {**newest, "like_for_like": lf}] if lf else [newest]
    return {"char": D.CHAR, "basis": "combatlog", "since": "2026-11-28T10:00:00Z", "until": "2026-11-30T10:00:00Z",
            "fights": 120, "kills": 140, "s_per_kill": 17.4, "dps": 133.2, "multi_share": 0.21, "do": None,
            "by_level": [], "by_pull": [], "by_mob": [], "openers": [], "builds": builds, "min_fights": 10,
            "gap": 0.1, "coverage": {"state": "complete"}, "mix": MIX}


@pytest.mark.parametrize("lf", [
    # The owner's third build against his second (fight agent, 2026-11-30).
    {"index": 1.04, "s_per_kill": [16.1, 16.8], "dps_index": 0.99, "dps": [131.0, 129.7], "fights_used": [89, 89],
     "fights": [106, 99], "coverage": [0.84, 0.9], "cells": 12, "why": None, "word": "slower", "dps_word": "flat",
     "strict": {"n": [20, 18], "pet": False, "s_per_kill": [15.0, 15.4]}},
    {"index": None, "dps_index": None, "word": None, "dps_word": None, "fights_used": [3, 2], "fights": [10, 9],
     "why": "too few like fights before"},
    None], ids=["index", "no-index", "no-comparison"])
def test_kill_speed_leads_with_all_fights_and_says_the_mix(site, browser, lf):
    """Owner, 2026-11-30: no kill speed without its level gap and pull mix;
    "keep also all the fights": the all-fights speed leads, the
    like-for-like index beside it where a build before compares. The same
    on the Overview's tile."""
    pg = browser.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    body = json.dumps(fights_answer(lf))
    pg.route("**/api/fights*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    try:
        pg.goto(f"{site.base}/?char={D.CHAR}", wait_until="domcontentloaded")
        settled(pg, timeout=60, folds=True)
        tile = pg.locator(".ovkill").inner_text()
        pg.click("#tab-leveling")
        settled(pg, timeout=60, folds=True)
        box = pg.locator("#fights")
        figs, labels = _kpis(box)
        assert labels == ["a kill", "levels, mobs against you", "mobs a pull"]
        assert figs == ["17.4 s", "+1.4", "1.4"]  # mobs a pull to one decimal
        assert "22% of pulls 2 or more" in box.locator("dl.kpis").first.inner_text()
        assert "30% above you" in box.locator(".mixstrip .seg").get_attribute("aria-label")
        assert "17.4 s" in tile and "+1.4" in tile and "1.4" in tile
        rows = box.locator("ol.blist").inner_text() if lf else ""
        if lf and lf["index"] is not None:
            # The indexes with the server's words, on Fights and on the tile.
            assert "0.99× damage, flat" in rows and "1.04× time a kill, slower" in rows
            assert "89 of 99 like fights (before: 89 of 106)" in rows
            assert "1.04× time a kill, slower; 0.99× damage, flat" in tile
        elif lf:
            # No index: the server's why, never a number.
            assert "Can’t tell yet" in rows and "too few like fights before" in rows
            assert "can’t tell yet" in tile and "Too few like fights before." in tile  # the server's why as a sentence
        else:
            assert "One talent build so far: nothing to compare yet." in box.inner_text()
            assert "One talent build so far" in tile
        # Behind Details: the mix in full, the resource by its own name.
        details = box.locator("details.more").first
        assert not details.evaluate("d => d.open")
        text = details.text_content()
        assert "Your health at the pull" in text and "Mana" in text
        assert not errors, errors
    finally:
        pg.close()


@pytest.mark.parametrize("third", [True, False], ids=["newest-under-the-minimum", "newest-with-an-index"])
@pytest.mark.parametrize("width", [1280, 390])
def test_fights_with_their_context_say_what_the_server_answered(site, browser, width, third):
    """The docs demo's fights predate the fight context: here /api/fights is
    the server's own answer over fights that carry it (tests/fightpage.py),
    and the page says its numbers: the all-fights speed and the mix closed,
    the newest build's damage index in the sentence with its word, each
    build's indexes and coverage behind Details, a null index as its reason;
    the chain pulls' line.
    The same on the Overview's tile."""
    from tests import fightpage

    a = {**fightpage.answer(third), "char": D.CHAR}  # the page's character
    mx, builds = a["mix"], a["builds"]
    newest = builds[-1]["like_for_like"]
    pg = browser.new_page(viewport={"width": width, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    body = json.dumps(a)
    pg.route("**/api/fights*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    try:
        pg.goto(f"{site.base}/?char={D.CHAR}", wait_until="domcontentloaded")
        settled(pg, timeout=60, folds=True)
        tile = pg.locator(".ovkill").inner_text()
        pg.click("#tab-leveling")
        settled(pg, timeout=60, folds=True)
        box = pg.locator("#fights")
        figs, labels = _kpis(box)
        speed = f"{a['s_per_kill']:.1f} s"
        assert figs[0] == speed and speed in tile
        assert box.locator("dl.kpis .knote").first.inner_text().startswith(f"over {a['fights']} fights since ")
        gap = round(mx["level_gap"], 1) + 0.0  # no "-0.0"
        assert figs[1] == f"{'+' if gap > 0 else ''}{gap:.1f}"
        assert f"{round(mx['above'] * 100)}% above you" in box.locator(".mixstrip .seg").get_attribute("aria-label")
        assert figs[2] == f"{mx['pull_creatures']:.1f}"
        assert f"{round(mx['multi_pull'] * 100)}% of pulls 2 or more" in box.locator("dl.kpis").first.inner_text()
        # Chain pulls: the server's values as key figures, behind Details with the breakdowns.
        chains = box.locator(".fgrid dl.kpis").text_content()
        n = mx["ready_stops"]
        assert f"{round(mx['in_chain'] * 100)}%" in chains and f"{mx['chain_fights']:.1f} fights a chain" in chains
        assert n and "stops while ready to pull" in chains and str(n) in chains
        # Mob level: the server's observation, whole, never a line to do.
        assert a["mob_level"], "the fixture has mobs 3 levels above on both builds"
        assert box.locator(".obsline").filter(has_text=a["mob_level"]["said"]).count() == 1
        assert box.locator(".doline").count() == 0
        if newest["dps_index"] is not None:
            assert f"{newest['dps_index']:.2f}× damage, {newest['dps_word']}" in tile
        else:
            assert "can’t tell yet" in tile and newest["why"][1:] in tile  # capitalised as a sentence
        details = box.locator("details.more").first
        assert not details.evaluate("d => d.open")
        text = details.text_content()
        assert "Mana" in text and f"{round(mx['hp_start_pct'])}%" in text
        assert f"With a long cooldown{round(mx['long_cooldown'] * 100)}%" in text
        rows = box.locator("ol.blist").inner_text()
        for b in builds[1:]:
            lf = b["like_for_like"]
            if lf["index"] is None:
                assert lf["why"] in rows  # a null index says why
            else:
                assert f"{lf['index']:.2f}× time a kill, {lf['word']}" in rows  # the server's word
                assert f"{lf['dps_index']:.2f}× damage, {lf['dps_word']}" in rows
                used, n = lf["fights_used"], lf["fights"]
                assert f"{used[1]} of {n[1]} like fights (before: {used[0]} of {n[0]})" in rows
        assert not errors, errors
    finally:
        pg.close()
