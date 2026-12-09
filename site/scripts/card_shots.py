"""Pictures of the cards a pull request changes, from the demo character's
full view (screenshots.py full_view: the demo's history over the browser
tests' VictoriaLogs stand-in): the professions card, the Favor gear plan, the
gold card with its ledger, and an item's price history. For the reviewer,
never committed: pages.yml uploads them as the `card-shots` artifact.

    uv run --extra render python site/scripts/card_shots.py OUT_DIR
"""

from __future__ import annotations

import os
import sys
import traceback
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

    page.click("#cat-professions")
    page.wait_for_selector("#professions .profs, #professions .empty", timeout=60000)
    take("professions", lambda p: section(page, "#panel-professions", p, 1400))
    page.click("#cat-economy")
    page.wait_for_selector("#economy-evidence h2", timeout=60000)

    def ledger(p: Path) -> None:
        page.wait_for_selector(".gledger svg", timeout=30000)
        pick = page.locator(".gledger .col.pickable").first
        if pick.count():
            pick.click()
        section(page, "#economy-evidence", p, 1400)

    take("gold-ledger", ledger)

    def history(p: Path) -> None:
        page.locator("#prices details.ahbox > summary").first.click()
        page.locator("#prices .phbtn").first.click()
        page.wait_for_selector(".phist svg", timeout=30000)
        section(page, ".phist", p)

    take("price-history", history)
    print(f"card shots{suffix}: {', '.join(done) or 'none'}" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return failed


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with full_view() as url, sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("PW_CHROMIUM") or None)
        failed = []
        for scheme in ("light", "dark"):
            page = browser.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
            page.goto(url)
            # The page opens on Home, where #hero stays hidden (#ovtop draws the banner there): open the
            # Character tab first, then wait for the prebuilt set (built in the background) to draw it.
            tab(page, "Character")
            page.wait_for_selector("#hero", timeout=300000)
            settle(page)
            failed += shots(page, out, "" if scheme == "light" else "-dark")
            page.close()
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "card-shots")))
