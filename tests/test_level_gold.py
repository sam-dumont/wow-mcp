"""The purse per level (owner, 1 Dec 2026: "i looked at 'gold per level'
and I don't think the dashboard exposes that ?"): net, income and spent for
each level from the semantic layer's additive gold_moves measures, on the
answer the Leveling tab reads and on the levels tool, the same numbers, a
reason where a level has none, and the auction threshold's rate read from
the same purse readings. On the demo; about 10 s, most of it the demo's
build (shared with the other demo tests of the process)."""

from __future__ import annotations

import pytest

from tests import degraded as D
from wowstats import ahsource, ui
from wowstats.analysis import pages
from wowstats.mcp import tools as T
from wowstats.mcp.store import Store as MStore
from wowstats.stores import parse_t


def test_gold_per_level_on_the_page_answer_and_the_levels_tool(tmp_path, monkeypatch):
    for k, v in {"WOW_ITEMS": "off", "KB_GAME_TABLES": "off"}.items():
        monkeypatch.setenv(k, v)
    rows = D.base_rows()
    vl = D.VL(rows)
    env = {"VL_URL": vl.url, "DEFAULT_CHAR": D.CHAR, "HOME": str(tmp_path), "ANALYSIS_STATE_DIR": str(tmp_path),
           "WOW_ITEMS": "off", "KB_GAME_TABLES": "off", "VIEW": "full", "AUTH": "none", "MODEL3D": "off"}
    try:
        ctx = T.Ctx(store=MStore(vl_url=vl.url), default_char=D.CHAR, env=env)
        with D.clock():
            ans = ui.App(env).char(D.CHAR)
            page = {lv["level"]: lv["gold"] for lv in ans["levels"]}
            page[ans["header"]["level"]] = ans["header"]["gold_in_level"]  # the level in play, no split
            got = T.call(ctx, "levels", {"char": D.CHAR})
            tool = {lv["level"]: lv["gold"] for lv in got["levels"]}
            cur = dict(got["gold_in_level"])
            tool[cur.pop("level")] = cur
            total = T.metrics(ctx, D.CHAR).ask(metrics=["gold_moved_copper"])[0]["gold_moved_copper"]
    finally:
        vl.close()
    # Three figures for a level with readings: training priced, income = net + spent.
    assert page[23] == {"net_copper": 13311, "income_copper": 15811, "spent_copper": 2500, "to_level": 24,
                        "why": None}
    # A reason, never 0: before the first reading, and a level a move ran through.
    assert page[22]["net_copper"] is None and page[22]["why"] == "before the first purse reading (level 23)"
    assert page[25]["net_copper"] is None and page[25]["why"].startswith("counted in level 24:")
    assert all((g["net_copper"] is None) == bool(g["why"]) for g in page.values())
    # The tool says the page's numbers.
    assert tool == page
    # Additive: the levels' net is the purse's whole move.
    assert sum(g["net_copper"] or 0 for g in page.values()) == total


def test_the_auction_threshold_reads_the_same_purse():
    """ahsource.gold_per_level's net over its window is the sum of the
    layer's moves over the same readings: one purse, two spans."""
    from wowstats.analysis import copies

    rows = D.base_rows()
    snaps = [r for r in rows if r["feed"] == "wow-character" and r.get("char") == D.CHAR
             and r.get("kind") != "played" and r.get("money_copper") not in (None, "")]
    s = sorted(snaps, key=lambda r: r["_time"])
    with D.clock():
        g = pages.numbers(D.CHAR, copies.build(rows, D.CHAR))["gold"]
    net = sum(lv["net_copper"] for lv in g["levels"].values())
    gained = int(s[-1]["level"]) - int(s[0]["level"])
    now = parse_t(s[-1]["_time"]).timestamp()
    whole_span = (now - parse_t(s[0]["_time"]).timestamp()) / 86400 + 1
    assert net == int(s[-1]["money_copper"]) - int(s[0]["money_copper"])
    assert ahsource.gold_per_level(snaps, now) is not None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ahsource, "GOLD_DAYS", whole_span)
        assert ahsource.gold_per_level(snaps, now) == round(net / gained)
