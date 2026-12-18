"""The talent changes on the character page in a real browser (Chromium and
WebKit, phone and desktop, light and dark): the live full view shows
"Talent changes" under the talent frame, each change with the points per
tree that moved, the talents gained or dropped, its source and when (to
the second, or between two saves); every source listed with its standing;
/zogzog/'s bundle has no Battle.net reading.

A Frost mage (the talent test tables, tests/test_talents.py) over the
poison store, its Battle.net readings faked at Store.talent_readings
(needs the `browser` group). TALENT_SHOTS=<dir> saves a screenshot per
engine and theme."""

import io
import os
import re
import threading
import time
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests.test_browser import Catalog, settled, wait_count  # noqa: E402
from tests.test_public_view import CHAR, PoisonStore  # noqa: E402
from tests.test_talents import MAGE_BNET, TABLES  # noqa: E402
from wow_forever_coach import itemcard, publish, static, talents, ui, views, wowsims  # noqa: E402
from wow_forever_coach.analysis import copies, pages  # noqa: E402
from wow_forever_coach.plan import facts  # noqa: E402

DAY = 86400
MODE = {"v": "history"}


def _t(days_ago: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days_ago * DAY))


def _r(days_ago, trees, ranks):
    return {"t": _t(days_ago), "trees": [{"tree": t, "points": p, "order": i} for i, (t, p) in enumerate(trees)],
            "ranks": {str(s): {"spell": s, "name": n, "rank": k} for s, n, k in ranks}}


# Fire first, a respec into Frost, then two levels.
READINGS = [
    _r(18, [("Arcane", 2), ("Fire", 3), ("Frost", 0)], [(11210, "Arcane Subtlety", 2), (11119, "Ignite", 3)]),
    _r(17, [("Arcane", 2), ("Fire", 3), ("Frost", 0)], [(11210, "Arcane Subtlety", 2), (11119, "Ignite", 3)]),
    _r(12, [("Arcane", 2), ("Fire", 0), ("Frost", 5)], [(11210, "Arcane Subtlety", 2), (11070, None, 5)]),
    _r(9, [("Arcane", 2), ("Fire", 0), ("Frost", 6)], [(11210, "Arcane Subtlety", 2), (11070, None, 5),
                                                      (12472, None, 1)]),
    _r(4, [("Arcane", 2), ("Fire", 0), ("Frost", 8)], [(11210, "Arcane Subtlety", 2), (11070, None, 5),
                                                      (12472, None, 1), (16757, None, 2)]),
]


# Mode "late": Battle.net's profile running behind the game. Half a day after
# ForeverDB captured Fire 5 (mode "both"), it still reads Fire 3.
LATE = [_r(0.5, [("Arcane", 2), ("Fire", 3), ("Frost", 0)], [(11210, "Arcane Subtlety", 2), (11119, "Ignite", 3)])]

# The same story as WoWSims Exporter saves it (the addon's own string, its
# table data/wowsims-talents.json): Arcane Subtlety 2 and Ignite 3, the
# same again, a respec into Improved Frostbolt 5, then Precision 1 and
# Ice Shards 2.
SAVES = [(80, "0002-003"), (61, "0002-003"), (40, "0002--05"), (9, "0002--051"), (4, "0002--0512")]


class MageStore(PoisonStore):
    def character_talents(self, name):
        return MAGE_BNET

    def talent_readings(self, name, days=21, now=None):
        if MODE["v"] == "down":
            raise OSError("vm-wow down")
        return {"history": READINGS, "same": READINGS[3:4] * 2, "none": [], "late": LATE}[MODE["v"]]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("thist")
    mp = pytest.MonkeyPatch()
    mp.setattr(ui, "Store", lambda *a, **k: MageStore())
    mp.setattr(itemcard, "shared", lambda: Catalog())
    mp.setattr(facts, "store_for", lambda env, like=None: like)
    mp.setenv("WOW_ITEMS", "off")
    c = talents.Catalog("http://wago.invalid", "wowf", None)
    c.data, c.checked = talents.catalog_from(lambda name: iter(TABLES.get(name, []))), time.time()
    mp.setattr(talents, "shared", lambda: c)  # conftest resets _shared before every test
    char = views.Views.char

    def mage(self, name):
        d = char(self, name)
        # The card's own chain (Views.talents_now): Battle.net's read, or, in mode "card", none of it
        # and the newest whole build an addon read.
        tal, spec = self.talents_now(name, "MAGE", None if MODE["v"] == "card" else MAGE_BNET)
        return {**d, "talents": tal, "spec": spec,
                "header": {**d["header"], "class": "MAGE", "race": "Gnome", "faction": "Alliance", "level": 30}}

    mp.setattr(views.Views, "char", mage)
    # WoWSims Exporter's saves (mode "addon", in the state history): months
    # of changes, and one talent it can't save. Otherwise no stored source.
    saves = [{"_time": _t(d), "feed": "wow-talents", "char": CHAR, "class": "MAGE", "talents": x, "level": "30",
              "source_id": f"talents:{CHAR}:{i}"} for i, (d, x) in enumerate(SAVES)]
    held = pages.asker(CHAR, copies.build(saves, CHAR))
    # Mode "both": ForeverDB also captured each build, then a respec into
    # Fire that WoWSims Exporter never saved (wow-foreverdb kind talents).
    fdb = [{**r, "feed": "wow-foreverdb", "kind": "talents", "source": "foreverdb", "_time": _t(d - 0.01),
            "source_id": f"foreverdb:talents:{CHAR}:{i}"} for i, (r, (d, _x)) in enumerate(zip(saves, SAVES, strict=True))]
    fdb.append({**fdb[-1], "talents": "0002-005", "_time": _t(1), "source_id": f"foreverdb:talents:{CHAR}:9"})
    both = pages.asker(CHAR, copies.build(saves + fdb, CHAR))
    mp.setattr(views.Views, "layer_ask",
               lambda self, char: {"addon": held, "card": held, "both": both, "late": both}.get(MODE["v"])
               or pages.asker(char, None))
    mp.setattr(views.Views, "layer_copy", lambda self, char: None)  # the history worked out per MODE
    mp.setattr(wowsims, "missing_from", lambda cat, cls, bnet: ["Arctic Reach"] if MODE["v"] == "addon" else [])
    env = {"VL_URL": "http://vl.invalid", "MODEL3D": "off", "PUBLISH_DIR": str(tmp / "site"),
           "ZOGZOG_KEY_FILE": str(tmp / "zogzog.key"), "MODEL3D_CACHE_DIR": str(tmp / "cache")}
    with redirect_stdout(io.StringIO()):
        publish.publish(env)
    key = Path(env["ZOGZOG_KEY_FILE"]).read_text().strip()  # never printed
    s = static.Site({"SITE_DIR": str(tmp / "site"), "ZOGZOG_PATH": "/zogzog/", "BIND": "127.0.0.1", "PORT": "0"})
    srv = static.Server(("127.0.0.1", 0), static.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = ui.App({"VIEW": "full", "BIND": "127.0.0.1"}, store=MageStore())
    app.port = 0
    live = ui.serve(app)
    threading.Thread(target=live.serve_forever, daemon=True).start()
    yield {"zogzog": f"http://wow.localhost:{srv.server_address[1]}/zogzog/?char={CHAR}#{key}",
           "public": f"http://wow.localhost:{srv.server_address[1]}/?char={CHAR}",
           "full": f"http://127.0.0.1:{live.server_address[1]}/?char={CHAR}", "bundle": tmp / "site", "app": app}
    srv.shutdown()
    live.shutdown()
    live.server_close()
    mp.undo()


@pytest.fixture(scope="module")
def late_public(site, tmp_path_factory):
    """The public page built while Battle.net was behind an addon's capture
    (mode "late"), under `site`'s stand-ins."""
    tmp = tmp_path_factory.mktemp("thistlate")
    env = {"VL_URL": "http://vl.invalid", "MODEL3D": "off", "PUBLISH_DIR": str(tmp / "site"),
           "ZOGZOG_KEY_FILE": str(tmp / "zogzog.key"), "MODEL3D_CACHE_DIR": str(tmp / "cache")}
    MODE["v"] = "late"
    try:
        with redirect_stdout(io.StringIO()):
            publish.publish(env)
    finally:
        MODE["v"] = "history"
    s = static.Site({"SITE_DIR": str(tmp / "site"), "ZOGZOG_PATH": "/zogzog/", "BIND": "127.0.0.1", "PORT": "0"})
    srv = static.Server(("127.0.0.1", 0), static.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://wow.localhost:{srv.server_address[1]}/?char={CHAR}"
    srv.shutdown()


@pytest.fixture(scope="module")
def pw(site):
    with sync_api.sync_playwright() as p:
        yield p


def open_page(pw, engine, url, width, scheme="dark"):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # browsers not installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 1000}, color_scheme=scheme)
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    pg.goto(url)
    pg.locator(".tabs button", has_text="Character").first.click()
    pg.click("#cat-talents")
    wait_count(pg, "#talents .tframe")
    settled(pg, 60)  # every answer in, every fold open
    return b, pg, errors


def no_side_scroll(pg):
    return pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_the_full_view_shows_three_weeks_of_changes(site, pw, engine, width, scheme):
    MODE["v"] = "history"
    b, pg, errors = open_page(pw, engine, site["full"], width, scheme)
    try:
        wait_count(pg, "#talents .tchanges li")
        box = pg.locator("#talents .thistory")
        assert box.locator("h3").inner_text() == "Talent changes"
        rows = box.locator(".tchanges li")
        assert rows.count() == 3  # two levels and the respec; the day without a change isn't one
        newest, _, respec = (rows.nth(i).inner_text() for i in range(3))
        assert "Frost 6 → 8" in newest and "Arctic Reach" in newest and "Gained" in newest
        assert "Fire 3 → 0" in respec and "Frost 0 → 5" in respec
        # When and who: between Battle.net's two daily reads around the respec.
        when = rows.nth(2).locator(".tchw").inner_text()
        assert when.startswith("between ") and when.endswith(", Battle.net"), when
        assert "Battle.net up to date" in box.locator(".tsources").inner_text()
        assert "Dropped" in respec and "Ignite" in respec and "Improved Frostbolt" in respec
        # Each talent links to its spell; the block sits between the frame and Legacy.
        assert box.locator("a").count() >= 4
        order = pg.evaluate("[...document.querySelectorAll('#talents > *')].map(e => e.className)")
        assert order.index("thistory") > order.index("tframe") and order.index("thistory") < order.index("legacy")
        # The card says who read the build it draws.
        assert pg.locator("#talents .tsource").inner_text().startswith("From Battle.net")
        assert no_side_scroll(pg) and not errors
        shots = os.environ.get("TALENT_SHOTS")
        if shots and width == 1280:
            box.scroll_into_view_if_needed()
            pg.locator("#talents").screenshot(path=str(Path(shots) / f"talent-history-{engine}-{scheme}.png"))
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_with_the_addon_every_change_and_what_it_cant_save(site, pw, engine, scheme):
    MODE["v"] = "addon"
    b, pg, errors = open_page(pw, engine, site["full"], 1280, scheme)
    try:
        wait_count(pg, "#talents .tchanges li")
        box = pg.locator("#talents .thistory")
        assert box.locator("h3").inner_text() == "Talent changes"
        # Its 3 changes; Battle.net's stand-in doesn't answer in this mode, and says so.
        rows = [box.locator(".tchanges li").nth(i).inner_text() for i in range(box.locator(".tchanges li").count())]
        mine = [r for r in rows if "WoWSims Exporter" in r]
        assert len(mine) == 3 and len(rows) == 3
        assert "Battle.net didn’t answer" in box.locator(".tsources").inner_text()
        assert "Frost 6 → 8" in mine[0] and "Ice Shards" in mine[0] and "Gained" in mine[0]
        assert "Fire 3 → 0" in mine[2] and "Dropped" in mine[2] and "Ignite" in mine[2] and "between" in mine[2]
        text = box.inner_text()
        assert "Not saved by WoWSims Exporter: Arctic Reach." in text and "Points per tree at every logout" not in text
        assert "WoWSims Exporter up to date" in box.locator(".tsources").inner_text()
        assert no_side_scroll(pg) and not errors
        shots = os.environ.get("TALENT_SHOTS")
        if shots:
            box.scroll_into_view_if_needed()
            pg.locator("#talents").screenshot(path=str(Path(shots) / f"talent-addon-{engine}-{scheme}.png"))
    finally:
        MODE["v"] = "history"
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_without_the_addon_the_one_step_to_every_change(site, pw, engine):
    MODE["v"] = "history"
    b, pg, errors = open_page(pw, engine, site["full"], 390)
    try:
        wait_count(pg, "#talents .tchanges li")
        hint = pg.locator("#talents .thistory .thint")
        assert hint.count() == 1
        assert hint.inner_text() == ("Points per tree at every logout: add ForeverDB. Log in once with each "
                                     "character, and untick Pass anonymous game facts to other ForeverDB players "
                                     "in its settings.")
        assert hint.locator("a").get_attribute("href") == "https://foreverdb.net"
        assert "WoWSims" not in hint.inner_text()  # read when there, never the step (owner, 2026-11-29)
        assert not errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize(("mode", "line"), [
    ("same", "No talent change in what the sources hold."),
    ("none", "No talent source has sent anything for this character yet"),
    ("down", "Battle.net didn’t answer"),
])
def test_every_missing_source_says_one_line(site, pw, engine, mode, line):
    MODE["v"] = mode
    b, pg, errors = open_page(pw, engine, site["full"], 390)
    try:
        wait_count(pg, "#talents .thistory p.empty")
        box = pg.locator("#talents .thistory")
        assert line in box.inner_text() and box.locator(".tchanges").count() == 0
        # Every source listed, the quiet ones saying so.
        assert "Polestar Recorder nothing from it yet" in box.locator(".tsources").inner_text()
        assert not errors
    finally:
        MODE["v"] = "history"
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_card_draws_an_addons_build_and_names_its_source(site, pw, engine):
    """No Battle.net read, and WoWSims Exporter saved the whole build: the
    card draws it (the next link of the chain, never "No talents yet") and
    says who read it and when."""
    MODE["v"] = "card"
    site["app"]._cache.clear()  # the character's answer is kept 45 s: the other tests' card is Battle.net's
    try:
        b, pg, errors = open_page(pw, engine, site["full"], 390)
        try:
            said = pg.locator("#talents .tsource").inner_text()
            assert said.startswith("From WoWSims Exporter, read ") and "No talents yet" not in pg.locator(
                "#talents").inner_text()
            assert pg.locator("#talents .tspecname").inner_text().startswith("Frost")
            assert pg.locator("#talents .tnode.learned").count() >= 3
            assert no_side_scroll(pg) and not errors
        finally:
            b.close()
    finally:
        MODE["v"] = "history"
        site["app"]._cache.clear()


def open_published(pw, engine, url, width):
    """A published page on its talents; the public one has no tabs."""
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # browsers not installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 1000})
    errors = []
    pg.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or errors.append(str(e)))
    return b, pg, errors


def to_talents(pg, url):
    pg.goto(url)
    tab = pg.locator(".tabs button", has_text="Character")
    pg.wait_for_selector("#talents, .tabs button", state="attached")
    if tab.count() and tab.first.is_visible():
        tab.first.click()
        pg.click("#cat-talents")
    settled(pg, 60)  # every answer in, every fold open


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("which", ["zogzog", "public"])
def test_the_published_pages_tell_the_changes_with_their_source(site, pw, engine, which):
    """The friends' page and the public page follow the full view's chain:
    the card names who read the build, and the changes are there with their
    source, Battle.net's readings among them (read from vm-wow when the page
    was built). The public page draws nothing more of them than that: no
    step for the player."""
    b, pg, errors = open_published(pw, engine, site[which], 1280)
    try:
        to_talents(pg, site[which])
        wait_count(pg, "#talents .tframe")
        # The public page names the source, never when it read.
        said = pg.locator("#talents .tsource").inner_text()
        assert said == "From Battle.net." if which == "public" else said.startswith("From Battle.net, read "), said
        if which == "public":
            assert "(last " not in pg.locator("#talents").inner_text()
        assert pg.locator("#talents .tsource").inner_text().startswith("From Battle.net")
        wait_count(pg, "#talents .tchanges li")
        box = pg.locator("#talents .thistory")
        rows = box.locator(".tchanges li")
        assert rows.count() == 3
        assert all(rows.nth(i).locator(".tchw").inner_text().endswith(", Battle.net") for i in range(3))
        assert "Battle.net up to date" in box.locator(".tsources").inner_text()
        # The friends' page says when to the minute; the public page the day only, no time of day
        # anywhere in the section: it would tell a visitor when the player played.
        clock = re.compile(r"\b\d{1,2}:\d{2}\b")
        if which == "public":
            assert not clock.search(pg.locator("#talents").inner_text()), pg.locator("#talents").inner_text()
            assert box.locator(".tsources .tshow").count() == 0  # a source is its name and state there
            # The newest change's own day, as the server dated it (UTC) whatever the browser's time
            # zone. WebKit on Linux writes "Thu, 26 Nov" where Chromium and macOS write "Thu 26 Nov".
            d = datetime.strptime(READINGS[-1]["t"][:10], "%Y-%m-%d")
            head = rows.nth(0).locator(".tchd").inner_text()
            assert re.match(rf"^{d:%a},? {d.day} {d:%b}\b", head), head
            assert rows.nth(0).locator(".tchw").inner_text() == "by this day, Battle.net"
        else:
            assert clock.search(rows.nth(0).locator(".tchw").inner_text())
        assert box.locator(".thint").count() == (0 if which == "public" else 1)  # the addon hint: the player's
        assert no_side_scroll(pg) and not errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("which", ["zogzog", "public"])
def test_a_page_nobody_rebuilt_drops_what_battlenet_read(site, pw, engine, which):
    """vm-wow keeps Battle.net's reads 23 days (Blizzard's cap is 30) and the
    publisher rebuilds every day. A published page still served 24 days
    after its build (a publisher that stopped) draws no Battle.net talents
    and none of its changes, and says the source is no longer current."""
    b, pg, errors = open_published(pw, engine, site[which], 390)
    try:
        pg.clock.set_fixed_time(datetime.now(UTC) + timedelta(days=24))
        to_talents(pg, site[which])
        wait_count(pg, "#talents .texpired")
        said = pg.locator("#talents .texpired").inner_text()
        assert said == "Battle.net’s read is no longer current: this page was built more than 23 days ago."
        assert pg.locator("#talents .tframe").count() == 0 and pg.locator("#talents .tsource").count() == 0
        assert pg.locator("#talents .tspecname").inner_text() == "not known yet"
        assert "Frost" not in pg.locator("#hero").inner_text()  # the title's spec was Battle.net's too
        wait_count(pg, "#talents .thistory .tsources")
        box = pg.locator("#talents .thistory")
        assert box.locator(".tchanges").count() == 0
        assert "Battle.net no longer current: this page was built more than 23 days ago" in box.locator(
            ".tsources").inner_text()
        assert no_side_scroll(pg) and not errors
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_two_builds_that_differ_are_both_shown(site, pw, engine):
    MODE["v"] = "both"
    b, pg, errors = open_page(pw, engine, site["full"], 390)
    try:
        wait_count(pg, "#talents .tchanges li")
        box = pg.locator("#talents .thistory")
        differ = box.locator(".tdiffer").inner_text()
        assert differ.startswith("The sources differ now: ") and "WoWSims Exporter" in differ and "ForeverDB" in differ
        assert "Fire" in differ and "ForeverDB" in box.locator(".tsources").inner_text()
        assert no_side_scroll(pg) and not errors
    finally:
        MODE["v"] = "history"
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_a_battlenet_read_behind_an_addons_capture_says_so(site, pw, engine):
    """Battle.net read Fire 3 after ForeverDB had captured Fire 5: its line
    says it is behind the game, and the two values are shown side by side
    under its own name."""
    MODE["v"] = "late"
    b, pg, errors = open_page(pw, engine, site["full"], 390)
    try:
        wait_count(pg, "#talents .thistory .tdiffer")
        box = pg.locator("#talents .thistory")
        assert "Battle.net behind the game: an addon had already saved a newer build when it was last read" in (
            box.locator(".tsources").inner_text())
        differ = box.locator(".tdiffer").inner_text()
        assert "Battle.net 3" in differ and "ForeverDB 5" in differ and "battlenet" not in differ
        assert no_side_scroll(pg) and not errors
    finally:
        MODE["v"] = "history"
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_public_page_says_battlenet_is_behind_without_a_reading_moment(late_public, pw, engine):
    """The public page draws Battle.net's state too. A source there is its
    name and its state: no "last read", no time, nothing that tells a
    visitor when the player played (tests/test_coverage_browser.py's rule,
    which a page with no source behind could not catch)."""
    b, pg, errors = open_published(pw, engine, late_public, 1280)
    try:
        to_talents(pg, late_public)
        wait_count(pg, "#talents .thistory .tsources")
        said = pg.locator("#talents .thistory .tsources").inner_text()
        assert "Battle.net behind the game: an addon holds a newer build" in said, said
        talents = pg.locator("#talents").inner_text()
        assert not re.search(r"\b\d{1,2}:\d{2}\b|\bago\b|last read|missed|Shows ", talents), talents
        assert no_side_scroll(pg) and not errors
    finally:
        b.close()
