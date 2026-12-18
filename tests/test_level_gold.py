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
from wow_forever_coach import ahsource, ui
from wow_forever_coach.analysis import pages
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.stores import parse_t


def _purse(rows: list[dict]) -> list[dict]:
    """The purse readings the layer's gold_moves pair up, oldest first."""
    return sorted((r for r in rows if r["feed"] == "wow-character" and r.get("char") == D.CHAR
                   and r.get("kind") != "played" and r.get("money_copper") not in (None, "")),
                  key=lambda r: r["_time"])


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
    activity = ans["gold_activity"]
    rewards = [e for e in activity if e["kind"] == "quest reward"]
    spending = [e for e in activity if e["kind"] != "quest reward"]
    assert 0 < len(rewards) <= 25 and 0 < len(spending) <= 25
    assert all(e["copper"] > 0 and e["basis"] == "quest turn-in" for e in rewards)
    assert any(e["kind"] == "flight" and e["copper"] is None for e in spending)
    assert any(e["name"] and e["copper"] for e in spending)
    assert [e["at"] for e in activity] == sorted((e["at"] for e in activity), reverse=True)
    # Three figures for a level with readings: training priced, income = net + spent. The net is the
    # purse's moves that start in level 23, read from the snapshots themselves (the demo sells its cloth
    # at the auction house every third town visit since sam-dumont/wow-mcp#737, and its route moves with Polestar's).
    net = sum(int(b["money_copper"]) - int(a["money_copper"])
              for a, b in zip(_purse(rows), _purse(rows)[1:], strict=False) if int(a["level"]) == 23)
    assert page[23] == {"net_copper": net, "income_copper": net + 2500, "spent_copper": 2500, "to_level": 24,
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
    from wow_forever_coach.analysis import copies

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


def test_where_a_move_ends_and_a_lost_ding_record():
    """The shapes the real archive has and the demo doesn't, on a fake ask
    (milliseconds): a move whose ding record is lost still runs to the second
    reading's level (32 -> 33 with dings 0); a level whose only reading ends
    the move before it is not "counted in" that move; a level strictly inside
    a move is."""
    moves = [(30, 30, 100), (30, 32, 50), (32, 33, 20), (33, 35, 70), (35, 36, -40)]

    def ask(metrics, group_by, where):
        if group_by == ["level"]:
            by = {}
            for lv, _end, net in moves:
                by[lv] = by.get(lv, 0) + net
            return [{"level": lv, "gold_moved_copper": n, "gold_income_copper": max(n, 0),
                     "gold_spent_copper": max(-n, 0)} for lv, n in by.items()]
        return [{"level": lv, "move_end_level": end, "gold_moves": 1} for lv, end, _ in moves]

    g = pages.level_gold(ask)
    cell = {lv: pages.gold_cell(lv, g) for lv in range(29, 38)}
    assert cell[32]["to_level"] == 33 and cell[32]["net_copper"] == 20
    assert cell[30]["to_level"] == 32 and cell[30]["net_copper"] == 150
    assert cell[31]["why"] == "counted in level 30: the purse was read at level 30 and next at level 32"
    assert cell[34]["why"].startswith("counted in level 33:")
    assert cell[36]["why"] == "one purse reading in this level so far: the next logout or /reload gives its figure"
    assert cell[37]["why"] == "no purse reading since level 36: the next logout or /reload reads it"
    assert cell[29]["why"] == "before the first purse reading (level 30)"
