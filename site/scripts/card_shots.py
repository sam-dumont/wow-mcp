"""Pictures of the cards a pull request changes, from the demo character's
full view (screenshots.py full_view: the demo's history over the browser
tests' VictoriaLogs stand-in): the news card, the professions card, the Favor gear plan, the
gold card with its ledger, an item's price history, and the public
page's card and Equipment from sheets sent without item levels (the
server fills them from the item tables). For the reviewer,
never committed: pages.yml uploads them as the `card-shots` artifact.

    uv run --extra render python site/scripts/card_shots.py OUT_DIR
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from playwright.sync_api import sync_playwright  # noqa: E402
from screenshots import full_view, section, settle, tab  # noqa: E402


def shots(page, out: Path, suffix: str) -> list[str]:
    done, failed = [], []

    def take(name: str, how) -> None:
        try:
            how(out / f"{name}{suffix}.png")
            done.append(name)
        except Exception:  # noqa: BLE001 - one card missing leaves the others
            failed.append(name)
            traceback.print_exc()

    def news(p: Path) -> None:
        # The Session tab's news card: the week's items, official statements since the newest digest included.
        tab(page, "Session")
        page.wait_for_selector("#news:not([hidden])", timeout=60000)
        more = page.locator("#news > .morebtn, #news .morebtn").first
        if more.count():
            more.click()  # the items past the first two
        section(page, "#news", p, 1400)

    take("news", news)
    tab(page, "Character")
    page.click("#cat-professions")
    page.wait_for_selector("#professions .profs, #professions .empty", timeout=60000)

    def professions(p: Path) -> None:
        fold = page.locator("#professions details.prof-detail").first
        if fold.count():
            fold.locator(":scope > summary").click()  # one profession opened: its crafts and the cost's parts
        section(page, "#panel-professions", p, 1400)

    take("professions", professions)
    page.click("#cat-economy")
    page.wait_for_selector("#economy-evidence h2", timeout=60000)

    def ledger(p: Path) -> None:
        page.wait_for_selector(".gledger svg", timeout=30000)
        pick = page.locator(".gledger .col.pickable").first
        if pick.count():
            pick.click()
            page.mouse.move(0, 0)  # the bar's tooltip off the picture
        section(page, "#economy-evidence", p, 1400)

    take("gold-ledger", ledger)

    def history(p: Path) -> None:
        page.locator("#prices details.ahbox > summary").first.click()
        # The item with the most scan days (each row's title says how many): a history worth a chart.
        rows = page.locator("#prices .ahlist li[title]")
        days = [int(t.split(" scan day")[0]) for t in rows.evaluate_all("(ls) => ls.map((l) => l.title)")]
        rows.nth(days.index(max(days))).locator(".phbtn").click()
        try:
            page.wait_for_selector(".phist svg", timeout=30000)
        finally:
            print("price history box:", page.locator(".phist").first.inner_text()[:300].replace("\n", " | "))
        section(page, ".phist", p)

    take("price-history", history)

    def search(p: Path) -> None:
        # The prices card's search, which covers every scanned item on the server, not the list's first 3,000.
        page.locator(".phist").evaluate_all("(els) => els.forEach((e) => e.remove())")
        box = page.locator("#prices details.ahbox")
        if not box.evaluate("(d) => d.open"):
            box.locator(":scope > summary").click()
        page.fill("#prices .psearch", "mooncloth")
        page.wait_for_timeout(1500)  # the 250 ms debounce and the search
        print("price search:", page.locator("#prices .ahlist").inner_text()[:300].replace("\n", " | "))
        section(page, "#prices", p, 900)

    take("price-search", search)
    print(f"card shots{suffix}: {', '.join(done) or 'none'}" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return failed


def without_item_levels(rows: list[dict]) -> list[dict]:
    """The demo's equipment sheets as a shipper that read no item level sends
    them (Polestar 0.5.0.2 chunked the file it read them from)."""
    def strip(r: dict) -> dict:
        if r.get("feed") != "wow-gear" or not r.get("items"):
            return r
        items = json.loads(r["items"]) if isinstance(r["items"], str) else r["items"]
        items = [{k: v for k, v in i.items() if k not in ("item_level", "req_level")} for i in items]
        return {**r, "items": json.dumps(items) if isinstance(r["items"], str) else items, "item_level": None}
    return [strip(r) for r in rows]


def public_equipment(browser, out: Path) -> list[str]:
    """The public page's card (item level) and its Equipment, light and dark."""
    failed = []
    with full_view(view="public", rows=without_item_levels) as url:
        for scheme in ("light", "dark"):
            suffix = "" if scheme == "light" else "-dark"
            page = browser.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
            page.on("pageerror", lambda e: print(f"page error: {e}"))
            try:
                page.goto(url)
                tab = page.locator(".tabs button", has_text="Character")
                if tab.count():
                    tab.first.click()
                page.wait_for_selector("#hero .facts", timeout=300000)
                page.locator(".slotitm").first.wait_for(state="visible", timeout=120000)
                settle(page)
                print("public card:", page.locator("#hero .facts").inner_text().replace("\n", " | "))
                section(page, "#hero", out / f"public-card{suffix}.png")
                section(page, "#gear", out / f"public-equipment{suffix}.png")
            except Exception:  # noqa: BLE001 - a missing picture fails no build
                failed.append(f"public{suffix}")
                traceback.print_exc()
            page.close()
    return failed


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with full_view(mcp=True) as url, sync_playwright() as p:
        # The whole set first: the page draws from a partial one, the price history is read after it.
        base = url.split("/?")[0]
        end = time.monotonic() + 900
        while "still being read" in urllib.request.urlopen(f"{base}/api/price-history?item=1").read().decode():
            if time.monotonic() > end:
                print("card shots: the price history was never read")
                break
            time.sleep(2)
        browser = p.chromium.launch(executable_path=os.environ.get("PW_CHROMIUM") or None)
        failed = []
        for scheme in ("light", "dark"):
            page = browser.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
            # A script error on the page is why a card is missing: said in the log, not hidden.
            page.on("pageerror", lambda e: print(f"page error: {e}"))
            page.on("console", lambda m: print(f"console {m.type}: {m.text}") if m.type == "error" else None)
            page.goto(url)
            # The page opens on Home, where #hero stays hidden (#ovtop draws the banner there): open the
            # Character tab first, then wait for the prebuilt set (built in the background) to draw it.
            tab(page, "Character")
            page.wait_for_selector("#hero", timeout=300000)
            settle(page)
            failed += shots(page, out, "" if scheme == "light" else "-dark")
            page.close()
        failed += public_equipment(browser, out)
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "card-shots")))
