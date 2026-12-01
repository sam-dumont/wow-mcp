"""The page's blocks, closed, in a real browser (owner, 2026-11-30: "the UI
is too busy ... impossible to really understand what is happening", and
"there's no mention of the kill speed or anything on the dashboard?").

The three block rules, on the docs demo (tests/degraded.py):
- closed, a block shows one sentence and at most three numbers, the rest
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


@pytest.fixture(scope="module", params=["full", "no-combatlog"])
def site(request, tmp_path_factory):
    r, vl, mp = _serve(tmp_path_factory.mktemp(request.param), D.rows_for(request.param))
    r.scenario = request.param
    yield r
    r.close()
    vl.close()
    mp.undo()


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
    for (const f of box.querySelectorAll('.figures')) {
      if (f.querySelectorAll('dd').length > 3) out.push(`${id}: more than three numbers`);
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
    if site.scenario != "full":
        pytest.skip("the rules are checked on the full demo")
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


def test_fights_say_the_servers_numbers_with_their_basis(site, browser):
    status, _, body = site.get(f"/api/fights?name={D.CHAR}")
    assert status == 200
    f = json.loads(body)
    pg, errors = _open(browser, site, "leveling", 1280)
    try:
        box = pg.locator("#fights")
        head = box.locator(".headline").inner_text()
        figs = box.locator(".figures dd").all_inner_texts()
        assert len(figs) <= 3
        if site.scenario == "full":
            assert f["basis"] == "combatlog"
            assert head.startswith(f"Kill speed over your {f['fights']:,} logged fights since ")
            assert figs[0] == f"{f['s_per_kill']:.1f} s" and figs[1] == f"{f['dps']:.1f}"
            assert box.locator(".figures dt").all_inner_texts() == ["a kill", "damage a second",
                                                                   "fights with 2+ attackers"]
        else:
            # No fight: the Recorder's seconds in combat, that basis said, and the do-line
            # turns the combat log on.
            assert f["basis"] == "recorder"
            assert "counted by Polestar Recorder" in head and "the combat log has no fight yet" in head
            assert figs[0] == f"{f['s_per_kill']:.1f} s"
            assert f["do"]["rule"] == "combatlog"
            assert box.locator(".doline").count() == 1
        # Every number above is the server's: nothing is worked out on the page.
        assert pg.locator("#fights details.srcs").count() == 1
        assert not errors, errors
    finally:
        pg.close()


def test_the_kill_speed_tile_takes_the_guide_tiles_place(site, browser):
    if site.scenario != "full":
        pytest.skip("one look is enough")
    pg, errors = _open(browser, site, "home", 1280)
    try:
        pg.wait_for_selector(".ovkill", timeout=60000)
        tiles = pg.locator(".ovbanner .tiles > div dt, .ovbanner dt").all_inner_texts()
        assert "Kill speed" in " ".join(tiles) and "Guide" not in tiles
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
    builds = [{"build": "4/0/31", "spec": "Shadow", "from": "2026-11-29T10:00:00Z", "until": None, "fights": 99,
               "kills": 110, "s_per_kill": 18.5, "dps": 130.0, "sources": ["foreverdb"],
               **({"like_for_like": lf} if lf else {})}]
    return {"char": D.CHAR, "basis": "combatlog", "since": "2026-11-28T10:00:00Z", "until": "2026-11-30T10:00:00Z",
            "fights": 120, "kills": 140, "s_per_kill": 17.4, "dps": 133.2, "multi_share": 0.21, "do": None,
            "by_level": [], "by_pull": [], "by_mob": [], "openers": [], "builds": builds, "min_fights": 10,
            "gap": 0.1, "coverage": {"state": "complete"}, "mix": MIX}


@pytest.mark.parametrize("lf", [
    # The owner's third build against his second (fight agent, 2026-11-30).
    {"index": 1.04, "s_per_kill": [16.1, 16.8], "dps_index": 0.99, "dps": [131.0, 129.7], "fights_used": [89, 89],
     "fights": [106, 99], "coverage": [0.84, 0.9], "cells": 12, "why": None,
     "strict": {"n": [20, 18], "pet": False, "s_per_kill": [15.0, 15.4]}},
    {"index": None, "dps_index": None, "fights_used": [3, 2], "fights": [10, 9], "why": "too few like fights before"},
    None], ids=["index", "no-index", "no-comparison"])
def test_kill_speed_leads_with_all_fights_and_says_the_mix(site, browser, lf):
    """Owner, 2026-11-30: no kill speed without its level gap and pull mix;
    "keep also all the fights": the all-fights speed leads, the
    like-for-like index beside it where a build before compares. The same
    on the Overview's tile."""
    if site.scenario != "full":
        pytest.skip("one store is enough: the answer is the test's")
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
        head = box.locator(".headline").inner_text()
        figs = box.locator(".figures dd").all_inner_texts()
        labels = box.locator(".figures dt").all_inner_texts()
        assert labels == ["a kill", "level gap, mobs against you", "mobs a pull"]
        assert figs[0] == "17.4 s"
        assert figs[1].startswith("+1.4") and "30% 3 or more levels above you" in figs[1]
        assert figs[2].startswith("1.35") and "22% of pulls 2 or more" in figs[2]
        assert head.startswith("17.4 s a kill over your 120 logged fights since ")
        assert "17.4 s a kill" in tile
        if lf and lf["index"] is not None:
            # The damage index in the sentence (your own output), with its plain word.
            assert head.endswith("; your damage on like fights is 0.99× the build before: flat.")
            assert "damage on like fights 0.99× the build before: flat" in tile
        else:
            assert "like fights" not in head and "like fights" not in tile
        # Behind Details: the mix in full, the resource by its own name, the build's index and coverage.
        details = box.locator("details.more").first
        assert not details.evaluate("d => d.open")
        text = details.text_content()
        assert "Health at the pull" in text and "Mana" in text
        if lf:
            assert (lf["why"] or "1.04×, slower") in text and (lf["why"] or "0.99×, flat") in text
            assert "89 of 99 (before: 89 of 106)" in text or lf["why"]
        assert not errors, errors
    finally:
        pg.close()


def _word(x, kind):
    if abs(x - 1) <= 0.03:
        return "flat"
    return ("more" if x > 1 else "less") if kind == "dps" else ("slower" if x > 1 else "faster")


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

    if site.scenario != "full":
        pytest.skip("one store is enough: the answer is the test's")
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
        head = box.locator(".headline").inner_text()
        figs = box.locator(".figures dd").all_inner_texts()
        speed = f"{a['s_per_kill']:.1f} s"
        assert head.startswith(f"{speed} a kill over your {a['fights']} logged fights since "), head
        assert figs[0] == speed and speed in tile
        gap = round(mx["level_gap"], 1) + 0.0  # no "-0.0"
        assert figs[1].startswith(f"{'+' if gap > 0 else ''}{gap:.1f}\n") and f"{round(mx['above'] * 100)}% 3 or more levels above you" in figs[1]
        assert figs[2].startswith(f"{mx['pull_creatures']:.2f}")
        assert f"{round(mx['multi_pull'] * 100)}% of pulls 2 or more" in figs[2]
        # Chain pulls: one line of the server's values, outside Details.
        chains = box.locator("p.chains").inner_text()
        n = mx["ready_stops"]
        assert chains.startswith(f"Chain pulls: {round(mx['in_chain'] * 100)}% of your fights came in a chain, "
                                 f"{mx['chain_fights']:.1f} fights a chain"), chains
        assert n and f"you stopped {n} time{'' if n == 1 else 's'} while ready to pull, {mx['ready_stop_s']}s in all" in chains
        if newest["dps_index"] is not None:
            said = f"{newest['dps_index']:.2f}× the build before: {_word(newest['dps_index'], 'dps')}"
            assert head.endswith(f"; your damage on like fights is {said}."), head
            assert f"damage on like fights {said}" in tile
        else:
            assert "like fights" not in head and "like fights" not in tile
        details = box.locator("details.more").first
        assert not details.evaluate("d => d.open")
        text = details.text_content()
        assert "Mana" in text and f"{round(mx['hp_start_pct'])}%" in text
        assert f"With a cooldown of a minute or more{round(mx['long_cooldown'] * 100)}%" in text
        for b in builds[1:]:
            lf = b["like_for_like"]
            if lf["index"] is None:
                assert lf["why"] in text  # a null index says why
            else:
                assert f"{lf['index']:.2f}×, {_word(lf['index'], 's')}" in text
                assert f"{lf['dps_index']:.2f}×, {_word(lf['dps_index'], 'dps')}" in text
                used, n = lf["fights_used"], lf["fights"]
                assert f"{used[1]} of {n[1]} (before: {used[0]} of {n[0]})" in text
        assert not errors, errors
    finally:
        pg.close()
