"""The Character tab's gear advice and comparison in a real browser, on
Testpriest's answer (gear-priest.json.gz, tests/derived.py, the full view's
answer on a synthetic sheet, tools/fixtures/generate.py): the display rule
(at most 3 candidates in view per slot), the comparison on a slot click, the
real gate of a crafted item, and Wowhead plus ForeverDB.net's credit as
the only outside links, never loaded.

Same setup as tests/test_browser.py (needs the `browser` group)."""

import io
import os
import re
import threading
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests.test_browser import Catalog, settled, unfold, wait_count  # noqa: E402
from tests.test_public_view import CHAR, PoisonStore  # noqa: E402
from wow_forever_coach import itemcard, links, publish, static, ui  # noqa: E402
from wow_forever_coach.plan import facts  # noqa: E402

WOWHEAD = re.compile("^" + re.escape(links.WOWHEAD_BASE) + r"/(item|quest|npc|spell|zone|object)=\d+$")
FOREVERDB = "https://foreverdb.net/"  # its credit link, as the browser resolves it
CODEX = "https://github.com/fitzforge/polestar"  # Polestar's Codex, linked where a drop's basis names it


def answer(name: str) -> dict:
    from tests.derived import load  # built at test time (tests/derived.py)

    return {**load(name), "char": CHAR}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("advice")
    mp = pytest.MonkeyPatch()
    mp.setattr(ui, "Store", lambda *a, **k: PoisonStore())
    # The Dungeons panel reads the planner's inputs from a store of its own
    # (facts.store_for), which would ask vl.invalid. The full run passed only
    # because tests/mcp/test_helppage.py had made this patch first and its
    # answer was still cached.
    mp.setattr(facts, "store_for", lambda env, like=None: like)
    mp.setattr(itemcard, "shared", lambda: Catalog())
    mp.setenv("WOW_ITEMS", "off")
    gear = answer("gear-priest.json.gz")
    mp.setattr(ui.App, "gear", lambda self, name, spec, mode=None, pvp=None: gear)
    env = {"VL_URL": "http://vl.invalid", "MODEL3D": "off", "PUBLISH_DIR": str(tmp / "site"),
           "ZOGZOG_KEY_FILE": str(tmp / "zogzog.key"), "MODEL3D_CACHE_DIR": str(tmp / "cache")}
    out = io.StringIO()
    with redirect_stdout(out):
        publish.publish(env)
    key = Path(env["ZOGZOG_KEY_FILE"]).read_text().strip()  # never printed
    s = static.Site({"SITE_DIR": str(tmp / "site"), "ZOGZOG_PATH": "/zogzog/", "BIND": "127.0.0.1", "PORT": "0"})
    srv = static.Server(("127.0.0.1", 0), static.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://wow.localhost:{srv.server_address[1]}/zogzog/?char={CHAR}#{key}", gear
    srv.shutdown()
    mp.undo()


@pytest.fixture(scope="module")
def pw(site):
    with sync_api.sync_playwright() as p:
        yield p


def open_page(pw, engine, url, width):
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # browsers not installed
        pytest.skip(f"no {engine}: {e}")
    pg = b.new_page(viewport={"width": width, "height": 1000})
    seen = []
    pg.on("request", lambda r: seen.append(r.url))
    pg.goto(url)
    pg.locator(".tabs button", has_text="Character").first.click()
    wait_count(pg, "#advice .cand")
    settled(pg, 60)  # every answer in, every fold open
    return b, pg, seen


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1920, 390])
def test_at_most_three_candidates_in_view_per_slot(site, pw, engine, width):
    url, gear = site
    b, pg, _ = open_page(pw, engine, url, width)
    slot_picks = [u for sl in gear["slots"] for u in (sl["best"], sl["next"]) if u]
    expected = {f"{u['slot']}-{u['item_id']}" for u in [*gear["upgrades"], *slot_picks]}
    try:
        pg.click("#cat-upgrades")
        for view in ("By where you get it", "By slot"):
            pg.locator("#advice .order button", has_text=view).click()
            wait_count(pg, "#advice .cand")
            slots = pg.locator("#advice .cand:visible").evaluate_all("els => els.map(e => e.dataset.slot)")
            counts = {s: slots.count(s) for s in set(slots)}
            assert counts and max(counts.values()) <= 3, (view, counts)
            per_list = pg.locator("#advice ul.cands").evaluate_all(
                "els => els.filter(e => e.checkVisibility()).map(e => e.querySelectorAll(':scope > .cand').length)")
            assert max(per_list, default=0) <= 3, (view, per_list)
            names = pg.locator("#advice .cand:visible .itm .iname").all_inner_texts()
            assert len(names) == len(set(names)), f"{view}: an item shown twice: {names}"
            cut = pg.locator("#advice .cand:visible .itm .iname").evaluate_all(
                "els => els.filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)")
            assert not cut, f"{view} at {width}: names cut short: {cut}"
            # Every candidate appears once, either in view or in a fold.
            rows = pg.locator("#advice .cand").evaluate_all("els => els.map(e => e.dataset.up)")
            assert sorted(rows) == sorted(expected), view
            if view == "By slot" and width > 640:
                # A table, not a grid a row (.cand's list style once made it
                # one: every cell its own line, the columns adrift).
                shown = pg.locator("#advice .byslot tr.cand").evaluate_all(
                    "els => els.map(e => getComputedStyle(e).display)")
                assert shown and set(shown) == {"table-row"}, shown
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1920, 390])
def test_slot_click_opens_the_comparison(site, pw, engine, width):
    url, gear = site
    b, pg, _ = open_page(pw, engine, url, width)
    try:
        worn = set(pg.locator("#gear .slot:has(button.itm)").evaluate_all("els => els.map(e => +e.dataset.slot)"))
        slot = next(s for s in gear["slots"] if s["best"] and s["slot"] in worn)
        pg.click("#cat-equipment")
        pg.locator(f'#gear .slot[data-slot="{slot["slot"]}"] button.itm').first.click()
        wait_count(pg, ".cmp", 1)
        cmp = pg.locator(".cmp")
        text = cmp.inner_text()
        assert "You wear" in text and "Best replacement" in text and "Where to get it" in text
        # No arithmetic or scoring provenance: neither "new − x worn" nor
        # Polestar's score, weights or route (none of its scoring is read,
        # wow_forever_coach/gear). Polestar's Codex as a drop's source is credit
        # (its link, test_character_tab_links_item_pages_and_sources), not that.
        assert not re.search(r"Polestar\W*s? (?:score|weights?|route)|new − [\d.]+ worn", text), \
            "the score's arithmetic is not shown"
        # The slot's BiS share from what's worn to the item, or the points without a BiS.
        assert re.match(r"^(empty|\d+%) → \d+% on your [a-z ]+$|^[A-Za-z ]+, [+−][\d.]+ points$",
                        cmp.locator(".cmphead .gainbig").inner_text().strip())
        assert cmp.locator(".cmpstats tbody tr").count() >= 1
        assert pg.locator("#wowtip:visible").count() == 0, "the comparison, not the tooltip"
        best = cmp.locator(".cmpside").nth(1).locator(".iname").first.inner_text()
        cmp.locator(".cmpclose").click()
        # Every slot: the best is never its own alternative (the doll's copy
        # and the list's copy are different objects).
        for sl in [s for s in gear["slots"] if s["best"]]:
            pg.locator(f'#gear .slot[data-slot="{sl["slot"]}"]').first.click()
            wait_count(pg, ".cmp", 1)
            best = pg.locator(".cmp .cmpside").nth(1).locator(".iname").first.inner_text()
            alts = pg.locator(".cmp .cmpalts button.linkish").all_inner_texts()
            assert best not in alts, f"{best} offered as its own alternative: {alts}"
        pg.locator(".cmp .cmpclose").click()
        wait_count(pg, ".cmp", 0)
        pg.click("#cat-equipment")
        pg.locator(f'#gear .slot[data-slot="{slot["slot"]}"] button.itm').first.click()
        wait_count(pg, ".cmp", 1)
        cmp.locator(".cmpclose").click()
        wait_count(pg, ".cmp", 0)
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_a_crafted_piece_shows_its_real_gate(site, pw, engine):
    url, gear = site
    slippers = next(u for u in gear["upgrades"] if u["name"] == "Black Slippers")
    sk = next(g for g in slippers["gates"] if g["kind"] == "skill")
    assert sk["need"] == 150
    b, pg, _ = open_page(pw, engine, url, 1920)
    try:
        pg.click("#cat-upgrades")
        pg.locator("#advice .order button", has_text="By where you get it").click()
        pg.evaluate("() => document.querySelectorAll('#advice details').forEach((d) => { d.open = true; })")
        row = pg.locator("#advice .cand", has_text=slippers["name"])
        assert row.count() == 1
        pill = row.locator(".pill:not(.effort)")
        assert pill.inner_text() == "Tailoring 150"
        # The skill the fixture seeds moves with the generated data (105, then 109
        # after the Polestar 0.4.2.1 regen): the title must agree with itself.
        m = re.search(rf"{sk['profession']} reaches {sk['need']} \(you have (\d+), (\d+) to go\)", pill.get_attribute("title"))
        assert m, pill.get_attribute("title")
        assert 0 < int(m[1]) < sk["need"] and int(m[1]) + int(m[2]) == sk["need"]
        handwraps = pg.locator("#advice .cand", has_text="Black Handwraps")
        # The Favor vendor sells pattern 254028, which requires Tailoring 165.
        assert handwraps.locator(".pill:not(.effort)").inner_text() == "Level 35 + Tailoring 165"
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_character_tab_links_item_pages_and_sources(site, pw, engine):
    url, gear = site
    b, pg, seen = open_page(pw, engine, url, 1920)
    try:
        pg.click("#cat-upgrades")
        pg.locator("#advice details.upmore summary").first.click()
        slot = next(s for s in gear["slots"] if s["best"])
        pg.click("#cat-equipment")
        pg.locator(f'#gear .slot[data-slot="{slot["slot"]}"]').first.click()
        wait_count(pg, ".cmp", 1)
        links = pg.locator("#gear a[href], #advice a[href], .cmp a[href]").evaluate_all(
            "els => els.map(a => [a.href, a.target, a.rel, a.getAttribute('referrerpolicy')])")
        assert links, "no outside link at all"
        method = gear["source"]["url"]
        assert method in {href for href, *_ in links}
        credits = [h for h, *_ in links if h == FOREVERDB]
        assert credits, "ForeverDB.net's data shows without its credit link"
        named = pg.locator(".cmp .basis, #advice .basis, #gear .basis").evaluate_all(
            "els => els.filter(e => e.textContent.includes(\"Polestar's Codex\")).length")
        codex = pg.locator(f'.basis a[href="{CODEX}"]').count()
        assert codex >= named, "Polestar's Codex named without its link"
        for href, target, rel, ref in links:
            assert WOWHEAD.match(href) or href in (FOREVERDB, CODEX, method), href
            assert target == "_blank" and set(rel.split()) == {"noopener", "noreferrer"} and ref == "no-referrer"
        kinds = {WOWHEAD.match(h).group(1) for h, *_ in links if WOWHEAD.match(h)}
        assert {"item", "quest", "npc"} <= kinds, kinds
        assert not [u for u in seen if "wowhead" in u or "foreverdb" in u], "Wowhead and ForeverDB are linked, never loaded"
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_each_upgrade_says_who_it_is_built_for(site, pw, engine, scheme):
    """Every upgrade row carries its fit line (wow_forever_coach/gearfit.py): Testpriest
    is Shadow at 32, so a healer's piece (Embalmed Shroud until the sam-dumont/wow-mcp#208
    regen; the fixture's first one now) reads as not made for his spec but
    fine while levelling (he still heals himself before Shadowform), and its
    comparison names the piece built for him instead. WOW_SHOTS=<dir> saves
    the list and the comparison."""
    url, gear = site
    off = next(u for u in gear["upgrades"] if u["fit"]["for_you"] == "spec" and u["fit"].get("alternative"))
    try:
        b = getattr(pw, engine).launch()
    except Exception as e:  # browsers not installed
        pytest.skip(f"no {engine}: {e}")
    try:
        pg = b.new_page(viewport={"width": 1280, "height": 1000}, color_scheme=scheme)
        pg.goto(url)
        pg.locator(".tabs button", has_text="Character").first.click()
        wait_count(pg, "#advice .cand")
        # The fit lines are the list's ("By where you get it"); the default view is by slot.
        pg.click("#cat-upgrades")
        pg.locator("#advice .order button", has_text="By where you get it").click()
        wait_count(pg, "#advice li.cand")
        # The first such piece can sit past the top rows, in the section's Details fold
        # (Gilded Slippers since caster weapons carry their spell power, 2026-12-01).
        pg.locator("#advice details.more, #advice details.upmore").evaluate_all("els => els.forEach(e => e.open = true)")
        rows = pg.locator("#advice li.cand")
        assert rows.count() and rows.count() == pg.locator("#advice li.cand .fit").count()
        shroud = pg.locator(f"#advice li.cand[data-up='{off['slot']}-{off['item_id']}']").first
        line = shroud.locator(".fit").inner_text()
        assert line.startswith("Not made for your spec. Fine while levelling"), line
        contested = bool(off["sources"]) and all(
            s.get("kind") == "drop" and (s.get("instance") or s.get("dungeon")) for s in off["sources"]
        )
        assert ("don't roll Need" in line) == contested, (line, off["sources"])
        assert pg.locator("#advice li.cand .fit.yes", has_text="Built for your spec").count() >= 10
        # Readable in both schemes: the label isn't the page's own colour.
        col = shroud.locator(".fitlabel").evaluate("e => getComputedStyle(e).color")
        bg = pg.evaluate("() => getComputedStyle(document.body).backgroundColor")
        assert col != bg
        shots = os.environ.get("WOW_SHOTS")
        if shots:
            shroud.scroll_into_view_if_needed()
            pg.screenshot(path=f"{shots}/fit-list-{engine}-{scheme}.png")
        shroud.locator(".candmain .itm").click()
        wait_count(pg, ".cmp", 1)
        alt = pg.locator(".cmp .fitalt").inner_text()
        assert alt.startswith("Built for your spec instead: ") and off["fit"]["alternative"]["name"] in alt, alt
        if shots:
            pg.locator(".cmp").screenshot(path=f"{shots}/fit-compare-{engine}-{scheme}.png")
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1920, 390])
def test_every_upgrade_row_says_how_hard_it_is(site, pw, engine, width):
    """The effort class (wow_forever_coach.gear EFFORT) next to the source on every
    upgrade row, in both views (owner, 2026-11-24: the 0.10.0 notes promised
    it; the page said it only under "Best possible"). Each pill reads the
    upgrade's own effort, and none pushes the row wider than the page."""
    url, gear = site
    want = {}
    for u in gear["upgrades"]:
        first = next(iter(u["sources"]), {})
        e = (first.get("plan") or {}).get("craft_effort") if first.get("kind") == "craft" else None
        effort = "Craft: " + ("easy", "some effort", "hard")[e] if e is not None else u["effort"]
        want[f"{u['slot']}-{u['item_id']}"] = effort
    b, pg, _ = open_page(pw, engine, url, width)
    try:
        pg.click("#cat-upgrades")
        for view in ("By where you get it", "By slot"):
            pg.locator("#advice .order button", has_text=view).click()
            wait_count(pg, "#advice .cand")
            pg.locator("#advice details.upmore").evaluate_all("els => els.forEach(e => e.open = true)")
            rows = pg.locator("#advice .cand").evaluate_all(
                "els => els.map(e => [e.dataset.up, (e.querySelector('.pill.effort') || {}).textContent || null])")
            assert rows, view
            missing = [up for up, eff in rows if eff is None]
            assert not missing, f"{view}: rows without an effort: {missing}"
            wrong = [(up, eff, want[up]) for up, eff in rows if up in want and eff != want[up]]
            assert not wrong, f"{view}: {wrong}"
        assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1"), width
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1280, 390])
def test_a_left_out_item_is_in_its_slot_detail_and_row_never_on_the_doll(site, pw, engine, width):
    """The better item a reach rule kept out of a slot's badge (gear.py
    left_out; owner 2026-12-01: fewer words): not on the doll, where the
    caption says the rule once; in the slot's own detail, the comparison or
    tooltip a tap opens, with its points, at both widths; and in the upgrade
    table's row for the slot, the item and its own reason."""
    url, gear = site
    los = {s["slot"]: s for s in gear["slots"] if s.get("left_out") and s.get("current")}
    assert los, "the fixture has no left-out item"
    b, pg, _ = open_page(pw, engine, url, width)
    try:
        pg.click("#cat-equipment")
        assert "Left out:" not in pg.locator("#gear .doll").inner_text()
        assert pg.locator("#gear .biscaption").inner_text() == gear["badges"]["caption"]
        for sl in los.values():
            assert pg.locator("#advice .byslot .leftout", has_text=sl["left_out"]["says"]).count() >= 1
        # The doll is the page's own sheet, the advice a separate answer: a slot both fill.
        filled = set(pg.locator("#gear .slot:not(.empty)").evaluate_all("els => els.map(e => +e.dataset.slot)"))
        on_doll = [(k, v) for k, v in los.items() if k in filled]
        if on_doll:  # the doll's slot: its comparison, or its tooltip when nothing better is in reach
            slot, sl = on_doll[0]
            pg.click("#cat-equipment")
            pg.locator(f"#gear .slot[data-slot='{slot}'] .itm").first.click()
            where = ".cmp .leftout" if sl.get("best") else "#wowtip"
        else:  # the fixture's doll wears none of them: the same comparison, from the slot's row
            slot, sl = next((k, v) for k, v in los.items() if v.get("pick"))
            pg.click("#cat-upgrades")
            pg.locator(f"#advice .byslot tr.cand[data-up^='{slot}-'] .best .itm").first.click()
            where = ".cmp .leftout"
        pg.locator(where, has_text=sl["left_out"]["detail"]).first.wait_for(state="visible", timeout=10000)
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1920, 390])
def test_the_doll_says_where_each_item_stands(site, pw, engine, width):
    """Each worn item with a BiS to measure against says BiS or its
    percent of BiS on its icon, at 390 px too; the upgrades say theirs in BiS
    terms, and By slot puts the slot furthest from BiS first (owner,
    2026-11-21)."""
    url, gear = site
    b, pg, _ = open_page(pw, engine, url, width)
    try:
        pg.click("#cat-equipment")
        want = {}
        for s in gear["slots"]:
            st = s.get("standing")
            if st and st.get("label") and s.get("current"):  # a negligible slot has no badge
                want[str(s["slot"])] = st["badge"]
        # The doll is the page's own sheet, the advice a separate answer: the
        # slots both fill.
        filled = set(pg.locator("#gear .slot:not(.empty)").evaluate_all("els => els.map(e => e.dataset.slot)"))
        want = {k: v for k, v in want.items() if k in filled}
        assert want, "the fixture has no standing to show"
        got = pg.locator("#gear .slot .ifr .ibis").evaluate_all(
            "els => els.filter(e => e.checkVisibility()).map(e => [e.closest('.slot').dataset.slot, e.textContent])")
        assert dict(got) == want
        # The badge's colour is the server's (gearbis.bis_tier: the addon's 97,
        # 85, 50), with its legend and words under the doll.
        tier = {k: st["tier"] or "" for k, st in ((str(s["slot"]), s["standing"]) for s in gear["slots"]) if k in want}
        got = pg.locator("#gear .slot .ifr .ibis").evaluate_all(
            "els => els.filter(e => e.checkVisibility()).map(e => [e.closest('.slot').dataset.slot,"
            " ([...e.classList].find(c => c.startsWith('t-')) || '').slice(2)])")
        assert dict(got) == tier
        assert pg.locator("#gear .bislegend .bischip").all_text_contents() == [x["label"] for x in gear["badges"]["legend"]]
        assert pg.locator("#gear .bislegend").is_visible()
        assert pg.locator("#gear .biscaption").inner_text() == gear["badges"]["caption"]
        # The upgrades carry the same badge on their icons, and their gain
        # as the slot's BiS share from what's worn to the item ("70% → 91%",
        # owner 2026-11-21), never "+21%" or "% of your gear".
        pg.click("#cat-upgrades")
        assert pg.locator("#advice .cand .itm .ifr .ibis:visible").count() > 0
        assert "of your gear" not in pg.locator("#advice").inner_text()
        gains = pg.locator("#advice .cand:has(.ifr .ibis) .candmeta .gain").all_text_contents()
        assert gains and all(re.match(r"^(empty|\d+%) → \d+% on your [a-z ]+$", t.strip()) for t in gains), gains
        pg.locator("#advice .order button", has_text="By slot").click()
        # The worn item's share is the "from"; the "to" is the badge.
        rows = pg.locator("#advice .byslot tbody tr.cand").evaluate_all(
            "els => els.map(e => { const b = e.querySelector('.best .ibis'); const g = e.querySelector('td.gain');"
            " if (!b) return null; const pct = b.textContent === 'BiS' ? 100 : parseInt(b.textContent, 10);"
            " const m = g.textContent.trim().match(/^(empty|(\\d+)%) → (\\d+)% on your [a-z ]+$/);"
            " return m ? [m[1] === 'empty' ? 0 : +m[2], +m[3] === pct] : [null, g.textContent]; })")
        assert all(r is None or r[1] is True for r in rows), rows
        rows = [r and r[0] for r in rows]
        ranked = [r for r in rows if r is not None]
        assert ranked and ranked == sorted(ranked)
        assert rows[: len(ranked)] == ranked  # the ones with no BiS after
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("width", [1920, 390])
def test_weights_copy_for_forever_leveling_bis(site, pw, engine, width):
    """The two copy buttons through the /zogzog/ redactor: each puts its
    string in the box (the clipboard may be refused headless), with where
    to paste it and the scoring credit; nothing wider than the page."""
    url, gear = site
    b, pg, _ = open_page(pw, engine, url, width)
    try:
        pg.click("#cat-upgrades")
        box = pg.locator("#advice .wexport")
        assert "Weights from wow-forever-coach" in box.inner_text() and "/bis" in box.inner_text()
        for label, key in (("Copy as Pawn scale", "pawn"), ("Copy for Forever Leveling BiS", "flb")):
            box.locator("button", has_text=label).click()
            assert box.locator("textarea").input_value() == gear["export"][key]
        assert box.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
    finally:
        b.close()


def test_published_and_owner_show_the_same_acquisition_at_phone_width(tmp_path, monkeypatch, pw):
    from datetime import date, timedelta

    from tests.conftest import Running
    from wow_forever_coach import insights
    from wow_forever_coach.gear import advice as gearadvice
    from wow_forever_coach.gear import refdata as gearrefdata

    day = date.today().isoformat()
    old_day = (date.today() - timedelta(days=2)).isoformat()
    sheet = {"class": "PRIEST", "race": "Human", "faction": "Alliance",
             "professions": [{"name": "Enchanting", "rank": 160}],
             "recipes": [{"profession": "Enchanting", "known": []}]}
    market = {"items": {1980: {"price_copper": 245500, "seen_day": day, "seen_days_ago": 0}},
              "money_copper": 300000, "mount": {"level": 40, "left_copper": 700000},
              "latest": {249144: {"price_copper": 17000, "days_ago": 2, "seen_day": old_day}}}
    a = gearadvice.advise(gearrefdata.reference(), sheet, level=46, spec="shadow", every=True, market=market)
    # Four actual candidate records from the level-46 report; two have only hard drops.
    a.update(available=True, char=CHAR, upgrades=[u for u in a.pop("upgrades_all")
                                                   if u["item_id"] in (1980, 249144, 2549, 1713)])
    moves = insights.next_moves(46, a, {}, {}, {}, [], {})["moves"]
    assert [m["item_id"] for m in moves] == [1980]
    monkeypatch.setattr(ui, "Store", lambda *args, **kwargs: PoisonStore())
    monkeypatch.setattr(facts, "store_for", lambda env, like=None: like)
    monkeypatch.setattr(itemcard, "shared", lambda: Catalog())
    monkeypatch.setenv("WOW_ITEMS", "off")
    monkeypatch.setattr(ui.App, "gear", lambda self, name, spec=None, mode=None, pvp=None: a)
    overview = ui.App.overview
    monkeypatch.setattr(ui.App, "overview", lambda self, name: {**overview(self, name), "moves": moves})
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", "VL_URL": "http://vl.invalid", "MODEL3D": "off",
           "PUBLISH_DIR": str(tmp_path / "site"), "ZOGZOG_KEY_FILE": str(tmp_path / "friends.key"),
           "MODEL3D_CACHE_DIR": str(tmp_path / "cache")}
    with redirect_stdout(io.StringIO()):
        publish.publish(env)
    owner = Running(ui.App(env))
    key = Path(env["ZOGZOG_KEY_FILE"]).read_text().strip()
    site = static.Site({"SITE_DIR": env["PUBLISH_DIR"], "ZOGZOG_PATH": "/zogzog/", "BIND": "127.0.0.1", "PORT": "0"})
    friends = static.Server(("127.0.0.1", 0), static.make_handler(site))
    threading.Thread(target=friends.serve_forever, daemon=True).start()
    try:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip(f"no Chromium: {exc}")
        try:
            for url in (owner.base + f"/?char={CHAR}",
                        f"http://wow.localhost:{friends.server_address[1]}/zogzog/?char={CHAR}#{key}"):
                pg = browser.new_page(viewport={"width": 390, "height": 844})
                pg.goto(url)
                pg.click("#tab-session")
                move = pg.locator("#session .k-upgrade", has_text="Underworld Band").first
                move.wait_for()
                assert "24g 55s" in move.inner_text() and day in move.inner_text()
                pg.locator(".tabs button", has_text="Character").first.click()
                pg.click("#cat-upgrades")
                wait_count(pg, "#advice .cand")
                pg.locator("#advice .order button", has_text="By where you get it").click()
                pg.locator("#advice details.upmore").evaluate_all("els => els.forEach(el => el.open = true)")
                unfold(pg)
                band = pg.locator("#advice .cand", has_text="Underworld Band").first
                assert "Auction House" in band.inner_text() and day in band.inner_text()
                card = pg.locator('#advice .cand[data-up="18-249144"] .craftplan').first
                assert "Missing Formula" in card.inner_text() and "Priced part" in card.inner_text()
                assert "No current listing" in card.inner_text() and "Boulderfist Magus" in card.inner_text()
                details = card.locator("details")
                assert not details.get_attribute("open")
                details.locator("summary").click()
                assert "Riding at level" in details.inner_text() and "×" in details.inner_text()
                # Repaint the same saved answer two days later. The fallback source replaces the AH offer.
                pg.clock.set_fixed_time(f"{(date.today() + timedelta(days=2)).isoformat()}T12:00:00Z")
                pg.locator("#advice .order button", has_text="By slot").click()
                pg.locator("#advice .order button", has_text="By where you get it").click()
                pg.locator("#advice details.upmore").evaluate_all("els => els.forEach(el => el.open = true)")
                unfold(pg)
                band = pg.locator('#advice .cand[data-up$="-1980"]').first
                assert "To acquire" in band.inner_text()
                assert day not in band.inner_text()
                assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                pg.close()
        finally:
            browser.close()
    finally:
        friends.shutdown()
        friends.server_close()
        owner.close()
