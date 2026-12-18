"""The live full view's Dungeons panel in a real browser (Chromium and
WebKit) on the demo character (tests/degraded.py's VictoriaLogs stand-in,
Battle.net's talents in vm-wow), after the rc.6 live check (owner,
2026-11-21): its drops and quest rewards say the Session tab's item line,
"59% → 100% on your wrist", starting from the doll's badge, with no slot
chip and no points.

Needs the `browser` group."""

from __future__ import annotations

import re
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests import degraded as D  # noqa: E402
from tests.test_bis_one_number import _talents  # noqa: E402
from tests.test_browser import show, unfold  # noqa: E402
from tests.test_demo_complete_browser import doll_badges  # noqa: E402
from wow_forever_coach import ui  # noqa: E402
from wow_forever_coach.plan import planner  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("WOW_ITEMS", "off")
    vl = D.VL(D.rows_for("full"), metrics=_talents())
    tmp = tmp_path_factory.mktemp("livefix")
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": vl.url, "VM_URL": vl.url,
           "MODEL3D": "off", "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp), "ANALYSIS_STATE_DIR": str(tmp / "a"),
           "WOW_ITEMS": "off", "MODEL3D_CACHE_DIR": str(tmp / "c")}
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


def open_moves(pg):
    """Additional session suggestions, including optional dungeons, start folded."""
    show(pg, "session")
    pg.locator("#session details.ovmore > summary").click()


def open_page(pw, engine, url, width):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # noqa: BLE001 - that browser isn't installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 900})
    errors = []
    # WebKit reports a ResizeObserver that resized again within a frame as
    # an error (tests/test_browser.py): not one of the page's.
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    pg.goto(url)
    return b, pg, errors


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
def test_dungeon_item_lines_match_the_session(site, pw, engine, width):
    url = site
    b, pg, errors = open_page(pw, engine, url, width)
    try:
        open_moves(pg)
        pg.wait_for_selector("#session .move.k-dungeon", timeout=30000)
        # The Session tab's dungeon card says the line the panel says.
        # A card that names an item says the line; one that only counts its
        # drop upgrades ("+ 1 drop upgrade (33% a run)") has none to say.
        cards = pg.locator("#session .move.k-dungeon").filter(has=pg.locator(".itm .ifr .ibis"))
        assert cards.count(), "no dungeon card shows an item"
        card = cards.first.text_content()
        assert re.search(r"(empty|\d+%) → \d+% on your ", card), card
        show(pg, "overview")  # the doll is the Character tab's, asked for when the tab opens
        pg.wait_for_selector("#gear .slot .ifr .ibis", state="attached", timeout=30000)
        doll = doll_badges(pg)
        show(pg, category="dungeons")
        pg.wait_for_selector(".dg .dgdrop.missing .dgmeta .gain", timeout=30000)
        lines = pg.eval_on_selector_all(".dg .dgdrop.missing:has(.ifr .ibis) .dgmeta .gain",
                                        "els => els.map(e => e.textContent)")
        assert len(lines) >= 5, lines
        for text in lines:
            m = re.match(r"^(empty|\d+%) → (\d+)% on your ([a-z ]+?)( at level \d+)?$", text)
            assert m, text
            assert m.group(1) in doll.get(m.group(3), {"empty"}), (text, doll.get(m.group(3)))
        assert not pg.locator(".dg .dgdrop:has(.dgmeta .gain) .pill").count(), "the slot is in the line, not a chip"
        trips = pg.eval_on_selector_all(".dg .dgfacts", "els => els.map(e => e.innerText)")
        assert trips and not any(re.search(r"[+−]\d+\.\d", t) for t in trips), trips
        over = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert over <= 1, f"{over}px sideways at {width}"
        assert not errors, errors
    finally:
        b.close()


def test_phone_shows_the_handins_wing_progress_and_a_drops_measured_rate(site, pw, demo_clock):
    browser, page, errors = open_page(pw, "chromium", site, 390)
    try:
        def inspect_handins(parent, total, n, pre, dq):
            summary = parent.get_by_text(total, exact=True)
            summary.click(timeout=30000)
            details = summary.locator("..")
            assert details.locator("li").count() == n
            assert pre in details.inner_text()
            assert dq in details.inner_text()
            assert details.locator("li a").count() == n
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

        show(page, category="dungeons")
        # Razorfen Downs, in the panel: whether the session also suggests it moves with the levelling weights
        # (the drops it would bring), its quests don't.
        rfd = page.locator(".dg").filter(has=page.get_by_role("heading", name="Razorfen Downs", exact=True))
        inspect_handins(rfd, "14 hand-ins this trip (47,160 XP)", 14,
                        "Prerequisites (9), 24,020 XP", "Dungeon quests (5), 23,140 XP")
        pickup = rfd.locator(".dgq").filter(has=page.get_by_role("link", name="A Host of Evil", exact=True))
        assert re.search(r"from .*Myriam Moonsinger", pickup.text_content())
        zf = page.locator(".dg").filter(has=page.get_by_role("heading", name="Zul'Farrak", exact=True))
        # Zul'Farrak's trip moves with Polestar's route (v0.5.0 changed the demo's quests there): its numbers
        # are read from the page and held to each other, the session's above stay typed.
        zsum = zf.locator("details.dgmore > summary").filter(has_text=re.compile(r"hand-ins? this trip")).first
        zsum.click(timeout=30000)
        m = re.fullmatch(r"(\d+) hand-ins this trip \(([\d,]+) XP\)", zsum.inner_text().strip())
        assert m, zsum.inner_text()
        n, xp = int(m[1]), int(m[2].replace(",", ""))
        body = zsum.locator("..").inner_text()
        groups = [(int(a), int(b.replace(",", ""))) for a, b in
                  re.findall(r"(?:Prerequisites|Dungeon quests) \((\d+)\), ([\d,]+) XP", body)]
        assert len(groups) == 2 and sum(a for a, _ in groups) == n == zsum.locator("..").locator("li a").count()
        assert sum(b for _, b in groups) >= xp > 0  # the rest is above the level cap
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        pickup = zf.locator(".dgq").filter(has=page.get_by_role("link", name="Tabetha's Task", exact=True))
        # Its givers (v0.5.0 adds Bink in Ironforge before Jennea Cannon): Jennea is one, Anastasia never.
        assert re.search(r"from .*Jennea Cannon", pickup.text_content())
        assert "Anastasia Hartwell" not in pickup.text_content()
        armory = page.locator(".dg").filter(has=page.get_by_role("heading", name="Scarlet Monastery: Armory"))
        assert "kill Herod" in armory.locator(".dgverdict").inner_text()
        assert "Down the Scarlet Path" in armory.locator(".dgnext").inner_text()
        show(page, "overview", category="upgrades")
        page.get_by_role("button", name="By where you get it").click()
        unfold(page)
        # A drop's line says ForeverDB's measured rate for its boss, read from the data (it moves with it). The
        # item is the first upgrade on the page with one: which upgrades show moves with the levelling weights
        # (the Bad Mojo Mask's two bosses are checked on the API, tests/test_item_line.py).
        from wow_forever_coach import itemdata

        sd = itemdata.sources_data()["items"]
        drop = None
        for up in page.locator("#advice .srcgroup .cand[data-up]").evaluate_all("els => els.map(e => e.dataset.up)"):
            srcs = (sd.get(up.split("-", 1)[1]) or {}).get("sources", [])
            boss = next((x for x in srcs if x.get("boss") and x.get("pct") is not None), None)
            if boss:
                drop = (up, boss)
                break
        assert drop, "no upgrade on the page drops from a boss with a measured rate"
        cand = page.locator(f"#advice .srcgroup .cand[data-up='{drop[0]}']").first
        cand.locator("xpath=ancestor::details").evaluate_all("els => els.forEach(e => e.open = true)")
        line = cand.locator(".srcline").inner_text()
        assert drop[1]["boss"] in line and f"{drop[1]['pct']}% over {drop[1]['kills']} kills" in line
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert not errors
    finally:
        browser.close()
