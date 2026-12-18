"""Answer review: screenshots of the page, on the stack's clock, written inside the run folder only.

  tools/answer_review/py tools/answer_review/shot.py RUN_DIR NAME

Needs the `browser` group in this checkout's environment (`uv sync --extra mcp --group browser` in your own
worktree, never in a checkout other agents share) and Chromium (`uv run --no-sync playwright install chromium`).

The browser's clock is set to the stack's "now" (stack.json), so the page's "N days ago" counts from the demo's
date, not the wall clock (the smoke run's S2 said "19 days ago" for a nine-day-old analysis). The page scrolls
inside a container, so the section is shot by locator, never by scrolling the window. NAME-page.png is the first
screen of the overview tab, NAME-analysis.png the "How you play" section when the page shows one. Browser console
lines go to RUN_DIR/captures/NAME-console.txt; nothing is written in the working directory.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

# A first visit's answers, all worked out and drawn: sam-dumont/wow-mcp#825's freshness budget
# (an upload shows within 180 s; tools/loadtest's fresh_max).
FIRST_DRAW_MS = 180_000


def main(argv: list[str]) -> int:
    run, name = Path(argv[0]).resolve(), argv[1]
    info = json.loads((run / "stack.json").read_text(encoding="utf-8"))
    cap = run.parent / "captures" if (run.parent / "captures").is_dir() else run / "captures"
    cap.mkdir(exist_ok=True)
    console: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 844})
        ctx.clock.install(time=datetime.fromisoformat(info["now"]))
        # The page a player gets: once its tabs under the saved choices are in (/healthz),
        # never its placeholder. No bound of its own: the caller's.
        while ctx.request.get(info["api"] + "/healthz").json().get("answers_stage") not in ("default choices", "whole"):
            time.sleep(0.5)
        pg = ctx.new_page()
        pg.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        pg.goto(info["page"])
        # Since sam-dumont/wow-mcp#890 the full view's answers are worked out on their first
        # request: /healthz is ready at once, and the page's first visit does
        # the work the set's build used to do before it (38-44 s of this
        # test before sam-dumont/wow-mcp#890, 28-38 s after). The page draws its shell and each
        # panel's loading state meanwhile; the capture waits for every answer
        # drawn, within the uploads' freshness budget (FIRST_DRAW_MS).
        pg.locator("html:not([data-busy])").wait_for(state="attached", timeout=FIRST_DRAW_MS)
        pg.locator("#ovtop .ovbanner").wait_for(timeout=30000)
        pg.screenshot(path=str(cap / f"{name}-page.png"))
        pg.click("#tab-session")
        pg.locator("#sessionmoves .ovmoves").wait_for(timeout=FIRST_DRAW_MS)
        pg.locator("html:not([data-busy])").wait_for(state="attached", timeout=FIRST_DRAW_MS)
        sec = pg.locator("#analysis")
        if sec.is_visible():
            sec.screenshot(path=str(cap / f"{name}-analysis.png"))
            text = sec.inner_text()
        else:
            text = "(no How you play section on the page)"
        (cap / f"{name}-analysis.txt").write_text(text, encoding="utf-8")
        if pg.locator("#nudgebox").is_visible():
            pg.locator("#nudgebox").screenshot(path=str(cap / f"{name}-nudge.png"))
        b.close()
    (cap / f"{name}-console.txt").write_text("\n".join(console), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
