"""The pace verdict on the owner's shape (1 Dec 2026): the last 5 levels at
1.4× Polestar's route time, inside the Overview's old 1.5× band, read "On
track" beside "1.4×". On the demo with its last 5 finished levels' splits
set to 1.4× the route, the Overview, /api/char and the MCP's next_moves
say one verdict, the server's: slower than the route, amber. Without a
pace, next_moves says why, as the page does.
About 10 s, most of it the demo's build (shared with the other demo tests
of the process)."""

from __future__ import annotations

import json

from tests import degraded as D
from wow_forever_coach import insights, route, ui
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore

SAID = "slower than Polestar's route"


def slower_rows() -> list[dict]:
    """The demo, its last 5 finished levels 1.4× the route's time for them (wow_forever_coach.route's level
    time, the layer's planned_s): the owner's shape whatever route the demo was built from."""
    rows = D.rows_for("full")
    who = next(r for r in rows if r["feed"] == "wow-character" and r.get("class"))
    done = sorted((r for r in rows if r["feed"] == "wow-level" and r["partial"] == "false"),
                  key=lambda r: int(r["level"]))
    for r in done[-5:]:
        planned = route.reference().level(int(r["level"]), who["faction"], who["class"])["expected_s"]
        r["seconds"] = str(round(planned * 1.4))
    return rows


def test_the_slower_than_route_shape_says_its_band_everywhere(tmp_path, monkeypatch):
    for k, v in {"WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}.items():
        monkeypatch.setenv(k, v)
    vl = D.VL(slower_rows())
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off", "VIEW": "full", "AUTH": "none", "MODEL3D": "off"}
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        app = ui.App(env)
        with D.clock():
            nm = T.call(ctx, "next_moves", {"char": D.CHAR})
            tr = app.overview(D.CHAR)["on_track"]
            rp = app.char(D.CHAR)["route_pace"]
            # No route pace (none of the finished levels with a planned
            # time): a null verdict that says why, the page's reason.
            monkeypatch.setattr(insights, "route_pace", lambda *a, **k: {})
            T._MISSING.clear()  # the Overview next_moves shares (sam-dumont/wow-mcp#752) is worked out again
            bare = T.call(ctx, "next_moves", {"char": D.CHAR})
    finally:
        vl.close()
    assert (round(tr["route_ratio"], 1), tr["verdict"], tr["verdict_tone"]) == (1.4, SAID, "mid")
    assert (rp["route_ratio"], rp["verdict"]) == (tr["route_ratio"], SAID)
    assert nm["pace_verdict"] == SAID and "(1.4×)" in nm["on_track"][0]["point"]
    assert "track" not in json.dumps(nm).lower().replace("on_track", "")
    assert "pace_verdict_why" not in nm
    assert bare["pace_verdict"] is None
    assert bare["pace_verdict_why"].startswith("none of the last 5 finished levels has a planned time")

